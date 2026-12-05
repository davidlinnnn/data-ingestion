# #372 The summary's execution layer at 1 MB and 20 MB

What #372 changed in `document-summary@3` (version unchanged) and the summary stage:

- **One verify request per chunk.** The map sentences of an ordinary chunk (whole sections) are
  judged in one request (`chunk_verify_request`); each sentence names its section and is judged
  against that section only. A failed sentence is repaired alone and its rewrite verified alone,
  as before. A chunk with one section with sentences (every part chunk) sends the per-section
  request it sent before. Going back to one verify per section is the one-line change noted in
  `chunk()` (and the note in `planned()`).
- **Each chunk Activity reads its excerpt.** `summary_sections` writes
  `excerpts/{index}.json` per chunk: the chunk's own sections (a part's text for a part chunk)
  and the headings of its outline window, so its size does not grow with the number of
  sections. The overview Activity reads the chunk results 16 at a time. The requests are the
  ones hashed before the change (`test_the_requests_are_those_hashed_before_372`).
- **Cap from the plan.** `planned(document)` estimates the requests of the chunk Activities and
  of the overview Activity as if every sentence were repaired once. The cap is
  `request_cap.per_planned_request (18) x planned + request_cap.extra (20)`; 18 is the smallest
  integer that keeps every #199 paper at or above its cap before #372 (40 x sections + 20; the
  closest paper needs 17.02).
- **Budget from the plan.** With `s = summary_s_per_request` (2.4 s, the DEV model's median in
  #353) and `n = summary_concurrency_per_document` (4), both profile runtime values:
  overview share = `ceil(overview requests / n) x s`; budget =
  `max(summary_budget_s, ceil(chunks / n) x 4 x s + overview share)`, 4 being a chunk's map,
  verify, repair and verify one after another. `summary_sections` computes both into the plan.
  The chunks run until the budget; the overview gets what is left, or its share when that is
  more, with a start-to-close timeout of that plus the slack. A plan of up to 16 chunks keeps
  900 s (about 300 chunks still would).
- **The overview Activity has at most `summary_concurrency_per_document` (4) requests in flight.**
- **A retried summary Activity reuses its stored answers.** Before #372 a retry sent every
  request again: receipts only counted toward the cap. Now each request whose earlier receipt
  has an answer (by `params_digest`) is answered from the stored response body.

No DEV model was called: the stand-in summary service (`tests/summary.py`) answered at once.
Laptop (Apple silicon) and the S3 stand-in: calls per request carry to PROD, seconds do not.

## End to end ([`run.py`](run.py), run 3e8b30)

Self-made Markdown on #353's harness, profile `markdown-dev.yaml` with `preflight.max_bytes`
raised to 21 MB in OUT only. The stand-in's map sentence is a run of 12 words; for the Chinese
file, written without spaces, that is a whole paragraph cut at 300 characters (about 900 of
`size()`), several times a real sentence, so its overview condenses much more than a real one
would.

| | en 1 MB | en 20 MB | zh 20 MB | en 20 MB, no headings |
|---|---|---|---|---|
| Sections / chunks | 710 / 119 | 14,361 / 2,394 | 14,577 / 2,430 | 1 / 2,583 |
| Requests: chunks / overview | 238 / 77 | 4,788 / 926 | 4,860 / 5,051 | 5,166 / 337 |
| Requests before #372 (one verify per section) | 845 (#369) | | | |
| Cap (before #372) | 33,842 (28,420) | 649,838 (574,460) | 659,468 (583,100) | 295,508 (60) |
| Summary seconds | 7.4 (15.5 in #369) | 145.5 | 218.6 | 145.5 |
| Overview Activity seconds | 1.1 | 14.7 | 76.4 | 6.6 |
| Summary worker peak RSS (MiB) | 211 | 940 | 1,029 | 566 |
| Orchestration worker peak RSS (MiB) | 247 | 1,460 | 1,583 | 579 |
| Budget s (overview share) | 900 (134) | 7,306 (1,555) | 7,411 (1,574) | 6,754 (552) |
| Outcome | complete | complete | complete | complete |

Store calls per request on the summary worker (`ops` in the evidence; `timed.py` names the kinds):

| Per request | en 1 MB | en 20 MB | zh 20 MB | no headings |
|---|---|---|---|---|
| Receipt `put_if_absent` + `put`, response `put_if_absent` | 3 | 3 | 3 | 3 |
| Cap entry claims (`put_if_absent request-cap`) | 1.92 | 1.74 | 1.42 | 1.84 |
| Cap probes at Activity start (`head request-cap`) | 5.24 | 9.46 | 5.55 | 10.72 |
| Excerpt write / read, chunk result write / read, receipt listing | 0.38 each | 0.42 each | 0.25 each | 0.47 each |
| All store calls | 12.5 | 16.7 | 11.4 | 18.4 |

The cap probes are #369's binary search over the claimed entries when an Activity starts: about
23 `head` calls per chunk Activity at 20 MB, 1.2 ms each here. They follow the number of chunk
Activities, not the requests. An excerpt write took 36 ms on the stand-in, 16 at a time.

**Seconds of one 20 MB document with a real model** (no repair; requests at 2.4 s, 4 in
flight): chunks `chunks / 4 x 2 x 2.4`, overview `requests / 4 x 2.4`. en: 2,873 + 556 = 3,429 s
(57 min); without headings: 3,100 + 202 = 3,302 s (55 min); zh with the stand-in's long
sentences: 2,916 + 3,031 = 5,947 s (99 min), within its 7,411 s budget but past its overview
share: `planned()` takes a run of a reduce to hold 200 statements, which 900-size statements do
not. With real sentences of about 35 words (about 200 of `size()`) the runs hold about 200.

## A retry of the overview Activity at 20 MB (`retry-20mb`)

The summary worker was killed (SIGKILL) after the overview Activity had 340 receipts, and a new
one started. Temporal retried the Activity after the 60 s heartbeat timeout.

| | |
|---|---|
| Overview requests, a run without the kill (`en-20mb`) | 926 |
| Overview requests with the kill and the retry | 928 (2 resent: the ones in flight at the kill) |
| Retry attempt seconds | 9.0 |
| Kill to summary done | 77.5 s (the heartbeat timeout, then the retry) |

The evidence's `same_digest_as_before_kill` (32; the field was renamed after the run, from
`resent`) counts the retry's requests whose digest was sent before the kill. The method itself
sends 60 identical requests twice in a 20 MB overview (`en-20mb` has them too), so the 2 above
come from comparing the two runs. With a real model the retry resends at most the 4 requests in
flight; before #372 it would have resent the 340 answered ones, about 204 s at 2.4 s and 4 in
flight.

## The cap beside the requests sent ([`caps.py`](caps.py))

#199's 21 stored papers (`caps.py papers`, sections from their stored runs, nothing committed):
no cap lower than before. "Sent" is the stored run's requests (`document-summary@2`, DEV model).

| Paper | Sections | Chunks | Cap before #372 | Planned requests | Cap | Sent (@2) |
|---|---|---|---|---|---|---|
| doc_03ccd0aeabb6ee74 | 52 | 11 | 2,100 | 172 | 3,116 | 71 |
| doc_217c1ac0884312b8 | 25 | 9 | 1,020 | 117 | 2,126 | 42 |
| doc_260727c7ed516cf3 | 22 | 6 | 900 | 100 | 1,820 | 37 |
| doc_2893fe5517a3b5ee | 30 | 13 | 1,220 | 165 | 2,990 | 65 |
| doc_44d8abc99ec95a80 | 29 | 4 | 1,180 | 80 | 1,460 | 33 |
| doc_4af90c2d57ab4210 | 31 | 8 | 1,260 | 128 | 2,324 | 49 |
| doc_605f35a5cd02c809 | 46 | 17 | 1,860 | 244 | 4,412 | 92 |
| doc_61cc0e44c3489a82 | 29 | 4 | 1,180 | 76 | 1,388 | 32 |
| doc_65afc6e12f6f7074 | 46 | 9 | 1,860 | 144 | 2,612 | 52 |
| doc_7513023f9880fd80 | 40 | 6 | 1,620 | 94 | 1,712 | 38 |
| doc_87f7f0f323b1671e | 34 | 11 | 1,380 | 142 | 2,576 | 56 |
| doc_89cfc9d890e318e0 | 50 | 8 | 2,020 | 127 | 2,306 | 63 |
| doc_97781b82ed43a330 | 24 | 6 | 980 | 86 | 1,568 | 39 |
| doc_9f3f43101583a993 | 50 | 8 | 2,020 | 132 | 2,396 | 51 |
| doc_b92a8992a78d58ef | 55 | 13 | 2,220 | 220 | 3,980 | 71 |
| doc_c206af4e792e9550 | 36 | 7 | 1,460 | 109 | 1,982 | 44 |
| doc_d9e08c61ab714304 | 43 | 10 | 1,740 | 155 | 2,810 | 57 |
| doc_e951bbb8557e172a | 31 | 4 | 1,260 | 80 | 1,460 | 32 |
| doc_ea284fb1a8809640 | 52 | 8 | 2,100 | 144 | 2,612 | 68 |
| doc_eb3e7a5a10d35205 | 33 | 7 | 1,340 | 102 | 1,856 | 38 |
| doc_fec32b521c4a1f79 | 48 | 8 | 1,940 | 144 | 2,612 | 59 |
papers 21, cap lower than before: 0

#371's shapes (`caps.py shapes`, the stand-in with 35-word sentences, in process): no shape past
its cap.

| Language | Size | Section chars | Sections | Chunks | Cap before #372 | Cap | Sent by chunks / overview | Budget s (overview share) |
|---|---|---|---|---|---|---|---|---|
| en | 1 MB | 1200 | 808 | 135 | 32,340 | 38,558 | 270 / 89 | 900 (154) |
| en | 1 MB | 5000 | 200 | 200 | 8,020 | 40,052 | 400 / 89 | 900 (134) |
| en | 1 MB | 20000 | 51 | 153 | 2,060 | 24,068 | 306 / 74 | 900 (130) |
| en | 1 MB | 100000 | 11 | 147 | 460 | 22,700 | 294 / 134 | 900 (228) |
| en | 1 MB | no headings | 1 | 129 | 60 | 15,968 | 258 / 40 | 900 (67) |
| zh | 1 MB | 1200 | 400 | 134 | 16,020 | 37,676 | 268 / 89 | 900 (134) |
| zh | 1 MB | 5000 | 97 | 194 | 3,900 | 35,768 | 388 / 78 | 900 (134) |
| zh | 1 MB | 20000 | 25 | 150 | 1,020 | 14,474 | 300 / 71 | 900 (62) |
| zh | 1 MB | 100000 | 5 | 135 | 220 | 18,704 | 270 / 80 | 900 (137) |
| zh | 1 MB | no headings | 1 | 125 | 60 | 15,536 | 250 / 40 | 900 (67) |
| en | 20 MB | 1200 | 16,051 | 2,676 | 642,060 | 725,924 | 5,352 / 1,237 | 8,148 (1,726) |
| en | 20 MB | 5000 | 3,995 | 3,995 | 159,820 | 770,276 | 7,990 / 1,226 | 11,297 (1,706) |
| en | 20 MB | 20000 | 999 | 2,997 | 39,980 | 424,424 | 5,994 / 662 | 8,160 (960) |
| en | 20 MB | 100000 | 201 | 2,691 | 8,060 | 389,324 | 5,382 / 1,979 | 9,751 (3,290) |
| en | 20 MB | no headings | 1 | 2,617 | 60 | 299,738 | 5,234 / 392 | 6,859 (571) |
| zh | 20 MB | 1200 | 8,078 | 2,693 | 323,140 | 730,316 | 5,386 / 1,182 | 8,196 (1,726) |
| zh | 20 MB | 5000 | 1,967 | 3,934 | 78,700 | 682,634 | 7,868 / 1,027 | 10,949 (1,502) |
| zh | 20 MB | 20000 | 492 | 2,952 | 19,700 | 262,352 | 5,904 / 386 | 7,565 (480) |
| zh | 20 MB | 100000 | 99 | 2,613 | 3,980 | 333,290 | 5,226 / 1,016 | 7,982 (1,704) |
| zh | 20 MB | no headings | 1 | 2,409 | 60 | 276,158 | 4,818 / 348 | 6,322 (533) |
shapes past their cap: 0

## Rerun

```sh
PYTHONPATH=. uv run --frozen python docs/validation/372/caps.py papers SECTIONS_JSON...
PYTHONPATH=. uv run --frozen python docs/validation/372/caps.py shapes
scripts/heavy-lock 372-summary -- .venv/bin/python docs/validation/372/run.py OUT en-1mb en-20mb zh-20mb none-20mb retry-20mb
```

OUT is outside the repo. The ports 9372, 7372, 7373, 8372 and 8373 must be free; Docker must
run. The five cases took about 25 minutes.
