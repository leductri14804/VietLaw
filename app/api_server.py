from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import requests
import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import app_config
import google_models
import lm_memory
import pipeline
from reason import ChatReason, build_chat_reason, reason_contains_leak

_log = logging.getLogger("api_server")
if not logging.getLogger().handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # FAIL never prevents serving. Short timeouts so a dead model is visible
    # in the startup log the way the Đ-rule self-test is.
    try:
        pipeline.ping_provider_models()
    except Exception as exc:
        _log.error("[startup] provider ping crashed: %s", exc)
    yield


app = FastAPI(title="Law RAG API", version="1.0.0", lifespan=_lifespan)

# Serialise all /chat requests. Retrieval no longer touches LM Studio
# (OpenRouter embeddings, no reranker — followup_2 2026-06-11), but the
# generation path still loads/ejects local models (M-Prometheus quality
# scorer) and only 1 model fits in 6GB VRAM at a time.
# Use a threading.Lock because FastAPI runs sync endpoints in a thread pool.
import threading as _threading
_pipeline_lock = _threading.Lock()

# DF-H1: an allowlist, not a wildcard. Loopback is not a security boundary —
# a browser reaches 127.0.0.1 from any page it is on, so a wildcard origin made
# GET /config (provider names, masked keys, LM Studio base URL) readable by any
# website the user happened to visit. These are the only origins that exist:
#
#   http://tauri.localhost   packaged Windows webview. Tauri serves the embedded
#                            assets from this origin on Windows and Android
#                            (tauri-2.11.1 src/manager/mod.rs tauri_protocol_url);
#                            confirmed live — the running app sent
#                            `Origin: http://tauri.localhost` on every request.
#                            The `tauri://localhost` form the old comment named
#                            is the macOS/Linux spelling and never appears here.
#   http://localhost:1420    Vite dev server — tauri.conf.json build.devUrl.
#   http://127.0.0.1:1420    the same dev server reached by IP.
#
# Non-browser clients (MCP, the fixture runners, curl) send no Origin header and
# are unaffected: CORS constrains browsers, not sockets.
ALLOWED_ORIGINS = [
    "http://tauri.localhost",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
]

# Registered last, below, so it ends up outermost - see the note there.

# DF-M4: request-size cap. A legal question is prose, not a payload — the longest
# question in any fixture is well under 300 characters, and the chair's ceiling is
# 2,000. Anything larger is either a mistake or an attempt to spend provider
# tokens, so it is refused here, before the request reaches an endpoint and long
# before any provider call.
MAX_QUESTION_CHARS = 2_000
MAX_BODY_BYTES = 16 * 1024  # 16 KiB; the largest real body (/config PUT) is ~558 B


async def _send_413(send, detail: str) -> None:
    """Emit a 413 from raw ASGI.

    No CORS headers are set here. CORSMiddleware is registered after this
    middleware and therefore wraps it, so it decorates this response on the way
    out - which is what lets the packaged webview read the 413 instead of seeing
    an opaque CORS failure.
    """
    body = json.dumps({"error": detail}).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": 413,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class BodySizeLimitMiddleware:
    """Reject oversized request bodies with 413 before any route handler runs.

    Raw ASGI rather than BaseHTTPMiddleware so the body is counted as it
    arrives: a declared Content-Length is checked first, and the stream is then
    buffered with the same ceiling so a chunked request that omits or lies about
    Content-Length cannot stream past the cap either. At most MAX_BODY_BYTES
    plus one chunk is ever held.
    """

    def __init__(self, app, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return

        detail = f"Request body exceeds {self.max_bytes} bytes"
        declared = None
        for key, value in scope.get("headers") or ():
            if key == b"content-length":
                declared = value
                break
        if declared is not None:
            try:
                if int(declared) > self.max_bytes:
                    await _send_413(send, detail)
                    return
            except ValueError:
                await _send_413(send, "Malformed Content-Length")
                return

        body = b""
        more_body = True
        while more_body:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            if len(body) > self.max_bytes:
                await _send_413(send, detail)
                return
            more_body = message.get("more_body", False)

        async def replay():
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)


# Registration order is load-bearing. Starlette's add_middleware() inserts at
# index 0 (applications.py:101) and builds the stack in reversed() order
# (applications.py:74-76), so the LAST middleware added is the OUTERMOST one.
# CORSMiddleware must therefore be added after BodySizeLimitMiddleware: it then
# wraps the size cap and attaches Access-Control-Allow-Origin to the 413 the cap
# emits. Added the other way round, the 413 leaves the stack without CORS
# headers and the webview cannot read it - the request just fails opaquely.
app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_BODY_BYTES)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_STATUS_RE = re.compile(r"^\s*Status:\s*(.+?)\s*$", flags=re.MULTILINE)
_CHUNK_FULL_ID_RE = re.compile(r"^CHUNK_\d+_[A-Za-z0-9]+$")
_CHUNK_BARE_ID_RE = re.compile(r"^CHUNK_(\d+)$")
_CHUNK_BRACKET_RE = re.compile(r"\[([^\[\]]*CHUNK[^\[\]]*)\]")
_ANSWER_SECTION_RE = re.compile(
    r"ANSWER:\s*(.*?)(?=\n\n(?:CITATIONS:|CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)",
    re.DOTALL | re.IGNORECASE,
)

# Presentation-layer labels. Internal verdicts stay in run_log unchanged.
# D6 Vietnamese (do not invent). unknown has no D6 string — leave Unclassified.
_VERDICT_USER_LABEL: dict[str, str] = {
    "VERIFIED": "Đã kiểm chứng",
    "VERIFIED (partial)": "Đã kiểm chứng một phần",
    "FLAGGED": "Cần rà soát",
    "UNVERIFIED": "Chưa thể kiểm chứng",
    "NOT_FOUND": "Không tìm thấy điều luật trong nguồn",
    "NOISE_BYPASS": "Không trả lời từ nguồn pháp luật",
    "unknown": "Unclassified",
    "error": "Lỗi kỹ thuật",
}

# Former EN presentation strings — still accepted as input (idempotent).
_VERDICT_USER_LABEL_EN: dict[str, str] = {
    "VERIFIED": "Verified",
    "VERIFIED (partial)": "Verified with gaps",
    "FLAGGED": "Review needed",
    "UNVERIFIED": "Unverified",
    "NOT_FOUND": "Not in sources",
    "NOISE_BYPASS": "Outside legal sources",
    "unknown": "Unclassified",
    "error": "Error",
}

# Pipeline returns errors as "[Error] …" strings (RAG down, keys exhausted, etc.).
# AO1: these must never present as legal answers or Case-B "Not in sources".
_PIPELINE_ERROR_PREFIX_RE = re.compile(r"^\[Error\]\s*", re.IGNORECASE)

# CO1: a faithfulness PASS can still be a complete refusal. Keep this detector
# deliberately narrow: it only recognizes an answer whose lead says the
# requested information is absent from, or cannot be answered from, the
# supplied sources. Negative propositions about the law are not refusals.
_SOURCE_REFUSAL_LEAD_RES = (
    re.compile(
        r"^\s*(?:hiện\s+tại\s*[,,:-]?\s*)?(?:thông\s+tin|nội\s+dung|câu\s+hỏi)"
        r".{0,700}?không\s+(?:có|được\s+tìm\s+thấy|tìm\s+thấy)"
        r".{0,250}?(?:nguồn|dữ\s+liệu|tài\s+liệu|văn\s+bản)",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"^\s*(?:hiện\s+tại\s*[,,:-]?\s*)?(?:dựa\s+trên\s+)?"
        r"(?:các\s+)?(?:nguồn|dữ\s+liệu|tài\s+liệu|văn\s+bản)"
        r".{0,350}?không\s+(?:có|chứa|bao\s+gồm|tìm\s+thấy)",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"^\s*(?:tôi\s+)?không\s+thể\s+(?:trả\s+lời|cung\s+cấp)"
        r".{0,400}?(?:từ|dựa\s+trên).{0,100}?"
        r"(?:nguồn|dữ\s+liệu|tài\s+liệu|văn\s+bản)",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"^\s*(?:the\s+)?(?:requested\s+)?(?:information|content)"
        r".{0,500}?(?:is\s+not|was\s+not|cannot\s+be)"
        r".{0,200}?(?:provided|retrieved|source|document|data)",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"^\s*cannot\s+answer\s+from\s+the\s+provided\s+documents\.?\s*$",
        re.IGNORECASE,
    ),
)


class ModelSelection(BaseModel):
    provider: str = "auto"
    model: str = ""


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1)
    model_selection: ModelSelection | None = None
    # AM1 (2026-08-12): per-conversation history. Absent → shared legacy buffer
    # so MCP and older clients keep working without a code change.
    conversation_id: str | None = None
    # BG3: chunk IDs / raw verifier English live only here. Default off.
    include_debug: bool = False


class Citation(BaseModel):
    """Slim citation envelope for the UI — projected from retrieved_chunks."""

    display_id: str
    so_hieu: str | None = None
    title: str | None = None
    doc_type: str | None = None
    authority: str | None = None
    date: str | None = None
    url: str | None = None
    tier: int | None = None
    pipeline: str | None = None
    citable: bool = False
    text_excerpt: str | None = None
    hieu_luc_state: str | None = None


class ChatResponse(BaseModel):
    answer: str
    verdict: str
    query_type: str
    citations: list[Citation] = Field(default_factory=list)
    # AO1: true when the body is a pipeline/system failure, not a legal answer.
    # Frontend must render a distinct error state (not the answer bubble).
    is_error: bool = False
    reason: ChatReason | None = None


class StatusResponse(BaseModel):
    status: str


# AM1: per-conversation history. pipeline.chat(history=) is unchanged.
_LEGACY_CONV_ID = "__legacy__"
_CONV_HISTORY_MAX = 500
_conv_histories: OrderedDict[str, list[dict]] = OrderedDict()


def _history_for(conversation_id: str | None) -> list[dict]:
    """Return the mutable history list for this id; LRU-evict at 500 entries."""
    cid = (conversation_id or "").strip() or _LEGACY_CONV_ID
    if cid in _conv_histories:
        _conv_histories.move_to_end(cid)
        return _conv_histories[cid]
    hist: list[dict] = []
    _conv_histories[cid] = hist
    while len(_conv_histories) > _CONV_HISTORY_MAX:
        _conv_histories.popitem(last=False)
    return hist


_DEAD_URL_MARKERS = ("tim-van-ban?keyword=", "Keyword=")


def citation_url_is_linkable(url: str | None) -> bool:
    """True only for non-empty URLs that are not known soft-404 search pages."""
    if not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned:
        return False
    return not any(marker in cleaned for marker in _DEAD_URL_MARKERS)


def _as_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_EXCERPT_MAX = 400
_DIEU_NUM_RE = re.compile(r"(?i)(?:điều|dieu)\s+(\d+[a-zA-ZđĐ]?)")


def _unique_articles(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        key = (raw or "").strip()
        if not key:
            continue
        folded = key.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        out.append(key)
    return out


def _articles_near_chunk(answer: str, display_id: str, window: int = 160) -> list[str]:
    """Điều numbers in a window around this chunk token in the answer (incl. REASONING)."""
    if not isinstance(answer, str) or not display_id:
        return []
    tokens = [display_id]
    bare = re.match(r"^(CHUNK_\d+)", display_id)
    if bare:
        tokens.append(bare.group(1))
    found: list[str] = []
    for tok in tokens:
        for match in re.finditer(re.escape(tok), answer):
            start = max(0, match.start() - window)
            end = min(len(answer), match.end() + window)
            for art in _DIEU_NUM_RE.finditer(answer[start:end]):
                found.append(art.group(1))
    return _unique_articles(found)


def _articles_in_question(question: str | None) -> list[str]:
    if not isinstance(question, str) or not question.strip():
        return []
    return _unique_articles([m.group(1) for m in _DIEU_NUM_RE.finditer(question)])


def _dieu_heading_start(text: str, article: str) -> int | None:
    """Index of 'Điều {n}' heading in chunk text, preferring a line start."""
    if not text or not article:
        return None
    escaped = re.escape(article)
    line = re.search(rf"(?im)^[^\S\n]*Điều\s+{escaped}\b", text)
    if line:
        return line.start()
    any_hit = re.search(rf"(?i)Điều\s+{escaped}\b", text)
    return any_hit.start() if any_hit else None


def _dieu_sections(text: str) -> list[tuple[str, int, str]]:
    """Split a range chunk into (article, start, section_text) at Điều headings."""
    matches = list(re.finditer(r"(?im)^[^\S\n]*Điều\s+(\d+[a-zA-ZđĐ]?)\b", text))
    if len(matches) < 2:
        matches = list(re.finditer(r"(?i)Điều\s+(\d+[a-zA-ZđĐ]?)\b", text))
    sections: list[tuple[str, int, str]] = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append((match.group(1), match.start(), text[match.start() : end]))
    return sections


def _section_overlap(section: str, answer: str) -> tuple[int, int]:
    """(day-count hits in the answer, word overlap). Day counts decide range-chunk ties."""
    if not section or not answer:
        return (0, 0)
    sec = re.sub(r"\s+", " ", section)
    ans = re.sub(r"\s+", " ", answer)
    day_hits = 0
    for num in re.findall(r"(\d+)\s*ngày", ans, flags=re.IGNORECASE):
        if re.search(rf"{re.escape(num)}\s*ngày", sec, flags=re.IGNORECASE):
            day_hits += 1
    answer_words = set(re.findall(r"\w{5,}", ans.casefold()))
    word_score = 0
    for word in re.findall(r"\w{5,}", sec.casefold()):
        if word in answer_words:
            word_score += 1
    return (day_hits, word_score)


def excerpt_aligned_to_cited_article(
    text: str,
    answer: str,
    display_id: str,
    question: str | None = None,
    max_len: int = _EXCERPT_MAX,
) -> str:
    """Preview the article the answer cited, not whichever heading starts the range chunk."""
    body = (text or "").strip()
    if not body:
        return ""
    candidates = _articles_near_chunk(answer, display_id)
    for art in _articles_in_question(question):
        if art.casefold() not in {c.casefold() for c in candidates}:
            candidates.append(art)
    for art in candidates:
        idx = _dieu_heading_start(body, art)
        if idx is not None:
            return body[idx : idx + max_len]
    sections = _dieu_sections(body)
    if len(sections) >= 2:
        answer_body = _answer_text_for_citation_filter(answer) or answer
        best_idx = None
        best_score = (0, 0)
        for _art, idx, section in sections:
            score = _section_overlap(section, answer_body)
            if score > best_score:
                best_score = score
                best_idx = idx
        if best_idx is not None and best_score > (0, 0):
            return body[best_idx : best_idx + max_len]
    return body[:max_len]


def _align_citation_excerpts(
    citations: list[Citation],
    answer: str,
    run_log: dict[str, Any] | None,
) -> None:
    if not citations:
        return
    raw_chunks = run_log.get("retrieved_chunks") if isinstance(run_log, dict) else None
    if not isinstance(raw_chunks, list):
        return
    by_id = {
        str(chunk.get("chunk_id")): chunk
        for chunk in raw_chunks
        if isinstance(chunk, dict) and chunk.get("chunk_id")
    }
    question = _as_optional_str(run_log.get("question")) if isinstance(run_log, dict) else None
    for cite in citations:
        src = by_id.get(cite.display_id)
        if not src:
            continue
        raw_text = src.get("text")
        if not isinstance(raw_text, str) or not raw_text.strip():
            continue
        cite.text_excerpt = excerpt_aligned_to_cited_article(
            raw_text, answer, cite.display_id, question
        )


def project_citations_from_run_log(run_log: dict[str, Any] | None) -> list[Citation]:
    """Project run_log['retrieved_chunks'] → Citation list. Never raises."""
    if not isinstance(run_log, dict):
        _log.warning("citations: run_log unavailable — returning empty list")
        return []
    raw_chunks = run_log.get("retrieved_chunks")
    if not isinstance(raw_chunks, list):
        _log.warning("citations: retrieved_chunks missing/invalid — returning empty list")
        return []

    citations: list[Citation] = []
    for chunk in raw_chunks:
        if not isinstance(chunk, dict):
            continue
        display_id = _as_optional_str(chunk.get("chunk_id"))
        if not display_id:
            continue
        text = chunk.get("text")
        excerpt = None
        if isinstance(text, str) and text.strip():
            excerpt = text.strip()[:400]
        # citable is load-bearing: missing → False; never invent True.
        citable = chunk.get("citable") is True
        # CJ7b: prefer derived; empty derived ⇒ no badge (do not fall back to stored).
        if "hieu_luc_as_of_today" in chunk:
            hieu = _as_optional_str(chunk.get("hieu_luc_as_of_today"))
        else:
            hieu = _as_optional_str(chunk.get("hieu_luc_state"))
        # UNKNOWN / empty must not surface as a force claim
        if hieu in (None, "", "UNKNOWN"):
            hieu = None
        citations.append(
            Citation(
                display_id=display_id,
                so_hieu=_as_optional_str(chunk.get("so_hieu")),
                title=_as_optional_str(chunk.get("title")),
                doc_type=_as_optional_str(chunk.get("type") or chunk.get("doc_type")),
                authority=_as_optional_str(chunk.get("authority")),
                date=_as_optional_str(chunk.get("date")),
                url=_as_optional_str(chunk.get("nguon_url") or chunk.get("url")),
                tier=_as_optional_int(
                    chunk.get("source_tier") if chunk.get("source_tier") is not None else chunk.get("tier")
                ),
                pipeline=_as_optional_str(chunk.get("pipeline")),
                citable=citable,
                text_excerpt=excerpt,
                hieu_luc_state=hieu,
            )
        )
    return citations


def _answer_text_for_citation_filter(answer: str) -> str:
    """Mechanically extract the ANSWER section; fall back to full text if unmarked."""
    if not isinstance(answer, str) or not answer.strip():
        return ""
    match = _ANSWER_SECTION_RE.search(answer)
    if match:
        return match.group(1)
    return answer


def _chunk_position_map(raw_chunks: list[dict]) -> dict[str, str]:
    """Map bare CHUNK_n → full display_id for citable chunks in retrieval order."""
    mapping: dict[str, str] = {}
    for chunk in raw_chunks:
        if not isinstance(chunk, dict) or chunk.get("citable") is not True:
            continue
        chunk_id = str(chunk.get("chunk_id") or "")
        bare = re.match(r"^CHUNK_(\d+)_", chunk_id)
        if bare:
            mapping[f"CHUNK_{bare.group(1)}"] = chunk_id
    return mapping


def _referenced_display_ids(answer: str, raw_chunks: list[dict]) -> set[str]:
    """Display IDs whose [CHUNK_...] token appears in the user-facing answer text."""
    filter_text = _answer_text_for_citation_filter(answer)
    if not filter_text.strip():
        return set()
    pos_map = _chunk_position_map(raw_chunks)
    referenced: set[str] = set()
    for bracket in _CHUNK_BRACKET_RE.findall(filter_text):
        for part in bracket.split(","):
            token = part.strip().strip("[]")
            if _CHUNK_FULL_ID_RE.match(token):
                referenced.add(token)
                continue
            bare = _CHUNK_BARE_ID_RE.match(token)
            if bare:
                full_id = pos_map.get(f"CHUNK_{bare.group(1)}")
                if full_id:
                    referenced.add(full_id)
    return referenced


def filter_citations_by_answer(
    citations: list[Citation],
    answer: str,
    raw_chunks: list[dict] | None,
) -> list[Citation]:
    """Keep only citations referenced as [CHUNK_...] tokens in the answer body."""
    chunks = raw_chunks if isinstance(raw_chunks, list) else []
    referenced = _referenced_display_ids(answer, chunks)
    if not referenced:
        return []
    return [cite for cite in citations if cite.display_id in referenced]


def _log_error_detail(exc: Exception | str, where: str) -> str:
    """Log the full failure server-side and return the correlation ID for the client.

    DF-L11: provider exception text, filesystem paths and provider URLs are
    diagnostics, not user-facing content. They stay in the server log; the
    client gets this opaque ID and quotes it when reporting a problem.
    """
    if isinstance(exc, Exception):
        detail = f"{type(exc).__name__}: {exc}"
    else:
        detail = str(exc)
    detail = detail.strip() or "Unknown error"
    correlation_id = uuid.uuid4().hex[:12]
    _log.error(
        "[error %s] %s: %s",
        correlation_id,
        where,
        detail,
        exc_info=isinstance(exc, Exception),
    )
    return correlation_id


def _safe_error_message(correlation_id: str) -> str:
    """Client-facing failure text: the existing D6 error label plus the ID.

    The Vietnamese is the shipped label for the error verdict, reused verbatim
    from _VERDICT_USER_LABEL rather than a new string being written.
    """
    return f"{_VERDICT_USER_LABEL['error']} (ref: {correlation_id})"


def _error_payload(exc: Exception | str, where: str = "/chat") -> dict[str, Any]:
    correlation_id = _log_error_detail(exc, where)
    # The "[Error] " prefix is load-bearing: is_pipeline_error_answer() and the
    # frontend SystemErrorPanel both key off it. Only the detail behind it moved
    # to the server log.
    return {
        "answer": f"[Error] {_safe_error_message(correlation_id)}",
        "verdict": present_verdict_label("error"),
        "query_type": "unknown",
        "citations": [],
        "is_error": True,
        "reason": None,
    }


def is_pipeline_error_answer(answer: str, run_log: dict[str, Any] | None = None) -> bool:
    """True when the response is an infrastructure failure, not a legal answer.

    Covers RAG retrieval failed, decider/key exhaustion, embedding failure,
    and any other path that returns an ``[Error] …`` body or sets run_log.error.
    """
    if isinstance(run_log, dict) and run_log.get("error"):
        return True
    text = (answer or "").lstrip()
    return bool(_PIPELINE_ERROR_PREFIX_RE.match(text))


def _is_complete_source_refusal(answer: str) -> bool:
    """True when the user-facing answer lead explicitly refuses for absent support."""
    body = _answer_text_for_citation_filter(answer)
    if not body.strip():
        return False
    # A complete refusal states the boundary immediately. Limiting detection to
    # the lead avoids turning a partly answered response with a later gap into
    # a whole-answer NOT_FOUND verdict.
    lead = body.strip().split("\n\n", 1)[0][:1200]
    return any(pattern.search(lead) for pattern in _SOURCE_REFUSAL_LEAD_RES)


def _extract_verdict(answer: str, run_log: dict[str, Any] | None) -> str:
    """Return the internal verdict string (run_log / faithfulness axis).

    AO1: pipeline/system errors win over every content verdict — including
    Case B ``article_not_in_document``. A dead API must never read as
    "Not in sources".
    """
    if is_pipeline_error_answer(answer, run_log):
        return "error"

    # CO1: faithfulness answers "is this text supported?", not "did it answer
    # the question?" A faithful complete refusal must never receive VERIFIED.
    if _is_complete_source_refusal(answer):
        return "NOT_FOUND"

    if isinstance(run_log, dict):
        # CASE B ONLY — article_not_in_document means the asked article was not
        # in the instrument's retrieved set. PASS/PARTIAL/FAIL are faithfulness
        # grades ("is the answer faithful to chunks"), not "did we answer".
        # Those are different axes; the system does not model refusal generally.
        # Overriding here for Case B alone. Other refusal shapes (no Case B
        # signal) will still mislabel as VERIFIED* until a broader design lands.
        # Do not treat this override as a general "did not answer" detector.
        # AO1: only apply when the body is not an error string (checked above).
        if run_log.get("article_not_in_document") is True:
            return "NOT_FOUND"

        faith = run_log.get("faithfulness_retry") or run_log.get("faithfulness")
        if isinstance(faith, dict):
            status = faith.get("status")
            if isinstance(status, str) and status.strip():
                return status.strip()
            verdict = faith.get("verdict")
            if isinstance(verdict, str) and verdict.strip():
                return verdict.strip()

    match = _STATUS_RE.search(answer or "")
    if match:
        return match.group(1).strip()

    return "unknown"


def present_verdict_label(internal_verdict: str) -> str:
    """Map internal verdict → D6 Vietnamese presentation label. Unknown → Unclassified."""
    key = (internal_verdict or "").strip()
    if not key:
        return _VERDICT_USER_LABEL["unknown"]
    if key in _VERDICT_USER_LABEL:
        return _VERDICT_USER_LABEL[key]
    for internal, label in _VERDICT_USER_LABEL.items():
        if internal.casefold() == key.casefold():
            return label
    for label in _VERDICT_USER_LABEL.values():
        if label.casefold() == key.casefold():
            return label
    for internal, en in _VERDICT_USER_LABEL_EN.items():
        if en.casefold() == key.casefold():
            return _VERDICT_USER_LABEL[internal]
    return _VERDICT_USER_LABEL["unknown"]


def build_chat_presentation(
    answer: str,
    run_log: dict[str, Any] | None,
    include_debug: bool = False,
) -> ChatResponse:
    """Map answer + run_log → ChatResponse (presentation only; no Qdrant)."""
    # DF-H4: evidence is not optional. Without the run_log produced by this
    # invocation we cannot show what the answer rests on, so no legal answer
    # content may reach the response. Fail closed with a technical error rather
    # than shipping an answer whose support we cannot display.
    if not isinstance(run_log, dict) or not run_log:
        _log.error("run_log unavailable — refusing to present answer content")
        return ChatResponse(
            **_error_payload(
                "Evidence unavailable: the pipeline did not return a run log "
                "for this request."
            )
        )

    is_error = is_pipeline_error_answer(answer, run_log)
    internal_verdict = _extract_verdict(answer, run_log)
    verdict = present_verdict_label(internal_verdict)
    query_type = _extract_query_type(answer, run_log)
    reason = build_chat_reason(
        run_log,
        internal_verdict=internal_verdict,
        include_debug=bool(include_debug),
    )
    leaks = reason_contains_leak(reason)
    if leaks:
        _log.warning("reason leak stripped: %s", leaks)
        reason = build_chat_reason(
            run_log,
            internal_verdict=internal_verdict,
            include_debug=False,
        )
        if reason is not None:
            reason = _force_empty_messages(reason)

    # AO1: errors carry no citations — an empty list, not leftover retrieval.
    if is_error:
        return ChatResponse(
            answer=answer,
            verdict=present_verdict_label("error"),
            query_type=query_type if query_type != "unknown" else "unknown",
            citations=[],
            is_error=True,
            reason=reason,
        )

    # CO2: retrieved chunks under a refusal are failed retrieval context, not
    # the legal basis of an answer. Never project them as user-facing citations.
    if internal_verdict == "NOT_FOUND":
        citations = []
    else:
        try:
            citations = project_citations_from_run_log(run_log)
        except Exception as cite_exc:
            _log.warning("citations: projection failed (%s) — returning empty list", cite_exc)
            citations = []

        raw_chunks = run_log.get("retrieved_chunks") if isinstance(run_log, dict) else None
        citations = filter_citations_by_answer(citations, answer, raw_chunks)
        _align_citation_excerpts(citations, answer, run_log)

    return ChatResponse(
        answer=answer,
        verdict=verdict,
        query_type=query_type,
        citations=citations,
        is_error=False,
        reason=reason,
    )


def _force_empty_messages(reason: ChatReason) -> ChatReason:
    """Last-resort: never ship English/chunk IDs in user-facing message fields."""
    if reason.primary is not None:
        reason.primary.message = ""
    for item in reason.items:
        item.message = ""
    return reason


def _extract_query_type(answer: str, run_log: dict[str, Any] | None) -> str:
    if isinstance(run_log, dict):
        query_type = run_log.get("query_type")
        if isinstance(query_type, str) and query_type.strip():
            return query_type.strip()

    if "PIPELINE VERDICT:" in (answer or ""):
        return "legal"

    return "unknown"


# /chat keeps its legacy contract of returning errors as a 200 chat payload;
# every other endpoint gets a proper error status the frontend can detect.
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc: RequestValidationError) -> JSONResponse:
    if request.url.path == "/chat":
        return JSONResponse(status_code=200, content=_error_payload(exc, "/chat validation"))
    correlation_id = _log_error_detail(exc, f"{request.url.path} validation")
    return JSONResponse(
        status_code=422,
        content={"error": _safe_error_message(correlation_id), "correlation_id": correlation_id},
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request, exc: Exception) -> JSONResponse:
    if request.url.path == "/chat":
        return JSONResponse(status_code=200, content=_error_payload(exc, "/chat"))
    correlation_id = _log_error_detail(exc, str(request.url.path))
    return JSONResponse(
        status_code=500,
        content={"error": _safe_error_message(correlation_id), "correlation_id": correlation_id},
    )


@app.get("/health", response_model=StatusResponse)
def health() -> dict:
    """DF-M3: liveness only.

    response_model=StatusResponse already stripped provider_health's per-provider
    block, so no response byte changes here — but the endpoint no longer hands
    that detail to FastAPI at all, which is what would leak the day StatusResponse
    gains a field. Per-provider status (last error text, error timestamps) stays
    server-side and is still readable in-process via provider_health.snapshot().
    """
    return {"status": "ok"}


@app.post("/reset", response_model=StatusResponse)
async def reset_history(request: Request):
    """Clear exactly one conversation. conversation_id is required.

    DF-L9: this endpoint used to read an empty body as "clear everything", so an
    unauthenticated one-line POST wiped every server-side history, including
    conversations still open in the UI. No caller needs a clear-all, so the
    wildcard case is removed rather than gated: a request that does not name a
    conversation is rejected, and so is a malformed one.

    The UI already passes an id (App.tsx handleDeleteConversation) and
    deliberately never sends an empty /reset. The __legacy__ buffer that MCP and
    the id-less clients share is still clearable by naming it.
    """
    raw = await request.body()
    if not raw or not raw.strip():
        return JSONResponse(status_code=400, content={"error": "conversation_id is required"})
    try:
        data = json.loads(raw)
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Malformed JSON body"})
    if not isinstance(data, dict):
        return JSONResponse(status_code=400, content={"error": "Body must be a JSON object"})
    val = data.get("conversation_id")
    if not isinstance(val, str) or not val.strip():
        return JSONResponse(status_code=400, content={"error": "conversation_id is required"})
    cid = val.strip()
    with _pipeline_lock:
        _conv_histories.pop(cid, None)
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat_endpoint(payload: ChatRequest):
    # DF-M4: refuse before the pipeline lock, before retrieval, before any
    # provider call. BodySizeLimitMiddleware catches the gross case; this catches
    # a body small enough to accept that still carries a question no legal
    # question would be.
    if len(payload.question) > MAX_QUESTION_CHARS:
        return JSONResponse(
            status_code=413,
            content={"error": f"question exceeds {MAX_QUESTION_CHARS} characters"},
        )
    with _pipeline_lock:
        try:
            history = _history_for(payload.conversation_id)
            # DF-H3: the run_log arrives with the answer. Never rediscovered
            # from LOG_DIR — that directory is shared with other writers.
            result = pipeline.chat(
                payload.question,
                verbose=False,
                history=history,
                model_selection=payload.model_selection.model_dump() if payload.model_selection else None,
            )
            return build_chat_presentation(
                result.answer,
                result.run_log,
                include_debug=bool(payload.include_debug),
            )
        except Exception as exc:
            return ChatResponse(**_error_payload(exc))


# ─────────────────────────────────────────────────────────────────────────────
# Runtime configuration (admin settings panel)
# ─────────────────────────────────────────────────────────────────────────────

def _unmask_keys(incoming: dict[str, Any]) -> dict[str, Any]:
    """GET /config returns masked keys ('••••••xxxx'). If the client sends a
    masked value back unchanged, keep the stored key instead of overwriting it
    with dots."""
    current = app_config.get()

    def pick(new: str, old: str) -> str:
        return old if isinstance(new, str) and "•" in new else new

    providers = incoming.get("providers", {})
    cur_providers = current.get("providers", {})
    for name in ("groq", "openrouter"):
        if name in providers and "api_key" in providers[name]:
            providers[name]["api_key"] = pick(
                providers[name]["api_key"], cur_providers.get(name, {}).get("api_key", "")
            )
    if "google" in providers and "api_keys" in providers["google"]:
        providers["google"]["api_keys"] = app_config.unmask_google_keys(
            providers["google"]["api_keys"]
        )
    return incoming


@app.get("/config")
def get_config() -> JSONResponse:
    return JSONResponse(content=app_config.masked())


@app.put("/config")
def put_config(payload: dict[str, Any]) -> JSONResponse:
    saved = app_config.save(_unmask_keys(payload))
    return JSONResponse(content=app_config.masked(saved))


# ─────────────────────────────────────────────────────────────────────────────
# LM Studio model management (proxied so the webview avoids CORS and the
# one-model-at-a-time rule is enforced server-side, not just in the UI)
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/google/models")
def google_model_list(refresh: bool = False) -> JSONResponse:
    """Text models the stored keys may use, and which stored keys still work."""
    keys = app_config.get()["providers"]["google"]["api_keys"]
    found = google_models.discover([k for k in keys if k], refresh)
    masks = app_config.masked()["providers"]["google"]["api_keys"]
    return JSONResponse(content={
        "keys": [{"mask": m, "status": s} for m, s in zip(masks, found["keys"])],
        "models": found["models"],
        "prices_read_on": google_models.PRICES_READ_ON,
    })


def _lm_base() -> str:
    return app_config.get()["lmstudio"]["base_url"].rstrip("/")


class LmLoadRequest(BaseModel):
    model: str
    context_length: int | None = None
    confirm: bool = False


class LmUnloadRequest(BaseModel):
    instance_id: str


def _lm_list_models(chat_only: bool = True) -> list[dict[str, Any]]:
    r = requests.get(f"{_lm_base()}/api/v1/models", timeout=10)
    r.raise_for_status()
    body = r.json()
    models = body.get("models") or body.get("data") or []
    result = []
    for m in models:
        if chat_only and m.get("type") not in ("llm", "vlm"):
            continue
        instances = m.get("loaded_instances") or []
        name, file = lm_memory.clear_name(m.get("key") or "", m.get("display_name") or m.get("key") or "")
        result.append({
            "key": m.get("key"),
            "type": m.get("type"),
            "size_bytes": m.get("size_bytes"),
            "can_reason": bool((m.get("capabilities") or {}).get("reasoning")),
            "display_name": name,
            "file": file,
            "publisher": m.get("publisher"),
            "params": m.get("params_string"),
            "quantization": (m.get("quantization") or {}).get("name"),
            "max_context_length": m.get("max_context_length"),
            "loaded": bool(instances),
            "instance_id": instances[0].get("id") if instances else None,
            "loaded_context_length": (instances[0].get("config") or {}).get("context_length")
            if instances else None,
        })
    return result


@app.get("/lmstudio/models")
def lmstudio_models() -> JSONResponse:
    try:
        return JSONResponse(content={"models": _lm_list_models(chat_only=False)})
    except Exception as exc:
        # DF-L11: `exc` carries the LM Studio base URL and the requests traceback.
        correlation_id = _log_error_detail(exc, "/lmstudio/models")
        return JSONResponse(
            status_code=502,
            content={"error": _safe_error_message(correlation_id), "correlation_id": correlation_id},
        )


@app.get("/lmstudio/estimate")
def lmstudio_estimate(model: str, context_length: int, size_bytes: int | None = None) -> JSONResponse:
    """Memory needed to run `model` with this context size. Loads nothing."""
    tokens = max(1, min(context_length, 4_194_304))
    return JSONResponse(content=lm_memory.estimate(model, size_bytes, tokens))


@app.post("/lmstudio/load")
def lmstudio_load(payload: LmLoadRequest) -> JSONResponse:
    # Never touch VRAM while a /chat request is in flight — the pipeline
    # sequences its own loads under the same lock.
    if not _pipeline_lock.acquire(blocking=False):
        return JSONResponse(
            status_code=409,
            content={"status": "busy", "error": "A chat request is in progress; try again when it finishes."},
        )
    try:
        models = _lm_list_models()
        loaded = [m for m in models if m["loaded"]]
        other_loaded = [m for m in loaded if m["key"] != payload.model]

        # Same model but another context size: fall through and load it again.
        same = next((m for m in loaded if m["key"] == payload.model), None)
        same_size = same is not None and (
            not payload.context_length
            or same["loaded_context_length"] == payload.context_length
        )
        if same_size and not other_loaded:
            return JSONResponse(content={"status": "already_loaded", "model": payload.model})

        if other_loaded and not payload.confirm:
            return JSONResponse(
                status_code=409,
                content={
                    "status": "confirm_required",
                    "loaded_models": [m["key"] for m in other_loaded],
                },
            )

        # Unload everything first — hardware fits exactly one model.
        for m in loaded:
            if m["instance_id"]:
                r = requests.post(
                    f"{_lm_base()}/api/v1/models/unload",
                    json={"instance_id": m["instance_id"]},
                    timeout=60,
                )
                if r.status_code != 200:
                    correlation_id = _log_error_detail(
                        f"unload {m['key']} failed: HTTP {r.status_code} {r.text[:500]}",
                        "/lmstudio/load",
                    )
                    return JSONResponse(
                        status_code=502,
                        content={"status": "error",
                                 "error": _safe_error_message(correlation_id),
                                 "correlation_id": correlation_id},
                    )

        body: dict[str, Any] = {"model": payload.model}
        if payload.context_length:
            body["context_length"] = payload.context_length
        r = requests.post(f"{_lm_base()}/api/v1/models/load", json=body, timeout=300)
        if r.status_code != 200:
            correlation_id = _log_error_detail(
                f"load {payload.model} failed: HTTP {r.status_code} {r.text[:500]}",
                "/lmstudio/load",
            )
            return JSONResponse(
                status_code=502,
                content={"status": "error",
                         "error": _safe_error_message(correlation_id),
                         "correlation_id": correlation_id},
            )
        data = r.json()
        return JSONResponse(content={
            "status": "loaded",
            "model": payload.model,
            "instance_id": data.get("instance_id"),
            "load_time_seconds": data.get("load_time_seconds"),
        })
    except requests.RequestException as exc:
        correlation_id = _log_error_detail(exc, "/lmstudio/load")
        return JSONResponse(
            status_code=502,
            content={"status": "error",
                     "error": _safe_error_message(correlation_id),
                     "correlation_id": correlation_id},
        )
    finally:
        _pipeline_lock.release()


@app.post("/lmstudio/unload")
def lmstudio_unload(payload: LmUnloadRequest) -> JSONResponse:
    if not _pipeline_lock.acquire(blocking=False):
        return JSONResponse(
            status_code=409,
            content={"status": "busy", "error": "A chat request is in progress; try again when it finishes."},
        )
    try:
        r = requests.post(
            f"{_lm_base()}/api/v1/models/unload",
            json={"instance_id": payload.instance_id},
            timeout=60,
        )
        if r.status_code != 200:
            correlation_id = _log_error_detail(
                f"unload {payload.instance_id} failed: HTTP {r.status_code} {r.text[:500]}",
                "/lmstudio/unload",
            )
            return JSONResponse(
                status_code=502,
                content={"status": "error",
                         "error": _safe_error_message(correlation_id),
                         "correlation_id": correlation_id},
            )
        return JSONResponse(content={"status": "unloaded", "instance_id": payload.instance_id})
    except requests.RequestException as exc:
        correlation_id = _log_error_detail(exc, "/lmstudio/unload")
        return JSONResponse(
            status_code=502,
            content={"status": "error",
                     "error": _safe_error_message(correlation_id),
                     "correlation_id": correlation_id},
        )
    finally:
        _pipeline_lock.release()


# BI1: serve the built React UI from this process. Mounted AFTER every API
# route so /chat, /health, /reset, /config cannot be shadowed.
_CHAT_UI_DIST = Path(__file__).resolve().parent / "chat-ui" / "dist"
_CHAT_UI_ASSETS = _CHAT_UI_DIST / "assets"
_CHAT_UI_INDEX = _CHAT_UI_DIST / "index.html"

if _CHAT_UI_INDEX.is_file():
    if _CHAT_UI_ASSETS.is_dir():
        app.mount("/assets", StaticFiles(directory=_CHAT_UI_ASSETS), name="chat_ui_assets")

    @app.get("/")
    def serve_chat_ui() -> FileResponse:
        # The HTML shell names content-hashed JS/CSS bundles. Revalidate the
        # shell on every launch so the dedicated Edge app profile cannot keep
        # pointing at an obsolete bundle after a frontend rebuild.
        return FileResponse(
            _CHAT_UI_INDEX,
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
else:
    _log.warning("[ui] chat-ui dist missing at %s — / will 404 until rebuilt", _CHAT_UI_DIST)


if __name__ == "__main__":
    uvicorn.run("api_server:app", host="127.0.0.1", port=8000, reload=False)
