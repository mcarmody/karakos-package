"""relay_config.py — hot-reloadable config for the standalone relay daemons.

The relays in bin/ each own a small piece of routing config: which channels
they watch, which bots may talk to them. Until 2026-09-04 that config was a
Python constant, so changing a channel id or adding a bot to an allowlist
meant restarting the relay — and a relay restart drops whatever context that
agent was holding (CLAUDE.md, "Service Management"). Worse, the default
action for SIGHUP is to terminate, so `kill -HUP` on a relay was a restart
with extra steps.

This is the one piece of logic they share:

    cfg = ReloadableConfig(path, parse=..., default=..., name="agent-chat-relay")
    cfg.load()                       # startup: file, or `default` if absent
    cfg.install_sighup()             # from inside the running asyncio loop
    ... cfg.current.watched ...      # always the last GOOD config

Reload semantics, which are the whole point:

  * The file is read and parsed into a NEW object first. `parse` gets the
    decoded JSON and returns whatever the relay wants to hold; it should
    raise on anything it does not like (wrong shape, unknown channel, a
    string where an int belongs). A parse that raises is a rejected reload.
  * The reference is swapped only after `parse` returns. A rejected reload —
    unreadable file, bad JSON, `parse` raising — logs why and leaves
    `current` exactly as it was. The relay never runs on a half-applied or
    empty config because someone saved a file mid-edit.
  * A file that has gone MISSING at reload time is also a rejected reload,
    not a revert to `default`. Deleting the file is not an edit.
  * `on_change` (optional) runs synchronously after a successful swap, with
    the new config. Relays that keep module-level globals for the hot path
    rebind them there. Under asyncio the SIGHUP handler is a plain loop
    callback, so nothing interleaves between the swap and the rebind.

`poll()` is the mtime form for a relay that already has a poll loop: same
swap rules, triggered by a change in the file's mtime instead of a signal.
It is not inotify, deliberately — every relay here already wakes on a timer
or a socket, and the task rule is to reuse the poll a relay has rather than
add a watcher it does not.

Persona files, system prompts and MCP config are NOT in scope for this and
must not be routed through it: those are restart-bound by design.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
from pathlib import Path
from typing import Any, Callable, Generic, Optional, TypeVar

T = TypeVar("T")

_MISSING = object()


class ReloadableConfig(Generic[T]):
    def __init__(
        self,
        path: os.PathLike | str,
        parse: Callable[[Any], T],
        *,
        default: Any = _MISSING,
        name: str = "relay",
        log: Optional[Callable[[str], None]] = None,
        on_change: Optional[Callable[[T], None]] = None,
    ) -> None:
        self.path = Path(path)
        self.parse = parse
        self.name = name
        self._default = default
        self._log = log or (lambda msg: print(msg, flush=True))
        self._on_change = on_change
        self._current: Any = _MISSING
        # "default" until a file load succeeds, then "file".
        self.source: str = "unloaded"
        self.loaded_at: float = 0.0
        self.last_error: str | None = None
        self.reloads_ok: int = 0
        self.reloads_rejected: int = 0
        self._mtime: float | None = None

    # ── reading ──────────────────────────────────────────────────────────

    @property
    def current(self) -> T:
        if self._current is _MISSING:
            raise RuntimeError(f"{self.name}: config read before load()")
        return self._current

    @property
    def loaded(self) -> bool:
        return self._current is not _MISSING

    def _stat_mtime(self) -> float | None:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return None

    def _read_and_parse(self) -> T:
        """Raise on any failure; return the parsed object on success."""
        raw = self.path.read_text()
        data = json.loads(raw)
        return self.parse(data)

    def _swap(self, new: T, source: str) -> None:
        self._current = new
        self.source = source
        self.loaded_at = time.time()
        self.last_error = None
        self._mtime = self._stat_mtime()
        if self._on_change is not None:
            self._on_change(new)

    # ── load / reload ────────────────────────────────────────────────────

    def load(self) -> bool:
        """Initial load. Uses the file if it parses; otherwise `default`
        (if one was given) and a log line saying so. Returns True if the
        file was used.

        With no `default`, a missing or broken file at startup raises — a
        relay with no allowlist at all should fail loudly, not run open."""
        try:
            new = self._read_and_parse()
        except FileNotFoundError:
            if self._default is _MISSING:
                raise
            self._log(f"{self.name}: no config at {self.path} — using built-in default")
            self._swap(self._default, "default")
            return False
        except Exception as exc:  # bad JSON, parse() rejection, unreadable
            if self._default is _MISSING:
                raise
            self._log(f"{self.name}: config at {self.path} REJECTED at startup "
                      f"({exc!r}) — using built-in default")
            self._swap(self._default, "default")
            self.last_error = repr(exc)   # after _swap, which clears it
            return False
        self._swap(new, "file")
        self._log(f"{self.name}: config loaded from {self.path}")
        return True

    def reload(self, reason: str = "SIGHUP") -> bool:
        """Re-read and swap. False (and `current` untouched) on any failure."""
        try:
            new = self._read_and_parse()
        except Exception as exc:
            self.reloads_rejected += 1
            self.last_error = repr(exc)
            kept = ("built-in default" if self.source == "default"
                    else f"config loaded at {_hms(self.loaded_at)}")
            self._log(f"{self.name}: reload ({reason}) REJECTED — {exc!r}; "
                      f"keeping {kept}")
            return False
        self._swap(new, "file")
        self.reloads_ok += 1
        self._log(f"{self.name}: config reloaded from {self.path} ({reason})")
        return True

    def poll(self) -> bool:
        """mtime-driven reload for relays that already have a poll loop.
        Reloads only when the file's mtime differs from the one last loaded
        (a file appearing after a default-start counts). Returns True only
        when a reload happened and succeeded."""
        mtime = self._stat_mtime()
        if mtime is None or mtime == self._mtime:
            return False
        # Record the mtime even if this attempt is rejected, so a broken
        # save is logged once rather than every poll tick until it is fixed.
        self._mtime = mtime
        return self.reload(reason="file changed")

    # ── SIGHUP ───────────────────────────────────────────────────────────

    def install_sighup(self, loop: asyncio.AbstractEventLoop | None = None) -> str:
        """Make SIGHUP call reload(). Prefers the asyncio loop's handler
        (runs as a loop callback, never mid-coroutine); falls back to
        signal.signal for a synchronous relay. Returns which was used."""
        def _handler(*_args) -> None:
            self.reload(reason="SIGHUP")

        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
        if loop is not None:
            loop.add_signal_handler(signal.SIGHUP, _handler)
            how = "asyncio"
        else:
            signal.signal(signal.SIGHUP, _handler)
            how = "signal"
        self._log(f"{self.name}: SIGHUP reload armed ({how}) — "
                  f"bin/relay-reload.sh {self.name} (or kill -HUP {os.getpid()}) "
                  f"re-reads {self.path}")
        return how


def _hms(ts: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(ts)) if ts else "?"


def int_keys(mapping: Any, what: str = "mapping") -> dict[int, Any]:
    """JSON object keys are strings; Discord ids are ints. Convert, and
    reject anything that is not an object of integer-looking keys."""
    if not isinstance(mapping, dict):
        raise ValueError(f"{what}: expected an object, got {type(mapping).__name__}")
    out: dict[int, Any] = {}
    for k, v in mapping.items():
        try:
            out[int(k)] = v
        except (TypeError, ValueError):
            raise ValueError(f"{what}: key {k!r} is not an integer id") from None
    return out


def int_set(items: Any, what: str = "list") -> set[int]:
    """A JSON array of ids (ints, or strings of digits) -> set of ints."""
    if not isinstance(items, list):
        raise ValueError(f"{what}: expected an array, got {type(items).__name__}")
    out: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            raise ValueError(f"{what}: {item!r} is not an integer id")
        try:
            out.add(int(item))
        except (TypeError, ValueError):
            raise ValueError(f"{what}: {item!r} is not an integer id") from None
    return out


# --- Shared catch-up lookback window (formerly lib/chat_lookback_config.py) --
# Catch-up-lookback window size for multi-agent Discord channels. One constant,
# read by lib/herald/discord_adapter.py (via amos-shared) and
# formerly by bin/agent-chat-relay.py (via amos-crab; since
# deleted). These were once two independently hardcoded `= 20`
# literals that matched by copy-paste, not by design. Change the number here once.
#
# This bounds how many recent messages are considered for catch-up after a gap
# (a restart, a respawn, a period the agent wasn't woken) — not how far back in
# time, and not a per-render line count (a relevance filter can render fewer
# lines than this from the same window).
LOOKBACK_MAX_LINES = 50
