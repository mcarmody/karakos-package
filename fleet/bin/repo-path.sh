#!/usr/bin/env bash
# Resolve a repo name to its canonical checkout path.
#
# There is no prefix rule to learn: ~/repos and workspace/repos hold
# disjoint sets, and several repos sit at a root outside both. Guessing produced
# 48 path-resolution errors over 8 days. Ask this instead.
#
#   repo-path.sh some-repo       -> ~/.karakos/workspace/repos/some-repo
#   repo-path.sh my-repo         -> ~/my-repo
#   repo-path.sh --list          -> every repo and its canonical path
#   repo-path.sh --check my-repo -> canonical path plus branch/dirty state of every
#                                   known duplicate checkout
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

CONFIG="${REPO_PATHS_CONFIG:-$KARAKOS_HOME/config/repo-paths.json}"

usage() { sed -n '2,13p' "$0" | sed 's/^# \?//'; exit 1; }
[[ $# -eq 0 ]] && usage

case "$1" in
  --list)
    python3 - "$CONFIG" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))["repos"]
for name in sorted(d):
    print(f"{name:28s} {d[name]['path']}")
PY
    ;;
  --check)
    [[ $# -lt 2 ]] && usage
    python3 - "$CONFIG" "$2" <<'PY'
import json, subprocess, sys
cfg, name = sys.argv[1], sys.argv[2]
d = json.load(open(cfg))["repos"]
if name not in d:
    sys.exit(f"unknown repo: {name} (try --list)")
entry = d[name]
def state(p):
    try:
        br = subprocess.run(["git","-C",p,"rev-parse","--abbrev-ref","HEAD"],
                            capture_output=True, text=True).stdout.strip()
        when = subprocess.run(["git","-C",p,"log","-1","--format=%cs"],
                              capture_output=True, text=True).stdout.strip()
        dirty = len(subprocess.run(["git","-C",p,"status","--porcelain"],
                                   capture_output=True, text=True).stdout.split("\n")) - 1
        return f"{br or '?':44s} {when or '?':12s} dirty={dirty}"
    except Exception as e:
        return f"unreadable ({e})"
print(f"CANONICAL  {entry['path']}\n           {state(entry['path'])}")
for other in entry.get("otherCheckouts", []):
    print(f"stray      {other}\n           {state(other)}")
PY
    ;;
  -h|--help) usage ;;
  *)
    python3 - "$CONFIG" "$1" <<'PY'
import json, os, sys
cfg, name = sys.argv[1], sys.argv[2]
d = json.load(open(cfg))["repos"]
if name not in d:
    sys.exit(f"unknown repo: {name} (try --list)")
p = d[name]["path"]
if not os.path.isdir(p):
    sys.exit(f"canonical path recorded for {name} does not exist: {p}")
print(p)
PY
    ;;
esac
