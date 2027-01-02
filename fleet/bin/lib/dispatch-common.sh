# shellcheck shell=bash
# Shared header for the invoke-*.sh agent dispatchers.
#
# Sourced by bin/invoke-build.sh, bin/invoke-argus.sh, bin/invoke-euclid.sh and
# bin/invoke-mnemosyne.sh. Covers only the parts that were genuinely identical
# across all four: WORKSPACE/DATE resolution, .env loading, and the log() format.
#
# Usage — source this BEFORE setting any of the caller-specific paths:
#
#     set -euo pipefail
#     source "$(dirname "${BASH_SOURCE[0]}")/lib/dispatch-common.sh"
#     LOG_FILE="<workspace>/agents/foo/logs/foo.log"
#     mkdir -p ... "$(dirname "$LOG_FILE")"
#
# Contract with the caller:
#   - Exports WORKSPACE and DATE.
#   - Defines log(), which appends to "$DISPATCH_LOG_FILE" if that is set,
#     otherwise to "$LOG_FILE". Either may be assigned AFTER sourcing — the
#     lookup happens at call time, so log() must not be called before one of
#     them is set.
#   - Does NOT mkdir anything. The caller owns its own directory layout and
#     must create the log directory before the first log() call.
#   - Does NOT parse arguments. Call dispatch_parse_common_args "$@" for the
#     --dispatch-id handling, then re-set the positionals from
#     DISPATCH_POSITIONAL — see below. Callers with extra flags do their own
#     parsing instead; this helper is opt-in on purpose.
#
# set -e note: a sourced file executes in the caller's shell, so the caller's
# `set -euo pipefail` is fully in force for every line here — a failing command
# in this file aborts the caller exactly as an inline copy would. The `set -a` /
# `set +a` pair around the .env load is likewise scoped to the caller's shell and
# leaves allexport off afterwards, matching the previous inline behavior.

# Unconditional, matching the original inline headers. Deliberately NOT
# ${WORKSPACE:-...}: the callers always hardcoded this, and honoring an
# inherited WORKSPACE would silently repoint cron/relay dispatch at another tree.
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/paths.sh"
WORKSPACE="$KARAKOS_HOME"
DATE=$(TZ=America/Los_Angeles date +"%Y-%m-%d")

# bin/claude hands the session the household sign-in token. A dispatcher that a
# system service starts has no workspace bin in its PATH, so a bare `claude` was
# the real binary with the stored login, which expires: every run then ended in
# "Failed to authenticate" (Argus, 2026-12-27 08:20 PT). A claude found anywhere
# else (a test stub, a wrapper) is left alone.
case "$(command -v claude 2>/dev/null || true)" in
    ""|/usr/bin/claude|/usr/local/bin/claude|/bin/claude) export PATH="$WORKSPACE/bin:$PATH" ;;
esac

# Source environment
# Parsed by core/bin/lib/env.py, never `source`d: values are literal there, and a sourced value
# holding a `$` followed by a digit aborts a caller running `set -u` with an
# "unbound variable" error. Values never reach a log.
if [ -f "$WORKSPACE/.env" ]; then
    eval "$(python3 -I -c 'import sys, shlex, importlib.util as u
s = u.spec_from_file_location("karakos_env", sys.argv[1]); m = u.module_from_spec(s); s.loader.exec_module(m)
for k, v in m.parse_env_text(open(sys.argv[2], encoding="utf-8").read()).items():
    if k.isidentifier():
        print("export %s=%s" % (k, shlex.quote(v)))' "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/env.py" "$WORKSPACE/.env")"
fi

# Timestamped line to the caller's log plus a copy on stderr. Format is
# load-bearing: "[YYYY-MM-DD HH:MM:SS TZ] message". Do not change it.
log() {
    echo "[$(TZ=America/Los_Angeles date +"%Y-%m-%d %H:%M:%S %Z")] $1" >> "${DISPATCH_LOG_FILE:-$LOG_FILE}"
    echo "$1" >&2
}

# Optional --dispatch-id parser. Sets DISPATCH_ID (empty when absent) and
# collects everything else into the DISPATCH_POSITIONAL array. Unrecognized
# flags are passed through as positionals so the caller keeps its own
# unknown-option handling.
#
#     dispatch_parse_common_args "$@"
#     set -- "${DISPATCH_POSITIONAL[@]+"${DISPATCH_POSITIONAL[@]}"}"
dispatch_parse_common_args() {
    DISPATCH_ID=""
    DISPATCH_POSITIONAL=()
    while [ $# -gt 0 ]; do
        case "$1" in
            --dispatch-id)
                DISPATCH_ID="$2"
                shift 2
                ;;
            *)
                DISPATCH_POSITIONAL+=("$1")
                shift
                ;;
        esac
    done
}
