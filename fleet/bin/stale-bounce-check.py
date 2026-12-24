#!/usr/bin/env python3
"""
stale-bounce-check.py — mechanically falsify "waiting on a bounce" blockers.

The failure this exists to prevent (2026-07-24): the supervisor stack restarted
at 16:53-16:54, loading b2984534 (auth-guard, committed 7/20) and b99da9bf
(ask-guard, committed 16:07 that same day). The restart was verified at 17:06.
The 18:00, 20:00 and 22:00 heartbeats then EACH reported those taskboard items
as still "blocked waiting on the principal to bounce the stack" — three consecutive false
blockers. Nothing was lying; the blocker sentence was hand-copied forward from
heartbeat to heartbeat and no step ever re-checked whether it was still true.

The check is arithmetic, not memory: if the gating commit is OLDER than the
running process, the commit is already loaded and the claim is stale. Compare
`git show -s --format=%ct <sha>` against the real process start time from
`ps -o lstart=` on the service's MainPID.

Two traps are handled deliberately:

1. Scope. A bare `systemctl` call hits the SYSTEM scope and reports user-scope
   units as "not-found", silently. Several units here exist in BOTH scopes with
   DIFFERENT pids (amos-inbox-relay is system pid 1273 and user pid 1175). This
   script queries both scopes explicitly, sets XDG_RUNTIME_DIR so the user bus
   is reachable from non-login shells, and when a unit is live in both it takes
   the OLDER start time — the conservative choice, since the stale verdict is
   the one that lets a real blocker get dismissed.

2. Silence. A task with no commit SHA in its text is reported as
   "unverifiable", never skipped. Silent skipping is the same class of bug as
   the hand-copied blocker: an unexamined item that reads as fine.

Read-only. Reports, never mutates the board. Exit 0 on a clean run (including
when stale claims are found — the finding is the output, not an error); exit
non-zero only on real script failure.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = _paths.home()
sys.path.insert(0, str(WORKSPACE / "lib"))

# Statuses worth scanning. Blocked is the headline case, but the 7/24 incident
# rows were sitting in ready/in-progress with the bounce claim in their items.
SCAN_STATUSES = ("blocked", "in-progress", "ready")

# Deliberately generous — a false positive costs one line of report, a false
# negative costs another three-heartbeat run of phantom blockers. Every match
# is echoed in the output so over-matching stays visible rather than silent.
BOUNCE_RX = re.compile(
    r"bounc|restart|reload|redeploy"
    r"|waiting on .*(stack|supervisor|service)"
    r"|needs a (restart|bounce)",
    re.I,
)

# Bare 7-40 hex. Wildly over-matches (dates, ids, hex colors) by design; every
# candidate is then validated against the object database with `git cat-file -e`,
# which is the only authority that actually settles it.
SHA_RX = re.compile(r"\b[0-9a-f]{7,40}\b")

# The supervisor stack. Names verified against both systemd scopes as of
# 2026-07-25 — do not guess these, re-derive them if units are renamed.
SERVICES = [
    "amos-pty-supervisor",
    "herald-pty-supervisor",
    "herald-relay",
    "amos-inbox-relay",
    "amos-voice-relay",
    "amos-voice-node",
    "cc-signal-relay",
]

# Task text naming one of these attributes the claim to that service. Checked in
# order, longest/most-specific first so "amos-pty-supervisor" does not get
# swallowed by a looser "supervisor" rule.
SERVICE_HINTS = [
    ("amos-pty-supervisor", re.compile(r"amos[- ]pty[- ]supervisor|amos[- ]supervisor", re.I)),
    ("herald-pty-supervisor", re.compile(r"herald[- ]pty[- ]supervisor|herald[- ]supervisor", re.I)),
    ("amos-inbox-relay", re.compile(r"inbox[- ]relay", re.I)),
    ("amos-voice-relay", re.compile(r"voice[- ]relay", re.I)),
    ("amos-voice-node", re.compile(r"voice[- ]node", re.I)),
    ("cc-signal-relay", re.compile(r"signal[- ]relay", re.I)),
    ("herald-relay", re.compile(r"herald[- ]relay", re.I)),
]

# No service named in the text ⇒ "the stack". The pty supervisors are what
# "bounce the stack" means in practice, and they are what the 7/24 rows meant.
DEFAULT_SERVICES = ["amos-pty-supervisor", "herald-pty-supervisor"]


def _run(cmd: list, **kw) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    # Non-login shells lack these, which is precisely why a bare `systemctl
    # --user` fails with "Failed to connect to user scope bus" and a bare
    # `systemctl` silently reports user units as not-found.
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=20, env=env, **kw
    )


# --- git -------------------------------------------------------------------

def commit_time(sha: str) -> int | None:
    """Committer timestamp (epoch) for sha, or None if it is not a real commit.

    `cat-file -e <sha>^{commit}` is the gate: it rejects the date-shaped and
    hex-color-shaped junk that SHA_RX happily matches, and also rejects blobs
    and trees that happen to be named in task text.
    """
    try:
        if _run(["git", "-C", str(WORKSPACE), "cat-file", "-e", f"{sha}^{{commit}}"]).returncode != 0:
            return None
        out = _run(["git", "-C", str(WORKSPACE), "show", "-s", "--format=%ct", sha])
        if out.returncode != 0:
            return None
        return int(out.stdout.strip())
    except Exception:
        return None


def commit_subject(sha: str) -> str:
    out = _run(["git", "-C", str(WORKSPACE), "show", "-s", "--format=%h %s", sha])
    return out.stdout.strip() if out.returncode == 0 else sha


# --- systemd / ps ----------------------------------------------------------

def _main_pid(unit: str, user_scope: bool) -> int | None:
    cmd = ["systemctl"] + (["--user"] if user_scope else [])
    cmd += ["show", f"{unit}.service", "-p", "MainPID,ActiveState,LoadState", "--no-pager"]
    out = _run(cmd)
    if out.returncode != 0:
        return None
    props = {}
    for line in out.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k] = v
    if props.get("LoadState") != "loaded" or props.get("ActiveState") != "active":
        return None
    try:
        pid = int(props.get("MainPID", "0"))
    except ValueError:
        return None
    return pid or None


def _proc_start(pid: int) -> int | None:
    """Process start time as epoch seconds, from ps.

    ps is ground truth here rather than systemd's own ActiveEnterTimestamp:
    systemd reports when the UNIT entered active, which can differ from when the
    current process actually began (restarts within the unit, Restart=on-failure
    respawns). The loaded code lives in the process, so date the process.
    """
    out = _run(["ps", "-o", "lstart=", "-p", str(pid)])
    if out.returncode != 0 or not out.stdout.strip():
        return None
    try:
        return int(datetime.strptime(out.stdout.strip(), "%a %b %d %H:%M:%S %Y").timestamp())
    except ValueError:
        return None


def _live_unit(unit: str) -> str:
    """SIRANNON stage 4: `amos-pty-supervisor` is stopped on purpose once data/shards.json says the shard is
    `transport: stream`; the process a bounce claim is about is then karakos-host-<shard>. Any other unit, and
    any registry or import problem, resolves to itself."""
    try:
        lib = str(Path(os.path.abspath(__file__)).parent.parent / "lib")
        if lib not in sys.path:
            sys.path.insert(0, lib)
        import shard_transport
        shard = shard_transport.shard_for_pty_unit(unit)
        if shard and shard_transport.is_stream_shard(shard):
            return f"karakos-host-{shard}"
    except Exception:
        pass
    return unit


def service_start(unit: str) -> dict:
    """Resolve a unit in BOTH systemd scopes and return its process start time.

    When a unit is active in both scopes with different pids (amos-inbox-relay
    genuinely is), take the OLDER start. A stale verdict dismisses a blocker, so
    the conservative reading — the least-recently-restarted instance — is the
    one that avoids waving off a claim that is still true for the other copy.
    """
    found = []
    live = _live_unit(unit)
    for scope, is_user in (("system", False), ("user", True)):
        pid = _main_pid(live, is_user)
        if not pid:
            continue
        started = _proc_start(pid)
        if started is None:
            continue
        found.append({"scope": scope, "pid": pid, "started": started})
    if not found:
        return {"unit": unit, "running": False, "instances": []}
    oldest = min(found, key=lambda i: i["started"])
    return {
        "unit": unit,
        "running": True,
        "instances": found,
        "started": oldest["started"],
        "started_human": datetime.fromtimestamp(oldest["started"]).strftime("%Y-%m-%d %H:%M:%S"),
        "scope": oldest["scope"],
        "pid": oldest["pid"],
        "both_scopes": len(found) > 1,
    }


# --- board -----------------------------------------------------------------

def task_blob(task: dict) -> str:
    items = " ".join(it.get("text", "") for it in (task.get("items") or []))
    return f"{task.get('title', '')}\n{items}"


def target_services(blob: str) -> tuple[list, bool]:
    hits = [name for name, rx in SERVICE_HINTS if rx.search(blob)]
    if hits:
        return hits, False
    return list(DEFAULT_SERVICES), True


def analyze(tasks: list, svc_cache: dict) -> list:
    findings = []
    for task in tasks:
        if (task.get("status") or "").lower() not in SCAN_STATUSES:
            continue
        blob = task_blob(task)
        matches = sorted({m.group(0).lower()[:60] for m in BOUNCE_RX.finditer(blob)})
        if not matches:
            continue

        services, inferred = target_services(blob)
        for unit in services:
            if unit not in svc_cache:
                svc_cache[unit] = service_start(unit)

        # Validate every hex-shaped candidate; keep only real commits.
        commits = []
        for cand in dict.fromkeys(SHA_RX.findall(blob)):
            ct = commit_time(cand)
            if ct is not None:
                commits.append({
                    "sha": cand,
                    "committed": ct,
                    "committed_human": datetime.fromtimestamp(ct).strftime("%Y-%m-%d %H:%M:%S"),
                    "subject": commit_subject(cand),
                })

        finding = {
            "id": task.get("id"),
            "title": task.get("title"),
            "status": task.get("status"),
            "file": task.get("file"),
            "matched_language": matches,
            "services": [svc_cache[u] for u in services],
            "services_inferred": inferred,
            "commits": commits,
        }

        if not commits:
            # The exact failure mode being fixed — never drop this on the floor.
            finding["verdict"] = "unverifiable"
            finding["reason"] = "no commit SHA in blocker text"
            findings.append(finding)
            continue

        live, pending, unknown = [], [], []
        for c in commits:
            for unit in services:
                svc = svc_cache[unit]
                if not svc.get("running"):
                    unknown.append((c, unit, "service not running"))
                elif c["committed"] < svc["started"]:
                    live.append((c, unit, svc))
                else:
                    pending.append((c, unit, svc))

        if live:
            finding["verdict"] = "stale"
            finding["evidence"] = [
                {
                    "sha": c["sha"],
                    "subject": c["subject"],
                    "committed": c["committed_human"],
                    "unit": u,
                    "started": s["started_human"],
                    "loaded_ago_seconds": s["started"] - c["committed"],
                }
                for c, u, s in live
            ]
            finding["reason"] = (
                f"{len(live)} commit/service pair(s) where the commit predates the "
                "running process — already loaded"
            )
        elif pending:
            finding["verdict"] = "genuine"
            finding["reason"] = "gating commit is newer than every running process — bounce really is pending"
            finding["evidence"] = [
                {
                    "sha": c["sha"],
                    "subject": c["subject"],
                    "committed": c["committed_human"],
                    "unit": u,
                    "started": s["started_human"],
                }
                for c, u, s in pending
            ]
        else:
            finding["verdict"] = "unverifiable"
            finding["reason"] = "; ".join(sorted({f"{u}: {why}" for _, u, why in unknown})) or "no running service to compare against"

        findings.append(finding)
    return findings


# --- output ----------------------------------------------------------------

def report(findings: list, svc_cache: dict) -> None:
    print("stale-bounce-check — gating commit time vs running process start")
    print(f"  ran: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print()

    print("Services (both systemd scopes, start time from ps -o lstart=):")
    for unit in SERVICES:
        svc = svc_cache.get(unit) or service_start(unit)
        svc_cache[unit] = svc
        if not svc.get("running"):
            print(f"  {unit:<24} not running / not loaded in either scope")
            continue
        note = ""
        if svc.get("both_scopes"):
            other = ", ".join(
                f"{i['scope']}:{i['pid']}@{datetime.fromtimestamp(i['started']).strftime('%m-%d %H:%M:%S')}"
                for i in svc["instances"]
            )
            note = f"  [ACTIVE IN BOTH SCOPES — {other}; using oldest]"
        print(f"  {unit:<24} {svc['started_human']}  ({svc['scope']} scope, pid {svc['pid']}){note}")
    print()

    stale = [f for f in findings if f["verdict"] == "stale"]
    unver = [f for f in findings if f["verdict"] == "unverifiable"]
    genuine = [f for f in findings if f["verdict"] == "genuine"]

    print(f"Scanned statuses: {', '.join(SCAN_STATUSES)}")
    print(f"Tasks matching bounce/restart language: {len(findings)}")
    print()

    if stale:
        print(f"STALE — gating commit already live, claim is false ({len(stale)}):")
        for f in stale:
            print(f"  [{f['id']}] ({f['status']}) {f['title']}")
            print(f"      matched: {', '.join(repr(m) for m in f['matched_language'])}")
            if f.get("services_inferred"):
                print("      service not named in task text; assumed the pty supervisors")
            for e in f["evidence"]:
                hrs = e["loaded_ago_seconds"] / 3600.0
                print(f"      {e['sha']} ({e['subject']})")
                print(f"        committed {e['committed']} < {e['unit']} started {e['started']}"
                      f"  → live for {hrs:.1f}h before the current process even began")
            print()
    else:
        print("no stale bounce claims found")
        print()

    if genuine:
        print(f"GENUINE — commit is newer than the running process, bounce really is pending ({len(genuine)}):")
        for f in genuine:
            print(f"  [{f['id']}] ({f['status']}) {f['title']}")
            for e in f.get("evidence", []):
                print(f"      {e['sha']} committed {e['committed']} > {e['unit']} started {e['started']}")
        print()

    if unver:
        print(f"UNVERIFIABLE — matched bounce language, could not be checked ({len(unver)}):")
        for f in unver:
            print(f"  [{f['id']}] ({f['status']}) {f['title']}")
            print(f"      {f['reason']}")
            print(f"      matched: {', '.join(repr(m) for m in f['matched_language'])}")
        print()

    print(f"Summary: {len(stale)} stale, {len(genuine)} genuine, {len(unver)} unverifiable.")
    if stale:
        print("Action: correct or close those rows. The commits are already running.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    try:
        import taskboard  # type: ignore
    except Exception as e:
        print(f"FATAL: cannot import taskboard: {e}", file=sys.stderr)
        return 1

    try:
        tasks = taskboard.list_tasks()
    except Exception as e:
        print(f"FATAL: taskboard.list_tasks failed: {e}", file=sys.stderr)
        return 1

    svc_cache: dict = {}
    try:
        findings = analyze(tasks, svc_cache)
    except Exception as e:
        print(f"FATAL: analysis failed: {e}", file=sys.stderr)
        return 1

    if args.json:
        for unit in SERVICES:
            if unit not in svc_cache:
                svc_cache[unit] = service_start(unit)
        print(json.dumps({
            "ran": datetime.now().isoformat(timespec="seconds"),
            "scanned_statuses": list(SCAN_STATUSES),
            "services": svc_cache,
            "findings": findings,
            "summary": {
                "stale": sum(1 for f in findings if f["verdict"] == "stale"),
                "genuine": sum(1 for f in findings if f["verdict"] == "genuine"),
                "unverifiable": sum(1 for f in findings if f["verdict"] == "unverifiable"),
            },
        }, indent=2))
    else:
        report(findings, svc_cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
