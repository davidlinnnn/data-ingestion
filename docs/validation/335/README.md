# #335: the Source API document's examples, from the real routes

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
`retrieval` serves it, `llm-wiki` takes it (a row taken and not yet reported), reports a
failure and then serves it; version 3 changes only the PNG, and a second batch declares the same
content before the first is finalized; the first
batch's request starts, the second batch's first finalize already shows its item `processing`,
following that request (`finalize-following`); canonical processing then rejects version 3
(`PASSWORD_REQUIRED`, cause `source`); the same content sent again is `unchanged`; a second Document is dispatched and never reports, and reading its content before it has any
is `CANONICAL_NOT_READY`; `hr:leave-policy`
is deleted, passes its cleanup target, both projections remove it and the judgment runs; the
second Document is deleted while queued; an expired batch is finalized; a declaration names an
unregistered Resource; a declaration's only item has a file digest cut short.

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

`AllowAll` (the pilot's authorizer) and `FakeObjectStore` (an in-memory object store that serves
the upload route) stand in for the deployment's ports; neither changes what a route returns.

The times in the capture do not agree with each other: the backdated rows sit in the past while
the rest is now, and canonical processing's reports carry fixed `observed_at` times from the
test helper (2026-11-19). responses.json replaces every time with `<time>`, and the document's
examples show times as placeholders the test does not compare, so no captured time reaches the
document.

[`tests/admission/test_guide_examples.py`](../../../tests/admission/test_guide_examples.py) runs
the same scenario. It checks that responses.json is what the scenario returns now, that every
`json` block in [the Source API document](../../api/source-api.md) is marked, and that each example marked `<!-- capture: name -->`
is that response: the same HTTP status, the same keys (a top-level key left out is named in the
marker's `omitted`) and the same values, except strings written as placeholders (holding `…`,
an RFC 3339 time, or a 32-hex trace id).
