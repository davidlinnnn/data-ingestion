# #401 plan: the overview's opening sentence, old prompt against new, on the DEV model

Written before any DEV model call. Every sample, rule and bar below is fixed here and does not
change after a result. Posted on the ticket and committed with the harness ([run.py](run.py)),
the sample ([samples.json](samples.json)) and the estimate ([estimate.json](estimate.json)).

## What changes

The user's ruling of 2026-12-06: the overview's opening sentence must not be rewritten, and the
overview must stand alone, like a valid abstract or introduction. The fix is in the overview's
reduce prompt (`reduce_request()` of `document-summary@3`), shared by `paper-pdf@1` and
`markdown@1`. #383's prompt asks the model to judge first what kind of document it is, then to
write "what it is, what it covers". When the document does not name its own kind or purpose, the
model guesses one, and the verify catches it (#352: 4 of 17 opening sentences for that reason).

The new prompt keeps the opening's job: say what the document is and what it covers, so that a
reader who reads only the overview knows what the document is, what it covers and its key
points. It changes where the opening gets that from: the title and the statements only. A kind
of document, a purpose, an audience or a product name goes in only when the title or a statement
gives it; otherwise the opening describes the document by its content. Verify and repair do not
change, and the opening sentence gets no exemption. Method version stays 3; only the reduce
step's request changes.

## How it runs

- **Replay, no earlier step sent.** The production `overview()` runs on each stored summary
  record, with each section's stored fates standing in for its chunk results. The statements are
  then exactly those the stored reduce request was given. Checked before this plan, with no
  model call: for #352's 17 documents with an overview, every rebuilt reduce request has the
  ledger's `size()` (2 of them also byte-identical to a surviving raw request; the others' raw
  files were overwritten by a later invocation of #352's harness). For #375 item 5's 6 papers,
  every rebuilt reduce request is byte-identical to the stored one. No stored split section has
  more parts than its target, so no section-level reduce is sent.
- **Old arm.** For the 23 replayed documents, the stored outputs are the old prompt's answers
  (#352 at `1376ff62`, #375 at its tree; the overview's code has not changed since). For the
  unseen documents, the old prompt (kept verbatim in `run.py`) is replayed on the statements of
  the new run.
- **New arm.** The method's own `reduce_request()` from the working tree.
- **Meter.** #352's metering endpoint on port 8401, with this ticket's ledger
  (`~/kp-data/401/ledger.jsonl`), the cap of US$3.00 for everything, and a budget line per phase
  (`estimate.json`), each refused at 1.5 times its estimate. #375's retry chain (as the summary
  stage sends) and its answer cache, kept per phase, so that a crashed phase reruns only what it
  did not get and the final run never reuses a development answer. Raw requests and answers go
  to `~/kp-data/401/raw/<invocation>-<n>.json`, named per invocation.
- **Data.** Third-party text and raw model outputs stay under `~/kp-data/401/`. Into git go
  ids, counts, hashes, the verify's reasons in my own short wording, and self-made text only.

## Order of the runs

1. `gate` (US$0): the old prompt replayed on the 6 papers against a copy of #375's answer cache,
   with no budget line, so any send is refused. Pass: no send, and each overview record equals
   the stored one. This checks the replay wiring before any spend.
2. `control` (positive control): #352's 4 stored kind-or-purpose opening sentences judged again,
   unchanged, with the production verify request. Expected: all 4 flagged. If not, the
   measurement cannot see the failure reliably, and the report says so.
3. `iterate LABEL`, at most 3 times, or until the iterate line reaches its budget: the new
   prompt on the development subset (below), each Markdown page twice, the paper once. Between
   iterations I may change the wording; nothing else changes. An iteration starts only when the
   ledger leaves room for itself plus the final and unseen estimates.
4. The wording is then frozen and committed, with the method's tests.
5. `final`: the frozen prompt once on the 23 replayed documents. It refuses to run twice.
6. `unseen`: the whole summary (sections, chunks, overview) with the frozen prompt on the 8
   unseen documents, then the old prompt's overview on the same statements. It refuses to run
   twice. No wording changes after the answers of 5 or 6 are seen.
7. The standalone check (blind readers, below), then `score`.

## Samples

- **Replayed (23):** #352's 17 Markdown documents with an overview (`p01`-`p10`, `s01`-`s07`) and
  #375 item 5's 6 papers (1, 3, 20, 2, 4, 6).
- **Development subset (8, in-sample):** the 5 rewritten openings of #352 (`p01`, `p04`, `p07`,
  `p10` for kind or purpose, `p09` for scope), 2 pages whose titles name their kind
  (`s01` 作業標準, `s05` Runbook), and paper 2 (the cheapest paper), so that an over-correction
  shows too. Their final numbers are reported, but they are in-sample.
- **Unseen (8, held-out):** chosen before any new-prompt answer exists, by the rule in
  `samples.json`: public Markdown pages of projects outside #351's corpus (CNCF registry,
  Prometheus, Apache SeaTunnel, Apache ShardingSphere; Apache-2.0), screened in a fixed order;
  a page that names its own kind or refers to itself (an English `guide`, `manual`,
  `this page`, ...; a Chinese 本文, 指南, 手册, 文档, ...) is passed over, and the first 4
  English and 4 Chinese pages with at least one section sentence are taken: `e2`-`e5`, `z1`, `z2`,
  `z5`, `z6`. Their source URLs at fixed commits and sha256 values are in `samples.json`; the
  files are outside git (`~/kp-data/401/unseen-candidates/`).

## The pre-registered reading of "not rewritten"

- The **opening sentence** is the first sentence of the reduce answer, which is the first entry
  of the record's overview fates. It is **kept** when its fate has no `original` and a text,
  **rewritten** when it has an `original` and a text, **dropped** when its text is empty
  (repair found nothing, the rewrite failed the verify again, or `NO_SOURCES`). The **published
  opening** is the first kept or rewritten overview sentence.
- "Not rewritten" means kept. A rewritten or dropped opening is a failure of the ruling,
  whatever the reason; the ticket's bar then separates the reasons:
  - **kind or purpose:** the verify's reason objects to how the sentence characterises the
    document rather than to a fact of its content: a kind or genre label (guide, manual,
    tutorial, usage guide), a product or system framing, a purpose, goal, audience or benefit
    that the text does not state;
  - **other:** a fact, scope, count, name or number of the content, or `NO_SOURCES`.
- When any new-prompt opening is rewritten or dropped, its class is assigned blind: an Opus 5.5
  (effort high) subagent gets the verify's reason, the original and the rewrite of every
  rewritten or dropped opening of both prompts (the stored 5, the unseen old ones), shuffled and
  without the prompt named, with the two definitions above.
- A rewrite elsewhere in the overview is counted for the other-sentence rate the same way
  (rewritten or dropped), as #352 counted it.

## Bars

| # | What | Bar |
|---|---|---|
| B1 | New prompt, 23 replayed + 8 unseen documents: openings rewritten or dropped | kind or purpose: 0. Other: at most 1 document in all, each listed. More than 1: stop and report |
| B2 | Every new-prompt published overview has its opening (fate 1 not dropped), and the blind reader says the first sentence states what the document is or what it is about | every document |
| B3 | Standalone: from the overview alone, the reader says what the document is and what it covers, and the matcher finds that consistent with the document; the control (a neighbour's answer) is found not consistent | every document and every control |
| B4 | Papers: openings rewritten or dropped under the new prompt | 0 of 6; the papers' whole-overview rewrite rate reported beside the old |
| B5 | Other sentences (not the opening), 23 replayed documents: rewritten or dropped / their count | new rate at most the old 9 / 87 (10.34 %), that is at most floor(0.1034 x the new count); Markdown, papers and unseen also reported apart |
| B6 | DEV spend, every send | at most US$3.00 in the ledger; the total in the README |
| — | Positive control (`control`) | all 4 stored kind-or-purpose openings flagged again |

- If the old prompt rewrites no unseen opening for kind or purpose, B1's held-out part shows
  nothing about the fix; the report says so (it is not a failure).
- In-sample (the development subset, the rest of the 23) and held-out (the 8 unseen) numbers are
  reported apart.
- A failed bar is reported as failed. No bar is loosened, the cap is not topped up, and no
  wording is changed after the final or unseen answers are seen.

## The standalone check (B2, B3)

Blind readers run as subagents on the session's subscription, not the DEV key.

1. **Reader** (Opus 5.5, effort high): gets only each new-prompt `overview_text`, under a random
   code, in packs. Per item it writes (a) what the document is, (b) what it covers, in one to
   three sentences, (c) whether the first sentence says what the document is or what it is about
   (yes or no), (d) whether the overview reads as one standalone paragraph without the document
   (yes or no; reported, no bar).
2. **Matcher** (Opus 5.5, effort high): per document, the document's title and its summarized
   sections (headings and text, as the method saw them), and two reader answers labelled A and B
   in a seeded random order: its own, and its control's (the neighbour named in `samples.json`:
   the other page of the same project where there is one, the next paper for papers). Per answer:
   `match` (it says correctly what this document is and covers, and nothing the document
   contradicts), `no match`, or `unsure`.
3. **Disputed** items (`unsure`) are read again by Fable 5.2 (effort high), whose verdict decides.
4. The packer checks before dispatch that every document is in exactly one reader pack and one
   matcher pack, that each overview's sha256 equals the one recorded, and that each matcher item
   carries its own answer and its control's.

## Spend estimate (`estimate.json`)

From the stored requests' sizes (size() / 2.6 tokens in, #353's mean output per step, a repair
and a second verify per sentence rewritten there; the unseen run from a dry run with the DEV
fake), at list price (US$2 / US$10 per million tokens, about 8 % output):

| Budget line | US$ | About tokens |
|---|---|---|
| control | 0.06 | 21k |
| iterate (3 x 0.46) | 1.39 | 526k |
| final | 0.95 | 359k |
| unseen (new summary + old overview) | 0.34 | 128k |
| **total** | **2.73** | **1.03M** |

The cap is US$3.00 for everything; the meter refuses at the cap and at 1.5 x a line's estimate.
