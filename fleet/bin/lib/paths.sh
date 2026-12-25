# HELCARAXË path seam for bash. Source it: . "$(dirname "${BASH_SOURCE[0]}")/lib/paths.sh"
# KARAKOS_CORE = engine checkout, KARAKOS_HOME = household instance. Today both are this workspace.
_karakos_paths_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)"
if [ -z "${KARAKOS_CORE:-}" ] && [ -e "$_karakos_paths_root/EXPORT.json" ]; then
  # Sourced from the read-only engine itself: core is the household's core/ when it has one.
  _karakos_paths_home="${KARAKOS_HOME:-${HOME:-$(getent passwd "$(stat -c %U "$_karakos_paths_root")" | cut -d: -f6)}/.karakos/workspace}"
  if [ -d "$_karakos_paths_home/core/lib" ] && [ -e "$_karakos_paths_home/.git" ]; then
    _karakos_paths_root="$_karakos_paths_home/core"
  fi
  unset _karakos_paths_home
fi
: "${KARAKOS_CORE:=$_karakos_paths_root}"
if [ -z "${KARAKOS_HOME:-}" ]; then
  # core/ layout: the household instance is the workspace above core/.
  if [ "$(basename "$KARAKOS_CORE")" = core ] && [ -e "$(dirname "$KARAKOS_CORE")/.git" ]; then
    KARAKOS_HOME="$(dirname "$KARAKOS_CORE")"
  elif [ -e "$KARAKOS_CORE/EXPORT.json" ]; then
    # An exported tree (read-only engine) holds no household.
    KARAKOS_HOME="${HOME:-$(getent passwd "$(stat -c %U "$KARAKOS_CORE")" | cut -d: -f6)}/.karakos/workspace"
  else
    KARAKOS_HOME="$KARAKOS_CORE"
  fi
fi
# A root systemd unit runs with no HOME; under set -u a
# bare $HOME aborts the caller. Fall back to the checkout owner's home.
: "${KARAKOS_SECRETS:=${HOME:-$(getent passwd "$(stat -c %U "$KARAKOS_CORE")" | cut -d: -f6)}/.karakos/secrets}"
: "${KARAKOS_ENGINE:=${HOME:-$(getent passwd "$(stat -c %U "$KARAKOS_CORE")" | cut -d: -f6)}/.karakos/core}"
export KARAKOS_CORE KARAKOS_HOME KARAKOS_SECRETS KARAKOS_ENGINE
unset _karakos_paths_root
# HELCARAXE-D: the household overlay first, then the core default; the overlay path when neither exists.
karakos_config_file() {
  local name="$1" overlay default
  overlay="$KARAKOS_HOME/config/$name"
  default="$KARAKOS_CORE/config/$name"
  if [ -e "$overlay" ]; then printf '%s\n' "$overlay"
  elif [ -e "$default" ]; then printf '%s\n' "$default"
  else printf '%s\n' "$overlay"; fi
}
