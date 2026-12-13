2 process requests; projection timed to served: `retrieval`.
Database clock minus the export machine's: -0.0004 s (round trip 0.0005 s), not applied.

### stages

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 1 | 0.129 | 0.129 | 0.129 |
| Markdown | finalize -> dispatched (outbox) | 1 | 0.168 | 0.168 | 0.168 |
| Markdown | dispatched -> workflow started | 1 | 0.005 | 0.005 | 0.005 |
| Markdown | phase prepare | 1 | 0.021 | 0.021 | 0.021 |
| Markdown | phase parse | 1 | 0.085 | 0.085 | 0.085 |
| Markdown | phase enrich | 1 | 2.463 | 2.463 | 2.463 |
| Markdown | phase finalize | 1 | 0.044 | 0.044 | 0.044 |
| Markdown |   enrich: local (OCR, table status) | 1 | 2.445 | 2.445 | 2.445 |
| Markdown |   enrich: VLM (pictures, formula, code) | 1 | 0.135 | 0.135 | 0.135 |
| Markdown |   enrich: summary | 1 | 0.231 | 0.231 | 0.231 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 1 | 2.646 | 2.646 | 2.646 |
| Markdown |   of which work | 1 | 2.600 | 2.600 | 2.600 |
| Markdown |   of which queue | 1 | 0.010 | 0.010 | 0.010 |
| Markdown |   of which retry | 1 | 0.000 | 0.000 | 0.000 |
| Markdown |   of which workflow task | 1 | 0.037 | 0.037 | 0.037 |
| Markdown |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 1 | 0.007 | 0.007 | 0.007 |
| Markdown | canonical accepted -> taken (retrieval) | 1 | 0.992 | 0.992 | 0.992 |
| Markdown | taken -> served (retrieval) | 1 | 0.030 | 0.030 | 0.030 |
| Markdown | finalize -> canonical accepted | 1 | 2.827 | 2.827 | 2.827 |
| Markdown | finalize -> served (retrieval) | 1 | 3.849 | 3.849 | 3.849 |
| PDF | declare -> finalize (batch) | 1 | 0.033 | 0.033 | 0.033 |
| PDF | finalize -> dispatched (outbox) | 1 | 0.643 | 0.643 | 0.643 |
| PDF | dispatched -> workflow started | 1 | 0.013 | 0.013 | 0.013 |
| PDF | phase prepare | 1 | 0.155 | 0.155 | 0.155 |
| PDF | phase parse | 1 | 11.258 | 11.258 | 11.258 |
| PDF | phase enrich | 1 | 2.288 | 2.288 | 2.288 |
| PDF | phase finalize | 1 | 0.044 | 0.044 | 0.044 |
| PDF |   enrich: local (OCR, table status) | 1 | 2.177 | 2.177 | 2.177 |
| PDF |   enrich: VLM (pictures, formula, code) | 1 | 0.078 | 0.078 | 0.078 |
| PDF |   enrich: summary | 1 | 0.077 | 0.077 | 0.077 |
| PDF |   enrich: d3 quality check | 1 | 0.087 | 0.087 | 0.087 |
| PDF | workflow started -> finalize Activity closed | 1 | 13.779 | 13.779 | 13.779 |
| PDF |   of which work | 1 | 13.713 | 13.713 | 13.713 |
| PDF |   of which queue | 1 | 0.016 | 0.016 | 0.016 |
| PDF |   of which retry | 1 | 0.000 | 0.000 | 0.000 |
| PDF |   of which workflow task | 1 | 0.049 | 0.049 | 0.049 |
| PDF |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| PDF | finalize Activity closed -> canonical accepted | 1 | 0.008 | 0.008 | 0.008 |
| PDF | canonical accepted -> taken (retrieval) | 1 | 0.758 | 0.758 | 0.758 |
| PDF | taken -> served (retrieval) | 1 | 0.031 | 0.031 | 0.031 |
| PDF | finalize -> canonical accepted | 1 | 14.442 | 14.442 | 14.442 |
| PDF | finalize -> served (retrieval) | 1 | 15.232 | 15.232 | 15.232 |

### documents

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | retry s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 321beb:b0 | PDF | succeeded | Completed | 0.66 | 11.26 | 2.29 | 0.09 | 14.44 | 0.79 | 15.23 | 13.71 | 0.02 | 0.00 | 0.05 |
| a216f7:b0 | Markdown | succeeded | Completed | 0.17 | 0.09 | 2.46 | - | 2.83 | 1.02 | 3.85 | 2.60 | 0.01 | 0.00 | 0.04 |

### activities

| format | lane | activity type | n | queue med | queue p90 | queue max | exec med | exec p90 | exec max | exec sum | retried | not completed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Markdown | inference | enrich_local | 1 | 0.003 | 0.003 | 0.003 | 2.442 | 2.442 | 2.442 | 2.4 | 0 | 0 |
| Markdown | orchestration | (workflow task) | 18 | 0.002 | 0.005 | 0.018 | 0.003 | 0.006 | 0.011 | 0.1 | 0 | 0 |
| Markdown | orchestration | finalize | 1 | 0.002 | 0.002 | 0.002 | 0.043 | 0.043 | 0.043 | 0.0 | 0 | 0 |
| Markdown | orchestration | inventory | 1 | 0.002 | 0.002 | 0.002 | 0.012 | 0.012 | 0.012 | 0.0 | 0 | 0 |
| Markdown | orchestration | parse | 1 | 0.002 | 0.002 | 0.002 | 0.084 | 0.084 | 0.084 | 0.1 | 0 | 0 |
| Markdown | orchestration | prepare | 1 | 0.003 | 0.003 | 0.003 | 0.018 | 0.018 | 0.018 | 0.0 | 0 | 0 |
| Markdown | orchestration | report | 8 | 0.002 | 0.006 | 0.006 | 0.006 | 0.020 | 0.020 | 0.1 | 0 | 0 |
| Markdown | summary | summary_chunk | 1 | 0.001 | 0.001 | 0.001 | 0.102 | 0.102 | 0.102 | 0.1 | 0 | 0 |
| Markdown | summary | summary_overview | 1 | 0.002 | 0.002 | 0.002 | 0.093 | 0.093 | 0.093 | 0.1 | 0 | 0 |
| Markdown | summary | summary_sections | 1 | 0.003 | 0.003 | 0.003 | 0.019 | 0.019 | 0.019 | 0.0 | 0 | 0 |
| Markdown | vlm | enrich_vlm | 1 | 0.002 | 0.002 | 0.002 | 0.133 | 0.133 | 0.133 | 0.1 | 0 | 0 |
| PDF | d3 | check | 1 | 0.002 | 0.002 | 0.002 | 0.085 | 0.085 | 0.085 | 0.1 | 0 | 0 |
| PDF | inference | assemble | 1 | 0.003 | 0.003 | 0.003 | 0.064 | 0.064 | 0.064 | 0.1 | 0 | 0 |
| PDF | inference | enrich_local | 1 | 0.003 | 0.003 | 0.003 | 2.174 | 2.174 | 2.174 | 2.2 | 0 | 0 |
| PDF | inference | parse_group | 1 | 0.002 | 0.002 | 0.002 | 11.182 | 11.182 | 11.182 | 11.2 | 0 | 0 |
| PDF | orchestration | (workflow task) | 20 | 0.002 | 0.002 | 0.006 | 0.003 | 0.004 | 0.014 | 0.1 | 0 | 0 |
| PDF | orchestration | finalize | 1 | 0.002 | 0.002 | 0.002 | 0.042 | 0.042 | 0.042 | 0.0 | 0 | 0 |
| PDF | orchestration | inventory | 1 | 0.003 | 0.003 | 0.003 | 0.012 | 0.012 | 0.012 | 0.0 | 0 | 0 |
| PDF | orchestration | prepare | 1 | 0.004 | 0.004 | 0.004 | 0.151 | 0.151 | 0.151 | 0.2 | 0 | 0 |
| PDF | orchestration | report | 9 | 0.002 | 0.006 | 0.006 | 0.007 | 0.020 | 0.020 | 0.1 | 0 | 0 |
| PDF | summary | summary_chunk | 1 | 0.002 | 0.002 | 0.002 | 0.026 | 0.026 | 0.026 | 0.0 | 0 | 0 |
| PDF | summary | summary_overview | 1 | 0.002 | 0.002 | 0.002 | 0.019 | 0.019 | 0.019 | 0.0 | 0 | 0 |
| PDF | summary | summary_sections | 1 | 0.003 | 0.003 | 0.003 | 0.017 | 0.017 | 0.017 | 0.0 | 0 | 0 |
| PDF | vlm | enrich_vlm | 1 | 0.002 | 0.002 | 0.002 | 0.076 | 0.076 | 0.076 | 0.1 | 0 | 0 |
