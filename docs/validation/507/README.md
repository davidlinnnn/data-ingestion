# #507: two images on one database after migration 0007

The ticket asks that the image before it and this one run side by side on one database with no
`500` on either side, and that the method and result go with the pull request. Two measurements,
both run on 2026-12-09 on a Mac with PostgreSQL 17.10 (Testcontainers). The earlier image is
`git archive 742d3f65` (`dev` before #507, from which this branch starts: #504's handoff),
unpacked outside the repository.

## 1. Each image reading and taking what the other wrote

[coexist.py](coexist.py) is #479's script ([../479/coexist.py](../479/coexist.py)) with
Documents C and D in place of A and B. It starts one database with this tree's `schema.sql`, the
schema after 0007 (`test_migrations`), then runs five steps in turn. Each step is a process of
one tree with its real `kp_admission.api.app()` over httpx's ASGI transport:

```sh
git archive 742d3f65 src tests | tar -x -C "$OLD"
.venv/bin/python docs/validation/507/coexist.py --old "$OLD"
```

1. This image writes. `rag` (`max_failed_reports` 1) takes Documents C and D, so both offers are
   the stopping delivery. C's offer is moved past its due time, the next take stores C's silent
   stop, and the scan settles request C `failed`. D's offer stays open.
2. This image reads, then 3. the earlier image, 4. this image and 5. the earlier image. In each
   step the Source reads both requests and both Documents' status. `rag` then takes, reports
   every offer `failed` over HTTP and reads its summary. Before step 3, D's open offer is moved
   past its due time, so the earlier image is the first to read D's silent stop before any call
   has stored it.

After every step each retry interval is set as passed, a stand-in for minutes going by. A read
step checks:
- every status (`200`);
- each value in the table below;
- its number of calls.

Any difference prints FAILED and the script exits 1.

Result, [coexist.txt](coexist.txt): 54 checks ok, none FAILED (`{"steps_failed": 0}`). What each
step shows is what specification §13 states for an unstored stop:

| Step | Request C | C's `rag` row | Request D | D's `rag` row | `rag` offered | Summary `stopped` |
|---|---|---|---|---|---|---|
| 2, this image | `failed`, `PROJECTION_RETRIES_EXHAUSTED` | `failed`, `PROGRESS_STALLED` | `processing` | `waiting` (offer open) | 0 | 1 |
| 3, earlier image | the same | the same | `processing` | `waiting`, `PROGRESS_STALLED` | 0 | 1 |
| 4, this image | the same | the same | `processing` | `waiting`, `PROGRESS_STALLED` | 1 (D), reported `failed` | 2 |
| 5, earlier image | the same | the same | `failed`, `PROJECTION_RETRIES_EXHAUSTED` | `failed`, `UNREADABLE` | 0 | 2 |

How to read the table:
- **C, a stop this image stored.** The earlier image honours it: no offer, and the same row and
  request, because it reads the same columns.
- **D, a stop no call has stored, seen first by the earlier image.**
  - The earlier image's read ends D's offer as an expiry, not a stop, so D's row shows `waiting`
    with `PROGRESS_STALLED`. Its take then starts the 30 s retry interval.
  - This image then reads D as not stopped, because the offer has ended. The row has flipped
    back to `waiting`.
  - This image's next take offers D again and marks that offer, since the count is already at
    the limit. The `failed` report on it stops the record and settles the request.
  - This is the coexistence cost that specification §13 accepts.

The checks can fail. The first run of this version expected the earlier image to offer D in
step 3, and this image not to offer it in step 4, because it overlooked the retry interval that
the earlier image's expiry starts. That run printed `FAILED rag offered: 0, expected 1` in step 3
and `FAILED rag offered: 1, expected 0` in step 4, with the summary, row and call-count lines
that follow from them. The table above is what that run showed. It is also what specification §13
states for an unstored stop that the earlier image reads first.

**Negative control.** The same script with the earlier image's schema (before 0007),
`--schema "$OLD/src/kp_admission/schema.sql"`, fails
([negative-control.txt](negative-control.txt), `{"steps_failed": 5}`, exit 1):
- this image's write step stops on the missing column `stopping_offer`;
- its `take` and summary answer `500` in both of its read steps;
- every value that depends on the write is FAILED in all four read steps.

The check therefore sees a `500`, and the order "0007 before the image" is the one that avoids
it.

## 2. The earlier image's tests on the schema after 0007

The earlier tree, with its `src/kp_admission/schema.sql` replaced by this tree's, runs its own
tests of the handoff, the requests, batches, status, deletion, the scan, the SDK and the
examples. Its `test_migrations` is left out, because it compares against its own schema:

```sh
git archive 742d3f65 | tar -x -C "$OLD_SUITE"
cp src/kp_admission/schema.sql "$OLD_SUITE/src/kp_admission/schema.sql"
cd "$OLD_SUITE" && PYTHONPATH="$OLD_SUITE/src:$OLD_SUITE" python -m pytest -q \
  tests/admission/test_batches.py tests/admission/test_deletion_shown.py \
  tests/admission/test_deletion.py tests/admission/test_handoff_api.py \
  tests/admission/test_handoff_declare.py tests/admission/test_handoff_metrics.py \
  tests/admission/test_handoff.py tests/admission/test_readiness.py \
  tests/admission/test_request_rows.py tests/admission/test_request_shown.py \
  tests/admission/test_requests.py tests/admission/test_scan.py tests/admission/test_status.py \
  tests/test_handoff.py tests/test_handoff_client.py tests/test_handoff_examples.py \
  tests/test_post_handoff.py
```

Result: 662 passed, 2 skipped, none failed (315 s). `PYTHONPATH` puts the earlier tree's packages before this checkout's
installed ones.

## 3. Migration 0007's lock and the take's new query

Both measured on 2026-12-09 on the same Mac, PostgreSQL 17.10 (Testcontainers), this tree's
`schema.sql`:

```sh
.venv/bin/python docs/validation/507/lock.py
.venv/bin/python docs/validation/507/explain.py
```

- [lock.py](lock.py) loads 100,000 handoff records (38 MB) and applies
  `0007-handoff-stopping-offer.sql` five times, dropping the column before each run. The
  `ALTER TABLE` took 0.38 to 0.50 ms, median 0.45 ms ([lock.txt](lock.txt)). It changes only the
  catalog, as specification §13 states.
- [explain.py](explain.py) loads 200,000 owed records of one projection. 1% have an open offer
  and 0.1% are stopped by silence but not stored. It runs `EXPLAIN (ANALYZE, BUFFERS)` on the
  take's `_STOPPING` query (the stops a take stores) and on its existing `_OWED` query
  ([explain.txt](explain.txt)). Both are a parallel sequential scan of the table: `_STOPPING` ran
  in 8.6 ms and `_OWED` in 33.6 ms. So no index is added for `_STOPPING`. A `shortcut:` comment in
  `handoff.py` says when to add a partial index.
