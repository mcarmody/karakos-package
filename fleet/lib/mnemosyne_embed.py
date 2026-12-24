#!/usr/bin/env python3
"""Compatibility shim: the contents moved to lib/embeddings.py (ANDURIL
consolidation, 2026-09-30). Same objects, so `get_embedding_model._model`
and every other attribute behave exactly as before. Remove once no caller
imports `mnemosyne_embed` (bin/mnemosyne-*.py, westmarch-*, graph_vectors)."""

try:  # package import (`import lib.mnemosyne_embed`) or bare (lib/ on sys.path)
    from .embeddings import (  # noqa: F401
        EMBEDDING_DIM,
        EMBEDDING_MODEL,
        _default_log,
        cosine_similarity,
        embed_texts,
        get_embedding_model,
        model_cache_dir,
        post_discord,
    )
except ImportError:
    from embeddings import (  # noqa: F401
        EMBEDDING_DIM,
        EMBEDDING_MODEL,
        _default_log,
        cosine_similarity,
        embed_texts,
        get_embedding_model,
        model_cache_dir,
        post_discord,
    )
