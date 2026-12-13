#!/bin/sh
# The rehearsal of guide 6.9 from an empty kind cluster (#541), as README.md describes it: deploy,
# wait for each step's confirmation, re-run the one-off Jobs and diff the state, run #510's driver.
# Run from the repository root under the heavy-job lock (the workers run docling):
#
#   scripts/heavy-lock rehearsal-541 -- sh docs/validation/541/rehearse.sh TAG KUBECONFIG OUT
#
# TAG: the tag of both images, kp-admission:TAG and kp-canonicalization:TAG, built from the split
# trees and present in the local Docker. KUBECONFIG: the file kind writes (never ~/.kube/config).
# OUT: a directory, created, for the evidence and the logs. Exit 0 only when every check passed.
set -eu
tag=$1 KUBECONFIG=$2 out=$3
export KUBECONFIG
here=docs/validation/541
mkdir "$out"
log() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*" | tee -a "$out/steps.log"; }
until_ok() {  # until_ok SECONDS WHAT COMMAND...: retry every 10 s
  limit=$1 what=$2
  shift 2
  start=$(date +%s)
  until "$@" > /dev/null 2>&1; do
    [ $(($(date +%s) - start)) -lt "$limit" ] || { log "FAILED: $what"; exit 1; }
    sleep 10
  done
  log "ok: $what ($(($(date +%s) - start)) s)"
}

cat > "$out/images.yaml" <<EOF
image: {admission: {tag: "$tag"}}
profiles:
  paper-pdf-1: {builds: ["$tag"], current: "$tag"}
  markdown-1: {builds: ["$tag"], current: "$tag"}
promoter: {tag: "$tag"}
EOF
values="-f $here/values-rehearsal.yaml -f $out/images.yaml"

log "step 0: an empty cluster"
kind delete cluster --name kp-541 --kubeconfig "$KUBECONFIG" > /dev/null 2>&1 || true
kind create cluster --name kp-541 --kubeconfig "$KUBECONFIG" --config $here/kind.yaml > "$out/kind.log" 2>&1
kind load docker-image --name kp-541 "kp-admission:$tag" "kp-canonicalization:$tag" >> "$out/kind.log" 2>&1

log "step 1: what exists before the chart (stand-ins)"
kubectl apply -f $here/deps.yaml > /dev/null
sh $here/secrets.sh > /dev/null
kubectl apply -n kp -f deploy/sit-dependencies.yaml > /dev/null
kubectl apply -n kp -f $here/ingress-standin.yaml > /dev/null
lsof -iTCP:18603 -sTCP:LISTEN -n -P > /dev/null || { .venv/bin/python $here/models.py > "$out/models.log" 2>&1 & }
until_ok 300 "PostgreSQL, the object store and Temporal ready" \
  kubectl wait --for=condition=available --timeout=5s deploy/kp-sit-postgres deploy/kp-sit-s3 -n kp
until_ok 300 "Temporal ready" kubectl wait --for=condition=available --timeout=5s deploy/temporal -n kp-deps

log "step 2: check-config with the image about to be deployed"
# shellcheck disable=SC2086
deploy/check-config "kp-admission:$tag" $values
log "ok: check-config exit 0"

log "step 3: the sync"
# shellcheck disable=SC2086
helm template kp deploy/knowledge-platform -n kp $values > "$out/rendered.yaml"
kubectl apply -n kp -f "$out/rendered.yaml" > "$out/apply-1.log"

log "step 4: every Deployment available"
until_ok 1200 "every Deployment available" kubectl wait -n kp --for=condition=available --timeout=5s deploy --all
for job in $(kubectl -n kp get jobs -o name); do
  until_ok 300 "$job complete" kubectl -n kp wait --for=condition=complete --timeout=5s "$job"
  printf '%s %s\n' "$job" "$(kubectl -n kp logs "$job" | tail -1)" >> "$out/jobs-first.txt"
done

log "step 5 and 6: promoter, then adoption applied for both media types"
adopted() {
  kubectl -n kp logs -l app.kubernetes.io/component=apply-adoption --tail=-1 2>/dev/null > "$out/adoption.log" || return 1
  grep -q '"media_type": "application/pdf".*"result": "\(applied\|skipped\)"' "$out/adoption.log" &&
    grep -q '"media_type": "text/markdown".*"result": "\(applied\|skipped\)"' "$out/adoption.log"
}
until_ok 1200 "adoption applied: application/pdf and text/markdown" adopted

log "step 7: every CronJob succeeded once"
kubectl -n kp create job --from=cronjob/kp-expire kp-expire-once > /dev/null
succeeded() {
  for cron in reconcile expire enforce declare scan apply-adoption promoter; do
    kubectl -n kp get jobs -o json | python3 -c '
import json, sys
cron = sys.argv[1]
jobs = json.load(sys.stdin)["items"]
mine = [j for j in jobs if j["metadata"]["name"].startswith(f"kp-{cron}-")]
sys.exit(0 if any(j["status"].get("succeeded") for j in mine) else 1)' "$cron" || return 1
  done
}
until_ok 600 "every CronJob succeeded at least once" succeeded

log "the one-off Jobs again: exit 0, nothing changed"
sh $here/state.sh > "$out/state-before.txt"
jobs=$(kubectl -n kp get jobs -o name | grep -E "kp-(schema|bucket|search-attributes|set-profile)-")
# shellcheck disable=SC2086
kubectl -n kp delete $jobs --wait > /dev/null
kubectl apply -n kp -f "$out/rendered.yaml" > "$out/apply-2.log"
for job in $jobs; do
  until_ok 300 "$job complete again" kubectl -n kp wait --for=condition=complete --timeout=5s "$job"
  printf '%s %s\n' "$job" "$(kubectl -n kp logs "$job" | tail -1)" >> "$out/jobs-again.txt"
done
sh $here/state.sh > "$out/state-after.txt"
diff "$out/state-before.txt" "$out/state-after.txt" && log "ok: the state is unchanged"

log "quick start from outside the cluster"
curl -fsS -o /dev/null http://127.0.0.1:18680/healthz && curl -fsS -o /dev/null http://127.0.0.1:18681/healthz
log "ok: /healthz of the api and the query endpoint"

log "#510's driver: its default scenarios (1 to 15 since #588) and the controls"
lsof -iTCP:18611 -sTCP:LISTEN -n -P > /dev/null || {
  temporal server start-dev --headless --port 18611 --ui-port 18612 --namespace e2e-owners \
    --log-level warn > "$out/owners-temporal.log" 2>&1 &
}
until_ok 60 "the owners' Temporal" temporal operator namespace describe --address 127.0.0.1:18611 --namespace e2e-owners
.venv/bin/python $here/driver_config.py > "$out/config.json"
.venv/bin/python -m tools.e2e.run "$out/config.json" --evidence "$out/evidence.json" > "$out/driver.log" 2>&1
log "ok: driver exit 0"
