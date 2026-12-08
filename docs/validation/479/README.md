# #479: two images on one database after migration 0006

The ticket's acceptance box "新舊 image 並存時兩邊都沒有 `500`（PR 附做法與結果）" asks for the method and
the result. Two measurements, both run on 2026-12-09 on a Mac with PostgreSQL 17.10 (Testcontainers),
the earlier image being `git archive 9bd94dcd` (`dev` before #479, from which this branch starts),
unpacked outside the repository.

## 1. Each image reading and taking what the other wrote

[coexist.py](coexist.py) starts one database with this tree's `schema.sql` (the schema after 0006,
`test_migrations`), then runs five steps in turn, each a process of one tree with its real
`kp_admission.api.app()` over httpx's ASGI transport:

```sh
git archive 9bd94dcd src tests | tar -x -C "$OLD"
.venv/bin/python docs/validation/479/coexist.py --old "$OLD"
```

1. this image writes: Document A's request settles `failed` when `rag` (`max_failed_reports` 1)
   reports it failed once; Document B's waits with its `rag` row stopped and its `wiki` row owed,
   not stopped;
2. this image reads, 3. the earlier image, 4. this image, 5. the earlier image: the Source reads
   both requests and both Documents' status; `rag` and `wiki` each take, report every offer
   `failed` over HTTP and read their summary. This image registers `rag` with
   `max_failed_reports` 1; the earlier one without it, since it refuses the key.

After every step each retry interval is set as passed (a stand-in for minutes going by), so every
take offers all a projection holds owed. Each image therefore takes and reports, over HTTP, rows
the other image wrote and reported on: `wiki`'s row of Document B in every step, and `rag`'s two
stopped rows in the earlier image's steps. A read step checks every status (`200`), each value
in the table below, and its number of calls (9 on this image, 10 on the earlier one, which also
reports `rag`'s offers); any difference prints FAILED and the script exits 1.

Result, [coexist.txt](coexist.txt): 72 checks ok, none FAILED (`{"steps_failed": 0}`). What
differs between the images is what specification §13 states:

| | Earlier image (steps 3, 5) | This image (steps 2, 4) |
|---|---|---|
| Request A (settled with a stopped row) | `failed`, `NO_CANONICAL_REVISION` | `failed`, `PROJECTION_RETRIES_EXHAUSTED` |
| Request B (stopped row, other row owed) | `processing` | `processing` |
| `rag`'s take | both stopped records; its `failed` reports are `taken` | none, before (step 2) and after (step 4) the earlier image's reports |
| `wiki`'s take | Document B; its `failed` report is `taken` | the same |
| Summary `stopped` | no such field | `rag` 2, `wiki` 0 |

The call count can fail: the first run of this version expected 11 and 12 calls (miscounted) and
printed `FAILED calls: 9, expected 11` and `FAILED calls: 10, expected 12` in every read step.

**Negative control.** The same script with the earlier image's schema (before 0006),
`--schema "$OLD/src/kp_admission/schema.sql"`, fails ([negative-control.txt](negative-control.txt),
`{"steps_failed": 5}`, exit 1): this image's write step stops on the missing column, its `take`
and summary answer `500` in both of its read steps, and every value that depends on the write is
FAILED in all four read steps. The check sees a `500`, and the order "0006 before the image" is
the one that avoids it.

## 2. The earlier image's tests on the schema after 0006

The earlier tree, with its `src/kp_admission/schema.sql` replaced by this tree's, runs its own tests
of the handoff, the requests, batches, status, deletion, the scan, the SDK and the examples (its
`test_migrations` left out: it compares with its own schema):

```sh
git archive 9bd94dcd | tar -x -C "$OLD_SUITE"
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

Result: 630 passed, 2 skipped, none failed (321 s). `PYTHONPATH` puts the earlier tree's packages
before this checkout's installed ones.
