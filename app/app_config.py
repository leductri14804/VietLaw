"""
app_config.py — runtime configuration shared by api_server, router, pipeline, rag.

Config lives in runtime_config.json next to this file. It is the single source
of truth for provider API keys / model ids and LM Studio generation settings.

Hot-reload contract:
  - Readers call get() (re-reads the file when its mtime changes) so changes
    persist and are picked up without a backend restart.
  - save() writes the file, mirrors keys into os.environ, and best-effort
    patches the OpenAI clients that rag.py / pipeline.py built at import time.

On first run the file is seeded from .env so existing setups keep working.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

_log = logging.getLogger(__name__)

CONFIG_PATH = Path(__file__).parent / "runtime_config.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "providers": {
        "groq": {
            "api_key": "",
            "model": "openai/gpt-oss-120b",
        },
        "openrouter": {
            "api_key": "",
            "model": "",
        },
        "google": {
            # Up to 4 keys — rotated by pipeline._GoogleKeyPool on quota errors.
            # Order matters: the first key is the primary one.
            "api_keys": [],
            "model": "gemini-3.1-flash-lite-preview",
        },
    },
    "lmstudio": {
        "base_url": "http://localhost:1234",
        "model": "llama-3.2-3b-instruct",
        "context_length": 4096,
        "temperature": 0.7,
        "system_prompt": "You are a helpful assistant. Be concise.",
        "max_tokens": 2048,
        "top_p": 0.95,
        "top_k": 40,
        "min_p": 0.05,
        "repeat_penalty": 1.0,
        "reasoning": "auto",  # auto | on | off
    },
}

MAX_GOOGLE_KEYS = 4

_GOOGLE_ENV_VARS = ["GOOGLE_API_KEY", "GOOGLE_API_KEY2", "GOOGLE_API_KEY3", "GOOGLE_API_KEY4"]

_lock = threading.Lock()
_cache: dict[str, Any] | None = None
_cache_mtime: float | None = None


def _seed_from_env() -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["providers"]["groq"]["api_key"] = os.getenv("GROQ_API_KEY", "")
    cfg["providers"]["openrouter"]["api_key"] = os.getenv("OPENROUTER_API_KEY", "")
    cfg["providers"]["google"]["api_keys"] = [os.getenv(v, "") for v in _GOOGLE_ENV_VARS]
    return cfg


def _merge_defaults(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge override onto defaults so new fields appear after upgrades."""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_defaults(merged[key], value)
        else:
            merged[key] = value
    return merged


def get() -> dict[str, Any]:
    """Return current config, re-reading the file if it changed on disk."""
    global _cache, _cache_mtime
    with _lock:
        if not CONFIG_PATH.exists():
            cfg = _seed_from_env()
            _write(cfg)
            _cache, _cache_mtime = cfg, CONFIG_PATH.stat().st_mtime
            return copy.deepcopy(cfg)

        mtime = CONFIG_PATH.stat().st_mtime
        if _cache is None or mtime != _cache_mtime:
            try:
                with CONFIG_PATH.open("r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                _cache = _merge_defaults(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {})
                _cache_mtime = mtime
            except Exception as exc:
                _log.warning("[config] failed to read %s: %s — using defaults", CONFIG_PATH, exc)
                _cache = _seed_from_env()
        return copy.deepcopy(_cache)


def _write(cfg: dict[str, Any]) -> None:
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2)
    tmp.replace(CONFIG_PATH)


def save(new_cfg: dict[str, Any]) -> dict[str, Any]:
    """Persist config, sync os.environ, and patch live clients. Returns merged config."""
    global _cache, _cache_mtime
    cfg = _merge_defaults(DEFAULT_CONFIG, new_cfg)
    google = cfg["providers"]["google"]
    google["api_keys"] = clean_google_keys(google.get("api_keys"))
    with _lock:
        _write(cfg)
        _cache = copy.deepcopy(cfg)
        _cache_mtime = CONFIG_PATH.stat().st_mtime
    _sync_environ(cfg)
    _apply_to_live_clients(cfg)
    return copy.deepcopy(cfg)


def clean_google_keys(keys: Any) -> list[str]:
    """No blanks, no doubles, at most 4, order kept."""
    out: list[str] = []
    for k in keys if isinstance(keys, list) else []:
        k = k.strip() if isinstance(k, str) else ""
        if k and "•" not in k and k not in out:
            out.append(k)
    return out[:MAX_GOOGLE_KEYS]


def _sync_environ(cfg: dict[str, Any]) -> None:
    # A removed key is set to "" and not popped: every module calls
    # load_dotenv(), which would otherwise bring the old key back from .env.
    providers = cfg.get("providers", {})
    groq_key = providers.get("groq", {}).get("api_key", "")
    or_key = providers.get("openrouter", {}).get("api_key", "")
    if groq_key:
        os.environ["GROQ_API_KEY"] = groq_key
    else:
        os.environ["GROQ_API_KEY"] = ""
    if or_key:
        os.environ["OPENROUTER_API_KEY"] = or_key
    else:
        os.environ["OPENROUTER_API_KEY"] = ""
    google_keys = clean_google_keys(providers.get("google", {}).get("api_keys"))
    for i, var in enumerate(_GOOGLE_ENV_VARS):
        os.environ[var] = google_keys[i] if i < len(google_keys) else ""
    os.environ["GOOGLE_AI_API_KEY"] = google_keys[0] if google_keys else ""


def _apply_to_live_clients(cfg: dict[str, Any]) -> None:
    """Best-effort: update API keys on clients rag/pipeline built at import time.

    openai.OpenAI exposes a mutable .api_key used on every request, so patching
    it is enough — no client rebuild needed. The Google key pool builds one
    client per key, so it is re-instantiated instead.
    """
    providers = cfg.get("providers", {})
    groq_key = providers.get("groq", {}).get("api_key", "")
    or_key = providers.get("openrouter", {}).get("api_key", "")

    import sys

    rag = sys.modules.get("rag")
    if rag is not None:
        try:
            if hasattr(rag, "groq_client"):
                rag.groq_client.api_key = groq_key or "not-set"
            if hasattr(rag, "openrouter_client"):
                rag.openrouter_client.api_key = or_key or "not-set"
        except Exception as exc:
            _log.warning("[config] could not patch rag clients: %s", exc)

    pipeline = sys.modules.get("pipeline")
    if pipeline is not None:
        try:
            if hasattr(pipeline, "groq_client"):
                pipeline.groq_client.api_key = groq_key or "not-set"
            if hasattr(pipeline, "openrouter_client"):
                pipeline.openrouter_client.api_key = or_key or "not-set"
            if hasattr(pipeline, "_GoogleKeyPool") and hasattr(pipeline, "_google_pool"):
                pipeline._google_pool = pipeline._GoogleKeyPool()
        except Exception as exc:
            _log.warning("[config] could not patch pipeline clients: %s", exc)


def masked(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Config copy with API keys masked for display (keeps last 4 chars)."""
    cfg = copy.deepcopy(cfg if cfg is not None else get())

    def mask(value: str) -> str:
        value = value or ""
        if len(value) <= 4:
            return "•" * len(value)
        return "•" * 8 + value[-4:]

    providers = cfg.get("providers", {})
    if "groq" in providers:
        providers["groq"]["api_key"] = mask(providers["groq"].get("api_key", ""))
    if "openrouter" in providers:
        providers["openrouter"]["api_key"] = mask(providers["openrouter"].get("api_key", ""))
    if "google" in providers:
        providers["google"]["api_keys"] = [
            mask(k) for k in providers["google"].get("api_keys", []) if k
        ]
    return cfg


def unmask_google_keys(incoming: Any) -> list[str]:
    """Turn the masked keys the settings window sends back into the stored keys.

    Matched by value, not by position, so keys can be dragged into a new order
    or removed without mixing them up.
    """
    stored = [k for k in get()["providers"]["google"].get("api_keys", []) if k]
    left = [("•" * 8 + k[-4:] if len(k) > 4 else "•" * len(k), k) for k in stored]
    out: list[str] = []
    for value in incoming if isinstance(incoming, list) else []:
        if not isinstance(value, str):
            continue
        if "•" in value:
            hit = next((pair for pair in left if pair[0] == value), None)
            if hit is None:
                continue
            left.remove(hit)
            value = hit[1]
        out.append(value)
    return clean_google_keys(out)


# The settings window is the source of truth from the first second on, not only
# after the first save: before 2026-12-24 a restart silently went back to .env.
if CONFIG_PATH.exists():
    _sync_environ(get())
