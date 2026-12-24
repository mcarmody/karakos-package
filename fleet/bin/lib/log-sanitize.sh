#!/usr/bin/env bash
# log-sanitize.sh — mask GitHub credentials before they reach a log file or
# JSONL audit trail.
#
# Why: agents/argus/reports/2026-08-29-agent-infrastructure-hardening.md §4(c)
# (recommendation #3). Two layers, per the report's refinement over
# regex-only sanitization:
#   1. Regex, for token-shaped strings even from a source we don't control:
#        gh[pousr]_[A-Za-z0-9]{20,}            classic/fine-grained/App tokens
#        Authorization:\s*(Basic|Bearer)\s+\S+  header leakage
#   2. Literal-value registration — mask the EXACT current token string, not
#      just the regex shape. Catches a leak that doesn't match the pattern
#      (e.g. already base64-wrapped inside a Basic header) the way GitHub
#      Actions' own `::add-mask::` works: the minting step registers its
#      value, the sanitizer doesn't have to guess.
#
# Usage:
#   source bin/lib/log-sanitize.sh
#   register_secret "$TOKEN"              # call once you've read a secret
#   some_cmd 2>&1 | sanitize_log >>file    # pipe subprocess output through this
#   sanitize_line "$line"                 # or sanitize one line at a time

declare -a GH_AUTH_REGISTERED_SECRETS=()

register_secret() {
  local val="$1"
  [ -n "$val" ] || return 0
  local existing
  for existing in "${GH_AUTH_REGISTERED_SECRETS[@]:-}"; do
    [ "$existing" = "$val" ] && return 0
  done
  GH_AUTH_REGISTERED_SECRETS+=("$val")
}

sanitize_line() {
  local line="$1"
  # Regex layer.
  line="$(printf '%s' "$line" | sed -E \
    -e 's/gh[pousr]_[A-Za-z0-9]{20,}/***REDACTED-TOKEN***/g' \
    -e 's/(Authorization:[[:space:]]*(Basic|Bearer)[[:space:]]+)[^[:space:]]+/\1***REDACTED***/gI')"
  # Literal-value layer.
  local secret
  for secret in "${GH_AUTH_REGISTERED_SECRETS[@]:-}"; do
    [ -n "$secret" ] || continue
    line="${line//$secret/***REDACTED-TOKEN***}"
  done
  printf '%s\n' "$line"
}

sanitize_log() {
  local line
  while IFS= read -r line; do
    sanitize_line "$line"
  done
}
