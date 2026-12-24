#!/usr/bin/env bash
# arch-review.sh — Invoke a Claude architecture reviewer against plans and proposals.
#
# Usage:
#   review.sh <target> [--model MODEL] [--output FILE] [--context FILE...]
#
# Target: a plan/proposal document (.md file) or directory of docs.
#
# Examples:
#   review.sh plans/network-monitoring.md
#   review.sh plans/network-monitoring.md --context skills/network-discovery/scripts/network-discovery.sh
#   review.sh plans/network-monitoring.md --model opus --output reviews/network-monitoring-review.md

set -euo pipefail

WORKSPACE="${HOME}/.karakos/workspace"
PROMPT_FILE="${WORKSPACE}/skills/arch-review/SYSTEM_PROMPT.md"
DEFAULT_MODEL="opus"
DEFAULT_MAX_TURNS="15"
OUTPUT=""
TARGET=""
MODEL="${DEFAULT_MODEL}"
CONTEXT_FILES=()

# ── Parse args ────────────────────────────────────────────────────────────────

usage() {
    echo "Usage: review.sh <target> [--model MODEL] [--output FILE] [--context FILE...]"
    echo ""
    echo "Targets:"
    echo "  <file>       Review a plan/proposal document"
    echo "  <dir>        Review all .md files in a directory"
    echo ""
    echo "Options:"
    echo "  --model      Claude model (sonnet|opus|haiku). Default: sonnet"
    echo "  --output     Write review to file instead of stdout"
    echo "  --context    Additional files for the reviewer to reference (can be repeated)"
    exit 1
}

if [ $# -lt 1 ]; then
    usage
fi

while [ $# -gt 0 ]; do
    case "$1" in
        --model)
            MODEL="$2"
            shift 2
            ;;
        --output)
            OUTPUT="$2"
            shift 2
            ;;
        --context)
            CONTEXT_FILES+=("$2")
            shift 2
            ;;
        --help|-h)
            usage
            ;;
        *)
            if [ -z "$TARGET" ]; then
                TARGET="$1"
            else
                echo "Error: unexpected argument '$1'"
                usage
            fi
            shift
            ;;
    esac
done

if [ -z "$TARGET" ]; then
    echo "Error: no target specified"
    usage
fi

# ── Resolve target path ──────────────────────────────────────────────────────

resolve_path() {
    local p="$1"
    if [ -e "$p" ]; then
        echo "$p"
    elif [ -e "${WORKSPACE}/${p}" ]; then
        echo "${WORKSPACE}/${p}"
    else
        echo ""
    fi
}

TARGET_PATH=$(resolve_path "$TARGET")
if [ -z "$TARGET_PATH" ]; then
    echo "Error: target not found: $TARGET" >&2
    exit 1
fi

# ── Build review content ──────────────────────────────────────────────────────

build_content() {
    local target="$1"

    if [ -d "$target" ]; then
        echo "=== PLAN DOCUMENTS IN: $target ==="
        echo ""
        find "$target" -name "*.md" -type f | sort | while IFS= read -r f; do
            echo "=== DOCUMENT: $f ==="
            cat "$f"
            echo ""
            echo ""
        done
    elif [ -f "$target" ]; then
        echo "=== PLAN DOCUMENT: $target ==="
        echo ""
        cat "$target"
    fi

    # Append context files
    if [ ${#CONTEXT_FILES[@]} -gt 0 ]; then
        echo ""
        echo "=== ADDITIONAL CONTEXT ==="
        echo ""
        for ctx in "${CONTEXT_FILES[@]}"; do
            local ctx_path
            ctx_path=$(resolve_path "$ctx")
            if [ -n "$ctx_path" ] && [ -f "$ctx_path" ]; then
                echo "--- $ctx_path ---"
                cat "$ctx_path"
                echo ""
            else
                echo "--- $ctx (NOT FOUND) ---"
                echo ""
            fi
        done
    fi
}

# ── Build prompt ──────────────────────────────────────────────────────────────

CONTENT=$(build_content "$TARGET_PATH")

REVIEW_PROMPT="Review the following architecture plan/proposal. Read any referenced existing files in the codebase to verify assumptions and check integration points.

${CONTENT}"

# ── Invoke Claude ─────────────────────────────────────────────────────────────

echo "Architecture review: ${TARGET}" >&2
echo "Model: ${MODEL}" >&2
echo "---" >&2

# Capture the reviewer's stderr instead of discarding it. Previously this used
# `2>/dev/null` under `set -e`, so any claude failure (auth blip, stale env when
# invoked from the long-running MCP server, flag change, max-turns abort) exited
# the script with NO stdout and NO diagnostic — surfacing to the caller as a
# bare "(no output)" with nothing to debug. Now a failure carries
# claude's actual stderr and a clear message, so the next break is diagnosable.
CLAUDE_ERR="$(mktemp)"
set +e
# Prompt via stdin, not argv: a single exec argument caps at ~128KB
# (MAX_ARG_STRLEN); a large target + context made execve fail with E2BIG
# before claude ever ran (same failure class as in code-review).
RESULT=$(printf '%s' "$REVIEW_PROMPT" | claude -p \
    --model "$MODEL" \
    --max-turns "$DEFAULT_MAX_TURNS" \
    --system-prompt-file "$PROMPT_FILE" \
    --allowedTools "Read,Glob,Grep,Bash(git diff:*),Bash(git log:*),Bash(git show:*),Bash(wc:*),Bash(ls:*),Bash(sqlite3:*)" \
    --output-format text \
    2>"$CLAUDE_ERR")
CLAUDE_RC=$?
set -e

if [ "$CLAUDE_RC" -ne 0 ] || [ -z "${RESULT//[[:space:]]/}" ]; then
    {
        echo "Error: architecture reviewer produced no output (claude exit ${CLAUDE_RC})."
        echo "Target: ${TARGET}  Model: ${MODEL}"
        echo "--- claude stderr ---"
        cat "$CLAUDE_ERR"
    } >&2
    rm -f "$CLAUDE_ERR"
    exit 1
fi
rm -f "$CLAUDE_ERR"

# ── Output ────────────────────────────────────────────────────────────────────

if [ -n "$OUTPUT" ]; then
    case "$OUTPUT" in
        /*) OUTPUT_PATH="$OUTPUT" ;;
        *)  OUTPUT_PATH="${WORKSPACE}/${OUTPUT}" ;;
    esac
    mkdir -p "$(dirname "$OUTPUT_PATH")"
    echo "$RESULT" > "$OUTPUT_PATH"
    echo "Review written to: ${OUTPUT_PATH}" >&2
else
    echo "$RESULT"
fi
