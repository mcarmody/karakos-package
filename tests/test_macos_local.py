"""Tests for the direct ("Local Install") path on macOS: bin/mac/karakos-local.sh.

Everything a Mac would provide is a stub in a fake bin folder. The downloads are
small fake archives; the stub ``shasum`` answers with the sum the script pins,
so a test can also make one download wrong.
"""
from __future__ import annotations

import io
import json
import os
import plistlib
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "bin" / "mac" / "karakos-local.sh"
sys.path.insert(0, str(ROOT / "lib"))

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="uses fake Linux shims")

# The pins of the spec. A change in the script without a change here fails.
PINS = {
    "uv-aarch64-apple-darwin.tar.gz": "9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1",
    "uv-x86_64-apple-darwin.tar.gz": "07fdb9ee2c47f75a690aa112499a47795d16f4d4c6003e1fb039d129a7f75f45",
    "node-v22.24.0-darwin-arm64.tar.gz": "3c50870c74752340f1413be9b5005f1b1d71dbbe8e1a890a9425568614a75b5b",
    "node-v22.24.0-darwin-x64.tar.gz": "c31d8e8e0312aa534472f9bbc08745cc00df11ec32038a29a52c34a486478741",
    "jq-macos-arm64": "2d75340ba57a4b4b4c8708a21c2dc8e958a48aaa8bba13b27f77f6e4c0eca07e",
    "jq-macos-amd64": "e94b266e3c26690550006abe63152b782280f4e14374accdf04cbde844f00bc0",
}
SECRETS = {
    "AGENT_SERVER_TOKEN": "made-up-agent-token-4417",
    "SESSION_SECRET": "made-up-session-secret-9920",
    "DASHBOARD_PASSWORD": "made-up-dashboard-password-1183",
    "DISCORD_BOT_TOKEN_PRIMARY": "made-up-discord-token-5531",
    "CLAUDE_CODE_OAUTH_TOKEN": "made-up-oauth-token-7702",
}
FORBIDDEN_WORDS = ("virtual machine", "linux", "ubuntu")

LAUNCHCTL = r'''
import os, plistlib, subprocess, sys
from pathlib import Path
state = Path(os.environ["STUB_DIR"]) / "launchd"
state.mkdir(exist_ok=True)
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write("launchctl " + " ".join(args) + "\n")
verb = args[0]
if verb == "print":
    parts = args[1].split("/")
    if len(parts) == 2:
        sys.exit(0)
    if not (state / parts[2]).exists():
        sys.exit(113)
    print("\tstate = " + os.environ.get("STUB_JOB_STATE", "running"))
    print("\tpid = 4242")
elif verb == "bootstrap":
    with open(args[2], "rb") as handle:
        job = plistlib.load(handle)
    (state / job["Label"]).write_text(args[2])
    if job["Label"] == "io.karakos.ask-folders" and not os.environ.get("STUB_ASK_SILENT"):
        subprocess.run(job["ProgramArguments"], env=job["EnvironmentVariables"], check=True)
    if job["Label"] == "io.karakos.setup":
        run = Path(job["EnvironmentVariables"]["XDG_RUNTIME_DIR"])
        (run / "karakos-setup.url").write_text("http://127.0.0.1:8790/?t=made-up\n")
elif verb == "bootout":
    label = args[1].split("/")[-1]
    if label not in os.environ.get("STUB_STUCK", "").split():
        (state / label).unlink(missing_ok=True)
'''

# The fake checkout that the stub git "clones". Services and their plists are
# the real code; only the Python environment and the dashboard are faked.
NATIVE_INSTALL = r'''#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
echo "native-install $* CLAUDE_CONFIG_DIR=${CLAUDE_CONFIG_DIR:-} KARAKOS_PYTHON=${KARAKOS_PYTHON:-}" >> "$STUB_LOG"
if [ ! -x .venv/bin/python3 ]; then
    mkdir -p .venv/bin
    cp "$STUB_DIR/python-wrapper" .venv/bin/python3
    cp "$STUB_DIR/python-wrapper" .venv/bin/python
    echo "venv-made" >> "$STUB_LOG"
fi
[ "${1:-}" != "--prepare" ] || exit 0
bash bin/native-service.sh install
bash bin/native-service.sh restart
'''

NATIVE_UPGRADE = r'''#!/usr/bin/env bash
echo "native-upgrade KARAKOS_REF=$KARAKOS_REF CLAUDE_CONFIG_DIR=$CLAUDE_CONFIG_DIR" >> "$STUB_LOG"
'''


def _exe(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if body.startswith("#!") else "#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _tar(path: Path, files: dict) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for name, body in files.items():
            data = body.encode()
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755
            archive.addfile(info, io.BytesIO(data))


def _make_assets(folder: Path, stub_dir: Path) -> None:
    uv = f"""#!/bin/sh
echo "uv $*" >> "$STUB_LOG"
py="$UV_PYTHON_INSTALL_DIR/cpython-3.12/bin/python3.12"
case "$2" in
  install) mkdir -p "$(dirname "$py")"; cp "{stub_dir}/python-wrapper" "$py" ;;
  find) [ -x "$py" ] || exit 2; echo "$py" ;;
esac
"""
    npm = """#!/bin/sh
echo "npm $*" >> "$STUB_LOG"
prefix=""
while [ $# -gt 0 ]; do
  [ "$1" != "--prefix" ] || prefix="$2"
  shift
done
[ -n "$prefix" ] || exit 1
mkdir -p "$prefix/bin"
printf '#!/bin/sh\\necho claude-stub\\n' > "$prefix/bin/claude"
chmod 755 "$prefix/bin/claude"
"""
    for arch in ("aarch64", "x86_64"):
        _tar(folder / f"uv-{arch}-apple-darwin.tar.gz", {f"uv-{arch}-apple-darwin/uv": uv})
    for arch in ("arm64", "x64"):
        top = f"node-v22.24.0-darwin-{arch}"
        _tar(folder / f"{top}.tar.gz", {
            f"{top}/bin/node": "#!/bin/sh\necho v22.24.0\n",
            f"{top}/bin/npm": npm,
            f"{top}/lib/node_modules/npm/package.json": "{}",
        })
    for arch in ("arm64", "amd64"):
        (folder / f"jq-macos-{arch}").write_text("#!/bin/sh\necho jq-stub\n")


def _make_checkout(folder: Path) -> None:
    _exe(folder / "bin" / "native-install.sh", NATIVE_INSTALL)
    _exe(folder / "bin" / "native-upgrade.sh", NATIVE_UPGRADE)
    for rel in ("bin/native-service.sh", "bin/lib/paths.sh", "bin/vm/guest-setup-url.sh",
                "lib/native_launchd.py", "lib/native_units.py"):
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, folder / rel)
    (folder / "bin" / "setup-server.py").write_text("")
    (folder / ".git").mkdir()
    (folder / "VERSION").write_text("9.9.9\n")


@pytest.fixture
def mac(tmp_path):
    fake, stub, assets = tmp_path / "fakebin", tmp_path / "stub", tmp_path / "assets"
    home, checkout, hashes = tmp_path / "h", tmp_path / "checkout", tmp_path / "hashes"
    log = tmp_path / "calls.log"
    for folder in (fake, stub, assets, home, checkout, hashes):
        folder.mkdir()
    log.write_text("")
    _exe(stub / "python-wrapper", f'exec "{sys.executable}" "$@"\n')
    _make_assets(assets, stub)
    _make_checkout(checkout)
    for name, digest in PINS.items():
        (hashes / name).write_text(digest)

    _exe(fake / "uname", 'case "$1" in -s) echo Darwin ;; -m) echo "${STUB_MACHINE:-arm64}" ;; esac\n')
    _exe(fake / "sw_vers", 'echo "${STUB_MACOS:-14.5}"\n')
    _exe(fake / "sysctl", 'case "$2" in hw.memsize) echo 17179869184 ;; hw.ncpu) echo 8 ;; esac\n')
    _exe(fake / "df", 'echo "h"; echo "disk 1 1 ${STUB_FREE_KB:-104857600} 1% /"\n')
    _exe(fake / "xcode-select", """echo "xcode-select $*" >> "$STUB_LOG"
[ "$1" = "-p" ] || exit 0
[ -z "${STUB_NO_TOOLS:-}" ] || [ -e "$STUB_DIR/tools-arrived" ] || exit 2
""")
    _exe(fake / "launchctl", f"#!{sys.executable}\n{LAUNCHCTL}")
    _exe(fake / "open", 'echo "open $*" >> "$STUB_LOG"\n')
    _exe(fake / "shasum", f'cat "{hashes}/$(basename "$3")"; echo "  $3"\n')
    _exe(fake / "curl", f"""echo "curl $*" >> "$STUB_LOG"
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift 2 ;; -*) shift ;; *) url="$1"; shift ;; esac
done
cp "{assets}/$(basename "$url")" "$out"
""")
    _exe(fake / "git", f"""echo "git $*" >> "$STUB_LOG"
case "$1" in
  clone) for a in "$@"; do dest="$a"; done; cp -R "{checkout}" "$dest" ;;
esac
""")
    _exe(fake / "python3", 'echo "host-python $*" >> "$STUB_LOG"\nexit 1\n')

    env = {
        "PATH": f"{fake}:/usr/bin:/bin",
        "HOME": str(home),
        "KARAKOS_LOCAL_SYSTEM_PATH": f"{fake}:/usr/bin:/bin",
        "KARAKOS_REPO_URL": "https://example.invalid/karakos.git",
        "KARAKOS_RETRY_DELAY": "0",
        "KARAKOS_LOCAL_ASK_WAIT": "2",
        "KARAKOS_LOCAL_STOP_WAIT": "1",
        "KARAKOS_SETUP_WAIT": "3",
        "STUB_DIR": str(stub),
        "STUB_LOG": str(log),
    }
    app, state = home / "karakos", home / ".karakos-local"
    agents = home / "Library" / "LaunchAgents"

    def run(*args, **extra):
        return subprocess.run(["/bin/bash", str(SCRIPT), *args], env={**env, **extra},
                              capture_output=True, text=True, timeout=120, cwd=tmp_path,
                              stdin=subprocess.DEVNULL)

    def calls():
        return log.read_text(encoding="utf-8")

    def clear():
        log.write_text("")

    def plist(label):
        return plistlib.loads((agents / f"{label}.plist").read_bytes())

    def finish_setup():
        """What the setup pages would leave behind: settings, then services."""
        (app / "config").mkdir(exist_ok=True)
        lines = [f"{k}={v}" for k, v in SECRETS.items()] + ["DASHBOARD_PORT=3123"]
        (app / "config" / ".env").write_text("\n".join(lines) + "\n")
        result = run("create", "--progress-json")
        assert result.returncode == 0, result.stderr
        return result

    return SimpleNamespace(run=run, calls=calls, clear=clear, plist=plist, finish_setup=finish_setup,
                           env=env, home=home, app=app, state=state, agents=agents,
                           stub=stub, hashes=hashes, tmp=tmp_path)


def _events(result):
    return [json.loads(line) for line in result.stdout.splitlines()]


def _status(mac, **extra):
    result = mac.run("status", "--json", **extra)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# ---- the script itself ------------------------------------------------------

def test_bash_32_syntax_and_no_sudo():
    result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    text = SCRIPT.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"^\s*(declare\s+-A|mapfile|readarray)\b", code, re.M)
    assert not re.search(r"\$\{[^}]+(,,|\^\^)\}", code)
    assert "|&" not in code
    assert not re.search(r"\bsudo\b", code)
    assert "/usr/bin/git" not in code and "/usr/bin/python3" not in code
    for digest in PINS.values():
        assert digest in text


def test_no_message_speaks_of_a_virtual_machine_or_another_system():
    messages = [line for line in SCRIPT.read_text(encoding="utf-8").splitlines()
                if re.search(r"\b(die|emit|printf|echo)\b", line)]
    assert len(messages) > 40
    for line in messages:
        for word in FORBIDDEN_WORDS:
            assert word not in line.lower(), line


# ---- create -----------------------------------------------------------------

def test_create_prints_only_json_and_a_second_run_downloads_nothing(mac):
    first = mac.run("create", "--progress-json", "--ask-folders", "Desktop,Documents")
    assert first.returncode == 0, first.stderr
    events = _events(first)
    assert all(set(e) == {"step", "status", "text", "percent"} for e in events)
    percents = [e["percent"] for e in events if e["percent"] is not None]
    assert percents == sorted(percents) and percents[-1] == 100
    assert not [e for e in events if e["status"] == "failed"]
    for word in FORBIDDEN_WORDS:
        assert word not in first.stdout.lower()
    calls = mac.calls()
    assert calls.count("curl ") == 3
    assert "uv python install 3.12 --no-bin" in calls
    assert re.search(r"npm install -g --prefix \S+/tools/claude @anthropic-ai/claude-code", calls)
    assert "native-install --prepare" in calls and f"CLAUDE_CONFIG_DIR={mac.state}/claude" in calls
    assert "host-python" not in calls

    for folder in (mac.state, mac.state / "run", mac.state / "claude"):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert (mac.state / "installed-by-karakos").read_text().strip() == str(mac.app.resolve())
    assert (mac.state / "bin" / "karakos-local.sh").read_bytes() == SCRIPT.read_bytes()
    assert "prefix=" + str(mac.state / "tools" / "claude") in (
        mac.state / "tools" / "node" / "lib" / "node_modules" / "npm" / "npmrc").read_text()
    assert not (mac.home / ".claude").exists()
    # The one-time job that asked for the folders is gone again.
    assert "launchctl bootstrap gui/" in calls and "io.karakos.ask-folders.plist" in calls
    assert not (mac.state / "run" / "io.karakos.ask-folders.plist").exists()
    assert not (mac.stub / "launchd" / "io.karakos.ask-folders").exists()

    mac.clear()
    second = mac.run("create", "--progress-json", "--ask-folders", "Desktop,Documents")
    assert second.returncode == 0, second.stderr
    assert _events(second)[-1]["percent"] == 100
    calls = mac.calls()
    assert "curl " not in calls and "npm " not in calls and "uv python install" not in calls
    assert "git clone" not in calls and "venv-made" not in calls
    assert "ask-folders.plist" not in calls
    # A setup page that runs is left running.
    assert "launchctl bootstrap" not in calls and "launchctl bootout" not in calls


def test_setup_job(mac):
    assert mac.run("create").returncode == 0
    path = mac.agents / "io.karakos.setup.plist"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    job = mac.plist("io.karakos.setup")
    app, state = mac.app.resolve(), mac.state
    assert job["ProgramArguments"] == [f"{app}/.venv/bin/python3", f"{app}/bin/setup-server.py"]
    assert job["RunAtLoad"] is True and job["AbandonProcessGroup"] is True
    assert job["KeepAlive"] == {"SuccessfulExit": False}
    assert job["StandardOutPath"] == f"{state}/logs/setup.log"
    env = job["EnvironmentVariables"]
    assert env["XDG_RUNTIME_DIR"] == f"{state}/run"
    assert env["WORKSPACE_ROOT"] == env["KARAKOS_HOME"] == str(app)
    assert env["CLAUDE_CONFIG_DIR"] == f"{state}/claude"
    assert env["KARAKOS_PYTHON"].startswith(f"{state}/tools/python/")
    assert env["PATH"].split(":")[:4] == [
        f"{app}/.venv/bin", f"{state}/tools/claude/bin",
        f"{state}/tools/node/bin", f"{state}/tools/bin"]
    assert "/usr/local/bin" not in env["PATH"] and "homebrew" not in env["PATH"]


def test_lan_is_0000_and_the_default_127001(mac):
    drafts = mac.home / ".config" / "karakos-setup" / "answers.json"
    assert mac.run("create", "--lan").returncode == 0
    assert mac.plist("io.karakos.setup")["EnvironmentVariables"]["KARAKOS_DASHBOARD_BIND"] == "0.0.0.0"
    assert json.loads(drafts.read_text()) == {"dashboard_lan": "true"}
    assert stat.S_IMODE(drafts.stat().st_mode) == 0o600
    mac.clear()
    assert mac.run("create").returncode == 0
    assert mac.plist("io.karakos.setup")["EnvironmentVariables"]["KARAKOS_DASHBOARD_BIND"] == "127.0.0.1"
    assert json.loads(drafts.read_text()) == {}
    assert "launchctl bootout" in mac.calls()


@pytest.mark.parametrize("bad", ["Pictures", "Desktop,Music", "Desktop,", "", "desktop", "Desktop Documents"])
def test_ask_folders_refuses_other_names(mac, bad):
    result = mac.run("create", "--ask-folders", bad)
    assert result.returncode == 2
    assert mac.calls() == ""
    assert not mac.state.exists()


def test_a_folder_question_that_is_never_answered_does_not_stop_the_install(mac):
    result = mac.run("create", "--progress-json", "--ask-folders", "Downloads", STUB_ASK_SILENT="1")
    assert result.returncode == 0, result.stderr
    assert not (mac.state / "folders-asked").exists()
    assert not (mac.stub / "launchd" / "io.karakos.ask-folders").exists()


@pytest.mark.parametrize("wrong", ["uv-aarch64-apple-darwin.tar.gz",
                                   "node-v22.24.0-darwin-arm64.tar.gz", "jq-macos-arm64"])
def test_wrong_checksum_exits_5_and_removes_the_file(mac, wrong):
    (mac.hashes / wrong).write_text("0" * 64)
    result = mac.run("create", "--progress-json")
    assert result.returncode == 5, result.stderr
    assert "checksum" in result.stderr
    assert _events(result)[-1]["status"] == "failed"
    assert not (mac.state / "tools" / "downloads" / wrong).exists()
    assert not mac.app.exists()


def test_intel_downloads(mac):
    assert mac.run("create", STUB_MACHINE="x86_64").returncode == 0
    calls = mac.calls()
    assert "uv-x86_64-apple-darwin.tar.gz" in calls and "darwin-x64.tar.gz" in calls
    assert "jq-macos-amd64" in calls


def test_download_is_tried_again_three_times(mac):
    _exe(Path(mac.env["KARAKOS_LOCAL_SYSTEM_PATH"].split(":")[0]) / "curl",
         'echo "curl" >> "$STUB_LOG"\nexit 22\n')
    result = mac.run("create", "--progress-json")
    assert result.returncode == 5
    assert mac.calls().count("curl") == 4


@pytest.mark.parametrize("extra, code", [
    ({"STUB_MACOS": "12.6"}, 4),
    ({"STUB_MACHINE": "ppc"}, 4),
    ({"STUB_FREE_KB": str(7 * 1048576)}, 1),
])
def test_platform_checks(mac, extra, code):
    result = mac.run("create", "--progress-json", **extra)
    assert result.returncode == code
    assert _events(result)[-1]["step"] == "platform"
    assert not mac.state.exists() and "curl" not in mac.calls()


@pytest.mark.parametrize("make", ["folder", "file", "link"])
def test_a_foreign_karakos_folder_is_refused_and_unchanged(mac, make):
    if make == "folder":
        mac.app.mkdir()
        (mac.app / "mine.txt").write_text("keep")
    elif make == "file":
        mac.app.write_text("keep")
    else:
        (mac.tmp / "elsewhere").mkdir()
        mac.app.symlink_to(mac.tmp / "elsewhere")
    before = sorted(p.name for p in mac.app.iterdir()) if mac.app.is_dir() else mac.app.read_text()
    result = mac.run("create")
    assert result.returncode == 1
    assert ("There is already a folder named karakos in your home folder, and this installer "
            "did not make it. Rename it, then try again.") in result.stderr
    assert (sorted(p.name for p in mac.app.iterdir()) if mac.app.is_dir() else mac.app.read_text()) == before
    assert not mac.state.exists() and "curl" not in mac.calls()


def test_services_of_another_checkout_stop_the_install(mac):
    other = mac.tmp / "other-checkout"
    other.mkdir()
    mac.agents.mkdir(parents=True)
    (mac.agents / "org.karakos.relay.plist").write_bytes(plistlib.dumps(
        {"Label": "org.karakos.relay", "ProgramArguments": ["py", "x", "relay", "--home", str(other)]}))
    result = mac.run("create")
    assert result.returncode == 1 and str(other) in result.stderr
    assert "curl" not in mac.calls()


def test_missing_command_line_tools(mac):
    result = mac.run("create", "--progress-json", STUB_NO_TOOLS="1",
                     KARAKOS_LOCAL_TOOLS_INTERVAL="1", KARAKOS_LOCAL_TOOLS_WAIT="2")
    assert result.returncode == 1
    texts = [e["text"] for e in _events(result)]
    assert "macOS asks to install its command line tools. Choose Install in that window." in texts
    assert texts[-1] == "The command line tools from Apple are missing. Install them, then try again."
    calls = mac.calls()
    assert "xcode-select --install" in calls
    assert "git " not in calls and "host-python" not in calls and "curl" not in calls


def test_waits_for_the_command_line_tools(mac):
    _exe(Path(mac.env["KARAKOS_LOCAL_SYSTEM_PATH"].split(":")[0]) / "xcode-select", """
if [ "$1" = "--install" ]; then touch "$STUB_DIR/tools-arrived"; exit 0; fi
[ -e "$STUB_DIR/tools-arrived" ] || exit 2
""")
    result = mac.run("create", "--progress-json", KARAKOS_LOCAL_TOOLS_INTERVAL="1")
    assert result.returncode == 0, result.stderr


# ---- the other verbs --------------------------------------------------------

def test_status_without_command_line_tools_calls_no_git_and_no_python(mac):
    absent = _status(mac, STUB_NO_TOOLS="1")
    assert absent["state"] == "absent" and absent["setup_done"] is False
    assert set(absent) == {"state", "setup_done", "dashboard_url", "version", "defaults", "host"}
    assert set(absent["defaults"]) == {"memory", "disk", "cpus"}
    assert set(absent["host"]) == {"memory", "disk_free", "cpus"}

    assert mac.run("create").returncode == 0
    mac.finish_setup()
    mac.clear()
    started = time.monotonic()
    running = _status(mac, STUB_NO_TOOLS="1")
    assert time.monotonic() - started < 2
    assert running["state"] == "running" and running["setup_done"] is True
    assert running["dashboard_url"] == "http://127.0.0.1:3123" and running["version"] == "9.9.9"
    calls = mac.calls()
    assert "git " not in calls and "host-python" not in calls and "xcode-select" not in calls
    assert _status(mac, STUB_JOB_STATE="spawn scheduled")["state"] == "starting"


def test_states_before_and_after_setup(mac):
    assert mac.run("create").returncode == 0
    st = _status(mac)
    assert (st["state"], st["setup_done"]) == ("running", False)
    assert mac.run("setup-url").stdout.strip() == "http://127.0.0.1:8790/?t=made-up"
    assert mac.run("stop").returncode == 0
    assert _status(mac)["state"] == "stopped"
    assert mac.run("start").returncode == 0
    assert _status(mac)["state"] == "running"

    mac.finish_setup()
    assert _status(mac)["setup_done"] is True
    assert mac.run("url").stdout.strip() == "http://127.0.0.1:3123"
    assert mac.run("open").returncode == 0 and "open http://127.0.0.1:3123" in mac.calls()
    assert mac.run("stop").returncode == 0
    assert _status(mac)["state"] == "stopped"
    assert mac.run("start").returncode == 0
    assert _status(mac)["state"] == "running"

    mac.clear()
    assert mac.run("upgrade", "--branch", "develop").returncode == 0
    assert f"native-upgrade KARAKOS_REF=develop CLAUDE_CONFIG_DIR={mac.state}/claude" in mac.calls()

    logs = mac.app / "logs" / "native"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "agent-server.log").write_text("a-log-line\n")
    assert "a-log-line" in mac.run("logs").stdout

    refused = mac.run("password")
    assert refused.returncode == 1 and "not a terminal" in refused.stderr
    assert SECRETS["DASHBOARD_PASSWORD"] not in refused.stdout + refused.stderr
    assert mac.run("nonsense").returncode == 2


def test_no_value_from_env_is_in_a_plist_or_in_output(mac):
    assert mac.run("create").returncode == 0
    finished = mac.finish_setup()
    plists = sorted(mac.agents.glob("*.plist"))
    assert {p.stem for p in plists} >= {"io.karakos.setup", "org.karakos.agent-server", "org.karakos.relay"}
    for path in plists:
        raw = path.read_bytes()
        for value in SECRETS.values():
            assert value.encode() not in raw, path.name
    for value in SECRETS.values():
        assert value not in finished.stdout + finished.stderr + mac.calls()


def test_service_plists_carry_the_claude_folder(mac):
    assert mac.run("create").returncode == 0
    mac.finish_setup()
    for label in ("agent-server", "relay", "dashboard", "scheduler"):
        env = mac.plist(f"org.karakos.{label}")["EnvironmentVariables"]
        assert env["CLAUDE_CONFIG_DIR"] == f"{mac.state}/claude", label
        path = env["PATH"].split(":")
        for wanted in ("tools/claude/bin", "tools/node/bin", "tools/bin"):
            assert f"{mac.state}/{wanted}" in path


# ---- uninstall --------------------------------------------------------------

def _personal_files(mac):
    (mac.home / ".claude").mkdir()
    (mac.home / ".claude" / "CLAUDE.md").write_text("mine")
    (mac.home / ".claude.json").write_text("{}")
    (mac.home / "notes.txt").write_text("mine")


def _everything_is_there(mac):
    assert (mac.app / "bin" / "native-service.sh").exists()
    assert (mac.state / "installed-by-karakos").exists()
    assert (mac.agents / "io.karakos.setup.plist").exists()
    assert (mac.home / ".config" / "karakos-setup").is_dir()


def test_uninstall_removes_karakos_and_nothing_else(mac):
    _personal_files(mac)
    assert mac.run("create", "--lan").returncode == 0
    mac.finish_setup()
    result = mac.run("uninstall", "--yes", "--progress-json")
    assert result.returncode == 0, result.stderr
    assert _events(result)[-1]["percent"] == 100
    assert not mac.app.exists() and not mac.state.exists()
    assert not (mac.home / ".config" / "karakos-setup").exists()
    assert not list(mac.agents.glob("*.plist"))
    assert not list((mac.stub / "launchd").iterdir())
    assert (mac.home / ".claude" / "CLAUDE.md").read_text() == "mine"
    assert (mac.home / ".claude.json").exists() and (mac.home / "notes.txt").exists()
    assert _status(mac)["state"] == "absent"


def test_uninstall_needs_a_confirmation(mac):
    assert mac.run("create").returncode == 0
    assert mac.run("uninstall").returncode == 2
    assert mac.app.exists()


@pytest.mark.parametrize("case", ["no-marker", "other-path", "link", "home"])
def test_uninstall_refuses(mac, case):
    _personal_files(mac)
    assert mac.run("create", "--lan").returncode == 0
    marker = mac.state / "installed-by-karakos"
    extra = {}
    if case == "no-marker":
        marker.unlink()
    elif case == "other-path":
        marker.write_text(str(mac.tmp / "somewhere") + "\n")
    elif case == "link":
        real = mac.home / "real-checkout"
        mac.app.rename(real)
        mac.app.symlink_to(real)
        marker.write_text(str(real.resolve()) + "\n")
    else:
        marker.write_text(str(mac.home.resolve()) + "\n")
        extra["KARAKOS_LOCAL_HOME"] = str(mac.home)
    result = mac.run("uninstall", "--yes", **extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "nothing was deleted" in result.stderr
    assert (mac.home / "notes.txt").exists() and (mac.state / "tools").exists()
    assert (mac.app / "bin" / "native-service.sh").exists()


def test_uninstall_refuses_a_folder_outside_the_home_folder(mac):
    outside = mac.tmp / "outside"
    assert mac.run("create", KARAKOS_LOCAL_HOME=str(outside)).returncode == 0
    result = mac.run("uninstall", "--yes", KARAKOS_LOCAL_HOME=str(outside))
    assert result.returncode == 1 and outside.is_dir()


@pytest.mark.parametrize("stuck", ["org.karakos.agent-server", "io.karakos.setup"])
def test_uninstall_deletes_nothing_when_a_service_stays_loaded(mac, stuck):
    assert mac.run("create", "--lan").returncode == 0
    if stuck.startswith("org."):
        mac.finish_setup()
        (mac.stub / "launchd" / "io.karakos.setup").write_text("x")
    # native-service.sh waits for the job's own stop time: keep it short.
    units = mac.app / "lib" / "native_units.py"
    units.write_text(units.read_text().replace(', ".", 45, ""', ', ".", 0, ""'))
    result = mac.run("uninstall", "--yes", STUB_STUCK=stuck)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "nothing was deleted" in result.stderr
    _everything_is_there(mac)


def test_uninstall_deletes_nothing_when_a_job_without_a_plist_is_loaded(mac):
    assert mac.run("create", "--lan").returncode == 0
    mac.finish_setup()
    (mac.agents / "org.karakos.agent-server.plist").unlink()
    result = mac.run("uninstall", "--yes", STUB_STUCK="org.karakos.agent-server")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "nothing was deleted" in result.stderr
    assert mac.app.exists() and (mac.state / "installed-by-karakos").exists()


# ---- what the other files do for this path ----------------------------------

def test_prepare_needs_no_config_and_the_full_run_skips_both_builds(tmp_path):
    ws = tmp_path / "ws"
    (ws / "bin" / "lib").mkdir(parents=True)
    (ws / "dashboard").mkdir()
    (ws / "dashboard" / "package.json").write_text("{}")
    (ws / "requirements.txt").write_text("")
    for rel in ("bin/native-install.sh", "bin/lib/paths.sh"):
        shutil.copy(ROOT / rel, ws / rel)
    _exe(ws / "bin" / "native-bootstrap.sh", "exit 0\n")
    _exe(ws / "bin" / "native-service.sh", "exit 0\n")
    log = tmp_path / "calls.log"
    fake = tmp_path / "fakebin"
    _exe(fake / "py312", f"""
if [ "$1" = "-c" ]; then echo 3.12; exit 0; fi
mkdir -p "$3/bin"
printf '#!/bin/sh\\necho "pip $*" >> "{log}"\\n' > "$3/bin/pip"
printf '#!/bin/sh\\n' > "$3/bin/python3"
chmod 755 "$3/bin/pip" "$3/bin/python3"
""")
    _exe(fake / "npm", f'echo "npm $*" >> "{log}"\n[ "$1" != run ] || {{ mkdir -p .next; : > .next/BUILD_ID; }}\n')
    for name in ("claude", "git", "node", "systemctl"):
        _exe(fake / name, "exit 0\n")
    env = {"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(tmp_path), "KARAKOS_HOME": str(ws),
           "KARAKOS_PYTHON": str(fake / "py312")}

    def install(*args):
        return subprocess.run(["/bin/bash", str(ws / "bin" / "native-install.sh"), *args],
                              env=env, capture_output=True, text=True, timeout=60)

    prepared = install("--prepare")
    assert prepared.returncode == 0, prepared.stderr
    assert "npm ci" in log.read_text() and "pip install" in log.read_text()
    log.write_text("")
    without = install()
    assert without.returncode == 1 and "config/.env missing" in without.stderr
    (ws / "config").mkdir()
    (ws / "config" / ".env").write_text("A=1\n")
    full = install("--no-start")
    assert full.returncode == 0, full.stderr
    assert log.read_text() == ""


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not shutil.which("jq"), reason="setup.sh needs jq")
@pytest.mark.parametrize("bind, lan_answer, expected", [
    (None, None, "127.0.0.1"),
    ("0.0.0.0", None, "0.0.0.0"),
    ("127.0.0.1", None, "127.0.0.1"),
    ("198.51.100.7", None, "127.0.0.1"),
    ("0.0.0.0", "false", "127.0.0.1"),   # what the person chose in setup wins
])
def test_setup_writes_the_dashboard_bind(tmp_path, bind, lan_answer, expected):
    ws = tmp_path / "ws"
    ignore = shutil.ignore_patterns("__pycache__", "node_modules")
    for folder in ("lib", "agents/templates"):
        shutil.copytree(ROOT / folder, ws / folder, ignore=ignore)
    for rel in ("setup.sh", "bin/hooks-sync.py", "config/hooks.json", "config/claude-settings.json"):
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, ws / rel)
    _exe(ws / "bin" / "native-install.sh", "exit 0\n")
    fake = tmp_path / "fakebin"
    for name in ("claude", "npm", "node"):
        _exe(fake / name, "exit 0\n")
    (fake / "python3").symlink_to(sys.executable)
    answers = json.loads((ROOT / "docs" / "answers.example.json").read_text())
    del answers["discord_bot_token_env"]
    del answers["dashboard_lan"]
    answers.update(discord_bot_token="made-up-token", claude_oauth_token="made-up-oauth",
                   dashboard_port=str(_free_port()), agent_server_port=str(_free_port()))
    if lan_answer:
        answers["dashboard_lan"] = lan_answer
    (tmp_path / "answers.json").write_text(json.dumps(answers))
    env = {"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(tmp_path)}
    if bind:
        env["KARAKOS_DASHBOARD_BIND"] = bind
    result = subprocess.run(
        ["/bin/bash", str(ws / "setup.sh"), "--native", "--answers", str(tmp_path / "answers.json")],
        cwd=ws, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = (ws / "config" / ".env").read_text().splitlines()
    assert [x for x in lines if x.startswith("DASHBOARD_BIND=")] == [f"DASHBOARD_BIND={expected}"]


def test_setup_server_does_nothing_at_login_once_set_up(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / ".env").write_text("A=1\n")
    env = {**os.environ, "KARAKOS_SETUP_ONCE": "1", "KARAKOS_HOME": str(tmp_path),
           "WORKSPACE_ROOT": str(tmp_path), "XDG_RUNTIME_DIR": str(tmp_path / "missing")}
    command = [sys.executable, str(ROOT / "bin" / "setup-server.py")]
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    del env["KARAKOS_SETUP_ONCE"]
    # Without the variable it goes on as before, and here stops at the missing folder.
    linux = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
    assert linux.returncode == 1 and "does not exist" in linux.stderr


def test_agents_get_the_claude_folder():
    import spawn_env
    base = {"PATH": "/usr/bin", "CLAUDE_CONFIG_DIR": "/opt/state/claude", "DISCORD_BOT_TOKEN": "x"}
    env = spawn_env.build_subprocess_env(base, {}, {})
    assert env["CLAUDE_CONFIG_DIR"] == "/opt/state/claude"
    assert "DISCORD_BOT_TOKEN" not in env
