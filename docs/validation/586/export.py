"""#586: read-only export of what profile.py needs from one deployment of the platform.

    uv run python docs/validation/586/export.py --out DIR --since 2026-12-20T09:00:00Z \\
        [--temporal ADDRESS] [--namespace NS] [--dsn DSN] \\
        (--log-dir DIR | [--kubeconfig FILE] [--context NAME] --k8s-namespace NS [--selector SEL])

Writes into --out:
- db/<table>.csv: the timing columns of the process requests created at or after --since, their
  batches, outbox rows, canonical revisions and the Source's `document_id` of each Document,
  and db/clock.json: one reading of the database's clock against this machine's;
- histories/<namespace>/: the workflow of each of those requests and its children (the summary's
  summary_chunks), each event cut to its id, time, type, workflow or Activity type, task queue,
  scheduled event and attempt: no payload (inputs name the Source's files), no failure text;
  _list.json names each file with its workflow id, run id and parent;
- logs/: the api's log, from `kubectl logs` of each pod --selector picks (also the previous
  log of each of its containers that restarted), or the *.log files of --log-dir (a stack without
  Kubernetes, such as tools.e2e.up's --out).

Defaults come from the variables the platform's roles read: TEMPORAL_ADDRESS, TEMPORAL_NAMESPACE,
KP_ADMISSION_DATABASE_URL. It only reads: the database session is read-only, Temporal is read,
and nothing runs inside a pod.
"""

import argparse
import asyncio
import csv
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import psycopg
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

IN_WINDOW = "SELECT {key} FROM request WHERE kind = 'process' AND created_at >= %(since)s"
QUERIES = {
    "request": "SELECT request_id, kind, document_uid, batch_id, state, final_state FROM request"
    " WHERE kind = 'process' AND created_at >= %(since)s",
    "batch": "SELECT batch_id, created_at, finalized_at FROM batch WHERE batch_id IN ("
    + IN_WINDOW.format(key="batch_id")
    + ")",
    "outbox": "SELECT request_id, dispatched_at FROM outbox WHERE request_id IN ("
    + IN_WINDOW.format(key="request_id")
    + ")",
    "canonical_revision": "SELECT request_id, accepted_at FROM canonical_revision WHERE"
    " request_id IN (" + IN_WINDOW.format(key="request_id") + ")",
    "document": "SELECT document_uid, document_id FROM document WHERE document_uid IN ("
    + IN_WINDOW.format(key="document_uid")
    + ")",
}
# the only attributes profile.py reads, with the only fields of each it reads
KEEP = {
    "workflowType": ("name",),
    "activityType": ("name",),
    "taskQueue": ("name", "normalName"),
    "scheduledEventId": None,
    "attempt": None,
}
CHILD_STARTED = "EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_STARTED"


def slim(event: dict) -> dict:
    out = {k: event[k] for k in ("eventId", "eventTime", "eventType")}
    for key, value in event.items():
        if key.endswith("EventAttributes"):
            out[key] = {
                k: {s: value[k][s] for s in fields if s in value[k]} if fields else value[k]
                for k, fields in KEEP.items()
                if k in value
            }
    return out


def write_history(
    target: Path, workflow_id: str, run_id: str, parent_id: str | None, events: list[dict]
) -> dict:
    """Writes one history cut by slim() and returns its _list.json entry. The file is named by a
    digest: a child's workflow id holds slashes."""
    name = hashlib.sha256(f"{workflow_id}\0{run_id}".encode()).hexdigest()[:24] + ".json"
    (target / name).write_text(json.dumps({"events": [slim(e) for e in events]}))
    return {"id": workflow_id, "run_id": run_id, "parent_id": parent_id, "file": name}


def child_runs(events: list[dict]) -> list[tuple[str, str]]:
    """(workflow id, run id) of each child a history started, from WorkflowHistory.to_json_dict."""
    return [
        (c["workflowId"], c["runId"])
        for e in events
        if e["eventType"] == CHILD_STARTED
        for c in [e["childWorkflowExecutionStartedEventAttributes"]["workflowExecution"]]
    ]


async def export_histories(address: str, namespace: str, request_ids: list[str], out: Path) -> int:
    """The latest run of each request's workflow (its id is the request id) and each child that
    run started: nothing else of the namespace is read, and an earlier run of a request is not."""
    client = await Client.connect(address, namespace=namespace)
    target = out / "histories" / namespace
    target.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []
    gate = asyncio.Semaphore(8)  # a shared Temporal: a few reads at a time

    async def one(workflow_id: str, run_id: str | None, parent_id: str | None) -> None:
        async with gate:
            try:
                history = await client.get_workflow_handle(workflow_id, run_id=run_id).fetch_history()  # fmt: skip
            except RPCError as error:
                if error.status != RPCStatusCode.NOT_FOUND:
                    raise
                print(f"no workflow {workflow_id} in {namespace}", file=sys.stderr)
                return
        events = history.to_json_dict()["events"]
        entries.append(write_history(target, workflow_id, history.run_id, parent_id, events))
        await asyncio.gather(*(one(c, r, workflow_id) for c, r in child_runs(events)))

    await asyncio.gather(*(one(rid, None, None) for rid in request_ids))
    (target / "_list.json").write_text(json.dumps(entries, indent=1))
    return len(entries)


def export_db(dsn: str, since: datetime, out: Path) -> list[str]:
    """Writes the tables and the clock reading; returns the request ids."""
    target = out / "db"
    target.mkdir(parents=True, exist_ok=True)
    request_ids = []
    with psycopg.connect(dsn) as conn:
        conn.read_only = True
        for table, sql in QUERIES.items():
            cursor = conn.execute(sql, {"since": since})  # type: ignore[arg-type]
            rows = cursor.fetchall()
            with (target / f"{table}.csv").open("w", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow([c.name for c in cursor.description or []])
                for row in rows:
                    writer.writerow([v.isoformat() if isinstance(v, datetime) else v for v in row])
            if table == "request":
                request_ids = [row[0] for row in rows]
            print(f"db {table}: {len(rows)} rows", flush=True)
        before = time.time()
        row = conn.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()
        after = time.time()
    assert row is not None
    (target / "clock.json").write_text(
        json.dumps(
            {
                "db_minus_export_host_s": round(float(row[0]) - (before + after) / 2, 4),
                "round_trip_s": round(after - before, 4),
            }
        )
    )
    return request_ids


def kubectl(base: list[str], *args: str) -> subprocess.CompletedProcess:
    done = subprocess.run([*base, *args], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"kubectl {' '.join(args)}: exit {done.returncode}: {done.stderr.strip()}")
    return done


def export_kubectl_logs(args: argparse.Namespace, out: Path) -> int:
    base = ["kubectl", "-n", args.k8s_namespace]
    if args.kubeconfig:
        base += ["--kubeconfig", args.kubeconfig]
    if args.context:
        base += ["--context", args.context]
    pods = kubectl(base, "get", "pods", "-l", args.selector, "-o", "name").stdout.split()
    if not pods:
        raise SystemExit(f"no pod matches {args.selector} in {args.k8s_namespace}: no api log")
    target = out / "logs"
    target.mkdir(parents=True, exist_ok=True)
    since = f"--since-time={args.since.isoformat()}"
    for pod in pods:
        name = pod.removeprefix("pod/")
        # one pod at a time: with -l, kubectl logs keeps only the last 10 lines of each pod
        current = kubectl(base, "logs", pod, "--all-containers", since).stdout
        (target / f"{name}.log").write_text(current)
        # a restarted container's earlier log, by name: --all-containers --previous fails as a
        # whole when a sidecar never restarted
        status = "{range .status.containerStatuses[*]}{.name} {.restartCount}{\"\\n\"}{end}"
        listed = kubectl(base, "get", pod, "-o", f"jsonpath={status}").stdout.split("\n")
        for line in listed:
            container, _, restarts = line.partition(" ")
            if restarts.strip() in ("", "0"):
                continue
            earlier = kubectl(base, "logs", pod, "-c", container, "--previous", since).stdout
            (target / f"{name}.{container}.previous.log").write_text(earlier)
    return len(pods)


def copy_logs(source: Path, out: Path) -> int:
    target = out / "logs"
    target.mkdir(parents=True, exist_ok=True)
    files = sorted(source.glob("*.log"))
    if not files:
        raise SystemExit(f"no *.log file in {source}: no api log")
    for f in files:
        shutil.copy2(f, target / f.name)
    return len(files)


def since_time(text: str) -> datetime:
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise argparse.ArgumentTypeError("--since needs a zone, such as Z")
    return value


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="export.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--since", type=since_time, required=True, help="UTC, e.g. ...T09:00:00Z")
    parser.add_argument("--temporal", default=os.environ.get("TEMPORAL_ADDRESS"))
    parser.add_argument("--namespace", default=os.environ.get("TEMPORAL_NAMESPACE"))
    parser.add_argument("--dsn", default=os.environ.get("KP_ADMISSION_DATABASE_URL"))
    parser.add_argument("--log-dir", type=Path, help="api logs from a directory, no kubectl")
    parser.add_argument("--kubeconfig")
    parser.add_argument("--context")
    parser.add_argument("--k8s-namespace", help="the platform's Kubernetes namespace")
    parser.add_argument("--selector", default="app.kubernetes.io/component=api")
    args = parser.parse_args(argv)
    missing = [
        name
        for name, value in (
            ("--temporal or TEMPORAL_ADDRESS", args.temporal),
            ("--namespace or TEMPORAL_NAMESPACE", args.namespace),
            ("--dsn or KP_ADMISSION_DATABASE_URL", args.dsn),
            ("--log-dir or --k8s-namespace", args.log_dir or args.k8s_namespace),
        )
        if not value
    ]
    if missing:
        parser.error("missing: " + ", ".join(missing))
    args.out.mkdir(parents=True, exist_ok=True)
    request_ids = export_db(args.dsn, args.since, args.out)
    workflows = asyncio.run(export_histories(args.temporal, args.namespace, request_ids, args.out))
    print(f"temporal {args.namespace}: {workflows} workflows", flush=True)
    if args.log_dir:
        print("logs copied", copy_logs(args.log_dir, args.out))
    else:
        print("logs of pods", export_kubectl_logs(args, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
