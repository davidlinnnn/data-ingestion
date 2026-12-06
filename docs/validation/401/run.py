"""#401 round 2: the overview with a guide request and a subject-only opening, on the DEV model.

    set -a; . ~/.config/kp-dev/anthropic.env; set +a           # every command that sends
    PYTHONPATH=. uv run --frozen python docs/validation/401/run.py COMMAND

estimate   the spend per budget line from dry runs on the DEV fake, written to estimate.json here
gate       no spend: the meter answering with the DEV fake, the guide and opening schemas included
iterate L  development: arm B on DEV (DRAWS draws each) and the manual (once)
final      arms A and B once on the 23 seen documents and the manual
unseen     the whole summary (arm B) on each unseen document, then arms A and old on the same
           chunk results and condensed statements
           (final, unseen and forced run once: an interrupted run resumes, skipping the saved
           documents, only under the method it started with)
forced     arm B with the reduce's first sentence made to cite nothing, so the second opening
           runs: the fallback's positive control
score      evidence.json here: per document and arm, the opening's fate, the counts, the guide
leak       evidence-leak.json here: a generated kind found in an overview the text does not name
classify   a pack of every rewritten or dropped opening, shuffled, arm hidden, for the blind
           kind-or-purpose classifier (DATA/judge)
readers / matchers / standalone   the blind standalone check on arm B (DATA/judge)
pairs / paired                    the blind A-against-B comparison (DATA/judge)
ledger     the spend per budget line

Arms (the same statements in every arm of a document):
  old  #383's reduce prompt, no guide, no second opening: for the seen documents and the manual
       the stored runs (#352, #375), for the unseen documents a replay here
  A    the method as built, with the guide request answered "not sent": a subject-only opening
       without a guide, and the second opening when the first is dropped
  B    the method as built: the guide, the subject-only opening, the second opening

A replay is the production overview() on stored chunk results (each section's fates). Condensed
statements are served from the reference run's own condensing answers (the manual: #375 item 4's
calls; an unseen document: its arm-B run), by request digest, so every arm reduces the same
statements; the harness asserts that every condensing request was served and that the condensed
levels equal the reference's.

Sends go through #352's meter (ledger, cap, 1.5 x per budget line) on port METER_PORT, with
this round's ledger (DATA/ledger.jsonl) and #375's retry chain and answer cache, kept per phase.
A refusal by the meter stops the phase after the document it hit, and that document's result is
not saved. Raw outputs stay in DATA, outside git; files here carry ids, counts, hashes and the
generated kinds and points.
"""

import asyncio
import hashlib
import importlib.util
import json
import os
import random
import re
import sys
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DATA = Path.home() / "kp-data/401/r2"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r352 = _load("run352", REPO / "docs/validation/352/run.py")
r375 = _load("run375", REPO / "docs/validation/375/run.py")

from kp_canonicalization.methods import document_summary as ds  # noqa: E402
from kp_canonicalization.methods.document_summary import InvalidOutput  # noqa: E402
from kp_canonicalization.stages import NoAnswer  # noqa: E402

CAP_USD = 10.0  # the main line's cap for round 2, a ledger of its own (round 1: US$2.1628)
LEDGER = DATA / "ledger.jsonl"
METER_PORT = 8401
r352.DATA, r352.LEDGER, r352.CAP_USD = DATA, LEDGER, CAP_USD
r352.METER_PORT, r352.METER = METER_PORT, f"http://127.0.0.1:{METER_PORT}"
r352.rows = lambda path=LEDGER: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []  # noqa: E731
r375.BASE, r375.LEDGER, r375.CAP = r352.METER, DATA / "sends.jsonl", 10**12  # the meter caps
ESTIMATE = HERE / "estimate.json"
STORE352 = Path.home() / "kp-data/352/dev"
STORE375 = Path.home() / "kp-data/375"
UNSEEN_DIR = DATA / "unseen-text"
JUDGE = DATA / "judge"
SEED = 4012

MARKDOWN = ["p01-ds-workflow-instance", "p02-ds-monitor", "p03-apisix-dashboard", "p04-apisix-zipkin",
            "p05-argocd-getting-started", "p06-argocd-sync-waves", "p07-harbor-gc", "p08-harbor-log-rotation",
            "p09-k8s-logging-zh", "p10-k8s-dashboard-zh", "s01-etch-daily-check", "s02-cvd-recipe-change",
            "s03-wafer-defect-review", "s04-litho-cd-spc", "s05-tool-alarm-runbook", "s06-lot-hold-release",
            "s07-fab-it-oncall"]  # fmt: skip  (#352's documents with an overview)
PAPERS = ["paper-1", "paper-3", "paper-20", "paper-2", "paper-4", "paper-6"]  # #375 item 5
MANUAL = "manual"  # #375 item 4
SEEN = MARKDOWN + PAPERS + [MANUAL]
DEV = ["paper-3", "paper-20", "paper-6", "p10-k8s-dashboard-zh"]  # round 1's failed papers, a zh page
DRAWS = 2  # per development document above; the manual once
ITERATIONS = 3
LONG_SIZE = 25_000  # size() of the summarized sections from which a document is long
FORCED = ["paper-3", "paper-20", "paper-6", "p01-ds-workflow-instance", "p04-apisix-zipkin"]

SELF_MADE = HERE / "self-made"
# (id, kind as I read it before any run, language, repository or "self-made", commit, path, licence)
UNSEEN = [
    ("m01-build-cache-incident", "incident report", "en", "self-made", "", "m01-build-cache-incident.md", "self-made"),
    ("m02-order-db-incident-zh", "incident report", "zh-Hant", "self-made", "", "m02-order-db-incident-zh.md", "self-made"),
    ("m03-platform-sync-minutes", "meeting minutes", "en", "self-made", "", "m03-platform-sync-minutes.md", "self-made"),
    ("m04-release-review-minutes", "meeting minutes", "en", "self-made", "", "m04-release-review-minutes.md", "self-made"),
    ("m05-account-review-policy", "policy", "en", "self-made", "", "m05-account-review-policy.md", "self-made"),
    ("u06-auto-alumni", "policy", "en", "rust-lang/leadership-council",
     "acbf08a0683e9ad8b4ef0faa34ce1193315828ca", "policies/membership/auto-alumni.md", "MIT OR Apache-2.0"),
    ("u07-rfc-c-str-literal", "specification", "en", "rust-lang/rfcs",
     "3413cff9191dbc3d0f3853d2dca633a48aa26fc9", "text/3348-c-str-literal.md", "MIT OR Apache-2.0"),
    ("u08-rfc-demote-darwin", "specification (a policy decision)", "en", "rust-lang/rfcs",
     "3413cff9191dbc3d0f3853d2dca633a48aa26fc9", "text/3841-demote-x86_64-apple-darwin.md", "MIT OR Apache-2.0"),
    ("u09-registry-deploying", "ops how-to", "en", "distribution/distribution",
     "d69a59d7fcc8f587da7d8a6500c9d0d68d684f07", "docs/content/about/deploying.md", "Apache-2.0"),
    ("u10-rocketmq-deployment-zh", "ops how-to", "zh-Hans", "apache/rocketmq",
     "b58f191ff197c225b320141821e950ee09d1467b", "docs/cn/Deployment.md", "Apache-2.0"),
    ("u11-rocketmq-controller-design-zh", "design specification", "zh-Hans", "apache/rocketmq",
     "b58f191ff197c225b320141821e950ee09d1467b", "docs/cn/controller/design.md", "Apache-2.0"),
    ("l01-rfc-try-trait-v2", "specification", "en", "rust-lang/rfcs",
     "3413cff9191dbc3d0f3853d2dca633a48aa26fc9", "text/3058-try-trait-v2.md", "MIT OR Apache-2.0"),
    ("l02-kep-node-swap", "enhancement proposal", "en", "kubernetes/enhancements",
     "a08f18b475dbb440bbd38ff85f6be89a273fbfe1", "keps/sig-node/2400-node-swap/README.md", "Apache-2.0"),
    ("l03-rocketmq-operation-zh", "operations manual", "zh-Hans", "apache/rocketmq",
     "b58f191ff197c225b320141821e950ee09d1467b", "docs/cn/operation.md", "Apache-2.0"),
]  # fmt: skip
SHA256 = {
    "m01-build-cache-incident": "785fd50e4583790f6813fe3be9bb11b88cdd12802f696db4c5d16b878462c7fc",
    "m02-order-db-incident-zh": "9a152380fc51f38827f7ac1d12d6e4007edfcc5b34c1a4a7c0a6ed3a98dd22fe",
    "m03-platform-sync-minutes": "d5403a4aa9c4277cee7f0ebb76d31ec1a5d1d6c927de6805ab46735e4607fce7",
    "m04-release-review-minutes": "ef24fc01a291753f42dc098517c6f93887616ce9b7897c77ced66b28f3f9b762",
    "m05-account-review-policy": "fa1c32c25ee15a90c9639448ac565b124f7fd26f848372807abaabb71c1f5127",
    "u06-auto-alumni": "0dda5fb1524c905407402b7ac5b4faeb48a7efb43bc48d2bcc761fd268d2a3da",
    "u07-rfc-c-str-literal": "286a149f338fe598bbd1e33ff7b8e035fb7869192b63a28b181ea58d13a8dcd6",
    "u08-rfc-demote-darwin": "f52596259fdcd707fbd161d982186cf0d9089bb137e9822e25544d72c969d6ad",
    "u09-registry-deploying": "f9adb002bf4448522e02bf38b1e262823bc908518643a09f3138af817fd74791",
    "u10-rocketmq-deployment-zh": "c4cd26a6b2db50218c666c1a3d7efcaf14fb3e3aa4355ea860e190ed908b4ee9",
    "u11-rocketmq-controller-design-zh": "fb4481c295bd962a14cf2942220de60762ab3f581f0bfffae27b01c25bf60aff",
    "l01-rfc-try-trait-v2": "41f6b4f069f326188ad8a0da571d30919ee986e518ab3ef7e5cc09d908de6e43",
    "l02-kep-node-swap": "77ff857a211e65dfab7c90dd5cf3f8472fe9b438a3c112e6dae09cba788705a1",
    "l03-rocketmq-operation-zh": "84847d66a66ee6626c5ac374fe72fbcc21b0f253b12a41e39ca6a8b80eb086e8",
}
UNSEEN_PAPERS = ["paper-7", "paper-14"]  # #199's corpus, not in #375's ledger nor #401 round 1's
UNSEEN_IDS = [u[0] for u in UNSEEN] + UNSEEN_PAPERS
# the standalone check's controls: another document's reader answer, judged against this one
CONTROL = {"p01-ds-workflow-instance": "p02-ds-monitor", "p02-ds-monitor": "p01-ds-workflow-instance",
           "p03-apisix-dashboard": "p04-apisix-zipkin", "p04-apisix-zipkin": "p03-apisix-dashboard",
           "p05-argocd-getting-started": "p06-argocd-sync-waves", "p06-argocd-sync-waves": "p05-argocd-getting-started",
           "p07-harbor-gc": "p08-harbor-log-rotation", "p08-harbor-log-rotation": "p07-harbor-gc",
           "p09-k8s-logging-zh": "p10-k8s-dashboard-zh", "p10-k8s-dashboard-zh": "p09-k8s-logging-zh",
           **{f"s0{k}-": f"s0{k % 7 + 1}-" for k in range(1, 8)},
           "paper-1": "paper-3", "paper-3": "paper-20", "paper-20": "paper-2", "paper-2": "paper-4",
           "paper-4": "paper-6", "paper-6": "paper-1", "manual": "l03-rocketmq-operation-zh",
           "m01-build-cache-incident": "m02-order-db-incident-zh", "m02-order-db-incident-zh": "m01-build-cache-incident",
           "m03-platform-sync-minutes": "m04-release-review-minutes", "m04-release-review-minutes": "m03-platform-sync-minutes",
           "m05-account-review-policy": "u06-auto-alumni", "u06-auto-alumni": "m05-account-review-policy",
           "u07-rfc-c-str-literal": "u08-rfc-demote-darwin", "u08-rfc-demote-darwin": "u07-rfc-c-str-literal",
           "u09-registry-deploying": "u10-rocketmq-deployment-zh", "u10-rocketmq-deployment-zh": "u09-registry-deploying",
           "u11-rocketmq-controller-design-zh": "l03-rocketmq-operation-zh", "l03-rocketmq-operation-zh": "manual",
           "l01-rfc-try-trait-v2": "u07-rfc-c-str-literal", "l02-kep-node-swap": "l01-rfc-try-trait-v2",
           "paper-7": "paper-14", "paper-14": "paper-7"}  # fmt: skip


def control_of(doc: str) -> str:
    """CONTROL's entry for doc (#352's s0k pages are keyed by their prefix)."""
    if doc in CONTROL:
        return CONTROL[doc]
    other = CONTROL[doc[:4]]
    return next(d for d in MARKDOWN if d.startswith(other))


def old_reduce_request(document: dict[str, Any], statements: list[tuple[int, str]], target: int):
    """#383's reduce request, verbatim (round 1's run.py)."""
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


REDUCE_REQUEST = ds.reduce_request


def method_label() -> str:
    """The overview's prompts as built: sha256 of the guide, reduce and opening requests without
    statements, first 12."""
    empty = {"title": "", "sections": []}
    requests = [ds.guide_request(empty, []), REDUCE_REQUEST(empty, [], 5, ds.LARGEST_GUIDE),
                REDUCE_REQUEST(empty, [], 5), ds.opening_request(empty, [])]  # fmt: skip
    return hashlib.sha256(json.dumps(requests, sort_keys=True).encode()).hexdigest()[:12]


# --- documents ------------------------------------------------------------------------------


def group_of(doc: str) -> str:
    if doc in MARKDOWN:
        return "seen markdown"
    if doc in PAPERS:
        return "seen paper"
    if doc == MANUAL:
        return "seen long"
    return "unseen paper" if doc in UNSEEN_PAPERS else "unseen"


def document_of(doc: str) -> dict:
    if doc.startswith("paper-"):
        return r375.paper_document(doc.removeprefix("paper-"))
    if doc == MANUAL:
        return r375.markdown_document(r375.LARGE.read_bytes())
    if doc in MARKDOWN:
        (path,) = (STORE352 / doc).glob("objects/documents/*/items/*/sections.json")
        return json.loads(path.read_text())
    raw = ((SELF_MADE if doc.startswith("m") else UNSEEN_DIR) / f"{doc}.md").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA256[doc], f"{doc}: not the planned text"
    return r375.markdown_document(raw)


def is_long(doc: str) -> bool:
    return sum(ds.size(s["text"]) for s in document_of(doc)["sections"]) >= LONG_SIZE


def stored_record(doc: str) -> dict:
    """The old arm's stored record of a seen document."""
    if doc in MARKDOWN:
        (path,) = (STORE352 / doc).glob("objects/documents/*/items/*/record.json")
        return json.loads(path.read_text())
    if doc == MANUAL:
        return json.loads((STORE375 / "item4/results.json").read_text())["results"][0]["record"]
    item5 = json.loads((STORE375 / "item5/results.json").read_text())["results"]
    return next(r["record"] for r in item5 if f"paper-{r['paper']}" == doc)


def stored_table(doc: str) -> dict[str, list[str]]:
    """The manual's condensing answers: #375 item 4's overview calls before its last reduce."""
    if doc != MANUAL:
        return {}
    calls = json.loads((STORE375 / "item4/results.json").read_text())["calls"]
    overview = [c for c in calls if c["phase"] == "overview"]
    last = max(i for i, c in enumerate(overview) if c["step"] == "overview reduce")
    return table_of(overview[:last])


def table_of(calls: list[dict]) -> dict[str, list[str]]:
    table: dict[str, list[str]] = {}
    for c in calls:
        table.setdefault(r375.digest(c["request"]), []).append(c["content"])
    return table


def chunks_of(record: dict) -> list[dict]:
    return [{"sections": [{"index": i, "fates": s["fates"]} for i, s in enumerate(record["sections"])]}]


# --- the arms -------------------------------------------------------------------------------


class NotSent(NoAnswer):
    """A request the arm does not send (the guide in arms A and old, the opening in old)."""

    def __init__(self, reason: str):
        super().__init__(reason)


class Failed(NoAnswer):
    """#375's NoAnswer with its reason kept, as the stage's NoAnswer has it."""

    def __init__(self, reason: str):
        super().__init__(reason)


# an arm-B guide or second opening that failed for one of these is the method's behaviour,
# counted and listed; any other failure (transport, meter) stops the phase, unsaved
METHOD_FAILURES = {"SCHEMA_INVALID", "EMPTY_OUTPUT", "MODEL_REFUSAL"}


async def replay(model, doc: str, document: dict, chunks: list[dict], arm: str,
                 table: dict[str, list[str]], forced: bool = False) -> dict:  # fmt: skip
    """overview() on chunks under arm; the requests before the guide (condensing, and a split
    section's reduce, with their checks) answered from table."""
    base = model.asker(doc, "overview", 4)
    served = {k: 0 for k in table}
    tally = {"served": 0, "condensing_sent": 0}
    at = {"guide": False}

    async def ask(step: str, request: dict, parse: Any) -> Any:
        if step == "guide":
            at["guide"] = True
            if arm in ("A", "old"):
                raise NotSent(f"NOT_SENT_{arm}")
        if step == "opening" and arm == "old":
            raise NotSent("NOT_SENT_old")
        key = r375.digest(request)
        while key in table and served[key] < len(table[key]):
            content = table[key][served[key]]
            served[key] += 1
            try:
                answer = parse(content)
            except InvalidOutput:
                continue  # a stored invalid answer the reference retried
            tally["served"] += 1
            return answer
        if not at["guide"]:
            tally["condensing_sent"] += 1
        try:
            answer = await base(step, request, parse)
        except r375.NoAnswer as exc:
            raise Failed(str(exc)) from exc
        if forced and step == "reduce" and at["guide"]:
            answer.sentences[0].sources = []  # the first sentence cites nothing: NO_SOURCES
        return answer

    if arm == "old":  # #383's final reduce; the condensing decision sized as built
        ds.reduce_request = lambda d, s, t, g=None: REDUCE_REQUEST(d, s, t, g) if g is ds.LARGEST_GUIDE else old_reduce_request(d, s, t)
    try:
        output, record = await ds.overview(document, chunks, ask)
    finally:
        ds.reduce_request = REDUCE_REQUEST
    if arm == "old":
        for key in ("guide", "opening"):
            record["overview"].pop(key, None)
    return {"doc": doc, "arm": arm, "forced": forced, "outcome": output.outcome, "content": output.content,
            "record": record, "tally": tally, "label": method_label()}  # fmt: skip


def usable(result: dict) -> str | None:
    """Why result must not be saved: the meter refused, or an arm-B guide or second opening
    failed for a reason that is not the method's."""
    if r352.Meter.refused and not r352.Meter.fake:
        return f"the meter refused: {r352.Meter.refused[-1]['reason']}"
    if result["arm"] != "B":
        return None
    ov = result["record"]["overview"]
    for name in ("guide", "opening"):
        failed = (ov.get(name) or {}).get("failed")
        if failed and failed not in METHOD_FAILURES:
            return f"the {name} failed: {failed}"
    if "guide" not in ov:
        return "no guide was asked"
    return None


def save(path: Path, result: dict, calls: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**result, "calls": calls}, ensure_ascii=False, indent=1))


def metered(phase: str, meter_fake: bool, cache: str | None = None):
    if meter_fake:  # the fake meter forwards nothing; the client still needs a header value
        os.environ.setdefault("ANTHROPIC_API_KEY", "not-a-key")
    r352.Meter.fake, r352.Meter.phase = meter_fake, phase
    r352.Meter.budgets = json.loads(ESTIMATE.read_text())["budget_usd"] if ESTIMATE.exists() else {}
    r352.Meter.refused.clear()
    r352.check_key()
    r375.CACHE = DATA / "cache" / (cache or phase)
    return r352.serve_meter()


def check_same_statements(doc: str, result: dict, reference: dict) -> None:
    """Every condensing answer came from the reference, and the levels are the reference's."""
    assert result["tally"]["condensing_sent"] == 0, (doc, result["tally"])
    got = result["record"]["overview"].get("condensed")
    assert got == reference["overview"].get("condensed"), f"{doc}: condensed levels differ"


def started(phase: str) -> None:
    """A phase runs to its end once: refused when done; resumed (saved documents skipped,
    never drawn again) only under the method it started with."""
    marker, done = DATA / phase / "method.txt", DATA / phase / "done"
    if done.exists():
        raise SystemExit(f"the {phase} run is done: it runs once")
    marker.parent.mkdir(parents=True, exist_ok=True)
    if marker.exists() and marker.read_text() != method_label():
        raise SystemExit(f"the {phase} run started under method {marker.read_text()}, not {method_label()}")
    marker.write_text(method_label())


async def run_jobs(phase: str, jobs: list[dict], mode: str = "dev", cache: str | None = None) -> list[dict]:
    """jobs [{"doc", "arm", "out", "forced"?}] of seen documents, one document at a time; a job
    whose output is saved is skipped. mode: "dev" sends; "meter" sends to the meter, which
    answers with the DEV fake; "model" answers in the Model with the DEV fake (no HTTP)."""
    server = metered(phase, mode != "dev", cache)
    results = []
    try:
        async with httpx.AsyncClient() as http:
            model = r375.Model(phase, None if mode == "model" else http, fake_answers=mode == "model")
            for job in jobs:
                path = DATA / phase / f"{job['out']}.json"
                if mode == "dev" and path.exists():
                    continue
                if mode == "dev" and (reason := r352.stop_reason()):
                    raise SystemExit(f"stop before {job['out']}: {reason}")
                doc = job["doc"]
                r352.Meter.doc = doc
                reference = stored_record(doc)
                start = len(model.calls)
                result = await replay(model, doc, document_of(doc), chunks_of(reference), job["arm"],
                                      stored_table(doc), job.get("forced", False))  # fmt: skip
                if reason := usable(result):
                    raise SystemExit(f"stop at {job['out']}, not saved: {reason}")
                check_same_statements(doc, result, reference)
                results.append({**result, "calls": model.calls[start:]})
                if mode == "dev":
                    save(path, result, model.calls[start:])
                    print(json.dumps({"out": job["out"], **fate_of(result["record"]), "usd": r352.spent_usd()},
                                     ensure_ascii=False), flush=True)  # fmt: skip
    finally:
        server.shutdown()
    return results


def gate() -> int:
    """No spend: through the meter answering with the DEV fake, arm B on p10 and the manual,
    forced B on p01, and the unseen flow on m05 and u11; every arm-B record has a guide."""
    jobs = [{"doc": "p10-k8s-dashboard-zh", "arm": "B", "out": "p10"}, {"doc": MANUAL, "arm": "B", "out": "manual"},
            {"doc": "p01-ds-workflow-instance", "arm": "B", "out": "p01-forced", "forced": True}]  # fmt: skip
    results = asyncio.run(run_jobs("gate", jobs, mode="meter"))
    results += asyncio.run(_unseen(["m05-account-review-policy", "u11-rocketmq-controller-design-zh"], mode="meter"))
    out = []
    for r in results:
        ov = r["record"]["overview"]
        out.append({"doc": r["doc"], "arm": r["arm"], "forced": r.get("forced", False),
                    "guide": "kind" in (ov.get("guide") or {}), "second": fate_of(r["record"]).get("second"),
                    "steps": sorted({c["step"] for c in r["calls"]}),
                    "served": r["tally"]["served"]})  # fmt: skip
    ok = all(o["guide"] for o in out if o["arm"] == "B")
    ok = ok and any(o["forced"] and o["second"] in ("kept", "rewritten", "dropped") for o in out)
    (HERE / "evidence-gate.json").write_text(json.dumps({"runs": out, "pass": ok}, indent=1) + "\n")
    print(json.dumps({"pass": ok, "runs": len(out)}))
    return 0 if ok else 1


def iterate(label: str) -> int:
    room("iterate", "final", "unseen", "forced")
    if (DATA / "iterate" / label).exists():
        raise SystemExit(f"iteration {label} exists")
    jobs = [{"doc": d, "arm": "B", "out": f"{label}/{d}-{k}"} for d in DEV for k in range(DRAWS)]
    jobs.append({"doc": MANUAL, "arm": "B", "out": f"{label}/{MANUAL}-0"})
    asyncio.run(run_jobs("iterate", jobs, cache=f"iterate-{label}"))
    rows = []
    for p in sorted((DATA / "iterate" / label).glob("*.json")):
        result = json.loads(p.read_text())
        doc = result["doc"]
        old = fate_of(stored_record(doc))["opening"]
        rows.append({"run": p.stem, "old": old, **fate_of(result["record"]),
                     "guide": result["record"]["overview"].get("guide")})  # fmt: skip
    worse = [r["run"] for r in rows if r["opening"] in ("rewritten", "dropped") and r["old"] == "kept"]
    out = {"label": label, "method": method_label(), "runs": rows,
           "worse_than_old": worse, "without_opening": [r["run"] for r in rows if r["published_opening"] == "none"],
           "without_guide": [r["run"] for r in rows if "kind" not in (r["guide"] or {})]}  # fmt: skip
    (DATA / "iterate" / label / "summary.txt").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in out.items() if k != "runs"}, ensure_ascii=False))
    for r in rows:
        print(json.dumps({k: r[k] for k in ("run", "old", "opening", "second", "published_opening", "others", "others_rewritten")}))
    return 0


def room(*lines: str) -> None:
    """Refuse to start unless the cap leaves the estimates of lines (minus what they spent)."""
    budget = json.loads(ESTIMATE.read_text())["budget_usd"]
    spent = r352.spent_usd()
    left = sum(max(0.0, budget[line] - sum(r["usd"] for r in r352.rows() if r["line"] == line)) for line in lines)
    if spent + left > CAP_USD:
        raise SystemExit(f"not started: ledger US${spent} + estimates left US${left:.4f} > cap US${CAP_USD}")


def final() -> int:
    started("final")
    room("final", "unseen", "forced")
    jobs = [{"doc": d, "arm": arm, "out": f"{arm}/{d}"} for d in SEEN for arm in ("A", "B")]
    asyncio.run(run_jobs("final", jobs))
    (DATA / "final/done").write_text("")
    return 0


def forced() -> int:
    started("forced")
    asyncio.run(run_jobs("forced", [{"doc": d, "arm": "B", "out": d, "forced": True} for d in FORCED]))
    (DATA / "forced/done").write_text("")
    return 0


async def _unseen(docs: list[str], mode: str = "dev") -> list[dict]:
    """Per document: the chunks (as the stage runs them, 4 at a time), then the overview in arm B,
    then arms A and old on the same chunk results, answered from B's condensing; a document
    whose three arms are saved is skipped."""
    # the gate's fake answers go to the gate's cache, never to the one the real run reads
    server = metered("unseen", mode != "dev", None if mode == "dev" else "gate")
    results = []
    try:
        async with httpx.AsyncClient() as http:
            model = r375.Model("unseen", None if mode == "model" else http, fake_answers=mode == "model")
            for doc in docs:
                paths = {arm: DATA / "unseen" / arm / f"{doc}.json" for arm in ("B", "A", "old")}
                if mode == "dev" and all(p.exists() for p in paths.values()):
                    continue
                if mode == "dev" and (reason := r352.stop_reason()):
                    raise SystemExit(f"stop before {doc}: {reason}")
                r352.Meter.doc = doc
                document = document_of(doc)
                start = len(model.calls)
                ask, gate4 = model.asker(doc, "chunk"), asyncio.Semaphore(4)

                async def one(i: int, document=document, ask=ask, gate4=gate4) -> dict:
                    async with gate4:
                        return await ds.chunk(json.loads(json.dumps(ds.excerpt(document, i))), ask)

                chunks = await asyncio.gather(*(one(i) for i in range(len(document["chunks"]))))
                chunk_calls = model.calls[start:]
                frozen = json.dumps(chunks)
                start = len(model.calls)
                b = await replay(model, doc, document, json.loads(frozen), "B", {})
                b_calls = model.calls[start:]
                guide_at = next(i for i, c in enumerate(b_calls) if c["step"] == "overview guide")
                table = table_of(b_calls[:guide_at])
                runs = {"B": (b, chunk_calls + b_calls)}
                for arm in ("A", "old"):
                    start = len(model.calls)
                    result = await replay(model, doc, document, json.loads(frozen), arm, table)
                    check_same_statements(doc, result, b["record"])
                    runs[arm] = (result, model.calls[start:])
                for result, _ in runs.values():
                    if reason := usable(result):
                        raise SystemExit(f"stop at {doc}, not saved: {reason}")
                for arm, (result, calls) in runs.items():
                    results.append({**result, "calls": calls})
                    if mode == "dev":
                        save(paths[arm], result, calls)
                if mode == "dev":
                    print(json.dumps({"doc": doc, **{a: fate_of(r["record"])["opening"] for a, (r, _) in runs.items()},
                                      "usd": r352.spent_usd()}, ensure_ascii=False), flush=True)  # fmt: skip
    finally:
        server.shutdown()
    return results


def unseen() -> int:
    started("unseen")
    room("unseen", "forced")
    asyncio.run(_unseen(UNSEEN_IDS))
    (DATA / "unseen/done").write_text("")
    return 0


# --- the estimate (dry runs on the DEV fake, no send) -----------------------------------------

GUIDE_OUT, OPENING_OUT = 150, 120  # output tokens of a guide and of one opening, my allowance
SECOND_OPENING_SHARE = 0.25  # share of documents that send a second opening, an allowance


def cost(calls: list[dict]) -> float:
    out = {**r375.step_outputs(), "guide": GUIDE_OUT, "opening": OPENING_OUT}
    tokens = r375.tokens_of(calls, out)
    return r352.usd(tokens * 0.92, tokens * 0.08)


def estimate() -> int:
    r375.fake.WORDS_PER_SENTENCE = 35
    per_doc: dict[str, float] = {}
    for doc in SEEN:
        (dry,) = asyncio.run(run_jobs("dry", [{"doc": doc, "arm": "B", "out": doc}], mode="model"))
        per_doc[doc] = cost(dry["calls"])
    for doc in FORCED:
        (dry,) = asyncio.run(run_jobs("dry", [{"doc": doc, "arm": "B", "out": doc, "forced": True}], mode="model"))
        per_doc[f"forced:{doc}"] = cost(dry["calls"])
    dry_unseen = asyncio.run(_unseen(UNSEEN_IDS, mode="model"))
    unseen_usd = {d: cost([c for r in dry_unseen if r["doc"] == d for c in r["calls"]]) for d in UNSEEN_IDS}
    margin = 1 + SECOND_OPENING_SHARE * 0.15  # a second opening and its verify: about 15 % of an overview
    iterate_one = (DRAWS * sum(per_doc[d] for d in DEV) + per_doc[MANUAL]) * margin
    budget = {
        "iterate": round(ITERATIONS * iterate_one, 4),
        "final": round(2 * sum(per_doc[d] for d in SEEN) * margin, 4),
        "unseen": round(sum(unseen_usd.values()) * margin, 4),
        "forced": round(sum(per_doc[f"forced:{d}"] for d in FORCED), 4),
    }
    out = {"per_doc_usd": {k: round(v, 4) for k, v in per_doc.items()},
           "unseen_usd": {k: round(v, 4) for k, v in unseen_usd.items()},
           "iteration_usd": round(iterate_one, 4), "iterations": ITERATIONS, "budget_usd": budget,
           "total_usd": round(sum(budget.values()), 4), "cap_usd": CAP_USD, "overrun": r352.OVERRUN,
           "method": method_label()}  # fmt: skip
    ESTIMATE.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: out[k] for k in ("budget_usd", "total_usd", "iteration_usd")}))
    return 0


# --- scoring --------------------------------------------------------------------------------


def fate_of(record: dict) -> dict:
    """The first opening's fate (the reduce's first sentence: kept, rewritten or dropped), the
    second opening's when there is one, the published opening (first, second or none), and the
    counts of the other sentences."""
    ov = record["overview"]
    fates = ov["fates"]
    if not fates:
        return {"opening": "none", "published_opening": "none", "others": 0, "others_rewritten": 0}

    def state(f: dict) -> str:
        return "dropped" if not f["text"] else "rewritten" if "original" in f else "kept"

    second = ov.get("opening")
    if state(fates[0]) != "dropped":
        published = "first"
    elif second and "fate" in second and second["fate"]["text"]:
        published = "second"
    else:
        published = "none"
    rest = fates[1:]
    return {"opening": state(fates[0]), "opening_reason": fates[0].get("reason"),
            "second": (state(second["fate"]) if "fate" in second else f"failed: {second['failed']}") if second else None,
            "published_opening": published, "sentences": len(fates), "others": len(rest),
            "others_rewritten": sum("original" in f for f in rest),
            "others_dropped": sum(not f["text"] for f in rest)}  # fmt: skip


def result_of(doc: str, arm: str) -> dict:
    if arm == "old" and doc in SEEN:
        return {"record": stored_record(doc), "content": None}
    phase = "unseen" if doc in UNSEEN_IDS else "final"
    return json.loads((DATA / phase / arm / f"{doc}.json").read_text())


VENDOR = re.compile(r"\b(Claude( Code)?( Opus| Sonnet)?( [0-9.]+)?|Opus( [0-9.]+)?|GPT-[0-9.]+|Llama[0-9.]*|Qwen[0-9.]*)\b")


COMPANY = re.compile(r"\b(Apple|GitHub)(?=['’]s|\b)")


def redacted(guide: dict | None) -> dict | None:
    """The guide with model names replaced by "[model]" and company names by "[company]", as the
    documents mention them; the repository is public."""
    if not guide or "kind" not in guide:
        return guide
    sub = lambda t: COMPANY.sub("[company]", VENDOR.sub("[model]", t))  # noqa: E731
    return {"kind": sub(guide["kind"]), "points": [sub(p) for p in guide["points"]]}


def scored() -> list[str]:
    """The documents with every arm's output: the seen ones, and the unseen ones the unseen run
    saved (none when it did not run)."""
    return SEEN + [d for d in UNSEEN_IDS if (DATA / "unseen/old" / f"{d}.json").exists()]


def score() -> int:
    rows = []
    for doc in scored():
        row: dict[str, Any] = {"doc": doc, "group": group_of(doc), "long": is_long(doc)}
        for arm in ("old", "A", "B"):
            row[arm] = fate_of(result_of(doc, arm)["record"])
            if row[arm].get("opening_reason"):  # third-party text stays out: its sha256 only
                row[arm]["opening_reason"] = hashlib.sha256(row[arm]["opening_reason"].encode()).hexdigest()[:12]
        row["guide"] = redacted(result_of(doc, "B")["record"]["overview"].get("guide"))
        rows.append(row)
    totals = {}
    subsets = {"all": lambda r: True, "seen": lambda r: r["doc"] in SEEN, "unseen": lambda r: r["doc"] in UNSEEN_IDS,
               "papers and long": lambda r: r["long"], "short": lambda r: not r["long"]}  # fmt: skip
    for name, keep in subsets.items():
        g = [r for r in rows if keep(r)]
        for arm in ("old", "A", "B"):
            totals[f"{name}:{arm}"] = {
                "documents": len(g),
                "openings_rewritten_or_dropped": sum(r[arm]["opening"] in ("rewritten", "dropped") for r in g),
                "without_opening": sum(r[arm]["published_opening"] == "none" for r in g),
                "second_openings": sum(r[arm].get("second") is not None for r in g),
                "second_openings_kept": sum(r[arm]["published_opening"] == "second" for r in g),
                "others": sum(r[arm]["others"] for r in g),
                "others_rewritten": sum(r[arm]["others_rewritten"] for r in g)}  # fmt: skip
    forced_rows = []
    for doc in FORCED:
        path = DATA / f"forced/{doc}.json"
        if path.exists():
            forced_rows.append({"doc": doc, **fate_of(json.loads(path.read_text())["record"])})
    out = {"method": (DATA / "final/method.txt").read_text(), "unseen_run": (DATA / "unseen/done").exists(),
           "totals": totals, "documents": rows,
           "forced": forced_rows, "ledger_usd": r352.spent_usd()}  # fmt: skip
    (HERE / "evidence.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps(totals, indent=1))
    return 0


def statements_text(record: dict, document: dict) -> str:
    return "\n".join([document["title"], *(f["text"] for s in record["sections"] for f in s["fates"] if f["text"])])


def leak() -> int:
    """A generated kind (as a phrase, or its last word, the head noun in English) found in arm B's
    overview while neither the title nor a statement contains it."""
    rows = []
    for doc in scored():
        result = result_of(doc, "B")
        guide = result["record"]["overview"].get("guide") or {}
        if "kind" not in guide or not result["content"]:
            continue
        kind = guide["kind"].strip().lower()
        head = kind.split()[-1] if " " in kind else kind
        overview = result["content"]["overview_text"].lower()
        source = statements_text(result["record"], document_of(doc)).lower()
        for phrase in sorted({kind, head}):
            if phrase in overview and phrase not in source:
                rows.append({"doc": doc, "phrase": phrase})
    out = {"rule": leak.__doc__.split("\n")[0].strip() + " " + leak.__doc__.split("\n")[1].strip(),
           "found": rows}  # fmt: skip
    (HERE / "evidence-leak.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps(out, ensure_ascii=False))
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


# --- blind judges on the session's subscription (packs under DATA/judge) ----------------------


def document_text(doc: str) -> str:
    document = document_of(doc)
    parts = [f"Title: {document['title']}"] + [f"## {s['heading']}\n{s['text']}" for s in document["sections"]]
    return "\n\n".join(parts)


def overview_text(doc: str, arm: str) -> str:
    content = result_of(doc, arm)["content"]
    return content["overview_text"] if content else ""


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


PACK_CHARS = 90_000  # a judge pack's documents, in characters at most; a larger document alone


def by_size(items: list[dict]) -> list[list[dict]]:
    """items in order, packed so that each pack's documents hold at most PACK_CHARS characters."""
    packs: list[list[dict]] = []
    total = 0
    for item in items:
        n = len(item["document"])
        if not packs or total + n > PACK_CHARS:
            packs.append([])
            total = 0
        packs[-1].append(item)
        total += n
    return packs


def write_packs(kind: str, packs: list[list[dict]], key: dict) -> None:
    JUDGE.mkdir(parents=True, exist_ok=True)
    (JUDGE / f"{kind}-key.json").write_text(json.dumps(key, indent=1, ensure_ascii=False))
    for k, pack in enumerate(packs):
        (JUDGE / f"{kind}-pack-{k}.json").write_text(json.dumps(pack, ensure_ascii=False, indent=1))
    print(json.dumps({"kind": kind, "packs": [len(p) for p in packs]}))


def answers(kind: str) -> dict[str, dict]:
    return {a["code"]: a for f in sorted(JUDGE.glob(f"{kind}-answer-*.json")) for a in json.loads(f.read_text())}


def classify(kind: str = "classify", docs: list[str] | None = None) -> int:
    """Every first opening rewritten or dropped, and every second opening rewritten or dropped,
    in any arm (development draws excluded), shuffled with the arm hidden. The unseen documents,
    run after the seen set was classed, get a pack of their own (classify-unseen, codes U01...)."""
    items, key = [], {}
    for doc in scored() if docs is None else docs:
        for arm in ("old", "A", "B"):
            ov = result_of(doc, arm)["record"]["overview"]
            fates = [("first", ov["fates"][0])] if ov["fates"] else []
            if "fate" in ov.get("opening", {}):
                fates.append(("second", ov["opening"]["fate"]))
            for which, f in fates:
                if f["text"] and "original" not in f:
                    continue
                items.append({"sentence": f.get("original") or "", "objection": f.get("reason") or "",
                              "title": document_of(doc)["title"], "_": (doc, arm, which)})  # fmt: skip
    rng = random.Random(SEED)
    rng.shuffle(items)
    pack = []
    for n, item in enumerate(items, 1):
        code = f"{'C' if kind == 'classify' else 'U'}{n:02d}"
        doc, arm, which = item.pop("_")
        key[code] = {"doc": doc, "arm": arm, "which": which}
        pack.append({"code": code, **item})
    write_packs(kind, [pack], key)
    return 0


def classes() -> int:
    """evidence-classify.json: each classified opening's document, arm, which opening and class
    (a disputed item's Fable class decides); no sentence or objection text."""
    key = json.loads((JUDGE / "classify-key.json").read_text())
    got, fable = answers("classify"), answers("classify-fable")
    if (JUDGE / "classify-unseen-key.json").exists():
        key |= json.loads((JUDGE / "classify-unseen-key.json").read_text())
        got |= answers("classify-unseen")
    assert sorted(got) == sorted(key), "a classifier answer is missing or extra"
    rows = [{**k, "code": c, "class": fable.get(c, got[c])["class"], "disputed": c in fable} for c, k in key.items()]
    count = {}
    for r in rows:
        count[f"{r['arm']}:{r['class']}"] = count.get(f"{r['arm']}:{r['class']}", 0) + 1
    out = {"classifier": "Opus 5.5, effort high, blind to the arm", "count": count, "items": rows}
    (HERE / "evidence-classify.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(count))
    return 0


def iterations() -> int:
    """evidence-iterate.json: per development run its fates and the guide's kind and points."""
    out = {}
    for label in sorted(p.name for p in (DATA / "iterate").iterdir() if p.is_dir()):
        runs = []
        for path in sorted((DATA / "iterate" / label).glob("*.json")):
            result = json.loads(path.read_text())
            fate = fate_of(result["record"])
            fate.pop("opening_reason", None)
            runs.append({"run": path.stem, "old": fate_of(stored_record(result["doc"]))["opening"], **fate,
                         "guide": redacted(result["record"]["overview"].get("guide"))})  # fmt: skip
        out[label] = {"method": runs and json.loads(path.read_text())["label"], "runs": runs}
    (HERE / "evidence-iterate.json").write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: len(v["runs"]) for k, v in out.items()}))
    return 0


def readers() -> int:
    """Every arm-B overview once, under a random code, shuffled, in 3 packs."""
    docs = SEEN + UNSEEN_IDS
    rng = random.Random(SEED + 1)
    codes = rng.sample(range(100, 1000), len(docs))
    key = {f"R{c}": d for c, d in zip(codes, docs, strict=True)}
    items = [{"code": c, "overview": overview_text(d, "B")} for c, d in key.items()]
    rng.shuffle(items)
    packs = [items[k::3] for k in range(3)]
    seen = [i["code"] for p in packs for i in p]
    assert sorted(seen) == sorted(key) and len(seen) == len(set(seen))
    assert all(sha(i["overview"]) == sha(overview_text(key[i["code"]], "B")) for p in packs for i in p)
    write_packs("reader", packs, key)
    return 0


def matchers() -> int:
    """Per document its text and two reader answers, A and B in seeded order: its own and its
    control's; packs by_size()."""
    key = json.loads((JUDGE / "reader-key.json").read_text())
    code_of = {d: c for c, d in key.items()}
    got = answers("reader")
    assert sorted(got) == sorted(key), "a reader answer is missing or extra"
    rng = random.Random(SEED + 2)
    items, truth = [], {}
    for n, doc in enumerate(key.values(), 1):
        own, other = got[code_of[doc]], got[code_of[control_of(doc)]]
        pair = [("own", own), ("control", other)]
        rng.shuffle(pair)
        code = f"M{n:02d}"
        truth[code] = {"doc": doc, "A": pair[0][0], "B": pair[1][0], "control": control_of(doc)}
        items.append({"code": code, "document": document_text(doc),
                      **{label: {"is": a["is"], "covers": a["covers"]} for label, (_, a) in zip("AB", pair, strict=True)}})  # fmt: skip
    packs = by_size(items)
    seen = [i["code"] for p in packs for i in p]
    assert sorted(seen) == sorted(truth) and len(seen) == len(set(seen)) == len(key)
    write_packs("matcher", packs, truth)
    return 0


def standalone() -> int:
    """Per arm-B document: its own reader answer matched, its control's not (a disputed item's
    Fable verdict decides), and the reader's two yes/no answers."""
    key = json.loads((JUDGE / "reader-key.json").read_text())
    truth = json.loads((JUDGE / "matcher-key.json").read_text())
    reader, matcher, fable = answers("reader"), answers("matcher"), answers("matcher-fable")
    code_of = {d: c for c, d in key.items()}
    rows = []
    for code, t in truth.items():
        m = {**matcher[code], **{k: v for k, v in fable.get(code, {}).items() if k in ("A", "B")}}
        verdict = {t["A"]: m["A"], t["B"]: m["B"]}
        r = reader[code_of[t["doc"]]]
        rows.append({"doc": t["doc"], "control_from": t["control"], "own": verdict["own"],
                     "control": verdict["control"], "disputed": code in fable,
                     "first_sentence_says_what": r["first_sentence_says_what"], "standalone": r["standalone"],
                     "pass": verdict["own"] == "match" and verdict["control"] == "no match"})  # fmt: skip
    out = {"documents": len(rows), "pass": sum(r["pass"] for r in rows),
           "first_sentence_says_what": sum(r["first_sentence_says_what"] == "yes" for r in rows),
           "standalone_yes": sum(r["standalone"] == "yes" for r in rows),
           "disputed": sum(r["disputed"] for r in rows), "rows": rows}  # fmt: skip
    (HERE / "evidence-standalone.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}))
    return 0


def pairs() -> int:
    """Per document whose A and B overviews differ, two items: (A, B) and (B, A) as X and Y,
    under random codes, the two orders in different packs; identical overviews are ties, not
    judged."""
    rng = random.Random(SEED + 3)
    items, key, ties = [], {}, []
    for doc in SEEN + UNSEEN_IDS:
        a, b = overview_text(doc, "A"), overview_text(doc, "B")
        if a == b:
            ties.append(doc)
            continue
        for order in (("A", "B"), ("B", "A")):
            items.append({"doc": doc, "order": order})
    codes = iter(rng.sample(range(1000, 10000), len(items)))
    first = [i for i in items if i["order"] == ("A", "B")]
    second = [i for i in items if i["order"] == ("B", "A")]
    rng.shuffle(first)
    rng.shuffle(second)
    out_packs = []
    for group in (first, second):  # a pack never holds both orders of one document
        full = []
        for i in group:
            code = f"P{next(codes)}"
            key[code] = {"doc": i["doc"], "X": i["order"][0], "Y": i["order"][1]}
            full.append({"code": code, "document": document_text(i["doc"]),
                         "X": overview_text(i["doc"], i["order"][0]), "Y": overview_text(i["doc"], i["order"][1])})  # fmt: skip
        out_packs += by_size(full)
    assert sorted(v["doc"] for v in key.values()) == sorted(i["doc"] for i in items)
    write_packs("paired", out_packs, {"items": key, "identical": ties})
    return 0


def paired() -> int:
    """Per document: the arm both orders prefer, else a tie (a split, or tie in both)."""
    key = json.loads((JUDGE / "paired-key.json").read_text())
    got = answers("paired")
    assert sorted(got) == sorted(key["items"]), "a paired answer is missing or extra"
    votes: dict[str, list[str]] = {}
    for code, k in key["items"].items():
        pick = got[code]["better"]
        votes.setdefault(k["doc"], []).append(k[pick] if pick in ("X", "Y") else "tie")
    rows = {d: (v[0] if len(set(v)) == 1 else "tie") for d, v in votes.items()}
    rows |= {d: "tie (identical)" for d in key["identical"]}
    count = {w: sum(1 for v in rows.values() if v == w) for w in ("A", "B", "tie", "tie (identical)")}
    out = {"documents": len(rows), "count": count, "per_document": rows, "votes": votes}
    (HERE / "evidence-paired.json").write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(count))
    return 0


COMMANDS = {"gate": gate, "estimate": estimate, "final": final, "unseen": unseen, "forced": forced, "score": score,
            "leak": leak, "ledger": ledger, "classify": classify, "classify-unseen": lambda: classify("classify-unseen", UNSEEN_IDS), "classes": classes, "iterations": iterations, "readers": readers, "matchers": matchers,
            "standalone": standalone, "pairs": pairs, "paired": paired}  # fmt: skip

if __name__ == "__main__":
    match sys.argv[1:]:
        case ["iterate", label]:
            sys.exit(iterate(label))
        case [command] if command in COMMANDS:
            sys.exit(COMMANDS[command]())
        case _:
            raise SystemExit(__doc__)
