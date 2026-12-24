#!/usr/bin/env python3
"""
On-demand lifecycle guard for local Ollama classification calls against the
desktop GPU.

Design: specs/2026-08-25-ollama-ondemand-lifecycle.md. The goal is to bring a
model up when a classification task needs it and free it afterwards, instead of
keeping it loaded persistently.

Scope is model lifecycle only, NOT the Ollama service: the Ollama server
process itself is cheap and always-on when idle, so no start/stop is needed there.
The real cost is a LOADED MODEL's VRAM. Ollama already lazy-loads on first
request; what's missing is (a) a real GPU-headroom check before asking for
a load — spam_classify.py's _desktop_guard() only sees OTHER OLLAMA MODELS
via /api/ps, blind to anything not run through Ollama, and
(b) an explicit unload right after a batch finishes instead of riding out
keep_alive's timeout.

Usage (once wired into a caller — e.g. email-query-v2.py, for example):

    from lib.ollama_gpu_guard import gpu_headroom_ok, release_model

    if gpu_headroom_ok(required_gib=MODEL_VRAM_GIB):
        for email in batch:
            call_ollama(...)   # normal Ollama call, keep_alive as needed
        release_model(MODEL_NAME)   # hand the VRAM back now, not in 5 min
    else:
        # fall back to Herald/Claude, same fail-open pattern spam_classify.py uses
        ...
"""
import json
import os
import subprocess
import urllib.request
from pathlib import Path

import sys as _sys
_LIB = str(Path(os.path.abspath(__file__)).parent)
if _LIB not in _sys.path:  # package-style imports (from lib.x import ...) lack lib/ on sys.path
    _sys.path.insert(0, _LIB)
import hosts as _hosts  # noqa: E402

SSH_HOST = "desktop"
OLLAMA_URL = f"http://{_hosts.windows_host_ip()}:11434"
SSH_TIMEOUT = 15

# Measured 2026-08-25: qwen3:32b resident = 21.4 GiB on a 24 GiB card (89%).
# Require this much free, not just "some" free, before requesting a load.
DEFAULT_SAFETY_MARGIN_GIB = 0.6  # headroom above the model's own footprint


def free_vram_gib(timeout=SSH_TIMEOUT):
    """Real free VRAM on the desktop GPU, read directly via nvidia-smi over
    SSH — NOT Ollama's own /api/ps, which only accounts for Ollama-served
    models and is blind to Chatterbox-class standing processes, whisper,
    image/music-gen, or anything else holding VRAM outside Ollama.

    Returns free GiB (float), or None if the desktop/SSH/nvidia-smi is
    unreachable — callers should treat None as "cannot confirm headroom,
    fail open to the fallback classifier" per spam_classify.py's existing
    fail-safe philosophy (losing a real classification to a cautious skip
    is cheap; contending for VRAM with something else on the desktop and
    OOM-crashing it is not).
    """
    try:
        r = subprocess.run(
            ["ssh", "-o", f"ConnectTimeout={min(timeout, 10)}",
             "-o", "BatchMode=yes", SSH_HOST,
             "nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=timeout,
        )
        if r.returncode != 0:
            return None
        mib = float(r.stdout.strip().splitlines()[0])
        return mib / 1024.0
    except Exception:
        return None


def gpu_headroom_ok(required_gib, safety_margin_gib=DEFAULT_SAFETY_MARGIN_GIB,
                     timeout=SSH_TIMEOUT):
    """True only if there is real, currently-measured free VRAM for
    `required_gib` (a model's known footprint) plus a safety margin.
    False (fail closed to the caller's fallback path) on any doubt,
    including an unreachable desktop."""
    free = free_vram_gib(timeout=timeout)
    if free is None:
        return False
    return free >= (required_gib + safety_margin_gib)


def release_model(model, timeout=SSH_TIMEOUT):
    """Explicitly unload a resident Ollama model NOW, instead of waiting
    out its keep_alive timer. Ollama treats keep_alive: 0 on any request
    (including a near-empty prompt) as "unload after this call." Call this
    once, right after the last item in a classification batch.

    Best-effort — a failure here just means the model rides out its normal
    keep_alive instead of releasing early; not worth raising over."""
    payload = json.dumps({
        "model": model,
        "prompt": " ",
        "stream": False,
        "keep_alive": 0,
        "options": {"num_predict": 1},
    }).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/generate", data=payload,
                                  headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            pass
        return True
    except Exception:
        return False


if __name__ == "__main__":
    import sys
    free = free_vram_gib()
    if free is None:
        print("desktop/nvidia-smi unreachable", file=sys.stderr)
        sys.exit(1)
    print(f"free VRAM: {free:.2f} GiB")
    for gib in (21.4,):
        print(f"headroom OK for {gib} GiB model: {gpu_headroom_ok(gib)}")
