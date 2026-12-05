"""#371's table of shapes and sizes: document-summary@3's three entry points (sections, chunk,
overview) run in process against the DEV fake of the summary model (tests/summary.py). No model
is called.

    PYTHONPATH=. uv run --frozen python docs/validation/371/sizes.py [MB ...]

For each size (default 1 5 20 MB of UTF-8 text), language (en, zh) and shape (sections of about
1,200, 5,000, 20,000 and 100,000 characters, or no heading): sections, chunks, requests per step,
the largest request in estimated tokens (size() / 2.6, #370's check_v3.py) and the overview's
sentences against its target. Exits 1 unless every row succeeds within 20,000 estimated tokens.

Control: the 1 MB English file without headings again, with a fake whose reduce sentences cite
every statement. Its largest request must exceed the bound: the measurement can see an
oversized request, and the bound above holds only for sentences that cite few sources (the
DEV fake cites one).
"""

import asyncio
import re
import sys
import time
from collections import Counter

from kp_canonicalization.methods import document_summary as ds
from tests.summary import answer, asking, prompt, run_method, shaped, step

CHARS_PER_TOKEN = 2.6
MAX_TOKENS = 20_000
SHAPES = (1200, 5000, 20_000, 100_000, None)


def citing_all(request: dict) -> dict:
    """The fake, except that each reduce sentence cites every statement."""
    body = answer(request)
    if step(request) == "reduce":
        count = len(re.findall(r"^\[\d+\] ", prompt(request), re.M))
        for sentence in body["sentences"]:
            sentence["sources"] = list(range(1, count + 1))
    return body


async def row(mb: int, lang: str, shape: int | None, answers=answer) -> bool:
    started = time.monotonic()
    sent: list[dict] = []
    inputs = shaped(mb * 1_000_000, shape, lang)
    document, output, record = await run_method(inputs, asking(sent, answers))
    largest = max(ds.size(prompt(r)) for r in sent) / CHARS_PER_TOKEN
    steps = Counter(step(r) for r in sent)
    ok = output.outcome == "success" and 0 < largest <= MAX_TOKENS
    overview = len(output.content["overview"]) if ok else 0
    split = sum("parts" in s for s in document["sections"])
    print(f"| {lang} | {mb} MB | {shape or 'no headings'} | {len(document['sections']):,} | "
          f"{split:,} | {len(document['chunks']):,} | {len(sent):,} | "
          f"{steps['map']:,} / {steps['verify']:,} / {steps['reduce']:,} | {largest:,.0f} | "
          f"{overview} / {record['overview']['target']} | {output.outcome} | "
          f"{time.monotonic() - started:.0f} s |", flush=True)  # fmt: skip
    return ok


async def main(sizes: list[int]) -> int:
    print("| Language | Size | Section chars | Sections | Split | Chunks | Requests | "
          "Map / verify / reduce | Largest request (tokens, est.) | Overview / target | "
          "Outcome | Run time |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    results = [await row(mb, lang, shape)
               for mb in sizes for lang in ("en", "zh") for shape in SHAPES]  # fmt: skip
    print(f"rows {len(results)}, within the bound and successful {sum(results)}")
    print("control, every reduce sentence citing every statement:")
    control = await row(1, "en", None, citing_all)
    print(f"control within the bound: {control} (expected False)")
    return 0 if all(results) and not control else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main([int(a) for a in sys.argv[1:]] or [1, 5, 20])))
