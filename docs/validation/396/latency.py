"""#396's latency per step from #375's ledger, as the selection rule in README.md says: the summary
runs of #375's items 3 to 6 (items 1 and 2 re-judged planted sentences; `plant` rows are not summary
requests). A verify row is kept only when its request names one section (a verify of one section or
one sentence, the only kind after #394); the request text comes from the item's results.json, joined
by digest. No model is called.

    uv run --frozen python docs/validation/396/latency.py DATA [ROUNDS_TABLE]

DATA is #375's data directory (ledger.jsonl and the items' results.json). Prints mean, median and
p90 (seconds) per step as JSON; given rounds.py's 20 MB table, also each shape's p90 of the chunks
and of the overview, weighted by the requests each sent by step.
"""

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import yaml

ITEMS = ("item3", "item3s", "item4", "item5", "item6")
PROFILE = Path(__file__).parents[3] / "tests/profiles/markdown-dev.yaml"


def p90(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[int(0.9 * (len(xs) - 1))]  # #375's reading (report.py's spread)


def main(data: Path) -> None:
    sections_of: dict[str, int] = {}
    for item in ITEMS:
        path = data / item / "results.json"
        if not path.exists():
            continue
        for call in json.loads(path.read_text())["calls"]:
            content = call["request"]["messages"][0]["content"]
            sections_of[call["digest"]] = content.count("<section id=")
    latency: dict[str, list[float]] = defaultdict(list)
    dropped = 0
    for line in (data / "ledger.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row["item"] not in ITEMS or row["step"] == "plant":
            continue
        if row["step"] == "verify":
            count = sections_of.get(row["digest"])
            if count is None:
                raise SystemExit(f"verify {row['digest']} has no request text")
            if count != 1:
                dropped += 1
                continue
        latency[row["step"]].append(row["latency_ms"] / 1000)
    out = {
        step: {"n": len(xs), "mean": round(statistics.fmean(xs), 2),
               "median": round(statistics.median(xs), 2), "p90": round(p90(xs), 2)}
        for step, xs in sorted(latency.items())
    }  # fmt: skip
    print(json.dumps({"latency_s": out, "verify_of_two_or_more_sections_left_out": dropped}, indent=1))
    if len(sys.argv) > 2:
        weighted(latency, Path(sys.argv[2]))


def weighted(latency: dict[str, list[float]], table: Path) -> None:
    """Per row of rounds.py's table, each part's p90 and mean weighted by the requests it sent
    by step, the measured rounds at the weighted means (the chunks' and the overview's), and how
    far the budget at the draft profile's one summary_s_per_request is above the budget with
    each part's own weighted p90 (the rule's 25 %)."""
    one = yaml.safe_load(PROFILE.read_text())["runtime"]["summary_s_per_request"]
    latency = {**latency, "overview reduce": latency["overview reduce"]
               + latency.get("overview section reduce", [])}  # fmt: skip
    parts = (("map", "verify", "repair"), ("overview reduce", "overview verify", "overview repair"))
    print("| Shape | Chunks: weighted p90 s | Overview: weighted p90 s | Chunks: weighted mean s | "
          f"Overview: weighted mean s | Measured rounds at the means s | Budget at {one} s | "
          "Budget at its own p90s | Above |")  # fmt: skip
    print("|---|---|---|---|---|---|---|---|---|")
    for line in table.read_text().splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 10 or not cells[1].replace(",", "").isdigit():
            continue
        out = []
        for stat in (p90, statistics.fmean):
            for steps, i in zip(parts, (8, 9), strict=True):
                sent = [int(x.replace(",", "")) for x in cells[i].split(" / ")]
                values = [stat(latency[k]) for k in steps]
                out.append(sum(n * v for n, v in zip(sent, values, strict=True)) / sum(sent))
        measured = [float(cells[i].replace(",", "")) for i in (3, 6)]
        budgeted = [float(cells[i].replace(",", "")) for i in (5, 7)]
        at_means = measured[0] * out[2] + measured[1] * out[3]
        mine = budgeted[0] * out[0] + budgeted[1] * out[1]
        print(f"| {cells[0]} | " + " | ".join(f"{v:.2f}" for v in out) + f" | {at_means:,.0f} | "
              f"{sum(budgeted) * one:,.0f} | {mine:,.0f} | {sum(budgeted) * one / mine - 1:+.1%} |")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
