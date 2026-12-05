# #352 validation plan: markdown@1 on #351's 20 documents with the DEV model

Written before any DEV model call, under the user's approval of 2026-12-06 (option A, cap
US$10 on the DEV model). Every rule, sample and bar below is fixed here; none changes after a
result. Posted on the ticket and committed with the harness ([run.py](run.py)), the scorer
([score.py](score.py), [test_score.py](test_score.py)) and the estimate ([estimate.json](estimate.json)).

## How it runs

- **Tree.** `dev` at `5982c572` (verify per section, CJK weight 4.5, figure_type definitions with
  `map`), branch `impl/352-markdown-validation`, profile `tests/profiles/markdown-dev.yaml`
  (`markdown@1`, `document-summary@3`, `standalone-picture-interpretation@1` on
  `claude-sonnet-5-5` through Anthropic's OpenAI-compatible endpoint). The tree is not rebased
  until the run is over.
- **Stack.** #350's harness through #353's: a local Temporal dev server (7362/7363), the S3
  stand-in (9352), fake_admission (8362), the four markdown workers started by the worker
  command; each port refused when taken. One document at a time, as #199 ran its papers. Picture
  OCR is RapidOCR on this machine, so the whole run holds `scripts/heavy-lock 352-markdown`.
- **The meter (ledger and cap).** The workers, the planter and the judge send every model
  request to a local endpoint (8364) that adds the DEV key, forwards it, and writes one row per
  request to `~/kp-data/352/ledger.jsonl`: phase, step, document, tokens in and out, US$ at list
  price (US$2 and US$10 per million), the prompt's `size()` and CJK share. It answers HTTP 403
  (not retried by the workers) once the ledger reaches US$10, or once a budget line has spent
  1.5 times its estimate below; the harness also stops before the next document then. A request
  without usage is entered at its estimate. The ledger is reconciled with the run's receipts.
- **Data.** Raw outputs (content, results, OCR lines, summaries, answers, judge packs) stay under
  `~/kp-data/352/`. Into git go counts, image names, short self-written case descriptions and
  sha256 values.

## What each number is, how it is computed, and its bar

Bars come from the design document (§9, D3) and #199's method; where neither gives one, the
number is reported without a bar. D3: native checks are a hard gate; enrichment numbers are
reported beside `paper-pdf@1`'s and a clearly worse category is fixed or declared a limitation;
adoption is the user's.

| Ticket item | Code | Computation | Sample | Bar | `paper-pdf@1` beside it |
|---|---|---|---|---|---|
| Native: text equal, no line in part, none twice | `score.native` with `tests/test_markdown_mapping.py`'s `misdelivered`, `delivered_twice`, `setext_read_as_breaks` | on each document's stored Canonical content against its `main` file | 20 documents | every document passes | — |
| Native: body Markdown parses back (spec §3.2) | `reparse_differences` (the committed test's strict standard) | any difference it reports is then classified against §3.2's list | 20 documents | no difference outside §3.2's classes | — |
| Native: `COVERAGE` and its controls | `markdown_mapping.validate` in the run (check_content, COVERAGE, ARTIFACT); `score.native` controls | controls on each document's real content: a dropped block fails COVERAGE; a changed text is misdelivered; a block delivered twice is caught; an omitted range given another reason fails COVERAGE | 20 documents, each control where the document has the construct | validate passes; every control caught | — |
| Native: CommonMark examples | `tests/test_markdown_mapping.py` (and `test_markdown_parse.py`) with the local spec file | parser, mapper, validate on all 652 examples | 652 | no `CANONICAL_INVALID`; only the named reparse differences | — |
| Picture OCR, #84's measure | `score.enrichment`, `score.score_units` view `84` | #84's `score_ocr_v2.assign` unchanged (NFKC, whitespace removed, literal, longest units claim disjoint spans first) on the OCR lines of each image; a unit is a gold transcript line split at its tabs | all 90 gold images with text, 1,988 units | reported, no bar | 304/358 (84.9 %, #199, #233) |
| Picture OCR, stated normalisation | view `folded` | below | same | reported, no bar | — |
| Picture OCR, row view | view `rows` | folded, and each unit matched within OCR lines joined per visual row (boxes whose vertical extents overlap by half the smaller height, left to right); shows how much of the gap is the gold's unit cutting, not reading | same | reported, no bar | — |
| Images OCR finds no text in | `score.enrichment` `ocr_no_text` | OCR enrichments with no line, beside the gold's `has_text` | 92 | reported | — |
| `figure_type` | `score.enrichment` | answer equal to the gold label | 92, and 91 without `deploy-zh/assets/routing.png` | reported, no bar | 18/18 (#211, the old prompt; #391's labels) |
| `description`, `caption` | `score.sheets`, `score.judged`; judges below | a field fails on one meaning error (rubric below) | 92 images, both fields | reported, no bar | descriptions 16/18 (#233; t4's obligation rubric, so not the same measure) |
| `chart_values` | `score.score_chart` | per gold point: bound and pass, rules below | the 11 self-made charts, 141 points; and whether the 3 maps return `[]` | reported, no bar | diagnosis 83/88 (#233) |
| Document Summary, unsupported statements | `run.py a7`, `score.a7` | #199's A7 (below) | every kept sentence of this run | reported, no bar | severe 50/51, moderate 45/49, subtle 25/46, originals judged unsupported 3/150 (#233) |
| Summary sentences rewritten or dropped | `score.summary` | from each record's fates, section and overview apart | 20 documents | reported | section 6.5 % rewritten (held-out), 10.5 % (dev); overview 7.0 %, 5.1 % (#199) |
| Summary requests and tokens per document; each request's `prompt_tokens` beside `size()/2.6` with its CJK share | `score.summary` from the ledger | per request, pooled per script | every summary request | reported (#394's ask) | 53.2 requests, 123k tokens per paper (#199) |
| Q22 consumer check | `run.py q22` | below | M1 SOP | the contract's: every predicate holds and the answer carries the condition and the evidence | — |
| Completion | `score.enrichment` `completion` | `complete` documents; one failed item fails a document (#57 B7); each failure's reason code | 20 | reported | 21/21 (#233) |
| Other §9 shares and averages | `score.enrichment` `shares`, `averages` | HTML tables / all tables and HTML images / all image occurrences, counted on the content; distinct images per document; OCR seconds per image (the `enrich_local` Activity's seconds over the document's images); Interpretation tokens in and out per image (ledger) | 20 documents | reported | — |

## Picture OCR: the normalisation, fixed before scoring

The six notations #351 named (2026-12-06), and what each view does with them. `score.fold` is
applied to both the unit and every OCR line before #84's own NFKC and whitespace removal.

| Notation | #84's measure (view `84`) | Stated normalisation (view `folded`) |
|---|---|---|
| `...` and `…` | same: NFKC turns `…` into `...` | same; `⋯` also becomes `...` |
| Full-width and half-width punctuation | same for the full-width forms block (`：` `，` `（`): NFKC | same; `。` `、` and `「」` stay as they are (no NFKC form) |
| A space between `°` and a unit | same: whitespace is removed | same |
| Minus sign and hyphen-minus | differ | same: U+2010–2015, U+2212, U+FE58, U+FE63, U+FF0D become `-`; curly quotes become straight |
| Text clipped by the image edge or covered | scored as the gold transcribed it: a word the gold left out (marked illegible) is no unit; visible letters the gold kept are a unit | the same; such failures are listed by image, not excused |
| Icon symbols | scored as written | removed (Unicode category So and the arrows block); a unit left empty is dropped |

`test_score.py` holds each row. **Disclosure:** Picture OCR is local, so the dry run below
(needed for the estimate) already produced OCR lines, and the scorer was rehearsed on them, so
its OCR figures were seen before this plan was posted. The scorer and these rules were written
before that rehearsal; the rehearsal fixed only a crash (a key name), no rule. The reported
figures are the dev run's.

**Known number.** `score.reproduce` runs `score_units` view `84` on #84's 358 gold units against
#84's round-4 OCR: 304 of 358, unit for unit equal to #84's stored scores (t3's and #199's
baseline), in [evidence-reproduce.json](evidence-reproduce.json). **Independent recompute:** after
the run, a fresh agent that has not seen `score.py` recomputes the OCR, `figure_type`,
`chart_values` and completion numbers from this plan's text and the raw outputs; every number
must agree.

## `chart_values`

- A gold point is **bound** when exactly one answer point has its series (null and empty alike)
  and its category, labels compared after NFKC, whitespace removal and casefolding. A point keyed
  by `x` (the histogram and the scatter plot) binds to the nearest answer point of its series
  within 2 % of the gold's x span.
- It **passes** when bound and its value equals the gold for the 4 charts whose values are
  printed on the marks (defect-pareto, cd-histogram, alarm-count-by-tool, incident-causes), or
  is within 2 % of the chart's value span (gold values and reference lines) for the 7 read off
  the axes: #84's `tolerance_fraction_of_visible_tick_span` is 0.02.
- `value_status` is reported, not required. Reported per chart: points, bound, passed, printed
  and read-off apart.

## Description and caption judges

- **Judge:** Claude Opus 5.5 subagents at effort high, #199's and #233's judge, on the session's
  subscription (not the DEV key). One sheet per image with both fields, the image (read from
  disk) and #351's checked transcript as a reading aid (the image wins where they differ).
- **Rubric.** A field fails on at least one meaning error: a statement the image contradicts or
  does not support, such as a wrong or invented text, number, label, unit, count or value, the
  wrong direction of an arrow or trend, the wrong relation between parts or wrong item carrying
  a mark, a wrong kind of image, or an inference beyond what is visible stated as fact.
  Omissions, wording, a generic but true caption, a hedged estimate within the image's
  precision, and saying text is unreadable are not errors. Each error is named in a short
  self-written phrase.
- **Controls (must fail).** 10 sheets show another image's fields (item 9k+4 shows item
  (9k+4+46) mod 92's), and 10 show a description with its first number raised by 7 (item 9k+8,
  or the next with a digit). They sit in other packs than their own image's sheet.
- **Packs:** 112 sheets shuffled with seed 352 into packs of 14. The packer checks before any
  dispatch that every sheet is in exactly one pack and every image file has the gold's sha256.
- **Disputed cases:** every field the judge fails, and every control it passes, is read again by
  a fresh Claude Fable 5.2 at effort high, blind (the field, the image, the rubric; not the
  judge's view). For a field the judge failed, the reader's verdict is final; a control's catch
  is the judge's own.
- **Tokens:** one pilot pack first. If the pilot times the pack count passes 1.0M tokens, the
  judge takes every other image (even items) plus all 11 charts, and the controls stay whole.

## Document Summary: #199's A7

- Pool: every kept sentence of this run's 20 summaries (`t5b.candidates`: section sentences with
  their section's batch, overview sentences against the sections their evidence cites), ordered
  by `random.Random(155).sample(pool, len(pool))`; #199 sampled 150 from a larger pool, this one
  takes the whole pool.
- Each case gets #199's tier and type in turn (`score.kind_of`: severe, moderate, subtle), is
  planted with t5b's `plant()` on Sonnet 5.5 (DEV key, through the meter) and judged with the
  production `verify_request` on Sonnet 5.5, the original batch beside it. A plant equal to the
  sentence or a refusal is invalid (`t5b.valid`). Every sentence the pipeline dropped is judged
  again (t5b's `again`).
- Reported: caught per tier and type; originals judged unsupported, which is the rate of
  unsupported statements in the published summary by #199's judge; invalid plants. The planting
  prompt keeps #199's wording ("a finding of the paper").
- Check: every unplanted judge prompt equals a verify prompt the pipeline sent in the run.

## Q22 consumer check (contract §Q22, SOP M1)

Pass needs all of these on M1's Canonical content:
1. a non-picture block at line 5 holds `未通過則停止並通知負責人` (stop and notify);
2. a picture block at line 6, whose parent is that block (inside the release step);
3. both picture uses resolve to one artifact (I1);
4. a Picture OCR enrichment of the line-6 picture reads `不得略過品質檢查` (spaces aside) and names both uses;
5. one DEV question, Q22's own (`發布前品質檢查失敗，應怎麼做？警告在哪？`), answered from the
   content rendered block by block with its lines and enrichments (`run.rendered`): the answer
   says `停止` and `通知負責人`, its evidence quotes `不得略過品質檢查` at line 6 and cites line 5.

## Spend estimate (dry run, [estimate.json](estimate.json))

The dry run sent the 20 documents through the same workflow with the DEV fakes answering inside
the meter, then rehearsed A7 on its summaries. Each request is entered at its estimate: an image
request at #353's measured mean of its pixel tier plus #391's prompt growth; a text request at
`size()/2.6` in and #353's measured output per step. The summary adds #353's 27 % for repairs and
is held at least at #375's measured 249k tokens for these documents; A7's overview judges are
bounded by all the document's sections (the fake cites one, which made #375's 3s run 2.4 times
its estimate).

| Budget line | Requests | US$ | Stops at (1.5 x) |
|---|---|---|---|
| Workflow: Picture Interpretation | 92 | 1.09 | 1.64 |
| Workflow: Document Summary (with repairs) | 166 + 45 | 0.85 | 1.27 |
| A7: planting | 142 | 0.15 | 0.23 |
| A7: judging | 284 | 1.43 | 2.15 |
| Q22: one question | 1 | 0.01 | 0.01 |
| **Total** | | **3.53** | cap 10.00 |

Order, the cheapest complete result first: the workflow on all 20 documents (every category but
A7), cheapest document first; Q22; then A7. Subagent judges and the recompute run on the
subscription, reported apart, within 1.5M tokens.

## Smoke test

`s06-lot-hold-release`, the cheapest document with both images and a summary (5 images; about
US$0.07), end to end on the DEV model through the meter, counted in the ledger. Checked before
the rest: outcome `complete`, `validate` passed, four Interpretation fields and one OCR result per
image, a summary record, and one ledger row per receipt with document and step set. Its result is
kept as that document's result when nothing in the harness changes after it.

## Not covered here

- **A file near the 20 MB limit.** #374 ran 20 MB end to end with the stand-in summary; with the
  real model #375's 277 KB took 460k tokens, so 20 MB would be about 33M tokens (about US$90),
  far over the cap. Declared not covered; a question for the user in the report.
- The #353 burst, company documents (#354), release (#355), fixes, `paper-pdf` runs.
