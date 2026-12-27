"""Shared folders of the macOS virtual machine (bin/vm/karakos-vm.sh folders, guest-idle.sh).

The stub limactl keeps a real lima.yaml. It runs the guest's folder probe for
real against a directory that stands for the mount, read-only unless the
configuration says writable.
"""
from __future__ import annotations

import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
VM_SCRIPT = ROOT / "bin" / "vm" / "karakos-vm.sh"
IDLE_SCRIPT = ROOT / "bin" / "vm" / "guest-idle.sh"

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or os.geteuid() == 0,
    reason="uses fake Linux shims, and folder permissions that root ignores")

BLOCKED = ("This folder cannot be shared. It holds macOS's or Karakos's own files. "
           "Choose a folder inside it instead.")
GUEST_SHARED = "/home/{}/shared".format("karakos")  # the guest's own user, as the script names it
ROLLBACK = "The folder could not be added. Karakos runs without it."
SYSTEM_PLACES = ["System", "Library", "Applications", "usr", "bin", "sbin", "private", "opt", "dev", "cores"]

STUB = r'''
import json, os, subprocess, sys
import yaml

BOX = os.environ["STUB_BOX"]
CONF = os.path.join(os.environ["LIMA_HOME"], "karakos", "lima.yaml")


def path(name):
    return os.path.join(BOX, name)


def read(name):
    try:
        with open(path(name), encoding="utf-8") as handle:
            return handle.read().strip()
    except FileNotFoundError:
        return ""


def write(name, text, mode="w"):
    with open(path(name), mode, encoding="utf-8") as handle:
        handle.write(text)


def mounts():
    with open(CONF, encoding="utf-8") as handle:
        return yaml.safe_load(handle).get("mounts") or []


args = sys.argv[1:]
write("calls.log", json.dumps(args) + "\n", "a")
verb = args[0]

if verb == "list":
    if read("state"):
        print("karakos " + read("state"))
elif verb == "validate":
    if read("invalid_when") and read("invalid_when") in open(args[1], encoding="utf-8").read():
        sys.exit(1)
    with open(args[1], encoding="utf-8") as handle:
        yaml.safe_load(handle)
elif verb == "start":
    print("noise from limactl")
    if args[1].startswith("--name="):
        os.makedirs(os.path.dirname(CONF), exist_ok=True)
        with open(args[-1], "rb") as src, open(CONF, "wb") as dst:
            dst.write(src.read())
        write("state", "Stopped")
    if read("state") != "Running":
        write("starts.log", json.dumps(mounts()) + "\n", "a")
        fail = read("fail_start_when")
        if fail and any(fail in m["location"] + ":" + str(m["writable"]) for m in mounts()):
            sys.exit(1)
        if read("fail_start_without") and not any(read("fail_start_without") in m["location"] for m in mounts()):
            sys.exit(1)
        write("state", "Running")
elif verb == "stop":
    write("state", "Stopped")
elif verb == "delete":
    os.remove(path("state"))
elif verb == "shell":
    cmd = args[args.index("--") + 1:]
    text = " ".join(cmd)
    if "guest-folders.sh" in text:
        given = cmd[2:]
        write("folders.log", json.dumps(given) + "\n", "a")
        if read("no_script"):
            sys.exit(127)
        if read("hang"):
            write("hang.pid", str(os.getpid()))
            import time
            time.sleep(60)
        if given[0] == "requests":
            if os.path.exists(path("requests.out")):
                with open(path("requests.out"), "rb") as handle:
                    sys.stdout.buffer.write(handle.read())
            else:
                print('{"requests":[],"stops":[]}')
            sys.exit(int(read("requests_code") or 0))
        if given[0] == "stopped":
            listed = os.path.join(os.environ["KARAKOS_APP_SUPPORT"], "shared-folders.tsv")
            with open(listed, encoding="utf-8") as handle:
                write("list_at_stopped.log", json.dumps([given[1], handle.read()]) + "\n", "a")
        sys.exit(int(read("settle_code") or 0))
    elif "write-test" in text:
        script, _, point, level = cmd[2:]
        match = [m for m in mounts() if m["mountPoint"] == point]
        name = point.rsplit("/", 1)[1]
        guest = path("guest/" + name)
        if os.path.isdir(guest):
            os.chmod(guest, 0o755)
            for left in os.listdir(guest):
                os.remove(os.path.join(guest, left))
        if match and name not in read("unlistable").split():
            os.makedirs(guest, exist_ok=True)
            writable = match[0]["writable"] or name in read("accepts_write").split()
            os.chmod(guest, 0o755 if writable else 0o555)
        sys.stdout.flush()
        subprocess.run(["bash", "-c", script, "probe", guest, level], check=False)
        if os.path.isdir(guest):
            write("probe_left.log", "".join(os.listdir(guest)), "a")
    elif "guest-idle.sh" in text:
        print("idle=" + (read("idle") or "0"))
    elif "shared-folders.json" in text:
        write("info.json", sys.stdin.read())
    elif "karakos.target" in text:
        fail = read("fail_services_when")
        if fail and any(fail in m["location"] for m in mounts()):
            sys.exit(1)
        if read("fail_services"):
            sys.exit(1)
    elif "KARAKOS_BRANCH=" in text:
        sys.stdin.read()
    elif "guest-status.sh" in text:
        print('{"state":"running","setup_done":true,"dashboard_url":"http://127.0.0.1:3000","version":"v1"}')
'''


def _exe(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


class Mac:
    """A home folder, the stub machine and the script."""

    def __init__(self, base: Path):
        self.base = base
        self.box = base / "box"
        self.home = base / "users" / "maya"
        self.system = base / "system"
        self.app = self.home / "Library" / "Application Support" / "Karakos"
        self.lima_home = base / "lima"
        fake = base / "fakebin"
        for folder in (self.box, self.home, self.system, fake):
            folder.mkdir(parents=True, exist_ok=True)
        _exe(fake / "uname", '#!/bin/sh\ncase "$1" in -s) echo Darwin ;; -m) echo arm64 ;; *) /usr/bin/uname "$@" ;; esac\n')
        _exe(fake / "sw_vers", "#!/bin/sh\necho 14.5\n")
        _exe(fake / "sysctl", "#!/bin/sh\nexit 1\n")
        _exe(fake / "scutil", "#!/bin/sh\necho \"Maya's Mac \\\"two\\\"\"\n")
        _exe(fake / "launchctl", "#!/bin/sh\nexit 0\n")
        _exe(fake / "mountpoint", '#!/bin/sh\n[ -d "$2" ]\n')
        _exe(fake / "python3", f'#!/bin/sh\necho host-python >> "{self.box}/host-python"\nexit 1\n')
        _exe(fake / "curl", f'#!/bin/sh\necho "curl $*" >> "{self.box}/curl.log"\nexit 1\n')
        _exe(fake / "limactl", f"#!{sys.executable}\n{STUB}")
        self.env = dict(os.environ)
        self.env.update(
            PATH=f"{fake}:{os.environ['PATH']}",
            HOME=str(self.home),
            STUB_BOX=str(self.box),
            KARAKOS_APP_SUPPORT=str(self.app),
            KARAKOS_LIMA_HOME=str(self.lima_home),
            KARAKOS_LAUNCH_AGENTS_DIR=str(self.home / "Library" / "LaunchAgents"),
            KARAKOS_PROTECTED_ROOT=str(self.system),
            KARAKOS_USE_PATH_LIMACTL="1",
            KARAKOS_IDLE_POLL="0.2",
        )

    # --- running the script

    def run(self, *args: str, script: Path = VM_SCRIPT) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(script), *args], env=self.env, cwd=ROOT,
                              capture_output=True, text=True, timeout=120)

    def ok(self, *args: str) -> str:
        result = self.run(*args)
        assert result.returncode == 0, f"{args}: {result.returncode}\n{result.stdout}\n{result.stderr}"
        return result.stdout

    def popen(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen(["bash", str(VM_SCRIPT), *args], env=self.env, cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

    def folder(self, relative: str) -> Path:
        path = self.home / relative
        path.mkdir(parents=True, exist_ok=True)
        return path

    def check(self, path, *extra: str) -> str:
        """'' when the folder may be shared, else the sentence."""
        result = self.run("folders", "check", str(path), *extra)
        assert result.returncode in (0, 3), result.stderr
        return "" if result.returncode == 0 else result.stderr.strip()

    def add(self, path: Path, level: str = "look") -> str:
        return self.ok("folders", "add", str(path), "--level", level).strip()

    def listed(self) -> list:
        return json.loads(self.ok("folders", "list", "--json"))

    # --- the machine

    def machine(self, *folders: str) -> None:
        self.ok("create", *[a for f in folders for a in ("--folder", f)])

    def config(self) -> list:
        return yaml.safe_load((self.lima_home / "karakos" / "lima.yaml").read_text(encoding="utf-8"))["mounts"]

    def mounted(self) -> list:
        return sorted(Path(m["location"]).name for m in self.config())

    def state(self) -> str:
        return (self.box / "state").read_text().strip()

    def set(self, name: str, text: str = "1") -> None:
        (self.box / name).write_text(text, encoding="utf-8")

    def calls(self) -> list:
        log = self.box / "calls.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def verbs(self) -> list:
        return [c[0] for c in self.calls() if c[0] in ("start", "stop")]

    def clear_calls(self) -> None:
        (self.box / "calls.log").write_text("")

    def info(self) -> dict:
        return json.loads((self.box / "info.json").read_text(encoding="utf-8"))


@pytest.fixture
def mac(tmp_path):
    made = Mac(tmp_path)
    yield made
    # Read-only stand-ins would stop pytest from removing the folder.
    for guest in (made.box / "guest").glob("*"):
        guest.chmod(0o755)


def _link(mac: Mac, target: Path, name: str) -> Path:
    link = mac.home / name
    link.symlink_to(target)
    return link


# --- what may be shared -------------------------------------------------------


def test_the_disk_the_home_folder_and_what_holds_it_are_refused(mac):
    plain = mac.folder("Documents/Recipes")
    assert mac.check(plain) == ""
    for path in ("/", mac.home, mac.home.parent, mac.base,
                 f"{plain}/../..", _link(mac, mac.home, "me"), _link(mac, Path("/"), "disk")):
        assert mac.check(path) == BLOCKED, path


@pytest.mark.parametrize("place", SYSTEM_PLACES)
def test_each_system_place_is_refused_also_through_a_link_and_dots(mac, place):
    inside = mac.system / place / "sub"
    inside.mkdir(parents=True)
    other = mac.folder("Other")
    assert mac.check(mac.system / place) == BLOCKED
    assert mac.check(inside) == BLOCKED
    assert mac.check(_link(mac, inside, "through")) == BLOCKED
    assert mac.check(f"{other}/../../../system/{place}/sub") == BLOCKED
    # The folder that holds it.
    assert mac.check(mac.system) == BLOCKED
    assert mac.check(_link(mac, mac.system, "holder")) == BLOCKED


def test_the_real_system_places_are_refused(mac):
    for path in ("/usr", "/usr/share", "/bin", "/sbin", "/dev", "/opt"):
        if os.path.isdir(path):
            assert mac.check(path) == BLOCKED, path


@pytest.mark.parametrize("relative", [
    "Library", "Library/Preferences", "Library/Application Support/Karakos",
    "Library/Application Support/Karakos/bin", "Library/LaunchAgents",
    "karakos", "karakos/config", ".karakos-local", ".karakos-local/data",
    ".ssh", ".ssh/keys", "Documents/.secret", "Documents/.secret/inner",
])
def test_protected_and_hidden_places_of_the_home_folder(mac, relative):
    path = mac.folder(relative)
    assert mac.check(path) == BLOCKED
    assert mac.check(_link(mac, path, "through")) == BLOCKED
    other = mac.folder("Other")
    assert mac.check(f"{other}/../{relative}") == BLOCKED


def test_limas_folder_and_what_holds_it_are_refused(mac):
    inside = mac.lima_home / "karakos"
    inside.mkdir(parents=True)
    for path in (mac.lima_home, inside, _link(mac, inside, "through"), f"{inside}/.."):
        assert mac.check(path) == BLOCKED, path


def test_another_name_for_a_protected_place_is_found_by_its_inode(mac):
    # The app folder is reached through a link here; the check must not go by the text.
    real = mac.base / "elsewhere" / "data"
    real.mkdir(parents=True)
    named = mac.base / "named"
    named.symlink_to(real)
    mac.env["KARAKOS_APP_SUPPORT"] = str(named)
    assert mac.check(real) == BLOCKED
    assert mac.check(mac.base / "elsewhere") == BLOCKED


def test_the_app_that_runs_the_script_is_refused(mac):
    bundle = mac.folder("Downloads") / "Karakos.app" / "Contents" / "Resources" / "bin" / "vm"
    bundle.mkdir(parents=True)
    script = bundle / "karakos-vm.sh"
    shutil.copy(VM_SCRIPT, script)
    for path in (mac.home / "Downloads", mac.home / "Downloads" / "Karakos.app", bundle):
        result = mac.run("folders", "check", str(path), script=script)
        assert (result.returncode, result.stderr.strip()) == (3, BLOCKED), path


def test_volumes_itself_is_refused_and_a_disk_in_it_is_not(mac):
    disk = mac.system / "Volumes" / "Photos"
    disk.mkdir(parents=True)
    assert mac.check(mac.system / "Volumes") == BLOCKED
    assert mac.check(_link(mac, mac.system / "Volumes", "disks")) == BLOCKED
    assert mac.check(disk) == ""


def test_the_cloud_folders_are_the_exception(mac):
    docs = mac.folder("Library/Mobile Documents/com~apple~CloudDocs")
    cloud = mac.folder("Library/CloudStorage")
    inside_docs = mac.folder("Library/Mobile Documents/com~apple~CloudDocs/Recipes")
    one = mac.folder("Library/CloudStorage/Drive-someone")
    two = mac.folder("Library/CloudStorage/Drive-someone/My Drive")
    assert mac.check(inside_docs) == ""
    assert mac.check(two) == ""
    assert mac.check(mac.folder("Library/CloudStorage/Drive-someone/My Drive/deeper")) == ""
    assert mac.check(_link(mac, inside_docs, "icloud")) == ""
    for path in (docs, docs.parent, cloud, one, mac.folder("Library/Mobile Documents/com~apple~Other/x"),
                 f"{two}/../..", mac.folder("Library/CloudStorage/Drive-someone/.hidden")):
        assert mac.check(path) == BLOCKED, path


def test_paths_that_are_refused_as_they_are(mac):
    plain = mac.folder("plain")
    (mac.home / "file").write_text("x")
    locked = mac.folder("locked")
    locked.chmod(0)
    try:
        assert "full path" in mac.check("plain")
        assert "no folder" in mac.check(mac.home / "gone")
        assert "no folder" in mac.check(mac.home / "file")
        assert "cannot open" in mac.check(locked)
        for name in ("tab\there", "line\nhere", "ends\n", "del\x7fhere", "nel\x85here", "sep\u2028here", "{{.Home}}"):
            path = mac.folder(name)
            assert "characters" in mac.check(path), repr(name)
        # A link must not smuggle one in: "$(...)" would also drop the newline and name "plain".
        newline = mac.folder("plain\n")
        assert "characters" in mac.check(_link(mac, newline, "sly"))
        assert mac.check(plain) == ""
    finally:
        locked.chmod(0o755)


def test_no_folder_overlaps_another_and_there_are_at_most_twenty(mac):
    outer = mac.folder("Pictures/Family")
    inner = mac.folder("Pictures/Family/2026")
    mac.add(outer)
    sentence = "This folder overlaps Family, which is shared already."
    for path in (outer, inner, mac.home / "Pictures", _link(mac, inner, "shortcut")):
        assert mac.check(path) == sentence, path
    other = mac.folder("Music/Old")
    assert mac.check(mac.folder("Music"), "--with", str(other)) == "This folder overlaps Old, which is shared already."
    for number in range(19):
        mac.add(mac.folder(f"many/{number}"))
    one_more = mac.folder("many/last")
    result = mac.run("folders", "add", str(one_more))
    assert result.returncode == 3 and "at most 20" in result.stderr
    assert len(mac.listed()) == 20


# --- the list ----------------------------------------------------------------


def test_the_list_file_its_names_and_the_two_levels(mac):
    first = mac.folder("a/My Recipes (old)")
    second = mac.folder("b/My Recipes (old)")
    hidden = mac.system / "Volumes" / "..."
    hidden.mkdir(parents=True)
    ident = mac.add(first)
    mac.add(second, "change")
    mac.add(hidden)
    mac.add(mac.folder("c/Ünï 漢"))
    list_file = mac.app / "shared-folders.tsv"
    assert list_file.stat().st_mode & 0o777 == 0o600
    fields = [line.split("\t") for line in list_file.read_text(encoding="utf-8").splitlines()]
    assert fields[0][0] == ident and len(ident) == 8
    assert [f[1] for f in fields] == ["look", "change", "look", "look"]
    assert [f[2] for f in fields] == ["My-Recipes--old-", "My-Recipes--old--2", "folder", "-n---"]
    assert fields[0][4] == str(first) and len(fields[0][3]) == 10
    listed = mac.listed()
    assert set(listed[0]) == {"id", "level", "name", "path", "mount", "since", "state"}
    assert listed[0]["name"] == "My Recipes (old)" and listed[0]["state"] == "ok"

    # A level cannot be raised by adding the folder again, only by "set".
    assert mac.run("folders", "add", str(first), "--level", "change").returncode == 3
    assert mac.listed()[0]["level"] == "look"
    mac.ok("folders", "set", ident, "--level", "change")
    assert mac.listed()[0]["level"] == "change"
    mac.ok("folders", "remove", ident)
    assert ident not in [entry["id"] for entry in mac.listed()]
    assert mac.run("folders", "remove", ident).returncode == 1
    assert mac.run("folders", "set", ident, "--level", "change").returncode == 1


def test_a_line_that_is_not_right_shares_nothing(mac):
    good = mac.folder("good")
    mac.add(good)
    with (mac.app / "shared-folders.tsv").open("a", encoding="utf-8") as handle:
        handle.write(f"zzzzzzzz\tchange\tx\t2026-01-01\t{mac.folder('one')}\n")
        handle.write(f"0000000a\twrite\tx\t2026-01-01\t{mac.folder('two')}\n")
        handle.write(f"0000000b\tchange\t../x\t2026-01-01\t{mac.folder('three')}\n")
        handle.write(f"0000000c\tchange\tx\t2026-01-01\trelative\n")
    assert [entry["name"] for entry in mac.listed()] == ["good"]


# --- the configuration ----------------------------------------------------------


HOSTILE = "it's \"q\" $(touch PWNED) `touch PWNED` \\n \\( # x: y, [z] {a} & * é 漢  "


def test_a_hostile_path_arrives_unchanged_and_nothing_runs(mac):
    hostile = mac.folder("Documents") / HOSTILE
    hostile.mkdir()
    mac.machine(f"look:{hostile}")
    (mounts,) = mac.config()
    assert mounts["location"] == str(hostile)
    assert mounts["writable"] is False
    assert mac.listed()[0]["path"] == str(hostile) and mac.listed()[0]["state"] == "ok"
    assert mac.info()["folders"][0]["name"] == HOSTILE
    assert not list(mac.base.rglob("PWNED")) and not (ROOT / "PWNED").exists()
    mac.clear_calls()
    assert "Nothing to change" in mac.ok("folders", "apply")
    assert mac.verbs() == []


def test_create_checks_every_folder_before_the_first_download(mac):
    mac.env["KARAKOS_USE_PATH_LIMACTL"] = "0"
    good = mac.folder("good")
    result = mac.run("create", "--folder", f"look:{good}", "--folder", f"change:{mac.home}")
    assert result.returncode == 3 and BLOCKED in result.stderr
    assert not (mac.box / "curl.log").exists() and not (mac.app / "shared-folders.tsv").exists()
    result = mac.run("create", "--folder", f"look:{good}", "--folder", f"look:{mac.folder('good/in')}")
    assert result.returncode == 3 and "overlaps good" in result.stderr
    assert mac.run("create", "--folder", str(good)).returncode == 2


def test_create_mounts_the_folders_and_a_second_create_keeps_them(mac):
    one, two = mac.folder("Recipes"), mac.folder("Family: photos")
    mac.machine(f"change:{one}")
    assert mac.config() == [{"location": str(one), "mountPoint": f"{GUEST_SHARED}/Recipes", "writable": True}]
    config = yaml.safe_load((mac.lima_home / "karakos" / "lima.yaml").read_text())
    assert config["containerd"] == {"system": False, "user": False} and config["portForwards"]
    # The same folder again, as after a try that stopped: no second entry, and no higher level.
    mac.machine(f"look:{two}")
    mac.machine(f"change:{two}", f"change:{one}")
    assert [(e["name"], e["level"]) for e in mac.listed()] == [("Recipes", "change"), ("Family: photos", "look")]
    assert [m["writable"] for m in mac.config()] == [True, False]
    assert mac.state() == "Running"
    assert json.loads(mac.ok("status", "--json"))["folders"] == 2
    assert not (mac.box / "host-python").exists()


def test_create_goes_on_without_a_folder_that_fails(mac):
    mac.set("fail_start_when", "Broken")
    good, bad = mac.folder("Good"), mac.folder("Broken")
    result = mac.run("create", "--folder", f"look:{good}", "--folder", f"look:{bad}", "--progress-json")
    assert result.returncode == 7, result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert events[-1]["status"] == "failed" and events[-1]["text"] == ROLLBACK
    assert "bootstrap" in [e["step"] for e in events]
    assert mac.state() == "Running" and mac.listed() == []


def test_a_machine_that_was_not_made_keeps_the_list(mac):
    good = mac.folder("Good")
    stub = Path(mac.env["PATH"].split(":")[0]) / "limactl"
    stub.write_text(stub.read_text().replace("args = sys.argv[1:]",
                                             "args = sys.argv[1:]\nif args[0] == 'start': sys.exit(1)"))
    result = mac.run("create", "--folder", f"look:{good}")
    assert result.returncode == 1 and "Could not create" in result.stderr
    assert [e["name"] for e in mac.listed()] == ["Good"]


def test_start_without_a_machine_makes_none(mac):
    result = mac.run("start")
    assert result.returncode == 1 and "Run create first" in result.stderr
    assert mac.verbs() == []


# --- apply -------------------------------------------------------------------


def test_apply_restarts_only_when_the_configuration_differs(mac):
    one = mac.folder("Recipes")
    mac.machine(f"look:{one}")
    mac.clear_calls()
    assert "Nothing to change" in mac.ok("folders", "apply")
    assert mac.verbs() == []
    # The configuration counts, not a note of our own.
    conf = mac.lima_home / "karakos" / "lima.yaml"
    conf.write_text(conf.read_text().replace("writable: false", "writable: true"))
    assert mac.listed()[0]["state"] == "pending"
    mac.ok("folders", "apply")
    assert mac.verbs() == ["stop", "start"] and mac.config()[0]["writable"] is False


def test_apply_adds_raises_lowers_and_removes(mac):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"look:{one}")
    mac.add(two)
    assert [e["state"] for e in mac.listed()] == ["ok", "pending"]
    mac.clear_calls()
    mac.ok("folders", "apply", "--progress-json")
    assert mac.verbs() == ["stop", "start"] and mac.mounted() == ["Photos", "Recipes"]
    assert [e["state"] for e in mac.listed()] == ["ok", "ok"]
    ident = mac.listed()[0]["id"]
    mac.ok("folders", "set", ident, "--level", "change")
    mac.ok("folders", "apply")
    assert [m["writable"] for m in mac.config()] == [True, False]
    mac.ok("folders", "remove", ident)
    mac.ok("folders", "apply")
    assert mac.mounted() == ["Photos"]
    assert (mac.box / "probe_left.log").read_text() == "", "the probe left a file behind"


@pytest.mark.parametrize("failure", ["fail_start_when", "fail_services_when", "unlistable", "invalid_when"])
def test_a_failed_addition_is_rolled_back(mac, failure):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"look:{one}")
    before = mac.config()
    mac.add(two)
    mac.set(failure, "Photos")
    result = mac.run("folders", "apply", "--progress-json")
    assert result.returncode == 7, result.stdout + result.stderr
    events = [json.loads(line) for line in result.stdout.splitlines()]
    assert events[-1] == {"step": "folders", "status": "failed", "text": ROLLBACK, "percent": None}
    if failure == "unlistable":
        assert any("Photos cannot be listed" in e["text"] for e in events)
    assert mac.config() == before and mac.state() == "Running"
    assert [e["name"] for e in mac.listed()] == ["Recipes"]
    assert [f["name"] for f in mac.info()["folders"]] == ["Recipes"]


def test_a_failed_raise_goes_back_to_look(mac):
    one = mac.folder("Recipes")
    mac.machine(f"look:{one}")
    mac.ok("folders", "set", mac.listed()[0]["id"], "--level", "change")
    mac.set("fail_start_when", "Recipes:True")
    assert mac.run("folders", "apply").returncode == 7
    assert mac.listed()[0]["level"] == "look"
    assert mac.config()[0]["writable"] is False and mac.state() == "Running"


@pytest.mark.parametrize("change", ["remove", "lower"])
def test_a_removal_or_a_lower_level_is_never_rolled_back(mac, change):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"change:{one}", f"look:{two}")
    ident = mac.listed()[0]["id"]
    if change == "remove":
        mac.ok("folders", "remove", ident)
    else:
        mac.ok("folders", "set", ident, "--level", "look")
    mac.set("fail_services")
    mac.clear_calls()
    result = mac.run("folders", "apply")
    assert result.returncode == 1 and "stays stopped" in result.stderr
    assert mac.state() == "Stopped"
    assert mac.verbs() == ["stop", "start", "stop"]
    assert all(not m["writable"] for m in mac.config())
    assert [e["level"] for e in mac.listed()] == (["look"] if change == "remove" else ["look", "look"])


def test_a_removal_beside_a_failed_addition_stays(mac):
    one, two, three = mac.folder("Recipes"), mac.folder("Photos"), mac.folder("Music")
    mac.machine(f"change:{one}", f"look:{two}")
    mac.ok("folders", "remove", mac.listed()[0]["id"])
    mac.add(three)
    mac.set("fail_start_when", "Music")
    assert mac.run("folders", "apply").returncode == 7
    assert mac.mounted() == ["Photos"] and [e["name"] for e in mac.listed()] == ["Photos"]


def test_a_new_look_folder_that_accepts_a_write_stops_the_machine(mac):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"look:{one}")
    mac.add(two)
    mac.set("accepts_write", "Photos")
    mac.clear_calls()
    result = mac.run("folders", "apply")
    assert result.returncode == 7 and "accepted a new file" in result.stderr
    assert ["stop", "-f", "karakos"] in mac.calls()
    assert mac.mounted() == ["Recipes"] and [e["name"] for e in mac.listed()] == ["Recipes"]
    assert (mac.box / "probe_left.log").read_text() == ""


def test_an_old_look_folder_that_accepts_a_write_leaves_the_machine_stopped(mac):
    one = mac.folder("Recipes")
    mac.machine(f"look:{one}")
    mac.ok("stop")
    mac.set("accepts_write", "Recipes")
    mac.clear_calls()
    result = mac.run("start")
    assert result.returncode == 1 and "accepted a change" in result.stderr
    assert mac.verbs() == ["start", "stop"] and mac.state() == "Stopped"
    assert mac.listed() == []


def test_a_folder_that_became_a_link_is_left_out_and_stays_in_the_list(mac):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"change:{one}", f"look:{two}")
    mac.ok("stop")
    one.rmdir()
    one.symlink_to(mac.folder("Library/Keychains"))
    assert [e["state"] for e in mac.listed()] == ["missing", "ok"]
    result = mac.run("start")
    assert result.returncode == 0, result.stderr
    assert mac.mounted() == ["Photos"] and mac.state() == "Running"
    assert [e["name"] for e in mac.listed()] == ["Recipes", "Photos"]
    # Back again, it is mounted at the next start.
    mac.ok("stop")
    one.unlink()
    one.mkdir()
    mac.ok("start")
    assert mac.mounted() == ["Photos", "Recipes"]


def test_a_missing_folder_never_stops_the_start(mac):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"look:{one}", f"look:{two}")
    mac.ok("stop")
    two.rmdir()
    mac.set("fail_services")
    result = mac.run("start")
    assert result.returncode == 1 and "did not start in it" in result.stderr
    assert mac.state() == "Running", "nothing was taken away by the person, so the machine stays up"
    (mac.box / "fail_services").unlink()
    mac.ok("start")
    assert mac.mounted() == ["Recipes"] and len(mac.listed()) == 2


def test_start_leaves_a_running_machine_and_its_waiting_changes(mac):
    one, two = mac.folder("Recipes"), mac.folder("Photos")
    mac.machine(f"look:{one}")
    mac.add(two)
    mac.clear_calls()
    mac.ok("start")
    assert "stop" not in mac.verbs() and mac.mounted() == ["Recipes"]
    assert [e["state"] for e in mac.listed()] == ["ok", "pending"]


# --- waiting, and two runs -----------------------------------------------------


def _lines_until(process: subprocess.Popen, text: str) -> list:
    seen = []
    for line in process.stdout:
        seen.append(json.loads(line))
        if text in line:
            return seen
    raise AssertionError(f"no {text!r} in {seen}")


def test_when_idle_waits_until_no_agent_works(mac):
    mac.machine()
    mac.add(mac.folder("Recipes"))
    mac.set("idle", "1")
    mac.clear_calls()
    process = mac.popen("folders", "apply", "--when-idle", "--progress-json")
    try:
        _lines_until(process, "Waiting until the current work is finished.")
        time.sleep(1)
        assert process.poll() is None and mac.verbs() == []
        mac.set("idle", "0")
        rest = process.communicate(timeout=30)[0]
    finally:
        process.kill()
    assert process.returncode == 0
    assert "Karakos finished what it was doing" in rest and "Waiting until" not in rest
    assert mac.verbs() == ["stop", "start"]


def test_sigusr1_ends_the_wait(mac):
    mac.machine()
    mac.add(mac.folder("Recipes"))
    mac.set("idle", "1")
    mac.env["KARAKOS_IDLE_POLL"] = "60"
    process = mac.popen("folders", "apply", "--when-idle", "--progress-json")
    try:
        _lines_until(process, "Waiting until the current work is finished.")
        time.sleep(0.5)
        started = time.monotonic()
        process.send_signal(signal.SIGUSR1)
        rest = process.communicate(timeout=30)[0]
    finally:
        process.kill()
    assert process.returncode == 0 and time.monotonic() - started < 25
    assert "Did not wait" in rest and mac.mounted() == ["Recipes"]


def test_a_machine_that_cannot_tell_counts_as_idle(mac):
    mac.machine()
    mac.add(mac.folder("Recipes"))
    mac.set("idle", "2")
    assert "Waiting until" not in mac.ok("folders", "apply", "--when-idle")


def test_two_runs_do_not_work_at_the_same_time(mac):
    mac.machine()
    mac.add(mac.folder("Recipes"))
    mac.set("idle", "1")
    mac.clear_calls()
    first = mac.popen("folders", "apply", "--when-idle", "--progress-json")
    second = None
    try:
        _lines_until(first, "Waiting until the current work is finished.")
        second = mac.popen("folders", "apply", "--progress-json")
        time.sleep(2)
        assert second.poll() is None and mac.verbs() == [], "the second run did not wait for the first"
        mac.set("idle", "0")
        first.communicate(timeout=60)
        rest = second.communicate(timeout=60)[0]
    finally:
        first.kill()
        if second:
            second.kill()
    assert first.returncode == 0 and second.returncode == 0
    assert "Nothing to change" in rest and mac.verbs() == ["stop", "start"]
    assert not (mac.app / "vm.lock").exists()


def test_a_lock_whose_process_is_gone_is_taken_over(mac):
    mac.machine()
    mac.add(mac.folder("Recipes"))
    gone = subprocess.Popen(["true"])
    gone.wait()
    lock = mac.app / "vm.lock"
    lock.mkdir()
    (lock / "owner").write_text(f"{gone.pid} Mon Jan  1 00:00:00 2024\n")
    mac.ok("folders", "apply")
    assert mac.mounted() == ["Recipes"] and not lock.exists()


def test_an_old_copy_for_the_login_item_is_replaced(mac):
    mac.machine()
    installed = mac.app / "bin" / "karakos-vm.sh"
    installed.write_text("#!/bin/sh\n# older\n")
    mac.ok("folders", "apply")
    assert installed.read_bytes() == VM_SCRIPT.read_bytes()


# --- what the machine is told ------------------------------------------------


def test_the_information_for_the_machine_holds_no_full_path(mac):
    mac.machine()
    assert mac.info() == {"kind": "vm", "computer": "Maya's Mac \"two\"", "folders": []}
    mac.add(mac.folder("Documents/Recipes"), "change")
    mac.ok("folders", "apply")
    (mac.box / "info.json").unlink()
    mac.ok("start")
    info = mac.info()
    (entry,) = info["folders"]
    assert entry == {"name": "Recipes", "mount": "Recipes", "level": "change",
                     "under": "Documents", "since": entry["since"]}
    assert str(mac.base) not in json.dumps(info)


# --- guest-idle.sh -----------------------------------------------------------


@pytest.mark.parametrize("busy,expected", [(False, 0), (True, 1), (None, 2)])
def test_guest_idle_asks_the_agent_server(tmp_path, busy, expected):
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers.get("Authorization")))
            if self.path == "/agents":
                body = {"agents": [{"name": "main", "shards": [{"id": "main"}, {"id": "main-2"}]}]}
            else:
                body = {"running": busy and self.path == "/agents/main-2/turn"}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if busy is None:  # nothing answers
        server.shutdown()
        server.server_close()
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".env").write_text(f"AGENT_SERVER_TOKEN=\"test-token\"\nAGENT_SERVER_PORT={port}\n")
    try:
        env = {**os.environ, "KARAKOS_APP_DIR": str(tmp_path)}
        result = subprocess.run(["bash", str(IDLE_SCRIPT)], env=env, capture_output=True, timeout=30)
    finally:
        if busy is not None:
            server.shutdown()
            server.server_close()
    assert result.returncode == expected, result.stderr
    if busy is not None:
        assert asked[-1] == ("/agents/main-2/turn", "Bearer test-token")


def test_guest_idle_without_setup_cannot_tell(tmp_path):
    env = {**os.environ, "KARAKOS_APP_DIR": str(tmp_path)}
    assert subprocess.run(["bash", str(IDLE_SCRIPT)], env=env, capture_output=True, timeout=30).returncode == 2
