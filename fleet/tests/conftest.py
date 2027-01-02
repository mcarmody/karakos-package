"""Shared fixtures. council() records outbound briefs in a state file so a byte-identical
brief to the same seat inside 10 minutes is skipped; point it at a per-test temp file so
tests neither read nor write the real state/council-brief-dedupe.json."""
import os
import tempfile

import pytest

# bin/herald-relay.py reads HERALD_RELAY_LOG_FILE at import time. Set it before any test
# imports the module so log() never appends fake crash tracebacks to the production log.
_RELAY_LOG_DIR = tempfile.mkdtemp(prefix="herald-relay-test-")
os.environ["HERALD_RELAY_LOG_FILE"] = os.path.join(_RELAY_LOG_DIR, "herald-relay.log")


@pytest.fixture(autouse=True)
def _council_dedupe_state(tmp_path, monkeypatch):
    monkeypatch.setenv("COUNCIL_DEDUPE_PATH", str(tmp_path / "council-brief-dedupe.json"))


@pytest.fixture(autouse=True)
def _lembas_log_isolated(tmp_path, monkeypatch):
    # lembas.log_decision() appends to logs/lembas.jsonl unless LEMBAS_LOG_FILE is set. Tests that
    # mock lembas_check but not log_decision (test_build_queue_lembas.py) wrote fake host "h"
    # decisions into the production log (9 lines on 2026-11-29). A test that wants its own path
    # still sets LEMBAS_LOG_FILE itself; this only replaces the production default.
    monkeypatch.setenv("LEMBAS_LOG_FILE", str(tmp_path / "lembas.jsonl"))


@pytest.fixture(autouse=True)
def _trips_place_lookup_off(monkeypatch):
    monkeypatch.setenv("TRIPS_PLACE_LOOKUP", "off")


@pytest.fixture(autouse=True)
def _no_inherited_session_key(monkeypatch):
    """Clear KARAKOS_SHARD: a build_queue add under it reads that session's checklist card and, with
    none, lists the test's row in state/checklist-orphans/."""
    monkeypatch.delenv("KARAKOS_SHARD", raising=False)
