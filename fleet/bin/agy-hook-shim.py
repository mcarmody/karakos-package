#!/usr/bin/env python3
"""agy-hook-shim.py — the one command every karakos-guards entry in agy's hooks.json calls."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from agy_hook_shim import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
