"""Tests for macOS native (launchd) support, run on Linux with stubs."""
from __future__ import annotations

import os
import plistlib
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import native_launch  # noqa: E402
import native_launchd  # noqa: E402
import native_units  # noqa: E402
import procinfo  # noqa: E402
import procreap  # noqa: E402

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "native_units_linux"


# ---- Linux fixture regression -----------------------------------------------

def test_linux_units_match_pre_change_fixture(monkeypatch):
    monkeypatch.setenv("HOME", "/opt/example-home")
    units = native_units.render(
        "/opt/karakos",
        "/opt/karakos/.venv/bin/python",
        path="/opt/karakos/.venv/bin:/usr/local/bin:/usr/bin:/bin",
    )
    expected_files = sorted(p.name for p in FIXTURE_DIR.iterdir() if p.is_file())
    assert sorted(units.keys()) == expected_files
    for name in expected_files:
        assert units[name] == (FIXTURE_DIR / name).read_text(), f"changed: {name}"


# ---- dashboard_hash ---------------------------------------------------------

def test_dashboard_hash_unchanged_and_works_without_sha256sum(tmp_path):
    dash = tmp_path / "dashboard"
    (dash / "app").mkdir(parents=True)
    (dash / "app" / "page.tsx").write_text("export default function Page() { return null }\n")
    (dash / "package.json").write_text('{"name":"d"}\n')
    (dash / "node_modules").mkdir()
    (dash / "node_modules" / "ignored.js").write_text("ignore")
    (dash / ".next").mkdir()
    (dash / ".next" / "ignored").write_text("ignore")
    (dash / "next-env.d.ts").write_text("ignore")
    (dash / "tsconfig.tsbuildinfo").write_text("ignore")

    # Reference formula matching the pre-change script.
    ref = subprocess.run(
        [
            "bash", "-c",
            "cd \"$1\" && find . \\( -name node_modules -o -name .next \\) -prune -o -type f "
            "! -name next-env.d.ts ! -name '*.tsbuildinfo' -print0 "
            "| LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | awk '{print $1}'",
            "_", str(dash),
        ],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    def run_fn(path_env):
        script = (ROOT / "bin" / "native-install.sh").read_text()
        start = script.index("dashboard_hash() {")
        end = script.index("\n}\n", start) + 3
        fn_src = script[start:end]
        return subprocess.run(
            ["/bin/bash", "-c", f"{fn_src}\ndashboard_hash \"$1\"", "_", str(dash)],
            env={"PATH": path_env}, capture_output=True, text=True, check=True,
        ).stdout.strip()

    with_sha256sum = run_fn("/usr/bin:/bin")
    assert with_sha256sum == ref

    # Fallback path: hide sha256sum and provide shasum.
    if shutil.which("shasum"):
        no_sha = tmp_path / "nosha"
        no_sha.mkdir()
        for tool in ("find", "sort", "xargs", "awk", "shasum"):
            src = shutil.which(tool)
            assert src, tool
            (no_sha / tool).symlink_to(src)
        with_shasum = run_fn(str(no_sha))
        assert with_shasum == ref


# ---- native_launchd ---------------------------------------------------------

def test_launchd_plists_structure_mode_and_no_secrets(tmp_path, monkeypatch):
    home = tmp_path / "karakos"
    (home / "config").mkdir(parents=True)
    secret_val = "super-secret-value-not-in-plist-98765"
    (home / "config" / ".env").write_text(f"AGENT_SERVER_TOKEN={secret_val}\nDASHBOARD_PASSWORD=pw-{secret_val}\n")

    out = tmp_path / "LaunchAgents"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(native_launchd.shutil, "which", lambda n: "/opt/bin/claude" if n == "claude" else None)
    rc = native_launchd.main(["--home", str(home), "--python", "/venv/bin/python", "--out", str(out)])
    assert rc == 0

    resolved_home = str(home.resolve())
    for prog, (_cmd, wd, stop, _extra) in native_units.PROGRAMS.items():
        plist_path = out / f"org.karakos.{prog}.plist"
        assert plist_path.is_file()
        mode = stat.S_IMODE(plist_path.stat().st_mode)
        assert mode == 0o600
        raw = plist_path.read_bytes()
        assert secret_val.encode() not in raw
        data = plistlib.loads(raw)
        assert data["Label"] == f"org.karakos.{prog}"
        assert data["ProgramArguments"] == [
            "/venv/bin/python",
            f"{resolved_home}/lib/native_launch.py",
            prog,
            "--home",
            resolved_home,
        ]
        expected_wd = str(Path(resolved_home) / wd) if wd != "." else resolved_home
        assert data["WorkingDirectory"] == expected_wd
        assert set(data["EnvironmentVariables"].keys()) == {"PATH", "HOME"}
        assert "/opt/bin" in data["EnvironmentVariables"]["PATH"]
        assert "/venv/bin" in data["EnvironmentVariables"]["PATH"]
        assert data["RunAtLoad"] is True
        assert data["KeepAlive"] is True
        assert data["ThrottleInterval"] == 10
        assert data["ExitTimeOut"] == int(stop)
        assert data["ProcessType"] == "Interactive"
        assert data["Umask"] == 63
        assert data["StandardOutPath"] == f"{resolved_home}/logs/native/{prog}.log"
        assert data["StandardErrorPath"] == f"{resolved_home}/logs/native/{prog}.log"


def test_launchd_plists_carry_the_claude_config_dir_only_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/opt/state/claude")
    for raw in native_launchd.render(str(tmp_path), "/venv/bin/python", path="/usr/bin").values():
        assert plistlib.loads(raw)["EnvironmentVariables"]["CLAUDE_CONFIG_DIR"] == "/opt/state/claude"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    for raw in native_launchd.render(str(tmp_path), "/venv/bin/python", path="/usr/bin").values():
        assert "CLAUDE_CONFIG_DIR" not in plistlib.loads(raw)["EnvironmentVariables"]


def test_launchd_fails_without_claude(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(native_launchd.shutil, "which", lambda _n: None)
    out = tmp_path / "LaunchAgents"
    assert native_launchd.main(["--home", str(tmp_path), "--out", str(out)]) == 1
    assert "claude" in capsys.readouterr().err
    assert not out.exists()


# ---- native_launch env parsing ----------------------------------------------

def test_parse_env_text_variants():
    text = """
# comment line
; semicolon comment
PLAIN=hello world
HASH_IN_VAL=abc#def
EQ_IN_VAL=a=b=c
SINGLE='single # = $(echo nope)'
DOUBLE="double \\"quoted\\" \\nline $(id)"
CMD_SUBST=$(touch /tmp/should-never-run)
export EXPORTED=yes
"""
    parsed = native_launch.parse_env_text(text)
    assert parsed["PLAIN"] == "hello world"
    assert parsed["HASH_IN_VAL"] == "abc#def"
    assert parsed["EQ_IN_VAL"] == "a=b=c"
    assert parsed["SINGLE"] == "single # = $(echo nope)"
    assert parsed["DOUBLE"] == 'double "quoted" \\nline $(id)'
    assert parsed["CMD_SUBST"] == "$(touch /tmp/should-never-run)"
    assert "EXPORTED" not in parsed


@pytest.mark.parametrize("line, expected", [
    (r"B=a\b", "ab"),
    (r'C="x\ny\"z\$q"', r'x\ny"z$q'),
    ("D=it's", "it's"),
    ("E=foo bar   ", "foo bar"),
    ("""F='p'q"r\"""", 'pq"r"'),
    ("G=a#b", "a#b"),
    ('H="a b" c', "a bc"),
    (r"J=\'", "'"),
    (" K = sp", "sp"),
])
def test_parse_env_text_systemd_table(line, expected):
    parsed = native_launch.parse_env_text(line)
    key = line.partition("=")[0].strip()
    assert parsed[key] == expected


@pytest.mark.parametrize("line", [";L=1", "#L=1", "export L=1"])
def test_parse_env_text_ignores_comments_and_export(line):
    assert native_launch.parse_env_text(line) == {}


def test_load_runtime_env_precedence_and_missing_files(tmp_path):
    home = tmp_path / "app"
    (home / "config").mkdir(parents=True)
    # Missing files produce only forced roots.
    env_missing = native_launch.load_runtime_env(home, base_env={"KEEP": "1"})
    assert env_missing["KEEP"] == "1"
    assert env_missing["WORKSPACE_ROOT"] == str(home.resolve())
    assert env_missing["KARAKOS_HOME"] == str(home.resolve())

    (home / "config" / "agent-ids.filtered").write_text("LOG_LEVEL=debug\nSHARED=from_ids\n")
    (home / "config" / ".env").write_text(
        "SHARED=from_env\nWORKSPACE_ROOT=/stale/workspace\nKARAKOS_HOME=/stale/home\n"
    )
    env = native_launch.load_runtime_env(home, base_env={})
    assert env["LOG_LEVEL"] == "debug"
    assert env["SHARED"] == "from_env"
    assert env["WORKSPACE_ROOT"] == str(home.resolve())
    assert env["KARAKOS_HOME"] == str(home.resolve())


def test_build_command_dashboard_bind():
    cmd_plain, wd = native_launch.build_command("dashboard", "/opt/k", {"DASHBOARD_PORT": "3123"})
    assert cmd_plain == ["npx", "next", "start", "-p", "3123"]
    assert wd.endswith("/dashboard")
    cmd_bind, _ = native_launch.build_command(
        "dashboard", "/opt/k", {"DASHBOARD_PORT": "3123", "DASHBOARD_BIND": "127.0.0.1"}
    )
    assert cmd_bind == ["npx", "next", "start", "-p", "3123", "-H", "127.0.0.1"]


# ---- dashboard port sweep ---------------------------------------------------

def test_dashboard_port_sweep_leaves_foreign_listener_alone(tmp_path, capsys):
    home = tmp_path / "karakos"
    (home / "dashboard").mkdir(parents=True)
    killed: list[tuple[int, int]] = []

    def fake_run(cmd, **kwargs):
        if "-sTCP:LISTEN" in cmd:
            return SimpleNamespace(returncode=0, stdout="111\n222\n")
        if "111" in cmd:
            return SimpleNamespace(returncode=0, stdout="p111\nn/some/other/project\n")
        if "222" in cmd:
            return SimpleNamespace(returncode=0, stdout=f"p222\nn{(home / 'dashboard').resolve()}\n")
        raise AssertionError(cmd)

    def fake_kill(pid, sig):
        killed.append((pid, sig))
        if sig == 0:
            raise ProcessLookupError

    stopped = native_launch.sweep_dashboard_port(home, "3000", run_fn=fake_run, kill_fn=fake_kill, sleep_fn=lambda _: None)
    assert stopped == [222]
    assert all(pid != 111 for pid, _ in killed)
    err = capsys.readouterr().err
    assert "3000" in err and "111" in err


# ---- procreap without /proc -------------------------------------------------

def test_procreap_without_proc_kills_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(procinfo, "PROC", tmp_path / "no-such-proc")
    assert procreap.snapshot_tree(12345) == {}
    assert procreap._same(12345, None) is False
    assert procreap.find_orphans([]) == {}


# ---- native-service.sh on fake Darwin ---------------------------------------

def _setup_fake_darwin(tmp_path, gui_ok=True, running=True):
    ws = tmp_path / "ws"
    (ws / "bin" / "lib").mkdir(parents=True)
    (ws / "lib").mkdir(parents=True)
    (ws / "config").mkdir(parents=True)
    shutil.copy(ROOT / "bin" / "native-service.sh", ws / "bin" / "native-service.sh")
    shutil.copy(ROOT / "bin" / "lib" / "paths.sh", ws / "bin" / "lib" / "paths.sh")
    shutil.copy(ROOT / "lib" / "native_units.py", ws / "lib" / "native_units.py")
    shutil.copy(ROOT / "lib" / "native_launchd.py", ws / "lib" / "native_launchd.py")
    shutil.copy(ROOT / "lib" / "native_launch.py", ws / "lib" / "native_launch.py")

    stub = tmp_path / "stub"
    stub.mkdir()
    log = tmp_path / "launchctl.log"
    state_dir = tmp_path / "lstate"
    state_dir.mkdir()

    (stub / "uname").write_text("#!/bin/sh\necho Darwin\n")
    (stub / "uname").chmod(0o755)
    (stub / "claude").write_text("#!/bin/sh\necho claude 0.0.0\n")
    (stub / "claude").chmod(0o755)
    (stub / "launchctl").write_text(f"""#!/bin/bash
echo "$@" >> "{log}"
case "$1" in
  print)
    target="$2"
    if [[ "$target" =~ ^gui/[0-9]+$ ]]; then
      exit {0 if gui_ok else 1}
    fi
    if [[ "$target" =~ ^user/[0-9]+$ ]]; then
      exit 0
    fi
    label="${{target##*/}}"
    if [ -f "{state_dir}/$label" ]; then
      echo "$label = {{"
      echo "    state = {'running' if running else 'waiting'}"
      echo "    pid = 4242"
      echo "}}"
      exit 0
    fi
    exit 113
    ;;
  bootstrap)
    plist="$3"
    label="$(basename "$plist" .plist)"
    touch "{state_dir}/$label"
    exit 0
    ;;
  bootout)
    target="$2"
    label="${{target##*/}}"
    rm -f "{state_dir}/$label"
    exit 0
    ;;
esac
exit 0
""")
    (stub / "launchctl").chmod(0o755)

    plist_dir = tmp_path / "LaunchAgents"
    env = {
        "PATH": f"{stub}:{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "KARAKOS_HOME": str(ws),
        "KARAKOS_LAUNCHD_DIR": str(plist_dir),
    }
    return ws, plist_dir, log, state_dir, env


@pytest.mark.parametrize("verb", ["start", "restart"])
def test_native_service_without_a_screen_session_says_to_sign_in(tmp_path, verb):
    """launchd refuses a LaunchAgent in an account that is only reached by SSH."""
    ws, plist_dir, log, _state_dir, env = _setup_fake_darwin(tmp_path, gui_ok=False)
    svc = str(ws / "bin" / "native-service.sh")
    assert subprocess.run(["bash", svc, "install"], env=env, capture_output=True).returncode == 0

    r = subprocess.run(["bash", svc, verb], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "not signed in at this Mac's screen" in r.stderr
    assert "bootstrap" not in log.read_text()

    r = subprocess.run(["bash", svc, "uninstall"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not list(plist_dir.glob("*.plist"))


def test_native_service_darwin_verbs(tmp_path):
    expected_domain_prefix = "gui/"
    ws, plist_dir, log, _state_dir, env = _setup_fake_darwin(tmp_path, running=True)
    svc = str(ws / "bin" / "native-service.sh")

    r = subprocess.run(["bash", svc, "install"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for prog in native_units.PROGRAMS:
        assert (plist_dir / f"org.karakos.{prog}.plist").is_file()

    r = subprocess.run(["bash", svc, "start"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert f"bootstrap {expected_domain_prefix}" in log.read_text()

    r = subprocess.run(["bash", svc, "status"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "org.karakos.agent-server: running (pid 4242)" in r.stdout

    r = subprocess.run(["bash", svc, "restart"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert f"bootout {expected_domain_prefix}" in log.read_text()

    r = subprocess.run(["bash", svc, "stop"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

    r = subprocess.run(["bash", svc, "status"], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "not loaded" in r.stdout

    r = subprocess.run(["bash", svc, "uninstall"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Kept:" in r.stdout
    for prog in native_units.PROGRAMS:
        assert not (plist_dir / f"org.karakos.{prog}.plist").exists()


def test_native_service_refuses_and_keeps_other_checkout_plist(tmp_path):
    ws, plist_dir, _log, _state_dir, env = _setup_fake_darwin(tmp_path)
    plist_dir.mkdir(parents=True)
    other = "/opt/other-karakos"
    foreign = plist_dir / "org.karakos.relay.plist"
    foreign.write_bytes(plistlib.dumps({
        "Label": "org.karakos.relay",
        "ProgramArguments": ["python3", f"{other}/lib/native_launch.py", "relay", "--home", other],
    }))
    svc = str(ws / "bin" / "native-service.sh")

    r = subprocess.run(["bash", svc, "install"], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert other in r.stderr

    r = subprocess.run(["bash", svc, "uninstall"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert foreign.exists()
    assert other in r.stdout


@pytest.mark.parametrize("verb", ["start", "stop", "restart", "status"])
def test_native_service_darwin_verbs_refuse_other_checkout(tmp_path, verb):
    ws, plist_dir, log, _state_dir, env = _setup_fake_darwin(tmp_path)
    plist_dir.mkdir(parents=True)
    other = "/opt/other-karakos"
    foreign = plist_dir / "org.karakos.relay.plist"
    foreign.write_bytes(plistlib.dumps({
        "Label": "org.karakos.relay",
        "ProgramArguments": ["python3", f"{other}/lib/native_launch.py", "relay", "--home", other],
    }))
    svc = str(ws / "bin" / "native-service.sh")

    r = subprocess.run(["bash", svc, verb], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert other in r.stderr
    assert foreign.exists()
    assert not log.exists() or "bootstrap" not in log.read_text()
    assert not log.exists() or "bootout" not in log.read_text()


def test_native_service_linux_uninstall_only_removes_owned_generated_units(tmp_path):
    ws = tmp_path / "ws"
    (ws / "bin" / "lib").mkdir(parents=True)
    (ws / "lib").mkdir(parents=True)
    (ws / "config").mkdir(parents=True)
    shutil.copy(ROOT / "bin" / "native-service.sh", ws / "bin" / "native-service.sh")
    shutil.copy(ROOT / "bin" / "lib" / "paths.sh", ws / "bin" / "lib" / "paths.sh")
    shutil.copy(ROOT / "lib" / "native_units.py", ws / "lib" / "native_units.py")

    stub = tmp_path / "stub"
    stub.mkdir()
    ctl_log = tmp_path / "systemctl.log"
    (stub / "uname").write_text("#!/bin/sh\necho Linux\n")
    (stub / "uname").chmod(0o755)
    (stub / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> "{ctl_log}"\nexit 0\n')
    (stub / "systemctl").chmod(0o755)

    unit_dir = tmp_path / "xdg" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    resolved_ws = str(ws.resolve())
    other_ws = "/opt/other-karakos"

    # Owned unit for this checkout.
    owned = unit_dir / "karakos-agent-server.service"
    owned.write_text(f"[Service]\nEnvironment=KARAKOS_HOME={resolved_ws}\n")
    # Generated unit name belonging to another checkout.
    foreign = unit_dir / "karakos-relay.service"
    foreign.write_text(f"[Service]\nEnvironment=KARAKOS_HOME={other_ws}\n")
    # Unrelated unit matching karakos-*.service.
    unrelated = unit_dir / "karakos-other.service"
    unrelated.write_text(f"[Service]\nEnvironment=KARAKOS_HOME={resolved_ws}\n")
    # Target unit (must be kept while another checkout's unit remains).
    target = unit_dir / "karakos.target"
    target.write_text("[Unit]\nDescription=Karakos\n")

    env = {
        "PATH": f"{stub}:{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
        "KARAKOS_HOME": str(ws),
    }
    r = subprocess.run(["bash", str(ws / "bin" / "native-service.sh"), "uninstall"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not owned.exists()
    assert foreign.exists()
    assert unrelated.exists()
    assert target.exists()
    assert "karakos-relay.service" in r.stdout
    assert "karakos-other.service" in r.stdout
    assert "karakos.target" in r.stdout
    calls = ctl_log.read_text() if ctl_log.exists() else ""
    assert "karakos-agent-server.service" in calls
    assert "karakos-relay.service" not in calls
    assert "karakos-other.service" not in calls


def test_native_service_darwin_uninstall_keeps_plist_when_still_loaded(tmp_path):
    ws, plist_dir, _log, state_dir, env = _setup_fake_darwin(tmp_path, running=True)
    plist_dir.mkdir(parents=True)
    resolved_ws = str(ws.resolve())
    plist = plist_dir / "org.karakos.scheduler.plist"
    plist.write_bytes(plistlib.dumps({
        "Label": "org.karakos.scheduler",
        "ProgramArguments": ["python3", f"{resolved_ws}/lib/native_launch.py", "scheduler", "--home", resolved_ws],
    }))
    (state_dir / "org.karakos.scheduler").write_text("stuck")

    # Make bootout a no-op so the job stays loaded.
    stub_ctl = Path(env["PATH"].split(":")[0]) / "launchctl"
    stub_ctl.write_text(stub_ctl.read_text().replace(
        f'rm -f "{state_dir}/$label"', 'true'
    ))
    # Replace sleep in PATH with a no-op so timeout+5s completes instantly.
    stub_sleep = Path(env["PATH"].split(":")[0]) / "sleep"
    stub_sleep.write_text("#!/bin/sh\nexit 0\n")
    stub_sleep.chmod(0o755)

    r = subprocess.run(["bash", str(ws / "bin" / "native-service.sh"), "uninstall"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert plist.exists()
    assert "org.karakos.scheduler" in r.stderr


# ---- procinfo / procreap ps fallback ---------------------------------------

def test_procinfo_ps_fallback_recorded_output(tmp_path, monkeypatch):
    monkeypatch.setattr(procinfo, "PROC", tmp_path / "no-such-proc")
    sample = (
        "  101     1   101 Ss   Sat Dec 26 23:00:00 2026 /sbin/launchd\n"
        "  202   101   202 S+   Sat Dec 26 23:01:00 2026 python3 app.py --token=abc123def456ghi789jkl012\n"
        "  bad line that cannot be parsed\n"
        "  303   202   202 Z    Sat Dec 26 23:02:00 2026 (defunct)\n"
    )
    monkeypatch.setattr(
        procinfo.subprocess, "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=sample),
    )
    assert procinfo.all_pids() == [101, 202, 303]
    assert procinfo.ppid(202) == 101
    assert procinfo.pgrp(202) == 202
    assert procinfo.proc_state(202) == "S"
    assert procinfo.alive(202) is True
    assert procinfo.alive(303) is False
    assert isinstance(procinfo.starttime(202), int)
    assert procinfo.age_s(202) is not None and procinfo.age_s(202) >= 0
    assert "abc123def456ghi789jkl012" not in procinfo.argv(202)
    assert "--token=***" in procinfo.argv(202)
    assert procinfo.environ(202) == {}
    assert procinfo.walk_tree(101) == [202, 303]
    assert procinfo.starttime(999999) is None


def test_procreap_real_ps_fallback_reaps_child_and_grandchild(tmp_path, monkeypatch):
    """Force the ps fallback even on Linux by pointing procinfo.PROC elsewhere."""
    monkeypatch.setattr(procinfo, "PROC", tmp_path / "no-such-proc")
    f = tmp_path / "grandchild.pid"
    root = subprocess.Popen(
        ["sh", "-c", f"sleep 300 & echo $! > {f}; sleep 300"],
        start_new_session=True,
    )
    grandchild = None
    try:
        for _ in range(100):
            if f.exists() and f.read_text().strip():
                grandchild = int(f.read_text().strip())
                break
            import time as _time
            _time.sleep(0.05)
        assert grandchild is not None
        snap = procreap.snapshot_tree(root.pid)
        assert root.pid in snap
        assert grandchild in snap

        # Must never snapshot or signal self or parent.
        assert procreap.snapshot_tree(os.getpid()) == {} or os.getpid() not in procreap.reap({os.getpid(): procinfo.starttime(os.getpid())})["termed"]
        assert procreap.snapshot_tree(os.getppid()) == {}

        res = procreap.reap(snap, grace=1.0)
        assert root.pid in res["termed"] or root.pid in res["killed"]
        root.wait(timeout=5)
        import time as _time
        for _ in range(60):
            if not procinfo.alive(grandchild):
                break
            _time.sleep(0.05)
        assert not procinfo.alive(root.pid)
        assert not procinfo.alive(grandchild)
        assert procinfo.alive(os.getpid())
        assert procinfo.alive(os.getppid())
    finally:
        for pid in (grandchild, root.pid):
            if pid:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
        try:
            root.wait(timeout=2)
        except Exception:
            pass


# ---- native_launch log rotation --------------------------------------------

def test_rotate_log_if_needed_rotates_only_matching_fd(tmp_path):
    log = tmp_path / "relay.log"
    log.write_bytes(b"x" * 200)
    old_bak = tmp_path / "relay.log.1"
    old_bak.write_bytes(b"old")

    fd = os.open(log, os.O_WRONLY | os.O_APPEND)
    try:
        rotated = native_launch.rotate_log_if_needed(log, max_bytes=100, fd=fd)
        assert rotated is True
        assert old_bak.read_bytes() == b"x" * 200
        assert log.exists()
        assert log.stat().st_size == 0
        assert stat.S_IMODE(log.stat().st_mode) == 0o600
        os.write(fd, b"after")
        assert log.read_bytes() == b"after"
    finally:
        os.close(fd)

    # Different file on fd must NOT rotate.
    other = tmp_path / "other.log"
    other.write_bytes(b"y" * 200)
    log.write_bytes(b"z" * 200)
    fd2 = os.open(other, os.O_WRONLY | os.O_APPEND)
    try:
        assert native_launch.rotate_log_if_needed(log, max_bytes=100, fd=fd2) is False
        assert log.read_bytes() == b"z" * 200
    finally:
        os.close(fd2)


# ---- bin/lib/timeout.sh fallback -------------------------------------------

def test_timeout_sh_fallback_without_timeout_binary(tmp_path):
    py = shutil.which("python3")
    assert py
    no_timeout = tmp_path / "bin"
    no_timeout.mkdir()
    (no_timeout / "python3").symlink_to(py)
    sh = shutil.which("sh")
    if sh:
        (no_timeout / "sh").symlink_to(sh)
    sleep_bin = shutil.which("sleep")
    if sleep_bin:
        (no_timeout / "sleep").symlink_to(sleep_bin)

    timeout_sh = ROOT / "bin" / "lib" / "timeout.sh"
    bash_bin = shutil.which("bash") or "/bin/bash"
    env = {"PATH": str(no_timeout)}

    # Exit code passed through.
    r = subprocess.run([bash_bin, str(timeout_sh), "5", "sh", "-c", "exit 7"], env=env)
    assert r.returncode == 7

    # Stdin arrives.
    r = subprocess.run(
        [bash_bin, str(timeout_sh), "5", "python3", "-c", "import sys; sys.stdout.write(sys.stdin.read())"],
        input="hello-stdin", text=True, capture_output=True, env=env,
    )
    assert r.returncode == 0
    assert r.stdout == "hello-stdin"

    # Timeout returns 124 and stops grandchild.
    pidfile = tmp_path / "gc.pid"
    r = subprocess.run(
        [bash_bin, str(timeout_sh), "1", "sh", "-c", f"sleep 300 & echo $! > {pidfile}; sleep 300"],
        env=env, capture_output=True, text=True, timeout=15,
    )
    assert r.returncode == 124
    gc_pid = int(pidfile.read_text().strip())
    import time as _time
    for _ in range(40):
        try:
            os.kill(gc_pid, 0)
        except ProcessLookupError:
            break
        _time.sleep(0.05)
    with pytest.raises(ProcessLookupError):
        os.kill(gc_pid, 0)


def test_timeout_sh_fallback_kills_a_grandchild_that_ignores_term(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name in ("python3", "sh", "sleep"):
        (bindir / name).symlink_to(shutil.which(name))
    pidfile = tmp_path / "gc.pid"
    # The shell ends on TERM; its child ignores TERM.
    child = "trap '' TERM; echo $$ > '%s'; while :; do sleep 1; done" % pidfile
    r = subprocess.run(
        [shutil.which("bash"), str(ROOT / "bin/lib/timeout.sh"), "1", "sh", "-c",
         'sh -c "$1" & wait', "_", child],
        env={"PATH": str(bindir)}, timeout=20)
    assert r.returncode == 124
    gc_pid = int(pidfile.read_text().strip())
    import time as _time
    for _ in range(40):
        try:
            os.kill(gc_pid, 0)
        except ProcessLookupError:
            return
        _time.sleep(0.05)
    os.kill(gc_pid, 9)
    pytest.fail("the grandchild that ignored TERM is still running")


# ---- self-reload on fake Darwin --------------------------------------------

def test_self_reload_darwin_uses_detached_python_without_token_in_argv(tmp_path):
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "uname").write_text("#!/bin/sh\necho Darwin\n")
    (stub / "uname").chmod(0o755)
    ws = tmp_path / "ws"
    ws.mkdir()
    secret = "tok-mac-secret-999"
    env = dict(os.environ, PATH=f"{stub}:{os.environ['PATH']}",
               KARAKOS_HOME=str(ws), AGENT_SERVER_TOKEN=secret, AGENT_SERVER_PORT="18999")
    r = subprocess.run(["bash", str(ROOT / "bin" / "self-reload.sh"), "helper"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    unit = r.stdout.strip()
    assert unit.startswith("karakos-self-reload-")
    assert secret not in unit
    assert (ws / "logs" / "native").is_dir()
