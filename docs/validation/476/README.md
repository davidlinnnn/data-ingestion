# #476: removals-only takes in the example owners, measured before and after

[measure.py](measure.py) is a copy of [#465's harness](../465/measure.py). It ran on 2026-12-08 on a Mac
with the Temporal CLI 1.9.1 dev server (Server 1.32.0, its defaults) and temporalio 1.34.0, the same
setup as #465 ([README](../465/README.md), which defines each column). The platform is the SDK's
`FakePlatform` on a frozen clock: an offer is made once and never expires, so the removal seconds
are the workflow's and the store's, without the platform's waits.

- **After** is `examples/per_resource.py` and `examples/per_document.py` as they are on this branch
  when it merges, with their defaults: `removal_poll` 60 s, `removals_in_flight` 10 (20 for
  `per_document`), and the takes stopping at twice `events`. Every load ran in four processes side by
  side, each with its own dev server (`--out`), merged into [evidence.json](evidence.json).
- **Before** for #465's ten loads is #465's own run ([evidence.json](../465/evidence.json)). It used the
  same examples as `dev` at `972f526f`, from which this branch starts, on the same machine the same
  day.
- **Before** for the four new loads ran with `--root` on `git archive 972f526f examples src`,
  unpacked outside the repository, and is in [evidence-before.json](evidence-before.json).

```sh
.venv/bin/python docs/validation/476/measure.py                     # every load
.venv/bin/python docs/validation/476/measure.py removal_slow_120    # one
.venv/bin/python docs/validation/476/measure.py --root DIR --out FILE removal_stopped_300   # before
```

Every check of `checks()` held for every load, before and after:

- the load finished;
- every run replayed with `Replayer`;
- no workflow task failed;
- the longest run was at most 10,240 events;
- pending activities stayed within the bound, the takes included: `in_flight + removals_in_flight`, or
  `TAKE + removals_in_flight` for `per_document`; before #476, `in_flight` or `TAKE`;
- every continue-as-new point carried a non-empty input under 512 KiB and was decided by the count;
- a load with a deletion removed it, and had no gap between takes, of 10 minutes or more;
- in a load with `events`, every removals-only take was scheduled below twice `events` plus 20 events.

All 102 continue-as-new points were decided by the count alone.

## Before and after

| Load | Longest run (events), before → after | Longest take gap | Pending peak (bound after) | Removal |
|---|---|---|---|---|
| `fail_5000` | 4,826 → 4,858 | 3.2 s → 3.2 s | 100 → 100 (110) | — |
| `fail_10000` | 4,865 → 4,877 | 3.2 s → 3.2 s | 100 → 100 (110) | — |
| `wait_5000` | 4,295 → 4,351 | 1.2 s → 1.1 s | 43 → 89 (110) | — |
| `in_flight_500_fail_5000` | 7,073 → 6,246 | 3.6 s → 3.5 s | 500 → 500 (510) | — |
| `index_fail_800` | 4,043 → 4,057 | 3.1 s → 3.1 s | 20 → 20 (40) | — |
| `waiting_fail_20000` | 4,877 → 4,867 | 3.3 s → 3.4 s | 100 → 100 (110) | 2.4 s → 1.8 s |
| `waiting_ok_20000` | 4,394 → 4,399 | 1.1 s → 1.1 s | 69 → 96 (110) | 0.4 s → 1.0 s |
| `removal_slow_5` | 1,654 → 1,745 | 5.0 s → 5.0 s | 100 → 100 (110) | 2.2 s → 2.2 s |
| `removal_slow_120` | 1,186 → 1,205 | 120.0 s → 60.0 s | 100 → 100 (110) | **90.2 s → 30.1 s** |
| `removal_staggered_120` | 4,057 → 4,169 | 60.4 s → 60.1 s | 100 → 100 (110) | 0.2 s → 0.2 s |
| `removal_continuing_120` (new) | 373 → 419 | 120.0 s → 61.1 s | 100 → 100 (210) | **90.2 s → 31.3 s** |
| `removal_stopped_300` (new) | 397 → 419 | 300.2 s → 179.0 s | 100 → 100 (210) | 150.2 s → 150.2 s |
| `index_removal_slow_120` (new) | 176 → 208 | 120.0 s → 60.0 s | 20 → 20 (40) | **90.2 s → 30.1 s** |
| `removals_at_capacity_200` (new) | 1,813 → 1,975 | 120.0 s → 60.0 s | 100 → 100 (110) | 90.2 s → 90.3 s (the last of 200) |

The longest run is at most 6,246 events after, against 10,240. The "longest take gap" counts either
take.

**Removal: at capacity.** Here, after the change, a removal waits for the next removals-only take,
not for a free slot. With 120 s writes that is 30.1 s, where it was 90.2 s.

- `removal_continuing_120` shows the same before continue-as-new. Its `events` is 100, so continue-as-new
  falls due while 100 generations of 120 s run, and the deletion at 30 s lands in that wait.
- `index_removal_slow_120` shows the same for `per_document`'s round. The round is 20 writes of 120 s.

What the deletion waits for is the poll: `remove_at` falls 30 s before the next 60-s poll. A deletion
can wait up to `removal_poll`, plus its own time.

**The stop at twice `events`.** In `removal_stopped_300`, `events` is 70, and 100 generations of 300 s
run while the run waits to continue as new. That wait starts near event 130.

1. One removals-only take is scheduled at event 133.
2. Because the stop is read before each wait, one more is scheduled at event 144, after history passed
   140.
3. Then no take is made for 179 s.
4. The deletion at 150 s falls in that stretch. It waits for the generations (150.2 s, the same as
   before #476).
5. The run continues as new at event 419, and the next run takes the removal.

**Many removals at capacity.** In `removals_at_capacity_200`, 200 Documents are deleted at once while
100 writes of 120 s hold every slot.

- Three removals-only takes ran before the slots freed, each starting at most 10 removals.
- The rest wait for the full take, as before. So the last removal is no sooner: 90.3 s, against
  90.2 s before.
- A removals-only take's rate is `removals_in_flight` per `removal_poll`, 10 a minute by default. A
  team whose deletions come in bulk while its slots are full raises `removals_in_flight`. Each removal
  it adds can be one more pending activity.

**Pending peak.** The peak never passed `in_flight` (or `TAKE`). A removal the fake's store makes
takes milliseconds, so the half-second sampling never caught one beside a full set of slots. The
bound `in_flight + removals_in_flight` is checked by the example tests instead:
`test_removals_taken_in_a_pause_run_at_most_removals_in_flight_beside_in_flight` reaches it (4 of
2 + 2), and `test_a_removal_owed_while_the_run_is_full_is_taken_alone_before_a_slot_frees` passes
`in_flight` (2 of 1).

**Other changes in the numbers.**

- **Carried bytes.** Up by 44 bytes at a run with nothing waiting: 142 → 186. The input now holds the two
  new fields.
- **Longest runs.** Within a few percent, except `in_flight_500_fail_5000` (7,073 → 6,246). That load
  has no removal and makes no removals-only take; where its runs end depends on when 500 failing
  changes end together.
- **`waiting_ok_20000` and `wait_5000`.** Their higher pending peaks (69 → 96, 43 → 89) are sampling on a
  machine running four loads at once. #465 ran three at once. Neither load has a removals-only take, so
  the loop they run is the same as before.

## Not measured here

- **The `working` for a removal queued behind its Resource's running change.** The fake's frozen
  clock never ends an offer, so there is nothing to measure here.
  `test_a_removal_queued_behind_its_resources_generation_reports_working_meanwhile` drives the
  fake's clock three times past `removal_wait_s` instead.
- **Old and new api images side by side.** The design page's `coexist.py` was not built. The SDK
  test shows that an old api answers 400 (`test_take_sends_removals_only_only_when_asked_and_an_earlier_apis_400_is_raised`).
  The example tests show the run's fallback (`test_on_an_api_older_than_the_option_a_run_takes_its_removals_as_before`).
