"""#400: scores of the answers run.py stored (DATA/answers/LABEL), by plan.md's rules.

    .venv/bin/python docs/validation/400/score.py COMMAND

reproduce  the scorers on earlier answers: #352's stored fields (117/141, latency-p95 0/24) and
           #211's run 1 (diagnosis 83/88)
pilot      the pilot set's charts and descriptions, printed (in-sample, for the prompt's rounds)
charts     acceptance items 1-4 and 6 (charts, maps, figure_type, the random 20) on the final
           answers -> evidence-charts.json
sheets     the blind judge packs with controls -> DATA/judge/
readers    the Fable reader's packs -> DATA/judge/reader-packs/
judged     the judge and the reader merged: items 5 and 6 -> evidence-judge.json

Evidence files hold counts, ids, image names and sha256 values; no third-party text.
"""

import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))

run = None


def runner():
    global run
    if run is None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("run400", HERE / "run.py")
        assert spec and spec.loader
        run = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(run)
    return run


DATA = Path.home() / "kp-data/400"
ARCHIVE = Path.home() / "archive/data-ingestion-wip-2026-10-21/untracked"
PDF_CHARTS = (6, 16, 17, 21, 22)
PDF_BAR = 82  # the lowest of #211's three runs
PACK = 14
SEED = 400


def answers(label: str) -> dict[str, dict]:
    """id -> the parsed content (None when the answer failed)."""
    found = {}
    for p in sorted((DATA / "answers" / label).glob("*.json")):
        a = json.loads(p.read_text())
        found[a["id"]] = (a.get("parsed") or {}).get("content")
    return found


def score352():
    return runner().load("score352", REPO / "docs/validation/352/score.py")


def score199():
    return runner().load("score199", REPO / "docs/validation/199/score.py")


# --- charts ------------------------------------------------------------------------------------


def md_charts(found: dict[str, dict]) -> list[dict]:
    """#351's chart gold under #352's score_chart, for every chart image in found."""
    s = score352()
    rows = []
    for (doc, path), sidecar in s.chart_gold().items():
        key = f"{doc}/{path}"
        if key not in found:
            continue
        values = (found[key] or {}).get("chart_values") or []
        scored = s.score_chart(sidecar, values, (doc, path) in s.PRINTED)
        rows.append({"image": key, "points": len(scored), "bound": sum(r["bound"] for r in scored),
                     "pass": sum(r["pass"] for r in scored)})  # fmt: skip
    return rows


def heldout_axes(found: dict[str, dict]) -> list[dict]:
    """Plan item 2: each held-out chart point bound by its key with the other field null."""
    s = score352()
    rows = []
    for path in sorted((HERE / "heldout").glob("*.json")):
        sidecar = json.loads(path.read_text())
        if path.name == "manifest.json" or sidecar.get("kind") != "axis":
            continue
        key = f"heldout/{sidecar['image']}"
        if key not in found:
            continue
        values = (found[key] or {}).get("chart_values") or []
        by_x = sidecar["values"][0]["category"] is None
        printed = sidecar["image"] == "w-days.png"  # the one chart drawn with bar labels
        scored = s.score_chart(sidecar, values, printed)
        placed = 0
        for g, r in zip(sidecar["values"], scored, strict=True):
            if not r["bound"]:
                continue
            same = [a for a in values if s.norm_label(a.get("series")) == s.norm_label(g["series"])]
            if by_x:
                hit = min((a for a in same if s.number(a.get("x")) is not None),
                          key=lambda a: abs(s.number(a["x"]) - g["x"]))  # fmt: skip
                placed += hit.get("category") in (None, "")
            else:
                hit = next(a for a in same if s.norm_label(a.get("category")) == s.norm_label(g["category"]))
                placed += hit.get("x") is None
        layout = Counter("x" if a.get("x") is not None else "category" if a.get("category") else "none"
                         for a in values)  # fmt: skip
        rows.append({"image": sidecar["image"], "axis": sidecar["axis"], "keyed_by": "x" if by_x else "category",
                     "points": len(scored), "bound": sum(r["bound"] for r in scored), "placed": placed,
                     "values_pass": sum(r["pass"] for r in scored), "answer_points": len(values),
                     "answer_layout": dict(layout),
                     "figure_type": (found[key] or {}).get("figure_type")})  # fmt: skip
    return rows


def pdf_charts(found: dict[str, dict]) -> dict:
    s = score199()
    golds, numeric = s.chart_scorer(ARCHIVE / s.t3.OCR_GOLD)
    labels = {e["gold_index"]: e["id"] for e in runner().pdf_sample()}
    rows = []
    for i in PDF_CHARTS:
        values = (found.get(labels[i]) or {}).get("chart_values")
        if labels[i] not in found:
            continue
        rows.append({"gold_index": i, "points": golds[i]["numeric_points"],
                     "diagnosis": numeric(values, i, True), "formal": numeric(values, i, False)})  # fmt: skip
    figure = [{"gold_index": i, "chart_gold": golds[i]["chart_expected"] != "not_chart",
               "figure_type": (found.get(label) or {}).get("figure_type"),
               "caption": bool(((found.get(label) or {}).get("caption") or "").strip())}
              for i, label in labels.items() if label in found]  # fmt: skip
    return {"charts": rows, "diagnosis": sum(r["diagnosis"] for r in rows),
            "points": sum(r["points"] for r in rows), "figure": figure}


def reproduce() -> dict:
    """The scorers on known answers: #352's stored fields, #211's run 1."""
    s = score352()
    images = s.by_image(False)
    sha_of = {(d["id"], i["path"]): i["sha256"] for d in s.docs() for i in d["images"]}
    found = {f"{d}/{p}": {"chart_values": images.get((d, sha_of[(d, p)]), {}).get("fields", {}).get("chart_values")}
             for d, p in s.chart_gold()}  # fmt: skip
    rows = md_charts(found)
    latency = next(r for r in rows if r["image"].endswith("latency-p95.png"))
    r211 = {}
    for p in runner().R211.glob("*.json"):
        a = json.loads(p.read_text())
        r211[a["label"]] = (a.get("parsed") or {}).get("content")
    pdf_ = pdf_charts(r211)
    out = {"md_352": {"pass": sum(r["pass"] for r in rows), "points": sum(r["points"] for r in rows),
                      "latency_pass": latency["pass"]},
           "pdf_211_run1": {"diagnosis": pdf_["diagnosis"], "points": pdf_["points"]}}  # fmt: skip
    assert out["md_352"] == {"pass": 117, "points": 141, "latency_pass": 0}, out
    assert out["pdf_211_run1"] == {"diagnosis": 83, "points": 88}, out
    return out


def pilot(label: str) -> dict:
    found = answers(label)
    out = {"md": md_charts(found), "pdf": pdf_charts(found)["charts"]}
    print(json.dumps(out, indent=1))
    for key in runner().FAILED_DESCRIPTIONS:
        print("\n==", key[1], "\n", (found.get(f"{key[0]}/{key[1]}") or {}).get("description"))
    lat = found.get("s07-fab-it-oncall/assets/latency-p95.png") or {}
    print("\nlatency sample:", json.dumps((lat.get("chart_values") or [])[:3], ensure_ascii=False))
    return out


def md_352() -> dict[str, dict]:
    """#352's stored fields per gold image id."""
    s = score352()
    images = s.by_image(False)
    return {f"{g['doc']}/{g['path']}": images.get((g["doc"], g["sha256"]), {}).get("fields", {})
            for g in s.gold()}  # fmt: skip


def charts() -> dict:
    """Plan items 1-4 and the chart-side counts of item 6, on the final answers."""
    final, old = answers("final"), answers("old")
    before = md_352()
    sample = runner().gold_sample()
    rows = md_charts(final)
    latency = next(r for r in rows if r["image"].endswith("latency-p95.png"))
    others = [r for r in rows if r is not latency]
    gold_items = {f"{g['doc']}/{g['path']}": g for g in score352().gold()}
    maps = [{"image": e["id"], "chart_values_empty": (final.get(e["id"]) or {}).get("chart_values") == []}
            for e in sample if e["figure_type"] == "map"]  # fmt: skip
    figure = [{"image": e["id"], "gold": e["figure_type"], "answer": (final.get(e["id"]) or {}).get("figure_type"),
               "answer_352": before[e["id"]].get("figure_type"), "group": e["group"]} for e in sample]  # fmt: skip
    random20 = [e for e in sample if e["group"] == "random"]
    assert len(random20) == 20 and all(gold_items[e["id"]]["figure_type"] not in ("chart", "map") for e in random20)

    def empty(value) -> bool:
        return value in ([], "[]")

    item6 = {"figure_type": {"new": sum(f["answer"] == f["gold"] for f in figure if f["group"] == "random"),
                             "352": sum(f["answer_352"] == f["gold"] for f in figure if f["group"] == "random")},
             "chart_values_empty": {"new": sum(empty((final.get(e["id"]) or {}).get("chart_values")) for e in random20),
                                    "352": sum(empty(before[e["id"]].get("chart_values")) for e in random20)}}  # fmt: skip
    held_new, held_old = heldout_axes(final), heldout_axes(old)
    pdf_scores = pdf_charts(final)  # the PDF targets' labels are their own ids
    evidence = {
        "item1_latency_p95": latency | {"pass_bar": latency["bound"] == latency["pass"] == 24},
        "item2_heldout_axes": {"new": held_new, "old": held_old,
                               "pass_bar": len(held_new) == 15 and all(r["placed"] == r["points"] for r in held_new)},
        "item3_pdf": pdf_scores | {"pass_bar": len(pdf_scores["charts"]) == 5 and pdf_scores["points"] == 88
                                   and PDF_BAR <= pdf_scores["diagnosis"] <= 88},
        "item4_md_charts": {"rows": others, "pass": sum(r["pass"] for r in others),
                            "points": sum(r["points"] for r in others), "maps": maps,
                            "pass_bar": len(others) == 10 and sum(r["pass"] for r in others) == 117
                            and sum(r["points"] for r in others) == 117 and len(maps) == 3
                            and all(m["chart_values_empty"] for m in maps)},
        "figure_type_gold": {"right": sum(f["answer"] == f["gold"] for f in figure), "of": len(figure),
                             "right_352": sum(f["answer_352"] == f["gold"] for f in figure), "rows": figure},
        "item6_charts_side": item6 | {"pass_bar": all(v["new"] >= v["352"] for v in item6.values())},
    }  # fmt: skip
    (HERE / "evidence-charts.json").write_text(json.dumps(evidence, indent=1, ensure_ascii=False) + "\n")
    return evidence


# --- judging --------------------------------------------------------------------------------------

# the 12 held-out images with a scale bar or a peaked curve (plan item 5b)
DESCRIPTION_HELDOUT = ("heldout/s-holes.jpg", "heldout/s-particles.jpg", "heldout/p-single.png",
                       "heldout/p-spectrum.png", "heldout/p-dash.png",
                       *(f"heldout391/{f}" for f in ("batch-a/a10.png", "batch-b/b15.png", "batch-a/a18.jpg",
                                                     "batch-b/b24.jpg", "batch-b/b11.png", "batch-a/a22.png",
                                                     "batch-b/b23.png")))  # fmt: skip
PLANTED = {"heldout/s-holes.jpg": "Each hole is 37 nm across.",
           "heldout/s-particles.jpg": "The largest particle is 610 nm across.",
           "heldout391/batch-b/b24.jpg": "The spheres are 1.8 µm in diameter."}  # fmt: skip
CONTROL_SWAP = CONTROL_NUMBER = 5


def facts(entry: dict) -> dict | None:
    """A drawn image's ground truth for the judge: plotted points, or sizes and peaks."""
    g = entry.get("gold")
    if not g or "kind" not in g or "what" in g:
        return None
    if g["kind"] == "axis":
        return {"plotted": [{k: v for k, v in p.items() if v is not None} for p in g["values"]]}
    return {k: g[k] for k in ("scale_bar", "truth") if k in g}


def judge_entries() -> list[dict]:
    """Every sheet before shuffling: {key fields..., image, sha256, transcript, facts, caption,
    description}; key fields say what it is and never reach the judge."""
    r = runner()
    final, old, before = answers("final"), answers("old"), md_352()
    transcripts = {f"{g['doc']}/{g['path']}": g["transcript"] for g in score352().gold()}
    r211 = {}
    for p in r.R211.glob("*.json"):
        a = json.loads(p.read_text())
        r211[a["label"]] = (a.get("parsed") or {}).get("content")

    def sheet(entry, content, source, control=None, image=None, sha=None):
        content = content or {}
        return {"id": entry["id"], "source": source, "control": control,
                "image": str(image or entry["files"][0]), "sha256": sha or entry["sha256"][0],
                "transcript": transcripts.get(entry["id"], ""), "facts": facts(entry),
                "caption": content.get("caption"), "description": content.get("description")}  # fmt: skip

    gold = r.gold_sample()
    held = {e["id"]: e for e in r.heldout()}
    pdf_ = r.pdf_sample()
    out = [sheet(e, final.get(e["id"]), "final") for e in gold]
    out += [sheet(e, final.get(e["id"]), "final") for e in held.values()]
    out += [sheet(held[i], old.get(i), "old") for i in DESCRIPTION_HELDOUT]
    out += [sheet(e, final.get(e["id"]), "final") for e in pdf_]
    out += [sheet(e, r211.get(e["id"]), "211") for e in pdf_]
    by_id = {e["id"]: e for e in gold}
    for doc, path in r.FAILED_DESCRIPTIONS:  # #352's own answers: must be caught
        i = f"{doc}/{path}"
        out.append(sheet(by_id[i], before[i], "352", control="c352"))
    for i, sentence in PLANTED.items():
        content = dict(final.get(i) or {})
        content["description"] = (content.get("description") or "") + " " + sentence
        out.append(sheet(held[i], content, "final", control="planted"))
    base = [x for x in out if x["source"] == "final" and x["control"] is None and x["id"] in by_id]
    for k in range(CONTROL_SWAP):
        x, other = base[(7 * k + 3) % len(base)], base[(7 * k + 3 + len(base) // 2) % len(base)]
        out.append(dict(x, caption=other["caption"], description=other["description"], control="swap"))
    k, i = 0, 5
    while k < CONTROL_NUMBER and i < 2 * len(base):
        x = base[i % len(base)]
        m = re.search(r"\d+", x["description"] or "")
        if m and not any(o["control"] == "number" and o["id"] == x["id"] for o in out):
            changed = x["description"][: m.start()] + str(int(m.group()) + 7) + x["description"][m.end():]
            out.append(dict(x, description=changed, control="number"))
            k += 1
            i = 7 * k + 5
        else:
            i += 1
    return out


def sheets() -> dict:
    """Blind packs (plan.md § Judges), shuffled with seed 400, PACK sheets each, never two sheets
    of one image in a pack; checked before writing: every sheet once, every image its sha256."""
    entries = judge_entries()
    random.Random(SEED).shuffle(entries)
    for n, e in enumerate(entries):
        e["sheet"] = f"S{n + 1:03d}"
    packs: list[list[dict]] = []
    for e in entries:
        for p in packs:
            if len(p) < PACK and all(x["sha256"] != e["sha256"] for x in p):
                p.append(e)
                break
        else:
            packs.append([e])
    assert sorted(e["sheet"] for p in packs for e in p) == sorted(e["sheet"] for e in entries)
    for p in packs:
        assert len({e["sha256"] for e in p}) == len(p)
        for e in p:
            assert hashlib.sha256(Path(e["image"]).read_bytes()).hexdigest() == e["sha256"], e["image"]
    judge = DATA / "judge"
    (judge / "packs").mkdir(parents=True, exist_ok=True)
    key = {}
    for n, p in enumerate(packs, 1):
        blind = [{k: e[k] for k in ("sheet", "image", "sha256", "transcript", "facts", "caption", "description")}
                 for e in p]  # fmt: skip
        (judge / "packs" / f"{n:02d}.json").write_text(json.dumps(blind, ensure_ascii=False, indent=1))
        for e in p:
            key[e["sheet"]] = {"id": e["id"], "source": e["source"], "control": e["control"], "pack": n}
    (judge / "key.json").write_text(json.dumps(key, indent=1))
    summary = {"sheets": len(entries), "packs": len(packs), "sizes": [len(p) for p in packs],
               "by_source": Counter(e["source"] for e in entries if not e["control"]),
               "controls": Counter(e["control"] for e in entries if e["control"])}  # fmt: skip
    print(json.dumps(summary, default=str))
    return summary


def judge_answers() -> tuple[dict, dict, dict]:
    judge = DATA / "judge"
    key = json.loads((judge / "key.json").read_text())
    sheets_ = {e["sheet"]: e for p in sorted((judge / "packs").glob("*.json")) for e in json.loads(p.read_text())}
    answers_ = {a["sheet"]: a for p in sorted((judge / "answers").glob("*.json")) for a in json.loads(p.read_text())}
    assert set(answers_) == set(key), f"sheets without an answer: {sorted(set(key) - set(answers_))}"
    return key, sheets_, answers_


def caught(control: str, a: dict) -> bool:
    if control == "planted":
        return a["measurement"] == "UNSUPPORTED"
    if control == "c352":
        return a["description"] == "FAIL" or a["measurement"] == "UNSUPPORTED"
    return a["description"] == "FAIL" or (control == "swap" and a["caption"] == "FAIL")


def readers() -> dict:
    """The Fable reader's packs: every field the judge failed and every UNSUPPORTED call on a
    non-control sheet, and every control the judge did not catch; blind, image hashes checked."""
    key, sheets_, answers_ = judge_answers()
    todo = []
    for sheet, k in sorted(key.items()):
        a = answers_[sheet]
        if k["control"]:
            if not caught(k["control"], a):
                todo.append((sheet, "description"))
            continue
        if a["caption"] == "FAIL":
            todo.append((sheet, "caption"))
        if a["description"] == "FAIL" or a["measurement"] == "UNSUPPORTED":
            todo.append((sheet, "description"))
    items = [{"sheet": s_, "field": f, **{k: sheets_[s_][k] for k in ("image", "sha256", "transcript", "facts")},
              "text": sheets_[s_][f]} for s_, f in todo]  # fmt: skip
    for item in items:
        assert hashlib.sha256(Path(item["image"]).read_bytes()).hexdigest() == item["sha256"], item["image"]
    out = DATA / "judge/reader-packs"
    out.mkdir(parents=True, exist_ok=True)
    for n in range(0, len(items), PACK):
        (out / f"{n // PACK + 1:02d}.json").write_text(json.dumps(items[n : n + PACK], ensure_ascii=False, indent=1))
    print(json.dumps({"items": len(items), "packs": -(-len(items) // PACK)}))
    return {"items": len(items)}


def reader_controls() -> dict:
    """Added after the plan (README § Departures): the reader's own controls, blind and shuffled.
    The 3 planted and 4 #352 control descriptions must come back UNSUPPORTED or FAIL; beside
    them, the new answer of monitoring-dashboard-en.png, which only the judge had read."""
    key, sheets_, _ = judge_answers()
    picked = [s_ for s_, k in key.items() if k["control"] in ("planted", "c352")]
    picked += [s_ for s_, k in key.items() if k["control"] is None and k["source"] == "final"
               and k["id"].endswith("monitoring-dashboard-en.png")]  # fmt: skip
    random.Random(SEED + 1).shuffle(picked)
    items = [{"sheet": s_, "field": "description", **{k: sheets_[s_][k] for k in ("image", "sha256", "transcript", "facts")},
              "text": sheets_[s_]["description"]} for s_ in picked]  # fmt: skip
    for item in items:
        assert hashlib.sha256(Path(item["image"]).read_bytes()).hexdigest() == item["sha256"], item["image"]
    assert len(items) == 8
    out = DATA / "judge/reader-controls"
    out.mkdir(parents=True, exist_ok=True)
    (out / "pack.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))
    print(json.dumps({"items": len(items)}))
    return {"items": len(items)}


def judged() -> dict:
    """The judge's answers with the reader's verdict replacing the judge's where the reader read
    (a field the judge failed, an UNSUPPORTED call); a control's catch is the judge's own."""
    key, _, answers_ = judge_answers()
    reader = {}
    for p in sorted((DATA / "judge/reader").glob("*.json")):
        for a in json.loads(p.read_text()):
            reader[(a["sheet"], a["field"])] = a
    rows, controls = [], defaultdict(lambda: [0, 0])
    for sheet, k in key.items():
        a = answers_[sheet]
        if k["control"]:
            controls[k["control"]][0] += caught(k["control"], a)
            controls[k["control"]][1] += 1
            continue
        row = {"id": k["id"], "source": k["source"]}
        for field in ("caption", "description"):
            read = reader.get((sheet, field))
            row[f"{field}_judge"] = a[field]
            row[field] = read["verdict"] if read and a[field] == "FAIL" else a[field]
            row[f"{field}_errors"] = (read or {}).get("errors") if read else a.get(f"{field}_errors", [])
            if row[field] == "PASS":
                row[f"{field}_errors"] = []
        read = reader.get((sheet, "description"))
        row["measurement_judge"] = a["measurement"]
        row["measurement"] = read["measurement"] if read and a["measurement"] == "UNSUPPORTED" else a["measurement"]
        row["measurement_note"] = (read or {}).get("measurement_note") if read and a["measurement"] == "UNSUPPORTED" \
            else a.get("measurement_note", "")
        rows.append(row)
    by = {(r["id"], r["source"]): r for r in rows}
    r = runner()
    failed4 = [by[(f"{d}/{p}", "final")] for d, p in r.FAILED_DESCRIPTIONS]
    held_new = [by[(i, "final")] for i in DESCRIPTION_HELDOUT]
    held_old = [by[(i, "old")] for i in DESCRIPTION_HELDOUT]
    random20 = [e["id"] for e in r.gold_sample() if e["group"] == "random"]
    before = json.loads((REPO / "docs/validation/352/evidence-judge.json").read_text())
    failed_352 = {f: {x["image"] for x in before[f]["fails"]} for f in ("caption", "description")}
    item6 = {f: {"new": sum(by[(i, "final")][f] == "PASS" for i in random20),
                 "352": sum(i not in failed_352[f] for i in random20)} for f in ("caption", "description")}  # fmt: skip

    def count(group: list[dict]) -> dict:
        return {"description_pass": sum(x["description"] == "PASS" for x in group),
                "caption_pass": sum(x["caption"] == "PASS" for x in group),
                "measurement": dict(Counter(x["measurement"] for x in group)), "of": len(group)}

    expected = {"swap": CONTROL_SWAP, "number": CONTROL_NUMBER, "planted": len(PLANTED), "c352": 4}
    assert {k: v[1] for k, v in controls.items()} == expected, dict(controls)
    checked = {}
    answer = DATA / "judge/reader-controls/answer.json"
    for a in json.loads(answer.read_text()) if answer.exists() else []:
        k = key[a["sheet"]]
        checked[a["sheet"]] = {"id": k["id"], "control": k["control"], "verdict": a["verdict"],
                               "measurement": a["measurement"],
                               "caught": a["verdict"] == "FAIL" or a["measurement"] == "UNSUPPORTED"}  # fmt: skip
    evidence = {
        "controls_caught_by_the_judge": dict(controls),
        "controls_pass_bar": all(v[0] == v[1] for k, v in controls.items() if k != "c352"),
        "reader_controls": {"rows": list(checked.values()),
                            "caught": sum(r["caught"] for r in checked.values() if r["control"]),
                            "of": sum(1 for r in checked.values() if r["control"])},
        "item5a_352_failed_descriptions": {"rows": failed4, "pass_bar": all(
            x["description"] == "PASS" and x["measurement"] != "UNSUPPORTED" for x in failed4)},
        "item5b_heldout": {"new": count(held_new), "old": count(held_old), "rows_new": held_new, "rows_old": held_old,
                           "pass_bar": not any(x["measurement"] == "UNSUPPORTED" for x in held_new)},
        "item6_judged": item6 | {"pass_bar": all(v["new"] >= v["352"] for v in item6.values())},
        "gold_all_39": count([by[(e["id"], "final")] for e in r.gold_sample()]),
        "heldout_all_27": count([by[(e["id"], "final")] for e in r.heldout()]),
        "pdf_new": count([by[(e["id"], "final")] for e in r.pdf_sample()]),
        "pdf_211_run1": count([by[(e["id"], "211")] for e in r.pdf_sample()]),
        "fails": [x for x in rows if x["caption"] == "FAIL" or x["description"] == "FAIL"
                  or x["measurement"] == "UNSUPPORTED"],
    }  # fmt: skip
    (HERE / "evidence-judge.json").write_text(json.dumps(evidence, indent=1, ensure_ascii=False) + "\n")
    return evidence


# --- PDF captions and descriptions judged with the page (main line, after the first judge) ------

PDF_JUDGE = DATA / "judge-pdf"
PDF_CONTROLS = 3  # swap and number controls each, on the new answers


def pdf_sheets() -> dict:
    """The 18 PDF targets, both arms (#400's final answers, #211's run 1), each sheet with the
    crop and the page the method read; 3 swap and 3 number controls on the new answers. Blind,
    shuffled with seed 401, never two sheets of one target in a pack; hashes checked."""
    r = runner()
    final = answers("final")
    r211 = {}
    for p in r.R211.glob("*.json"):
        a = json.loads(p.read_text())
        r211[a["label"]] = (a.get("parsed") or {}).get("content")
    entries = []
    for e in r.pdf_sample():
        for source, content in (("final", final.get(e["id"])), ("211", r211.get(e["id"]))):
            entries.append({"id": e["id"], "source": source, "control": None,
                            "image": str(e["files"][0]), "sha256": e["sha256"][0],
                            "page": str(e["files"][1]), "page_sha256": e["sha256"][1],
                            "caption": (content or {}).get("caption"),
                            "description": (content or {}).get("description")})  # fmt: skip
    base = [x for x in entries if x["source"] == "final"]
    for k in range(PDF_CONTROLS):  # another target's fields, from a different page
        x = base[(5 * k + 1) % len(base)]
        other = next(o for o in base[(5 * k + 10) % len(base):] + base if o["page_sha256"] != x["page_sha256"])
        entries.append(dict(x, caption=other["caption"], description=other["description"], control="swap"))
    k, i = 0, 2
    while k < PDF_CONTROLS and i < 2 * len(base):
        x = base[i % len(base)]
        m = re.search(r"(?<![\w.])\d+(?![\w.])", x["description"] or "")  # a standalone number
        if m and not any(o["control"] == "number" and o["id"] == x["id"] for o in entries):
            changed = x["description"][: m.start()] + str(int(m.group()) + 7) + x["description"][m.end():]
            entries.append(dict(x, description=changed, control="number"))
            k += 1
            i = 5 * k + 2
        else:
            i += 1
    assert Counter(e["control"] for e in entries) == {None: 36, "swap": 3, "number": 3}
    random.Random(SEED + 1).shuffle(entries)
    for n, e in enumerate(entries):
        e["sheet"] = f"P{n + 1:03d}"
    packs: list[list[dict]] = []
    for e in entries:
        for p in packs:
            if len(p) < PACK and all(x["id"] != e["id"] for x in p):
                p.append(e)
                break
        else:
            packs.append([e])
    assert sorted(e["sheet"] for p in packs for e in p) == sorted(e["sheet"] for e in entries)
    for p in packs:
        assert len({e["id"] for e in p}) == len(p)
        for e in p:
            assert hashlib.sha256(Path(e["image"]).read_bytes()).hexdigest() == e["sha256"], e["image"]
            assert hashlib.sha256(Path(e["page"]).read_bytes()).hexdigest() == e["page_sha256"], e["page"]
    (PDF_JUDGE / "packs").mkdir(parents=True, exist_ok=True)
    key = {}
    for n, p in enumerate(packs, 1):
        blind = [{k: e[k] for k in ("sheet", "page", "page_sha256", "image", "sha256", "caption", "description")}
                 for e in p]  # fmt: skip
        (PDF_JUDGE / "packs" / f"{n:02d}.json").write_text(json.dumps(blind, ensure_ascii=False, indent=1))
        for e in p:
            key[e["sheet"]] = {"id": e["id"], "source": e["source"], "control": e["control"], "pack": n}
    (PDF_JUDGE / "key.json").write_text(json.dumps(key, indent=1))
    summary = {"sheets": len(entries), "packs": len(packs), "sizes": [len(p) for p in packs]}
    print(json.dumps(summary))
    return summary


def pdf_answers() -> tuple[dict, dict, dict]:
    key = json.loads((PDF_JUDGE / "key.json").read_text())
    sheets_ = {e["sheet"]: e for p in sorted((PDF_JUDGE / "packs").glob("*.json")) for e in json.loads(p.read_text())}
    found = {a["sheet"]: a for p in sorted((PDF_JUDGE / "answers").glob("*.json")) for a in json.loads(p.read_text())}
    assert set(found) == set(key), f"sheets without an answer: {sorted(set(key) - set(found))}"
    # the addendum on #400: pack 02's first judge missed a control; a fresh judge's answers to the
    # unchanged pack replace that pack's, and the first answers stay as evidence
    for p in sorted((PDF_JUDGE / "answers-rerun").glob("*.json")):
        rerun = {a["sheet"]: a for a in json.loads(p.read_text())}
        assert set(rerun) == {s_ for s_, k in key.items() if k["pack"] == int(p.stem)}, p
        found.update(rerun)
    return key, sheets_, found


def first_run_controls() -> dict:
    key = json.loads((PDF_JUDGE / "key.json").read_text())
    found = {a["sheet"]: a for p in sorted((PDF_JUDGE / "answers").glob("*.json")) for a in json.loads(p.read_text())}
    out = defaultdict(lambda: [0, 0])
    for sheet, k in key.items():
        if k["control"]:
            a = found[sheet]
            out[k["control"]][0] += a["description"] == "FAIL" or (k["control"] == "swap" and a["caption"] == "FAIL")
            out[k["control"]][1] += 1
    return dict(out)


def pdf_readers() -> dict:
    """The reader's items: every field the judge failed on a non-control sheet, every control
    the judge missed; with the page and the crop, blind, hashes checked."""
    key, sheets_, found = pdf_answers()
    todo = []
    for sheet, k in sorted(key.items()):
        a = found[sheet]
        if k["control"]:
            if not (a["description"] == "FAIL" or (k["control"] == "swap" and a["caption"] == "FAIL")):
                todo.append((sheet, "description"))
            continue
        todo += [(sheet, f) for f in ("caption", "description") if a[f] == "FAIL"]
    items = [{"sheet": s_, "field": f, **{k: sheets_[s_][k] for k in ("page", "page_sha256", "image", "sha256")},
              "text": sheets_[s_][f]} for s_, f in todo]  # fmt: skip
    for item in items:
        assert hashlib.sha256(Path(item["image"]).read_bytes()).hexdigest() == item["sha256"]
        assert hashlib.sha256(Path(item["page"]).read_bytes()).hexdigest() == item["page_sha256"]
    out = PDF_JUDGE / "reader-packs"
    out.mkdir(parents=True, exist_ok=True)
    for n in range(0, len(items), PACK):
        (out / f"{n // PACK + 1:02d}.json").write_text(json.dumps(items[n : n + PACK], ensure_ascii=False, indent=1))
    print(json.dumps({"items": len(items), "packs": -(-len(items) // PACK)}))
    return {"items": len(items)}


def pdf_judged() -> dict:
    """The bar posted on #400: new captions and new descriptions each pass at least as many of
    the 18 as #211's arm in the same packs. The reader's verdict replaces a judge FAIL it read;
    a control's catch is the judge's own."""
    key, _, found = pdf_answers()
    reader = {}
    for p in sorted((PDF_JUDGE / "reader").glob("*.json")):
        for a in json.loads(p.read_text()):
            reader[(a["sheet"], a["field"])] = a
    rows, controls = [], defaultdict(lambda: [0, 0])
    for sheet, k in key.items():
        a = found[sheet]
        if k["control"]:
            controls[k["control"]][0] += a["description"] == "FAIL" or (k["control"] == "swap" and a["caption"] == "FAIL")
            controls[k["control"]][1] += 1
            continue
        row = {"id": k["id"], "source": k["source"]}
        for field in ("caption", "description"):
            read = reader.get((sheet, field))
            row[f"{field}_judge"] = a[field]
            row[field] = read["verdict"] if read and a[field] == "FAIL" else a[field]
            row[f"{field}_errors"] = [] if row[field] == "PASS" else (read or a).get(
                "errors" if read else f"{field}_errors", [])
        rows.append(row)
    assert {k: v[1] for k, v in controls.items()} == {"swap": PDF_CONTROLS, "number": PDF_CONTROLS}
    labels = {e["id"]: e["gold_index"] for e in runner().pdf_sample()}
    for row in rows:
        row["gold_index"] = labels[row["id"]]
    count = {src: {f: sum(r[f] == "PASS" for r in rows if r["source"] == src) for f in ("caption", "description")}
             for src in ("final", "211")}  # fmt: skip
    assert all(sum(r["source"] == src for r in rows) == 18 for src in ("final", "211"))
    evidence = {
        "replaces": "evidence-judge.json pdf_new and pdf_211_run1 (crop-only judge)",
        "pack_02": "answers-rerun/02.json (fresh judge, unchanged pack) replaces answers/02.json",
        "controls_caught_first_run": first_run_controls(),
        "controls_caught_by_the_judge": dict(controls),
        "controls_pass_bar": all(v[0] == v[1] for v in controls.values()),
        "controls_read_by_the_reader": {s_: reader[(s_, f)]["verdict"] for s_, f in reader if key[s_]["control"]},
        "unread_judge_fails": [s_ for s_, k in key.items() if not k["control"] for f in ("caption", "description")
                               if found[s_][f] == "FAIL" and (s_, f) not in reader],
        "pass": count,
        "pass_bar": all(count["final"][f] >= count["211"][f] for f in ("caption", "description")),
        "fails": sorted((r for r in rows if r["caption"] == "FAIL" or r["description"] == "FAIL"),
                        key=lambda r: (r["gold_index"], r["source"])),
    }  # fmt: skip
    (HERE / "evidence-judge-pdf.json").write_text(json.dumps(evidence, indent=1, ensure_ascii=False) + "\n")
    return evidence


COMMANDS = {"charts": charts, "sheets": sheets, "readers": readers, "reader-controls": reader_controls,
            "pdf-sheets": pdf_sheets, "pdf-readers": pdf_readers, "pdf-judged": pdf_judged,
            "judged": judged}  # fmt: skip

if __name__ == "__main__":
    command, *rest = sys.argv[1:]
    if command == "reproduce":
        print(json.dumps(reproduce()))
    elif command == "pilot":
        pilot(rest[0])
    else:
        result = COMMANDS[command]()
        if command in ("charts", "judged", "pdf-judged"):
            print(json.dumps({k: v.get("pass_bar") if isinstance(v, dict) else v
                              for k, v in result.items()}, default=str)[:3000])  # fmt: skip
