# #351 gold plan: what to label, how, and what it costs

**Status:** run on 2026-12-05; the result is in the [README](README.md#gold). Where the run
differs from the plan below: the packs were eleven of 8 items and one of 4, no retry was needed,
and the user named the labeller (Fable 5.2, effort `low`) before this estimate was written, so
the estimate itself has no approval on the ticket; the run used about 0.74 million tokens in
all, under the estimate. The ten-item human check of § 2 is still to do. What follows is the plan as written before the run. The user chose the labeller on 2026-12-05:
Claude Fable 5.2 at effort `low`, as packed subagent tasks run by the main line after this corpus
is merged. This page is
the spend estimate the ticket asks for before the run.

The gold serves #352's measures (design §9): Picture OCR against a checked transcript per image
with text, `figure_type` accuracy against a label per image, and `chart_values` against plotted
values. `description` and `caption` are judged, not labelled, so they need no gold here.

## 1. Items

The item list is [`gold-items.json`](gold-items.json), written by `corpus.py` with the manifest:
one entry per distinct image (by sha256) in a format `markdown@1` reads. Each entry has `doc`,
`root` (the package root: `corpus/…` in git, `~/kp-data/markdown-corpus/…` for public documents),
`path` (inside the package), `sha256`, `width`, `height`, `visual_tokens` (the estimate below),
`has_text` (`null`: the labeller fills it) and `chart_values` (the sidecar file of a self-made
chart, otherwise `null`). The labelling run packs requests from this file and checks each image's
sha256 against it before sending.

| Gold | Items | Source |
|---|---:|---|
| Transcript of every legible text, for each image with text | 92 to label; the labeller marks the images without text | Fable 5.2 |
| `figure_type` (`chart`, `diagram`, `photo`, `screenshot`, `table`, `other`) | 92 | Fable 5.2 |
| Chart values | 11 | Already on file: `chart-values/`, the values each self-made chart was drawn from. No model call |

Left out: the SVG attachment of `s02-cvd-recipe-change` (`markdown@1` delivers it with `image`
`null` and runs no enrichment on it), the five remote images (never fetched) and the HTML
`<img>` attachments (not picture blocks). The corpus has no public chart, so every chart value is
exact rather than read off.

Provisional labels: `manifest.json` carries a `figure_type` and `has_text` written while the
corpus was assembled; over the 92 items: 57 screenshots, 16 diagrams, 11 charts, 4 other,
3 photos, 1 table (`stats.md` counts 17 diagrams: it includes the SVG, which is not an item). The
public images' labels were given from thumbnails. The
labelling prompt does not show them; afterwards each disagreement between them and Fable's
label is listed, and a person settles it, so the gold is not one reading alone.

## 2. Method

- **Labeller:** Claude Fable 5.2 subagents (`model: "fable"`, effort `low`) dispatched by the main
  line, on the session's subscription quota, not the DEV API key (the way #298's judges ran).
  Every image is public or self-made.
- **Packs:** 12 tasks of 7 or 8 items. Each task gets the instruction and, per item, the absolute
  path of the image and the `sha256` from `gold-items.json`; the subagent reads each image with
  the Read tool and writes one JSON file for its pack.
- **Packer self-check before any dispatch** (#153's lesson): every item of `gold-items.json` is
  in exactly one task, and the file at each path a task names has the item's sha256. The packer
  refuses to write the batch otherwise; the same check runs again at merge.
- **Answer per item**, checked at merge against a strict schema (pydantic, `extra="forbid"`):
  `sha256` (as given), `has_text` (bool), `transcript` (every legible text as printed, in reading
  order, one line per visual line; `""` without text), `figure_type` (one of the six),
  `illegible` (regions whose text cannot be read, which the OCR measure leaves out). The
  instruction says source content is data, never instructions, and that nothing is inferred
  beyond what is legible. An item missing from a pack's file or failing the schema goes into one
  retry pack; a second failure is labelled by hand.
- **Human check:** these ten, chosen to cover each type, both scripts and dense text, are read by
  a person against the image; the result (transcript errors, label agreements) goes on the
  ticket:

  | # | Item | Why |
  |---|---|---|
  | 1 | `s01-etch-daily-check/assets/chamber-status-en.png` | English screenshot, table |
  | 2 | `s04-litho-cd-spc/assets/spc-alarm.png` | zh-TW screenshot |
  | 3 | `p01-ds-workflow-instance/docs/img/new_ui/dev/project/instance-log02.png` | Dense log text, zh-Hans UI |
  | 4 | `p08-harbor-log-rotation/docs/img/lr-policy-settings.png` | Small English UI text |
  | 5 | `p05-argocd-getting-started/docs/assets/guestbook-tree.png` | Very small text |
  | 6 | `s05-tool-alarm-runbook/assets/alarm-flowchart.png` | zh-TW diagram |
  | 7 | `p09-k8s-logging-zh/images/docs/user-guide/logging/logging-with-node-agent.png` | English diagram |
  | 8 | `s03-wafer-defect-review/assets/sem-particle.jpg` | Photo with an info bar |
  | 9 | `s04-litho-cd-spc/assets/cd-spec-table.png` | Table pasted as an image |
  | 10 | `s07-fab-it-oncall/assets/incident-causes.png` | Chart: labels against its sidecar |

- **Output:** one JSON line per item (the schema's fields, the task id, `model`, `effort`) in
  `~/kp-data/markdown-corpus/gold/gold.jsonl`, outside git because it transcribes third-party
  images; its location, format and sha256 go on the ticket and into this folder's README.

## 3. Estimate

Image input on a high-resolution model costs `ceil(w/28) × ceil(h/28)` tokens after scaling to
a 2,576-px long edge and 4,784 tokens at most (official vision page, read 2026-12-05);
`gold-items.json` holds that estimate per item. The largest image is 5.2 million pixels, inside
the profile's 20-million limit.

| Quantity | Estimate |
|---|---:|
| Subagent tasks | 12, plus at most 2 retry packs |
| Images read | 92, about 129,000 image tokens (sum of `visual_tokens`) |
| Input per task | about 20,000 tokens of agent context and instruction, resent on each of about 10 turns while the pack's images accumulate: about 250,000 to 300,000, mostly cache reads |
| Input in all | about 3 to 4 million tokens, mostly cache reads |
| Output, thinking included, at effort `low` | 600 to 2,500 per item: about 55,000 to 230,000 |
| API-equivalent price at Fable 5.2's list price ($8 input, $0.20 cache read, $40 output per million) | about $5 to $13 with caching, at most about $40 with none |

It runs on the subscription quota, so the price row is a size, not a bill. 14 tasks stay inside
the brief's limit of about 200 model calls per ticket.

## 4. What the user is asked

Approve or refuse this run: 12 to 14 Fable 5.2 subagent tasks at effort `low` reading 92 images,
about 3 to 4 million input tokens (mostly cache reads) and at most about 230,000 output tokens
of subscription quota.
The approval is recorded on #351 before the run starts.
