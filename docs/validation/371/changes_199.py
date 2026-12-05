"""#371's offline check against #199's stored runs: which documents and sections send different
requests because of #371. No model is called.

    PYTHONPATH=. uv run --frozen python docs/validation/371/changes_199.py SECTIONS_JSON...

Each argument is a stored sections.json of the summary item with its record.json beside it, read
as #370's check_v3.py reads them. Per document:

  (a) split: the sections larger than CHUNK_SIZE, now cut into parts; their map and verify
      requests change (and, through their sentences, every later request of the document);
  (b) reduce: whether the kept sentences exceed GROUP, or their reduce prompt GROUP_SIZE, so the
      reduce is condensed;
  (c) overview verify: the overview sentences whose cited sections' size() totals more than
      FULL_TEXT_CHUNKS x CHUNK_SIZE, now checked against the statements they cite instead of
      those sections' text.

The other chunks are compared with the stored ones, and must be equal.
"""

import copy
import sys
from pathlib import Path

from kp_canonicalization.methods import document_summary as ds

sys.path.insert(0, str(Path(__file__).parents[2] / "research/summary-scaling-2026-12-05"))
from check_v3 import load  # noqa: E402


def main(paths: list[str]) -> None:
    totals = {"split docs": 0, "split sections": 0, "condensed": 0, "largest reduce prompt": 0, "verify docs": 0,
              "verify sentences": 0, "overview sentences": 0}  # fmt: skip
    for path in paths:
        name = path.split("/documents/")[-1].split("/")[0]
        doc, record = load(path), load(path.rsplit("/", 1)[0] + "/record.json")
        sections = copy.deepcopy(doc["sections"])
        chunks = ds.chunked(sections)
        whole = [c for c in chunks if isinstance(c, list)]
        stored = [c for c in doc["chunks"] if not any("parts" in sections[i] for i in c)]
        assert whole == stored, name
        split = [(i, ds.size(s["text"]), s["target"], len(s["parts"]))
                 for i, s in enumerate(sections) if "parts" in s]  # fmt: skip
        kept = sum(bool(f["text"]) for s in record["sections"] for f in s["fates"])
        pairs = [(i, f["text"]) for i, s in enumerate(record["sections"])
                 for f in s["fates"] if f["text"]]  # fmt: skip
        prompt = ds.reduce_request(doc, pairs, record["overview"]["target"])["messages"][0]
        reduce_size = ds.size(prompt["content"])
        condensed = kept > ds.GROUP or reduce_size > ds.GROUP_SIZE
        sizes = {s["section_id"]: ds.size(s["text"]) for s in sections}
        fates = [f for f in record["overview"]["fates"] if f.get("reason") != "NO_SOURCES"]
        limit = ds.FULL_TEXT_CHUNKS * ds.CHUNK_SIZE
        over = sum(sum(sizes[e["section_id"]] for e in f["evidence"]) > limit
                   for f in fates)  # fmt: skip
        print(f"{name}: (a) split [(index, size, target, parts)] {split}; (b) kept {kept}, "
              f"reduce prompt size {reduce_size}, condensed {condensed}; (c) overview sentences past the full-text limit {over} of "
              f"{len(fates)}")  # fmt: skip
        totals["split docs"] += bool(split)
        totals["split sections"] += len(split)
        totals["condensed"] += condensed
        totals["largest reduce prompt"] = max(totals["largest reduce prompt"], reduce_size)
        totals["verify docs"] += bool(over)
        totals["verify sentences"] += over
        totals["overview sentences"] += len(fates)
    print(f"documents {len(paths)}: {totals}")


if __name__ == "__main__":
    main(sys.argv[1:])
