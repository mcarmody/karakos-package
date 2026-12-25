"""Tests for bin/rules-citations.py (dangling CLAUDE.md / AGENTS.md citations)."""
import importlib.util
import os
from pathlib import Path

WS = Path(os.path.abspath(__file__)).parents[1]
if WS.name == "core":
    WS = WS.parent
_spec = importlib.util.spec_from_file_location("rules_citations", WS / "bin" / "rules-citations.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


def _ws(tmp_path, rules, files, house="", history=""):
    (tmp_path / "AGENTS.md").write_text(rules)
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "HOUSE_STYLE.md").write_text(house)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "claude-md-history.md").write_text(history)
    hooks = tmp_path / "projects" / "pty-supervisor" / "hooks"
    hooks.mkdir(parents=True)
    for name, body in files.items():
        (hooks / name).write_text(body)
    return tmp_path


def test_resolved_and_dangling(tmp_path):
    ws = _ws(tmp_path, "## Conventions\n- Prose never goes in argv: write it to a file.\n", {
        "a.py": '# see CLAUDE.md "Prose never goes in argv".\n',
        "b.py": '# (CLAUDE.md, "Every task carries an estimate")\n',
    })
    res = {r["file"].split("/")[-1]: r for r in rc.check(ws)}
    assert res["a.py"]["resolved"] is True
    assert res["b.py"]["resolved"] is False
    assert rc.main(["--workspace", str(ws)]) == 1


def test_hint_points_at_new_home(tmp_path):
    ws = _ws(tmp_path, "# AGENTS.md\n", {
        "a.py": '# CLAUDE.md "Never give money advice"\n',
        "b.py": "# CLAUDE.md's \"Old incident\" section\n",
    }, house="- Never give money advice. Report the figures.\n", history="## Old incident\n")
    res = {r["file"].split("/")[-1]: r for r in rc.check(ws)}
    assert res["a.py"]["hint"] == "now in agents/HOUSE_STYLE.md"
    assert "history" in res["b.py"]["hint"]


def test_normalisation_and_ellipsis(tmp_path):
    ws = _ws(tmp_path, "Builds run on Haiku agents, `isolation: \"worktree\"` always.\n", {
        "a.py": "# CLAUDE.md, “Builds run on Haiku agents… isolation:”\n",
        "b.py": "# CLAUDE.md, “Builds run on Haiku agents… sandbox: on”\n",
    })
    res = {r["file"].split("/")[-1]: r for r in rc.check(ws)}
    assert res["a.py"]["resolved"] is True
    assert res["b.py"]["resolved"] is False  # one piece missing is dangling


def test_shell_code_is_not_a_citation(tmp_path):
    ws = _ws(tmp_path, "# AGENTS.md\n", {
        "a.sh": '[ -f CLAUDE.md ] && [ -n "$X" ] || { echo "no"; }\n',
    })
    assert rc.check(ws) == []
    assert rc.main(["--workspace", str(ws)]) == 0


def test_tests_are_skipped(tmp_path):
    ws = _ws(tmp_path, "# AGENTS.md\n", {"test_x.py": '# CLAUDE.md "Gone section"\n'})
    assert rc.check(ws) == []


def test_live_workspace_is_clean():
    assert [r for r in rc.check(WS) if not r["resolved"]] == []
