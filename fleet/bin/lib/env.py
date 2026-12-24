"""env.py — the one reader for the workspace .env file.

Nine scripts each carried their own hand-rolled loader (karakos review
2026-09-23, A17), and they disagreed: some stripped quotes and some kept them,
so a quoted value like VERCEL_TOKEN="..." reached half the callers with the
quote characters still attached. This is the shared version.

Rules, all deliberate:
  - KEY=VALUE per line; blank lines and lines starting with `#` are skipped;
    an optional leading `export ` is accepted.
  - Values are RAW. No shell expansion of any kind: `$`, backticks and `\\`
    are literal. A value can contain `$`, and `source .env` in a shell
    mangles it, which is exactly why this file does not.
  - Exactly one matching pair of surrounding quotes ('...' or "...") is
    removed. Nothing else is unquoted or unescaped.
  - No inline-comment stripping: `#` inside a value is part of the value.
  - Only the first `=` splits, so values may contain `=`.
  - load_env() never overrides a variable already in the environment.

Import from a bin/ script (bin/lib is usually already on sys.path there):

    sys.path.insert(0, str(WORKSPACE / "bin" / "lib"))
    from env import load_env

From a long-lived process that must not put bin/lib on sys.path (its module
names are generic, and the workspace root has its own `lib` package), load it
by file path instead:

    spec = importlib.util.spec_from_file_location(
        "karakos_env", WORKSPACE / "bin" / "lib" / "env.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import MutableMapping, Optional

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent.parent
# Appended, not inserted: this module is imported by scripts whose own
# bin/lib and lib/ modules must keep precedence over the workspace lib/.
_LIB_DIR = str(WORKSPACE / "lib")
if _LIB_DIR not in sys.path:
    sys.path.append(_LIB_DIR)
import paths as _paths  # noqa: E402
DEFAULT_ENV_FILE = _paths.home() / ".env"


def parse_env_text(text: str) -> dict[str, str]:
    """Parse .env-format text into a dict. Pure; never touches os.environ."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if not key:
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        out[key] = val
    return out


def read_env(path: Optional[os.PathLike] = None) -> dict[str, str]:
    """Return the .env file's values as a dict ({} if it cannot be read)."""
    p = Path(path) if path is not None else DEFAULT_ENV_FILE
    try:
        return parse_env_text(p.read_text())
    except (OSError, UnicodeDecodeError):
        return {}


def load_env(path: Optional[os.PathLike] = None,
             environ: Optional[MutableMapping[str, str]] = None) -> dict[str, str]:
    """Copy .env values into `environ` (default os.environ) for keys not
    already set there. Returns the parsed dict."""
    env = read_env(path)
    target = os.environ if environ is None else environ
    for k, v in env.items():
        if k not in target:
            target[k] = v
    return env
