# Markdown Processing Profile

**Status:** design result of [#312](https://github.com/davidlinnnn/data-ingestion/issues/312),
closed 2026-12-05. The text is not revised for later decisions unless a dated note in it says
so; those decisions are on the [wayfinder map](https://github.com/davidlinnnn/data-ingestion/issues/52)
and its tickets, which win where they differ.

How a Markdown document becomes a Canonical Revision: the parser and source locators, what
each construct becomes, images and attachments, the Enrichment Methods, the workflow, limits,
accuracy validation, deployment and release. Confirmed with the user on 2026-12-04 and
2026-12-05 (six rounds, groups A–F). Domain terms follow `CONTEXT.md`.

The content this profile writes is specified by the
[Canonical content specification](knowledge-platform-canonical-content-spec.md) (a Contract),
in the passages marked *Markdown*. This document gives the reasons and everything outside the
content: the workflow, the limits, validation and deployment. It reuses the frame of the
[processing workflow v2](knowledge-platform-processing-workflow-v2.md): the two layers of
durability, per-item registration, the reuse key, the Processing Result and the release unit.

## 1. Decisions

| ID | Decision |
|---|---|
| A1 | Supported use: operational documents written by hand (SOP, runbook, README) in CommonMark with tables and relative-path images, the Canonical contract's M1 case. No named Source yet; no tool-specific dialect. |
| A2 | The parser reads CommonMark, tables and the extent of front matter. Other syntax (task lists, strikethrough, footnotes, math, admonitions) is not interpreted and is delivered as written; method-level limitation `EXTENDED_SYNTAX_NOT_INTERPRETED`, listed in the content specification §3.5 and carried by no content (#516). |
| A3 | Front matter is not delivered: an `omitted` range with reason `FRONT_MATTER`. A title that exists only there gives no `title` block. |
| A4 | A raw HTML block other than a comment is delivered as written in a `text` block and not interpreted; method-level limitation `HTML_NOT_INTERPRETED`, listed the same way. |
| A5 | An HTML `<img>` is no picture block; document limitation `HTML_IMAGE_NOT_CAPTURED` names its lines. Revisited when the corpus shows how common it is. |
| A6 | This ticket's changes to `canonical-mapping` are made in place before `paper-pdf@1` is released: #342, a blocker of the 20-paper rerun (#137). |
| B1 | A remote image is never fetched: `image` `null`, `source_target` kept, document limitation `REMOTE_IMAGE_NOT_CAPTURED`. |
| B2 | Attachment images get what a PDF picture gets (the user's ruling): Picture OCR, and Picture Interpretation with its four outputs (`caption`, `description`, `figure_type`, `chart_values`). |
| B3 | No d3 Quality Check: it would have only a weak signal to give, and listing it makes d3 a service every request needs. |
| B4 | An attachment in a format the profile does not read (SVG, TIFF, BMP) is not a rejection: `image` `null`, `source_target` kept, document limitation `IMAGE_FORMAT_NOT_SUPPORTED`. |
| C1 | Document Summary: yes, `document-summary@2` unchanged (since 2026-12-05 `document-summary@3`, shared with PDF: #370). No Document Category (`paper-pdf@1` has none). |
| C2 | Limits (§8): `main` UTF-8 only and at most 5 MB (the user's ruling of 2026-12-06, #402: Markdown is plain text, the 20 and 50 MB are sizes of uploaded PDF and PPTX files; it was 1 MB, then 20 MB by the ruling of 2026-12-05, #374), at most 100 distinct attachment images and at most 20 million pixels per image, the last two starting values to be tuned after measurement. |
| D1 | Corpus: 20 public or self-made documents with at least 60 distinct images, zh-TW and English, including semiconductor-process-style content (large recipe tables, process images). No company data outside the company's DEV. |
| D2 | Native content is a hard gate with no score; each enrichment category has its own gold or judge; the Canonical contract's Q22 is the consumer check (§9). |
| D3 | Adoption bar: every native check passes; enrichment numbers are reported beside `paper-pdf@1`'s; a clearly worse category is fixed or declared a limitation; adoption is the user's word. No `verified`. |
| D4 | Before PROD adoption, 10–20 real company documents are measured in the company's DEV. |
| E1 | Profile `markdown@1`, workflow type `markdown`, routed by the declared media type `text/markdown`. |
| E2 | The burst specification is the PDF one (the user's ruling): 50 documents a minute for 10 minutes, Canonical within 25 minutes of upload. Dated note 2026-12-06 (#389): a document of very much text is outside the 25 minutes, its summary budget growing with its size (the user's ruling of 2026-12-05, on [#374](https://github.com/davidlinnnn/data-ingestion/issues/374)). |
| E3 | The 50 a minute is the total over all formats, in any mix. |
| F1 | The Markdown track builds the format-neutral seams of a second profile family now; #338 keeps what is PPTX-specific. |
| F2 | Thirteen implementation tickets (§12) and #342. The workflow ticket the user saw as one was split in two (#349, #350) when it was opened. |
| F3 | `markdown@1` is released as `paper-pdf@1` is: by a draft pull request that merges on the user's word, after the validation verdict. |

One rule holds across §3–§5: **no Markdown construct ends a request `CANONICAL_INVALID`**. The
mapper delivers a construct it does not interpret as written and declares the limitation, or
the request is rejected with cause `source` (§8). `CANONICAL_INVALID` blames the platform and
is not retryable, so it is left for a defect in the mapper.

## 2. Parser and source locators

- **markdown-it-py 4.3.0** with the `commonmark` preset, the `table` rule enabled, and
  `mdit-py-plugins` 0.7.0 for front matter. Both are declared and pinned (today
  markdown-it-py is only a transitive dependency of `rich`), and named in the parse method's
  `components` (ADR-0010). docling's Markdown backend gives no source position (#311).
- **Lines.** A block token's `map` is a 0-based, end-exclusive line range; plus one gives the
  specification's `{kind: "markdown", line_start, line_end}`. An image inside a paragraph has
  no `map`: its line is the paragraph's first line plus the line breaks before it. Lines end at
  LF, CR or CRLF (CommonMark §2.1), not at what Python's `splitlines` takes.
- **A block the parser gives no line for** does not exist in this configuration: every block
  token carries a `map`, front matter, thematic breaks, HTML blocks and indented code included
  (probe of 2026-12-03). A link reference definition has no token: its lines come from the
  parser's reference table (`env["references"]`, each entry with a `map`; a repeated label is
  in `env["duplicate_refs"]`). The mapper's tests assert it for every block token type, and the
  `COVERAGE` check reads the source file, so a block the parser dropped fails the request
  rather than pass unseen.
- **Nesting** (dated note, 2026-12-07, #440). markdown-it skips, without a trace, the content of
  a container nested deeper than its `maxNesting` (20 by default, a list costing two), and
  `COVERAGE` cannot see words lost from a line it holds. The parse method raises the cap so that
  nothing within 100 containers (block quotes and list items) is skipped, and fails a deeper
  file `NESTING_LIMIT_EXCEEDED` (§8). Inline rules keep the default cap: their cost grows with it
  (2 MB of `[` took 9 s at 20 and 62 s at 201).
- **Not enabled, on purpose.** Strikethrough: stripping the syntax would make a struck step
  read as valid, so the tildes stay in `text`. The footnote plugin: it moves definitions to the
  end and drops one that nothing references.
- **Footnotes.** Without a rule, CommonMark reads `[^1]: word` as a link reference definition
  and turns `[^1]` in the text into a link. The parse method adds one block rule before the
  `reference` rule that hands a line starting `[^label]:` to the paragraph rule, so definition
  and reference both stay as written. It has its own test.

## 3. What each construct becomes

The specification (§3.2, §3.4) is the contract; this table is its summary.

| Source | Content |
|---|---|
| The file's first heading, when level 1 | `title` |
| Every other heading (ATX or setext) | `section_header` |
| Paragraph | `text`; its `markdown` keeps the inline syntax |
| List item | `list_item` with the source's marker; blocks inside name it as `parent` and are indented to its content indentation, after their source indentation is removed |
| List item with no first paragraph | `list_item` with `text` `""`, the marker's line |
| Fenced or indented code | `code` as written; no code enrichment |
| Table (pipe syntax) | A table block with `grid`; no `table-status`, no status |
| Block quote | Not delivered; a block inside keeps `> ` in `markdown`, not in `text` |
| Image, wherever it stands (paragraph, heading, table cell, inside a link) | A picture block (§4), right after the block it was lifted from; empty alternative text gives no `alt` |
| Raw HTML block | `text`, as written, not interpreted |
| Footnote definition and reference, task-list marker, `~~…~~`, `$$…$$`, admonition | Inside the `text` block they fall in: as written in `markdown`, as CommonMark reads them in `text` |
| Front matter, HTML comment, link reference definition, thematic break | `omitted` ranges: `FRONT_MATTER`, `HTML_COMMENT`, `LINK_DEFINITION`, `THEMATIC_BREAK` (#342) |

Three consequences the user accepted: a document titled only in front matter has no `title`; a
table written as HTML (the usual way to merge cells) is raw HTML with no `grid`; a formula in
`$$` is its LaTeX source in `markdown`, with no formula block and no formula enrichment.

Found by the Contract's review on 2026-12-05, after the user's confirmation: CommonMark reads
a `*`, `_` or backslash escape inside `$$…$$` as its own syntax, so a formula's `text` can
lose those characters (`$$a*b*c$$` reads `$$abc$$`); `markdown` keeps them. A reader that
wants the LaTeX takes `markdown`. The same review fixed three more rules in the
specification: every image is a picture block wherever it stands; which block holds which is
`parent`'s to say, since the body Markdown cannot carry it inside a block quote or under a
list item with no first paragraph; and how a target is matched to an attachment's `path`.

Dated note, 2026-12-05 (#346): the CommonMark specification's examples and further probes
showed more ways the body Markdown parses back otherwise; the specification's §3.2 lists them
all.

## 4. Images and attachments

A Source hands in one `main` file and attachments, each with its own `path` (admission
specification §6.1). The `path` reaches the workflow's start input; the content does not keep
it.

- **Matching.** A target with no URI scheme and no leading `//` is a path: percent-decoded
  once, resolved against the directory of the `main` file's `path` (a leading `/` is the root
  of the request's files; `.` and `..` segments applied), and equal to one attachment's `path`
  character for character, case included. The specification's `source_target` row has the
  whole rule.
- **No match** fails the request `ATTACHMENT_MISSING` before any enrichment runs (source
  handoff: an image used as content is a required dependency). So do an empty target and one
  that climbs above the root.
- **A format the profile reads** is told by the attachment's declared media type, in any letter
  case: `image/png`, `image/jpeg`, `image/gif` (first frame) or `image/webp`. Any other is B4.
- **Registration.** Each distinct attachment an image uses is registered once, as
  `attachments/{sha256}.{ext}` in an item. A picture block per use; all uses share the one
  artifact (Canonical contract Q20).
- **Enrichment is per distinct image**, not per use: one Picture OCR item and one Picture
  Interpretation item, each naming every use in `target_refs`.
- **Not captured** (`image` `null`): a URL of any scheme, `data:` included, and B4's formats.
- **Not processed, not a failure:** an attachment no image uses, and one that only a link
  points at. A linked Markdown file is not followed.

## 5. Enrichment Methods

| Method | Markdown | Note |
|---|---|---|
| Picture OCR | `picture-ocr@1`, unchanged | It decodes any raster image |
| Picture Interpretation | Its own method package, same four outputs and output schema | See below |
| Document Summary | `document-summary@3` (#370), the version PDF uses | Its input is a docling-core document built from the parsed document's text blocks in order, so a section id is the heading block's `ref` (probe of 2026-12-05). Each heading carries its level (markdown-parse's `heading_levels`), so a section under the summary's minimum is summarized with its nearest enclosing heading (#373, content spec §3.3). Limit: a short section with no enclosing heading of a smaller level is not merged and still gets no sentences, such as `#` sections after a `#` title (the same level as the title) or `##` sections with no `#`; neither is a section under a reference list or acknowledgements, and a group still under the minimum with no enclosing heading left keeps no sentences. PDF headings all have one level in docling, so PDF summaries are unchanged |
| Formula, code, `table-status` | None | The source is already the formula's LaTeX, the code and the cells |
| d3 Quality Check | Not listed (B3) | Every OCR result is `unverified` |

**Picture Interpretation is a separate package**, not a change to `picture-interpretation@1`.
That method's prompt says the first image is the page and the second the picture, and it
labels both PNG; a Markdown image has no page. Sharing the package would tie the two
profiles' versions: a later change to the Markdown prompt would raise the package's version,
force a new `paper-pdf` version, and recompute every PDF picture (the reuse key holds the
method version). The cost is a copy of the output schema.

The completeness rule (#57 B7, #276) applies unchanged: every OCR item, every Picture
Interpretation field and the summary must have a result, and one `failed` item fails the
request, retryably only when every reason is `SERVICE_UNAVAILABLE`. B9 has nothing to judge.

## 6. Workflow

```
prepare → parse → inventory ─┬─ Picture OCR             (inference)
                             ├─ Picture Interpretation  (vlm)
                             └─ Document Summary        (summary)
                                         ↓
                                     finalize
```

- **Its own workflow**, type `markdown`. No page groups, no assemble, no check stage.
- **prepare** checks the input, the digests and the file limits. **parse** parses, resolves
  and registers attachments, and registers the parsed document. **inventory** lists the items.
  **finalize** applies the completeness rule and the status rule, maps, validates, and writes
  the content, the Processing Result (`markdown-processing-result/v1`) and the candidate.
- **Queues:** `orchestration` (the workflow, prepare, parse, inventory, finalize, reports),
  `inference`, `vlm`, `summary`. No `d3` queue.
- **Reports** keep workflow v2's four stages; parse has no progress unit. The implementation
  of ADR-0017 (#332–#335) may change what a report carries; the Markdown workflow follows it.
- **Screening** (#108) keeps its place: after inventory, before any enrichment.

### 6.1 Checked against Temporal and the cloud-native rule

| Check | Result |
|---|---|
| Payload limit (2 MB a request; a self-hosted server warns at 512 KB) | Activities pass references and digests. A document has at most about 200 outcome references |
| Event History limit (51,200 events or 50 MB; a warning at 10,240 or 10 MB) | About ten Activities and the reports, plus the summary's chunk Activities: at the 5 MB limit 691 to 1,064 over #371's shapes, Chinese the larger since a CJK character weighs 4.5 ([#394](../validation/394/README.md)); a run inline of 628 English and 956 Chinese chunks took 3,859 to 5,830 events and at most 1.67 MB (rerun at #401's method), so a plan of 1,000 chunks, the most that runs inline, takes about 6,100 ([#402](../validation/402/README.md)). A plan of more than 1,000 chunks runs them in `summary_chunks` child workflows of 1,000, one after another, at most two in #402's 5 MB shapes: at most 5,810 events and 1.65 MB a child, 130 events in the workflow (#374, measured at the former 20 MB limit, [evidence](../validation/374/README.md)) |
| Retry and redispatch | Registration is write-once; a source-caused failure is not retryable |
| Heartbeat | The OCR and VLM Activities register per item and heartbeat, as today. prepare and parse are sub-second up to 1 MB; parse takes 2.2 to 2.4 s at 5 MB, up to 10.9 s with four at once (#402, rerun at #401's method) |
| Versioning | Its own Worker Deployment, Pinned; workflow parameters come from prepare's result |
| State | None in a pod: everything is in the object store or Temporal |

Parse was measured on 2026-12-05 (markdown-it-py 4.3.0, one laptop): 0.03 s and 7 MB at
0.1 MB, 0.41 s and 65 MB at 1 MB, 2.0 s and 322 MB at 5 MB. At the 5 MB limit (#402) the
orchestration worker's peak is up to 548 MiB for one document and up to 1,285 MiB with four at once (1,146 in the rerun at #401's method; 1.6 and 5.1 GiB at the
former 20 MB limit, #374).

What the check added:

- **Parse runs on the orchestration queue with a slot cap of 4**, so waiting work shows as
  backlog; on the inference queue it would wait behind another document's OCR. A document at
  the 5 MB limit peaks at about 0.35 GiB above the idle worker in parse or finalize, so four of
  them at once need about 1.6 GiB, about 1.9 GiB with #374's margin for what a Linux container
  counts (#402); the pod stays at the 7 GiB #374 set for 20 MB until #78 sizes it. Nothing else bounds it, by choice: a lock for
  large documents would hold a slot while it waits, and a queue of their own needs another
  Deployment.
- **A profile declares its queues.** The promoter and the adoption gate wait for the declared
  queues, not a fixed five; otherwise each Markdown version runs an idle `d3` pod.
- **Markdown workers import no docling, torch or pypdfium**, held by a test; docling-core is
  allowed (the summary's input). The image is still the PDF one (§10).
- **Budgets at the image limit are measured**, not copied from `paper-pdf@1`: no timeout at
  100 images, and a worker killed mid-Activity resumes without redoing registered items.
- **Observability:** no new metric. The existing `kp_canonicalization_*` metrics take the new
  reason codes and method id; the two families are separate Deployments, told apart by the
  pod labels the cluster adds. One log line per parse: ids, counts (blocks, images, omitted
  ranges) and limitation codes. An attachment's `path` and an image's target are file names:
  they go in the error block for the Source, never in a log line or an exception's text.

## 7. Limitations declared

| Scope | Code | Meaning |
|---|---|---|
| method-level, not in the content (#516) | `EXTENDED_SYNTAX_NOT_INTERPRETED` | A2 |
| method-level, not in the content (#516) | `HTML_NOT_INTERPRETED` | A4 |
| document | `HTML_IMAGE_NOT_CAPTURED` | A5; `detail` names the lines |
| document | `REMOTE_IMAGE_NOT_CAPTURED` | B1; `detail` names the lines |
| document | `IMAGE_FORMAT_NOT_SUPPORTED` | B4; `detail` names the lines |

## 8. Limits and source failures

All reject the request with an error block whose `metadata.cause` is `source`, not retryable.
The size and image limits are the markdown family's settings (#516: defaults in the image, which a
deployment may override; `profiles/README.md` § Settings), so the table gives the defaults.
The `main` size is the user's ruling; the image values are starting values (C2), and so is the
nesting depth (set by the main line on 2026-12-07, #440, for the user to change; a constant of
`markdown-parse`, so a change is a new method version).

| Check | Limit | Reason |
|---|---|---|
| `main` encoding | UTF-8, a leading BOM allowed | `ENCODING_UNSUPPORTED` |
| `main` size | 5 MB (5 × 2²⁰ bytes, as the platform API counts its 50 MB; #402) | `SIZE_LIMIT_EXCEEDED` |
| Distinct attachment images used (attachments with equal sha256 are one image) | 100 | `IMAGE_LIMIT_EXCEEDED` |
| Pixels of one image | 20 million, a PDF page's limit | `PIXEL_LIMIT_EXCEEDED` |
| An image's target matches no attachment | — | `ATTACHMENT_MISSING` |
| A read format whose bytes are not the declared format, or raise any error while decoding | — | `ATTACHMENT_UNREADABLE` |
| Containers (block quotes and list items) nested in one another, empty ones included | 100, `metadata.limit`; `metadata.line`, the line of the container past it | `NESTING_LIMIT_EXCEEDED` |

The error block of `ATTACHMENT_MISSING` names the image's `source_target` (percent-encoded,
content spec §3.2) in `metadata.target`, cut to its first 200 characters (#440).

An empty `main` file is accepted: no blocks, and a summary with no text. Upload detection is
unchanged (#194's rule): `text/markdown` has no signature, so the declaration stands unless
the bytes begin with a type the upload detects, and prepare rejects what is not UTF-8.

## 9. Accuracy validation

Run in DEV on public or self-made documents only (data security D4).

| Category | Measure | Gold |
|---|---|---|
| Native content | Hard gate: each delivered text equals the source; no line delivered in part; none delivered twice; the body Markdown parses back to the same kinds and texts in order, with the differences the specification names (§3.2) and no other; `COVERAGE` with mutations that must fail. The CommonMark specification's examples run through parser, mapper and `COVERAGE` with no `CANONICAL_INVALID` | None |
| Picture OCR | #84's OCR measure | A checked transcript per image with text |
| `figure_type` | Accuracy against labels | A label per image |
| `description`, `caption` | Meaning errors found by a judge | Judge |
| `chart_values` | Measured when the corpus has ten charts; otherwise their count is reported | Chart values |
| Document Summary | Unsupported-statement rate, #199's method and judge | Judge |
| Consumer check | Canonical contract Q22 on the M1 document | In the contract |

Also reported: the share of documents that complete (one failed item fails a document), the
share of tables written as HTML, the share of images written as HTML, the images OCR finds no
text in, and the measured averages §10 sizes from. Gold is labelled with Fable 5.2 after the
user approves the spend; the judge is #199's, so the numbers sit beside `paper-pdf@1`'s.

## 10. Deployment and capacity

- **One Worker Deployment per profile version** (`markdown-1`), four queues, the upgrade flow
  of #178 unchanged.
- **Image.** `kp-canonicalization` is one release unit with one image (#78 C31), so Markdown
  workers ride the image that holds docling and torch. They do not import them (§6.1), so the
  cost is the image's size, not the start time. Recorded for #78 as a finding.
- **Burst** (E2, E3): 50 documents a minute for 10 minutes over all formats, Canonical within
  25 minutes. Shared resources (the company VLM's budget, `api`, the object store) are sized
  for the total. Each family's own workers are separate Deployments, so "any mix" means each
  must take the 50 alone unless #78 sets an expected ratio.
- **Cost is per image**, not per document:

  ```
  OCR pods ≈ documents in a burst × mean distinct images × seconds per image ÷ drain time
  VLM TPM  ≈ documents a minute × mean distinct images × tokens per image
  ```

  At 100 images in every document the specification cannot be met, so 100 is a ceiling for one
  document and capacity is planned from the measured mean.
- **Egress.** The company VLM gains one use, Markdown attachment images
  ([data security](knowledge-platform-data-security.md) §5). The summary's row is unchanged.
  No d3.

## 11. Release

`markdown@1` was a draft in `tests/profiles/` while it was built and validated. Its file is in
`profiles/` since #355 and is not released yet: like `paper-pdf@1`, it is released by the merge
of #186, on the user's word after the verification in the company environment (user,
2026-12-10; #532). Until then a deployment can adopt it and the file changes in place. The
adoption gate's test workflow runs a small Markdown file with one PNG attachment, so it
exercises OCR, the VLM and the summary. Since 2026-12-09 the pilot's qualification (#83) runs
its scenarios for Markdown as well as PDF.

## 12. Tickets

All are sub-issues of #312.

| Ticket | Builds | Waits for |
|---|---|---|
| #342 | The three schema items (A6) | — |
| #343 | Second profile family, admission side: workflow type by family, the gate's declared queues and check file by media type | — |
| #344 | Second profile family, canonicalization side: profile lookup and required settings by family, declared queues, promoter, release workflow and version check | — |
| #345 | The Markdown parse method: source file to parsed document (§2, §3) | #342 |
| #346 | The Markdown mapper package: content, `COVERAGE`, `ARTIFACT` | #342, #345 |
| #347 | Picture Interpretation of a standalone image | — |
| #348 | prepare, parse stage with attachments, inventory, the summary's input (§4, §8) | #345 |
| #349 | The Markdown finalize and Processing Result | #346, #348 |
| #350 | The workflow, workers, draft profile, gate check file; end to end on a local Temporal (§6.1) | #344, #347, #349 |
| #351 | Corpus and gold (§9) | — |
| #352 | The validation run and its verdict | #350, #351 |
| #353 | Burst measurement (§10) | #350 |
| #354 | Company documents in the company's DEV (D4) | #352 |
| #355 | Release of `markdown@1`, with its reader notes | #343, #352 |

## 13. What PPTX can reuse

Carried over: the second-family seams (#343, #344); a mapper as
its own package that imports `check_content` and does its own `COVERAGE` and `ARTIFACT`;
queues declared by the profile; a separate method package where a method's input differs;
source failures and limits in prepare; the shape of validation (a native hard gate, a gold or
judge per category, the completion rate); `image` `null` for what was not captured; release by
a draft pull request. Not carried over: locators, the parser, the `COVERAGE` rule, attachments.

## 14. Map disposition

The Not-yet-specified row "Markdown and PPTX processing workflows": Markdown is decided here;
PPTX left the row for #337 and #338; video stays, with no ticket.

## Sources

- Prototype and parser comparison: [#311's findings](https://github.com/davidlinnnn/data-ingestion/blob/prototype/311-markdown-canonical-content/docs/prototypes/markdown-canonical-content/FINDINGS.md)
- Canonical contract Q16, Q20, Q22, Q25 and the M1 case: [canonical contract](knowledge-platform-canonical-contract-draft.md)
- markdown-it-py presets and raw HTML: <https://markdown-it-py.readthedocs.io/en/latest/using.html>, <https://markdown-it-py.readthedocs.io/en/latest/security.html>; plugins: <https://mdit-py-plugins.readthedocs.io/en/latest/>; versions read on PyPI on 2026-12-03
- CommonMark 0.31.2 §2.1 (line endings), §4.1 (thematic breaks), §6.4 (images): <https://spec.commonmark.org/0.31.2/>
- Temporal limits: <https://docs.temporal.io/cloud/limits>, <https://docs.temporal.io/self-hosted-guide/defaults>; heartbeats: <https://docs.temporal.io/encyclopedia/detecting-activity-failures>; Worker Versioning: <https://docs.temporal.io/production-deployment/worker-deployments/worker-versioning>; separate task queues: <https://docs.temporal.io/best-practices/worker>
- Burst specification for PDF: #88; capacity model: [processing inference and capacity](knowledge-platform-processing-inference-capacity.md)
- Probes of 2026-12-03 and 2026-12-05 (token line ranges, the footnote rule, parse time, the summary's input, the decided shapes through `check_content`): recorded in #312's closing comment
