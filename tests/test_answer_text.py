"""How a turn's text blocks become one answer."""

import json

from test_stream_decode import _read, ags  # noqa: F401  (fixture)
from test_stream_decode import Stdout


def _text(body, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"content": [{"type": "text", "text": body}]}}


TOOL = {"type": "assistant", "parent_tool_use_id": None,
        "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}}


def answer(ags, *events):  # noqa: F811
    lines = [json.dumps(e).encode() + b"\n" for e in events]
    lines.append(json.dumps({"type": "result", "session_id": "s", "usage": {}}).encode() + b"\n")
    return _read(ags, Stdout(lines))[0]


def test_an_answer_repeated_after_a_tool_call_goes_out_once(ags):  # noqa: F811
    assert answer(ags, _text("All four are up."), TOOL, _text("All four are up.\n")) == "All four are up."


def test_text_before_and_after_a_tool_call_is_two_paragraphs(ags):  # noqa: F811
    assert answer(ags, _text("Checking."), TOOL, _text("All four are up.")) == "Checking.\n\nAll four are up."


def test_blocks_with_nothing_between_them_stay_joined(ags):  # noqa: F811
    assert answer(ags, _text("All four"), _text(" are up.")) == "All four are up."


def test_a_subagents_text_is_not_part_of_the_answer(ags):  # noqa: F811
    assert answer(ags, _text("Notes for my caller", parent="t1"), _text("Done.")) == "Done."
