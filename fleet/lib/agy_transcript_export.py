"""agy_transcript_export — turn agy's transcript_full.jsonl into Claude-shaped transcripts.

agy keeps every conversation in
~/.gemini/antigravity-cli/brain/<conversation>/.system_generated/logs/transcript_full.jsonl
and writes nothing under ~/.claude/projects. This module converts that file into
~/.claude/projects/agy-<agent>/<conversation>.jsonl so NIENNA, ERECH, order-audit and
the usage scan read agy turns the same way they read Claude Code turns.

Append-only with a per-conversation cursor in STATE_DIR. A missing or resized output
file triggers a full re-export (uuids are deterministic, so the rebuild is identical).
Design: agents/amos/... spec agy-transcript-export (2026-11-29).
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sys
import uuid
from pathlib import Path

# Run directly, sys.path[0] is the folder behind this file's link (the engine): put ours first.
sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent))
import paths  # noqa: E402

BRAIN_DIR = Path(os.environ.get("AGY_BRAIN_DIR") or Path.home() / ".gemini" / "antigravity-cli" / "brain")
PROJECTS_DIR = Path(os.environ.get("CLAUDE_PROJECTS_DIR") or Path.home() / ".claude" / "projects")
STATE_DIR = Path(os.environ["AGY_EXPORT_STATE_DIR"]) if os.environ.get("AGY_EXPORT_STATE_DIR") else paths.state() / "agy-export"

MESSAGE_MARKER = "\n--- message ---\n"
UUID_NS = uuid.UUID("6f1f6c1e-6f43-4a53-9b0a-3a6f3a0c5e11")

USER_OPEN = "<USER_REQUEST>\n"
SYSTEM_OPEN = "<SYSTEM_MESSAGE>\n"
SYSTEM_CLOSE = "\n</SYSTEM_MESSAGE>"
STOP_PREFIX = "Stop hook blocked termination: "
CONV_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
EXIT_RE = re.compile(r"Command exited with code (-?\d+)\.")
OUTPUT_HEAD = "Command output:\n"
NO_RESULT = "[no result recorded by agy]"


# ---------------------------------------------------------------- paths and agents

def transcript_path(conversation_id: str) -> Path:
    return BRAIN_DIR / conversation_id / ".system_generated" / "logs" / "transcript_full.jsonl"


def agent_for_cwd(cwd: str | None) -> str:
    if not cwd:
        return "batch"
    p = str(cwd)
    m = re.search(r"/agents/([^/]+)", p)
    if m:
        return m.group(1)
    if any(seg in p for seg in ("/build-worktrees/", "/build-repos/", "/build-tasks/", "/build-scratch/")):
        return "build"
    return "batch"


# ---------------------------------------------------------------- pure conversion helpers

def split_prompt(content: str) -> str:
    text = content or ""
    i = text.find(USER_OPEN)
    if i >= 0:
        start = i + len(USER_OPEN)
        j = text.find("\n</USER_REQUEST>", start)
        body = text[start:j] if j >= 0 else text[start:]
    else:
        body = text
    if MESSAGE_MARKER in body:
        body = body.split(MESSAGE_MARKER, 1)[1]
    return body.strip()


def claude_tool(agy_name: str, args: dict) -> tuple[str, dict]:
    try:
        if agy_name == "run_command":
            return "Bash", {"command": args["CommandLine"]}
        if agy_name == "read_file":
            out: dict = {"file_path": args["Path"]}
            start, end = args.get("StartLine"), args.get("EndLine")
            if isinstance(start, int) and isinstance(end, int):
                out["offset"] = start
                out["limit"] = end - start + 1
            return "Read", out
        if agy_name == "write_file":
            return "Write", {"file_path": args["Path"], "content": args["Content"]}
        if agy_name == "edit_file":
            return "Edit", {
                "file_path": args["Path"],
                "old_string": args.get("Target", ""),
                "new_string": args.get("Replacement", ""),
            }
        if agy_name == "call_mcp_tool":
            return f"mcp__{args['ServerName']}__{args['ToolName']}", dict(args.get("Arguments") or {})
        if agy_name == "search_web":
            return "WebSearch", {"query": args["query"]}
    except (KeyError, TypeError, AttributeError, ValueError):
        pass
    return agy_name, args


_RENAMES = {
    "run_command": {"command": "CommandLine"},
    "read_file": {"file_path": "Path"},
    "write_file": {"file_path": "Path", "content": "Content"},
    "edit_file": {"file_path": "Path", "old_string": "Target", "new_string": "Replacement"},
}


def unclaude_input(agy_name: str, claude_input: dict) -> dict:
    if not isinstance(claude_input, dict) or agy_name not in _RENAMES:
        return claude_input
    rename = _RENAMES[agy_name]
    out = {rename.get(k, k): v for k, v in claude_input.items()}
    if agy_name == "read_file" and "offset" in claude_input:
        out.pop("offset", None)
        out["StartLine"] = claude_input["offset"]
        if isinstance(claude_input.get("limit"), int):
            out.pop("limit", None)
            out["EndLine"] = claude_input["offset"] + claude_input["limit"] - 1
    return out


def normalize_result(agy_name: str, content: str, status: str, error: str | None) -> tuple[str, bool]:
    text = "\n".join(
        line for line in (content or "").replace("\r\n", "\n").split("\n")
        if not line.startswith(("Created At:", "Completed At:"))
    )
    if status == "ERROR":
        return (error or text), True
    if status == "RUNNING":
        return text, False
    if agy_name == "run_command":
        m = EXIT_RE.search(text)
        if m:
            code = int(m.group(1))
            idx = text.find(OUTPUT_HEAD)
            output = text[idx + len(OUTPUT_HEAD):] if idx >= 0 else text[m.end():].lstrip("\n")
            if code != 0:
                return f"Exit code {code}\n{output}", True
            return output, False
    return text, False


def _ts(created_at: str | None) -> str | None:
    if not created_at:
        return None
    if "." in created_at or not created_at.endswith("Z"):
        return created_at
    return created_at[:-1] + ".000Z"


def _new_state(agent: str) -> dict:
    return {"step_cursor": -1, "pending": [], "last_uuid": None, "agent": agent, "size": 0, "dropped": 0}


def _inner_system(content: str) -> str:
    start = content.find(SYSTEM_OPEN)
    if start < 0:
        return content.strip()
    start += len(SYSTEM_OPEN)
    end = content.rfind(SYSTEM_CLOSE)
    inner = content[start:end] if end >= start else content[start:]
    return inner.strip()


def convert(rows: list[dict], state: dict, conversation_id: str, agent: str, cwd: str) -> tuple[list[dict], dict]:
    st = dict(_new_state(agent))
    st.update({k: v for k, v in (state or {}).items() if v is not None})
    st["pending"] = [dict(p) for p in st.get("pending") or []]
    out: list[dict] = []
    cur = {"step": None, "n": 0}

    def emit(step: int, ts: str | None, body: dict) -> None:
        if cur["step"] != step:
            cur["step"], cur["n"] = step, 0
        n = cur["n"]
        cur["n"] += 1
        uid = str(uuid.uuid5(UUID_NS, f"{conversation_id}:{step}:{n}"))
        rec = {
            "parentUuid": st["last_uuid"],
            "isSidechain": False,
            "sessionId": conversation_id,
            "uuid": uid,
            "timestamp": ts,
            "cwd": cwd,
            "version": "agy-export",
            "userType": "external",
            "entrypoint": "agy-export",
            "agy": {"step_index": step},
        }
        rec.update(body)
        st["last_uuid"] = uid
        out.append(rec)

    def flush(step: int, ts: str | None) -> None:
        for p in st["pending"]:
            emit(step, ts, {"type": "user", "message": {"role": "user", "content": [{
                "type": "tool_result", "tool_use_id": p["id"], "content": NO_RESULT, "is_error": True}]}})
        st["pending"] = []

    for row in rows:
        if not isinstance(row, dict):
            continue
        step = row.get("step_index")
        if not isinstance(step, int) or step <= st["step_cursor"]:
            continue
        kind = row.get("type")
        ts = _ts(row.get("created_at"))

        if kind == "USER_INPUT":
            flush(step, ts)
            emit(step, ts, {"type": "user", "message": {"role": "user",
                                                         "content": split_prompt(row.get("content") or "")}})

        elif kind == "PLANNER_RESPONSE":
            flush(step, ts)
            calls = [c for c in (row.get("tool_calls") or []) if isinstance(c, dict)]
            blocks: list[dict] = []
            if row.get("thinking"):
                blocks.append({"type": "thinking", "thinking": row["thinking"], "signature": ""})
            if row.get("content"):
                blocks.append({"type": "text", "text": row["content"]})
            for i, call in enumerate(calls):
                agy_name = str(call.get("name") or "")
                cname, cinput = claude_tool(agy_name, call.get("args") or {})
                tid = f"toolu_agy_{conversation_id[:8]}_{step}_{i}"
                blocks.append({"type": "tool_use", "id": tid, "name": cname, "input": cinput,
                               "agy_name": agy_name})
                st["pending"].append({"id": tid, "name": agy_name})
            mid = f"msg_agy_{conversation_id[:8]}_{step}"
            usage = {
                "input_tokens": row.get("input_tokens") or 0,
                "output_tokens": row.get("output_tokens") or 0,
                "cache_read_input_tokens": row.get("cache_read_tokens") or 0,
                "cache_creation_input_tokens": 0,
            }
            stop = "tool_use" if calls else "end_turn"
            for block in blocks:
                emit(step, ts, {"type": "assistant", "message": {
                    "id": mid, "type": "message", "role": "assistant", "model": row.get("model") or "",
                    "content": [block], "stop_reason": stop, "usage": usage}})

        elif kind == "GENERIC":
            if not st["pending"]:
                st["dropped"] += 1
            else:
                p = st["pending"].pop(0)
                err = row.get("error")
                text, is_err = normalize_result(p["name"], row.get("content") or "",
                                                str(row.get("status") or ""),
                                                str(err) if err else None)
                emit(step, ts, {"type": "user", "message": {"role": "user", "content": [{
                    "type": "tool_result", "tool_use_id": p["id"], "content": text, "is_error": is_err}]}})

        elif kind == "SYSTEM_MESSAGE":
            inner = _inner_system(row.get("content") or "")
            if inner.startswith(STOP_PREFIX):
                emit(step, ts, {"type": "user", "message": {"role": "user",
                                                             "content": inner[len(STOP_PREFIX):]}})
            else:
                emit(step, ts, {"type": "user", "isMeta": True,
                                "message": {"role": "user", "content": inner}})

        st["step_cursor"] = step

    return out, st


# ---------------------------------------------------------------- file I/O

def read_transcript(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    continue  # half-written line: picked up whole on the next export
                if isinstance(obj, dict):
                    rows.append(obj)
    except OSError:
        return []
    return rows


def _load_state(path: Path, agent: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return _new_state(agent)


def _save_state(path: Path, state: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, path)


def _export_locked(conversation_id: str, agent: str, cwd: str, pdir: Path, sdir: Path) -> dict:
    rows = read_transcript(transcript_path(conversation_id))
    state_path = sdir / f"{conversation_id}.json"
    state = _load_state(state_path, agent)
    out_dir = pdir / f"agy-{agent}"
    out_path = out_dir / f"{conversation_id}.jsonl"

    # Reset when the output is missing or its size is not the size we last recorded
    # (smaller: truncated or deleted; larger: a crash after append, before the state save).
    on_disk = out_path.stat().st_size if out_path.exists() else -1
    reset = on_disk < 0 or on_disk != int(state.get("size") or 0)
    if reset:
        state = _new_state(agent)

    records, st = convert(rows, state, conversation_id, agent, cwd)

    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    mode = "wb" if reset else "ab"
    with open(out_path, mode) as f:
        for rec in records:
            f.write((json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8"))
        f.flush()
    st["size"] = out_path.stat().st_size
    _save_state(state_path, st)
    return {"path": str(out_path), "appended": len(records), "cursor": st["step_cursor"]}


def export_conversation(conversation_id: str, agent: str, cwd: str = "",
                        projects_dir: Path | str | None = None,
                        state_dir: Path | str | None = None) -> dict:
    empty = {"path": None, "appended": 0, "cursor": -1}
    if not conversation_id or not CONV_ID_RE.fullmatch(conversation_id):
        return empty
    if not transcript_path(conversation_id).is_file():
        return empty
    pdir = Path(projects_dir) if projects_dir else PROJECTS_DIR
    sdir = Path(state_dir) if state_dir else STATE_DIR
    try:
        sdir.mkdir(parents=True, exist_ok=True)
        lock_path = sdir / f"{conversation_id}.lock"
        with open(lock_path, "a") as lock_f:
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            try:
                return _export_locked(conversation_id, agent, cwd or "", pdir, sdir)
            finally:
                fcntl.flock(lock_f, fcntl.LOCK_UN)
    except OSError:
        return empty


def find_conversation(prompt_text: str, started_at: float, brain_dir: Path | str | None = None) -> str | None:
    tail = (prompt_text or "").strip()[-200:]
    if not tail:
        return None
    bdir = Path(brain_dir) if brain_dir else BRAIN_DIR
    try:
        entries = list(bdir.iterdir())
    except OSError:
        return None
    cands = []
    for d in entries:
        t = d / ".system_generated" / "logs" / "transcript_full.jsonl"
        try:
            mt = t.stat().st_mtime
        except OSError:
            continue
        if mt >= started_at - 5:
            cands.append((mt, d.name, t))
    for _mt, cid, t in sorted(cands, reverse=True):
        if tail in _first_user_input(t):
            return cid
    return None


def _first_user_input(path: Path) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and obj.get("type") == "USER_INPUT":
                    return str(obj.get("content") or "")
    except OSError:
        pass
    return ""


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export an agy conversation as a Claude-shaped transcript.")
    ap.add_argument("--conversation", required=True, help="agy conversation id")
    ap.add_argument("--agent", default="", help="agent label (default: from --cwd)")
    ap.add_argument("--cwd", default="", help="working directory of the run")
    ap.add_argument("--projects-dir", default=None, help="output root (default: ~/.claude/projects)")
    ap.add_argument("--dry-run", action="store_true", help="convert and report the count; write nothing")
    args = ap.parse_args(argv)

    agent = args.agent or agent_for_cwd(args.cwd)
    if args.dry_run:
        rows = read_transcript(transcript_path(args.conversation))
        recs, st = convert(rows, _new_state(agent), args.conversation, agent, args.cwd)
        print(json.dumps({"dry_run": True, "records": len(recs), "dropped": st["dropped"],
                          "rows": len(rows)}))
        return 0 if rows else 1

    result = export_conversation(args.conversation, agent, args.cwd, projects_dir=args.projects_dir)
    print(json.dumps(result))
    return 0 if result["path"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
