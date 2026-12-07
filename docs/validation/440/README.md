# #440: markdown@1 input-handling defects and the freeze boundary

**Verdict: every row of #440's table now ends as its "should" column, 50,000 random documents
validate with every word delivered or fail as declared, and the parse record and summary input
of the 36 measured Markdown documents are byte-identical to `dev`'s before the change.** No model
call was made.

## Measured results still stand

[`compare.py`](compare.py) runs each document through the real `run_prepare` and `run_parse`
of the draft `markdown@1` and keeps `parse.json` (the reuse key after `items/` replaced by
`KEY`; every content sha256 kept) and `summary-input.json` outside git. It ran on the untouched
tree (`origin/dev` at `e1fb68d4`) and after the change; [corpus.md](corpus.md) has the digests:
**36 of 36 identical**.

| Set | Documents | Where the source is |
|---|---|---|
| #351 | 20 | 10 in git (`docs/validation/351/corpus/`), 10 public outside git |
| #401 | its 32 Markdown sources: the 17 of #351 above it shares (`p01`–`p10`, `s01`–`s07`), #375's manual, `m01`–`m05` (in git), `u06`–`u11` and `l01`–`l03` | outside git, except the self-made ones |
| #421 | `oh-telephony-kit` | outside git |

#401's other 8 documents are PDF papers, which markdown-parse never reads. `u11` names images
#401 did not fetch, so the stage fails it `ATTACHMENT_MISSING` both times; its row compares the
method's own parsed document and summary input. The pinned request hashes of
`tests/stages/test_enrich_summary.py` pass unchanged.

Rerun:

```sh
.venv/bin/python docs/validation/440/compare.py run OUT_BEFORE   # on the tree before
.venv/bin/python docs/validation/440/compare.py run OUT_AFTER    # on the tree after
.venv/bin/python docs/validation/440/compare.py diff OUT_BEFORE OUT_AFTER docs/validation/440/corpus.md
```

## Random documents

`tests/test_markdown_fuzz.py`: seed 440, 50,000 documents of 1 to 30 atoms through
markdown-parse, the mapper's `build` and `validate`. The alphabet is the review's (seed 1,
20,000) plus white space `str.strip` removes (U+00A0, U+3000, U+2028, U+0085, `\x0b`, `\x0c`),
nesting of 10 to 101 containers, tabs before and after quote markers, front matter's forms
(`---` closed by `---` or `...`, `---|`, unclosed) and link definitions, and unique sentinel
words. A document passes when validate passes and every sentinel is said by a block holding
its line (`text`, `markdown`, `alt`, `title`, `source_target` or a grid cell) or lies in an
omitted range, or when it fails `NESTING_LIMIT_EXCEEDED`; any other outcome or exception fails.

| Seed | Documents | Passed | `NESTING_LIMIT_EXCEEDED` | Other |
|---|---|---|---|---|
| 440 (the test) | 50,000 | 43,494 | 6,506 | 0 |
| 1 | 50,000 | 43,411 | 6,589 | 0 |
| 2 | 50,000 | 43,312 | 6,688 | 0 |
| 3 | 50,000 | 43,318 | 6,682 | 0 |

Negative control (in the test file): with markdown-it's default cap of 20 the sentinel check
reports lost words on 2,000 documents, which a line check passes. Along the way the check found
five more inputs of the ticket's classes, now fixed and pinned in
`tests/test_markdown_mapping.py` (`REVIEW_INPUTS`): a white space line opening a paragraph or a
list item's first paragraph, a line markdown-it keeps but `str.strip` blanks (U+0085), and a tab
before a quote marker or after a third nested one. The review's own fuzz now reports no failure.

Front matter now opens only on a first line of dashes, as the ticket's ruling reads: `--- x` on
line 1 opened front matter on `dev` (a test pinned it) and is now ordinary text. None of the 36
measured documents starts so. The counts above are after that change.

## Timings (laptop)

| Path | Before | After | Bar |
|---|---|---|---|
| Parse, 25,000 link definitions (588 KB) | 7.43 s | 0.32 s | |
| Parse, 50,000 link definitions (1.2 MB) | | 0.60 s | ≤ 5 s |
| Mapper's target loop, one image used 2,000 times, 5 enrichments | 53.6 s | | |
| Mapper `build`, one image used 5,000 times, 5 enrichments | | 0.004 s (with `validate` 0.056 s) | ≤ 2 s |

The tests `test_row_6_link_definitions_parse_in_linear_time` and
`test_one_image_used_5000_times_maps_and_validates_within_two_seconds` hold both bars.

Not in the ticket, measured while choosing where the cap applies: at the inline default cap
of 20, 2 MB of `[` in one paragraph parses in 9 s and 2 MB of `![` in 14 s (62 s and 125 s had
the cap been raised for inline rules too, so it was not).
