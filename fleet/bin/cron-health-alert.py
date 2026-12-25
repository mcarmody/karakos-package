#!/usr/bin/env python3
"""
cron-health-alert.py — run the cron-heartbeat checker on a plain cron and poke
Amos when something is failing. No LLM involved.

Karakos review 2026-09-23, item #1. bin/check-cron-heartbeats.py only prints
and exits; its only caller was step 6 of Herald's heartbeat PROMPT. When Herald
was paused for the weekly usage limit on 2026-09-19, every one of its ~110
watches went dark with it, for four days, and nothing said so. This wrapper is
the alerting layer that used to be Herald, minus the tokens.

Schedule: Pi crontab `11,41 * * * *` (Herald's old slots). The Pi is where the
checker's heartbeat files live; see check-cron-heartbeats.py's main().

What it does each run:
  1. Runs the checker (--quiet) and writes its full output to
     logs/cron-health.txt, overwritten each run, so the latest verdict is
     always one `cat` away.
  2. Touches the `cron-health` heartbeat whenever the checker completed (exit 0
     or 1). A checker that crashes (any other exit) does not touch it, so the
     monitor going stale is itself visible — and is poked about below.
  3. Pokes Amos (bin/poke-amos.sh --file) only when there is something new to
     say. Critical-ness comes from the checker's own "!!" prefix, which is the
     JOBS/SERVICES `critical` flag — not a hand-kept list.

Deduplication, so a failure nobody has fixed yet does not wake Amos 48 times a
day (review item #18 is about exactly that cost):
  - A failure not seen before is poked once.
  - A failure that is still failing is re-poked after RE_POKE_CRITICAL_H
    (critical) or RE_POKE_OTHER_H (everything else), mirroring
    herald-warning-dedup.py's "STALE after 3 days" rule.
  - A monitor (the checker's MONITORS table) is re-poked after
    RE_POKE_MONITOR_H, or RE_POKE_CRITICAL_H when it is the sole watcher of a
    critical dependency. Any poke that names one monitor lists them all.
  - A failure that clears is remembered for RESOLVED_MEMORY_H. If it fails
    again inside that window it is treated as the same, already-reported
    failure, so a job that flaps does not re-poke every half hour.
  - Recoveries are not poked on their own; they are listed in the next poke.

State: state/cron-health-alert.json (per-host, gitignored like all of state/).

Flags: --dry-run runs the checker and prints the poke it would send, writing
nothing (no report, state, heartbeat or poke). Unknown flags are refused. A
real run refuses off the cron home (the Pi): elsewhere the checker reads that
host's own heartbeat files, so every Pi job looks missed. On 2026-12-14 15:48 a
hand run on the desktop with `--dry-run` (then ignored) poked Amos with 91
false failures. --force-host overrides the host check.
"""
from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.environ.get("KARAKOS_WORKSPACE", Path(os.path.abspath(__file__)).parent.parent))
CHECKER = WORKSPACE / "bin" / "check-cron-heartbeats.py"
POKE = WORKSPACE / "bin" / "poke-amos.sh"
REPORT = Path(os.environ["KARAKOS_WORKSPACE"]) / "logs" / "cron-health.txt" if os.environ.get("KARAKOS_WORKSPACE") else _paths.logs() / "cron-health.txt"
STATE = Path(os.environ["KARAKOS_WORKSPACE"]) / "state" / "cron-health-alert.json" if os.environ.get("KARAKOS_WORKSPACE") else _paths.state() / "cron-health-alert.json"
LOCK = Path(os.environ["KARAKOS_WORKSPACE"]) / "state" / "cron-health-alert.lock" if os.environ.get("KARAKOS_WORKSPACE") else _paths.state() / "cron-health-alert.lock"
HEARTBEAT = Path(os.environ.get("KARAKOS_HEARTBEAT_DIR",
                                Path.home() / ".karakos" / "heartbeats")) / "cron-health"

RE_POKE_CRITICAL_H = 6
RE_POKE_OTHER_H = 72
RE_POKE_MONITOR_H = 24
RESOLVED_MEMORY_H = 24
CHECKER_TIMEOUT_S = 600

# "  !! name: message" (critical) or "   ! name: message" (not critical), as
# printed under CRON JOB FAILURES / SERVICE FAILURES.
FAILURE_RE = re.compile(r"^\s+(!!| !)\s+([^:\s]+):\s*(.*)$")


def parse_failures(output: str) -> dict:
    """{name: {"critical": bool, "message": str}} from the checker's text."""
    failures = {}
    for line in output.splitlines():
        m = FAILURE_RE.match(line)
        if m:
            failures[m.group(2)] = {"critical": m.group(1) == "!!", "message": m.group(3).strip()}
    return failures


def load_monitors() -> dict:
    """The checker's MONITORS table; {} when it cannot be loaded."""
    try:
        spec = importlib.util.spec_from_file_location("check_cron_heartbeats", CHECKER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.MONITORS
    except Exception as e:  # alerting must outlive a broken table
        print(f"cron-health-alert: no monitor table: {e}", file=sys.stderr)
        return {}


def _ts(value) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def decide(failures: dict, state: dict, now: datetime, monitors: dict | None = None) -> tuple:
    """Return (new_state, to_poke, recovered).

    to_poke: names that warrant a poke this run, "new" or "still failing".
    recovered: names that cleared since the last run.
    """
    monitors = monitors or {}
    new_state = {}
    to_poke = {}
    recovered = []

    for name, info in failures.items():
        prev = state.get(name)
        entry = {
            "critical": info["critical"],
            "message": info["message"],
            "first_seen": now.isoformat(timespec="seconds"),
            "last_poked": None,
            "resolved_at": None,
            "flips": 0,  # cleared/failed changes since the last poke
        }
        if prev:
            resolved_at = _ts(prev.get("resolved_at"))
            if resolved_at and (now - resolved_at).total_seconds() > RESOLVED_MEMORY_H * 3600:
                prev = None  # cleared long enough ago: a genuinely new failure
        if prev is None:
            to_poke[name] = "new"
        else:
            entry["first_seen"] = prev.get("first_seen") or entry["first_seen"]
            entry["last_poked"] = prev.get("last_poked")
            entry["flips"] = prev.get("flips", 0) + (1 if prev.get("resolved_at") else 0)
            last = _ts(entry["last_poked"])
            guards, sole = monitors.get(name, (None, False))
            if info["critical"] or sole:
                limit_h = RE_POKE_CRITICAL_H
            else:
                limit_h = RE_POKE_MONITOR_H if guards else RE_POKE_OTHER_H
            # A non-critical failure turning critical is news, too.
            escalated = info["critical"] and not prev.get("critical")
            if last is None or escalated or (now - last).total_seconds() > limit_h * 3600:
                to_poke[name] = "still failing"
        new_state[name] = entry

    for name, prev in state.items():
        if name in failures:
            continue
        resolved_at = _ts(prev.get("resolved_at"))
        if resolved_at is None:
            recovered.append(name)
            prev = dict(prev, resolved_at=now.isoformat(timespec="seconds"),
                        flips=prev.get("flips", 0) + 1)
            new_state[name] = prev
        elif (now - resolved_at).total_seconds() <= RESOLVED_MEMORY_H * 3600:
            new_state[name] = prev

    # One poke carries every blind monitor, so they share one clock.
    if any(name in monitors for name in to_poke):
        for name in failures:
            if name in monitors:
                to_poke.setdefault(name, "still failing")

    if to_poke:
        for name in to_poke:
            new_state[name]["last_poked"] = now.isoformat(timespec="seconds")
    return new_state, to_poke, recovered


def compose(failures: dict, to_poke: dict, recovered: list, now: datetime, output: str,
            monitors: dict | None = None, state: dict | None = None,
            new_state: dict | None = None) -> str:
    monitors, state, new_state = monitors or {}, state or {}, new_state or {}
    crit = [n for n in failures if failures[n]["critical"]]
    lines = [f"Cron health, {now:%H:%M} on {os.uname().nodename}: "
             f"{len(failures)} failing ({len(crit)} critical). "
             "From bin/cron-health-alert.py (plain cron, bin/check-cron-heartbeats.py)."]
    lines.append("")
    for name, why in sorted(to_poke.items(), key=lambda kv: (not failures[kv[0]]["critical"], kv[0])):
        if name in monitors:
            continue
        tag = "CRITICAL" if failures[name]["critical"] else "failing"
        label = "new" if why == "new" else "still failing, re-reporting"
        lines.append(f"- {tag}: {name} ({label}): {failures[name]['message']}")
    blind = sorted(n for n in to_poke if n in monitors)
    if blind:
        lines.append("Blind monitors (what they guard is unwatched):")
    for name in blind:
        prev = state.get(name, {})
        since = _ts(new_state.get(name, {}).get("first_seen")) or now
        flips = prev.get("flips", 0) + (1 if prev.get("resolved_at") else 0)
        tag = "CRITICAL " if failures[name]["critical"] else ""
        lines.append(f"- {tag}{name} (guards {monitors[name][0]}): blind "
                     f"{(now - since).total_seconds() / 3600:.1f} h, {flips} transitions "
                     f"since the last poke: {failures[name]['message']}")
    already = sorted(set(failures) - set(to_poke))
    if already:
        lines.append(f"- Already reported, still failing: {', '.join(already)}")
    if recovered:
        lines.append(f"- Recovered as of the {now:%H:%M} run (a snapshot, not current status; re-check before reporting any of these as healthy later): {', '.join(sorted(recovered))}")
    lines.append("")
    lines.append(f"Full output: {REPORT} on this host. Checker output follows.")
    lines.append("")
    lines.append(output.strip())
    return "\n".join(lines) + "\n"


def poke(body: str) -> bool:
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(body)
        path = f.name
    try:
        r = subprocess.run([str(POKE), "--source", "cron-health", "--file", path],
                           capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            print(f"poke-amos.sh failed ({r.returncode}): {r.stderr.strip()[:300]}", file=sys.stderr)
        return r.returncode == 0
    except (subprocess.SubprocessError, OSError) as e:
        print(f"poke-amos.sh failed: {e}", file=sys.stderr)
        return False
    finally:
        os.unlink(path)


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def cron_home_node() -> str | None:
    """The Pi's node name from lib/hosts.py, or None when it cannot be read."""
    lib_dir = str(WORKSPACE / "lib")
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)
    try:
        import hosts  # noqa: E402
        return hosts.hostname("pi")
    except Exception:
        return None


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Run the cron-heartbeat checker and poke Amos on new failures.")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the checker and print the poke it would send; write and send nothing")
    ap.add_argument("--force-host", action="store_true",
                    help="run for real even when this host is not the cron home (the Pi)")
    return ap.parse_args(argv)


def dry_run() -> int:
    now = datetime.now()
    try:
        r = subprocess.run([sys.executable, str(CHECKER), "--quiet"],
                           capture_output=True, text=True, timeout=CHECKER_TIMEOUT_S)
        rc, output = r.returncode, (r.stdout + (("\n" + r.stderr) if r.stderr.strip() else ""))
    except subprocess.TimeoutExpired:
        rc, output = 124, f"check-cron-heartbeats.py timed out after {CHECKER_TIMEOUT_S}s"
    failures = parse_failures(output) if rc == 1 else {}
    monitors, state = load_monitors(), load_state()
    new_state, to_poke, recovered = decide(failures, state, now, monitors)
    print(f"DRY RUN on {os.uname().nodename}: nothing written, nothing sent.")
    if to_poke:
        print("Would poke Amos with:\n")
        print(compose(failures, to_poke, recovered, now, output, monitors, state, new_state))
    print(f"exit={rc} failing={len(failures)} would_poke={sorted(to_poke)} recovered={sorted(recovered)}")
    return 0


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.dry_run:
        return dry_run()
    node, home = os.uname().nodename, cron_home_node()
    if not args.force_host and home is not None and node != home:
        print(f"cron-health-alert: refusing to run on {node}; the cron home is {home}. "
              "Off the Pi the checker reads this host's heartbeat files, so every Pi job "
              "looks missed and the poke would be false. Use --dry-run to look, or run it "
              "on the Pi (ssh pi).", file=sys.stderr)
        return 2
    STATE.parent.mkdir(parents=True, exist_ok=True)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("previous run still holds the lock; skipping")
        return 0

    now = datetime.now()
    try:
        r = subprocess.run([sys.executable, str(CHECKER), "--quiet"],
                           capture_output=True, text=True, timeout=CHECKER_TIMEOUT_S)
        rc, output = r.returncode, (r.stdout + (("\n" + r.stderr) if r.stderr.strip() else ""))
    except subprocess.TimeoutExpired:
        rc, output = 124, f"check-cron-heartbeats.py timed out after {CHECKER_TIMEOUT_S}s"

    REPORT.write_text(f"# {now:%Y-%m-%d %H:%M:%S} exit={rc}\n{output}")

    if rc in (0, 1):
        HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
        HEARTBEAT.touch()
        failures = parse_failures(output) if rc == 1 else {}
        if rc == 1 and not failures:
            # Exit 1 with nothing parseable: the output format changed. Say so
            # once rather than go quiet.
            failures = {"check-cron-heartbeats": {"critical": True,
                        "message": "exit 1 but no failure lines could be parsed"}}
    else:
        failures = {"check-cron-heartbeats": {"critical": True,
                    "message": f"checker crashed (exit {rc}); cron-health heartbeat not touched"}}

    state = load_state()
    monitors = load_monitors()
    new_state, to_poke, recovered = decide(failures, state, now, monitors)

    if to_poke:
        if not poke(compose(failures, to_poke, recovered, now, output, monitors, state, new_state)):
            # Leave last_poked as it was so the next run tries again.
            for name in to_poke:
                if name in state:
                    new_state[name]["last_poked"] = state[name].get("last_poked")
                else:
                    new_state.pop(name, None)
    STATE.write_text(json.dumps(new_state, indent=1, sort_keys=True))

    print(f"exit={rc} failing={len(failures)} poked={sorted(to_poke)} recovered={sorted(recovered)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
