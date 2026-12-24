#!/usr/bin/env bash
# code-review.sh — Invoke a Claude reviewer agent against files or design docs.
#
# Usage:
#   review.sh <target> [--model MODEL] [--output FILE] [--focus AREA]
#
# Target can be:
#   - A file path (reviewed directly)
#   - A directory (reviews all .py, .sh, .md files)
#   - "staged" (reviews git staged changes)
#   - "branch" (reviews all changes on current branch vs master)
#
# Examples:
#   review.sh docs/message-queue-design.md
#   review.sh lib/taskboard.py --focus robustness
#   review.sh staged
#   review.sh branch --output inbox/amos/review-results.md
#   review.sh bin/herald-relay.py --model opus

set -euo pipefail

WORKSPACE="${HOME}/.karakos/workspace"
PROMPT_FILE="${WORKSPACE}/skills/code-review/SYSTEM_PROMPT.md"
DEFAULT_MODEL="opus"
DEFAULT_MAX_TURNS="10"
OUTPUT=""
FOCUS=""
TARGET=""
MODEL="${DEFAULT_MODEL}"

# ── Parse args ────────────────────────────────────────────────────────────────

usage() {
    echo "Usage: review.sh <target> [--model MODEL] [--output FILE] [--focus AREA]"
    echo ""
    echo "Targets:"
    echo "  <file>       Review a specific file"
    echo "  <dir>        Review all code files in directory"
    echo "  staged       Review git staged changes"
    echo "  branch       Review all changes on current branch vs master"
    echo ""
    echo "Options:"
    echo "  --model      Claude model to use (sonnet|opus|haiku). Default: sonnet"
    echo "  --output     Write review to file instead of stdout"
    echo "  --focus      Focus area: correctness, robustness, security, architecture, design"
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
        --focus)
            FOCUS="$2"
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

# ── Build review content ──────────────────────────────────────────────────────

build_content() {
    local target="$1"

    if [ "$target" = "staged" ]; then
        echo "=== STAGED CHANGES FOR REVIEW ==="
        echo ""
        git -C "$WORKSPACE" diff --cached --stat
        echo ""
        echo "--- Full diff ---"
        echo ""
        git -C "$WORKSPACE" diff --cached
    elif [ "$target" = "branch" ]; then
        local base
        base=$(git -C "$WORKSPACE" merge-base HEAD master 2>/dev/null || echo "master")
        echo "=== BRANCH CHANGES FOR REVIEW ==="
        echo "Branch: $(git -C "$WORKSPACE" branch --show-current)"
        echo "Base: master ($(git -C "$WORKSPACE" rev-parse --short "$base"))"
        echo ""
        echo "--- Commits ---"
        git -C "$WORKSPACE" log --oneline "${base}..HEAD"
        echo ""
        echo "--- Changed files ---"
        git -C "$WORKSPACE" diff --stat "${base}..HEAD"
        echo ""
        echo "--- Full diff ---"
        git -C "$WORKSPACE" diff "${base}..HEAD"
    elif [ -d "$target" ]; then
        echo "=== DIRECTORY REVIEW: $target ==="
        echo ""
        echo "--- Files ---"
        find "$target" -type f \( -name "*.py" -o -name "*.sh" -o -name "*.md" -o -name "*.json" \) | sort
        echo ""
        # Cat each file with a header
        find "$target" -type f \( -name "*.py" -o -name "*.sh" -o -name "*.md" \) -print0 | sort -z | while IFS= read -r -d '' f; do
            echo "=== FILE: $f ==="
            cat "$f"
            echo ""
            echo ""
        done
    elif [ -f "$target" ]; then
        echo "=== FILE REVIEW: $target ==="
        echo ""
        cat "$target"
    else
        # Try as workspace-relative path
        local ws_path="${WORKSPACE}/${target}"
        if [ -f "$ws_path" ]; then
            echo "=== FILE REVIEW: $ws_path ==="
            echo ""
            cat "$ws_path"
        elif [ -d "$ws_path" ]; then
            build_content "$ws_path"
            return
        else
            echo "Error: target not found: $target" >&2
            exit 1
        fi
    fi
}

# ── Build prompt ──────────────────────────────────────────────────────────────

CONTENT=$(build_content "$TARGET")

REVIEW_PROMPT="Review the following code/document.

"

if [ -n "$FOCUS" ]; then
    REVIEW_PROMPT+="Focus especially on: ${FOCUS}

"
fi

REVIEW_PROMPT+="${CONTENT}"

# ── Invoke Claude ─────────────────────────────────────────────────────────────

echo "Reviewing: ${TARGET}" >&2
echo "Model: ${MODEL}" >&2
if [ -n "$FOCUS" ]; then
    echo "Focus: ${FOCUS}" >&2
fi
echo "---" >&2

# Prompt goes via stdin, not argv: a single exec argument is capped at ~128KB
# (MAX_ARG_STRLEN), so any PR-sized diff made execve fail with E2BIG — and the
# old `2>/dev/null` under `set -e` swallowed the "Argument list too long",
# surfacing as an empty error with only the header above.
# Stderr is captured and reported on failure.
CLAUDE_ERR="$(mktemp)"
set +e
RESULT=$(printf '%s' "$REVIEW_PROMPT" | claude -p \
    --model "$MODEL" \
    --max-turns "$DEFAULT_MAX_TURNS" \
    --system-prompt-file "$PROMPT_FILE" \
    --allowedTools "Read,Glob,Grep,Bash(git diff:*),Bash(git log:*),Bash(git show:*),Bash(wc:*)" \
    --output-format text \
    2>"$CLAUDE_ERR")
CLAUDE_RC=$?
set -e

if [ "$CLAUDE_RC" -ne 0 ] || [ -z "${RESULT//[[:space:]]/}" ]; then
    {
        echo "Error: code reviewer produced no output (claude exit ${CLAUDE_RC})."
        echo "Target: ${TARGET}  Model: ${MODEL}"
        echo "--- claude stderr ---"
        cat "$CLAUDE_ERR"
    } >&2
    rm -f "$CLAUDE_ERR"
    exit 1
fi
rm -f "$CLAUDE_ERR"

# ── Scorecard consistency lint (advisory; never fails the script) ─────────────
# Flags Scorecard notes that state an absolute the Issues section contradicts.

LINT_WARNINGS="$(printf '%s' "$RESULT" | python3 -I "$WORKSPACE/core/lib/scorecard_lint.py" || true)"
if [ -n "$LINT_WARNINGS" ]; then
    RESULT+=$'\n\n## Consistency warnings (automatic)\n'"${LINT_WARNINGS}"$'\n'
fi

# ── Output ────────────────────────────────────────────────────────────────────

if [ -n "$OUTPUT" ]; then
    # Resolve relative paths against workspace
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
