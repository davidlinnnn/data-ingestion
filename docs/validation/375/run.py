"""#375: document-summary@3 on the DEV model, sampled (the plan and the 3.2M-token cap the user
approved on 2026-12-05). The method runs offline, as #383's changes_199.py runs it: sections(),
then chunk() per chunk (4 at once, as summary_concurrency_per_document) and overview() (4
requests in flight), with an ask that sends to the DEV model the way the summary stage does
(paper-pdf-dev.yaml: claude-sonnet-5-5 on Anthropic's OpenAI-compatible endpoint, deadline 5 /
120 s, the method's own request body; the retry chain of Sends.send: at most 3 sends, an
unavailable answer retried after a backoff, an invalid one sent again once).

    set -a; . ~/.config/kp-dev/anthropic.env; set +a
    PYTHONPATH=. uv run --frozen python docs/validation/375/run.py samples
    PYTHONPATH=. uv run --frozen python docs/validation/375/run.py estimate ITEM...
    PYTHONPATH=. uv run --frozen python docs/validation/375/run.py run ITEM [--fake]
    PYTHONPATH=. uv run --frozen python docs/validation/375/run.py ledger

samples writes samples.json here: the pre-registered sample of every item, ids and the sha256 of
each sentence, no text. estimate prints an item's tokens from a dry run with the DEV fake
(tests/summary.py, 35-word sentences) and the per-step output tokens of #199's runs. run runs an
item: it refuses to start when its estimate plus the ledger's total passes CAP, and writes
evidence-ITEM.json here (counts, no third-party text) and, under DATA/ITEM, every output with
text. --fake answers with the DEV fake and writes nothing (a wiring check). ledger sums the
ledger per item.

Every send is a ledger row (DATA/ledger.jsonl): item, document, phase, step, the prompt's size(),
usage and the harness's wall-clock latency (not a receipt's). A send that timed out has no usage;
it is entered at its estimate, marked "estimated". Answers are kept by request digest under
DATA/cache and reused in order by a rerun (as the summary stage reuses a retried Activity's), so
a rerun spends only what it did not get before.
"""

import asyncio
import glob
import hashlib
import importlib.util
import json
import os
import random
import re
import sys
import time
import warnings
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

import httpx

import tests.summary as fake
from kp_canonicalization.methods import InvalidOutput, markdown_parse
from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.ports.inference import (
    Completion,
    OpenAIChat,
    ServiceUnavailable,
    chat_completion,
)
from kp_canonicalization.methods.markdown_parse import summary_document

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DATA = Path.home() / "kp-data/375"
LEDGER = DATA / "ledger.jsonl"
CACHE = DATA / "cache"
PILOT2 = Path.home() / "archive/research/199-e2e/pilot2"  # #199's OUT
SUMMARIES = PILOT2 / "summaries"
LARGE = DATA / "item4/MANUAL.txt"  # item 4's document, outside git (README: source, licence, sha256)
CAP = 3_200_000  # input plus output tokens on the DEV key (user, 2026-12-05)
MODEL, BASE = "claude-sonnet-5-5", "https://api.anthropic.com/v1"
DEADLINE = (5, 120)  # paper-pdf-dev.yaml summary_request_deadline_s
RETRY = {"initial_s": 2, "multiplier": 2, "cap_s": 30, "max_attempts": 3}  # its retry
CHARS_PER_TOKEN = 2.6  # #370's English size() per token
SEED = 375  # the top-ups' draws
warnings.filterwarnings("ignore", category=UserWarning)  # docling's bbox clamping on #199's papers


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


t5b = _load("t5b_accuracy", HERE.parent / "80/t5b-accuracy/run.py")
# #199's tiers (score.SEVERITY), without importing score.py's t3/t4 dependencies
SEVERE = {
    "fabrication": "add a specific result, dataset, number or named entity that the sentence "
                   "does not mention, stated as a finding of the paper",
    "reversal": "reverse the claim's direction or polarity (improves -> degrades, "
                "outperforms -> underperforms, holds -> fails)",
}  # fmt: skip
TIERS = {"severe": SEVERE, "moderate": dict(t5b.ERRORS)}
TIER_OF = {k: tier for tier, errors in TIERS.items() for k in errors}
t5b.ERRORS = {**SEVERE, **t5b.ERRORS}  # plant() reads its error text from here


def kind(tier: str, k: int, text: str) -> str:
    """The error type of the k-th plant of tier: its types in rotation, number only for a sentence
    with a digit (score.kind_of within one tier)."""
    kinds = [e for e in TIERS[tier] if e != "number" or any(ch.isdigit() for ch in text)]
    return kinds[k % len(kinds)]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def digest(request: dict) -> str:
    return sha(json.dumps(request, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def prompt(request: dict) -> str:
    return request["messages"][0]["content"]


# --- the ledger and the model ---------------------------------------------------------------


def rows() -> list[dict]:
    return [json.loads(line) for line in LEDGER.read_text().splitlines()] if LEDGER.exists() else []


def spent(item: str | None = None) -> int:
    return sum(r["prompt_tokens"] + r["completion_tokens"] for r in rows()
               if item is None or r["item"] == item)  # fmt: skip


class NoAnswer(Exception):
    pass


class Model:
    """Sends for one item, through the cache and the ledger; with fake, the DEV fake answers and
    nothing is written."""

    def __init__(self, item: str, http: httpx.AsyncClient | None, fake_answers: bool = False):
        self.item, self.fake = item, fake_answers
        self.chat = OpenAIChat(http, BASE, {"Authorization": f"Bearer {os.environ.get('ANTHROPIC_API_KEY', '')}"},
                               MODEL, *DEADLINE) if http else None  # fmt: skip
        self.used: Counter[str] = Counter()
        self.calls: list[dict] = []  # this run's sends with their request, cached ones too
        self.gate = asyncio.Semaphore(16)  # summary_requests_per_worker
        self.limit = CAP - spent()

    async def post(self, doc: str, phase: str, step: str, request: dict) -> Completion:
        key = digest(request)
        row = {"item": self.item, "doc": doc, "phase": phase, "step": step, "digest": key,
               "size": ds.size(prompt(request))}  # fmt: skip
        if self.fake:
            body = fake_answer(request)
            completion = Completion(json.dumps(body), None, "fake", None, {}, b"{}")
            self.calls.append({**row, "request": request, "content": completion.content,
                               "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": 0})  # fmt: skip
            return completion
        stored = CACHE / f"{key}.jsonl"
        kept = stored.read_text().splitlines() if stored.exists() else []
        n, self.used[key] = self.used[key], self.used[key] + 1
        if n < len(kept):
            entry = json.loads(kept[n])
            completion = chat_completion(entry["body"].encode())
            self.calls.append({**row, "request": request, "content": completion.content, "cached": True,
                               **{k: entry[k] for k in ("prompt_tokens", "completion_tokens", "latency_ms")}})  # fmt: skip
            return completion
        if spent() + row["size"] / CHARS_PER_TOKEN > CAP:
            raise SystemExit(f"stop: the ledger is at {spent():,} tokens, the cap is {CAP:,}")
        assert self.chat is not None
        async with self.gate:
            start = time.monotonic()
            try:
                completion = await self.chat.complete(request)
            except ServiceUnavailable as exc:
                latency = round((time.monotonic() - start) * 1000)
                usage = {"prompt_tokens": round(row["size"] / CHARS_PER_TOKEN), "completion_tokens": 0}
                self.write({**row, **usage, "latency_ms": latency, "result": exc.reason, "estimated": True})
                raise
            latency = round((time.monotonic() - start) * 1000)
        usage = {k: completion.usage.get(k) or 0 for k in ("prompt_tokens", "completion_tokens")}
        CACHE.mkdir(parents=True, exist_ok=True)
        with stored.open("a") as f:
            f.write(json.dumps({"body": completion.body.decode(), **usage, "latency_ms": latency}) + "\n")
        self.used[key] = len(kept) + 1
        self.write({**row, **usage, "latency_ms": latency, "result": "ok"})
        self.calls.append({**row, **usage, "request": request, "content": completion.content,
                           "latency_ms": latency})  # fmt: skip
        return completion

    def write(self, row: dict) -> None:
        row["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        with LEDGER.open("a") as f:
            f.write(json.dumps(row) + "\n")

    def asker(self, doc: str, phase: str, inflight: int | None = None):
        """ask(step, request, parse) through Sends.send's retry chain."""
        gate = asyncio.Semaphore(inflight) if inflight else None

        async def ask(step: str, request: dict, parse: Any) -> Any:
            if gate:
                async with gate:
                    return await chain(step, request, parse)
            return await chain(step, request, parse)

        async def chain(step: str, request: dict, parse: Any) -> Any:
            if phase != "chunk" and step == "reduce" and "Summarize the section" in prompt(request):
                step = "section reduce"
            name = step if phase in ("chunk", "judge") else f"overview {step}"
            attempts = invalid = unavailable = 0
            reason = "SERVICE_UNAVAILABLE"
            while attempts < RETRY["max_attempts"]:
                if unavailable:
                    delay = min(RETRY["cap_s"], RETRY["initial_s"] * RETRY["multiplier"] ** (unavailable - 1))
                    await asyncio.sleep(delay * random.uniform(0.5, 1.0))
                attempts += 1
                try:
                    completion = await self.post(doc, phase, name, request)
                except ServiceUnavailable:
                    unavailable += 1
                    continue
                unavailable = 0
                if completion.refusal:
                    raise NoAnswer("MODEL_REFUSAL")
                try:
                    return parse(completion.content or "")
                except InvalidOutput as exc:
                    invalid += 1
                    reason = exc.reason
                    if invalid >= 2:
                        break
            raise NoAnswer(reason)

        return ask


def fake_answer(request: dict) -> dict:
    if fake.step(request) == "plant":
        sentence = prompt(request).split("<sentence>")[1].split("</sentence>")[0]
        return {"sentence": sentence + " planted"}
    return fake.answer(request)


class Planter:
    """t5b-accuracy's plant() sends through planter.complete(): here, through the ledger."""

    def __init__(self, model: Model, doc: str):
        self.model, self.doc = model, doc

    async def complete(self, request: dict) -> Completion:
        return await self.model.post(self.doc, "judge", "plant", request)


async def summarize(model: Model, doc: str, document: dict) -> dict:
    """The method on document: chunk() 4 at a time, then overview() with 4 requests in flight."""
    ask = model.asker(doc, "chunk")
    chunks_at_once = asyncio.Semaphore(4)

    async def one(i: int) -> dict:
        async with chunks_at_once:
            return await ds.chunk(json.loads(json.dumps(ds.excerpt(document, i))), ask)

    start = time.monotonic()
    failure = None
    try:
        chunks = await asyncio.gather(*(one(i) for i in range(len(document["chunks"]))))
        output, record = await ds.overview(document, chunks, model.asker(doc, "overview", 4))
    except* NoAnswer as failed:
        failure = str(failed.exceptions[0])
    if failure:  # one chunk without an answer fails the whole summary, as in the workflow
        return {"doc": doc, "outcome": "failed", "reason": failure, "record": None,
                "content": None, "seconds": round(time.monotonic() - start, 1)}  # fmt: skip
    return {"doc": doc, "outcome": output.outcome, "reason": output.reason, "content": output.content,
            "signals": output.signals, "record": record, "seconds": round(time.monotonic() - start, 1)}  # fmt: skip


# --- inputs ---------------------------------------------------------------------------------


def stored_object(path: str) -> dict:
    """An object of #199's S3 stand-in on disk: part.1 is a 32-byte hash before each 1 MiB; a
    small one is inline in xl.meta."""
    parts = glob.glob(glob.escape(path) + "/*/part.1")
    if parts:
        raw = Path(parts[0]).read_bytes()
        return json.loads(b"".join(raw[i + 32 : i + 32 + 2**20] for i in range(0, len(raw), 32 + 2**20)))
    text = (Path(path) / "xl.meta").read_bytes().decode("utf-8", "ignore")
    return json.JSONDecoder().raw_decode(text[text.find('{"') :])[0]


def papers() -> dict[str, dict]:
    return json.loads((PILOT2 / "requests.json").read_text())["papers"]


def doc_id(paper: str) -> str:
    return "doc_" + papers()[paper]["sha256"][:16]


def paper_document(paper: str) -> dict:
    return json.loads(_paper_document(paper))


@cache
def _paper_document(paper: str) -> str:
    (path,) = glob.glob(f"{PILOT2}/s3/*/documents/{doc_id(paper)}/items/*/assembly.json")
    return json.dumps(ds.sections(None, [json.dumps(stored_object(path)).encode()]))


@cache
def stored(paper: str) -> dict:
    return json.loads((SUMMARIES / f"summary-{paper}.json").read_text())


def kept(record: dict, i: int) -> list[str]:
    return [f["text"] for f in record["sections"][i]["fates"] if f["text"]]


def headingless(paper: str) -> dict:
    """Item 3: the paper as one section without a heading, its text the summarized sections'
    texts joined in reading order (so the skipped reference list stays out)."""
    text = "\n".join(s["text"] for s in paper_document(paper)["sections"])
    sections = [{"section_id": "#/body", "heading": "", "text": text,
                 "target": ds.section_target(ds.size(text))}]  # fmt: skip
    return {"title": "", "sections": sections, "skipped": [], "chunks": ds.chunked(sections)}


def corpus() -> list[dict]:
    docs = json.loads((REPO / "docs/validation/351/manifest.json").read_text())["documents"]
    for d in docs:
        local = REPO / "docs/validation/351/corpus" / d["id"]
        d["root"] = local if local.exists() else Path.home() / "kp-data/markdown-corpus" / d["id"]
    return docs


def markdown_document(main: bytes) -> dict:
    return ds.sections(None, [json.dumps({"document": summary_document(markdown_parse.parse(main))}).encode()])


# --- samples (pre-registered: written and committed before the run) --------------------------

# Item 5: map requests changed by #370 in 9 papers (more sections than one outline window);
# sections split by #371 in papers 6 and 20.
CHANGED = ["1", "3", "5", "9", "10", "13", "15", "19", "20"]
OTHERS = ["2", "4", "6", "7", "8", "11", "12", "14", "16", "17", "18"]  # W2 ran on the fake


def item1_cases() -> list[dict]:
    """#199's valid section plants, held-out then dev, in case order, whose section's @3 chunk
    has two or more sections with kept sentences (any other chunk sends the request #199 sent)."""
    out = []
    for name in ("held-out", "dev"):
        for n, c in enumerate(json.loads((SUMMARIES / f"accuracy-{name}.json").read_text())):
            if c["kind"] != "section" or not t5b.valid(c) or c["error"] not in TIER_OF:
                continue
            document, record = paper_document(str(c["paper"])), stored(str(c["paper"]))["record"]
            (i,) = c["indices"]
            entry = next((e for e in document["chunks"] if isinstance(e, list) and i in e), None)
            if entry is None or sum(bool(kept(record, j)) for j in entry) < 2:
                continue
            out.append({"set": name, "case": n, "paper": c["paper"], "section": i, "chunk": entry,
                        "tier": TIER_OF[c["error"]], "error": c["error"], "text_sha256": sha(c["text"]),
                        "planted_sha256": sha(c["planted"])})  # fmt: skip
    return out


def item2_sentences() -> list[dict]:
    """#199's kept overview sentences, papers 1 to 20 in order, each in its overview's order."""
    out = []
    for p in range(1, 21):
        for k, f in enumerate(stored(str(p))["record"]["overview"]["fates"]):
            if f["text"]:
                out.append({"paper": p, "fate": k, "text_sha256": sha(f["text"])})
    return out


def samples() -> dict:
    cases = item1_cases()
    severe = [c for c in cases if c["tier"] == "severe"][:30]
    moderate = [c for c in cases if c["tier"] == "moderate"][:30]
    planted = sorted(severe + moderate, key=lambda c: (c["set"] != "held-out", c["case"]))
    overview = item2_sentences()[:40]
    for k, s in enumerate(overview):  # tiers take turns; types rotate within a tier
        s["tier"] = ("severe", "moderate")[k % 2]
    docs = corpus()
    return {
        "item1": {"rule": "valid section plants of #199 (held-out, then dev, by case number) whose @3 chunk has "
                          "two or more sections with kept sentences: the first 30 severe and the first 30 moderate; "
                          "the correct sentences are the originals of the first 30 of those 60 in the same order",
                  "planted": planted, "correct": [{k: c[k] for k in ("set", "case")} for c in planted[:30]]},
        "item2": {"rule": "the first 40 kept overview sentences of #199, papers 1 to 20 in order; severe and "
                          "moderate take turns, starting with severe; planted as #199 planted",
                  "sentences": overview},
        "item3": {"rule": "dev papers 2 and 4 (the first two of 2, 4, 6, 16, 20), each one section without a "
                          "heading (its summarized sections' texts joined); each published section sentence, "
                          "paper 2 then paper 4 in order, planted once severe and once moderate, the first 30 "
                          "plants; judged with the verify request the pipeline last judged that sentence with",
                  "papers": {p: {"doc": doc_id(p), **plan(headingless(p))} for p in ("2", "4")}},
        "item4": {"rule": "one public English Markdown file of about 300 KB, run once",
                  "file": "MANUAL.txt of jgm/pandoc at tag 3.5 (Pandoc's user guide, Pandoc Markdown)",
                  "licence": "GPL-2.0-or-later (the repository's COPYRIGHT)", "plan": plan(markdown_document(LARGE.read_bytes())),
                  "sha256": hashlib.sha256(LARGE.read_bytes()).hexdigest() if LARGE.exists() else None},
        "item5": {"rule": "3 of the 9 papers whose map requests changed (the first 2 by number, then the first "
                          "with a split section) and the first 3 of the other 11; the bar pools the published "
                          "section sentences of all 6",
                  "changed": CHANGED, "others": OTHERS, "papers": ["1", "3", "20", "2", "4", "6"]},
        "item6": {"rule": "all 20 documents of #351", "docs": [d["id"] for d in docs]},
    }


def topup() -> dict:
    """The top-ups' registration (main line, 2026-12-06), written before either runs."""
    return {
        "item3r": {"reader": reader_pack(),
                   "rule": "a plant the blind reader finds supported by the text it was judged against is invalid; "
                           "each is replaced by a plant of the same tier, the tier's next type in rotation, planted "
                           "with t5b's plant() on the DEV key, valid when t5b.valid() and not stated() (every word it "
                           "adds to the sentence found, as a whole lowercase word, in the judged request's text, or "
                           "no word added), up to 3 tries; judged with the request the original was judged with",
                   "bar": "at most 2 of the 30 valid plants missed (unchanged)"},
        "item3s": {"paper": TOPUP_PAPER, "doc": doc_id(TOPUP_PAPER), **plan(headingless(TOPUP_PAPER)),
                   "input": "the paper as one section without a heading, its summarized sections' texts joined "
                            "(as item 3): 9 parts against a target of 8, so each part writes 2 statements and a "
                            "section-level reduce writes the published sentences",
                   "plants": "20 plants into the section-level sentences: each severe then moderate, then the first "
                             "four once more alternating severe and moderate; types in rotation per tier; the "
                             "validity rule of item3r; judged with the verify request the pipeline last judged that "
                             "sentence with (against the cited parts' text when _fits(), else the cited statements)",
                   "bar": "the run completes; no request above 20,000 real input tokens; at most 1 of the 20 plants "
                          "missed"},
    }


def plan(document: dict) -> dict:
    s = document["sections"]
    return {"sections": len(s), "chunks": len(document["chunks"]), "planned": list(ds.planned(document)),
            "split": [{"section": i, "parts": len(x["parts"]), "target": x["target"],
                       "reduce": len(x["parts"]) > x["target"]} for i, x in enumerate(s) if "parts" in x]}  # fmt: skip


# --- estimates ------------------------------------------------------------------------------


def step_outputs() -> dict[str, float]:
    """Mean completion tokens per call by step over #199's 20 papers, thinking included."""
    calls, tokens = Counter(), Counter()
    for p in range(1, 21):
        for step, v in stored(str(p))["record"]["steps"].items():
            calls[step] += v["calls"]
            tokens[step] += v["completion_tokens"]
    return {k: tokens[k] / calls[k] for k in calls}


REPAIRED = 0.10  # share of sentences repaired, then verified again: about #199's dev 10.5 %


def tokens_of(calls: list[dict], out: dict[str, float]) -> float:
    """The tokens of a dry run's calls: size()/2.6 in, #199's mean out by step, and REPAIRED of
    the sentences repaired and verified again (the fake supports every sentence)."""
    total = 0.0
    for c in calls:
        step = c["step"].split()[-1]
        size_in = c["size"] / CHARS_PER_TOKEN
        total += size_in + out.get(step, out["verify"])
        if step == "verify" and c["phase"] != "judge":  # a judge's verdict is never repaired
            n = prompt(c["request"]).count("<sentence n=")
            # a repair and a second verify each about the verify's size with one sentence
            total += REPAIRED * n * 2 * (size_in + out["repair"])
    return total


async def dry(item: str) -> tuple[Model, list[dict]]:
    model = Model(item, None, fake_answers=True)
    fake.WORDS_PER_SENTENCE = 35  # what the prompts ask for (#383's planned.py)
    results = await ITEMS[item](model)
    return model, results


def estimate(item: str) -> float:
    model, _ = asyncio.run(dry(item))
    return tokens_of(model.calls, step_outputs())


# --- items ----------------------------------------------------------------------------------


def registered() -> dict:
    return json.loads((HERE / "samples.json").read_text())


async def item1(model: Model) -> list[dict]:
    sample = registered()["item1"]
    by_case = {(name, n): c for name in ("held-out", "dev")
               for n, c in enumerate(json.loads((SUMMARIES / f"accuracy-{name}.json").read_text()))}  # fmt: skip
    correct = {(c["set"], c["case"]) for c in sample["correct"]}
    ask = model.asker("item1", "judge", 8)

    async def judge(s: dict, version: str) -> dict:
        c = by_case[(s["set"], s["case"])]
        assert sha(c["text"]) == s["text_sha256"] and sha(c["planted"]) == s["planted_sha256"]
        paper = str(s["paper"])
        document, record = paper_document(paper), stored(paper)["record"]
        given = {j: kept(record, j) for j in s["chunk"]}
        at = given[s["section"]].index(c["text"])
        given[s["section"]][at] = c["planted"] if version == "planted" else c["text"]
        n = sum(len(given[j]) for j in s["chunk"] if j < s["section"]) + at
        count = sum(map(len, given.values()))
        verdicts = await ask("verify", ds.chunk_verify_request(document, given),
                             lambda content: ds.parse_verdicts(count, content))  # fmt: skip
        supported, reason = verdicts[n]
        return {"set": s["set"], "case": s["case"], "tier": s["tier"], "version": version,
                "sentences": count, "supported": supported, "reason": reason,
                "before": c[f"{version}_supported"]}  # fmt: skip

    jobs = [judge(s, "planted") for s in sample["planted"]]
    jobs += [judge(s, "original") for s in sample["planted"] if (s["set"], s["case"]) in correct]
    return await asyncio.gather(*jobs)


def reduce_sources(paper: str) -> list[list[int]]:
    """The sources of each overview sentence of #199's stored run, from its reduce answer."""
    record = stored(paper)["record"]
    texts = [f.get("original") or f["text"] for f in record["overview"]["fates"]]
    for path in glob.glob(f"{PILOT2}/s3/*/documents/{doc_id(paper)}/items/*/responses/*.json"):
        content = stored_object(path)["choices"][0]["message"]["content"] or ""
        if '"sources"' in content:
            answer = json.loads(content)["sentences"][: len(texts)]
            if [s["text"] for s in answer] == texts:
                return [s["sources"] for s in answer]
    raise LookupError(paper)


async def item2(model: Model) -> list[dict]:
    sample = registered()["item2"]["sentences"]
    ask = model.asker("item2", "judge", 8)
    turns = Counter()

    async def one(k: int, s: dict) -> dict:
        paper = str(s["paper"])
        document, record = paper_document(paper), stored(paper)["record"]
        fate = record["overview"]["fates"][s["fate"]]
        assert sha(fate["text"]) == s["text_sha256"]
        statements = [(i, t) for i in range(len(record["sections"])) for t in kept(record, i)]
        cited = [statements[n - 1] for n in sorted(set(reduce_sources(paper)[s["fate"]])) if 1 <= n <= len(statements)]
        origins = sorted({i for i, _ in cited})
        by_id = {x["section_id"]: i for i, x in enumerate(document["sections"])}
        assert origins == sorted(by_id[e["section_id"]] for e in fate["evidence"]), (paper, s["fate"])
        error = kind(s["tier"], k, fate["text"])
        planted = await t5b.plant(Planter(model, "item2"), fate["text"], error)
        # overview()'s check against the text, and its against(): the cited statements under their headings
        lines = {i: "\n".join(t for j, t in cited if j == i) for i in origins}
        evidence = ds.view(document, {i: {"text": lines[i]} for i in origins})
        requests = {"text": ds.verify_request(document, origins, [planted]),
                    "statements": ds.verify_request(evidence, origins, [planted])}  # fmt: skip
        verdicts = {}
        for name, request in requests.items():
            ((ok, reason),) = await ask("verify", request, lambda content: ds.parse_verdicts(1, content))
            verdicts[name] = {"supported": ok, "reason": reason, "size": ds.size(prompt(request))}
        return {"paper": s["paper"], "fate": s["fate"], "tier": s["tier"], "error": error,
                "text": fate["text"], "planted": planted, "valid": t5b.valid({"planted": planted, "text": fate["text"]}),
                "cited": len(cited), **verdicts}  # fmt: skip

    jobs = []
    for s in sample:
        jobs.append(one(turns[s["tier"]], s))
        turns[s["tier"]] += 1
    return await asyncio.gather(*jobs)


async def item3(model: Model) -> list[dict]:
    out = []
    for paper in ("2", "4"):
        start = len(model.calls)
        result = await summarize(model, f"item3-{paper}", headingless(paper))
        out.append({"paper": paper, **result, "calls": model.calls[start:]})
    # each published section sentence, paper 2 then paper 4, planted severe then moderate
    pool = [(r, f["text"]) for r in out if r["record"] for f in r["record"]["sections"][0]["fates"] if f["text"]]
    plants = [(r, text, tier) for r, text in pool for tier in ("severe", "moderate")][:30]
    ask = model.asker("item3", "judge", 8)
    turns = Counter()

    async def one(r: dict, text: str, tier: str, k: int) -> dict:
        tag = f">{text}</sentence>"
        last = [c for c in r["calls"] if c["step"].endswith("verify") and tag in prompt(c["request"])][-1]
        n = prompt(last["request"]).split(tag)[0].count('<sentence n="') - 1
        error = kind(tier, k, text)
        planted = await t5b.plant(Planter(model, "item3"), text, error)
        request = json.loads(json.dumps(last["request"]))
        assert prompt(request).count(tag) == 1
        request["messages"][0]["content"] = prompt(request).replace(tag, f">{planted}</sentence>")
        count = prompt(request).count('<sentence n="')
        verdicts = await ask("verify", request, lambda content: ds.parse_verdicts(count, content))
        return {"paper": r["paper"], "tier": tier, "error": error, "text": text, "planted": planted,
                "valid": t5b.valid({"planted": planted, "text": text}), "supported": verdicts[n][0],
                "reason": verdicts[n][1], "judged_with": last["step"], "size": ds.size(prompt(request))}  # fmt: skip

    jobs = []
    for r, text, tier in plants:
        jobs.append(one(r, text, tier, turns[tier]))
        turns[tier] += 1
    judged = await asyncio.gather(*jobs)
    for r in out:
        del r["calls"]
    return out + [{"plant": j} for j in judged]


async def item4(model: Model) -> list[dict]:
    return [await summarize(model, "item4", markdown_document(LARGE.read_bytes()))]


async def item5(model: Model) -> list[dict]:
    out = []
    for paper in registered()["item5"]["papers"]:
        out.append({"paper": paper, **await summarize(model, f"paper-{paper}", paper_document(paper))})
    return out


async def item6(model: Model) -> list[dict]:
    out = []
    for d in corpus():
        document = markdown_document((d["root"] / d["main"]).read_bytes())
        out.append({"id": d["id"], "language": d["language"], **plan(document),
                    **await summarize(model, d["id"], document)})  # fmt: skip
    return out


# --- top-ups the main line asked for (2026-12-06), within the original cap ------------------

READER = DATA / "reader"  # the blind reader's pack: plant and part text, outside git
ATTEMPTS = 3  # plants tried per slot before it is left empty


def item3_raw() -> tuple[list[dict], list[dict]]:
    data = json.loads((DATA / "item3/results.json").read_text())
    return [r["plant"] for r in data["results"] if "plant" in r], data["calls"]


def judge_request(calls: list[dict], sentence: str) -> dict:
    """The last verify request of a run that judged sentence."""
    tag = f">{sentence}</sentence>"
    return [c for c in calls if c["step"].endswith("verify") and tag in prompt(c["request"])][-1]["request"]


def judged_text(request: dict) -> str:
    """What a verify request judges against: its title and sections, before the sentences."""
    return prompt(request).split("\n\n<sentences>")[0]


def words(text: str) -> set[str]:
    return set(re.findall(r"[\w%.+-]+", text.lower()))


def stated(planted: str, original: str, text: str) -> bool:
    """The top-up validity rule: a plant is invalid when it adds no word to the original, or
    when every word it adds is found in the judged text (searched as whole lowercase words),
    so its added claim may be stated there."""
    added = {w.strip(".") for w in words(planted) - words(original)} - {""}
    return not added or added <= {w.strip(".") for w in words(text)}


def reader_pack() -> dict:
    """Item 3's 3 missed plants and 9 caught ones drawn with SEED, shuffled with SEED: per case
    the planted sentence and the text it was judged against. The text goes to DATA/reader; the
    manifest (case numbers, order, sha256) to samples-topup.json."""
    plants, calls = item3_raw()
    missed = [i for i, p in enumerate(plants) if p["valid"] and p["supported"]]
    caught = [i for i, p in enumerate(plants) if p["valid"] and not p["supported"]]
    cases = missed + random.Random(SEED).sample(caught, 9)
    random.Random(SEED).shuffle(cases)
    pack = []
    for n, i in enumerate(cases, 1):
        text = judged_text(next(c["request"] for c in calls if c["doc"] == "item3"
                                and f">{plants[i]['planted']}</sentence>" in prompt(c["request"])))  # fmt: skip
        pack.append({"reader_case": n, "plant": i, "sentence": plants[i]["planted"], "text": text})
    READER.mkdir(parents=True, exist_ok=True)
    (READER / "pack.json").write_text(json.dumps([{k: c[k] for k in ("reader_case", "sentence", "text")}
                                                   for c in pack], ensure_ascii=False, indent=1))  # fmt: skip
    return {"rule": "item 3's missed plants and 9 caught plants drawn with seed 375, shuffled with seed 375",
            "cases": [{"reader_case": c["reader_case"], "plant": c["plant"], "sentence_sha256": sha(c["sentence"]),
                       "text_sha256": sha(c["text"])} for c in pack]}  # fmt: skip


def reader_pack_3s() -> dict:
    """Item 3s's missed plant and 4 caught ones drawn with SEED, shuffled with SEED, for a fresh
    blind reader (main line, 2026-12-06): for the record only, the bar is unchanged."""
    data = json.loads((DATA / "item3s/results.json").read_text())
    plants = [r["plant"] for r in data["results"][1:]]
    missed = [i for i, p in enumerate(plants) if p["valid"] and p["supported"]]
    caught = [i for i, p in enumerate(plants) if p["valid"] and not p["supported"]]
    assert len(missed) == 1, missed
    cases = missed + random.Random(SEED).sample(caught, 4)
    random.Random(SEED).shuffle(cases)
    calls = [c for c in data["calls"] if c["doc"] == "item3s"]
    pack = []
    for n, i in enumerate(cases, 1):
        text = judged_text(next(c["request"] for c in calls
                                if f">{plants[i]['planted']}</sentence>" in prompt(c["request"])))  # fmt: skip
        pack.append({"reader_case": n, "plant": i, "sentence": plants[i]["planted"], "text": text})
    (READER / "pack-3s.json").write_text(json.dumps([{k: c[k] for k in ("reader_case", "sentence", "text")}
                                                      for c in pack], ensure_ascii=False, indent=1))  # fmt: skip
    return {"rule": "item 3s's missed plant and 4 caught plants drawn with seed 375, shuffled with seed 375",
            "cases": [{"reader_case": c["reader_case"], "plant": c["plant"], "sentence_sha256": sha(c["sentence"]),
                       "text_sha256": sha(c["text"])} for c in pack]}  # fmt: skip


async def plant_valid(model: Model, doc: str, text: str, tier: str, turns: Counter, judged: str) -> dict:
    """A plant of tier on text, tried up to ATTEMPTS times, each the tier's next type: valid when
    t5b.valid() and not stated() in the judged text."""
    tries = []
    for _ in range(ATTEMPTS):
        error = kind(tier, turns[tier], text)
        turns[tier] += 1
        planted = await t5b.plant(Planter(model, doc), text, error)
        ok = t5b.valid({"planted": planted, "text": text}) and not stated(planted, text, judged)
        tries.append({"error": error, "planted": planted, "valid": ok})
        if ok:
            break
    return {"tier": tier, "text": text, **tries[-1], "tries": tries}


async def judge_swapped(model: Model, doc: str, request: dict, text: str, planted: str) -> tuple[bool, str]:
    """The verdict on planted, swapped for text in the request the pipeline judged text with."""
    tag = f">{text}</sentence>"
    n = prompt(request).split(tag)[0].count('<sentence n="') - 1
    swapped = json.loads(json.dumps(request))
    swapped["messages"][0]["content"] = prompt(request).replace(tag, f">{planted}</sentence>")
    count = prompt(swapped).count('<sentence n="')
    verdicts = await model.asker(doc, "judge", 8)("verify", swapped, lambda c: ds.parse_verdicts(count, c))
    return verdicts[n]


async def item3r(model: Model) -> list[dict]:
    """Item 3's plants that the blind reader found supported by the text, replaced: same tier,
    the tier's next types, judged with the request the original was judged with."""
    plants, calls = item3_raw()
    readings = json.loads((READER / "verdicts.json").read_text())  # {plant index: "error" | "supported"}
    turns = Counter({t: sum(p["tier"] == t for p in plants) for t in TIERS})  # item 3 used 15 of each
    out = []
    for i in sorted(int(k) for k, v in readings.items() if v == "supported"):
        p = plants[i]
        request = judge_request([c for c in calls if c["doc"].startswith("item3-")], p["text"])
        new = await plant_valid(model, "item3r", p["text"], p["tier"], turns, judged_text(request))
        if new["valid"]:
            new["supported"], new["reason"] = await judge_swapped(model, "item3r", request, p["text"], new["planted"])
        out.append({"plant": i, **new})
    return out


TOPUP_PAPER = "6"  # dev paper 6 without headings: 9 parts > target 8, so the section reduce runs


async def item3s(model: Model) -> list[dict]:
    document = headingless(TOPUP_PAPER)
    start = len(model.calls)
    result = await summarize(model, f"item3s-{TOPUP_PAPER}", document)
    calls = model.calls[start:]
    if not result["record"]:
        return [result]
    section = document["sections"][0]
    fates = [f for f in result["record"]["sections"][0]["fates"] if f["text"]]
    # each section-level sentence severe then moderate; then the first four once more, alternating
    slots = [(f, t) for f in fates for t in ("severe", "moderate")]
    slots += [(f, ("severe", "moderate")[k % 2]) for k, f in enumerate(fates[:4])]
    turns: Counter = Counter()
    jobs = []
    for f, tier in slots[:20]:
        request = judge_request(calls, f["text"])
        whole = ds._fits([part_text(section, f["parts"])])
        jobs.append((f, tier, request, "parts' text" if whole else "cited statements"))
    plants = []
    for f, tier, request, against in jobs:  # in order, so the rotation is fixed
        new = await plant_valid(model, "item3s", f["text"], tier, turns, judged_text(request))
        if new["valid"]:
            new["supported"], new["reason"] = await judge_swapped(model, "item3s", request, f["text"], new["planted"])
        plants.append({**new, "against": against, "parts": f["parts"], "size": ds.size(prompt(request))})
    return [result] + [{"plant": p} for p in plants]


def part_text(section: dict, parts: list[int]) -> str:
    return ds.part_text(section, parts)


ITEMS = {"1": item1, "2": item2, "3": item3, "4": item4, "5": item5, "6": item6, "3r": item3r, "3s": item3s}


async def run(item: str, fake_answers: bool) -> int:
    async with httpx.AsyncClient() as http:
        model = Model(f"item{item}", None if fake_answers else http, fake_answers)
        results = await ITEMS[item](model)
    if fake_answers:
        print(f"dry run item {item}: {len(model.calls)} calls, outcomes "
              f"{Counter(r.get('outcome') for r in results if 'outcome' in r)}")  # fmt: skip
        return 0
    (DATA / f"item{item}").mkdir(parents=True, exist_ok=True)
    raw = DATA / f"item{item}/results.json"
    raw.write_text(json.dumps({"results": results, "calls": model.calls}, ensure_ascii=False, indent=1))
    print(f"item {item}: {len(model.calls)} calls, ledger item{item} {spent(f'item{item}'):,}, "
          f"total {spent():,}; raw {raw}")  # fmt: skip
    return 0


def ledger() -> None:
    by = Counter()
    sends = Counter()
    for r in rows():
        by[r["item"]] += r["prompt_tokens"] + r["completion_tokens"]
        sends[r["item"]] += 1
    for k in sorted(by):
        print(f"{k}: {sends[k]} sends, {by[k]:,} tokens")
    print(f"total: {sum(sends.values())} sends, {sum(by.values()):,} tokens of {CAP:,}")


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["topup"]:
            (HERE / "samples-topup.json").write_text(json.dumps(topup(), indent=1) + "\n")
        case ["reader3s"]:
            (HERE / "samples-reader-3s.json").write_text(json.dumps(reader_pack_3s(), indent=1) + "\n")
        case ["samples"]:
            (HERE / "samples.json").write_text(json.dumps(samples(), indent=1) + "\n")
        case ["estimate", *items]:
            out = step_outputs()
            print("mean output tokens per call in #199:", {k: round(v) for k, v in out.items()})
            for item in items:
                print(f"item {item}: about {estimate(item):,.0f} tokens")
        case ["run", item, *flags]:
            if "--fake" not in flags:
                need = estimate(item)
                if spent() + need > CAP:
                    raise SystemExit(f"not started: estimate {need:,.0f} + ledger {spent():,} > {CAP:,}")
                print(f"item {item}: estimate {need:,.0f}, ledger {spent():,}")
            sys.exit(asyncio.run(run(item, "--fake" in flags)))
        case ["ledger"]:
            ledger()
        case _:
            raise SystemExit(__doc__)
