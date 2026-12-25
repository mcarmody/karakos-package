#!/usr/bin/env python3
"""Append one line to the heartbeat ledger, refusing continuing/parked/idle runs that skipped find-work sources.

A continuing, parked or idle line claims every find-work source was checked (HEARTBEAT.md:
"Writing `continuing` or `idle` without having read every source this run is a false line").
This script makes that claim checkable: each of the eight sources must be named with --read, or
with --unreadable <name>=<reason>. Free text that says a source was "not re-read" / "not checked"
is refused for parked/idle. For continuing, only text that names a find-work source in the same
clause as "not read" is refused (NIENNA b273c572, 13c701d9), since continuing lines often say a
CI run or a pull was "not re-checked". A line whose did text starts "correction to the" is never
gated: a correction must always be writable.

The time field comes from the clock. Omit --time (or the stdin "time" key) and the line is stamped
with Pacific now as "HH:MM PST". A --time holding an HH:MM more than MAX_DRIFT_MIN minutes from the
clock is refused; on a correction line it is restamped from the clock instead, so a correction is
still always written (NIENNA e00f20a8: a hand-picked stamp earlier than the write; the 2026-12-06
20:36 line was written at 20:24). HEARTBEAT_LEDGER_NOW (HH:MM) overrides the clock for tests.

Line format: <time> | <source> | <did> | <status> | <ref>

The did text is prose, and prose never goes in argv (CLAUDE.md). Pass it with --did-file PATH
(`-` reads stdin, so a quoted heredoc works), or inside the --stdin JSON. A --did longer than
DID_ARGV_MAX_WORDS words is refused (NIENNA flagged `--did "$(cat $f)"` four times 2026-12-12
to 12-14, once one call after the same agent had used --stdin); a few words still pass.

Exit codes: 0 appended, 2 refused (nothing written).
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

SOURCES = ["commitments", "asks", "mazarbul", "signals", "taskboard", "games", "inbox", "prs"]
STATUSES = ["done", "continuing", "parked", "idle"]
GATED = {"continuing", "parked", "idle"}
DID_ARGV_MAX_WORDS = 12
NOT_READ_RE = re.compile(r"not re-?read|not checked|not re-?listed|not read", re.IGNORECASE)
# A find-work source named in the same clause (no . ; | between) as a not-read phrase.
_SRC = (r"(?<![\w-])(?:taskboard|inbox|mazarbul|games?|system[- ]signals|signals|#admin|#kitchen|"
        r"#home|#bellboard|commitments|build_queue|review-stale|prs(?!\s*#?\d)|asks)(?!\w)")
_NOT = r"not (?:re-?read|read|checked|re-?listed)"
SKIPPED_SOURCE_RE = re.compile(
    rf"{_SRC}[^.;|]{{0,120}}?\b{_NOT}\b|\b{_NOT}(?: this run)?:\s*[^.;|]{{0,40}}?{_SRC}",
    re.IGNORECASE,
)
CORRECTION_RE = re.compile(r"^\s*correction to the\b", re.IGNORECASE)
DEFAULT_LEDGER = _paths.state() / "heartbeat" / "ledger.md"
FIELDS = ["time", "source", "did", "status", "ref"]
MAX_DRIFT_MIN = 5
HHMM_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)(?!\d)")
PACIFIC = ZoneInfo("America/Los_Angeles")


def clock_now():
    """Return (minutes since midnight, 'HH:MM TZ') for Pacific now, or the HEARTBEAT_LEDGER_NOW override."""
    override = os.environ.get("HEARTBEAT_LEDGER_NOW")
    if override:
        m = HHMM_RE.search(override)
        if m:
            h, mi = int(m.group(1)), int(m.group(2))
            return h * 60 + mi, f"{h:02d}:{mi:02d} PST"
    now = datetime.now(PACIFIC)
    return now.hour * 60 + now.minute, now.strftime("%H:%M %Z")


def stamp_time(fields):
    """Fill or check the time field against the clock. Return a refusal message, or None."""
    now_min, now_str = clock_now()
    given = fields.get("time")
    if not given or not given.strip():
        fields["time"] = now_str
        return None
    m = HHMM_RE.search(given)
    if not m:
        return None
    drift = abs(int(m.group(1)) * 60 + int(m.group(2)) - now_min)
    drift = min(drift, 1440 - drift)
    if drift <= MAX_DRIFT_MIN:
        return None
    if CORRECTION_RE.search(fields.get("did") or ""):
        fields["time"] = now_str
        return None
    return (f"time '{given}' is {drift} min from the clock ({now_str}); omit --time to stamp it "
            "from the clock, or pass the time you are writing the line")


def refuse(msg):
    print(f"heartbeat-ledger-append: refused: {msg}", file=sys.stderr)
    return 2


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--time", default=None)
    p.add_argument("--source", default=None)
    p.add_argument("--did", default=None, help=f"a few words only (at most {DID_ARGV_MAX_WORDS}); prose goes in --did-file")
    p.add_argument("--did-file", default=None, metavar="PATH", help="read the did text from PATH ('-' for stdin)")
    p.add_argument("--status", default=None, choices=STATUSES)
    p.add_argument("--ref", default=None)
    p.add_argument("--read", action="append", default=[], choices=SOURCES, metavar="NAME")
    p.add_argument("--unreadable", action="append", default=[], metavar="NAME=REASON")
    p.add_argument("--stdin", action="store_true", help="read a JSON object from stdin instead of argv")
    p.add_argument("--ledger", default=None, help="ledger path (default: <workspace>/state/heartbeat/ledger.md)")
    return p.parse_args(argv)


def from_stdin(args):
    """Return (fields, read, unreadable) from a JSON object on stdin, or raise ValueError."""
    if any([args.time, args.source, args.did, args.did_file, args.status, args.ref, args.read, args.unreadable]):
        raise ValueError("--stdin cannot be combined with field flags")
    data = json.loads(sys.stdin.read())
    if not isinstance(data, dict):
        raise ValueError("stdin must be a JSON object")
    fields = {k: data.get(k) for k in FIELDS}
    if fields["time"] is None:
        fields["time"] = ""
    for k in ("time", "source", "did"):
        if not isinstance(fields[k], str):
            raise ValueError(f"stdin key '{k}' must be a string")
    if fields["status"] not in STATUSES:
        raise ValueError(f"stdin key 'status' must be one of {', '.join(STATUSES)}")
    if fields["ref"] is None:
        fields["ref"] = ""
    if not isinstance(fields["ref"], str):
        raise ValueError("stdin key 'ref' must be a string")
    read = data.get("read") or []
    if not isinstance(read, list) or not all(isinstance(x, str) for x in read):
        raise ValueError("stdin key 'read' must be a list of strings")
    unreadable = data.get("unreadable") or {}
    if not isinstance(unreadable, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in unreadable.items()
    ):
        raise ValueError("stdin key 'unreadable' must be an object of name -> reason strings")
    return fields, read, unreadable


def did_text(args):
    """Return the did text from --did or --did-file, or raise ValueError."""
    if args.did is not None and args.did_file is not None:
        raise ValueError("give --did or --did-file, not both")
    if args.did_file is not None:
        if args.did_file == "-":
            return sys.stdin.read().strip()
        try:
            return Path(args.did_file).read_text(encoding="utf-8").strip()
        except OSError as e:
            raise ValueError(f"--did-file {args.did_file}: {e.strerror or e}")
    if args.did is not None and len(args.did.split()) > DID_ARGV_MAX_WORDS:
        raise ValueError(
            f"--did holds {len(args.did.split())} words; prose never goes in argv. Pass it with "
            "--did-file - and a quoted heredoc (<<'EOF'), or --did-file PATH; "
            "`--did \"$(cat f)\"` is still argv")
    return args.did


def from_argv(args):
    args.did = did_text(args)
    missing = [k for k in ("source", "did", "status") if not getattr(args, k)]
    if missing:
        raise ValueError("missing required: " + ", ".join("--" + m for m in missing))
    fields = {"time": args.time or "", "source": args.source, "did": args.did,
              "status": args.status, "ref": args.ref or ""}
    unreadable = {}
    for item in args.unreadable:
        name, sep, reason = item.partition("=")
        if not sep:
            raise ValueError(f"--unreadable needs NAME=REASON, got '{item}'")
        unreadable[name.strip()] = reason
    return fields, args.read, unreadable


def check(fields, read, unreadable):
    """Return a refusal message, or None if the line may be written."""
    for name in read:
        if name not in SOURCES:
            return f"unknown source '{name}' (valid: {', '.join(SOURCES)})"
    for name, reason in unreadable.items():
        if name not in SOURCES:
            return f"unknown source '{name}' in --unreadable (valid: {', '.join(SOURCES)})"
        if not reason.strip():
            return f"--unreadable {name} has an empty reason"
    if not fields["time"].strip() or not fields["source"].strip() or not fields["did"].strip():
        return "time, source and did must be non-empty"
    if fields["status"] in GATED and not CORRECTION_RE.search(fields["did"]):
        covered = set(read) | set(unreadable)
        missing = [s for s in SOURCES if s not in covered]
        if missing:
            return (f"status '{fields['status']}' needs all eight sources read or marked unreadable "
                    f"with a reason; missing: {', '.join(missing)}")
        text_re = SKIPPED_SOURCE_RE if fields["status"] == "continuing" else NOT_READ_RE
        if text_re.search(fields["did"]):
            return (f"status '{fields['status']}' with a did text that says a source was not read "
                    "or not checked; read it this run or mark it unreadable with a reason")
    return None


def format_line(fields):
    parts = [fields[k] for k in FIELDS]
    parts = [" ".join(p.splitlines()) for p in parts]
    return f"{parts[0]} | {parts[1]} | {parts[2]} | {parts[3]} | {parts[4]}"


def main(argv=None):
    args = parse_args(argv)
    try:
        if args.stdin:
            fields, read, unreadable = from_stdin(args)
        else:
            fields, read, unreadable = from_argv(args)
    except (ValueError, json.JSONDecodeError) as e:
        return refuse(str(e))

    msg = stamp_time(fields) or check(fields, read, unreadable)
    if msg:
        return refuse(msg)

    line = format_line(fields)
    ledger = Path(args.ledger) if args.ledger else DEFAULT_LEDGER
    ledger.parent.mkdir(parents=True, exist_ok=True)
    prefix = ""
    if ledger.exists() and ledger.stat().st_size > 0:
        with ledger.open("rb") as fh:
            fh.seek(-1, 2)
            if fh.read(1) != b"\n":
                prefix = "\n"
    with ledger.open("a", encoding="utf-8") as fh:
        fh.write(prefix + line + "\n")
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
