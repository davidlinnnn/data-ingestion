# Round 4 (#478): an offer kept alive across a newer Source Revision

PROTOTYPE, 2026-12-08. Not merged; the branch is archived as a tag. This report was written by the
main-line session from the simulation author's results and an independent review of the model;
every table below is the output of `python3 -B tables.py` in this folder.

## Question

A projection takes a Document and works on it for tens of minutes. A newer Source Revision of the
same Document is accepted before the projection's `confirm`. Today (admission specification §7.4
Confirmations, ADR-0018 F1) the unconfirmed offer ends at that raise and the `confirm` answers
`discard`. The proposed rule (`K`) keeps the offer alive across exactly that kind of raise. Does it
hold in the model that #406 used to settle the handoff protocol (`../round3-platform-ack/`)?

## Verdict: holds, with conditions

1. Under `K` no older write leaves the store behind what the platform has acknowledged: 0 store
   regressions over 1,152 kept writes let through per 1,000 seeds of W-real (and of the declared
   W-rewind, the mid-run restore and the all-slow stress group), 183 of 183 fixed-scenario cells as
   expected, and 0 cases of the reviewer's per-step check (below) in 4 workloads x 1,000 seeds.
2. The three controls fail as they must: a kept token let through after its offer ended (`K-late`)
   fails L2; no hold end (`K-nohold`) starves the newer revision (L0, fixed scenario KEPT-hung); an
   offer kept across a raise to "nothing" (`K-delete`) fails S1_flipback.
3. What carries the safety is the write window (F1) together with "no write of a higher `seq` has
   been let through, and the record has not been offered at a higher `seq`, since the token's
   offer". The liveness of the kept offer is how the platform knows the second part, and it also
   carries "no other raise since" (reviewer's scenario X5). The later-Source-Revision test carries
   no safety in this model (`K-anyrev` passes everything): which raises keep an offer is a product
   choice.
4. The hold must exceed the time from the first keeping raise to the owner's `confirm`. Its worst
   case is the time from `take` to `confirm`: the owner's start-up or queueing delay plus one
   processing T. "Hold at least T" (the design page) is not enough.
5. A removal never waits behind an unconfirmed kept offer. It can wait one write window longer than
   today, behind a kept write that was let through (`K` opens windows today's rule refuses).

**How strong the evidence is.** The 1,000-seed PASS counts are weak evidence for this question: the
random workloads barely see the hazard (the control `K-late` makes 590 late `go` answers on W-real
and fails L2 in 3 seeds; an unfenced leak in the instant before the newer take fails L2 in none).
The result rests on the `store_regressions` count, the fixed scenarios, and the reviewer's
per-step check, not on the PASS columns.

## The model change (`kept.py`)

`Kept(Sim)` subclasses round 3's model; round 2 and round 3 are untouched. With no rule it takes the
same transitions as `Sim` (`identity.py`: the three declared groups' raw records are byte-identical
to round 3's; the two undeclared groups differ only by the added measurement).

- **At the raise** (`keeps`, `bump`): an unconfirmed offer that is not past its due time is kept
  when the record's old and new targets are both revisions and the new one's Source Revision is
  later. A refresh keeps the Source Revision, so it ends the offer; so does a rollback to an earlier
  revision. (The model's second rollback, forward to the later revision, keeps it by the letter of
  the rule: 102 of 3,244 kept raises on W-real. The model's rollback has no counterpart in the
  platform.)
- **The hold**: hold end = the first keeping raise + `HOLD` (= the wait, 60 ticks); the due time is
  capped there. `working` on a kept offer never moves the due time past the hold end and stores no
  stage.
- **`confirm`** for a lower `seq`: `go` only when the token is the record's live kept offer (same
  lease and own `seq`, offered, before its due time and its hold end) and the target is a revision.
- **The newer target** is offered when the kept offer ends: its acknowledgement, `failed`, silence,
  the hold end, or the end of its write window. No failure is counted against the newer target and
  no backoff is applied.

Choices in the code that the design page does not make:

- A kept token whose `seq` is already acknowledged gets `done`, and that ends the kept offer
  (fired twice on W-real).
- A kept write window that runs out, and a `failed` on a kept writing lease, close without a
  backoff (round 3 counts them as unsuccessful).
- `failed` drops the write window (inherited from round 3; the specification keeps the window open
  after `failed`, which is the safer of the two, and offers the newer revision later).
- In the page scenarios, an owner whose page run is discarded reports `failed` for its kept tokens
  instead of carrying them into the next run.

Controls and probe: `K-late`, `K-nohold`, `K-delete`; `K-anyrev` (every revision-to-revision raise
keeps the offer); round 3's controls combined with the rule as `K/<variant>`.

## Where the model and today's §7.4 differ

None was brought up to date; none can change whether the rule is safe.

| Point | Model | Specification on `dev` |
|---|---|---|
| Waits | one wait, 60 ticks | `wait_s` 1800 s, `removal_wait_s` 120 s (a removal is never kept) |
| Window against wait | 45 against 60 | 60 to 300 s against 1800 s |
| Retry intervals | scaled down | 30 s doubling to 1 h |
| Redo | raises every record at once | walks the Documents; the raise keeps the target, so it ends a kept offer under the Source Revision test |
| Reset | raises the epoch and `seq` | mints a generation; the kept token is refused either way |
| `failed` after `write` | closes the window | keeps the window open |
| `done` that was not let through | taken | refused (`UNCONFIRMED`) |
| Another worker's window | `busy` | `discard` |

Not expressible in the model: `skipped`; a `confirm` answer lost and asked again inside the window;
`410 CONTENT_NOT_RETAINED`; the row a Source sees (`stage`, `progress`, `PROGRESS_STALLED`,
`ready_stale`); a platform database restore's hold. The reviewer judged that none of these can
reverse the safety answer; the re-ask and `failed` affect latency only.

## Reproduction

Round 3's 13 groups were rerun with round 3's unchanged `model.py`, 1,000 seeds each, with
`/usr/bin/python3` 3.9.6 and `-B`: all 13 raw files are byte-identical to the hashes in round 3's
`metadata.json`, and all 44 cells of round 3's `EXPECTED` match. The reviewer reran seeds 0 to 99 of
the three main groups, for round 3 and for `K`: 100 of 100 rows byte-identical each, and every
archived file matches its SHA-256.

## Tables (`python3 -B tables.py`)

### Groups (seeds 0 to 999 each)

| Group | Variant | Workload | PASS | FAIL | UNKNOWN | Seeds failing, by invariant | Kept offers | Kept writes let through | Store regressions | Late go after the kept offer ended |
|---|---|---|---|---|---|---|---|---|---|---|
| P_W-real | P | W-real | 1000 | 0 | 0 | — | 0 | 0 | 0 | 0 |
| P_W-rewind_declared | P | W-rewind | 1000 | 0 | 0 | — | 0 | 0 | 0 | 0 |
| P_W-real_mid-restore | P | W-real, mid-run restore | 1000 | 0 | 0 | — | 0 | 0 | 0 | 0 |
| P_W-rewind_undeclared | P | W-rewind, undeclared | 30 | 970 | 0 | L0 148, L1 3, L2 703, L5 392, S1_flipback 825 | 0 | 0 | 3863 | 0 |
| P_W-drift | P | W-drift | 30 | 970 | 0 | L0 148, L1 3, L2 703, L5 392, S1_flipback 825 | 0 | 0 | 3863 | 0 |
| K_W-real | K | W-real | 1000 | 0 | 0 | — | 3244 | 1152 | 0 | 0 |
| K_W-rewind_declared | K | W-rewind | 1000 | 0 | 0 | — | 3244 | 1152 | 0 | 0 |
| K_W-real_mid-restore | K | W-real, mid-run restore | 1000 | 0 | 0 | — | 3220 | 1112 | 0 | 0 |
| K_W-rewind_undeclared | K | W-rewind, undeclared | 35 | 965 | 0 | L0 128, L1 5, L2 706, L5 419, S1_flipback 811 | 3244 | 1152 | 10996 | 0 |
| K_W-drift | K | W-drift | 35 | 965 | 0 | L0 128, L1 5, L2 706, L5 419, S1_flipback 811 | 3244 | 1152 | 10996 | 0 |
| K-late_W-real | K-late | W-real | 997 | 3 | 0 | L1 3, L2 3 | 3269 | 1753 | 15 | 590 |
| K-nohold_W-real | K-nohold | W-real | 1000 | 0 | 0 | — | 3242 | 1158 | 0 | 0 |
| K-delete_W-real | K-delete | W-real | 990 | 10 | 0 | S1_flipback 10 | 8536 | 3163 | 0 | 0 |
| K-late_W-real_mid-restore | K-late | W-real, mid-run restore | 997 | 3 | 0 | L1 3, L2 3 | 3274 | 1646 | 12 | 527 |
| K-anyrev_W-real | K-anyrev | W-real | 1000 | 0 | 0 | — | 11934 | 3577 | 0 | 0 |
| K-anyrev_W-rewind_declared | K-anyrev | W-rewind | 1000 | 0 | 0 | — | 11934 | 3577 | 0 | 0 |
| K-anyrev_W-real_mid-restore | K-anyrev | W-real, mid-run restore | 1000 | 0 | 0 | — | 11729 | 3545 | 0 | 0 |
| K+D-only_W-real | K/D-only | W-real | 387 | 613 | 0 | L1 612, L2 612, S1 139 | 5571 | 0 | 3626 | 0 |
| K+N-order_W-real | K/N-order | W-real | 871 | 129 | 0 | S1_flipback 129 | 3270 | 1163 | 0 | 0 |
| K+N-rev_W-real | K/N-rev | W-real | 687 | 313 | 0 | L1 165, L2 165, L5 78, S1_flipback 131 | 3086 | 1081 | 59 | 0 |
| K+N-reg_W-real | K/N-reg | W-real | 935 | 65 | 0 | L1 24, L2 24, S1 42, S1_flipback 38 | 3195 | 1125 | 0 | 0 |
| K+N-reoffer_W-real | K/N-reoffer | W-real | 1 | 670 | 329 | L1 665, L2 456, L5 641, Lq 670 | 2983 | 1051 | 0 | 0 |
| K+N-window_W-real | K/N-window | W-real | 1000 | 0 | 0 | — | 3260 | 1141 | 0 | 0 |
| K+N-wback_W-real | K/N-wback | W-real | 653 | 347 | 0 | L1 302, L2 302, S1 176 | 3217 | 1134 | 0 | 0 |
| K+N-epoch_W-real_mid-restore | K/N-epoch | W-real, mid-run restore | 526 | 437 | 37 | L0 281, L1 145, L2 28, L5 87, S1_flipback 6 | 3223 | 1118 | 1 | 0 |
| P_W-real-slow | P | W-real, every attempt slow | 1000 | 0 | 0 | — | 0 | 0 | 0 | 0 |
| K_W-real-slow | K | W-real, every attempt slow | 1000 | 0 | 0 | — | 6272 | 743 | 0 | 0 |
| K-late_W-real-slow | K-late | W-real, every attempt slow | 993 | 7 | 0 | L1 7, L2 7 | 6252 | 2599 | 17 | 1844 |
| K-delete_W-real-slow | K-delete | W-real, every attempt slow | 990 | 10 | 0 | S1_flipback 10 | 16504 | 2835 | 0 | 0 |

### How kept offers ended, and the waits (ticks)

| Group | ended by ack | failed | silence | hold | window | confirm `stale` | offers ended by a raise | work repeated | daily wait mean/max | removal wait mean/max | delete to judged mean/max |
|---|---|---|---|---|---|---|---|---|---|---|---|
| P_W-real | 0 | 0 | 0 | 0 | 0 | 13895 | 18434 | 11352 | 10.04 / 124 | 16.11 / 111 | 111.8 / 472 |
| P_W-rewind_declared | 0 | 0 | 0 | 0 | 0 | 13900 | 18434 | 11355 | 10.20 / 124 | 14.00 / 111 | 150.9 / 525 |
| P_W-real_mid-restore | 0 | 0 | 0 | 0 | 0 | 14847 | 18270 | 12937 | 10.01 / 124 | 14.38 / 111 | 120.7 / 489 |
| P_W-rewind_undeclared | 0 | 0 | 0 | 0 | 0 | 13899 | 18434 | 11352 | 19.69 / 369 | 27.33 / 342 | 111.6 / 491 |
| P_W-drift | 0 | 0 | 0 | 0 | 0 | 13899 | 18434 | 11352 | 19.69 / 369 | 27.33 / 342 | 111.6 / 491 |
| K_W-real | 839 | 289 | 588 | 22 | 217 | 12391 | 15147 | 11366 | 11.19 / 126 | 16.31 / 111 | 109.5 / 389 |
| K_W-rewind_declared | 839 | 289 | 588 | 22 | 217 | 12397 | 15147 | 11360 | 11.31 / 126 | 14.17 / 111 | 147.5 / 561 |
| K_W-real_mid-restore | 824 | 253 | 586 | 21 | 258 | 13381 | 14981 | 12724 | 11.14 / 120 | 14.55 / 111 | 120.1 / 499 |
| K_W-rewind_undeclared | 839 | 289 | 588 | 22 | 217 | 12396 | 15147 | 11352 | 21.44 / 345 | 27.34 / 381 | 109.3 / 402 |
| K_W-drift | 839 | 289 | 588 | 22 | 217 | 12396 | 15147 | 11352 | 21.44 / 345 | 27.34 / 381 | 109.3 / 402 |
| K-late_W-real | 1049 | 331 | 607 | 27 | 278 | 11751 | 15100 | 11347 | 11.28 / 126 | 16.36 / 111 | 110.0 / 538 |
| K-nohold_W-real | 842 | 292 | 597 | 0 | 218 | 12380 | 15144 | 11368 | 11.19 / 136 | 16.31 / 111 | 109.6 / 389 |
| K-delete_W-real | 2133 | 896 | 2792 | 159 | 764 | 9952 | 10312 | 11173 | 11.23 / 121 | 25.62 / 123 | 115.7 / 407 |
| K-late_W-real_mid-restore | 1009 | 289 | 606 | 22 | 320 | 12871 | 15090 | 12778 | 11.22 / 124 | 14.51 / 111 | 121.5 / 584 |
| K-anyrev_W-real | 2477 | 1029 | 2181 | 123 | 773 | 8999 | 7018 | 10917 | 14.99 / 122 | 16.74 / 111 | 108.7 / 439 |
| K-anyrev_W-rewind_declared | 2477 | 1029 | 2181 | 123 | 773 | 9005 | 7018 | 10940 | 14.96 / 122 | 14.46 / 111 | 147.3 / 544 |
| K-anyrev_W-real_mid-restore | 2505 | 985 | 1954 | 107 | 858 | 9905 | 6969 | 12590 | 14.60 / 119 | 14.85 / 111 | 119.4 / 453 |
| P_W-real-slow | 0 | 0 | 0 | 0 | 0 | 24667 | 36174 | 14389 | 8.18 / 124 | 13.94 / 111 | 187.8 / 676 |
| K_W-real-slow | 539 | 118 | 1948 | 98 | 135 | 23092 | 30403 | 14289 | 10.54 / 115 | 14.03 / 111 | 190.2 / 890 |
| K-late_W-real-slow | 1022 | 176 | 1926 | 101 | 237 | 21045 | 30379 | 14374 | 10.67 / 130 | 13.88 / 111 | 192.1 / 938 |
| K-delete_W-real-slow | 1958 | 466 | 8301 | 534 | 582 | 20806 | 21192 | 14597 | 10.40 / 121 | 34.90 / 129 | 199.8 / 788 |

### Fixed scenarios

cells 183, matching 183
| Scenario | P | K | K-late | K-nohold | K-delete |
|---|---|---|---|---|---|
| KEPT-done | PASS | PASS | PASS | PASS | PASS |
| KEPT-failed | PASS | PASS | PASS | PASS | PASS |
| KEPT-silent | PASS | PASS | L1, L2 | PASS | PASS |
| KEPT-hold | PASS | PASS | L1, L2 | PASS | PASS |
| KEPT-hung | PASS | PASS | PASS | L0 | PASS |
| KEPT-window | PASS | PASS | PASS | PASS | PASS |
| KEPT-delete-held | PASS | PASS | PASS | PASS | PASS |
| KEPT-delete-new | PASS | PASS | PASS | PASS | S1_flipback |
| KEPT-ABA | PASS | PASS | PASS | PASS | PASS |
| KEPT-E3 | PASS | PASS | PASS | PASS | PASS |
| KEPT-redo | PASS | PASS | L1, L2 | PASS | PASS |
| KEPT-restore | PASS | PASS | PASS | PASS | PASS |
| KEPT-refresh | PASS | PASS | PASS | PASS | PASS |
| KEPT-rollback | PASS | PASS | PASS | PASS | PASS |
| KEPT-chain | PASS | PASS | PASS | PASS | PASS |
| KEPT-D1-partial | PASS | PASS | PASS | PASS | PASS |
| KEPT-D1-void | PASS | PASS | PASS | PASS | PASS |
| KEPT-SC18 | PASS | PASS | PASS | PASS | PASS |
| KEPT-D3 | PASS | PASS | PASS | PASS | PASS |
round-3 scenarios under K: 32, all matching: True; where an offer was kept: none
round-3 control cells with the rule: 12, all matching: True
round-3 cells through SK (no rule): 44, all matching: True

### Pages, steady state

Steady state: 20 seeds x 100 hours per cell; T = 30.0 min; tick = 30 s
| n | edits per Document | rule | hold (min) | owner | discarded | closed form, per run | closed form, all n | offers per processing | landings per hour | acceptance to served, median / p95 / worst (min) | served within the edit window | kept offers ended (ack / failed / hold) | verdicts |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 4 | 1/day | P | — | ready | 2.0% | 2.4% | 8.0% | 1.17 | 0.17 | 32.0 / 46.0 / 64.0 | 99.8% | — | PASS 20 |
| 4 | 1/day | P | — | prefetch | 2.0% | 2.4% | 8.0% | 1.17 | 0.17 | 32.0 / 46.0 / 64.0 | 99.8% | — | PASS 20 |
| 4 | 1/day | K | 30.0 | ready | 0.3% | 2.4% | 8.0% | 1.17 | 0.17 | 32.0 / 38.0 / 64.0 | 99.8% | 6 / 0 / 1 | PASS 20 |
| 4 | 1/day | K | 30.0 | prefetch | 0.3% | 2.4% | 8.0% | 1.17 | 0.17 | 32.0 / 38.0 / 64.0 | 99.8% | 6 / 0 / 1 | PASS 20 |
| 4 | 1/day | K | 60.0 | ready | 0.0% | 2.4% | 8.0% | 1.17 | 0.17 | 32.0 / 35.5 / 63.5 | 99.8% | 7 / 0 / 0 | PASS 20 |
| 4 | 1/day | K | 60.0 | prefetch | 0.0% | 2.4% | 8.0% | 1.17 | 0.17 | 32.0 / 35.5 / 63.5 | 99.8% | 7 / 0 / 0 | PASS 20 |
| 4 | 1/hour | P | — | ready | 72.6% | 72.1% | 86.5% | 2.96 | 0.49 | 149.0 / 657.0 / 1514.0 | 95.8% | — | PASS 20 |
| 4 | 1/hour | P | — | prefetch | 73.2% | 72.5% | 86.5% | 2.99 | 0.48 | 155.5 / 739.5 / 2295.5 | 95.7% | — | PASS 20 |
| 4 | 1/hour | K | 30.0 | ready | 3.6% | 56.0% | 86.5% | 1.81 | 1.70 | 47.5 / 64.0 / 127.5 | 99.2% | 2320 / 60 / 128 | PASS 20 |
| 4 | 1/hour | K | 30.0 | prefetch | 23.8% | 60.5% | 86.5% | 2.09 | 1.36 | 57.0 / 121.0 / 253.0 | 98.8% | 2125 / 432 / 940 | PASS 20 |
| 4 | 1/hour | K | 60.0 | ready | 0.0% | 55.6% | 86.5% | 1.78 | 1.76 | 47.0 / 62.5 / 64.5 | 99.2% | 2474 / 0 / 0 | PASS 20 |
| 4 | 1/hour | K | 60.0 | prefetch | 0.4% | 57.4% | 86.5% | 1.87 | 1.77 | 50.5 / 77.5 / 138.0 | 99.1% | 3114 / 10 / 14 | PASS 20 |
| 4 | 1/10min | P | — | ready | 100.0% | 100.0% | 100.0% | 4.00 | 0.00 | 3063.0 / 5754.5 / 6048.0 | 0.0% | — | PASS 20 |
| 4 | 1/10min | P | — | prefetch | 99.9% | 100.0% | 100.0% | 4.00 | 0.00 | 3062.5 / 5753.0 / 6062.0 | 0.0% | — | PASS 20 |
| 4 | 1/10min | K | 30.0 | ready | 34.4% | 100.0% | 100.0% | 3.89 | 1.22 | 56.5 / 133.0 / 345.5 | 98.9% | 8966 / 3192 / 1572 | PASS 20 |
| 4 | 1/10min | K | 30.0 | prefetch | 53.0% | 99.9% | 100.0% | 3.85 | 0.88 | 73.0 / 310.0 / 723.0 | 98.0% | 6267 / 4463 / 2955 | PASS 20 |
| 4 | 1/10min | K | 60.0 | ready | 0.0% | 100.0% | 100.0% | 3.85 | 1.85 | 48.0 / 62.5 / 64.5 | 99.1% | 13597 / 0 / 0 | PASS 20 |
| 4 | 1/10min | K | 60.0 | prefetch | 0.5% | 100.0% | 100.0% | 3.85 | 1.84 | 48.5 / 63.5 / 157.0 | 99.1% | 13558 / 46 / 17 | PASS 20 |
| 20 | 1/day | P | — | ready | 2.8% | 2.8% | 34.1% | 1.43 | 0.74 | 32.0 / 64.0 / 96.0 | 99.5% | — | PASS 20 |
| 20 | 1/day | P | — | prefetch | 2.8% | 2.8% | 34.1% | 1.43 | 0.74 | 32.0 / 64.0 / 96.0 | 99.5% | — | PASS 20 |
| 20 | 1/day | K | 30.0 | ready | 0.0% | 2.6% | 34.1% | 1.33 | 0.76 | 32.0 / 60.0 / 64.0 | 99.6% | 42 / 0 / 0 | PASS 20 |
| 20 | 1/day | K | 30.0 | prefetch | 0.7% | 2.6% | 34.1% | 1.33 | 0.76 | 32.0 / 61.0 / 93.5 | 99.6% | 41 / 0 / 9 | PASS 20 |
| 20 | 1/day | K | 60.0 | ready | 0.0% | 2.6% | 34.1% | 1.33 | 0.76 | 32.0 / 60.0 / 64.0 | 99.6% | 42 / 0 / 0 | PASS 20 |
| 20 | 1/day | K | 60.0 | prefetch | 0.0% | 2.6% | 34.1% | 1.33 | 0.77 | 32.0 / 60.5 / 85.5 | 99.6% | 51 / 0 / 0 | PASS 20 |
| 20 | 1/hour | P | — | ready | 100.0% | 100.0% | 100.0% | 20.00 | 0.00 | 3060.0 / 5799.0 / 6048.0 | 0.0% | — | PASS 20 |
| 20 | 1/hour | P | — | prefetch | 100.0% | 100.0% | 100.0% | 19.99 | 0.00 | 3062.0 / 5801.5 / 6062.0 | 0.0% | — | PASS 20 |
| 20 | 1/hour | K | 30.0 | ready | 19.6% | 97.7% | 100.0% | 9.54 | 1.50 | 52.0 / 111.0 / 279.5 | 99.2% | 10680 / 2724 / 906 | PASS 20 |
| 20 | 1/hour | K | 30.0 | prefetch | 65.1% | 98.8% | 100.0% | 13.34 | 0.66 | 97.5 / 257.5 / 714.5 | 98.2% | 6509 / 11046 / 4831 | PASS 20 |
| 20 | 1/hour | K | 60.0 | ready | 0.0% | 97.3% | 100.0% | 8.43 | 1.85 | 48.0 / 62.5 / 64.5 | 99.1% | 12631 / 0 / 0 | PASS 20 |
| 20 | 1/hour | K | 60.0 | prefetch | 1.8% | 97.2% | 100.0% | 8.97 | 1.83 | 52.5 / 87.0 / 210.5 | 99.0% | 15693 / 332 / 71 | PASS 20 |
| 20 | 1/10min | P | — | ready | 100.0% | 100.0% | 100.0% | 20.00 | 0.00 | 3068.0 / 5759.5 / 6048.0 | 0.0% | — | PASS 20 |
| 20 | 1/10min | P | — | prefetch | 100.0% | 100.0% | 100.0% | 19.98 | 0.00 | 3062.5 / 5755.5 / 6058.0 | 0.0% | — | PASS 20 |
| 20 | 1/10min | K | 30.0 | ready | 89.1% | 100.0% | 100.0% | 19.91 | 0.20 | 227.0 / 854.5 / 1727.0 | 95.7% | 7669 / 52856 / 10235 | PASS 20 |
| 20 | 1/10min | K | 30.0 | prefetch | 92.9% | 100.0% | 100.0% | 18.44 | 0.13 | 688.0 / 2828.0 / 6068.5 | 83.4% | 2480 / 38787 / 25068 | PASS 20 |
| 20 | 1/10min | K | 60.0 | ready | 0.0% | 100.0% | 100.0% | 19.22 | 1.85 | 48.0 / 62.5 / 64.5 | 99.2% | 67873 / 0 / 0 | PASS 20 |
| 20 | 1/10min | K | 60.0 | prefetch | 3.9% | 100.0% | 100.0% | 18.98 | 1.78 | 49.5 / 79.0 / 407.5 | 99.1% | 64463 / 2471 / 282 | PASS 20 |
| 1 | 1/hour | P | — | ready | 39.2% | 39.4% | 39.4% | 1.00 | 0.54 | 51.0 / 128.0 / 256.0 | 99.0% | — | PASS 20 |
| 1 | 1/hour | K | 30.0 | ready | 1.2% | 39.4% | 39.4% | 1.00 | 0.88 | 32.0 / 61.5 / 92.5 | 99.2% | 679 / 0 / 22 | PASS 20 |
| 1 | 1/hour | K | 60.0 | ready | 0.0% | 39.4% | 39.4% | 1.00 | 0.89 | 32.0 / 60.5 / 64.0 | 99.3% | 700 / 0 / 0 | PASS 20 |
| 4 | 1/hour | K | 15.0 | ready | 42.7% | 62.6% | 86.5% | 2.27 | 1.01 | 63.5 / 235.5 / 509.5 | 98.5% | 853 / 476 / 1875 | PASS 20 |
| 4 | 1/hour | K | 15.0 | prefetch | 56.7% | 67.1% | 86.5% | 2.57 | 0.78 | 89.5 / 341.0 / 700.5 | 98.2% | 740 / 645 / 3013 | PASS 20 |
| 4 | 1/hour | K | 35.0 | ready | 0.0% | 55.6% | 86.5% | 1.78 | 1.76 | 47.0 / 62.5 / 64.5 | 99.2% | 2474 / 0 / 0 | PASS 20 |
| 4 | 1/10min | K | 35.0 | ready | 0.0% | 100.0% | 100.0% | 3.85 | 1.85 | 48.0 / 62.5 / 64.5 | 99.1% | 13597 / 0 / 0 | PASS 20 |
| 20 | 1/hour | K | 35.0 | ready | 0.0% | 97.3% | 100.0% | 8.43 | 1.85 | 48.0 / 62.5 / 64.5 | 99.1% | 12631 / 0 / 0 | PASS 20 |
| 20 | 1/10min | K | 35.0 | ready | 0.0% | 100.0% | 100.0% | 19.22 | 1.85 | 48.0 / 62.5 / 64.5 | 99.2% | 67873 / 0 / 0 | PASS 20 |

### Pages, first fill

First fill: every Document owed at t=1, 500 seeds per cell, cap 200 processings
| n | edits per Document | rule | hold (min) | landed within the cap | processings to the first landing (mean) | closed form e^(nλT) | time to the first landing, median / p95 / worst (min) |
|---|---|---|---|---|---|---|---|
| 1 | 1/day | P | — | 500 of 500 | 1.03 | 1.02 | 31.5 / 31.5 / 95.5 |
| 1 | 1/day | K | 30.0 | 500 of 500 | 1.0 | 1.02 | 31.5 / 31.5 / 63.5 |
| 1 | 1/day | K | 60.0 | 500 of 500 | 1.0 | 1.02 | 31.5 / 31.5 / 31.5 |
| 1 | 1/hour | P | — | 500 of 500 | 1.66 | 1.65 | 31.5 / 127.5 / 223.5 |
| 1 | 1/hour | K | 30.0 | 500 of 500 | 1.01 | 1.65 | 31.5 / 31.5 / 63.5 |
| 1 | 1/hour | K | 60.0 | 500 of 500 | 1.0 | 1.65 | 31.5 / 31.5 / 31.5 |
| 4 | 1/day | P | — | 500 of 500 | 1.08 | 1.09 | 31.5 / 63.5 / 95.5 |
| 4 | 1/day | K | 30.0 | 500 of 500 | 1.0 | 1.09 | 31.5 / 31.5 / 31.5 |
| 4 | 1/day | K | 60.0 | 500 of 500 | 1.0 | 1.09 | 31.5 / 31.5 / 31.5 |
| 4 | 1/hour | P | — | 500 of 500 | 7.39 | 7.39 | 159.5 / 703.5 / 1343.5 |
| 4 | 1/hour | K | 30.0 | 500 of 500 | 1.04 | 7.39 | 31.5 / 31.5 / 95.5 |
| 4 | 1/hour | K | 60.0 | 500 of 500 | 1.0 | 7.39 | 31.5 / 31.5 / 31.5 |
| 20 | 1/day | P | — | 500 of 500 | 1.49 | 1.52 | 31.5 / 95.5 / 223.5 |
| 20 | 1/day | K | 30.0 | 500 of 500 | 1.0 | 1.52 | 31.5 / 31.5 / 31.5 |
| 20 | 1/day | K | 60.0 | 500 of 500 | 1.0 | 1.52 | 31.5 / 31.5 / 31.5 |
| 20 | 1/hour | P | — | 4 of 500 | 62.75 | 22026.47 | 2335.5 / 2335.5 / 4127.5 |
| 20 | 1/hour | K | 30.0 | 500 of 500 | 1.27 | 22026.47 | 31.5 / 95.5 / 191.5 |
| 20 | 1/hour | K | 60.0 | 500 of 500 | 1.0 | 22026.47 | 31.5 / 31.5 / 31.5 |
| 4 | 1/10min | P | — | 0 of 500 | None | 162754.79 | never |
| 4 | 1/10min | K | 30.0 | 500 of 500 | 1.28 | 162754.79 | 31.5 / 95.5 / 223.5 |
| 4 | 1/10min | K | 60.0 | 500 of 500 | 1.0 | 162754.79 | 31.5 / 31.5 / 31.5 |

## The independent review

A separate reviewer read `kept.py` against the design page sentence by sentence, reran samples, and
wrote scenarios and leak variants of its own (scripts: `review/` beside the raw records). Its
verdict: nothing blocks the conclusion. Its corrections are folded into this report; the main ones:

- **A stricter check.** At every step, a settled record with no write in progress must have every
  copy equal to what it acknowledged. 0 cases for `P` and for `K` on W-real, W-real with a mid-run
  restore, declared W-rewind and the all-slow group (1,000 seeds each). It fires for `K-late`, for
  round 3's controls `N-wback` and `N-rev`, and for every unfenced leak.
- **Leak variants** (a kept token let through after its offer ended):

  | Variant | Late `go` | L2 at the end | `store_regressions` | Per-step check |
  |---|---|---|---|---|
  | `K-late`, W-real | 590 | 3 of 1,000 seeds | 14 seeds | 6 seeds |
  | Leak in the instant before the newer take, opening no window, W-real | 261 | 0 | 3 seeds | 2 seeds |
  | Same, every attempt slow | 515 | 0 | 1 seed | 1 seed |
  | Same instant, but the `go` opens a write window | 269 and 503 | 0 | 0 | 0 |

  A leak that opens a window never puts the store behind the platform: the window holds the newer
  target back. A leak that opens none does. Hence verdict point 3.
- **Adversarial fixed scenarios** (all pass under `K`): `confirm` exactly at and one tick before the
  hold end; a deletion one tick after the kept `go`; a worker that confirms in the tick its kept
  offer ends in silence (the unfenced leak fails here deterministically: store 50 while 60 is
  acknowledged); a restore and a deletion inside a kept window; a withdrawal and a re-admission
  while the offer is kept (X5: `K-late` fails, so "the target is a revision now" is not enough
  without offer liveness); a Redo inside a kept window; a page with one Document kept and another
  deleted; an expired first holder confirming around a kept second holder.
- **Removals behind a kept write.** A deletion one tick after a kept `go` is offered at t=83 under
  `K` and at t=43 under `P` (judged at 86 against 46): the window that today's rule would have
  refused. Within F1's bound.
- **The owner's window duty weighs more.** Older-revision writes that land late: 2,277 under `P` and
  3,226 under `K` on W-real; 353 and 972 when every attempt is slow. `K/N-window` fails L2 exactly
  as round 3's `N-window` does.
- **Blind spots of the added measurement**: `rewind_platform` clears `landed` for every projection;
  `store_regressions` orders by `seq` within one epoch only; L2 is checked at quiescence. The
  per-step check covers these.
- **The page owner peeks** at the answers before it confirms. The real interface has no peek: a
  `confirm` of n tokens opens windows for the earlier ones before the first `discard`. This
  understates the cost of the rule's absence. The hold is also varied apart from the wait, while
  the design page ties them, so the cost "a dead worker is noticed later" is not measured.
- Not implemented from the design page's §1: the branch "its own write window still open (a re-ask)"
  and §2's "a revision raise keeps the let-through offer". The `busy` clause of `Kept.confirm` is
  unreachable under `K`.

## The page scenarios (`pages.py`)

One tick = 30 s; one processing T = 30 min covers every offer the owner holds for the page; the
page lands only if every `confirm` answers `write`. A "ready" owner takes offers only while the page
is free (take to start: 0.5 to 2 min); a "prefetch" owner takes them during a processing and queues
them (take to start: up to T).

- Today (`P`), steady state: n=4 at one edit per Document per hour discards 72.6% of processings
  (per-run closed form 1 − e^(−mλT) with m ≈ 3 offers held: 72.1%); a new revision is served 149 min
  after its acceptance (median), 1,514 min worst. At n=20, or at one edit per 10 minutes, nothing
  lands while the edits continue.
- First fill (every Document owed at once) follows the design page's closed form e^(nλT): 7.39
  processings to the first landing at n=4, one edit per hour (closed form 7.39); at n=20, 4 of 500
  pages land within 200 processings. The design page's "86% discarded" is this ceiling, not the
  steady state.
- With `K` and a hold that covers take-to-confirm (ready owner, hold T + 5 min or more): 0%
  discarded in every cell, 1.76 to 1.85 landings per hour, served 47 to 48 min after acceptance
  (median), 64.5 min worst.
- With `K` and hold = T exactly (the default `wait_s` equals T here): 3.6% (n=4, one per hour) to
  89.1% (n=20, one per 10 minutes) discarded for a ready owner; 23.8% to 92.9% for a prefetch
  owner. With hold = 2T a prefetch owner still loses 0.4% to 3.9%.
- **Where those discards come from** (the reviewer logged every one): each refused token was a kept
  token whose hold ended, because the first raise came at or before the processing's start and
  take-to-confirm was longer than the hold. Nothing else caused a discard. So the condition is
  "the hold exceeds the time from take to confirm, queueing included", verdict point 4.

## Rules the specification would need (§7.4's terms)

1. **The record** keeps the current offer's own `seq` and Canonical Revision, and the offer's hold
   end.
2. **A raise keeps the current offer** when it is not in a write window, it is not past its due
   time, the old and the new target are both revisions, and the new target's Source Revision is
   later. Every other raise ends the offer as today (a deletion, a rebind, a Knowledge Profile
   change that drops the projection, a platform refresh, a rerun of the same Source Revision, a
   Redo, a Reset, a restore). The first keeping raise sets the hold end; later ones leave it.
3. **While an offer is kept the record is offered to no one.** When it ends (`done` or `skipped`
   taken, `failed`, silence, the hold end, or the end of its write window) the record is offered at
   once if it is still owed.
4. **`working` on a kept offer** moves the due time, not past the hold end, and stores no stage or
   progress for the newer target.
5. **`confirm` for a `seq` below the record's** answers `write` when the generation is current, the
   token is the record's kept offer (its offer number, and the offer's own `seq` is the token's),
   the offer is before its due time and its hold end, and the target is a revision. The `write`
   records the token's `seq` as confirmed, opens the window for the token's revision and marks the
   record possibly held; the record, its removal included, is offered to no one until the window
   ends or the token's `done` or `failed` arrives. It answers `done` when the record is
   acknowledged at that `seq` (and the kept offer ends), and `discard` otherwise.
6. **Reports.** A kept offer's `done` or `skipped` ends the offer although its `seq` is below the
   record's; the record stays owed. Its `failed`, its silence and the hold end count no failure
   against the newer `seq`, set no retry interval, and its error belongs to the older revision.
7. **The owner.** The hold must cover the time from `take` to `confirm`. The write lands within
   `write_within_s` as today: once 1 to 6 hold, this is the only remaining guard.

Worst case until the newer revision is served: hold + `write_window_s` + T, plus one report and
one take (fixed scenario KEPT-window: 107 ticks = 60 + 45 + 2). If the older worker dies before
`confirm`: hold + T.

## What `src/kp_admission/handoff.py` does not do today (read on `dev`, 2026-12-08)

- `take`, `working` and `confirm` set `next_offer_at` to the due time or the window's end plus a
  retry interval. Every end of a kept offer must set it to now, or the newer revision waits up to
  `wait_s` (or `write_window_s` + 30 s) more. The design page names this for `failed` and silence
  only.
- `_report` ends the offer only when the token's `seq` is the record's.
- `_answer` refuses a token whose `seq` is not the record's before anything else, and `_mine`
  requires the current `seq`: the kept branch and the re-ask come first, and the sentence "a
  let-through token whose `seq` was raised during its window gets `discard`" changes.
- `_end_offer` stamps the last end with the current target; `_expire` counts a failure.
- `working` has no cap and clears the stall.
- A real `confirm` can be lost, and registers each `write` as it goes; the model's is atomic.
- `raise_document` does not read Source Revisions.

## Corrections to the design page

- "Every processing lands provided the hold is at least T" (§4, recommendation 2): the hold must
  cover take-to-confirm, so T plus the owner's start-up delay, and about 2T or more for an owner
  that queues offers during a processing.
- The worst case is hold + `write_window_s` + T, not `wait_s` + T.
- §1's `confirm` list lacks the `done` branch.
- "86% discarded, 7.4 processings per landing" is the first-fill ceiling; steady state at n=4 is
  72.6%.
- "A removal is never delayed by a kept-alive offer" holds for an unconfirmed kept offer only; a
  kept write that was let through delays it by its window.
- Confirmed as written: a refresh or a rerun ending the offer is a design choice; the newer
  revision is offered after the older one's window when the older one was confirmed.

## Not run

`redo_counterfactual.py` with the rule; round 3's controls with the rule on W-rewind (W-real only,
and `N-epoch` on the mid-run restore); the page cells with 1,000 seeds (steady state: 20 seeds x 100
hours per cell; first fill: 500 seeds); a page owner that confirms without peeking; a page owner
that does not report `failed` for its kept tokens. The reviewer reran no page cell (a 5-seed probe
under `K` only) and none of `K+N-*`, `K-anyrev`, `K-delete` or the undeclared groups; the hashes and
seeds 0 to 99 match the archive.

## Raw records

Outside git: `~/archive/data-ingestion-478-evidence/raw/` (128 MB, 108 files: `round3-rerun/`,
`round4/`, `pages/`; hashes in `results/metadata.json`), and the reviewer's scripts in
`~/archive/data-ingestion-478-evidence/review/`.

