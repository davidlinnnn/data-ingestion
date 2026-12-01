# #82: table accuracy of `paper-pdf@1`

**Verdict: conflicted.** 41 of the 95 key comparisons (Q11 A) cannot be read correctly from
the delivered tables, 3 of them on a table delivered as `unverified`. 72 of the 152 judgeable
tables fail their own rule (Q13/Q14). Under Q11 A a single wrong key comparison fails acceptance,
so a reader of `paper-pdf@1` tables cannot be trusted to reach the paper's comparisons. The
`disputed` status does not change this (#82 scope 6: a warning mark is not a pass).

The numbers below come from `evidence.json`, written by `score.py`. `recompute.py`, written
separately from the raw verdict files without reading `score.py`, gives the same numbers.

## What was judged

- **Input:** the 20-paper corpus as #233's run 1 delivered it, mapped by `canonical-mapping@1`
  (`docs/validation/81/map_corpus.py`): 167 table blocks.
- **Frozen before any verdict:** the rules (`criteria.md`), the table list (`inventory.json`)
  and the key comparisons (`keycomp-manifest.json`, with the hash of the comparison file kept
  outside git). Commit `bebd6e61`.
- **Amendments,** each committed before the verdicts it affects (see `criteria.md` §
  Amendments):
  - `50c0d088`, after a 3-table smoke: §4 now states #84's ordered record reading, every `pass`
    also records the cell-by-cell answer, and §5 gains `not_on_this_table`.
  - `d17c5c64`, after the first round: every `not_a_table` call gets a second judge.
  - `e4fc69d1`, after the report: every fail that decides a key comparison or is delivered as
    `unverified` gets a second judge.

  `dev` holds this work as one squashed commit. The commits cited here stay on the tag
  `research/82-table-accuracy`, which archives the branch (`docs/agents/branching.md`).
- **Judges:** blind Opus 5.5 agent sessions (`judge.md`), each table judged against its page
  image, a zoomed crop and the text layer. Rounds:
  - first round: 160 tables in 20 packs;
  - second round: every pass, every `not_a_table` call and a seeded sample of 15 fails (102
    tables in 9 packs). Then every fail that makes a key comparison wrong or is delivered as
    `unverified`: 27 tables, 24 of them not yet judged twice (7 packs, `second2`, filed with
    the second round);
  - a blind third reading wherever the two rounds disagree.
- **Controls:** #84's 15 decided E0 tables (with the label #153 gave each by cell position)
  and #161's 11 tables of papers 1 and 8, judged blind like the rest. No earlier verdict is
  reused: each control is judged afresh and compared.

| Bucket | Tables |
|---|---|
| Table blocks delivered | 167 |
| Document index (§1, not judged) | 7 |
| `not_a_table` (case-study or prompt boxes; both judges agree) | 8 |
| Undelivered tables (caption with no table block) | 0 |
| Unjudgeable | 0 |
| **Judgeable** | **152** (8,035 data points) |

## Two readings

Most delivered tables are packed grids: the header row puts several keys in one cell, and a
row's values share cells or run across cell boundaries. §4 reads them the way #84's audit did.
A row whose header row states the keys in order, and which gives its label and then all its
values in that order, is correct unless a value sits under a contrary key. That is the
**per-row** reading, and the verdicts use it. Every `pass` also records whether the table
passes **cell by cell**, with each value alone in a cell headed by its own key. A program that
reads the grid cell by cell sees the second number.

| Pass rate (judgeable tables) | Per-row | Cell by cell |
|---|---|---|
| All | 80 / 152 (52.6 %) | 7 / 152 (4.6 %) |
| General (Q14: every point right) | 50 / 76 (65.8 %) | 7 / 76 |
| Complex (Q13: ≤ 5 % errors) | 30 / 76 (39.5 %) | 0 / 76 |
| Markdown | 60 / 106 (56.6 %) | 6 / 106 |
| HTML | 20 / 46 (43.5 %) | 1 / 46 |
| Status `unverified` | 33 / 44 (75.0 %) | 7 / 44 |
| Status `disputed` | 47 / 108 (43.5 %) | 0 / 108 |

No rate is averaged across tables (Q13). Classes are the judges' calls from the source page.
Counting P06 Table 13's three fragments as one logical table, which fails (Q15), gives
80 / 150 per row. No data point was source-ambiguous (Q16: 0).

## Status against verdict

| | Per-row `pass` | Per-row `fail` | Cell-by-cell `pass` | Cell-by-cell `fail` |
|---|---|---|---|---|
| `unverified` | 33 | **11** | 7 | **37** |
| `disputed` | 47 | 61 | 0 | 108 |

The d3 signal tracks cell-level fidelity: no `disputed` table passes cell by cell. It does not
catch every failure, though. Under the per-row reading, 11 of the 72 failing tables
(P06-T01, P06-T18, P06-T19, P09-T00, P09-T03, P09-T05, P11-T04, P18-T00, P18-T01, P18-T06,
P20-T03) are delivered as `unverified`, and all of their errors are association errors.
Of the tables that pass per row, 47 are marked `disputed`.

## Errors

| Type | Data points (per-row reading) |
|---|---|
| association (right number, wrong key, or keys the delivered table leaves undecided) | 1,825 |
| altered | 31 |
| extra | 28 |
| missing | 0 |

- 6 failing tables stopped once the failure was established, so their counts are lower bounds.
- 59 of the 72 failing tables have association errors only. The mechanical number check (each
  number of the source region found in the delivered table, and back) flags 12 of the 72.
- So the digits arrive; what is lost is which row and column they belong to. A check on
  numbers alone does not measure this pipeline's table quality.

## Key comparisons (Q11 A)

Five extractors read each paper's body text without its tables, before any verdict, and listed
at most 5 comparisons per paper that rest on a table's values. 95 are listed. 89 are distinct:
6 restate another one, with the same values from the same table, and the 35 that quote no
value are counted as listed.

| Result | Comparisons |
|---|---|
| correct | 45 |
| **wrong** | **41**: 38 on `disputed` tables, 3 on `unverified` (P09-K1, K2 and K4, on P09-T00) |
| not on this table (a value they rest on is in another table or a figure) | 9: P02-K1, K5; P05-K1, K2; P06-K2, K4; P10-K1; P12-K4, K5 |

The 41 wrong ones sit on 16 tables in 12 of the 20 papers, and two judges read every one of
those tables as failing. On the 80 comparisons whose table two judges read alike, they split on
one (P04-K3: wrong, then correct); the first reading stands. In papers 4, 8, 11 and 14 all
five comparisons are wrong; they rest mostly on one main results table each (P04-T00, P08-T00,
P11-T00, P14-T00).

## Cases for the reader rule (#295)

Ids and error types only. The tables themselves are third-party text and stay outside git.

- **Wrong, delivered as `unverified`:** P09-T00 (HTML, complex, 390 data points). 210
  association errors, and 3 of its paper's key comparisons are wrong. d3 judged it faithful.
- **Wrong, `disputed`:** P14-T00 (HTML, complex, 69 association errors) and P11-T00 (HTML,
  complex, 40). All five key comparisons of each paper rest on them, and all are wrong.
- **Right per row, wrong cell by cell, `disputed`:** P13-T06. The #84 audit checked it point by
  point as correct.

## Judges and controls

| Check | Result |
|---|---|
| Second judge agrees on a first-round pass | 78 / 79 |
| Second judge agrees on a sampled fail | 14 / 15 |
| Second judge agrees on a fail that decides a key comparison or is `unverified` | 24 / 24 (3 more already in the sample) |
| Second judge agrees on `not_a_table` | 8 / 8 |
| Third readings | 2, both `pass` (P07-T00, P03-T12; see Limits). Their prompt added one line: check every point against the crop and apply §4's two rules exactly as written |
| #84 E0, 15 decided tables, per-row verdicts (10 checked by hand) | 15 / 15 agree (10 / 10); cell by cell 9 / 15 |
| #153's cell-position labels on the same 15 tables (all `meaning_changed`) | 15 / 15 agree cell by cell; per row 9 / 15 |
| #161's 11 tables read as wrong, cell by cell | 11 / 11 fail cell by cell; 4 / 11 per row |
| The same, without the 5 controls the rule wording was smoked on | E0 11 / 11; #161 cell by cell 10 / 10 |

Each earlier source agrees with the reading it used. #84 read packed grids per row, as §4
does. #153 and #161 read them cell by cell: #161 counted a table as wrong for "several columns'
numbers in one cell, misaligned headers", and the 7 tables of papers 1 and 8 that pass per row
are exactly such grids. The rule wording was smoked on 5 of these controls (P13-T06, P11-T01,
P15-T05, P19-T01 of E0; P08-T01 of #161) before the first round; the last row leaves them out.

## Limits

1. **The judges are model sessions, not people.** The controls and the second judge bound the
   error: 124 / 126 outcomes agree. Every pass was judged twice. So were 39 of the 72 fails:
   - every one behind a wrong key comparison;
   - every `unverified` one;
   - a seeded sample.

   The other 33 fails rest on one reading. No person read the 152 verdicts. Every verdict file is kept outside git
   for review; `evidence.json` records each one's SHA-256.
2. **The per-row rule was worded after a smoke on control tables,** and it reads more leniently
   than the frozen sentence it replaced (`criteria.md` § Amendments). It writes #84's own rule,
   so E0 agreement under it is partly by construction; the controls it was not smoked on agree
   11 / 11, and the cell-by-cell answer, which no amendment touched, is reported beside it.
3. **Two gaps in the rules surfaced during judging** (judges' notes; settled by blind third
   readings, both `pass`):
   - P07-T00: one number's digits split across cells.
   - P03-T12: two multi-word text values in one cell with no delimiter.

   Read strictly, P07-T00 fails with 64 to 96 altered values and its 5 key comparisons turn
   wrong; P03-T12 fails with 6. The verdict is conflicted either way.
4. **Classes:** the two judges classified 7 of the 118 tables judged twice differently, with no
   change in outcome. Data-point counts are not all exact.
5. **Mechanical checks of cited errors:** 53 citations are not confirmed by the text-layer check,
   and each was read:
   - 26 on P20-T01: the PDF text layer drops the decimal points;
   - 3 on P10-T05: the table's glyphs interleave with body text;
   - 20 are text cells that contain digits;
   - 4 are exponents or formulas.

   None of them is a value missing from the source. P06-T06, a prose table, passes although the
   number check misses 3 of its numbers: the check reads digits inside prose cells.
6. **Key comparisons:** extracted by agents from body text; the 9 marked "not on this table" are
   not re-pointed to the table that holds their values. The cap of 5 per paper binds in all 19
   papers that have any; paper 16 has none.
7. **What was compared:**
   - Every table was judged against its page image, not against arXiv source. #84's arXiv-HTML
     matching left 60 of its tables unplaced and most of the rest unjudgeable; the E0 controls
     carry its decided answers.
   - The delivered `markdown` was judged. In 6 tables it differs from the grid (P01-T06,
     P03-T08, P03-T10, P10-T05, P10-T06, P20-T02); a reader of the grid might fare differently
     there.
   - A caption, unit or note that applies to the wrong values is not its own error type in §4.
     It counts only as an association error, when it changes which key a value has.
8. **Cross-page tables (Q15):** one logical table, P06 Table 13, spans three blocks
   (P06-T19 to P06-T21). `paper-pdf@1` does not join them, so the logical table fails.
9. **Scope:** one profile run over a fixed 20-paper corpus. The rates describe this corpus and
   are not an estimate for other PDFs.

## Remediation path

- **#295** writes the reader rule with these numbers. Under the per-row reading, 11 wrong tables
  pass d3 as `unverified`; cell by cell, 37 do.
- **A new method version, not a fix in place** (ADR-0010). The errors are association errors on
  digits that arrive intact: the grid, not the text, is wrong. Earlier evidence ties this to
  `do_cell_matching=True`, the setting the user kept (#84):
  - #153's labels found 18 of 23 tables changed in meaning with cell matching on, and 11 of 36
    with it off;
  - #84's audit found 3 semantic regressions with it off.

  The follow-up ticket evaluates `do_cell_matching=False` on this corpus with these criteria.
  A switch would be a new `docling-parse` and profile version.
- **#83** opens `verified` only on its own conditions; this report gives it no table that could
  be verified.

## Rerun

```sh
# the inventory (needs the mapped content and the archive; writes inventory.json)
.venv/bin/python docs/validation/82/prepare.py inventory CONTENT ARCHIVE OUT
# packs for a round (checks every table once and every image hash)
.venv/bin/python docs/validation/82/prepare.py pack OUT first
# the report numbers, from OUT/verdicts/{first,second,settled}
.venv/bin/python docs/validation/82/score.py OUT
# the independent recompute (same numbers)
python3 -I docs/validation/82/recompute.py OUT
```

`OUT` is `~/archive/research/82-table-accuracy/judge` on the machine that ran this. It holds the
images, materials, packs, verdicts and frozen comparison statements. They contain third-party
paper text (#84 U5), so they stay out of this public repository.
