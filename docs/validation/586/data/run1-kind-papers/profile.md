3 process requests; projection timed to served: `retrieval`.
No clock reading in db/clock.json.

### stages

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| PDF | declare -> finalize (batch) | 3 | 0.037 | 0.049 | 0.049 |
| PDF | finalize -> dispatched (outbox) | 3 | 0.477 | 0.783 | 0.783 |
| PDF | dispatched -> workflow started | 3 | 0.004 | 0.006 | 0.006 |
| PDF | phase prepare | 3 | 0.063 | 0.106 | 0.106 |
| PDF | phase parse | 3 | 48.090 | 70.758 | 70.758 |
| PDF | phase enrich | 3 | 5.690 | 7.279 | 7.279 |
| PDF | phase finalize | 3 | 0.299 | 0.428 | 0.428 |
| PDF |   enrich: local (OCR, table status) | 3 | 4.794 | 6.809 | 6.809 |
| PDF |   enrich: VLM (pictures, formula, code) | 3 | 1.883 | 2.553 | 2.553 |
| PDF |   enrich: summary | 3 | 0.773 | 1.198 | 1.198 |
| PDF |   enrich: d3 quality check | 3 | 0.357 | 0.801 | 0.801 |
| PDF | workflow started -> finalize Activity closed | 3 | 54.168 | 78.594 | 78.594 |
| PDF |   of which work | 3 | 54.102 | 78.498 | 78.498 |
| PDF |   of which queue | 3 | 0.012 | 0.018 | 0.018 |
| PDF |   of which retry | 3 | 0.000 | 0.000 | 0.000 |
| PDF |   of which workflow task | 3 | 0.054 | 0.077 | 0.077 |
| PDF |   of which other | 3 | 0.001 | 0.001 | 0.001 |
| PDF | finalize Activity closed -> canonical accepted | 3 | 0.006 | 0.007 | 0.007 |
| PDF | canonical accepted -> taken (retrieval) | 3 | 0.481 | 0.588 | 0.588 |
| PDF | taken -> served (retrieval) | 3 | 0.033 | 0.046 | 0.046 |
| PDF | finalize -> canonical accepted | 3 | 54.656 | 79.387 | 79.387 |
| PDF | finalize -> served (retrieval) | 3 | 55.170 | 80.021 | 80.021 |

### documents

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | retry s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| f934c9:b0 | PDF | succeeded | Completed | 0.05 | 21.00 | 1.90 | 0.14 | 23.12 | 0.20 | 23.31 | 23.02 | 0.01 | 0.00 | 0.04 |
| 559b8b:b0 | PDF | succeeded | Completed | 0.48 | 48.09 | 5.69 | 0.80 | 54.66 | 0.51 | 55.17 | 54.10 | 0.01 | 0.00 | 0.05 |
| 0779e0:b0 | PDF | succeeded | Completed | 0.79 | 70.76 | 7.28 | 0.36 | 79.39 | 0.63 | 80.02 | 78.50 | 0.02 | 0.00 | 0.08 |

### activities

| format | lane | activity type | n | queue med | queue p90 | queue max | exec med | exec p90 | exec max | exec sum | retried | not completed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| PDF | d3 | check | 3 | 0.001 | 0.001 | 0.001 | 0.356 | 0.801 | 0.801 | 1.3 | 0 | 0 |
| PDF | inference | assemble | 3 | 0.001 | 0.001 | 0.001 | 2.246 | 4.810 | 4.810 | 7.8 | 0 | 0 |
| PDF | inference | enrich_local | 3 | 0.001 | 0.001 | 0.001 | 4.792 | 6.808 | 6.808 | 13.3 | 0 | 0 |
| PDF | inference | parse_group | 22 | 0.001 | 0.001 | 0.001 | 4.660 | 8.509 | 18.172 | 131.9 | 0 | 0 |
| PDF | orchestration | (workflow task) | 121 | 0.001 | 0.001 | 0.004 | 0.003 | 0.004 | 0.009 | 0.3 | 0 | 0 |
| PDF | orchestration | finalize | 3 | 0.001 | 0.001 | 0.001 | 0.298 | 0.427 | 0.427 | 0.8 | 0 | 0 |
| PDF | orchestration | inventory | 3 | 0.001 | 0.001 | 0.001 | 0.086 | 0.105 | 0.105 | 0.2 | 0 | 0 |
| PDF | orchestration | prepare | 3 | 0.001 | 0.002 | 0.002 | 0.061 | 0.105 | 0.105 | 0.2 | 0 | 0 |
| PDF | orchestration | report | 46 | 0.001 | 0.001 | 0.003 | 0.004 | 0.009 | 0.010 | 0.2 | 0 | 0 |
| PDF | summary | summary_chunk | 24 | 0.001 | 0.002 | 0.003 | 0.254 | 0.309 | 0.362 | 6.0 | 0 | 0 |
| PDF | summary | summary_overview | 3 | 0.001 | 0.001 | 0.001 | 0.160 | 0.240 | 0.240 | 0.5 | 0 | 0 |
| PDF | summary | summary_sections | 3 | 0.001 | 0.001 | 0.001 | 0.073 | 0.131 | 0.131 | 0.3 | 0 | 0 |
| PDF | vlm | enrich_vlm | 3 | 0.001 | 0.001 | 0.001 | 1.882 | 2.552 | 2.552 | 4.6 | 0 | 0 |
