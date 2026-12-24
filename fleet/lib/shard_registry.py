"""HELCARAXË shard registry seam: one reader for data/shards.json.

registry_path(): KARAKOS_SHARDS_FILE when set and non-blank, else
paths.data() / "shards.json".

load(path=None): the file parsed as a JSON object. path, when given, is the file
read (a caller that holds an explicit registry path); otherwise registry_path().
A missing file returns {} (neutral fallback, so a public checkout without a
registry still imports). A file that exists but is not a JSON object raises
ValueError naming the path, so a broken registry never looks like an empty one.

shards(): the shard-name -> entry map. data/shards.schema.json requires a
top-level "shards" object, so the declared shape is
    {"shards": {"<name>": {...entry...}}, "terminal_only_channels": [...], ...}
A document without a "shards" key is taken as the bare name -> entry map and
returned whole.

get(name, default=None): one shard's entry, or default.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402


def registry_path() -> Path:
    v = os.environ.get("KARAKOS_SHARDS_FILE", "").strip()
    if v:
        return Path(v).expanduser()
    return _paths.data() / "shards.json"


def load(path=None) -> dict:
    p = Path(path).expanduser() if path is not None else registry_path()
    if not p.exists():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ValueError(f"shard registry {p} is not readable JSON: {e}") from e
    if not isinstance(doc, dict):
        raise ValueError(f"shard registry {p} must hold a JSON object, not {type(doc).__name__}")
    return doc


def shards() -> dict:
    doc = load()
    return doc.get("shards", doc)


def get(name: str, default=None):
    return shards().get(name, default)
