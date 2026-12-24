#!/usr/bin/env python3
"""DF L14 — prove _embed_via_lmstudio validates embedding dimension.

Deterministic. Stubs the LM Studio client and loader, so this never contacts
LM Studio, Qdrant, OpenRouter, Groq, or Google. Importing rag performs its own
localhost LM Studio port probe; no provider call is made by this test.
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


def main() -> int:
    expected = rag.VN_LAW_DIM
    print(f"VN_LAW_DIM {expected}")

    orig_client = rag._lm_studio
    orig_load = rag._lm_studio_load
    load_calls: list[str] = []
    rag._lm_studio_load = lambda model_id: load_calls.append(model_id) or True

    try:
        # 1. The corpus dimension passes through unchanged.
        rag._lm_studio = _StubClient(expected)
        vec = rag._embed_via_lmstudio("ping")
        assert isinstance(vec, list), f"expected list, got {type(vec).__name__}"
        assert len(vec) == expected, f"expected {expected} floats, got {len(vec)}"
        print(f"EXPECTED_DIM_PASSES {len(vec)}")

        # 2. Every other dimension raises RuntimeError naming both dimensions.
        for wrong in (expected - 1, expected + 1, 1024, 0):
            rag._lm_studio = _StubClient(wrong)
            try:
                rag._embed_via_lmstudio("ping")
            except RuntimeError as exc:
                msg = str(exc)
                assert str(wrong) in msg, f"dim {wrong} missing from message: {msg}"
                assert str(expected) in msg, f"expected dim missing from message: {msg}"
                print(f"WRONG_DIM_RAISES {wrong} -> {msg}")
            else:
                raise AssertionError(
                    f"dim {wrong} did not raise - dimension guard missing"
                )

        # 3. The guard runs after the model load, not instead of it.
        assert load_calls, "_lm_studio_load was never called"
        assert load_calls[0] == rag.VN_LAW_LOCAL_MODEL, f"loaded {load_calls[0]!r}"
        print(f"LOADER_STILL_CALLED {len(load_calls)}x {load_calls[0]}")

        # 4. Message shape matches the OpenRouter guard at rag.py:1078-1079.
        rag._lm_studio = _StubClient(expected - 1)
        try:
            rag._embed_via_lmstudio("ping")
        except RuntimeError as exc:
            assert "expected" in str(exc).lower(), str(exc)
        print("MESSAGE_SHAPE_MATCHES_OPENROUTER ok")
    finally:
        rag._lm_studio = orig_client
        rag._lm_studio_load = orig_load

    print("DF_L14_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
