#!/usr/bin/env python3
"""lkgc-validate.py — run the last-known-good-config validators on demand.

The same validators bin/file-monitor.py runs before it promotes a
``*.known-good.candidate`` over its ``*.known-good`` file (bin/lib/lkgc.py),
callable from a shell so the logic is testable without the watcher.

    bin/lkgc-validate.py                       # every config/*.known-good*
    bin/lkgc-validate.py config/crontab.known-good.candidate
    bin/lkgc-validate.py --type crontab /tmp/proposed-crontab
    bin/lkgc-validate.py --promote config/crontab.known-good.candidate

Exit 0 when every file passes, 1 when any fails, 2 on usage error.
--promote applies the watcher's validate-then-swap to each candidate given
(and logs a rejection to data/config-rejections.jsonl on fail), for when
the monitor is down or you want the swap now rather than after its 5s
debounce. Without --promote nothing is written anywhere.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(WORKSPACE / "bin" / "lib"))

import lkgc  # noqa: E402


def default_targets() -> list[Path]:
    cfg = _paths.config()
    return sorted(
        p for p in cfg.iterdir()
        if p.is_file() and lkgc.classify(p) is not None
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*", type=Path,
                    help="files to validate (default: config/*.known-good*)")
    ap.add_argument("--type", choices=sorted(lkgc.VALIDATORS),
                    help="force a validator instead of inferring from the name")
    ap.add_argument("--promote", action="store_true",
                    help="for candidates: validate-then-swap, exactly as the watcher does")
    ap.add_argument("--json", action="store_true", help="one JSON object per file")
    args = ap.parse_args(argv)

    paths = args.paths or default_targets()
    if not paths:
        print("nothing to validate", file=sys.stderr)
        return 2

    failed = 0
    for path in paths:
        if not path.exists():
            print(f"FAIL {path}: no such file")
            failed += 1
            continue
        cls = lkgc.classify(path)
        target = cls[1] if cls else path
        if args.promote:
            if not cls or cls[0] != "candidate":
                print(f"SKIP {path}: --promote only applies to *.known-good*.candidate files")
                continue
            out = lkgc.promote(path, target)
            ok = out.action == "promoted"
            rec = {"path": str(path), "target": str(target), "validator": out.validator,
                   "action": out.action, "error": out.error}
        else:
            res = lkgc.validate(path, kind=args.type, target=target)
            ok = res.ok
            rec = {"path": str(path), "target": str(target), "validator": res.validator,
                   "action": "pass" if ok else "fail", "error": res.error}
        if not ok:
            failed += 1
        if args.json:
            print(json.dumps(rec))
        elif ok:
            print(f"PASS {path} [{rec['validator']}]" +
                  (f" -> {target.name}" if rec["action"] == "promoted" else ""))
        else:
            print(f"FAIL {path} [{rec['validator']}]: {rec['error']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
