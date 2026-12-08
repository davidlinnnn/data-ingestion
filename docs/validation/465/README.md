# #465: the example owners' flow control, measured

[measure.py](measure.py) ran on 2026-12-08 on a Mac, against `examples/per_resource.py` and
`examples/per_document.py` as they are on this branch when it merges, with the Temporal CLI 1.9.1 dev server
(Server 1.32.0, its defaults: 2,000 pending activities, a suggestion to continue as new at 4,096
events or 4 MiB) and temporalio 1.34.0. The platform is the SDK's `FakePlatform` on a frozen
clock: an offer is made once, never expires and is never offered again, so the removal seconds
are the workflow's and the store's, without the platform's waits. The loads ran in three
processes side by side, each with its own dev server (`--out`), and were merged into
[evidence.json](evidence.json); the docstring says how each is built.

```sh
.venv/bin/python docs/validation/465/measure.py            # every load, about an hour
.venv/bin/python docs/validation/465/measure.py fail_5000  # one
```

Every check of `checks()` held for every load: finished; every run replayed with `Replayer`;
no failed workflow task; the longest run at most 10,240 events; pending activities at most
`in_flight`, the take included (20 for `per_document`); every continue-as-new point carried a
non-empty input under 512 KiB (524,288 bytes) and was decided by the count, with Temporal's
suggestion in the same workflow task only when the suggestion was made for the event count
(`TOO_MANY_HISTORY_EVENTS`; a size-triggered suggestion there fails the check); and for a load
with an injected removal, its wait and the longest gap between two takes under 10 minutes. At
all 98 continue-as-new points the count (`events` 4,000) held; at 2 of them Temporal's
suggestion, for the event count, held in the same workflow task; at none the suggestion alone. The history then held at most 2,588,238
bytes (2,672,755 at `in_flight` 500).

| Load | Seconds | Runs | Longest run (events) | Longest take gap | Carried at most (bytes) | Pending peak | Batch min/median/max | Removal |
|---|---|---|---|---|---|---|---|---|
| `fail_5000` | 180 | 10 | 4,826 | 3.2 s | 142 | 100 | 1/1/1 | — |
| `fail_10000` | 359 | 20 | 4,865 | 3.2 s | 142 | 100 | 1/1/1 | — |
| `wait_5000` | 15 | 5 | 4,295 | 1.2 s | 224,192 | 43 | 1/1/1 | — |
| `in_flight_500_fail_5000` | 49 | 7 | 7,073 | 3.6 s | 142 | 500 | 1/1/1 | — |
| `index_fail_800` | 122 | 2 | 4,043 | 3.1 s | 57 | 20 | — | — |
| `waiting_fail_20000` | 1,305 | 40 | 4,877 | 3.3 s | 224,185 | 100 | 1/1/1 | 2.4 s |
| `waiting_ok_20000` | 645 | 20 | 4,394 | 1.1 s | 224,193 | 69 | 1/1/1 | 0.4 s |
| `removal_slow_5` | 21 | 1 | 1,654 | 5.0 s | — | 100 | 1/1/1 | 2.2 s |
| `removal_slow_120` | 361 | 1 | 1,186 | 120.0 s | — | 100 | 1/1/1 | 90.2 s |
| `removal_staggered_120` | 334 | 2 | 4,057 | 60.4 s | 142 | 100 | 1/1/1 | 0.2 s |

The ticket's acceptance case "5,000 waiting Documents triggered at once" cannot occur as
worded: under `max_waiting` 500 a run never holds 5,000 waiting Documents. Measured in its
place, `wait_5000` (5,000 Documents each on its own Resource, size 100, window 2 s) carried at
most 224,192 bytes (fewer than 500 Documents), peaked at 43 pending activities and failed no
workflow task.

What the cap costs: batching holds only while the Resources with waiting Documents times `size`
stays under `max_waiting`; past that the oldest batch starts with what it has. On both
20,000-over-1,000 loads (size 20, offers arriving round-robin across the Resources) every
generation covered one Document: 20,000 generations where full batches would make 1,000.

The columns:

- **Seconds**: wall time from the start of the first run to the end of the last.
- **Runs**: the runs of the chain, joined by continue-as-new.
- **Longest run (events)**: the most history events of one run.
- **Longest take gap**: the longest time between two `take` activities scheduled, over the whole
  chain by the events' UTC times. It includes a run's wait for its changes before it continues.
- **Carried at most (bytes)**: the most bytes of a continue-as-new input (the payloads' data);
  "—" for a load that never continued.
- **Pending peak**: the most pending activities of the running execution, read with
  `describe()` every half second; the take is one of them.
- **Batch min/median/max**: Documents per generation, counted on each generation's first attempt.
- **Removal**: seconds from deleting a Document written before the run to the fake showing it
  removed; "—" for a load without one.

## The cap's two options, measured on a prototype

The ticket's decision 5 compared two ways to bound the Documents waiting in batches on the
20,000-over-1,000 load (size 20, window 600 s), with a cap of 1,000 and the criterion fixed
beforehand: the longest gap between two takes and the injected removal's wait both clearly under
10 minutes, and the carried input under Temporal's 512 KB warning; if both options pass, the one
with the larger batches.
The numbers come from a prototype of the loop (`measure2.py`), not from this script; its
outputs are kept outside the repository with the ticket's evidence
(`~/archive/data-ingestion-325-evidence/465/phase2/m2_d5_*.log`).

| Option | Store | Finished | Seconds | Generations | Batch min/median/max | Longest take gap | Removal | Carried at most (bytes) |
|---|---|---|---|---|---|---|---|---|
| (a) stop taking at the cap until a window passes | fails | no (stopped at 1,500 s) | 1,500 | 2,000 | 1/1/2 | 599.7 s | 540.2 s | 449,330 |
| (a) | succeeds | no (stopped at 1,500 s) | 1,500 | 2,000 | 1/1/2 | 599.7 s | 540.3 s | 449,474 |
| (b) start the oldest batches early, cap 1,000 | fails | yes | 937 | 10,000 | 1/2/3 | 15.4 s | 0.2 s | 448,652 |
| (b), cap 1,000 | succeeds | yes | 635 | 10,000 | 1/2/3 | 1.6 s | 0.6 s | 448,727 |
| (b), cap 500 | fails | yes | 1,301 | 20,000 | 1/1/1 | 7.3 s | 2.8 s | 224,222 |
| (b), cap 500 | succeeds | yes | 643 | 20,000 | 1/1/1 | 1.7 s | 0.6 s | 224,226 |

The rows come from these files: (a) fails, the first line of `m2_d5_a_fail.log`; (a) succeeds,
`m2_d5_a_ok.log`; (b) cap 1,000 fails, the first line of `m2_d5_b_fail.log`; (b) cap 1,000
succeeds, `m2_d5_b_ok.log`; cap 500, both lines of `m2_d5_b500.log`. Two cases ran a second
time, side by side with the failing load, and are not in the table: (a) succeeds, the second
line of `m2_d5_a_fail.log` (stopped at 1,500 s, 2,000 generations, gap 599.8 s, removal 540.2 s,
449,574 bytes); (b) cap 1,000 succeeds, the second line of `m2_d5_b_fail.log` (936 s, 10,000
generations, gap 14.3 s, removal 0.2 s, 448,655 bytes).

(a) fails the criterion (a 599.7 s gap, a 540 s removal); (b) passes and was chosen. The default is 500 because 1,000 carried 448,652 bytes (438 KiB), close to the
512 KiB warning with longer identifiers (below). Without any cap the same load carried
2,218,222 bytes into continue-as-new, past the 2 MiB limit: TMPRL1103, the run stuck.

## Taking by room, before and after

Before, the loop took 50 and took again only once all it had taken had started; after, it takes
no more than there are free slots. The same three removal loads, on the prototype before
(`m2_d3_*.json` beside the logs above) and with this script after:

| Store | Removal before | Removal after |
|---|---|---|
| 5 s per write | 2.2 s | 2.2 s |
| 120 s per write | 90.1 s | 90.2 s |
| 60 to 120 s per write | 36.1 s | 0.2 s |

When every write takes as long, the slots free together and both ways take at the same moment;
when they differ, the old way waited for the slowest of the previous take to start.

## The carried input with the longest identifiers

[carried_size.py](carried_size.py) encodes the input of a run carrying 499 waiting Documents
(the most under `max_waiting` 500) with a 200-character key, the API's limit, and the
platform's identifier forms. temporalio's JSON converter writes a non-ASCII character as
`\uXXXX` (6 bytes) and one outside the Basic Multilingual Plane as a surrogate pair (12 bytes):

| Key | Bytes | Against Temporal's limits |
|---|---|---|
| 200 ASCII characters | 300,541 (293.5 KiB) | under the 512 KiB warning |
| 200 CJK characters | 799,541 (780.8 KiB) | over the warning, under the 2 MiB error |
| 200 characters outside the BMP | 1,398,341 (1.33 MiB) | over the warning, under the 2 MiB error |

Per waiting Document that is about 400 bytes plus the `resource_id`'s JSON bytes.

## Prototype numbers the owner guide quotes

Kept outside the repository with the ticket's evidence, under
`~/archive/data-ingestion-325-evidence/`:

- `in_flight` 500 with 5,000 Documents waiting at once (`465/measure_proto_sweep2.log`, loads
  `wiki-wait:5000:500:events:4000` and `…:flag:8000`): in each of the two runs of the load, two
  of its four runs had two `FORCE_CLOSE_COMMAND` workflow tasks; at `in_flight` 100
  (`wiki-wait:5000:100:*`, `wiki-fail:5000:100:*`) none.
- The stuck run (`459/stuck_history.json`, its input `events` 8,000): Temporal's suggestion first
  held at event 4,833 with 4,197,934 bytes of history; 2,001 activities pending at the most; the
  three workflow tasks where the suggestion first held were force-closed.
- Forcing a close on the task where the suggestion turns true, with a slowed worker
  (`465/phase2/probe_flip.py`, `probe_flip.log`): 6 tries, 24 runs, 87 forced closes, 7 of them
  on that task; every run replayed.
- The stuck load rerun seven times (`465/repro_stuck1.log` to `repro_stuck7.log`): 44 forced
  closes, no nondeterminism.
- One forced close at `in_flight` 100 when 100 writes of 120 s ended together, on the prototype
  that took 50 at a time (`465/phase2/m2_d3.log`, `d3_before_120`).
