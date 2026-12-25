"""The browser sign-in service's switches: off unless turned on, in the compose
file, in the container's supervisor and in `bin/karakos browser`. No Docker: a
fake `docker` and a fake `systemctl` record what would have run. The service's
own tests are node, in browser/test/."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))
import native_units  # noqa: E402

UNIT = "karakos-browser-signin.service"


def _compose_block(name):
    lines = (ROOT / "config" / "docker-compose.yml").read_text().splitlines()
    start = lines.index(f"  {name}:")
    block = []
    for line in lines[start + 1:]:
        if line and not line.startswith("    ") and not line.lstrip().startswith("#"):
            break
        block.append(line)
    return "\n".join(block)


def test_compose_browser_is_a_profile_pinned_and_on_loopback():
    steel = _compose_block("steel")
    assert "profiles: [browser]" in steel
    assert "@sha256:" in steel
    assert '- "127.0.0.1:${STEEL_PORT:-3300}:3000"' in steel
    assert steel.count("127.0.0.1") == 1
    assert "steel-recorder-mask.sh --in-container && exec /app/api/entrypoint.sh" in steel
    assert "profiles:" not in _compose_block("karakos")


def test_recorder_mask_selftest():
    r = subprocess.run(["bash", str(ROOT / "bin" / "steel-recorder-mask.sh"), "--selftest"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _supervisor_conf(tmp_path, **env):
    out = tmp_path / "inc"
    subprocess.run(["bash", str(ROOT / "bin" / "browser-signin.sh"), "supervisor-conf", str(out)], check=True,
                   env={"PATH": os.environ["PATH"], "HOME": str(tmp_path), "WORKSPACE_ROOT": "/workspace", **env})
    return out / "browser-signin.conf"


@pytest.mark.parametrize("env", [{}, {"COMPOSE_PROFILES": "other"}, {"COMPOSE_PROFILES": "browsers"}])
def test_container_has_no_program_unless_turned_on(tmp_path, env):
    assert not _supervisor_conf(tmp_path, **env).exists()


@pytest.mark.parametrize("env", [{"COMPOSE_PROFILES": "browser"}, {"COMPOSE_PROFILES": "a,browser"},
                                 {"KARAKOS_BROWSER": "1"}])
def test_container_program_when_on_and_gone_when_off_again(tmp_path, env):
    conf = _supervisor_conf(tmp_path, **env)
    assert "command=bash /workspace/bin/browser-signin.sh run" in conf.read_text()
    assert not _supervisor_conf(tmp_path).exists()


def test_entrypoint_and_supervisord_share_the_directory():
    assert "supervisor-conf /tmp/karakos-supervisor.d" in (ROOT / "bin" / "entrypoint.sh").read_text()
    assert "files = /tmp/karakos-supervisor.d/*.conf" in (ROOT / "config" / "supervisord.conf").read_text()


@pytest.fixture
def install(tmp_path):
    """A native install: config/.env, a venv python, and fakes that log their arguments."""
    home = tmp_path / "home"
    for d in ("config", "browser", "lib", ".venv/bin", "bin/lib"):
        (home / d).mkdir(parents=True)
    (home / "config" / ".env").write_text("DASHBOARD_PORT=3000")  # no newline at the end
    (home / "config" / "docker-compose.yml").write_text("services: {}\n")
    (home / "lib" / "native_units.py").write_text((ROOT / "lib" / "native_units.py").read_text())
    (home / ".venv" / "bin" / "python").symlink_to(sys.executable)
    log = tmp_path / "calls"
    fakes = tmp_path / "fakes"
    fakes.mkdir()
    scripts = {
        "docker": 'case "$1" in inspect) echo running ;; esac',
        "systemctl": 'case "$*" in *is-active*) echo active ;; esac',
        "npm": "", "node": "", "curl": "",
        "claude": "",
    }
    for name, body in scripts.items():
        f = fakes / name
        f.write_text(f'#!/bin/sh\necho "{name} $*" >> {log}\n{body}\n')
        f.chmod(0o755)
    env = {"PATH": f"{fakes}:/usr/bin:/bin", "HOME": str(tmp_path), "KARAKOS_HOME": str(home),
           "XDG_CONFIG_HOME": str(tmp_path / "xdg")}

    def run(*args, **extra):
        return subprocess.run(["bash", str(ROOT / "bin" / "karakos"), "browser", *args],
                              capture_output=True, text=True, env={**env, **extra})

    run.home, run.log, run.unit_dir = home, log, tmp_path / "xdg" / "systemd" / "user"
    return run


def test_karakos_browser_says_plainly_when_docker_is_missing(install):
    for cmd in ("install", "start"):
        r = install(cmd, KARAKOS_DOCKER="no-such-docker")
        assert r.returncode != 0
        assert "Docker is not installed" in r.stderr
    r = install("status", KARAKOS_DOCKER="no-such-docker")
    assert r.returncode == 1 and "Docker is not installed" in r.stdout
    assert not install.unit_dir.exists()


def test_karakos_browser_install_start_status_stop(install):
    assert install("start").returncode != 0, "start before install must refuse"
    r = install("install")
    assert r.returncode == 0, r.stderr
    env_text = (install.home / "config" / ".env").read_text()
    assert env_text == "DASHBOARD_PORT=3000\nKARAKOS_BROWSER=1\n"
    assert (install.unit_dir / UNIT).is_file()
    assert install("install").returncode == 0
    assert (install.home / "config" / ".env").read_text() == env_text, "install is idempotent"

    r = install("start")
    assert r.returncode == 0, r.stderr
    calls = install.log.read_text()
    assert "--profile browser up -d steel" in calls
    assert f"systemctl --user enable {UNIT}" in calls

    r = install("status")
    assert r.returncode == 0, r.stdout
    assert "answers:   yes, on 127.0.0.1:3030" in r.stdout

    r = install("stop")
    assert r.returncode == 0, r.stderr
    calls = install.log.read_text()
    assert f"systemctl --user disable --now {UNIT}" in calls
    assert "--profile browser stop steel" in calls


def test_karakos_browser_refuses_a_docker_install(install):
    (install.home / ".venv" / "bin" / "python").unlink()
    r = install("install")
    assert r.returncode != 0 and "COMPOSE_PROFILES=browser" in r.stderr


def test_native_units_compose_the_same_switch(tmp_path):
    """The unit exists only when config/.env says so, and the target never names it."""
    (tmp_path / "config").mkdir()
    env = tmp_path / "config" / ".env"
    for text, want in [("", False), ("KARAKOS_BROWSER=0\n", False), ('KARAKOS_BROWSER="1"\n', True),
                       ("KARAKOS_BROWSER=1\nKARAKOS_BROWSER=0\n", False)]:
        env.write_text(text)
        units = native_units.render(str(tmp_path), "/v/bin/python", path="/usr/bin")
        assert (UNIT in units) is want, text
        assert "browser" not in units["karakos.target"]
