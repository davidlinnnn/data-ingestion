"""#353: check the evidence files against ranges with lower bounds, so a broken measurement fails.

    .venv/bin/python docs/validation/353/check.py
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_CALLS = 120


def load(case: str) -> dict:
    return json.loads((HERE / f"evidence-{case}.json").read_text())


def within(name: str, value: float, low: float, high: float) -> None:
    assert low <= value <= high, f"{name} = {value}, outside [{low}, {high}]"
    print(f"ok  {name} = {value}  in [{low}, {high}]")


def main() -> None:
    ocr = load("ocr")
    within("ocr corpus images", ocr["corpus_images"], 92, 92)
    within("ocr s per corpus image (mean)", ocr["corpus_s_per_image"]["mean"], 0.01, 5)
    tiers = {"0-0.25", "0.25-0.5", "0.5-1", "1-2", "2-5", "5-10", "10-21"}
    assert set(ocr["by_tier"]) == tiers, set(ocr["by_tier"]) ^ tiers
    within("ocr s per 20 MP image", ocr["by_tier"]["10-21"]["self-made"]["max"], 0.1, 30)

    vlm = load("vlm")
    ok = [r for r in vlm["rows"] if r.get("result") == "ok"]
    within("vlm answers ok", len(ok), 30, len(vlm["rows"]))
    within("vlm input tokens per image (corpus weighted)", vlm["corpus_weighted_mean"]["input"],
           500, 20_000)  # fmt: skip
    within("vlm output tokens per image (corpus weighted)", vlm["corpus_weighted_mean"]["output"],
           10, 8_000)  # fmt: skip

    summary = load("summary-dev")
    ran = [d for d in summary["documents"].values() if "calls" in d]
    within("summary documents run to complete", sum(d["outcome"] == "complete" for d in ran), 4, 4)
    for d in ran:
        # repairs only add requests: the structure's count is the floor
        within("summary calls / planned", d["calls"] / d["planned"]["total"], 1, 3)
    within("DEV calls in total", summary["calls_spent_total"], len(ok), MAX_CALLS)
    within("summary corpus documents planned", len(summary["corpus_planned"]), 20, 20)

    path = load("summary-path")
    assert path["outcome"] == "complete", path["outcome"]
    within("summary-path receipts", path["receipts"], path["planned"]["total"],
           path["planned"]["total"])  # fmt: skip
    listed = path["list_prefix_ms_by_keys"]
    # negative control: an empty prefix lists fast, so growth is the keys', not the call's
    within("list_prefix ms at 0 keys", listed["0"], 0, 20)
    within("list_prefix ms at 1600 / at 100 keys", listed["1600"] / listed["100"], 4, 100)
    total = sum(v["s"] for v in path["ops"].values())
    within("list_prefix share of summary worker op time", path["ops"]["list_prefix receipts"]["s"]
           / total, 0.5, 1)  # fmt: skip

    burst = load("burst")
    measured = burst["measured"]
    within("burst documents complete", measured["outcomes"].get("complete:None", 0), 50, 50)
    # #350's retry case (evidence-images.json B) is the control that the reused flags are seen.
    within("burst OCR items reused", measured["ocr_items_reused"], 0, 0)
    within("burst OCR Activities measured", measured["ocr_s_per_image_in_worker"]["n"], 1, 50)
    queues = ("orchestration", "inference", "vlm", "summary")
    for q in queues:
        within(f"burst backlog samples {q}", burst["backlog_samples"][q], 10, 10_000)
        within(f"burst startup s {q}", burst["startup_s"][q], 0.01, 10)
        within(f"burst peak RSS MiB {q}", burst["peak_rss_mib"][f"burst-{q}"], 50, 8_192)
    within("burst inference backlog max", burst["backlog_max"]["inference"], 1, 10_000)
    # Written before the run: the OCR-bound drain from the in-process seconds of evidence-ocr.json.
    within("burst drain measured / OCR drain predicted before the run",
           measured["drain_s"] / burst["predicted"]["ocr_drain_s"], 0.8, 1.5)  # fmt: skip
    # After the run, with the worker's own seconds per image (fitted, not a forecast).
    fitted = burst["predicted"]["images"] * measured["ocr_s_per_image_in_worker"]["mean"]
    within("burst drain measured / formula with the worker's seconds", measured["drain_s"] / fitted,
           0.8, 1.25)  # fmt: skip


if __name__ == "__main__":
    main()
