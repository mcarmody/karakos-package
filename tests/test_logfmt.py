"""Log times carry their UTC offset (lib/logfmt.py)."""
import logging
import re
import time

import pytest

from conftest import PACKAGE_ROOT
from lib.logfmt import OffsetFormatter


@pytest.mark.parametrize("tz,offset,clock", [("UTC", "+0000", "22:13:20"), ("Asia/Kolkata", "+0530", "03:43:20")])
def test_offset_follows_the_machine(monkeypatch, tz, offset, clock):
    monkeypatch.setenv("TZ", tz)
    time.tzset()
    try:
        rec = logging.LogRecord("x", logging.INFO, "f", 1, "hello", None, None)
        rec.created, rec.msecs = 1_700_000_000.007, 7.0
        line = OffsetFormatter("%(asctime)s [%(levelname)s] %(message)s").format(rec)
    finally:
        monkeypatch.undo()
        time.tzset()
    assert re.fullmatch(r"2023-11-1[45] " + clock + r",007 " + re.escape(offset) + r" \[INFO\] hello", line)


@pytest.mark.parametrize("name", ["agent-server", "relay", "scheduler", "health-monitor", "purge-data"])
def test_every_log_writer_uses_it(name):
    src = (PACKAGE_ROOT / "bin" / f"{name}.py").read_text()
    assert "OffsetFormatter(" in src and "logging.Formatter(" not in src
