#!/usr/bin/env bash
# research.sh — Invoke a Claude research agent to investigate a topic.
#
# Usage:
#   research.sh "<topic>" [--format FORMAT] [--depth DEPTH] [--model MODEL] [--output FILE]
#
# Formats: chat (default), email, whitepaper
# Depth: quick (3 turns), standard (8 turns), deep (15 turns)
#
# Examples:
#   research.sh "best practices for log rotation"
#   research.sh "is a paid code search tool worth it" --format email
#   research.sh "comparing SQLite and Postgres for a small app" --format whitepaper --depth deep
#   research.sh "current Python LTS releases" --format chat --output inbox/amos/research.md

set -euo pipefail

WORKSPACE="${HOME}/.karakos/workspace"
PROMPT_FILE="${WORKSPACE}/skills/research-agent/SYSTEM_PROMPT.md"
DEFAULT_MODEL="opus"
FORMAT="chat"
DEPTH="standard"
OUTPUT=""
TOPIC=""
MODEL="${DEFAULT_MODEL}"

# ── Parse args ────────────────────────────────────────────────────────────────

usage() {
    echo "Usage: research.sh \"<topic>\" [--format FORMAT] [--depth DEPTH] [--model MODEL] [--output FILE]"
    echo ""
    echo "Formats:"
    echo "  chat         Concise chat-style answer (default)"
    echo "  email        Structured email briefing"
    echo "  whitepaper   Detailed research document"
    echo ""
    echo "Depth:"
    echo "  quick        Fast scan, ~3 turns"
    echo "  standard     Balanced research, ~8 turns (default)"
    echo "  deep         Comprehensive, ~15 turns"
    echo ""
    echo "Options:"
    echo "  --model      Claude model (sonnet|opus|haiku). Default: sonnet"
    echo "  --output     Write result to file instead of stdout"
    exit 1
}

if [ $# -lt 1 ]; then
    usage
fi

while [ $# -gt 0 ]; do
    case "$1" in
        --format)
            FORMAT="$2"
            shift 2
            ;;
        --depth)
            DEPTH="$2"
            shift 2
            ;;
        --model)
            MODEL="$2"
            shift 2
            ;;
        --output)
            OUTPUT="$2"
            shift 2
            ;;
        --help|-h)
            usage
            ;;
        *)
            if [ -z "$TOPIC" ]; then
                TOPIC="$1"
            else
                echo "Error: unexpected argument '$1'" >&2
                usage
            fi
            shift
            ;;
    esac
done

if [ -z "$TOPIC" ]; then
    echo "Error: no research topic specified" >&2
    usage
fi

# Validate format
case "$FORMAT" in
    chat|email|whitepaper) ;;
    *) echo "Error: invalid format '$FORMAT'. Use: chat, email, whitepaper" >&2; exit 1 ;;
esac

# Set max turns and timeout based on depth
case "$DEPTH" in
    quick)    MAX_TURNS=3;  TIMEOUT=1800  ;;   # 30 min
    standard) MAX_TURNS=8;  TIMEOUT=7200  ;;   # 2 hours
    deep)     MAX_TURNS=15; TIMEOUT=14400 ;;   # 4 hours
    *) echo "Error: invalid depth '$DEPTH'. Use: quick, standard, deep" >&2; exit 1 ;;
esac

# ── Build prompt ──────────────────────────────────────────────────────────────

TODAY=$(date '+%Y-%m-%d')

RESEARCH_PROMPT="Research the following topic and produce a report in **${FORMAT}** format.

Topic: ${TOPIC}

Today's date: ${TODAY}

Depth: ${DEPTH} — use your turns wisely. Search multiple sources, cross-reference, then synthesize.

Output format: ${FORMAT}
"

# ── Allowed tools ─────────────────────────────────────────────────────────────
# The research agent gets read-only access to data tools plus web search

ALLOWED_TOOLS="WebSearch,WebFetch,Read,Glob,Grep"
ALLOWED_TOOLS+=",mcp__amos-tools__news"
ALLOWED_TOOLS+=",mcp__amos-tools__memory"
ALLOWED_TOOLS+=",mcp__amos-tools__calendar"
ALLOWED_TOOLS+=",mcp__amos-tools__finance"

# ── Invoke Claude ─────────────────────────────────────────────────────────────

echo "Researching: ${TOPIC}" >&2
echo "Format: ${FORMAT} | Depth: ${DEPTH} (${MAX_TURNS} turns, ${TIMEOUT}s timeout) | Model: ${MODEL}" >&2
echo "---" >&2

# Prompt via stdin and stderr captured, matching code-review/arch-review:
# under `set -e` the old form aborted inside RESULT=$(...) on any claude
# failure, so the `$? -eq 124` timeout check below it never ran and
# `2>/dev/null` left nothing to debug (same failure class as in code-review).
CLAUDE_ERR="$(mktemp)"
set +e
RESULT=$(printf '%s' "$RESEARCH_PROMPT" | timeout "$TIMEOUT" claude -p \
    --model "$MODEL" \
    --max-turns "$MAX_TURNS" \
    --system-prompt-file "$PROMPT_FILE" \
    --allowedTools "$ALLOWED_TOOLS" \
    --output-format text \
    2>"$CLAUDE_ERR")
CLAUDE_RC=$?
set -e

if [ "$CLAUDE_RC" -eq 124 ]; then
    rm -f "$CLAUDE_ERR"
    echo "Error: research timed out after ${TIMEOUT}s (depth=${DEPTH})" >&2
    exit 124
fi

if [ "$CLAUDE_RC" -ne 0 ] || [ -z "${RESULT//[[:space:]]/}" ]; then
    {
        echo "Error: research agent produced no output (claude exit ${CLAUDE_RC})."
        echo "Topic: ${TOPIC}  Model: ${MODEL}"
        echo "--- claude stderr ---"
        cat "$CLAUDE_ERR"
    } >&2
    rm -f "$CLAUDE_ERR"
    exit 1
fi
rm -f "$CLAUDE_ERR"

# ── Output ────────────────────────────────────────────────────────────────────

if [ -n "$OUTPUT" ]; then
    # Resolve relative paths against workspace
    case "$OUTPUT" in
        /*) OUTPUT_PATH="$OUTPUT" ;;
        *)  OUTPUT_PATH="${WORKSPACE}/${OUTPUT}" ;;
    esac
    mkdir -p "$(dirname "$OUTPUT_PATH")"
    echo "$RESULT" > "$OUTPUT_PATH"
    echo "Research written to: ${OUTPUT_PATH}" >&2
else
    echo "$RESULT"
fi
