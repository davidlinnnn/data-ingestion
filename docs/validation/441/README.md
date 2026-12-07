# #441 Document Summary: no request over the size bound, and a bound on condensing levels

`document-summary@3` (shared by the PDF and Markdown profiles, neither released; the version
stays 3) now enforces two limits:

- **No request over the bound is sent.** `REQUEST_SIZE` (52,000 `size()`, 20,000 tokens x 2.6
  English characters a token, #370) was stated only in `GROUP_SIZE`'s comment before. Every
  request of `chunk()` and `overview()` passes `_bounded()`. If the prompt is larger, the request
  is not sent and the summary fails with `NoAnswer("REQUEST_SIZE_EXCEEDED")`. The stage already
  registers that as a `failed` outcome: the item is reused, and `finalize` fails the request
  `ENRICHMENT_INCOMPLETE`, category `method`, not retryable. The guide and the second opening are
  normally optional requests whose failure leaves the summary going (#401). This failure ends the
  summary for them too.
- **Condensing runs at most one level past the plan.** `_reduction()` now returns its level
  count with its requests. `condensed()` takes that count, computed by `_overview_reduction()` /
  `_section_reduction()` from the same prefixes and empty request that `planned()` uses, and runs
  at most `EXTRA_LEVELS` (1) more levels (the main line's ruling, below). If a level past those is
  needed, the summary fails with the same reason, before that level's requests are sent.

The reason is new and shared by both causes. Summary failure reasons are listed only in code:
the package's `overview()` docstring and the stage's `run_chunk()` docstring. Both now name it.
The content specification's Document Summary passage states the rule (independent review at the
end).

No model was called. Every figure below is offline, over the DEV fake of the summary model
(`tests/summary.py`).

## The ticket's table ([maps.py](maps.py) `table`)

The four Markdown documents are parsed by the Markdown parse stage and summarized by
`run_method()` over the fake. The columns are: the map requests `chunk()` would build from
`excerpt()`, the largest of them, `planned()`, then what the summary did and the largest request
it sent.

| Document | Map requests | Largest map request | Planned chunk / overview requests | Outcome | Requests sent | Largest sent |
|---|---|---|---|---|---|---|
| normal, 30 sections | 5 | 8,869 | 95 / 21 | success | 42 | 8,869 |
| 60k paragraph then `---` (a setext heading) | 6 | 124,668 | 103 / 1,044 | failed REQUEST_SIZE_EXCEEDED | 0 | 0 |
| 60k-character title | 5 | 68,863 | 95 / 951 | failed REQUEST_SIZE_EXCEEDED | 0 | 0 |
| 7,000 section + 100 sections, 500-character headings | 1 | 113,002 | 12 / 21 | failed REQUEST_SIZE_EXCEEDED | 0 | 0 |

`run_method()` runs the chunks one after another and stops at the first exception, so it sends
nothing for the last three rows. In the stage each chunk Activity runs on its own. A chunk whose
map fits still sends its requests (all within the bound), and the one that does not records
`{"failed": "REQUEST_SIZE_EXCEEDED"}`. The overview then registers the failed outcome without a
request.

The planned requests are unchanged: the plan still counts the long heading or title in every
reduce line. These documents now fail at their first oversized request, but their budget is
still computed from that plan.

Tests (`tests/stages/test_enrich_summary.py`):

- `test_a_document_inside_the_bound_sends_the_requests_hashed_before_441`: the first row's shape
  (as a docling document, so it does not depend on the Markdown parser). Its 43 requests, its
  output and its record are hashed before the change, and the hashes hold.
- `test_a_request_over_the_bound_is_never_sent_and_the_summary_fails[long heading, long title,
  many long headings]`: the last three rows. Each raises `REQUEST_SIZE_EXCEEDED` and sends no
  request over `REQUEST_SIZE`.
- `test_a_request_over_the_bound_registers_a_failed_outcome_that_is_not_retried`: through the
  stage, the outcome is `failed` with `REQUEST_SIZE_EXCEEDED`, nothing is sent, and finalize's
  failure is not retryable.
- `test_a_guide_or_opening_over_the_bound_fails_the_summary_too[guide, opening]`.
- `test_condensing_stops_at_the_planned_levels_and_fails_the_summary`: a fake whose condensing
  reduce keeps its statements' text less one character (joined without spaces, so every level is
  smaller and only the level bound stops it). The run stops after exactly the levels
  `_overview_reduction()` counts plus `EXTRA_LEVELS` (1 + 1 for this shape), sends no last
  reduce, and the outcome is `REQUEST_SIZE_EXCEEDED`.
- `test_sentences_longer_than_planned_condense_one_level_past_the_plan[1]`: 11 sections of 8
  sentences of size 470. The plan counts 0 levels (88 statements at 403 fit one reduce), and at
  470 they need one. The summary condenses one level and succeeds. Its 40 requests and its record
  match the hashes taken on the code before #441. `[0]`, the control: with `EXTRA_LEVELS` 0 the
  same document fails `REQUEST_SIZE_EXCEEDED`.
- Negative controls, run by hand:
  - With `REQUEST_SIZE` raised to 10⁹ and the level check moved two levels later, the tests that
    assert the failure fail. The level test then sees 4 levels instead of 2.
  - With `_optional()` letting the reason through, the guide and opening tests fail.

With the ordinary fake, levels and requests are as before. The pinned request hashes
(`test_the_requests_are_those_hashed_before_372`, `..._hashed_at_weight_4_5`, `..._before_373`,
`..._before_383`, `test_a_reduce_of_up_to_200_statements_and_its_verify_are_unchanged`,
`test_condensing_groups_send_383s_request_word_for_word`) all pass unchanged. So do the condensing
tests (`test_more_than_200_statements_are_condensed_200_at_a_time`, one level, and
`test_condensing_repeats_until_a_reduce_takes_at_most_200_and_keeps_origins`, two) and the
planned-bound tests.

## The check does not fire on measured data

- **#402's ten 5 MB shapes, plus "mixed" and "short"**
  ([`../402/shapes.py`](../402/shapes.py) `one` and `every`): every row is byte-identical to
  #402's committed `shapes-one.txt` and `shapes-every.txt`, with no request blocked. The script's
  negative control unbounds the full-text check to produce an oversized request on purpose. It
  now also raises `REQUEST_SIZE` for that run, since the new check would otherwise refuse to send
  the request the control exists to see.
- **Corpora** ([maps.py](maps.py) `corpora`): the largest map request rebuilt for each document,
  from sources outside git (only numbers here).

  | Corpus | Documents | Map requests | Largest map request |
  |---|---|---|---|
  | #351 corpus | 20 | 23 | 9,204 |
  | #401 unseen texts and candidates | 21 | 46 | 10,722 |
  | #401 self-made m01-m05 | 5 | 5 | 4,337 |
  | #401 manual (#375 item 4) | 1 | 33 | 10,324 |
  | #421 document | 1 | 47 | 12,414 |
  | 20 papers + W2, sections stored by #233's run | 21 | 175 | 16,954 |
  | 20 papers + W2, sections stored by #199's run | 21 | 176 | 16,954 |

  The stored sections documents come from an older summary version. Their sections are kept,
  and their targets and chunks are rebuilt with today's `section_target()` and `chunked()`. The
  largest PDF heading, 2,948 in paper 20 (an example box the layout model labelled a heading),
  is in that paper's map outlines, and its largest map is 16,954. The saved requests of #401
  (406, largest 26,814) and #421 (427, largest 37,036) were measured by the main line.

## The level bound on real runs, and where it can bind

`_reduction()` counts every statement as `SENTENCE_SIZE` (403) after the longest prefix, and it
counts every planned sentence. The two real runs that condensed agree with their plans:

- #421's document plans 1 overview level (318 planned sentences) and condensed 1 on the DEV
  model. Its three condensing reduces listed 98, 111 and 106 statements, with mean statement
  sizes 317, 280 and 292 (the largest 757) against the 403 planned.
- #375's manual (#401's "manual") plans 1 level and condensed 1 (#375 item 4's stored record).
  No other stored run condensed: #375's other items (one split section's statements, 0 levels),
  #401's saved requests and the 20 papers. So no measured run needed more levels than its plan.

`SENTENCE_SIZE` is an average. A bound equal to the plan failed documents whose real sentences
run longer, at a level boundary, for the life of the method version. The spec review's probe:
88 statements plan 0 levels, fit one reduce at 403 a statement, but need a level at 470. The
code before #441 condensed that extra level. So the main line ruled (2026-12-07, in the ticket)
that the bound is the plan's levels plus one (`EXTRA_LEVELS`). The overview may then send the
requests of one level more than `planned()` counts, and the request cap has room for that. The
boundary test above keeps that document's requests byte-identical to before.

## Not changed (the ticket's 不在本票)

- Headings are not truncated, chunks are not re-packed by request size, and `_fits` does not
  count headings. A document past the bound now fails with a named reason. Whether it should
  instead be summarized with headings shortened is a product question for the main line.
- A repair that returns the original sentence unchanged and passes its second verify is still
  published as rewritten (noted only).

## Rerun

```sh
PYTHONPATH=. uv run --frozen python docs/validation/441/maps.py          # the ticket's table
PYTHONPATH=. uv run --frozen python docs/validation/441/maps.py corpora  # needs the corpora
PYTHONPATH=. uv run --frozen python docs/validation/402/shapes.py one    # and every
```

`maps.py` imports `summary_document` from `kp_canonicalization.stages.markdown`, where it is at
this commit (#440 moves it).

## Independent review of the specification change

One fresh-context reviewer (`docs/agents/doc-review.md`) read the content-specification hunk
against the code, #441 and the rulings. It found no conflict with a ruling, one major finding
and five minor ones. All six were fixed in the passage:

1. Major: a Source or operator sees `ENRICHMENT_INCOMPLETE`, not the size reason. The passage
   now says so, and says where the reason is (the item's outcome, `item_outcomes`).
2. "Condensing steps" read like requests. It is now "levels", with what a level is.
3. "Registered like any other failed answer" was wrong: no request was sent, and the guide and
   second opening do not register their other failures. The passage now says the outcome is
   registered unlike `SERVICE_UNAVAILABLE`, and that it ends the summary for the guide and the
   second opening too.
4. "Gets no summary" understated the effect. It is now "no summary and so no Canonical content".
5. No way out was named. It is now "a document within the bound (a new submission), or a new
   method version".
6. The first attempt can still end retryable while another chunk is `SERVICE_UNAVAILABLE`. The
   passage now says "once every chunk has been answered".

### Second review, after the plus-one ruling

A second fresh reviewer read the passage as changed for the plus-one ruling. It found 1 major
finding and 5 minor ones.

Fixed in the passage:

- (major) The passage named a way out for the Source but not what the Source sees. It now says
  the Source sees only `ENRICHMENT_INCOMPLETE` with the fixed platform message, and that the
  platform owner reads the reason in the outcome record and `item_outcomes`.
- The reason can be another request's, when that one failed first.
- Each condensing (the overview's, a split section's) has its own plan count.
- "Request" is now "model request" where the passage means one.
- The extra level is worded as allowing for statements longer than the average.

Not taken:

- "The error block names the first failed item". The passage no longer says what the error
  block names, because whether `metadata.item_id` reaches the Source was not checked.
- An optional row in the persistence scenarios table. That table is a Design result.
- An optional `ENRICHMENT_INCOMPLETE` entry in §6.

Whether the reason itself should reach the Source is a product question for the main line.
