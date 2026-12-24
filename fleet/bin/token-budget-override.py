#!/usr/bin/env python3
"""Set, clear or show one session's token-budget override (state/token-budget-override.json).

Run on the shard's host by the Discord /budget handler (lib/herald/discord_adapter.py); see
lib/token_budget_override.py for the semantics. Prints one human line; exit 0 on success, 2 on bad input.

  token-budget-override.py set --agent amos-crab [--session KEY] --enabled on|off [--millions N]
  token-budget-override.py clear --agent amos-crab [--session KEY]
  token-budget-override.py show --agent amos-crab [--session KEY]
"""
import argparse
import os
import pathlib
import sys

WORKSPACE = pathlib.Path(os.path.abspath(__file__)).parent.parent
sys.path.insert(0, str(WORKSPACE / "lib"))
sys.path.insert(0, str(WORKSPACE / "bin" / "lib"))

import token_budget_override as tbo  # noqa: E402
from sys_session_scope import override_key  # noqa: E402


def _describe(entry):
    if entry is None:
        return "no override"
    if not entry["enabled"]:
        return "hold LIFTED (off)"
    if entry.get("millions"):
        return f"budget {entry['millions']:g}M tokens per 4h"
    return "on, shard budget applies"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    for name in ("set", "clear", "show"):
        p = sub.add_parser(name)
        p.add_argument("--agent", required=True)
        p.add_argument("--session", default=None, help="session_workers key; omit for the shard's primary session")
        if name == "set":
            p.add_argument("--enabled", required=True, choices=("on", "off"))
            p.add_argument("--millions", type=float, default=None)
    a = ap.parse_args(argv)
    key = override_key(a.agent, a.session or None)
    try:
        if a.action == "set":
            tbo.save(key, a.enabled == "on", a.millions)
            print(f"{key}: {_describe(tbo.get(key))}")
        elif a.action == "clear":
            had = tbo.clear(key)
            print(f"{key}: override cleared" if had else f"{key}: no override to clear")
        else:
            print(f"{key}: override: {_describe(tbo.get(key))}")
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
