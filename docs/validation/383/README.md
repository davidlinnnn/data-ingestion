# #383 The overview prompt, overview_text and the overview's planned requests

No model was called: the DEV fake of the summary model (`tests/summary.py`) answered, in process.

## Which requests change: #199's 21 stored documents ([`changes_199.py`](changes_199.py))

Each stored `assembly.json` of #199's runs went through the summary's three entry points on the
tree before #383 and on this branch, with the fake (a "7" in a sentence fails its first verify, so
repairs are sent too). Requests are grouped by the step that sends them and compared by sha256.
In every document the only step that changed is the overview reduce, the prompt #383 rewrote. The
map, verify, repair, the overview verify after the reduce, and the plan (so the request cap and
the budget) are unchanged. None of the 21 condense their overview or split a section, so the
section reduce and the overview condense steps never run. The fake writes every overview sentence
from its statements word for word, so this cannot show what a real model writes after the
reduce: that is #375's.

| Document | Steps changed | Planned (chunks, overview) | Cap | Budget s (overview share) |
|---|---|---|---|---|
| doc_03ccd0ae | overview reduce | [144, 28] → [144, 28] | 3,116 → 3,116 | 900 (16.8) → 900 (16.8) |
| doc_217c1ac0 | overview reduce | [98, 19] → [98, 19] | 2,126 → 2,126 | 900 (12.0) → 900 (12.0) |
| doc_260727c7 | overview reduce | [84, 16] → [84, 16] | 1,820 → 1,820 | 900 (9.6) → 900 (9.6) |
| doc_2893fe55 | overview reduce | [140, 25] → [140, 25] | 2,990 → 2,990 | 900 (16.8) → 900 (16.8) |
| doc_44d8abc9 | overview reduce | [64, 16] → [64, 16] | 1,460 → 1,460 | 900 (9.6) → 900 (9.6) |
| doc_4af90c2d | overview reduce | [106, 22] → [106, 22] | 2,324 → 2,324 | 900 (14.4) → 900 (14.4) |
| doc_605f35a5 | overview reduce | [204, 40] → [204, 102] | 4,412 → 5,528 | 900 (24.0) → 900 (62.4) |
| doc_61cc0e44 | overview reduce | [60, 16] → [60, 16] | 1,388 → 1,388 | 900 (9.6) → 900 (9.6) |
| doc_65afc6e1 | overview reduce | [122, 22] → [122, 22] | 2,612 → 2,612 | 900 (14.4) → 900 (14.4) |
| doc_7513023f | overview reduce | [78, 16] → [78, 16] | 1,712 → 1,712 | 900 (9.6) → 900 (9.6) |
| doc_87f7f0f3 | overview reduce | [120, 22] → [120, 22] | 2,576 → 2,576 | 900 (14.4) → 900 (14.4) |
| doc_89cfc9d8 | overview reduce | [108, 19] → [108, 19] | 2,306 → 2,306 | 900 (12.0) → 900 (12.0) |
| doc_97781b82 | overview reduce | [70, 16] → [70, 16] | 1,568 → 1,568 | 900 (9.6) → 900 (9.6) |
| doc_9f3f4310 | overview reduce | [110, 22] → [110, 22] | 2,396 → 2,396 | 900 (14.4) → 900 (14.4) |
| doc_b92a8992 | overview reduce | [186, 34] → [186, 34] | 3,980 → 3,980 | 900 (21.6) → 900 (21.6) |
| doc_c206af4e | overview reduce | [90, 19] → [90, 19] | 1,982 → 1,982 | 900 (12.0) → 900 (12.0) |
| doc_d9e08c61 | overview reduce | [130, 25] → [130, 25] | 2,810 → 2,810 | 900 (16.8) → 900 (16.8) |
| doc_e951bbb8 | overview reduce | [64, 16] → [64, 16] | 1,460 → 1,460 | 900 (9.6) → 900 (9.6) |
| doc_ea284fb1 | overview reduce | [122, 22] → [122, 22] | 2,612 → 2,612 | 900 (14.4) → 900 (14.4) |
| doc_eb3e7a5a | overview reduce | [86, 16] → [86, 16] | 1,856 → 1,856 | 900 (9.6) → 900 (9.6) |
| doc_fec32b52 | overview reduce | [122, 22] → [122, 22] | 2,612 → 2,612 | 900 (14.4) → 900 (14.4) |
documents per changed step: {'overview reduce': 21}; caps lower than before: 0

## Planned against sent ([`planned.py`](planned.py))

#371's `sizes.py` shapes at 20 MB, fake sentences of 35 words, both citation modes. With the stock
fakes no sentence is repaired, and the overview Activity sends far less than planned even before
#383: `planned()` counts a repair and a second verify for every sentence. The rows that test the
count are those where every sentence fails its first verify (`repairing_every`): before #383
every one of the 20 rows sent more than planned (the script exits 1 on that tree: its negative
control), now none does. The 1 MB rows run in CI
(`test_the_overview_activity_sends_at_most_its_planned_requests_each_sentence_repaired`); the
chunk Activities send exactly what `planned()` counts for them in every row.

| Language | Section chars | Sent: one / every | Sent, every sentence repaired: one / every | Planned before | Planned now |
|---|---|---|---|---|---|
| en | 1200 | 1,248 / 1,248 | 3,526 / 3,526 | 2,874 | 4,146 |
| en | 5000 | 1,226 / 1,226 | 3,464 / 3,464 | 2,842 | 4,084 |
| en | 20000 | 674 / 674 | 1,912 / 1,912 | 1,600 | 2,170 |
| en | 100000 | 1,979 / 1,979 | 5,513 / 5,513 | 5,482 | 5,575 |
| en | no headings | 392 / 392 | 1,104 / 1,104 | 949 | 1,290 |
| zh | 1200 | 1,182 / 1,182 | 3,340 / 3,340 | 2,874 | 4,115 |
| zh | 5000 | 1,027 / 1,027 | 2,905 / 2,905 | 2,501 | 3,557 |
| zh | 20000 | 386 / 386 | 1,104 / 1,104 | 798 | 1,263 |
| zh | 100000 | 1,016 / 1,016 | 2,838 / 2,838 | 2,837 | 2,851 |
| zh | no headings | 348 / 348 | 980 / 980 | 887 | 1,197 |

`planned()` now counts a reduce run as at most GROUP statements and at most GROUP_SIZE of prompt,
each statement a line of a 35-word sentence (SENTENCE_SIZE, 255 of `size()`: the mean of #199's
962 section sentences, 36 words) under its heading, every line as long as the longest
(`test_the_overview_plan_holds_when_some_headings_are_much_longer_than_others`). The stand-in of
#372's `run.py` writes Chinese sentences of about 900 of `size()`, so its zh-20mb overview (5,051
sent without repairs) still exceeds the new plan (3,678); real sentences of the asked length are
what the plan is for.

## Rerun

```sh
PYTHONPATH=<tree> uv run --frozen python docs/validation/383/changes_199.py digest OUT_JSON ASSEMBLY...
PYTHONPATH=. uv run --frozen python docs/validation/383/changes_199.py compare BEFORE_JSON AFTER_JSON
PYTHONPATH=. uv run --frozen python docs/validation/383/planned.py 1 20
```

ASSEMBLY: each stored `assembly.json` of #199's runs, outside the repository. `planned.py` takes
about 4 minutes for 1 and 20 MB.
