# #476: removals-only takes in the example owners, measured before and after

[measure.py](measure.py) is a copy of [#465's harness](../465/measure.py). It ran on 2026-12-08 on a Mac
with the Temporal CLI 1.9.1 dev server (Server 1.32.0, its defaults) and temporalio 1.34.0, the same
setup as #465 ([README](../465/README.md), which defines each column). The platform is the SDK's
`FakePlatform` on a frozen clock: an offer is made once and never expires, so the removal seconds
are the workflow's and the store's, without the platform's waits.

- **After** is `examples/per_resource.py` and `examples/per_document.py` as they are on this branch
  when it merges, with their defaults: `removal_poll` 60 s, `removals_in_flight` 10 (20 for
  `per_document`), each removals-only call cut off at `removal_poll`, and the takes stopping at
  twice `events`. Every load ran in five processes side by side, each with its own dev server
  (`--out`), merged into [evidence.json](evidence.json).
- **Before** for the five loads with a removal at capacity or in a pause ran with `--root` on
  `git archive 972f526f examples src` (`dev` before #476, from which this branch starts), unpacked
  outside the repository, in two more processes beside the after run; it is in
  [evidence-before.json](evidence-before.json). For #465's other loads, before is #465's own run
  ([evidence.json](../465/evidence.json)), on the same examples and machine the same day.

```sh
.venv/bin/python docs/validation/476/measure.py                     # every load
.venv/bin/python docs/validation/476/measure.py removal_slow_120    # one
.venv/bin/python docs/validation/476/measure.py --root DIR --out FILE removal_stopped_300   # before
```

Every check of `checks()` held for every load after:

- the load finished;
- every run replayed with `Replayer`;
- no workflow task failed;
- the longest run was at most 10,240 events;
- pending activities stayed within the bound, the takes included: `in_flight + removals_in_flight + 1`
  for `per_resource` (the one `still_removing` call can be pending while a queued removal starts its
  own activity), `TAKE + removals_in_flight` for `per_document`; before #476, `in_flight` or `TAKE`;
- every continue-as-new point carried a non-empty input under 512 KiB and was decided by the count;
- a load with a deletion removed it, and had no gap between takes, of 10 minutes or more;
- in a load with `events`, every removals-only take was scheduled below twice `events` plus 20 events;
- **new:** each of the five loads above made at least one removals-only take, and
  `removal_slow_120`, `removal_continuing_120` and `index_removal_slow_120` removed their Document
  within 65 s: `removal_poll` and the removal's own time.

`removal_stopped_300` and `removals_at_capacity_200` have no bound on the removal: in the first the
deletion lands after the stop at twice `events` and waits for the generations, as before; in the
second the last of 200 waits for a slot, as before. Each is there to show a wait this change does
not shorten.

**Negative control.** The before tree fails exactly these new checks and no other
([negative-control.txt](negative-control.txt)): no removals-only take in any of the five loads, and a
removal of 90.1 to 90.2 s, over 65 s, in the three with a bound. A check that passed there would not
tell this change from the tree before it.

All 102 continue-as-new points were decided by the count alone.

## Before and after

| Load | Longest run (events), before → after | Longest take gap | Pending peak (bound after) | Removal |
|---|---|---|---|---|
| `fail_5000` | 4,826 → 4,838 | 3.2 s → 3.2 s | 100 → 100 (111) | — |
| `fail_10000` | 4,865 → 4,841 | 3.2 s → 3.5 s | 100 → 100 (111) | — |
| `wait_5000` | 4,295 → 4,315 | 1.2 s → 1.1 s | 43 → 81 (111) | — |
| `in_flight_500_fail_5000` | 7,073 → 6,198 | 3.6 s → 3.4 s | 500 → 500 (511) | — |
| `index_fail_800` | 4,043 → 4,063 | 3.1 s → 3.1 s | 20 → 20 (40) | — |
| `waiting_fail_20000` | 4,877 → 4,875 | 3.3 s → 3.4 s | 100 → 100 (111) | 2.4 s → 0.6 s |
| `waiting_ok_20000` | 4,394 → 4,384 | 1.1 s → 1.1 s | 69 → 82 (111) | 0.4 s → 0.6 s |
| `removal_slow_5` | 1,654 → 1,671 | 5.0 s → 5.0 s | 100 → 100 (111) | 2.2 s → 2.2 s |
| `removal_slow_120` | 1,360 → 1,191 | 120.0 s → 60.0 s | 100 → 100 (111) | **90.1 s → 30.1 s** |
| `removal_staggered_120` | 4,057 → 4,173 | 60.4 s → 60.1 s | 100 → 100 (111) | 0.2 s → 0.2 s |
| `removal_continuing_120` (new) | 346 → 383 | 120.0 s → 61.1 s | 100 → 100 (211) | **90.2 s → 31.1 s** |
| `removal_stopped_300` (new) | 421 → 407 | 300.1 s → 179.0 s | 100 → 100 (211) | 150.3 s → 150.2 s |
| `index_removal_slow_120` (new) | 173 → 231 | 120.0 s → 60.0 s | 20 → 20 (40) | **90.2 s → 30.1 s** |
| `removals_at_capacity_200` (new) | 1,843 → 1,825 | 120.0 s → 60.0 s | 100 → 100 (111) | 90.4 s → 90.2 s (the last of 200) |

The longest run is at most 6,198 events after, against 10,240. The "longest take gap" counts either
kind of take.

**Removal: at capacity.** Here, after the change, a removal waits for the next removals-only take,
not for a free slot. With 120 s writes that is 30.1 s, where it was 90.1 s.

- `removal_continuing_120` shows the same before continue-as-new. Its `events` is 100, so continue-as-new
  falls due while 100 generations of 120 s run, and the deletion at 30 s lands in that wait.
- `index_removal_slow_120` shows the same for `per_document`'s round. The round is 20 writes of 120 s.

What the deletion waits for is the poll: `remove_at` falls 30 s before the next 60-s poll. A deletion
can wait up to `removal_poll`, plus its own time.

**The stop at twice `events`** (`per_resource` only: `per_document` has no pause to stop). In
`removal_stopped_300`, `events` is 70, and 100 generations of 300 s run while the run waits to
continue as new. That wait starts near event 130. The events below are the first run's
`removals_only_take_events` in [evidence.json](evidence.json).

1. One removals-only take is scheduled at event 133.
2. Because the stop is read before each wait, one more is scheduled at event 144, after history passed
   140.
3. Then no take is made for 179 s.
4. The deletion at 150 s falls in that stretch. It waits for the generations (150.2 s, against
   150.3 s before #476).
5. The run continues as new at event 407, and the next run takes the removal.

The same stop holds in the other pause, while every slot is busy; no load here reaches twice
`events` there.

**Many removals at capacity.** In `removals_at_capacity_200`, 200 Documents are deleted at once while
100 writes of 120 s hold every slot.

- Three removals-only takes ran before the slots freed, each starting at most 10 removals.
- The rest wait for the full take, as before. So the last removal is no sooner: 90.2 s, against
  90.4 s before.
- A removals-only take's rate is `removals_in_flight` per `removal_poll`, 10 a minute by default. A
  team whose deletions come in bulk while its slots are full raises `removals_in_flight`. Each removal
  it adds can be one more pending activity.

**Pending peak.** The peak never passed `in_flight` (or `TAKE`). A removal the fake's store makes
takes milliseconds, so the half-second sampling never caught one beside a full set of slots. The
bound is checked by the example tests instead:
`test_removals_taken_in_a_pause_run_at_most_removals_in_flight_beside_in_flight` reaches
`in_flight + removals_in_flight` (4 of 2 + 2), and
`test_a_removal_owed_while_the_run_is_full_is_taken_alone_before_a_slot_frees` passes `in_flight`
(2 of 1). No test reaches the `+ 1` for `still_removing`.

**Other changes in the numbers.**

- **Carried bytes.** Up by 44 bytes at a run with nothing waiting: 142 → 186. The input now holds the two
  new fields.
- **Longest runs.** Within a few percent, except three. `in_flight_500_fail_5000` (7,073 → 6,198)
  has no removal and makes no removals-only take; where its runs end depends on when 500 failing
  changes end together. `removal_slow_120` (1,360 → 1,191) and `index_removal_slow_120`
  (173 → 231) never continue as new, so their one run's length is the whole load's and moves with
  how the writes end: on the same code, `removal_slow_120` had 1,186 events in #465's run and 1,360
  in this one.
- **`waiting_ok_20000` and `wait_5000`.** Their higher pending peaks (69 → 82, 43 → 81) are sampling on a
  machine running seven loads at once. #465 ran three at once. Neither load has a removals-only take,
  so the loop they run is the same as before.

## Old and new api images side by side

[coexist.py](coexist.py) runs a tree's real `kp_admission.api.app()` in process (httpx's ASGI
transport), with a stub pool and `handoff.take` replaced by a recorder, and sends three `take`
bodies. Its output, for `origin/dev` at `549475aa` (before #476, unpacked with `git archive origin/dev
src tests` and passed as `--root`) and for this branch, is [coexist.txt](coexist.txt):

| Body | `origin/dev` (old api) | this branch (new api) |
|---|---|---|
| `{"limit": 5}` | 200, `take` reached | 200, `take` reached with `removals_only` false |
| `{"limit": 5, "removals_only": true}` | 400 `INVALID_ARGUMENT`, `take` not reached | 200, `take` reached with true |
| `{"limit": 5, "removals_only": false}` | 400 `INVALID_ARGUMENT`, `take` not reached | 200, `take` reached with false |

So a caller that never sends the field works against either image, and one that sends it gets the
old image's `400`, which the examples read as nothing taken
(`test_on_an_api_older_than_the_option_a_run_takes_its_removals_as_before`).

## A removals-only call cut off at `removal_poll`

[cutoff.py](cutoff.py) runs one async activity that sleeps 20 s under a 2 s `start_to_close_timeout`,
one attempt, no heartbeat ([cutoff.txt](cutoff.txt)). The workflow sees the timeout; the worker
cancels the activity's coroutine 7.0 s after it started (`timed_out=True`) instead of letting it run
on. So a `take_removals` cut off at `removal_poll` also stops the SDK's repeats, a few seconds
later; an attempt already sent can still reach the platform and take offers nobody holds, each
ending at `removal_wait_s` as one failure.

## Not measured here

- **The `working` for a removal queued behind its Resource's running change.** The fake's frozen
  clock never ends an offer, so there is nothing to measure here.
  `test_a_removal_queued_behind_its_resources_generation_reports_working_meanwhile` drives the
  fake's clock three times past `removal_wait_s` instead.
