# #82 table criteria (frozen before the first verdict)

The rules every table verdict of #82 follows. They write the user's rulings Q12–Q16 (#84 body,
2026-10-13) and U2 (2026-10-20) as checkable steps, and adopt #84's adjudication boundary
(W3c `adjudication-method.md`, rules 1–5) so that #84's E0 verdicts are comparable. A change
after the freeze commit is a dated amendment at the end of this file, and every table judged
before it is judged again.

## 1. What is judged

- **The unit** is one delivered table: a table block of the Canonical content and its
  `table-status` item. #233's run delivers 167 in the 20 corpus papers, each on one page.
- **The judged artifact** is the block's `markdown`: a Markdown table, or docling's HTML when a
  cell spans. That is what a reader gets. `prepare.py` checks that it carries the same cell
  texts as the item's `grid`.
- **The answer** is the source page image. The PDF text layer is a digit aid only, since the
  delivered cell texts come from it too.
- **Buckets outside the pass rate**, each counted and listed:
  - `document_index`: a block docling labels `document_index` (a contents page). It has no
    data points by rule.
  - `not_a_table`: the source region holds no table (a figure, a code or prompt box, running
    text).
  - `undelivered`: a source table with a caption (`Table N`) that has no table block. It is a
    gap in the inventory, not a verdict; a key comparison on it is wrong (§5).

## 2. Classification (Q13)

Decided from the source alone, before the delivered table is read. A table is **complex** when
any of these holds, otherwise **general**:

1. multi-level headers, or merged cells that decide which row or column a value belongs to;
2. several sub-tables, conditions or column structures in one table;
3. a cell holding several values that each need their own mapping;
4. the table continues across pages (Q15).

## 3. Data points

- A **data point** is one value in a body cell together with its row key and column key(s): the
  headers and row labels that give it its meaning. Header and row-label cells are keys, not
  data points.
- A body cell with several numbers (a score and its gain, a mean and its deviation) holds one
  data point per number. A non-numeric body cell (a word, a mark such as ✓) is one data point.
- **Harmless normalisation:** whitespace, thousands separators, the minus sign's character,
  bold or italic markers. Signs, exponents, units, percent signs, meaningful precision and any
  symbol the table or caption defines (such as `*` for significance) are part of the value.
- **Source ambiguity (Q16):** a data point whose row, column or value the source page itself
  leaves undecidable is counted apart, with its location, and is not in the denominator. A
  model's difficulty is never source ambiguity.

## 4. Errors and the verdict

A data point is correct only when the delivered table itself states its value under its keys
(#84 rule 1). Errors, each counted once:

| Error | Meaning |
|---|---|
| `missing` | the value is absent from the delivered table |
| `altered` | the value is present but changed beyond §3's normalisation |
| `extra` | the delivered table holds a value the source table does not, or a value twice |
| `association` | the value is under the wrong row or column key; or several values share one cell or one key so that the delivered table does not say which is which; or a header is shifted so its keys point at the wrong values |

How to read the delivered table (#84 rules 2–4):

- A value counts as found only through the delivered table's own labels, order and
  boundaries. Seeing the number somewhere in the output is not enough.
- **Ordered record reading** (a packed grid is not by itself an error). Read the delivered
  header row left to right across its cells: when it states the value keys in order, and a
  delivered row, read left to right across its cells, gives its label and then its values
  complete and in that order, the row's data points are correct even where several values share
  a cell or a row's values run over a cell boundary. Empty cells are skipped. Two source rows
  packed into one delivered row are read the same way when each row's own label (such as
  `+ variant`) comes before its own values. The structural defect is still recorded.
- **A contrary key wins** over ordered reading. A value sits under a contrary key when the header
  of its cell names one or more value keys and none of them is its own; it is then an
  association error, even if ordered reading would put it right. A value under an empty header,
  or under a header cell that lists several keys including its own, is not under a contrary key.
- **Read cell by cell too.** For each `pass`, also say whether the table passes without ordered
  record reading, that is, with every value alone in a cell whose header names its key
  (`pass_cellwise`). This second reading does not change the verdict.
- Never fill a gap from the source, reorder values, or zip a run of numbers onto keys when the
  run is not a complete ordered row as above (for example a row one value short, where only the
  source tells which key lacks its value). A relation that can be read only that way is an
  error.

Verdict per table:

- **general**: `pass` with zero errors, otherwise `fail`;
- **complex**: `pass` when errors ÷ data points ≤ 5 %, otherwise `fail`;
- **fragment of a cross-page table** (Q15): judged as delivered; the logical table it belongs to
  fails Q15, because `paper-pdf@1` does not join fragments;
- `unjudgeable` only when no data point can be decided from the source, with the reason.

A `fail` names its errors, each with the source value, its keys and what the delivered table
shows, so that a script can find them. A `fail` may stop once it is established (general: one
error; complex: errors above 5 % of a stated data-point count); its error count is then a lower
bound, marked as such. A `pass` checks every data point.

## 5. Key comparisons (Q11 A)

- **Source:** the paper's body text only (no table block), extracted before any verdict.
- **What counts:** a statement that compares named methods, models or settings on a metric and
  rests on a table's values: it names the table, or its values appear in one. Statements about
  figures only are out.
- **Cap and priority:** at most 5 per paper, taken in this order: abstract, introduction,
  conclusion, then the results sections in reading order.
- **Correct** when every value the comparison rests on is a correct data point (§4) of the
  delivered table, so that a reader of the delivered table alone reaches the same comparison.
  Otherwise **wrong**; a comparison on an `undelivered` table is wrong.
- **Not on this table** when the source table itself does not hold a value the comparison rests
  on (it sits in another table or a figure). Such a comparison is neither correct nor wrong; it
  is listed apart.

## 6. Judges

- Judges are agent sessions of the ceiling model, blind to the item's `status`, its d3 signal
  and every earlier verdict. Each table is judged once in the first pass.
- Each judge sees, per table: the whole page with the table's box marked, a zoomed crop with a
  wide margin, the text layer of that region (lines with word positions), the delivered
  `markdown`, the caption block if any, and the key comparisons on that table.
- **Every first-pass `pass` gets a second, independent judge**, selected by outcome so that
  judges stay blind to the status. A disagreement is settled by a third reading, recorded.
- Every first-pass `not_a_table` gets a second judge too, since it takes the table out of the
  rate.
- So does every first-pass `fail` that makes a key comparison wrong or is delivered as
  `unverified`, since the verdict and the reader rule rest on those.
- A fixed random sample of first-pass `fail`s (seed and size in `inventory.json`) gets a second
  judge too, to measure agreement on fails.
- **Blind controls:** #84's 15 decided E0 tables (6 `PASS`, 9 `FAIL`, cell-identical to these
  tables by #132's t3) and the 11 tables of papers 1 and 8 that #161 read as wrong. Their
  agreement is reported; the controls do not overwrite a verdict.

## 7. What the report counts

- The pass rate of judgeable tables (U2), split general / complex and Markdown / HTML, each with
  numerator and denominator; no rate averaged across tables (Q13).
- Errors per type at the data-point level, lower bounds marked.
- Status against verdict (`disputed` / `unverified` × `pass` / `fail`).
- Each key comparison, correct or wrong, with its table's status.
- The buckets of §1, the Q16 points, the Q15 fragments, and the judges' agreement.

## Amendments

**2026-12-01, after the first smoke (3 tables, before any other verdict).** §4's sentence on
squeezed columns said "a complete ordered header for that cell". The smoke judge applied it cell
by cell, so a row whose values run over a cell boundary failed even when the header row lists the
keys in order and the row keeps all its values in order. #84's audit, whose boundary this file
adopts and whose verdicts are the E0 controls, read it per row ("packed grid is not automatically
semantic failure; ordered record reading allowed only without contrary typed metric-cell
relation", W3c `regression-audit/adjudication.json`, rules 2). §4 now states that reading, with
what a contrary key is, and keeps the cell-by-cell reading as a second answer on every `pass`
(`pass_cellwise`). §5 gains `not_on_this_table` for a comparison whose values sit in another
table (the extractors tied a comparison to one table even when it rests on two). The three
smoke tables are judged again, by two independent judges with three more tables, before the
first round.

**2026-12-01, after the first round, before any second-round verdict.** §6 adds a second judge
on every first-round `not_a_table` (8 tables): one judge alone should not take a table out of the
denominator. This adds a check and relaxes none; §1–§5, which the judges read, are unchanged.

**2026-12-01, after the report (no verdict changes).** Recorded at review:

- §4's example row label in the amendment above was a corpus paper's label (public repository,
  #84 U5); it now reads `+ variant`. The judges read the original label; the rule is unchanged.
- The first amendment is more lenient than the frozen sentence. The 3 smoke tables it followed
  were controls (two #84 E0 tables, one of #161's), and so were 5 of the 6 re-smoke tables. The
  report gives the control agreement without them too.
- `inventory.json`'s E0 controls carry `by_hand` (from #84's q13-summary.md source column and its
  audits) in place of the frozen `manual` flag, which was `false` for all 15, and the label #153
  gave the same table by cell position (`153`). Neither touches a verdict.
- The branch's commits were rewritten twice before anything was pushed, with author and
  committer dates kept: a field of `keycomp-manifest.json` renamed from a name the secret
  scanner flags (`comparisons_sha256`; the hash is unchanged), and the example label above
  removed from every commit. The judges' copy of §1–§5, outside git, holds the original label.

**2026-12-01, after the report, before any of these verdicts.** §6 adds a second judge on every
first-round `fail` that makes a key comparison wrong or is delivered as `unverified` (27 tables,
24 not yet judged twice). The cases handed to the user and to #295 should not rest on one
reading. This adds a check and relaxes none; §1–§5 are unchanged.
