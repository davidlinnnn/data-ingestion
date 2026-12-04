"""Range checks over this folder's evidence files (CODING_STANDARDS § Validation evidence):

    .venv/bin/python docs/validation/350/check.py

Exits 1 naming each check that fails."""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    e = {c: json.loads((HERE / f"evidence-{c}.json").read_text())
         for c in ("dev", "images", "large", "burst")}  # fmt: skip
    a, b, one, two = e["images"]["A"], e["images"]["B"], e["burst"]["one_worker"], e["burst"]["control_two_workers"]
    startups = [s for f in (e["dev"], a, one, two, e["large"]["one"], e["large"]["four"])
                for s in f["startup_s"].values()]  # fmt: skip
    checks = {
        "dev: every document complete, content checks passed": all(
            d["outcome"] == "complete" and d["content_checks"] == "passed"
            for d in e["dev"]["documents"].values()
        ),
        "dev: 0 < calls <= 60": 0 < e["dev"]["calls_total"] <= 60,
        "images A: complete, no retry or timeout": a["outcome"] == "complete"
        and a["activity_retries_or_timeouts"] == 0,
        "images A: 0 < OCR s per image <= 9": 0 < a["ocr_s_per_image"] <= 9,
        "images B: killed mid-OCR": 0 < b["ocr_registered_at_kill"] < e["images"]["images"],
        "images B: reused >= registered at kill, the rest ran": b["reused_on_retry"]
        >= b["ocr_registered_at_kill"]
        and b["reused_on_retry"] + b["run_on_retry"] == e["images"]["images"]
        and b["ocr_attempt"] == 2,
        "images B: equals A": b["outcome"] == "complete" and all(b["equals_A"].values()),
        "burst: parse overlap reached the cap of 4": one["parse_max_overlap"] == 4,
        "burst control: overlap above the cap": two["parse_max_overlap"] > 4,
        "burst: backlog above 0": one["backlog_max"] > 0,
        "large: every document complete": all(
            d["outcome"] == "complete"
            for run in (e["large"]["one"], e["large"]["four"])
            for d in run["documents"]
        ),
        "start-up: 0 < s <= 10 for every worker": all(0 < s <= 10 for s in startups),
    }
    failed = [name for name, ok in checks.items() if not ok]
    print("\n".join(f"FAIL {name}" for name in failed) or f"{len(checks)} checks pass")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
