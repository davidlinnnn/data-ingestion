6 process requests; projection timed to served: `retrieval`.
No clock reading in db/clock.json.

### stages

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 3 | 0.174 | 0.219 | 0.219 |
| Markdown | finalize -> dispatched (outbox) | 3 | 0.772 | 0.790 | 0.790 |
| Markdown | dispatched -> workflow started | 3 | 0.007 | 0.008 | 0.008 |
| Markdown | phase prepare | 3 | 0.009 | 0.018 | 0.018 |
| Markdown | phase parse | 3 | 0.106 | 0.144 | 0.144 |
| Markdown | phase enrich | 3 | 14.268 | 14.910 | 14.910 |
| Markdown | phase finalize | 3 | 0.057 | 0.066 | 0.066 |
| Markdown |   enrich: local (OCR, table status) | 3 | 2.145 | 3.586 | 3.586 |
| Markdown |   enrich: VLM (pictures, formula, code) | 3 | 8.821 | 14.252 | 14.252 |
| Markdown |   enrich: summary | 3 | 11.680 | 14.895 | 14.895 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 3 | 14.475 | 15.087 | 15.087 |
| Markdown |   of which work | 3 | 14.435 | 15.044 | 15.044 |
| Markdown |   of which queue | 3 | 0.010 | 0.012 | 0.012 |
| Markdown |   of which retry | 3 | 0.000 | 0.000 | 0.000 |
| Markdown |   of which workflow task | 3 | 0.034 | 0.042 | 0.042 |
| Markdown |   of which other | 3 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 3 | 0.009 | 0.011 | 0.011 |
| Markdown | canonical accepted -> taken (retrieval) | 3 | 0.803 | 0.820 | 0.820 |
| Markdown | taken -> served (retrieval) | 3 | 0.026 | 0.035 | 0.035 |
| Markdown | finalize -> canonical accepted | 3 | 15.260 | 15.893 | 15.893 |
| Markdown | finalize -> served (retrieval) | 3 | 16.089 | 16.738 | 16.738 |
| PDF | declare -> finalize (batch) | 3 | 0.057 | 0.142 | 0.142 |
| PDF | finalize -> dispatched (outbox) | 3 | 0.262 | 0.535 | 0.535 |
| PDF | dispatched -> workflow started | 3 | 0.008 | 0.017 | 0.017 |
| PDF | phase prepare | 3 | 0.154 | 0.157 | 0.157 |
| PDF | phase parse | 3 | 10.493 | 16.566 | 16.566 |
| PDF | phase enrich | 3 | 44.966 | 82.658 | 82.658 |
| PDF | phase finalize | 3 | 0.278 | 0.412 | 0.412 |
| PDF |   enrich: local (OCR, table status) | 3 | 3.099 | 3.256 | 3.256 |
| PDF |   enrich: VLM (pictures, formula, code) | 3 | 18.986 | 19.092 | 19.092 |
| PDF |   enrich: summary | 3 | 25.372 | 32.373 | 32.373 |
| PDF |   enrich: d3 quality check | 3 | 20.229 | 50.213 | 50.213 |
| PDF | workflow started -> finalize Activity closed | 3 | 55.831 | 99.825 | 99.825 |
| PDF |   of which work | 3 | 55.743 | 99.707 | 99.707 |
| PDF |   of which queue | 3 | 0.025 | 0.031 | 0.031 |
| PDF |   of which retry | 3 | 0.000 | 0.000 | 0.000 |
| PDF |   of which workflow task | 3 | 0.070 | 0.087 | 0.087 |
| PDF |   of which other | 3 | 0.001 | 0.001 | 0.001 |
| PDF | finalize Activity closed -> canonical accepted | 3 | 0.007 | 0.008 | 0.008 |
| PDF | canonical accepted -> taken (retrieval) | 3 | 0.686 | 0.765 | 0.765 |
| PDF | taken -> served (retrieval) | 3 | 0.043 | 0.043 | 0.043 |
| PDF | finalize -> canonical accepted | 3 | 55.878 | 100.102 | 100.102 |
| PDF | finalize -> served (retrieval) | 3 | 56.418 | 100.900 | 100.900 |

### documents

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | retry s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 882200:b0 | PDF | succeeded | Completed | 0.55 | 7.72 | 36.67 | 11.26 | 45.40 | 0.73 | 46.13 | 44.74 | 0.02 | 0.00 | 0.07 |
| efebbf:b0 | PDF | succeeded | Completed | 0.04 | 10.49 | 44.97 | 20.23 | 55.88 | 0.54 | 56.42 | 55.74 | 0.02 | 0.00 | 0.07 |
| f815f7:b0 | PDF | succeeded | Completed | 0.27 | 16.57 | 82.66 | 50.21 | 100.10 | 0.80 | 100.90 | 99.71 | 0.03 | 0.00 | 0.09 |
| 3aedb3:b0 | Markdown | succeeded | Completed | 0.61 | 0.14 | 11.71 | - | 12.58 | 0.66 | 13.24 | 11.90 | 0.01 | 0.00 | 0.04 |
| 88a9cc:b0 | Markdown | succeeded | Completed | 0.80 | 0.08 | 14.91 | - | 15.89 | 0.85 | 16.74 | 15.04 | 0.01 | 0.00 | 0.03 |
| 47186d:b0 | Markdown | succeeded | Completed | 0.78 | 0.11 | 14.27 | - | 15.26 | 0.83 | 16.09 | 14.44 | 0.01 | 0.00 | 0.03 |

### activities

| format | lane | activity type | n | queue med | queue p90 | queue max | exec med | exec p90 | exec max | exec sum | retried | not completed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Markdown | inference | enrich_local | 3 | 0.003 | 0.005 | 0.005 | 2.142 | 3.581 | 3.581 | 7.8 | 0 | 0 |
| Markdown | orchestration | (workflow task) | 54 | 0.002 | 0.003 | 0.006 | 0.003 | 0.006 | 0.014 | 0.2 | 0 | 0 |
| Markdown | orchestration | finalize | 3 | 0.002 | 0.002 | 0.002 | 0.055 | 0.063 | 0.063 | 0.2 | 0 | 0 |
| Markdown | orchestration | inventory | 3 | 0.002 | 0.003 | 0.003 | 0.011 | 0.015 | 0.015 | 0.0 | 0 | 0 |
| Markdown | orchestration | parse | 3 | 0.002 | 0.003 | 0.003 | 0.103 | 0.142 | 0.142 | 0.3 | 0 | 0 |
| Markdown | orchestration | prepare | 3 | 0.002 | 0.002 | 0.002 | 0.008 | 0.016 | 0.016 | 0.0 | 0 | 0 |
| Markdown | orchestration | report | 24 | 0.002 | 0.004 | 0.006 | 0.007 | 0.018 | 0.020 | 0.2 | 0 | 0 |
| Markdown | summary | summary_chunk | 3 | 0.002 | 0.002 | 0.002 | 5.072 | 8.493 | 8.493 | 17.7 | 0 | 0 |
| Markdown | summary | summary_overview | 3 | 0.002 | 0.003 | 0.003 | 6.356 | 6.543 | 6.543 | 18.0 | 0 | 0 |
| Markdown | summary | summary_sections | 3 | 0.002 | 0.003 | 0.003 | 0.022 | 0.044 | 0.044 | 0.1 | 0 | 0 |
| Markdown | vlm | enrich_vlm | 3 | 0.002 | 0.004 | 0.004 | 8.818 | 14.250 | 14.250 | 30.7 | 0 | 0 |
| PDF | d3 | check | 3 | 0.002 | 0.003 | 0.003 | 20.227 | 50.211 | 50.211 | 81.7 | 0 | 0 |
| PDF | inference | assemble | 3 | 0.002 | 0.002 | 0.002 | 1.417 | 1.909 | 1.909 | 4.1 | 0 | 0 |
| PDF | inference | enrich_local | 3 | 0.002 | 0.003 | 0.003 | 3.096 | 3.254 | 3.254 | 7.9 | 0 | 0 |
| PDF | inference | parse_group | 15 | 0.002 | 0.002 | 0.002 | 1.727 | 3.284 | 4.306 | 30.5 | 0 | 0 |
| PDF | orchestration | (workflow task) | 103 | 0.002 | 0.004 | 0.012 | 0.003 | 0.005 | 0.012 | 0.4 | 0 | 0 |
| PDF | orchestration | finalize | 3 | 0.002 | 0.002 | 0.002 | 0.276 | 0.410 | 0.410 | 0.9 | 0 | 0 |
| PDF | orchestration | inventory | 3 | 0.002 | 0.002 | 0.002 | 0.042 | 0.058 | 0.058 | 0.1 | 0 | 0 |
| PDF | orchestration | prepare | 3 | 0.007 | 0.009 | 0.009 | 0.146 | 0.150 | 0.150 | 0.4 | 0 | 0 |
| PDF | orchestration | report | 39 | 0.002 | 0.002 | 0.003 | 0.006 | 0.016 | 0.027 | 0.3 | 0 | 0 |
| PDF | summary | summary_chunk | 19 | 0.003 | 0.005 | 0.006 | 7.712 | 12.985 | 13.200 | 158.4 | 0 | 0 |
| PDF | summary | summary_overview | 3 | 0.002 | 0.002 | 0.002 | 10.044 | 12.330 | 12.330 | 31.7 | 0 | 0 |
| PDF | summary | summary_sections | 3 | 0.001 | 0.003 | 0.003 | 0.077 | 0.102 | 0.102 | 0.2 | 0 | 0 |
| PDF | vlm | enrich_vlm | 3 | 0.002 | 0.003 | 0.003 | 18.984 | 19.089 | 19.089 | 46.3 | 0 | 0 |

### model_calls

| format | service | schema | calls | not 2xx | p50 s | p90 s | max s |
|---|---|---|---|---|---|---|---|
| Markdown | summary | guide | 3 | 0 | 1.80 | 1.85 | 1.85 |
| Markdown | summary | map | 3 | 0 | 2.43 | 2.95 | 2.95 |
| Markdown | summary | reduce | 3 | 0 | 2.10 | 3.02 | 3.02 |
| Markdown | summary | repair | 1 | 0 | 2.31 | 2.31 | 2.31 |
| Markdown | summary | verify | 15 | 0 | 1.56 | 2.06 | 2.15 |
| Markdown | vlm | standalone-picture-interpretation | 21 | 0 | 3.52 | 5.35 | 7.50 |
| PDF | d3 | - | 56 | 0 | 1.05 | 2.81 | 4.11 |
| PDF | summary | guide | 3 | 0 | 2.25 | 3.56 | 3.56 |
| PDF | summary | map | 18 | 0 | 4.73 | 6.42 | 7.41 |
| PDF | summary | reduce | 3 | 0 | 4.73 | 4.91 | 4.91 |
| PDF | summary | repair | 11 | 0 | 2.15 | 2.93 | 2.94 |
| PDF | summary | verify | 107 | 0 | 1.72 | 2.61 | 4.33 |
| PDF | vlm | formula | 13 | 0 | 1.57 | 2.68 | 2.75 |
| PDF | vlm | picture-interpretation | 15 | 0 | 7.08 | 12.34 | 13.59 |
