"""#400: both Picture Interpretation methods alone on a sample, every DEV request metered by #352's
meter (docs/validation/352/run.py, imported; its ledger, port and cap replaced by this ticket's).

    set -a; . ~/.config/kp-dev/anthropic.env; set +a       # send only
    .venv/bin/python docs/validation/400/run.py estimate
    .venv/bin/python docs/validation/400/run.py selftest
    .venv/bin/python docs/validation/400/run.py send LINE SET LABEL [--old] [--fake]

SET    pilot    the in-sample images the prompt is tried on (plan.md § Pilot)
       gold     #351's gold sample: every chart and map, #352's 4 failed descriptions, its one
                figure_type miss, and 20 more drawn with seed 400 (plan.md § Sample)
       heldout  the 20 self-made images of make_heldout.py and 7 of #391's held-out images
       pdf      t4's 18 gold pictures of #84 (picture-interpretation, page and crop)
LINE   the budget line the requests are counted on (estimate.json): pilot, gold, heldout,
       heldout-old, pdf; the meter refuses once the ledger reaches CAP_USD, or once a line has
       spent OVERRUN times its estimate
LABEL  the answers' folder, DATA/answers/LABEL/; an answer already there for the same request
       and model is kept and not sent again
--old  the methods as validated by #352 (git show BASE), for the old-prompt control
--fake the meter answers with tests/vlm.py's canned answers into DATA/dry, nothing is sent

estimate   estimate.json: per line, requests and tokens from measured rows (#352's ledger by
           image sha256, #211's answers by label) or #353's pixel tier, plus PROMPT_ALLOWANCE
selftest   the meter's refusals checked against a ledger at the cap and a line over its guard,
           without a request
"""

import asyncio
import hashlib
import importlib.util
import json
import random
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r352 = load("run352", REPO / "docs/validation/352/run.py")

import httpx  # noqa: E402

from kp_canonicalization.identity import canonical_json  # noqa: E402
from kp_canonicalization.methods import InvalidOutput  # noqa: E402
from kp_canonicalization.methods import picture_interpretation as pdf  # noqa: E402
from kp_canonicalization.methods import standalone_picture_interpretation as spi  # noqa: E402
from kp_canonicalization.ports.inference import OpenAIChat, ServiceUnavailable  # noqa: E402

DATA = Path.home() / "kp-data/400"
LEDGER = DATA / "ledger.jsonl"
CAP_USD = 3.0  # the ticket's hard cap on the DEV model for everything
METER_PORT = 8400  # #352's 8364 may be taken by a parallel session reusing that harness
BASE = "9e2d1c84"  # dev before #400: the prompts #352 validated
SEED = 400
PROMPT_ALLOWANCE = 400  # input tokens per request for the rule text added by #400 (plan.md)
GOLD_CORPUS = Path.home() / "kp-data/markdown-corpus"
PDF_INPUTS = Path.home() / "archive/data-ingestion-153-untracked/docs/research/d3-quality-check-2026-11-02/inputs"
T4_TARGETS = REPO / "docs/validation/80/t4-accuracy/targets.json"
R211 = Path.home() / "archive/research/211-chart-roles/run1/alone"
HELDOUT = HERE / "heldout"
HELDOUT_IMAGES = DATA / "heldout"
REUSED = Path.home() / "kp-data/figure-type-heldout"
# #391's held-out images with a scale bar or a curve with a peak (manifest "what"), not used to
# write #400's rule
REUSED_FILES = ("batch-a/a10.png", "batch-b/b15.png", "batch-a/a18.jpg", "batch-b/b24.jpg",
                "batch-b/b11.png", "batch-a/a22.png", "batch-b/b23.png")  # fmt: skip
FAILED_DESCRIPTIONS = (
    ("s04-litho-cd-spc", "assets/line-space-topdown.jpg"),
    ("s03-wafer-defect-review", "assets/sem-bridge.jpg"),
    ("s07-fab-it-oncall", "assets/monitoring-dashboard-en.png"),
    ("p10-k8s-dashboard-zh", "images/docs/ui-dashboard.png"),
)
FIGURE_TYPE_MISS = ("p05-argocd-getting-started", "docs/assets/create-app.png")
PILOT_MD = (
    ("s07-fab-it-oncall", "assets/latency-p95.png"),
    ("s07-fab-it-oncall", "assets/queue-backlog.png"),
    ("s01-etch-daily-check", "assets/leak-rate-trend.png"),
    ("s04-litho-cd-spc", "assets/cd-histogram.png"),
    *FAILED_DESCRIPTIONS,
)
PILOT_PDF = (17, 21)  # #84 gold indexes: the numeric axes with panels the rule must not move

# #352's meter, pointed at this ticket's ledger, port and cap. rows() binds its ledger as a
# default argument, so it is replaced, not only LEDGER.
r352.DATA, r352.LEDGER, r352.CAP_USD = DATA, LEDGER, CAP_USD
r352.METER_PORT, r352.METER = METER_PORT, f"http://127.0.0.1:{METER_PORT}"
r352.rows = lambda path=LEDGER: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
Meter = r352.Meter


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def old(module) -> types.ModuleType:
    """The package as it was at BASE, loaded from git under another name."""
    import subprocess

    path = Path(module.__file__).relative_to(REPO)
    source = subprocess.run(["git", "show", f"{BASE}:{path}"], cwd=REPO, check=True,
                            capture_output=True, text=True).stdout  # fmt: skip
    found = types.ModuleType(f"old_{module.__name__.rsplit('.', 1)[1]}")
    exec(compile(source, f"{BASE}:{path}", "exec"), found.__dict__)
    return found


# --- the sample --------------------------------------------------------------------------------


def gold_items() -> list[dict]:
    score352 = load("score352", REPO / "docs/validation/352/score.py")
    return score352.gold()  # asserts #351's sha256


def md_item(g: dict) -> dict:
    root = r352.r353.documents()
    where = {d["id"]: d["root"] for d in root}[g["doc"]]
    return {"id": f"{g['doc']}/{g['path']}", "method": "standalone", "files": [where / g["path"]],
            "sha256": [g["sha256"]], "figure_type": g["figure_type"]}  # fmt: skip


def gold_sample() -> list[dict]:
    """Every chart and map, #352's 4 failed descriptions and its figure_type miss, then 20 of the
    rest drawn with seed 400 from the gold's order."""
    items = gold_items()
    fixed = {(g["doc"], g["path"]) for g in items if g["figure_type"] in ("chart", "map")}
    fixed |= set(FAILED_DESCRIPTIONS) | {FIGURE_TYPE_MISS}
    rest = [g for g in items if (g["doc"], g["path"]) not in fixed]
    drawn = random.Random(SEED).sample(rest, 20)
    chosen = [g for g in items if (g["doc"], g["path"]) in fixed] + drawn
    return [md_item(g) | {"group": "random" if g in drawn else "fixed"} for g in chosen]


def heldout() -> list[dict]:
    manifest = json.loads((HELDOUT / "manifest.json").read_text())
    own = [{"id": f"heldout/{name}", "method": "standalone", "files": [HELDOUT_IMAGES / name],
            "sha256": [digest], "gold": json.loads((HELDOUT / f"{Path(name).stem}.json").read_text())}
           for name, digest in manifest.items()]  # fmt: skip
    reused = json.loads((REUSED / "manifest.json").read_text())["batches"]
    by_file = {x["file"]: x for batch in reused.values() for x in batch}
    return own + [{"id": f"heldout391/{f}", "method": "standalone", "files": [REUSED / f],
                   "sha256": [by_file[f]["sha256"]], "gold": {"kind": "description", "what": by_file[f]["what"],
                                                               "licence": by_file[f]["licence"]}}
                  for f in REUSED_FILES]  # fmt: skip


def pdf_sample() -> list[dict]:
    targets = [t for t in json.loads(T4_TARGETS.read_text()) if t["kind"] == "picture" and t["matched"]]
    return [{"id": t["label"], "method": "pdf", "gold_index": t["gold_index"], "item": t["item"],
             "files": [PDF_INPUTS / f"{r['sha256']}.png" for r in t["item"]["input_refs"]],
             "sha256": [r["sha256"] for r in t["item"]["input_refs"]]} for t in targets]  # fmt: skip


def pilot() -> list[dict]:
    items = {(g["doc"], g["path"]): g for g in gold_items()}
    return [md_item(items[k]) for k in PILOT_MD] + [p for p in pdf_sample() if p["gold_index"] in PILOT_PDF]


SETS = {"pilot": pilot, "gold": gold_sample, "heldout": heldout, "pdf": pdf_sample}


def inputs_of(entry: dict) -> list[bytes]:
    found = [p.read_bytes() for p in entry["files"]]
    assert [sha(b) for b in found] == entry["sha256"], entry["id"]
    return found


# --- sending ------------------------------------------------------------------------------------


async def send(line: str, name: str, label: str, use_old: bool, fake: bool) -> int:
    methods = {"standalone": spi, "pdf": pdf}
    if use_old:
        methods = {k: old(m) for k, m in methods.items()}
    entries = SETS[name]()
    folder = DATA / ("dry" if fake else "") / "answers" / label
    folder.mkdir(parents=True, exist_ok=True)
    Meter.fake, Meter.phase, Meter.doc = fake, line, None
    Meter.budgets = budgets()
    if not fake:
        r352.r353.dev_key()
    server = r352.serve_meter()
    gate = asyncio.Semaphore(4)
    try:
        async with httpx.AsyncClient() as http:
            chat = OpenAIChat(http, r352.METER, {}, r352.MODEL, 10, 300)

            async def one(entry: dict) -> str:
                method = methods[entry["method"]]
                item = entry.get("item", {})
                data = inputs_of(entry)
                request = method.request(item, data)
                path = folder / (entry["id"].replace("/", "__") + ".json")
                found = {"id": entry["id"], "params_digest": sha(canonical_json(request)),
                         "prompt_sha256": sha(request["messages"][0]["content"].encode())}
                kept = json.loads(path.read_text()) if path.exists() else {}
                if kept.get("params_digest") == found["params_digest"] and kept.get("model") == chat.model:
                    return "kept"
                async with gate:
                    if reason := r352.stop_reason():
                        return f"skipped: {reason}"
                    Meter.doc = entry["id"]
                    try:
                        answer = await chat.complete(request)
                    except ServiceUnavailable as exc:
                        path.write_text(json.dumps(found | {"error": exc.reason}, indent=1) + "\n")
                        return f"error {exc.reason}"
                    except Exception as exc:  # a refusal (403) or a rejected request: recorded
                        path.write_text(json.dumps(found | {"error": type(exc).__name__}, indent=1) + "\n")
                        return f"error {type(exc).__name__}"
                found |= {"model": chat.model, "usage": answer.usage, "content": answer.content}
                try:
                    output = method.parse(item, data, answer.content or "")
                    found["parsed"] = {"outcome": output.outcome, "content": output.content}
                except InvalidOutput as exc:
                    found["parsed"] = {"outcome": "invalid", "reason": exc.reason}
                path.write_text(json.dumps(found, indent=1, ensure_ascii=False) + "\n")
                return found["parsed"]["outcome"]

            results = await asyncio.gather(*(one(e) for e in entries))
    finally:
        server.shutdown()
    summary = {r: results.count(r) for r in set(results)}
    spent = round(sum(r["usd"] for r in r352.rows(r352.Meter.ledger())), 4)
    print(json.dumps({"set": name, "label": label, "line": line, "results": summary,
                      "ledger_usd": spent, "refused": len(Meter.refused)}))  # fmt: skip
    return 0 if not Meter.refused else 1


def budgets() -> dict[str, float]:
    return json.loads((HERE / "estimate.json").read_text())["budget_usd"]


# --- the estimate --------------------------------------------------------------------------------


def estimate() -> int:
    """Per request: #352's measured tokens for a gold image (its ledger rows by image sha256),
    #211's run-1 tokens for a PDF target, #353's pixel-tier mean for any other image; each plus
    PROMPT_ALLOWANCE input tokens. Pilot: 3 rounds of the pilot set."""
    measured = {}
    for r in r352.rows(Path.home() / "kp-data/352/ledger.jsonl"):
        if r.get("line") == "workflow:vlm" and r["images"]:
            measured[r["images"][0]] = (r["prompt_tokens"], r["completion_tokens"])
    pdf_measured = {}
    for p in R211.glob("*.json"):
        a = json.loads(p.read_text())
        if a.get("usage"):
            pdf_measured[a["label"]] = (a["usage"]["prompt_tokens"], a["usage"]["completion_tokens"])

    def tokens(entry: dict) -> tuple[float, float]:
        if entry["method"] == "pdf":
            got = pdf_measured[entry["id"]]
        elif entry["sha256"][0] in measured:
            got = measured[entry["sha256"][0]]
        else:
            from PIL import Image

            with Image.open(entry["files"][0]) as image:
                w, h = image.size
            tier = r352.VLM_TIERS[r352.r353.tier(w * h / 1e6)]
            got = (tier["input"]["mean"] + r352.PROMPT_GROWTH, tier["output"]["mean"])
        return got[0] + PROMPT_ALLOWANCE, got[1]

    lines = {"pilot": pilot() * 3, "gold": gold_sample(), "heldout": heldout(),
             "heldout-old": heldout(), "pdf": pdf_sample()}  # fmt: skip
    out = {}
    for name, entries in lines.items():
        t = [tokens(e) for e in entries]
        tin, tout = sum(x[0] for x in t), sum(x[1] for x in t)
        out[name] = {"requests": len(entries), "input": round(tin), "output": round(tout),
                     "usd": round(r352.usd(tin, tout), 4),
                     "measured": sum(e["method"] == "pdf" or e["sha256"][0] in measured for e in entries)}  # fmt: skip
    total = round(sum(v["usd"] for v in out.values()), 4)
    result = {"lines": out, "budget_usd": {k: v["usd"] for k, v in out.items()}, "total_usd": total,
              "stops_at_usd": {k: round(r352.OVERRUN * v["usd"], 4) for k, v in out.items()},
              "cap_usd": CAP_USD, "prompt_allowance_tokens": PROMPT_ALLOWANCE,
              "sample": {k: [e["id"] for e in v()] for k, v in SETS.items()}}  # fmt: skip
    (HERE / "estimate.json").write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: result[k] for k in ("budget_usd", "total_usd", "stops_at_usd")}))
    return 0


def selftest() -> int:
    """The meter refuses at the cap and over a line's guard, and passes below both."""
    saved = (r352.rows, Meter.fake, Meter.budgets)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.jsonl"
            r352.rows = lambda path=ledger: [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
            Meter.fake, Meter.budgets = False, {"gold": 1.0, "pdf": 0.5}
            assert Meter.refusal("gold") is None, "an empty ledger is refused"
            assert "no estimate" in Meter.refusal("other")
            ledger.write_text(json.dumps({"line": "pdf", "usd": 0.76}) + "\n")
            assert "over 1.5" in Meter.refusal("pdf") and Meter.refusal("gold") is None
            ledger.write_text(json.dumps({"line": "gold", "usd": CAP_USD}) + "\n")
            assert "the cap is" in Meter.refusal("pdf")
    finally:
        r352.rows, Meter.fake, Meter.budgets = saved
    assert r352.CAP_USD == CAP_USD and r352.LEDGER == LEDGER and r352.METER.endswith(str(METER_PORT))
    print("selftest: refusals at the cap and over a line's guard, none below")
    return 0


def main(argv: list[str]) -> int:
    command, *rest = argv
    if command == "estimate":
        return estimate()
    if command == "selftest":
        return selftest()
    if command == "send":
        line, name, label = rest[:3]
        return asyncio.run(send(line, name, label, "--old" in rest, "--fake" in rest))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
