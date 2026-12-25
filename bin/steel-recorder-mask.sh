#!/usr/bin/env bash
# Make sure Steel's session recorder masks every input.
# The steel container loads /app/api/extensions/recorder/dist/inject.js, whose rrweb
# record() call masks only type=password by default, so usernames and card fields
# typed into Steel land in stored session events in the clear. The patch adds
# `maskAllInputs: true`. It lives in the container filesystem, so a container
# recreate drops it: the compose service and `bin/karakos browser start` run this
# for you. Idempotent.
# Exit 0 = masked (already or now), 1 = could not patch.
#   bin/steel-recorder-mask.sh                 patch the running container ($STEEL_CONTAINER)
#   bin/steel-recorder-mask.sh --in-container  patch the file from inside the container
#                                              (the compose service, before Steel starts)
# --selftest: runs the same logic on temp fixtures, no container; asserts an
# unpatchable file exits 1 and a patchable or patched file exits 0.
set -euo pipefail

F=/app/api/extensions/recorder/dist/inject.js
CONTAINER="${STEEL_CONTAINER:-karakos-steel}"
# In-container runner; the selftest and --in-container swap it for a local shell.
dx() { "${KARAKOS_DOCKER:-docker}" exec "$CONTAINER" "$@"; }

ensure_masked() {
  if dx grep -q 'maskAllInputs: true' "$F"; then
    echo "steel recorder: maskAllInputs already on"; return 0
  fi
  dx sh -c "cp $F $F.orig-\$(date +%Y%m%d) && sed -i 's/^\\([[:space:]]*\\)recordCanvas: true\\(,\\{0,1\\}\\)[[:space:]]*\$/\\1maskAllInputs: true,\\n\\1recordCanvas: true\\2/' $F"
  if dx grep -q 'maskAllInputs: true' "$F"; then
    echo "steel recorder: maskAllInputs patched on; new sessions pick it up"; return 0
  fi
  echo "steel recorder: patch did not apply; check the record() options in $F" >&2; return 1
}

selftest() {
  local tmp rc fails=0
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' RETURN
  dx() { "$@"; }
  run_case() {  # name, fixture body, expected exit
    F="$tmp/$1.js"; printf '%b' "$2" >"$F"
    set +e; ensure_masked >/dev/null 2>&1; rc=$?; set -e
    if [ "$rc" -ne "$3" ]; then echo "selftest FAIL: $1 exited $rc, want $3" >&2; fails=$((fails+1)); fi
  }
  run_case unpatchable 'record({\n    emit,\n})\n' 1
  run_case patchable 'record({\n  recordCanvas: true,\n})\n' 0
  grep -q 'maskAllInputs: true' "$tmp/patchable.js" || { echo "selftest FAIL: patchable not patched" >&2; fails=$((fails+1)); }
  # The pinned image's build: deeper indent, last property, no trailing comma.
  run_case last '  record({\n    collectFonts: true,\n    recordCanvas: true\n  });\n' 0
  grep -q '^    maskAllInputs: true,$' "$tmp/last.js" || { echo "selftest FAIL: last not patched" >&2; fails=$((fails+1)); }
  run_case already 'record({\n  maskAllInputs: true,\n  recordCanvas: true,\n})\n' 0
  [ "$fails" -eq 0 ] && echo "selftest ok: unpatchable fails, patchable and patched pass"
  return "$fails"
}

case "${1:-}" in
  --selftest) selftest; exit $? ;;
  --in-container) dx() { "$@"; } ;;
  "") ;;
  *) echo "usage: steel-recorder-mask.sh [--in-container | --selftest]" >&2; exit 2 ;;
esac
ensure_masked
