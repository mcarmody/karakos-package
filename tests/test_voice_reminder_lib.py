"""lib/voice_reminder.py: length caps and the talker variant."""

import sys

from conftest import PACKAGE_ROOT

sys.path.insert(0, str(PACKAGE_ROOT / "lib"))
import voice_reminder  # noqa: E402


def agent_dir(ws):
    d = ws / "agents" / "helper"
    d.mkdir(parents=True)
    return d


def test_reminder_cut_at_line_break(tmp_path):
    line = "a" * 99
    (agent_dir(tmp_path) / "voice_reminder.md").write_text("\n".join([line] * 20))
    out = voice_reminder.load("helper", root=tmp_path)
    assert out == "\n".join([line] * 15)


def test_line_ending_exactly_at_the_cap_is_kept(tmp_path):
    first = "a" * voice_reminder.MAX_REMINDER_CHARS
    (agent_dir(tmp_path) / "voice_reminder.md").write_text(first + "\nmore")
    assert voice_reminder.load("helper", root=tmp_path) == first


def test_each_exemplar_capped(tmp_path):
    d = agent_dir(tmp_path)
    (d / "voice_reminder.md").write_text("Stay dry.")
    (d / "voice_exemplars.md").write_text("x" * 900 + "\n---\n" + "y" * 900)
    out = voice_reminder.load("helper", exemplars=2, root=tmp_path)
    assert "x" * 600 in out and "x" * 601 not in out
    assert "y" * 600 in out and "y" * 601 not in out


def test_talker_reads_its_own_file(tmp_path):
    d = agent_dir(tmp_path)
    (d / "voice_reminder.md").write_text("Plain.")
    (d / "voice_talker.md").write_text("Spoken.")
    assert voice_reminder.load("helper", root=tmp_path, variant="talker") == "Spoken."
    assert voice_reminder.load("helper", root=tmp_path) == "Plain."


def test_talker_falls_back_to_reminder(tmp_path):
    (agent_dir(tmp_path) / "voice_reminder.md").write_text("Plain.")
    assert voice_reminder.load("helper", root=tmp_path, variant="talker") == "Plain."
