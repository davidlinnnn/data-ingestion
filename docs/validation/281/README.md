# #281: the reference projection's four measurements

The script reruns only on a checkout before #414, which replaced the code it imports; this record
stays as evidence.

Earlier tickets set three values in the admission specification
[§7.4](../../design/knowledge-platform-admission-spec.md#74-projection-reports) as provisional
until the reference projection was measured. The values are the switch's lag limit (300 s),
`PENDING_MAX` (30 minutes) and a repair view's lifetime (24 hours). The installation of a repair
view runs in one transaction, which the database ends at 60 s. #260 asked for a Build's size and
install time against that limit.
[measure.py](measure.py) measured all four on 2026-11-25 on a Mac, with PostgreSQL 17.10 in
Docker Desktop (the test suite's image). Readings are in [evidence.json](evidence.json).

```sh
PYTHONPATH=. uv run python docs/validation/281/measure.py           # about 12 minutes
PYTHONPATH=. uv run python docs/validation/281/measure.py --smoke   # 20 Documents, small views
```

## Setup

- **Databases.** The admission database is made from `kp_admission`'s schema, with its own
  `transaction_timeout` of 60 s and idle timeout of 30 s. The projection has its own database.
- **Platform api.** It serves on a local port, from its own thread and event loop.
- **Content.** The content reads answer from generated Markdown placed in front of the api,
  because no content object is written to an object store here. Each Document has about 100 KB of
  Markdown in 300-word blocks, so the store's search index has real work to do.
- **Projection.** It runs with the CLI's defaults: 4 workers, 1 narrowing worker, 5 attempts per
  call, a 30 s retry and a 60 s heartbeat.
- **Load.** 500 Documents were accepted at the PROD burst rate of 50 a minute, for 10 minutes
  (requirement N9 of the [canonical persistence design](../../design/knowledge-platform-canonical-persistence.md)).
- **Views.** The load's own Build was repaired once. Synthetic Builds of 1,000, 10,000 and 50,000
  entries were each repaired twice: first over an empty mirror, then over a populated one.

## Results

| Value | What was timed | Result | Provisional value |
|---|---|---|---|
| A store write | registration to its confirmation taken, the span of `kp_projection_write_seconds`; it includes the content read | 500 writes: 0.026 s ≤ t ≤ 0.095 s, p99 0.090 s | `PENDING_MAX` 30 minutes |
| The reader's lag | the platform's lag at the consumer's cursor, sampled each second during the load | 598 samples: 0 ≤ lag ≤ 1.01 s, p99 0.90 s | the switch's `caught_up`, 300 s |
| A view's transfer | the projection's capture to its last page installed | 1,000 entries 0.4 s; 10,000 entries 3.9 s; 50,000 entries 20.1 s (empty mirror) and 21.2 s (populated); the load's 500 real Documents 0.60 s | a view's lifetime, 24 hours |
| A Build's size and install time | the replacement inside the api's last-page transaction (`serving._install`) and the whole last page call | 50,000 entries, 9.4 MB of view: transaction 1.57 s and 1.69 s; last page 19.7 s and 20.8 s. The load's Build: 500 entries, 50 MB of Markdown, 62 MB for the `entry` table with its index | the database's 60 s per transaction |

The capture itself, which holds every report window shut, took at most 0.032 s (50,000
entries). Every value is checked in `check()` as a range with a lower bound, against the
expected set of sizes and runs.

## What this settles

- **All three provisional values stay.** Each is several orders of magnitude above what was
  measured:
  - A write takes about 0.1 s. `PENDING_MAX` must also exceed a liveness pause. A run is cut
    off at `run_timeout_s`, 600 s, which is the real upper bound on a write.
  - The reader lags at most one poll (1 s).
  - A view of 50,000 entries transfers in 21 s; the 24 hours are there to ride out a platform
    outage, not the transfer.
- **The install is not the bottleneck; the readiness recompute after it is.** At 50,000 entries
  the replacement transaction took 1.6 s of a 20 s last page. The rest is the recompute for
  every Document the Build holds a fact of, one transaction per Document (spec §7.4 Readiness
  changes).
  - A synthetic entry has no Document row, so its recompute is cheap: 0.4 ms per entry.
  - The load's real Documents cost about 1.2 ms each: a 0.59 s last page for 500 entries.
  - At that rate the last page of a Build of about 50,000 real Documents takes about 60 s,
    which is the SDK's timeout. The SDK then sends the page again, and the platform runs the
    recompute again. A switch recomputes over both Builds' Documents, so it nears the same
    bound. Nothing here measured either case, nor a backfill report or a heartbeat's
    comparison; they are #99's on the real environment.
- **The transaction limit is far off.** The transaction grew about linearly, 0.32 s for 10,000
  entries and 1.6 s for 50,000, so it would reach 60 s at about 1.9 million entries.
- **A view inside the heartbeat.** The projection sends a view inside its heartbeat, so its
  other Builds' heartbeats wait for the view. 21 s is well below a pipeline's
  `update_interval_s` (600 s in the tests' registration; the pilot's value is #78's). A Build
  whose transfer nears that interval needs its views sent from a task of their own (a `shortcut` note in the code).

## Limits

- **Machine.** One machine, a laptop, with the api and both databases on it. These are not
  PROD numbers. #99 measures on the real environment and object store.
- **Content reads.** They answer from memory, not through the object store. The write time on
  the real environment adds the content object's read (at most 1.10 MB in [#81's corpus](../81/README.md)).
- **Synthetic Builds.** Only the 500-Document Build has real Documents. The recompute
  extrapolation above assumes the same cost per Document at 100 times the size.
