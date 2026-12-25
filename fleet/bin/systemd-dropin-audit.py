#!/usr/bin/env python3
"""bin/systemd-dropin-audit.py: list live systemd drop-ins the repo never mentions.

A drop-in (`<unit>.service.d/<name>.conf`) changes what a unit really runs, but
nothing in the repo shows it, so a host-only drop-in can silently change what a unit
in config/ appears to do. This script makes such overrides visible.

It scans /etc/systemd/system/*.d and ~/.config/systemd/user/*.d on this host, or
on another host with --host <ssh-name>, and reports each drop-in whose
`<unit>.d/<name>.conf` string appears nowhere under the searched repo dirs.

It prints PATHS ONLY, never file contents: drop-ins can hold keys.
Exit 0 when every drop-in is recorded,
1 when any is not, 2 on a scan error.

  bin/systemd-dropin-audit.py              # this host
  bin/systemd-dropin-audit.py --host pi    # the Pi, over ssh
  bin/systemd-dropin-audit.py --all        # also list the recorded ones
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))
import paths as _paths  # noqa: E402

SEARCH_DIRS = ("config", "docs", "bin", "specs", "services", "skills", "projects/pty-supervisor", "core/services")

# Prints one path per line; `ls` of directories only, never `cat`.
LIST_SCRIPT = r'''for d in /etc/systemd/system/*.d "$HOME"/.config/systemd/user/*.d; do
  [ -d "$d" ] || continue
  for f in "$d"/*.conf; do [ -f "$f" ] && printf '%s\n' "$f"; done
done; exit 0'''

# Drop-ins every unit gets from bin/apply-restart-backoff.sh; that script records them.
GENERATED = {"restart-backoff.conf"}


def list_dropins(host: str | None) -> list[str]:
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, LIST_SCRIPT] if host \
        else ["bash", "-c", LIST_SCRIPT]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"scan failed rc={r.returncode}: {(r.stderr or '').strip()[-200:]}")
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def key_of(path: str) -> str:
    """'/etc/systemd/system/x.service.d/a.conf' -> 'x.service.d/a.conf'."""
    p = Path(path)
    return f"{p.parent.name}/{p.name}"


def recorded_keys(keys: list[str], root: Path) -> set[str]:
    """The subset of keys whose literal text appears in a searched repo dir."""
    dirs = [str(root / d) for d in SEARCH_DIRS if (root / d).exists()]
    found: set[str] = set()
    for k in keys:
        r = subprocess.run(["rg", "-L", "-l", "-F", "-m1", "--no-messages", k, *dirs],
                           capture_output=True, text=True, timeout=120)
        # rc 2 still prints matches: -L meets unreadable or looping links in this tree.
        if r.stdout.strip():
            found.add(k)
    return found


def audit(paths: list[str], root: Path) -> tuple[list[str], list[str]]:
    """(recorded, unrecorded) lists of drop-in paths, generated ones skipped."""
    wanted = [p for p in paths if Path(p).name not in GENERATED]
    known = recorded_keys(sorted({key_of(p) for p in wanted}), root)
    rec = [p for p in wanted if key_of(p) in known]
    unrec = [p for p in wanted if key_of(p) not in known]
    return rec, unrec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default=None, help="ssh host name to scan (default: this host)")
    ap.add_argument("--all", action="store_true", help="also list drop-ins the repo records")
    args = ap.parse_args(argv)
    try:
        found = list_dropins(args.host)
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as e:
        print(f"systemd-dropin-audit: {e}", file=sys.stderr)
        return 2
    rec, unrec = audit(found, _paths.home())
    where = args.host or "this host"
    print(f"{where}: {len(found)} drop-ins, {len(unrec)} not mentioned in the repo")
    for p in unrec:
        print(f"  UNRECORDED {p}")
    if args.all:
        for p in rec:
            print(f"  recorded   {p}")
    return 1 if unrec else 0


if __name__ == "__main__":
    sys.exit(main())
