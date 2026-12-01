"""#82: an independent recompute of the report's headline numbers from the raw verdicts.

    python3 -I docs/validation/82/recompute.py OUT

Written by a separate agent session from the rules in README § What was judged, without reading
`score.py` or `evidence.json`; its output matched `score.py`'s summary on every number.
Prints counts only; never prints cell text, statements, notes or `why` fields.
"""
import json
import os
import sys
from collections import Counter

OUT = os.path.expanduser(sys.argv[1])
INV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inventory.json")
KC = os.path.join(OUT, "keycomp.json")
VD = os.path.join(OUT, "verdicts")


def load_dir(name):
    d = os.path.join(VD, name)
    out = {}
    for f in os.listdir(d):
        if f.endswith(".json"):
            v = json.load(open(os.path.join(d, f)))
            assert v["id"] == f[:-5]
            out[v["id"]] = v
    return out


def outcome(v):
    return v["bucket"] if v["bucket"] is not None else v["verdict"]


def rate(n, d):
    return f"{n}/{d}"


inv = json.load(open(INV))
tables = {t["id"]: t for t in inv["tables"]}
assert len(tables) == len(inv["tables"])
first, second, settled = load_dir("first"), load_dir("second"), load_dir("settled")

judged_ids = {i for i, t in tables.items() if t["kind"] != "document_index"}
assert set(first) == judged_ids, "first/ must cover exactly the non-document_index tables"
assert set(second) <= judged_ids and set(settled) <= judged_ids

# Rule 2: final file per table; second/ contributes only its outcome.
final, disagreements = {}, []
for i in judged_ids:
    f = first[i]
    if i in second and outcome(second[i]) != outcome(f):
        disagreements.append(i)
        assert i in settled, f"{i}: first/second disagree but no settled file"
        final[i] = settled[i]
    else:
        final[i] = f
settled_unused = sorted(set(settled) - set(disagreements))

not_a_table = [i for i in judged_ids if final[i]["bucket"] == "not_a_table"]
other_bucket = [i for i in judged_ids if final[i]["bucket"] not in (None, "not_a_table")]
unjudgeable = [i for i in judged_ids if final[i]["bucket"] is None and final[i]["verdict"] not in ("pass", "fail")]
judgeable = [i for i in judged_ids if final[i]["bucket"] is None and final[i]["verdict"] in ("pass", "fail")]
assert not other_bucket
assert Counter(not_a_table + unjudgeable + judgeable) == Counter(judged_ids), "each table counted exactly once"


def cellwise(i):
    v = final[i]
    return "pass" if v["verdict"] == "pass" and v["pass_cellwise"] is True else "fail"


def by(key_fn, outcome_fn=lambda i: final[i]["verdict"]):
    groups = {}
    for i in judgeable:
        groups.setdefault(key_fn(i), []).append(i)
    return {k: rate(sum(outcome_fn(i) == "pass" for i in g), len(g)) for k, g in sorted(groups.items(), key=lambda kv: str(kv[0]))}


def grid(outcome_fn):
    c = Counter((tables[i]["status"], outcome_fn(i)) for i in judgeable)
    return {s: {o: c[(s, o)] for o in ("pass", "fail")} for s in ("disputed", "unverified")}


errors = Counter(e["type"] for i in judgeable for e in (final[i]["errors"] or []))
errors_incomplete = sum(final[i]["errors_complete"] is False for i in judgeable)

# Key comparisons (rule 4)
comps = json.load(open(KC))["comparisons"]
kc_res, kc_wrong_by_status, kc_missing, kc_missing_fixed_resolves = Counter(), Counter(), 0, 0
for c in comps:
    tid = c["table_id"]
    assert tid in judged_ids, "key comparison on a document_index or unknown table"
    v = final[tid]
    if v["bucket"] == "not_a_table":
        r = "wrong"
    else:
        hits = [k["result"] for k in (v["key_comparisons"] or []) if k["id"] == c["id"]]
        assert len(hits) <= 1
        if not hits:
            kc_missing += 1
            fx = c.get("table_id_fixed")
            if fx in final and any(k["id"] == c["id"] for k in final[fx]["key_comparisons"] or []):
                kc_missing_fixed_resolves += 1
            r = "missing"
        else:
            r = hits[0]
    kc_res[r] += 1
    if r == "wrong":
        kc_wrong_by_status[tables[tid]["status"]] += 1
assert kc_res["correct"] + kc_res["wrong"] + kc_res["not_on_this_table"] + kc_res["missing"] == len(comps)

# Second-judge agreement, split by first outcome
agree = {}
for i in second:
    fo = outcome(first[i])
    a = agree.setdefault(fo, {"agree": 0, "disagree": 0})
    a["agree" if outcome(second[i]) == fo else "disagree"] += 1

# Controls
controls = inv["controls"]
e0 = {k: c for k, c in controls.items() if c.get("source") == "#84 E0"}
w161 = [k for k, c in controls.items() if c.get("161") == "wrong"]
assert all(k in judged_ids for k in list(e0) + w161)
e0_nonjudgeable = [k for k in e0 if k not in judgeable]
w161_nonjudgeable = [k for k in w161 if k not in judgeable]
e0_agree = sum(final[k]["bucket"] is None and final[k]["verdict"] == c["verdict"] for k, c in e0.items())
e0_agree_cell = sum(k in judgeable and cellwise(k) == c["verdict"] for k, c in e0.items())

out = {
    "counts": {
        "total_tables": len(tables),
        "document_index": len(tables) - len(judged_ids),
        "not_a_table": len(not_a_table),
        "unjudgeable": len(unjudgeable),
        "judgeable": len(judgeable),
    },
    "pass_rate": rate(sum(final[i]["verdict"] == "pass" for i in judgeable), len(judgeable)),
    "cellwise_pass_rate": rate(sum(cellwise(i) == "pass" for i in judgeable), len(judgeable)),
    "pass_rate_by_q13": by(lambda i: final[i]["q13"]),
    "pass_rate_by_form": by(lambda i: tables[i]["form"]),
    "pass_rate_by_status": by(lambda i: tables[i]["status"]),
    "cellwise_pass_rate_by_q13": by(lambda i: final[i]["q13"], cellwise),
    "cellwise_pass_rate_by_form": by(lambda i: tables[i]["form"], cellwise),
    "cellwise_pass_rate_by_status": by(lambda i: tables[i]["status"], cellwise),
    "status_x_verdict": grid(lambda i: final[i]["verdict"]),
    "status_x_cellwise": grid(cellwise),
    "errors_by_type_judgeable": dict(sorted(errors.items())),
    "judgeable_errors_complete_false": errors_incomplete,
    "key_comparisons": {
        "total": len(comps),
        "correct": kc_res["correct"],
        "wrong": kc_res["wrong"],
        "not_on_this_table": kc_res["not_on_this_table"],
        "wrong_by_status": dict(sorted(kc_wrong_by_status.items())),
    },
    "second_judge": {
        "n_second": len(second),
        "by_first_outcome": dict(sorted(agree.items())),
        "disagreements": len(disagreements),
        "settled": len(settled),
    },
    "controls": {
        "e0_count": len(e0),
        "e0_agree": rate(e0_agree, len(e0)),
        "e0_agree_cellwise": rate(e0_agree_cell, len(e0)),
        "w161_count": len(w161),
        "w161_we_fail": sum(k in judgeable and final[k]["verdict"] == "fail" for k in w161),
        "w161_we_fail_cellwise": sum(k in judgeable and cellwise(k) == "fail" for k in w161),
    },
    "checks": {
        "each_table_once": True,
        "kc_lookup_missing": kc_missing,
        "kc_missing_resolved_by_table_id_fixed": kc_missing_fixed_resolves,
        "settled_files_not_used": len(settled_unused),
        "e0_controls_not_judgeable": len(e0_nonjudgeable),
        "w161_controls_not_judgeable": len(w161_nonjudgeable),
        "not_a_table_with_errors_listed": sum(bool(final[i]["errors"]) for i in not_a_table),
    },
}
print(json.dumps(out, indent=1))
