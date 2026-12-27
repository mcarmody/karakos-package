"""Folder requests on the Mac side (bin/vm/karakos-vm.sh folders requests, settle, stops).

The stub limactl of test_macos_folders.py records what reaches guest-folders.sh
and prints what a test puts in place of the machine's answer.
"""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

import test_macos_folders as shared
from test_macos_folders import ROOT, mac  # noqa: F401  (the fixture)

pytestmark = shared.pytestmark

GUEST_SCRIPT = ROOT / "bin" / "vm" / "guest-folders.sh"
EMPTY = '{"requests":[],"stops":[]}'
NO_ANSWER = "gave no answer about folder requests"
ID, OTHER_ID = "0123456789", "abcdef0123"


def sent(mac) -> list:
    """What reached guest-folders.sh, without the reading of requests."""
    log = mac.box / "folders.log"
    lines = log.read_text().splitlines() if log.exists() else []
    return [args for args in map(json.loads, lines) if args[0] != "requests"]


def requests(mac):
    """(the machine's line, the kept ids, stderr)."""
    result = mac.run("folders", "requests", "--json")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.split("\n")
    assert len(lines) == 3 and lines[2] == "", result.stdout
    return lines[0], lines[1].split(), result.stderr


def answers(mac) -> list:
    path = mac.app / "folder-answers.tsv"
    return [line.split("\t") for line in path.read_text().splitlines()] if path.exists() else []


def machine_with(mac, *folders: str):
    mac.machine(*folders)
    mac.clear_calls()
    return [entry["id"] for entry in mac.listed()]


def machine_says(mac, requests_=(), stops=()):
    line = json.dumps({"requests": list(requests_), "stops": list(stops)}, separators=(",", ":"))
    (mac.box / "requests.out").write_text(line + "\n", encoding="utf-8")
    return line


# --- requests ----------------------------------------------------------------


def test_the_machines_line_arrives_unchanged(mac):
    machine_with(mac)
    line = machine_says(mac, [{"id": ID, "agent": "Helper", "folder": None, "level": "look",
                               "reason": 'a "quoted" \\ reason'}])
    assert requests(mac) == (line, [], "")
    assert not list(mac.app.glob("requests.*")), "the answer of the machine was left in a file"


@pytest.mark.parametrize("case", [
    "stopped", "no script", "failed", "too much", "nothing", "not json", "half",
    "another object", "control character"])
def test_no_usable_answer_gives_the_empty_lines(mac, case):
    machine_with(mac)
    good = machine_says(mac, [{"id": ID}])
    out = mac.box / "requests.out"
    if case == "stopped":
        mac.ok("stop")
    elif case == "no script":
        mac.set("no_script")
    elif case == "failed":
        mac.set("requests_code", "1")
    elif case == "too much":
        out.write_text('{"requests":["' + "x" * 70_000 + '"],"stops":[]}\n')
    else:
        out.write_text({"nothing": "", "not json": "Traceback (most recent call last)\n",
                        "half": good[:-3] + "\n", "another object": '{"error":"no"}\n',
                        "control character": good.replace("}]", "}\x1b]") + "\n"}[case])
    line, kept, stderr = requests(mac)
    assert (line, kept) == (EMPTY, [])
    assert NO_ANSWER in stderr, "the app could not tell this from 'nothing waits'"
    assert not list(mac.app.glob("requests.*"))


def test_an_answer_just_under_the_limit_is_taken_at_once(mac):
    machine_with(mac, f"look:{mac.folder('Recipes')}")
    line = machine_says(mac, [{"id": ID, "reason": '],"stops":[' * 4_000}])
    assert 50_000 < len(line) < 64_000
    started = time.monotonic()
    assert requests(mac) == (line, [], "")
    mac.ok("folders", "stops")
    assert time.monotonic() - started < 15 and mac.verbs() == []


def test_a_machine_that_hangs_is_given_up_and_ended(mac):
    machine_with(mac)
    mac.env["KARAKOS_MACHINE_SECONDS"] = "2"
    mac.set("hang")
    started = time.monotonic()
    line, _, stderr = requests(mac)
    assert line == EMPTY and NO_ANSWER in stderr
    assert time.monotonic() - started < 20
    pid = int((mac.box / "hang.pid").read_text())
    for _ in range(50):
        if not Path(f"/proc/{pid}").exists() or "State:\tZ" in Path(f"/proc/{pid}/status").read_text():
            break
        time.sleep(0.1)
    else:
        raise AssertionError("the command that hung still runs")


# --- settle ------------------------------------------------------------------


@pytest.mark.parametrize("bad", [
    "", "012345678", "0123456789a", "ABCDEF0123", "012345678g", "--help", "-n00000000",
    "0123456789\n", "../../../x", "01234;6789"])
def test_a_bad_request_id_is_refused(mac, bad):
    (folder,) = machine_with(mac, f"look:{mac.folder('Recipes')}")
    for answer in (["refused"], ["failed"], ["allowed", folder]):
        result = mac.run("folders", "settle", bad, *answer)
        assert result.returncode == 2, (bad, result.stderr)
    assert sent(mac) == [] and answers(mac) == []


def test_a_bad_answer_is_refused(mac):
    (folder,) = machine_with(mac, f"look:{mac.folder('Recipes')}")
    for rest in (["yes"], ["allowed"], ["allowed", "Recipes"], ["allowed", folder, "--level", "change"],
                 ["refused", folder], ["refused", "--later"], ["allowed", folder, "--later", "x"]):
        assert mac.run("folders", "settle", ID, *rest).returncode == 2, rest
    assert sent(mac) == [] and answers(mac) == []


def test_allowed_sends_what_the_macs_list_says_and_not_what_was_asked(mac):
    (folder,) = machine_with(mac, f"look:{mac.folder('Family photos')}")
    machine_says(mac, [{"id": ID, "folder": "Everything", "level": "change"}])
    requests(mac)
    mac.ok("folders", "settle", ID, "allowed", folder)
    assert sent(mac) == [["settle", ID, "allowed", "--name", "Family photos",
                          "--mount", "Family-photos", "--level", "look"]]
    assert answers(mac) == []


def test_refused_and_failed_are_sent(mac):
    machine_with(mac)
    mac.ok("folders", "settle", ID, "refused")
    mac.ok("folders", "settle", OTHER_ID, "failed")
    assert sent(mac) == [["settle", ID, "refused"], ["settle", OTHER_ID, "failed"]]
    assert answers(mac) == []


HOSTILE_NAMES = ['it\'s "two" $(touch PWNED) `touch PWNED`; x', "--name", "-rf", "--level change"]


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_a_hostile_folder_name_is_one_unchanged_argument(mac, name):
    (folder,) = machine_with(mac, f"look:{mac.folder('Documents/' + name)}")
    mac.ok("folders", "settle", ID, "allowed", folder)
    ((_, _, _, _, got, _, mount, _, level),) = sent(mac)
    assert got == name and level == "look" and mount == mac.listed()[0]["mount"]
    assert not list(mac.base.rglob("PWNED")) and not (ROOT / "PWNED").exists()


@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_the_script_in_the_machine_takes_such_a_name_as_a_name(tmp_path, name):
    bodies = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".env").write_text(f"AGENT_SERVER_PORT={server.server_address[1]}\n")
    try:
        result = subprocess.run(
            ["bash", str(GUEST_SCRIPT), "settle", ID, "allowed", "--name", name,
             "--mount", "m", "--level", "look"],
            env={**os.environ, "KARAKOS_APP_DIR": str(tmp_path)},
            capture_output=True, text=True, timeout=30)
    finally:
        server.shutdown()
        server.server_close()
    assert result.returncode == 0, result.stderr
    assert bodies == [{"state": "allowed", "name": name, "mount": "m", "level": "look"}]


# --- answers that did not arrive ---------------------------------------------


@pytest.mark.parametrize("confirmed", [0, 3])
def test_an_answer_is_kept_until_the_machine_confirms_it(mac, confirmed):
    (folder,) = machine_with(mac, f"change:{mac.folder('Recipes')}")
    mac.set("settle_code", "1")
    mac.ok("folders", "settle", ID, "allowed", folder)
    assert [a[:3] for a in answers(mac)] == [[ID, "allowed", folder]]
    assert (mac.app / "folder-answers.tsv").stat().st_mode & 0o777 == 0o600
    assert requests(mac)[1] == [ID]
    mac.set("settle_code", str(confirmed))
    (mac.box / "folders.log").write_text("")
    assert requests(mac)[1] == []
    assert answers(mac) == []
    # The kept answers go first, then the requests are read.
    log = [json.loads(line) for line in (mac.box / "folders.log").read_text().splitlines()]
    assert [args[0] for args in log] == ["settle", "requests"]


def test_an_answer_waits_for_a_stopped_machine(mac):
    machine_with(mac)
    mac.ok("stop")
    mac.ok("folders", "settle", ID, "refused")
    assert requests(mac)[1] == [ID] and sent(mac) == []
    mac.ok("start")
    assert requests(mac)[1] == [] and sent(mac) == [["settle", ID, "refused"]]


def test_later_is_not_sent_before_the_folder_runs_in_the_machine(mac):
    machine_with(mac)
    folder = mac.add(mac.folder("Recipes"))
    mac.ok("folders", "settle", ID, "allowed", folder, "--later")
    assert [a[1] for a in answers(mac)] == ["allowed"]
    assert requests(mac)[1] == [ID] and sent(mac) == []
    mac.ok("folders", "apply")
    assert requests(mac)[1] == []
    assert sent(mac) == [["settle", ID, "allowed", "--name", "Recipes", "--mount", "Recipes",
                          "--level", "look"]]


def test_later_is_not_sent_before_a_raise_runs_in_the_machine(mac):
    (folder,) = machine_with(mac, f"look:{mac.folder('Recipes')}")
    mac.ok("folders", "set", folder, "--level", "change")
    mac.ok("folders", "settle", ID, "allowed", folder, "--later")
    assert requests(mac)[1] == [ID] and sent(mac) == []
    mac.ok("folders", "apply")
    requests(mac)
    assert sent(mac)[0][-1] == "change"


def test_a_failure_replaces_the_line_and_a_folder_that_left_the_list_failed(mac):
    machine_with(mac)
    first, second = mac.add(mac.folder("Recipes")), mac.add(mac.folder("Photos"))
    mac.ok("folders", "settle", ID, "allowed", first, "--later")
    mac.ok("folders", "settle", OTHER_ID, "allowed", second, "--later")
    mac.set("settle_code", "1")
    mac.ok("folders", "settle", ID, "failed")
    assert sorted(a[:2] for a in answers(mac)) == [[ID, "failed"], [OTHER_ID, "allowed"]]
    mac.ok("folders", "remove", second)
    mac.set("settle_code", "0")
    (mac.box / "folders.log").write_text("")
    assert requests(mac)[1] == []
    assert sorted(sent(mac)) == [["settle", ID, "failed"], ["settle", OTHER_ID, "failed"]]


def test_a_line_older_than_48_hours_goes(mac):
    machine_with(mac)
    mac.set("settle_code", "1")
    mac.ok("folders", "settle", ID, "refused")
    mac.ok("folders", "settle", OTHER_ID, "refused")
    path = mac.app / "folder-answers.tsv"
    old, new = (path.read_text().splitlines())
    old = old.rsplit("\t", 1)[0] + f"\t{int(time.time()) - 48 * 3600 - 60}"
    new = new.rsplit("\t", 1)[0] + f"\t{int(time.time()) - 47 * 3600}"
    path.write_text(f"{old}\n{new}\nnot a line\n")
    assert requests(mac)[1] == [OTHER_ID]
    assert [a[0] for a in answers(mac)] == [OTHER_ID]


# --- stops -------------------------------------------------------------------


def test_an_unknown_mount_restarts_nothing_and_is_confirmed(mac):
    machine_with(mac, f"look:{mac.folder('Recipes')}")
    before = mac.listed()
    machine_says(mac, stops=[{"id": ID, "mount": "Photos"}])
    mac.ok("folders", "stops")
    assert sent(mac) == [["stopped", ID]] and mac.verbs() == []
    assert mac.listed() == before


def test_a_stopped_folder_leaves_the_list_before_the_machine_hears_of_it(mac):
    machine_with(mac, f"change:{mac.folder('Recipes')}", f"look:{mac.folder('Photos')}")
    machine_says(mac, stops=[{"id": ID, "mount": "Recipes"}])
    result = mac.run("folders", "stops", "--progress-json")
    assert result.returncode == 0, result.stderr
    ((ident, listed_then),) = [json.loads(line) for line in
                               (mac.box / "list_at_stopped.log").read_text().splitlines()]
    assert ident == ID and "Recipes" not in listed_then and "Photos" in listed_then
    assert mac.verbs() == ["stop", "start"] and mac.mounted() == ["Photos"]
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert "restart" in [e["step"] for e in events]
    assert not any(e["step"] == "idle" for e in events), "a removal does not wait"


def test_a_removal_does_not_wait_for_work(mac):
    machine_with(mac, f"look:{mac.folder('Recipes')}")
    mac.set("idle", "1")
    machine_says(mac, stops=[{"id": ID, "mount": "Recipes"}])
    mac.ok("folders", "stops")
    assert mac.mounted() == []


def test_two_stops_give_one_restart(mac):
    machine_with(mac, f"look:{mac.folder('Recipes')}", f"look:{mac.folder('Photos')}",
                 f"look:{mac.folder('Music')}")
    machine_says(mac, stops=[{"id": ID, "mount": "Recipes"}, {"id": OTHER_ID, "mount": "Photos"}])
    mac.ok("folders", "stops")
    assert mac.verbs() == ["stop", "start"] and mac.mounted() == ["Music"]
    assert sent(mac) == [["stopped", ID], ["stopped", OTHER_ID]]


def test_the_machine_cannot_add_or_raise_anything_through_stops(mac):
    machine_with(mac, f"look:{mac.folder('Recipes')}")
    mac.folder("Secrets")
    before = (mac.app / "shared-folders.tsv").read_text()
    machine_says(mac, [{"id": ID, "reason": '],"stops":[{"id":"%s","mount":"Recipes"}' % ID}], [
        {"id": "--help", "mount": "Recipes"},
        {"id": OTHER_ID, "mount": "Recipes\\", "level": "change", "path": str(mac.home)},
        {"id": OTHER_ID, "mount": "../Recipes"},
        {"id": OTHER_ID, "mount": "Recipes", "level": "change"},
        {"id": "ABCDEF0123", "mount": "Recipes"},
        {"mount": "Recipes", "id": ID},
        {"id": ID, "mount": "*"},
        {"add": str(mac.home / "Secrets"), "level": "change"},
    ])
    mac.ok("folders", "stops")
    assert (mac.app / "shared-folders.tsv").read_text() == before and mac.verbs() == []
    assert all(args[0] == "stopped" and args[1] in (ID, OTHER_ID) for args in sent(mac))


def test_more_stops_than_can_matter_are_cut_off(mac):
    machine_with(mac)
    machine_says(mac, stops=[{"id": f"{n:010x}", "mount": "gone"} for n in range(300)])
    mac.ok("folders", "stops")
    assert len(sent(mac)) == 40


@pytest.mark.parametrize("case", ["nothing", "stopped machine", "broken"])
def test_stops_with_nothing_to_do(mac, case):
    machine_with(mac, f"look:{mac.folder('Recipes')}")
    if case == "stopped machine":
        machine_says(mac, stops=[{"id": ID, "mount": "Recipes"}])
        mac.ok("stop")
        mac.clear_calls()
    elif case == "broken":
        (mac.box / "requests.out").write_text('{"stops":[{"id":"%s","mount":"Recipes"}]}\n' % ID)
    mac.ok("folders", "stops")
    assert mac.verbs() == [] and len(mac.listed()) == 1 and sent(mac) == []
