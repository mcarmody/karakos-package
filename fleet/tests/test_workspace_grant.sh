#!/bin/bash
# Test matrix for bin/workspace-grant.sh.
#
# No test existed for this script (added 2026-08-20, e7102718) despite it
# being the mandated path for every ACL grant in the workspace (CLAUDE.md:
# "never chmod, never o+ ... bin/workspace-grant.sh does the whole procedure").
# Runs entirely against a throwaway KARAKOS_WORKSPACE so it never touches the
# real workspace's ACLs, and always with --no-audit so it never shells out to
# the real perms-audit.sh.
#
# Run: tests/test_workspace_grant.sh   (0 = all pass)

set -uo pipefail

REAL_WS="$HOME/.karakos/workspace"
GRANT="$REAL_WS/bin/workspace-grant.sh"
ME="$(id -un)"

WS="$(mktemp -d /tmp/wgtest-XXXXXX)"
export KARAKOS_WORKSPACE="$WS"

pass=0; fail=0
ok()  { printf '  ok    %s\n' "$1"; pass=$((pass+1)); }
bad() { printf '  FAIL  %s\n' "$1"; fail=$((fail+1)); }

cleanup() { rm -rf "$WS"; }
trap cleanup EXIT

echo "workspace-grant.sh test matrix (sandbox: $WS)"

# --- usage / argument errors -------------------------------------------------

"$GRANT" >/dev/null 2>&1
[ $? = 2 ] && ok "no args: usage exit 2" || bad "no args: usage exit 2"

"$GRANT" "$ME" >/dev/null 2>&1
[ $? = 2 ] && ok "user with no path: usage exit 2" || bad "user with no path: usage exit 2"

"$GRANT" --bogus "$ME" "$WS" >/dev/null 2>&1
[ $? = 2 ] && ok "unknown flag: exit 2" || bad "unknown flag: exit 2"

"$GRANT" no-such-user-xyz123 "$WS" >/dev/null 2>&1
[ $? = 2 ] && ok "nonexistent user: exit 2" || bad "nonexistent user: exit 2"

mkdir -p "$WS/dir"; touch "$WS/dir/f"

"$GRANT" "$ME" /etc/passwd >/dev/null 2>&1
[ $? = 2 ] && ok "path outside workspace: refused, exit 2" || bad "path outside workspace: refused, exit 2"

"$GRANT" "$ME" "$WS/dir/does-not-exist" >/dev/null 2>&1
[ $? = 2 ] && ok "nonexistent path inside workspace: exit 2" || bad "nonexistent path inside workspace: exit 2"

# --- successful grants: file -------------------------------------------------

"$GRANT" --no-audit "$ME" "dir/f" >/dev/null 2>&1
rc=$?
[ $rc = 0 ] && ok "relative path resolves against WORKSPACE root, exit 0" \
            || bad "relative path resolves against WORKSPACE root, exit 0 (got $rc)"

getfacl -c "$WS/dir/f" 2>/dev/null | grep -q "^user:${ME}:r--$" \
  && ok "file grant: r-- named-user ACL applied" \
  || bad "file grant: r-- named-user ACL applied"

# --write on a fresh file
touch "$WS/dir/f2"
"$GRANT" --no-audit --write "$ME" "$WS/dir/f2" >/dev/null 2>&1
getfacl -c "$WS/dir/f2" 2>/dev/null | grep -q "^user:${ME}:rw-$" \
  && ok "--write grant: rw- named-user ACL applied" \
  || bad "--write grant: rw- named-user ACL applied"

# --- successful grants: directory --------------------------------------------

mkdir -p "$WS/adir"
"$GRANT" --no-audit "$ME" "$WS/adir" >/dev/null 2>&1
getfacl -c "$WS/adir" 2>/dev/null | grep -q "^user:${ME}:r-x$" \
  && ok "dir grant: r-x named-user ACL applied" \
  || bad "dir grant: r-x named-user ACL applied"

getfacl -c "$WS/adir" 2>/dev/null | grep -q "^default:user:${ME}:r-x$" \
  && ok "dir grant: matching default ACL applied for future files" \
  || bad "dir grant: matching default ACL applied for future files"

# --- traversal --------------------------------------------------------------

mkdir -p "$WS/a/b/c"
"$GRANT" --no-audit "$ME" "$WS/a/b/c" >/dev/null 2>&1

getfacl -c "$WS/a/b" 2>/dev/null | grep -q "^user:${ME}:--x$" \
  && ok "traversal: immediate parent gets --x" \
  || bad "traversal: immediate parent gets --x"

getfacl -c "$WS/a" 2>/dev/null | grep -q "^user:${ME}:--x$" \
  && ok "traversal: grandparent gets --x" \
  || bad "traversal: grandparent gets --x"

getfacl -c "$WS" 2>/dev/null | grep -q "^user:${ME}:--x$" \
  && ok "traversal: workspace root itself gets --x" \
  || bad "traversal: workspace root itself gets --x"

# traversal must not downgrade an existing richer entry
mkdir -p "$WS/richparent/child"
setfacl -m "u:${ME}:rwx" "$WS/richparent"
"$GRANT" --no-audit "$ME" "$WS/richparent/child" >/dev/null 2>&1
getfacl -c "$WS/richparent" 2>/dev/null | grep -q "^user:${ME}:rwx$" \
  && ok "traversal: existing richer parent entry is not downgraded to --x" \
  || bad "traversal: existing richer parent entry is not downgraded to --x"

# --- --no-audit actually skips the audit step --------------------------------

touch "$WS/dir/f3"
"$GRANT" --no-audit "$ME" "$WS/dir/f3" >/dev/null 2>&1
[ $? = 0 ] && ok "--no-audit: exits 0 without a perms-audit.sh in the sandbox" \
           || bad "--no-audit: exits 0 without a perms-audit.sh in the sandbox"

echo
echo "$pass passed, $fail failed"
[ "$fail" -eq 0 ]
