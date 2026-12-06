# #402 Markdown `main` at 5 MB: the limit, the budgets and the polling time recomputed

The user's ruling of 2026-12-06: the Markdown `main` limit is 5 MB, counted as the platform API
counts its 50 MB, 5 × 2²⁰ = 5,242,880 bytes. It replaces the 20 MB of 2026-12-05 (#374): 20 and
50 MB are sizes of uploaded PDF and PPTX files, and plain-text Markdown is rarely that large.
Attachment images are not part of `main`; their two limits are unchanged.

- **The limit.** `preflight.max_bytes: 5242880` in the draft profile
  (`tests/profiles/markdown-dev.yaml`). Test:
  `test_the_draft_profile_takes_a_main_file_of_5_mib_and_not_one_byte_more` (5,242,880 bytes
  pass prepare, one more is refused `SIZE_LIMIT_EXCEEDED` with `limit` and `actual`).
- **Unchanged:** the `summary_chunks` child workflows, the progress reports, `due_at` and the
  overdue gauges (the worst 5 MB shape still plans more than 1,000 chunks and its summary still
  runs past 30 minutes), and the deployment's pod sizes (the memory figure below is #78's input).

No model was called. The offline tables use the DEV fake of the summary model
(`tests/summary.py`); the end-to-end run uses #374's stand-ins.

## The rule for the seconds per request (written before the 5 MB figure was computed)

`summary_s_per_request` is 4.3 since #396: the largest per-shape p90 of #375's latency per step,
weighted by the requests each 20 MB shape sent, over the chunks and the overview of every shape
(4.21 s, the chunks of zh 20,000), rounded up to a tenth. This ticket recomputes the same
statistic with the same script (`docs/validation/396/latency.py`) and the same latency data, on
the requests the 5 MB shapes send (`shapes.py one`, the table `latency.py` reads). The value
stays 4.3 when the 5 MB figure is within 5 % of 4.3 (4.085 to 4.515 s) and only the comments
change; otherwise the ticket stops and reports.

## The shapes at 5 MB ([shapes.py](shapes.py))

#371's generator (`tests.summary.shaped`) at exactly 5,242,880 bytes: the ten shapes (English
and Chinese; sections of about 1,200, 5,000, 20,000 and 100,000 characters, or no heading),
#396's "mixed", and "short": every section exactly at the size that gets a sentence
(`MIN_SECTION_SIZE`, 500), in text that packs the most size into a byte (500 English characters;
112 CJK characters without spaces, size 504), the worst plan found (below). #396's tables were built at 20 × 10⁶ bytes, about 5 % below the 20 × 2²⁰ limit of
the time; this one is at the limit itself. The generator adds whole sections until it reaches
the size, so a document can run past it by up to one section (about 300 KB, 6 %, for zh 100,000):
the figures err high.

Per shape: the chunks and the planned requests (`planned()`, every sentence repaired); the
chunks' rounds measured on a virtual clock against the bound `summary.rounds()` (and #394's
older count, the control that falls short on en 1,200 and zh 1,200); the overview's rounds against
its share; the budget and the due offset (`budgets()` at the draft profile's runtime, 4.3 s a
request; due offset = budget + overview share + 300 s of `external_start_to_close_slack_s`, as
`due_at` is set); what the overview Activity sent against what was planned; and the largest
request in estimated tokens (`size() / 2.6`, #370) with the fake whose reduce sentences cite one
statement ([shapes-one.txt](shapes-one.txt)) and with the one whose reduce sentences cite every
statement ([shapes-every.txt](shapes-every.txt), the case that makes a check's evidence largest).

| Shape | Chunks | Planned chunk / overview requests | Chunk rounds: measured / bound | Overview rounds: measured / share | Overview sent / planned | Budget s (h) | Due offset s (h) | Largest request, tokens: one / every |
|---|---|---|---|---|---|---|---|---|
| en 1200 | 691 | 13,114 / 1,855 | 950 / 1,342 | 277 / 477 | 1,098 / 1,855 | 7,821 (2.17) | 10,172 (2.83) | 14,920 / 17,082 |
| en 5000 | 1,048 | 10,480 / 1,855 | 1,048 / 1,445 | 277 / 477 | 1,098 / 1,855 | 8,265 (2.30) | 10,616 (2.95) | 14,920 / 14,920 |
| en 20000 | 786 | 5,764 / 1,078 | 788 / 954 | 139 / 283 | 549 / 1,078 | 5,318 (1.48) | 6,835 (1.90) | 14,911 / 14,911 |
| en 100000 | 735 | 4,410 / 1,636 | 736 / 831 | 407 / 422 | 1,618 / 1,636 | 5,387 (1.50) | 7,502 (2.08) | 12,939 / 12,939 |
| en no headings | 696 | 4,176 / 613 | 696 / 787 | 85 / 167 | 330 / 613 | 4,102 (1.14) | 5,120 (1.42) | 13,754 / 13,754 |
| zh 1200 | 1,064 | 15,960 / 2,921 | 1,330 / 1,800 | 477 / 744 | 1,896 / 2,921 | 10,937 (3.04) | 14,436 (4.01) | 15,381 / 15,381 |
| zh 5000 | 1,022 | 10,220 / 1,833 | 1,024 / 1,409 | 337 / 472 | 1,334 / 1,833 | 8,089 (2.25) | 10,419 (2.89) | 14,921 / 14,921 |
| zh 20000 | 1,026 | 4,140 / 739 | 1,028 / 1,032 | 124 / 198 | 484 / 739 | 5,290 (1.47) | 6,441 (1.79) | 13,748 / 13,748 |
| zh 100000 | 1,019 | 6,114 / 971 | 1,020 / 1,150 | 244 / 256 | 963 / 971 | 6,047 (1.68) | 7,448 (2.07) | 12,492 / 12,492 |
| zh no headings | 964 | 5,784 / 799 | 964 / 1,088 | 148 / 213 | 578 / 799 | 5,596 (1.55) | 6,812 (1.89) | 15,072 / 15,072 |
| en mixed | 905 | 8,385 / 1,396 | 908 / 1,207 | 223 / 362 | 881 / 1,396 | 6,746 (1.87) | 8,602 (2.39) | 14,588 / 14,588 |
| zh mixed | 1,028 | 6,472 / 1,121 | 1,029 / 1,180 | 220 / 294 | 865 / 1,121 | 6,336 (1.76) | 7,900 (2.19) | 14,691 / 14,691 |
| en short | 656 | 32,114 / 4,546 | 1,475 / 2,503 | 297 / 1,150 | 1,181 / 4,546 | 15,708 (4.36) | 20,953 (5.82) | 15,381 / 17,672 |
| zh short | 1,041 | 47,853 / 6,645 | 2,084 / 3,776 | 974 / 1,675 | 3,881 / 6,645 | 23,437 (6.51) | 30,940 (8.59) | 15,252 / 16,432 |

Over the ten shapes: 691 to 1,064 chunks; 4,140 to 15,960 planned chunk requests and 613 to
2,921 overview requests; a budget of 1.14 to 3.04 hours and a due offset of 1.42 to 4.01 hours
after the summary starts. The two short shapes plan two to three times the requests of the ten:
a budget of 4.36 and 6.51 hours, a due offset of 5.82 and 8.59 hours. On all fourteen rows every
request is within 20,000 estimated tokens (at most 17,672), the overview never sends more than
planned, and every measured round count is within its bound
(zh 20,000 is the tight one, 1,028 against 1,032, as at 20 MB). The negative control (#371's: the
1 MB file without headings, "every", with the full-text check unbounded) sends a request of
384,956 estimated tokens, so the measurement sees an oversized one. The fakes' choice does not
change the rounds or the counts: the two runs' rounds tables are identical.

Five of the ten shapes plan more than 1,000 chunks, so a 5 MB document can still run its
chunks in two `summary_chunks` children, and every shape's summary can run past 30 minutes: the
child workflows, the progress reports and `due_at` stay.

### The ten shapes are not a bound ([sweep.txt](sweep.txt))

The independent review of this ticket found that the end-to-end file below (#372's generator)
already plans past the ten shapes, and that shorter sections plan far more. `shapes.py sweep`
plans (no request sent) #371's generator with sections of 400 to 1,000 characters in English and
100 to 500 in Chinese, then the two short documents. Below `MIN_SECTION_SIZE` (500, a CJK character
weighing 4.5) a section gets no sentence and the plan is almost empty; at or just above it every
section gets a sentence target, so a document of such sections plans the most requests per byte:
the generator peaks at 500 to 510 English characters (due offset 5.73 hours) and 170 to 190 Chinese
ones (7.23 hours, sections of size 547 to 567, spaced text). Sections exactly at the minimum in
unspaced CJK text pack more of them into the bytes: **a budget of 6.51 hours and a due offset of
8.59 hours** (zh short). That is the worst found, not a proven maximum. A ceiling argument
narrows it: a chunk of at most 8,000 holds at most 16 sections of 500, so `planned()` counts at
most 1 + 3 × 16 = 49 requests a chunk; zh short has 46 (47,853 / 1,041), so a document packed
to the ceiling would plan about 6.5 % more, about 6.9 hours of budget and 9.1 of due offset. The
overview's reduction and the chunk count have no such closed form here. The documents cite the
ten shapes' range and the worst found beside it.

## Seconds per request on the 5 MB mix ([latency.txt](latency.txt))

`latency.py` on #375's data and `shapes-one.txt`. The latency per step is #396's (same data, same
rows); the weights are the requests each 5 MB shape sent.

| Shape | Chunks: weighted p90 s | Overview: weighted p90 s | Budget at 4.3 s | Budget at its own p90s | Above |
|---|---|---|---|---|---|
| en 1200 | 3.81 | 2.83 | 7,822 | 6,463 | +21.0% |
| en 5000 | 3.90 | 2.83 | 8,265 | 6,987 | +18.3% |
| en 20000 | 3.98 | 2.82 | 5,319 | 4,593 | +15.8% |
| en 100000 | 4.04 | 2.87 | 5,388 | 4,568 | +17.9% |
| en none | 4.04 | 2.86 | 4,102 | 3,657 | +12.2% |
| en mixed | 3.92 | 2.82 | 6,747 | 5,752 | +17.3% |
| zh 1200 | 3.83 | 2.84 | 10,939 | 9,018 | +21.3% |
| zh 5000 | 3.90 | 2.84 | 8,088 | 6,835 | +18.3% |
| zh 20000 | 4.21 | 2.82 | 5,289 | 4,900 | +7.9% |
| zh 100000 | 4.04 | 2.85 | 6,046 | 5,374 | +12.5% |
| zh none | 4.04 | 2.86 | 5,594 | 5,004 | +11.8% |
| zh mixed | 4.02 | 2.82 | 6,338 | 5,577 | +13.7% |
| en short | 3.77 | 2.86 | 15,708 | 12,717 | +23.5% |
| zh short | 3.77 | 2.87 | 23,439 | 19,046 | +23.1% |

The largest figure is **4.21 s** (the chunks of zh 20,000), the same as on the 20 MB mix: 2.1 %
below 4.3, inside the rule's 5 %; one value stays within #396's 25 % of each part's own figure
(at most +23.5 %, en short). `summary_s_per_request` stays 4.3; the comments in both draft
profiles now say it holds on both mixes. The weights barely move because a shape's mix of map,
verify and repair requests depends on its section length, not on the document's size.

## End to end at 5 MB with the stand-in summary ([e2e.py](e2e.py), run 6fa4c2, rerun at #401's method)

#374's harness and method (`docs/validation/374/run.py`; laptop, Apple silicon, 48 GiB; Temporal
dev server; the S3 stand-in; the stand-in VLM and summary service answering at once) with the
limit set to 5 × 2²⁰ bytes, ports of its own and its own checks. Files: #372's generator padded to
exactly 5,242,880 bytes, English and Chinese, one alone and four started together. Event counts
and bytes carry to PROD; memory is the macOS RSS of each worker process; seconds do not carry.
#374's budget cases are left out: their 12 × 2²⁰-byte file is past the new limit.

At 5 MB this generator plans 628 English and 956 Chinese chunks, so every run kept its chunks
inline in the document's workflow: **no `summary_chunks` child ran** here. The child path stays
covered by #374's runs at 20 MB and by `tests/test_markdown_workflow.py`; five of #371's ten shapes
(above) plan 1,019 to 1,064 chunks and would run two children.

| | `single` (English) | `zh-single` | `burst` (4 English at once) | `zh-burst` (4 Chinese at once) |
|---|---|---|---|---|
| Outcome, document seconds | complete, 75.2 | complete, 112.2 | 4 × complete, 265 to 280 | 4 × complete, 396 to 407 |
| Chunks / summary requests | 628 / 4,650 | 956 / 6,742 | 628 / 4,649 to 4,651 | 956 / 6,742 to 6,743 |
| Plan: budget s (h) / due offset s (h) | 7,131 (1.98) / 9,314 (2.59) | 12,181 (3.38) / 16,170 (4.49) | as `single` | as `zh-single` |
| prepare / parse / inventory / summary_sections s | 0.1 / 2.2 / 0.2 / 2.7 | 0.0 / 2.4 / 0.3 / 3.9 | 0.1 / 4.7 to 8.9 / 0.3 to 0.5 / 9.6 to 10.0 | 0.0 to 0.1 / 5.5 to 10.9 / 0.4 to 0.8 / 17.4 to 17.8 |
| finalize s | 0.9 | 1.5 | 1.3 to 1.9 | 1.2 to 1.7 |
| Most at once: prepare / parse / inventory / finalize | — | — | 4 / 4 / 4 / 2 | 3 / 4 / 4 / 1 |
| Workflow history: events / bytes | 3,868 / 1.10 MB | 5,650 / 1.65 MB | 3,859 to 3,865 / 1.09 to 1.10 MB | 5,806 to 5,830 / 1.66 to 1.67 MB |
| Largest event | 1,491 B | 1,491 B | 1,491 B | 1,491 B |
| Children | 0 | 0 | 0 | 0 |
| Peak RSS MiB: orchestration / summary / inference / vlm | 501 / 385 / 185 / 185 | 548 / 414 / 184 / 184 | 1,027 / 731 / 185 / 186 | **1,146** / **847** / 185 / 186 |
| Content object | 23,021,240 bytes | 38,971,755 bytes | | |

The largest history, 5,830 events and 1.67 MB, has 4,410 events (43 %) of headroom to Temporal's
10,240-event warning and 8.3 MB to the 10 MB one. A plan of exactly 1,000 chunks, the most that
runs inline, adds about 6 events a chunk (#374), about 6,100 events in all.

**Read back.** Each content object accepted in a fresh admission database and served by the real
`api`, as #374 did; both digests match. A streamed `GET` of the platform API took 0.15 s (English)
and 0.21 s (Chinese) with a reader peak of 158 MiB; the SDK's `ProjectionClient.content()` 0.15 s
and 0.21 s, 208 and 244 MiB. One artifact read's parse of the whole content object
(`docs/validation/374/artifact_parse.py`): 0.08 s and 87 MiB above the process for the English
object ([evidence](evidence-artifact-parse.json)), 0.11 s and 107 MiB for the Chinese one
([evidence](evidence-artifact-parse-zh.json)), against 0.43 s and about 420 MiB at 20 MB.

## Pod memory at 5 MB (#78's input; the deployment is not changed here)

**Orchestration.** One document peaks at 548 MiB (Chinese), about 363 MiB above an idle worker
(185 MiB, the inference and vlm workers' peak in the same runs, which had nothing to do). The 4
slots let parse or finalize run four at once, so the pod needs about 185 + 4 × 363 = 1,637 MiB,
1.6 GiB; with #374's 18 % for what a Linux container counts that macOS RSS does not, about
1.9 GiB. Measured four at once: 1,027 MiB (English, four parses at once) and 1,146 MiB (Chinese,
four parses at once). The first run (436dc1, #402's method) measured 1,285 and 1,188 MiB. #374 set 7 GiB for four documents at 20 MB; that setting
stays until #78 decides.

**Summary.** One Chinese document peaks at 414 MiB, about 229 MiB above idle; with the worker's 5
slots about 185 + 5 × 229 = 1,330 MiB, 1.3 GiB, about 1.6 GiB with the same margin; the bursts
peaked at 731 and 847 MiB. #374's figure was about 5.5 GiB.

## The polling time in the submission guide

The guide's example is a 5 MB plain-text Markdown file. Its figures: the budget is 1.1 to 3.0
hours over the ten shapes and 6.5 hours for the worst shape found; `due_at` comes 1.4 to 4.0 hours
after the summary starts over the ten shapes and 8.59 hours for the worst found (the tables above;
the end-to-end Chinese file plans 4.49). The stages before and after the summary took at most
30 s and 2 s here, four at once; image enrichment runs beside the summary. Before its start a
request waits in the queue: usually within the 1,800 s of `start_deadline_s`, past which the
document shows `progress_stalled` (admission spec §7.2 and §7.3; that is the stall judgment's
deadline, not a bound on the wait). 8.59 + 0.5 h + under a minute is about 9.1 hours, and about
9.6 at the per-chunk ceiling above; the guide says to allow 10 hours, and past that to read the document's `attention`: without
`progress_stalled` the request is still running normally. #396's 15 hours at 20 MB rested on the
ten shapes alone (14.1 hours), the same method this ticket found short.

## Checks

`e2e.py` checks each criterion as a range with a lower bound: the file is exactly at the limit,
every document completes, every history is below both warnings, the children are the number its
plan implies (0 for 1,000 chunks or fewer), the orchestration peak is within the 7 GiB pod, the
read-back digests match, and a burst runs four parses at once.

```sh
.venv/bin/python docs/validation/402/e2e.py --check docs/validation/402/evidence-single.json docs/validation/402/evidence-zh-single.json docs/validation/402/evidence-burst.json docs/validation/402/evidence-zh-burst.json
# all criteria hold
```

## Rerun

The offline tables and the end-to-end run were first computed on `dev` at 9e2d1c84 with #402's changes, then rerun on 2026-12-06 at #401's frozen method (label `ac6356854ae8` in #401's README); the tables and evidence here are the rerun's. A later change to
the summary method (its prompts, `planned()`, `SENTENCE_SIZE`) needs them rerun before they are quoted.


```sh
scripts/heavy-lock 402-e2e -- .venv/bin/python docs/validation/402/e2e.py OUT single zh-single burst zh-burst   # about 16 minutes
.venv/bin/python docs/validation/374/artifact_parse.py PART_FILE CONTENT_SHA256
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py one > docs/validation/402/shapes-one.txt     # about 1 minute
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py every > docs/validation/402/shapes-every.txt
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py sweep > docs/validation/402/sweep.txt
uv run --frozen python docs/validation/396/latency.py DATA docs/validation/402/shapes-one.txt > docs/validation/402/latency.txt   # #375's DATA
```
