# #298: table accuracy with cell matching off, by #82's criteria

**Status: frozen before the first verdict.** The results follow once the judges are done.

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
git checkout docs/validation/199 src   # run.py writes its own evidence there
.venv/bin/python docs/validation/81/map_corpus.py $R/run1 $R/content
# the table list, then the rounds (OUT is $R/judge)
.venv/bin/python docs/validation/298/cellmatch.py inventory $R/content ~/archive $R/judge ~/archive/research/82-table-accuracy/judge
.venv/bin/python docs/validation/298/cellmatch.py pack $R/judge first
.venv/bin/python docs/validation/298/cellmatch.py second $R/judge   # the ids of the second round
.venv/bin/python docs/validation/298/cellmatch.py pack $R/judge second ID...
.venv/bin/python docs/validation/298/cellmatch.py score $R/judge
.venv/bin/python docs/validation/298/cellmatch.py compare
python3 -I docs/validation/82/recompute.py $R/judge docs/validation/298/inventory.json
```
