"""PROTOTYPE for #311, throwaway: does canonical-content/v1 hold a Markdown document?

Not production code and not imported by anything. Run from the repo root (README.md here):

    uv run --frozen --with "docling-slim[format-markdown,format-html]==2.132.0" \
        --with marko==2.2.5 --with beautifulsoup4==4.15.0 --with mdit-py-plugins==0.7.0 \
        python docs/prototypes/markdown-canonical-content/run.py

Per fixture document it writes to out/:
    <doc>.docling.json          docling's Markdown backend output (DoclingDocument dict)
    <doc>.v1-docling.json       v1's own mapper (canonical_mapping.build) over that output,
                                and what v1's own validate() says about it
    <doc>.candidate.json        the one-off markdown-it mapper's candidate: v1's fields filled,
                                plus the fields Markdown needs (marked PROPOSED in FINDINGS.md)
    <doc>.checks.json           spec §6's checks run over the candidate, each separately
    <doc>.parsers.md            per source block: the line range each parser gives
"""

import asyncio
import hashlib
import json
import re
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

from docling.datamodel.base_models import DocumentStream
from docling.document_converter import DocumentConverter
from markdown_it import MarkdownIt
from mdit_py_plugins.front_matter import front_matter_plugin
from pydantic import ValidationError

from kp_canonicalization.methods import canonical_mapping as v1
from kp_canonicalization.ports.object_store import DictObjectStore
from kp_canonicalization.stages import ProcessingFailure

HERE = Path(__file__).parent
DOCS, OUT = HERE / "docs", HERE / "out"
FIXTURES = ["m1-sop.md", "runbook-en.md", "deploy-zh.md"]
LINES = re.compile(r"\r\n|\r|\n")  # CommonMark line endings, not str.splitlines
UID = "doc_prototype311"
REQUEST = "00000000000000000000000000000311"
PREFIX = f"documents/{UID}/items/"
ITEM = hashlib.sha256(b"prototype-311 attachments").hexdigest()  # a fixed stand-in reuse key
OCR_STUB = {"check.png": "不得略過品質檢查", "routing.png": "舊 build → 新 build"}  # NOT run


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stub_result(doc: str, enrichments: list[dict], pictures: list[dict]) -> dict:
    files = [{"role": "main", "sha256": sha((DOCS / doc).read_bytes()),
              "size": (DOCS / doc).stat().st_size, "media_type": "text/markdown"}]  # fmt: skip
    return {
        "request": {"document_uid": UID, "request_id": REQUEST, "source_revision_id": "srv_311",
                    "adopted_version": "1", "adoption_sequence": 1, "files": files},  # fmt: skip
        "native": {"page_images": [], "picture_images": pictures},
        "profile": {"id": "markdown-prototype@0", "status_rule": "v1", "methods": [],
                    "runtime_identity": {"python": sys.version.split()[0],
                                         "docling_slim": "2.132.0", "build_id": "prototype"}},  # fmt: skip
        "enrichments": enrichments,
        "limitations": [],
    }


def stub_enrichment(item: str, method: str, targets: list[str], content: Any) -> dict:
    return {"item_id": item, "method_ref": {"id": method, "version": 0, "digest": "stub"},
            "scope": "item", "origin": "reconstruction", "target_refs": targets,
            "content": content, "evidence_refs": [], "status": "unverified",
            "status_reason": "", "signals": {}}  # fmt: skip


# --- route 1: docling's Markdown backend through v1's own mapper and validation ------------


def docling(converter: DocumentConverter, name: str, text: str) -> dict:
    stream = DocumentStream(name=name, stream=BytesIO(text.encode()))
    return converter.convert(stream).document.export_to_dict()


async def v1_over_docling(doc: str, document: dict) -> dict:
    """v1 unchanged: build() and validate() exactly as finalize calls them. docling registers no
    picture image (it names no target), so picture_images is empty, as a parse stage would
    have it; each table and picture gets a stub enrichment so only real misfits remain."""
    enrichments = [stub_enrichment(f"t{i}", "table-status", [t["self_ref"]], "")
                   for i, t in enumerate(document.get("tables", []))]  # fmt: skip
    enrichments += [stub_enrichment(f"p{i}", "picture-ocr", [p["self_ref"]], "")
                    for i, p in enumerate(document.get("pictures", []))]  # fmt: skip
    result, store = stub_result(doc, enrichments, []), DictObjectStore()
    try:
        content = await v1.build(result, document, store)
    except ProcessingFailure as exc:
        return {"build": repr(exc)}
    try:
        await v1.validate(content, result, document, store)
        verdict = "passes"
    except ProcessingFailure as exc:
        verdict = f"{exc.metadata.get('check')}: {exc.metadata.get('detail')}"
    return {"validate": verdict, "content": content}


# --- route 2: markdown-it with line ranges, the one-off mapper ------------------------------


def parser() -> MarkdownIt:
    return MarkdownIt("commonmark").enable("table").use(front_matter_plugin)


def inline_runs(token: Any) -> list[dict]:
    """The inline token split into text runs and images, each with its 1-based source lines.
    markdown-it maps blocks only; a line inside a paragraph is its start plus the line breaks
    before it."""
    runs: list[dict] = []
    line = token.map[0] + 1
    text, markdown, first, last = "", "", None, None
    href = None

    def flush() -> None:
        nonlocal text, markdown, first, last
        if text.strip():
            runs.append({"kind": "text", "text": text.strip(), "markdown": markdown.strip(),
                         "lines": (first, last)})  # fmt: skip
        text, markdown, first, last = "", "", None, None

    for child in token.children:
        if child.type in ("softbreak", "hardbreak"):
            line += 1
            text, markdown = text + " ", markdown + " "
            continue
        if child.type == "image":
            flush()
            runs.append({"kind": "image", "src": child.attrs["src"], "alt": child.content,
                         "title": child.attrs.get("title"), "lines": (line, line)})  # fmt: skip
            continue
        piece, mark = {
            "text": (child.content, child.content),
            "code_inline": (child.content, f"`{child.content}`"),
            "link_open": ("", "["),
            "link_close": ("", f"]({href})"),
            "strong_open": ("", "**"), "strong_close": ("", "**"),
            "em_open": ("", "*"), "em_close": ("", "*"),
        }.get(child.type, (child.content, child.content))
        if child.type == "link_open":
            href = child.attrs["href"]
        if piece.strip() or child.type == "link_open":
            first = first or line
            last = line
        text, markdown = text + piece, markdown + mark
    flush()
    return runs


def attachment_ref(src: str) -> str | None:
    """The artifact reference of a fixed attachment, or None for a remote target (source
    content, not a captured dependency). A relative target the package lacks fails: a required
    attachment found missing late fails explicitly (#32 M1)."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", src):
        return None
    path = DOCS / src
    if not path.is_file():
        raise ValueError(f"attachment {src!r} is not in the package: the request fails")
    return f"{ITEM}/attachments/{path.name}"


def candidate(doc: str, src: str) -> tuple[dict, dict]:
    """canonical-content/v1's fields, filled from markdown-it, plus the PROPOSED fields:
    locators {kind: "markdown", line_start, line_end}; parent; list marker and depth in markdown; picture
    alt, title and source_target; a native table grid on the block; omitted with lines."""
    tokens = parser().parse(src)
    counts = {"texts": 0, "tables": 0, "pictures": 0}
    blocks, omitted, stack = [], [], []  # stack: open list items [(ref, depth, marker)]
    lists: list[tuple[bool, int]] = []  # open lists: (ordered, next number)
    pending_item: dict | None = None

    def ref(collection: str) -> str:
        counts[collection] += 1
        return f"#/{collection}/{counts[collection] - 1}"

    def lines(a: int, b: int) -> list[dict]:
        return [{"kind": "markdown", "line_start": a, "line_end": b}]

    def parent() -> str | None:
        return stack[-1][0] if stack else None

    heading_level = None
    for i, t in enumerate(tokens):
        if t.type == "front_matter":
            omitted.append({"ref": None, "reason": "FRONT_MATTER",
                            "locators": lines(t.map[0] + 1, t.map[1])})  # fmt: skip
        elif t.type == "html_block":
            omitted.append({"ref": None, "reason": "HTML_COMMENT",
                            "locators": lines(t.map[0] + 1, t.map[1])})  # fmt: skip
        elif t.type in ("ordered_list_open", "bullet_list_open"):
            lists.append((t.type == "ordered_list_open", int(t.attrs.get("start", 1))))
        elif t.type in ("ordered_list_close", "bullet_list_close"):
            lists.pop()
        elif t.type == "list_item_open":
            ordered, number = lists[-1]
            marker = f"{t.info}." if ordered else "-"
            pending_item = {"depth": len(lists) - 1, "marker": marker}
        elif t.type == "list_item_close":
            stack.pop()
        elif t.type == "heading_open":
            heading_level = int(t.tag[1])
        elif t.type == "inline" and tokens[i - 1].type in ("heading_open", "paragraph_open"):
            runs = inline_runs(t)
            in_quote = any(x.type == "blockquote_open" for x in tokens[:i]) and not any(
                x.type == "blockquote_close" for x in tokens[:i])  # fmt: skip
            for n, run in enumerate(runs):
                if run["kind"] == "image":
                    target = attachment_ref(run["src"])
                    blocks.append({"ref": ref("pictures"), "kind": "picture",
                                   "locators": lines(*run["lines"]), "parent": parent(),
                                   "image": target, "native_text": [],
                                   "alt": run["alt"], "source_target": run["src"],
                                   "markdown": f"![{run['alt']}]({target or run['src']})"})  # fmt: skip
                    if run["title"]:  # native text too (U1): delivered only when the source has it
                        blocks[-1]["title"] = run["title"]
                    continue
                block = {"ref": ref("texts"), "locators": lines(*run["lines"]),
                         "text": run["text"], "role_uncertain": False}  # fmt: skip
                if heading_level:
                    level = heading_level - 1
                    block |= {"kind": "title" if level == 0 else "section_header",
                              "markdown": "#" * heading_level + " " + run["markdown"]}  # fmt: skip
                elif pending_item and n == 0:
                    indent = "   " * pending_item["depth"]
                    block |= {"kind": "list_item",
                              "markdown": f"{indent}{pending_item['marker']} {run['markdown']}"}  # fmt: skip
                else:
                    block |= {"kind": "text",
                              "markdown": ("> " if in_quote else "") + run["markdown"]}  # fmt: skip
                block["parent"] = parent()
                blocks.append(block)
                if pending_item and n == 0 and not heading_level:
                    stack.append((block["ref"], pending_item["depth"], pending_item["marker"]))
                    pending_item = None
            heading_level = None
        elif t.type == "fence":
            body = t.content.rstrip("\n")
            # The language stays in the fence's info string; nesting indents the whole fence.
            fence = f"```{t.info}\n{body}\n```"
            indent = "   " * (stack[-1][1] + 1) if stack else ""
            blocks.append({"ref": ref("texts"), "kind": "code",
                           "locators": lines(t.map[0] + 1, t.map[1]), "parent": parent(),
                           "text": body, "role_uncertain": False,
                           "markdown": "\n".join(indent + x for x in fence.split("\n"))})  # fmt: skip
        elif t.type == "table_open":
            close = next(j for j in range(i, len(tokens)) if tokens[j].type == "table_close")
            rows, row = [], None
            for x in tokens[i:close]:
                if x.type == "tr_open":
                    row = []
                    rows.append(row)
                elif x.type == "inline" and row is not None:
                    row.append("".join(c.content for c in x.children if c.type in ("text", "code_inline")))
            cells = [{"row": r, "col": c, "row_span": 1, "col_span": 1, "text": text,
                      "column_header": r == 0, "row_header": False}
                     for r, cells_ in enumerate(rows) for c, text in enumerate(cells_)]  # fmt: skip
            md = "\n".join(["| " + " | ".join(rows[0]) + " |",
                            "|" + "---|" * len(rows[0])]
                           + ["| " + " | ".join(r) + " |" for r in rows[1:]])  # fmt: skip
            blocks.append({"ref": ref("tables"), "kind": "table",
                           "locators": lines(t.map[0] + 1, t.map[1]), "parent": parent(),
                           "grid": {"num_rows": len(rows), "num_cols": len(rows[0]),
                                    "cells": cells},
                           "markdown": md})  # fmt: skip

    # Link reference definitions leave no token; their lines are found by elimination below.
    covered = {n for b in blocks for loc in b["locators"]
               for n in range(loc["line_start"], loc["line_end"] + 1)}  # fmt: skip
    covered |= {n for o in omitted for loc in o["locators"]
                for n in range(loc["line_start"], loc["line_end"] + 1)}  # fmt: skip
    for n, text in enumerate(LINES.split(src), 1):
        if n not in covered and re.match(r"^ {0,3}\[[^\]]+\]:\s", text):
            omitted.append({"ref": None, "reason": "LINK_DEFINITION",
                            "locators": lines(n, n)})  # fmt: skip

    for b in blocks:
        if b["parent"] is None:  # `parent` only when the block sits inside another (P4)
            del b["parent"]
    store, artifacts, pictures = {}, {}, []
    for b in blocks:
        if b["kind"] == "picture" and b["image"]:
            data = (DOCS / b["source_target"]).read_bytes()
            store[PREFIX + b["image"]] = data
            artifacts[b["image"]] = {"ref": b["image"], "kind": "picture_image",
                                     "media_type": "image/png", "sha256": sha(data),
                                     "size": len(data)}  # fmt: skip
            pictures.append({"picture_id": b["ref"], "ref": PREFIX + b["image"],
                             "sha256": sha(data)})  # fmt: skip
    # Picture OCR on each attachment: STUBBED, the text is the fixture's, no OCR ran.
    by_image: dict[str, list[str]] = {}
    for b in blocks:
        if b["kind"] == "picture" and b["image"]:
            by_image.setdefault(b["image"], []).append(b["ref"])
    enrichments = [stub_enrichment(f"ocr-{Path(img).stem}", "picture-ocr-STUB", targets,
                                   OCR_STUB[Path(img).name])
                   for img, targets in by_image.items()]  # fmt: skip
    result = stub_result(doc, enrichments, pictures)
    result["request"]["files"] += [
        {"role": "attachment", "sha256": sha((DOCS / p).read_bytes()),
         "size": (DOCS / p).stat().st_size, "media_type": "image/png"}
        for p in sorted({b["source_target"] for b in blocks
                         if b["kind"] == "picture" and b["image"]})]  # fmt: skip
    content = {
        "schema": "canonical-content/v1",
        "revision": {"canonical_revision_id": v1.revision_id(REQUEST), "document_uid": UID,
                     "source_revision_id": "srv_311", "request_id": REQUEST,
                     "adopted_version": "1", "adoption_sequence": 1},  # fmt: skip
        "source_files": [{k: f[k] for k in ("role", "sha256", "size", "media_type")}
                         for f in result["request"]["files"]],  # fmt: skip
        "processing": {k: result["profile"][k] for k in ("status_rule", "methods",
                                                         "runtime_identity")}
                      | {"profile": result["profile"]["id"]},  # fmt: skip
        "pages": [],
        "blocks": blocks,
        "enrichments": [{k: e[k] for k in v1.KEPT} | {"status_reason": "", "evidence_refs": []}
                        for e in enrichments],  # fmt: skip
        "limitations": [],
        "omitted": omitted,
        "artifacts": sorted(artifacts.values(), key=lambda a: a["ref"]),
    }
    return content, {"store": store, "result": result}


async def checks(content: dict, src: str, store: dict) -> dict:
    """Spec §6's six checks over the candidate, each run on its own (validate() stops at the
    first). SCHEMA lists every error of v1's own model. COVERAGE is v1's rule restated over
    source lines, since there is no docling document to compare with."""
    out: dict[str, Any] = {}
    try:
        v1._Content.model_validate(content)
        out["SCHEMA"] = []
    except ValidationError as exc:
        seen: dict[str, str] = {}
        for e in exc.errors():
            loc = ".".join(re.sub(r"^\d+$", "*", str(p)) for p in e["loc"])
            seen.setdefault(loc, e["type"])
        out["SCHEMA"] = [f"{loc}: {kind}" for loc, kind in sorted(seen.items())]
    blocks, enrichments = content["blocks"], content["enrichments"]
    used = [b["image"] for b in blocks if b.get("image")]
    used += [r for e in enrichments for r in e["evidence_refs"]]
    listed = [a["ref"] for a in content["artifacts"]]
    out["REFERENCE_FORM"] = [r for r in used + listed if not v1.REFERENCE.fullmatch(r)]
    out["REFERENCE_UNLISTED"] = sorted(set(used) ^ set(listed))
    refs = [b["ref"] for b in blocks]
    targets = {t for e in enrichments for t in e["target_refs"]}
    out["REFERENCE_UNRESOLVED"] = sorted(
        [f"{r}: untargeted {v1._collection(r)}" for r in refs
         if v1._collection(r) in ("tables", "pictures") and r not in targets]
        + [f"{t}: no such block" for t in targets - set(refs) - {"#"}])  # fmt: skip
    covered: dict[int, list[str]] = {}
    for item in blocks + content["omitted"]:
        for loc in item["locators"]:
            for n in range(loc["line_start"], loc["line_end"] + 1):
                covered.setdefault(n, []).append(item["ref"])
    out["COVERAGE (lines)"] = [f"line {n}: not delivered" for n, text
                               in enumerate(LINES.split(src), 1)
                               if text.strip() and n not in covered]  # fmt: skip
    out["ARTIFACT"] = [a["ref"] for a in content["artifacts"]
                       if (sha(store.get(PREFIX + a["ref"], b"")), len(store.get(PREFIX + a["ref"], b"")))
                       != (a["sha256"], a["size"])]  # fmt: skip
    return out


def parsers_table(doc: str, src: str, content: dict, document: dict) -> str:
    """Per markdown-it block: its lines, and the docling node holding its text, if any."""
    nodes = [n for c in ("texts", "tables", "pictures") for n in document.get(c, [])]

    def norm(s: str) -> str:
        return re.sub(r"\s+", "", re.sub(r"[`*\[\]]", "", s or ""))

    rows = ["| block | kind | markdown-it lines | docling node | docling locator |",
            "|---|---|---|---|---|"]  # fmt: skip
    for b in content["blocks"]:
        want = norm(b.get("text") or b.get("alt") or "")
        if b["kind"] == "table":
            want = norm(b["grid"]["cells"][0]["text"])
        hits = []
        for n in nodes:
            have = norm(n.get("text") or "")
            if n["self_ref"].startswith("#/tables/"):
                have = norm(n["data"]["table_cells"][0]["text"]) if n["data"]["table_cells"] else ""
            if want and have and (want == have or (want in have and b["kind"] != "table")):
                hits.append(n["self_ref"] + ("" if want == have else " (merged)"))
        if not hits and want:  # docling splits a paragraph with a link into inline pieces
            pieces = [n for n in nodes if n["self_ref"].startswith("#/texts/")
                      and norm(n.get("text")) and norm(n.get("text")) in want]  # fmt: skip
            for start in range(len(pieces)):
                for end in range(start + 1, len(pieces) + 1):
                    if "".join(norm(n["text"]) for n in pieces[start:end]) == want:
                        hits = [f"split: {pieces[start]['self_ref']}…{pieces[end - 1]['self_ref']}"]
        if b["kind"] == "picture":
            hits = [n["self_ref"] for n in nodes if n["self_ref"].startswith("#/pictures/")
                    and not hits] or [h + " (alt only, as text)" for h in hits]  # fmt: skip
        loc = b["locators"][0]
        rows.append(f"| {b['ref']} | {b['kind']} | {loc['line_start']}–{loc['line_end']} | "
                    f"{', '.join(hits) or '**missing**'} | none (prov empty) |")  # fmt: skip
    for o in content["omitted"]:
        loc = o["locators"][0]
        rows.append(f"| (range) | omitted {o['reason']} | {loc['line_start']}–{loc['line_end']} | "
                    "– | – |")  # fmt: skip
    return f"# {doc}: locators per parser\n\n" + "\n".join(rows) + "\n"


async def main() -> None:
    manifest = json.loads((HERE / "manifest.json").read_text())
    for path, digest in manifest.items():
        assert sha((HERE / path).read_bytes()) == digest, f"{path} changed: fixed hash broken"
    OUT.mkdir(exist_ok=True)
    converter = DocumentConverter()
    summary = {}
    for doc in FIXTURES:
        src = (DOCS / doc).read_text()
        document = docling(converter, doc, src)
        provs = sum(len(n.get("prov", [])) for c in ("texts", "tables", "pictures")
                    for n in document.get(c, []))  # fmt: skip
        route1 = await v1_over_docling(doc, document)
        content, env = candidate(doc, src)
        found = await checks(content, src, env["store"])
        stem = doc.removesuffix(".md")
        (OUT / f"{stem}.docling.json").write_text(json.dumps(document, ensure_ascii=False, indent=1))
        (OUT / f"{stem}.v1-docling.json").write_text(json.dumps(route1, ensure_ascii=False, indent=1))
        (OUT / f"{stem}.candidate.json").write_text(json.dumps(content, ensure_ascii=False, indent=1))
        (OUT / f"{stem}.checks.json").write_text(json.dumps(found, ensure_ascii=False, indent=1))
        (OUT / f"{stem}.parsers.md").write_text(parsers_table(doc, src, content, document))
        summary[doc] = {"docling provenance entries": provs,
                        "v1 over docling": route1.get("validate") or route1.get("build"),
                        "candidate checks failing": {k: len(v) for k, v in found.items() if v}}  # fmt: skip
    # The variant that separates docling's two code paths: runbook without its HTML comment.
    src = (DOCS / "runbook-en.md").read_text().replace("<!-- reviewed 2026-11-30 -->\n\n", "")
    document = docling(converter, "runbook-en-no-html.md", src)
    texts = [n["text"] for n in document["texts"]]
    summary["runbook-en.md without the HTML comment"] = {
        "fenced code delivered": any("kp-restore" in t for t in texts),
        "list markers": sorted({n.get("marker") for n in document["texts"]
                                if n["label"] == "list_item"}),  # fmt: skip
    }
    # Positive control for line COVERAGE (P8): drop the fenced block, as docling's HTML path does.
    src = (DOCS / "runbook-en.md").read_text()
    content, env = candidate("runbook-en.md", src)
    content["blocks"] = [b for b in content["blocks"] if b["kind"] != "code"]
    dropped = (await checks(content, src, env["store"]))["COVERAGE (lines)"]
    assert dropped == [f"line {n}: not delivered" for n in (20, 21, 22)], dropped
    summary["runbook-en.md"]["line COVERAGE with the code block dropped"] = dropped
    texts = [n["text"] for n in json.loads((OUT / "runbook-en.docling.json").read_text())["texts"]]
    summary["runbook-en.md"]["fenced code delivered by docling"] = any("kp-restore" in t for t in texts)

    # Self-check: M1's components sit on the contract's lines (K-S1 em1-em6).
    m1 = json.loads((OUT / "m1-sop.candidate.json").read_text())
    got = [(b["kind"], b["locators"][0]["line_start"], b["locators"][0]["line_end"]) for b in m1["blocks"]]
    assert got == [("title", 1, 1), ("list_item", 2, 2), ("picture", 3, 3), ("list_item", 4, 4),
                   ("list_item", 5, 5), ("picture", 6, 6)], got  # fmt: skip
    pictures = [b for b in m1["blocks"] if b["kind"] == "picture"]
    assert [p["parent"] for p in pictures] == ["#/texts/1", "#/texts/3"]
    assert [p["alt"] for p in pictures] == ["品質警告", "發布警告"]
    assert len({p["image"] for p in pictures}) == 1  # both uses resolve to the one I1
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
