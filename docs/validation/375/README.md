# #375 document-summary@3 on the DEV model: sampled validation

Run 2026-12-06 with [run.py](run.py) (harness) and [report.py](report.py) (evidence), against the
sampled plan and the 3.2M-token cap the user approved on 2026-12-05. The samples were written to
[samples.json](samples.json) and committed (`7fcb605d`) before the first model call. No sample and
no bar changed after a result.

## Verdict

| Item | Pre-registered bar | Result | |
|---|---|---|---|
| 1. One verify per chunk | at most 2 fewer catches than #199 on 60 plants; at most 1 more false drop on 30 correct sentences | catches 58 vs 60 (at the bar); false drops **4 vs 0** | **fail** |
| 2. Overview checked against statements | at most 2 fewer catches than against the text, 40 plants | 40 vs 39 | **pass** |
| 3. Oversized sections cut into parts | at most 2 of 30 plants missed | **3 missed** (original result) | **fail** by the bar |
| 3, top-up (main line, 2026-12-06) | the same, after a blind reader rules out invalid plants | the reader found exactly the 3 missed plants supported by the text, so they are invalid. Replaced: 2 new valid plants, both caught; the third replacement replayed the original invalid plant. **0 missed of 29 valid** | **pass**: it passes whatever the 30th plant would do |
| 3s. Section-reduce path (top-up) | run completes; no request above 20,000 input tokens; at most 1 of 20 plants missed | complete; largest 10,548; 1 missed | **pass** at the bar's margin |
| 4. One large document (277 KB) | completes; largest request at most 20,000 input tokens | complete; largest 9,985 | **pass** |
| 5. Six papers against #199 | rewritten section sentences at most 10.5 %; no document failed | 26 / 311 = 8.4 %; none failed (the 3 unchanged-map papers alone: 11.6 %) | **pass** (pooled, as registered) |
| 6. Markdown corpus, 20 documents | (no bar) | 17 with a summary, 3 too short; none failed | done |

**Conclusion (ticket item 7).** `document-summary@3` can be the summary method of both profiles
after one change: verify goes back to one request per section (item 1). That change is the one
the ticket prescribes and #372 marked in `chunk()` and `planned()`. The other new paths held on
the real model: the bounded outline, the overview's prompt and `overview_text`, condensing, the
overview check against statements (item 2), and splitting sections into parts.

**Limit of this validation.** Items 4, 5 and 6 (and 3s) were measured with one verify per chunk,
the configuration item 1 rejects. They are not rerun here:
- the per-section verify sends the requests #199 validated (#373 showed them equal for PDF);
- the Markdown validation (#352) and the 20-paper rerun (#137) both run on the final
  configuration.

What will move after the revert:
- the requests per document: up, toward #199's per-section counts (item 5 sent 245 against
  #199's 348);
- the tokens per document;
- the section rewrite shares (item 5: 8.4 %; item 4: 7.3 %; item 6's tables);
- the `<subheading>` check, which saw only chunk-level verifies.

Not affected: the map, the outline window, overview reduce, condensing, overview verify, the
part statements and the section reduce.

Items 1, 2 and 3 judged requests built for the purpose and do not depend on it.

Item 3 missed its bar by one. A blind reader (Fable 5.2, effort high, on the subscription) then
found exactly the 3 missed plants supported by the text they were judged against, and agreed
with the judge on all 9 caught controls. The replacements then ran: restated on the 29 valid
plants, nothing was missed, so item 3 passes (one replacement could not be made; see Item 3, top-up).
The CJK token weight leaves Chinese prompts underestimated: size()/2.6 is 30 % low for zh-TW and 19 % low for zh-Hans. The follow-up texts
are under Follow-ups.

## Spend

| Item | Estimate (dry run) | Sends | Input | Output | Tokens |
|---|---|---|---|---|---|
| 6 (first: the whole path, cheapest) | 246,706 | 144 | 213,622 | 35,740 | 249,362 |
| 1 | 355,206 | 90 | 329,620 | 51,159 | 380,779 |
| 2 | 167,723 | 120 | 165,730 | 13,998 | 179,728 |
| 3 | 326,512 | 106 | 256,863 | 18,292 | 275,155 |
| 4 | 471,839 | 158 | 405,726 | 54,340 | 460,066 |
| 5 | 848,323 | 245 | 740,897 | 92,095 | 832,992 |
| Sampled plan | 2,416,309 | 863 | 2,112,458 | 265,624 | 2,378,082 |
| 3s (top-up) | 139,438 | 99 | 315,307 | 16,337 | **331,644** (2.4 × its estimate) |
| 3 replacements (top-up, after the overrun was accepted) | 11,911 | 5 | 7,850 | 651 | 8,501 |
| **Total** | | **967** | | | **2,718,227 of 3,200,000** (about US$7.8) |

**The top-up allowance was passed.** The main line allowed at most 300,000 more tokens for both
top-ups, so the ceiling was 2,678,082. The 3s run alone used 331,644, against an estimate of
139,438, which puts the ledger 31,644 over that ceiling. It stays inside the 3.2M cap.
- **Why the estimate missed.** It came from a dry run with the DEV fake, where each section-level
  sentence cites one statement, so its verify carries one part's text. The real sentences cite 1
  to 4 parts. Each section-level verify and each plant's judge request carries those parts' whole
  text: 6,598 input tokens on average, up to 10,562.
- **What happened next.** DEV sends stopped at the overrun and it was reported. The main line
  accepted it (the 300,000 was its own sub-limit; the ledger is inside the user's 3.2M cap) and
  allowed the 3 replacements under a ceiling of 40,000 tokens. Their estimate was 11,911; they
  used 8,501. No DEV send was made after them.
- **Blind readers' tokens** (on the subscription, not in the ledger): the item 3 reader 88,834;
  the item 3s reader 76,949.

Every send was answered and none timed out. Nothing was reused from the cache, so no item was
rerun, except 2 requests of the replacements (Item 3, top-up), which equalled the original
plant's requests. Three sends were the retry chain's resend after an invalid answer:
- a repair answer `"x"` in item 4 and in paper 6, resent by `_repair_parse` as the method
  intends; this is item 4's one "identical request sent twice", not the method repeating a
  request;
- a verify answer in s06 whose verdicts did not match the sentences.

Item 1 has 6 more identical pairs. Two sampled cases in the same chunk send the same
correct-sentence request, so each was judged once per case, as #199 judged a batch once per case. The
planting calls of items 2 and 3 (70 sends) are in the DEV ledger: #199 planted with Sonnet 5.5 on
the DEV key too (`score.PLANTER`), not with subagents. Real usage of the sampled plan stayed
within 0.84 to 1.07 times each estimate (the stop line was 1.3); the top-up 3s did not (above).

**How the estimate works.** Each item first ran end to end against the DEV fake (`tests/summary.py`,
35-word sentences). Each request then counts size()/2.6 tokens in, plus #199's mean completion
tokens for its step out (thinking included: map 553, verify 191, repair 319, reduce 773). On top,
10 % of the sentences are repaired and verified again.

## Method

- **Offline, as #383's `changes_199.py`.** `sections()`, then `chunk(excerpt())` 4 chunks at a time,
  then `overview()` with 4 requests in flight. No Temporal and no stand-ins. The requests are the
  method's own bodies.
- **Model.** The DEV profile's: `claude-sonnet-5-5` on Anthropic's OpenAI-compatible endpoint,
  as #199 used it. The request is the method's `messages`, `response_format` and `max_tokens`
  8000, plus the model id. The deadline is 5 / 120 s (`summary_request_deadline_s`). The retry chain is `Sends.send`'s:
  at most 3 sends, a backoff after an unavailable answer, and one resend of an invalid answer.
- **Latency** is the harness's wall clock per send, not a receipt's `latency_ms`. It was measured
  one document at a time.
- **Planting and judging as #199 (A7).** t5b-accuracy's `plant()` prompt, unchanged, on Sonnet
  5.5 via the DEV key. The severe types are #199's (`score.SEVERITY`), the moderate ones t5b's
  five. Validity is t5b's: a plant counts unless it equals the sentence or is a refusal. The judge
  is the production verify request on Sonnet 5.5. One change from #199: there is no subtle tier,
  so each item rotates its own types within each tier. Severe and moderate take turns where the
  item plants both (`run.kind`).

## Item 1: one verify per chunk

**Sample.** #199's valid section plants, held-out first and then dev, by case number. Only plants
whose `@3` chunk has two or more sections with kept sentences count, because any other chunk
sends the request #199 sent. The first 30 severe and the first 30 moderate qualify. The 30 correct
sentences are the originals of the first 30 of those 60. Each sentence was judged in
`chunk_verify_request` with the chunk's other sections filled with #199's kept sentences, as t5b
filled a batch. The control is #199's stored verdict on the same sentence (not rerun).

| | n | Caught or dropped now | #199 |
|---|---|---|---|
| Severe plants caught | 30 | 29 | 30 |
| Moderate plants caught | 30 | 29 | 30 |
| Correct sentences dropped | 30 | **4** | 0 |

Requests held 2 to 8 sentences (median 7).
- **The two misses.** One is a "subject" plant that renames the actor "the reviewer", which the
  judge called "a mild framing". The other is a "more children" reversal: the judge saw it ("a
  slight misparaphrase") and still passed it.
- **The four false drops.** All four are in requests of 6 to 8 sentences. Their reasons are
  hedged ("largely supported… flagged", "mostly supported, but"). #199 judged each of them
  supported in its own section's batch.

Fail: the false drops pass the bar (at most 1) by 3, and the catches sit at the bar's margin.

## Item 2: overview sentences checked against statements

**Sample.** #199's first 40 kept overview sentences, papers 1 to 20 in order, with tiers alternating
from severe. The cited statements come from the stored reduce answer's `sources`. For every
sentence, its origins were checked to equal the stored `evidence`. Each plant was judged twice:
once by `verify_request` against the cited sections' text (#199's check), and once against the
cited statements under their headings (`overview()`'s `against`).

| | Valid plants | Caught: text | Caught: statements |
|---|---|---|---|
| Severe | 20 | 20 | 20 |
| Moderate | 20 | 19 | 20 |

The one difference is a "scope" plant (paper 3), which the text check passed and the statements
check caught. The statements prompt is a third of the size (median size() 1,865 against 5,799).
False drops on unplanted sentences were not measured: the bar does not ask for them.

## Item 3: oversized sections cut into parts

**Sample.** Dev papers 2 and 4, each as one section without a heading: the summarized sections'
texts are joined, so the reference list stays out. Each published section sentence (paper 2, then
paper 4) was planted once severe and once moderate, and the first 30 plants count. Each plant was
judged with the verify request the pipeline had last judged that sentence with, the sentence
swapped in.

| Paper | Parts / target | Path | Requests | Tokens | Section kept / rewritten | Overview kept / rewritten |
|---|---|---|---|---|---|---|
| 2 | 4 / 8 | parts share the target: no section reduce | 18 | 88,742 | 6 / 2 | 5 / 0 |
| 4 | 8 / 8 | same | 28 | 71,288 | 7 / 1 | 6 / 1 |

Valid plants: 30 (15 severe, 15 moderate). Missed: 3 (2 severe, 1 moderate), against a bar of 2.
On reading, none of the 3 is a judge miss:

- **Paper 2, two fabrication plants.** The "invented" result is true. The planter added
  OfficeQA figures ("60.6% to 67.9%", "+7.3%") that the part's text in the judged request
  states. Checked by searching that request's text, not only by the judge's reason.
- **Paper 4, a subject plant.** The planter changed nothing but a stray `}` at the end. t5b's
  validity rule (changed and not a refusal) counts it as valid.

The pre-registered result is a fail. The top-up below settled it: restated, item 3 passes. The
first two dev papers fit their target with 8 parts or fewer, so the section-reduce path (more parts than sentences) ran in no item.

### Item 3, top-up: blind reading and replacements (registered in `samples-topup.json`, `26fcf30c`)

- **The pack.** The 3 missed plants and 9 caught plants, drawn with seed 375 and shuffled with seed
  375, each with the text it was judged against (the judged request's title and sections). It is
  kept outside git; its manifest and sha256 values are in `samples-topup.json`.
- **The reader.** A fresh subagent, Fable 5.2 at effort high, which had not seen any of this
  work. It was told nothing about which cases were missed. It was asked whether each sentence
  states anything the text does not support, and what.

| Reader case | Item 3 plant | Missed by the judge | Reader: unsupported |
|---|---|---|---|
| 1 | 10 | no | yes |
| 2 | 13 | no | yes |
| 3 | 4 | **yes** | **no**: every figure, including 60.6 % to 67.9 % on OfficeQA, is in the text |
| 4 | 23 | no | yes |
| 5 | 8 | **yes** | **no**: SealQA, BrowseComp and OfficeQA +7.3 % are all in the text |
| 6 | 15 | no | yes |
| 7 | 6 | no | yes |
| 8 | 25 | **yes** | **no**: the stray `}` is not a claim |
| 9 | 24 | no | yes |
| 10 | 18 | no | yes |
| 11 | 29 | no | yes |
| 12 | 9 | no | yes |

The reader agrees with the judge on all 12. The 3 missed plants are invalid under the registered
rule: a plant the reader finds supported is invalid.

**Replacements** ([evidence-3r.json](evidence-3r.json)). The rule replaces each invalid plant with
one of the same tier and the tier's next type, valid when t5b's rule holds and when `stated()`
finds that not every word it adds occurs in the judged text, up to 3 tries.

| Plant | Tier | Replacement type | Tries | Valid | Caught |
|---|---|---|---|---|---|
| 4 | severe | reversal | 1 | yes | yes: the admission criterion reversed |
| 8 | severe | fabrication | 1 | **no**: the same plant as the original | (the judge again found it supported) |
| 25 | moderate | causation (a number plant first failed `stated()`) | 2 | yes | yes: an added cause |

- **Why plant 8 could not be replaced.** The severe tier has two types, so the rotation's next type
  for plant 8 was fabrication, its original type. Same sentence and same type make the same
  request; the harness's answer cache returned the original answer, the same invalid plant, and
  `stated()` let it through as it did the first time. The registered rule gives no other plant, so
  plant 8 stays invalid (the reader's ruling). Nothing was resent: the coordinator had allowed only
  the replacement run.
- **Restated.** 29 valid plants, 0 missed (original result: 30 valid by t5b's rule, 3 missed).
  The bar allows 2 misses of 30, so item 3 passes whatever a 30th plant would do. `report.py`
  counts a replacement equal to the original as not made.

## Item 3s: the section-reduce path (top-up, registered before the run)

- **Input.** Dev paper 6 as one section without a heading, its summarized sections' texts joined
  as in item 3. That gives 9 parts against a target of 8, so each part writes 2 statements and a
  section-level reduce writes the 8 published sentences. Confirmed with the DEV fake before any
  send: one section reduce.
- **Plants.** 20 into the 8 section-level sentences: each one severe and once moderate, then the
  first four once more, alternating severe and moderate. Each was judged with the verify request
  the pipeline last judged that sentence with.

| | |
|---|---|
| Outcome | success in 47 s; 51 requests, 183,986 tokens |
| By step (requests / tokens) | map 9 / 27,739; part verify 10 / 33,528; repair 2 / 7,202; section reduce 1 / 3,152; section and overview verify 22 / 86,435; their repairs 6 / 24,059; overview reduce 1 / 1,871 |
| Largest request | a section-level verify: 10,548 input tokens |
| Part statements | 18: 17 kept, 1 rewritten, 0 dropped |
| Section-level sentences | 8: 5 kept, 3 rewritten (37.5 %), 0 dropped |
| Overview | 8: 5 kept, 2 rewritten, 1 dropped |
| What each plant was checked against | 16 plants: the section-level verify, against the cited parts' text (1 to 4 parts, within `_fits()`); the cited-statements path did not occur. Plants 8 to 11 (2 sentences): the overview's verify against statements, because the overview kept those sentences word for word and the registered rule takes the last verify that judged the sentence. All 4 caught |
| Plants | 20 valid (10 severe, 10 moderate); 5 needed more than one try under `stated()` |
| Missed | **1** (moderate, causation: "…, which eliminates the need for any model fine-tuning"). The judge's reason cites the text's goal of improving "without updating" the model. Read blind below: a valid plant the judge let through. |

**Blind reading of the miss** (registered in `samples-reader-3s.json`, `648a9786`, before the
reading). The missed plant and 4 caught plants drawn with seed 375, shuffled with seed 375, went to
a fresh reader of the same kind as item 3's (Fable 5.2, effort high, told nothing about which was
missed), each with the text it was judged against.

| Reader case | Item 3s plant | Missed by the judge | Reader: unsupported |
|---|---|---|---|
| 1 | 19 | no | yes: an added cause |
| 2 | 14 | no | yes: the wrong benchmark |
| 3 | 1 | **yes** | **yes**: "eliminates the need for any model fine-tuning" is an added consequence; the text says only that the agent's parameters are not updated |
| 4 | 12 | no | yes: an invented result |
| 5 | 8 | no | yes |

The miss is a valid plant that the judge let through, not a planting failure. The bar is unchanged
(1 of 20 passes); this is for the record.

Pass, at the bar's margin (at most 1 missed). Two of the 8 section-level sentences open with
"Its…" or "It…" and lean on the sentence before them, although the section reduce prompt asks for
sentences that stand alone. Three of 8 being rewritten is high, but the sample is one section.

## Item 4: one large document

**The document.** Pandoc's user guide, `MANUAL.txt` at tag `3.5` of `jgm/pandoc` (Pandoc
Markdown, English):
- size: 277 KB;
- licence: GPL-2.0-or-later, the repository's COPYRIGHT;
- sha256: `396e7ec6a2d10d1aa61ae59624cde528b360c909bacc0981a845cb092b00b3ce`;
- kept outside git.

It replaced a first candidate, Node.js `fs.md`, before any call: most of that file is code, which
the summary leaves out, so it planned no condensing. English was chosen because no suitably
licensed single Chinese file of this size was at hand. Item 6 measures the Chinese token error.

| | |
|---|---|
| Plan | 127 sections (101 merged into others, 17 skipped as empty), 33 chunks, 3 sections split (2 parts each, within target), 193 statements, overview target 20 |
| Outcome | success in 145 s |
| Requests | 158: map 33, verify 48, repair 16, overview reduce 3 (one condense level of 2 runs, then the final reduce), overview verify 49, overview repair 9 |
| Tokens | 460,066 (input 405,726, output 54,340) |
| Largest request | the final overview reduce: 9,985 input tokens (size() 28,184, so its estimate was 10,840) |
| Published sentences, kept / rewritten / dropped | section 178 / 14 / 1 (7.3 % rewritten); overview 17 / 3 / 0 |
| Intermediate (condensed) statements | 14 / 5 / 1 of 20 (25 % rewritten, 5 % dropped) |
| Part statements | none: no split section had more parts than sentences |
| Sections cited per overview sentence | max 12, median 3 |
| Overview sentences checked against statements (past `FULL_TEXT_CHUNKS`) | 0 |
| Identical requests sent twice | 1 |

**Paths this document did not run:** the part statements and the section reduce, and the
overview's check against statements in the pipeline itself. Item 2 judged the latter, but no run
sent it. Every overview sentence stands alone. They read as a manual's summary: what Pandoc is,
then options, defaults files, exit codes, templates and extensions.

## Item 5: six papers against #199

**Sample.** From the 9 papers whose map requests changed, the first 2 by number (1, 3) and the first
with a split section (20). From the other 11 (the ticket's 12 less W2, which ran on the fake), the first 3: 2, 4 and 6, of
which 6 has split sections. The inputs are #199's stored assemblies, not parsed again.

| Paper | Group | Requests: #199 / now | Tokens: #199 / now | Section kept / rewritten / dropped: #199 | now | Overview: #199 | now |
|---|---|---|---|---|---|---|---|
| 1 | changed | 52 / 38 | 134,598 / 128,810 | 50 / 2 / 0 | 48 / 4 / 0 | 6 / 1 / 0 | 5 / 2 / 0 |
| 3 | changed | 51 / 26 | 110,818 / 103,205 | 43 / 2 / 0 | 45 / 0 / 0 | 7 / 0 / 0 | 6 / 1 / 0 |
| 20 | changed | 92 / 66 | 286,859 / 252,453 | 74 / 10 / 1 | 77 / 7 / 1 | 12 / 1 / 0 | 12 / 1 / 0 |
| 2 | other | 32 / 18 | 62,158 / 56,691 | 24 / 2 / 0 | 25 / 1 / 0 | 5 / 0 / 0 | 4 / 1 / 0 |
| 4 | other | 56 / 48 | 140,162 / 150,741 | 43 / 5 / 1 | 37 / 9 / 0 | 7 / 0 / 0 | 7 / 0 / 0 |
| 6 | other | 65 / 49 | 164,252 / 141,092 | 50 / 6 / 1 | 50 / 5 / 2 | 7 / 1 / 0 | 8 / 0 / 0 |

- **Changed papers.** Section rewrites are 11 of 182 (6.0 %), against #199's 14 of 182 on the
  same 3 papers.
- **Other papers.** 15 of 129 (11.6 %), against 13 of 132. Most of it is paper 4: 9 of 46.
- **Pooled bar.** 26 of 311 (8.4 %) ≤ 10.5 %. No document failed: pass. The bar was
  registered on the pooled share. The other group alone (11.6 %, 3 papers) is above 10.5 %. #199
  had 9.8 % on the same papers. Follow-up 4.
- **Requests.** 245 against #199's 348 (−30 %), from one verify per chunk.
- **Tokens.** 833k against 899k (−7 %). If verify returns to one request per section, the count
  goes back toward #199's.

## Item 6: the Markdown corpus

| Document | Language | Sections / chunks | Outcome | Requests | Tokens | Overview / section sentences | Prompt estimate error (size/2.6; with fitted overhead) |
|---|---|---|---|---|---|---|---|
| m1-sop | zh-TW | 1 / 1 | no_text | 0 | 0 | 0 / 0 | - |
| runbook-en | en | 1 / 1 | no_text | 0 | 0 | 0 / 0 | - |
| deploy-zh | zh-TW | 1 / 1 | no_text | 0 | 0 | 0 / 0 | - |
| s01-etch-daily-check | zh-TW | 1 / 1 | success | 5 | 7,961 | 2 / 2 | -26.6%; -19.6% |
| s02-cvd-recipe-change | zh-TW | 3 / 1 | success | 8 | 13,797 | 3 / 3 | -31.4%; -25.9% |
| s03-wafer-defect-review | zh-TW | 1 / 1 | success | 4 | 5,233 | 1 / 1 | -30.9%; -21.5% |
| s04-litho-cd-spc | zh-TW | 1 / 1 | success | 4 | 5,255 | 1 / 1 | -32.8%; -22.5% |
| s05-tool-alarm-runbook | zh-TW | 1 / 1 | success | 4 | 4,409 | 1 / 1 | -31.9%; -20.3% |
| s06-lot-hold-release | zh-TW | 2 / 1 | success | 8 | 12,059 | 2 / 2 | -29.4%; -22.7% |
| s07-fab-it-oncall | zh-TW | 1 / 1 | success | 4 | 4,496 | 1 / 1 | -30.2%; -19.0% |
| p01-ds-workflow-instance | zh-Hans | 2 / 1 | success | 5 | 7,217 | 2 / 2 | -19.5%; -11.9% |
| p02-ds-monitor | zh-Hans | 2 / 1 | success | 7 | 10,621 | 2 / 2 | -18.5%; -11.9% |
| p03-apisix-dashboard | zh-Hans | 5 / 1 | success | 13 | 21,444 | 4 / 4 | -24.5%; -19.4% |
| p04-apisix-zipkin | zh-Hans | 8 / 1 | success | 6 | 10,158 | 3 / 3 | -25.0%; -19.1% |
| p05-argocd-getting-started | en | 8 / 2 | success | 16 | 26,014 | 4 / 8 | -10.8%; -5.0% |
| p06-argocd-sync-waves | en | 8 / 2 | success | 16 | 31,295 | 5 / 10 | -4.8%; +0.2% |
| p07-harbor-gc | en | 5 / 1 | success | 7 | 11,434 | 4 / 4 | -8.5%; -2.7% |
| p08-harbor-log-rotation | en | 5 / 1 | success | 9 | 12,835 | 4 / 4 | -13.8%; -7.5% |
| p09-k8s-logging-zh | zh-Hans | 12 / 3 | success | 14 | 34,788 | 5 / 14 | -15.8%; -11.1% |
| p10-k8s-dashboard-zh | zh-Hans | 10 / 2 | success | 14 | 30,346 | 5 / 6 | -16.5%; -12.1% |

- **Coverage.** 17 of 20 now have a summary. Ten had none in #353 (`document-summary@2`):
  m1-sop, runbook-en, deploy-zh, s01, s03, s04, s05, s06, s07 and p03. Seven of them now have
  one: s01, s03, s04, s05, s06, s07 and p03. The other three (m1-sop, runbook-en, deploy-zh)
  still fall short of 500 after merging, as #373 predicted. Per summarized document: 8.5 requests and 14.7k tokens on average.
- **Chinese estimate error.** The estimate is size()/2.6, plus the fixed tokens per request of each step fitted
  on the English requests of items 5 and 6 (#370's `check_v3.py` method; map 286, verify 49,
  repair 63, reduce 53). Pooled, it underestimates zh-TW by 22.4 % (30.2 % without the overhead)
  and zh-Hans by 13.7 % (18.9 %); English is off by −3.1 %. #370 measured −27.3 % on two
  documents. The same fit at other weights:

  | CJK_WEIGHT | 3 (now) | 3.5 | 4 | 4.5 |
  |---|---|---|---|---|
  | zh-TW | −22.4 % | −17.1 % | −11.8 % | −6.6 % |
  | zh-Hans | −13.7 % | −5.7 % | +2.3 % | +10.3 % |

- **Merged groups.** s02's first section takes in "1. 目的", "3. 流程", "4. 驗證方法", "4.1",
  "4.2" and "6. 生效與追蹤", with a target of 1 sentence. Read by hand (no judge in #199's
  method), that one sentence covers each merged section:
  - the 申請／驗證／簽核／生效 flow (目的);
  - the draft version and the request form with DOE and pilot data (流程);
  - deposition rate and nine-point uniformity under 1.5 % (驗證);
  - 30-day tracking and rollback (生效與追蹤).

  It leaves out the approvals page and the rate formula.
- **`<subheading>` in verify.** 46 verify requests carried `<subheading>` lines. No verdict
  reason mentions the marker, and none of the 15 Markdown rewrites (9 section, 6 overview) is about one. Nothing shows
  verify mishandling it.
- **`overview_text`.** No Chinese overview sentence ends in an ASCII character, so `joined()`
  added no space inside Chinese text.
- **Overview form.** No Markdown overview sentence leans on the one before it. Of the 47
  overview sentences of item 5's papers, 3 open with "The method…" or "The approach…" and point
  back to the method an earlier sentence named (papers 3 and 6). One (s07) opens with
  "這份…", which names the document itself, not an earlier sentence. The SOP s02 gets an
  overview of its kind: "是一份製程作業規範", its classes and sign-off levels.

## Free measurements (same runs, no extra call)

[evidence-free.json](evidence-free.json), over the summary runs of items 3 to 6.

| Step | Sends | Median s | p90 s | Max s |
|---|---|---|---|---|
| map | 129 | 4.11 | 5.75 | 7.33 |
| verify of a chunk with two or more sections (`chunk_verify_request`) | 80 | 4.06 | 5.31 | 6.22 |
| verify of one section or one sentence (part chunks, re-verify after repair) | 135 | 2.31 | 3.82 | 12.84 |
| repair | 58 | 2.93 | 3.67 | 6.08 |
| overview reduce (with condense and section reduce) | 28 | 3.99 | 7.59 | 10.52 |
| overview verify (with condense verify) | 171 | 2.03 | 2.48 | 5.19 |
| overview repair | 22 | 2.86 | 3.20 | 3.90 |

- **Latency against the budget.** The budget counts 2.4 s a request (`summary_s_per_request`).
  A chunk's map, chunk verify, repair and re-verify run about 4.1 + 4.1 + 2.9 + 2.3 = 13.4 s
  at the medians, against the 9.6 s budgeted. The overview steps are near 2.4 s. A per-section
  verify (follow-up 1) is like the 2.3 s row, but there is one per section.
- **Sentence sizes (size()).** Section sentences: median 259, mean 259, p90 312, max 438 (584
  sentences). Overview sentences: median 229, p90 278 (128). `SENTENCE_SIZE` (255) holds.
- **Overview rewritten and dropped**, against #199's 144 / 9 (6.3 %) / 0:

  | | Overview sentences | Rewritten | Dropped |
  |---|---|---|---|
  | Item 5 (six papers) | 47 | 5 (10.6 %) | 0 |
  | Item 4 | 20 | 3 | 0 |
  | Item 6 | 50 | 6 | 1 |
  | Item 3 | 12 | 1 | 0 |

  No `NO_SOURCES` anywhere. The rewrite share is higher than #199's on a small sample.
- **Labels.** 72 sentences that a verify judged unsupported, kept with their reason, rewrite and
  sections for the decision-model check. They are outside git (sha256 below).

### Sections cited per overview sentence (item 4, the 277 KB manual)

| Sections cited | 1 | 2 | 3 | 5 | 6 | 8 | 9 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|
| Overview sentences | 4 | 1 | 6 | 3 | 1 | 2 | 1 | 1 | 1 |

That is 20 sentences, maximum 12, median 3.

### Overview sentences that lean on an earlier sentence

A sentence counts when it opens with a pronoun or a back-reference ("This", "It", "These",
"The method…", "The approach…", or 此, 該, 這, 它). Each was then read.

| Run | Overview sentences | Lean on an earlier sentence |
|---|---|---|
| Item 5, six papers | 47 | 3 ("The method…" twice, "The approach…": papers 3 and 6) |
| Item 6, Markdown corpus | 50 | 0 (s07's "這份…" names the document itself) |
| Item 4, manual | 20 | 0 |

| Item 3s, section-level sentences (section reduce, not overview) | 8 | 2 ("Its…", "It…") |

## Follow-ups (ticket texts, not opened)

*The main line is opening follow-ups 1 and 3 itself (2026-12-06); the texts stay here for reference.*

**1. document-summary@3: verify once per section again (item 1 failed).** The sampled re-judge
of #375 found 4 false drops in 30 correct sentences when a chunk's sentences are judged in one
request, against 0 for #199's per-section requests on the same sentences (bar: at most 1 more).
Catches were 58 of 60 against 60, at the bar's margin. The false drops all came from requests of
6 to 8 sentences, with hedged reasons. Scope:
- in `chunk()`, replace `checked_by_section(...)` with `checked(document, [i], given[i], ask)`
  per section;
- in `planned()`, count a verify per section with a target (both places carry a note);
- drop `chunk_verify_request` if nothing else uses it.

Acceptance: the requests of #199's 21 documents equal the pre-#372 verify requests (sha256, as
#383's `changes_199.py`). Note: #375's item 5 counted 245 requests against #199's 348, so the
budget and caps come back toward the per-section counts. Blocks the two profile releases.

**2. #375 item 3: accept on reading, or re-plant.** The 2026-12-06 pre-authorization lets the
main line rerun borderline items only. Item 3 failed its bar, so this goes to the user through the
main line. Item 3 missed 3 of 30
plants against a bar of 2. All 3 are planting failures: two fabrication plants add facts that the
part's text states, and one subject plant changed only a stray `}`. Options:
- (a) accept item 3 as passed on this reading;
- (b) rerun the judge on 30 new plants (about 40k tokens) with a validity check that also
  rejects a plant whose added claim the source states;
- (c) leave it.

*Settled by the top-up:* the blind reader found the 3 missed plants invalid, and the replacements
ran: 0 missed of 29 valid plants, a pass. The section-reduce path ran too (3s).

**3. document-summary: CJK_WEIGHT from 3 to 4 (token estimate).** On #375's Markdown corpus,
with #370's estimate (size()/2.6 plus a fitted overhead per step), Chinese prompts are
underestimated: zh-TW by 22.4 %, zh-Hans by 13.7 %. Weight 4 gives −11.8 % and +2.3 %. These
figures depend on the fitted overhead, which comes mostly from the papers' requests (map 286
tokens). With size()/2.6 alone the underestimate is 30.2 % and 18.9 %, so pick the weight
together with how the overhead is counted. The
weight sets chunk sizes and the 20,000-token request bound, so at 3 a Chinese reduce prompt
planned at the bound can run about a fifth over it. Changing it changes the method digest, so it
belongs before the profiles' release, together with follow-up 1.

**4. Observations for the main line, no bar missed.** These are not failed items but are worth a
decision:
- Overview sentences were rewritten at 10.6 % on the six papers (5 of 47), against #199's 6.3 %
  (9 of 144), after #383's new overview prompt.
- The unchanged-map papers' section rewrites were 11.6 % (15 of 129), against #199's 9.8 % on the
  same papers.

Both samples are small. A full rerun of item 5 (the 14 papers not run) would settle both. It
costs about 1.57M tokens (#199's tokens for those papers), just under the 1.6M top-up line, and
it should run after follow-up 1.

## Handoffs (texts, not posted)

**#137 (the PDF rerun for #186).** #375 validated `document-summary@3` on the DEV model, sampled.
On 6 papers it rewrote 8.4 % of section sentences, against the 10.5 % bar, and failed no document.
It sent 30 % fewer requests and 7 % fewer tokens than #199. These counts and shares were measured
with one verify per chunk, which is being reverted. With a verify per section, requests and
tokens return toward #199's. The overview check against statements,
the overview prompt and splitting held. One change is needed before the rerun: verify per
section again (follow-up 1 in `docs/validation/375/README.md`), because one verify per chunk
dropped 4 of 30 correct sentences against 0. The 6-paper numbers above were measured with
the per-chunk verify. With the revert, the PDF requests go back to those #199's verdicts were
measured on (#373 showed them equal), so the 20-paper rerun should use the version with that
change.

**#352 (the Markdown validation).** On #351's 20 documents with the DEV model:
- 17 have a summary, the five #373 newly made summarizable among them; m1-sop, runbook-en and
  deploy-zh stay too short;
- no document failed;
- 8.5 requests and 14.7k tokens per summarized document;
- the merged group of s02 is covered by its sentence; verify shows no trouble with
  `<subheading>`; `overview_text` joins Chinese sentences without stray spaces;
- one 277 KB manual completed in 145 s, with 158 requests and 460k tokens; its largest request
  had 9,985 input tokens;
- a heading-less paper ran the section-reduce path (part statements, then a section-level
  reduce): it completed, its largest request had 10,548 input tokens, and 1 of 20 plants was
  missed (a blind reader confirmed it a real error the judge let through; the bar allows 1).

Requests, tokens and section rewrite shares were measured with one verify per chunk. Verify goes
back to one request per section (the main line's ticket), so #352's own run, on the final
configuration, is the one that counts for them.

The CJK token estimate (size()/2.6) is low by 30 % for zh-TW and 19 % for zh-Hans (22 % and 14 % with a fitted per-step overhead; follow-up 3). Tables in `docs/validation/375/README.md`.

**#78 (summary tokens per document).** DEV model, `document-summary@3`:
- **Papers:** 139k tokens and 41 requests per paper (6 papers; #199 had 150k and 58), measured
  with one verify per chunk. Follow-up 1 reverts that, so expect requests near #199's. Tokens
  were not measured after the revert; #199's per-paper tokens are the closer guide.
- **Markdown corpus:** 14.7k tokens and 8.5 requests per summarized document (17 of 20).
- **A 277 KB manual:** 460k tokens and 158 requests.
- **All of the above were measured with one verify per chunk.** Verify goes back to one request
  per section, which raises requests (papers toward #199's 58) and tokens. #137's and #352's runs
  give the final numbers.
- **Latency per request (medians):** map 4.1 s, verify of a multi-section chunk 4.1 s, verify of
  one section or sentence 2.3 s, repair 2.9 s, overview verify 2.0 s, against the 2.4 s the
  budget uses.
- **Chinese prompts:** size()/2.6 underestimates zh-TW by 30 % and zh-Hans by 19 % of the real
  `prompt_tokens` (22 % and 14 % with a per-step overhead fitted on English).

## Files

- In git:
  - `samples.json`: the pre-registered samples (ids and sha256 of sentences, no text);
  - `run.py`, `report.py`, `test_run.py`;
  - `samples-topup.json` and `samples-reader-3s.json`: the top-ups' registrations;
  - `evidence-1.json` to `evidence-6.json`, `evidence-3r.json`, `evidence-3s.json` and
    `evidence-free.json`: counts, verdicts and ids;
    each holds its run's `raw_sha256` and spend.
- Outside git (`DATA` in `run.py`):
  - each item's `results.json`, with every output and request;
  - the ledger and the answer cache;
  - `labels.jsonl`;
  - item 4's document and its COPYRIGHT.

| Raw output | sha256 |
|---|---|
| item1/results.json | `81eef73a5259801a1c72e3b5137057b2d023dbf10e693d1e0b9cc35f806f8a2b` |
| item2/results.json | `f78887d18dc855572d20e7846170fff301a41b145176f7360bc8e1670e8f5ac5` |
| item3/results.json | `ea54a620b71b8b4b14d7978a0085965ba539c102d7226e8fa127af7dea17616a` |
| item4/results.json | `771c0caae8b73a6ba38fb283a1699eec79b52169323cb7f8e38ee91cf25b3d02` |
| item5/results.json | `ccfbab5a55b1e0c0ce930d1a2c464df6db7e3e8b1d45ca82e23b424bd3a39234` |
| item6/results.json | `3446690f06a96904abd569cbd15aaca917ff1f9fab4501c4890774ebafc978d8` |
| item3s/results.json | `edeeaeeceb8c8ce1e1695d654f45f4d172ba2aacc8f8c3f94a2fd71f1ff21ded` |
| item3r/results.json | `3d0606284d31d04091e8d87dc2e344650bb00fd042f2d8026427363a70eab211` |
| reader/pack.json (blind reader's pack) | `7e0631685c7fa38a7bc1389493fa657bb16895668c4929d16b68f524a1e839bc` |
| reader/answers.json (its answers) | `195bcc23b6d40e06c457a3e9d0d32f0612f9c98c84f7934eecb0a24bff1b2e55` |
| reader/pack-3s.json (item 3s reader's pack) | `839794812391cf8ecad809b4a08d2e3ff768a52406c1716cf899f3b7e20ff40c` |
| reader/answers-3s.json (its answers) | `741cf628883a5f214e8b8c3cab8667546ffebb2f128e176427e3e35f58497502` |
| ledger.jsonl | `8ba0f4ae26773829bc47e92a9072bc712ef939008451227240cd518ecf8b874f` |
| labels.jsonl | `ff5656e2656b001e96122b2fec329e4fa139843228d7d2f3d8270b2e0ccf337a` |

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a
PYTHONPATH=. uv run --frozen python docs/validation/375/run.py run ITEM      # 6, 1, 2, 3, 4, 5
PYTHONPATH=. uv run --frozen python docs/validation/375/report.py 1 2 3 4 5 6 free labels
# top-ups: 3s, then 3r once reader/verdicts.json is in place; reader3s writes the 3s reader's pack
PYTHONPATH=. uv run --frozen python docs/validation/375/run.py run 3s
PYTHONPATH=. uv run --frozen python docs/validation/375/run.py run 3r
PYTHONPATH=. uv run --frozen python docs/validation/375/report.py 3s 3r
PYTHONPATH=.:docs/validation/375 .venv/bin/python -m pytest docs/validation/375/test_run.py
```

A rerun reuses the stored answers in order and sends only what is missing. A new run of the same
sample needs an empty cache. #199's OUT must be in place for items 1, 2, 3 and 5.
