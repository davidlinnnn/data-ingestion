# #512: the slimmed `canonical-content/v1` over real papers

#512 removed, before any Processing Profile release, `bbox.coord_origin` and `bbox.unit` (every
box is from the bottom-left corner, in points), `table-status`'s `html`, `method_ref.digest`,
`processing.methods[].module_digest`, `processing.runtime_identity`, an enrichment's
`evidence_refs` and `signals`, and the `evidence` artifact kind
([the spec](../../design/knowledge-platform-canonical-content-spec.md) §3, §4, §6, §7). The
Processing Result keeps all of them. Run on 2026-12-09 on a Mac.

## The 21 papers #81 maps

[corpus.py](corpus.py) runs [#81's per-paper check](../81/map_corpus.py) (build, validate, a
dropped body text refused with `COVERAGE` and a dropped manifest entry refused with
`REFERENCE_UNLISTED`) over the 21 Processing Results #233 registered, then reads each content by
path for the removed fields. #81's `evidence.json` of 2026-11-24 is left as recorded.

```sh
.venv/bin/python docs/validation/512/corpus.py ~/archive/research/233-release-rerun/run1 OUT
```

| Reading | Value |
|---|---|
| Papers mapped and valid | 21 of 21 |
| Negative controls refused with their check | 42 of 42 |
| Removed fields found at their paths | none, in every paper; the scan's own controls (a field added back, a box left top-left) each found, in every paper |
| Blocks and enrichments per paper | equal to #81's record |
| Delivered boxes | 12611, none with `t` not above `b` |
| Input boxes docling gave from the top left | 0 (docling gives this corpus from the bottom left) |
| The Processing Result still holds | every method's `module_digest`, `runtime_identity` and `method_ref.digest`, in every paper; 851 items with signals, 389 with evidence files, 159 `table-status` with `html` |

Per paper in [corpus.json](corpus.json).

**One input adapted.** #233's summaries predate `overview_text` (#383), which today's `SCHEMA`
requires, so untouched `dev` (`77b9d192`) refuses all 21 at `enrichments.N.content.overview_text`
too. corpus.py gives each the value the document-summary method writes now (`joined()` of its
overview sentences) before mapping, and counts them: 21.

Since no paper of this corpus has a top-left box, the top-left turn is held by a unit test
(`tests/test_canonical_mapping.py`: a top edge of 220.2 on a 792-point page is delivered as
`t` 571.8).

## The controls and the fixtures

- Each removed field, added back to valid content, fails `SCHEMA` at that field
  (`test_a_removed_field_added_back_fails_the_schema_check_at_that_field`), and so does a
  manifest entry of kind `evidence`. Before the change, each control's value, set alone on
  content the old build made, passed the old `check_content` and `validate`
  ([old_controls.py](old_controls.py), output in [old_controls.txt](old_controls.txt), run on
  `77b9d192`), as did the three hand-written contents.
- `SCHEMA` refuses a box whose `t` is below its `b`, so a box left from the top left fails; a
  zero-height box passes. None of the 12611 corpus boxes is refused.
- `tests/fixtures/pptx-content/`: each of the 33 `bbox` is the slide height (540) minus the old
  value, `l` and `r` unchanged; apart from the removed fields nothing else in the two files
  changed (checked against `origin/dev`).
- The read route answers a table crop that is stored under its item but on no manifest as it
  answers a reference never stored: `404 ARTIFACT_NOT_FOUND`, the object never opened
  (`tests/admission/test_content_read.py`).
