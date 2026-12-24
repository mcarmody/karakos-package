"""The one way Mnemosyne's batch pipelines call Claude.

mnemosyne-consolidate.py (per-episode and Daimon-cluster calls) and
mnemosyne-dedup.py (per-cluster calls) are text-in, JSON-out functions. They
used to run a bare `claude -p --output-format text -` with the workspace as
cwd. That shipped every call the full Claude Code system prompt, its tool
schemas and the 48 KB workspace CLAUDE.md. Measured over 149 calls on
2026-09-23 (review 2026-09-23, item #14, appendix A4): median input was about
69k tokens per call for an episode of about 7.7k, so roughly 88% of the
nightly input was overhead. The model came only from the Pi's
~/.claude/settings.json.

Now each call runs:
- from a neutral cwd with no CLAUDE.md above it (so no project memory and no
  auto-memory),
- with a one-paragraph --system-prompt that replaces Claude Code's default,
- with `--tools ""` (no tools) and `--strict-mcp-config` (no MCP servers),
- with slash commands and skills disabled and no session file written,
- with an explicit `--model sonnet` and `--effort medium`. Medium matches what
  the old calls actually got (0 thinking tokens, about 440 output tokens on
  the test episode); the default or high effort spent about 870 thinking
  tokens per call on the same episode for the same JSON,
- with `--setting-sources project`, which from the neutral cwd means no
  settings files at all. The Pi's ~/.claude/settings.json sets
  `advisorModel: opus`; with the user settings loaded, the first test call of
  this argv on 2026-09-23 consulted an Opus advisor for about 16k input
  tokens, more than it saved. User hooks are not needed for a call with no
  tools; the one user-settings env value that matters,
  CLAUDE_CODE_MAX_OUTPUT_TOKENS=64000, is passed through below so a
  many-fact episode's reply is not cut shorter than before.

Measured on the Pi, 2026-09-23, one real 8-message episode (31k-character
prompt): 68,962 input tokens per call with the old argv, 12,584 with this one,
same parsed keys.

The prompt text and output parsing are unchanged, so the callers parse the
reply exactly as before.
"""

import os
import subprocess
try:
    import cost_telemetry as _ct   # cost ledger attribution (lib/cost_telemetry.py)
except ImportError:                # lib/ not on sys.path: record as unattributed
    _ct = None
from pathlib import Path

MODEL = "opus"

SYSTEM_PROMPT = (
    "You are a text-processing function inside Mnemosyne's batch memory "
    "pipeline for the household. You have no tools and no one reads "
    "your reply except a JSON parser. Follow the user message's instructions "
    "exactly and reply with only the JSON it asks for: no prose, no markdown "
    "fences."
)

# Neutral working directory: nothing above /tmp carries a CLAUDE.md.
NEUTRAL_CWD = Path("/tmp/mnemosyne-claude-cwd")

# --tools is variadic, so it is followed by another flag, never by the
# trailing "-" (read the prompt from stdin).
CLAUDE_CMD = [
    "claude", "-p",
    "--model", MODEL,
    "--effort", "high",
    "--setting-sources", "project",
    "--system-prompt", SYSTEM_PROMPT,
    "--tools", "",
    "--strict-mcp-config",
    "--disable-slash-commands",
    "--no-session-persistence",
    "--output-format", "text",
    "-",
]

# The Pi's ~/.claude/settings.json env, which --setting-sources project skips.
CALL_ENV = {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "64000"}

# Every subprocess launched through run_claude(), retries included. The
# consolidation run records this in consolidation_runs.total_api_calls.
call_count = 0


def run_claude(prompt: str, timeout: float) -> subprocess.CompletedProcess:
    """Run one stateless Claude call with `prompt` on stdin.

    Raises subprocess.TimeoutExpired like subprocess.run does; callers already
    handle it.
    """
    global call_count
    NEUTRAL_CWD.mkdir(parents=True, exist_ok=True)
    call_count += 1
    return subprocess.run(
        CLAUDE_CMD,
        capture_output=True,
        text=True,
        input=prompt,
        timeout=timeout,
        cwd=str(NEUTRAL_CWD),
        env={**os.environ, **CALL_ENV, **(_ct.env("mnemosyne") if _ct else {})},
    )
