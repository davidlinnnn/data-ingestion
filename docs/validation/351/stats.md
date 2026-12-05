# #351 corpus statistics

Written by `corpus.py` from `manifest.json`; do not edit by hand. `figure_type` is the
label in `sources.json` and `selfmade-labels.json`, equal to the gold since #391's relabel.

| Measure | Value |
|---|---|
| Documents | 20 (prototype 3, public 10, self-made 7) |
| Distinct images (attachments a Markdown image uses, by sha256) | 93 |
| … with text | 91 |
| … in a format `markdown@1` does not read (SVG) | 1 |
| Markdown image uses (attachments) | 103 |
| Remote images (not captured) | 7 |
| HTML `<img>` | 5 |
| `figure_type` chart | 11 |
| `figure_type` diagram | 12 |
| `figure_type` map | 3 |
| `figure_type` other | 6 |
| `figure_type` photo | 3 |
| `figure_type` screenshot | 57 |
| `figure_type` table | 1 |
| Charts with plotted values on file | 11 |
| HTML tables / all tables | 3 / 18 = 16.7 % |
| HTML images / all images (image occurrences: Markdown uses, remote and HTML `<img>`) | 5 / 115 = 4.3 % |

## Per document

| Document | Origin | Language | Pipe tables | HTML tables | Image uses | Distinct images | HTML `<img>` | Remote |
|---|---|---|---:|---:|---:|---:|---:|---:|
| m1-sop | prototype | zh-TW | 0 | 0 | 2 | 1 | 0 | 0 |
| runbook-en | prototype | en | 1 | 0 | 0 | 0 | 0 | 1 |
| deploy-zh | prototype | zh-TW | 1 | 0 | 1 | 1 | 0 | 0 |
| s01-etch-daily-check | self-made | zh-TW | 2 | 0 | 14 | 7 | 0 | 0 |
| s02-cvd-recipe-change | self-made | zh-TW | 0 | 2 | 6 | 6 | 1 | 0 |
| s03-wafer-defect-review | self-made | zh-TW | 2 | 0 | 12 | 11 | 0 | 0 |
| s04-litho-cd-spc | self-made | zh-TW | 1 | 0 | 7 | 7 | 0 | 1 |
| s05-tool-alarm-runbook | self-made | zh-TW | 1 | 0 | 6 | 6 | 0 | 0 |
| s06-lot-hold-release | self-made | zh-TW | 1 | 1 | 5 | 5 | 0 | 0 |
| s07-fab-it-oncall | self-made | zh-TW | 1 | 0 | 7 | 7 | 0 | 0 |
| p01-ds-workflow-instance | public | zh-Hans | 0 | 0 | 8 | 7 | 3 | 0 |
| p02-ds-monitor | public | zh-Hans | 0 | 0 | 4 | 4 | 0 | 0 |
| p03-apisix-dashboard | public | zh-Hans | 0 | 0 | 4 | 4 | 1 | 0 |
| p04-apisix-zipkin | public | zh-Hans | 1 | 0 | 0 | 0 | 0 | 5 |
| p05-argocd-getting-started | public | en | 0 | 0 | 7 | 7 | 0 | 0 |
| p06-argocd-sync-waves | public | en | 4 | 0 | 2 | 2 | 0 | 0 |
| p07-harbor-gc | public | en | 0 | 0 | 4 | 4 | 0 | 0 |
| p08-harbor-log-rotation | public | en | 0 | 0 | 6 | 6 | 0 | 0 |
| p09-k8s-logging-zh | public | zh-Hans | 0 | 0 | 5 | 5 | 0 | 0 |
| p10-k8s-dashboard-zh | public | zh-Hans | 0 | 0 | 3 | 3 | 0 | 0 |

## Edge constructs

| Construct | Documents |
|---|---|
| HTML 區塊 (`html_block`) | s02-cvd-recipe-change, s06-lot-hold-release, s07-fab-it-oncall, p01-ds-workflow-instance, p04-apisix-zipkin |
| HTML <img> (`html_img`) | s02-cvd-recipe-change, p01-ds-workflow-instance, p03-apisix-dashboard |
| footnote (`footnote`) | s01-etch-daily-check |
| front matter (`front_matter`) | runbook-en, s01-etch-daily-check, s07-fab-it-oncall, p03-apisix-dashboard, p04-apisix-zipkin, p07-harbor-gc, p08-harbor-log-rotation, p09-k8s-logging-zh, p10-k8s-dashboard-zh |
| SVG 附件 (`svg_attachment`) | s02-cvd-recipe-change |
| 外部圖片 (`external_image`) | runbook-en, s04-litho-cd-spc, p04-apisix-zipkin |
| 同一張圖用兩次 (`image_used_twice`) | m1-sop, s01-etch-daily-check, s03-wafer-defect-review, p01-ds-workflow-instance |
| 貼成圖片的表格 (`table_as_image`) | s04-litho-cd-spc |
| 表格儲存格裡的圖片 (`image_in_table_cell`) | s01-etch-daily-check |
| 標題裡的圖片 (`image_in_heading`) | s03-wafer-defect-review |
| 包著圖片的連結 (`link_wrapping_image`) | s03-wafer-defect-review |
| 含 * 或 _ 的 $$ 數學式 (`math_with_emphasis_chars`) | s02-cvd-recipe-change |
| 兩段以上的 block quote (`multi_paragraph_blockquote`) | s04-litho-cd-spc, p05-argocd-getting-started |
