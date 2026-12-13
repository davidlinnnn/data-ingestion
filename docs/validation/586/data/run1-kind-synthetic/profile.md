26 process requests; projection timed to served: `retrieval`.
No clock reading in db/clock.json.

### stages

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 10 | 0.058 | 0.116 | 0.116 |
| Markdown | finalize -> dispatched (outbox) | 10 | 0.385 | 0.747 | 0.995 |
| Markdown | dispatched -> workflow started | 10 | 0.003 | 0.005 | 0.009 |
| Markdown | phase prepare | 10 | 0.008 | 0.009 | 0.009 |
| Markdown | phase parse | 10 | 0.031 | 0.040 | 0.052 |
| Markdown | phase enrich | 10 | 0.291 | 0.570 | 0.573 |
| Markdown | phase finalize | 10 | 0.065 | 0.071 | 0.074 |
| Markdown |   enrich: local (OCR, table status) | 10 | 0.226 | 0.472 | 0.476 |
| Markdown |   enrich: VLM (pictures, formula, code) | 10 | 0.078 | 0.125 | 0.127 |
| Markdown |   enrich: summary | 10 | 0.234 | 0.273 | 0.275 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 10 | 0.454 | 0.764 | 0.768 |
| Markdown |   of which work | 10 | 0.270 | 0.403 | 0.425 |
| Markdown |   of which queue | 10 | 0.091 | 0.226 | 0.245 |
| Markdown |   of which retry | 10 | 0.000 | 0.000 | 0.000 |
| Markdown |   of which workflow task | 10 | 0.077 | 0.118 | 0.128 |
| Markdown |   of which other | 10 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 10 | 0.174 | 0.183 | 0.184 |
| Markdown | canonical accepted -> taken (retrieval) | 7 | 0.686 | 0.921 | 0.921 |
| Markdown | taken -> served (retrieval) | 7 | 0.016 | 0.032 | 0.032 |
| Markdown | finalize -> canonical accepted | 10 | 1.044 | 1.358 | 1.559 |
| Markdown | finalize -> served (retrieval) | 7 | 1.942 | 2.291 | 2.291 |
| PDF | declare -> finalize (batch) | 16 | 0.030 | 0.116 | 0.116 |
| PDF | finalize -> dispatched (outbox) | 16 | 0.318 | 0.601 | 0.609 |
| PDF | dispatched -> workflow started | 16 | 0.002 | 0.007 | 0.008 |
| PDF | phase prepare | 16 | 0.015 | 0.022 | 0.025 |
| PDF | phase parse | 16 | 0.806 | 1.544 | 1.553 |
| PDF | phase enrich | 16 | 0.079 | 0.453 | 0.453 |
| PDF | phase finalize | 16 | 0.023 | 0.071 | 0.072 |
| PDF |   enrich: local (OCR, table status) | 16 | 0.004 | 0.052 | 0.152 |
| PDF |   enrich: VLM (pictures, formula, code) | 16 | 0.007 | 0.054 | 0.056 |
| PDF |   enrich: summary | 16 | 0.054 | 0.263 | 0.264 |
| PDF |   enrich: d3 quality check | 16 | 0.006 | 0.053 | 0.054 |
| PDF | workflow started -> finalize Activity closed | 16 | 0.946 | 2.176 | 2.216 |
| PDF |   of which work | 16 | 0.867 | 0.969 | 1.654 |
| PDF |   of which queue | 16 | 0.008 | 1.076 | 1.093 |
| PDF |   of which retry | 16 | 0.000 | 0.000 | 0.000 |
| PDF |   of which workflow task | 16 | 0.032 | 0.237 | 0.290 |
| PDF |   of which other | 16 | 0.000 | 0.001 | 0.001 |
| PDF | finalize Activity closed -> canonical accepted | 16 | 0.005 | 0.185 | 0.187 |
| PDF | canonical accepted -> taken (retrieval) | 15 | 0.594 | 0.936 | 0.965 |
| PDF | taken -> served (retrieval) | 15 | 0.017 | 0.033 | 0.043 |
| PDF | finalize -> canonical accepted | 16 | 1.437 | 2.758 | 3.007 |
| PDF | finalize -> served (retrieval) | 15 | 2.053 | 3.007 | 3.961 |

### documents

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | retry s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qs:md-summary-637912 | Markdown | succeeded | Completed | 0.76 | 0.02 | 0.17 | - | 1.01 | - | - | 0.20 | 0.01 | 0.00 | 0.03 |
| qs:pdf-637912 | PDF | succeeded | Completed | 0.16 | 1.41 | 0.22 | 0.05 | 1.85 | - | - | 1.65 | 0.01 | 0.00 | 0.03 |
| qs:md-553-637912 | Markdown | succeeded | Completed | 0.08 | 0.03 | 0.36 | - | 0.81 | - | - | 0.27 | 0.15 | 0.00 | 0.13 |
| 2667f5:d1-pdf | PDF | succeeded | Completed | 0.32 | 0.81 | 0.45 | 0.05 | 1.93 | 0.67 | 2.60 | 0.89 | 0.31 | 0.00 | 0.23 |
| 2667f5:c1-markdown | Markdown | succeeded | Completed | 0.31 | 0.03 | 0.22 | - | 0.86 | - | - | 0.27 | 0.05 | 0.00 | 0.04 |
| 2667f5:d1-markdown | Markdown | succeeded | Completed | 1.00 | 0.03 | 0.21 | - | 1.35 | 0.94 | 2.29 | 0.26 | 0.01 | 0.00 | 0.02 |
| 2667f5:d3-1-markdown | Markdown | succeeded | Completed | 0.61 | 0.05 | 0.37 | - | 1.36 | 0.57 | 1.93 | 0.32 | 0.14 | 0.00 | 0.11 |
| 2667f5:d3-2-pdf | PDF | succeeded | Completed | 0.61 | 1.55 | 0.45 | 0.05 | 3.01 | 0.95 | 3.96 | 0.83 | 1.09 | 0.00 | 0.29 |
| 2667f5:d3-0-pdf | PDF | succeeded | Completed | 0.60 | 1.54 | 0.29 | 0.05 | 2.76 | 0.18 | 2.94 | 0.94 | 0.87 | 0.00 | 0.16 |
| 2667f5:d3-3-markdown | Markdown | succeeded | Completed | 0.61 | 0.04 | 0.57 | - | 1.56 | 0.38 | 1.94 | 0.40 | 0.24 | 0.00 | 0.12 |
| 2667f5:d1-pdf | PDF | succeeded | Completed | 0.52 | 0.80 | 0.06 | 0.00 | 1.44 | 0.61 | 2.05 | 0.88 | 0.01 | 0.00 | 0.03 |
| 2667f5:d1-markdown | Markdown | succeeded | Completed | 0.28 | 0.03 | 0.06 | - | 0.48 | 0.87 | 1.35 | 0.10 | 0.01 | 0.00 | 0.03 |
| 2667f5:d8-pdf | PDF | succeeded | Completed | 0.59 | 0.81 | 0.15 | 0.01 | 1.61 | 0.59 | 2.20 | 0.97 | 0.01 | 0.00 | 0.03 |
| 2667f5:d8-markdown | Markdown | succeeded | Completed | 0.44 | 0.03 | 0.21 | - | 0.80 | 0.59 | 1.39 | 0.25 | 0.01 | 0.00 | 0.02 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.33 | 1.54 | 0.45 | 0.05 | 2.69 | 0.32 | 3.01 | 0.86 | 1.08 | 0.00 | 0.24 |
| 9200b0:de-2-markdown | Markdown | succeeded | Completed | 0.33 | 0.04 | 0.57 | - | 1.28 | 0.72 | 2.00 | 0.42 | 0.23 | 0.00 | 0.12 |
| 9200b0:de-1-pdf | PDF | succeeded | Completed | 0.33 | 1.50 | 0.32 | 0.05 | 2.48 | 0.51 | 2.99 | 0.91 | 0.88 | 0.00 | 0.17 |
| 9200b0:de-3-markdown | Markdown | succeeded | Completed | 0.34 | 0.04 | 0.37 | - | 1.08 | 0.90 | 1.98 | 0.32 | 0.13 | 0.00 | 0.12 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.19 | 0.75 | 0.07 | 0.01 | 1.07 | 0.67 | 1.74 | 0.83 | 0.01 | 0.00 | 0.03 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.43 | 0.79 | 0.07 | 0.01 | 1.34 | 0.10 | 1.44 | 0.87 | 0.01 | 0.00 | 0.03 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.03 | 0.74 | 0.07 | 0.01 | 0.90 | 0.27 | 1.16 | 0.82 | 0.01 | 0.00 | 0.03 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.26 | 0.74 | 0.07 | 0.01 | 1.13 | 0.78 | 1.90 | 0.83 | 0.01 | 0.00 | 0.03 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.08 | 0.72 | 0.07 | 0.01 | 0.93 | 0.65 | 1.58 | 0.80 | 0.01 | 0.00 | 0.03 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.30 | 0.84 | 0.08 | 0.01 | 1.27 | 1.01 | 2.28 | 0.93 | 0.01 | 0.00 | 0.03 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.51 | 0.77 | 0.08 | 0.01 | 1.43 | 0.56 | 1.99 | 0.87 | 0.01 | 0.00 | 0.04 |
| 9200b0:de-0-pdf | PDF | succeeded | Completed | 0.03 | 0.77 | 0.08 | 0.01 | 0.93 | 0.70 | 1.63 | 0.85 | 0.01 | 0.00 | 0.03 |

### activities

| format | lane | activity type | n | queue med | queue p90 | queue max | exec med | exec p90 | exec max | exec sum | retried | not completed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Markdown | inference | enrich_local | 10 | 0.022 | 0.264 | 0.274 | 0.201 | 0.219 | 0.226 | 1.7 | 0 | 0 |
| Markdown | orchestration | (workflow task) | 154 | 0.001 | 0.043 | 0.047 | 0.003 | 0.006 | 0.010 | 0.5 | 0 | 0 |
| Markdown | orchestration | finalize | 10 | 0.045 | 0.047 | 0.047 | 0.021 | 0.026 | 0.030 | 0.2 | 0 | 0 |
| Markdown | orchestration | inventory | 10 | 0.021 | 0.045 | 0.047 | 0.010 | 0.021 | 0.022 | 0.1 | 0 | 0 |
| Markdown | orchestration | parse | 10 | 0.001 | 0.001 | 0.003 | 0.030 | 0.039 | 0.049 | 0.3 | 0 | 0 |
| Markdown | orchestration | prepare | 10 | 0.003 | 0.003 | 0.003 | 0.005 | 0.006 | 0.006 | 0.1 | 0 | 0 |
| Markdown | orchestration | report | 80 | 0.002 | 0.047 | 0.048 | 0.006 | 0.011 | 0.019 | 0.6 | 0 | 0 |
| Markdown | summary | summary_chunk | 10 | 0.042 | 0.046 | 0.050 | 0.018 | 0.025 | 0.061 | 0.2 | 0 | 0 |
| Markdown | summary | summary_overview | 10 | 0.044 | 0.045 | 0.046 | 0.027 | 0.029 | 0.072 | 0.3 | 0 | 0 |
| Markdown | summary | summary_sections | 10 | 0.022 | 0.047 | 0.047 | 0.022 | 0.036 | 0.037 | 0.3 | 0 | 0 |
| Markdown | vlm | enrich_vlm | 10 | 0.022 | 0.046 | 0.048 | 0.055 | 0.082 | 0.082 | 0.5 | 0 | 0 |
| PDF | d3 | check | 16 | 0.001 | 0.047 | 0.049 | 0.005 | 0.006 | 0.047 | 0.1 | 0 | 0 |
| PDF | inference | assemble | 16 | 0.001 | 0.676 | 0.690 | 0.040 | 0.044 | 0.050 | 0.6 | 0 | 0 |
| PDF | inference | enrich_local | 16 | 0.001 | 0.047 | 0.048 | 0.003 | 0.004 | 0.151 | 0.2 | 0 | 0 |
| PDF | inference | parse_group | 16 | 0.001 | 0.756 | 0.781 | 0.735 | 0.804 | 1.356 | 12.3 | 0 | 0 |
| PDF | orchestration | (workflow task) | 309 | 0.001 | 0.041 | 0.048 | 0.002 | 0.004 | 0.008 | 0.8 | 0 | 0 |
| PDF | orchestration | finalize | 16 | 0.001 | 0.048 | 0.052 | 0.020 | 0.023 | 0.027 | 0.3 | 0 | 0 |
| PDF | orchestration | inventory | 16 | 0.001 | 0.048 | 0.048 | 0.011 | 0.013 | 0.013 | 0.2 | 0 | 0 |
| PDF | orchestration | prepare | 16 | 0.002 | 0.003 | 0.004 | 0.013 | 0.020 | 0.023 | 0.2 | 0 | 0 |
| PDF | orchestration | report | 144 | 0.001 | 0.047 | 0.056 | 0.005 | 0.009 | 0.019 | 0.8 | 0 | 0 |
| PDF | summary | summary_chunk | 16 | 0.001 | 0.047 | 0.049 | 0.012 | 0.016 | 0.021 | 0.2 | 0 | 0 |
| PDF | summary | summary_overview | 16 | 0.001 | 0.046 | 0.048 | 0.015 | 0.024 | 0.026 | 0.3 | 0 | 0 |
| PDF | summary | summary_sections | 16 | 0.001 | 0.046 | 0.048 | 0.016 | 0.025 | 0.091 | 0.4 | 0 | 0 |
| PDF | vlm | enrich_vlm | 16 | 0.001 | 0.047 | 0.048 | 0.006 | 0.007 | 0.055 | 0.1 | 0 | 0 |
