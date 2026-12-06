# #400: time axes in `chart_values`, measurements in `description`

#352 declared two limitations of Picture Interpretation (L1: a time-of-day axis came back as a
number `x`, so no point bound to a printed label; L2: descriptions stated sizes read off a scale
bar, and peak positions, as facts). The user ruled on 2026-12-06 that both are fixed and
re-measured on a sample. This page records the change and the sample run. The plan was posted on
the ticket and committed before the first DEV call ([plan.md](plan.md), commit `413cb5b2`). The
prompt was frozen at `ccd38af9` after two in-sample pilot rounds, and every final request was
sent from that commit.

## The change

Both packages, `picture-interpretation` (PDF) and `standalone-picture-interpretation`
(Markdown), carry the same texts. The schema of each carries `ROLES` as the field descriptions.

- **`category`**: "the mark's position label when the position axis is not numeric, exactly as
  its tick labels are printed: names such as a named bar group, and also times, dates, months,
  weekdays, quarters, numbers with a leading zero such as 05, and numbers with a unit such as
  10 nm or 5 s; a mark between two printed ticks gets its position written in the same form as
  the printed labels, such as 01:00 between 00:00 and 02:00; with several panels, the panel
  title as printed, followed by that label when the axis is not numeric; null for a single panel
  whose position axis is numeric".
- **`x`**: "the mark's position on a numeric position axis, as a number: an axis is numeric only
  when its tick labels are plain numbers, years such as 2021 included, also when the marks are
  bars; null on any other axis".
- **`MEASUREMENTS`** (new, in the prompt after the description's requirements): "In the
  description, write a number printed in the picture as printed; never state a size, distance or
  position read off a scale bar or an axis as a measured fact: leave it out, or call it an
  estimate and name what it was read against, such as "about 40 nm, judged against the 100 nm
  scale bar". Give the position of a curve's peak, dip or turn only where the axis lets you read
  it, as the printed ticks it lies at or between; otherwise describe its shape without a
  position. This limits the description only: chart_values still gives the estimated read-offs,
  marked estimated."

Unit-suffixed ticks go to `category`. A consumer matches on the printed label, and the schema
has no unit field, so `x` = 10 would drop the tick's unit. One test decides `x`: is the printed
label a plain number. `VERSION` stays 1 in both packages, since neither profile is released. After the run, the
content specification §3.3 (**Chart values.**) was given what a point holds and how a reader
matches it, and the projection owner guide points to it, in one commit of their own.

The pilot's second round added the last `MEASUREMENTS` sentence. In the first round, #84's image 17
(training curves without printed values) came back with no `chart_values` at all (0/12); with the
sentence it gave 8/12.

## Results against the acceptance list

DEV model Sonnet 5.5, one request per image, frozen prompt. Evidence:
[evidence-charts.json](evidence-charts.json), [evidence-judge.json](evidence-judge.json).

| # | Acceptance item | Result | #352 (or the baseline named) | Met |
|---|---|---|---|---|
| 1 | `latency-p95.png`, 24 points under #352's binding rule | 24/24 bound, 24/24 within tolerance | 0/24 bound | yes |
| 2 | held-out time and date axes keyed by `category`, `x` null; year and plain-number axes keyed by `x` | 15/15 charts, 146/146 points placed as the rule says (12 charts by `category`, 3 by `x`); values 146/146 within tolerance | old prompt on the same charts: 102/146 placed; it gave a number `x` on both between-tick charts (`t-between` hourly with 4-hour ticks, `d-between` daily with 2-day ticks) and on `u-seconds` (`0 s`, `5 s`, ...) | yes |
| 3 | #84's chart gold, diagnosis view | 84/88 (images 6, 16, 21, 22 all points; image 17 8/12) | #211: 83, 82, 83 | yes (bar 82) |
| 4 | #351's charts other than `latency-p95.png`; maps | 117/117 points pass; 3/3 maps `[]` | 117/117; 3/3 | yes |
| 5a | #352's 4 failed descriptions | 3/4: `line-space-topdown.jpg` and `sem-bridge.jpg` give no size off the scale bar (measurement `NONE`); `monitoring-dashboard-en.png` PASS (judge, and the reader in its control pack). **`ui-dashboard.png` FAIL**: it puts the memory curve "just above the 429 Mi tick" where it runs near 520–572 Mi (measurement `UNSUPPORTED`, upheld by the reader); the reader also failed "Chrome" as a browser name not printed | 0/4 | **no** |
| 5b | 12 held-out images with a scale bar or a peaked curve | description 12/12 PASS, measurement `UNSUPPORTED` 0/12 (`OK` 8, `NONE` 4) | old prompt: description 8/12, `UNSUPPORTED` 4/12 (a particle size about 3x too small off the 1 µm bar, a histogram bar width, a curve crossing placed 2 min early, a gap between lines off) | yes |
| 6 | the random 20, per field | `figure_type` 20, `caption` 20, `description` 20, `chart_values` `[]` 20 | 20, 20, 20, 20 | yes |
| 7 | prompts equal in both packages; checks | `tests/test_figure_types.py` (ROLES and MEASUREMENTS equal, each once in each prompt, prompt and schema pinned by sha256); `scripts/check-method-versions` "0 released profiles"; `scripts/check --all` 1634 passed, 5 skipped; `scripts/check-docs` passed; CI on the pull request | — | yes, CI in the pull request |
| 8 | DEV spend | **US$1.78** of US$3.00 | — | yes |

Also measured (no bar in the plan):

- `figure_type` on the 39 gold images: 39/39 (#352 38/39; `create-app.png`, #352's miss, is now
  `screenshot`). PDF: 18/18 say `chart` exactly where #84's gold has a chart; 18/18 captions not
  blank.
- Caption and description on all 39 gold images: caption 39/39, description 38/39 (the miss is
  `ui-dashboard.png`, item 5a). All 27 held-out images: 27/27 and 27/27.
- **PDF captions and descriptions under this judge are not a usable measure.** The PDF method
  reads the whole page as well as the crop; the judge saw the crop only. So it failed names the
  page prints, such as a figure caption's method and benchmark names, or "Table 3" for a check
  mark in a table cell. This run: captions 6/18, descriptions 10/18. #211's run-1 answers, judged
  blind in the same packs: 12/18 and 10/18. Eight captions fail now and passed for #211: images 6, 8,
  9, 11, 13, 14, 17 and 22. In each, every name the judge called "not shown" is printed on the
  page the method was given, which I checked on the three pages involved: "Table 3" and the
  "Wiki Access" columns for the five table-cell marks, "average accuracy" and
  "skill-evolution methods" in image 6's figure caption, "Answer Agent" in image 17's, and
  "MaTTS" and "WebArena-Shopping" in image 22's. The new captions use page context more often;
  the judge cannot tell that use from an error. The one PDF description error that is not page context (image 16's stacked increments)
  is in both arms. #211 judged these 18 against t4's obligation rubric; #137's rerun will measure
  PDF descriptions in the workflow.

## Judges and controls

Subagents on the session's subscription, not the DEV key.

- **Judge:** 10 Opus 5.5 packs at effort high, 131 sheets, blind, shuffled with seed 400. It used
  #352's rubric unchanged plus the `measurement` question ([judge-instruction.md](judge-instruction.md)),
  about 748k tokens.
- **Reader:** 4 Fable 5.2 packs at effort high, 52 items, about 295k tokens, then 1 control pack of 8 items, about 82k
  ([reader-instruction.md](reader-instruction.md)). It read every field the judge failed, every
  `UNSUPPORTED` call and every control the judge missed. It overturned the judge's `UNSUPPORTED`
  on held-out `t-3h`, `t-between` and on `leak-rate-trend.png`: values described as read off a
  chart's axis, within reading.
- **Controls caught by the reader** (a pack added after the plan, § Departures): 7/7. That covers the 3 planted sizes and #352's 4 failed answers, `monitoring-dashboard-en.png` included, all `UNSUPPORTED`. In the same blind pack it passed the new `monitoring-dashboard-en.png` answer (`OK`). So the reader's overrides of `UNSUPPORTED` rest on a reader shown to keep it.
- **Controls caught by the judge:** swapped fields 5/5, a number raised by 7 5/5, a planted
  definite feature size 3/3, and #352's own failed answers 3/4. The miss is
  `monitoring-dashboard-en.png`, whose #352 answer this judge passed; #352's reader had upheld
  that fail.
- **Pack check before dispatch** (`score.py sheets`): every sheet once, never two sheets of one
  image in a pack, every image's bytes equal to its sha256.

## DEV spend

The ledger, by #352's meter (imported; ledger, port 8400 and cap replaced). All 131 requests
answered 200, none entered at an estimate.

| Line | Requests | Tokens in / out | US$ | Estimate | Stops at |
|---|---|---|---|---|---|
| `pilot` (2 rounds of 10) | 20 | 75,678 / 16,086 | 0.312 | 0.479 (3 rounds) | 0.718 |
| `gold` | 39 | 139,110 / 21,946 | 0.498 | 0.492 | 0.738 |
| `heldout` | 27 | 84,789 / 17,473 | 0.344 | 0.340 | 0.510 |
| `heldout-old` | 27 | 73,881 / 16,974 | 0.318 | 0.340 | 0.510 |
| `pdf` | 18 | 92,579 / 11,994 | 0.305 | 0.293 | 0.440 |
| **Total** | 131 | 466,037 / 84,473 | **1.777** | 1.943 | cap 3.00 |

## Order of the run

- The plan was committed at 12:39:54 (+0800, `413cb5b2`) and posted on the ticket at 12:40:48. The
  first DEV request (pilot) went at 12:42:21, by the ledger's first row.
- The prompt was frozen at 12:46:08 (`ccd38af9`). The first final request went at 12:46:31.
- All 84 final answers carry the `prompt_sha256` of the prompts at `ccd38af9`, and all 27 old
  answers that of `9e2d1c84`.

## Held-out discipline

- `make_heldout.py` drew the 20 self-made images and wrote their gold from the rule's text
  (`heldout/`). This happened before the plan's commit and before any request. Seven of #391's
  held-out images were chosen by their manifest descriptions and not used to write the rule.
- The old prompt (`git show 9e2d1c84`, #352's) ran on the same 27 images. On the charts it shows
  that the held-out set can see L1: 3 of 15 charts misplaced, 44 of 146 points. On the
  micrographs and curves it shows that the set can see L2: 4 of 12 `UNSUPPORTED`.
- Scorer controls before scoring (`score.py reproduce`): #352's stored answers give 117/141 with
  `latency-p95` 0/24, and #211's run 1 gives 83/88, both as published.

## Departures from the plan

- The pilot used 2 of its 3 allowed rounds.
- The judge failed PDF captions and descriptions for names the page prints (§ Results). The plan
  sent PDF answers to a crop-only judge without saying so; the numbers are reported but are not
  a measure of accuracy.
- The plan's reader read only the controls the judge missed. The judge caught all 3 planted
  sizes, so the reader had never been tested on keeping an `UNSUPPORTED` call, and item 5b's pass
  rests on its overrides. After the run, one more blind Fable 5.2 pack (`score.py
  reader-controls`) gave the reader the 7 planted and #352 controls and the new
  `monitoring-dashboard-en.png` answer, whose PASS had rested on the judge alone. Result: 7/7
  caught, the new answer PASS. No verdict on a non-control sheet changed.
- Item 5b's "none FAIL for a number" was read off the final verdicts: all 12 descriptions PASS,
  so no number-error triage was needed.

## Raw outputs (outside git, `~/kp-data/400/`)

| File | sha256 |
|---|---|
| `ledger.jsonl` | `7fec0e1f53b4a3d6764b0329f3473b09825281eb06f52f889574e30952ba3b69` |
| `judge/key.json` | `a200c81638c02b653e4aff111a20cfe0a8091b16e384d16b90a636b3008cfa71` |

`answers/{pilot1,pilot2,final,old}/` hold the answers. `raw/` holds the 131 requests (images as
sha256) with their responses, each named by its invocation. `judge/` holds the packs, answers,
reader packs and reader answers, and `heldout/` the self-made images (sha256 in
[heldout/manifest.json](heldout/manifest.json)).

## Reproduce

```
uv run --no-project --with matplotlib==3.10.3 --with pillow==12.0.0 --with numpy==2.3.4 \
    python docs/validation/400/make_heldout.py
.venv/bin/python docs/validation/400/run.py selftest
set -a; . ~/.config/kp-dev/anthropic.env; set +a
.venv/bin/python docs/validation/400/run.py send gold gold final
.venv/bin/python docs/validation/400/run.py send heldout heldout final
.venv/bin/python docs/validation/400/run.py send heldout-old heldout old --old
.venv/bin/python docs/validation/400/run.py send pdf pdf final
.venv/bin/python docs/validation/400/score.py reproduce
.venv/bin/python docs/validation/400/score.py charts
.venv/bin/python docs/validation/400/score.py sheets     # then the judges write judge/answers/
.venv/bin/python docs/validation/400/score.py readers    # then the readers write judge/reader/
.venv/bin/python docs/validation/400/score.py reader-controls  # then judge/reader-controls/answer.json
.venv/bin/python docs/validation/400/score.py judged
```
