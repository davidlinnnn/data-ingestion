"""#421: one real-model run of a real Markdown document of about 1 MB through markdown@1's draft
profile (tests/profiles/markdown-dev.yaml), `main` only, on the DEV model: the summary is the only
method that calls a model.

    .venv/bin/python -I docs/validation/421/run.py COMMAND        # -I: the inputs are downloads
    set -a; . ~/.config/kp-dev/anthropic.env; set +a              # before `run` only

join ID      the candidate's chapter files, each once, in its SUMMARY.md's order, joined by a blank
             line, into DATA/doc/ID.md (the clones are under DATA/src-*, one new directory each)
estimate     estimate.json here: the chosen candidate's numbers and the meter's budget line
candidates   offline, no model call: per candidate its plan (chunks, planned requests, whether the
             overview condenses, budget) and its estimate from a dry run on the DEV fake; and the
             same estimate of #375's 277 KB manual against what that run spent (the calibration);
             written to candidates.json here
gate         the chosen document through the workflow on ports of its own, the meter answering
             with the DEV fake: wiring and the dry run's time, no spend
run          the chosen document through the workflow against the DEV model, once (below)
ledger       the DEV ledger summed, and the meter's cache hits
score        evidence.json here: outcome, times against the budget, requests against the plan,
             tokens and US$ against the estimate, the largest request, progress reports, fates,
             the generated kind and points
packs        the blind judges' packs under DATA/judge (overview sentences, 20 condensed statements,
             controls; the standalone reader and matcher)
matcher      the matcher's pack, from the reader's answers
verdicts     evidence-judge.json here, from the judges' answers

THE RUN. #352's meter (ledger row per send, the request and answer under DATA/raw, US$ at list
price, refusal once a budget line passes 1.5 x its estimate) on METER_PORT, with two additions:
the hard cap is checked before each send against the ledger plus the estimates of the sends in
flight plus this one's (a send in flight counts at its estimate, and a send that has answered but
not yet written its ledger row counts at nothing, so the cap is near, not exact: the run spent
US$2.64 of US$6.00); and every answer with status 200
is kept by request digest under DATA/cache. A request whose digest has a kept answer not yet used
in this process is answered from it, unsent and unbilled (DATA/served.jsonl). So after an
interruption `run` starts a fresh stack and request, and every request answered before is served
from the cache: no request with an answer is sent again. `run` refuses to start once DATA/done
exists (a second full run is not approved). Ports, refused when taken: S3 stand-in 9421, Temporal
7421/7422, fake_admission 8421, #350's stand-in 8422, the meter 8423. Every process it starts is
stopped on exit. Raw outputs stay in DATA, outside git; files here carry ids, counts and hashes.
"""

import asyncio
import contextlib
import hashlib
import importlib.util
import io
import json
import random
import re
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from threading import local as thread_local
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))  # -I leaves the repository off the path


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r352 = _load("run352", REPO / "docs/validation/352/run.py")
r375 = _load("run375", REPO / "docs/validation/375/run.py")
r353, r350 = r352.r353, r352.r350

import yaml  # noqa: E402
from temporalio.client import Client  # noqa: E402

from kp_canonicalization.methods import document_summary as ds  # noqa: E402
from kp_canonicalization.stages.summary import REPORT_EVERY_S, budgets  # noqa: E402

ROOT = DATA = Path.home() / "kp-data/421"  # DATA moves under ROOT/rehearsal for the rehearsal
LEDGER = DATA / "ledger.jsonl"
CACHE = DATA / "cache"
SERVED = DATA / "served.jsonl"
CAP_USD = 6.0  # the main line's hard cap for this ticket on the DEV key
MAX_ESTIMATE_USD = 5.0  # a candidate is run only when its estimate is at most this
S3_PORT, TEMPORAL_PORT, ADMISSION_PORT, STAND_IN_PORT, METER_PORT = 9421, 7421, 8421, 8422, 8423
r350.S3_PORT, r350.TEMPORAL_PORT, r350.ADMISSION_PORT, r350.STAND_IN_PORT = (
    S3_PORT, TEMPORAL_PORT, ADMISSION_PORT, STAND_IN_PORT)  # fmt: skip
r350.TEMPORAL = f"127.0.0.1:{TEMPORAL_PORT}"
r350.BASE_ENV.update(KP_S3_ENDPOINT=f"http://127.0.0.1:{S3_PORT}", TEMPORAL_ADDRESS=r350.TEMPORAL,
                     KP_ADMISSION_URL=f"http://127.0.0.1:{ADMISSION_PORT}")  # fmt: skip
METER = f"http://127.0.0.1:{METER_PORT}"
r352.DATA, r352.LEDGER, r352.CAP_USD = DATA, LEDGER, CAP_USD
r352.METER_PORT, r352.METER = METER_PORT, METER
r352.rows = lambda path=LEDGER: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []  # noqa: E731
r375.LEDGER = DATA / "unused-375-ledger.jsonl"  # the dry runs write nothing; never #375's
RUNTIME = yaml.safe_load((REPO / "tests/profiles/markdown-dev.yaml").read_text())["runtime"]
ESTIMATE = HERE / "estimate.json"
CHARS_PER_TOKEN = 2.6
SEED = 421

# (id, repository, commit, licence, language); each a whole work in its own order (ORDER)
CANDIDATES = [
    ("trpl-zh-cn", "KaiserY/trpl-zh-cn", "db594d9c100ad8fe3ad90fb2afdfcaf47c9c0733", "MIT", "zh-Hans"),
    ("docker-practice", "yeasy/docker_practice", "fa7738760931e6b5835b139373d8aa965bdc9523",
     "CC-BY-NC-SA-4.0", "zh-Hans"),
    ("rust-book-en", "rust-lang/book", "c976903459e37407cfa6964530ea3469957b3549", "MIT OR Apache-2.0", "en"),
    ("es6tutorial", "ruanyf/es6tutorial", "d27a751258f25cb4d27de70161d3bcd7fe19251e", "CC-BY-NC-4.0", "zh-Hans"),
    ("rust-reference-en", "rust-lang/reference", "8ae7bb4e14595acba232a957446c440066bafeb3",
     "MIT OR Apache-2.0", "en"),
    ("oh-telephony-kit", "openharmony/docs", "f41b9345badd47c7ab0c263344cd7f4b5a549afb", "CC-BY-4.0", "zh-Hans"),
    ("oh-localization-kit", "openharmony/docs", "f41b9345badd47c7ab0c263344cd7f4b5a549afb", "CC-BY-4.0", "zh-Hans"),
]  # fmt: skip
SOURCE_DIR = {"trpl-zh-cn": "src-trpl-zh-cn/repo/src", "docker-practice": "src-docker_practice/repo",
              "rust-book-en": "src-book/repo/src", "es6tutorial": "src-es6tutorial/repo",
              "rust-reference-en": "src-reference/repo/src",
              "oh-telephony-kit": "src-ohdocs/repo/zh-cn/application-dev/reference/apis-telephony-kit",
              "oh-localization-kit": "src-ohdocs/repo/zh-cn/application-dev/reference/apis-localization-kit"}  # fmt: skip
# the file that orders the work's chapters, the link pattern in it and the path a link names:
# mdBook and GitBook's SUMMARY.md, the site's sidebar (es6tutorial's SUMMARY.md is older), or an
# OpenHarmony API reference kit's Readme-CN.md, which is the kit's own first page (its title heading
# and table of contents) and so comes first itself, else the first module's name is the title
SUMMARY = ("SUMMARY.md", r"\]\(([^)#\s]+\.md)\)", "{}")
ORDER = {"es6tutorial": ("sidebar.md", r"\]\(#([^)\s]+)\)", "{}.md"),
         "oh-telephony-kit": ("Readme-CN.md", SUMMARY[1], "{}"),
         "oh-localization-kit": ("Readme-CN.md", SUMMARY[1], "{}")}
FIRST_PAGE = {"oh-telephony-kit", "oh-localization-kit"}
CHOSEN = "oh-telephony-kit"  # from candidates.json: the Chinese candidate nearest 1 MB within rule 1
CHOSEN_SHA256 = "50fb3465e510f63c44a97146b651db827f7bcf8b21fbc4624bb9f88e864893ba"

# Mean completion tokens per call by schema and language (CJK share above 0.3), over every
# summary send with status 200 in #352's and #401 round 2's DEV ledgers (1,747 sends).
OUTPUT = {"en": {"map": 458, "verify": 143, "repair": 298, "reduce": 484, "guide": 193, "opening": 108},
          "zh": {"map": 539, "verify": 160, "repair": 283, "reduce": 569, "guide": 171, "opening": 109}}  # fmt: skip
REPAIRED = 0.10  # share of sentences repaired, then verified again (r375.tokens_of)
# #375 item 4 (evidence-4.json): the 277 KB manual on document-summary@3 before #401
MANUAL_SPENT = {"requests": 158, "input": 405_726, "output": 54_340}


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


# --- the document ---------------------------------------------------------------------------


def chapter_files(doc: str) -> list[Path]:
    """The .md files the work's ORDER file links, each once, in its order; a link to a missing
    file fails."""
    src = ROOT / SOURCE_DIR[doc]
    name, pattern, target = ORDER.get(doc, SUMMARY)
    seen, out = set(), []
    if doc in FIRST_PAGE:
        seen.add((src / name).resolve())
        out.append((src / name).resolve())
    for link in re.findall(pattern, (src / name).read_text()):
        path = (src / target.format(link)).resolve()
        assert path.is_relative_to(src.resolve()) and path.is_file(), link
        if path not in seen:
            seen.add(path)
            out.append(path)
    return out


def join(doc: str) -> int:
    files = chapter_files(doc)
    data = b"\n\n".join(p.read_bytes().strip(b"\n") for p in files) + b"\n"
    data.decode("utf-8")  # fails on a file that is not UTF-8
    (ROOT / "doc").mkdir(parents=True, exist_ok=True)
    (ROOT / "doc" / f"{doc}.md").write_bytes(data)
    print(json.dumps({"doc": doc, "files": len(files), "bytes": len(data), "sha256": sha(data)}))
    return 0


def main_bytes(doc: str) -> bytes:
    return (ROOT / "doc" / f"{doc}.md").read_bytes()


def chosen_bytes() -> bytes:
    data = main_bytes(CHOSEN)
    assert sha(data) == CHOSEN_SHA256, "not the planned document"
    return data


# --- the plan and the estimate (offline) ----------------------------------------------------


def language(document: dict) -> str:
    return "zh" if r352.cjk_share("".join(s["text"] for s in document["sections"])) > 0.3 else "en"


def plan(document: dict) -> dict:
    sections, chunks = document["sections"], len(document["chunks"])
    chunk_requests, overview_requests = ds.planned(document)
    budget, share = budgets(RUNTIME, chunks, chunk_requests, overview_requests)
    statements = sum(s["target"] for s in sections)
    total = sum(ds.size(s["text"]) for s in sections)
    target = min(statements, ds.overview_target(total))
    return {"sections": len(sections), "merged": len(document.get("merged", [])),
            "skipped": len(document["skipped"]), "summarized_size": round(total),
            "chunks": chunks, "split_sections": sum("parts" in s for s in sections),
            "section_reduces": sum("parts" in s and len(s["parts"]) > s["target"] for s in sections),
            "planned": {"chunk": chunk_requests, "overview": overview_requests,
                        "total": chunk_requests + overview_requests},
            "statements_planned": statements, "overview_target": target,
            "budget_s": round(budget), "overview_share_s": round(share),
            "due_offset_s": round(budget + share + RUNTIME["external_start_to_close_slack_s"])}  # fmt: skip


def estimate(calls: list[dict], lang: str) -> dict:
    """Tokens of a dry run's calls: size()/2.6 in, OUTPUT[lang] out per step, and REPAIRED of
    each verify's sentences repaired and verified again at the verify's size (r375.tokens_of,
    split into input and output)."""
    out = OUTPUT[lang]
    tin = tout = extra = 0.0
    for c in calls:
        step = c["step"].split()[-1]
        size_in = c["size"] / CHARS_PER_TOKEN
        tin += size_in
        tout += out[step]
        if step == "verify":
            n = r375.prompt(c["request"]).count("<sentence n=")
            tin += REPAIRED * n * 2 * size_in
            tout += REPAIRED * n * (out["repair"] + out["verify"])
            extra += REPAIRED * n * 2
    largest = max(calls, key=lambda c: c["size"])
    phases = {}
    if len({c["phase"] for c in calls}) > 1:
        for phase in ("chunk", "overview"):
            phases[phase] = estimate([c for c in calls if c["phase"] == phase], lang)
            phases[phase].pop("largest")
    return {"requests": round(len(calls) + extra), "input": round(tin), "output": round(tout), **phases,
            "usd": round(r352.usd(tin, tout), 4),
            "largest": {"step": largest["step"], "tokens": round(largest["size"] / CHARS_PER_TOKEN)}}  # fmt: skip


def dry(doc: str, data: bytes, lang: str) -> dict:
    """The method on the DEV fake (35-word sentences), as #375 runs it: plan, estimate, and
    whether the overview's statements were condensed and in how many requests."""
    r375.fake.WORDS_PER_SENTENCE = 35
    document = r375.markdown_document(data)
    model = r375.Model("dry", None, fake_answers=True)
    result = asyncio.run(r375.summarize(model, doc, json.loads(json.dumps(document))))
    calls = model.calls
    guide = next((i for i, c in enumerate(calls) if c["step"] == "overview guide"), len(calls))
    condensing = [c for c in calls[:guide] if c["step"] == "overview reduce"]
    levels = (result["record"] or {}).get("overview", {}).get("condensed", [])
    return {"doc": doc, "bytes": len(data), "sha256": sha(data), "cjk_language": language(document),
            "plan": plan(document), "dry_outcome": result["outcome"], "dry_sends": len(calls),
            "condensing": {"levels": len(levels), "requests": len(condensing),
                           "statements": sum(len(level) for level in levels)},
            "estimate": estimate(calls, lang)}  # fmt: skip


def candidates() -> int:
    rows = []
    manual = dry("manual-375", r375.LARGE.read_bytes(), "en")
    spent = r352.usd(MANUAL_SPENT["input"], MANUAL_SPENT["output"])
    ratio = round(spent / manual["estimate"]["usd"], 3)
    calibration = {**manual, "spent": {**MANUAL_SPENT, "usd": round(spent, 4)}, "spent_over_estimate": ratio}
    for doc, repository, commit, licence, lang in CANDIDATES:
        row = {**dry(doc, main_bytes(doc), lang[:2]), "language": lang, "repository": repository, "commit": commit, "licence": licence}
        row["estimate"]["usd_calibrated"] = round(row["estimate"]["usd"] * max(1.0, ratio), 4)
        row["eligible"] = {"size_0.8_to_1.2_MB": 800_000 <= row["bytes"] <= 1_200_000,
                           "estimate_at_most_usd_5": row["estimate"]["usd_calibrated"] <= MAX_ESTIMATE_USD,
                           "condenses": row["condensing"]["requests"] > 0}  # fmt: skip
        rows.append(row)
        print(json.dumps({k: row[k] for k in ("doc", "bytes", "language", "condensing", "eligible")}
                         | {"planned": row["plan"]["planned"], "usd": row["estimate"]["usd_calibrated"]}), flush=True)  # fmt: skip
    out = {"calibration": calibration, "candidates": rows, "cap_usd": CAP_USD, "max_estimate_usd": MAX_ESTIMATE_USD}
    (HERE / "candidates.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({"calibration": {"estimate_usd": manual["estimate"]["usd"], "spent_usd": round(spent, 4),
                                      "ratio": ratio}}))  # fmt: skip
    return 0


def write_estimate() -> int:
    """estimate.json: the chosen candidate's row of candidates.json, and its budget line for the
    meter (the calibrated estimate; the meter refuses past 1.5 x it)."""
    row = next(r for r in json.loads((HERE / "candidates.json").read_text())["candidates"] if r["doc"] == CHOSEN)
    assert row["sha256"] == CHOSEN_SHA256 and all(row["eligible"].values()), row["eligible"]
    out = {"doc": CHOSEN, "sha256": CHOSEN_SHA256, "bytes": row["bytes"], "plan": row["plan"],
           "condensing": row["condensing"], "estimate": row["estimate"],
           "budget_usd": {"workflow:summary": row["estimate"]["usd_calibrated"]}, "cap_usd": CAP_USD,
           "overrun": r352.OVERRUN}  # fmt: skip
    ESTIMATE.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["budget_usd"]))
    return 0


# --- the meter with a cache and a reserving cap ----------------------------------------------


def digest(raw: bytes) -> str:
    return sha(json.dumps(json.loads(raw), sort_keys=True, separators=(",", ":"), ensure_ascii=False))


class CachedMeter(r352.Meter):
    """#352's meter, answering a request from DATA/cache when its digest has an answer there not
    yet used by this process (unsent, unbilled, a line in DATA/served.jsonl)."""

    used: dict[str, int] = {}
    reserved: dict[int, float] = {}  # thread -> the estimate of its send in flight

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["content-length"]))
        if not r352.Meter.fake:
            key = digest(raw)
            path = CACHE / f"{key}.jsonl"
            with r352.Meter.lock:
                kept = path.read_text().splitlines() if path.exists() else []
                n = CachedMeter.used.get(key, 0)
                CachedMeter.used[key] = n + 1
                if n < len(kept):
                    with SERVED.open("a") as f:
                        f.write(json.dumps({"run": r350.RUN, "digest": key, "use": n,
                                            "step": r352.schema(json.loads(raw)),
                                            "at": time.strftime("%Y-%m-%dT%H:%M:%S")}) + "\n")  # fmt: skip
            if n < len(kept):
                self.reply(200, json.loads(kept[n])["body"].encode())
                return
        self.rfile = io.BytesIO(raw)
        super().do_POST()


_base_refusal = r352.Meter.refusal
_base_estimate = r352.estimate
_base_forward = r352.forward
_local = thread_local()


def _estimate(request: dict) -> tuple[float, float]:
    """r352.estimate, remembered for this thread's refusal."""
    est = _base_estimate(request)
    _local.usd = r352.usd(*est)
    return est


def _refusal(line: str) -> str | None:
    """#352's refusal (called under the meter's lock), then the cap against the ledger plus the
    sends in flight plus this one at their estimates; a send let through is reserved."""
    if reason := _base_refusal(line):
        return reason
    total = sum(r["usd"] for r in r352.rows())
    if total + sum(CachedMeter.reserved.values()) + _local.usd > CAP_USD:
        return f"the ledger US${total:.4f} and the sends in flight would pass the cap US${CAP_USD}"
    CachedMeter.reserved[threading.get_ident()] = _local.usd
    return None


def _forward(raw: bytes) -> tuple[int, bytes]:
    """r352.forward; the reservation ends with it, and an answer with status 200 is kept."""
    try:
        status, body = _base_forward(raw)
    finally:
        CachedMeter.reserved.pop(threading.get_ident(), None)
    key = digest(raw)
    with r352.Meter.lock:
        if status == 200:
            CACHE.mkdir(parents=True, exist_ok=True)
            with (CACHE / f"{key}.jsonl").open("a") as f:
                f.write(json.dumps({"body": body.decode("utf-8", "replace")}) + "\n")
        with (DATA / "forwarded.jsonl").open("a") as f:
            f.write(json.dumps({"run": r350.RUN, "digest": key, "status": status}) + "\n")
    return status, body


def install_meter() -> None:
    r352.estimate, r352.forward = _estimate, _forward
    r352.Meter.refusal = staticmethod(_refusal)


def use(root: Path) -> None:
    """Every file the meter and the ledger write, under root."""
    global DATA, LEDGER, CACHE, SERVED
    DATA, LEDGER, CACHE, SERVED = root, root / "ledger.jsonl", root / "cache", root / "served.jsonl"
    r352.DATA, r352.LEDGER = DATA, LEDGER
    r352.rows = lambda path=LEDGER: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []  # noqa: E731


def serve_meter() -> ThreadingHTTPServer:
    if r350.taken(METER_PORT):
        raise SystemExit(f"port {METER_PORT} taken; another run holds it")
    server = ThreadingHTTPServer(("127.0.0.1", METER_PORT), CachedMeter)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# --- the workflow run -------------------------------------------------------------------------


async def workflow(fake: bool) -> dict:
    install_meter()
    r352.Meter.fake, r352.Meter.phase, r352.Meter.doc = fake, "workflow", CHOSEN
    r352.Meter.budgets = json.loads(ESTIMATE.read_text())["budget_usd"] if ESTIMATE.exists() else {}
    if fake:
        r352.Meter.budgets.setdefault("workflow:summary", CAP_USD)
    r352.check_key()
    data = chosen_bytes()
    out = DATA / ("dry" if fake else "dev") / r350.RUN
    out.mkdir(parents=True, exist_ok=True)
    server = serve_meter()
    models = {"KP_VLM_BASE_URL": METER, "KP_SUMMARY_BASE_URL": METER}
    try:
        stack = r353.Stack(out)
        stack.container = f"kp-s3-421-{r350.RUN}"
        with stack:
            client = None
            for _ in range(120):
                with contextlib.suppress(RuntimeError):
                    client = await Client.connect(r350.TEMPORAL)
                    break
                await asyncio.sleep(0.5)
            assert client is not None
            bucket = f"md421-{'dry' if fake else 'dev'}-{r350.RUN}"
            store = stack.store(bucket)
            startup = {q: stack.worker(bucket, f"{r350.RUN}-{q}", q, models) for q in r350.QUEUES}
            files = [await r350.put(store, bucket, f"{CHOSEN}.md", data, "main", "text/markdown")]
            start = r350.start_input(f"req_421_{r350.RUN}", files)
            print(json.dumps({"run": r350.RUN, "startup_s": startup, "request_id": start["request_id"]}), flush=True)
            begin = time.monotonic()
            code, text = await asyncio.to_thread(r350.start_request, out, bucket, start)
            row: dict = {"run": r350.RUN, "fake": fake, "commit": r352.commit(), "request_id": start["request_id"],
                         "document_uid": start["document_uid"], "exit": code,
                         "seconds": round(time.monotonic() - begin, 1), "startup_s": startup}  # fmt: skip
            outcome = json.loads(text.strip().splitlines()[-1]) if code == 0 else {"error": text[-3000:]}
            (out / "outcome.json").write_text(json.dumps(outcome, indent=1))
            row["outcome"] = outcome.get("outcome")
            error = outcome.get("error")
            row["reason"] = error.get("reason") if isinstance(error, dict) else None
            if outcome.get("candidate"):
                from kp_canonicalization.methods import markdown_mapping

                content = json.loads(await store.get(outcome["candidate"]["ref"]))
                (out / "content.json").write_text(json.dumps(content, ensure_ascii=False, indent=1))
                try:
                    await markdown_mapping.validate(content, data, store)
                    row["validate"] = "passed"
                except Exception as exc:  # recorded, not raised: score reads it
                    row["validate"] = f"{type(exc).__name__}: {getattr(exc, 'reason', '')}"
            if outcome.get("manifest_ref"):
                (out / "result.json").write_bytes(await store.get(outcome["manifest_ref"]))
            row["objects"] = await r352.dump(store, f"documents/{start['document_uid']}/", out / "objects")
            row["request_objects"] = await r352.dump(store, f"requests/{start['request_id']}/", out / "objects")
            (out / "activities.json").write_text(json.dumps(await r350.activities(client, start["request_id"]), indent=1))
            stack.stop_all()
    finally:
        server.shutdown()
    row["refused"] = r352.Meter.refused
    (out / "run.json").write_text(json.dumps(row, indent=1))
    print(json.dumps({k: row[k] for k in ("run", "outcome", "reason", "seconds")} | {"validate": row.get("validate"),
                      "usd": r352.spent_usd(fake=fake)}), flush=True)  # fmt: skip
    return row


def gate() -> int:
    row = asyncio.run(workflow(fake=True))
    return 0 if row["outcome"] == "complete" else 1


def run() -> int:
    """The real run. DATA/done is written when the document is complete; any other ending is
    judged by the plan's rule (plan.md, One run) before a resume, and done written by hand."""
    if (DATA / "done").exists():
        raise SystemExit("the run is done: one full run is approved")
    if not ESTIMATE.exists():
        raise SystemExit("no estimate.json: the plan comes first")
    row = asyncio.run(workflow(fake=False))
    if row["outcome"] == "complete":
        (DATA / "done").write_text(row["run"])
    else:
        print("not complete: apply plan.md's One run rule before anything else", flush=True)
        return 1
    return 0


def rehearse(drop_after: int | None) -> int:
    """The resume rehearsed without spend, under DATA/rehearsal (its own cache and ledger): the
    upstream is the DEV fake, answering every request with status 200 until drop_after sends,
    then refusing every send as a lost connection (599), as a network drop."""
    global CAP_USD, _base_forward
    use(ROOT / "rehearsal")
    DATA.mkdir(parents=True, exist_ok=True)
    CAP_USD = r352.CAP_USD = 10.0**9
    r352.check_key = lambda: None
    count = {"n": 0}

    def fake_upstream(raw: bytes) -> tuple[int, bytes]:
        count["n"] += 1
        if drop_after is not None and count["n"] > drop_after:
            return 599, json.dumps({"error": {"message": "transport: rehearsal"}}).encode()
        return 200, r352.fake_body(json.loads(raw))

    _base_forward = fake_upstream
    asyncio.run(workflow(fake=False))
    return 0


def rehearsal_check() -> int:
    """evidence-rehearsal.json: per run of the rehearsal, sends and cache hits; every digest the
    later run sent again although an earlier run kept an answer for it not yet served (must be
    none); and whether the last run's summary content equals the gate's."""
    root = ROOT / "rehearsal"
    lines = lambda name: [json.loads(x) for x in (root / name).read_text().splitlines()]  # noqa: E731
    forwarded, served = lines("forwarded.jsonl"), lines("served.jsonl") if (root / "served.jsonl").exists() else []
    runs = list(dict.fromkeys(r["run"] for r in forwarded + served))
    resent = []
    for k, run_id in enumerate(runs[1:], 1):
        earlier = [r for r in forwarded if r["run"] in runs[:k] and r["status"] == 200]
        kept: dict[str, int] = {}
        for r in earlier:
            kept[r["digest"]] = kept.get(r["digest"], 0) + 1
        hits: dict[str, int] = {}
        for r in served:
            if r["run"] == run_id:
                hits[r["digest"]] = hits.get(r["digest"], 0) + 1
        for r in forwarded:
            if r["run"] == run_id and hits.get(r["digest"], 0) < kept.get(r["digest"], 0):
                resent.append(r["digest"])

    def summary_of(path: Path) -> object:
        content = json.loads(path.read_text())
        return [e["content"] for e in content["enrichments"] if e["item_id"].startswith("document-summary")]

    last = root / "dev" / runs[-1] / "content.json"
    gates = sorted((ROOT / "dry").glob("*/content.json"), key=lambda p: p.stat().st_mtime)
    out = {"runs": [{"run": r, "sent": sum(f["run"] == r for f in forwarded),
                     "sent_ok": sum(f["run"] == r and f["status"] == 200 for f in forwarded),
                     "served_from_cache": sum(x["run"] == r for x in served)} for r in runs],
           "resent_with_an_answer": resent,
           "last_run_complete": last.exists(),
           "summary_equals_gate": last.exists() and bool(gates) and summary_of(last) == summary_of(gates[-1])}  # fmt: skip
    out["pass"] = len(runs) >= 2 and not resent and out["summary_equals_gate"]
    (HERE / "evidence-rehearsal.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out))
    return 0 if out["pass"] else 1


def ledger() -> int:
    table: dict[str, dict] = {}
    for r in r352.rows():
        for key in (r["step"], "total"):
            t = table.setdefault(key, {"sends": 0, "input": 0, "output": 0, "usd": 0.0, "estimated": 0})
            t["sends"] += 1
            t["input"] += r["prompt_tokens"]
            t["output"] += r["completion_tokens"]
            t["usd"] = round(t["usd"] + r["usd"], 6)
            t["estimated"] += bool(r["estimated"])
    served = len(SERVED.read_text().splitlines()) if SERVED.exists() else 0
    print(json.dumps({"ledger": table, "served_from_cache": served, "cap_usd": CAP_USD}, indent=1))
    return 0


# --- scoring ----------------------------------------------------------------------------------


def run_dir(kind: str = "dev") -> Path:
    """The run's directory: the last run under DATA/kind that ended (run.json written)."""
    runs = sorted((p.parent for p in (DATA / kind).glob("*/run.json")), key=lambda p: p.stat().st_mtime)
    return runs[-1]


def item_dir(out: Path) -> Path:
    (record,) = out.glob("objects/documents/*/items/*/record.json")
    return record.parent


def raw_calls(raw: Path) -> list[dict]:
    """Every saved send: its row, request and parsed answer content (None when not 200)."""
    calls = []
    for f in sorted(raw.glob("*.json")):
        d = json.loads(f.read_text())
        content = None
        if d["row"]["status"] == 200:
            content = json.loads(d["response"])["choices"][0]["message"]["content"]
        calls.append({"row": d["row"], "request": d["request"], "content": content})
    return calls


STATEMENT = re.compile(r"^\[(\d+)\] (.*)$", re.M)  # "[n] (heading) text"; a heading may hold ")"


def cited_layers(record: dict, calls: list[dict]) -> list[dict]:
    """Per published overview sentence (the reduce's, then the second opening's when there is
    one), the statements its reduce answer cited, from the saved request and answer that wrote
    it, each marked "condensed" when its text is a kept condensed statement's, else "section"."""
    ov = record["overview"]
    condensed = {f["text"] for level in ov.get("condensed", []) for f in level if f["text"]}
    written = [f.get("original") or f["text"] for f in ov["fates"]]

    def answer_of(schema: str, texts: list[str]) -> tuple[dict, list[dict]]:
        for c in calls:
            if c["content"] and r352.schema(c["request"]) == schema:
                sentences = json.loads(c["content"])["sentences"]
                if [x["text"] for x in sentences[: len(texts)]] == texts:
                    return c, sentences
        raise LookupError(f"no {schema} answer wrote these sentences")

    def layers(call: dict, sources: list[int]) -> dict:
        listing = STATEMENT.findall(r352.text_of(call["request"]).split("<statements>")[1].split("</statements>")[0])
        cited = [listing[n - 1][1] for n in sorted(set(sources)) if 1 <= n <= len(listing)]
        hit = [any(line.endswith(") " + t) for t in condensed) for line in cited]
        return {"cited": len(cited), "condensed": sum(hit), "section": len(hit) - sum(hit)}

    call, sentences = answer_of("reduce", written)
    out = [{"sentence": k, **layers(call, x["sources"])} for k, x in enumerate(sentences[: len(written)])]
    if "fate" in (ov.get("opening") or {}):
        second = ov["opening"]["fate"]
        call, sentences = answer_of("opening", [second.get("original") or second["text"]])
        out.insert(0, {"sentence": "second opening", **layers(call, sentences[0]["sources"])})
    return out


def fates_count(fates: list[dict]) -> dict:
    return {"all": len(fates), "kept": sum(bool(f["text"]) and "original" not in f for f in fates),
            "rewritten": sum(bool(f["text"]) and "original" in f for f in fates),
            "dropped": sum(not f["text"] for f in fates)}  # fmt: skip


def summary_times(activities: list[dict]) -> dict:
    """Seconds from summary_sections' scheduling to summary_overview's close, and per phase."""
    by = lambda name: [a for a in activities if a["activity"] == name]  # noqa: E731
    sections, chunks, overview = by("summary_sections"), by("summary_chunk"), by("summary_overview")
    start, end = min(a["scheduled"] for a in sections), max(a["closed"] for a in overview)
    return {"summary_s": round(end - start, 1),
            "chunks_s": round(max(a["closed"] for a in chunks) - min(a["started"] for a in chunks), 1),
            "overview_s": round(sum(a["closed"] - a["started"] for a in overview), 1),
            "summary_start": start, "chunks_end": max(a["closed"] for a in chunks),
            "overview_start": min(a["started"] for a in overview)}  # fmt: skip


def summary_content(out: Path) -> dict:
    content = json.loads((out / "content.json").read_text())
    (e,) = [e for e in content["enrichments"] if e["item_id"].startswith("document-summary")]
    return e["content"]


def score(kind: str = "dev") -> int:
    r401 = _load("run401", REPO / "docs/validation/401/run.py")
    out = run_dir(kind)
    run = json.loads((out / "run.json").read_text())
    item = item_dir(out)
    record = json.loads((item / "record.json").read_text())
    document = json.loads((item / "sections.json").read_text())
    planned = ds.planned(document)
    chunk_steps: dict[str, int] = {}
    chunk_tokens = {"input": 0, "output": 0}
    for f in (item / "chunks").glob("*.json"):
        for step, v in json.loads(f.read_text())["steps"].items():
            chunk_steps[step] = chunk_steps.get(step, 0) + v["calls"]
            chunk_tokens["input"] += v["prompt_tokens"]
            chunk_tokens["output"] += v["completion_tokens"]
    total_tokens = {"input": sum(v["prompt_tokens"] for v in record["steps"].values()),
                    "output": sum(v["completion_tokens"] for v in record["steps"].values())}  # fmt: skip
    by_phase = {"chunk": chunk_tokens, "overview": {k: total_tokens[k] - chunk_tokens[k] for k in total_tokens}}
    for v in by_phase.values():
        v["usd"] = round(r352.usd(v["input"], v["output"]), 4)
    all_steps = {k: v["calls"] for k, v in record["steps"].items()}
    overview_steps = {k: all_steps[k] - chunk_steps.get(k, 0) for k in all_steps}
    raw = DATA / "raw" if kind == "dev" else DATA / "dry/raw"
    calls = raw_calls(raw)
    ledger = r352.rows(LEDGER if kind == "dev" else DATA / "dry/ledger.jsonl")
    if kind != "dev":  # the gate's ledger holds the gate's run only when it ran once
        ledger = [r for r in ledger if r["raw"].startswith(run["run"])]
        calls = [c for c in calls if c["row"]["raw"].startswith(run["run"])]
    served = [json.loads(x) for x in SERVED.read_text().splitlines()] if kind == "dev" and SERVED.exists() else []
    times = summary_times(json.loads((out / "activities.json").read_text()))
    p = plan(document)
    reports = [json.loads(x) for x in (out / "reports.jsonl").read_text().splitlines()]
    progress = [{"seq": r["seq"], "stage": r["stage"], "progress": r["progress"]} for r in reports
                if r["progress"] and r["progress"]["unit"] in ("chunks", "requests")]  # fmt: skip
    # the design (summarize.py): a chunks report once chunks have run REPORT_EVERY_S since the
    # summary began; a requests report once the overview answers an ask that much after the last
    expected = {"chunks": times["chunks_end"] - times["summary_start"] >= REPORT_EVERY_S,
                "requests": times["summary_s"] >= REPORT_EVERY_S}  # fmt: skip
    estimate_json = json.loads(ESTIMATE.read_text())
    largest = max(ledger, key=lambda r: r["prompt_tokens"]) if ledger else None
    sections_fates = [f for s in record["sections"] for f in s["fates"]]
    condensed_fates = [f for level in record["overview"].get("condensed", []) for f in level]
    ov = record["overview"]
    out_json = {
        "run": run["run"], "kind": kind, "commit": run["commit"], "doc": CHOSEN, "sha256": CHOSEN_SHA256,
        "outcome": run["outcome"], "reason": run["reason"], "validate": run.get("validate"),
        "first_send_at": ledger[0]["at"] if ledger else None,  # local time; the plan must come first
        "workflow_s": run["seconds"], **{k: v for k, v in times.items() if k.endswith("_s")},
        "budget_s": p["budget_s"], "overview_share_s": p["overview_share_s"],
        "time_within_budget": 0 < times["summary_s"] <= p["budget_s"],
        "planned": {"chunk": planned[0], "overview": planned[1], "total": sum(planned)},
        "asked": {"chunk": sum(chunk_steps.values()), "overview": sum(overview_steps.values()),
                  "by_step_chunk": chunk_steps, "by_step_overview": overview_steps},
        "sends": {"sent": len(ledger), "status_200": sum(r["status"] == 200 for r in ledger),
                  "estimated_rows": sum(bool(r["estimated"]) for r in ledger), "served_from_cache": len(served)},
        "sends_within_plan": 0 < len(ledger) <= sum(planned),
        "spend": {"input": sum(r["prompt_tokens"] for r in ledger), "output": sum(r["completion_tokens"] for r in ledger),
                  "usd": round(sum(r["usd"] for r in ledger), 4)},
        "spend_by_phase_from_the_record": by_phase,
        "estimate": estimate_json["estimate"], "cap_usd": CAP_USD,
        "largest_request": largest and {"step": largest["step"], "prompt_tokens": largest["prompt_tokens"],
                                        "estimated_tokens": largest["est_input"], "size": largest["size"]},
        "largest_estimated_tokens": max((r["est_input"] for r in ledger), default=0),
        "progress_reports": progress, "progress_expected": expected,
        "progress_as_designed": all(any(x["progress"]["unit"] == u for x in progress) == want
                                    for u, want in expected.items()),
        "due_at_reported": any(r.get("due_at") for r in reports),
        "sections": fates_count(sections_fates),
        "overview": {"target": ov["target"], **fates_count(ov["fates"]),
                     "published": len(summary_content(out)["overview"]),
                     **r401.fate_of(record)},
        "condensed": {"levels": len(ov.get("condensed", [])), **fates_count(condensed_fates)},
        "layers": cited_layers(record, calls),
        "guide": r401.redacted(ov.get("guide")),
    }  # fmt: skip
    out_json["overview"].pop("opening_reason", None)
    name = "evidence.json" if kind == "dev" else "evidence-gate.json"
    (HERE / name).write_text(json.dumps(out_json, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: out_json[k] for k in ("outcome", "summary_s", "budget_s", "planned", "sends", "spend",
                                                "largest_request", "progress_reports", "overview", "condensed")},
                     ensure_ascii=False))  # fmt: skip
    return 0


# --- blind judges on the session's subscription (packs under ROOT/judge) ----------------------

JUDGE = ROOT / "judge"
NUMBER = re.compile(r"\d+")
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_.]{2,}")


def evidence_text(document: dict, indices: list[int]) -> str:
    sections = document["sections"]
    return "\n\n".join(f"## {sections[i]['heading']}\n{sections[i]['text']}" for i in sorted(set(indices)))


def control_of(item: dict, names: list[str]) -> dict | None:
    """item with one change (plan.md, Controls): its first number to one not in its evidence,
    else its first Latin identifier found in its evidence to the first of names not in it."""
    sentence, evidence = item["sentence"], item["evidence"]
    if m := NUMBER.search(sentence):
        n = int(m.group())
        new = next(str(n + d) for d in range(7, 10**6) if str(n + d) not in evidence)
        return {**item, "sentence": sentence[: m.start()] + new + sentence[m.end():],
                "control": f"number {m.group()} -> {new}"}  # fmt: skip
    for m in IDENTIFIER.finditer(sentence):
        if m.group() in evidence:
            new = next((x for x in names if x not in evidence and m.group() not in x and x not in m.group()), None)
            if new:
                return {**item, "sentence": sentence[: m.start()] + new + sentence[m.end():],
                        "control": f"identifier {m.group()} -> {new}"}  # fmt: skip
    return None


def controls(items: list[dict], count: int, rng: random.Random, names: list[str]) -> list[dict]:
    out = []
    for item in rng.sample(items, len(items)):
        if len(out) == count:
            break
        if (c := control_of(item, names)) is not None:
            assert c["sentence"] != item["sentence"]
            out.append(c)
    assert len(out) == count, "not enough items for the controls"
    return out


def write_pack(kind: str, items: list[dict], rng: random.Random) -> None:
    """items shuffled under random codes; the key (what each code is) apart from the pack."""
    rng.shuffle(items)
    codes = rng.sample(range(100, 1000), len(items))
    key, pack = {}, []
    for code, item in zip(codes, items, strict=True):
        name = f"{kind[0].upper()}{code}"
        key[name] = {k: v for k, v in item.items() if k not in ("sentence", "evidence")}
        pack.append({"code": name, "sentence": item["sentence"], "evidence": item["evidence"]})
    assert len({p["code"] for p in pack}) == len(pack) == len(items) == len(key)
    JUDGE.mkdir(parents=True, exist_ok=True)
    (JUDGE / f"{kind}-key.json").write_text(json.dumps(key, indent=1, ensure_ascii=False))
    (JUDGE / f"{kind}-pack.json").write_text(json.dumps(pack, indent=1, ensure_ascii=False))
    print(json.dumps({"kind": kind, "items": len(pack), "chars": sum(len(p["evidence"]) for p in pack)}))


def packs() -> int:
    out = run_dir()
    item = item_dir(out)
    record = json.loads((item / "record.json").read_text())
    document = json.loads((item / "sections.json").read_text())
    content = summary_content(out)
    by_id = {s["section_id"]: i for i, s in enumerate(document["sections"])}
    names = sorted({m for s in document["sections"] for m in IDENTIFIER.findall(s["text"])})
    rng = random.Random(SEED)
    rng.shuffle(names)
    overview = [{"kind": "overview", "n": k, "sentence": o["text"],
                 "evidence": evidence_text(document, [by_id[e["section_id"]] for e in o["evidence"]])}
                for k, o in enumerate(content["overview"])]  # fmt: skip
    pool = [(li, k, f) for li, level in enumerate(record["overview"].get("condensed", []))
            for k, f in enumerate(level) if f["text"]]  # fmt: skip
    sample = rng.sample(pool, min(20, len(pool)))
    condensed = [{"kind": "condensed", "level": li, "n": k, "sentence": f["text"],
                  "evidence": evidence_text(document, f["origins"])} for li, k, f in sample]  # fmt: skip
    write_pack("overview", overview + controls(overview, 5, rng, names), rng)
    write_pack("condensed", condensed + controls(condensed, 3, rng, names), rng)
    (JUDGE / "reader-pack.json").write_text(json.dumps([{"code": "R1", "overview": content["overview_text"]}],
                                                       ensure_ascii=False, indent=1))  # fmt: skip
    return 0


MANUAL_READER = Path.home() / "kp-data/401/r2/judge"  # #401's reader answers, the control's source


def matcher() -> int:
    """The matcher's item: the document's title, first page and every heading; the reader's
    account and #401's reader account of the manual, in seeded order."""
    (own,) = json.loads((JUDGE / "reader-answer.json").read_text())
    key401 = json.loads((MANUAL_READER / "reader-key.json").read_text())
    code = next(c for c, d in key401.items() if d == "manual")
    other = next(a for f in sorted(MANUAL_READER.glob("reader-answer-*.json"))
                 for a in json.loads(f.read_text()) if a["code"] == code)  # fmt: skip
    item = item_dir(run_dir())
    document = json.loads((item / "sections.json").read_text())
    first = document["sections"][0]
    headings = [s["heading"] for s in document["sections"]] + [m["heading"] for m in document.get("merged", [])]
    text = (f"Title: {document['title']}\n\n## {first['heading']}\n{first['text']}\n\nEvery heading of the "
            f"document, summarized sections first, then the short ones merged into them:\n" + "\n".join(headings))
    pair = [("own", own), ("control", other)]
    random.Random(SEED + 1).shuffle(pair)
    (JUDGE / "matcher-key.json").write_text(json.dumps({"A": pair[0][0], "B": pair[1][0]}))
    (JUDGE / "matcher-pack.json").write_text(json.dumps([{"code": "M1", "document": text,
        **{label: {"is": a["is"], "covers": a["covers"]} for label, (_, a) in zip("AB", pair, strict=True)}}],
        ensure_ascii=False, indent=1))  # fmt: skip
    return 0


def verdicts() -> int:
    """evidence-judge.json: per judged item its kind, place, control and verdict (Fable's when the
    judge was unsure); counts; the standalone check. No sentence, evidence or reason text."""
    out: dict = {"judge": "Opus 5.5, effort high, blind; unsure items: Fable 5.2, effort high"}
    for kind in ("overview", "condensed"):  # a missing pack or answer fails here
        key = json.loads((JUDGE / f"{kind}-key.json").read_text())
        got = {a["code"]: a for a in json.loads((JUDGE / f"{kind}-answer.json").read_text())}
        fable_path = JUDGE / f"{kind}-fable-answer.json"
        fable = {a["code"]: a for a in json.loads(fable_path.read_text())} if fable_path.exists() else {}
        assert sorted(got) == sorted(key), f"{kind}: an answer is missing or extra"
        unsure = sorted(c for c, a in got.items() if a["verdict"] == "unsure")
        assert sorted(fable) == unsure, f"{kind}: Fable must read exactly the unsure items"
        rows = [{"code": c, **k, "verdict": fable.get(c, got[c])["verdict"], "unsure_first": c in fable}
                for c, k in sorted(key.items(), key=lambda x: (x[1].get("level", 0), x[1]["n"], "control" in x[1]))]  # fmt: skip
        real = [r for r in rows if "control" not in r]
        ctrl = [r for r in rows if "control" in r]
        out[kind] = {"items": len(real), "supported": sum(r["verdict"] == "supported" for r in real),
                     "unsupported": [r["n"] for r in real if r["verdict"] == "unsupported"],
                     "still_unsure": [r["n"] for r in real if r["verdict"] == "unsure"],
                     "controls": len(ctrl), "controls_caught": sum(r["verdict"] == "unsupported" for r in ctrl),
                     "rows": rows}  # fmt: skip
    (m,) = json.loads((JUDGE / "matcher-answer.json").read_text())
    (r,) = json.loads((JUDGE / "reader-answer.json").read_text())
    truth = json.loads((JUDGE / "matcher-key.json").read_text())
    verdict = {truth["A"]: m["A"], truth["B"]: m["B"]}
    out["standalone"] = {"own": verdict["own"], "control": verdict["control"],
                         "pass": verdict["own"] == "match" and verdict["control"] == "no match",
                         "first_sentence_says_what": r["first_sentence_says_what"],
                         "standalone": r["standalone"]}  # fmt: skip
    (HERE / "evidence-judge.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: {x: y for x, y in v.items() if x != "rows"} if isinstance(v, dict) else v
                      for k, v in out.items()}, ensure_ascii=False))  # fmt: skip
    return 0


COMMANDS = {"candidates": candidates, "estimate": write_estimate, "gate": gate, "run": run, "ledger": ledger,
            "rehearsal-check": rehearsal_check, "score": score, "score-gate": lambda: score("dry"),
            "packs": packs, "matcher": matcher, "verdicts": verdicts}  # fmt: skip

if __name__ == "__main__":
    match sys.argv[1:]:
        case ["join", doc]:
            sys.exit(join(doc))
        case ["rehearse", *rest]:
            sys.exit(rehearse(int(rest[0]) if rest else None))
        case [command] if command in COMMANDS:
            sys.exit(COMMANDS[command]())
        case _:
            raise SystemExit(__doc__)
