"""#369: the summary's send path after the request cap stopped listing the attempt's receipts. It
reruns #353's summary-path case and #350's 20 x 1 MB burst, to completion, on ports of its own.

    scripts/heavy-lock 369-summary -- .venv/bin/python docs/validation/369/run.py OUT CASE...

CASE is one of:
  summary-path  #353's case unchanged: one self-made 1 MB file, the summary stand-in answering at
                once, its summary worker run by docs/validation/353/timed.py
  burst         #350's 20 self-made files of just under 1 MB started at once, stand-ins answering at
                once, waited for to the end; with 1 summary worker, then 2 and 4 until every
                document is complete

No DEV model call. Writes evidence-<case>.json next to this file; logs and the stand-in's data stay
in OUT. Ports: S3 stand-in 9369, Temporal 7369/7370, fake_admission 8369, stand-ins 8370.
"""

import asyncio
import contextlib
import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

from temporalio.client import Client

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
_spec = importlib.util.spec_from_file_location("run353", REPO / "docs/validation/353/run.py")
assert _spec and _spec.loader
r353 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r353)
r350 = r353.r350

# Rebind #350's addresses (which #353 rebound at import) to this harness's ports.
r350.S3_PORT, r350.TEMPORAL_PORT, r350.ADMISSION_PORT, r350.STAND_IN_PORT = 9369, 7369, 8369, 8370
r350.TEMPORAL = "127.0.0.1:7369"
r350.BASE_ENV.update(KP_S3_ENDPOINT="http://127.0.0.1:9369", TEMPORAL_ADDRESS=r350.TEMPORAL,
                     KP_ADMISSION_URL="http://127.0.0.1:8369")  # fmt: skip
r350.STAND_IN.update(KP_VLM_BASE_URL="http://127.0.0.1:8370",
                     KP_SUMMARY_BASE_URL="http://127.0.0.1:8370")  # fmt: skip
RUN = r350.RUN
BUDGET_S = 900  # summary_budget_s of tests/profiles/markdown-dev.yaml


class Stack(r353.Stack):
    def __init__(self, out: Path) -> None:
        super().__init__(out)
        self.container = f"kp-s3-369-{RUN}"


async def summary_path(out: Path, stack: Stack, client: Client) -> dict:
    evidence = await r353.summary_path(out, stack, client)
    before = json.loads((REPO / "docs/validation/353/evidence-summary-path.json").read_text())
    evidence["before_353"] = {
        "summary_s": before["summary_s"],
        "list_prefix_receipts_calls": before["ops"]["list_prefix receipts"]["calls"],
    }
    return evidence


async def burst(out: Path, stack: Stack, client: Client) -> dict:
    evidence: dict = {"documents": r350.BURST, "budget_s": BUDGET_S, "runs": {}}
    for workers in (1, 2, 4):
        tag = f"w{workers}"
        run = await r350.burst_once(stack, client, tag, 1, workers, True)
        spans, requests, reasons = [], 0, Counter()
        for i in range(r350.BURST):
            request_id = f"req_{RUN}_{tag}_{i:02d}"
            history = await r350.activities(client, request_id)
            summary = [(a["started"], a["closed"]) for a in history
                       if a["activity"].startswith("summary_") and "closed" in a]  # fmt: skip
            if summary:
                spans.append(max(e for _, e in summary) - min(s for s, _ in summary))
            try:
                result = await client.get_workflow_handle(request_id).result()
                reasons[f"{result['outcome']}:{(result.get('error') or {}).get('reason')}"] += 1
            except Exception as exc:  # a failed workflow is a measured outcome
                reasons[f"workflow_failed:{type(exc).__name__}"] += 1
        store = stack.store(f"md350-burst-{tag}-{RUN}")
        for i in range(r350.BURST):
            sent = await r350.receipts(store, f"req_{RUN}_{tag}_{i:02d}")
            requests += sum(r.get("method", "").startswith("document-summary") for r in sent)
        evidence["runs"][tag] = {
            "summary_workers": workers, "all_s": run["all_s"], "outcomes": dict(reasons),
            "summary_s": r353.spread(spans), "summary_requests": requests,
            "peak_rss_mib": run["peak_rss_mib"],
        }  # fmt: skip
        print(json.dumps(evidence["runs"][tag]), flush=True)
        if set(reasons) == {"complete:None"}:
            break
    return evidence


CASES = {"summary-path": summary_path, "burst": burst}


async def main(out: Path, cases: list[str]) -> int:
    if not cases or any(c not in CASES for c in cases):
        raise SystemExit(f"cases: {', '.join(CASES)}")
    out.mkdir(parents=True, exist_ok=True)
    with Stack(out) as stack:
        client = None
        for _ in range(120):
            with contextlib.suppress(RuntimeError):
                client = await Client.connect(r350.TEMPORAL)
                break
            await asyncio.sleep(0.5)
        assert client is not None
        for case in cases:
            evidence = {"run": RUN, "case": case, **await CASES[case](out, stack, client)}
            text = json.dumps(evidence, indent=1, ensure_ascii=False) + "\n"
            (HERE / f"evidence-{case}.json").write_text(text)
            print(text[:3000], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]), sys.argv[2:])))
