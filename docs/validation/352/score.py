"""#352: the scores of the Markdown validation, from the dev run's stored outputs (DATA/dev, see
run.py) and #351's gold. Every rule here was written into plan.md before the run.

    .venv/bin/python docs/validation/352/score.py COMMAND [--dry]

native      the hard checks on each document's Canonical content -> evidence-native.json
enrichment  Picture OCR (#84's measure, the stated normalisation, the row view), figure_type,
            chart_values, completion, and the other §9 shares and averages -> evidence-enrichment.json
summary     requests and tokens per document, the sentences rewritten or dropped, each request's
            prompt_tokens beside its estimate with its CJK share -> evidence-summary.json
a7          #199's A7 counts from DATA/dev/a7.json -> evidence-a7.json
reproduce   the OCR scorer on #84's gold and its round-4 OCR: t3's 304 of 358 -> evidence-reproduce.json
sheets      the description and caption judging packs (blind, with controls) -> DATA/judge/
judged      the judges' answers merged -> evidence-judge.json

--dry reads DATA/dry (the dry run) instead, to rehearse; nothing is written here then.
Evidence files hold counts, ids, image names and sha256 values, no third-party text.
"""

import hashlib
import importlib.util
import json
import random
import re
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))

from kp_canonicalization.methods import document_summary as ds  # noqa: E402

DATA = Path.home() / "kp-data/352"
GOLD = Path.home() / "kp-data/markdown-corpus/gold/gold.jsonl"
GOLD_SHA256 = "5403f27e61e8bf906acb2dddce0bc7573c0ba76c352a756e4e5fc7a52c239dc6"
AMBIGUOUS = ("deploy-zh", "assets/routing.png")  # #391: one line of text with an arrow
CHARTS = REPO / "docs/validation/351/chart-values"
MANIFEST = REPO / "docs/validation/351/manifest.json"
LIVE = Path.home() / "archive/data-ingestion-wip-2026-10-21/untracked/docs/research/pdf-core-r1-method-2026-10-20/live-preflight"
CHARS_PER_TOKEN = 2.6
READ_OFF_TOLERANCE = 0.02  # of the chart's value span: #84's tolerance_fraction_of_visible_tick_span
PRINTED = {  # charts whose values are printed on the marks (make_images.py: bar_label)
    ("s03-wafer-defect-review", "assets/defect-pareto.png"),
    ("s04-litho-cd-spc", "assets/cd-histogram.png"),
    ("s05-tool-alarm-runbook", "assets/alarm-count-by-tool.png"),
    ("s07-fab-it-oncall", "assets/incident-causes.png"),
}


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def out_dir(dry: bool) -> Path:
    return DATA / ("dry" if dry else "dev")


def write(name: str, evidence: dict, dry: bool) -> None:
    text = json.dumps(evidence, indent=1, ensure_ascii=False) + "\n"
    if dry:
        print(text[:4000])
    else:
        (HERE / name).write_text(text)


def gold() -> list[dict]:
    data = GOLD.read_bytes()
    assert hashlib.sha256(data).hexdigest() == GOLD_SHA256, "gold.jsonl is not #391's"
    return [json.loads(x) for x in data.decode().splitlines()]


def docs() -> list[dict]:
    return json.loads(MANIFEST.read_text())["documents"]


# --- Picture OCR -----------------------------------------------------------------------------

OCR84 = None


def scorer():
    """#84's score_ocr_v2 (outside git): normalized() and assign(), unchanged."""
    global OCR84
    if OCR84 is None:
        OCR84 = load("score_ocr_v2", LIVE / "round4-local-ocr/score_ocr_v2.py")
    return OCR84


def units(transcript: str) -> list[str]:
    """The gold's units: each transcript line split at its tabs (a table row's cells), blank
    ones left out. A region marked illegible has no text in the transcript, so no unit."""
    return [cell.strip() for line in transcript.split("\n") for cell in line.split("\t") if cell.strip()]


DASHES = dict.fromkeys(map(ord, "‐‑‒–—―−﹘﹣－"), "-")
QUOTES = {ord("‘"): "'", ord("’"): "'", ord("“"): '"', ord("”"): '"'}


def fold(text: str) -> str:
    """The stated normalisation (plan.md), applied to both sides before #84's own NFKC and
    whitespace removal: dashes and the minus sign to a hyphen-minus, curly quotes to straight
    ones, the midline ellipsis to three full stops, and icon symbols (Unicode category So and
    the arrows block) removed. NFKC already makes `…` `...`, full-width forms half-width and
    drops the space between `°` and a unit (whitespace removal)."""
    text = unicodedata.normalize("NFKC", text).translate(DASHES).translate(QUOTES).replace("⋯", "...")
    return "".join(c for c in text if unicodedata.category(c) != "So" and not 0x2190 <= ord(c) <= 0x21FF)


def rows_of(lines: list[dict]) -> list[dict]:
    """OCR lines on one visual row joined left to right with a space (the row view): two lines
    share a row when their vertical extents overlap by at least half the smaller height."""
    boxes = []
    for line in lines:
        ys = [p[1] for p in line["bbox"]]
        xs = [p[0] for p in line["bbox"]]
        boxes.append((min(ys), max(ys), min(xs), line["text"]))
    rows: list[list[tuple]] = []
    for box in sorted(boxes):
        for row in rows:
            top, bottom = min(b[0] for b in row), max(b[1] for b in row)
            overlap = min(bottom, box[1]) - max(top, box[0])
            if overlap >= 0.5 * min(bottom - top, box[1] - box[0]):
                row.append(box)
                break
        else:
            rows.append([box])
    return [{"text": " ".join(b[3] for b in sorted(row, key=lambda b: b[2])), "bbox": None} for row in rows]


def score_units(expected: list[str], lines: list[dict], view: str) -> list[bool]:
    """Each unit's literal pass under #84's assign(): "84" as #84 scores, "folded" with fold() on
    both sides (a unit that folds to nothing is dropped: None), "rows" folded and matched within
    the row view."""
    s = scorer()
    if view == "84":
        exp, got = expected, lines
    else:
        exp = [fold(u) for u in expected]
        got = [{"text": fold(x["text"]), "bbox": x.get("bbox")} for x in lines]
        if view == "rows":
            got = rows_of([{**x, "text": fold(x["text"])} for x in lines])
    keep = [i for i, u in enumerate(exp) if s.normalized(u)]
    matched = s.assign([{"id": i, "expected": exp[i]} for i in keep], got)
    return [matched[i]["state"] == "PASS_LITERAL" if i in matched else None for i in range(len(exp))]


# --- outputs of the run ------------------------------------------------------------------------


def results(dry: bool) -> dict[str, dict]:
    out = out_dir(dry)
    runs = json.loads((out / "runs.json").read_text())
    found = {}
    for doc in docs():
        d = doc["id"]
        where = out / d
        row = {"run": runs.get(d, {}), "result": None, "content": None}
        if (where / "result.json").exists():
            row["result"] = json.loads((where / "result.json").read_text())
        if (where / "content.json").exists():
            row["content"] = json.loads((where / "content.json").read_text())
        found[d] = row
    return found


def by_image(dry: bool) -> dict[tuple[str, str], dict]:
    """(doc, sha256) -> {"ocr": lines or None, "ocr_status", "fields": {field: content}, "status"}."""
    out = out_dir(dry)
    found: dict[tuple[str, str], dict] = defaultdict(lambda: {"fields": {}, "statuses": {}})
    for d, row in results(dry).items():
        if not row["result"]:
            continue
        for e in row["result"]["enrichments"]:
            if not e.get("input_refs") or not e["item_id"].startswith(("picture-ocr", "standalone-picture")):
                continue
            sha = Path(e["input_refs"][0]).stem
            entry = found[(d, sha)]
            if e["item_id"].startswith("picture-ocr"):
                entry["ocr_status"] = (e["status"], e["status_reason"])
                ref = e.get("provider_artifact_ref")
                entry["ocr"] = (json.loads((out / d / "objects" / ref).read_text())["lines"]
                                if ref and (out / d / "objects" / ref).exists() else None)  # fmt: skip
                entry["ocr_content"] = e["content"]
            else:
                field = e["item_id"].rsplit("/", 1)[1]
                entry["fields"][field] = e["content"]
                entry["statuses"][field] = (e["status"], e["status_reason"])
    return found


def chart_gold() -> dict[tuple[str, str], dict]:
    out = {}
    for path in sorted(CHARTS.glob("*/*.json")):
        sidecar = json.loads(path.read_text())
        out[(path.parent.name, sidecar["image"])] = sidecar
    return out


def norm_label(text) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or ""))).casefold()


def number(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).replace(",", "").strip().rstrip("%"))
    except ValueError:
        return None


def score_chart(sidecar: dict, answer: list[dict], printed: bool) -> list[dict]:
    """Each gold point: bound when exactly one answer point has its series (null and "" alike)
    and its category (labels compared after NFKC, whitespace removal and casefold), or, for a
    point keyed by x, the one answer point of its series nearest in x within the tolerance;
    pass when bound and its value equals the gold (printed) or is within READ_OFF_TOLERANCE of
    the chart's value span (read off)."""
    values = [p["value"] for p in sidecar["values"]]
    xs = [p["x"] for p in sidecar["values"] if p["x"] is not None]
    lines = [r["value"] for r in sidecar.get("reference_lines") or [] if isinstance(r, dict) and "value" in r]
    span = (max(values + lines) - min(values + lines)) or abs(values[0]) or 1.0
    x_span = (max(xs) - min(xs)) if len(xs) > 1 else 1.0
    rows = []
    for g in sidecar["values"]:
        same = [a for a in answer if norm_label(a.get("series")) == norm_label(g["series"])]
        if g["category"] is not None:
            bound = [a for a in same if norm_label(a.get("category")) == norm_label(g["category"])]
        else:
            near = [a for a in same if number(a.get("x")) is not None
                    and abs(number(a["x"]) - g["x"]) <= READ_OFF_TOLERANCE * x_span]  # fmt: skip
            bound = sorted(near, key=lambda a: abs(number(a["x"]) - g["x"]))[:1]
        hit = bound[0] if len(bound) == 1 else None
        value = number(hit["value"]) if hit else None
        ok = value is not None and (value == g["value"] if printed
                                    else abs(value - g["value"]) <= READ_OFF_TOLERANCE * span)  # fmt: skip
        rows.append({"series": g["series"], "category": g["category"], "x": g["x"], "gold": g["value"],
                     "bound": hit is not None, "value": value, "pass": ok,
                     "value_status": hit.get("value_status") if hit else None})  # fmt: skip
    return rows


# --- native hard checks -----------------------------------------------------------------------


def native(dry: bool) -> dict:
    import copy

    from kp_canonicalization.methods import markdown_mapping as mapping
    from tests import test_markdown_mapping as t

    per_doc, all_pass = {}, True
    roots = {d["id"]: d for d in load("run353", REPO / "docs/validation/353/run.py").documents()}
    for d, row in results(dry).items():
        content = row["content"]
        if content is None:
            per_doc[d] = {"content": None, "pass": False, "outcome": row["run"].get("outcome")}
            all_pass = False
            continue
        main = (roots[d]["root"] / roots[d]["main"]).read_bytes()
        source = main.decode("utf-8-sig")
        checks: dict = {"validate (check_content, COVERAGE, ARTIFACT) in the run": row["run"].get("validate")}
        try:
            mapping.check_content(content)
            mapping._coverage(content, main)
            checks["check_content and COVERAGE again"] = "passed"
        except Exception as exc:
            checks["check_content and COVERAGE again"] = f"{exc!r}"
        checks["text differs or a line in part (misdelivered)"] = t.misdelivered(content, source)
        checks["delivered twice"] = t.delivered_twice(content)
        checks["setext read as breaks"] = t.setext_read_as_breaks(content, source)
        checks["reparse differences (strict)"] = t.reparse_differences(content, source)
        # controls: each mutation must be caught by its check
        controls = {}
        text_blocks = [b for b in content["blocks"] if b["kind"] != "picture"]
        held_by = Counter(n for e in content["blocks"] + content["omitted"] for n in t.held(e))
        alone = [b for b in text_blocks if all(held_by[n] == 1 for n in t.held(b))]
        if alone:
            m = copy.deepcopy(content)
            m["blocks"] = [b for b in m["blocks"] if b["ref"] != alone[0]["ref"]]
            controls["a dropped block fails COVERAGE"] = _raises(mapping._coverage, m, main, "COVERAGE")
        if text_blocks:
            m = copy.deepcopy(content)
            target = next(b for b in m["blocks"] if b["ref"] == text_blocks[-1]["ref"])
            target["markdown"] = target["markdown"] + " x"
            controls["a changed text is misdelivered"] = t.misdelivered(m, source) == [target["ref"]]
            m = copy.deepcopy(content)
            twin = copy.deepcopy(text_blocks[-1]) | {"ref": "#/texts/99999"}
            m["blocks"].append(twin)
            controls["a block delivered twice is caught"] = bool(t.delivered_twice(m))
        if content["omitted"]:
            m = copy.deepcopy(content)
            first = m["omitted"][0]
            first["reason"] = "THEMATIC_BREAK" if first["reason"] != "THEMATIC_BREAK" else "HTML_COMMENT"
            controls["an omitted range given another reason fails COVERAGE"] = _raises(mapping._coverage, m, main, "COVERAGE")
        ok = (checks["validate (check_content, COVERAGE, ARTIFACT) in the run"] == "passed"
              and checks["check_content and COVERAGE again"] == "passed"
              and not checks["text differs or a line in part (misdelivered)"] and not checks["delivered twice"]
              and not checks["setext read as breaks"] and not checks["reparse differences (strict)"]
              and all(controls.values()))  # fmt: skip
        all_pass &= ok
        per_doc[d] = {"blocks": len(content["blocks"]), "omitted": len(content["omitted"]),
                      "checks": checks, "controls": controls, "pass": ok}  # fmt: skip
    evidence = {"documents": per_doc, "all_pass": all_pass,
                "controls_run": sum(len(v.get("controls", {})) for v in per_doc.values())}  # fmt: skip
    write("evidence-native.json", evidence, dry)
    return evidence


def _raises(fn, content: dict, main: bytes, check: str) -> bool:
    try:
        fn(content, main)
    except Exception as exc:
        return (getattr(exc, "metadata", None) or {}).get("check") == check
    return False


# --- enrichment -------------------------------------------------------------------------------


def enrichment(dry: bool) -> dict:
    items = gold()
    images = by_image(dry)
    res = results(dry)
    ledger = [json.loads(x) for x in ((DATA / "dry/ledger.jsonl") if dry else (DATA / "ledger.jsonl")).read_text().splitlines()]
    # OCR
    ocr_rows, views = [], {"84": [0, 0], "folded": [0, 0], "rows": [0, 0]}
    no_text, missing = [], []
    for g in items:
        got = images.get((g["doc"], g["sha256"]))
        if got is None or "ocr_status" not in got:
            missing.append(f"{g['doc']}/{g['path']}")
            continue
        lines = got.get("ocr") or []
        if not lines:
            no_text.append({"image": f"{g['doc']}/{g['path']}", "gold_has_text": g["has_text"]})
        if not g["has_text"]:
            continue
        expected = units(g["transcript"])
        row = {"image": f"{g['doc']}/{g['path']}", "figure_type": g["figure_type"], "units": len(expected)}
        for view in views:
            passed = score_units(expected, [{"text": x["text"], "bbox": x["box"]} for x in lines], view)
            scored = [p for p in passed if p is not None]
            views[view][0] += sum(scored)
            views[view][1] += len(scored)
            row[view] = [sum(scored), len(scored)]
            if view == "84":
                row["failed_units"] = [i for i, p in enumerate(passed) if p is False]
        ocr_rows.append(row)
    by_type: dict = defaultdict(lambda: [0, 0])
    for r in ocr_rows:
        by_type[r["figure_type"]][0] += r["84"][0]
        by_type[r["figure_type"]][1] += r["84"][1]
    by_origin: dict = defaultdict(lambda: [0, 0])
    origin = {d["id"]: d["origin"] for d in docs()}
    for r in ocr_rows:
        o = origin[r["image"].split("/")[0]]
        by_origin[o][0] += r["84"][0]
        by_origin[o][1] += r["84"][1]
    # figure_type
    ft = []
    for g in items:
        got = images.get((g["doc"], g["sha256"]), {}).get("fields", {}).get("figure_type")
        ft.append({"image": f"{g['doc']}/{g['path']}", "gold": g["figure_type"], "answer": got,
                   "ambiguous": (g["doc"], g["path"]) == AMBIGUOUS})  # fmt: skip
    right = sum(r["gold"] == r["answer"] for r in ft)
    right_wo = sum(r["gold"] == r["answer"] for r in ft if not r["ambiguous"])
    confusion = Counter(f"{r['gold']} -> {r['answer']}" for r in ft if r["gold"] != r["answer"])
    # chart_values
    charts, sha_of = [], {(d["id"], i["path"]): i["sha256"] for d in docs() for i in d["images"]}
    for (d, path), sidecar in chart_gold().items():
        got = images.get((d, sha_of[(d, path)]), {}).get("fields", {}).get("chart_values")
        answer = json.loads(got) if isinstance(got, str) else (got or [])
        scored = score_chart(sidecar, answer, (d, path) in PRINTED)
        charts.append({"image": f"{d}/{path}", "printed": (d, path) in PRINTED, "points": len(scored),
                       "bound": sum(r["bound"] for r in scored), "pass": sum(r["pass"] for r in scored),
                       "answer_points": len(answer), "rows": scored})  # fmt: skip
    maps = []
    for g in items:
        if g["figure_type"] == "map":
            got = images.get((g["doc"], g["sha256"]), {}).get("fields", {}).get("chart_values")
            maps.append({"image": f"{g['doc']}/{g['path']}", "chart_values_empty": got in ("[]", [], None)})
    # completion and the other shares
    outcomes = {d: (r["run"].get("outcome"), r["run"].get("reason")) for d, r in res.items()}
    complete = sum(o == "complete" for o, _ in outcomes.values())
    tables = html_tables = 0
    html_images = picture_uses = 0
    for r in res.values():
        c = r["content"]
        if not c:
            continue
        tables += sum(b["kind"] == "table" for b in c["blocks"])
        html_tables += sum(b["kind"] == "text" and b["markdown"].lstrip().lower().startswith("<table") for b in c["blocks"])
        picture_uses += sum(b["kind"] == "picture" for b in c["blocks"])
        for lim in c["limitations"]:
            if lim["code"] == "HTML_IMAGE_NOT_CAPTURED":
                html_images += len(re.findall(r"\d+", lim["detail"]))
    distinct = [len({i["sha256"] for i in d["images"] if not i["path"].endswith(".svg")}) for d in docs()]
    ocr_s, ocr_images = 0.0, 0
    per_doc_ocr = {}
    for d, r in res.items():
        n = sum(1 for k in images if k[0] == d and "ocr_status" in images[k])
        s = r["run"].get("activity_s", {}).get("enrich_local")
        if n and s is not None:
            ocr_s += s
            ocr_images += n
            per_doc_ocr[d] = round(s / n, 3)
    vlm = [x for x in ledger if x["line"] == "workflow:vlm"]
    evidence = {
        "gold_sha256": GOLD_SHA256,
        "completion": {"complete": complete, "documents": len(outcomes),
                       "failed": {d: o for d, o in outcomes.items() if o[0] != "complete"}},
        "ocr": {"images_scored": len(ocr_rows), "views": {k: {"pass": v[0], "units": v[1],
                                                              "rate": round(v[0] / v[1], 4) if v[1] else None}
                                                          for k, v in views.items()},
                "by_figure_type_84": {k: v for k, v in sorted(by_type.items())},
                "by_origin_84": dict(by_origin), "missing_items": missing, "rows": ocr_rows},
        "ocr_no_text": {"images": len(no_text), "of": len(items), "list": no_text},
        "figure_type": {"right": right, "of": len(ft), "right_without_routing": right_wo,
                        "of_without_routing": len(ft) - 1, "confusion": dict(confusion),
                        "misses": [r for r in ft if r["gold"] != r["answer"]]},  # fmt: skip
        "chart_values": {"charts": len(charts), "points": sum(c["points"] for c in charts),
                         "bound": sum(c["bound"] for c in charts), "pass": sum(c["pass"] for c in charts),
                         "printed": {k: sum(c[k] for c in charts if c["printed"]) for k in ("points", "bound", "pass")},
                         "read_off": {k: sum(c[k] for c in charts if not c["printed"]) for k in ("points", "bound", "pass")},
                         "per_chart": charts, "maps": maps},  # fmt: skip
        "shares": {"html_tables": [html_tables, tables + html_tables],
                   "html_images": [html_images, picture_uses + html_images]},
        "averages": {"distinct_images_per_document": round(statistics.mean(distinct), 2),
                     "ocr_s_per_image": round(ocr_s / ocr_images, 3) if ocr_images else None,
                     "ocr_s_per_image_by_document": per_doc_ocr,
                     "interpretation_requests": len(vlm),
                     "interpretation_input_per_image": round(statistics.mean(x["prompt_tokens"] for x in vlm)) if vlm else None,
                     "interpretation_output_per_image": round(statistics.mean(x["completion_tokens"] for x in vlm)) if vlm else None,
                     "interpretation_latency_ms_median": statistics.median(x["latency_ms"] for x in vlm) if vlm else None},
    }  # fmt: skip
    write("evidence-enrichment.json", evidence, dry)
    return evidence


# --- summary ----------------------------------------------------------------------------------


def fates(record: dict) -> dict:
    out = {}
    for name, entries in (("section", [f for s in record["sections"] for f in s["fates"]]),
                          ("overview", record["overview"]["fates"])):  # fmt: skip
        out[name] = {"kept": sum(f["text"] is not None and "original" not in f for f in entries),
                     "rewritten": sum(f["text"] is not None and "original" in f for f in entries),
                     "dropped": sum(f["text"] is None for f in entries)}  # fmt: skip
    return out


def summary(dry: bool) -> dict:
    out = out_dir(dry)
    ledger = [json.loads(x) for x in ((DATA / "dry/ledger.jsonl") if dry else (DATA / "ledger.jsonl")).read_text().splitlines()]
    language = {d["id"]: d["language"] for d in docs()}
    per_doc, requests = {}, []
    for d in [x["id"] for x in docs()]:
        rows = [r for r in ledger if r["line"] == "workflow:summary" and r["doc"] == d]
        records = sorted((out / d).glob("objects/documents/*/items/*/record.json"))
        sections = sorted((out / d).glob("objects/documents/*/items/*/sections.json"))
        result = json.loads((out / d / "result.json").read_text()) if (out / d / "result.json").exists() else None
        status = next(((e["status"], e["status_reason"]) for e in (result or {}).get("enrichments", [])
                       if e["item_id"].startswith("document-summary")), None)  # fmt: skip
        doc_sections = json.loads(sections[0].read_text()) if sections else None
        per_doc[d] = {"language": language[d], "requests": len(rows),
                      "by_step": dict(Counter(r["step"] for r in rows)),
                      "input": sum(r["prompt_tokens"] for r in rows), "output": sum(r["completion_tokens"] for r in rows),
                      "status": status, "planned": list(ds.planned(doc_sections)) if doc_sections else None,
                      "sections": len(doc_sections["sections"]) if doc_sections else None,
                      "chunks": len(doc_sections["chunks"]) if doc_sections else None,
                      "fates": fates(json.loads(records[0].read_text())) if records else None}  # fmt: skip
        for r in rows:
            requests.append({"doc": d, "language": language[d], "step": r["step"], "raw": r["raw"],
                             "prompt_tokens": r["prompt_tokens"], "estimate": round(r["size"] / CHARS_PER_TOKEN),
                             "error": round(r["size"] / CHARS_PER_TOKEN / r["prompt_tokens"] - 1, 4) if r["prompt_tokens"] else None,
                             "cjk_share": r["cjk_share"], "estimated": r["estimated"]})  # fmt: skip
    summarized = [v for v in per_doc.values() if v["requests"]]
    totals = {k: {f: sum(v["fates"][k][f] for v in per_doc.values() if v["fates"]) for f in ("kept", "rewritten", "dropped")}
              for k in ("section", "overview")}  # fmt: skip
    pooled = {}
    for lang in ("zh-TW", "zh-Hans", "en"):
        rs = [r for r in requests if r["language"] == lang and r["prompt_tokens"]]
        if rs:
            pooled[lang] = {"requests": len(rs), "pooled_error": round(sum(r["estimate"] for r in rs) / sum(r["prompt_tokens"] for r in rs) - 1, 4),
                            "median_error": statistics.median(r["error"] for r in rs),
                            "median_cjk_share": statistics.median(r["cjk_share"] for r in rs)}  # fmt: skip
    evidence = {"documents": per_doc, "summarized": len(summarized),
                "requests_per_summarized_document": round(statistics.mean(v["requests"] for v in summarized), 2) if summarized else None,
                "tokens_per_summarized_document": round(statistics.mean(v["input"] + v["output"] for v in summarized)) if summarized else None,
                "sentences": totals, "estimate_error_by_language": pooled, "requests": requests}  # fmt: skip
    write("evidence-summary.json", evidence, dry)
    return evidence


def a7(dry: bool) -> dict:
    data = json.loads((out_dir(dry) / "a7.json").read_text())
    t5b = load("t5b_accuracy", REPO / "docs/validation/80/t5b-accuracy/run.py")
    cases = [c for c in data["cases"] if "skipped" not in c]

    def tally(cases: list[dict]) -> dict:
        valid = [c for c in cases if t5b.valid(c)]
        tiers = {}
        for tier in ("severe", "moderate", "subtle"):
            v = [c for c in valid if c["tier"] == tier]
            tiers[tier] = {"caught": sum(not c["planted_supported"] for c in v), "n": len(v),
                           "by_type": {k: [sum(not c["planted_supported"] for c in v if c["error"] == k),
                                           sum(c["error"] == k for c in v)] for k in sorted({c["error"] for c in v})}}  # fmt: skip
        return {"cases": len(cases), "valid_plants": len(valid), "invalid_plants": len(cases) - len(valid),
                "tiers": tiers, "originals_judged_unsupported": [sum(not c["original_supported"] for c in cases), len(cases)]}  # fmt: skip

    valid = [c for c in cases if t5b.valid(c)]
    tiers = tally(cases)["tiers"]
    first = out_dir(dry) / "a7-first.json"  # the run the planting guard stopped (79 of 141 sent)
    parts = {}
    if first.exists():
        ran = {c["case"] for c in json.loads(first.read_text())["cases"] if "skipped" not in c}
        parts = {"first_run": tally([c for c in cases if c["case"] in ran]),
                 "resumed": tally([c for c in cases if c["case"] not in ran])}  # fmt: skip
    # the unplanted judge request is a verify the pipeline sent (same prompt), where it judged that batch
    from kp_canonicalization.stages import canonical_json

    out = out_dir(dry)
    matched = 0
    for c in cases:  # the receipts' params_digest is the sha256 of the method's request body
        (sections,) = (out / c["paper"]).glob("objects/documents/*/items/*/sections.json")
        sent = {json.loads(r.read_text())["params_digest"]
                for r in (out / c["paper"]).glob("objects/requests/*/attempts/*/receipts/document-summary*/**/*.json")}  # fmt: skip
        document = json.loads(sections.read_text())
        record = json.loads((sections.parent / "record.json").read_text())
        batch = [c["text"]] if c["kind"] == "overview" else [
            f["text"] for f in record["sections"][c["indices"][0]]["fates"] if f["text"]]  # fmt: skip
        matched += hashlib.sha256(canonical_json(ds.verify_request(document, c["indices"], batch))).hexdigest() in sent
    evidence = {"pool": data["pool"], "cases": len(data["cases"]), "skipped": len(data["cases"]) - len(cases),
                "valid_plants": len(valid), "invalid_plants": len(cases) - len(valid), "tiers": tiers,
                "originals_judged_unsupported": [sum(not c["original_supported"] for c in cases), len(cases)],
                "by_kind": dict(Counter(c["kind"] for c in cases)),
                "pipeline_drops_judged_again": data["pipeline_drops"],
                "missed": [{k: c[k] for k in ("case", "paper", "kind", "tier", "error")} for c in valid if c["planted_supported"]],
                "false_drops": [{k: c[k] for k in ("case", "paper", "kind")} for c in cases if not c["original_supported"]],
                "unplanted_judge_request_sent_by_the_pipeline": [matched, len(cases)], "parts": parts}  # fmt: skip
    write("evidence-a7.json", evidence, dry)
    return evidence


# --- the scorer reproduces a known number --------------------------------------------------------


def reproduce() -> dict:
    """t3-accuracy's picture-ocr row: #84's gold units against #84's round-4 OCR of the same
    items, through score_units() view "84": 304 of 358 in 18 images (t3 README; #199's
    baseline_literal_pass)."""
    evaluator = LIVE / "round2/evaluator"
    image_gold = json.loads((evaluator / "image-gold.json").read_text())["records"]
    stored = {r["id"]: r["state"] for r in json.loads((LIVE / "round4-local-ocr/ocr-score-v2.json").read_text())["records"]}
    t3 = json.loads((REPO / "docs/validation/80/t3-accuracy/evidence.json").read_text())
    t3_units = {r["unit"] for r in t3["picture_ocr"]["rows"]}
    passed = total = agree = 0
    for record in image_gold:
        chosen = [u for u in record["image_ocr_occurrences"] if u["id"] in t3_units]
        if not chosen:
            continue
        lines = json.loads((LIVE / "round4-local-ocr/ocr" / f"{record['image_key']}.json").read_text())["lines"]
        got = score_units([u["expected"] for u in chosen], lines, "84")
        for u, p in zip(chosen, got, strict=True):
            total += 1
            passed += bool(p)
            agree += bool(p) == (stored[u["id"]] == "PASS_LITERAL")
    evidence = {"units": total, "literal_pass": passed, "agree_with_round4_per_unit": agree,
                "expected": {"units": 358, "literal_pass": 304}, "reproduced": (total, passed) == (358, 304)}  # fmt: skip
    write("evidence-reproduce.json", evidence, False)
    return evidence


# --- description and caption judging --------------------------------------------------------------

PACK = 14  # sheets per judging task
CONTROL_SWAP, CONTROL_NUMBER = 10, 10


def sheets(dry: bool) -> dict:
    """Blind packs for the description and caption judge (plan.md § Judges): one sheet per image
    with both fields, plus controls that must fail: CONTROL_SWAP sheets whose fields belong to
    another image (item i = 9k + 4 shows item (i + 46) mod 92's), and CONTROL_NUMBER sheets whose
    description has its first number raised by 7 (item i = 9k + 8, the next item with a digit
    when it has none). Sheets are shuffled with seed 352 into packs; a control never shares a
    pack with the sheet of its own image. Writes DATA/judge/: packs/NN.json, key.json."""
    items = gold()
    images = by_image(dry)
    roots = {d["id"]: d for d in load("run353", REPO / "docs/validation/353/run.py").documents()}
    base = []
    for i, g in enumerate(items):
        f = images.get((g["doc"], g["sha256"]), {}).get("fields", {})
        base.append({"item": i, "image": str(roots[g["doc"]]["root"] / g["path"]), "sha256": g["sha256"],
                     "transcript": g["transcript"], "caption": f.get("caption"), "description": f.get("description")})  # fmt: skip
    entries = [dict(b, control=None) for b in base]
    for k in range(CONTROL_SWAP):
        i = 9 * k + 4
        other = base[(i + 46) % len(base)]
        entries.append(dict(base[i], caption=other["caption"], description=other["description"], control="swap"))
    k, i = 0, 8
    while k < CONTROL_NUMBER and i < len(base) * 2:
        b = base[i % len(base)]
        m = re.search(r"\d+", b["description"] or "")
        if m and not any(e["control"] == "number" and e["item"] == b["item"] for e in entries):
            changed = b["description"][: m.start()] + str(int(m.group()) + 7) + b["description"][m.end():]
            entries.append(dict(b, description=changed, control="number"))
            k += 1
            i = 9 * k + 8
        else:
            i += 1
    rng = random.Random(352)
    rng.shuffle(entries)
    for n, e in enumerate(entries):
        e["sheet"] = f"S{n + 1:03d}"
    packs: list[list[dict]] = []
    for e in entries:  # first pack with room and no sheet of the same image
        for p in packs:
            if len(p) < PACK and all(x["item"] != e["item"] for x in p):
                p.append(e)
                break
        else:
            packs.append([e])
    # self-check (fan-out-pack-self-check): every sheet once, every image's bytes the gold's
    assert sorted(e["sheet"] for p in packs for e in p) == sorted(e["sheet"] for e in entries)
    for p in packs:
        assert len({e["item"] for e in p}) == len(p)
        for e in p:
            assert hashlib.sha256(Path(e["image"]).read_bytes()).hexdigest() == e["sha256"], e["image"]
    judge = DATA / ("dry/judge" if dry else "judge")
    (judge / "packs").mkdir(parents=True, exist_ok=True)
    key = {}
    for n, p in enumerate(packs, 1):
        blind = [{k: e[k] for k in ("sheet", "image", "sha256", "transcript", "caption", "description")} for e in p]
        (judge / "packs" / f"{n:02d}.json").write_text(json.dumps(blind, ensure_ascii=False, indent=1))
        for e in p:
            key[e["sheet"]] = {"item": e["item"], "control": e["control"], "pack": n}
    (judge / "key.json").write_text(json.dumps(key, indent=1))
    summary_ = {"sheets": len(entries), "packs": len(packs), "controls": Counter(e["control"] for e in entries if e["control"])}
    print(json.dumps(summary_, default=str))
    return summary_


def readers(dry: bool) -> dict:
    """The Fable reader's packs (plan.md § Judges): every field the judge failed and every control
    it passed, blind (the field alone, without the judge's view), packs of PACK, the image's
    sha256 checked again. Writes DATA/judge/reader-packs/NN.json."""
    judge = DATA / ("dry/judge" if dry else "judge")
    key = json.loads((judge / "key.json").read_text())
    sheets_ = {e["sheet"]: e for p in sorted((judge / "packs").glob("*.json")) for e in json.loads(p.read_text())}
    answers = {a["sheet"]: a for p in sorted((judge / "answers").glob("*.json")) for a in json.loads(p.read_text())}
    todo = []
    for sheet, k in sorted(key.items()):
        a = answers[sheet]
        for field in ("caption", "description"):
            if k["control"]:
                if field == "description" and a["description"] == "PASS" and a["caption"] == "PASS":
                    todo.append((sheet, field))
            elif a[field] == "FAIL":
                todo.append((sheet, field))
    items = [{"sheet": s_, "field": f, **{k: sheets_[s_][k] for k in ("image", "sha256", "transcript")},
              "text": sheets_[s_][f]} for s_, f in todo]  # fmt: skip
    for item in items:
        assert hashlib.sha256(Path(item["image"]).read_bytes()).hexdigest() == item["sha256"], item["image"]
    (judge / "reader-packs").mkdir(parents=True, exist_ok=True)
    for n in range(0, len(items), PACK):
        (judge / "reader-packs" / f"{n // PACK + 1:02d}.json").write_text(
            json.dumps(items[n : n + PACK], ensure_ascii=False, indent=1))  # fmt: skip
    print(json.dumps({"items": len(items), "packs": -(-len(items) // PACK)}))
    return {"items": len(items)}


def judged(dry: bool) -> dict:
    """Merges DATA/judge/answers/NN.json (the Opus judge) and DATA/judge/reader/*.json (the Fable
    reader of every FAIL and every control the judge passed): the final verdict of a field the
    judge failed is the reader's; a control's catch is the judge's own."""
    judge = DATA / ("dry/judge" if dry else "judge")
    key = json.loads((judge / "key.json").read_text())
    answers = {a["sheet"]: a for p in sorted((judge / "answers").glob("*.json")) for a in json.loads(p.read_text())}
    reader = {}
    for p in sorted((judge / "reader").glob("*.json")):
        for a in json.loads(p.read_text()):
            reader[(a["sheet"], a["field"])] = a
    items = gold()
    assert set(answers) == set(key), f"sheets without an answer: {sorted(set(key) - set(answers))}"
    fields = {"caption": [], "description": []}
    controls = defaultdict(lambda: [0, 0])
    for sheet, k in key.items():
        a = answers[sheet]
        if k["control"]:
            controls[k["control"]][0] += a["description"] == "FAIL" or (k["control"] == "swap" and a["caption"] == "FAIL")
            controls[k["control"]][1] += 1
            continue
        g = items[k["item"]]
        for field in fields:
            verdict = a[field]
            read = reader.get((sheet, field))
            final = read["verdict"] if verdict == "FAIL" and read else verdict
            fields[field].append({"image": f"{g['doc']}/{g['path']}", "judge": verdict,
                                  "reader": read["verdict"] if read else None, "final": final,
                                  "errors": a.get(f"{field}_errors", []) if final == "FAIL" else []})  # fmt: skip
    evidence = {"controls_failed_by_the_judge": {k: v for k, v in controls.items()},
                **{f: {"pass": sum(r["final"] == "PASS" for r in rows), "of": len(rows),
                       "judge_fail": sum(r["judge"] == "FAIL" for r in rows),
                       "reader_overturned": sum(r["judge"] == "FAIL" and r["final"] == "PASS" for r in rows),
                       "fails": [r for r in rows if r["final"] == "FAIL"]} for f, rows in fields.items()}}  # fmt: skip
    write("evidence-judge.json", evidence, dry)
    return evidence


COMMANDS = {"native": native, "enrichment": enrichment, "summary": summary, "a7": a7,
            "sheets": sheets, "readers": readers, "judged": judged}  # fmt: skip

if __name__ == "__main__":
    command, *flags = sys.argv[1:]
    if command == "reproduce":
        print(json.dumps(reproduce()))
    else:
        result = COMMANDS[command]("--dry" in flags)
        if command not in ("sheets", "readers"):
            print(json.dumps({k: v for k, v in result.items() if k not in ("rows", "documents", "requests")}, default=str)[:3000])
