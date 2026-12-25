"""The real checkout: every core/ link and old-path link is in place (HELCARAXE P2-new-file-links).

Runs bin/core-move.py --check-links at the repo root. Old-path link: tests/test_core_links_repo.py.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_repo_links_complete():
    root = Path(os.path.abspath(__file__)).parents[1]  # tests/ or core/tests/
    if root.name == "core" and (root.parent / ".git").exists():
        root = root.parent  # core/config no longer links to config/ (HELCARAXE-D2c)
    if not (root / "core").is_dir():
        pytest.skip("no core/ directory in this checkout")
    res = subprocess.run([sys.executable, "bin/core-move.py", "--check-links"],
                         cwd=root, capture_output=True, text=True)
    assert res.returncode == 0, f"--check-links exit {res.returncode}\n{res.stdout}{res.stderr}"
