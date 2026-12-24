#!/usr/bin/env python3
"""Compatibility shim (ANDURIL consolidation, 2026-09-30): the skill-dependency
parity sweep now lives in bin/shard-parity-audit.py as its `sweep` mode.
Same flags (--out FILE, --diff A B), same JSON, same exit codes.
Referenced by projects/hephaestus/README.md and the Telchar harness spec."""
import os
import sys
from pathlib import Path

_AUDIT = Path(os.path.abspath(__file__)).parent / "shard-parity-audit.py"
os.execv(sys.executable, [sys.executable, str(_AUDIT), "sweep", *sys.argv[1:]])
