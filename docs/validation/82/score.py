"""#82: the numbers of the table report, from the judges' verdicts.

    .venv/bin/python docs/validation/82/score.py OUT

Reads `inventory.json` and `keycomp-manifest.json` here and, under OUT (outside git), the frozen
key comparisons, each table's material and the verdicts: OUT/verdicts/first/<id>.json for every
judged table, OUT/verdicts/second/<id>.json for every first-round `pass` and the fixed sample of
first-round `fail`s (criteria §6), and OUT/verdicts/settled/<id>.json where the two disagree (the
third reading). Writes `evidence.json` here: the counts of criteria §7 and one row per table, with
ids, classes and counts only (no paper text), and prints the summary.

A cited error is checked mechanically: the value it names must be in the source region's text
layer (`missing`, `altered`, `association`) or in the delivered table (`extra`). An unconfirmed
citation is listed for a reading; it does not change a verdict by itself.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

from prepare import SECOND_FAILS, SECOND_SEED, second_fail_sample, sha

HERE = Path(__file__).resolve().parent
# #298 points these at its own run, and adds the fails it has judged twice beyond criteria §6's
INVENTORY, EVIDENCE, EXTRA_SECOND = HERE / "inventory.json", HERE / "evidence.json", set()
TYPES = ("missing", "altered", "extra", "association")
VERDICTS = ("pass", "fail", "unjudgeable")
KC_RESULTS = ("correct", "wrong", "not_on_this_table")
SMOKED = {"P13-T06", "P11-T01", "P15-T05", "P19-T01", "P08-T01"}  # controls the §4 wording was tried on


def load(path: Path) -> dict:
    v = json.loads(path.read_text())
    assert v["id"] == path.stem, path
    assert v["bucket"] in (None, "not_a_table"), path
    if v["bucket"] is None:
        assert v["verdict"] in VERDICTS and v["q13"] in ("general", "complex"), path
        assert all(e["type"] in TYPES for e in v["errors"]), path
        assert v["verdict"] != "pass" or v["errors_complete"], f"{path}: a pass checks every point"
        assert (v["pass_cellwise"] in (True, False)) == (v["verdict"] == "pass"), path
    assert all(k["result"] in KC_RESULTS for k in v["key_comparisons"]), path
    return v


def digits(value: str) -> str:
    return "".join(re.findall(r"[0-9.]", value)).strip(".")


def confirmed(error: dict, material: dict) -> bool:
    """The cited value is where its type says it must be (only numbers are checked)."""
    value = digits(error["value"])
    if not value:
        return True
    if error["type"] == "extra":
        place = material["markdown"]
    else:
        place = " ".join(c["text"] for line in material["text_layer"] for c in line["chunks"])
    return value in re.sub(r"(?<=\d),(?=\d{3})", "", place)


def rate(n: int, d: int) -> dict:
    return {"n": n, "d": d, "pct": round(100 * n / d, 1) if d else None}


def main(out: Path) -> None:
    inv = json.loads(INVENTORY.read_text())
    tables = {t["id"]: t for t in inv["tables"]}
    judged = [i for i, t in tables.items() if t["kind"] != "document_index"]
    first = {i: load(out / "verdicts/first" / f"{i}.json") for i in judged}
    first_fails = [i for i, v in first.items() if v["verdict"] == "fail"]
    assert inv["second_judge"] == {"all_first_pass": True, "fail_sample_seed": SECOND_SEED,
                                   "fail_sample_size": SECOND_FAILS}  # fmt: skip
    sample = second_fail_sample(first_fails)
    targeted = {i for i in first_fails if tables[i]["status"] == "unverified"
                or any(k["result"] == "wrong" for k in first[i]["key_comparisons"])}
    need_second = sorted({i for i, v in first.items()
                          if v["verdict"] == "pass" or v["bucket"] == "not_a_table"}
                         | set(sample) | targeted | EXTRA_SECOND)  # fmt: skip
    second = {i: load(out / "verdicts/second" / f"{i}.json") for i in need_second}
    settled_dir = out / "verdicts/settled"
    final, disagreements = {}, []
    for i in judged:
        a = first[i]
        b = second.get(i)
        outcome = (a["bucket"] or a["verdict"], b and (b["bucket"] or b["verdict"]))
        if b and outcome[0] != outcome[1]:
            disagreements.append(i)
            final[i] = load(settled_dir / f"{i}.json")  # missing: the third reading is owed
        else:
            final[i] = a
    keycomp = json.loads((out / "keycomp.json").read_text())["comparisons"]
    manifest = json.loads((HERE / "keycomp-manifest.json").read_text())
    assert [k["id"] for k in keycomp] == [k["id"] for k in manifest["comparisons"]]

    rows, unconfirmed = [], []
    for i in judged:
        v, t = final[i], tables[i]
        material = json.loads((out / "tables" / f"{i}.json").read_text())
        for e in v["errors"]:
            if not confirmed(e, material):
                unconfirmed.append({"id": i, "type": e["type"]})
        rows.append({"id": i, "status": t["status"], "form": t["form"], "bucket": v["bucket"],
                     "q13": v["q13"], "verdict": v["verdict"], "continued": v["continued"],
                     "pass_cellwise": v.get("pass_cellwise"),
                     "data_points": v["data_points"], "data_points_exact": v["data_points_exact"],
                     "ambiguous": len(v["ambiguous"]),
                     "errors": dict(Counter(e["type"] for e in v["errors"])),
                     "errors_complete": v["errors_complete"],
                     "numbers_missing": t["numbers"]["missing"], "numbers_extra": t["numbers"]["extra"],
                     "settled": i in disagreements,
                     "verdict_sha256": {r: sha((out / "verdicts" / r / f"{i}.json").read_bytes())
                                        for r in ("first", "second", "settled")
                                        if (out / "verdicts" / r / f"{i}.json").exists()}})  # fmt: skip
        if v["verdict"] in ("pass", "fail") and v["errors_complete"]:  # criteria §4's verdict rule
            share = len(v["errors"]) / v["data_points"]
            assert (v["verdict"] == "pass") == (share <= (0.05 if v["q13"] == "complex" else 0)), i

    tables_judged = [r for r in rows if r["bucket"] is None]
    judgeable = [r for r in tables_judged if r["verdict"] in ("pass", "fail")]

    def pass_rate(subset):
        return rate(sum(r["verdict"] == "pass" for r in subset), len(subset))

    def cellwise_rate(subset):
        return rate(sum(bool(r["pass_cellwise"]) for r in subset), len(subset))

    status_by_verdict = {f"{s}/{v}": sum(r["status"] == s and r["verdict"] == v for r in judgeable)
                         for s in ("disputed", "unverified") for v in ("pass", "fail")}  # fmt: skip
    kc_rows = []
    for k in keycomp:
        tid = k["table_id"]
        if tid is None or tid not in final or final[tid]["bucket"]:
            result = "wrong"  # criteria §5: no table block, or not a table
        else:
            given = {x["id"]: x["result"] for x in final[tid]["key_comparisons"]}
            result = given[k["id"]]  # KeyError: the judge skipped a comparison
        twice = tid in second and tid not in disagreements and not final[tid]["bucket"]
        other = twice and {x["id"]: x["result"] for x in second[tid]["key_comparisons"]}[k["id"]]
        kc_rows.append({"id": k["id"], "section": k["section"], "table_id": tid, "result": result,
                        "second_result": other or None,
                        "status": tables[tid]["status"] if tid else None,
                        "table_verdict": final[tid]["verdict"] if tid in final else None})  # fmt: skip

    agree = Counter({f"{k}/{a}": 0 for k in ("pass", "fail_sample", "fail_targeted", "not_a_table")
                     for a in ("agree", "disagree")})  # fmt: skip
    for i in second:
        kind = first[i]["bucket"] or ("pass" if first[i]["verdict"] == "pass"
                                      else "fail_sample" if i in sample else "fail_targeted")
        agree[f"{kind}/{'agree' if i not in disagreements else 'disagree'}"] += 1
    controls = []
    for i, c in inv["controls"].items():
        v = final.get(i, {})
        cellwise = "pass" if v.get("pass_cellwise") else v.get("verdict") and "fail"
        controls.append({"id": i, **c, "ours": v.get("verdict"), "ours_cellwise": cellwise})
    e0 = [c for c in controls if c.get("source") == "#84 E0"]
    q15 = {name: {"fragments": ids, "verdicts": [final[i]["verdict"] for i in ids],
                  "logical_table": "fail (Q15: not joined)"}
           for name, ids in inv["buckets"]["q15_logical_tables"].items()}  # fmt: skip

    fragments = {i for ids in inv["buckets"]["q15_logical_tables"].values() for i in ids}
    summary = {
        "tables": len(tables), "document_index": len(inv["buckets"]["document_index"]),
        "not_a_table": sum(r["bucket"] == "not_a_table" for r in rows),
        "undelivered": len(inv["buckets"]["undelivered"]),
        "unjudgeable": sum(r["verdict"] == "unjudgeable" for r in tables_judged),
        "judgeable": len(judgeable),
        "pass_rate": pass_rate(judgeable),
        "pass_rate_cellwise": cellwise_rate(judgeable),
        "pass_rate_cellwise_by_q13": {q: cellwise_rate([r for r in judgeable if r["q13"] == q])
                                      for q in ("general", "complex")},
        "pass_rate_cellwise_by_form": {f: cellwise_rate([r for r in judgeable if r["form"] == f])
                                       for f in ("markdown", "html")},
        "pass_rate_by_q13": {q: pass_rate([r for r in judgeable if r["q13"] == q])
                             for q in ("general", "complex")},
        "pass_rate_by_form": {f: pass_rate([r for r in judgeable if r["form"] == f])
                              for f in ("markdown", "html")},
        "pass_rate_by_status": {s: pass_rate([r for r in judgeable if r["status"] == s])
                                for s in ("unverified", "disputed")},
        "status_by_verdict": status_by_verdict,
        "status_by_verdict_cellwise": {
            f"{s}/{v}": sum(r["status"] == s and ("pass" if r["pass_cellwise"] else "fail") == v
                            for r in judgeable)
            for s in ("disputed", "unverified") for v in ("pass", "fail")},
        "data_points": {"judgeable": sum(r["data_points"] for r in judgeable),
                        "all_exact": all(r["data_points_exact"] for r in judgeable)},
        "errors": {ty: sum(r["errors"].get(ty, 0) for r in judgeable) for ty in TYPES},
        "errors_lower_bound": sum(not r["errors_complete"] for r in judgeable),
        "q16_ambiguous_points": sum(r["ambiguous"] for r in judgeable),
        "q15": q15,
        "pass_rate_q15_logical": rate(
            sum(r["verdict"] == "pass" for r in judgeable if r["id"] not in fragments),
            sum(r["id"] not in fragments for r in judgeable) + len(q15)),
        "key_comparisons": {"total": len(kc_rows),
                            # restatements share table and values; one quoting none counts once
                            "distinct": len({(k["table_id"], tuple(sorted(k["values"])))
                                             for k in keycomp if k["values"]})
                            + sum(not k["values"] for k in keycomp),
                            "correct": sum(k["result"] == "correct" for k in kc_rows),
                            "wrong": sum(k["result"] == "wrong" for k in kc_rows),
                            "not_on_this_table": [k["id"] for k in kc_rows
                                                  if k["result"] == "not_on_this_table"],
                            "judged_twice": sum(k["second_result"] is not None for k in kc_rows),
                            "split_between_judges": [k["id"] for k in kc_rows if k["second_result"]
                                                     and k["second_result"] != k["result"]],
                            "on_no_table_block": sum(k["table_id"] is None for k in kc_rows),
                            "wrong_by_status": {s: sum(k["status"] == s and k["result"] == "wrong"
                                                       for k in kc_rows)
                                                for s in ("disputed", "unverified")}},
        "judges": {"second": len(second), "agreement": dict(agree), "settled": len(disagreements)},
        "controls": {"e0_agree": sum(c["verdict"] == c["ours"] for c in e0), "e0": len(e0),
                     "e0_by_hand_agree": sum(c["verdict"] == c["ours"] for c in e0 if c["by_hand"]),
                     "e0_by_hand": sum(c["by_hand"] for c in e0),
                     "e0_agree_cellwise": sum(c["verdict"] == c["ours_cellwise"] for c in e0),
                     "161_fail": sum(c.get("161") == "wrong" and c["ours"] == "fail" for c in controls),
                     "161_fail_cellwise": sum(c.get("161") == "wrong" and c["ours_cellwise"] == "fail"
                                              for c in controls),
                     "161": sum(c.get("161") == "wrong" for c in controls),
                     "153_agree": sum((c["153"] == "meaning_changed") == (c["ours"] == "fail")
                                      for c in e0),
                     "e0_agree_unsmoked": sum(c["verdict"] == c["ours"] for c in e0
                                              if c["id"] not in SMOKED),
                     "e0_unsmoked": sum(c["id"] not in SMOKED for c in e0),
                     "161_fail_cellwise_unsmoked": sum(c.get("161") == "wrong"
                                                       and c["ours_cellwise"] == "fail"
                                                       and c["id"] not in SMOKED
                                                       for c in controls),
                     "153_agree_cellwise": sum((c["153"] == "meaning_changed")
                                               == (c["ours_cellwise"] == "fail") for c in e0)},
        "unconfirmed_citations": len(unconfirmed),
        "mechanical_missing_but_pass": [r["id"] for r in judgeable
                                        if r["verdict"] == "pass" and r["numbers_missing"]],
    }  # fmt: skip
    assert summary["document_index"] + summary["not_a_table"] + summary["unjudgeable"] + \
        summary["judgeable"] == summary["tables"], "a table is counted twice or not at all"
    assert sum(status_by_verdict.values()) == len(judgeable)
    EVIDENCE.write_text(json.dumps({
        "summary": summary, "tables": rows, "key_comparisons": kc_rows, "controls": controls,
        "unconfirmed_citations": unconfirmed, "second_fail_sample": sample,
        "disagreements": disagreements}, indent=1) + "\n")  # fmt: skip
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]).expanduser())
