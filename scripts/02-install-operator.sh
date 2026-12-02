#!/usr/bin/env bash
# Install the Percona Operator for PostgreSQL from its release bundle.
source "$(dirname "$0")/lib.sh"

BUNDLE_URL="https://raw.githubusercontent.com/percona/percona-postgresql-operator/v${OPERATOR_VERSION}/deploy/bundle.yaml"

log "Creating namespace '$NAMESPACE'..."
kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -

log "Installing Percona Operator for PostgreSQL v${OPERATOR_VERSION}..."
kubectl apply --server-side -f "$BUNDLE_URL" -n "$NAMESPACE"

log "Waiting for the Operator deployment..."
kc rollout status deployment/percona-postgresql-operator --timeout=300s
kc get pods
ok "Operator is running"
