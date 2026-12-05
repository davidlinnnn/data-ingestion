"""#394's check of the budget's CHUNK_ROUNDS (stages/summary.py): how long a document's chunk
Activities take, in request times, when every request takes the same time and one worker passes
summary_requests_per_worker (16) requests at once, as cli.py's Bounded does. The DEV fake answers
(35-word sentences); no model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/394/rounds.py

Per shape (1 MB of #371's sizes.py generator; the first 40 chunks): the chunks run
summary_concurrency_per_document (4) at a time, as summarize.py's gate runs them, each request
holding one of 16 slots for UNIT seconds. Rounds = elapsed / UNIT, against the budget's
ceil(chunks / 4) x CHUNK_ROUNDS. "repaired": every sentence fails its first verify, as planned()
assumes. A second column has 64 slots (four workers' worth), so a round is never queued.
"""

import asyncio
import json
import math
import time

import tests.summary
from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.stages.summary import CHUNK_ROUNDS
from tests.summary import ITEM, answer, repairing_every, shaped

UNIT = 0.05
CHUNKS = 40
SHAPES = ((1200, "en"), (520, "en"), (5000, "en"), (1200, "zh"), (None, "en"))


async def elapsed(document: dict, slots: int, fake) -> float:
    gate, chunk_gate = asyncio.Semaphore(slots), asyncio.Semaphore(4)

    async def ask(_, request, parse):
        async with gate:
            await asyncio.sleep(UNIT)
        return parse(json.dumps(fake(request)))

    async def one(i: int) -> None:
        async with chunk_gate:
            await ds.chunk(json.loads(json.dumps(ds.excerpt(document, i))), ask)

    start = time.monotonic()
    await asyncio.gather(*(one(i) for i in range(min(CHUNKS, len(document["chunks"])))))
    return (time.monotonic() - start) / UNIT


async def main() -> None:
    tests.summary.WORDS_PER_SENTENCE = 35
    print("| Shape | Verifies at once per chunk (max) | Fake | Rounds, 16 slots | Rounds, 64 slots | "
          "Budgeted rounds |")  # fmt: skip
    print("|---|---|---|---|---|---|")
    for chars, lang in SHAPES:
        document = json.loads(json.dumps(ds.sections(ITEM, [shaped(10**6, chars, lang)])))
        sections = document["sections"]
        width = max(1 if isinstance(c, dict) else sum(bool(sections[i]["target"]) for i in c)
                    for c in document["chunks"][:CHUNKS])  # fmt: skip
        budgeted = math.ceil(min(CHUNKS, len(document["chunks"])) / 4) * CHUNK_ROUNDS
        for name, fake in (("plain", answer), ("repaired", repairing_every(answer))):
            r16, r64 = await elapsed(document, 16, fake), await elapsed(document, 64, fake)
            print(f"| {lang} {chars or 'no headings'} | {width} | {name} | {r16:.1f} | {r64:.1f} | "
                  f"{budgeted} |", flush=True)  # fmt: skip


if __name__ == "__main__":
    asyncio.run(main())
