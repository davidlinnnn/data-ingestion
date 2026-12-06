# #401 round 2 plan: a guide request and a subject-only opening, on the DEV model

Written before any round-2 DEV model call. Samples, rules, bars and the meaning of "improves" are
fixed here and do not change after a result. The plan is committed with the harness
([run.py](run.py)) and the estimate ([estimate.json](estimate.json)), and posted on the ticket.
Round 1 (a new reduce prompt alone, failed, US$2.1628) is kept in [round1/](round1/README.md).
Round 2 has its own ledger and its own cap of US$10.00.

## What is under test

The ticket body as rewritten on 2026-12-06, built in `document-summary@3` (method version stays 3):

- **Guide.** Before the last reduce, one `guide` request reads the same input as that reduce (the
  title and the statements, the condensed ones when the statements were condensed). It answers
  `kind`, a short phrase that it makes up freely, and 3 to 6 ordered `points`. Limits: the kind is
  at most 100 `size()` units, each point at most 150, and at most 6 points. The guide is kept in the
  processing record only. If it fails or its answer is invalid, the reduce runs without it, the
  summary does not fail, and the record says why. Condensing groups get no guide and keep #383's
  request word for word.
- **Reduce.** The guide is shown as tagged data, and it may steer only which points come and in
  what order, never the facts. A kind, purpose, audience or product is named only where the title
  or a statement names it. The opening says only what the document is about, its subject, with no
  list of contents.
- **Second opening.** If the first sentence is still dropped after repair, one more `opening`
  request asks for a subject-only sentence of the same statements. That sentence is checked like
  any other. If it is dropped too, or gets no answer, the overview starts with the next kept
  sentence and the record says so.
- **Unchanged.** Verify, repair, map and section reduce do not change (their pinned hashes are
  tested), and the opening gets no exemption from them.

## Arms

Every arm of a document reduces the same statements.

| Arm | What it is | Where it comes from |
|---|---|---|
| old | #383's reduce, no guide, no second opening | seen documents: the stored runs (#352, #375 items 4 and 5), no send; unseen documents: a replay here on the arm-B chunk results |
| A | the method as built, with the guide answered "not sent": a subject-only opening without a guide, plus the second opening | replay |
| B | the method as built: guide, subject-only opening, second opening | replay; unseen documents: the whole summary |

**Replay.** A replay runs the production `overview()` on stored chunk results, using each
section's fates. Requests sent before the guide (condensing, a split section's reduce, and their
checks) are answered from the reference run, matched by request digest. For the manual the
reference is #375 item 4's stored calls. For an unseen document it is that document's arm-B run.
The harness asserts that none of these requests was sent and that the condensed levels equal the
reference's. A dry run on the DEV fake already passes this assert for the manual and for every
unseen document.

**Failures in arm B.** If a guide or a second opening fails with an invalid answer
(`SCHEMA_INVALID`, `EMPTY_OUTPUT`, `MODEL_REFUSAL`), that is how the method behaves: the failure is
counted and listed. Any other failure stops the phase, and that document is not saved: the meter
refusing a request, a transport failure, or a guide that was never asked.

**Gate (done, no spend).** The meter ran, answering with the DEV fake ([evidence-gate.json](evidence-gate.json)),
on arm B for p10 and the manual, a forced arm B for p01, and the unseen flow for m05 and u11. The
`guide` and `opening` schemas pass through the meter. Every arm-B record has a guide. The forced
run sent a second opening. The manual's 34 condensing answers were served from #375's calls.

**Old arm on unseen documents.** The final reduce is #383's request. Whether to condense is sized
as built, so the old arm gets the same statements as A and B.

## Samples

- **Seen (24).** #352's 17 Markdown documents that have an overview, #375 item 5's 6 papers
  (1, 3, 20, 2, 4, 6), and #375 item 4's 277 KB manual (`manual`; first heading "Synopsis").
- **Unseen (16).** None of these was run on DEV by #401, or by #375 items 4 and 5 (#375's ledger
  has no paper 7 or 14). I wrote the 5 `m` documents, with no personal names, for the kinds whose
  public examples carry people's names or email addresses (minutes, incident timelines, a policy
  with a contact address). They are in [self-made/](self-made/). Third-party text is kept at
  `~/kp-data/401/r2/unseen-text/`, outside git. Sources are pinned commits, and `run.py` holds the
  licences and the sha256 values, which `document_of()` asserts.

| id | kind (my reading, before any run) | language | first heading as parsed |
|---|---|---|---|
| m01-build-cache-incident | incident report (self-made) | en | "Summary" |
| m02-order-db-incident-zh | incident report (self-made) | zh-Hant | the report's title |
| m03-platform-sync-minutes | meeting minutes (self-made) | en | "Attendees" |
| m04-release-review-minutes | meeting minutes (self-made) | en | the meeting's title |
| m05-account-review-policy | policy (self-made) | en | "Scope" |
| u06-auto-alumni | policy | en | "Keeping membership aligned with reality" |
| u07-rfc-c-str-literal | specification | en | "Summary" |
| u08-rfc-demote-darwin | specification (a policy decision) | en | "Summary" |
| u09-registry-deploying | ops how-to | en | "Run a local registry" |
| u10-rocketmq-deployment-zh | ops how-to | zh-Hans | 部署架构和设置步骤 |
| u11-rocketmq-controller-design-zh | design specification | zh-Hans | 背景 |
| l01-rfc-try-trait-v2 | specification (long) | en | "Summary" |
| l02-kep-node-swap | enhancement proposal (long) | en | "KEP-2400: Node memory swap support" |
| l03-rocketmq-operation-zh | operations manual (long) | zh-Hans | 运维管理 |
| paper-7 | paper (long) | en | the paper's title |
| paper-14 | paper (long) | en | the paper's title |

The ticket's minimums are met:

- **11 short documents of mixed kinds:** incident report, minutes, policy, specification and ops
  how-to, 2 of each, plus 1 design specification.
- **5 long documents, 3 of them not papers.**
- **7 documents whose first heading is not the document's subject:** m01, m03, m05, u07, u08, u11
  and l01. u09's first heading is a section heading too.

**Long.** A document is long when its summarized sections total at least 25,000 `size()` units.
That makes every paper, the manual, l01, l02 and l03 long. The largest short document is u09, at
15,880.

**Development (in-sample).** All runs are in arm B, 9 document runs per iteration:

- papers 3, 20 and 6 (round 1's three failed openings), 2 draws each;
- p10, a Chinese page, 2 draws, so that the guide's size bounds meet Chinese text;
- the manual, 1 draw.

These documents also belong to the seen sample. The final run draws them again, with a fresh
answer cache.

## Order of the runs

1. `estimate` and `gate` (done, no send): US$8.67 at most, if all 3 iterations run. The budget
   lines are iterate 2.96 (0.99 per iteration), final 2.37, unseen 2.93 and forced 0.41.
2. This plan: commit, then a comment on #401.
3. `iterate LABEL`, at most 3 times. Between iterations only the wording of the guide, reduce and
   opening requests may change. Each iteration has its own answer cache.
   - **Pass rule, over the 9 runs, each draw counted as one run of its document:**
     - 0 openings rewritten or dropped for kind or purpose;
     - 0 overviews published without an opening;
     - a guide in every run;
     - per document, no worse than old: wherever the stored old opening was kept (papers 3, 20
       and 6), every draw keeps its first opening. Where the old one was rewritten (p10, the
       manual), a rewrite for a reason other than kind or purpose is allowed.
   - **Classes in development.** I assign them myself from the verify's reason, and they are
     reported as in-sample.
   - **No pass.** If no iteration passes, the work stops there and is reported: no final run.
4. Freeze: commit the method, then run its tests and `check-method-versions`.
5. `final`: arms A and B once on the 24 seen documents. `unseen`: B, A and old on the 16 unseen
   documents. `forced`: the fallback's positive control. On papers 3, 20 and 6, p01 and p04,
   arm B runs with the reduce's first sentence made to cite nothing, so the second opening must
   run. The control reports its uses and how many were kept. It is not a bar.
6. Scoring and the blind checks (below). No DEV send.

**Stops.**

- **Meter.** Each line is refused at 1.5 times its estimate, and the ledger stops at US$10.00. A
  refusal stops the phase, and the document it hit is not saved.
- **Bars.** A failed bar is reported, not loosened. There is no top-up and no rerun of a final
  phase.
- **Interruptions.** `final`, `unseen` and `forced` each run once. If a run is interrupted (a
  network failure, a crash), it resumes from the first unsaved document, and saved documents are
  never drawn again. A document whose answers were partly cached gets them back in the same order.
  The phase resumes only under the method label it started with.

## Bars (final, seen and unseen, development runs excluded)

N = 40 documents (24 seen, 16 unseen). Each arm-B document counts once.

| # | Bar | How it is counted |
|---|---|---|
| B1 | Arm B: 0 openings rewritten or dropped for kind or purpose | first and second openings, classed blind (below) |
| B2 | Arm B: 0 published overviews without an opening | `published_opening == none`; second-opening uses and successes listed |
| B3 | Arm B: openings rewritten or dropped for other reasons at most max(1, floor(0.05 x N)) = 2, all listed; if exceeded, stop and report | first openings, classed blind |
| B4 | Long documents (all 8 papers, the manual, l01 to l03): arm B's first openings rewritten or dropped no more than old's on the same documents | the count over the 12 long documents, as the ticket words it; also listed per document, papers and other long documents apart, with every document where B is rewritten or dropped and old was kept |
| B5 | Other sentences: arm B's rewrite rate no higher than old's | sentences after the first, rewritten / all, over the 40 documents |
| B6 | Standalone: every arm-B document passes, and every control is judged no match | below |

Also reported, though none of them is a bar:

- the same counts for arm A;
- the paired comparison;
- the generated kind and points for every document;
- the leak check (`leak`): a generated kind phrase, or its last word, that appears in arm B's
  overview while the title and the statements do not contain it.

## Blind judges (session subscription, Opus 5.5 effort high; Fable 5.2 effort high for disputed items only)

The instructions are committed with this plan: [classifier](classifier-instruction.md),
[reader](reader-instruction.md), [matcher](matcher-instruction.md) and
[paired](paired-instruction.md). One pack of each kind is rehearsed and checked before the rest
fan out, and every pack is checked for each item exactly once, with the text hash of the run.

**Classifier.** Every rewritten or dropped opening of any arm, first and second, goes into one
shuffled pack. Each item shows the sentence as written, the verify's objection and the title,
with no arm. The classifier answers `kind or purpose` when the objection is that the sentence
names a kind of document, a purpose, an audience, a benefit or a product the text does not give,
`other` otherwise, and `unsure` when it cannot decide. Fable decides any `unsure` item.

**Standalone (B6).** As in round 1.

- **Readers.** Opus subagents see only arm B's overviews, in 3 shuffled packs under random codes.
  Each reader writes what the document is and what it covers, and says whether the first sentence
  says what the document is about and whether the overview stands alone.
- **Matchers.** They see the document and two reader answers, in seeded order: the answer for
  this document and its control's, the answer for another document (`CONTROL` in `run.py`).
- **Pass.** A document passes when its own answer is judged `match` and the control's
  `no match`. An `unsure` verdict on either answer makes the item disputed, and Fable decides it.

**Paired comparison (A against B, no threshold).**

- **What is judged.** Each document whose A and B overviews differ is judged twice, once as
  (X=A, Y=B) and once as (X=B, Y=A). The two orders are in different packs, under random codes.
- **The judge.** It sees the document and the two overviews. It answers which one better tells a
  reader who has not seen the document what the document is about and its key content, using
  only what the document says, or `tie`.
- **Per document.** The arm that both orders pick wins. A split, or a tie, is a tie. Identical
  overviews are ties and are not judged.
- **Improves.** B improves on A when B wins more documents than A does. There is no minimum
  margin. The counts (B wins, A wins, ties) are reported next to the three arms' rewrite and drop
  rates.

## Data and spend

- **Meter.** #352's meter runs on port 8401. The ledger is `~/kp-data/401/r2/ledger.jsonl`,
  priced at list price (US$2 / US$10 per million tokens). Raw requests and answers are in
  `~/kp-data/401/r2/raw/`, and answer caches in `~/kp-data/401/r2/cache/<phase>`.
- **Judges.** Packs and answers are in `~/kp-data/401/r2/judge/`.
- **What goes into git.** Ids, counts and hashes, the generated kinds and points (short model
  phrases), the verify's objections in my own short wording, and self-made text.
