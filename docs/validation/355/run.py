"""#355: the released markdown@1 file adopted through the gate and one Markdown document from
upload through the platform API to Canonical Acceptance, on this machine. No model call.

    scripts/heavy-lock 355-e2e -- .venv/bin/python docs/validation/355/run.py OUT

Real: PostgreSQL 17 (Testcontainers) with kp_admission's schema; `kp-admission api` and
`dispatcher`; `kp-canonicalization promote`; `kp-admission apply-adoption` with the document
delivery guide's §6.9 step 7 entry for text/markdown as KP_ADOPTION; the four markdown workers,
versioned (`TEMPORAL_DEPLOYMENT_NAME=markdown-1`), loading the bundled
src/kp_canonicalization/profiles/markdown@1.yaml (no --profile), with real Picture OCR; the
Temporal dev server. Stand-ins: the object store (RustFS, the image of tests/s3/compose.yaml) and
one OpenAI-compatible endpoint for the VLM and the summary (docs/validation/350's StandIn).

The gate's test workflow runs the real markdown workflow on check.md and check.png. Then the
self-made s01 document of docs/validation/351/corpus with its seven images is registered,
declared, PUT and finalized by a Source credential, and polled to its end. Writes evidence.json
next to this file; logs and the content object stay in OUT. Ports 9355 (S3 stand-in),
7355/7356 (Temporal), 8355 (api), 8356 (metrics), 8357 (stand-in) must be free.
"""

import asyncio
import hashlib
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import psycopg
import yaml
from temporalio.api.deployment.v1 import WorkerDeploymentVersion
from temporalio.api.workflowservice.v1 import (
    DescribeWorkerDeploymentRequest,
    DescribeWorkerDeploymentVersionRequest,
)
from temporalio.client import Client
from testcontainers.community.postgres import PostgresContainer

from kp_admission import SCHEMA
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("run350", REPO / "docs/validation/350/run.py")
assert _spec and _spec.loader
r350 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r350)

S3_PORT, TEMPORAL_PORT, API_PORT, METRICS_PORT, STAND_IN_PORT = 9355, 7355, 8355, 8356, 8357
PORTS = (S3_PORT, TEMPORAL_PORT, TEMPORAL_PORT + 1, API_PORT, METRICS_PORT, STAND_IN_PORT)
API = f"http://127.0.0.1:{API_PORT}"
PUBLIC = "https://kp.example"  # the api wants an https origin; uploads go to API instead
TENANT, SOURCE, RESOURCE = "t1", "km", "e2e-355"
VERSION, DEPLOYMENT, BUILD = "markdown@1", "markdown-1", "b355"
QUEUES = ["orchestration", "inference", "vlm", "summary"]
# The guide's §6.9 step 7 entry for Markdown, verbatim.
ADOPTION = {"text/markdown": {"declaration": 1, "version": VERSION, "refresh": "none",
                              "queues": QUEUES}}  # fmt: skip
DOCUMENT = REPO / "docs/validation/351/corpus/s01-etch-daily-check"
MAIN = "s01-etch-daily-check.md"
DONE = {"succeeded", "failed", "cancelled"}
RUN = secrets.token_hex(3)


class CountingStandIn(r350.StandIn):
    """r350's stand-in, counting the requests it answers."""

    calls = 0

    def do_POST(self) -> None:
        CountingStandIn.calls += 1
        super().do_POST()


def digest(credential: str) -> str:
    return hashlib.sha256(credential.encode()).hexdigest()


def spawn(out: Path, name: str, command: list[str], env: dict) -> subprocess.Popen:
    return subprocess.Popen(command, cwd=REPO, env=env, stdout=(out / f"{name}.log").open("w"),
                            stderr=subprocess.STDOUT)  # fmt: skip


def run(out: Path, name: str, command: list[str], env: dict) -> tuple[int, str]:
    done = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True)
    with (out / f"{name}.log").open("a") as log:
        log.write(done.stdout + done.stderr)
    return done.returncode, done.stdout + done.stderr


async def adopt(out: Path, env: dict, client: Client, conn) -> dict:
    """The promoter until the build is current, then apply-adoption until it applies."""
    wanted = out / "wanted.yaml"
    wanted.write_text(yaml.safe_dump({"profiles": {DEPLOYMENT: {"builds": [BUILD],
                                                                "current": BUILD}}}))  # fmt: skip
    promoter = [str(REPO / ".venv/bin/kp-canonicalization"), "promote", str(wanted)]
    runs = 0
    while runs < 60:
        runs += 1
        code, _ = run(out, "promote", promoter, env)
        described = await client.workflow_service.describe_worker_deployment(
            DescribeWorkerDeploymentRequest(namespace="default", deployment_name=DEPLOYMENT))
        current = described.worker_deployment_info.routing_config.current_deployment_version
        if code == 0 and current.build_id == BUILD:
            break
        await asyncio.sleep(1)
    version = await client.workflow_service.describe_worker_deployment_version(
        DescribeWorkerDeploymentVersionRequest(namespace="default", deployment_version=(
            WorkerDeploymentVersion(deployment_name=DEPLOYMENT, build_id=BUILD))))  # fmt: skip
    infos = version.worker_deployment_version_info.task_queue_infos
    polled = sorted({q.name for q in infos})  # Temporal lists a queue once per task type
    reasons = []
    apply = [str(REPO / ".venv/bin/kp-admission"), "apply-adoption", "--tenant", TENANT]
    # The control: the same entry without `queues` waits for a d3 queue markdown@1 has not got.
    entry = {k: v for k, v in ADOPTION["text/markdown"].items() if k != "queues"}
    control_code, _ = run(out, "apply-adoption", apply, {**env, "KP_ADOPTION": json.dumps(
        {"text/markdown": entry})})  # fmt: skip
    control = await (await conn.execute(
        "SELECT result, reason FROM adoption_status WHERE media_type = 'text/markdown'"
    )).fetchone()  # fmt: skip
    for _ in range(300):
        code, _ = run(out, "apply-adoption", apply, {**env, "KP_ADOPTION": json.dumps(ADOPTION)})
        status = await (await conn.execute(  # the run's own record (adoption._record)
            "SELECT result, reason FROM adoption_status WHERE media_type = 'text/markdown'"
        )).fetchone()  # fmt: skip
        if status and (not reasons or reasons[-1] != [*status, code]):
            reasons.append([*status, code])
        if status and status[0] == "applied":
            break
        await asyncio.sleep(2)
    row = await (await conn.execute(
        "SELECT check_id FROM adoption_check WHERE media_type = 'text/markdown'"
        " ORDER BY attempt DESC LIMIT 1")).fetchone()  # fmt: skip
    check = await client.get_workflow_handle(row[0]).result() if row else {}
    adopted = await (await conn.execute(
        "SELECT media_type, adopted_version, declaration FROM adoption WHERE tenant_id = %s",
        (TENANT,))).fetchall()  # fmt: skip
    return {"promoter_runs": runs, "current_build": current.build_id, "polled_queues": polled,
            "without_queues": [*control, control_code] if control else None,
            "apply_adoption_results": reasons,
            "check_workflow": {"outcome": check.get("outcome"),
                               "candidate_ref": (check.get("candidate") or {}).get("ref")},
            "adoption_rows": [list(r) for r in adopted]}  # fmt: skip


async def submit(http: httpx.AsyncClient) -> dict:
    files = [(MAIN, "main", "text/markdown")] + [
        (str(p.relative_to(DOCUMENT)), "attachment", "image/png")
        for p in sorted(DOCUMENT.rglob("*.png"))
    ]
    data = {path: (DOCUMENT / path).read_bytes() for path, _, _ in files}
    item = {"document_id": "md:s01", "source_version": "1", "resources": [RESOURCE],
            "title": "s01", "files": [{"path": path, "role": role, "media_type": media_type,
                                       "sha256": hashlib.sha256(data[path]).hexdigest(),
                                       "size": len(data[path])}
                                      for path, role, media_type in files]}  # fmt: skip
    declared = await http.post("/v1/batches", json={"items": [item]},
                               headers={"Idempotency-Key": secrets.token_hex(16)})  # fmt: skip
    assert declared.status_code == 201, declared.text
    batch = declared.json()
    [declared_item] = batch["items"]
    assert declared_item["status"] == "declared", declared_item
    types = {path: media_type for path, _, media_type in files}
    for upload in declared_item["uploads"]:
        put = await http.put(upload["url"].removeprefix(PUBLIC), content=data[upload["path"]],
                             headers={"Content-Type": types[upload["path"]]})  # fmt: skip
        assert put.status_code == 204, put.text
    finalized = await http.post(f"/v1/batches/{batch['batch_id']}/finalize")
    assert finalized.status_code == 202, finalized.text
    [done] = finalized.json()["items"]
    return {"files": len(files), "uploads": len(declared_item["uploads"]),
            "main_sha256": hashlib.sha256(data[MAIN]).hexdigest(),
            **{k: done[k] for k in ("document_uid", "request_id", "source_revision_id")}}


async def document(http, reader, conn, store, out: Path) -> dict:
    head = (await reader.get("/read/v1/feed")).json()["next_cursor"]
    ids = await submit(http)
    started, states = time.monotonic(), []
    while time.monotonic() - started < 900:
        state = (await http.get(f"/v1/requests/{ids['request_id']}")).json().get("state")
        if not states or states[-1] != state:
            states.append(state)
        if state in DONE:
            break
        await asyncio.sleep(2)
    seconds = round(time.monotonic() - started, 1)
    outcome = await (await conn.execute(
        "SELECT outcome FROM source_revision WHERE source_revision_id = %s",
        (ids["source_revision_id"],))).fetchone()  # fmt: skip
    revision = await (await conn.execute(
        "SELECT canonical_revision_id, content_ref, content_sha256, content_size, adopted_version"
        " FROM canonical_revision WHERE request_id = %s", (ids["request_id"],))).fetchone()  # fmt: skip
    row = {**ids, "request_states": states, "seconds": seconds,
           "source_revision_outcome": outcome and outcome[0]}  # fmt: skip
    if not revision:
        return row | {"pass": False}
    crv, ref, sha, size, version = revision
    stored = await store.get(ref)
    (out / "content.json").write_bytes(stored)
    uid = ids["document_uid"]
    state = (await reader.get(f"/read/v1/documents/{uid}/state")).json()
    served = await reader.get(f"/read/v1/documents/{uid}/revisions/{crv}")
    feed = await reader.get("/read/v1/feed", params={"cursor": head, "limit": 1000})
    content = json.loads(stored)
    row |= {
        "canonical_revision": {"id": crv, "ref": ref, "sha256": sha, "size": size,
                               "adopted_version": version},
        "stored_matches_row": hashlib.sha256(stored).hexdigest() == sha and len(stored) == size,
        "read_v1_status": served.status_code,
        "read_v1_matches_stored": served.content == stored,
        "read_v1_state_current": (state.get("current") or {}).get("canonical_revision_id"),
        "feed_kinds": [e.get("kind") for e in feed.json()["events"]
                       if e.get("document_uid") == uid],  # fmt: skip
        "content": {"blocks": len(content["blocks"]),
                    "kinds": sorted({b["kind"] for b in content["blocks"]}),
                    "profile": content["processing"]["profile"]},
        "content_checks": await r350.check_content(store, {"ref": ref},
                                                   (DOCUMENT / MAIN).read_bytes()),
    }  # fmt: skip
    row["pass"] = bool(
        states[-1] == "succeeded"
        and row["source_revision_outcome"] == "accepted"
        and version == VERSION
        and row["stored_matches_row"]
        and row["read_v1_status"] == 200
        and row["read_v1_matches_stored"]
        and row["read_v1_state_current"] == crv
        and "current_revision_changed" in row["feed_kinds"]
        and row["content_checks"] == "passed"
    )
    return row


async def main(out: Path) -> int:
    if busy := [p for p in PORTS if r350.taken(p)]:
        raise SystemExit(f"ports already in use: {busy}")
    if out.exists() and any(out.iterdir()):
        raise SystemExit("OUT is not empty: use a new one")
    out.mkdir(parents=True, exist_ok=True)
    bucket = f"e2e-355-{RUN}"
    source, report, pep = (secrets.token_urlsafe(24) for _ in range(3))
    s3 = f"kp-s3-355-{RUN}"
    rustfs = yaml.safe_load((REPO / "tests/s3/compose.yaml").read_text())["services"]["rustfs"]
    subprocess.run(["docker", "run", "-d", "--rm", "--name", s3, "-p", f"127.0.0.1:{S3_PORT}:9000",
                    *[a for k, v in rustfs["environment"].items() for a in ("-e", f"{k}={v}")],
                    rustfs["image"]], check=True, capture_output=True)  # fmt: skip
    processes: list[subprocess.Popen] = []
    stand_in = ThreadingHTTPServer(("127.0.0.1", STAND_IN_PORT), CountingStandIn)
    threading.Thread(target=stand_in.serve_forever, daemon=True).start()
    try:
        flags = [a for k in SEARCH_ATTRIBUTES.values() for a in ("--search-attribute", f"{k.name}=Keyword")]
        processes.append(spawn(out, "temporal", [
            "temporal", "server", "start-dev", "--headless", "--port", str(TEMPORAL_PORT),
            "--ui-port", str(TEMPORAL_PORT + 1), "--db-filename", str(out / "temporal.db"),
            "--log-level", "warn", *flags], dict(os.environ)))  # fmt: skip
        with PostgresContainer("postgres:17.10-alpine", driver=None) as pg:
            dsn = pg.get_connection_url()
            env = {**os.environ, "KP_S3_ENDPOINT": f"http://127.0.0.1:{S3_PORT}",
                   "KP_S3_BUCKET": bucket, "AWS_ACCESS_KEY_ID": "kpdev",
                   "AWS_SECRET_ACCESS_KEY": "kpdev-secret", "HF_HUB_OFFLINE": "1",
                   "TEMPORAL_ADDRESS": f"127.0.0.1:{TEMPORAL_PORT}",
                   "KP_ADMISSION_DATABASE_URL": dsn, "KP_AUTHZ_PROVIDER": "allow-all",
                   "KP_DEPLOYMENT": "pilot", "KP_ADMISSION_API_PORT": str(API_PORT),
                   "KP_ADMISSION_PUBLIC_URL": PUBLIC,
                   "KP_CREDENTIALS": json.dumps({digest(source): {
                       "credential_id": "km-1", "tenant_id": TENANT, "source_id": SOURCE,
                       "scopes": ["submit", "manage_relations"]}}),
                   "KP_PIPELINES": json.dumps({digest(report): {
                       "pipeline_id": "kp-canonicalization", "track": "canonical",
                       "stages": ["prepare", "parse", "enrich", "finalize"],
                       "start_deadline_s": 1800, "update_interval_s": 1800}}),
                   "KP_AUTHZ_PEP_CREDENTIALS": json.dumps({digest(pep): "e2e-reader"})}  # fmt: skip
            os.environ.update({k: env[k] for k in ("KP_S3_ENDPOINT", "KP_S3_BUCKET",
                                                    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")})
            for _ in range(60):
                if r350.taken(S3_PORT) and r350.taken(TEMPORAL_PORT):
                    break
                await asyncio.sleep(1)
            store = r350.S3ObjectStore.from_env()
            for _ in range(30):
                try:
                    store.client.create_bucket(Bucket=bucket)
                    break
                except Exception:  # the stand-in is still starting
                    await asyncio.sleep(1)
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute(SCHEMA)
                kp_admission = str(REPO / ".venv/bin/kp-admission")
                processes += [
                    spawn(out, "api", [kp_admission, "api", "--metrics-port", str(METRICS_PORT)], env),
                    spawn(out, "dispatcher", [kp_admission, "dispatcher"], env),
                ]  # fmt: skip
                worker_env = {**env, "TEMPORAL_DEPLOYMENT_NAME": DEPLOYMENT,
                              "TEMPORAL_WORKER_BUILD_ID": BUILD,
                              "KP_VLM_BASE_URL": f"http://127.0.0.1:{STAND_IN_PORT}",
                              "KP_SUMMARY_BASE_URL": f"http://127.0.0.1:{STAND_IN_PORT}"}  # fmt: skip
                for queue in QUEUES:
                    extra = {"KP_ADMISSION_URL": API, "KP_ADMISSION_TOKEN": report} \
                        if queue == "orchestration" else {}  # fmt: skip
                    processes.append(spawn(out, f"worker-{queue}", [
                        str(REPO / ".venv/bin/kp-canonicalization"), "worker", "--queue", queue],
                        {**worker_env, **extra}))  # fmt: skip
                started = {}
                for queue in QUEUES:
                    log = out / f"worker-{queue}.log"
                    for _ in range(600):
                        line = next((x for x in log.read_text().splitlines()
                                     if f"on {DEPLOYMENT}.{queue}" in x), None)  # fmt: skip
                        if line:
                            started[queue] = line[line.index("worker ") :].split('"')[0]
                            break
                        await asyncio.sleep(0.1)
                    else:
                        raise SystemExit(f"worker {queue} did not start: {log.read_text()[-1500:]}")
                for _ in range(60):
                    if r350.taken(API_PORT):
                        break
                    await asyncio.sleep(0.5)
                client = await Client.connect(env["TEMPORAL_ADDRESS"])
                adoption = await adopt(out, env, client, conn)
                gate_calls = CountingStandIn.calls
                async with (
                    httpx.AsyncClient(base_url=API, timeout=60,
                                      headers={"Authorization": f"Bearer {source}"}) as http,
                    httpx.AsyncClient(base_url=API, timeout=60,
                                      headers={"Authorization": f"Bearer {pep}"}) as reader,
                ):  # fmt: skip
                    registered = await http.put(f"/v1/resources/{RESOURCE}")
                    assert registered.status_code in (200, 201), registered.text
                    row = await document(http, reader, conn, store, out)
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
        stand_in.shutdown()
        subprocess.run(["docker", "stop", s3], capture_output=True)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True)
    evidence = {
        "commit": commit.stdout.strip(), "workers_started": started, "adoption": adoption,
        "stand_in_requests": {"gate": gate_calls, "document": CountingStandIn.calls - gate_calls},
        "document": row,
    }  # fmt: skip
    evidence["pass"] = bool(
        adoption["current_build"] == BUILD
        and adoption["polled_queues"] == sorted(f"{DEPLOYMENT}.{q}" for q in QUEUES)
        and adoption["without_queues"] == ["waiting", "queues_not_polled", 0]
        and any(r[0] == "applied" for r in adoption["apply_adoption_results"])
        and adoption["check_workflow"]["outcome"] == "complete"
        and adoption["check_workflow"]["candidate_ref"]
        and row["pass"]
        # s01 has seven images: each takes a VLM call, and the summary takes at least one
        and 1 <= evidence["stand_in_requests"]["gate"]
        and 8 <= evidence["stand_in_requests"]["document"]
        and {"picture", "table", "section_header", "text"} <= set(row["content"]["kinds"])
    )
    text = json.dumps(evidence, indent=1, ensure_ascii=False) + "\n"
    (HERE / "evidence.json").write_text(text)
    print(text, flush=True)
    return 0 if evidence["pass"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]).expanduser())))
