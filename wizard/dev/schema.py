"""Schema for the browser mock server: loaded directly from lib/settings_schema.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
import settings_schema as _schema  # noqa: E402

SECTIONS = _schema.as_json()["sections"]
