"""Check that docs/SETTINGS.md matches lib/settings_schema.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN_PATH = ROOT / "bin" / "gen-settings-doc.py"
DOC_PATH = ROOT / "docs" / "SETTINGS.md"


def _load_generator():
    spec = importlib.util.spec_from_file_location("gen_settings_doc", GEN_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_settings_doc_is_up_to_date():
    mod = _load_generator()
    expected = mod.render_settings_doc()
    assert DOC_PATH.exists(), "docs/SETTINGS.md is missing; run python3 bin/gen-settings-doc.py"
    actual = DOC_PATH.read_text(encoding="utf-8")
    assert actual == expected, (
        "docs/SETTINGS.md is out of date with lib/settings_schema.py; "
        "run python3 bin/gen-settings-doc.py"
    )
