# #350 markdown@1's draft end to end on a local Temporal

The draft profile `tests/profiles/markdown-dev.yaml` (`markdown@1`, not released) run by the four
markdown workers, each started by the worker command, on a local Temporal dev server and the
S3 stand-in. [`run.py`](run.py) is the harness; the evidence files are what it wrote.

## Verdict

RESULTS_PENDING

## How it ran

- **Stack.** Temporal dev server (CLI), the S3 stand-in of `tests/s3/compose.yaml` (RustFS),
  `tools/fake_admission`, all on ports of the harness's own; one bucket per case; workers
  are `kp-canonicalization worker --queue <q> --profile tests/profiles/markdown-dev.yaml`,
  requests start with `kp-canonicalization start-request`, as admission's dispatcher starts
  them. One laptop (Apple silicon), so the seconds are relative, not PROD numbers.
- **dev.** The English runbook and the M1 SOP of
  [`351/corpus`](../351/corpus) with Picture OCR on this machine and Claude Sonnet 5.5 for
  Picture Interpretation and the summary, through Anthropic's OpenAI-compatible endpoint.
- **images.** A self-made document with 100 distinct 1200 x 800 images of 16 text lines each
  (drawn by `run.py`), real Picture OCR, the stand-in VLM and summary (`tests/vlm.py`,
  `tests/summary.py` behind one HTTP endpoint). B kills the inference worker with SIGKILL once a
  third of the OCR items are registered and starts a new one.
- **burst.** 20 self-made Markdown files of just under 1 MB, started at once, stand-ins as
  above. Parse overlap is computed from each workflow's history (Activity started and closed
  times); backlog from `DescribeTaskQueue` on the orchestration task queue every 0.25 s; memory
  is each worker's RSS (`ps`) every 0.2 s.

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a      # dev only
scripts/heavy-lock 350-markdown -- .venv/bin/python docs/validation/350/run.py OUT dev images burst
```

OUT is outside the repo. The ports (9350, 7350, 7351, 8350, 8351) must be free; Docker must
run.
