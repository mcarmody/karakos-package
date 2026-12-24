"""Unit tests for bin/stale-bounce-check.py — previously untested (431 lines,
no test file, found during the 2026-08-25 overnight code-quality pass).

Covers the pure/patchable core: bounce-language matching, service-hint
inference, and the stale/genuine/unverifiable verdict logic in analyze().
Subprocess calls (git, systemctl, ps) are monkeypatched out — this is not an
integration test of the real host.
"""

import importlib.util
import os
import pathlib
import sys

REPO = pathlib.Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(REPO / "bin"))
sys.path.insert(0, str(REPO / "bin" / "lib"))

_spec = importlib.util.spec_from_file_location("sbc", REPO / "bin" / "stale-bounce-check.py")
sbc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sbc)


def _task(id_, status, title, items_text=()):
    return {
        "id": id_,
        "status": status,
        "title": title,
        "file": "Agent Infrastructure.md",
        "items": [{"text": t} for t in items_text],
    }


def _svc(running=True, started=1000):
    return {"unit": "amos-pty-supervisor", "running": running, "started": started,
            "started_human": "x", "scope": "system", "pid": 1, "both_scopes": False}


# --- BOUNCE_RX / task_blob ---------------------------------------------------

def test_bounce_regex_matches_expected_phrasing():
    for phrase in ["needs a bounce", "waiting on the stack restart",
                    "supervisor needs a restart", "redeploy pending"]:
        assert sbc.BOUNCE_RX.search(phrase), phrase


def test_bounce_regex_does_not_match_unrelated_text():
    assert not sbc.BOUNCE_RX.search("verify economics timing after the perf fix")


def test_task_blob_joins_title_and_items():
    task = _task("abc", "blocked", "Title here", ["item one", "item two"])
    blob = sbc.task_blob(task)
    assert "Title here" in blob and "item one" in blob and "item two" in blob


# --- target_services ---------------------------------------------------------

def test_target_services_picks_most_specific_hint():
    hits, inferred = sbc.target_services("amos-pty-supervisor needs a bounce")
    assert hits == ["amos-pty-supervisor"]
    assert inferred is False


def test_target_services_falls_back_to_defaults_when_unnamed():
    hits, inferred = sbc.target_services("waiting on the stack to bounce")
    assert hits == list(sbc.DEFAULT_SERVICES)
    assert inferred is True


def test_target_services_voice_relay_not_swallowed_by_relay_hint():
    hits, _ = sbc.target_services("voice relay needs a restart")
    assert hits == ["amos-voice-relay"]


# --- analyze(): verdict logic -------------------------------------------------

def _run_analyze(monkeypatch, blob, commit_ct, svc_running, svc_started):
    monkeypatch.setattr(sbc, "commit_time", lambda sha: commit_ct)
    monkeypatch.setattr(sbc, "commit_subject", lambda sha: "abc1234 fake commit")
    monkeypatch.setattr(sbc, "service_start", lambda unit: _svc(svc_running, svc_started))
    task = _task("t1", "blocked", "blocked on abc1234de needing a bounce")
    return sbc.analyze([task], {})


def test_analyze_stale_when_commit_predates_process_start(monkeypatch):
    findings = _run_analyze(monkeypatch, "", commit_ct=100, svc_running=True, svc_started=500)
    assert len(findings) == 1
    assert findings[0]["verdict"] == "stale"


def test_analyze_genuine_when_commit_postdates_process_start(monkeypatch):
    findings = _run_analyze(monkeypatch, "", commit_ct=900, svc_running=True, svc_started=500)
    assert findings[0]["verdict"] == "genuine"


def test_analyze_unverifiable_when_service_not_running(monkeypatch):
    findings = _run_analyze(monkeypatch, "", commit_ct=100, svc_running=False, svc_started=500)
    assert findings[0]["verdict"] == "unverifiable"
    assert "not running" in findings[0]["reason"]


def test_analyze_unverifiable_when_no_sha_in_text(monkeypatch):
    monkeypatch.setattr(sbc, "service_start", lambda unit: _svc(True, 500))
    task = _task("t2", "blocked", "waiting on a bounce, no commit named")
    findings = sbc.analyze([task], {})
    assert findings[0]["verdict"] == "unverifiable"
    assert findings[0]["reason"] == "no commit SHA in blocker text"


def test_analyze_skips_tasks_outside_scanned_statuses(monkeypatch):
    task = _task("t3", "done", "needs a bounce abc1234de")
    assert sbc.analyze([task], {}) == []


def test_analyze_skips_tasks_with_no_bounce_language(monkeypatch):
    task = _task("t4", "blocked", "some unrelated blocker abc1234de")
    assert sbc.analyze([task], {}) == []
