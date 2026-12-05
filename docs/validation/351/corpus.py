"""#351's Markdown corpus: fetch the public documents, scan every document package, check that each
image target resolves, and write the manifest and the statistics table.

    .venv/bin/python docs/validation/351/corpus.py fetch   # public documents into ~/kp-data (new dirs)
    .venv/bin/python docs/validation/351/corpus.py         # rewrite manifest.json and stats.md
    .venv/bin/python docs/validation/351/corpus.py check   # fail if a target misses or a file is stale

A package is what the platform would receive: one `main` file and its attachments, at paths relative
to the package root. `sources.json` names each document; the figure type of each image is a
provisional label (#351's gold replaces it).
"""

import hashlib
import json
import math
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from urllib.parse import unquote

from markdown_it import MarkdownIt
from PIL import Image

HERE = Path(__file__).parent
UA = "Mozilla/5.0 (compatible; corpus-fetch/1.0)"
MD = MarkdownIt("commonmark").enable("table")  # markdown@1's parser rules (design §2), minus front matter
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
COMMENT = re.compile(r"<!--.*?-->", re.S)
HTML_IMG = re.compile(r"<img(?=[\s/>])", re.I)
HTML_IMG_SRC = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']*)[\"']", re.I)
HTML_TABLE = re.compile(r"<table(?=[\s>])", re.I)
FOOTNOTE = re.compile(r"\[\^[^\]\s]+\]")
MATH = re.compile(r"\$\$(.+?)\$\$", re.S)
FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n.*?^---[ \t]*$", re.S | re.M)
READ_FORMATS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

# the ticket's edge constructs, in its order
EDGES = {
    "html_block": "HTML 區塊",
    "html_img": "HTML <img>",
    "footnote": "footnote",
    "front_matter": "front matter",
    "svg_attachment": "SVG 附件",
    "external_image": "外部圖片",
    "image_used_twice": "同一張圖用兩次",
    "table_as_image": "貼成圖片的表格",
    "image_in_table_cell": "表格儲存格裡的圖片",
    "image_in_heading": "標題裡的圖片",
    "link_wrapping_image": "包著圖片的連結",
    "math_with_emphasis_chars": "含 * 或 _ 的 $$ 數學式",
    "multi_paragraph_blockquote": "兩段以上的 block quote",
}


def is_url(target: str) -> bool:
    return bool(SCHEME.match(target)) or target.startswith("//")


def resolve(target: str, main: str) -> str | None:
    """The attachment path a non-URL target names (content spec §3.2 `source_target`), or None
    where the request would fail ATTACHMENT_MISSING before any lookup (empty, undecodable, climbs
    above the root)."""
    try:
        decoded = unquote(target, errors="strict")
    except UnicodeDecodeError:
        return None
    if not decoded:
        return None
    parts = [] if decoded.startswith("/") else main.split("/")[:-1]
    for seg in decoded.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def scan(text: str) -> dict:
    """What a main file holds: its image targets with where each stands, and its construct counts."""
    front = FRONT_MATTER.match(text)
    body = text[front.end() :] if front else text
    images, html = [], []
    counts = Counter(dict.fromkeys(("pipe_tables", "html_blocks", "html_tables", "html_images"), 0))
    lines = body.splitlines(keepends=True)
    in_heading = in_table = False
    quotes: list[list[int]] = []  # per open block quote: [its level, its direct paragraphs]
    multi_quote = False
    for tok in MD.parse(body):
        if tok.type == "heading_open":
            in_heading = True
        elif tok.type == "heading_close":
            in_heading = False
        elif tok.type == "table_open":
            in_table = True
            counts["pipe_tables"] += 1
        elif tok.type == "table_close":
            in_table = False
        elif tok.type == "blockquote_open":
            quotes.append([tok.level, 0])
        elif tok.type == "blockquote_close":
            multi_quote |= quotes.pop()[1] >= 2
        elif tok.type == "paragraph_open" and quotes and tok.level == quotes[-1][0] + 1:
            quotes[-1][1] += 1
        elif tok.type in ("fence", "code_block"):  # code is no footnote or formula
            lines[tok.map[0] : tok.map[1]] = ["\n"] * (tok.map[1] - tok.map[0])
        elif tok.type == "html_block":
            html.append(tok.content)
            if COMMENT.sub("", tok.content).strip():
                counts["html_blocks"] += 1
        elif tok.type == "inline":
            links = 0
            for child in tok.children or []:
                if child.type == "link_open":
                    links += 1
                elif child.type == "link_close":
                    links -= 1
                elif child.type == "image":
                    images.append(
                        {"target": child.attrs["src"], "in_heading": in_heading,
                         "in_table": in_table, "in_link": links > 0}  # fmt: skip
                    )
                elif child.type == "html_inline":
                    html.append(child.content)
    prose = "".join(lines)
    raw_html = COMMENT.sub("", "\n".join(html))
    counts["html_tables"] = len(HTML_TABLE.findall(raw_html))
    counts["html_images"] = len(HTML_IMG.findall(raw_html))
    return {
        "front_matter": front is not None,
        "footnote": bool(FOOTNOTE.search(prose)),
        "math_with_emphasis_chars": any(re.search(r"[*_]", m) for m in MATH.findall(prose)),
        "multi_paragraph_blockquote": multi_quote,
        "images": images,
        "html_image_targets": HTML_IMG_SRC.findall(raw_html),
        "counts": dict(counts),
    }


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def package(doc: dict) -> dict:
    """One document's manifest entry; `missing` lists the targets that resolve to no file."""
    root = HERE / Path(doc["root"]).expanduser()
    found = scan((root / doc["main"]).read_text(encoding="utf-8-sig"))
    files = {p.relative_to(root).as_posix(): p for p in sorted(root.rglob("*"))
             if p.is_file() and not p.name.startswith(".")}  # fmt: skip
    labels = doc.get("image_labels", {})
    uses, missing, remote = Counter(), [], 0
    edges = {k for k in ("front_matter", "footnote", "math_with_emphasis_chars", "multi_paragraph_blockquote") if found[k]}
    for img in found["images"]:
        if is_url(img["target"]):
            remote += 1
            continue
        path = resolve(img["target"], doc["main"])
        if path not in files:
            missing.append(img["target"])
            continue
        uses[path] += 1
        edges |= {e for e, on in (("image_in_heading", img["in_heading"]), ("image_in_table_cell", img["in_table"]),
                                  ("link_wrapping_image", img["in_link"])) if on}  # fmt: skip
    for target in found["html_image_targets"]:
        if not is_url(target) and resolve(target, doc["main"]) not in files:
            missing.append(target)
    images = []
    for path, n in sorted(uses.items()):
        label = labels.get(path)
        if label is None:
            missing.append(f"(no label) {path}")
            label = {}
        images.append({"path": path, "sha256": sha256(files[path]), "uses": n,
                       "read_format": path.lower().endswith(READ_FORMATS), **label})  # fmt: skip
    c = found["counts"]
    by_sha = Counter()
    for i in images:
        by_sha[i["sha256"]] += i["uses"]
    edges |= {e for e, on in (
        ("html_block", c["html_blocks"] > 0), ("html_img", c["html_images"] > 0),
        ("svg_attachment", any(p.lower().endswith(".svg") for p in uses)), ("external_image", remote > 0),
        ("image_used_twice", max(by_sha.values(), default=0) > 1),
        ("table_as_image", any(i.get("figure_type") == "table" for i in images)),
    ) if on}  # fmt: skip
    return {
        **{k: doc[k] for k in ("id", "origin", "language", "title", "licence", "source")},
        "main": doc["main"],
        "files": [{"path": p, "sha256": sha256(f), "bytes": f.stat().st_size} for p, f in files.items()],
        "constructs": {**c, "image_uses": sum(uses.values()), "remote_images": remote},
        "edges": [e for e in EDGES if e in edges],
        "images": images,
        "missing": missing,
    }


def stats(docs: list[dict]) -> str:
    distinct: dict[str, dict] = {}
    for d in docs:
        for i in d["images"]:
            distinct.setdefault(i["sha256"], i)
    total = Counter()
    for d in docs:
        total.update(d["constructs"])
    types = Counter(i.get("figure_type", "?") for i in distinct.values())
    tables = total["pipe_tables"] + total["html_tables"]
    all_imgs = total["image_uses"] + total["remote_images"] + total["html_images"]
    origins = Counter(d["origin"] for d in docs)
    pct = lambda a, b: f"{a} / {b} = {100 * a / b:.1f} %" if b else f"{a} / 0"  # noqa: E731
    out = [
        "# #351 corpus statistics",
        "",
        "Written by `corpus.py` from `manifest.json`; do not edit by hand. `figure_type` is the",
        "label in `sources.json` and `selfmade-labels.json`, equal to the gold since #391's relabel.",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Documents | {len(docs)} ({', '.join(f'{o} {n}' for o, n in sorted(origins.items()))}) |",
        f"| Distinct images (attachments a Markdown image uses, by sha256) | {len(distinct)} |",
        f"| … with text | {sum(1 for i in distinct.values() if i.get('has_text'))} |",
        f"| … in a format `markdown@1` does not read (SVG) | {sum(1 for i in distinct.values() if not i['read_format'])} |",
        f"| Markdown image uses (attachments) | {total['image_uses']} |",
        f"| Remote images (not captured) | {total['remote_images']} |",
        f"| HTML `<img>` | {total['html_images']} |",
        *[f"| `figure_type` {t} | {n} |" for t, n in sorted(types.items())],
        f"| Charts with plotted values on file | {sum(1 for i in distinct.values() if i.get('chart_values'))} |",
        f"| HTML tables / all tables | {pct(total['html_tables'], tables)} |",
        f"| HTML images / all images (image occurrences: Markdown uses, remote and HTML `<img>`) | {pct(total['html_images'], all_imgs)} |",
        "",
        "## Per document",
        "",
        "| Document | Origin | Language | Pipe tables | HTML tables | Image uses | Distinct images | HTML `<img>` | Remote |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for d in docs:
        c = d["constructs"]
        out.append(f"| {d['id']} | {d['origin']} | {d['language']} | {c['pipe_tables']} | {c['html_tables']} | "
                   f"{c['image_uses']} | {len(d['images'])} | {c['html_images']} | {c['remote_images']} |")  # fmt: skip
    out += ["", "## Edge constructs", "", "| Construct | Documents |", "|---|---|"]
    for e, name in EDGES.items():
        out.append(f"| {name} (`{e}`) | {', '.join(d['id'] for d in docs if e in d['edges']) or '**none**'} |")
    return "\n".join(out) + "\n"


def visual_tokens(width: int, height: int) -> int:
    """Image input tokens on a high-resolution Claude model: 28-px patches, the image first scaled
    to a 2,576-px long edge and 4,784 patches at most (docs: build-with-claude/vision)."""
    scale = min(1.0, 2576 / max(width, height), math.sqrt(4784 / (math.ceil(width / 28) * math.ceil(height / 28))))
    w, h = max(1, int(width * scale)), max(1, int(height * scale))
    return min(4784, math.ceil(w / 28) * math.ceil(h / 28))  # rounding can overshoot the cap by a patch row


def gold_items(docs: list[dict], sources: list[dict]) -> list[dict]:
    """One item per distinct image in a format markdown@1 reads, for the gold labelling to pack:
    `has_text` is left for the labeller."""
    roots = {d["id"]: d["root"] for d in sources}
    items, seen = [], set()
    for d in docs:
        for i in d["images"]:
            if i["sha256"] in seen or not i["read_format"]:
                continue
            seen.add(i["sha256"])
            with Image.open(HERE / Path(roots[d["id"]]).expanduser() / i["path"]) as im:
                width, height = im.size
            items.append({"doc": d["id"], "root": roots[d["id"]], "path": i["path"], "sha256": i["sha256"],
                          "width": width, "height": height, "visual_tokens": visual_tokens(width, height),
                          "has_text": None, "chart_values": i.get("chart_values")})  # fmt: skip
    return items


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - fixed https hosts from sources.json
        return r.read()


def fetch(doc: dict) -> None:
    """Download a public document and the attachments its image targets name, at their package
    paths, into a new empty directory. A leading-`/` target is read from the repository's
    `site_root` (a static-site folder) but kept at its request-root path."""
    root = HERE / Path(doc["root"]).expanduser()
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"{root} is not empty: delete it to fetch again")
    raw = f"https://raw.githubusercontent.com/{doc['repo']}/{doc['commit']}/"
    base = doc["main_repo_path"].removesuffix(doc["main"])
    text = get(raw + doc["main_repo_path"])
    out = {doc["main"]: text}
    found = scan(text.decode("utf-8-sig"))
    for target in [i["target"] for i in found["images"]] + found["html_image_targets"]:
        path = None if is_url(target) else resolve(target, doc["main"])
        if path is None or path in out:
            continue
        repo_path = f"{doc['site_root']}/{path}" if target.startswith("/") and doc.get("site_root") else base + path
        try:
            out[path] = get(raw + repo_path)
        except OSError as e:
            raise SystemExit(f"{doc['id']}: {target}: {e}; nothing written") from e
    for path, data in out.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(data)


def main(argv: list[str]) -> int:
    sources = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))["documents"]
    if argv[1:] == ["fetch"]:
        for doc in sources:
            if doc["origin"] == "public":
                fetch(doc)
        return 0
    made = json.loads((HERE / "selfmade-labels.json").read_text(encoding="utf-8"))  # written by make_images.py
    docs = [package({**d, "image_labels": d.get("image_labels", {}) | made.get(d["id"], {})}) for d in sources]
    manifest = json.dumps({"documents": docs}, ensure_ascii=False, indent=1) + "\n"
    table = stats(docs)
    items = json.dumps(gold_items(docs, sources), ensure_ascii=False, indent=1) + "\n"
    bad = [f"{d['id']}: {m}" for d in docs for m in d["missing"]]
    if argv[1:] == ["check"]:
        stale = [n for n, body in (("manifest.json", manifest), ("stats.md", table), ("gold-items.json", items))
                 if not (HERE / n).exists() or (HERE / n).read_text(encoding="utf-8") != body]  # fmt: skip
        bad += [f"{n} is stale: rerun corpus.py" for n in stale]
    else:
        (HERE / "manifest.json").write_text(manifest, encoding="utf-8")
        (HERE / "stats.md").write_text(table, encoding="utf-8")
        (HERE / "gold-items.json").write_text(items, encoding="utf-8")
    print("\n".join(bad) or "every image target resolves; every image has a label")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
