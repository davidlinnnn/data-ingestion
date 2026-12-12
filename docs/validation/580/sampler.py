"""Sample the paper-pdf inference container's cgroup and process memory once a second.

    KUBECONFIG=... .venv/bin/python -I sampler.py OUT.jsonl

Reads from inside the kind node (docker exec), so each sample's time is the node's clock, the
same clock Temporal's history uses. The container is found through kubectl and re-resolved when
the pod or container changes (rollout restart, OOM restart).
"""

import json
import os
import subprocess
import sys
import time

NODE = os.environ.get("KIND_NODE", "kp-573-control-plane")
SELECTOR = "kp.profile=paper-pdf-1,kp.queue=inference"

SCRIPT = r"""
c=$(find /sys/fs/cgroup/kubelet.slice/kubelet-kubepods.slice -maxdepth 3 -type d -name "cri-containerd-$1.scope" | head -1)
[ -n "$c" ] || { echo "nocg"; exit 0; }
date +%s.%N
cat $c/memory.current $c/memory.peak
grep -E '^(anon|file|kernel|shmem|file_mapped|anon_thp|file_thp|active_anon|inactive_anon|active_file|inactive_file|slab) ' $c/memory.stat
grep -E '^(usage_usec|nr_throttled|throttled_usec) ' $c/cpu.stat
grep -E '^oom_kill ' $c/memory.events
for p in $(cat $c/cgroup.procs); do echo "pid $p"; grep -E '^(VmRSS|VmHWM|RssAnon|Threads):' /proc/$p/status; done
"""


def resolve() -> tuple[str, str, int] | None:
    out = subprocess.run(
        ["kubectl", "-n", "kp", "get", "pod", "-l", SELECTOR, "-o", "json"],
        capture_output=True, text=True,
    )
    if out.returncode:
        return None
    best = None
    for pod in json.loads(out.stdout)["items"]:
        if pod["metadata"].get("deletionTimestamp"):
            continue
        for cs in pod.get("status", {}).get("containerStatuses", []):
            if "running" in cs.get("state", {}) and cs.get("containerID"):
                started = cs["state"]["running"]["startedAt"]
                cand = (started, pod["metadata"]["name"], cs["containerID"].split("//")[1],
                        cs.get("restartCount", 0))
                if best is None or cand > best:
                    best = cand
    return best and best[1:]


def sample(cid: str) -> dict | None:
    out = subprocess.run(["docker", "exec", NODE, "sh", "-c", SCRIPT, "sh", cid],
                         capture_output=True, text=True)
    lines = out.stdout.split("\n")
    if not lines or lines[0].strip() in ("", "nocg"):
        return None
    row: dict = {"t": float(lines[0]), "current": int(lines[1]), "peak": int(lines[2])}
    procs = []
    for line in lines[3:]:
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "pid":
            procs.append({"pid": int(parts[1])})
        elif parts[0].endswith(":"):
            procs[-1][parts[0][:-1]] = int(parts[1])
        else:
            row[parts[0]] = int(parts[1])
    row["procs"] = procs
    return row


def main() -> None:
    out = open(sys.argv[1], "a", buffering=1)
    target = None
    last_resolve = 0.0
    while True:
        tick = time.time()
        if target is None or tick - last_resolve > 5:
            target = resolve() or target
            last_resolve = tick
        if target:
            pod, cid, restarts = target
            row = sample(cid)
            if row is None:
                target = None
            else:
                row.update(pod=pod, cid=cid[:12], restarts=restarts)
                out.write(json.dumps(row) + "\n")
        time.sleep(max(0.0, 1.0 - (time.time() - tick)))


if __name__ == "__main__":
    main()
