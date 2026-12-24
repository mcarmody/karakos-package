"""bin/run-ci-suites.sh: the tests.yml suites against a checkout, failures to failures.txt.

Builds a throwaway fixture checkout shaped like the real one (tests/, bin/lib,
projects/pty-supervisor, skills/*/tests, ci-deselect files) and runs the real
script on it. MAZARBUL-2223 (specs/2026-11-28-pr-green-merge-gate.md).
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(os.path.abspath(__file__)).parents[1] / "bin" / "run-ci-suites.sh"

PASSING = "def test_ok():\n    assert True\n"
HOME_PROBE = (
    "import os\n"
    "from pathlib import Path\n"
    "def test_home_is_the_temp_dir():\n"
    "    home = os.environ['HOME']\n"
    "    import site\n"
    "    Path(os.environ['HOME_PROBE']).write_text(home + '\\n' + site.USER_BASE + '\\n'\n"
    "        + repr([k for k in os.environ if k.startswith('KARAKOS_') or k == 'HIVE_IDENTITY']))\n"
    "    ws = Path(home) / '.karakos' / 'workspace'\n"
    "    assert ws.is_symlink()\n"
    "    assert (ws / 'CLAUDE.md').is_file()\n"
)


def _w(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def make_checkout(root: Path, *, shell_failure: bool = False) -> Path:
    root.mkdir(parents=True)
    _w(root, "CLAUDE.md", "fixture\n")
    _w(root, "tests/test_good.py", PASSING)
    _w(root, "tests/test_home.py", HOME_PROBE)
    _w(root, "tests/test_fail.py", "def test_bad():\n    assert False\n\ndef test_fine():\n    pass\n")
    _w(root, "tests/test_deselected.py", "def test_known_red():\n    assert False\n")
    _w(root, "tests/ci-deselect.txt", "# comment\n\ntests/test_deselected.py::test_known_red\n")
    _w(root, "tests/test_fine.sh", "#!/usr/bin/env bash\nexit 0\n")
    if shell_failure:
        _w(root, "tests/test_red.sh", "#!/usr/bin/env bash\nexit 1\n")
        _w(root, "bin/broken.sh", "if then fi (\n")
    _w(root, "skills/morning-briefing/tests/test_a.py", PASSING)
    _w(root, "skills/rom-fetch/tests/test_b.py", PASSING)
    _w(root, "bin/lib/test_binlib.py", PASSING)
    _w(root, "projects/pty-supervisor/test_sup.py", PASSING)
    _w(root, "projects/pty-supervisor/ci-deselect.txt", "# nothing deselected\n")
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")
    subprocess.run(["git", "init", "-q", str(root)], check=True, env=env)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "fixture"], check=True, env=env)
    return root


def run_script(checkout: Path, out: Path, probe: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ, HOME_PROBE=str(probe), KARAKOS_HOME="/nonexistent/live-ws",
               KARAKOS_SECRETS="/nonexistent/secrets", KARAKOS_CORE="/nonexistent/core",
               HIVE_IDENTITY="amos")
    return subprocess.run(["bash", str(SCRIPT), str(checkout), str(out)],
                          capture_output=True, text=True, env=env, timeout=300)


def test_failures_txt_has_exactly_the_failing_id(tmp_path):
    co = make_checkout(tmp_path / "co")
    out = tmp_path / "out"
    r = run_script(co, out, tmp_path / "home-probe")
    assert r.returncode == 0, r.stderr
    assert (out / "failures.txt").read_text() == "tests.test_fail::test_bad\n"
    assert (out / "tests.xml").is_file() and (out / "binlib.xml").is_file()
    assert (out / "supervisor.xml").is_file()


def test_suites_run_with_a_temp_home_pointing_at_the_checkout(tmp_path):
    co = make_checkout(tmp_path / "co")
    probe = tmp_path / "home-probe"
    r = run_script(co, tmp_path / "out", probe)
    assert r.returncode == 0, r.stderr
    home_s, user_base, leaked = probe.read_text().split("\n")
    home = Path(home_s)
    assert leaked == "[]"  # KARAKOS_* / HIVE_IDENTITY from the caller do not reach the suites
    assert user_base == subprocess.run([sys.executable, "-m", "site", "--user-base"], capture_output=True,
                                       text=True).stdout.strip()  # real user site stays importable
    assert home != Path(os.environ["HOME"])
    assert not home.exists()  # the temp HOME is removed when the script exits
    # test_home asserted the symlink and CLAUDE.md inside the run; it would be in failures.txt otherwise
    assert "test_home" not in (tmp_path / "out" / "failures.txt").read_text()


def test_deselect_list_is_applied(tmp_path):
    co = make_checkout(tmp_path / "co")
    r = run_script(co, tmp_path / "out", tmp_path / "p")
    assert r.returncode == 0
    assert "test_known_red" not in (tmp_path / "out" / "failures.txt").read_text()


def test_shell_failures_are_recorded_as_shell_ids(tmp_path):
    co = make_checkout(tmp_path / "co", shell_failure=True)
    out = tmp_path / "out"
    r = run_script(co, out, tmp_path / "p")
    assert r.returncode == 0, r.stderr
    ids = (out / "failures.txt").read_text().splitlines()
    assert ids == sorted(["shell::bin/broken.sh", "shell::tests/test_red.sh", "tests.test_fail::test_bad"])


def test_exit_2_when_the_checkout_is_bad(tmp_path):
    (tmp_path / "empty").mkdir()
    r = run_script(tmp_path / "empty", tmp_path / "out", tmp_path / "p")
    assert r.returncode == 2
    assert not (tmp_path / "out" / "failures.txt").exists()


def test_exit_2_when_a_suite_writes_no_junit(tmp_path):
    """A suite that dies silently must not read as a pass."""
    co = make_checkout(tmp_path / "co")
    # A conftest that kills the interpreter before pytest can write junit.
    _w(co, "bin/lib/conftest.py", "import os\nos._exit(7)\n")
    out = tmp_path / "out"
    r = run_script(co, out, tmp_path / "p")
    assert r.returncode == 2
    assert not (out / "failures.txt").exists()


def test_stale_results_in_the_out_dir_do_not_leak(tmp_path):
    co = make_checkout(tmp_path / "co")
    out = tmp_path / "out"
    out.mkdir()
    (out / "failures.txt").write_text("stale::id\n")
    r = run_script(co, out, tmp_path / "p")
    assert r.returncode == 0
    assert "stale::id" not in (out / "failures.txt").read_text()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))


def test_playwright_browsers_stay_reachable_under_the_temp_home(tmp_path, monkeypatch):
    import site
    user_base = site.getuserbase()  # read before HOME is faked
    real = tmp_path / "real-home"
    (real / ".cache" / "ms-playwright").mkdir(parents=True)
    monkeypatch.setenv("PYTHONUSERBASE", user_base)
    monkeypatch.setenv("HOME", str(real))
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    co = make_checkout(tmp_path / "co")
    seen = tmp_path / "seen"
    _w(co, "tests/test_browsers.py",
       "import os\nfrom pathlib import Path\n"
       "def test_p():\n"
       f"    Path({str(seen)!r}).write_text(os.environ.get('PLAYWRIGHT_BROWSERS_PATH', ''))\n")
    r = run_script(co, tmp_path / "out", tmp_path / "home-probe")
    assert r.returncode == 0, r.stderr
    assert seen.read_text() == str(real / ".cache" / "ms-playwright")
