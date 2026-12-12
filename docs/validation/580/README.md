# #580 The PDF inference worker's memory across many conversions

**Verdict: growth.** One `paper-pdf@1` inference container fed the 20 corpus papers one at a time
grew from 1.78 GiB of anonymous memory after its first paper to 4.31 GiB after its 19th, and
was OOMKilled at its 5 GiB limit in the first group of paper 20, after 501 pages. Its restarted
container was OOMKilled again 18 minutes and 348 pages later, also in the first group of a
paper. Each paper on a fresh container stayed at or under 2.55 GiB (`memory.peak`).
Inside a fresh container, repeating `parse_group` and `assemble` on one paper left more anonymous
memory after each pass (2.07, 2.22, 2.60 GiB after `gc.collect()`) with the Python object count
flat (555,329 at each pass end); one glibc `malloc_trim(0)` took 2.60 to 1.53 GiB. The worker
now calls `malloc_trim(0)` after every inference Activity (`kp_canonicalization.memory.release`,
called from `Inference._run` in `kp_canonicalization.worker`), without the probe's
`gc.collect()` before it. **After the fix** (an image built from it, the same two passes on one container): no OOM kill
over 1,102 pages, `memory.peak` 3.83 GiB, idle anonymous memory rising from 1.41 GiB after the
first paper to about 2.0 by the ninth (220 pages) and staying at 1.76-2.38 from there to the end
of pass 2, papers 16 and 20 aside.

**Decision (main line, 2026-12-13): the fix is accepted.** The ticket's acceptance, that the same
two passes no longer exceed the 4 Gi request after the change, is met: `memory.peak` 3.83 GiB,
no OOM kill. The stricter reading of "flat" written before the after run is not met
([After the fix](#after-the-fix)); the replacement of the converting process is not started.

Seconds per page do not grow with the container's age: the same paper parses at the same rate
early and late in a container, and the 1.28 against 2.45 s/page of the run that found the OOM is
the paper mix (below).

Papers are third-party and stay outside git; the files here hold timings, counts and memory
only.

## How it ran

- **Where:** the kind cluster of the #573 release rehearsal (`kp-573`, Kubernetes v1.34.3,
  image `kp-canonicalization:rehearsal-573`,
  `sha256:770cc9b75edad6061366ab87eaebc05ce24f29a31a70af65bc9765a9b34ef26a`, built from
  `de93eca7`), with the model services replaced by the instant stand-in. Its `paper-pdf@1`
  inference Deployment has one replica with one Activity slot; requests 2 CPU / 3 Gi, limits
  4 CPU / 5 Gi (the chart's limits; the chart requests 4 CPU and 4 Gi). The cluster ran in Docker
  Desktop on an Apple M5 Pro (VM: 18 CPUs, 23.4 GiB, kernel 7.0.14-linuxkit, transparent huge
  pages `always`). The cluster was chosen over #80's harness because it holds the container that
  was OOMKilled.
- **Submission:** #510's driver (`tools.e2e.run --scenarios none --files <one pdf>`), one paper
  at a time; [`run.sh`](run.sh) starts the next paper only when that paper's `paper-pdf`
  workflow has closed and no workflow runs in namespace `kp`. Each submission is a new Document,
  so nothing is reused: none of the 242 `parse_group` executions of the sequential run took under
  0.2 s, and none returned `reused`.
- **Memory:** [`sampler.py`](sampler.py) reads the inference container's cgroup from inside the
  kind node every second (`memory.current`, `memory.peak`, `memory.stat`'s `anon` and `file`,
  `cpu.stat`, `memory.events`) and the worker process's `/proc` status. `anon` is the growth
  signal: `memory.current` adds page cache, which the kernel reclaims before an OOM kill (after
  an in-place container restart it held about 0.8 GiB of cache from the weight check).
  [`snap.sh`](snap.sh) takes the cgroup and the process's mappings at each paper's end.
  `memory.current` and `memory.peak` are read in one call and `memory.stat` in the next, and the
  kernel flushes the per-CPU counters behind `memory.stat` lazily, so the two are not an exact
  pair (inference: the flush; not measured). One sample in 9,479 shows it: at 20:20:47 UTC, in
  the control's paper 07, `anon` read 1.96 GiB against `memory.current` 1.65 and `memory.peak`
  1.95, with the process's `RssAnon` 1.58 GiB; the samples before and after read 1.68 and 1.46.
  That sample is the control table's anon max of 1.96 for paper 07 (its next highest is 1.68).
  `analyze.py` prints the count of such samples: 1 of 6,429 in the first file, 0 of 3,050 in the
  after run's.
- **Activity times:** from the workflow histories of the platform's Temporal
  ([`analyze.py`](analyze.py)); the samples and the history share the kind VM's clock.
- **Idle points:** the worker is idle between papers; within a paper Activities follow each other
  within milliseconds, so a 1 s sample cannot be attributed to one Activity. Memory per paper is
  read just before its first inference Activity and just after its last. The per-Activity values
  in `seq-activities.csv` (the issue's "`memory.current` at each Activity's end") are the first
  sample after the close, often already inside the next Activity.
- **Order (2026-12-12 UTC):** sequential run 19:08-20:02 (two passes of the 20 papers, files in
  name order, on one fresh container and its restarts), the probe 20:02-20:11, the control
  20:11-20:40 (a fresh container per paper), the probe at failure scale 20:40-20:55. The
  sequential run stopped after pass 2; a race let one paper of pass 3 (01) through, and it is
  reported. During the control's paper 09, a 20 s local test run that parses a 3-page synthetic
  PDF overlapped its groups 21-28 and its `enrich_local` (6.3 of its 120.4 parse seconds).
  Earlier in the control (about 20:11-20:17, papers 01-05) the same machine also ran this
  branch's lint, type and unit-test checks (two of them importing docling) and two small Linux
  test containers. The control's rates agree with the passes' (a paper's fresh-container s/page
  is 0.89 to 1.17 times its mean over the two passes, median 1.02), so the load did not show in
  them; it is not excluded either.
  The OOM-killed attempt of a group is not in the history (Temporal records the started event of
  the last attempt only), so its group's seconds are left out of s/page.

## Sequential passes

Containers: **A** the fresh one (19:08:05 UTC), **B** A restarted after its OOM kill (19:32:05),
**C** B restarted after its own (19:50:08). "Pages before" counts the container's parsed pages
before the paper. Memory in GiB. s/page is the paper's `parse_group` seconds over its pages,
without a container's first group (model load) and without a retried group; CPU cores is CPU
time over wall time in those groups (the limit is 4).

| Pass, paper | Container | Pages before | Pages | s/page | CPU cores | Idle anon before | Anon max | `memory.current` max | Idle anon after | `memory.peak` after |
|---|---|---|---|---|---|---|---|---|---|---|
| p1 01-2608.27454v1 | A | 0 | 28 | 2.55 | 3.88 | 0.29 | 1.84 | 1.98 | 1.78 | 2.19 |
| p1 02-2603.02766v1 | A | 28 | 22 | 0.98 | 4.39 | 1.78 | 2.33 | 2.46 | 2.04 | 2.54 |
| p1 03-2603.25158v5 | A | 50 | 25 | 3.55 | 3.87 | 2.04 | 2.80 | 2.92 | 2.19 | 3.08 |
| p1 04-2605.23904v2 | A | 75 | 27 | 2.72 | 3.97 | 2.19 | 2.99 | 3.11 | 2.58 | 3.23 |
| p1 05-2602.08234v2 | A | 102 | 31 | 2.40 | 3.99 | 2.58 | 3.31 | 3.41 | 2.88 | 3.51 |
| p1 06-2606.14239v2 | A | 133 | 29 | 3.20 | 3.88 | 2.88 | 3.47 | 3.51 | 2.99 | 3.67 |
| p1 07-2504.15228v2 | A | 162 | 18 | 1.42 | 4.19 | 2.99 | 3.67 | 3.73 | 3.25 | 3.78 |
| p1 08-2505.20286v1 | A | 180 | 12 | 1.94 | 3.93 | 3.25 | 3.67 | 3.73 | 3.09 | 3.80 |
| p1 09-2502.12110v11 | A | 192 | 28 | 4.52 | 3.88 | 3.09 | 3.70 | 3.76 | 3.37 | 3.94 |
| p1 10-2509.25140v2 | A | 220 | 30 | 2.24 | 3.88 | 3.37 | 3.87 | 3.92 | 3.38 | 4.02 |
| p1 11-2508.19828v5 | A | 250 | 20 | 2.61 | 3.89 | 3.38 | 4.15 | 4.21 | 3.49 | 4.42 |
| p1 12-2508.16153v2 | A | 270 | 28 | 2.43 | 3.97 | 3.49 | 4.03 | 4.09 | 3.56 | 4.42 |
| p1 13-2601.01885v3 | A | 298 | 27 | 1.69 | 4.12 | 3.56 | 4.17 | 4.22 | 3.59 | 4.42 |
| p1 14-2607.03726v1 | A | 325 | 16 | 2.11 | 4.01 | 3.59 | 4.10 | 4.17 | 3.84 | 4.42 |
| p1 15-2610.05923v1 | A | 341 | 27 | 3.15 | 3.87 | 3.84 | 4.47 | 4.54 | 3.96 | 4.67 |
| p1 16-2505.22954v1 | A | 368 | 64 | 1.07 | 4.32 | 3.96 | 4.67 | 4.74 | 4.47 | 4.91 |
| p1 17-2506.10943v1 | A | 432 | 22 | 1.49 | 4.13 | 4.47 | 4.71 | 4.79 | 4.13 | 4.91 |
| p1 18-2511.16043v1 | A | 454 | 18 | 2.79 | 3.92 | 4.13 | 4.84 | 4.92 | 4.19 | 4.95 |
| p1 19-2511.10395v1 | A | 472 | 29 | 1.83 | 4.02 | 4.19 | 4.93 | 4.97 | 4.31 | 5.00 |
| p1 20-2505.03335v1 (OOM: A killed in its group 1-5; idle before is the restarted container's) | B | 0 | 50 | 1.66 | 4.11 | 0.29 | 2.27 | 3.11 | 2.24 | 3.33 |
| p2 01-2608.27454v1 | B | 50 | 28 | 2.10 | 4.0 | 2.24 | 2.67 | 3.54 | 2.40 | 3.65 |
| p2 02-2603.02766v1 | B | 78 | 22 | 0.98 | 4.44 | 2.40 | 2.87 | 3.73 | 2.34 | 3.82 |
| p2 03-2603.25158v5 | B | 100 | 25 | 3.46 | 3.92 | 2.34 | 2.92 | 3.81 | 2.64 | 3.94 |
| p2 04-2605.23904v2 | B | 125 | 27 | 2.64 | 4.01 | 2.64 | 3.25 | 4.05 | 2.96 | 4.20 |
| p2 05-2602.08234v2 | B | 152 | 31 | 2.29 | 4.03 | 2.96 | 3.72 | 4.39 | 3.19 | 4.48 |
| p2 06-2606.14239v2 | B | 183 | 29 | 3.19 | 3.89 | 3.19 | 3.86 | 4.53 | 3.39 | 4.75 |
| p2 07-2504.15228v2 | B | 212 | 18 | 1.37 | 4.08 | 3.39 | 4.05 | 4.70 | 3.67 | 4.79 |
| p2 08-2505.20286v1 | B | 230 | 12 | 1.65 | 4.0 | 3.67 | 4.11 | 4.74 | 3.59 | 4.86 |
| p2 09-2502.12110v11 | B | 242 | 28 | 4.39 | 3.89 | 3.59 | 4.37 | 4.93 | 4.06 | 5.00 |
| p2 10-2509.25140v2 | B | 270 | 30 | 1.94 | 4.0 | 4.06 | 4.54 | 4.95 | 3.95 | 5.00 |
| p2 11-2508.19828v5 | B | 300 | 20 | 2.53 | 3.94 | 3.95 | 4.72 | 4.97 | 4.18 | 5.00 |
| p2 12-2508.16153v2 | B | 320 | 28 | 2.38 | 3.96 | 4.18 | 4.75 | 4.82 | 4.22 | 5.00 |
| p2 13-2601.01885v3 (OOM: B killed in its group 1-5; idle before is the restarted container's) | C | 0 | 27 | 1.56 | 4.16 | 0.29 | 1.53 | 2.35 | 1.38 | 2.55 |
| p2 14-2607.03726v1 | C | 27 | 16 | 2.06 | 3.83 | 1.37 | 2.04 | 2.90 | 1.72 | 3.13 |
| p2 15-2610.05923v1 | C | 43 | 27 | 2.78 | 3.9 | 1.72 | 2.54 | 3.40 | 2.09 | 3.52 |
| p2 16-2505.22954v1 | C | 70 | 64 | 0.97 | 4.27 | 2.09 | 3.27 | 4.14 | 3.17 | 4.38 |
| p2 17-2506.10943v1 | C | 134 | 22 | 1.41 | 4.16 | 3.17 | 3.68 | 4.54 | 3.05 | 4.59 |
| p2 18-2511.16043v1 | C | 156 | 18 | 2.71 | 3.94 | 3.05 | 3.71 | 4.56 | 3.11 | 4.66 |
| p2 19-2511.10395v1 | C | 174 | 29 | 1.87 | 3.89 | 3.11 | 3.79 | 4.63 | 3.21 | 4.71 |
| p2 20-2505.03335v1 | C | 203 | 50 | 1.86 | 4.0 | 3.21 | 4.45 | 5.00 | 4.21 | 5.00 |
| p3 01-2608.27454v1 | C | 253 | 28 | 2.17 | 4.0 | 4.21 | 4.34 | 4.87 | 3.98 | 5.00 |

What the table shows:

- **The idle baseline rises with the container's pages.** A: 1.78 GiB after paper 1, 2.88
  after 5, 3.38 after 10, 3.96 after 15, 4.31 after 19 (501 pages). B: 2.24 after its first 50
  pages, 3.19 after 183, 4.22 after 348. C: 1.38 after 27, 3.17 after 134, 4.21 after 253. It
  dips now and then (A: 3.25 to 3.09 over paper 08). A least-squares line through each
  container's idle points after each paper rises 0.51 GiB per 100 pages in A, 0.75 in B and
  1.04 in C.
- **The rise within a paper does not grow with age.** Anon max minus idle before is 0.13 to
  1.24 GiB per paper (A's first paper, which loads the models, and the papers that follow a kill
  left out), and larger in the young container C than in A for the same paper (paper 16: 1.18
  in C at 70 pages before, 0.71 in A at 368 pages before).
- **Two OOM kills**, both of the worker's only process, both at 4.98 GiB of anonymous RSS in the
  kernel's log (5,224,464 and 5,216,620 kB):

| Kill | Container age | Pages parsed before | In flight | Previous Activity closed | Retry started after the kill |
|---|---|---|---|---|---|
| 19:32:05 UTC | A, 24.0 min | 501 (papers 01-19 of pass 1) | paper 20, group 1-5 | 8.0 s before (paper 19's `enrich_local`) | 59.0 s |
| 19:50:08 UTC | B, 18.1 min | 348 (paper 20 of pass 1 and papers 01-12 of pass 2) | paper 13, group 1-5 | 10.0 s before (paper 12's `enrich_local`) | 59.1 s |

  In #573's run the kill came 2 s into paper 20's group 36-40, after 91 minutes and more than
  200 Activities ([Evidence](#evidence)). Three kills, three different groups, each after
  hundreds of pages: the group in flight is where the limit was crossed, not what crossed it.

## Control: a fresh container per paper

`kubectl rollout restart` before each paper; the same measurements. "Pages before" is 0 for
every paper; s/page here leaves out the first group, which loads the models.

| Paper | Pages | s/page | CPU cores | First group s (model load) | Idle anon before | Anon max | `memory.current` max | Idle anon after | `memory.peak` |
|---|---|---|---|---|---|---|---|---|---|
| 01-2608.27454v1 | 28 | 2.24 | 4.0 | 4.98 | 0.29 | 1.74 | 1.89 | 1.69 | 2.18 |
| 02-2603.02766v1 | 22 | 0.89 | 4.55 | 5.07 | 0.29 | 1.45 | 1.53 | 1.24 | 1.76 |
| 03-2603.25158v5 | 25 | 3.19 | 3.91 | 22.36 | 0.29 | 1.66 | 1.72 | 1.54 | 1.79 |
| 04-2605.23904v2 | 27 | 2.90 | 3.97 | 5.21 | 0.29 | 1.77 | 1.89 | 1.63 | 1.99 |
| 05-2602.08234v2 | 31 | 2.50 | 3.99 | 5.15 | 0.29 | 1.68 | 1.75 | 1.62 | 1.91 |
| 06-2606.14239v2 | 29 | 3.37 | 3.97 | 5.07 | 0.29 | 1.66 | 1.77 | 1.51 | 1.93 |
| 07-2504.15228v2 | 18 | 1.42 | 4.08 | 5.26 | 0.29 | 1.96 | 1.75 | 1.46 | 1.95 |
| 08-2505.20286v1 | 12 | 2.03 | 4.23 | 5.03 | 0.29 | 1.37 | 1.42 | 1.11 | 1.61 |
| 09-2502.12110v11 | 28 | 5.02 | 3.9 | 4.99 | 0.29 | 1.57 | 1.64 | 1.57 | 1.78 |
| 10-2509.25140v2 | 30 | 2.12 | 4.01 | 5.27 | 0.29 | 1.90 | 2.01 | 1.74 | 2.15 |
| 11-2508.19828v5 | 20 | 2.94 | 3.92 | 5.15 | 0.29 | 1.88 | 1.93 | 1.75 | 2.09 |
| 12-2508.16153v2 | 28 | 2.53 | 3.96 | 5.11 | 0.29 | 1.68 | 1.75 | 1.59 | 1.89 |
| 13-2601.01885v3 | 27 | 1.58 | 4.18 | 6.57 | 0.29 | 1.60 | 1.66 | 1.34 | 1.70 |
| 14-2607.03726v1 | 16 | 2.45 | 4.04 | 5.05 | 0.29 | 1.38 | 1.43 | 1.31 | 1.77 |
| 15-2610.05923v1 | 27 | 3.03 | 3.94 | 8.83 | 0.29 | 1.79 | 1.83 | 1.81 | 2.01 |
| 16-2505.22954v1 | 64 | 0.91 | 4.41 | 5.11 | 0.29 | 2.24 | 2.31 | 2.14 | 2.55 |
| 17-2506.10943v1 | 22 | 1.47 | 4.29 | 5.06 | 0.29 | 1.53 | 1.58 | 1.17 | 1.67 |
| 18-2511.16043v1 | 18 | 3.19 | 3.98 | 5.27 | 0.29 | 1.56 | 1.60 | 1.44 | 1.76 |
| 19-2511.10395v1 | 29 | 1.76 | 4.11 | 5.23 | 0.29 | 1.81 | 1.85 | 1.65 | 1.86 |
| 20-2505.03335v1 | 50 | 1.67 | 4.1 | 5.24 | 0.29 | 2.26 | 2.32 | 2.19 | 2.46 |

Over the 20 fresh containers: `memory.peak` 1.61 to 2.55 GiB (paper 16, 64 pages, the highest; paper 20 2.46), anon max 1.37 to 2.26, idle anon after the paper 1.11 to 2.19. No OOM kill, no retry, no reused group.

## Seconds per page over time

- Same paper, early and late in a container (s/page, pass 1 against pass 2, container pages
  before in brackets): 02 0.98 (28) and 0.98 (78); 03 3.55 (50) and 3.46 (100); 09 4.52 (192)
  and 4.39 (242); 16 1.07 (368) and 0.97 (70); 19 1.83 (472) and 1.87 (174); fresh container
  02 0.89, 03 3.19, 09 5.02, 16 0.91, 19 1.76. Over all 20 papers (page-weighted): pass 1 2.25,
  pass 2 2.15, fresh containers 2.26 s/page; a paper's fresh-container rate is 0.89 to 1.17
  times its mean over the two passes (median 1.02). No paper is slower late in a container; the
  rate is the paper's.
- CPU: 3.8 to 4.55 cores in every paper's groups (the 4-CPU limit; the excess is the 1 s
  sampling's edges), so the worker is CPU-bound at its limit throughout and memory does not
  slow it.
- The 1.28 against 2.45 s/page of #573's run is its paper mix. Its phase 1 ran papers 08, 13 and
  16; here those three average 1.33 s/page in pass 1, 1.20 in pass 2 and 1.22 on fresh
  containers (page-weighted), and the other 17 papers 2.46, 2.37 and 2.50.

## Where it grows

**Process memory, anonymous, in the C heap.** The idle points' `file`, `shmem`, `anon_thp` and
thread count are the `idle_*_after` columns of [`seq-papers.csv`](seq-papers.csv). Not page
cache (`file` stayed 0.03-0.08 GiB in A, and the kernel reclaims it before a kill), not shared
memory (`shmem` 4 KiB), not threads (77-78 at every idle point). Transparent huge pages are not
needed for it: in A, `anon` grew from 1.78 to 4.31 GiB while `anon_thp` stayed at 0.62-0.71
GiB. In B and C `anon_thp` did rise with `anon` (B: 1.04 to 1.75 GiB while `anon` went from
2.24 to 4.22; C: 0.66 to 1.52 while `anon` went from 1.38 to 4.21), so how much huge pages add
on a node set to `always` is not separated here.

The mappings do not say which allocator holds it: at A's idle points the growth spreads over
the main heap, the 64 MiB-aligned glibc arena heaps and other anonymous mappings over 2 MiB,
whose mix shifts from snapshot to snapshot (merged mappings defeat a classification by
address). So the probe below asked the process instead.

**The probe** ([`probe.py`](probe.py), [`probe.sh`](probe.sh)): on a fresh, idle inference
container, `kubectl exec` runs a second Python process that calls the worker's own
`pipeline.parse_group` on each five-page group of paper 20 (50 pages) and then
`pipeline.assemble`, on a 22-thread pool as `asyncio.to_thread` does, three passes (phase A),
then one `malloc_trim(0)`, then three more passes with `malloc_trim(0)` after every call (phase
B). After each call it records `RssAnon`, then `RssAnon` after `gc.collect()` with the count of
objects the collector tracks. The worker process sat idle beside it in the same cgroup; nothing
else ran.

| Point | `RssAnon` | after `gc.collect()` | after `malloc_trim(0)` | objects tracked |
|---|---|---|---|---|
| start (imports only) | 0.25 | | | |
| A, pass 1 end (after `assemble`) | 2.18 | 2.07 | | 555,329 |
| A, pass 2 end | 2.35 | 2.22 | | 555,329 |
| A, pass 3 end | 2.70 | 2.60 | 1.53 (one trim) | 555,329 |
| B, pass 1 end | 1.83 | 1.73 | 1.39 | 555,332 |
| B, pass 2 end | 1.80 | 1.70 | 1.36 | 555,332 |
| B, pass 3 end | 1.85 | 1.75 | 1.41 | 555,332 |
| highest after any call | A 2.70 | | B 1.87 (before its trim) | |

GiB. Within a pass the object count rises (the probe holds the pass's pages for `assemble`) and
falls back at its end. Each trim in phase B returned 0.03 to 0.34 GiB (mean 0.11) after `gc.collect()`.

Reading it:

- The Python objects do not accumulate: the count at each pass end is the same, and
  `gc.collect()` freed 0.14 GiB at most. So it is not a reference kept by our code or docling's.
- The memory is freed but kept: one `malloc_trim(0)` returned 1.07 GiB of the 2.60, and with a
  trim after each call the pass ends stay at 1.36-1.41 GiB. Every trim here followed a
  `gc.collect()`; the worker trims without one. It is glibc keeping freed heap
  memory in its arenas; that docling's per-conversion stage threads spread it over many arenas
  is an inference, not measured.
- Not covered by the probe: `enrich_local` (RapidOCR and table status, onnxruntime). Its share
  of the worker's growth is not measured.

**At failure scale** (the probe again, after the control, on another fresh container: ten passes
of paper 20, 500 pages, `malloc_trim(0)` after every call; container A died after 501):

| Pass | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| `RssAnon` after the pass's trim, GiB | 1.21 | 1.38 | 1.42 | 1.38 | 1.35 | 1.52 | 1.62 | 1.58 | 1.54 | 1.55 |

The trimmed level still rose 0.31 GiB over the first six passes, then stayed at 1.52-1.62 over
the last five. The probe process's highest RSS was 2.56 GiB (`VmHWM`); the cgroup, with the idle
worker beside it, peaked at 2.75 GiB (`memory.peak`, anon at most 2.44); these come from the 1 s
samples of the two probe windows, summarized in [`probe-windows.json`](probe-windows.json). The 110 trims took 1.5
to 8.0 ms (median 3.8) on this heap. Without the trim, three passes had already reached 2.60
GiB after `gc.collect()` (the first probe).

## The three outcomes

| Outcome | For it | Against it |
|---|---|---|
| **1. Grows with conversions** (chosen) | idle anon 1.78 to 4.31 GiB over 19 papers in A; idle slopes of 0.51, 0.75 and 1.04 GiB per 100 pages in A, B and C; two kills after 501 and 348 pages, in ordinary first groups; the probe's pass ends 2.07, 2.22, 2.60 GiB on one paper repeated | |
| 2. That group is heavy | | the kills were in three different groups (#573's 36-40, here 1-5 of paper 20 and of paper 13), each after hundreds of pages; paper 20 alone on a fresh container peaked at 2.46 GiB (`memory.peak`; #80 measured 3.21 on an older image and harness), paper 16 at 2.55; no paper's transient over its idle baseline exceeded 1.24 GiB |
| 3. Neither | | outcome 1's numbers |

## The fix

`kp_canonicalization.memory.release()` calls glibc's `malloc_trim(0)` (a no-op without glibc), and
`Inference._run` calls it when each `parse_group`, `assemble` or `enrich_local` ends, failed or
not, on the event loop (1.5 to 8.0 ms in the probe, with one Activity slot). In glibc 2.36
`malloc_trim(0)` returns every whole free page inside every arena, but trims the top chunk of
the main arena only, not of the thread arenas (the man page: "thread heaps do not" honour the
pad). Tests: `tests/test_memory.py` frees 200 MiB of pinned 64 KiB
blocks in a thread and shows them resident until `release()` (with the control that they stay
resident without it; Linux only, it runs in CI), and `tests/test_worker.py` checks that every
inference Activity calls it.

The evidence for it is the after run on the cluster ([After the fix](#after-the-fix)): the
worker itself, `enrich_local` included, with the trim and no `gc.collect()`. The probe supports
it: the worker's own `parse_group` and `assemble` over 500 pages, with a `gc.collect()` and then
a trim after each call, stayed at 1.21-1.62 GiB between passes and peaked at 2.75 GiB in the
cgroup.

Not measured: `enrich_local`'s share on its own; the level past 1,102 pages; what holds the
about 2 GiB the worker keeps between papers after the trim (one candidate is the free top chunk
of each thread arena, which `malloc_trim` leaves); and the markdown family's inference worker,
which runs RapidOCR and has no such call.

## After the fix

Image `kp-canonicalization:580-after` (`sha256:5811cf86909d6a3e499ebe0c4ae0eea28a181cfd6e64600a19c4066a065665f8`,
in the node `b98004235e7e`), built with the product tree's Dockerfile from the #573 clone of
`kp-canonicalization` with `memory.py` and `worker.py` taken from `6333899e`: the clone's
`src/kp_canonicalization` equals `de93eca7`'s, and between `de93eca7` and `6333899e` only those
two files of the package changed (the Dockerfile, `pyproject.toml` and `uv.lock` did not). Only
the inference Deployment was pointed at it, for the run, then set back to `rehearsal-573`. The
same `run.sh seq OUT 2` and sampler, 2026-12-12 21:04-21:55 UTC, one fresh container, both
passes in full, nothing else on the machine running docling.

Criteria, set by the main line before the run: the idle anonymous memory at paper ends stays
flat over both passes; no OOM kill; `memory.peak` under 4 GiB. The ticket's own acceptance is
the last two: the same two passes no longer exceed the 4 Gi request. "Flat" was read, also before
the run, as a least-squares slope of the idle points of at most 0.05 GiB per 100 pages, and each
paper's pass-2 idle point within 0.25 GiB of its pass-1 one. `analyze.py accept` checks all four
and exits 1 when the ticket's two fail; on the after run it printed:

```
pass  no OOM kill: 0 containers OOM-killed
pass  memory.peak < 4 GiB: 3.83 GiB
FAIL  flat: idle slope <= 0.05 GiB per 100 pages: 0.06
FAIL  flat: pass 2 within 0.25 GiB of pass 1, same paper: -0.35 to +0.95 over 20 papers
```

(exit 0; on the run before the fix all four fail and it exits 1).

| | Before (containers A, B, C) | After (one container) |
|---|---|---|
| Pages parsed | 1,130 (two kills, pass 3 cut to paper 01) | 1,102 (both passes, no kill) |
| OOM kills | 2 (after 501 and 348 pages) | **0** |
| `memory.peak` | 5.00 GiB (the limit) | **3.83 GiB** (during pass 1's paper 16, 368 pages in) |
| Highest idle anon at a paper end | 4.47 GiB | 2.91 GiB (after paper 16 of pass 2) |
| Highest anon within a paper | 4.93 GiB | 3.48 GiB |
| Idle-point slope, GiB per 100 pages | 0.51 (A), 0.75 (B), 1.04 (C) | **0.06** over both passes; 0.23 in pass 1, 0.05 in pass 2 |
| s/page, page-weighted, pass 1 / pass 2 | 2.25 / 2.15 | 2.18 / 2.18 |

| Idle anon after paper (GiB) | Before | After |
|---|---|---|
| pass 1, paper 01 | 1.78 (A) | 1.41 |
| pass 1, paper 05 | 2.88 (A) | 1.72 |
| pass 1, paper 10 | 3.38 (A) | 1.96 |
| pass 1, paper 15 | 3.96 (A) | 2.16 |
| pass 1, paper 19 | 4.31 (A) | 2.19 |
| pass 1, paper 20 | killed in A; 2.24 in B | 2.81 |
| pass 2, paper 05 | 3.19 (B) | 2.02 |
| pass 2, paper 10 | 3.95 (B) | 2.15 |
| pass 2, paper 15 | 2.09 (C, 2 papers after B's kill) | 1.93 |
| pass 2, paper 19 | 3.21 (C) | 2.23 |
| pass 2, paper 20 | 4.21 (C) | 2.45 |

Against the criteria:

- **No OOM kill: met.** `memory.events` `oom_kill` stayed 0 and the container never restarted.
- **`memory.peak` under 4 GiB: met**, at 3.83 GiB, 0.17 GiB under. The peak came within pass
  1's paper 16 (64 pages), whose anonymous memory rose 1.30 GiB over its idle point (1.40 in
  pass 2); no later paper exceeded it.
- **Idle flat over both passes: not met as written.** The slope over both passes is 0.06 GiB
  per 100 pages against 0.05, and pass 2's idle points sit 0.30 to 0.95 GiB above pass 1's for
  papers 01-06 (+0.12 to +0.46 for 07-11, -0.35 to +0.05 for 12-20). The rise is in pass 1:
  1.41 GiB after the first paper to 2.00 after the ninth (220 pages), then 1.76-2.38 through to
  the end of pass 2 (papers 16 and 20 end higher, 2.45-2.91, and the next paper ends lower
  again); pass 2's own slope is 0.05. Before the fix, container A passed 4.3 GiB and was
  killed.

What this shows: the trim turns the climb to the limit into a rise that levels off at about
2 GiB idle after the first ~220 pages. What it does not show: whether the level stays there
past 1,102 pages.

**Decision:** the main line accepted the fix on the ticket's acceptance (no OOM kill,
`memory.peak` 3.83 GiB under the 4 Gi request). The stricter "flat" failed as written (slope 0.06
against 0.05; pass 2's papers 01-06 0.30 to 0.95 GiB above pass 1) because the idle level rises
over the first ~220 pages and then holds at 1.76-2.38 GiB (pass 2 alone: slope 0.05). The
replacement of the converting process was not started.

Files: [`after-papers.csv`](after-papers.csv), [`after-activities.csv`](after-activities.csv);
the raw samples, snapshots and marks are hashed in [`raw-sha256.txt`](raw-sha256.txt) (`after-*`).
No `parse_group` took under 0.2 s and none was retried.

## For the main line

- **The chart's limit:** no change is shown to be needed. With the fix, two passes (1,102
  pages) on one container peaked at 3.83 GiB, under the chart's 4 Gi request and 5 Gi limit.
- **The margin is thin:** 0.17 GiB under the 4 Gi request, set by the 64-page paper's transient
  (its anonymous memory rose 1.30 GiB over the idle level, 1.40 in pass 2). A longer document
  on the same idle level may cross the request.
- **Not measured:** the idle level beyond 1,102 pages.
- **Next remedy:** if PROD shows the memory climbing again, replacing the converting process
  every N Activities, the issue's other remedy.
- **The cost of a kill:** the in-flight group's retry started 59.0 and 59.1 s after the kill
  (the 60 s heartbeat timeout), plus the group's own seconds again. Whether to shorten the
  timeout is not this ticket's.
- **Capacity (#80, #93 §8):** s/page does not degrade with a container's age; it depends on the
  paper (0.95 to 4.52 in the sequential passes before and after the fix; the control's 0.89 to
  5.02 includes paper 09, which a local docling test run overlapped). #80's 0.96-2.40 s/page alone covers only part of this corpus's range.
- Environment: transparent huge pages were `always` here, and glibc 2.36 is the image's
  (Debian bookworm). A PROD node's settings may change the numbers, not the mechanism.

## Run

Environment for both scripts: `KUBECONFIG` (the cluster, namespace `kp`), `CORPUS` (the papers),
`E2E_ROOT` and `E2E_CONFIG` (a checkout running #510's driver and its config), `KIND_NODE`;
Temporal's frontend forwarded to 127.0.0.1:18985. One heavy job: run them under
`scripts/heavy-lock`.

```sh
.venv/bin/python -I docs/validation/580/sampler.py OUT/samples.jsonl &   # until the end
bash docs/validation/580/run.sh seq OUT/seq 2           # two passes, one container
bash docs/validation/580/probe.sh OUT/probe 20 3 3      # the in-container probe
bash docs/validation/580/probe.sh OUT/probe2 20 0 10    # 500 pages, trim after every call
bash docs/validation/580/run.sh fresh OUT/fresh         # the control
.venv/bin/python -I docs/validation/580/analyze.py OUT/seq OUT/samples.jsonl
.venv/bin/python -I docs/validation/580/analyze.py OUT/fresh OUT/samples.jsonl
.venv/bin/python -I docs/validation/580/analyze.py window OUT/samples.jsonl START END   # a probe
```

**The after measurement** is the same two passes against a cluster whose inference image is
built from the fix's commit (`scripts/split` or a product clone, `docker build`, `kind load`,
`kubectl set image` on the inference Deployment only), with its own samples file:

```sh
.venv/bin/python -I docs/validation/580/sampler.py OUT/after-samples.jsonl &
bash docs/validation/580/run.sh seq OUT/after 2
.venv/bin/python -I docs/validation/580/analyze.py OUT/after OUT/after-samples.jsonl
.venv/bin/python -I docs/validation/580/analyze.py accept OUT/after OUT/after-samples.jsonl
```

## Evidence

| File | What |
|---|---|
| [`seq-papers.csv`](seq-papers.csv), [`fresh-papers.csv`](fresh-papers.csv), [`after-papers.csv`](after-papers.csv) | The tables above, one row per paper (GiB, seconds), with the idle point's `file`, `shmem` (bytes), `anon_thp` and thread count |
| [`seq-activities.csv`](seq-activities.csv), [`fresh-activities.csv`](fresh-activities.csv), [`after-activities.csv`](after-activities.csv) | Every inference Activity: type, pages, attempt, start and close (epoch s, the VM's clock), container, its place in the container, CPU seconds, throttled periods, and the first sample after its close |
| [`probe.jsonl`](probe.jsonl), [`probe2.jsonl`](probe2.jsonl) | The probe and the probe at failure scale, one line per call (the first ran before `trim_ms` was added) |
| [`probe-windows.json`](probe-windows.json) | The cgroup and process figures over each probe's window, from the 1 s samples (`analyze.py window`) |
| [`oom-kills.json`](oom-kills.json) | The two kills here and #573's, with the kernel's RSS at each |
| [`raw-sha256.txt`](raw-sha256.txt) | Hashes of the raw files kept outside git: the 1 s samples, the snapshots with every anonymous mapping, the run marks, the pod states |

#573's run that found the OOM (`profile.txt`, `activities.csv`) is in the main line's local
archive, outside git.
