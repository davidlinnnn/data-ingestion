"""The judging arithmetic of assess.py: the second round, the final reading, the denominators and
the pack self-check, on made-up verdicts and packs."""

import hashlib
import json

import assess
import pytest


def verdict(tid, outcome="pass", q13="general", errors=0, points=10, cellwise=True, kc=()):
    return {"id": tid, "round": "first", "bucket": "not_a_table" if outcome == "not_a_table" else None,
            "q13": q13, "q13_reasons": [], "continued": False, "data_points": points,
            "data_points_exact": True, "ambiguous": [],
            "errors": [{"type": "altered", "value": "1", "row_key": "r", "col_key": "c", "delivered": "2"}] * errors,
            "errors_complete": True, "structural_defects": [],
            "verdict": None if outcome == "not_a_table" else outcome,
            "pass_cellwise": cellwise if outcome == "pass" else None, "unjudgeable_reason": None,
            "key_comparisons": [{"id": k, "result": r, "why": ""} for k, r in kc], "notes": ""}  # fmt: skip


def write(tmp_path, round_, v):
    d = tmp_path / "verdicts" / round_
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{v['id']}.json").write_text(json.dumps(v))


def test_second_round_takes_every_rule():
    fails = [f"F{n:02d}" for n in range(30)]  # more fails than the seeded sample's 15
    sample = set(assess.p82.second_fail_sample(fails))
    u, w, r = [i for i in fails if i not in sample][:3]  # each rule tested outside the sample
    first = {"A": verdict("A"), "N": verdict("N", "not_a_table")}
    first |= {i: verdict(i, "fail", errors=1, kc=[("K", "wrong" if i == w else "correct")]) for i in fails}
    status = {i: "unverified" if i == u else "disputed" for i in first}
    assert set(assess.need_second(first, status, {r})) == {"A", "N", u, w, r} | sample


def test_final_reading_settles_a_disagreement(tmp_path):
    write(tmp_path, "first", verdict("A"))
    write(tmp_path, "second", verdict("A", "fail", errors=1))
    write(tmp_path, "settled", verdict("A", "fail", errors=1))
    write(tmp_path, "first", verdict("B"))
    write(tmp_path, "second", verdict("B"))
    final = assess.final_verdicts(tmp_path, ["A", "B"], {"A": "disputed", "B": "disputed"}, set())
    assert final["A"]["verdict"] == "fail" and final["A"]["settled"]
    assert final["B"]["verdict"] == "pass" and "settled" not in final["B"]


def test_final_reading_without_the_owed_third_reading_fails(tmp_path):
    write(tmp_path, "first", verdict("A"))
    write(tmp_path, "second", verdict("A", "fail", errors=1))
    with pytest.raises(FileNotFoundError):
        assess.final_verdicts(tmp_path, ["A"], {"A": "disputed"}, set())


def test_the_pass_rule_is_checked(tmp_path):
    wrong = verdict("A", "fail", q13="complex", errors=1, points=100)  # 1% is a pass
    write(tmp_path, "first", wrong)
    write(tmp_path, "second", wrong)
    with pytest.raises(AssertionError):
        assess.final_verdicts(tmp_path, ["A"], {"A": "disputed"}, set())


def test_a_crop_not_delivered_stays_in_the_denominator():
    rows = [{"per_row": assess.outcome(None), "cellwise": assess.outcome(None, True),
             "per_row_298": "fail", "cellwise_298": "fail"},
            {"per_row": assess.outcome(verdict("A", cellwise=False)),
             "cellwise": assess.outcome(verdict("A", cellwise=False), True),
             "per_row_298": "fail", "cellwise_298": "fail"}]  # fmt: skip
    t = assess.tally(rows)
    assert (t["n"], t["pass"], t["pass_cellwise"], t["not_delivered"]) == (2, 1, 0, 1)
    assert t["moves"] == {"fail->not_delivered": 1, "fail->pass": 1}


def test_status_of_panels():
    assert assess.status_of([{"kind": "original", "disputed": True}]) is None
    assert assess.status_of([{"kind": "panel", "disputed": False}, {"kind": "panel", "disputed": True}]) == "disputed"
    assert assess.status_of([{"kind": "panel", "disputed": False}, {"kind": "joined", "disputed": True}]) == "unverified"


def test_retest_counts_differing_cells():
    a = {"state": "mapped", "panels": [{"grid": [["h", "x"], ["r", "1"]]}]}
    b = {"state": "mapped", "panels": [{"grid": [["h", "x"], ["r", "2"]]}]}
    out = assess.retest({"B-1": a, "T": b, "B-2": a, "U": {"state": "no_valid_answer"}}, {"B-1": "T", "B-2": "U"})
    assert out["B-1"] == {"twin": "T", "comparable": True, "panels": [1, 1], "same_shape": True,
                          "cells_differing": 1, "cells_digits_differing": 1, "identical": False}  # fmt: skip
    assert out["B-2"] == {"twin": "U", "comparable": False}


def pack_dir(tmp_path, ids, path_word="x"):
    out = tmp_path / "judging"
    (out / "tables").mkdir(parents=True)
    (out / "packs").mkdir()
    (out / "judge-task.md").write_text("rules")
    tables = []
    for tid in ids:
        png, material = f"png {tid}".encode(), f"material {tid}".encode()
        (out / "tables" / f"{tid}-crop.png").write_bytes(png)
        (out / "tables" / f"{tid}.json").write_bytes(material)
        tables.append({"id": tid, "images": {"crop": hashlib.sha256(png).hexdigest()},
                       "material_sha256": hashlib.sha256(material).hexdigest()})  # fmt: skip
    lines = ["# Pack first-01", ""] + [f"## {tid} (page 1)\n- Zoomed crop: `/{path_word}/{tid}-crop.png`" for tid in ids]
    (out / "packs" / "first-01.md").write_text("\n".join(lines))
    return out, {"tables": tables}


def test_selfcheck_passes_a_clean_pack(tmp_path):
    out, inventory = pack_dir(tmp_path, ["A", "B"])
    assert assess.selfcheck(out, inventory, ["C"]) == 2


@pytest.mark.parametrize("breakage", ["twice", "hash", "leak", "excluded"])
def test_selfcheck_refuses(tmp_path, breakage):
    out, inventory = pack_dir(tmp_path, ["A", "B"], path_word="vlm" if breakage == "leak" else "x")
    excluded = []
    if breakage == "twice":
        (out / "packs" / "first-02.md").write_text("## A (page 1)")
    elif breakage == "hash":
        (out / "tables" / "B-crop.png").write_bytes(b"other")
    elif breakage == "excluded":
        excluded = ["A"]
    with pytest.raises(AssertionError):
        assess.selfcheck(out, inventory, excluded)
