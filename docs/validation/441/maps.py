"""#441's offline tables: the largest map request the real path would send, and what the summary
does with it now that no request over REQUEST_SIZE is sent. No model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/441/maps.py [table|corpora]

"table" (default): the ticket's four Markdown documents, parsed and summarized over the DEV fake
(tests/summary.py): the map requests chunk() would build from excerpt(), the largest, the planned
requests, then the outcome of run_method() and the largest request it sent.

"corpora": the largest map request rebuilt for each document of the corpora measured before,
all outside git (only numbers are printed): #351's 20 documents, the rest of #401's Markdown
(its unseen texts and candidates, the self-made m01-m05, #375's manual), #421's document, and
the 20 papers plus W2 from the sections documents stored by #233's and #199's runs. A stored
sections document is from an older summary version: its sections are kept, their targets and
chunks rebuilt with today's section_target() and chunked().
"""

import asyncio
import glob
import json
import os
import sys
from pathlib import Path

import tests.summary as fake
from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.stages import canonical_json

try:  # #440 moves it into the parse package
    from kp_canonicalization.methods.markdown_parse import summary_document  # type: ignore[attr-defined]
except ImportError:
    from kp_canonicalization.stages.markdown import summary_document
from kp_canonicalization.stages.summary import _leaf

REPO = Path(__file__).resolve().parents[3]
DATA = Path.home() / "kp-data"
RUNS = [Path.home() / "archive/research/233-release-rerun/run1",
        Path.home() / "archive/research/199-e2e/pilot2"]  # fmt: skip

BODY = "Normal paragraph of text about deployment. " * 30 + "\n\n"
BIG = "word " * 1400 + "\n\n"
TABLE = {
    "normal, 30 sections": "# Guide\n\n" + ("## Part\n\n" + BODY) * 30,
    "60k paragraph then ---": "# Guide\n\n" + ("## Part\n\n" + BODY) * 30 + "word " * 12000
    + "\n---\n\n" + BODY * 3,
    "60k-character title": "# " + "word " * 12000 + "\n\n" + ("## Part\n\n" + BODY) * 30,
    "7,000 section + 100 sections, 500-character headings": "# A\n\n" + BIG
    + "".join("# " + "H" * 500 + f"{i}\n\nword\n\n" for i in range(100)),
}  # fmt: skip


def markdown(source: bytes) -> dict:
    document = summary_document(markdown_parse.parse(source))
    return json.loads(json.dumps(ds.sections(fake.ITEM, [canonical_json({"document": document})])))


def stored(path: str) -> dict:
    """A sections document the S3 stand-in (MinIO) stored inline in its xl.meta."""
    raw = Path(path, "xl.meta").read_bytes()
    old = json.JSONDecoder().raw_decode(raw[raw.index(b'{"chunks"') :].decode())[0]
    sections = [{key: s[key] for key in ("section_id", "heading", "text")}
                | {"target": ds.section_target(ds.size(s["text"]))} for s in old["sections"]]  # fmt: skip
    return {"title": old["title"], "sections": sections, "skipped": old["skipped"],
            "chunks": ds.chunked(sections)}  # fmt: skip


def maps(document: dict) -> list[float]:
    """size() of each map request chunk() would send: its own document from excerpt(), none when
    no section of the chunk has a target (as _mapped())."""
    sizes = []
    for index, entry in enumerate(document["chunks"]):
        excerpt = ds.excerpt(document, index)
        indices = [entry["section"]] if isinstance(entry, dict) else entry
        sections = [None] * excerpt["count"]
        sections[excerpt["first"] : excerpt["first"] + len(excerpt["sections"])] = excerpt["sections"]
        view = {"title": excerpt["title"], "sections": sections}
        if any(sections[i]["target"] for i in indices):
            sizes.append(ds.size(fake.prompt(ds.map_request(view, indices))))
    return sizes


async def outcome(source: bytes) -> tuple[str, int, float]:
    sent: list[dict] = []
    try:
        _, output, _ = await fake.run_method(
            canonical_json({"document": summary_document(markdown_parse.parse(source))}),
            fake.asking(sent),
        )
        result = output.outcome
    except BaseException as exc:  # the stage reads the leaf of any exception the same way
        result = f"failed {getattr(_leaf(exc), 'reason', repr(_leaf(exc)))}"
    return result, len(sent), max((ds.size(fake.prompt(r)) for r in sent), default=0)


def table() -> int:
    print(f"REQUEST_SIZE {ds.REQUEST_SIZE:,}\n")
    print("| Document | Map requests | Largest map request | Planned chunk / overview requests "
          "| Outcome | Requests sent | Largest sent |")  # fmt: skip
    print("|---|---|---|---|---|---|---|")
    over = 0
    for name, source in TABLE.items():
        document = markdown(source.encode())
        sizes = maps(document)
        result, sent, largest = asyncio.run(outcome(source.encode()))
        over += largest > ds.REQUEST_SIZE
        chunks, overview = ds.planned(document)
        print(f"| {name} | {len(sizes)} | {max(sizes):,.0f} | {chunks:,} / {overview:,} | "
              f"{result} | {sent} | {largest:,.0f} |")  # fmt: skip
    return 1 if over else 0


def corpora() -> int:
    sources = json.loads((REPO / "docs/validation/351/sources.json").read_text())["documents"]

    def path(s: dict) -> Path:
        root = s["root"]
        return Path(os.path.expanduser(root)) if root.startswith("~") else REPO / "docs/validation/351" / root

    groups = {
        "#351 corpus": [path(s) / s["main"] for s in sources],
        "#401 unseen texts and candidates": sorted(map(Path, glob.glob(f"{DATA}/401/**/*.md", recursive=True))),
        "#401 self-made m01-m05": sorted((REPO / "docs/validation/401/self-made").glob("*.md")),
        "#401 manual (#375 item 4)": [DATA / "375/item4/MANUAL.txt"],
        "#421 document": [DATA / "421/doc/oh-telephony-kit.md"],
    }  # fmt: skip
    rows = [(name, [markdown(p.read_bytes()) for p in paths]) for name, paths in groups.items()]
    for run in RUNS:
        found = sorted(glob.glob(f"{run}/**/sections.json", recursive=True))
        rows.append((f"20 papers + W2, stored by {run.parent.name}", [stored(p) for p in found]))
    print(f"REQUEST_SIZE {ds.REQUEST_SIZE:,}\n")
    print("| Corpus | Documents | Map requests | Largest map request |")
    print("|---|---|---|---|")
    over = 0
    for name, documents in rows:
        sizes = [s for d in documents for s in maps(d)]
        over += max(sizes) > ds.REQUEST_SIZE
        print(f"| {name} | {len(documents)} | {len(sizes):,} | {max(sizes):,.0f} |")
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(corpora() if sys.argv[1:] == ["corpora"] else table())
