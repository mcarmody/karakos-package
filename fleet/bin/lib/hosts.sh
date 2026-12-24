# HELCARAXË host seam for bash. Source it: . "$(dirname "${BASH_SOURCE[0]}")/lib/hosts.sh"
# IPs, hostnames and home directories come from config/hosts.json via lib/hosts.py (example fallback, env override).
# Sourcing sets no shell options; the caller's set -e/-u/-o are left as they are.
_karakos_hosts_dir="$(dirname "${BASH_SOURCE[0]}")"
. "$_karakos_hosts_dir/paths.sh"
unset _karakos_hosts_dir

karakos_host_ip() {
  if [ -z "${1:-}" ]; then echo "usage: karakos_host_ip <name>" >&2; return 2; fi
  python3 "$KARAKOS_CORE/lib/hosts.py" ip "$1"
}

karakos_host_name() {
  if [ -z "${1:-}" ]; then echo "usage: karakos_host_name <name>" >&2; return 2; fi
  python3 "$KARAKOS_CORE/lib/hosts.py" hostname "$1"
}

karakos_device_ip() {
  if [ -z "${1:-}" ]; then echo "usage: karakos_device_ip <name>" >&2; return 2; fi
  python3 "$KARAKOS_CORE/lib/hosts.py" device "$1"
}

# The three path helpers below never fail and never print an empty or relative path. If python
# or the config cannot answer, they print the path under this machine's own home (the fallback
# lib/hosts.py itself uses for a host with no "home" key) and return 0.
_karakos_host_path() {  # <hosts.py command> <host name> <suffix under the home directory>
  local out
  out="$(python3 "$KARAKOS_CORE/lib/hosts.py" "$1" "$2" 2>/dev/null)" || out=""
  case "$out" in
    /*) printf '%s\n' "$out" ;;
    *) printf '%s\n' "${HOME:-}$3" ;;
  esac
}

karakos_host_home() {
  if [ -z "${1:-}" ]; then echo "usage: karakos_host_home <name>" >&2; return 2; fi
  _karakos_host_path home "$1" ""
}

karakos_host_workspace() {
  if [ -z "${1:-}" ]; then echo "usage: karakos_host_workspace <name>" >&2; return 2; fi
  _karakos_host_path workspace "$1" "/.karakos/workspace"
}

karakos_host_karakos() {
  if [ -z "${1:-}" ]; then echo "usage: karakos_host_karakos <name>" >&2; return 2; fi
  _karakos_host_path karakos "$1" "/.karakos"
}
