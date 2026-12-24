#!/bin/bash
# apply-acl-grants.sh — re-apply the per-file ACL grants in
# config/acl-grants.txt. Idempotent; a missing path is skipped; a user that
# does not exist on this host is skipped. See the header of that file for
# why this exists. Run by gitops-pull-and-restart.py after every pull.
set -uo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"
WORKSPACE=${AMOS_WORKSPACE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
MANIFEST="$(karakos_config_file acl-grants.txt)"
[ -r "$MANIFEST" ] || { echo "apply-acl-grants: no $MANIFEST" >&2; exit 0; }
applied=0 fixed=0
while read -r user perms path; do
  case "$user" in ''|'#'*) continue ;; esac
  id -u "$user" >/dev/null 2>&1 || continue
  target=$WORKSPACE/$path
  [ -e "$target" ] || continue
  current=$(getfacl -p --omit-header "$target" 2>/dev/null | awk -F: -v u="$user" '$1=="user" && $2==u {print $3}')
  if [ "$current" != "$perms" ]; then
    setfacl -m "u:$user:$perms" "$target" && fixed=$((fixed+1))
  fi
  applied=$((applied+1))
done < "$MANIFEST"
echo "apply-acl-grants: $applied grant(s) checked, $fixed re-applied"
