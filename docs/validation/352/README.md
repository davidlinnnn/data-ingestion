# #352: markdown@1 on #351's 20 documents with the DEV model

The full validation of the draft `markdown@1` profile, run under the user's approval of
2026-12-06 (option A: cap US$10 on the DEV model, Sonnet 5.5 at list price). The plan was posted
on the ticket and committed before any DEV call ([plan.md](plan.md), commit `1376ff62`, tree
`docs/validation/352` = `cf08dd20`). This page gives the verdict per category; adoption and release
stay the user's.

## DEV spend against the cap

**US$2.88 of US$10.00** (518 requests, 792,987 tokens in, 129,422 out), from the meter's ledger.

| Budget line | Requests | Tokens in / out | US$ | Estimate | Stops at |
|---|---|---|---|---|---|
| Workflow: Picture Interpretation | 92 | 306,471 / 43,281 | 1.046 | 1.09 | 1.64 |
| Workflow: Document Summary | 186 | 244,853 / 40,016 | 0.890 | 0.85 | 1.27 |
| Q22: one question | 1 | 1,276 / 186 | 0.004 | 0.01 | 0.01 |
| A7: planting | 79 | 30,780 / 18,609 | 0.248 | 0.15 | **0.23, reached** |
| A7: judging | 160 | 209,607 / 27,330 | 0.693 | 1.43 | 2.15 |

The A7 planting line passed 1.5 times its estimate after 79 of 141 cases: a plant answers about
235 tokens, not the 60 the estimate took from #353. The meter refused the rest as the plan says,
so **A7 covers 79 of the 141 kept sentences** (below). Finishing the other 62 would cost about
US$0.75 more; that needs a new word, not this run.

Subagent judges on the subscription, apart from the DEV key: 8 Opus 5.5 judge packs 642,810
tokens, 1 Fable 5.2 reader pack 79,301, the independent recompute 84,886; **807k of the 1.5M
allowed**.

## Verdict

| Category | markdown@1 (this run) | paper-pdf@1 | Verdict |
|---|---|---|---|
| Native content (text, coverage, reparse) | 20/20 documents pass; 917 blocks, 143 omitted ranges, 0 strict reparse differences; 70 mutation controls all caught; 652 CommonMark examples pass | — | **Adoptable** |
| Completion | 20/20 `complete`, 0 failed items | 21/21 (#233) | **Adoptable** |
| Picture OCR, #84's measure | 1717/1988 units (86.4 %) | 304/358 (84.9 %, #199, #233) | **Adoptable** |
| Picture OCR, stated normalisation / row view | 1727 (86.9 %) / 1813 (91.2 %) | — | reported |
| `figure_type` | 91/92; 90/91 without `routing.png` | 18/18 (#211, old prompt) | **Adoptable** |
| `caption` | 91/92 | — | **Adoptable** |
| `description` | 88/92 | 16/18 (#233, another rubric) | **Adoptable**, limitation declared |
| `chart_values` | 117/141 points; printed 29/29; read-off 88/112; maps 3/3 `[]` | diagnosis 83/88 (#233) | **Adopt with a declared limitation**; follow-up in § Open |
| Document Summary, A7 | 79 of 141 cases: severe 27/27, moderate 23/26, subtle 14/25; originals judged unsupported 1/79 | severe 50/51, moderate 45/49, subtle 25/46; 3/150 (#233) | **Adopt with a declared limitation** (A7 partial) |
| Summary rewrites | section 1/85 rewritten (1.2 %); overview 8 rewritten + 1 dropped of 57 (15.8 %) | section 6.5 % held-out, 10.5 % dev; overview 7.0 %, 5.1 % (#199) | reported; § Open |
| Q22 consumer check | pass: 6/6 predicates, answer 4/4 | — | **Pass** |
| A file near 20 MB | not run | — | **Not covered** (plan § Not covered) |

## Native content

[evidence-native.json](evidence-native.json). Every document's stored Canonical content against
its `main` file: no text changed or delivered in part, none twice, no setext heading read as
breaks, no difference when the body Markdown parses back under the strict standard, `validate`
passed in the run and again offline. Controls on each document's real content: a dropped block
fails COVERAGE (20/20), a changed text is caught (20/20), a duplicated block is caught (20/20), an
omitted range given another reason fails COVERAGE (10/10, the documents with an omitted range).
The CommonMark tests (`tests/test_markdown_mapping.py`, `tests/test_markdown_parse.py`) pass on
all 652 examples of the spec file (sha256 `d431b29d…2a20`, outside git).

## Picture OCR

[evidence-enrichment.json](evidence-enrichment.json) `ocr`. Unit = a gold transcript line split at
its tabs; 1,988 units on the 90 gold images with text. The scorer reproduces #84's 304/358 unit for
unit ([evidence-reproduce.json](evidence-reproduce.json)).

| View | Pass | Rate |
|---|---|---|
| #84's measure | 1717/1988 | 86.4 % |
| Stated normalisation | 1727/1988 | 86.9 % |
| Row view | 1813/1988 | 91.2 % |

- By figure type (#84's measure): screenshot 1410/1641, chart 154/177, diagram 98/106, table
  27/31, map 21/21, other 5/7, photo 2/5. Public images 962/1109, self-made 754/877.
- The row view joins boxes on one row; the gap it closes (96 units) is where the gold cuts a unit
  across boxes the OCR returns apart (a toolbar, a two-word cell), not a reading error.
  Largest: `guestbook-app.png` 9 → 25 of 27, `kubectl-terminal-en.png` 2 → 12 of 14,
  `change-request-form.png` 6 → 13 of 15.
- Images OCR finds no text in: 1 of 92, `s01-etch-daily-check/assets/ok.png`, which the gold also
  has without text. The gold's other image without text, `ng.png` (a cross mark), was read as `X`.
- The normalisation folds 10 more units than #84's measure; its rules were written before the dry
  run rehearsed the scorer (plan § Disclosure). Unicode category So also holds `°` and the
  squared unit signs, so the folded view also forgives a dropped `°`, which the plan's table does
  not say. Keeping those signs gives the same 1727: none of the 10 comes from them.

## Picture Interpretation

- **`figure_type`** 91/92. The miss: `p05-argocd-getting-started/docs/assets/create-app.png`
  (gold screenshot, answer other: a cropped button). `deploy-zh/assets/routing.png`, the disputed
  label, is answered as the gold; without it 90/91.
- **`caption` and `description`**, [evidence-judge.json](evidence-judge.json): Opus 5.5 judges at
  effort high, blind packs of 14 with 20 controls, every control caught (10 swapped, 10 with a
  number raised by 7). The judge failed 4 captions and 6 descriptions; a fresh Fable 5.2 reader,
  blind, upheld 1 caption and 4 descriptions and overturned the rest.
  - Caption: `p07-harbor-gc/docs/img/garbage-collection.png` calls a table empty that the image
    cuts off below its header.
  - Description: two SEM images given dimensions off their scale bars (`line-space-topdown.jpg`
    about 30 nm where the bar gives about 40; `sem-bridge.jpg` 40 and 50 nm where it gives about
    53 and 67), and two dashboards with a curve's peak put at the wrong place
    (`monitoring-dashboard-en.png`, `p10-k8s-dashboard-zh/images/docs/ui-dashboard.png`).
  - Declared limitation: a description may state a measurement read off a scale bar or a
    position on a curve that is off by more than the image allows.
- **`chart_values`** 117/141 points under the plan's rules. All 24 misses are one chart,
  `s07-fab-it-oncall/assets/latency-p95.png`: its hour axis (`00:00`, `02:00`, ...) came back as a
  number `x` (0, 2, ...) with no category, so no point binds. Read by hour (outside the plan's
  rules, after seeing the result), all 24 values are within tolerance. Every other chart binds and
  passes every point; the 3 wafer maps return `[]`.

## Document Summary

[evidence-summary.json](evidence-summary.json), [evidence-a7.json](evidence-a7.json).

- 17 documents summarized; the 3 shortest (`m1-sop`, `runbook-en`, `deploy-zh`) end `NO_TEXT`,
  too short for a summary. Per summarized document 10.9 requests and 16,757 tokens (in + out);
  the largest, `p09-k8s-logging-zh`, 24 requests and 49k.
- `prompt_tokens` beside the estimate `size()/2.6` (CJK weight 4.5), pooled per language: zh-TW
  46 requests, estimate 18.4 % low (median CJK share 0.24); zh-Hans 84, 1.6 % high (0.30); English
  56, 11.7 % low (0.00). Each request's pair is in the evidence.
- **A7**, #199's method on this run's 141 kept sentences in seed-155 order: the first 79 were
  planted (78 valid, 1 invalid plant); the planting line then reached its guard and the other 62
  were not sent.
  - Caught: severe 27/27 (fabrication 14/14, reversal 13/13); moderate 23/26 (comparison 7/7,
    causation 2/2, scope 6/7, subject 4/5, number 4/5); subtle 14/25 (modality 9/13, certainty
    5/12).
  - Originals judged unsupported: 1/79, a section sentence of `p05-argocd-getting-started`
    judged in a batch holding its section's rewritten sentence.
  - The one sentence the pipeline dropped (an overview sentence of `s06-lot-hold-release`) is
    judged unsupported again, before and after its rewrite: the drop was right.
  - 78 of the 79 unplanted judge requests are byte-equal to a verify request the pipeline sent
    (its receipts' `params_digest`); the other is the batch with the rewritten sentence, which
    the pipeline verified before the rewrite.
- Overview sentences are rewritten or dropped three times as often as #199's papers (15.8 %
  against 5–7 %); section sentences far less (1.2 %).

## Q22 consumer check

[evidence-q22.json](evidence-q22.json). On M1's content: the stop-and-notify text is the block at
line 5; the picture at line 6 is its child; both uses resolve to one artifact; the OCR of the
line-6 picture reads `不得略過品質檢查` and names both uses. The one DEV question, Q22's own, was
answered from the rendered content: stop and notify the owner, evidence line 5 and the warning
quoted at line 6 (and line 3). Pass.

## Independent recompute

A fresh agent, not shown `score.py` or the evidence, recomputed from the plan's text and the raw
outputs ([recompute.py](recompute.py)): OCR 1717 and 1727 of 1988, `figure_type` 91/92 and 90/91,
`chart_values` 117/141 (29/29, 88/112, latency-p95 0/24), maps 3/3, 20/20 complete, 1 image
without text: all equal. The row view gave 1812 against 1813: the plan says "boxes whose vertical
extents overlap by half the smaller height" without saying against what; the recompute groups
transitively, `score.py` against the row's extent so far, and "against every box of the row" gives
1822. One unit apart on `p02-ds-monitor/.../command-list.png`; the reported figure stays 1813.

## Open

- **`chart_values` on a time axis.** On `latency-p95.png` the hour axis came back as a numeric
  `x` while the gold keys it by category label, so the plan's binding rule binds none of its 24
  points. Whether the answer's shape (a printed axis label kept as `category`) or the gold's
  keying and the binding rule should change is a follow-up's question; the text is in the
  report to the main line.
- **Overview rewrites.** 15.8 % of overview sentences were rewritten or dropped against #199's
  5–7 %; this run does not say whether that is the documents' kind (procedures, short pages) or
  the overview prompt.
- **A7's other 62 cases** (about US$0.75) and **a file near 20 MB** (about US$90 on the DEV
  model) wait for the user's word.

## Departures from the plan

- A7 is partial (79 of 141), stopped by the planting line's 1.5x guard as the plan says.
- The recompute agrees on every number but the row view, 1812 against 1813 (§ Independent
  recompute); the plan said every number must agree. The plan's grouping text allows both.
- The meter numbered its raw request files from 1 in each invocation, so later invocations (the
  full run, Q22, A7) overwrote earlier files: of the workflow's 278 requests 26 raw files remain,
  and the `raw` ids of the overwritten rows in the ledger and `evidence-summary.json` no longer
  name their file. Every result is still in the run's receipts and stored objects (results, OCR
  lines, summary records, `q22.json`, `a7.json`); the lost files held the prompts and answers as
  sent. `run.py` now names each file by its invocation (changed after the run).
- The first full-run command failed before any request (the order was passed as one argument);
  rerun at once with the documents named. The smoke result was kept for `s06-lot-hold-release`,
  as the plan allows; the run commit is `1376ff62` for every document.
- `score.py`'s check that A7's judge requests equal the pipeline's was rewritten after the run:
  the first form read the overwritten raw files (it now uses the receipts' `params_digest`). No
  scoring rule changed.
- The judge pilot used 78k tokens per pack, so all 92 images were judged (no fallback sample).

## Raw outputs (outside git, `~/kp-data/352/`)

| File | sha256 |
|---|---|
| `ledger.jsonl` | `0818aa390fb9dfb25d6187916da09e3348941f0d48c9fede7623691f2b6bc436` |
| `dev/runs.json` | `dff1d244fee7a81555fb44916cc75e79b70d4e54fbe8dd6fa6991defca97261f` |
| `dev/a7.json` | `5aa34a5927227d2fe4c05c99cb28185b12e7fb1ea1ba1d48ca850e8269941f74` |
| `dev/q22.json` | `93e1e0baebd43af5b25a52a9b5922d0890af6c14a52c88344f461269635c4fe6` |
| `judge/key.json` | `2e889c056e9987cce95ab49d736fee29e63073e96fd3ae4dba71d60182815d75` |
| `judge/reader/01.json` | `785ee9a302aa470ece04c223998f06c0003407f1003f6db16ad131d2102b9fc9` |

Gold: `5403f27e…9dc6` (#351). Per-document content, results, OCR lines, summaries and receipts
are under `dev/<document>/`; `raw/` holds A7's requests and 26 of the workflow's (§ Departures).

## Reproduce

```
.venv/bin/python docs/validation/352/run.py dev <documents>   # DEV key sourced; the meter writes the ledger
.venv/bin/python docs/validation/352/run.py q22 | a7
.venv/bin/python docs/validation/352/score.py native | enrichment | summary | a7 | sheets | readers | judged
.venv/bin/python docs/validation/352/score.py reproduce
.venv/bin/python docs/validation/352/recompute.py
.venv/bin/python -m pytest docs/validation/352/test_score.py
```
