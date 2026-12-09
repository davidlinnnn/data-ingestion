# #514: what a Source is shown around a kept offer, step by step

Output of `kept_offer_rows.py` on this branch's tip, one file per display variant. Each scenario is
a table: the step, each request's state and rows (state, error reason and time, details, take
time), the Document's readiness and `serving`, what the owner's store holds, and the handoff
record. A line starting `- FAIL` is a check that did not hold at that step.

| File | Variant |
|---|---|
| `default.md` | the specification as it stands: a stall shows on every waiting row of the record |
| `stall-by-offer.md` | a stall shows only on the rows its silent offer's revision reaches |
| `stall-none.md` | a kept offer's silent end shows no stall |
| `details-older.md` | a kept offer's progress is stored and shown on the older request's row |
| `skip-own.md` | a kept offer's `skipped` shows on the older request's row |

The 11 failures of `default.md`, `details-older.md` and `skip-own.md` are one finding: the older
round's silence shows `PROGRESS_STALLED` on the newer request's row (check 3). Whether that is
wanted is a question for the design ticket, not a defect of the rule.
