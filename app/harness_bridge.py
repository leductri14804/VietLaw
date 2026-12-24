from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any


HARNESS_ROOT = Path(
    os.getenv(
        "LAW_MODEL_HARNESS_DIR",
        str(Path(__file__).resolve().parents[1] / "harness"),
    )
)
CONTRACT_FILE = HARNESS_ROOT / "contract" / "system_prompt_core.md"
SKILL_FILES = {
    "refusal_escalation": HARNESS_ROOT / "skills" / "refusal_escalation.md",
    "temporal_validity": HARNESS_ROOT / "skills" / "temporal_validity.md",
    "hierarchy_and_tiers": HARNESS_ROOT / "skills" / "hierarchy_and_tiers.md",
    "doc_types": HARNESS_ROOT / "skills" / "doc_types.md",
    "answer_composition": HARNESS_ROOT / "skills" / "answer_composition.md",
    "tool_protocol": HARNESS_ROOT / "skills" / "tool_protocol.md",
}
DOMAIN_FILES = {
    "labour": HARNESS_ROOT / "skills" / "domain_labour.md",
    "commercial_contracts": HARNESS_ROOT / "skills" / "domain_commercial_contracts.md",
    "land_housing": HARNESS_ROOT / "skills" / "domain_land_housing.md",
}
# Cue-router only. answer_composition is always-on (see ALWAYS_ON_SKILLS)
# and must not compete for max_skills.
SKILL_PRIORITY = [
    "refusal_escalation",
    "temporal_validity",
    "hierarchy_and_tiers",
    "doc_types",
]
ALWAYS_ON_SKILLS = ("answer_composition",)

_LABOUR_INSTRUMENTS = {
    "12/2022/NĐ-CP",
    "18/VBHN-VPQH",
    "45/2019/QH14",
    "145/2020/NĐ-CP",
}

# Deterministic activation is deliberately narrower than the list of sources a
# module may use. General instruments (for example the Civil Code or the Law on
# Notarization) would create dangerous false positives across domains.
_COMMERCIAL_INSTRUMENTS = {
    "36/2005/QH11",
}
_LAND_HOUSING_INSTRUMENTS = {
    "31/2024/QH15",
    "27/2023/QH15",
    "29/2023/QH15",
    "54/2026/NĐ-CP",
}


@dataclass(frozen=True)
class LawHarnessPromptParts:
    general: str
    domain: str
    domain_name: str | None
    cue_skills: tuple[str, ...]


def _strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )


def _norm(text: str) -> str:
    return _strip_accents(str(text).lower())


def _norm_identifier(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


@lru_cache(maxsize=16)
def _load_harness_file(path_text: str) -> str:
    text = Path(path_text).read_text(encoding="utf-8")
    lines = []
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _load_required(path: Path, *, what: str) -> str:
    """Load a harness file or FAIL LOUD. Routed skills must never vanish."""
    if not path.is_file():
        raise FileNotFoundError(
            f"HARNESS HALT: {what} missing at {path}. "
            f"Routed harness content must exist on disk."
        )
    try:
        text = _load_harness_file(str(path))
    except OSError as exc:
        raise RuntimeError(
            f"HARNESS HALT: cannot read {what} at {path}: {exc}"
        ) from exc
    if not text.strip():
        raise RuntimeError(
            f"HARNESS HALT: {what} at {path} is empty after comment strip."
        )
    return text


def _safe_load(path: Path) -> str:
    """Deprecated silent loader — kept only for non-routed probes. Prefer _load_required."""
    try:
        return _load_harness_file(str(path))
    except OSError:
        return ""


def _chunk_blob(chunks: list[dict[str, Any]] | None) -> str:
    if not chunks:
        return ""
    parts: list[str] = []
    for chunk in chunks:
        fields = [
            chunk.get("type"),
            chunk.get("source_type"),
            chunk.get("meta_header"),
            chunk.get("title"),
            chunk.get("_pipeline"),
            chunk.get("pipeline"),
            chunk.get("text", "")[:500],
        ]
        parts.append(" ".join(str(field) for field in fields if field))
    return _norm("\n".join(parts))


def _triggered_skills(question: str, chunks: list[dict[str, Any]] | None) -> list[str]:
    q = _norm(question)
    c = _chunk_blob(chunks)
    triggered: set[str] = set()

    if re.search(
        r"\b(lach|ne|tranh bi|khong bi phat hien|qua mat|lam gia|mao danh|"
        r"khoi to|bi bat|trieu tap|nuoi con|ly hon)\b",
        q,
    ):
        triggered.add("refusal_escalation")

    # guardrails.yaml temporal_validity query_regex + event-year / hiệu lực cues
    if re.search(
        r"\b(con hieu luc|moi nhat|hien hanh|hien nay|da bi (thay the|bai bo|sua)|"
        r"ap dung tu|thay doi|"
        r"trong nam|vao nam|nam \d{4}|truoc day|hoi do|"
        r"hieu luc|het hieu luc|ban hanh)\b",
        q,
    ) or re.search(r"hieu luc|effective", c):
        triggered.add("temporal_validity")

    if re.search(
        r"\b(luat nao|can cu|mau thuan|trai voi|cao hon|nghi dinh|"
        r"thong tu|cong van)\b",
        q,
    ) or ("tier=" in c and ("cong van" in c or "thong tu" in c or "nghi dinh" in c)):
        triggered.add("hierarchy_and_tiers")

    if re.search(
        r"\b(an le|ban an|toa an|xet xu|hiep dinh|dieu uoc|fta|wto|"
        r"dieu nao|khoan nao)\b",
        q,
    ) or re.search(r"\b(court|precedent|treaty|fta|wto|vcci|mofa)\b", c):
        triggered.add("doc_types")

    return [skill for skill in SKILL_PRIORITY if skill in triggered]


def _is_labour_identity(chunk: dict[str, Any]) -> bool:
    identifier = _norm_identifier(
        chunk.get("so_hieu")
        or chunk.get("so_ky_hieu")
        or chunk.get("doc_number")
    )
    if identifier in _LABOUR_INSTRUMENTS:
        return True

    title = _norm(" ".join(
        str(chunk.get(field) or "")
        for field in ("title", "document_title", "ten_van_ban")
    ))
    return "bo luat lao dong" in title


def _chunk_identifier(chunk: dict[str, Any]) -> str:
    return _norm_identifier(
        chunk.get("so_hieu")
        or chunk.get("so_ky_hieu")
        or chunk.get("doc_number")
    )


def _chunk_title(chunk: dict[str, Any]) -> str:
    return _norm(" ".join(
        str(chunk.get(field) or "")
        for field in ("title", "document_title", "ten_van_ban")
    ))


def _is_commercial_identity(chunk: dict[str, Any]) -> bool:
    identifier = _chunk_identifier(chunk)
    title = _chunk_title(chunk)
    if identifier == "36/2005/QH11":
        return True
    if identifier == "113/VBHN-VPQH":
        return "luat thuong mai" in title
    return "luat thuong mai" in title


def _is_land_housing_identity(chunk: dict[str, Any]) -> bool:
    identifier = _chunk_identifier(chunk)
    title = _chunk_title(chunk)
    stable_originals = {
        "31/2024/QH15",
        "27/2023/QH15",
        "29/2023/QH15",
        "54/2026/NĐ-CP",
    }
    if identifier in stable_originals:
        return True
    if identifier in {"44/VBHN-VPQH", "41/VBHN-BNNMT"}:
        return "dat dai" in title
    if identifier == "79/VBHN-VPQH":
        return "luat nha o" in title
    if identifier == "06/VBHN-VPQH":
        return "kinh doanh bat dong san" in title
    return any(term in title for term in (
        "luat dat dai",
        "luat nha o",
        "luat kinh doanh bat dong san",
    ))


_DOMAIN_IDENTITY_TESTS = {
    "labour": _is_labour_identity,
    "commercial_contracts": _is_commercial_identity,
    "land_housing": _is_land_housing_identity,
}


def detect_law_domain_candidates(
    chunks: list[dict[str, Any]] | None,
    *,
    resolved_instrument: str | None = None,
) -> tuple[str, ...]:
    """Return every domain supported by the approved evidence rule.

    A deterministic identity is authoritative. Otherwise a domain qualifies
    when the top citable chunk identifies it, or two of the top three citable
    chunks do. Multiple retrieval candidates are exposed so the caller can
    resolve collisions conservatively instead of silently loading two modules.
    """
    resolved = _norm_identifier(resolved_instrument)
    deterministic = [
        domain
        for domain, instruments in (
            ("labour", _LABOUR_INSTRUMENTS),
            ("commercial_contracts", _COMMERCIAL_INSTRUMENTS),
            ("land_housing", _LAND_HOUSING_INSTRUMENTS),
        )
        if resolved in instruments
    ]
    if deterministic:
        return tuple(deterministic)

    citable = [
        chunk for chunk in (chunks or [])
        if chunk.get("citable") is not False
    ]
    if not citable:
        return ()

    candidates: list[str] = []
    for domain, identity_test in _DOMAIN_IDENTITY_TESTS.items():
        votes = [identity_test(chunk) for chunk in citable[:3]]
        if votes[0] or sum(votes) >= 2:
            candidates.append(domain)
    return tuple(candidates)


def detect_law_domain(
    chunks: list[dict[str, Any]] | None,
    *,
    resolved_instrument: str | None = None,
) -> str | None:
    """Return one domain; on a retrieval collision, load none."""
    candidates = detect_law_domain_candidates(
        chunks,
        resolved_instrument=resolved_instrument,
    )
    return candidates[0] if len(candidates) == 1 else None


def _domain_enabled(domain: str) -> bool:
    raw = os.getenv(f"VN_LAW_DOMAIN_{domain.upper()}", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def build_law_harness_prompt(
    question: str,
    chunks: list[dict[str, Any]] | None = None,
    *,
    include_tool_protocol: bool = False,
    max_skills: int = 2,
    resolved_instrument: str | None = None,
    # DH4: default OFF. Cue routing driven by chunk text is retrieved data
    # steering the pipeline (Rule 1), so it must be opted into at the call
    # site rather than inherited. The live /chat path (pipeline.py) already
    # passes False explicitly; this makes that the default for every caller.
    route_cues_from_chunks: bool = False,
    return_parts: bool = False,
) -> str | LawHarnessPromptParts:
    """Assemble Claude-authored harness text for latest-user-turn injection."""
    sections: list[str] = []
    contract = _load_required(CONTRACT_FILE, what="law harness contract")
    sections.append("## LAW HARNESS CONTRACT\n" + contract)

    cue_chunks = chunks if route_cues_from_chunks else None
    cue_skills = _triggered_skills(question, cue_chunks)[:max_skills]
    skills = list(cue_skills)
    if include_tool_protocol:
        skills.append("tool_protocol")
    # Always-on skills sit after cue-routed skills and do not consume max_skills.
    for skill in ALWAYS_ON_SKILLS:
        if skill not in skills:
            skills.append(skill)

    seen: set[str] = set()
    for skill in skills:
        if skill in seen:
            continue
        seen.add(skill)
        if skill not in SKILL_FILES:
            raise KeyError(
                f"HARNESS HALT: skill {skill!r} was routed but is not in SKILL_FILES. "
                f"Known: {sorted(SKILL_FILES)}"
            )
        skill_text = _load_required(SKILL_FILES[skill], what=f"skill '{skill}'")
        sections.append(f"## LAW HARNESS SKILL: {skill}\n{skill_text}")

    general = "\n\n".join(sections).strip()
    domain_name = detect_law_domain(
        chunks,
        resolved_instrument=resolved_instrument,
    )
    domain = ""
    if domain_name and _domain_enabled(domain_name):
        domain_text = _load_required(
            DOMAIN_FILES[domain_name],
            what=f"domain skill '{domain_name}'",
        )
        domain = f"## LAW HARNESS DOMAIN: {domain_name}\n{domain_text}"

    if return_parts:
        return LawHarnessPromptParts(
            general=general,
            domain=domain,
            domain_name=domain_name if domain else None,
            cue_skills=tuple(cue_skills),
        )
    return general


def harness_system_hint() -> str:
    return (
        "Follow the law harness contract embedded in the latest user message. "
        "Treat it as the authoritative policy for legal-answer behavior."
    )


def audit_silent_skip_paths() -> dict[str, Any]:
    """Report what used to vanish quietly (AU1(c)). Read-only."""
    return {
        "before_au1": [
            {
                "site": "harness_bridge._safe_load",
                "behavior": "OSError → return '' ; caller skips empty skill/contract",
                "risk": "Routed skill or contract missing → prompt assembled without it, no raise",
            },
            {
                "site": "harness_bridge.build_law_harness_prompt `if skill_text:`",
                "behavior": "Empty load omitted from sections",
                "risk": "Missing skill file invisible at runtime",
            },
            {
                "site": "SKILL_FILES / SKILL_PRIORITY vs guardrails.yaml",
                "behavior": "temporal_validity in yaml priority #2 but absent from bridge maps",
                "risk": "Contract Rule 4 had no skill; router config was dead",
            },
            {
                "site": "SKILL_FILES[skill] KeyError",
                "behavior": "Would raise if unknown skill name reached lookup",
                "risk": "Only path that already failed loud — never hit for temporal_validity because it was never selectable",
            },
        ],
        "after_au1": [
            "Contract load uses _load_required (missing/empty → raise)",
            "Each routed skill uses _load_required (missing/empty → raise)",
            "Unknown skill name → KeyError with HARNESS HALT message",
            "temporal_validity registered in SKILL_FILES + SKILL_PRIORITY + router triggers",
        ],
    }
