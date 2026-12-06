# #401: the overview's opening sentence, #383's prompt against a new one, on the DEV model

**Verdict: the new prompt fails the ticket's bars and should not merge as it is.** On the
Markdown pages it did what it was written for: 0 of 17 opening sentences rewritten, against 5 of
17 under #383's prompt. On papers it broke something that worked before: 3 of 6 opening sentences
rewritten or dropped, against 0 of 6. One unseen page had its opening rewritten for a
kind-or-purpose reason. B1 fails (kind or purpose 1, bar 0; other reasons 3 documents, bar at
most 1), B2 fails (paper 3's published overview has no opening sentence), and B4 fails (3 of 6
papers). By the plan's stop rule, nothing ran after the final and unseen runs: no new wording,
no blind standalone readers (B3 not run). Spend: US$2.1628 of the US$3.00 cap.

The plan, its samples and its bars were committed before the first model call
([plan.md](plan.md), plan commit `0f85c23d`, posted on #401).

## The two prompts

Only the instruction after the statements differs. The title line, the numbered statements and
the response schema are the same in both.

| #383 (old) | #401 (new, frozen after iteration v2, label `367cb187953d`) |
|---|---|
| Write an overview of this document in at most N sentences, in the language of the statements, for a reader who has not seen it. First judge from the statements what kind of document it is, then write what a reader of that kind of document needs: what it is, what it covers, and its key rules, steps, findings or figures. Keep each sentence to about 35 words. Each sentence must stand alone (no pronoun or 'this' that points to an earlier sentence), so that the sentences read in order as one paragraph and still read well when one is left out. Use only information in the statements above. For each sentence, list in sources the numbers of the statements it draws on. | Write an overview of this document in at most N sentences, in the language of the statements, for a reader who has not seen it: like an abstract, it alone tells that reader what the document is about, what it covers, and its key rules, steps, findings or figures. Open with one sentence that says what the document is about and what it covers, taken from the statements and the title only (a title such as 'Description' or 'Overview' names no subject: leave it out), and cite in its sources a statement for each thing it names. Call the document a kind of document (a guide, manual, procedure, paper), give it a purpose, audience or benefit, or name a product, only when the title or a statement does; otherwise say what it describes, such as how to deploy or configure something or what a component does. Keep each sentence to about 35 words. Each sentence must stand alone (no pronoun or 'this' that points to an earlier sentence), so that the sentences read in order as one paragraph and still read well when one is left out. Use only information in the statements above. For each sentence, list in sources the numbers of the statements it draws on. |

## DEV spend

The ledger is `~/kp-data/401/ledger.jsonl` (#352's meter on port 8401, list price US$2 / US$10
per million tokens). Total **US$2.1628** of the US$3.00 cap. Estimates are from
[estimate.json](estimate.json).

| Budget line | US$ | Estimate |
|---|---|---|
| control | 0.0574 | 0.0554 |
| iterate (v1 and v2, plus one stray send, below) | 0.8011 | 1.3893 for 3 |
| final | 0.9271 | 0.9473 |
| unseen | 0.3773 | 0.3381 |
| **total** | **2.1628** | 2.7301 |

One send on the iterate line was wasted, US$0.0183 in all: the first `iterate v1` started before
the new wording had been saved into the method, so it replayed `p01` with the old prompt, and the
save then failed on a missing directory. The harness now refuses to iterate while the method
still has the old prompt.

## Checks before the runs

- **Gate (US$0)** ([evidence-gate.json](evidence-gate.json)). The old prompt replayed on #375's
  6 papers against a copy of #375's answer cache produced the stored overview records exactly,
  with 0 sends.
- **Positive control** ([evidence-control.json](evidence-control.json)). #352's 4 stored
  kind-or-purpose opening sentences (`p01`, `p04`, `p07`, `p10`), judged again unchanged with the
  production verify request, were all flagged again. The measurement can see the failure, and
  the verify was not changed.

## Development iterations (in-sample)

These ran on the development subset: `p01`, `p04`, `p07`, `p10`, `p09`, `s01`, `s05` twice
each, and paper 2 once.

| Iteration | Openings kept | Other sentences rewritten | Change |
|---|---|---|---|
| v1 | 15 of 15 | 2 of 44 | the new instruction |
| v2 | 15 of 15 | 1 of 44 | a generic title such as "Description" is left out (`p04`'s opening had quoted it) |

v2 was frozen and committed (`b7b9a91a`) before the final run. The subset had one paper with
one draw, and that is where the frozen prompt broke: the plan sampled papers too thinly.

## Final run: the opening sentence's fate per document

[evidence.json](evidence.json). Old: #352's and #375's stored runs, whose rebuilt reduce
requests match (17 by size, 6 byte-identical). New: one run of the frozen prompt on the same
statements. Unseen: the whole summary under the new prompt, then the old prompt's overview on
the same statements.

| Document | Group | Old opening | New opening |
|---|---|---|---|
| `p01-ds-workflow-instance` | Markdown (dev) | rewritten: kind or purpose | kept |
| `p02-ds-monitor` | Markdown | kept | kept |
| `p03-apisix-dashboard` | Markdown | kept | kept |
| `p04-apisix-zipkin` | Markdown (dev) | rewritten: kind or purpose | kept |
| `p05-argocd-getting-started` | Markdown | kept | kept |
| `p06-argocd-sync-waves` | Markdown | kept | kept |
| `p07-harbor-gc` | Markdown (dev) | rewritten: kind or purpose | kept |
| `p08-harbor-log-rotation` | Markdown | kept | kept |
| `p09-k8s-logging-zh` | Markdown (dev) | rewritten: other (scope) | kept |
| `p10-k8s-dashboard-zh` | Markdown (dev) | rewritten: kind or purpose | kept |
| `s01`-`s07` (7 documents) | Markdown (`s01`, `s05` dev) | kept | kept |
| paper 1 | papers | kept | kept |
| paper 3 | papers | kept | **dropped**: other |
| paper 20 | papers | kept | **rewritten**: other |
| paper 2 | papers (dev) | kept | kept |
| paper 4 | papers | kept | kept |
| paper 6 | papers | kept | **rewritten**: other |
| `e2-distribution-mirror` | unseen | kept | kept |
| `e3-prometheus-federation` | unseen | rewritten: other | kept |
| `e4-prometheus-installation` | unseen | kept | kept |
| `e5-prometheus-http-sd` | unseen | kept | **rewritten**: kind or purpose |
| `z1-seatunnel-edge-ops` | unseen | kept | kept |
| `z2-seatunnel-local-mode` | unseen | rewritten: kind or purpose | kept |
| `z5-shardingsphere-agent-docker` | unseen | kept | kept |
| `z6-seatunnel-zeta-deployment` | unseen | kept | kept |

The classes were assigned blind, as the plan says. An Opus 5.5 subagent (effort high) classed
all 11 rewritten or dropped openings of both prompts, shuffled and with the prompt not named:
6 kind or purpose, 5 other. Its classes for #352's 5 stored openings agree with #352's README.

What the verify objected to in the new openings (my wording):

- **paper 3:** the opening listed a patch-selection analysis among the paper's contents. The
  repair removed it, and the verify then objected to other listed contents. Dropped.
- **paper 20:** the opening said the paper covers related work and limitations. Rewritten
  without them.
- **paper 6:** the opening said the paper covers case studies. Rewritten without them.
- **`e5`:** the opening called the page a comparison of file-based and HTTP service discovery.
  The parsed title is that heading, but the page's text compares nothing. Rewritten, still
  naming the title.

**Mechanism, checked offline from the saved reduce answers.** In each of the three papers, every
topic the verify flagged is in a section the opening does not cite: patch selection in
"Limitations" and "C.2", related work in "5. Related Work", case studies in "E.2" and "E.3". The
openings cited 2 to 7 sections, and the verify sees only the sections a sentence cites. The new
prompt asks the opening to say "what it covers" and to cite a statement for each thing it names.
On a long paper the model writes a table-of-contents sentence and under-cites it. #383's prompt
did not push for coverage in the first sentence, and its paper openings were never rewritten.
On `e5` the title the method gives is the page's first heading, not its front-matter title. The
instruction to take the opening from the title made the model lean on that heading.

## Rewrite rates, old against new

Counts are rewritten or dropped sentences. Other sentences are every overview sentence but the
first.

| Group | Openings, old | Openings, new | Other sentences, old | Other sentences, new |
|---|---|---|---|---|
| Markdown (17) | 5 / 17 | 0 / 17 | 4 / 40 | 3 / 40 |
| Papers (6) | 0 / 6 | 3 / 6 | 5 / 41 | 1 / 41 |
| Replayed (23) | 5 / 23 | 3 / 23 | 9 / 81 (11.1 %) | 4 / 81 (4.9 %) |
| Unseen (8, held-out) | 2 / 8 | 1 / 8 | 0 / 15 | 0 / 15 |
| Whole overview, papers | 5 / 47 | 4 / 47 | | |

## Bars

| # | Bar | Result |
|---|---|---|
| B1 | kind or purpose 0; other at most 1 document (31 documents) | **failed**: kind or purpose 1 (`e5`), other 3 (papers 3, 20 and 6) |
| B2 | every published overview has its opening, and it says what the document is about | **failed** on paper 3, whose opening was dropped. The reader's half was not run |
| B3 | standalone readers, with controls | **not run**: the stop rule. The reader and matcher packers in `run.py` and the two instructions were written but never run |
| B4 | papers: 0 of 6 openings rewritten | **failed**: 3 of 6 |
| B5 | other sentences no worse (23 documents) | passed: 4 / 81 against 9 / 81 |
| B6 | at most US$3.00 | passed: US$2.1628 |
| — | positive control | passed: 4 of 4 flagged |

- The held-out part of B1 was informative: under the old prompt, one unseen opening (`z2`) was
  rewritten for kind or purpose. Under the new prompt `z2` was kept, but `e5` failed.
- The 8 unseen pages have now been seen under this prompt. A next wording needs fresh held-out
  pages.

## Departures from the plan

- **B5's denominator.** The plan wrote the old rate as 9 / 87 (10.34 %). #352's README counted
  the papers' 47 sentences with their openings, and the right figure is 9 / 81 (11.1 %). The
  result passes under either.
- **The stray send** on the iterate line (above).
- **B2 and B3** stopped as the plan's stop rule says. No reader or matcher was dispatched.

## Not covered

- **Condensing.** Every condensing group of a large document gets the same opening instruction,
  because `condensed()` builds its requests with `reduce_request()`. No replay here condenses.
- **`planned()`.** The new prompt is 485 `size()` longer, so a large document's planned overview
  requests rise. On item 4's document repeated 16 times they go from 1,435 to 1,466; the
  documents measured here are unchanged. Budgets computed at large sizes (#402) would move by
  about 2 % in the overview's part.

## Raw outputs (outside git, `~/kp-data/401/`)

`ledger.jsonl` (the ledger), `sends.jsonl` (#375's per-send rows), `raw/` (each request and
answer, named per invocation), `cache/<phase>/`, `iterate/`, `final/`, `unseen/{new,old}/`,
`control.json`, `reader/` (the blind classification's pack, key and answers),
`unseen-candidates/` (the 12 fetched pages; sources and sha256 in [samples.json](samples.json)).

## Reproduce

```sh
set -a; . ~/.config/kp-dev/anthropic.env; set +a
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py gate      # free; needs the copy of #375's cache
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py score     # from the stored outputs, no sends
PYTHONPATH=. uv run --frozen python docs/validation/401/run.py ledger
```
