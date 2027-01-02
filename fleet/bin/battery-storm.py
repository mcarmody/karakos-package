#!/usr/bin/env python3
"""battery-storm.py: before each wind storm, ask the principal whether to fill the home
battery. Only their yes for that storm lets this script change the backup reserve,
and it puts the reserve back afterwards (standing grant f37766c5,
2026-12-27). No answer means no change. A yes for one storm says nothing about
the next one.

A storm is a wind alert named in the config, or a forecast gust at or above
`gust_mph`. It counts when it starts within `lead_hours`, or within
`dark_lead_hours` when the daylight before it is overcast, because the battery
fills from solar only. The reserve that was there before is saved, and goes
back once no storm is near and the next hours are calm.

A reserve that somebody else changed is never touched: if it no longer reads
what this script set, the script lets go of it until that storm is over.
A battery already held full by somebody else is left alone too.

The question's buttons run this script again, and so does the cron. Either way
it reads the answer from the ask file itself: option 0, pressed by the principal
in the config's `ask_by_id`, or nothing changes.

Every write is read back. A note goes to the config's channel for each change.
Exit 1 when a source could not be read or a write did not take.

Config: config/battery-storm.json. State: state/battery-storm.json.
Usage: battery-storm.py [--dry-run]   (--dry-run prints; changes, sends and saves nothing)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent / "lib"))
import paths  # noqa: E402

WS = Path(paths.home())
CONFIG = WS / "config" / "battery-storm.json"
STATE = WS / "state" / "battery-storm.json"
KMH = 0.621371


def fetch(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "battery-storm/1.0", "Accept": "application/geo+json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (https URLs from config)
        return json.load(r)


def series(layer: dict) -> list[tuple[datetime, datetime, float]]:
    """A forecast layer as (start, end, value). An empty layer is an error, never calm weather."""
    out = []
    for v in layer.get("values") or []:
        start, span = v["validTime"].split("/")
        d, h = re.fullmatch(r"P(?:(\d+)D)?(?:T(\d+)H)?", span).groups()
        t = datetime.fromisoformat(start)
        if v["value"] is not None:
            out.append((t, t + timedelta(days=int(d or 0), hours=int(h or 0)), float(v["value"])))
    if not out:
        raise RuntimeError("the forecast layer is empty")
    return out


def storms(gusts, alerts, cfg, now) -> list[dict]:
    """Every storm still ahead or under way, earliest first."""
    out = []
    for a in alerts:
        p = a["properties"]
        if p["event"] not in cfg["alert_events"] or p.get("messageType") == "Cancel":
            continue
        start = datetime.fromisoformat(p.get("onset") or p["effective"])
        end = datetime.fromisoformat(p.get("ends") or p["expires"])
        if end > now:
            out.append({"start": start, "end": end, "why": p["event"]})
    for start, end, kmh in gusts:
        if end > now and round(kmh * KMH) >= cfg["gust_mph"]:
            out.append({"start": start, "end": end, "why": f"gusts to {round(kmh * KMH)} mph"})
    return sorted(out, key=lambda s: s["start"])


def dark_before(sky, now, start, cfg) -> bool:
    """True when the daylight (9 to 3) between now and the storm is overcast, or there is none."""
    seen, t = [], now.replace(minute=0, second=0, microsecond=0)
    while t < start:
        if 9 <= t.astimezone().hour < 15:
            seen += [v for a, b, v in sky if a <= t < b]
        t += timedelta(hours=1)
    return not seen or sum(seen) / len(seen) >= cfg["dark_sky_percent"]


def decide(now, gusts, sky, alerts, reserve, charge, state, cfg, answer=None):
    """(action, storm, new state). Actions: ask, raise, restore, let_go, not_full, expire, none.
    `answer` is the reply to the question in state["ask"]: "yes", "no" or "pending"."""
    found = storms(gusts, alerts, cfg, now)
    near = None
    if found:
        s = found[0]
        lead = cfg["dark_lead_hours"] if dark_before(sky, now, s["start"], cfg) else cfg["lead_hours"]
        near = s if s["start"] <= now + timedelta(hours=lead) else None
    calm = all(v * KMH < cfg["calm_mph"] for a, b, v in gusts if b > now and a < now + timedelta(hours=6))
    over = near is None and calm

    if state.get("hands_off"):
        return ("none", near, {} if over else state)
    if "saved" in state:
        if reserve != cfg["full_reserve"]:
            return ("let_go", near, {} if over else {"hands_off": True})
        if over or now.astimezone().date() > date.fromisoformat(cfg["until"]):
            return ("restore", None, {})
        if (near and near["start"] <= now + timedelta(hours=12) and charge < cfg["full_enough_percent"]
                and not state.get("told_not_full")):
            return ("not_full", near, {**state, "told_not_full": True})
        return ("none", near, state)
    if "ask" in state:
        if over:
            return ("expire" if answer == "pending" else "none", None, {})
        if answer == "no" or reserve >= cfg["full_reserve"]:
            return ("none", near, {"hands_off": True})
        if answer == "yes" and near:
            return ("raise", near, {"saved": reserve})
        return ("none", near, state)
    if near and reserve < cfg["full_reserve"] and now.astimezone().date() <= date.fromisoformat(cfg["until"]):
        return ("ask", near, {})  # main() adds the ask id
    return ("none", near, state)


def ha(*args: str) -> str:
    r = subprocess.run([str(WS / "bin" / "ha-api.sh"), *args], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"ha-api {args[0]} failed: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout


def number(entity: str) -> float:
    return float(json.loads(ha("states", entity))["state"])  # "unavailable" raises, on purpose


def set_reserve(value: float, cfg, sleep=time.sleep) -> bool:
    ha("call", "number", "set_value", json.dumps({"entity_id": cfg["reserve_entity"], "value": value}))
    for _ in range(9):
        sleep(10)
        if number(cfg["reserve_entity"]) == value:
            return True
    return False


def tell(text: str, cfg) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".md") as f:
        f.write(text)
        f.flush()
        subprocess.run([str(WS / "bin" / "discord-notify.sh"), cfg["channel"], "--file", f.name], check=True, timeout=60)


def ask_principal(storm, reserve, charge, cfg) -> str:
    """Post the question for this storm and return its id."""
    press = {"type": "command", "argv": ["bin/battery-storm.py"]}
    spec = {
        "channel": cfg["channel"], "for": [cfg["ask_for"]], "mention": [cfg["ask_for"]],
        "title": f"Fill the home battery before {storm['start'].astimezone():%A}'s wind?",
        "problem": (f"The forecast has wind ({storm['why']}) from {when(storm['start'])}. The battery is at {charge:.0f}%. "
                    f"If you don't answer, I change nothing."),
        "options": [
            {"label": "Fill it", "action": press,
             "rationale": f"It holds its charge until the wind passes, then goes back to {reserve:.0f}% in reserve. "
                          "Until then your evening power comes from the grid."},
            {"label": "Leave it alone", "action": press, "rationale": "It keeps draining in the evenings as usual."}],
        "recommendation": 0}
    with tempfile.NamedTemporaryFile("w", suffix=".json") as f:
        json.dump(spec, f)
        f.flush()
        r = subprocess.run([str(WS / "bin" / "ask.py"), "post", "--spec", f.name], capture_output=True, text=True, timeout=90)
    found = re.search(r"^ask-[0-9a-f]+$", r.stdout, re.M)
    if r.returncode or not found:
        raise RuntimeError(f"the question did not post: {(r.stderr or r.stdout).strip()[:200]}")
    return found.group()


def read_answer(ask_id: str, cfg) -> str:
    """"yes" only for option 0 pressed by the named principal. An unreadable ask raises."""
    ask = json.loads((WS / "state" / "asks" / f"{ask_id}.json").read_text())
    if ask["status"] == "pending":
        return "pending"
    got = ask.get("answer") or {}
    yes = ask["status"] == "answered" and got.get("index") == 0 and str(got.get("by_id")) == cfg["ask_by_id"]
    return "yes" if yes else "no"


def close_ask(ask_id: str) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".txt") as f:
        f.write("The wind has passed. Nothing was changed.")
        f.flush()
        subprocess.run([str(WS / "bin" / "ask.py"), "resolve", ask_id, "--note-file", f.name], check=True, timeout=60)


def when(t: datetime) -> str:
    return t.astimezone().strftime("%A at %-I %p")


def note(action, storm, reserve, charge, state) -> str:
    if action == "raise":
        start = "is here now" if storm["start"] <= datetime.now(timezone.utc) else f"starts {when(storm['start'])}"
        return (f"I'm filling the home battery before the wind ({storm['why']}), which {start}. "
                f"It's at {charge:.0f}% now, and it will hold what it has until the wind passes.")
    if action == "restore":
        return f"The wind has passed, so the home battery is back to normal: it keeps {state['saved']:.0f}% in reserve. It's at {charge:.0f}% now."
    if action == "not_full":
        return f"The home battery isn't full for the wind that starts {when(storm['start'])}. It's at {charge:.0f}%, because there hasn't been enough sun."
    return (f"Someone changed the home battery's reserve to {reserve:.0f}%, so I'm leaving it alone.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg = json.loads(CONFIG.read_text())
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    now = datetime.now(timezone.utc)
    grid = fetch(cfg["grid_url"])["properties"]
    gusts, sky = series(grid["windGust"]), series(grid["skyCover"])
    alerts = fetch(cfg["alerts_url"])["features"]
    reserve, charge = number(cfg["reserve_entity"]), number(cfg["charge_entity"])
    answer = read_answer(state["ask"], cfg) if "ask" in state else None
    action, storm, new = decide(now, gusts, sky, alerts, reserve, charge, state, cfg, answer)
    ahead = storms(gusts, alerts, cfg, now)
    print(f"{now.astimezone():%F %H:%M} reserve {reserve:.0f} charge {charge:.0f} action {action}; next storm: "
          + (f"{ahead[0]['why']}, {when(ahead[0]['start'])} {ahead[0]['start'].astimezone():%F}" if ahead else "none")
          + (" (near)" if storm else ""))
    if args.dry_run:
        return 0
    if action == "ask":
        save({"ask": ask_principal(storm, reserve, charge, cfg)})
        return 0
    if action == "expire":
        close_ask(state["ask"])
    if action in ("raise", "restore"):
        target = cfg["full_reserve"] if action == "raise" else state["saved"]
        if action == "raise":  # saved first: a crash after the write must not lose the old value
            save(new)
        if not set_reserve(target, cfg):
            back = number(cfg["reserve_entity"])
            if action == "raise" and back == new["saved"]:
                save(state)
            tell(f"I couldn't change the home battery's reserve to {target:.0f}%: it still reads {back:.0f}%. "
                 "You can set it in the Tesla app under Powerwall, Settings, Backup Reserve.", cfg)
            return 1
    save(new)
    if action not in ("none", "expire"):
        tell(note(action, storm, reserve, charge, state), cfg)
    return 0


def save(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001 (cron: one line, and no heartbeat)
        print(f"battery-storm: failed: {e}", file=sys.stderr)
        sys.exit(1)
