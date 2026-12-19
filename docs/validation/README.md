# Validation reports

Each folder holds one ticket's measurements: a `README.md` with the verdict, how it ran and how to
rerun it, the scripts, and the evidence (JSON and a hash manifest; papers and raw outputs stay
outside git). The folder is named after the ticket.

## paper-pdf@1 end to end and its release

| Report | What it shows |
|---|---|
| [233](233/README.md) | **Current release evidence.** #199's 21-paper workflow run with #210, #211 and #212 together, compared with #199 paper by paper: `paper-pdf@1` is releasable |
| [199](199/README.md) | The first end-to-end run: 20 corpus papers and W2 on the Temporal workflow, accuracy against #84's gold and tokens per component; found the three defects below. Its [Reuse](199/README.md#reuse) section is how later tickets rerun it |
| [210](210/README.md) | Fix 1: a whole code listing in code items (native text layer fonts); held-out and overfit checks |
| [211](211/README.md) | Fix 2: fixed roles for chart value labels in `picture-interpretation@1` |
| [212](212/README.md) | Fix 3: identifier lines labelled as formulas become text lines; held-out check |

## The PDF workflow's build (#80, spec #129)

Under [80/](80/), one folder per build ticket. "Seam B" runs this repo's code on the real stack;
"accuracy" scores a method against the gold.

| Report | Ticket | What it shows |
|---|---|---|
| [t2-tracer-bullet](80/t2-tracer-bullet/README.md) | #131 | One paper through the real stack |
| [t2-queue-split](80/t2-queue-split/README.md) | #131 | Orchestration and inference queues |
| [t3-accuracy](80/t3-accuracy/README.md) | #132 | Accuracy of the local enrichment methods |
| [t3-seam-b](80/t3-seam-b/README.md) | #132 | The corpus paper with the most pictures, with local enrichment |
| [t4-accuracy](80/t4-accuracy/README.md) | #133 | Accuracy of the VLM methods |
| [t4-seam-b](80/t4-seam-b/README.md) | #133 | VLM enrichment against a real model |
| [t4-receipt-overhead](80/t4-receipt-overhead/README.md) | #133 | V9: receipt overhead |
| [t5-seam-b](80/t5-seam-b/README.md) | #134 | The whole `paper-pdf@1` with the Document Summary |
| [t5b-accuracy](80/t5b-accuracy/README.md) | #155 | How well the summary's verify step catches unsupported sentences |
| [t5b-seam-b](80/t5b-seam-b/README.md) | #155 | The Document Summary in the platform, on Claude Sonnet 5.5 |
| [t5c-seam-b](80/t5c-seam-b/README.md) | #161 | The d3 Quality Check against d3-mini |
| [t6-seam-b](80/t6-seam-b/README.md) | #135 | Reuse across requests and profile versions (V3), a version's life under Worker Versioning (V1, local) |
| [t7-capacity](80/t7-capacity/README.md) | #136 | Capacity and freshness: V2 and V8 |

## Other platform parts

| Report | What it shows |
|---|---|
| [113](113/README.md) | Decision latency of the allow-all authorization provider against `authz_timeout` |
| [57](57/README.md) | Change Feed positions after a point-in-time restore: transaction IDs are handed out again and a stale cursor skips the new events without an error |
| [98](98/README.md) | Source Deletion: time to `applied` (the call itself) and the platform's share of `enforced` against the targets of spec §11 |
| [81](81/README.md) | Canonical content: all 21 #233 papers map and validate; papers submitted through the real platform API reach a current revision |
| [510](510/README.md) | The end-to-end flow (zh-TW): one command starts the whole platform locally and runs eight owner scenarios for PDF and Markdown, from submission to every reader's `done`, with controls and timings beside the ruled targets; the same driver runs against a deployed instance |
| [637](637/README.md) | The state audit before the pilot release (zh-TW): every reachable combination of a request's `state` and `phase`, the batch item and the Document's readiness from upload to both projections serving, the combinations the types allow and the code prevents, the two projections' rows and the deletion request, and every failure a Source can read at each step with its message; the scenarios still to add end to end, handed to #638 and #543 |
| [586](586/README.md) | Time per stage from upload to a served Document, from Temporal, the admission database and the api log: a kind run on model stand-ins and a local run on Sonnet 5.5 and d3-mini, the machine and settings, and the read-only tool to rerun it on a company deployment |
| [178](178/README.md) | The Temporal side of Worker Deployments per Processing Profile version |
| [184](184/storage_probe.py) | The storage behaviour the upload design relies on (a probe; results in the file upload design, section 6.7) |
| [440](440/README.md) | `markdown@1`'s input-handling fixes (#440): the measured Markdown documents' parse records and summary inputs byte-identical before and after, 50,000 random documents with a sentinel-word check, the two former slow paths timed |
| [351](351/README.md) | The Markdown corpus for `markdown@1`'s validation (#352): 20 document packages, 92 distinct images, the edge constructs, statistics and the gold plan |
| [580](580/README.md) | The PDF inference worker's memory over many conversions on the #573 rehearsal cluster: anonymous memory grows with the pages a container has parsed until the 5 GiB limit kills it (twice in two passes of the 20 papers); glibc keeps the freed heap; with a `malloc_trim(0)` after each inference Activity the same two passes ran without a kill and peaked at 3.83 GiB, under the 4 Gi request (accepted), while the idle level rose over the first ~220 pages, then held at about 2 GiB; seconds per page do not grow |
| [350](350/README.md) | `markdown@1`'s draft end to end on a local Temporal: the runbook, the M1 SOP and s01 against the DEV model, 100 images with a killed inference worker, 20 x 1 MB at once against the orchestration cap; OCR seconds, start-up and memory |

The scripts of 57, 81 (`e2e.py`), 98, 279 and 281 call routes, tables or SDK calls that #415
removed; they rerun from commit `bf0999dc`, the last before it.
