#!/usr/bin/env python3
"""DH5 - prove the five API hygiene rulings hold: H1, M4, L9, L11, M3.

Deterministic. pipeline.chat is stubbed for every /chat case, so no provider,
Qdrant or LM Studio call is made. Importing api_server pulls in pipeline and rag,
which perform their own local port probes at import; nothing here calls out.
"""
from __future__ import annotations

import io
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

from fastapi.testclient import TestClient  # noqa: E402

import api_server  # noqa: E402
import pipeline  # noqa: E402

SECRET = "D:/secret/path/provider.key and https://api.provider.example/v1/chat"

client = TestClient(api_server.app, raise_server_exceptions=False)


class _LogCapture:
    """Capture everything api_server logs, so leaks can be asserted server-side."""

    def __enter__(self):
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.handler.setLevel(logging.DEBUG)
        self.logger = logging.getLogger("api_server")
        self.logger.addHandler(self.handler)
        self.prev_level = self.logger.level
        self.logger.setLevel(logging.DEBUG)
        return self

    def __exit__(self, *exc):
        self.logger.removeHandler(self.handler)
        self.logger.setLevel(self.prev_level)
        return False

    @property
    def text(self) -> str:
        return self.stream.getvalue()


def _stub_chat(answer: str = "ANSWER: ok"):
    """Replace pipeline.chat with a recorder. Returns the call log."""
    calls: list[str] = []

    def fake_chat(question, *a, **kw):
        calls.append(question)
        return pipeline.ChatResult(answer=answer, run_log={"verdict": "VERIFIED"})

    pipeline.chat = fake_chat
    return calls


def _forbid_chat():
    """Replace pipeline.chat with a tripwire: any call fails the test."""

    def never(question, *a, **kw):
        raise AssertionError("pipeline.chat was reached - cap did not fire first")

    pipeline.chat = never


# -- H1: CORS allowlist ------------------------------------------------------

def test_h1_cors() -> None:
    assert "*" not in api_server.ALLOWED_ORIGINS, api_server.ALLOWED_ORIGINS
    assert "http://tauri.localhost" in api_server.ALLOWED_ORIGINS

    for origin in api_server.ALLOWED_ORIGINS:
        r = client.options(
            "/config",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert r.status_code == 200, f"{origin}: preflight {r.status_code}"
        assert r.headers.get("access-control-allow-origin") == origin, r.headers
        print(f"H1_ALLOWED {origin} -> preflight ok")

    for origin in (
        "https://evil.example",
        "http://evil.example",
        "http://tauri.localhost.evil.example",
        "http://localhost:3000",
        "null",
    ):
        r = client.options(
            "/config",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert r.headers.get("access-control-allow-origin") is None, (origin, r.headers)
        # The real hole: a plain GET /config from a foreign page must not be
        # readable by that page.
        g = client.get("/config", headers={"Origin": origin})
        assert g.headers.get("access-control-allow-origin") is None, (origin, g.headers)
        print(f"H1_BLOCKED {origin} -> no ACAO on preflight or GET")


# -- M4: input caps ----------------------------------------------------------

def test_m4_caps() -> None:
    assert api_server.MAX_QUESTION_CHARS == 2000, api_server.MAX_QUESTION_CHARS
    assert api_server.MAX_BODY_BYTES == 16 * 1024, api_server.MAX_BODY_BYTES

    # A question one character over the cap is refused, and the pipeline is
    # never entered.
    _forbid_chat()
    r = client.post("/chat", json={"question": "x" * (api_server.MAX_QUESTION_CHARS + 1)})
    assert r.status_code == 413, (r.status_code, r.text[:300])
    print(f"M4_QUESTION_OVER_CAP {r.status_code} {r.json()['error']}")

    # Exactly at the cap still runs.
    calls = _stub_chat()
    r = client.post("/chat", json={"question": "x" * api_server.MAX_QUESTION_CHARS})
    assert r.status_code == 200, (r.status_code, r.text[:300])
    assert len(calls) == 1, calls
    print(f"M4_QUESTION_AT_CAP {r.status_code} pipeline_calls={len(calls)}")

    # An oversized body is refused by the middleware, before routing.
    _forbid_chat()
    big = b'{"question": "' + b"x" * (api_server.MAX_BODY_BYTES + 1) + b'"}'
    r = client.post("/chat", content=big, headers={"Content-Type": "application/json"})
    assert r.status_code == 413, (r.status_code, r.text[:300])
    print(f"M4_BODY_OVER_CAP {r.status_code} {len(big)} bytes")

    # H1 x M4: a refusal the packaged webview cannot READ is a refusal it cannot
    # report. Both 413s are emitted from different layers - the body cap from raw
    # ASGI middleware, the question cap from inside the route - and both must
    # leave the stack carrying Access-Control-Allow-Origin. This regressed once:
    # BodySizeLimitMiddleware was registered before CORSMiddleware, which
    # Starlette turns into the OUTERMOST middleware (add_middleware inserts at
    # index 0; the stack is built in reversed() order), so its 413 bypassed CORS
    # entirely and the browser saw an opaque failure instead of the status.
    origin = "http://tauri.localhost"
    assert origin in api_server.ALLOWED_ORIGINS
    refusals = [
        ("oversize body", big),
        ("over-cap question",
         b'{"question": "' + b"x" * (api_server.MAX_QUESTION_CHARS + 1) + b'"}'),
    ]
    for label, payload in refusals:
        r = client.post(
            "/chat",
            content=payload,
            headers={"Content-Type": "application/json", "Origin": origin},
        )
        assert r.status_code == 413, (label, r.status_code, r.text[:300])
        acao = r.headers.get("access-control-allow-origin")
        assert acao == origin, (
            f"{label}: 413 is unreadable by the webview - "
            f"access-control-allow-origin={acao!r}, expected {origin!r}. "
            f"Check middleware registration order."
        )
        print(f"M4_413_IS_CORS_READABLE {label} -> {r.status_code}, ACAO={acao}")

    # A 413 must NOT be decorated for an origin outside the allowlist.
    r = client.post(
        "/chat",
        content=big,
        headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
    )
    assert r.status_code == 413, (r.status_code, r.text[:300])
    assert r.headers.get("access-control-allow-origin") is None, r.headers
    print("M4_413_NOT_DECORATED_FOR_FOREIGN_ORIGIN ok")

    # The order this depends on, asserted directly: CORS outermost.
    stack = [m.cls.__name__ for m in api_server.app.user_middleware]
    assert stack.index("CORSMiddleware") < stack.index("BodySizeLimitMiddleware"), stack
    print(f"M4_MIDDLEWARE_ORDER outermost-first {stack}")

    # A normal question is unaffected.
    calls = _stub_chat()
    r = client.post("/chat", json={"question": "Nghi phep nam bao nhieu ngay?"})
    assert r.status_code == 200 and len(calls) == 1, (r.status_code, calls)
    print(f"M4_NORMAL_QUESTION_UNAFFECTED {r.status_code}")

    # The cap applies to every body-carrying endpoint, not just /chat.
    r = client.put(
        "/config",
        content=b'{"x": "' + b"y" * (api_server.MAX_BODY_BYTES + 1) + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413, (r.status_code, r.text[:300])
    print(f"M4_CAP_IS_GLOBAL /config PUT -> {r.status_code}")

    # GET is exempt from the body path and must still work.
    assert client.get("/health").status_code == 200
    print("M4_GET_UNAFFECTED ok")


# -- L9: /reset requires an explicit conversation_id -------------------------

def test_l9_reset() -> None:
    api_server._conv_histories.clear()
    for cid in ("conv-a", "conv-b", api_server._LEGACY_CONV_ID):
        api_server._history_for(cid).append({"role": "user", "content": "x"})
    before = set(api_server._conv_histories)
    assert len(before) == 3, before

    cases = [
        ("empty body", dict(content=b"")),
        ("empty json object", dict(json={})),
        ("null id", dict(json={"conversation_id": None})),
        ("blank id", dict(json={"conversation_id": "   "})),
        ("non-string id", dict(json={"conversation_id": 7})),
        ("json array", dict(json=["conv-a"])),
        ("malformed json", dict(content=b"{not json",
                                headers={"Content-Type": "application/json"})),
    ]
    for label, kwargs in cases:
        r = client.post("/reset", **kwargs)
        assert r.status_code == 400, (label, r.status_code, r.text[:200])
        assert set(api_server._conv_histories) == before, (label, set(api_server._conv_histories))
        print(f"L9_REJECTED {label} -> {r.status_code}, {len(before)} conversations intact")

    r = client.post("/reset", json={"conversation_id": "conv-a"})
    assert r.status_code == 200, (r.status_code, r.text[:200])
    assert set(api_server._conv_histories) == {"conv-b", api_server._LEGACY_CONV_ID}
    print("L9_NAMED_ID_CLEARS_ONE_ONLY ok")

    # The shared legacy buffer is still reachable, by name.
    r = client.post("/reset", json={"conversation_id": api_server._LEGACY_CONV_ID})
    assert r.status_code == 200 and set(api_server._conv_histories) == {"conv-b"}
    print("L9_LEGACY_BUFFER_STILL_REACHABLE ok")

    # An unknown id is a no-op, not an error, and clears nothing else.
    r = client.post("/reset", json={"conversation_id": "no-such-conversation"})
    assert r.status_code == 200 and set(api_server._conv_histories) == {"conv-b"}
    print("L9_UNKNOWN_ID_IS_NOOP ok")


# -- L11: safe message + correlation ID, detail server-side only -------------

def test_l11_errors() -> None:
    def boom(question, *a, **kw):
        raise RuntimeError(SECRET)

    pipeline.chat = boom

    with _LogCapture() as cap:
        r = client.post("/chat", json={"question": "hoi mot cau"})
    assert r.status_code == 200, r.status_code  # /chat keeps its 200 contract
    body = r.json()
    assert body["is_error"] is True, body
    assert body["verdict"] == api_server._VERDICT_USER_LABEL["error"], body["verdict"]
    assert body["answer"].startswith("[Error] "), body["answer"]
    assert api_server._VERDICT_USER_LABEL["error"] in body["answer"], body["answer"]

    whole = r.text
    for leak in ("RuntimeError", "secret", "provider.key", "api.provider.example", "D:/"):
        assert leak not in whole, f"leaked {leak!r}: {whole[:400]}"

    ref = body["answer"].split("ref: ", 1)[1].rstrip(")")
    assert len(ref) == 12 and ref.isalnum(), ref
    assert ref in cap.text, "correlation ID missing from the server log"
    assert SECRET in cap.text, "full detail missing from the server log"
    assert "RuntimeError" in cap.text, "exception type missing from the server log"
    print(f"L11_CHAT safe_answer={body['answer']!r} detail_logged=yes")

    # Validation errors on a non-/chat route must not echo the submitted body.
    with _LogCapture() as cap3:
        r = client.post("/lmstudio/unload", json={"instance_id": {"nested": SECRET}})
    assert r.status_code == 422, (r.status_code, r.text[:300])
    assert SECRET not in r.text, r.text[:400]
    assert api_server._VERDICT_USER_LABEL["error"] in r.json()["error"], r.json()
    assert r.json()["correlation_id"] in cap3.text
    print("L11_VALIDATION_422 no echo of submitted body")

    # An unhandled failure on a non-/chat route gets a real status code and the
    # same safe body.
    orig_masked = api_server.app_config.masked

    def masked_boom(*a, **kw):
        raise RuntimeError(SECRET)

    api_server.app_config.masked = masked_boom
    try:
        with _LogCapture() as cap2:
            r = client.get("/config")
        assert r.status_code == 500, (r.status_code, r.text[:300])
        b = r.json()
        assert SECRET not in r.text, r.text[:400]
        assert api_server._VERDICT_USER_LABEL["error"] in b["error"], b
        assert b["correlation_id"] in cap2.text, b
        assert SECRET in cap2.text, "full detail missing from the server log"
        print(f"L11_NON_CHAT_500 {b['error']}")
    finally:
        api_server.app_config.masked = orig_masked


# -- M3: /health is status only ----------------------------------------------

def test_m3_health() -> None:
    r = client.get("/health")
    assert r.status_code == 200, r.status_code
    body = r.json()
    assert body == {"status": "ok"}, body
    assert "providers" not in r.text, r.text
    print(f"M3_HEALTH {body}")

    # Provider detail still exists server-side - it just does not travel.
    from provider_health import record, snapshot

    record("groq_classify", False, SECRET)
    assert SECRET in str(snapshot()), "server-side provider detail was lost"
    r = client.get("/health")
    assert r.json() == {"status": "ok"} and SECRET not in r.text, r.text
    print("M3_DETAIL_STAYS_SERVER_SIDE ok")


def main() -> int:
    orig_chat = pipeline.chat
    try:
        test_h1_cors()
        test_m4_caps()
        test_l9_reset()
        test_l11_errors()
        test_m3_health()
    finally:
        pipeline.chat = orig_chat
    print("DH5_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
