"""BG3 — mechanical failure classifier and ChatResponse.reason builder.

No LLM. No verifier-prompt changes. Messages come from GPT templates
keyed by `code`; a code with no matching template stays empty.
"""
from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer

VerifierCode = Literal[
    "verifier.expired_citation",
    "verifier.unsupported_claim",
    "verifier.distortion",
    "verifier.overstatement",
    "verifier.incomplete_answer",
    "verifier.generic",
]

VERIFIER_CODES: tuple[str, ...] = (
    "verifier.expired_citation",
    "verifier.unsupported_claim",
    "verifier.distortion",
    "verifier.overstatement",
    "verifier.incomplete_answer",
    "verifier.generic",
)

# GPT templates. First matching variant whose placeholders are all filled wins.
# A code with no matching variant (or no template) keeps message empty.
_REASON_TEMPLATES: dict[str, tuple[tuple[tuple[str, ...], str], ...]] = {
    "verifier.incomplete_answer": (
        (("claim",), "Câu trả lời chưa xử lý nội dung cần thiết sau: {claim}."),
    ),
    "verifier.generic": (
        (("claim",), 'Bộ kiểm tra ghi nhận vấn đề tại nội dung "{claim}".'),
        ((), "Bộ kiểm tra không cung cấp được lý do cụ thể; cờ này không đủ để kết luận câu trả lời đúng hay sai."),
    ),
    "verifier.expired_citation": (
        (
            ("instrument", "document_year", "status"),
            'Câu trả lời dựa trên {instrument}, ban hành năm {document_year}; dữ liệu nguồn ghi trạng thái "{status}".',
        ),
        (
            ("document_year",),
            "Câu trả lời dựa trên văn bản ban hành năm {document_year}, nhưng các văn bản này đã hết hiệu lực.",
        ),
    ),
    "verifier.unsupported_claim": (
        (
            ("claim",),
            'Câu trả lời nêu "{claim}", nhưng các nguồn được dùng để kiểm tra không có nội dung chứng minh nhận định này.',
        ),
    ),
    "verifier.distortion": (
        (
            ("claim", "article", "instrument"),
            'Câu "{claim}" không phản ánh đúng nội dung tại {article} của {instrument}.',
        ),
    ),
    "verifier.overstatement": (
        (
            ("claim", "article", "instrument"),
            'Câu "{claim}" được trình bày như kết luận chắc chắn, trong khi {article} của {instrument} chỉ hỗ trợ kết luận có điều kiện.',
        ),
    ),
    "lookup.article_not_in_document": (
        (
            ("article", "instrument"),
            "Câu trả lời viện dẫn {article}, nhưng điều này không có trong {instrument}.",
        ),
    ),
    "infra.verifier_down": (
        (
            ("status",),
            "Bộ kiểm tra không hoạt động ({status}), nên hệ thống chưa thể kiểm tra câu trả lời; đây không phải kết luận rằng câu trả lời đúng hay sai.",
        ),
        (
            (),
            "Bộ kiểm tra không hoạt động, nên hệ thống chưa thể kiểm tra câu trả lời; đây không phải kết luận rằng câu trả lời đúng hay sai.",
        ),
    ),
    "infra.pipeline_error": (
        (
            ("status",),
            'Quá trình kiểm tra bị lỗi tại bước "{status}", nên câu trả lời chưa được kiểm tra; lỗi này không cho biết câu trả lời đúng hay sai.',
        ),
        (
            (),
            "Quá trình kiểm tra gặp lỗi kỹ thuật, nên câu trả lời chưa được kiểm tra; lỗi này không cho biết câu trả lời đúng hay sai.",
        ),
    ),
    "routing.noise": (
        (
            ("claim",),
            'Nội dung "{claim}" không phải câu hỏi có thể đối chiếu với nguồn pháp luật, nên hệ thống không dùng kho luật để trả lời phần này.',
        ),
    ),
    "grounding.ungrounded_identifier": (
        (
            ("identifier",),
            "Câu trả lời nêu số hiệu {identifier}, nhưng số hiệu này không xuất hiện trong các nguồn được dùng cho câu trả lời.",
        ),
    ),
    "grounding.ungrounded_article": (
        (
            ("article", "instrument"),
            "Câu trả lời viện dẫn {article} của {instrument}, nhưng các nguồn đã tra cứu không chứa điều này thuộc văn bản đó.",
        ),
    ),
    "grounding.ungrounded_entity_reference": (
        (
            ("claim",),
            'Câu trả lời nêu "{claim}", nhưng tên cơ quan, địa chỉ, biểu mẫu hoặc điểm liên hệ này không xuất hiện trong các nguồn được dùng cho câu trả lời.',
        ),
    ),
    "grounding.non_citable_source": (
        (
            ("instrument", "status", "claim", "non_citable_reason"),
            'Câu trả lời dùng {instrument} (loại hoặc trạng thái: "{status}") để chứng minh "{claim}", nhưng nguồn này được đánh dấu {non_citable_reason}; vì vậy không thể dùng làm căn cứ pháp lý, tức nguồn trực tiếp chứng minh kết luận về pháp luật.',
        ),
        # Status-less variant (GPT): unmapped / empty status suppresses the status clause.
        (
            ("source_label", "claim"),
            'Câu trả lời dùng {source_label} để chứng minh "{claim}", nhưng nguồn này không được dùng làm căn cứ pháp lý, tức nguồn trực tiếp chứng minh kết luận về pháp luật.',
        ),
    ),
    # CEW3: GPT owns the Vietnamese; placeholder until his text lands.
    "routing.weak_retrieval": (
        ((), "[[GPT_PLACEHOLDER: routing.weak_retrieval]]"),
    ),
    # CEW4: trigger approved; Vietnamese named/generic lines still GPT-owned.
    "routing.provincial_context_only": (
        (
            ("instrument", "validity_status", "national_basis"),
            "[[GPT_PLACEHOLDER: routing.provincial_context_only named]]",
        ),
        (
            ("national_basis",),
            "[[GPT_PLACEHOLDER: routing.provincial_context_only generic]]",
        ),
    ),
}

_CHUNK_ID_RE = re.compile(r"\bCHUNK_[A-Za-z0-9_]+\b")
_YEAR_RE = re.compile(r"\b(?:19|20)\d{2}\b")
_ARTICLE_RE = re.compile(
    r"(?i)(?:điều|dieu|article)\s+(\d+[a-zA-ZđĐ]?)",
)
_SO_HIEU_RE = re.compile(
    r"(?<![0-9A-Za-zĐđƯưÐð])"
    r"(\d+/(?:\d{2,4}/)?[A-ZĐƯÐ][A-ZĐƯÐ0-9]*(?:-[A-ZĐƯÐ0-9]+)*)"
    r"(?![0-9A-Za-zĐđƯưÐð])"
)

# First match wins. Expired before distortion: the 1999/1971 catch is both.
_EXPIRED_RE = re.compile(
    r"(?i)"
    r"expired|superseded|outdated|obsolete|repealed|"
    r"expired_full|h[eế]t\s+hi[eệ]u\s+l[uự]c|"
    r"no longer (?:current|in force|valid)|legally obsolete"
)
_OVERSTATEMENT_RE = re.compile(
    r"(?i)overstat(?:e|ed|es|ement)|overstated|over-?stated"
)
_UNSUPPORTED_RE = re.compile(
    r"(?i)"
    r"\bunsupported\b|hallucinat|"
    r"kh[oô]ng\s+c[oó]\s+c[aă]n\s+c[uứ]|"
    r"kh[oô]ng\s+c[oó]\s+c[aă]n\s+c[uứ]\s+t[uừ]"
)
_DISTORTION_RE = re.compile(
    r"(?i)"
    r"distort|misinterpret|incorrectly|conflate|flawed|"
    r"m[aâ]u\s+thu[aẫ]n|sai\s+l[eệ]ch|"
    r"critical distortion"
)
_INCOMPLETE_RE = re.compile(
    r"(?i)"
    r"incomplete|lack of information|does not contain|"
    r"fails to (?:acknowledge|address|identify|mention)|"
    r"missing (?:from|in)|not (?:in|present in) the (?:provided|retrieved)|"
    r"kh[oô]ng\s+t[iì]m\s+th[aấ]y|"
    r"kh[oô]ng\s+c[oó]\s+th[oô]ng\s+tin|"
    r"kh[oô]ng\s+ch[uứ]a|"
    r"kh[oô]ng\s+cung\s+c[aấ]p|"
    r"kh[oô]ng\s+[dđ][eề]\s+c[aậ]p|"
    r"kh[oô]ng\s+c[oó]\s+n[oộ]i\s+dung|"
    r"kh[oô]ng\s+li[eê]n\s+quan\s+[dđ][eế]n\s+[dđ]i[eề]u|"
    r"kh[oô]ng\s+c[oó]\s+[dđ][uủ]\s+c[oơ]\s+s[oở]|"
    r"d[uữ]\s+li[eệ]u\s+kh[oô]ng\s+ch[uứ]a|"
    r"ngu[oồ]n\s+cung\s+c[aấ]p\s+kh[oô]ng\s+ch[uứ]a|"
    r"c[aá]c\s+chunk\s+cung\s+c[aấ]p\s+kh[oô]ng\s+ch[uứ]a|"
    r"b[oỏ]\s+qua|"
    r"c[aầ]n\s+th[eê]m\s+th[oô]ng\s+tin|"
    r"kh[oô]ng\s+r[oõ]"
)


def classify_verifier_failure(text: str) -> str:
    """Map one failures[] string to a stable verifier.* code. Regex only."""
    raw = (text or "").strip()
    if not raw:
        return "verifier.generic"
    if _EXPIRED_RE.search(raw):
        return "verifier.expired_citation"
    if _OVERSTATEMENT_RE.search(raw):
        return "verifier.overstatement"
    if _UNSUPPORTED_RE.search(raw):
        return "verifier.unsupported_claim"
    if _DISTORTION_RE.search(raw):
        return "verifier.distortion"
    if _INCOMPLETE_RE.search(raw):
        return "verifier.incomplete_answer"
    return "verifier.generic"


class ReasonEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal[
        "claim",
        "identifier",
        "article",
        "instrument",
        "document_year",
        "status",
        "non_citable_reason",
    ]
    label: str
    value: str | None = None


class ReasonDebug(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_ids: list[str] = Field(default_factory=list)
    missed_chunks: list[str] = Field(default_factory=list)
    point_ids: list[str] = Field(default_factory=list)
    source_path: str
    raw: str | None = None


class ReasonItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    trigger: str
    message: str = ""
    evidence: list[ReasonEvidence] = Field(default_factory=list)
    severity: Literal["info", "warning", "error"] = "warning"
    debug: ReasonDebug | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_debug(self, handler):
        data = handler(self)
        if isinstance(data, dict) and data.get("debug") is None:
            data.pop("debug", None)
        return data


class ChatReason(BaseModel):
    model_config = ConfigDict(extra="forbid")

    primary: ReasonItem | None = None
    items: list[ReasonItem] = Field(default_factory=list)


def _strip_chunk_ids(text: str) -> str:
    return _CHUNK_ID_RE.sub("", text or "").strip()


def _unique_keep_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = value.strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def extract_failure_evidence(text: str) -> tuple[list[ReasonEvidence], list[str]]:
    """User-safe evidence + chunk ids (debug only) from a failures[] string."""
    raw = text or ""
    chunk_ids = _unique_keep_order(_CHUNK_ID_RE.findall(raw))
    evidence: list[ReasonEvidence] = []

    for year in _unique_keep_order(_YEAR_RE.findall(raw)):
        evidence.append(ReasonEvidence(kind="document_year", label=year, value=year))

    for ident in _unique_keep_order(_SO_HIEU_RE.findall(raw)):
        evidence.append(ReasonEvidence(kind="identifier", label=ident, value=ident))

    for match in _ARTICLE_RE.finditer(raw):
        num = match.group(1)
        label = f"Điều {num}"
        if any(e.kind == "article" and e.value == num for e in evidence):
            continue
        evidence.append(ReasonEvidence(kind="article", label=label, value=num))

    return evidence, chunk_ids


def _join_evidence_values(values: list[str]) -> str:
    cleaned = [v.strip() for v in values if v and v.strip()]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]
    if len(cleaned) == 2:
        return f"{cleaned[0]} và {cleaned[1]}"
    return ", ".join(cleaned[:-1]) + " và " + cleaned[-1]


def _evidence_map(evidence: list[ReasonEvidence]) -> dict[str, str]:
    buckets: dict[str, list[str]] = {}
    for ev in evidence:
        token = (ev.label or ev.value or "").strip()
        if not token:
            continue
        buckets.setdefault(ev.kind, []).append(token)
    return {kind: _join_evidence_values(vals) for kind, vals in buckets.items()}


def render_reason_message(code: str, evidence: list[ReasonEvidence]) -> str:
    """Fill GPT's template for `code`. Missing placeholders → empty string."""
    variants = _REASON_TEMPLATES.get(code)
    if not variants:
        return ""
    filled = _evidence_map(evidence)
    for needed, template in variants:
        if any(not filled.get(key) for key in needed):
            continue
        try:
            return template.format(**{key: filled[key] for key in needed})
        except (KeyError, ValueError):
            continue
    return ""


def _claim_evidence(text: str) -> ReasonEvidence | None:
    claim = _strip_chunk_ids(text or "").strip()
    claim = re.sub(r"\[\s*\]", "", claim)
    claim = re.sub(r"\s{2,}", " ", claim).strip(" ,;.")
    if not claim:
        return None
    if len(claim) > 300:
        claim = claim[:300]
    return ReasonEvidence(kind="claim", label=claim, value=claim)


def _article_evidence(art: str) -> ReasonEvidence:
    token = str(art).strip()
    number = re.sub(r"(?i)^điều\s+", "", token).strip() or token
    label = token if re.match(r"(?i)^điều\s+", token) else f"Điều {number}"
    return ReasonEvidence(kind="article", label=label, value=number)


def _item(
    *,
    code: str,
    trigger: str,
    evidence: list[ReasonEvidence],
    severity: Literal["info", "warning", "error"],
    debug: ReasonDebug | None,
    include_debug: bool,
) -> ReasonItem:
    safe_evidence: list[ReasonEvidence] = []
    for ev in evidence:
        label = _strip_chunk_ids(ev.label)
        value = _strip_chunk_ids(ev.value) if ev.value else ev.value
        if _CHUNK_ID_RE.search(label) or (value and _CHUNK_ID_RE.search(value)):
            continue
        if not label:
            continue
        safe_evidence.append(ReasonEvidence(kind=ev.kind, label=label, value=value or None))
    return ReasonItem(
        code=code,
        trigger=trigger,
        message=render_reason_message(code, safe_evidence),
        evidence=safe_evidence,
        severity=severity,
        debug=debug if include_debug else None,
    )


def _faith_dict(run_log: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    if not isinstance(run_log, dict):
        return {}, ""
    retry = run_log.get("faithfulness_retry")
    if isinstance(retry, dict) and retry:
        return retry, "faithfulness_retry"
    faith = run_log.get("faithfulness")
    if isinstance(faith, dict):
        return faith, "faithfulness"
    return {}, ""


def _chunk_lookup(run_log: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(run_log, dict):
        return out
    for chunk in run_log.get("retrieved_chunks") or []:
        if not isinstance(chunk, dict):
            continue
        cid = str(chunk.get("chunk_id") or "").strip()
        if cid:
            out[cid] = chunk
    return out


_CODIFICATION_PIPELINE = "codification-chunks"


def _instrument_type_from_chunks(chunks: list[dict[str, Any]]) -> str:
    """Type prefix for NOT_FOUND. Never take loai_van_ban from a pháp điển chunk."""
    for chunk in chunks:
        if str(chunk.get("pipeline") or "").strip() == _CODIFICATION_PIPELINE:
            continue
        doc_type = str(chunk.get("type") or "").strip()
        if doc_type:
            return doc_type
    return ""


def _user_label_for_chunk(chunk: dict[str, Any]) -> ReasonEvidence | None:
    so_hieu = str(chunk.get("so_hieu") or "").strip()
    doc_type = str(chunk.get("type") or "").strip()
    if so_hieu and doc_type:
        return ReasonEvidence(
            kind="instrument",
            label=f"{doc_type} số {so_hieu}",
            value=so_hieu,
        )
    if so_hieu:
        return ReasonEvidence(kind="identifier", label=so_hieu, value=so_hieu)
    return None


def _instrument_evidence(run_log: dict[str, Any]) -> list[ReasonEvidence]:
    evidence: list[ReasonEvidence] = []
    instrument = str(run_log.get("article_lookup_instrument") or "").strip()
    article = str(run_log.get("article_lookup_article") or "").strip()
    chunks = [c for c in (run_log.get("retrieved_chunks") or []) if isinstance(c, dict)]
    doc_type = _instrument_type_from_chunks(chunks)
    if article:
        evidence.append(ReasonEvidence(kind="article", label=f"Điều {article}", value=article))
    if instrument:
        label = f"{doc_type} số {instrument}" if doc_type else instrument
        evidence.append(ReasonEvidence(kind="instrument", label=label, value=instrument))
    return evidence


def _instrument_only_evidence(run_log: dict[str, Any]) -> list[ReasonEvidence]:
    """Instrument label for grounding.* templates — never adds article evidence."""
    instrument = str(run_log.get("article_lookup_instrument") or "").strip()
    chunks = [c for c in (run_log.get("retrieved_chunks") or []) if isinstance(c, dict)]
    doc_type = _instrument_type_from_chunks(chunks)
    if not instrument:
        post02 = run_log.get("post02_so_hieu") if isinstance(run_log.get("post02_so_hieu"), dict) else {}
        for key in ("identifiers_grounded", "identifiers_found"):
            for raw in post02.get(key) or []:
                token = str(raw).strip()
                if token:
                    instrument = token
                    break
            if instrument:
                break
    if not instrument:
        for chunk in chunks:
            token = str(chunk.get("so_hieu") or "").strip()
            if not token:
                continue
            instrument = token
            if not doc_type:
                doc_type = str(chunk.get("type") or "").strip()
            break
    if not instrument:
        return []
    label = f"{doc_type} số {instrument}" if doc_type else instrument
    return [ReasonEvidence(kind="instrument", label=label, value=instrument)]


_ANSWER_SLOT_RE = re.compile(
    r"ANSWER:\s*(.*?)(?=\n\n(?:CITATIONS:|CONFIDENCE:|GAPS:|PIPELINE VERDICT:)|\Z)",
    re.DOTALL | re.IGNORECASE,
)


def _answer_slot_text(answer: str) -> str:
    raw = answer or ""
    match = _ANSWER_SLOT_RE.search(raw)
    if match:
        return match.group(1).strip()
    return raw.strip()


def _claim_for_non_citable(run_log: dict[str, Any], chunk_id: str) -> ReasonEvidence | None:
    """User-facing claim the non-citable source was used to support."""
    answer = str(run_log.get("final_answer") or "")
    # Prefer ANSWER slot — that is what the user reads as the assertion.
    slot = _answer_slot_text(answer)
    if slot:
        first = re.split(r"(?<=[.!?…\n])\s+", slot)[0].strip()
        claim = _claim_evidence(first or slot)
        if claim:
            return claim
    # Fall back to the sentence that cites this chunk (CHUNK ids stripped).
    for sentence in re.split(r"(?<=[.!?…\n])\s+", answer):
        if chunk_id in sentence:
            claim = _claim_evidence(sentence)
            if claim:
                return claim
    return None


# CEW2-FIX-1: refusal/denial is not a claim the source was used to "prove".
# FIX A: one detector only — mandatory import from pipeline (no second regex).
from pipeline import _is_article_denial_sentence  # noqa: E402


def _claim_is_refusal_or_denial(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return True
    return bool(_is_article_denial_sentence(raw))


def _non_citable_reason_evidence(chunk: dict[str, Any]) -> ReasonEvidence:
    reasons = chunk.get("citable_exclusion_reasons") or []
    if isinstance(reasons, list) and reasons:
        label = ", ".join(str(r) for r in reasons if str(r).strip())
        if label:
            return ReasonEvidence(kind="non_citable_reason", label=label, value=label)
    role = str(chunk.get("retrieval_role") or "").strip()
    if role:
        return ReasonEvidence(
            kind="non_citable_reason",
            label=role,
            value=role,
        )
    return ReasonEvidence(
        kind="non_citable_reason",
        label="citable=false",
        value="citable=false",
    )


def _status_for_non_citable_chunk(chunk: dict[str, Any]) -> ReasonEvidence:
    # FIX C / CJ7c: do not map enums to Vietnamese; CEW4 still STOPPED.
    # CJ7b: derived empty is authoritative — do not fall back to stored NOT_YET.
    if "hieu_luc_as_of_today" in chunk:
        status = str(chunk.get("hieu_luc_as_of_today") or "").strip()
    else:
        status = str(
            chunk.get("hieu_luc_state") or chunk.get("status") or ""
        ).strip()
    return ReasonEvidence(kind="status", label=status, value=status)


def build_chat_reason(
    run_log: dict[str, Any] | None,
    *,
    internal_verdict: str,
    include_debug: bool = False,
) -> ChatReason | None:
    """Project run_log signals → ChatReason. Messages from GPT templates."""
    items: list[ReasonItem] = []
    if not isinstance(run_log, dict):
        run_log = {}

    verdict = (internal_verdict or "").strip()
    chunks_by_id = _chunk_lookup(run_log)

    if verdict == "error" or run_log.get("error"):
        err_text = str(run_log.get("error") or "").strip()
        err_ev: list[ReasonEvidence] = []
        if err_text:
            err_ev.append(ReasonEvidence(kind="status", label=err_text[:120], value=err_text[:120]))
        items.append(
            _item(
                code="infra.pipeline_error",
                trigger="pipeline_error",
                evidence=err_ev,
                severity="error",
                debug=ReasonDebug(source_path="error", raw=str(run_log.get("error") or "")),
                include_debug=include_debug,
            )
        )

    if verdict == "NOT_FOUND" or run_log.get("article_not_in_document") is True:
        items.append(
            _item(
                code="lookup.article_not_in_document",
                trigger="article_lookup_miss",
                evidence=_instrument_evidence(run_log),
                severity="info",
                debug=ReasonDebug(
                    source_path="article_not_in_document",
                    raw=None,
                ),
                include_debug=include_debug,
            )
        )

    if verdict == "UNVERIFIED":
        faith, path = _faith_dict(run_log)
        status_ev: list[ReasonEvidence] = []
        model_id = str(faith.get("verifier_model") or "").strip()
        if model_id and model_id.lower() != "none":
            status_ev.append(ReasonEvidence(kind="status", label=model_id, value=model_id))
        items.append(
            _item(
                code="infra.verifier_down",
                trigger="verifier_infra",
                evidence=status_ev,
                severity="warning",
                debug=ReasonDebug(
                    source_path=f"{path}.verifier_model" if path else "faithfulness",
                    raw=str(faith.get("verifier_model") or "none"),
                ),
                include_debug=include_debug,
            )
        )

    if verdict == "NOISE_BYPASS":
        pipeline_name = str(run_log.get("pipeline") or "")
        query_type = str(run_log.get("query_type") or "")
        if pipeline_name == "noise-short-circuit" or query_type == "noise":
            code, trigger = "routing.noise", "classifier_noise"
        else:
            code, trigger = "routing.weak_retrieval", "retrieval_is_noise"
        noise_ev: list[ReasonEvidence] = []
        question = str(run_log.get("question") or "").strip()
        if code == "routing.noise" and question:
            noise_ev.append(ReasonEvidence(kind="claim", label=question, value=question))
        items.append(
            _item(
                code=code,
                trigger=trigger,
                evidence=noise_ev,
                severity="info",
                debug=ReasonDebug(
                    source_path="query_type" if trigger == "classifier_noise" else "retrieval_is_noise",
                    raw=query_type or pipeline_name,
                ),
                include_debug=include_debug,
            )
        )

    faith, faith_path = _faith_dict(run_log)
    faith_status = str(faith.get("status") or "").strip()
    if faith_status in {"FLAGGED", "VERIFIED (partial)"} or verdict in {
        "FLAGGED",
        "VERIFIED (partial)",
    }:
        trigger = "verifier_fail" if (verdict == "FLAGGED" or faith_status == "FLAGGED") else "verifier_partial"
        failures = faith.get("failures") or []
        if not isinstance(failures, list):
            failures = [failures]
        missed = [
            str(x).strip()
            for x in (faith.get("missed_chunks") or [])
            if str(x).strip()
        ]
        if not failures:
            items.append(
                _item(
                    code="verifier.generic",
                    trigger=trigger,
                    evidence=[],
                    severity="error" if trigger == "verifier_fail" else "warning",
                    debug=ReasonDebug(
                        missed_chunks=missed,
                        source_path=f"{faith_path}.failures",
                    ),
                    include_debug=include_debug,
                )
            )
        for i, failure in enumerate(failures):
            text = str(failure).strip()
            if not text:
                continue
            if "Structured verifier failed on both" in text:
                continue
            code = classify_verifier_failure(text)
            evidence, chunk_ids = extract_failure_evidence(text)
            claim = _claim_evidence(text)
            if claim:
                evidence.append(claim)
            items.append(
                _item(
                    code=code,
                    trigger=trigger,
                    evidence=evidence,
                    severity="error" if trigger == "verifier_fail" else "warning",
                    debug=ReasonDebug(
                        chunk_ids=chunk_ids,
                        missed_chunks=missed if i == 0 else [],
                        source_path=f"{faith_path}.failures[{i}]",
                        raw=text,
                    ),
                    include_debug=include_debug,
                )
            )

    post02 = run_log.get("post02_so_hieu") if isinstance(run_log.get("post02_so_hieu"), dict) else {}
    ungrounded_ids = [
        str(x).strip()
        for x in (post02.get("identifiers_ungrounded") or [])
        if str(x).strip()
    ]
    if run_log.get("memory_leak_citation") or "memory_leak_citation" in (run_log.get("flags") or []) or ungrounded_ids:
        items.append(
            _item(
                code="grounding.ungrounded_identifier",
                trigger="post02_so_hieu",
                evidence=[
                    ReasonEvidence(kind="identifier", label=ident, value=ident)
                    for ident in ungrounded_ids
                ],
                severity="warning",
                debug=ReasonDebug(
                    source_path="post02_so_hieu.identifiers_ungrounded",
                    raw=", ".join(ungrounded_ids) or None,
                ),
                include_debug=include_debug,
            )
        )

    post02_art = run_log.get("post02_articles") if isinstance(run_log.get("post02_articles"), dict) else {}
    ungrounded_arts = [
        str(x).strip()
        for x in (post02_art.get("articles_ungrounded") or [])
        if str(x).strip()
    ]
    if (
        run_log.get("ungrounded_article_citation")
        or "ungrounded_article_citation" in (run_log.get("flags") or [])
        or ungrounded_arts
    ):
        # CEW1: template needs {article} and {instrument}; article alone rendered empty.
        art_evidence = [_article_evidence(art) for art in ungrounded_arts]
        art_evidence.extend(_instrument_only_evidence(run_log))
        items.append(
            _item(
                code="grounding.ungrounded_article",
                trigger="post02_article",
                evidence=art_evidence,
                severity="warning",
                debug=ReasonDebug(
                    source_path="post02_articles.articles_ungrounded",
                    raw=", ".join(ungrounded_arts) or None,
                ),
                include_debug=include_debug,
            )
        )

    post02_entities = (
        run_log.get("post02_entities")
        if isinstance(run_log.get("post02_entities"), dict)
        else {}
    )
    ungrounded_entities = [
        str(item.get("surface") or "").strip()
        for item in (post02_entities.get("entities_ungrounded") or [])
        if isinstance(item, dict) and str(item.get("surface") or "").strip()
    ]
    if (
        run_log.get("ungrounded_entity_reference")
        or "ungrounded_entity_reference" in (run_log.get("flags") or [])
        or ungrounded_entities
    ):
        items.append(
            _item(
                code="grounding.ungrounded_entity_reference",
                trigger="post02_entity",
                evidence=[
                    ReasonEvidence(kind="claim", label=entity, value=entity)
                    for entity in ungrounded_entities
                ],
                severity="warning",
                debug=ReasonDebug(
                    source_path="post02_entities.entities_ungrounded",
                    raw=", ".join(ungrounded_entities) or None,
                ),
                include_debug=include_debug,
            )
        )

    cited_nc = [
        str(x).strip()
        for x in (run_log.get("cited_non_citable") or [])
        if str(x).strip()
    ]
    if cited_nc or "cited_non_citable" in (run_log.get("flags") or []):
        # CEW2: template needs instrument + status + claim; instrument alone was silent.
        # CEW2-FIX-1: a refusal/denial ANSWER is not a claim — suppress this class.
        evidence: list[ReasonEvidence] = []
        for cid in cited_nc:
            chunk = chunks_by_id.get(cid) or {}
            ev = _user_label_for_chunk(chunk) if chunk else None
            if ev:
                evidence.append(ev)
            elif chunk:
                title = str(chunk.get("title") or chunk.get("type") or "").strip()
                if title and not _CHUNK_ID_RE.search(title):
                    evidence.append(
                        ReasonEvidence(kind="instrument", label=title, value=title)
                    )
            if chunk:
                status_ev = _status_for_non_citable_chunk(chunk)
                if status_ev.label:
                    evidence.append(status_ev)
                evidence.append(_non_citable_reason_evidence(chunk))
            claim = _claim_for_non_citable(run_log, cid)
            if claim:
                evidence.append(claim)
        claim_labels = [e.label for e in evidence if e.kind == "claim"]
        if claim_labels and any(_claim_is_refusal_or_denial(label) for label in claim_labels):
            pass  # suppress grounding.non_citable_source entirely
        elif not claim_labels:
            pass  # no claim to attribute → do not fire
        else:
            items.append(
                _item(
                    code="grounding.non_citable_source",
                    trigger="post02_citable",
                    evidence=evidence,
                    severity="warning",
                    debug=ReasonDebug(
                        chunk_ids=cited_nc,
                        source_path="cited_non_citable",
                        raw=", ".join(cited_nc) or None,
                    ),
                    include_debug=include_debug,
                )
            )

    if not items:
        return None

    # Deduplicate by (code, trigger, evidence values) while keeping order.
    deduped: list[ReasonItem] = []
    seen_keys: set[tuple] = set()
    for item in items:
        key = (
            item.code,
            item.trigger,
            tuple((e.kind, e.value or e.label) for e in item.evidence),
        )
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(item)

    primary = _pick_primary(deduped, verdict)
    return ChatReason(primary=primary, items=deduped)


def _pick_primary(items: list[ReasonItem], verdict: str) -> ReasonItem | None:
    if not items:
        return None
    trigger_rank = {
        "pipeline_error": 0,
        "article_lookup_miss": 1,
        "verifier_infra": 2,
        "classifier_noise": 3,
        "retrieval_is_noise": 3,
        "verifier_fail": 4,
        "verifier_partial": 5,
        "post02_so_hieu": 6,
        "post02_article": 7,
        "post02_citable": 8,
    }
    # When the user-facing verdict is a specific non-positive, prefer that trigger.
    verdict_trigger = {
        "error": "pipeline_error",
        "NOT_FOUND": "article_lookup_miss",
        "UNVERIFIED": "verifier_infra",
        "NOISE_BYPASS": None,  # either noise trigger
        "FLAGGED": "verifier_fail",
        "VERIFIED (partial)": "verifier_partial",
    }.get(verdict)
    if verdict_trigger:
        for item in items:
            if item.trigger == verdict_trigger:
                return item
    if verdict == "NOISE_BYPASS":
        for item in items:
            if item.trigger in {"classifier_noise", "retrieval_is_noise"}:
                return item
    return min(items, key=lambda it: trigger_rank.get(it.trigger, 99))


def reason_contains_leak(reason: ChatReason | None) -> list[str]:
    """Return leak descriptions if message/evidence contain English sentences or CHUNK ids."""
    leaks: list[str] = []
    if reason is None:
        return leaks
    to_check: list[tuple[str, str]] = []
    for item in ([reason.primary] if reason.primary else []) + list(reason.items):
        if item is None:
            continue
        to_check.append((f"{item.code}.message", item.message))
        for i, ev in enumerate(item.evidence):
            to_check.append((f"{item.code}.evidence[{i}].label", ev.label))
            if ev.value:
                to_check.append((f"{item.code}.evidence[{i}].value", ev.value))
    for where, text in to_check:
        # CHUNK ids in user-facing fields are always a leak. Latin in a filled
        # template is evidence substitution (so_hieu, quoted failure text),
        # not Cursor copy. GPT placeholders may remain until copy lands.
        if _CHUNK_ID_RE.search(text or ""):
            leaks.append(f"chunk_id in {where}: {text!r}")
    return leaks
