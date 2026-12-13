# #605 prototype: replaying what a Source's progress display shows

Throwaway. This branch is archived as a tag and never merged. The answer is on issue #605.

Open `progress-display.prototype.html` in a browser. URL parameters: `s` the scenario id, `t` the
second, `p` the poll policy (`advice`, `fixed5`, `recorded`), `theme` (`light`, `dark`).
`shots/` holds one screenshot per scenario (JPEG), taken with those parameters.

## Where the timelines come from

| Scenarios | Source |
|---|---|
| Source API §6.6 scenarios 1 to 8, a projection's failure and retry, a projection that never takes, an owner reporting its own stage (the driver's scenario 3, one of its four documents) | The e2e driver run locally once (fake models), with this branch's patch to `tools/e2e/run.py` that keeps every changed answer of the request and the Document's status. `data/e2e-polls.json` is that dump reduced to the fields the displays read. The `processing`/`canonical` stretch is lengthened so that finalize to Canonical content equals #586 run 2's real-model median (PDF 55.9 s, Markdown 15.3 s) |
| A long queue, a batch of 17 | #586's 17 papers submitted at once on a kind cluster. No poll was recorded then: `build_burst.py` rebuilds each answer from the api's `status report recorded` lines, the Activity times and the handoff lines (`data/burst17.json`) |
| A retryable failure resent or rerun by the platform, a version the source must fix | Constructed from Source API §6.2 and §7; the driver cannot cause them |

## Rebuild

```sh
scripts/heavy-lock e2e -- .venv/bin/python -m tools.e2e.up --port-base 18900 --run --evidence OUT.json
.venv/bin/python docs/prototypes/request-progress-display/build_burst.py ARCHIVE_DIR docs/prototypes/request-progress-display/data/burst17.json
.venv/bin/python docs/prototypes/request-progress-display/build_page.py OUT.polls.json
```

`ARCHIVE_DIR` is #586's export of the 17-paper run, kept outside git. `build_page.py` without an
argument reads `data/e2e-polls.json`. The scenario texts and findings are in `findings.py`; the
page's view logic is the `Model` script block.
