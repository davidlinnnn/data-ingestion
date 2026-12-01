"""#82: the table inventory, the judges' material and the judge packs.

    .venv/bin/python docs/validation/82/prepare.py inventory CONTENT ARCHIVE OUT
    .venv/bin/python docs/validation/82/prepare.py freeze OUT
    .venv/bin/python docs/validation/82/prepare.py pack OUT ROUND [ID...]

`inventory` reads the content objects that `docs/validation/81/map_corpus.py` built from #233's
run (CONTENT/<paper>.json) and the corpus PDFs and #84's E0 verdicts under ARCHIVE (the
research archive, outside git). It writes `inventory.json` here: per table the id, page, box,
form, status, the hashes of what a judge sees, the mechanical number check, whether the block's
`markdown` carries the grid's cell texts, and the controls; plus the buckets of criteria §1. No
third-party text goes into it. Under OUT (outside git) it writes per table the page image with
the box marked, a zoomed crop, the text layer of the region and the delivered table, and per
paper the body text without tables, for the key comparisons.

`pack` writes OUT/packs/<ROUND>-NN.md for the judges, after OUT/keycomp.json exists (the frozen
key comparisons, criteria §5). ROUND `first` packs every judged table; `second` packs the ids
given. Before writing, it checks that every table is in exactly one pack and that every image a
pack names has the hash `inventory.json` records, and refuses otherwise.
"""

import hashlib
import html.parser
import json
import re
import sys
from collections import Counter
from itertools import pairwise
from pathlib import Path

import pypdfium2 as pdfium
from PIL import ImageDraw

HERE = Path(__file__).resolve().parent
INVENTORY = HERE / "inventory.json"  # #298 points it at its own run's inventory
CORPUS = "data-ingestion-wip-2026-10-21/untracked/docs/fixtures/agent-self-evolution-pilot-2026-10-11"
W3 = "data-ingestion-wip-2026-10-21/untracked/docs/research"
TABLE_GOLD = f"{W3}/pdf-core-w3b-2026-10-20"
LABELS_153 = "data-ingestion-153-untracked/docs/research/d3-quality-check-2026-11-02/labels.jsonl"
MARGIN = 36  # points of context around the box in the crop and the text layer (criteria §6)
PAGE_SCALE, CROP_SCALE = 1.5, 3.0
PACK_WEIGHT = 360  # grid cells per first-round pack, about 14 packs
SECOND_SEED, SECOND_FAILS = "82-second-judge", 15  # criteria §6: the sample of fails judged twice
# Read on the page images before the freeze (2026-12-01). A rerun that flags anything else stops.
Q15_TABLES = {"P06 Table 13": ["P06-T19", "P06-T20", "P06-T21"]}  # "(continued)", pages 27-29
NOT_CONTINUATIONS = {"P05-T10": "a case-study box", "P05-T11": "a case-study box",
                     "P20-T05": "its own table", "P20-T06": "its own table (Table 4, own header)"}
# P01 has no caption blocks and P20-T01's caption block is its running header: tied by hand.
TABLE_LABELS = {("P01", "Table 1"): "P01-T00", ("P01", "Table 2"): "P01-T01",
                ("P20", "Table 1"): "P20-T01"}
# #84's hand-checked E0 verdicts: q13-summary.md's 本輪人審 (reviewed this round) FAILs, audited PASSes.
E0_BY_HAND = {f"P-{p}:html-semantic-table:{t}" for p, t in (
    ("01-2608.27454v1", "S4.T1"), ("11-2508.19828v5", "S4.T2"), ("13-2601.01885v3", "S4.T4"),
    ("13-2601.01885v3", "A4.T6"), ("05-2602.08234v2", "S4.T3"), ("13-2601.01885v3", "A4.T7"),
    ("15-2610.05923v1", "A1.T5"), ("15-2610.05923v1", "A6.T14"), ("19-2511.10395v1", "S7.T2"),
    ("19-2511.10395v1", "S7.T3"))}  # fmt: skip
CAPTION_PAGES = {  # pages with more "Table N" lines than table blocks: no data table is missing
    ("8", 7): "a body sentence starts with 'Table 1.'", ("8", 8): "a body sentence starts with 'Table 3.'",
    ("14", 15): "Tables 3-6 are prompt boxes", ("14", 16): "Table 7 is a prompt box; Table 8 is delivered",
    ("17", 7): "'Table 4.2 reports' is a body sentence",
    ("18", 13): "Table 6 is a prompt box", ("18", 14): "Tables 7-8 are prompt boxes",
    ("18", 17): "Tables 12-16 are question boxes; Table 11 is delivered",
    ("18", 18): "Tables 17-20 are question boxes",
}
CAPTION = re.compile(r"^\s*Table\s*([A-Z]?\d+)\s*[:.]")
NUMBER = re.compile(r"\d+(?:\.\d+)?")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def table_id(paper: str, ref: str) -> str:
    return f"P{int(paper):02d}-T{int(ref.rsplit('/', 1)[1]):02d}"


def topleft(bbox: dict, height: float) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) in points from the page's top-left corner."""
    if bbox["coord_origin"] == "TOPLEFT":
        return bbox["l"], bbox["t"], bbox["r"], bbox["b"]
    return bbox["l"], height - bbox["t"], bbox["r"], height - bbox["b"]


def numbers(text: str) -> Counter:
    return Counter(NUMBER.findall(re.sub(r"(?<=\d),(?=\d{3})", "", text)))


class Cells(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.cells: list[str] = []
        self.open = False

    def handle_starttag(self, tag, attrs):
        if tag in ("td", "th"):
            self.open, self.cells = True, [*self.cells, ""]

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self.open = False

    def handle_data(self, data):
        if self.open:
            self.cells[-1] += data


def markdown_cells(markdown: str) -> Counter:
    """The non-empty cell texts of a block's markdown: docling's HTML or a Markdown table."""
    if markdown.startswith("<table"):
        parser = Cells()
        parser.feed(markdown)
        cells = parser.cells
    else:
        rows = [line for line in markdown.splitlines() if line.strip().startswith("|")]
        rows = [r for r in rows if not re.fullmatch(r"[|\s:-]+", r)]
        cells = [c for r in rows for c in re.split(r"(?<!\\)\|", r.strip())[1:-1]]
    return Counter(" ".join(c.replace("\\|", "|").split()) for c in cells if c.strip())


def text_layer(page, box: tuple[float, float, float, float], height: float) -> list[dict]:
    """The characters whose centre is in box (top-left points), as lines of chunks: runs of
    characters with no gap wider than about half a character's height."""
    textpage = page.get_textpage()
    chars = []
    for i in range(textpage.count_chars()):
        ch = textpage.get_text_range(i, 1)
        if not ch.strip():
            continue
        # Loose boxes span the font's ascent and descent, so a line's characters share a centre.
        l, b, r, t = textpage.get_charbox(i, loose=True)
        x, y = (l + r) / 2, height - (b + t) / 2
        if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
            chars.append((y, l, r, max(t - b, 1.0), ch))
    lines: list[list] = []
    for c in sorted(chars):
        if lines and abs(c[0] - lines[-1][0][0]) < 0.5 * c[3]:
            lines[-1].append(c)
        else:
            lines.append([c])
    out = []
    for line in lines:
        line.sort(key=lambda c: c[1])
        chunks: list[list] = []
        for c in line:
            if chunks and c[1] - chunks[-1][-1][2] < 0.5 * c[3]:
                chunks[-1].append(c)
            else:
                chunks.append([c])
        out.append({"y": round(line[0][0], 1),
                    "chunks": [{"x": round(ch[0][1], 1), "text": spaced(ch)} for ch in chunks]})
    return out


def spaced(chunk: list) -> str:
    """A chunk's characters, with a space where the gap is a word gap (U+FFFE: pdfium's hyphen)."""
    text = chunk[0][4]
    for prev, c in pairwise(chunk):
        text += (" " if c[1] - prev[2] > 0.12 * c[3] else "") + c[4]
    return text.replace("\ufffe", "-")


def render(page, box, height, width, out: Path, name: str) -> dict:
    """The page with the box marked, and a crop with MARGIN points around it; their hashes."""
    hashes = {}
    for kind, scale, area in (("page", PAGE_SCALE, (0, 0, width, height)),
                              ("crop", CROP_SCALE, (max(box[0] - MARGIN, 0), max(box[1] - MARGIN, 0),
                                                    min(box[2] + MARGIN, width), min(box[3] + MARGIN, height)))):  # fmt: skip
        image = page.render(scale=scale).to_pil()
        ImageDraw.Draw(image).rectangle([v * scale for v in box], outline=(220, 0, 0), width=3)
        image = image.crop(tuple(round(v * scale) for v in area))
        path = out / f"{name}-{kind}.png"
        image.save(path)
        hashes[kind] = sha(path.read_bytes())
    return hashes


def e0_controls(archive: Path, tables: list[dict]) -> dict[str, dict]:
    """#84's decided E0 verdicts (criteria §6), matched to our tables by page and box, with #153's
    cell-position label of the same table."""
    labels_153 = {r["id"].removeprefix("table/E0/"): r["label"]
                  for r in map(json.loads, (archive / LABELS_153).read_text().splitlines())
                  if r["category"] == "table"}  # fmt: skip
    final = json.loads((archive / TABLE_GOLD / "cell-matching-confirm/per-table-final.json").read_text())
    decided = {r["id"]: r for r in final if r["variant"] == "E0" and r["channel"] == "RAW"
               and r["verdict"] in ("PASS", "FAIL")}  # fmt: skip
    semantic = json.loads((archive / TABLE_GOLD / "table/results/E0-v4.json").read_text())
    out = {}
    for table in semantic["semantic_tables"]:
        if table["id"] not in decided or len(table["native_tables"]) != 1 or \
                not table["job_id"].startswith("P-"):  # F-…: #84's papers outside this corpus
            continue
        paper = str(int(table["job_id"].split("-")[1]))
        prov = table["native_tables"][0]["prov"][0]
        (al, ab, ar, at) = (prov["bbox"]["l"], prov["bbox"]["b"], prov["bbox"]["r"], prov["bbox"]["t"])
        best, overlap = None, 0.0
        for t in tables:
            if t["paper"] != paper or t["page"] != prov["page_no"]:
                continue
            bl, bb, br, bt = (t["bbox"][k] for k in ("l", "b", "r", "t"))
            inter = max(min(ar, br) - max(al, bl), 0) * max(min(at, bt) - max(ab, bb), 0)
            union = (ar - al) * (at - ab) + (br - bl) * (bt - bb) - inter
            if union and inter / union > overlap:
                best, overlap = t, inter / union
        assert best and overlap >= 0.5, (table["id"], overlap)
        row = decided[table["id"]]
        out[best["id"]] = {"source": "#84 E0", "verdict": row["verdict"].lower(), "q13": row["Q13"],
                           "by_hand": table["id"] in E0_BY_HAND, "overlap": round(overlap, 3),
                           "153": labels_153[table["id"]]}  # fmt: skip
    return out


def inventory(content_dir: Path, archive: Path, out: Path) -> None:
    corpus = archive / CORPUS
    papers = {str(p["index"]): p for p in json.loads((corpus / "manifest.json").read_text())["papers"]}
    (out / "tables").mkdir(parents=True, exist_ok=True)
    (out / "body").mkdir(exist_ok=True)
    tables, undelivered = [], []
    for paper in sorted(papers, key=int):
        content = json.loads((content_dir / f"{paper}.json").read_text())
        pdf_bytes = (corpus / papers[paper]["file"]).read_bytes()
        assert sha(pdf_bytes) == papers[paper]["sha256"] == content["source_files"][0]["sha256"], paper
        pdf = pdfium.PdfDocument(pdf_bytes)
        items = {e["target_refs"][0]: e for e in content["enrichments"]
                 if e["method_ref"]["id"] == "table-status"}  # fmt: skip
        blocks = content["blocks"]
        body = []
        per_page = Counter()
        for i, block in enumerate(blocks):
            if not block["ref"].startswith("#/tables/"):
                body.append(block["markdown"])
                continue
            tid = table_id(paper, block["ref"])
            item = items[block["ref"]]
            (loc,) = block["locators"]
            page = pdf[loc["page"] - 1]
            width, height = page.get_size()
            box = topleft(loc["bbox"], height)
            after = blocks[i + 1] if i + 1 < len(blocks) else None
            before = blocks[i - 1] if i else None
            caption = next((b["text"] for b in (after, before) if b and b["kind"] == "caption"), "")
            body.append(f"[TABLE {tid}; caption: {caption or 'none'}]")
            grid_texts = Counter(" ".join(c["text"].split()) for c in item["content"]["grid"]["cells"]
                                 if c["text"].strip())  # fmt: skip
            md_texts = markdown_cells(block["markdown"])
            exact = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
            source_numbers = numbers(" ".join(ch["text"] for line in text_layer(page, exact, height)
                                              for ch in line["chunks"]))  # fmt: skip
            delivered_numbers = numbers(" ".join(grid_texts.elements()))
            wide = (box[0] - MARGIN, box[1] - MARGIN, box[2] + MARGIN, box[3] + MARGIN)
            material = {"id": tid, "page": loc["page"], "caption": caption,
                        "markdown": block["markdown"], "text_layer": text_layer(page, wide, height)}  # fmt: skip
            (out / "tables" / f"{tid}.json").write_text(json.dumps(material, ensure_ascii=False, indent=1))
            images = render(page, box, height, width, out / "tables", tid)
            per_page[loc["page"]] += 1
            tables.append({
                "id": tid, "paper": paper, "ref": block["ref"], "kind": block["kind"],
                "page": loc["page"], "bbox": loc["bbox"],
                "form": "html" if block["markdown"].startswith("<table") else "markdown",
                "grid_cells": len(item["content"]["grid"]["cells"]),
                "status": item["status"], "status_reason": item["status_reason"],
                "d3_p": item["signals"].get("d3", {}).get("p"),
                "markdown_sha256": sha(block["markdown"].encode()),
                "material_sha256": sha((out / "tables" / f"{tid}.json").read_bytes()),
                "images": images,
                "markdown_matches_grid": md_texts == grid_texts,
                "numbers": {"source": sum(source_numbers.values()),
                            "delivered": sum(delivered_numbers.values()),
                            "missing": sum((source_numbers - delivered_numbers).values()),
                            "extra": sum((delivered_numbers - source_numbers).values())},
                "near_page_bottom": box[3] > 0.85 * height, "near_page_top": box[1] < 0.15 * height,
            })  # fmt: skip
        (out / "body" / f"P{int(paper):02d}.md").write_text("\n\n".join(body))
        for number, page in enumerate(pdf, start=1):
            width, height = page.get_size()
            # A line can hold both columns of a two-column page: test from every chunk.
            labels = [line for line in text_layer(page, (0, 0, width, height), height)
                      if any(CAPTION.match(" ".join(c["text"] for c in line["chunks"][j:]))
                             for j in range(len(line["chunks"])))]  # fmt: skip
            if len(labels) > per_page[number]:
                undelivered.append({"paper": paper, "page": number, "captions": len(labels),
                                    "tables": per_page[number]})  # fmt: skip
    for t, nxt in pairwise(tables):
        if t["paper"] == nxt["paper"] and nxt["page"] == t["page"] + 1 and t["near_page_bottom"] \
                and nxt["near_page_top"]:  # fmt: skip
            t["continuation_candidate"] = nxt["continuation_candidate"] = True
    q15 = {i for ids in Q15_TABLES.values() for i in ids}
    flagged = {t["id"] for t in tables if t.get("continuation_candidate")}
    assert flagged <= q15 | set(NOT_CONTINUATIONS), flagged - q15 - set(NOT_CONTINUATIONS)
    for page in undelivered:
        page["disposition"] = CAPTION_PAGES[(page["paper"], page["page"])]  # KeyError: read it
    controls = e0_controls(archive, tables)
    assert sum(c["by_hand"] for c in controls.values()) == len(E0_BY_HAND), "an E0 id did not match"
    assert Counter(c["verdict"] for c in controls.values()) == {"pass": 6, "fail": 9}, "E0 is 6 + 9"
    for t in tables:
        if t["paper"] in ("1", "8"):
            controls.setdefault(t["id"], {}).update({"161": "wrong"})
    assert sum(c.get("161") == "wrong" for c in controls.values()) == 11, "#161 read 11 tables"
    judged = [t for t in tables if t["kind"] != "document_index"]
    INVENTORY.write_text(json.dumps({
        "source": "#233 run1 mapped by docs/validation/81/map_corpus.py (canonical-mapping@1)",
        "tables": tables, "controls": controls,
        "buckets": {"document_index": [t["id"] for t in tables if t["kind"] == "document_index"],
                    "undelivered": [], "caption_pages_read": undelivered,
                    "q15_logical_tables": Q15_TABLES},
        "second_judge": {"all_first_pass": True, "fail_sample_seed": SECOND_SEED,
                         "fail_sample_size": SECOND_FAILS},
        "counts": {"tables": len(tables), "judged": len(judged),
                   "status": dict(Counter(t["status"] for t in tables)),
                   "form": dict(Counter(t["form"] for t in tables)),
                   "markdown_matches_grid": sum(t["markdown_matches_grid"] for t in tables),
                   "number_check_clean": sum(t["numbers"]["missing"] == t["numbers"]["extra"] == 0
                                             for t in tables)},
    }, indent=1) + "\n")  # fmt: skip
    print(json.dumps(json.loads(INVENTORY.read_text())["counts"]))


def freeze(out: Path) -> None:
    """Merge OUT/keycomp/PNN.json into OUT/keycomp.json and write keycomp-manifest.json here:
    its hash, and per comparison the id, section, table id and value count (no paper text)."""
    ids = {t["id"] for t in json.loads(INVENTORY.read_text())["tables"]}
    comparisons = []
    for n in range(1, 21):
        paper = json.loads((out / "keycomp" / f"P{n:02d}.json").read_text())
        rows = paper["comparisons"]
        assert paper["paper"] == f"P{n:02d}" and len(rows) <= 5, n
        assert [r["id"] for r in rows] == [f"P{n:02d}-K{k}" for k in range(1, len(rows) + 1)], n
        for r in rows:
            if r["table_id"] is None and (paper["paper"], r["table_label"]) in TABLE_LABELS:
                r["table_id"] = TABLE_LABELS[(paper["paper"], r["table_label"])]
                r["table_id_fixed"] = True
            assert r["section"] in ("abstract", "introduction", "conclusion", "results"), r["id"]
            assert r["table_id"] is None or r["table_id"] in ids, r["id"]
        comparisons += rows
    body = json.dumps({"comparisons": comparisons}, ensure_ascii=False, indent=1).encode()
    (out / "keycomp.json").write_bytes(body)
    (HERE / "keycomp-manifest.json").write_text(json.dumps({
        "comparisons_sha256": sha(body), "count": len(comparisons),
        "comparisons": [{"id": r["id"], "section": r["section"], "table_id": r["table_id"],
                         "table_id_fixed": r.get("table_id_fixed", False),
                         "values": len(r["values"])} for r in comparisons],
    }, indent=1) + "\n")  # fmt: skip
    print(len(comparisons), "comparisons;", sum(r["table_id"] is None for r in comparisons), "on no table block")


def second_fail_sample(fail_ids: list[str]) -> list[str]:
    ranked = sorted(fail_ids, key=lambda i: sha(f"{SECOND_SEED}:{i}".encode()))
    return sorted(ranked[:SECOND_FAILS])


def pack(out: Path, round_: str, ids: list[str]) -> None:
    inv = json.loads(INVENTORY.read_text())
    tables = {t["id"]: t for t in inv["tables"] if t["kind"] != "document_index"}
    keycomp = json.loads((out / "keycomp.json").read_text())
    manifest = json.loads((HERE / "keycomp-manifest.json").read_text())
    assert sha((out / "keycomp.json").read_bytes()) == manifest["comparisons_sha256"], "keycomp changed"
    criteria = (HERE / "criteria.md").read_text()
    rules = criteria[criteria.index("## 1. "):criteria.index("## 6. ")]  # §6 names the controls
    (out / "judge-task.md").write_text((HERE / "judge.md").read_text() + "\n# Criteria §1–§5\n\n" + rules)
    wanted = list(tables) if round_ == "first" else ids
    assert wanted and all(i in tables for i in wanted), "unknown or no ids"
    packs: list[list[str]] = [[]]
    weight = 0
    for tid in wanted:  # inventory order keeps a paper's tables together
        if packs[-1] and weight + tables[tid]["grid_cells"] + 10 > PACK_WEIGHT:
            packs.append([])
            weight = 0
        packs[-1].append(tid)
        weight += tables[tid]["grid_cells"] + 10
    assert sorted(i for p in packs for i in p) == sorted(wanted), "a table is missing or twice"
    for tid in wanted:
        for kind, digest in tables[tid]["images"].items():
            assert sha((out / "tables" / f"{tid}-{kind}.png").read_bytes()) == digest, (tid, kind)
        assert sha((out / "tables" / f"{tid}.json").read_bytes()) == tables[tid]["material_sha256"], tid
    (out / "packs").mkdir(exist_ok=True)
    (out / "verdicts" / round_).mkdir(parents=True, exist_ok=True)
    for n, members in enumerate(packs, start=1):
        lines = [f"# Pack {round_}-{n:02d}: {len(members)} tables (round `{round_}`)", "",
                 f"Instructions and rules: `{out / 'judge-task.md'}`", ""]
        for tid in members:
            material = json.loads((out / "tables" / f"{tid}.json").read_text())
            comparisons = [k for k in keycomp["comparisons"] if k["table_id"] == tid]
            layer = "\n".join(f"y={line['y']}: " + "  ".join(f"[x={c['x']}] {c['text']}" for c in line["chunks"])
                              for line in material["text_layer"])  # fmt: skip
            lines += [f"## {tid} (page {material['page']})", "",
                      f"- Page image, box marked: `{out / 'tables' / f'{tid}-page.png'}`",
                      f"- Zoomed crop, box marked: `{out / 'tables' / f'{tid}-crop.png'}`",
                      f"- Write the verdict to: `{out / 'verdicts' / round_ / f'{tid}.json'}`",
                      f"- Caption block: {material['caption'] or '(none)'}", "",
                      "Delivered table (the block's `markdown`, what a reader gets):", "",
                      "````", material["markdown"], "````", "",
                      "Text layer of the region (digit aid only; the image is the answer):", "",
                      "````", layer, "````", "",
                      "Key comparisons on this table:", "",
                      *([f"- `{k['id']}`: {k['statement']}" for k in comparisons] or ["- none"]), ""]  # fmt: skip
        (out / "packs" / f"{round_}-{n:02d}.md").write_text("\n".join(lines))
    print(f"{len(packs)} packs, {len(wanted)} tables")


if __name__ == "__main__":
    if sys.argv[1] == "inventory":
        inventory(*(Path(a).expanduser() for a in sys.argv[2:5]))
    elif sys.argv[1] == "freeze":
        freeze(Path(sys.argv[2]).expanduser())
    else:
        pack(Path(sys.argv[2]).expanduser(), sys.argv[3], sys.argv[4:])
