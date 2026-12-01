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
- Several columns squeezed into one cell are not by themselves an error when the delivered
  table states a complete ordered header for that cell and keeps each row's values complete
  and in that order. The structural defect is still recorded.
- An explicit cell assignment wins: a value placed in the cell of another key is an
  association error, even if flattening the row would put it back.
- Never fill a gap from the source, reorder values or zip an unlabelled run of numbers onto
  keys. A relation that can be read only that way is an error.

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

## 6. Judges

- Judges are agent sessions of the ceiling model, blind to the item's `status`, its d3 signal
  and every earlier verdict. Each table is judged once in the first pass.
- Each judge sees, per table: the whole page with the table's box marked, a zoomed crop with a
  wide margin, the text layer of that region (lines with word positions), the delivered
  `markdown`, the caption block if any, and the key comparisons on that table.
- **Every first-pass `pass` gets a second, independent judge**, selected by outcome so that
  judges stay blind to the status. A disagreement is settled by a third reading, recorded.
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

None yet.
