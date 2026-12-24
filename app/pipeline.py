"""
pipeline.py — Law RAG single-decider structured-verification pipeline.

Architecture:
  1. RAG retrieval     query_vn_law() — full 11-step pipeline (rag.py)
                       Returns structured chunks with CHUNK_IDs, reranked.
  2. Decider           Google Gemini → one grounded answer with CHUNK_ID citations.
                       Key pool: gemini-3.1-flash-lite-preview:
                       500 RPD/project × 4 keys = 2,000 RPD/day.
                       Single high-quota model; key pool rotates before giving up.
    3. Structured verifier openai/gpt-oss-120b (Groq) validates claims/chunks.
                                             Fallback: gemini-3.1-flash-lite-preview via Google key pool.
    4. Retry             If verifier flags failures, decider retries once with feedback.
  5. Output            Final answer + verdict + full JSON audit log.

Every run saves a timestamped JSON log below runtime/.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from openai import OpenAI

import app_config  # first: keys from the settings window win over .env
from citation_validate import (
    find_cited_non_citable,
    validate_citations_mechanical,
)
from harness_bridge import build_law_harness_prompt, harness_system_hint
from rag import _parse_legal_date
from rag import qdrant_client as rag_qdrant_client
from rag import query_vn_law

load_dotenv()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stderr,
)
_log = logging.getLogger(__name__)

RUNTIME_DIR = Path(
    os.getenv(
        "VIETLAW_RUNTIME_DIR",
        str(Path(__file__).resolve().parents[1] / "runtime"),
    )
)
LOG_DIR = RUNTIME_DIR / "model-test-performance"
LOG_DIR.mkdir(parents=True, exist_ok=True)

# ─────────────────────────────────────────────────────────────────────────────
# chat() return contract
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ChatResult:
    """One chat() invocation: its answer and the run_log that invocation produced.

    DF-H3: the run_log travels back in memory, by value. Callers must never
    rediscover it by scanning LOG_DIR — that directory is shared with fixture
    and measurement runners, so "newest file" can belong to another process and
    silently attach another question's evidence to this answer.

    log_path is diagnostics only. Association comes from run_log.
    """

    answer: str
    run_log: dict[str, Any]
    log_path: Path | None = None


# ─────────────────────────────────────────────────────────────────────────────
# Google multi-key pool
# ─────────────────────────────────────────────────────────────────────────────

# Codes the chat window turns into a sentence the user can act on.
NO_GOOGLE_KEY = "NO_GOOGLE_KEY"
NO_LOCAL_MODEL = "NO_LOCAL_MODEL"
CONTEXT_TOO_SMALL = "CONTEXT_TOO_SMALL"


class _GoogleKeyPool:
    """
    Manages up to 4 Google API keys with automatic rotation on 429/quota errors.

    Env vars: GOOGLE_API_KEY, GOOGLE_API_KEY2, GOOGLE_API_KEY3, GOOGLE_API_KEY4
    gemini-3.1-flash-lite-preview: 500 RPD/project × 4 keys = 2,000 RPD/day.
    """

    _ENV_VARS = ["GOOGLE_API_KEY", "GOOGLE_API_KEY2", "GOOGLE_API_KEY3", "GOOGLE_API_KEY4"]
    _BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"

    def __init__(self) -> None:
        self._pool: list[tuple[int, str, OpenAI]] = []
        self._exhausted: set[int] = set()
        for i, var in enumerate(self._ENV_VARS):
            key = os.getenv(var, "").strip()
            if key:
                self._pool.append((i, var, OpenAI(base_url=self._BASE_URL, api_key=key)))
        if not self._pool:
            # Not fatal: the app must open so a key can be added in Settings.
            _log.warning("[GooglePool] no Google key set - add one in Settings")
        _log.info("[GooglePool] %d key(s) loaded: %s", len(self._pool),
                  ", ".join(v for _, v, _ in self._pool))

    def _available(self) -> list[tuple[int, str, OpenAI]]:
        return [(i, v, c) for i, v, c in self._pool if i not in self._exhausted]

    @property
    def available_count(self) -> int:
        return len(self._available())

    def call(
        self,
        model_id: str,
        messages: list[dict],
        max_tokens: int,
        temperature: float,
        timeout: float,
        extra_kwargs: dict,
    ) -> dict[str, Any]:
        """
        Try each non-exhausted key. On 429 / quota error mark the key exhausted
        and try the next one. Returns {"ok", "content", "error", "model_id", "key_var"}.
        """
        for i, var, client in self._available():
            try:
                resp = client.chat.completions.create(
                    model=model_id,
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout,
                    **extra_kwargs,
                )
                content = _coerce_content(getattr(resp.choices[0].message, "content", None))
                return {"ok": bool(content), "content": content, "error": None,
                        "model_id": model_id, "key_var": var}
            except Exception as exc:
                err = str(exc)
                if "429" in err or "quota" in err.lower() or "RATE_LIMIT" in err or "valid API key" in err or "API_KEY_INVALID" in err:
                    _log.warning("[Google] %s rate-limited on %s, rotating to next key", var, model_id)
                    self._exhausted.add(i)
                    continue
                return {"ok": False, "content": None,
                        "error": f"{type(exc).__name__}: {exc}",
                        "model_id": model_id, "key_var": var}
        return {
            "ok": False, "content": None,
            "error": (f"All {len(self._pool)} Google API key(s) exhausted for {model_id}"
                      if self._pool else NO_GOOGLE_KEY),
            "model_id": model_id, "key_var": "none",
        }


# ─────────────────────────────────────────────────────────────────────────────
# Non-Google clients
# ─────────────────────────────────────────────────────────────────────────────

openrouter_client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENROUTER_API_KEY") or "not-set",
)
groq_client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.getenv("GROQ_API_KEY") or "not-set",
)

_google_pool = _GoogleKeyPool()

SKIP_PING_SOURCES: set[str] = set()  # reserved for future use
CHUNK_LIMIT = 5
NOISE_MODEL = "gemini-3.1-flash-lite-preview"  # 500 RPD/project × 4 = 2,000 RPD shared pool with decider
# Groq retired llama-3.1-8b-instant and llama-3.3-70b-versatile on 2026-08-16.
# Official replacements: gpt-oss-20b (8B slot) and gpt-oss-120b (70B slot).
_GROQ_FAST_MODEL = "openai/gpt-oss-20b"
_GROQ_VERIFIER_MODEL = "openai/gpt-oss-120b"

_conversation_history: list[dict] = []   # {"role": "user"|"assistant", "content": str}
HISTORY_MAX_TURNS = 6   # keep last 6 exchanges (12 messages)
HISTORY_USER_CHARS = 300
HISTORY_ASSISTANT_ANSWER_CHARS = 1200

# CJ3 (2026-08-21): assistant history must not clip inside REASONING.
_HISTORY_ANSWER_RE = re.compile(
    r"ANSWER:\s*(.*?)(?=\n\n(?:CITATIONS:|CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)",
    re.DOTALL | re.IGNORECASE,
)
_HISTORY_VERDICT_RE = re.compile(
    r"PIPELINE VERDICT:\s*([^\n]+)",
    re.IGNORECASE,
)


def _assistant_history_line(content: str, verdict: str | None = None) -> str:
    """Format one assistant turn for the decider history block.

    Never send truncated REASONING. Prefer ANSWER (bounded) + verdict label.
    If ANSWER is absent, send the verdict alone.
    """
    raw = content or ""
    verdict_label = (verdict or "").strip()
    if not verdict_label:
        m_v = _HISTORY_VERDICT_RE.search(raw)
        if m_v:
            verdict_label = m_v.group(1).strip()
    answer_body = ""
    m_a = _HISTORY_ANSWER_RE.search(raw)
    if m_a:
        answer_body = (m_a.group(1) or "").strip()
    if answer_body:
        if len(answer_body) > HISTORY_ASSISTANT_ANSWER_CHARS:
            answer_body = answer_body[:HISTORY_ASSISTANT_ANSWER_CHARS].rstrip() + "…"
        if verdict_label:
            return f"Assistant: [verdict: {verdict_label}] {answer_body}"
        return f"Assistant: {answer_body}"
    if verdict_label:
        return f"Assistant: [verdict: {verdict_label}]"
    return ""


def _format_history_block(history: list[dict] | None) -> str:
    if not history:
        return ""
    lines: list[str] = []
    for msg in history:
        role = str(msg.get("role", "")).strip().lower()
        content = str(msg.get("content", "")).strip()
        if role == "user":
            if not content:
                continue
            lines.append(f"User: {content[:HISTORY_USER_CHARS]}")
        elif role == "assistant":
            line = _assistant_history_line(content, str(msg.get("verdict") or "") or None)
            if line:
                lines.append(line)
    if not lines:
        return ""
    return (
        "CONVERSATION HISTORY (for context only — answer the current query):\n"
        + "\n".join(lines)
        + "\n\n"
    )


# AM2 (2026-08-12): history-enriched retrieval. DEFAULT OFF.
# Enrichment only changes the retrieval query string. Generation, POST-02,
# citation validation and the faithfulness verifier still run on the original
# question + retrieved chunks — a bad enrichment is a bad retrieval, not an
# ungrounded exit.
_ANAPHOR_RE = re.compile(
    r"điều\s+đó|cái\s+đó|thế\s+còn|trường\s+hợp\s+này|\bvậy\b",
    re.IGNORECASE | re.UNICODE,
)
_ENRICH_STOP = {
    "là", "của", "và", "cho", "với", "các", "một", "những", "được", "có",
    "trong", "về", "theo", "này", "đó", "gì", "nào", "bao", "nhiêu",
    "tôi", "bạn", "hãy", "giúp", "không", "hay", "hoặc", "thì", "mà",
    "để", "khi", "nếu", "từ", "đến", "ra", "vào", "lại", "rồi", "rất",
    "còn", "thế", "vậy", "nhé", "ạ", "à", "ơi", "the", "a", "an", "of",
    "to", "in", "on", "for", "is", "are", "and", "or", "reasoning",
    "answer", "citations", "none", "confidence", "gaps", "chunk",
}


def _history_enrichment_enabled() -> bool:
    return os.getenv("VN_LAW_HISTORY_ENRICH", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _word_count(text: str) -> int:
    return len(re.findall(r"\S+", (text or "").strip()))


def _should_enrich_query(question: str, history: list[dict] | None) -> bool:
    if not history:
        return False
    if not any(isinstance(m, dict) and m.get("role") == "user" for m in history):
        return False
    q = question or ""
    if _ANAPHOR_RE.search(q):
        return True
    return _word_count(q) <= 8


def _key_terms_from_text(text: str, limit: int = 12) -> list[str]:
    if not text:
        return []
    terms: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        key = token.casefold()
        if not key or key in seen:
            return
        seen.add(key)
        terms.append(token)

    for ident in extract_so_hieu_identifiers(text):
        add(ident)
    for art in extract_article_references(text):
        add(art)
    for tok in re.findall(r"[A-Za-zÀ-ỹ0-9]+(?:/[A-Za-zÀ-ỹ0-9-]+)*", text, re.UNICODE):
        low = tok.casefold()
        if len(low) < 2 or low in _ENRICH_STOP or low.isdigit():
            continue
        add(tok)
        if len(terms) >= limit:
            break
    return terms[:limit]


def _last_role_content(history: list[dict], role: str) -> str:
    for msg in reversed(history):
        if isinstance(msg, dict) and msg.get("role") == role:
            return str(msg.get("content") or "")
    return ""


def enrich_retrieval_query(question: str, history: list[dict] | None) -> tuple[str, bool]:
    """Mechanical prepend of prior-turn key terms. No LLM rewrite.

    Returns (query_for_retrieval, fired).
    """
    if not _history_enrichment_enabled() or not _should_enrich_query(question, history):
        return question, False
    last_user = _last_role_content(history or [], "user")
    last_asst = _last_role_content(history or [], "assistant")
    asst_for_terms = last_asst
    try:
        asst_for_terms, _scope = _answer_text_for_article_grounding(last_asst)
        asst_for_terms = asst_for_terms or last_asst
    except Exception:
        asst_for_terms = last_asst
    terms = _key_terms_from_text(last_user, 8) + _key_terms_from_text(asst_for_terms, 8)
    # de-dupe preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for t in terms:
        k = t.casefold()
        if k in seen:
            continue
        seen.add(k)
        uniq.append(t)
    if not uniq:
        return question, False
    enriched = " ".join(uniq) + " " + (question or "").strip()
    if enriched.strip() == (question or "").strip():
        return question, False
    return enriched, True

# ─────────────────────────────────────────────────────────────────────────────
# Decider model
# ─────────────────────────────────────────────────────────────────────────────

DECIDER_MODELS: list[dict[str, Any]] = [
    {
        "model_id": "gemini-3.1-flash-lite-preview",
        "label": "Gemini 3.1 Flash Lite (primary — 2,000 RPD)",
        "max_tokens": 2500,
        "temperature": 0.3,
        "timeout": 120.0,
        "extra_kwargs": {},
    },
    # Backup only. Google lists 2026-05-25 as the shutdown date of the preview
    # above and names this model as its replacement. Used when the preview fails.
    {
        "model_id": "gemini-3.1-flash-lite",
        "label": "Gemini 3.1 Flash Lite",
        "max_tokens": 2500,
        "temperature": 0.3,
        "timeout": 120.0,
        "extra_kwargs": {},
    },
]

# Expose the active decider spec for tests / introspection.
# gemini-3.1-flash-lite-preview: 500 RPD/project × 4 keys = 2,000 RPD/day.
DECIDER: dict[str, Any] = {
    "name": "Decider",
    "models": DECIDER_MODELS,
    "provider": "Google AI Studio",
    "source": "google_ai_studio",
}

ProviderSelection = dict[str, str]

# ─────────────────────────────────────────────────────────────────────────────
# System prompts
# ─────────────────────────────────────────────────────────────────────────────

_SYS_DECIDER = (
    harness_system_hint()
    + "\nReturn the response in this exact structure:\n\n"
    "REASONING:\n"
    "<step-by-step legal analysis with inline [CHUNK_ID] citations>\n\n"
    "ANSWER:\n"
    "<final legal answer with inline [CHUNK_ID] citations. Keep every\n"
    "range, numeric role, and modal operator exactly as the sources state\n"
    "them — a shorter answer must never drop a lower bound, convert a\n"
    "range into a bare maximum, or turn \"có thể\" into an assertion.>\n\n"
    "CITATIONS:\n"
    "<list of all [CHUNK_ID] values used>\n\n"
    "CONFIDENCE: <LOW | MEDIUM | HIGH>\n"
    "GAPS: <what the chunks could not cover, or NONE>"
)

_SYS_VERIFIER = (
    "You are a Structured Verification Agent for Vietnamese legal QA.\n"
    "Verify an answer strictly against retrieved chunks and return JSON only.\n\n"
    "Use this exact protocol:\n"
    "STEP 1 - CLAIM EXTRACTION: list every factual/legal claim as atomic statements.\n"
    "STEP 2 - ATTRIBUTION CHECK: for each claim find supporting CHUNK_ID.\n"
    "         Mark as: SUPPORTED(chunk_id) | UNSUPPORTED | OVERSTATED\n"
    "         Allow: INFERRED from [chunk_id] + [chunk_id] for multi-chunk reasoning.\n"
    "STEP 3 - ACCURACY CHECK: for each SUPPORTED claim, does the answer accurately\n"
    "         represent what the chunk says? Mark as: ACCURATE | DISTORTED | EXTRAPOLATED\n"
    "STEP 4 - COMPLETENESS AUDIT: are there chunks with relevant info NOT in the answer?\n"
    "STEP 5 - VERDICT: PASS / PARTIAL / FAIL\n"
    "         PASS = all claims supported + accurate\n"
    "         PARTIAL = minor gaps or overstatements, answer usable\n"
    "         FAIL = unsupported claims present or critical distortions\n\n"
    "Return ONLY valid JSON with keys:\n"
    "{\"verdict\":\"PASS|PARTIAL|FAIL\",\"confidence\":0.0,\"failures\":[],\"missed_chunks\":[]}\n"
)

# ─────────────────────────────────────────────────────────────────────────────
# Utilities
# ─────────────────────────────────────────────────────────────────────────────

def _save_log(data: dict[str, Any]) -> Path:
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_path = LOG_DIR / f"{ts}_pipeline.json"
    counter = 0
    while log_path.exists():
        counter += 1
        log_path = LOG_DIR / f"{ts}_{counter}_pipeline.json"
    with open(log_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    return log_path


def _coerce_content(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text") or item.get("content") or ""
            else:
                text = getattr(item, "text", None) or getattr(item, "content", None) or ""
            if text:
                parts.append(str(text).strip())
        return "\n".join(p for p in parts if p).strip()
    if content is None:
        return ""
    return str(content).strip()


# ─────────────────────────────────────────────────────────────────────────────
# RAG retrieval — wired to new 11-step pipeline in rag.py
# ─────────────────────────────────────────────────────────────────────────────

def _retrieve(
    question: str,
    top_k: int = CHUNK_LIMIT,
    billboard_doc: str | None = None,
    relevance_threshold: float | None = None,
) -> tuple[list[dict], str, bool, float, bool, str | None, str | None, str | None, dict]:
    """
    Call the full 11-step RAG pipeline.
    Returns (chunks, pipeline_log, is_noise, relevance_score,
             article_not_in_document, article_lookup_case, retrieval_method,
             embed_backend_used, rag_stage_timing_ms,
             article_lookup_instrument, article_lookup_article).
    Signal plumbing only — does not alter retrieval behaviour.
    """
    if billboard_doc and str(billboard_doc).strip():
        raise RuntimeError(
            "Uploads are not legal sources. The billboard_doc route has been retired; "
            "user-supplied text must not become a citable corpus chunk."
        )
    # HyDE off (rag.py default) — 60-query eval showed a negative HyDE delta
    from rag import query_vn_law as billboard_query_vn_law
    result = billboard_query_vn_law(
        question,
        top_k=top_k,
        billboard_doc=None,
        relevance_threshold=relevance_threshold,
    )
    chunks: list[dict] = result.get("chunks") or []
    pipeline_log: str = result.get("pipeline_log") or ""
    is_noise: bool = result.get("is_noise", False)
    relevance_score: float = result.get("relevance_score", 0.0)
    article_not_in_document: bool = bool(result.get("article_not_in_document", False))
    article_lookup_case = result.get("article_lookup_case")
    if article_lookup_case is not None:
        article_lookup_case = str(article_lookup_case)
    retrieval_method = result.get("retrieval_method")
    if retrieval_method is not None:
        retrieval_method = str(retrieval_method)
    embed_backend_used = result.get("embed_backend_used")
    if embed_backend_used is not None:
        embed_backend_used = str(embed_backend_used)
    rag_stage_timing_ms = result.get("rag_stage_timing_ms") or {}
    if not isinstance(rag_stage_timing_ms, dict):
        rag_stage_timing_ms = {}
    instrument = result.get("article_lookup_instrument") or result.get("instrument")
    if instrument is not None:
        instrument = str(instrument).strip() or None
    article = result.get("article_lookup_article") or result.get("article")
    if article is not None:
        article = str(article).strip() or None
    return (
        chunks,
        pipeline_log,
        is_noise,
        relevance_score,
        article_not_in_document,
        article_lookup_case,
        retrieval_method,
        embed_backend_used,
        rag_stage_timing_ms,
        instrument,
        article,
    )


def _format_chunks(chunks: list[dict]) -> str:
    """
    Format retrieved chunks for injection into prompts.
    Each chunk from query_vn_law() already has chunk_id, meta_header, and text.
    """
    if not chunks:
        return "(No relevant legal chunks retrieved.)"
    parts: list[str] = []
    for chunk in chunks:
        chunk_id = chunk.get("chunk_id", "?")
        meta = chunk.get("meta_header", "")
        text = chunk.get("text", "").strip()
        header = f"[{chunk_id}]"
        if meta:
            header += f" {meta}"
        parts.append(f"{header}\n{text}")
    return "\n\n---\n\n".join(parts)


def _trim_history(history: list[dict]) -> list[dict]:
    # Keep last HISTORY_MAX_TURNS*2 messages
    return history[-(HISTORY_MAX_TURNS * 2):]


# ─────────────────────────────────────────────────────────────────────────────
# Prompt builders
# ─────────────────────────────────────────────────────────────────────────────

def _build_decider_prompt(
    question: str,
    formatted_chunks: str,
    feedback: str = "",
    history: list[dict] | None = None,
    force_grounding: bool = True,
    chunks: list[dict[str, Any]] | None = None,
    resolved_instrument: str | None = None,
) -> str:
    history_block = _format_history_block(history)

    if force_grounding:
        harness_parts = build_law_harness_prompt(
            question,
            chunks,
            resolved_instrument=resolved_instrument,
            route_cues_from_chunks=False,
            return_parts=True,
        )
        harness_prompt = harness_parts.general
        domain_prompt = ""
        if harness_parts.domain:
            domain_prompt = f"\n\n{harness_parts.domain}"

        base = (
            f"{harness_prompt}\n\n"
            f"{history_block}"
            f"LEGAL QUERY:\n{question}\n\n"
            f"RETRIEVED CHUNKS:\n{formatted_chunks}"
            f"{domain_prompt}\n\n"
            "Provide your grounded legal answer following the required structure."
        )
    else:
        instruction = (
            "Bạn là trợ lý AI thông tin pháp luật Việt Nam. Trả lời câu hỏi của người dùng một cách tự nhiên. "
            "Nếu câu hỏi là lời chào hỏi xã giao hoặc không liên quan đến tài liệu pháp luật được cung cấp, "
            "hãy trả lời bình thường hoặc đề xuất người dùng đặt câu hỏi liên quan đến tài liệu pháp luật."
        )
        base = (
            f"{instruction}\n\n"
            f"{history_block}"
            f"LEGAL QUERY:\n{question}\n\n"
            f"RETRIEVED CHUNKS:\n{formatted_chunks}\n\n"
            "Hãy trả lời một cách linh hoạt, không bắt buộc trích dẫn nguồn."
        )
    if feedback:
        base += (
            f"\n\n──────────────────────────────\n"
            f"VERIFIER FEEDBACK (address these issues in your revised answer):\n"
            f"{feedback}\n"
            f"──────────────────────────────\n"
            "Revise your answer to fix the issues flagged above. "
            "Keep all valid reasoning; correct only the flagged problems."
        )
    return base


# ─────────────────────────────────────────────────────────────────────────────
# Decider execution (Google key pool with model cascade)
# ─────────────────────────────────────────────────────────────────────────────

def _run_decider(
    question: str,
    formatted_chunks: str,
    feedback: str = "",
    history: list[dict] | None = None,
    model_selection: ProviderSelection | None = None,
    force_grounding: bool = True,
    chunks: list[dict[str, Any]] | None = None,
    resolved_instrument: str | None = None,
) -> dict[str, Any]:
    """
    Try each model in DECIDER_MODELS in order.
    For each model, _google_pool.call() rotates through all 4 keys on 429.
    Returns {"ok", "content", "answer", "model_id", "model_label", "key_var", "error"}.
    """
    user_prompt = _build_decider_prompt(
        question,
        formatted_chunks,
        feedback,
        history=history,
        force_grounding=force_grounding,
        chunks=chunks,
        resolved_instrument=resolved_instrument,
    )
    messages = [
        {"role": "system", "content": _SYS_DECIDER},
        {"role": "user", "content": user_prompt},
    ]

    selected = _run_selected_decider(model_selection, messages)
    if selected is not None:
        try:
            from provider_health import record as _ph_record
            # Selected path may be Google / Groq / OpenRouter; map Google generate role
            # only when the selected provider is google. Other providers still record
            # under google_generate=False would be wrong — record role by provider.
            provider = str(selected.get("provider") or "").lower()
            if provider == "google":
                _ph_record("google_generate", bool(selected.get("ok")), selected.get("error"))
            elif provider == "groq":
                # Manual override — still a generate call; leave google unknown.
                pass
            elif provider == "openrouter":
                pass
        except Exception:
            pass
        return selected

    for spec in DECIDER_MODELS:
        result = _google_pool.call(
            model_id=spec["model_id"],
            messages=messages,
            max_tokens=spec["max_tokens"],
            temperature=spec["temperature"],
            timeout=spec["timeout"],
            extra_kwargs=spec["extra_kwargs"],
        )
        if result["ok"]:
            try:
                from provider_health import record as _ph_record
                _ph_record("google_generate", True)
            except Exception:
                pass
            return {
                **result,
                "answer": result["content"],
                "model_label": spec["label"],
            }
        _log.warning("[Decider] %s failed: %s", spec["label"], result["error"])

    try:
        from provider_health import record as _ph_record
        _ph_record("google_generate", False, "All decider models and keys exhausted")
    except Exception:
        pass
    return {
        "ok": False, "content": None, "answer": None,
        "error": (NO_GOOGLE_KEY if not _google_pool._pool
                  else "All decider models and keys exhausted"),
        "model_id": "none", "model_label": "none", "key_var": "none",
    }


def _is_local(model_selection: ProviderSelection | None) -> bool:
    return str((model_selection or {}).get("provider") or "").lower() == "lmstudio"


def _call_lmstudio(system: str, user: str) -> dict[str, Any]:
    """Ask the model that is loaded in LM Studio, with the values from Settings.

    Never loads a model by itself: LM Studio would pick its own context size.
    """
    lm = app_config.get()["lmstudio"]
    base = str(lm["base_url"]).rstrip("/")
    out: dict[str, Any] = {
        "ok": False, "content": None, "answer": None, "error": None,
        "model_id": "none", "model_label": "LM Studio", "key_var": "local",
        "provider": "lmstudio",
    }
    try:
        listed = requests.get(f"{base}/api/v1/models", timeout=10).json().get("models") or []
        model = next((m for m in listed
                      if m.get("type") in ("llm", "vlm") and m.get("loaded_instances")), None)
        if model is None:
            return {**out, "error": NO_LOCAL_MODEL}
        out["model_id"] = model["key"]
        out["model_label"] = f"LM Studio - {model['key']}"
        body: dict[str, Any] = {
            "model": model["loaded_instances"][0]["id"],
            "input": user,
            "system_prompt": system,
            "temperature": lm["temperature"],
            "top_p": lm["top_p"],
            "top_k": min(max(int(lm["top_k"]), 1), 500),  # LM Studio accepts 1 to 500 only
            "min_p": lm["min_p"],
            "repeat_penalty": lm["repeat_penalty"],
            "max_output_tokens": lm["max_tokens"],
            "store": False,
        }
        can_think = bool((model.get("capabilities") or {}).get("reasoning"))
        if can_think and lm["reasoning"] in ("on", "off"):
            body["reasoning"] = lm["reasoning"]
        r = requests.post(f"{base}/api/v1/chat", json=body, timeout=900)
        if r.status_code != 200:
            _log.warning("[LMStudio] chat HTTP %s: %s", r.status_code, r.text[:300])
            if "context" in r.text.lower():
                return {**out, "error": CONTEXT_TOO_SMALL}
            return {**out, "error": f"LM Studio HTTP {r.status_code}: {r.text[:300]}"}
        parts = [o.get("content") or "" for o in r.json().get("output") or []
                 if o.get("type") == "message"]
        content = _coerce_content("\n".join(parts)).strip()
        return {**out, "ok": bool(content), "content": content or None,
                "answer": content or None,
                "error": None if content else "LM Studio returned an empty answer"}
    except requests.RequestException as exc:
        return {**out, "error": f"LM Studio not reachable: {type(exc).__name__}"}


def _run_selected_decider(
    model_selection: ProviderSelection | None,
    messages: list[dict],
) -> dict[str, Any] | None:
    if not model_selection:
        return None
    provider = str(model_selection.get("provider") or "auto").strip().lower()
    model_id = str(model_selection.get("model") or "").strip()
    if provider == "lmstudio":
        # The user's text goes in front. Behind the rules, a 7B model copied it
        # into its answer, because the rules end with the answer template.
        extra = str(app_config.get()["lmstudio"].get("system_prompt") or "").strip()
        system = messages[0]["content"]
        if extra:
            system = extra + "\nAnswer in the language of the question.\n\n" + system
        return _call_lmstudio(system, messages[1]["content"])
    if provider == "auto" or not model_id:
        return None

    max_tokens = 2500
    temperature = 0.3
    timeout = 120.0

    if provider == "google":
        result = _google_pool.call(
            model_id=model_id,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            timeout=timeout,
            extra_kwargs={},
        )
        return {
            **result,
            "answer": result.get("content"),
            "model_label": f"Google AI Studio - {model_id}",
            "provider": "google",
        }

    if provider == "groq":
        try:
            resp = groq_client.chat.completions.create(
                model=model_id,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout=timeout,
            )
            content = _coerce_content(getattr(resp.choices[0].message, "content", None))
            return {
                "ok": bool(content),
                "content": content,
                "answer": content,
                "error": None if content else "Groq returned an empty response",
                "model_id": model_id,
                "model_label": f"Groq - {model_id}",
                "key_var": "GROQ_API_KEY",
                "provider": "groq",
            }
        except Exception as exc:
            return {
                "ok": False,
                "content": None,
                "answer": None,
                "error": f"{type(exc).__name__}: {exc}",
                "model_id": model_id,
                "model_label": f"Groq - {model_id}",
                "key_var": "GROQ_API_KEY",
                "provider": "groq",
            }

    if provider == "openrouter":
        try:
            resp = openrouter_client.chat.completions.create(
                model=model_id,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                timeout=timeout,
                extra_headers={
                    "HTTP-Referer": "http://localhost",
                    "X-Title": "VietLaw",
                },
            )
            content = _coerce_content(getattr(resp.choices[0].message, "content", None))
            return {
                "ok": bool(content),
                "content": content,
                "answer": content,
                "error": None if content else "OpenRouter returned an empty response",
                "model_id": model_id,
                "model_label": f"OpenRouter - {model_id}",
                "key_var": "OPENROUTER_API_KEY",
                "provider": "openrouter",
            }
        except Exception as exc:
            return {
                "ok": False,
                "content": None,
                "answer": None,
                "error": f"{type(exc).__name__}: {exc}",
                "model_id": model_id,
                "model_label": f"OpenRouter - {model_id}",
                "key_var": "OPENROUTER_API_KEY",
                "provider": "openrouter",
            }

    return {
        "ok": False,
        "content": None,
        "answer": None,
        "error": f"Unsupported provider selection: {provider}",
        "model_id": model_id or "none",
        "model_label": f"{provider} - {model_id or 'none'}",
        "key_var": "none",
        "provider": provider,
    }


def _classify_query(question: str, history: list[dict] | None = None) -> str:
    """Returns 'legal', 'noise', or 'continue'. Uses a single Groq call (fast, free).
    Falls back to 'legal' on any error so we never skip a real question."""
    history_ctx = ""
    if history:
        lines = []
        for msg in history[-6:]:
            role = msg.get("role", "")
            content = str(msg.get("content", ""))[:200]
            lines.append(f"{role}: {content}")
        history_ctx = "\n".join(lines)

    try:
        resp = groq_client.chat.completions.create(
            model=_GROQ_FAST_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Classify the user's latest message given conversation history.\n"
                        "Reply with ONE word only: legal | noise | continue\n\n"
                        "legal    = Vietnamese law question, even if casually phrased or elliptical "
                        "(e.g. 'thế còn người làm việc nặng nhọc?', 'điều đó quy định ở đâu?', "
                        "'luật nào mới nhất?')\n"
                        "noise    = greeting, chit-chat, thanks, weather, sports, or any off-topic "
                        "with no legal content (e.g. 'hôm nay thời tiết thế nào?')\n"
                        "continue = short acknowledgement only "
                        "(yes/no/done/okay/more/go on/tiếp/xong/understood) — NOT a new question\n\n"
                        "Rule: weather / daily-life / non-law → noise\n"
                        "Rule: asking where a rule is, how many days, which law → legal "
                        "(even if short or referring to prior turns)\n"
                        "Rule: if last assistant message was legal AND current message is a pure "
                        "ack with no question → continue\n"
                        "Rule: when unsure between noise and continue → continue\n"
                        "Rule: when unsure between legal and noise → legal if any legal intent, "
                        "else noise"
                    ),
                },
                {
                    "role": "user",
                    "content": f"HISTORY:\n{history_ctx}\n\nCURRENT MESSAGE: {question}"
                },
            ],
            max_tokens=128,
            temperature=0.0,
            timeout=10.0,
        )
        reply = _coerce_content(getattr(resp.choices[0].message, "content", None)).lower()
        try:
            from provider_health import record as _ph_record
            _ph_record("groq_classify", True)
        except Exception:
            pass
        if "noise" in reply:
            return "noise"
        if "continue" in reply:
            # "continue" is only valid when there is prior history to continue from.
            # With empty history there is nothing to continue — treat as "legal".
            if not history:
                return "legal"
            return "continue"
        return "legal"
    except Exception as exc:
        try:
            from provider_health import record as _ph_record
            _ph_record("groq_classify", False, f"{type(exc).__name__}: {exc}")
        except Exception:
            pass
        return "legal"


def _handle_noise(
    question: str,
    history: list[dict],
    model_selection: ProviderSelection | None = None,
) -> str:
    """Pure noise — greeting, off-topic. Groq only, no Google quota.

    With LM Studio picked, the local model answers with exactly the system
    prompt from Settings: that is how a local model is tried out.
    """
    if _is_local(model_selection):
        past = "".join(f"{m['role']}: {m['content'][:400]}\n" for m in history[-4:])
        result = _call_lmstudio(
            str(app_config.get()["lmstudio"].get("system_prompt") or ""),
            (f"Conversation so far:\n{past}\nCurrent message: {question}" if past else question),
        )
        return result["content"] if result["ok"] else f"[Error] {result['error']}"
    messages: list[dict] = [
        {
            "role": "system",
            "content": (
                "You are a Vietnamese legal assistant. The user sent a non-legal message. "
                "Reply briefly and friendly in the same language. "
                "If it's a greeting, greet back. "
                "Gently note you specialize in Vietnamese law if relevant. Max 2 sentences."
            ),
        }
    ]
    for msg in history[-4:]:
        messages.append({"role": msg["role"], "content": msg["content"][:200]})
    messages.append({"role": "user", "content": question})

    try:
        resp = groq_client.chat.completions.create(
            model=_GROQ_FAST_MODEL,
            messages=messages,
            max_tokens=256,
            temperature=0.7,
            timeout=15.0,
        )
        return _coerce_content(getattr(resp.choices[0].message, "content", None))
    except Exception:
        return "Xin chào! Tôi là trợ lý pháp lý Việt Nam. Bạn có câu hỏi về pháp luật không?"


def _handle_continue(question: str, history: list[dict]) -> str:
    """DEAD CODE — disabled 2026-08-11 (Campaign AF / Option A).

    WHY disabled: the continue path misrouted 3/4 new-legal elliptical
    questions (AD live test). It skipped retrieval and POST-02 entirely,
    and on 2026-08-11 answered T3 "Điều đó quy định ở đâu?" with
    "Điều 108" (parametric memory) when the correct provision is
    Điều 113 Bộ luật Lao động 2019 — zero citations, no flag.
    Safeguard was only a prompt to llama-3.1-8b-instant at temp 0.4.
    Classifier bias: short/ambiguous-after-legal → continue. Kept for
    archaeology; chat() no longer calls this. Route: continue → legal.
    """
    messages: list[dict] = [
        {
            "role": "system",
            "content": (
                "You are a Vietnamese legal assistant. The user sent a short follow-up. "
                "Respond naturally based on the conversation. "
                "If their intent is unclear, ask ONE short clarifying question. "
                "Never fabricate legal information not already in the history."
            ),
        }
    ]
    for msg in history[-8:]:
        messages.append({"role": msg["role"], "content": msg["content"][:400]})
    messages.append({"role": "user", "content": question})

    try:
        resp = groq_client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=messages,
            max_tokens=300,
            temperature=0.4,
            timeout=20.0,
        )
        return _coerce_content(getattr(resp.choices[0].message, "content", None))
    except Exception:
        return "Bạn muốn tôi giải thích thêm về điều gì?"


def _extract_json_payload(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    # Strip fenced code blocks if present.
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    # Fallback: parse first JSON object found.
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _normalize_verifier_result(
    parsed: dict[str, Any] | None,
    raw: str,
    verifier_model: str,
    fallback_error: str | None = None,
) -> dict[str, Any]:
    if not parsed:
        failures = [
            "Verifier returned non-JSON output; unable to parse structured verification."
        ]
        if fallback_error:
            failures.append(fallback_error)
        return {
            "verdict": "FAIL",
            "confidence": 0.0,
            "failures": failures,
            "missed_chunks": [],
            "raw": raw,
            "verifier_model": verifier_model,
        }

    verdict = str(parsed.get("verdict", "FAIL")).strip().upper()
    if verdict not in {"PASS", "PARTIAL", "FAIL"}:
        verdict = "FAIL"

    try:
        confidence = float(parsed.get("confidence", 0.0))
    except Exception:
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    failures_raw = parsed.get("failures", [])
    if not isinstance(failures_raw, list):
        failures_raw = [failures_raw] if failures_raw else []
    failures: list[str] = []
    for item in failures_raw:
        if isinstance(item, dict):
            parts = [
                str(item.get(key) or "").strip()
                for key in ("issue", "claim", "attribution", "accuracy", "detail")
                if str(item.get(key) or "").strip()
            ]
            text = " — ".join(parts) if parts else str(item).strip()
        else:
            text = str(item).strip()
        if text:
            failures.append(text)

    missed_raw = parsed.get("missed_chunks", [])
    if not isinstance(missed_raw, list):
        missed_raw = [str(missed_raw)] if missed_raw else []
    missed_chunks = [str(x).strip() for x in missed_raw if str(x).strip()]

    return {
        "verdict": verdict,
        "confidence": confidence,
        "failures": failures,
        "missed_chunks": missed_chunks,
        "raw": raw,
        "verifier_model": verifier_model,
    }


def verify_answer_structured(answer: str, chunks: list[dict], question: str) -> dict[str, Any]:
    """
    Single structured verification agent.
    Primary: Groq openai/gpt-oss-120b
    Fallback: Google gemini-3.1-flash-lite-preview via _google_pool.call
    Returns: { verdict, confidence, failures[], missed_chunks[], raw, verifier_model }
    """
    formatted_chunks = _format_chunks(chunks)
    user_prompt = (
        f"LEGAL QUERY:\n{question}\n\n"
        f"ANSWER TO VERIFY:\n{answer}\n\n"
        f"RETRIEVED CHUNKS:\n{formatted_chunks}\n\n"
        "Run the 5-step protocol exactly and output JSON only."
    )
    messages = [
        {"role": "system", "content": _SYS_VERIFIER},
        {"role": "user", "content": user_prompt},
    ]

    # Primary: Groq
    try:
        resp = groq_client.chat.completions.create(
            model=_GROQ_VERIFIER_MODEL,
            messages=messages,
            max_tokens=2200,
            temperature=0.0,
            timeout=120.0,
        )
        raw = _coerce_content(getattr(resp.choices[0].message, "content", None))
        parsed = _extract_json_payload(raw)
        try:
            from provider_health import record as _ph_record
            _ph_record("groq_verify", True)
        except Exception:
            pass
        return _normalize_verifier_result(parsed, raw, _GROQ_VERIFIER_MODEL)
    except Exception as exc:
        groq_err = f"{type(exc).__name__}: {exc}"
        _log.warning("[Verifier] Groq failed, falling back to Gemini Flash: %s", groq_err)
        try:
            from provider_health import record as _ph_record
            _ph_record("groq_verify", False, groq_err)
        except Exception:
            pass

    # Fallback: Google pool call on gemini-3.1-flash-lite-preview
    fallback = _google_pool.call(
        model_id="gemini-3.1-flash-lite-preview",
        messages=messages,
        max_tokens=2200,
        temperature=0.0,
        timeout=120.0,
        extra_kwargs={},
    )
    if fallback.get("ok"):
        raw_fb = str(fallback.get("content") or "")
        parsed_fb = _extract_json_payload(raw_fb)
        return _normalize_verifier_result(parsed_fb, raw_fb, "gemini-3.1-flash-lite-preview")

    fallback_err = fallback.get("error") or "Gemini fallback failed"
    return {
        "verdict": "FAIL",
        "confidence": 0.0,
        "failures": [
            "Structured verifier failed on both Groq and Gemini fallback.",
            str(fallback_err),
        ],
        "missed_chunks": [],
        "raw": "",
        "verifier_model": "none",
        "infra_failure": True,
    }


def ping_provider_models() -> None:
    """One live call per configured provider model. Log PASS/FAIL. Never raise."""
    seen: set[tuple[str, str]] = set()

    def _once(provider: str, model: str, ping) -> None:
        key = (provider, model)
        if not model or key in seen:
            return
        seen.add(key)
        label = f"[startup] {provider} {model}"
        try:
            ping()
            _log.info("%s PASS", label)
        except Exception as exc:
            _log.error("%s FAIL %s: %s", label, type(exc).__name__, exc)

    cfg = {}
    try:
        import app_config as _app_config

        cfg = _app_config.get() or {}
    except Exception:
        cfg = {}
    providers = cfg.get("providers") if isinstance(cfg, dict) else {}
    if not isinstance(providers, dict):
        providers = {}

    groq_cfg = str((providers.get("groq") or {}).get("model") or "").strip()
    google_cfg = str((providers.get("google") or {}).get("model") or "").strip()
    or_cfg = str((providers.get("openrouter") or {}).get("model") or "").strip()

    def _groq_ping(model_id: str):
        groq_client.chat.completions.create(
            model=model_id,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=8,
            temperature=0.0,
            timeout=8.0,
        )

    _once("Groq", _GROQ_FAST_MODEL, lambda: _groq_ping(_GROQ_FAST_MODEL))
    _once("Groq", _GROQ_VERIFIER_MODEL, lambda: _groq_ping(_GROQ_VERIFIER_MODEL))
    if groq_cfg:
        _once("Groq", groq_cfg, lambda m=groq_cfg: _groq_ping(m))

    google_model = google_cfg or "gemini-3.1-flash-lite-preview"

    def _google_ping() -> None:
        result = _google_pool.call(
            model_id=google_model,
            messages=[{"role": "user", "content": "Reply with the word ok."}],
            max_tokens=8,
            temperature=0.0,
            timeout=8.0,
            extra_kwargs={},
        )
        if not result.get("ok"):
            raise RuntimeError(result.get("error") or "Google ping failed")

    _once("Google", google_model, _google_ping)

    try:
        from rag import OPENROUTER_EMBED_MODEL, _OPENROUTER_EMBED_URL
        import requests as _requests
    except Exception as exc:
        _log.error("[startup] OpenRouter embed FAIL import: %s", exc)
        OPENROUTER_EMBED_MODEL = ""
        _OPENROUTER_EMBED_URL = ""
        _requests = None  # type: ignore

    embed_model = or_cfg or (OPENROUTER_EMBED_MODEL if OPENROUTER_EMBED_MODEL else "")

    def _or_embed_ping() -> None:
        if _requests is None:
            raise RuntimeError("requests unavailable")
        resp = _requests.post(
            _OPENROUTER_EMBED_URL,
            headers={
                "Authorization": f"Bearer {os.getenv('OPENROUTER_API_KEY', '')}",
                "Content-Type": "application/json",
            },
            json={"model": embed_model, "input": "ping"},
            timeout=8,
        )
        resp.raise_for_status()
        body = resp.json()
        vec = (body.get("data") or [{}])[0].get("embedding") or []
        if not vec:
            raise RuntimeError("OpenRouter embed returned empty vector")

    if embed_model:
        _once("OpenRouter", embed_model, _or_embed_ping)


def _faith_status_from_verify(verify_result: dict[str, Any]) -> str:
    """Map structured-verifier output → pipeline status.

    AO2: verifier_model ``none`` / infra_failure means the answer was never
    reviewed — that is UNVERIFIED (infrastructure), not FLAGGED (content).
    Genuine content FAIL still becomes FLAGGED (ship-with-warning).
    """
    verdict_map = {
        "PASS": "VERIFIED",
        "PARTIAL": "VERIFIED (partial)",
        "FAIL": "FLAGGED",
    }
    raw_verdict = str(verify_result.get("verdict", "FAIL")).strip().upper()
    verifier_model = str(verify_result.get("verifier_model") or "").strip().lower()
    failures = verify_result.get("failures") or []
    infra = bool(verify_result.get("infra_failure")) or verifier_model in {"", "none"}
    if not infra:
        for item in failures:
            text = str(item)
            if "Structured verifier failed on both" in text:
                infra = True
                break
    if infra and raw_verdict == "FAIL":
        return "UNVERIFIED"
    return verdict_map.get(raw_verdict, "FLAGGED")


# ─────────────────────────────────────────────────────────────────────────────
# Summary block
# ─────────────────────────────────────────────────────────────────────────────

def _build_summary_block(
    decider_model: str,
    faith: dict[str, Any],
    retry: bool = False,
    temp_warnings: list[str] = None,
) -> str:
    """Build the terminal/log summary block shown after every pipeline run.

    Benchmark table columns:
      Status, Confidence, Decider, Verifier, Failure count, Missed chunk count
    """
    failures = faith.get("failures", []) or []
    missed = faith.get("missed_chunks", []) or []
    status = faith.get("status", faith.get("verdict", "UNKNOWN"))
    lines = [
        "PIPELINE VERDICT:",
        f"  Status:      {status}",
        f"  Confidence:  {faith.get('confidence', 0):.2f}",
        f"  Decider:     {decider_model}",
        f"  Verifier:    {faith.get('verifier_model', 'unknown')}",
        f"  Failures:    {len(failures)}",
        f"  Missed:      {len(missed)}",
    ]
    if retry:
        lines.append("  Note:        Answer was revised after first-pass faithfulness failure")
    if failures:
        lines.append(f"  Top issue:   {str(failures[0])[:180]}")
    if temp_warnings:
        lines.append(f"  Temporality Warnings ({len(temp_warnings)}):")
        for tw in temp_warnings:
            lines.append(f"    - {tw}")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Main chat function
# ─────────────────────────────────────────────────────────────────────────────


# validate_citations_mechanical — re-exported from citation_validate (AV3).
# Live blocking gate: ID membership only. Do NOT adopt citable-only blocking.


# ── POST-02: so_hieu grounding (no-law-from-memory) ───────────────────────────
# Spec defect (guardrails.yaml POST-02): \d+/\d{4}/[A-ZĐ-]+ rejects Luật forms
# like 90/2015/QH13 (digits in the type segment) and truncates under findall.
# Do NOT use that pattern. Chair rules on amending the yaml; code uses this one.
#
# Accepts yearful forms (12/2022/NĐ-CP, 90/2015/QH13) and yearless VBHN
# (08/VBHN-BGTVT). Type segment may contain digits, hyphens, Đ, Ư, and Latin Eth.
_SO_HIEU_RE = re.compile(
    r"(?<![0-9A-Za-zĐđƯưÐð])"
    r"(\d+/(?:\d{2,4}/)?[A-ZĐƯÐ][A-ZĐƯÐ0-9]*(?:-[A-ZĐƯÐ0-9]+)*)"
    r"(?![0-9A-Za-zĐđƯưÐð])"
)
_SO_HIEU_IDENTITY_FIELDS = (
    "so_hieu",
    "so_ky_hieu",
    "doc_number",
    "document_number",
    "so_an_le",
)
_POST02_SELF_TEST_PROBES = (
    "01/2020/NĐ-CP",  # Đ-rule probe
    "12/2022/NĐ-CP",
    "21/2018/TT-BTNMT",
    "90/2015/QH13",
    "08/VBHN-BGTVT",
    "01/2008/NQLT-BLĐTBXH-BCA-BVHTTDL-UBTƯMTTQVN",
)


def _normalize_so_hieu_homoglyph(value: str) -> str:
    """Map Latin Eth (U+00D0/U+00F0) → Vietnamese Đ/đ (U+0110/U+0111)."""
    return (
        value.replace("\u00D0", "\u0110")  # Ð → Đ
        .replace("\u00F0", "\u0111")  # ð → đ
    )


_POST02_SELF_TEST_DONE = False


def post02_d_rule_self_test() -> None:
    """HALT if the extractor rejects any required probe (incl. Đ-rule). Runs once."""
    global _POST02_SELF_TEST_DONE
    if _POST02_SELF_TEST_DONE:
        return
    failures: list[str] = []
    for probe in _POST02_SELF_TEST_PROBES:
        found = _SO_HIEU_RE.findall(probe)
        if found != [probe]:
            failures.append(f"{probe!r} -> {found!r}")
    d_probe = "01/2020/NĐ-CP"
    d_ok = _SO_HIEU_RE.findall(d_probe) == [d_probe]
    _log.info(
        "POST02_D_RULE_SELF_TEST probe=%r pattern=%r PASS=%s",
        d_probe,
        _SO_HIEU_RE.pattern,
        d_ok,
    )
    if failures or not d_ok:
        _log.error("HALT: POST-02 self-test failed: %s", failures or [d_probe])
        raise SystemExit(2)
    _log.info("POST02_SELF_TEST_PASS probes=%s", ",".join(_POST02_SELF_TEST_PROBES))
    _POST02_SELF_TEST_DONE = True


def extract_so_hieu_identifiers(text: str) -> list[str]:
    """Extract số-hiệu-shaped tokens; preserve first-seen order; de-dupe by normalised form."""
    if not text:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _SO_HIEU_RE.finditer(text):
        raw = match.group(1)
        key = _normalize_so_hieu_homoglyph(raw)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(raw)
    return ordered


# ── AQ: event-date extraction (question only; never so_hieu years) ────────────
# Mask document identifiers first so "45/2019/QH14" / "01/2020/NĐ-CP" / truncated
# "Luật 45/2019" cannot be read as an event date. Then pull calendar dates,
# "năm YYYY", leftover years, and relative markers.

_AQ_CALENDAR_RE = re.compile(
    r"\b(\d{1,2})[/\-](\d{1,2})[/\-]((?:19|20)\d{2})\b"
    r"|"
    r"\b((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})\b"
)
_AQ_NAM_YEAR_RE = re.compile(
    r"\b(?:trong\s+năm|vào\s+năm|năm)\s+((?:19|20)\d{2})\b",
    re.IGNORECASE | re.UNICODE,
)
_AQ_BARE_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
# Truncated instrument stems the POST-02 regex does not consume (no type segment).
_AQ_TRUNCATED_SO_HIEU_RE = re.compile(r"\b\d+/\d{4}\b")
_AQ_DOC_META_SPAN_RE = re.compile(
    r"(?:có\s+)?hiệu\s+lực(?:\s+thi\s+hành)?(?:\s+(?:từ|kể\s+từ(?:\s+ngày)?|ngày))?[^\n,]{0,48}"
    r"|ban\s+hành[^\n,]{0,40}",
    re.IGNORECASE | re.UNICODE,
)
_AQ_RELATIVE_RE = re.compile(
    r"trước\s+đây|hồi\s+đó|lúc\s+ký\s+hợp\s+đồng|khi\s+đó",
    re.IGNORECASE | re.UNICODE,
)
_TEMPORAL_MISMATCH_HEADER = "⚠️ Sự kiện xảy ra trước ngày văn bản này có hiệu lực"
_TEMPORAL_PARTIAL_YEAR_HEADER = (
    "⚠️ Văn bản này có hiệu lực giữa năm được hỏi — "
    "chỉ áp dụng cho phần năm sau ngày hiệu lực"
)
_AQ_SELF_TEST_DONE = False


def _aq_mask_identifiers(question: str) -> str:
    """Blank so_hieu and truncated NN/YYYY stems; keep calendar DD/MM/YYYY intact."""
    text = _normalize_so_hieu_homoglyph(question or "")
    spans: list[tuple[int, int]] = []
    for m in _SO_HIEU_RE.finditer(text):
        spans.append((m.start(), m.end()))
    for m in _AQ_TRUNCATED_SO_HIEU_RE.finditer(text):
        # Skip if this 2-part token sits inside a 3-part calendar date already
        # matched, or inside a full so_hieu span.
        if any(s <= m.start() and m.end() <= e for s, e in spans):
            continue
        # Calendar dates are d/m/yyyy (three groups). Truncated so_hieu is n/yyyy.
        # If the match is immediately preceded by d/ it is the MM/YYYY of a calendar date.
        prev = text[max(0, m.start() - 3):m.start()]
        if re.search(r"\d{1,2}[/\-]$", prev):
            continue
        spans.append((m.start(), m.end()))
    if not spans:
        return text
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


def _aq_skip_doc_meta(text: str, start: int, end: int) -> bool:
    for m in _AQ_DOC_META_SPAN_RE.finditer(text):
        if m.start() <= start and end <= m.end():
            return True
    return False


def extract_event_temporal(question: str) -> dict[str, Any]:
    """Mechanical event-date extractor. Does not treat so_hieu years as events."""
    aq_temporal_self_test()
    raw = question or ""
    masked = _aq_mask_identifiers(raw)
    events: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []

    def _overlap(s: int, e: int) -> bool:
        return any(s < oe and e > os for os, oe in occupied)

    for m in _AQ_CALENDAR_RE.finditer(masked):
        if _aq_skip_doc_meta(masked, m.start(), m.end()) or _overlap(m.start(), m.end()):
            continue
        if m.group(1) is not None:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            y, mo, d = int(m.group(4)), int(m.group(5)), int(m.group(6))
        try:
            parsed = date(y, mo, d)
        except ValueError:
            continue
        events.append({
            "kind": "calendar",
            "raw": m.group(0),
            "date": parsed,
            "year": y,
            "grain": "day",
            "interval_start": parsed,
            "interval_end": parsed,
        })
        occupied.append((m.start(), m.end()))

    for m in _AQ_NAM_YEAR_RE.finditer(masked):
        if _aq_skip_doc_meta(masked, m.start(), m.end()) or _overlap(m.start(), m.end()):
            continue
        y = int(m.group(1))
        start, end = date(y, 1, 1), date(y, 12, 31)
        events.append({
            "kind": "nam_year",
            "raw": m.group(0),
            "date": start,
            "year": y,
            "grain": "year",
            "interval_start": start,
            "interval_end": end,
        })
        occupied.append((m.start(), m.end()))

    for m in _AQ_BARE_YEAR_RE.finditer(masked):
        if _aq_skip_doc_meta(masked, m.start(), m.end()) or _overlap(m.start(), m.end()):
            continue
        y = int(m.group(1))
        start, end = date(y, 1, 1), date(y, 12, 31)
        events.append({
            "kind": "bare_year",
            "raw": m.group(0),
            "date": start,
            "year": y,
            "grain": "year",
            "interval_start": start,
            "interval_end": end,
        })
        occupied.append((m.start(), m.end()))

    relatives: list[str] = []
    for m in _AQ_RELATIVE_RE.finditer(raw):
        relatives.append(m.group(0))

    comparable = [e for e in events if e.get("date")]
    return {
        "events": events,
        "relatives": relatives,
        "has_event_date": bool(comparable),
        "has_relative": bool(relatives),
        "carries_temporal": bool(comparable or relatives),
    }


def aq_temporal_self_test() -> None:
    """HALT if 01/2020/NĐ-CP (Đ-rule) or Luật 45/2019 is read as an event date."""
    global _AQ_SELF_TEST_DONE
    if _AQ_SELF_TEST_DONE:
        return
    d_probe = "01/2020/NĐ-CP"
    # Direct check without calling extract_event_temporal (avoids recursion).
    masked = _aq_mask_identifiers(d_probe)
    years = _AQ_BARE_YEAR_RE.findall(masked)
    nam = _AQ_NAM_YEAR_RE.findall(masked)
    cals = list(_AQ_CALENDAR_RE.finditer(masked))
    d_ok = not years and not nam and not cals
    _log.info(
        "AQ_TEMPORAL_D_RULE_SELF_TEST probe=%r masked=%r years=%r PASS=%s",
        d_probe,
        masked,
        years,
        d_ok,
    )
    failures: list[str] = []
    if not d_ok:
        failures.append(f"{d_probe!r} leaked years={years!r} nam={nam!r} cals={cals!r}")

    for probe in ("Luật 45/2019", "Luật 45/2019/QH14", "Điều 113"):
        masked_p = _aq_mask_identifiers(probe)
        leaked = _AQ_BARE_YEAR_RE.findall(masked_p) or _AQ_NAM_YEAR_RE.findall(masked_p)
        if leaked:
            failures.append(f"{probe!r} leaked {leaked!r}")

    # Positive: event year must survive
    pos_masked = _aq_mask_identifiers(
        "Theo Bộ luật Lao động số 45/2019/QH14, trong năm 2019 người lao động được nghỉ?"
    )
    pos_nam = _AQ_NAM_YEAR_RE.findall(pos_masked)
    if pos_nam != ["2019"]:
        failures.append(f"positive năm 2019 missed: {pos_nam!r} masked={pos_masked!r}")

    if failures:
        _log.error("HALT: AQ temporal self-test failed: %s", failures)
        raise SystemExit(2)
    _log.info("AQ_TEMPORAL_SELF_TEST_PASS")
    _AQ_SELF_TEST_DONE = True


def _aq_jsonable_event(ev: dict[str, Any]) -> dict[str, Any]:
    out = dict(ev)
    for key in ("date", "interval_start", "interval_end"):
        val = out.get(key)
        if isinstance(val, date):
            out[key] = val.isoformat()
    return out


def _aq_event_interval(ev: dict[str, Any]) -> tuple[date, date, str]:
    """Year mentions are a closed interval; calendar dates are a point."""
    grain = ev.get("grain")
    start, end = ev.get("interval_start"), ev.get("interval_end")
    if grain == "year" and isinstance(start, date) and isinstance(end, date):
        return start, end, "year"
    if ev.get("kind") in ("nam_year", "bare_year") and ev.get("year"):
        y = int(ev["year"])
        return date(y, 1, 1), date(y, 12, 31), "year"
    ev_date: date = ev["date"]
    return ev_date, ev_date, "day"


def _aq_classify_vs_effective(ev: dict[str, Any], eff: date) -> str | None:
    """mismatch | partial | None. Year grain: flag mismatch only if law starts after Dec 31."""
    start, end, grain = _aq_event_interval(ev)
    if grain == "year":
        if eff > end:
            return "mismatch"
        if start < eff <= end:
            return "partial"
        return None
    if start < eff:
        return "mismatch"
    return None


def check_temporal_mismatch(
    question: str,
    chunks: list[dict] | None,
) -> dict[str, Any]:
    """Observe-only: event date/interval vs chunk effective_date.

    Year mentions are [YYYY-01-01, YYYY-12-31]. Mismatch only if the law
    could not apply at any point in that year (effective after Dec 31).
    Effective date inside the year → temporal_partial_year.

    Does not block, filter, or reorder. Same discipline as POST-02.
    """
    extracted = extract_event_temporal(question)
    comparable = [e for e in extracted.get("events") or [] if e.get("date")]
    mismatches: list[dict[str, Any]] = []
    partials: list[dict[str, Any]] = []
    for chunk in chunks or []:
        eff_raw = (
            chunk.get("effective_date")
            or chunk.get("ngay_co_hieu_luc")
            or chunk.get("ngay_hieu_luc")
            or ""
        )
        eff = _parse_legal_date(eff_raw)
        if eff is None or not comparable:
            continue
        chunk_cls: str | None = None
        chunk_rec: dict[str, Any] | None = None
        for ev in comparable:
            cls = _aq_classify_vs_effective(ev, eff)
            if cls is None:
                continue
            start, end, grain = _aq_event_interval(ev)
            rec = {
                "chunk_id": chunk.get("chunk_id"),
                "event_date": ev["date"].isoformat() if isinstance(ev.get("date"), date) else ev.get("date"),
                "event_raw": ev.get("raw"),
                "event_kind": ev.get("kind"),
                "grain": grain,
                "interval_start": start.isoformat(),
                "interval_end": end.isoformat(),
                "effective_date": str(eff_raw),
                "effective_parsed": eff.isoformat(),
            }
            if cls == "mismatch":
                chunk_cls = "mismatch"
                chunk_rec = rec
                break
            if cls == "partial" and chunk_cls is None:
                chunk_cls = "partial"
                chunk_rec = rec
        if chunk_cls == "mismatch" and chunk_rec:
            mismatches.append(chunk_rec)
        elif chunk_cls == "partial" and chunk_rec:
            partials.append(chunk_rec)
    return {
        "event_refs": [_aq_jsonable_event(e) for e in (extracted.get("events") or [])],
        "relatives": extracted.get("relatives") or [],
        "has_event_date": extracted.get("has_event_date"),
        "mismatches": mismatches,
        "partial_year": partials,
        "temporal_mismatch": bool(mismatches),
        "temporal_partial_year": bool(partials),
        "mode": "observe_flag_only",
    }


def apply_temporal_mismatch_headers(
    chunks: list[dict] | None,
    mismatch: dict[str, Any],
) -> None:
    """Annotate mismatched / partial-year chunks' meta_header. In-place; no reorder/drop."""
    mismatch_ids = {
        m.get("chunk_id") for m in (mismatch.get("mismatches") or []) if m.get("chunk_id")
    }
    partial_ids = {
        m.get("chunk_id") for m in (mismatch.get("partial_year") or []) if m.get("chunk_id")
    } - mismatch_ids
    if not mismatch_ids and not partial_ids:
        return
    for chunk in chunks or []:
        cid = chunk.get("chunk_id")
        meta = str(chunk.get("meta_header") or "")
        if cid in mismatch_ids:
            if _TEMPORAL_MISMATCH_HEADER in meta:
                continue
            chunk["meta_header"] = (
                f"{meta} | {_TEMPORAL_MISMATCH_HEADER}" if meta else _TEMPORAL_MISMATCH_HEADER
            )
        elif cid in partial_ids:
            if _TEMPORAL_PARTIAL_YEAR_HEADER in meta:
                continue
            chunk["meta_header"] = (
                f"{meta} | {_TEMPORAL_PARTIAL_YEAR_HEADER}" if meta else _TEMPORAL_PARTIAL_YEAR_HEADER
            )


def _chunk_grounding_corpus(chunk: dict) -> str:
    parts: list[str] = []
    text = chunk.get("text")
    if isinstance(text, str) and text:
        parts.append(text)
    for field in _SO_HIEU_IDENTITY_FIELDS:
        value = chunk.get(field)
        if value is None:
            continue
        s = str(value).strip()
        if s:
            parts.append(s)
    return "\n".join(parts)


def check_so_hieu_grounding(answer: str, chunks: list[dict]) -> dict:
    """
    POST-02 observe mode: every so_hieu in the answer must appear in the
    concatenated text OR identity payload fields of ANY retrieved chunk.
    Flag-only — never blocks, never retries.
    """
    post02_d_rule_self_test()
    found = extract_so_hieu_identifiers(answer or "")
    evidence_raw = "\n".join(_chunk_grounding_corpus(c) for c in (chunks or []) if isinstance(c, dict))
    evidence_norm = _normalize_so_hieu_homoglyph(evidence_raw)
    grounded: list[str] = []
    ungrounded: list[str] = []
    for ident in found:
        needle = _normalize_so_hieu_homoglyph(ident)
        if needle and needle in evidence_norm:
            grounded.append(ident)
        else:
            ungrounded.append(ident)
    result = {
        "identifiers_found": found,
        "identifiers_grounded": grounded,
        "identifiers_ungrounded": ungrounded,
        "memory_leak_citation": bool(ungrounded),
        "mode": "observe_flag_only",
    }
    _log.info(
        "POST02_REPORT found=%s grounded=%s ungrounded=%s ungrounded_ids=%r",
        len(found),
        len(grounded),
        len(ungrounded),
        ungrounded,
    )
    return result


# ── AG2 (2026-08-11): article-number grounding (ungrounded_article_citation) ──
# Separate from memory_leak_citation (so_hieu). Flag-only — never blocks/retries.
# Patterns: "Điều N", "Điều N Khoản M", "Khoản M Điều N", letter suffixes (30a).
_ARTICLE_REF_RE = re.compile(
    r"(?:"
    r"Điều\s+(\d+[a-zA-ZđĐ]?)\s*(?:Khoản\s+\d+[a-zA-Z]?)?"
    r"|"
    r"Khoản\s+\d+[a-zA-Z]?\s+Điều\s+(\d+[a-zA-ZđĐ]?)"
    r")",
    re.IGNORECASE | re.UNICODE,
)
_ARTICLE_PAYLOAD_FIELDS = ("dieu_range", "dieu_so", "article_value")

# AH1/AJ1: denial phrases — exemption is SENTENCE-scoped only.
# AJ1 (2026-08-12): widened from harness refusal phrasing (AI2 gap probes).
_ARTICLE_DENIAL_RE = re.compile(
    r"không\s+có|không\s+tìm\s+thấy|chưa\s+được\s+cung\s+cấp|"
    r"không\s+thể\s+cung\s+cấp|"
    r"không\s+tồn\s+tại\s+trong|không\s+nằm\s+trong|"
    r"không\s+được\s+cung\s+cấp|không\s+tìm\s+được|"
    r"không\s+chứa|không\s+thấy\s+trong|"
    r"không\s+có\s+nguồn\s+nào\s+chứa|"
    r"không\s+có\s+đoạn\s+văn\s+bản\s+nào\s+chứa|"
    r"không\s+chứa\s+nội\s+dung\s+của|"
    r"không\s+chứa\s+thông\s+tin\s+về|"
    r"không\s+bao\s+gồm\s+nội\s+dung\s+của|"
    r"không\s+liên\s+quan\s+đến|"
    r"không\s+thuộc|"
    r"chỉ\s+bao\s+gồm\s+các\s+điều\s+luật\s+từ|"
    r"chỉ\s+chứa\s+nội\s+dung\s+của\s+các\s+điều",
    re.IGNORECASE | re.UNICODE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…\n])\s+")

# AK1 (2026-08-12): scope article grounding to ANSWER section (same boundary as AR1 chips).
_ANSWER_SECTION_RE = re.compile(
    r"ANSWER:\s*(.*?)(?=\n\n(?:CITATIONS:|CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)",
    re.DOTALL | re.IGNORECASE,
)
_SECTION_MARKER_RE = re.compile(
    r"(?:^|\n)\s*(REASONING:|ANSWER:|CITATIONS:)\s*",
    re.IGNORECASE | re.MULTILINE,
)


def _answer_text_for_article_grounding(answer: str) -> tuple[str, str]:
    """Return (text_to_check, scope). scope is answer_section or whole_body."""
    if not isinstance(answer, str) or not answer.strip():
        return "", "whole_body"
    if _SECTION_MARKER_RE.search(answer):
        match = _ANSWER_SECTION_RE.search(answer)
        if match:
            return match.group(1).strip(), "answer_section"
    return answer, "whole_body"


def extract_article_references(text: str) -> list[str]:
    """Extract Điều N references; preserve first-seen order; de-dupe by normalised key."""
    if not text:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _ARTICLE_REF_RE.finditer(text):
        raw_num = match.group(1) or match.group(2)
        if not raw_num:
            continue
        # Canonical display form; key folds Latin Eth and case
        display = f"Điều {raw_num}"
        key = _normalize_so_hieu_homoglyph(display).casefold()
        if key in seen:
            continue
        seen.add(key)
        ordered.append(display)
    return ordered


def _parse_article_token(token: str) -> tuple[int, str] | None:
    """Parse '113' / '30a' / 'Điều 113' → (number, suffix_lower)."""
    s = _normalize_so_hieu_homoglyph(token or "").strip()
    s = re.sub(r"^điều\s+", "", s, flags=re.IGNORECASE | re.UNICODE).strip()
    m = re.fullmatch(r"(\d+)([a-zđ]?)", s.casefold())
    if not m:
        return None
    return int(m.group(1)), m.group(2)


def _article_value_covers(article_token: str, value: str) -> bool:
    """True if payload value (single or start-end range) covers the article."""
    target = _parse_article_token(article_token)
    if target is None or not value:
        return False
    target_number, target_suffix = target
    value_norm = _normalize_so_hieu_homoglyph(str(value)).strip().casefold()

    single = re.fullmatch(r"(\d+)([a-zđ]?)", value_norm)
    if single:
        sn, ss = int(single.group(1)), single.group(2)
        if target_suffix:
            return sn == target_number and ss == target_suffix
        return sn == target_number and not ss

    range_m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", value_norm)
    if range_m and not target_suffix:
        start, end = int(range_m.group(1)), int(range_m.group(2))
        if start <= end:
            return start <= target_number <= end
        # reversed range: only exact start counts (matches rag._article_value_match_key)
        return start == target_number
    return False


def _chunk_covers_article(chunk: dict, article_display: str) -> bool:
    """Ground against chunk text AND dieu_range / dieu_so / article_value."""
    parsed = _parse_article_token(article_display)
    if parsed is None:
        return False
    number, suffix = parsed
    # Text: "Điều 113" / "Điều 30a" (suffix optional on bare digit claims)
    text = _normalize_so_hieu_homoglyph(str(chunk.get("text") or ""))
    if suffix:
        pat = re.compile(
            rf"Điều\s+{number}{re.escape(suffix)}\b",
            re.IGNORECASE | re.UNICODE,
        )
    else:
        # bare "Điều 113" — do not match "Điều 1130"
        pat = re.compile(
            rf"Điều\s+{number}(?![0-9a-zđ])",
            re.IGNORECASE | re.UNICODE,
        )
    if pat.search(text):
        return True
    for field in _ARTICLE_PAYLOAD_FIELDS:
        val = chunk.get(field)
        if val is None or val == "":
            continue
        if _article_value_covers(article_display, str(val)):
            return True
    return False


def _split_sentences(text: str) -> list[str]:
    parts = _SENTENCE_SPLIT_RE.split(text or "")
    return [p.strip() for p in parts if p and p.strip()]


def _sentence_mentions_article(sentence: str, article_display: str) -> bool:
    parsed = _parse_article_token(article_display)
    if parsed is None:
        return False
    number, suffix = parsed
    if suffix:
        pat = re.compile(
            rf"Điều\s+{number}{re.escape(suffix)}\b",
            re.IGNORECASE | re.UNICODE,
        )
    else:
        pat = re.compile(
            rf"Điều\s+{number}(?![0-9a-zđ])",
            re.IGNORECASE | re.UNICODE,
        )
    return bool(pat.search(_normalize_so_hieu_homoglyph(sentence)))


def _is_article_denial_sentence(sentence: str) -> bool:
    """True if the sentence denies presence of content (AH1 refusal exemption)."""
    return bool(_ARTICLE_DENIAL_RE.search(sentence or ""))


# CC1 (2026-08-20): REF-05-style referral is not content attribution.
# Do not widen _ARTICLE_DENIAL_RE — referrals are a separate class.
_ARTICLE_REFERRAL_RE = re.compile(
    r"\b(?:tra\s+cứu|tìm\s+kiếm|truy\s+xuất|cần\s+bổ\s+sung|"
    r"consult|retrieve|obtain)\b",
    re.IGNORECASE | re.UNICODE,
)


def _is_article_referral_sentence(sentence: str) -> bool:
    """True if the sentence directs the reader to look elsewhere (REF-05)."""
    return bool(_ARTICLE_REFERRAL_RE.search(sentence or ""))


def _sentence_attributes_article_content(sentence: str, article_display: str) -> bool:
    """
    True when a sentence naming the article attributes substantive content to it.
    Denials and pure referrals do not count.
    """
    if not _sentence_mentions_article(sentence, article_display):
        return False
    if _is_article_denial_sentence(sentence):
        return False
    if _is_article_referral_sentence(sentence):
        return False
    return True


def check_article_grounding(answer: str, chunks: list[dict]) -> dict:
    """
    AG2/AH1/AK1/CC1 observe mode: every Điều N in the user-facing ANSWER section
    must be covered by at least one retrieved chunk (text OR dieu_range/dieu_so/
    article_value), unless CC1 refusal exemption applies: at least one naming
    sentence denies presence AND no naming sentence attributes substantive
    content (denials and REF-05 referrals do not count as attribution).
    AK1: when REASONING:/ANSWER:/CITATIONS: markers exist, check ANSWER only;
    REASONING may name absent articles without flagging. Unmarked answers fall
    back to whole-body check. Flag-only — never blocks, never retries.
    """
    post02_d_rule_self_test()
    check_text, scope = _answer_text_for_article_grounding(answer or "")
    found = extract_article_references(check_text)
    grounded: list[str] = []
    ungrounded: list[str] = []
    exempted_refusal: list[str] = []
    safe_chunks = [c for c in (chunks or []) if isinstance(c, dict)]
    sentences = _split_sentences(check_text)
    for art in found:
        if any(_chunk_covers_article(c, art) for c in safe_chunks):
            grounded.append(art)
            continue
        sents_with = [s for s in sentences if _sentence_mentions_article(s, art)]
        # CC1: ≥1 denial naming it, and no substantive attribution → exempt
        has_denial = any(_is_article_denial_sentence(s) for s in sents_with)
        has_content = any(
            _sentence_attributes_article_content(s, art) for s in sents_with
        )
        if sents_with and has_denial and not has_content:
            exempted_refusal.append(art)
            continue
        ungrounded.append(art)
    result = {
        "articles_found": found,
        "articles_grounded": grounded,
        "articles_ungrounded": ungrounded,
        "articles_exempted_refusal": exempted_refusal,
        "ungrounded_article_citation": bool(ungrounded),
        "check_scope": scope,
        "mode": "observe_flag_only",
    }
    _log.info(
        "POST02_ARTICLE_REPORT found=%s grounded=%s ungrounded=%s "
        "exempted_refusal=%s ungrounded_arts=%r",
        len(found),
        len(grounded),
        len(ungrounded),
        len(exempted_refusal),
        ungrounded,
    )
    return result


# ── BT2 (2026-08-20): named procedural-entity grounding ──
# Answer-only, exact-normalized support, observe-only. This deliberately does
# not use fuzzy aliases: an inferred alias would turn the guard into another
# source of unsupported claims.
_ENTITY_GENERIC_PHRASES = (
    "cơ quan có thẩm quyền",
    "cơ quan nhà nước có thẩm quyền",
    "tòa án",
    "trọng tài",
    "cơ quan tiến hành tố tụng",
    "cơ quan quản lý nhà nước",
    "cơ quan giải quyết tranh chấp",
    "luật sư",
    "công chứng viên",
    "chấp hành viên",
    "đơn",
    "hồ sơ",
    "tờ khai",
    "biểu mẫu",
)
_ENTITY_GENERIC_NORMALIZED = {
    unicodedata.normalize("NFC", phrase).casefold() for phrase in _ENTITY_GENERIC_PHRASES
}
_ENTITY_GENERIC_RE = re.compile(
    r"\b(?:cơ quan nhà nước có thẩm quyền|cơ quan có thẩm quyền|"
    r"cơ quan tiến hành tố tụng|cơ quan quản lý nhà nước|"
    r"cơ quan giải quyết tranh chấp|Tòa án|Trọng tài|"
    r"luật sư|công chứng viên|chấp hành viên|"
    r"đơn|hồ sơ|tờ khai|biểu mẫu)\b",
    re.IGNORECASE | re.UNICODE,
)
_ENTITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "body_or_office",
        re.compile(
            r"\bVăn phòng Đăng ký đất đai(?:\s+(?:tỉnh|thành phố|Chi nhánh)\s+[^,.;:\n()]{1,70})?",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "body_or_office",
        re.compile(
            r"\b(?:Bộ phận một cửa|Bộ phận tiếp nhận và trả kết quả|"
            r"Cổng Dịch vụ công(?: quốc gia)?|Cơ quan thi hành án dân sự)\b",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "body_or_office",
        re.compile(
            r"\b(?:Tòa án nhân dân|Viện kiểm sát nhân dân|"
            r"Ủy ban nhân dân|Hội đồng nhân dân)\s+"
            r"(?:tối cao|cấp cao(?: tại)?|tỉnh|thành phố|quận|huyện|thị xã|xã|phường|thị trấn)"
            r"(?:\s+[^,.;:\n()]{1,60})?",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "body_or_office",
        re.compile(
            # "Ban" is the only ambiguous head in this list: it can be the
            # organization noun in "Ban quản lý" or the verb in "Ban hành".
            # The other heads are institutional nouns in this capitalized
            # answer-text position. Keep noun-headed Ban; reject verb Ban hành.
            r"\b(?:Bộ(?!\s+luật\b)|Sở|Cục|Chi cục|Phòng|Ban(?!\s+hành\b)|Trung tâm|Văn phòng)\s+"
            r"[^,.;:\n()]{2,80}",
            re.UNICODE,
        ),
    ),
    (
        "form",
        re.compile(
            r"\b(?:Mẫu|Biểu mẫu)\s+số\s+[0-9A-ZĐ][0-9A-ZĐ._/-]{0,30}",
            re.IGNORECASE | re.UNICODE,
        ),
    ),
    (
        "contact_point",
        re.compile(r"\bhttps?://[^\s<>\])}\"']+|\bwww\.[^\s<>\])}\"']+", re.IGNORECASE),
    ),
    (
        "contact_point",
        re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
    ),
    (
        "contact_point",
        re.compile(
            r"(?:(?i:\b(?:điện thoại|hotline|liên hệ)\s*[:\-]?\s*))"
            r"(?:\+?84|0)[\d .()-]{8,16}",
            re.UNICODE,
        ),
    ),
    (
        "address",
        re.compile(
            # "địa chỉ" is only a label. Require a concrete postal shape:
            # either a street/building number plus a street/locality marker,
            # or a lower-level locality plus a second administrative level.
            r"(?:(?i:\bđịa chỉ\s*[:\-]?\s*))"
            r"(?:(?=[^.;\n]{0,120}\d)(?=[^.;\n]{0,120}(?:"
            r"\b(?:đường|phố|ngõ|ngách|hẻm|đại lộ|quốc lộ|tỉnh lộ)\b|"
            r",\s*(?:phường|xã|thị trấn|quận|huyện|thị xã|tỉnh|thành phố)\b))"
            r"|(?=[^.;\n]{0,120}\b(?:thôn|ấp|bản|tổ|khu phố)\b)"
            r"(?=[^.;\n]{0,120},\s*(?:xã|phường|thị trấn|quận|huyện|thị xã|tỉnh|thành phố)\b))"
            r"[^.;\n]{4,120}",
            re.UNICODE,
        ),
    ),
)
_ENTITY_BOUNDARY_TERMS = (
    # User-identified predicate/connective boundaries.
    "trước",
    "vận hành",
    "chỉ",
    "ban hành",
    "hoặc",
    "và",
    "để",
    "theo",
    "khi",
    # Existing predicate boundaries retained from BT plus ordinary clause
    # connectives needed to stop the same kind of over-capture.
    "có",
    "phải",
    "được",
    "là",
    "sẽ",
    "thì",
    "nơi",
    "nhằm",
    "tiếp nhận",
    "giải quyết",
    "thực hiện",
    "cung cấp",
    "yêu cầu",
    "trong trường hợp",
    "nếu",
    "nhưng",
    "mà",
    "vì",
    "do",
)
_ENTITY_TRAILING_CLAUSE_RE = re.compile(
    r"\s+(?:"
    + "|".join(
        re.escape(term)
        for term in sorted(_ENTITY_BOUNDARY_TERMS, key=len, reverse=True)
    )
    + r")\b.*$",
    re.IGNORECASE | re.UNICODE,
)
_ENTITY_CHUNK_BOUNDARY_RE = re.compile(r"\s*\[CHUNK_", re.IGNORECASE | re.UNICODE)


def _normalize_entity_text(value: str) -> str:
    text = unicodedata.normalize("NFC", value or "")
    text = text.translate(
        str.maketrans(
            {"–": "-", "—": "-", "−": "-", "‘": "'", "’": "'", "“": '"', "”": '"'}
        )
    )
    text = re.sub(r"\s+", " ", text).strip(" \t\r\n,.;:()[]{}\"'")
    return text.casefold()


def _trim_entity_surface(value: str) -> str:
    text = re.sub(r"\s+", " ", value or "").strip()
    # Citation syntax is never part of the named entity immediately before it.
    text = _ENTITY_CHUNK_BOUNDARY_RE.split(text, maxsplit=1)[0]
    text = _ENTITY_TRAILING_CLAUSE_RE.sub("", text).strip(" \t\r\n,.;:()[]{}\"'")
    return text


def extract_named_procedural_entities(text: str) -> tuple[list[dict], list[str]]:
    """Conservatively extract named procedural entities from user-facing text."""
    candidates: list[dict] = []
    exempted: list[str] = []
    seen: set[tuple[str, str]] = set()
    for match in _ENTITY_GENERIC_RE.finditer(text or ""):
        # Generic controls are exact phrases; do not apply the named-entity
        # trailing-clause trimmer ("có" is part of "có thẩm quyền").
        surface = re.sub(r"\s+", " ", match.group(0)).strip()
        norm = _normalize_entity_text(surface)
        if norm in _ENTITY_GENERIC_NORMALIZED:
            if surface and surface not in exempted:
                exempted.append(surface)
    for category, pattern in _ENTITY_PATTERNS:
        for match in pattern.finditer(text or ""):
            surface = _trim_entity_surface(match.group(0))
            norm = _normalize_entity_text(surface)
            if not norm or norm in _ENTITY_GENERIC_NORMALIZED:
                if surface and surface not in exempted:
                    exempted.append(surface)
                continue
            key = (category, norm)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(
                {
                    "category": category,
                    "surface": surface,
                    "normalized": norm,
                    "start": match.start(),
                    "end": match.start() + len(surface),
                }
            )
    candidates.sort(key=lambda item: (int(item["start"]), -len(str(item["surface"]))))
    return candidates, exempted


def _entity_support_corpus(chunks: list[dict]) -> str:
    """Only evidence actually passed to generation: chunk text + meta_header."""
    parts: list[str] = []
    for chunk in chunks or []:
        if not isinstance(chunk, dict):
            continue
        for field in ("text", "meta_header"):
            value = chunk.get(field)
            if isinstance(value, str) and value.strip():
                parts.append(value)
    return "\n".join(parts)


def check_entity_grounding(answer: str, chunks: list[dict]) -> dict:
    """BT2 observe guard: named procedural entities need exact retrieved support."""
    check_text, scope = _answer_text_for_article_grounding(answer or "")
    found, exempted = extract_named_procedural_entities(check_text)
    support_norm = _normalize_entity_text(_entity_support_corpus(chunks or []))
    grounded: list[dict] = []
    ungrounded: list[dict] = []
    for item in found:
        if item["normalized"] and item["normalized"] in support_norm:
            grounded.append(item)
        else:
            ungrounded.append(item)
    result = {
        "entities_found": found,
        "entities_grounded": grounded,
        "entities_ungrounded": ungrounded,
        "entities_exempted_generic": exempted,
        "ungrounded_entity_reference": bool(ungrounded),
        "check_scope": scope,
        "support_fields": ["text", "meta_header"],
        "mode": "observe_flag_only",
    }
    _log.info(
        "BT2_ENTITY_REPORT found=%s grounded=%s ungrounded=%s exempted=%s ungrounded_entities=%r",
        len(found),
        len(grounded),
        len(ungrounded),
        len(exempted),
        [item.get("surface") for item in ungrounded],
    )
    return result


def check_temporality(cited_chunks: list[dict], query: str) -> list[str]:
    warnings = []
    year_matches = re.findall(r'\b(19\d{2}|20\d{2})\b', query)
    
    explicit_year = None
    if year_matches:
        explicit_year = int(year_matches[0])
        
    for c in cited_chunks:
        chunk_id = c.get("chunk_id", "?")
        eff_date_str = c.get("effective_date") or c.get("ngay_co_hieu_luc")
        status = c.get("status", "")
        
        is_repealed = False
        if status and any(word in str(status).lower() for word in ["hết hiệu lực toàn bộ", "het hieu luc toan bo", "repealed", "expired"]):
            is_repealed = True
            
        if explicit_year is not None:
            if eff_date_str:
                eff_year_match = re.match(r'^(\d{4})', str(eff_date_str))
                if eff_year_match:
                    eff_year = int(eff_year_match.group(1))
                    if eff_year > explicit_year:
                        warnings.append(
                            f"Cited document {chunk_id} became effective in {eff_date_str}, "
                            f"which is after the target year {explicit_year}."
                        )
            if is_repealed:
                warnings.append(
                    f"Cited document {chunk_id} is marked as repealed/expired ('{status}')."
                )
        else:
            if is_repealed:
                warnings.append(
                    f"Cited document {chunk_id} is marked as repealed/expired ('{status}')."
                )
                
    return warnings


def chat(
    question: str,
    verbose: bool = True,
    top_k: int = CHUNK_LIMIT,
    history: list[dict] | None = None,
    model_selection: ProviderSelection | None = None,
    billboard_doc: str | None = None,
    relevance_threshold: float | None = None,
) -> ChatResult:
    """Answer one question and return it together with this run's run_log.

    DF-H3: the run_log is returned by value, not left for the caller to find on
    disk. Every return path — noise short-circuit, retrieval failure, decider
    failure, success — carries the exact dict that describes that invocation.
    """
    if billboard_doc and str(billboard_doc).strip():
        raise RuntimeError(
            "Uploads are not legal sources. The billboard_doc route has been retired; "
            "user-supplied text must not become a citable corpus chunk."
        )
    t_start = time.perf_counter()

    if history is None:
        history = _conversation_history

    # ── Pre-RAG routing ──────────────────────────────────────────────────────
    query_type = _classify_query(question, history)
    if query_type == "noise":
        noise_answer = _handle_noise(question, history, model_selection)
        if noise_answer.startswith("[Error]"):
            err_log = {"timestamp": datetime.now().isoformat(), "question": question,
                       "query_type": "noise", "error": noise_answer[8:], "final_answer": ""}
            return ChatResult(answer=noise_answer, run_log=err_log, log_path=_save_log(err_log))
        history.append({"role": "user", "content": question})
        history.append({
            "role": "assistant",
            "content": noise_answer,
            "verdict": "NOISE_BYPASS",
        })
        while len(history) > HISTORY_MAX_TURNS * 2:
            history.pop(0)
        # BG3: record classifier noise without running retrieval / verifier.
        noise_log: dict[str, Any] = {
            "timestamp": datetime.now().isoformat(),
            "question": question,
            "query_type": "noise",
            "classifier_label": "noise",
            "pipeline": "noise-short-circuit",
            "final_answer": noise_answer,
            "faithfulness": {
                "status": "NOISE_BYPASS",
                "confidence": 1.0,
                "verifier_model": "none",
            },
        }
        noise_log_path = _save_log(noise_log)
        if verbose:
            print(f"[NOISE] {noise_answer[:80]}")
        return ChatResult(
            answer=noise_answer, run_log=noise_log, log_path=noise_log_path
        )

    # AF1 (2026-08-11): continue path removed. Classifier may still emit
    # "continue" but every non-noise turn goes through full RAG + POST-02.
    # See _handle_continue docstring for the WHY (Điều 108 hallucination).
    if query_type == "continue":
        query_type = "legal"

    run_log: dict[str, Any] = {
        "timestamp": datetime.now().isoformat(),
        "question": question,
        "query_type": query_type,
        "history_turns": len(history) // 2,
        "model_selection": model_selection or {"provider": "auto", "model": ""},
        "pipeline": "law-rag-single-decider-v4",
        "rag_log": "",
        "retrieved_chunks": [],
        "decider": {},
        "faithfulness": {},
        "retry": False,
        "final_answer": "",
    }

    sep = "=" * 72

    if verbose:
        print(f"\n{sep}")
        print(f"[INPUT] {question}")
        print(sep)

    # ── Step 1: RAG retrieval ────────────────────────────────────────────────
    retrieval_query = question
    enrichment_fired = False
    if _history_enrichment_enabled():
        retrieval_query, enrichment_fired = enrich_retrieval_query(question, history)
    run_log["retrieval_query_original"] = question
    run_log["retrieval_query_enriched"] = retrieval_query if enrichment_fired else None
    run_log["history_enrichment"] = enrichment_fired

    if verbose:
        print("\n[Step 1 - RAG Retrieval]")
        if enrichment_fired:
            print(f"  [AM2 enrich] {retrieval_query[:120]}")
    t0 = time.perf_counter()
    rag_stage_timing_ms: dict[str, float] = {}
    generation_ms = 0.0
    faithfulness_ms = 0.0
    citation_post02_ms = 0.0
    try:
        (
            chunks,
            rag_log,
            is_noise,
            relevance_score,
            article_not_in_document,
            article_lookup_case,
            retrieval_method,
            embed_backend_used,
            rag_stage_timing_ms,
            article_lookup_instrument,
            article_lookup_article,
        ) = _retrieve(
            retrieval_query,
            top_k=top_k,
            billboard_doc=billboard_doc,
            relevance_threshold=relevance_threshold,
        )
    except Exception as exc:
        err = f"RAG retrieval failed: {type(exc).__name__}: {exc}"
        _log.error(err)
        run_log["error"] = err
        run_log["total_seconds"] = round(time.perf_counter() - t_start, 2)
        log_path = _save_log(run_log)
        return ChatResult(
            answer=f"[Error] {err}", run_log=run_log, log_path=log_path
        )
    retrieve_secs = round(time.perf_counter() - t0, 2)
    run_log["rag_log"] = rag_log
    run_log["retrieved_chunks"] = chunks
    run_log["is_noise"] = is_noise
    run_log["relevance_score"] = relevance_score
    # Signal plumbing: Case B article-lookup flags (do not alter retrieval/generation).
    run_log["article_not_in_document"] = article_not_in_document
    run_log["article_lookup_case"] = article_lookup_case
    run_log["article_lookup_instrument"] = article_lookup_instrument
    run_log["article_lookup_article"] = article_lookup_article
    run_log["retrieval_method"] = retrieval_method
    run_log["embed_backend_used"] = embed_backend_used
    try:
        from rag import _ARTICLE_LOOKUP_TIMING_LAST, _BM25_TIMING_LAST
        if _ARTICLE_LOOKUP_TIMING_LAST:
            run_log["article_lookup_timing_ms"] = dict(_ARTICLE_LOOKUP_TIMING_LAST)
        if _BM25_TIMING_LAST:
            run_log["bm25_timing_ms"] = dict(_BM25_TIMING_LAST)
    except Exception:
        pass
    if verbose:
        print(f"  Retrieved {len(chunks)} chunk(s) in {retrieve_secs}s")
        print(f"  [Relevance] score={relevance_score:.4f} is_noise={is_noise}")
        if rag_log:
            print(f"  RAG pipeline log:\n{rag_log}")

    # AQ/AR: event date vs chunk effective_date — observe only, then surface
    # on mismatched / partial-year chunks' meta_header. No filter/reorder.
    temporal_mismatch = check_temporal_mismatch(question, chunks)
    run_log["temporal_mismatch"] = temporal_mismatch
    flags = list(run_log.get("flags") or [])
    if temporal_mismatch.get("temporal_mismatch"):
        if "temporal_mismatch" not in flags:
            flags.append("temporal_mismatch")
        _log.info(
            "AQ temporal_mismatch (observe): %s",
            temporal_mismatch.get("mismatches"),
        )
    if temporal_mismatch.get("temporal_partial_year"):
        if "temporal_partial_year" not in flags:
            flags.append("temporal_partial_year")
        _log.info(
            "AR temporal_partial_year (observe): %s",
            temporal_mismatch.get("partial_year"),
        )
    run_log["flags"] = flags
    apply_temporal_mismatch_headers(chunks, temporal_mismatch)

    formatted_chunks = _format_chunks(chunks)

    # ── Step 2: Decider ──────────────────────────────────────────────────────
    if verbose:
        print("\n[Step 2 - Decider]")
    t0 = time.perf_counter()
    
    valid_ids = {c["chunk_id"] for c in chunks}

    # AH2 (2026-08-11): is_noise is RETRIEVAL quality (top score < 0.75), not
    # topic. Free-form is only OK when the classifier says the question is
    # non-legal. Legal + weak retrieval must stay grounded (refuse or cite),
    # not invent articles — that was T3's hole (score 0.4446 → free-form).
    # Classifier "noise" usually returns earlier via _handle_noise; this gate
    # still encodes the rule so citation/verifier stay aligned with it.
    freeform = bool(is_noise) and query_type == "noise"
    force_grounding = not freeform
    run_log["retrieval_is_noise"] = bool(is_noise)
    run_log["freeform"] = freeform
    
    decider_result = _run_decider(
        question,
        formatted_chunks,
        history=history,
        model_selection=model_selection,
        force_grounding=force_grounding,
        chunks=chunks,
        resolved_instrument=article_lookup_instrument,
    )
    generation_ms += (time.perf_counter() - t0) * 1000
    decider_secs = round((time.perf_counter() - t0), 2)
    run_log["decider"] = {
        "model_id": decider_result.get("model_id"),
        "model_label": decider_result.get("model_label"),
        "key_var": decider_result.get("key_var"),
        "ok": decider_result["ok"],
        "error": decider_result.get("error"),
        "seconds": decider_secs,
    }
    if verbose:
        state = "OK" if decider_result["ok"] else "FAILED"
        suffix = f" | {decider_result.get('error')}" if not decider_result["ok"] else ""
        print(f"  [{state}] {decider_result.get('model_label')} "
              f"via {decider_result.get('key_var')}{suffix} | {decider_secs}s")

    if not decider_result["ok"]:
        err = decider_result.get("error") or "Decider failed"
        run_log["error"] = err
        run_log["total_seconds"] = round(time.perf_counter() - t_start, 2)
        log_path = _save_log(run_log)
        return ChatResult(
            answer=f"[Error] {err}", run_log=run_log, log_path=log_path
        )

    answer = decider_result["answer"]

    # Mechanical citation check retry loop (skip only on true free-form)
    retry_done_citation = False
    if not freeform and chunks:
        t_cite0 = time.perf_counter()
        citation_ok, invalid_cites = validate_citations_mechanical(answer, valid_ids)
        citation_retries = 0
        while not citation_ok and citation_retries < 3:
            citation_retries += 1
            retry_done_citation = True
            run_log["retry"] = True
            feedback_msg = (
                f"Your previous answer contained invalid citation IDs that do not exist in the context: {invalid_cites}.\n"
                f"You MUST only cite existing IDs: {list(valid_ids)}.\n"
                "Please rewrite your answer and correct these citation IDs."
            )
            if verbose:
                print(f"  [CITATION WARNING] Hallucinated citations {invalid_cites} found. Retrying ({citation_retries}/3)...")
            t0 = time.perf_counter()
            decider_result = _run_decider(
                question,
                formatted_chunks,
                feedback=feedback_msg,
                history=history,
                model_selection=model_selection,
                force_grounding=True,
                chunks=chunks,
                resolved_instrument=article_lookup_instrument,
            )
            generation_ms += (time.perf_counter() - t0) * 1000
            decider_secs = round(time.perf_counter() - t0, 2)
            if not decider_result["ok"]:
                break
            answer = decider_result["answer"]
            citation_ok, invalid_cites = validate_citations_mechanical(answer, valid_ids)
        
        if not citation_ok:
            if verbose:
                print("  [CITATION FAIL] Failed to correct citations after max retries. Using fallback.")
            answer = "Cannot answer from the provided documents."
        citation_post02_ms += (time.perf_counter() - t_cite0) * 1000

    # ── Step 3 & 4: Structured verification & Retry (skip only free-form) ────
    faith = {"status": "NOISE_BYPASS", "confidence": 1.0, "verifier_model": "none"}
    retry_done = False

    if not freeform and answer != "Cannot answer from the provided documents.":
        if verbose:
            print("\n[Step 3 - Structured Verifier]")
        t0 = time.perf_counter()
        verify_result = verify_answer_structured(answer, chunks, question)
        faithfulness_ms += (time.perf_counter() - t0) * 1000
        faith_secs = round(time.perf_counter() - t0, 2)
        faith = {
            **verify_result,
            "status": _faith_status_from_verify(verify_result),
        }
        run_log["faithfulness"] = faith
        if verbose:
            print(f"  [{faith.get('status')}] confidence={faith.get('confidence', 0):.2f}"
                  f" | verifier={faith.get('verifier_model', '?')}"
                  f" | failures={len(faith.get('failures', []) or [])}"
                  f" | missed_chunks={len(faith.get('missed_chunks', []) or [])}"
                  f" | {faith_secs}s")
            if faith.get("failures"):
                for item in (faith.get("failures") or [])[:3]:
                    print(f"  Failure: {str(item)[:120]}")

        # ── Step 4: Retry if flagged (content FAIL only — not UNVERIFIED) ────
        if faith.get("status") == "FLAGGED":
            if verbose:
                print("\n[Step 4 - Retry with verifier feedback]")
            failures = faith.get("failures", []) or []
            missed = faith.get("missed_chunks", []) or []
            flags_feedback = (
                "Structured verification issues detected — revise the answer to fix these:\n"
                + ("\n".join(f"- {str(item)}" for item in failures) if failures else "- Unspecified verifier failure")
                + ("\nMissed relevant chunks:\n" + "\n".join(f"- {str(item)}" for item in missed) if missed else "")
            )
            t0 = time.perf_counter()
            retry_result = _run_decider(
                question,
                formatted_chunks,
                feedback=flags_feedback,
                history=history,
                model_selection=model_selection,
                force_grounding=True,
                chunks=chunks,
                resolved_instrument=article_lookup_instrument,
            )
            generation_ms += (time.perf_counter() - t0) * 1000
            retry_secs = round(time.perf_counter() - t0, 2)
            run_log["retry"] = True
            run_log["decider_retry"] = {
                "model_id": retry_result.get("model_id"),
                "model_label": retry_result.get("model_label"),
                "key_var": retry_result.get("key_var"),
                "ok": retry_result["ok"],
                "error": retry_result.get("error"),
                "seconds": retry_secs,
            }
            if retry_result["ok"]:
                answer = retry_result["answer"]
                
                # Mechanical citation check on retry result
                citation_ok, invalid_cites = validate_citations_mechanical(answer, valid_ids)
                if not citation_ok:
                    citation_retries = 0
                    while not citation_ok and citation_retries < 2:
                        citation_retries += 1
                        feedback_msg = (
                            f"Your revised answer contained invalid citation IDs that do not exist in the context: {invalid_cites}.\n"
                            f"You MUST only cite existing IDs: {list(valid_ids)}.\n"
                            "Please correct these citation IDs."
                        )
                        t0 = time.perf_counter()
                        decider_result = _run_decider(
                            question,
                            formatted_chunks,
                            feedback=feedback_msg,
                            history=history,
                            model_selection=model_selection,
                            force_grounding=True,
                            chunks=chunks,
                            resolved_instrument=article_lookup_instrument,
                        )
                        generation_ms += (time.perf_counter() - t0) * 1000
                        if not decider_result["ok"]:
                            break
                        answer = decider_result["answer"]
                        citation_ok, invalid_cites = validate_citations_mechanical(answer, valid_ids)
                    
                    if not citation_ok:
                        answer = "Cannot answer from the provided documents."
                
                t1 = time.perf_counter()
                verify_retry = verify_answer_structured(answer, chunks, question)
                faithfulness_ms += (time.perf_counter() - t1) * 1000
                verify_retry_secs = round(time.perf_counter() - t1, 2)
                faith = {
                    **verify_retry,
                    "status": _faith_status_from_verify(verify_retry),
                }
                run_log["faithfulness_retry"] = faith
                retry_done = True
                if verbose:
                    print(f"  Retry [{faith.get('status')}] confidence={faith.get('confidence', 0):.2f}"
                          f" | verifier={faith.get('verifier_model', '?')}"
                          f" | failures={len(faith.get('failures', []) or [])}"
                          f" | missed_chunks={len(faith.get('missed_chunks', []) or [])}"
                          f" | decider={retry_secs}s verifier={verify_retry_secs}s")
            else:
                if verbose:
                    print(f"  Retry FAILED: {retry_result.get('error')}")

    # Run temporality check on cited chunks
    temp_warnings = []
    post02 = {
        "identifiers_found": [],
        "identifiers_grounded": [],
        "identifiers_ungrounded": [],
        "memory_leak_citation": False,
        "mode": "observe_flag_only",
    }
    # AF2 (2026-08-11): POST-02 must run even when chunks is empty.
    # Empty retrieval ⇒ every identifier in the answer is ungrounded by
    # definition. The old gate `if chunks and ...` recorded
    # memory_leak_citation: False without checking — a free pass.
    # Legitimate refusals contain no số hiệu and stay clean (verified).
    if answer != "Cannot answer from the provided documents.":
        t_post0 = time.perf_counter()
        cited_chunk_ids = set(re.findall(r'\bCHUNK_[A-Za-z0-9_]+\b', answer))
        cited_chunks = []
        for cid in cited_chunk_ids:
            for c in (chunks or []):
                if c.get("chunk_id") == cid or c.get("chunk_id", "").startswith(cid + "_"):
                    if c not in cited_chunks:
                        cited_chunks.append(c)
        temp_warnings = check_temporality(cited_chunks, question)
        run_log["temporality_warnings"] = temp_warnings

        # POST-02 (observe): so_hieu in answer must appear in ANY retrieved
        # chunk text OR identity payload. Flag only — do not block / retry.
        # Empty chunks ⇒ all found identifiers are ungrounded.
        post02 = check_so_hieu_grounding(answer, chunks or [])
        run_log["post02_so_hieu"] = post02
        flags = list(run_log.get("flags") or [])
        if post02.get("memory_leak_citation"):
            if "memory_leak_citation" not in flags:
                flags.append("memory_leak_citation")
            _log.warning(
                "POST-02 memory_leak_citation (observe): ungrounded=%s",
                post02.get("identifiers_ungrounded"),
            )

        # AG2 (observe): Điều N must be covered by chunk text or
        # dieu_range/dieu_so/article_value. Separate flag from so_hieu.
        post02_articles = check_article_grounding(answer, chunks or [])
        run_log["post02_articles"] = post02_articles
        if post02_articles.get("ungrounded_article_citation"):
            if "ungrounded_article_citation" not in flags:
                flags.append("ungrounded_article_citation")
            _log.warning(
                "AG2 ungrounded_article_citation (observe): ungrounded=%s",
                post02_articles.get("articles_ungrounded"),
            )

        # BT2 (observe): named offices, bodies, forms, addresses and contact
        # points in ANSWER must occur exactly in retrieved text/meta_header.
        post02_entities = check_entity_grounding(answer, chunks or [])
        run_log["post02_entities"] = post02_entities
        if post02_entities.get("ungrounded_entity_reference"):
            if "ungrounded_entity_reference" not in flags:
                flags.append("ungrounded_entity_reference")
            _log.warning(
                "BT2 ungrounded_entity_reference (observe): ungrounded=%s",
                [item.get("surface") for item in post02_entities.get("entities_ungrounded", [])],
            )

        # AV3: cite of citable=false — observe only. Do not block / retry.
        cited_non_citable = find_cited_non_citable(answer, chunks or [])
        run_log["cited_non_citable"] = cited_non_citable
        if cited_non_citable:
            if "cited_non_citable" not in flags:
                flags.append("cited_non_citable")
            _log.info(
                "cited_non_citable (observe): %s",
                cited_non_citable,
            )

        run_log["flags"] = flags
        citation_post02_ms += (time.perf_counter() - t_post0) * 1000
    else:
        run_log["post02_so_hieu"] = post02
        run_log["post02_articles"] = {
            "articles_found": [],
            "articles_grounded": [],
            "articles_ungrounded": [],
            "articles_exempted_refusal": [],
            "ungrounded_article_citation": False,
            "mode": "observe_flag_only",
        }
        run_log["post02_entities"] = {
            "entities_found": [],
            "entities_grounded": [],
            "entities_ungrounded": [],
            "entities_exempted_generic": [],
            "ungrounded_entity_reference": False,
            "check_scope": "whole_body",
            "support_fields": ["text", "meta_header"],
            "mode": "observe_flag_only",
        }
        run_log["cited_non_citable"] = []
        run_log.setdefault("flags", [])

    # ── Final output ─────────────────────────────────────────────────────────
    summary = _build_summary_block(
        decider_model=decider_result.get("model_label", "unknown"),
        faith=faith,
        retry=retry_done or retry_done_citation,
        temp_warnings=temp_warnings,
    )
    final_answer = f"{answer.strip()}\n\n{summary}".strip()

    history.append({"role": "user", "content": question})
    history.append({
        "role": "assistant",
        "content": final_answer,
        "verdict": str(faith.get("status") or faith.get("verdict") or "").strip(),
    })
    while len(history) > HISTORY_MAX_TURNS * 2:
        history.pop(0)

    total_secs = round(time.perf_counter() - t_start, 2)
    run_log["history_turns"] = len(history) // 2
    run_log["final_answer"] = final_answer
    run_log["total_seconds"] = total_secs
    stage_timing = dict(rag_stage_timing_ms)
    stage_timing["generation_ms"] = round(generation_ms, 1)
    stage_timing["faithfulness_ms"] = round(faithfulness_ms, 1)
    stage_timing["citation_validation_post02_ms"] = round(citation_post02_ms, 1)
    stage_timing["total_ms"] = round((time.perf_counter() - t_start) * 1000, 1)
    run_log["stage_timing_ms"] = stage_timing
    log_path = _save_log(run_log)

    if verbose:
        print(f"\n{'-' * 72}")
        print("[ANSWER]")
        print(final_answer)
        print(f"\n[Total: {total_secs}s | Verdict: {faith.get('status', faith.get('verdict', 'UNKNOWN'))} | Log: {log_path.name}]")
        print(sep)

    return ChatResult(answer=final_answer, run_log=run_log, log_path=log_path)
