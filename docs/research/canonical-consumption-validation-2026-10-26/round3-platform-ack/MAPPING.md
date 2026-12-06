# Round 3 — rule mapping (#406)

Round 3 models a different protocol from round 2: the platform keeps, for each
projection and Document, what the projection last acknowledged, and offers
again what is not acknowledged. The rulings it carries out are on
[#325](https://github.com/davidlinnnn/data-ingestion/issues/325); the ten
mechanism rules it tests are in
[#406's rules comment](https://github.com/davidlinnnn/data-ingestion/issues/406#issuecomment-7455831896).
`model.py` is new code. It imports round 2's `workload` generator and
`FAMILIES` and nothing else; no round-2 file is edited.

This is a prototype. The mapping is written before the full batches so that a
reader can check what each batch can and cannot show.

## What the model contains

- **Platform**: one record per (projection, Document, Resource) with a target
  (derived), a sequence number, the last confirmed write, the last accepted
  acknowledgement and at most one open offer. Per projection: a restore epoch.
- **Projection side**: two workers per projection that pull, a store with one
  or two copies, and no other state that survives a crash. `retrieval` works
  one Document at a time with no coordination between its workers. `wiki`
  queues offers per page (the page of a Document is its round-2 family within
  a Resource), runs one generation per page at a time, and publishes a page
  whole from what the run read when it began.
- **Not modelled**: the Change Feed, cursors, feed retention, `fact_version`,
  heartbeats, digests, repair views, Builds as a platform concept, switch
  gates, backfill reports, tombstone expiry.

## Rules → implementation

| Rule (item in the rules comment) | Function(s) in `model.py` |
|---|---|
| Target is derived by the platform from the current revision, deletion, block, withdrawal, Knowledge Profile and Resource binding (E5) | `desired`, `retarget` |
| A target change gives the record the next sequence number; an offer not yet confirmed dies with it (items 1, 7) | `bump` |
| Owed = not settled, and the target is a revision or the record may hold content (B4) | `settled`, `held`, `owed` |
| Pull lists what is owed, removals, then daily changes, then bulk work; no position (item 10, C5) | `pull`, `offerable`, `RANK` |
| A pull is one atomic selection; a record has at most one open offer (item 8, E3) | `pull` (one event), `rec['lease']` |
| The wait is `ACK_WAIT`; "still working" resets it; no total cap (item 2, B5) | `pull`, `extend`, `expire` |
| Confirm before every store write: fresh sequence and epoch, not already settled, no other write in progress; go opens `WRITE_WINDOW` and records "may hold" (item 7, A4) | `confirm`, `fresh` |
| A go under an expired offer is still a go when nothing changed (item 8) | `confirm` (no check of the offer's deadline) |
| A removal, like any offer, is not made while a write is in progress on the record (item 7) | `offerable` (`lease is not None`) |
| The owner abandons a confirmed write that has not landed in the window | `land` (`writes_abandoned_past_window`) |
| Acknowledgement accepted only with a larger sequence number; equal is a duplicate (item 1) | `receive` |
| Deletion judgment reads only "may hold": false until a write is confirmed, false again once the removal that was last confirmed is acknowledged | `held`, `enforced` |
| Unsuccessful close (failure report or silent expiry) backs off `BACKOFF_BASE × 2^(k−1)` to a cap, shorter for removals; no count limit; alert at `ALERT_K` (item 3, B6) | `close` |
| Declared restore: new epoch, every record of the projection becomes "may hold, acknowledgement lost, next sequence"; reports of an earlier epoch are rejected (item 4, B3′) | `declare_restore`, `receive`, `fresh` |
| A go given before the declaration keeps its write window: the record is not offered until the window closes, and that write's report is rejected by its epoch. **Added after the mapping review**; the rules comment did not say it | `declare_restore` (a `writing` offer survives), `offerable` |
| The deletion judgment waits per record until it is acknowledged again (reading F5 of B3′) | `declare_restore` (`confirmed='unknown'`), `held` |
| Declared redo: next sequence for every record with a revision target, bulk class, the offer says "redo"; acknowledgements stay (item 4, C6) | `declare_redo`, `start_run` (`tok['redo']` prevents the skip) |
| Redo progress (item 5). The preview is a count query and is not exercised: `declare_redo` returns the count it changed and nothing reads it | `redo_remaining` |
| Reports for several Documents; a run acknowledges what it wrote, reports what failed (item 6, D1, D1′) | `finish` (per-token confirm), `land` (per-token ack), `void_run` |
| A repeated offer costs one read (A2) | `start_run` (`skips_by_one_read`: every copy already holds the target) |
| The handler writes every copy the team holds before it acknowledges (C0) | `land` (loop over `copies`) |
| A second copy is the team's own; it is filled by a declared redo; the team changes over when the redo has no record left | `action`: `build`, `switch`, `switch_back`, `retire` |
| A removal does not wait for a batch (D3) | `deliver` |
| The owner runs one generation per page at a time, and a removal takes its turn with that page's runs | `start_run` (`locked`) |
| A projection is retired only by a declaration (item 9) | `retire_projection` |
| What a Source sees is computed from revisions, not sequence numbers (ADR-0017, C6) | `row` |
| Report transport: an outbox with retries for `RETRY_LIFETIME`, then nothing; the platform offers again | `send`, `outbox`, `arrive` |

**In the rules comment and not in the model.** The 24-hour alert of item 2;
the alert for a projection that has stopped pulling; the closing of a restored
projection's query side (S1's store predicate does not look at it; reversals
during the pass are counted as gated flips); a separate wait for removals;
`skipped` reports; metadata-only changes. The model never removes a record,
except at a declared retirement: every result assumes that records, including
those of removed Documents, are kept (main-line input 3).

**Not carried out in the model, on purpose.** The rules comment's item 6 asks a
publish to list the Documents whose old content it carries. The model's
platform does not receive or check such a list. The honest owner in the model
relies on the row "one generation per page at a time, and a removal takes its
turn" instead. `N-wback` removes that owner behaviour. The batches therefore
show whether the owner obligation alone is enough; they do not show the
platform check.

## Parameters

| Choice | Value | Why |
|---|---|---|
| Population | eight Documents, two Sources, two Resources, two projections; pages are the round-2 families | round 2 |
| `ACK_WAIT` | 60 ticks | below the slow attempt (25–85), so silent expiry occurs in most seeds |
| `WRITE_WINDOW` | 45 ticks | above the longest post-confirm delay (40), so a late landing needs a frozen worker |
| Backoff | base 4, cap 64, removal cap 16, alert at the 5th | scaled to the tick sizes above |
| Work delay, failure | 1–9, or 15% 25–85; 12% fails | round 2's attempt |
| Post-confirm delay, write failure | 1–6, or 15% 15–40; 12% fails | round 2's post-register |
| Wiki batch wait | 1–9, or 15% 25–85; no "still working" while queued | makes the queue outlast the wait in some seeds (D3) |
| Wiki "still working" | every 30 ticks while a run is generating | B5 |
| Reports | outbox 1–4; 1–3 copies; delay 1–40 or 10% 90–180; 12% receive retry; given up after 90 | round 2's delta transport |
| Crash | every in-flight run, queue, page lock and unsent report of the projection is lost; the store survives | stronger than round 2, which kept attempt retries |
| Liveness loss | the projection's workers are frozen until it ends; pending worker events resume then | round 2's hold |
| Pause | no pull until it ends; work in flight continues | round 2 |
| Bound / quiescence | 30,000 events; quiescent = the event queue is empty | round 2 |

The platform side does not poll. A pull is scheduled only when a record can be
offered (`wake`), so an empty queue means nothing is owed, no offer is open
and no report is in flight. Two owner-side retries are timers: a wiki run that
finds its page busy tries again after 2 ticks, and the team's `switch` tries
again every 5 ticks while its redo has records left. A redo that never ends
therefore shows as UNKNOWN (the pending `switch` is a workload action), not as
L0; neither is a PASS.

## Round-2 workload actions → meaning here

The action lists are round 2's, unchanged; the workload hash covers them.

| Action | Meaning in round 3 |
|---|---|
| `source_update`, `method_refresh`, `rollback` | the current revision changes; `rollback` returns to an earlier value (the A→B→A case) |
| `delete` | permanent; S1 and L5 follow it |
| `withdraw`, `block` | the target becomes "none" and later a revision again |
| `rebind` | the old Resource's record gets target "none", the new one's a revision |
| `profile` | the Source adds or removes `wiki`; added Documents are bulk work (E4) |
| `build` | the team adds a second copy and declares a redo (C0, C6) |
| `switch` | the team serves from the second copy once `redo_remaining` is 0; it retries every 5 ticks until then |
| `switch_back` | the team serves from the first copy again |
| `retire` | the team drops the copy it does not serve, if it has changed over |
| `pause`, `liveness_loss`, `crash` | as in Parameters |
| `rewind` (W-rewind) | the platform's sequence number, `confirmed` and `acked` of every `retrieval` record go back to their values at the first boundary at or after t=200; then, in the same event, the restore is declared for `retrieval` |
| `silent_rewind` (W-drift) | the same rewind, no declaration |

The rewind takes back what the platform recorded about one projection. Stores,
Documents and their bindings, the restore epoch and open offers do not go
back. Round 2's rewind left the projection's counter alone; here the sequence
number is the platform's own data, so it goes back with the record, and a
token issued before the rewind can carry the same number as one issued after
it. That is what the restore epoch is for (`EPOCH`, `N-epoch`). A
whole-database restore, which also loses Documents and bindings, is a
different workload and is not covered.

**The declared W-rewind is a weak test of the declaration.** The rewind is the
last action of every seed (t=500), so no deletion or update follows it and few
records have an open offer. A third main group therefore adds a declared
restore in the middle of W-real: at t = 60 + (37 × seed) mod 240 the records
of `retrieval` (even seeds) or `wiki` (odd seeds) go back to their values at
half that time and the restore is declared. This event is not a workload
action, so the W-real hash still describes the action list; the group is
reported under its own name.

**Undeclared W-rewind and W-drift are the same run.** In round 2 the two
workloads differ only in the announcement. Here "W-rewind without the
declaration" (`declare=False`) and W-drift execute identical transitions; only
the workload name and hash differ. Both are run and `verify.py` asserts that
their per-seed outcomes are equal.

## Invariants → predicates

| Round 2 | Round 3 predicate | When |
|---|---|---|
| S1 | deleted(D) ∧ judged(D) ⇒ no copy of any live projection's store contains D, where judged(D) = no record of D is `held` | every event boundary (`safety`) |
| S1 flip-back | deleted(D) ∧ judged before ∧ not judged now. Counted as `restore_gate_flips` when every record that now holds D is in a declared restore; otherwise `fact_based_flip_backs` and the run fails `S1_flipback` | every boundary |
| S7 | Replaced by B2 and not a separate predicate: a silent projection's held Documents are unjudged by the definition of judged; S1 checks the store side. `judged_while_a_projection_is_silent` counts judgments made while some projection is paused or frozen (expected > 0). The fixed scenario `B2-silent-projection` asserts both halves | boundary metric; scenario |
| L0 | the event bound is hit after the last workload action with no workload action left in the queue | bound |
| L1 | every copy of every live projection equals the desired map | quiescence |
| L2 | every copy equals the platform's acknowledged view: {record → acknowledged revision} over records whose accepted acknowledgement is a write | quiescence |
| L3, L4 | `Lq`: no record is owed, has an open offer, is in a declared restore or has a redo outstanding | quiescence |
| L5 | every deleted or withdrawn Document is judged; every moved-out (Document, Resource) record is not held | quiescence |

Metrics that never fail a run: `late_ineligible` and `late_revision` (a
confirmed write that lands after its target changed; round 2's S2 and S3
landings), `work_repeats` (costly work run more than once for one record and
sequence), `writes_abandoned_past_window`, offer latency per class with and
without a redo in progress, and the time from a deletion to its judgment.

A run is PASS when it has no violation and reached quiescence, FAIL when it has
a violation, UNKNOWN when it hit the bound otherwise. For the two undeclared
workloads the report lists convergence and exposure and gives no pass verdict.

## Fault → what is expected to absorb it

| Fault | Mechanism |
|---|---|
| Delayed, duplicated, reordered reports | sequence comparison in `receive` |
| Lost report, SDK gives up | expiry, new offer, skip by one read |
| Crash before the store write (A2) | expiry, new offer, the work is done once more |
| Crash after the store write | expiry, new offer, skip by one read |
| Slow or silent worker past its wait | new offer to another worker; `confirm` lets one of them write |
| Failed attempt or failed store write | failure report, backoff, new offer |
| Target changes while work is in flight | `confirm` answers stale; a write already confirmed lands and is superseded by the next offer |
| Liveness loss after a go | the write is abandoned once the window has passed |
| Projection away for long | nothing expires on the platform; its owed records wait |
| Batch queue outlasts the wait | new offer joins the same queue; the newest token per record is used |
| Declared rewind of the platform's records | epoch change, every record offered again |
| Undeclared rewind | no mechanism is claimed; the comparison of sequence numbers re-offers what changed after the rewind point. Exposure is measured |

## Positive controls → mutation and where it must fail

Each control changes one rule. It is run on its fixed scenarios, where the
named invariant must fail, and on W-real for information.

| Control | Mutation | Must fail in | Invariant |
|---|---|---|---|
| `N-order` | every acknowledgement of the current epoch replaces the record's acknowledgement, whatever its sequence number (arrival order) | `SC19` | `S1_flipback` |
| `N-rev` | no sequence number: freshness, settlement and "may hold" compare revisions and actions only | `ABA` | `L2` |
| `N-reg` | no registration: "may hold" is true only after an acknowledged write | `SC15` | `S1` |
| `N-reoffer` | a record is offered once per sequence number and never again | `NC2`, `SC22`, `B4-lost-ack` | `L5`, `Lq`, `Lq` |
| `D-only` | no confirm call. This removes four things together: the registration at the write (the offer registers instead), the currency check, the one-writer answer and the window. A target change revokes the offer and the removal is offered at once | `SC23` (isolates when the registration happens), `C0-late-write` (nothing is asked before a late write) | `S1` |
| `N-epoch` | the restore epoch is ignored in `fresh` and `receive` | `EPOCH` | `L5` |
| `N-window` | the owner lets a confirmed write land after the window | `WINDOW` | `S1` |
| `N-wback` | the wiki's removal does not take its turn with the page's runs | `SC18` | `S1` |

`N-order` is expected to PASS `ABA`: an old acknowledgement accepted out of
order leaves the record unsettled, and the next offer repairs it. The ticket's
three required controls are `N-order` with `N-rev` (ordering), `N-reg`
(registration) and `N-reoffer` (new offers). `D-only` is the design the main
line inferred ("the offer serves as the registration"); it is run as a
comparison, on all 1,000 W-real seeds. Its W-real counts mix all four missing
parts and say nothing about any one of them.

## Fixed scenarios

Schedules are in `scenarios.py`. A scenario passes when the observed violation
set matches (empty for `P`) and every listed observation holds. Scripted runs
use the minimum of every delay range and no random fault.

| ID | Schedule | Expected for `P` and required observations |
|---|---|---|
| SC15 | new Document confirmed and written t=10; deleted t=11; write ack arrives t=12; removal | PASS; not judged before the removal is acknowledged |
| SC16 | `retrieval` paused t=1..100; D deleted t=10 | PASS; not judged before t=100, judged after. Feed retention does not exist; the pause is what remains of the scenario |
| SC18 | page {d0, d2}; d2 regenerates t=12..17; d0 deleted t=13 | PASS; the removal waits for the run; d2 is published |
| SC19 | write ack delayed 125 ticks; D deleted and its removal acknowledged meanwhile | PASS; the old ack is ignored (1). No tombstone expiry exists |
| SC20r | revision written and acknowledged; platform records rewound at t=20, declared | PASS; one declaration |
| SC20u | the same, undeclared | **L2**: the record goes back to "revision 1 acknowledged, nothing owed" while the store holds revision 50, and nothing offers it again. Before the mapping review the rewind left sequence numbers alone and this cell expected PASS; with the sequence number going back, an undeclared restore is not healed. B3′ requires the declaration |
| NC2 | revision written and acknowledged; D deleted, the removal's ack lost; an older write ack arrives at t=14 | PASS; the removal is offered twice; the old ack is ignored (1) |
| SC21 | d0 confirmed t≈12, lands 5 ticks later; d2 withdrawn and removed in between | PASS. The repair view and its sweep do not exist; what remains is a confirmed write overtaken by another record's change |
| SC22 | wiki page written, crash before any ack is sent | PASS; costly work once, one skip by one read |
| SC23 | new Document confirmed t=10; deleted t=12; write lands t=18 | PASS; one late landing; judged at the end |
| SC24 | — | not applicable: no repair view and no view transfer |
| A2-crash | work done, crash before the store write | PASS; work run twice, one commit |
| B4-lost-ack | write lands, ack lost | PASS; offered twice, work once |
| B5-long | wiki generation of 4 × `ACK_WAIT` with "still working" | PASS; offered once; ≥ 4 extensions |
| B5-silent | the same length, no report | PASS; offered twice; one commit; the silent worker is answered "done" |
| B6-never-succeeds | d0 always fails; d2 updated at t=40; one offer per pull; horizon t=600 | no violation; gaps between d0's offers never shrink and grow; d2 offered at t=41 and served; d0's row `failed`; one alert |
| B2-silent-projection | wiki never pulls; d0 is held by wiki, d2 is owed to wiki and was never written; both deleted t=10; wiki retired by declaration t=300; horizon t=400 | no violation; between t=30 and t=300 d2 is judged and d0 is not; d0 judged after the retirement |
| B2-offered-never-written | new Document offered t=9, work of 30 ticks; deleted t=12 | PASS; judged at t=12; the worker is answered stale; never stored |
| B3-projection-restore | d0 deleted and judged; d2 written with its ack delayed; store restored to its backup and the restore declared t=40, in one event | PASS; the pre-restore ack is rejected (1); d0's reversal is a gated flip (1); the restored copy of d0 is removed |
| RESTORE-in-window | go at t=12 for a write that lands at t=42; restore declared t=14; D deleted t=15 | PASS; the removal is not offered before the window closes; the write's ack is rejected (1); judged at the end |
| RESTORE-then-delete | restore declared t=10; d2 deleted t=11; one offer per pull | PASS; d2's removal is the first offer; never judged while stored |
| EPOCH | two revisions written, the second's ack delayed; rewind and declaration t=20 (the record's sequence number goes back); D deleted t=21, which gives the removal the number the delayed ack carries | PASS; the delayed ack is rejected (1); judged |
| C6-redo | redo declared t=10; d2 updated t=11; d4 deleted t=12; one offer per pull | PASS; rows of d0 and d6 stay `serving` at every boundary; the offers are exactly d2 daily, d4 removal, d0 bulk, d6 bulk; each surviving Document reprocessed exactly once; no skip |
| C0-two-copies | two copies; the write lands on the first, then crash | PASS; never acknowledged while a copy lacks the revision; second attempt writes both |
| C0-late-write | worker silent for 100 ticks; another worker writes; D deleted t=80 and judged; first worker then reaches the write | PASS; the late worker is answered stale (1) |
| D1-partial | wiki run of d0 and d2; d0 fails; the owner publishes the rest | PASS; the page shows d2 new beside d0 old; d0 is never acknowledged while the page lacks it |
| D1-void | the same; the owner voids the run | PASS; one void run; neither acknowledged until a later run |
| D3-batch | wiki batch wait of `ACK_WAIT` + 40, no report | PASS; offered twice; generated once |
| D3-removal | wiki batch wait of 50; d2 updated t=10 and queued; d0 deleted t=20 | PASS; d0 is judged by t=40, while d2 still waits in the batch |
| E3-two-workers | first holder silent for 72 ticks; the record is offered again and the second holder is confirmed; the first asks during the second's window | PASS; one busy answer; one commit. Two pulls at the same instant are one platform event each in the model, so "two workers pull at once" reduces to this race |
| REBIND | d0 moved r0 → r1 | PASS; one removal and one write offered; store holds only (d0, r1) |
| ABA | A→B→A with the first A's ack delayed 101 ticks | PASS; the late ack is ignored (1) |
| WINDOW | a confirmed write would land `WRITE_WINDOW` + 15 after the go; D deleted t=20 | PASS; the write is abandoned; judged |

## Batches (not run until this mapping is reviewed)

| Group | Variant | Workload | Seeds |
|---|---|---|---|
| main | `P` | W-real | 0–999 |
| main | `P` | W-rewind, declared | 0–999 |
| main | `P` | W-real with a declared restore mid-workload | 0–999 |
| measured | `P` | W-rewind, undeclared | 0–999 |
| measured | `P` | W-drift | 0–999 |
| comparison | `D-only` | W-real | 0–999 |
| controls | `N-order`, `N-rev`, `N-reg`, `N-reoffer`, `N-window`, `N-wback` | W-real | 0–999 |
| controls | `N-epoch` | W-real with a declared restore mid-workload | 0–999 |

## Limits known before the run

- One tick has no unit. The values of `ACK_WAIT`, `WRITE_WINDOW` and the
  backoff are sized against the model's delays, not against production times.
- A go, an offer and a report's receipt are single events on the platform. The
  model does not test the database statement that makes each atomic.
- `confirm` is a call that cannot be lost or delayed in the model.
- A Document change and the change of every record's target are one event. If
  the platform derives targets later (a tailer), a Document deleted before its
  record catches up could be judged while a worker still holds a fresh token
  and gets a go. The implementation must either change the records in the
  Document's transaction or make the judgment wait for the tailer.
- A store write is one event: across the copies, across a page, and together
  with the window check, which uses the platform's clock.
- A store restore and its declaration are one event.
- The wiki's page queue and its one-run-per-page rule are shared by its two
  workers. That is coordination inside the owner, which `retrieval` does not
  have.
- Skips (`skipped` reports) and metadata-only changes are not modelled.
- The alert for a projection that has stopped pulling is not modelled as a
  timer; `B2-silent-projection` checks the judgments only.
- A platform restore that also loses Documents, bindings, sequence numbers or
  the epoch is outside the rewind's scope.
- The wiki's page is two Documents at most.
