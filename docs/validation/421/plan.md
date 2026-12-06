# #421 plan: one real-model run of a real Markdown document of about 1 MB

Written and committed before the first model call. The run is `markdown@1`'s draft profile
(`tests/profiles/markdown-dev.yaml`), `main` only, on the DEV model, through the workflow on a
local Temporal: the summary is the only method that calls a model. Script: [`run.py`](run.py).

## The document

| | |
|---|---|
| Work | OpenHarmony documentation, Telephony Kit API reference (`zh-cn/application-dev/reference/apis-telephony-kit`), Simplified Chinese |
| Source | `openharmony/docs` at commit `f41b9345badd47c7ab0c263344cd7f4b5a549afb` |
| Licence | CC BY 4.0 (the repository's `LICENSE`) |
| Assembly | the kit's own first page `Readme-CN.md` (its title heading and table of contents), then the 21 pages it links, in its order, each once, joined by a blank line; nothing else changed |
| Size | 1,017,317 bytes, sha256 `50fb3465e510f63c44a97146b651db827f7bcf8b21fbc4624bb9f88e864893ba` |
| Images | none (no `![` and no `<img`): `main` only, no attachment |
| Kept out of git | the document, its text, and every model output that quotes it |

Without the first page the title would be the first module's name (`@ohos.telephony.call`), since
`sections()` takes the first heading as the title.

### Its plan (offline, [`candidates.json`](candidates.json))

| | |
|---|---|
| Summarized sections / merged / skipped | 259 / 417 / 26 |
| Summarized size (`size()`, CJK weighted) | 294,124: an API reference is mostly tables and code, which the summary does not read |
| Chunks | 47 (7 split sections, no section reduce) |
| Planned requests (`planned()`) | 953 chunk + 230 overview = **1,183** |
| Overview target | 23 sentences |
| Condensing (dry run on the DEV fake) | **yes**: 1 level, 5 condensing requests, 50 condensed statements |
| Budget (`budgets()`, draft runtime) | **900 s** (the floor), overview share 305 s, due offset 1,505 s |
| Largest request, estimated | 15,262 tokens (dry run) |

The gate (the same document through the workflow, the meter answering with the DEV fake, no
spend; `evidence-gate.json`) completed with the same 47 chunks and 953 / 230 planned requests,
`due_at` reported at 1,505 s after planning, and its largest request at 12,607 estimated tokens.

## The estimate and the cap

| | Requests | Input tokens | Output tokens | US$ |
|---|---|---|---|---|
| Dry run (`estimate()`) | 474 | 745,300 | 100,871 | 2.4993 |
| Calibrated (x 1.104) | | | | **2.7753** |

The estimate: each dry-run request at `size()` / 2.6 input tokens, the mean completion tokens of
its step in #352's and #401's DEV ledgers (Chinese rows), and 10 % of the sentences repaired and
verified again. The calibration: the same estimate of #375's 277 KB manual is US$1.2276 against
the US$1.3549 that run spent; the ratio 1.104 multiplies every candidate's estimate.

- **Hard cap US$6.00** on the DEV key: the meter refuses a send when the ledger plus the
  estimates of the sends in flight plus this one would pass it.
- **Budget line** `workflow:summary` US$2.7753; the meter refuses once it has spent 1.5 x that
  (US$4.163).
- Failed sends (transport errors, timeouts) are ledger rows at their estimated input tokens; they
  count toward the cap, the 1.5 x line and "requests sent".

### Candidates (Chinese first)

| Candidate | Licence | Bytes | Planned | Condenses | Estimate US$ (calibrated) | Eligible |
|---|---|---|---|---|---|---|
| trpl-zh-cn (the Rust book, zh-Hans) | MIT | 1,109,942 | 3,608 | 3 levels | 10.51 | no: over 5 |
| docker_practice (zh-Hans) | CC BY-NC-SA 4.0 | 864,621 | 2,447 | 2 levels | 5.88 | no: over 5 |
| es6tutorial (zh-Hans) | CC BY-NC 4.0 | 869,389 | 2,388 | 2 levels | 5.53 | no: over 5 |
| **OpenHarmony Telephony Kit reference (zh-Hans)** | CC BY 4.0 | 1,017,317 | 1,183 | 1 level | **2.78** | **yes** |
| OpenHarmony Localization Kit reference (zh-Hans) | CC BY 4.0 | 830,132 | 1,044 | 1 level | 2.53 | yes |
| The Rust Reference (en) | MIT OR Apache-2.0 | 1,133,787 | 2,258 | 1 level | 3.99 | yes (English) |
| The Rust book (en) | MIT OR Apache-2.0 | 1,214,179 | 2,984 | 1 level | 5.61 | no |

Chosen: the Telephony Kit reference, the Chinese candidate nearest 1 MB within both limits.
Finding for the record: at about 1 MB the estimate spans US$2.5 to 10.5, by how much of the file
is prose the summary reads (Chinese prose costs most).

## Pass conditions (the ticket's acceptance)

Each a range with a lower bound.

1. This plan is committed and posted on #421 before the first model call; estimated and actual
   tokens and US$ side by side; the ledger total at most US$6.00.
2. The document ends `complete`, the summary item succeeds (no failed item); the summary's time,
   from `summary_sections` scheduled to `summary_overview` closed (workflow history), is in
   (0, 900] s.
3. Requests sent (ledger rows) in (0, 1,183]; every request's estimated tokens (`size()` / 2.6,
   the ledger's `est_input`) at most 20,000.
4. The overview has an opening (its published first sentence is the reduce's first or the second
   opening); every published sentence's verdict is listed; every control is caught. An
   unsupported sentence is listed with the layer that brought it in (below).
5. The verdicts of 20 condensed statements are reported (no bar).
6. The README gives one sentence fit for the release notes.
7. Handoffs for #355, #78, #354 and #83 are written (the main line posts them).

Measured and reported without a bar: progress reports against the design, the overview's
sentences against its target, the opening's fate, rewritten and dropped sentences (overview and
sections), the generated kind and points (passed through #401's `redacted()`), the largest
request's estimated and actual `prompt_tokens`, and the standalone check.

### Progress reports, expected

By `summarize.py`: a `chunks` progress report only when the chunks run 600 s (`REPORT_EVERY_S`)
or more after the summary started; a `requests` report only when the overview answers an ask 600 s
or more after the last report. With an expected summary of about 5 to 8 minutes, the expected set
is **no progress report and `due_at` on every report after planning**. `score` computes the
expected set from the run's own times and checks the reports against it; a run that passes 600 s
expects the report(s).

## One run

- `run` starts a fresh stack and request. The meter keeps every answer with status 200 by request
  digest; a request whose digest has an answer not yet used is answered from it, unsent and
  unbilled. After an interruption (process killed, network down) `run` is started again and every
  request answered before is served from the cache: no request with an answer is sent again.
  Rehearsed without spend (`evidence-rehearsal.json`): a run cut off after 150 sends by a
  simulated network drop ended `failed` (`ENRICHMENT_INCOMPLETE`) after 128 s; the resumed run
  served those 150 answers from the cache, sent the other 247, sent no answered request again,
  and its summary equals the uninterrupted gate's.
- A workflow that ends without `complete` because the service did not answer (transport errors,
  `SERVICE_UNAVAILABLE`) counts as an interruption and is resumed. One that ends because of the
  method (a failed item with the service answering) or a meter refusal (cap or 1.5 x) ends the
  run: reported as a failed bar, not rerun.
- After a resume, requests sent and spend count every attempt's ledger rows; the summary's time
  is reported per attempt, and the time bar counts as not met cleanly (no rerun to measure it).
- `run` refuses to start once the run is done (`DATA/done`). No second full run, no prompt,
  method or profile change, no loosened bar.

## Judging (subagents on the session's subscription)

Opus 5.5 at effort high, blind: no item says whether it is a control or which layer wrote it.
An item the judge marks `unsure` goes to Fable 5.2 at effort high, whose verdict decides. The
packer asserts every item appears exactly once before a pack is dispatched.

- **Overview sentences**: every published sentence, judged against the original text of the
  sections its evidence names (heading and text, merged subsections included), for "every claim
  supported by this text". Plus **5 controls**.
- **Condensed statements**: the kept condensed statements of every level are the pool; 20 drawn
  with `random.Random(421).sample` (all of them if fewer than 20), each judged against the
  original text of its `origins` sections. Plus **3 controls**. No bar.
- **Layer of an unsupported overview sentence**: its cited statements are recovered from the saved
  reduce request and answer (shown on the gate's output, `evidence-gate.json` `layers`). Its
  cited condensed statements are judged as above, reported apart from the 20: when one of them is
  unsupported in the same way, the condensing layer brought the error in; otherwise the overview
  reduce (and its check) did.
- **Controls**: drawn after the run with seed 421 from the published sentences (and from the 20
  statements), each changed in one place: its first number n to a number not in its evidence
  text, else its first Latin identifier found in its evidence (an API, module or field name) to
  another identifier of the document not in its evidence text. A control is valid only when the
  new value is absent from its evidence text. Controls are shuffled in among the real items.
- **Standalone**: a reader sees only the overview text and writes what the document is and what
  it covers (#401's reader instruction); a matcher sees the document's title, its first page and
  every heading, and two accounts in seeded order: the reader's and #401's reader account of the
  277 KB manual (the control). Pass: own `match`, control `no match`.

Raw outputs stay under `~/kp-data/421`, outside git. Files here carry ids, counts, hashes,
verdicts and the redacted kind and points.
