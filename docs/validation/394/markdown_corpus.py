"""#394's table of #351's Markdown corpus under the tree on PYTHONPATH: per document its sections,
merged sections, chunks, planned() requests and whether it gets a summary. The DEV fake of the
summary model (tests/summary.py) answers, so the outcome is no_text exactly when no section has a
target; no model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/394/markdown_corpus.py OUT_JSON

A document's main file is under docs/validation/351/corpus/ or, for the public ones kept outside
git, ~/kp-data/markdown-corpus/ (#351's README).
"""

import asyncio
import json
import sys
from pathlib import Path

from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.methods import markdown_parse
from kp_canonicalization.methods.markdown_parse import summary_document
from tests.summary import answer, asking

REPO = Path(__file__).parents[3]


async def row(d: dict) -> dict:
    local = REPO / "docs/validation/351/corpus" / d["id"]
    root = local if local.exists() else Path.home() / "kp-data/markdown-corpus" / d["id"]
    main = (root / d["main"]).read_bytes()
    assembly = json.dumps({"document": summary_document(markdown_parse.parse(main))}).encode()
    document = json.loads(json.dumps(ds.sections(None, [assembly])))
    sent: list[dict] = []
    ask = asking(sent, answer)
    chunks = [await ds.chunk(ds.excerpt(document, i), ask) for i in range(len(document["chunks"]))]
    output, _ = await ds.overview(document, chunks, ask)
    return {
        "language": d["language"],
        "sections": len(document["sections"]),
        "with a target": sum(bool(s["target"]) for s in document["sections"]),
        "merged": len(document.get("merged", [])),
        "chunks": len(document["chunks"]),
        "planned": list(ds.planned(document)),
        "outcome": output.outcome,
    }


def main(out: str) -> None:
    docs = json.loads((REPO / "docs/validation/351/manifest.json").read_text())["documents"]
    result = {d["id"]: asyncio.run(row(d)) for d in docs}
    Path(out).write_text(json.dumps(result, indent=1))
    print(f"documents {len(result)}")


if __name__ == "__main__":
    main(sys.argv[1])
