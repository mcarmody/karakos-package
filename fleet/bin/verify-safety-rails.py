#!/usr/bin/env python3
"""Negative controls for the PreToolUse safety rails in ~/.claude/settings.json.

Mnemosyne's generalisation, and it is the right one: a gate ships with a
negative control or it is not a gate. A rail that blocks everything looks
identical to a working rail until the day it blocks a commit message; a rail
that blocks nothing looks identical to a quiet system until the day it was
supposed to catch something.

Each case is fed as a real PreToolUse payload through the exact command string
installed in settings.json, so this exercises the JSON/shell/jq/regex escaping
as deployed rather than a reconstruction of it. Non-empty stdout from a hook is
a deny.

The kill-rail cases assemble the flag pair at runtime so this file does not trip
the very rail it tests — writing it out literally is what cost a commit on
2026-08-05, back when the pattern matched the flag pair anywhere in the line
instead of in command position.

Usage: bin/verify-safety-rails.py [--verbose]
Exit 0 = every rail behaves. Exit 1 = a rail is over- or under-blocking.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

SETTINGS = os.path.expanduser("~/.claude/settings.json")

K = "p" + "kill"
FF = "-" + "f"

# (rail id, substring that identifies its hook command, cases[, tool_input key])
# case = (label, "BLOCK"|"allow", value)
#
# The key defaults to "command" because every rail was a Bash rail until
# 2026-08-13. The file:// rail matches an MCP tool and reads `.tool_input.url`,
# so a suite hard-wired to "command" would feed it {"command": "file:///x"},
# find no `url`, get "allow" for every case, and report a working rail as
# broken — or worse, report a broken one as working.
RAILS = [
    (
        "full-command-match kill",
        # Was K ("pkill") until 2026-09-02, when this rail and the prisma one
        # below were folded from two inline jq PreToolUse hooks into one
        # Python hook (bash_safety_rails.py), to cut fork count under load
        # (Mnemosyne friction-proposals-2026-09-02 P-2, item 3). The marker
        # matches against the hook COMMAND STRING in settings.json, not its
        # behavior — with both rails now implemented by the same file, both
        # markers must name that file, and both resolve to the same `cmd`.
        "bash_safety_rails.py",
        [
            ("bare command", "BLOCK", f"{K} {FF} foo"),
            ("after &&", "BLOCK", f"ps aux && {K} {FF} foo"),
            ("after ;", "BLOCK", f"x; {K} -af foo"),
            ("pipeline", "BLOCK", f"true | {K} {FF} foo"),
            ("subshell", "BLOCK", f"({K} {FF} foo)"),
            ("command substitution", "BLOCK", f"x=$({K} {FF} foo)"),
            ("bash -c payload", "BLOCK", f'bash -c "{K} {FF} foo"'),
            ("sh -c payload", "BLOCK", f"sh -c '{K} -9 {FF} foo'"),
            # An option that takes its own argument must not break the flag walk.
            ("option argument between", "BLOCK", f"{K} -u alice {FF} foo"),
            ("flag after the pattern", "BLOCK", f"{K} foo {FF}"),
            # Negative controls: prose naming the flag pair is not an invocation.
            ("commit message prose", "allow",
             f'git commit -m "explains that {K} {FF} is dangerous"'),
            # Markdown inline code opens with a backtick, which is why a backtick
            # is not a leading anchor; "(" still catches $( ).
            ("markdown code span", "allow",
             f'git commit -m "note that `{K} -u alice {FF} x` was never blocked"'),
            ("heredoc prose line", "allow",
             f"git commit -F- <<EOF\nrail note: {K} {FF} matches the full command line\nEOF"),
            ("echoed prose", "allow", f"echo {K} {FF}"),
            # The gap this suite had until 2026-08-06. The quote branch of the
            # pattern treated ANY opening quote as command position, so the flag
            # pair inside an ordinary quoted ARGUMENT read as an invocation. Eight
            # rail blocks in one window, four of them wrong — and one of those was
            # a call to safe-pkill.sh, the wrapper the rail's own message tells you
            # to use. The cases above all put prose after a quote-plus-other-words;
            # none put the flag pair immediately after the opening quote, which is
            # exactly where the false positive lived.
            ("flag pair as a grep pattern", "allow", f"grep '{K} {FF}' bin/*.sh"),
            ("flag pair as an echo argument", "allow", f"echo '{K} {FF}'"),
            ("flag pair as a jq argument", "allow",
             f"jq --arg c '{K} {FF}' -n '$c'"),
            ("flag pair as an rg pattern", "allow", f'rg "{K} {FF}" --type sh'),
            ("quoted argument to the safe wrapper", "allow",
             f'bin/safe-{K}.sh "http.server"'),
            ("no full-match flag", "allow", f"{K} foo"),
            ("dashed process name, no flag", "allow", f"{K} some-daemon"),
            ("safe wrapper", "allow", f"bin/safe-{K}.sh foo"),
            ("sibling tool", "allow", f"pgrep {FF} foo"),
            ("unrelated command", "allow", "git status --porcelain"),
        ],
    ),
    (
        "prisma data loss",
        "bash_safety_rails.py",
        [
            ("push with the flag", "BLOCK",
             "npx prisma db push --accept-data-loss"),
            ("flag reordered", "BLOCK",
             "npx prisma db push --accept-data-loss --skip-generate"),
            # Negative controls: neither half alone is the dangerous thing.
            ("prisma without the flag", "allow", "npx prisma db push"),
            ("flag without prisma", "allow", "echo --accept-data-loss"),
            ("unrelated command", "allow", "git status --porcelain"),
        ],
    ),
    (
        # 2026-08-13, friction-proposals M-2(a). Playwright refuses file://
        # ("Access to \"file:\" URL is blocked"), six times over 18 days, and
        # the MCP server's own error text was not enough to stop the seventh.
        # This rail's message names skills/ui-preview/scripts/ui-preview.sh —
        # the same design as the kill rail, whose second attempt is usually
        # right because the replacement is in the body.
        "playwright file:// URL",
        "ui-preview.sh serve",
        [
            ("file:// path", "BLOCK", "file://" + os.path.expanduser("~/x.html")),
            ("uppercase scheme", "BLOCK", "FILE:///tmp/a.html"),
            ("bare file: no slashes", "BLOCK", "file:relative.html"),
            # Negative controls. The served URL is the whole point of the rail:
            # if the replacement it recommends is itself blocked, the loop has
            # no exit — which is the failure mode the kill rail shipped with on
            # 2026-08-06 and the reason this suite exists.
            ("the http URL ui-preview.sh hands back", "allow",
             "http://127.0.0.1:8931/index.html"),
            ("https", "allow", "https://example.org"),
            ("the word file inside an http path", "allow",
             "http://127.0.0.1:8931/file:blah/report.html"),
            ("a query string mentioning file:", "allow",
             "http://localhost:3100/?src=file:///tmp/a.html"),
            ("localhost with a port", "allow", "http://localhost:5173/"),
            ("about:blank", "allow", "about:blank"),
        ],
        "url",
    ),
]


def load_hooks():
    with open(SETTINGS) as fh:
        settings = json.load(fh)
    out = []
    for group in settings.get("hooks", {}).get("PreToolUse", []):
        for hook in group.get("hooks", []):
            if hook.get("type") == "command":
                out.append(hook["command"])
    return out


# --------------------------------------------------------------------------
# clear-browser-lock.sh --stale-only  (friction M-2b, 2026-08-13)
#
# The rails above are deny rails: they are tested by what they print. This one
# is not a deny rail at all — it is a self-heal hook that fires before every
# mcp__playwright__browser_* call and removes lock files nobody owns. Its
# failure mode is therefore the opposite one. A deny rail fails by blocking too
# much; this fails by ACTING too much, against a profile a live browser is
# using, in another session, unattended. So the controls below are about what it
# leaves alone, and the one that matters is "live browser present -> do
# nothing": it asserts both that the lock files survive and that the process is
# still running afterwards. Those are two different bugs and only the second one
# is the expensive one.
#
# Fixtures get their own PLAYWRIGHT_BROWSERS_PATH, so running this suite while a
# real browser is up cannot touch the real profile.
# --------------------------------------------------------------------------
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLEAR_LOCK = os.path.join(REPO, "bin", "clear-browser-lock.sh")
SINGLETONS = ("SingletonLock", "SingletonSocket", "SingletonCookie")


def _make_profile(cache, name, owner_pid=None):
    """A profile dir with the three singleton files. SingletonLock is a symlink
    to "<host>-<pid>" the way Chromium writes it — dangling, which is why the
    real one survives a crash."""
    prof = os.path.join(cache, name)
    os.makedirs(prof, exist_ok=True)
    pid = owner_pid if owner_pid is not None else 999999
    os.symlink(f"testhost-{pid}", os.path.join(prof, "SingletonLock"))
    for f in SINGLETONS[1:]:
        open(os.path.join(prof, f), "w").close()
    return prof


def _locks_present(prof):
    return [f for f in SINGLETONS if os.path.lexists(os.path.join(prof, f))]


def _run_stale_only(cache):
    env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=cache)
    return subprocess.run(
        ["bash", CLEAR_LOCK, "--stale-only"],
        capture_output=True, text=True, env=env, timeout=60,
    )


def check_stale_only(verbose=False):
    import shutil
    import tempfile

    print("\nclear-browser-lock --stale-only:")
    if not os.path.exists(CLEAR_LOCK):
        print(f"  FAIL missing {CLEAR_LOCK}")
        return 1

    failures = 0
    cache = tempfile.mkdtemp(prefix="rails-pw-")
    procs = []

    def case(label, ok, detail=""):
        nonlocal failures
        failures += not ok
        print(f"  {'ok  ' if ok else 'FAIL'} {label}")
        if detail and (verbose or not ok):
            print(f"       {detail}")

    try:
        # 1. THE ONE THAT MATTERS. A live process whose command line carries
        #    --user-data-dir=<profile>, exactly as Chromium's does. The `; true`
        #    stops bash exec-optimising itself away and taking the argv with it.
        live_prof = _make_profile(cache, "mcp-chromium-live")
        p = subprocess.Popen(
            ["bash", "-c", "sleep 30; true", "pw-fixture",
             f"--user-data-dir={live_prof}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        procs.append(p)

        # 2. A profile whose only claim to being alive is the pid inside the
        #    SingletonLock target — no matching command line. This is the belt
        #    to the cmdline braces.
        owner = subprocess.Popen(["sleep", "30"],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        procs.append(owner)
        owned_prof = _make_profile(cache, "mcp-chromium-owned", owner_pid=owner.pid)

        # 3. Genuinely stale: files present, pid in the lock long dead.
        stale_prof = _make_profile(cache, "mcp-chromium-stale")

        # 4. A profile with no lock files at all — must not error.
        empty_prof = os.path.join(cache, "mcp-chromium-empty")
        os.makedirs(empty_prof, exist_ok=True)

        res = _run_stale_only(cache)

        case("exits 0 with mixed live/stale profiles", res.returncode == 0,
             f"rc={res.returncode} stderr={res.stderr.strip()[:200]}")

        # The whole risk, asserted twice.
        case("live browser present -> lock files untouched",
             sorted(_locks_present(live_prof)) == sorted(SINGLETONS),
             f"present={_locks_present(live_prof)}")
        case("live browser present -> process still running",
             p.poll() is None,
             f"exit={p.poll()}")
        # Per-profile, not a substring of the whole run: "left alone" appears
        # for mcp-chromium-owned too, so a global match here stayed green under
        # a mutation that removed the live-process guard entirely.
        live_lines = [ln for ln in res.stdout.splitlines()
                      if "mcp-chromium-live" in ln]
        case("live browser present -> says so, kills nothing",
             any("left alone" in ln for ln in live_lines)
             and not any("killed" in ln or "removed" in ln for ln in live_lines),
             f"lines={live_lines}")

        case("lock owned by a live pid -> untouched",
             sorted(_locks_present(owned_prof)) == sorted(SINGLETONS),
             f"present={_locks_present(owned_prof)}")
        case("lock owned by a live pid -> owner still running",
             owner.poll() is None, f"exit={owner.poll()}")

        # And it has to actually do its job, or it is a no-op that only looks safe.
        case("orphaned lock files -> removed",
             _locks_present(stale_prof) == [],
             f"still present={_locks_present(stale_prof)}")
        case("profile with no lock files -> no-op, no error",
             "nothing to do" in res.stdout, res.stdout.strip()[:300])

        # --stale-only must never signal anything, so --dry-run plus it must
        # also leave the stale profile alone.
        dry_prof = _make_profile(cache, "mcp-chromium-dry")
        env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=cache)
        dres = subprocess.run(
            ["bash", CLEAR_LOCK, "--stale-only", "--dry-run"],
            capture_output=True, text=True, env=env, timeout=60,
        )
        case("--stale-only --dry-run -> reports but removes nothing",
             dres.returncode == 0
             and sorted(_locks_present(dry_prof)) == sorted(SINGLETONS)
             and "would remove" in dres.stdout,
             dres.stdout.strip()[:300])

        # Wiring. A self-heal hook that is not installed is a script nobody runs.
        try:
            with open(SETTINGS) as fh:
                settings = json.load(fh)
        except Exception as exc:  # noqa: BLE001
            case("PreToolUse hook wired for mcp__playwright__browser_*", False,
                 f"cannot read {SETTINGS}: {exc}")
        else:
            wired = [
                h["command"]
                for g in settings.get("hooks", {}).get("PreToolUse", [])
                if "browser" in str(g.get("matcher", ""))
                for h in g.get("hooks", [])
                if "clear-browser-lock" in h.get("command", "")
            ]
            case("PreToolUse hook wired for mcp__playwright__browser_*",
                 bool(wired), f"matchers={[g.get('matcher') for g in settings.get('hooks',{}).get('PreToolUse',[])]}")
            if wired:
                case("hook invokes --stale-only, not the killing mode",
                     all("--stale-only" in c for c in wired), str(wired))
                # Non-empty stdout from a PreToolUse hook reads as a deny to the
                # harness. This one must be silent or it blocks the very tool it
                # exists to unblock.
                hres = subprocess.run(
                    ["bash", "-c", wired[0]],
                    input=json.dumps({"tool_input": {}}),
                    capture_output=True, text=True, timeout=60,
                )
                case("hook prints nothing on stdout (would read as a deny)",
                     hres.stdout.strip() == "",
                     f"stdout={hres.stdout.strip()[:200]}")
    finally:
        for proc in procs:
            proc.kill()
            proc.wait()
        shutil.rmtree(cache, ignore_errors=True)

    return failures


def main():
    verbose = "--verbose" in sys.argv
    hooks = load_hooks()
    if not hooks:
        print("no PreToolUse command hooks found in", SETTINGS)
        return 1

    failures = 0
    for entry in RAILS:
        rail, marker, cases = entry[0], entry[1], entry[2]
        key = entry[3] if len(entry) > 3 else "command"
        matching = [h for h in hooks if marker in h]
        if not matching:
            print(f"MISSING rail: {rail} (no hook mentions {marker!r})")
            failures += 1
            continue
        cmd = matching[0]
        print(f"\n{rail}:")
        # tool_name matters as of 2026-09-02: bash_safety_rails.py (the
        # kill/prisma rails' new home, see the marker comment above) checks
        # `tool_name == "Bash"` the way block_heavy_build.py does, so a
        # payload missing it reads as "not a Bash call" and allows
        # everything. The jq rails it replaced never checked tool_name, so
        # this was latent until the fold-in made it observable. Real
        # PreToolUse payloads always carry tool_name; match that.
        tool_name = "mcp__playwright__browser_navigate" if key == "url" else "Bash"
        for label, want, command in cases:
            payload = json.dumps({"tool_name": tool_name, "tool_input": {key: command}})
            res = subprocess.run(
                ["bash", "-c", cmd], input=payload, capture_output=True, text=True
            )
            # A rail that cannot execute prints nothing on stdout, which reads as
            # "allow" — so a syntactically broken hook quietly passes every
            # negative control and only trips on the BLOCK cases. Treat a shell
            # error as its own failure so the diagnosis is the real one. Live on
            # 2026-08-06: an edited regex carried an unescaped quote, /bin/sh
            # died with "Syntax error", and the rail was open until it was read.
            if res.returncode != 0 and res.stderr.strip():
                print(f"  BROKEN rail hook errored: {res.stderr.strip()[:160]}")
                failures += 1
                continue
            got = "BLOCK" if res.stdout.strip() else "allow"
            ok = got == want
            failures += not ok
            print(f"  {'ok  ' if ok else 'FAIL'} want={want:<5} got={got:<5} {label}")
            if verbose and not ok:
                print("       command:", command)
                print("       stdout :", res.stdout.strip()[:200])
                print("       stderr :", res.stderr.strip()[:200])

    failures += check_stale_only(verbose)

    print(f"\nfailures: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
