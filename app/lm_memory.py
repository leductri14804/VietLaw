"""lm_memory.py — how much memory a local GGUF model needs at a given context size.

LM Studio's own estimator (`lms load --estimate-only`) returns the same number
for 4k and 32k tokens on this machine (checked 2026-12-24), i.e. it ignores the
context. So the context part is computed here from the model file itself:

    total = weights + context cache (KV) + working buffer

The KV cache is what grows with the context window:
    layers x kv_heads x (key_len + value_len) x tokens x 2 bytes (f16)

Only the header of the .gguf file is read; nothing is loaded.
"""
from __future__ import annotations

import ctypes
import json
import logging
import os
import re
import struct
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

_log = logging.getLogger(__name__)

GIB = 1024 ** 3
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LM_HOME = Path.home() / ".lmstudio"

# gguf value types -> struct format
_SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f",
           7: "<?", 10: "<Q", 11: "<q", 12: "<d"}
_MAX_KEPT_ARRAY = 1024  # per-layer arrays are short; token lists are skipped


def _read_value(fh, vtype: int) -> Any:
    if vtype in _SCALAR:
        fmt = _SCALAR[vtype]
        return struct.unpack(fmt, fh.read(struct.calcsize(fmt)))[0]
    if vtype == 8:
        n = struct.unpack("<Q", fh.read(8))[0]
        return fh.read(n).decode("utf-8", "replace")
    if vtype == 9:
        etype, count = struct.unpack("<IQ", fh.read(12))
        if etype in _SCALAR and count > _MAX_KEPT_ARRAY:
            fh.seek(count * struct.calcsize(_SCALAR[etype]), 1)
            return None
        if etype == 8 and count > _MAX_KEPT_ARRAY:
            for _ in range(count):
                fh.seek(struct.unpack("<Q", fh.read(8))[0], 1)
            return None
        return [_read_value(fh, etype) for _ in range(count)]
    raise ValueError(f"unknown gguf value type {vtype}")


@lru_cache(maxsize=64)
def read_gguf_header(path: str) -> dict[str, Any]:
    """Architecture numbers from a .gguf header (tokenizer part is not read)."""
    out: dict[str, Any] = {}
    with open(path, "rb") as fh:
        if fh.read(4) != b"GGUF":
            raise ValueError("not a gguf file")
        _version, _tensors, n_kv = struct.unpack("<IQQ", fh.read(20))
        for _ in range(n_kv):
            klen = struct.unpack("<Q", fh.read(8))[0]
            key = fh.read(klen).decode("utf-8", "replace")
            vtype = struct.unpack("<I", fh.read(4))[0]
            if key.startswith("tokenizer.") and out.get("general.architecture"):
                arch = out["general.architecture"]
                if f"{arch}.block_count" in out:
                    break
            out[key] = _read_value(fh, vtype)
    return out


def _per_layer(value: Any, layers: int, default: int) -> list[int]:
    if isinstance(value, list):
        vals = [int(v) for v in value]
        return (vals + [vals[-1]] * layers)[:layers] if vals else [default] * layers
    return [int(value if value is not None else default)] * layers


def cache_bytes(header: dict[str, Any], tokens: int) -> int:
    """Bytes of context cache (KV, 16-bit) for `tokens` tokens."""
    arch = header["general.architecture"]
    g = lambda key, default=None: header.get(f"{arch}.{key}", default)

    layers = int(g("block_count")) - int(g("nextn_predict_layers") or 0)
    heads = _per_layer(g("attention.head_count"), layers, 1)
    kv_heads = _per_layer(g("attention.head_count_kv"), layers, heads[0])
    head_dim = int(g("embedding_length")) // max(heads[0], 1)
    key_len = int(g("attention.key_length") or head_dim)
    val_len = int(g("attention.value_length") or head_dim)

    # Hybrid models (Qwen3.5 family): only every n-th layer keeps a real cache,
    # the others keep a small state that does not grow with the context.
    interval = int(g("full_attention_interval") or 1)
    # Sliding-window models (Gemma): most layers only remember the last n tokens.
    window = int(g("attention.sliding_window") or 0)
    pattern = g("attention.sliding_window_pattern")
    key_swa = int(g("attention.key_length_swa") or key_len)
    val_swa = int(g("attention.value_length_swa") or val_len)

    total = 0
    for i in range(layers):
        if interval > 1 and (i + 1) % interval != 0:
            continue
        sliding = bool(window and isinstance(pattern, list) and i < len(pattern) and pattern[i])
        if sliding:
            total += kv_heads[i] * (key_swa + val_swa) * min(tokens, window + 512) * 2
        else:
            total += kv_heads[i] * (key_len + val_len) * tokens * 2
    return total


def clear_name(key: str, shown: str) -> tuple[str, str | None]:
    """(name, file) for the model list.

    LM Studio names a file called model-f16-backup.gguf "Model Backup", which
    reads like a spare model. Such empty names are replaced by the folder name.
    """
    parts = key.split("/")
    file = parts[-1] if parts[-1].lower().endswith(".gguf") else None
    if not re.match(r"model\b", shown, re.I):
        return shown, file
    base = parts[-2] if file and len(parts) > 1 else parts[-1]
    words = re.split(r"[\s_-]+", base)
    tidy = [w.upper() if re.fullmatch(r"\d+(\.\d+)?b", w, re.I) else w[:1].upper() + w[1:] for w in words]
    return " ".join(tidy), file


# ── Where is the file? ────────────────────────────────────────────────────────

_paths_lock = threading.Lock()
_paths: dict[str, str] = {}


def _models_dir() -> Path:
    try:
        cfg = json.loads((_LM_HOME / "settings.json").read_text(encoding="utf-8"))
        return Path(cfg["downloadsFolder"])
    except Exception:
        return _LM_HOME / "models"


def _refresh_paths() -> None:
    exe = _LM_HOME / "bin" / "lms.exe"
    raw = subprocess.run([str(exe), "ls", "--json"], capture_output=True, timeout=20,
                         creationflags=_NO_WINDOW).stdout.decode("utf-8", "replace")
    _paths.update({m["modelKey"]: m.get("path") or "" for m in json.loads(raw)})


def find_file(model_key: str, size_bytes: int | None) -> Path | None:
    """The .gguf file (first part) behind an LM Studio model key."""
    with _paths_lock:
        if model_key not in _paths:
            try:
                _refresh_paths()
            except Exception as exc:
                _log.warning("[lm_memory] lms ls failed: %s", exc)
        rel = _paths.get(model_key)
    base = _models_dir()
    if rel and (base / rel).is_file():
        return base / rel
    # "virtual" catalog entries (google/gemma-4-31b) name no file: match by name
    # and size (the vision part is counted in LM Studio's size).
    name = model_key.split("/")[-1].lower()
    best, best_gap = None, None
    for f in base.rglob("*.gguf"):
        if f.name.lower().startswith("mmproj") or name not in f.parent.name.lower():
            continue
        gap = abs(f.stat().st_size - (size_bytes or 0))
        if best is None or gap < best_gap:
            best, best_gap = f, gap
    if best and size_bytes and best_gap > size_bytes * 0.10:
        return None
    return best


# ── What does this computer have? ─────────────────────────────────────────────

class _MemStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
        (n, ctypes.c_ulonglong) for n in (
            "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
            "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]


def ram_total() -> int:
    if os.name != "nt":
        return 0
    status = _MemStatus()
    status.dwLength = ctypes.sizeof(status)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return int(status.ullTotalPhys)


@lru_cache(maxsize=1)
def vram_total() -> int:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, timeout=8, creationflags=_NO_WINDOW).stdout.decode()
        return max(int(x) for x in out.split()) * 1024 ** 2
    except Exception:
        return 0


# ── The estimate shown in the settings window ─────────────────────────────────

BUFFER_BYTES = int(0.3 * GIB)       # working memory; fits 4 real loads within 0.2 GB (2026-12-24)
VRAM_RESERVED = int(0.5 * GIB)      # Windows and the screen use some of the card
RAM_RESERVED = 8 * GIB              # Windows and other programs


def estimate(model_key: str, size_bytes: int | None, tokens: int) -> dict[str, Any]:
    path = find_file(model_key, size_bytes)
    cache: int | None = None
    if path is not None:
        try:
            cache = cache_bytes(read_gguf_header(str(path)), tokens)
        except Exception as exc:
            _log.warning("[lm_memory] cannot read %s: %s", path, exc)
    weights = int(size_bytes or (path.stat().st_size if path else 0))
    total = weights + (cache or 0) + BUFFER_BYTES
    vram, ram = vram_total(), ram_total()
    if vram and total <= vram - VRAM_RESERVED:
        fit = "gpu"
    elif total <= max(ram - RAM_RESERVED, 0) + vram:
        fit = "ram"
    else:
        fit = "too_big"
    return {
        "model": model_key, "context_length": tokens,
        "weights_bytes": weights, "cache_bytes": cache, "buffer_bytes": BUFFER_BYTES,
        "total_bytes": total, "vram_total_bytes": vram, "ram_total_bytes": ram,
        "fit": fit, "exact_context": cache is not None,
    }
