# #350 markdown@1's draft end to end on a local Temporal

The draft profile `tests/profiles/markdown-dev.yaml` (`markdown@1`, not released) run by the four
markdown workers, each started by the worker command, on a local Temporal dev server and the
S3 stand-in. [`run.py`](run.py) is the harness; the evidence files are what it wrote.

## Verdict

Every acceptance item was met. The figures come from one laptop (Apple silicon). Each evidence file records the run it came from: `dev` is run `bc53fa`, `burst` is run `27e5a0`; `images` and `large` are run `8e25fb`. The burst was measured up to its last parse, and its workflows were then terminated (Findings below).

| Acceptance item (#350) | Measured | Evidence |
|---|---|---|
| The runbook and the M1 SOP run from the start input to `complete` against the DEV model, and the content passes every check | Both reached `complete`, and `markdown_mapping.validate` passed again on the stored content. s01 also reached `complete`. The runbook has no image and made no model call. The M1 SOP made 1 VLM call (1,532 input tokens, 147 output); s01 made 7 (14,285 input, 3,126 output). Each VLM call took 2.1 to 5.8 s. The summary called no model: every section of these documents is under `document-summary`'s 500-character minimum, so its outcome is `NO_TEXT`. This ticket made 9 DEV calls in total (1 in an earlier run, 8 in this one) | `evidence-dev.json` |
| 100 images with no Activity timeout; OCR seconds per image and for the whole document | No retries and no timeouts. Picture OCR took 55.4 s for 100 images, 0.55 s per image (1200 x 800, 16 lines of text). With a stand-in VLM that answers in 5.8 s, the slowest DEV call, `enrich_vlm` took 149 s and the whole document 151 s. One image at the 20 MP limit took 2.7 s on its own. parse took 1.3 s, including registering 100 attachments | `evidence-images.json` A, `dense_image` |
| Kill the inference worker mid-OCR: after the restart, registered items are skipped and the request completes | The kill (SIGKILL) came with 33 OCR items registered. Attempt 2 reused those 33 and ran the other 67. The native part, the inventory, the profile and every enrichment's content equal A's | `evidence-images.json` B |
| Start-up time of the four workers | 0.57 to 0.80 s per worker, from process start to its "worker … on markdown-1.<queue>" line. For inference this includes the weights check | `startup_s` in each file |
| 20 x 1 MB at once: the orchestration worker never runs more parses than the cap, and the rest show in Temporal as backlog; peak memory | At most 4 parses overlapped; the control with two workers reached 8, so the measurement can see more than the cap. The orchestration task queue's backlog peaked at 24, and the longest a parse waited was 7.8 s. Peak RSS was 404 MiB on the orchestration worker. A parse took 0.67 to 1.91 s | `evidence-burst.json` |
| A 1 MB file through finalize (beyond the list: mapping and validation at the size limit) | One file reached `complete` in 94 s, with finalize at 0.19 s. Four at once all reached `complete` in 293 s; peak RSS was 315 MiB on orchestration and 273 MiB on summary. Each file's summary made 844 to 845 requests | `evidence-large.json` |

Peak RSS per worker, for #78:

| Worker | Light (MiB) | Busy (MiB) |
|---|---|---|
| orchestration | 197 | 404 (four 1 MB parses at once) |
| inference | 185 | 1,376 (100 images of 1200 x 800; RapidOCR, onnxruntime with 4 intra-op threads) |
| vlm | 185 | 206 |
| summary | 185 | 273 (four 1 MB summaries) |

Findings that are not failures:

- **Status reports wait behind parses.** The cap of 4 applies to the whole orchestration worker, as the ticket says, not to parse alone. In the burst, a `report` Activity waited up to 7.0 s to start, and up to 4.3 s with two workers.
- **The summaries of 20 x 1 MB do not fit `summary_budget_s` here.** A 1 MB file makes about 845
  summary requests with the summary fake, which supports every sentence (a real model's count
  differs), so 20 files need about 16,900.
  - Two earlier runs (2026-12-05) waited for completion. One summary worker got 12,828 requests
    answered in the 900 s budget; four got 14,459.
  - Both times, all 20 documents failed at finalize with `ENRICHMENT_INCOMPLETE`, retryable, category platform.
  - The stand-in is not the bottleneck: in the large case it answered in a median of 3 ms (p95 6 ms;
    845 requests, 3.1 s of a 94 s run). The time goes to the platform's own path per request,
    such as receipts and responses written to the object store and the chunk Activities.
  - This is not attributed further here; it is #353's to measure.
- **`enrichment_stage_budget_s.hard` (240 s) holds 100 images up to about 9 s per VLM call** at `vlm_concurrency_per_document` 4. A slower company model needs a larger budget or more concurrency (#353).

## How it ran

- **Stack.** Temporal dev server (CLI), the S3 stand-in of `tests/s3/compose.yaml` (RustFS),
  `tools/fake_admission`, all on ports of the harness's own; one bucket per case; workers
  are `kp-canonicalization worker --queue <q> --profile tests/profiles/markdown-dev.yaml`,
  requests start with `kp-canonicalization start-request`, as admission's dispatcher starts
  them. One laptop (Apple silicon), so the seconds are relative, not PROD numbers.
- **dev.** The English runbook, the M1 SOP and `s01-etch-daily-check` of
  [`351/corpus`](../351/corpus), all public or self-made, with Picture OCR on this machine and Claude Sonnet 5.5 for
  Picture Interpretation and the summary, through Anthropic's OpenAI-compatible endpoint.
- **images.** A self-made document with 100 distinct 1200 x 800 images of 16 text lines each
  (drawn by `run.py`), real Picture OCR, the stand-in VLM (answering after 5.8 s) and summary (`tests/vlm.py`,
  `tests/summary.py` behind one HTTP endpoint). B kills the inference worker with SIGKILL once a
  third of the OCR items are registered and starts a new one.
- **burst.** 20 self-made Markdown files of just under 1 MB, started at once, stand-ins as
  above, measured until every parse closed; then the workflows are terminated. Parse overlap is computed from each workflow's history (Activity started and closed
  times); backlog from `DescribeTaskQueue` on the orchestration task queue every 0.25 s; memory
  is each worker's RSS (`ps`) every 0.2 s.

## Checks

`check.py` checks the evidence files against ranges: the overlap reached 4 and the control went
above it, backlog above 0, no retries, the retry reused what was registered, every outcome
`complete`, and start-up within 10 s. Run it with `.venv/bin/python docs/validation/350/check.py`.

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a      # dev only
scripts/heavy-lock 350-markdown -- .venv/bin/python docs/validation/350/run.py OUT dev images large burst
```

OUT is outside the repo. The ports (9350, 7350, 7351, 8350, 8351) must be free; Docker must
run.
