"""#396's check that the budget's rounds bound what the plan sends in sequence: #394's rounds.py
method, on whole 20 MB documents, on a virtual clock. The DEV fake answers (35-word sentences),
every sentence failing its first verify, as planned() assumes; no model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/396/rounds.py [MB] [SHAPE ...]

Per shape (#371's sizes.py shapes, plus "mixed": sections of 520, 520, 520, 1,200, 5,000 and
20,000 characters in turn): tests.summary.timed() runs every chunk, summary_concurrency_per_document
(4) at a time as summarize.py's gate runs them, each request holding one of
summary_requests_per_worker (16) slots, as cli.py's Bounded does, for one time unit; then the
overview alone, 4 requests at once as run_overview's gate. The clock is virtual (VirtualLoop): a
sleep takes no wall time and the measured rounds are exact, so no row moves with the machine's
load. Columns: the chunks' measured rounds against #394's budgeted rounds (the control) and
summary.rounds(); the overview's measured rounds against its share of budgets() in request
times; the requests sent by step. Exits 1 when a measured count exceeds the new budget.
"""

import itertools
import json
import math
import sys

import tests.summary
from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.stages.summary import CHUNK_ROUNDS, budgets
from tests.summary import ITEM, VirtualLoop, answer, assembly, paragraphs, repairing_every, shaped
from tests.summary import timed

N, R = 4, 16  # summary_concurrency_per_document, summary_requests_per_worker
# budgets() in request times: one second a request, no floor
RUNTIME = {"summary_concurrency_per_document": N, "summary_requests_per_worker": R,
           "summary_s_per_request": 1, "summary_budget_s": 0}  # fmt: skip
SHAPES = {"1200": 1200, "5000": 5000, "20000": 20_000, "100000": 100_000, "none": None}
MIXED = (520, 520, 520, 1200, 5000, 20_000)


def mixed(total_bytes: int, lang: str) -> bytes:
    numbers, sections, size = itertools.count(1), [], 0
    while size < total_bytes:
        body = paragraphs(MIXED[len(sections) % len(MIXED)], lang, numbers)
        sections.append((f"{len(sections) + 1} Heading {len(sections) + 1}", body))
        size += sum(len(p.encode()) for p in body)
    return assembly(sections)


def rounds_394(chunks: int, chunk_requests: int) -> int:
    """#394's chunk rounds: the larger of CHUNK_ROUNDS and a chunk's mean at R / N at once."""
    mean = math.ceil(chunk_requests / chunks / (R / N))
    return math.ceil(chunks / N) * max(CHUNK_ROUNDS, mean)


async def main(mb: int, names: list[str]) -> int:
    tests.summary.WORDS_PER_SENTENCE = 35
    print("| Shape | Chunks | Planned chunk / overview requests | Chunk rounds: measured | "
          "#394's budgeted | New budgeted | Overview rounds: measured | Overview share | "
          "Chunks sent: map / verify / repair | Overview sent: reduce / verify / repair |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|---|")
    over = 0
    for lang in ("en", "zh"):
        for name in names:
            size = mb * 10**6
            inputs = mixed(size, lang) if name == "mixed" else shaped(size, SHAPES[name], lang)
            document = json.loads(json.dumps(ds.sections(ITEM, [inputs])))
            chunks = len(document["chunks"])
            chunk_requests, overview_requests = ds.planned(document)
            measured, overview, c, o = await timed(document, repairing_every(answer), R, N)
            budget, share = budgets(RUNTIME, chunks, chunk_requests, overview_requests)
            new = budget - share
            over += measured > new or overview > share
            print(f"| {lang} {name} | {chunks:,} | {chunk_requests:,} / {overview_requests:,} | "
                  f"{measured:,.0f} | {rounds_394(chunks, chunk_requests):,} | {new:,.0f} | "
                  f"{overview:,.0f} | {share:,.0f} | {c['map']:,} / {c['verify']:,} / "
                  f"{c['repair']:,} | {o['reduce']:,} / {o['verify']:,} / {o['repair']:,} |",
                  flush=True)  # fmt: skip
    print(f"rows past the new budget: {over}")
    return 1 if over else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    loop = VirtualLoop()
    try:
        sys.exit(loop.run_until_complete(main(int(args[0]) if args else 20, args[1:] or [*SHAPES, "mixed"])))
    finally:
        loop.close()
