"""#350: markdown@1's draft end to end on a local Temporal, with the four markdown workers started
by the worker command on the S3 stand-in.

    set -a; . ~/.config/kp-dev/anthropic.env; set +a          # the dev case only
    scripts/heavy-lock 350-markdown -- .venv/bin/python docs/validation/350/run.py OUT CASE...

CASE is one of:
  dev     the English runbook, the M1 SOP and s01 of docs/validation/351/corpus, with Picture OCR on
          this machine and Claude Sonnet 5.5 for the VLM and the summary, through Anthropic's
          OpenAI-compatible endpoint (the draft's components); the key is checked first on the
          free models endpoint, and the run stops before a second document once MAX_CALLS
          receipts are reached
  images  a self-made document with IMAGES distinct images of text, real Picture OCR, the stand-in
          VLM and summary: A uninterrupted; B the inference worker killed (SIGKILL) once a third
          of the OCR items are registered, then restarted: the retry reuses them and B's result
          equals A's; and one dense image at the pixel limit timed alone
  large   one self-made Markdown file of just under 1 MB run to complete, then four at once,
          stand-in VLM and summary: each Activity's seconds, the summary's requests, peak memory
  burst   BURST self-made Markdown files of just under 1 MB started at once, stand-in VLM and
          summary: the parses that overlap (from workflow history) and the orchestration
          task queue's backlog, and the workers' peak memory; then the same with two
          orchestration workers, the control that the overlap measurement sees more than the cap

OUT (outside the repo) keeps the S3 stand-in's data, the Temporal database and every log.
Writes evidence-<case>.json next to this file. Ports of its own, refused when taken: S3 stand-in
9350 (the image of tests/s3/compose.yaml), Temporal 7350/7351, fake_admission 8350, the stand-in
VLM and summary 8351. Every process it starts is stopped on exit.
"""

import asyncio
import contextlib
import hashlib
import io
import json
import os
import random
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml
from botocore.exceptions import ClientError
from PIL import Image, ImageDraw, ImageFont
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client
from temporalio.service import RPCError

from kp_canonicalization.ports.object_store import S3ObjectStore
from kp_canonicalization.workflow import SEARCH_ATTRIBUTES

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
from tests import summary as summary_fake  # noqa: E402
from tests import vlm as vlm_fake  # noqa: E402

S3_PORT, TEMPORAL_PORT, ADMISSION_PORT, STAND_IN_PORT = 9350, 7350, 8350, 8351
TEMPORAL = f"127.0.0.1:{TEMPORAL_PORT}"
PROFILE = REPO / "tests/profiles/markdown-dev.yaml"
CORPUS = REPO / "docs/validation/351/corpus"
QUEUES = ("orchestration", "inference", "vlm", "summary")
ANTHROPIC = "https://api.anthropic.com/v1"
MAX_CALLS = 60  # the ticket's budget for DEV model calls
VLM_DELAY_S = 5.8  # the slowest of the dev case's eight Sonnet 5.5 calls (2.1 to 5.8 s)
IMAGES, BURST, ORCHESTRATION_SLOTS = 100, 20, 4
RUN = uuid.uuid4().hex[:6]
BASE_ENV = {
    **os.environ,
    "KP_S3_ENDPOINT": f"http://127.0.0.1:{S3_PORT}",
    "AWS_ACCESS_KEY_ID": "kpdev",
    "AWS_SECRET_ACCESS_KEY": "kpdev-secret",
    "TEMPORAL_ADDRESS": TEMPORAL,
    "KP_ADMISSION_URL": f"http://127.0.0.1:{ADMISSION_PORT}",
    "HF_HUB_OFFLINE": "1",
}
STAND_IN = {"KP_VLM_BASE_URL": f"http://127.0.0.1:{STAND_IN_PORT}",
            "KP_SUMMARY_BASE_URL": f"http://127.0.0.1:{STAND_IN_PORT}"}  # fmt: skip


class StandIn(BaseHTTPRequestHandler):
    """An OpenAI-compatible endpoint: tests.vlm's canned answer for a VLM schema, else the
    summary fake's answer."""

    vlm_delay_s = 0.0

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if vlm_fake.schema_name(request) in vlm_fake.CANNED:
            time.sleep(StandIn.vlm_delay_s)
            body = vlm_fake.canned(request).body
        else:
            body = summary_fake.reply(summary_fake.answer(request)).body
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


def taken(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


class Stack:
    """The S3 stand-in, Temporal, fake_admission and the stand-in, then workers per bucket."""

    def __init__(self, out: Path) -> None:
        self.out, self.processes, self.workers = out, [], {}
        self.container = f"kp-s3-350-{RUN}"

    def __enter__(self) -> "Stack":
        busy = [p for p in (S3_PORT, TEMPORAL_PORT, TEMPORAL_PORT + 1, ADMISSION_PORT,
                            STAND_IN_PORT) if taken(p)]  # fmt: skip
        if busy:
            raise SystemExit(f"ports taken: {busy}; another run holds them")
        compose = yaml.safe_load((REPO / "tests/s3/compose.yaml").read_text())["services"]
        image = compose["rustfs"]
        (self.out / "s3").mkdir(parents=True, exist_ok=True)
        subprocess.run(["docker", "run", "-d", "--rm", "--name", self.container,
                        "-p", f"127.0.0.1:{S3_PORT}:9000",
                        *[a for k, v in image["environment"].items() for a in ("-e", f"{k}={v}")],
                        "-v", f"{self.out / 's3'}:/data", image["image"]],
                       check=True, capture_output=True)  # fmt: skip
        flags = [a for key in SEARCH_ATTRIBUTES.values()
                 for a in ("--search-attribute", f"{key.name}=Keyword")]  # fmt: skip
        self.spawn("temporal", ["temporal", "server", "start-dev", "--headless",
                                "--port", str(TEMPORAL_PORT), "--ui-port", str(TEMPORAL_PORT + 1),
                                "--db-filename", str(self.out / "temporal.db"),
                                "--log-level", "warn", *flags])  # fmt: skip
        self.spawn("admission", [str(REPO / ".venv/bin/python"), "-m", "tools.fake_admission.server",
                                 "--port", str(ADMISSION_PORT),
                                 "--log", str(self.out / "reports.jsonl")])  # fmt: skip
        server = ThreadingHTTPServer(("127.0.0.1", STAND_IN_PORT), StandIn)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{S3_PORT}/health", timeout=2):
                    break
            except OSError:
                time.sleep(1)
        return self

    def __exit__(self, *exc) -> None:
        for process in [*self.workers.values(), *self.processes]:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
        subprocess.run(["docker", "stop", self.container], capture_output=True)

    def spawn(self, name: str, command: list[str], env: dict | None = None) -> subprocess.Popen:
        log = (self.out / f"{name}.log").open("w")
        process = subprocess.Popen(command, cwd=REPO, env=env or BASE_ENV, stdout=log,
                                   stderr=subprocess.STDOUT)  # fmt: skip
        self.processes.append(process)
        return process

    def store(self, bucket: str) -> S3ObjectStore:
        os.environ.update({**BASE_ENV, "KP_S3_BUCKET": bucket})
        s = S3ObjectStore.from_env()
        try:
            s.client.head_bucket(Bucket=bucket)
        except ClientError:
            s.client.create_bucket(Bucket=bucket)
        return s

    def worker(self, bucket: str, name: str, queue: str, extra: dict) -> float:
        """Start a worker; the seconds until it logs that it polls."""
        log = self.out / f"worker-{name}.log"
        env = {**BASE_ENV, "KP_S3_BUCKET": bucket, **extra}
        begin = time.monotonic()
        with log.open("w") as handle:
            self.workers[name] = subprocess.Popen(
                [str(REPO / ".venv/bin/kp-canonicalization"), "worker", "--queue", queue,
                 "--profile", str(PROFILE)],
                cwd=REPO, env=env, stdout=handle, stderr=subprocess.STDOUT,
            )  # fmt: skip
        while f"on markdown-1.{queue}" not in log.read_text():
            if self.workers[name].poll() is not None:
                raise SystemExit(f"worker {name} exited: {log.read_text()[-2000:]}")
            time.sleep(0.05)
        return round(time.monotonic() - begin, 2)

    def stop(self, name: str, sig: int = signal.SIGTERM) -> None:
        process = self.workers.pop(name)
        process.send_signal(sig)
        process.wait(timeout=60)

    def stop_all(self) -> None:
        for name in list(self.workers):
            self.stop(name)


def rss_mib(process: subprocess.Popen) -> float:
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(process.pid)], capture_output=True,
                         text=True).stdout.strip()  # fmt: skip
    return round(int(out) / 1024, 1) if out else 0.0


class Peaks:
    """The peak RSS of each running worker, sampled every 0.2 s."""

    def __init__(self, stack: Stack) -> None:
        self.stack, self.peaks, self.running = stack, {}, True

    async def sample(self) -> None:
        while self.running:
            for name, process in list(self.stack.workers.items()):
                self.peaks[name] = max(self.peaks.get(name, 0.0), rss_mib(process))
            await asyncio.sleep(0.2)


async def put(store: S3ObjectStore, bucket: str, path: str, data: bytes, role: str,
              media_type: str) -> dict:  # fmt: skip
    sha = hashlib.sha256(data).hexdigest()
    await store.put_if_absent(f"custody/{sha}", data)
    return {"path": path, "role": role, "custody_ref": f"s3://{bucket}/custody/{sha}",
            "sha256": sha, "size": len(data), "media_type": media_type}  # fmt: skip


def start_input(request_id: str, files: list[dict]) -> dict:
    return {"request_id": request_id, "document_uid": f"doc_{files[0]['sha256'][:16]}",
            "source_revision_id": "srv_1", "files": files, "adopted_version": "markdown@1",
            "adoption_sequence": 1, "initiator": "source", "priority": "normal",
            "trace_id": files[0]["sha256"][:16]}  # fmt: skip


async def package(store, bucket: str, root: Path, main: str) -> list[dict]:
    files = [await put(store, bucket, main, (root / main).read_bytes(), "main", "text/markdown")]
    for path in sorted(p for p in root.rglob("*.png")):
        rel = str(path.relative_to(root))
        files.append(await put(store, bucket, rel, path.read_bytes(), "attachment", "image/png"))
    return files


def start_request(out: Path, bucket: str, start: dict, wait: bool = True) -> tuple[int, str]:
    """admission's start, by the command (it starts the workflow of the version's family)."""
    path = out / f"{start['request_id']}.json"
    path.write_text(json.dumps(start))
    done = subprocess.run(
        [str(REPO / ".venv/bin/kp-canonicalization"), "start-request", str(path),
         *(["--wait"] if wait else [])],
        env={**BASE_ENV, "KP_S3_BUCKET": bucket}, capture_output=True, text=True, cwd=REPO,
    )  # fmt: skip
    return done.returncode, done.stdout + done.stderr


async def activities(client: Client, request_id: str) -> list[dict]:
    """Per Activity execution: type, last attempt, scheduled/started/closed times (s, from the
    history's UTC timestamps) and the result's reused flags."""
    history = await client.get_workflow_handle(request_id).fetch_history()
    rows: dict[int, dict] = {}
    for event in history.events:
        t = event.event_time.ToDatetime().timestamp()
        if event.HasField("activity_task_scheduled_event_attributes"):
            a = event.activity_task_scheduled_event_attributes
            rows[event.event_id] = {"activity": a.activity_type.name, "scheduled": t}
        elif event.HasField("activity_task_started_event_attributes"):
            a = event.activity_task_started_event_attributes
            rows[a.scheduled_event_id].update(started=t, attempt=a.attempt)
        elif event.HasField("activity_task_completed_event_attributes"):
            a = event.activity_task_completed_event_attributes
            data = a.result.payloads[0].data if a.result.payloads else b""
            payload = json.loads(data) if data else None  # summary_chunk returns nothing
            reused = ([o.get("reused") for o in payload] if isinstance(payload, list)
                      else payload.get("reused") if isinstance(payload, dict) else None)  # fmt: skip
            rows[a.scheduled_event_id].update(closed=t, reused=reused)
    return list(rows.values())


def max_overlap(intervals: list[tuple[float, float]]) -> int:
    edges = sorted([(s, 1) for s, _ in intervals] + [(e, -1) for _, e in intervals])
    best = now = 0
    for _, step in edges:
        now += step
        best = max(best, now)
    return best


async def receipts(store, request_id: str) -> list[dict]:
    keys = await store.list_prefix(f"requests/{request_id}/attempts/")
    return [json.loads(await store.get(k)) for k in sorted(keys) if "/receipts/" in k]


def tokens(sent: list[dict]) -> dict:
    """Calls and token counts per method from receipts, without content."""
    table: dict = {}
    for receipt in sent:
        row = table.setdefault(receipt.get("method", "?"), {"calls": 0, "input": 0, "output": 0})
        usage = receipt.get("usage") or {}
        row["calls"] += 1
        row["input"] += usage.get("prompt_tokens") or 0
        row["output"] += usage.get("completion_tokens") or 0
    return table


async def check_content(store, outcome_ref: dict, main: bytes) -> str:
    from kp_canonicalization.methods import markdown_mapping

    content = json.loads(await store.get(outcome_ref["ref"]))
    await markdown_mapping.validate(content, main, store)
    return "passed"


# --- cases ------------------------------------------------------------------------------------


async def dev(stack: Stack, client: Client) -> dict:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY is not set: source ~/.config/kp-dev/anthropic.env")
    request = urllib.request.Request(f"{ANTHROPIC}/models",
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    with urllib.request.urlopen(request, timeout=10):  # free; refuses a bad key with 401
        pass
    bucket = f"md350-dev-{RUN}"
    store = stack.store(bucket)
    models = {"KP_VLM_BASE_URL": ANTHROPIC, "KP_VLM_API_KEY": key,
              "KP_SUMMARY_BASE_URL": ANTHROPIC, "KP_SUMMARY_API_KEY": key}  # fmt: skip
    startup = {q: stack.worker(bucket, f"dev-{q}", q, models) for q in QUEUES}
    evidence: dict = {"startup_s": startup, "documents": {}}
    calls = 0
    # s01 besides the ticket's two: they are too short for the summary to call its model
    # (sections under document-summary's MIN_SECTION_CHARS), and it has seven images.
    documents = (("runbook-en", "runbook-en.md"), ("m1-sop", "m1-sop.md"),
                 ("s01-etch-daily-check", "s01-etch-daily-check.md"))  # fmt: skip
    for name, main in documents:
        if calls >= MAX_CALLS:
            evidence["documents"][name] = "not run: call budget reached"
            continue
        files = await package(store, bucket, CORPUS / name, main)
        start = start_input(f"req_{RUN}_{name.replace('-', '_')}", files)
        begin = time.monotonic()
        code, out = start_request(stack.out, bucket, start)
        seconds = round(time.monotonic() - begin, 1)
        outcome = json.loads(out.strip().splitlines()[-1]) if code == 0 else out
        sent = await receipts(store, start["request_id"])
        calls += len(sent)
        row = {"exit": code, "seconds": seconds, "outcome": outcome.get("outcome") if code == 0
               else outcome, "calls": tokens(sent)}  # fmt: skip
        if code == 0 and outcome["outcome"] == "complete":
            result = json.loads(await store.get(outcome["manifest_ref"]))
            row["content_checks"] = await check_content(store, outcome["candidate"],
                                                        (CORPUS / name / main).read_bytes())
            row["enrichments"] = [(e["item_id"], e["status"], e["status_reason"])
                                  for e in result["enrichments"]]  # fmt: skip
        row["activities"] = [{k: a.get(k) for k in ("activity", "attempt")}
                             for a in await activities(client, start["request_id"])]  # fmt: skip
        evidence["documents"][name] = row
    evidence["calls_total"] = calls
    stack.stop_all()
    return evidence


def text_image(index: int, size: tuple[int, int] = (1200, 800), lines: int = 16) -> bytes:
    """A distinct image of text lines, like a screenshot of a form or a table."""
    rng = random.Random(index)
    words = ["wafer", "lot", "recipe", "chamber", "pressure", "flow", "step", "alarm", "hold",
             "release", "temp", "check", "daily", "etch", "CVD", "litho", "spec", "OK", "NG"]
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(18, size[1] // (lines * 2)))
    step = size[1] // (lines + 1)
    for line in range(lines):
        text = f"{index:03d}-{line:02d} " + " ".join(rng.choice(words) for _ in range(8))
        text += f" {rng.randint(0, 9999)}.{rng.randint(0, 99):02d}"
        draw.text((20, step // 2 + line * step), text, fill="black", font=font)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


async def images(stack: Stack, client: Client) -> dict:
    StandIn.vlm_delay_s = VLM_DELAY_S
    pngs = [text_image(i) for i in range(IMAGES)]
    assert len({hashlib.sha256(p).hexdigest() for p in pngs}) == IMAGES  # distinct items
    main = "# 100 images\n\n" + "".join(f"## Step {i}\n\n![step {i}](img/{i:03d}.png)\n\n"
                                         for i in range(IMAGES))  # fmt: skip
    evidence: dict = {"images": IMAGES, "image_size": [1200, 800], "lines_per_image": 16,
                      "stand_in_vlm_delay_s": VLM_DELAY_S}  # fmt: skip

    async def files_in(store, bucket) -> list[dict]:
        files = [await put(store, bucket, "doc.md", main.encode(), "main", "text/markdown")]
        for i, png in enumerate(pngs):
            files.append(await put(store, bucket, f"img/{i:03d}.png", png, "attachment",
                                   "image/png"))  # fmt: skip
        return files

    # A: uninterrupted
    bucket = f"md350-img-a-{RUN}"
    store = stack.store(bucket)
    start = start_input(f"req_{RUN}_img_a", await files_in(store, bucket))
    peaks = Peaks(stack)
    startup = {q: stack.worker(bucket, f"a-{q}", q, STAND_IN) for q in QUEUES}
    sampler = asyncio.ensure_future(peaks.sample())
    begin = time.monotonic()
    code, out = await asyncio.to_thread(start_request, stack.out, bucket, start)
    total = round(time.monotonic() - begin, 1)
    peaks.running = False
    await sampler
    history = await activities(client, start["request_id"])
    ocr = next(a for a in history if a["activity"] == "enrich_local")
    ocr_s = ocr["closed"] - ocr["started"]
    outcome_a = json.loads(out.strip().splitlines()[-1])
    result_a = json.loads(await store.get(outcome_a["manifest_ref"]))
    timeouts = [a for a in history if a.get("attempt", 1) > 1 or "closed" not in a]
    evidence["A"] = {
        "exit": code, "outcome": outcome_a["outcome"], "document_s": total,
        "startup_s": startup, "peak_rss_mib": peaks.peaks,
        "ocr_activity_s": round(ocr_s, 1), "ocr_s_per_image": round(ocr_s / IMAGES, 2),
        "activities": [{"activity": a["activity"], "attempt": a.get("attempt"),
                        "s": round(a["closed"] - a["started"], 2)} for a in history],
        "activity_retries_or_timeouts": len(timeouts),
        "ocr_no_text": sum(e["status_reason"] == "NO_TEXT" for e in result_a["enrichments"]
                           if e["item_id"].startswith("picture-ocr")),
    }  # fmt: skip
    stack.stop_all()

    # B: kill the inference worker once a third of the OCR items are registered
    bucket = f"md350-img-b-{RUN}"
    store = stack.store(bucket)
    start = start_input(f"req_{RUN}_img_b", await files_in(store, bucket))
    for q in QUEUES:
        stack.worker(bucket, f"b-{q}", q, STAND_IN)
    begin = time.monotonic()
    code, out = await asyncio.to_thread(start_request, stack.out, bucket, start, False)
    uid = start["document_uid"]

    async def ocr_outcomes() -> int:
        keys = await store.list_prefix(f"documents/{uid}/items/")
        ocr_keys = [k for k in keys if k.endswith("/ocr.json")]
        return len(ocr_keys)

    while await ocr_outcomes() < IMAGES // 3:
        await asyncio.sleep(0.2)
    stack.stop("b-inference", signal.SIGKILL)
    at_kill = await ocr_outcomes()
    stack.worker(bucket, "b-inference-2", "inference", STAND_IN)
    outcome_b = await client.get_workflow_handle(start["request_id"]).result()
    history = await activities(client, start["request_id"])
    ocr = next(a for a in history if a["activity"] == "enrich_local")
    result_b = json.loads(await store.get(outcome_b["manifest_ref"]))
    same = ("native", "inventory", "profile")
    evidence["B"] = {
        "outcome": outcome_b["outcome"], "document_s": round(time.monotonic() - begin, 1),
        "ocr_registered_at_kill": at_kill, "ocr_attempt": ocr.get("attempt"),
        "reused_on_retry": sum(bool(r) for r in ocr["reused"]),
        "run_on_retry": sum(not r for r in ocr["reused"]),
        "equals_A": {k: result_b[k] == result_a[k] for k in same}
        | {"enrichment_contents": [e["content"] for e in result_b["enrichments"]]
           == [e["content"] for e in result_a["enrichments"]]},
    }  # fmt: skip
    stack.stop_all()

    # One dense image at the pixel limit (5000 x 4000), timed alone, as the inference worker runs it
    from kp_canonicalization.methods import picture_ocr

    dense = text_image(999, (5000, 4000), 120)
    picture_ocr.ocr(text_image(0))  # load the engine first
    begin = time.monotonic()
    lines = picture_ocr.ocr(dense)
    evidence["dense_image"] = {"pixels": 5000 * 4000, "lines_drawn": 120,
                               "lines_read": len(lines),
                               "ocr_s": round(time.monotonic() - begin, 1)}  # fmt: skip
    return evidence


def big_markdown(index: int, limit: int = 990_000) -> bytes:
    """Self-made Markdown just under limit bytes: sections of paragraphs, lists and tables."""
    rng = random.Random(index)
    words = ["process", "chamber", "recipe", "operator", "shift", "check", "value", "limit",
             "record", "alarm", "release", "hold", "wafer", "lot", "tool", "step"]
    parts, size, section = [f"# Document {index}\n\n"], 0, 0
    while size < limit - 4000:
        section += 1
        block = [f"## Section {section}\n\n"]
        block += [" ".join(rng.choice(words) for _ in range(60)) + ".\n\n" for _ in range(3)]
        block += [f"- item {n}: {rng.choice(words)} {rng.randint(0, 999)}\n" for n in range(5)]
        block += ["\n| step | value | unit |\n|---|---:|---|\n"]
        block += [f"| {n} | {rng.randint(0, 999)} | s |\n" for n in range(5)]
        text = "".join(block) + "\n"
        parts.append(text)
        size += len(text.encode())
    data = "".join(parts).encode()
    assert len(data) <= 1_000_000, len(data)
    return data


async def burst_once(stack: Stack, client: Client, tag: str, orchestration: int,
                     summaries: int, complete: bool) -> dict:  # fmt: skip
    """BURST documents at once; with complete, until every workflow ends, else until every parse
    closed, then the workflows are terminated."""
    bucket = f"md350-burst-{tag}-{RUN}"
    store = stack.store(bucket)
    starts = []
    for i in range(BURST):
        data = big_markdown(i)
        files = [await put(store, bucket, "doc.md", data, "main", "text/markdown")]
        starts.append(start_input(f"req_{RUN}_{tag}_{i:02d}", files))
    startup = {}
    for q in QUEUES:
        for n in range({"orchestration": orchestration, "summary": summaries}.get(q, 1)):
            startup[f"{q}-{n}"] = stack.worker(bucket, f"{tag}-{q}-{n}", q, STAND_IN)
    peaks, backlog = Peaks(stack), []
    sampler = asyncio.ensure_future(peaks.sample())

    async def sample_backlog() -> None:
        while peaks.running:
            try:
                response = await client.workflow_service.describe_task_queue(
                    DescribeTaskQueueRequest(
                        namespace="default",
                        task_queue=TaskQueue(name="markdown-1.orchestration"),
                        task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY,
                        report_stats=True,
                    )
                )
                backlog.append(response.stats.approximate_backlog_count)
            except RPCError:
                pass  # one lost sample
            await asyncio.sleep(0.25)

    async def parses_closed() -> list[list[dict]]:
        while True:
            rows = [await activities(client, s["request_id"]) for s in starts]
            if all(any(a["activity"] == "parse" and "closed" in a for a in r) for r in rows):
                return rows
            await asyncio.sleep(1)

    backlog_task = asyncio.ensure_future(sample_backlog())
    os.environ.update({**BASE_ENV, "KP_S3_BUCKET": bucket})
    from kp_canonicalization.cli import start_request as start_command

    begin = time.monotonic()
    codes = await asyncio.gather(*(start_command(s, wait=False) for s in starts))
    outcomes = []
    if complete:
        outcomes = await asyncio.gather(
            *(client.get_workflow_handle(s["request_id"]).result() for s in starts)
        )
        rows = [await activities(client, s["request_id"]) for s in starts]
    else:
        rows = await parses_closed()
        for s in starts:
            await client.get_workflow_handle(s["request_id"]).terminate("parse measured")
    total = round(time.monotonic() - begin, 1)
    peaks.running = False
    await asyncio.gather(sampler, backlog_task)
    parses, waits, report_waits = [], [], []
    for row in rows:
        for a in row:
            if a["activity"] == "report" and "started" in a:
                report_waits.append(a["started"] - a["scheduled"])
            if a["activity"] == "parse":
                parses.append((a["started"], a["closed"]))
                waits.append(a["started"] - a["scheduled"])
    stack.stop_all()
    return {
        "orchestration_workers": orchestration, "start_exits": codes,
        "summary_workers": summaries,
        "outcomes": dict(Counter(o["outcome"] for o in outcomes)), "all_s": total,
        "parse_s": {"min": round(min(e - s for s, e in parses), 2),
                    "max": round(max(e - s for s, e in parses), 2)},
        "parse_max_overlap": max_overlap(parses),
        "parse_wait_s_max": round(max(waits), 2),
        # The cap is the whole orchestration worker's: status reports wait behind parses too.
        "report_wait_s_max": round(max(report_waits, default=0), 2),
        "backlog_max": max(backlog, default=0),
        "startup_s": startup, "peak_rss_mib": peaks.peaks,
    }  # fmt: skip


async def burst(stack: Stack, client: Client) -> dict:
    sizes = sorted({len(big_markdown(i)) for i in range(BURST)})
    evidence = {"documents": BURST, "bytes": [sizes[0], sizes[-1]]}
    # Measured up to the last parse: the summaries of 20 x 1 MB outlast summary_budget_s against
    # this harness's stand-in (README, Burst), which says nothing about parse.
    evidence["one_worker"] = await burst_once(stack, client, "one", 1, 1, False)
    evidence["control_two_workers"] = await burst_once(stack, client, "two", 2, 1, False)
    return evidence


async def large(stack: Stack, client: Client) -> dict:
    """One file of just under 1 MB to complete, then four at once, stand-ins as in burst."""
    evidence: dict = {}
    for tag, count in (("one", 1), ("four", 4)):
        bucket = f"md350-large-{tag}-{RUN}"
        store = stack.store(bucket)
        starts = []
        for i in range(count):
            files = [await put(store, bucket, "doc.md", big_markdown(100 + i), "main",
                               "text/markdown")]  # fmt: skip
            starts.append(start_input(f"req_{RUN}_large_{tag}_{i}", files))
        startup = {q: stack.worker(bucket, f"large-{tag}-{q}", q, STAND_IN) for q in QUEUES}
        peaks = Peaks(stack)
        sampler = asyncio.ensure_future(peaks.sample())
        os.environ.update({**BASE_ENV, "KP_S3_BUCKET": bucket})
        from kp_canonicalization.cli import start_request as start_command

        begin = time.monotonic()
        await asyncio.gather(*(start_command(s, wait=False) for s in starts))
        outcomes = await asyncio.gather(
            *(client.get_workflow_handle(s["request_id"]).result() for s in starts)
        )
        total = round(time.monotonic() - begin, 1)
        peaks.running = False
        await sampler
        documents = []
        for s, outcome in zip(starts, outcomes, strict=True):
            rows = await activities(client, s["request_id"])
            seconds: dict = {}
            for a in rows:
                if "closed" in a:
                    seconds[a["activity"]] = round(seconds.get(a["activity"], 0)
                                                   + a["closed"] - a["started"], 2)  # fmt: skip
            documents.append({"outcome": outcome["outcome"],
                              "reason": (outcome.get("error") or {}).get("reason"),
                              "activity_s": seconds,
                              "summary_requests": len(await receipts(store, s["request_id"]))})  # fmt: skip
        stack.stop_all()
        evidence[tag] = {"all_s": total, "documents": documents, "startup_s": startup,
                         "peak_rss_mib": peaks.peaks}  # fmt: skip
    return evidence


CASES = {"dev": dev, "images": images, "burst": burst, "large": large}


async def main(out: Path, cases: list[str]) -> int:
    if not cases or any(c not in CASES for c in cases):
        raise SystemExit(f"cases: {', '.join(CASES)}")
    out.mkdir(parents=True, exist_ok=True)
    with Stack(out) as stack:
        for _ in range(120):
            with contextlib.suppress(RuntimeError):
                client = await Client.connect(TEMPORAL)
                break
            await asyncio.sleep(0.5)
        for case in cases:
            evidence = {"run": RUN, "case": case, **await CASES[case](stack, client)}
            path = HERE / f"evidence-{case}.json"
            path.write_text(json.dumps(evidence, indent=1, ensure_ascii=False) + "\n")
            print(json.dumps({k: v for k, v in evidence.items() if k != "activities"})[:3000])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]), sys.argv[2:])))
