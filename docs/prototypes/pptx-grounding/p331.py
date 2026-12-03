"""PROTOTYPE (#331): does canonical-content/v1 hold a PPTX deck? Throwaway; see README.md.

Builds two candidates per deck and checks them:
  R  rendering-only: the colleague's flow as described (PPTX -> PDF -> page images -> model),
     every block read by the model from a page image (out/vlm/, cached answers).
  N  native + rendering: python-pptx reads the slides' own shapes, tables, pictures, charts,
     connectors and notes; the rendering supplies page images, crops and the model's
     descriptions of pictures, charts and diagrams.
"""

import copy
from functools import partial
import difflib
import hashlib
import json
import re
from pathlib import Path
from typing import Literal

from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER
from pptx.oxml.ns import qn
from pptx.shapes.connector import Connector
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from kp_canonicalization.methods import canonical_mapping as cm
from kp_canonicalization.methods.canonical_mapping import check_content
from kp_canonicalization.stages import ProcessingFailure

HERE = Path(__file__).parent
OUT = HERE / "out"
RENDER = OUT / "render" / "cjk"
PX = 2.0  # page images are rendered at scale 2: 1 pt = 2 px
EMU = 12700  # per pt


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# --- the native read (python-pptx) -------------------------------------------------------


def box(shp) -> list[float]:
    # shortcut: a group's child offsets are taken as slide coordinates, true for the fixtures
    # (python-pptx sizes each group to its children); a real reader applies chOff/chExt.
    return [shp.left / EMU, shp.top / EMU, (shp.left + shp.width) / EMU, (shp.top + shp.height) / EMU]


def walk(shapes, group=None):
    for shp in shapes:
        if shp.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from walk(shp.shapes, group=shp.shape_id)
            continue
        s = {"id": shp.shape_id, "name": shp.name, "group": group, "box": box(shp), "paras": []}
        if isinstance(shp, Connector):
            cx = shp._element
            st, en = cx.find(".//" + qn("a:stCxn")), cx.find(".//" + qn("a:endCxn"))
            s |= {"kind": "connector", "from": int(st.get("id")) if st is not None else None,
                  "to": int(en.get("id")) if en is not None else None}  # fmt: skip
        elif shp.has_chart:
            ch = shp.chart
            s |= {"kind": "chart", "chart": {
                "type": str(ch.chart_type), "categories": [str(c) for c in ch.plots[0].categories],
                "series": [{"name": x.name, "values": list(x.values)} for x in ch.series]}}  # fmt: skip
        elif shp.has_table:
            cells = []
            for r, row in enumerate(shp.table.rows):
                for c, cell in enumerate(row.cells):
                    if cell.is_spanned:
                        continue
                    rs, cs = (cell.span_height, cell.span_width) if cell.is_merge_origin else (1, 1)
                    cells.append({"row": r, "col": c, "row_span": rs, "col_span": cs, "text": cell.text,
                                  "column_header": r == 0, "row_header": False})  # fmt: skip
            s |= {"kind": "table", "grid": {"num_rows": len(shp.table.rows),
                                            "num_cols": len(shp.table.columns), "cells": cells}}  # fmt: skip
        elif shp.shape_type == MSO_SHAPE_TYPE.PICTURE:
            s |= {"kind": "picture", "alt": shp._element.nvPicPr.cNvPr.get("descr") or "",
                  "blob": shp.image.blob, "ext": shp.image.ext}  # fmt: skip
        else:
            ph = shp.placeholder_format.type if shp.is_placeholder else None
            s["kind"] = {PP_PLACEHOLDER.TITLE: "title", PP_PLACEHOLDER.CENTER_TITLE: "title",
                         PP_PLACEHOLDER.BODY: "body", PP_PLACEHOLDER.OBJECT: "body", PP_PLACEHOLDER.SUBTITLE: "subtitle"}.get(ph, "shape")  # fmt: skip
        if getattr(shp, "has_text_frame", False) and shp.has_text_frame:
            s["paras"] = [(p.level, p.text) for p in shp.text_frame.paragraphs if p.text.strip()]
        yield s


def native(path: Path) -> list[dict]:
    prs = Presentation(path)
    slides = []
    for n, slide in enumerate(prs.slides, 1):
        notes = []
        if slide.has_notes_slide:
            notes = [p.text for p in slide.notes_slide.notes_text_frame.paragraphs if p.text.strip()]
        slides.append({"slide": n, "hidden": slide._element.get("show") == "0",
                       "shapes": list(walk(slide.shapes)), "notes": notes})  # fmt: skip
    return slides


def units(slide: dict) -> list[tuple]:
    """The proposed COVERAGE baseline: each text a slide carries, read from the PPTX itself.
    (slide, shape id or 'notes', text); a picture or chart is one unit with no text."""
    out = []
    for s in slide["shapes"]:
        out += [(slide["slide"], s["id"], t) for _, t in s["paras"]]
        if s["kind"] == "table":
            out += [(slide["slide"], s["id"], c["text"]) for c in s["grid"]["cells"] if c["text"].strip()]
        if s["kind"] in ("picture", "chart"):
            out.append((slide["slide"], s["id"], ""))
    out += [(slide["slide"], "notes", t) for t in slide["notes"]]
    return out


# --- shared candidate parts ---------------------------------------------------------------


class Builder:
    def __init__(self, deck: str, slides: list[dict], pages: dict[int, int]):
        self.deck, self.slides, self.pages = deck, slides, pages  # pages: slide -> rendered page
        self.blocks, self.enrichments, self.omitted, self.limitations = [], [], [], []
        self.artifacts: dict[str, dict] = {}
        self.n = {"texts": 0, "tables": 0, "pictures": 0}

    def ref(self, collection: str) -> str:
        ref = f"#/{collection}/{self.n[collection]}"
        self.n[collection] += 1
        return ref

    def artifact(self, path: str, kind: str, data: bytes) -> str:
        item = sha(f"{self.deck}/{path.split('/')[0]}".encode())  # stands in for the item's reuse key
        ref = f"{item}/{path}"
        self.artifacts[ref] = {"ref": ref, "kind": kind, "media_type": cm.MEDIA_TYPES.get(Path(path).suffix, "application/octet-stream"),
                               "sha256": sha(data), "size": len(data)}  # fmt: skip
        return ref

    def page_png(self, slide: int) -> Path:
        return RENDER / f"{self.deck}.p{self.pages[slide]}.png"

    def crop(self, slide: int, bbox: list[float], name: str) -> str:
        from PIL import Image
        import io

        img = Image.open(self.page_png(slide)).crop([round(v * PX) for v in bbox])
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return self.artifact(f"pictures/{name}.png", "picture_image", buf.getvalue())

    def enrich(self, item_id, method, target, content, origin="interpretation", status="unverified"):
        self.enrichments.append({"item_id": item_id, "method_ref": {"id": method, "version": 1, "digest": "prototype"},
                                 "scope": "item", "origin": origin, "target_refs": [target], "content": content,
                                 "evidence_refs": [], "status": status, "status_reason": "", "signals": {}})  # fmt: skip

    def content(self, deck_bytes: bytes) -> dict:
        pages = []
        for slide in sorted(self.pages):
            data = self.page_png(slide).read_bytes()
            pages.append({"page": slide, "width": 960.0, "height": 540.0,
                          "image": self.artifact(f"pages/{slide}.png", "page_image", data)})  # fmt: skip
        return {
            "schema": "canonical-content/v1",
            "revision": {"canonical_revision_id": "crv_" + "0" * 32, "document_uid": "doc_proto", "source_revision_id": "srv_proto",
                         "request_id": "0" * 32, "adopted_version": "1", "adoption_sequence": 1},  # fmt: skip
            "source_files": [{"role": "main", "sha256": sha(deck_bytes), "size": len(deck_bytes),
                              "media_type": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}],  # fmt: skip
            "processing": {"profile": "slides-pptx@0", "status_rule": "v1", "methods": [],
                           "runtime_identity": {"python": "3.12", "docling_slim": "", "build_id": "prototype"}},  # fmt: skip
            "pages": pages, "blocks": self.blocks, "enrichments": self.enrichments,
            "limitations": self.limitations, "omitted": self.omitted,
            "artifacts": sorted(self.artifacts.values(), key=lambda a: a["ref"]),
        }


def loc(slide, shape=None, bbox=None):
    out = {"kind": "pptx", "slide": slide}
    if shape is not None:
        out["shape"] = shape
    if bbox is not None:
        out["bbox"] = {"l": round(bbox[0], 1), "t": round(bbox[1], 1), "r": round(bbox[2], 1), "b": round(bbox[3], 1),
                       "coord_origin": "TOPLEFT", "unit": "pt"}  # fmt: skip
    return out


def md_table(rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * len(rows[0])]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows[1:]])


def grid_rows(grid: dict) -> list[list[str]]:
    rows = [[""] * grid["num_cols"] for _ in range(grid["num_rows"])]
    for c in grid["cells"]:
        rows[c["row"]][c["col"]] = c["text"]
    return rows


def vlm(deck: str, page: int, render="cjk") -> list[dict]:
    regions = json.loads((OUT / "vlm" / f"{render}-{deck}.p{page}.json").read_text())["regions"]
    for r in regions:
        r["pt"] = [v / PX for v in r["bbox"]]
    return regions


def overlap(a, b) -> float:
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return w * h / max(1e-9, (b[2] - b[0]) * (b[3] - b[1]))


# --- R: rendering only (the colleague's flow as described) -------------------------------

FURNITURE = {"page_header", "page_footer", "page_number"}
PATH_C_LIMITATIONS = [  # the user's 2026-12-03 ruling (path C): what the rendering cannot give
    ("SLIDE_TEXT_FROM_RENDERING", "Every block's text is a model's reading of the slide rendering, not the PPTX's own text."),
    ("SPEAKER_NOTES_NOT_DELIVERED", "Speaker notes are not in the rendering and are not delivered."),
    ("CHART_VALUES_FROM_RENDERING", "Chart values are only what the rendering shows; the chart's own data is not read."),
]


def candidate_r(deck: str, slides: list[dict], deck_bytes: bytes, shape="a", flags=False) -> dict:
    """Rendering only. The flow sees PDF pages, not slides: with no read of the PPTX it takes
    page n as slide n, so every page after a hidden slide is located on the wrong slide.
    flags=True is the ruled path C: the slides' `show` flags are read (nothing else), so each
    page gets its slide number and each hidden slide is a HIDDEN_SLIDE range."""
    shown = [s["slide"] for s in slides if not s["hidden"]]
    slide_of = {p: (shown[p - 1] if flags else p) for p in range(1, len(shown) + 1)}
    b = Builder(deck, slides, {slide_of[p]: p for p in slide_of})
    if flags:
        b.omitted += [{"ref": None, "reason": "HIDDEN_SLIDE", "locators": [loc(s["slide"])]} for s in slides if s["hidden"]]
        b.limitations += [{"code": code, "scope": "profile", "detail": detail} for code, detail in PATH_C_LIMITATIONS]
    for page, n in slide_of.items():
        for i, r in enumerate(vlm(deck, page)):
            if r["label"] in FURNITURE:
                b.omitted.append({"ref": b.ref("texts"), "reason": "FURNITURE"})
                continue
            if r["label"] in ("picture", "chart", "diagram"):
                ref = b.ref("pictures")
                image = b.crop(n, r["pt"], f"p{page}-{i}")
                b.blocks.append({"ref": ref, "kind": "chart" if r["label"] == "chart" else "picture",
                                 "locators": [loc(n, bbox=r["pt"])], "markdown": f"![]({image})",
                                 "image": image, "native_text": []})  # fmt: skip
                b.enrich(f"{ref}/description", "picture-interpretation", ref, r["description"])
                continue
            if r["label"] == "table":
                ref = b.ref("tables")
                rows = r["table"]
                b.blocks.append({"ref": ref, "kind": "table", "locators": [loc(n, bbox=r["pt"])], "markdown": md_table(rows)})
                cells = [{"row": i, "col": j, "row_span": 1, "col_span": 1, "text": t, "column_header": i == 0, "row_header": False}
                         for i, row in enumerate(rows) for j, t in enumerate(row)]  # fmt: skip
                b.enrich(f"{ref}/status", "table-status", ref, {"html": "", "grid": {"num_rows": len(rows), "num_cols": len(rows[0]), "cells": cells}},
                         origin="reconstruction")  # fmt: skip
                continue
            ref = b.ref("texts")
            kind = {"title": "title" if n == 1 else "section_header"}.get(r["label"], r["label"])
            md = {"title": "# ", "section_header": "## "}.get(kind, "  " * r["level"] + "- " if kind == "list_item" else "") + r["text"]
            b.blocks.append({"ref": ref, "kind": kind, "locators": [loc(n, bbox=r["pt"])], "markdown": md,
                             "text": r["text"], "role_uncertain": False})  # fmt: skip
            if shape == "a":  # each model-read block backed by an enrichment with a status
                b.enrich(f"{ref}/reading", "slide-reading", ref, r["text"], origin="reconstruction")
    if shape == "b":
        b.limitations.append({"code": "TEXT_FROM_MODEL", "scope": "document",
                              "detail": "Every block's text was read by a model from the slide rendering."})  # fmt: skip
    return b.content(deck_bytes)


def candidate_c(deck: str, slides: list[dict], deck_bytes: bytes) -> dict:
    """Q2 shape (c): one picture block per page, the model's whole reading as its supplement."""
    n_pages = len([s for s in slides if not s["hidden"]])
    b = Builder(deck, slides, {p: p for p in range(1, n_pages + 1)})
    for page in range(1, n_pages + 1):
        ref = b.ref("pictures")
        image = b.crop(page, [0, 0, 960, 540], f"slide{page}")
        b.blocks.append({"ref": ref, "kind": "picture", "locators": [loc(page)], "markdown": f"![]({image})",
                         "image": image, "native_text": []})  # fmt: skip
        text = "\n".join(r["text"] or r["description"] for r in vlm(deck, page) if r["label"] not in FURNITURE)
        b.enrich(f"{ref}/reading", "slide-reading", ref, text)
    return b.content(deck_bytes)


# --- N: native + rendering ----------------------------------------------------------------


def diagrams(slide: dict) -> list[set[int]]:
    """Shapes joined by connectors, with their groups and the loose text boxes inside them."""
    shapes = {s["id"]: s for s in slide["shapes"]}
    links = [(s["from"], s["to"]) for s in slide["shapes"] if s["kind"] == "connector"]
    comps: list[set[int]] = []
    for a, z in links:
        hit = [c for c in comps if a in c or z in c]
        merged = set().union({a, z}, *hit)
        comps = [c for c in comps if c not in hit] + [merged]
    for comp in comps:
        groups = {shapes[i]["group"] for i in comp if shapes[i]["group"]}
        comp |= {s["id"] for s in slide["shapes"] if s["group"] in groups}
        comp |= {s["id"] for s in slide["shapes"] if s["kind"] == "connector" and s["from"] in comp}
        u = union([shapes[i]["box"] for i in comp])
        comp |= {s["id"] for s in slide["shapes"] if s["kind"] == "shape" and overlap(u, s["box"]) > 0.9}
    return comps


def described(regions, bx) -> str:
    """The model's words for the region that covers this shape: its description, or its text
    when the model took the picture for text (D3's logo). Asserts the region overlaps."""
    region = max(regions, key=lambda r: (overlap(bx, r["pt"]) > 0.5, r["label"] in ("diagram", "picture", "chart"), overlap(bx, r["pt"])))
    assert overlap(bx, region["pt"]) > 0.5, (bx, region)
    return region["description"] or region["text"]


def union(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def candidate_n(deck: str, slides: list[dict], deck_bytes: bytes) -> dict:
    shown = [s for s in slides if not s["hidden"]]
    b = Builder(deck, slides, {s["slide"]: i for i, s in enumerate(shown, 1)})
    for slide in slides:
        n = slide["slide"]
        if slide["hidden"]:
            b.omitted.append({"ref": None, "reason": "HIDDEN_SLIDE", "locators": [loc(n)]})
            continue
        regions = vlm(deck, b.pages[n])
        comps = diagrams(slide)
        inside = set().union(*comps) if comps else set()
        items = [("shape", s) for s in slide["shapes"] if s["id"] not in inside and s["kind"] != "connector"]
        items += [("diagram", c) for c in comps]
        by_id = {s["id"]: s for s in slide["shapes"]}

        def where(item):
            kind, x = item
            bx = x["box"] if kind == "shape" else union([by_id[i]["box"] for i in x])
            return (0 if kind == "shape" and x["kind"] == "title" else 1, round(bx[1] / 20), bx[0])

        for kind, x in sorted(items, key=where):
            if kind == "diagram":
                members = [by_id[i] for i in sorted(x)]
                bx = union([m["box"] for m in members])
                ref = b.ref("pictures")
                image = b.crop(n, bx, f"s{n}-diagram{ref.rsplit('/', 1)[1]}")
                native_text = [{"ref": b.ref("texts"), "text": t, "role_uncertain": False,
                                "locators": [loc(n, m["id"], m["box"])]} for m in members for _, t in m["paras"]]  # fmt: skip
                b.blocks.append({"ref": ref, "kind": "picture", "locators": [loc(n, bbox=bx)], "markdown": f"![]({image})",
                                 "image": image, "native_text": native_text})  # fmt: skip
                b.enrich(f"{ref}/description", "picture-interpretation", ref, described(regions, bx))
                by_shape = {nt["locators"][0]["shape"]: nt["ref"] for nt in native_text}  # a node's first paragraph
                edges = [{"from": by_shape.get(m["from"]), "to": by_shape.get(m["to"])} for m in members if m["kind"] == "connector"]
                b.enrich(f"{ref}/connectors", "pptx-connectors", ref, {"edges": edges}, origin="reconstruction")
                continue
            s = x
            if s["kind"] == "table":
                ref = b.ref("tables")
                b.blocks.append({"ref": ref, "kind": "table", "locators": [loc(n, s["id"], s["box"])],
                                 "markdown": md_table(grid_rows(s["grid"])), "grid": s["grid"]})  # fmt: skip
                continue
            if s["kind"] in ("picture", "chart"):
                ref = b.ref("pictures")
                if s["kind"] == "picture":
                    image = b.artifact(f"pictures/s{n}-{s['id']}.{s['ext']}", "picture_image", s["blob"])
                else:  # a chart has no image of its own: the rendering's crop
                    image = b.crop(n, s["box"], f"s{n}-{s['id']}")
                blk = {"ref": ref, "kind": s["kind"], "locators": [loc(n, s["id"], s["box"])], "markdown": f"![{s.get('alt', '')}]({image})",
                       "image": image, "native_text": []}  # fmt: skip
                if s.get("alt"):
                    blk["alt"] = s["alt"]
                b.blocks.append(blk)
                b.enrich(f"{ref}/description", "picture-interpretation", ref, described(regions, s["box"]))
                if s["kind"] == "chart":  # the chart's own data: a native grid under the picture
                    ch = s["chart"]
                    rows = [[""] + [x["name"] for x in ch["series"]]]
                    rows += [[c] + [f"{x['values'][i]:g}" for x in ch["series"]] for i, c in enumerate(ch["categories"])]
                    cells = [{"row": i, "col": j, "row_span": 1, "col_span": 1, "text": t, "column_header": i == 0,
                              "row_header": j == 0 and i > 0} for i, row in enumerate(rows) for j, t in enumerate(row)]  # fmt: skip
                    b.blocks.append({"ref": b.ref("tables"), "kind": "table", "parent": ref, "locators": [loc(n, s["id"])],
                                     "markdown": md_table(rows), "grid": {"num_rows": len(rows), "num_cols": len(rows[0]), "cells": cells}})  # fmt: skip
                continue
            for level, t in s["paras"]:
                if s["kind"] == "title":
                    kind, md = ("title", "# ") if n == 1 else ("section_header", "## ")
                elif s["kind"] == "body":
                    kind, md = "list_item", "  " * level + "- "
                else:
                    kind, md = "text", ""
                b.blocks.append({"ref": b.ref("texts"), "kind": kind, "locators": [loc(n, s["id"], s["box"])],
                                 "markdown": md + t, "text": t, "role_uncertain": False})  # fmt: skip
        for t in slide["notes"]:
            b.blocks.append({"ref": b.ref("texts"), "kind": "notes", "locators": [loc(n)], "markdown": t,
                             "text": t, "role_uncertain": False})  # fmt: skip
    return b.content(deck_bytes)


# --- checks -------------------------------------------------------------------------------


class _Box(BaseModel):
    model_config = ConfigDict(extra="forbid")
    l: float  # noqa: E741
    t: float
    r: float
    b: float
    coord_origin: Literal["TOPLEFT"]
    unit: Literal["pt"]


class PptxLocator(BaseModel):
    """The proposed `{kind: "pptx", slide, shape?, bbox?}` (question 1)."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["pptx"]
    slide: StrictInt = Field(ge=1)
    shape: StrictInt | None = None
    bbox: _Box | None = None


def locators(content):
    for blk in content["blocks"]:
        yield from blk["locators"]
        for nt in blk.get("native_text", []):
            yield from nt["locators"]
    for o in content["omitted"]:
        yield from o.get("locators") or []


def as_is(content) -> str:
    try:
        check_content(content)
        return "pass"
    except ProcessingFailure as exc:
        return f"{exc.reason} {exc.metadata.get('check')}: {exc.metadata.get('detail')}"


def with_proposals(content) -> str:
    """check_content after the proposals: pptx locators checked here, then stood in by a pdf
    locator; HIDDEN_SLIDE by a reason the package lists for a range."""
    try:
        for x in locators(content):
            PptxLocator.model_validate(x)
    except ValidationError as exc:
        return f"pptx locator: {exc.errors()[0]['msg']}"
    c = copy.deepcopy(content)
    stand_in = {"kind": "pdf", "page": 1, "bbox": {"l": 0, "t": 0, "r": 1, "b": 1, "coord_origin": "TOPLEFT", "unit": "pt"}}
    for blk in c["blocks"]:
        blk["locators"] = [stand_in] * len(blk["locators"])
        for nt in blk.get("native_text", []):
            nt["locators"] = [stand_in]
    for o in c["omitted"]:
        if o["reason"] == "HIDDEN_SLIDE":
            o["reason"], o["locators"] = "HTML_COMMENT", [stand_in]
    return as_is(c)


def coverage(content, slides) -> dict:
    """The proposed PPTX COVERAGE, reading the PPTX: every unit of a shown slide is delivered
    with its own text by a block (or a picture's native_text entry) located on that slide and
    shape, or on that slide for notes; every hidden slide is one HIDDEN_SLIDE range."""
    delivered = []
    for blk in content["blocks"]:
        entries = [blk] + blk.get("native_text", [])
        for e in entries:
            for x in e["locators"]:
                key = "notes" if blk["kind"] == "notes" else x.get("shape")
                delivered.append((x["slide"], key, norm(e.get("text", "")) if "text" in e else ""))
                if e is blk and "grid" in blk:  # a native table: each cell is the source's own text
                    delivered += [(x["slide"], key, norm(c["text"])) for c in blk["grid"]["cells"]]
    failures = []
    hidden = {x["slide"] for o in content["omitted"] if o["reason"] == "HIDDEN_SLIDE" for x in o["locators"]}
    for slide in slides:
        if slide["hidden"]:
            if slide["slide"] not in hidden:
                failures.append(f"slide {slide['slide']}: hidden, not omitted")
            continue
        for s, shape, text in units(slide):
            if (s, shape, norm(text)) not in delivered:
                failures.append(f"slide {s} shape {shape}: {text[:30]!r}")
    return {"pass": not failures, "failures": len(failures), "first": failures[:5]}


def slide_coverage(content, slides) -> dict:
    """Path C's COVERAGE, reading only the PPTX's slide list and `show` flags: `pages` is exactly
    the shown slides, each shown slide is the slide of at least one block, no block is on a
    hidden slide, and each hidden slide is one HIDDEN_SLIDE range. It says nothing about text."""
    shown = {s["slide"] for s in slides if not s["hidden"]}
    hidden = {s["slide"] for s in slides if s["hidden"]}
    located = {x["slide"] for b in content["blocks"] for x in b["locators"]}
    omitted = [x["slide"] for o in content["omitted"] if o["reason"] == "HIDDEN_SLIDE" for x in o["locators"]]
    failures = []
    if {p["page"] for p in content["pages"]} != shown:
        failures.append(f"pages {sorted(p['page'] for p in content['pages'])}, shown slides {sorted(shown)}")
    failures += [f"slide {n}: no block" for n in sorted(shown - located)]
    failures += [f"slide {n}: a block on a hidden slide" for n in sorted(hidden & located)]
    if sorted(omitted) != sorted(hidden):
        failures.append(f"HIDDEN_SLIDE {sorted(omitted)}, hidden {sorted(hidden)}")
    return {"pass": not failures, "first": failures[:5]}


def reading_numbers(deck, slides) -> dict:
    """The model's reading against the native text, per unit of each shown slide (R's input)."""
    shown = [s for s in slides if not s["hidden"]]
    tally = {"exact": 0, "only_in_a_description": 0, "misread": 0, "missing": 0}
    misses = []
    for page, slide in enumerate(shown, 1):
        regions = [r for r in vlm(deck, page) if r["label"] not in FURNITURE]
        texts = [norm(r["text"]) for r in regions] + [norm(c) for r in regions for row in r["table"] for c in row]
        texts += [norm(t) for r in regions for t in re.split(r"[\n•]", r["text"])]
        desc = " ".join(r["description"] for r in regions)
        for _, shape, text in units(slide):
            if not text:
                continue  # a picture or chart: located by a region, not compared
            t = norm(text)
            if t in texts:
                tally["exact"] += 1
            elif t in desc:
                tally["only_in_a_description"] += 1
            elif any(difflib.SequenceMatcher(None, t, x).ratio() > 0.6 for x in texts):
                tally["misread"] += 1
                misses.append(f"p{page} misread {t[:30]!r}")
            else:
                tally["missing"] += 1
                misses.append(f"p{page} {'note' if shape == 'notes' else 'missing'} {t[:30]!r}")
    return tally | {"details": misses}


def q22(content) -> dict:
    """T1's Q22: is 'stop' a ban on every retry? Needs the flow's branches and slide 2's note."""
    note = any(b["kind"] == "notes" and "不表示處理階段的重試政策" in b["text"] for b in content["blocks"])
    flow = any("通過" in json.dumps(e["content"], ensure_ascii=False) and "停止並通知" in json.dumps(e["content"], ensure_ascii=False)
               for e in content["enrichments"])  # fmt: skip
    return {"branches": flow, "note": note, "answerable": flow and note}


# --- main ---------------------------------------------------------------------------------


def main():
    manifest = json.loads((HERE / "manifest.json").read_text())
    summary = {}
    for deck, digest in manifest["decks"].items():
        data = (HERE / "decks" / f"{deck}.pptx").read_bytes()
        assert sha(data) == digest, f"{deck}: fixture changed"
        slides = native(HERE / "decks" / f"{deck}.pptx")
        native_dump = [{**s, "shapes": [{k: v for k, v in x.items() if k != "blob"} for x in s["shapes"]]} for s in slides]
        (OUT / f"{deck}.native.json").write_text(json.dumps(native_dump, ensure_ascii=False, indent=1) + "\n")
        row = {
            "slides": len(slides),
            "hidden": [s["slide"] for s in slides if s["hidden"]],
            "pages": len([s for s in slides if not s["hidden"]]),
            "notes": sum(len(s["notes"]) for s in slides if not s["hidden"]),
            "units": sum(len(units(s)) for s in slides if not s["hidden"]),
            "reading": reading_numbers(deck, slides),
        }
        path_c = partial(candidate_r, flags=True)
        for name, build in (("R", candidate_r), ("C", path_c), ("N", candidate_n)):
            content = build(deck, slides, data)
            (OUT / f"{deck}.{name}.json").write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n")
            row[name] = {"blocks": len(content["blocks"]), "check_content": as_is(content),
                         "with_proposals": with_proposals(content), "coverage": coverage(content, slides),
                         "slide_coverage": slide_coverage(content, slides)}  # fmt: skip
            if deck == "t1-flow-zh":
                row[name]["q22"] = q22(content)
            hidden = {s["slide"] for s in slides if s["hidden"]}
            row[name]["blocks_on_a_hidden_slide"] = sum(any(x["slide"] in hidden for x in b["locators"]) for b in content["blocks"])
            if name == "N" and row["notes"]:  # negative control (V03): the same candidate without its notes
                short = dict(content, blocks=[b for b in content["blocks"] if b["kind"] != "notes"])
                row["N_without_notes"] = coverage(short, slides)
        if deck == "t1-flow-zh":  # question 2's three shapes over the rendering-only path
            for shape, content in (("a", candidate_r(deck, slides, data, "a")), ("b", candidate_r(deck, slides, data, "b")),
                                   ("c", candidate_c(deck, slides, data))):  # fmt: skip
                (OUT / f"{deck}.R-{shape}.json").write_text(json.dumps(content, ensure_ascii=False, indent=1) + "\n")
                body = "\n\n".join(b["markdown"] for b in content["blocks"])
                row[f"q2_{shape}"] = {"with_proposals": with_proposals(content), "body_markdown_chars": len(body),
                                      "blocks": len(content["blocks"]), "enrichments": len(content["enrichments"])}  # fmt: skip
        summary[deck] = row
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
