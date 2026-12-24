#!/usr/bin/env python3
"""
Heartbeat Log Extractor

Reads Claude Code session JSONL files and outputs a filtered, human-readable
summary for memory consolidation. Includes user messages, assistant replies,
tool call names, and errors. Excludes tool results, system prompts, and
binary content.

Usage:
    heartbeat-extract-logs.py                    # Since last marker
    heartbeat-extract-logs.py --since 2h         # Last 2 hours
    heartbeat-extract-logs.py --agent herald     # Herald sessions only
    heartbeat-extract-logs.py --agent amos       # The primary amos leg only
    heartbeat-extract-logs.py --agent amos-crab  # Just the amos-crab leg
    heartbeat-extract-logs.py --agent all        # Every agents-amos* leg, consolidated
    heartbeat-extract-logs.py --max-tokens 2000  # Limit output size

PROJECTS_DIR used to be a single hardcoded path
(~/.claude/projects/<encoded-workspace>) that stopped holding
fresh Amos sessions: since the move to the desktop, real session transcripts for the amos/amos-crab/amos-dashboard/
amos-shared legs live under ~/.claude/projects/*agents-<leg>* on whichever
host that leg actually runs on (the desktop, for all four, confirmed
2026-09-18). --agent also used to be a lie: it only picked the since-marker
file (get_since_from_marker), never filtered which sessions were read. Both
fixed below by discovering leg directories from ~/.claude/projects/ itself
(mirroring bin/friction-sensor.py's TRANSCRIPT_GLOBS/leg_of, which solved
the identical multi-leg-discovery problem for the friction sensor on
2026-09-06) rather than hardcoding a list that will drift again.
"""

import argparse
import glob
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Claude Code stores session JSONLs under here, one directory per agent leg
# (directory name ends in ...-agents-<leg>, e.g. ...-agents-amos-crab).
PROJECTS_ROOT = Path.home() / ".claude" / "projects"
MARKER_DIR = Path.home() / ".karakos" / "heartbeats"

# Approximate tokens per character (conservative)
CHARS_PER_TOKEN = 4


def leg_of(dirname):
    """Extract the leg name (e.g. 'amos', 'amos-crab', 'herald') from a
    ~/.claude/projects/ directory name of the form
    ...-pty-supervisor-agents-<leg>. None for anything that isn't an
    agent-leg directory (the legacy bare-workspace dir, build-worktree dirs)."""
    m = re.search(r'agents-([a-z0-9-]+)$', dirname)
    return m.group(1) if m else None


def resolve_agent_dirs(agent):
    """Which ~/.claude/projects/ directories hold sessions for --agent, on
    THIS host. 'all' is the consolidated umbrella (decision
    (c)): every discovered agents-amos* leg dir, so a leg added later is
    picked up automatically the same way friction-sensor.py's TRANSCRIPT_GLOBS
    discovers new legs rather than needing to be listed. A specific amos-family
    leg name ('amos', 'amos-crab', ...) is an exact filter to just that leg --
    a real fix for the old --agent, which only ever touched the since-marker
    lookup and never filtered which sessions were read.

    'herald' is a deliberate special case, NOT a leg-name match against
    .../agents-herald: bin/herald-heartbeat.sh (the only caller that passes
    --agent herald) does `cd "$WORKSPACE"` and then a bare `claude -p` for
    its own heartbeat pass, so ITS session lands in the legacy bare
    per-workspace dir this script used to hardcode as PROJECTS_DIR -- not in
    .../agents-herald, which is the separate, long-running
    herald-pty-supervisor.service persona's own conversation history.
    Confirmed live on the Pi 2026-09-18: the bare dir's jsonls are spaced
    ~30 min apart, matching herald-heartbeat.sh's own cron cadence exactly
    (11,41 * * * *). Unlike the amos family, this was never wrong -- Herald
    never moved hosts in TARTARUS -- so it keeps the old hardcoded behavior
    rather than being folded into the agents-<leg> discovery below."""
    if not PROJECTS_ROOT.exists():
        return []
    if agent == 'herald':
        legacy = PROJECTS_ROOT / str(Path.home() / ".karakos" / "workspace").replace("/", "-").replace(".", "-")
        return [legacy] if legacy.is_dir() else []
    dirs = []
    for d in sorted(PROJECTS_ROOT.iterdir()):
        if not d.is_dir():
            continue
        leg = leg_of(d.name)
        if leg is None:
            continue
        if agent == 'all':
            if leg == 'amos' or leg.startswith('amos-'):
                dirs.append(d)
        elif leg == agent:
            dirs.append(d)
    return dirs


def parse_since(since_str):
    """Parse --since argument. Accepts ISO timestamps or relative durations like '2h', '30m'."""
    if since_str is None:
        return None

    # Relative duration
    match = re.match(r'^(\d+)([hm])$', since_str)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        delta = timedelta(hours=amount) if unit == 'h' else timedelta(minutes=amount)
        return datetime.now(timezone.utc) - delta

    # ISO timestamp
    try:
        dt = datetime.fromisoformat(since_str.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        print(f"Error: cannot parse --since '{since_str}'", file=sys.stderr)
        sys.exit(1)


def get_since_from_marker(agent):
    """Read the marker file mtime as the since timestamp."""
    marker = MARKER_DIR / f"memory-extract-{agent}"
    if marker.exists():
        mtime = os.path.getmtime(marker)
        return datetime.fromtimestamp(mtime, tz=timezone.utc)
    # Default: 2 hours ago
    return datetime.now(timezone.utc) - timedelta(hours=2)


def find_session_files(since_dt, agent_dirs):
    """Find all JSONL session files modified since the given timestamp,
    across every resolved leg directory for --agent."""
    since_epoch = since_dt.timestamp()
    files = []
    for d in agent_dirs:
        for f in glob.glob(str(d / "*.jsonl")):
            if os.path.getmtime(f) >= since_epoch:
                files.append(f)
    return sorted(files, key=os.path.getmtime)


def extract_text_from_content(content):
    """Extract plain text from a message content field (string or list of blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get('type') == 'text':
                    parts.append(block.get('text', ''))
            elif isinstance(block, str):
                parts.append(block)
        return '\n'.join(parts)
    return ''


def extract_tool_calls(content):
    """Extract tool call summaries from assistant content blocks."""
    calls = []
    if not isinstance(content, list):
        return calls
    for block in content:
        if isinstance(block, dict) and block.get('type') == 'tool_use':
            name = block.get('name', 'unknown')
            inp = block.get('input', {})
            # Summarize input — just keys and short values
            summary_parts = []
            for k, v in inp.items():
                v_str = str(v)
                if len(v_str) > 200:
                    v_str = v_str[:200] + '...'
                summary_parts.append(f"{k}={v_str}")
            summary = ', '.join(summary_parts[:5])  # Max 5 params shown
            if len(summary) > 300:
                summary = summary[:300] + '...'
            calls.append((name, summary))
    return calls


def strip_thinking(text):
    """Remove <thinking> blocks from assistant text — internal reasoning, not spoken output."""
    return re.sub(r'<thinking>.*?</thinking>', '', text, flags=re.DOTALL).strip()


def process_session(filepath, since_dt):
    """Process a single session JSONL file, returning filtered entries."""
    entries = []
    since_epoch_ms = since_dt.timestamp() * 1000

    with open(filepath, 'r', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue

            # Skip entries before our time window
            ts = data.get('timestamp')
            if isinstance(ts, (int, float)) and ts < since_epoch_ms:
                continue
            if isinstance(ts, str):
                try:
                    entry_dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
                    if entry_dt < since_dt:
                        continue
                except ValueError:
                    pass

            entry_type = data.get('type', '')
            msg = data.get('message', {})

            # Format timestamp for output
            time_str = ''
            if isinstance(ts, str):
                try:
                    entry_dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
                    # Convert to Pacific
                    pacific_offset = timedelta(hours=-7)  # PDT
                    pacific_dt = entry_dt + pacific_offset
                    time_str = pacific_dt.strftime('%H:%M')
                except ValueError:
                    time_str = '??:??'
            elif isinstance(ts, (int, float)):
                try:
                    entry_dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
                    pacific_offset = timedelta(hours=-7)
                    pacific_dt = entry_dt + pacific_offset
                    time_str = pacific_dt.strftime('%H:%M')
                except (ValueError, OSError):
                    time_str = '??:??'

            if entry_type == 'user':
                role = msg.get('role', '')
                content = msg.get('content', '')

                # Skip tool results (they come as user messages with tool_result blocks)
                if isinstance(content, list):
                    has_tool_result = any(
                        isinstance(b, dict) and b.get('type') == 'tool_result'
                        for b in content
                    )
                    if has_tool_result:
                        continue
                    # Also skip system prompt injections
                    text = extract_text_from_content(content)
                    if text.startswith('# /') or '<system-reminder>' in text:
                        continue
                else:
                    text = content

                # Skip system-reminder messages and boot transcripts
                if '<system-reminder>' in text:
                    # Strip system-reminder blocks and check if anything meaningful remains
                    cleaned = re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.DOTALL).strip()
                    if len(cleaned) < 20:
                        continue
                    text = cleaned

                if role == 'user' and text.strip():
                    clean = text.strip()
                    # Cap individual user messages at 500 chars
                    if len(clean) > 500:
                        clean = clean[:500] + '...[truncated]'
                    if clean:
                        entries.append(f"[{time_str} USER] {clean}")

            elif entry_type == 'assistant':
                content = msg.get('content', [])

                # Extract text (strip thinking blocks)
                text = extract_text_from_content(content)
                text = strip_thinking(text)

                if text.strip():
                    # Cap individual assistant messages at 500 chars
                    assistant_text = text.strip()
                    if len(assistant_text) > 500:
                        assistant_text = assistant_text[:500] + '...[truncated]'
                    entries.append(f"[{time_str} AMOS] {assistant_text}")

                # Extract tool calls
                for tool_name, tool_summary in extract_tool_calls(content):
                    entries.append(f"[{time_str} TOOL] {tool_name}: {tool_summary}")

            # Capture explicit error entries (not just any message containing "error")
            if entry_type == 'error':
                error_text = str(data.get('message', ''))[:300]
                entries.append(f"[{time_str} ERROR] {error_text}")
            elif entry_type == 'assistant' and isinstance(content, list):
                # Check for tool_use errors in content blocks
                for block in content:
                    if isinstance(block, dict) and block.get('type') == 'tool_result':
                        if block.get('is_error', False):
                            err_content = extract_text_from_content(block.get('content', ''))[:200]
                            entries.append(f"[{time_str} ERROR] {err_content}")

    return entries


def truncate_entries(entries, max_chars):
    """Truncate entries to fit within max_chars, preserving key content."""
    total = sum(len(e) + 1 for e in entries)  # +1 for newline
    if total <= max_chars:
        return entries

    # Separate by type, keeping original indices for ordering
    errors = [(i, e) for i, e in enumerate(entries) if 'ERROR]' in e]
    user_msgs = [(i, e) for i, e in enumerate(entries) if 'USER]' in e]
    assistant = [(i, e) for i, e in enumerate(entries) if 'AMOS]' in e]
    tools = [(i, e) for i, e in enumerate(entries) if 'TOOL]' in e]

    # Budget allocation: errors get priority, then split between user/assistant/tools
    per_entry_cap = 300  # Hard cap per entry when truncating

    def cap(entry):
        if len(entry) > per_entry_cap:
            return entry[:per_entry_cap] + '...'
        return entry

    # Build result: all errors, last N user messages, last N assistant messages, last N tools
    # Scale N based on budget
    budget = max_chars
    result_items = []

    # 1. All errors (capped)
    for i, e in errors:
        result_items.append((i, cap(e)))

    used = sum(len(e) + 1 for _, e in result_items)
    remaining_budget = budget - used

    # 2. Allocate remaining budget: 40% user, 40% assistant, 20% tools
    user_budget = int(remaining_budget * 0.4)
    assistant_budget = int(remaining_budget * 0.4)
    tool_budget = int(remaining_budget * 0.2)

    def fill_from(items, budget_chars):
        """Take items from the end (newest) until budget exhausted."""
        selected = []
        used = 0
        for i, e in reversed(items):
            capped = cap(e)
            cost = len(capped) + 1
            if used + cost > budget_chars:
                break
            selected.append((i, capped))
            used += cost
        return selected

    result_items.extend(fill_from(user_msgs, user_budget))
    result_items.extend(fill_from(assistant, assistant_budget))
    result_items.extend(fill_from(tools, tool_budget))

    # Sort by original index to maintain chronological order
    result_items.sort(key=lambda x: x[0])
    return [e for _, e in result_items]


def main():
    parser = argparse.ArgumentParser(description='Extract filtered session logs for heartbeat memory consolidation')
    parser.add_argument('--since', type=str, default=None,
                        help='Only include entries after this time (ISO timestamp or relative like "2h", "30m")')
    parser.add_argument('--agent', type=str, default='amos',
                        help="Which leg's sessions to extract: an exact leg name "
                             "(amos, amos-crab, amos-dashboard, amos-shared, herald, ...) "
                             "or 'all' for every agents-amos* leg on this host, consolidated. "
                             "Default: amos")
    parser.add_argument('--max-tokens', type=int, default=4000,
                        help='Maximum output size in approximate tokens (default: 4000)')
    args = parser.parse_args()

    # Determine since timestamp
    if args.since:
        since_dt = parse_since(args.since)
    else:
        since_dt = get_since_from_marker(args.agent)

    agent_dirs = resolve_agent_dirs(args.agent)
    if not agent_dirs:
        # No matching leg directory on THIS host is expected, not an error --
        # e.g. the desktop legs have no session dir on the Pi, and vice versa
        # for herald. No output = nothing to consolidate (same contract as
        # "no session files found" below).
        print(f"No session directory found for --agent {args.agent} on this host",
              file=sys.stderr)
        sys.exit(0)

    # Find relevant session files
    session_files = find_session_files(since_dt, agent_dirs)
    if not session_files:
        # No output = nothing to consolidate
        sys.exit(0)

    # Process all sessions
    all_entries = []
    for sf in session_files:
        entries = process_session(sf, since_dt)
        all_entries.extend(entries)

    if not all_entries:
        sys.exit(0)

    # Truncate if needed
    max_chars = args.max_tokens * CHARS_PER_TOKEN
    all_entries = truncate_entries(all_entries, max_chars)

    # Output
    for entry in all_entries:
        print(entry)


if __name__ == '__main__':
    main()
