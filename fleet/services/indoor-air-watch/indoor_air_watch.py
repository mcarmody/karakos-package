#!/usr/bin/env python3
"""indoor_air_watch.py: one message when smoke builds up in a room, one when the air is back to normal.

Holds Home Assistant's event stream open for one fine-particle (PM2.5) sensor and reads it line by line; it never
polls. The stream's own keepalive line (about every 50 s) moves the clock while the reading does not change.

Above `high` for `high_minutes`: one alert. Below `clear` for `clear_minutes` after that: one all-clear, and the
watch is ready again. A sensor that goes offline proves nothing, so it restarts whichever wait was running.
The state survives a restart, so an alert is never repeated and an all-clear is never lost.

Config: config/indoor-air-watch.json. State: state/indoor-air-watch.json. This is not a smoke alarm.
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(os.path.abspath(__file__))
sys.path.insert(0, str(_HERE.parents[2] / "lib"))
import household  # noqa: E402
import paths  # noqa: E402

WS = Path(paths.home())
CONFIG = WS / "config" / "indoor-air-watch.json"
STATE = WS / "state" / "indoor-air-watch.json"
HEARTBEAT = Path.home() / ".karakos" / "heartbeats" / "indoor-air-watch"
TOKEN = Path.home() / ".karakos" / "secrets" / "home-assistant-token"
READ_TIMEOUT_S = 150  # three keepalives; silence past it means a dead stream
BACKOFF_START, BACKOFF_CAP = 2, 60
HEARTBEAT_EVERY_S = 300


def reading(state) -> float | None:
    """The number in a Home Assistant state, or None for unavailable, unknown and nonsense."""
    try:
        v = float(state)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v >= 0 else None


class Detector:
    """Pure: feed it readings and the clock, it answers 'alert', 'clear' or None. Times are epoch seconds."""

    def __init__(self, cfg, state=None):
        self.cfg = cfg
        self.value = None
        self.since = None  # when the wait now running began
        s = state or {}
        self.alerted_at = s.get("alerted_at")
        self.peak = s.get("peak")

    def state(self) -> dict:
        return {"alerted_at": self.alerted_at, "peak": self.peak}

    def set(self, value, now):
        """A new reading. The time up to now still counts for the old one."""
        out = self.tick(now)
        self.value = value
        if value is not None and self.alerted_at is not None:
            self.peak = max(self.peak or 0, value)
        if not self._waiting():
            self.since = None
        elif self.since is None:
            self.since = now
        return out

    def _waiting(self) -> bool:
        if self.value is None:
            return False
        return self.value > self.cfg["high"] if self.alerted_at is None else self.value < self.cfg["clear"]

    def tick(self, now):
        if self.since is None:
            return None
        minutes = self.cfg["high_minutes"] if self.alerted_at is None else self.cfg["clear_minutes"]
        if now - self.since < minutes * 60:
            return None
        self.since = None
        if self.alerted_at is None:
            self.alerted_at, self.peak = now, self.value
            return "alert"
        self.alerted_at = None
        return "clear"


def message(kind, det, cfg) -> str:
    who = " ".join(household.mention(a) for a in cfg["mention"])
    if kind == "alert":
        return (f"{who} Smoke or fine dust is building up in the {cfg['room']}. The air monitor there reads "
                f"{det.value:.0f}, and it's normally well under {cfg['high']}. If nobody's cooking, please take a look "
                "around. This is a heads-up from an air monitor, not a smoke alarm.")
    return f"{who} The {cfg['room']} air is back to normal: {det.value:.0f} now, after a high of {det.peak:.0f}."


def send(text, cfg) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".md") as f:
        f.write(text)
        f.flush()
        try:
            return subprocess.run([str(WS / "bin" / "discord-notify.sh"), cfg["channel"], "--file", f.name],
                                  timeout=60).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False


def log(text):
    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} indoor-air-watch {text}", flush=True)


class Watch:
    def __init__(self, cfg, state_path=None, sender=send, clock=time.time, heartbeat=None):
        self.cfg, self.sender, self.clock = cfg, sender, clock
        self.path = Path(state_path or STATE)
        self.heartbeat = Path(heartbeat or HEARTBEAT)
        self.beat_at = 0.0
        saved = {}
        try:
            saved = json.loads(self.path.read_text())
        except FileNotFoundError:
            pass
        except ValueError:
            log("state file unreadable; starting fresh")
        self.unsent = saved.get("unsent") or []  # messages Discord did not take yet, oldest first
        self.det = Detector(cfg, saved)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({**self.det.state(), "unsent": self.unsent}))
        tmp.replace(self.path)

    def handle(self, kind):
        if kind:
            log(f"{kind} at {self.det.value}")
            self.unsent.append(message(kind, self.det, self.cfg))
            self.save()
        while self.unsent and self.sender(self.unsent[0], self.cfg):
            self.unsent.pop(0)
            self.save()

    def beat(self):
        now = self.clock()
        if now - self.beat_at >= HEARTBEAT_EVERY_S:
            self.beat_at = now
            self.heartbeat.parent.mkdir(parents=True, exist_ok=True)
            self.heartbeat.touch()

    def on_line(self, raw):
        """One stream line. `data: ping` and blank lines only move the clock."""
        line = raw.decode("utf-8", "replace").strip()
        kind = None
        if line.startswith("data:") and "{" in line:
            try:
                data = json.loads(line[5:])["data"]
            except (ValueError, KeyError, TypeError):
                data = {}
            if data.get("entity_id") == self.cfg["entity"]:
                kind = self.det.set(reading((data.get("new_state") or {}).get("state")), self.clock())
        self.handle(kind or self.det.tick(self.clock()))
        self.beat()


def request(path):
    base = os.environ.get("HOME_ASSISTANT_URL", "http://127.0.0.1:8123").rstrip("/")
    return urllib.request.Request(base + path, headers={"Authorization": f"Bearer {TOKEN.read_text().strip()}"})


def main():
    cfg = json.loads(CONFIG.read_text())
    watch = Watch(cfg)
    wait = BACKOFF_START
    while True:
        opened = time.monotonic()
        try:
            with urllib.request.urlopen(request("/api/stream?restrict=state_changed"), timeout=READ_TIMEOUT_S) as s:
                # The stream only tells of changes, so read the value of now once, after it is open.
                with urllib.request.urlopen(request(f"/api/states/{cfg['entity']}"), timeout=30) as r:
                    first = reading(json.load(r).get("state"))
                watch.handle(watch.det.set(first, watch.clock()))
                log(f"listening; reading {first}, alerted {watch.det.alerted_at is not None}")
                for raw in s:
                    watch.on_line(raw)
            log("stream closed")
        except Exception as e:  # noqa: BLE001 (keep listening; the heartbeat goes stale when this lasts)
            log(f"stream error {type(e).__name__}")
        if time.monotonic() - opened > 60:
            wait = BACKOFF_START
        # A gap in the stream proves nothing either: the next reading starts its wait again.
        watch.det.value = watch.det.since = None
        time.sleep(wait)
        wait = min(wait * 2, BACKOFF_CAP)


if __name__ == "__main__":
    main()
