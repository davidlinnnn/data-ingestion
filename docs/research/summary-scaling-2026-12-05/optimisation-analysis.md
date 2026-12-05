# Document summary at 20 MB: optimisation analysis

Date: 2026-12-05. Analysis only: no code, ticket or profile was changed, and no model was called.

## 1. Findings in short

1. **Three steps of today's method do not scale, and each fails on its own.** The map request
   carries every heading of the document, the reduce request carries every kept sentence, and an
   overview sentence is verified against the whole text of every section it cites. At 20 MB the
   largest single request is 0.13M to 6.8M tokens, depending on the shape (computed).
2. **After those three are bounded, the cost no longer depends much on the section count.** A
   20 MB English document with sections of up to 100k characters costs 18M to 25M input tokens,
   a Traditional Chinese one 9M to 18M (computed). The reason is that every character is read
   twice: once by map and once by verify. That floor is 13.7M tokens for English and 8.5M for
   Chinese at 20 MB. Only a heading-less file is cheaper (7.9M, 5.1M), because it publishes 8
   section sentences in all.
3. **No lever that keeps a verified summary of every section goes below about 1.3 reads.** The
   only way to about one read is to publish fewer section summaries for large documents, and
   far fewer: a published section must be larger than about 130k characters before its second
   read goes away. That is a product question (section 8, question 1).
4. **The 900 s budget is then a capacity question, not a design question.** One 20 MB document
   with headings needs 0.6M to 1.7M tokens a minute for 15 minutes, or 7 to 25 chunk Activities
   at once (English) instead of 4 (computed, at 2.4 s a request). One such document costs as many summary tokens
   as about 160 papers of the #199 corpus (20M against 123k, measured mean).
5. **The section-count objection is right about request count and wrong about cost.** With a
   bounded outline, 710 or 180 sections in 1 MB cost the same tokens (1.2M to 1.3M). The count
   decides the number of requests and nothing else. No real manual has been measured, and the
   measurement costs no model call: run the method's `sections()` on three to five real manuals.
6. **Two shapes need a product ruling whatever the cost.** A file without headings is one
   Section, so its summary is at most 8 sentences plus the overview at any size. A file whose
   sections are all under 500 characters gets no summary at all (`no_text`); 10 of the 20
   documents of the #353 corpus already send no request (measured).

Recommendation: package P2 in section 7, built as a new method package for the Markdown family,
after a zero-cost measurement of real manuals and after the user answers questions 1 to 3.

## 2. Method of this analysis

`model.py` (same directory as this file) computes prompt lengths from the fixed text of the
method's own request builders (`map_request`, `verify_request`, `repair_request`,
`reduce_request`, `pack`, `section_target`, `overview_target`). Its `self_check()` asserts that
the arithmetic equals the real builders on a random 137-section document. It reproduces the
given figures: 845 planned requests and 119 chunks at 710 sections, 16,771 and 2,394 at 14,361
sections; map 2.42M characters against 2.40M given, verify 1.53M against 1.51M.

Labels used below: **measured** (from an evidence file in the repository), **computed** (from the
method's code by `model.py`), **estimated** (my assumption, stated).

| Assumption | Value | Source |
|---|---|---|
| Summarized characters per file byte, English | 0.89 | measured, the 1 MB synthetic file (880,547 of 987,278) |
| Characters per token | 2.6 English, 1.4 Chinese | measured on the DEV model (given) |
| Chinese bytes per character | 3 | given |
| Shapes are in characters for both languages | 1.2k, 5k, 20k, 100k | estimated; 20 MB of Chinese is 5.9M summarized characters |
| Heading length | 24 characters English, 10 Chinese | estimated; papers measured about 30 per outline line with the label |
| Sentence length | 200 characters English, 80 Chinese | estimated; the prompt asks for about 35 words |
| Sentences sent to repair | 8 % of section sentences, 6 % of overview sentences | measured range 6.5 to 10.5 % and 5 to 7 % (#199) |
| Sections an overview sentence cites | 3 | estimated; the code sets no limit |
| Seconds per request | 2.4, for every request | instructed; measured only on prompts of 1k to 2k tokens |
| A chunk's seconds | 2.4 x (2 + 2 x P(a repair in the chunk)) | computed: map, then verifies together, then repair and its verify |
| #369 (the receipt listing) | fixed | assumed; with it open, nothing here holds beyond about 1 MB |

The "mixed" shape repeats seven sections of 150 characters and three of 3,650 (mean 1,200). It
stands for the measured Markdown corpus, whose median section is 40 to 300 characters.
"tiny 300" is a document whose every section is under the 500-character minimum.

Why my 20 MB token totals for today are higher than the given 669M characters: the synthetic
file's headings are about 14 characters and mine are 24. The planned request counts match.

## 3. Today, by shape

"Requests planned (with repairs)" adds the expected repair and second verify. "Concurrency to
fit 900 s" is the number of chunk Activities at once that the chunk work needs. All computed.

| Language | Size | Shape | Sections | Chunks | Requests planned (with repairs) | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|---|---|---|
| en | 1 MB | tiny 300 | 2,966 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 1 MB | mixed 150/3650 | 741 | 148 | 386 (494) | 2.4M | 60k | 240 s | 2 |
| en | 1 MB | small 1.2k | 741 | 124 | 881 (1,001) | 2.2M | 67k | 215 s | 1 |
| en | 1 MB | moderate 5k | 178 | 178 | 372 (488) | 1.6M | 64k | 282 s | 2 |
| en | 1 MB | large 20k | 44 | 44 | 104 (162) | 1.6M | 32k | 86 s | 1 |
| en | 1 MB | large 100k | 8 | 8 | 32 (44) | 3.0M | 116k | 22 s | 1 |
| en | 1 MB | no headings | 1 | 1 | 18 (21) | 6.9M | 343k | 15 s | 1 |
| en | 5 MB | mixed 150/3650 | 3,708 | 741 | 1,868 (2,403) | 37.9M | 301k | 20 min | 6 |
| en | 5 MB | small 1.2k | 3,708 | 618 | 4,342 (4,937) | 32.9M | 335k | 17 min | 5 |
| en | 5 MB | moderate 5k | 890 | 890 | 1,796 (2,367) | 15.0M | 322k | 23 min | 7 |
| en | 5 MB | large 20k | 222 | 222 | 460 (746) | 7.1M | 160k | 404 s | 2 |
| en | 5 MB | large 100k | 44 | 44 | 104 (162) | 7.6M | 116k | 86 s | 1 |
| en | 5 MB | no headings | 1 | 1 | 18 (21) | 34.4M | 1.7M | 15 s | 1 |
| en | 20 MB | mixed 150/3650 | 14,833 | 2,966 | 7,431 (9,568) | 550.3M | 1.2M | 78 min | 21 |
| en | 20 MB | small 1.2k | 14,833 | 2,473 | 17,322 (19,697) | 464.3M | 1.3M | 69 min | 19 |
| en | 20 MB | moderate 5k | 3,560 | 3,560 | 7,136 (9,416) | 172.9M | 1.3M | 92 min | 25 |
| en | 20 MB | large 20k | 890 | 890 | 1,796 (2,937) | 34.1M | 643k | 27 min | 8 |
| en | 20 MB | large 100k | 178 | 178 | 372 (602) | 25.2M | 128k | 325 s | 2 |
| en | 20 MB | no headings | 1 | 1 | 18 (21) | 137.5M | 6.8M | 15 s | 1 |
| zh | 1 MB | mixed 150/3650 | 247 | 48 | 136 (172) | 874k | 16k | 83 s | 1 |
| zh | 1 MB | small 1.2k | 247 | 42 | 305 (346) | 836k | 18k | 78 s | 1 |
| zh | 1 MB | moderate 5k | 59 | 59 | 134 (174) | 895k | 17k | 99 s | 1 |
| zh | 1 MB | large 20k | 14 | 14 | 44 (64) | 1.4M | 43k | 33 s | 1 |
| zh | 1 MB | large 100k | 2 | 2 | 20 (24) | 2.9M | 143k | 15 s | 1 |
| zh | 1 MB | no headings | 1 | 1 | 18 (21) | 4.3M | 213k | 15 s | 1 |
| zh | 5 MB | mixed 150/3650 | 1,236 | 246 | 631 (810) | 6.7M | 79k | 394 s | 2 |
| zh | 5 MB | small 1.2k | 1,236 | 206 | 1,458 (1,658) | 6.3M | 89k | 352 s | 2 |
| zh | 5 MB | moderate 5k | 296 | 296 | 608 (799) | 4.5M | 85k | 464 s | 3 |
| zh | 5 MB | large 20k | 74 | 74 | 164 (261) | 4.5M | 43k | 140 s | 1 |
| zh | 5 MB | large 100k | 14 | 14 | 44 (64) | 6.9M | 215k | 33 s | 1 |
| zh | 5 MB | no headings | 1 | 1 | 18 (21) | 21.3M | 1.1M | 15 s | 1 |
| zh | 20 MB | mixed 150/3650 | 4,944 | 988 | 2,486 (3,199) | 71.0M | 320k | 26 min | 7 |
| zh | 20 MB | small 1.2k | 4,944 | 824 | 5,784 (6,577) | 62.2M | 356k | 23 min | 7 |
| zh | 20 MB | moderate 5k | 1,186 | 1,186 | 2,388 (3,149) | 29.7M | 342k | 31 min | 9 |
| zh | 20 MB | large 20k | 296 | 296 | 608 (989) | 16.4M | 170k | 536 s | 3 |
| zh | 20 MB | large 100k | 59 | 59 | 134 (211) | 17.6M | 215k | 113 s | 1 |
| zh | 20 MB | no headings | 1 | 1 | 18 (21) | 85.1M | 4.2M | 15 s | 1 |

"tiny 300" rows are zero at every size (Chinese too): no section reaches a target, so no request
is sent and the outcome is `no_text`.

Wall-clock figures for rows with a largest request above about 10k tokens are not real: the
2.4 s assumption does not hold there, and the profile's 120 s request deadline would end the
request first. The no-headings rows show "15 s" for 18 requests of the whole document.

What reads the tokens today, 20 MB English, small sections (computed): map 449M of 464M, and of
that the outline is 437M. Each map request is 181k tokens, of which 3k is the chunk's text.

## 4. The levers

Each table shows today → with this lever alone, for the rows it changes. The full tables for
every shape, size and language are in the appendix. All figures computed unless marked.

### A. Bound the outline in the map request

Mechanism: the map prompt lists the headings of the chunk's own sections and 20 on each side
(modelled), not every heading. A variant adds the ancestors of the chunk's sections; it needs
the heading level, which the method does not receive today (see section 6).

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | small 1.2k | 881 → 881 | 2.2M → 1.3M | 67k → 67k | no change |
| en | 5 MB | small 1.2k | 4,342 → 4,342 | 32.9M → 6.2M | 335k → 335k | no change |
| en | 20 MB | mixed | 7,431 → 7,431 | 550.3M → 23.1M | 1.2M → 1.2M | no change |
| en | 20 MB | small 1.2k | 17,322 → 17,322 | 464.3M → 24.7M | 1.3M → 1.3M | no change |
| en | 20 MB | moderate 5k | 7,136 → 7,136 | 172.9M → 25.0M | 1.3M → 1.3M | no change |
| en | 20 MB | large 20k | 1,796 → 1,796 | 34.1M → 25.4M | 643k → 643k | no change |
| zh | 20 MB | small 1.2k | 5,784 → 5,784 | 62.2M → 13.9M | 356k → 356k | no change |
| zh | 20 MB | moderate 5k | 2,388 → 2,388 | 29.7M → 14.2M | 342k → 342k | no change |

No effect on large 100k and no headings (their outline is already short). The largest request
does not move because the reduce is larger than the map; A removes the second-largest (a 181k
token map).

- Quality risk: low. The prompt uses the outline "only to judge what matters". For a document
  of up to about 40 sections the window is the whole outline, so every paper of #199 gets the
  same prompt as today. An outline of 14,000 headings has never been validated either.
- Evidence: none for large documents, in either direction.
- Smallest experiment: on one real manual of 300 or more sections, 30 chunks mapped twice (full
  outline, windowed), the 60 answers compared blind in pairs. About 60 map and 60 judging calls,
  under 0.5M tokens. Accept unless the windowed answer is judged worse in more than 20 % of
  pairs and the verify step rewrites more of its sentences.

### B. Verify once per chunk

Mechanism: one verify request holds the chunk's sections and all their sentences, each sentence
still judged against its own section (the sentence is listed under its section's id). That
keeps the Contract's rule "a section sentence's evidence is its own section".

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | small 1.2k | 881 → 264 | 2.2M → 2.1M | no change | no change |
| en | 5 MB | small 1.2k | 4,342 → 1,252 | 32.9M → 32.2M | no change | no change |
| en | 20 MB | small 1.2k | 17,322 → 4,962 | 464.3M → 461.2M | no change | no change |
| en | 20 MB | mixed | 7,431 → 5,948 | no change | no change | no change |
| zh | 20 MB | small 1.2k | 5,784 → 1,664 | 62.2M → 60.4M | no change | no change |

No effect where a section is a chunk or larger (moderate, large, no headings). B cuts requests
by up to 71 % and tokens by only the fixed 573 characters of each saved verify prompt: after A,
12.2M → 9.1M verify tokens at 20 MB English small sections (about 13 % of that document).
Wall-clock does not move at a fixed 2.4 s, because a chunk's verifies already run together; the
requests in flight per document fall from about 24 to 4.

- Quality risk: medium. This is the D4 question again. #155 batched per section on the
  condition that the catch rate is measured and reverted if it drops; it held (80/86, then
  50/50 severe and 48/49 moderate in #199's A7, measured). A chunk is up to 16 sections, and
  #164 measured that a judge given more to restate misses one-word errors (scope 16/18 → 12/18
  with reason first). A possible gain: about 11 of 61 rewrites in #155's spot check were facts
  supported in another section; that gain appears only if the judge may use the neighbouring
  sections, which the Contract's rule forbids.
- Smallest experiment: the stored 150 plants of A7 judged again with the chunk-level request,
  plus a control arm with today's request, as #164's `--rejudge` did
  (`docs/validation/80/t5b-accuracy/run.py`, `docs/validation/199/score.py`). About 600 calls
  and 2M tokens. Accept when severe plus moderate catches are at most 2 below the control arm's
  (of 99) and false drops at most 2 above; otherwise keep per-section verify.

### C. Hierarchical reduce

Mechanism: up to 200 statements go to one reduce request as today. Above that, groups of 200
are each reduced to 10 sentences that keep their sources, and the results are reduced again. A
document under 200 statements takes today's path unchanged (every #199 paper: mean 47).

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | small 1.2k | 881 → 885 | no change | 67k → 18k | +2 s |
| en | 5 MB | small 1.2k | 4,342 → 4,361 | no change | 335k → 47k | +2 s |
| en | 20 MB | small 1.2k | 17,322 → 17,401 | no change | 1.3M → 181k | +5 s |
| en | 20 MB | moderate 5k | 7,136 → 7,212 | no change | 1.3M → 44k | +5 s |
| en | 20 MB | large 20k | 1,796 → 1,834 | no change | 643k → 23k | +5 s |
| en | 20 MB | large 100k | 372 → 380 | no change | 128k → 116k | +3 s |
| zh | 20 MB | small 1.2k | 5,784 → 5,811 | no change | 356k → 65k | +5 s |

What remains as the largest request after C is the map with its outline (181k) or an overview
verify (116k, 215k Chinese): C needs A and I beside it.

- Quality risk: low to medium for the overview's coverage; none for small documents.
- Evidence: the repository's research note of 2026-11-02 chose one flat reduce because "at our
  scale it already fits" and said to add a level "only if the context window turns out smaller";
  it cites a study in which hierarchical merging scored 89.1 to 91.1 on coherence and chunk size
  did not change it. This lever is that deferred case, not a reversal.
- Smallest experiment: two or three real documents of about 1 MB, the overview made both ways on
  a model whose window holds the flat request (about 66k tokens), compared blind. About 20
  reduce and 60 verify calls, under 0.5M tokens. Accept unless the hierarchical overview is
  preferred less than a third of the time or its sentences are rewritten or dropped more often.

### D. Summarise only down to a heading depth (and O, the overview only)

Mechanism: for a large document, sections below depth d are merged into their ancestor before
the summary, so fewer and larger Sections are published. The end of this scale is lever O: the
document gets an overview and no section sentences.

What consumers receive today (content specification §3.3): `{overview: [{text, evidence:
[{section_id}]}], sections: [{section_id, heading, sentences: [{text}]}]}`, delivered whole
("never cut to a size"), with every summarized section listed in reading order and `sentences`
empty for a section under 500 characters. At 20 MB with small sections that is 14,833 section
entries and about 14,800 sentences, roughly 5 MB of summary inside the content (estimated).

D alone does not reduce the first read: every character must still be read once to write the
merged section's sentences. It reduces the second read only when the merged sections are very
large. With lever F, a merged section's 8 sentences are each verified against the parts they
cite (2 assumed), which is 16 part reads; a 100k section has 13 parts, so nothing is saved
(P2, 20 MB English: 18.0M tokens at 100k sections against 20.9M at 20k). The saving starts
above about 130k characters per published section, and a depth limit that leaves sections that
large is close to lever O. Lever O, computed (the shape does not matter, since chunks are
filled whatever the headings are):

| Language | Size | Requests | Input tokens | Largest request | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|
| en | 1 MB | 130 | 553k | 6.5k | 77 s | 1 |
| en | 5 MB | 579 | 2.3M | 6.5k | 344 s | 2 |
| en | 20 MB | 2,266 | 8.9M | 6.5k | 22 min | 7 |
| en | 20 MB, chunks 3x | 766 | 7.8M | 19k | 455 s | 3 |
| zh | 20 MB | 1,408 | 5.7M | 6.8k | 14 min | 4 |
| zh | 20 MB, chunks 3x | 481 | 5.0M | 19k | 286 s | 2 |

In O each chunk is mapped to two statements that are not published and not verified; the
overview sentences are verified against the text of the chunks they cite, so every published
sentence is still checked against source text.

- Quality risk: the loss of the per-section summaries is the product's choice. The risk to the
  overview is that it is built from statements nobody verified; its own sentences are still
  checked against text. Merged sections hit the 8-sentence cap sooner (a 100k section gets 8
  sentences, one per 12,500 characters).
- Evidence: none. Today's overview is built only from verified sentences.
- Smallest experiment: the 20 papers' overviews made by O's path and compared with the stored
  ones of #199: the share of overview sentences the verify step rewrites or drops (stored: 5 to
  7 % rewritten, none dropped) and a blind preference. About 200 map, 20 reduce and 300 verify
  calls, 1M tokens. Accept when the rewritten and dropped share is not above 10 % and O's
  overview is not preferred less than a third of the time.
- This is product question 1. D needs the heading level, which Markdown parsing does not
  deliver today; O does not.

### E. A chunk Activity reads only its own sections

Mechanism: each chunk Activity reads a small per-chunk input, not the whole `sections.json`.

- Requests, tokens, largest request: no change.
- At 20 MB with small sections today: 2,473 reads of about 19 MB, 47 GB from the object store
  (computed). Parsing 19 MB of JSON took 14 ms here (measured, one run); the transfer and the
  digest check were not measured. Estimated 0.1 to 0.3 s per chunk, so 1 to 3 minutes of the
  document's wall-clock at 4, and about 100 MB of worker memory per Activity in flight
  (estimated).
- It can be done in the stage without touching the method: write per chunk a copy of the
  sections document in which the other sections' text is empty. The method builds the same
  requests from it, so PDF output is byte-identical. After A, the per-chunk input no longer
  needs the other headings either.
- Quality risk: none. Experiment: none; a unit test that the requests are identical, and
  `docs/validation/353/timed.py` on the 20 MB synthetic file with the stand-in (no model call).
- The overview Activity also reads every chunk result one after another (2,473 reads); the same
  ticket should bound that.

### F. Split a section larger than a chunk

Mechanism: a section above the chunk size is cut at its paragraph boundaries into parts of at
most one chunk. With no more parts than its sentence target, each part writes its share of the
section's sentences and they are verified against that part. With more parts (a section above
about 64k characters), each part writes two unpublished statements, a section-level reduce
turns them into the section's 8 sentences, and each is verified against the parts it cites.

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | no headings | 18 → 139 | 6.9M → 6.2M | 343k → 343k | 15 s (not real) → 75 s |
| en | 20 MB | large 20k | 1,796 → 5,356 | 34.1M → 47.3M | 643k → 643k | 27 min → 64 min |
| en | 20 MB | large 100k | 372 → 3,932 | 25.2M → 23.5M | 128k → 128k | 325 s (not real) → 23 min |
| en | 20 MB | no headings | 18 → 2,275 | 137.5M → 122.9M | 6.8M → 6.8M | 15 s (not real) → 22 min |
| zh | 20 MB | no headings | 18 → 775 | 85.1M → 76.0M | 4.2M → 4.2M | 15 s (not real) → 8 min |

F alone fixes the map and section verify requests but not the overview step: each of the 5 to
15 overview sentences is still verified against the whole text of the sections it cites, which
for a heading-less file is the whole document 15 times. F needs I. With A, C, F and I together
the no-headings row is 2,275 requests, 7.9M tokens and 18k largest. The part statements are
not verified; verifying them as well would make it 4,500 requests and 18.2M tokens.

- Also needed outside the method: `request_cap` is 40 x sections + 20, so a heading-less file
  has a cap of 60 requests. The formula must count chunks or parts.
- Quality risk: medium and unmeasured. A7 and #155 cover sections of about 1k characters; the
  largest section in the paper corpus is about 9k. Nothing in the repository covers 20k to 100k
  of evidence, or manuals. A large section's sentences are written from part statements that
  nobody verified; the sentences themselves are still verified against the text of the parts
  they cite.
- Smallest experiment: five papers of the dev set with their headings removed (heading-less
  files of 30k to 100k characters), summarized by the split path and by today's single request
  on a model whose window holds it, then A7's planted-error check on the split path's verify
  and a blind comparison of the 8 sentences. About 150 calls, 1M tokens. Accept when severe and
  moderate catches match A7's level and the split summary is not judged worse.

### G. Sizes in tokens, not characters

Mechanism: the chunk size, the sentence allowance and the 500-character minimum become token
sizes, estimated inside the method from character classes (no tokenizer dependency): a Chinese
chunk becomes 4,300 characters, a sentence is allowed per 800 Chinese characters, and a Chinese
section of 270 characters or more gets a sentence. English is unchanged.

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| zh | 1 MB | small 1.2k | 305 → 346 | 836k → 1.1M | 18k → 36k | 78 s → 146 s |
| zh | 20 MB | tiny 300 | 0 → 21,206 | 0 → 373M | 0 → 1.4M | 0 → 48 min |
| zh | 20 MB | small 1.2k | 5,784 → 6,608 | 62.2M → 113.2M | 356k → 713k | 23 min → 46 min |
| zh | 20 MB | moderate 5k | 2,388 → 2,388 | 29.7M → 32.6M | 342k → 598k | 31 min → 34 min |

Alone, G makes Chinese documents cost more: more chunks each repeat the outline, and more
sentences are written. It only makes sense with A and C. Its value is a bounded request (a
Chinese chunk today is 5.7k tokens against 3.1k English, and a 100k-character Chinese section
is 71k tokens) and equal treatment: today a Chinese section gets about half the sentences of an
English section with the same content.

- Quality risk: low. More sentences for Chinese text means more verify work, not less checking.
- Evidence and experiment, no model call: compare the estimator with `usage.prompt_tokens` in
  the stored receipts of #199 (English) and #353 (two Chinese documents). Accept within 15 %.
  The company model's tokenizer differs; the estimate only has to bound the request.
- Whether Chinese documents should get more sentences is product question 6.

### I. Verify an overview sentence against the statements it cites (new)

Mechanism: an overview sentence is judged against the verified section sentences its sources
name, not against the full text of those sections. The published evidence (section ids) is
unchanged.

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | large 100k | no change | 3.0M → 1.0M | 116k → 39k | no change |
| en | 1 MB | no headings | no change | 6.9M → 1.1M | 343k → 343k | no change |
| en | 20 MB | no headings | no change | 137.5M → 22.5M | 6.8M → 6.8M | no change |
| zh | 20 MB | large 100k | no change | 17.6M → 14.0M | 215k → 73k | no change |
| zh | 20 MB | no headings | no change | 85.1M → 13.9M | 4.2M → 4.2M | no change |

Today the overview verify has no bound at all: `overview()` takes the union of every cited
section. I is the lever that removes that request type's dependence on section size.

- Quality risk: medium. The check becomes two hops (overview sentence → statements → text).
  An error that the section verify missed can no longer be caught at the overview. A7's subtle
  tier (19/48) shows what the section verify lets through.
- Alternative with less risk and less saving: keep the text check but only for sections under a
  size, and use the statements for larger ones.
- Smallest experiment: plant errors in 100 of #199's 139 overview sentences with A7's planter
  and judge each both ways. About 400 calls, 1M tokens. Accept when severe plus moderate
  catches are at most 3 points below the text arm's.

### K. Larger chunks (new; a constant)

Mechanism: `CHUNK_CHARS` 8,000 → 24,000 (9k tokens).

| Language | Size | Shape | Requests | Input tokens | Largest request | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 20 MB | small 1.2k | 17,322 → 15,591 | 464.3M → 155.3M | no change | 69 min → 27 min |
| en | 20 MB | moderate 5k | 7,136 → 4,466 | 172.9M → 60.2M | no change | 92 min → 31 min |
| zh | 20 MB | small 1.2k | 5,784 → 5,208 | 62.2M → 27.9M | no change | 23 min → 9 min |

After A the token saving is small (21.7M → 20.2M in P2); what K buys is a third of the chunk
Activities, so a third of the wall-clock at a fixed concurrency. That wall-clock gain is
overstated: a map answer of 20 sections takes longer than 2.4 s (estimated; latency follows
output length).

- Quality risk: medium. A map request would summarize up to about 48 sections at once.
- Evidence: the study cited in the research note found chunk size did not change hierarchical
  merging (2,048 against 88k tokens). Not measured here.
- Smallest experiment: the 20 papers rerun at 24k (each becomes 2 to 5 chunks); compare the
  share of sentences the verify step rewrites or drops with #199's 6.5 % and 0.1 %. About
  2.5M tokens. Accept when it is not above 10.5 % (the dev set's value).

### Q. Verify against quotes (new; a research bet)

Mechanism: map returns, with each sentence, the passages it rests on; the code checks each
passage is in the section word for word (no tokens); verify reads the sentences and their
quotes, not the section.

At 20 MB English, small sections, with A, C, F, G, I: 21.7M → 16.2M tokens (verify 9.1M →
3.6M). Wall-clock rises (estimated x1.6 per chunk) because the map answer is about three times
longer. It is the only lever that keeps per-section summaries and goes under two reads, and it
stops at about 1.3.

- Quality risk: high. The judge no longer sees what surrounds the quote, so a sentence that
  drops a condition stated elsewhere in the section ("for one model only", one of A7's two
  false-drop cases was of this kind) can pass.
- Smallest experiment: A7's 150 plants judged with quotes produced by a map-with-quotes rerun
  of the 20 papers. About 1.5M tokens. Accept only when severe plus moderate catches do not
  fall and at least 95 % of quotes match the text word for word.
- Not recommended for the pilot.

### Runtime values (no method change)

- `summary_concurrency_per_document` and `summary_budget_s`: after P2, a 20 MB English document
  needs 6 to 25 chunks at once to fit 900 s, or a budget of 22 to 92 minutes at 4 (computed).
  Either is a profile runtime value. A higher per-document concurrency takes the fairness the
  per-document limit gives the other documents of a burst; a per-size budget keeps it.
- Workers: one summary worker keeps 16 requests in flight (6.7 requests a second at 2.4 s).
  A P2 document of 2,300 to 9,500 requests is 6 to 24 minutes of one whole worker (computed).
- `request_cap`: see F.
- Assessed and rejected: **skipping verify** on some sentences. Verify rewrites 6.5 to 10.5 %
  of section sentences, and #155's spot check found more than half of those rewrites were real
  corrections (measured). The domain definition says every statement is checked before
  publication. **Refine (sequential) summarising**: rejected in the research note; it is
  sequential and scored lower.
- Assessed and not recommended as a lever of its own: **a sentence budget per document** (for
  example at most 2,000 section sentences, by raising the characters per sentence with the
  document's size). A section with no sentence needs no verify, so the second read shrinks with
  the budget, but a chunk is still mapped while any of its sections has a target. It saves
  tokens only by leaving most sections without sentences, which is question 1 answered by a
  formula; lever O is its end point and is simpler to state in the Contract.
- Not assessed with numbers: **prompt caching**. The map prompt's stable part is its start
  (title and outline), so a serving stack with prefix caching would cut the compute of today's
  outline; whether the company's service has it, and whether cached tokens count toward its
  quota, is unknown. A removes those tokens whatever the answer.
- **Tolerating a failed chunk**: today one chunk ending in a refusal or a second invalid answer
  fails the whole summary, and the completeness rule then fails the request. #199 saw 2 invalid
  first answers and no refusal in 1,064 requests (measured). If invalid answers are independent,
  a 20,000-request summary fails with 7 % probability (computed); at a per-request refusal rate
  of 1 in 10,000, which the data cannot exclude, with 86 %. See product question 7.

## 5. What is required for a 20 MB document to complete

The context window W is a parameter; the company model's limit is not known to me. 8,000 tokens
are reserved for the answer (`MAX_TOKENS`), so a prompt must be at most W − 8k.

Largest request today against W (computed):

| Size | Shapes that fit 32k | fit 128k | fit 200k | fit 1M |
|---|---|---|---|---|
| 1 MB English | none | all but no headings | all but no headings | all |
| 1 MB Chinese | mixed, small, moderate | those and large 20k | all but no headings | all |
| 5 MB English | none | large 100k | large 20k, large 100k | all but no headings |
| 5 MB Chinese | none | mixed, small, moderate, large 20k | the same | all but no headings |
| 20 MB English | none | none | large 100k | large 20k, large 100k |
| 20 MB Chinese | none | none | large 20k | all but no headings |

So today's method does not fit a 32k window even at the current 1 MB limit for English, and no
window up to 1M makes every 20 MB shape fit.

| Constraint | Required | Why |
|---|---|---|
| Context window, any W up to 1M | C | the reduce is 1.2M to 1.3M tokens at 20 MB with small or moderate sections |
| Context window, any W | F and I | a heading-less 20 MB file is one request of 6.8M tokens (4.2M Chinese), sent about 17 times |
| Context window, W ≤ 128k | A | each map request is 181k tokens at 20 MB with small sections and 24-character headings. With the synthetic file's 14-character headings it is about 110k, which just fits 128k: this row depends on heading length, the cost saving of A does not |
| Context window, W ≤ 128k (English), W ≤ 200k (Chinese) | I | an overview verify of three 100k sections is 116k tokens English, 215k Chinese |
| Context window, W = 32k | nothing more; a reduce group under 200 leaves more room | after A, C, F, I the largest request is 18k of the 24k usable (a reduce group of 200); a Chinese chunk is 7k |
| 120 s request deadline | A, C, F, I | every request above is far beyond the measured 1k to 2k token prompts |
| `request_cap` | the cap formula | 60 requests for a heading-less file |
| 900 s summary budget | concurrency or budget, and model capacity | 22 to 92 minutes at 4 after P1 or P2 (English) |
| 25-minute target | model capacity, or lever O | see below |
| #369 | fixed first | listing cost grows with the square of the requests |

Levers that only reduce cost: B (requests), E (object-store reads), K (Activities), Q (tokens).
G is cost-neutral for English and a bound for Chinese.

After A, C, F and I, the largest request is 18k tokens in every shape, size and language
(computed), and it is the reduce group, whose size is a free constant.

**The time target.** After P2 a 20 MB English document with headings is 18M to 25M input tokens:

| Tokens a minute available to this one document | Minutes for 20M tokens |
|---|---|
| 85k (what #199 computed the pilot needs in all) | 235 |
| 500k | 40 |
| 1.5M | 13 |
| 6M (the all-PDF burst's summary load in #199) | 3.3 |

A 20 MB document with headings meets the 900 s budget only where it alone may use about 1.2M to
1.7M tokens a minute. With lever O it needs 0.4M to 0.6M. In a burst of 500 documents, three 20 MB documents
equal the summary tokens of all the other 497 at the paper mean (computed: 60M against 61M).

## 6. What each lever changes in the system

Facts checked in the code:

- The method package name is the method id, and the profile loader requires the package's
  `VERSION` to equal the profile's. Two versions of `document-summary` cannot coexist. Any edit
  to the package changes its digest, so it changes the PDF family's reuse keys and separates
  the code from the #199 and #233 evidence, even behind a "large documents only" switch.
- Therefore every method-level lever (A, B, C, F, G, I, K, Q, O) means **a new method package
  for the Markdown family**, a copy of the 510-line package, as the Markdown profile design
  already did for Picture Interpretation for the same reason. `paper-pdf@1` keeps
  `document-summary@2` untouched. `markdown@1` is a draft under `tests/profiles/` and may list
  the new method without a version step.
- The content check that resolves summary `section_id`s matches the method id
  `document-summary` literally, in the PDF mapper's package, which the Markdown mapper imports.
  A new method id needs that check reached some other way without editing the PDF mapper's
  package. This is a design point for the ticket, not solved here.
- The summary's input for Markdown is built by `summary_document` in the Markdown stage from
  text blocks and their labels; the heading level is not in it, and the Markdown parse does not
  deliver a level. `sections()` reads labels only.
- `scripts/check-method-versions` binds only profiles marked released at the merge base; the
  loader's version check and the reuse key bind now.

| Lever | Method | Profile | Content Contract | PDF | Size (estimated) |
|---|---|---|---|---|---|
| A, window | new package | draft `markdown@1` lists it | none | none | 20 lines |
| A, ancestors | new package, plus the level in the Markdown stage's summary input and parse | same | none | none | 60 lines |
| B | new package | same | none (each sentence still judged against its own section) | none | 50 lines |
| C | new package | same | none | none | 80 lines |
| D | new package, plus the level as in A | same | yes: a section without sentences for a reason other than size needs a declared limitation; doc review gate | none | 100 lines and the Contract change |
| O | new package | same | yes, as D | none | 100 lines and the Contract change |
| E | none (stage) | none | none | shared stage; output identical, shown by test | 40 lines |
| F | new package (the sections document gains parts) | same | none (evidence stays the section) | none | 150 lines |
| G | new package | same | none in shape; Chinese documents get more sentences | none | 30 lines |
| I | new package | same | wording: §3.3 and the domain definition say each statement is checked against its evidence; the overview's check becomes indirect; doc review gate | none | 30 lines |
| K | new package | same | none | none | 1 line |
| Q | new package (map schema) | same | none | none | 120 lines |
| cap formula, chunk tolerance | none (stage) | none | tolerance: yes, a declared gap | shared stage; PDF behaviour must not change | 30 to 80 lines |
| concurrency, budget | none | runtime values of the draft | none | none | 2 lines |

Content specification §3.3 names `document-summary@2` as the shape's owner; with a second
method the wording changes even when the shape does not.

## 7. Packages

All figures computed; 20 MB rows. P1 = A, C, F, I, E and the cap formula. P2 = P1 + B + G.
P3 = P2 with lever O above a size threshold (and K).

| Package | Shape | en requests (with repairs) | en tokens | en wall-clock at 4 | en concurrency for 900 s | zh requests | zh tokens | zh wall-clock at 4 |
|---|---|---|---|---|---|---|---|---|
| Today | small 1.2k | 17,322 (19,697) | 464M | fails | — | 5,784 | 62M | fails |
| Today | no headings | 18 | 138M | fails | — | 18 | 85M | fails |
| P1 | mixed | 7,502 (9,639) | 23.1M | 78 min | 21 | 2,511 | 12.9M | 26 min |
| P1 | small 1.2k | 17,401 (19,776) | 24.8M | 69 min | 19 | 5,811 | 13.8M | 23 min |
| P1 | moderate 5k | 7,212 (9,492) | 25.0M | 92 min | 25 | 2,414 | 14.0M | 31 min |
| P1 | large 20k | 5,394 (6,535) | 20.9M | 64 min | 18 | 1,804 | 12.1M | 21 min |
| P1 | large 100k | 3,940 (3,942) | 18.0M | 23 min | 7 | 1,317 | 10.5M | 8 min |
| P1 | no headings | 2,275 (2,277) | 7.9M | 22 min | 6 | 775 | 4.8M | 8 min |
| P2 | mixed | 6,019 (8,156) | 23.6M | 78 min | 21 | 3,020 | 15.8M | 40 min |
| P2 | small 1.2k | 5,041 (7,416) | 21.7M | 69 min | 19 | 3,365 | 14.9M | 46 min |
| P2 | moderate 5k | 7,212 (9,492) | 25.0M | 92 min | 25 | 4,805 | 16.2M | 60 min |
| P2 | large 20k | 5,394 (6,535) | 20.9M | 64 min | 18 | 2,988 | 12.1M | 33 min |
| P2 | large 100k | 3,940 (3,942) | 18.0M | 23 min | 7 | 1,966 | 8.7M | 14 min |
| P2 | no headings | 2,275 (2,277) | 7.9M | 22 min | 6 | 1,417 | 5.1M | 14 min |
| P2 + K | small 1.2k | 1,579 (3,954) | 20.2M | 27 min | 8 | 1,059 | 13.4M | 18 min |
| P2 + K | no headings | 775 (777) | 7.3M | 8 min | 2 | 490 | 4.7M | 5 min |
| P3 (O) | any | 2,266 | 8.9M | 22 min | 7 | 1,408 | 5.7M | 14 min |
| P3 (O + K) | any | 766 | 7.8M | 8 min | 3 | 481 | 5.0M | 5 min |

At 1 MB and 5 MB: P2 is 0.5M to 1.3M tokens and 70 to 284 s at 1 MB English, 2.0M to 6.2M
tokens and 6 to 23 minutes at 5 MB English; Chinese 0.3M to 0.9M and 1.3M to 4.5M (the low end
is the heading-less file). Largest
request 18k everywhere. Full rows in the appendix. In P2 the Chinese wall-clock is longer than
in P1 because G makes Chinese chunks token-sized, so there are more of them; the tokens are what
count against capacity.

| Package | What it gives | Validation cost | Open product questions |
|---|---|---|---|
| P1, minimum to complete | Every shape fits an 18k request; tokens 1.3 to 1.8 times the two-read floor where sections are published (0.6 for a heading-less file); same published summary as today | Experiments A, C, F, I: about 3M tokens and one real manual; plus a stand-in run at 20 MB | 2, 3, 4, 7 |
| P2, balanced | P1 with a third of the requests for heading-dense documents and bounded Chinese requests | P1's plus B's rejudge (2M tokens) and G's receipt comparison (no call): about 5M tokens | P1's and 6 |
| P3, largest saving | About one read: 40 % of P2's tokens; fits 900 s at 7 chunks at once | P2's, minus B for large documents, plus O's experiment (1M tokens); the Contract change and its review | P2's and 1 (it is the decision) |

**Recommendation: P2**, with K held back until its experiment, and P3's lever O built only if
question 1 is answered that way. P2 keeps the published summary and the Contract as they are,
its two riskier pieces (B and I) each have a cheap pre-registered test on stored data, and it
makes every shape bounded so that the remaining question is only capacity.

What would change the recommendation:

- If the capacity one document may take is near the pilot's total (about 100k tokens a minute),
  a 20 MB document under P2 takes 3 to 4 hours. Then P3, or a lower size limit for the summary
  than for the file, is required to meet any time target.
- If the real manuals measured have a few thousand characters per section and consumers do not
  use section summaries of large documents, go to P3 directly and skip B.
- If the context window is 32k, P2 still fits (18k of 24k usable), with little room: cut the
  reduce group below 200.
- If B's rejudge fails, drop B: P1's requests (up to 20,000 per document) then make question 7
  (tolerating a failed chunk) required, not optional.

Order that costs nothing first: measure three to five real manuals with `sections()` (no model
call), fix #369, do E in the stage.

## 8. Product questions for the user

1. **How fine must the summary of a large document be?**
   Meaning: whether every heading gets its own summary sentences at any document size.
   Consumer: projection owners (the wiki and retrieval projections), who would read
   `enrichments[].content` of the Document Summary. No code in this repository reads it: the
   SDK, the reference projection and the owner guide do not mention the summary (searched), so
   what owners need from it is not recorded anywhere I could find.
   Today: every heading with 500 characters of text, at any depth, gets 1 to 8 sentences; a
   20 MB manual would carry about 14,800.
   Options: (a) keep it: two reads, 18M to 25M tokens at 20 MB; (b) only down to a heading
   depth above a size: saves little unless the remaining sections are above about 130k
   characters, and needs the heading level delivered; (c) overview
   only above a size: about 8M to 9M tokens, section entries with no sentences and a declared
   limitation in the content; (d) a cap on summarized text with a declared limitation: cost
   proportional to the cap, and part of the document is not in the summary at all.

2. **Is the summary inside the 25-minute target for a document of this size?**
   Meaning: whether "canonical within 25 minutes" holds for a 20 MB file as for a paper.
   Consumer: the Source that waits for the document, and every owner behind it.
   Today: the summary has 900 s; when it runs out the summary is `SERVICE_UNAVAILABLE` and the
   completeness rule fails the request as retryable. A rerun reuses the finished chunks.
   Options: (a) the same target: needs 1.2M to 1.7M tokens a minute for that one document, or
   option 1(c); (b) a budget that grows with size (about 0.5 to 1.5 hours at 20 MB with today's
   4 at once); (c) the document becomes canonical without a summary above a size, with a
   declared limitation; a summary added later would be a new revision.

3. **How much of the summary model may one document take?**
   Meaning: a per-document ceiling on tokens or on requests at once during a burst.
   Consumer: the other 499 documents of the burst and the team that provides the model.
   Today: 4 chunks at once per document, a fairness key per document, no token ceiling.
   Options: (a) keep 4: a 20 MB document takes about an hour and disturbs nobody; (b) raise it
   for large documents: faster, and one document can take most of a small quota; (c) set a
   token ceiling per document: bounded cost, and a document over it gets option 1(c) or (d).

4. **What is the summary of a large file with no headings?**
   Meaning: such a file is one Section by the domain definition.
   Consumer: the same projection owners.
   Today: one Section, so at most 8 sentences and the overview, whatever the size; at 20 MB it
   cannot run at all.
   Options: (a) keep one Section (F makes it run, at 7.9M tokens): 8 sentences for 20 MB; (b) make sections of a
   fixed size for the summary: finer, but a `section_id` is a heading's block reference in the
   Contract, so the Contract changes.

5. **Should a section under 500 characters stay without a sentence?**
   Meaning: heading-dense Markdown has mostly small sections.
   Consumer: the same.
   Today: such a section is listed with no sentences; 10 of the 20 corpus documents get no
   summary at all (`no_text`); a manual made only of small sections gets none at any size.
   Options: (a) keep; (b) summarize small neighbouring sections under their parent heading
   (needs the heading level; the parent's entry carries the sentences); (c) lower the minimum:
   more requests and sentences about very little text.

6. **Should Chinese text get the same sentence allowance per content as English?**
   Meaning: the allowances are in characters, and a Chinese character carries about twice the
   content of an English one.
   Consumer: readers of Chinese documents' summaries.
   Today: a Chinese section gets about half the sentences of an English section with the same
   content, and needs about twice the content to get any.
   Options: (a) keep; (b) token-sized allowances (G): about 1.9 times the sentences and the
   verify work for Chinese documents.

7. **May a large document's summary have gaps?**
   Meaning: whether one failed chunk among thousands fails the document.
   Consumer: the Source (a failed request) against the owners (an incomplete summary).
   Today: one refusal or one twice-invalid answer fails the whole summary and so the request.
   Options: (a) keep: at 5,000 to 20,000 requests the failure odds are 2 to 7 % from invalid
   answers alone and unknown from refusals; (b) the affected sections get no sentences and the
   content declares it: the request completes, the summary is honest about the gap.

## 9. What I did not verify

- No real manual was measured. Every shape is synthetic and uniform (or a fixed mix).
- No model was called. Every quality statement is from existing evidence or is a risk, not a
  result. The existing evidence covers 20 papers, sections of about 1k characters and one model.
- Who reads the summary and what they need from it (see question 1).
- The 2.4 s latency was applied to every request. It was measured on prompts of 1k to 2k
  tokens. Latency of 7k to 18k token requests, and of longer map answers (K, Q), is unknown, so
  the wall-clock columns are lower bounds for P1 to P3 and meaningless for today's large rows.
- The company model's context window, tokenizer, quota, prefix caching and refusal rate.
  Characters per token are the DEV model's.
- Output tokens were not modelled. Measured today they are 12 to 15 % of input; after A their
  share rises to roughly a fifth (estimated), and they bound latency.
- The summarized share of a file (0.89) is from one synthetic English file; a manual with many
  tables or code blocks has less summarized text, since those are excluded.
- The worker's limit of 16 requests in flight and the number of workers are not in the
  wall-clock columns; they are in the capacity figures only.
- Lever E's transfer time and memory are estimates; only the JSON parse was timed (once).
- The workflow engine's history size with 2,500 to 3,600 chunk Activities in one workflow was
  not checked against its limits.
- The size of the content with about 14,800 summary sentences (estimated 5 MB) was not checked
  against the content store's limits.
- Whether anything reruns a request that failed as retryable when the budget ran out.
- The F, I, O and Q designs are the simplest that let me count; the counts are not sensitive to
  their details, the quality is.
- The stored A7 plants and receipts were not opened; I assumed they are where #199's README
  says.
- Assumed, not checked: that #369 is fixed before any of this runs.

## Appendix: full tables from `model.py`

Columns as in section 3. Lever tables show today → with the lever alone and leave out rows
within 2 % of today. "Variant with Q" is A, C, F, G, I and Q together. Lever O is the last table.

### Today

| Language | Size | Shape | Sections | Chunks | Requests planned (with repairs) | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|---|---|---|
| en | 1 MB | tiny 300 | 2,966 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 1 MB | mixed 150/3650 | 741 | 148 | 386 (494) | 2.4M | 60k | 240 s | 2 |
| en | 1 MB | small 1.2k | 741 | 124 | 881 (1,001) | 2.2M | 67k | 215 s | 1 |
| en | 1 MB | moderate 5k | 178 | 178 | 372 (488) | 1.6M | 64k | 282 s | 2 |
| en | 1 MB | large 20k | 44 | 44 | 104 (162) | 1.6M | 32k | 86 s | 1 |
| en | 1 MB | large 100k | 8 | 8 | 32 (44) | 3.0M | 116k | 22 s | 1 |
| en | 1 MB | no headings | 1 | 1 | 18 (21) | 6.9M | 343k | 15 s | 1 |
| en | 5 MB | tiny 300 | 14,833 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 5 MB | mixed 150/3650 | 3,708 | 741 | 1,868 (2,403) | 37.9M | 301k | 20 min | 6 |
| en | 5 MB | small 1.2k | 3,708 | 618 | 4,342 (4,937) | 32.9M | 335k | 17 min | 5 |
| en | 5 MB | moderate 5k | 890 | 890 | 1,796 (2,367) | 15.0M | 322k | 23 min | 7 |
| en | 5 MB | large 20k | 222 | 222 | 460 (746) | 7.1M | 160k | 404 s | 2 |
| en | 5 MB | large 100k | 44 | 44 | 104 (162) | 7.6M | 116k | 86 s | 1 |
| en | 5 MB | no headings | 1 | 1 | 18 (21) | 34.4M | 1.7M | 15 s | 1 |
| en | 20 MB | tiny 300 | 59,333 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 20 MB | mixed 150/3650 | 14,833 | 2,966 | 7,431 (9,568) | 550.3M | 1.2M | 78 min | 21 |
| en | 20 MB | small 1.2k | 14,833 | 2,473 | 17,322 (19,697) | 464.3M | 1.3M | 69 min | 19 |
| en | 20 MB | moderate 5k | 3,560 | 3,560 | 7,136 (9,416) | 172.9M | 1.3M | 92 min | 25 |
| en | 20 MB | large 20k | 890 | 890 | 1,796 (2,937) | 34.1M | 643k | 27 min | 8 |
| en | 20 MB | large 100k | 178 | 178 | 372 (602) | 25.2M | 128k | 325 s | 2 |
| en | 20 MB | no headings | 1 | 1 | 18 (21) | 137.5M | 6.8M | 15 s | 1 |
| zh | 1 MB | tiny 300 | 988 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| zh | 1 MB | mixed 150/3650 | 247 | 48 | 136 (172) | 874k | 16k | 83 s | 1 |
| zh | 1 MB | small 1.2k | 247 | 42 | 305 (346) | 836k | 18k | 78 s | 1 |
| zh | 1 MB | moderate 5k | 59 | 59 | 134 (174) | 895k | 17k | 99 s | 1 |
| zh | 1 MB | large 20k | 14 | 14 | 44 (64) | 1.4M | 43k | 33 s | 1 |
| zh | 1 MB | large 100k | 2 | 2 | 20 (24) | 2.9M | 143k | 15 s | 1 |
| zh | 1 MB | no headings | 1 | 1 | 18 (21) | 4.3M | 213k | 15 s | 1 |
| zh | 5 MB | tiny 300 | 4,944 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| zh | 5 MB | mixed 150/3650 | 1,236 | 246 | 631 (810) | 6.7M | 79k | 394 s | 2 |
| zh | 5 MB | small 1.2k | 1,236 | 206 | 1,458 (1,658) | 6.3M | 89k | 352 s | 2 |
| zh | 5 MB | moderate 5k | 296 | 296 | 608 (799) | 4.5M | 85k | 464 s | 3 |
| zh | 5 MB | large 20k | 74 | 74 | 164 (261) | 4.5M | 43k | 140 s | 1 |
| zh | 5 MB | large 100k | 14 | 14 | 44 (64) | 6.9M | 215k | 33 s | 1 |
| zh | 5 MB | no headings | 1 | 1 | 18 (21) | 21.3M | 1.1M | 15 s | 1 |
| zh | 20 MB | tiny 300 | 19,777 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| zh | 20 MB | mixed 150/3650 | 4,944 | 988 | 2,486 (3,199) | 71.0M | 320k | 26 min | 7 |
| zh | 20 MB | small 1.2k | 4,944 | 824 | 5,784 (6,577) | 62.2M | 356k | 23 min | 7 |
| zh | 20 MB | moderate 5k | 1,186 | 1,186 | 2,388 (3,149) | 29.7M | 342k | 31 min | 9 |
| zh | 20 MB | large 20k | 296 | 296 | 608 (989) | 16.4M | 170k | 536 s | 3 |
| zh | 20 MB | large 100k | 59 | 59 | 134 (211) | 17.6M | 215k | 113 s | 1 |
| zh | 20 MB | no headings | 1 | 1 | 18 (21) | 85.1M | 4.2M | 15 s | 1 |

### Lever A alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | mixed 150/3650 | 386 → 386 | 2.4M → 1.2M | 60k → 60k | 240 s → 240 s |
| en | 1 MB | small 1.2k | 881 → 881 | 2.2M → 1.3M | 67k → 67k | 215 s → 215 s |
| en | 1 MB | moderate 5k | 372 → 372 | 1.6M → 1.3M | 64k → 64k | 282 s → 282 s |
| en | 5 MB | mixed 150/3650 | 1,868 → 1,868 | 37.9M → 5.8M | 301k → 301k | 20 min → 20 min |
| en | 5 MB | small 1.2k | 4,342 → 4,342 | 32.9M → 6.2M | 335k → 335k | 17 min → 17 min |
| en | 5 MB | moderate 5k | 1,796 → 1,796 | 15.0M → 6.3M | 322k → 322k | 23 min → 23 min |
| en | 5 MB | large 20k | 460 → 460 | 7.1M → 6.6M | 160k → 160k | 404 s → 404 s |
| en | 20 MB | mixed 150/3650 | 7,431 → 7,431 | 550.3M → 23.1M | 1.2M → 1.2M | 78 min → 78 min |
| en | 20 MB | small 1.2k | 17,322 → 17,322 | 464.3M → 24.7M | 1.3M → 1.3M | 69 min → 69 min |
| en | 20 MB | moderate 5k | 7,136 → 7,136 | 172.9M → 25.0M | 1.3M → 1.3M | 92 min → 92 min |
| en | 20 MB | large 20k | 1,796 → 1,796 | 34.1M → 25.4M | 643k → 643k | 27 min → 27 min |
| zh | 1 MB | mixed 150/3650 | 136 → 136 | 874k → 765k | 16k → 16k | 83 s → 83 s |
| zh | 1 MB | small 1.2k | 305 → 305 | 836k → 741k | 18k → 18k | 78 s → 78 s |
| zh | 5 MB | mixed 150/3650 | 631 → 631 | 6.7M → 3.3M | 79k → 79k | 394 s → 394 s |
| zh | 5 MB | small 1.2k | 1,458 → 1,458 | 6.3M → 3.5M | 89k → 89k | 352 s → 352 s |
| zh | 5 MB | moderate 5k | 608 → 608 | 4.5M → 3.7M | 85k → 85k | 464 s → 464 s |
| zh | 20 MB | mixed 150/3650 | 2,486 → 2,486 | 71.0M → 13.0M | 320k → 320k | 26 min → 26 min |
| zh | 20 MB | small 1.2k | 5,784 → 5,784 | 62.2M → 13.9M | 356k → 356k | 23 min → 23 min |
| zh | 20 MB | moderate 5k | 2,388 → 2,388 | 29.7M → 14.2M | 342k → 342k | 31 min → 31 min |
| zh | 20 MB | large 20k | 608 → 608 | 16.4M → 15.6M | 170k → 170k | 536 s → 536 s |

### Lever B alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | mixed 150/3650 | 386 → 312 | 2.4M → 2.4M | 60k → 60k | 240 s → 240 s |
| en | 1 MB | small 1.2k | 881 → 264 | 2.2M → 2.1M | 67k → 67k | 215 s → 215 s |
| en | 5 MB | mixed 150/3650 | 1,868 → 1,498 | 37.9M → 38.0M | 301k → 301k | 20 min → 20 min |
| en | 5 MB | small 1.2k | 4,342 → 1,252 | 32.9M → 32.2M | 335k → 335k | 17 min → 17 min |
| en | 20 MB | mixed 150/3650 | 7,431 → 5,948 | 550.3M → 550.9M | 1.2M → 1.2M | 78 min → 78 min |
| en | 20 MB | small 1.2k | 17,322 → 4,962 | 464.3M → 461.2M | 1.3M → 1.3M | 69 min → 69 min |
| zh | 1 MB | mixed 150/3650 | 136 → 112 | 874k → 888k | 16k → 16k | 83 s → 83 s |
| zh | 1 MB | small 1.2k | 305 → 100 | 836k → 743k | 18k → 18k | 78 s → 78 s |
| zh | 5 MB | mixed 150/3650 | 631 → 508 | 6.7M → 6.8M | 79k → 79k | 394 s → 394 s |
| zh | 5 MB | small 1.2k | 1,458 → 428 | 6.3M → 5.9M | 89k → 89k | 352 s → 352 s |
| zh | 20 MB | mixed 150/3650 | 2,486 → 1,992 | 71.0M → 71.3M | 320k → 320k | 26 min → 26 min |
| zh | 20 MB | small 1.2k | 5,784 → 1,664 | 62.2M → 60.4M | 356k → 356k | 23 min → 23 min |

### Lever C alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | mixed 150/3650 | 386 → 390 | 2.4M → 2.4M | 60k → 18k | 240 s → 242 s |
| en | 1 MB | small 1.2k | 881 → 885 | 2.2M → 2.3M | 67k → 18k | 215 s → 217 s |
| en | 1 MB | moderate 5k | 372 → 376 | 1.6M → 1.6M | 64k → 18k | 282 s → 284 s |
| en | 1 MB | large 20k | 104 → 106 | 1.6M → 1.6M | 32k → 23k | 86 s → 89 s |
| en | 5 MB | mixed 150/3650 | 1,868 → 1,885 | 37.9M → 37.9M | 301k → 47k | 20 min → 20 min |
| en | 5 MB | small 1.2k | 4,342 → 4,361 | 32.9M → 32.9M | 335k → 47k | 17 min → 17 min |
| en | 5 MB | moderate 5k | 1,796 → 1,814 | 15.0M → 15.0M | 322k → 18k | 23 min → 23 min |
| en | 5 MB | large 20k | 460 → 469 | 7.1M → 7.1M | 160k → 23k | 404 s → 406 s |
| en | 5 MB | large 100k | 104 → 106 | 7.6M → 7.6M | 116k → 116k | 86 s → 89 s |
| en | 20 MB | mixed 150/3650 | 7,431 → 7,502 | 550.3M → 550.4M | 1.2M → 182k | 78 min → 78 min |
| en | 20 MB | small 1.2k | 17,322 → 17,401 | 464.3M → 464.3M | 1.3M → 181k | 69 min → 69 min |
| en | 20 MB | moderate 5k | 7,136 → 7,212 | 172.9M → 173.0M | 1.3M → 44k | 92 min → 92 min |
| en | 20 MB | large 20k | 1,796 → 1,834 | 34.1M → 34.1M | 643k → 23k | 27 min → 27 min |
| en | 20 MB | large 100k | 372 → 380 | 25.2M → 25.2M | 128k → 116k | 325 s → 328 s |
| zh | 1 MB | mixed 150/3650 | 136 → 138 | 874k → 876k | 16k → 15k | 83 s → 85 s |
| zh | 1 MB | small 1.2k | 305 → 307 | 836k → 838k | 18k → 15k | 78 s → 80 s |
| zh | 1 MB | moderate 5k | 134 → 136 | 895k → 896k | 17k → 15k | 99 s → 101 s |
| zh | 5 MB | mixed 150/3650 | 631 → 637 | 6.7M → 6.7M | 79k → 20k | 394 s → 396 s |
| zh | 5 MB | small 1.2k | 1,458 → 1,465 | 6.3M → 6.3M | 89k → 20k | 352 s → 355 s |
| zh | 5 MB | moderate 5k | 608 → 614 | 4.5M → 4.5M | 85k → 15k | 464 s → 466 s |
| zh | 20 MB | mixed 150/3650 | 2,486 → 2,511 | 71.0M → 71.0M | 320k → 66k | 26 min → 26 min |
| zh | 20 MB | small 1.2k | 5,784 → 5,811 | 62.2M → 62.2M | 356k → 65k | 23 min → 23 min |
| zh | 20 MB | moderate 5k | 2,388 → 2,414 | 29.7M → 29.8M | 342k → 18k | 31 min → 31 min |
| zh | 20 MB | large 20k | 608 → 620 | 16.4M → 16.4M | 170k → 43k | 536 s → 538 s |
| zh | 20 MB | large 100k | 134 → 137 | 17.6M → 17.6M | 215k → 215k | 113 s → 115 s |

### Lever F alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | large 20k | 104 → 280 | 1.6M → 1.4M | 32k → 32k | 86 s → 198 s |
| en | 1 MB | large 100k | 32 → 192 | 3.0M → 2.7M | 116k → 116k | 22 s → 70 s |
| en | 1 MB | no headings | 18 → 139 | 6.9M → 6.2M | 343k → 343k | 15 s → 75 s |
| en | 5 MB | large 20k | 460 → 1,348 | 7.1M → 7.0M | 160k → 160k | 404 s → 16 min |
| en | 5 MB | large 100k | 104 → 984 | 7.6M → 6.4M | 116k → 116k | 86 s → 351 s |
| en | 5 MB | no headings | 18 → 588 | 34.4M → 30.8M | 1.7M → 1.7M | 15 s → 342 s |
| en | 20 MB | large 20k | 1,796 → 5,356 | 34.1M → 47.3M | 643k → 643k | 27 min → 64 min |
| en | 20 MB | large 100k | 372 → 3,932 | 25.2M → 23.5M | 128k → 128k | 325 s → 23 min |
| en | 20 MB | no headings | 18 → 2,275 | 137.5M → 122.9M | 6.8M → 6.8M | 15 s → 22 min |
| zh | 1 MB | large 20k | 44 → 100 | 1.4M → 1.3M | 43k → 43k | 33 s → 68 s |
| zh | 1 MB | large 100k | 20 → 60 | 2.9M → 2.8M | 143k → 143k | 15 s → 23 s |
| zh | 1 MB | no headings | 18 → 63 | 4.3M → 3.9M | 213k → 212k | 15 s → 31 s |
| zh | 5 MB | large 20k | 164 → 460 | 4.5M → 3.8M | 43k → 43k | 140 s → 327 s |
| zh | 5 MB | large 100k | 44 → 324 | 6.9M → 6.0M | 215k → 215k | 33 s → 117 s |
| zh | 5 MB | no headings | 18 → 213 | 21.3M → 19.1M | 1.1M → 1.1M | 15 s → 119 s |
| zh | 20 MB | large 20k | 608 → 1,792 | 16.4M → 15.3M | 170k → 170k | 536 s → 21 min |
| zh | 20 MB | large 100k | 134 → 1,314 | 17.6M → 14.3M | 215k → 215k | 113 s → 468 s |
| zh | 20 MB | no headings | 18 → 775 | 85.1M → 76.0M | 4.2M → 4.2M | 15 s → 453 s |

### Lever G alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| zh | 1 MB | tiny 300 | 0 → 1,075 | 0 → 2.1M | 0 → 71k | 0 s → 151 s |
| zh | 1 MB | mixed 150/3650 | 136 → 160 | 874k → 1.0M | 16k → 26k | 83 s → 124 s |
| zh | 1 MB | small 1.2k | 305 → 346 | 836k → 1.1M | 18k → 36k | 78 s → 146 s |
| zh | 1 MB | moderate 5k | 134 → 134 | 895k → 1.0M | 17k → 30k | 99 s → 110 s |
| zh | 5 MB | tiny 300 | 0 → 5,314 | 0 → 27.3M | 0 → 356k | 0 s → 12 min |
| zh | 5 MB | mixed 150/3650 | 631 → 754 | 6.7M → 9.0M | 79k → 133k | 394 s → 10 min |
| zh | 5 MB | small 1.2k | 1,458 → 1,664 | 6.3M → 9.8M | 89k → 178k | 352 s → 12 min |
| zh | 5 MB | moderate 5k | 608 → 608 | 4.5M → 5.2M | 85k → 149k | 464 s → 520 s |
| zh | 20 MB | tiny 300 | 0 → 21,206 | 0 → 373.4M | 0 → 1.4M | 0 s → 48 min |
| zh | 20 MB | mixed 150/3650 | 2,486 → 2,980 | 71.0M → 102.4M | 320k → 534k | 26 min → 40 min |
| zh | 20 MB | small 1.2k | 5,784 → 6,608 | 62.2M → 113.2M | 356k → 713k | 23 min → 46 min |
| zh | 20 MB | moderate 5k | 2,388 → 2,388 | 29.7M → 32.6M | 342k → 598k | 31 min → 34 min |

### Lever I alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | mixed 150/3650 | 386 → 386 | 2.4M → 2.3M | 60k → 60k | 240 s → 240 s |
| en | 1 MB | moderate 5k | 372 → 372 | 1.6M → 1.5M | 64k → 64k | 282 s → 282 s |
| en | 1 MB | large 20k | 104 → 104 | 1.6M → 1.2M | 32k → 32k | 86 s → 86 s |
| en | 1 MB | large 100k | 32 → 32 | 3.0M → 1.0M | 116k → 39k | 22 s → 22 s |
| en | 1 MB | no headings | 18 → 18 | 6.9M → 1.1M | 343k → 343k | 15 s → 15 s |
| en | 5 MB | large 20k | 460 → 460 | 7.1M → 6.7M | 160k → 160k | 404 s → 404 s |
| en | 5 MB | large 100k | 104 → 104 | 7.6M → 5.7M | 116k → 39k | 86 s → 86 s |
| en | 5 MB | no headings | 18 → 18 | 34.4M → 5.6M | 1.7M → 1.7M | 15 s → 15 s |
| en | 20 MB | large 100k | 372 → 372 | 25.2M → 23.3M | 128k → 128k | 325 s → 325 s |
| en | 20 MB | no headings | 18 → 18 | 137.5M → 22.5M | 6.8M → 6.8M | 15 s → 15 s |
| zh | 1 MB | mixed 150/3650 | 136 → 136 | 874k → 746k | 16k → 16k | 83 s → 83 s |
| zh | 1 MB | small 1.2k | 305 → 305 | 836k → 796k | 18k → 18k | 78 s → 78 s |
| zh | 1 MB | moderate 5k | 134 → 134 | 895k → 718k | 17k → 17k | 99 s → 99 s |
| zh | 1 MB | large 20k | 44 → 44 | 1.4M → 712k | 43k → 15k | 33 s → 33 s |
| zh | 1 MB | large 100k | 20 → 20 | 2.9M → 489k | 143k → 73k | 15 s → 15 s |
| zh | 1 MB | no headings | 18 → 18 | 4.3M → 712k | 213k → 213k | 15 s → 15 s |
| zh | 5 MB | moderate 5k | 608 → 608 | 4.5M → 4.3M | 85k → 85k | 464 s → 464 s |
| zh | 5 MB | large 20k | 164 → 164 | 4.5M → 3.8M | 43k → 43k | 140 s → 140 s |
| zh | 5 MB | large 100k | 44 → 44 | 6.9M → 3.3M | 215k → 73k | 33 s → 33 s |
| zh | 5 MB | no headings | 18 → 18 | 21.3M → 3.5M | 1.1M → 1.1M | 15 s → 15 s |
| zh | 20 MB | large 20k | 608 → 608 | 16.4M → 15.7M | 170k → 170k | 536 s → 536 s |
| zh | 20 MB | large 100k | 134 → 134 | 17.6M → 14.0M | 215k → 73k | 113 s → 113 s |
| zh | 20 MB | no headings | 18 → 18 | 85.1M → 13.9M | 4.2M → 4.2M | 15 s → 15 s |

### Lever Q alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | mixed 150/3650 | 386 → 312 | 2.4M → 2.1M | 60k → 60k | 240 s → 379 s |
| en | 1 MB | small 1.2k | 881 → 264 | 2.2M → 1.8M | 67k → 67k | 215 s → 339 s |
| en | 1 MB | moderate 5k | 372 → 372 | 1.6M → 1.4M | 64k → 64k | 282 s → 446 s |
| en | 1 MB | large 20k | 104 → 104 | 1.6M → 1.3M | 32k → 32k | 86 s → 133 s |
| en | 1 MB | large 100k | 32 → 32 | 3.0M → 2.7M | 116k → 116k | 22 s → 31 s |
| en | 1 MB | no headings | 18 → 18 | 6.9M → 6.5M | 343k → 343k | 15 s → 19 s |
| en | 5 MB | mixed 150/3650 | 1,868 → 1,498 | 37.9M → 36.6M | 301k → 301k | 20 min → 31 min |
| en | 5 MB | small 1.2k | 4,342 → 1,252 | 32.9M → 30.8M | 335k → 335k | 17 min → 28 min |
| en | 5 MB | moderate 5k | 1,796 → 1,796 | 15.0M → 13.7M | 322k → 322k | 23 min → 37 min |
| en | 5 MB | large 20k | 460 → 460 | 7.1M → 5.6M | 160k → 160k | 404 s → 11 min |
| en | 5 MB | large 100k | 104 → 104 | 7.6M → 6.0M | 116k → 116k | 86 s → 133 s |
| en | 5 MB | no headings | 18 → 18 | 34.4M → 32.7M | 1.7M → 1.7M | 15 s → 19 s |
| en | 20 MB | mixed 150/3650 | 7,431 → 5,948 | 550.3M → 545.1M | 1.2M → 1.2M | 78 min → 124 min |
| en | 20 MB | small 1.2k | 17,322 → 4,962 | 464.3M → 455.7M | 1.3M → 1.3M | 69 min → 110 min |
| en | 20 MB | moderate 5k | 7,136 → 7,136 | 172.9M → 167.6M | 1.3M → 1.3M | 92 min → 146 min |
| en | 20 MB | large 20k | 1,796 → 1,796 | 34.1M → 28.0M | 643k → 643k | 27 min → 42 min |
| en | 20 MB | large 100k | 372 → 372 | 25.2M → 18.5M | 128k → 128k | 325 s → 516 s |
| en | 20 MB | no headings | 18 → 18 | 137.5M → 130.6M | 6.8M → 6.8M | 15 s → 19 s |
| zh | 1 MB | mixed 150/3650 | 136 → 112 | 874k → 718k | 16k → 16k | 83 s → 128 s |
| zh | 1 MB | small 1.2k | 305 → 100 | 836k → 574k | 18k → 18k | 78 s → 119 s |
| zh | 1 MB | moderate 5k | 134 → 134 | 895k → 731k | 17k → 17k | 99 s → 153 s |
| zh | 1 MB | large 20k | 44 → 44 | 1.4M → 1.3M | 43k → 43k | 33 s → 48 s |
| zh | 1 MB | large 100k | 20 → 20 | 2.9M → 2.7M | 143k → 143k | 15 s → 19 s |
| zh | 1 MB | no headings | 18 → 18 | 4.3M → 4.1M | 213k → 212k | 15 s → 19 s |
| zh | 5 MB | mixed 150/3650 | 631 → 508 | 6.7M → 5.9M | 79k → 79k | 394 s → 10 min |
| zh | 5 MB | small 1.2k | 1,458 → 428 | 6.3M → 5.0M | 89k → 89k | 352 s → 559 s |
| zh | 5 MB | moderate 5k | 608 → 608 | 4.5M → 3.7M | 85k → 85k | 464 s → 12 min |
| zh | 5 MB | large 20k | 164 → 164 | 4.5M → 3.5M | 43k → 43k | 140 s → 219 s |
| zh | 5 MB | large 100k | 44 → 44 | 6.9M → 6.0M | 215k → 215k | 33 s → 48 s |
| zh | 5 MB | no headings | 18 → 18 | 21.3M → 20.2M | 1.1M → 1.1M | 15 s → 19 s |
| zh | 20 MB | mixed 150/3650 | 2,486 → 1,992 | 71.0M → 67.8M | 320k → 320k | 26 min → 41 min |
| zh | 20 MB | small 1.2k | 5,784 → 1,664 | 62.2M → 57.0M | 356k → 356k | 23 min → 37 min |
| zh | 20 MB | moderate 5k | 2,388 → 2,388 | 29.7M → 26.5M | 342k → 342k | 31 min → 49 min |
| zh | 20 MB | large 20k | 608 → 608 | 16.4M → 12.7M | 170k → 170k | 536 s → 14 min |
| zh | 20 MB | large 100k | 134 → 134 | 17.6M → 13.5M | 215k → 215k | 113 s → 176 s |
| zh | 20 MB | no headings | 18 → 18 | 85.1M → 80.9M | 4.2M → 4.2M | 15 s → 19 s |

### Lever K alone (rows within 2 % of today are left out)

| Language | Size | Shape | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 |
|---|---|---|---|---|---|---|
| en | 1 MB | mixed 150/3650 | 386 → 275 | 2.4M → 1.4M | 60k → 60k | 240 s → 87 s |
| en | 1 MB | small 1.2k | 881 → 795 | 2.2M → 1.5M | 67k → 67k | 215 s → 89 s |
| en | 1 MB | moderate 5k | 372 → 239 | 1.6M → 1.3M | 64k → 64k | 282 s → 101 s |
| en | 5 MB | mixed 150/3650 | 1,868 → 1,313 | 37.9M → 13.5M | 301k → 301k | 20 min → 404 s |
| en | 5 MB | small 1.2k | 4,342 → 3,910 | 32.9M → 13.9M | 335k → 335k | 17 min → 412 s |
| en | 5 MB | moderate 5k | 1,796 → 1,129 | 15.0M → 8.1M | 322k → 322k | 23 min → 472 s |
| en | 20 MB | mixed 150/3650 | 7,431 → 5,207 | 550.3M → 153.4M | 1.2M → 1.2M | 78 min → 26 min |
| en | 20 MB | small 1.2k | 17,322 → 15,591 | 464.3M → 155.3M | 1.3M → 1.3M | 69 min → 27 min |
| en | 20 MB | moderate 5k | 7,136 → 4,466 | 172.9M → 60.2M | 1.3M → 1.3M | 92 min → 31 min |
| zh | 1 MB | mixed 150/3650 | 136 → 100 | 874k → 761k | 16k → 21k | 83 s → 33 s |
| zh | 1 MB | small 1.2k | 305 → 276 | 836k → 746k | 18k → 21k | 78 s → 36 s |
| zh | 1 MB | moderate 5k | 134 → 90 | 895k → 851k | 17k → 17k | 99 s → 39 s |
| zh | 5 MB | mixed 150/3650 | 631 → 447 | 6.7M → 4.0M | 79k → 79k | 394 s → 140 s |
| zh | 5 MB | small 1.2k | 1,458 → 1,314 | 6.3M → 4.2M | 89k → 89k | 352 s → 142 s |
| zh | 5 MB | moderate 5k | 608 → 386 | 4.5M → 3.7M | 85k → 85k | 464 s → 162 s |
| zh | 20 MB | mixed 150/3650 | 2,486 → 1,745 | 71.0M → 26.8M | 320k → 320k | 26 min → 534 s |
| zh | 20 MB | small 1.2k | 5,784 → 5,208 | 62.2M → 27.9M | 356k → 356k | 23 min → 546 s |
| zh | 20 MB | moderate 5k | 2,388 → 1,499 | 29.7M → 17.3M | 342k → 342k | 31 min → 10 min |

### Package P1 (ACFI)

| Language | Size | Shape | Sections | Chunks | Requests planned (with repairs) | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|---|---|---|
| en | 1 MB | tiny 300 | 2,966 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 1 MB | mixed 150/3650 | 741 | 148 | 390 (498) | 1.2M | 18k | 242 s | 2 |
| en | 1 MB | small 1.2k | 741 | 124 | 885 (1,005) | 1.2M | 18k | 217 s | 1 |
| en | 1 MB | moderate 5k | 178 | 178 | 376 (492) | 1.3M | 18k | 284 s | 2 |
| en | 1 MB | large 20k | 44 | 132 | 282 (340) | 1.0M | 18k | 200 s | 1 |
| en | 1 MB | large 100k | 8 | 104 | 192 (194) | 782k | 6,299 | 70 s | 1 |
| en | 1 MB | no headings | 1 | 112 | 139 (141) | 457k | 18k | 75 s | 1 |
| en | 5 MB | tiny 300 | 14,833 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 5 MB | mixed 150/3650 | 3,708 | 741 | 1,885 (2,420) | 5.8M | 18k | 20 min | 6 |
| en | 5 MB | small 1.2k | 3,708 | 618 | 4,361 (4,956) | 6.2M | 18k | 17 min | 5 |
| en | 5 MB | moderate 5k | 890 | 890 | 1,814 (2,385) | 6.2M | 18k | 23 min | 7 |
| en | 5 MB | large 20k | 222 | 666 | 1,357 (1,643) | 5.2M | 18k | 16 min | 5 |
| en | 5 MB | large 100k | 44 | 572 | 986 (988) | 4.4M | 18k | 353 s | 2 |
| en | 5 MB | no headings | 1 | 557 | 588 (590) | 2.0M | 18k | 342 s | 2 |
| en | 20 MB | tiny 300 | 59,333 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 20 MB | mixed 150/3650 | 14,833 | 2,966 | 7,502 (9,639) | 23.1M | 18k | 78 min | 21 |
| en | 20 MB | small 1.2k | 14,833 | 2,473 | 17,401 (19,776) | 24.8M | 18k | 69 min | 19 |
| en | 20 MB | moderate 5k | 3,560 | 3,560 | 7,212 (9,492) | 25.0M | 18k | 92 min | 25 |
| en | 20 MB | large 20k | 890 | 2,670 | 5,394 (6,535) | 20.9M | 18k | 64 min | 18 |
| en | 20 MB | large 100k | 178 | 2,314 | 3,940 (3,942) | 18.0M | 18k | 23 min | 7 |
| en | 20 MB | no headings | 1 | 2,225 | 2,275 (2,277) | 7.9M | 18k | 22 min | 6 |
| zh | 1 MB | tiny 300 | 988 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| zh | 1 MB | mixed 150/3650 | 247 | 48 | 138 (174) | 639k | 15k | 85 s | 1 |
| zh | 1 MB | small 1.2k | 247 | 42 | 307 (348) | 703k | 15k | 80 s | 1 |
| zh | 1 MB | moderate 5k | 59 | 59 | 136 (176) | 704k | 15k | 101 s | 1 |
| zh | 1 MB | large 20k | 14 | 42 | 100 (120) | 571k | 8,241 | 68 s | 1 |
| zh | 1 MB | large 100k | 2 | 26 | 60 (62) | 360k | 12k | 23 s | 1 |
| zh | 1 MB | no headings | 1 | 38 | 63 (65) | 343k | 12k | 31 s | 1 |
| zh | 5 MB | tiny 300 | 4,944 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| zh | 5 MB | mixed 150/3650 | 1,236 | 246 | 637 (816) | 3.2M | 15k | 396 s | 2 |
| zh | 5 MB | small 1.2k | 1,236 | 206 | 1,465 (1,665) | 3.5M | 15k | 355 s | 2 |
| zh | 5 MB | moderate 5k | 296 | 296 | 614 (805) | 3.5M | 15k | 466 s | 3 |
| zh | 5 MB | large 20k | 74 | 222 | 463 (560) | 3.0M | 15k | 329 s | 2 |
| zh | 5 MB | large 100k | 14 | 182 | 324 (326) | 2.5M | 12k | 117 s | 1 |
| zh | 5 MB | no headings | 1 | 186 | 213 (215) | 1.3M | 14k | 119 s | 1 |
| zh | 20 MB | tiny 300 | 19,777 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| zh | 20 MB | mixed 150/3650 | 4,944 | 988 | 2,511 (3,224) | 12.9M | 15k | 26 min | 7 |
| zh | 20 MB | small 1.2k | 4,944 | 824 | 5,811 (6,604) | 13.8M | 15k | 23 min | 7 |
| zh | 20 MB | moderate 5k | 1,186 | 1,186 | 2,414 (3,175) | 14.0M | 15k | 31 min | 9 |
| zh | 20 MB | large 20k | 296 | 888 | 1,804 (2,185) | 12.1M | 15k | 21 min | 6 |
| zh | 20 MB | large 100k | 59 | 767 | 1,317 (1,319) | 10.5M | 15k | 470 s | 3 |
| zh | 20 MB | no headings | 1 | 742 | 775 (777) | 4.8M | 14k | 453 s | 2 |

### Package P2 (ABCFGI)

| Language | Size | Shape | Sections | Chunks | Requests planned (with repairs) | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|---|---|---|
| en | 1 MB | tiny 300 | 2,966 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 1 MB | mixed 150/3650 | 741 | 148 | 316 (424) | 1.2M | 18k | 242 s | 2 |
| en | 1 MB | small 1.2k | 741 | 124 | 268 (388) | 1.1M | 18k | 217 s | 1 |
| en | 1 MB | moderate 5k | 178 | 178 | 376 (492) | 1.3M | 18k | 284 s | 2 |
| en | 1 MB | large 20k | 44 | 132 | 282 (340) | 1.0M | 18k | 200 s | 1 |
| en | 1 MB | large 100k | 8 | 104 | 192 (194) | 782k | 6,299 | 70 s | 1 |
| en | 1 MB | no headings | 1 | 112 | 139 (141) | 457k | 18k | 75 s | 1 |
| en | 5 MB | tiny 300 | 14,833 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 5 MB | mixed 150/3650 | 3,708 | 741 | 1,515 (2,050) | 5.9M | 18k | 20 min | 6 |
| en | 5 MB | small 1.2k | 3,708 | 618 | 1,271 (1,866) | 5.4M | 18k | 17 min | 5 |
| en | 5 MB | moderate 5k | 890 | 890 | 1,814 (2,385) | 6.2M | 18k | 23 min | 7 |
| en | 5 MB | large 20k | 222 | 666 | 1,357 (1,643) | 5.2M | 18k | 16 min | 5 |
| en | 5 MB | large 100k | 44 | 572 | 986 (988) | 4.4M | 18k | 353 s | 2 |
| en | 5 MB | no headings | 1 | 557 | 588 (590) | 2.0M | 18k | 342 s | 2 |
| en | 20 MB | tiny 300 | 59,333 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 20 MB | mixed 150/3650 | 14,833 | 2,966 | 6,019 (8,156) | 23.6M | 18k | 78 min | 21 |
| en | 20 MB | small 1.2k | 14,833 | 2,473 | 5,041 (7,416) | 21.7M | 18k | 69 min | 19 |
| en | 20 MB | moderate 5k | 3,560 | 3,560 | 7,212 (9,492) | 25.0M | 18k | 92 min | 25 |
| en | 20 MB | large 20k | 890 | 2,670 | 5,394 (6,535) | 20.9M | 18k | 64 min | 18 |
| en | 20 MB | large 100k | 178 | 2,314 | 3,940 (3,942) | 18.0M | 18k | 23 min | 7 |
| en | 20 MB | no headings | 1 | 2,225 | 2,275 (2,277) | 7.9M | 18k | 22 min | 6 |
| zh | 1 MB | tiny 300 | 988 | 71 | 163 (323) | 906k | 15k | 154 s | 1 |
| zh | 1 MB | mixed 150/3650 | 247 | 72 | 162 (221) | 775k | 15k | 126 s | 1 |
| zh | 1 MB | small 1.2k | 247 | 83 | 185 (266) | 756k | 15k | 149 s | 1 |
| zh | 1 MB | moderate 5k | 59 | 118 | 255 (323) | 806k | 15k | 187 s | 1 |
| zh | 1 MB | large 20k | 14 | 70 | 156 (176) | 566k | 8,241 | 102 s | 1 |
| zh | 1 MB | large 100k | 2 | 48 | 82 (84) | 292k | 6,556 | 37 s | 1 |
| zh | 1 MB | no headings | 1 | 69 | 94 (96) | 320k | 9,979 | 49 s | 1 |
| zh | 5 MB | tiny 300 | 4,944 | 354 | 751 (1,544) | 4.5M | 15k | 12 min | 4 |
| zh | 5 MB | mixed 150/3650 | 1,236 | 369 | 764 (1,061) | 3.9M | 15k | 10 min | 3 |
| zh | 5 MB | small 1.2k | 1,236 | 412 | 853 (1,250) | 3.7M | 15k | 12 min | 4 |
| zh | 5 MB | moderate 5k | 296 | 592 | 1,211 (1,544) | 4.0M | 15k | 15 min | 4 |
| zh | 5 MB | large 20k | 74 | 370 | 759 (856) | 3.0M | 15k | 509 s | 3 |
| zh | 5 MB | large 100k | 14 | 336 | 478 (480) | 2.0M | 8,241 | 209 s | 1 |
| zh | 5 MB | no headings | 1 | 345 | 374 (376) | 1.3M | 14k | 215 s | 1 |
| zh | 20 MB | tiny 300 | 19,777 | 1,413 | 2,946 (6,112) | 18.0M | 15k | 48 min | 13 |
| zh | 20 MB | mixed 150/3650 | 4,944 | 1,482 | 3,020 (4,207) | 15.8M | 15k | 40 min | 11 |
| zh | 20 MB | small 1.2k | 4,944 | 1,648 | 3,365 (4,949) | 14.9M | 15k | 46 min | 13 |
| zh | 20 MB | moderate 5k | 1,186 | 2,372 | 4,805 (6,135) | 16.2M | 15k | 60 min | 17 |
| zh | 20 MB | large 20k | 296 | 1,480 | 2,988 (3,369) | 12.1M | 15k | 33 min | 9 |
| zh | 20 MB | large 100k | 59 | 1,416 | 1,966 (1,968) | 8.7M | 15k | 14 min | 4 |
| zh | 20 MB | no headings | 1 | 1,378 | 1,417 (1,419) | 5.1M | 14k | 14 min | 4 |

### Variant with Q (A, C, F, G, I, Q)

| Language | Size | Shape | Sections | Chunks | Requests planned (with repairs) | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|---|---|---|
| en | 1 MB | tiny 300 | 2,966 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 1 MB | mixed 150/3650 | 741 | 148 | 316 (424) | 902k | 18k | 382 s | 2 |
| en | 1 MB | small 1.2k | 741 | 124 | 268 (388) | 817k | 18k | 342 s | 2 |
| en | 1 MB | moderate 5k | 178 | 178 | 376 (492) | 989k | 18k | 449 s | 2 |
| en | 1 MB | large 20k | 44 | 132 | 282 (340) | 729k | 18k | 314 s | 2 |
| en | 1 MB | large 100k | 8 | 104 | 192 (194) | 782k | 6,299 | 70 s | 1 |
| en | 1 MB | no headings | 1 | 112 | 139 (141) | 457k | 18k | 75 s | 1 |
| en | 5 MB | tiny 300 | 14,833 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 5 MB | mixed 150/3650 | 3,708 | 741 | 1,515 (2,050) | 4.5M | 18k | 31 min | 9 |
| en | 5 MB | small 1.2k | 3,708 | 618 | 1,271 (1,866) | 4.0M | 18k | 28 min | 8 |
| en | 5 MB | moderate 5k | 890 | 890 | 1,814 (2,385) | 4.9M | 18k | 37 min | 10 |
| en | 5 MB | large 20k | 222 | 666 | 1,357 (1,643) | 3.7M | 18k | 26 min | 7 |
| en | 5 MB | large 100k | 44 | 572 | 986 (988) | 4.4M | 18k | 353 s | 2 |
| en | 5 MB | no headings | 1 | 557 | 588 (590) | 2.0M | 18k | 342 s | 2 |
| en | 20 MB | tiny 300 | 59,333 | 0 | 0 (0) | 0 | 0 | 0 s | 0 |
| en | 20 MB | mixed 150/3650 | 14,833 | 2,966 | 6,019 (8,156) | 17.9M | 18k | 124 min | 34 |
| en | 20 MB | small 1.2k | 14,833 | 2,473 | 5,041 (7,416) | 16.2M | 18k | 110 min | 30 |
| en | 20 MB | moderate 5k | 3,560 | 3,560 | 7,212 (9,492) | 19.7M | 18k | 146 min | 40 |
| en | 20 MB | large 20k | 890 | 2,670 | 5,394 (6,535) | 14.8M | 18k | 103 min | 28 |
| en | 20 MB | large 100k | 178 | 2,314 | 3,940 (3,942) | 18.0M | 18k | 23 min | 7 |
| en | 20 MB | no headings | 1 | 2,225 | 2,275 (2,277) | 7.9M | 18k | 22 min | 6 |
| zh | 1 MB | tiny 300 | 988 | 71 | 163 (323) | 867k | 15k | 240 s | 2 |
| zh | 1 MB | mixed 150/3650 | 247 | 72 | 162 (221) | 637k | 15k | 195 s | 1 |
| zh | 1 MB | small 1.2k | 247 | 83 | 185 (266) | 639k | 15k | 232 s | 1 |
| zh | 1 MB | moderate 5k | 59 | 118 | 255 (323) | 677k | 15k | 294 s | 2 |
| zh | 1 MB | large 20k | 14 | 70 | 156 (176) | 386k | 8,241 | 159 s | 1 |
| zh | 1 MB | large 100k | 2 | 48 | 82 (84) | 292k | 6,556 | 37 s | 1 |
| zh | 1 MB | no headings | 1 | 69 | 94 (96) | 320k | 9,979 | 49 s | 1 |
| zh | 5 MB | tiny 300 | 4,944 | 354 | 751 (1,544) | 4.3M | 15k | 19 min | 6 |
| zh | 5 MB | mixed 150/3650 | 1,236 | 369 | 764 (1,061) | 3.2M | 15k | 16 min | 5 |
| zh | 5 MB | small 1.2k | 1,236 | 412 | 853 (1,250) | 3.1M | 15k | 19 min | 5 |
| zh | 5 MB | moderate 5k | 296 | 592 | 1,211 (1,544) | 3.4M | 15k | 24 min | 7 |
| zh | 5 MB | large 20k | 74 | 370 | 759 (856) | 2.1M | 15k | 13 min | 4 |
| zh | 5 MB | large 100k | 14 | 336 | 478 (480) | 2.0M | 8,241 | 209 s | 1 |
| zh | 5 MB | no headings | 1 | 345 | 374 (376) | 1.3M | 14k | 215 s | 1 |
| zh | 20 MB | tiny 300 | 19,777 | 1,413 | 2,946 (6,112) | 17.2M | 15k | 77 min | 21 |
| zh | 20 MB | mixed 150/3650 | 4,944 | 1,482 | 3,020 (4,207) | 12.9M | 15k | 64 min | 18 |
| zh | 20 MB | small 1.2k | 4,944 | 1,648 | 3,365 (4,949) | 12.6M | 15k | 74 min | 20 |
| zh | 20 MB | moderate 5k | 1,186 | 2,372 | 4,805 (6,135) | 13.6M | 15k | 95 min | 26 |
| zh | 20 MB | large 20k | 296 | 1,480 | 2,988 (3,369) | 8.3M | 15k | 53 min | 15 |
| zh | 20 MB | large 100k | 59 | 1,416 | 1,966 (1,968) | 8.7M | 15k | 14 min | 4 |
| zh | 20 MB | no headings | 1 | 1,378 | 1,417 (1,419) | 5.1M | 14k | 14 min | 4 |

### Lever O (overview only; any shape)

| Language | Size | Chunks of | Requests planned | Input tokens | Largest request (tokens) | Wall-clock at 4 | Concurrency to fit 900 s |
|---|---|---|---|---|---|---|---|
| en | 1 MB | 1x | 130 | 553k | 6,537 | 77 s | 1 |
| en | 1 MB | 3x | 54 | 700k | 19k | 31 s | 1 |
| en | 5 MB | 1x | 579 | 2.3M | 6,537 | 344 s | 2 |
| en | 5 MB | 3x | 204 | 2.2M | 19k | 122 s | 1 |
| en | 20 MB | 1x | 2,266 | 8.9M | 6,538 | 22 min | 7 |
| en | 20 MB | 3x | 766 | 7.8M | 19k | 455 s | 3 |
| zh | 1 MB | 1x | 85 | 394k | 6,757 | 49 s | 1 |
| zh | 1 MB | 3x | 39 | 556k | 19k | 22 s | 1 |
| zh | 5 MB | 1x | 365 | 1.5M | 6,759 | 217 s | 1 |
| zh | 5 MB | 3x | 133 | 1.5M | 19k | 79 s | 1 |
| zh | 20 MB | 1x | 1,408 | 5.7M | 6,760 | 14 min | 4 |
| zh | 20 MB | 3x | 481 | 5.0M | 19k | 286 s | 2 |
