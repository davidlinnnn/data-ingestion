# #298: table accuracy with cell matching off, by #82's criteria

**Status: results in; the user's ruling on a switch is pending (#298).** The section "Frozen
before the first verdict" is unchanged since commit 35b36cee (author date before the first verdict file; after the squash merge the commits stay on the tag `research/298-cell-matching-off`).

## Frozen before the first verdict

- **Candidate.** #233's run of `paper-pdf@1` over the same 20 corpus papers, with one difference:
  `do_cell_matching=False` in `docling_parse/pipeline.py`. The change is local and uncommitted,
  because it is not a release (ADR-0010). Everything else is the same:
  - `docling-parse` module digest: `57a4415f` with the flag on, `f2d4239c` with it off;
  - `table-status` (`8d2bc5ee`), the d3 model and the DEV components are unchanged;
  - `d3-check`'s digest differs only by a docstring.

  The Processing Results are mapped by `canonical-mapping@1` (`docs/validation/81/map_corpus.py`).
- **Paper 14** failed twice in `run1`, both times with `ENRICHMENT_INCOMPLETE`. The cause was one
  picture whose interpretation request timed out 3 times at the 60 s VLM deadline. It ran complete
  in its own OUT (`run1-p14`) with `vlm_request_deadline_s.total` 180 (`run.py`'s `RELAXED`,
  locally; slowest request 62 s). A VLM deadline does not touch a table block or its status.
  Spend: US$10.47, failed attempts included.
- **What the inventory shows before any verdict:**

  | Count | #82 | This run |
  |---|---|---|
  | Delivered `markdown` carries the grid's cell texts | 161 / 167 | 128 / 167 |
  | Mechanical number check clean | 152 / 167 | 130 / 167 |
  | `unverified` | 50 / 167 | 100 / 167 |
  | Delivered `markdown` byte-identical to #82's | | 4 / 167 |

  Of #82's 115 judged `disputed` tables, 62 are now `unverified`. Of its 45 judged `unverified`
  tables, 8 are now `disputed`.
- **Table list.** `inventory.json`, written by `cellmatch.py inventory`. Its table blocks are #82's: the
  same ids, refs, kinds, pages and boxes, which the script checks. So every table and key comparison
  pairs one to one with #82's.
- **Rules.** #82's `criteria.md` with its amendments, and #82's `judge.md`, unchanged. Judges read
  the `judge-task.md` that #82's `prepare.py pack` writes from them. The key comparisons are #82's
  frozen file: `pack` checks its hash against `../82/keycomp-manifest.json`.
- **Judges.** Fresh Opus 5.5 agent sessions, blind to the status, to #82's verdicts and to which
  variant they judge. The rounds are #82's:
  - a first round over every table;
  - a second judge per criteria §6;
  - a blind third reading wherever the two rounds disagree.
- **Addition to §6, before any verdict.** Every first-round `fail` of a table #82 passed gets a
  second judge too. A regression should not rest on one reading. #82's passes were all judged
  twice, and so is every candidate pass, so an improvement already rests on two readings on this
  side. This adds a check and relaxes none.
- **Controls.**
  - #84's decided verdicts of the cellFalse variant, which was cell matching off: 26 tables of this
    corpus, 20 `PASS` and 6 `FAIL`. Three of them are #84's semantic regressions.
  - #153's labels of the same 26 tables.

  Each control is matched by page and box and marked `cells_identical`: whether #84's delivered
  cells are the candidate's, as sets of cell texts split at " - ". #84's rendering repeats spanned
  cells and joins header levels. Agreement is reported for all controls and for the identical ones.
  The identity check itself was tried on #82's content:
  - it found 14 of #84's 15 E0 controls identical;
  - it found 0 of these 26 identical, as it should with cell matching on.

  Against this run, 20 of the 26 controls are identical: all 20 `PASS` and none of the 6 `FAIL`.
- **Test-retest.** A table whose delivered markdown is byte-identical to #82's gives the judges the
  same material twice. A verdict that differs there is judge noise, and it is reported as such, not
  as a regression or an improvement.

## What the report gives

- Every dimension of #82's report:
  - numerators and denominators;
  - general / complex and Markdown / HTML;
  - both readings, per row and cell by cell;
  - status × verdict, the 2×2;
  - error types;
  - each key comparison.
- Per table against #82: regressions (pass → fail) and improvements (fail → pass) under both
  readings, with whether each side rests on one reading or two. The results of #84's three
  regressions are given by name.
- Only ids and counts. The tables, verdict files and comparison statements are third-party text
  (#84 U5) and stay under OUT, outside git.

## Results

**Better than #82 on every measure of the grid, and still conflicted.** 16 of the 95 key
comparisons cannot be read correctly from the delivered tables, down from 41, and Q11 A fails
on one. Not one comparison #82 read correctly is wrong here. Association errors fall by three
quarters, and text errors rise fourfold: cells cut at line wraps, words broken, text truncated.
11 of the 16 regressions have text errors only. Of the 16 regressed tables, one carries key
comparisons (P17-T01: three, all still correct).

The numbers come from `evidence.json` (`cellmatch.py score`, through #82's `score.py`) and
`compare.json` (`cellmatch.py compare`). `recompute.py`, from the raw verdict files, gives the
same numbers. Its control counts are #82's and read 0 here. This run's controls are in
`evidence.json`'s `controls` list and counted in `compare.json`, under `controls_cellfalse`.
#82's controls (#84 E0, #161) carry decided answers for the cell-matching-on output, so they do
not apply to this material. #84's cellFalse verdicts do: #84 judged the cell-matching-off output.

### Buckets

167 table blocks. 7 are the document index and 8 are `not_a_table`; both judges agree on all 8,
the same tables as #82's. 0 are undelivered and 0 unjudgeable, which leaves **152 judgeable**
tables (8,037 data points).

### Two readings

| Pass rate (judgeable tables) | Per-row, #82 | Per-row, here | Cell by cell, #82 | Cell by cell, here |
|---|---|---|---|---|
| All | 80 / 152 | **101 / 152** (66.4 %) | 7 / 152 | **91 / 152** (59.9 %) |
| General (Q14) | 50 / 76 | 55 / 72 | 7 / 76 | 53 / 72 |
| Complex (Q13) | 30 / 76 | 46 / 80 | 0 / 76 | 38 / 80 |
| Markdown | 60 / 106 | 64 / 95 | 6 / 106 | 57 / 95 |
| HTML | 20 / 46 | 37 / 57 | 1 / 46 | 34 / 57 |
| P06 Table 13 as one logical table (Q15) | 80 / 150 | 99 / 150 | | |

The rows below "All" do not compare like with like:
- The judges classed 10 tables differently from #82's judges. The source pages are the same,
  so that is judge noise. No outcome depends on it: each of those tables has either no error
  or more than 5 % errors, so it lands the same under either class.
- 11 tables changed delivered form.

No data point was source-ambiguous (Q16: 0).

### Status against verdict

| | Per-row `pass` | Per-row `fail` | Cell-by-cell `pass` | Cell-by-cell `fail` |
|---|---|---|---|---|
| `unverified`, #82 | 33 | 11 | 7 | 37 |
| `unverified`, here | 84 | **13** | 76 | **21** |
| `disputed`, #82 | 47 | 61 | 0 | 108 |
| `disputed`, here | 17 | 38 | 15 | 40 |

The status moved on 70 tables: 62 went from `disputed` to `unverified`, and 8 the other way.
- **Per row:** 13 failing tables are delivered as `unverified`: P03-T04, P06-T05, P06-T11,
  P11-T04, P15-T02, P15-T08, P15-T10, P18-T00, P18-T01, P18-T04, P18-T06, P18-T07 and P20-T02.
  Four of them failed as `unverified` in #82 too: P11-T04, P18-T00, P18-T01 and P18-T06.
- **Cell by cell:** 15 `disputed` tables now pass. In #82, none did.

### Errors

| Type | #82 | Here |
|---|---|---|
| association | 1,825 | 483 |
| altered | 31 | 104 |
| extra | 28 | 94 |
| missing | 0 | 54 |

- 11 failing tables stopped once the failure was established, against 6 in #82, so these counts
  are lower bounds.
- In #82, the digits arrived and their keys were lost. Here, the keys mostly hold, and the
  text of a cell is cut:
  - a wrapped cell is delivered as a continuation row with empty key cells;
  - a word is broken across cells;
  - a header is truncated;
  - stray characters appear.

  This fits the mechanical number check: it is clean on 130 tables, against 152 in #82.
- Of the 51 failing tables:
  - 22 have only `altered` or `extra` errors;
  - 14 have only association errors;
  - 15 have a mix.

### Per table against #82

| Move | Per-row | Cell by cell |
|---|---|---|
| fail → pass (improvement) | 37 | 85 |
| pass → fail (regression) | 16 | 1 |
| pass → pass | 64 | 6 |
| fail → fail | 35 | 60 |

- **Regressions, per row (16):** P03-T01, P05-T06, P05-T07, P05-T08, P05-T09, P13-T06,
  P14-T01, P14-T02, P15-T05, P15-T08, P15-T10, P15-T11, P17-T01, P18-T02, P18-T04 and P19-T01.
  - Every one was judged twice on both sides.
  - 11 have only `altered` or `extra` errors, 3 only association errors (P17-T01, P18-T02,
    P18-T04), and 2 have both (P03-T01, P19-T01).
  - 13 are delivered as `disputed`, so the status flags them. P15-T08, P15-T10 and P18-T04 are
    `unverified`.
- **The cell-by-cell regression (1):** P15-T16, a table with 4 data points. See Limits.
- **Improvements, per row (37):** P01-T00, P02-T00, P03-T00, P03-T03, P03-T06, P05-T00,
  P05-T01, P06-T00, P06-T01, P06-T12 to P06-T19, P06-T21, P08-T00, P09-T03, P10-T02, P10-T03,
  P11-T00, P11-T01, P12-T01, P13-T00, P13-T03, P13-T05, P14-T00, P15-T07, P15-T09, P17-T02,
  P19-T00, P19-T03, P19-T04, P20-T03 and P20-T08.
  - Every pass here was judged twice.
  - 19 rest on a #82 fail that was read once: P06-T00, P06-T12 to P06-T17, P06-T21, P10-T03,
    P11-T01, P12-T01, P13-T00, P13-T03, P13-T05, P15-T09, P17-T02, P19-T03, P19-T04 and
    P20-T08.
  - P08-T00 was settled by a third reading.
- **#84's three regressions:** P13-T06, P15-T05 and P19-T01 each pass per row in #82, and
  fail here on both judges' readings. #84 found them broken with cell matching off, and so does
  this run. Cell by cell, all three fail on both sides.
- **The tables behind #82's lost comparisons:**
  - P11-T00, P14-T00 and P08-T00 now pass, and their papers' comparisons are read correctly.
  - P04-T00 still fails with 60 or more errors.
  - P09-T00 still fails, now as `disputed`.

### Key comparisons (Q11 A)

| Result | #82 | Here |
|---|---|---|
| correct | 45 | **72** |
| wrong | 41 | **16** |
| not on this table | 9 | 7 |

- **Moves:** 25 went from wrong to correct, and none from correct to wrong. Two that #82 marked
  "not on this table" are read correctly here: P10-K1 and P12-K4. Where a value sits is a
  judge's reading, not an extraction gain, and the two judges split on P10-K1.
- **Still wrong (16):**
  - P04-K1 to K5, on P04-T00 and P04-T03;
  - P09-K1, K2 and K4, on P09-T00;
  - P20-K1 to K4, on P20-T01;
  - P03-K3, on P03-T04;
  - P14-K3, on P14-T00, where the two judges split and the first reading stands, as in #82;
  - P15-K2 and K4, on P15-T02.
- **On `unverified` tables:** 3 of the 16 are on tables delivered as `unverified`: P03-K3,
  P15-K2 and P15-K4. In #82 it was 3 as well, P09-K1, K2 and K4.
- **By paper:** only paper 4 has all five comparisons wrong. In #82, papers 4, 8, 11 and 14 did.

### Judges and controls

| Check | Result |
|---|---|
| Second judge agrees on a first-round pass | 97 / 98 |
| Second judge agrees on a sampled fail (seed `82-second-judge`) | 15 / 15 |
| Second judge agrees on a fail that decides a key comparison, is `unverified`, or regresses from #82 | 24 / 27 |
| Second judge agrees on `not_a_table` | 8 / 8 |
| Third readings | 4, all `pass`: P03-T09, P08-T00, P09-T07 and P15-T16. Prompt as in #82, with its one added line |
| #84 cellFalse verdicts, 26 tables, per row | 25 / 26 agree; 20 / 20 on the cell-identical ones |
| #153's labels of the same 26, cell by cell | 24 / 26 agree; 19 / 20 on the cell-identical ones |
| Test-retest: delivered markdown byte-identical to #82's | 4 tables, all 4 `pass` on both sides, both readings |

- The one control that disagrees with #84 is P19-T02: #84 failed it and this run passes it. Its
  cells are not identical to #84's, so the two runs judged different material.
- The #153 label that disagrees on a cell-identical table is P08-T03. #153 marks its meaning
  changed, but #84's verdict and this run both pass it.

### Limits

1. **The judges are model sessions, not people.** 144 of 148 second readings agree on the
   outcome. Every pass, every regression and every `not_a_table` call was judged twice. So were
   39 of the 51 fails; the other 12 rest on one reading.
2. **Test-retest is thin.** Only 4 tables gave the judges the same material as #82. Judge noise
   is bounded better by the second-judge agreement, and by the 10 class changes that move no
   outcome.
3. **P15-T16 is unsettled.** It has 4 data points and one row that wraps onto a second row, and
   three judges gave three outcomes:
   - the first failed it with 2 `altered` values;
   - the second called it `not_a_table`;
   - the third passed it per row and failed it cell by cell.

   The third reading stands under the rules, so the table is the one cell-by-cell regression.
4. **One run, one corpus.** The run is the same 20 papers as #82's. Paper 14 ran on its own with
   a longer VLM deadline (see above). The rates describe this corpus.
5. **#82's limits 2, 3, 5, 6 and 7 apply unchanged:**
   - the per-row wording;
   - the rule gaps settled in #82;
   - the mechanical citation checks;
   - comparisons not re-pointed;
   - judging against page images.

   This run has 13 unconfirmed citations. The mechanical check finds a number missing on two
   passing tables, P11-T00 and P12-T01.

### For the ruling

The setting is `do_cell_matching` in `docling-parse@1`. Its consumer is every reader of a
`paper-pdf` table: the projection owners, and #295's reader rule. Today it is `True`, the value
the user kept in #84. A switch is a new `docling-parse` and `paper-pdf` version (ADR-0010).

| | Kept on (#82) | Switched off (here) |
|---|---|---|
| Key comparisons wrong | 41 / 95 | 16 / 95 (none newly wrong) |
| Tables passing per row | 80 / 152 | 101 / 152 (37 better, 16 worse) |
| Tables passing cell by cell | 7 / 152 | 91 / 152 |
| Failing tables delivered as `unverified`, per row / cell by cell | 11 / 37 | 13 / 21 |
| Main error kind | association: 1,825 | text: 252 altered, extra or missing; association 483 |
| Q11 A acceptance | fails | fails |

**Recommendation (the ruling is the user's):** switch, as a new `docling-parse` and `paper-pdf`
version. Q11 A is the acceptance measure, and it improves from 41 wrong comparisons to 16, with
none newly wrong. Every other measure of the grid improves. The cost is text errors on
wrapped-cell tables. Only one regressed table carries key comparisons, and they stay correct.

A switch does not make the tables trustworthy:
- the profile still fails Q11 A;
- 13 failing tables are still delivered as `unverified`, and 3 wrong comparisons sit on them.

So #295's reader rule is still needed.

## Rerun

```sh
# the candidate: flip the flag locally, then #233's command with a new OUT and papers 1-20
sed -i '' 's/do_cell_matching=True/do_cell_matching=False/' src/kp_canonicalization/methods/docling_parse/pipeline.py
set -a; . ~/.config/kp-dev/anthropic.env; set +a
A=~/archive/data-ingestion-wip-2026-10-21/untracked
R=~/archive/research/298-cell-matching-off
scripts/heavy-lock 298-cell-matching-off -- env HF_HUB_OFFLINE=1 .venv/bin/python docs/validation/199/run.py \
    $R/run1 "$A/docs/fixtures/agent-self-evolution-pilot-2026-10-11/manifest.json" "$A" \
    ~/models/issue84/w4b-d3-models/d3-mini ~/archive/data-ingestion-153-untracked/d3-runtime/venv/bin/python \
    1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20
# paper 14: the same command with OUT $R/run1-p14, paper 14 only, and RELAXED's
# vlm_request_deadline_s.total set to 180 in run.py
git checkout docs/validation/199 src   # run.py writes its own evidence there
.venv/bin/python docs/validation/81/map_corpus.py $R/run1 $R/content 1 2 3 4 5 6 7 8 9 10 11 12 13 15 16 17 18 19 20
.venv/bin/python docs/validation/81/map_corpus.py $R/run1-p14 $R/content 14
git checkout docs/validation/81   # map_corpus.py writes its own evidence there
# the table list, then the rounds (OUT is $R/judge)
.venv/bin/python docs/validation/298/cellmatch.py inventory $R/content ~/archive $R/judge ~/archive/research/82-table-accuracy/judge
.venv/bin/python docs/validation/298/cellmatch.py pack $R/judge first
.venv/bin/python docs/validation/298/cellmatch.py second $R/judge   # the ids of the second round
.venv/bin/python docs/validation/298/cellmatch.py pack $R/judge second ID...
.venv/bin/python docs/validation/298/cellmatch.py pack $R/judge settled ID...   # where the rounds disagree
.venv/bin/python docs/validation/298/cellmatch.py score $R/judge
.venv/bin/python docs/validation/298/cellmatch.py compare
python3 -I docs/validation/82/recompute.py $R/judge docs/validation/298/inventory.json
```
