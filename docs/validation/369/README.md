# #369 The request cap without a listing before each send

Before #369, `Sends.send` (`src/kp_canonicalization/stages/enrich_vlm.py`) listed every receipt of
the attempt before each send, to hold `request_cap` across Activities that send at once
([#353](../353/README.md#summary-throughput-where-the-time-goes)). Now each send first claims a
write-once cap entry `requests/{request_id}/attempts/{run_id}/request-cap/{service}/{k}`, with
`k` from 1 up to the limit. An Activity finds the claimed entries once, when it starts, with
`head()` probes (a binary search). The limit stays an input to `Sends.start`. The summary's chunk
and overview Activities list only their own receipt directory, once.

[`run.py`](run.py) reruns #353's `summary-path` case and #350's 20 x 1 MB burst on this code, on
ports of its own. Both use the stand-in summary service; no DEV model call. One laptop (Apple
silicon) and the S3 stand-in: the calls per request carry to PROD, the seconds do not.

## One 1 MB file (845 summary requests, 119 chunks)

| | #353 (before) | #369 |
|---|---|---|
| Receipt listings | 965 (one per send, plus one per Activity) | 120 (one per Activity, its own directory) |
| ms per listing | 286 | 4.3 |
| Summary seconds | 82.1 | 15.5 |
| Outcome | complete | complete |

Per request now (`evidence-summary-path.json`, `ops`):

- Cap entry claims: 3.0 `put_if_absent` per send, 14.6 ms each. The four chunk Activities of a
  document claim at once, so a claim often finds its entry taken and tries the next. The number
  is bounded by the chunk Activities running at once (`summary_concurrency_per_document`, 4), not
  by the requests sent. `timed.py` counts these under `put_if_absent other` (4 of the 2,560 calls
  are not claims).
- Cap probes: about 17 `head` per Activity start (`head other`, 2,061 in all).
- The receipt's two writes and the response body: as in #353.

A trial that probed forward after a lost claim, instead of trying the next entry, read 13.2 s
with 2.5 claims and 4.6 probes per send, against 13.1 s for trying the next entry in a run of the
same day (a7a132): no faster, so it was dropped. The 15.5 s above comes from a run in which every
store call was slower (the receipt's `put` 14.3 ms against 12.0 ms in a7a132).

## 20 x 1 MB at once

`evidence-burst.json`: #350's 20 self-made files of just under 1 MB, started at once, stand-ins
answering at once, waited for to the end.

| Summary workers | Outcomes | Summary seconds per document | Whole burst | Summary requests |
|---|---|---|---|---|
| 1 | 20 complete | 204 to 221 (median 216) | 231.5 s | 16,887 |

One summary worker finished all 20 inside `summary_budget_s` (900 s), so 2 and 4 were not run.
Before the fix, #350 had all 20 end `ENRICHMENT_INCOMPLETE`, with one or four workers. With a real
model the latency per request (2.4 s in #353) dominates instead; #353's sizing section has that
computation.

## Rerun

```sh
scripts/heavy-lock 369-summary -- .venv/bin/python docs/validation/369/run.py OUT summary-path burst
```

OUT is outside the repo. The ports 9369, 7369, 7370, 8369 and 8370 must be free; Docker must run.
The runs here: `summary-path` and `burst` 9e5687; the probing trial 585ce0 and the earlier walking run a7a132 (evidence not kept).
