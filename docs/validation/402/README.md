# #402 Markdown `main` at 5 MB: the limit, the budgets and the polling time recomputed

## The rule for the seconds per request (written before the 5 MB figure was computed)

`summary_s_per_request` is 4.3 since #396: the largest per-shape p90 of #375's latency per step,
weighted by the requests each 20 MB shape sent, over the chunks and the overview of every shape
(4.21 s, the chunks of zh 20,000), rounded up to a tenth. This ticket recomputes the same
statistic with the same script (`docs/validation/396/latency.py`) and the same latency data, on
the requests the 5 MB shapes send (`shapes.py one`, the table `latency.py` reads). The value
stays 4.3 when the 5 MB figure is within 5 % of 4.3 (4.085 to 4.515 s) and only the comments
change; otherwise the ticket stops and reports.
