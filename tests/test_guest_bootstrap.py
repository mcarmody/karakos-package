import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = ROOT / "bin" / "vm" / "guest-bootstrap.sh"
STATUS = ROOT / "bin" / "vm" / "guest-status.sh"
UNIT = ROOT / "vm" / "karakos-setup.service"
NATIVE_INSTALL = ROOT / "bin" / "native-install.sh"

APT_PACKAGES = [
    "git", "jq", "curl", "ca-certificates", "openssl", "lsof", "psmisc", "gh",
    "python3", "python3-venv", "python3-pip", "python3-dev", "build-essential", "python3-yaml", "dbus-user-session",
]


@pytest.mark.parametrize("script", [BOOTSTRAP, STATUS, NATIVE_INSTALL])
def test_shell_syntax(script):
    r = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_scripts_are_executable():
    assert os.access(BOOTSTRAP, os.X_OK)
    assert os.access(STATUS, os.X_OK)


def test_unit_template_contents():
    text = UNIT.read_text()
    assert "bin/setup-server.py" in text
    assert "ConditionPathExists=!%h/karakos/config/.env" in text
    assert "WantedBy=default.target" in text


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _dash_hash(dash: Path) -> str:
    """The shipped shell function, so the test and the scripts cannot drift apart."""
    text = NATIVE_INSTALL.read_text()
    func = text[text.index("dashboard_hash() {"):].split("\n}\n", 1)[0] + "\n}\n"
    out = subprocess.run(["bash", "-c", func + 'dashboard_hash "$1"', "_", str(dash)],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert len(out) == 64
    return out


def _write_stub(bin_dir: Path, name: str, body: str) -> None:
    p = bin_dir / name
    p.write_text("#!/usr/bin/env bash\n" + body)
    p.chmod(0o755)


def _setup_fake_env(tmp_path: Path, **opts):
    """Build a fake PATH environment and directory layout for guest-bootstrap.sh."""
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    log = tmp_path / "calls.log"
    keyrings = tmp_path / "keyrings"
    sources = tmp_path / "sources.list.d"
    linger = tmp_path / "linger"
    user_home = tmp_path / "home" / "karakos"
    app_dir = user_home / "karakos"
    linger.mkdir(parents=True)
    user_home.mkdir(parents=True)

    uid = opts.get("uid", 0)
    user_exists = opts.get("user_exists", True)
    all_pkgs = opts.get("all_pkgs", True)
    missing_pkgs = set(opts.get("missing_pkgs", []))
    node_ver = opts.get("node_ver", "v22.12.0")
    has_node = opts.get("has_node", True)
    has_claude = opts.get("has_claude", True)
    curl_rc = opts.get("curl_rc", 0)

    _write_stub(fakebin, "id", f"""
if [ "${{1:-}}" = "-u" ] && [ -z "${{2:-}}" ]; then
    echo "{uid}"
    exit 0
fi
if [ "${{1:-}}" = "-u" ] && [ "${{2:-}}" = "karakos" ]; then
    if [ "{1 if user_exists else 0}" = "1" ]; then
        echo "1000"
        exit 0
    fi
    exit 1
fi
echo "{uid}"
""")

    _write_stub(fakebin, "getent", f"""
if [ "${{1:-}}" = "passwd" ] && [ "${{2:-}}" = "karakos" ]; then
    echo "karakos:x:1000:1000::${{KARAKOS_TEST_USER_HOME}}:/bin/bash"
    exit 0
fi
exit 2
""")

    missing_list = " ".join(sorted(missing_pkgs))
    _write_stub(fakebin, "dpkg-query", f"""
pkg="${{@: -1}}"
for m in {missing_list}; do
    if [ "$pkg" = "$m" ]; then
        exit 1
    fi
done
if [ "{1 if all_pkgs else 0}" = "1" ]; then
    echo "install ok installed"
    exit 0
fi
exit 1
""")

    _write_stub(fakebin, "apt-get", f'echo "apt-get $*" >> "{log}"\nexit 0\n')

    _write_stub(fakebin, "curl", f"""
echo "curl $*" >> "{log}"
if [ "{curl_rc}" != "0" ]; then
    exit {curl_rc}
fi
out=""
while [ "$#" -gt 0 ]; do
    if [ "$1" = "-o" ]; then out="$2"; shift 2; else shift; fi
done
[ -n "$out" ] && echo "FAKE-KEY" > "$out"
exit 0
""")

    if has_node:
        _write_stub(fakebin, "node", f'echo "{node_ver}"\n')

    _write_stub(fakebin, "npm", f'echo "npm $*" >> "{log}"\nexit 0\n')

    if has_claude:
        _write_stub(fakebin, "claude", 'echo "claude 1.0.0"\n')

    _write_stub(fakebin, "useradd", f'echo "useradd $*" >> "{log}"\nexit 0\n')
    _write_stub(fakebin, "passwd", f'echo "passwd $*" >> "{log}"\nexit 0\n')
    _write_stub(fakebin, "loginctl", f'echo "loginctl $*" >> "{log}"\nexit 0\n')
    _write_stub(fakebin, "chown", "exit 0\n")

    _write_stub(fakebin, "runuser", """
while [ "$#" -gt 0 ]; do
    if [ "$1" = "--" ]; then shift; break; fi
    shift
done
exec "$@"
""")

    _write_stub(fakebin, "git", f"""
echo "git $*" >> "{log}"
if [ "${{1:-}}" = "clone" ]; then
    dest="${{@: -1}}"
    mkdir -p "$dest/.git"
fi
exit 0
""")

    _write_stub(fakebin, "python3", f"""
echo "python3 $*" >> "{log}"
if [ "${{1:-}}" = "-m" ] && [ "${{2:-}}" = "venv" ]; then
    mkdir -p "$3/bin"
    printf '#!/usr/bin/env bash\\nexit 0\\n' > "$3/bin/python3"
    chmod +x "$3/bin/python3"
    printf '#!/usr/bin/env bash\\necho "pip $*" >> "{log}"\\nexit 0\\n' > "$3/bin/pip"
    chmod +x "$3/bin/pip"
fi
exit 0
""")

    _write_stub(fakebin, "systemctl", f'echo "systemctl $*" >> "{log}"\nexit 0\n')

    # Keep only minimal standard utilities on PATH after fakebin so real host
    # node/claude/dpkg do not mask the fake environment.
    std_bin = tmp_path / "stdbin"
    std_bin.mkdir()
    for tool in ("bash", "sh", "grep", "sed", "awk", "cat", "mkdir", "chmod", "cp", "rm", "dirname", "cut", "tr", "tail", "env", "sha256sum", "find", "sort", "xargs", "seq", "printf", "sleep"):
        real = shutil.which(tool)
        if real:
            os.symlink(real, std_bin / tool)

    env = {
        "PATH": f"{fakebin}:{std_bin}",
        "HOME": str(tmp_path),
        "KARAKOS_HOME": str(app_dir),
        "KARAKOS_USER": "karakos",
        "KARAKOS_TEST_USER_HOME": str(user_home),
        "KARAKOS_KEYRINGS_DIR": str(keyrings),
        "KARAKOS_APT_SOURCES_DIR": str(sources),
        "KARAKOS_LINGER_DIR": str(linger),
        "KARAKOS_RETRY_DELAY": "0",
        "KARAKOS_BUS_WAIT": "0",
    }
    return env, log, app_dir, user_home, keyrings, sources, linger


def _populate_cloned_repo(app_dir: Path, with_setup_server: bool = False, with_env: bool = False,
                          with_py_stamp: bool = False, with_dash_stamp: bool = False):
    (app_dir / ".git").mkdir(parents=True, exist_ok=True)
    req = app_dir / "requirements.txt"
    req.write_text("pyyaml==6.0\n")
    venv_bin = app_dir / ".venv" / "bin"
    venv_bin.mkdir(parents=True, exist_ok=True)
    py = venv_bin / "python3"
    py.write_text("#!/usr/bin/env bash\nexit 0\n")
    py.chmod(0o755)
    pip = venv_bin / "pip"
    pip.write_text("#!/usr/bin/env bash\nexit 0\n")
    pip.chmod(0o755)
    if with_py_stamp:
        (app_dir / ".venv" / ".requirements.sha256").write_text(_sha256(req) + "\n")

    dash = app_dir / "dashboard"
    dash.mkdir(parents=True, exist_ok=True)
    lock = dash / "package-lock.json"
    lock.write_text('{"name":"dash"}\n')
    if with_dash_stamp:
        nxt = dash / ".next"
        nxt.mkdir(parents=True, exist_ok=True)
        (nxt / "BUILD_ID").write_text("abc123\n")
        (nxt / ".karakos-build.sha256").write_text(_dash_hash(dash) + "\n")

    if with_setup_server:
        (app_dir / "bin").mkdir(parents=True, exist_ok=True)
        (app_dir / "bin" / "setup-server.py").write_text("# stub\n")
        (app_dir / "vm").mkdir(parents=True, exist_ok=True)
        shutil.copy(UNIT, app_dir / "vm" / "karakos-setup.service")

    if with_env:
        (app_dir / "config").mkdir(parents=True, exist_ok=True)
        (app_dir / "config" / ".env").write_text("DASHBOARD_PORT=3000\n")


def _calls(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


def test_refuses_non_root(tmp_path):
    env, _, _, _, _, _, _ = _setup_fake_env(tmp_path, uid=1000)
    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "root" in r.stderr.lower()


def test_all_steps_skip_when_already_done(tmp_path):
    env, log, app_dir, _, _, _, linger = _setup_fake_env(tmp_path)
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True)

    r = subprocess.run(["bash", str(BOOTSTRAP), "--progress-json"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    events = [json.loads(line) for line in r.stdout.splitlines()]
    # Setup is not done, so the clone is brought up to date and nothing else runs.
    assert _calls(log) == [f"git -C {app_dir} fetch -q origin main",
                           f"git -C {app_dir} merge -q --ff-only FETCH_HEAD"]

    log.write_text("")
    (app_dir / "config").mkdir(exist_ok=True)
    (app_dir / "config" / ".env").write_text("X=1\n")
    r = subprocess.run(["bash", str(BOOTSTRAP), "--progress-json"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert _calls(log) == []

    assert events
    for ev in events:
        assert {"step", "status", "text", "percent"} <= set(ev.keys())
        assert ev["status"] == "done"
    assert any(ev["text"] == "setup server not in this version" for ev in events)


def test_installs_missing_apt_packages_only(tmp_path):
    env, log, app_dir, _, _, _, linger = _setup_fake_env(tmp_path, missing_pkgs=["jq", "lsof"])
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    calls = _calls(log)
    assert "apt-get update -qq" in calls
    install_calls = [c for c in calls if c.startswith("apt-get install")]
    assert len(install_calls) == 1
    assert "jq" in install_calls[0] and "lsof" in install_calls[0]
    assert "git" not in install_calls[0]


def test_installs_node_22_with_signed_apt_source(tmp_path):
    env, log, app_dir, _, keyrings, sources, linger = _setup_fake_env(
        tmp_path, has_node=True, node_ver="v20.11.0"
    )
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (keyrings / "nodesource.asc").exists()
    src_text = (sources / "nodesource.list").read_text()
    assert "signed-by=" in src_text and "node_22.x" in src_text
    assert any(c.startswith("curl ") and "nodesource-repo.gpg.key" in c for c in _calls(log))
    assert any(c == "apt-get install -y -qq nodejs" for c in _calls(log))


def test_installs_claude_cli_when_missing(tmp_path):
    env, log, app_dir, _, _, _, linger = _setup_fake_env(tmp_path, has_claude=False)
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "npm install -g @anthropic-ai/claude-code" in _calls(log)


def test_creates_user_without_sudo_and_enables_linger(tmp_path):
    env, log, app_dir, _, _, _, _ = _setup_fake_env(tmp_path, user_exists=False)
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    calls = _calls(log)
    useradd_calls = [c for c in calls if c.startswith("useradd ")]
    assert len(useradd_calls) == 1
    assert "sudo" not in useradd_calls[0]
    assert "passwd -l karakos" in calls
    assert "loginctl enable-linger karakos" in calls


def test_clones_and_builds_when_absent(tmp_path):
    env, log, app_dir, _, _, _, linger = _setup_fake_env(tmp_path)
    (linger / "karakos").write_text("")
    env["KARAKOS_REPO_URL"] = "https://example.invalid/repo.git"
    env["KARAKOS_BRANCH"] = "develop"

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    calls = _calls(log)
    assert any(c.startswith("git clone --branch develop --single-branch https://example.invalid/repo.git ") for c in calls)
    assert any(c.startswith("python3 -m venv ") for c in calls)


def test_reinstalls_deps_and_rebuilds_dashboard_when_stamps_missing(tmp_path):
    env, log, app_dir, _, _, _, linger = _setup_fake_env(tmp_path)
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=False, with_dash_stamp=False)
    pip = app_dir / ".venv" / "bin" / "pip"
    pip.write_text(f'#!/usr/bin/env bash\necho "pip $*" >> "{log}"\nexit 0\n')
    pip.chmod(0o755)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    calls = _calls(log)
    assert any(c.startswith("pip install -q -r ") for c in calls)
    assert any(c.startswith("npm ci ") for c in calls)
    assert any(c.startswith("npm run build") for c in calls)
    assert (app_dir / ".venv" / ".requirements.sha256").exists()
    assert (app_dir / "dashboard" / ".next" / ".karakos-build.sha256").exists()


def test_setup_server_installs_and_starts_when_present(tmp_path):
    env, log, app_dir, user_home, _, _, linger = _setup_fake_env(tmp_path)
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True, with_setup_server=True)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (user_home / ".config" / "systemd" / "user" / "karakos-setup.service").exists()
    calls = _calls(log)
    assert "systemctl --user daemon-reload" in calls
    assert "systemctl --user enable --now karakos-setup.service" in calls


def test_setup_server_skipped_when_env_exists_or_flag_given(tmp_path):
    env, log, app_dir, user_home, _, _, linger = _setup_fake_env(tmp_path)
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True,
                          with_setup_server=True, with_env=True)

    r = subprocess.run(["bash", str(BOOTSTRAP)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not any(c.startswith("systemctl ") for c in _calls(log))

    (app_dir / "config" / ".env").unlink()
    r = subprocess.run(["bash", str(BOOTSTRAP), "--no-setup-server"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert not any(c.startswith("systemctl ") for c in _calls(log))


def test_download_failure_retried_three_times(tmp_path):
    env, log, app_dir, _, _, _, linger = _setup_fake_env(
        tmp_path, has_node=False, curl_rc=22
    )
    (linger / "karakos").write_text("")
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=True)

    r = subprocess.run(["bash", str(BOOTSTRAP), "--progress-json"], env=env, capture_output=True, text=True)
    assert r.returncode == 5
    curl_calls = [c for c in _calls(log) if c.startswith("curl ")]
    assert len(curl_calls) == 4  # 1 initial attempt + 3 retries
    assert "three retries" in r.stderr.lower()
    events = [json.loads(line) for line in r.stdout.splitlines()]
    assert events[-1]["status"] == "failed"
    assert events[-1]["step"] == "node"


def test_unknown_option_exits_2(tmp_path):
    env, _, _, _, _, _, _ = _setup_fake_env(tmp_path)
    r = subprocess.run(["bash", str(BOOTSTRAP), "--bogus"], env=env, capture_output=True, text=True)
    assert r.returncode == 2


def test_guest_status_states(tmp_path):
    app_dir = tmp_path / "karakos"
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    _write_stub(fakebin, "id", "echo 1000\n")

    env = {"PATH": f"{fakebin}:/usr/bin:/bin", "KARAKOS_HOME": str(app_dir), "KARAKOS_USER": "karakos"}

    # Absent
    r = subprocess.run(["bash", str(STATUS)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {
        "state": "absent",
        "setup_done": False,
        "dashboard_url": "",
        "version": "",
    }

    # Stopped with VERSION and .env containing a secret that must never appear
    (app_dir / "config").mkdir(parents=True)
    (app_dir / "config" / ".env").write_text("DASHBOARD_PORT=3456\nDISCORD_BOT_TOKEN=secret-do-not-print\n")
    (app_dir / "VERSION").write_text("v2.4.0\n")
    _write_stub(fakebin, "systemctl", "echo inactive\n")

    r = subprocess.run(["bash", str(STATUS)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "secret-do-not-print" not in r.stdout
    assert json.loads(r.stdout) == {
        "state": "stopped",
        "setup_done": True,
        "dashboard_url": "http://127.0.0.1:3456",
        "version": "v2.4.0",
    }

    # Starting
    _write_stub(fakebin, "systemctl", "echo activating\n")
    r = subprocess.run(["bash", str(STATUS)], env=env, capture_output=True, text=True)
    assert json.loads(r.stdout)["state"] == "starting"

    # Running
    _write_stub(fakebin, "systemctl", "echo active\n")
    r = subprocess.run(["bash", str(STATUS)], env=env, capture_output=True, text=True)
    assert json.loads(r.stdout)["state"] == "running"


def test_native_install_skips_stamped_venv_and_dashboard(tmp_path):
    ws = tmp_path / "ws"
    (ws / "bin" / "lib").mkdir(parents=True)
    shutil.copy(NATIVE_INSTALL, ws / "bin" / "native-install.sh")
    shutil.copy(ROOT / "bin" / "native-service.sh", ws / "bin" / "native-service.sh")
    shutil.copy(ROOT / "bin" / "lib" / "paths.sh", ws / "bin" / "lib" / "paths.sh")
    (ws / "bin" / "native-bootstrap.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    (ws / "lib").mkdir()
    (ws / "lib" / "native_units.py").write_text("raise SystemExit(0)\n")
    (ws / "config").mkdir()
    (ws / "config" / ".env").write_text("DASHBOARD_PORT=3000\n")

    req = ws / "requirements.txt"
    req.write_text("pyyaml==6.0\n")
    (ws / ".venv" / "bin").mkdir(parents=True)
    log = tmp_path / "calls.log"
    for name in ("python3", "python", "pip"):
        p = ws / ".venv" / "bin" / name
        p.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "{log}"\nexit 0\n')
        p.chmod(0o755)
    (ws / ".venv" / ".requirements.sha256").write_text(_sha256(req) + "\n")

    dash = ws / "dashboard"
    (dash / ".next").mkdir(parents=True)
    lock = dash / "package-lock.json"
    lock.write_text('{"name":"dash"}\n')
    (dash / ".next" / "BUILD_ID").write_text("id1\n")
    (dash / ".next" / ".karakos-build.sha256").write_text(_dash_hash(dash) + "\n")

    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    _write_stub(fakebin, "python3", 'echo "3.12"\n')
    _write_stub(fakebin, "git", "exit 0\n")
    _write_stub(fakebin, "claude", "exit 0\n")
    _write_stub(fakebin, "node", 'echo "v22.0.0"\n')
    _write_stub(fakebin, "npm", f'echo "npm $*" >> "{log}"\nexit 0\n')
    _write_stub(fakebin, "systemctl", "exit 0\n")
    _write_stub(fakebin, "loginctl", "exit 0\n")

    r = subprocess.run(
        ["bash", str(ws / "bin" / "native-install.sh"), "--no-start"],
        env={"PATH": f"{fakebin}:/usr/bin:/bin", "KARAKOS_HOME": str(ws), "HOME": str(tmp_path), "USER": "karakos"},
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    assert "Python dependencies already installed; skipping" in r.stdout
    assert "Dashboard already built; skipping" in r.stdout
    calls = _calls(log)
    assert not any(c.startswith("pip ") for c in calls)
    assert not any(c.startswith("npm ") for c in calls)


def test_both_scripts_share_one_dashboard_hash():
    def func(path):
        text = path.read_text()
        return text[text.index("dashboard_hash() {"):].split("\n}\n", 1)[0]
    assert func(NATIVE_INSTALL) == func(BOOTSTRAP)


def test_a_changed_page_changes_the_hash_and_build_output_does_not(tmp_path):
    dash = tmp_path / "dashboard"
    (dash / "app").mkdir(parents=True)
    (dash / "package-lock.json").write_text("{}")
    (dash / "app" / "page.tsx").write_text("old")
    first = _dash_hash(dash)
    (dash / ".next").mkdir()
    (dash / ".next" / "BUILD_ID").write_text("x")
    (dash / "node_modules").mkdir()
    (dash / "node_modules" / "a.js").write_text("x")
    assert _dash_hash(dash) == first
    (dash / "app" / "page.tsx").write_text("new")
    assert _dash_hash(dash) != first


def test_stdout_holds_only_step_lines(tmp_path):
    env, log, app_dir, *_ = _setup_fake_env(tmp_path, all_pkgs=False)
    _populate_cloned_repo(app_dir)
    _write_stub(tmp_path / "fakebin", "apt-get", 'echo "Reading package lists"\nexit 0\n')
    r = subprocess.run(["bash", str(BOOTSTRAP), "--progress-json", "--no-setup-server"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Reading package lists" in r.stderr
    assert all("step" in json.loads(line) for line in r.stdout.splitlines())


def test_user_steps_run_with_the_users_home_not_roots(tmp_path):
    env, log, app_dir, user_home, *_ = _setup_fake_env(tmp_path)
    _populate_cloned_repo(app_dir, with_py_stamp=True, with_dash_stamp=False)
    _write_stub(tmp_path / "fakebin", "npm", f'echo "npm HOME=$HOME USER=$USER" >> "{log}"\nexit 0\n')
    env["HOME"] = "/root"
    r = subprocess.run(["bash", str(BOOTSTRAP), "--no-setup-server"], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    npm = [c for c in log.read_text().splitlines() if c.startswith("npm ")]
    assert npm and all(c == f"npm HOME={user_home} USER=karakos" for c in npm)


@pytest.mark.slow
@pytest.mark.docker
def test_guest_bootstrap_in_ubuntu_2404_container():
    """Run guest-bootstrap.sh in a clean ubuntu:24.04 container with systemd stubbed."""
    stub_setup = (
        "set -e; "
        "printf '#!/bin/sh\\nexit 0\\n' > /usr/local/bin/loginctl; "
        "printf '#!/bin/sh\\nexit 0\\n' > /usr/local/bin/systemctl; "
        "chmod +x /usr/local/bin/loginctl /usr/local/bin/systemctl; "
        "bash /src/bin/vm/guest-bootstrap.sh --progress-json --no-setup-server"
    )
    r = subprocess.run(
        [
            "docker", "run", "--rm",
            "-v", f"{ROOT}:/src:ro",
            "-e", "KARAKOS_REPO_URL=https://github.com/mcarmody/karakos-package.git",
            "-e", "KARAKOS_BRANCH=develop",
            "ubuntu:24.04",
            "bash", "-c", stub_setup,
        ],
        capture_output=True,
        text=True,
        timeout=900,
    )
    assert r.returncode == 0, f"Container bootstrap failed:\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}"
    events = [json.loads(line) for line in r.stdout.splitlines() if line.strip().startswith("{")]
    assert events and events[-1]["status"] == "done"
