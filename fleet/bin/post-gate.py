#!/usr/bin/env python3
"""post-gate.py -- CLI for the outbound Discord post filter (lib/post_gate.py).

    post-gate.py --site bin.foo --channel 123 --kind alert --file /path/body.md
    post-gate.py --site bin.foo --channel 123 --kind report --stdin

Exit 0 = send. Exit 10 = suppressed (enforce mode only). Anything that goes
wrong inside the gate (bad arguments included) exits 0: the gate fails open.
The message body comes from --file or --stdin, never argv (CLAUDE.md
"Prose never goes in argv").

    post-gate.py --selftest   hermetic negative control (verify-gates.sh)
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

WORKSPACE = Path(os.path.abspath(__file__)).parent.parent
SUPPRESSED = 10


def main() -> int:
    try:
        ap = argparse.ArgumentParser()
        ap.add_argument("--site", required=True)
        ap.add_argument("--channel", default="")
        ap.add_argument("--kind", default=None)
        ap.add_argument("--origin", default=None)
        ap.add_argument("--principal-asked", action="store_true")
        g = ap.add_mutually_exclusive_group()
        g.add_argument("--file")
        g.add_argument("--stdin", action="store_true")
        args = ap.parse_args()
        text = ""
        if args.file:
            text = Path(args.file).read_text(encoding="utf-8", errors="replace")
        elif args.stdin:
            text = sys.stdin.read()
        sys.path.insert(0, str(WORKSPACE))
        from lib.post_gate import allow
        ok = allow(args.site, args.channel, text, kind=args.kind,
                   origin=args.origin, principal_asked=args.principal_asked)
        return 0 if ok else SUPPRESSED
    except BaseException:
        return 0


def selftest() -> int:
    """Negative control: in enforce mode a post matching a `never` rule must exit 10 through the REAL CLI, while a
    clean post, a reply-origin post, a principal-asked post and an outage pass; shadow mode suppresses nothing; a
    corrupt policy fails open. Temp policy/log/state, no network, no Discord."""
    import json
    failures: list[str] = []
    with tempfile.TemporaryDirectory() as d:
        dp = Path(d)
        pol = dp / "policy.yaml"
        env = dict(os.environ, POST_POLICY_PATH=str(pol), POST_POLICY_LOG=str(dp / "log.jsonl"),
                   POST_POLICY_STATE=str(dp / "counts.json"))
        env.pop("POST_KIND", None)
        env.pop("POST_ORIGIN", None)

        def run(body: str, *extra: str) -> int:
            return subprocess.run([sys.executable, str(Path(os.path.abspath(__file__))), "--site", "selftest.site",
                                   "--channel", "1", "--stdin", *extra], input=body, text=True, env=env,
                                  capture_output=True, timeout=60).returncode

        def policy(mode: str) -> None:
            pol.write_text(json.dumps({"mode": mode, "never": [
                {"id": "st-never", "pattern": "SELFTEST-NOISE", "reason": "selftest"}]}))

        def expect(label: str, got: int, want: int) -> None:
            if got != want:
                failures.append(f"{label}: exit {got}, wanted {want}")

        policy("enforce")
        expect("bad post in enforce mode must be suppressed", run("hello SELFTEST-NOISE"), SUPPRESSED)
        expect("clean post must send", run("a perfectly normal message"), 0)
        expect("reply origin bypasses the rules", run("hello SELFTEST-NOISE", "--origin", "reply"), 0)
        expect("principal-asked bypasses the rules", run("hello SELFTEST-NOISE", "--principal-asked"), 0)
        expect("outage bypasses the rules", run("hello SELFTEST-NOISE", "--kind", "outage"), 0)
        policy("shadow")
        expect("shadow mode must not suppress", run("hello SELFTEST-NOISE"), 0)
        pol.write_text("{not: valid: yaml: [")
        expect("unreadable policy must fail open", run("hello SELFTEST-NOISE"), 0)
    for f in failures:
        print(f"post-gate selftest FAIL: {f}", file=sys.stderr)
    if not failures:
        print("post-gate selftest ok: suppresses bad in enforce, passes good/reply/outage/shadow, fails open")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--selftest":
        sys.exit(selftest())
    sys.exit(main())
