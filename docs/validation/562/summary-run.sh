#!/bin/bash
# The #562 rehearsal's summary addendum: what the main run could not show. The adoption check's
# files and the driver's documents are too short to be summarized, so no request reached the
# summary service there. This run deploys as rehearse.sh does, with profiles.<version>.models
# from the start, waits for both media types applied, submits one Markdown document long enough to
# be summarized through the ingress stand-in, and keeps the stand-in's log and the summary's
# outcome. Run from the repository root under the heavy-job lock:
#
#   scripts/heavy-lock rehearsal-562 -- bash docs/validation/562/summary-run.sh TAG CLONES KUBECONFIG OUT
#
# Arguments as rehearse.sh's. The cluster is deleted and every process it started is stopped on
# exit, also on failure.
set -eu
tag=$1 clones=$2 KUBECONFIG=$3 out=$4
export KUBECONFIG
here=docs/validation/562 r541=docs/validation/541
deploy=$clones/knowledge-platform-chart/deploy
mkdir "$out"
pids=()
log() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*" | tee -a "$out/steps.log"; }
until_ok() {  # until_ok SECONDS WHAT COMMAND...: retry every 10 s
  local limit=$1 what=$2 start
  shift 2
  start=$(date +%s)
  until "$@" > /dev/null 2>&1; do
    [ $(($(date +%s) - start)) -lt "$limit" ] || { log "FAILED: $what"; exit 1; }
    sleep 10
  done
  log "ok: $what ($(($(date +%s) - start)) s)"
}
cleanup() {
  status=$?
  set +e
  for pid in "${pids[@]}"; do kill "$pid" 2> /dev/null; done
  kind delete cluster --name kp-562 --kubeconfig "$KUBECONFIG" > /dev/null 2>&1
  log "exit $status; cluster deleted, stand-ins stopped"
}
trap cleanup EXIT
for port in 18703 18780 18781; do
  if lsof -iTCP:$port -sTCP:LISTEN -n -P > /dev/null; then log "FAILED: port $port is busy"; exit 1; fi
done
cat > "$out/images.yaml" <<EOF
image: {admission: {tag: "$tag"}}
profiles:
  paper-pdf-1: {builds: ["$tag"], current: "$tag"}
  markdown-1: {builds: ["$tag"], current: "$tag"}
promoter: {tag: "$tag"}
EOF
values=(-f $r541/values-rehearsal.yaml -f $here/values-562.yaml -f "$out/images.yaml" -f $here/models-values.yaml)

.venv/bin/python $here/models.py 18703 > "$out/models.log" 2>&1 &
pids+=($!)
until_ok 90 "the strict model stand-in listens" curl -s -o /dev/null http://127.0.0.1:18703/
kind create cluster --name kp-562 --kubeconfig "$KUBECONFIG" --config $here/kind.yaml > "$out/kind.log" 2>&1
kind load docker-image --name kp-562 "kp-admission:$tag" "kp-canonicalization:$tag" >> "$out/kind.log" 2>&1
kubectl apply -f $here/deps.yaml > /dev/null
sh $r541/secrets.sh > /dev/null
kubectl apply -n kp -f "$deploy/sit-dependencies.yaml" > /dev/null
kubectl apply -n kp -f $r541/ingress-standin.yaml > /dev/null
until_ok 600 "PostgreSQL, the object store and Temporal ready" kubectl wait --for=condition=available \
  --timeout=5s deploy/kp-sit-postgres deploy/kp-sit-s3 -n kp
until_ok 300 "Temporal ready" kubectl wait --for=condition=available --timeout=5s deploy/temporal -n kp-deps
"$deploy/check-config" "kp-admission:$tag" "${values[@]}"
helm template kp "$deploy/knowledge-platform" -n kp "${values[@]}" | kubectl apply -n kp -f - > "$out/apply.log"
log "synced with profiles.<version>.models"
until_ok 1200 "every Deployment available" kubectl wait -n kp --for=condition=available --timeout=5s deploy --all
kubectl -n kp logs -l kp.queue=summary --tail=-1 --prefix | grep 'model name sent to' > "$out/model-names.txt"
# the apply-adoption run that applies logs it; keep every run's log (they are gone a minute later)
adopted() {
  kubectl -n kp logs -l app.kubernetes.io/component=apply-adoption --tail=-1 >> "$out/adoption-raw.log" 2> /dev/null || true
  grep -q '"media_type": "application/pdf".*"result": "\(applied\|skipped\)"' "$out/adoption-raw.log" &&
    grep -q '"media_type": "text/markdown".*"result": "\(applied\|skipped\)"' "$out/adoption-raw.log"
}
until_ok 900 "adoption applied: application/pdf and text/markdown" adopted

.venv/bin/python $here/quickstart.py "$clones/kp-admission/src/kp_admission" summary > "$out/quickstart.log" 2>&1 ||
  { log "FAILED: quickstart.py summary (quickstart.log)"; exit 1; }
log "ok: the summarized document's request succeeded"
grep '"service": "summary"' "$out/models.log" > "$out/summary-requests.log" || true
grep -q '"model": "site-summary-a", "status": 200' "$out/summary-requests.log" ||
  { log "FAILED: no summary request with site-summary-a answered 200"; exit 1; }
log "ok: summary requests: $(grep -c . "$out/summary-requests.log"), with site-summary-a and 200: $(grep -c '"model": "site-summary-a", "status": 200' "$out/summary-requests.log")"
uid=$(grep -o '"document_uid": "doc_[0-9a-f]*"' "$out/quickstart.log" | head -1 | cut -d'"' -f4)
# the Document Summary's outcome, as the summary worker wrote it (stages/summary.py)
kubectl -n kp exec deploy/kp-api -- python -c '
import json, sys
from kp_admission.storage import S3ObjectStore
store = S3ObjectStore.from_env()
pages = store.client.get_paginator("list_objects_v2").paginate(
    Bucket=store.bucket, Prefix=f"documents/{sys.argv[1]}/items/")
for page in pages:
    for item in page.get("Contents", []):
        if item["Key"].endswith("/outcome.json"):
            body = store.client.get_object(Bucket=store.bucket, Key=item["Key"])["Body"].read()
            print(item["Key"], body.decode())' "$uid" > "$out/outcomes.txt"
grep -q "outcome.json" "$out/outcomes.txt" || { log "FAILED: no outcome of the document"; exit 1; }
log "ok: the outcomes of the document's items are in outcomes.txt"
