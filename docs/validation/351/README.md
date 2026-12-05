# #351 Markdown corpus

The corpus for validating `markdown@1` (#352): 20 documents, each a package the platform would
receive (one `main` Markdown file and its attachments at matching relative paths), with 92
distinct images in formats the profile reads plus one SVG. The figures are in
[`stats.md`](stats.md); the gold was labelled on 2026-12-05 as [`gold-plan.md`](gold-plan.md) describes ([Gold](#gold) below).

## Documents

| Origin | Count | Where |
|---|---:|---|
| Prototype (#311's three: the M1 SOP, the English runbook, the Chinese deployment page) | 3 | `corpus/m1-sop`, `corpus/runbook-en`, `corpus/deploy-zh`, copied from tag `prototype/311-markdown-canonical-content` (same sha256 as its manifest) |
| Self-made zh-TW operational documents in enterprise style, semiconductor-process style: recipe tables (pipe and HTML with merged cells), wafer maps, micrograph-like images, process flows, UI mock-up screenshots in zh-TW and English, charts | 7 | `corpus/s01-…` to `corpus/s07-…`; every image drawn by [`make_images.py`](make_images.py); every value invented |
| Public operational documents (Apache-2.0 or CC-BY-4.0), zh-Hans and English, pinned to a commit | 10 | Outside git, in `~/kp-data/markdown-corpus/<id>/`; [`sources.json`](sources.json) has the URL, commit and licence of each, [`manifest.json`](manifest.json) the sha256 of every file |

No company name, product line or real process data appears in any file: the self-made
documents are generic.

## Files

| File | What it is |
|---|---|
| `sources.json` | Hand-written: each document's origin, language, licence, source, package root and `main` path, and the provisional label of each public or prototype image |
| `selfmade-labels.json` | Written by `make_images.py`: the label of each self-made image and its chart sidecar |
| `chart-values/` | The values each self-made chart was drawn from (the chart gold), in `chart_values`' shape |
| `manifest.json` | Written by `corpus.py`: per document its files with sha256, construct counts (pipe tables, HTML tables, HTML blocks, image uses, HTML `<img>`, remote images), edge constructs and images |
| `stats.md` | Written by `corpus.py`: the statistics table, per-document counts and which document covers each edge construct |
| `gold-items.json` | Written by `corpus.py`: one item per distinct image for the gold run to pack |
| `corpus.py`, `test_corpus.py` | The scan, the target check and its self-check |
| `gold.py`, `test_gold.py`, `gold-instruction.md` | The gold run: packing the items into labelling tasks, the instruction each task follows, and the merge with its schema check |

`corpus.py` resolves each Markdown image target by the content specification's §3.2
`source_target` rule and fails if any target names no file or any used image has no label, so
no package fails `ATTACHMENT_MISSING`. It also requires each HTML `<img>` target to name a file,
which the profile does not (an HTML image is not captured): the packages stay complete as an
author would send them. Edge constructs are found
by parsing with markdown-it-py (`commonmark` + `table`, the profile's parser; the installed
4.2.0, not the 4.3.0 #345 will pin), except "table pasted as an image", which comes from the
image's label, so it holds only while the gold keeps that image a `table`. Footnotes and
`$$` formulas are found by pattern outside code blocks; read formats by file extension (every
attachment's extension matches the media type it would be declared with).

## Gold

Labelled on 2026-12-05 by Claude Fable 5.2 at effort `low`: 12 packed tasks (eleven of 8 items, one of 4), each following
[`gold-instruction.md`](gold-instruction.md), merged by `gold.py`. All 92 answers passed the
schema on the first run; no retry pack was needed.

| | |
|---|---|
| Location | `~/kp-data/markdown-corpus/gold/gold.jsonl`, outside git: it transcribes third-party images. `packs/` and `out/` beside it hold what each task was given and answered |
| Format | One JSON line per item of `gold-items.json`, in its order: `doc`, `path`, `sha256`, `has_text`, `transcript`, `figure_type`, `illegible`, `task`, `model`, `effort`. `model` and `effort` are what the tasks were dispatched with, given to the merge; the answers do not carry them |
| sha256 | `6c9f7b5a65be0eb74d05bf0771656a7d3051d992e72a3858ef221968212cf49e` |
| Items | 92: 90 with text, 14 with at least one region marked illegible |
| Chart values | Not in this file: `chart-values/` (11 self-made charts) |

`figure_type` agrees with the provisional label on 88 of 92. The four that differ are the wafer
maps of `s03-wafer-defect-review`, and a person settles them:

| Image | Provisional | Gold label |
|---|---|---|
| `assets/wafermap-center.png` | diagram | chart |
| `assets/wafermap-edge.png` | diagram | chart |
| `assets/wafermap-scratch.png` | diagram | chart |
| `assets/wafermap-legend.png` | diagram | other |

The six values are the method's (`standalone-picture-interpretation`), but its prompt gives the
names without defining them; the one-line definitions in `gold-instruction.md` were written for
this run. Among them, a "map of values" counts as a chart, which decided the three maps, so that
disagreement is about the definition as much as about the images. None of the maps has a
`chart-values/` sidecar: if they stay charts, #352 has no plotted values to score them against.
`has_text` agrees with the provisional flag on all 92 (the two without text are the check and
cross icons of `s01-etch-daily-check`).

Transcript line order is not uniform, and #352's OCR measure must not depend on it: screenshots
are mostly transcribed region by region (header, sidebar, main panel), and chart transcripts mix
axis ticks with the values printed on the marks in the order they stand in the image.
The image labelled `table` (`s04-litho-cd-spc/assets/cd-spec-table.png`) kept that label, so the
edge construct "table pasted as an image" holds.

One machine check was run: for the four charts that print their values on the bars, every
category and value of the sidecar is in the transcript (one category label wraps onto two lines).
Not yet done: the ten items `gold-plan.md` § 2 lists are to be read by a person against the image.

**`figure_type` relabelled by #391 (2026-12-06).** #391 defined the seven values (content
specification §3.3, `map` added). Two blind Fable 5.2 labellers (effort `low`) relabelled all 92
images with those definitions and agreed on every one, so no adjudication was needed; only
`figure_type` changed (`docs/validation/391/label.py relabel-351`). sha256 before
`7aa176b31f0794f93532d5427cfeddbf4994eb2979ac86c193393503fe21f998` (after the main line's
transcript check), after `5403f27e61e8bf906acb2dddce0bc7573c0ba76c352a756e4e5fc7a52c239dc6`; the
replaced file is kept as `gold.jsonl.before-391`. Four labels changed:

| Image | Before | After | Why |
|---|---|---|---|
| `s03-wafer-defect-review/assets/wafermap-center.png` | chart | map | Values on a wafer outline |
| `s03-wafer-defect-review/assets/wafermap-edge.png` | chart | map | Same |
| `s03-wafer-defect-review/assets/wafermap-scratch.png` | chart | map | Same |
| `deploy-zh/assets/routing.png` | diagram | other | One line of text with an arrow, no shapes |

The legend (`wafermap-legend.png`) stays `other`, as the rule for an image of only a legend says.
The provisional labels in `sources.json` and `selfmade-labels.json` now equal the gold, and
`stats.md` counts them. `gold.py merge` rebuilds `gold.jsonl` from `out/` and would undo this
relabel and the transcript corrections: do not rerun it on this folder.

## Rerun

```sh
.venv/bin/python -m pytest docs/validation/351/test_corpus.py
.venv/bin/python docs/validation/351/corpus.py fetch   # once: public documents into ~/kp-data (refuses a non-empty dir)
uv run --no-project --with matplotlib==3.10.3 --with pillow==12.0.0 --with numpy==2.3.4 \
    python docs/validation/351/make_images.py          # only to redraw: fonts differ per machine, so hashes change
.venv/bin/python docs/validation/351/corpus.py check   # every target resolves; manifest, stats, items current
.venv/bin/python -m pytest docs/validation/351/test_gold.py
# gold.py merge rewrote gold.jsonl from out/; since the transcript check and #391 it would undo both
.venv/bin/python docs/validation/391/label.py merge gold-351 ~/kp-data/figure-type-labels/gold-351   # #391's relabel
```

The downloads use a generic User-Agent and fetch only raw files of public repositories at the
pinned commits. Nothing in a downloaded package is executed; the scripts read it as data.
