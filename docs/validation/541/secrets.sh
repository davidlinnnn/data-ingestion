#!/bin/sh
# The Secrets that Vault syncs at the company, for the rehearsal (#541): fixed, dev-only values
# whose digests values-rehearsal.yaml holds. Needs KUBECONFIG set to the rehearsal's cluster.
set -eu
kubectl create namespace kp --dry-run=client -o yaml | kubectl apply -f -
secret() { kubectl -n kp create secret generic "$@" --dry-run=client -o yaml | kubectl apply -f -; }
secret kp-admission-db --from-literal=url=postgresql://kp:kp-rehearsal@kp-sit-postgres:5432/admission
secret kp-projection-db --from-literal=url=postgresql://kp:kp-rehearsal@kp-sit-postgres:5432/projection
secret kp-sit-postgres --from-literal=password=kp-rehearsal
secret kp-storage --from-literal=AWS_ACCESS_KEY_ID=kpdev --from-literal=AWS_SECRET_ACCESS_KEY=kpdev-secret
secret kp-tokens --from-literal=canonical=rehearsal-canonical --from-literal=retrieval=rehearsal-retrieval
