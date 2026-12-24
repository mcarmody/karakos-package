#!/usr/bin/env python3
"""agy-hooks-install.py — install the karakos-guards entry into agy's hooks.json.

Usage: agy-hooks-install.py [--config-dir DIR] [--check | --uninstall | --dry-run]
Default action merges the entry into DIR/hooks.json (default ~/.gemini/config), keeping every
other top-level key, with an atomic write. --check exits 1 when the entry is missing or differs.
The file is per host (desktop and Pi). Docs: docs/agy-fallback.md, "Guards under agy".
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[1] / "lib"))

import paths  # noqa: E402

KEY = "karakos-guards"


def entry(ws: str) -> dict:
    def cmd(event: str) -> str:
        return f"python3 {ws}/bin/agy-hook-shim.py {event}"

    return {
        "SessionStart": [{"type": "command", "command": cmd("SessionStart"), "timeout": 30}],
        "PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": cmd("PreToolUse"), "timeout": 60}]}],
        "PreInvocation": [{"type": "command", "command": cmd("PreInvocation"), "timeout": 30}],
        "Stop": [{"type": "command", "command": cmd("Stop"), "timeout": 90}],
    }


def load(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        sys.exit(f"agy-hooks-install: cannot read {path}: {e}")
    if not isinstance(data, dict):
        sys.exit(f"agy-hooks-install: {path} is not a JSON object")
    return data


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install the karakos-guards entry into agy's hooks.json.")
    ap.add_argument("--config-dir", default=str(Path.home() / ".gemini" / "config"))
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 1 when the entry is missing or differs")
    mode.add_argument("--uninstall", action="store_true", help="remove only the karakos-guards key")
    ap.add_argument("--dry-run", action="store_true", help="print the file that would be written, write nothing")
    args = ap.parse_args(argv)

    path = Path(args.config_dir).expanduser() / "hooks.json"
    data = load(path)
    want = entry(str(paths.home()))

    if args.check:
        have = data.get(KEY)
        if have is None:
            print(f"missing: {KEY} not in {path}")
            return 1
        if have != want:
            for ev in sorted(set(have) | set(want)):
                if have.get(ev) != want.get(ev):
                    print(f"differs: {ev}\n  have: {json.dumps(have.get(ev))}\n  want: {json.dumps(want.get(ev))}")
            return 1
        print(f"ok: {KEY} in {path}")
        return 0

    if args.uninstall:
        if KEY not in data:
            print(f"nothing to remove: {KEY} not in {path}")
            return 0
        del data[KEY]
        if args.dry_run:
            print(json.dumps(data, indent=2))
            return 0
        write_atomic(path, data)
        print(f"removed {KEY} from {path}")
        return 0

    data[KEY] = want
    if args.dry_run:
        print(json.dumps(data, indent=2))
        return 0
    write_atomic(path, data)
    print(f"installed {KEY} in {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
