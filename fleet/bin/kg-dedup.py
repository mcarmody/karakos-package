#!/usr/bin/env python3
"""Compatibility shim (ANDURIL consolidation, 2026-09-30): case-variant entity
dedup now lives in bin/graph-hygiene.py as its `case-dedup` mode. Same flags
(--apply, --cross-namespace, --db), same output, same exit codes.
Referenced by skills/knowledge-graph/SKILL.md."""
import os
import sys
from pathlib import Path

_HYGIENE = Path(os.path.abspath(__file__)).parent / "graph-hygiene.py"
os.execv(sys.executable, [sys.executable, str(_HYGIENE), "case-dedup", *sys.argv[1:]])
