# #414: from a delete call to "not found" and to `enforced`, on the handoff

[timing.py](timing.py) ran on 2026-12-07 (2026-12-06 UTC) on a Mac, with PostgreSQL 17.10 in
Docker Desktop. The platform API ran under uvicorn on its own port (18414; the script stops before
anything when the port is taken). The reference projection ran as its process does
(`Projection.run`: 4 workers, a 1-second pause after an empty pull) over `HandoffClient` on that
port, and the query app answered over ASGI for a user who may read `s1/hr-all` and `s2/hr-all`.
The api, the four workers, the query app and the poller share one event loop. 20 Documents of
Source `s1` were accepted, written and found. Then, one at a time, each was deleted by calling
`kp_admission.deletion.delete` (the function, not the HTTP route), and from its return three
moments were polled every 10 ms: the query no longer finds it; its `retrieval` handoff record is
acknowledged as a removal and not possibly held; an `enforce` run, called back to back, marks it
`enforced`. Each moment is stamped when its check returns, so a reading includes that check's own
query or run. Every wait is bounded by the 10-minute target.

```sh
.venv/bin/python docs/validation/414/timing.py
```

All 6 checks passed. The readings are in [evidence.json](evidence.json).

| From the delete call's return to | p50 | max | min |
|---|---|---|---|
| the query no longer finds it (20) | 0.496 s | 0.745 s | 0.279 s |
| its removal acknowledged (20) | 0.496 s | 0.745 s | 0.279 s |
| `enforced`, `enforce` run back to back (20) | 0.5 s | 0.75 s | 0.283 s |

**The maximum is not a bound.** Each delete was issued right after the previous one was judged,
so the samples are phase-locked to the workers' pause after an empty pull. A delete at a random
moment can wait up to about one pause (1 s) longer than these readings.

**Negative control.** One Document of Source `s2`, whose Knowledge Profile names `retrieval` and
`wiki`. A `wiki` client took and confirmed its write and never reported. After its deletion the
reference projection removed it and the query stopped finding it, but `wiki`'s record stayed
possibly held: the deletion stayed `applied`, and an `enforce` run dated 11 minutes later left the
gauge at `held` 1, `silent` 0, `reset` 0. A judgment that ignored the other projection, or one
that read the reference projection alone, fails this check.

## What this settles

- **The pull's pause is the time.** After an empty pull a worker waits up to 1 second, so the
  removal offer waits up to that long to be taken; confirm, the store's delete and `done` take
  milliseconds. The query stops finding the Document when the store's delete commits, just before
  `done` is acknowledged, so the first two rows differ by the report only, within the 10 ms poll.
- **`enforced` follows the acknowledgement at the judgment's next run.** Called back to back, the
  run adds milliseconds (p50 4 ms over the acknowledgement here); in a deployment the CronJob's
  schedule (every minute) adds up to one interval.
- **These are not cluster numbers.** One process, one event loop, one database, no network between
  pods. The SIT runs (#99) measure in the cluster. [#279's reading](../279/README.md) measured the
  old protocol (a 1-second feed poll, p50 1.0 s to "not found").
