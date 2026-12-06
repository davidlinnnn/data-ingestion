# #374 Markdown `main` at 20 MB, end to end

> The limit is 5 MB since the user's ruling of 2026-12-06: [#402](../402/README.md) has the 5 MB run. This page is the record of the 20 MB one.

What #374 changed:

- **The limit.** The draft profile `markdown@1` (`tests/profiles/markdown-dev.yaml`) takes a `main`
  file of at most 20 MB, counted as the platform API counts its 50 MB: 20 × 2²⁰ = 20,971,520
  bytes (`paper-pdf`'s 100 MB is 2²⁰-based too; the old Markdown 1,000,000 was decimal). Images
  stay at 100 and 20 million pixels. Test:
  `test_the_draft_profile_takes_a_main_file_of_20_mib_and_not_one_byte_more`.
- **Summary chunks in child workflows.** A plan of more than `CHUNKS_PER_CHILD` (1,000,
  `stages/summary.py`, carried in the plan as `chunks_per_child`) chunks runs them in
  `summary_chunks` child workflows of 1,000 chunks each, one child after another, so a document
  keeps 4 chunk Activities at once. The parent keeps the budget's timer and cancels the running
  child when it runs out; a chunk's ProcessingFailure fails the document as it does inline. A plan
  of exactly 1,000 chunks runs inline as before; 1,001 runs two children (1,000 and 1). Tests in
  `tests/test_markdown_workflow.py` (the child size set to 2, 4 or 5 on five chunks).
- **No memory mechanism.** The orchestration worker keeps 4 slots; its pod is sized for four
  documents at the limit at once: 7 GiB (below).

No DEV model was called: the stand-in VLM and summary service (`tests/vlm.py`, `tests/summary.py`)
answered at once, except in the budget cases. Laptop (Apple silicon, 48 GiB), Temporal dev server,
the S3 stand-in: event counts and bytes carry to PROD; memory is the macOS RSS of each worker
process, not a Linux container's accounting; seconds do not carry.

## Temporal's limits (official documentation, read 2026-12-05)

| Limit | Self-hosted default | Source |
|---|---|---|
| Event History | warns after 10,240 events or 10 MB; terminates the execution at 51,200 events or 50 MB | [self-hosted defaults](https://docs.temporal.io/self-hosted-guide/defaults), [workflow execution limits](https://docs.temporal.io/workflow-execution/limits) |
| One payload (an argument or result) | warns at 512 KB, errors at 2 MB | [self-hosted defaults](https://docs.temporal.io/self-hosted-guide/defaults) |
| Pending Activities or child workflows of one execution | 2,000 each; 500 or fewer recommended | [self-hosted defaults](https://docs.temporal.io/self-hosted-guide/defaults) |
| Children of one parent | "a single Parent should not spawn more than 1,000 Child Workflow Executions" | [child workflows](https://docs.temporal.io/child-workflows) |
| A long or large history | Continue-As-New checkpoints the workflow; it suits a workflow "calling many Activities" | [continue-as-new](https://docs.temporal.io/workflow-execution/continue-as-new) |
| Versioning of a child | a Pinned parent's child on a task queue of the same version inherits that version | [worker versioning](https://docs.temporal.io/worker-versioning) |

**Why child workflows, not Continue-As-New.** The child-workflows page gives the pattern for
partitioning many Activities: "a Parent Workflow Execution can spawn 1,000 Child Workflow
Executions that each spawn 1,000 Activity Executions". The summary runs inside the document's workflow,
beside Picture OCR and Interpretation (`asyncio.gather`), and the attempt's run id keys its
receipts, outcomes and `support_ref`: a new run would split one attempt. Children of 1,000 chunks
keep each history below the warning and a 20 MB document at 3 to 5 children, far below 1,000.

## One document at the limit (`single`, [run.py](run.py), run 370830)

A self-made English file of exactly 20,971,520 bytes (#372's generator, padded): 15,055 sections,
2,510 chunks.

| | Chunks inline (before, [evidence](evidence-single-inline.json)) | Children of 1,000 ([evidence](evidence-single.json)) |
|---|---|---|
| Outcome | complete | complete |
| Document seconds | 162.9 | 168.8 |
| prepare / parse / inventory / finalize s | 0.1 / 8.7 / 0.7 / 3.7 | 0.2 / 8.5 / 0.7 / 4.0 |
| Summary: sections / chunks / overview s | 10.0 / 126.4 / 12.9 | 10.4 / 131.2 / 13.3 |
| Summary requests | 5,991 | 5,991 |
| Summary budget s (overview share) | 7,661 (1,632) | 7,661 (1,632) |
| Workflow history: events / bytes | **12,655** / 3.85 MB | 127 / 34 KB |
| Children: events / bytes | — | 4,910 / 1.54 MB, 5,120 / 1.56 MB, 2,510 / 0.79 MB |
| Largest event | 1,493 B (an Activity's schedule) | 2,173 B (a child's start: it carries the plan's runtime) |
| Peak RSS MiB: orchestration / summary / inference / vlm | 1,489 / 996 / 185 / 185 | 1,492 / 998 / 185 / 185 |

Against the limits: the inline history passed the 10,240 warning, about 5 events and 1.5 KB a
chunk; #371's worst 20 MB shape plans 3,995 chunks, about 20,000 events inline. With children the
largest child measured in any run is **5,810 events and 1.65 MB**: headroom 4,430 events (43 %)
to the warning and 45,390 to the limit, 8.35 MB to the size warning. A chunk costs at most about
6 events (its Activity's scheduled, started and completed, and a workflow task's three when
nothing else completes with it), so a 1,000-chunk child stays near 6,000 events whatever the
document; a larger document adds children, not events per child. The
workflow's own history stays near 130 events (about 6 per child more). The largest payload is
2,173 bytes, against the 512 KB warning.

## The same in Chinese (`zh-single`, `zh-burst`, run d43459)

#372's Chinese generator at the limit, the larger shape in #372 (its stand-in's map sentence is
a paragraph cut at 300 characters, so the overview and the content object grow): 15,282
sections, 2,548 chunks, 10,332 summary requests ([single](evidence-zh-single.json),
[burst](evidence-zh-burst.json)).

| | `zh-single` | `zh-burst` (four at once) |
|---|---|---|
| Outcome, seconds | complete, 220.6 | 4 × complete, 644 to 658 |
| parse / finalize s | 9.2 / 4.7 | 34.0 to 34.4 / 6.3 to 9.2 |
| Most at once: parse / finalize | — | 4 / 2 |
| Workflow history; largest child (events / bytes) | 127; 4,901 / 1.54 MB | 130; 5,675 / 1.64 MB |
| Peak RSS MiB: orchestration / summary | 1,624 / 1,129 | **5,189** / 2,919 |
| Content object | 154,709,402 bytes (148 MB) | |

## Read back

Each content object accepted in a fresh admission database (PostgreSQL 17.10 in a test
container) and served by the real `api` over the S3 stand-in; each reader is a process of its
own. All digests match.

| Reader | English, 88 MB: s / peak RSS MiB | Chinese, 148 MB: s / peak RSS MiB |
|---|---|---|
| Platform API, a streamed `GET /read/v1/documents/{uid}/revisions/{crv}` | 0.35 / 159 | 0.50 / 160 |
| SDK `ProjectionClient.content()` (reads the whole body into memory) | 0.40 / 364 | 0.60 / 502 |

An artifact read parses the whole content object for its manifest (`kp_admission/content.py`
`read_artifact`). [`artifact_parse.py`](artifact_parse.py) ran that parse (`content._manifest`)
on each object: 0.37 s and about 350 MiB on top of the body for the English one
([evidence](evidence-artifact-parse.json)), 0.43 s and about 420 MiB for the Chinese one
([evidence](evidence-artifact-parse-zh.json)). The `api` pod pays that for every concurrent
artifact read of such a document.

## Four documents at once (`burst`)

Four English files at the limit (four seeds) started together on one set of workers
([evidence](evidence-burst.json)).

| | |
|---|---|
| Outcomes | 4 × complete, 540 to 558 s each (the summary worker's 5 slots are shared) |
| Most at once: prepare / parse / inventory / finalize | 4 / 4 / 4 / 2 |
| parse seconds, four at once | 34.2 to 34.4 (8.5 alone) |
| Peak RSS MiB: orchestration / summary / inference / vlm | **4,690** / 3,301 / 185 / 184 |
| Children per document; largest child | 3; 5,810 events, 1.65 MB |

## Pod memory

**Orchestration pod: 7 GiB.** The worst shape is the Chinese one: one document peaks at 1,624
MiB, about 1.42 GiB above the idle worker (about 170 MiB); four parses at once peaked at 5,189
MiB. Parse or finalize, whichever is larger, can run four at once (the 4 slots), so the pod needs
about 0.17 + 4 × 1.42 = 5.9 GiB; 7 GiB leaves about 18 % for what a Linux container counts that
macOS RSS does not. It assumes at most four documents at the limit in parse or finalize on one
pod at once, which the 4 slots guarantee. Not measured: four finalizes at once (the bursts had
at most 2).

**Summary pod: about 5.5 GiB.** One Chinese plan in `summary_sections` peaks at 1,129 MiB (0.94
GiB above idle); with the worker's 5 slots the worst case is 0.17 + 5 × 0.94 = 4.9 GiB. The
bursts peaked at 3,301 (English) and 2,919 MiB (Chinese), their four `summary_sections` not all at
once.

## The budget follows the plan (`budget`, `budget-fixed`)

No earlier run passed 900 s: the stand-in answered at once. Here the stand-in answers every
summary request after 0.6 s (the DEV model's median 2.4 s, #353, divided by 4), and the profile's
`summary_budget_s` and `summary_s_per_request` are divided by 4 too (900 → 225 s, 2.4 → 0.6 s).
The file is 12 × 2²⁰ bytes of #372's English generator: 9,036 sections, 1,506 chunks, two
children. Its chunks need at least ceil(1,506 / 4) × 2 × 0.6 = 452 s (map and verify, no repair),
twice the fixed 225 s. The control sets `summary_s_per_request` to 0, so its budget is
`summary_budget_s` whatever the plan, as before #372
([evidence](evidence-budget.json), [control](evidence-budget-fixed.json)).

| | `budget` | `budget-fixed` (control) |
|---|---|---|
| Budget s (overview share) | 1,168 (263) | 225 (0) |
| Chunk Activities run / seconds | 1,506 / 530.3 | 624 / 218.0, then cancelled with their child |
| Overview seconds | 104.2 | 0.1 (told the chunks are incomplete) |
| Summary requests | 3,630 | 1,256 |
| Outcome | **complete** after 649.5 s | **failed** `ENRICHMENT_INCOMPLETE` (retryable) after 231.1 s |
| Histories: workflow; children (events / bytes) | 118; 5,705 / 1.64 MB, 2,948 / 0.84 MB | 126; 3,584 / 1.03 MB (cancelled) |

The document completes only because its budget follows the plan: its chunks ran 530 s, past
the fixed 225 s and within the planned 1,168 s. A real model at 2.4 s scales every second here by
4 (2,121 s of chunks, 4,673 s of budget).

## What else assumes a document finishes within 25 minutes

Nothing in the canonicalization or admission code sets a workflow timeout (no
`execution_timeout` or `run_timeout`). These do assume a shorter document, and #374 changes none
of them (the main line decides):

| Where | What | At 20 MB |
|---|---|---|
| `kp_admission/status.py` 262–272; admission spec §7.3 (lines 1361–1365: "1800 seconds for both: the PROD burst may wait 25 minutes, and `enrich` reports nothing between its start and its end"); the submission guide's example `update_interval_s: 1800` (line 1041) | `progress_stalled` once a running attempt has no report for `update_interval_s` | The workflow reports nothing between enrich `running` and `succeeded`; a 20 MB summary takes about 55 to 99 minutes with a real model (#372), so the document shows `progress_stalled` after 30 minutes |
| `kp_admission/scan.py` 47 and 281–300 | `kp_admission_requests_overdue` (dispatched more than 1 hour ago, not ended) and `kp_admission_documents_without_current` (created more than 1 hour ago) | A 20 MB document counts in both while it runs normally; an alert on either fires |
| Markdown design E2 and §10 | Canonical within 25 minutes of upload, the burst target | Not met by a 20 MB document, by the user's ruling (its summary budget grows with size) |
| Submission guide line 556 | A document may take about 25 minutes at the peak, so a Source's polling must allow for it | A 20 MB document takes 1 to 2 hours; the advice to Sources understates it |
| `kp_admission/content.py` 113–115, admission spec §5.9 | Every artifact read parses the whole content object | 88 to 148 MB, 0.37 to 0.43 s and about 350 to 420 MiB on the `api` pod per concurrent read (above) |

Not affected: the reconciler (`kp_admission/reconciler.py`) settles a request from its
workflow's state and leaves a running workflow alone; the scan skips a Document with an active
request; `enrichment_stage_budget_s.hard` (240 s) stops only the VLM's sends
(`stages/enrich_vlm.py` 126), not the summary, so the 530 s of chunks in `budget` completed; the
capacity document's 25 minutes (line 163) is the parse of an initial batch of papers.

## Checks

`run.py` checks each criterion as a range with a lower bound (`check()`): every history below
both warnings, 1 to 5 children at 20 MB, the orchestration peak within 7 GiB, the read-back
digests, four parses at once in the burst, and the budget cases' outcome and seconds. The
inline evidence is the negative control:

```sh
.venv/bin/python docs/validation/374/run.py --check docs/validation/374/evidence-single.json docs/validation/374/evidence-burst.json
# all criteria hold
.venv/bin/python docs/validation/374/run.py --check docs/validation/374/evidence-single-inline.json
# single: history 0 events 12655 not in [1, 10239]
# single: children 0 not in [1, 5]
```

## Rerun

```sh
scripts/heavy-lock 374-validation -- .venv/bin/python docs/validation/374/run.py OUT single burst zh-single zh-burst budget budget-fixed
.venv/bin/python docs/validation/374/artifact_parse.py PART_FILE CONTENT_SHA256
```

OUT is outside the repository. Ports 9374, 7374, 7375, 8374, 8375 and 8376 must be free and Docker
must run. `single` took about 4 minutes, `burst` about 10, `budget` 11 and `budget-fixed` 4.
Runs: `single` 370830 (inline 0fc965), `burst`, `budget` and `budget-fixed` b34bd0, `zh-single` and `zh-burst` d43459. The machine must not sleep during a
run: a container whose clock drifted refuses every S3 call (`RequestTimeTooSkewed`), which ended
the first burst run.
