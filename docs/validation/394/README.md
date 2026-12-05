# #394 document-summary@3: one verify per section again, and the CJK weight from real usage

No model was called. The evidence is #199's stored runs (requests, receipts and answers), #375's
stored requests with their real `usage.prompt_tokens`, the DEV fake of the summary model
(`tests/summary.py`) and #351's Markdown corpus.

## Verify per section reproduces #199 ([`verify_199.py`](verify_199.py))

Each of #199's 21 stored assemblies went through `sections()`, then `chunk(excerpt())` per chunk,
as the stage runs them. Every request is looked up by its `params_digest` among the receipts of
#199's chunk Activities and answered with the answers #199 stored for it, so the next request is
built from #199's own map sentences, verdicts and rewrites. A request #199 never sent is answered
from #199's record instead (its map sentences, verdicts and rewrites). Both directions are
counted as multisets of digests; each document's answered receipts must equal the calls its
record counts.

| Paper | Chunk receipts (#199; sent again) | Sent: map / verify / repair | New: map / verify / repair (of them in part chunks) | Stored, not sent: map / verify / repair | Split sections |
|---|---|---|---|---|---|
| w2 | 26 (0) | 4 / 22 / 0 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 1 | 42 (0) | 9 / 31 / 2 | 5 / 0 / 0 (0 / 0 / 0) | 5 / 0 / 0 | - |
| 3 | 43 (0) | 8 / 33 / 2 | 7 / 0 / 0 (0 / 0 / 0) | 7 / 0 / 0 | - |
| 11 | 35 (0) | 7 / 27 / 1 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 2 | 26 (0) | 4 / 20 / 2 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 4 | 48 (1) | 11 / 30 / 6 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 1 | - |
| 5 | 60 (0) | 8 / 44 / 8 | 7 / 0 / 0 (0 / 0 / 0) | 7 / 0 / 0 | - |
| 6 | 54 (1) | 13 / 37 / 6 | 4 / 4 / 0 (4 / 4 / 0) | 2 / 2 / 2 | [18, 21] |
| 7 | 31 (0) | 6 / 21 / 4 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 8 | 25 (0) | 4 / 21 / 0 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 9 | 51 (0) | 8 / 40 / 3 | 7 / 0 / 0 (0 / 0 / 0) | 7 / 0 / 0 | - |
| 10 | 46 (0) | 10 / 33 / 3 | 3 / 0 / 0 (0 / 0 / 0) | 3 / 0 / 0 | - |
| 12 | 41 (0) | 8 / 29 / 4 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 13 | 61 (0) | 11 / 44 / 6 | 11 / 0 / 0 (0 / 0 / 0) | 11 / 0 / 0 | - |
| 14 | 31 (0) | 6 / 23 / 2 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 15 | 54 (0) | 8 / 40 / 6 | 6 / 0 / 0 (0 / 0 / 0) | 6 / 0 / 0 | - |
| 16 | 35 (0) | 9 / 22 / 4 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 17 | 32 (0) | 6 / 24 / 2 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 18 | 30 (0) | 6 / 23 / 1 | 0 / 0 / 0 (0 / 0 / 0) | 0 / 0 / 0 | - |
| 19 | 59 (0) | 13 / 45 / 1 | 13 / 0 / 0 (0 / 0 / 0) | 13 / 0 / 0 | - |
| 20 | 76 (0) | 17 / 51 / 12 | 15 / 4 / 2 (2 / 4 / 2) | 14 / 2 / 1 | [6] |
| **Total** | 906 (2) | 176 / 660 / 75 | 78 / 8 / 2 (6 / 8 / 2) | 75 / 4 / 4 | 3 sections |

- **Verify.** Of 660 verify requests, 652 are byte for byte requests #199 sent. The other 8 are
  all in part chunks: papers 6 and 20 have three sections over a chunk, cut into parts since #371,
  and a part is judged against its own text. #199's 4 verifies of those three sections are the
  ones not sent. The script asserts that every verify or repair #199 sent and this run did not
  is a resend of the retry chain or belongs to a split section.
- **Repair.** 2 new, both in part chunks. Not sent: 2 resends (#199 sent a repair again after an
  invalid answer, papers 4 and 6) and 2 of the split sections.
- **Map.** 72 new map requests outside part chunks, all in the nine papers with more than 41
  sections: #370 bounded the map's outline to 20 headings on each side. The other 6 are part
  chunks.
- **Not compared:** the overview's requests. #383 rewrote the overview's reduce prompt, so its
  sentences, and the verifies after it, are not #199's.
- **Negative control.** The same script on the tree before this change (one verify per chunk)
  stops at the first paper, W2, on a per-section verify #199 sent that the chunk verify replaced.

## The request cap and budget of #199's papers ([383's `changes_199.py`](../383/changes_199.py))

The fake answering (a "7" fails a sentence's first verify), before this change and after it:

| Document | Steps changed | Planned (chunks, overview) | Cap | Budget s (overview share) |
|---|---|---|---|---|
| doc_03ccd0ae | repair, verify | [144, 28] → [171, 28] | 3,116 → 3,602 | 900 (16.8) → 900 (16.8) |
| doc_217c1ac0 | repair, verify | [98, 19] → [107, 19] | 2,126 → 2,288 | 900 (12.0) → 900 (12.0) |
| doc_260727c7 | verify | [84, 16] → [99, 16] | 1,820 → 2,090 | 900 (9.6) → 900 (9.6) |
| doc_2893fe55 | repair, verify | [140, 25] → [158, 25] | 2,990 → 3,314 | 900 (16.8) → 900 (16.8) |
| doc_44d8abc9 | verify | [64, 16] → [81, 16] | 1,460 → 1,766 | 900 (9.6) → 900 (9.6) |
| doc_4af90c2d | verify | [106, 22] → [123, 22] | 2,324 → 2,630 | 900 (14.4) → 900 (14.4) |
| doc_605f35a5 | verify | [204, 102] → [226, 102] | 5,528 → 5,924 | 900 (62.4) → 900 (62.4) |
| doc_61cc0e44 | repair, verify | [60, 16] → [74, 16] | 1,388 → 1,640 | 900 (9.6) → 900 (9.6) |
| doc_65afc6e1 | verify | [122, 22] → [142, 22] | 2,612 → 2,972 | 900 (14.4) → 900 (14.4) |
| doc_7513023f | verify | [78, 16] → [94, 16] | 1,712 → 2,000 | 900 (9.6) → 900 (9.6) |
| doc_87f7f0f3 | verify | [120, 22] → [134, 22] | 2,576 → 2,828 | 900 (14.4) → 900 (14.4) |
| doc_89cfc9d8 | verify | [108, 19] → [134, 19] | 2,306 → 2,774 | 900 (12.0) → 900 (12.0) |
| doc_97781b82 | repair, verify | [70, 16] → [81, 16] | 1,568 → 1,766 | 900 (9.6) → 900 (9.6) |
| doc_9f3f4310 | repair, verify | [110, 22] → [133, 22] | 2,396 → 2,810 | 900 (14.4) → 900 (14.4) |
| doc_b92a8992 | verify | [186, 34] → [220, 34] | 3,980 → 4,592 | 900 (21.6) → 900 (21.6) |
| doc_c206af4e | repair, verify | [90, 19] → [109, 19] | 1,982 → 2,324 | 900 (12.0) → 900 (12.0) |
| doc_d9e08c61 | repair, verify | [130, 25] → [150, 25] | 2,810 → 3,170 | 900 (16.8) → 900 (16.8) |
| doc_e951bbb8 | verify | [64, 16] → [82, 16] | 1,460 → 1,784 | 900 (9.6) → 900 (9.6) |
| doc_ea284fb1 | repair, verify | [122, 22] → [150, 22] | 2,612 → 3,116 | 900 (14.4) → 900 (14.4) |
| doc_eb3e7a5a | repair, verify | [86, 16] → [102, 16] | 1,856 → 2,144 | 900 (9.6) → 900 (9.6) |
| doc_fec32b52 | repair, verify | [122, 22] → [151, 22] | 2,612 → 3,134 | 900 (14.4) → 900 (14.4) |

Only the chunks' verify and repair change. The repair requests are word for word the same
prompt: the fake's reasons number the sentences of one verify request, so they read as before
#372 again. The overview steps, map and section reduce are unchanged, and every budget stays at
900 s.

## The CJK weight ([`cjk_weight.py`](cjk_weight.py))

The estimate is `size()` / 2.6, the divisor of `GROUP_SIZE` and #371's `sizes.py`, against each
request's real `prompt_tokens`. Requests: the 793 method sends of #375's items 1 to 6 with their
request text (the planting calls left out).

| Script | Weight | Requests | Pooled | Per request: median (p10, p90) | Documents | Per document: min to max | Documents within 15 % |
|---|---|---|---|---|---|---|---|
| zh-TW | 3 | 37 | −30.2 % | −30.6 % (−37.6 %, −25.5 %) | 7 | −32.8 % to −26.6 % | 0 of 7 |
| zh-TW | 4 | 37 | −19.7 % | −19.8 % (−31.3 %, −10.8 %) | 7 | −22.6 % to −12.5 % | 1 of 7 |
| zh-TW | **4.5** | 37 | **−14.4 %** | −14.2 % (−28.2 %, −3.7 %) | 7 | −18.3 % to −5.4 % | 3 of 7 |
| zh-TW | 5 | 37 | −9.1 % | −8.7 % (−25.1 %, +3.5 %) | 7 | −13.9 % to +1.6 % | 7 of 7 |
| zh-TW | 6 | 37 | +1.4 % | +2.4 % (−18.8 %, +17.9 %) | 7 | −5.2 % to +15.7 % | 6 of 7 |
| zh-Hans | 3 | 59 | −18.9 % | −20.7 % (−33.0 %, −11.3 %) | 6 | −25.0 % to −15.8 % | 0 of 6 |
| zh-Hans | 4 | 59 | −2.9 % | −7.2 % (−25.0 %, +9.7 %) | 6 | −12.6 % to +2.1 % | 6 of 6 |
| zh-Hans | **4.5** | 59 | **+5.1 %** | −0.3 % (−21.0 %, +20.3 %) | 6 | −6.7 % to +11.0 % | 6 of 6 |
| zh-Hans | 5 | 59 | +13.1 % | +7.6 % (−17.0 %, +30.8 %) | 6 | −0.8 % to +19.9 % | 3 of 6 |
| zh-Hans | 6 | 59 | +29.1 % | +21.9 % (−9.1 %, +51.9 %) | 6 | +11.1 % to +37.7 % | 2 of 6 |
| en | any | 697 | −0.2 % | −3.0 % (−23.3 %, +9.1 %) | 16 | −13.8 % to +11.4 % | 16 of 16 |

With #375's fixed tokens per request of each step added (map 286, verify 49, repair 63, reduce
53, fitted on English: #370's method, by which its −27.3 % was measured), on item 6:

| Weight | 3 | 3.5 | 4 | 4.5 | 5 |
|---|---|---|---|---|---|
| zh-TW | −22.4 % | −17.1 % | −11.8 % | **−6.5 %** | −1.3 % |
| zh-Hans | −13.7 % | −5.7 % | +2.3 % | **+10.3 %** | +18.3 % |

**4.5 is the one weight within 15 % for both scripts, pooled, on both readings**: 4 misses zh-TW
without the overhead, 5 misses zh-Hans with it. English is unchanged
(`test_english_text_weighs_its_character_count`). `size()` is no longer rounded to an integer,
so a text's size stays the sum of its pieces' sizes, which `split()` relies on.

What 4.5 does not do:

- **Per document**, 4 of the 7 zh-TW documents stay under −15 % (the lowest −18.3 %). No weight
  puts all 13 Chinese documents within 15 %: zh-TW needs at least 4.9, zh-Hans at most 4.7.
- **By the share of CJK characters in the prompt**, the error climbs with the share. The corpus
  underestimate sits in prompts that are mostly ASCII (tables, identifiers, the English prompt
  text), which tokenize denser than English prose. A dense Chinese prompt is overestimated:

  | Script | CJK share | Requests | Weight 3 | Weight 4.5 | Weight 5 |
  |---|---|---|---|---|---|
  | zh-TW | 0 to 20 % | 15 | −32.1 % | −20.3 % | −16.4 % |
  | zh-TW | 20 to 30 % | 18 | −30.1 % | −12.9 % | −7.1 % |
  | zh-TW | 30 to 40 % | 4 | −25.4 % | −3.1 % | +4.3 % |
  | zh-Hans | 0 to 20 % | 15 | −30.6 % | −17.8 % | −13.5 % |
  | zh-Hans | 20 to 30 % | 16 | −23.1 % | −3.3 % | +3.3 % |
  | zh-Hans | 30 to 40 % | 20 | −17.2 % | +8.9 % | +17.5 % |
  | zh-Hans | 40 % and more | 8 | −10.2 % | +21.5 % | +32.1 % |

  A per-character weight cannot fit both ends. Overestimating is the safe side for the
  20,000-token bound.
- **Held-out.** #370 scored two #353 Chinese documents on `document-summary@2` requests with the
  overhead (PR #376): zh-Hans +7.1 % at 4, zh-TW −22.5 % at 4. That zh-TW document is mostly HTML
  tables and LaTeX. Its error falls about 2.4 points for each half point of weight, which puts it
  near −20 % at 4.5. That is an extrapolation; it was not rescored.

## Chinese thresholds before and after (Chinese text with no ASCII)

| | Weight 3 | Weight 4.5 |
|---|---|---|
| Characters per section sentence (`SIZE_PER_SECTION_SENTENCE` 1,500) | 500 | 333 |
| Smallest section with a sentence (`MIN_SECTION_SIZE` 500) | 167 | 112 |
| A chunk (`CHUNK_SIZE` 8,000) | 2,666 | 1,777 |
| Characters per overview sentence (`SIZE_PER_OVERVIEW_SENTENCE` 8,000) | 2,667 | 1,778 |
| Overview at 5 sentences up to, 15 sentences from | 13,333 / 40,000 | 8,889 / 26,667 |
| Full-text limit of an overview check (`FULL_TEXT_CHUNKS` × `CHUNK_SIZE`) | 10,667 | 7,111 |
| A reduce prompt (`GROUP_SIZE` 40,000) | 13,333 | 8,889 |
| A 20 MB UTF-8 file's `size()` against 20 MB of English | 1.0 | 1.5 |

A 112-character section is now about as long as the sentence that summarizes it: #375's zh-TW
section sentences averaged 403 of `size()` at 4.5, about 90 characters.

**`SENTENCE_SIZE`** (the size `planned()` gives each statement when it counts the overview's
requests) goes from 255 to 403: at 255 the overview Activity of a Chinese document sent more than
planned (`test_the_overview_activity_sends_at_most_its_planned_requests_each_sentence_repaired`,
the zh rows). It also moves English plans, since the constant is shared: the en 20 MB overview
plans below, and the Markdown workflow test's 144 sections of 1,200 characters, from 58 to 120
planned overview requests. The overview plans of #199's papers stay as they were (the table above).

## The Markdown corpus ([`markdown_corpus.py`](markdown_corpus.py))

Before: the tree this branch starts from (one verify per chunk, weight 3). After: this branch.

| Document | Language | Sections (with a target) | Merged | Chunks | Planned (chunks, overview) | Summary |
|---|---|---|---|---|---|---|
| m1-sop | zh-TW | 1 (0) | 0 | 1 | [0, 0] | no_text |
| runbook-en | en | 1 (0) | 1 | 1 | [0, 0] | no_text |
| deploy-zh | zh-TW | 1 (0) | 2 | 1 | [0, 0] | no_text |
| s01-etch-daily-check | zh-TW | 1 (1) → 3 (3) | 8 → 6 | 1 | [6, 7] → [10, 10] | success |
| s02-cvd-recipe-change | zh-TW | 3 (3) → 4 (4) | 6 → 5 | 1 | [8, 10] → [13, 13] | success |
| s03-wafer-defect-review | zh-TW | 1 (1) | 9 | 1 | [4, 4] | success |
| s04-litho-cd-spc | zh-TW | 1 (1) | 6 | 1 | [4, 4] | success |
| s05-tool-alarm-runbook | zh-TW | 1 (1) → 2 (2) | 3 → 2 | 1 | [4, 4] → [7, 7] | success |
| s06-lot-hold-release | zh-TW | 2 (2) | 5 | 1 | [6, 7] → [7, 7] | success |
| s07-fab-it-oncall | zh-TW | 1 (1) | 4 | 1 | [4, 4] | success |
| p01-ds-workflow-instance | zh-Hans | 2 (2) → 3 (3) | 4 → 3 | 1 | [6, 7] → [12, 13] | success |
| p02-ds-monitor | zh-Hans | 2 (1) → 2 (2) | 5 | 1 | [6, 7] → [9, 10] | success |
| p03-apisix-dashboard | zh-Hans | 5 (4) → 6 (4) | 7 → 6 | 1 | [10, 13] → [13, 13] | success |
| p04-apisix-zipkin | zh-Hans | 8 (3) | 0 | 1 | [8, 10] → [12, 13] | success |
| p05-argocd-getting-started | en | 8 (8) | 8 | 2 | [24, 16] → [30, 16] | success |
| p06-argocd-sync-waves | en | 8 (8) | 6 | 2 | [24, 16] → [30, 16] | success |
| p07-harbor-gc | en | 5 (4) | 0 | 1 | [10, 13] → [13, 13] | success |
| p08-harbor-log-rotation | en | 5 (4) | 0 | 1 | [10, 13] → [13, 13] | success |
| p09-k8s-logging-zh | zh-Hans | 12 (11) | 2 | 3 | [34, 16] → [48, 16] | success |
| p10-k8s-dashboard-zh | zh-Hans | 10 (6) → 12 (8) | 7 → 5 | 2 → 3 | [20, 16] → [33, 16] | success |

No document gains or loses a summary: the same 17 have one. Seven Chinese documents now keep
more of their own sections instead of merging them under a parent heading, so their published
shape changes (more sections with sentences, shorter `merged` lists).

## 20 MB shapes ([371's `sizes.py`](../371/sizes.py), [383's `planned.py`](../383/planned.py))

`sizes.py --words 35 20`: all 20 rows succeed. The largest request is 17,538 estimated tokens (en,
sections of 1,200 characters, a fake citing every statement); in Chinese 15,376. The control
exceeds the bound, as it must. `planned.py 20`: in no row does the overview Activity send more
than planned, the every-sentence-repaired rows included. The chunk Activities send exactly what
`planned()` counts in those rows.

## The budget follows what a chunk sends at once ([`rounds.py`](rounds.py))

A chunk's requests run in four steps, one after another: the map; every section's verify at once;
the repairs at once; their verifies at once. So `CHUNK_ROUNDS` (4) still counts the steps, but a
step of a chunk with many sections now sends many requests, and one worker passes 16 at once
(`summary_requests_per_worker`, cli.py's `Bounded`). `rounds.py` times the first 40 chunks of
1 MB shapes, 4 chunks at a time, every request the same time. Budgeted: 40 rounds.

| Shape | Verifies at once per chunk | Fake | Before: 16 slots | After: 16 slots | After: 64 slots |
|---|---|---|---|---|---|
| en, sections of 1,200 | 6 | plain | 20.9 | 21.8 | 20.9 |
| en, sections of 1,200 | 6 | every sentence repaired | 51.9 | 53.2 | 41.5 |
| en, sections of 520 | 14 | plain | 20.9 | 42.4 | 20.9 |
| en, sections of 520 | 14 | every sentence repaired | 80.0 | 108.3 | 41.9 |
| en, sections of 5,000 | 1 | either | 20.9 / 41.6 | 20.7 / 41.6 | 20.9 / 41.5 |
| zh, sections of 1,200 | 2 (3 before) | every sentence repaired | 52.2 | 51.5 | 41.2 |

With room for every request (64 slots) the four steps hold. At 16 slots, a document of small
sections takes about twice the budget with no repair, and nearly three times with every sentence
repaired. `budgets()` now gives a chunk the larger of `CHUNK_ROUNDS` and its mean planned requests
at a quarter of a worker's 16 (4 chunks share one worker): ceil(46 / 4) = 12 rounds a chunk
wave for the sections of 520, so 120 against 108 measured; 5 for those of 1,200, so 50 against
53 measured (steps of different chunks overlap unevenly, so it is close, not a bound).
`test_a_chunk_of_many_sections_gets_a_round_per_its_share_of_a_workers_requests`. The 900 s floor
stays, and every #199 paper keeps it.

| 20 MB shape | Chunks: before → after | Planned chunk / overview: before → after | Budget s: before → after |
|---|---|---|---|
| en 1,200 | 2,676 | 37,454 / 4,146 → 50,829 / 6,626 | 8,911 → 12,005 |
| en 5,000 | 3,995 | 39,950 / 4,084 → 39,950 / 6,595 | 12,041 → 13,548 |
| en 20,000 | 2,997 | 21,978 / 2,170 → 21,978 / 3,429 | 8,503 → 9,259 |
| en 100,000 | 2,691 | 16,146 / 5,575 → 16,146 / 5,943 | 9,806 → 10,027 |
| en, no headings | 2,617 | 15,702 / 1,290 → 15,702 / 2,034 | 7,063 → 7,510 |
| zh 1,200 | 2,693 → 4,039 | 37,698 / 4,115 → 60,585 / 9,810 | 8,940 → 15,583 |
| zh 5,000 | 3,934 | 35,422 / 3,557 → 39,340 / 6,489 | 11,582 → 13,342 |
| zh 20,000 | 2,952 → 3,938 | 13,776 / 1,263 → 15,788 / 1,804 | 7,843 → 10,538 |
| zh 100,000 | 2,613 → 3,866 | 15,678 / 2,851 → 23,196 / 2,941 | 7,990 → 11,050 |
| zh, no headings | 2,409 → 3,612 | 14,454 / 1,197 → 21,672 / 2,778 | 6,509 → 10,337 |

The Chinese 20 MB plans reach 4,039 chunks: five `summary_chunks` children of 1,000, as at most
before (#374).

## Rerun

```sh
PYTHONPATH=. uv run --frozen python docs/validation/394/verify_199.py OUT       # #199's pilot2
PYTHONPATH=<tree> uv run --frozen python docs/validation/383/changes_199.py digest OUT_JSON ASSEMBLY...
PYTHONPATH=. uv run --frozen python docs/validation/383/changes_199.py compare BEFORE_JSON AFTER_JSON
python3 docs/validation/394/cjk_weight.py DATA 3 4 4.5 5 6                       # #375's DATA
PYTHONPATH=<tree> uv run --frozen python docs/validation/394/markdown_corpus.py OUT_JSON
PYTHONPATH=. uv run --frozen python docs/validation/371/sizes.py --words 35 20
PYTHONPATH=. uv run --frozen python docs/validation/383/planned.py 20
PYTHONPATH=<tree> uv run --frozen python docs/validation/394/rounds.py
```

The tree before this change runs the scripts with `PYTHONPATH=<its src>:.`. `changes_199.py`
now passes the plan's chunk requests to `budgets()`; on the tree before, call it as it was.
