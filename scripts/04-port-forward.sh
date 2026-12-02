#!/usr/bin/env bash
# Open a local connection to the primary PostgreSQL pod, for poking around with psql
# or a GUI. The lab's Python scripts don't need this: they open their own.
#
# Note: the <cluster>-primary Service has no selector (the Operator manages its
# endpoints), and kubectl can't port-forward to such a Service, so this forwards
# to the primary pod instead.
#
# Usage: ./scripts/04-port-forward.sh        (Ctrl+C to stop)
source "$(dirname "$0")/lib.sh"

pod="$(primary_pod)"
[[ -n "$pod" ]] || die "No primary pod found. Is the cluster up? (./scripts/03-deploy-db.sh)"

secret="${PG_CLUSTER}-pguser-${PG_CLUSTER}"
user="$(kc get secret "$secret" -o jsonpath='{.data.user}' | base64 -d)"
db="$(kc get secret "$secret" -o jsonpath='{.data.dbname}' | base64 -d)"

ok "Forwarding localhost:${LOCAL_PG_PORT} -> ${pod}:5432"
echo
echo "  Connect from another terminal:"
echo "    PGPASSWORD=\$(kubectl -n $NAMESPACE get secret $secret -o jsonpath='{.data.password}' | base64 -d) \\"
echo "      psql -h 127.0.0.1 -p ${LOCAL_PG_PORT} -U ${user} -d ${db}"
echo
kc port-forward "pod/${pod}" "${LOCAL_PG_PORT}:5432"
