#!/usr/bin/env python3
"""Desktop-side cross-encoder rerank server for RIVENDELL fact-first recall
(specs/2026-09-24-rivendell-fact-first-recall.md step 1;
skills/knowledge-graph/scripts/graph_rerank.py's "http" backend).

Runs on the desktop, bound to loopback only: a small FastAPI/uvicorn server,
model loaded once at process start (synchronous, with a warmup call so the first
real request doesn't pay CUDA kernel-compile cost), GPU inference serialized
behind a lock.

A host that cannot reach the desktop's loopback directly needs a reverse tunnel
to this port. graph_rerank.py's "http" backend is on by default everywhere
(RIVENDELL_RERANK=0 is a kill switch, not a per-host opt-in), so a client makes
connection attempts to it, bounded by RIVENDELL_RERANK_TIMEOUT_S per call and,
on failure, throttled to one attempt per RIVENDELL_RERANK_NEGATIVE_CACHE_S
(default 30s) by graph_rerank.py's negative cache, so a down tunnel does not
cost a connection attempt on every recall.

Endpoints:
    POST /rerank  {"query": str, "docs": [str, ...]} ->
                  {"scores": [float, ...], "model": "BAAI/bge-reranker-v2-m3"}
                  (scores aligned 1:1 with `docs`, higher = more relevant)
                  400 on a missing/empty query or docs list.
    GET  /health  -> {"status": "ok"|"error", "model": ..., "device": ...,
                       "loaded": bool, "load_error": str|None,
                       "load_ms": float|None, "warmup_ms": float|None}

Runs under the same shared venv as desktop_embed.py / desktop_tts.py,
~/.karakos/venvs/chatterbox (Python 3.11, torch 2.6.0+cu124, transformers,
fastapi/uvicorn already present) — reused deliberately rather than
provisioning a fresh venv: torch's CUDA wheel alone is multi-GB, chatterbox
already carries every dependency this needs (torch, transformers,
sentencepiece, fastapi, uvicorn, starlette), and it's the exact same
"desktop GPU hop for a small model the Pi can't run" role
mirrormere-desktop-embed.service already fills. Never the system or
workspace Python.

Model cache: fastembed/transformers default (~/.cache/huggingface), same
as chatterbox's other model hops — no override needed, it's already under
~/.cache as required.
"""

from __future__ import annotations

import os
import sys
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

PORT = int(os.environ.get("RRR_PORT", "8931"))
# Keep this bound to loopback. Widening RRR_BIND needs auth added first, not
# just a firewall rule.
BIND = os.environ.get("RRR_BIND", "127.0.0.1")

MODEL_ID = os.environ.get("RRR_MODEL", "BAAI/bge-reranker-v2-m3")
DEVICE = os.environ.get("RRR_DEVICE", "cuda:0")
MAX_DOCS = int(os.environ.get("RRR_MAX_DOCS", "200"))  # generous; graph_rerank sends 30

_model = None
_tokenizer = None
_model_lock = threading.Lock()
_load_error: str | None = None
_load_ms: float | None = None
_warmup_ms: float | None = None
_active_device: str | None = None


def _load_model() -> None:
    """Loads the reranker once and runs a warmup score, mirroring
    desktop_embed.py's _load_model(): sets _load_error instead of raising,
    so a bad venv or missing GPU produces a 503 from /health and /rerank
    rather than crashing the process on import."""
    global _model, _tokenizer, _load_error, _load_ms, _warmup_ms, _active_device
    try:
        import torch  # noqa: E402 - deliberately lazy, same reason as desktop_embed.py
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
    except Exception as exc:  # pragma: no cover - only hit with a bad venv
        _load_error = f"torch/transformers not importable: {exc}"
        print(f"[rivendell-rerank] {_load_error}", file=sys.stderr, flush=True)
        return

    device = DEVICE if (not DEVICE.startswith("cuda") or torch.cuda.is_available()) else "cpu"
    if device != DEVICE:
        print("[rivendell-rerank] CUDA not available, falling back to cpu", flush=True)
    _active_device = device
    dtype = torch.float16 if device.startswith("cuda") else torch.float32

    try:
        t0 = time.time()
        tok = AutoTokenizer.from_pretrained(MODEL_ID)
        model = AutoModelForSequenceClassification.from_pretrained(MODEL_ID, dtype=dtype).to(device)
        model.eval()
        _load_ms = (time.time() - t0) * 1000
        print(f"[rivendell-rerank] loaded {MODEL_ID} on {device} in {_load_ms:.0f}ms", flush=True)

        t0 = time.time()
        with _model_lock, torch.no_grad():
            inputs = tok([["warmup query", "warmup document"]], return_tensors="pt").to(device)
            model(**inputs, return_dict=True)
        _warmup_ms = (time.time() - t0) * 1000
        print(f"[rivendell-rerank] warmup score in {_warmup_ms:.0f}ms", flush=True)
        _model, _tokenizer = model, tok
    except Exception as exc:
        _load_error = f"model load/warmup failed: {exc}"
        print(f"[rivendell-rerank] {_load_error}", file=sys.stderr, flush=True)


def _score_sync(query: str, docs: list[str]) -> list[float]:
    import torch

    if _model is None or _tokenizer is None:
        raise RuntimeError(_load_error or "model not loaded")

    pairs = [[query, d] for d in docs]
    t0 = time.time()
    with _model_lock, torch.no_grad():
        inputs = _tokenizer(pairs, padding=True, truncation=True, max_length=512,
                            return_tensors="pt").to(_active_device or DEVICE)
        logits = _model(**inputs, return_dict=True).logits.view(-1).float()
    ms = (time.time() - t0) * 1000
    print(f"[rivendell-rerank] /rerank ok in {ms:.0f}ms, {len(docs)} docs", flush=True)
    return logits.cpu().tolist()


app = FastAPI()


@app.get("/health")
async def health():
    ok = _model is not None
    return JSONResponse(
        {
            "status": "ok" if ok else "error",
            "model": MODEL_ID,
            "device": _active_device or DEVICE,
            "loaded": ok,
            "load_error": _load_error,
            "load_ms": _load_ms,
            "warmup_ms": _warmup_ms,
        },
        status_code=200 if ok else 503,
    )


@app.post("/rerank")
async def rerank(request: Request):
    from starlette.concurrency import run_in_threadpool

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "invalid JSON body"}, status_code=400)

    query = body.get("query")
    docs = body.get("docs")
    if not query or not isinstance(query, str):
        return JSONResponse({"error": "missing/empty 'query'"}, status_code=400)
    if not docs or not isinstance(docs, list) or not all(isinstance(d, str) for d in docs):
        return JSONResponse({"error": "missing/empty 'docs' (list of str)"}, status_code=400)
    if len(docs) > MAX_DOCS:
        return JSONResponse({"error": f"too many docs (>{MAX_DOCS})"}, status_code=400)

    if _model is None:
        return JSONResponse({"error": _load_error or "model not loaded"}, status_code=503)
    try:
        scores = await run_in_threadpool(_score_sync, query, docs)
    except Exception as exc:
        return JSONResponse({"error": f"rerank failed: {exc}"}, status_code=500)
    return JSONResponse({"scores": scores, "model": MODEL_ID}, status_code=200)


def main():
    import uvicorn

    _load_model()
    print(f"[rivendell-rerank] listening on {BIND}:{PORT}", flush=True)
    uvicorn.run(app, host=BIND, port=PORT, workers=1, log_level="warning")


if __name__ == "__main__":
    main()
