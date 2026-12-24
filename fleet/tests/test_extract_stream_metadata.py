#!/usr/bin/env python3
"""
Taskboard 7a06e2fb: cost_events rows for agent='build'/'task' had NULL
model, effort and session_id (18/18) because bin/herald-relay.py's
_post_cost() never sent them. The data has to come from somewhere upstream
first — bin/extract-stream-metadata.sh already tracks the model from the
stream's own `system` init event, but never wrote it (or effort, which
isn't in the stream at all) to the metadata file it produces.

This pipes a small synthetic stream-json transcript (system -> assistant ->
result) through the real script and asserts the metadata file it writes
carries model, effort and session_id.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(os.path.abspath(__file__)).parent.parent
SCRIPT = REPO / "bin" / "extract-stream-metadata.sh"

STREAM_LINES = [
    {"type": "system", "subtype": "init", "model": "claude-sonnet-5"},
    {
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 100, "output_tokens": 20}},
    },
    {
        "type": "result",
        "session_id": "sess-abc123",
        "total_cost_usd": 0.0123,
        "usage": {"input_tokens": 100, "output_tokens": 20},
        "duration_ms": 4500,
        "subtype": "success",
        "num_turns": 1,
        "is_error": False,
    },
]


def _run_extractor(metadata_path: Path, env_extra: dict, unset: tuple = ()) -> dict:
    stream = "\n".join(json.dumps(line) for line in STREAM_LINES) + "\n"
    env = dict(os.environ)
    for key in unset:
        env.pop(key, None)
    env.update(env_extra)
    proc = subprocess.run(
        ["bash", str(SCRIPT), str(metadata_path)],
        input=stream,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 0, f"extractor exited {proc.returncode}: {proc.stderr}"
    assert metadata_path.exists(), f"no metadata file written; stderr:\n{proc.stderr}"
    return json.loads(metadata_path.read_text())


class TestExtractStreamMetadata(unittest.TestCase):
    def test_model_effort_and_session_id_with_build_effort_set(self):
        with tempfile.TemporaryDirectory() as td:
            meta_path = Path(td) / "meta.json"
            data = _run_extractor(meta_path, {"BUILD_EFFORT": "high"})
        self.assertEqual(data["model"], "claude-sonnet-5")
        self.assertEqual(data["effort"], "high")
        self.assertEqual(data["session_id"], "sess-abc123")
        self.assertEqual(data["total_cost_usd"], 0.0123)

    def test_effort_is_null_when_build_effort_unset(self):
        with tempfile.TemporaryDirectory() as td:
            meta_path = Path(td) / "meta.json"
            data = _run_extractor(meta_path, {}, unset=("BUILD_EFFORT",))
        self.assertEqual(data["model"], "claude-sonnet-5")
        self.assertIsNone(data["effort"])
        self.assertEqual(data["session_id"], "sess-abc123")

    def test_auth_error_result_event_surfaces_terminal_reason_and_result(self):
        # 2026-09-28: dispatch-build-20260928-6d1ad2/-d9453d failed exit 1
        # after one turn at $0, and the only place the real cause showed up
        # was the stream's terminal result event — is_error=true,
        # terminal_reason="api_error", result="Failed to authenticate:
        # OAuth session expired and could not be refreshed". Neither field
        # was ever extracted, so nothing downstream (log, inbox, Discord)
        # could surface it.
        auth_fail_lines = [
            {"type": "system", "subtype": "init", "model": "claude-sonnet-5"},
            {
                "type": "result",
                "session_id": "sess-authfail",
                "total_cost_usd": 0,
                "duration_ms": 1200,
                "subtype": "error",
                "num_turns": 1,
                "is_error": True,
                "terminal_reason": "api_error",
                "result": "Failed to authenticate: OAuth session expired and could not be refreshed",
            },
        ]
        stream = "\n".join(json.dumps(line) for line in auth_fail_lines) + "\n"
        env = dict(os.environ)
        env.pop("BUILD_EFFORT", None)
        with tempfile.TemporaryDirectory() as td:
            meta_path = Path(td) / "meta.json"
            proc = subprocess.run(
                ["bash", str(SCRIPT), str(meta_path)],
                input=stream,
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(meta_path.read_text())
        self.assertTrue(data["is_error"])
        self.assertEqual(data["terminal_reason"], "api_error")
        self.assertIn("OAuth session expired", data["result"])

    def test_result_text_is_truncated_to_300_chars(self):
        long_result = "x" * 1000
        lines = [
            {
                "type": "result",
                "session_id": "sess-long",
                "total_cost_usd": 0,
                "duration_ms": 100,
                "subtype": "error",
                "num_turns": 1,
                "is_error": True,
                "terminal_reason": "api_error",
                "result": long_result,
            },
        ]
        stream = "\n".join(json.dumps(line) for line in lines) + "\n"
        env = dict(os.environ)
        env.pop("BUILD_EFFORT", None)
        with tempfile.TemporaryDirectory() as td:
            meta_path = Path(td) / "meta.json"
            proc = subprocess.run(
                ["bash", str(SCRIPT), str(meta_path)],
                input=stream,
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(meta_path.read_text())
        self.assertLessEqual(len(data["result"]), 300)

    def test_model_is_null_when_no_system_event_seen(self):
        stream = "\n".join(
            json.dumps(line) for line in STREAM_LINES if line["type"] != "system"
        ) + "\n"
        env = dict(os.environ)
        env.pop("BUILD_EFFORT", None)
        with tempfile.TemporaryDirectory() as td:
            meta_path = Path(td) / "meta.json"
            proc = subprocess.run(
                ["bash", str(SCRIPT), str(meta_path)],
                input=stream,
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(meta_path.read_text())
        self.assertIsNone(data["model"])
        self.assertIsNone(data["effort"])


if __name__ == "__main__":
    unittest.main()
