"""
Shared citation ID membership — live blocking gate survivor (Queue AV).

Live contract (pipeline.validate_citations_mechanical behaviour):
  every emitted CHUNK_* token must resolve to a retrieved chunk id
  (exact match or prefix: CHUNK_1 → CHUNK_1_abc).

Does NOT require every claim sentence to carry a citation.
Does NOT reject cites of citable=false chunks (observe via
find_cited_non_citable / run_log flag — non-blocking).

rag_billboard.validate_citations is historical and must stay untouched.
"""
from __future__ import annotations

import re
from typing import Any

_CHUNK_TOKEN_RE = re.compile(r"\bCHUNK_[A-Za-z0-9_]+\b")


def extract_chunk_tokens(answer: str) -> list[str]:
    """All CHUNK_* tokens in answer order (may include duplicates)."""
    return _CHUNK_TOKEN_RE.findall(answer or "")


def token_resolves(token: str, valid_chunk_ids: set[str]) -> bool:
    if token in valid_chunk_ids:
        return True
    for valid_id in valid_chunk_ids:
        if valid_id.startswith(token + "_") or valid_id == token:
            return True
    return False


def resolve_chunk_tokens(
    answer: str, valid_chunk_ids: set[str]
) -> tuple[bool, list[str]]:
    """
    Mechanical ID-membership check (authoritative live gate).

    Returns (is_valid, invalid_tokens). Prefix match allowed.
    """
    invalid: list[str] = []
    for citation in extract_chunk_tokens(answer):
        if not token_resolves(citation, valid_chunk_ids):
            invalid.append(citation)
    return len(invalid) == 0, invalid


def validate_citations_mechanical(
    answer: str, valid_chunk_ids: set[str]
) -> tuple[bool, list[str]]:
    """Alias kept for call-site compatibility."""
    return resolve_chunk_tokens(answer, valid_chunk_ids)


def resolve_token_to_chunk(
    token: str, chunks: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """Map a CHUNK_* token to the first matching retrieved chunk (exact or prefix)."""
    for chunk in chunks:
        cid = str(chunk.get("chunk_id") or "")
        if not cid:
            continue
        if cid == token or cid.startswith(token + "_"):
            return chunk
    return None


def find_cited_non_citable(
    answer: str, chunks: list[dict[str, Any]]
) -> list[str]:
    """
    Non-blocking observe: chunk_ids that appear in the answer and have
    citable=False. Deduped, stable order (first citation occurrence).
    """
    seen: set[str] = set()
    ordered: list[str] = []
    for token in extract_chunk_tokens(answer):
        chunk = resolve_token_to_chunk(token, chunks)
        if chunk is None:
            continue
        if chunk.get("citable") is False:
            cid = str(chunk.get("chunk_id") or "")
            if cid and cid not in seen:
                seen.add(cid)
                ordered.append(cid)
    return ordered
