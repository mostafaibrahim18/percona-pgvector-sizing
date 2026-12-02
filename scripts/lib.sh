#!/usr/bin/env bash
# Shared helpers. Sourced by every script in scripts/.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load lab.conf. A value already set in the enviro nment wins, so
# `ROWS=200000 ./scripts/...` overrides the file for one command.
if [[ -f "$ROOT/lab.conf" ]]; then
  while IFS='=' read -r key value; do
    [[ -z "$key" || "$key" == \#* ]] && continue
    [[ -z "${!key:-}" ]] && export "$key=$value"
  done < "$ROOT/lab.conf"
fi

: "${KIND_CLUSTER:=pgvector-lab}"
: "${OPERATOR_VERSION:=3.1.0}"
: "${NAMESPACE:=postgres-operator}"
: "${PG_CLUSTER:=cluster1}"
: "${LOCAL_PG_PORT:=5432}"

LABEL_CLUSTER="postgres-operator.crunchydata.com/cluster=${PG_CLUSTER}"
LABEL_PRIMARY="${LABEL_CLUSTER},postgres-operator.crunchydata.com/role=primary"

log()  { printf '\033[1;34m[%s]\033[0m %s\n' "$(date +%H:%M:%S)" "$*"; }
ok()   { printf '\033[1;32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

kc() { kubectl -n "$NAMESPACE" "$@"; }

# Name of the current primary pod (empty if none yet)
primary_pod() {
  kc get pod -l "$LABEL_PRIMARY" -o jsonpath='{.items[0].metadata.name}' 2>/dev/null || true
}

# Run SQL as the postgres superuser inside the database container
psql_pod() {
  local db="$1"; shift
  kc exec "$(primary_pod)" -c database -- psql -X -v ON_ERROR_STOP=1 -d "$db" -tA "$@"
}

# Wait until the PerconaPGCluster reports state=ready
wait_cluster_ready() {
  local timeout="${1:-900}" waited=0 state=""
  log "Waiting for ${PG_CLUSTER} to be ready (timeout ${timeout}s)..."
  while (( waited < timeout )); do
    state="$(kc get perconapgcluster "$PG_CLUSTER" -o jsonpath='{.status.state}' 2>/dev/null || true)"
    if [[ "$state" == "ready" && -n "$(primary_pod)" ]]; then
      ok "Cluster ready, primary pod: $(primary_pod)"
      return 0
    fi
    sleep 10; waited=$((waited + 10))
    printf '  ...state=%s (%ss)\n' "${state:-<none>}" "$waited"
  done
  die "Cluster not ready after ${timeout}s. Check: kubectl -n $NAMESPACE get pods"
}
