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
| 3. Oversized sections cut into parts | at most 2 of 30 plants missed | **3 missed** (all 3, on reading, are planting failures) | **fail** by the bar; the user decides (below) |
| 4. One large document (277 KB) | completes; largest request at most 20,000 input tokens | complete; largest 9,985 | **pass** |
| 5. Six papers against #199 | rewritten section sentences at most 10.5 %; no document failed | 26 / 311 = 8.4 %; none failed (the 3 unchanged-map papers alone: 11.6 %) | **pass** (pooled, as registered) |
| 6. Markdown corpus, 20 documents | (no bar) | 17 with a summary, 3 too short; none failed | done |

**Conclusion (ticket item 7).** `document-summary@3` can be the summary method of both profiles
after one change: verify goes back to one request per section (item 1). That change is the one
the ticket prescribes and #372 marked in `chunk()` and `planned()`. The other new paths held on
the real model: the bounded outline, the overview's prompt and `overview_text`, condensing, the
overview check against statements (item 2), and splitting sections into parts.

Items 4, 5 and 6 ran with the one-verify-per-chunk path that item 1 rejects. After the revert,
the following are not measured on the real model: their section rewrite shares, requests and
tokens, and the `<subheading>` check in verify.
- For PDF, #199's stored verdicts remain the per-section baseline: #373 showed the requests are
  equal.
- Markdown's merged groups have no such baseline. #352 measures them.

Items 2 and 3 used per-section requests and are not affected. Item 3 missed the bar by
one, but the misses come from the planter, not the judge, so whether it counts is the user's call.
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
| **Total** | 2,416,309 | **863** | 2,112,458 | 265,624 | **2,378,082 of 3,200,000** (US$6.88 at US$2 / 10 per million) |

Every send was answered and none timed out. Nothing was reused from the cache, so no item was
rerun. Three sends were the retry chain's resend after an invalid answer:
- a repair answer `"x"` in item 4 and in paper 6, resent by `_repair_parse` as the method
  intends; this is item 4's one "identical request sent twice", not the method repeating a
  request;
- a verify answer in s06 whose verdicts did not match the sentences.

Item 1 has 6 more identical pairs. Two sampled cases in the same chunk send the same
correct-sentence request, so each was judged once per case, as #199 judged a batch once per case. The
planting calls of items 2 and 3 (70 sends) are in the DEV ledger: #199 planted with Sonnet 5.5 on
the DEV key too (`score.PLANTER`), not with subagents. Real usage stayed within 0.84 to 1.07
times each estimate (the stop line was 1.3).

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

The pre-registered result is a fail. Whether to accept item 3 on this reading, or to rerun it with
new plants, is for the user (follow-up 2). The first two dev papers fit their target with 8 parts
or fewer, so the section-reduce path (more parts than sentences) ran in no item.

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

## Follow-ups (ticket texts, not opened)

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

Separately, the section-reduce path (a section with more parts than sentences) ran in no #375
item. Dev papers 6 and 20 take it without headings. A run of that path with plants is about
150k tokens.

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
It sent 30 % fewer requests and 7 % fewer tokens than #199. The overview check against statements,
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
  had 9,985 input tokens.

The CJK token estimate (size()/2.6) is low by 30 % for zh-TW and 19 % for zh-Hans (22 % and 14 % with a fitted per-step overhead; follow-up 3). Tables in `docs/validation/375/README.md`.

**#78 (summary tokens per document).** DEV model, `document-summary@3`:
- **Papers:** 139k tokens and 41 requests per paper (6 papers; #199 had 150k and 58), measured
  with one verify per chunk. Follow-up 1 reverts that, so expect requests near #199's. Tokens
  were not measured after the revert; #199's per-paper tokens are the closer guide.
- **Markdown corpus:** 14.7k tokens and 8.5 requests per summarized document (17 of 20).
- **A 277 KB manual:** 460k tokens and 158 requests.
- **Latency per request (medians):** map 4.1 s, verify of a multi-section chunk 4.1 s, verify of
  one section or sentence 2.3 s, repair 2.9 s, overview verify 2.0 s, against the 2.4 s the
  budget uses.
- **Chinese prompts:** size()/2.6 underestimates zh-TW by 30 % and zh-Hans by 19 % of the real
  `prompt_tokens` (22 % and 14 % with a per-step overhead fitted on English).

## Files

- In git:
  - `samples.json`: the pre-registered samples (ids and sha256 of sentences, no text);
  - `run.py`, `report.py`, `test_run.py`;
  - `evidence-1.json` to `evidence-6.json` and `evidence-free.json`: counts, verdicts and ids;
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
| ledger.jsonl | `d6f6980300ae9f6deb4b4950689054ba04847c394d72ddc94da09ce42199b104` |
| labels.jsonl | `ff5656e2656b001e96122b2fec329e4fa139843228d7d2f3d8270b2e0ccf337a` |

## Rerun

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a
PYTHONPATH=. uv run --frozen python docs/validation/375/run.py run ITEM      # 6, 1, 2, 3, 4, 5
PYTHONPATH=. uv run --frozen python docs/validation/375/report.py 1 2 3 4 5 6 free labels
PYTHONPATH=.:docs/validation/375 .venv/bin/python -m pytest docs/validation/375/test_run.py
```

A rerun reuses the stored answers in order and sends only what is missing. A new run of the same
sample needs an empty cache. #199's OUT must be in place for items 1, 2, 3 and 5.
