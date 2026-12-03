# Findings: path D on self-made decks (#339)

Throwaway prototype. Question: does `canonical-content/v1` hold a deck processed by path D, and
does the grounding hold on enterprise-style slides? Path D is the user's 2026-12-03 ruling:
- the VLM gives the layout;
- each region's characters come from the LibreOffice PDF's text layer;
- notes, `show` flags and chart values come from the PPTX.

Every number below is in `out/summary.json`, and `d.py` rebuilds it.

## Inputs

- **Decks.** Four self-made decks; their hashes are in `manifest.json`.
  - The three #331 decks (`t1-flow-zh`, `d2-review-en`, `d3-deploy-zh`) and their cached model answers.
  - `e1-fab-zh`, written by `make_enterprise.py` in the ways enterprise decks are often built:
    - a table drawn from rectangles, one text per cell;
    - a table pasted as a screenshot;
    - a process flow drawn from grouped shapes, connectors, a decision diamond and branch labels;
    - a callout over a picture;
    - rotated and overlapping text boxes;
    - a hidden slide;
    - text off the slide, and text under a filled shape;
    - units and symbols such as `± 2 nm`, `350 °C`, `≤ 3%`, `3σ`.
- **Model.** Claude Sonnet 5.5 (DEV) stands in for the company VLM, with the #331 prompt.
- **Renderer.** LibreOffice 7.4.7.2, with `fonts-noto-cjk`.

## 1. Schema: D needs no more than C

The package `check_content` rejects all four D candidates as they are, at `SCHEMA
blocks.0.locators.0`, because no `pptx` locator exists yet. With the two #337 changes, all four
pass:
- the `pptx` locator, `{kind, slide, bbox?}`;
- `HIDDEN_SLIDE` as a range.

Everything else D adds is accepted by v1 unchanged:
- **Speaker notes:** `kind: "notes"` is accepted, because `kind` is a free string. `markdown: ""`
  is also accepted, which is one way to keep notes out of the concatenated body; #337 still owes
  that decision.
- **Model-read blocks:** a `reconstruction` enrichment with status `disputed` or `unverified`
  passes. A shift run produced real `disputed` blocks, and that content passes.
- **Diagram node text:** it sits in the picture's `native_text`, each entry with a `pptx` locator
  and `role_uncertain: true`.
- **Chart values:** a `grid` table whose `parent` is the chart's picture block.
- **VLM tables:** a table with no `grid` plus a `table-status` enrichment.
  - `_Cell` has no bbox, so grounding a table cell needs no SCHEMA change.
  - This is the one point that had to be settled before #186, and it is.

T1's Q22 (does "stop" forbid every retry?) is answerable under D. The flow's branches are in the
picture description, and the slide 2 note is delivered.

## 2. Grounding: per block, not per page

| | T1 | D2 | D3 | E1 |
|---|---|---|---|---|
| text blocks | 9 | 13 | 6 | 17 |
| grounded, exactly a run of one shape's paragraphs | 9 | 13 | 5 | 17 |
| no text layer, model-read `unverified` | 0 | 0 | 1 (logo text "OPS") | 0 |
| bleed / clip | 0 | 0 | 0 | 0 |
| table cells with a text layer, grounded | – | 11/11 | 9/9 | 16/16 (drawn table) |
| screenshot table cells, model-read | – | – | – | 9 |
| #337 COVERAGE | pass | pass | pass | pass |

- **Exactness.** "Exact" means the block's text equals a run of whole paragraphs of one shape.
  Whitespace and a typed leading bullet are ignored. This is the per-block test #331's 59/59 did
  not make.
- **Negative controls.** Both fail COVERAGE in all four decks, as they should:
  - dropping the notes;
  - changing one character of a grounded block.
- **The flow diagram.** Its node texts come out as `native_text` entries: `清洗`, `沉積`, `量測`,
  `膜厚合格？`, `送微影`, `剝膜重工`, `是`, `否`. That includes the diamond's text, which wraps
  over two lines.
- **The callout over the picture** becomes a text block of its own.
- **The covered text** (`舊版計畫（作廢）`) is in the text layer, but no region claims it. Its
  8 characters stay orphans; none leak into another block.
- **The off-slide text** is not in the text layer at all.

### Rules the grounding needed

Each rule below was found by a failure on these decks.

1. **Drop pdfium's generated spaces** (`FPDFText_IsGenerated`). pdfium inserts a space between
   separate text runs, such as `92.3% （`. Keep the slide's own spaces.
2. **Spaces and line breaks follow the previous character's region.** Without this, every space
   is lost (`Platformteam,Q4`).
3. **Split a text-layer line at a gap wider than 1.2 line heights.** Two shapes on one row share
   a text-layer line with no separator: `環境負責人核准`, or `清洗沉積量測膜厚合`. A word space
   measured about 9 pt; the gap between cells, 130 pt or more.
4. **Join lines wrapped inside one box** (the next line starts within half a line below and
   overlaps it across). Join them without a space when either side is CJK.
5. **Assign a character to the nearest region within 12 pt** (0 when it is inside the box, the
   smallest box on a tie), not only to boxes that contain it.

### The consistency check must compare with the native text, not with the model's reading

The boxes were shifted right and down by 2–16 pt to imitate a near-miss from the model. The table
counts what each check delivers.

| shift | check against the model's reading (similarity ≥ 0.8) | check against native paragraphs |
|---|---|---|
| 2–4 pt | all exact | all exact |
| 8 pt | E1: 1 clipped block delivered as source text (`陷集中於邊緣 5 mm`, first character lost; similarity to the model 0.95) | E1: that block is `disputed`, model's reading kept |
| 12 pt | E1: 1 bleed, 2 clips delivered | E1: 5 `disputed` |
| 16 pt | D2: 1 bleed, 1 wrong; E1: 1 bleed, 3 clips | D2: 2 `disputed`; E1: 7 `disputed` |

- **The model-reading check lets wrong characters through without a status.**
  - A clipped or bled block stays close to the model's reading, so any threshold loose enough
    to forgive the model's punctuation misreads (#331: full-width to half-width) passes it.
  - Only COVERAGE stops it, by failing the whole Document.
- **The native-paragraph check avoids that.**
  - It keeps grounded text only when it equals a run of whole paragraphs of one shape on that
    slide.
  - Every miss becomes a `disputed` block that carries the model's reading.
  - COVERAGE passes in every shifted run, and its "let through by `disputed`" exception was
    never used.

So D's worst case equals C (model-read text with a status) only with the native check. The
worker has the PPTX, so the check costs one python-pptx read it already makes for notes.

## 3. What these decks cannot show

- **SmartArt, Visio/OLE objects, EMF pictures, decks saved by PowerPoint itself, master and
  layout placeholders with inherited text:** python-pptx cannot write them, so the company
  measurement (#338) covers them.
- **Rotated text.** Its characters are right but its whitespace is not: `膜厚 (nm)` rotated 270°
  comes out as `膜厚 (n m)`. COVERAGE passes because it ignores whitespace. The delivered text
  keeps the stray space.
- **Screenshot tables:** the 9 cells are model-read, `unverified`, in `table-status`. No native
  units exist to check them against, which is the open reader question in #338.
- **The VLM-cell-box option for tables was not tried.** Splitting rows at gaps grounded every
  cell that had a text layer, 36 of 36.
- **The visibility rule** (off the slide; wholly under a later shape with a solid fill) reads
  top-level shapes only.
- **The model.** Sonnet stood in for the company VLM. The company model's boxes may be worse,
  which is what the shift runs imitate.

## 4. Handoffs

- **#337 (spec and SCHEMA):**
  - Confirmed: the SCHEMA change is exactly the `pptx` locator and the `HIDDEN_SLIDE` range.
  - COVERAGE needs two additions:
    - ignore a typed leading bullet;
    - do not count text that cannot be seen: wholly off the slide, or wholly under a later
      solid-filled shape.
  - Notes with `markdown: ""` validate today.
- **#338 (the colleague's worker):**
  - the five grounding rules above;
  - the native-paragraph consistency check, not a similarity threshold against the model;
  - the company measurement: per-block exactness, `disputed` rate, orphan characters, and the
    share of screenshot cells.
