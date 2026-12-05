"""document-summary: an overview of the whole document and a summary of each Section, every
sentence checked against the Section text it rests on (v2 Q4b, Q6; #155). A sentence written
from statements rather than text is checked against the text it cites when that fits
FULL_TEXT_CHUNKS, otherwise against the statements it cites, each of them checked the same way
down to the text (#371). Sentences found unsupported
are rewritten once with the judge's reason, then dropped if still unsupported.

The package is the whole output-shaping half of the pipeline (ADR-0010): how a document becomes
Sections and chunks, the prompts and schemas, and the map, verify, repair and reduce steps. The
summary stage runs it in three Activities and supplies `ask`, which sends one chat-completions
request through the retry chain and returns parse(content), or raises when no usable answer
came back:

    sections(item, inputs) -> the sections document          (one Activity)
    planned(document) -> its requests, for the cap and budget
    excerpt(document, index) -> what chunk index reads
    chunk(excerpt, ask) -> one chunk's result                 (one Activity per chunk)
    overview(document, chunks, ask) -> (MethodOutput, record) (one Activity)
"""

import asyncio
import html
import json
import math
import re
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

from docling_core.types.doc.document import DoclingDocument
from docling_core.types.doc.items.text import TextItem
from pydantic import BaseModel, ConfigDict, ValidationError

from kp_canonicalization.methods import DocumentItem, InvalidOutput, MethodOutput

ID = "document-summary"
VERSION = 3
SCOPE = "document"
SERVICE = "summary"
ORIGIN = "interpretation"
INPUTS = ("assembly",)

HEADING_LABELS = ("title", "section_header")
BODY_LABELS = ("text", "paragraph", "list_item")
# A9: a heading equal to one of these, after normalize(), marks the reference list.
REFERENCES = {
    "references", "bibliography", "works cited", "literature cited", "references and notes",
    "參考文獻", "参考文献", "參考資料",
}  # A9  # fmt: skip
ACKNOWLEDGEMENTS = ("acknowledg", "致謝", "致谢", "誌謝")  # A10: heading prefixes
# Sizes are size()s: English characters, so English text plans as in version 2 (#370).
CJK = re.compile(  # CJK punctuation, kana, ideographs, full-width forms
    r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]"
)
CJK_WEIGHT = 3
CHUNK_SIZE = 8000  # whole sections are packed up to this; a larger section is cut into parts
PART_STATEMENTS = 2  # unpublished statements a part writes when its section has more parts
SIZE_PER_SECTION_SENTENCE = 1500
MAX_SECTION_SENTENCES = 8
MIN_SECTION_SIZE = 500  # a smaller section gets no sentences
# a sentence of about 35 words, as the prompts ask: #199's section sentences averaged 255
SENTENCE_SIZE = 255
SIZE_PER_OVERVIEW_SENTENCE = 8000
OVERVIEW_SENTENCES = (5, 15)
OVERVIEW_SENTENCES_PER_DOUBLING = 6  # above OVERVIEW_SENTENCES' top
OUTLINE_MARGIN = 20  # headings a map request lists on each side of its own sections
GROUP = 200  # statements one reduce request takes
# 52,000 (20,000 tokens x 2.6) less a verify's own share: a tag per cited section, ~200 x 50
GROUP_SIZE = 40_000  # size() of one reduce prompt; its verifies show a subset of its statements
GROUP_SENTENCES = 10  # sentences a group of statements is condensed into
FULL_TEXT_CHUNKS = 4  # 32,000 of text leaves ~7,700 of the 20,000-token bound for the prompt
MAX_TOKENS = 8000  # per answer

Ask = Callable[[str, dict[str, Any], Callable[[str], Any]], Awaitable[Any]]


# --- sections -------------------------------------------------------------------------------


def normalize(heading: str) -> str:
    """The heading without its numbering ("3.1", "A.2", "IV"), trailing punctuation and case."""
    heading = re.sub(r"^\s*(\d+(\.\d+)*|[A-Z](\.\d+)*|[IVXLC]+)[.)]?\s+", "", heading.strip())
    return re.sub(r"[\s:：.]+$", "", heading).strip().lower()


def skip_reason(heading: str, text: str) -> str | None:
    """Why a section is not summarized (A8-A10): EMPTY, REFERENCES, ACKNOWLEDGEMENTS, or None."""
    if not text.strip():
        return "EMPTY"
    name = normalize(heading)
    if name in REFERENCES:
        return "REFERENCES"
    if name.startswith(ACKNOWLEDGEMENTS):
        return "ACKNOWLEDGEMENTS"
    return None


def joined(texts: list[str]) -> str:
    """The overview's sentences as one text (spec §3.3, #383): each sentence but the last
    followed by nothing when its last character is in CJK, else by one space; "" for none."""
    return "".join(t + ("" if CJK.fullmatch(t[-1:]) else " ") for t in texts[:-1]) + "".join(
        texts[-1:]
    )


def size(text: str) -> int:
    """text's estimated size in tokens, counted in English characters: each character weighs 1,
    a CJK character (CJK) CJK_WEIGHT."""
    return len(text) + (CJK_WEIGHT - 1) * len(CJK.findall(text))


def section_target(section_size: int) -> int:
    """Sentences for a section of section_size (A8)."""
    if section_size < MIN_SECTION_SIZE:
        return 0
    return min(MAX_SECTION_SENTENCES, math.ceil(section_size / SIZE_PER_SECTION_SENTENCE))


def overview_target(total: int) -> int:
    """Overview sentences for summarized sections of total size (A8): one per
    SIZE_PER_OVERVIEW_SENTENCE within OVERVIEW_SENTENCES, then OVERVIEW_SENTENCES_PER_DOUBLING
    more each time total doubles past the top (#370)."""
    low, high = OVERVIEW_SENTENCES
    top = high * SIZE_PER_OVERVIEW_SENTENCE
    if total <= top:
        return max(low, min(high, round(total / SIZE_PER_OVERVIEW_SENTENCE)))
    return round(high + OVERVIEW_SENTENCES_PER_DOUBLING * math.log2(total / top))


def pack(sizes: list[int]) -> list[list[int]]:
    """Consecutive indices of sizes packed into runs of at most CHUNK_SIZE in total; a larger
    size is a run of its own."""
    chunks: list[list[int]] = []
    total = 0
    for index, section_size in enumerate(sizes):
        if not chunks or total + section_size > CHUNK_SIZE:
            chunks.append([])
            total = 0
        chunks[-1].append(index)
        total += section_size
    return chunks


def split(text: str) -> list[tuple[int, int]]:
    """The parts of text, as (start, end) offsets: its paragraphs ("\\n"-separated) packed into
    parts of at most CHUNK_SIZE; a paragraph larger than that is first cut into pieces of at
    most CHUNK_SIZE, after the last space that fits when there is one."""
    pieces: list[tuple[int, int]] = []
    start = 0
    for line in text.split("\n"):
        end, left = start + len(line), size(line)
        while left > CHUNK_SIZE:
            stop, fits = start, 0
            while fits + size(text[stop]) <= CHUNK_SIZE:
                fits += size(text[stop])
                stop += 1
            if (space := text.rfind(" ", start, stop)) > start:
                stop = space + 1
            pieces.append((start, stop))
            left -= size(text[start:stop])
            start = stop
        pieces.append((start, end))
        start = end + 1
    # a piece's size counts the "\n" after it, so a packed part stays within CHUNK_SIZE
    packed = pack([size(text[a:b]) + 1 for a, b in pieces])
    return [(pieces[run[0]][0], pieces[run[-1]][1]) for run in packed]


def shares(target: int, sizes: list[int]) -> list[int]:
    """target sentences (at least len(sizes)) shared among parts of sizes: one each, the rest
    in proportion to size, summing to target."""
    rest, total, done, out = target - len(sizes), sum(sizes), 0, []
    for part_size in sizes:
        out.append(1 + round(rest * (done + part_size) / total) - round(rest * done / total))
        done += part_size
    return out


def sections(item: DocumentItem, inputs: list[bytes]) -> dict[str, Any]:
    """The sections document for inputs [assembly.json]:

        {"title": the first heading's text, "" when there is none,
         "sections": [{"section_id", "heading", "text", "target"}],  summarized, reading order
         "skipped": [{"section_id", "heading", "chars", "reason"}],  skip_reason() not None
         "chunks": [[index into sections, ...] | {"section", "part"}, ...],
         "merged": [{"section_id", "heading", "chars", "into", "after"}]}  only when there are any

    Sections come from the assembly's docling document in reading order, and from nothing else
    (v2 Q6: no caption, footnote, table, picture, code, formula or enrichment output). Each
    heading (label in HEADING_LABELS) opens a section {"section_id": its self_ref, "heading":
    its text, "text": the texts of the body items (label in BODY_LABELS) after it and before the
    next heading, joined by "\\n"}. Body items before the first heading form a first section
    {"section_id": "#/body", "heading": "", ...}, only when there are any. "target" is
    section_target(size(text)); "chars" is len(text).

    Then _groups() (#373): the sections merged into a section follow its own text in its "text",
    in reading order, each as _subheading(); it gains "merged": their section_ids, and its target
    is section_target() of the size()s of its own and their texts. A merged section is listed in
    "merged" instead, "into" the section_id of that section, "after" the index of the summarized
    section before it in reading order. A heading's level is its docling level; a title has
    level 1, and "#/body" none.

    "chunks" is pack() of the size()s, except that a section larger than CHUNK_SIZE is split():
    it gains "parts": [{"start", "end", "target"}] (offsets into its text) and has one chunk
    {"section": its index, "part": index into parts} per part. A part's target is its shares()
    of the section's target when there are no more parts than that, else PART_STATEMENTS.
    """
    document = DoclingDocument.model_validate(json.loads(inputs[0])["document"])
    raw: list[dict[str, Any]] = []
    for node, _ in document.iterate_items():
        if not isinstance(node, TextItem):
            continue
        if node.label in HEADING_LABELS:
            level = getattr(node, "level", 1)  # a title has none: it is a level-1 heading
            raw.append({"section_id": node.self_ref, "heading": node.text, "body": [],
                        "level": level})  # fmt: skip
        elif node.label in BODY_LABELS:
            if not raw:
                raw.append({"section_id": "#/body", "heading": "", "body": [], "level": None})
            raw[-1]["body"].append(node.text)
    texts = ["\n".join(s["body"]) for s in raw]
    reasons = [skip_reason(s["heading"], "x") for s in raw]  # by heading alone ("x" not empty)
    members = _groups(raw, texts, reasons)
    into = {j: i for i, m in members.items() for j in m}
    kept, skipped, merged = [], [], []
    for i, section in enumerate(raw):
        entry = {"section_id": section["section_id"], "heading": section["heading"]}
        if i in into:
            after = len(kept) - 1  # a section merges into one before it, so after >= 0
            merged.append({**entry, "chars": len(texts[i]),
                           "into": raw[into[i]]["section_id"], "after": after})  # fmt: skip
            continue
        # the target counts the texts alone; packing and parts count the subheading lines too
        content = sum(size(texts[j]) for j in [i, *members[i]])
        own = [texts[i]] if texts[i] or not members[i] else []  # no blank first line
        text = "\n".join(own + [_subheading(raw[j]["heading"], texts[j]) for j in members[i]])
        if reason := skip_reason(section["heading"], text):
            skipped.append({**entry, "chars": len(text), "reason": reason})
        else:
            kept.append({**entry, "text": text, "target": section_target(content)})
            if members[i]:
                kept[-1]["merged"] = [raw[j]["section_id"] for j in members[i]]
    title = next((s["heading"] for s in raw if s["heading"]), "")
    out = {"title": title, "sections": kept, "skipped": skipped, "chunks": chunked(kept)}
    return out | ({"merged": merged} if merged else {})


def _subheading(heading: str, text: str) -> str:
    """A merged section in its group's text: its heading on a line of its own, then its text."""
    line = f"<subheading>{html.escape(heading, quote=False)}</subheading>"
    return f"{line}\n{text}" if text else line


def _groups(
    raw: list[dict[str, Any]], texts: list[str], reasons: list[str | None]
) -> dict[int, list[int]]:
    """{index of a section: the indices merged into it, in order} (#373), bottom-up: a section
    whose group (its text and that of the sections merged into it) is under MIN_SECTION_SIZE but
    not blank joins its nearest ancestor, the nearest earlier heading of a lower level, unless
    either is skipped by its heading; its group moves with it. A section without a level
    (#/body) has no ancestor."""
    parents: list[int | None] = []
    open_: list[int] = []  # the headings enclosing the next section, outermost first
    for i, section in enumerate(raw):
        level = section["level"]
        while open_ and level is not None and raw[open_[-1]]["level"] >= level:
            open_.pop()
        parents.append(open_[-1] if open_ and level is not None else None)
        if level is not None:
            open_.append(i)
    members: dict[int, list[int]] = {i: [] for i in range(len(raw))}
    group = [size(t) for t in texts]
    has_text = [bool(t.strip()) for t in texts]
    for i in range(len(raw) - 1, -1, -1):
        level = raw[i]["level"]
        if level is None or reasons[i] or not has_text[i] or group[i] >= MIN_SECTION_SIZE:
            continue
        parent = parents[i]
        if parent is None or reasons[parent]:
            continue
        members[parent] += [i, *members.pop(i)]
        group[parent] += group[i]
        has_text[parent] = True
    return {i: sorted(m) for i, m in members.items()}


def chunked(sections: list[dict[str, Any]]) -> list[Any]:
    """The "chunks" of sections(), adding "parts" to each section split()."""
    chunks: list[Any] = []
    for run in pack([size(s["text"]) for s in sections]):
        section = sections[run[0]]
        if size(section["text"]) <= CHUNK_SIZE:
            chunks.append(run)
            continue
        cuts = split(section["text"])
        sizes = [size(section["text"][a:b]) for a, b in cuts]
        many = len(cuts) > section["target"]
        targets = [PART_STATEMENTS] * len(cuts) if many else shares(section["target"], sizes)
        section["parts"] = [{"start": a, "end": b, "target": t}
                            for (a, b), t in zip(cuts, targets, strict=True)]  # fmt: skip
        chunks += [{"section": run[0], "part": k} for k in range(len(cuts))]
    return chunks


def planned(document: dict[str, Any]) -> tuple[int, int]:
    """The requests of the chunk Activities and of the overview Activity for a sections
    document, estimated from its plan as if every sentence were repaired and its rewrite
    verified, and every answer were used the first time: per chunk that has sentences to write,
    a map, a verify and two per sentence; in the overview Activity, _reduction() of the
    statements of each section whose parts write statements into its sentences, then of every
    section sentence into the overview, each listed under its heading."""
    sections = document["sections"]
    chunks = 0
    for entry in document["chunks"]:
        if isinstance(entry, dict):
            sentences = sections[entry["section"]]["parts"][entry["part"]]["target"]
        else:
            sentences = sum(sections[i]["target"] for i in entry)
        # one verify per chunk; with one per section, a verify per section with a target instead
        chunks += 2 + 2 * sentences if sentences else 0
    overview = 0
    for i, s in enumerate(sections):
        if "parts" in s and len(s["parts"]) > s["target"]:
            parts = (k for k in range(len(s["parts"])) for _ in range(PART_STATEMENTS))
            prefixes = [f"[{n}] (part {k + 1}) " for n, k in enumerate(parts, 1)]
            empty = section_reduce_request(document, i, [], s["target"])
            overview += _reduction(prefixes, s["target"], empty)
    if statements := sum(s["target"] for s in sections):
        target = min(statements, overview_target(sum(size(s["text"]) for s in sections)))
        headings = (s["heading"] for s in sections for _ in range(s["target"]))
        prefixes = [f"[{n}] ({heading}) " for n, heading in enumerate(headings, 1)]
        overview += _reduction(prefixes, target, reduce_request(document, [], target))
    return chunks, overview


def _reduction(prefixes: list[str], target: int, empty: dict[str, Any]) -> int:
    """The requests of reduced_sentences() into target sentences of statements listed after
    prefixes (their numbers and headings), each statement a sentence of SENTENCE_SIZE, each
    sentence repaired once and verified again; empty is the reduce request without statements.
    A level runs while the statements are more than GROUP or their request larger than
    GROUP_SIZE, in runs of at most GROUP statements whose lines leave room for one more line;
    each run gives at most max(GROUP_SENTENCES, ceil(target / runs)) sentences, listed as the
    average statement was."""
    fixed = size(empty["messages"][0]["content"])
    lines = [SENTENCE_SIZE + size(p) + 1 for p in prefixes]  # + the line's "\n"
    count, total, line = len(lines), sum(lines), sum(lines) / max(1, len(lines))
    room = GROUP_SIZE - fixed - max(lines, default=0)
    requests = 0
    while count > GROUP or fixed + total > GROUP_SIZE:
        runs = max(math.ceil(count / GROUP), math.ceil(total / room))
        # at most this many in all, rising with runs: the sum of max(10, ceil(target / runs))
        sentences = max(GROUP_SENTENCES * runs, target + runs - 1)
        requests += runs + 3 * sentences
        if sentences * line >= total:  # condensed() stops at a level that is no smaller
            break
        count, total = sentences, sentences * line
    return requests + 1 + 3 * target


# --- prompts, schemas and parsing -------------------------------------------------------------


def _schema(name: str, body: dict[str, Any]) -> dict[str, Any]:
    return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": body}}


def _object(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}  # fmt: skip


_STRING = {"type": "string"}
_STRINGS = {"type": "array", "items": _STRING}
_INTEGER = {"type": "integer"}
MAP = _schema(
    "map", _object(sections={"type": "array", "items": _object(id=_STRING, sentences=_STRINGS)})
)
# supported before reason: with reason first the judge missed more planted errors (#164)
VERIFY = _schema("verify", _object(verdicts={"type": "array", "items": _object(
    n=_INTEGER, supported={"type": "boolean"}, reason=_STRING)}))  # fmt: skip
REPAIR = _schema("repair", _object(quotes=_STRINGS, sentence=_STRING))
REDUCE = _schema("reduce", _object(sentences={"type": "array", "items": _object(
    text=_STRING, sources={"type": "array", "items": _INTEGER})}))  # fmt: skip


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class _MapSection(_Strict):
    id: str
    sentences: list[str]


class _Map(_Strict):
    sections: list[_MapSection]


class _Verdict(_Strict):
    n: int
    supported: bool
    reason: str


class _Verify(_Strict):
    verdicts: list[_Verdict]


class _Repair(_Strict):
    quotes: list[str]
    sentence: str


class _ReduceSentence(_Strict):
    text: str
    sources: list[int]


class _Reduce(_Strict):
    sentences: list[_ReduceSentence]


def _parse[M: BaseModel](model: type[M], content: str) -> M:
    if not content.strip():
        raise InvalidOutput("EMPTY_OUTPUT")
    try:
        return model.model_validate_json(content)
    except ValidationError as exc:
        raise InvalidOutput("SCHEMA_INVALID") from exc


def _is_sentence(text: str) -> bool:
    """At least three words, each CJK character counting as one, and a letter (#164)."""
    cjk = "\u3040-\u30ff\u3400-\u9fff"
    words = re.findall(rf"[{cjk}]|[^\s{cjk}]+", text)
    return len(words) >= 3 and any(c.isalpha() for c in text)


def _repair_parse() -> Callable[[str], _Repair]:
    """parse for one repair request: its first answer is SCHEMA_INVALID when the sentence is not
    a sentence, unless it is "" without quotes, so the retry chain sends it again once (#164)."""
    answers = 0

    def parse(content: str) -> _Repair:
        nonlocal answers
        answers += 1
        repaired = _parse(_Repair, content)
        sentence = repaired.sentence.strip()
        empty = not sentence and not any(q.strip() for q in repaired.quotes)
        if answers == 1 and not empty and not _is_sentence(sentence):
            raise InvalidOutput("SCHEMA_INVALID", "the repair is not a sentence")
        return repaired

    return parse


def _reduced(content: str) -> _Reduce:
    """The reduce answer's non-blank sentences; EMPTY_OUTPUT when there are none."""
    sentences = [s for s in _parse(_Reduce, content).sentences if s.text.strip()]
    if not sentences:
        raise InvalidOutput("EMPTY_OUTPUT")
    return _Reduce(sentences=sentences)


def _request(prompt: str, response_format: dict[str, Any]) -> dict[str, Any]:
    return {
        "messages": [{"role": "user", "content": prompt}],
        "response_format": response_format,
        "max_tokens": MAX_TOKENS,
    }


def label(index: int) -> str:
    """The id a section has in prompts: S1 for the first summarized section."""
    return f"S{index + 1}"


def _section_xml(index: int, section: dict[str, Any]) -> str:
    heading = html.escape(section["heading"], quote=True)
    return f'<section id="{label(index)}" heading="{heading}">\n{section["text"]}\n</section>'


def _sections_xml(document: dict[str, Any], indices: list[int]) -> str:
    sections = document["sections"]
    body = "\n".join(_section_xml(i, sections[i]) for i in indices)
    return f"<sections>\n{body}\n</sections>"


def _titled_sections_xml(document: dict[str, Any], indices: list[int]) -> str:
    """The sections with the paper's title, so a sentence may name what the title names."""
    return f"<paper_title>{document['title']}</paper_title>\n{_sections_xml(document, indices)}"


def window(count: int, indices: list[int]) -> range:
    """The sections a map request's outline lists, of count: those of indices (consecutive) and
    OUTLINE_MARGIN on each side, shifted inwards at the document's ends so it keeps its width."""
    width = len(indices) + 2 * OUTLINE_MARGIN
    start = max(0, min(indices[0] - OUTLINE_MARGIN, count - width))
    return range(start, min(count, start + width))


def map_request(document: dict[str, Any], indices: list[int]) -> dict[str, Any]:
    """Summarize the sections of indices (consecutive) that have a target, each in its target's
    sentences. The outline lists the headings of window(). When one of them has "merged", the
    request says what its subheading lines are."""
    sections = document["sections"]
    outline = "\n".join(
        f"{label(i)} {sections[i]['heading']}" for i in window(len(sections), indices)
    )
    targets = "\n".join(
        f"- {label(i)}: {sections[i]['target']} sentence(s)"
        for i in indices
        if sections[i]["target"]
    )
    grouped = (
        " A <subheading> line inside a section starts the text of a short section merged into "
        "it, under that heading: that text is part of the section, so summarize it with the rest."
        if any("merged" in sections[i] for i in indices)
        else ""
    )
    prompt = (
        f"<paper_title>{document['title']}</paper_title>\n<outline>\n{outline}\n</outline>\n\n"
        f"{_sections_xml(document, indices)}\n\n"
        "Summarize each section listed below in the given number of sentences, in the language "
        "of the section. Keep each sentence to about 35 words. Each sentence must stand alone "
        "(no 'this section', no 'the authors' without context), carry the section's most "
        "important facts, and state only what the section's own text says. Use the outline only "
        f"to judge what matters; never summarize other sections.{grouped}\n\n{targets}"
    )
    return _request(prompt, MAP)


def verify_request(document: dict[str, Any], indices: list[int], sentences: list[str]) -> dict:
    """Judge each sentence against the sections of indices only."""
    listing = "\n".join(f'<sentence n="{n}">{s}</sentence>' for n, s in enumerate(sentences, 1))
    prompt = (
        f"{_titled_sections_xml(document, indices)}\n\n<sentences>\n{listing}\n</sentences>\n\n"
        "For each sentence, is every claim in it supported by the sections above? Judge only "
        "against their text and the paper's title (a sentence may call the paper's method or "
        "system by the name in its title): background knowledge, plausibility and other parts "
        "of the paper do not count. Paraphrase is fine; added numbers, causes, comparisons or "
        "generalisations that the text does not state are not. Give one verdict per sentence, "
        "with its n; in reason name the unsupported part in one sentence (or say why it is "
        "supported)."
    )
    return _request(prompt, VERIFY)


def chunk_verify_request(document: dict[str, Any], given: dict[int, list[str]]) -> dict:
    """Judge each sentence of given {section index: sentences} against its own section only, in
    one request: the sections that have sentences, in order, and their sentences numbered across
    them, each naming its section. With one such section, verify_request() of it."""
    indices = sorted(i for i, sentences in given.items() if sentences)
    if len(indices) == 1:
        return verify_request(document, indices, given[indices[0]])
    listing = "\n".join(
        f'<sentence n="{n}" section="{label(i)}">{s}</sentence>'
        for n, (i, s) in enumerate(((i, s) for i in indices for s in given[i]), 1)
    )
    prompt = (
        f"{_titled_sections_xml(document, indices)}\n\n<sentences>\n{listing}\n</sentences>\n\n"
        "For each sentence, is every claim in it supported by the section its section attribute "
        "names? Judge each sentence only against that section's text and the paper's title (a "
        "sentence may call the paper's method or system by the name in its title): background "
        "knowledge, plausibility, the other sections above and other parts of the paper do not "
        "count. Paraphrase is fine; added numbers, causes, comparisons or generalisations that "
        "the text does not state are not. Give one verdict per sentence, with its n; in reason "
        "name the unsupported part in one sentence (or say why it is supported)."
    )
    return _request(prompt, VERIFY)


def parse_verdicts(count: int, content: str) -> list[tuple[bool, str]]:
    """(supported, reason) per sentence, in sentence order; SCHEMA_INVALID unless the verdicts'
    n are exactly 1..count."""
    verdicts = _parse(_Verify, content).verdicts
    if sorted(v.n for v in verdicts) != list(range(1, count + 1)):
        raise InvalidOutput("SCHEMA_INVALID", "verdicts do not match the sentences")
    return [(v.supported, v.reason) for v in sorted(verdicts, key=lambda v: v.n)]


def repair_request(
    document: dict[str, Any], indices: list[int], sentence: str, reason: str
) -> dict[str, Any]:
    prompt = (
        f"{_titled_sections_xml(document, indices)}\n\n<sentence>{sentence}</sentence>\n"
        f"<problem>{reason}</problem>\n\n"
        "The sentence was judged not fully supported by the sections, for the problem given. "
        "First copy into quotes the passages of the sections that support any part of the "
        "sentence. Then rewrite the sentence with as few changes as possible so that every "
        "claim is supported by those quotes (or names what the title names), in the "
        "sentence's language; never add a claim. If "
        "nothing in the sections supports it, return an empty sentence."
    )
    return _request(prompt, REPAIR)


def reduce_request(document: dict[str, Any], statements: list[tuple[int, str]], target: int):
    """An overview of at most target sentences from statements [(section index, text)], written
    for the kind of document the model judges it to be (#383): no type is given or returned."""
    sections = document["sections"]
    listing = "\n".join(
        f"[{n}] ({sections[i]['heading']}) {text}" for n, (i, text) in enumerate(statements, 1)
    )
    prompt = (
        f"<document_title>{document['title']}</document_title>\n<statements>\n{listing}\n"
        f"</statements>\n\nWrite an overview of this document in at most {target} sentences, in "
        "the language of the statements, for a reader who has not seen it. First judge from the "
        "statements what kind of document it is, then write what a reader of that kind of "
        "document needs: what it is, what it covers, and its key rules, steps, findings or "
        "figures. Keep each sentence to about 35 words. Each sentence must stand alone (no "
        "pronoun or 'this' that points to an earlier sentence), so that the sentences read in "
        "order as one paragraph and still read well when one is left out. Use only information "
        "in the statements above. For each sentence, list in sources the numbers of the "
        "statements it draws on."
    )
    return _request(prompt, REDUCE)


def section_reduce_request(
    document: dict[str, Any], index: int, statements: list[tuple[int, str]], target: int
) -> dict[str, Any]:
    """At most target sentences for section index from statements [(part index, text)]."""
    heading = html.escape(document["sections"][index]["heading"], quote=True)
    listing = "\n".join(f"[{n}] (part {k + 1}) {text}" for n, (k, text) in enumerate(statements, 1))
    prompt = (
        f'<paper_title>{document["title"]}</paper_title>\n<section heading="{heading}">\n'
        f"<statements>\n{listing}\n</statements>\n</section>\n\n"
        f"Summarize the section in at most {target} sentences, in the language of the "
        "statements, from the statements its parts gave. Keep each sentence to about 35 words. "
        "Each sentence must stand alone (no 'this section', no 'the authors' without context), "
        "carry the section's most important facts, and use only information in the statements "
        "above. For each sentence, list in sources the numbers of the statements it draws on."
    )
    return _request(prompt, REDUCE)


def view(document: dict[str, Any], changes: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """document with the fields of some sections replaced, so the prompt builders show, say, a
    part's text as its section's."""
    sections = list(document["sections"])
    for i, fields in changes.items():
        sections[i] = {**sections[i], **fields}
    return {**document, "sections": sections}


def part_text(section: dict[str, Any], parts: list[int]) -> str:
    return "\n".join(
        section["text"][p["start"] : p["end"]] for p in map(section["parts"].__getitem__, parts)
    )


# --- the steps --------------------------------------------------------------------------------


async def checked(
    document: dict[str, Any], indices: list[int], sentences: list[str], ask: Ask
) -> list[dict[str, Any]]:
    """Each sentence's fate against the sections of indices, in order: one verify call for all
    of them (D4), then _fates()."""
    if not sentences:
        return []
    verdicts = await ask(
        "verify",
        verify_request(document, indices, sentences),
        lambda content: parse_verdicts(len(sentences), content),
    )
    return await _fates(document, [(indices, s) for s in sentences], verdicts, ask)


async def checked_by_section(
    document: dict[str, Any], given: dict[int, list[str]], ask: Ask
) -> dict[int, list[dict[str, Any]]]:
    """The fates of each section's sentences in given {section index: sentences}, each judged
    against its own section: one chunk_verify_request() call for all of them (#372), then
    _fates() against that section alone."""
    pairs = [(i, s) for i, sentences in given.items() for s in sentences]
    out: dict[int, list[dict[str, Any]]] = {i: [] for i in given}
    if not pairs:
        return out
    verdicts = await ask(
        "verify",
        chunk_verify_request(document, given),
        lambda content: parse_verdicts(len(pairs), content),
    )
    fates = await _fates(document, [([i], s) for i, s in pairs], verdicts, ask)
    for (i, _), fate in zip(pairs, fates, strict=True):
        out[i].append(fate)
    return out


async def _fates(
    document: dict[str, Any],
    sentences: list[tuple[list[int], str]],
    verdicts: list[tuple[bool, str]],
    ask: Ask,
) -> list[dict[str, Any]]:
    """The fate of each (indices, sentence) given its verdict, in order: an unsupported one
    repaired once against the sections of indices with the judge's reason and the rewrite
    verified alone. A fate is {"text"} when supported, {"text", "original", "reason"} when
    rewritten, {"text": None, "original", "reason", "rewrite", "second_reason"} when dropped
    (second_reason None, never verified, when the rewrite is "" because repair found nothing
    to keep, or is still not a sentence when sent again)."""

    async def fate(indices: list[int], sentence: str, supported: bool, reason: str) -> dict:
        if supported:
            return {"text": sentence}
        repaired = await ask(
            "repair",
            repair_request(document, indices, sentence, reason),
            _repair_parse(),
        )
        rewrite = repaired.sentence.strip()
        dropped = {"text": None, "original": sentence, "reason": reason, "rewrite": rewrite}
        if not _is_sentence(rewrite):
            return {**dropped, "second_reason": None}
        ((ok, second_reason),) = await ask(
            "verify",
            verify_request(document, indices, [rewrite]),
            lambda content: parse_verdicts(1, content),
        )
        if ok:
            return {"text": rewrite, "original": sentence, "reason": reason}
        return {**dropped, "second_reason": second_reason}

    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(fate(indices, s, *v))
            for (indices, s), v in zip(sentences, verdicts, strict=True)
        ]
    return [task.result() for task in tasks]


async def _mapped(document: dict[str, Any], indices: list[int], ask: Ask) -> dict[int, list[str]]:
    """One map call for the sections of indices with a target (none when no section has one):
    each keeps at most its target of the non-blank sentences the map gave it."""
    targets = {label(i): i for i in indices if document["sections"][i]["target"]}
    given: dict[int, list[str]] = {}
    if targets:
        answer = await ask(
            "map", map_request(document, indices), lambda content: _parse(_Map, content)
        )
        for entry in answer.sections:
            if (i := targets.get(entry.id)) is not None and i not in given:
                target = document["sections"][i]["target"]
                given[i] = [s.strip() for s in entry.sentences if s.strip()][:target]
    return given


def excerpt(document: dict[str, Any], index: int) -> dict[str, Any]:
    """What chunk index reads of document, whose size does not grow with the number of sections:
    {"title", "count": the number of sections, "first": window()'s start, "sections": window()'s
    sections, "chunk": the chunk's entry}. A section of the chunk keeps its "heading", "text"
    and "target", and "merged": true when it has merged sections; a part chunk's section has its
    part's text and target instead. The others keep only their "heading"."""
    sections, entry = document["sections"], document["chunks"][index]
    indices = [entry["section"]] if isinstance(entry, dict) else entry
    shown = window(len(sections), indices)
    out = [{"heading": sections[i]["heading"]} for i in shown]
    for i in indices:
        own = {key: sections[i][key] for key in ("heading", "text", "target")}
        if "merged" in sections[i]:  # only that it has some: their ids grow with the document
            own["merged"] = True
        if isinstance(entry, dict):
            k = entry["part"]
            own.update(text=part_text(sections[i], [k]), target=sections[i]["parts"][k]["target"])
        out[i - shown.start] = own
    return {"title": document["title"], "count": len(sections), "first": shown.start,
            "sections": out, "chunk": entry}  # fmt: skip


async def chunk(excerpt: dict[str, Any], ask: Ask) -> dict[str, Any]:
    """The result of the chunk of excerpt (excerpt()): {"sections": [{"index", "fates"}]} for
    each of its sections, in order. _mapped() the chunk's sections, then their sentences
    checked_by_section(): each judged against its own section alone (D4), all in one verify call.
    A section the map did not answer for has no fates.

    A part chunk {"section", "part"} is the same with the part's text and target in place of
    its section's; its entry also carries "part", and each fate "parts": [that part]. When the
    section has more parts than sentences, these kept sentences are not published: they are the
    statements overview() reduces into the section's sentences."""
    entry = excerpt["chunk"]
    indices = [entry["section"]] if isinstance(entry, dict) else entry
    # the document's own indices, so the prompts label and outline sections as before
    sections: list[Any] = [None] * excerpt["count"]
    first = excerpt["first"]
    sections[first : first + len(excerpt["sections"])] = excerpt["sections"]
    document = {"title": excerpt["title"], "sections": sections}
    given = await _mapped(document, indices, ask)
    # #375 may restore one verify per section: checked(document, [i], given[i], ask) per i
    fates = await checked_by_section(document, {i: given.get(i, []) for i in indices}, ask)
    if isinstance(entry, dict):  # each fate names the part it was judged against
        part = [{**f, "parts": [entry["part"]]} for f in fates[indices[0]]]
        return {"sections": [{"index": indices[0], "part": entry["part"], "fates": part}]}
    return {"sections": [{"index": i, "fates": fates[i]} for i in indices]}


# A generated sentence gets its own verify call, its evidence only what it cites; a map's
# sentences share one, as before.
Statement = tuple[int, str, list[int]]  # (shown as, text, origins)
Build = Callable[[list[tuple[int, str]], int], dict[str, Any]]
# the fate of a sentence checked() against the statements it cites
Check = Callable[[str, list[Statement]], Coroutine[Any, Any, dict[str, Any]]]


def _cited(sources: list[int], statements: list[Statement]) -> list[Statement]:
    """The statements that sources number (from 1), in order; numbers outside them ignored."""
    return [statements[n - 1] for n in sorted(set(sources)) if 1 <= n <= len(statements)]


def _origins(cited: list[Statement]) -> list[int]:
    return sorted({o for c in cited for o in c[2]})


async def condensed(
    build: Build,
    check: Check,
    statements: list[Statement],
    target: int,
    ask: Ask,
    levels: list[list[dict[str, Any]]],
) -> list[Statement]:
    """statements condensed until _one_run() holds them for build(..., target): split by _runs(),
    each run is sent as build([(shown as, text)], count), count GROUP_SENTENCES or, when the runs
    would give fewer than target in all, target shared among them (rounded up); a level that
    leaves the statements no smaller ends it. Each sentence of an answer (at most count) that cites
    statements of its run is check()ed against them; a kept one becomes a statement shown as
    its first cited statement, with the origins of every statement it cites. One citing none is
    left out. Each level's fates, with "origins", are appended to levels."""
    while not _one_run(build, statements, target):
        groups = _runs(build, statements)
        count = max(GROUP_SENTENCES, math.ceil(target / len(groups)))

        async def condense(g: list[Statement], count: int = count) -> list[dict[str, Any]]:
            answer = await ask("reduce", build([(s, t) for s, t, _ in g], count), _reduced)
            pairs = [(s.text, c) for s in answer.sentences[:count] if (c := _cited(s.sources, g))]
            async with asyncio.TaskGroup() as checks:
                tasks = [checks.create_task(check(text, c)) for text, c in pairs]
            return [{**task.result(), "origins": _origins(c), "shown": c[0][0]}
                    for task, (_, c) in zip(tasks, pairs, strict=True)]  # fmt: skip

        async with asyncio.TaskGroup() as group:
            done = [group.create_task(condense(g)) for g in groups]
        level = [{k: v for k, v in f.items() if k != "shown"} for t in done for f in t.result()]
        levels.append(level)
        before = sum(size(t) for _, t, _ in statements)
        statements = [(f["shown"], f["text"], f["origins"])
                      for t in done for f in t.result() if f["text"]]  # fmt: skip
        if sum(size(t) for _, t, _ in statements) >= before:
            break
    return statements


def _one_run(build: Build, statements: list[Statement], count: int) -> bool:
    """Whether one build() request takes statements: at most GROUP, its prompt at most
    GROUP_SIZE."""
    if len(statements) > GROUP:
        return False
    request = build([(s, t) for s, t, _ in statements], count)
    return size(request["messages"][0]["content"]) <= GROUP_SIZE


def _runs(build: Build, statements: list[Statement]) -> list[list[Statement]]:
    """statements in the fewest consecutive runs, of about equal size(), that each pass
    _one_run() (a single statement always does)."""
    sizes = [size(t) for _, t, _ in statements]
    total = sum(sizes) or 1
    runs = max(math.ceil(len(statements) / GROUP), math.ceil(total / GROUP_SIZE))
    while True:
        groups: list[list[Statement]] = [[] for _ in range(runs)]
        done = 0
        for statement, statement_size in zip(statements, sizes, strict=True):
            groups[min(runs - 1, done * runs // total)].append(statement)
            done += statement_size
        groups = [g for g in groups if g]
        if runs >= len(statements) or all(_one_run(build, g, GROUP_SENTENCES) for g in groups):
            return groups
        runs += 1


async def reduced_sentences(
    build: Build, check: Check, statements: list[Statement], target: int, ask: Ask, levels: list
) -> list[tuple[str, list[Statement]]]:
    """(text, the statements it cites) of at most target sentences: the statements condensed(),
    then one build(..., target) call."""
    statements = await condensed(build, check, statements, target, ask, levels)
    if not statements:
        return []
    answer = await ask("reduce", build([(s, t) for s, t, _ in statements], target), _reduced)
    return [(s.text, _cited(s.sources, statements)) for s in answer.sentences[:target]]


def _fits(texts: list[str]) -> bool:
    """Whether texts are checked whole: together at most FULL_TEXT_CHUNKS chunks. Past that a
    sentence is checked against the statements it cites, so a document of any size may take
    that path. 4 chunks, not the 6 the bound allows for text alone, leave room for the headings
    and tags of many cited sections."""
    return sum(map(size, texts)) <= FULL_TEXT_CHUNKS * CHUNK_SIZE


async def section_fates(
    document: dict[str, Any], index: int, written: list[tuple[int, list[str]]], ask: Ask
) -> tuple[list[dict[str, Any]], list]:
    """The fates of section index, from the checked statements its parts wrote [(part index,
    texts)]: reduced_sentences() with section_reduce_request() to the section's target, each
    condensed statement checked() against the statements of its run it cites. A sentence is
    checked() against the text of the parts its cited statements come from when _fits(),
    otherwise against the statements it cites; one citing none is dropped (reason NO_SOURCES,
    never verified). A fate also carries "parts"; the levels are condensed()'s."""
    section = document["sections"][index]
    statements = [(k, text, [k]) for k, texts in written for text in texts]
    levels: list = []

    def build(pairs: list[tuple[int, str]], target: int) -> dict[str, Any]:
        return section_reduce_request(document, index, pairs, target)

    async def against(text: str, cited: list[Statement]) -> dict[str, Any]:
        evidence = view(document, {index: {"text": "\n".join(t for _, t, _ in cited)}})
        (result,) = await checked(evidence, [index], [text], ask)
        return result

    sentences = await reduced_sentences(build, against, statements, section["target"], ask, levels)

    async def fate(text: str, cited: list[Statement]) -> dict[str, Any]:
        parts = _origins(cited)
        if not parts:
            return {"text": None, "original": text, "reason": "NO_SOURCES", "parts": parts}
        whole = part_text(section, parts)
        if not _fits([whole]):
            return {**await against(text, cited), "parts": parts}
        (result,) = await checked(view(document, {index: {"text": whole}}), [index], [text], ask)
        return {**result, "parts": parts}

    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(fate(*s)) for s in sentences]
    return [task.result() for task in tasks], levels


async def overview(
    document: dict[str, Any], chunks: list[dict[str, Any]], ask: Ask
) -> tuple[MethodOutput, dict[str, Any]]:
    """The summary from every chunk's result, in chunk order, and the processing record.

    A section's fates are those of its chunk, or of its parts' chunks in part order; when it has
    more parts than sentences, those fates' kept sentences are statements, and its fates are
    section_fates() of them.

    The statements are the kept sentences of every section, in reading order. An overview of at
    most min(statements, overview_target(the size() of the summarized sections)) sentences is
    reduced_sentences() with reduce_request(), each statement's origin its section: with at most
    GROUP statements that is one reduce call. A condensed statement is checked() against the
    statements of its run it cites. Each overview sentence keeps the sections of its cited
    statements' origins, in reading order; one without is dropped (reason NO_SOURCES, never
    verified). The others are checked() against those sections' text when _fits(), otherwise
    against the statements it cites, so a document may take that path at any size.

    Output:
      no_text  no summarized section has a target (none, or all too short); content ""; no
               call
      failed   NO_SUPPORTED_SENTENCE when every section sentence was dropped, so there is no
               statement (no reduce); a reduce answer without a sentence is EMPTY_OUTPUT
      success  content {"overview": [{"text", "evidence": [{"section_id"}]}],
                        "overview_text": joined() of the overview's texts,
                        "sections": [{"section_id", "heading", "sentences": [{"text"}]}]}
               with every summarized section in reading order (sentences [] when it has none);
               a section with sections merged into it has "merged": [{"section_id"}] of them,
               and each of those is listed, in reading order, with sentences []; and signals
               {"rewritten", "dropped"}: counts over section and overview sentences
               (intermediate statements are in the record only)
    The record: {"skipped": the document's, "sections": [{"section_id", "heading", "chars",
    "target", "fates"}], "overview": {"target", "fates"}} (overview fates also carry
    "evidence"). A section with "merged" in the sections document keeps it, and the record has
    the document's "merged" when it has one. A split section also has "parts" (its
    sections-document parts), and, when its parts wrote statements, "statements": [{"part",
    "fates"}] and "condensed"; the overview has "condensed" when its statements were condensed.
    The caller adds what it measured.
    """
    sections = document["sections"]
    fates: dict[int, list[dict[str, Any]]] = {}
    for result in chunks:
        for s in result["sections"]:
            fates.setdefault(s["index"], []).extend(s["fates"])
    written = {
        i: [(k, [f for f in fates.get(i, []) if f["parts"] == [k]]) for k in range(len(s["parts"]))]
        for i, s in enumerate(sections)
        if "parts" in s and len(s["parts"]) > s["target"]
    }
    async with asyncio.TaskGroup() as group:
        tasks = {
            i: group.create_task(section_fates(
                document, i, [(k, [f["text"] for f in fs if f["text"]]) for k, fs in w], ask
            ))
            for i, w in written.items()
        }  # fmt: skip
    record: dict[str, Any] = {
        "skipped": document["skipped"],
        "sections": [
            {
                "section_id": s["section_id"],
                "heading": s["heading"],
                "chars": len(s["text"]),
                "target": s["target"],
                "fates": fates.get(i, []),
            }
            for i, s in enumerate(sections)
        ],  # fmt: skip
        "overview": {"target": 0, "fates": []},
    }
    for i, s in enumerate(sections):
        for key in ("parts", "merged"):
            if key in s:
                record["sections"][i][key] = s[key]
    if "merged" in document:
        record["merged"] = document["merged"]
    for i, task in tasks.items():
        fates[i], levels = task.result()
        record["sections"][i].update(
            fates=fates[i],
            statements=[{"part": k, "fates": fs} for k, fs in written[i]],
            condensed=levels,
        )
    if not any(s["target"] for s in sections):
        return MethodOutput(outcome="no_text", content=""), record
    statements = [
        (i, f["text"], [i]) for i in range(len(sections)) for f in fates.get(i, []) if f["text"]
    ]
    if not statements:
        return MethodOutput(outcome="failed", reason="NO_SUPPORTED_SENTENCE"), record
    target = min(len(statements), overview_target(sum(size(s["text"]) for s in sections)))
    record["overview"]["target"] = target

    def build(pairs: list[tuple[int, str]], count: int) -> dict[str, Any]:
        return reduce_request(document, pairs, count)

    async def against(text: str, cited: list[Statement]) -> dict[str, Any]:
        shown = sorted({s for s, _, _ in cited})
        lines = {i: "\n".join(t for s, t, _ in cited if s == i) for i in shown}
        # a heading shown over a condensed statement that also rests on other sections would mislead
        mixed = {s for s, _, origins in cited if origins != [s]}
        evidence = view(document, {i: {"text": lines[i]} | ({"heading": ""} if i in mixed else {})
                                   for i in shown})  # fmt: skip
        (result,) = await checked(evidence, shown, [text], ask)
        return result

    overview_levels: list = []
    sentences = await reduced_sentences(build, against, statements, target, ask, overview_levels)
    if overview_levels:
        record["overview"]["condensed"] = overview_levels

    async def fate(text: str, cited: list[Statement]) -> dict[str, Any]:
        origins = _origins(cited)
        evidence = [{"section_id": sections[i]["section_id"]} for i in origins]
        if not origins:
            return {"text": None, "original": text, "reason": "NO_SOURCES",
                    "evidence": evidence}  # fmt: skip
        if not _fits([sections[i]["text"] for i in origins]):
            return {**await against(text, cited), "evidence": evidence}
        (result,) = await checked(document, origins, [text], ask)
        return {**result, "evidence": evidence}

    async with asyncio.TaskGroup() as group:
        overview_tasks = [group.create_task(fate(*sentence)) for sentence in sentences]
    record["overview"]["fates"] = [task.result() for task in overview_tasks]
    kept = [f for f in record["overview"]["fates"] if f["text"]]
    every = [f for s in record["sections"] for f in s["fates"]] + record["overview"]["fates"]
    after: dict[int, list[dict[str, Any]]] = {}
    for m in document.get("merged", []):
        after.setdefault(m["after"], []).append(m)
    listed = []
    for i, s in enumerate(record["sections"]):
        listed.append(
            {
                "section_id": s["section_id"],
                "heading": s["heading"],
                "sentences": [{"text": f["text"]} for f in s["fates"] if f["text"]],
            }
            | ({"merged": [{"section_id": m} for m in s["merged"]]} if "merged" in s else {})
        )
        listed += [{"section_id": m["section_id"], "heading": m["heading"], "sentences": []}
                   for m in after.get(i, [])]  # fmt: skip
    content = {
        "overview": [{"text": f["text"], "evidence": f["evidence"]} for f in kept],
        "overview_text": joined([f["text"] for f in kept]),
        "sections": listed,
    }
    signals = {
        "rewritten": sum(bool(f["text"]) and "original" in f for f in every),
        "dropped": sum(not f["text"] for f in every),
    }
    return MethodOutput(outcome="success", content=content, signals=signals), record
