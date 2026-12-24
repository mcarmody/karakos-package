#!/usr/bin/env python3
"""
Shared embedding module for Karakos agents (single home for fastembed).

Two families live here, kept distinct on purpose:

  * embed_text / warm_model: thread-safe lazy loader for in-process callers
    (claude-agent-server memory-context builder, amos-tools-server). Raises if
    fastembed is unavailable.
  * get_embedding_model / embed_texts / post_discord: the Mnemosyne-script
    helpers (bin/mnemosyne-capture, -consolidate, -dedup, ...), formerly
    lib/mnemosyne_embed.py. Each caller passes its own `log` callable so log
    lines keep their existing script prefix; failures return None / [].

lib/mnemosyne_embed.py remains as a re-export shim (ANDURIL consolidation,
2026-09-30); the Pi's nightly Mnemosyne jobs still import that name.
"""

import json
import threading

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384

_model = None
_model_lock = threading.Lock()


def embed_text(text: str):
    """Embed text using fastembed. Thread-safe lazy initialization."""
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:  # double-checked locking
                from fastembed import TextEmbedding
                # Never fastembed's /tmp default: see model_cache_dir.
                _model = TextEmbedding(EMBEDDING_MODEL, cache_dir=model_cache_dir())
    import numpy as np
    return list(_model.embed([text]))[0].astype(np.float32)


def warm_model():
    """Pre-load the embedding model. Call during server initialization."""
    embed_text("warmup")


def cosine_similarity(a, b):
    """Cosine similarity between two vectors."""
    import numpy as np
    dot = np.dot(a, b)
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    return float(dot / norm) if norm > 0 else 0.0


def _default_log(msg: str, level: str = "INFO"):
    import sys
    from datetime import datetime
    ts = datetime.now().isoformat()
    print(f"[{ts}] {level}: mnemosyne_embed: {msg}", file=sys.stderr, flush=True)


def model_cache_dir() -> str:
    """Where fastembed keeps the model files: $FASTEMBED_CACHE_PATH, else
    ~/.cache/fastembed.

    Not fastembed's default (<tmpdir>/fastembed_cache). /tmp is a tmpfs on
    the Pi and is aged out by systemd-tmpfiles; from 2026-09-21 the Pi held a
    half-downloaded snapshot there (model_optimized.onnx missing, its blob
    `.incomplete`), fastembed never re-fetched it, and every fact
    consolidated since was stored with no embedding, silently.
    """
    import os
    return os.environ.get("FASTEMBED_CACHE_PATH") or os.path.join(
        os.path.expanduser("~"), ".cache", "fastembed")


def get_embedding_model(log=_default_log, model_name: str = EMBEDDING_MODEL):
    """Lazy-load the fastembed model. Returns None if unavailable.

    The model is cached on the function object, so the (slow) load happens
    once per process no matter how many callers ask for it.
    """
    if not hasattr(get_embedding_model, "_model"):
        try:
            from fastembed import TextEmbedding
            get_embedding_model._model = TextEmbedding(model_name, cache_dir=model_cache_dir())
            log("Loaded embedding model")
        except Exception as e:
            log(f"Failed to load embedding model: {e}", "WARN")
            get_embedding_model._model = None
    return get_embedding_model._model


def embed_texts(texts, log=_default_log):
    """Embed a list of texts. Returns list of float32 numpy arrays, or [] on failure."""
    model = get_embedding_model(log)
    if model is None or not texts:
        return []
    import numpy as np
    try:
        return [emb.astype(np.float32) for emb in model.embed(texts)]
    except Exception as e:
        log(f"Embedding generation failed: {e}", "WARN")
        return []


def post_discord(webhook_url: str, msg: str, log=_default_log):
    """Post a message to a Discord webhook. No-op when webhook_url is unset."""
    if not webhook_url:
        return
    try:
        import urllib.request
        from discord_flags import with_suppress_embeds
        data = json.dumps(with_suppress_embeds({"content": msg})).encode()
        req = urllib.request.Request(
            webhook_url,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        log(f"Discord webhook failed: {e}", "WARN")
