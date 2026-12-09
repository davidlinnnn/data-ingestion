## s1a-done-served-before

Older done; the Document already served an earlier version.

| # | t | event | first (v1) | older (v2) | newer (v3) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 written and acknowledged | **succeeded**: served |  |  | ready | wiki ready 1 | wiki=v1 | seq 1 target v1 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+1.5 last done/v1 |
| 2 | t+1 | v2 accepted | **succeeded**: served | **processing**: waiting |  | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+1 last done/v1 |
| 3 | t+2 | take: v2 offered | **succeeded**: served | **processing**: waiting taken t+2 |  | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+32.5 last done/v1 |
| 4 | t+5 | working on v2: synthesize 1/5 | **succeeded**: served | **processing**: waiting synthesize 1/5 taken t+2 |  | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+35.5 last done/v1 |
| 5 | t+10 | v3 accepted: the v2 offer is kept | **succeeded**: served | **processing**: waiting taken t+2 | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v1 | seq 3 target v3 served v1 offer #2 offered(v2) hold t+40 fail 0 count 1@seq2 stop False next t+10 last done/v1 |
| 6 | t+15 | working on kept v2: synthesize 3/5 | **succeeded**: served | **processing**: waiting taken t+2 | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v1 | seq 3 target v3 served v1 offer #2 offered(v2) hold t+40 fail 0 count 1@seq2 stop False next t+45.5 last done/v1 |
| 7 | t+20 | confirm kept v2: write; owner writes v2 | **succeeded**: served | **processing**: waiting taken t+2 | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v2 | seq 3 target v3 served v1 offer #2 writing(v2) hold t+40 fail 0 count 1@seq2 stop False next t+21.5 last done/v1 |
| 8 | t+20.5 | done of v2 (report + recompute) | **succeeded**: served | **succeeded**: served | **processing**: waiting | ready_stale | wiki stale 2 | wiki=v2 | seq 3 target v3 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+20.5 last done/v2 |
| 9 | t+20.5 | take: v3 offered | **succeeded**: served | **succeeded**: served | **processing**: waiting taken t+20.5 | ready_stale | wiki stale 2 | wiki=v2 | seq 3 target v3 served v2 offer #3 offered(v3) hold - fail 0 count 1@seq3 stop False next t+51 last done/v2 |
| 10 | t+25 | working on v3: embed 1/2 | **succeeded**: served | **succeeded**: served | **processing**: waiting embed 1/2 taken t+20.5 | ready_stale | wiki stale 2 | wiki=v2 | seq 3 target v3 served v2 offer #3 offered(v3) hold - fail 0 count 1@seq3 stop False next t+55.5 last done/v2 |
| 11 | t+30 | v3 written and done | **succeeded**: served | **succeeded**: served | **succeeded**: served | ready | wiki ready 3 | wiki=v3 | seq 3 target v3 served v3 offer -(v3) hold - fail 0 count 1@seq3 stop False next t+31.5 last done/v3 |


## s1b-done-new-document

Older done; a new Document.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+1 | v1 accepted | **processing**: waiting |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer -(None) hold - fail 0 count 0@seqNone stop False next t+1 last None/None |
| 2 | t+2 | take: v1 offered | **processing**: waiting taken t+2 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+32.5 last None/None |
| 3 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+2 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 4 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+2 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 5 | t+15 | working on kept v1: synthesize 3/5 | **processing**: waiting taken t+2 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+45.5 last None/None |
| 6 | t+20 | confirm kept v1: write; owner writes v1 | **processing**: waiting taken t+2 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=v1 | seq 2 target v2 served None offer #1 writing(v1) hold t+40 fail 0 count 1@seq1 stop False next t+21.5 last None/None |
| 7 | t+20.5 | done of v1 (report + recompute) | **succeeded**: served | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+20.5 last done/v1 |
| 8 | t+20.5 | take: v2 offered | **succeeded**: served | **processing**: waiting taken t+20.5 | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+51 last done/v1 |
| 9 | t+25 | working on v2: embed 1/2 | **succeeded**: served | **processing**: waiting embed 1/2 taken t+20.5 | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+55.5 last done/v1 |
| 10 | t+30 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+31.5 last done/v2 |


## s2-failed-before-confirm

The kept offer reports failed before confirm.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | kept v1 reports failed | **processing**: failed OLD_ROUND_FAILED@t+12 taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last failed/v1 |
| 5 | t+12 | take: v2 offered (update) | **processing**: failed OLD_ROUND_FAILED@t+12 taken t+12 | **processing**: waiting taken t+12 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+42.5 last failed/v1 |
| 6 | t+14 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+15.5 last done/v2 |


## s3a-silent

The kept offer goes silent: its due time (t+35, from the working at t+5) passes.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+36 | t+36: kept v1 silent past its due (no call yet) | **processing**: waiting PROGRESS_STALLED@t+35 taken t+0 | **processing**: waiting PROGRESS_STALLED@t+35 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+35 last expired/v1 |
| 5 | t+36 | scan | **processing**: waiting PROGRESS_STALLED@t+35 taken t+0 | **processing**: waiting PROGRESS_STALLED@t+35 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+35 last expired/v1 |
| 6 | t+36 | take: v2 offered (update) | **processing**: waiting PROGRESS_STALLED@t+35 taken t+36 | **processing**: waiting PROGRESS_STALLED@t+35 taken t+36 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+66.5 last expired/v1 |
| 7 | t+38 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+39.5 last done/v2 |

- FAIL s3a-silent check 3 no-old-round at step 4 (t+36, t+36: kept v1 silent past its due (no call yet)): newer row wiki PROGRESS_STALLED at t+35: an older offer's due
- FAIL s3a-silent check 3 no-old-round at step 5 (t+36, scan): newer row wiki PROGRESS_STALLED at t+35: an older offer's due
- FAIL s3a-silent check 3 no-old-round at step 6 (t+36, take: v2 offered (update)): newer row wiki PROGRESS_STALLED at t+35: an older offer's due

## s3b-hold-end

The kept offer keeps working until its hold end (t+40).

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+25 | working on kept v1 (due capped at the hold end) | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+55.5 last None/None |
| 5 | t+38 | working on kept v1 again | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+68.5 last None/None |
| 6 | t+41 | t+41: past the hold end | **processing**: waiting PROGRESS_STALLED@t+40 taken t+0 | **processing**: waiting PROGRESS_STALLED@t+40 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+40 last expired/v1 |
| 7 | t+41 | confirm kept v1 after the hold: discard | **processing**: waiting PROGRESS_STALLED@t+40 taken t+0 | **processing**: waiting PROGRESS_STALLED@t+40 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+40 last expired/v1 |
| 8 | t+41 | take: v2 offered (update) | **processing**: waiting PROGRESS_STALLED@t+40 taken t+41 | **processing**: waiting PROGRESS_STALLED@t+40 taken t+41 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+71.5 last expired/v1 |
| 9 | t+43 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+44.5 last done/v2 |

- FAIL s3b-hold-end check 3 no-old-round at step 6 (t+41, t+41: past the hold end): newer row wiki PROGRESS_STALLED at t+40: an older offer's due
- FAIL s3b-hold-end check 3 no-old-round at step 7 (t+41, confirm kept v1 after the hold: discard): newer row wiki PROGRESS_STALLED at t+40: an older offer's due
- FAIL s3b-hold-end check 3 no-old-round at step 8 (t+41, take: v2 offered (update)): newer row wiki PROGRESS_STALLED at t+40: an older offer's due

## s4-skipped

The kept offer reports skipped.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | kept v1 reports skipped | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last skipped/v1 |
| 5 | t+12 | take: v2 offered (update) | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+0 | **processing**: waiting taken t+12 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+42.5 last skipped/v1 |
| 6 | t+14 | v2 written and done | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+0 | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+15.5 last done/v2 |


## s5a-write-then-failed

The kept offer confirms (write), then reports failed: the window holds v2 back.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | confirm kept v1: write (window to t+13) | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 writing(v1) hold t+40 fail 0 count 1@seq1 stop False next t+13.5 last None/None |
| 5 | t+12 | kept v1 reports failed after write (window still open) | **processing**: failed OLD_ROUND_FAILED@t+12 taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last failed/v1 |
| 6 | t+13.5 | take: v2 offered (update) | **processing**: failed OLD_ROUND_FAILED@t+12 taken t+13.5 | **processing**: waiting taken t+13.5 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+44 last failed/v1 |
| 7 | t+14 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+15.5 last done/v2 |


## s5b-write-window-silent

The kept offer confirms (write) and its window passes with no report.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | confirm kept v1: write; owner writes v1 and never reports | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=v1 | seq 2 target v2 served None offer #1 writing(v1) hold t+40 fail 0 count 1@seq1 stop False next t+13.5 last None/None |
| 5 | t+13.5 | t+13.5: the window passed in silence | **processing**: waiting PROGRESS_STALLED@t+13 taken t+0 | **processing**: waiting PROGRESS_STALLED@t+13 | canonical_ready | wiki not_ready | wiki=v1 | seq 2 target v2 served None offer #1 writing(v1) hold t+40 fail 0 count 1@seq1 stop False next t+13 last expired/v1 |
| 6 | t+13.5 | take: v2 offered (update) | **processing**: waiting PROGRESS_STALLED@t+13 taken t+13.5 | **processing**: waiting PROGRESS_STALLED@t+13 taken t+13.5 | canonical_ready | wiki not_ready | wiki=v1 | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+44 last expired/v1 |
| 7 | t+14 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+15.5 last done/v2 |

- FAIL s5b-write-window-silent check 3 no-old-round at step 5 (t+13.5, t+13.5: the window passed in silence): newer row wiki PROGRESS_STALLED at t+13: an older offer's due
- FAIL s5b-write-window-silent check 3 no-old-round at step 6 (t+13.5, take: v2 offered (update)): newer row wiki PROGRESS_STALLED at t+13: an older offer's due

## s6-third-version

A third version arrives while the offer is kept; v2 is never offered.

| # | t | event | older (v1) | newer (v2) | third (v3) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting |  | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+15 | v3 accepted: still kept, hold end unchanged | **processing**: waiting taken t+0 | **processing**: waiting | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 3 target v3 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+15 last None/None |
| 5 | t+20 | kept v1 written and done | **succeeded**: served | **processing**: waiting | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v1 | seq 3 target v3 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+20 last done/v1 |
| 6 | t+20 | take: v3 offered (update) | **succeeded**: served | **processing**: waiting taken t+20 | **processing**: waiting taken t+20 | ready_stale | wiki stale 1 | wiki=v1 | seq 3 target v3 served v1 offer #2 offered(v3) hold - fail 0 count 1@seq3 stop False next t+50.5 last done/v1 |
| 7 | t+25 | v3 written and done | **succeeded**: served | **succeeded**: served | **succeeded**: served | ready | wiki ready 3 | wiki=v3 | seq 3 target v3 served v3 offer -(v3) hold - fail 0 count 1@seq3 stop False next t+26.5 last done/v3 |


## s7-deletion

The Document is deleted while the offer is kept (never confirmed: nothing to remove).

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | deletion recorded | **cancelled**: waiting taken t+0 | **cancelled**: waiting | deleting | [] | wiki=None | seq 3 target None served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last None/None |
| 5 | t+12 | take: nothing offered | **cancelled**: waiting taken t+0 | **cancelled**: waiting | deleting | [] | wiki=None | seq 3 target None served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last None/None |


## s8a-stopping-offer-failed



| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+1 | v1 offer 1 fails | **processing**: failed OLD_ROUND_FAILED@t+1 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer -(v1) hold - fail 1 count 1@seq1 stop False next t+1.5 last failed/v1 |
| 2 | t+2 | take: v1 offer 2, the stopping offer (2 = max_failed_reports) | **processing**: failed OLD_ROUND_FAILED@t+1 taken t+2 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #2 offered(v1) hold - fail 1 count 2@seq1 stop False next t+33 last failed/v1 |
| 3 | t+10 | v2 accepted: the stopping offer is kept | **processing**: failed OLD_ROUND_FAILED@t+1 taken t+2 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v1) hold t+40 fail 0 count 2@seq1 stop False next t+10 last failed/v1 |
| 4 | t+12 | kept stopping offer reports failed | **processing**: failed OLD_ROUND_FAILED@t+12 taken t+2 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer -(v1) hold - fail 0 count 2@seq1 stop False next t+12 last failed/v1 |
| 5 | t+12 | take: v2 offered (update) | **processing**: failed OLD_ROUND_FAILED@t+12 taken t+12 | **processing**: waiting taken t+12 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #3 offered(v2) hold - fail 0 count 1@seq2 stop False next t+42.5 last failed/v1 |
| 6 | t+14 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+15.5 last done/v2 |


## s8b-stopping-offer-silent



| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+1 | v1 offer 1 fails | **processing**: failed OLD_ROUND_FAILED@t+1 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer -(v1) hold - fail 1 count 1@seq1 stop False next t+1.5 last failed/v1 |
| 2 | t+2 | take: v1 offer 2, the stopping offer (2 = max_failed_reports) | **processing**: failed OLD_ROUND_FAILED@t+1 taken t+2 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #2 offered(v1) hold - fail 1 count 2@seq1 stop False next t+33 last failed/v1 |
| 3 | t+10 | v2 accepted: the stopping offer is kept | **processing**: failed OLD_ROUND_FAILED@t+1 taken t+2 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v1) hold t+40 fail 0 count 2@seq1 stop False next t+10 last failed/v1 |
| 4 | t+33 | t+33: kept stopping offer silent past its due (t+32) | **processing**: waiting PROGRESS_STALLED@t+32 taken t+2 | **processing**: waiting PROGRESS_STALLED@t+32 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v1) hold t+40 fail 0 count 2@seq1 stop False next t+32 last expired/v1 |
| 5 | t+33 | take: ['v2'] | **processing**: waiting PROGRESS_STALLED@t+32 taken t+33 | **processing**: waiting PROGRESS_STALLED@t+32 taken t+33 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #3 offered(v2) hold - fail 0 count 1@seq2 stop False next t+63.5 last expired/v1 |
| 6 | t+35 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+36.5 last done/v2 |

- FAIL s8b-stopping-offer-silent check 3 no-old-round at step 4 (t+33, t+33: kept stopping offer silent past its due (t+32)): newer row wiki PROGRESS_STALLED at t+32: an older offer's due
- FAIL s8b-stopping-offer-silent check 3 no-old-round at step 5 (t+33, take: ['v2']): newer row wiki PROGRESS_STALLED at t+32: an older offer's due

## s9-reset

A Reset while the offer is kept: it ends the offer.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | Reset | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 5 | t+12 | take: v2 offered (update) | **processing**: waiting taken t+12 | **processing**: waiting taken t+12 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+42.5 last None/None |
| 6 | t+14 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+15.5 last done/v2 |


## s10-redo

A Redo while the offer is kept: it ends the offer.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | Redo declared and walked | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 3 target v2 served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last None/None |
| 5 | t+12 | take: v2 offered (redo) | **processing**: waiting taken t+12 | **processing**: waiting taken t+12 | canonical_ready | wiki not_ready | wiki=None | seq 3 target v2 served None offer #2 offered(v2) hold - fail 0 count 1@seq3 stop False next t+42.5 last None/None |
| 6 | t+14 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 3 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq3 stop False next t+15.5 last done/v2 |


## s11-platform-rerun

A platform rerun of v2 while v1's offer is kept: same Source Revision, the offer ends.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | platform rerun of v2 accepted (v2') | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 3 target v2' served None offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12 last None/None |
| 5 | t+12 | take: v2' offered (update) | **processing**: waiting taken t+12 | **processing**: waiting taken t+12 | canonical_ready | wiki not_ready | wiki=None | seq 3 target v2' served None offer #2 offered(v2') hold - fail 0 count 1@seq3 stop False next t+42.5 last None/None |
| 6 | t+14 | v2' written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2' | seq 3 target v2' served v2' offer -(v2') hold - fail 0 count 1@seq3 stop False next t+15.5 last done/v2' |


## s12-two-projections

Two required projections; retrieval writes v2 while wiki's v1 offer is kept.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: wiki: waiting taken t+0; retrieval: waiting |  | canonical_ready | wiki not_ready, retrieval not_ready | wiki=None, retrieval=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: wiki: waiting synthesize 1/5 taken t+0; retrieval: waiting |  | canonical_ready | wiki not_ready, retrieval not_ready | wiki=None, retrieval=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: wiki: waiting taken t+0; retrieval: waiting | **processing**: wiki: waiting; retrieval: waiting | canonical_ready | wiki not_ready, retrieval not_ready | wiki=None, retrieval=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | retrieval takes, writes and acknowledges v2 | **processing**: wiki: waiting taken t+0; retrieval: served | **processing**: wiki: waiting; retrieval: served | partially_ready | wiki not_ready, retrieval ready 2 | wiki=None, retrieval=v2 | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 5 | t+20 | wiki's kept v1 written and done | **succeeded**: wiki: served; retrieval: served | **processing**: wiki: waiting; retrieval: served | ready_stale | wiki stale 1, retrieval ready 2 | wiki=v1, retrieval=v2 | seq 2 target v2 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+20 last done/v1 |
| 6 | t+20 | take: v2 offered (update) | **succeeded**: wiki: served; retrieval: served | **processing**: wiki: waiting taken t+20; retrieval: served | ready_stale | wiki stale 1, retrieval ready 2 | wiki=v1, retrieval=v2 | seq 2 target v2 served v1 offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+50.5 last done/v1 |
| 7 | t+25 | v2 written and done | **succeeded**: wiki: served; retrieval: served | **succeeded**: wiki: served; retrieval: served | ready | wiki ready 2, retrieval ready 2 | wiki=v2, retrieval=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+26.5 last done/v2 |


## s13-lost-confirm-answer

The kept offer's confirm answer is lost; the owner asks again with the same token.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+5 | working on v1: synthesize 1/5 | **processing**: waiting synthesize 1/5 taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+35.5 last None/None |
| 3 | t+10 | v2 accepted: the v1 offer is kept | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 offered(v1) hold t+40 fail 0 count 1@seq1 stop False next t+10 last None/None |
| 4 | t+12 | confirm kept v1: write (answer lost) | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #1 writing(v1) hold t+40 fail 0 count 1@seq1 stop False next t+13.5 last None/None |
| 5 | t+12.5 | same token asks again: write with the time left | **processing**: waiting taken t+0 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=v1 | seq 2 target v2 served None offer #1 writing(v1) hold t+40 fail 0 count 1@seq1 stop False next t+13.5 last None/None |
| 6 | t+12.5 | kept v1 done | **succeeded**: served | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12.5 last done/v1 |
| 7 | t+14 | same token asks after its done | **succeeded**: served | **processing**: waiting | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer -(v1) hold - fail 0 count 1@seq1 stop False next t+12.5 last done/v1 |
| 8 | t+14 | take: v2 offered (update) | **succeeded**: served | **processing**: waiting taken t+14 | ready_stale | wiki stale 1 | wiki=v1 | seq 2 target v2 served v1 offer #2 offered(v2) hold - fail 0 count 1@seq2 stop False next t+44.5 last done/v1 |
| 9 | t+15 | v2 written and done | **succeeded**: served | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+16.5 last done/v2 |


## s14-kept-token-gets-done

An earlier holder's `skipped` acknowledges the kept offer's seq; the kept token then asks:
    `done` (#478's rule 5), which ends the kept offer.

| # | t | event | older (v1) | newer (v2) | readiness | serving | store | record (wiki) |
|---|---|---|---|---|---|---|---|---|
| 1 | t+0 | v1 accepted, taken (offer 1, due t+30) | **processing**: waiting taken t+0 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #1 offered(v1) hold - fail 0 count 1@seq1 stop False next t+30.5 last None/None |
| 2 | t+31 | offer 1 silent; take: v1 again (offer 2, due t+61) | **processing**: waiting PROGRESS_STALLED@t+30 taken t+31 |  | canonical_ready | wiki not_ready | wiki=None | seq 1 target v1 served None offer #2 offered(v1) hold - fail 1 count 2@seq1 stop False next t+62 last expired/v1 |
| 3 | t+35 | v2 accepted: offer 2 kept (hold end t+65) | **processing**: waiting PROGRESS_STALLED@t+30 taken t+31 | **processing**: waiting PROGRESS_STALLED@t+30 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v1) hold t+65 fail 0 count 2@seq1 stop False next t+35 last expired/v1 |
| 4 | t+36 | offer 1's holder reports skipped: v1's seq acknowledged | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+31 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #2 offered(v1) hold t+65 fail 0 count 2@seq1 stop False next t+35 last expired/v1 |
| 5 | t+37 | kept token (offer 2) confirms: done | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+31 | **processing**: waiting | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer -(v1) hold - fail 0 count 2@seq1 stop False next t+37 last skipped/v1 |
| 6 | t+37 | take: ['v2'] | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+31 | **processing**: waiting taken t+37 | canonical_ready | wiki not_ready | wiki=None | seq 2 target v2 served None offer #3 offered(v2) hold - fail 0 count 1@seq2 stop False next t+67.5 last skipped/v1 |
| 7 | t+40 | v2 written and done | **succeeded**: skipped OLD_ROUND_SKIPPED@db taken t+31 | **succeeded**: served | ready | wiki ready 2 | wiki=v2 | seq 2 target v2 served v2 offer -(v2) hold - fail 0 count 1@seq2 stop False next t+41.5 last done/v2 |

- FAIL s14-kept-token-gets-done check 3 no-old-round at step 3 (t+35, v2 accepted: offer 2 kept (hold end t+65)): newer row wiki PROGRESS_STALLED at t+30: an older offer's due

TOTAL check failures: 11
