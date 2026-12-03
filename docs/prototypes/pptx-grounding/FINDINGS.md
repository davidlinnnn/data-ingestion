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
    - typed `•` bullets;
    - a hidden slide;
    - text off the slide, and text under a filled shape;
    - units and symbols such as `± 2 nm`, `350 °C`, `≤ 3%`, `3σ`.
- **Model.** Claude Sonnet 5.5 (DEV) stands in for the company VLM, with the #331 prompt.
- **Renderer.** LibreOffice 7.4.7.2, with `fonts-noto-cjk`.
- **The SCHEMA check.** It was run through a stand-in, not a real `SCHEMA` patch. Each `pptx`
  locator is validated against the proposed model. It is then replaced by a `pdf` locator, and
  `HIDDEN_SLIDE` by a listed range reason, before the package `check_content` runs (`p331.with_proposals`).

## 1. Schema: D needs no more than C

The package `check_content` rejects all four D candidates as they are, at `SCHEMA
blocks.0.locators.0`, because no `pptx` locator exists yet. With #337's two changes, all four
pass:
- the `pptx` locator, `{kind, slide, bbox?}`;
- `HIDDEN_SLIDE` as a range.

Everything else D adds is accepted by v1 unchanged:
- **Speaker notes:** `kind: "notes"` is accepted, because `kind` is a free string. `markdown: ""`
  is also accepted, which is one way to keep notes out of the concatenated body; #337 still owes
  that decision.
- **Model-read text:** a `reconstruction` enrichment with status `disputed` or `unverified`
  passes, whether it targets a block or a picture's `native_text` entry. The `check_content`
  rule that a target may be a `native_text` ref is what lets a diagram node carry a status.
  Shift runs with real `disputed` items pass.
- **Diagram node text:** it sits in the picture's `native_text`, each entry with a `pptx` locator
  and `role_uncertain: true`.
- **Chart values:** a `grid` table whose `parent` is the chart's picture block.
- **VLM tables:** a table with no `grid` plus a `table-status` enrichment, `unverified` or `disputed`.
  - `_Cell` has no bbox, so grounding a table cell needs no SCHEMA change.
  - This is the one point that had to be settled before #186, and it is.

T1's Q22 (does "stop" forbid every retry?) is answerable under D. The flow's branches are in the
picture description, and the slide 2 note is delivered.

## 2. Grounding, per delivered string

`d.py` delivers a text-layer string as source text only when it is exactly one of these, on that
slide, with whitespace ignored:
- a run of whole paragraphs of one shape;
- a table cell;
- a text a chart part holds (title, axis title, category, series name, cached value).

Anything else keeps the model's reading or the text-layer string, and carries a `disputed` status.
This is the native check of the next section. "Delivered as source" below counts every block
text, `native_text` entry and table cell that went out with no status.

| | T1 | D2 | D3 | E1 |
|---|---|---|---|---|
| strings delivered as source text | 15 | 30 | 21 | 41 |
| … of which not exactly a native run / cell | 0 | 0 | 0 | 0 |
| text blocks grounded / all | 9/9 | 13/13 | 5/6 | 17/17 |
| `native_text` entries grounded / all | 6/6 | 6/10 | 7/7 | 8/8 |
| table cells grounded / with a text layer | – | 11/11 | 9/9 | 16/16 (drawn table) |
| model-read, `unverified` (no text layer) | – | – | 1 (logo text "OPS") | 9 (screenshot table cells) |
| `disputed` | 0 | 4 (chart axis ticks) | 0 | 0 |
| #337 COVERAGE (with the rules below) | pass | pass | pass | pass |

- **D2's 4 `disputed` entries** are the chart's axis tick labels `2`, `8`, `10`, `12`. The
  renderer computes them, and the PPTX holds them nowhere. A chart picture could carry no
  `native_text` at all, since its data comes from the PPTX as a `grid` table; that is for the
  mapper (#338).
- **Negative controls.** Each one fails COVERAGE in every deck it was run on:
  - dropping the notes;
  - changing the last character of a grounded block;
  - dropping T1's `通過` entry, which is a substring of `未通過`;
  - changing D2's `3` cell, which is a substring of `p95 300`.
- **The flow diagram.** Its node texts come out as entries: `清洗`, `沉積`, `量測`, `膜厚合格？`,
  `送微影`, `剝膜重工`, `是`, `否`. That includes the diamond's text, which wraps over two lines.
- **The callout over the picture** becomes a text block of its own.
- **Typed `•` bullets** stay in the text. Automatic bullets, which the PDF draws but the PPTX
  paragraph lacks, are dropped. A glyph is removed only when the native paragraph lacks it, and
  an ASCII `-` is never treated as a bullet, so `-0.3 nm` keeps its sign.
- **The covered text** (`舊版計畫（作廢）`) is in the text layer, but no region claims it. Its 8
  characters stay orphans; none leak into another block.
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

The boxes were shifted right and down by 2–16 pt to imitate a near-miss from the model. Each
cell gives: wrong strings delivered as source text / `disputed` items.

| shift | model check (similarity ≥ 0.8; entries unchecked) | native check |
|---|---|---|
| 2–4 pt | D2 4 / 0 (axis ticks), E1 2 / 0 | 0 / D2 4 |
| 8 pt | D2 4 / 0, E1 4 / 0 (e.g. `陷集中於邊緣 5 mm`, first character lost, similarity 0.95) | 0 / D2 4, E1 2 |
| 12 pt | D2 4 / 0, E1 4 / 2 | 0 / D2 4, E1 6 |
| 16 pt | D2 6 / 0, E1 5 / 3 | 0 / D2 6, E1 8 |

T1 and D3 have no wrong strings and no `disputed` items under either check at any shift.

- **The model check lets wrong characters through without a status.**
  - A clipped or bled string stays close to the model's reading, so a threshold loose enough to
    forgive the model's punctuation misreads (#331: full-width to half-width) passes it.
  - COVERAGE then fails the whole Document: E1 at every shift, D2 at 16 pt.
- **The native check delivers no wrong string as source text at any shift.**
  - Every miss is `disputed`.
  - COVERAGE passes in every run. Its "let through by `disputed`" exception was needed in E1
    at 12 and 16 pt (2 units each); it was not exercised by a model misread, because no
    `disputed` item here held one.

So D's worst case equals C (model-read text with a status) only with the native check. This
means the worker reads every paragraph, table cell and chart text from the PPTX, more than
the three things the ruling named (`show` flags, notes, chart values). It is still a read of
python-pptx's plain fields: no layout and no ordering come from it, which is what failed in
docling's PPTX backend.

## 3. What these decks cannot show

- **SmartArt, Visio/OLE objects, EMF pictures, decks saved by PowerPoint itself, master and
  layout placeholders with inherited text:** python-pptx cannot write them, so the company
  measurement (#338) covers them. SmartArt text lives outside the slide's shape tree, so the
  native check needs it read from the diagram part.
- **Rotated text.** Its characters are right but its whitespace is not: `膜厚 (nm)` rotated 270°
  comes out as `膜厚(n m)`. It still matches because whitespace is ignored, and the delivered
  text keeps the stray space.
- **Screenshot tables:** the 9 cells are model-read, `unverified`, in `table-status`. No native
  units exist to check them against, which is the open reader question in #338.
- **The VLM-cell-box option for tables was not tried.** Splitting rows at gaps grounded every
  cell that had a text layer, 36 of 36.
- **The visibility rule** (off the slide; wholly under a later shape with a solid fill) reads
  top-level shapes only. Without it, E1 fails COVERAGE.
- **The model.** Sonnet stood in for the company VLM. The company model's boxes may be worse,
  which is what the shift runs imitate.

## 4. Handoffs

- **#337 (spec and SCHEMA):**
  - **Confirmed:** the SCHEMA change is exactly the `pptx` locator and the `HIDDEN_SLIDE` range.
  - **COVERAGE: each unit must equal one delivered string.** Containment is not enough: a substring test
    would let the `通過` and `3` controls pass, since each is part of another delivered string. The unit is a paragraph or a table cell.
    The delivered string is a cell, a `native_text` entry or a block text; it also counts when a
    block text is exactly a run of whole paragraphs and the unit is one of them.
  - **COVERAGE: do not count text that cannot be seen:** wholly off the slide, or wholly under a
    later solid-filled shape.
  - **No bullet exception is needed** once the mapper drops only glyphs the native paragraph lacks.
  - **Notes:** notes with `markdown: ""` validate today.
  - **Rule for `disputed`:** "text-layer text that is not exactly native text", not "text layer
    and VLM differ".
- **#338 (the colleague's worker):**
  - the five grounding rules above;
  - the native check for blocks, `native_text` entries and table cells;
  - chart texts read from the chart part;
  - the company measurement: delivered-as-source exactness, `disputed` rate, orphan characters,
    and the share of screenshot cells.
