"""#371's table of shapes and sizes: document-summary@3's three entry points (sections, chunk,
overview) run in process against the DEV fake of the summary model (tests/summary.py). No model
is called.

Sizes here are decimal (MB x 10^6 bytes); #402's shapes.py checks the 5 x 2^20-byte limit.

    PYTHONPATH=. uv run --frozen python docs/validation/371/sizes.py [--words N] [MB ...]

--words sets the fake's sentence length in words (default its own 12; the map prompt asks for
about 35).

For each size (default 1 5 20 MB of UTF-8 text), language (en, zh) and shape (sections of about
1,200, 5,000, 20,000 and 100,000 characters, or no heading), twice: with the fake whose reduce
sentences cite one statement each ("one"), and with one whose reduce sentences cite every
statement they were given ("every"), the case that makes a check's evidence largest.

Per row: sections, split sections, chunks, requests (and those the overview Activity sends),
estimated input tokens (size() / 2.6, #370's check_v3.py), the largest request, the overview's
sentences against its target, and the section ids one overview sentence gives as evidence (max
and median). Exits 1 unless every row succeeds within 20,000 estimated tokens, and unless the
control (the 1 MB file without headings, "every", with the full-text check unbounded) exceeds it,
which shows the measurement sees an oversized request.
"""

import asyncio
import json
import statistics
import sys
from collections import Counter

from kp_canonicalization.methods import document_summary as ds
import tests.summary
from tests.summary import ITEM, answer, asking, citing_every_statement, prompt, shaped, step

CHARS_PER_TOKEN = 2.6
MAX_TOKENS = 20_000
SHAPES = (1200, 5000, 20_000, 100_000, None)
FAKES = {"one": answer, "every": citing_every_statement}


def tokens(request: dict) -> float:
    return ds.size(prompt(request)) / CHARS_PER_TOKEN


async def row(mb: int, lang: str, shape: int | None, fake: str) -> bool:
    sent: list[dict] = []
    ask = asking(sent, FAKES[fake])
    inputs = shaped(mb * 1_000_000, shape, lang)
    document = json.loads(json.dumps(ds.sections(ITEM, [inputs])))
    chunks = [await ds.chunk(ds.excerpt(document, i), ask) for i in range(len(document["chunks"]))]
    before = len(sent)
    output, record = await ds.overview(document, chunks, ask)
    largest = max(map(tokens, sent))
    ok = output.outcome == "success" and 0 < largest <= MAX_TOKENS
    steps = Counter(step(r) for r in sent)
    overview = output.content["overview"] if output.outcome == "success" else []
    evidence = [len(o["evidence"]) for o in overview] or [0]
    split = sum("parts" in s for s in document["sections"])
    print(f"| {lang} | {mb} MB | {shape or 'no headings'} | {fake} | "
          f"{len(document['sections']):,} | {split:,} | {len(document['chunks']):,} | "
          f"{len(sent):,} | {steps['map']:,} / {steps['verify']:,} / {steps['repair']:,} / "
          f"{steps['reduce']:,} | {len(sent) - before:,} | {sum(map(tokens, sent)) / 1e6:.2f}M | "
          f"{largest:,.0f} | {len(overview)} / {record['overview']['target']} | "
          f"{max(evidence):,} / {statistics.median(evidence):,g} | {output.outcome} |",
          flush=True)  # fmt: skip
    return ok


async def main(sizes: list[int]) -> int:
    print("| Language | Size | Section chars | Fake cites | Sections | Split | Chunks | Requests | "
          "Map / verify / repair / reduce | In the overview Activity | Input tokens (est.) | "
          "Largest request (tokens, est.) | Overview / target | Evidence ids per overview "
          "sentence (max / median) | Outcome |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    results = [await row(mb, lang, shape, fake)
               for mb in sizes for lang in ("en", "zh") for shape in SHAPES
               for fake in FAKES]  # fmt: skip
    print(f"rows {len(results)}, within the bound and successful {sum(results)}")
    # negative control: without the statements path a sentence citing everything is unbounded
    ds.FULL_TEXT_CHUNKS = 10**6  # type: ignore[misc]
    print("control, full text whatever its size:")
    control = await row(1, "en", None, "every")
    print(f"control within the bound: {control} (expected False)")
    return 0 if all(results) and not control else 1


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--words"]:
        tests.summary.WORDS_PER_SENTENCE = int(args[1])
        args = args[2:]
    sys.exit(asyncio.run(main([int(a) for a in args] or [1, 5, 20])))
