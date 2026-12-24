#!/usr/bin/env python3
"""
crontab-verify.py — "is the live crontab what we think it is," one command.

Mnemosyne friction-proposals-2026-08-18, SKILL-1. the old `bin/kerberos.sh` (since removed) loaded
`config/crontab.known-good` but only checked a hand-maintained
EXPECTED_CRON_LABELS array against it — a presence test on ~20 named labels,
not a diff. Nobody reads the snapshot as a whole, so every session that
needs the real answer re-derives it and re-derives the hard part too: which
deltas are fine. Seven crontab-comparison friction events across six
sessions in 30 days, one of them burning three consecutive turns hand-writing
an assertion named IDENTICAL_MODULO_KNOWN_PREEXISTING — this script's whole
job, invented on the spot and thrown away at the end of the turn.

A bare `diff` is not the answer: on a real run this classified 4 deltas into
3 different kinds, and only one of the four needed a human. Classification
rules, all mechanical, no semantic guessing about *why* a job changed:

  - blank / whitespace-only lines                        -> noise
  - a comment block containing a "REMOVED <date> per <who>"
    line, gone from live, still in the snapshot            -> correct removal
  - a single job line whose day-of-month AND month are
    both specific (not "*"), and this year's occurrence
    of that date has already passed                        -> expired one-shot
  - everything else                                        -> real drift

Usage:
  crontab-verify.py              exit 0 if only noise/correct-removal/expired
                                  deltas remain, exit 1 and print real drift
                                  otherwise
  crontab-verify.py --explain    print every delta with its classification,
                                  regardless of exit code
  crontab-verify.py --adopt      write the live crontab over the snapshot,
                                  `git add` it, exit 0
  crontab-verify.py --host pi    do any of the above against the PI's crontab
                                  and config/crontab.pi.known-good (read with
                                  plain `crontab -l` when run on the Pi, over
                                  `ssh pi` from the desktop)

With no --host, the host this runs on is detected (Pi hostname from
KARAKOS_PI_HOSTNAME or hosts.json) and its own snapshot is used: the Pi reads
config/crontab.pi.known-good, any other host config/crontab.known-good. A job
line that only moved, or sits among reflowed comments, is classified
"reordered", not drift.

The --host flag exists because TARTARUS (2026-09-05) split one crontab into
two. The runtime moved to the desktop, but the LAN-bound jobs stayed on the
Pi, and `config/crontab.pi.known-good` -- 137 lines of them -- had no
automated verifier at all: this script read the local `crontab -l` and a
hardcoded desktop snapshot path, so running it on the desktop silently
verified the wrong half and nothing ever checked the other. Same
classification rules either way; only the two inputs move.

Exit codes: 0 = clean (or --adopt succeeded), 1 = real drift found,
2 = usage/IO error (e.g. `crontab -l` failed).
"""
from __future__ import annotations

import difflib
import os
import re
import socket
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

# The workspace root, not this file's parent: bin/crontab-verify.py is a link into
# core/bin/, so the resolved parent is core/, which holds neither config/ nor the
# snapshots (a drift report crashed in relative_to, 2026-12-19).
WORKSPACE = _paths.home()
_CODE_ROOT = Path(os.path.abspath(__file__)).parent.parent
SNAPSHOT_PATH = _paths.config_file("crontab.known-good")

sys.path.insert(0, str(_CODE_ROOT / "lib"))
import hosts as _hosts  # noqa: E402

# host -> (ssh alias or None for local, snapshot filename). Matches
# check-cron-heartbeats.py's _SSH_ALIAS so both watchers reach the Pi the
# same way. "local" is the host this script is running on, whichever that is.
HOSTS = {
    "local": (None, "crontab.known-good"),
    "desktop": (None, "crontab.known-good"),
    "pi": ("pi", "crontab.pi.known-good"),
}


def _pi_hostname() -> str:
    env = os.environ.get("KARAKOS_PI_HOSTNAME")
    if env:
        return env
    try:
        return _hosts.hostname("pi")
    except (KeyError, OSError, ValueError):
        return ""


def _self_host() -> str:
    """Which host this process runs on: "pi" or "desktop" (any non-Pi host)."""
    return "pi" if socket.gethostname() == _pi_hostname() else "desktop"


def _resolve_host(host: str) -> str:
    """"local" becomes the concrete host this process runs on; others pass through."""
    return _self_host() if host == "local" else host


def _snapshot_path(host: str) -> Path:
    return _paths.config_file(HOSTS[host][1])


def _display_path(path: Path) -> str:
    """The snapshot path relative to the workspace when it lies inside it, else in full."""
    try:
        return str(path.relative_to(WORKSPACE))
    except ValueError:
        return str(path)

_REMOVED_RE = re.compile(r"REMOVED\s+\d{4}-\d{2}-\d{2}\s+per\s+\S+")
_LABEL_RE = re.compile(r"#\s*(\S+)\s*$")
# Standard 5-field cron line: min hour dom month dow, then the command.
_CRON_LINE_RE = re.compile(
    r"^\s*(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.*)$"
)


def _live_crontab(host: str = "local") -> list[str]:
    host = _resolve_host(host)
    alias = None if host == _self_host() else HOSTS[host][0]
    if host != _self_host() and alias is None:
        print(f"crontab-verify: cannot read the {host} crontab from the "
              f"{_self_host()}; run crontab-verify on the {host}", file=sys.stderr)
        sys.exit(2)
    if alias is None:
        cmd = ["crontab", "-l"]
        timeout = 15
    else:
        # BatchMode so an unreachable host fails fast instead of prompting a
        # cron run for a password it can never answer.
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
               alias, "crontab -l"]
        timeout = 30
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, check=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        print(f"crontab-verify: reading {host} crontab timed out after {timeout}s",
              file=sys.stderr)
        sys.exit(2)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        detail = getattr(e, "stderr", "") or e
        print(f"crontab-verify: could not read live crontab on {host}: {detail}",
              file=sys.stderr)
        sys.exit(2)
    return out.stdout.splitlines()


def _snapshot(host: str = "local") -> list[str]:
    path = _snapshot_path(_resolve_host(host))
    if not path.exists():
        print(f"crontab-verify: no snapshot at {path}", file=sys.stderr)
        sys.exit(2)
    return path.read_text().splitlines()


def _is_blank_block(lines: list[str]) -> bool:
    return all(not ln.strip() for ln in lines)


def _is_comment_only_block(lines: list[str]) -> bool:
    return bool(lines) and all(
        not ln.strip() or ln.strip().startswith("#") for ln in lines
    )


def _is_removed_comment_block(lines: list[str]) -> bool:
    if not lines or not all(ln.strip().startswith("#") or not ln.strip() for ln in lines):
        return False
    return any(_REMOVED_RE.search(ln) for ln in lines)


def _this_years_occurrence(dom: int, month: int) -> date | None:
    today = date.today()
    try:
        d = date(today.year, month, dom)
    except ValueError:
        return None  # e.g. Feb 30 — not a real calendar date, don't guess
    return d


def _is_expired_one_shot(lines: list[str]) -> tuple[bool, str]:
    """A single job line (ignoring blanks) with literal dom+month whose date
    has passed this year. Returns (is_expired, explanation)."""
    job_lines = [ln for ln in lines if ln.strip() and not ln.strip().startswith("#")]
    if len(job_lines) != 1:
        return False, ""
    m = _CRON_LINE_RE.match(job_lines[0])
    if not m:
        return False, ""
    _minute, _hour, dom, month, _dow, _cmd = m.groups()
    if not (dom.isdigit() and month.isdigit()):
        return False, ""
    occ = _this_years_occurrence(int(dom), int(month))
    if occ is None:
        return False, ""
    today = date.today()
    if occ < today:
        return True, f"this year's occurrence ({occ.isoformat()}) already passed"
    return False, ""


def _label(lines: list[str]) -> str:
    for ln in lines:
        m = _LABEL_RE.search(ln)
        if m:
            return m.group(1)
    return "(no label)"


def _job_lines(lines: list[str]) -> list[str]:
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def _job_counts(lines: list[str]) -> Counter:
    return Counter(_job_lines(lines))


def _classify_deltas(snap: list[str], live: list[str],
                     snap_jobs: Counter | None = None, live_jobs: Counter | None = None):
    """Yields (kind, side, lines) for every non-equal opcode block.
    side is 'snapshot-only' (deleted from live) or 'live-only' (added,
    absent from snapshot)."""
    sm = difflib.SequenceMatcher(a=snap, b=live, autojunk=False)
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag in ("delete", "replace") and a1 > a0:
            block = snap[a0:a1]
            yield _reorder_or(_classify_block(block), block, snap_jobs, live_jobs), "snapshot-only", block
        if tag in ("insert", "replace") and b1 > b0:
            block = live[b0:b1]
            yield _reorder_or(_classify_block(block, is_live_only=True), block, snap_jobs, live_jobs), "live-only", block


def _reorder_or(result, block, snap_jobs, live_jobs):
    """A drift block whose every job line occurs equally often on both sides
    only moved (or sits among reflowed comments): not drift."""
    if result[0] != "drift" or snap_jobs is None or live_jobs is None:
        return result
    jobs = _job_lines(block)
    if jobs and all(snap_jobs[j] == live_jobs[j] for j in jobs):
        return "reordered", "job lines unchanged, only moved or re-commented"
    return result


def _classify_block(lines: list[str], is_live_only: bool = False) -> tuple[str, str]:
    if _is_blank_block(lines):
        return "noise", "blank/whitespace-only delta"
    if not is_live_only and _is_removed_comment_block(lines):
        return "correct-removal", "comment block records an intentional deletion"
    if not is_live_only:
        expired, why = _is_expired_one_shot(lines)
        if expired:
            return "expired-one-shot", why
    # A block with no job line in it cannot be an operational difference: cron
    # runs job lines, and a job that vanished shows up as a job-line delta on
    # the snapshot side regardless of what comments moved around it. Without
    # this, --host pi could never come back clean -- crontab.pi.known-good
    # carries a deliberate 25-line HOST SCOPE header and a corrected note that
    # the live crontab does not and should not have, so every run reported
    # three REAL DRIFT blocks and an always-red verifier is an ignored one.
    # correct-removal above stays as the more specific label for the marked case.
    if _is_comment_only_block(lines):
        return "comment-only", "comments/blank lines only — documentation, no job line"
    return "drift", "new/changed content with no matching classification rule"


def cmd_verify(explain: bool, host: str = "local") -> int:
    host = _resolve_host(host)
    snap, live = _snapshot(host), _live_crontab(host)
    deltas = list(_classify_deltas(snap, live, _job_counts(snap), _job_counts(live)))
    real_drift = [d for d in deltas if d[0][0] == "drift"]

    if explain or real_drift:
        if not deltas:
            print("crontab-verify: identical, nothing to explain.")
        for (kind, why), side, lines in deltas:
            label = _label(lines)
            tag = {
                "noise": "noise",
                "correct-removal": "correct removal",
                "expired-one-shot": "expired one-shot",
                "comment-only": "comment-only",
                "reordered": "reordered",
                "drift": "REAL DRIFT",
            }[kind]
            print(f"[{tag}] {side} — {label} — {why}")
            if explain or kind == "drift":
                for ln in lines:
                    print(f"    {ln}")

    if real_drift:
        print(
            f"\ncrontab-verify[{host}]: {len(real_drift)} real drift delta(s) — "
            f"the {host} live crontab and {_display_path(_snapshot_path(host))} "
            "disagree and it isn't a classified case above. Resolve by hand, "
            f"then `crontab-verify.py --host {host} --adopt` once the snapshot "
            "should match.",
            file=sys.stderr,
        )
        return 1

    if not explain:
        noise_n = sum(1 for (k, _), *_ in deltas if k != "drift")
        print(
            f"crontab-verify[{host}]: clean ({noise_n} accounted-for delta(s): "
            "noise/correct-removal/expired-one-shot/comment-only/reordered)."
        )
    return 0


def cmd_adopt(host: str = "local") -> int:
    host = _resolve_host(host)
    live = _live_crontab(host)
    path = _snapshot_path(host)
    path.write_text("\n".join(live) + "\n")
    try:
        subprocess.run(
            ["git", "-C", str(WORKSPACE), "add", str(path)],
            check=True, capture_output=True, text=True,
        )
    except subprocess.CalledProcessError as e:
        print(f"crontab-verify: wrote snapshot but git add failed: {e.stderr}", file=sys.stderr)
        return 2
    print(f"crontab-verify: adopted {host} crontab into {path} and staged it.")
    return 0


def _parse_host(args: list[str]) -> str:
    """--host <name> or --host=<name>. An unknown host is a usage error, not a
    silent fallback to local -- a typo'd host that quietly verified the desktop
    would reproduce exactly the blind spot --host exists to close."""
    host = "local"
    for i, a in enumerate(args):
        if a == "--host":
            if i + 1 >= len(args):
                print("crontab-verify: --host needs a value", file=sys.stderr)
                sys.exit(2)
            host = args[i + 1]
        elif a.startswith("--host="):
            host = a.split("=", 1)[1]
    if host not in HOSTS:
        print(f"crontab-verify: unknown host {host!r} (known: "
              f"{', '.join(sorted(HOSTS))})", file=sys.stderr)
        sys.exit(2)
    return host


def main() -> int:
    args = sys.argv[1:]
    host = _parse_host(args)
    if "--adopt" in args:
        return cmd_adopt(host)
    return cmd_verify(explain="--explain" in args, host=host)


if __name__ == "__main__":
    sys.exit(main())
