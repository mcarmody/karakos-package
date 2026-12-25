"""Unit tests for bin/check-heredoc-python.py — previously untested (93 lines
of real parsing logic: heredoc detection, dash-strip mode, line-continuation
skip, comment-line guard), found during the 2026-08-30 overnight code-quality
pass.

Covers check_file()'s core cases and main()'s exit codes.
"""

import importlib.util
import os
import pathlib
import sys

REPO = pathlib.Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(REPO / "bin"))

_spec = importlib.util.spec_from_file_location(
    "check_heredoc_python", REPO / "bin" / "check-heredoc-python.py"
)
chp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(chp)


def _write(tmp_path, name, content):
    p = tmp_path / name
    p.write_text(content)
    return p


def test_clean_quoted_heredoc_has_no_errors(tmp_path):
    p = _write(tmp_path, "a.sh", "python3 - <<'PY'\nprint('hi')\nPY\n")
    assert chp.check_file(str(p)) == []


def test_syntax_error_is_reported_with_correct_line(tmp_path):
    p = _write(
        tmp_path,
        "b.sh",
        "#!/bin/bash\n"
        "python3 - <<'PY'\n"
        "def f(:\n"
        "    pass\n"
        "PY\n",
    )
    errors = chp.check_file(str(p))
    assert len(errors) == 1
    line, msg = errors[0]
    assert line == 3  # 1-indexed source line of "def f(:"


def test_unquoted_heredoc_is_not_checked(tmp_path):
    p = _write(tmp_path, "c.sh", "python3 - <<PY\ndef f(:\nPY\n")
    assert chp.check_file(str(p)) == []


def test_comment_line_matching_pattern_is_skipped(tmp_path):
    # A comment documenting the pattern must not be parsed as a heredoc open,
    # and must not swallow the real heredoc that follows it.
    p = _write(
        tmp_path,
        "d.sh",
        "# python3 - <<'PY' already takes stdin\n"
        "python3 - <<'PY'\n"
        "def f(:\n"
        "PY\n",
    )
    errors = chp.check_file(str(p))
    assert len(errors) == 1
    assert errors[0][0] == 3


def test_line_continuation_before_heredoc_body(tmp_path):
    p = _write(
        tmp_path,
        "e.sh",
        "python3 - <<'PY' || \\\n"
        "  echo fallback\n"
        "def f(:\n"
        "PY\n",
    )
    errors = chp.check_file(str(p))
    assert len(errors) == 1
    assert errors[0][0] == 3


def test_dash_variant_allows_tab_indented_delimiter(tmp_path):
    p = _write(
        tmp_path,
        "f.sh",
        "python3 - <<-'PY'\n"
        "\tdef f(:\n"
        "\tPY\n",
    )
    errors = chp.check_file(str(p))
    assert len(errors) == 1


def test_unclosed_heredoc_reports_nothing(tmp_path):
    p = _write(tmp_path, "g.sh", "python3 - <<'PY'\ndef f(:\n")
    assert chp.check_file(str(p)) == []


def test_main_returns_zero_for_clean_files(tmp_path, capsys):
    p = _write(tmp_path, "h.sh", "python3 - <<'PY'\nprint(1)\nPY\n")
    rc = chp.main(["prog", str(p)])
    assert rc == 0
    assert "OK" in capsys.readouterr().out


def test_main_returns_one_and_reports_when_errors_found(tmp_path, capsys):
    p = _write(tmp_path, "i.sh", "python3 - <<'PY'\ndef f(:\nPY\n")
    rc = chp.main(["prog", str(p)])
    out = capsys.readouterr().out
    assert rc == 1
    assert str(p) in out
    assert "SyntaxError" in out
