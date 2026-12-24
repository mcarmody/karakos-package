#!/usr/bin/env bash
# bin/run-ci-suites.sh <checkout-dir> <out-dir>
#
# Runs exactly the suites .github/workflows/tests.yml runs (pytest tests/ +
# skills, bin/lib, projects/pty-supervisor, bash -n + tests/test_*.sh) against
# <checkout-dir>, and writes the failing node ids to <out-dir>/failures.txt.
# Used by bin/pr-green-merge.py (spec specs/2026-11-28-pr-green-merge-gate.md,
# MAZARBUL-2223). Desktop only in practice: the suites take ~20 min and ~2 GB.
#
# The suites resolve $HOME/.karakos/workspace, not $PWD. Without a temp HOME
# whose .karakos/workspace points at the checkout they would test the LIVE
# workspace instead of the PR, so every suite runs with HOME=<temp dir>. Nothing
# from ~/.karakos/secrets is linked in (CI has none; tests/ci-deselect.txt
# already covers the tests that need them).
#
# Outputs in <out-dir>: <suite>.xml (junit) and <suite>.log per pytest suite,
# shell-failures.txt, summary.json ({suite: {tests, failures}}), failures.txt
# (sorted unique failing ids: junit `classname::name` plus `shell::<path>`).
#
# Exit 0 whenever the suites ran, red or not. Exit 2 only if a suite could not
# start or produced no readable junit (missing pytest, bad checkout, killed by
# the suite timeout): a suite that died silently must never read as a pass.
set -uo pipefail

if [ "$#" -ne 2 ]; then
    echo "usage: run-ci-suites.sh <checkout-dir> <out-dir>" >&2
    exit 2
fi
CHECKOUT=$(cd "$1" 2>/dev/null && pwd -P) || { echo "run-ci-suites: bad checkout dir: $1" >&2; exit 2; }
mkdir -p "$2" || exit 2
OUT=$(cd "$2" && pwd -P)

[ -f "$CHECKOUT/CLAUDE.md" ] || { echo "run-ci-suites: $CHECKOUT has no CLAUDE.md (bad checkout)" >&2; exit 2; }
python3 -c 'import pytest' 2>/dev/null || { echo "run-ci-suites: python3 has no pytest" >&2; exit 2; }

# Stale results from an earlier run into the same dir must not leak in.
rm -f "$OUT"/*.xml "$OUT"/*.log "$OUT"/failures.txt "$OUT"/shell-failures.txt "$OUT"/summary.json

# The suites' third-party deps may live in the real user site (~/.local/lib/python3.x), which
# python finds through $HOME. Pin the real user base before HOME is swapped, or whole test
# modules turn into collection errors on both sides of the gate's diff and go untested.
PYTHONUSERBASE="${PYTHONUSERBASE:-$(python3 -m site --user-base)}"
export PYTHONUSERBASE

# Same for Playwright's browsers, found under $HOME/.cache: without this every real-render test
# fails "Executable doesn't exist" on both sides of the gate's diff and goes untested.
if [ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" ] && [ -d "$HOME/.cache/ms-playwright" ]; then
    export PLAYWRIGHT_BROWSERS_PATH="$HOME/.cache/ms-playwright"
fi

# paths.sh exports KARAKOS_HOME/CORE/SECRETS/ENGINE, and lib/paths.py lets an explicit one beat
# HOME, which would point the suites back at the live workspace and the real secrets. CI has
# none of these (nor an agent identity), so neither does the run.
for _v in $(compgen -e | grep -E '^KARAKOS_' || true) HIVE_IDENTITY; do unset "$_v"; done

H=$(mktemp -d)
trap 'rm -rf "$H"' EXIT
mkdir -p "$H/.karakos"
ln -sfn "$CHECKOUT" "$H/.karakos/workspace"

# tests.yml passes --timeout=120 (pytest-timeout). The desktop's python may not have the
# plugin and pip install is off the table here, so add the flag only when it imports; the
# whole-suite timeout below still bounds a hung test (the suite then writes no junit and
# the script exits 2, which the gate treats as "do not merge").
TARG=()
if python3 -c 'import pytest_timeout' 2>/dev/null; then TARG=(--timeout=120); fi

SUITE_TIMEOUT="${RUN_CI_SUITE_TIMEOUT:-3600}"   # tests.yml caps the biggest job at 35 min; the desktop took 29 min on 2026-11-28
export PYTHONDONTWRITEBYTECODE=1

# deselect_args <file>: one --deselect=<id> per non-comment, non-blank line.
deselect_args() {
    [ -f "$1" ] || return 0
    grep -v '^#' "$1" | grep . | sed 's/^/--deselect=/' || true
}

rc=0

# run_pytest <name> <cwd> <deselect-file|""> <pytest paths...>
run_pytest() {
    local name="$1" cwd="$2" desel="$3"; shift 3
    local -a ds=()
    if [ -n "$desel" ]; then
        while IFS= read -r line; do ds+=("$line"); done < <(deselect_args "$desel")
    fi
    ( cd "$cwd" && HOME="$H" timeout "$SUITE_TIMEOUT" python3 -m pytest -q "${TARG[@]}" -p no:cacheprovider \
        --junitxml="$OUT/$name.xml" "$@" "${ds[@]}" ) >"$OUT/$name.log" 2>&1
    local prc=$?
    if [ ! -s "$OUT/$name.xml" ]; then
        echo "run-ci-suites: suite '$name' wrote no junit (pytest exit $prc); tail of its log:" >&2
        tail -n 15 "$OUT/$name.log" >&2
        rc=2
    fi
}

run_pytest tests "$CHECKOUT" "$CHECKOUT/tests/ci-deselect.txt" \
    tests/ skills/morning-briefing/tests skills/rom-fetch/tests
run_pytest binlib "$CHECKOUT" "" bin/lib
run_pytest supervisor "$CHECKOUT/projects/pty-supervisor" "$CHECKOUT/projects/pty-supervisor/ci-deselect.txt" .

# shell suite: bash -n over the same globs as tests.yml, then each tests/test_*.sh.
: >"$OUT/shell-failures.txt"
(
    cd "$CHECKOUT" || exit 2
    while IFS= read -r f; do
        [ -n "$f" ] || continue
        bash -n "$f" >>"$OUT/shell.log" 2>&1 || echo "shell::$f" >>"$OUT/shell-failures.txt"
    done < <(git ls-files 'bin/*.sh' 'bin/**/*.sh' 'tests/*.sh' 'tests/**/*.sh' \
                          'skills/*.sh' 'skills/**/*.sh' \
                          'services/*.sh' 'services/**/*.sh' \
                          'hooks/*.sh' 'hooks/**/*.sh')
    for f in tests/test_*.sh; do
        [ -e "$f" ] || continue
        echo "== $f" >>"$OUT/shell.log"
        HOME="$H" timeout 300 bash "$f" >>"$OUT/shell.log" 2>&1 || echo "shell::$f" >>"$OUT/shell-failures.txt"
    done
)
[ $? -eq 2 ] && { echo "run-ci-suites: shell suite could not start" >&2; rc=2; }

[ "$rc" -eq 0 ] || exit 2

python3 - "$OUT" <<'PY' || exit 2
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

out = Path(sys.argv[1])
ids = set()
summary = {}
for name in ("tests", "binlib", "supervisor"):
    tests = fails = 0
    try:
        root = ET.parse(out / f"{name}.xml").getroot()
    except (ET.ParseError, OSError) as e:
        print(f"run-ci-suites: unreadable junit for {name}: {e}", file=sys.stderr)
        sys.exit(2)
    for tc in root.iter("testcase"):
        tests += 1
        if tc.find("failure") is not None or tc.find("error") is not None:
            fails += 1
            cn, nm = tc.get("classname") or "", tc.get("name") or ""
            ids.add(f"{cn}::{nm}" if cn else nm)
    summary[name] = {"tests": tests, "failures": fails}
sh = [ln.strip() for ln in (out / "shell-failures.txt").read_text().splitlines() if ln.strip()]
ids.update(sh)
summary["shell"] = {"failures": len(set(sh))}
(out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
(out / "failures.txt").write_text("".join(f"{i}\n" for i in sorted(ids)))
PY
exit 0
