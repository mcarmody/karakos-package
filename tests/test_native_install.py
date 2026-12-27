import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ["bin/native-migrate.sh", "bin/native-install.sh", "bin/native-bootstrap.sh", "bin/native-upgrade.sh",
           "install.sh", "setup.sh"]


@pytest.mark.parametrize("script", SCRIPTS)
def test_script_parses(script):
    subprocess.run(["bash", "-n", str(ROOT / script)], check=True)


def test_makefile_has_upgrade_native():
    mk = (ROOT / "Makefile").read_text()
    assert re.search(r"^upgrade-native:\n\t\./bin/native-upgrade\.sh$", mk, re.M)
    assert "upgrade-native" in mk.split("\n", 1)[0]


def test_install_and_setup_document_native_flag():
    for f in ("install.sh", "setup.sh"):
        assert "--native" in (ROOT / f).read_text(), f


def test_docker_checks_are_skipped_when_native():
    setup = (ROOT / "setup.sh").read_text()
    assert 'if [ "$NATIVE" != 1 ]; then' in setup
    inst = (ROOT / "install.sh").read_text()
    assert inst.index('if [ "$NATIVE" != 1 ]; then') < inst.index("get.docker.com")


def _ws(tmp_path):
    """A workspace holding just the native scripts and the resolver."""
    (tmp_path / "bin" / "lib").mkdir(parents=True)
    for f in ("native-install.sh", "native-bootstrap.sh", "native-upgrade.sh"):
        shutil.copy(ROOT / "bin" / f, tmp_path / "bin" / f)
    shutil.copy(ROOT / "bin" / "lib" / "paths.sh", tmp_path / "bin" / "lib" / "paths.sh")
    shutil.copy(ROOT / "bin" / "lib" / "upgrade-ref.sh", tmp_path / "bin" / "lib" / "upgrade-ref.sh")
    return tmp_path


def test_bootstrap_without_env_file_says_what_to_do(tmp_path):
    ws = _ws(tmp_path)
    r = subprocess.run(["bash", str(ws / "bin" / "native-bootstrap.sh")], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "KARAKOS_HOME": str(ws)})
    assert r.returncode == 1 and "setup.sh --native" in r.stderr


def test_install_without_config_fails_before_touching_anything(tmp_path):
    ws = _ws(tmp_path)
    r = subprocess.run(["bash", str(ws / "bin" / "native-install.sh"), "--skip-dashboard"],
                       capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "KARAKOS_HOME": str(ws), "HOME": str(ws)})
    assert r.returncode != 0
    assert not (ws / ".venv").exists()


def _fake_python(tmp_path, version):
    fake = tmp_path / "fakebin" / f"python-{version}"
    fake.parent.mkdir(exist_ok=True)
    fake.write_text(f'#!/bin/sh\necho "{version}"\n')
    fake.chmod(0o755)
    return fake


def _run_install(ws, python):
    return subprocess.run(["bash", str(ws / "bin" / "native-install.sh"), "--skip-dashboard"],
                          capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "KARAKOS_HOME": str(ws), "HOME": str(ws),
                               "KARAKOS_PYTHON": str(python)})


@pytest.mark.parametrize("version", ["3.13", "3.10", "3.14"])
def test_unsupported_python_stops_with_a_clear_message(tmp_path, version):
    ws = _ws(tmp_path)
    r = _run_install(ws, _fake_python(tmp_path, version))
    assert r.returncode == 1
    assert f"Python {version} is not supported" in r.stderr
    assert "3.11 or 3.12" in r.stderr and "KARAKOS_PYTHON" in r.stderr
    assert not (ws / ".venv").exists()


@pytest.mark.parametrize("version", ["3.11", "3.12"])
def test_supported_python_passes_the_version_check(tmp_path, version):
    ws = _ws(tmp_path)
    r = _run_install(ws, _fake_python(tmp_path, version))
    assert "is not supported" not in r.stderr
    assert not (ws / ".venv").exists()


def _run_with_path(ws, stub):
    return subprocess.run(["/bin/bash", str(ws / "bin" / "native-install.sh"), "--skip-dashboard"],
                          capture_output=True, text=True,
                          env={"PATH": f"{stub}:/usr/bin:/bin", "KARAKOS_HOME": str(ws), "HOME": str(ws)})


def _stub(directory, name, text):
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(text)
    (directory / name).chmod(0o755)


def test_a_fitting_python_beside_an_unsupported_python3_is_used(tmp_path):
    ws, stub = _ws(tmp_path), tmp_path / "stub"
    for name in ("python3", "python3.12", "python3.11"):
        _stub(stub, name, "#!/bin/sh\necho 3.13\n")
    r = _run_with_path(ws, stub)
    assert "Python 3.13 is not supported" in r.stderr and "brew install python@3.12" in r.stderr

    _stub(stub, "python3.11", "#!/bin/sh\necho 3.11\n")
    r = _run_with_path(ws, stub)
    assert "is not supported" not in r.stderr
    assert r.returncode != 0 and not (ws / ".venv").exists()


def test_macos_account_without_a_screen_session_stops_before_the_install(tmp_path):
    ws, stub = _ws(tmp_path), tmp_path / "stub"
    (ws / "config").mkdir(exist_ok=True)
    (ws / "config" / ".env").write_text("X=1\n")
    _stub(stub, "python3", "#!/bin/sh\necho 3.12\n")
    _stub(stub, "claude", "#!/bin/sh\nexit 0\n")
    _stub(stub, "uname", "#!/bin/sh\necho Darwin\n")
    _stub(stub, "launchctl", "#!/bin/sh\nexit 125\n")
    r = _run_with_path(ws, stub)
    assert r.returncode == 1
    assert "not signed in at this Mac's screen" in r.stderr
    assert not (ws / ".venv").exists()


def test_upgrade_refuses_outside_a_git_checkout(tmp_path):
    ws = _ws(tmp_path)
    r = subprocess.run(["bash", str(ws / "bin" / "native-upgrade.sh")], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "KARAKOS_HOME": str(ws)})
    assert r.returncode == 1 and "not a git checkout" in r.stderr


def test_bootstrap_ignores_workspace_root_in_env_file(tmp_path):
    """A .env from a container install says /workspace; the checkout must win."""
    ws = _ws(tmp_path / "ws")
    (ws / "config").mkdir(exist_ok=True)
    (ws / "config" / ".env").write_text(
        "WORKSPACE_ROOT=/workspace\nDASHBOARD_PORT=3000\nAGENT_SERVER_TOKEN=x\n")
    stub = tmp_path / "stub"
    stub.mkdir()
    log = tmp_path / "seen.log"
    (stub / "python3").write_text(f'#!/bin/bash\necho "$WORKSPACE_ROOT|$KARAKOS_HOME|$PWD" >> {log}\necho main\n')
    (stub / "python3").chmod(0o755)
    r = subprocess.run(["bash", str(ws / "bin" / "native-bootstrap.sh")], capture_output=True, text=True,
                       env={"PATH": f"{stub}:/usr/bin:/bin", "KARAKOS_HOME": str(ws), "HOME": str(tmp_path)})
    seen = log.read_text().splitlines()
    assert seen, r.stderr
    for line in seen:
        assert line == f"{ws}|{ws}|{ws}", (line, r.stderr)


def test_setup_native_does_not_write_workspace_root():
    text = (ROOT / "setup.sh").read_text()
    assert "grep -v '^WORKSPACE_ROOT=' \"$ENV_FILE\"" in text
    assert "sed -i" not in text


def _migrate_ws(tmp_path, running=False):
    ws = tmp_path / "ws"
    (ws / "bin" / "lib").mkdir(parents=True)
    (ws / "config").mkdir()
    shutil.copy(ROOT / "bin" / "native-migrate.sh", ws / "bin" / "native-migrate.sh")
    shutil.copy(ROOT / "bin" / "lib" / "paths.sh", ws / "bin" / "lib" / "paths.sh")
    (ws / "config" / ".env").write_text("WORKSPACE_ROOT=/workspace\nFOO=1\n")
    stub = tmp_path / "stub"
    stub.mkdir()
    log = tmp_path / "docker.log"
    (stub / "docker").write_text(
        '#!/bin/bash\necho "$@" >> %s\n'
        'if [ "$1" = ps ] && [ "$2" = -q ]; then %s; exit 0; fi\n'
        'if [ "$1" = ps ]; then echo karakos:test; fi\n' % (log, "echo abc123" if running else ":"))
    (stub / "docker").chmod(0o755)
    env = {"PATH": f"{stub}:/usr/bin:/bin", "KARAKOS_HOME": str(ws)}
    return ws, env, log


def _run_migrate(ws, env, *args):
    return subprocess.run(["bash", str(ws / "bin" / "native-migrate.sh"), *args],
                          capture_output=True, text=True, env=env)


def test_migrate_refuses_while_container_runs(tmp_path):
    ws, env, log = _migrate_ws(tmp_path, running=True)
    r = _run_migrate(ws, env)
    assert r.returncode == 1 and "still running" in r.stderr
    assert "run" not in [l.split()[0] for l in log.read_text().splitlines()]


def test_migrate_refuses_nonempty_destination(tmp_path):
    ws, env, _ = _migrate_ws(tmp_path)
    (ws / "data").mkdir()
    (ws / "data" / "x").write_text("1")
    r = _run_migrate(ws, env)
    assert r.returncode == 1 and "not empty" in r.stderr


def test_migrate_dry_run_changes_nothing(tmp_path):
    ws, env, log = _migrate_ws(tmp_path)
    r = _run_migrate(ws, env, "--dry-run")
    assert r.returncode == 0, r.stderr
    assert "WORKSPACE_ROOT=/workspace" in (ws / "config" / ".env").read_text()
    assert not (ws / "data").exists()
    assert "run" not in [l.split()[0] for l in log.read_text().splitlines()]


def test_migrate_copies_three_volumes_and_fixes_env(tmp_path):
    ws, env, log = _migrate_ws(tmp_path)
    r = _run_migrate(ws, env)
    assert r.returncode == 0, r.stderr
    runs = [l for l in log.read_text().splitlines() if l.startswith("run ")]
    assert len(runs) == 3 and all("karakos:test" in l and "--user 0:0" in l and "--entrypoint sh" in l and "cp -a /from/." in l and "chown -R" in l and l.rstrip().endswith(f"{os.getuid()} {os.getgid()}") for l in runs)
    for kind in ("data", "logs", "inbox"):
        assert any(f"config_karakos-{kind}:/from:ro" in l for l in runs)
    assert (ws / "config" / ".env").read_text() == "FOO=1\n"
    assert not any(l.startswith(("volume rm", "rm ")) for l in log.read_text().splitlines())


def test_migrate_move_aside_renames_existing_target(tmp_path):
    ws, env, log = _migrate_ws(tmp_path)
    (ws / "data").mkdir()
    (ws / "data" / "build-queue.db").write_text("stale")
    r = _run_migrate(ws, env, "--move-aside")
    assert r.returncode == 0, r.stderr
    moved = [p for p in ws.iterdir() if p.name.startswith("data.pre-native.")]
    assert len(moved) == 1 and (moved[0] / "build-queue.db").read_text() == "stale"
    assert not (ws / "data" / "build-queue.db").exists()


@pytest.mark.parametrize("linger,asks,warns", [("yes", False, False), ("no", True, True)])
def test_linger_is_not_asked_for_again_when_it_is_already_on(tmp_path, linger, asks, warns):
    """docs/NATIVE.md has an administrator enable lingering for a second account. That account has no right
    to do it itself, so asking again printed a false "units stop at logout"."""
    ws, stub, log = tmp_path / "ws", tmp_path / "stub", tmp_path / "loginctl.log"
    (ws / "bin").mkdir(parents=True)
    stub.mkdir()
    shutil.copy(ROOT / "bin" / "native-service.sh", ws / "bin")
    shutil.copytree(ROOT / "bin" / "lib", ws / "bin" / "lib")
    shutil.copytree(ROOT / "lib", ws / "lib", ignore=shutil.ignore_patterns("__pycache__"))
    for name, body in {
        "uname": "echo Linux",
        "systemctl": "exit 0",
        "claude": "exit 0",
        "loginctl": f'echo "$*" >> {log}; case "$1" in show-user) echo {linger};; *) exit 1;; esac',
    }.items():
        (stub / name).write_text(f"#!/bin/sh\n{body}\n")
        (stub / name).chmod(0o755)
    r = subprocess.run(["bash", str(ws / "bin" / "native-service.sh"), "install"], capture_output=True, text=True,
                       env={"PATH": f"{stub}:/usr/bin:/bin", "KARAKOS_HOME": str(ws), "HOME": str(tmp_path),
                            "USER": "second"}, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("enable-linger" in log.read_text()) is asks
    assert ("could not enable linger" in r.stderr) is warns
