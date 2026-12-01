"""#298: the candidate with cell matching off, judged by #82's rules and tools, and compared with #82.

    .venv/bin/python docs/validation/298/cellmatch.py inventory CONTENT ARCHIVE OUT OUT82
    .venv/bin/python docs/validation/298/cellmatch.py pack OUT ROUND [ID...]
    .venv/bin/python docs/validation/298/cellmatch.py second OUT
    .venv/bin/python docs/validation/298/cellmatch.py score OUT
    .venv/bin/python docs/validation/298/cellmatch.py compare

#82's prepare.py and score.py do the work, pointed at this directory's inventory.json and
evidence.json; the judges get #82's judge.md and criteria §1-§5 unchanged. CONTENT holds the
candidate's content objects (docs/validation/81/map_corpus.py over this run), OUT (outside git)
this run's judge material and verdicts, OUT82 #82's, for the frozen key comparisons.

`inventory` refuses a candidate whose table blocks are not #82's (id, ref, kind, page, box), so
every table and key comparison pairs one to one with #82's. Its controls are #84's decided
verdicts and #153's labels of the cellFalse variant (cell matching off), matched by page and box,
each marked with whether #84's delivered cells are the candidate's. `second` prints the ids the
second round judges: criteria §6's, plus every first-round fail that #82 passed (README §
Frozen). `compare` writes compare.json: per table and key comparison, #82 against this run.
"""

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
V82 = HERE.parent / "82"
sys.path.insert(0, str(V82))
import prepare as p82  # noqa: E402
import score as s82  # noqa: E402

p82.INVENTORY = s82.INVENTORY = HERE / "inventory.json"
s82.EVIDENCE = HERE / "evidence.json"
CONFIRM = "cell-matching-confirm"
SEMANTIC_CELLFALSE = "table/results/cellFalse-v4.json"


def cells(texts) -> set[str]:
    """Cell texts as a set, split at " - ": #84's rendering repeats spanned cells and joins
    header levels with " - " (on #84's E0 controls against #82's content, 14 of 15 equal)."""
    return {p for t in texts for p in " ".join(t.split()).split(" - ") if p}


def cellfalse_controls(archive: Path, tables: list[dict], content_dir: Path) -> dict[str, dict]:
    """#84's decided cellFalse verdicts on the corpus papers, #153's label of the same table, and
    whether #84's audit found it a semantic regression of cell matching off."""
    gold = archive / p82.TABLE_GOLD
    final = json.loads((gold / CONFIRM / "per-table-final.json").read_text())
    decided = {r["id"]: r for r in final if r["variant"] == "cellFalse" and r["channel"] == "RAW"
               and r["verdict"] in ("PASS", "FAIL")}  # fmt: skip
    labels = {r["id"].removeprefix("table/cellFalse/"): r["label"]
              for r in map(json.loads, (archive / p82.LABELS_153).read_text().splitlines())
              if r["id"].startswith("table/cellFalse/")}  # fmt: skip
    audit = json.loads((gold / CONFIRM / "regression-audit/adjudication.json").read_text())
    regressions = {c["id"] for c in audit["cases"] if c["confirmed_semantic_regression"]}
    grids = {}
    for paper in {t["paper"] for t in tables}:
        content = json.loads((content_dir / f"{paper}.json").read_text())
        for e in content["enrichments"]:
            if e["method_ref"]["id"] == "table-status":
                grids[(paper, e["target_refs"][0])] = cells(c["text"] for c in e["content"]["grid"]["cells"])
    out = {}
    for table in json.loads((gold / SEMANTIC_CELLFALSE).read_text())["semantic_tables"]:
        if table["id"] not in decided or not table["job_id"].startswith("P-"):  # F-: not our corpus
            continue
        (native,) = table["native_tables"]
        prov = native["prov"][0]
        paper = str(int(table["job_id"].split("-")[1]))
        best, overlap = None, 0.0
        for t in tables:
            if t["paper"] == paper and t["page"] == prov["page_no"]:
                a, b = prov["bbox"], t["bbox"]
                inter = max(min(a["r"], b["r"]) - max(a["l"], b["l"]), 0) * max(min(a["t"], b["t"]) - max(a["b"], b["b"]), 0)
                union = (a["r"] - a["l"]) * (a["t"] - a["b"]) + (b["r"] - b["l"]) * (b["t"] - b["b"]) - inter
                if union and inter / union > overlap:
                    best, overlap = t, inter / union
        assert best and overlap >= 0.5, (table["id"], overlap)
        (delivered,) = (r for d in table["delivery"] for r in d["RAW_rendered_tables"])
        theirs = cells([*delivered["headers"], *(c for row in delivered["rows"] for c in row)])
        out[best["id"]] = {"source": "#84 cellFalse", "verdict": decided[table["id"]]["verdict"].lower(),
                           "q13": decided[table["id"]]["Q13"], "153": labels[table["id"]],
                           "84_regression": table["id"] in regressions, "overlap": round(overlap, 3),
                           "cells_identical": theirs == grids[(paper, best["ref"])]}  # fmt: skip
    assert len(out) == len(decided) - sum(i.startswith("F-") for i in decided), "a control did not match"
    assert sum(c["84_regression"] for c in out.values()) == len(regressions) == 3, "#84 found 3"
    return out


def inventory(content_dir: Path, archive: Path, out: Path, out82: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    keycomp = (out82 / "keycomp.json").read_bytes()
    frozen = json.loads((V82 / "keycomp-manifest.json").read_text())["comparisons_sha256"]
    assert p82.sha(keycomp) == frozen, "not #82's frozen key comparisons"
    (out / "keycomp.json").write_bytes(keycomp)
    p82.inventory(content_dir, archive, out)
    inv = json.loads(p82.INVENTORY.read_text())
    ours = {t["id"]: t for t in json.loads((V82 / "inventory.json").read_text())["tables"]}
    assert [t["id"] for t in inv["tables"]] == list(ours), "the candidate's table blocks are not #82's"
    for t in inv["tables"]:
        theirs = ours[t["id"]]
        assert (t["ref"], t["kind"], t["page"]) == (theirs["ref"], theirs["kind"], theirs["page"]), t["id"]
        assert all(abs(t["bbox"][k] - theirs["bbox"][k]) <= 1 for k in "lrtb"), t["id"]
        t["markdown_same_as_82"] = t["markdown_sha256"] == theirs["markdown_sha256"]
        t["status_82"] = theirs["status"]
    inv["source"] = "#298 run1, cell matching off, mapped by docs/validation/81/map_corpus.py (canonical-mapping@1)"
    inv["controls"] = cellfalse_controls(archive, inv["tables"], content_dir)
    inv["counts"]["markdown_same_as_82"] = sum(t["markdown_same_as_82"] for t in inv["tables"])
    inv["counts"]["controls_cells_identical"] = sum(c["cells_identical"] for c in inv["controls"].values())
    p82.INVENTORY.write_text(json.dumps(inv, indent=1) + "\n")
    print(json.dumps(inv["counts"]))


def verdicts_82() -> dict[str, dict]:
    return {r["id"]: r for r in json.loads((V82 / "evidence.json").read_text())["tables"]}


def regressions(out: Path) -> set[str]:
    """First-round fails of tables #82 passed: each gets a second judge (README § Frozen)."""
    before = verdicts_82()
    first = out / "verdicts/first"
    return {i for i, r in before.items() if r["verdict"] == "pass"
            and s82.load(first / f"{i}.json")["verdict"] == "fail"}  # fmt: skip


def second(out: Path) -> None:
    tables = {t["id"]: t for t in json.loads(p82.INVENTORY.read_text())["tables"] if t["kind"] != "document_index"}
    first = {i: s82.load(out / "verdicts/first" / f"{i}.json") for i in tables}
    fails = [i for i, v in first.items() if v["verdict"] == "fail"]
    targeted = {i for i in fails if tables[i]["status"] == "unverified"
                or any(k["result"] == "wrong" for k in first[i]["key_comparisons"])}  # fmt: skip
    need = ({i for i, v in first.items() if v["verdict"] == "pass" or v["bucket"] == "not_a_table"}
            | set(p82.second_fail_sample(fails)) | targeted | regressions(out))  # fmt: skip
    print(" ".join(sorted(need)))


def score(out: Path) -> None:
    s82.EXTRA_SECOND = regressions(out)
    s82.main(out)


def compare() -> None:
    """Per table and key comparison, #82's final reading against this run's; ids and counts only."""
    evidence = json.loads(s82.EVIDENCE.read_text())
    before, after = verdicts_82(), {r["id"]: r for r in evidence["tables"]}
    tables = {t["id"]: t for t in json.loads(p82.INVENTORY.read_text())["tables"]}
    assert after.keys() == before.keys(), "a table is judged on one side only"

    def outcome(r: dict, cellwise: bool = False) -> str:
        if r["bucket"] or r["verdict"] not in ("pass", "fail"):
            return r["bucket"] or r["verdict"]
        return "pass" if (r["pass_cellwise"] if cellwise else r["verdict"] == "pass") else "fail"

    rows = []
    for i, now in after.items():
        then = before[i]
        rows.append({"id": i, "form": tables[i]["form"], "q13": now["q13"], "q13_82": then["q13"],
                     "markdown_same_as_82": tables[i]["markdown_same_as_82"],
                     "status": tables[i]["status"], "status_82": tables[i]["status_82"],
                     "per_row": [outcome(then), outcome(now)],
                     "cellwise": [outcome(then, True), outcome(now, True)],
                     "errors": [then["errors"], now["errors"]],
                     "data_points": [then["data_points"], now["data_points"]],
                     "judged_twice": ["second" in then["verdict_sha256"], "second" in now["verdict_sha256"]]})  # fmt: skip

    def moved(key: str, frm: str, to: str, subset=rows) -> list[str]:
        return [r["id"] for r in subset if r[key] == [frm, to]]

    same = [r for r in rows if r["markdown_same_as_82"]]
    changed = [r for r in rows if not r["markdown_same_as_82"]]
    kc_before = {k["id"]: k for k in json.loads((V82 / "evidence.json").read_text())["key_comparisons"]}
    assert kc_before.keys() == {k["id"] for k in evidence["key_comparisons"]}, "a key comparison on one side only"
    kc_rows = [{"id": k["id"], "table_id": k["table_id"], "result": [kc_before[k["id"]]["result"], k["result"]],
                "status": [kc_before[k["id"]]["status"], k["status"]]} for k in evidence["key_comparisons"]]  # fmt: skip
    controls = evidence["controls"]
    judged = {c["id"]: c for c in controls if c["ours"] in ("pass", "fail")}
    summary = {
        "tables": len(rows), "markdown_same_as_82": len(same),
        "per_row": {"regressions": moved("per_row", "pass", "fail", changed),
                    "improvements": moved("per_row", "fail", "pass", changed),
                    "flips_on_identical_tables": [r["id"] for r in same if r["per_row"][0] != r["per_row"][1]]},
        "cellwise": {"regressions": moved("cellwise", "pass", "fail", changed),
                     "improvements": moved("cellwise", "fail", "pass", changed),
                     "flips_on_identical_tables": [r["id"] for r in same if r["cellwise"][0] != r["cellwise"][1]]},
        "outcome_moves": dict(Counter(f"{r['per_row'][0]}->{r['per_row'][1]}" for r in rows)),
        "status_moves": dict(Counter(f"{r['status_82']}->{r['status']}" for r in rows)),
        "key_comparisons": dict(Counter(f"{k['result'][0]}->{k['result'][1]}" for k in kc_rows)),
        "regressions_of_84": {c["id"]: {"per_row": [outcome(before[c["id"]]), c["ours"]],
                                        "cellwise": [outcome(before[c["id"]], True), c["ours_cellwise"]]}
                              for c in controls if c.get("84_regression")},
        "controls_cellfalse": {
            scope: {"n": len(group), "agree": sum(c["verdict"] == c["ours"] for c in group),
                    "agree_cellwise": sum(c["verdict"] == c["ours_cellwise"] for c in group),
                    "153_agree": sum((c["153"] == "meaning_changed") == (c["ours"] == "fail") for c in group),
                    "153_agree_cellwise": sum((c["153"] == "meaning_changed") == (c["ours_cellwise"] == "fail")
                                              for c in group)}
            for scope, group in (("all", list(judged.values())),
                                 ("cells_identical", [c for c in judged.values() if c["cells_identical"]]))},
    }  # fmt: skip
    (HERE / "compare.json").write_text(json.dumps({"summary": summary, "tables": rows,
                                                   "key_comparisons": kc_rows}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    command, args = sys.argv[1], [Path(a).expanduser() for a in sys.argv[2:]]
    if command == "inventory":
        inventory(*args[:4])
    elif command == "pack":
        p82.pack(args[0], sys.argv[3], sys.argv[4:])
    elif command == "second":
        second(args[0])
    elif command == "score":
        score(args[0])
    elif command == "compare":
        compare()
    else:
        sys.exit(f"unknown command {command!r}: inventory, pack, second, score or compare")
