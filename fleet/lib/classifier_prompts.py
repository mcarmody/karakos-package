"""Loader for classifier prompt text (classifiers/<caller>/<name>).

Every MÁHANAXAR caller keeps its question, option list and layer prompts as files under
classifiers/, not inline. See classifiers/README.md. A missing file raises; there is no
silent fallback to empty text.
"""
from __future__ import annotations

import os
from pathlib import Path

_LIB_ROOT = Path(os.path.abspath(__file__)).parent.parent


def classifiers_dir() -> Path:
    """Resolved per call so AMOS_WORKSPACE set after import (tests) is honoured."""
    return Path(os.environ.get("AMOS_WORKSPACE") or _LIB_ROOT) / "classifiers"


def load(caller: str, name: str) -> str:
    """Exact text of classifiers/<caller>/<name>. Raises FileNotFoundError if absent."""
    path = classifiers_dir() / caller / name
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FileNotFoundError(f"classifier prompt file missing: {path}") from None


def load_options(caller: str, name: str = "options.yaml") -> dict:
    """The option list (key -> description, order preserved) from a YAML file."""
    import yaml
    data = yaml.safe_load(load(caller, name))
    if not isinstance(data, dict) or not data:
        raise ValueError(f"classifier options file is empty or not a mapping: "
                         f"{classifiers_dir() / caller / name}")
    return {str(k): str(v) for k, v in data.items()}
