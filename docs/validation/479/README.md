# #479: two images on one database after migration 0006

The ticket's acceptance box "新舊 image 並存時兩邊都沒有 `500`（PR 附做法與結果）" asks for the method and
the result. Two measurements, both run on 2026-12-09 on a Mac with PostgreSQL 17.10 (Testcontainers),
the earlier image being `git archive 9bd94dcd` (`dev` before #479, from which this branch starts),
unpacked outside the repository.

## 1. Each image reading and taking what the other wrote

[coexist.py](coexist.py) starts one database with this tree's `schema.sql` (the schema after 0006,
`test_migrations`), then runs four steps in turn, each a process of one tree with its real
`kp_admission.api.app()` over httpx's ASGI transport:

```sh
git archive 9bd94dcd src tests | tar -x -C "$OLD"
.venv/bin/python docs/validation/479/coexist.py --old "$OLD"
```

1. this image writes: Document A's request settles `failed` when `rag` (`max_failed_reports` 1)
   reports it failed once; Document B's waits with its `rag` row stopped and `wiki` waiting. Every
   retry interval is then set as passed (a stand-in for minutes going by), so a take offers what
   it holds owed;
2. the earlier image: the Source reads both requests and both Documents' status, `rag` (registered
   without the new key, which the earlier image refuses) takes, reports what it gets `failed`, and
   reads its summary;
3. this image: the same calls;
4. the earlier image again.

Result, [coexist.txt](coexist.txt): every call `200` in all four steps (`{"steps_failed": 0}`).
What differs is what specification §13 states:

| | Earlier image | This image |
|---|---|---|
| Request A (settled with a stopped row) | `failed`, `NO_CANONICAL_REVISION`, rows as recorded | `failed`, `PROJECTION_RETRIES_EXHAUSTED` |
| Request B (stopped row, other row waiting) | `processing`, rows `failed`, `waiting` | the same |
| `rag`'s take | offers both stopped records; their `failed` is `taken` | offers neither, before and after the earlier image's reports |
| Summary | no `stopped`; both counted in `owed.update` | `stopped` 2, `owed` 0 |

**Negative control.** The same script with the earlier image's schema (before 0006),
`--schema "$OLD/src/kp_admission/schema.sql"`, fails: this image's write step stops on the missing
column, and its `take` and summary answer `500`, the earlier image's calls `200`
([negative-control.txt](negative-control.txt), `{"steps_failed": 2}`, exit 1). The check sees a
`500`, and the order "0006 before the image" is the one that avoids it.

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
