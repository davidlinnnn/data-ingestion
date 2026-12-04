# #353 Markdown burst measurement: images, OCR seconds, tokens, pods and TPM

What one Markdown document costs at the burst of the PROD specification (50 documents a minute
over all formats for 10 minutes, Canonical within 25 minutes of upload), measured on one laptop
against the DEV model. [`run.py`](run.py) is the harness (it reuses #350's), [`timed.py`](timed.py)
times a worker's object-store calls, [`check.py`](check.py) checks the evidence files against
ranges, and [`raw-sha256.txt`](raw-sha256.txt) lists the raw outputs kept outside git.

**Limits of every number here.** OCR seconds are this laptop's CPU (Apple silicon, RapidOCR with 4
intra-op threads). Tokens and model latencies are Claude Sonnet 5.5 through Anthropic's
OpenAI-compatible endpoint, whose output counts include its thinking. The company VLM (#354
measures it) has its own tokenizer, image tokens and latency. The corpus (#351) was written to
cover constructs, not sampled from company documents, so its 4.6 images per document is an
input to replace, not a forecast. The sensitivity tables give the results at other values.

## Measured inputs

| Input | Value | Source |
|---|---|---|
| Distinct readable images per document (m) | 4.6 (92 over 20 documents; the 93rd is an SVG `markdown@1` does not read) | #351 `stats.md` |
| OCR seconds per image, in process (92 corpus images) | mean 0.385, median 0.297, p90 0.712, max 1.46 | `evidence-ocr.json` |
| OCR seconds per image, in the inference worker during the burst | mean 0.427, median 0.345, p90 0.736 (45 Activities) | `evidence-burst.json` |
| OCR seconds by pixel tier (corpus mean; self-made text images) | <0.25 MP 0.15; 0.25–0.5 0.26; 0.5–1 0.32 (self-made 0.48); 1–2 0.57; 2–5 0.87 (0.80); 5–10 0.44 (1.27); 10–20 MP self-made only, 1.6–2.7 | `evidence-ocr.json` `by_tier` |
| Picture Interpretation tokens per image, weighted back to the corpus's pixel tiers | input 2,918, output 503 (3,421 in all); 4.6 s | `evidence-vlm.json`, 36 calls |
| … by tier (mean input / output) | <0.25 MP 1,616 / 235; 0.25–0.5 1,945 / 650; 0.5–1 2,319 / 402; 1–2 3,308 / 566; 2–5 5,973 / 793; 5–10 6,280 / 429; 10 and 20 MP 6,200 and 6,270 / 383 | same |
| Seconds per Interpretation call | median 4.5, p90 7.1, max 9.0 | same |
| Summary requests per document | from the document's structure: a map per chunk, a verify per section that reaches 500 characters, a reduce, a verify per overview sentence (at least 5); repairs add about 27 % (56 calls against 44 planned on 4 documents) | `evidence-summary-dev.json` |
| Summary requests per corpus document | mean 5.15 planned, 6.6 with repairs; 10 of 20 documents send none | same, `corpus_planned` |
| Summary tokens per request (map / verify / repair / reduce) | input 2,136 / 1,178 / 1,138 / 922; output 381 / 124 / 238 / 431 | same, 56 calls |
| Summary tokens per corpus document | mean 8.1k input, 1.2k output (9.3k in all): the 4 documents' measured tokens, repairs included, per planned request (1,580 input, 231 output), times the mean of 5.15 planned requests over all 20 documents. Without repairs, from the per-step tokens: 6.5k and 0.9k | same |
| Summary latency per request | median 2.4 s | same |
| Orchestration worker in the scaled burst (50 documents, one worker per queue; not a 500-document wave) | peak RSS 240 MiB, backlog 0 | `evidence-burst.json` |
| Inference worker in the scaled burst | peak RSS 2,490 MiB (corpus images up to 5 MP; #350 saw 1,376 MiB at 1200 x 800), backlog up to 21 | same |

The Interpretation's input tokens grow with pixels up to about 6,300 and stay there from about
5 MP: the endpoint scales a larger image down. So the 20 MP limit does not raise the VLM's
tokens on this model.

DEV calls made by this ticket: 92 (36 Picture Interpretation, 56 summary), under the cap of 120.

## The formula

```
D           drain time: the last of 500 documents arrives at minute 10 and is due at minute 35;
            30 minutes leaves 5 for parse, the VLM's tail and finalize (as #88 did for PDF)
OCR pods  = documents in the wave x m x OCR seconds per image / D
            (one inference worker has one Activity slot: the OCR uses 4 threads of its pod)
VLM TPM   = documents a minute x m x tokens per image
summary TPM = documents a minute x summary tokens per document
```

The TPM lines use the arrival rate (50 a minute), as #199's `prod_peak` does, so the PDF and
Markdown figures add up. A model service allowed to queue for the whole 30 minutes needs about
a third of it (500 documents over 30 minutes is 16.7 a minute), at the cost of the queue time.

## Three scenarios

50 documents a minute for 10 minutes. Markdown at m = 4.6, 0.427 s per image (in the worker),
3,421 tokens per image, 9.3k summary tokens per document. PDF from #88 (the CPU fleet) and from
#199's measured tokens, the run #203 repeats on the company VLM (#203 has no results yet).

| Scenario | OCR pods (Markdown inference) | PDF inference pods (parse) | VLM TPM | Summary TPM | d3 TPM |
|---|---|---|---|---|---|
| All Markdown (50/min) | 500 x 4.6 x 0.427 / 1,800 = 0.55 → **1** | — | 50 x 4.6 x 3,421 = **0.79M** (0.67M in, 0.12M out) | 50 x 9.3k = **0.47M** (0.41M in, 0.06M out) | 0 |
| Half and half (25 + 25/min) | 0.27 → **1** | about half of #88's 29–105 → 15–53 | 0.39M + 1.16M = **1.56M** | 0.23M + 3.08M = **3.32M** | 0.45M |
| All PDF (50/min) | — | **29–105** 4-CPU pods (#88: 19 x t_page at 50 pages, t_page 1.5–5.5 s) | **2.33M** (#199) | **6.17M** (#199) | 0.90M (#199) |

- Shared services take the sum (the company VLM, and the summary when it is on the same
  endpoint). Each family's workers are separate Deployments, so without an expected ratio from
  #78 (C74) each must take the full 50 alone: the Markdown column is then the "all Markdown" row.
- In the PDF numbers the summary and the VLM are Sonnet 5.5's tokens of 20 papers (#199);
  the parse pods are #88's estimate from a laptop, to be remeasured on the PROD machine type.
- Markdown is cheap next to PDF: its summary is about 1/13 of a paper's (9.3k against 123k
  tokens), because most Markdown sections are under the summary's 500-character minimum.

**Sensitivity to m** (all Markdown, other inputs as above):

| m | 4.6 (corpus) | 10 | 20 | 50 | 100 (the limit) |
|---|---|---|---|---|---|
| OCR pods (exact, then rounded up) | 0.55 → 1 | 1.2 → 2 | 2.4 → 3 | 5.9 → 6 | 11.9 → 12 |
| VLM TPM | 0.79M | 1.71M | 3.42M | 8.55M | 17.1M |

**Sensitivity to D** (m = 4.6): 15 min 1.1 pods, 25 min 0.65, 30 min 0.55, 35 min 0.47.

## Scaled-down burst against the formula

50 copies of the 20 corpus documents (each main file made unique, so the 0 OCR items reused
shows nothing was shared), arriving at 50 a minute (59 s), one worker per queue, real Picture
OCR, the stand-in VLM answering after 4.5 s and the summary after 2.4 s (the DEV medians above).

| | Seconds |
|---|---|
| Written before the run, OCR-bound: 234 images x their in-process OCR seconds (`evidence-ocr.json`), one slot | 84.7 |
| The same after the run with the worker's own seconds per image (0.427 s; fitted, not a forecast) | 99.9 |
| VLM: 234 x 4.5 s / 20 requests in flight (5 slots x 4 per document) | 53 |
| Summary: 215 planned requests x 2.4 s / 16 in flight | 32 |
| **Measured drain** (first arrival to last Canonical; all 50 `complete`) | **97.9** |
| Each document, upload to Canonical | median 17.7, p90 48.6, max 57.2 |

The measured drain is 116 % of the OCR-bound forecast written before the run. The gap is the worker's
time per image beyond the OCR call (registration and heartbeats, about 11 %): with the worker's own
seconds the formula gives 98 %. That cause is inferred, not measured. Size OCR pods with the
in-worker seconds, as the scenarios do.

What this burst did not test: it lasted 59 s of arrivals, not 10 minutes, and was OCR-bound. The
VLM and summary terms never bound the drain (their backlogs peaked at 7 and 8 with one worker each),
so a queue that grows slowly over a 10-minute wave would not show here.
The prediction written before the run said 212 s: it divided the VLM work by the 5 Activity slots,
but each `enrich_vlm` Activity sends `vlm_concurrency_per_document` requests at once. `run.py` now
divides by 20; `evidence-burst.json`'s `predicted` keeps what that run wrote.

## Summary throughput: where the time goes

#350 found that 20 x 1 MB at once did not finish their summaries in `summary_budget_s` (900 s),
with a stand-in answering in 3 ms. One 1 MB file (845 requests, 119 chunks) rerun here with its
summary worker under `timed.py`:

| Per request | Calls per request | ms each | Seconds over the run |
|---|---|---|---|
| `list_prefix` of the attempt's receipts | 1.14 | 286 | **276** |
| write the receipt (`put_if_absent`) | 1 | 22 | 18.6 |
| rewrite the receipt with the result (`put`) | 1 | 16.5 | 13.9 |
| write the response body | 1 | 4.9 | 4.2 |
| the model call (stand-in) | 1 | 4.0 | 3.4 |
| per chunk: read `sections.json`, head and write the chunk | 0.14 each | 1–11 | 2.6 |

The summary took 82 s; the seconds sum to about 320 because four chunks and their verifies run
at once. A chunk Activity waits 2 ms to start, so Temporal's scheduling is not the cost.
`list_prefix` on the S3 stand-in takes 2 ms at 0 keys, 27 ms at 100, 199 ms at 800 and 435 ms at
1,600: it grows with the keys listed.

**This is a defect, not a sizing question.** `Sends.send` (`stages/enrich_vlm.py`) lists every
receipt of the attempt (`requests/{request_id}/attempts/{run_id}/receipts/`, all services) under
its lock before each send, to enforce `request_cap` across Activities that send at once. A
document's n-th request lists n keys, so a document's requests cost O(n²) listing, and one
Activity's sends wait for each other behind the lock. At 845 requests that is 86 % of the store
time. Without the listing, the rest is about 51 ms per request (43 s over 845): computed, not run, the
same file's summary would take about 11 s, not 82. A real S3 also pages at 1,000 keys, so the cost stays proportional there. The
fix needs the cap kept across concurrent Activities by some other count (for example a counter in
the workflow or one per chunk); for a ticket. `enrich_vlm` sends through the same `Sends`, so a
100-image document pays the same growth on a smaller n. The calls per request carry to PROD; the
milliseconds are the S3 stand-in's on this laptop.

What it means with a real model (2.4 s a request, 1.27 requests per planned one), computed from the
measurements above, not run:

- **One 1 MB file**: about 1,075 requests and 1.55M tokens (1.24M without repairs). 119 chunks,
  4 at a time, each a map then its verifies (about 5–7 s): roughly 3 minutes of model time plus
  the listing, inside 900 s alone.
- **One summary worker** keeps at most 16 requests in flight (`summary_requests_per_worker`):
  6.7 requests a second at 2.4 s, so about 160 s of a worker per 1 MB file. Twenty 1 MB files at
  once need about 3,200 worker-seconds: 4 workers to fit 900 s, once the listing is fixed. More
  workers do not help before that: #350's four workers answered 13 % more requests than one.
- **The corpus mean** (6.6 requests a document, half the documents none): 50 a minute is 5.5
  requests a second, about 13 in flight; with summaries of 15–27 s (`summary_s`), about 10 chunk
  Activities in flight, so **2 summary workers** (5 slots each) for an all-Markdown burst.

## Workers per Deployment (all Markdown, corpus mean; computed)

Activities in flight = documents a second (50/60) x the seconds one document holds a slot.

| Deployment | A document holds a slot for | In flight | Workers | Scales with |
|---|---|---|---|---|
| orchestration | parse 0.03–0.4 s, prepare, inventory, finalize, reports (each well under 1 s) | under 2 of 4 slots | 1 (burst backlog 0, 240 MiB) | file size: a 1 MB parse is 0.4–1.9 s |
| inference | m x 0.427 s, one slot | 0.55 pods over D | 1 (2.5 GiB peak at images up to 5 MP) | m and seconds per image |
| vlm | `enrich_vlm`: ceil(images / 4) x 4.6 s; corpus mean 6.9 s | 5.8 of 5 slots | **2** | call latency and m, linearly: 3 at 9.2 s a call, 5 at 18.4 s |
| summary | about 1.5 chunk Activities of 10–20 s for the half of documents that reach the model | about 10 of 5 slots | **2** | latency, and steeply with file size (1 MB: section above) |

## The per-document limits (for the user's decision)

| Limit | What it costs at the limit | Options |
|---|---|---|
| `main` 1 MB | Summary ≈ 1,075 requests and 1.55M tokens per document, 170 times the corpus mean; 50 such files a minute would be about 78M summary TPM. Alone it fits 900 s; many at once need the listing fixed and more summary workers | (a) keep 1 MB and size for the mean, accepting that a burst of large files ends `ENRICHMENT_INCOMPLETE` (retryable) until the queue drains; (b) lower to 200 KB: about 220 requests, 0.3M tokens per document; (c) 100 KB: about 110 requests, 0.16M tokens. Each option assumes the listing defect is fixed |
| 100 distinct images | VLM 342k tokens per document; OCR 43 s (corpus mix) to 55 s (1200 x 800 text); `enrich_vlm` about 100 x 4.5 / 4 = 113 s, inside the hard budget of 240 s up to 9.6 s a call | (a) keep 100: one document fits its budgets, and capacity comes from m (at m = 100 for every document the burst would need 12 OCR pods and 17M VLM TPM); (b) lower to 50: 171k tokens and about 57 s of VLM per document, budget room up to 19 s a call for a slower company VLM |
| 20 MP per image | OCR 1.6–2.7 s per image; VLM input tokens stop growing at about 6,300 (the endpoint scales the image down) | (a) keep 20 MP; (b) lower to about 5 MP, where the tokens already plateau: OCR at most about 1.5 s per image here, the same VLM tokens. Recheck the plateau on the company VLM (#354) either way |
| `summary_budget_s` 900 s | Enough for one 1 MB file; many at once fail it through the listing and the worker count, not the budget | (a) keep 900 s, fix the listing and set the summary workers from the burst's mix; (b) raise it only if a large-file burst must finish without a retry; it does not add throughput |

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a          # vlm and summary-dev only
scripts/heavy-lock 353-markdown -- .venv/bin/python docs/validation/353/run.py OUT ocr vlm summary-dev
scripts/heavy-lock 353-markdown -- .venv/bin/python docs/validation/353/run.py OUT summary-path burst
.venv/bin/python docs/validation/353/check.py
```

OUT is outside the repo; its `calls.json` carries the DEV call count across runs (cap 120). The
public corpus documents must be under `~/kp-data/markdown-corpus/` (#351 `corpus.py fetch`). The
ports 9353, 7353, 7354, 8353 and 8354 must be free; Docker must run. The runs here: `ocr` 71be27,
`vlm` and `summary-dev` 1dfb00, `summary-path` and `burst` d279b1.
