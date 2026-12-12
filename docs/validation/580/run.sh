#!/bin/bash
# #580: papers through a deployed platform one at a time, the paper-pdf inference worker's memory
# sampled by sampler.py (started separately), a snapshot of its cgroup and mappings at each
# paper's end (snap.sh).
#
#   bash run.sh seq OUT PASSES [paper-prefix ...]   one fresh container, PASSES passes in order
#   bash run.sh fresh OUT [paper-prefix ...]        a fresh container per paper (the control)
#
# Environment: KUBECONFIG (the cluster, namespace kp), CORPUS (the folder of NN-*.pdf papers),
# E2E_ROOT (a checkout whose .venv runs #510's driver tools.e2e.run), E2E_CONFIG (its config),
# KIND_NODE (the node container, for snap.sh). Temporal's frontend on 127.0.0.1:18985, the api
# and the query service are port-forwarded to 18982 and 18983 (started here when down).
# One paper at a time: the next starts once that paper's paper-pdf workflow has closed and no
# workflow runs in namespace kp. A timeout or an unexpected workflow count aborts the run.
set -u
mode=$1 out=$2; shift 2
passes=1
if [ "$mode" = seq ]; then passes=$1; shift; fi
HERE=$(cd "$(dirname "$0")" && pwd)
NODE=${KIND_NODE:-kp-573-control-plane}
DEP=${INFERENCE_DEPLOYMENT:-kp-paper-pdf-1-inference-rehearsal-573}
SEL=kp.profile=paper-pdf-1,kp.queue=inference
T="temporal --address 127.0.0.1:18985 --namespace kp"
mkdir -p "$out/driver"
marks=$out/marks.tsv
mark() { printf '%s\t%s\n' "$(date +%s.%N)" "$*" >> "$marks"; printf '%s %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { mark "ABORT $*"; exit 1; }

papers=()
if [ $# -gt 0 ]; then
  for p in "$@"; do papers+=("$(ls "$CORPUS"/"$p"-*.pdf)"); done
else
  for f in "$CORPUS"/[0-2][0-9]-*.pdf; do papers+=("$f"); done
fi

ensure_pf() {  # ensure_pf PORT SVC
  curl -fsS -m 3 -o /dev/null "http://127.0.0.1:$1/healthz" && return 0
  pkill -f "port-forward svc/$2 $1:8080"
  nohup kubectl -n kp port-forward "svc/$2" "$1:8080" >> "$out/pf-$1.log" 2>&1 &
  for _ in $(seq 1 20); do
    curl -fsS -m 3 -o /dev/null "http://127.0.0.1:$1/healthz" && { mark "pf $1 started"; return 0; }
    sleep 1
  done
  die "pf $1"
}

pod_info() { kubectl -n kp get pod -l $SEL -o jsonpath='{range .items[*]}{.metadata.name} {.status.containerStatuses[0].containerID} {.status.containerStatuses[0].restartCount}{"\n"}{end}'; }

snap() {  # snap LABEL
  local line cid
  line=$(pod_info | tail -1)
  cid=${line#* containerd://}; cid=${cid%% *}
  mark "snap $1 pod=$line"
  docker exec -i "$NODE" sh -s "$cid" "$1" < "$HERE/snap.sh" >> "$out/snaps.txt" 2>&1
}

fresh_container() {
  mark "restart begin"
  kubectl -n kp rollout restart deploy/$DEP > /dev/null || die "rollout restart"
  kubectl -n kp rollout status deploy/$DEP --timeout=300s > /dev/null || die "rollout status"
  local n=0
  for _ in $(seq 1 200); do
    n=$(pod_info | grep -c .)
    [ "$n" = 1 ] && break
    sleep 2
  done
  [ "$n" = 1 ] || die "old pod still there"
  sleep 10  # the worker starts polling after its weight check
  mark "restart done $(pod_info)"
}

count() { local v; v=$($T workflow count --query "$1" 2>/dev/null | awk '/Total/{print $2}'); echo "${v:--1}"; }

one_paper() {  # one_paper LABEL FILE
  local label=$1 f=$2 drv t0 since started open wf
  ensure_pf 18982 kp-api; ensure_pf 18983 kp-projection-query
  [ "$(count "ExecutionStatus='Running'")" = 0 ] || die "workflows running before $label"
  since=$(date -u -v-2S +%Y-%m-%dT%H:%M:%SZ)
  mark "paper start $label $(basename "$f")"
  t0=$(date +%s)
  (cd "$E2E_ROOT" && exec .venv/bin/python -m tools.e2e.run "$E2E_CONFIG" --scenarios none \
    --files "$f" --evidence "$out/driver/$label.json") > "$out/driver/$label.log" 2>&1 &
  drv=$!
  local idle=0
  while :; do
    sleep 3
    started=$(count "WorkflowType='paper-pdf' AND StartTime > '$since'")
    open=$(count "ExecutionStatus='Running'")
    if [ "$started" -gt 1 ]; then die "$started paper-pdf workflows since $since for $label"; fi
    if [ "$started" = 1 ] && [ "$open" = 0 ]; then idle=$((idle+1)); else idle=0; fi
    [ $idle -ge 2 ] && break
    [ $(( $(date +%s) - t0 )) -gt 1500 ] && die "timeout $label"
  done
  wf=$($T workflow list --query "WorkflowType='paper-pdf' AND StartTime > '$since'" -o json 2>/dev/null | jq -r '.[0].execution.workflowId + " " + .[0].status')
  mark "paper done $label $wf"
  snap "$label"
  # the driver's watcher may hang on a closed keep-alive connection (#579); the workflow decides
  for _ in $(seq 1 15); do kill -0 $drv 2>/dev/null || break; sleep 2; done
  kill $drv 2>/dev/null && mark "driver killed $label"
  wait $drv 2>/dev/null
}

if [ "$mode" = seq ]; then
  fresh_container
  snap "fresh-start"
  for pass in $(seq 1 "$passes"); do
    for f in "${papers[@]}"; do one_paper "p$pass-$(basename "$f" .pdf)" "$f"; done
  done
else
  for f in "${papers[@]}"; do fresh_container; snap "start-$(basename "$f" .pdf)"; one_paper "fresh-$(basename "$f" .pdf)" "$f"; done
fi
mark "end"
