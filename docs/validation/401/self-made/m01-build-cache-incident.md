# Summary

On 2026-03-14 the shared build cache stopped accepting writes for 2 hours and 47 minutes. Builds
that depended on the cache fell back to full compilation, so the median CI pipeline took 41
minutes instead of 9, and 312 pipelines hit their 60-minute timeout and failed. No build output
was lost and no artifact was published from a partial build.

## Impact

- 09:12 to 11:59 UTC: cache writes failed with HTTP 507; cache reads kept working for objects
  already stored.
- 1,860 pipelines ran during the window. 312 of them timed out and had to be retried by hand.
- The nightly release train left 3 hours late, because its gating pipelines were among those
  that timed out.
- Developer machines that use the remote cache saw local builds slow down by a factor of 3 to 4.

## Timeline (UTC)

- 08:55 The weekly cache compaction job starts. It writes a full copy of the index before it
  deletes old entries.
- 09:12 The volume holding the cache reaches 100 % usage. Cache writes start to fail.
- 09:31 The CI alert for pipeline duration fires. The on-call engineer acknowledges it.
- 09:48 The on-call engineer finds the 507 responses in the cache server logs and pages the
  storage on-call.
- 10:20 The storage on-call confirms that the volume is full and that the compaction job is
  still running. Stopping the job would leave the index half written.
- 10:35 Decision: let compaction finish, and grow the volume from 2 TB to 3 TB in the meantime.
- 11:40 The volume resize completes. Writes still fail because the cache server reads the free
  space only at start-up.
- 11:59 The cache server is restarted. Writes succeed again.
- 12:30 Pipeline durations are back to normal. The incident is closed.

## Root cause

The compaction job needs free space equal to the size of the index while it runs, because it
writes the new index before deleting the old one. The cache had grown by 35 % in two months
after two large repositories moved to the shared cache, and nobody had revisited the volume size.
The free-space alert was set at 95 %, which left 100 GB: less than the 180 GB index.

A second cause made the outage longer: the cache server caches the volume's free space at
start-up and never refreshes it, so growing the volume did not help until a restart.

## What went well

- Reads kept working, so most pipelines finished, only slowly.
- The decision not to kill compaction avoided a corrupted index, which would have meant a full
  cache rebuild of about 14 hours.

## Action items

| Item | Owner | Due |
|---|---|---|
| Alert when free space is below the index size plus 20 %, not at a fixed percentage | storage team | 2026-03-28 |
| Make compaction refuse to start without enough free space, and say so in its log | build tools team | 2026-04-11 |
| Make the cache server re-read free space every minute | build tools team | 2026-04-11 |
| Add the cache's growth to the monthly capacity review | storage team | 2026-04-01 |
| Document how to retry timed-out pipelines in bulk | CI team | 2026-03-21 |
