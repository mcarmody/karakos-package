#!/usr/bin/env bash
# setup-venv.sh — Create/update the workspace Python venv
# Run this after cloning or when requirements.txt changes.

set -euo pipefail

WORKSPACE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="$WORKSPACE_DIR/.venv"
REQUIREMENTS="$WORKSPACE_DIR/requirements.txt"

if [ ! -d "$VENV_DIR" ]; then
  echo "Creating Python venv at $VENV_DIR..."
  python3 -m venv "$VENV_DIR"
fi

echo "Installing requirements..."
"$VENV_DIR/bin/pip" install --upgrade pip -q
"$VENV_DIR/bin/pip" install -r "$REQUIREMENTS"

echo "Done. Activate with: source $VENV_DIR/bin/activate"
