"""Tests for the macOS Lima VM installer (vm/lima/karakos.yaml, bin/vm/karakos-vm.sh, install.sh)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
VM_SCRIPT = ROOT / "bin" / "vm" / "karakos-vm.sh"
INSTALL_SCRIPT = ROOT / "install.sh"
LIMA_TEMPLATE = ROOT / "vm" / "lima" / "karakos.yaml"

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="uses fake Linux shims")


def _write_exe(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_fake_lima_tarball(path: Path, content: bytes = b"#!/bin/sh\necho fake-limactl\n") -> str:
    """Create a .tar.gz with bin/limactl and return its sha256 hex digest."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("bin/limactl")
        info.size = len(content)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(content))
    data = buf.getvalue()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _make_env(tmp_path: Path, *, os_name="Darwin", mac_ver="14.5", arch="arm64", mem_gib=16, ncpu=8):
    fake = tmp_path / "fakebin"
    fake.mkdir(parents=True, exist_ok=True)
    log = tmp_path / "calls.log"
    state = tmp_path / "vm_state"
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    app_support = home / "Library" / "Application Support" / "Karakos"

    _write_exe(fake / "uname", f"""
case "$1" in
  -s) echo "{os_name}" ;;
  -m) echo "{arch}" ;;
  *) /usr/bin/uname "$@" ;;
esac
""")
    _write_exe(fake / "sw_vers", f'echo "{mac_ver}"\n')
    _write_exe(fake / "sysctl", f"""
case "$2" in
  hw.memsize) echo "{mem_gib * 1073741824}" ;;
  hw.ncpu) echo "{ncpu}" ;;
  *) exit 1 ;;
esac
""")
    # macOS opens a developer tools dialog for python3: the controller must not call it.
    _write_exe(fake / "python3", f'echo "host-python" >> "{log}"\nexit 1\n')
    _write_exe(fake / "launchctl", f'echo "launchctl $*" >> "{log}"\n')
    _write_exe(fake / "open", f'echo "open $*" >> "{log}"\n')
    _write_exe(fake / "limactl", f"""
echo "limactl $*" >> "{log}"
case "$1" in
  list)
    if [ -f "{state}" ]; then
      echo "karakos $(cat "{state}")"
    fi
    ;;
  start)
    echo "noise from limactl"
    for a in "$@"; do
      case "$a" in
        /tmp/*|*.yaml)
          cp "$a" "{tmp_path}/last_config.yaml" 2>/dev/null || true
          ;;
      esac
    done
    echo "Running" > "{state}"
    ;;
  stop)
    echo "Stopped" > "{state}"
    ;;
  delete)
    rm -f "{state}"
    ;;
  shell)
    cmd="$*"
    case "$cmd" in
      *guest-status.sh*)
        echo '{{"state":"running","setup_done":true,"dashboard_url":"http://127.0.0.1:3000","version":"v1.2.3"}}'
        ;;
      *guest-setup-url.sh*)
        echo 'http://127.0.0.1:8790/?t=test-token'
        ;;
      *DASHBOARD_PASSWORD*)
        echo 'test-pass-value'
        ;;
      *guest-answers.sh*)
        cat > "{tmp_path}/copied_answers.json"
        ;;
      *KARAKOS_BRANCH=*)
        cat > "{tmp_path}/bootstrap_stdin.sh"
        case "$cmd" in *--progress-json*)
          echo '{{"step":"apt-packages","status":"running","text":"x","percent":0}}'
          echo '{{"step":"dashboard","status":"done","text":"x","percent":100}}' ;;
        esac
        ;;
      *native-upgrade.sh*)
        exit 0
        ;;
      *setup-cli.py*)
        echo "setup-cli-ran" >> "{log}"
        ;;
      *journalctl*)
        echo "fake-log-line"
        ;;
    esac
    ;;
esac
""")
    _write_exe(fake / "curl", f'echo "curl $*" >> "{log}"\nexit 1\n')

    env = dict(os.environ)
    env["PATH"] = f"{fake}:{os.environ['PATH']}"
    env["HOME"] = str(home)
    env["KARAKOS_APP_SUPPORT"] = str(app_support)
    env["KARAKOS_LAUNCH_AGENTS_DIR"] = str(home / "Library" / "LaunchAgents")
    env["KARAKOS_USE_PATH_LIMACTL"] = "1"
    env.pop("KARAKOS_LIMA_HOME", None)
    return env, fake, log, state, home, app_support


def _run(cmd, env, *, stdin_data=None, cwd=None, detach_tty=False):
    return subprocess.run(
        cmd,
        env=env,
        cwd=cwd or ROOT,
        input=stdin_data,
        capture_output=True,
        text=True,
        timeout=30,
        start_new_session=detach_tty,
    )


def test_lima_template_requirements():
    data = yaml.safe_load(LIMA_TEMPLATE.read_text(encoding="utf-8"))
    assert data["vmType"] == "vz"
    assert data["mounts"] == []
    assert data["containerd"] == {"system": False, "user": False}
    assert data["user"]["name"] == "karakos"
    assert data["user"]["home"] == "/home/{{.User}}"

    images = data["images"]
    digested_arches = {img["arch"] for img in images if img.get("digest", "").startswith("sha256:")}
    assert {"aarch64", "x86_64"}.issubset(digested_arches)

    forwards = data["portForwards"]
    ports = {(f["hostIP"], f["hostPort"], f["guestPort"]) for f in forwards}
    assert ("127.0.0.1", 3000, 3000) in ports
    assert ("127.0.0.1", 8790, 8790) in ports
    assert all(f["hostIP"] == "127.0.0.1" for f in forwards)


def test_bash_32_syntax_check():
    for script in (VM_SCRIPT, INSTALL_SCRIPT):
        r = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        assert r.returncode == 0, f"{script}: {r.stderr}"
        text = script.read_text(encoding="utf-8")
        assert not re.search(r"^\s*declare\s+-A\b", text, re.M), f"declare -A in {script}"
        assert not re.search(r"^\s*(mapfile|readarray)\b", text, re.M), f"mapfile in {script}"
        assert "${" not in text or not re.search(r"\$\{[^}]+(,,|\^\^)\}", text), f"bash4 case mod in {script}"
        assert "|&" not in text, f"|& in {script}"


def test_older_macos_exits_4(tmp_path):
    env, *_ = _make_env(tmp_path, mac_ver="12.6")
    r = _run(["bash", str(VM_SCRIPT), "start"], env)
    assert r.returncode == 4
    assert "macOS 13 or later" in (r.stdout + r.stderr)


def test_memory_defaults_8gib_and_32gib(tmp_path):
    for mem_gib, expected in ((4, 3), (6, 3), (8, 4), (32, 4)):
        sub = tmp_path / f"mem_{mem_gib}"
        sub.mkdir()
        env, *_ = _make_env(sub, mem_gib=mem_gib)
        r = _run(["bash", str(VM_SCRIPT), "status", "--json"], env)
        assert r.returncode == 0, r.stderr
        data = json.loads(r.stdout)
        assert data["defaults"]["memory"] == expected, (mem_gib, data)
        assert data["defaults"]["disk"] == 30
        assert data["defaults"]["cpus"] == 2
        assert data["host"]["memory"] == mem_gib


def test_lima_home_socket_length_fallback(tmp_path):
    with tempfile.TemporaryDirectory(prefix="k", dir="/tmp") as short_dir:
        short_base = Path(short_dir)
        short_env, *_ = _make_env(short_base)
        short_home = Path("/tmp/k")
        # Override HOME/APP_SUPPORT to a short macOS-length path (e.g. /tmp/k/h).
        short_env["HOME"] = str(short_base / "h")
        short_env["KARAKOS_APP_SUPPORT"] = str(short_base / "h" / "Library" / "Application Support" / "Karakos")
        short_env["KARAKOS_LAUNCH_AGENTS_DIR"] = str(short_base / "h" / "Library" / "LaunchAgents")
        r = _run(["bash", str(VM_SCRIPT), "create", "--gui"], short_env)
        assert r.returncode == 0, r.stderr
        plist = (Path(short_env["KARAKOS_LAUNCH_AGENTS_DIR"]) / "io.karakos.vm.plist").read_text()
        assert "Library/Application Support/Karakos/vm" in plist

    long_home = tmp_path / ("a" * 40)
    long_home.mkdir()
    long_env, *_ = _make_env(tmp_path / "l")
    long_env["HOME"] = str(long_home)
    long_env["KARAKOS_APP_SUPPORT"] = str(long_home / "Library" / "Application Support" / "Karakos")
    long_env["KARAKOS_LAUNCH_AGENTS_DIR"] = str(long_home / "Library" / "LaunchAgents")
    r = _run(["bash", str(VM_SCRIPT), "create", "--gui"], long_env)
    assert r.returncode == 0, r.stderr
    plist_long = (Path(long_env["KARAKOS_LAUNCH_AGENTS_DIR"]) / "io.karakos.vm.plist").read_text()
    assert ".karakos-vm" in plist_long


def test_lima_download_checksum_failure_exits_5(tmp_path):
    env, fake, log, _, _, app_support = _make_env(tmp_path)
    env["KARAKOS_USE_PATH_LIMACTL"] = "0"
    bad_tar = tmp_path / "bad.tar.gz"
    _make_fake_lima_tarball(bad_tar, b"corrupted")
    _write_exe(fake / "curl", f"""
out=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    *) shift ;;
  esac
done
cp "{bad_tar}" "$out"
""")
    r = _run(["bash", str(VM_SCRIPT), "create"], env)
    assert r.returncode == 5
    assert "checksum" in (r.stdout + r.stderr).lower()
    assert not (app_support / "lima" / "bin" / "limactl").exists()


def test_create_options_lan_answers_cli_and_progress_json(tmp_path):
    env, _, log, _, home, _ = _make_env(tmp_path)
    answers = tmp_path / "answers.json"
    answers.write_text('{"system_name":"Hearth"}\n', encoding="utf-8")

    r = _run(
        [
            "bash", str(VM_SCRIPT), "create",
            "--memory", "6", "--disk", "40", "--cpus", "4",
            "--lan", "--branch", "develop", "--cli",
            "--answers", str(answers), "--progress-json",
        ],
        env,
    )
    assert r.returncode == 0, r.stderr
    events = [json.loads(line) for line in r.stdout.splitlines()]
    assert all(set(e) == {"step", "status", "text", "percent"} for e in events)
    percents = [e["percent"] for e in events if e["percent"] is not None]
    assert percents == sorted(percents) and percents[-1] == 100

    cfg = (tmp_path / "last_config.yaml").read_text(encoding="utf-8")
    assert "cpus: 4" in cfg
    assert 'memory: "6GiB"' in cfg
    assert 'disk: "40GiB"' in cfg
    ports = {f["guestPort"]: f["hostIP"] for f in yaml.safe_load(cfg)["portForwards"]}
    assert ports == {3000: "0.0.0.0", 8790: "127.0.0.1"}

    assert (tmp_path / "copied_answers.json").read_text(encoding="utf-8") == answers.read_text(encoding="utf-8")
    assert "KARAKOS_BRANCH=develop" in log.read_text(encoding="utf-8")
    assert "guest-bootstrap.sh" in (tmp_path / "bootstrap_stdin.sh").read_text(encoding="utf-8")
    assert "setup-cli-ran" in log.read_text(encoding="utf-8")
    assert (home / "Library" / "LaunchAgents" / "io.karakos.vm.plist").exists()

    json_lines = [line for line in r.stdout.splitlines() if line.startswith("{")]
    assert len(json_lines) >= 3
    for line in json_lines:
        parsed = json.loads(line)
        assert parsed["status"] in ("running", "done", "failed")


def test_all_verbs_and_uninstall_preserves_other_paths(tmp_path):
    env, _, log, state, home, app_support = _make_env(tmp_path)
    existing_lima = home / ".lima"
    existing_lima.mkdir()
    keep_file = existing_lima / "keep.txt"
    keep_file.write_text("do not touch", encoding="utf-8")

    # status absent
    r = _run(["bash", str(VM_SCRIPT), "status", "--json"], env)
    assert r.returncode == 0
    assert json.loads(r.stdout)["state"] == "absent"

    # create --gui
    r = _run(["bash", str(VM_SCRIPT), "create", "--gui"], env)
    assert r.returncode == 0, r.stderr
    assert "open http://127.0.0.1:8790/?t=test-token" in log.read_text(encoding="utf-8")

    # status running
    r = _run(["bash", str(VM_SCRIPT), "status", "--json"], env)
    assert r.returncode == 0
    st = json.loads(r.stdout)
    assert st["state"] == "running"
    assert st["setup_done"] is True
    assert st["dashboard_url"] == "http://127.0.0.1:3000"
    assert st["version"] == "v1.2.3"

    # url / open / setup-url / logs / upgrade / stop / start
    assert _run(["bash", str(VM_SCRIPT), "url"], env).stdout.strip() == "http://127.0.0.1:3000"
    assert _run(["bash", str(VM_SCRIPT), "open"], env).returncode == 0
    assert _run(["bash", str(VM_SCRIPT), "setup-url"], env).stdout.strip() == "http://127.0.0.1:8790/?t=test-token"
    assert "fake-log-line" in _run(["bash", str(VM_SCRIPT), "logs"], env).stdout
    assert _run(["bash", str(VM_SCRIPT), "upgrade", "--branch", "main"], env).returncode == 0
    assert _run(["bash", str(VM_SCRIPT), "stop"], env).returncode == 0
    assert json.loads(_run(["bash", str(VM_SCRIPT), "status", "--json"], env).stdout)["state"] == "stopped"
    assert _run(["bash", str(VM_SCRIPT), "start"], env).returncode == 0

    assert "host-python" not in log.read_text(encoding="utf-8")
    assert _run(["bash", str(VM_SCRIPT), "url"], env).stdout.strip() == "http://127.0.0.1:3000"

    # password refused when stdout is not a terminal
    rp = _run(["bash", str(VM_SCRIPT), "password"], env)
    assert rp.returncode != 0
    assert "not a terminal" in rp.stderr
    assert "test-pass-value" not in (rp.stdout + rp.stderr)

    # unknown verb exits 2
    assert _run(["bash", str(VM_SCRIPT), "nonsense"], env).returncode == 2

    # uninstall --yes removes only Karakos paths
    r = _run(["bash", str(VM_SCRIPT), "uninstall", "--yes"], env)
    assert r.returncode == 0, r.stderr
    assert not (home / "Library" / "LaunchAgents" / "io.karakos.vm.plist").exists()
    assert not app_support.exists()
    assert not state.exists()
    assert keep_file.read_text(encoding="utf-8") == "do not touch"


def test_install_sh_macos_vm_default_and_flags(tmp_path):
    env, fake, log, _, home, _ = _make_env(tmp_path)
    answers = tmp_path / "answers.json"
    answers.write_text('{"system_name":"Hearth"}\n', encoding="utf-8")

    # --native is accepted on macOS and stops naming the missing prerequisite
    r_nat = _run(["bash", str(INSTALL_SCRIPT), "--native"], env)
    assert r_nat.returncode == 1
    assert "not supported on macOS" not in (r_nat.stdout + r_nat.stderr)
    assert "Python" in (r_nat.stdout + r_nat.stderr)

    # An answers file without --cli or --gui installs without questions
    r = _run(["bash", str(INSTALL_SCRIPT), "--answers", str(answers)], env, stdin_data="")
    assert r.returncode == 0, r.stderr
    calls = log.read_text(encoding="utf-8")
    assert "guest-answers.sh --install" in calls
    assert "open http" not in calls and "setup-cli-ran" not in calls
    assert (tmp_path / "copied_answers.json").read_text(encoding="utf-8") == answers.read_text(encoding="utf-8")
    log.write_text("", encoding="utf-8")
    _run(["bash", str(VM_SCRIPT), "uninstall", "--yes"], env)

    # Default on macOS without a terminal uses VM + --gui and passes options through
    r = _run(
        [
            "bash", str(INSTALL_SCRIPT),
            "--memory", "6", "--disk", "35", "--cpus", "3",
            "--lan", "--gui", "--answers", str(answers),
        ],
        env,
        stdin_data="",
        detach_tty=True,
    )
    assert r.returncode == 0, r.stderr
    assert "open http://127.0.0.1:8790/?t=test-token" in log.read_text(encoding="utf-8")
    cfg = (tmp_path / "last_config.yaml").read_text(encoding="utf-8")
    assert "cpus: 3" in cfg
    assert 'memory: "6GiB"' in cfg
    assert 'disk: "35GiB"' in cfg
    ports = {f["guestPort"]: f["hostIP"] for f in yaml.safe_load(cfg)["portForwards"]}
    assert ports == {3000: "0.0.0.0", 8790: "127.0.0.1"}

    # --vm accepted explicitly with --cli
    r_vm = _run(["bash", str(INSTALL_SCRIPT), "--vm", "--cli"], env)
    assert r_vm.returncode == 0, r_vm.stderr
    assert "setup-cli-ran" in log.read_text(encoding="utf-8")

    # --docker keeps Docker path (fails cleanly on missing docker, not calling limactl)
    r_dk = _run(["bash", str(INSTALL_SCRIPT), "--docker"], env)
    assert "VM" not in r_dk.stdout
    assert r_dk.returncode != 4


def test_guest_setup_url_asks_the_server_then_falls_back_to_the_file(tmp_path):
    script = ROOT / "bin" / "vm" / "guest-setup-url.sh"
    with tempfile.TemporaryDirectory(prefix="k", dir="/tmp") as run_dir:  # short socket path
        env = {**os.environ, "XDG_RUNTIME_DIR": run_dir, "KARAKOS_SETUP_WAIT": "1"}
        r = _run(["bash", str(script)], env)
        assert r.returncode == 1 and "not running" in r.stderr

        (Path(run_dir) / "karakos-setup.url").write_text("http://127.0.0.1:8790/?t=old\n")
        assert _run(["bash", str(script)], env).stdout.strip().endswith("t=old")

        with socket.socket(socket.AF_UNIX) as server:
            server.bind(f"{run_dir}/karakos-setup.sock")
            server.listen(1)
            asked = []

            def serve():
                conn, _ = server.accept()
                with conn:
                    asked.append(conn.recv(100))
                    conn.sendall(b"http://127.0.0.1:8790/?t=new\n")

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            assert _run(["bash", str(script)], env).stdout.strip().endswith("t=new")
            thread.join(5)
            assert asked == [b"url\n"]


def test_guest_answers_saves_keeps_and_installs(tmp_path):
    script = ROOT / "bin" / "vm" / "guest-answers.sh"
    app, fake, log = tmp_path / "karakos", tmp_path / "fake", tmp_path / "log"
    (app / "config").mkdir(parents=True)
    (app / ".venv" / "bin").mkdir(parents=True)
    fake.mkdir()
    # The script sets its own PATH for setup.sh; the first entry is the checkout's.
    for place in (fake, app / ".venv" / "bin"):
        exe = place / "systemctl"
        exe.write_text(f'#!/bin/sh\necho "systemctl $*" >> "{log}"\n'
                       f'case "$*" in *is-active*) [ -f "{tmp_path}/active" ];; esac\n')
        exe.chmod(0o755)
    setup = app / "setup.sh"
    setup.write_text(f'#!/bin/sh\necho "setup $*" >> "{log}"\n[ ! -f "{tmp_path}/broken" ]\n')
    setup.chmod(0o755)
    env = {"HOME": str(tmp_path), "PATH": f"{fake}:/usr/bin:/bin"}
    saved = tmp_path / ".config" / "karakos-setup" / "answers.json"

    def go(text, *args):
        log.write_text("")
        r = _run(["bash", str(script), *args], env, stdin_data=text)
        return r.returncode, log.read_text()

    code, calls = go("one")
    assert code == 0 and "try-restart karakos-setup" in calls and "setup --native" not in calls
    assert saved.read_text() == "one" and saved.stat().st_mode & 0o777 == 0o600
    code, _ = go("two", "--only-if-none")
    assert code == 0 and saved.read_text() == "one"
    code, calls = go("three", "--install")
    assert code == 0 and f"setup --native --answers {saved}" in calls
    assert saved.read_text() == "three"
    (tmp_path / "broken").touch()
    code, calls = go("four", "--install")
    assert code == 1 and calls.rstrip().endswith("start karakos-setup.service")
    (tmp_path / "active").touch()
    code, calls = go("five", "--install")
    assert code == 0 and "setup --native" not in calls and saved.read_text() == "four"
