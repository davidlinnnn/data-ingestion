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
- **Condensing runs at most the planned levels.** `_reduction()` now returns its level count with
  its requests. `condensed()` takes that count, computed by `_overview_reduction()` /
  `_section_reduction()` from the same prefixes and empty request that `planned()` uses. If one
  more level is needed after that many, the summary fails with the same reason, before the
  level's requests are sent.

The reason is new and shared by both causes. Summary failure reasons are listed only in code:
the package's `overview()` docstring and the stage's `run_chunk()` docstring. Both now name it.
The content specification's Document Summary passage states the rule (independent review below).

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
  reduce keeps its statements' text less one character. The run stops after exactly the levels
  `_overview_reduction()` counts (1 for this shape) and sends no last reduce. Its overview
  requests stay within `planned()`, and the outcome is `REQUEST_SIZE_EXCEEDED`.
- Negative controls, run by hand: with `REQUEST_SIZE` raised to 10⁹ and the level check moved
  to `limit + 3`, the four tests above that assert the failure fail. With `_optional()` letting
  the reason through, the guide and opening tests fail.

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
