# #465: the example owners' flow control, measured

[measure.py](measure.py) ran on 2026-12-08 on a Mac, against `examples/per_resource.py` and
`examples/per_document.py` as committed, with the Temporal CLI 1.9.1 dev server (Server 1.32.0,
its defaults: 2,000 pending activities, a suggestion to continue as new at 4,096 events or 4 MiB)
and temporalio 1.34.0. The loads ran in three processes side by side, each with its own dev
server (`--out`), and were merged into [evidence.json](evidence.json); the docstring says how
each is built.

```sh
.venv/bin/python docs/validation/465/measure.py            # every load, about an hour
.venv/bin/python docs/validation/465/measure.py fail_5000  # one
```

All checks held for every load: finished, every run replayed with `Replayer`, no failed
workflow task, the longest run at most 10,240 events, pending activities at most `in_flight` + 1
(20 for `per_document`), the carried input under 512 KB, and for a load with an injected removal,
its wait and the longest gap between two takes under 10 minutes. At every one of the 98
continue-as-new points the count (`events` 4,000) turned true before Temporal's suggestion; the
history then held at most 2.7 MB.

| Load | Seconds | Runs | Longest run (events) | Longest take gap | Carried at most | Pending peak | Removal |
|---|---|---|---|---|---|---|---|
| `fail_5000` | 180 | 10 | 4,880 | 3.2 s | 139 bytes | 100 | |
| `fail_10000` | 360 | 20 | 4,850 | 3.2 s | 139 bytes | 100 | |
| `wait_5000` | 15 | 5 | 4,346 | 1.0 s | 219 KB | 70 | |
| `in_flight_500_fail_5000` | 49 | 7 | 6,050 | 3.4 s | 139 bytes | 500 | |
| `index_fail_800` | 122 | 2 | 4,043 | 3.1 s | 57 bytes | 20 | |
| `waiting_fail_20000` | 1,306 | 40 | 4,901 | 3.3 s | 219 KB | 100 | 2.4 s |
| `waiting_ok_20000` | 645 | 20 | 4,358 | 1.1 s | 219 KB | 85 | 0.4 s |
| `removal_slow_5` | 21 | 1 | 1,744 | 5.0 s | | 100 | 2.2 s |
| `removal_slow_120` | 361 | 1 | 1,207 | 120.0 s | | 100 | 90.2 s |
| `removal_staggered_120` | 328 | 2 | 4,029 | 60.6 s | 139 bytes | 100 | 0.8 s |

Measured on prototypes of the loop, not by this script (the scripts and logs are kept outside
the repository with the ticket's evidence):

- Without `max_waiting`, `waiting_fail_20000` carried 2,218,222 bytes into continue-as-new, past the
  2 MB payload limit: TMPRL1103, the run stuck.
- Stopping the take at the cap instead of starting the oldest batches early: not finished in
  25 minutes (2,000 of the 20,000 Documents), longest take gap 599.7 s, removal 540 s.
- A cap of 1,000 instead of 500 carried 438 KB.
- Taking 50 and pausing until all taken had started, instead of taking by room: the removal
  waited 2.2 s, 90.1 s and 36.1 s on the three removal loads.
