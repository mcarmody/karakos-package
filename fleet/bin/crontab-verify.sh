#!/usr/bin/env bash
# crontab-verify.sh — thin wrapper, see crontab-verify.py for the real logic.
exec /usr/bin/python3 "$(dirname "${BASH_SOURCE[0]}")/crontab-verify.py" "$@"
