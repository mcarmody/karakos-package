"""One Discord Components V2 checklist card per turn (stdlib only).

Replaces the per-tool-call text lines in Discord with a single message that is
posted on the first tool call or checklist update of a turn, edited in place at
most every 5 seconds while the turn runs, and edited at once into its final
state when the turn ends.

Pure data and rendering live here (`ChecklistItem`, `TurnCardState`, `render`,
`apply_checklist_update`, `plain_step`). `TurnCardController` owns one worker
task per card, the only code that calls Discord: the turn loop changes the
state and wakes the worker, and never waits for a request. Clocks and callbacks
are injectable so tests never talk to Discord.
"""
from __future__ import annotations

import asyncio
import copy
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

try:
    from . import redact
except ImportError:
    import redact  # type: ignore[no-redef]

IS_COMPONENTS_V2 = 1 << 15

# Component type constants (Discord API v10 Components V2)
COMP_ACTION_ROW = 1
COMP_BUTTON = 2
COMP_TEXT_DISPLAY = 10
COMP_SEPARATOR = 14
COMP_CONTAINER = 17

BUTTON_STYLE_SECONDARY = 2

# Accent colours from docs/design/round-two/discord.js
ACCENT_WORK = 0xF9E0AF   # yellow
ACCENT_ASK = 0x5865F2    # blue
ACCENT_OK = 0x4FAE6A     # green
ACCENT_STOP = 0xF38BA8   # pink

MAX_COMPONENTS = 40
MAX_CHARS = 4000
WINDOW_THRESHOLD = 10
WINDOW_BEFORE = 2
WINDOW_AFTER = 3
MAX_ITEMS = 40
MAX_STEP_CHARS = 60

# How long the end of a turn waits for the final edit before the answer goes out.
FINAL_WAIT_S = 3.0
# Waits before the 5 further tries at a final state, about 2 minutes in all.
FINAL_RETRY_DELAYS = (3.0, 7.0, 15.0, 30.0, 60.0)
MAX_RETRY_AFTER_S = 300.0
# The message is gone, or the bot may not touch it: stop trying.
GONE_STATUSES = (403, 404)

STOP_CUSTOM_ID_PREFIX = "kcard:stop:"
ZWSP = "\u200b"

VALID_ITEM_STATUSES = ("pending", "active", "done", "failed")
VALID_CARD_STATUSES = ("working", "waiting", "done", "partial", "stopped", "asked")
FINAL_STATUSES = ("done", "partial", "stopped", "asked")
STOP_RESTART = "restart"
STOP_ENDED = "ended"

_MD_SPECIAL = ("\\", "*", "_", "~", "|", "[", "]", ">", "#")


def safe_text(value: Any, max_len: Optional[int] = None) -> str:
    """Redact secrets and neutralize Markdown, mentions and backticks."""
    text = redact.redact_text(value if value is not None else "")
    text = " ".join(text.split())
    text = text.replace("`", "'")
    # Neutralize @everyone, @here, <@user>, <@&role> without altering the word.
    text = text.replace("@", "@" + ZWSP)
    for ch in _MD_SPECIAL:
        text = text.replace(ch, "\\" + ch)
    if redact.MASK in ("[redacted]",):
        text = text.replace(r"\[redacted\]", "[redacted]")
    if max_len is not None and max_len >= 0 and len(text) > max_len:
        if max_len <= 1:
            return "…" if max_len == 1 else ""
        # Avoid leaving a trailing dangling backslash from escaping.
        cut = text[: max_len - 1].rstrip()
        if cut.endswith("\\") and not cut.endswith("\\\\"):
            cut = cut[:-1]
        text = cut + "…"
    return text


def format_duration(seconds: Optional[float]) -> str:
    """Short human duration: '40 s', '2 min', '1 h 5 min'."""
    if seconds is None:
        return ""
    s = max(0, int(round(seconds)))
    if s < 60:
        return f"{s} s"
    m = s // 60
    if m < 60:
        return f"{m} min"
    h = m // 60
    rem = m % 60
    if rem == 0:
        return f"{h} h"
    return f"{h} h {rem} min"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


def plain_step(tool_name: Any, tool_input: Any) -> Optional[str]:
    """The card's words for one tool call, or None for a call the card neither
    shows nor counts. Secrets are masked before anything is cut short. A shell
    command is never shown."""
    name = str(tool_name or "unknown")
    if name.endswith("checklist") or name == "TodoWrite":
        return None
    data = tool_input if isinstance(tool_input, dict) else {}

    def arg(*keys: str) -> str:
        for key in keys:
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return " ".join(redact.redact_text(value).split())
        return ""

    def file_name() -> str:
        path = arg("file_path", "notebook_path", "path").replace("\\", "/")
        return path.rstrip("/").rsplit("/", 1)[-1]

    if name in ("Read", "NotebookRead"):
        text = f"Reading {file_name() or 'a file'}"
    elif name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
        text = f"Changing {file_name() or 'a file'}"
    elif name == "Bash":
        text = arg("description") or "Running a command"
    elif name in ("Grep", "Glob", "LS"):
        text = "Searching the files"
    elif name == "WebSearch":
        query = arg("query")
        lead = "Searching the web"
        if not query:
            return lead
        lead += " for “"
        return f"{lead}{_clip(query, MAX_STEP_CHARS - len(lead) - 1)}”"
    elif name == "WebFetch":
        url = arg("url")
        try:
            host = urllib.parse.urlparse(url if "://" in url else f"//{url}").hostname
        except ValueError:
            host = None
        text = f"Reading {host or 'a web page'}"
    elif name in ("Task", "Agent"):
        text = "Handing a part to a helper"
    else:
        parts = name.split("__", 2)
        if len(parts) == 3 and parts[0] == "mcp":
            text = "Using " + " ".join(parts[2].replace("_", " ").replace("-", " ").split())
        else:
            text = f"Using {name}"
    return _clip(text, MAX_STEP_CHARS)


def stop_custom_id(turn_id: str) -> str:
    """Button custom_id for the Stop button (<= 100 chars)."""
    return f"{STOP_CUSTOM_ID_PREFIX}{turn_id}"[:100]


def parse_stop_custom_id(custom_id: Any) -> Optional[str]:
    """Return turn_id if `custom_id` is a Stop button id, else None."""
    if not isinstance(custom_id, str):
        return None
    if not custom_id.startswith(STOP_CUSTOM_ID_PREFIX):
        return None
    turn_id = custom_id[len(STOP_CUSTOM_ID_PREFIX):].strip()
    return turn_id or None


@dataclass
class ChecklistItem:
    text: str
    status: str = "pending"   # pending | active | done | failed
    detail: str = ""
    note: str = ""
    started_at: Optional[float] = None
    ended_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "status": self.status,
            "detail": self.detail,
            "note": self.note,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ChecklistItem":
        status = str(data.get("status") or "pending")
        if status not in VALID_ITEM_STATUSES:
            status = "pending"
        return cls(
            text=str(data.get("text") or ""),
            status=status,
            detail=str(data.get("detail") or ""),
            note=str(data.get("note") or ""),
            started_at=data.get("started_at"),
            ended_at=data.get("ended_at"),
        )


@dataclass
class TurnCardState:
    turn_id: str
    agent: str = ""
    channel_id: str = ""
    status: str = "working"   # working | waiting | done | partial | stopped
    title: str = ""
    items: List[ChecklistItem] = field(default_factory=list)
    last_step: str = ""
    step_count: int = 0
    started_at: float = 0.0
    ended_at: Optional[float] = None
    asked_at: Optional[float] = None
    question: str = ""
    stopped_by: str = ""
    stop_reason: str = ""     # "" | STOP_RESTART | STOP_ENDED
    ask_question: Optional[str] = None   # a non-blocking `ask` still open
    message_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "agent": self.agent,
            "channel_id": self.channel_id,
            "status": self.status,
            "title": self.title,
            "items": [it.to_dict() for it in self.items],
            "last_step": self.last_step,
            "step_count": self.step_count,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "asked_at": self.asked_at,
            "question": self.question,
            "stopped_by": self.stopped_by,
            "stop_reason": self.stop_reason,
            "ask_question": self.ask_question,
            "message_id": self.message_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TurnCardState":
        status = str(data.get("status") or "working")
        if status not in VALID_CARD_STATUSES:
            status = "working"
        raw_items = data.get("items") or []
        items = [ChecklistItem.from_dict(it) for it in raw_items if isinstance(it, dict)]
        return cls(
            turn_id=str(data.get("turn_id") or ""),
            agent=str(data.get("agent") or ""),
            channel_id=str(data.get("channel_id") or ""),
            status=status,
            title=str(data.get("title") or ""),
            items=items,
            last_step=str(data.get("last_step") or ""),
            step_count=int(data.get("step_count") or 0),
            started_at=float(data.get("started_at") or 0.0),
            ended_at=data.get("ended_at"),
            asked_at=data.get("asked_at"),
            question=str(data.get("question") or ""),
            stopped_by=str(data.get("stopped_by") or ""),
            stop_reason=str(data.get("stop_reason") or ""),
            ask_question=data.get("ask_question"),
            message_id=data.get("message_id"),
        )


def _is_step_number(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _step_numbers(value: Any) -> List[int]:
    if value is None:
        return []
    return list(value) if isinstance(value, list) else [value]


def validate_checklist_update(args: Dict[str, Any]) -> Optional[str]:
    """Validate checklist tool arguments. Returns error string or None."""
    if not isinstance(args, dict):
        return "checklist arguments must be an object"
    title = args.get("title")
    if title is not None:
        if not isinstance(title, str):
            return "title must be a string"
        stripped = title.strip()
        if not (3 <= len(stripped) <= 60):
            return "title must be 3 to 60 characters"
    steps = args.get("steps")
    if steps is not None:
        if not isinstance(steps, list) or not all(isinstance(s, str) and s.strip() for s in steps):
            return "steps must be a list of non-empty strings"
        if not (2 <= len(steps) <= 12):
            return "steps must have 2 to 12 lines"
    start = args.get("start")
    if start is not None and not _is_step_number(start):
        return "start must be a step number starting from 1"
    for key in ("done", "failed"):
        val = args.get(key)
        if val is None:
            continue
        numbers = val if isinstance(val, list) else [val]
        if not numbers or not all(_is_step_number(n) for n in numbers):
            return f"{key} must be a step number starting from 1, or a list of them"
    add = args.get("add")
    if add is not None:
        if not isinstance(add, str) or not add.strip():
            return "add must be a non-empty string"
    note = args.get("note")
    if note is not None and not isinstance(note, str):
        return "note must be a string"
    return None


def apply_checklist_update(state: TurnCardState, args: Dict[str, Any], now: float) -> Optional[str]:
    """Apply a checklist update to `state`, all of it or nothing. Returns an
    error string, with `state` untouched, or None."""
    err = validate_checklist_update(args)
    if err:
        return err

    # Build the list as it will be, and check every number against it first.
    if args.get("steps") is not None:
        items = [ChecklistItem(text=s.strip(), status="pending") for s in args["steps"]]
    else:
        items = [copy.copy(it) for it in state.items]
    if args.get("add") is not None:
        items.append(ChecklistItem(text=args["add"].strip(), status="pending"))
    if len(items) > MAX_ITEMS:
        return f"a checklist holds at most {MAX_ITEMS} steps"

    start = args.get("start")
    done = _step_numbers(args.get("done"))
    failed = _step_numbers(args.get("failed"))
    for number in _step_numbers(start) + done + failed:
        if not items:
            return "no checklist steps yet; provide steps first"
        if number > len(items):
            return f"step {number} is out of range (1 to {len(items)})"

    if start is not None:
        item = items[start - 1]
        for other in items:
            if other is not item and other.status == "active":
                other.status = "pending"
        item.status = "active"
        if item.started_at is None:
            item.started_at = now
    for numbers, status in ((done, "done"), (failed, "failed")):
        for number in numbers:
            item = items[number - 1]
            item.status = status
            if item.ended_at is None:
                item.ended_at = now
            item.detail = ""

    note = args.get("note")
    if note is not None:
        # One step gets the note: the failed one, else the done one, else the started one.
        if failed:
            items[failed[0] - 1].note = note.strip()
        elif done:
            items[done[0] - 1].note = note.strip()
        elif start is not None:
            items[start - 1].detail = note.strip()

    if args.get("title") is not None:
        state.title = args["title"].strip()
    state.items = items
    if state.status == "waiting":
        state.status = "working"
        state.question = ""
        state.asked_at = None
    return None


def _item_counts(items: List[ChecklistItem]) -> Tuple[int, int, int]:
    done = sum(1 for it in items if it.status == "done")
    total = len(items)
    open_count = total - done
    return done, total, open_count


def _effective_status(state: TurnCardState) -> str:
    """'done' appears ONLY when every item in a list is done."""
    if state.status == "done" and state.items:
        if any(it.status != "done" for it in state.items):
            return "partial"
    return state.status


def _window_range(items: List[ChecklistItem]) -> Tuple[int, int]:
    """Return (start, end) slice for items to display.

    When len(items) > 10: two done (before current), the current one, and
    three to come.
    """
    n = len(items)
    if n <= WINDOW_THRESHOLD:
        return 0, n
    cur = next((i for i, it in enumerate(items) if it.status == "active"), None)
    if cur is None:
        cur = next((i for i, it in enumerate(items) if it.status == "failed"), None)
    if cur is None:
        cur = next((i for i, it in enumerate(items) if it.status == "pending"), None)
    if cur is None:
        cur = n - 1
    start = max(0, cur - WINDOW_BEFORE)
    end = min(n, cur + 1 + WINDOW_AFTER)
    return start, end


def _format_item_line(item: ChecklistItem, text_limit: Optional[int],
                      detail_limit: Optional[int], ended: bool = False) -> str:
    label = safe_text(item.text, text_limit)
    if item.status == "done":
        dur = ""
        if item.started_at is not None and item.ended_at is not None and item.ended_at >= item.started_at:
            dur = format_duration(item.ended_at - item.started_at)
        if dur:
            return f"☑ {label} · *{dur}*"
        return f"☑ {label}"
    if item.status == "active" and not ended:   # nothing is in progress on an ended card
        line = f"▸ **{label}**"
        if item.detail:
            det = safe_text(item.detail, detail_limit)
            if det:
                line += f"\n-# {det}"
        return line
    if item.status == "failed":
        if item.note:
            note = safe_text(item.note, detail_limit)
            if note:
                return f"✖ {label} · *{note}*"
        return f"✖ {label}"
    return f"☐ {label}"


def _build_list_text(items: List[ChecklistItem], text_limit: Optional[int],
                     detail_limit: Optional[int], ended: bool = False) -> str:
    start, end = _window_range(items)
    lines: List[str] = []
    if start > 0:
        before_all_done = all(it.status == "done" for it in items[:start])
        if before_all_done:
            lines.append(f"-# {start} done before these")
        else:
            lines.append(f"-# {start} earlier before these")
    for item in items[start:end]:
        lines.append(_format_item_line(item, text_limit, detail_limit, ended))
    remaining = len(items) - end
    if remaining > 0:
        lines.append(f"-# {remaining} more after these")
    return "\n".join(lines)


def _total_chars(container: Dict[str, Any]) -> int:
    total = 0
    for comp in container.get("components", []):
        if comp.get("type") == COMP_TEXT_DISPLAY:
            total += len(comp.get("content", ""))
        elif comp.get("type") == COMP_ACTION_ROW:
            for child in comp.get("components", []):
                total += len(child.get("label", ""))
    return total


def _count_components(node: Any) -> int:
    if isinstance(node, list):
        return sum(_count_components(x) for x in node)
    if isinstance(node, dict):
        if "type" in node:
            return 1 + _count_components(node.get("components", []))
    return 0


def _build_container(state: TurnCardState, now: float,
                     *, text_limit: Optional[int] = None,
                     detail_limit: Optional[int] = None,
                     body_limit: Optional[int] = None) -> Dict[str, Any]:
    eff = _effective_status(state)
    items = state.items
    done, total, open_count = _item_counts(items)
    elapsed_s = (state.ended_at if state.ended_at is not None else now) - state.started_at
    elapsed_str = format_duration(elapsed_s)
    title_safe = safe_text(state.title, 80)

    if eff == "working":
        accent = ACCENT_WORK
        if items:
            heading = f"**{title_safe}**" if title_safe else "**Working**"
            sub = f"-# Working, {done} of {total} done"
        else:
            heading = "**Working**"
            noun = "step" if state.step_count == 1 else "steps"
            sub = f"-# {state.step_count} {noun} so far"
    elif eff == "asked":
        accent = ACCENT_ASK
        heading = f"**{title_safe}**" if title_safe else "**Waiting for you**"
        sub = "-# Asked you a question. The work goes on when you answer."
    elif eff == "waiting":
        accent = ACCENT_ASK
        heading = f"**{title_safe}**" if title_safe else "**Waiting for you**"
        if items:
            sub = f"-# Waiting for your answer, {done} of {total} done"
        else:
            sub = "-# Waiting for your answer"
    elif eff == "done":
        accent = ACCENT_OK
        heading = f"**Done: {title_safe}**" if title_safe else "**Done**"
        if items:
            sub = f"-# {done} of {total} done, {elapsed_str}"
        else:
            noun = "step" if state.step_count == 1 else "steps"
            sub = f"-# {state.step_count} {noun}, {elapsed_str}"
    elif eff == "partial":
        accent = ACCENT_WORK
        if open_count == 1:
            heading = "**Finished with one item open**"
        else:
            heading = f"**Finished with {open_count} items open**"
        sub = f"-# {done} of {total} done, {elapsed_str}"
    else:  # stopped
        accent = ACCENT_STOP
        heading = f"**Stopped: {title_safe}**" if title_safe else "**Stopped**"
        if state.stop_reason == STOP_RESTART:
            why = "A restart stopped it"
        elif state.stop_reason == STOP_ENDED:
            why = "It ended unexpectedly"
        elif state.stopped_by:
            why = f"{safe_text(state.stopped_by, 60)} stopped it"
        else:
            why = "Stopped by request"
        if items:
            sub = f"-# {why}, {done} of {total} done"
        else:
            noun = "step" if state.step_count == 1 else "steps"
            sub = f"-# {why}, {state.step_count} {noun}"

    children: List[Dict[str, Any]] = [
        {"type": COMP_TEXT_DISPLAY, "content": f"{heading}\n{sub}"},
    ]

    if items:
        children.append({"type": COMP_SEPARATOR, "divider": True, "spacing": 1})
        children.append({
            "type": COMP_TEXT_DISPLAY,
            "content": _build_list_text(items, text_limit, detail_limit,
                                        ended=eff not in ("working", "waiting")),
        })
    elif eff == "working" and state.last_step:
        step_body = safe_text(state.last_step, body_limit)
        if step_body:
            children.append({"type": COMP_TEXT_DISPLAY, "content": step_body})

    if eff in ("waiting", "asked"):
        children.append({"type": COMP_SEPARATOR, "divider": True, "spacing": 1})
        q_text = safe_text(state.question, body_limit)
        if q_text:
            children.append({"type": COMP_TEXT_DISPLAY, "content": f"> {q_text}"})
        if eff == "waiting":
            asked_base = state.asked_at if state.asked_at is not None else now
            children.append({
                "type": COMP_TEXT_DISPLAY,
                "content": f"-# Asked <t:{int(asked_base)}:R>",
            })
    elif eff == "working":
        if items:
            children.append({"type": COMP_SEPARATOR, "divider": True, "spacing": 1})
        children.append({
            "type": COMP_TEXT_DISPLAY,
            "content": f"-# Started <t:{int(state.started_at)}:R>",
        })
        children.append({
            "type": COMP_ACTION_ROW,
            "components": [
                {
                    "type": COMP_BUTTON,
                    "style": BUTTON_STYLE_SECONDARY,
                    "label": "Stop",
                    "custom_id": stop_custom_id(state.turn_id),
                }
            ],
        })

    return {
        "type": COMP_CONTAINER,
        "accent_color": accent,
        "components": children,
    }


def render(state: TurnCardState, now: Optional[float] = None) -> Dict[str, Any]:
    """Render a `TurnCardState` into a Discord Components V2 message payload.

    Guarantees:
    - Message flag `1 << 15` (`IS_COMPONENTS_V2`).
    - No `content`, no `embeds`.
    - `allowed_mentions: {"parse": []}`.
    - Fewer than 40 components and at most 4,000 characters total.
    - When over 4,000 characters, item text is trimmed before item counts.
    """
    if now is None:
        now = time.time()

    container = _build_container(state, now)
    if _total_chars(container) > MAX_CHARS:
        for text_lim, detail_lim, body_lim in (
            (180, 120, 600),
            (120, 80, 400),
            (80, 50, 250),
            (50, 30, 150),
            (30, 16, 80),
            (16, 0, 40),
            (8, 0, 20),
        ):
            container = _build_container(
                state, now,
                text_limit=text_lim, detail_limit=detail_lim, body_limit=body_lim,
            )
            if _total_chars(container) <= MAX_CHARS:
                break

    payload: Dict[str, Any] = {
        "flags": IS_COMPONENTS_V2,
        "allowed_mentions": {"parse": []},
        "components": [container],
    }
    return payload


def component_count(payload: Dict[str, Any]) -> int:
    """Count all components recursively in a rendered payload."""
    return _count_components(payload.get("components", []))


def text_length(payload: Dict[str, Any]) -> int:
    """Count total characters across all Text Display components and button labels."""
    return sum(_total_chars(c) for c in payload.get("components", []))


class TurnCardController:
    """One turn's card and the worker task that sends it.

    Every change raises `version`; the worker sends the newest state until
    `sent_version` has caught up. It is the only code that calls Discord, so
    there is never more than one request on its way, and none is cancelled.

    - Posts once something is worth showing (a tool call or a checklist update).
    - Edits at most once every `min_interval` seconds, and obeys `retry_after`.
    - The final state goes out at once. A 429, a 5xx or a lost connection gets
      5 more tries over about 2 minutes; 403 and 404 end it.
    - Never raises into the turn loop and never logs message text.
    """

    def __init__(
        self,
        turn_id: str,
        agent: str,
        channel_id: str,
        *,
        post_fn: Callable[[str, Dict[str, Any]], Awaitable[Tuple[Optional[str], int, Optional[float]]]],
        edit_fn: Callable[[str, str, Dict[str, Any]], Awaitable[Tuple[int, Optional[float]]]],
        persist_fn: Optional[Callable[[TurnCardState, str], Awaitable[None]]] = None,
        log: Any = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        min_interval: float = 5.0,
    ):
        self.turn_id = turn_id
        self.agent = agent
        self.channel_id = str(channel_id)
        self._post_fn = post_fn
        self._edit_fn = edit_fn
        self._persist_fn = persist_fn
        self._log = log
        self._clock = clock
        self._wall_clock = wall_clock
        self._sleep_fn = sleep_fn
        self.min_interval = min_interval

        self.state = TurnCardState(
            turn_id=turn_id,
            agent=agent,
            channel_id=self.channel_id,
            status="working",
            started_at=wall_clock(),
        )
        self.message_id: Optional[str] = None
        self.posted_channel_id: Optional[str] = None
        self.finalized = False
        self.version = 0
        self.sent_version = 0
        self.wanted = False       # something is worth showing, so a card exists or will
        self.gone = False         # Discord answered 403 or 404
        self._asks: Dict[str, str] = {}
        self._wake = asyncio.Event()
        self._worker: Optional[asyncio.Task] = None
        self._persist_lock = asyncio.Lock()
        self._next_at = 0.0           # earliest next running-turn request
        self._retry_at = 0.0          # Discord's retry_after
        self._final_retry_at = 0.0
        self._final_failures = 0
        self._final_stored = False
        self._post_unsure = False     # a failed post may still have made the message

    @classmethod
    def restore(cls, state: TurnCardState, **kwargs: Any) -> "TurnCardController":
        """A card read back after a restart, in its final state, to be edited."""
        card = cls(state.turn_id, state.agent, state.channel_id, **kwargs)
        card.state = state
        card.message_id = state.message_id
        card.posted_channel_id = state.channel_id
        card.finalized = card.wanted = card._final_stored = True
        card._changed()
        return card

    @property
    def worker(self) -> Optional[asyncio.Task]:
        return self._worker

    def _warn(self, msg: str) -> None:
        if self._log is not None:
            try:
                self._log.warning(msg)
            except Exception:
                pass

    async def _persist(self, db_status: str) -> None:
        if self._persist_fn is None:
            return
        async with self._persist_lock:     # writes land in the order asked for
            if self.gone:
                db_status = "closed"
            try:
                await self._persist_fn(copy.deepcopy(self.state), db_status)
            except Exception as e:
                self._warn(f"turn card persist failed turn={self.turn_id}: {type(e).__name__}")

    # -- changes (none of these waits for Discord) ---------------------------

    def _changed(self) -> None:
        self.version += 1
        if not self.wanted or self.gone:
            return
        if self._worker is None or self._worker.done():
            self._worker = asyncio.get_running_loop().create_task(self._work())
        self._wake.set()

    def _leave_waiting(self) -> None:
        if self.state.status == "waiting":
            self.state.status = "working"
            self.state.question = ""
            self.state.asked_at = None

    async def on_tool_call(self, description: Optional[str]) -> None:
        """Record a tool call. None (a call the card does not show) is ignored."""
        if self.finalized or not description:
            return
        self.state.step_count += 1
        self.state.last_step = description
        self._leave_waiting()
        for item in self.state.items:
            if item.status == "active":
                item.detail = description
                break
        self.wanted = True
        self._changed()

    async def apply_checklist(self, args: Dict[str, Any]) -> Optional[str]:
        """Apply a checklist tool update. A refused one changes nothing."""
        if self.finalized:
            return "turn is not running"
        err = apply_checklist_update(self.state, args, self._wall_clock())
        if err:
            return err
        self.wanted = True
        self._changed()
        return None

    async def set_waiting(self, question: str, *, ask_id: Optional[str] = None) -> None:
        """Switch to 'waiting for you'. `ask_id` marks a non-blocking `ask`, whose
        question stays open after the turn ends."""
        if self.finalized:
            return
        question = str(question or "")
        if ask_id is not None:
            self._asks[ask_id] = question
            self.state.ask_question = question
        self.state.status = "waiting"
        self.state.question = question
        self.state.asked_at = self._wall_clock()
        self.wanted = True
        self._changed()

    async def ask_failed(self, ask_id: str) -> None:
        """A non-blocking `ask` was refused: no question is open because of it."""
        if self.finalized or self._asks.pop(ask_id, None) is None:
            return
        self.state.ask_question = next(reversed(self._asks.values()), None)
        self._leave_waiting()
        self._changed()

    async def resume_working(self) -> None:
        """Return from 'waiting' to 'working' after the user answers."""
        if self.finalized or self.state.status != "waiting":
            return
        self._leave_waiting()
        self._changed()

    def mark_stopped(self, stopped_by: str) -> None:
        """Note who asked for the stop, before the turn is torn down."""
        self.state.stopped_by = str(stopped_by or "")

    def unmark_stopped(self) -> None:
        """The stop did not happen."""
        self.state.stopped_by = ""

    async def finalize(self, outcome: str = "done", *, stopped_by: Optional[str] = None,
                       wait: float = FINAL_WAIT_S) -> None:
        """Set the final state and wait up to `wait` seconds for it to be sent.

        `outcome`: "done" (the turn ended by itself), "stopped" (by request),
        "restart" (a restart cut it off) or "ended" (it ended unexpectedly).
        The worker goes on in the background after the wait."""
        if self.finalized:
            return
        state = self.state
        if stopped_by is not None:
            state.stopped_by = str(stopped_by)
        if outcome in ("stopped", STOP_RESTART, STOP_ENDED):
            state.status = "stopped"
            state.stop_reason = "" if outcome == "stopped" else outcome
            state.question = ""
        elif state.ask_question is not None:
            state.status = "asked"
            state.question = state.ask_question
        else:
            open_items = any(it.status != "done" for it in state.items)
            state.status = "partial" if open_items else "done"
            state.question = ""
        state.ended_at = self._wall_clock()
        self.finalized = True
        if not self.wanted or self.gone:
            return

        self._final_stored = True
        self._changed()
        worker = self._worker
        await self._persist("open")      # stored before the worker's first try
        if wait <= 0 or worker is None or worker.done():
            return
        timer = asyncio.ensure_future(self._sleep_fn(wait))
        try:
            await asyncio.wait({worker, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()

    # -- the worker ------------------------------------------------------------

    async def _work(self) -> None:
        while not self.gone:
            self._wake.clear()
            if self.version <= self.sent_version:
                if self.finalized:
                    return
                await self._wake.wait()
                continue
            hold = self._final_retry_at if self.finalized else self._next_at
            delay = max(hold, self._retry_at) - self._clock()
            if delay > 0.001:
                await self._pause(delay)
                continue
            if not await self._send():
                return

    async def _pause(self, delay: float) -> None:
        """Sleep, but look again when the state changes (the turn may have ended)."""
        timer = asyncio.ensure_future(self._sleep_fn(delay))
        waker = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait({timer, waker}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            timer.cancel()
            waker.cancel()

    async def _send(self) -> bool:
        """One request with the newest state. False ends the worker."""
        if self.finalized and not self._final_stored:
            self._final_stored = True
            await self._persist("open")
        version, final = self.version, self.finalized
        posting = self.message_id is None
        msg_id: Optional[str] = None
        retry_after: Optional[float] = None
        try:
            payload = render(self.state, self._wall_clock())
            if posting:
                # A repeat of a post that did reach Discord returns that message.
                payload = {**payload, "nonce": self.turn_id[:25], "enforce_nonce": True}
                msg_id, status, retry_after = await self._post_fn(self.channel_id, payload)
                if 200 <= status < 300 and not msg_id:
                    status = 0
            else:
                status, retry_after = await self._edit_fn(
                    self.posted_channel_id, self.message_id, payload)
        except Exception as e:
            self._warn(f"turn card request error turn={self.turn_id}: {type(e).__name__}")
            status = 0
        self._next_at = self._clock() + self.min_interval
        verb = "post" if posting else "edit"

        if 200 <= status < 300:
            if posting:
                self.message_id = str(msg_id)
                self.posted_channel_id = self.channel_id
                self.state.message_id = self.message_id
                # An earlier try may have made this message with older content.
                self.sent_version = version - 1 if self._post_unsure else version
            else:
                self.sent_version = version
            done = final and self.sent_version >= self.version
            await self._persist("closed" if done else "open")
            return True

        if status in GONE_STATUSES:
            self._warn(f"turn card {verb} status={status} turn={self.turn_id}; giving up")
            self.gone = True
            await self._persist("closed")
            return False

        self._warn(f"turn card {verb} failed turn={self.turn_id} "
                   f"msg={self.message_id} status={status}")
        if posting and (status == 0 or status >= 500):
            self._post_unsure = True
        if status == 429:
            wait = float(retry_after) if retry_after is not None else self.min_interval
            self._retry_at = self._clock() + min(MAX_RETRY_AFTER_S, max(0.0, wait))
        elif not (status == 0 or status >= 500):
            # Discord refuses this payload; sending it again cannot help.
            if final:
                return False
            self.sent_version = version
            return True
        if final:
            if self._final_failures >= len(FINAL_RETRY_DELAYS):
                self._warn(f"turn card final state not sent turn={self.turn_id}")
                return False
            self._final_retry_at = self._clock() + FINAL_RETRY_DELAYS[self._final_failures]
            self._final_failures += 1
        return True
