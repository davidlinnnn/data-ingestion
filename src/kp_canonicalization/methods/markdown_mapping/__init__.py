"""markdown-mapping: the Markdown mapper (#346). A Markdown request's parsed document and
Processing Result mapped to its Canonical content, and the Markdown parts of its validation
(docs/design/knowledge-platform-canonical-content-spec.md, the passages marked *Markdown*).
A method without inventory items, like canonical-mapping, whose check_content it runs.

    build(result, parsed, store) -> dict          the content (spec §3, §4)
    validate(content, main, store) -> None        spec §6; raises ProcessingFailure

`parsed` is markdown_parse.parse(main). `result` is the request's Processing Result, of which
build reads:

    request       request_id, document_uid, source_revision_id, adopted_version,
                  adoption_sequence, files[{role, sha256, size, media_type, ...}]
    profile       id, status_rule, methods[{id, version, components, module_digest}] in profile
                  order, runtime_identity (copied as given: no docling_slim for Markdown)
    native        picture_images[{picture_id, ref, sha256}]: one entry per picture block whose
                  source_target is a path (not a URL), picture_id its block ref, ref the full
                  object key of its registered attachment
                  (documents/{document_uid}/items/<reuse key>/attachments/{sha256}.{ext}) and
                  sha256 the attachment's; ref and sha256 null when the attachment's media type
                  is one the profile does not read
    enrichments   each with its whole content: item_id, method_ref, scope, origin, target_refs,
                  content, evidence_refs (full object keys), status, status_reason, signals
    limitations   the profile's [{code, scope: "profile", detail}]

build adds the document limitations (spec §3.5) after the profile's, and makes an enrichment that
targets a picture name every picture block with the same image, in block order (spec §3.3).
A missing artifact raises ProcessingFailure ARTIFACT_MISMATCH.
"""

import re
from pathlib import PurePosixPath
from typing import Any

from markdown_it import MarkdownIt

from kp_canonicalization.methods.canonical_mapping import (
    KEPT,
    MEDIA_TYPES,
    REVISION,
    SCHEMA,
    _invalid,
    _mismatch,
    check_content,
    revision_id,
)
from kp_canonicalization.ports.object_store import ObjectNotFound, ObjectStore
from kp_canonicalization.stages import in_thread, sha256

ID = "markdown-mapping"
VERSION = 1
URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:|//")  # spec §3.2 source_target: a URI scheme or //
LINE_END = re.compile(r"\r\n|\r|\n")  # CommonMark §2.1
# Indentation and block quote markers: a line of nothing else is blank (spec §3.4), and before
# other text they are its containers' (or its own indentation, which no form here depends on).
MARKS = re.compile(r"[ \t>]*")
LIST_MARKER = re.compile(r"(?:\d{1,9}[.)]|[-+*])(?:[ \t]+|$)")
THEMATIC_BREAK = re.compile(r"(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,}")  # §4.1
COMMENTS = re.compile(r"\s*<!--.*?-->(?:\s*<!--.*?-->)*\s*", re.DOTALL)
FRONT_MATTER_OPEN, FRONT_MATTER_CLOSE = re.compile(r"---.*"), re.compile(r"[ \t]*-{3,}[ \t]*")


async def build(result: dict[str, Any], parsed: dict[str, Any], store: ObjectStore) -> dict:
    """The content of a Markdown request (module docstring)."""
    request = result["request"]
    prefix = f"documents/{request['document_uid']}/items/"
    artifacts: dict[str, dict[str, Any]] = {}

    async def artifact(key: str, kind: str, declared: str | None = None) -> str:
        ref = key.removeprefix(prefix)  # a key outside the prefix stays whole: REFERENCE_FORM
        if ref not in artifacts:
            if declared:
                size, digest = await store.head(key), declared
            else:
                try:
                    data = await store.get(key)
                except ObjectNotFound:
                    raise _mismatch(ref) from None
                size, digest = len(data), sha256(data)
            if size is None:
                raise _mismatch(ref)
            suffix = PurePosixPath(ref).suffix.lower()
            media = MEDIA_TYPES.get(suffix, "application/octet-stream")
            artifacts[ref] = {"ref": ref, "kind": kind, "media_type": media,
                              "sha256": digest, "size": size}  # fmt: skip
        return ref

    images = {p["picture_id"]: p for p in result["native"]["picture_images"]}
    limitation_lines: dict[str, set[int]] = {
        "HTML_IMAGE_NOT_CAPTURED": set(parsed["html_image_lines"]),
        "REMOTE_IMAGE_NOT_CAPTURED": set(),
        "IMAGE_FORMAT_NOT_SUPPORTED": set(),
    }
    uses: dict[str, list[str]] = {}  # an image's reference -> its picture blocks
    blocks = []
    for parsed_block in parsed["blocks"]:
        block = dict(parsed_block)
        if block["kind"] == "picture":
            target, image = block["source_target"], None
            if URL.match(target):
                code = "REMOTE_IMAGE_NOT_CAPTURED"
            elif (entry := images[block["ref"]])["ref"] is None:
                code = "IMAGE_FORMAT_NOT_SUPPORTED"
            else:
                image = await artifact(entry["ref"], "picture_image", entry["sha256"])
                uses.setdefault(image, []).append(block["ref"])
            if image is None:
                # Its first locator: a picture may also hold lines its paragraph left (#345).
                limitation_lines[code].add(block["locators"][0]["line_start"])
            written = f"![{block.get('alt', '')}]({image or target})"
            block["markdown"] = "\n".join(block.pop("prefix") + x for x in written.split("\n"))
            block |= {"image": image, "native_text": []}
        elif block["ref"].startswith("#/texts/"):
            block["role_uncertain"] = False
        blocks.append(block)
    image_of = {ref: image for image, refs in uses.items() for ref in refs}

    enrichments = []
    for e in result["enrichments"]:
        targets: list[str] = []
        for target in e["target_refs"]:
            for ref in uses.get(image_of.get(target, ""), [target]):
                if ref not in targets:
                    targets.append(ref)
        enrichments.append(
            {key: e[key] for key in KEPT}
            | {
                "target_refs": targets,
                "status_reason": e["status_reason"] or "",
                "evidence_refs": [await artifact(key, "evidence") for key in e["evidence_refs"]],
            }
        )
    profile = result["profile"]
    return {
        "schema": SCHEMA,
        "revision": {"canonical_revision_id": revision_id(request["request_id"])}
        | {key: request[key] for key in REVISION},
        "source_files": [
            {key: f[key] for key in ("role", "sha256", "size", "media_type")}
            for f in request["files"]
        ],
        "processing": {
            "profile": profile["id"],
            "status_rule": profile["status_rule"],
            "methods": profile["methods"],
            "runtime_identity": profile["runtime_identity"],
        },
        "pages": [],
        "blocks": blocks,
        "enrichments": enrichments,
        "limitations": result["limitations"]
        + [
            {
                "code": code,
                "scope": "document",
                "detail": "lines " + ", ".join(map(str, sorted(found))),
            }  # fmt: skip
            for code, found in limitation_lines.items()
            if found
        ],
        "omitted": parsed["omitted"],
        "artifacts": sorted(artifacts.values(), key=lambda a: a["ref"]),
    }


async def validate(content: dict[str, Any], main: bytes, store: ObjectStore) -> None:
    """Spec §6, in its order, for a Markdown request whose `main` file is `main`: check_content,
    then COVERAGE over the source file (never the parser's output), then ARTIFACT. Raises
    ProcessingFailure CANONICAL_INVALID, or ARTIFACT_MISMATCH for the ARTIFACT check."""
    await in_thread(check_content, content)
    await in_thread(_coverage, content, main)
    attachments = {f["sha256"] for f in content["source_files"] if f["role"] == "attachment"}
    prefix = f"documents/{content['revision']['document_uid']}/items/"
    for entry in content["artifacts"]:
        try:
            data = await store.get(prefix + entry["ref"])
        except ObjectNotFound:
            raise _mismatch(entry["ref"]) from None
        if (sha256(data), len(data)) != (entry["sha256"], entry["size"]) or (
            entry["kind"] == "picture_image" and entry["sha256"] not in attachments
        ):
            raise _mismatch(entry["ref"])


def _coverage(content: dict[str, Any], main: bytes) -> None:
    """Spec §6 COVERAGE, Markdown: every non-blank line of `main` is in the locators of a block or
    an omitted range, and each range's lines have its reason's form."""
    source = LINE_END.split(main.decode("utf-8-sig"))
    held = {
        n
        for entry in content["blocks"] + content["omitted"]
        for loc in entry["locators"]
        if loc["kind"] == "markdown"
        for n in range(loc["line_start"], loc["line_end"] + 1)
    }
    for n, line in enumerate(source, 1):
        if n not in held and not MARKS.fullmatch(line):
            raise _invalid("COVERAGE", f"line {n}")
    for entry in content["omitted"]:
        for loc in entry["locators"]:
            first, last = loc["line_start"], loc["line_end"]
            lines = source[first - 1 : last]
            if last > len(source) or not _has_form(entry["reason"], lines, first):
                raise _invalid("COVERAGE", f"{entry['reason']} lines {first}-{last}")


def _has_form(reason: str, lines: list[str], first: int) -> bool:
    if reason == "FRONT_MATTER":
        return (
            first == 1
            and len(lines) >= 2
            and FRONT_MATTER_OPEN.fullmatch(lines[0]) is not None
            and FRONT_MATTER_CLOSE.fullmatch(lines[-1]) is not None
        )
    rest = "".join("\n" + MARKS.sub("", line, count=1) for line in lines[1:])
    for bare in _bare(lines[0]):
        if reason == "THEMATIC_BREAK" and not rest and THEMATIC_BREAK.fullmatch(bare):
            return True
        if reason == "HTML_COMMENT" and COMMENTS.fullmatch(bare + rest):
            return True
        if reason == "LINK_DEFINITION" and _link_definition(bare + rest):
            return True
    return False


def _bare(line: str) -> list[str]:
    """`line` without its containers' markers and indentation, each way it may be read: with
    no list marker removed, then with one more at a time."""
    found = []
    while True:
        line = MARKS.sub("", line, count=1)
        found.append(line)
        m = LIST_MARKER.match(line)
        if m is None:
            return found
        line = line[m.end() :]


def _link_definition(text: str) -> bool:
    """`text` is link reference definitions and nothing else (CommonMark §4.7)."""
    env: dict[str, Any] = {}
    return not MarkdownIt("commonmark").parse(text, env) and bool(env.get("references"))
