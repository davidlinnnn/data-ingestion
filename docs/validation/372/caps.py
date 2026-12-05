"""#372's offline table of the summary's request cap: the cap from the plan beside the earlier one
and the requests sent. No model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/372/caps.py papers SECTIONS_JSON...
    PYTHONPATH=. uv run --frozen python docs/validation/372/caps.py shapes [MB ...]

papers: each argument a stored sections.json of #199's runs with its record.json beside it, read
as #370's check_v3.py reads them. Per paper: sections, chunks (document-summary@3's), the cap
before #372 (40 x sections + 20), the cap now (request_cap.per_planned_request x planned() + 20)
and the requests the stored run sent (document-summary@2, the DEV model). Exits 1 when any
paper's cap is lower than before.

shapes: #371's sizes.py shapes (MB default 1 20, en and zh, sections of 1,200 to 100,000
characters or no heading) with the DEV fake at 35-word sentences: the cap beside the requests
sent by the chunk Activities and the overview Activity, and the budget. Exits 1 when a shape
sends more than its cap.
"""

import asyncio
import copy
import json
import sys
from pathlib import Path

import yaml

import tests.summary
from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.stages import SummaryPlan
from kp_canonicalization.stages.summary import budgets
from tests.summary import ITEM, answer, asking, shaped

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "docs/research/summary-scaling-2026-12-05"))
from check_v3 import load  # noqa: E402

RUNTIME = yaml.safe_load((REPO / "tests/profiles/markdown-dev.yaml").read_text())["runtime"]
SHAPES = (1200, 5000, 20_000, 100_000, None)


def cap(document: dict) -> tuple[int, int]:
    """(planned requests, the cap from them)."""
    planned = sum(ds.planned(document))
    settings = RUNTIME["request_cap"]
    return planned, settings["per_planned_request"] * planned + settings["extra"]


def papers(paths: list[str]) -> int:
    print("| Paper | Sections | Chunks | Cap before #372 | Planned requests | Cap | Sent (@2) |")
    print("|---|---|---|---|---|---|---|")
    lower = 0
    for path in paths:
        name = path.split("/documents/")[-1].split("/")[0]
        document, record = load(path), load(path.rsplit("/", 1)[0] + "/record.json")
        document = {**document, "sections": copy.deepcopy(document["sections"])}
        document["chunks"] = ds.chunked(document["sections"])
        planned, now = cap(document)
        before = 40 * len(document["sections"]) + 20
        sent = sum(step["calls"] for step in record["steps"].values())
        lower += now < before
        print(f"| {name} | {len(document['sections'])} | {len(document['chunks'])} | {before:,} | "
              f"{planned:,} | {now:,} | {sent} |")  # fmt: skip
    print(f"papers {len(paths)}, cap lower than before: {lower}")
    return 1 if lower or not paths else 0


async def shapes(sizes: list[int]) -> int:
    tests.summary.WORDS_PER_SENTENCE = 35  # what the map prompt asks for
    print("| Language | Size | Section chars | Sections | Chunks | Cap before #372 | Cap | Sent by "
          "chunks / overview | Budget s (overview share) |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|")
    over = 0
    for mb in sizes:
        for lang in ("en", "zh"):
            for shape in SHAPES:
                document = json.loads(json.dumps(ds.sections(ITEM, [shaped(mb * 10**6, shape, lang)])))
                sent: list[dict] = []
                ask = asking(sent, answer)
                count = len(document["chunks"])
                chunks = [await ds.chunk(ds.excerpt(document, i), ask) for i in range(count)]
                by_chunks = len(sent)
                output, _ = await ds.overview(document, chunks, ask)
                assert output.outcome == "success"
                _, now = cap(document)
                plan = SummaryPlan("i", "k", None, count, None, *ds.planned(document))
                budget, share = budgets(RUNTIME, plan.chunks, plan.overview_requests)
                over += len(sent) > now
                print(f"| {lang} | {mb} MB | {shape or 'no headings'} | {len(document['sections']):,} "
                      f"| {count:,} | {40 * len(document['sections']) + 20:,} | {now:,} | "
                      f"{by_chunks:,} / {len(sent) - by_chunks:,} | {budget:,.0f} ({share:,.0f}) |",
                      flush=True)  # fmt: skip
    print(f"shapes past their cap: {over}")
    return 1 if over else 0


if __name__ == "__main__":
    match sys.argv[1:2]:
        case ["papers"]:
            sys.exit(papers(sys.argv[2:]))
        case ["shapes"]:
            sys.exit(asyncio.run(shapes([int(a) for a in sys.argv[2:]] or [1, 20])))
    raise SystemExit(__doc__)
