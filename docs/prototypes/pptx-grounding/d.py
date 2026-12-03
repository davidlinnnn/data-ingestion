"""PROTOTYPE (#339): path D over the #331 decks. Throwaway; see README.md.

D: the model (out/vlm/, cached) gives each page's regions; each region's characters come from
the LibreOffice PDF's text layer; speaker notes, `show` flags and chart values from the PPTX.
Asks: does canonical-content/v1 hold D's content, what SCHEMA change does it need, and
what does grounding deliver per string (not per page as #331's 59/59 did)? See FINDINGS.md.
"""

import copy
import difflib
import json
import re
import sys
from pathlib import Path

import pypdfium2 as pdfium

import p331
from p331 import FURNITURE, Builder, as_is, grid_rows, loc, md_table, native, overlap, sha, units, vlm, with_proposals

HERE = Path(__file__).parent
PDF = HERE / "out" / "render" / "cjk"
H = 540.0
MARKER = re.compile(r"^\s*[•–◦▪●○■]\s*")  # list glyphs LibreOffice draws; never an ASCII '-', a minus sign
THRESHOLD = 0.8  # grounded vs model text, whitespace removed; below it the model's reading stays, `disputed`
REACH = 12.0  # pt: a character outside every box goes to the nearest box within this distance
CELL_GAP = 1.2  # a gap wider than this many line heights between two characters of a table row starts a new cell


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def unmark(text: str) -> str:
    return MARKER.sub("", text)


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, squash(a), squash(b)).ratio()


# --- grounding: every text-layer character goes to at most one region ----------------------


def chars(pdf: pdfium.PdfDocument, page: int) -> list[dict]:
    tp = pdf[page - 1].get_textpage()
    out = []
    for i in range(tp.count_chars()):
        ch = tp.get_text_range(i, 1)
        if ch == " " and pdfium.raw.FPDFText_IsGenerated(tp.raw, i):
            continue  # pdfium's own space between two text runs, not the slide's
        l, b, r, t = tp.get_charbox(i)
        out.append({"i": i, "ch": ch, "cx": (l + r) / 2, "cy": H - (b + t) / 2, "box": [l, H - t, r, H - b]})
    return out


def distance(c: dict, box: list[float]) -> float:
    dx = max(box[0] - c["cx"], 0.0, c["cx"] - box[2])
    dy = max(box[1] - c["cy"], 0.0, c["cy"] - box[3])
    return (dx * dx + dy * dy) ** 0.5


def assign(regions: list[dict], cs: list[dict], shift=(0.0, 0.0)) -> tuple[dict[int, list[dict]], dict]:
    """Each character to the nearest region (0 inside its box; the smallest box among several),
    if within REACH. Returns the characters per region index and counts of orphans (no region
    in reach) and contested (inside more than one box)."""
    got: dict[int, list[dict]] = {i: [] for i in range(len(regions))}
    tally = {"orphan": 0, "contested": 0}
    for c in cs:
        if not c["ch"].strip():  # spaces and line breaks follow the previous character's region
            for i in got:
                if got[i] and got[i][-1]["i"] == c["i"] - 1:
                    got[i].append(c)
            continue
        boxes = [[r["pt"][0] + shift[0], r["pt"][1] + shift[1], r["pt"][2] + shift[0], r["pt"][3] + shift[1]] for r in regions]
        far = [distance(c, bx) for bx in boxes]
        if not far or min(far) > REACH:
            tally["orphan"] += 1
            continue
        tally["contested"] += sum(f == 0 for f in far) > 1
        best = min(range(len(boxes)), key=lambda i: (far[i], (boxes[i][2] - boxes[i][0]) * (boxes[i][3] - boxes[i][1])))
        got[best].append(c)
    return got, tally


def paragraphs(layer: list[tuple[str, list[float]]]) -> list[tuple[str, list[float]]]:
    """Lines wrapped inside one box (the next starts within half a line below and overlaps
    it across) joined back, so a diagram node is one native_text entry."""
    out: list[tuple[str, list[float]]] = []
    for t, bx in layer:
        if out:
            pt_, pb = out[-1]
            h = pb[3] - pb[1]
            if 0 <= bx[1] - pb[3] < h / 2 + 2 and min(bx[2], pb[2]) > max(bx[0], pb[0]):
                out[-1] = (join([pt_, t]), [min(bx[0], pb[0]), pb[1], max(bx[2], pb[2]), bx[3]])
                continue
        out.append((t, bx))
    return out


def lines(cs: list[dict]) -> list[tuple[str, list[float]]]:
    """The characters as text-layer lines, as drawn (list glyphs kept), each with its box. A wide gap
    (CELL_GAP line heights) also ends a line: two shapes side by side share a text-layer line."""
    out, cur, prev = [], [], None
    for c in cs + [{"ch": "\n"}]:
        wide = prev and c["ch"].strip() and c["box"][0] - prev["box"][2] > CELL_GAP * max(prev["box"][3] - prev["box"][1], c["box"][3] - c["box"][1])
        if c["ch"].strip():
            prev = c
        if c["ch"] in "\r\n" or wide:
            if cur:
                text = "".join(x["ch"] for x in cur).strip()
                if text:
                    boxes = [x["box"] for x in cur if x["ch"].strip()]
                    out.append((text, [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]))
            cur = [] if c["ch"] in "\r\n" else [c]
            prev = None if c["ch"] in "\r\n" else c
            continue
        cur.append(c)
    return out


CJK = re.compile(r"[\u3000-\u9fff\uff00-\uffef]")


def join(parts: list[str]) -> str:
    """Text-layer lines as one text: no space where a CJK character meets the break."""
    out = ""
    for p in filter(None, parts):
        out += ("" if not out or CJK.match(out[-1]) or CJK.match(p[0]) else " ") + p
    return out


def hidden_shapes(path: Path) -> dict[int, set[int]]:
    """Per slide, the shapes whose text cannot be seen: wholly off the slide, or wholly under a
    later shape with a solid fill. Top-level shapes only (shortcut: enough for these decks)."""
    from pptx import Presentation
    from pptx.enum.dml import MSO_FILL

    out = {}
    for n, slide in enumerate(Presentation(path).slides, 1):
        shapes = [(s.shape_id, [s.left / 12700, s.top / 12700, (s.left + s.width) / 12700, (s.top + s.height) / 12700], s) for s in slide.shapes]
        gone = set()
        for k, (sid, bx, _) in enumerate(shapes):
            if bx[2] <= 0 or bx[0] >= 960 or bx[3] <= 0 or bx[1] >= 540:
                gone.add(sid)
            for _, top, shp in shapes[k + 1:]:
                solid = getattr(shp, "fill", None) is not None and shp.fill.type == MSO_FILL.SOLID
                if solid and top[0] <= bx[0] and top[1] <= bx[1] and top[2] >= bx[2] and top[3] >= bx[3]:
                    gone.add(sid)
        out[n] = gone
    return out


# --- the D candidate -----------------------------------------------------------------------


def chart_texts(path: Path) -> dict[int, set[str]]:
    """Per slide, every text a chart part holds (titles, axis titles, category and series
    names, cached values): what a chart may draw, read from the PPTX."""
    from pptx import Presentation

    out: dict[int, set[str]] = {}
    for n, slide in enumerate(Presentation(path).slides, 1):
        for shp in slide.shapes:
            if getattr(shp, "has_chart", False) and shp.has_chart:
                space = shp.chart._chartSpace
                found = space.xpath(".//a:t/text()") + space.xpath(".//c:v/text()")
                out.setdefault(n, set()).update(squash(t) for t in found if t.strip())
    return out


CHARTS: dict[int, set[str]] = {}  # set by main per deck: chart_texts of the deck being built


def native_runs(slides: list[dict]) -> dict[int, dict[str, frozenset[str]]]:
    """Per slide, every run of whole paragraphs of one shape, every table cell and every chart
    text, whitespace removed, mapped to the units it is made of."""
    runs: dict[int, dict[str, frozenset[str]]] = {}
    for s in slides:
        r = runs.setdefault(s["slide"], {})
        r.update({t: frozenset() for t in CHARTS.get(s["slide"], set())})  # matchable, not COVERAGE units
        for shp in s["shapes"]:
            paras = [squash(t) for _, t in shp["paras"]]
            for i in range(len(paras)):
                for j in range(i + 1, len(paras) + 1):
                    r["".join(paras[i:j])] = frozenset(paras[i:j])
            if shp["kind"] == "table":
                r.update({squash(c["text"]): frozenset([squash(c["text"])]) for c in shp["grid"]["cells"] if c["text"].strip()})
    return runs


def pick(parts: list[str], runs: dict[str, frozenset[str]]) -> str | None:
    """The lines joined as drawn, or without their list glyphs, whichever is a native run;
    else None. A glyph is dropped only when the native text lacks it."""
    for variant in (join(parts), join([unmark(x) for x in parts])):
        if squash(variant) in runs:
            return variant
    return None


def candidate_d(deck: str, slides: list[dict], deck_bytes: bytes, shift=(0.0, 0.0), notes_markdown="", check="native") -> tuple[dict, dict]:
    """check="native": text-layer text is delivered as source text only when it is exactly a
    run of whole paragraphs of one shape (or a table cell) on that slide; otherwise the block,
    entry or table carries a `disputed` status. check="model": only when close to the model's
    reading (THRESHOLD); native_text entries unchecked. stats["as_source"] lists every string
    delivered as source text, for the exactness count."""
    runs = native_runs(slides)
    shown = [s for s in slides if not s["hidden"]]
    b = Builder(deck, slides, {s["slide"]: i for i, s in enumerate(shown, 1)})
    b.omitted += [{"ref": None, "reason": "HIDDEN_SLIDE", "locators": [loc(s["slide"])]} for s in slides if s["hidden"]]
    pdf = pdfium.PdfDocument(PDF / f"{deck}.pdf")
    stats = {"text_blocks": 0, "grounded": 0, "disputed": 0, "no_text_layer": 0, "orphan": 0, "contested": 0,
             "cells": 0, "cells_grounded": 0, "entries": 0, "entries_disputed": 0, "decisions": [], "as_source": []}  # fmt: skip
    for slide in shown:
        n, page = slide["slide"], b.pages[slide["slide"]]
        regions = vlm(deck, page)
        got, tally = assign(regions, chars(pdf, page), shift)
        stats["orphan"] += tally["orphan"]
        stats["contested"] += tally["contested"]
        charts = [s for s in slide["shapes"] if s["kind"] == "chart"]
        for i, r in enumerate(regions):
            layer = lines(got[i])
            if r["label"] in FURNITURE:
                b.omitted.append({"ref": b.ref("texts"), "reason": "FURNITURE"})
                continue
            if r["label"] in ("picture", "chart", "diagram"):
                ref = b.ref("pictures")
                image = b.crop(n, r["pt"], f"p{page}-{i}")
                native_text, doubtful = [], []
                for t, bx in paragraphs(layer):
                    stats["entries"] += 1
                    chosen = pick([t], runs.get(n, {})) if check == "native" else unmark(t)
                    entry = {"ref": b.ref("texts"), "text": chosen or unmark(t), "role_uncertain": True, "locators": [loc(n, bbox=bx)]}
                    native_text.append(entry)
                    if chosen is None:
                        doubtful.append(entry)
                    else:
                        stats["as_source"].append((n, chosen))
                b.blocks.append({"ref": ref, "kind": "chart" if r["label"] == "chart" else "picture", "locators": [loc(n, bbox=r["pt"])],
                                 "markdown": f"![]({image})", "image": image, "native_text": native_text})  # fmt: skip
                b.enrich(f"{ref}/description", "picture-interpretation", ref, r["description"] or r["text"])
                for entry in doubtful:  # text-layer text that is no native run: declared, not passed off as source
                    stats["entries_disputed"] += 1
                    b.enrich(f"{entry['ref']}/reading", "slide-reading", entry["ref"], entry["text"], origin="reconstruction", status="disputed")
                chart = max(charts, key=lambda s: overlap(r["pt"], s["box"]), default=None)
                if r["label"] == "chart" and chart and overlap(r["pt"], chart["box"]) > 0.5:  # values from the PPTX
                    ch = chart["chart"]
                    rows = [[""] + [x["name"] for x in ch["series"]]]
                    rows += [[c] + [f"{x['values'][k]:g}" for x in ch["series"]] for k, c in enumerate(ch["categories"])]
                    cells = [{"row": a, "col": z, "row_span": 1, "col_span": 1, "text": t, "column_header": a == 0,
                              "row_header": z == 0 and a > 0} for a, row in enumerate(rows) for z, t in enumerate(row)]  # fmt: skip
                    b.blocks.append({"ref": b.ref("tables"), "kind": "table", "parent": ref, "locators": [loc(n, bbox=chart["box"])],
                                     "markdown": md_table(rows), "grid": {"num_rows": len(rows), "num_cols": len(rows[0]), "cells": cells}})  # fmt: skip
                continue
            if r["label"] == "table":
                ref = b.ref("tables")
                pool = [t for t, _ in layer]
                rows, table_status = [], "unverified"
                for row in r["table"]:
                    out = []
                    for cell in row:
                        stats["cells"] += bool(cell.strip())
                        best = max(pool, key=lambda t: similar(cell, t), default=None)
                        if not cell.strip() or best is None:
                            out.append(cell)  # nothing drawn here, or a screenshot: the model's reading
                            continue
                        chosen = pick([best], runs.get(n, {})) if check == "native" else (best if similar(cell, best) >= THRESHOLD else None)
                        if chosen is None:
                            out.append(cell)
                            table_status = "disputed"
                            continue
                        stats["cells_grounded"] += 1
                        stats["as_source"].append((n, chosen))
                        out.append(chosen)
                        pool.remove(best)
                    rows.append(out)
                b.blocks.append({"ref": ref, "kind": "table", "locators": [loc(n, bbox=r["pt"])], "markdown": md_table(rows)})
                cells = [{"row": a, "col": z, "row_span": 1, "col_span": 1, "text": t, "column_header": a == 0, "row_header": False}
                         for a, row in enumerate(rows) for z, t in enumerate(row)]  # fmt: skip
                b.enrich(f"{ref}/status", "table-status", ref, {"html": "", "grid": {"num_rows": len(rows), "num_cols": len(rows[0]), "cells": cells}},
                         origin="reconstruction", status=table_status)  # fmt: skip
                continue
            stats["text_blocks"] += 1
            drawn = [t for t, _ in layer]
            grounded = join([unmark(t) for t in drawn])
            ref = b.ref("texts")
            kind = {"title": "title" if n == shown[0]["slide"] else "section_header"}.get(r["label"], r["label"])
            if not layer:
                text, status = r["text"], "unverified"
                stats["no_text_layer"] += 1
            elif (chosen := (pick(drawn, runs.get(n, {})) if check == "native"
                             else grounded if similar(r["text"], grounded) >= THRESHOLD else None)) is not None:  # fmt: skip
                text, status = chosen, None
                stats["grounded"] += 1
                stats["as_source"].append((n, chosen))
            else:
                text, status = r["text"], "disputed"
                stats["disputed"] += 1
            stats["decisions"].append({"slide": n, "ref": ref, "model": r["text"], "layer": grounded, "used": text,
                                       "status": status or "grounded", "ratio": round(similar(r["text"], grounded), 3)})  # fmt: skip
            md = {"title": "# ", "section_header": "## "}.get(kind, "  " * r["level"] + "- " if kind == "list_item" else "") + text
            b.blocks.append({"ref": ref, "kind": kind, "locators": [loc(n, bbox=r["pt"])], "markdown": md, "text": text, "role_uncertain": True})
            if status:
                b.enrich(f"{ref}/reading", "slide-reading", ref, r["text"], origin="reconstruction", status=status)
        for t in slide["notes"]:  # from the PPTX
            b.blocks.append({"ref": b.ref("texts"), "kind": "notes", "locators": [loc(n)], "markdown": notes_markdown and notes_markdown + t,
                             "text": t, "role_uncertain": False})  # fmt: skip
    return b.content(deck_bytes), stats


# --- checks --------------------------------------------------------------------------------


def coverage_337(content: dict, slides: list[dict], unseen: dict[int, set[int]] | None = None) -> dict:
    """#337's PPTX COVERAGE, reading the PPTX. Each native text unit of a shown slide (a
    paragraph or a table cell), whitespace ignored, must equal one delivered string on that
    slide (a cell of a grid or table-status grid, a native_text entry, a block's text), or be
    one of the paragraphs of a block whose text is exactly a run of one shape's paragraphs. A
    slide with a `disputed` block, entry or table is let through. Text that cannot be seen
    (unseen) is not counted. Every note is a notes block; every hidden slide a HIDDEN_SLIDE
    range; pages are the shown slides."""
    runs = native_runs(slides)
    status = {e["target_refs"][0]: e for e in content["enrichments"] if e["method_ref"]["id"] == "table-status"}
    disputed = {e["target_refs"][0] for e in content["enrichments"] if e["status"] == "disputed"}
    exact: dict[int, set[str]] = {}
    notes: dict[int, set[str]] = {}
    disputed_slides = set()
    for blk in content["blocks"]:
        slide = blk["locators"][0]["slide"]
        if blk["kind"] == "notes":
            notes.setdefault(slide, set()).add(squash(blk["text"]))
            continue
        got = exact.setdefault(slide, set())
        if "text" in blk:
            got.add(squash(blk["text"]))
            got |= runs.get(slide, {}).get(squash(blk["text"]), frozenset())
        got |= {squash(e["text"]) for e in blk.get("native_text", [])}
        got |= {squash(c["text"]) for c in blk.get("grid", {}).get("cells", [])}
        got |= {squash(c["text"]) for c in status.get(blk["ref"], {}).get("content", {}).get("grid", {}).get("cells", [])}
        refs = {blk["ref"]} | {e["ref"] for e in blk.get("native_text", [])}
        if refs & disputed:
            disputed_slides.add(slide)
    failures, let_through = [], 0
    for s in slides:
        n = s["slide"]
        if s["hidden"]:
            continue
        for _, shape, text in units(s):
            t = squash(text)
            if not t or shape in (unseen or {}).get(n, set()):
                continue
            if shape == "notes":
                if t not in notes.get(n, set()):
                    failures.append(f"slide {n} note {text[:20]!r}")
            elif t not in exact.get(n, set()):
                if n in disputed_slides:
                    let_through += 1
                else:
                    failures.append(f"slide {n} {text[:20]!r}")
    hidden = sorted(s["slide"] for s in slides if s["hidden"])
    ranges = sorted(x["slide"] for o in content["omitted"] if o["reason"] == "HIDDEN_SLIDE" for x in o["locators"])
    if ranges != hidden:
        failures.append(f"HIDDEN_SLIDE {ranges}, hidden {hidden}")
    if sorted(p["page"] for p in content["pages"]) != sorted(s["slide"] for s in slides if not s["hidden"]):
        failures.append("pages are not the shown slides")
    return {"pass": not failures, "failures": failures[:6], "let_through_by_disputed": let_through}


def exactness(stats: dict, slides: list[dict]) -> dict:
    """Every string delivered as source text (block text, native_text entry, table cell): is
    it exactly a native run or cell? If not: `bleed` when it holds more, `clip` when less."""
    runs = native_runs(slides)
    tally = {"exact": 0, "bleed": 0, "clip": 0, "other": 0, "details": []}
    for slide, text in stats["as_source"]:
        t, options = squash(text), runs.get(slide, {})
        if t in options:
            tally["exact"] += 1
            continue
        kind = "bleed" if any(o in t for o in options if o) else "clip" if any(t in o for o in options) else "other"
        tally[kind] += 1
        tally["details"].append(f"slide {slide} {kind}: {text[:40]!r}")
    return tally


def main():
    assert unmark("-0.3 nm") == "-0.3 nm" and unmark("• 更換") == "更換"  # a minus sign is never a list glyph
    manifest = json.loads((HERE / "manifest.json").read_text())
    summary = {}
    for deck, digest in manifest["decks"].items():
        data = (HERE / "decks" / f"{deck}.pptx").read_bytes()
        assert sha(data) == digest, f"{deck}: fixture changed"
        slides = native(HERE / "decks" / f"{deck}.pptx")
        CHARTS.clear()
        CHARTS.update(chart_texts(HERE / "decks" / f"{deck}.pptx"))
        unseen = hidden_shapes(HERE / "decks" / f"{deck}.pptx")
        content, stats = candidate_d(deck, slides, data)
        (HERE / "out" / f"{deck}.D.json").write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n")
        row = {"check_content_as_is": as_is(content), "with_proposals": with_proposals(content),
               "coverage_337": coverage_337(content, slides, unseen), "coverage_without_visibility_rule": coverage_337(content, slides)["pass"],
               "unseen_shapes": {k: sorted(v) for k, v in unseen.items() if v}, "exactness": exactness(stats, slides),
               "grounding": {k: v for k, v in stats.items() if k not in ("decisions", "as_source")},
               "not_grounded": [d for d in stats["decisions"] if d["status"] != "grounded"]}  # fmt: skip
        # negative controls, each must fail COVERAGE
        controls = {}
        controls["notes_dropped"] = dict(content, blocks=[x for x in content["blocks"] if x["kind"] != "notes"])
        bad = copy.deepcopy(content)
        victim = next(x for x in bad["blocks"] if x.get("text") and x["kind"] not in ("notes", "title", "section_header"))
        victim["text"] = victim["text"][:-1] + "?"
        controls["last_char_of_a_block_replaced"] = bad
        if deck == "t1-flow-zh":  # an entry that is a substring of another (通過 in 未通過)
            bad = copy.deepcopy(content)
            for x in bad["blocks"]:
                x["native_text"] = [e for e in x.get("native_text", []) if e["text"] != "通過"] if "native_text" in x else x.get("native_text")
                if x.get("native_text") is None:
                    x.pop("native_text", None)
            controls["entry_通過_dropped"] = bad
        if deck == "d2-review-en":  # a cell that is a substring of another (3 in p95 300)
            bad = copy.deepcopy(content)
            for e in bad["enrichments"]:
                if e["method_ref"]["id"] == "table-status":
                    for c in e["content"]["grid"]["cells"]:
                        if c["text"] == "3":
                            c["text"] = "8"
            controls["cell_3_changed"] = bad
        row["controls_pass_coverage"] = {k: coverage_337(v, slides, unseen)["pass"] for k, v in controls.items()}
        # boxes shifted right and down: what each consistency check delivers on a near miss
        row["shift"] = {}
        for d in (2, 4, 8, 12, 16):
            row["shift"][d] = {}
            for check in ("model", "native"):
                shifted, st = candidate_d(deck, slides, data, shift=(d, d), check=check)
                cov = coverage_337(shifted, slides, unseen)
                ex = exactness(st, slides)
                row["shift"][d][check] = {"as_source_exact": ex["exact"], "as_source_wrong": ex["bleed"] + ex["clip"] + ex["other"],
                                          "disputed": st["disputed"] + st["entries_disputed"], "coverage_pass": cov["pass"],
                                          "let_through": cov["let_through_by_disputed"], "wrong": ex["details"][:3]}  # fmt: skip
        summary[deck] = row
    (HERE / "out" / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    json.dump(summary, sys.stdout, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
