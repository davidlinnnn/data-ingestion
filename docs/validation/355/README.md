# #355 markdown@1: the adoption gate and one document from upload to Canonical Acceptance

The released file `src/kp_canonicalization/profiles/markdown@1.yaml` is adopted for
`text/markdown` through the real gate. One Markdown document then goes through the platform API
to Canonical Acceptance and is read back through `/read/v1/`. Everything runs on this machine.
No model is called.

## What runs ([run.py](run.py))

1. Four versioned markdown workers (`TEMPORAL_DEPLOYMENT_NAME=markdown-1`, build `b355`) start
   without `--profile`, so they load the bundled file. `kp-canonicalization promote` makes the
   build current.
2. **Control:** `kp-admission apply-adoption` with the entry that leaves out `queues`. It must
   wait with `queues_not_polled`.
3. `apply-adoption` with the entry of the document delivery guide §6.9 step 7 as `KP_ADOPTION`,
   repeated until it applies. The gate's test workflow runs the real markdown workflow on
   `check.md` and `check.png`.
4. A Source credential takes the self-made document `docs/validation/351/corpus/s01-etch-daily-check`
   (one `.md` and seven PNGs) through four calls: register the Resource, declare, PUT each file,
   finalize. Then the request is polled until it ends.
5. The script reads the acceptance rows in PostgreSQL and the content object in the object store.
   It reads them back through `/read/v1/` (the content, the document state, the feed) and runs
   `markdown_mapping.validate` on the content.

| Real | Stand-in |
|---|---|
| PostgreSQL 17 (Testcontainers) with `schema.sql` | Object store: RustFS, the image of `tests/s3/compose.yaml` |
| `kp-admission api`, `dispatcher` and `apply-adoption` (the gate) | VLM and summary: one local OpenAI-compatible endpoint, [350's](../350/run.py) `StandIn` |
| `kp-canonicalization promote`, and the Temporal dev server with Worker Versioning | |
| The four markdown workers, with real Picture OCR | |

The stand-in answers every model name, the company VLM's included. So this run shows nothing
about the company endpoint; #354 measures that.

## Evidence ([evidence.json](evidence.json))

`pass` is true only when every item below holds.

- **`adoption`:**
  - `current_build` is `b355`.
  - `polled_queues` is exactly the four `markdown-1.*` queues.
  - `without_queues` (the control) is `waiting`, `queues_not_polled`, exit 0.
  - `apply_adoption_results` reaches `applied`.
  - `check_workflow` has outcome `complete` and a candidate.
  - `adoption_rows` holds `text/markdown`, `markdown@1`.
- **`document`:**
  - `request_states` ends at `succeeded`, and `source_revision_outcome` is `accepted`.
  - `canonical_revision` has `adopted_version` `markdown@1`.
  - `stored_matches_row`: the stored object's sha256 and size equal the row's.
  - `read_v1_status` is 200 and `read_v1_matches_stored` is true.
  - `read_v1_state_current` is that revision.
  - `feed_kinds` holds `current_revision_changed`.
  - `content_checks` is `passed`.
  - `content.kinds` includes `picture`, `table`, `section_header` and `text`.
- **`stand_in_requests`:** at least 1 for the gate and at least 8 for the document (seven images,
  plus the summary).
- **`commit`:** the commit the script ran on.

## Rerun

```sh
scripts/heavy-lock 355-e2e -- .venv/bin/python docs/validation/355/run.py OUT
```

`OUT` is a new directory outside the repository; it keeps the logs and the content object. The
run needs Docker and the `temporal` CLI, and takes about a minute. Ports 9355, 7355, 7356, 8355,
8356 and 8357 must be free: the script refuses to start otherwise, and stops everything it
started.
