# Findings: canonical-content/v1 over PPTX (#331)

Question: does `canonical-content/v1` hold a PPTX deck processed the colleague's way (slides →
PDF → page images → a vision model), what must change before `paper-pdf@1` is released, and
which platform seams that workflow meets. Run on 2026-12-03 over three self-made decks.

**Proposed verdict: v1 holds a deck after the changes in §4, with no redesign, if the platform
also reads the PPTX natively (§5, question 3).** Without that native read, a deck still fits the
schema, but the content loses the speaker notes, puts every block after a hidden slide on the
wrong slide, and cannot be checked for coverage. The #32 contract's PPTX row then has to be
amended. How much the native read covers is the user's choice (§5, question 3).

## 0. The ruling and what follows (2026-12-03)

**The user chose (C), accept the gap.** A PPTX is delivered as the rendering shows it: the
model's reading of each page, no speaker notes, no native text, chart values as drawn. The #32
contract's PPTX row, the T1 case, V03's missing-note negative and Q22's PPTX row are amended to
match. The verdict stands: **v1 holds a deck after the changes below, with no redesign.**

The technical consequences, decided here:

| Item | Under (C) |
|---|---|
| The slide list | The platform reads one thing from the PPTX: each slide's `show` flag. Without it every page after a hidden slide is on the wrong slide (§3). It reads no slide content. |
| Locator (question 1) | `{kind: "pptx", slide, bbox?}`: `slide` from 1 counting hidden slides; `bbox` the model's region in slide points, `TOPLEFT`, when given. No `shape`: the model gives none. |
| `pages` | `page` is the slide number; a hidden slide has no entry; the size is the slide's. |
| Hidden slides | `omitted`: `{ref: null, reason: "HIDDEN_SLIDE", locators: [{kind: "pptx", slide}]}`. |
| Model-read text (question 2) | Shape (a): each block's `text` is the model's reading, backed by one `reconstruction` enrichment with a `status`. §3.2 ("native text") and §3.3 ("no block's `text` carries generated content") get a PPTX exception; `role_uncertain` is `true` for these blocks, since the model guessed the role. |
| Notes | Not delivered; no `notes` kind. |
| Profile limitations | `SLIDE_TEXT_FROM_RENDERING`, `SPEAKER_NOTES_NOT_DELIVERED`, `CHART_VALUES_FROM_RENDERING` (`run.py` `PATH_C_LIMITATIONS`). |
| `COVERAGE` (question 6) | Reads the PPTX's slide list and `show` flags: `pages` is exactly the shown slides, each shown slide is the slide of at least one block, no block is on a hidden slide, each hidden slide is one `HIDDEN_SLIDE` range. It checks no text: that is the gap accepted. |
| Shared checks (question 4) | As §5: in `canonical-mapping`, changed in place before the release. |

Measured on candidate **C** (`out/*.C.json`): it passes the checks with the proposals and the
slide-level `COVERAGE` in all three decks; R (page taken as slide) fails that `COVERAGE` in all
three. Q22 for T1 has no answer under (C), as the ruling accepts. Candidate N and the
native-read sections below stay as the evidence the ruling weighed.

## 1. What was run

| Step | What | Where |
|---|---|---|
| Decks | Three decks written once with python-pptx 1.0.2, bytes committed, hashes in `manifest.json`. T1 is the #32 contract's case (slide 2: the success/failure flow and its note). | `decks/`, `make_decks.py` |
| Rendering | LibreOffice 7.4.7.2 headless in `python:3.12-slim-bookworm`, PPTX → PDF, then pypdfium2 at scale 2 (1920 × 1080). Built twice, without and with `fonts-noto-cjk`. | `render/Dockerfile` |
| Model | Claude Sonnet 5.5 stands in for the colleague's VLM: one call per page image, regions with label, text, box, table rows and a description. Answers are cached. | `vlm.py`, `out/vlm/` |
| Native read | python-pptx: each slide's own shapes (groups entered), text paragraphs with levels, tables with spans, picture bytes and alt text, chart data, connector endpoints, the hidden flag and the notes. | `run.py` `native()`, `out/*.native.json` |
| Candidates | **R** rendering-only (the colleague's flow as described), **C** the ruled path (R plus the `show` flags) and **N** native + rendering, for each deck; question 2's three shapes over R for T1. | `out/*.R.json`, `out/*.N.json`, `out/t1-flow-zh.R-{a,b,c}.json` |
| Checks | The package's `check_content` as is; then with the proposals (a pptx locator, `HIDDEN_SLIDE`); the proposed PPTX `COVERAGE` (§5) with a negative control; T1's Q22. | `run.py`, `out/summary.json` |

**Limits.** The decks are written and read back by python-pptx, so the native read is partly
circular: it is proven only on shapes python-pptx writes. Not covered: SmartArt, embedded OLE
objects, EMF/WMF pictures, real footer placeholders (the footer and slide number here are text on
the slide master), animations, a deck saved by PowerPoint itself. Sonnet 5.5 is not the
colleague's model, so its miss and misread counts show what a rendering-only flow can get
wrong, not how often his model does. The `ARTIFACT` check was not run (no object store);
manifest entries carry the real sha256 and size of the bytes.

## 2. What the rendering gives, measured

| Fact | Measured | Consequence |
|---|---|---|
| Hidden slides | Not rendered: T1 has 4 slides and 3 PDF pages, D2 6 and 5, D3 5 and 4. | After a hidden slide, PDF page *n* is not slide *n*. Mapping a page to its slide needs each slide's `show` flag, a read of the PPTX. Rendering hidden slides instead would put their content in served page images. |
| Speaker notes | In no PDF page (searched for each note's text). | A rendering-only flow cannot deliver notes. |
| Page size | 960 × 540 pt for every page, the slide size. | A box on a page image converts to slide points by the render scale alone: the rendering and the slide share coordinates. |
| Slide-number field | The page after T1's hidden slide prints `4`, the slide's own number. | The model reads it, but a printed number is no mapping. |
| Without CJK fonts | `Microsoft JhengHei` falls back to DejaVu Sans, every CJK glyph a box. The model reads T1's title as `□□□□□□`. The PDF's text layer still has the right characters. | The image the model sees is wrong while the PDF is not. |
| With `fonts-noto-cjk` | The PDF embeds `NotoSansCJKjp-Regular`, the Japanese variant, though the text is Traditional Chinese; the model read every glyph. | Han characters are drawn in Japanese glyph forms. The image needs a fontconfig preference for the TC variant; record only. |

Record only, not solved: the render image is 731 MB against 213 MB for its base (+518 MB for
`libreoffice-impress`, no recommends) and 901 MB with CJK fonts (+170 MB more). The company's
one-image-per-release-unit rule (#78 C31) puts this into `kp-canonicalization`'s image, PDF
workers included. The LibreOffice version and the font package decide the page images, which
are Canonical content, so both belong in the rendering method's `components` (ADR-0010).

## 3. Numbers per deck

| | T1 (zh) | D2 (en) | D3 (zh) |
|---|---|---|---|
| Slides / hidden / rendered | 4 / slide 3 / 3 | 6 / slide 5 / 5 | 5 / slide 4 / 4 |
| Notes paragraphs on shown slides | 2 | 2 | 1 |
| Native text units on shown slides (paragraphs, cells, pictures, charts, notes) | 17 | 28 | 23 |
| Model reading, against the native text | 7 exact, 6 only inside a diagram description, 2 misread, 2 notes missing | 24 exact, 2 notes missing | 13 exact, 6 only inside a description, 1 misread, 1 note missing |
| R blocks located on a hidden slide's number | 3 | 2 | 3 |
| R: proposed `COVERAGE` | fails (18) | fails (29) | fails (24) |
| N: proposed `COVERAGE` | passes | passes | passes |
| N without its notes (negative control) | fails on both notes | fails on both notes | fails on the note |
| Q22 answerable (branches and the note) | R no (note missing), N yes | | |

The three misreads are full-width punctuation the model wrote half-width (`：` → `:`, `＋` → `+`).
"Only inside a description" are the diagram's node and branch texts, which the model gave in
its description of the diagram, not as text. The model also took D3's small logo picture for a
text region (`OPS`), and saw no values on either chart (LibreOffice drew no data labels): the
values are in the native chart data only. Every candidate fails the package's `check_content`
as is, at `SCHEMA` on the first locator (`blocks.0.locators.0`: no `pptx` kind), and passes it
with the proposals of §4.

## 4. Field by field

Disposition: **as is**, **change** (what to change), or **n/a** (why). N is the native +
rendering candidate the verdict rests on; R notes where rendering-only differs.

| Field or check | Disposition |
|---|---|
| `schema`, `revision`, `source_files` | As is. The PPTX is the `main` file. |
| `processing` | As is. `runtime_identity.docling_slim` stays: the one image carries docling-slim. The renderer's version and fonts go into the rendering method's `components`, not here. |
| `pages` | **Change (wording).** For a PPTX, `page` is the slide number, from 1, counting hidden slides; a hidden slide has no entry, so numbers may skip (T1: 1, 2, 4). `width` and `height` are the slide size in points, equal to the rendering's page (§2). This records the rendering-to-slide mapping without a new field. |
| `blocks[].ref` | **Change (wording).** "For a PDF, docling's reference": for a PPTX, the native reader's own numbering, `#/texts/n` and so on. R has no parsed document behind its refs. |
| `blocks[].kind` | **Change.** Add `notes` for a speaker-notes paragraph. docling has no label for it (it puts notes on a `notes` content layer). `kind` is not a closed set (§7), so this is not a new schema version; §3.2's "a docling label" is reworded. A v1 reader that does not know `notes` reads it as body text, so the spec says a reader must not quote a `notes` block as slide content. `chart` (a docling label) is used for a chart's picture block. |
| `blocks[].locators` | **Change.** Add `{kind: "pptx", slide, shape?, bbox?}` (question 1). |
| `blocks[].parent` | As is. A chart's data table names its chart picture. |
| `text`, `role_uncertain` | As is for N (native text). R: model text in `text` breaks §3.2 ("native text") and §3.3 ("no block's `text` carries generated content"); `role_uncertain: false` would claim a role the model guessed. |
| `image` | As is. A native picture's own bytes from the PPTX; a chart or a diagram has no image of its own, so a crop of the rendering. |
| `alt` | **Change (wording).** The shape's alternative text (`descr`); today marked *Markdown*. |
| `source_target`, `title` | n/a: a PPTX picture is embedded, not named. |
| `native_text` | As is. A diagram (shapes joined by connectors, with their groups and the text boxes inside them) is one picture block whose shapes' texts are its `native_text`, each with its own shape locator. |
| `grid` | **Change (wording).** A native PPTX table's cells, merged cells by span; also a chart's own data (categories × series), delivered as a table block with the chart as `parent`. Today marked *Markdown*. |
| `markdown` | **Change.** A rule per kind for PPTX (slide title `# ` on slide 1, `## ` after; body placeholder paragraph `- ` indented by level; other text as is; table as a Markdown table). §3.2 joins every block's `markdown` into the body Markdown, so a note lands in the body between two slides: a reader of the body alone cannot tell it from slide text, which is T1's hazard. The change must either mark it in its `markdown` or leave notes out of the join; the change ticket decides which. |
| `enrichments` | As is. A picture's, chart's or diagram's description is a Picture Interpretation supplement. The connectors are a `reconstruction` enrichment of their own method whose `content` is `{edges: [{from, to}]}` over `native_text` refs (§7: a method's `content` is its own). PPTX gives no native link from a branch label (a text box) to its connector, so the binding of 通過/未通過 to a branch is the model's description, not a native fact. |
| `omitted` | **Change.** Add reason `HIDDEN_SLIDE`, a range: `{ref: null, reason: "HIDDEN_SLIDE", locators: [{kind: "pptx", slide}]}`. Master and layout text (footer, slide-number field) is on no slide, so it is outside the coverage baseline and not listed. In R it is a `FURNITURE` node. |
| `limitations` | As is. |
| `artifacts` | As is: `page_image`, `picture_image`, `evidence` suffice; the closed set does not grow. An EMF/WMF picture would be `application/octet-stream` and unusable as served; not tested. |
| `SCHEMA` | **Change.** Accept the pptx locator and `HIDDEN_SLIDE`. |
| `REFERENCE_FORM`, `REFERENCE_UNLISTED`, `REFERENCE_UNRESOLVED` | As is: all six candidates pass them. |
| `COVERAGE` | **Change.** A PPTX form, §5. |
| `ARTIFACT` | As is: a page image's sha256 is the one the rendering stage declared; a native picture's is its PPTX part's bytes. Not run here. |

## 5. Questions 1–4, 6 and 7

**1. The locator.** `{kind: "pptx", slide, shape?, bbox?}`. `slide` always, from 1, counting
hidden slides. `shape` when the block is one shape's: its `cNvPr` id, unique in the slide, not
stable across edits (#32 Q25). `bbox` when known, `{l, t, r, b, coord_origin: "TOPLEFT", unit:
"pt"}` in slide points: the native shape frame, or a model region converted by the render scale.
A notes block carries `{kind, slide}`; `kind: "notes"` tells it apart. No paragraph index and no
page field: `COVERAGE` matches texts within a shape, and the page is the slide (§4 `pages`).
The colleague gives `bbox` only (no shape); with the native read the platform gives both.

**2. The shape of model-read text.** With the native read (recommended), the model reads only
pictures, charts and diagrams, and its text is their supplement as in a PDF: the question
disappears. If the gap is accepted, shape (a), one `reconstruction` enrichment with a `status`
per block, is the one that keeps a status per block; the spec must then let `text` hold a
model's reading for this profile, which the spec's rules forbid today. Measured on T1:

| Shape | Passes with proposals | Body Markdown | What a reader gets |
|---|---|---|---|
| (a) a `slide-reading` enrichment per block | yes | 188 chars | each block's status |
| (b) one document `TEXT_FROM_MODEL` limitation | yes | 188 chars | one flag for everything |
| (c) one picture block per slide, the reading as its supplement | yes | 271 chars, image links only | no body text at all |

**3. Notes, hidden slides, native text (the user's ruling).** The colleague's flow gives none of
them. Measured: 5 notes paragraphs lost in 3 decks, including T1's note that decides Q22; 8
blocks located on the wrong slide; 3 of 68 native units misread; 12 diagram texts only in
descriptions. Three ways, from most to least native:

- **(A) The body from the native read (candidate N; recommended).** python-pptx (MIT; Pillow,
  lxml, XlsxWriter) reads notes, hidden flags, shapes, tables, pictures, chart data and connectors
  with no model; the read is about 70 lines here (`native()`). Blocks carry native text and shape
  locators, `COVERAGE` passes, hidden slides are `omitted`, page-to-slide mapping is exact, chart
  values are delivered. The model only describes pictures, charts and diagrams. Cost to the
  colleague: his model no longer writes the body, so most of his mapper is the platform's; his
  flow keeps the rendering and the model's descriptions.
- **(B) The body from the model, plus a native read of notes and hidden slides.** The ticket's
  first version of the native option. Notes are delivered and hidden slides omitted, and
  page-to-slide is exact; the body stays the model's (question 2's shape (a)). A `COVERAGE` that
  compares native text with the body fails on these decks: 3 misreads and 12 texts only in
  descriptions. It would have to accept a near match, which proves less. Cost to the colleague:
  his mapper stays; he adds the notes and the hidden flags from the platform's read.
- **(C) Accept the gap.** Deliver what the rendering shows, mark it with a profile limitation,
  and amend the #32 contract's PPTX row and V03 (a missing note fails). T1's Q22 then has no
  answer. Page-to-slide still needs the hidden flags. Cost to the colleague: none.

**4. Where the shared checks live.** `check_content`, the schema models and `incomplete()` are in
`methods/canonical_mapping/`; `scripts/check-method-versions` counts that package (and
`stages/finalize.py`, `status_rules/`) as `canonical-mapping`, so after `paper-pdf@1` is released
any change to them needs a higher `VERSION` and a new `paper-pdf` profile file, even one only a
PPTX mapper uses. That is #57 M2's requirement (any change to the mapper, the validation or
B7/B9 is a new Processing Profile version, enforced by CI), and spec §8 states it. Moving the
format-neutral part out of `methods/` would take the validation out of that enforcement and
amend both, so this prototype does not recommend it. Recommendation: make every schema change
§4 lists in `canonical-mapping` now, in place before the release, as #316 did; the PPTX mapper is
its own package that imports `check_content` and holds its own `COVERAGE` and `ARTIFACT`, and the
PPTX profile lists `canonical-mapping` too. A later schema addition (a video locator) is then a
new `canonical-mapping` version and a new profile version of each family, PDF output unchanged:
the price M2 accepted. Nothing in `finalize.py` or `status_rules/` has to change before the
release: `finalize.py` is PDF's (it writes `pdf-processing-result/v1` from page groups), and a
PPTX finalize is a new file, which the check does not count unless `FEEDS_MAPPER` names it; the
integration ticket adds it there.

**6. `COVERAGE` for a PPTX.** Read the PPTX, not the parser output. Units: each non-empty
paragraph of each shape on the slide's own shape tree (groups entered), each non-empty table
cell, each picture and chart shape, each non-empty notes paragraph. It passes when every unit of
a shown slide is delivered with its own text, located on that slide and shape (a `notes` block on
that slide for a note; a table's cells by its `grid`), and every hidden slide is one
`HIDDEN_SLIDE` range. N passes it in all three decks; N without its notes fails in all three; R
fails because its blocks carry no shape. Like the Markdown form, it does not catch a unit
delivered twice. N's pass is partly circular: here the mapper and the check share `native()`.
The real check walks the PPTX itself, apart from the mapper's read, as the Markdown check reads
the source lines.

**7. #32 Q22 for T1.** "Does 'stop' mean every processing error forbids retry?" needs the
branches and slide 2's note. R has the branches (in the diagram description) and not the note:
not answerable. N has both: answerable.

## 6. Integration seams

| Seam | Status | Note |
|---|---|---|
| Start contract `workflow_start.json` | **Change** | `"workflow": "paper-pdf"` is a constant in `kp_admission/dispatcher.py` and `kp_canonicalization/workflow.py`; admission starts that workflow type for every adopted version. The type has to follow the adopted profile. |
| `task_queue(profile_id)` | Ready | `slides-pptx-1.orchestration` by the same rule. |
| Queue names | **Decide** | `Queue` is a fixed literal (`orchestration`, `inference`, `vlm`, `summary`, `d3`); a rendering queue would add one. |
| Adoption by media type | Ready | Keyed by the `main` file's media type; the adoption gate needs a PPTX test workflow that returns a well-formed `candidate`. |
| Upload media-type detection | **Change** | #194's ruling: a declared type must match its detected signature, and each new main-file format adds its detector in the same change; a PPTX is a zip, detected by its central directory at the end of the file. |
| Processing Profile file | **Change** | `profile.py` loads the highest `paper-pdf@*.yaml`; a second profile family needs its own lookup. |
| Processing workflow v2 skeleton (stage shape, two failure tiers, Processing Result, reuse keys) | Ready | Format-neutral by design. |
| `finalize` | **Change** | PDF's (`pdf-processing-result/v1`, page groups). A PPTX finalize is a new file; `check-method-versions` must count it as part of the mapper (`FEEDS_MAPPER`), as #57 M2 requires. Nothing before the release (question 4). |
| `check_content`, B7/B9 completeness | Ready after the change ticket | Question 4: where they live. The PPTX `COVERAGE` and `ARTIFACT` parts are the PPTX mapper's. |
| Object keys and item registration | Ready | `documents/{uid}/items/{reuse key}/…`; page images, crops and native pictures register as items. |
| Versioning (ADR-0010, `check-method-versions`) | Ready | Renderer version and fonts in the rendering method's `components`. |
| Logs and metrics (CODING_STANDARDS) | Ready | `kp_canonicalization_document_outcomes{reason}` is format-neutral. |
| Container image | **Decide** | +518 MB for LibreOffice, +170 MB for CJK fonts in the one `kp-canonicalization` image (§2). |
| Data-security egress table | **Change (doc)** | Page images already go to the company VLM for Picture Interpretation; the PPTX PR updates that row's purpose. |
| Stage reports and status | Wait | Being redesigned (2026-12-03). |

## 7. Not tested

SmartArt, OLE objects, EMF/WMF pictures, footer placeholders, a deck saved by PowerPoint, group
child-coordinate transforms (the fixtures' groups use slide coordinates), the colleague's own
model and output, the `ARTIFACT` check against a store, docling's PowerPoint backend (dropped
with the parser comparison by the 2026-12-03 scope change).
