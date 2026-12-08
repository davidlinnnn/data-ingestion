"""#242: the report's numbers, from the files: results.json, judged.json, the verdicts, the control,
B's seven against Sol's. Writes report.json here (ids, counts and numbers only) and prints the
README's tables.

    .venv/bin/python docs/validation/242/report.py ARCHIVE OUT OUT_B

OUT is the judges' directory of the 55 (assess.py packs), OUT_B the seven's.
"""

import json
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

import assess
import reparse

HERE = Path(__file__).resolve().parent
SOL = f"{reparse.RESEARCH[0]}/pdf-core-b-model-challenger-2026-10-18"
SEVEN = ("G1-T01", "G1-T02", "G1-T04", "G1-T05", "paper09-p17-table1", "skillopt-p8-table1", "table-math")
DIGITS = re.compile(r"\d+")


def kind_of(error: dict) -> str:
    """A cited error's kind: `text` (a non-numeric value), `sign` (a negative value whose digits
    the delivered table keeps without the minus), or `digit`."""
    value = error["value"].strip()
    if not DIGITS.search(value):
        return "text"
    if value[0] in "-−" and "".join(DIGITS.findall(value)) in "".join(DIGITS.findall(error["delivered"])):
        return "sign"
    return error["type"] if error["type"] != "altered" else "digit"


def control(planted: list[dict], found: dict) -> dict:
    """Each planted change is found when an error names its source value with the expected type
    (a changed digit: altered; each value of a swap: association)."""
    cited = Counter((e["type"], e["value"].strip()) for e in found["errors"])
    hits = 0
    for p in planted:
        wanted = [("altered", p["was"])] if p["kind"] == "digit" else [("association", v) for v in p["was"]]
        hits += all(cited[w] for w in wanted)
    return {"planted": len(planted), "found": hits, "errors_listed": len(found["errors"]),
            "verdict": found["verdict"], "q13": found["q13"], "data_points": found["data_points"]}  # fmt: skip


def seven(out_b: Path, sol: Path) -> list[dict]:
    """B's seven, this run's evaluation beside Sol's under B's rubric."""
    ours = {f.stem: json.loads(f.read_text())["result"] for f in (out_b / "results").glob("*.json")}
    ours |= ours.pop("collateral")
    rows = []
    for name in SEVEN:
        theirs = json.loads((sol / f"{name}-evaluation.json").read_text())["result"]
        row = {"case": name}
        for side, r in (("sonnet", ours[name]), ("sol", theirs)):
            numeric = (r["correct"], r["denominator"]) if "correct" in r else (r["numeric_correct"], r["numeric_denominator"])
            row[side] = {"passed": r["passed"], "numeric": list(numeric),
                         "comparisons": [r.get("comparisons_passed"), r.get("comparisons_denominator")],
                         "status": r.get("overall_status")}  # fmt: skip
        rows.append(row)
    return rows


def main(archive: Path, out: Path, out_b: Path) -> None:
    results = json.loads((HERE / "results.json").read_text())
    judged = json.loads((HERE / "judged.json").read_text())
    rows = {t["id"]: t for t in results["tables"]}
    first = {f.stem: assess.s82.load(f) for f in (out / "verdicts/first").glob("*.json")}
    second = {f.stem: assess.s82.load(f) for f in (out / "verdicts/second").glob("*.json")}
    assert first.keys() == second.keys() and not (out / "verdicts/settled").exists()
    outcomes = {i: (first[i]["verdict"], second[i]["verdict"]) for i in first}
    in_passes = {i: {r: [len(v[i]["errors"]), v[i]["data_points"], dict(Counter(map(kind_of, v[i]["errors"])))]
                     for r, v in (("first", first), ("second", second))}
                 for i in first if first[i]["verdict"] == "pass" and (first[i]["errors"] or second[i]["errors"])}  # fmt: skip
    fails = {i: dict(Counter(map(kind_of, first[i]["errors"]))) for i in first if first[i]["verdict"] == "fail"}
    sent = [t for t in results["tables"] if t["sent"]]

    def spread(key: str, subset: list[dict]) -> dict:
        values = [t[key] for t in subset]
        return {"sum": round(sum(values), 1), "median": statistics.median(values), "max": max(values)}

    jt = {t["id"]: t for t in judged["tables"]}
    e298 = {t["id"]: t for t in json.loads((reparse.V298 / "evidence.json").read_text())["tables"]}
    report = {
        "rounds": {"tables": len(first), "outcome_differs": [i for i, (a, b) in outcomes.items() if a != b],
                   "first": dict(Counter(a for a, _ in outcomes.values())),
                   "cellwise_split": {i: [first[i]["pass_cellwise"], second[i]["pass_cellwise"]] for i in first
                                      if first[i]["pass_cellwise"] != second[i]["pass_cellwise"]},
                   "cellwise_pass_second_reading": sum(bool(second[i]["pass_cellwise"]) for i in second)},
        "errors_in_passes": in_passes,
        "fails": fails,
        "errors_298": {g: dict(sum((Counter(e298[i]["errors"]) for i in jt if jt[i]["group_298"] == g), Counter()))
                       for g in ("fail", "pass")},  # fmt: skip
        "passes_not_cellwise": [i for i, t in jt.items() if t["per_row"] == "pass" and t["cellwise"] != "pass"],
        "control": control(json.loads((out / "control-planted.json").read_text()),
                           assess.s82.load(out / "verdicts/control/P09-T05.json")),
        "d3_by_outcome": {f"{t['status']}/{t['per_row']}": [] for t in jt.values()},
        "cost": {"usd": results["summary"]["spent_usd"], "requests": len(sent),
                 **{k: spread(k, sent) for k in ("latency_s", "input_tokens", "output_tokens", "thinking_tokens")},
                 "by_group": {g: {k: spread(k, [t for t in sent if t["group"] == g])
                                  for k in ("latency_s", "input_tokens", "output_tokens")}
                              for g in ("fail", "pass", "B")}},
        "seven": seven(out_b, archive / SOL),
    }  # fmt: skip
    for i, t in jt.items():
        report["d3_by_outcome"][f"{t['status']}/{t['per_row']}"].append(
            [i, rows[i]["d3_p_panels"] and min(rows[i]["d3_p_panels"])])
    (HERE / "report.json").write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(*(Path(a).expanduser() for a in sys.argv[1:4]))
