"""#586: read-only export of what profile.py needs from one deployment of the platform.

    python docs/validation/586/export.py --out DIR --since 2026-12-20T09:00:00Z \\
        [--temporal ADDRESS] [--namespace NS] [--dsn DSN] \\
        (--log-dir DIR | [--kubeconfig FILE] [--context NAME] --k8s-namespace NS [--selector SEL])

Writes into --out:
- histories/<namespace>/<workflow id>__<run id>.json: Temporal's history JSON of every workflow
  of the platform's namespace that started at or after --since, and _list.json (its list entries);
- db/<table>.csv: the timing columns of the process requests created at or after --since, their
  batches, outbox rows, canonical revisions and documents (no file names, no content), and
  db/clock.json: one reading of the database's clock against this machine's;
- logs/: the api's JSON log lines, from `kubectl logs` of the pods --selector picks, or copied
  from --log-dir (a stack without Kubernetes, such as tools.e2e.up's --out).

Defaults come from the variables the platform's roles read: TEMPORAL_ADDRESS, TEMPORAL_NAMESPACE,
KP_ADMISSION_DATABASE_URL. It only reads: the database session is read-only, Temporal is listed
and read, and nothing runs inside a pod.
"""

import argparse
import asyncio
import csv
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

IN_WINDOW = "SELECT {key} FROM request WHERE kind = 'process' AND created_at >= %(since)s"
QUERIES = {
    "request": "SELECT request_id, kind, document_uid, batch_id, state, final_state, created_at,"
    " terminal_at, final_at FROM request WHERE kind = 'process' AND created_at >= %(since)s",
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


async def export_histories(address: str, namespace: str, since: datetime, out: Path) -> int:
    client = await Client.connect(address, namespace=namespace)
    target = out / "histories" / namespace
    target.mkdir(parents=True, exist_ok=True)
    query = f'StartTime >= "{since.isoformat().replace("+00:00", "Z")}"'
    listed = [
        {
            "id": wf.id,
            "run_id": wf.run_id,
            "type": wf.workflow_type,
            "task_queue": wf.task_queue,
            "status": wf.status.name if wf.status else None,
            "start_time": wf.start_time.isoformat() if wf.start_time else None,
            "close_time": wf.close_time.isoformat() if wf.close_time else None,
            "parent_id": wf.parent_id,
            "parent_run_id": wf.parent_run_id,
        }
        async for wf in client.list_workflows(query)
    ]
    gate = asyncio.Semaphore(8)  # a shared Temporal: a few reads at a time

    async def one(entry: dict) -> None:
        async with gate:
            handle = client.get_workflow_handle(entry["id"], run_id=entry["run_id"])
            history = await handle.fetch_history()
            name = f"{entry['id']}__{entry['run_id']}.json".replace("/", "_")
            (target / name).write_text(history.to_json())

    await asyncio.gather(*(one(e) for e in listed))
    (target / "_list.json").write_text(json.dumps(listed, indent=1))
    return len(listed)


def export_db(dsn: str, since: datetime, out: Path) -> dict[str, int]:
    target = out / "db"
    target.mkdir(parents=True, exist_ok=True)
    counts = {}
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
            counts[table] = len(rows)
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
    return counts


def export_kubectl_logs(args: argparse.Namespace, out: Path) -> int:
    base = ["kubectl", "-n", args.k8s_namespace]
    if args.kubeconfig:
        base += ["--kubeconfig", args.kubeconfig]
    if args.context:
        base += ["--context", args.context]
    pods = subprocess.run(
        [*base, "get", "pods", "-l", args.selector, "-o", "name"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    if not pods:
        raise SystemExit(f"no pod matches {args.selector} in {args.k8s_namespace}: no api log")
    target = out / "logs"
    target.mkdir(parents=True, exist_ok=True)
    for pod in pods:
        # one pod at a time: with -l, kubectl logs keeps only the last 10 lines of each pod
        done = subprocess.run(
            [*base, "logs", pod, "--all-containers", f"--since-time={args.since.isoformat()}"],
            capture_output=True,
            text=True,
            check=True,
        )
        (target / f"{pod.removeprefix('pod/')}.log").write_text(done.stdout)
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
    print("db", export_db(args.dsn, args.since, args.out), flush=True)
    workflows = asyncio.run(export_histories(args.temporal, args.namespace, args.since, args.out))
    print("temporal", args.namespace, workflows, "workflows", flush=True)
    if args.log_dir:
        print("logs copied", copy_logs(args.log_dir, args.out))
    else:
        print("logs of pods", export_kubectl_logs(args, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
