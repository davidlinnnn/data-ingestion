"""#402: Markdown `main` at its 5 MB limit (5 x 2^20 bytes) end to end: #374's harness
(docs/validation/374/run.py) with the limit, the ports and the evidence directory of this ticket,
and checks for 5 MB. Stand-ins only, no DEV model call.

    .venv/bin/python docs/validation/402/e2e.py OUT CASE...

CASE is single, burst, zh-single or zh-burst (#374's cases, its budget cases left out: their
12 x 2^20-byte file is past the limit). Writes evidence-<case>.json next to this file. Ports: S3
stand-in 9402, Temporal 7402/7403, fake_admission 8402, stand-in 8403, api 8404, refused when
taken.
"""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import yaml

from kp_canonicalization.methods import document_summary as ds
from kp_canonicalization.methods.markdown_parse import parse
from kp_canonicalization.stages.markdown import summary_document
from kp_canonicalization.stages.summary import budgets

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("run374", HERE.parent / "374/run.py")
assert _spec and _spec.loader
r374 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r374)
r350, CHUNKS_PER_CHILD = r374.r350, 1000  # stages/summary.py

r374.HERE, r374.LIMIT, r374.API_PORT = HERE, 5 * 2**20, 8404
r374.__file__ = __file__  # read_back starts its reader processes through this script
r350.S3_PORT, r350.TEMPORAL_PORT, r350.ADMISSION_PORT, r350.STAND_IN_PORT = 9402, 7402, 8402, 8403
r350.TEMPORAL = "127.0.0.1:7402"
r350.BASE_ENV.update(KP_S3_ENDPOINT="http://127.0.0.1:9402", TEMPORAL_ADDRESS=r350.TEMPORAL,
                     KP_ADMISSION_URL="http://127.0.0.1:8402")  # fmt: skip
r350.STAND_IN.update(KP_VLM_BASE_URL="http://127.0.0.1:8403",
                     KP_SUMMARY_BASE_URL="http://127.0.0.1:8403")  # fmt: skip
KNOWN = ("single", "burst", "zh-single", "zh-burst")
SEEDS = {"single": (374,), "zh-single": (374,), "burst": (374, 375, 376, 377)}
SEEDS["zh-burst"] = SEEDS["burst"]


class Stack(r374.Stack):
    def __init__(self, out: Path) -> None:
        super().__init__(out)
        self.container = f"kp-s3-402-{r350.RUN}"


r374.Stack = Stack
case_374 = r374.case


def summary_share(data: bytes, runtime: dict) -> dict:
    """The summary's plan for data, as summary_sections makes it (#372's plan_of predates #396's
    budgets(), which takes the chunks' planned requests too)."""
    document = ds.sections(None, [json.dumps({"document": summary_document(parse(data))}).encode()])
    planned = ds.planned(document)
    budget, share = budgets(runtime, len(document["chunks"]), *planned)
    return {"sections": len(document["sections"]), "chunks": len(document["chunks"]),
            "planned": {"chunks": planned[0], "overview": planned[1]},
            "budget_s": round(budget, 1), "overview_share_s": round(share, 1)}  # fmt: skip


r374.summary_share = summary_share


async def case(out, stack, client, name: str) -> dict:
    """#374's case, and each file's summary plan: its chunks decide the children it runs."""
    evidence = await case_374(out, stack, client, name)
    runtime = yaml.safe_load(r350.PROFILE_SOURCE.read_text())["runtime"]
    lang = "zh" if name.startswith("zh-") else "en"
    evidence["plans"] = [summary_share(r374.at_limit(s, lang), runtime) for s in SEEDS[name]]
    return evidence


r374.case = case
WARN_EVENTS, WARN_BYTES = r374.WARN_EVENTS, r374.WARN_BYTES
POD_MIB = 7 * 1024  # the orchestration pod as #374 set it; #402 does not change it


def check(name: str, evidence: dict) -> list[str]:
    """Each criterion as a range with a lower bound; the failures, empty when all hold."""
    failures = []

    def within(label: str, value: float, low: float, high: float) -> None:
        if not low <= value <= high:
            failures.append(f"{name}: {label} {value} not in [{low}, {high}]")

    for d, plan in zip(evidence["documents"], evidence["plans"], strict=True):
        within("bytes", d["bytes"], r374.LIMIT, r374.LIMIT)
        if (d["outcome"], d.get("error")) != ("complete", None):
            failures.append(f"{name}: {d['outcome']} {d.get('error')}, expected complete")
        hist = d["history"]
        for i, h in enumerate([hist["parent"], *hist["children"]]):
            within(f"history {i} events", h["events"], 1, WARN_EVENTS - 1)
            within(f"history {i} bytes", h["bytes"], 1, WARN_BYTES - 1)
        chunks = plan["chunks"]
        children = -(-chunks // CHUNKS_PER_CHILD) if chunks > CHUNKS_PER_CHILD else 0
        within("children", len(hist["children"]), children, children)
    within("orchestration peak MiB", evidence["peak_rss_mib"][f"{name}-orchestration"], 1, POD_MIB)
    if "read_back" in evidence:
        within("read back matches", evidence["read_back"]["matches"], 1, 1)
    if name.endswith("burst"):
        within("parses at once", evidence["most_at_once"]["parse"], 4, 4)
    return failures


r374.check = check


if __name__ == "__main__":
    if sys.argv[1] == "--read":
        r374.reader(*sys.argv[2:5])
    elif sys.argv[1] == "--check":
        found = [f for p in sys.argv[2:] for f in check(json.load(open(p))["case"], json.load(open(p)))]
        print("\n".join(found) or "all criteria hold")
        sys.exit(1 if found else 0)
    elif any(c not in KNOWN for c in sys.argv[2:]):
        raise SystemExit(f"cases: {', '.join(KNOWN)}")
    else:
        sys.exit(asyncio.run(r374.main(Path(sys.argv[1]), sys.argv[2:])))
