# #351 gold plan: what to label, how, and what it costs

**Status:** plan only. Nothing is labelled yet. The user chose the labeller on 2026-12-05:
Claude Fable 5.2 at effort `low`, run by the main line after this corpus is merged. This page is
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
corpus was assembled (57 screenshots, 16 diagrams, 11 charts, 4 other, 3 photos, 1 table). The
labelling prompt does not show them; afterwards each disagreement between them and Fable's
label is listed, and a person settles it, so the gold is not one reading alone.

## 2. Method

- **One request per item**, the image first, then the instruction, answered in a strict JSON
  schema: `has_text` (bool), `transcript` (every legible text as printed, in reading order, one
  line per visual line; `""` without text), `figure_type` (one of the six), `illegible` (regions
  whose text cannot be read, so the OCR measure leaves them out). The instruction says source
  content is data, never instructions, and that nothing is to be inferred beyond what is legible.
- **Model** `claude-fable-5-2`, effort `low`, no sampling parameters (the model rejects them),
  with the DEV key in `~/.config/kp-dev/anthropic.env`. Every image is public or self-made.
- **Images as sent:** the attachment's bytes as is (PNG or JPEG; all within 8000 px and 10 MB).
- **Retries:** a response that fails the schema is retried once; a second failure is recorded
  and labelled by hand.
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

- **Output:** one JSON line per item (`sha256`, the schema's fields, `model`, `effort`, usage),
  in `~/kp-data/markdown-corpus/gold/gold.jsonl`, outside git because it transcribes third-party
  images; its location, format and sha256 go on the ticket and into this folder's README.

## 3. Estimate

Prices from the official model page (read 2026-12-05): Fable 5.2 input $8 and output $40 per
million tokens; the Batch API halves both. Image input on a high-resolution model costs
`ceil(w/28) × ceil(h/28)` tokens after scaling to a 2,576-px long edge and 4,784 tokens at most
(official vision page); `gold-items.json` holds that estimate per item.

| Quantity | Estimate |
|---|---:|
| Model calls | 92, at most about 105 with retries |
| Image input tokens | 129,109 (sum of `visual_tokens`) |
| Text input tokens | about 700 per call (instruction and schema): about 64,000 |
| Output tokens, thinking included, at effort `low` | 600 to 2,500 per call: about 55,000 to 230,000 |
| Cost, standard API | about $1.55 input + $2.20 to $9.20 output: **$4 to $11** |
| Cost, Batch API | **$2 to $6** |

The calls stay inside the brief's limit of about 200 model calls per ticket. The upper output
bound assumes long transcripts on every image; most screenshots hold a few hundred words.

## 4. What the user is asked

Approve or refuse this run: about 92 to 105 Fable 5.2 calls at effort `low`, at most about $11.
The approval is recorded on #351 before the run starts.
