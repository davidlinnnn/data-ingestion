2 process requests; projection timed to served: `retrieval`.
Database clock minus the export machine's: -0.0003 s (round trip 0.0005 s), not applied.

### stages

| format | stage | n | median s | p90 s | max s |
|---|---|---|---|---|---|
| Markdown | declare -> finalize (batch) | 1 | 0.119 | 0.119 | 0.119 |
| Markdown | finalize -> dispatched (outbox) | 1 | 0.218 | 0.218 | 0.218 |
| Markdown | dispatched -> workflow started | 1 | 0.003 | 0.003 | 0.003 |
| Markdown | phase prepare | 1 | 0.016 | 0.016 | 0.016 |
| Markdown | phase parse | 1 | 0.080 | 0.080 | 0.080 |
| Markdown | phase enrich | 1 | 2.418 | 2.418 | 2.418 |
| Markdown | phase finalize | 1 | 0.042 | 0.042 | 0.042 |
| Markdown |   enrich: local (OCR, table status) | 1 | 2.402 | 2.402 | 2.402 |
| Markdown |   enrich: VLM (pictures, formula, code) | 1 | 0.151 | 0.151 | 0.151 |
| Markdown |   enrich: summary | 1 | 0.225 | 0.225 | 0.225 |
| Markdown |   enrich: d3 quality check | 0 | - | - | - |
| Markdown | workflow started -> finalize Activity closed | 1 | 2.580 | 2.580 | 2.580 |
| Markdown |   of which work | 1 | 2.543 | 2.543 | 2.543 |
| Markdown |   of which queue | 1 | 0.010 | 0.010 | 0.010 |
| Markdown |   of which retry | 1 | 0.000 | 0.000 | 0.000 |
| Markdown |   of which workflow task | 1 | 0.027 | 0.027 | 0.027 |
| Markdown |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| Markdown | finalize Activity closed -> canonical accepted | 1 | 0.007 | 0.007 | 0.007 |
| Markdown | canonical accepted -> taken (retrieval) | 1 | 0.044 | 0.044 | 0.044 |
| Markdown | taken -> served (retrieval) | 1 | 0.019 | 0.019 | 0.019 |
| Markdown | finalize -> canonical accepted | 1 | 2.809 | 2.809 | 2.809 |
| Markdown | finalize -> served (retrieval) | 1 | 2.872 | 2.872 | 2.872 |
| PDF | declare -> finalize (batch) | 1 | 0.037 | 0.037 | 0.037 |
| PDF | finalize -> dispatched (outbox) | 1 | 0.911 | 0.911 | 0.911 |
| PDF | dispatched -> workflow started | 1 | 0.010 | 0.010 | 0.010 |
| PDF | phase prepare | 1 | 0.092 | 0.092 | 0.092 |
| PDF | phase parse | 1 | 2.175 | 2.175 | 2.175 |
| PDF | phase enrich | 1 | 0.471 | 0.471 | 0.471 |
| PDF | phase finalize | 1 | 0.035 | 0.035 | 0.035 |
| PDF |   enrich: local (OCR, table status) | 1 | 0.374 | 0.374 | 0.374 |
| PDF |   enrich: VLM (pictures, formula, code) | 1 | 0.057 | 0.057 | 0.057 |
| PDF |   enrich: summary | 1 | 0.067 | 0.067 | 0.067 |
| PDF |   enrich: d3 quality check | 1 | 0.074 | 0.074 | 0.074 |
| PDF | workflow started -> finalize Activity closed | 1 | 2.798 | 2.798 | 2.798 |
| PDF |   of which work | 1 | 2.742 | 2.742 | 2.742 |
| PDF |   of which queue | 1 | 0.013 | 0.013 | 0.013 |
| PDF |   of which retry | 1 | 0.000 | 0.000 | 0.000 |
| PDF |   of which workflow task | 1 | 0.043 | 0.043 | 0.043 |
| PDF |   of which other | 1 | 0.000 | 0.000 | 0.000 |
| PDF | finalize Activity closed -> canonical accepted | 1 | 0.007 | 0.007 | 0.007 |
| PDF | canonical accepted -> taken (retrieval) | 1 | 0.743 | 0.743 | 0.743 |
| PDF | taken -> served (retrieval) | 1 | 0.031 | 0.031 | 0.031 |
| PDF | finalize -> canonical accepted | 1 | 3.726 | 3.726 | 3.726 |
| PDF | finalize -> served (retrieval) | 1 | 4.500 | 4.500 | 4.500 |

### documents

| document | format | state | workflow | finalize -> wf start s | parse s | enrich s | of which d3 s | -> accepted s | accepted -> served s | -> served s | work s | queue s | retry s | wf task s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bb1224:b0 | PDF | succeeded | Completed | 0.92 | 2.18 | 0.47 | 0.07 | 3.73 | 0.77 | 4.50 | 2.74 | 0.01 | 0.00 | 0.04 |
| 8315d1:b0 | Markdown | succeeded | Completed | 0.22 | 0.08 | 2.42 | - | 2.81 | 0.06 | 2.87 | 2.54 | 0.01 | 0.00 | 0.03 |

### activities

| format | lane | activity type | n | queue med | queue p90 | queue max | exec med | exec p90 | exec max | exec sum | retried | not completed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Markdown | inference | enrich_local | 1 | 0.002 | 0.002 | 0.002 | 2.400 | 2.400 | 2.400 | 2.4 | 0 | 0 |
| Markdown | orchestration | (workflow task) | 18 | 0.002 | 0.002 | 0.002 | 0.003 | 0.004 | 0.007 | 0.1 | 0 | 0 |
| Markdown | orchestration | finalize | 1 | 0.002 | 0.002 | 0.002 | 0.040 | 0.040 | 0.040 | 0.0 | 0 | 0 |
| Markdown | orchestration | inventory | 1 | 0.002 | 0.002 | 0.002 | 0.011 | 0.011 | 0.011 | 0.0 | 0 | 0 |
| Markdown | orchestration | parse | 1 | 0.002 | 0.002 | 0.002 | 0.078 | 0.078 | 0.078 | 0.1 | 0 | 0 |
| Markdown | orchestration | prepare | 1 | 0.003 | 0.003 | 0.003 | 0.013 | 0.013 | 0.013 | 0.0 | 0 | 0 |
| Markdown | orchestration | report | 8 | 0.002 | 0.003 | 0.003 | 0.006 | 0.017 | 0.017 | 0.1 | 0 | 0 |
| Markdown | summary | summary_chunk | 1 | 0.002 | 0.002 | 0.002 | 0.106 | 0.106 | 0.106 | 0.1 | 0 | 0 |
| Markdown | summary | summary_overview | 1 | 0.002 | 0.002 | 0.002 | 0.080 | 0.080 | 0.080 | 0.1 | 0 | 0 |
| Markdown | summary | summary_sections | 1 | 0.003 | 0.003 | 0.003 | 0.021 | 0.021 | 0.021 | 0.0 | 0 | 0 |
| Markdown | vlm | enrich_vlm | 1 | 0.001 | 0.001 | 0.001 | 0.150 | 0.150 | 0.150 | 0.1 | 0 | 0 |
| PDF | d3 | check | 1 | 0.001 | 0.001 | 0.001 | 0.073 | 0.073 | 0.073 | 0.1 | 0 | 0 |
| PDF | inference | assemble | 1 | 0.002 | 0.002 | 0.002 | 0.067 | 0.067 | 0.067 | 0.1 | 0 | 0 |
| PDF | inference | enrich_local | 1 | 0.001 | 0.001 | 0.001 | 0.373 | 0.373 | 0.373 | 0.4 | 0 | 0 |
| PDF | inference | parse_group | 1 | 0.002 | 0.002 | 0.002 | 2.094 | 2.094 | 2.094 | 2.1 | 0 | 0 |
| PDF | orchestration | (workflow task) | 21 | 0.001 | 0.002 | 0.007 | 0.003 | 0.003 | 0.006 | 0.1 | 0 | 0 |
| PDF | orchestration | finalize | 1 | 0.001 | 0.001 | 0.001 | 0.034 | 0.034 | 0.034 | 0.0 | 0 | 0 |
| PDF | orchestration | inventory | 1 | 0.001 | 0.001 | 0.001 | 0.013 | 0.013 | 0.013 | 0.0 | 0 | 0 |
| PDF | orchestration | prepare | 1 | 0.003 | 0.003 | 0.003 | 0.088 | 0.088 | 0.088 | 0.1 | 0 | 0 |
| PDF | orchestration | report | 9 | 0.002 | 0.002 | 0.002 | 0.006 | 0.018 | 0.018 | 0.1 | 0 | 0 |
| PDF | summary | summary_chunk | 1 | 0.001 | 0.001 | 0.001 | 0.020 | 0.020 | 0.020 | 0.0 | 0 | 0 |
| PDF | summary | summary_overview | 1 | 0.001 | 0.001 | 0.001 | 0.015 | 0.015 | 0.015 | 0.0 | 0 | 0 |
| PDF | summary | summary_sections | 1 | 0.002 | 0.002 | 0.002 | 0.018 | 0.018 | 0.018 | 0.0 | 0 | 0 |
| PDF | vlm | enrich_vlm | 1 | 0.003 | 0.003 | 0.003 | 0.055 | 0.055 | 0.055 | 0.1 | 0 | 0 |
