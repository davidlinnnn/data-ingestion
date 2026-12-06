"""#402's offline table at the 5 MB limit (5 x 2^20 bytes): #396's rounds.py method and #371's
largest-request check on whole documents of exactly that size, and the budget and due offset at
the draft profile's runtime. The DEV fake answers (35-word sentences), every sentence failing its
first verify, as planned() assumes; no model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py [one|every]

"one" (default): the fake's reduce sentences cite one statement each; "every": each cites every
statement it was given, the case that makes a check's evidence largest (#371). Per shape (#371's
ten shapes and #396's "mixed"), two tables:

1. rounds.py's table, column for column (latency.py reads it): the chunks' measured rounds on a
   virtual clock against #394's budgeted rounds (the control) and summary.rounds(); the
   overview's measured rounds against its share of budgets() in request times; the requests sent
   by step.
2. The budget and its overview share at the draft profile's runtime (budgets()), the due offset
   (budget + share + external_start_to_close_slack_s, as summarize.py's ChunkProgress.start sets
   due_at), the requests the overview Activity sent against the planned, and the largest request
   in estimated tokens (size() / 2.6, #370) against 20,000.

Exits 1 when a measured count exceeds its bound, the overview sends more than planned, or a
request passes 20,000 estimated tokens; and unless the negative control (#371's: the 1 MB file
without headings, "every", with the full-text check unbounded) passes 20,000, which shows the
measurement sees an oversized request.
"""

import importlib.util
import json
import sys
from pathlib import Path

import yaml

import tests.summary
from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.stages.summary import budgets
from tests.summary import ITEM, VirtualLoop, answer, citing_every_statement, prompt, repairing_every
from tests.summary import shaped, timed

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("rounds396", HERE.parent / "396/rounds.py")
assert _spec and _spec.loader
r396 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r396)

LIMIT = 5 * 2**20  # the draft profile's preflight.max_bytes
MAX_TOKENS, CHARS_PER_TOKEN = 20_000, 2.6
RUNTIME = yaml.safe_load((HERE.parents[2] / "tests/profiles/markdown-dev.yaml").read_text())["runtime"]
FAKES = {"one": answer, "every": citing_every_statement}


def document_of(inputs: bytes) -> dict:
    return json.loads(json.dumps(ds.sections(ITEM, [inputs])))


async def measure(document: dict, fake: str) -> tuple:
    largest = 0.0

    def recording(request: dict) -> dict:
        nonlocal largest
        largest = max(largest, ds.size(prompt(request)) / CHARS_PER_TOKEN)
        return replies(request)

    replies = repairing_every(FAKES[fake])
    measured, overview, c, o = await timed(document, recording, r396.R, r396.N)
    return measured, overview, c, o, largest


async def main(fake: str) -> int:
    tests.summary.WORDS_PER_SENTENCE = 35
    rows, failed = [], 0
    for lang in ("en", "zh"):
        for name in [*r396.SHAPES, "mixed"]:
            inputs = r396.mixed(LIMIT, lang) if name == "mixed" else shaped(LIMIT, r396.SHAPES[name], lang)
            document = document_of(inputs)
            chunks = len(document["chunks"])
            chunk_requests, overview_requests = ds.planned(document)
            measured, overview, c, o, largest = await measure(document, fake)
            bound, share = budgets(r396.RUNTIME, chunks, chunk_requests, overview_requests)
            budget, share_s = budgets(RUNTIME, chunks, chunk_requests, overview_requests)
            due = budget + share_s + RUNTIME["external_start_to_close_slack_s"]
            sent = sum(o.values())
            failed += (measured > bound - share or overview > share or sent > overview_requests
                       or not 0 < largest <= MAX_TOKENS)  # fmt: skip
            rows.append((f"{lang} {name}", chunks, chunk_requests, overview_requests, measured,
                         r396.rounds_394(chunks, chunk_requests), bound - share, overview, share,
                         c, o, budget, share_s, due, sent, largest))  # fmt: skip
            print(f"done {lang} {name}", file=sys.stderr, flush=True)
    print(f"fake: {fake}; main {LIMIT:,} bytes; summary_s_per_request "
          f"{RUNTIME['summary_s_per_request']}\n")
    print("| Shape | Chunks | Planned chunk / overview requests | Chunk rounds: measured | "
          "#394's budgeted | New budgeted | Overview rounds: measured | Overview share | "
          "Chunks sent: map / verify / repair | Overview sent: reduce / verify / repair |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        c, o = r[9], r[10]
        print(f"| {r[0]} | {r[1]:,} | {r[2]:,} / {r[3]:,} | {r[4]:,.0f} | {r[5]:,} | {r[6]:,.0f} | "
              f"{r[7]:,.0f} | {r[8]:,.0f} | {c['map']:,} / {c['verify']:,} / {c['repair']:,} | "
              f"{o['reduce']:,} / {o['verify']:,} / {o['repair']:,} |")  # fmt: skip
    print("\n| Shape | Budget s (overview share) | Budget h | Due offset s | Due offset h | "
          "Overview sent / planned | Largest request (tokens, est.) |")  # fmt: skip
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r[0]} | {r[11]:,.0f} ({r[12]:,.0f}) | {r[11] / 3600:.2f} | "
              f"{r[13]:,.0f} | {r[13] / 3600:.2f} | {r[14]:,} / {r[3]:,} | {r[15]:,.0f} |")  # fmt: skip
    # negative control: without the statements path a sentence citing everything is unbounded
    full_text = ds.FULL_TEXT_CHUNKS
    ds.FULL_TEXT_CHUNKS = 10**6  # type: ignore[misc]
    control = document_of(shaped(10**6, None, "en"))
    *_, largest = await measure(control, "every")
    ds.FULL_TEXT_CHUNKS = full_text  # type: ignore[misc]
    print(f"\nrows past a bound: {failed}; control (1 MB, no headings, every, full text unbounded): "
          f"largest request {largest:,.0f} tokens, past {MAX_TOKENS:,}: {largest > MAX_TOKENS} "
          "(expected True)")  # fmt: skip
    return 1 if failed or largest <= MAX_TOKENS else 0


if __name__ == "__main__":
    loop = VirtualLoop()
    try:
        sys.exit(loop.run_until_complete(main(sys.argv[1] if len(sys.argv) > 1 else "one")))
    finally:
        loop.close()
