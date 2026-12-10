#!/bin/sh
# What the one-off Jobs could change (#541), printed for a before/after diff: admission's schema
# and database settings, the bucket's lifecycle rules, the Temporal namespace's search attributes.
# Needs KUBECONFIG set to the rehearsal's cluster.
set -eu
# pg_dump 17.6+ wraps its output in a random \restrict token; it is not the schema
kubectl -n kp exec deploy/kp-sit-postgres -- pg_dump -U kp --schema-only admission | grep -v '^\\\(un\)\{0,1\}restrict '
kubectl -n kp exec deploy/kp-sit-postgres -- psql -U kp -d admission -Atc \
  "SELECT setconfig FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase WHERE d.datname = 'admission'"
kubectl -n kp exec deploy/kp-sit-postgres -- psql -U kp -d admission -Atc \
  "SELECT tenant_id, source_id, projections, profile_seq FROM source ORDER BY 1, 2"
kubectl -n kp exec deploy/kp-api -- python -c '
import json
from kp_admission.storage import S3ObjectStore
store = S3ObjectStore.from_env()
print(json.dumps(store.client.get_bucket_lifecycle_configuration(Bucket=store.bucket)["Rules"]))'
kubectl -n kp-deps exec deploy/temporal -- temporal operator search-attribute list --namespace kp
