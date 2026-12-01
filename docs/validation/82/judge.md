# #82 judge instructions

You judge tables that a PDF pipeline extracted from research papers, against the source page.
For each table in your pack you get the page with the extracted table's box marked in red, a
zoomed crop of the same region with a wide margin, the text layer of that region, the delivered
table (what a reader of the extraction gets) and the key comparisons that rest on it.

Read only your pack file, the images it names and this file. Do not open any other file of the
repository or of the archive. Judge each table on its own; do not guess what other judges or
tools decided.

The rules are §1–§5 of the criteria, copied below this procedure. They are fixed; apply them as
written. Where a case is not covered, write what you did in `notes`.

## Procedure, per table

1. **Is it a table?** Look at the boxed region on the page image. If it holds no table (a figure,
   a code or prompt box, a case-study box, running text), set `bucket` to `not_a_table`, give the
   reason in `notes`, answer its key comparisons as `wrong`, and go to the next table.
2. **Does the box hold the whole table?** Rows or columns of the source table outside the red box
   are part of the source table; their values are `missing` from the delivered table.
3. **Classify** the source table as `general` or `complex` (§2), from the source alone, before
   reading the delivered table. Note `continued: true` when the page shows the table continues
   from or onto another page.
4. **Count the data points** of the source table (§3): every value in a body cell, one per
   number. Give the count exactly when you can; otherwise a careful count of rows × value columns,
   with `data_points_exact: false`. List source-ambiguous points (§3, Q16) apart.
5. **Check the delivered table** row by row against the source (§4). Use the text layer to confirm
   digits; the page image decides layout and meaning. Record each error with the source value,
   its row key and column key, and what the delivered table shows instead (or `absent`).
6. **Verdict** (§4). A `pass` checks every data point. A `fail` may stop once established; then
   set `errors_complete: false`. For a `pass`, also set `pass_cellwise` (§4, "Read cell by cell
   too"); for any other verdict it is `null`.
7. **Key comparisons** (§5): for each one listed, `correct` only if every value it rests on is a
   correct data point of the delivered table; `not_on_this_table` when the source table itself
   does not hold a value it rests on; otherwise `wrong`. Say why in one line.
8. **Write** the verdict file named in the pack, exactly in this shape (JSON, UTF-8):

```json
{
  "id": "P01-T00",
  "round": "first",
  "bucket": null,
  "q13": "general",
  "q13_reasons": [],
  "continued": false,
  "data_points": 42,
  "data_points_exact": true,
  "ambiguous": [{"where": "row 'X', column 'Y'", "why": "the source itself ..."}],
  "errors": [{"type": "association", "value": "85.3", "row_key": "Ours", "col_key": "GAIA / Level 1",
              "delivered": "in the row of 'Baseline' under 'Level 2'"}],
  "errors_complete": true,
  "structural_defects": ["two header levels flattened into one row"],
  "verdict": "fail",
  "pass_cellwise": null,
  "unjudgeable_reason": null,
  "key_comparisons": [{"id": "P01-K1", "result": "correct", "why": "both values under the right keys"}],
  "notes": ""
}
```

- `round` is the round named in your pack's title (`first`, `second`, `smoke`).
- `bucket` is `null` or `not_a_table`; with `not_a_table`, `verdict` is `null`.
- `q13_reasons` lists the numbers of §2 that make the table complex (empty for general).
- `type` is one of `missing`, `altered`, `extra`, `association` (§4).
- `verdict` is `pass`, `fail` or `unjudgeable` (with `unjudgeable_reason`).
- `pass_cellwise` is `true` or `false` on a `pass`, `null` otherwise.
- a key comparison's `result` is `correct`, `wrong` or `not_on_this_table`.

When the pack is done, reply with one line per table, `id verdict errors`, and nothing else.
