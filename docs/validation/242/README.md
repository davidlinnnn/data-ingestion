# #242: a ceiling test for re-parsing the tables d3 disputes with a VLM (Sonnet 5.5)

**Status: measured and judged. By the ticket's own rule, the route is worth measuring on the
company VLM. The hand-off goes to #203.**

Every number below comes from these files, written by script:

- `results.json`: per answer, the request, the write-back and d3 (`assess.py results`);
- `judged.json`: per table, the verdicts beside #298's (`assess.py score`);
- `report.json`: the derived counts (`report.py`).

No paper text, crop or model output is in the repository.

## What was run

- **Input, fixed before the first request** (`reparse.py prepare`, R/frozen.json):
  - #298's 55 decidable `disputed` tables: 38 per-row FAIL and 17 PASS. Each crop is the one
    table-status registered as evidence: the page at 144 dpi, cut to the layout box. That is
    the image a workflow would send.
  - #84 plan B's 7 fixed crops. Six of them are also among the 55, read from near-identical
    crops. The seventh, B-memory-r1, is P11-T01, which is `unverified` in #298.
- **Request.** One request per crop, 62 in all, no retry of an answer and no best-of.
  - B's `prompt.txt`, schema and Target line, unchanged; B's 7 texts equal B's frozen text byte
    for byte.
  - Sent on the Messages API with raw httpx (the repository's practice, no SDK): model
    `claude-sonnet-5-5`, adaptive thinking, effort `high`, `max_tokens` 32768 (B's cap,
    thinking included), streamed, no system prompt, no caching, no `output_config.format`.
    B's schema is not expressible as structured outputs, and B's `json_object` did not
    enforce it either.
  - Hard stop at USD 10, a constant of `reparse.py`'s stop rule. It did not fire.
- **Answers.** All 62 ended `end_turn` and passed B's strict parse. None needed a transport
  retry.
  - Only 3 of 62 carry thinking, 8,206 tokens in all: P04-T00, P09-T00 and P20-T01, the
    three largest outputs.
  - The model chose not to think on the rest.
- **Write-back.** Each answer goes through B's own write-back, unchanged: `protocol.parse`,
  then `normalized_panel`, then `policy.map_preserving_ownership`. The unit of every
  comparison is the crop.
  - Deviation: each of the 55 was mapped with its one target key. The page's other tables
    were not re-parsed, so `protocol.map_response`'s complete-page check is skipped.
  - On the 28 crops whose page holds only that table, the result was asserted equal to
    `protocol.map_response`'s.
  - B's 7 went through `protocol.map_response` per page, on B's baselines.
  - The document each of the 55 was mapped onto is proven to be #298's own: canonical mapping
    renders all of its tables to the content's blocks byte for byte.
  - **P01-T02 is not delivered.** The answer is valid, but B's mapper refuses #298's table
    itself: `rich targets and non-caption table children are unsupported`. It stays in every
    denominator as a fail.
  - Three crops came back multi-panel: P04-T01 (6 panels), P04-T03 (3) and
    B-skillopt-p8-table0 (6). Every headline is given with and without them.
- **d3.** d3-mini, revision `bd0090dd`, through the production `d3_check.request` and `parse`
  (table-status@1, t_d 0.306), run under `scripts/heavy-lock`.
  - Positive control: on #298's own 55 tables, p reproduced #298's `d3_p` exactly (largest
    difference 0.0).
  - Each delivered panel is checked as its own table node with the crop as evidence. That is
    what a workflow could run. A crop is `disputed` if any panel is.
  - The joined text of a multi-panel crop was checked too: all three are unverified, at p
    0.84, 0.90 and 0.91. A workflow could not use that form without a new reconstruction.
- **Judges.** 54 tables, Opus 5.5 agent sessions at effort high, one per pack. Judges are blind
  to the status, to #298's verdicts and to the parser.
  - The task text is #82's `judge.md` plus criteria §1–§5, byte-identical to #298's
    (sha256 `e1745f3c`).
  - The material is #298's images, text layer and caption. Only the delivered table changes:
    canonical mapping's Markdown of each panel, under B's panel title line.
  - The delivered Markdown carries the grid's cell texts on 54 of 54.
  - **Two rounds.** Criteria §6, plus #298's own rule (every fail of a table #298 passed),
    named all 54 for a second judge, and 54 second verdicts came back.
  - No table's outcome differs between the rounds, so no third reading was needed.
  - Two tables differ only in `pass_cellwise`: P04-T00 and P20-T01, false in the first round
    and true in the second. The scorer keeps the first reading, as #82's and #298's scorers
    do. §6 settles only a disagreement on the outcome, and §4 says the cell-by-cell reading
    does not change the verdict. Under the second reading the cell-wise pass count is 50, not
    48.
- **Control, outside the 54.** One table judged pass with 0 errors in both rounds (P09-T05,
  complex, 300 data points) was given to a fresh judge with three planted changes: a digit
  in two cells and two neighbouring values swapped.
  - The judge cited all 3 of 3 (4 errors, the swap counted as two) and passed the table
    under the 5% rule (4/300).
  - It shows that a pass here is a cell-by-cell reading. It enters no count.
- **Blindness limits.**
  - The packs name only a neutral directory, a link into the raw directory. `ls -l` shows
    the real name.
  - The form is a fingerprint. All 54 are Markdown, where 30 of the 55 were HTML in #298,
    because B's grids have no spans. Header paths are joined with " / ", and some tables gain
    B's `Section` column.
- **B's 7.** One Opus 5.5 session at effort high, with B's frozen rubric and worksheets, B's
  `document.json`, `bindings.json` and `document.md`, the baselines, and the crops.

## The ticket's acceptance

**1. The 55 beside #298's TableFormer verdicts, and B's 7 beside Sol.** Per table: `judged.json`.
Per-row verdict; not delivered counts as a fail.

| #298 (TableFormer) | Sonnet 5.5 re-parse | All 55 | Without multi-panel (53) |
|---|---|---|---|
| fail | pass | 36 | 34 |
| fail | fail | 1 (P14-T02) | 1 |
| fail | not delivered | 1 (P01-T02) | 1 |
| pass | pass | 17 | 17 |
| pass | fail | 0 | 0 |

Cell-wise reading (first round):

| #298 cell-wise | Re-parse cell-wise | All 55 | Without multi-panel |
|---|---|---|---|
| fail | pass | 33 | 32 |
| fail | fail | 6 | 5 |
| fail | not delivered | 1 | 1 |
| pass | pass | 15 | 15 |

B's 7 under B's rubric (`report.json` `seven`; Sol's from B's archived evaluation):

| Case | Sonnet 5.5 (effort high) | Sol (effort low) |
|---|---|---|
| G1-T01 | pass, 6/6, comparisons 3/3 | pass, 6/6, 3/3 |
| G1-T02 | pass, 82/84, 8/8 | pass, 84/84, 8/8 |
| G1-T04 | **pass, 300/300, 5/5** | **fail, 198/300, 4/5** |
| G1-T05 | not passed (`partial`), 80/80, 7/7 | pass, 80/80, 7/7 |
| paper09-p17-table1 | pass, 90/90 | pass, 90/90 |
| skillopt-p8-table1 | pass, 24/24 | pass, 24/24 |
| table-math | pass, 4/4 | pass, 4/4 |

Not like for like:
- **Effort.** Sol ran at `low`.
- **Evaluator.** Sol was scored by a script with recorded source correspondences
  (`evaluate.py`); Sonnet by one judge session.
- **G1-T05.** Every number and comparison is right. The judge scored it `partial` because the
  table owns no caption in Core (`captions: []`). The baseline has no native link either, and
  the rubric does not cover that case.
  - Sol's delivery lacks the same link: same write-back, `captions: []`.
  - B's evaluation of Sol checks captions only against the baseline, so the missing link
    passed there.
  - Under that treatment G1-T05 passes, and Sonnet passes 7/7 against Sol's 6/7.
- **T04** is the point of the comparison. Sol's family error (Qwen2-1.5b for Qwen2.5) is
  absent: 300/300 with bindings.

**2. Of the 38 FAIL, how many pass after re-parsing; of the 17 PASS, how many stay pass.**

| Group | Per-row pass | Cell-wise pass | Without multi-panel, per row |
|---|---|---|---|
| 38 FAIL | 36 | 32 | 34 of 36 |
| 17 PASS | 17 | 16 | 17 of 17 |

**3. d3 p and `disputed` per answer.** Per answer, `results.json` holds the panels' p values,
the joined p, the status and the control p.

| Group | Disputed | Unverified | Not checked |
|---|---|---|---|
| #298 fail (38) | 3: P05-T04, P18-T02, P19-T01 | 34 | 1 (P01-T02) |
| #298 pass (17) | 3: P01-T03, P03-T03, P10-T01 | 14 | 0 |
| B (7) | 1: B-wikiskill-p13-table0, the same table as P01-T03 | 6 | 0 |

Against the verdicts:
- All 6 `disputed` answers are judged pass (lowest-panel p 0.11–0.28).
- The one judged fail, P14-T02, is `unverified` (p 0.76).
- The passes that carry errors (next section) are all `unverified`: P04-T01 at 0.71,
  P11-T02 at 0.48, P20-T01 at 0.51.

On this set, d3 at 0.306 as a check on re-parsed tables flagged 6 correct tables and caught
neither the one wrong table nor any altered value inside a pass. It does not see the
re-parse's error mode. Without the multi-panel crops nothing changes: their panels are all
unverified.

**4. Latency, tokens and cost** (`report.json` `cost`; per table in `results.json`).

| | Latency (s) | Input tokens | Output tokens |
|---|---|---|---|
| Sum over 62 | 927.7 | 166,100 | 191,839 (8,206 thinking) |
| Median per table | 8.7 | 2,588.5 | 1,580 |
| Largest table | 88.5 | 3,894 | 18,971 |

- Cost: **USD 2.25** for 62 requests, at USD 2 per million input tokens and USD 10 per million
  output tokens.
- Sol ran at `low` effort, so tokens and latency against Sol are not like for like.

**5. The decision.** See [Conclusion](#conclusion): worth measuring on the company VLM. The
hand-off follows below.

**6. Held-out.** It is in the hand-off below: the 28 OmniDocBench pages, after the user's
consent.

**7. Report here, nothing of the papers in the repository.** This directory holds code, ids,
counts and hashes. The raw material is under R (see Reproduction).

## Errors inside passes, and the retest

A complex table passes at up to 5% errors. Three passes carry errors, and both rounds cite the
same errors (`report.json` `errors_in_passes`):

| Table | Errors / data points (first; second) | Kind |
|---|---|---|
| P04-T01 | 4/84; 4/84 | 4 altered digits |
| P11-T02 | 1/135; 1/135 | 1 altered digit |
| P20-T01 | 3/250; 3/248 | 2 altered digits, 1 lost minus sign |

- The one fail, P14-T02, is a general table with one word altered in a text cell.
- Every error is `altered`: a value changed in the right cell, with the layout right.
- That is the re-parse's own error mode. It is not TableFormer's. On the same 38 FAIL, #298's
  judges cited 345 association, 93 extra, 96 altered and 54 missing errors (some are lower
  bounds).

**What a reader of a re-parsed "pass" must know.**
- On a complex table, up to 5% of values may be wrong while every row and column is right.
- The wrong values look plausible: a neighbouring digit, a dropped sign.
- Neither the structure nor d3 at this threshold reveals them.
- Five passes are not cell-wise passes (first reading): P01-T03, P04-T00, P04-T03, P04-T04
  and P20-T01.

**Test-retest** (`results.json` `retest`). Six B crops are also among the 55, so each of these
tables was read twice from near-identical crops.
- 3 pairs are cell-for-cell identical: P09-T07, P04-T02 and P01-T03.
- P09-T06 differs in 3 cells, none in digits.
- P01-T06 differs in 8 cells, none in digits.
- P04-T01 differs in 4 cells, all 4 in digits, and both readings carry digit errors. This run's
  judges (#82's criteria) found 4/84 on one reading; B's evaluator found 2/84 on the other
  (G1-T02).
- So the altered digits vary from one request to the next. Even on the identical pairs, d3's
  p differs by 0.016–0.048, from the crop and caption alone.

## Conclusion

The ticket's rule: if Sonnet 5.5 cannot fix them, the route ends; if it can, it is worth
measuring on the company VLM.

- Of the 38 tables TableFormer got wrong, 36 pass after one re-parse each. One fails (a word
  altered), and one could not be written back by B's mapper.
- All 17 tables TableFormer got right stay right.
- On B's seven, T04 (Sol's failure) passes 300/300.
- **The route is worth measuring on the company VLM**, after #203 has set the d3 threshold.

What this run does **not** show:

- **Not the company model.** Sonnet 5.5 is a DEV-only ceiling.
- **Not a workflow.** One request per crop, with no Enrichment, retry or second d3 in a
  pipeline. P01-T02 shows that B's write-back refuses some native tables.
- **Not production cost or latency.** The figures are Sonnet's at effort `high`, where it
  rarely thought.
- **Not a good trigger by itself.** d3 sends tables that were already right: the 17, of which
  the re-parse kept 17 right, with errors inside the passes as above. At 0.306, d3 on the
  re-parse flagged 6 right tables and missed the one wrong one.
- **Not the 13 FAILs d3 never flags.** It says nothing about the 13 `unverified` FAILs, which
  this route cannot reach.
- **Not held out.** Every input comes from the same 20 corpus papers.

**Hand-off to #203** (or a new ticket):
- **Tables to measure:** the same 55 crops and B's 7.
- **Criteria:** `docs/validation/82/criteria.md` (per row decides the verdict; cell-wise
  recorded), and B's rubric for B's 7. Report d3 on each panel as here.
- **Held out:** the 28 OmniDocBench table-stratum pages fixed in #84. No such page goes to
  Sonnet before the user consents: the licence is research and non-commercial only.
- **What else to record:** the error kinds inside passes, and a retest of a few crops.

## Reproduction

```sh
A=~/archive; R=$A/research/242-table-vlm-reparse
OUT=$A/research/table-judging-2026-12-08   # a link to $R/judge; $OUT-b links to $R/judge-b
.venv/bin/python docs/validation/242/reparse.py prepare $A $R        # refuses a changed frozen.json
set -a; . ~/.config/kp-dev/anthropic.env; set +a                     # same shell as the next line
.venv/bin/python docs/validation/242/reparse.py run $A $R 10.00      # the 62 requests
.venv/bin/python docs/validation/242/assess.py writeback $A $R
scripts/heavy-lock 242-d3 -- env HF_HUB_OFFLINE=1 .venv/bin/python docs/validation/242/assess.py d3 $A $R \
    ~/models/issue84/w4b-d3-models/d3-mini ~/archive/data-ingestion-153-untracked/d3-runtime/venv/bin/python
.venv/bin/python docs/validation/242/assess.py results $A $R
.venv/bin/python docs/validation/242/assess.py packs $A $R $OUT      # first round, self-check, B's pack
.venv/bin/python docs/validation/242/assess.py second $OUT           # then: pack $OUT second ID...
.venv/bin/python docs/validation/242/assess.py score $OUT
.venv/bin/python docs/validation/242/report.py $A $OUT $OUT-b
PYTHONPATH=docs/validation/242 .venv/bin/python -m pytest docs/validation/242
```

- **Raw material** (outside git), under R: `ledger.jsonl` (intent and result lines), `responses/`
  (streams and answers), `writeback/`, `d3.json` and its log, `judge/` (packs, material,
  verdicts first and second, the control) and `judge-b/` (B's pack and results).
- **Rerun trap:** `packs` checks every `first-*.md` once, so remove the control pack
  `first-21.md` before running it again.
- **sha256:**
  - `frozen.json` `bc21264f…14df`
  - `inventory.json` `3ad766b5…a380`
  - `counts.json` `a646f36a…32d0`
  - `ledger.jsonl` `4664795d…5b0ef`
  - `d3.json` `b3e53f5e…295b`
  - `control-planted.json` `435d35d0…b267`
  - judge task `e1745f3c3e63fa7d35598aeee574162b65753e1823f07df5b8451711f9af9456`
