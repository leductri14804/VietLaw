# NOTE: After every edit, regenerate CONTEXT.md from the full codebase.
import hashlib
import json
import logging
import math
import random
import re
import sys
import time
import uuid as _uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PayloadSelectorInclude,
    PointStruct,
    Range,
    VectorParams,
)
import os
import requests
from datetime import date

from harness_bridge import build_law_harness_prompt, harness_system_hint
from citation_validate import token_resolves

load_dotenv()

# ── Logging setup ─────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
_log = logging.getLogger("rag")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_CITABLE_EXCLUSION_LIST_PATH = Path(
    os.getenv(
        "VN_LAW_CITABLE_EXCLUSION_LIST",
        str(Path(__file__).resolve().parents[1] / "data" / "citable_exclusion_list_FINAL3.json"),
    )
)
_CITABLE_EXCLUSION_LIST_SHA256 = "91a5e1606f813ce432f0a897eac0df87964e335c2004a788d8e5924750bdabef"


def _load_citable_exclusion_ids(path: Path, expected_sha256: str) -> set[str]:
    if not path.exists() and not os.getenv("VN_LAW_CITABLE_EXCLUSION_LIST"):
        # The list names passages of the original corpus, which is not in this
        # repository. With another corpus its ids would mean nothing.
        _log.warning("[citable_exclusion] no list at %s: nothing is excluded by id", path)
        return set()
    raw = path.read_bytes()
    actual_sha256 = hashlib.sha256(raw).hexdigest()
    if actual_sha256.lower() != expected_sha256.lower():
        raise RuntimeError(
            f"citable exclusion list sha256 mismatch: {path} "
            f"expected={expected_sha256} actual={actual_sha256}"
        )
    rows = json.loads(raw.decode("utf-8"))
    ids = {str(row["id"]) for row in rows if row.get("id")}
    _log.info(
        "[citable_exclusion] loaded %s IDs from hash-pinned FINAL3 list",
        len(ids),
    )
    return ids


_CITABLE_EXCLUSION_IDS = _load_citable_exclusion_ids(
    _CITABLE_EXCLUSION_LIST_PATH,
    _CITABLE_EXCLUSION_LIST_SHA256,
)


def _apply_citability_exclusion(chunk: dict) -> dict:
    point_id = str(chunk.get("point_id") or chunk.get("qdrant_id") or chunk.get("chunk_id") or "")
    excluded_by_id = point_id in _CITABLE_EXCLUSION_IDS
    if excluded_by_id:
        chunk = {**chunk}
        chunk["citable"] = False
        if chunk.get("retrieval_role") == "citable":
            chunk["retrieval_role"] = "context_only"
        reasons = list(chunk.get("citable_exclusion_reasons") or [])
        reasons.append("FINAL3_citable_exclusion_list")
        chunk["citable_exclusion_reasons"] = sorted(set(reasons))
    return chunk

# ── Pipeline step tracker ─────────────────────────────────────────────────────

@dataclass
class StepResult:
    name: str
    status: str = "pending"      # pending | ok | skip | fail
    duration_ms: float = 0.0
    detail: str = ""
    data: Any = None

class PipelineLogger:
    """Tracks each RAG step: status, timing, and structured log output."""

    def __init__(self, query: str):
        self.query = query[:80]
        self.steps: list[StepResult] = []
        self._t0 = time.perf_counter()

    def begin(self, name: str) -> "StepContext":
        s = StepResult(name=name, status="pending")
        self.steps.append(s)
        _log.info(f"  ┌─ {name}")
        return StepContext(s, name)

    def summary(self) -> str:
        total = (time.perf_counter() - self._t0) * 1000
        lines = [f"\n{'─'*60}", f"RAG pipeline — '{self.query}'"]
        for s in self.steps:
            icon = {"ok": "✓", "skip": "○", "fail": "✗", "pending": "?"}.get(s.status, "?")
            lines.append(f"  {icon} {s.name:<38} {s.status:<6} {s.duration_ms:>6.0f}ms  {s.detail}")
        lines.append(f"  {'TOTAL':<38} {'':6} {total:>6.0f}ms")
        lines.append("─" * 60)
        return "\n".join(lines)

class StepContext:
    """Context manager for a single pipeline step."""

    def __init__(self, result: StepResult, name: str):
        self._r = result
        self._name = name
        self._t = time.perf_counter()

    def __enter__(self):
        return self

    def ok(self, detail: str = "", data: Any = None):
        self._r.status = "ok"
        self._r.detail = detail
        self._r.data = data

    def skip(self, reason: str = ""):
        self._r.status = "skip"
        self._r.detail = reason

    def fail(self, reason: str = ""):
        self._r.status = "fail"
        self._r.detail = reason

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._r.duration_ms = (time.perf_counter() - self._t) * 1000
        icon = {"ok": "✓", "skip": "○", "fail": "✗", "pending": "?"}.get(self._r.status, "?")
        _log.info(f"  └─ {icon} {self._name}  [{self._r.duration_ms:.0f}ms]  {self._r.detail}")
        if exc_type and self._r.status == "pending":
            self._r.status = "fail"
            self._r.detail = str(exc_val)
        return False  # don't suppress exceptions


def _step_duration_ms(pl: PipelineLogger, *prefixes: str) -> float:
    """Sum step durations whose names start with any of the given prefixes."""
    total = 0.0
    for step in pl.steps:
        if any(step.name.startswith(prefix) for prefix in prefixes):
            total += step.duration_ms
    return total


def build_rag_stage_timing_ms(pl: PipelineLogger) -> dict[str, float]:
    """
    Map PipelineLogger steps + hybrid sub-timers to canonical AL2 stage keys (ms).
    Always cheap — two perf_counter reads per hybrid query; no I/O.
    """
    if not _STAGE_TIMING_ENABLED:
        return {}

    article_ms = _step_duration_ms(pl, "Deterministic article lookup")
    query_transform_ms = _step_duration_ms(pl, "Query transformation")
    embed_ms = _step_duration_ms(pl, "Qwen3-Embedding-8B")
    hybrid_step_ms = _step_duration_ms(pl, "Qdrant hybrid search")
    tier_ms = _step_duration_ms(pl, "Dedup + tier ranking")
    context_ms = _step_duration_ms(pl, "Context preparation")

    qdrant_ms = _HYBRID_TIMING_LAST.get("qdrant_search_ms") or hybrid_step_ms
    bm25_ms = _HYBRID_TIMING_LAST.get("bm25_scoring_ms", 0.0)
    # IDF cold-build time is included inside bm25_scoring_ms (first _bm25_score calls).

    return {
        "query_analysis_ms": round(article_ms + query_transform_ms, 1),
        "embedding_ms": round(embed_ms, 1),
        "qdrant_search_ms": round(qdrant_ms, 1),
        "bm25_scoring_ms": round(bm25_ms, 1),
        "tier_weighting_context_ms": round(tier_ms + context_ms, 1),
    }


# ── Clients ────────────────────────────────────────────────────────────────────
_lm_studio = OpenAI(base_url="http://localhost:1234/v1", api_key="lm-studio")

_groq_client = OpenAI(
    base_url="https://api.groq.com/openai/v1",
    api_key=os.getenv("GROQ_API_KEY") or "not-set",
)

_vn_law_or_client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENROUTER_API_KEY") or "not-set",
    default_headers={"HTTP-Referer": "https://github.com/vn-law-rag", "X-Title": "VietLaw"},
)

# Google AI Studio client for the faithfulness judge (single key, not the multi-key pool)
# Uses GOOGLE_AI_API_KEY (same project as the 4-key pool in pipeline.py, different object)
_GOOGLE_JUDGE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
_google_judge_client: "OpenAI | None" = None


def _get_google_judge_client() -> "OpenAI":
    global _google_judge_client
    if _google_judge_client is None:
        key = os.getenv("GOOGLE_AI_API_KEY") or os.getenv("GOOGLE_API_KEY", "")
        _google_judge_client = OpenAI(
            base_url=_GOOGLE_JUDGE_BASE_URL,
            api_key=key or "no-key",
        )
    return _google_judge_client

# ── Constants ──────────────────────────────────────────────────────────────────
GEMINI_GENERATION = "gemini-3.1-flash-lite-preview"  # active: decider + verifier fallback
GEMINI_CONV       = "gemma-3-27b-it"                 # reserved: conv agent (future)
# Legacy aliases — backward compat for rag_pipeline() path only
GEMINI_PRIMARY    = GEMINI_GENERATION
GEMINI_SECONDARY  = GEMINI_GENERATION
GEMINI_BULK       = GEMINI_GENERATION

# vn_law collection (Qwen3-Embedding-8B, 4096-dim).
# The corpus was embedded via OpenRouter qwen/qwen3-embedding-8b (ingest_v2.py);
# query-side embedding uses the same API by default, with the local LM Studio
# GGUF as explicit fallback (VN_LAW_EMBED_BACKEND=lmstudio to force local).
VN_LAW_COLLECTION  = "vn_law"
VN_LAW_DIM         = 4096
EMBED_MODEL        = "text-embedding-qwen3-embedding-8b"
VN_LAW_LOCAL_MODEL = EMBED_MODEL
_ARTICLE_LOOKUP_ENABLED = os.getenv("VN_LAW_ARTICLE_LOOKUP", "1").strip().lower() in {
    "1", "true", "yes", "on",
}
_ARTICLE_IDENTITY_FIELDS = ("so_ky_hieu", "doc_number", "so_hieu", "so_an_le")
_ARTICLE_VALUE_FIELDS = ("dieu_range", "dieu_so")
# Pass-1 scroll: metadata only — no document/text (on_disk_payload hydration).
_ARTICLE_LOOKUP_SLIM_PAYLOAD = PayloadSelectorInclude(
    include=list(_ARTICLE_IDENTITY_FIELDS + _ARTICLE_VALUE_FIELDS)
)
_ARTICLE_LOOKUP_SCROLL_LIMIT = 256


def _article_lookup_two_pass_enabled() -> bool:
    """AO A/B: '1' (default) = slim scroll + retrieve; '0' = single full scroll."""
    return os.getenv("VN_LAW_ARTICLE_LOOKUP_TWO_PASS", "0").strip().lower() in {
        "1", "true", "yes", "on",
    }


# BE1: default ON. BD1 (500-chunk sample) found 8.8% of multi-article
# dieu_range values claim an article whose body has no 'Điều {N}.' heading.
# VN_LAW_LOOKUP_TIEBREAK=0 reverts to unfiltered lookup.
_LOOKUP_TIEBREAK_ENABLED = os.getenv("VN_LAW_LOOKUP_TIEBREAK", "1").strip().lower() in {
    "1", "true", "yes", "on",
}
# BF2: Rule 1 must match the W4 heading shape:
#   ^\s*#{0,3}\s*Điều\s+(\d+)\s*[\.:]
# We keep optional letter suffix in the capture to avoid breaking existing
# query formats, but we widen punctuation from '.' only → '.' or ':'.
_DIEU_HEADING_RE = re.compile(
    r"(?m)^\s*#{0,3}\s*Điều\s+(\d+[a-zA-ZđĐ]?)\s*[\.:]",
    re.UNICODE,
)


def _lookup_tiebreak_enabled() -> bool:
    """Heading correctness filter + pipeline preference. Default ON.

    BD1 measured 8.8% of multi-article ranges lying (500-chunk sample).
    VN_LAW_LOOKUP_TIEBREAK=0 reverts.
    """
    return os.getenv("VN_LAW_LOOKUP_TIEBREAK", "1").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _payload_body_text(payload: dict) -> str:
    return str(payload.get("document") or payload.get("text") or "")


def _body_has_dieu_heading(payload: dict, target_article: str) -> bool:
    """True iff body contains a 'Điều {N}.' heading for the queried article.

    Cross-references such as 'Điều 36 của Bộ luật này' do not count.
    """
    target = (target_article or "").strip().casefold()
    if not target:
        return False
    for found in _DIEU_HEADING_RE.findall(_payload_body_text(payload)):
        if found.casefold() == target:
            return True
    return False


def _apply_lookup_tiebreak(
    matched: list[tuple[tuple[int, int, int], str, dict]],
    target_article: str,
) -> tuple[list[tuple[tuple[int, int, int], str, dict]], dict[str, Any]]:
    """Chair order: (1) heading in body, (2) exact single-article range,
    (3) prefer vbpl-new-trung-uong.

    Rule 1 is a correctness filter: range-only hits are dropped. If every
    match is range-only, the list is empty (caller → Case B).
    Rules 2–3 apply only when remaining hits share one số hiệu (duplicate
    ingest). Mixed identifiers (VBHN / amendment) are left unpicked.
    """
    audit: dict[str, Any] = {
        "enabled": True,
        "before": len(matched),
        "after_heading": None,
        "after_exact_range": None,
        "after_pipeline": None,
        "skipped_preference_mixed_so_hieu": False,
    }
    headed = [row for row in matched if _body_has_dieu_heading(row[2], target_article)]
    audit["after_heading"] = len(headed)
    if not headed:
        return [], audit
    matched = headed

    identities = {
        _normalize_legal_identifier(_first_payload_value(payload, _ARTICLE_IDENTITY_FIELDS))
        for _, _, payload in matched
    }
    identities.discard("")
    if len(identities) != 1:
        audit["skipped_preference_mixed_so_hieu"] = True
        audit["after_exact_range"] = len(matched)
        audit["after_pipeline"] = len(matched)
        return matched, audit

    target = (target_article or "").strip().casefold()

    def _is_exact(payload: dict) -> bool:
        value = str(_first_payload_value(payload, _ARTICLE_VALUE_FIELDS) or "").strip().casefold()
        return value == target

    def _is_vbpl(payload: dict) -> bool:
        return str(payload.get("_pipeline") or "") == "vbpl-new-trung-uong"

    # Rules 2–3 are preference (sort), not rejection. Rule 1 already dropped liars.
    matched.sort(
        key=lambda row: (
            0 if _is_exact(row[2]) else 1,
            0 if _is_vbpl(row[2]) else 1,
            row[0],
            row[1],
        )
    )
    audit["after_exact_range"] = len(matched)
    audit["after_pipeline"] = len(matched)
    return matched, audit
_ARTICLE_DOCUMENT_DATE_FIELDS = (
    "ngay_ban_hanh",
    "issue_date",
    "issued_date",
    "date",
    "ngay_cong_bo",
    "ngay_ap_dung",
    "ngay_hieu_luc",
    "effective_date",
    "effect_date",
    "ngay_co_hieu_luc",
)
_EFFECTIVE_DATE_FIELDS = (
    "effective_date",
    "ngay_co_hieu_luc",
    "ngay_hieu_luc",
    "effect_date",
)
_ISSUE_DATE_FIELDS = (
    "issue_date",
    "issued_date",
    "ngay_ban_hanh",
)
_LEGAL_INSTRUMENT_RE = re.compile(
    r"(?<![\w/])(\d{1,4}/(?:\d{4}/)?[A-ZĐ][A-ZĐ0-9-]*)(?![\w/-])",
    re.IGNORECASE,
)
_LEGAL_ARTICLE_RE = re.compile(r"\bĐiều\s+(\d+[a-zA-ZđĐ]?)\b", re.IGNORECASE)


def _normalize_legal_identifier(value: Any) -> str:
    return "".join(str(value or "").split()).casefold()


def _parse_article_lookup_query(question: str) -> tuple[str, str] | None:
    instrument_match = _LEGAL_INSTRUMENT_RE.search(question)
    article_match = _LEGAL_ARTICLE_RE.search(question)
    if not instrument_match or not article_match:
        return None
    return instrument_match.group(1), article_match.group(1).casefold()


_ARTICLE_LOOKUP_D_RULE_SELF_TEST_DONE = False


def _article_lookup_d_rule_self_test() -> None:
    """HALT if Đ inside a regex character class would truncate NĐ-CP identifiers."""
    global _ARTICLE_LOOKUP_D_RULE_SELF_TEST_DONE
    if _ARTICLE_LOOKUP_D_RULE_SELF_TEST_DONE:
        return
    fixture = "Theo Nghị định 01/2020/NĐ-CP, Điều 1 quy định gì?"
    parsed = _parse_article_lookup_query(fixture)
    if parsed != ("01/2020/NĐ-CP", "1"):
        raise RuntimeError(f"Đ-RULE SELF-TEST FAIL: {parsed!r}")
    _log.info("Đ-RULE SELF-TEST PASS: 01/2020/NĐ-CP")
    _ARTICLE_LOOKUP_D_RULE_SELF_TEST_DONE = True


# Run once at import — broken Đ-rule must fail before any /chat request.
_article_lookup_d_rule_self_test()


# ── Deterministic án lệ lookup (AZ1) ─────────────────────────────────────────
# Binding precedents (NQ 04/2019/NQ-HĐTP Điều 8). Exact so_an_le match bypasses
# hybrid/tier ranking — same shape as deterministic article lookup.
_ANLE_LOOKUP_ENABLED = os.getenv("VN_LAW_ANLE_LOOKUP", "1").strip().lower() in {
    "1", "true", "yes", "on",
}
_ANLE_LOOKUP_RE = re.compile(
    r"(?iu)\bán\s*lệ\s*(?:số\s*)?(\d{1,3}/\d{4}/AL)\b",
)
_ANLE_PIPELINE = "court-precedents"


def _parse_anle_lookup_query(question: str) -> str | None:
    """Return normalized so_an_le (e.g. '12/2017/AL') or None."""
    m = _ANLE_LOOKUP_RE.search(question or "")
    if not m:
        return None
    return m.group(1).strip().upper().replace(" ", "")


def _anle_lookup_self_test() -> None:
    """Parser probes — does not touch Qdrant."""
    cases = [
        ("Án lệ số 12/2017/AL nói gì?", "12/2017/AL"),
        ("theo án lệ 01/2016/AL", "01/2016/AL"),
        ("AN LE SO 35/2020/AL", None),  # ASCII without diacritics — not required
        ("Theo Nghị định 01/2020/NĐ-CP, Điều 1 quy định gì?", None),
    ]
    # Diacritic-folded optional form: "an le so" is NOT in chair's required patterns
    for q, expect in cases:
        got = _parse_anle_lookup_query(q)
        if got != expect:
            raise RuntimeError(f"ANLE LOOKUP SELF-TEST FAIL: {q!r} → {got!r} expected {expect!r}")


def _resolve_anle_lookup(
    question: str,
    top_k: int = 5,
    filters: dict | None = None,
) -> dict | None:
    """Exact so_an_le payload match. Returns None to fall through to hybrid/article."""
    so_an_le = _parse_anle_lookup_query(question)
    if not so_an_le:
        return None

    # Gate: article Đ-rule must still hold whenever anle path runs.
    _article_lookup_d_rule_self_test()
    _anle_lookup_self_test()

    target = _normalize_legal_identifier(so_an_le)
    base_filter = _build_filter(filters)
    must = list(base_filter.must or []) if base_filter is not None else []
    must.append(FieldCondition(key="_pipeline", match=MatchValue(value=_ANLE_PIPELINE)))
    # Scroll the 82-precedent pipeline only; exact so_an_le match is client-side
    # (so_an_le is not a payload index — pipeline filter is indexed).
    scroll_filter = Filter(
        must=must,
        must_not=list(base_filter.must_not or []) if base_filter is not None else [],
    )

    points: list = []
    offset = None
    while True:
        batch, next_offset = qdrant_client.scroll(
            collection_name=VN_LAW_COLLECTION,
            scroll_filter=scroll_filter,
            limit=64,
            with_payload=True,
            with_vectors=False,
            offset=offset,
        )
        points.extend(batch)
        if next_offset is None:
            break
        offset = next_offset

    matched = []
    for point in points:
        pay = point.payload or {}
        identity = _first_payload_value(pay, ("so_an_le", "so_ban_an"))
        if _normalize_legal_identifier(identity) == target:
            matched.append((str(point.id), pay))

    if not matched:
        # Fall through — no exact hit
        return {
            "so_an_le": so_an_le,
            "chunks": [],
            "hit": False,
        }

    matched.sort(key=lambda item: item[0])
    chunks = [
        _payload_to_retrieval_chunk(point_id, payload, score=1.0)
        for point_id, payload in matched[:top_k]
    ]
    return {
        "so_an_le": so_an_le,
        "chunks": chunks,
        "hit": True,
    }

OPENROUTER_EMBED_MODEL = "qwen/qwen3-embedding-8b"
_OPENROUTER_EMBED_URL  = "https://openrouter.ai/api/v1/embeddings"
# "openrouter" | "lmstudio" — default openrouter since 2026-06-11: K.3 parity
# gate passed (cosine min 0.9997 / mean 0.9999; 60-query eval rank-for-rank
# identical to the local backend). See reports/rag_followup_2_report_2026-06-11.md.
_EMBED_BACKEND = os.getenv("VN_LAW_EMBED_BACKEND", "openrouter")
_LAST_EMBED_BACKEND_USED = "none"   # "openrouter" | "lmstudio" — set per embed call
# Cost telemetry (K.5): cumulative OpenRouter embedding usage for this process
_EMBED_USAGE = {"calls": 0, "tokens": 0, "cost_usd": 0.0}

# Reranking is local-only. OpenRouter is restricted to the corpus-compatible
# Qwen3-Embedding-8B query embedder; no OpenRouter rerank model is permitted.
# Default "none": removed on measured negative delta June 2026; eval configs have
# set "none" since; this default was never updated; CPU rerank cost 90–600s/hybrid.
# Override with VN_LAW_RERANK_BACKEND=local_llm to re-enable.
_RERANK_BACKEND = os.getenv("VN_LAW_RERANK_BACKEND", "none")  # "none" | "local_llm"
_log.info(f"[Rerank] backend={_RERANK_BACKEND}")

# Query-time instruction prefix (required by Qwen3-Embedding at retrieval time).
# Must be English — Qwen3-Embedding aligns asymmetric retrieval on EN instructions
# even for multilingual (Vietnamese) content.
_VN_LAW_INSTRUCT = (
    "Instruct: Retrieve Vietnamese legal documents relevant to the following query\nQuery: "
)

# Qwen3-Reranker is a causal-LM GGUF rather than an LM Studio /v1/rerank
# service. It is therefore used as a sequential, temperature-zero relevance
# scorer and must emit exactly one integer score for each candidate chunk.
RERANKER_MODEL      = "qwen3-reranker-8b"     # LM Studio model ID
_LOCAL_RERANK_SYSTEM = (
    "You are a Vietnamese legal document relevance scorer. Given a query and one "
    "legal-document chunk, output exactly one integer score from 0 to 10 and nothing else. "
    "0 means irrelevant; 10 means directly answers the query with the correct "
    "instrument or article."
)

# LM Studio model management API (0.4.x)
for _port in [1234, 11434, 1235]:
    try:
        _probe = requests.get(f"http://localhost:{_port}/api/v1/models", timeout=3)
        if _probe.status_code == 200:
            _log.info(f"[LMStudio] Management API found on port {_port}")
            _LM_STUDIO_MGMT_PORT = _port
            break
    except Exception:
        _log.debug(f"[LMStudio] Port {_port} not available")
        continue
else:
    _LM_STUDIO_MGMT_PORT = 1234
_LM_STUDIO_MGMT_BASE = f"http://localhost:{_LM_STUDIO_MGMT_PORT}/api/v1"
RERANKER_TOP_N      = 5                        # final context size (top-N after ranking)
SEARCH_TOP_K        = 15                       # retrieve top-K before ranking
_IDF_CACHE: dict[str, float] = {}
_IDF_N: int = 0  # corpus size estimate used for IDF calculation
_IDF_READY: bool = False
# Disk-backed BM25 IDF: first process cold-build (~60s) persists; later startups
# load if collection point-count fingerprint matches (corpus frozen at 1,745,546).
_IDF_DISK_PATH = Path(__file__).resolve().parent / ".cache" / "bm25_idf_vn_law.json"

# Last hybrid-search sub-stage timings (ms) — consumed by stage_timing_ms builder.
_HYBRID_TIMING_LAST: dict[str, float] = {"qdrant_search_ms": 0.0, "bm25_scoring_ms": 0.0}

# AM2/AM3 deep-dive timings (ms + counts) — server-side run_log only.
_ARTICLE_LOOKUP_TIMING_LAST: dict[str, Any] = {}
_BM25_TIMING_LAST: dict[str, Any] = {}

# Stage timing in run_log — negligible overhead (perf_counter only); disable via env if needed.
_STAGE_TIMING_ENABLED = os.getenv("VN_LAW_STAGE_TIMING", "1").strip().lower() not in {
    "0", "false", "no", "off",
}

# Tier-based score multipliers applied after reranking (Phase F)
TIER_WEIGHT: dict[int, float] = {1: 1.4, 2: 1.3, 3: 1.1, 4: 1.0, 5: 0.6}

# HyDE cache — stores {query_hash: hyde_doc_string}.
# Only the Groq HyDE generation (expensive, deterministic at temp 0.3) is cached;
# retrieval always runs fresh so results reflect current Qdrant state.
_HYDE_CACHE_FILE = Path(__file__).parent.parent / "json" / "hyde_cache.json"
_HYDE_CACHE_MAX  = 500   # evict oldest when over this limit

# Parent-child chunk sizes for the legacy add_document_smart()
PARENT_CHUNK_WORDS = 400
CHILD_CHUNK_WORDS  = 100

# ── Adversarial 3-judge panel constants ──────────────────────────────────────
# M-Prometheus 14B: purpose-built multilingual faithfulness judge (Vietnamese included).
# Load in LM Studio AFTER the reranker has completed and unloaded.
# RTX 3060 6GB — Qwen3-Reranker-8B and M-Prometheus-14B cannot coexist in VRAM.
M_PROMETHEUS_MODEL = "m-prometheus-14b"


# ── Qdrant client (lazy singleton) ────────────────────────────────────────────
# Not opened at import time — this avoids file-lock conflicts when another
# process (e.g. ingest_qdrant.py) is already holding the Qdrant DB lock.
# The connection is established on first actual use.

_qdrant_instance: "QdrantClient | None" = None
_LM_STUDIO_LOADED_MODEL: str | None = None

# Qdrant Docker server (qdrant-vn-law container, port 6333).
# Replaces the single-writer local SQLite mode — multiple processes can connect
# simultaneously and the server keeps the HNSW index in memory-mapped segments.
# Use 127.0.0.1, not localhost: on Windows localhost resolves to ::1 first while
# Qdrant listens on IPv4; each scroll batch stalled ~2s on the failed IPv6 attempt
# (measured 107ms vs 6210ms, same process/filter/client, AP 2026-08-07).
_QDRANT_URL = "http://127.0.0.1:6333"


def _get_qdrant() -> "QdrantClient":
    global _qdrant_instance
    if _qdrant_instance is None:
        _qdrant_instance = QdrantClient(url=_QDRANT_URL, timeout=120)
    return _qdrant_instance


class _LazyQdrantProxy:
    """Thin proxy that forwards all attribute access to the lazy singleton."""

    def __getattr__(self, name: str):
        return getattr(_get_qdrant(), name)

    def close(self) -> None:
        global _qdrant_instance
        if _qdrant_instance is not None:
            try:
                _qdrant_instance.close()
            except Exception:
                pass
            _qdrant_instance = None


# Module-level singleton — used by all vn_law RAG functions below.
qdrant_client = _LazyQdrantProxy()


def _sid(s: str) -> str:
    return str(_uuid.uuid5(_uuid.NAMESPACE_DNS, s))


def _ensure_collection() -> None:
    if not qdrant_client.collection_exists(VN_LAW_COLLECTION):
        qdrant_client.create_collection(
            collection_name=VN_LAW_COLLECTION,
            vectors_config=VectorParams(size=VN_LAW_DIM, distance=Distance.COSINE),
        )


# ── Embedding (Local Qwen3-8B via LM Studio) ──────────────────────────────────
def embed(text: str) -> list[float]:
    """Base embedding function using the local LM Studio 8B model."""
    response = _lm_studio.embeddings.create(model=EMBED_MODEL, input=text)
    vec = response.data[0].embedding
    # DH3: same guard as the query path (_embed_via_lmstudio) and the OpenRouter
    # path. Here it matters more: a wrong-dimension vector on the query path fails
    # one request, but this helper feeds add_documents() and would write the bad
    # vector into Qdrant, where it persists as corpus corruption.
    if len(vec) != VN_LAW_DIM:
        raise RuntimeError(f"LM Studio returned dim {len(vec)}, expected {VN_LAW_DIM}")
    return vec


def add_documents(docs: list[dict]):
    _ensure_collection()
    points = [
        PointStruct(
            id=_sid(d["id"]),
            vector=embed(d["text"]),
            payload={"document": d["text"], **(d.get("metadata") or {})},
        )
        for d in docs
    ]
    qdrant_client.upsert(collection_name=VN_LAW_COLLECTION, points=points)
    _log.info(f"[Qdrant] Added {len(docs)} documents")


def query(question: str, top_k: int = 3) -> list[str]:
    _ensure_collection()
    response = qdrant_client.query_points(
        collection_name=VN_LAW_COLLECTION,
        query=embed(question),
        limit=top_k,
        with_payload=True,
    )
    return [r.payload.get("document", "") for r in response.points]


# ── Smart chunking (index-time only) ──────────────────────────────────────────
def _heal_linebreaks(text: str) -> str:
    """Merge lines broken mid-word/mid-sentence by OCR column-splitting.

    Heuristic: if a line ends with a lowercase Vietnamese character or comma,
    and the next non-empty line starts with a lowercase character, join them
    with a space.  Blank lines and lines ending with punctuation are left alone.
    """
    vn_lower = r"[a-záàảãạăắằẳẵặâấầẩẫậđéèẻẽẹêếềểễệíìỉĩịóòỏõọôốồổỗộơớờởỡợúùủũụưứừửữựýỳỷỹỵ]"
    return re.sub(
        rf"(?<={vn_lower}|[,])\n(?={vn_lower})",
        " ",
        text,
        flags=re.UNICODE,
    )


def _promote_headers(text: str) -> str:
    """Promote bare Vietnamese legal structural keywords to Markdown headers.

    Applied only to lines that are NOT already Markdown headers, to avoid
    double-promoting.  Pattern order matters: Khoản must come after Điều.
    """
    # Chương → H1
    text = re.sub(
        r"^(?!#)(Chương\s+\S+(?:\s+[-–]\s+.+)?)",
        r"# \1",
        text,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    # Điều → H3
    text = re.sub(
        r"^(?!#)(Điều\s+\d+\w*[.:]?(?:\s+[-–]\s+.+)?)",
        r"### \1",
        text,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    # Khoản → H4
    text = re.sub(
        r"^(?!#)(Khoản\s+\d+[.]?)",
        r"#### \1",
        text,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    return text


def _prepare_text(text: str) -> str:
    """Apply pre-chunking normalisation: heal OCR line-breaks, then promote headers."""
    return _promote_headers(_heal_linebreaks(text))


def _split_sentences(text: str) -> list[str]:
    # Split on ! or ? (always); split on . only when followed by whitespace
    # + a capital letter — avoids breaking TP.HCM, 3.14%, Art. 5, etc.
    parts = re.split(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-ZĐẮẶẠ"\'])', text.strip())
    return [p.strip() for p in parts if p.strip()]


def _split_by_md_headers(text: str) -> list[tuple[str, str]]:
    """Split text on Markdown headers, returning (header_path, section_body) pairs.

    header_path carries the full ancestor chain (e.g. 'Chương I > Điều 5') so
    every downstream chunk is self-contextualising even without its neighbours.
    Falls back to [("", text)] when no headers are present.
    """
    header_re = re.compile(r'^(#{1,6})\s+(.+)$', re.MULTILINE)
    positions = [(m.start(), len(m.group(1)), m.group(2)) for m in header_re.finditer(text)]
    if not positions:
        return [("", text)]
    positions.append((len(text), 0, ""))  # sentinel
    stack: list[tuple[int, str]] = []
    sections: list[tuple[str, str]] = []
    for i, (start, level, title) in enumerate(positions[:-1]):
        body = text[start:positions[i + 1][0]].strip()
        stack = [(l, t) for l, t in stack if l < level]
        stack.append((level, title))
        header_path = " > ".join(t for _, t in stack)
        sections.append((header_path, body))
    return sections


def _split_parent_child(text: str) -> list[tuple[str, str, int]]:
    """Produce (parent, child, index) triples from text.

    Primary split: Markdown headers (Chương / Điều / Khoản).
    Each header section becomes one chunk; if a section exceeds PARENT_CHUNK_WORDS
    it is further subdivided by sentence boundaries.
    The header_path is prepended to every chunk so the LLM always knows which
    Article it is reading even without surrounding context.
    """
    result: list[tuple[str, str, int]] = []
    chunk_idx = 0
    for header_path, body in _split_by_md_headers(_prepare_text(text)):
        prefix = f"[{header_path}]\n" if header_path else ""
        words = body.split()
        if len(words) <= PARENT_CHUNK_WORDS:
            parent = (prefix + body).strip()
            child = " ".join(parent.split()[:CHILD_CHUNK_WORDS])
            result.append((parent, child, chunk_idx))
            chunk_idx += 1
        else:
            # Section too large — sub-split by sentences
            buf: list[str] = []
            buf_words = 0
            for sent in _split_sentences(body):
                w = len(sent.split())
                if buf_words + w > PARENT_CHUNK_WORDS and buf:
                    parent = (prefix + " ".join(buf)).strip()
                    child = " ".join(parent.split()[:CHILD_CHUNK_WORDS])
                    result.append((parent, child, chunk_idx))
                    chunk_idx += 1
                    buf = []
                    buf_words = 0
                buf.append(sent)
                buf_words += w
            if buf:
                parent = (prefix + " ".join(buf)).strip()
                child = " ".join(parent.split()[:CHILD_CHUNK_WORDS])
                result.append((parent, child, chunk_idx))
                chunk_idx += 1
    return result


def get_contextual_summary(parent: str, doc_title: str = "") -> str:
    title_line = f"Document: {doc_title}\n" if doc_title else ""
    prompt = (
        f"{title_line}Chunk:\n{parent}\n\n"
        "In one sentence, describe what this chunk is about and where it sits in the "
        "document. No filler. Just the description."
    )
    try:
        r = _groq_client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            max_tokens=60,
            temperature=0.0,
        )
        return (r.choices[0].message.content or "").strip()
    except Exception as e:
        _log.warning(f"[Summarizer] Failed ({type(e).__name__}): {e}")
        return ""


def add_document_smart(doc_id: str, text: str, metadata: dict | None = None, doc_title: str = "") -> None:
    metadata = metadata or {}
    pairs = _split_parent_child(text)
    points = []
    for parent, child, idx in pairs:
        chunk_id = f"{doc_id}__chunk{idx}"
        summary = get_contextual_summary(parent, doc_title=doc_title)
        embed_text = f"{summary}\n{child}".strip() if summary else child
        vec = embed(embed_text)
        points.append(PointStruct(
            id=_sid(chunk_id),
            vector=vec,
            payload={"document": parent, **metadata, "chunk_index": idx, "has_summary": bool(summary)},
        ))
        _log.info(f"[SmartChunk] {chunk_id} — {len(parent.split())} words, summary: {'yes' if summary else 'no'}")
    _ensure_collection()
    qdrant_client.upsert(collection_name=QDRANT_COLLECTION, points=points)
    _log.info(f"[SmartChunk] Indexed '{doc_id}' as {len(pairs)} parent-child chunks")


# ══════════════════════════════════════════════════════════════════════════════
# vn_law RAG PIPELINE
# Architecture (sequential):
#   query → HyDE cache → query transform → embed (OR) → hybrid search (Qdrant)
#         → rerank (LM Studio, sequential) → context prep → return chunks
# ══════════════════════════════════════════════════════════════════════════════

# ── Step 1: HyDE cache ────────────────────────────────────────────────────────

def _load_hyde_cache() -> dict:
    if _HYDE_CACHE_FILE.exists():
        try:
            return json.loads(_HYDE_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_hyde_cache(cache: dict) -> None:
    # Evict oldest entries if over limit
    if len(cache) > _HYDE_CACHE_MAX:
        keys = list(cache.keys())[: len(cache) - _HYDE_CACHE_MAX]
        for k in keys:
            cache.pop(k, None)
    _HYDE_CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def _query_hash(question: str, filters: dict | None) -> str:
    raw = json.dumps({"q": question.lower().strip(), "f": filters or {}}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# ── Step 2: Query transformation ──────────────────────────────────────────────

# Vietnamese legal abbreviation → full form (deterministic alias map, followup_2 I.1).
# Expansion APPENDS the full form and keeps the original token: BM25 needs the
# abbreviation (so_hieu strings like 27/2012/TT-BLĐTBXH must stay intact),
# dense retrieval benefits from the expansion.
_VN_LEGAL_ALIASES = {
    # Document-type abbreviations
    "NĐ-CP":    "Nghị định của Chính phủ",
    "QĐ-TTg":   "Quyết định của Thủ tướng Chính phủ",
    "TTg":      "Thủ tướng Chính phủ",
    "TTLT":     "Thông tư liên tịch",
    "VBHN":     "Văn bản hợp nhất",
    "TT":       "Thông tư",
    "NĐ":       "Nghị định",
    "QĐ":       "Quyết định",
    "CT":       "Chỉ thị",
    "NQ":       "Nghị quyết",
    "PL":       "Pháp lệnh",
    "BLHS":     "Bộ luật Hình sự",
    "BLDS":     "Bộ luật Dân sự",
    "BLLĐ":     "Bộ luật Lao động",
    "BLTTHS":   "Bộ luật Tố tụng hình sự",
    "BLTTDS":   "Bộ luật Tố tụng dân sự",
    "LĐĐ":      "Luật Đất đai",
    # Ministry / body abbreviations
    "BLĐTBXH":  "Bộ Lao động - Thương binh và Xã hội",
    "NHNN":     "Ngân hàng Nhà nước Việt Nam",
    "BTC":      "Bộ Tài chính",
    "BCA":      "Bộ Công an",
    "BQP":      "Bộ Quốc phòng",
    "BGDĐT":    "Bộ Giáo dục và Đào tạo",
    "BYT":      "Bộ Y tế",
    "BNNPTNT":  "Bộ Nông nghiệp và Phát triển nông thôn",
    "BTNMT":    "Bộ Tài nguyên và Môi trường",
    "BKHĐT":    "Bộ Kế hoạch và Đầu tư",
    "BCT":      "Bộ Công Thương",
    "BGTVT":    "Bộ Giao thông vận tải",
    "BTTTT":    "Bộ Thông tin và Truyền thông",
    "BVHTTDL":  "Bộ Văn hóa, Thể thao và Du lịch",
    "TANDTC":   "Tòa án nhân dân tối cao",
    "VKSNDTC":  "Viện kiểm sát nhân dân tối cao",
    "UBND":     "Ủy ban nhân dân",
    "HĐND":     "Hội đồng nhân dân",
    "QH":       "Quốc hội",
    "CP":       "Chính phủ",
    # Common legal-term shorthand
    "GPLX":     "giấy phép lái xe",
    "BHXH":     "bảo hiểm xã hội",
    "BHYT":     "bảo hiểm y tế",
    "BHTN":     "bảo hiểm thất nghiệp",
    "TNHH":     "trách nhiệm hữu hạn",
    "HĐLĐ":     "hợp đồng lao động",
    "ATGT":     "an toàn giao thông",
    "PCCC":     "phòng cháy chữa cháy",
    "XLVPHC":   "xử lý vi phạm hành chính",
    "DNTN":     "doanh nghiệp tư nhân",
}

# Token boundary for alias matching: letters/digits (incl. Vietnamese) block a
# match; '-' and '/' do not, so aliases inside so_hieu compounds
# (TT-BLĐTBXH, 94/2007/NĐ-CP) are still recognized.
_ALIAS_BOUNDARY = "A-Za-z0-9À-ỹĐđ"


# Alias expansion kill-switch (eval ablation): VN_LAW_ALIAS_EXPANSION=0 disables
_ALIAS_EXPANSION_ENABLED = os.getenv("VN_LAW_ALIAS_EXPANSION", "1") != "0"


def _expand_vocab(text: str) -> str:
    """Append full forms of Vietnamese legal abbreviations found in text.

    The original text is returned intact (never rewritten in place) with one
    parenthetical of unique expansions appended. Longer aliases are matched
    first and their spans masked, so NĐ-CP doesn't also fire NĐ and CP.
    """
    if not _ALIAS_EXPANSION_ENABLED:
        return text
    work = text
    expansions: list[str] = []
    for abbr in sorted(_VN_LEGAL_ALIASES, key=len, reverse=True):
        pattern = rf"(?<![{_ALIAS_BOUNDARY}]){re.escape(abbr)}(?![{_ALIAS_BOUNDARY}])"
        new_work, n = re.subn(pattern, lambda m: " " * len(m.group()), work, flags=re.IGNORECASE)
        if n:
            work = new_work
            expansions.append(_VN_LEGAL_ALIASES[abbr])
    if not expansions:
        return text
    seen: set[str] = set()
    uniq = [e for e in expansions if not (e in seen or seen.add(e))]
    return f"{text} ({'; '.join(uniq)})"


def _generate_hyde_doc(question: str) -> str:
    """
    HyDE: generate a hypothetical legal document snippet that would answer this question.
    Uses Groq Llama 3.1 8B (fast, cheap). Falls back to empty string on failure.
    """
    try:
        r = _groq_client.chat.completions.create(
            model="llama-3.1-8b-instant",  # HyDE only needs plausible retrieval prose — 8B sufficient
            messages=[{
                "role": "system",
                "content": (
                    "You are a Vietnamese legal expert. Write a short (3–5 sentence) excerpt "
                    "from a hypothetical Vietnamese legal document (Nghị định, Thông tư, Bản án) "
                    "that would directly answer the user's question. Write in Vietnamese. "
                    "Be specific: cite article numbers, decree numbers, or provisions where relevant."
                )
            }, {
                "role": "user",
                "content": question,
            }],
            max_tokens=200,
            temperature=0.3,
        )
        return (r.choices[0].message.content or "").strip()
    except Exception as e:
        _log.warning(f"[HyDE] Generation failed: {e}")
        return ""


def transform_query(question: str, generate_hyde: bool = True, hyde_doc: str | None = None) -> dict:
    """
    Returns:
      expanded: vocab-expanded query for metadata filtering
      hyde_doc: hypothetical document for dual embedding
      instruction_query: instruction-prefixed query for embedding

    hyde_doc: pass a cached HyDE doc to skip the Groq generation call.
    """
    expanded = _expand_vocab(question)
    if hyde_doc is None:
        hyde_doc = _generate_hyde_doc(question) if generate_hyde else ""
    instruction_query = _VN_LAW_INSTRUCT + expanded
    return {
        "original": question,
        "expanded": expanded,
        "hyde_doc": hyde_doc,
        "instruction_query": instruction_query,
    }


# ── Step 3: Embedding (OpenRouter primary, LM Studio fallback) ─────────────────
# Contract (must match ingest_v2.py, which embedded the whole corpus):
#   - model qwen/qwen3-embedding-8b via POST /api/v1/embeddings
#   - plain {"model", "input"} body — NO dimensions param (ingest sent none;
#     the API accepts one but returns non-identical vectors with it)
#   - doc side had no instruction prefix; query side adds _VN_LAW_INSTRUCT
#   - 4096-dim, L2-normalized by the provider; Qdrant COSINE

def _embed_via_openrouter(text: str) -> list[float]:
    """Embed via OpenRouter qwen/qwen3-embedding-8b — same endpoint+model as ingest.

    30s timeout, 2 retries with backoff. Raises on final failure so the caller
    can fall back to the local backend.
    """
    last_exc: Exception | None = None
    for attempt in range(3):  # initial + 2 retries
        try:
            resp = requests.post(
                _OPENROUTER_EMBED_URL,
                headers={
                    "Authorization": f"Bearer {os.getenv('OPENROUTER_API_KEY', '')}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://github.com/vn-law-rag",
                    "X-Title": "VietLaw",
                },
                json={"model": OPENROUTER_EMBED_MODEL, "input": text},
                timeout=30,
            )
            resp.raise_for_status()
            body = resp.json()
            vec = body["data"][0]["embedding"]
            if len(vec) != VN_LAW_DIM:
                raise RuntimeError(f"OpenRouter returned dim {len(vec)}, expected {VN_LAW_DIM}")
            usage = body.get("usage") or {}
            _EMBED_USAGE["calls"] += 1
            _EMBED_USAGE["tokens"] += int(usage.get("total_tokens", 0))
            _EMBED_USAGE["cost_usd"] += float(usage.get("cost", 0.0))
            _log.info(
                f"[Embed] openrouter ok — {usage.get('total_tokens', '?')} tokens, "
                f"${float(usage.get('cost', 0.0)):.8f} "
                f"(session: {_EMBED_USAGE['calls']} calls, {_EMBED_USAGE['tokens']} tok, "
                f"${_EMBED_USAGE['cost_usd']:.6f})"
            )
            try:
                from provider_health import record as _ph_record
                _ph_record("openrouter_embed", True)
            except Exception:
                pass
            return vec
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                wait = 2.0 * (2 ** attempt)
                _log.warning(f"[Embed] openrouter attempt {attempt + 1} failed ({exc}) — retrying in {wait:.0f}s")
                time.sleep(wait)
    try:
        from provider_health import record as _ph_record
        _ph_record("openrouter_embed", False, str(last_exc))
    except Exception:
        pass
    raise RuntimeError(f"OpenRouter embedding failed after 3 attempts: {last_exc}")


def _embed_via_lmstudio(text: str) -> list[float]:
    """Embed via the local LM Studio GGUF (fallback backend). Loads the model if needed."""
    _lm_studio_load(VN_LAW_LOCAL_MODEL)
    resp = _lm_studio.embeddings.create(model=EMBED_MODEL, input=text)
    vec = resp.data[0].embedding
    # Same guard the OpenRouter path carries: a local model that is not the corpus
    # embedder returns a vector Qdrant cannot compare. Fail here with the dimension
    # named rather than deeper in the search call.
    if len(vec) != VN_LAW_DIM:
        raise RuntimeError(f"LM Studio returned dim {len(vec)}, expected {VN_LAW_DIM}")
    return vec


def _embed_vn_law(text: str) -> list[float]:
    """Embed text for vn_law: dispatch per _EMBED_BACKEND, openrouter→lmstudio fallback."""
    global _LAST_EMBED_BACKEND_USED
    # AO1 live-verify hook — INTENTIONAL TEST AFFORDANCE. Do not remove or rename.
    # Forces both embedding backends to fail so the /chat error path and the frontend
    # SystemErrorPanel can be exercised on demand. Opt-in via the environment only and
    # unset by default, so it is inert in normal operation — this is not dead code.
    if os.getenv("VN_LAW_FORCE_EMBED_FAIL", "").strip().lower() in {"1", "true", "yes"}:
        raise RuntimeError("VN_LAW_FORCE_EMBED_FAIL: embedding deliberately disabled")
    if _EMBED_BACKEND == "openrouter":
        try:
            vec = _embed_via_openrouter(text)
            _LAST_EMBED_BACKEND_USED = "openrouter"
            return vec
        except Exception as exc:
            _log.warning(
                f"[Embed] OpenRouter backend failed — falling back to LM Studio local embedder: {exc}"
            )
    _LAST_EMBED_BACKEND_USED = "lmstudio"
    return _embed_via_lmstudio(text)


def _embed_dual(transformed: dict) -> list[float]:
    """
    Dual embedding: embed both the instruction query and HyDE doc, average them.
    This gives a vector that captures both the question intent and a likely-answer style.
    Falls back to instruction-only if HyDE doc is empty.
    """
    q_vec = _embed_vn_law(transformed["instruction_query"])
    if not transformed["hyde_doc"]:
        return q_vec
    # HyDE doc is a document, not a query — embed WITHOUT the query instruction
    # prefix to preserve asymmetric retrieval space (query-side vs doc-side vectors).
    h_vec = _embed_vn_law(transformed["hyde_doc"])
    # Weighted average: 60% query, 40% HyDE
    return [0.6 * q + 0.4 * h for q, h in zip(q_vec, h_vec)]


# ── Step 4: Hybrid search ─────────────────────────────────────────────────────

def _build_filter(filters: dict | None) -> Filter | None:
    """Build Qdrant filter from user-supplied dict keys: type, jurisdiction, date_from, date_to.

    date_from / date_to must be ISO-8601 strings (e.g. '2020-01-01').
    Requires ngay_ban_hanh to be indexed as a float Unix timestamp in Qdrant.
    """
    if not filters:
        return None
    conditions = []
    if "type" in filters:
        conditions.append(FieldCondition(key="loai_van_ban", match=MatchValue(value=filters["type"])))
    if "jurisdiction" in filters:
        conditions.append(FieldCondition(key="co_quan_ban_hanh", match=MatchValue(value=filters["jurisdiction"])))
    if "date_from" in filters or "date_to" in filters:
        from datetime import datetime, timezone
        def _ts(s: str) -> float:
            return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()
        range_kwargs: dict = {}
        if "date_from" in filters:
            range_kwargs["gte"] = _ts(filters["date_from"])
        if "date_to" in filters:
            range_kwargs["lte"] = _ts(filters["date_to"])
        conditions.append(FieldCondition(key="ngay_ban_hanh", range=Range(**range_kwargs)))
    return Filter(must=conditions) if conditions else None


def _filter_to_dict(f: "Filter | None") -> dict | None:
    """Serialize Qdrant Filter for run_log / AM reports."""
    if f is None:
        return None
    try:
        return f.model_dump(exclude_none=True)
    except Exception:
        return {"repr": repr(f)}


def _reset_bm25_timing_last() -> None:
    global _BM25_TIMING_LAST
    _BM25_TIMING_LAST = {
        "idf_fingerprint_ms": 0.0,
        "idf_disk_load_ms": 0.0,
        "idf_scroll_build_ms": 0.0,
        "idf_ready_before_loop": _IDF_READY,
        "idf_term_count": len(_IDF_CACHE),
        "idf_lookup_type": type(_IDF_CACHE).__name__,
        "candidate_count": 0,
        "tokenization_ms_total": 0.0,
        "scoring_ms_total": 0.0,
        "query_retokenized_per_call": True,
        "chars_scored_per_candidate": [],
        "per_candidate_ms": [],
    }


def _bm25_score(
    query_text: str,
    doc_text: str,
    k1: float = 1.5,
    b: float = 0.75,
    avg_doc_len: int = 250,
    *,
    record_timing: bool = False,
) -> float:
    """
    Simplified BM25 score for a single query-document pair.
    Uses corpus IDF from _IDF_CACHE (dict lookup). Re-tokenises query and doc
    on every call via re.findall(r'\\w+', ...).
    """
    t_tok = time.perf_counter()
    query_tokens = re.findall(r'\w+', query_text.lower())
    doc_tokens = re.findall(r'\w+', doc_text.lower())
    tok_ms = (time.perf_counter() - t_tok) * 1000

    t_score = time.perf_counter()
    doc_len = max(len(doc_tokens), 1)
    tf_map: dict[str, int] = {}
    for tok in doc_tokens:
        tf_map[tok] = tf_map.get(tok, 0) + 1
    score = 0.0
    for term in set(query_tokens):
        tf = tf_map.get(term, 0)
        if tf == 0:
            continue
        if not _IDF_READY:
            _build_idf_cache()
        idf = _IDF_CACHE.get(term, 0.693)  # fallback for unseen terms
        numerator = tf * (k1 + 1)
        denominator = tf + k1 * (1 - b + b * doc_len / avg_doc_len)
        score += idf * (numerator / denominator)
    score_ms = (time.perf_counter() - t_score) * 1000

    if record_timing and _STAGE_TIMING_ENABLED:
        _BM25_TIMING_LAST["candidate_count"] = int(_BM25_TIMING_LAST.get("candidate_count", 0)) + 1
        _BM25_TIMING_LAST["tokenization_ms_total"] = round(
            float(_BM25_TIMING_LAST.get("tokenization_ms_total", 0.0)) + tok_ms, 3
        )
        _BM25_TIMING_LAST["scoring_ms_total"] = round(
            float(_BM25_TIMING_LAST.get("scoring_ms_total", 0.0)) + score_ms, 3
        )
        chars = len(doc_text)
        _BM25_TIMING_LAST.setdefault("chars_scored_per_candidate", []).append(chars)
        _BM25_TIMING_LAST.setdefault("per_candidate_ms", []).append({
            "tokenization_ms": round(tok_ms, 3),
            "scoring_ms": round(score_ms, 3),
            "total_ms": round(tok_ms + score_ms, 3),
            "doc_chars": chars,
            "query_token_count": len(query_tokens),
            "doc_token_count": len(doc_tokens),
        })
        _BM25_TIMING_LAST["idf_term_count"] = len(_IDF_CACHE)
        _BM25_TIMING_LAST["idf_ready_after"] = _IDF_READY

    return score


def _idf_corpus_fingerprint() -> dict[str, Any] | None:
    """Stable corpus stamp for IDF disk cache invalidation (collection + point count).

    Uses get_collection().points_count — no exact-count scan (AN2).
    """
    t0 = time.perf_counter()
    try:
        q = _get_qdrant()
        if not q.collection_exists(VN_LAW_COLLECTION):
            return None
        info = q.get_collection(VN_LAW_COLLECTION)
        count = int(info.points_count)
        fp = {"collection": VN_LAW_COLLECTION, "points_count": count}
        if _STAGE_TIMING_ENABLED:
            _BM25_TIMING_LAST["idf_fingerprint_ms"] = round(
                float(_BM25_TIMING_LAST.get("idf_fingerprint_ms", 0.0))
                + (time.perf_counter() - t0) * 1000,
                1,
            )
            _BM25_TIMING_LAST["idf_fingerprint_method"] = "get_collection"
        return fp
    except Exception as exc:
        _log.warning(f"[BM25] fingerprint failed: {type(exc).__name__}: {exc}")
        return None


def _load_idf_disk_cache(fingerprint: dict[str, Any]) -> bool:
    """Load IDF from disk when fingerprint matches. Returns True on hit."""
    global _IDF_CACHE, _IDF_N, _IDF_READY
    t0 = time.perf_counter()
    if not _IDF_DISK_PATH.exists():
        if _STAGE_TIMING_ENABLED:
            _BM25_TIMING_LAST["idf_disk_load_ms"] = round(
                float(_BM25_TIMING_LAST.get("idf_disk_load_ms", 0.0))
                + (time.perf_counter() - t0) * 1000,
                1,
            )
        return False
    try:
        payload = json.loads(_IDF_DISK_PATH.read_text(encoding="utf-8"))
        if payload.get("fingerprint") != fingerprint:
            _log.info(
                f"[BM25] IDF disk cache stale "
                f"(disk={payload.get('fingerprint')} now={fingerprint}) — rebuilding"
            )
            if _STAGE_TIMING_ENABLED:
                _BM25_TIMING_LAST["idf_disk_load_ms"] = round(
                    float(_BM25_TIMING_LAST.get("idf_disk_load_ms", 0.0))
                    + (time.perf_counter() - t0) * 1000,
                    1,
                )
            return False
        idf_raw = payload.get("idf") or {}
        if not isinstance(idf_raw, dict) or not idf_raw:
            if _STAGE_TIMING_ENABLED:
                _BM25_TIMING_LAST["idf_disk_load_ms"] = round(
                    float(_BM25_TIMING_LAST.get("idf_disk_load_ms", 0.0))
                    + (time.perf_counter() - t0) * 1000,
                    1,
                )
            return False
        _IDF_CACHE = {str(k): float(v) for k, v in idf_raw.items()}
        _IDF_N = int(payload.get("n_docs") or 0)
        _IDF_READY = True
        _log.info(
            f"[BM25] IDF disk cache loaded — {_IDF_N} docs, "
            f"{len(_IDF_CACHE)} terms, fingerprint={fingerprint}"
        )
        if _STAGE_TIMING_ENABLED:
            _BM25_TIMING_LAST["idf_disk_load_ms"] = round(
                float(_BM25_TIMING_LAST.get("idf_disk_load_ms", 0.0))
                + (time.perf_counter() - t0) * 1000,
                1,
            )
        return True
    except Exception as exc:
        _log.warning(f"[BM25] IDF disk load failed: {type(exc).__name__}: {exc}")
        if _STAGE_TIMING_ENABLED:
            _BM25_TIMING_LAST["idf_disk_load_ms"] = round(
                float(_BM25_TIMING_LAST.get("idf_disk_load_ms", 0.0))
                + (time.perf_counter() - t0) * 1000,
                1,
            )
        return False


def _save_idf_disk_cache(fingerprint: dict[str, Any]) -> None:
    """Persist in-memory IDF with corpus fingerprint. Does not alter scores."""
    try:
        _IDF_DISK_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "fingerprint": fingerprint,
            "n_docs": _IDF_N,
            "term_count": len(_IDF_CACHE),
            "idf": _IDF_CACHE,
        }
        tmp = _IDF_DISK_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_IDF_DISK_PATH)
        _log.info(
            f"[BM25] IDF disk cache saved — {_IDF_N} docs, "
            f"{len(_IDF_CACHE)} terms → {_IDF_DISK_PATH}"
        )
    except Exception as exc:
        _log.warning(f"[BM25] IDF disk save failed: {type(exc).__name__}: {exc}")


def _build_idf_cache(sample_n: int = 5000):
    """
    Build BM25 IDF cache from a sampled subset of vn_law documents.
    Uses Qdrant scroll and reservoir sampling to approximate random selection
    without loading the full corpus into memory.

    Once built, persists to disk keyed by collection point-count fingerprint so
    subsequent process starts skip the ~60s cold scroll. Load path restores the
    exact IDF map — rankings match the build that produced the file.
    """
    global _IDF_CACHE, _IDF_N, _IDF_READY
    if _IDF_READY:
        return

    fingerprint = _idf_corpus_fingerprint()
    if fingerprint is not None and _load_idf_disk_cache(fingerprint):
        return

    scroll_started = time.perf_counter()
    started = time.perf_counter()
    target_n = max(1, int(sample_n))
    q = _get_qdrant()
    offset = None
    scanned = 0
    reservoir: list[str] = []
    df_map: dict[str, int] = {}
    max_scan = max(target_n * 4, target_n)
    downgraded = False

    try:
        while scanned < max_scan:
            elapsed = time.perf_counter() - started
            if elapsed > 30 and target_n > 2000 and not downgraded:
                target_n = 2000
                max_scan = max(target_n * 4, target_n)
                downgraded = True
                _log.warning("[BM25] IDF build >30s — reducing sample_n to 2000")
                if len(reservoir) > target_n:
                    reservoir = random.sample(reservoir, target_n)

            if (time.perf_counter() - started) > 60:
                _log.warning("[BM25] IDF build reached 60s budget — finalizing with partial sample")
                break

            points, next_offset = q.scroll(
                collection_name=VN_LAW_COLLECTION,
                limit=256,
                with_payload=True,
                with_vectors=False,
                offset=offset,
            )
            if not points:
                break

            for p in points:
                pay = p.payload or {}
                text = str(pay.get("document", pay.get("text", "")))
                if not text:
                    continue
                scanned += 1
                if len(reservoir) < target_n:
                    reservoir.append(text)
                else:
                    j = random.randint(0, scanned - 1)
                    if j < target_n:
                        reservoir[j] = text
                if scanned >= max_scan:
                    break

            offset = next_offset
            if offset is None:
                break
    except Exception as exc:
        _log.warning(f"[BM25] IDF cache build failed: {type(exc).__name__}: {exc}")

    for text in reservoir:
        unique_terms = set(re.findall(r'\w+', text.lower()))
        for term in unique_terms:
            df_map[term] = df_map.get(term, 0) + 1

    n_docs = len(reservoir)
    idf_cache: dict[str, float] = {}
    if n_docs > 0:
        for term, df in df_map.items():
            idf_cache[term] = math.log(((n_docs - df + 0.5) / (df + 0.5)) + 1.0)

    _IDF_CACHE = idf_cache
    _IDF_N = n_docs
    _IDF_READY = True
    if _STAGE_TIMING_ENABLED:
        _BM25_TIMING_LAST["idf_scroll_build_ms"] = round(
            (time.perf_counter() - scroll_started) * 1000, 1
        )
    _log.info(f"[BM25] IDF cache built from {_IDF_N} docs, {len(_IDF_CACHE)} unique terms")
    if fingerprint is not None and _IDF_CACHE:
        _save_idf_disk_cache(fingerprint)


def _hybrid_search(
    vector: list[float],
    query_text: str = "",
    top_k: int = SEARCH_TOP_K,
    filters: dict | None = None,
) -> list[dict]:
    """
    Hybrid search: dense HNSW retrieval + client-side BM25 re-scoring.

    Retrieves top_k * 2 dense candidates from Qdrant, then combines:
      hybrid_score = 0.7 * dense_score + 0.3 * normalised_bm25_score

    No sparse vector re-indexing required. BM25 computed in-process.
    Falls back to dense-only when query_text is empty.

    Known limit (do not "fix" by enlarging the pool): a legally necessary
    provision can sit below the cutoff when it is lexically distant from the
    question. BM2 / DR2: Điều 151 hybrid 0.878 vs 15th hit 0.900, dense rank 56.
    See Qdrant/wiki/vn-law/reports/retrieval_repair/HYBRID_LEXICAL_DISTANCE_LIMITATION_20260819.md
    """
    global _HYBRID_TIMING_LAST
    _HYBRID_TIMING_LAST = {"qdrant_search_ms": 0.0, "bm25_scoring_ms": 0.0}
    if _STAGE_TIMING_ENABLED:
        _reset_bm25_timing_last()

    if not qdrant_client.collection_exists(VN_LAW_COLLECTION):
        return []

    # Fetch a larger candidate pool so BM25 can surface good lexical matches
    dense_k = top_k * 2 if query_text else top_k
    q_filter = _build_filter(filters)
    t_qdrant = time.perf_counter()
    response = qdrant_client.query_points(
        collection_name=VN_LAW_COLLECTION,
        query=vector,
        query_filter=q_filter,
        limit=dense_k,
        with_payload=True,
    )
    _HYBRID_TIMING_LAST["qdrant_search_ms"] = round((time.perf_counter() - t_qdrant) * 1000, 1)

    DENSE_W, BM25_W = 0.7, 0.3  # hybrid weights: 70% dense, 30% BM25

    results = []
    t_bm25 = time.perf_counter()
    for h in response.points:
        pay = h.payload or {}
        text = pay.get("document", pay.get("text", ""))
        if not text and pay.get("document"):
            text = pay.get("document")
        if query_text and text:
            bm25_raw = _bm25_score(
                query_text,
                text[:2000],
                record_timing=_STAGE_TIMING_ENABLED,
            )
            # Normalise BM25 to [0, 1] range — cap at 10.0 to match cosine scale
            bm25_norm = min(bm25_raw / 10.0, 1.0)
            hybrid_score = DENSE_W * h.score + BM25_W * bm25_norm
        else:
            hybrid_score = h.score
        legal = _legal_metadata_from_payload(pay)
        results.append({
            "chunk_id":       str(h.id),
            "point_id":       str(h.id),
            "text":           text,
            "score":          round(hybrid_score, 4),
            "dense_score":    round(h.score, 4),
            "title":          pay.get("title", ""),
            "type":           pay.get("loai_van_ban", ""),
            "authority":      pay.get("co_quan_ban_hanh", ""),
            "date":           pay.get("ngay_ban_hanh", ""),
            "pipeline":       pay.get("_pipeline", ""),
            # Document number — field name varies per ingest pipeline
            "so_hieu":        pay.get("so_hieu") or pay.get("so_ky_hieu") or pay.get("doc_number")
                              or pay.get("document_number") or pay.get("so_an_le", ""),
            # The corpus stores the URL as source_url (canonical_url for
            # quoc-hoi-scraped); nguon_url barely exists in any payload.
            "nguon_url":      pay.get("nguon_url") or pay.get("source_url") or pay.get("canonical_url", ""),
            "source_tier":    pay.get("source_tier", 4),
            "citable":        bool(pay.get("citable", False)),
            "retrieval_role": pay.get("retrieval_role", "context_only"),
            "issue_date":     legal["issue_date"],
            "effective_date": legal["effective_date"],
            "status":         legal["status"],
            "hieu_luc_state": legal["hieu_luc_state"],
            "hieu_luc_as_of_today": legal["hieu_luc_as_of_today"],
        })
    _HYBRID_TIMING_LAST["bm25_scoring_ms"] = round((time.perf_counter() - t_bm25) * 1000, 1)

    results = [r for r in results if r.get("text", "").strip()]
    if len(results) < dense_k:
        _log.info(f"[HybridSearch] Filtered {dense_k - len(results)} empty-body chunks")

    # Sort by hybrid score descending, return top_k
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top_k]


# ── LM Studio model management (load / eject) ───────────────────────────────

import requests as _req_mgmt


def _first_payload_value(payload: dict, fields: tuple[str, ...]) -> str:
    for field_name in fields:
        value = payload.get(field_name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _parse_legal_date(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        s = str(int(raw))
        if len(s) == 8 and s.isdigit():
            try:
                return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
            except ValueError:
                return None
        return None
    s = str(raw).strip().strip("\"'")
    if not s or s.lower() in ("null", "none", "nan"):
        return None
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        d, mo, y = m.groups()
        try:
            return date(int(y), int(mo), int(d))
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        d, mo, y = m.groups()
        try:
            return date(int(y), int(mo), int(d))
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        y, mo, d = m.groups()
        try:
            return date(int(y), int(mo), int(d))
        except ValueError:
            return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        y, mo, d = m.groups()
        try:
            return date(int(y), int(mo), int(d))
        except ValueError:
            return None
    return None


def derive_hieu_luc_as_of_today(stored_state: str, effective_date_raw: str) -> str:
    """Runtime force state from stored status + effective date (BL2).

    CJ7b: stored NOT_YET with no parseable effective date returns "" (suppress).
    Callers must treat derived empty as authoritative — do not fall back to
    stored hieu_luc_state for badges / prompt meta. Other stored states
    unchanged on this axis.
    """
    stored = (stored_state or "").strip() or "UNKNOWN"
    if stored in ("EXPIRED_FULL", "EXPIRED_PARTIAL", "SUPERSEDED", "SUSPENDED"):
        return stored
    eff = _parse_legal_date(effective_date_raw)
    if eff:
        if eff > date.today():
            return "NOT_YET"
        return "IN_FORCE"
    # CJ7b — suppression, not correction: no date ⇒ no validity badge.
    if stored == "NOT_YET":
        return ""
    return stored if stored else "UNKNOWN"


def _legal_metadata_from_payload(payload: dict) -> dict[str, str]:
    effective_date = _first_payload_value(payload, _EFFECTIVE_DATE_FIELDS)
    issue_date = _first_payload_value(payload, _ISSUE_DATE_FIELDS)
    return {
        "issue_date": issue_date,
        "effective_date": effective_date,
        "status": payload.get("status") or payload.get("trang_thai_hieu_luc") or "",
        "hieu_luc_state": payload.get("hieu_luc_state") or "",
        "hieu_luc_as_of_today": derive_hieu_luc_as_of_today(
            str(payload.get("hieu_luc_state") or ""),
            effective_date,
        ),
    }


def _article_document_key(payload: dict) -> str | None:
    parent_id = str(payload.get("parent_id") or "").strip()
    if parent_id:
        return f"parent_id:{parent_id}"
    for field_name in _ARTICLE_DOCUMENT_DATE_FIELDS:
        value = str(payload.get(field_name) or "").strip()
        if value:
            return f"{field_name}:{value}"
    return None


def _article_collision_metadata(payloads: list[dict]) -> dict:
    document_keys = {
        document_key
        for payload in payloads
        if (document_key := _article_document_key(payload)) is not None
    }
    document_count = len(document_keys)
    return {
        "identity_collision": document_count >= 2,
        "collision_document_count": document_count,
    }


def _payload_to_retrieval_chunk(point_id: str, payload: dict, score: float = 1.0) -> dict:
    text = str(payload.get("document") or payload.get("text") or "")
    legal = _legal_metadata_from_payload(payload)
    return {
        "chunk_id": point_id,
        "point_id": point_id,
        "text": text,
        "score": score,
        "dense_score": score,
        "title": payload.get("title", ""),
        "type": payload.get("loai_van_ban", ""),
        "authority": payload.get("co_quan_ban_hanh", ""),
        "date": payload.get("ngay_ban_hanh", ""),
        "pipeline": payload.get("_pipeline", ""),
        "so_hieu": _first_payload_value(payload, _ARTICLE_IDENTITY_FIELDS),
        "nguon_url": (
            payload.get("nguon_url")
            or payload.get("source_url")
            or payload.get("canonical_url", "")
        ),
        "source_tier": payload.get("source_tier", 4),
        "citable": bool(payload.get("citable", False)),
        "retrieval_role": payload.get("retrieval_role", "context_only"),
        "issue_date": legal["issue_date"],
        "effective_date": legal["effective_date"],
        "status": legal["status"],
        "hieu_luc_state": legal["hieu_luc_state"],
        "hieu_luc_as_of_today": legal["hieu_luc_as_of_today"],
        "article_value": _first_payload_value(payload, _ARTICLE_VALUE_FIELDS),
        "article_lookup_document_key": _article_document_key(payload),
    }


def _article_value_match_key(article_value: str, target: str) -> tuple[int, int, int] | None:
    value = article_value.strip().casefold()
    target_value = target.strip().casefold()
    target_match = re.fullmatch(r"(\d+)([a-zđ]?)", target_value)
    if not target_match:
        return None
    target_number = int(target_match.group(1))
    target_suffix = target_match.group(2)

    single_match = re.fullmatch(r"(\d+)([a-zđ]?)", value)
    if single_match:
        single_number = int(single_match.group(1))
        single_suffix = single_match.group(2)
        if target_suffix:
            return (3, 0, 0) if value == target_value else None
        if not single_suffix and single_number == target_number:
            return (0, 0, 0)
        return None

    range_match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", value)
    if not range_match or target_suffix:
        return None
    start, end = int(range_match.group(1)), int(range_match.group(2))
    if start <= end and start <= target_number <= end:
        return (1, 0 if start == target_number else 1, end - start)
    if start > end and start == target_number:
        return (2, 0, 0)
    return None


def _identity_filter(instrument: str, filters: dict | None = None) -> Filter:
    variants = {
        instrument.strip(),
        instrument.strip().upper(),
        instrument.strip().lower(),
    }
    filter_fields = _ARTICLE_IDENTITY_FIELDS[:3]
    if instrument.rsplit("/", 1)[-1].casefold() == "al":
        filter_fields = _ARTICLE_IDENTITY_FIELDS
    identity_conditions = [
        FieldCondition(key=field_name, match=MatchValue(value=variant))
        for field_name in filter_fields
        for variant in sorted(variants)
        if variant
    ]
    base_filter = _build_filter(filters)
    return Filter(
        must=list(base_filter.must or []) if base_filter is not None else [],
        should=identity_conditions,
        must_not=list(base_filter.must_not or []) if base_filter is not None else [],
    )


def _article_lookup_scroll(
    scroll_filter: Filter,
    with_payload: bool | PayloadSelectorInclude,
    timing: dict[str, Any],
) -> list:
    """Scroll instrument candidates; update timing dict in place."""
    points: list = []
    offset = None
    scroll_calls = 0
    t_scroll = time.perf_counter()
    while True:
        batch, next_offset = qdrant_client.scroll(
            collection_name=VN_LAW_COLLECTION,
            scroll_filter=scroll_filter,
            limit=_ARTICLE_LOOKUP_SCROLL_LIMIT,
            with_payload=with_payload,
            with_vectors=False,
            offset=offset,
        )
        scroll_calls += 1
        points.extend(batch)
        if next_offset is None:
            break
        offset = next_offset
    scroll_ms = round((time.perf_counter() - t_scroll) * 1000, 1)
    timing["qdrant_scroll_ms"] = scroll_ms
    timing["qdrant_scroll_calls"] = scroll_calls
    timing["points_before_client_filter"] = len(points)
    return points


def _fetch_article_lookup_full_payloads(point_ids: list) -> dict[str, dict]:
    """Pass-2: full payloads for selected point IDs only (preserves caller order)."""
    if not point_ids:
        return {}
    records = qdrant_client.retrieve(
        collection_name=VN_LAW_COLLECTION,
        ids=point_ids,
        with_payload=True,
        with_vectors=False,
    )
    by_id = {str(record.id): (record.payload or {}) for record in records}
    return by_id


def _resolve_article_lookup(
    question: str,
    top_k: int = RERANKER_TOP_N,
    filters: dict | None = None,
) -> dict:
    global _ARTICLE_LOOKUP_TIMING_LAST
    two_pass = _article_lookup_two_pass_enabled()
    timing: dict[str, Any] = {
        "regex_parse_ms": 0.0,
        "qdrant_scroll_slim_ms": 0.0,
        "qdrant_scroll_ms": 0.0,
        "qdrant_full_payload_fetch_ms": 0.0,
        "qdrant_scroll_calls": 0,
        "full_payload_fetch_count": 0,
        "points_before_client_filter": 0,
        "points_after_identity_filter": 0,
        "client_identity_filter_ms": 0.0,
        "article_range_selection_ms": 0.0,
        "payload_assembly_ms": 0.0,
        "qdrant_filter": None,
        "two_pass": two_pass,
        "variant": "two_pass" if two_pass else "single_pass",
    }
    t0 = time.perf_counter()
    parsed = _parse_article_lookup_query(question)
    timing["regex_parse_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    if parsed is None:
        _ARTICLE_LOOKUP_TIMING_LAST = timing
        return {
            "case": "C",
            "instrument": None,
            "article": None,
            "chunks": [],
            "article_not_in_document": False,
            "identity_collision": False,
            "collision_document_count": 0,
            "reversed_range_count": 0,
        }

    _article_lookup_d_rule_self_test()
    instrument, target_article = parsed
    target_identity = _normalize_legal_identifier(instrument)
    scroll_filter = _identity_filter(instrument, filters)
    timing["qdrant_filter"] = _filter_to_dict(scroll_filter)
    scroll_payload: bool | PayloadSelectorInclude = (
        _ARTICLE_LOOKUP_SLIM_PAYLOAD if two_pass else True
    )
    points = _article_lookup_scroll(scroll_filter, scroll_payload, timing)
    if two_pass:
        timing["qdrant_scroll_slim_ms"] = timing["qdrant_scroll_ms"]
    else:
        timing["qdrant_scroll_slim_ms"] = 0.0

    t0 = time.perf_counter()
    candidates = []
    reversed_range_count = 0
    for point in points:
        payload = point.payload or {}
        identity_value = _first_payload_value(payload, _ARTICLE_IDENTITY_FIELDS)
        if _normalize_legal_identifier(identity_value) != target_identity:
            continue
        article_value = _first_payload_value(payload, _ARTICLE_VALUE_FIELDS)
        range_match = re.fullmatch(r"(\d+)\s*-\s*(\d+)", article_value.strip())
        if range_match and int(range_match.group(1)) > int(range_match.group(2)):
            reversed_range_count += 1
            _log.info(
                "[ArticleLookup] reversed range point=%s instrument=%s value=%s",
                point.id,
                instrument,
                article_value,
            )
        candidates.append((str(point.id), payload, article_value))
    timing["client_identity_filter_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    timing["points_after_identity_filter"] = len(candidates)

    if not candidates:
        _ARTICLE_LOOKUP_TIMING_LAST = timing
        return {
            "case": "C",
            "instrument": instrument,
            "article": target_article,
            "chunks": [],
            "article_not_in_document": False,
            "identity_collision": False,
            "collision_document_count": 0,
            "reversed_range_count": reversed_range_count,
        }

    t0 = time.perf_counter()
    matched = []
    for point_id, payload, article_value in candidates:
        match_key = _article_value_match_key(article_value, target_article)
        if match_key is not None:
            matched.append((match_key, point_id, payload))
    timing["article_range_selection_ms"] = round((time.perf_counter() - t0) * 1000, 1)

    t0 = time.perf_counter()
    if matched:
        collision_before: dict[str, Any] = {"identity_collision": False, "collision_document_count": 0}
        tiebreak_audit: dict[str, Any] | None = None
        if _lookup_tiebreak_enabled():
            if two_pass:
                hydrate_ids = [point_id for _, point_id, _ in matched]
                t_fetch_all = time.perf_counter()
                full_all = _fetch_article_lookup_full_payloads(hydrate_ids)
                timing["qdrant_full_payload_fetch_ms"] = round(
                    (time.perf_counter() - t_fetch_all) * 1000, 1
                )
                timing["full_payload_fetch_count"] = len(hydrate_ids)
                matched = [
                    (key, point_id, full_all.get(str(point_id), payload))
                    for key, point_id, payload in matched
                ]
            collision_before = _article_collision_metadata([payload for _, _, payload in matched])
            matched, tiebreak_audit = _apply_lookup_tiebreak(matched, target_article)
            timing["lookup_tiebreak"] = tiebreak_audit
            if not matched:
                timing["article_range_selection_ms"] = round(
                    (time.perf_counter() - t0) * 1000, 1
                )
                timing["matched_article_count"] = 0
                timing["returned_chunk_count"] = 0
                _ARTICLE_LOOKUP_TIMING_LAST = timing
                return {
                    "case": "B",
                    "instrument": instrument,
                    "article": target_article,
                    "chunks": [],
                    "article_not_in_document": True,
                    "identity_collision": collision_before["identity_collision"],
                    "collision_document_count": collision_before["collision_document_count"],
                    "reversed_range_count": reversed_range_count,
                }

        matched.sort(key=lambda item: (item[0], item[1]))
        returned_matches = matched[:top_k]
        if two_pass and not _lookup_tiebreak_enabled():
            selected_ids = [point_id for _, point_id, _ in returned_matches]
            t_fetch = time.perf_counter()
            full_payloads = _fetch_article_lookup_full_payloads(selected_ids)
            timing["qdrant_full_payload_fetch_ms"] = round((time.perf_counter() - t_fetch) * 1000, 1)
            timing["full_payload_fetch_count"] = len(selected_ids)
            chunks = [
                _payload_to_retrieval_chunk(point_id, full_payloads.get(str(point_id), {}))
                for _, point_id, _ in returned_matches
            ]
            collision = _article_collision_metadata(
                [full_payloads.get(str(point_id), {}) for _, point_id, _ in returned_matches]
            )
        else:
            chunks = [
                _payload_to_retrieval_chunk(point_id, payload)
                for _, point_id, payload in returned_matches
            ]
            collision = _article_collision_metadata(
                [payload for _, _, payload in returned_matches]
            )
        if _lookup_tiebreak_enabled():
            # Observe the pre-pick collision; do not hide duplicate ingest.
            collision = {
                "identity_collision": bool(
                    collision_before.get("identity_collision") or collision.get("identity_collision")
                ),
                "collision_document_count": max(
                    int(collision_before.get("collision_document_count") or 0),
                    int(collision.get("collision_document_count") or 0),
                ),
            }
        timing["payload_assembly_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        timing["matched_article_count"] = len(matched)
        timing["returned_chunk_count"] = len(chunks)
        _ARTICLE_LOOKUP_TIMING_LAST = timing
        return {
            "case": "A",
            "instrument": instrument,
            "article": target_article,
            "chunks": chunks,
            "article_not_in_document": False,
            **collision,
            "reversed_range_count": reversed_range_count,
        }

    candidates.sort(key=lambda item: item[0])
    returned_candidates = candidates[:top_k]
    if two_pass:
        selected_ids = [point_id for point_id, _, _ in returned_candidates]
        t_fetch = time.perf_counter()
        full_payloads = _fetch_article_lookup_full_payloads(selected_ids)
        timing["qdrant_full_payload_fetch_ms"] = round((time.perf_counter() - t_fetch) * 1000, 1)
        timing["full_payload_fetch_count"] = len(selected_ids)
        chunks = [
            _payload_to_retrieval_chunk(point_id, full_payloads.get(str(point_id), {}))
            for point_id, _, _ in returned_candidates
        ]
        collision = _article_collision_metadata(
            [full_payloads.get(str(point_id), {}) for point_id, _, _ in returned_candidates]
        )
    else:
        chunks = [
            _payload_to_retrieval_chunk(point_id, payload)
            for point_id, payload, _ in returned_candidates
        ]
        collision = _article_collision_metadata(
            [payload for _, payload, _ in returned_candidates]
        )
    timing["payload_assembly_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    timing["matched_article_count"] = 0
    timing["returned_chunk_count"] = len(chunks)
    _ARTICLE_LOOKUP_TIMING_LAST = timing
    return {
        "case": "B",
        "instrument": instrument,
        "article": target_article,
        "chunks": chunks,
        "article_not_in_document": True,
        **collision,
        "reversed_range_count": reversed_range_count,
    }


def _lm_studio_load(model_id: str) -> bool:
    """
    Load a model into LM Studio via the /api/v0 management API.
    Silently succeeds if the model is already loaded or if the API is unavailable.
    Returns True on success, False on failure (caller may proceed anyway).
    """
    global _LM_STUDIO_LOADED_MODEL
    try:
        r = _req_mgmt.get("http://localhost:1234/api/v1/models", timeout=10)
        body = r.json()
        models = body.get("models") or body.get("data") or []
        for m in models:
            if m.get("key") == model_id and m.get("loaded_instances"):
                _log.info(f"[LMStudio] {model_id} already loaded — skipping load call")
                global _LM_STUDIO_LOADED_MODEL
                _LM_STUDIO_LOADED_MODEL = model_id
                return True
    except Exception:
        pass  # If check fails, proceed to load normally

    if _LM_STUDIO_LOADED_MODEL is not None and _LM_STUDIO_LOADED_MODEL != model_id:
        _log.error(
            f"[LMStudio] SAFETY BLOCK: attempted to load {model_id} "
            f"but {_LM_STUDIO_LOADED_MODEL} is still tracked as loaded. "
            f"Ejecting first."
        )
        _lm_studio_eject(_LM_STUDIO_LOADED_MODEL)
    try:
        r = _req_mgmt.post(
            f"{_LM_STUDIO_MGMT_BASE}/models/load",
            json={"model": model_id},
            timeout=120,
        )
        if r.status_code == 500:
            _log.error(f"[LMStudio] load {model_id} → HTTP 500: {r.text[:120]}")
            raise RuntimeError(f"LM Studio load failed with HTTP 500 for model {model_id}")
        if r.status_code in (200, 201):
            _log.info(f"[LMStudio] Loaded {model_id}")
            _LM_STUDIO_LOADED_MODEL = model_id
            return True
        if r.status_code == 204:
            _log.info(f"[LMStudio] Loaded {model_id}")
            return True
        # 409 = already loaded — treat as success
        if r.status_code == 409:
            _log.debug(f"[LMStudio] {model_id} already loaded")
            _LM_STUDIO_LOADED_MODEL = model_id
            return True
        _log.warning(f"[LMStudio] load {model_id} → HTTP {r.status_code}: {r.text[:120]}")
        return False
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            raise
        _log.warning(f"[LMStudio] load {model_id} failed: {exc}")
        return False


def _lm_studio_eject(model_id: str) -> bool:
    """
    Unload a model from LM Studio via the /api/v0 management API.
    Silently succeeds if the model is not loaded or if the API is unavailable.
    Returns True on success, False on failure.
    """
    global _LM_STUDIO_LOADED_MODEL
    try:
        models_resp = _req_mgmt.get(f"{_LM_STUDIO_MGMT_BASE}/models", timeout=10)
        body = models_resp.json()
        _log.info(f"[LMStudio] GET /api/v1/models response: {body}")
        models = body.get("models") or body.get("data") or []
        instance_id = None
        for m in models:
            if m.get("key") == model_id:
                instances = m.get("loaded_instances", [])
                if not instances:
                    _log.info(f"[LMStudio] {model_id} already unloaded")
                    _LM_STUDIO_LOADED_MODEL = None
                    return True
                instance_id = instances[0].get("id")
                break

        if not instance_id:
            _log.warning(f"[LMStudio] {model_id} not found in model list")
            _LM_STUDIO_LOADED_MODEL = None
            return True

        _req_mgmt.patch(
            f"{_LM_STUDIO_MGMT_BASE}/models/{model_id}",
            json={"model": model_id, "ttl": 0},
            timeout=10
        )
        _log.info(f"[LMStudio] Set TTL=0 for {model_id} before eject")
        r = _req_mgmt.post(
            "http://localhost:1234/api/v1/models/unload",
            json={"instance_id": instance_id},
            timeout=30,
        )
        _log.info(f"[LMStudio] Eject response: {r.status_code} {r.text[:200]}")
        if r.status_code in (200, 204):
            _log.info(f"[LMStudio] Ejected {model_id}")
            ok = True
        else:
            ok = True
            if r.status_code == 404:
                _log.debug(f"[LMStudio] {model_id} was not loaded")
                ok = True
            else:
                _log.warning(f"[LMStudio] eject {model_id} → HTTP {r.status_code}: {r.text[:120]}")

        try:
            post = _req_mgmt.get(f"{_LM_STUDIO_MGMT_BASE}/models", timeout=10)
            body = post.json()
            models = body.get("models") or body.get("data") or []
            loaded = [m.get("key") for m in models if m.get("loaded_instances")]
            _log.info(f"[LMStudio] Post-eject still loaded: {loaded}")
        except Exception as exc:
            _log.warning(f"[LMStudio] Post-eject verification failed: {exc}")

        _LM_STUDIO_LOADED_MODEL = None
        return ok
    except Exception as exc:
        _log.warning(f"[LMStudio] eject {model_id} failed: {exc}")
        _LM_STUDIO_LOADED_MODEL = None
        return True


def _wait_for_model_ready(model_id: str, max_wait: int = 120) -> bool:
    """Poll LM Studio until the model has a loaded_instances entry (i.e. is warm)."""
    import time
    _log.info(f"[LMStudio] Waiting for {model_id} to be ready (max {max_wait}s)...")
    for elapsed in range(max_wait):
        try:
            r = _req_mgmt.get(
                f"{_LM_STUDIO_MGMT_BASE}/models",
                timeout=5
            )
            if r.status_code == 200:
                body = r.json()
                models = body.get("models") or body.get("data") or []
                for m in models:
                    key = m.get("key") or m.get("id", "")
                    if key == model_id and m.get("loaded_instances"):
                        _log.info(f"[LMStudio] {model_id} ready after {elapsed}s")
                        return True
        except Exception:
            pass
        time.sleep(1)
    _log.warning(f"[LMStudio] {model_id} not confirmed ready after {max_wait}s — proceeding anyway")
    return False


# ── Step 5: Ranking (dedup → tier weighting → top-N) ─────────────────────────


def _rerank_via_local_llm(query: str, chunks: list[dict], top_n: int) -> list[dict] | None:
    """Score every candidate sequentially with local Qwen3-Reranker-8B.

    The GGUF has no native rank head, so LM Studio cannot expose /v1/rerank.
    Its score-only prompt is used through chat completion instead. Any load,
    transport, or non-schema output failure invalidates the entire rerank pass
    and preserves the established hybrid-score fallback.
    """
    if not _lm_studio_load(RERANKER_MODEL):
        _log.error("[Rerank] local Qwen3-Reranker-8B could not be loaded — hybrid-score order kept")
        return None
    if not _wait_for_model_ready(RERANKER_MODEL):
        _log.error("[Rerank] local Qwen3-Reranker-8B was not ready — hybrid-score order kept")
        return None

    scored: list[dict] = []
    try:
        for index, chunk in enumerate(chunks, start=1):
            user_message = (
                f"QUERY:\n{query[:2000]}\n\n"
                f"DOCUMENT CHUNK:\n{chunk['text'][:6000]}\n\n"
                "Return the relevance score now. /no_think"
            )
            response = _lm_studio.chat.completions.create(
                model=RERANKER_MODEL,
                messages=[
                    {"role": "system", "content": _LOCAL_RERANK_SYSTEM},
                    {"role": "user", "content": user_message},
                    # Qwen3's documented stateless hard switch: a closed
                    # thinking turn prevents reasoning-channel token spend.
                    {"role": "assistant", "content": "<think>\n\n</think>\n\n"},
                ],
                temperature=0,
                max_tokens=8,
                stop=["\n"],
            )
            emission = (response.choices[0].message.content or "").strip()
            if not re.fullmatch(r"(?:10|[0-9])", emission):
                raise ValueError(f"candidate {index}: expected integer score 0..10, got {emission!r}")
            scored_chunk = dict(chunk)
            scored_chunk["rerank_score"] = float(emission) / 10.0
            scored_chunk["rerank_method"] = "local_qwen3_reranker_llm"
            scored.append(scored_chunk)
        _log.info(f"[Rerank] local Qwen3-Reranker-8B scored {len(scored)} candidates sequentially")
        return sorted(scored, key=lambda c: c["rerank_score"], reverse=True)
    except Exception as exc:
        _log.warning(f"[Rerank] local Qwen3-Reranker-8B failed — hybrid-score order kept: {exc}")
        return None


def rank_chunks(chunks: list[dict], top_n: int = RERANKER_TOP_N, query: str = "") -> list[dict]:
    """
    Rank retrieved chunks: text dedup → optional local-Qwen score pass →
    normalized tier weighting → top_n. Default path is model-free and tags
    chunks rerank_method="none"; with _RERANK_BACKEND="local_llm" chunks are
    scored sequentially by local Qwen3-Reranker-8B.
    """
    if not chunks:
        return []

    # Dedup near-duplicates. Signature is content-only: chunk_id is unique per
    # point, so including it would make every signature unique and the dedup
    # would never fire.
    deduped = []
    seen_signatures: set[str] = set()
    for c in chunks:
        normalized = " ".join(c["text"].lower().split())[:1000]
        signature_hash = hashlib.md5(normalized.encode()).hexdigest()
        if signature_hash not in seen_signatures:
            seen_signatures.add(signature_hash)
            deduped.append(c)

    removed = len(chunks) - len(deduped)
    if removed:
        _log.info(f"[Ranking] Dedup removed {removed}/{len(chunks)} chunks — {len(deduped)} remain")

    result = None
    if _RERANK_BACKEND == "local_llm" and query:
        result = _rerank_via_local_llm(query, deduped, top_n)
    if result is None:
        result = []
        for c in deduped:
            c = dict(c)
            c["rerank_score"] = c.get("score", 0.0)
            c["rerank_method"] = "none"
            result.append(c)
    # Tier weighting over the full deduped candidate set, then cut to top_n —
    # tier authority can promote a chunk into the final context, not just
    # reorder within it (followup_2 H.2).
    return _apply_tier_weight(result)[:top_n]


def _apply_tier_weight(chunks: list[dict]) -> list[dict]:
    """
    Apply TIER_WEIGHT multiplier to reranker scores, then re-sort.
    Pushes higher-authority sources (tier 1-2) to the top of context
    without removing lower-tier recall helpers from the candidate pool.

    rerank_score is min-max normalized to [0,1] across the candidate set first,
    so adjusted_score is on a stable scale regardless of rerank method
    (native vs passthrough) and comparable across queries.
    """
    if not chunks:
        return chunks
    raws = [float(c.get("rerank_score", c.get("score", 0))) for c in chunks]
    lo, hi = min(raws), max(raws)
    spread = hi - lo
    for c, raw in zip(chunks, raws):
        norm = (raw - lo) / spread if spread > 0 else 1.0  # all-equal → treat all as 1.0
        tier = int(c.get("source_tier", 4))
        c["adjusted_score"] = round(norm * TIER_WEIGHT.get(tier, 0.6), 4)
    chunks.sort(key=lambda x: x["adjusted_score"], reverse=True)
    return chunks


# ── Step 6: Context preparation ───────────────────────────────────────────────

# Vietnamese legal term tagging — highlight key legal structures
_VN_TERM_PATTERNS = [
    (r"\bĐiều\s+\d+", "§"),        # Article references
    (r"\bKhoản\s+\d+", "¶"),       # Clause references
    (r"\bNghị định\s+\d+", "ND"),  # Decrees
    (r"\bThông tư\s+\d+", "TT"),   # Circulars
    (r"\bLuật\s+[A-ZĐẮẶẠ]", "L"), # Laws
]


def _tag_vn_terms(text: str) -> str:
    """Add inline tags to Vietnamese legal structural references."""
    for pattern, tag in _VN_TERM_PATTERNS:
        text = re.sub(pattern, lambda m, t=tag: f"{m.group()} [{t}]", text)
    return text


def _repair_boundary(text: str) -> str:
    """Strip leading/trailing sentence fragments (sentences cut mid-thought)."""
    # Remove leading fragment (no capital start after stripping)
    lines = text.strip().split("\n")
    if lines and lines[0] and lines[0][0].islower():
        lines = lines[1:]
    return "\n".join(lines).strip()


def prepare_context(chunks: list[dict], billboard_doc: str | None = None) -> list[dict]:
    """
    Enrich each chunk with:
    - CHUNK_ID for citation forcing
    - Score metadata string
    - Boundary-repaired text
    - Vietnamese legal term tags
    """
    if billboard_doc and str(billboard_doc).strip():
        raise RuntimeError(
            "Uploads are not legal sources. The billboard_doc route has been retired; "
            "user-supplied text must not become a citable corpus chunk."
        )
    filtered_chunks = _filter_gazette_blobs(chunks)
    if not filtered_chunks:
        _log.warning("[prepare_context] gazette filter would remove all chunks — skipping")
        filtered_chunks = chunks

    prepared = []

    for i, c in enumerate(filtered_chunks):
        chunk_id = f"CHUNK_{i+1}_{c.get('chunk_id', str(i))[:8]}"
        text = _repair_boundary(c.get("text", ""))
        text = _tag_vn_terms(text)
        eff_date = c.get("effective_date") or c.get("ngay_co_hieu_luc", "")
        issue_date = c.get("issue_date", "")
        status_val = c.get("status", "")
        # CJ7b: derived empty is authoritative (suppress); do not echo stored NOT_YET.
        if "hieu_luc_as_of_today" in c:
            hieu = str(c.get("hieu_luc_as_of_today") or "").strip()
        else:
            hieu = str(c.get("hieu_luc_state") or "").strip()
        meta_parts = [
            f"[{chunk_id}]",
            c.get("type", "") or c.get("loai_van_ban", ""),
            c.get("authority", "") or c.get("co_quan_ban_hanh", ""),
            c.get("date", "") or c.get("ngay_ban_hanh", ""),
        ]
        if issue_date:
            meta_parts.append(f"Ban hành: {issue_date}")
        if eff_date:
            meta_parts.append(f"Hiệu lực từ: {eff_date}")
        # Runtime-derived force state for the model; never claim force from UNKNOWN/empty
        if hieu and hieu != "UNKNOWN":
            meta_parts.append(f"hieu_luc_state: {hieu}")
        elif status_val and "hieu_luc_as_of_today" not in c:
            meta_parts.append(f"Trạng thái: {status_val}")
        meta_parts.append(f"score={c.get('rerank_score', c.get('score', 0)):.2f}")
        meta = " | ".join(p for p in meta_parts if p)
        prepared.append({
            **_apply_citability_exclusion(c),
            "chunk_id": chunk_id,
            "text": text,
            "meta_header": meta,
        })
    return prepared


def _filter_gazette_blobs(chunks: list[dict]) -> list[dict]:
    return [
        c for c in chunks
        if not (
            (
                c.get("_pipeline") == "gazette-split"
                or c.get("pipeline") == "gazette-split"
            )
            and len(str(c.get("text", ""))) > 5000
        )
    ]


# ── Full pipeline ─────────────────────────────────────────────────────────────

def query_vn_law(
    question: str,
    top_k: int = RERANKER_TOP_N,
    filters: dict | None = None,
    use_hyde: bool = False,
    billboard_doc: str | None = None,
    relevance_threshold: float | None = None,
) -> dict:
    """
    Full RAG retrieval pipeline for the vn_law collection.
    billboard_doc is retired (CD1): any non-empty value raises.
    """
    if billboard_doc and str(billboard_doc).strip():
        raise RuntimeError(
            "Uploads are not legal sources. The billboard_doc route has been retired; "
            "user-supplied text must not become a citable corpus chunk."
        )
    pl = PipelineLogger(question)
    cache_hit = False
    qhash = _query_hash(question, filters)

    is_noise = False
    relevance_score = 0.0

    # ── 0. Deterministic án lệ lookup (exact so_an_le — bypasses ranking) ──
    if _ANLE_LOOKUP_ENABLED:
        with pl.begin("Deterministic án lệ lookup") as step:
            anle = _resolve_anle_lookup(question, top_k=top_k, filters=filters)
            if anle is not None and anle.get("hit") and anle.get("chunks"):
                step.ok(
                    f"so_an_le={anle['so_an_le']} chunks={len(anle['chunks'])}",
                    data=anle,
                )
                raw_chunks = anle["chunks"]
                chunks = prepare_context(raw_chunks, billboard_doc=billboard_doc)
                summary = pl.summary()
                _log.info(summary)
                rag_timing = build_rag_stage_timing_ms(pl)
                return {
                    "chunks": chunks,
                    "pipeline_log": summary,
                    "cache_hit": False,
                    "rerank_method": "none",
                    "embed_backend_used": "none",
                    "retrieval_method": "deterministic_anle_lookup",
                    "so_an_le": anle["so_an_le"],
                    "article_lookup_case": None,
                    "article_lookup_instrument": None,
                    "article_lookup_article": None,
                    "is_noise": False,
                    "relevance_score": 1.0,
                    "rag_stage_timing_ms": rag_timing,
                }
            if anle is not None and anle.get("so_an_le"):
                step.skip(f"so_an_le={anle['so_an_le']} — no exact payload hit; fall through")
            else:
                step.skip("no án lệ identifier in query")

    # ── 1. Deterministic article lookup ──────────────────────────────────
    article_lookup_early: dict | None = None
    if _ARTICLE_LOOKUP_ENABLED:
        with pl.begin("Deterministic article lookup") as step:
            lookup = _resolve_article_lookup(question, top_k=top_k, filters=filters)
            if lookup["case"] in {"A", "B"}:
                detail = (
                    f"case={lookup['case']} instrument={lookup['instrument']} "
                    f"article={lookup['article']} chunks={len(lookup['chunks'])} "
                    f"reversed_ranges={lookup['reversed_range_count']}"
                )
                step.ok(detail, data=lookup)
                article_lookup_early = lookup
            else:
                step.skip("case=C - instrument unresolved or query lacks instrument/article")

        if article_lookup_early is not None:
            raw_chunks = article_lookup_early["chunks"]
            chunks = prepare_context(raw_chunks, billboard_doc=billboard_doc)
            summary = pl.summary()
            _log.info(summary)
            rag_timing = build_rag_stage_timing_ms(pl)
            return {
                "chunks": chunks,
                "pipeline_log": summary,
                "cache_hit": False,
                "rerank_method": "none",
                "embed_backend_used": "none",
                "retrieval_method": "deterministic_article_lookup",
                "article_lookup_case": article_lookup_early["case"],
                "article_not_in_document": article_lookup_early["article_not_in_document"],
                "article_lookup_instrument": article_lookup_early.get("instrument"),
                "article_lookup_article": article_lookup_early.get("article"),
                "identity_collision": article_lookup_early["identity_collision"],
                "collision_document_count": article_lookup_early["collision_document_count"],
                "reversed_range_count": article_lookup_early["reversed_range_count"],
                "is_noise": False,
                "relevance_score": 1.0,
                "rag_stage_timing_ms": rag_timing,
            }

    cached_hyde: str | None = None
    if use_hyde:
        with pl.begin("HyDE cache check") as step:
            cache = _load_hyde_cache()
            entry = cache.get(qhash)
            if isinstance(entry, str) and entry.strip():
                cached_hyde = entry
                cache_hit = True
                step.ok(f"hit — HyDE doc reused ({len(entry)} chars), retrieval runs fresh")
            else:
                step.skip("miss — will generate HyDE doc")

    # ── 2. Query transformation ───────────────────────────────────────────
    with pl.begin("Query transformation") as step:
        transformed = transform_query(question, generate_hyde=use_hyde, hyde_doc=cached_hyde)
        detail = "expanded"
        if use_hyde:
            detail += f", HyDE doc {len(transformed['hyde_doc'])} chars"
        step.ok(detail, data=transformed)

    # ── 3. Embedding (API call — no local model load on the default path) ─
    with pl.begin(f"Qwen3-Embedding-8B ({_EMBED_BACKEND})") as step:
        vector = _embed_dual(transformed)
        step.ok(f"dim={len(vector)} backend={_LAST_EMBED_BACKEND_USED}")

    # ── 4. Hybrid search ──────────────────────────────────────────────────
    raw_chunks = []
    with pl.begin(f"Qdrant hybrid search (top-{SEARCH_TOP_K})") as step:
        raw_chunks = _hybrid_search(
            vector,
            query_text=transformed["expanded"],   # enables BM25 re-scoring
            top_k=SEARCH_TOP_K,
            filters=filters,
        )
        if not raw_chunks:
            step.fail("no results")
            if not billboard_doc:
                _log.info(pl.summary())
                rag_timing = build_rag_stage_timing_ms(pl)
                return {
                    "chunks": [],
                    "pipeline_log": pl.summary(),
                    "cache_hit": cache_hit,
                    "rerank_method": "none",
                    "embed_backend_used": _LAST_EMBED_BACKEND_USED,
                    "retrieval_method": "hybrid",
                    "article_lookup_case": "C" if _ARTICLE_LOOKUP_ENABLED else None,
                    "article_not_in_document": False,
                    "article_lookup_instrument": None,
                    "article_lookup_article": None,
                    "identity_collision": False,
                    "collision_document_count": 0,
                    "reversed_range_count": 0,
                    "is_noise": True,
                    "relevance_score": 0.0,
                    "rag_stage_timing_ms": rag_timing,
                }
            else:
                raw_chunks = []
        else:
            step.ok(f"{len(raw_chunks)} hits, top score={raw_chunks[0]['score']:.3f}")

    # ── 5. Ranking (dedup → tier weighting → top-k) ───────────────────────
    ranked = []
    with pl.begin(f"Dedup + tier ranking → top-{top_k}") as step:
        if raw_chunks:
            ranked = rank_chunks(raw_chunks, top_n=top_k, query=question)
            if ranked:
                step.ok(f"{len(ranked)} chunks, top adjusted={ranked[0].get('adjusted_score', 0):.2f}")
            else:
                step.fail("ranking returned nothing — using raw top-k")
                ranked = raw_chunks[:top_k]
        else:
            step.skip("no raw chunks to rank")
            ranked = []

    # If no billboard_doc, check relevance from top Qdrant chunk score
    if not billboard_doc:
        if ranked:
            relevance_score = ranked[0].get("score", 0.0)
        else:
            relevance_score = 0.0
        thresh = relevance_threshold if relevance_threshold is not None else 0.75
        if relevance_score < thresh:
            is_noise = True

    # ── 6. Context preparation ────────────────────────────────────────────
    with pl.begin("Context preparation") as step:
        chunks = prepare_context(ranked, billboard_doc=billboard_doc)
        step.ok(f"{len(chunks)} chunks with CHUNK_IDs + VN tags")

    # Cache the HyDE doc only — never the retrieved chunks (staleness risk)
    if use_hyde and not cache_hit and transformed["hyde_doc"]:
        cache = _load_hyde_cache()
        cache[qhash] = transformed["hyde_doc"]
        _save_hyde_cache(cache)

    summary = pl.summary()
    _log.info(summary)
    rag_timing = build_rag_stage_timing_ms(pl)
    return {
        "chunks": chunks,
        "pipeline_log": summary,
        "cache_hit": cache_hit,
        "rerank_method": "none",
        "embed_backend_used": _LAST_EMBED_BACKEND_USED,
        "retrieval_method": "hybrid",
        "article_lookup_case": "C" if _ARTICLE_LOOKUP_ENABLED else None,
        "article_not_in_document": False,
        "article_lookup_instrument": None,
        "article_lookup_article": None,
        "identity_collision": False,
        "collision_document_count": 0,
        "reversed_range_count": 0,
        "is_noise": is_noise,
        "relevance_score": round(relevance_score, 4),
        "rag_stage_timing_ms": rag_timing,
    }


# ── Generation + faithfulness (Steps 7–11) ────────────────────────────────────

def _format_context_block(chunks: list[dict]) -> str:
    """
    Format prepared chunks into a context block for LLM generation.
    Tags each chunk with its citation authority tier:
      [CITABLE SOURCE | tier=N | type]       → can be cited as legal authority
      [CONTEXT ONLY — DO NOT CITE AS AUTHORITY | tier=N | type] → judgment/precedent context
      [BACKGROUND CONTEXT — NOT FOR CITATION] → synthetic QA / recall helpers
    """
    parts = []
    for c in chunks:
        role = c.get("retrieval_role", "context_only")
        tier = c.get("source_tier", 4)
        stype = c.get("type") or c.get("source_type", "")
        cid = c.get("chunk_id", "")

        if role == "citable" and c.get("citable"):
            tag = f"[CITABLE SOURCE | tier={tier} | {stype}] {cid}"
        elif role == "context_only":
            tag = f"[CONTEXT ONLY — DO NOT CITE AS AUTHORITY | tier={tier} | {stype}] {cid}"
        else:
            tag = f"[BACKGROUND CONTEXT — NOT FOR CITATION] {cid}"

        parts.append(
            f"--- {tag} ---\n"
            f"Nguồn: {c.get('nguon_url', 'N/A')}\n"
            f"Nội dung:\n{c['text']}\n"
        )
    return "\n".join(parts)


GENERATION_SYSTEM = harness_system_hint()


def generate_with_citations(question: str, chunks: list[dict], llm_client: OpenAI, model: str) -> str:
    """
    Step 7: LLM generation with CHUNK_ID citation forcing.
    The law harness is injected into the latest user turn per guardrails.yaml.
    """
    context_block = _format_context_block(chunks)
    harness_prompt = build_law_harness_prompt(question, chunks)
    messages = [
        {"role": "system", "content": GENERATION_SYSTEM},
        {
            "role": "user",
            "content": (
                f"{harness_prompt}\n\n"
                f"CONTEXT:\n{context_block}\n\n"
                f"QUESTION:\n{question}"
            ),
        },
    ]
    resp = llm_client.chat.completions.create(
        model=model, messages=messages, max_tokens=1500, temperature=0.1,
    )
    return (resp.choices[0].message.content or "").strip()

_CHUNK_FULL_ID_RE = re.compile(r"^CHUNK_\d+_[A-Za-z0-9]+$")
_CHUNK_BARE_ID_RE = re.compile(r"^CHUNK_(\d+)$")
_CHUNK_BRACKET_RE = re.compile(r"\[([^\[\]]*CHUNK[^\[\]]*)\]")


def _citable_chunk_position_map(chunks: list[dict]) -> dict[str, str]:
    """Map [CHUNK_n] to the full [CHUNK_n_hash] for citable chunks in this context."""
    mapping: dict[str, str] = {}
    for chunk in chunks:
        if not chunk.get("citable"):
            continue
        chunk_id = str(chunk.get("chunk_id") or "")
        match = re.match(r"^CHUNK_(\d+)_", chunk_id)
        if match:
            mapping[f"[CHUNK_{match.group(1)}]"] = f"[{chunk_id}]"
    return mapping


def _normalize_emitted_citation_ids(answer_fragment: str, chunks: list[dict]) -> list[str]:
    """
    Normalize generated citation syntax before validation:
    - [CHUNK_1, CHUNK_2] -> [CHUNK_1], [CHUNK_2]
    - [CHUNK_n] -> [CHUNK_n_hash] using this answer's citable context position map
    - [CHUNK_n_hash] stays unchanged
    """
    pos_map = _citable_chunk_position_map(chunks)
    normalized: list[str] = []
    for bracket in _CHUNK_BRACKET_RE.findall(answer_fragment or ""):
        for part in bracket.split(","):
            token = part.strip()
            token = token.strip("[]")
            if _CHUNK_FULL_ID_RE.match(token):
                normalized.append(f"[{token}]")
                continue
            bare = _CHUNK_BARE_ID_RE.match(token)
            if bare:
                normalized.append(pos_map.get(f"[{token}]", f"[{token}]"))
                continue
            normalized.append(f"[{token}]")
    return normalized


def validate_citations(answer: str, chunks: list[dict]) -> dict[str, list[str]]:
    """
    Step 8: Post-gen structural validator (eval / offline rag path).
    Reports invalid emitted IDs separately from uncited sentences.
    The caller decides which result is blocking.

    ID membership uses the shared mechanical resolver (prefix-aware).
    Valid set here remains citable-only — eval policy, NOT the live gate.
    Uncited sentences stay eval-only / non-blocking in the rag caller.
    """
    valid_bare = {str(c["chunk_id"]) for c in chunks if c.get("citable")}
    # Sentence splitter: split on !/?  (always) or on .  only when followed by
    # whitespace + a capital letter.  This avoids false splits on abbreviations
    # (TP.HCM), decimals (3.14%), or inline citations ([CHUNK_1_abc]).
    sent_split = re.compile(r'(?<=[!?])\s+|(?<=\.)\s+(?=[A-ZĐẮẶẠ"\'])')
    _FALLBACK_SENTENCE = "Không tìm thấy thông tin phù hợp trong corpus."
    _LIST_LEAD_RE = re.compile(r"^\s*(?:[-*+•]|\d+[.)]|[a-zđ][.)])\s+")

    invalid_citation_ids = []
    uncited_sentences = []
    for sentence in sent_split.split(answer):
        sentence = sentence.strip()
        if len(sentence) < 20:  # skip short fragments / headers
            continue
        # Structural lines carry no claims of their own — exempt:
        #   markdown headers / lines ending with ':' (section lead-ins)
        #   short list-item lead-ins (< 60 chars)
        #   the literal corpus-miss fallback sentence
        if sentence.startswith("#") or sentence.rstrip("*_ ").endswith(":"):
            continue
        if _LIST_LEAD_RE.match(sentence) and len(sentence) < 60:
            continue
        if _FALLBACK_SENTENCE in sentence:
            continue
        cited_ids = _normalize_emitted_citation_ids(sentence, chunks)
        if not cited_ids:
            uncited_sentences.append(sentence)
            continue
        invalid_ids = [
            cid
            for cid in cited_ids
            if not token_resolves(cid.strip("[]"), valid_bare)
        ]
        if invalid_ids:
            invalid_citation_ids.append(
                f"Invalid/non-citable citation {', '.join(invalid_ids)}: {sentence}"
            )

    return {
        "invalid_citation_ids": invalid_citation_ids,
        "uncited_sentences": uncited_sentences,
    }


def check_faithfulness_reverse(answer: str, chunks: list[dict], llm_client: OpenAI, model: str) -> dict:
    """
    Step 10: Reverse faithfulness — does the context contain important caveats
    (exceptions, conditions, penalties, deadlines) that the answer omitted?
    Returns {"score": 0-10, "verdict": "pass|fail", "omissions": [...]}
    """
    # Full chunk text — an omission check on truncated evidence is meaningless.
    # Proportional guard + flag when the combined context exceeds the budget.
    texts, context_truncated = _proportional_truncate(
        [c["text"] for c in chunks], _VERIFY_CTX_BUDGET
    )
    if context_truncated:
        _log.warning(
            f"[check_faithfulness_reverse] context exceeded {_VERIFY_CTX_BUDGET} chars — "
            "chunks truncated proportionally; verdict is on partial evidence"
        )
    context_text = "\n\n".join(texts)
    prompt = (
        f"Context:\n{context_text}\n\n"
        f"Answer:\n{answer}\n\n"
        "Does the context contain important caveats, exceptions, conditions, deadlines, "
        "or penalties that the answer OMITTED? List any omissions. "
        "Then score completeness 0-10 (10 = nothing important was omitted). "
        "Format:\nOMISSIONS: <list or 'none'>\nSCORE: <0-10>"
    )
    try:
        r = llm_client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": prompt}], max_tokens=300, temperature=0.0,
        )
        content = r.choices[0].message.content or ""
        score_m = re.search(r"SCORE:\s*(\d+)", content)
        score = int(score_m.group(1)) if score_m else 5
        return {
            "score": score,
            "verdict": "pass" if score >= 7 else "fail",
            "raw": content,
            "context_truncated": context_truncated,
        }
    except Exception as e:
        return {"score": -1, "verdict": "fail", "raw": str(e), "context_truncated": context_truncated}


# ── JSON extraction helper (used by score_quality) ───────────────────────────
# The adversarial 3-judge panel (prosecute/defend/preside/judge_faithfulness)
# was removed 2026-06-10 — dead code whose sub-functions no longer existed.
# verify_answer() below is its replacement.


def _judge_json(raw: str) -> dict:
    """Extract and parse the first JSON object from raw LLM output."""
    clean = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    clean = re.sub(r"\s*```$", "", clean)
    start = clean.find("{")
    if start == -1:
        raise ValueError("no JSON object in response")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(clean)):
        c = clean[i]
        if esc:
            esc = False
            continue
        if c == "\\":
            esc = True
            continue
        if c == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return json.loads(clean[start : i + 1])
    raise ValueError("unterminated JSON object")


# ── Step 11 (new): Structured single-call verification ───────────────────────

# Combined-context budget for judge prompts (verify_answer / reverse check).
# Verifiers must see the same evidence the generator saw — full chunk text —
# unless the total exceeds this budget, in which case each chunk is truncated
# proportionally and the result is flagged context_truncated.
_VERIFY_CTX_BUDGET = 24_000


def _proportional_truncate(texts: list[str], budget: int) -> tuple[list[str], bool]:
    """Truncate each text proportionally so the combined length fits budget.

    Returns (texts, truncated_flag). Texts are returned unchanged when the
    combined length is within budget.
    """
    total = sum(len(t) for t in texts)
    if total <= budget or not texts:
        return texts, False
    ratio = budget / total
    return [t[: max(1, int(len(t) * ratio))] for t in texts], True


_VERIFY_SYSTEM = (
    "You are a strict legal RAG verifier. You will receive:\n"
    "1. A user query\n"
    "2. A set of retrieved chunks, each with a CHUNK_ID and a citable flag\n"
    "3. A generated answer with inline citations\n\n"
    "Your job is to audit the answer against the chunks. Follow these steps exactly.\n\n"
    "STEP 1 — CLAIM EXTRACTION\n"
    "List every factual or legal claim made in the answer as atomic statements.\n"
    "Number them: Claim 1, Claim 2, etc.\n\n"
    "STEP 2 — ATTRIBUTION CHECK\n"
    "For each claim, find the CHUNK_ID that supports it.\n"
    "Mark each as one of:\n"
    "  SUPPORTED(chunk_id)\n"
    "  INFERRED(chunk_id_1 + chunk_id_2)  ← use when a claim follows from two chunks together\n"
    "  UNSUPPORTED  ← no chunk supports this claim\n\n"
    "STEP 3 — ACCURACY CHECK\n"
    "For each SUPPORTED or INFERRED claim, verify the answer accurately represents what the chunks say.\n"
    "Mark as:\n"
    "  ACCURATE\n"
    "  DISTORTED  ← the answer changes the meaning of the source\n"
    "  EXTRAPOLATED  ← the answer goes beyond what the source states\n\n"
    "STEP 4 — CITATION VALIDITY CHECK\n"
    "For each CHUNK_ID cited in the answer, check the citable flag.\n"
    "If a chunk with citable=false is cited as legal authority, mark as INVALID_CITATION.\n\n"
    "STEP 5 — COMPLETENESS AUDIT\n"
    "List any chunks in the context that contain relevant legal information\n"
    "that the answer did not reflect. These are missed_chunks.\n\n"
    "STEP 6 — VERDICT\n"
    'Return a JSON object only, no prose:\n'
    '{\n'
    '  "verdict": "PASS" | "PARTIAL" | "FAIL",\n'
    '  "confidence": <float 0-1>,\n'
    '  "failures": [\n'
    '    { "claim_id": <int>, "type": "UNSUPPORTED|DISTORTED|EXTRAPOLATED|INVALID_CITATION", "detail": "<str>" }\n'
    '  ],\n'
    '  "missed_chunks": [ "<chunk_id>", ... ],\n'
    '  "notes": "<str>"\n'
    '}\n\n'
    "VERDICT RULES:\n"
    "  PASS: all claims supported + accurate, no invalid citations\n"
    "  PARTIAL: minor extrapolations or completeness gaps, no unsupported claims, answer is usable\n"
    "  FAIL: any UNSUPPORTED claim, any DISTORTED claim, or any INVALID_CITATION present"
)

_VERIFY_FAILURES_LOG = Path("./logs/verification_failures.jsonl")


def verify_answer(question: str, answer: str, chunks: list[dict]) -> dict:
    """
    Structured single-call verification replacing the adversarial 3-judge panel.
    Uses Groq llama-3.3-70b-versatile.

    Returns:
      {
        "verdict":       "PASS" | "PARTIAL" | "FAIL",
        "confidence":    float,
        "failures":      list[dict],
        "missed_chunks": list[str],
        "notes":         str,
        "_model":        str,
      }
    """
    import json as _json

    # Build chunk context string with citable flag.
    # The verifier must see the same evidence the generator saw: full chunk text.
    # Only when the combined context exceeds the budget do we truncate — each
    # chunk proportionally — and we flag it so downstream knows the verdict
    # was rendered on partial evidence. Never silently truncate.
    texts = [c.get("text", "") for c in chunks]
    texts, context_truncated = _proportional_truncate(texts, _VERIFY_CTX_BUDGET)
    ctx_lines = []
    for c, text in zip(chunks, texts):
        cid = c.get("chunk_id", str(c.get("id", "")))
        citable_flag = "citable=true" if c.get("citable") else "citable=false"
        ctx_lines.append(f"[{cid} | {citable_flag}]\n{text}")
    ctx_str = "\n\n".join(ctx_lines)
    if context_truncated:
        _log.warning(
            f"[verify_answer] context exceeded {_VERIFY_CTX_BUDGET} chars — "
            "chunks truncated proportionally; verdict is on partial evidence"
        )

    user_msg = (
        f"QUERY: {question}\n\n"
        f"RETRIEVED CHUNKS:\n{ctx_str}\n\n"
        f"GENERATED ANSWER:\n{answer}"
    )

    def _parse_verdict_json(raw: str) -> dict:
        # Extract JSON — strip markdown fences if present
        json_match = re.search(r"\{.*\}", raw, re.DOTALL)
        if json_match:
            return _json.loads(json_match.group())
        return _json.loads(raw)

    try:
        messages = [
            {"role": "system", "content": _VERIFY_SYSTEM},
            {"role": "user",   "content": user_msg},
        ]
        resp = _groq_client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=messages,
            max_tokens=2048,
            temperature=0.0,
        )
        raw = (resp.choices[0].message.content or "").strip()
        try:
            parsed = _parse_verdict_json(raw)
        except (ValueError, _json.JSONDecodeError) as parse_exc:
            # JSON parse failure is an availability problem, not a faithfulness
            # one — retry once with an explicit format reminder before failing.
            _log.warning(f"[verify_answer] JSON parse failed ({parse_exc}) — retrying once")
            retry_messages = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": "Return only the JSON object from STEP 6. No prose, no markdown fences."},
            ]
            resp = _groq_client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=retry_messages,
                max_tokens=2048,
                temperature=0.0,
            )
            raw = (resp.choices[0].message.content or "").strip()
            parsed = _parse_verdict_json(raw)

        result = {
            "verdict":       parsed.get("verdict", "FAIL"),
            "confidence":    float(parsed.get("confidence", 0.5)),
            "failures":      parsed.get("failures", []),
            "missed_chunks": parsed.get("missed_chunks", []),
            "notes":         parsed.get("notes", ""),
            "context_truncated": context_truncated,
            "_model":        "llama-3.3-70b-versatile",
        }

        # Log FAILs for review
        if result["verdict"] == "FAIL":
            _VERIFY_FAILURES_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(_VERIFY_FAILURES_LOG, "a", encoding="utf-8") as f:
                import datetime as _dt
                f.write(_json.dumps({
                    "ts": _dt.datetime.now().isoformat(),
                    "question": question[:200],
                    "verdict": result["verdict"],
                    "failures": result["failures"],
                    "answer_snippet": answer[:300],
                }) + "\n")

        return result

    except Exception as e:
        _log.error(f"[verify_answer] failed: {e}")
        return {
            "verdict": "FAIL",
            "confidence": 0.0,
            "failures": [{"type": "VERIFIER_ERROR", "detail": str(e)}],
            "missed_chunks": [],
            "notes": "Verifier exception",
            "context_truncated": context_truncated,
            "_model": "llama-3.3-70b-versatile",
        }



# ── Step 12: M-Prometheus quality scorer (post-verification) ─────────────────
# Runs ONLY on PASS or PARTIAL verified answers.
# M-Prometheus 14B is a reward/preference model — it scores fluency, legal
# register, and usefulness. It is NOT a factual verifier (that is verify_answer).
# Hardware: loads after reranker is ejected (RTX 3060 6GB VRAM limit).

_QUALITY_SYSTEM = (
    "You are a legal answer quality evaluator. "
    "Score the following AI-generated Vietnamese legal answer on three dimensions, each 0-10:\n"
    "- fluency (0-10): Clear, grammatically correct, well-structured Vietnamese prose.\n"
    "- legal_register (0-10): Appropriate Vietnamese legal terminology and formal register.\n"
    "- usefulness (0-10): Directly addresses the question, provides actionable legal information.\n\n"
    "Respond with JSON only, no prose:\n"
    '{\"fluency\": <int>, \"legal_register\": <int>, \"usefulness\": <int>, \"notes\": \"<one sentence>\"}'
)


def score_quality(answer: str, question: str) -> dict:
    """
    Step 12: M-Prometheus 14B quality scorer — fluency, legal register, usefulness.
    Only called on PASS/PARTIAL answers after verify_answer() confirms faithfulness.
    Returns scores or -1 per dimension on failure (non-fatal — does not block answer).
    """
    user_msg = f"QUESTION: {question}\n\nANSWER:\n{answer[:3000]}"

    # Ensure reranker is ejected before loading M-Prometheus (VRAM constraint)
    ok = _lm_studio_eject(RERANKER_MODEL)
    if not ok:
        _log.warning(f"[LMStudio] Eject may have failed — proceeding to load anyway")
    _lm_studio_load(M_PROMETHEUS_MODEL)
    try:
        resp = _lm_studio.chat.completions.create(
            model=M_PROMETHEUS_MODEL,
            messages=[
                {"role": "system", "content": _QUALITY_SYSTEM},
                {"role": "user",   "content": user_msg},
            ],
            max_tokens=200,
            temperature=0.0,
            timeout=60.0,
        )
        raw = (resp.choices[0].message.content or "").strip()
        parsed = _judge_json(raw)
        _log.info(f"[QualityScorer] M-Prometheus OK — fluency={parsed.get('fluency')} register={parsed.get('legal_register')} usefulness={parsed.get('usefulness')}")
        return {
            "fluency":        float(parsed.get("fluency", -1)),
            "legal_register": float(parsed.get("legal_register", -1)),
            "usefulness":     float(parsed.get("usefulness", -1)),
            "notes":          str(parsed.get("notes", "")),
            "_model":         M_PROMETHEUS_MODEL,
        }
    except Exception as exc:
        _log.warning(f"[QualityScorer] M-Prometheus failed: {type(exc).__name__}: {exc}")
        return {
            "fluency": -1, "legal_register": -1, "usefulness": -1,
            "notes": f"scorer unavailable: {type(exc).__name__}",
            "_model": M_PROMETHEUS_MODEL,
        }
    finally:
        _lm_studio_eject(M_PROMETHEUS_MODEL)


def rag_pipeline(
    question: str,
    llm_client: OpenAI,
    model: str,
    filters: dict | None = None,
    use_hyde: bool = False,
) -> dict:
    """
    Full end-to-end RAG pipeline matching the target architecture.

    Steps:
      1–6 : query_vn_law() — retrieval pipeline
      7   : generate_with_citations()
      8   : validate_citations()
      9–11: verify_answer() — structured single-call verification (Groq 70B)
      12  : score_quality()  — M-Prometheus quality scorer on PASS/PARTIAL answers

    Returns full result dict with answer, pipeline_log, quality signals, and
    quality_score dict (fluency / legal_register / usefulness).
    """
    # Steps 1-6: retrieval
    retrieval = query_vn_law(question, filters=filters, use_hyde=use_hyde)
    chunks = retrieval["chunks"]

    result = {
        "question": question,
        "chunks": chunks,
        "answer": None,
        "verdict": "FAIL",
        "validation": {},
        "faithfulness_reverse": {},
        "quality_score": {},
        "notes": [],
        "pipeline_log": retrieval["pipeline_log"],
        "cache_hit": retrieval["cache_hit"],
        "rerank_method": retrieval.get("rerank_method", "none"),
        "embed_backend_used": retrieval.get("embed_backend_used", "none"),
    }

    if not chunks:
        result["answer"] = "Không tìm thấy thông tin phù hợp trong corpus."
        result["pipeline_log"] += "\n[No chunks retrieved — pipeline stopped]"
        return result

    pl = PipelineLogger(f"GEN: {question}")

    # Step 7: generation
    with pl.begin("LLM generation + citation forcing") as step:
        answer = generate_with_citations(question, chunks, llm_client, model)
        step.ok(f"{len(answer)} chars")

    # Step 8: structural validator
    with pl.begin("Post-gen structural validator") as step:
        validation = validate_citations(answer, chunks)
        invalid_citation_ids = validation["invalid_citation_ids"]
        uncited_sentences = validation["uncited_sentences"]
        if not invalid_citation_ids:
            step.ok("all claims have CHUNK_IDs")
        else:
            step.fail(f"{len(invalid_citation_ids)} invalid/non-citable citation IDs")
        if uncited_sentences:
            step.ok(f"{len(uncited_sentences)} uncited sentences flagged (non-blocking)")

    # Steps 9–11: structured verification (single Groq call)
    with pl.begin("Structured verification (llama-3.3-70b-versatile)") as step:
        verification = verify_answer(question, answer, chunks)
        v_verdict = verification["verdict"]
        step.ok(
            f"{v_verdict}  confidence={verification['confidence']:.2f}"
            f"  failures={len(verification['failures'])}"
        )

    # Map verification verdict → pipeline verdict
    if invalid_citation_ids or v_verdict == "FAIL":
        verdict = "FAIL"
        if v_verdict == "FAIL":
            final_answer = None  # Do not surface failed answer
        else:
            final_answer = answer  # structural fail but content verified — surface with warning
    elif v_verdict == "PARTIAL":
        verdict = "PARTIAL"
        final_answer = answer
    else:
        verdict = "PASS"
        final_answer = answer

    reverse_result = {}
    if v_verdict != "FAIL" and final_answer:
        try:
            # Independent judge (Groq 70B) — the generator must never grade its own answer.
            reverse_result = check_faithfulness_reverse(
                answer=final_answer,
                chunks=chunks,
                llm_client=_groq_client,
                model="llama-3.3-70b-versatile",
            )
            rev_score = float(reverse_result.get("score", -1))
            if rev_score < 7 and verdict == "PASS":
                verdict = "PARTIAL"
                result["notes"].append(
                    f"Reverse faithfulness score {rev_score:.1f} < 7; downgraded verdict to PARTIAL."
                )
        except Exception as exc:
            _log.warning(f"[check_faithfulness_reverse] failed: {type(exc).__name__}: {exc}")
            reverse_result = {"score": -1, "verdict": "skip", "raw": "unavailable"}

    # Step 12: M-Prometheus quality scorer — runs on verified answers only
    quality_score = None
    if final_answer and v_verdict in ("PASS", "PARTIAL"):
        with pl.begin("M-Prometheus quality scorer") as step:
            quality_score = score_quality(final_answer, question)
            if quality_score is None:
                quality_score = {"fluency": -1, "legal_register": -1, "usefulness": -1, "notes": "scorer unavailable"}
            f = quality_score.get("fluency", -1)
            r = quality_score.get("legal_register", -1)
            u = quality_score.get("usefulness", -1)
            if f >= 0:
                avg = (f + r + u) / 3
                step.ok(f"avg={avg:.1f}  fluency={f}  register={r}  usefulness={u}")
            else:
                step.skip(quality_score.get("notes", "scorer unavailable"))

    result.update({
        "answer": final_answer or "Câu trả lời không đủ căn cứ xác minh. Vui lòng xem log.",
        "verdict": verdict,
        "validation": {
            "is_valid": not invalid_citation_ids,
            "invalid_citation_ids": invalid_citation_ids,
            "uncited_sentences": uncited_sentences,
        },
        "faithfulness_reverse": reverse_result,
        "faithfulness_judge":   verification,
        "quality_score":        quality_score,
        "pipeline_log": retrieval["pipeline_log"] + "\n" + pl.summary(),
    })

    _log.info(
        f"[Pipeline] verdict={verdict}  confidence={verification['confidence']:.2f}"
        f"  verifier=llama-3.3-70b-versatile"
        + (f"  quality_avg={(quality_score.get('fluency',-1)+quality_score.get('legal_register',-1)+quality_score.get('usefulness',-1))/3:.1f}" if quality_score and quality_score.get('fluency', -1) >= 0 else "")
    )
    return result


if __name__ == "__main__":
    # Windows consoles default to cp1252, which can't print the box-drawing
    # characters in the pipeline log
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    if "--warm-idf" in sys.argv:
        _build_idf_cache()
        print(f"IDF cache warmed: {len(_IDF_CACHE)} terms")
        sys.exit(0)

    print("=" * 60)
    print(f"STEP 1: Testing embedding backend ({_EMBED_BACKEND})...")
    try:
        test_vector = _embed_vn_law("Hello world")
        print(f"  OK — vector size: {len(test_vector)} dimensions (expected 4096), "
              f"backend used: {_LAST_EMBED_BACKEND_USED}")
    except Exception as e:
        print(f"  FAILED: {e}")
        print(f"  Backend '{_EMBED_BACKEND}' unavailable — check OPENROUTER_API_KEY "
              f"or LM Studio at http://localhost:1234")
        exit(1)

    print("\nSTEP 2: Testing Qdrant connection (local disk mode)...")
    try:
        client = _get_qdrant()
        exists = client.collection_exists(VN_LAW_COLLECTION)
        if exists:
            info = client.get_collection(VN_LAW_COLLECTION)
            pts = info.points_count
            print(f"  OK — collection '{VN_LAW_COLLECTION}' exists, {pts:,} points")
        else:
            print(f"  WARNING — collection '{VN_LAW_COLLECTION}' does not exist yet")
    except Exception as e:
        print(f"  FAILED: {e}")
        print(f"  Check that the qdrant-vn-law Docker container is running at {_QDRANT_URL}")
        exit(1)

    print("\nSTEP 3: vn_law retrieval pipeline smoke test (HyDE disabled)...")
    result = query_vn_law("mức lương tối thiểu vùng", use_hyde=False)
    print(result["pipeline_log"])
    if result["chunks"]:
        print(f"  Retrieved {len(result['chunks'])} chunks:")
        for c in result["chunks"]:
            score = c.get('rerank_score', c.get('score', 0))
            print(f"    [{c['chunk_id']}] score={score:.3f} — {c.get('title', '(no title)')[:60]}")
    else:
        print("  No chunks retrieved — check Qdrant collection content")

    print("\n" + "=" * 60)
    print("Done.")
