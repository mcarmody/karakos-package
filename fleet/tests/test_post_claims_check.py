"""bin/post-claims-check.py and its enforcement in post-to-forum.py (NIENNA N-2026-11-01-070)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

CORE = Path(os.path.abspath(__file__)).parents[1]
CHECKER = CORE / "bin" / "post-claims-check.py"
POSTER = CORE / "skills" / "discord-forum-post" / "scripts" / "post-to-forum.py"

_spec = importlib.util.spec_from_file_location("post_claims_check", CHECKER)
pcc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pcc)

LOG_LINE = "pushes=11 pr=#796 sha=abc1234 date=2026-11-01 cause: lock held before the run"


def _write_claims(draft: Path, entries: list[dict]) -> None:
    draft.with_name(draft.name + ".claims.json").write_text(json.dumps(entries), encoding="utf-8")


@pytest.fixture
def setup(tmp_path: Path):
    src = tmp_path / "job.log"
    src.write_text(LOG_LINE + "\n", encoding="utf-8")
    draft = tmp_path / "reflection-2026-11-01-discord.md"
    draft.write_text("Pushed 11 commits, see #796 at abc1234 on 2026-11-01.\n", encoding="utf-8")
    claims = [
        {"claim": "11", "source": str(src), "quote": "pushes=11"},
        {"claim": "#796", "source": str(src), "quote": "pr=#796"},
        {"claim": "abc1234", "source": str(src), "quote": "sha=abc1234"},
        {"claim": "2026-11-01", "source": str(src), "quote": "date=2026-11-01"},
    ]
    return tmp_path, src, draft, claims


def test_clean_draft_passes(setup):
    _, _, draft, claims = setup
    _write_claims(draft, claims)
    assert pcc.check(draft) == []


def test_unlisted_figure_fails(setup):
    _, _, draft, claims = setup
    draft.write_text("Pushed 13 commits, see #796 at abc1234 on 2026-11-01.\n", encoding="utf-8")
    _write_claims(draft, claims)
    problems = pcc.check(draft)
    assert "unverified figure: 13" in problems


def test_quote_missing_from_source_fails(setup):
    _, src, draft, claims = setup
    claims[0] = {"claim": "11", "source": str(src), "quote": "pushes=99"}
    _write_claims(draft, claims)
    problems = pcc.check(draft)
    assert any(p.startswith("quote not found in") and "pushes=99" in p for p in problems)


def test_quote_whitespace_is_normalised(setup):
    _, src, draft, claims = setup
    claims[0] = {"claim": "11", "source": str(src), "quote": "pushes=11    sha=abc1234"}
    _write_claims(draft, claims)
    # the two pieces are not adjacent in the source line, so this one must fail
    assert any(p.startswith("quote not found in") for p in pcc.check(draft))
    claims[0] = {"claim": "11", "source": str(src), "quote": "pushes=11 \n pr=#796"}
    _write_claims(draft, claims)
    assert not any(p.startswith("quote not found in") for p in pcc.check(draft))


def test_missing_sidecar_fails(setup):
    _, _, draft, _ = setup
    problems = pcc.check(draft)
    assert len(problems) == 1 and problems[0].startswith("no claims sidecar")


def test_relative_source_resolves_against_root(tmp_path: Path):
    root = tmp_path / "home"
    (root / "agents" / "mnemosyne" / "logs").mkdir(parents=True)
    (root / "agents" / "mnemosyne" / "logs" / "push.log").write_text("pushes=7\n", encoding="utf-8")
    draft = tmp_path / "reflection-2026-11-01-discord.md"
    draft.write_text("Seven pushes: 7 today.\n", encoding="utf-8")
    _write_claims(draft, [{"claim": "7", "source": "agents/mnemosyne/logs/push.log",
                           "quote": "pushes=7"}])
    assert pcc.check(draft, root=root) == []


def test_pr_and_sha_tokens_detected():
    toks = pcc.figure_tokens("See #796 and commit 9f3c2ab1 for detail.")
    assert "#796" in toks
    assert "9f3c2ab1" in toks


def test_list_numbering_ignored():
    assert pcc.figure_tokens("1. first item\n2. second item\n10) tenth\n") == []


def test_dates_detected():
    toks = pcc.figure_tokens("ISO 2026-10-31 and short 10-31 here.")
    assert "2026-10-31" in toks
    assert "10-31" in toks


def test_cli_exit_codes(setup):
    _, _, draft, claims = setup
    _write_claims(draft, claims)
    ok = subprocess.run([sys.executable, str(CHECKER), str(draft)], capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    draft.write_text("Pushed 13 commits.\n", encoding="utf-8")
    bad = subprocess.run([sys.executable, str(CHECKER), str(draft)], capture_output=True, text=True)
    assert bad.returncode == 1
    assert "unverified figure: 13" in bad.stdout


def test_poster_refuses_reflection_without_sidecar_before_any_post(tmp_path: Path):
    draft = tmp_path / "reflection-2026-11-01-discord.md"
    draft.write_text("Pushed 11 commits, see #796.\n", encoding="utf-8")
    env = dict(os.environ, DISCORD_BOT_TOKEN="bogus-token-for-test")
    env.pop("CLAIMS_CHECK", None)
    r = subprocess.run(
        [sys.executable, str(POSTER), "--channel-id", "1", "--thread-name", "t",
         "--message-file", str(draft)],
        capture_output=True, text=True, env=env, timeout=60,
    )
    assert r.returncode == 2, r.stdout + r.stderr
    assert "no claims sidecar" in r.stderr
    assert "Thread created" not in r.stdout
