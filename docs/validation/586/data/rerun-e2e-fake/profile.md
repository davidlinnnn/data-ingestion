2 process requests; projection timed to served: `retrieval`.
Database clock minus the export machine's: -0.0002 s (round trip 0.0006 s), not applied.

### stages

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 1 | 0.171 | 0.171 | 0.171 |
| Markdown | finalize -> dispatched (outbox) | 1 | 0.554 | 0.554 | 0.554 |
| Markdown | dispatched -> workflow started | 1 | 0.003 | 0.003 | 0.003 |
| Markdown | phase prepare | 1 | 0.017 | 0.017 | 0.017 |
| Markdown | phase parse | 1 | 0.095 | 0.095 | 0.095 |
| Markdown | phase enrich | 1 | 2.679 | 2.679 | 2.679 |
| Markdown | phase finalize | 1 | 0.052 | 0.052 | 0.052 |
| Markdown |   enrich: local (OCR, table status) | 1 | 2.659 | 2.659 | 2.659 |
| Markdown |   enrich: VLM (pictures, formula, code) | 1 | 0.204 | 0.204 | 0.204 |
| Markdown |   enrich: summary | 1 | 0.334 | 0.334 | 0.334 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 1 | 2.869 | 2.869 | 2.869 |
| Markdown |   of which work | 1 | 2.827 | 2.827 | 2.827 |
| Markdown |   of which queue | 1 | 0.012 | 0.012 | 0.012 |
| Markdown |   of which retry | 1 | 0.000 | 0.000 | 0.000 |
| Markdown |   of which workflow task | 1 | 0.030 | 0.030 | 0.030 |
| Markdown |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 1 | 0.008 | 0.008 | 0.008 |
| Markdown | canonical accepted -> taken (retrieval) | 1 | 0.279 | 0.279 | 0.279 |
| Markdown | taken -> served (retrieval) | 1 | 0.026 | 0.026 | 0.026 |
| Markdown | finalize -> canonical accepted | 1 | 3.434 | 3.434 | 3.434 |
| Markdown | finalize -> served (retrieval) | 1 | 3.740 | 3.740 | 3.740 |
| PDF | declare -> finalize (batch) | 1 | 0.033 | 0.033 | 0.033 |
| PDF | finalize -> dispatched (outbox) | 1 | 0.365 | 0.365 | 0.365 |
| PDF | dispatched -> workflow started | 1 | 0.008 | 0.008 | 0.008 |
| PDF | phase prepare | 1 | 0.155 | 0.155 | 0.155 |
| PDF | phase parse | 1 | 2.325 | 2.325 | 2.325 |
| PDF | phase enrich | 1 | 0.595 | 0.595 | 0.595 |
| PDF | phase finalize | 1 | 0.066 | 0.066 | 0.066 |
| PDF |   enrich: local (OCR, table status) | 1 | 0.439 | 0.439 | 0.439 |
| PDF |   enrich: VLM (pictures, formula, code) | 1 | 0.092 | 0.092 | 0.092 |
| PDF |   enrich: summary | 1 | 0.104 | 0.104 | 0.104 |
| PDF |   enrich: d3 quality check | 1 | 0.123 | 0.123 | 0.123 |
| PDF | workflow started -> finalize Activity closed | 1 | 3.168 | 3.168 | 3.168 |
| PDF |   of which work | 1 | 3.104 | 3.104 | 3.104 |
| PDF |   of which queue | 1 | 0.018 | 0.018 | 0.018 |
| PDF |   of which retry | 1 | 0.000 | 0.000 | 0.000 |
| PDF |   of which workflow task | 1 | 0.046 | 0.046 | 0.046 |
| PDF |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| PDF | finalize Activity closed -> canonical accepted | 1 | 0.010 | 0.010 | 0.010 |
| PDF | canonical accepted -> taken (retrieval) | 1 | 0.908 | 0.908 | 0.908 |
| PDF | taken -> served (retrieval) | 1 | 0.028 | 0.028 | 0.028 |
| PDF | finalize -> canonical accepted | 1 | 3.552 | 3.552 | 3.552 |
| PDF | finalize -> served (retrieval) | 1 | 4.488 | 4.488 | 4.488 |

### documents

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | retry s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 68d633:b0 | PDF | succeeded | Completed | 0.37 | 2.32 | 0.59 | 0.12 | 3.55 | 0.94 | 4.49 | 3.10 | 0.02 | 0.00 | 0.05 |
| b3958c:b0 | Markdown | succeeded | Completed | 0.56 | 0.10 | 2.68 | - | 3.43 | 0.31 | 3.74 | 2.83 | 0.01 | 0.00 | 0.03 |

### activities

| format | lane | activity type | n | queue med | queue p90 | queue max | exec med | exec p90 | exec max | exec sum | retried | not completed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Markdown | inference | enrich_local | 1 | 0.002 | 0.002 | 0.002 | 2.657 | 2.657 | 2.657 | 2.7 | 0 | 0 |
| Markdown | orchestration | (workflow task) | 18 | 0.002 | 0.002 | 0.002 | 0.003 | 0.007 | 0.008 | 0.1 | 0 | 0 |
| Markdown | orchestration | finalize | 1 | 0.002 | 0.002 | 0.002 | 0.051 | 0.051 | 0.051 | 0.1 | 0 | 0 |
| Markdown | orchestration | inventory | 1 | 0.002 | 0.002 | 0.002 | 0.014 | 0.014 | 0.014 | 0.0 | 0 | 0 |
| Markdown | orchestration | parse | 1 | 0.002 | 0.002 | 0.002 | 0.093 | 0.093 | 0.093 | 0.1 | 0 | 0 |
| Markdown | orchestration | prepare | 1 | 0.005 | 0.005 | 0.005 | 0.012 | 0.012 | 0.012 | 0.0 | 0 | 0 |
| Markdown | orchestration | report | 8 | 0.002 | 0.003 | 0.003 | 0.007 | 0.018 | 0.018 | 0.1 | 0 | 0 |
| Markdown | summary | summary_chunk | 1 | 0.002 | 0.002 | 0.002 | 0.150 | 0.150 | 0.150 | 0.2 | 0 | 0 |
| Markdown | summary | summary_overview | 1 | 0.003 | 0.003 | 0.003 | 0.138 | 0.138 | 0.138 | 0.1 | 0 | 0 |
| Markdown | summary | summary_sections | 1 | 0.002 | 0.002 | 0.002 | 0.027 | 0.027 | 0.027 | 0.0 | 0 | 0 |
| Markdown | vlm | enrich_vlm | 1 | 0.003 | 0.003 | 0.003 | 0.200 | 0.200 | 0.200 | 0.2 | 0 | 0 |
| PDF | d3 | check | 1 | 0.002 | 0.002 | 0.002 | 0.122 | 0.122 | 0.122 | 0.1 | 0 | 0 |
| PDF | inference | assemble | 1 | 0.002 | 0.002 | 0.002 | 0.064 | 0.064 | 0.064 | 0.1 | 0 | 0 |
| PDF | inference | enrich_local | 1 | 0.002 | 0.002 | 0.002 | 0.436 | 0.436 | 0.436 | 0.4 | 0 | 0 |
| PDF | inference | parse_group | 1 | 0.002 | 0.002 | 0.002 | 2.251 | 2.251 | 2.251 | 2.3 | 0 | 0 |
| PDF | orchestration | (workflow task) | 21 | 0.002 | 0.002 | 0.003 | 0.004 | 0.005 | 0.010 | 0.1 | 0 | 0 |
| PDF | orchestration | finalize | 1 | 0.004 | 0.004 | 0.004 | 0.062 | 0.062 | 0.062 | 0.1 | 0 | 0 |
| PDF | orchestration | inventory | 1 | 0.004 | 0.004 | 0.004 | 0.017 | 0.017 | 0.017 | 0.0 | 0 | 0 |
| PDF | orchestration | prepare | 1 | 0.003 | 0.003 | 0.003 | 0.152 | 0.152 | 0.152 | 0.2 | 0 | 0 |
| PDF | orchestration | report | 9 | 0.002 | 0.003 | 0.003 | 0.009 | 0.030 | 0.030 | 0.1 | 0 | 0 |
| PDF | summary | summary_chunk | 1 | 0.002 | 0.002 | 0.002 | 0.036 | 0.036 | 0.036 | 0.0 | 0 | 0 |
| PDF | summary | summary_overview | 1 | 0.002 | 0.002 | 0.002 | 0.024 | 0.024 | 0.024 | 0.0 | 0 | 0 |
| PDF | summary | summary_sections | 1 | 0.002 | 0.002 | 0.002 | 0.028 | 0.028 | 0.028 | 0.0 | 0 | 0 |
| PDF | vlm | enrich_vlm | 1 | 0.003 | 0.003 | 0.003 | 0.089 | 0.089 | 0.089 | 0.1 | 0 | 0 |
