"""One Discord Components V2 checklist card per turn (stdlib only).

Replaces the per-tool-call text lines in Discord with a single message that is
created on the first tool call of a turn, edited in place at most every 5
seconds while the turn runs, and edited immediately into its final state when
the turn ends.

Pure data and rendering live here (`ChecklistItem`, `TurnCardState`, `render`,
`apply_checklist_update`). `TurnCardController` handles timing, coalescing,
HTTP 429 backoff, persistence hooks, and error isolation with injectable
clocks and callbacks so tests never talk to Discord.
"""
from __future__ import annotations

import asyncio
import copy
import time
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

STOP_CUSTOM_ID_PREFIX = "kcard:stop:"
ZWSP = "\u200b"

VALID_ITEM_STATUSES = ("pending", "active", "done", "failed")
VALID_CARD_STATUSES = ("working", "waiting", "done", "partial", "stopped")
FINAL_STATUSES = ("done", "partial", "stopped")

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


def format_ago(seconds: float) -> str:
    """Relative time phrase for footers: 'just now', 'a minute ago', '2 minutes ago'."""
    s = max(0, int(seconds))
    if s < 45:
        return "just now"
    m = max(1, round(s / 60))
    if m == 1:
        return "a minute ago"
    if m < 60:
        return f"{m} minutes ago"
    h = max(1, round(m / 60))
    if h == 1:
        return "an hour ago"
    return f"{h} hours ago"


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
            message_id=data.get("message_id"),
        )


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
    for key in ("start", "done", "failed"):
        val = args.get(key)
        if val is not None:
            if isinstance(val, bool) or not isinstance(val, int) or val < 1:
                return f"{key} must be a step number starting from 1"
    add = args.get("add")
    if add is not None:
        if not isinstance(add, str) or not add.strip():
            return "add must be a non-empty string"
    note = args.get("note")
    if note is not None and not isinstance(note, str):
        return "note must be a string"
    return None


def apply_checklist_update(state: TurnCardState, args: Dict[str, Any], now: float) -> Optional[str]:
    """Apply a validated checklist update to `state`. Returns error string or None."""
    err = validate_checklist_update(args)
    if err:
        return err

    if args.get("title") is not None:
        state.title = args["title"].strip()

    if args.get("steps") is not None:
        state.items = [ChecklistItem(text=s.strip(), status="pending") for s in args["steps"]]

    if args.get("add") is not None:
        state.items.append(ChecklistItem(text=args["add"].strip(), status="pending"))

    note = args.get("note")

    def _get(idx_1based: int) -> Tuple[Optional[ChecklistItem], Optional[str]]:
        if not state.items:
            return None, "no checklist steps yet; provide steps first"
        if idx_1based < 1 or idx_1based > len(state.items):
            return None, f"step {idx_1based} is out of range (1 to {len(state.items)})"
        return state.items[idx_1based - 1], None

    if args.get("start") is not None:
        item, err = _get(args["start"])
        if err:
            return err
        for other in state.items:
            if other is not item and other.status == "active":
                other.status = "pending"
        item.status = "active"
        if item.started_at is None:
            item.started_at = now
        if note is not None:
            item.detail = note.strip()

    if args.get("done") is not None:
        item, err = _get(args["done"])
        if err:
            return err
        item.status = "done"
        if item.ended_at is None:
            item.ended_at = now
        item.detail = ""
        if note is not None:
            item.note = note.strip()

    if args.get("failed") is not None:
        item, err = _get(args["failed"])
        if err:
            return err
        item.status = "failed"
        if item.ended_at is None:
            item.ended_at = now
        item.detail = ""
        if note is not None:
            item.note = note.strip()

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
                      detail_limit: Optional[int]) -> str:
    label = safe_text(item.text, text_limit)
    if item.status == "done":
        dur = ""
        if item.started_at is not None and item.ended_at is not None and item.ended_at >= item.started_at:
            dur = format_duration(item.ended_at - item.started_at)
        if dur:
            return f"☑ {label} · *{dur}*"
        return f"☑ {label}"
    if item.status == "active":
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
                     detail_limit: Optional[int]) -> str:
    start, end = _window_range(items)
    lines: List[str] = []
    if start > 0:
        before_all_done = all(it.status == "done" for it in items[:start])
        if before_all_done:
            lines.append(f"-# {start} done before these")
        else:
            lines.append(f"-# {start} earlier before these")
    for item in items[start:end]:
        lines.append(_format_item_line(item, text_limit, detail_limit))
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
        who = safe_text(state.stopped_by or "Owner", 60)
        if items:
            sub = f"-# {who} stopped it, {done} of {total} done"
        else:
            noun = "step" if state.step_count == 1 else "steps"
            sub = f"-# {who} stopped it, {state.step_count} {noun}"

    children: List[Dict[str, Any]] = [
        {"type": COMP_TEXT_DISPLAY, "content": f"{heading}\n{sub}"},
    ]

    if items:
        children.append({"type": COMP_SEPARATOR, "divider": True, "spacing": 1})
        children.append({
            "type": COMP_TEXT_DISPLAY,
            "content": _build_list_text(items, text_limit, detail_limit),
        })
    elif eff == "working" and state.last_step:
        step_body = safe_text(state.last_step, body_limit)
        if step_body:
            children.append({"type": COMP_TEXT_DISPLAY, "content": step_body})

    if eff == "waiting":
        children.append({"type": COMP_SEPARATOR, "divider": True, "spacing": 1})
        q_text = safe_text(state.question, body_limit)
        if q_text:
            children.append({"type": COMP_TEXT_DISPLAY, "content": f"> {q_text}"})
        asked_base = state.asked_at if state.asked_at is not None else now
        children.append({
            "type": COMP_TEXT_DISPLAY,
            "content": f"-# Asked {format_ago(now - asked_base)}",
        })
    elif eff == "working":
        if items:
            children.append({"type": COMP_SEPARATOR, "divider": True, "spacing": 1})
        children.append({
            "type": COMP_TEXT_DISPLAY,
            "content": f"-# Started {format_ago(now - state.started_at)}",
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
    """Manages one turn's Discord checklist card with throttling and backoff.

    - Creates the card on the first tool call of the turn.
    - Edits at most once every `min_interval` seconds (default 5.0), coalescing
      all intermediate changes into a single edit.
    - Edits immediately for final states (`done`, `partial`, `stopped`).
    - Honours HTTP 429 `retry_after` without dropping updates.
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
        max_retry_wait: float = 15.0,
        target_fn: Optional[Callable[[], str]] = None,
        on_first_post: Optional[Callable[[Optional[str]], None]] = None,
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
        self.max_retry_wait = max_retry_wait
        self._target_fn = target_fn
        self._on_first_post = on_first_post

        self.state = TurnCardState(
            turn_id=turn_id,
            agent=agent,
            channel_id=self.channel_id,
            status="working",
            started_at=wall_clock(),
        )
        self.posted_channel_id: Optional[str] = None
        self.message_id: Optional[str] = None
        self.finalized = False
        self._dirty = False
        self._last_edit_at: Optional[float] = None
        self._retry_not_before: float = 0.0
        self._post_retry_after: float = 0.0
        self._flush_task: Optional[asyncio.Task] = None
        self._io_lock = asyncio.Lock()

    def _warn(self, msg: str) -> None:
        if self._log is not None:
            try:
                self._log.warning(msg)
            except Exception:
                pass

    def _snapshot(self) -> TurnCardState:
        return copy.deepcopy(self.state)

    async def _persist(self, db_status: str) -> None:
        if self._persist_fn is None:
            return
        try:
            await self._persist_fn(self._snapshot(), db_status)
        except Exception as e:
            self._warn(f"turn card persist failed turn={self.turn_id}: {type(e).__name__}")

    def _cancel_timer(self) -> None:
        if self._flush_task is not None and not self._flush_task.done():
            self._flush_task.cancel()
        self._flush_task = None

    def _schedule_flush(self, delay: float) -> None:
        if self.finalized:
            return
        if self._flush_task is not None and not self._flush_task.done():
            return
        self._flush_task = asyncio.create_task(self._delayed_flush(max(0.0, delay)))

    async def _delayed_flush(self, delay: float) -> None:
        try:
            if delay > 0:
                await self._sleep_fn(delay)
            await self._flush_now()
        except asyncio.CancelledError:
            return
        except Exception as e:
            self._warn(f"turn card delayed flush failed turn={self.turn_id}: {type(e).__name__}")

    async def _post_card(self) -> bool:
        """Create the initial Discord card message. Returns True on success."""
        if self.message_id is not None:
            return True
        now_m = self._clock()
        if now_m < self._post_retry_after:
            return False
        target = self._target_fn() if self._target_fn is not None else self.channel_id
        payload = render(self.state, self._wall_clock())
        try:
            msg_id, status, retry_after = await self._post_fn(target, payload)
        except Exception as e:
            self._warn(f"turn card post error turn={self.turn_id} channel={target}: {type(e).__name__}")
            self._post_retry_after = self._clock() + self.min_interval
            return False

        if status == 429:
            wait = min(self.max_retry_wait, max(0.0, float(retry_after or self.min_interval)))
            self._warn(f"turn card post 429 turn={self.turn_id} retry_after={wait}")
            self._retry_not_before = self._clock() + wait
            self._post_retry_after = self._retry_not_before
            self._dirty = True
            self._schedule_flush(wait)
            return False

        if msg_id and status in (200, 201):
            self.message_id = str(msg_id)
            self.posted_channel_id = str(target)
            self.state.message_id = self.message_id
            self.state.channel_id = self.posted_channel_id
            self._last_edit_at = self._clock()
            self._dirty = False
            await self._persist("open")
            if self._on_first_post is not None:
                try:
                    self._on_first_post(self.message_id)
                except Exception:
                    pass
            return True

        self._warn(f"turn card post failed turn={self.turn_id} channel={target} status={status}")
        self._post_retry_after = self._clock() + self.min_interval
        return False

    async def _edit_card(self, db_status: str = "open") -> bool:
        """Edit the existing card message. Returns True on success."""
        if not self.message_id or not self.posted_channel_id:
            return False
        payload = render(self.state, self._wall_clock())
        try:
            status, retry_after = await self._edit_fn(
                self.posted_channel_id, self.message_id, payload)
        except Exception as e:
            self._warn(f"turn card edit error turn={self.turn_id} msg={self.message_id}: {type(e).__name__}")
            return False

        if status == 429:
            wait = min(self.max_retry_wait, max(0.0, float(retry_after or self.min_interval)))
            self._warn(f"turn card edit 429 turn={self.turn_id} msg={self.message_id} retry_after={wait}")
            self._retry_not_before = self._clock() + wait
            self._dirty = True
            if not self.finalized:
                self._schedule_flush(wait)
            return False

        if 200 <= status < 300:
            self._last_edit_at = self._clock()
            self._dirty = False
            await self._persist(db_status)
            return True

        self._warn(f"turn card edit failed turn={self.turn_id} msg={self.message_id} status={status}")
        return False

    async def _flush_now(self) -> None:
        async with self._io_lock:
            if self.finalized or not self._dirty:
                return
            if self.message_id is None:
                await self._post_card()
                return
            now_m = self._clock()
            wait = max(
                0.0,
                (self._last_edit_at + self.min_interval - now_m) if self._last_edit_at is not None else 0.0,
                self._retry_not_before - now_m,
            )
            if wait > 0:
                self._schedule_flush(wait)
                return
            await self._edit_card(db_status="open")

    async def _request_update(self) -> None:
        if self.finalized:
            return
        self._dirty = True
        async with self._io_lock:
            if self.message_id is None:
                await self._post_card()
                return
            now_m = self._clock()
            wait = max(
                0.0,
                (self._last_edit_at + self.min_interval - now_m) if self._last_edit_at is not None else 0.0,
                self._retry_not_before - now_m,
            )
            if wait <= 0:
                self._cancel_timer()
                await self._edit_card(db_status="open")
            else:
                self._schedule_flush(wait)

    async def on_tool_call(self, description: str) -> None:
        """Record a tool call. First call creates the card."""
        if self.finalized:
            return
        self.state.step_count += 1
        self.state.last_step = description
        if self.state.status == "waiting":
            self.state.status = "working"
            self.state.question = ""
            self.state.asked_at = None
        # Attach detail to active checklist item when present.
        for item in self.state.items:
            if item.status == "active":
                item.detail = description
                break
        await self._request_update()

    async def apply_checklist(self, args: Dict[str, Any]) -> Optional[str]:
        """Apply a checklist tool update and push/schedule a card edit."""
        if self.finalized:
            return "turn is not running"
        err = apply_checklist_update(self.state, args, self._wall_clock())
        if err:
            return err
        await self._request_update()
        return None

    async def set_waiting(self, question: str) -> None:
        """Switch the card to 'waiting for you' with the question."""
        if self.finalized:
            return
        self.state.status = "waiting"
        self.state.question = str(question or "")
        self.state.asked_at = self._wall_clock()
        await self._request_update()

    async def resume_working(self) -> None:
        """Return from 'waiting' to 'working' after the user answers."""
        if self.finalized or self.state.status != "waiting":
            return
        self.state.status = "working"
        self.state.question = ""
        self.state.asked_at = None
        await self._request_update()

    def mark_stopped(self, stopped_by: str) -> None:
        """Pre-mark who stopped this turn before interrupt_agent tears it down."""
        self.state.stopped_by = str(stopped_by or "Owner")

    async def finalize(self, status: str, *, stopped_by: Optional[str] = None) -> None:
        """Immediately edit the card to its final state (if one was created)."""
        if self.finalized:
            return
        self.finalized = True
        self._cancel_timer()

        if stopped_by is not None:
            self.state.stopped_by = str(stopped_by or "Owner")

        if status == "stopped" or self.state.stopped_by:
            final_status = "stopped"
        elif status == "done" and self.state.items and any(it.status != "done" for it in self.state.items):
            final_status = "partial"
        elif status in FINAL_STATUSES:
            final_status = status
        else:
            final_status = "partial" if (self.state.items and any(it.status != "done" for it in self.state.items)) else "done"

        self.state.status = final_status
        self.state.ended_at = self._wall_clock()
        self.state.question = ""

        if self.message_id is None:
            return

        async with self._io_lock:
            for _ in range(3):
                now_m = self._clock()
                wait = self._retry_not_before - now_m
                if wait > 0:
                    await self._sleep_fn(min(wait, self.max_retry_wait))
                ok = await self._edit_card(db_status="closed")
                if ok:
                    return
                if self._retry_not_before <= self._clock():
                    break
            # Still mark closed in DB so restart recovery doesn't re-edit forever.
            await self._persist("closed")
