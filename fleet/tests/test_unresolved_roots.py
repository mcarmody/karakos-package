"""HELCARAXË G1: an engine file reached through a household link finds that household.

A temporary household (bin/ lib/ core/bin core/lib .git) holds links into a temporary engine
(EXPORT.json), where the real files are copied. Nothing here reads or writes the live household.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(os.path.abspath(__file__)).parent.parent
if REPO.name == "core" and (REPO.parent / ".git").exists():
    REPO = REPO.parent

SEAMS = ("lib/paths.py", "bin/lib/paths.sh")
FAKE_TOKEN = "ghp_" + "Zx9Qw2Lm7Kp4Rt8Vb1Ny6Hc3Jf5Dg0Sa2We4Yu"


def _env(user: Path, **extra) -> dict:
    drop = ("KARAKOS_", "OPENCLAW_", "AMOS_WORKSPACE", "WORKSPACE", "GIT_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
    env.update(HOME=str(user), PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_SYSTEM=os.devnull, **extra)
    return env


def _run(cmd, user, cwd=None, **extra):
    return subprocess.run([str(c) for c in cmd], cwd=cwd or user, env=_env(user, **extra),
                          capture_output=True, text=True, timeout=60)


def _engine_file(engine: Path, rel: str, text: str = None) -> Path:
    """engine/<rel>: `text`, else a copy of this checkout's file."""
    target = engine / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if text is None:
        shutil.copy(REPO / rel, target)
    else:
        target.write_text(text)
        target.chmod(0o755)
    return target


def _switch(household: Path, engine: Path, rel: str) -> None:
    """The household's <rel> -> core/<rel> -> the engine's file: the shape after the switch."""
    core = household / "core" / rel
    core.parent.mkdir(parents=True, exist_ok=True)
    core.symlink_to(engine / rel)
    old = household / rel
    old.parent.mkdir(parents=True, exist_ok=True)
    old.symlink_to(os.path.relpath(core, old.parent))


def _household(root: Path, engine: Path) -> Path:
    for d in ("bin/lib", "lib", "core/bin/lib", "core/lib"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / ".git").mkdir()
    for rel in SEAMS:
        _switch(root, engine, rel)
    return root


@pytest.fixture
def world(tmp_path):
    tmp = Path(os.path.realpath(tmp_path))
    engine = tmp / "engine"
    _engine_file(engine, "EXPORT.json", "{}")
    for rel in SEAMS:
        _engine_file(engine, rel)
    user = tmp / "user"
    live = _household(user / ".karakos" / "workspace", engine)
    return tmp, user, engine, live


def _python_roots(tree: Path, user: Path, **env) -> tuple:
    out = []
    for name in ("core", "home"):
        res = _run([sys.executable, tree / "lib" / "paths.py", name], user, **env)
        assert res.returncode == 0, res.stderr
        out.append(Path(res.stdout.strip()))
    return tuple(out)


def _bash_roots(tree: Path, user: Path, **env) -> tuple:
    res = _run(["bash", "-c", f'set -u; . "{tree}/bin/lib/paths.sh"; '
                              'echo "$KARAKOS_CORE"; echo "$KARAKOS_HOME"'], user, **env)
    assert res.returncode == 0, res.stderr
    return tuple(Path(line) for line in res.stdout.splitlines())


# --- roots -----------------------------------------------------------------

@pytest.mark.parametrize("via", ["lib", "core/lib", "engine"])
def test_python_and_bash_agree_on_the_household(world, via):
    _, user, engine, live = world
    tree = {"lib": live, "core/lib": live / "core", "engine": engine}[via]
    core, home = _python_roots(tree, user)
    bash_core, bash_home = _bash_roots(tree, user)
    assert home == bash_home == live
    assert core == live / "core"
    # bash keeps the checkout root as KARAKOS_CORE when sourced from bin/lib/
    assert bash_core == (live if via == "lib" else live / "core")


def test_engine_path_follows_karakos_home(world):
    tmp, user, engine, _ = world
    other = _household(tmp / "other", engine)
    env = {"KARAKOS_HOME": str(other)}
    assert _python_roots(engine, user, **env) == (other / "core", other)
    assert _bash_roots(engine, user, **env) == (other / "core", other)


def test_engine_without_a_household_core_stays_the_engine(world):
    tmp, _, engine, live = world
    empty = tmp / "nobody"
    empty.mkdir()
    expected = (engine, empty / ".karakos" / "workspace")
    assert _python_roots(engine, empty) == expected
    assert _bash_roots(engine, empty) == expected


def test_bash_from_the_engine_with_no_home_does_not_abort(world):
    _, user, engine, _ = world
    res = _run(["env", "-u", "HOME", "bash", "-c",
                f'set -u; . "{engine}/bin/lib/paths.sh"; echo "$KARAKOS_HOME"'], user)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().endswith("/.karakos/workspace")


@pytest.mark.parametrize("via", ["lib", "core/lib"])
def test_second_checkout_gets_its_own_root(world, via):
    """A test run in a worktree must never write to the live household."""
    tmp, user, engine, live = world
    second = _household(tmp / "checkout2", engine)
    tree = second if via == "lib" else second / "core"
    assert _python_roots(tree, user) == (second / "core", second)
    bash_core, bash_home = _bash_roots(tree, user)
    assert bash_home == second
    assert bash_core == (second if via == "lib" else second / "core")


def test_linked_module_opens_a_file_only_the_household_core_has(world):
    _, user, engine, live = world
    _engine_file(engine, "lib/classifier_prompts.py")
    _switch(live, engine, "lib/classifier_prompts.py")
    private = live / "core" / "classifiers" / "probe" / "question.txt"
    private.parent.mkdir(parents=True)
    private.write_text("household only\n")
    res = _run([sys.executable, "-c",
                "import sys; sys.path.insert(0, sys.argv[1]); import classifier_prompts as c; "
                "print(c.load('probe', 'question.txt'), end='')", live / "core" / "lib"], user)
    assert res.returncode == 0, res.stderr
    assert res.stdout == "household only\n"


@pytest.mark.parametrize("via", ["skills", "core/skills", ".claude/skills"])
@pytest.mark.parametrize("rel,attr,steps_out_of_core", [
    ("skills/spotify/scripts/spotify.py", "WORKSPACE", True),
    ("skills/shopping-advisor/scripts/verify_links.py", "WORKSPACE", False),
    ("skills/discord-forum-post/scripts/post-to-forum.py", "_ROOT", False),
])
def test_skill_script_finds_the_household_through_a_directory_link(world, via, rel, attr,
                                                                   steps_out_of_core):
    """.claude/skills links to core/skills: directory links are followed, the file's link is not."""
    _, user, engine, live = world
    _engine_file(engine, rel)
    _switch(live, engine, rel)
    (live / ".claude").mkdir()
    (live / ".claude" / "skills").symlink_to("../core/skills")
    script = live / via / Path(rel).relative_to("skills")
    res = _run([sys.executable, "-c",
                "import runpy, sys; print(runpy.run_path(sys.argv[1])[sys.argv[2]])", script, attr],
               user)
    assert res.returncode == 0, res.stderr
    expected = live if steps_out_of_core or via == "skills" else live / "core"
    assert Path(res.stdout.strip()) == expected


# --- shell files that follow links to themselves ----------------------------

_STUB = 'echo HOUSEHOLD\n'
_HOOKS_STUB = ('hook_install_workspace_guard() { echo HOUSEHOLD; }\n'
               'hook_install_repo_claim() { echo HOUSEHOLD; }\n')


@pytest.mark.parametrize("script,neighbour,stub,args", [
    ("log-action.sh", "bin/karakos-log.sh", _STUB, []),
    ("log-heartbeat.sh", "bin/karakos-log.sh", _STUB, []),
    ("log-interaction.sh", "bin/karakos-log.sh", _STUB, []),
    ("heartbeat-log.sh", "bin/karakos-log.sh", _STUB, []),
    ("install-workspace-hooks.sh", "bin/lib/hook-install.sh", _HOOKS_STUB, []),
    ("install-repo-claim-hooks.sh", "bin/lib/hook-install.sh", _HOOKS_STUB, []),
    ("hive-call.sh", "lib/hive_call.py", 'print("HOUSEHOLD")\n', ["--to", "x", "q"]),
])
def test_shell_link_outside_bin_finds_the_household(world, script, neighbour, stub, args):
    _, user, engine, live = world
    rel = f"bin/{script}"
    _engine_file(engine, rel)
    (engine / rel).chmod(0o755)
    _switch(live, engine, rel)
    _engine_file(engine, neighbour, stub.replace("HOUSEHOLD", "ENGINE"))
    private = live / "core" / neighbour
    private.parent.mkdir(parents=True, exist_ok=True)
    private.write_text(stub)
    private.chmod(0o755)
    link = user / ".local" / "bin" / "tool"
    link.parent.mkdir(parents=True)
    link.symlink_to(live / rel)
    res = _run([link, *args], user)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "HOUSEHOLD"


# --- the pre-commit secret check --------------------------------------------

@pytest.fixture
def guarded(world):
    """The live household as a real checkout, the hook linked from .git/hooks."""
    _, user, engine, live = world
    hook = "bin/hooks/pre-commit-secrets.py"
    if not (REPO / hook).is_file() or not (REPO / ".gitleaks.toml").is_file():
        pytest.skip("the hook and its rules stay with the household, outside the public tree")
    shutil.rmtree(live / ".git")
    assert _run(["git", "init", "-q", live], user).returncode == 0
    _engine_file(engine, hook)
    (engine / hook).chmod(0o755)
    _switch(live, engine, hook)
    shutil.copy(REPO / ".gitleaks.toml", live / ".gitleaks.toml")
    (live / ".git" / "hooks").mkdir(exist_ok=True)
    (live / ".git" / "hooks" / "pre-commit").symlink_to(live / hook)
    return user, engine, live


def _commit(user, live, name, content):
    (live / name).write_text(content)
    assert _run(["git", "add", name], user, cwd=live).returncode == 0
    return _run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", name],
                user, cwd=live, GITLEAKS_BIN="/nonexistent/gitleaks")


def test_hook_refuses_a_fake_secret_and_passes_a_clean_file(guarded):
    user, _, live = guarded
    clean = _commit(user, live, "README.md", "hello\n")
    assert clean.returncode == 0, clean.stderr
    leak = _commit(user, live, "leak.sh", f"export GITHUB_TOKEN={FAKE_TOKEN}\n")
    assert leak.returncode != 0
    assert "REFUSED" in leak.stderr and "github-token" in leak.stderr


@pytest.mark.parametrize("missing", ["helper", "helper-behind-the-link", "rules"])
def test_hook_refuses_when_it_cannot_find_its_helper_or_rules(guarded, missing):
    user, engine, live = guarded
    {"helper": live / "lib" / "paths.py",
     "helper-behind-the-link": engine / "lib" / "paths.py",
     "rules": live / ".gitleaks.toml"}[missing].unlink()
    res = _commit(user, live, "README.md", "hello\n")
    assert res.returncode != 0, res.stderr
    assert "REFUSED" in res.stderr
    assert (".gitleaks.toml" if missing == "rules" else "lib/paths.py") in res.stderr


def test_hook_refuses_when_its_helper_exits_on_import(guarded):
    """The helper is the committing checkout's own file: an exit(0) in it must not pass the commit."""
    user, engine, live = guarded
    (engine / "lib" / "paths.py").write_text("raise SystemExit(0)\n")
    res = _commit(user, live, "leak.sh", f"export GITHUB_TOKEN={FAKE_TOKEN}\n")
    assert res.returncode != 0 and "REFUSED" in res.stderr, res.stderr


@pytest.mark.parametrize("via", ["bin", "core/bin"])
def test_github_app_kill_switch_is_found_through_either_link(world, via):
    _, user, engine, live = world
    _engine_file(engine, "bin/gh-app-token")
    _switch(live, engine, "bin/gh-app-token")
    (live / "config").mkdir()
    (live / "config" / "gh-app-disabled").write_text("")
    res = _run([sys.executable, "-c",
                "import runpy, sys; print(runpy.run_path(sys.argv[1])['_kill_switch']())",
                live / via / "gh-app-token"], user)
    assert res.stdout.strip() == "True", res.stderr


# --- R6 ---------------------------------------------------------------------

_DUNDER = "__file" + "__"  # spelled out, this file would count against R6 itself


@pytest.mark.parametrize("line", [
    f"ROOT = Path({_DUNDER}).resolve().parent",
    f"ROOT = pathlib.Path({_DUNDER}).expanduser().resolve()",
    f"ROOT = os.path.dirname(os.path.realpath({_DUNDER}))",
    f"text = Path(mod.{_DUNDER}).resolve()",
])
def test_r6_fails_on_a_planted_resolve(tmp_path, capsys, line):
    if not (REPO / "bin" / "core-coupling-lint.py").is_file():
        pytest.skip("the lint is household tooling, outside the public tree")
    spec = importlib.util.spec_from_file_location("lint_r6", REPO / "bin" / "core-coupling-lint.py")
    lint = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lint)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "core-coupling-baseline.json").write_text(
        json.dumps({rule: {} for rule in lint.RULES}))
    target = tmp_path / "core" / "lib" / "planted.py"
    target.parent.mkdir(parents=True)
    target.write_text(f"import os\nOK = os.path.abspath({_DUNDER})\n")
    assert _run(["git", "init", "-q", tmp_path], tmp_path).returncode == 0
    assert _run(["git", "add", "core"], tmp_path, cwd=tmp_path).returncode == 0
    assert lint.main([], root=tmp_path) == 0, capsys.readouterr().out
    target.write_text(f"{line}\n")
    assert lint.main([], root=tmp_path) == 1
    assert "FAIL R6 core/lib/planted.py: 1 > baseline 0" in capsys.readouterr().out
