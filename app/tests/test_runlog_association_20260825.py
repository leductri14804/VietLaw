#!/usr/bin/env python3
"""DF-H3: chat() must return the run_log its own invocation produced.

The old contract had callers rediscover evidence by picking the newest
``*_pipeline.json`` out of ``pipeline.LOG_DIR``. That directory is shared with
fixture and measurement runners, so "newest file" can belong to another
process — and the answer would then be presented under another question's
evidence. This test makes that race real: an unrelated writer drops a strictly
newer log file while chat() is mid-save, and we assert the returned run_log is
still ours.

Offline. No provider calls: the classifier and the noise handler are stubbed so
the real noise short-circuit return path runs end to end. LOG_DIR is redirected
to a temp directory; the real harness directory is never written.
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

import pipeline  # noqa: E402

QUESTION = "xin chào"
NOISE_ANSWER = "Xin chào! Tôi là trợ lý pháp lý Việt Nam."
DECOY_QUESTION = "Theo Bộ luật Hình sự số 100/2015/QH13, Điều 105 quy định gì?"
DECOY_ANSWER = "Điều 105 quy định về tội giết con mới đẻ."


def _write_decoy(log_dir: Path) -> Path:
    """An unrelated process writing its own run_log into the shared directory."""
    path = log_dir / "2099-01-01_00-00-00_pipeline.json"
    path.write_text(
        json.dumps(
            {
                "timestamp": "2099-01-01T00:00:00",
                "question": DECOY_QUESTION,
                "final_answer": DECOY_ANSWER,
                "retrieved_chunks": [{"point_id": "decoy"}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # Strictly newer than anything chat() wrote, so a newest-file lookup picks it.
    future = time.time() + 3600
    import os

    os.utime(path, (future, future))
    return path


def _newest_log(log_dir: Path) -> dict:
    newest = max(log_dir.glob("*_pipeline.json"), key=lambda p: p.stat().st_mtime)
    return json.loads(newest.read_text(encoding="utf-8"))


def test_association_under_concurrent_writer(log_dir: Path) -> None:
    saved = threading.Event()
    decoy_done = threading.Event()

    real_save_log = pipeline._save_log

    def save_log_then_yield(data):
        path = real_save_log(data)
        # Hand control to the competing writer *before* chat() returns, so the
        # newest file on disk is not ours by the time the caller looks.
        saved.set()
        assert decoy_done.wait(timeout=10), "concurrent writer did not finish"
        return path

    def competing_writer() -> None:
        assert saved.wait(timeout=10), "chat() never saved a log"
        _write_decoy(log_dir)
        decoy_done.set()

    writer = threading.Thread(target=competing_writer, daemon=True)
    writer.start()

    pipeline._save_log = save_log_then_yield
    try:
        result = pipeline.chat(QUESTION, verbose=False, history=[])
    finally:
        pipeline._save_log = real_save_log
        writer.join(timeout=10)

    assert isinstance(result, pipeline.ChatResult), type(result)
    assert result.answer == NOISE_ANSWER, result.answer

    # The race actually happened: the newest file belongs to the other writer.
    assert _newest_log(log_dir)["question"] == DECOY_QUESTION, (
        "test is not exercising the race — decoy is not the newest file"
    )

    # H3: association came from the return value, not from the directory.
    assert result.run_log["question"] == QUESTION, result.run_log["question"]
    assert result.run_log["final_answer"] == NOISE_ANSWER
    assert DECOY_QUESTION not in json.dumps(result.run_log, ensure_ascii=False)

    # log_path is diagnostics, but it must point at *our* file, not the decoy.
    assert result.log_path is not None
    on_disk = json.loads(result.log_path.read_text(encoding="utf-8"))
    assert on_disk["question"] == QUESTION, on_disk["question"]

    print("H3_PASS association_survives_concurrent_writer")


def test_return_contract() -> None:
    fields = pipeline.ChatResult.__dataclass_fields__
    assert set(fields) == {"answer", "run_log", "log_path"}, set(fields)
    assert pipeline.chat.__annotations__.get("return") in (
        "ChatResult",
        pipeline.ChatResult,
    ), pipeline.chat.__annotations__.get("return")
    print("H3_PASS return_contract")


def test_no_newest_file_lookup_remains() -> None:
    """The compatibility path must be gone, not merely unused."""
    src = (ROOT / "app" / "api_server.py").read_text(encoding="utf-8")
    for banned in ("_load_new_run_log", "_snapshot_log_names", "LOG_DIR.glob"):
        assert banned not in src, f"api_server still contains {banned}"
    print("H3_PASS no_newest_file_lookup_in_api_server")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        log_dir = Path(tmp)
        real_log_dir = pipeline.LOG_DIR
        pipeline.LOG_DIR = log_dir
        real_classify = pipeline._classify_query
        real_noise = pipeline._handle_noise
        pipeline._classify_query = lambda question, history=None: "noise"
        pipeline._handle_noise = lambda question, history=None, model_selection=None: NOISE_ANSWER
        try:
            test_association_under_concurrent_writer(log_dir)
        finally:
            pipeline.LOG_DIR = real_log_dir
            pipeline._classify_query = real_classify
            pipeline._handle_noise = real_noise

    test_return_contract()
    test_no_newest_file_lookup_remains()
    print("ALL_PASS test_runlog_association_20260825")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
