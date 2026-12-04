# #351 Markdown corpus

The corpus for validating `markdown@1` (#352): 20 documents, each a package the platform would
receive (one `main` Markdown file and its attachments at matching relative paths), with 92
distinct images in formats the profile reads plus one SVG. The figures are in
[`stats.md`](stats.md); the gold is planned in [`gold-plan.md`](gold-plan.md) and not yet made.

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

## Rerun

```sh
.venv/bin/python -m pytest docs/validation/351/test_corpus.py
.venv/bin/python docs/validation/351/corpus.py fetch   # once: public documents into ~/kp-data (refuses a non-empty dir)
uv run --no-project --with matplotlib==3.10.3 --with pillow==12.0.0 --with numpy==2.3.4 \
    python docs/validation/351/make_images.py          # only to redraw: fonts differ per machine, so hashes change
.venv/bin/python docs/validation/351/corpus.py check   # every target resolves; manifest, stats, items current
```

The downloads use a generic User-Agent and fetch only raw files of public repositories at the
pinned commits. Nothing in a downloaded package is executed; the scripts read it as data.
