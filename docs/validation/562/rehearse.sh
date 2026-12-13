#!/bin/bash
# The #562 rehearsal of guide 6.9 from an empty kind cluster, as README.md describes it: #541's
# rehearse.sh with everything deployed taken from the product-repo clones, a strict model stand-in
# that serves site names only, and the served model name met as an operator meets it: a first sync
# without profiles.<version>.models (adoption stays check_failed), then a sync that adds it.
# Run from the repository root under the heavy-job lock (the workers run docling):
#
#   scripts/heavy-lock rehearsal-562 -- bash docs/validation/562/rehearse.sh TAG CLONES KUBECONFIG OUT
#
# TAG: the tag of kp-admission:TAG and kp-canonicalization:TAG, built from the clones. CLONES: the
# directory holding the clones kp-admission, kp-canonicalization and knowledge-platform-chart (read
# only). KUBECONFIG: the file kind writes (never ~/.kube/config). OUT: a directory, created, for
# the evidence and the logs. Exit 0 only when every check passed. The cluster is deleted and every
# process it started is stopped on exit, also on failure (pods, events and logs go to OUT/dump).
set -eu
tag=$1 clones=$2 KUBECONFIG=$3 out=$4
export KUBECONFIG
here=docs/validation/562 r541=docs/validation/541
deploy=$clones/knowledge-platform-chart/deploy
mkdir "$out"
pids=()
log() { printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*" | tee -a "$out/steps.log"; }
since() { echo "$(($(date +%s) - $1)) s after $2"; }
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
  if kind get clusters 2> /dev/null | grep -qx kp-562; then
    mkdir -p "$out/dump"
    kubectl get all,jobs,events -A -o wide > "$out/dump/objects.txt" 2>&1
    for pod in $(kubectl -n kp get pods -o name 2> /dev/null); do
      kubectl -n kp logs "$pod" --all-containers > "$out/dump/${pod#pod/}.log" 2>&1
    done
  fi
  for pid in "${pids[@]}"; do kill "$pid" 2> /dev/null; done
  kind delete cluster --name kp-562 --kubeconfig "$KUBECONFIG" > /dev/null 2>&1
  log "exit $status; cluster deleted, stand-ins stopped"
}
trap cleanup EXIT
background() { "$@" & pids+=($!); }

for port in 18703 18711 18712 18780 18781 18782 18783 18784; do
  if lsof -iTCP:$port -sTCP:LISTEN -n -P > /dev/null; then log "FAILED: port $port is busy"; exit 1; fi
done

cat > "$out/images.yaml" <<EOF
image: {admission: {tag: "$tag"}}
profiles:
  paper-pdf-1: {builds: ["$tag"], current: "$tag"}
  markdown-1: {builds: ["$tag"], current: "$tag"}
promoter: {tag: "$tag"}
EOF
values=(-f $r541/values-rehearsal.yaml -f $here/values-562.yaml -f "$out/images.yaml")

log "the strict model stand-in, and its self-check"
background .venv/bin/python $here/models.py 18703 > "$out/models.log" 2>&1
until_ok 90 "the stand-in listens" curl -s -o /dev/null http://127.0.0.1:18703/
{
  for service in vlm summary d3; do
    case $service in d3) path=/d3/v1/systemone profile=vllm-sr/d3-mini ;; *) path=/$service/v1/chat/completions profile=Qwen3.8-27B ;; esac
    for name in "$profile" other-name; do
      printf '%s %s -> %s\n' "$path" "$name" \
        "$(curl -s -o /dev/null -w '%{http_code}' -d "{\"model\": \"$name\"}" "http://127.0.0.1:18703$path")"
    done
  done
  for service in vlm summary; do
    printf 'GET /%s/v1/models -> %s\n' $service "$(curl -s "http://127.0.0.1:18703/$service/v1/models")"
  done
} > "$out/standin-check.txt"
[ "$(grep -c ' -> 404$' "$out/standin-check.txt")" -eq 6 ] || { log "FAILED: stand-in self-check"; exit 1; }
log "ok: the stand-in refuses the profile's and other names (standin-check.txt)"

log "step 2 (before the cluster): the render refusals of profiles.<version>.models"
refuse() {  # refuse NAME EXPECTED YAML: the render must fail with EXPECTED on stderr
  printf '%s\n' "$3" > "$out/refuse-$1.yaml"
  if helm template kp "$deploy/knowledge-platform" "${values[@]}" -f "$out/refuse-$1.yaml" \
    > /dev/null 2> "$out/refuse-$1.err"; then
    log "FAILED: $1 rendered"
    exit 1
  fi
  printf '== %s\n%s\n%s\n' "$1" "$3" "$(cat "$out/refuse-$1.err")" >> "$out/refusals.txt"
  grep -q "$2" "$out/refuse-$1.err" || { log "FAILED: $1 without '$2'"; exit 1; }
}
refuse unknown-key "is not a model service" "profiles: {paper-pdf-1: {models: {vision: site-vlm-a}}}"
refuse undeclared-queue "does not declare" "profiles: {markdown-1: {models: {d3: site-d3-a}}}"
refuse not-a-string "is not a string" "profiles: {paper-pdf-1: {models: {vlm: 123}}}"
set +e
"$deploy/check-config" "kp-admission:$tag" "${values[@]}" -f "$out/refuse-unknown-key.yaml" \
  > "$out/refuse-check-config.out" 2>&1
code=$?
set -e
printf '== deploy/check-config with refuse-unknown-key.yaml: exit %s\n%s\n' "$code" \
  "$(cat "$out/refuse-check-config.out")" >> "$out/refusals.txt"
[ "$code" -ne 0 ] || { log "FAILED: check-config passed a refused render"; exit 1; }
log "ok: three refusals by helm template, check-config exit $code on one"

log "step 0: an empty cluster"
kind create cluster --name kp-562 --kubeconfig "$KUBECONFIG" --config $here/kind.yaml > "$out/kind.log" 2>&1
kind load docker-image --name kp-562 "kp-admission:$tag" "kp-canonicalization:$tag" >> "$out/kind.log" 2>&1
log "ok: cluster kp-562 with both images"

log "step 1: what exists before the chart (stand-ins)"
kubectl apply -f $here/deps.yaml > /dev/null
sh $r541/secrets.sh > /dev/null
kubectl apply -n kp -f "$deploy/sit-dependencies.yaml" > /dev/null
kubectl apply -n kp -f $r541/ingress-standin.yaml > /dev/null
until_ok 600 "PostgreSQL and the object store ready" \
  kubectl wait --for=condition=available --timeout=5s deploy/kp-sit-postgres deploy/kp-sit-s3 -n kp
until_ok 300 "Temporal ready" kubectl wait --for=condition=available --timeout=5s deploy/temporal -n kp-deps
kubectl -n kp-deps exec deploy/temporal -- temporal operator namespace describe --namespace kp \
  > "$out/step1-namespace.txt"
log "ok: temporal operator namespace describe --namespace kp"
background kubectl -n kp port-forward svc/kp-sit-s3 18784:9000 > /dev/null 2>&1
until_ok 30 "port-forward to the object store" curl -s -o /dev/null http://127.0.0.1:18784/health
# the probe creates no bucket and kp-custody must stay absent for the bucket Job: a test bucket
export KP_S3_ENDPOINT=http://127.0.0.1:18784 KP_S3_BUCKET=probe-562 AWS_ACCESS_KEY_ID=kpdev \
  AWS_SECRET_ACCESS_KEY=kpdev-secret AWS_REGION=us-east-1
.venv/bin/python -c 'import boto3, os; boto3.client("s3", endpoint_url=os.environ["KP_S3_ENDPOINT"]).create_bucket(Bucket="probe-562")'
.venv/bin/python "$clones/kp-canonicalization/docs/validation/184/storage_probe.py" > "$out/step1-probe.txt" 2>&1
log "ok: storage_probe.py from the kp-canonicalization clone exit 0 (bucket probe-562)"
unset KP_S3_ENDPOINT KP_S3_BUCKET AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_REGION

log "step 2: check-config with the image about to be deployed (no models)"
"$deploy/check-config" "kp-admission:$tag" "${values[@]}" > "$out/check-config-1.out" 2>&1
[ ! -s "$out/check-config-1.out" ] || { log "FAILED: check-config printed"; exit 1; }
log "ok: check-config exit 0, nothing printed"

# Each apply-adoption run's log is gone a minute later (successfulJobsHistoryLimit 1): keep them.
collect() {
  while true; do
    for component in apply-adoption promoter; do
      # a pod still starting fails the call: never end the loop (set -e holds in this subshell)
      kubectl -n kp logs -l app.kubernetes.io/component=$component --tail=-1 --prefix \
        >> "$out/$component-raw.log" 2> /dev/null || true
    done
    sleep 10
  done
}
# each line once, by its time ("time" is the first field of every JSON line)
adoption() { sort -u "$out/apply-adoption-raw.log" | grep '"time"' | sort -t'"' -k4 > "$out/adoption.log"; }
job_line() {  # job_line JOB: the job and the last log line of its succeeded pod
  local pod
  pod=$(kubectl -n kp get pods -l "job-name=${1#job.batch/}" --field-selector=status.phase=Succeeded -o name | head -1)
  printf '%s %s\n' "$1" "$(kubectl -n kp logs "$pod" | tail -1)"
}
pod_of() {  # pod_of SELECTOR: the newest pod of SELECTOR that is not terminating
  kubectl -n kp get pods -l "$1" -o json | python3 -c '
import json, sys
pods = [p for p in json.load(sys.stdin)["items"] if not p["metadata"].get("deletionTimestamp")]
print(max(pods, key=lambda p: p["metadata"]["creationTimestamp"])["metadata"]["name"])'
}
first_seen() {  # first_seen MEDIA_TYPE REASON: the first log time of that reason
  adoption
  grep "\"media_type\": \"$1\".*\"reason\": \"$2\"" "$out/adoption.log" | head -1 |
    sed 's/.*"time": "\([^"]*\)".*/\1/'
}

log "step 3: the first sync, without profiles.<version>.models"
helm template kp "$deploy/knowledge-platform" -n kp "${values[@]}" > "$out/rendered-1.yaml"
sync1=$(date +%s)
kubectl apply -n kp -f "$out/rendered-1.yaml" > "$out/apply-1.log"
background collect

log "step 4: every Deployment available"
until_ok 1200 "every Deployment available" kubectl wait -n kp --for=condition=available --timeout=5s deploy --all
log "  $(since "$sync1" "the first sync")"
for job in $(kubectl -n kp get jobs -o name | grep -E "kp-(schema|bucket|search-attributes|set-profile)-"); do
  until_ok 300 "$job complete" kubectl -n kp wait --for=condition=complete --timeout=5s "$job"
  job_line "$job" >> "$out/jobs-first.txt"
done
names() {  # names FILE SOURCE: each model worker's start line; all five with model_source SOURCE
  for pair in paper-pdf-1:vlm paper-pdf-1:summary paper-pdf-1:d3 markdown-1:vlm markdown-1:summary; do
    pod=$(pod_of "kp.profile=${pair%:*},kp.queue=${pair#*:}")
    printf '%s %s %s\n' "$pair" "$pod" "$(kubectl -n kp logs "$pod" | grep 'model name sent to' | tail -1)"
  done > "$1"
  [ "$(grep -c "\"model_source\": \"$2\"" "$1")" -eq 5 ]
}
until_ok 120 "five start lines name the Processing Profile's model, model_source profile" \
  names "$out/model-names-1.txt" profile

log "step 5: the promoter makes each build current"
until_ok 900 "promoter ok" grep -q '"message": "promoter ok"' "$out/promoter-raw.log"
for version in paper-pdf-1 markdown-1; do
  kubectl -n kp-deps exec deploy/temporal -- temporal worker deployment describe --namespace kp \
    --name "$version" > "$out/step5-$version.txt" 2>&1 || true
done
log "  $(since "$sync1" "the first sync"); describe names $tag: $(grep -l "$tag" "$out"/step5-*.txt | wc -l | tr -d ' ') of 2"

log "step 6, the failure: adoption stays check_failed for both media types"
failing() {
  [ -n "$(first_seen application/pdf check_failed)" ] && [ -n "$(first_seen text/markdown check_failed)" ]
}
until_ok 1200 "check_failed for application/pdf and text/markdown" failing
log "  $(since "$sync1" "the first sync")"
for media in application/pdf text/markdown; do
  log "  $media: check_started $(first_seen $media check_started), check_failed $(first_seen $media check_failed)"
done
for check in $(grep -o 'adoption check [a-z0-9_-]* failed' "$out/adoption.log" | awk '{print $3}' | sort -u); do
  {
    echo "== $check"
    kubectl -n kp-deps exec deploy/temporal -- temporal workflow result --namespace kp --workflow-id "$check"
  } >> "$out/check-failed-results.txt" 2>&1
done
grep -q INFERENCE_REQUEST_REJECTED "$out/check-failed-results.txt" ||
  { log "FAILED: no INFERENCE_REQUEST_REJECTED in the test workflows' results"; exit 1; }
log "ok: the failed test workflows' results carry INFERENCE_REQUEST_REJECTED (check-failed-results.txt)"
for queue in vlm summary d3; do
  kubectl -n kp logs -l "kp.queue=$queue" --tail=-1 --prefix | grep INFERENCE_REQUEST_REJECTED || true
done > "$out/worker-rejections-1.txt"
kubectl -n kp exec deploy/kp-api -- python -c 'import urllib.request
print(urllib.request.urlopen("http://127.0.0.1:9090/metrics").read().decode())' |
  grep '^kp_admission_adoption_status' > "$out/adoption-status-1.txt" || true
# what a Source meets meanwhile (guide 6.9, when results differ: UNSUPPORTED_FORMAT)
auth="Authorization: Bearer rehearsal-quickstart"  # values-562.yaml's quickstart Source
curl -s -o /dev/null -X PUT -H 'Host: kp-e2e.example' -H "$auth" \
  http://127.0.0.1:18780/v1/resources/qs-early
curl -s -H 'Host: kp-e2e.example' -H "$auth" \
  -H 'Content-Type: application/json' -H "Idempotency-Key: $(uuidgen)" http://127.0.0.1:18780/v1/batches \
  -d '{"items":[{"document_id":"qs:before-adoption","source_version":"1","resources":["qs-early"],"files":[{"path":"a.pdf","role":"main","sha256":"'"$(printf x | shasum -a 256 | cut -c1-64)"'","size":1,"media_type":"application/pdf"}]}]}' \
  > "$out/declare-before-adoption.json"
log "  a PDF declared now: $(grep -o 'UNSUPPORTED_FORMAT\|RESOURCE_NOT_FOUND' "$out/declare-before-adoption.json" | sort -u | tr '\n' ' ')"
wc -l < "$out/models.log" > "$out/models-mark-sync2"

log "step 2 and 3 again: add profiles.<version>.models, check-config, sync"
snapshot() {  # snapshot FILE: each Deployment's generation and its pods' uids
  kubectl -n kp get deploy,pods -o json | python3 -c '
import json, sys
for o in json.load(sys.stdin)["items"]:
    owner = (o["metadata"].get("ownerReferences") or [{}])[0].get("kind")
    if o["kind"] == "Deployment":
        print("deploy", o["metadata"]["name"], "generation", o["metadata"]["generation"])
    elif owner == "ReplicaSet":
        print("pod", o["metadata"]["name"], o["metadata"]["uid"])' | sort > "$1"
}
snapshot "$out/before-sync2.txt"
values+=(-f $here/models-values.yaml)
"$deploy/check-config" "kp-admission:$tag" "${values[@]}" > "$out/check-config-2.out" 2>&1
[ ! -s "$out/check-config-2.out" ] || { log "FAILED: check-config printed"; exit 1; }
helm template kp "$deploy/knowledge-platform" -n kp "${values[@]}" > "$out/rendered-2.yaml"
diff "$out/rendered-1.yaml" "$out/rendered-2.yaml" > "$out/rendered.diff" || true
sync2=$(date +%s)
kubectl apply -n kp -f "$out/rendered-2.yaml" > "$out/apply-2.log"
log "ok: check-config exit 0; applied: $(grep -c configured "$out/apply-2.log") configured, $(grep -c unchanged "$out/apply-2.log") unchanged"
for d in $(kubectl -n kp get deploy -o name); do kubectl -n kp rollout status "$d" --timeout=600s > /dev/null; done
log "ok: every rollout done ($(since "$sync2" "the second sync"))"
snapshot "$out/after-sync2.txt"
diff "$out/before-sync2.txt" "$out/after-sync2.txt" > "$out/replaced.diff" || true
until_ok 120 "five start lines name the site model, model_source deployment" \
  names "$out/model-names-2.txt" deployment

log "step 6, the recovery: both media types applied"
adopted() {
  adoption
  grep -q '"media_type": "application/pdf".*"result": "\(applied\|skipped\)"' "$out/adoption.log" &&
    grep -q '"media_type": "text/markdown".*"result": "\(applied\|skipped\)"' "$out/adoption.log"
}
until_ok 1500 "adoption applied: application/pdf and text/markdown" adopted
log "  $(since "$sync2" "the second sync"), $(since "$sync1" "the first sync")"
grep 'adoption check .* started' "$out/adoption.log" > "$out/checks-started.txt" || true
kubectl -n kp exec deploy/kp-sit-postgres -- psql -U kp -d admission -c \
  "SELECT media_type, version, attempt, started_at FROM adoption_check ORDER BY started_at" > "$out/adoption-check-table.txt"
wc -l < "$out/models.log" > "$out/models-mark-applied"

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
sh $r541/state.sh > "$out/state-before.txt"
jobs=$(kubectl -n kp get jobs -o name | grep -E "kp-(schema|bucket|search-attributes|set-profile)-")
# shellcheck disable=SC2086
kubectl -n kp delete $jobs --wait > /dev/null
kubectl apply -n kp -f "$out/rendered-2.yaml" > "$out/apply-3.log"
for job in $jobs; do
  until_ok 300 "$job complete again" kubectl -n kp wait --for=condition=complete --timeout=5s "$job"
  job_line "$job" >> "$out/jobs-again.txt"
done
sh $r541/state.sh > "$out/state-after.txt"
diff "$out/state-before.txt" "$out/state-after.txt" > "$out/state.diff" ||
  { log "FAILED: the state changed (state.diff)"; exit 1; }
log "ok: the state is unchanged"

log "step 8 and 9: the quick start from outside the cluster, through the ingress stand-in"
curl -fsS -o /dev/null -H 'Host: kp-e2e.example' http://127.0.0.1:18780/healthz
log "ok: /healthz of the api through the ingress stand-in"
# a failure here is recorded and the driver still runs; the script then exits 1 at the end
later=0
if .venv/bin/python $here/quickstart.py "$clones/kp-admission/src/kp_admission" > "$out/quickstart.log" 2>&1; then
  log "ok: the quick start table, the summarized document and the #553 items ($(grep -c '"ok": true' "$out/quickstart.log") checks)"
else
  log "FAILED: quickstart.py: $(grep -c '"ok": false' "$out/quickstart.log") checks (quickstart.log)"
  later=1
fi
if grep -q '"service": "summary".*"model": "site-summary-a", "status": 200' "$out/models.log"; then
  log "ok: the summary worker sent site-summary-a and was answered 200"
else
  log "FAILED: the summary service received no request with site-summary-a"
  later=1
fi
wc -l < "$out/models.log" > "$out/models-mark-driver"

log "#510's driver through kubectl port-forward: its default scenarios (1 to 15 since #588) and the controls"
background kubectl -n kp port-forward svc/kp-api 18782:8080 > "$out/port-forward-api.log" 2>&1
background kubectl -n kp port-forward svc/kp-projection-query 18783:8080 > "$out/port-forward-query.log" 2>&1
until_ok 30 "port-forward to the api" curl -fsS -o /dev/null http://127.0.0.1:18782/healthz
until_ok 30 "port-forward to the query endpoint" curl -fsS -o /dev/null http://127.0.0.1:18783/healthz
background temporal server start-dev --headless --port 18711 --ui-port 18712 --namespace e2e-owners \
  --log-level warn > "$out/owners-temporal.log" 2>&1
until_ok 60 "the owners' Temporal" temporal operator namespace describe --address 127.0.0.1:18711 --namespace e2e-owners
.venv/bin/python $here/driver_config.py "$clones" > "$out/config.json"
.venv/bin/python -m tools.e2e.run "$out/config.json" --evidence "$out/evidence.json" > "$out/driver.log" 2>&1
log "ok: driver exit 0"

log "the names each service received (models.log), by stage"
python3 - "$out" > "$out/models-summary.txt" <<'PY'
import collections, json, sys
from pathlib import Path
out = Path(sys.argv[1])
marks = [int((out / f"models-mark-{m}").read_text()) for m in ("sync2", "applied", "driver")]
stages = ["self-check and the first sync", "the second sync to applied", "the quick start", "the driver"]
counts = collections.Counter()
for number, line in enumerate((out / "models.log").read_text().splitlines(), 1):
    if not line.startswith('{"service"'):
        continue
    stage = stages[sum(number > m for m in marks)]
    request = json.loads(line)
    counts[(stage, request["service"], request["model"], request["status"])] += 1
for (stage, service, model, status), n in sorted(counts.items(), key=lambda c: stages.index(c[0][0])):
    print(f"{stage}: {service} {model} -> {status} x{n}")
PY
cat "$out/models-summary.txt" | tee -a "$out/steps.log"

[ "$later" -eq 0 ] || { log "FAILED: the quick start or the summary request (above)"; exit 1; }
