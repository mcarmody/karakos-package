"""MCP tool wrapper for taskboard operations."""

import json
import os
import re
import sys

# Add lib to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths as _paths  # noqa: E402
sys.path.insert(1, str(_paths.core() / "lib"))
import household  # noqa: E402

_PRINCIPAL_ACCOUNTS = household.principal_accounts()
_PRIMARY_ACCOUNT = _PRINCIPAL_ACCOUNTS[0] if _PRINCIPAL_ACCOUNTS else ""
PRINCIPAL = household.name(_PRIMARY_ACCOUNT) if _PRIMARY_ACCOUNT else "the principal"
_PRINCIPAL_NAMES_ALT = "|".join(re.escape(a) for a in _PRINCIPAL_ACCOUNTS) or "principal"

# Task IDs are md5(title)[:8] — see taskboard._task_id.
_ID_RE = re.compile(r"^[0-9a-f]{8}$")

# Shortest title prefix _resolve_ref accepts as naming one row.
_PREFIX_MIN = 30

# A row that is only waiting is `blocked`, not `cancelled` (NIENNA N-2026-10-18-084).
_WAITING_RE = re.compile(
    rf"\b(?:waiting|waits|wait)\s+(?:on|for)\b|\bblocked\s+(?:on|by)\b|\bpending\s+(?:on|{_PRINCIPAL_NAMES_ALT})\b|\bonce\s+(?:{_PRINCIPAL_NAMES_ALT}|he|she)\b",
    re.I)


def cancel_refusal(status, summary) -> str:
    """Error text when an update would cancel a row whose own note says it is waiting; '' otherwise."""
    if (status or "").lower() != "cancelled" or not summary or not _WAITING_RE.search(summary):
        return ""
    return ("Error: refused: status=cancelled with a note that says the work is waiting. "
            "Work that is still wanted but waiting on someone or something is status=blocked, "
            "with the note naming what it waits on. Use cancelled only when nobody wants the "
            "work any more, or it is a duplicate (say of which row). Nothing was written.")

# A row may not be set status=done while its own note says the fix is
# unconfirmed or still open (NIENNA claimed-done-without-live-check).
_UNCONFIRMED_RE = re.compile(
    r"\b(?:not|never|n't|cannot|can't|could ?n[o']t|unable to|have ?n[o']t|has ?n[o']t|did ?n[o']t)\b[^.;,\n]{0,40}"
    r"\b(?:confirm\w*|verif\w*|check\w*|tell|know|merged|deployed|live|restarted|run)\b"
    r"|\bunconfirmed\b|\bunverified\b|\bunmerged\b|\bstill (?:deferred|pending|open)\b"
    r"|\bfixed[- ]in[- ]code\b|\bnot yet (?:live|merged|deployed)\b",
    re.I,
)


def _resolve_ref(ref):
    """Resolve a task reference that may be an 8-hex ID *or* a title.

    Returns (task, hint) with exactly one of them set.

    The `title` parameter is what agents actually have on hand, and what they
    have on hand is usually the `[8-hex]` ID printed by `action=list`. Passing
    that ID straight through to get_task(title=...) re-hashed it and matched
    nothing, so a live task reported as absent. Believing that answer has led to
    a duplicate High-priority row asking for something that already had a row.
    Hence: try ID first, then title, and
    when both miss, say what was searched instead of implying absence.
    """
    from taskboard import get_task, list_tasks

    needle = (ref or "").strip()
    if _ID_RE.match(needle.lower()):
        task = get_task(task_id=needle.lower())
        if task:
            return task, None

    task = get_task(title=needle)
    if task:
        return task, None

    near = [t for t in list_tasks() if needle.lower() in (t.get("title") or "").lower()]
    # A long ref that is the start of exactly one title, and matches no other
    # title anywhere, is that row with its tail cut off (a title written without
    # its trailing "(...)" was rejected, and the progress notes with it). Anything shorter or ambiguous
    # still gets the "Did you mean" list.
    if len(needle) >= _PREFIX_MIN and len(near) == 1 and \
            (near[0].get("title") or "").lower().startswith(needle.lower()):
        return dict(near[0], _prefix_match=True), None
    if near:
        lines = "\n".join(f"  [{t['id']}] {t['title']}" for t in near[:10])
        return None, f"No task matches {ref!r} by ID or exact title. Did you mean:\n{lines}"
    return None, (
        f"No task matches {ref!r} by ID or exact title. This does NOT mean the "
        f"task is absent — run action=list and check before creating a new row. "
        f"An unresolved lookup has twice been read as 'does not exist' and "
        f"produced a duplicate High-priority task."
    )


# --- blocked-status freshness (principal, 2026-09-02) -----------------------------
# "Blocked" is a claim about the world, and claims rot. The stale-blocker
# watcher treats status=blocked as ground truth and escalates it to the principal after
# 7 days, so a row that was resolved weeks ago keeps landing on his plate.
# Same failure shape as _resolve_ref above: a stale answer gets believed.
# So the tool itself now says so at the point of use — every read of a blocked
# row carries its age and the instruction to re-probe before reporting it.

_BLOCKED_BANNER = (
    "\n\n--- VERIFY BEFORE REPORTING ---\n"
    f"The row(s) above are marked blocked. Do NOT tell {PRINCIPAL} something is blocked "
    "on the strength of this status alone — run the probe the blocker actually "
    "depends on first (systemctl status, git log / gh pr view, the relevant MCP "
    "tool, an auth check) and say which check you ran. If it comes back clear, "
    "flip the status now with action=update; do not report it with a caveat.\n"
    "Whole-board batch version: skills/blocker-reconcile/SKILL.md"
)


# NIENNA N-2026-10-18-075: a row was closed "done" with a summary that began
# "Started:" while the work still waited on the principal. Done means finished.
_UNFINISHED_SUMMARY_RE = re.compile(
    r"^\s*(?:started|begun|began|beginning|kicked off|in progress)\b"
    rf"|\b(?:waiting on|waits on|awaiting|pending (?:{_PRINCIPAL_NAMES_ALT})|until (?:{_PRINCIPAL_NAMES_ALT})"
    rf"|asked (?:{_PRINCIPAL_NAMES_ALT}) (?:for|to|which|when|whether))\b",
    re.I,
)

_UNFINISHED_DONE_REFUSAL = (
    "Refused: status=done with a summary that says the work only started or is "
    "waiting on someone. Done means the commitment is fulfilled. Set "
    "status=in-progress (or blocked, naming who or what it waits on) and close "
    "the row when the work is finished. If it really is finished, reword the "
    "summary to state the finished result."
)


# items on update REPLACES the checklist. A caller that really means to drop
# lines adds this marker line; it is stripped before the list is saved.
_REPLACE_MARKER = "REPLACE-CHECKLIST"


def unfinished_done_refusal(status, summary=None, note=None):
    """The refusal text when status=done carries a started/waiting summary, else None."""
    text = summary or note or ""
    if (status or "").strip().lower() == "done" and _UNFINISHED_SUMMARY_RE.search(text):
        return _UNFINISHED_DONE_REFUSAL
    return None


def unconfirmed_done_refusal(status, summary=None, note=None):
    """The refusal text when status=done carries an unconfirmed/open note, else None."""
    text = summary or note or ""
    if (status or "").strip().lower() != "done":
        return None
    m = _UNCONFIRMED_RE.search(text)
    if not m:
        return None
    return (
        f"Refused: status=done but your note says something is unconfirmed or open "
        f"('{m.group(0)}'). Run the check that answers it (rg for the caller, git log "
        f"on the host that runs it) and restate the note with the result, or keep the "
        f"row in-review/in-progress. If the note is a true negative ('no regressions "
        f"were not found' style), reword it."
    )


# A clock time with an x digit ("07:2x PT", "14:5x") is a guess by construction:
# the minute was never read. NIENNA flagged six wrong ones on 12-17 and 12-19
# (N-2026-12-17-040, N-2026-12-19-040 and others); the board held 1,075.
_X_TIME_RE = re.compile(r"(?<![\w:.+-])\b\d{1,2}:[0-5]x\b")


def guessed_time_refusal(summary=None, note=None):
    """The refusal text when a note carries an x-digit clock time, else None."""
    for text in (summary, note):
        m = _X_TIME_RE.search(text or "")
        if m:
            return (
                f"Refused: the note gives a time with an x digit ('{m.group(0)}'), which is a "
                f"guess. Take the time from the output of the command that did the check (its "
                f"log line, its timestamp, a `date` run beside it) and write it in full with its "
                f"zone, or leave the time out. Nothing was written."
            )
    return None


# A note that opens "Checked 2026-12-26 08:45 PT" and is written at 08:40 states a
# time that has not happened: the writer typed when it expected to finish. NIENNA
# flagged this on 12-23 and 12-26, and 27 of the 752 board notes written 12-15 to
# 12-27 opened that way. Only a stamp that opens a sentence counts, so a plan ("next
# check after about 12:30 PT", "fires at 10:00 PT") is never refused.
_STAMP_RE = re.compile(
    r"(?:^|[.;\n]\s*)"
    r"(?:(?:re-?)?(?:checked|verified|closed|cancelled|found|probed|opened|measured|read|done|"
    r"heartbeat|correction|live check|finished(?: and verified)?)\b[,:]?\s*)?"
    r"(?:(?:(?P<y>\d{4})-)?(?P<mo>\d{2})-(?P<d>\d{2}),?\s+)?"
    r"(?:at\s+)?(?:about\s+)?~?(?P<h>\d{1,2}):(?P<mi>\d{2}) ?(?:PT|PST|PDT)\b",
    re.IGNORECASE)
_STAMP_GRACE_MIN = 1


def future_time_refusal(summary=None, note=None, now=None):
    """The refusal text when a note is stamped later than the clock, else None."""
    import datetime
    from zoneinfo import ZoneInfo
    now = now or datetime.datetime.now(ZoneInfo("America/Los_Angeles"))
    for text in (summary, note):
        for m in _STAMP_RE.finditer(text or ""):
            if m["mo"] and (int(m["mo"]), int(m["d"])) != (now.month, now.day):
                continue
            if m["y"] and int(m["y"]) != now.year:
                continue
            ahead = int(m["h"]) * 60 + int(m["mi"]) - (now.hour * 60 + now.minute)
            # An undated evening time in a note written after midnight is last night's.
            if ahead <= _STAMP_GRACE_MIN or (not m["mo"] and ahead > 180):
                continue
            return (
                f"Refused: the note is stamped '{m.group(0).strip(' .;')}', but it is "
                f"{now:%H:%M} PT now. Write the time that the check ran, from its own output, "
                f"or leave the time out. Nothing was written."
            )
    return None


def update_text_refusal(status, summary=None, note=None):
    """Every update refusal that needs only the status and note text, else None.

    One function so the journaling path on a non-vault host
    (amos-tools-server.py) runs exactly the guards tool_taskboard runs. The
    hand-copied pre-check there missed the unconfirmed-done guard, so a refused
    close was journaled, refused at apply on the Pi, and reported to the caller
    as queued (2026-11-29: b2f8e797 and e73574e0 stayed In-progress).
    """
    return (cancel_refusal(status, summary or note)
            or unfinished_done_refusal(status, summary, note)
            or unconfirmed_done_refusal(status, summary, note)
            or guessed_time_refusal(summary, note)
            or future_time_refusal(summary, note)
            or None)


def _blocked_age_days(task_id):
    """Days since this blocker was first seen, or None if unknown."""
    import datetime
    import json as _json
    path = str(_paths.state() / "blocker-first-seen.json")
    try:
        with open(path) as fh:
            rec = _json.load(fh).get((task_id or "").lower())
        if not rec or not rec.get("first_seen"):
            return None
        seen = datetime.date.fromisoformat(rec["first_seen"])
        return (datetime.date.today() - seen).days
    except Exception:
        return None


_CLOSED = ("done", "cancelled")
_ISO_DATE_RE = re.compile(r"(?<![\d-])20\d\d-\d\d-\d\d(?![\d-])")


def _date_tags(task, today=None):
    """'  [last date in notes 2026-10-12] [next date in notes 2027-01-05]' for an open row, else ''.

    A row stores no due or edited date, so these are read from its title and items. Without them
    `list` gave nothing to tell a row untouched for two weeks from one touched today.
    """
    import datetime
    if (task.get("status") or "").strip().lower() in _CLOSED:
        return ""
    today = today or datetime.date.today()
    past, ahead = [], []
    for text in [task.get("title")] + [i.get("text") for i in task.get("items") or []]:
        for found in _ISO_DATE_RE.findall(text or ""):
            try:
                day = datetime.date.fromisoformat(found)
            except ValueError:
                continue
            (ahead if day > today else past).append(day)
    return "".join([f"  [last date in notes {max(past)}]" if past else "  [no past date in notes]",
                    f" [next date in notes {min(ahead)}]" if ahead else ""])


def _is_blocked(task):
    return (task.get("status") or "").strip().lower() == "blocked"


def tool_taskboard(action, title=None, assigned=None, status=None, priority=None,
                   workflow=None, items=None, file=None, summary=None, note=None):
    """Task board CRUD operations.

    `summary` (alias `note`) on update appends one CHECKED progress item to the
    task (proof of what was done). Callers were passing `note`; the unmapped
    keyword raised a TypeError that wedged the NOSTOS outbox drain behind the
    first such write (29 writes stuck, 2026-10-16).
    """
    try:
        from taskboard import list_tasks, get_task, create_task, update_task
    except ImportError as e:
        return f"Error: Could not import taskboard: {e}"

    if action == "list":
        tasks = list_tasks(file=file, assigned=assigned, status=status)
        if not tasks:
            return "No tasks found matching filters."
        lines = []
        any_blocked = False
        for t in tasks:
            a = t.get("assigned") or "unassigned"
            s = t.get("status") or "unknown"
            p = t.get("priority") or ""
            tid = t.get("id", "?")
            ttitle = t.get("title", "?")
            row = f"[{tid}] {ttitle} — {a} / {s} {p}"
            if _is_blocked(t):
                age = _blocked_age_days(tid)
                row += (
                    f"  [blocked {age}d, UNVERIFIED]" if age is not None
                    else "  [blocked, UNVERIFIED]"
                )
                any_blocked = True
            lines.append(row + _date_tags(t))
        out = "\n".join(lines)
        if any_blocked:
            out += _BLOCKED_BANNER
        return out

    elif action == "get":
        if not title:
            return "Error: title required for get"
        task, hint = _resolve_ref(title)
        if not task:
            return hint
        task = {k: v for k, v in task.items() if k != "_prefix_match"}
        out = json.dumps(task, indent=2)
        if _is_blocked(task):
            age = _blocked_age_days(task.get("id"))
            if age is not None:
                out += f"\n\nBlocked for {age} day(s) — status not verified since."
            out += _BLOCKED_BANNER
        return out

    elif action == "create":
        if not title:
            return "Error: title required for create"
        import estimate_line
        if not estimate_line.has_estimate(title, items, workflow):
            return estimate_line.missing_message("taskboard create (put it in items)")
        task = create_task(
            title=title,
            assigned=assigned,
            status=status or "pending",
            priority=priority or "medium",
            workflow=workflow,
            items=items.split("\n") if items else None,
            file=file or "Agent Infrastructure.md",
        )
        return f"Created task [{task['id']}]: {task['title']}"

    elif action == "update":
        if not title:
            return "Error: title required for update"
        refusal = cancel_refusal(status, summary or note)
        if refusal:
            return refusal
        found, hint = _resolve_ref(title)
        if not found:
            return hint
        refusal = unfinished_done_refusal(status, summary, note)
        if refusal:
            return refusal
        refusal = unconfirmed_done_refusal(status, summary, note)
        if refusal:
            return refusal
        refusal = guessed_time_refusal(summary, note) or future_time_refusal(summary, note)
        if refusal:
            return refusal
        item_lines = None
        if items:
            item_lines = items.split("\n")
            new_lines = {l.strip() for l in item_lines}
            dropped = [
                i["text"] for i in (found.get("items") or [])
                if i["text"].strip() and i["text"].strip() not in new_lines
            ]
            forced = _REPLACE_MARKER in new_lines
            if dropped and not forced:
                shown = "; ".join(d[:80] for d in dropped[:3])
                return (
                    f"Refused: items REPLACES the whole checklist and would delete "
                    f"{len(dropped)} existing line(s): {shown}. "
                    f"Read the row with action=get first. To add a note use summary "
                    f"(appends). To really replace, include every line you want to keep, "
                    f"or add a line REPLACE-CHECKLIST to items (that marker line is "
                    f"stripped before saving)."
                )
            item_lines = [l for l in item_lines if l.strip() != _REPLACE_MARKER]
        try:
            task = update_task(
                task_id=found["id"],
                assigned=assigned,
                status=status,
                priority=priority,
                items=item_lines,
                summary=summary or note,
            )
        except ValueError as exc:
            return f"Error: {exc}"
        if not task:
            return f"Task not found: {title}"
        changed = [f for f, v in (("assigned", assigned), ("status", status),
                                  ("priority", priority), ("items", items),
                                  ("summary", summary or note)) if v]
        via = " (matched a title prefix)" if found.get("_prefix_match") else ""
        return (f"Updated task [{task['id']}]: {task['title']}"
                f" (set: {', '.join(changed) if changed else 'nothing'}){via}")

    else:
        return f"Unknown action: {action}. Use: list, get, create, update"


TASKBOARD_TOOL_DEF = {
    "name": "taskboard",
    "description": "Manage the Obsidian task board. Use to create, update, list, or get tasks.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["list", "get", "create", "update"],
                "description": "The operation to perform"
            },
            "title": {
                "type": "string",
                "description": ("Task title, or the 8-hex task ID printed by "
                                "action=list (required for get/create/update). "
                                "For get/update either form resolves; create "
                                "always treats it as a literal title.")
            },
            "assigned": {
                "type": "string",
                "enum": ["amos", "herald", "kothar"] + ([_PRIMARY_ACCOUNT] if _PRIMARY_ACCOUNT else []) + ["cc", "attercop"],
                "description": "Who the task is assigned to"
            },
            "status": {
                "type": "string",
                "enum": ["ready", "pending", "in-progress", "in-review", "blocked", "done", "cancelled"],
                "description": "Task status. Waiting on someone or something = blocked (say what in summary); cancelled only when the work is no longer wanted or is a duplicate."
            },
            "priority": {
                "type": "string",
                "enum": ["critical", "high", "medium", "low"],
                "description": "Task priority"
            },
            "items": {
                "type": "string",
                "description": "Newline-separated subtasks. On update this REPLACES the existing checklist and is refused if it would drop existing lines (use summary to append; add a line REPLACE-CHECKLIST to force)."
            },
            "summary": {
                "type": "string",
                "description": "On update: append one checked progress item with this text (what was done, and the proof)."
            },
            "note": {
                "type": "string",
                "description": "Alias of summary."
            },
            "file": {
                "type": "string",
                "description": "Task file name (default: Agent Infrastructure.md)"
            }
        },
        "required": ["action"]
    }
}
