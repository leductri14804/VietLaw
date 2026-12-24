"""
Passive provider health — last-known outcomes from real request traffic.

No active probes. Before any real call for a role, status is "unknown".
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone
from typing import Any

_LOCK = threading.Lock()

# Roles required by /chat critical path (CD3).
PROVIDER_ROLES = (
    "groq_classify",
    "openrouter_embed",
    "google_generate",
    "groq_verify",
)

_STATE: dict[str, dict[str, Any]] = {
    role: {
        "status": "unknown",  # unknown | ok | error
        "last_ok_at": None,
        "last_error_at": None,
        "last_error": None,
    }
    for role in PROVIDER_ROLES
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def record(role: str, ok: bool, error: str | None = None) -> None:
    """Record outcome of a real provider call. Unknown roles are ignored."""
    if role not in _STATE:
        return
    with _LOCK:
        entry = _STATE[role]
        if ok:
            entry["status"] = "ok"
            entry["last_ok_at"] = _now_iso()
            entry["last_error"] = None
        else:
            entry["status"] = "error"
            entry["last_error_at"] = _now_iso()
            entry["last_error"] = (error or "error")[:500]


def snapshot() -> dict[str, Any]:
    """Return a JSON-serialisable copy of last-known provider states."""
    with _LOCK:
        providers = {role: dict(_STATE[role]) for role in PROVIDER_ROLES}
    return providers


def health_payload() -> dict[str, Any]:
    """
    Shape for GET /health.

    status: FastAPI process is up (always "ok" if this handler runs).
    providers: last known outcomes; all "unknown" until first real traffic.
    """
    return {
        "status": "ok",
        "providers": snapshot(),
    }
