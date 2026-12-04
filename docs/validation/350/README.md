# #350 markdown@1's draft end to end on a local Temporal

The draft profile `tests/profiles/markdown-dev.yaml` (`markdown@1`, not released) run by the four
markdown workers, each started by the worker command, on a local Temporal dev server and the
S3 stand-in. [`run.py`](run.py) is the harness; the evidence files are what it wrote.

## Verdict

Every case passed. All numbers come from one laptop (Apple silicon) running the final run, `27e5a0`.

| Acceptance item (#350) | Measured | Evidence |
|---|---|---|
| The runbook and the M1 SOP run from the start input to `complete` against the DEV model, and the content passes every check | Both are `complete`, and `markdown_mapping.validate` passes again on the stored content. s01 is `complete` too. The runbook makes 0 model calls and has no image. The M1 SOP makes 1 VLM call (1,532 input tokens, 147 output). s01 makes 7 VLM calls (14,285 input, 3,126 output). The summary made no call: every section of these documents is shorter than `document-summary`'s 500-character minimum, so its outcome is `NO_TEXT`. The DEV calls for this ticket total 9 (1 in an earlier run, 8 in this one) | `evidence-dev.json` |
| 100 images with no Activity timeout; OCR seconds per image and the whole document | 0 retries and 0 timeouts. Picture OCR took 57.3 s for 100 images, 0.57 s per image (1200 x 800, 16 lines of text each). The whole document took 59.4 s from start-request to `complete`. One image at the 20 MP limit took 2.9 s on its own. parse took 1.3 s, including registering 100 attachments | `evidence-images.json` A, `dense_image` |
| Kill the inference worker mid-OCR: on the retry, registered items are skipped and the request completes | SIGKILL with 34 OCR items registered. Attempt 2 reused all 34 and ran the other 66. The native part, inventory, profile and every enrichment's content equal A's. The document took 71.7 s, about 30 s of it the heartbeat timeout | `evidence-images.json` B |
| Start-up time of the four workers | 0.62 to 0.68 s per worker, from process start to its "worker … on markdown-1.<queue>" line (inference includes the weights check) | `startup_s` in each file |
| 20 x 1 MB at once: parses on the orchestration worker stay within the cap, the rest wait as backlog; peak memory | At most 4 parses overlapped. The two-worker control reached 8, so the measurement can see more than the cap. The orchestration task queue's backlog peaked at 24, and a parse waited up to 7.8 s. Peak RSS was 404 MiB on the orchestration worker. Each parse took 0.67 to 1.91 s | `evidence-burst.json` |

Peak RSS per worker, for #78:

| Worker | Idle or light (MiB) | Busy (MiB) |
|---|---|---|
| orchestration | 197 (100 images) | 404 (four 1 MB parses at once) |
| inference | 185 | 1,440 (RapidOCR, onnxruntime with 4 intra-op threads) |
| vlm | 186 to 211 | — |
| summary | 185 to 239 | — |

Findings that are not failures:

- **Status reports wait behind parses.** The cap of 4 applies to the whole orchestration worker, as the ticket says, not to parse alone. In the burst, a `report` Activity waited up to 7.0 s to start (4.3 s with two workers).
- **The summary of 20 x 1 MB does not fit `summary_budget_s` against this harness's stand-in.** Two earlier runs (2026-12-05) waited for completion:
  - With one summary worker, the stand-in answered 12,828 summary requests in the 900 s budget.
  - With four workers it answered 14,459, so the bottleneck was the stand-in, a single Python HTTP server.
  - Each time, all 20 documents failed at finalize with `ENRICHMENT_INCOMPLETE`, retryable and category platform: every summary was `SERVICE_UNAVAILABLE` when the budget ran out.
  - A 1 MB Markdown file makes more than 600 summary requests. That figure is #353's to measure against a real endpoint. The final burst therefore measures up to the last parse and then terminates the workflows.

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
  (drawn by `run.py`), real Picture OCR, the stand-in VLM and summary (`tests/vlm.py`,
  `tests/summary.py` behind one HTTP endpoint). B kills the inference worker with SIGKILL once a
  third of the OCR items are registered and starts a new one.
- **burst.** 20 self-made Markdown files of just under 1 MB, started at once, stand-ins as
  above, measured until every parse closed; then the workflows are terminated. Parse overlap is computed from each workflow's history (Activity started and closed
  times); backlog from `DescribeTaskQueue` on the orchestration task queue every 0.25 s; memory
  is each worker's RSS (`ps`) every 0.2 s.

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a      # dev only
scripts/heavy-lock 350-markdown -- .venv/bin/python docs/validation/350/run.py OUT dev images burst
```

OUT is outside the repo. The ports (9350, 7350, 7351, 8350, 8351) must be free; Docker must
run.
