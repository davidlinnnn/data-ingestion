# #335: the submission guide's examples, from the real routes

[capture.py](capture.py) starts PostgreSQL 17 with Testcontainers, serves the platform API in
process and walks one Document through its life with the scenario in
[`tests/admission/guide_examples.py`](../../../tests/admission/guide_examples.py). It prints every
response and writes them to [responses.json](responses.json), with ids, times and trace ids
replaced by stable placeholders.

```sh
.venv/bin/python docs/validation/335/capture.py
```

The scenario, in order: Source `km` registers `hr-all` and submits `hr:leave-policy` version 2
(a PDF and a PNG, each uploaded by a real `PUT`); canonical processing reports and succeeds;
`retrieval` serves it, `llm-wiki` reports a failure and then serves it; version 3 changes only the
PNG and canonical processing rejects it (`PASSWORD_REQUIRED`, cause `source`); the same content
sent again is `unchanged`; a second Document is dispatched and never reports; `hr:leave-policy`
is deleted, passes its cleanup target, both projections remove it and the judgment runs; the
second Document is deleted while queued; an expired batch is finalized; a declaration names an
unregistered Resource.

The Source and the projections call the routes, and canonical processing reports through
`/report/v1/`. These steps are not routes:

- the adoption of `paper-pdf@1` and the Source's Knowledge Profile (`retrieval`, `llm-wiki`), set
  through their functions as the CronJob and the command do;
- the dispatcher's start, with a fake Temporal starter;
- backdated times: the failure backoff before `llm-wiki` is offered again, the dispatch time past
  `start_deadline_s` (`PROGRESS_STALLED`) and the deletion time past its 10-minute target
  (`DELETION_STALLED`), neither of which a Source can cause; and the batch's `expires_at`,
  backdated instead of waiting 24 hours;
- `deletion.enforce`, the function the `kp-admission enforce` CronJob runs.

[`tests/admission/test_guide_examples.py`](../../../tests/admission/test_guide_examples.py) runs
the same scenario and compares it with every JSON example in the guide that carries a
`<!-- capture: name -->` marker: the guide's keys are the response's (a key left out is named in
the marker's `omitted`), status values are equal, and other values agree in JSON type and
null-ness.
