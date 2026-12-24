#!/usr/bin/env bash
# pdf-text.sh — fetch a PDF (URL or path), extract its text, optionally search it.
#
# Why: the WebFetch tool cannot read PDFs (it reports "binary content" and just
# saves the file). This does download + pdftotext + rg in one command.
#
#   bin/pdf-text.sh https://example.org/report.pdf -e 'place of honor' -C 2
#   bin/pdf-text.sh /tmp/report.pdf --pages 40-60 | xargs sed -n '1,80p'
#   bin/pdf-text.sh <url> --out /tmp/report.txt
#
# Usage: pdf-text.sh <url-or-path> [-e PATTERN]... [-C N] [--pages A-B] [--out FILE]
#   -e PATTERN   case-insensitive rg pattern (repeatable); matches go to stdout
#                with line numbers and -C context lines (default 3)
#   --pages A-B  extract only that page range (separate cache entry)
#   --out FILE   also copy the extracted text to FILE
# Without -e, the path of the cached .txt is printed to stdout so it can be
# piped on to sed/rg. All progress and diagnostics go to stderr.
#
# Cache: ${XDG_CACHE_HOME:-$HOME/.cache}/pdf-text/ — PDFs named <sha1(url)>.pdf,
# text next to them. A non-empty cached PDF is reused; text is re-extracted only
# if older than the PDF.
#
# Exit codes: 0 ok, 1 download/extract failure, 2 not a PDF (e.g. HTML) or bad
# usage, 3 pdftotext missing.
#
# Notes: OSTI serves full DOE/Sandia reports at
#   https://www.osti.gov/servlets/purl/<OSTI_ID>
# Big scans take minutes (a 46 MB / 349-page scan did), so callers under a
# 2-minute tool ceiling should run this in the background and poll the log.
set -euo pipefail

usage() { sed -n '/^# Usage:/,/^# Without/p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

src="" ctx=3 pages="" out=""
pats=()
while [ $# -gt 0 ]; do
  case "$1" in
    -e) [ $# -ge 2 ] || usage; pats+=("$2"); shift 2 ;;
    -C) [ $# -ge 2 ] || usage; ctx="$2"; shift 2 ;;
    --pages) [ $# -ge 2 ] || usage; pages="$2"; shift 2 ;;
    --out) [ $# -ge 2 ] || usage; out="$2"; shift 2 ;;
    -h|--help) usage ;;
    -*) echo "pdf-text: unknown option $1" >&2; usage ;;
    *) [ -z "$src" ] || usage; src="$1"; shift ;;
  esac
done
[ -n "$src" ] || usage
case "$ctx" in ''|*[!0-9]*) echo "pdf-text: -C needs a number" >&2; exit 2 ;; esac

if ! command -v pdftotext >/dev/null 2>&1; then
  echo "pdf-text: pdftotext not found. Install poppler: sudo apt install poppler-utils" >&2
  exit 3
fi

cache="${XDG_CACHE_HOME:-$HOME/.cache}/pdf-text"
mkdir -p "$cache"

if [[ "$src" =~ ^https?:// ]]; then
  key=$(printf '%s' "$src" | sha1sum | cut -d' ' -f1)
  pdf="$cache/$key.pdf"
  if [ -s "$pdf" ]; then
    echo "pdf-text: using cached $pdf" >&2
  else
    echo "pdf-text: downloading $src" >&2
    tmp="$pdf.part.$$"
    trap 'rm -f "$tmp"' EXIT
    if ! curl -sSL --fail --retry 2 --max-time 600 -o "$tmp" "$src"; then
      echo "pdf-text: download failed" >&2; exit 1
    fi
    mv "$tmp" "$pdf"
    echo "pdf-text: saved $(du -h "$pdf" | cut -f1) to $pdf" >&2
  fi
else
  pdf="$src"
  [ -s "$pdf" ] || { echo "pdf-text: no such file or empty: $pdf" >&2; exit 1; }
  key=$(printf '%s' "$(readlink -f "$pdf")" | sha1sum | cut -d' ' -f1)
fi

if [ "$(head -c 1024 "$pdf" | grep -c '%PDF' || true)" -eq 0 ]; then
  kind=$(file -b "$pdf" | cut -c1-80)
  echo "pdf-text: not a PDF ($kind); the server probably returned a web page. Not extracting." >&2
  [[ "$src" =~ ^https?:// ]] && rm -f "$pdf"
  exit 2
fi

txt="$cache/$key.txt"
pargs=()
if [ -n "$pages" ]; then
  case "$pages" in
    [0-9]*-[0-9]*) ;;
    *) echo "pdf-text: --pages wants A-B" >&2; exit 2 ;;
  esac
  txt="$cache/$key.p${pages}.txt"
  pargs=(-f "${pages%-*}" -l "${pages#*-}")
fi

if [ -s "$txt" ] && [ ! "$pdf" -nt "$txt" ]; then
  echo "pdf-text: using cached text $txt" >&2
else
  echo "pdf-text: extracting text (pdftotext -layout)..." >&2
  pdftotext -layout "${pargs[@]}" "$pdf" "$txt.tmp" || { rm -f "$txt.tmp"; echo "pdf-text: pdftotext failed" >&2; exit 1; }
  mv "$txt.tmp" "$txt"
fi

npages=$(pdfinfo "$pdf" 2>/dev/null | awk '/^Pages:/{print $2}' || true)
npages=${npages:-0}
if [ -n "$pages" ]; then
  a=${pages%-*}; b=${pages#*-}
  [ "$npages" -gt 0 ] && [ "$b" -gt "$npages" ] && b=$npages
  extracted=$(( b - a + 1 ))
else
  extracted=$npages
fi
chars=$(wc -m < "$txt" | tr -d ' ')
echo "pages: $npages  chars: $chars  text: $txt" >&2
if [ "$extracted" -gt 0 ] && [ $(( chars / extracted )) -lt 200 ]; then
  echo "pdf-text: warning: under 200 chars/page; this PDF may be image-only and need OCR (ocrmypdf or tesseract, if installed)." >&2
fi

[ -z "$out" ] || cp "$txt" "$out"

if [ ${#pats[@]} -gt 0 ]; then
  rargs=()
  for p in "${pats[@]}"; do rargs+=(-e "$p"); done
  rc=0
  rg -n -i -C "$ctx" "${rargs[@]}" "$txt" || rc=$?
  [ "$rc" -le 1 ] || exit "$rc"
  [ "$rc" -eq 0 ] || echo "pdf-text: no matches" >&2
else
  echo "$txt"
fi
