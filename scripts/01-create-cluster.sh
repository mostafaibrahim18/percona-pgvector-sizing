#!/usr/bin/env bash
# Create the single-node Kind cluster.
source "$(dirname "$0")/lib.sh"

if kind get clusters 2>/dev/null | grep -qx "$KIND_CLUSTER"; then
  ok "Kind cluster '$KIND_CLUSTER' already exists"
else
  log "Creating Kind cluster '$KIND_CLUSTER'..."
  kind create cluster --name "$KIND_CLUSTER" --config "$ROOT/kind/kind-config.yaml" --wait 120s
fi

kubectl cluster-info --context "kind-${KIND_CLUSTER}" >/dev/null
kubectl get nodes
ok "Cluster is up"
