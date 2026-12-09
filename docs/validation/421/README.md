# #421: one real-model run of a real Markdown document of about 1 MB

`markdown@1`'s draft profile, `main` only, through the workflow on a local Temporal, the summary
(`document-summary@3` after #401) against the DEV model. One run, no interruption, no resume.
Plan: [`plan.md`](plan.md), committed (`acf84ec9`) and posted on #421 before the first model call.

## Verdict

Every bar of the plan passed.

| Acceptance | Bar | Result |
|---|---|---|
| Plan before the first call; DEV spend | ≤ US$6.00 | plan committed (`acf84ec9`, 15:32:37Z) and posted (15:33:11Z) before the first send (15:33:37Z, `first_send_at`); **US$2.6376** (estimate US$2.7753) |
| Document `complete`, summary item succeeded | complete, no failed item | `complete`, mapping check `passed`, summary item succeeded |
| Summary time | (0, 900] s | **194.1 s** (chunks 124.5 s, overview Activity 69.2 s) |
| Requests sent | (0, 1,183] | **427** (all status 200; none estimated, none from the cache) |
| Estimated tokens per request | ≤ 20,000 | largest **14,244** |
| Overview opening; per-sentence verdicts; controls | opening present; controls all caught | opening present (the reduce's first, rewritten by its check); **23 of 23** sentences supported; **5 of 5** controls caught |
| 20 condensed statements | reported, no bar | **20 of 20** supported; **3 of 3** controls caught |
| Release-notes sentence | | below |
| Handoffs | written | in the session's report, for the main line to post |

**Release notes:** verified on the real model with a 1.0 MB real Markdown document (1,017,317
bytes, a Chinese API reference whose summarized text is 295k in `size()`, about a third of the
file): the summary took 3.2 minutes (194 s of a 900 s budget), 427 requests and 905k tokens
(US$2.64), its largest request 14,005 prompt tokens; a blind judge found every one of the 23
overview sentences and of 20 sampled condensed statements supported by the source text (8 of 8
planted changes caught, four of them numbers), and the overview alone told a reader what the document is.

## The document

OpenHarmony documentation, Telephony Kit API reference, Simplified Chinese:
`https://github.com/openharmony/docs/tree/f41b9345badd47c7ab0c263344cd7f4b5a549afb/zh-cn/application-dev/reference/apis-telephony-kit`,
licence CC BY 4.0 (the repository's `LICENSE`). The kit's own first page `Readme-CN.md`, then the
21 pages it links in its order, joined by a blank line (`run.py join`): 1,017,317 bytes, sha256
`50fb3465e510f63c44a97146b651db827f7bcf8b21fbc4624bb9f88e864893ba`. No images. The document, its
text and the model outputs stay outside git (`~/kp-data/421`).

Why this one (offline, [`candidates.json`](candidates.json)): it is the Chinese candidate
nearest 1 MB whose calibrated estimate is at most US$5 and whose overview condenses. Three Chinese
prose works of 0.86 to 1.11 MB estimated US$5.53 to 10.51.

## Numbers

### Spend against the estimate

| Line | Requests | Input tokens | Output tokens | US$ |
|---|---|---|---|---|
| Estimate, chunk phase (dry run) | 380 | 521,018 | 82,576 | 1.8678 |
| Actual, chunk phase (from the record) | 351 | 573,717 | 84,170 | 1.9891 |
| Estimate, overview phase (dry run) | 95 | 230,574 | 18,499 | 0.6461 |
| Actual, overview phase (from the record) | 76 | 228,151 | 19,213 | 0.6484 |
| **Estimate, total** (calibrated x 1.104) | 475 | 751,592 | 101,075 | 2.5139 (**2.7753**) |
| **Ledger, total** | **427** | **801,868** | **103,383** | **2.6376** |

The meter's one budget line, `workflow:summary`, spent 0.95 x its estimate (refusal at 1.5 x).
Ledger by step: map 47, verify 348, repair 27, reduce 4 (3 condensing, 1 overview), guide 1; no
second opening was needed. The per-phase estimate columns were added to `candidates.json` and
`estimate.json` after the run by splitting the same dry run; the totals are unchanged.

**A departure in the plan's text.** `plan.md` (and the comment on #421) give the dry run as 474
requests, 745,300 / 100,871 tokens, US$2.4993, 259 sections, summarized size 294,124 and a
largest request of 15,262 tokens. The committed `candidates.json` and `estimate.json`, which the
meter used, give 475, 751,592 / 101,075, US$2.5139, 260, 295,235 and 15,159: the text kept the
numbers of an earlier dry run of the same document. Its "Chinese rows" is wrong too: the
document's CJK share is under 0.3, so the estimate took the English output rows (finding 5).
And its condensed pool, "the kept condensed statements", was drawn as every published condensed
statement, kept or rewritten (none was dropped), so 20 of 30. The calibrated estimate (US$2.7753), the
planned requests (1,183), the budget, the cap and the 1.5 x line are the same in both. The plan's
text is left as committed.

### Requests against the plan

Planned 953 chunk + 230 overview = 1,183; asked 351 + 76 = 427 (`planned()` assumes every
sentence repaired and verified again). Largest request: the overview's last reduce, estimated
14,127 tokens (`size()` / 2.6), actual `prompt_tokens` 14,005.

### Time

Summary 194.1 s from `summary_sections` scheduled to `summary_overview` closed (workflow
history): chunk phase 124.5 s for 47 chunks, 4 at a time; overview Activity 69.2 s. The whole
request took 195.5 s (prepare, parse 0.7 s, enrich, finalize). Budget 900 s (the floor), so the
summary used 22 % of it; `due_at` came 1,505 s after planning, as planned.

### Progress reports

Expected by the design (plan.md): no `chunks` or `requests` progress report, because the summary
ended before 600 s; `due_at` on every report after planning. Observed: none, and `due_at` on the
enrich-succeeded and finalize reports. This run is too short to exercise the progress reports;
only `due_at` was exercised.

### The overview and the sections

- 23 sentences against a target of 23; 3 rewritten by their check (the opening and two others),
  none dropped; no second opening.
- **The opening was rewritten because it called the document an "API reference document"
  (`API参考文档`). The phrase came from the condensing level, not from the guide.** Corrected
  2026-12-07 from the run's saved requests: this README first said the reduce wrote the guide's
  kind into the opening. The order in the records:
  1. The condensing reduce wrote "… is an API reference document" into condensed statement 1.
     That level keeps #383's prompt ("First judge from the statements what kind of document it
     is") and gets no guide.
  2. The condensing check kept the sentence ("a mild characterization consistent with the title
     and content").
  3. The guide request read the condensed statements and named the same kind.
  4. The last reduce took statement 1 as the opening. Its prompt allows that: it names a kind
     "only where the title or a statement names it", and a statement did.
  5. The opening's check judges against the section's text, found no such description there, and
     the repair removed the clause, leaving a subject-only opening.

  This is the case #401 set out to remove (an opening rewritten because the model named the
  document's kind), seen again on an unseen document. Its cause is the condensing level's prompt,
  the level #401 also traced the manual's opening to. One document, and no run without the guide.
  The other two rewrites narrowed an over-general claim (a null result stated for every
  formatting interface, a permission stated for every observer interface) to what the text says.
- Section sentences: 318, of them 14 rewritten (4.4 %) and 3 dropped (0.9 %).
- Condensing: 1 level, 3 condensing requests, 30 condensed statements, 6 of them rewritten by
  their check, none dropped. The overview's last reduce read only condensed statements: every
  overview sentence cites 1 or 2 of them (`evidence.json` `layers`).
- Generated kind and points (`evidence.json` `guide`, through #401's `redacted()`): kind
  `API参考文档`; six points: the document's place (the kit's ArkTS and C API reference), the core
  modules, calls and cellular data, SIM, eSIM and SMS, system interfaces and permissions, version
  changes and the error codes.

### Blind judging ([`evidence-judge.json`](evidence-judge.json))

Opus 5.5 at effort high, one agent per pack, with [`judge-instruction.md`](judge-instruction.md).
No item was marked `unsure`, so Fable 5.2 read none. The answer keys sat beside the packs; the
judges' transcripts show no read of a key, plan or script (the overview judge listed the
directory and so saw the key files' names).

| Pack | Items | Supported | Controls caught |
|---|---|---|---|
| Overview sentences, each against its evidence sections' text | 23 | 23 | 5 of 5 (3 numbers, 2 subjects) |
| Condensed statements (seed 421, 20 of 30), each against its origin sections' text | 20 | 20 | 3 of 3 (1 number, 2 subjects) |

**The controls are a weak test of sensitivity.** The plan's rule takes, for a name control, the
first identifier of the document absent from the evidence, and all four name controls received
the same one (`radio.getNetworkSelectionMode`), put in place of a word in Chinese prose (the
kit's name, `SIM`, `call`). A function name in the wrong place is easy to see; the four number
controls (23 to 30, 164 to 171, 16 to 23, 10 to 17) are the harder half. "8 of 8 caught" shows
the judge reads the evidence, not that it would catch a subtle error.

No overview sentence was unsupported, so no layer attribution was needed. The #401 finding (the
condensing layer carrying an error into the overview) did not recur in this run's 30 condensed
statements as sampled, nor in the published overview. The sample did include condensed statement 1,
the sentence that calls the document an API reference document (added 2026-12-07): the blind
judge marked it supported, as the condensing check had, while the opening's check objected to
the same sentence. The checks disagree on whether naming that kind is a fair paraphrase here.

Standalone (#401's reader and matcher instructions): the reader, from the overview alone,
described a Telephony Kit API reference with its modules, permissions, versions and error codes;
first sentence says what the document is: yes; reads standalone: yes. The matcher, from the
document's title, first page and every heading: the reader's account `match`, the control (#401's
reader account of the Pandoc manual) `no match`.

## Findings for the main line

1. **The opening named a kind of document** and was rewritten by its check (above): the case #401
   set out to remove, on an unseen document. The kind entered through a condensed statement, so
   #401's opening rule does not cover a document long enough to have a condensing level; the
   guide is not the cause (corrected 2026-12-07). (Since #355, 2026-12-09, the condensing prompt
   no longer judges the kind and carries the same rule; not measured.) The published opening is
   subject-only because the check holds.
2. **What "1 MB" means for the summary depends on the prose share.** This file's summarized text
   is about a third of its bytes (tables and code are not summarized), so its load is close to
   twice #375's 277 KB manual (158 requests, 460k tokens), not four times. A 1 MB Chinese prose
   book plans 3,608 requests and estimates US$10.5 (`candidates.json`: trpl-zh-cn). The release
   sentence should carry the summarized size, not bytes alone.
3. **A heading's inline HTML comment is part of the title.** The kit's first heading is
   the kit's name followed by an HTML comment holding a short id, and the title in every prompt
   carries the comment. Harmless here (the overview never repeats it); markdown@1 keeps inline HTML in heading
   text by design.
4. **Joining chapter files needs the work's own first page**: without the kit's `Readme-CN.md` the
   title would have been the first module's name (`sections()` takes the first heading).

5. **The output tables used the English column.** The document's CJK share is under 0.3 (its
   tables and code are Latin), so `estimate()` took the English mean completion tokens; the
   estimate still came within 5 %.

## Harness notes

- After the run, `cited_layers` was corrected: a statement's heading can hold ")", and the
  first version cut it there, so one overview sentence's cited condensed statement read as a
  section statement. `evidence-gate.json`'s layers are the same under both versions. Also after
  the run, from the code review: `run` exits 1 when the run is not complete, `verdicts` fails on
  a missing pack or answer, the summary's start is the earliest `summary_sections` scheduling,
  and `first_send_at` is recorded. None changes a number above.
- `evidence-gate.json` was scored again after the run, which only added fields: its
  `first_send_at` is a send to the meter answered by the DEV fake, and its per-phase spend is
  the fake's token counts, which mean nothing.
- The hard cap counts a send in flight at its estimate, and a send that has answered but not yet
  written its ledger row at nothing, so it is near, not exact. At US$2.64 of US$6.00 it did not
  bind.

## Gate and rehearsal (no spend)

- [`evidence-gate.json`](evidence-gate.json): the document through the workflow with the meter
  answering from the DEV fake: complete in 10.9 s, 397 sends, the same plan, largest request
  12,607 estimated tokens; the layer recovery shown on its output.
- [`evidence-rehearsal.json`](evidence-rehearsal.json): a simulated network drop after 150 sends
  ended the request `failed` (`ENRICHMENT_INCOMPLETE`) after 128 s; the resumed run served the 150
  answers from the cache, sent the other 247, sent no answered request again, and its summary
  equals the gate's.

## Rerun

    .venv/bin/python -I docs/validation/421/run.py join oh-telephony-kit   # after the clones (README sources)
    .venv/bin/python -I docs/validation/421/run.py candidates              # offline
    .venv/bin/python -I docs/validation/421/run.py estimate
    .venv/bin/python -I docs/validation/421/run.py gate                    # DEV fake, no spend
    set -a; . ~/.config/kp-dev/anthropic.env; set +a
    .venv/bin/python -I docs/validation/421/run.py run                     # refused once done
    .venv/bin/python -I docs/validation/421/run.py score
    .venv/bin/python -I docs/validation/421/run.py packs                   # then the judges
    .venv/bin/python -I docs/validation/421/run.py matcher                 # after the reader
    .venv/bin/python -I docs/validation/421/run.py verdicts

Traps: the clones are shallow, one new directory each under `~/kp-data/421/src-*`
(`openharmony/docs` as a sparse clone with `--filter=blob:none`; never `git ls-tree -l` on it,
which fetches every blob); `run` refuses once `~/kp-data/421/done` exists; the cache under
`~/kp-data/421/cache` makes a second `run` free, so remove it only on purpose; a change to the
reduce prompt or `planned()` changes the plan, and a new run needs a new approval.

## Files

| File | What |
|---|---|
| `plan.md` | the plan, before the first call |
| `run.py` | join, candidates, estimate, gate, rehearsal, run, score, packs, verdicts |
| `candidates.json`, `estimate.json` | the offline plans and estimates, the calibration |
| `evidence.json` | the run: outcome, times, requests, spend, largest request, reports, fates, layers, guide |
| `evidence-judge.json` | verdicts per item (no sentence, evidence or reason text) |
| `evidence-gate.json`, `evidence-rehearsal.json` | the no-spend checks |
| `judge-instruction.md` | the judge's instruction (the reader and matcher used #401's) |
