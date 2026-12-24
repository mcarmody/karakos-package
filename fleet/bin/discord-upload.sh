#!/usr/bin/env bash
# discord-upload.sh — post one or more image/file attachments to a Discord
# channel as the Amos bot (or the resolved post identity), with an optional caption read from a file.
#
#   discord-upload.sh <channel-id|admin> [--caption-file PATH] [--allow-document] [--replaces MESSAGE_ID]... FILE [FILE...]
#
# --replaces deletes that earlier bot message in the same channel, once the new one is up.
# It may be given more than once; each named message is deleted, and one that is already gone counts as deleted.
# --delete-only posts nothing and takes no file: it only deletes the --replaces messages.
#
# Exists because the relay posts text only and discord-notify.sh has no
# attachment mode, so screenshots of work need their own path. Caption comes
# from a file, never argv (prose-in-argv rule).
#
# Documents (md txt pdf doc docx odt rtf html htm) are refused unless
# --allow-document is given (exit 3, nothing sent). Anything the principal must review
# goes through bin/review-request.sh <file> --id <ID> --note <note.md>: by email,
# except a deck, which it posts here as page images plus the PDF. Images are unaffected.
# self-test kill switch (bin/self-test, docs/self-test.md): under KARAKOS_SELF_TEST nothing is sent.
if [ -n "${KARAKOS_SELF_TEST:-}" ] && [ -z "${KARAKOS_SELF_TEST_POST:-}" ]; then
    printf '%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$(basename "$0")" "$*" >> "${KARAKOS_SELF_TEST_SENDLOG:-/dev/null}"
    exit 0
fi

set -euo pipefail
WS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

chan="${1:?usage: discord-upload.sh <channel-id|admin> [--caption-file PATH] FILE...}"; shift
case "$chan" in
  admin|general) chan="$(python3 "${KARAKOS_CORE:-$WS}/lib/household.py" channel-id general 2>/dev/null || true)" ;;
esac
# Any other non-numeric value is a channel name: resolve it from the relay's
# id->name map (config/herald-relay.json, the same map that routes inbound).
if [[ ! "$chan" =~ ^[0-9]+$ ]]; then
  name="${chan#\#}"
  chan="$(python3 - "$(karakos_config_file herald-relay.json)" "$name" <<'PY'
import json, sys
def walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if k.isdigit() and isinstance(v, str):
                yield k, v
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)
ids = sorted({k for k, v in walk(json.load(open(sys.argv[1]))) if v == sys.argv[2]})
print(ids[0] if len(ids) == 1 else "")
PY
)"
  [[ -n "$chan" ]] || { echo "unknown or ambiguous channel name: $name (pass the channel id)" >&2; exit 2; }
fi
caption=""
allow_document=0
replaces=()
delete_only=0
while [[ "${1:-}" == --caption-file || "${1:-}" == --allow-document || "${1:-}" == --replaces || "${1:-}" == --delete-only ]]; do
  case "$1" in
    --caption-file) caption="$(cat "$2")"; shift 2 ;;
    --allow-document) allow_document=1; shift ;;
    --delete-only) delete_only=1; shift ;;
    --replaces)
      [[ "${2:-}" =~ ^[0-9]+$ ]] || { echo "--replaces takes a message id" >&2; exit 2; }
      replaces+=("$2"); shift 2 ;;
  esac
done
(( $# > 0 || delete_only )) || { echo "no files given" >&2; exit 2; }
(( $# <= 10 )) || { echo "Discord allows at most 10 attachments per message" >&2; exit 2; }

# Document guard: check every file before anything is sent, so a refusal
# never leaves a partial upload behind.
if (( ! allow_document )); then
  doc_exts=" md txt pdf doc docx odt rtf html htm "
  refused=0
  for f in "$@"; do
    base="${f##*/}"
    [[ "$base" == *.* ]] || continue
    ext="$(printf %s "${base##*.}" | tr "[:upper:]" "[:lower:]")"
    if [[ "$doc_exts" == *" $ext "* ]]; then
      principal="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import principals; ids = principals.principal_discord_ids(); print(principals.principal_for(ids[0])["display"].split()[0])' "${KARAKOS_CORE:-$WS}/lib" 2>/dev/null || echo "the principal")"
      echo "discord-upload.sh: refusing to attach a document ($base). Anything $principal must review goes by email: bin/review-request.sh <file> --id <ID> --note <note.md>. If this is not for review, rerun with --allow-document." >&2
      refused=1
    fi
  done
  (( refused == 0 )) || exit 3
fi

# Post identity, same rule as scripts/discord_post.py _resolve_account: DISCORD_POST_AS
# wins, then DISCORD_POST_PURPOSE=build -> Telchar, then an internal channel -> Herald. Past
# that, a household channel posts as Herald unless HIVE_IDENTITY is a live
# Amos shard; unset HIVE_IDENTITY (a standalone script) counts as Herald. Unknown channels
# keep the Amos default. Automated system messages come from
# Herald's bot token. A missing token for the resolved account falls back to Amos.
env_key="$(python3 - "$WS" "$chan" <<'PY' 2>/dev/null || true
import os, sys
sys.path.insert(0, sys.argv[1])
from lib import post_identity, tengwar
chan = sys.argv[2]
acct = post_identity.account_for(chan, purpose=os.environ.get("DISCORD_POST_PURPOSE") or None,
                                 explicit=os.environ.get("DISCORD_POST_AS") or None)
if acct is None:
    try:
        household = tengwar.is_household_channel(chan)
    except Exception:
        household = False
    if household:
        who = os.environ.get("HIVE_IDENTITY", "").strip().lower()
        if not post_identity.is_amos_shard(who):
            acct = who or "herald"
print(post_identity.token_env_keys(acct)[0] if acct else "")
PY
)"
token=""
if [[ -n "$env_key" ]]; then
  token="$(grep -E "^${env_key}=" "$WS/.env" | cut -d= -f2- | tr -d '"'"'"'')"
fi
if [[ -z "$token" ]]; then
  token="$(grep -E '^DISCORD_BOT_TOKEN_AMOS=' "$WS/.env" | cut -d= -f2- | tr -d '"'"'"'')"
fi
[[ -n "$token" ]] || { echo "DISCORD_BOT_TOKEN_AMOS missing from .env" >&2; exit 1; }

if (( ! delete_only )); then
# Outbound post filter (config/post-policy.yaml). Caption goes via stdin, never
# argv. Exit 10 = suppressed (enforce mode only); any gate fault exits 0.
# Declare the post's kind with POST_KIND=alert|report|reply|notice|build|heartbeat|outage.
rc=0
printf '%s' "$caption" | python3 "$WS/bin/post-gate.py" --site bin.discord-upload.sh \
  --channel "$chan" --stdin ${POST_KIND:+--kind "$POST_KIND"} ${POST_ORIGIN:+--origin "$POST_ORIGIN"} || rc=$?
if (( rc == 10 )); then
  echo "suppressed by post policy"; exit 0
fi

payload="$(python3 -c 'import json,sys; print(json.dumps({"content": sys.argv[1][:2000]}))' "$caption")"
# --form-string, not -F: curl -F parses ";type=" and a leading "<"/"@" out of the value,
# so a caption containing a semicolon was rejected as invalid payload_json.
args=(--form-string "payload_json=$payload")
i=0
for f in "$@"; do
  [[ -r "$f" ]] || { echo "not readable: $f" >&2; exit 1; }
  # Quote the path: unquoted, curl -F splits it on "," (multi-file syntax) and ";" (type=),
  # so a file name containing a comma failed with curl (26). Escape \ and " inside the quotes.
  q="${f//\\/\\\\}"; q="${q//\"/\\\"}"
  args+=(-F "files[$i]=@\"$q\""); i=$((i+1))
done

resp="$(curl -sS -m 60 -X POST "https://discord.com/api/v10/channels/$chan/messages" \
  -H "Authorization: Bot $token" "${args[@]}")"
id="$(printf '%s' "$resp" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("id",""))' 2>/dev/null || true)"
if [[ -z "$id" ]]; then
  echo "upload failed: $(printf '%s' "$resp" | head -c 300)" >&2; exit 1
fi
echo "posted message $id"
fi

# The new post is up; a failed delete only leaves the old one beside it. The caller can retry with --delete-only.
if (( ${#replaces[@]} )); then
  amos="$(grep -E '^DISCORD_BOT_TOKEN_AMOS=' "$WS/.env" | cut -d= -f2- | tr -d '"'"'"'')" || true
  for old in "${replaces[@]}"; do
    code=""
    for t in "$token" "$amos"; do
      [[ -n "$t" ]] || continue
      code="$(curl -sS -m 30 -o /dev/null -w '%{http_code}' -X DELETE \
        "https://discord.com/api/v10/channels/$chan/messages/$old" -H "Authorization: Bot $t" || true)"
      if [[ "$code" == 204 || "$code" == 404 ]]; then echo "deleted message $old"; break; fi
    done
    [[ "$code" == 204 || "$code" == 404 ]] || echo "could not delete message $old (HTTP ${code:-none})" >&2
  done
fi
