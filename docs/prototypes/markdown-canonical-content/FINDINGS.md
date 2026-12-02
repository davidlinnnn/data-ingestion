# Does canonical-content/v1 hold a Markdown document? (#311)

PROTOTYPE findings, 2026-12-02. The question, scope and done-conditions are #311's. The spec
read is [the Canonical content specification](../../design/knowledge-platform-canonical-content-spec.md)
as on `dev` at `e51c051e`; "§" below means its sections.

## Verdict

**It fits after the changes listed in the Proposal section; it does not need a redesign.** The top-level groups (`revision`,
`source_files`, `processing`, `blocks`, `enrichments`, `limitations`, `omitted`, `artifacts`)
and the reference and manifest rules hold a Markdown document. What does not fit is narrower:
the locator shape, four picture facts, list containment, source ranges that are no node, a
native table's status rule, and a `COVERAGE` check defined over docling's output. Each is a
change to §3, §4 or §6 that leaves `paper-pdf@1`'s content meaning as it is.

Two results matter beyond the field list:

1. **v1 unchanged passes a lossy Markdown candidate.** v1's own `build()` and `validate()` over
   docling's output for `runbook-en.md` pass every check, yet the fenced code block (source
   lines 20–22) is missing, the front matter is body text, and every link target is gone.
   `COVERAGE` compares the content with the parser's output, so a parser that drops a block is
   not caught. For Markdown the check has to read the source file (P8).
2. **docling's Markdown backend cannot be the Markdown parser.** No node has a provenance
   entry (0 of 49 nodes across the three documents), so Q25's line ranges cannot come from it,
   and it loses content (see Parsers).

## What ran

`run.py` (how to run: [README.md](README.md)) over three fixed documents
([manifest.json](manifest.json) holds their sha256):

| Document | Has |
|---|---|
| [`m1-sop.md`](docs/m1-sop.md) | #32's SOP case M1: six lines, ordered steps, two uses of one attachment `assets/check.png` (I1); Chinese |
| [`runbook-en.md`](docs/runbook-en.md) | YAML front matter, an HTML comment, inline and reference-style links, nested ordered and bullet lists, a fenced code block inside a list item, a table, a remote image |
| [`deploy-zh.md`](docs/deploy-zh.md) | Chinese; nested ordered steps with a fenced block at depth 2, an attached image with a title, a table with inline emphasis, a block quote |

One deviation from the contract: #32's M1 writes the image uses as `品質警告 (`assets/check.png`)`
while its component table calls them image references with alt `品質警告` and target
`assets/check.png`. The fixture writes `![品質警告](assets/check.png)` on the same lines 3 and 6.

Two routes per document, both in [out/](out/):

- **v1 unchanged** (`*.v1-docling.json`): docling-slim 2.132.0's Markdown backend, then v1's own
  `canonical_mapping.build()` and `validate()` with a stub Processing Result (stub enrichments
  for each table and picture, so only real misfits remain).
- **Candidate** (`*.candidate.json`, `*.checks.json`): a one-off mapper over markdown-it-py
  4.2.0 that fills every v1 field and adds the Markdown facts v1 has no place for, then each
  §6 check run on its own (`validate()` stops at the first failure). `SCHEMA` lists every field
  error of v1's own pydantic model; its per-collection rule (a picture's `image` must not be
  null) runs only once the fields pass, so it shows in the docling route instead (`blocks.3`). The run asserts M1's six components sit on the contract's
  lines (K-S1 `em1`–`em6`).

Picture OCR is **stubbed** (`picture-ocr-STUB`, the text written into the fixture image); no
OCR ran.

| | v1 unchanged over docling | Candidate under v1's checks |
|---|---|---|
| `m1-sop.md` | `SCHEMA` fails: `blocks.3` (a picture with no image) | `SCHEMA`: 8 locations |
| `runbook-en.md` | **passes**, with a code block, the front matter's role and every link target lost | `SCHEMA` 11, `REFERENCE_UNRESOLVED` 2 |
| `deploy-zh.md` | `SCHEMA` fails: `blocks.12` (a picture with no image) | `SCHEMA` 10, `REFERENCE_UNRESOLVED` 1 |

## Parsers

Per block, what each parser gives (`out/*.parsers.md`):

| | docling Markdown backend (2.132.0, extras `format-markdown` **and** `format-html`) | markdown-it-py 4.2.0 (CommonMark, `table`, front matter plugin) |
|---|---|---|
| Line range per block | **none**: every `prov` is empty | every block token has `map`; 33 of 33 blocks located |
| Line of an inline image | none | derived: the paragraph's first line plus the line breaks before the image; M1's images land on lines 3 and 6 |
| Image target | **lost**: the picture node has no image and no target; `fetch_images` is off | `src`, `alt`, `title` |
| Alt and title text | merged into the neighbouring text node (M1: `…可重試。 品質警告`) or a loose text node | own fields |
| Link targets | `hyperlink` on split inline nodes (v1's mapper drops it) | `href` on `link_open`, reference links resolved |
| Ordered list markers | `1.`, `2.` on the marko path; `""` on the HTML path | `info` holds the number |
| Fenced code in a list item | **dropped** on the HTML path (`runbook-en.md` lines 20–22) | `fence` with its info string |
| Front matter | an empty `section_header` and a text node of its YAML | a `front_matter` token |
| A paragraph with a link | split into one text node per run | one block |

docling has two code paths: a Markdown file with any HTML block (here a comment) is rendered
to HTML by marko and handed to docling's HTML backend, which needs `beautifulsoup4`
(`format-html`); without it the conversion raises. The same runbook without its comment goes
through marko and keeps the code block, so the loss is the HTML path's.

**Recommendation for the Markdown Processing Profile ticket (#312):** parse Markdown with
markdown-it-py, not docling. It is already in the lock as a dependency of a dependency (not
declared); a profile would declare it and pin `mdit-py-plugins` for front matter. Line
ranges are 1-based and inclusive from `map` (end exclusive, 0-based, plus one). Open for #312:
which HTML blocks to deliver, whether front matter is delivered or omitted, and which
CommonMark extensions (tables, task lists, footnotes) a profile enables.

## Misfit list: every v1 field and check

Disposition: **as is** (usable unchanged), **change** (usable after the named proposal),
**n/a** (does not apply to Markdown, and why).

| v1 item | § | Disposition |
|---|---|---|
| `schema` | 3.1 | as is |
| `revision` | 3.1 | as is |
| `source_files` | 3.1 | as is: the main file and each attachment, roles `main` and `attachment` (admission spec). It has no `path`, so `source_target` is matched to a file only through the picture's `image` |
| `processing` (`profile`, `status_rule`, `methods`) | 3.1 | as is |
| `processing.runtime_identity.docling_slim` | 3.1 | as is: it names the worker image's installed docling-slim, true whether or not the Markdown parser uses it |
| `pages` | 3.1 | as is with `[]`: it already validates. Its meaning stays "the source's pages"; a Markdown source has none (P2) |
| `blocks[].ref` | 3.2 | change (P9): "the node's docling reference" becomes "the node's reference in the parsed document", same `#/<collection>/<n>` form, since v1's field rules key on the collection |
| `blocks[].kind` | 3.2 | as is: the Markdown mapper uses docling's labels (`title`, `section_header`, `text`, `list_item`, `code`, `table`, `picture`) |
| `blocks[].locators` | 3.2 | change (P1): `{page, bbox}` only; `SCHEMA` refuses a line range |
| `blocks[].text`, `role_uncertain` | 3.2 | as is (`role_uncertain` is always `false`) |
| `blocks[].image` | 3.2 | change (P3): required; a remote or missing target has nothing to point at |
| `blocks[].native_text` | 3.2 | as is (`[]`) |
| `blocks[].markdown` by kind | 3.2 | change (P4, P5): `list_item` is always `- `, losing order and nesting; `code` takes the code enrichment's output; `any other` is plain text, losing links; a picture is `![](…)`, losing alt |
| Picture alt, title, source target | 3.2 | change (P3): no field; alt and title are native text (#84 U1: none omitted) |
| Containment (image in step 3, code in step 2) | 3.2 | change (P4): no field; groups are "entered but not delivered" |
| `enrichments` | 3.3 | as is: OCR of an attachment targets each picture block that uses it (M1: one entry, two targets, as K-S1) |
| `table-status` content `{html, grid}` | 3.3 | change (P6): a Markdown table's cells are the source's, with no method and no status |
| Document Summary `section_id` | 3.3 | as is: a heading block's ref, or `#/body` |
| `limitations` | 3.5 | as is: `code` is an open string; a Markdown profile declares its own |
| `omitted` | 3.4 | change (P7): `ref` names a node and `reason` is the closed set `{FURNITURE}`; front matter, HTML comments and link definitions are source ranges with no node |
| Reference form and resolution | 4 | as is, **if** the parse stage registers each attachment as an item, as PDF picture crops are (P10) |
| `artifacts[].kind` | 4 | as is: an attachment image is a `picture_image` |
| `artifacts[].media_type` | 4 | change (P10): only `.png` and `.json` are named; a `.jpg`, `.gif`, `.svg` or `.webp` attachment would be served as `application/octet-stream` |
| `SCHEMA` | 6 | change: follows P1–P7 (it holds the writer to §3) |
| `REFERENCE_FORM` | 6 | as is: every reference in the three candidates matches |
| `REFERENCE_UNLISTED` | 6 | as is |
| `REFERENCE_UNRESOLVED` | 6 | change (P6, P3): "every table and picture block is targeted" fails on a Markdown table and on a remote image |
| `COVERAGE` | 6 | change (P8): defined over docling's assembly document; for Markdown it must read the source |
| `ARTIFACT` | 6 | change (P10): "the sha256 its group or the assembly declared" becomes, for an attachment, the source file's sha256 in `source_files` |

## Proposal: changes to v1

Each item: what changes, where, whether `paper-pdf@1`'s content changes, and the three readers:
the content read (`kp_admission.content`, reads only `artifacts`), the consumer SDK
(`kp_sdk`, joins `blocks[].markdown`), the reference projection (`kp_reference_projection`,
reads `blocks[].ref`, `blocks[].markdown`, `enrichments[].status` and `target_refs`). No reader
reads `locators`, `pages`, `kind` or picture fields today. The PPTX column checks the item
against Q25's slide locator (slides from 1, a shape or notes position only when reliable, an
adopted rendering mapped to its slide).

| # | Change | § | `paper-pdf@1` | Readers | PPTX check |
|---|---|---|---|---|---|
| P1 | `locators[]` becomes a union told by `kind`: `{kind: "pdf", page, bbox}` (as now) and `{kind: "markdown", line_start, line_end}` (1-based, inclusive, lines of the request's `main` file; a line ends at LF, CR or CRLF, as CommonMark counts, not at every character Python's `splitlines` takes). `locators[].kind` is an **open set**: a reader skips a locator whose kind it does not know, so a new kind is not a new schema version (§7 is amended to say so) | 3.2, 7 | every locator gains `"kind": "pdf"`; meaning unchanged | none | fits: `{kind: "pptx", slide, shape?}` or a notes position is one more kind, added without a version |
| P2 | `pages` stays, meaning "the source's pages"; `[]` for a source without pages. State it | 3.1 | none | none | does not block: a slide rendering is not a page; a PPTX mapper adds a field (§7: an added field a v1 reader may ignore is not a new version) |
| P3 | Picture blocks: `image` may be `null` when the source's target was not captured (a remote URL; the contract's "an unresolved external URL is source content, not a captured dependency"); `alt` and `source_target` (the target as written) only when the source gives them, `title` only when it has one. The `markdown` is `![alt](image or source_target)`. A relative target that no attachment of the package matches is not this case: the request fails, because #32 M1 says a required attachment found missing late fails explicitly and admission does not read the Markdown (admission spec §6.1 checks roles and paths only). Its reason code is #312's | 3.2 | none (PDF pictures always have an image and no alt) | none in code; the owner guide states that a picture's `markdown` target is an artifact reference only when `image` is set, otherwise the source's own URL, which is not in `artifacts` | fits: a slide picture has an image and may have alt text |
| P4 | `parent` (the ref of the delivered block that contains this one), only when the mapper delivers containment; the Markdown mapper does, for list items and anything inside one. A `list_item`'s `markdown` is the source marker (`1.`, `-`) indented by depth; any block with a parent is indented to stay inside it in the body Markdown. The §3.2 Markdown-by-kind table becomes the PDF mapper's, with a Markdown table beside it | 3.2 | none: the PDF rule stays `- ` and the PDF mapper delivers no `parent` | none: the body Markdown is still the blocks joined by a blank line | fits: a shape or notes block takes its slide block as `parent`, which K-T1 already does with `parent_ref` |
| P5 | A Markdown `code` block's `markdown` is the source fence with its info string (language), from the native text; no code enrichment | 3.2 | none | none | n/a |
| P6 | A table block gets `grid` (§3.3's grid shape) only when its cells are the source's own (Markdown); such a table needs no `table-status` entry. `REFERENCE_UNRESOLVED` requires an enrichment target for every table **without** `grid` and every picture **with** an `image` | 3.2, 3.3, 6 | none | none in code; the projection owner guide's "check the status before relying on a table" gains "a table with a `grid` has no status: its cells are the source's" | fits: a native PPTX table has its cells too |
| P7 | `omitted` entries: `{ref, reason}` for a node (as now) or `{ref: null, reason, locators}` for a source range that is no node. New reasons: `FRONT_MATTER`, `HTML_COMMENT`, `LINK_DEFINITION` (its target is delivered in each link that uses it). The reason set stays closed: these are added in place before release | 3.4 | none | none | fits: hidden slides or a notes-free slide could be ranges or nodes |
| P8 | `COVERAGE` is per source format. PDF: as now. Markdown: every non-blank line of the source file is inside the locator of a delivered block or an `omitted` range. The check reads the source file, not the parser's output, so a parser that drops a block fails it (positive control: the runbook candidate with its code block removed reports lines 20–22). It gives up two things v1's check has: a delivered text equal to its source (a line delivered in part, or a locator wider than its block, passes), which a Markdown mapper's own test has to hold | 6 | none | none | fits if a PPTX check reads the source's slides and shapes |
| P9 | `ref` is "the node's reference in the parsed document", form `#/<collection>/<n>`, unique in the revision | 3.2 | none | none | fits |
| P10 | The parse stage registers each attachment an image uses as an item, so §4's reference, resolution and manifest hold. `media_type` adds `image/jpeg`, `image/gif`, `image/webp`; an SVG stays `application/octet-stream` (served inline it can run script). `ARTIFACT` checks an attachment's sha256 against its `source_files` entry | 4, 6 | none | none: the content read serves the manifest's `media_type` as given | fits: a slide rendering is a registered item, as a PDF page image is |

Not proposed, because the prototype needed neither: a separate `links` field (links live in
`markdown`), a `language` field (it is in the fence), a `sequences` field (block order and
`parent` give the step order), and a change to `runtime_identity`.

**Schema version.** Every item is made in place before `paper-pdf@1` is released (§8, the
2026-11-11 ruling). After release, P1's shape change and P7's new reasons would each be a new
schema version (§7). With P1's open `kind` set, later formats add locator kinds without one.

## The contract's Markdown questions (Q22)

| Question | v1 unchanged over docling | Candidate with the proposal |
|---|---|---|
| SOP M1/I1: when the quality check fails before release, what to do? | answerable from text: `品質通過才發布；未通過則停止並通知負責人。`, but no line (no locator) | answerable: `#/texts/3`, line 5 |
| Where is the warning? | **not answerable**: the picture has no image, the alt is merged into the step's text, no line | answerable: `#/pictures/1`, line 6, `parent` `#/texts/3` (the release step), alt `發布警告`, `image` → I1; I1's warning text `不得略過品質檢查` from the OCR entry targeting both uses (**stubbed**; the real answer needs the Markdown profile's picture OCR, #312) |

The two uses of I1 stay distinct (lines 3 and 6, alts `品質警告` and `發布警告`, parents step 1
and step 3) and resolve to one artifact, as Q20 and K-S1 require.

## Video (paper only)

A time-based source needs a locator `{kind: "video", start_ms, end_ms}` (a transcript segment
or a shot), perhaps with a frame region. P1's open `kind` set takes it without a new schema
version. A transcript is text blocks; a keyframe is a picture block with a registered image
(P10). `pages` stays `[]`. `COVERAGE` would cover the timeline as P8 covers lines. Nothing in
the proposal blocks it; what video does need, a rule for overlapping segments and for audio
without a transcript, is that workflow's design.

## Not checked

- No OCR ran; no Markdown Processing Profile exists. #312 designs one.
- No real stage registered the attachments; the prototype put their bytes in an in-memory
  store under a fixed reuse key.
- Line-level `COVERAGE` (P8) does not catch a line delivered only in part.
- Three documents, written for this ticket. HTML blocks other than a comment, task lists,
  footnotes, setext headings and indented code blocks were not tried.
- PPTX and video were checked on paper only.
