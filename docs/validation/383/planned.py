"""#383's table of planned against sent requests: #371's sizes.py shapes (en and zh, sections of
1,200 to 100,000 characters or no heading) with the DEV fake at 35-word sentences, in process. No
model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/383/planned.py [MB ...]

Per shape (default 1 and 20 MB) and fake: the requests the chunk Activities and the overview
Activity send beside planned(). Fakes: "one" and "every" (sizes.py's two citation modes: each
reduce sentence cites one statement, or every statement it was given), and the same two with
every sentence failing its first verify, so every sentence is repaired once and its rewrite
verified ("one-repair", "every-repair"), which planned() assumes. Exits 1 when the overview
Activity sends more than planned in any row.
"""

import asyncio
import json
import sys

import tests.summary
from kp_canonicalization.methods import document_summary as ds
from tests.summary import ITEM, answer, asking, citing_every_statement, repairing_every, shaped

SHAPES = (1200, 5000, 20_000, 100_000, None)
FAKES = {
    "one": lambda: answer,
    "every": lambda: citing_every_statement,
    "one-repair": lambda: repairing_every(answer),
    "every-repair": lambda: repairing_every(citing_every_statement),
}


async def main(sizes: list[int]) -> int:
    tests.summary.WORDS_PER_SENTENCE = 35  # what the map prompt asks for
    print("| Language | Size | Section chars | Fake | Chunks: sent / planned | "
          "Overview: sent / planned |")  # fmt: skip
    print("|---|---|---|---|---|---|")
    over = 0
    for mb in sizes:
        for lang in ("en", "zh"):
            for shape in SHAPES:
                inputs = shaped(mb * 10**6, shape, lang)
                for fake, make in FAKES.items():
                    sent: list[dict] = []
                    ask = asking(sent, make())
                    document = json.loads(json.dumps(ds.sections(ITEM, [inputs])))
                    chunks = [await ds.chunk(ds.excerpt(document, i), ask)
                              for i in range(len(document["chunks"]))]  # fmt: skip
                    by_chunks = len(sent)
                    output, _ = await ds.overview(document, chunks, ask)
                    assert output.outcome == "success" and len(sent) > by_chunks > 0
                    planned_chunks, planned_overview = ds.planned(document)
                    over += len(sent) - by_chunks > planned_overview
                    print(f"| {lang} | {mb} MB | {shape or 'no headings'} | {fake} | "
                          f"{by_chunks:,} / {planned_chunks:,} | "
                          f"{len(sent) - by_chunks:,} / {planned_overview:,} |", flush=True)  # fmt: skip
    print(f"rows where the overview sends more than planned: {over}")
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main([int(a) for a in sys.argv[1:]] or [1, 20])))
