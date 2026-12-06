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
| 7 | prompts equal in both packages; checks | `tests/test_figure_types.py` (ROLES and MEASUREMENTS equal, each once in each prompt, prompt and schema pinned by sha256); `scripts/check-method-versions` "0 released profiles"; `scripts/check --all` 1635 passed, 5 skipped; `scripts/check-docs` passed; CI on the pull request | — | yes, CI in the pull request |
| 8 | DEV spend | **US$1.78** of US$3.00 | — | yes |

Also measured (no bar in the plan):

- `figure_type` on the 39 gold images: 39/39 (#352 38/39; `create-app.png`, #352's miss, is now
  `screenshot`). PDF: 18/18 say `chart` exactly where #84's gold has a chart; 18/18 captions not
  blank.
- Caption and description on all 39 gold images: caption 39/39, description 38/39 (the miss is
  `ui-dashboard.png`, item 5a). All 27 held-out images: 27/27 and 27/27.
- **PDF captions and descriptions, judged with the page** ([evidence-judge-pdf.json](evidence-judge-pdf.json)).
  This replaces the first judge's PDF numbers (captions 6/18 against #211's 12/18, descriptions
  10/18 against 10/18). That judge saw the crop only, while the PDF method reads the page as well,
  so it failed names that the page prints. The same 18 targets were judged again, both arms
  (this run's answers and #211's run-1 answers, not resent), blind in the same packs. Each sheet
  gave the page and the crop. The bar was posted on #400 before dispatch: new captions and new
  descriptions each pass at least as many as #211's arm, and the judge catches all 6 controls.

  | | This run | #211 run 1 |
  |---|---|---|
  | Captions | 18/18 | 18/18 |
  | Descriptions | 18/18 | 17/18 |

  Both bars are met, but only after a rerun of one pack, which an addendum on #400 announced
  before it ran. The first judge caught 5 of the 6 controls. In pack 02 it passed sheet P013,
  which put image 6's line-chart caption and description on image 15's wiki-and-skill-files
  diagram. Under the bar as first posted, the measurement did not stand. The blind reader, given
  the missed control, failed it. A fresh Opus 5.5 high judge got pack 02 unchanged and caught both
  of its controls: P013, and P023's number raised by 7. Its answers replace the first ones for
  pack 02, and the first answers stay as evidence. Its one non-control FAIL was this run's image
  16 description (P025), which the first judge had also failed and the reader had passed.

  In the packs as scored, the judge failed 3 descriptions on non-control sheets (P025, P037 and
  P041); the reader upheld one of them:
  - Upheld: #211's description of image 16 says GRPO adds the smaller increment "in every bar".
    For Llama J, GRPO adds about 4 and PPO about 1.
  - Overturned: this run's description of image 16 says "with GRPO adding a further smaller
    increment". The reader passed it without giving a reason. The sentence does not say "every
    bar", and for F1 and B1 the claim holds.
  - Overturned, and I disagree: this run's description of image 7 adds "a yellow line from Step 3
    up to the Skill Layer". In the crop, all three yellow lines run down into Step 3. The scoring
    rule, the same as in the first judge, lets the reader's verdict replace the judge's FAIL. So it
    counts as a pass. Counted as a fail, descriptions
    are 17/18 against 17/18, and the count bar is still met.

  The first judge's 8 caption fails (images 6, 8, 9, 11, 13, 14, 17, 22) all pass with the page.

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
- **PDF judged with the page** (`score.py pdf-sheets`, [judge-instruction-pdf.md](judge-instruction-pdf.md),
  [reader-instruction-pdf.md](reader-instruction-pdf.md)):
  - Judge: 4 Opus 5.5 packs at effort high, 42 sheets: 36 targets and 6 controls, shuffled with
    seed 401. The 6 controls are 3 swapped fields from another page and 3 description numbers
    raised by 7.
  - Reader: 1 Fable 5.2 pack at effort high, 4 items: the judge's 3 non-control description
    fails and the missed control.
  - Pack 02 rerun: a fresh Opus 5.5 high judge, the same pack unchanged (`judge-pdf/answers-rerun/`).
    It was announced on #400 because the first judge missed P013. Controls caught: first judge 5/6,
    with the rerun 6/6.
  - The pack check was the same as below, with the page's sha256 also checked.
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
- The plan sent the PDF answers to a crop-only judge without saying so. That judge failed names
  that the page prints. A second blind judge, after the run and with the page added
  (§ Results), replaces those numbers. Its bar was posted on #400 before dispatch. Its first judge missed one control in
  pack 02. That pack was judged again by a fresh judge, as an addendum on #400 announced before the
  rerun. P025, the rerun's one non-control FAIL, kept the reader's earlier blind PASS and was not
  read a second time.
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
| `judge-pdf/key.json` | `d03e40789398508a327849d5e797c865dc671afdc9f97ceca0129943ec2dcb1a` |

`answers/{pilot1,pilot2,final,old}/` hold the answers. `raw/` holds the 131 requests (images as
sha256) with their responses, each named by its invocation. `judge/` holds the packs, answers,
reader packs and reader answers (`judge-pdf/` the same for the PDF judge with the page), and `heldout/` the self-made images (sha256 in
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
.venv/bin/python docs/validation/400/score.py pdf-sheets   # then the judges write judge-pdf/answers/
.venv/bin/python docs/validation/400/score.py pdf-readers  # then the reader writes judge-pdf/reader/
.venv/bin/python docs/validation/400/score.py pdf-judged
```
