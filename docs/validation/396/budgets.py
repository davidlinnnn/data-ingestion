"""#396's budgets and due times before and after: #394's formula at 2.4 s a request against
budgets() with the draft profiles' runtime, for #199's 21 papers, #351's 20 Markdown documents,
#375's 277 KB document and the ten 20 MB shapes of #371's generator. The plans are this tree's
sections() and planned(); no request is sent.

    PYTHONPATH=. uv run --frozen python docs/validation/396/budgets.py [SENTENCE_SIZE]

SENTENCE_SIZE, when given, replaces the method's (403 since #394) for planned()'s overview count, to
show what it moves; nothing else changes.

The due time is the offset of `due_at` from the summary's start: budget + overview share +
external_start_to_close_slack_s (summarize.py's ChunkProgress.start). "Formula" is the new budget
without the summary_budget_s floor; "Elapsed" is #375's real run of the document, where it has one.
Exits 1 when an elapsed time exceeds its formula value. Inputs outside git: #199's stored
assemblies and #375's data (docs/validation/375/run.py's PILOT2 and DATA), the public corpus
documents (#351's README).
"""

import importlib.util
import json
import math
import sys
from pathlib import Path

import yaml

from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.methods.markdown_parse import summary_document
from kp_canonicalization.stages.summary import budgets
from tests.summary import ITEM, shaped

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
spec = importlib.util.spec_from_file_location("run375", REPO / "docs/validation/375/run.py")
run375 = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
spec.loader.exec_module(run375)  # type: ignore[union-attr]

PROFILES = REPO / "tests/profiles"
# #375's real runs: item 4 and item 5's six papers (results.json "seconds")
ELAPSED = {"277 KB manual": 144.9, "1": 37.2, "3": 33.2, "20": 77.0, "2": 26.0, "4": 49.1, "6": 51.3}


def before(runtime: dict, chunks: int, chunk_requests: int, overview_requests: int):
    """#394's budgets() at 2.4 s a request (the control)."""
    s, n = 2.4, runtime["summary_concurrency_per_document"]
    overview = math.ceil(overview_requests / n) * s
    rounds = max(4, math.ceil(chunk_requests / max(chunks, 1) / (runtime["summary_requests_per_worker"] / n)))
    return max(runtime["summary_budget_s"], math.ceil(chunks / n) * rounds * s + overview), overview


def row(name: str, document: dict, runtime: dict) -> bool:
    chunks = len(document["chunks"])
    planned = ds.planned(document)
    slack = runtime["external_start_to_close_slack_s"]
    old, old_share = before(runtime, chunks, *planned)
    new, share = budgets(runtime, chunks, *planned)
    formula = budgets({**runtime, "summary_budget_s": 0}, chunks, *planned)[0]
    elapsed = ELAPSED.get(name)
    print(f"| {name} | {chunks:,} | {planned[0]:,} / {planned[1]:,} | {old:,.0f} ({old_share:,.0f}) | "
          f"{new:,.0f} ({share:,.0f}) | {old + old_share + slack:,.0f} | {new + share + slack:,.0f} | "
          f"{formula:,.0f} | {'-' if elapsed is None else elapsed} |", flush=True)  # fmt: skip
    return elapsed is not None and elapsed > formula


def header(title: str) -> None:
    print(f"\n{title}\n")
    print("| Document | Chunks | Planned chunk / overview | Budget s (overview share): before | after | "
          "Due offset s: before | after | Formula s | Elapsed s |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|")


def markdown(main: bytes) -> dict:
    assembly = json.dumps({"document": summary_document(markdown_parse.parse(main))}).encode()
    return json.loads(json.dumps(ds.sections(None, [assembly])))


def main() -> int:
    if len(sys.argv) > 1:
        ds.SENTENCE_SIZE = int(sys.argv[1])
    pdf = yaml.safe_load((PROFILES / "paper-pdf-dev.yaml").read_text())["runtime"]
    md = yaml.safe_load((PROFILES / "markdown-dev.yaml").read_text())["runtime"]
    print(f"summary_s_per_request: {md['summary_s_per_request']} (paper-pdf: {pdf['summary_s_per_request']})")
    over = 0
    header("#199's papers")
    papers = run375.papers()
    for paper in sorted(papers, key=lambda p: (not p.isdigit(), int(p) if p.isdigit() else 0)):
        over += row(paper, run375.paper_document(paper), pdf)
    header("#351's Markdown corpus and #375's 277 KB document")
    docs = json.loads((REPO / "docs/validation/351/manifest.json").read_text())["documents"]
    for d in docs:
        local = REPO / "docs/validation/351/corpus" / d["id"]
        root = local if local.exists() else Path.home() / "kp-data/markdown-corpus" / d["id"]
        over += row(d["id"], markdown((root / d["main"]).read_bytes()), md)
    over += row("277 KB manual", markdown((run375.DATA / "item4/MANUAL.txt").read_bytes()), md)
    header("20 MB shapes")
    for lang in ("en", "zh"):
        for chars in (1200, 5000, 20_000, 100_000, None):
            document = json.loads(json.dumps(ds.sections(ITEM, [shaped(20 * 10**6, chars, lang)])))
            row(f"{lang} {chars or 'no headings'}", document, md)
    print(f"\nelapsed past the formula: {over}")
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
