# #391 `figure_type` definitions: held-out check and relabels

#391 gave each `figure_type` value a one-sentence definition, added `map`, and wrote boundary
rules. The same words are in both Picture Interpretation packages (`DEFINITIONS`, `RULES`,
`FIGURE_TYPE_TEXT`) and in the content specification §3.3; `tests/test_figure_types.py` holds the
three equal. No DEV model was called. Every label below comes from Claude subagents on the
session's subscription: Fable 5.2 at effort `low` for the labellers, as #351's gold. An
effort-`high` adjudicator was planned for disagreements, but there were none.

## Order of work (the commits are the evidence)

| Step | Commit | What |
|---|---|---|
| a | `4bc9608e` | Definitions and boundary rules committed |
| b | — | A subagent that never saw the definitions made two batches (A: 40 images, B: 39) from the category names and the ticket's list of boundary cases only |
| c | `0b787b73` | [`heldout.json`](heldout.json): batch A with each image's expected label, committed before any labeller ran |
| d | — | Two labellers, each given the definitions and the images only, in packs from `label.py pack` (every item in exactly one pack; each copy's sha256 equal to the list's, checked again at merge). The images are copied under their sha256, so a file name tells a labeller nothing |
| e | — | One round. No definition changed, so batch B was never opened or labelled |

The commit after `4bc9608e` that changed the spec and `parse` (`747ddbc2`, after the independent
review) left the definitions and the prompts as they were.

## Held-out batch A

40 images: 15 public (Wikimedia Commons; URLs, licence and sha256 in `heldout.json`, the author on each page)
and 25 self-made by [`draw.py`](draw.py). Every category has at least 4 and every boundary case
at least 1. The files are outside git, under `~/kp-data/figure-type-heldout/`.

| Labeller | Agrees with the expected label | Boundary images |
|---|---:|---:|
| labeller-1 (new definitions) | 40/40 | 19/19 |
| labeller-2 (new definitions) | 40/40 | 19/19 |
| Control: #351's one-line definitions | 33/40 | 14/19 |

The labellers return only a type, so boundary case 7 (a map has no chart values) is checked here
only as a map with a printed value in each die (a09); the empty `chart_values` itself is
`test_a_map_has_no_chart_values`. Only one of the four map boundary images is a wafer (a01; the
floor plan is a25), so the wafer half rests on few images, with the three wafer maps of #351's
gold below.

The bar was 90% per labeller with every boundary image right for both; both labellers meet it.
The control's 7 misses are the 7 maps, all labelled `chart`, 5 of them boundary images (the map halves of cases 1 and 2, and case 7).
The old definitions have no `map` and count a "map of values" as a chart, so the control could not
get these right. On the other 33 images, the boundary images among them included, it agrees with
the expected label every time. Per-image table: [`results/heldout-a-score.md`](results/heldout-a-score.md).

## #351's gold relabelled

Two labellers relabelled all 92 images and agreed on all of them. Only `figure_type` changed, in
4 lines: the three wafer maps from `chart` to `map`, and `deploy-zh/assets/routing.png` (one
line of text with an arrow) from `diagram` to `other`. The legend stays `other`. sha256 before
`7aa176b3…f998`, after `5403f27e…9dc6`; details in the
[#351 README](../351/README.md#gold).

## #80's picture gold labelled

The 18 images of #84's picture gold that #80's t4 accuracy harness uses. The other 11 records
are controls, scans and a personal document, which t4 never sends, so they were not sent to a
labeller either. Two labellers agreed on all 18: 8 `other`, 6 `chart`, 4 `diagram`. The labels
are in `figure-type-labels-391.json`, beside `image-gold.json` in #84's evaluator folder (outside
git, sha256 `d27afe5482c3cbf4b5a81536dd991fb820a1c0b3682001932af5299582dc1cd3`), with a copy in
[`results/pdf-80-figure-types.json`](results/pdf-80-figure-types.json). The answers recorded on
the old prompt in t4's `targets.json` give the same type on all 18.

## Spend

Subagent token totals as the harness reported them:

| Task | Agents | Tokens |
|---|---:|---:|
| Held-out batches, collector (default model) | 1 | 362,592 at its last interim notice, then 64,078 at its final one |
| Held-out labellers | 4 | 379,668 |
| Control, old definitions | 2 | 189,667 |
| #351 relabel | 8 | 675,706 |
| PDF labels | 2 | 106,730 |
| Adjudicator | 0 | 0 |
| Independent review of the Contract change | 1 | 94,243 |

## Limits

- The labellers are the same model, at the same effort, as #351's gold labeller, so their
  agreement with each other is correlated and is no independent truth.
- The held-out batch measures the definitions as read by a Claude labeller, not by the DEV VLM
  that the methods call. #352 (Markdown) and #137 (PDF) measure the method.
- Three of the four map boundary images are precipitation or heat maps of a geographic region,
  so that case has little variety. The SEM images for the scale-bar case are one synthetic and
  one real.

## Rerun

```sh
.venv/bin/python -m pytest docs/validation/391/test_label.py
R=~/kp-data/figure-type-labels
.venv/bin/python docs/validation/391/label.py pack heldout-a $R/heldout-a --size 20   # also: --old, gold-351, pdf-80
# one Fable `low` subagent per pack: RUN/INSTRUCTION.md, packs/pack-NN.json -> out/labeller-K/pack-NN.json
.venv/bin/python docs/validation/391/label.py merge heldout-a $R/heldout-a
.venv/bin/python docs/validation/391/label.py score $R/heldout-a $R/heldout-a-old
.venv/bin/python docs/validation/391/label.py disputes $R/gold-351   # then the adjudicator, if any
```
