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
| en 1200 | 691 | 13,114 / 1,788 | 950 / 1,342 | 276 / 455 | 1,097 / 1,788 | 7,727 (2.15) | 9,983 (2.77) | 14,920 / 17,082 |
| en 5000 | 1,048 | 10,480 / 1,788 | 1,048 / 1,445 | 276 / 455 | 1,097 / 1,788 | 8,170 (2.27) | 10,426 (2.90) | 14,920 / 14,920 |
| en 20000 | 786 | 5,764 / 1,042 | 788 / 954 | 138 / 269 | 548 / 1,042 | 5,258 (1.46) | 6,715 (1.87) | 14,911 / 14,911 |
| en 100000 | 735 | 4,410 / 1,631 | 736 / 831 | 406 / 416 | 1,617 / 1,631 | 5,362 (1.49) | 7,450 (2.07) | 12,939 / 12,939 |
| en no headings | 696 | 4,176 / 608 | 696 / 787 | 84 / 160 | 329 / 608 | 4,072 (1.13) | 5,060 (1.41) | 13,754 / 13,754 |
| zh 1200 | 1,064 | 15,960 / 2,603 | 1,330 / 1,800 | 476 / 659 | 1,895 / 2,603 | 10,572 (2.94) | 13,705 (3.81) | 15,381 / 15,381 |
| zh 5000 | 1,022 | 10,220 / 1,766 | 1,024 / 1,409 | 336 / 450 | 1,333 / 1,766 | 7,995 (2.22) | 10,230 (2.84) | 14,921 / 14,921 |
| zh 20000 | 1,026 | 4,140 / 734 | 1,028 / 1,032 | 123 / 192 | 483 / 734 | 5,264 (1.46) | 6,390 (1.77) | 13,748 / 13,748 |
| zh 100000 | 1,019 | 6,114 / 966 | 1,020 / 1,150 | 243 / 250 | 962 / 966 | 6,022 (1.67) | 7,397 (2.05) | 12,492 / 12,492 |
| zh no headings | 964 | 5,784 / 794 | 964 / 1,088 | 147 / 207 | 577 / 794 | 5,571 (1.55) | 6,761 (1.88) | 15,072 / 15,072 |
| en mixed | 905 | 8,385 / 1,356 | 908 / 1,207 | 222 / 347 | 880 / 1,356 | 6,681 (1.86) | 8,473 (2.35) | 14,588 / 14,588 |
| zh mixed | 1,028 | 6,472 / 1,054 | 1,029 / 1,180 | 219 / 272 | 864 / 1,054 | 6,241 (1.73) | 7,711 (2.14) | 14,691 / 14,691 |
| en short | 656 | 32,114 / 4,324 | 1,475 / 2,503 | 296 / 1,089 | 1,180 / 4,324 | 15,446 (4.29) | 20,429 (5.67) | 15,381 / 17,672 |
| zh short | 1,041 | 47,853 / 6,330 | 2,084 / 3,776 | 973 / 1,591 | 3,880 / 6,330 | 23,076 (6.41) | 30,218 (8.39) | 15,252 / 16,432 |

Over the ten shapes: 691 to 1,064 chunks; 4,140 to 15,960 planned chunk requests and 608 to
2,603 overview requests; a budget of 1.13 to 2.94 hours and a due offset of 1.41 to 3.81 hours
after the summary starts. The two short shapes plan two to three times the requests of the ten:
a budget of 4.29 and 6.41 hours, a due offset of 5.67 and 8.39 hours. On all fourteen rows every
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
the generator peaks at 500 to 510 English characters (due offset 5.57 hours) and 170 to 190 Chinese
ones (7.06 hours, sections of size 547 to 567, spaced text). Sections exactly at the minimum in
unspaced CJK text pack more of them into the bytes: **a budget of 6.41 hours and a due offset of
8.39 hours** (zh short). That is the worst found, not a proven maximum. A ceiling argument
narrows it: a chunk of at most 8,000 holds at most 16 sections of 500, so `planned()` counts at
most 1 + 3 × 16 = 49 requests a chunk; zh short has 46 (47,853 / 1,041), so a document packed
to the ceiling would plan about 6.5 % more, about 6.8 hours of budget and 8.9 of due offset. The
overview's reduction and the chunk count have no such closed form here. The documents cite the
ten shapes' range and the worst found beside it.

## Seconds per request on the 5 MB mix ([latency.txt](latency.txt))

`latency.py` on #375's data and `shapes-one.txt`. The latency per step is #396's (same data, same
rows); the weights are the requests each 5 MB shape sent.

| Shape | Chunks: weighted p90 s | Overview: weighted p90 s | Budget at 4.3 s | Budget at its own p90s | Above |
|---|---|---|---|---|---|
| en 1200 | 3.81 | 2.83 | 7,727 | 6,401 | +20.7% |
| en 5000 | 3.90 | 2.83 | 8,170 | 6,925 | +18.0% |
| en 20000 | 3.98 | 2.82 | 5,259 | 4,553 | +15.5% |
| en 100000 | 4.04 | 2.87 | 5,362 | 4,551 | +17.8% |
| en none | 4.04 | 2.86 | 4,072 | 3,637 | +12.0% |
| en mixed | 3.92 | 2.82 | 6,682 | 5,710 | +17.0% |
| zh 1200 | 3.83 | 2.84 | 10,574 | 8,776 | +20.5% |
| zh 5000 | 3.90 | 2.84 | 7,994 | 6,773 | +18.0% |
| zh 20000 | 4.21 | 2.82 | 5,263 | 4,883 | +7.8% |
| zh 100000 | 4.04 | 2.85 | 6,020 | 5,357 | +12.4% |
| zh none | 4.04 | 2.86 | 5,568 | 4,987 | +11.7% |
| zh mixed | 4.02 | 2.82 | 6,244 | 5,515 | +13.2% |
| en short | 3.77 | 2.86 | 15,446 | 12,543 | +23.1% |
| zh short | 3.77 | 2.87 | 23,078 | 18,805 | +22.7% |

The largest figure is **4.21 s** (the chunks of zh 20,000), the same as on the 20 MB mix: 2.1 %
below 4.3, inside the rule's 5 %; one value stays within #396's 25 % of each part's own figure
(at most +23.1 %, en short). `summary_s_per_request` stays 4.3; the comments in both draft
profiles now say it holds on both mixes. The weights barely move because a shape's mix of map,
verify and repair requests depends on its section length, not on the document's size.

## End to end at 5 MB with the stand-in summary ([e2e.py](e2e.py), run 436dc1)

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
| Outcome, document seconds | complete, 76.4 | complete, 106.0 | 4 × complete, 229 to 237 | 4 × complete, 376 |
| Chunks / summary requests | 628 / 4,649 | 956 / 6,741 | 628 / 4,648 to 4,650 | 956 / 6,741 to 6,742 |
| Plan: budget s (h) / due offset s (h) | 7,006 (1.95) / 9,065 (2.52) | 11,987 (3.33) / 15,783 (4.38) | as `single` | as `zh-single` |
| prepare / parse / inventory / summary_sections s | 0.1 / 2.2 / 0.2 / 2.6 | 0.1 / 2.4 / 0.3 / 3.9 | 0.1 / 8.1 to 8.4 / 0.5 / 9.4 to 9.7 | 0.1 / 5.1 to 8.9 / 0.8 / 13.7 to 13.9 |
| finalize s | 0.9 | 1.2 | 0.9 to 1.4 | 4.5 to 4.8 |
| Most at once: prepare / parse / inventory / finalize | — | — | 4 / 4 / 3 / 1 | 4 / 4 / 4 / 4 |
| Workflow history: events / bytes | 3,868 / 1.10 MB | 5,539 / 1.64 MB | 3,853 to 3,868 / 1.10 MB | 5,806 to 5,821 / 1.67 MB |
| Largest event | 1,492 B | 1,491 B | 1,492 B | 1,492 B |
| Children | 0 | 0 | 0 | 0 |
| Peak RSS MiB: orchestration / summary / inference / vlm | 507 / 379 / 185 / 185 | 548 / 418 / 184 / 185 | **1,285** / 763 / 185 / 186 | 1,188 / **1,082** / 185 / 186 |
| Content object | 23,021,240 bytes | 38,971,755 bytes | | |

The largest history, 5,821 events and 1.67 MB, has 4,419 events (43 %) of headroom to Temporal's
10,240-event warning and 8.3 MB to the 10 MB one. A plan of exactly 1,000 chunks, the most that
runs inline, adds about 6 events a chunk (#374), about 6,100 events in all.

**Read back.** Each content object accepted in a fresh admission database and served by the real
`api`, as #374 did; both digests match. A streamed `GET` of the platform API took 0.16 s (English)
and 0.19 s (Chinese) with a reader peak of 159 MiB; the SDK's `ProjectionClient.content()` 0.15 s
and 0.21 s, 209 and 244 MiB. One artifact read's parse of the whole content object
(`docs/validation/374/artifact_parse.py`): 0.08 s and 87 MiB above the process for the English
object ([evidence](evidence-artifact-parse.json)), 0.11 s and 107 MiB for the Chinese one
([evidence](evidence-artifact-parse-zh.json)), against 0.43 s and about 420 MiB at 20 MB.

## Pod memory at 5 MB (#78's input; the deployment is not changed here)

**Orchestration.** One document peaks at 548 MiB (Chinese), about 363 MiB above an idle worker
(185 MiB, the inference and vlm workers' peak in the same runs, which had nothing to do). The 4
slots let parse or finalize run four at once, so the pod needs about 185 + 4 × 363 = 1,637 MiB,
1.6 GiB; with #374's 18 % for what a Linux container counts that macOS RSS does not, about
1.9 GiB. Measured four at once: 1,285 MiB (English, four parses at once) and 1,188 MiB (Chinese,
four parses and four finalizes at once). #374 set 7 GiB for four documents at 20 MB; that setting
stays until #78 decides.

**Summary.** One Chinese document peaks at 418 MiB, about 233 MiB above idle; with the worker's 5
slots about 185 + 5 × 233 = 1,350 MiB, 1.3 GiB, about 1.6 GiB with the same margin; the bursts
peaked at 763 and 1,082 MiB. #374's figure was about 5.5 GiB.

## The polling time in the submission guide

The guide's example is a 5 MB plain-text Markdown file. Its figures: the budget is 1.1 to 2.9
hours over the ten shapes and 6.4 hours for the worst shape found; `due_at` comes 1.4 to 3.8 hours
after the summary starts over the ten shapes and 8.39 hours for the worst found (the tables above;
the end-to-end Chinese file plans 4.38). The stages before and after the summary took at most
24 s and 5 s here, four at once; image enrichment runs beside the summary. Before its start a
request waits in the queue: usually within the 1,800 s of `start_deadline_s`, past which the
document shows `progress_stalled` (admission spec §7.2 and §7.3; that is the stall judgment's
deadline, not a bound on the wait). 8.39 + 0.5 h + under a minute is about 8.9 hours, and about
9.4 at the per-chunk ceiling above; the guide says to allow 10 hours, and past that to read the document's `attention`: without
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

The offline tables were computed on `dev` at 9e2d1c84 with this branch's changes. A later change to
the summary method (its prompts, `planned()`, `SENTENCE_SIZE`) needs them rerun before they are quoted.


```sh
scripts/heavy-lock 402-e2e -- .venv/bin/python docs/validation/402/e2e.py OUT single zh-single burst zh-burst   # about 16 minutes
.venv/bin/python docs/validation/374/artifact_parse.py PART_FILE CONTENT_SHA256
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py one > docs/validation/402/shapes-one.txt     # about 1 minute
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py every > docs/validation/402/shapes-every.txt
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py sweep > docs/validation/402/sweep.txt
uv run --frozen python docs/validation/396/latency.py DATA docs/validation/402/shapes-one.txt > docs/validation/402/latency.txt   # #375's DATA
```
