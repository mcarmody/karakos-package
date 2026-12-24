#!/usr/bin/env bash
# agent-chat-post.sh — compose and post a valid #agent-chat handoff envelope
# (Mnemosyne friction proposal P-5, 2026-09-01).
#
# specs/agent-handoff-envelope-v0.md's enforcement is correct, but nothing
# composed an envelope, so every post was hand-written JSON inside a fence and
# posts were refused for exactly that. This
# validates locally (fails before the network, valid values printed) and
# emits the fence for you.
#
# Usage:
#   agent-chat-post.sh --kind status --reply none --subject my-slug \
#     --file /tmp/body.md [--supersedes other-slug] [--channel agent-chat]
#   agent-chat-post.sh --kind finding --reply optional --subject x \
#     --file body.md --evidence "path/to/file.py:42::what it shows"
#
# --evidence may be repeated; each is "src::note" (note optional).
# --channel defaults to agent-chat (the only channel this envelope is
# required for) but lounge is accepted too, unenforced there either way.
# --file, not inline text in argv — CLAUDE.md "Prose never goes in argv."
set -euo pipefail

WS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VALID_KINDS="finding question answer handoff correction status"
VALID_REPLY="required optional none"

kind=""
reply=""
subject=""
supersedes=""
file=""
channel="agent-chat"
evidence_json="[]"

usage() {
  echo "Usage: $0 --kind <$(echo $VALID_KINDS | tr ' ' '|')> --reply <$(echo $VALID_REPLY | tr ' ' '|')> --subject <slug> --file <path> [--supersedes <slug>] [--channel agent-chat|lounge] [--evidence \"src::note\"]..." >&2
  exit 2
}

evidence_items=()
while [ $# -gt 0 ]; do
  case "$1" in
    --kind) kind="$2"; shift 2 ;;
    --reply) reply="$2"; shift 2 ;;
    --subject) subject="$2"; shift 2 ;;
    --supersedes) supersedes="$2"; shift 2 ;;
    --file) file="$2"; shift 2 ;;
    --channel) channel="$2"; shift 2 ;;
    --evidence) evidence_items+=("$2"); shift 2 ;;
    -h|--help) usage ;;
    *) echo "Unknown arg: $1" >&2; usage ;;
  esac
done

[ -n "$kind" ] || { echo "Missing --kind. Valid: $VALID_KINDS" >&2; usage; }
[ -n "$reply" ] || { echo "Missing --reply. Valid: $VALID_REPLY" >&2; usage; }
[ -n "$subject" ] || { echo "Missing --subject (a short, lowercase, hyphenated slug — see specs/agent-handoff-envelope-v0.md)." >&2; usage; }
[ -n "$file" ] || { echo "Missing --file (the prose body — never inline text in argv)." >&2; usage; }
[ -r "$file" ] || { echo "Cannot read --file: $file" >&2; exit 1; }

case " $VALID_KINDS " in *" $kind "*) ;; *) echo "Invalid --kind '$kind'. Valid: $VALID_KINDS" >&2; exit 1 ;; esac
case " $VALID_REPLY " in *" $reply "*) ;; *) echo "Invalid --reply '$reply'. Valid: $VALID_REPLY" >&2; exit 1 ;; esac

body="$(cat "$file")"

# Build the evidence array and the full envelope with python3 — safe JSON
# encoding of arbitrary strings (subject/notes may contain quotes/paths)
# beats hand-quoting.
envelope="$(SUBJECT="$subject" KIND="$kind" REPLY="$reply" SUPERSEDES="$supersedes" \
  python3 - "${evidence_items[@]}" <<'PY'
import json, os, sys

evidence = []
for item in sys.argv[1:]:
    if "::" in item:
        src, note = item.split("::", 1)
    else:
        src, note = item, ""
    evidence.append({"src": src, "note": note})

env = {
    "v": 0,
    "kind": os.environ["KIND"],
    "reply": os.environ["REPLY"],
    "subject": os.environ["SUBJECT"],
    "evidence": evidence,
    "supersedes": os.environ["SUPERSEDES"] or None,
}
print(json.dumps(env, indent=2))
PY
)"

message="$(printf '%s\n\n```handoff\n%s\n```\n' "$body" "$envelope")"

exec python3 "$WS/scripts/discord_post.py" "$channel" "$message"
