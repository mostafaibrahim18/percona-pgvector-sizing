#!/usr/bin/env bash
# Deploy the PerconaPGCluster, wait for it, then enable and check pgvector.
source "$(dirname "$0")/lib.sh"

log "Applying manifests/cr.yaml (PerconaPGCluster '${PG_CLUSTER}')..."
kubectl apply -f "$ROOT/manifests/cr.yaml" -n "$NAMESPACE"

wait_cluster_ready 900

DB="$PG_CLUSTER"   # the Operator creates a user and database named after the cluster

log "Creating the vector extension in database '$DB'..."
psql_pod "$DB" -c "CREATE EXTENSION IF NOT EXISTS vector;"

ver="$(psql_pod "$DB" -c "SELECT extversion FROM pg_extension WHERE extname = 'vector';")"
[[ -n "$ver" ]] || die "pgvector is not installed"
ok "pgvector ${ver} is enabled"

log "PostgreSQL version:"
psql_pod "$DB" -c "SELECT version();"

log "The shared memory mount inside the database container:"
kc exec "$(primary_pod)" -c database -- df -h /dev/shm

log "Pod memory limit:"
kc get pod "$(primary_pod)" -o jsonpath='{range .spec.containers[?(@.name=="database")]}{.resources}{"\n"}{end}'

ok "Database is ready"
