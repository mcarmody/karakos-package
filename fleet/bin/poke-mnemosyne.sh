#!/bin/bash
# Poke Mnemosyne — ad-hoc query wrapper
#
# Usage:
#   poke-mnemosyne.sh "What do you know about the principal's communication preferences?"
#   poke-mnemosyne.sh --job patterns   (run a specific job)
#
# For ad-hoc queries: drops a brief file in inbox/mnemosyne/ and invokes.
# For jobs: passes through to invoke-mnemosyne.sh directly.

set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

WORKSPACE="$KARAKOS_HOME"

# Pass through --job flags directly
if [[ "${1:-}" == "--job" ]]; then
    exec "$WORKSPACE/bin/invoke-mnemosyne.sh" "$@"
fi

MESSAGE="${1:-}"
if [ -z "$MESSAGE" ]; then
    echo "Usage: poke-mnemosyne.sh \"question or task\"" >&2
    echo "       poke-mnemosyne.sh --job TYPE" >&2
    exit 1
fi

# Drop a brief file and invoke
INBOX="$KARAKOS_HOME/inbox/mnemosyne"
mkdir -p "$INBOX"

SLUG=$(echo "$MESSAGE" | tr '[:upper:]' '[:lower:]' | tr -cs '[:alnum:]' '-' | head -c 40 | sed 's/-$//')
BRIEF_FILE="$INBOX/${SLUG}.md"

cat > "$BRIEF_FILE" << EOF
# Ad-hoc Query

$MESSAGE
EOF

exec "$WORKSPACE/bin/invoke-mnemosyne.sh"
