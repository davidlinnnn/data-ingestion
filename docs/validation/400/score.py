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

import json
import sys
from collections import Counter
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


if __name__ == "__main__":
    command, *rest = sys.argv[1:]
    if command == "reproduce":
        print(json.dumps(reproduce()))
    elif command == "pilot":
        pilot(rest[0])
