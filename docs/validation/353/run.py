"""#353: the Markdown burst measurement on one laptop. It reuses #350's harness (docs/validation/350/
run.py: the stack, inputs and history readers) on ports of its own.

    set -a; . ~/.config/kp-dev/anthropic.env; set +a          # vlm and summary-dev only
    scripts/heavy-lock 353-markdown -- .venv/bin/python docs/validation/353/run.py OUT CASE...

CASE is one of:
  ocr           Picture OCR in process on every readable corpus image of #351 and on self-made text
                images at fixed pixel tiers: seconds per image by tier
  vlm           Picture Interpretation against the DEV model on a sample of corpus images stratified by
                pixel tier and figure type, plus self-made images at 10 and 20 MP: tokens and seconds
                per image, one request each, no retry
  summary-dev   corpus documents whose sections reach document-summary's minimum, run end to end with
                the DEV model for the summary and the stand-in VLM: the summary's calls, steps, tokens
  summary-path  one self-made 1 MB file with the summary stand-in answering at once, its summary worker
                run by timed.py: where each request's time goes; and list_prefix timed at growing key
                counts on the S3 stand-in
  burst         BURST copies of the corpus documents (each main file made unique, so nothing is reused)
                arriving at 50 a minute, with real Picture OCR and the stand-in VLM and summary
                delayed by the median DEV latencies of evidence-vlm.json and evidence-summary-dev.json:
                the drain time beside the one the formula predicts (written before the run), every
                queue's backlog and every worker's peak memory

DEV calls are counted in OUT/calls.json across cases and refused past MAX_CALLS. Writes evidence-<case>.json
next to this file; raw answers, logs and the stand-in's data stay in OUT. Ports: S3 stand-in 9353,
Temporal 7353/7354, fake_admission 8353, stand-in VLM and summary 8354, refused when taken.
"""

import asyncio
import contextlib
import hashlib
import importlib.util
import io
import json
import math
import os
import statistics
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

import httpx
from PIL import Image
from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import Client
from temporalio.service import RPCError

from kp_canonicalization.methods import document_summary, markdown_parse
from kp_canonicalization.methods import standalone_picture_interpretation as interpretation
from kp_canonicalization.ports.inference import OpenAIChat, ServiceUnavailable
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages.enrich_vlm import model
from kp_canonicalization.stages.markdown import summary_document

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("run350", REPO / "docs/validation/350/run.py")
assert _spec and _spec.loader
r350 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r350)

# #350's module builds its addresses at import: rebind every one to this harness's ports.
r350.S3_PORT, r350.TEMPORAL_PORT, r350.ADMISSION_PORT, r350.STAND_IN_PORT = 9353, 7353, 8353, 8354
r350.TEMPORAL = "127.0.0.1:7353"
r350.BASE_ENV.update(KP_S3_ENDPOINT="http://127.0.0.1:9353", TEMPORAL_ADDRESS=r350.TEMPORAL,
                     KP_ADMISSION_URL="http://127.0.0.1:8353")  # fmt: skip
r350.STAND_IN.update(KP_VLM_BASE_URL="http://127.0.0.1:8354",
                     KP_SUMMARY_BASE_URL="http://127.0.0.1:8354")  # fmt: skip
RUN = r350.RUN
QUEUES = r350.QUEUES
PROFILE = r350.PROFILE
ANTHROPIC = r350.ANTHROPIC
MANIFEST = REPO / "docs/validation/351/manifest.json"
MAX_CALLS = 120  # the main line's cap for this ticket's DEV calls
BURST = 50
TIERS = ((0, 0.25), (0.25, 0.5), (0.5, 1), (1, 2), (2, 5), (5, 10), (10, 21))  # megapixels
SYNTHETIC = {  # megapixel tier -> (size, text lines) of a self-made text image
    0.5: ((866, 577), 12), 1: ((1200, 800), 16), 2: ((1732, 1155), 24), 5: ((2739, 1826), 40),
    10: ((3873, 2582), 60), 20: ((5000, 4000), 120),
}  # fmt: skip
VLM_PER_TIER = 6
SUMMARY_DOCS = ("s02-cvd-recipe-change", "p02-ds-monitor", "p07-harbor-gc", "p06-argocd-sync-waves")
MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
         ".webp": "image/webp", ".svg": "image/svg+xml"}  # fmt: skip


class StandIn(r350.StandIn):
    """#350's stand-in with a delay for the summary's answers as well as the VLM's."""

    summary_delay_s = 0.0

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if r350.vlm_fake.schema_name(request) in r350.vlm_fake.CANNED:
            time.sleep(StandIn.vlm_delay_s)
            body = r350.vlm_fake.canned(request).body
        else:
            time.sleep(StandIn.summary_delay_s)
            body = r350.summary_fake.reply(r350.summary_fake.answer(request)).body
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


r350.StandIn = StandIn


class Stack(r350.Stack):
    def __init__(self, out: Path) -> None:
        super().__init__(out)
        self.container = f"kp-s3-353-{RUN}"

    def timed_worker(self, bucket: str, name: str, queue: str, extra: dict, record: Path) -> float:
        """A worker run by timed.py; the seconds until it polls."""
        log = self.out / f"worker-{name}.log"
        env = {**r350.BASE_ENV, "KP_S3_BUCKET": bucket, **extra}
        begin = time.monotonic()
        with log.open("w") as handle:
            self.workers[name] = r350.subprocess.Popen(
                [str(REPO / ".venv/bin/python"), str(HERE / "timed.py"), str(record), "worker",
                 "--queue", queue, "--profile", str(PROFILE)],
                cwd=REPO, env=env, stdout=handle, stderr=r350.subprocess.STDOUT,
            )  # fmt: skip
        while f"on markdown-1.{queue}" not in log.read_text():
            if self.workers[name].poll() is not None:
                raise SystemExit(f"worker {name} exited: {log.read_text()[-2000:]}")
            time.sleep(0.05)
        return round(time.monotonic() - begin, 2)


# --- inputs ------------------------------------------------------------------------------------


def documents() -> list[dict]:
    """#351's manifest entries, each with "root": the directory its files are in."""
    docs = json.loads(MANIFEST.read_text())["documents"]
    for doc in docs:
        local = REPO / "docs/validation/351/corpus" / doc["id"]
        doc["root"] = local if local.exists() else Path.home() / "kp-data/markdown-corpus" / doc["id"]
    return docs


def megapixels(data: bytes) -> float | None:
    """None for bytes Pillow does not open (the corpus's SVG)."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size[0] * image.size[1] / 1e6
    except Exception:
        return None


def tier(mp: float) -> str:
    lo, hi = next(t for t in TIERS if t[0] <= mp < t[1])
    return f"{lo}-{hi}"


def corpus_images() -> list[dict]:
    """The distinct images (by sha256) the corpus's documents use, readable ones only."""
    rows, seen = [], set()
    for doc in documents():
        for image in doc["images"]:
            if image["sha256"] in seen:
                continue
            seen.add(image["sha256"])
            data = (doc["root"] / image["path"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == image["sha256"], image["path"]
            mp = megapixels(data)
            if mp is not None:
                rows.append({"doc": doc["id"], "origin": doc["origin"], "sha256": image["sha256"],
                             "figure_type": image["figure_type"], "mp": round(mp, 3),
                             "tier": tier(mp), "data": data})  # fmt: skip
    return rows


def summary_requests(main: bytes) -> dict:
    """The summary's requests when every sentence is supported (no repair), from the document's
    structure: a map per chunk with a target, a verify per section with a target, a reduce and a
    verify per overview sentence; 0 when no section reaches the minimum."""
    sd = summary_document(markdown_parse.parse(main))
    secs = document_summary.sections(None, [json.dumps({"document": sd}).encode()])  # type: ignore[arg-type]
    targeted = [i for i, s in enumerate(secs["sections"]) if s["target"]]
    if not targeted:
        return {"map": 0, "verify": 0, "reduce": 0, "total": 0, "chars": 0}
    chunks = sum(any(i in targeted for i in c) for c in secs["chunks"])
    chars = sum(len(s["text"]) for s in secs["sections"])
    overview = document_summary.overview_target(chars)
    verify = len(targeted) + overview
    return {"map": chunks, "verify": verify, "reduce": 1, "total": chunks + verify + 1,
            "chars": chars}  # fmt: skip


def files_of(doc: dict, main: bytes | None = None) -> list[tuple[str, bytes, str, str]]:
    out = [(doc["main"], main or (doc["root"] / doc["main"]).read_bytes(), "main", "text/markdown")]
    for f in doc["files"]:
        if f["path"] != doc["main"]:
            data = (doc["root"] / f["path"]).read_bytes()
            out.append((f["path"], data, "attachment", MEDIA[Path(f["path"]).suffix.lower()]))
    return out


async def package(store, bucket: str, files: list[tuple[str, bytes, str, str]]) -> list[dict]:
    return [await r350.put(store, bucket, path, data, role, media)
            for path, data, role, media in files]  # fmt: skip


class Calls:
    """DEV calls spent across cases, kept in OUT/calls.json; refused past MAX_CALLS."""

    def __init__(self, out: Path) -> None:
        self.path = out / "calls.json"
        self.spent = json.loads(self.path.read_text())["calls"] if self.path.exists() else 0

    def left(self) -> int:
        return MAX_CALLS - self.spent

    def spend(self, n: int) -> None:
        self.spent += n
        self.path.write_text(json.dumps({"calls": self.spent}))
        assert self.spent <= MAX_CALLS, f"DEV calls {self.spent} > {MAX_CALLS}"


def dev_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("ANTHROPIC_API_KEY is not set: source ~/.config/kp-dev/anthropic.env")
    request = urllib.request.Request(f"{ANTHROPIC}/models",
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01"})  # fmt: skip
    with urllib.request.urlopen(request, timeout=10):  # free; refuses a bad key with 401
        pass
    return key


def spread(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {"n": len(values), "mean": round(statistics.mean(values), 3),
            "median": round(statistics.median(values), 3), "min": round(ordered[0], 3),
            "p90": round(ordered[min(len(ordered) - 1, math.ceil(0.9 * len(ordered)) - 1)], 3),
            "max": round(ordered[-1], 3)}  # fmt: skip


# --- cases -------------------------------------------------------------------------------------


async def ocr(out: Path) -> dict:
    from kp_canonicalization.methods import picture_ocr

    picture_ocr.ocr(r350.text_image(0))  # load the engine first
    rows = []
    for image in corpus_images():
        begin = time.perf_counter()
        lines = picture_ocr.ocr(image["data"])
        rows.append({"source": "corpus", "sha256": image["sha256"][:12], "mp": image["mp"],
                     "tier": image["tier"], "lines": len(lines),
                     "s": round(time.perf_counter() - begin, 3)})  # fmt: skip
    for mp, (size, lines_drawn) in SYNTHETIC.items():
        for n in range(2):
            data = r350.text_image(5000 + n + int(mp * 10), size, lines_drawn)
            begin = time.perf_counter()
            lines = picture_ocr.ocr(data)
            rows.append({"source": "self-made", "mp": round(size[0] * size[1] / 1e6, 3),
                         "tier": tier(size[0] * size[1] / 1e6), "lines": len(lines),
                         "s": round(time.perf_counter() - begin, 3)})  # fmt: skip
    corpus = [r for r in rows if r["source"] == "corpus"]
    return {
        "corpus_images": len(corpus),
        "corpus_s_per_image": spread([r["s"] for r in corpus]),
        "by_tier": {f"{lo}-{hi}": {src: spread([r["s"] for r in rows if r["tier"] == f"{lo}-{hi}"
                                               and r["source"] == src])
                                   for src in ("corpus", "self-made")}
                    for lo, hi in TIERS},
        "rows": rows,
    }  # fmt: skip


def vlm_sample(images: list[dict]) -> list[dict]:
    """VLM_PER_TIER images per tier, taken round robin over figure types (sha256 order within a
    type), so each tier carries its mix of types."""
    picked = []
    for lo, hi in TIERS:
        by_type: dict[str, list[dict]] = {}
        for image in sorted(images, key=lambda i: i["sha256"]):
            if image["tier"] == f"{lo}-{hi}":
                by_type.setdefault(image["figure_type"], []).append(image)
        queues = [by_type[t] for t in sorted(by_type)]
        while len([p for p in picked if p["tier"] == f"{lo}-{hi}"]) < VLM_PER_TIER and any(queues):
            for q in queues:
                if q and len([p for p in picked if p["tier"] == f"{lo}-{hi}"]) < VLM_PER_TIER:
                    picked.append(q.pop(0))
    return picked


async def vlm(out: Path) -> dict:
    key, calls = dev_key(), Calls(out)
    name = model(load_profile(PROFILE))
    images = corpus_images()
    sample = [{**i, "source": "corpus"} for i in vlm_sample(images)]
    for mp in (10, 20):
        size, lines = SYNTHETIC[mp]
        data = r350.text_image(7000 + mp, size, lines)
        sample.append({"source": "self-made", "sha256": hashlib.sha256(data).hexdigest(),
                       "figure_type": "screenshot", "mp": size[0] * size[1] / 1e6,
                       "tier": tier(size[0] * size[1] / 1e6), "data": data})  # fmt: skip
    if len(sample) > calls.left():
        raise SystemExit(f"{len(sample)} calls planned, {calls.left()} left")
    raw = out / "vlm"
    raw.mkdir(exist_ok=True)
    rows = []
    async with httpx.AsyncClient() as http:
        chat = OpenAIChat(http, ANTHROPIC, {"Authorization": f"Bearer {key}"}, name, 5, 120)
        for image in sample:
            request = interpretation.request(None, [image["data"]])  # type: ignore[arg-type]
            row = {k: image[k] for k in ("source", "figure_type", "tier")}
            row |= {"sha256": image["sha256"][:12], "mp": round(image["mp"], 3),
                    "bytes": len(image["data"])}  # fmt: skip
            if not isinstance(request, dict):
                rows.append({**row, "result": request.reason})
                continue
            calls.spend(1)
            begin = time.perf_counter()
            try:
                answer = await chat.complete(request)
            except ServiceUnavailable as exc:
                rows.append({**row, "result": exc.reason})
                continue
            row["s"] = round(time.perf_counter() - begin, 2)
            (raw / f"{image['sha256'][:12]}.json").write_bytes(answer.body)
            usage = answer.usage
            row |= {"input": usage.get("prompt_tokens"), "output": usage.get("completion_tokens"),
                    "reasoning": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")}  # fmt: skip
            try:
                parsed = interpretation.parse(None, [image["data"]], answer.content or "")  # type: ignore[arg-type]
                row |= {"result": "ok", "answered_type": parsed.content["figure_type"]}
            except Exception as exc:
                row["result"] = type(exc).__name__ + ":" + str(exc)
            rows.append(row)
    ok = [r for r in rows if r.get("result") == "ok"]
    tiers = Counter(i["tier"] for i in images)
    per_tier = {t: {"corpus_images": n,
                    "input": spread([r["input"] for r in ok if r["tier"] == t]),
                    "output": spread([r["output"] for r in ok if r["tier"] == t]),
                    "s": spread([r["s"] for r in ok if r["tier"] == t])}
                for t, n in sorted(tiers.items())}  # fmt: skip
    # Weighted back to the corpus: each tier's mean times its share of the readable images.
    weighted = {k: round(sum(per_tier[t][k]["mean"] * n for t, n in tiers.items()
                             if per_tier[t][k]["n"]) / sum(n for t, n in tiers.items()
                                                           if per_tier[t][k]["n"]), 1)
                for k in ("input", "output", "s")}  # fmt: skip
    return {"model": name, "calls": sum(r.get("result") != "RENDER_FAILED" for r in rows),
            "corpus_readable_images": len(images), "per_tier": per_tier,
            "corpus_weighted_mean": weighted,
            "all_ok": {"input": spread([r["input"] for r in ok]),
                       "output": spread([r["output"] for r in ok]),
                       "s": spread([r["s"] for r in ok])},
            "rows": rows, "calls_spent_total": calls.spent}  # fmt: skip


async def summary_dev(out: Path, stack: Stack, client: Client) -> dict:
    key, calls = dev_key(), Calls(out)
    bucket = f"md353-sumdev-{RUN}"
    store = stack.store(bucket)
    models = {"KP_SUMMARY_BASE_URL": ANTHROPIC, "KP_SUMMARY_API_KEY": key}
    for q in QUEUES:
        stack.worker(bucket, f"sumdev-{q}", q, models if q == "summary" else r350.STAND_IN)
    docs = {d["id"]: d for d in documents()}
    evidence: dict = {"documents": {}}
    for name in SUMMARY_DOCS:
        doc = docs[name]
        main = (doc["root"] / doc["main"]).read_bytes()
        planned = summary_requests(main)
        # A repair adds a repair and a verify: room for half the sentences to need one.
        worst = planned["total"] + planned["verify"]
        if worst > calls.left():
            evidence["documents"][name] = {"planned": planned, "not_run": f"{calls.left()} calls left"}
            continue
        start = r350.start_input(f"req_{RUN}_{name.replace('-', '_')}",
                                 await package(store, bucket, files_of(doc)))  # fmt: skip
        begin = time.monotonic()
        code, text = r350.start_request(stack.out, bucket, start)
        seconds = round(time.monotonic() - begin, 1)
        sent = [r for r in await r350.receipts(store, start["request_id"])
                if r.get("method", "").startswith("document-summary")]  # fmt: skip
        calls.spend(len(sent))
        uid = start["document_uid"]
        records = [k for k in await store.list_prefix(f"documents/{uid}/items/")
                   if k.endswith("/record.json")]  # fmt: skip
        steps = json.loads(await store.get(records[0]))["steps"] if records else None
        history = await r350.activities(client, start["request_id"])
        spans = [(a["started"], a["closed"]) for a in history
                 if a["activity"].startswith("summary_") and "closed" in a]  # fmt: skip
        evidence["documents"][name] = {
            "exit": code, "document_s": seconds,
            "outcome": json.loads(text.strip().splitlines()[-1])["outcome"] if code == 0 else text[-300:],
            "planned": planned, "calls": len(sent), "steps": steps,
            "input": sum((r.get("usage") or {}).get("prompt_tokens") or 0 for r in sent),
            "output": sum((r.get("usage") or {}).get("completion_tokens") or 0 for r in sent),
            "latency_s": spread([r["latency_ms"] / 1000 for r in sent if r.get("latency_ms")]),
            "summary_s": round(max(e for _, e in spans) - min(s for s, _ in spans), 1) if spans else None,
        }  # fmt: skip
    stack.stop_all()
    ran = [d for d in evidence["documents"].values() if "calls" in d]
    per_step: dict = {}
    for d in ran:
        for step, counts in (d["steps"] or {}).items():
            row = per_step.setdefault(step, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0})
            for k in row:
                row[k] += counts[k]
    evidence["per_request_by_step"] = {
        step: {"calls": r["calls"], "input": round(r["prompt_tokens"] / r["calls"]),
               "output": round(r["completion_tokens"] / r["calls"])}
        for step, r in per_step.items() if r["calls"]
    }  # fmt: skip
    evidence["latency_s_median"] = statistics.median(
        [d["latency_s"]["median"] for d in ran if d["latency_s"]["n"]]
    ) if ran else None  # fmt: skip
    # Every corpus document's requests from its structure, for the mean per document.
    evidence["corpus_planned"] = {d["id"]: summary_requests((d["root"] / d["main"]).read_bytes())
                                  for d in documents()}  # fmt: skip
    evidence["calls_spent_total"] = calls.spent
    return evidence


async def listing(store) -> dict:
    """list_prefix seconds (median of 5) at growing key counts under one prefix."""
    result, have = {}, 0
    for count in (0, 100, 200, 400, 800, 1600):
        while have < count:
            await store.put_if_absent(f"listing/{have:05d}.json", b"{}")
            have += 1
        times = []
        for _ in range(5):
            begin = time.perf_counter()
            keys = await store.list_prefix("listing")
            times.append(time.perf_counter() - begin)
            assert len(keys) == count
        result[str(count)] = round(statistics.median(times) * 1000, 1)
    return {"list_prefix_ms_by_keys": result}


async def summary_path(out: Path, stack: Stack, client: Client) -> dict:
    StandIn.summary_delay_s = 0.0
    bucket = f"md353-path-{RUN}"
    store = stack.store(bucket)
    record = out / "summary-timed.json"
    for q in QUEUES:
        if q == "summary":
            stack.timed_worker(bucket, "path-summary", q, r350.STAND_IN, record)
        else:
            stack.worker(bucket, f"path-{q}", q, r350.STAND_IN)
    data = r350.big_markdown(100)
    start = r350.start_input(f"req_{RUN}_path", [await r350.put(store, bucket, "doc.md", data, "main",
                                                                "text/markdown")])  # fmt: skip
    begin = time.monotonic()
    code, text = r350.start_request(stack.out, bucket, start)
    total = round(time.monotonic() - begin, 1)
    await asyncio.sleep(2.5)  # timed.py rewrites its record every second
    stack.stop_all()
    ops = json.loads(record.read_text())
    sent = await r350.receipts(store, start["request_id"])
    history = await r350.activities(client, start["request_id"])
    chunks = [a for a in history if a["activity"] == "summary_chunk" and "closed" in a]
    spans = [(a["started"], a["closed"]) for a in history
             if a["activity"].startswith("summary_") and "closed" in a]  # fmt: skip
    requests = ops.get("send model", {}).get("calls", 0)
    return {
        "bytes": len(data), "exit": code, "document_s": total,
        "outcome": json.loads(text.strip().splitlines()[-1])["outcome"] if code == 0 else text[-300:],
        "planned": summary_requests(data), "receipts": len(sent),
        "summary_s": round(max(e for _, e in spans) - min(s for s, _ in spans), 1),
        "chunk_activities": len(chunks),
        "chunk_schedule_to_start_s": spread([a["started"] - a["scheduled"] for a in chunks]),
        "chunk_run_s": spread([a["closed"] - a["started"] for a in chunks]),
        "ops": {k: {"calls": v["calls"], "s": round(v["s"], 2),
                    "per_request": round(v["calls"] / requests, 2) if requests else None,
                    "ms_each": round(1000 * v["s"] / v["calls"], 1)}
                for k, v in sorted(ops.items())},
        **await listing(store),
    }  # fmt: skip


async def burst(out: Path, stack: Stack, client: Client) -> dict:
    vlm_ev = json.loads((HERE / "evidence-vlm.json").read_text())
    sum_ev = json.loads((HERE / "evidence-summary-dev.json").read_text())
    ocr_ev = json.loads((HERE / "evidence-ocr.json").read_text())
    StandIn.vlm_delay_s = vlm_ev["all_ok"]["s"]["median"]
    StandIn.summary_delay_s = sum_ev["latency_s_median"]
    bucket = f"md353-burst-{RUN}"
    store = stack.store(bucket)
    docs = documents()
    ocr_s = {r["sha256"]: r["s"] for r in ocr_ev["rows"] if r["source"] == "corpus"}
    starts, images, ocr_work, summary_calls = [], 0, 0.0, 0
    for i in range(BURST):
        doc = docs[i % len(docs)]
        main = (doc["root"] / doc["main"]).read_bytes() + f"\n<!-- copy {i} -->\n".encode()
        files = await package(store, bucket, files_of(doc, main))
        starts.append(r350.start_input(f"req_{RUN}_b{i:02d}", files))
        readable = [im for im in doc["images"] if im["sha256"][:12] in ocr_s]
        images += len(readable)
        ocr_work += sum(ocr_s[im["sha256"][:12]] for im in readable)
        summary_calls += summary_requests(main)["total"]
    assert len({s["document_uid"] for s in starts}) == BURST  # nothing reused across copies
    # Run d279b1 divided the VLM work by the 5 Activity slots alone (README, Burst); each enrich_vlm
    # Activity sends vlm_concurrency_per_document (4) requests at once, so 20 are in flight.
    slots = {"vlm": 5 * 4, "summary": 5}  # the workers' Activity slots (#350)
    arrival_s = (BURST - 1) * 60 / 50
    # The formula: each pool drains its work at its parallelism; the slowest pool, from the first
    # arrival, bounds the drain, and never ends before the last arrival plus one document.
    predicted = {
        "images": images, "ocr_s_total": round(ocr_work, 1),
        "ocr_drain_s": round(ocr_work / 1, 1),  # one inference worker, one slot
        "vlm_drain_s": round(images * StandIn.vlm_delay_s / slots["vlm"], 1),
        "summary_calls": summary_calls,
        "summary_drain_s": round(summary_calls * StandIn.summary_delay_s
                                 / min(slots["summary"] * 4, 16), 1),
        "arrival_s": arrival_s,
    }  # fmt: skip
    predicted["drain_s"] = round(max(predicted["ocr_drain_s"], predicted["vlm_drain_s"],
                                     predicted["summary_drain_s"], arrival_s), 1)  # fmt: skip
    (out / "burst-predicted.json").write_text(json.dumps(predicted))  # before the run
    startup = {q: stack.worker(bucket, f"burst-{q}", q, r350.STAND_IN) for q in QUEUES}
    peaks, backlog = r350.Peaks(stack), {q: [] for q in QUEUES}
    sampler = asyncio.ensure_future(peaks.sample())

    async def sample_backlog() -> None:
        while peaks.running:
            for q in QUEUES:
                try:
                    response = await client.workflow_service.describe_task_queue(
                        DescribeTaskQueueRequest(
                            namespace="default", task_queue=TaskQueue(name=f"markdown-1.{q}"),
                            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_ACTIVITY,
                            report_stats=True,
                        )
                    )  # fmt: skip
                    backlog[q].append(response.stats.approximate_backlog_count)
                except RPCError:
                    pass  # one lost sample
            await asyncio.sleep(0.5)

    backlog_task = asyncio.ensure_future(sample_backlog())
    os.environ.update({**r350.BASE_ENV, "KP_S3_BUCKET": bucket})
    from kp_canonicalization.cli import start_request as start_command

    begin = time.monotonic()
    arrived, finished = {}, {}

    async def one(index: int, start: dict) -> tuple[str, str | None]:
        await asyncio.sleep(index * 60 / 50 - (time.monotonic() - begin))
        arrived[index] = time.monotonic() - begin
        await start_command(start, wait=False)
        try:
            outcome = await client.get_workflow_handle(start["request_id"]).result()
            result = (outcome["outcome"], (outcome.get("error") or {}).get("reason"))
        except Exception as exc:  # a failed workflow is a measured outcome
            result = ("workflow_failed", type(exc).__name__)
        finished[index] = time.monotonic() - begin
        return result

    results = await asyncio.gather(*(one(i, s) for i, s in enumerate(starts)))
    peaks.running = False
    await asyncio.gather(sampler, backlog_task)
    stack.stop_all()
    per_image, reused = [], 0
    for s in starts:
        history = await r350.activities(client, s["request_id"])
        for a in history:
            if a["activity"] == "enrich_local" and "closed" in a and isinstance(a.get("reused"), list):
                ran = sum(not r for r in a["reused"])
                reused += sum(bool(r) for r in a["reused"])
                if ran:
                    per_image.append((a["closed"] - a["started"]) / ran)
    latencies = [finished[i] - arrived[i] for i in finished]
    return {
        "documents": BURST, "stand_in_delay_s": {"vlm": StandIn.vlm_delay_s,
                                                 "summary": StandIn.summary_delay_s},
        "predicted": predicted,
        "measured": {"drain_s": round(max(finished.values()), 1),
                     "document_latency_s": spread(latencies),
                     "outcomes": dict(Counter(f"{o}:{r}" for o, r in results)),
                     "ocr_items_reused": reused,
                     "ocr_s_per_image_in_worker": spread(per_image)},
        "backlog_max": {q: max(v, default=0) for q, v in backlog.items()},
        "backlog_samples": {q: len(v) for q, v in backlog.items()},
        "startup_s": startup, "peak_rss_mib": peaks.peaks,
    }  # fmt: skip


IN_PROCESS = {"ocr": ocr, "vlm": vlm}
STACKED = {"summary-dev": summary_dev, "summary-path": summary_path, "burst": burst}


async def main(out: Path, cases: list[str]) -> int:
    if not cases or any(c not in IN_PROCESS | STACKED for c in cases):
        raise SystemExit(f"cases: {', '.join(IN_PROCESS | STACKED)}")
    out.mkdir(parents=True, exist_ok=True)

    def write(case: str, evidence: dict) -> None:
        evidence = {"run": RUN, "case": case, **evidence}
        (HERE / f"evidence-{case}.json").write_text(json.dumps(evidence, indent=1, ensure_ascii=False) + "\n")
        print(json.dumps({k: v for k, v in evidence.items() if k != "rows"})[:3000], flush=True)

    for case in [c for c in cases if c in IN_PROCESS]:
        write(case, await IN_PROCESS[case](out))
    stacked = [c for c in cases if c in STACKED]
    if stacked:
        with Stack(out) as stack:
            client = None
            for _ in range(120):
                with contextlib.suppress(RuntimeError):
                    client = await Client.connect(r350.TEMPORAL)
                    break
                await asyncio.sleep(0.5)
            assert client is not None
            for case in stacked:
                write(case, await STACKED[case](out, stack, client))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]), sys.argv[2:])))
