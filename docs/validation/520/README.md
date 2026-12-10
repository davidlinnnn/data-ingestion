# #520: two images on one database after migration 0008

The ticket asks that the image before it and this one run side by side on one database with no
`500` on either side, that after a rollback and a roll forward no ordinary offer is taken for a
kept one, and that the method and result go with the pull request. Three measurements, all run
on 2026-12-10 on a Mac with PostgreSQL 17.10 (Testcontainers). The earlier image is
`git archive ac7af271` (`dev` before #520, from which this branch starts), unpacked outside the
repository.

## 1. Each image acting on the kept offers the other left

[coexist.py](coexist.py) starts one database with this tree's `schema.sql`, the schema after
0008 (`test_migrations`), then runs five steps in turn. Each step is a process of one tree with
its real `kp_admission.api.app()` over httpx's ASGI transport. The projection is `rag`
(`wait_s` 1800, `write_window_s` 60).

```sh
git archive ac7af271 src tests | tar -x -C "$OLD"
.venv/bin/python docs/validation/520/coexist.py --old "$OLD"
```

1. This image: Documents A, B, C, D, F, G and H are accepted and taken, then a later Source
   Revision of each is accepted, so the seven offers are kept. The kept tokens of B, F and G
   are confirmed (`write`).
2. The earlier image: the Source reads every request and Document; `rag` calls with the kept
   tokens (table below); a new Document E is accepted and taken, which inserts a record
   without naming the new columns.
3. This image, the roll forward: `rag` takes what is owed and finishes the kept offers the
   earlier image left open.
4. The earlier image again: `rag` confirms and reports `done` every token it holds.
5. This image: the end state.

After every step each retry interval is set as passed, a stand-in for minutes going by. Every
call must answer `200` and every value must be the one the step names. Any difference prints
FAILED and the script exits 1.

Result, [coexist.txt](coexist.txt): 90 checks ok, 173 calls, each `200`, none FAILED
(`{"steps_failed": 0}`). What the earlier image does with a kept offer, and what this image
then finds, is what specification §13 states:

| Document | The earlier image, step 2 | The rows it shows after | This image, step 3 |
|---|---|---|---|
| A | "still working" with a stage: `taken`; `confirm`: `discard` | the stage shows on the later request's row too | "still working" `taken`, `confirm` `write`, `done` `taken`: still a kept offer |
| B | `done` of the write this image let through: `taken` | earlier request `succeeded`, Document `ready_stale` | the offer is still open; its token's `confirm` gets `done`, which ends it |
| C | `failed`: `taken` | `failed` on both requests' rows | the later revision is an ordinary offer (below) |
| D | nothing | as before | `confirm` `write`, `done` `taken`: still a kept offer |
| F | `done`, as B; its write window then runs out, seen first by this image | earlier request `succeeded` | the later revision is offered; its row shows `PROGRESS_STALLED` until it reports |
| G | `done`, as B; its write window then runs out, seen first by the earlier image | the later request's row shows `PROGRESS_STALLED`; not offered in this step (the retry interval of a failure) | the later revision is offered |
| H | nothing; the offer runs out, seen first by the earlier image | `PROGRESS_STALLED` on both requests' rows; not offered in this step | the later revision is offered |

Every request ends `succeeded` and every Document `ready` (steps 4 and 5).

**The rollback trap.** The earlier image ends the kept offers of C, G and H without clearing the
record's kept marks. This image binds the marks to the offer's number
(`kept_offer = offer_no`; a record's offer numbers are never reused), so in step 3 the next
offer of each is an ordinary one: C's "still working" stores its stage, which no kept offer's
does, and the count of kept offers is 3 (A, B, D) while the marks of six records have a value.

**Negative control 1, the trap.** The same script with `--kept-if-marked`, which makes this
image read an offer as kept whenever the marks have a value, fails
([negative-control.txt](negative-control.txt), `{"steps_failed": 1}`, exit 1): in step 3 C's
"still working" stores no stage, so the Source's read of C is FAILED. The check therefore sees
an ordinary offer taken for a kept one.

**Negative control 2, the order.** The same script with the earlier image's schema (before
0008), `--schema "$OLD/src/kp_admission/schema.sql"`, fails
([negative-control-schema.txt](negative-control-schema.txt), `{"steps_failed": 5}`, exit 1):
this image's write step stops on the missing column `kept_offer`, and its `take` answers `500`.
The order "0008 before the image" is the one that avoids it.

## 2. The earlier image's tests on the schema after 0008

The earlier tree, with its `src/kp_admission/schema.sql` replaced by this tree's, runs its own
tests of the handoff, the requests, batches, status, deletion, the scan, the SDK and the
examples. Its `test_migrations` is left out, because it compares against its own schema:

```sh
git archive ac7af271 | tar -x -C "$OLD_SUITE"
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

Result: 708 passed, 2 skipped, none failed (321 s). `PYTHONPATH` puts the earlier tree's
packages before this checkout's installed ones.

## 3. Migration 0008's lock

```sh
.venv/bin/python docs/validation/520/lock.py
```

[lock.py](lock.py) loads 100,000 handoff records (38 MB) and applies
`0008-handoff-kept-offer.sql` five times, dropping the four columns before each run. The
`ALTER TABLE` took 0.61 to 0.99 ms, median 0.63 ms ([lock.txt](lock.txt)); the script fails over
100 ms. Negative control: the same statement with a volatile default on `kept_at`, which rewrites
the table, took 260 ms, and the script fails unless that is over ten times the migration's
slowest run, so the timing can see a rewrite. The migration changes only the
catalog: three columns have no default and `kept_working` a constant one, as specification §13
states.
