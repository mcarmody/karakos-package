#!/usr/bin/env python3
"""Turn the memory review of finished turns on or off for one session, one agent or this host.

Run on the host that runs the session; the Discord /memory command does that. lib/memory_capture.py holds
the key order and the defaults. Takes effect at the session's next finished turn, with no restart.

  memory-capture.py on|off|clear --agent amos-crab [--session CHANNEL_ID | --all]
  memory-capture.py on|off|clear --session-id SESSION_ID
  memory-capture.py on|off|clear --host
  memory-capture.py status [--agent A [--session CHANNEL_ID] | --session-id ID]
"""
import argparse
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(os.path.abspath(__file__)).parent.parent / "lib"))
import memory_capture as mc  # noqa: E402
from sys_session_scope import override_key  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("on", "off", "clear", "status"))
    ap.add_argument("--agent")
    ap.add_argument("--session", help="channel id of a channel session; omit for the primary session")
    ap.add_argument("--all", action="store_true", help="every session of --agent")
    ap.add_argument("--session-id", help="one session by its id, whatever started it")
    ap.add_argument("--host", action="store_true", help="every session on this computer")
    a = ap.parse_args(argv)
    if sum(map(bool, (a.agent, a.session_id, a.host))) > 1 or ((a.session or a.all) and not a.agent) \
            or (a.session and a.all):
        ap.error("give one of --agent, --session-id or --host; --session or --all goes with --agent")
    if a.action == "status":
        if a.agent or a.session_id:
            on, why = mc.is_enabled(a.session_id or "", a.agent, a.session)
            print(f"memory review {'on' if on else 'off'} ({'default' if why == 'default' else 'set by ' + why})")
            return 0
        for k, e in sorted(mc.load_switches().items()):
            print(f"{k}: {'on' if isinstance(e, dict) and e.get('enabled') else 'off'}")
        print("default: on for every agent; off for builds and scripts")
        return 0
    if a.session_id:
        key = f"id:{a.session_id}"
    elif a.agent:
        key = f"{a.agent}::*" if a.all else override_key(a.agent, a.session or None)
    elif a.host:
        key = "*"
    else:
        ap.error("say which session: --agent, --session-id or --host")
    mc.set_switch(key, {"on": True, "off": False, "clear": None}[a.action])
    print(f"{key}: memory review {'back to the default' if a.action == 'clear' else a.action}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
