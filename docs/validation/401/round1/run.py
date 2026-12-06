"""#401: the overview's reduce prompt, #383's (old) against this ticket's (new), on the DEV model.

    set -a; . ~/.config/kp-dev/anthropic.env; set +a           # every command that sends
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py select
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py estimate
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py gate
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py control
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py iterate LABEL
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py final
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py unseen
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py score
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py ledger

select    screens the unseen candidates by the plan's rule and writes samples.json here
estimate  the spend per budget line from request sizes, written to estimate.json here
gate      the old prompt replayed on #375 item 5's papers against a copy of #375's answer cache:
          every answer must come from the cache (no budget line, so a send is refused) and the
          overview fates must equal the stored ones
control   the stored kind-or-purpose opening sentences of #352 judged again, unchanged, with the
          production verify request
iterate   the new prompt (the working tree's) on the development subset, SAMPLES draws each
final     the new prompt once on the 23 replayed documents; refuses to run twice
unseen    the whole summary (new prompt) on the unseen documents, then the old prompt's overview
          on the same statements
score     evidence.json here: per document and prompt, the opening sentence's fate and the counts

A replay is the production overview() on a stored record: each section's stored fates stand in
for its chunk results, so the statements are those the stored reduce request was given (#352's
17 documents: every rebuilt request has the ledger's size; #375's 6 papers: every rebuilt request
is byte-identical) and no map step is sent. The prompt under test is put in place of
reduce_request(): "old" is #383's, kept here verbatim; "new" is the method's own.

Sends go through #352's meter (ledger, cap, 1.5 x per budget line) on a port of its own, with this
ticket's ledger (DATA/ledger.jsonl), cap and budget lines (estimate.json), and #375's retry chain
and answer cache, kept per phase (DATA/cache/PHASE), so a rerun of a crashed phase spends only what
it did not get before and the final run never reuses a development answer. Raw outputs stay in
DATA, outside git; files here carry ids, counts and hashes.
"""

import asyncio
import hashlib
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
DATA = Path.home() / "kp-data/401"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r352 = _load("run352", REPO / "docs/validation/352/run.py")
r375 = _load("run375", REPO / "docs/validation/375/run.py")

from kp_canonicalization.methods import document_summary as ds  # noqa: E402

CAP_USD = 3.0  # the main line's cap for this ticket, every send included
LEDGER = DATA / "ledger.jsonl"
METER_PORT = 8401
r352.DATA, r352.LEDGER, r352.CAP_USD = DATA, LEDGER, CAP_USD
r352.METER_PORT, r352.METER = METER_PORT, f"http://127.0.0.1:{METER_PORT}"
r352.rows = lambda path=LEDGER: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []  # noqa: E731  (its default is bound at definition)
r375.BASE, r375.LEDGER, r375.CAP = r352.METER, DATA / "sends.jsonl", 10**12  # the meter caps
ESTIMATE = HERE / "estimate.json"
SAMPLES = HERE / "samples.json"
STORE352 = Path.home() / "kp-data/352/dev"
STORE375 = Path.home() / "kp-data/375"
CANDIDATES_DIR = DATA / "unseen-candidates"

MARKDOWN = ["p01-ds-workflow-instance", "p02-ds-monitor", "p03-apisix-dashboard", "p04-apisix-zipkin",
            "p05-argocd-getting-started", "p06-argocd-sync-waves", "p07-harbor-gc", "p08-harbor-log-rotation",
            "p09-k8s-logging-zh", "p10-k8s-dashboard-zh", "s01-etch-daily-check", "s02-cvd-recipe-change",
            "s03-wafer-defect-review", "s04-litho-cd-spc", "s05-tool-alarm-runbook", "s06-lot-hold-release",
            "s07-fab-it-oncall"]  # fmt: skip  (#352's documents with an overview)
PAPERS = ["1", "3", "20", "2", "4", "6"]  # #375 item 5
# the development subset: the five rewritten openings, two titles that name their kind, one paper
DEV = ["p01-ds-workflow-instance", "p04-apisix-zipkin", "p07-harbor-gc", "p10-k8s-dashboard-zh",
       "p09-k8s-logging-zh", "s01-etch-daily-check", "s05-tool-alarm-runbook", "paper-2"]  # fmt: skip
SAMPLES_PER_DEV_DOC = 2  # Markdown pages; the paper once
ITERATIONS = 3  # the most the iterate line is budgeted for; it also stops at its budget
KIND_OR_PURPOSE = ["p01-ds-workflow-instance", "p04-apisix-zipkin", "p07-harbor-gc", "p10-k8s-dashboard-zh"]

# the unseen candidates, in the plan's order: public pages of projects outside #351's corpus
CANDIDATES = [
    ("e1-distribution-gc", "en", "distribution/distribution", "d69a59d7fcc8f587da7d8a6500c9d0d68d684f07",
     "docs/content/about/garbage-collection.md", "Apache-2.0"),
    ("e2-distribution-mirror", "en", "distribution/distribution", "d69a59d7fcc8f587da7d8a6500c9d0d68d684f07",
     "docs/content/recipes/mirror.md", "Apache-2.0"),
    ("e3-prometheus-federation", "en", "prometheus/prometheus", "683552c05eb17c9838b1bdd7b2cd9adfe31ee9d3",
     "docs/federation.md", "Apache-2.0"),
    ("e4-prometheus-installation", "en", "prometheus/prometheus", "683552c05eb17c9838b1bdd7b2cd9adfe31ee9d3",
     "docs/installation.md", "Apache-2.0"),
    ("e5-prometheus-http-sd", "en", "prometheus/prometheus", "683552c05eb17c9838b1bdd7b2cd9adfe31ee9d3",
     "docs/http_sd.md", "Apache-2.0"),
    ("e6-distribution-systemd", "en", "distribution/distribution", "d69a59d7fcc8f587da7d8a6500c9d0d68d684f07",
     "docs/content/recipes/systemd.md", "Apache-2.0"),
    ("z1-seatunnel-edge-ops", "zh-Hans", "apache/seatunnel", "236864e20143f274fadde38d3a5b3f4d0ba3525f",
     "docs/zh/edge-agent/operations.md", "Apache-2.0"),
    ("z2-seatunnel-local-mode", "zh-Hans", "apache/seatunnel", "236864e20143f274fadde38d3a5b3f4d0ba3525f",
     "docs/zh/engines/zeta/local-mode-deployment.md", "Apache-2.0"),
    ("z3-shardingsphere-proxy-bin", "zh-Hans", "apache/shardingsphere", "d4c6b79c090ca700ad9e9945a82bef43760178f0",
     "docs/document/content/user-manual/shardingsphere-proxy/startup/bin.cn.md", "Apache-2.0"),
    ("z4-shardingsphere-proxy-docker", "zh-Hans", "apache/shardingsphere", "d4c6b79c090ca700ad9e9945a82bef43760178f0",
     "docs/document/content/user-manual/shardingsphere-proxy/startup/docker.cn.md", "Apache-2.0"),
    ("z5-shardingsphere-agent-docker", "zh-Hans", "apache/shardingsphere", "d4c6b79c090ca700ad9e9945a82bef43760178f0",
     "docs/document/content/user-manual/shardingsphere-agent/usage/docker/_index.cn.md", "Apache-2.0"),
    ("z6-seatunnel-zeta-deployment", "zh-Hans", "apache/seatunnel", "236864e20143f274fadde38d3a5b3f4d0ba3525f",
     "docs/zh/engines/zeta/deployment.md", "Apache-2.0"),
]  # fmt: skip
PER_LANGUAGE = 4
# a page that names its own kind or refers to itself is not a candidate (screened on the parsed
# title, headings and section text)
SELF_KIND = {
    "en": re.compile(r"\b(guide|tutorial|manual|handbook|walkthrough|this (page|document|article|section|doc))\b", re.I),
    "zh-Hans": re.compile(r"(本文|本篇|本页|指南|教程|手册|文档)"),
}  # fmt: skip
# the standalone check's controls: a near neighbour's reader answer, judged against this document
CONTROL = {"p01-ds-workflow-instance": "p02-ds-monitor", "p02-ds-monitor": "p01-ds-workflow-instance",
           "p03-apisix-dashboard": "p04-apisix-zipkin", "p04-apisix-zipkin": "p03-apisix-dashboard",
           "p05-argocd-getting-started": "p06-argocd-sync-waves", "p06-argocd-sync-waves": "p05-argocd-getting-started",
           "p07-harbor-gc": "p08-harbor-log-rotation", "p08-harbor-log-rotation": "p07-harbor-gc",
           "p09-k8s-logging-zh": "p10-k8s-dashboard-zh", "p10-k8s-dashboard-zh": "p09-k8s-logging-zh",
           **{f"s0{k}": f"s0{k % 7 + 1}" for k in range(1, 8)},
           "paper-1": "paper-3", "paper-3": "paper-20", "paper-20": "paper-2", "paper-2": "paper-4",
           "paper-4": "paper-6", "paper-6": "paper-1",
           "e2-distribution-mirror": "e4-prometheus-installation", "e4-prometheus-installation": "e2-distribution-mirror",
           "e3-prometheus-federation": "e5-prometheus-http-sd", "e5-prometheus-http-sd": "e3-prometheus-federation",
           "z1-seatunnel-edge-ops": "z6-seatunnel-zeta-deployment", "z6-seatunnel-zeta-deployment": "z1-seatunnel-edge-ops",
           "z2-seatunnel-local-mode": "z5-shardingsphere-agent-docker", "z5-shardingsphere-agent-docker": "z2-seatunnel-local-mode"}  # fmt: skip
OUTPUT = r352.OUTPUT  # mean output tokens per step (#353)


def old_reduce_request(document: dict[str, Any], statements: list[tuple[int, str]], target: int):
    """#383's reduce request, verbatim (the prompt this ticket replaces)."""
    sections = document["sections"]
    listing = "\n".join(
        f"[{n}] ({sections[i]['heading']}) {text}" for n, (i, text) in enumerate(statements, 1)
    )
    prompt = (
        f"<document_title>{document['title']}</document_title>\n<statements>\n{listing}\n"
        f"</statements>\n\nWrite an overview of this document in at most {target} sentences, in "
        "the language of the statements, for a reader who has not seen it. First judge from the "
        "statements what kind of document it is, then write what a reader of that kind of "
        "document needs: what it is, what it covers, and its key rules, steps, findings or "
        "figures. Keep each sentence to about 35 words. Each sentence must stand alone (no "
        "pronoun or 'this' that points to an earlier sentence), so that the sentences read in "
        "order as one paragraph and still read well when one is left out. Use only information "
        "in the statements above. For each sentence, list in sources the numbers of the "
        "statements it draws on."
    )
    return ds._request(prompt, ds.REDUCE)


NEW_REDUCE = ds.reduce_request
ARMS = {"old": old_reduce_request, "new": NEW_REDUCE}


def prompt_label() -> str:
    """The new prompt's identity: the sha256 of its request without statements, first 12. Refuses
    when it is still the old prompt."""
    empty = NEW_REDUCE({"title": "", "sections": []}, [], 5)
    if empty == old_reduce_request({"title": "", "sections": []}, [], 5):
        raise SystemExit("the method's reduce_request() is still the old prompt")
    return hashlib.sha256(json.dumps(empty, sort_keys=True).encode()).hexdigest()[:12]


# --- the stored documents -------------------------------------------------------------------


def stored_md(doc: str) -> tuple[dict, dict]:
    """(sections document, record) of #352's summary item of doc."""
    (path,) = (STORE352 / doc).glob("objects/documents/*/items/*/record.json")
    return json.loads((path.parent / "sections.json").read_text()), json.loads(path.read_text())


def item5() -> dict[str, dict]:
    data = json.loads((STORE375 / "item5/results.json").read_text())
    return {f"paper-{r['paper']}": r for r in data["results"]}


def stored(doc: str) -> tuple[dict, dict]:
    if doc.startswith("paper-"):
        return r375.paper_document(doc.removeprefix("paper-")), item5()[doc]["record"]
    return stored_md(doc)


def unseen_document(doc: str) -> dict:
    return r375.markdown_document((CANDIDATES_DIR / f"{doc}.md").read_bytes())


def statements_of(record: dict) -> list[tuple[int, str]]:
    return [(i, f["text"]) for i, s in enumerate(record["sections"]) for f in s["fates"] if f["text"]]


# --- the runs -------------------------------------------------------------------------------


async def replay(model, doc: str, document: dict, record: dict, arm: str) -> dict:
    """overview() of the stored record with arm's prompt in place of reduce_request()."""
    chunks = [{"sections": [{"index": i, "fates": s["fates"]} for i, s in enumerate(record["sections"])]}]
    ds.reduce_request = ARMS[arm]
    try:
        output, out_record = await ds.overview(document, chunks, model.asker(doc, "overview", 4))
    finally:
        ds.reduce_request = NEW_REDUCE
    return {"doc": doc, "arm": arm, "outcome": output.outcome, "content": output.content,
            "record": out_record}  # fmt: skip


def save(phase: str, name: str, result: dict, model, start: int = 0) -> None:
    """result and the model's calls for it (from start on) under DATA/phase/name.json."""
    path = DATA / phase / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    calls = [c for c in model.calls[start:] if c["doc"] == result["doc"]]
    path.write_text(json.dumps({**result, "calls": calls}, ensure_ascii=False, indent=1))


def metered(phase: str, budgets: dict[str, float]):
    """The meter serving, set for phase, and a Model whose cache is the phase's own."""
    r352.Meter.fake, r352.Meter.phase = False, phase
    r352.Meter.budgets = budgets
    r352.check_key()
    r375.CACHE = DATA / "cache" / phase
    return r352.serve_meter()


def budgets() -> dict[str, float]:
    return json.loads(ESTIMATE.read_text())["budget_usd"]


async def run_replays(phase: str, jobs: list[tuple[str, str, str]], budget: dict[str, float]) -> None:
    """jobs [(doc, arm, name)], one document at a time (the meter's doc is global)."""
    server = metered(phase, budget)
    try:
        async with httpx.AsyncClient() as http:
            model = r375.Model(phase, http)
            for doc, arm, name in jobs:
                if reason := r352.stop_reason():
                    raise SystemExit(f"stop before {name}: {reason}")
                r352.Meter.doc = doc
                document, record = stored(doc)
                start = len(model.calls)
                result = await replay(model, doc, document, record, arm)
                save(phase, name, result, model, start)
                print(json.dumps({"name": name, "opening": fate_of(result["record"])["opening"],
                                  "usd": r352.spent_usd()}, ensure_ascii=False), flush=True)  # fmt: skip
    finally:
        server.shutdown()


def gate() -> int:
    """The old prompt on the papers from a copy of #375's cache: no send, the stored fates."""
    cache = DATA / "cache/gate"
    if not cache.exists():
        shutil.copytree(STORE375 / "cache", cache)
    asyncio.run(run_replays("gate", [(f"paper-{p}", "old", f"paper-{p}") for p in PAPERS], {}))
    same = {}
    for p in PAPERS:
        got = json.loads((DATA / f"gate/paper-{p}.json").read_text())["record"]["overview"]
        same[p] = got == item5()[f"paper-{p}"]["record"]["overview"]
    sends = [r for r in r352.rows() if r["phase"] == "gate"]
    out = {"identical_overview": same, "sends": len(sends), "pass": all(same.values()) and not sends}
    (HERE / "evidence-gate.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out))
    return 0 if out["pass"] else 1


async def _control() -> list[dict]:
    """Each stored kind-or-purpose opening judged again as the pipeline judged it."""
    server = metered("control", budgets())
    out = []
    try:
        async with httpx.AsyncClient() as http:
            model = r375.Model("control", http)
            for doc in KIND_OR_PURPOSE:
                r352.Meter.doc = doc
                document, record = stored(doc)
                fate = record["overview"]["fates"][0]
                origins = [i for i, s in enumerate(document["sections"])
                           if {"section_id": s["section_id"]} in fate["evidence"]]  # fmt: skip
                assert "original" in fate and ds._fits([document["sections"][i]["text"] for i in origins])
                (result,) = await ds.checked(document, origins, [fate["original"]], model.asker(doc, "overview"))
                out.append({"doc": doc, "flagged": "original" in result or result["text"] is None,
                            "result": result})  # fmt: skip
    finally:
        server.shutdown()
    return out


def control() -> int:
    results = asyncio.run(_control())
    (DATA / "control.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
    out = {"flagged": {r["doc"]: r["flagged"] for r in results}, "pass": all(r["flagged"] for r in results)}
    (HERE / "evidence-control.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out))
    return 0


def iterate(label: str) -> int:
    on_line = sum(r["usd"] for r in r352.rows() if r["line"] == "iterate")
    if on_line + budgets()["iterate"] / ITERATIONS > budgets()["iterate"]:
        raise SystemExit(f"not started: the iterate line is at US${on_line:.4f} of its budget")
    room("final", "unseen", extra=budgets()["iterate"] / ITERATIONS)
    prompt_label()
    jobs = []
    for doc in DEV:
        for k in range(1 if doc.startswith("paper-") else SAMPLES_PER_DEV_DOC):
            jobs.append((doc, "new", f"{label}/{doc}-{k}"))
    asyncio.run(run_replays("iterate", jobs, budgets()))
    print(json.dumps({"label": label, "prompt": prompt_label()}))
    return 0


def room(*lines: str, extra: float = 0.0) -> None:
    """Refuse to start unless the cap leaves the estimates of lines, plus extra."""
    need = extra + sum(budgets()[line] for line in lines)
    if r352.spent_usd() + need > CAP_USD:
        raise SystemExit(f"not started: ledger US${r352.spent_usd()} + estimate US${need:.4f} > cap")


def final() -> int:
    if (DATA / "final").exists():
        raise SystemExit("the final run exists: it runs once")
    room("final", "unseen")
    prompt_label()
    docs = MARKDOWN + [f"paper-{p}" for p in PAPERS]
    asyncio.run(run_replays("final", [(d, "new", d) for d in docs], budgets()))
    (DATA / "final/prompt.txt").write_text(prompt_label())
    return 0


async def _unseen(chosen: list[str]) -> None:
    server = metered("unseen", budgets())
    try:
        async with httpx.AsyncClient() as http:
            model = r375.Model("unseen", http)
            for doc in chosen:
                if reason := r352.stop_reason():
                    raise SystemExit(f"stop before {doc}: {reason}")
                r352.Meter.doc = doc
                document = unseen_document(doc)
                start = len(model.calls)
                new = await r375.summarize(model, doc, document)
                save("unseen", f"new/{doc}", {**new, "arm": "new"}, model, start)
                start = len(model.calls)
                old = await replay(model, doc, document, new["record"], "old")
                save("unseen", f"old/{doc}", old, model, start)
                print(json.dumps({"doc": doc, "new": fate_of(new["record"])["opening"],
                                  "old": fate_of(old["record"])["opening"], "usd": r352.spent_usd()}))  # fmt: skip
    finally:
        server.shutdown()


def unseen() -> int:
    if (DATA / "unseen").exists():
        raise SystemExit("the unseen run exists: it runs once")
    prompt_label()
    asyncio.run(_unseen(json.loads(SAMPLES.read_text())["unseen"]["chosen"]))
    (DATA / "unseen/prompt.txt").write_text(prompt_label())
    return 0


# --- selection and estimate -----------------------------------------------------------------


def screened(doc: str, language: str) -> dict:
    document = unseen_document(doc)
    text = "\n".join([document["title"], *(s["heading"] + "\n" + s["text"] for s in document["sections"])])
    hits = sorted({m.group(0).lower() for m in SELF_KIND[language].finditer(text)})
    statements = sum(s["target"] for s in document["sections"])
    return {"self_kind_words": hits, "statements": statements, "chars": len(text),
            "sha256": hashlib.sha256((CANDIDATES_DIR / f"{doc}.md").read_bytes()).hexdigest()}  # fmt: skip


def select() -> int:
    candidates, chosen, taken = [], [], {"en": 0, "zh-Hans": 0}
    for doc, language, repo, commit, path, licence in CANDIDATES:
        s = screened(doc, language)
        ok = not s["self_kind_words"] and s["statements"] > 0 and taken[language] < PER_LANGUAGE
        taken[language] += ok
        chosen += [doc] if ok else []
        candidates.append({"id": doc, "language": language, "licence": licence,
                           "source": f"https://github.com/{repo}/blob/{commit}/{path}", **s, "chosen": ok})  # fmt: skip
    rule = ("public Markdown pages of projects outside #351's corpus, in the listed order; a page is taken when "
            "its parsed title, headings and section text contain none of the self-kind words "
            f"({SELF_KIND['en'].pattern} for English, {SELF_KIND['zh-Hans'].pattern} for Chinese) and it has at "
            f"least one section sentence to write; the first {PER_LANGUAGE} per language")  # fmt: skip
    out = {"development_subset": DEV, "samples_per_dev_doc": SAMPLES_PER_DEV_DOC, "markdown": MARKDOWN,
           "papers": PAPERS, "unseen": {"rule": rule, "candidates": candidates, "chosen": chosen},
           "controls": CONTROL}  # fmt: skip
    SAMPLES.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({"chosen": chosen}))
    return 0


def overview_tokens(document: dict, record: dict) -> float:
    """A replay's tokens, from the stored overview: its reduce, one verify per sentence against
    the sections it cites, and a repair and verify again per sentence rewritten there."""
    tokens = ds.size(r375.prompt(old_reduce_request(document, statements_of(record), record["overview"]["target"]))) / r375.CHARS_PER_TOKEN
    tokens += OUTPUT["reduce"]
    for fate in record["overview"]["fates"]:
        text = fate["original"] if "original" in fate else fate["text"]
        ids = [e["section_id"] for e in fate["evidence"]]
        origins = [i for i, s in enumerate(document["sections"]) if s["section_id"] in ids]
        verify = ds.size(r375.prompt(ds.verify_request(document, origins, [text]))) / r375.CHARS_PER_TOKEN
        tokens += verify + OUTPUT["verify"]
        if "original" in fate:
            tokens += 2 * verify + OUTPUT["repair"] + OUTPUT["verify"]
    return tokens


def usd_tokens(tokens: float, share_out: float = 0.08) -> float:
    """US$ of tokens at list price, share_out of them output (#375 item 5's overview: 7 %)."""
    return r352.usd(tokens * (1 - share_out), tokens * share_out)


def estimate() -> int:
    per_doc = {}
    for doc in MARKDOWN + [f"paper-{p}" for p in PAPERS]:
        document, record = stored(doc)
        per_doc[doc] = usd_tokens(overview_tokens(document, record))
    dev = sum(per_doc[d] * (1 if d.startswith("paper-") else SAMPLES_PER_DEV_DOC) for d in DEV)
    chosen = json.loads(SAMPLES.read_text())["unseen"]["chosen"]
    model, _ = asyncio.run(_dry_unseen(chosen))
    unseen_new = r375.tokens_of(model.calls, r375.step_outputs())
    overview_share = sum(1 for c in model.calls if c["phase"] == "overview") / max(1, len(model.calls))
    unseen_usd = usd_tokens(unseen_new) * (1 + overview_share)  # the old prompt's overview again
    control_usd = 0.0
    for doc in KIND_OR_PURPOSE:  # one verify of the stored opening, plus a repair and verify again
        document, record = stored(doc)
        fate = record["overview"]["fates"][0]
        origins = [i for i, s in enumerate(document["sections"]) if {"section_id": s["section_id"]} in fate["evidence"]]
        size = ds.size(r375.prompt(ds.verify_request(document, origins, [fate["original"]]))) / r375.CHARS_PER_TOKEN
        control_usd += r352.usd(3 * size, OUTPUT["verify"] * 2 + OUTPUT["repair"])
    budget = {"control": round(control_usd, 4), "iterate": round(ITERATIONS * dev, 4),
              "final": round(sum(per_doc.values()), 4), "unseen": round(unseen_usd, 4)}  # fmt: skip
    out = {"per_doc_usd": {k: round(v, 4) for k, v in per_doc.items()}, "dev_iteration_usd": round(dev, 4),
           "iterations": ITERATIONS, "unseen_tokens_new": round(unseen_new), "budget_usd": budget,
           "total_usd": round(sum(budget.values()), 4), "cap_usd": CAP_USD,
           "overrun": r352.OVERRUN}  # fmt: skip
    ESTIMATE.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: out[k] for k in ("budget_usd", "total_usd", "dev_iteration_usd")}))
    return 0


async def _dry_unseen(chosen: list[str]):
    model = r375.Model("dry", None, fake_answers=True)
    r375.fake.WORDS_PER_SENTENCE = 35
    results = [await r375.summarize(model, d, unseen_document(d)) for d in chosen]
    return model, results


# --- scoring --------------------------------------------------------------------------------


def fate_of(record: dict) -> dict:
    """The opening sentence's fate (the first overview sentence: kept, rewritten or dropped) and
    the counts of the other sentences."""
    fates = record["overview"]["fates"]
    if not fates:
        return {"opening": "none", "others": 0, "others_rewritten": 0, "sentences": 0}
    first = fates[0]
    opening = "dropped" if not first["text"] else "rewritten" if "original" in first else "kept"
    rest = fates[1:]
    return {"opening": opening, "opening_reason": first.get("reason"), "sentences": len(fates),
            "others": len(rest), "others_rewritten": sum("original" in f for f in rest),
            "dropped": sum(not f["text"] for f in fates)}  # fmt: skip


def score() -> int:
    rows = []
    for doc in MARKDOWN + [f"paper-{p}" for p in PAPERS]:
        _, old = stored(doc)
        new = json.loads((DATA / f"final/{doc}.json").read_text())["record"]
        group = "papers" if doc.startswith("paper-") else "markdown"
        rows.append({"doc": doc, "group": group, "old": fate_of(old), "new": fate_of(new)})
    for doc in json.loads(SAMPLES.read_text())["unseen"]["chosen"]:
        arms = {a: json.loads((DATA / f"unseen/{a}/{doc}.json").read_text())["record"] for a in ("old", "new")}
        rows.append({"doc": doc, "group": "unseen", **{a: fate_of(r) for a, r in arms.items()}})
    for r in rows:  # third-party text stays out: the reason's sha256 only
        for arm in ("old", "new"):
            if r[arm].get("opening_reason"):
                r[arm]["opening_reason"] = hashlib.sha256(r[arm]["opening_reason"].encode()).hexdigest()[:12]
    totals = {}
    for group in ("markdown", "papers", "unseen", "replayed"):
        g = [r for r in rows if r["group"] == group or (group == "replayed" and r["group"] != "unseen")]
        for arm in ("old", "new"):
            totals[f"{group}:{arm}"] = {
                "documents": len(g),
                "openings_rewritten_or_dropped": sum(r[arm]["opening"] in ("rewritten", "dropped") for r in g),
                "others": sum(r[arm]["others"] for r in g),
                "others_rewritten": sum(r[arm]["others_rewritten"] for r in g)}  # fmt: skip
    out = {"prompt": (DATA / "final/prompt.txt").read_text(), "totals": totals, "documents": rows,
           "ledger_usd": r352.spent_usd()}  # fmt: skip
    (HERE / "evidence.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(totals, indent=1))
    return 0


def ledger() -> int:
    table: dict[str, dict] = {}
    for r in r352.rows():
        for key in (r["line"], "total"):
            t = table.setdefault(key, {"requests": 0, "input": 0, "output": 0, "usd": 0.0, "estimated": 0})
            t["requests"] += 1
            t["input"] += r["prompt_tokens"]
            t["output"] += r["completion_tokens"]
            t["usd"] = round(t["usd"] + r["usd"], 6)
            t["estimated"] += r["estimated"]
    print(json.dumps(table, indent=1))
    return 0


# --- the standalone check (blind readers on the session's subscription) ----------------------

READER = DATA / "reader"
SEED = 401


def published() -> dict[str, dict]:
    """doc -> its new-prompt overview: {"text": overview_text, "first": the first sentence,
    "sha256"}, for the 23 replayed and the unseen documents, in that order."""
    out = {}
    for doc in MARKDOWN + [f"paper-{p}" for p in PAPERS]:
        out[doc] = json.loads((DATA / f"final/{doc}.json").read_text())["content"]
    for doc in json.loads(SAMPLES.read_text())["unseen"]["chosen"]:
        out[doc] = json.loads((DATA / f"unseen/new/{doc}.json").read_text())["content"]
    return {d: {"text": c["overview_text"], "first": c["overview"][0]["text"] if c["overview"] else "",
                "sha256": hashlib.sha256(c["overview_text"].encode()).hexdigest()} for d, c in out.items()}  # fmt: skip


def document_text(doc: str) -> str:
    """The document as the method saw it: its title, then each summarized section's heading and text."""
    document = unseen_document(doc) if doc[:1] in "ez" else stored(doc)[0]
    parts = [f"Title: {document['title']}"] + [f"## {s['heading']}\n{s['text']}" for s in document["sections"]]
    return "\n\n".join(parts)


def readers() -> int:
    """Reader packs: every overview once, under a random code, shuffled, in 2 packs."""
    import random

    overviews = published()
    docs = list(overviews)
    rng = random.Random(SEED)
    codes = rng.sample(range(100, 1000), len(docs))
    key = {f"R{c}": d for c, d in zip(codes, docs, strict=True)}
    items = [{"code": c, "overview": overviews[d]["text"], "sha256": overviews[d]["sha256"]} for c, d in key.items()]
    rng.shuffle(items)
    packs = [items[0::2], items[1::2]]
    # the self-check: every document once, each text the recorded one
    seen = [i["code"] for p in packs for i in p]
    assert sorted(seen) == sorted(key) and len(seen) == len(set(seen))
    assert all(hashlib.sha256(i["overview"].encode()).hexdigest() == overviews[key[i["code"]]]["sha256"]
               for p in packs for i in p)  # fmt: skip
    READER.mkdir(parents=True, exist_ok=True)
    (READER / "key.json").write_text(json.dumps(key, indent=1))
    for k, pack in enumerate(packs):
        (READER / f"reader-pack-{k}.json").write_text(json.dumps(
            [{"code": i["code"], "overview": i["overview"]} for i in pack], ensure_ascii=False, indent=1))  # fmt: skip
    print(json.dumps({"documents": len(docs), "packs": [len(p) for p in packs]}))
    return 0


def answers(kind: str) -> dict[str, dict]:
    return {a["code"]: a for f in sorted(READER.glob(f"{kind}-answer-*.json")) for a in json.loads(f.read_text())}


def matchers() -> int:
    """Matcher packs: per document its text and two reader answers, A and B in seeded order:
    its own and its control's. Papers two to a pack, Markdown pages and unseen pages by group."""
    import random

    key = json.loads((READER / "key.json").read_text())
    code_of = {d: c for c, d in key.items()}
    got = answers("reader")
    assert sorted(got) == sorted(key), "a reader answer is missing or extra"
    rng = random.Random(SEED + 1)
    items, truth = [], {}
    for doc in key.values():
        own, other = got[code_of[doc]], got[code_of[CONTROL[doc]]]
        pair = [("own", own), ("control", other)]
        rng.shuffle(pair)
        code = f"M{len(items) + 1:02d}"
        truth[code] = {"doc": doc, "A": pair[0][0], "B": pair[1][0], "control": CONTROL[doc]}
        items.append({"code": code, "doc": doc, "document": document_text(doc),
                      **{label: {"is": a["is"], "covers": a["covers"]} for label, (_, a) in zip("AB", pair, strict=True)}})  # fmt: skip
    groups = {"papers": [i for i in items if i["doc"].startswith("paper-")],
              "markdown": [i for i in items if i["doc"][:1] in "ps" and not i["doc"].startswith("paper-")],
              "unseen": [i for i in items if i["doc"][:1] in "ez"]}  # fmt: skip
    packs = [groups["papers"][k : k + 2] for k in range(0, len(groups["papers"]), 2)]
    packs += [groups["markdown"][:9], groups["markdown"][9:], groups["unseen"]]
    seen = [i["code"] for p in packs for i in p]
    assert sorted(seen) == sorted(truth) and len(seen) == len(set(seen)) == len(key)
    for k, pack in enumerate(packs):
        (READER / f"matcher-pack-{k}.json").write_text(json.dumps(
            [{x: i[x] for x in ("code", "document", "A", "B")} for i in pack], ensure_ascii=False, indent=1))  # fmt: skip
    (READER / "matcher-key.json").write_text(json.dumps(truth, indent=1))
    print(json.dumps({"items": len(items), "packs": [len(p) for p in packs]}))
    return 0


def standalone() -> int:
    """B2 and B3 from the reader and matcher answers (a disputed item's Fable verdict decides)."""
    key = json.loads((READER / "key.json").read_text())
    truth = json.loads((READER / "matcher-key.json").read_text())
    reader, matcher = answers("reader"), answers("matcher")
    fable = answers("fable")
    rows = []
    for code, t in truth.items():
        m = {**matcher[code], **{k: v for k, v in fable.get(code, {}).items() if k in ("A", "B")}}
        verdict = {t["A"]: m["A"], t["B"]: m["B"]}
        r = reader[next(c for c, d in key.items() if d == t["doc"])]
        rows.append({"doc": t["doc"], "control_from": t["control"], "own": verdict["own"],
                     "control": verdict["control"], "disputed": code in fable,
                     "first_sentence_says_what": r["first_sentence_says_what"], "standalone": r["standalone"],
                     "pass": verdict["own"] == "match" and verdict["control"] == "no match"})  # fmt: skip
    first = {d: published()[d]["first"] for d in key.values()}
    out = {"documents": len(rows), "b3_pass": sum(r["pass"] for r in rows),
           "b2_pass": sum(r["first_sentence_says_what"] == "yes" and bool(first[r["doc"]]) for r in rows),
           "standalone_yes": sum(r["standalone"] == "yes" for r in rows),
           "disputed": sum(r["disputed"] for r in rows), "rows": rows}  # fmt: skip
    (HERE / "evidence-standalone.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}))
    return 0


COMMANDS = {"select": select, "estimate": estimate, "gate": gate, "control": control, "final": final,
            "unseen": unseen, "score": score, "ledger": ledger, "readers": readers, "matchers": matchers,
            "standalone": standalone}  # fmt: skip

if __name__ == "__main__":
    match sys.argv[1:]:
        case ["iterate", label]:
            sys.exit(iterate(label))
        case [command] if command in COMMANDS:
            sys.exit(COMMANDS[command]())
        case _:
            raise SystemExit(__doc__)
