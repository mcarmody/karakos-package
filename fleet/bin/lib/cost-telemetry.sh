# cost-telemetry.sh - source me, then call: cost_telemetry <agent> [host]
#
# Exports the Claude Code OTel settings (config/cost-telemetry.conf) plus
# OTEL_RESOURCE_ATTRIBUTES=karakos.agent=<agent>,karakos.host=<host> so every
# API call this process (and its children) makes lands in the cost ledger with a
# name. Anything that never calls this is recorded as agent=unattributed.
# An already-exported CLAUDE_CODE_ENABLE_TELEMETRY=0 is respected (kill switch).

. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/paths.sh"
_COST_TELEMETRY_ENV="$(karakos_config_file cost-telemetry.conf)"

cost_telemetry() {
    local agent="${1:-unattributed}" host="${2:-${KARAKOS_HOST:-$(hostname -s 2>/dev/null)}}"
    [ "${CLAUDE_CODE_ENABLE_TELEMETRY:-}" = "0" ] && return 0
    if [ -r "$_COST_TELEMETRY_ENV" ]; then
        set -a; . "$_COST_TELEMETRY_ENV"; set +a
    fi
    # Resource attribute values may not hold spaces, commas, quotes, semicolons or backslashes.
    agent="$(printf '%s' "$agent" | tr -c 'A-Za-z0-9._:/-' '_')"
    host="$(printf '%s' "${host:-unknown}" | tr -c 'A-Za-z0-9._:/-' '_')"
    export OTEL_RESOURCE_ATTRIBUTES="karakos.agent=${agent},karakos.host=${host}"
}
