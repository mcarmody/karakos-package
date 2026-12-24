#!/usr/bin/env bash
# tmux-send-secret.sh - type a secret into a tmux pane without it touching argv
# or the transcript. Masking captured pane output with a guessed pattern can miss
# the prompt's real echo format and leak the value into the transcript. This
# script masks by the literal value and fails closed instead of guessing the
# prompt's format.
#
# Self-contained: needs only bash, tmux, coreutils, grep, awk. Usage:
#   tmux-send-secret.sh --target T (--env-file F --key NAME | --file F)
#                       [--no-enter] [--lines N] [--wait SECS]
# Remote, one hop (the script travels on stdin; the secret file is read on the
# remote host):
#   ssh host 'bash -s' -- --target setup --env-file /path/x.env --key KEY \
#       < bin/tmux-send-secret.sh
# Double hop via the Pi:
#   ssh pi "ssh host 'bash -s' -- --target setup --env-file /path/x.env \
#       --key KEY" < bin/tmux-send-secret.sh
# Env: TMUX_SEND_SECRET_SOCKET adds `-L <socket>` to every tmux call (tests).

target="" envfile="" key="" file="" enter=1 lines=3 wait=2
while [ $# -gt 0 ]; do
  case "$1" in
    --target) target="${2-}"; shift 2 ;;
    --env-file) envfile="${2-}"; shift 2 ;;
    --key) key="${2-}"; shift 2 ;;
    --file) file="${2-}"; shift 2 ;;
    --no-enter) enter=0; shift ;;
    --lines) lines="${2-}"; shift 2 ;;
    --wait) wait="${2-}"; shift 2 ;;
    *) echo "tmux-send-secret: unknown argument: $1" >&2; exit 64 ;;
  esac
done
[ -n "$target" ] || { echo "tmux-send-secret: --target required" >&2; exit 64; }
case "$lines" in ''|*[!0-9]*) echo "tmux-send-secret: --lines must be a number" >&2; exit 64 ;; esac

tm() {
  if [ -n "${TMUX_SEND_SECRET_SOCKET-}" ]; then
    tmux -L "$TMUX_SEND_SECRET_SOCKET" "$@"
  else
    tmux "$@"
  fi
}

val=""
if [ -n "$envfile" ]; then
  [ -n "$key" ] || { echo "tmux-send-secret: --key required with --env-file" >&2; exit 64; }
  if [ -r "$envfile" ]; then
    val=$(K="$key" awk 'index($0, ENVIRON["K"] "=") == 1 { v = substr($0, length(ENVIRON["K"]) + 2); f = 1 } END { if (f) printf "%s", v }' "$envfile")
  fi
  val=${val%$'\r'}
  case "$val" in
    \"*\") val=${val#\"}; val=${val%\"} ;;
    \'*\') val=${val#\'}; val=${val%\'} ;;
  esac
  what="key $key in $envfile"
elif [ -n "$file" ]; then
  [ -r "$file" ] && val=$(cat "$file")
  what="file $file"
else
  echo "tmux-send-secret: need --env-file/--key or --file" >&2; exit 64
fi
if [ -z "$val" ]; then
  echo "tmux-send-secret: empty or missing value for $what" >&2
  exit 2
fi

buf="tsend-$$-$RANDOM"
printf '%s' "$val" | tm load-buffer -b "$buf" - || { echo "tmux-send-secret: load-buffer failed" >&2; exit 1; }
tm paste-buffer -d -b "$buf" -t "$target" || { echo "tmux-send-secret: paste-buffer failed" >&2; exit 1; }
[ "$enter" = 1 ] && tm send-keys -t "$target" Enter

sleep "$wait"

out=$(tm capture-pane -pJ -t "$target" | grep -v '^[[:space:]]*$' | tail -n "$lines")
masked=${out//"$val"/<secret>}

# Fail closed: any 12-char window of the value still visible means the mask
# missed a split or altered copy.
n=${#val}
leak=0
if [ "$n" -lt 12 ]; then
  [[ $masked == *"$val"* ]] && leak=1
else
  i=0
  while [ $((i + 12)) -le "$n" ]; do
    w=${val:i:12}
    if [[ $masked == *"$w"* ]]; then leak=1; break; fi
    i=$((i + 1))
  done
fi

if [ "$leak" = 1 ]; then
  echo "sent; pane output withheld (secret fragment still visible after masking)"
else
  echo "sent to $target; last $lines pane line(s), secret masked:"
  printf '%s\n' "$masked"
fi
unset val out masked w
exit 0
