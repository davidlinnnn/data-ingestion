# #400 validation plan: time axes in `chart_values`, measurements in `description`

Written before any DEV model call. Every sample, rule and bar below is fixed here; none changes
after a result. Committed with the harness ([run.py](run.py)), the held-out generator
([make_heldout.py](make_heldout.py)) with its gold ([heldout/](heldout/)) and the estimate
([estimate.json](estimate.json)), and posted on the ticket.

## The rule being tested

Both Picture Interpretation packages (`picture-interpretation`, `standalone-picture-interpretation`)
get the same two changes in their prompt (and, for the first, in the `category` and `x` field
descriptions of the schema, which carry the `ROLES` text):

1. **Which position axis is numeric.** `x` holds a number only when the axis's tick labels are
   plain numbers, years included (`2020`, `2021`), also under bars. Any other tick label keys
   the point by `category`, exactly as printed: times (`00:00`), dates (`2025-03-01`, `03/02`),
   months, weekdays, quarters, numbers with a leading zero (`05`), and numbers with a unit
   (`10 nm`, `5 s`); `x` is then null. A point between two printed ticks gets its position
   written in the same form as the printed labels (`09:00` between `08:00` and `12:00`). The
   panel clause stays as it is (a panel title in `category` beside a number in `x`).
2. **Measurements in the description.** A number printed in the image is written as printed. A
   size, distance or position read off a scale bar or an axis is either left out or given as an
   estimate with what it was read against (for example "about 40 nm, judged against the 100 nm
   scale bar"). A curve's peak, dip or turn gets a position only where the axis lets one read it.

Why unit-suffixed ticks go to `category`: a consumer matches on the printed label, and the
schema has no unit field, so `x` = 10 would drop the unit the tick carries. One test decides
`x`: is the printed label a plain number.

`VERSION` stays 1 in both packages (neither profile is released). The content specification
and the owner guide do not state what `category` and `x` hold (grep of both), so no Contract
text changes.

## Pilot, then freeze

- **Pilot set** (in-sample, already seen by #352): `latency-p95.png`, `queue-backlog.png`,
  `leak-rate-trend.png`, `cd-histogram.png`, #352's 4 failed descriptions, and #84 gold images
  17 and 21 (numeric axes with panels). At most 3 rounds of these 10 requests, budget line
  `pilot`.
- After the last pilot round the prompt is committed (the **frozen commit**, recorded in the
  README) before any request of the final run. Nothing below is sent before that commit; a bar
  that fails after it is reported, not fixed.

## Final run (one request per image, frozen prompt)

| Set | Images | Prompt | Line |
|---|---|---|---|
| `gold` | #351's 11 charts and 3 maps, #352's 4 failed descriptions, its `figure_type` miss (`create-app.png`), and 20 more of the gold's other 73 images drawn with `random.Random(400).sample` in the gold's order (`estimate.json` lists them) | new | `gold` |
| `heldout` | 20 self-made (15 charts, 2 synthetic micrographs with a scale bar, 3 curves with peaks) and 7 of #391's held-out images (2 synthetic and 2 public SEM images with a scale bar, a histogram with a fitted curve, a dashboard area chart, a browser screenshot of a dashboard) | new | `heldout` |
| `heldout` | the same 27 | old (`git show 9e2d1c84`, the prompts #352 validated) | `heldout-old` |
| `pdf` | t4's 18 gold pictures of #84, page and crop, inputs read by sha256 from the archive | new | `pdf` |

The self-made images were drawn and their gold written (from the rule above, not from any
answer) before this plan was committed; #391's 7 were chosen by their manifest descriptions and
were not used to write the rule.

## Bars

Chart binding is #352's `score_chart` unchanged (series, then category after NFKC, whitespace
removal and casefold, or the nearest `x` of the series within 2 % of the x span; a value passes
when equal for printed charts, else within 2 % of the value span).

| # | Acceptance item | Computation | Bar |
|---|---|---|---|
| 1 | `latency-p95.png` | its 24 gold points under #352's binding rule | 24/24 bound and pass |
| 2 | held-out time and date axes | 12 charts keyed by `category` (time ×3, of which one with points between ticks; date ×2, one between ticks; month ×2; weekday; quarter; zero-padded hour; unit ×2): each point bound by `category` and the bound answer's `x` null. 3 charts keyed by `x` (year line, year bars, plain numbers): each point bound by `x` and its `category` null | every point placed so, on the new prompt; the old prompt's placement listed beside it (no bar); values within tolerance reported (no bar: #211 left read-off accuracy to #203 and #83) |
| 3 | #84's chart gold | t4's comparator, diagnosis view, the 5 charts (88 points) of the one run | at least 82; below it the run stops and is reported |
| 4 | #351's charts and maps | every gold point of the 10 charts other than `latency-p95.png` (117 points, all passing in #352); the 3 maps | 117/117 pass; 3/3 maps `[]` |
| 5a | #352's 4 failed descriptions | judge below, disputes to the reader | each `description` PASS and its measurement call not `UNSUPPORTED` |
| 5b | held-out micrographs and curves | the same, on the 12 held-out images with a scale bar or a peaked curve (5 self-made, 7 of #391's) | none `UNSUPPORTED`, none FAIL for a number; the old prompt's calls beside them |
| 6 | the random 20 | per field, the count passing beside #352's on the same images: `figure_type` equal to the gold; `caption` and `description` final verdicts (#352's from its evidence and judge answers); `chart_values` `[]` (none of the 20 is a chart) | each count at least #352's |
| 7 | prompts equal in both packages | `tests/test_figure_types.py` and `tests/test_standalone_picture_interpretation.py`; `scripts/check-method-versions`, `scripts/check --all`, `scripts/check-docs`, CI | all pass |
| 8 | DEV spend | the ledger | at most US$3.00 |

Also reported, without a bar: `figure_type` on all 39 gold images and on the PDF 18 (chart or
not against the gold, as #211); PDF captions not blank and PDF captions and descriptions judged,
beside #211's run-1 answers judged blind in the same packs; the held-out descriptions of the
charts.

## Judges (subagents on the session's subscription, not the DEV key)

- **Judge**: Opus 5.5 at effort high, #352's instruction and rubric unchanged, plus one question
  per sheet, `measurement`: `NONE` (no size, distance or axis position that is not printed),
  `OK` (such numbers are printed, or marked as an estimate and within what the image supports),
  `UNSUPPORTED` (stated as a definite number though read off a scale bar or an axis, or off by
  more than the image allows, or a peak, dip or turn placed where the image contradicts or does
  not let one read it). A self-made image's sheet carries the generator's ground truth
  (`facts`); a gold image's, the gold transcript.
- **Sheets**, blind and shuffled with seed 400, packs of 14, a control never in a pack with its
  own image: the new answers of `gold` (39), `heldout` (27) and `pdf` (18); the old answers of
  the 12 held-out micrographs and curves; #211's run-1 answers of the PDF 18.
- **Controls that must be caught**: #352's own answers of its 4 failed descriptions (FAIL or
  `UNSUPPORTED`); 3 new held-out micrograph answers with a planted sentence giving a feature
  size as a definite number (`UNSUPPORTED`); 5 sheets whose fields belong to another image and 5
  whose description has its first number raised by 7 (#352's FAIL controls).
- **Reader**: Fable 5.2 at effort high, blind, reads every field the judge failed, every
  `UNSUPPORTED` call on a non-control, and every control the judge passed; its verdict is final
  for the fields and calls it reads.
- **Pack check before dispatch**: every sheet once, every image's bytes equal to the manifest's
  sha256.

## Estimate and the meter

Per request: #352's measured tokens of the same image (its ledger, by image sha256), #211's
run-1 tokens of the same PDF target, or #353's pixel-tier mean for a new image; each plus 400
input tokens for the added rule text. US$2 / US$10 per million tokens (Sonnet 5.5 list price).

| Line | Requests | Input | Output | US$ | Stops at (1.5x) |
|---|---|---|---|---|---|
| `pilot` (3 rounds of 10) | 30 | 111,240 | 25,626 | 0.48 | 0.72 |
| `gold` | 39 | 138,954 | 21,378 | 0.49 | 0.74 |
| `heldout` | 27 | 88,116 | 16,361 | 0.34 | 0.51 |
| `heldout-old` | 27 | 88,116 | 16,361 | 0.34 | 0.51 |
| `pdf` | 18 | 84,731 | 12,352 | 0.29 | 0.44 |
| **Total** | 141 | 511,157 | 92,078 | **1.94** | 2.92 |

#352's meter, imported: the ledger at `~/kp-data/400/ledger.jsonl`, port 8400, HTTP 403 once the
ledger reaches US$3.00 or a line has spent 1.5 times its estimate (`run.py selftest` checks both
refusals without a request). Raw requests (images replaced by their sha256) and answers stay
under `~/kp-data/400/`, each raw file named by its invocation. No top-up: a stop is reported.
