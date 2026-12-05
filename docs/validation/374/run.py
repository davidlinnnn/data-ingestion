"""#374: Markdown `main` at its 20 MB limit (20 x 2^20 bytes) end to end on #372's harness
(docs/validation/372/run.py, on #353's and #350's), with ports of its own and stand-ins only.
No DEV model call.

    .venv/bin/python docs/validation/374/run.py OUT CASE...

CASE is one of:
  single        one self-made English file of 20 x 2^20 bytes (#372's generator) to `complete`:
                seconds per stage, each worker's peak RSS, the summary's requests and seconds, the
                workflow's Event History (events and bytes, from DescribeWorkflowExecution, and
                the largest event), then its content object read back through the platform API
                (a streamed GET) and through the SDK (ProjectionClient.content), each in a reader
                process of its own: seconds and the reader's peak RSS
  burst         four such files (four seeds) started together on one set of workers: each
                worker's peak RSS, the most prepare, parse, inventory and finalize Activities
                running at once, and each document's outcome and seconds
  zh-single, zh-burst  the same two in Chinese (#372's zh generator), the larger shape
  budget        the summary budget follows the plan: the stand-in answers every summary request
                after DELAY_S, and the profile's summary_budget_s and summary_s_per_request are
                divided by SCALE (900 -> 225 s, 2.4 -> 0.6 s, the stand-in's delay); a file of
                BUDGET_BYTES, whose chunks need more than the fixed budget, completes its summary
  budget-fixed  the control: the same, with summary_s_per_request 0, so the budget stays
                summary_budget_s whatever the plan (as before #372); the document fails
                ENRICHMENT_INCOMPLETE, as a summary past its budget does

Writes evidence-<case>.json next to this file; logs, the profile copies and the stand-in's data
stay in OUT. Ports: S3 stand-in 9374, Temporal 7374/7375, fake_admission 8374, stand-in 8375,
api 8376, refused when taken. PostgreSQL for the read-back runs in a test container.
"""

import asyncio
import contextlib
import hashlib
import importlib.util
import json
import resource
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import yaml
from temporalio.client import Client

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("run372", REPO / "docs/validation/372/run.py")
assert _spec and _spec.loader
r372 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r372)
r353, r350 = r372.r353, r372.r350

API_PORT = 8376
r350.S3_PORT, r350.TEMPORAL_PORT, r350.ADMISSION_PORT, r350.STAND_IN_PORT = 9374, 7374, 8374, 8375
r350.TEMPORAL = "127.0.0.1:7374"
r350.BASE_ENV.update(KP_S3_ENDPOINT="http://127.0.0.1:9374", TEMPORAL_ADDRESS=r350.TEMPORAL,
                     KP_ADMISSION_URL="http://127.0.0.1:8374")  # fmt: skip
r350.STAND_IN.update(KP_VLM_BASE_URL="http://127.0.0.1:8375",
                     KP_SUMMARY_BASE_URL="http://127.0.0.1:8375")  # fmt: skip
RUN = r350.RUN
LIMIT = 20 * 2**20  # the profile's preflight.max_bytes
SCALE, DELAY_S = 4, 0.6  # budget cases: runtime values / SCALE; 2.4 s / SCALE per summary request
BUDGET_BYTES = 12 * 2**20  # about 1,500 chunks, two children: more than 225 s holds at DELAY_S
TOKEN = "retrieval-credential-374"


def at_limit(seed: int = 374, lang: str = "en") -> bytes:
    """#372's generator filled to the limit: it stops within 4,000 bytes below, so the rest is
    one paragraph of padding to exactly LIMIT bytes."""
    data = r372.markdown(LIMIT, lang, seed=seed)
    return data + b"\n" + b"x" * (LIMIT - len(data) - 2) + b"\n"


class Stack(r372.Stack):
    def __init__(self, out: Path) -> None:
        super().__init__(out)
        self.container = f"kp-s3-374-{RUN}"


def profile_copy(out: Path, name: str, **runtime: float) -> Path:
    profile = yaml.safe_load(r350.PROFILE_SOURCE.read_text())
    profile["runtime"].update(runtime)
    path = out / f"markdown-dev-{name}.yaml"
    path.write_text(yaml.safe_dump(profile, sort_keys=False))
    return path


def stages(history: list[dict]) -> dict:
    """Seconds per Activity type: first start to last close, and the count."""
    spans: dict[str, list[float]] = defaultdict(list)
    for a in history:
        if "closed" in a:
            spans[a["activity"]] += [a["started"], a["closed"]]
    return {k: {"s": round(max(v) - min(v), 1), "count": len(v) // 2} for k, v in spans.items()}


async def history_size(client: Client, workflow_id: str) -> dict:
    handle = client.get_workflow_handle(workflow_id)
    info = (await handle.describe()).raw_description.workflow_execution_info
    events = (await handle.fetch_history()).events
    largest = max(events, key=lambda e: e.ByteSize())
    children = [e.child_workflow_execution_started_event_attributes.workflow_execution.workflow_id
                for e in events if e.HasField("child_workflow_execution_started_event_attributes")]
    return {"events": info.history_length, "bytes": info.history_size_bytes,
            "largest_event_bytes": largest.ByteSize(),
            "largest_event": largest.WhichOneof("attributes"), "children": children}  # fmt: skip


async def histories(client: Client, request_id: str) -> dict:
    """The workflow's history and each summary_chunks child's, and the Activities of all."""
    parent = await history_size(client, request_id)
    ids = parent.pop("children")
    children = [await history_size(client, c) for c in ids]
    rows = await r350.activities(client, request_id)
    for child in ids:
        rows += await r350.activities(client, child)
    return {"parent": parent, "children": children}, rows


async def run_documents(out: Path, stack: Stack, client: Client, name: str,
                        files: list[bytes]) -> dict:  # fmt: skip
    """files started together on one set of workers; the evidence per document and the peaks."""
    bucket = f"md374-{name}-{RUN}"
    store = stack.store(bucket)
    for queue in r353.QUEUES:
        stack.worker(bucket, f"{name}-{queue}", queue, r350.STAND_IN)
    starts = []
    for i, data in enumerate(files):
        file = await r350.put(store, bucket, "doc.md", data, "main", "text/markdown")
        starts.append(r350.start_input(f"req_{RUN}_{name}_{i}", [file]))
    peaks = r350.Peaks(stack)
    sampler = asyncio.ensure_future(peaks.sample())
    begin = time.monotonic()

    async def one(start: dict) -> dict:
        code, text = await asyncio.to_thread(r350.start_request, out, bucket, start)
        result = json.loads(text.strip().splitlines()[-1]) if code == 0 else {"error": text[-500:]}
        return {"exit": code, "document_s": round(time.monotonic() - begin, 1), "result": result}

    done = await asyncio.gather(*(one(s) for s in starts))
    peaks.running = False
    await sampler
    stack.stop_all()
    documents, spans = [], defaultdict(list)
    for start, row in zip(starts, done, strict=True):
        rid = start["request_id"]
        history, activities = await histories(client, rid)
        for a in activities:
            if "closed" in a:
                spans[a["activity"]].append((a["started"], a["closed"]))
        keys = await store.list_prefix(f"requests/{rid}/attempts/")
        result = row["result"]
        documents.append({
            "bytes": start["files"][0]["size"], "exit": row["exit"],
            "outcome": result.get("outcome", result),
            "error": (result.get("error") or {}).get("reason"),
            "document_s": row["document_s"], "stages": stages(activities),
            "summary_requests": sum("/receipts/" in k for k in keys),
            "history": history,
            "candidate": result.get("candidate"), "document_uid": start["document_uid"],
        })  # fmt: skip
    # most Activities of a type running at once across the documents: the burst's memory question
    overlap = {k: r350.max_overlap(spans[k]) for k in ("prepare", "parse", "inventory", "finalize")}
    return {"bucket": bucket, "documents": documents, "peak_rss_mib": peaks.peaks,
            "most_at_once": overlap}  # fmt: skip


# --- read back ---------------------------------------------------------------------------------


def reader(how: str, uid: str, crv: str) -> None:
    """A reader process: one read, then its seconds, bytes, SHA-256 and peak RSS on stdout."""
    import httpx

    from kp_sdk.projection import ProjectionClient

    async def read() -> tuple[int, str]:
        url = f"http://127.0.0.1:{API_PORT}"
        if how == "api":
            digest, size = hashlib.sha256(), 0
            headers = {"authorization": f"Bearer {TOKEN}"}
            async with httpx.AsyncClient(timeout=600) as http, http.stream(
                "GET", f"{url}/read/v1/documents/{uid}/revisions/{crv}", headers=headers
            ) as response:
                response.raise_for_status()
                async for part in response.aiter_bytes():
                    digest.update(part)
                    size += len(part)
            return size, digest.hexdigest()
        sdk = ProjectionClient(url, TOKEN, "retrieval")
        try:
            served = await sdk.content(uid, crv)
        finally:
            await sdk.aclose()
        return len(served.body), hashlib.sha256(served.body).hexdigest()

    begin = time.monotonic()
    size, sha = asyncio.run(read())
    seconds = round(time.monotonic() - begin, 2)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20  # bytes on macOS
    print(json.dumps({"s": seconds, "bytes": size, "sha256": sha, "peak_rss_mib": round(peak)}))


async def read_back(store, candidate: dict, document_uid: str) -> dict:
    """The content object accepted in a fresh admission database, served by the real api over
    the S3 stand-in, read by each reader process."""
    import hashlib as h

    import psycopg
    import uvicorn
    from psycopg_pool import AsyncConnectionPool
    from testcontainers.community.postgres import PostgresContainer

    from kp_admission import SCHEMA
    from kp_admission.api import app
    from kp_admission.batches import Intake
    from kp_admission.requests import Candidate, record_outcome
    from kp_admission.storage import S3ObjectStore
    from tests.admission.authz_fake import FakeAuthorizer
    from tests.admission.support import request, revision

    body = await store.get(candidate["ref"])
    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        dsn = container.get_connection_url()
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
            await conn.execute(SCHEMA)
            uid, srv = await revision(conn)
            request_id, _ = await request(conn, uid, srv, adopted_version="markdown@1")
            crv = "crv_" + request_id.removeprefix("req_")
            key = f"documents/{uid}/revisions/{crv}.json"
            await store.put_if_absent(key, body)
            sha = h.sha256(body).hexdigest()
            assert await record_outcome(conn, request_id, "succeeded", None, None,
                                        Candidate(ref=key, sha256=sha, size=len(body)))  # fmt: skip
        pool = AsyncConnectionPool(dsn, kwargs={"autocommit": True}, open=False)
        await pool.open()
        api_store = S3ObjectStore.from_env()  # KP_S3_* as Stack.store left them
        peps = {h.sha256(TOKEN.encode()).hexdigest(): "retrieval"}
        server = uvicorn.Server(uvicorn.Config(
            app(FakeAuthorizer(), peps, {}, pool, Intake(api_store)), port=API_PORT,
            log_config=None))  # fmt: skip
        serving = asyncio.ensure_future(server.serve())
        while not server.started:
            await asyncio.sleep(0.1)
        reads = {}
        for how in ("api", "sdk"):
            done = await asyncio.to_thread(
                subprocess.run, [sys.executable, __file__, "--read", how, uid, crv],
                capture_output=True, text=True, cwd=REPO)  # fmt: skip
            reads[how] = json.loads(done.stdout) if done.returncode == 0 else done.stderr[-800:]
        server.should_exit = True
        await serving
        await pool.close()
    return {"content_bytes": len(body), "content_sha256": sha, "reads": reads,
            "matches": all(isinstance(r, dict) and r["sha256"] == sha and r["bytes"] == len(body)
                           for r in reads.values())}  # fmt: skip


def summary_share(data: bytes, runtime: dict) -> dict:
    plan = r372.plan_of(data, runtime)
    return {k: plan[k] for k in ("sections", "chunks", "planned", "budget_s", "overview_share_s")}


async def case(out: Path, stack: Stack, client: Client, name: str) -> dict:
    lang = "zh" if name.startswith("zh-") else "en"
    if name in ("single", "zh-single"):
        r350.PROFILE = r353.PROFILE = r350.PROFILE_SOURCE
        data = at_limit(lang=lang)
        evidence = {"plan": summary_share(data, yaml.safe_load(r350.PROFILE.read_text())["runtime"])}
        evidence |= await run_documents(out, stack, client, name, [data])
        (doc,) = evidence["documents"]
        if doc["outcome"] == "complete":
            evidence["read_back"] = await read_back(
                stack.store(evidence["bucket"]), doc["candidate"], doc["document_uid"]
            )
        return evidence
    if name in ("burst", "zh-burst"):
        r350.PROFILE = r353.PROFILE = r350.PROFILE_SOURCE
        files = [at_limit(seed, lang) for seed in (374, 375, 376, 377)]
        return await run_documents(out, stack, client, name, files)
    runtime = yaml.safe_load(r350.PROFILE_SOURCE.read_text())["runtime"]
    scaled = {"summary_budget_s": runtime["summary_budget_s"] / SCALE,
              "summary_s_per_request": runtime["summary_s_per_request"] / SCALE}  # fmt: skip
    if name == "budget-fixed":
        scaled["summary_s_per_request"] = 0
    r350.PROFILE = r353.PROFILE = profile_copy(out, name, **scaled)
    data = r372.markdown(BUDGET_BYTES)
    plan = summary_share(data, {**runtime, **scaled})
    # what the chunks need at DELAY_S without repair: two sends each, n at once
    n = runtime["summary_concurrency_per_document"]
    needed = -(-plan["chunks"] // n) * 2 * DELAY_S
    evidence = {"scaled_runtime": scaled, "delay_s": DELAY_S, "plan": plan,
                "chunks_need_at_least_s": round(needed, 1)}  # fmt: skip
    evidence |= await run_documents(out, stack, client, name, [data])
    return evidence


def delayed_summary() -> None:
    answer = r350.summary_fake.answer

    def slow(request):
        time.sleep(DELAY_S)
        return answer(request)

    r350.summary_fake.answer = slow


async def main(out: Path, cases: list[str]) -> int:
    known = ("single", "burst", "zh-single", "zh-burst", "budget", "budget-fixed")
    if not cases or any(c not in known for c in cases):
        raise SystemExit(f"cases: {', '.join(known)}")
    out.mkdir(parents=True, exist_ok=True)
    r350.PROFILE_SOURCE = r350.PROFILE
    status = 0
    with Stack(out) as stack:
        client = None
        for _ in range(120):
            with contextlib.suppress(RuntimeError):
                client = await Client.connect(r350.TEMPORAL)
                break
            await asyncio.sleep(0.5)
        assert client is not None
        for name in cases:
            if name.startswith("budget") and not getattr(r350.summary_fake.answer, "slow", False):
                delayed_summary()
                r350.summary_fake.answer.slow = True  # type: ignore[attr-defined]
            evidence = {"run": RUN, "case": name, **await case(out, stack, client, name)}
            text = json.dumps(evidence, indent=1, ensure_ascii=False) + "\n"
            (HERE / f"evidence-{name}.json").write_text(text)
            print(text, flush=True)
            if failures := check(name, evidence):
                print("\n".join(failures), flush=True)
                status = 1
    return status


WARN_EVENTS, WARN_BYTES = 10_240, 10 * 2**20  # Temporal's history warnings (README)
POD_MIB = 7 * 1024  # the orchestration pod this ticket sizes


def check(name: str, evidence: dict) -> list[str]:
    """Each criterion as a range with a lower bound; the failures, empty when all hold."""
    failures = []

    def within(label: str, value: float, low: float, high: float) -> None:
        if not low <= value <= high:
            failures.append(f"{name}: {label} {value} not in [{low}, {high}]")

    # the control fails as a summary past its budget does (test_workflow), the rest complete
    expected = ("failed", "ENRICHMENT_INCOMPLETE") if name == "budget-fixed" else ("complete", None)
    for d in evidence["documents"]:
        if (d["outcome"], d.get("error")) != expected:
            failures.append(f"{name}: {d['outcome']} {d.get('error')}, expected {expected}")
        hist = d["history"]  # evidence-single-inline.json, before the children: one history
        for i, h in enumerate([hist["parent"], *hist["children"]] if "parent" in hist else [hist]):
            within(f"history {i} events", h["events"], 1, WARN_EVENTS - 1)
            within(f"history {i} bytes", h["bytes"], 1, WARN_BYTES - 1)
    if name in ("single", "burst", "zh-single", "zh-burst"):
        for d in evidence["documents"]:
            within("children", len(d["history"].get("children", [])), 1, 5)
        within("orchestration peak MiB", evidence["peak_rss_mib"][f"{name}-orchestration"], 1,
               POD_MIB)  # fmt: skip
    if "read_back" in evidence:
        within("read back matches", evidence["read_back"]["matches"], 1, 1)
    if name.endswith("burst"):
        within("parses at once", evidence["most_at_once"]["parse"], 4, 4)
    if name.startswith("budget"):
        fixed = evidence["scaled_runtime"]["summary_budget_s"]
        need = evidence["chunks_need_at_least_s"]
        within("chunks need past the fixed budget, s", need, fixed + 1, float("inf"))
        if name == "budget":
            (d,) = evidence["documents"]
            within("chunk span past the fixed budget, s", d["stages"]["summary_chunk"]["s"],
                   fixed, evidence["plan"]["budget_s"])  # fmt: skip
    return failures


if __name__ == "__main__":
    if sys.argv[1] == "--read":
        reader(*sys.argv[2:5])
    elif sys.argv[1] == "--check":  # the criteria again, over evidence files already written
        found = [f for p in sys.argv[2:] for f in check(json.load(open(p))["case"], json.load(open(p)))]
        print("\n".join(found) or "all criteria hold")
        sys.exit(1 if found else 0)
    else:
        sys.exit(asyncio.run(main(Path(sys.argv[1]), sys.argv[2:])))
