"""#372: the summary's execution layer on self-made Markdown files of 1 MB and 20 MB, end to end
on #353's harness (docs/validation/353/run.py, itself on #350's) with ports of its own and the
stand-in summary service answering at once. No DEV model call.

    scripts/heavy-lock 372-summary -- .venv/bin/python docs/validation/372/run.py OUT CASE...

CASE is one of:
  en-1mb      #350's self-made 1 MB file (#353's and #369's summary-path input)
  en-20mb     the same generator to 20 MB: about 16,000 headed sections of 1,300 characters
  zh-20mb     the same shape in Chinese
  none-20mb   20 MB of English paragraphs without a heading: one section cut into parts
  retry-20mb  en-20mb, its summary worker killed while the overview Activity runs and a new one
              started: what Temporal's retry of that Activity sends again, and its seconds

Each case runs on a bucket and workers of its own, the summary worker under timed.py (its store
calls and sends timed by kind), every worker's peak RSS sampled. The profile is
tests/profiles/markdown-dev.yaml with preflight.max_bytes raised to 21 MB (#374 owns that limit).
Writes evidence-<case>.json next to this file; logs and the stand-in's data stay in OUT. Ports:
S3 stand-in 9372, Temporal 7372/7373, fake_admission 8372, stand-in 8373, refused when taken.
"""

import asyncio
import contextlib
import importlib.util
import json
import random
import signal
import sys
import time
from collections import Counter
from pathlib import Path

import yaml
from temporalio.client import Client

from kp_canonicalization.methods import document_summary, markdown_parse
from kp_canonicalization.stages import SummaryPlan
from kp_canonicalization.methods.markdown_parse import summary_document
from kp_canonicalization.stages.summary import budgets

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("run353", REPO / "docs/validation/353/run.py")
assert _spec and _spec.loader
r353 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r353)
r350 = r353.r350
r353.HERE = HERE  # its timed_worker runs HERE / "timed.py": this directory's

r350.S3_PORT, r350.TEMPORAL_PORT, r350.ADMISSION_PORT, r350.STAND_IN_PORT = 9372, 7372, 8372, 8373
r350.TEMPORAL = "127.0.0.1:7372"
r350.BASE_ENV.update(KP_S3_ENDPOINT="http://127.0.0.1:9372", TEMPORAL_ADDRESS=r350.TEMPORAL,
                     KP_ADMISSION_URL="http://127.0.0.1:8372")  # fmt: skip
r350.STAND_IN.update(KP_VLM_BASE_URL="http://127.0.0.1:8373",
                     KP_SUMMARY_BASE_URL="http://127.0.0.1:8373")  # fmt: skip
RUN = r350.RUN
MB = 1_000_000
KILL_AT = 300  # overview receipts before the retry case kills its summary worker
WORDS = {
    "en": ["process", "chamber", "recipe", "operator", "shift", "check", "value", "limit",
           "record", "alarm", "release", "hold", "wafer", "lot", "tool", "step"],
    "zh": ["製程", "腔體", "配方", "操作員", "班別", "檢查", "數值", "上限", "紀錄", "警報",
           "放行", "保留", "晶圓", "批次", "機台", "步驟"],
}  # fmt: skip


def markdown(limit: int, lang: str = "en", headings: bool = True, seed: int = 372) -> bytes:
    """Self-made Markdown of at most limit bytes, #350's big_markdown shape: per section three
    paragraphs of 60 words, a list and a table; with headings False, the paragraphs alone."""
    rng = random.Random(seed)
    words, joiner = WORDS[lang], ("" if lang == "zh" else " ")
    end = "。" if lang == "zh" else "."
    parts, size, section = ["# Document\n\n" if headings else ""], 0, 0
    while size < limit - 4000:
        section += 1
        block = [f"## Section {section}\n\n"] if headings else []
        block += [joiner.join(rng.choice(words) for _ in range(60)) + end + "\n\n"
                  for _ in range(3)]  # fmt: skip
        if headings:
            block += [f"- item {n}: {rng.choice(words)} {rng.randint(0, 999)}\n" for n in range(5)]
            block += ["\n| step | value | unit |\n|---|---:|---|\n"]
            block += [f"| {n} | {rng.randint(0, 999)} | s |\n" for n in range(5)]
            block += ["\n"]
        text = "".join(block)
        parts.append(text)
        size += len(text.encode())
    data = "".join(parts).encode()
    assert len(data) <= limit, len(data)
    return data


INPUTS = {
    "en-1mb": lambda: r350.big_markdown(100),
    "en-20mb": lambda: markdown(20 * MB),
    "zh-20mb": lambda: markdown(20 * MB, "zh"),
    "none-20mb": lambda: markdown(20 * MB, headings=False),
    "retry-20mb": lambda: markdown(20 * MB),
}


def plan_of(data: bytes, runtime: dict) -> dict:
    """The summary's plan for data, as summary_sections makes it, with its cap and budget."""
    sd = summary_document(markdown_parse.parse(data))
    document = document_summary.sections(None, [json.dumps({"document": sd}).encode()])  # type: ignore[arg-type]
    chunk_requests, overview_requests = document_summary.planned(document)
    plan = SummaryPlan("i", "k", None, len(document["chunks"]), None, chunk_requests,
                       overview_requests)  # fmt: skip
    budget, overview_share = budgets(runtime, plan.chunks, plan.overview_requests)
    cap = runtime["request_cap"]
    return {
        "sections": len(document["sections"]), "chunks": plan.chunks,
        "split_sections": sum("parts" in s for s in document["sections"]),
        "planned": {"chunks": chunk_requests, "overview": overview_requests},
        "cap": cap["per_planned_request"] * (chunk_requests + overview_requests) + cap["extra"],
        "cap_before_372": 40 * len(document["sections"]) + 20,
        "budget_s": round(budget, 1), "overview_share_s": round(overview_share, 1),
    }  # fmt: skip


class Stack(r353.Stack):
    def __init__(self, out: Path) -> None:
        super().__init__(out)
        self.container = f"kp-s3-372-{RUN}"


async def kill_during_overview(stack: Stack, client: Client, store, start: dict, name: str,
                               record: Path) -> dict:  # fmt: skip
    """Kill the summary worker once the overview has KILL_AT receipts, then start another."""
    request_id = start["request_id"]
    while True:  # the workflow starts in another thread
        with contextlib.suppress(Exception):
            run_id = (await client.get_workflow_handle(request_id).describe()).run_id
            break
        await asyncio.sleep(1)
    receipts = f"requests/{request_id}/attempts/{run_id}/receipts/"
    while not (found := [k for k in await store.list_prefix(receipts) if "/overview/" in k]):
        await asyncio.sleep(2)
    prefix = found[0].rsplit("/", 1)[0] + "/"
    while len(await store.list_prefix(prefix)) < KILL_AT:
        await asyncio.sleep(0.2)
    stack.workers.pop(f"{name}-summary").send_signal(signal.SIGKILL)
    killed = time.monotonic()
    await asyncio.sleep(1)  # sends in flight end with the process
    before = await store.list_prefix(prefix)
    digests: Counter = Counter()
    for key in before:
        digests[json.loads(await store.get(key))["params_digest"]] += 1
    stack.timed_worker(store.bucket, f"{name}-summary2", "summary", r350.STAND_IN,
                       record.with_name(record.stem + "-after-kill.json"))  # fmt: skip
    return {"killed": killed, "before": set(before), "digests": digests}


async def case(out: Path, stack: Stack, client: Client, name: str) -> dict:
    profile = yaml.safe_load(r350.PROFILE.read_text())
    data = INPUTS[name]()
    evidence: dict = {"bytes": len(data), **plan_of(data, profile["runtime"])}
    print(json.dumps(evidence), flush=True)
    bucket = f"md372-{name}-{RUN}"
    store = stack.store(bucket)
    store.bucket = bucket
    record = out / f"timed-{name}.json"
    for queue in r353.QUEUES:
        if queue == "summary":
            stack.timed_worker(bucket, f"{name}-summary", queue, r350.STAND_IN, record)
        else:
            stack.worker(bucket, f"{name}-{queue}", queue, r350.STAND_IN)
    file = await r350.put(store, bucket, "doc.md", data, "main", "text/markdown")
    start = r350.start_input(f"req_{RUN}_{name}", [file])
    peaks = r350.Peaks(stack)
    sampler = asyncio.ensure_future(peaks.sample())
    begin = time.monotonic()
    job = asyncio.ensure_future(asyncio.to_thread(r350.start_request, out, bucket, start))
    killed = None
    if name.startswith("retry"):
        killed = await kill_during_overview(stack, client, store, start, name, record)
    code, text = await job
    evidence["document_s"] = round(time.monotonic() - begin, 1)
    peaks.running = False
    await sampler
    await asyncio.sleep(2.5)  # timed.py rewrites its record every second
    stack.stop_all()
    request_id = start["request_id"]
    history = await r350.activities(client, request_id)
    keys = await store.list_prefix(f"requests/{request_id}/attempts/")
    receipts = [k for k in keys if "/receipts/" in k]
    overview = [k for k in receipts if "/overview/" in k]
    summary = [a for a in history if a["activity"].startswith("summary_") and "closed" in a]
    chunks = [a for a in summary if a["activity"] == "summary_chunk"]
    (last,) = [a for a in summary if a["activity"] == "summary_overview"]
    ops = json.loads(record.read_text())
    requests = ops.get("send model", {}).get("calls", 0)
    evidence.update({
        "exit": code,
        "outcome": json.loads(text.strip().splitlines()[-1])["outcome"] if code == 0 else text[-500:],
        "receipts": len(receipts), "chunk_receipts": len(receipts) - len(overview),
        "overview_receipts": len(overview),
        "within_cap": 0 < len(receipts) <= evidence["cap"],
        "summary_s": round(max(a["closed"] for a in summary) - min(a["started"] for a in summary), 1),
        "chunk_activities": len(chunks),
        "chunk_run_s": r353.spread([a["closed"] - a["started"] for a in chunks]),
        "overview_s": round(last["closed"] - last["started"], 1),
        "overview_attempt": last.get("attempt"),
        "peak_rss_mib": peaks.peaks,
        "ops": {k: {"calls": v["calls"], "s": round(v["s"], 2),
                    "per_request": round(v["calls"] / requests, 2) if requests else None,
                    "ms_each": round(1000 * v["s"] / v["calls"], 1)}
                for k, v in sorted(ops.items())},
    })  # fmt: skip
    if killed is not None:
        after = [k for k in overview if k not in killed["before"]]
        resent = 0
        for key in after:
            if killed["digests"][json.loads(await store.get(key))["params_digest"]]:
                resent += 1
        evidence["retry"] = {
            "overview_receipts_before_kill": len(killed["before"]),
            "sent_by_the_retry": len(after),
            # with a digest sent before the kill: also the requests the method sends twice anyway
            "same_digest_as_before_kill": resent,
            "retry_attempt_s": evidence["overview_s"],
            "kill_to_done_s": round(time.monotonic() - killed["killed"], 1),
        }
    return evidence


async def main(out: Path, cases: list[str]) -> int:
    if not cases or any(c not in INPUTS for c in cases):
        raise SystemExit(f"cases: {', '.join(INPUTS)}")
    out.mkdir(parents=True, exist_ok=True)
    profile = yaml.safe_load(r350.PROFILE.read_text())
    profile["runtime"]["preflight"]["max_bytes"] = 21 * MB
    copy = out / "markdown-dev.yaml"
    copy.write_text(yaml.safe_dump(profile, sort_keys=False))
    r350.PROFILE = r353.PROFILE = copy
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
            evidence = {"run": RUN, "case": name, **await case(out, stack, client, name)}
            text = json.dumps(evidence, indent=1, ensure_ascii=False) + "\n"
            (HERE / f"evidence-{name}.json").write_text(text)
            print(text, flush=True)
            if evidence["outcome"] != "complete" or not evidence["within_cap"]:
                status = 1
    return status


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]), sys.argv[2:])))
