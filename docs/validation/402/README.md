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

## The ten shapes at 5 MB ([shapes.py](shapes.py))

#371's generator (`tests.summary.shaped`) at exactly 5,242,880 bytes, the ten shapes (English
and Chinese; sections of about 1,200, 5,000, 20,000 and 100,000 characters, or no heading) and
#396's "mixed". #396's tables were built at 20 × 10⁶ bytes, about 5 % below the 20 × 2²⁰ limit of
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

Over the ten shapes: 691 to 1,064 chunks; 4,140 to 15,960 planned chunk requests and 608 to
2,603 overview requests; a budget of 1.13 to 2.94 hours and a due offset of 1.41 to 3.81 hours
after the summary starts. Every request is within 20,000 estimated tokens (at most 17,082), the
overview never sends more than planned, and every measured round count is within its bound
(zh 20,000 is the tight one, 1,028 against 1,032, as at 20 MB). The negative control (#371's: the
1 MB file without headings, "every", with the full-text check unbounded) sends a request of
384,956 estimated tokens, so the measurement sees an oversized one. The fakes' choice does not
change the rounds or the counts: the two runs' rounds tables are identical.

Five of the ten shapes plan more than 1,000 chunks, so a 5 MB document can still run its
chunks in two `summary_chunks` children, and every shape's summary can run past 30 minutes: the
child workflows, the progress reports and `due_at` stay.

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

The largest figure is **4.21 s** (the chunks of zh 20,000), the same as on the 20 MB mix: 2.1 %
below 4.3, inside the rule's 5 %. `summary_s_per_request` stays 4.3; the comments in both draft
profiles now say it holds on both mixes. The weights barely move because a shape's mix of map,
verify and repair requests depends on its section length, not on the document's size.

## Rerun

```sh
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py one > docs/validation/402/shapes-one.txt     # about 1 minute
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py every > docs/validation/402/shapes-every.txt
uv run --frozen python docs/validation/396/latency.py DATA docs/validation/402/shapes-one.txt > docs/validation/402/latency.txt   # #375's DATA
```
