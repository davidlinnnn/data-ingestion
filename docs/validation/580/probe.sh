#!/bin/bash
# probe.sh OUT PAPER-PREFIX PASSES_A PASSES_B: restart the paper-pdf inference Deployment, then run
# probe.py inside the fresh, idle container (kubectl exec), the paper on stdin. Refuses when a
# workflow runs in namespace kp. Environment: KUBECONFIG, CORPUS (as run.sh).
set -u
out=$1 prefix=$2 pa=$3 pb=$4
HERE=$(cd "$(dirname "$0")" && pwd)
DEP=${INFERENCE_DEPLOYMENT:-kp-paper-pdf-1-inference-rehearsal-573}
SEL=kp.profile=paper-pdf-1,kp.queue=inference
mkdir -p "$out"
n=$(temporal --address 127.0.0.1:18985 --namespace kp workflow count --query "ExecutionStatus='Running'" | awk '/Total/{print $2}')
[ "$n" = 0 ] || { echo "refused: $n running"; exit 1; }
kubectl -n kp rollout restart deploy/$DEP > /dev/null && kubectl -n kp rollout status deploy/$DEP --timeout=300s > /dev/null || exit 1
for _ in $(seq 1 100); do [ "$(kubectl -n kp get pod -l $SEL --no-headers | wc -l | tr -d ' ')" = 1 ] && break; sleep 2; done
sleep 10
pod=$(kubectl -n kp get pod -l $SEL -o jsonpath='{.items[0].metadata.name}')
echo "pod $pod $(date -u +%T)" | tee "$out/probe.log"
kubectl -n kp exec -i "$pod" -c worker -- python -c "$(cat "$HERE/probe.py")" "$pa" "$pb" \
  < "$(ls "$CORPUS/$prefix"-*.pdf)" >> "$out/probe.jsonl" 2>> "$out/probe.err"
echo "probe exit $? $(date -u +%T)" | tee -a "$out/probe.log"
