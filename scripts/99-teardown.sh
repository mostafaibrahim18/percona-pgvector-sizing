#!/usr/bin/env bash
# Delete the whole Kind cluster (Operator, database and data) for a clean run.
source "$(dirname "$0")/lib.sh"

if kind get clusters 2>/dev/null | grep -qx "$KIND_CLUSTER"; then
  log "Deleting Kind cluster '$KIND_CLUSTER'..."
  kind delete cluster --name "$KIND_CLUSTER"
  ok "Deleted"
else
  ok "Nothing to delete"
fi
