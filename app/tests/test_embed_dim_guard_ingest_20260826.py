#!/usr/bin/env python3
"""DH3 - prove the ingest-path embed() validates embedding dimension.

Mirrors test_embed_dim_guard_20260825.py, which covers the query-path helper
_embed_via_lmstudio. This one covers rag.embed(), the helper add_documents()
feeds. A wrong-dimension vector on the query path fails one request; the same
vector on this path is written into Qdrant and persists.

Deterministic. Stubs the LM Studio client and the Qdrant client, so this never
contacts LM Studio, Qdrant, OpenRouter, Groq, or Google, and no Qdrant write is
attempted. Importing rag performs its own localhost LM Studio port probe; no
provider call is made by this test.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

import rag  # noqa: E402


class _StubEmbeddings:
    """Returns a vector of exactly `dim` floats and records each call."""

    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.calls: list[tuple[str, str]] = []

    def create(self, model: str, input: str):  # noqa: A002 - mirrors the OpenAI SDK kwarg
        self.calls.append((model, input))
        return SimpleNamespace(data=[SimpleNamespace(embedding=[0.0] * self.dim)])


class _StubClient:
    def __init__(self, dim: int) -> None:
        self.embeddings = _StubEmbeddings(dim)


class _NoWriteQdrant:
    """Collection checks succeed; any write is a test failure."""

    def collection_exists(self, collection_name: str) -> bool:
        return True

    def upsert(self, **kwargs):
        raise AssertionError("upsert reached - a bad vector would have been written")

    def create_collection(self, **kwargs):
        raise AssertionError("create_collection reached")


def main() -> int:
    expected = rag.VN_LAW_DIM
    print(f"VN_LAW_DIM {expected}")

    orig_client = rag._lm_studio
    orig_qdrant = rag.qdrant_client

    try:
        # 1. The corpus dimension passes through unchanged.
        rag._lm_studio = _StubClient(expected)
        vec = rag.embed("ping")
        assert isinstance(vec, list), f"expected list, got {type(vec).__name__}"
        assert len(vec) == expected, f"expected {expected} floats, got {len(vec)}"
        print(f"EXPECTED_DIM_PASSES {len(vec)}")

        # 2. Every other dimension raises RuntimeError naming both dimensions.
        for wrong in (expected - 1, expected + 1, 1024, 0):
            rag._lm_studio = _StubClient(wrong)
            try:
                rag.embed("ping")
            except RuntimeError as exc:
                msg = str(exc)
                assert str(wrong) in msg, f"dim {wrong} missing from message: {msg}"
                assert str(expected) in msg, f"expected dim missing from message: {msg}"
                print(f"WRONG_DIM_RAISES {wrong} -> {msg}")
            else:
                raise AssertionError(
                    f"dim {wrong} did not raise - dimension guard missing"
                )

        # 3. The guard fires before the Qdrant write. add_documents() calls embed()
        #    while building the PointStruct list, so a bad dimension must abort that
        #    comprehension rather than reach upsert().
        rag.qdrant_client = _NoWriteQdrant()
        rag._lm_studio = _StubClient(expected - 1)
        try:
            rag.add_documents([{"id": "dh3-probe", "text": "ping"}])
        except RuntimeError as exc:
            assert str(expected) in str(exc), str(exc)
            print(f"NO_QDRANT_WRITE_ON_BAD_DIM -> {exc}")
        else:
            raise AssertionError(
                "add_documents did not raise - bad vector would reach Qdrant"
            )

        # 4. The same call with the corpus dimension does reach upsert, proving the
        #    abort in step 3 came from the guard and not from an unrelated failure.
        rag._lm_studio = _StubClient(expected)
        try:
            rag.add_documents([{"id": "dh3-probe", "text": "ping"}])
        except AssertionError as exc:
            assert "upsert reached" in str(exc), str(exc)
            print("GOOD_DIM_REACHES_UPSERT ok")
        else:
            raise AssertionError("add_documents did not reach upsert on a good vector")

        # 5. Message shape matches the query-path guard at rag.py:1126 and the
        #    OpenRouter guard at rag.py:1086.
        rag._lm_studio = _StubClient(expected - 1)
        try:
            rag.embed("ping")
        except RuntimeError as exc:
            assert "expected" in str(exc).lower(), str(exc)
        print("MESSAGE_SHAPE_MATCHES_QUERY_PATH ok")
    finally:
        rag._lm_studio = orig_client
        rag.qdrant_client = orig_qdrant

    print("DH3_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
