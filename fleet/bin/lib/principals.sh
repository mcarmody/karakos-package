#!/usr/bin/env bash
# principals.sh — bash equivalent of lib/principals.py.
#
# Every principal is a fully permitted admin, with
# parity everywhere authority is checked. This reads the same
# source of truth (data/household-identity.json, "owner" in roles) so bash
# callers don't hand-roll a second list that can drift from the Python one.
#
# Usage:
#   source "$WS/bin/lib/principals.sh"
#   is_principal "$author_id" && echo "authorized"
#
# Exports (space-separated, for callers that want to grep/iterate directly):
#   PRINCIPAL_DISCORD_IDS   e.g. "<discord-id-1> <discord-id-2>"
#   PRINCIPAL_PHONES        e.g. "+1<number-1> +1<number-2>"
#   PRINCIPAL_NAMES         lowercased names/usernames/accounts, one per line
#                           joined with a newline (names can't safely
#                           space-join since "first last" has a space)

_PRINCIPALS_SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
_PRINCIPALS_WORKSPACE="$(cd "$_PRINCIPALS_SCRIPT_DIR/../.." && pwd)"
_PRINCIPALS_IDENTITY_JSON="$_PRINCIPALS_WORKSPACE/data/household-identity.json"

_principals_jq() {
  jq -r '.members | to_entries[] | select(.value.roles // [] | index("owner")) |
         [.key, (.value.phone // ""), (.value.display // "" | ascii_downcase),
          (.value.discord_username // "" | ascii_downcase), (.value.account // "" | ascii_downcase)]
         | @tsv' "$_PRINCIPALS_IDENTITY_JSON" 2>/dev/null
}

PRINCIPAL_DISCORD_IDS=""
PRINCIPAL_PHONES=""
PRINCIPAL_NAMES=""
if command -v jq >/dev/null 2>&1 && [ -f "$_PRINCIPALS_IDENTITY_JSON" ]; then
  while IFS=$'\t' read -r _id _phone _display _uname _account; do
    [ -z "$_id" ] && continue
    PRINCIPAL_DISCORD_IDS="$PRINCIPAL_DISCORD_IDS $_id"
    [ -n "$_phone" ] && PRINCIPAL_PHONES="$PRINCIPAL_PHONES $_phone"
    [ -n "$_display" ] && PRINCIPAL_NAMES="$PRINCIPAL_NAMES
$_display"
    [ -n "$_uname" ] && PRINCIPAL_NAMES="$PRINCIPAL_NAMES
$_uname"
    [ -n "$_account" ] && PRINCIPAL_NAMES="$PRINCIPAL_NAMES
$_account"
  done < <(_principals_jq)
fi
PRINCIPAL_DISCORD_IDS="${PRINCIPAL_DISCORD_IDS# }"
PRINCIPAL_PHONES="${PRINCIPAL_PHONES# }"

# is_principal <id-or-phone-or-name> — matches a Discord id, phone, or
# name/username/account, case-insensitively for names.
is_principal() {
  local x="$1"
  local lowered
  lowered="$(printf '%s' "$x" | tr '[:upper:]' '[:lower:]')"
  local id
  for id in $PRINCIPAL_DISCORD_IDS; do
    [ "$x" = "$id" ] && return 0
  done
  local phone
  for phone in $PRINCIPAL_PHONES; do
    [ "$x" = "$phone" ] && return 0
  done
  local name
  while IFS= read -r name; do
    [ -z "$name" ] && continue
    [ "$lowered" = "$name" ] && return 0
  done <<< "$PRINCIPAL_NAMES"
  return 1
}
