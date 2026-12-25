"""bin/karakos-log.sh and its four legacy shims (log-action, log-heartbeat,
log-interaction, heartbeat-log). Runs in a throwaway HOME: no live logs touched.
The expected formats are what the pre-consolidation scripts wrote (verified by
a side-by-side run of old vs new on 2026-09-30)."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

BIN = Path(os.path.abspath(__file__)).parents[1] / "bin"
TS = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


@pytest.fixture()
def home(tmp_path):
    ws = tmp_path / ".karakos" / "workspace"
    (ws / "bin" / "lib").mkdir(parents=True)
    for n in ("karakos-log.sh", "log-action.sh", "log-heartbeat.sh",
              "log-interaction.sh", "heartbeat-log.sh"):
        shutil.copy(BIN / n, ws / "bin" / n)  # shims resolve karakos-log.sh next to themselves
    shutil.copy(BIN / "lib" / "paths.sh", ws / "bin" / "lib" / "paths.sh")  # the seam every script sources
    return tmp_path


def run(home, script, *args):
    ws = home / ".karakos" / "workspace"
    env = {**os.environ, "HOME": str(home), "KARAKOS_HOME": str(ws), "KARAKOS_CORE": str(ws)}
    return subprocess.run([str(home / ".karakos" / "workspace" / "bin" / script), *args],
                          env=env, capture_output=True, text=True, timeout=60)


def test_action_format(home):
    assert run(home, "log-action.sh", "HEARTBEAT_START", "a=1", "b=x y").returncode == 0
    assert run(home, "log-action.sh").returncode == 0
    lines = (home / ".karakos/agents/main/audit.log").read_text().splitlines()
    assert re.fullmatch(TS + r" HEARTBEAT_START a=1 b=x y", lines[0])
    assert re.fullmatch(TS + r" UNKNOWN ", lines[1])


def test_heartbeat_entry_is_valid_json_with_escapes(home):
    r = run(home, "log-heartbeat.sh", "inbox,tasks", 'note "q" \\ back, two')
    assert r.stdout == "\u2713 Logged heartbeat: inbox,tasks\n"
    entry = json.loads((home / ".karakos/workspace/observations/heartbeat-log.jsonl").read_text())
    assert entry["type"] == "heartbeat" and entry["checked"] == ["inbox", "tasks"]
    assert entry["actions"] == ['note "q" \\ back', " two"]
    assert set(entry) == {"timestamp", "type", "checked", "actions", "dayOfWeek", "timeOfDay"}


def test_interaction_forms(home):
    (home / ".karakos/workspace/observations").mkdir()  # as before, this logger does not create it
    assert run(home, "log-interaction.sh").stdout == ""
    r = run(home, "log-interaction.sh", "typ", 'he said "hi" \\n', "resp")
    assert r.stdout == "Logged interaction: typ\n"
    a, b = [json.loads(x) for x in
            (home / ".karakos/workspace/observations/interactions.jsonl").read_text().splitlines()]
    assert a["interaction_type"] == "session_end" and a["note"] == "Session completed"
    assert b == {"timestamp": b["timestamp"], "session": "main", "interaction_type": "typ",
                 "user_message": 'he said "hi" \\n', "my_response": "resp"}


def test_heartbeat_end_writes_all_three(home):
    r = run(home, "heartbeat-log.sh", "a note")
    assert r.returncode == 0
    assert "Logged heartbeat: taskboard" in r.stdout and "Logged interaction: heartbeat" in r.stdout
    hb = json.loads((home / ".karakos/workspace/observations/heartbeat-log.jsonl").read_text())
    assert hb["checked"] == ["taskboard"]
    assert any(x.startswith("note=a note") for x in hb["actions"]) or "note=a note" in ",".join(hb["actions"])
    assert hb["actions"][-1] == "tonight_queue=skipped"
    assert "HEARTBEAT_END" in (home / ".karakos/agents/main/audit.log").read_text()


def _note(home):
    hb = json.loads((home / ".karakos/workspace/observations/heartbeat-log.jsonl").read_text().splitlines()[-1])
    return ",".join(hb["actions"])


def test_heartbeat_end_note_from_stdin(home):
    ws = home / ".karakos" / "workspace"
    env = {**os.environ, "HOME": str(home), "KARAKOS_HOME": str(ws), "KARAKOS_CORE": str(ws)}
    r = subprocess.run([str(ws / "bin" / "heartbeat-log.sh"), "--stdin"], env=env,
                       input="fixed the `--render` flag's $HOME\nsecond line\n",
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "note=fixed the `--render` flag's $HOME second line" in _note(home)


def test_heartbeat_end_note_from_file(home, tmp_path):
    f = tmp_path / "note.md"
    f.write_text("closed the ask\n")
    r = run(home, "heartbeat-log.sh", "--file", str(f))
    assert r.returncode == 0, r.stderr
    assert "note=closed the ask" in _note(home)
    assert "--file" not in _note(home)


def test_heartbeat_end_missing_file_fails(home, tmp_path):
    r = run(home, "heartbeat-log.sh", "--file", str(tmp_path / "nope.md"))
    assert r.returncode != 0 and "not readable" in r.stderr


def test_heartbeat_end_bare_call_does_not_read_stdin(home):
    ws = home / ".karakos" / "workspace"
    env = {**os.environ, "HOME": str(home), "KARAKOS_HOME": str(ws), "KARAKOS_CORE": str(ws)}
    r = subprocess.run([str(ws / "bin" / "heartbeat-log.sh")], env=env, input="stray text",
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and "note=" not in _note(home)


def test_direct_subcommands_and_usage(home):
    assert run(home, "karakos-log.sh", "action", "X").returncode == 0
    r = run(home, "karakos-log.sh", "bogus")
    assert r.returncode == 2 and "usage" in r.stderr
