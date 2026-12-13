# #586: time per stage from upload to a served Document, two local runs, and the tool to rerun it

**Results (2026-12-12 and 2026-12-13, on one arm64 laptop; the papers and the real-model Documents one at a time).**

- **The platform's own overhead is under 2 s for a Document submitted alone.** It was 0.3 to 1.9 s for the papers, the real-model Documents and the acceptance rerun. That covers declare to finalize, finalize to workflow start, the workflow's queue waits and own tasks, finalize to accepted, and accepted to the reference projection serving it. In run 1's synthetic batches of four, waiting for the shared workers raised it to 3.2 s.
- **A PDF's time goes to docling and to the models.** On the kind cluster, with model stand-ins that answer at once, docling's parse is 88 to 91% of a paper's time to canonical. With Sonnet 5.5 and a local d3-mini, the summary and then the d3 quality check are the longest stretch.
- **d3 starts only after all three enrichment branches have ended:** local, VLM and summary. The workflow awaits their gather, then runs `check`.
- **Inside the workflow, an Activity is executing 99% or more of the time** when one Document runs alone. For the papers and the real-model Documents, the queue waits add up to 0.03 s or less per Document, and the workflow's own tasks to 0.09 s or less.

These are two local runs, not the company's numbers. [What compares](#what-compares-with-a-company-run-and-what-does-not) says which figures to set beside a company run. [Rerun on a company deployment](#rerun-on-a-company-deployment) says how to take that run with the same tool.

## Method

### What is read

The tool reads three records the platform already keeps. It adds no instrumentation, no chart value and no setting:

| Source | What it gives | How the tool reads it |
|---|---|---|
| Temporal, the platform's namespace | Each workflow history: workflow start and close; each Activity's scheduled, started and closed times and attempt; each workflow task | `list_workflows` with `StartTime >= --since`, then `fetch_history` of each |
| The admission database (PostgreSQL in the pilot) | `batch.created_at`, `batch.finalized_at`, `outbox.dispatched_at`, `canonical_revision.accepted_at`, the request's state, and the Source's `document_id` | A read-only session, selecting only these columns of the requests created since `--since` |
| The `api`'s JSON log | The `kp_admission.handoff` lines: each projection's `take`, `confirm` and `report`. These are the only record of when a projection took and served a Document | `kubectl logs` of each `api` pod, or a directory of log files |

It does not read the object store, document content, file names or model answers.

A workflow is joined to its request by id: the workflow id is the `request_id`. A child workflow, the summary's `summary_chunks`, is joined by its parent id. A handoff line is joined by `document_uid`. The tool takes the first `take` at or after the canonical acceptance, and only before the next revision of the same Document was accepted.

### The stages

Every time is UTC. "Span" means from the first Activity of the group being scheduled to the last one closing.

| Stage | From | To |
|---|---|---|
| declare -> finalize (batch) | `batch.created_at` | `batch.finalized_at`: the Source's declare, upload and finalize, as Admission saw them |
| finalize -> dispatched (outbox) | `batch.finalized_at` | `outbox.dispatched_at`: mostly the dispatcher's 1 s poll |
| dispatched -> workflow started | `outbox.dispatched_at` | the history's `WorkflowExecutionStarted` |
| phase prepare, parse, enrich, finalize | span of `prepare`; of `parse_group`, `parse` and `assemble`; of `inventory`, `enrich_*`, `summary_*` and `check`; of `finalize` | |
| enrich: local, VLM, summary, d3 | span of `enrich_local`; of `enrich_vlm`; of `summary_sections`, `summary_chunk` and `summary_overview`; of `check` | They overlap: local, VLM and summary run in parallel, then d3 |
| workflow started -> finalize Activity closed | workflow start | the `finalize` Activity's close |
| of which work, queue, workflow task, other | the same interval, cut so that the four add up: **work** while some Activity other than `report` executes; **queue** while none executes and one waits in its task queue; **workflow task** while only the workflow's own task is queued or running; **other** for the rest | |
| finalize Activity closed -> canonical accepted | `finalize` closed | `canonical_revision.accepted_at` |
| canonical accepted -> taken | `accepted_at`. A Document is offered when it is accepted; no separate time exists | the projection's first `take` in the api log |
| taken -> served | that `take` | the projection's first `report` with no failure reason after it: its `done` |
| finalize -> canonical accepted, finalize -> served | `batch.finalized_at` | the acceptance; the served report |

The Activity table gives, per format, task-queue lane and Activity type:
- the queue wait, from `ActivityTaskScheduled` to `Started`, first attempts only;
- the execution, from `Started` to closed;
- the retries and the executions that did not complete.

**Model time on a deployment comes from that table.** Read the execution of `enrich_vlm`, of `summary_*` and of `check`. The per-call table below needs a reverse proxy in front of each model endpoint (`proxy.py`). That is for a machine of one's own only; nothing is put in front of the company's model services.

**Statistics.** The median, the nearest-rank p90 and the max. A stage that a Document lacks, such as d3 for Markdown, is counted as n 0 and keeps its row.

**Clocks.** Some stages start in the database and end in Temporal or in the api log, so they compare two clocks. The tool records one reading of the database clock against the machine that ran the export (`db/clock.json`). It reports that reading and does not apply it. In run 2 the offset was -1.2 ms. That reading came from the run's own export, under an older key, so its `profile.md` says there is no clock reading. A take that lands inside the skew, before `accepted_at` on the database's clock, is not counted, and the projection's stages show `-`.

## Run 1: kind cluster, model stand-ins (2026-12-12)

The cluster was deployed by the deployment document, from the product trees split from `dev` `de93eca7`. Every model service was the rehearsal's strict stand-in, which answers at once, so these numbers are the platform's and docling's time only.

Two parts:
- **Synthetic:** the e2e driver's scenarios and the quick start, in sequence. Scenario 3 and part E each submit four Documents in one batch. The PDFs are generated one-page files with two lines: docling ran, the summary found no text, and the d3 service was never called. The Markdown documents are generated too. The window is every process request finalized before 18:00 UTC.
- **Papers:** three corpus papers, one at a time: arXiv 2505.20286 (12 pages), 2601.01885 (27 pages) and 2505.22954 (64 pages).

Run 1 predates #579 (the api's keep-alive) and #580 (the inference worker's memory). In a later batch of 17 papers, submitted at once and outside this page's tables, the inference worker was OOMKilled once, and one `parse_group` was retried. That batch is a load case: one inference worker with one slot served 448 pages. Finalize to served took 1,020 to 1,285 s per paper, and about 93% of each paper's in-workflow time was queue for that worker.

### Run 1, synthetic: stages

The tool's output, [`data/run1-kind-synthetic/`](data/run1-kind-synthetic/profile.md), holds the per-document and Activity tables.

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 10 | 0.058 | 0.116 | 0.116 |
| Markdown | finalize -> dispatched (outbox) | 10 | 0.385 | 0.747 | 0.995 |
| Markdown | dispatched -> workflow started | 10 | 0.003 | 0.005 | 0.009 |
| Markdown | phase prepare | 10 | 0.008 | 0.009 | 0.009 |
| Markdown | phase parse | 10 | 0.031 | 0.040 | 0.052 |
| Markdown | phase enrich | 10 | 0.291 | 0.570 | 0.573 |
| Markdown | phase finalize | 10 | 0.065 | 0.071 | 0.074 |
| Markdown |   enrich: local (OCR, table status) | 10 | 0.226 | 0.472 | 0.476 |
| Markdown |   enrich: VLM (pictures, formula, code) | 10 | 0.078 | 0.125 | 0.127 |
| Markdown |   enrich: summary | 10 | 0.234 | 0.273 | 0.275 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 10 | 0.454 | 0.764 | 0.768 |
| Markdown |   of which work | 10 | 0.270 | 0.403 | 0.425 |
| Markdown |   of which queue | 10 | 0.091 | 0.226 | 0.245 |
| Markdown |   of which workflow task | 10 | 0.077 | 0.118 | 0.128 |
| Markdown |   of which other | 10 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 10 | 0.174 | 0.183 | 0.184 |
| Markdown | canonical accepted -> taken (retrieval) | 7 | 0.686 | 0.921 | 0.921 |
| Markdown | taken -> served (retrieval) | 7 | 0.016 | 0.032 | 0.032 |
| Markdown | finalize -> canonical accepted | 10 | 1.044 | 1.358 | 1.559 |
| Markdown | finalize -> served (retrieval) | 7 | 1.942 | 2.291 | 2.291 |
| PDF | declare -> finalize (batch) | 16 | 0.030 | 0.116 | 0.116 |
| PDF | finalize -> dispatched (outbox) | 16 | 0.318 | 0.601 | 0.609 |
| PDF | dispatched -> workflow started | 16 | 0.002 | 0.007 | 0.008 |
| PDF | phase prepare | 16 | 0.015 | 0.022 | 0.025 |
| PDF | phase parse | 16 | 0.806 | 1.544 | 1.553 |
| PDF | phase enrich | 16 | 0.079 | 0.453 | 0.453 |
| PDF | phase finalize | 16 | 0.023 | 0.071 | 0.072 |
| PDF |   enrich: local (OCR, table status) | 16 | 0.004 | 0.052 | 0.152 |
| PDF |   enrich: VLM (pictures, formula, code) | 16 | 0.007 | 0.054 | 0.056 |
| PDF |   enrich: summary | 16 | 0.054 | 0.263 | 0.264 |
| PDF |   enrich: d3 quality check | 16 | 0.006 | 0.053 | 0.054 |
| PDF | workflow started -> finalize Activity closed | 16 | 0.946 | 2.176 | 2.216 |
| PDF |   of which work | 16 | 0.867 | 0.969 | 1.654 |
| PDF |   of which queue | 16 | 0.008 | 1.076 | 1.093 |
| PDF |   of which workflow task | 16 | 0.032 | 0.237 | 0.290 |
| PDF |   of which other | 16 | 0.000 | 0.001 | 0.001 |
| PDF | finalize Activity closed -> canonical accepted | 16 | 0.005 | 0.185 | 0.187 |
| PDF | canonical accepted -> taken (retrieval) | 15 | 0.594 | 0.936 | 0.965 |
| PDF | taken -> served (retrieval) | 15 | 0.017 | 0.033 | 0.043 |
| PDF | finalize -> canonical accepted | 16 | 1.437 | 2.758 | 3.007 |
| PDF | finalize -> served (retrieval) | 15 | 2.053 | 3.007 | 3.961 |

The reference projection's stages have fewer rows than the requests. The log has no take by the reference projection for the quick start's three Documents, whose Source requires no projection, or for the control `2667f5:c1-markdown`.

### Run 1, papers: per Document and stages

[`data/run1-kind-papers/`](data/run1-kind-papers/profile.md). `f934c9:b0` is 2505.20286, `559b8b:b0` is 2601.01885 and `0779e0:b0` is 2505.22954.

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| f934c9:b0 | PDF | succeeded | Completed | 0.05 | 21.00 | 1.90 | 0.14 | 23.12 | 0.20 | 23.31 | 23.02 | 0.01 | 0.04 |
| 559b8b:b0 | PDF | succeeded | Completed | 0.48 | 48.09 | 5.69 | 0.80 | 54.66 | 0.51 | 55.17 | 54.10 | 0.01 | 0.05 |
| 0779e0:b0 | PDF | succeeded | Completed | 0.79 | 70.76 | 7.28 | 0.36 | 79.39 | 0.63 | 80.02 | 78.50 | 0.02 | 0.08 |

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| PDF | declare -> finalize (batch) | 3 | 0.037 | 0.049 | 0.049 |
| PDF | finalize -> dispatched (outbox) | 3 | 0.477 | 0.783 | 0.783 |
| PDF | dispatched -> workflow started | 3 | 0.004 | 0.006 | 0.006 |
| PDF | phase prepare | 3 | 0.063 | 0.106 | 0.106 |
| PDF | phase parse | 3 | 48.090 | 70.758 | 70.758 |
| PDF | phase enrich | 3 | 5.690 | 7.279 | 7.279 |
| PDF | phase finalize | 3 | 0.299 | 0.428 | 0.428 |
| PDF |   enrich: local (OCR, table status) | 3 | 4.794 | 6.809 | 6.809 |
| PDF |   enrich: VLM (pictures, formula, code) | 3 | 1.883 | 2.553 | 2.553 |
| PDF |   enrich: summary | 3 | 0.773 | 1.198 | 1.198 |
| PDF |   enrich: d3 quality check | 3 | 0.357 | 0.801 | 0.801 |
| PDF | workflow started -> finalize Activity closed | 3 | 54.168 | 78.594 | 78.594 |
| PDF |   of which work | 3 | 54.102 | 78.498 | 78.498 |
| PDF |   of which queue | 3 | 0.012 | 0.018 | 0.018 |
| PDF |   of which workflow task | 3 | 0.054 | 0.077 | 0.077 |
| PDF |   of which other | 3 | 0.001 | 0.001 | 0.001 |
| PDF | finalize Activity closed -> canonical accepted | 3 | 0.006 | 0.007 | 0.007 |
| PDF | canonical accepted -> taken (retrieval) | 3 | 0.481 | 0.588 | 0.588 |
| PDF | taken -> served (retrieval) | 3 | 0.033 | 0.046 | 0.046 |
| PDF | finalize -> canonical accepted | 3 | 54.656 | 79.387 | 79.387 |
| PDF | finalize -> served (retrieval) | 3 | 55.170 | 80.021 | 80.021 |

The parse phase took 1.1 to 1.8 s per page on this laptop.

## Run 2: real models on the local stack (2026-12-13)

The whole platform ran from `tools.e2e.up` with `--models real`, from `dev` `9638ccd1`:
- Sonnet 5.5 for the VLM and the summary, on Anthropic's OpenAI-compatible endpoint;
- d3-mini from its model package's `d3_server.py` on this laptop: MPS, batch size 1, one forward at a time.

Three PDFs and three Markdown documents ran one at a time, with 15 s of quiet between them. A logging reverse proxy (`proxy.py`) stood in front of each model endpoint. It records timing, byte lengths and status, never a body or a header.

[`data/run2-real-models/`](data/run2-real-models/profile.md):
- `882200:b0` is arXiv 2505.20286 (12 pages);
- `efebbf:b0` is 2506.10943 (22 pages);
- `f815f7:b0` is 2602.08234 (31 pages);
- `3aedb3:b0` is `p07-harbor-gc`;
- `88a9cc:b0` is `s05-tool-alarm-runbook`;
- `47186d:b0` is `s03-wafer-defect-review`.

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 882200:b0 | PDF | succeeded | Completed | 0.55 | 7.72 | 36.67 | 11.26 | 45.40 | 0.73 | 46.13 | 44.74 | 0.02 | 0.07 |
| efebbf:b0 | PDF | succeeded | Completed | 0.04 | 10.49 | 44.97 | 20.23 | 55.88 | 0.54 | 56.42 | 55.74 | 0.02 | 0.07 |
| f815f7:b0 | PDF | succeeded | Completed | 0.27 | 16.57 | 82.66 | 50.21 | 100.10 | 0.80 | 100.90 | 99.71 | 0.03 | 0.09 |
| 3aedb3:b0 | Markdown | succeeded | Completed | 0.61 | 0.14 | 11.71 | - | 12.58 | 0.66 | 13.24 | 11.90 | 0.01 | 0.04 |
| 88a9cc:b0 | Markdown | succeeded | Completed | 0.80 | 0.08 | 14.91 | - | 15.89 | 0.85 | 16.74 | 15.04 | 0.01 | 0.03 |
| 47186d:b0 | Markdown | succeeded | Completed | 0.78 | 0.11 | 14.27 | - | 15.26 | 0.83 | 16.09 | 14.44 | 0.01 | 0.03 |

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 3 | 0.174 | 0.219 | 0.219 |
| Markdown | finalize -> dispatched (outbox) | 3 | 0.772 | 0.790 | 0.790 |
| Markdown | dispatched -> workflow started | 3 | 0.007 | 0.008 | 0.008 |
| Markdown | phase prepare | 3 | 0.009 | 0.018 | 0.018 |
| Markdown | phase parse | 3 | 0.106 | 0.144 | 0.144 |
| Markdown | phase enrich | 3 | 14.268 | 14.910 | 14.910 |
| Markdown | phase finalize | 3 | 0.057 | 0.066 | 0.066 |
| Markdown |   enrich: local (OCR, table status) | 3 | 2.145 | 3.586 | 3.586 |
| Markdown |   enrich: VLM (pictures, formula, code) | 3 | 8.821 | 14.252 | 14.252 |
| Markdown |   enrich: summary | 3 | 11.680 | 14.895 | 14.895 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 3 | 14.475 | 15.087 | 15.087 |
| Markdown |   of which work | 3 | 14.435 | 15.044 | 15.044 |
| Markdown |   of which queue | 3 | 0.010 | 0.012 | 0.012 |
| Markdown |   of which workflow task | 3 | 0.034 | 0.042 | 0.042 |
| Markdown |   of which other | 3 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 3 | 0.009 | 0.011 | 0.011 |
| Markdown | canonical accepted -> taken (retrieval) | 3 | 0.803 | 0.820 | 0.820 |
| Markdown | taken -> served (retrieval) | 3 | 0.026 | 0.035 | 0.035 |
| Markdown | finalize -> canonical accepted | 3 | 15.260 | 15.893 | 15.893 |
| Markdown | finalize -> served (retrieval) | 3 | 16.089 | 16.738 | 16.738 |
| PDF | declare -> finalize (batch) | 3 | 0.057 | 0.142 | 0.142 |
| PDF | finalize -> dispatched (outbox) | 3 | 0.262 | 0.535 | 0.535 |
| PDF | dispatched -> workflow started | 3 | 0.008 | 0.017 | 0.017 |
| PDF | phase prepare | 3 | 0.154 | 0.157 | 0.157 |
| PDF | phase parse | 3 | 10.493 | 16.566 | 16.566 |
| PDF | phase enrich | 3 | 44.966 | 82.658 | 82.658 |
| PDF | phase finalize | 3 | 0.278 | 0.412 | 0.412 |
| PDF |   enrich: local (OCR, table status) | 3 | 3.099 | 3.256 | 3.256 |
| PDF |   enrich: VLM (pictures, formula, code) | 3 | 18.986 | 19.092 | 19.092 |
| PDF |   enrich: summary | 3 | 25.372 | 32.373 | 32.373 |
| PDF |   enrich: d3 quality check | 3 | 20.229 | 50.213 | 50.213 |
| PDF | workflow started -> finalize Activity closed | 3 | 55.831 | 99.825 | 99.825 |
| PDF |   of which work | 3 | 55.743 | 99.707 | 99.707 |
| PDF |   of which queue | 3 | 0.025 | 0.031 | 0.031 |
| PDF |   of which workflow task | 3 | 0.070 | 0.087 | 0.087 |
| PDF |   of which other | 3 | 0.001 | 0.001 | 0.001 |
| PDF | finalize Activity closed -> canonical accepted | 3 | 0.007 | 0.008 | 0.008 |
| PDF | canonical accepted -> taken (retrieval) | 3 | 0.686 | 0.765 | 0.765 |
| PDF | taken -> served (retrieval) | 3 | 0.043 | 0.043 | 0.043 |
| PDF | finalize -> canonical accepted | 3 | 55.878 | 100.102 | 100.102 |
| PDF | finalize -> served (retrieval) | 3 | 56.418 | 100.900 | 100.900 |

**Model calls,** from the proxy. Every call answered HTTP 200 on the first try. `schema` is the request's response-format name; d3 has none.

| format | service | schema | calls | not 2xx | p50 s | p90 s | max s |
|---|---|---|---|---|---|---|---|
| Markdown | summary | guide | 3 | 0 | 1.80 | 1.85 | 1.85 |
| Markdown | summary | map | 3 | 0 | 2.43 | 2.95 | 2.95 |
| Markdown | summary | reduce | 3 | 0 | 2.10 | 3.02 | 3.02 |
| Markdown | summary | repair | 1 | 0 | 2.31 | 2.31 | 2.31 |
| Markdown | summary | verify | 15 | 0 | 1.56 | 2.06 | 2.15 |
| Markdown | vlm | standalone-picture-interpretation | 21 | 0 | 3.52 | 5.35 | 7.50 |
| PDF | d3 | - | 56 | 0 | 1.05 | 2.81 | 4.11 |
| PDF | summary | guide | 3 | 0 | 2.25 | 3.56 | 3.56 |
| PDF | summary | map | 18 | 0 | 4.73 | 6.42 | 7.41 |
| PDF | summary | reduce | 3 | 0 | 4.73 | 4.91 | 4.91 |
| PDF | summary | repair | 11 | 0 | 2.15 | 2.93 | 2.94 |
| PDF | summary | verify | 107 | 0 | 1.72 | 2.61 | 4.33 |
| PDF | vlm | formula | 13 | 0 | 1.57 | 2.68 | 2.75 |
| PDF | vlm | picture-interpretation | 15 | 0 | 7.08 | 12.34 | 13.59 |

**Concurrency reached against what is configured.** This comes from the same proxy logs, from the run's own analysis and not from this tool. It is carried here because it shows the configured limits at work.

| service | configured | reached |
|---|---|---|
| VLM | `vlm_concurrency_per_document` 4 | 4 in every Document with 4 or more pictures |
| summary | `summary_concurrency_per_document` 4 chunks; `summary_requests_per_worker` 16 | 16 in the 12-page PDF, for 0.8 s; 12 to 13 in the other PDFs; 1 to 4 in Markdown |
| d3 | 1, the local override | 1 throughout. For the 31-page PDF, d3 is half the time: 30 calls in a row, 50.2 s |

## Machine and settings

| Item | Run 1 (kind) | Run 2 (local stack) |
|---|---|---|
| Hardware | Apple M5 Pro, 18 CPU cores, 48 GiB memory, arm64 | the same machine |
| Docker | Docker Desktop 29.9.2: 18 CPUs, 23.4 GiB memory | the same; only PostgreSQL and the S3 stand-in ran in Docker |
| Kubernetes | kind v0.33.0, node image `kindest/node:v1.34.3`, one node (control plane only) | none: the api, the dispatcher, the workers, the reference projection and the proxy ran as host processes on loopback |
| Temporal | `temporal server start-dev` (image `temporalio/temporal:1.9.1`) in the cluster | `temporal server start-dev` 1.9.1 (server 1.32.0) on the host, SQLite |
| PostgreSQL, object store | the chart's SIT dependencies: `postgres:17.10-alpine`, `rustfs/rustfs:1.0.4` | `postgres:17.10-alpine` and the RustFS S3 stand-in, in Docker |
| Source commit | `dev` `de93eca7`, split into the product trees and built as images | `dev` `9638ccd1`, run from the worktree |
| Processing Profiles | the bundled `paper-pdf@1` and `markdown@1`, with the deployment's model names set to the stand-in | `tests/profiles/paper-pdf-dev.yaml` with its VLM set to Sonnet 5.5, and `tests/profiles/markdown-dev.yaml` |
| `KP_CANONICALIZATION_SETTINGS` | not set: the families' defaults | PDF: `{"d3_request_deadline_s": {"total": 120}, "d3_concurrency_per_document": 1}`; Markdown: not set |
| Concurrency settings | `vlm_concurrency_per_document` 4, `summary_concurrency_per_document` 4, `summary_requests_per_worker` 16, `d3_concurrency_per_document` 4 | the same, except d3 at 1 |
| Model endpoints | the strict stand-in, which answers at once, on this machine | VLM and summary: Sonnet 5.5 over the internet; d3: d3-mini on MPS, one at a time |

d3 runs at 1 in run 2 because `d3_server.py` on this laptop serves one forward at a time. The override is set by the run's script, `docs/validation/510/real.py`, which stays in the source repository. It is not a finding.

**Run 1's workloads,** as rendered from the chart at `de93eca7` with the rehearsal's values files. Those files change one resource default: the inference workers request 2 CPU and 3 Gi instead of the chart's measured 4 CPU and 4 Gi, to fit this machine. Everything else is the chart's default. One set of workers ran per Processing Profile version.

| Workload | Replicas | Requests | Limits | Activity slots per worker |
|---|---|---|---|---|
| `api` | 2 | 250m CPU, 384 Mi | 1 CPU, 1 Gi | one uvicorn worker per pod |
| dispatcher | 2 | 100m, 192 Mi | 500m, 512 Mi | - |
| reference projection puller | 1 | 100m, 256 Mi | 1 CPU, 1 Gi | - |
| reference projection query | 1 | 100m, 192 Mi | 500m, 512 Mi | - |
| orchestration (paper-pdf-1, markdown-1) | 1 each | 250m, 512 Mi | 1 CPU, 1 Gi | paper-pdf: the SDK's default; markdown: 4 |
| inference (paper-pdf-1, markdown-1) | 1 each | 2 CPU, 3 Gi | 4 CPU, 5 Gi | 1 |
| vlm (paper-pdf-1, markdown-1) | 1 each | 250m, 512 Mi | 1 CPU, 1 Gi | 5 |
| summary (paper-pdf-1, markdown-1) | 1 each | 250m, 512 Mi | 1 CPU, 1 Gi | 5 |
| d3 (paper-pdf-1) | 1 | 250m, 512 Mi | 1 CPU, 1 Gi | 5 |

The slots are fixed in the worker code (`VLM_SLOTS`, `SUMMARY_SLOTS`, `D3_SLOTS`, one inference slot, markdown's `ORCHESTRATION_SLOTS`), not in the chart.

**Documents:**
- Run 1 synthetic: the e2e driver's generated files.
- Run 1 papers: arXiv 2505.20286, 2601.01885, 2505.22954.
- Run 2 PDFs: arXiv 2505.20286, 2506.10943, 2602.08234.
- Run 2 Markdown: `s05-tool-alarm-runbook` and `s03-wafer-defect-review` from the Markdown corpus of #351, `docs/validation/351/corpus/` in `kp-canonicalization`'s tree. `p07-harbor-gc` is a public page of the Harbor project's documentation; it is listed in that corpus's statistics and is not in the repo.

The papers are not in the repo.

## What compares with a company run, and what does not

**Compares:**
- **The platform's own overhead:**
  - the upload calls, apart from the network;
  - finalize to dispatched: the dispatcher's 1 s poll;
  - dispatched to workflow start;
  - the queue waits and workflow tasks while workers are idle;
  - canonical accepted to taken: the reference projection's 1 s idle poll;
  - taken to served.
  A company Temporal server and database will move these by milliseconds to tenths of a second, not by seconds.
- **Call counts per Document.** They follow the profile and the Document: pictures, formulas, summary chunks and d3 items. `repair` requests may move a little with the model's answers. This tool does not count calls on a deployment, because the workflow histories carry no counts. The expected counts follow from the canonical content of each Document.
- **Concurrency, as configured.** Here the VLM filled its 4 per Document, the summary burst to the worker's 16, and d3 ran at its configured 1. Measuring what is reached takes the proxy, which a company deployment does not have. So the company compares the configured values: the settings and the slots under [Machine and settings](#machine-and-settings).
- **The shape of the PDF path:** parse, then the longest of local, VLM and summary, then d3, then finalize.

**Does not compare:**
- **Model latency.** Sonnet 5.5 over the internet and d3-mini on a laptop's MPS are not the company's VLM, summary model and d3 service.
- **Docling's speed.** That is CPU time on an arm64 laptop; the company's nodes are different CPUs, with different limits.
- **Load.** The papers and the real-model Documents ran one at a time, and the synthetic scenarios at most four at once. With several Documents at once, the inference lane and the summary worker's 16 requests are shared, and queue time appears, as in run 1's batch of 17.
- **Temporal itself.** Both runs used the Temporal dev server.

## Rerun on a company deployment

The rerun uses the pilot's PostgreSQL. PROD's admission database is MongoDB, which this tool does not read.

**What is needed:**
- read access to the platform's Temporal namespace: list and fetch history;
- a read-only login to the admission database;
- `kubectl logs` on the `api` pods. The tool runs nothing inside a pod;
- `kp-admission`'s development environment, from `uv sync --frozen` at the root of the `kp-admission` repo. The tools use only `temporalio` and `psycopg`, which are in it.

The routes from a development machine to Temporal and to the database are in the deployment document, `docs/operations/knowledge-platform-deployment.md` in `knowledge-platform-chart`.

**Steps:**

1. Note the time in UTC, then submit the Documents one at a time, as these runs did, and wait for each to be served before the next. Use the same papers if they can go in, or Documents like them. In a test environment, the e2e driver does this one file at a time: `python -m tools.e2e.run CONFIG.json --scenarios none --files FILE` ([#510](../510/README.md) gives its configuration and where it may run).
2. Export:

   ```sh
   python docs/validation/586/export.py --out RUN --since 2026-12-20T09:00:00Z \
       --temporal TEMPORAL_ADDRESS --namespace NAMESPACE --dsn 'postgresql://USER@HOST:5432/admission' \
       --kubeconfig KUBECONFIG --context CONTEXT --k8s-namespace PLATFORM_NAMESPACE
   ```

   - `--temporal`, `--namespace` and `--dsn` default to `TEMPORAL_ADDRESS`, `TEMPORAL_NAMESPACE` and `KP_ADMISSION_DATABASE_URL`, the variables the platform's roles read.
   - `--selector` (default `app.kubernetes.io/component=api`) picks the `api` pods.
   - Without Kubernetes, `--log-dir DIR` copies the `*.log` files of a directory instead, as the acceptance rerun below does.
   - A pod that restarted during the run has lost its earlier log, and so a projection's take and served times for that period.
3. Profile:

   ```sh
   python docs/validation/586/profile.py RUN [--since T] [--until T] [--projection retrieval]
   ```

   - It writes `profile.md`, `stages.csv`, `documents.csv` and `activities.csv` into `RUN`.
   - `--projection` names the projection timed to served; `retrieval` is the reference projection's name in these runs.
   - `--since` and `--until` pick the requests by when their batch was finalized.
   - `python docs/validation/586/profile.py --selftest` checks the tool on a fixed synthetic history; CI runs it (`tests/test_latency_profile.py`).
4. Compare `profile.md` with this page, row by row. The stage and Activity tables have the same columns. Set the company's rows beside:
   - run 2 for the PDF and Markdown path with real models;
   - run 1 papers for docling;
   - run 1 synthetic for the platform's own stages.
   Model time is the execution of `enrich_vlm`, `summary_*` and `check` in the Activity table. Record the company machine's CPU and memory, the chart values and `KP_CANONICALIZATION_SETTINGS` in the same form as [Machine and settings](#machine-and-settings).

## Acceptance rerun: the tool against `tools.e2e.up`

On 2026-12-13 the tool ran against the local stack with fake models, from this ticket's branch. The stack has no Kubernetes, so the api's log came from the stack's `--out` directory with `--log-dir`. The run used:
- one PDF, `tests/fixtures/check.pdf` (one page);
- one Markdown document, `docs/validation/351/corpus/s05-tool-alarm-runbook`;
- the driver with `--scenarios none --files`, one Document after the other.

It went through the same `export.py` and `profile.py` as above. The stage table has the same columns and rows as the tables of runs 1 and 2. The full output is in [`data/rerun-e2e-fake/`](data/rerun-e2e-fake/profile.md). The one-page PDF's 11.3 s parse was the inference worker's first document. In run 2's free rehearsal, too, a cold worker's first parse took about 9 s longer.

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 321beb:b0 | PDF | succeeded | Completed | 0.66 | 11.26 | 2.29 | 0.09 | 14.44 | 0.79 | 15.23 | 13.71 | 0.02 | 0.05 |
| a216f7:b0 | Markdown | succeeded | Completed | 0.17 | 0.09 | 2.46 | - | 2.83 | 1.02 | 3.85 | 2.60 | 0.01 | 0.04 |

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 1 | 0.129 | 0.129 | 0.129 |
| Markdown | finalize -> dispatched (outbox) | 1 | 0.168 | 0.168 | 0.168 |
| Markdown | dispatched -> workflow started | 1 | 0.005 | 0.005 | 0.005 |
| Markdown | phase prepare | 1 | 0.021 | 0.021 | 0.021 |
| Markdown | phase parse | 1 | 0.085 | 0.085 | 0.085 |
| Markdown | phase enrich | 1 | 2.463 | 2.463 | 2.463 |
| Markdown | phase finalize | 1 | 0.044 | 0.044 | 0.044 |
| Markdown |   enrich: local (OCR, table status) | 1 | 2.445 | 2.445 | 2.445 |
| Markdown |   enrich: VLM (pictures, formula, code) | 1 | 0.135 | 0.135 | 0.135 |
| Markdown |   enrich: summary | 1 | 0.231 | 0.231 | 0.231 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 1 | 2.646 | 2.646 | 2.646 |
| Markdown |   of which work | 1 | 2.600 | 2.600 | 2.600 |
| Markdown |   of which queue | 1 | 0.010 | 0.010 | 0.010 |
| Markdown |   of which workflow task | 1 | 0.037 | 0.037 | 0.037 |
| Markdown |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 1 | 0.007 | 0.007 | 0.007 |
| Markdown | canonical accepted -> taken (retrieval) | 1 | 0.992 | 0.992 | 0.992 |
| Markdown | taken -> served (retrieval) | 1 | 0.030 | 0.030 | 0.030 |
| Markdown | finalize -> canonical accepted | 1 | 2.827 | 2.827 | 2.827 |
| Markdown | finalize -> served (retrieval) | 1 | 3.849 | 3.849 | 3.849 |
| PDF | declare -> finalize (batch) | 1 | 0.033 | 0.033 | 0.033 |
| PDF | finalize -> dispatched (outbox) | 1 | 0.643 | 0.643 | 0.643 |
| PDF | dispatched -> workflow started | 1 | 0.013 | 0.013 | 0.013 |
| PDF | phase prepare | 1 | 0.155 | 0.155 | 0.155 |
| PDF | phase parse | 1 | 11.258 | 11.258 | 11.258 |
| PDF | phase enrich | 1 | 2.288 | 2.288 | 2.288 |
| PDF | phase finalize | 1 | 0.044 | 0.044 | 0.044 |
| PDF |   enrich: local (OCR, table status) | 1 | 2.177 | 2.177 | 2.177 |
| PDF |   enrich: VLM (pictures, formula, code) | 1 | 0.078 | 0.078 | 0.078 |
| PDF |   enrich: summary | 1 | 0.077 | 0.077 | 0.077 |
| PDF |   enrich: d3 quality check | 1 | 0.087 | 0.087 | 0.087 |
| PDF | workflow started -> finalize Activity closed | 1 | 13.779 | 13.779 | 13.779 |
| PDF |   of which work | 1 | 13.713 | 13.713 | 13.713 |
| PDF |   of which queue | 1 | 0.016 | 0.016 | 0.016 |
| PDF |   of which workflow task | 1 | 0.049 | 0.049 | 0.049 |
| PDF |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| PDF | finalize Activity closed -> canonical accepted | 1 | 0.008 | 0.008 | 0.008 |
| PDF | canonical accepted -> taken (retrieval) | 1 | 0.758 | 0.758 | 0.758 |
| PDF | taken -> served (retrieval) | 1 | 0.031 | 0.031 | 0.031 |
| PDF | finalize -> canonical accepted | 1 | 14.442 | 14.442 | 14.442 |
| PDF | finalize -> served (retrieval) | 1 | 15.232 | 15.232 | 15.232 |

## Files

| File | What it is |
|---|---|
| [`export.py`](export.py) | The read-only export, described above |
| [`profile.py`](profile.py) | The tables, with `--selftest`. Standard library only |
| [`proxy.py`](proxy.py) | The timing reverse proxy of run 2, for a machine of one's own only: `python proxy.py LOGDIR NAME=PORT=UPSTREAM ...`. Point each worker's model base URL at its listener, and put its `proxy-*.jsonl` files in the export folder; `profile.py` then adds the model-call table |
| `data/<run>/` | Each run's `profile.md`, `stages.csv`, `documents.csv`, `activities.csv` and, for run 2, `model_calls.csv`. These are summaries only |

The raw exports are kept outside the repo: the workflow histories, the database tables, the pod logs and the proxy logs, from 0.5 to 64 MB a run. Runs 1 and 2 were exported by the earlier scripts this tool replaces. They took the same histories, tables and logs; run 1's script read the database through `kubectl exec` in its pod, which `export.py` does not do. `profile.py` made every table above from those exports. Its numbers equal the runs' own analyses: for example, 23.1, 54.7 and 79.4 s from finalize to accepted for run 1's three papers, and 45.4 to 100.1 s for run 2's PDFs.
