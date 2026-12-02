#!/usr/bin/env bash
# Change the database container memory limit in the PerconaPGCluster, then wait
# for the Operator to roll the pod and PostgreSQL to be ready again.
# Usage: ./scripts/set-pod-limit.sh 2Gi
source "$(dirname "$0")/lib.sh"

LIMIT="${1:?usage: set-pod-limit.sh <memory, e.g. 2Gi>}"

current="$(kc get pod "$(primary_pod)" -o jsonpath='{.spec.containers[?(@.name=="database")].resources.limits.memory}' 2>/dev/null || true)"
if [[ "$current" == "$LIMIT" ]]; then
  ok "Pod limit is already $LIMIT"
  exit 0
fi

log "Setting database container memory limit: ${current:-?} -> $LIMIT"
kc patch perconapgcluster "$PG_CLUSTER" --type=json -p "[
  {\"op\": \"replace\", \"path\": \"/spec/instances/0/resources/limits/memory\", \"value\": \"$LIMIT\"},
  {\"op\": \"replace\", \"path\": \"/spec/instances/0/resources/requests/memory\", \"value\": \"$LIMIT\"}
]"

log "Waiting for the pod to be replaced with the new limit..."
for _ in $(seq 1 90); do
  pod="$(primary_pod)"
  if [[ -n "$pod" ]]; then
    lim="$(kc get pod "$pod" -o jsonpath='{.spec.containers[?(@.name=="database")].resources.limits.memory}' 2>/dev/null || true)"
    ready="$(kc get pod "$pod" -o jsonpath='{.status.containerStatuses[?(@.name=="database")].ready}' 2>/dev/null || true)"
    if [[ "$lim" == "$LIMIT" && "$ready" == "true" ]]; then
      ok "Pod $pod is ready with limit $LIMIT"
      exit 0
    fi
  fi
  sleep 10
done
die "Pod did not come back with limit $LIMIT. Check: kubectl -n $NAMESPACE get pods"
