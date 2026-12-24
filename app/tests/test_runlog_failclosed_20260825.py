#!/usr/bin/env python3
"""DF-H4: no legal answer content may be presented without its run_log.

Before this change, a missing run_log produced a response that looked like a
successful answer — the model's legal text, ``verdict="Unclassified"``,
``citations=[]``, ``is_error=false``. That is the system's worst failure mode:
a legal claim shown with no evidence behind it and nothing marking it as
degraded. Missing evidence is now a technical error.

Offline. No Qdrant, no provider calls, no live /chat.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

from api_server import build_chat_presentation, present_verdict_label  # noqa: E402

# A plausible grounded answer — exactly the content that must NOT escape.
LEGAL_ANSWER = (
    "Theo Điều 113 Bộ luật Lao động số 45/2019/QH14, người lao động làm việc đủ "
    "12 tháng cho một người sử dụng lao động thì được nghỉ hằng năm 12 ngày làm "
    "việc. [CHUNK_1_a1b2c3d4]"
)

MISSING = [
    ("none", None),
    ("empty_dict", {}),
    ("not_a_dict", "2026-08-25_10-00-00_pipeline.json"),
    ("list", []),
]


def test_missing_run_log_fails_closed() -> None:
    for label, run_log in MISSING:
        resp = build_chat_presentation(LEGAL_ANSWER, run_log)

        assert resp.is_error is True, f"{label}: is_error must be True"
        assert resp.citations == [], f"{label}: {resp.citations}"
        assert resp.verdict == present_verdict_label("error"), f"{label}: {resp.verdict}"
        assert resp.reason is None, f"{label}: reason must be absent"

        # The point of the guard: none of the legal text survives.
        assert "Điều 113" not in resp.answer, f"{label}: answer content leaked"
        assert "45/2019" not in resp.answer, f"{label}: instrument number leaked"
        assert "CHUNK_" not in resp.answer, f"{label}: chunk id leaked"
        assert resp.answer.startswith("[Error]"), f"{label}: {resp.answer}"

        # And it must not be silently downgraded to a soft/unknown verdict.
        assert resp.verdict != present_verdict_label("unknown"), label
        print(f"H4_PASS missing_run_log[{label}] -> technical error")


def test_present_run_log_still_presents() -> None:
    """The guard must not swallow ordinary answers that do carry evidence."""
    run_log = {
        "timestamp": "2026-08-25T10:00:00",
        "question": "Người lao động được nghỉ phép năm bao nhiêu ngày?",
        "query_type": "legal",
        "final_answer": LEGAL_ANSWER,
        "faithfulness": {"status": "VERIFIED", "confidence": 0.9},
        "retrieved_chunks": [],
    }
    resp = build_chat_presentation(LEGAL_ANSWER, run_log)
    assert resp.is_error is False, resp.answer
    assert resp.answer == LEGAL_ANSWER, "answer body must be unchanged"
    print("H4_PASS run_log_present -> answer presented unchanged")


def test_endpoint_uses_returned_run_log() -> None:
    """/chat must read evidence off the ChatResult, not off the filesystem."""
    src = (ROOT / "app" / "api_server.py").read_text(encoding="utf-8")
    assert "result = pipeline.chat(" in src, "chat_endpoint does not bind the result"
    assert "result.run_log" in src, "chat_endpoint does not use the returned run_log"
    assert "result.answer" in src, "chat_endpoint does not use the returned answer"
    print("H4_PASS endpoint_uses_returned_run_log")


def main() -> int:
    test_missing_run_log_fails_closed()
    test_present_run_log_still_presents()
    test_endpoint_uses_returned_run_log()
    print("ALL_PASS test_runlog_failclosed_20260825")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
