"""#383's offline check against #199's 21 stored documents: which requests change, by step, and
the request cap and budget planned() gives. The DEV fake of the summary model (tests/summary.py)
answers; no model is called.

    PYTHONPATH=<tree> uv run --frozen python docs/validation/383/changes_199.py digest OUT_JSON ASSEMBLY...
    PYTHONPATH=. uv run --frozen python docs/validation/383/changes_199.py compare BEFORE_JSON AFTER_JSON

digest: for each ASSEMBLY, a stored assembly.json of #199's runs, the summary's three entry points of the tree
on PYTHONPATH (run it once on the tree before the change, once after), with per step the number
of requests and the sha256 of their JSON, and planned(), the cap (paper-pdf-dev.yaml's
request_cap) and the budget. A step is known by when it is sent: map, verify and repair in the
chunks; section reduce, verify and repair in the overview Activity before its first overview
reduce; then overview condense (every overview reduce but the last) with its condense verify and
repair; the last overview reduce; overview verify and repair after it.

compare: the documents and steps whose requests differ, and per document the cap and budget
before and after. Exits 1 when a cap is lower than before.
"""

import asyncio
import glob
import hashlib
import json
import sys
from pathlib import Path

import yaml

from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.stages.summary import budgets
from tests.summary import ITEM, answer, prompt, step

sys.path.insert(0, str(Path(__file__).parents[2] / "research/summary-scaling-2026-12-05"))
from check_v3 import load as load_inline  # noqa: E402

RUNTIME = yaml.safe_load(
    (Path(__file__).parents[3] / "tests/profiles/paper-pdf-dev.yaml").read_text()
)["runtime"]


def load(path: str) -> dict:
    """A stored object: a part.1 is MinIO's bitrot stream, a 32-byte hash before each 1 MiB; a
    small one is inline in xl.meta (check_v3.py)."""
    parts = glob.glob(glob.escape(path) + "/*/part.1")
    if not parts:
        return load_inline(path)
    raw = Path(parts[0]).read_bytes()
    return json.loads(b"".join(raw[i + 32 : i + 32 + 2**20] for i in range(0, len(raw), 32 + 2**20)))


def labelled(sent: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """(step, request) with the overview Activity's steps named by when they were sent."""
    reduces = [i for i, (phase, r) in enumerate(sent) if phase == "overview" and step(r) == "reduce"
               and "Summarize the section in at most" not in prompt(r)]  # fmt: skip
    first, last = (reduces[0], reduces[-1]) if reduces else (len(sent), len(sent))
    out = []
    for i, (phase, r) in enumerate(sent):
        name = step(r)
        if phase == "overview":
            if i < first:
                name = f"section {name}"
            elif i < last:
                name = "overview condense" if name == "reduce" else f"overview condense {name}"
            else:
                name = f"overview {name}"
        out.append((name, r))
    return out


async def run(assembly: bytes) -> dict:
    sent: list[tuple[str, dict]] = []
    phase = "chunk"

    async def ask(_, request, parse):
        sent.append((phase, request))
        # a "7" in a sentence fails its first verify, so repairs are sent too (as PINNED)
        body = answer(request, lambda s: "7" not in s, lambda s: s.replace("7", "seven"))
        return parse(json.dumps(body))

    document = json.loads(json.dumps(ds.sections(ITEM, [assembly])))
    chunks = [await ds.chunk(json.loads(json.dumps(ds.excerpt(document, i))), ask)
              for i in range(len(document["chunks"]))]  # fmt: skip
    phase = "overview"
    output, _ = await ds.overview(document, chunks, ask)
    steps: dict[str, list] = {}
    for name, r in labelled(sent):
        steps.setdefault(name, []).append(json.dumps(r, sort_keys=True, ensure_ascii=False))
    chunk_requests, overview_requests = ds.planned(document)
    settings = RUNTIME["request_cap"]
    cap = settings["per_planned_request"] * (chunk_requests + overview_requests) + settings["extra"]
    budget, share = budgets(RUNTIME, len(document["chunks"]), chunk_requests, overview_requests)
    return {
        "outcome": output.outcome,
        "steps": {k: [len(v), hashlib.sha256("\n".join(v).encode()).hexdigest()]
                  for k, v in steps.items()},  # fmt: skip
        "planned": [chunk_requests, overview_requests],
        "cap": cap,
        "budget": budget,
        "overview_share": share,
    }


def digest(out: str, paths: list[str]) -> None:
    result = {}
    for path in sorted(paths):
        name = path.split("/documents/")[1].split("/")[0]
        result[name] = asyncio.run(run(json.dumps(load(path)).encode()))
    Path(out).write_text(json.dumps(result, indent=1))
    print(f"documents {len(result)}")


def compare(before_path: str, after_path: str) -> int:
    before, after = (json.loads(Path(p).read_text()) for p in (before_path, after_path))
    assert before.keys() == after.keys() and len(before) == 21, sorted(before)
    changed: dict[str, int] = {}
    print("| Document | Steps changed | Planned (chunks, overview) | Cap | Budget s (overview share) |")
    print("|---|---|---|---|---|")
    lower = 0
    for name in before:
        b, a = before[name], after[name]
        steps = sorted(k for k in b["steps"].keys() | a["steps"].keys()
                       if b["steps"].get(k) != a["steps"].get(k))  # fmt: skip
        for k in steps:
            changed[k] = changed.get(k, 0) + 1
        lower += a["cap"] < b["cap"]
        print(f"| {name[:12]} | {', '.join(steps) or '-'} | {b['planned']} → {a['planned']} | "
              f"{b['cap']:,} → {a['cap']:,} | {b['budget']:,.0f} ({b['overview_share']:,.1f}) → "
              f"{a['budget']:,.0f} ({a['overview_share']:,.1f}) |")  # fmt: skip
    print(f"documents per changed step: {changed}; caps lower than before: {lower}")
    return 1 if lower else 0


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["digest", out, *paths]:
            digest(out, paths)
        case ["compare", before, after]:
            sys.exit(compare(before, after))
        case _:
            raise SystemExit(__doc__)
