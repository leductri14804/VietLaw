"""google_models.py — ask Google which models a key may use.

Used by the settings window so nobody has to type a model name by hand. Also
tells which of the stored keys still works. Listing models is free of charge.
Keys travel in a header (never in the URL) and are never logged or returned.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

_URL = "https://generativelanguage.googleapis.com/v1beta/models"
_TTL_S = 300
_cache: dict[str, tuple[float, str, list[dict[str, Any]]]] = {}
_lock = threading.Lock()

# What a model is for. The API does not say, so the groups are the ones on
# Google's models page (aistudio.google.com/docs/models, read 2026-12-25):
# general, audio, generative media (pictures, video), music, tools and agents,
# specialised. Only "general" can write VietLaw's answers.
_KINDS = [
    ("special", re.compile(r"robotics|decision|aqa", re.I)),
    ("agent", re.compile(r"computer-use|deep-research|antigravity|customtools", re.I)),
    ("music", re.compile(r"lyria", re.I)),
    ("video", re.compile(r"omni|genie|veo", re.I)),
    ("image", re.compile(r"image|banana", re.I)),
    ("audio", re.compile(r"tts|audio|live|transcribe|translate", re.I)),
]


def _generation(model_id: str) -> str | None:
    """Google's second grouping: Gemini 4, Gemini 3, Gemini 2.5, Gemma."""
    if model_id.endswith("-latest"):
        return "latest"
    if model_id.startswith("gemma"):
        return "Gemma"
    if model_id == "gemini-helium":        # listed among the Gemini 4 models
        return "Gemini 4"
    m = re.match(r"gemini-(\d)(\.\d)?-", model_id)
    if not m:
        return None
    return f"Gemini {m.group(1)}{m.group(2)}" if m.group(1) == "2" else f"Gemini {m.group(1)}"

# Free tier, from Google's price page (aistudio.google.com/docs/pricing, read on
# 2026-12-25). Google's model list does not carry this. Models the page did not
# show stay unknown and get no label: never guess a price.
PRICES_READ_ON = "2026-12-25"
_FREE = {
    "gemini-helium", "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash",
    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview",
    "gemini-2.5-flash-lite", "gemma-4-31b-it", "gemma-4-26b-a4b-it",
    "gemini-embedding-001", "gemini-embedding-2", "gemini-robotics-er-2-preview",
    "gemini-robotics-er-2-streaming-preview", "gemini-decision-1", "gemini-decision-2",
    "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-3.1-flash-tts-preview",
    "gemini-2.5-flash-preview-tts", "gemini-transcribe-1", "gemini-transcribe-live-1",
    "gemini-3.5-transcribe", "gemini-3.5-transcribe-live", "gemini-live-1",
    "gemini-live-duplex-1", "gemini-4-live", "gemini-4-live-translate", "gemini-3.8-live",
    "gemini-3.8-live-extended-thinking", "gemini-3.1-flash-live-preview",
    "gemini-3.5-live-translate-preview", "gemini-2.5-flash-native-audio-preview-12-2025",
}
_PAID = {
    "gemini-4-argon", "gemini-4-carbon", "gemini-4-neon", "gemini-3.1-pro-preview",
    "gemini-3.1-pro-preview-customtools", "gemini-omni-1.1-flash", "gemini-omni-1.2-flash",
    "gemini-nano-banana-3", "gemini-nano-banana-2.1", "gemini-3.1-flash-image",
    "gemini-3.1-flash-lite-image", "gemini-3-pro-image", "gemini-2.5-pro-preview-tts",
    "lyria-4", "lyria-3.5", "lyria-3-clip-preview", "lyria-3-pro-preview", "genie-4",
}
# Past their official shutdown date (ai.google.dev/gemini-api/docs/deprecations)
# although some still answer.
_RETIRED = {"gemini-3.1-flash-lite-preview", "gemini-3.1-flash-image-preview",
            "gemini-3-pro-image-preview", "gemini-2.5-computer-use-preview-10-2025"}


def _kind(model_id: str, methods: list[str]) -> str:
    if "embedContent" in methods:
        return "embedding"
    for kind, pattern in _KINDS:
        if pattern.search(model_id):
            return kind
    return "general" if "generateContent" in methods else "special"


def _rank(model_id: str) -> tuple:
    """Newest version first; inside a version: pro, flash, flash-lite."""
    family = 0 if model_id.startswith("gemini") else 1 if model_id.startswith("gemma") else 2
    m = re.search(r"-(\d+(?:\.\d+)?)", model_id)
    version = float(m.group(1)) if m else 99.0      # "gemini-flash-latest" on top
    if model_id == "gemini-helium":
        version = 4.0
    size = 2 if "lite" in model_id else 1 if "flash" in model_id else 0
    return (family, -version, size, len(model_id), model_id)


def _fetch(key: str) -> tuple[str, list[dict[str, Any]]]:
    models: list[dict[str, Any]] = []
    token = None
    for _ in range(5):
        params: dict[str, Any] = {"pageSize": 200}
        if token:
            params["pageToken"] = token
        try:
            r = requests.get(_URL, params=params, headers={"x-goog-api-key": key}, timeout=12)
        except requests.RequestException:
            return "unreachable", []
        if r.status_code == 429:
            return "limited", []
        if r.status_code in (400, 401, 403):
            return "invalid", []
        if r.status_code != 200:
            return "unreachable", []
        body = r.json()
        for m in body.get("models", []):
            mid = str(m.get("name", "")).removeprefix("models/")
            kind = _kind(mid, m.get("supportedGenerationMethods") or [])
            models.append({
                "id": mid,
                "name": m.get("displayName") or mid,
                "input_tokens": m.get("inputTokenLimit"),
                "preview": bool(re.search(r"preview|exp", mid)),
                "kind": kind,
                "free": True if mid in _FREE else False if mid in _PAID else None,
                "generation": _generation(mid),
                "retired": mid in _RETIRED,
            })
        token = body.get("nextPageToken")
        if not token:
            break
    models.sort(key=lambda x: _rank(x["id"]))
    return "ok", models


def _check(key: str, refresh: bool) -> tuple[str, list[dict[str, Any]]]:
    if not key:
        return "empty", []
    slot = hashlib.sha256(key.encode()).hexdigest()
    with _lock:
        hit = _cache.get(slot)
    if hit and not refresh and time.time() - hit[0] < _TTL_S:
        return hit[1], hit[2]
    status, models = _fetch(key)
    if status in ("ok", "invalid"):
        with _lock:
            _cache[slot] = (time.time(), status, models)
    return status, models


def discover(keys: list[str], refresh: bool = False) -> dict[str, Any]:
    """Status per key (same order) and the models of the first working key."""
    if not keys:
        return {"keys": [], "models": []}
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda k: _check(k, refresh), keys))
    models = next((m for s, m in results if s == "ok"), [])
    return {"keys": [s for s, _ in results], "models": models}
