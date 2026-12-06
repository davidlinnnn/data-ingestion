# #396 Large documents, part two: overview progress, the budget as a bound, seconds per request

> The Markdown `main` limit is 5 MB since the user's ruling of 2026-12-06: [#402](../402/README.md) recomputes these tables at 5 × 2²⁰ bytes. The 20 MB shapes here were built at 20 × 10⁶ bytes, about 5 % below the 20 × 2²⁰ limit of the time.

No model was called. The evidence is the DEV fake of the summary model (`tests/summary.py`), the
shapes of #371's generator, and #375's stored ledger and results (the DEV model's latency).

## The selection rule for the seconds per request (written before any number was computed)

This section was committed on its own, before the script that computes the latencies ran.

- **What the budget has to cover.** Every request `planned()` counts (an upper bound: every
  sentence repaired and its rewrite verified), in the order the bound counts them: the chunk
  Activities' rounds (requests that run one after another; within a round several run at once)
  and the overview's requests, `summary_concurrency_per_document` at once. A run that is slow
  but normal must finish inside it, because the budget cancels the chunks and fails the request
  `ENRICHMENT_INCOMPLETE` when it runs out.
- **The statistic per step: the p90** of #375's per-send latency. A round lasts as long as the
  slowest of the requests it has at once (up to four for one chunk), and the expected slowest of
  a few draws sits in the upper quarter of the distribution, so the mean would undercount every
  round that has more than one request. The p90 covers that. No margin is added on top: the
  number of rounds is already an upper bound.
- **Which rows.** #375's summary runs of items 3 to 6 (the production pipeline; items 1 and 2
  re-judged planted sentences, and `plant` rows are not summary requests). Steps after #394:
  map; verify of one section or one sentence (the verify of a chunk with two or more sections
  no longer exists after #394, so those rows are left out); repair; overview reduce; overview
  verify; overview repair. The mean and the median are shown beside the p90.
- **Weights.** Each step's share of the planned requests after #394, with every sentence
  repaired: for the chunk Activities a map, a verify per section with a target, a repair and a
  verify per sentence; for the overview the reduces, the verifies and the repairs that
  `planned()` counts. Computed per 20 MB shape, for the chunks and for the overview apart.
- **One value or two.** One `summary_s_per_request` if one value at or above every shape's
  weighted figure for the chunks and for the overview puts no 20 MB shape's budget more than
  25 % above the budget with each part's own figure; otherwise a value for the chunks and one
  for the overview (the largest weighted figure of each over the ten shapes).
- **The check.** #375's 277 KB document (145 s) and its six papers: each real elapsed time at
  or below the new formula's budget, shown with and without the 900 s floor, so that the check
  can fail.
- **Its limit.** One environment: the DEV model as #375 called it, one document at a time. The
  company's model will differ, so the value stays a profile runtime value an operator changes
  without a code change.

## The overview reports while it runs

**Design.** The `summary_overview` Activity counts the requests it has answered. At the first
answer 600 seconds (`REPORT_EVERY_S`, recorded on the plan as `report_every_s`) or more after the
workflow's last report (the workflow passes the seconds since it in `OverviewInput.since_s`, so
the gap where the overview begins stays 600 s plus the wait for a worker and for an answer) or
after the Activity last told, it signals its own workflow run
`summary_overview_progress(done)` through the worker's client (`activity.client()`, with the
Activity's `workflow_id` and `workflow_run_id`). The workflow's handler hands the count to the
same `ChunkProgress` that reports the chunks (#389), which now counts in `requests` once the
chunks end: it sends `enrich` `running` with `progress {done, total, unit: "requests"}` (the
requests answered; total is the plan's `overview_requests`, an upper bound) when the count is
above the last one sent, and stops when the overview Activity ends. The document's workflow
stays the only reporter (`seq` in one place).

- **Work, not a timer.** A signal follows an answered request only; an overview that stops
  answering signals nothing and the stall judgment shows
  (`test_overview_requests_that_stop_completing_send_no_report_and_the_stall_shows`).
- **Bounded.** At most one signal per 600 seconds of an attempt after the first, which comes
  600 seconds after the workflow's last report: at most one report per 600 seconds of overview
  plus one, and one more for each retried attempt. A summary shorter than 600 seconds sends none: its report sequence is
  unchanged (`test_a_summary_shorter_than_report_every_s_keeps_its_report_sequence`, an overview
  that sends requests, no signal in the history; the stage test
  `test_an_overview_shorter_than_report_every_s_or_planned_without_it_tells_nothing`).
- **Retries.** A retried overview reuses its answers (`_earlier`) and counts from 0 again; the
  workflow reports only a count above the last one sent, so progress never moves back. Intake
  compares only `seq` (`reports.py`), so a lower `done` would not be refused anyway. A signal from
  an attempt that timed out arrives after the workflow stopped counting and reports nothing; a
  late chunk signal from a cancelled `summary_chunks` child is ignored once the overview counts.
- **A slow server.** The signal has a 10 s RPC timeout and its failure is only logged, so an
  unreachable server delays the overview's next request by at most 10 s per signal.
- **A failed signal.** The Activity has already moved its clock, so the next report comes 600 s
  later; the spec states the limit (§7.3) instead of retrying the signal.
- **Gap figures.** One overview request's gap is at most 366 s (3 attempts of the 120 s deadline
  plus 2 s and 4 s backoff), so 966 s plus the wait for a worker between reports; across a
  retried overview about 1,630 s plus the wait (up to 600 s the failed attempt ran, the 60 s
  heartbeat timeout, the backoff, then 600 s plus 366 s). Computed from the profile, not measured.
- **Replay.** A history recorded before this change has no such signal, and the workflow issues
  no new command without one, so it replays as before. A plan from before #389 has
  `report_every_s` 0, and its overview signals nothing.
- **Deployment.** No new rule. An orchestration worker of an older build has no handler for the
  signal: the Python SDK buffers a signal without a handler (`temporalio` 1.34.0,
  `worker/_workflow_instance.py`, `_apply_signal_workflow`), and a workflow of an older build
  that receives it finishes normally with no workflow task failure (checked on the Temporal dev
  server with a workflow without the handler, signalled `summary_overview_progress`).

**Alternatives weighed.** Splitting the overview into several Activities (one per reduce level)
would report from the workflow alone, but needs the overview's intermediate statements stored
between Activities and a change to the method package's `overview()`, whose code #352 is
validating; the Activity's reuse of answered requests would still be needed within each. The
workflow cannot read an Activity's heartbeat details (they reach only a describe call or the
next attempt), so heartbeats cannot carry progress to it. A signal from the Activity is the
least new code: one port, one handler, the existing `ChunkProgress`.

Temporal documentation read:
[Python message passing](https://docs.temporal.io/develop/python/message-passing) (a Signal from
a Client adds one `WorkflowExecutionSignaled` event; the handler mutates state and returns
nothing; signals reach only open executions),
[Sending messages](https://docs.temporal.io/sending-messages) ("You can send Signals from any
Temporal Client"; use Signals for asynchronous requests),
[`temporalio.activity.client()`](https://python.temporal.io/temporalio.activity.html) (a Client
for use in the current async Activity),
[Workflow Execution limits](https://docs.temporal.io/workflow-execution/limits) (warning at
10,240 events, limit 51,200). No page read names an Activity signalling its own workflow; it is
a Client call like any other.

**History.** Each overview report adds 10 events to the document's workflow, measured in the
test's history: the signal, the workflow task it wakes (3), the `report` Activity (3), the
workflow task its end wakes (3). At 20 MB the summary runs at most its budget (below), at most
39,907 s for the zh 1,200 shape: at most 66 reports of chunks and overview plus the one as the
chunks end, so at most 670 events from reports (a chunk report from a child is about 9, #389),
plus one report for each retried overview (at most 2) and 4 events for each signal the workflow
drops. Below Temporal's
10,240 warning.

**Logs and metrics.** The workflow's progress log line names the unit (`stage enrich: 12 of 120
summary requests done`); a signal that fails is a warning with the exception type only
(`summary progress signal failed: RPCError`). No new metric: the reports are what the stall
judgment and the overdue gauges read, and Temporal's SDK metrics cover the workflow tasks.

## The chunk rounds as a bound

`summary.rounds()` = `chunk_requests / r + CHUNK_ROUNDS × (chunks × (1/n − 1/r) + 1)`, n =
`summary_concurrency_per_document` (4), r = `summary_requests_per_worker` (16), from the plan's
sums alone (no change to the method package). Why it bounds: with every request one time unit,
a round in which all r slots are busy ends r planned requests. In any other round no request
waits, so every running chunk ends at least one request and moves one step along its at most
CHUNK_ROUNDS (4) steps (map, verifies, repairs, re-verifies). Rounds with n chunks running are at
most CHUNK_ROUNDS × chunks / n, and each ends at least n requests, which the full rounds no longer
need; rounds with fewer than n running come only after the last chunk started, at most
CHUNK_ROUNDS of them. The sum is the formula.

What it assumes: every request takes the same time (the seconds below stand for a round); the
document's n chunks have one worker's r requests in flight to themselves (a worker that runs
chunks of other documents at the same time, up to `SUMMARY_SLOTS` 5 Activities, gives each chunk
fewer); a request is sent once (resends of a retry chain are not counted); and `planned()` counts
every request sent (every sentence repaired and its rewrite verified).

The overview's least share is `ceil(overview_requests / n) + 2 × CHUNK_ROUNDS` request times.
The second term (new) is for its two last reduces with their checks, which run with fewer than n
requests in flight: at 1 MB, three shapes measured one round past `ceil(overview_requests / n)`
alone. This term is measured, not proven: the overview's depth (its reduce levels) is known only
inside the method package.

Measured with `rounds.py` (#394's method on whole 20 MB documents, on a virtual clock, every
sentence repaired), against #394's rounds (the control) and the new ones:

| Shape | Chunks | Planned chunk / overview requests | Chunk rounds: measured | #394's budgeted | New budgeted | Overview rounds: measured | Overview share | Chunks sent: map / verify / repair | Overview sent: reduce / verify / repair |
|---|---|---|---|---|---|---|---|---|---|
| en 1200 | 2,676 | 50,829 / 6,626 | 3,680 | 3,345 | 5,188 | 884 | 1,665 | 2,676 / 32,102 / 16,051 | 109 / 2,278 / 1,139 |
| en 5000 | 3,995 | 39,950 / 6,595 | 3,996 | 3,996 | 5,497 | 869 | 1,657 | 3,995 / 19,975 / 15,980 | 107 / 2,238 / 1,119 |
| en 20000 | 2,997 | 21,978 / 3,429 | 3,000 | 3,000 | 3,625 | 480 | 866 | 2,997 / 10,989 / 7,992 | 55 / 1,238 / 619 |
| en 100000 | 2,691 | 16,146 / 5,943 | 2,692 | 2,692 | 3,031 | 1,381 | 1,494 | 2,691 / 8,073 / 5,382 | 212 / 3,534 / 1,767 |
| en none | 2,617 | 15,702 / 2,034 | 2,620 | 2,620 | 2,948 | 278 | 517 | 2,617 / 7,851 / 5,234 | 36 / 712 / 356 |
| en mixed | 3,136 | 31,776 / 4,824 | 3,136 | 3,136 | 4,342 | 651 | 1,214 | 3,136 / 17,184 / 11,456 | 78 / 1,678 / 839 |
| zh 1200 | 4,039 | 60,585 / 9,810 | 5,050 | 4,040 | 6,820 | 1,724 | 2,461 | 4,039 / 32,312 / 24,234 | 213 / 4,448 / 2,224 |
| zh 5000 | 3,934 | 39,340 / 6,489 | 3,936 | 3,936 | 5,413 | 1,095 | 1,631 | 3,934 / 19,670 / 15,736 | 136 / 2,824 / 1,412 |
| zh 20000 | 3,938 | 15,788 / 1,804 | 3,940 | 3,940 | 3,944 | 358 | 459 | 3,938 / 7,894 / 3,956 | 38 / 922 / 461 |
| zh 100000 | 3,866 | 23,196 / 2,941 | 3,868 | 3,868 | 4,353 | 722 | 744 | 3,866 / 11,598 / 7,732 | 107 / 1,848 / 924 |
| zh none | 3,612 | 21,672 / 2,778 | 3,612 | 3,612 | 4,068 | 487 | 703 | 3,612 / 10,836 / 7,224 | 63 / 1,252 / 626 |
| zh mixed | 3,909 | 24,546 / 3,410 | 3,912 | 3,912 | 4,470 | 594 | 861 | 3,909 / 12,797 / 7,840 | 70 / 1,530 / 765 |

The new rounds hold on every shape, mixed included; zh 20,000 is the tight one (3,940 against
3,944). #394's rounds fall short on en 1,200 (3,680 against 3,345) and zh 1,200 (5,050 against
4,040). The tests `test_the_chunk_rounds_bound_what_the_chunks_send_in_sequence` (four small
shapes, with the control) keep it.

## Seconds per request

The rule is the first section, committed before this one (commit `2bddaaf1`). Latency of #375's
summary runs (`latency.py`, `latency.json`; items 3, 3s, 4, 5 and 6; 80 verifies of a chunk with
two or more sections left out):

| Step | Sends | Mean s | Median s | p90 s |
|---|---|---|---|---|
| map | 138 | 4.05 | 4.06 | 5.73 |
| overview reduce | 29 | 4.46 | 4.04 | 7.59 |
| overview repair | 28 | 2.66 | 2.68 | 3.2 |
| overview section reduce | 1 | 4.73 | 4.73 | 4.73 |
| overview verify | 193 | 2.16 | 2.03 | 2.45 |
| repair | 60 | 3.09 | 2.95 | 3.67 |
| verify | 165 | 2.61 | 2.27 | 3.72 |

Weighted per shape by the requests the shape sent in `rounds.py` (the chunk Activities send
exactly what `planned()` counts; the overview sends at most that, a departure from the rule's
"planned" for the overview only: the chosen 4.3 s comes from the chunks' 4.21, the same either
way), and the rule's check of one value against each part's own figure:

| Shape | Chunks: weighted p90 s | Overview: weighted p90 s | Chunks: weighted mean s | Overview: weighted mean s | Measured rounds at the means s | Budget at 4.3 s | Budget at its own p90s | Above |
|---|---|---|---|---|---|---|---|---|
| en 1200 | 3.81 | 2.85 | 2.84 | 2.39 | 12,564 | 29,468 | 24,514 | +20.2% |
| en 5000 | 3.90 | 2.85 | 2.95 | 2.39 | 13,858 | 30,762 | 26,170 | +17.5% |
| en 20000 | 3.98 | 2.84 | 2.98 | 2.39 | 10,094 | 19,311 | 16,874 | +14.4% |
| en 100000 | 4.04 | 2.89 | 3.01 | 2.41 | 11,435 | 19,458 | 16,556 | +17.5% |
| en none | 4.04 | 2.86 | 3.01 | 2.40 | 8,557 | 14,900 | 13,385 | +11.3% |
| en mixed | 3.90 | 2.85 | 2.93 | 2.39 | 10,735 | 23,891 | 20,393 | +17.2% |
| zh 1200 | 3.83 | 2.85 | 2.90 | 2.39 | 18,769 | 39,908 | 33,166 | +20.3% |
| zh 5000 | 3.90 | 2.85 | 2.95 | 2.39 | 14,223 | 30,289 | 25,769 | +17.5% |
| zh 20000 | 4.21 | 2.83 | 3.09 | 2.38 | 13,032 | 18,933 | 17,903 | +5.8% |
| zh 100000 | 4.04 | 2.88 | 3.01 | 2.41 | 13,386 | 21,917 | 19,725 | +11.1% |
| zh none | 4.04 | 2.86 | 3.01 | 2.40 | 12,045 | 20,515 | 18,440 | +11.3% |
| zh mixed | 4.02 | 2.84 | 2.99 | 2.39 | 13,134 | 22,923 | 20,440 | +12.2% |

The largest figure is 4.21 s (chunks, zh 20,000); the overview's at most 2.89 s. One value
covers both within the rule's 25 % (at most +20.3 %, zh 1,200), so `summary_s_per_request` is
**4.3** (4.21 rounded up to a tenth) in `paper-pdf@1.yaml` and both draft profiles.

**One environment.** These are the DEV model's latencies as #375 called it, one document at a
time, with one verify per chunk (the per-section verify of #394 is stood in for by the verifies
of one section or one sentence). The company's model will differ: `summary_s_per_request` is a
profile runtime value, changed without a code change.

**How far the budget sits above a run.** "Measured rounds at the means" is the fake's measured
rounds at the mean latencies: the budget is 1.5 to 2.4 times it. The margin has three sources,
each conservative on purpose: the rounds are a proven bound, not the measured rounds (up to +41 %
on en 1,200); the p90, not the mean (about +35 %); and `planned()` assumes every sentence repaired
(#375 rewrote 7 to 11 % of them).

## Budgets and due times before and after (`budgets.py`)

Before: #394's rounds at 2.4 s. After: this branch at 4.3 s. Due offset: `due_at` minus the
summary's start (budget + overview share + 300 s of slack). Formula: the new budget without the
900 s floor. Elapsed: #375's real run.

#199's papers (every one keeps 900 s):

| Document | Chunks | Planned chunk / overview | Budget s (overview share): before | after | Due offset s: before | after | Formula s | Elapsed s |
|---|---|---|---|---|---|---|---|---|
| 1 | 9 | 142 / 22 | 900 (14) | 900 (60) | 1,214 | 1,260 | 145 | 37.2 |
| 2 | 4 | 74 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 102 | 26.0 |
| 3 | 8 | 133 / 22 | 900 (14) | 900 (60) | 1,214 | 1,260 | 139 | 33.2 |
| 4 | 11 | 134 / 22 | 900 (14) | 900 (60) | 1,214 | 1,260 | 149 | 49.1 |
| 5 | 8 | 150 / 22 | 900 (14) | 900 (60) | 1,214 | 1,260 | 144 | - |
| 6 | 13 | 158 / 25 | 900 (17) | 900 (64) | 1,217 | 1,264 | 166 | 51.3 |
| 7 | 6 | 81 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 110 | - |
| 8 | 4 | 81 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 103 | - |
| 9 | 8 | 151 / 22 | 900 (14) | 900 (60) | 1,214 | 1,260 | 144 | - |
| 10 | 10 | 150 / 25 | 900 (17) | 900 (64) | 1,217 | 1,264 | 154 | - |
| 11 | 7 | 109 / 19 | 900 (12) | 900 (56) | 1,212 | 1,256 | 125 | - |
| 12 | 8 | 123 / 22 | 900 (14) | 900 (60) | 1,214 | 1,260 | 136 | - |
| 13 | 11 | 171 / 28 | 900 (17) | 900 (64) | 1,217 | 1,264 | 163 | - |
| 14 | 6 | 99 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 115 | - |
| 15 | 8 | 134 / 19 | 900 (12) | 900 (56) | 1,212 | 1,256 | 135 | - |
| 16 | 9 | 107 / 19 | 900 (12) | 900 (56) | 1,212 | 1,256 | 131 | - |
| 17 | 7 | 102 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 119 | - |
| 18 | 6 | 94 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 113 | - |
| 19 | 13 | 220 / 34 | 900 (22) | 900 (73) | 1,222 | 1,273 | 191 | - |
| 20 | 17 | 226 / 102 | 900 (62) | 900 (146) | 1,262 | 1,346 | 279 | 77.0 |
| w2 | 4 | 82 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 104 | - |

#351's Markdown corpus and #375's 277 KB document (every one keeps 900 s):

| Document | Chunks | Planned chunk / overview | Budget s (overview share): before | after | Due offset s: before | after | Formula s | Elapsed s |
|---|---|---|---|---|---|---|---|---|
| m1-sop | 1 | 0 / 0 | 900 (0) | 900 (34) | 1,200 | 1,234 | 55 | - |
| runbook-en | 1 | 0 / 0 | 900 (0) | 900 (34) | 1,200 | 1,234 | 55 | - |
| deploy-zh | 1 | 0 / 0 | 900 (0) | 900 (34) | 1,200 | 1,234 | 55 | - |
| s01-etch-daily-check | 1 | 10 / 10 | 900 (7) | 900 (47) | 1,207 | 1,247 | 70 | - |
| s02-cvd-recipe-change | 1 | 13 / 13 | 900 (10) | 900 (52) | 1,210 | 1,252 | 76 | - |
| s03-wafer-defect-review | 1 | 4 / 4 | 900 (2) | 900 (39) | 1,202 | 1,239 | 60 | - |
| s04-litho-cd-spc | 1 | 4 / 4 | 900 (2) | 900 (39) | 1,202 | 1,239 | 60 | - |
| s05-tool-alarm-runbook | 1 | 7 / 7 | 900 (5) | 900 (43) | 1,205 | 1,243 | 65 | - |
| s06-lot-hold-release | 1 | 7 / 7 | 900 (5) | 900 (43) | 1,205 | 1,243 | 65 | - |
| s07-fab-it-oncall | 1 | 4 / 4 | 900 (2) | 900 (39) | 1,202 | 1,239 | 60 | - |
| p01-ds-workflow-instance | 1 | 12 / 13 | 900 (10) | 900 (52) | 1,210 | 1,252 | 75 | - |
| p02-ds-monitor | 1 | 9 / 10 | 900 (7) | 900 (47) | 1,207 | 1,247 | 70 | - |
| p03-apisix-dashboard | 1 | 13 / 13 | 900 (10) | 900 (52) | 1,210 | 1,252 | 76 | - |
| p04-apisix-zipkin | 1 | 12 / 13 | 900 (10) | 900 (52) | 1,210 | 1,252 | 75 | - |
| p05-argocd-getting-started | 2 | 30 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 83 | - |
| p06-argocd-sync-waves | 2 | 30 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 83 | - |
| p07-harbor-gc | 1 | 13 / 13 | 900 (10) | 900 (52) | 1,210 | 1,252 | 76 | - |
| p08-harbor-log-rotation | 1 | 13 / 13 | 900 (10) | 900 (52) | 1,210 | 1,252 | 76 | - |
| p09-k8s-logging-zh | 3 | 48 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 91 | - |
| p10-k8s-dashboard-zh | 3 | 33 / 16 | 900 (10) | 900 (52) | 1,210 | 1,252 | 87 | - |
| 277 KB manual | 33 | 544 / 154 | 900 (94) | 900 (202) | 1,294 | 1,402 | 472 | 144.9 |

**The real-run check.** Each of #375's seven runs is inside its new budget, and inside the formula
without the floor too: the 277 KB manual 145 s against 472 s, the six papers 26 to 77 s against
102 to 279 s. #375 ran them one document at a time with one verify per chunk.

The ten 20 MB shapes:

| Document | Chunks | Planned chunk / overview | Budget s (overview share): before | after | Due offset s: before | after | Formula s | Elapsed s |
|---|---|---|---|---|---|---|---|---|
| en 1200 | 2,676 | 50,829 / 6,626 | 12,005 (3,977) | 29,467 (7,160) | 16,282 | 36,927 | 29,467 | - |
| en 5000 | 3,995 | 39,950 / 6,595 | 13,548 (3,958) | 30,763 (7,125) | 17,806 | 38,188 | 30,763 | - |
| en 20000 | 2,997 | 21,978 / 3,429 | 9,259 (2,059) | 19,313 (3,724) | 11,618 | 23,337 | 19,313 | - |
| en 100000 | 2,691 | 16,146 / 5,943 | 10,027 (3,566) | 19,459 (6,424) | 13,894 | 26,183 | 19,459 | - |
| en no headings | 2,617 | 15,702 / 2,034 | 7,510 (1,222) | 14,900 (2,223) | 9,031 | 17,423 | 14,900 | - |
| zh 1200 | 4,039 | 60,585 / 9,810 | 15,583 (5,887) | 39,907 (10,582) | 21,770 | 50,790 | 39,907 | - |
| zh 5000 | 3,934 | 39,340 / 6,489 | 13,342 (3,895) | 30,290 (7,013) | 17,537 | 37,604 | 30,290 | - |
| zh 20000 | 3,938 | 15,788 / 1,804 | 10,538 (1,082) | 18,934 (1,974) | 11,921 | 21,208 | 18,934 | - |
| zh 100000 | 3,866 | 23,196 / 2,941 | 11,050 (1,766) | 21,918 (3,199) | 13,116 | 25,417 | 21,918 | - |
| zh no headings | 3,612 | 21,672 / 2,778 | 10,337 (1,668) | 20,513 (3,023) | 12,305 | 23,836 | 20,513 | - |

The 25-minute Canonical target of the burst specification is for ordinary documents; a 20 MB
one's budget is 4.1 to 11.1 hours and its `due_at` 4.8 to 14.1 hours after its summary started.

## `SENTENCE_SIZE` (403 since #394)

What 403 adds against 255 (`budgets.py 255`), at the new formula:

| 20 MB shape | Planned overview requests: 255 → 403 | Budget s: 255 → 403 | Due offset s: 255 → 403 |
|---|---|---|---|
| en 1200 | 4,146 → 6,626 | 26,801 → 29,467 | 31,595 → 36,927 |
| en 5000 | 4,084 → 6,595 | 28,062 → 30,763 | 32,787 → 38,188 |
| en 20000 | 2,170 → 3,429 | 17,958 → 19,313 | 20,628 → 23,337 |
| en 100000 | 5,575 → 5,943 | 19,064 → 19,459 | 25,392 → 26,183 |
| en no headings | 1,290 → 2,034 | 14,100 → 14,900 | 15,824 → 17,423 |
| zh 1200 | 6,077 → 9,810 | 35,896 → 39,907 | 42,766 → 50,790 |
| zh 5000 | 4,031 → 6,489 | 27,646 → 30,290 | 32,315 → 37,604 |
| zh 20000 | 1,331 → 1,804 | 18,427 → 18,934 | 20,193 → 21,208 |
| zh 100000 | 2,869 → 2,941 | 21,841 → 21,918 | 25,263 → 25,417 |
| zh no headings | 1,755 → 2,778 | 19,412 → 20,513 | 21,634 → 23,836 |

Left at 403. At 255 a Chinese overview sent more than planned (#394), so 255 is not an upper bound
for both scripts; a size per script would be a change to the method package, whose code #352 is
validating, and the cost is at most 10 % of an English budget.

## Rerun

```sh
PYTHONPATH=. uv run --frozen python docs/validation/396/rounds.py 20 > ROUNDS   # about 10 minutes
uv run --frozen python docs/validation/396/latency.py DATA ROUNDS               # #375's DATA
PYTHONPATH=. uv run --frozen python docs/validation/396/budgets.py
PYTHONPATH=. uv run --frozen python docs/validation/396/budgets.py 255
```
