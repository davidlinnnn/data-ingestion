# #396 Large documents, part two: overview progress, the budget as a bound, seconds per request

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
