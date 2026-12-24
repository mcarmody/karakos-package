#!/usr/bin/env bash
# discord-notify.sh — Simple wrapper for Discord posting
# Usage: discord-notify.sh [--no-pass] [--kind KIND] [--origin ORIGIN] CHANNEL_ID|CHANNEL_NAME "message"
# KIND = alert|report|reply|notice|build|heartbeat|outage (unknown/omitted = notice);
# ORIGIN = reply|supervisor|script|agent. Both feed the outbound post filter
# (config/post-policy.yaml, lib/post_gate.py); the shipped policy suppresses nothing.
# --no-pass: Kept for backward compatibility but PASS suppression is now always on.
# Any message ending in PASS (case-insensitive) is suppressed regardless of flag.
#
# QUOTING — read this before writing a long message (bit the 2026-08-09
# overnight summary). A long body inevitably contains `backticks`, because
# Discord uses them for code spans and we are usually naming a file or a flag.
# Inside a DOUBLE-quoted shell argument those are command substitution: bash
# runs `status.sh` as a command, prints "command not found" to stderr, and
# splices an EMPTY STRING into the message. The post still succeeds, so the
# only sign of damage is a missing word in the middle of a paragraph nobody
# re-reads. `$(...)`, `$VAR` and `!` have the same problem.
#
#   WRONG:  discord-notify.sh signals "the flag is `--render` and it works"
#   RIGHT:  write the body to a file, then
#           discord-notify.sh signals "$(cat /path/to/body.md)"
#   ALSO RIGHT, and preferred (Mnemosyne friction-proposals-2026-08-28 P-1):
#           discord-notify.sh signals --file /path/to/body.md
#
# Command substitution output is not re-parsed, so the file's backticks,
# dollars and quotes all arrive intact. Use the file form for anything longer
# than one line. --file/--stdin do the same thing more explicitly, matching
# the idiom bin/poke-amos.sh and bin/poke-hive.sh now carry too — one way to
# hand any of the four send tools prose that can't break the shell, instead
# of everyone independently rediscovering "$(cat ...)".

# self-test kill switch (bin/self-test, docs/self-test.md): under KARAKOS_SELF_TEST nothing is sent.
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"
if [ -n "${KARAKOS_SELF_TEST:-}" ] && [ -z "${KARAKOS_SELF_TEST_POST:-}" ]; then
    printf '%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$(basename "$0")" "$*" >> "${KARAKOS_SELF_TEST_SENDLOG:-/dev/null}"
    exit 0
fi

WORKSPACE_DIR="$KARAKOS_HOME"

# Accept --no-pass for backward compat, but ignore it (always active now)
if [ "$1" = "--no-pass" ]; then
    shift
fi
# --kind alert|report|reply|notice|build|heartbeat|outage declares what this
# post is for the outbound post filter (config/post-policy.yaml, lib/post_gate.py).
# Unknown or omitted = notice. --origin reply|supervisor|script|agent likewise.
while [ "${1:-}" = "--kind" ] || [ "${1:-}" = "--origin" ]; do
    case "$1" in
        --kind)   export POST_KIND="${2:-}" ;;
        --origin) export POST_ORIGIN="${2:-}" ;;
    esac
    shift 2 || shift
done

CHANNEL="$1"
shift || true

# --embed <json-file>: one Discord embed object or a list of up to 10
# (title/description/color/fields/footer/timestamp/url), sent with the
# message (on the first chunk). Clipped to Discord limits by lib/discord_embeds.
# With an embed, the message text may be empty. A file, never inline JSON.
EMBED_FILE=""
if [ "${1:-}" = "--embed" ]; then
    EMBED_FILE="${2:-}"
    shift 2 || true
elif [ "${2:-}" = "--embed" ] || [ "${3:-}" = "--embed" ]; then
    # --embed after the message form: rebuild args without it
    args=(); skip=0
    for a in "$@"; do
        if [ "$skip" = 1 ]; then EMBED_FILE="$a"; skip=0; continue; fi
        if [ "$a" = "--embed" ]; then skip=1; continue; fi
        args+=("$a")
    done
    set -- "${args[@]}"
fi
if [[ -n "$EMBED_FILE" ]] && [[ ! -r "$EMBED_FILE" ]]; then
    echo "Error: --embed not readable: $EMBED_FILE" >&2; exit 1
fi
# Absolute now: the script cd's to the workspace before the embed is read.
[[ -n "$EMBED_FILE" ]] && EMBED_FILE="$(realpath "$EMBED_FILE")"

MESSAGE_FILE=""
MESSAGE_STDIN=0
case "${1:-}" in
    --file)  MESSAGE_FILE="$2" ;;
    --stdin) MESSAGE_STDIN=1 ;;
    -h|--help)
        echo "Usage: discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME \"message\" [--embed JSON_FILE]"
        echo "       discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME [--file PATH] --embed JSON_FILE"
        echo "       discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME --file PATH"
        echo "       discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME --stdin"
        exit 0 ;;
    "")       MESSAGE="" ;;
    *)       MESSAGE="${1:-}" ;;
esac

# A lone flag in the message slot is a typo, never a post: a
# `discord-notify.sh <channel> --help` once put the literal text "--help" in
# a live channel. One dash-led word with no
# space (optionally --flag=value) is refused; a real message that starts with
# "- " or "-# " has a space.
if [[ -z "$MESSAGE_FILE" && "$MESSAGE_STDIN" -eq 0 && "${MESSAGE:-}" =~ ^--?[A-Za-z][A-Za-z0-9_-]*(=[^[:space:]]*)?$ ]]; then
    echo "Error: message '$MESSAGE' looks like a flag, not a post; nothing sent. Known flags: --file PATH, --stdin, --embed FILE, --kind, --origin." >&2
    exit 2
fi

if [[ -n "$MESSAGE_FILE" ]]; then
    [[ -r "$MESSAGE_FILE" ]] || { echo "Error: --file not readable: $MESSAGE_FILE" >&2; exit 1; }
    MESSAGE="$(cat "$MESSAGE_FILE")"
elif [[ "$MESSAGE_STDIN" -eq 1 ]]; then
    MESSAGE="$(cat)"
fi

if [ -z "$CHANNEL" ] || { [ -z "$MESSAGE" ] && [ -z "$EMBED_FILE" ]; }; then
    echo "Usage: discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME \"message\" [--embed JSON_FILE]"
    echo "       discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME [--file PATH] --embed JSON_FILE"
    echo "       discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME --file PATH"
    echo "       discord-notify.sh [--no-pass] CHANNEL_ID|CHANNEL_NAME --stdin"
    exit 1
fi

# Suppress any message ending in PASS (case-insensitive, after trimming whitespace).
# Only the last non-blank line counts, and PASS must be a whole word: grep is
# line-wise, so the old check also fired on any earlier line ending in "pass"
# (a header like "second Argus pass" silently swallowed a whole post).
LAST_LINE=$(printf '%s\n' "$MESSAGE" | sed 's/[[:space:]]*$//' | grep -v '^$' | tail -n1)
if printf '%s\n' "$LAST_LINE" | grep -qiE '(^|[^[:alnum:]_])PASS$'; then
    echo "Suppressed: message ends in PASS"
    exit 0
fi

cd "$WORKSPACE_DIR"

# Call-site audit trail. A double post once could not be traced: no transcript
# or log accounted for the second copy, and this call site itself was never
# logged anywhere central, so there was no way to tell which process (the
# job's own turn, a rogue subagent, or something else) actually made the second
# call. Cheap, pure-addition, no behavior change: log PID/PPID/AMOS_AGENT/caller
# for every invocation so the NEXT occurrence is traceable instead of another
# multi-hour reconstruction.
mkdir -p "$WORKSPACE_DIR/logs" 2>/dev/null
printf '%s pid=%s ppid=%s agent=%s channel=%s head=%q\n' \
    "$(date -Iseconds)" "$$" "$PPID" "${AMOS_AGENT:-}" "$CHANNEL" \
    "$(printf '%s' "$MESSAGE" | head -c 80)" \
    >> "$WORKSPACE_DIR/logs/discord-notify-calls.log" 2>/dev/null

# Roaming hosts carry no workspace .env, so no bot token. HIVE_IDENTITY and
# DISCORD_POST_PURPOSE go across too, so a roaming Amos session still posts as Amos and
# a roaming cron with no identity posts as Herald (scripts/discord_post.py _resolve_account).
# With no local token, forward the post to the Pi over ssh, body on
# stdin so no prose ever rides argv. Off the home LAN that ssh fails and the
# script fails loudly, as before.
if [[ -z "${DISCORD_BOT_TOKEN:-}" && ! -f "$WORKSPACE_DIR/.env" && "${DISCORD_NOTIFY_NO_FORWARD:-}" != 1 ]]; then
    printf '%s' "$MESSAGE" | ssh -o ConnectTimeout=10 -o BatchMode=yes pi \
        "cd ~/.karakos/workspace && DISCORD_NOTIFY_NO_FORWARD=1 DISCORD_POST_AS=$(printf '%q' "${DISCORD_POST_AS:-}") DISCORD_POST_PURPOSE=$(printf '%q' "${DISCORD_POST_PURPOSE:-}") HIVE_IDENTITY=$(printf '%q' "${HIVE_IDENTITY:-}") bin/discord-notify.sh $(printf '%q' "$CHANNEL") --stdin"
    exit $?
fi

# DISCORD_POST_AS: optional agent name ("herald", "amos", ...) to post under
# that agent's own bot token (DISCORD_BOT_TOKEN_<NAME>) instead of the shared
# Amos default. Unset by default so every existing caller is unaffected —
# export it before calling this script when the post needs to read as coming
# from you specifically, not from Amos.
# Pass via env to avoid heredoc interpolation — messages can contain quotes,
# backticks, or $(...) which would otherwise be evaluated by the shell or
# break Python's triple-quoted string parser.
DISCORD_EMBED_FILE="$EMBED_FILE" DISCORD_CHANNEL="$CHANNEL" DISCORD_MESSAGE="$MESSAGE" DISCORD_POST_ACCOUNT="${DISCORD_POST_AS:-}" python3 << 'PYEOF'
import os
import sys
sys.path.insert(0, "scripts")
import discord_post

channel = os.environ["DISCORD_CHANNEL"]
message = os.environ["DISCORD_MESSAGE"]
account = os.environ.get("DISCORD_POST_ACCOUNT") or None
embed = None
embed_file = os.environ.get("DISCORD_EMBED_FILE")
if embed_file:
    import json
    from lib.discord_embeds import normalize_embeds
    try:
        with open(embed_file) as fh:
            embed = normalize_embeds(json.load(fh)) or None
    except (OSError, ValueError) as e:
        print(f"discord-notify: bad --embed file {embed_file}: {e}", file=sys.stderr)
        sys.exit(1)
    if embed is None:
        print(f"discord-notify: --embed {embed_file} has no renderable embed", file=sys.stderr)
        sys.exit(1)

if channel.isdigit():
    result = discord_post.post_message(channel, message, account=account, embed=embed)
else:
    result = discord_post.post_to_channel(channel, message, account=account, embed=embed)

sys.exit(0 if result else 1)
PYEOF
