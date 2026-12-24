"""Compatibility shim (ANDURIL consolidation, 2026-09-30): the shared
catch-up-lookback constant now lives in bin/lib/relay_config.py. Same value,
same name. Remove once no caller imports `chat_lookback_config`
(lib/herald/discord_adapter.py imports it today)."""
import sys
from pathlib import Path

_BIN_LIB = str(Path(__file__).resolve().parent.parent / "bin" / "lib")
if _BIN_LIB not in sys.path:
    sys.path.insert(0, _BIN_LIB)

from relay_config import LOOKBACK_MAX_LINES  # noqa: E402,F401
