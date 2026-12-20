# Knowledge Platform admission specification

**Status:** current contract, kept up to date when a decision changes. The implementation
tickets #95–#99, #194, #251 and #268 build from this document. What a
Source sees of a request and a Document (§5.4–§5.8, §7.1, §7.2, §8) was ruled
again on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md)).
The `process` request's part is built (#332, 2026-12-07), the Document's
(§5.6, §5.7, §7.1, #333, 2026-12-08) and the deletion's (§5.5, §5.8, §8,
#334, 2026-12-08). A Source reads its own Documents' Canonical content under `/v1/`
(§5.9), ruled on 2026-12-08 in #76 and built the same day (#472). The
projection handoff of §7.4 was ruled again on 2026-12-05 and 2026-12-06 ([ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)),
simulated in #406 and written into this document on 2026-12-06 (#408). The
handoff is built (#412 to #415, 2026-12-07), and §5.5, §7.1, §7.2 and §8 read
the handoff records it defines. The kept offer of §7.4 (Kept offers) was ruled
on 2026-12-09 (#485), written here (#519) and built by #520.

The buildable contract for
[Design ingestion admission, task status, and infrastructure integration](https://github.com/davidlinnnn/data-ingestion/issues/31).
The decisions and their reasons are in the
[admission design notes](knowledge-platform-admission.md) (rounds 1–5, with
question numbers such as Q9.4). This document states only the current result.
The rules in §6 are also modelled in the
[admission rules prototype](https://github.com/davidlinnnn/data-ingestion/blob/prototype/31-admission-rules/docs/prototypes/admission-rules.prototype.html), whose
19 scenarios pass. Domain terms follow `CONTEXT.md`. The file upload path (why
it is a platform endpoint, the architecture, the sequence diagrams) is the
[document submission guide](knowledge-platform-file-upload.md); what a Source's
developer reads is the [Source API document](../api/source-api.md), with the
generated [`openapi-v1.json`](../api/openapi-v1.json) (#526). §5 here stays the
contract.

Sizing figures marked *unmeasured* are provisional until the cluster-tier
validation (§13) measures them.

## 1. Scope

In scope: document submission through batches, file upload through the
platform, durable admission, dispatch to Temporal, request and document status, Source Deletion,
the projection handoff (§7.4), application retry and the platform scan, the Canonical content reads (§5.9),
retention, and the validation plan.

Out of scope here, with owners:

| Topic | Owner |
|---|---|
| Resource API, grants and authorization decisions | #85 (pilot), #86 (GAM) |
| Stopping disclosure, governance withdrawal, protected status | #56 |
| Custody, retained bytes, Custody Purge | #57 (purge with #56) |
| Canonical processing and the workflow implementation | #80, with the #91 manifest v2 |
| Serving results and filtering | #76 |
| Database deployment and backup, Temporal, configuration loading, topology, observability | #78 |

Deferred: callbacks and webhooks, client cancellation, inline content, filterable
attributes, full-snapshot reconciliation, rename, a Source-facing `reprocess`,
cross-region recovery.

## 2. Sources

A Source is registered by platform configuration (#78 loads it). Admission uses
these fields:

| Field | Meaning |
|---|---|
| `source_id` | Readable fixed string, unique per tenant, of ASCII letters, digits, `-` and `_` (provisional until #86, which may widen it; no maximum length yet); given to the application with its credential; a `source_id` outside this rule, in `KP_CREDENTIALS` or `KP_SOURCES`, makes `api` and `check-config` exit 2 |
| `tenant_id` | Stored on every admission record |
| credentials | Each belongs to exactly one Source and holds one or more of `submit`, `manage_relations` and `read` (§5.9) |
| `projections` | The Knowledge Profile: required Projection Types for readiness |
| `ordering` | `source_version` (default) or `arrival` (§6.3) |
| `default_resource_id` | Optional; one of the Source's own Resource keys (§5.1), within the key rule of §4; one outside it makes `api` and `check-config` exit 2 |
| quota overrides | Optional overrides of §11; from the pilot release an override may only raise a limit (§4) |

Requests never carry a tenant or Source; both come from the credential.

## 3. Resources and data model

Logical records; the physical schema is I1's.

| Record | Key fields | Notes |
|---|---|---|
| `batch` | `batch_id`, `source_id`, `state` (`open`, `finalized`, `expired`), `created_at`, `expires_at`, `finalized_at`, `cleaned_at` (its upload cleanup done, §6.2) | The history of one submission |
| `batch_item` | `batch_id`, `index`, `document_id`, `document_uid`, `status`, `request_id`, `source_revision_id`, `error`, the item as declared (files with lowercase `sha256` and each `media_type` in its matching form, §6.1 rule 2; catalog fields, the Resource's full identifier, whether the document is new, and each carried-over file's `custody_ref`; an item rejected for a value `text` or `jsonb` cannot hold is recorded without the fields that hold one, and one rejected for its `metadata` for any reason without its `metadata`, #455), the placement decisions at declaration and at finalization (`decision_id`, `evaluated_at`, a deny's `reason`) | §5.1 statuses. A file to upload is one not carried over |
| `document` | `document_uid`, `source_id`, `document_id`, `resource_id`, `title`, `source_url`, `metadata`, `deleted_at`, `delete_request_id`, `latest_source_revision_id`, `created_at`, the current Canonical Revision (`current_source_revision_id`, `current_canonical_revision_id`; the two values selection compares, `current_source_revision_sequence` and `current_adoption_sequence`; and `current_adopted_version`, the version that made it), `acceptance_version`, `readiness` (the value last recorded, §7.4 Readiness changes) and `readiness_since` (its `since`, §5.6) | Unique (`source_id`, `document_id`) among documents not deleted. The latest Source Revision of §6.3 and §6.4 is the one finalization created last. The current Canonical Revision is Canonical Acceptance's (below) |
| `source_revision` | `source_revision_id`, `document_uid`, `source_version`, `sequence` (1, 2, … per document in finalization order, unique per document), `files` (`path` → `custody_ref` (§10), `sha256`, `size`, `media_type`, `role`), `outcome` (`pending`, `accepted`, `rejected`, `failed`), `created_at` (when finalization created it; §6.4 leaves it, §5.9) | One per change of content from the latest Source Revision (§6.3). Under `ordering: source_version`, its `source_version` is the highest submitted while it is the latest (§6.4) |
| `request` | `request_id`, `kind` (`process`, `delete`), `document_uid`, `source_revision_id`, `state`, `initiator` (`source`, `operator`, `platform`), `retry_of`, `batch_id`, `priority`, `adopted_version`, `adoption_sequence`, `trace_id`, timestamps, `error`, `attempt_id` (the current attempt, §7.3), `last_report` and `reported_at` (the current attempt's last report taken, and when); from ADR-0017, built for a `process` request (#332): `final_state` and `final_at` (the state a Source is shown once it is final, and when: the response's `state` and `terminal_at`; recorded for `succeeded`, `cancelled` and a success that formed no Canonical Revision, never for a stored `failed`, which is final as stored; never for a `delete` request, whose stored `state` `enforced` and `terminal_at` are its final state and when, as every image records them, #334), and `projections` (the required projections, recorded when canonical processing succeeds, or for a `delete` request when the deletion is recorded, with any other projection whose record held the Document then; their rows as recorded when the request becomes final, a `delete` request's at the judgment) (§5.5) | `request_id` equals the Temporal workflow ID. `state` and the stored `terminal_at` keep their meaning: the state canonical processing left and when it ended, which the scan's intervals read (§9). What a Source is shown derives from them (§5.5). `batch_id` is the batch whose declaration or finalize made the request (§6.2, §6.4), `null` for a request of the scan (§9) and for a `delete` request; it keeps that value after the batch's records are removed (§11), which happens no earlier than the request answers `404` (§5.5) |
| `canonical_revision` | `canonical_revision_id` (`crv_` and the request id's 32 hex digits), `document_uid`, `source_revision_id`, `request_id`, `adopted_version`, `adoption_sequence`, `content_ref`, `content_sha256`, `content_size`, `accepted_at`, `purged_at` | An accepted Canonical Revision, one per request, fixed once written (ADR-0003) except for `purged_at`. `content_ref` is the candidate's `ref`, checked to be the revision's own key (§7.3). `purged_at` is set when the revision's objects are purged (#267 sets it on every revision of the Document, #269 on a replaced revision); the reads then answer `CONTENT_NOT_RETAINED` and never read `content_ref` (§5.9) |
| `withdrawn_version` | `media_type`, `version`, `withdrawn_at` | Processing Profile versions withdrawn per main-file media type (#57 B6); written by declarative adoption (#261) |
| `outbox` | `request_id`, `available_at`, `attempts`, `dispatched_at` | Written in the same transaction as the request |
| `idempotency_key` | (`source_id`, key), body hash, stored HTTP status and response, `created_at` | 24 hours |
| `intake_quota` | `source_id`, `tokens`, `refilled_at` | The token bucket of §11 |
| `adoption` | `sequence`, `tenant_id`, `media_type`, `adopted_version` (none on a declared cancellation), `adopted_at`, `cancelled_at`, `declaration` (none on a row of the local `adopt` command), `refresh` | The adoption record, below. Unique (`tenant_id`, `media_type`, `declaration`) |
| `adoption_check` | `check_id`, `tenant_id`, `media_type`, `version`, `attempt`, `started_at` | Each test workflow of the adoption gate (below). Unique (`media_type`, `version`, `attempt`) |
| `adoption_run` | `tenant_id`, `media_type`, `result`, `reason`, `runs` | `apply-adoption`'s runs counted by result and reason, for the `api`'s gauges (below) |
| `adoption_status` | `media_type`, `tenant_id`, `result`, `reason`, `since` | Each media type's latest result and reason, and when the result last changed |

Constraints:

- At most one `process` request in `queued` or `processing` per
  (`document_uid`, `source_revision_id`): a partial unique index (Q9.7a).
- Finalization and re-declaration are serialized per document (row lock on the
  document). Each reads the latest Source Revision after the operation before it
  on that document has committed, so §6.3 orders against a version §6.4 recorded
  meanwhile.
- `source_revision.outcome` is set by canonical processing outcomes of
  Source-initiated and operator requests; platform refreshes (`initiator:
  platform`) never change it (round 3 R2), except that Canonical Acceptance
  (below) makes every accepted revision's Source Revision `accepted`, a
  refresh's included. A Source Revision is `accepted` exactly when it has a
  `canonical_revision`. When such a `process` request ends,
  whether a status report (§7.3) or the reconciler (§9) records it first, its
  Source Revision's outcome follows in the same transaction:

  | The request ends | `source_revision.outcome` |
  |---|---|
  | `failed` with `VERSION_WITHDRAWN` (§9) or `DOCUMENT_DELETED` (§8) | unchanged: neither says anything of the revision |
  | `failed`, any other error whose `error.metadata.cause` is `source` | `rejected` |
  | `failed`, any other error, `WORKFLOW_ENDED_WITHOUT_RESULT` included | `failed` |
  | `succeeded` | `pending`; `accepted` in the same transaction when it forms Canonical Acceptance (below) |

  An `accepted` outcome stays: a later request, whatever its outcome, does not
  undo the acceptance. A request that has ended keeps its outcome; whichever of the two
  records it first wins.
- A declaration in which every item is rejected keeps no record, its placement
  decisions included. An item rejected at finalization before its placement
  re-check still records that re-check's decision.

The adoption record (#96) names the Processing Profile version that new
`process` requests run, by the media type of the main file: the pilot has one
profile per file format. It is declared in the deployment repository and applied
by a CronJob (#261, ADR-0016): nobody runs a command inside a pod in the
company's production clusters. The deployment values hold one entry per media
type (its `declaration` number is not a batch declaration of §5.1):

```yaml
adoption:
  application/pdf:
    declaration: 12        # raised by one at every change
    version: paper-pdf@3   # or none: the media type has no version
    refresh: none          # none, all or {made_by: [paper-pdf@2]}; required
    withdrawn: []          # versions withdrawn, for example [paper-pdf@2]
    kept: []               # higher versions not withdrawn on a downgrade, for example [paper-pdf@4]
  text/markdown:
    declaration: 1
    version: markdown@1
    refresh: none
    queues: [orchestration, inference, vlm, summary]   # optional: the queues the profile declares
```

`queues` lists the task queues the version's Processing Profile declares, a
copy of its profile file's list (#344): admission does not read profile files
(#207), and nothing checks that the two agree. It must name `orchestration`,
where every start goes (§10), and no queue twice; otherwise the entry is refused
(`bad_declaration`); a name is lowercase letters, digits and `-`. Left out,
the version has the five queues of a profile that declares none:
`orchestration`, `inference`, `vlm`, `summary` and `d3`, so an entry for a
profile without `d3` (Markdown) must state `queues`, or it waits with
`queues_not_polled` for as long as it is left out. `queues` is read only while
the entry waits at the gate (rule 4) and is not recorded: once the version is
adopted it has no effect, and raising `declaration` for a `queues` change alone
writes a new adoption record with a new `sequence`.

The chart passes the mapping to `kp-admission apply-adoption --tenant <tenant>`
as JSON in `KP_ADOPTION`. Each run takes each media type in turn; a media type
that fails a rule is refused (logged, exit 1) and nothing of it is written,
while the others go on:

1. A media type that has an adoption record but no entry is refused
   (`media_type_missing`): a mistake in the values must not refuse every
   submission. An entry that does not parse is refused (`bad_declaration`):
   `refresh` is required, a cancellation (`version: none`) takes `refresh:
   none`, and `queues`, when present, names `orchestration` and no queue twice.
2. A `declaration` not above the highest one applied for the media type is
   skipped when its version, refresh scope and withdrawn versions equal those of
   the record in effect (the highest `sequence`) and the withdrawn versions
   recorded; otherwise it is refused (`declaration_not_raised`). Comparing with
   the record in effect, not the older one of the same number, refuses values
   reverted whole. A pod that starts late with an older ConfigMap is refused
   too, so an alert counts consecutive refusals.
3. The rules (`version_withdrawn`, `withdrawn_removed`,
   `downgrade_undeclared`): a withdrawn version, declared or recorded, is never
   adopted; a recorded withdrawn version stays in the entry; a version lower than
   one of the same profile adopted before needs each such higher version in
   `withdrawn` or `kept`, so reverting the version line alone is refused.
   `kept` answers this check only and is not recorded: whether that version's
   documents are redone is the refresh scope's, and every later entry for the
   lower version repeats it.
4. The gate (`kp_admission.gate`), for a version, not a cancellation; until it
   passes the run writes nothing and the next one tries again (`waiting`):
   - The version's Worker Deployment has a current build polling every queue
     of the entry's `queues`, and its routing change is `COMPLETED`. A wait
     with reason `queues_not_polled` logs the queues not polled. A change still
     `IN_PROGRESS` ten minutes after the current build changed
     (temporalio/temporal#11842) passes on the rest of the gate, logged with
     reason `routing_in_progress`.
   - For a version not adopted through the gate before (a row of the local
     `adopt` command does not count): a test workflow of the version on that build
     returned `outcome: complete` with a well-formed `candidate` (§7.3; required
     from #81). Temporal reads a workflow `COMPLETED`
     whatever its outcome, so the gate reads its result. The CronJob starts it
     itself, with workflow ID `chk_` and 32 hex digits, a new `document_uid`
     each time, and the synthetic test document admission ships for the media
     type, which it writes to the custody bucket under `checks/` when missing:
     for PDF a page (`kp_admission/check.pdf`), for Markdown a main file
     (`kp_admission/check.md`) and the PNG attachment it refers to by relative
     path (`kp_admission/check.png`). A media type with no test document waits
     with reason `no_check_file`. A later run reads the result; a failed one is
     replaced by a new one ten minutes after it started (reason `check_failed`
     until then), since each costs model calls; one version has one at a time
     (`adoption_check`), except that two runs overlapping as one starts it may
     start a second. The log line of each start and failure names its
     `check_id`.
     Admission answers the test workflow's status reports `202` and records
     nothing. A version adopted before runs none: a rollback often happens while a
     model service is down.
5. One transaction locks the media type's latest adoption record, checks steps
   2 and 3 again (a pod that waited at the gate must not apply over a newer
   entry), then writes the adoption record with the next `sequence` of
   the deployment, its `declaration` and `refresh`, and the new withdrawn
   versions. A cancellation is a record with no version, cancelled when written.

A gate that cannot answer (Temporal or storage unreachable) leaves its media type
waiting with reason `gate_unavailable` and the run fails (exit 1); the next run
tries again.

Each run logs one line per media type (`media_type`, `declaration`, `version`,
`result`, `reason`) and records the result in `adoption_run` and
`adoption_status`, since the CronJob's pod is gone before any scrape. The `api`
measures them every 15 seconds: `kp_admission_adoption_runs` (runs by media type,
result and reason; it only rises), `kp_admission_adoption_status` (1 on each media
type's latest result and reason) and `kp_admission_adoption_status_seconds` (how
long that result has held, across changes of reason). Alerts on a refusal or a
long wait use these (#78).

`kp-admission adopt --tenant <tenant> [--refresh <scope>] <media_type>
<version>` and `kp-admission cancel-adoption --tenant <tenant> <media_type>
<version>` stay for local development and tests. Neither checks the gate or
the rules above, and `--refresh` defaults to `none`.

- Each adoption is a row with the next `sequence` of the deployment. A request
  copies its media type's `adopted_version` and that row's `sequence`, as its
  `adoption_sequence`, when it is made (§10), and keeps both: no later adoption
  or cancellation changes a request already made.
- The counter is deployment-wide, not kept per Source as the admission design
  record's R1a first wrote: in the pilot no Source pins a version, and
  current-revision selection compares the sequences of one document's requests
  only, for which a deployment-wide counter rises as a per-Source one would.
  When Sources select profiles, the count moves per Source.
- A media type's adopted version is the one of its highest `sequence`, unless
  that row is cancelled. Each applied entry is a new row, the same
  version with a new refresh scope included; the `adopt` command makes none
  for the version and scope already adopted. Rolling back from `N+1` to `N` is
  adopting `N` again, with `N+1` withdrawn or kept, which supersedes `N+1` with
  no gap. The refresh scope of the latest row of a Document's main-file media
  type is the one #98's scan reads.
- A cancellation leaves the media type without a version: it never falls back to
  an earlier one, whose workers may be retired. Adopting again makes a new row.
  A cancellation waits for the batch declarations and finalizations that read
  the row it supersedes; no request is made under that version after it commits.
- A request that names a version with no workers is not refused; it waits as
  backlog (profiles README, P1). Retiring a version therefore also waits until no
  queued or processing request names it.
- The record governs which version new requests run. Which accepted revision
  is a document's current one is Canonical Acceptance's selection (below).
- A main file whose media type has no adopted version is `UNSUPPORTED_FORMAT`,
  at declaration (§6.1 rule 2) and at finalization (§6.2 step 4). A main
  file's type is looked up in the matching form of §6.1 rule 2, and nothing
  changes an adoption key, so the values name each media type in that form, such
  as `text/markdown`. A key in another form is never matched; through the CronJob
  a first adoption of it waits at the gate, with `no_check_file` once the
  version's workers are ready.
- Before the first batch declaration, the values adopt `paper-pdf@1` for
  `application/pdf` and the CronJob has applied them.

**Canonical Acceptance** (#251, #57 scopes 2–4) is the commit of the
transaction that records a `process` request `succeeded`, when that transaction
records a Canonical Revision. Whichever of status intake (§7.3) and the
reconciler (§9) records the success first runs it, and both pass the run's
candidate (§7.3) into the same function. In that transaction, in order:

1. It serializes with every other transaction on the Document (finalization,
   deletion, another acceptance) before it touches the request. On PostgreSQL:
   the Document's row is locked, then the request's, and every transaction that
   ends a request takes them in this order, which #98 relies on. A request that
   has ended changes nothing.
2. The request becomes `succeeded`.
3. No acceptance forms when the Document is deleted (§8), the success carries
   no candidate, the candidate's `ref` is not the revision's own key (§7.3), or
   the request's `adopted_version` is among the withdrawn versions of its main
   file's media type at that moment. The Source Revision is not made
   `accepted`: it keeps the outcome the table above gives it, no
   Canonical Revision is recorded, the current one stays and no handoff record
   is raised (§7.4). Each reason is counted (`kp_admission_not_accepted_total`,
   `reason` `document_deleted`, `no_candidate`, `ref_mismatch` or
   `version_withdrawn`) and logged. The `ref` check exists because reads
   follow a revision's `ref`: a wrong or forged report must not point one
   Document's revision at another Document's object.
4. Otherwise the Canonical Revision is recorded and its Source Revision becomes
   `accepted`.
5. It becomes the Document's current Canonical Revision when the Document has
   none, or when it is of a Source Revision with a higher `sequence`, or of the
   same one under a higher `adoption_sequence`. A lower or equal candidate
   leaves the current one. Completion time does not count, so results that
   arrive in any order leave the same current revision. A new current revision
   raises the Document's handoff records in the same transaction (§7.4).

- A success writes the Document on every path, `acceptance_version` when it
  forms no acceptance or loses, so that on MongoDB a concurrent deletion
  conflicts with it (#239).
- Selection compares a candidate with the current revision only, once. That
  holds while nothing clears a current revision: the pilot has no governance
  withdrawal, and a failed redo after a withdrawn version keeps serving the
  revision it had (user, 2026-11-22). Adding withdrawal or invalidation changes
  this rule.
- A withdrawn version is never the adopted one: declarative adoption (#261)
  refuses to adopt it. Withdrawing takes no lock on the Document, so a result
  accepted just before the withdrawal stays, as every revision already current
  does; #98's scan redoes those Documents under the adopted version, and the
  result wins as a higher `adoption_sequence` of the same Source Revision.
- Canonical processing hands over candidates; it does not choose the current
  revision.

## 4. API conventions

- Base path `/v1`; snake_case JSON; RFC 3339 UTC times; AIP-158 pagination
  (`page_size`, `page_token`, `next_page_token`).
- Compatibility (ruled 2026-12-09, #526). Four routes are additive-only from
  2026-12-09: `PUT /v1/resources/{key}`, `POST /v1/batches`,
  `PUT /v1/batches/{batch_id}/items/{index}/files/{path}` and
  `POST /v1/batches/{batch_id}/finalize`. A change may add a route or an
  optional field; it may not rename or remove a field, change what a field,
  value or status code means, or add a required field, in the request or the
  response of any of the four (finalize's response included, though
  `GET /v1/batches/{batch_id}` shares its shape). The other `/v1/` routes are not bound by this
  until the pilot release, and are additive-only from it on. A client ignores
  a response field it does not know. On the four routes (ruled 2026-12-10,
  #526), a new error `reason` or a new `rule` in an error's `metadata` counts
  as additive, and may refuse an item accepted today (content screening, for
  one); an existing reason keeps the cases it names. A client that does not
  know a reason follows the Source API document's default for it. A new batch
  `state`, or a new value of an item's own `status` (`declared`, `unchanged`,
  `rejected`, `expired`), does not count: a new one is a new route. An accepted
  item's `status` is its request's state and follows the request route's rule.
  The limits these routes enforce that are marked provisional may change until
  the pilot release; from it on a limit may be raised, never lowered, and a
  per-Source quota override may only raise it ([ruled 2026-12-10, #526](https://github.com/davidlinnnn/data-ingestion/issues/526#issuecomment-7558147781)).
  File size stays the deployment's setting.
  One exception to the additive-only rule (ruled 2026-12-16: the characters
  in [the handoff on #115](https://github.com/davidlinnnn/data-ingestion/issues/115#issuecomment-7768952713),
  the exception recorded on [#635](https://github.com/davidlinnnn/data-ingestion/issues/635)):
  `PUT /v1/resources/{key}` refuses a key that is not 1 to 200 ASCII
  letters, digits, `-` and `_` with `400 INVALID_ARGUMENT`, the answer a
  201-character key already gets, judged like it after authentication and
  before the credential's permission. A key registered before the rule keeps
  working: it is read, listed and deleted, and documents are declared into
  it; registering it again is `400`. The character rule is provisional until
  #86 gives the authorization service's own rule: widening it is additive,
  narrowing it is not.
- Authentication: the Source credential (pilot service-account token, §2).
- Errors follow AIP-193:

```json
{
  "error": {
    "code": 409,
    "status": "FAILED_PRECONDITION",
    "message": "The batch expired.",
    "details": [
      { "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "BATCH_EXPIRED", "domain": "admission.knowledge-platform" }
    ]
  },
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

- `trace_id`: every request to the platform API has one, the internal authz
  API included. It is the trace id of the request's `traceparent` header (W3C
  Trace Context: 32 lowercase hexadecimal characters); when the header is
  absent or invalid, the platform generates one. A caller is not required to
  send the header. Every response returns the value in the `X-Trace-Id` header,
  and an error returns it in its body as well. The platform writes it on each
  log line and on every request record the call creates (§3), so one value
  joins the caller's log, the platform's log and the workflow. It is not
  `request_id`, which names one accepted processing or deletion request.
  W3C Trace Context defines no response header, so `X-Trace-Id` is the
  platform's own name. An `x-request-id` header is logged when present and is
  not part of this contract.
  [#204](https://github.com/davidlinnnn/data-ingestion/issues/204) builds the
  shared handling.
- Item errors inside results use `{ "reason": "…", "message": "…" }`. An item
  refused as `INVALID_ARGUMENT` adds `metadata` with the `field` and the `rule`
  it breaks (§6.1, §12):

  ```json
  { "reason": "INVALID_ARGUMENT", "message": "files.1.sha256 is not 64 hexadecimal characters.",
    "metadata": { "field": "files.1.sha256", "rule": "FILE_SHA256_FORMAT" } }
  ```

  `field` is the path of the field in the item: field names joined by `.`, an
  array position written as its number, counted from 0 (`files.1.path`,
  `resources.0`), and a
  top-level `metadata` key (`metadata.km_folder`), below which a path never
  goes, so everything after `metadata.` is that key, even one holding a `.`.
  Neither `field` nor `message` holds a nested key or any value the Source sent.
  Prefixed with `body.items.<index>.`, `field` is the form in which a
  whole-request `400` names a field (`body.items.0.files.1.path`). `metadata` is
  present only for `INVALID_ARGUMENT` today; other reasons may gain keys later.
  `message` is for people and may be reworded: a client compares `reason` and
  `rule`, never `message`.
- Protected things the caller cannot see return `404`; a missing permission of
  the caller's own credential returns `403` (Q3.7).
- A path or query parameter whose value holds U+0000, which PostgreSQL's text
  cannot store, never reaches the database
  ([#458](https://github.com/davidlinnnn/data-ingestion/issues/458)). Under
  `/v1/`, `/report/v1/`, `/handoff/v1/` and `/authz/v1/`, and on `/healthz`, it is
  `400 INVALID_ARGUMENT`, whether or not the route declares the parameter, as a
  parameter over its length limit is: judged after
  authentication (`401` stays first) and before the route's other checks, so a
  credential's permission, the body, `Content-Length` and a `chk_` request id
  (§7.3) do not change the answer (a body that is not JSON keeps its own `400`
  message). The message names the parameter, `path.<name>` or `query.<name>`
  (a query name of letters, digits and `_`, at most 64 characters; any other is
  `query`), never the value. The `/read/v1/` reads of §5.9 answer such a `document_uid` or
  `canonical_revision_id` as one that does not exist (a `{reference}` of the
  wrong form is still judged first) and ignore a query parameter. A lone
  surrogate cannot arrive: decoding a
  URL replaces invalid UTF-8 with U+FFFD.

## 5. Endpoints

### 5.1 Declare: `POST /v1/batches`

Header `Idempotency-Key` (optional, recommended; at most 255 characters). A
repeat with the same key and body within 24 hours returns the stored response;
one with another body is `422 IDEMPOTENCY_KEY_REUSED`. Two bodies that differ
only in a `metadata` nested deeper than 8 levels (§11) count as the same body and
the second gets the first's stored response: that item is rejected either way,
so the answer is the same. A repeat that arrives
while the first is in progress returns the first's response once it commits;
until then it may get a `429` or `503` to retry. Body:

```json
{
  "items": [
    {
      "document_id": "hr:leave-policy",
      "source_version": "3",
      "title": "Leave policy",
      "source_url": "https://km.example/hr/leave-policy",
      "resources": ["hr-all"],
      "uploaded_by": "sso:user-1",
      "metadata": { "km_folder": "HR/Policies", "owner_team": "hr-ops" },
      "files": [
        { "path": "policy.pdf", "role": "main", "sha256": "9f2c…", "size": 18342, "media_type": "application/pdf" },
        { "path": "assets/flow.png", "role": "attachment", "sha256": "1ab0…", "size": 220114, "media_type": "image/png" }
      ]
    }
  ]
}
```

An item requires `document_id` and `files`, and a file all five of its fields.
`source_version` is required under `ordering: source_version` (§6.1 rule 3), and
`resources` for a new document of a Source without a default Resource (rule 5).
`title`, `source_url` and `metadata` are optional (§6.5): invalid `metadata`,
a `title` or `source_url` over its limit (§11), or a string or key in any of the
item's fields holding U+0000 or a lone surrogate, rejects the item with
`INVALID_ARGUMENT` (§6.1 rule 1), whose error names the field and the rule
(§4, §12). An item over the number of files or the
file list size of §11 is rejected with `TOO_MANY_FILES` or
`FILE_LIST_TOO_LARGE` (§6.1 rule 1). A lone surrogate in a file's `path` or
`media_type` fails the whole request with `400` instead: their length check
comes before the item rules. An item rejected for a `document_id` holding either
is answered and recorded with `document_id` `""`; the Source matches it to its
item by `index`. A field the item does not define is ignored and not checked.
`uploaded_by` is optional: the identity of the person who submitted the
document, as the Source asserts it. It is recorded with the item and is neither
used for authorization nor proof that the person acted (Q3.8).

Response `201`:

```json
{
  "batch_id": "bat_01J…",
  "state": "open",
  "expires_at": "2026-10-22T09:00:00Z",
  "items": [
    { "index": 0, "document_id": "hr:leave-policy", "document_uid": "doc_7f3…", "status": "declared",
      "uploads": [ { "path": "assets/flow.png", "method": "PUT", "url": "https://kp.example/v1/batches/bat_01J…/items/0/files/assets/flow.png" } ],
      "carried_over": ["policy.pdf"] }
  ]
}
```

Each `uploads[]` entry names the platform endpoint of §5.2 for one file; it is
valid until the batch is finalized or expires. `url` is an absolute URL on
the platform's public origin, the one Sources call (a deployment setting, not
the address a request reached), and `method` is `PUT`. A client uploads to the
`url` as returned and does not build it, sends its credential to that origin
only, and ignores response fields it does not know, so that a later version can
add one (API review of 2026-11-19, recorded in the
[design notes](knowledge-platform-admission.md#api-review-on-2026-11-19)).

A `resources` value is the Source's own key for a Resource it has registered
through the Resource API
([ADR-0013](../adr/0013-resource-identified-by-source-key.md),
[#114](https://github.com/davidlinnnn/data-ingestion/issues/114)). Under a
Source credential the key appears alone, in requests and in responses. The
platform's records hold the full identifier, which names the Source as well.

Item `status` after declaration:

| Status | Meaning |
|---|---|
| `declared` | Waiting for upload and finalization; `uploads` lists only changed files |
| `unchanged` | Content equals the latest Source Revision; catalog fields and metadata applied; carries the `request_id` of that revision's newest request that is not a platform refresh, when there is one (§6.4); final |
| `queued` | Same content with a request already active, or a retry after a platform failure; carries `request_id`; finalize does not change it, and it is final when its request is (§5.4) |
| `rejected` | Carries `error`; final |

Later statuses: `expired` (never finalized), then for admitted items the
request's `queued`, `processing`, `succeeded`, `failed` or `cancelled`, as
§5.5 shows them (ADR-0017; built on 2026-12-07, #332).

Whole-request outcomes: `400` (malformed, `TOO_MANY_ITEMS`), `401`, `403`,
`422 ALL_ITEMS_REJECTED` (no batch is created; the body lists every item's
outcome in `items`, beside `error`), `422 IDEMPOTENCY_KEY_REUSED`,
`429 RATE_LIMITED`, `503 AUTHZ_UNAVAILABLE`, `503 ADMISSION_PAUSED`, `503`
while the database is unavailable. Every `429` and `503` carries `Retry-After`.

A batch in which no item is `declared` is created `finalized`.

### 5.2 Upload: `PUT /v1/batches/{batch_id}/items/{index}/files/{path}`

One request per file listed in the item's `uploads`, authenticated with the
Source credential like every other call; there is no separate upload grant.
`{path}` is the declared file path. `Content-Length` is required and must equal
the declared `size`; `Content-Type` may carry the declared `media_type`, and its
value is not checked (the platform checks the bytes, below). The body is the
file's bytes in one request:
no multipart form, no chunked encoding, no resumption.

The platform streams the body into storage, computing the SHA-256 and counting
bytes as it goes, and stops the transfer as soon as the bytes exceed the
declared `size`. The object appears, at its custody key (§10), only once its
size, SHA-256 and media type are verified. There is no separate staging store:
a staged file is one in place and not yet admitted. Outcomes:

| Outcome | Response |
|---|---|
| Bytes staged; size, SHA-256 and detected media type equal the declaration | `204` |
| `Content-Length` absent | `411 LENGTH_REQUIRED` |
| `Content-Length`, or the bytes received, differ from the declared `size` | `400 SIZE_MISMATCH`; nothing is staged |
| SHA-256 differs from the declaration | `422 DIGEST_MISMATCH`; nothing is staged |
| Detected media type differs from the declaration | `422 MEDIA_TYPE_MISMATCH`; nothing is staged |
| Storage or the database does not answer during the upload | `503 UNAVAILABLE` with `Retry-After`; the file may be staged or not; repeating the whole request is safe either way |
| Batch finalized | `409 BATCH_FINALIZED` |
| Batch expired | `409 BATCH_EXPIRED` |
| Unknown batch or item, or a path not in the item's `uploads` (carried-over files included) | `404` (a `{batch_id}` or `{index}` that is not one, `400 INVALID_ARGUMENT`) |

The platform detects the media types whose leading bytes have a fixed signature:
`application/pdf` (its header within the first 1024 bytes), `image/png`,
`image/jpeg`, `image/gif`, `image/webp` and `image/tiff`. It compares the
detected type with the declared type in its matching form (§6.1 rule 2), the
same for a main file and an attachment (`IMAGE/PNG; x=y` is `image/png`);
another name for a type, such as `image/jpg`, is not that type. A declared type that it
detects must be the detected one; a declared type that it cannot detect, such as
`text/markdown`, stands unless the bytes begin with a type it detects (user ruling of 2026-11-19,
[#194](https://github.com/davidlinnnn/data-ingestion/issues/194)). The main
file's media type selects the Processing Profile (§3), so an adopted main-file
format without a signature is routed by the Source's declaration.

A repeated `PUT` of the same path changes nothing: a staged file already holds
the declared bytes. Files of one item, and of different
items, may be uploaded in parallel. A client that loses the connection repeats
the whole request. Uploads are accepted until the batch is finalized or expires
(§11); staged files of rejected or expired items are deleted (§6.2).

Changed on 2026-11-07: this endpoint replaces the storage-native upload grant
(presigned URL or SAS) that company policy excluded on 2026-10-30. The reasons
and the options compared are in the
[document submission guide](knowledge-platform-file-upload.md).

### 5.3 Finalize: `POST /v1/batches/{batch_id}/finalize`

No body. Response `202` with the batch and every item, admitted items carrying
`request_id` and `source_revision_id` (an `unchanged` item carries both too,
the request when there is one, §6.4). Repeating it returns the same batch with
the same requests; item statuses follow their requests (§5.4).
`409 BATCH_EXPIRED` for an expired batch; `422 ALL_ITEMS_REJECTED` when every
item of the batch ends rejected (the batch is still finalized and no request is
created). `503 UNAVAILABLE` with `Retry-After` when storage cannot say whether
the files are in place (§6.2); the batch stays open and nothing changes. A pause
does not block finalization (Q10.1e).

### 5.4 Batch: `GET /v1/batches/{batch_id}`

```json
{
  "batch_id": "bat_01J…", "state": "finalized",
  "created_at": "…", "finalized_at": "…",
  "counts": { "succeeded": 1, "processing": 1, "unchanged": 1, "rejected": 1 },
  "items": [ { "index": 0, "document_id": "A", "status": "processing", "request_id": "req_…" } ],
  "next_page_token": ""
}
```

Item statuses follow the item's own request, in the state §5.5 shows: an item
is `processing` until its request is final. An `unchanged` item stays
`unchanged`; the request it names is for following (§6.4). A batch is history, not the document's current state. (Ruled on 2026-12-03,
ADR-0017; built on 2026-12-07, #332.) A batch answers `404` 30 days after it has
ended (§11), so never before a request it made: that request is named by one of
its `queued` items, and keeps its `batch_id` after the batch's records are
removed (§3, §5.5). Not built: #250 builds the `404` and the removal.

### 5.5 Request: `GET /v1/requests/{request_id}`

Ruled on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md))
and rewritten on 2026-12-06 for [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
(#408): the projections' rows and the delete request's rows read the handoff
records of §7.4. Built on 2026-12-07 for a `process` request (#332), and on
2026-12-08 for a `delete` request (#334) and for a row's `taken_at` (#469).

```json
{
  "request_id": "req_01J…", "kind": "process", "state": "processing", "phase": "projections",
  "document_id": "A", "document_uid": "doc_…", "source_revision_id": "srv_…", "source_version": "3",
  "initiator": "source", "retry_of": null, "retried_by": null, "batch_id": "bat_…",
  "created_at": "…", "updated_at": "…", "terminal_at": null,
  "projections": [
    { "projection": "retrieval", "state": "served", "error": null, "taken_at": null, "details": null },
    { "projection": "llm-wiki", "state": "failed",
      "error": { "domain": "llm-wiki", "reason": "…", "message": "Processing failed for a platform reason; the platform owner is alerted.",
                 "retryable": true, "metadata": { "cause": "platform" }, "occurred_at": "…" },
      "taken_at": "…",
      "details": { "stage": "synthesize", "progress": { "done": 2, "total": 5, "unit": "stages" } } }
  ],
  "error": null,
  "trace_id": "…",
  "details": { "attempt_id": "…", "seq": 7, "stage": "finalize", "progress": null }
}
```

A `process` request shows `queued`, `processing`, `succeeded`, `failed` or
`cancelled`. A `delete` request shows `processing` or `succeeded` (below, §8).
Visible immediately after `202`, before any workflow exists.

**What is stored and what is shown.** The request record keeps the state that
canonical processing left: `queued`, `processing`, `succeeded` or `failed`
(§3). Every rule inside admission reads that stored state: the
one-active-request constraint (§3), the Source Revision's outcome (§3),
dispatch, the reconciler and the scan (§9), and the resend rule (§6.4). An
*active* request, there and in the rest of this document, is one whose stored
state is `queued` or `processing`; a request that waits for projections is not
active. In the same way a request *ends* when its stored state becomes
`succeeded` or `failed` (§3, §7.3, §9 use the word so), and is *final* when
the state a Source is shown stops changing; §5.4 and §11 count from the final
state. The response derives `state` and `phase` from the stored state. The
first row that holds decides (a request that ended before #332: below):

| Stored state | And | `state` | `phase` |
|---|---|---|---|
| any | the Document's deletion was recorded (§8) before the request showed `succeeded` or `failed` (one that fails after a deletion an earlier image recorded: §13) | `cancelled` | `null` |
| `queued` | | `queued` | `null` |
| `processing` | | `processing` | `canonical` |
| `failed` | | `failed` | `null` |
| `succeeded` | no `canonical_revision` of this `request_id` exists | `failed` | `null` |
| `succeeded` | the request is settled (below) and one of its rows is `failed` | `failed` | `null` |
| `succeeded` | the request is settled (below) | `succeeded` | `null` |
| `succeeded` | otherwise | `processing` | `projections` |

`succeeded`, `failed` and `cancelled` are final: once a request shows one, it
never changes. The platform records `succeeded`, `cancelled`, the `failed`
of a success that formed no Canonical Revision, and the `failed` of a request
settled with a `failed` row when the request reaches it; a stored `failed` is
final as it is stored and is never recorded again.
`terminal_at` is that moment, `null` before:

- `failed`: the end of canonical processing, which is the report's
  `observed_at`, or the workflow's close time when the reconciler records it;
  for a request settled with a `failed` row, the settling.
- `succeeded`: the settling.
- `cancelled`: the deletion.

"Before the request showed `succeeded` or `failed`" is decided by the order of
transactions on the Document's row, not by comparing times: recording a final
state locks the Document, as recording a deletion does.

A request waiting for projections stays `processing` until it settles or its
Document is deleted. It has no time limit that ends it; a row past its
deadline shows `PROGRESS_STALLED` (§7.2). A client that needs only the
Canonical content does not wait for `succeeded`: the content exists from the
`projections` phase on, and the Document's `canonical` says so (§5.6).

`cancelled` is a word a Source is shown. No workflow is cancelled: a request
already started runs on, and its result is discarded (§8; Q10.3 stands).

A request that ended before this section is built keeps what it showed: its
stored state and stored `terminal_at` become its final state, with no rows.

**The projections' rows.** `projections` is empty until canonical processing
succeeds, and stays empty for a request whose canonical processing failed or
formed no Canonical Revision. From then on it
has one row for each projection the Source's Knowledge Profile required at that
moment. A projection the Source removes later leaves the set; one it adds later,
even one it removed, does not join it. With R the request's Source Revision, the first row that
holds gives the projection's `state`:

| `state` | Condition | Final |
|---|---|---|
| `served` | The projection serves R, or a later Source Revision of the Document (§7.1 says what serving is) | Yes |
| `skipped` | Its record in the Document's current Resource (§7.4) is acknowledged with `skipped`, for a target of R or a later Source Revision | Yes |
| `failed` | The record is stopped (§7.4 Reports) for such a target, or the last offer of the record that ended by a report or by silence was for such a target and ended with a `failed` report | Yes once the platform has stopped offering the record's target (§7.4 Reports, `max_failed_reports`); until then No: its owner acts on the failure, and the platform offers the Document again (§7.4) |
| `waiting` | Otherwise | No |

A row is computed from the projections' handoff records (§7.4), which keep their
reports, each time: at every recompute and in every response, until the request
is final. "Final" means that the row
counts toward settling while its condition holds. It can stop holding before
the request settles: a rebind moves the Document to a Resource whose record
has acknowledged nothing yet, and a `skipped` report belongs to one target, so
a new target makes the row `waiting` again until the projection answers for
it. A Reset does not: a Source is shown the last acknowledged revision across
it (§7.4). A stopped `failed` row stops being final when a raise (a new
target, a Redo) or a Reset restarts its record (§7.4 Reports): it is an
ordinary `failed` row again until the record stops anew or is acknowledged.
A Redo changes no `served` row and no readiness, since rows read
revisions, not `seq` (C6, §7.4 Declarations); a row that is not `served`
follows the redo's offer as it follows any offer: its take time, its `details`
and its outcome.

A projection reports `failed` for a failure its owner will resolve, retryable
or not, and `skipped` when it decides not to write the Document. A projection
that will never write a Document and does not report `skipped` keeps the
request `processing` until the platform stops offering it the Document: when
the projection's `max_failed_reports`-th offer of one target ends without
success, by a `failed` report or by silence (§7.4 Reports), the row is final,
and the request settles `failed`. A projection that stays silent is stopped
the same way (ruled 2026-12-09, #507).

A `skipped` or `failed` row carries the error of that report (except a skip
acknowledged before migration 0003 whose error could not be copied, which
shows `error: null`), and a `waiting` row carries `PROGRESS_STALLED` once the projection is judged stalled; §7.2 has
the rules for both. A `failed` row whose record is stopped follows the
stopping offer's end (ruled 2026-12-09, #507). Ended by a `failed` report,
it shows that report's error; ended in silence, its offer's wait or its write
window passing with no report, it shows the platform's error: `domain`
`admission.knowledge-platform`, `reason` `PROGRESS_STALLED`, `metadata.cause`
`platform`. Either way `retryable` is `false`, `occurred_at` is the moment the
platform stopped offering (the report's time, or the due time that passed),
and, unless the cause is `source`, the `message` is the fixed English
"Processing failed for a platform reason; the platform stopped retrying and
the platform owner is alerted.". The request settles `failed` with
`PROJECTION_RETRIES_EXHAUSTED` in both cases. A `served` row has no error. Of a projection's error block
a Source is shown `domain`, `reason`, `message`, `retryable`, `metadata.cause`
and `occurred_at`, and nothing else: `support_ref` and the other `metadata`
values stay with the platform owner, and the `message` is the reporter's only
when the cause is `source` (§7.2).

A row's `details` is where the record last reported: the `stage` and
`progress` of the record's last "still working" for its current target, kept
after that offer ends (§7.4), as the projection sent them. It is `null` for a `served` row, and while no offer of a target of R
or a later Source Revision carries one; a projection need not report progress
at all. A take starts the offer with no `details`: the row shows none from the
take until that offer's first "still working". The stage names are the
projection's own, and the platform does not interpret them. Like the request's
`details`, it is for display: do not use it for status decisions. (User ruling,
2026-12-03.)

A row's `taken_at` is the time of the record's last Offer, which exists from the
worker's take (`take`, §7.4 Offers; the record stores it as `offered_at`),
shown when that take was of a target of R or a later Source Revision. The
platform records it at the take, and the projection reports nothing for it. As
for `details`, it is `null` for a `served` row; it is also `null` when no take
is recorded for R or a later Source Revision: before the first take, on a row
recorded before the field existed, and after a take by an earlier image (§13).
Every take replaces the time and its target, and the row shows it only when
that take was of R or a later Source Revision, so a later take of a removal, or
of an earlier revision after the current one moved back, shows `null`. The
offer's end, silence, a Reset and a raise leave it. So after a silent offer is
taken again, the row shows the second take beside `PROGRESS_STALLED` until the
next "still working" or report clears the stall (§7.2). It is for display: it
changes no row `state`, no request `state` or `phase`, no readiness, no
`needs_source_action` and no error. It does not mean the projection is working:
an offer taken and then lost shows the same until its wait ends (Silence,
§7.4). That a row shows the time of the last take, with no new state and no
report from the projection, is a user ruling (2026-12-08); its `null` on a
`served` row, after a removal's take and on a row recorded earlier, and its
replacement at every take, are *decided here*.

**Settling.** A request is settled when every row is final; one with no row,
because the Source requires no projection, settles when canonical processing
succeeds. The platform checks at three points:

- In the transaction that records the end of canonical processing, whether a
  report or the reconciler records it: this settles a request with no row, or
  one whose rows are final already.
- In the recompute that stores readiness (§7.4), which runs after a
  projection's `done` or `skipped` report, the `failed` report that stops a
  record, and a report on a record whose stop by silence it stores (the
  reports that can make a row final), after finalization and after a Knowledge
  Profile change. A stop by silence that a `take`, `confirm` or `working`
  stores, or that no call has stored, is settled by the scan (#507).
- In the scan (§9), every 5 minutes, for each request whose stored state is
  `succeeded` and that is not final: the backstop for a recompute that did not
  run.

A response never records a final state. A request whose rows are all final
while the recompute that would settle it was lost shows `processing` until the
scan's next run settles it (every 5 minutes). (Ruled 2026-12-07, #332.)

On settling it records the rows as they are, and they change no more: what
happens to the Document afterwards shows on the Document (§5.6). It records
`failed` when one of the rows is `failed`, else `succeeded` (ruled 2026-12-08,
#479).

- A later Source Revision counts for an earlier request. A projection that
  never wrote R settles R's request when it serves, or skips, a later one.
- A kept offer (§7.4 Kept offers; ruled 2026-12-09, #485; #520)
  lets a projection's write of R land while a later Source Revision R′ is its
  record's target. It changes no rule of this section, of §5.6 or of §7.1.
  Those rules give the following, shown on #514's prototype
  ([conclusion](https://github.com/davidlinnnn/data-ingestion/issues/514#issuecomment-7552408306)):
  - When the `done` of R's write is taken, the projection serves R: its row
    of R's request is `served`, and that request settles when its other rows
    are final, without waiting for R′. Readiness follows §7.1 (`ready_stale`
    when every required projection serves a revision), and `serving[]` (§5.6)
    shows R's version as `stale`.
  - The request of R′ stays `processing` and the projection's row `waiting`.
    Until the offer of R′ is taken, that row has no `taken_at` and no
    `details` of R's round.
  - While the offer is kept, the row of R's request is `waiting` with the
    `taken_at` of that offer's take and no `details`: a "still working" on a
    kept offer stores none.
  - A kept offer's `failed` shows on the row of R's request and not on that
    of R′: the offer's end is recorded with R (verified by #520's
    tests; s2, s5a and s8a showed it on the prototype).
  - A kept offer's `skipped` makes no row `skipped`: it is of R, and the
    record's target is R′ (a `skipped` report belongs to one target, above).
    The row of R's request stays `waiting`, and R's request settles when the
    projection serves or skips R′.
  - A kept offer that ends in silence shows `PROGRESS_STALLED` on the rows of
    both requests; one that ends at its keep end shows no error (§7.2; the
    keep end: verified by #520's tests).
  - The offer of R′ starts when the kept offer ends (§7.4).
- A platform refresh (`initiator: platform`) reprocesses a Source Revision the
  projections may already serve. Its rows follow the same rules, so those of
  the projections that serve it are `served` from the start, and it usually
  settles when canonical processing succeeds.
- A `cancelled` request shows the rows as they stood when the deletion was
  recorded (one an earlier image deleted shows none, §13).
- All rows `skipped` is `succeeded`: canonical processing produced the
  Canonical content, and each row says why its projection holds nothing.
- One stopped `failed` row makes the request `failed`, whatever the other rows
  are; it still waits until every row is final. A projection that serves the
  Document later shows on the Document's readiness; the request stays `failed`.

**Errors.** `error` is the request's own, and says why it is `failed` or what
holds it up:

- For a failure of canonical processing: the error block as the reporter sent
  it, or the reconciler's `WORKFLOW_ENDED_WITHOUT_RESULT` (§12), except that a
  failure whose `metadata.cause` is not `source` carries the fixed English
  `message` "Processing failed for a platform reason; the platform owner is
  alerted.": a platform failure's own message can be an exception's text. Its
  `reason`, `domain` and `support_ref` stay, for the platform owner.
- For a stored `succeeded` with no Canonical Revision: `NO_CANONICAL_REVISION`
  (§12). It happens when the success carried no candidate or a `ref` that is
  not its revision's key, or when its Processing Profile version was withdrawn
  (§3). Its `message` is the fixed platform message and its `occurred_at` the
  end of canonical processing. The Document stays as it was. The scan (§9) runs
  the Source Revision again: at once for a withdrawn version, once per adoption
  for a missing or wrong candidate. (A deleted Document's request is
  `cancelled`, except one that fails after a deletion an earlier image
  recorded, §13.)
- For a request settled with a `failed` row: `PROJECTION_RETRIES_EXHAUSTED`
  (§12), domain `admission.knowledge-platform`, cause `platform`, `retryable`
  `false`, the fixed English `message` "A required projection failed and the
  platform stopped offering it this Document; see projections.", and its
  `occurred_at` the settling. The row says why. The platform runs nothing
  again: the Canonical content stands and the Document's current revision is
  unchanged. A stored `succeeded` with recorded rows of which one is `failed`
  is this case; with no recorded rows it is the one above.
- While judged stalled (§7.2), which a request can be when it is `queued` and
  dispatched or in the `canonical` phase: `PROGRESS_STALLED`. The next report
  clears it.
- `cancelled` and `succeeded` carry none.

`retried_by` is the `request_id` of the next `process` request of the same
Source Revision that is not a platform refresh: a Source's resend (§6.4) or the
scan's rerun (§9). It is `null` while there is none.

**A `delete` request** has the same top-level fields, with
`source_revision_id`, `source_version`, `phase`, `retried_by` and `batch_id` `null`:

```json
{
  "request_id": "req_…", "kind": "delete", "state": "processing",
  "document_id": "A", "document_uid": "doc_…",
  "created_at": "…", "terminal_at": null,
  "projections": [
    { "projection": "retrieval", "state": "removed" },
    { "projection": "llm-wiki",  "state": "waiting" }
  ],
  "error": null
}
```

- It is `succeeded` when the platform judges the deletion complete (§8), and
  `terminal_at` is that time. It never fails and cannot be cancelled.
- A row is `waiting` while any record of the projection for the Document is
  possibly held (§7.4), else `removed`. The rows are the projections the Source
  required when the deletion was recorded, and any other projection with a
  record possibly held then or later, until the judgment (after a reset, for
  example); a row has no `error` and no `details`. A required projection that
  never held the Document shows `removed` from the start. A projection retired
  before the judgment keeps its row only when it was named at the deletion (it
  is then `removed`). Every row
  can be `removed` while the request is still `processing`: the judgment runs
  every minute (§8).
- The rows, and the Document's `held_by`, are recorded at the judgment and
  change no more. After a reset the platform offers and confirms the removal
  again (F5); what a projection reports for the Document after the judgment is
  the platform owner's to act on (§7.4 logs it); the Source is shown nothing.
- `error` is `DELETION_STALLED` (§12) from 10 minutes after the deletion was
  recorded, the cleanup target of §8, until the request is `succeeded`.

Other fields:

- `details` is where the current attempt of canonical processing last
  reported, `null` before any report (a new attempt starts again from `null`,
  §9); it does not change in the `projections` phase, whose progress is on the
  rows. Its `stage` and `progress` are for display: do not use them for
  status decisions; stage names and progress units may change, and within one
  request the unit can change and `done` go back (§7.3). Its other
  fields, `attempt_id` and `seq`, are the platform's (user ruling, 2026-12-13,
  #605: it replaces this section's "internal" of 2026-11-19 and the Source API
  document's "for the platform's own debugging" of 2026-12-09).
- `source_version` is the `source_version` the request's Source Revision
  carries when the response is built: the one the item that made the revision
  declared, raised when a higher version of the same content is declared later
  (§6.4, `ordering: source_version` only); `null` when that item declared none,
  which only `ordering: arrival` allows.
- `batch_id` is the batch whose declaration or finalize made the request
  (§6.2, §6.4), `null` for a request of the scan (§9) and for a `delete`
  request. One of that batch's `queued` items names the request, so the batch
  answers `404` no earlier than the request (§11). The value is kept after the
  batch's records are removed (§3). The batch's `404` and the removal are not
  built (#250).
- A Source sees the requests of its own Documents, platform refreshes included;
  another Source's request is `404`. A request is `404` 30 days after its
  `terminal_at` (§11): one that is not final never expires; one that ended
  before #332 counts from its stored `terminal_at`. The record stays:
  removal is not built. Requires the submit permission, as §5.6 and §5.7 do.

### 5.6 Document: `GET /v1/documents/{document_id}`

Ruled on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md))
and built on 2026-12-08 (#333), the deletion's part the same day (#334).

A Document has two routes. Neither returns its content: a Source reads that
through the Source-facing reads of §5.9 (#472); a projection reads its content,
catalog fields and Source Metadata through §5.9's `/read/v1/` routes.

**The record**, `GET /v1/documents/{document_id}`: what the Source submitted,
with the one-word readiness.

```json
{
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "resource_id": "hr-all", "title": "Leave policy", "source_url": "https://…",
  "metadata": { "km_folder": "HR/Policies" },
  "readiness": "ready_stale"
}
```

**The status**, `GET /v1/documents/{document_id}/status`:

```json
{
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "readiness": "ready_stale", "since": "2026-10-15T09:12:00Z",
  "canonical": { "state": "ready", "source_version": "3", "canonical_revision_id": "crv_…" },
  "serving": [
    { "projection": "retrieval", "state": "ready", "source_version": "3" },
    { "projection": "llm-wiki",  "state": "stale", "source_version": "2" }
  ],
  "latest": { "source_version": "3", "request_id": "req_…", "state": "processing", "phase": "projections", "error": null },
  "deletion": null,
  "details": null
}
```

Both routes:

- A Source credential that holds `submit` or `read` calls them (user ruling of
  2026-12-08, #492); any other credential is `403 PERMISSION_DENIED`. A `200` is
  the same for either scope. A credential that holds `read` and not `submit`
  gets it only after a decision: once the Document is found, the platform asks
  the Authorizer as §5.9's Source-facing reads do (The decision: the subject,
  the action `read`, the Document's Resource, and one log line per decision). A
  `deny` is this route's `404`, as a Document that does not exist, a deleted one
  included; no decision is `503 AUTHZ_UNAVAILABLE` with `Retry-After`. The
  answer is the generation the decision covered: if another generation became
  the one this route answers for between the decision and the read, the route
  answers `404`. In the pilot a deny comes once the Document's Resource is
  deleted (§5.9), so a deleted Document can be `404` to a credential that holds
  only `read` while a `submit` credential still sees it `deleting` or `deleted`.
  A credential that holds `submit` is not asked about: the Source manages what
  it submitted, not on a user's behalf, and a deny must not hide a Document's
  processing from its own Source. So an application that holds only `read`
  learns from `canonical.state` when there is content to read, instead of
  reading until `CANONICAL_NOT_READY` ends. The list (§5.7) still needs
  `submit`: once the authorization release asks about a user, it would have to
  be filtered by the Resources that user may read.
- They return the current generation (Q10.1f): the Document with no deletion
  recorded; when every generation of the `document_id` has one, the generation
  whose deletion was recorded last among those still visible. A generation is
  `404` 30 days after its deletion was judged complete (§8, §11). Another
  Source's Document is `404`.
- `readiness` follows §7.1.

The record:

- `resource_id` is the Source's own key of the Resource (ADR-0013).
- `title`, `source_url` and `metadata` are the current values (§6.5), `null`
  once a deletion is recorded (§8). This route is where a Source reads back
  what the platform holds of them.

The status states what is confirmed, in four parts: the one-word answer
(`readiness`, `since`), what can be used now (`canonical`, `serving`), where
the newest submission stands (`latest`), and the deletion (`deletion`).

- `since` is when the Document took its readiness: the moment the platform
  last recorded a change of readiness (§7.4), its creation before any. For
  `deleted` that is when the deletion was judged complete.
- `canonical` is the Document's current Canonical Revision (§3). `state` is
  `not_ready` while there is none, and the other two fields are then `null`;
  `ready` when it is the latest Source Revision's; `stale` when it is an
  earlier one's. `source_version` is the one its Source Revision carries, and
  `canonical_revision_id` is the identifier a content read names (§5.9).
  `canonical` is `null` once a deletion is recorded: the content reads refuse
  from that moment.
- `serving` has a row for every projection the Source's Knowledge Profile
  requires now. `state` is `not_ready` while the projection serves no revision
  of the Document in its current Resource (§7.1), `ready` when it serves the
  latest Source Revision, `stale` when it serves an older one. `source_version`
  is the one the served Source Revision carries when the response is made, so
  it follows a rewrite of §6.4; `null` for `not_ready`. `serving` is empty once
  a deletion is recorded.
- `latest` is the Source Revision that finalization created last
  (`document.latest_source_revision_id`) and its newest request that is not a
  platform refresh: `source_version`, `request_id`, and that request's
  `state`, `phase` and `error` exactly as §5.5 shows them. The request it names
  may have expired on its own route (§11), which then answers `404`. It is not
  the current Canonical Revision (§3). `latest` is `null` once a deletion is
  recorded. It does not carry `source_revision_id`, and neither does a
  `serving` row: the request has it (§5.5).
- `deletion` is `null` until a deletion is recorded. Then it summarizes the
  delete request: `request_id`, `state` (`processing` or `succeeded`),
  `requested_at` (when the deletion was recorded), `held_by` (the projections
  whose row is `waiting`, §5.5: those that may still let the Document be
  found; an empty list does not mean that no projection keeps marked data,
  §7.4 The owner's obligations), `purge_at` (30 days after `requested_at`, when
  the platform purges its own copy, #267) and `error` (the delete request's).
- The status has no error of its own. `latest.error` and `deletion.error`
  repeat a request's error; a projection's own failure, skip or stall is on
  that request's rows (§5.5), and §7.2 says which problems show nowhere.
- `details` is internal: do not use it for status decisions. It is `null`
  except for a method-version lag of a Document not deleted, when the
  Processing Profile version that made the current Canonical Revision is not
  the one adopted now for the media type that version was adopted for (no lag
  while that media type has no adopted version):
  `{"method_version_lag": {"canonical_revision_id", "processing_profile_version",
  "adopted_version"}}`. A lag changes neither readiness nor any error.

### 5.7 List: `GET /v1/documents`

Ruled on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md))
and built on 2026-12-08 (#333), the deletion's part the same day (#334).

Optional filters `resource_id`, `readiness`, `projection` and
`needs_source_action`; paginated. Without filters it lists all the Source's
documents, including `deleting` ones and `deleted` ones still within
retention. Applications reconcile deletions with this list.

```json
{
  "documents": [
    { "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
      "readiness": "partially_ready", "since": "2026-10-15T09:12:00Z",
      "latest": { "source_version": "3", "request_id": "req_…", "state": "succeeded", "phase": null, "error": null },
      "needs_source_action": true,
      "metadata": { "km_folder": "HR/Policies" } }
  ],
  "next_page_token": "…"
}
```

- Each entry carries `document_id`, `document_uid`, `readiness`, `since`,
  `latest` (as §5.6, `null` once a deletion is recorded), `needs_source_action`
  and `metadata`.
- `needs_source_action` is `true` when the request `latest` names carries an
  error whose `metadata.cause` is `source`, as its own `error` or on one of its
  projection rows (§5.5): a rejected file, or a projection that skips the
  Document for a reason the Source can change. While that request has not
  settled, its rows can still change the flag either way. A settled request's
  rows no longer change, so the flag stays `true` until `latest` names another
  request, even when that projection serves the Document later. `latest` moves
  to the Source's next request for the Document, and to the request the scan
  opens for a rejected revision after the next adoption for its media type,
  one that keeps the same version included (§9, rule 3: `initiator:
  operator`). So the flag can change without a call from the Source: it is
  `false` while that rerun runs, and `true` again if the rerun is rejected
  again. A platform refresh (`initiator: platform`) is never `latest` (§5.6)
  and leaves the flag as it is. It is the condition for a
  warning; "not `ready`" is not, since a projection the Source adds makes every
  Document `partially_ready` (§7.1). It is `false` once a deletion is recorded.
- `readiness` takes one value or several separated by commas, such as
  `not_ready,canonical_ready,partially_ready`. Each must be a value of §7.1,
  else the list answers `400`; `withdrawn` (§7.1) matches no Document. `needs_source_action=true` keeps
  the flagged entries, and `needs_source_action=false` the unflagged ones.
  `resource_id` is the Source's own key. `projection` keeps
  the Documents that projection serves.
- Entries are in `document_id` order, then `document_uid` (a deleted
  generation and the current one share a `document_id`). A `deleted` one counts
  while within 30 days of the moment its deletion was judged complete.
- AIP-158 pages: `page_size` 0 or above 1000 is 1000; a `page_token` is opaque,
  and one this list did not return is `400`. `readiness`, `projection` and
  `needs_source_action` apply to each page after it is read, so a page may hold
  fewer entries than `page_size`, none even, while more follow. Read until
  `next_page_token` is empty; stopping at the first page can miss matches.

### 5.8 Delete: `DELETE /v1/documents/{document_id}`

Ruled on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md))
and built on 2026-12-08 (#334).

`202` with `{ "request_id": "req_…", "kind": "delete", "state": "processing" }`.
Requires the submit permission. A repeated call returns the same request, in
its state then, while no later generation of the `document_id` exists and the
deleted one is visible (§11); after that, and for a `document_id` the Source
never had, `404`. Once the `document_id` is declared again, a call deletes that
new generation: a client that retries a timed-out deletion does so before it
declares the Document again. When the generation deleted last is no longer
visible, a call is `404`, even while the routes still show an earlier
generation whose deletion is not yet judged (§5.6); that deletion goes on, and
its delete request stays readable on its own route. The delete request is `404` 30 days after it is
`succeeded`, and does not expire before. §8 describes the stages.

- The deletion is recorded in the call, so the Document is `deleting` when the
  call returns. A client follows the request to `succeeded` with
  `GET /v1/requests/{request_id}` (§5.5), or reads the Document's `deletion`
  (§5.6), and treats any state it does not know as not yet `succeeded`.
  `DELETION_STALLED` (§7.2) is the platform's to resolve: the Source does
  nothing, and a repeated call returns the same request.

### 5.9 Content reads: `/read/v1/` for Projections, `/v1/` for Sources

Two exact-revision reads under `/read/v1/` (#268, canonical persistence §4.1
and §8.1), the read of a Document's catalog fields and Source Metadata (#443),
and, at the end of this section, the Source-facing reads under `/v1/` (#472).
The `/read/v1/` routes are the projections': they answer only the registered
service identities, and a call without one gets `401`. Such an identity reads
any Document's revisions and catalog fields; deciding whether a user may see the
result is the reader's own job (authorization guide §5).

Added on 2026-12-03 (user ruling, for
[#76](https://github.com/davidlinnnn/data-ingestion/issues/76) scope 8):
Canonical content is itself served, not only what the projections make of it.

- **Who reads it.** A Source reads Canonical content, and so does an External
  Consumer on behalf of a user, under that user's authorization (the read
  decision is on the Document's Resource, authorization guide §5). The Source
  and the External Consumer may be different teams. Once the authorization
  release replaces allow-all, a Source too reads only on behalf of a user (The
  decision, below).
- **Through which path.** In the pilot there is no serving gateway (user
  ruling of 2026-12-08, #76): the Source-facing reads at the end of this section
  are their own PEP. The direction of 2026-12-03 stays for later, and adding the
  gateway must not break those routes' contract. The
  user's direction of 2026-12-03 is that a shared serving gateway will stand in
  front of the Canonical reads (the Source-facing reads below) and the projections' search
  APIs, and that the caller is verified and the read authorized there. #76
  scope 1 records this direction and designs the gateway.
  - A fetch of one Document can be decided wholly at the serving gateway.
  - A search cannot. The serving gateway resolves the Resources the user may
    read and hands them to the projection, which searches, ranks and counts
    only within them (data-security design C2). The projection keeps that
    duty: it stops asking the authz API itself and filters by the list the
    serving gateway gives it.
  - A projection takes that list only from the serving gateway's verified
    service identity. A list named by any other caller is never authority, and
    a request without a list gets no content.
  - The serving gateway is not built. Until it exists each projection verifies
    the user and calls the authz API itself (authorization guide §5), the job
    stated above is unchanged, and no projection accepts a Resource list from
    a caller. No `/authz/v1/` or `/read/v1/` route changes with this note.
  - Left to #76: where the serving gateway gets its decision and a Document's
    Resource, how the list travels and how large it may be, whether the
    verified user is passed on, a single item a projection serves (a Wiki
    page, a cited passage), how a projection is kept unreachable around the
    gateway, who records the decision, and what a read gets when there is no
    decision.
- **The `/read/v1/` routes do not change.** They answer only the registered
  service identities; a serving-layer component that reads through them does
  so under its own service identity. A Source reads through the Source-facing
  reads below.
- **What exists today.** The Source-facing reads answer a Source credential
  that holds `read`, for the Source's own Documents only, and ask the
  Authorizer before they answer; the pilot's provider allows every read of a
  Resource that exists (#113). So in the pilot the platform checks only the
  Source: which of its users may see a Document is the calling back end's
  decision. An application other than the Source reads with the credential of
  the Source whose Documents it reads: no credential reads across Sources
  (user, 2026-12-08). The application's own identity, a rotation scheme beyond
  the overlapping credentials of the deployment document § 4.1 (`docs/operations/knowledge-platform-deployment.md`
  in the `knowledge-platform-chart` repository), and the user's access control wait
  for the authorization release; once it replaces allow-all, each calling
  application passes its user's identity, and the decision asks about that
  user (The decision, below).

- **Content:** `GET /read/v1/documents/{document_uid}/revisions/{canonical_revision_id}`
  returns the revision's content object as it was accepted (content spec §2),
  `Content-Type: application/json`.
- **Artifact:** `GET /read/v1/documents/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference}`
  returns one artifact that the revision's manifest `artifacts` lists, with the
  manifest's `media_type` as its `Content-Type`. `{reference}` is a reference
  of content spec §4, which fits one or more path segments without escaping; it
  may also travel as one segment with each `/` sent as `%2F`, as the consumer SDK
  sends it. A reference the manifest does not list is `404`, even when an object exists
  under it, such as a provider's raw output. Page images too are read one at a
  time; there is no batch read.

Both answers carry these headers, so the reader checks what it received; the
platform does not compute a digest on a read:

| Header | Value |
|---|---|
| `Content-Length` | The recorded size: the revision record's for the content, the manifest entry's for an artifact |
| `X-Content-SHA256` | The recorded SHA-256, lowercase hex, from the same place |
| `X-Source-Revision-Created-At` | When finalization created the revision's Source Revision (§6.2), RFC 3339 UTC |

The Source Revision time is the one a reader's results carry (consumption DR
B6, E4). It is not when the revision was accepted, and a version recorded on
the latest Source Revision (§6.4) does not change it.

A revision is read by its exact identifier (ADR-0003), current or not: one
replaced by a later revision, one recorded without becoming current (a lower
or equal candidate, §3), and one made by a withdrawn Processing Profile version
(#57 B6.4) are served alike. Withdrawing a Document (#56) does not exist in the
pilot.

The platform finds each object from the revision record alone: the content at
the record's `content_ref`, an artifact at
`documents/{document_uid}/items/{reference}` with the record's `document_uid`,
in the bucket the deployment names. The path's `document_uid` only confirms
that the revision is that Document's. An artifact read first reads the content
object for its manifest, so it answers the content object's errors too, and
each artifact read also reads and parses the whole content object (up to
1.1 MB in #81's corpus; 22 to 37 MiB measured for self-made English and
Chinese Markdown at the 5 MB `main` limit with stand-in summaries, 0.08 to
0.11 s and about 90 to 110 MiB on the `api` pod per concurrent read, #402,
after 88 to 148 MiB at the former 20 MB limit, #374; the real summary's share
is #375's). The reads need `GetObject` on
`documents/*/revisions/*` and `documents/*/items/*` (#78); storage that refuses
it answers `403`, which counts as `STORAGE_UNAVAILABLE`, not as lost data.

The Reader column is what an owner does when it reads an offer's content under
the handoff of §7.4: the SDK's client (#413) and the reference projection
(#414) read it so.

| Situation | Response | Reader |
|---|---|---|
| The Document has the revision and storage holds the object | `200` with the bytes | Checks the size and SHA-256 against the headers: a short body is read again; a full-length body whose SHA-256 differs is handled as `CONTENT_MISSING` |
| No such Document or revision, or the revision is another Document's | `404 REVISION_NOT_FOUND` | Reports `failed` with that reason (§7.4 Reports) |
| `{reference}` is not of the §4 form (a `..` segment, a full key, a URL), or the manifest does not list it | `404 ARTIFACT_NOT_FOUND`. A reference of the wrong form reaches neither the database nor storage, so it answers this before any other row | Reports `failed` with that reason |
| Source Deletion recorded (§8), not purged | `410 DOCUMENT_DELETED` | Reports `failed` for the offer with that reason; the target has already changed, so that report is `ignored` and the record, while owed, is offered with its new target (§7.4, G2) |
| The revision is purged: `canonical_revision.purged_at` is set (§3), by the Document's Custody Purge (#267) or for a replaced revision past retention (#269) | `410 CONTENT_NOT_RETAINED`, also for a deleted Document | As for `410 DOCUMENT_DELETED` |
| The record names an object that storage answers does not exist | `503 CONTENT_MISSING` with `Retry-After: 3600`. Storage lost data (#57 scope 7). In the pilot nothing repairs it: it lasts until the Source deletes the Document and sends it again | Reports `failed` for the offer with that reason: the record is offered again at growing intervals until its `max_failed_reports`-th `failed` report stops it, which counts in `kp_handoff_stops_total` (§7.4, G2) |
| Storage does not answer | `503 STORAGE_UNAVAILABLE` with `Retry-After` | Retries; once its retries are spent, reports `failed` with that reason |
| The database does not answer | `503 UNAVAILABLE` with `Retry-After` | Retries; once its retries are spent, reports `failed` with that reason |

After a database restore `/read/v1/` keeps answering, these reads included
(ruled on 2026-12-07; canonical persistence §7.2). A Document whose deletion
fell in the lost interval exists again in the restored database and is read
like any other until its Source sends the deletion again: the restore
runbook asks every Source to resend the lost interval's deletions (§9, #78).

The bytes stream from storage as they are read, with no `Range` support. When
storage fails part way, the response ends short of `Content-Length`.

Metrics: `kp_canonical_reads_total` by `kind` (`content`, `artifact`) and
`result` (`served`, `not_found`, `deleted`, `not_retained`, `missing`,
`unavailable`, or `interrupted`: the stream stopped before its end, through
storage or the client); `kp_canonical_read_bytes_total` by `kind`, the bytes
sent. A `missing` read is the lost-data signal; an `unavailable` one is not
counted with it. Each answered read writes one log line with `document_uid`,
`canonical_revision_id`, `kind`, the bytes sent and the result, and never the
content.

**A Document's catalog fields and Source Metadata:** `GET /read/v1/documents/{document_uid}`
returns `{"title", "source_url", "metadata"}` as they are now, each `null`
where the Source set none, `Content-Type: application/json`; `metadata` is `{}`
once the Source cleared it (§6.5). `metadata` is in the stored form that
`GET /v1/documents/{document_id}` returns (§6.5). An offer carries identifiers
only (§7.4 Offers). An owner that keeps a Document's catalog fields and Source
Metadata reads them through `GET /read/v1/documents/{document_uid}` (§5.9)
when it writes the Document. Nothing offers a change of only these, so its store has the new values at its
next write offer of that Document, which may never come (#443, a known limit).
The registered service identities read it as they read content, and a call
without one gets `401`. Its values are in no log line and no metric; the call counts in
`kp_api_calls_total` as every operation does.

| Situation | Response | Reader |
|---|---|---|
| The Document exists and is not deleted | `200` with the three | Keeps them as §7.4 The owner's obligations say |
| No such Document | `404 DOCUMENT_NOT_FOUND` | Reports `failed` with that reason (§7.4 Reports) |
| Source Deletion recorded (§8) | `410 DOCUMENT_DELETED` | As for the content read's `410 DOCUMENT_DELETED` |
| The database does not answer | `503 UNAVAILABLE` with `Retry-After` | Retries; once its retries are spent, reports `failed` with that reason |

**Source-facing reads** (#472): six routes under `/v1/`, which an ingress
exposes, read a Document's Canonical content and its artifacts (page images and
pictures) for the Document's own Source.

| Route | Reads |
|---|---|
| `GET /v1/documents/{document_id}/canonical` | The content of the current Canonical Revision of the Source's Document with this `document_id` |
| `GET /v1/documents/{document_id}/canonical/artifacts/{reference}` | One artifact that revision's manifest lists |
| `GET /v1/canonical/{document_uid}` | The content of the Document's current Canonical Revision |
| `GET /v1/canonical/{document_uid}/artifacts/{reference}` | One artifact that revision's manifest lists |
| `GET /v1/canonical/{document_uid}/revisions/{canonical_revision_id}` | The content of that revision, current or not |
| `GET /v1/canonical/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference}` | One artifact that revision's manifest lists |

A `document_uid` is also a valid `document_id`, so the `document_uid` routes
are not under `/v1/documents/`. An offer carries `document_uid` and no
`document_id` (§7.4 Offers), so a projection's result names a Document by its
`document_uid`; a Source that keeps its own `document_id`s reads by them.

- **Who reads.** A Source credential that holds `read` (§2). Any other
  credential is `403`, a client credential included. A credential that holds
  only `read` reaches these routes and §5.6's record and status, which ask the
  same decision (#492); it is `403` on every other `/v1/` route, the list of
  §5.7 included.
- **Which Document.** By `document_id`, the generation §5.6's routes answer
  for: the Document with no deletion recorded, else the one whose deletion was
  recorded last among those still visible. By `document_uid`, that Document
  while it is visible. A Document is not visible 30 days after its deletion was
  judged complete (§11). Another Source's Document and one no longer visible
  are `404 DOCUMENT_NOT_FOUND`, as one that does not exist.
- **The decision.** Once the Document is found, the platform asks the
  Authorizer: the subject is the credential's Source (`source`, its
  `source_id`), the action `read`, the resource the Document's Resource by its
  full identifier (authorization guide §4.6). Only `allow` reads. A `deny` is
  `404 DOCUMENT_NOT_FOUND`, as a Document that does not exist; no decision is
  `503 AUTHZ_UNAVAILABLE` with `Retry-After` (authorization guide §5, rules 6
  and 7). Every other answer that tells more than "no such Document" comes
  after `allow`. Each decision writes one log line with the `document_uid`,
  the `decision_id`, the `outcome` and a deny's `reason`, since the provider
  keeps no record (rule 10). Like admission's own `place` and `manage` checks,
  these decisions do not count in `kp_authz_decisions_total`, which counts the
  authz API's.
  - The pilot's provider allows every Resource that exists (#113). It denies
    one that does not: a Source may delete a Resource once each of its
    Documents has a deletion recorded (authorization guide §4.7), and from then
    on those Documents read as `404 DOCUMENT_NOT_FOUND`, not `410`.
  - The authorization model (`authz.zed`, model-1) gives a Source no `read`:
    a Resource's readers are users and clients. So a provider that evaluates
    model-1 would deny this check, and every read would be `404`. When the
    authorization release replaces allow-all, the subject becomes the user the
    calling application acts for: that user, `read`, the Document's Resource
    (user ruling, 2026-12-08, #76). The credential's Source still bounds which
    Documents are found, so no read through these routes crosses Sources, and
    model-1 stays as it is. A read that carries no user's identity then gets no
    content. Left to the authorization release: how the application passes its
    user's identity and how the platform verifies it (see authorization guide
    §5 rule 1, which accepts no user id the caller merely names, and
    data-security design F6, audience-limited tokens that are not forwarded),
    whether the application is the `actor` under the delegation rule
    (authorization design E1), and how a read without a user is answered.
    Until then the subject is the Source.
- **The current revision.** The four routes without `canonical_revision_id`
  read the Document's current Canonical Revision (§3), the one §5.6's
  `canonical.canonical_revision_id` names. Once a deletion is recorded they are
  `410 DOCUMENT_DELETED`; while the Document has no current revision, `404
  CANONICAL_NOT_READY`. A current artifact read looks the reference up in the
  current revision's manifest; a reference it does not list is `404
  ARTIFACT_NOT_FOUND`, as in an exact read. A reference names an artifact
  inside one revision (content spec §4); whether a later revision reuses it
  depends on the profile. A Markdown attachment image keeps its reference
  while its bytes, its format and the parse method's version do not change
  (`kp_canonicalization.stages.markdown`, ADR-0010), so its link in an earlier
  revision's `markdown` usually still reads; a PDF's page images and picture
  crops usually take new references. A link from an earlier revision that the
  current one does not list is `404`; a caller that holds the earlier
  `canonical_revision_id` reads it through the exact route.
- **Then the read.** After the decision (and, for a current read, the current
  revision) the read is the exact read above: its rows, from
  `REVISION_NOT_FOUND` to the `503`s, its headers, its log line and its
  `kp_canonical_reads_total`. So a reference of the wrong form is checked after
  the Document and the decision. A parameter holding U+0000, a `document_id`
  over 256 characters, or a `document_uid` or `canonical_revision_id` over 64,
  is `400 INVALID_ARGUMENT`, as everywhere under `/v1/` (§4), where the
  `/read/v1/` reads answer a miss.
- **Headers.** The exact reads' three. The four current reads add
  `X-Canonical-Revision-Id`, the revision read; the two `document_id` reads add
  `X-Document-Uid`. An artifact answer adds `X-Content-Type-Options: nosniff`.
- **The callers are back ends.** The credential is a fixed token, so it never
  goes to a browser, and an `<img>` cannot send a bearer token: a Source's or an
  application's back end reads and passes the bytes on. `nosniff`, and an SVG
  kept as `application/octet-stream` (content spec §4), keep a browser from
  running what it is handed. The projections read through `/read/v1/` as
  before.
- **Load.** Each artifact read reads and parses the whole content object, about
  90 to 110 MiB on the `api` pod per concurrent read at the 5 MB `main` limit
  (above); a page with several images is several concurrent reads. There are no
  batch reads, rate limits or caching. These reads run on the same `api` pods
  as admission, the authz API, `/read/v1/` and the handoff, so memory a burst
  of them takes is memory those lose, and a pod killed for it stops them all;
  #78 sizes the pods for a stated number of concurrent reads.
- **Counted.** Each call counts in `kp_api_calls_total` by its route's name
  (`get_document_canonical`, `get_document_artifact`, `get_canonical`,
  `get_canonical_artifact`, `get_canonical_revision`,
  `get_canonical_revision_artifact`) and its status code. An answer before the
  read (`403`, `DOCUMENT_NOT_FOUND`, `AUTHZ_UNAVAILABLE`, and for a current
  read `DOCUMENT_DELETED` and `CANONICAL_NOT_READY`) counts only there; the
  read after it counts in `kp_canonical_reads_total` as well. No log line holds
  content or a credential.

| Situation | Response |
|---|---|
| The credential does not hold `read` | `403 PERMISSION_DENIED` |
| The Source has no such Document, or no longer a visible one; or the Document is another Source's; or the Authorizer denies, as the pilot's provider does once the Document's Resource is deleted | `404 DOCUMENT_NOT_FOUND` |
| No decision | `503 AUTHZ_UNAVAILABLE` with `Retry-After` |
| Current reads: a deletion is recorded | `410 DOCUMENT_DELETED` |
| Current reads: no current Canonical Revision yet | `404 CANONICAL_NOT_READY` |
| Current artifact reads: the current revision's manifest does not list the reference | `404 ARTIFACT_NOT_FOUND` |
| Otherwise | As the exact reads |

## 6. Admission rules

### 6.1 Declaration, per item, first failure wins

1. Structure: valid `document_id` (1–256 of `[A-Za-z0-9-_.~:]`) not declared by
   an earlier item of the same request, exactly one `main` file and every other
   file's `role` `attachment`, unique relative paths (no leading `/`, no empty
   or `..` segment), a 64-character hexadecimal `sha256` per file (stored in
   lowercase, as the key of §10 uses it), when present exactly one non-empty
   `resources` value, a `source_version` string holding a non-negative integer of at most 18
   digits or an RFC 3339 date-time with an offset, valid `metadata`, `title` and
   `source_url` within their lengths (§11), and no string or key in any of the
   item's fields holding U+0000 or a lone surrogate, which PostgreSQL's `text`
   and `jsonb` cannot hold (#455; a lone surrogate in a file's `path` or
   `media_type` fails the whole request with `400` instead, §5.1) →
   `INVALID_ARGUMENT`; at most the
   maximum number of files, `main` and attachments together (§11) →
   `TOO_MANY_FILES`; the file list within its maximum size (§11) →
   `FILE_LIST_TOO_LARGE`; every file's `size` within the maximum file size
   (§11) → `FILE_TOO_LARGE`.

   The `INVALID_ARGUMENT` clauses are checked in the order written, and the
   first that fails is the error's `metadata.field` and `metadata.rule` (§4,
   §12), so a resend gets the same answer. Within valid `metadata` the order is:
   depth, the number of top-level keys, their format, size, every number
   finite, every integer within 64 bits. Depth comes first and names only
   `metadata`: the digest reads a `metadata` deeper than 8 levels as one
   placeholder (§5.1), so two bodies whose `metadata` are both too deep are one
   body however that `metadata` differs, and they get one answer. Size comes
   before the walks over the values, so they see at most 8 levels and 8 KB.
   Among the violations of one clause, of several files the lowest index is
   reported, of a repeated path the later file, and of the top-level `metadata`
   keys the first in code point order, the order in which the body's digest
   sorts them, so the order of a body's keys never changes the answer. An
   earlier clause wins over a lower index or an earlier key: file 0 with a bad
   `sha256` and file 3 with a bad `role` → `files.3.role`;
   `{"a": 18446744073709551616, "b": Infinity}` → `metadata.b`. The
   last clause reports the first of `title`, `source_url`, `resources.0`,
   `uploaded_by`, each file's `path` then `media_type` by index, and the
   top-level `metadata` keys; an unstorable `document_id`, `source_version`,
   `role`, `sha256` or top-level key fails an earlier clause. Added on
   2026-12-08 (#460), with "non-empty" for `resources`, which the platform
   already checked and the text left out.
2. Main-file format supported: its media type, in its matching form, has an
   adopted Processing Profile version (§3; pilot: PDF and Markdown) →
   `UNSUPPORTED_FORMAT`. A declared `media_type`'s matching form is the part
   before the first `;`, without surrounding spaces and tabs, with its ASCII
   letters in lower case, or the value as sent when that leaves nothing: letter
   case and parameters do not count (RFC 9110 §8.3.1: type and subtype are
   case-insensitive), and a parameter's value, `charset` included, is not read.
   Every file's `media_type`, the `main` file's and each attachment's of any
   type, is stored in its matching form, as `sha256` is stored in lowercase:
   `Text/Markdown; charset=UTF-8` is stored `text/markdown`, and
   `text/csv; charset=big5` is stored `text/csv`. The other checks of a declared
   type read it as sent: the request's digest (§5.1), its length, the
   unstorable-character clause of rule 1 and the file list size (§11). Added on
   2026-12-10 by the user's ruling
   ([#355](https://github.com/davidlinnnn/data-ingestion/issues/355#issuecomment-7588801829)),
   built by #547; attachments since the user's ruling of 2026-12-11
   ([#355](https://github.com/davidlinnnn/data-ingestion/issues/355#issuecomment-7592175800)),
   built by #553.
3. Under `ordering: source_version`, `source_version` present →
   `SOURCE_VERSION_REQUIRED`.
4. Existing document (same `document_id`, not deleted) with a different
   `resources` value → `BINDING_CONFLICT`. An omitted value keeps the binding.
5. Placement: the Source may place documents into the Resource (created by it,
   or granted) → `RESOURCE_NOT_FOUND`; a new document with neither `resources`
   nor a default → `RESOURCE_REQUIRED`. An unavailable decision service fails the
   whole request with `503`.
   Superseded on 2026-10-26 by
   [#55](https://github.com/davidlinnnn/data-ingestion/issues/55): in v1 a Source
   may place documents only into Resources it created; the contributor grant is
   deferred. See the
   [#55 design record](https://github.com/davidlinnnn/data-ingestion/blob/3c264f06c0ee40b0e96de4be2de38cdef91a8a2f/docs/design/knowledge-platform-canonical-consumption.md).
   Since 2026-11-14 (ADR-0013) the Resource is named by the Source's own key,
   registered beforehand; an unregistered key is `RESOURCE_NOT_FOUND`.
6. Order against the latest Source Revision (§6.3) → `STALE_SOURCE_VERSION`,
   `VERSION_CONFLICT`, or `INVALID_ARGUMENT` (`SOURCE_VERSION_KIND`, §12) for
   the other kind of `source_version`.
7. Same content (§6.4) → `queued` with the active request, a new retry request,
   or `unchanged`.
8. Otherwise `declared`, with an upload entry (§5.2) for each file whose (path,
   digest) differs from the latest Source Revision; the others are
   `carried_over` (Q10.1d), each with its `custody_ref` fixed here from that
   Source Revision. A new document's `document_uid` is generated here.

Results decided at declaration (`unchanged`, `queued`, `rejected`) are final;
requests they create are committed with their outbox rows before `201`.

### 6.2 Finalization, per `declared` item

1. Document deleted since declaration → `DOCUMENT_DELETED`; created since
   declaration by another batch, so that its `document_uid` is not the declared
   one → `STALE_DECLARATION` (declare again).
2. Placement re-check → `RESOURCE_NOT_FOUND`. An unavailable decision service
   fails the whole request with `503 AUTHZ_UNAVAILABLE`, as at declaration
   (§6.1 rule 5; authorization design §4.3).
3. Every file in `uploads` is in place: its object exists in storage, asked
   before the transaction (§5.2 verified size, digest and media type before the
   object appeared) → `FILES_MISSING`.
4. Format re-check: the media type still has an adopted version (§3) →
   `UNSUPPORTED_FORMAT`. Order re-check against the then-latest Source Revision → `STALE_SOURCE_VERSION`,
   `INVALID_ARGUMENT` (`SOURCE_VERSION_KIND`, §6.3)
   or `VERSION_CONFLICT`; same content → §6.4.
5. Otherwise: create the document on first submission (with the declared `document_uid`),
   create the Source Revision, record each staged file's `custody_ref` (§10;
   a carried-over file keeps the reference fixed at declaration),
   apply catalog fields and metadata,
   create a `process` request and its outbox row.

All admitted items commit in one transaction before `202`. Finalization writes
nothing to storage, so that commit alone admits an item. The hourly
cleanup takes batches finalized or expired at least one hour before, so that
uploads in flight have ended. It deletes the objects uploaded by items that
created no Source Revision (rejected, expired, or resolved by §6.4) and aborts
every upload left incomplete under the batch's keys. Admission never deletes
the objects of an admitted item. A batch record is not removed (§11) before its
cleanup.

### 6.3 Ordering

| `ordering` | Rule |
|---|---|
| `source_version` | Integer or RFC 3339 time, one kind per document: the other kind than the latest Source Revision's is `INVALID_ARGUMENT`. Lower than the latest → `STALE_SOURCE_VERSION`, whatever the content. Equal or higher with equal content → §6.4. Equal with different content → accepted only if the latest Source Revision's outcome is `rejected` (Q10.1b), else `VERSION_CONFLICT`. Higher with different content → new Source Revision |
| `arrival` | Finalization order decides; equal content → §6.4 |

Content equality is equality of the set of (path, `sha256`) pairs. Equal bytes in
another document are never merged. The same files sent again with a file's
`media_type` in another spelling of the same matching form
(`Text/Markdown; charset=UTF-8` for `text/markdown`, `IMAGE/PNG` for `image/png`)
are the same content (§6.4),
and the latest Source Revision keeps its record.

### 6.4 Same content as the latest Source Revision

| Latest Source Revision | Result |
|---|---|
| Has an active `process` request (§5.5: stored `queued` or `processing`) | `queued` with that request (Q10.1h) |
| Outcome `failed` (platform cause), its last failure retryable, and no active request | New `process` request for the same Source Revision: `initiator: source`, `retry_of` the last failed request, no upload, counted against quota |
| Any other outcome, a failure that is not retryable included | `unchanged`, with the `request_id` of that Source Revision's newest request that is not a platform refresh |

An `unchanged` item names the request so that a client can follow it: it may
still be waiting for projections (§5.5). Added on 2026-12-03 (ADR-0017), built
on 2026-12-07 (#332).

The last failure is the newest failed request of the Source Revision that is not
a platform refresh; it is retryable unless its `error.retryable` is `false`.
Added on 2026-11-24 (#98): a failure that is not retryable fails again under the
same Processing Profile version, so resending it opened a request that could
only fail. The scan (§9) runs it once under each later adoption. Such a resend,
and one of rejected content, costs no intake token: the declaration takes one per
item (§11) and returns it when the item is `unchanged` for either reason (#98,
R4 of the canonical persistence scenarios). A declaration with too few tokens is
still `429`, as the tokens are counted before any item is decided.

A Source's or operator's request `failed` with `NO_CANONICAL_REVISION` (§5.5)
leaves its Source Revision `pending`: unless a rerun of it is active (the first
row), the third row holds, so the same content sent again is `unchanged`, names
that request while it is still the newest that is not a platform refresh (a
rerun of the scan that has ended takes its place, and its own end decides), and
costs no intake token: the declaration returns it, as after a failure that is
not retryable. The fault is the platform's, and the scan (§9) runs the Source
Revision again: at once when its Processing Profile version is withdrawn,
otherwise at the next adoption. A platform refresh that forms no Canonical
Revision is shown the same reason, but its Source Revision stays `accepted`, so
that resend costs a token (ruled 2026-12-20, #666).

A request `failed` because a required projection was stopped (§5.5,
`PROJECTION_RETRIES_EXHAUSTED`) leaves its Source Revision `accepted`: the third
row holds, so the same content sent again is `unchanged`, names that `failed`
request, runs nothing again and costs an intake token, as any resend of
accepted content does (decided here, #479). To start again, the Source sends
new content, or deletes the Document and sends it again; the projection's team
can also declare a Reset (§7.4).

`title`, `source_url` and `metadata` apply in all three cases.

Under `ordering: source_version`, an item whose `source_version` is higher than
the latest Source Revision's records it as that Source Revision's
`source_version`, in all three cases, and creates no Source Revision. From then
on §6.3 orders later items against the recorded version, and a response shows it
wherever it shows that Source Revision's `source_version`: `latest` (§5.6,
§5.7), `canonical`, a request (§5.5), and each
`serving` row of that Source Revision, read when the response is built. It only
grows: a lower
version is rejected before §6.4 (§6.3), and an item rejected for any reason
records nothing. Under `ordering: arrival` no version is recorded.

Added on 2026-11-20 (#258): §6.3 made a higher version a new Source Revision
whatever its content, so the same files under a higher version were processed
again. Neither the design record's Q6a (equal digests are `unchanged`) nor Q6b
(a newer version creates a Source Revision) ruled on this combination; for equal
content the design record's ruling of 2026-11-20 takes precedence over Q6b.

### 6.5 Catalog fields and Source Metadata

Submitted `title` and `source_url` replace the current values. `metadata` is a
JSON object whose values are any JSON value, nested arrays and objects included
(the user's ruling of 2026-12-07, #455). It replaces the whole object; omitted
or `null` keeps it; `{}` clears it. None of them creates a Source
Revision. A rejected item applies nothing. Their limits are in §11 and are
checked at declaration: a value stored before the limit took effect stays as it
is, and one declared in a batch that was open when the limit took effect is
applied as it is (*decided here*, #450). A projection reads the current values
through `GET /read/v1/documents/{document_uid}` (§5.9, #443).

A read returns `metadata` as stored. Strings, booleans, `null`, arrays and
objects come back as sent, but the order of an object's keys is not kept. An
integer, which fits a signed 64-bit integer (§11), comes back exact. A decimal comes
back as the nearest double: `3.14159265358979323846` as `3.141592653589793`,
`1E2` as `100.0`, `-0.0` as `0.0`. A decimal whose nearest double is `1e16` or
more in size comes back written out in full with no fraction: `1e22` as
`10000000000000000000000`, `12345678901234567890.5` as `12345678901234567000`.
So a decimal of 2⁶³ or more in size is read back as an integer longer than 64
bits: a Source that sends back a value it read sends such a number as it first
wrote it (with its exponent) or as a string; sent back as the long integer, it
rejects the item (§11).
Of a key repeated in one object, the last one wins. `{"k": null}` keeps the key
`k` with the value `null` (*decided here*, #455).

Ruled on 2026-10-31 by
[#76](https://github.com/davidlinnnn/data-ingestion/issues/96#issuecomment-6542094987):
the serving layer returns metadata with the document to everyone who can read
the document, not to the Source only, so a Source puts nothing there that its
readers may not see. The storage rules above are
unchanged, and the platform still does not interpret or filter on it.

## 7. Status

### 7.1 Readiness

Ruled on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md))
and built on 2026-12-08 (#333), `deleting` and `deleted` the same day (#334).

Rewritten on 2026-12-06 for [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
(#408) and built on 2026-12-07 (#414): what a projection serves is read from
its handoff records (§7.4), and a projection counts from the profile change that
adds it, at once (ADR-0017).

Required projections are the Source's current `projections`. Only serving within
the document's current Resource counts. First match:

| State | Condition |
|---|---|
| `deleted` | A Source Deletion is recorded and judged complete (§8) |
| `deleting` | A Source Deletion is recorded and not yet judged complete |
| `withdrawn` | Governance withdrawal of the document or its latest Source Revision (#56) |
| `not_ready` | The Document has no current Canonical Revision (§3) |
| `canonical_ready` | It has one, and no required projection serves a revision of it, or the Source requires none |
| `partially_ready` | Some required projection serves a revision, and some serves none |
| `ready_stale` | All serve a revision, at least one older than the latest Source Revision |
| `ready` | All serve the latest Source Revision |

The values follow the order of the work: Canonical content first, then each
projection. `partially_ready` says how many projections serve the Document, not
how new their copy is; `serving[]` (§5.6) has each one's version. A Document
whose newest Source Revision was rejected stays `ready_stale` while the
projections serve the one before it.

Readiness gates nothing (Q8.2c): a projection that has written a Document
serves it whatever this value is.

`deleted` in this table, in §5.5 to §5.8 and in the tables of §8 and §11 is
the value a Source is shown. In the platform's own rules "a deleted Document",
"not deleted" and "the deletion is applied" mean that a deletion is *recorded*
(`document.deleted_at` is set), whether the Document shows `deleting` or
`deleted`: uniqueness and Canonical Acceptance (§3), admission (§6),
the confirmation before a projection's write (§7.4), the content reads (§5.9) and the scan (§9)
all refuse or skip a Document from the moment its deletion is recorded.

Platform refreshes (`initiator: platform`) change neither readiness nor what a
Source is shown of the Document's requests in `latest` (§5.6), whatever their
outcome. A projection serves the Source
Revision that its record in the Document's current Resource holds as served
(§7.4): the revision of its last `done` of a write, kept while it writes a
newer one, after a `skipped` and across a reset, and cleared by a `done` of a
removal. A record in another Resource, or a write confirmed and not yet
acknowledged, counts for nothing.

Every required projection counts from the Knowledge Profile change that adds
it. When a Source adds a projection, its Documents that were `ready` or
`ready_stale` become `partially_ready` together, with a new `since`, until that
projection writes each one.

Not in the pilot (user ruling, 2026-11-18,
[#56](https://github.com/davidlinnnn/data-ingestion/issues/56#issuecomment-6982506436)): the pilot (MVP) supports Source Deletion only and builds no
governance withdrawal or reinstatement. No withdrawal record exists, so
readiness `withdrawn` never occurs; it
stays in the contract for the release that adds withdrawal:
[#97](https://github.com/davidlinnnn/data-ingestion/issues/97) keeps the
value and builds no rule that produces it. What a Source is shown of a
withdrawal is that release's to define. To take a document out of serving
during the pilot, its Source deletes it; a deletion cannot be undone (§8).

### 7.2 Problems, and where a Source sees them

Ruled on 2026-12-03 (ADR-0017) and rewritten on 2026-12-06 for
[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
(#408): a required projection's judgments read its handoff records (§7.4).
Built on 2026-12-07 for a request and its rows (#332), and on 2026-12-08 for
the Document's `latest`, when `attention[]` was removed (#333), and for a
delete request and the Document's `deletion` (#334).

The platform judges the problems below from the reports it holds. A Source
sees a problem as an error on a request (§5.5), and through it on the
Document's `latest` or `deletion` (§5.6). There is no separate list: under
ADR-0017 the Document has no `attention[]` field (ADR-0017 reverses Q8.2 of the
admission design record).

| Problem | Judged for | Shown as |
|---|---|---|
| Canonical processing rejected the Source Revision (`cause: source`) | A request | The request's `error`, as reported; the request is `failed` |
| Canonical processing failed (any other cause), its own retries exhausted | A request | The request's `error`, with the fixed platform message of §5.5; `failed` |
| Canonical processing stalled | A request that is `queued` and dispatched, or in the `canonical` phase | The request's `error`: `PROGRESS_STALLED` |
| A required projection failed | A row of a request | The row is `failed`; its `error` is the report's (the message rule below) |
| A required projection's `max_failed_reports`-th offer of one target ended without success, by a `failed` report or by silence (§7.4 Reports) | A row, and its request | The row is `failed` and final, with `retryable` `false` and the error of that end (§5.5); the request settles `failed` with `PROJECTION_RETRIES_EXHAUSTED` (§5.5) |
| A required projection skipped the Document | A row | The row is `skipped`; its `error` is the report's (the message rule below) |
| A required projection stalled | A row | The row is `waiting`; its `error` is `PROGRESS_STALLED` |
| A deletion is past its cleanup target | A delete request | The request's `error`: `DELETION_STALLED` |
| A projection has work owed and has not pulled for 15 minutes (§7.4) | A projection | Nothing: the Document shows the last known facts |
| A projection added later has not written, or has skipped, a Document that no request is open for | A Document | Nothing: the Document stays `partially_ready` |

The last two show nothing because no request owns them, and nothing a Source
does resolves them. The platform owner is alerted. Routing every judgment here
to its owner is #78's, as it was for attention. A governance withdrawal does
not occur in the pilot (§7.1).

An error's `metadata.cause` says who can resolve it, for a request's error and
a row's alike. `source`: the Source, and the message is the reporter's.
Anything else: the platform, and the message is a fixed one, "Processing failed for a platform reason; the platform owner is
alerted." for a failure and "Not finished within the time limit; the platform
owner is alerted." for a stall. A stall's block has the domain
`admission.knowledge-platform`, `retryable` `false`, `cause` `platform`, and as
`occurred_at` the deadline that passed (§12).

Method-version changes and failed platform refreshes raise no error on the
Document's `latest`; the owner is alerted (#78).

Canonical processing's judgments (#97) read the request:

- **Rejected and failed** are the request's stored outcome (§3). A failed
  report comes after canonical processing's own retries (#80 retries
  Activities, not workflows).
- **Stalled**: the request is `queued` or `processing` and dispatched, with no
  report within the canonical pipeline's `start_deadline_s` of its dispatch, or
  none within `update_interval_s` of its last report (§7.3). A request still in
  the outbox is admission's own backlog and is not stalled.

A required projection's judgments read its record in the Document's current
Resource (§7.4). For a row of a request whose Source Revision is R (§5.5), a
report counts when its target's Source Revision is R or a later one:

- **Failed**: the record is stopped (§7.4 Reports) for such a target, or the
  last offer of the record that ended by a report or by silence was for such a
  target and ended with a `failed` report, and the projection does not serve R
  or a later Source Revision. A stopped record is judged before its last end:
  a late token's write window that ends in silence leaves the row `failed`.
  A stopped row's error is that of its stopping offer's end (§5.5): the
  report's, or the platform's `PROGRESS_STALLED` when that end was silence
  (#507).
- **Skipped**: the record is acknowledged with `skipped` for such a target,
  and the projection does not serve R or a later Source Revision.
- **Stalled**: the projection does not serve R or a later Source Revision, and
  one of two conditions holds.
  1. The record's last offer ended with no report within its wait (Silence,
     §7.4), and no "still working" or report has come since; the next one
     clears it. What a Source is shown is ADR-0017's. *Decided here* (#408).
     The condition does not look at which revision the offer was of: a kept
     offer (§7.4 Kept offers; #520) of an earlier Source Revision
     that ends in silence shows on the rows of the earlier and of the later
     request (shown on #514's prototype). A kept offer that ends at its keep
     end did not end in silence: it is no stall and shows no error (ruled
     2026-12-09, #485; verified by #520's tests).
  2. The row has had no final answer for longer than the projections time
     limit since the request's canonical processing succeeded. The limit is not
     set (ADR-0017, Open); until it is, this condition never holds.

  A projection that makes no `take` call shows no stall: its rows wait with no
  error, and the platform alerts its team (below). So a projection that is not
  deployed, or not registered in `KP_PIPELINES` (§7.3), keeps every request of
  the Sources that require it `processing` with nothing to show for it: add a
  projection to a Knowledge Profile once it is registered and takes offers.

  A rewrite stuck at a revision the projection already serves, such as a new
  Canonical Revision of the same Source Revision, is not a stall, just as a
  failed one is not a failure, because serving is counted by Source Revision,
  as readiness counts it. It shows only to the platform, in the handoff
  gauges (§7.4).
- **A projection that does not pull**: it has work owed and has made no `take` call,
  a removals-only one included, for 15 minutes (F4, F6; provisional). It shows a Source nothing, holds back
  only the deletions of the Documents it holds (§8, B2), and the platform
  alerts its team and the platform owner.

A failed or skipped row's `occurred_at` is the platform's time of that last
report.

### 7.3 Reports

Admission and canonical processing report through the round-3 status
reporting contract (registered pipeline IDs, attempt reports, AIP-193-style
error blocks). #97 builds canonical processing's reports. A projection reports
through §7.4's calls, and shares only the registration below and the error
block.

**Registration.** A reporter calls with its own service credential, which
`KP_PIPELINES` registers: a JSON object from the credential's SHA-256 hex digest
to `{"pipeline_id", "track", "stages", "start_deadline_s", "update_interval_s"}`
for canonical processing, and to the fields §7.4 sets for a projection. A key
that is not 64 lowercase hexadecimal characters, in this setting,
`KP_CREDENTIALS` or `KP_AUTHZ_PEP_CREDENTIALS`, or that is the digest of an
empty credential, makes the `api` refuse to start (and `set-profile` refuse to
run, for this setting); the refusal names the entry by a field of it, never by
the key, which may be the credential itself, nor by a value that is a string,
which may be the credential when key and value are swapped (#587). A request whose
bearer token is empty presents no credential, whatever is registered (#587).
`track` is what its failures show under: `canonical`, or a projection's name,
the value of the Source's `projections` (§7.4). No two pipelines share a
track. Several digests may name one
`pipeline_id`, so a credential is rotated with an overlap, and they carry the
same registration; the `api` refuses to start otherwise. Without
`KP_PIPELINES` the `api` starts, every report is `401` and nothing is
judged stalled. `set-profile` reads the same setting (#517): without it, or
on a value of it the `api` refuses, it refuses to run (but not on a projection
missing from `KP_AUTHZ_PEP_CREDENTIALS`, §7.4), and it refuses a list that
names anything but a registered projection's `track`; a refusal exits 2 and
changes nothing. `stages` is the ordered stage list;
the two deadlines decide when a request is stalled (§7.2). The `api` refuses
to start on a `canonical` registration without all three. A projection's
registration carries other fields (§7.4), and does not need these three.
*Decided here* (#415). Canonical processing
registers as `kp-canonicalization` with `prepare`, `parse`, `enrich`,
`finalize` and, provisionally until the cluster-tier runs (§13), 1800 seconds
for both: in the PROD burst a request may wait 25 minutes for a worker, and
it does so between two reports, since the workflow reports when it starts. Its
`update_interval_s` has to exceed the longest it goes without a report while
it works (Progress, below).

**Intake.** `POST /report/v1/requests/{request_id}/status-reports` on the
platform API, under its own prefix because `/v1/` is the Source-facing surface
an ingress exposes; a call without a registered pipeline credential is `401`,
and a pipeline whose track is not `canonical` is `403`. The body is the report
of #129, all twelve fields present: `request_id` (that of the path), `attempt_id`
(the Temporal run ID), `seq` (an integer from 1, per attempt), `stages_version`,
`stage` (a registered stage), `state` (`pending`, `running`, `succeeded`,
`failed`), `progress` (`{done, total, unit}` or `null`), `message`,
`method_version`, `manifest_ref` (or `null`), `observed_at` (RFC 3339 with a
zone) and `error`, the error block exactly when `state` is `failed`. A body that
breaks this is `400` and changes nothing; that check comes before the track's
`403`. A projection's `skipped` is an outcome of §7.4's report, not a state
here. The error block is AIP-193-style: `domain`, `reason`, `message` and
`retryable` are required, `metadata` (string values), `support_ref` and
`occurred_at` optional; admission reads only
`metadata.cause` (§3) and does not interpret domains, reasons or stages beyond
the last one.

**Progress** (#389). A stage reports `running` when it starts and may repeat
it with `progress`; a repeat is taken as any report is, by its `seq`, and
admission does not interpret `progress` (§5.5: it is for display). Canonical
processing's `enrich` reports `running` with `progress` `null` when it starts
(#636): it counts the items done only as the stage ends, so a count at its
start would stay 0 while they are under way; its `succeeded` carries the items
done, of all of them. Canonical
processing repeats `enrich` `running` while the Document Summary's chunks
complete, with `progress` `{"done", "total", "unit": "chunks"}` (the plan's
chunks done, of all of them): at the first chunk that completes 600 seconds or
more after its previous report, or after the summary started; and, when the
summary has run 600 seconds or more by the time its chunks end, once more then
if chunks completed since the last report. While the summary's overview (its
last step) runs, it repeats `enrich` `running` with `progress` `{"done",
"total", "unit": "requests"}` (#396): the overview's requests answered, of
the requests its plan counts for it, planned as an upper bound that `done`
may stay below; at the first request answered 600 seconds or more after the
previous report. A retried overview counts from 0 again and reports only once
its count passes the last one reported. So a
report means that chunks or overview requests completed since the last one: a
summary that stops completing them sends none, and its request is stalled
`update_interval_s` after its last report (§7.2). A Document gets at most one
such report per 600 seconds of the summary, plus the one as its chunks end
and one per retried overview; a summary shorter than that adds none. Nothing else in `enrich` reports: the
summary's planning, Picture OCR and Interpretation, which run beside the
summary, and a PDF profile's Quality Check after them each run without one.
While chunks or overview requests complete, two reports are at most 600
seconds plus the longest gap between two completions apart; where the
overview begins, add the time the overview Activity waits for a worker. One
request's gap is at most 366 seconds (three attempts of 120 seconds and their
backoff), so 966 seconds plus that wait, inside the 1800 seconds of
`update_interval_s`. Two cases go further. A retried overview adds the time
its failed attempt ran since the last report (up to 600 seconds), the
heartbeat timeout (60 seconds) and the backoff, about 1,630 seconds plus the
wait, which 1800 seconds covers while the wait stays under 170 seconds. A
signal that fails is only logged, so the next report comes 600 seconds later.
Neither has been measured under a burst.

**Candidate.** A thirteenth field, `candidate`, may be left out or `null`, so a
worker that predates it is still taken: `{"ref", "sha256", "size"}`, the
Canonical content object of the run. `ref` is its object key without the bucket,
which the deployment sets: `documents/{document_uid}/revisions/{canonical_revision_id}.json`,
where `canonical_revision_id` is `crv_` and the request id's 32 hex digits
(#57 scopes 3 and 4); any other `ref` forms no acceptance (§3). `sha256` is
lowercase hex and `size` in bytes; any other key is `400`. Admission reads it from the
success at the last registered stage only, for Canonical Acceptance (§3). The
workflow's result carries the same object as `candidate` next to `"outcome":
"complete"`, which the reconciler reads; a malformed one there counts as none.
The last registered stage stays `finalize`: mapping is not a fifth stage,
because old and new versions run side by side during an upgrade and a
different stage count would end a request too early or never.

**Due time** (#389). A fourteenth field, `due_at`, may be left out or `null`:
RFC 3339 with a zone, the latest the attempt's summary ends when its overview
is not retried: the Document Summary's start plus its plan's budget, the
overview's share of it and the overview's timeout slack
(`external_start_to_close_slack_s`); a retried overview, then finalize, may
run past it. Canonical processing sends it on every report after the
summary is planned, and on none when the summary is reused or before it is
planned. Admission reads it from the request's last report for the scan's two
overdue gauges (§9) and for nothing else; it changes no state and promises
nothing to a Source. A report without it is stored without it, so a resend of
a report taken before the field existed still repeats. The `api` has to be
deployed before a worker that sends it (§13).

Changed on 2026-12-06 (#389): `enrich` reported nothing between its start and
its end, and the 1800 seconds of both deadlines were explained by the PROD
burst's wait of 25 minutes. That wait still explains `start_deadline_s`. A
large document's summary outgrows `update_interval_s`: a 20 MB Markdown
`main`'s takes 55 to 99 minutes (computed from 2.4 seconds a request; #372;
replaced by #396 below), and its budget grows with its size (the user's ruling of 2026-12-05, recorded
on [#374](https://github.com/davidlinnnn/data-ingestion/issues/374)).
Changed on 2026-12-06 (#396): the overview reported nothing, so an overview
longer than `update_interval_s` showed a document running normally as stalled;
and a 20 MB Markdown `main`'s budget became 4.1 to 11.1 hours (computed from
4.3 seconds a request, not measured).
Changed on 2026-12-06 (#402): the Markdown `main` limit is 5 MB (the user's
ruling of 2026-12-06, replacing the 20 MB of 2026-12-05); at the limit a
summary's budget is 1.1 to 2.9 hours over the ten shapes of
[#402](../validation/402/README.md) and 6.4 hours for the worst shape found
(sections just above the size that gets a sentence), not a bound (computed
from 4.3 seconds a request at 5 × 2²⁰ bytes, not measured; replaced by #401 below).
Changed on 2026-12-06 (#401): the overview adds a guide request (kept in the
processing record only) before its last reduce, the last reduce is now sized
with the largest guide, and, when its first sentence is dropped, a second
opening follows; the overview's share of the budget counts their rounds.
Recomputed at #401's method, a 5 MB summary's budget is 1.1 to 3.0 hours over
the ten shapes and 6.5 hours for the worst shape found, not a bound (computed
from 4.3 seconds a request, not measured; [#402](../validation/402/README.md),
rerun).

**Current attempt.** Run IDs cannot be ordered, so reports are ordered within
one attempt only. The dispatcher records the run it started as the request's
`attempt_id`, from the start's answer, or from an already-started error's run
when the workflow exists (§9); the reconciler clears it when it sends a lost
workflow back to the outbox. Only the current attempt's reports count:

| Report | Answer |
|---|---|
| The current attempt's, `seq` above the last one taken (gaps are fine) | `202`; taken |
| The same as the last one taken, a resend | `200`; nothing changes |
| The current attempt's, any other report: a lower `seq`, or the last `seq` with another body | `409` with `{"attempt_id", "seq"}`, the current attempt and its last `seq` |
| Another attempt's | `409` with the current position (`seq` 0 before any report); not stored |
| Before the dispatcher has recorded the attempt | `503` `ATTEMPT_NOT_RECORDED` with `Retry-After`: the sender retries within its report budget |
| A request that does not exist or is not a `process` request | `404`; `202`, recording nothing, for a request ID that starts with `chk_` (the adoption gate's test workflow, §3) |

The `409` body is the bare position the sender reads, not an AIP-193 error; its
trace id is in `X-Trace-Id`. A `503` `ATTEMPT_NOT_RECORDED` is the normal race
with the dispatcher's commit and needs no alert.

The first report taken moves a `queued` request to `processing`; a `failed`
report, or a `succeeded` one at the last registered stage, ends it (§3, §5.5).
This rests on admission making every run: canonical processing uses no
workflow-level retry, and operators do not reset its workflows. A run made
outside admission, such as by a manual reset, is not the current attempt: its
reports are `409` and the request is judged stalled (§7.2), while the
reconciler, which follows the workflow ID, still records its outcome when it
ends. No command records such a run; one is added when a reset becomes an
operator procedure.

### 7.4 Projection reports

Ruled on 2026-12-05 and 2026-12-06 ([ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md):
rulings A to E on #325, the mechanics F1 to F8 on #406 and #408, G1 and G2 on
#414), simulated in
[#406](https://github.com/davidlinnnn/data-ingestion/issues/406), written here on
2026-12-06 (#408). Built on 2026-12-07 (#412): the platform's records, the
calls under `/handoff/v1/` and the declarations; a rebind's two records are
#205's. The SDK's client is built (#413), and readiness and the deletion
judgment read the records since 2026-12-07 (#414), and the reference projection
takes its offers through the SDK (#414; its switch: §13). The kept offer
(Kept offers, below) was ruled on 2026-12-09 (#485) and built by #520.

The platform keeps the handoff state: for each projection, what it should hold
and what it has acknowledged. A projection asks for the Documents it is owed,
does its work, asks once before each write to its own store whether that write
may still land, writes, and reports. The report is the acknowledgement. A
Document that is not acknowledged is offered again, unless the platform has
stopped offering a write that keeps failing (§7.4 Reports). The projection keeps no read
position, no ledger and no counter for the handoff (A1, F3). Projection owners
start from the [projection owner guide](knowledge-platform-projection-owner-guide.md),
whose third part is the guide to the SDK's `kp_sdk.handoff` (#407), which wraps
these calls; where they differ, this section wins.

Each rule says where it comes from: a ruling by its letter, #406 where the
simulation tested it, or *decided here* for a rule #408 or #412 set where neither did.
The rulings are recorded on #325
([goal](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7438958210),
[failures](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7440709650),
[rebuilding](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453006415),
[composite products](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453227368),
[the owner's side](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453300075),
[closing rulings](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7455489338)),
on #406 ([F1](https://github.com/davidlinnnn/data-ingestion/issues/406#issuecomment-7456900621)) and on #408
([F1 and F3](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457141704),
[F2 and F4 to F7](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457186135),
[F7a](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457281161),
[F8](https://github.com/davidlinnnn/data-ingestion/issues/408#issuecomment-7457578470))
and on #414 ([G1 and G2](https://github.com/davidlinnnn/data-ingestion/issues/414#issuecomment-7458988377)).

Some rulings bind by what the platform leaves out. It runs no broker and keeps
the state in its own database (A3). It never asks a projection to list its
store and compares no digest (B1′). No call names a copy of a projection's
data, and there is no switch, retention or retirement of one; a projection
may keep serving old data while it builds new data (C0, C1). It records no
approval or evidence of a method change (C4). It does not know whether a
projection batches, or whether a Resource's pages change together (D3, D4).
The SDK is a library the team calls from its own Temporal activities, with no
process of its own to deploy (E2). A projection reads no change feed and reports
no cursor: the platform derives what is owed from the records (F3). What a
Source sees follows ADR-0017 (A4).

```mermaid
sequenceDiagram
  participant W as Owner's worker
  participant A as api
  W->>A: POST /handoff/v1/offers (take)
  A-->>W: offers, each with a token
  W->>W: the owner's own work
  opt longer than the wait
    W->>A: POST /handoff/v1/progress (still working)
  end
  W->>A: POST /handoff/v1/confirmations
  A-->>W: write, discard or done, per token
  W->>W: write to its own store, within the write window
  W->>A: POST /handoff/v1/reports (done)
```

For a kept offer, "still working" does not reach past the keep end (Kept
offers, below; #520).

**Identity and registration.** A projection calls with its service
credential, registered in `KP_PIPELINES` (§7.3) with the projection's name as
its `track`, and in `KP_AUTHZ_PEP_CREDENTIALS` for §5.9's `/read/v1/` routes:
the content reads and the read of a Document's catalog fields and Source
Metadata. A projection's registration carries, beside `pipeline_id`
and `track`, three values that are the projection's own and a fourth it may
leave out (B5, F1, F6; values provisional until #99):

| Field | Meaning | Default |
|---|---|---|
| `wait_s` | How long an offer of a revision waits for a report before the record is offered again. Counted from an offer's first keep, it is also the keep end of a kept offer, which "still working" does not move (Kept offers, below; #520): it covers the time from a `take` to the `confirm`, the wait in the owner's own queue plus its longest round | Required (suggested 1800) |
| `removal_wait_s` | The same, for a removal; short enough for the cleanup target of §8 | Required (suggested 120) |
| `write_window_s` | After a `write` answer, the time within which the store write lands or is abandoned | Required (suggested 60), at most 300 |
| `max_failed_reports` | How many offers of one write target that end without success, by a `failed` report or by silence, stop the platform offering it (Reports, below; #507). The name is kept from #479 | 8 when left out; an integer from 1 to 50 (#479) |

`start_deadline_s`, `update_interval_s` and `stages` do not apply to a
projection: the wait covers a batch window (D3), and silence is judged per
record (Silence, below). The `api`
refuses to start on a projection's registration without the three values,
with `write_window_s` above 300, or with a `max_failed_reports` that is not an
integer from 1 to 50; `set-profile`, which accepts only the names
`KP_PIPELINES` registers as projections (ruled 2026-12-09, #517), refuses
to run on such a registration too; the other roles do not read them and
start. The `api` also refuses a projection whose credential
`KP_AUTHZ_PEP_CREDENTIALS` does not register, which opens `/read/v1/` to it;
`set-profile` does not read that setting and does not check it (#587). An `api`
image before #479 refuses any registration that names `max_failed_reports`
(§13 has the order).
*Decided here.* A team changes its values by a pull request to the platform's
deployment repository, as for the rest of `KP_PIPELINES`. A call without a
registered projection credential is `401`; canonical processing's is `403`. A
body that breaks the shapes below is `400` and changes nothing. Canonical
processing's credential is `403` whatever a JSON body holds.

**The record.** The platform keeps one record for each projection, Document and
Resource (#406). Keying by Resource makes a rebind two records: the old
Resource's is owed a removal, the new one's a write, each acknowledged on its
own (#406 REBIND).

- **Target**: what the projection should hold now, computed from the current
  state: the Document's current Canonical Revision when the Document is not
  deleted, is bound to the record's Resource and has a current Canonical
  Revision, and the Source's Knowledge Profile names the projection (E5);
  nothing otherwise. Withdrawal (#56) is not in the pilot; when it is built, a
  withdrawn Document's target is nothing.
- **`seq`**, and the target it stands for: the platform raises `seq` each time
  the target changes and at each declared redo, and stores the target with it
  (#406). A token carries the `seq`, and an acknowledgement is ordered by it,
  not by the revision: a target that goes from A to B and back to A gives three
  numbers, and the late acknowledgement of the first A is not taken (`ignored`,
  Reports below; #406 ABA;
  comparing revisions fails 331 of 1,000 seeds).
- **Generation**: the generation under which the record was last written. The
  projection's current generation is a fresh random value minted by each
  Reset (Declarations, below), never a counter and never a declaration's
  number. A record written under an earlier generation counts as reset:
  possibly held, nothing acknowledged, owed (F8, F5). A Reset raises no `seq`:
  the generation refuses the earlier tokens, which is what the raise did in
  #406's model. *Decided here.*
- **Confirmed**: the generation, `seq` and action of the last write the
  confirmation let through, and when its write window ends.
- **Acknowledged**: the last acknowledgement taken: the generation it was
  taken under, its `seq`, its outcome (`done` or `skipped`), its action, its
  revision, when it was taken, and a `skipped`'s error. Only an acknowledgement of the projection's current generation
  counts for owed and possibly held; what a Source is shown reads it whatever
  its generation (below), so a Reset changes no `process` request's row (a
  deletion not yet judged waits again, §5.5), except a stopped `failed` row of
  a request not yet settled, which becomes an ordinary `failed` row again
  (Reports, §5.5).
- **Served**: the revision of the last `done` of a write. A `done` of a
  removal clears it; a `skipped` and a Reset leave it (the Reset: ruled, G1).
  What a Source is shown reads it (below). *Decided here.*
- **Offer**: the current offer, if any: its kind, its due time, the failures
  in a row of this `seq`; how the last offer ended other than by a raise or a
  Reset (a `done`, `skipped`, `failed` or silence), for which target, when, and
  a `failed`'s error; for a kept offer, that target is the offer's own
  revision and not the record's target, an end at its keep end leaves the last
  end as it was, as a raise's and a Reset's do, and the record also keeps the
  time of the offer's first keep and whether a "still working" was taken on it
  since (Kept offers, below; #520); the `stage` and `progress` of its last "still
  working" for its current target; and when the record was last taken and
  that take's target (none for a removal), kept after the offer ends, which a
  row shows as `taken_at` (§5.5). An offer of an earlier generation ended in
  silence only if its due time passed before the Reset or restore that ended
  that generation, whose moment the projection keeps (for a generation with
  no recorded moment, at the projection's last Reset).
- **Marks**: the Knowledge Profile change and the redo the record reflects
  (below), the `seq` at which the last redo reached it until that is
  acknowledged (`redo_pending`, Declarations), and when it became owed.

The projection itself has its current generation, the declarations applied to
it, and the time of its last `take`. Two values follow, and every rule below
reads them:

- **Owed**: the acknowledged `seq` is below the record's `seq`, an
  acknowledgement of an earlier generation counting as none, and the target is
  a revision or
  the record is possibly held. A record that never held anything and is owed
  nothing is not offered (#406).
- **Possibly held**: a write was let through, and the last one let through is
  not a removal that was then acknowledged; or the record counts as reset. It
  turns false only by a removal confirmed and acknowledged, or by the
  projection's retirement. A record offered but never let through to write is
  not held: the owner puts a Document's new content in its store only after
  that Document's own offer was confirmed (F2), so deletion judgment does not
  wait for it (B2). Possibly held is about what the projection may still let
  be found: once a removal is acknowledged the record is not possibly held,
  while the team may still keep the Document's data marked until its limit
  (The owner's obligations).

A record is created at its first raise. A change of a single Document
(Canonical Acceptance, a deletion, a rebind) raises its records in its own
transaction, which locks the Document. A change that fans out, a Knowledge
Profile change or a declared redo, is recorded first: the Source's
`profile_seq`, or the projection's redo number. `kp-admission declare` then
walks the Documents it reaches in `document_uid` order, one Document per
transaction, raising their records or creating them, and keeps per Source and
projection the change it is applying and the last Document it reached; a run
that stops is resumed there by the next, every minute, until every walk has
finished (`raising`, below). *Decided here.* A raise still to come cannot let an old write land: the
confirmation computes the target from the current state in its own
transaction (Confirmations, below). That meets #406's sixth condition from the
records alone. *Decided here.* A change that leaves
every target as it is, such as a change of `title`, `source_url` or Source
Metadata, raises nothing and is offered to no projection. An owner that keeps a
Document's catalog fields and Source Metadata reads them through
`GET /read/v1/documents/{document_uid}` (§5.9) when it writes the Document. Nothing offers a change of only these, so its store has
the new values at its next write offer of that Document, which may never come
(#443, a known limit).

**Offers.** `POST /handoff/v1/offers` (`take`) with `{"limit", "removals_only"}`:
`limit` 1 to 1000; `removals_only` optional, a boolean, `false` by default. It
answers `200` `{"offers": [...]}`, possibly empty: the owed records that have no
current offer, whose retry interval has passed and that are not stopped
(Reports, below), at most `limit`. Each write it offers counts toward that
write's limit (Reports, below; #507). With `removals_only` `true`, only the removals among them, the records
whose target is no revision (`action` `remove`), in the same order and under the
same `limit`, so an owner at its own limit of work in progress still takes its
removals (ruled 2026-12-08, #476). A removals-only `take` is a `take` call: the
projection has pulled (Silence, below). The field is a strict boolean: a string
or a number is `400` `INVALID_ARGUMENT`. An api from before #476 answers a body
that carries `removals_only`, `false` included, `400` `INVALID_ARGUMENT`, so a
client sends the field only when `true` (§13). *Decided here*: the user ruled
the option; that it counts as a `take`, its strict type and the `400` are this
document's. Removals come first, then day-to-day changes (`update`), then bulk work (`redo`, `bulk`) (C5);
within each, the record owed longest first. Taking an offer is one atomic
update per record, so two workers that pull at once never get the same record
(E3). An offer carries:

| Field | Meaning |
|---|---|
| `token` | Opaque, at most 512 characters, signed by the platform and naming the projection that took it; the owner sends it back unchanged. A token whose signature fails, or of another projection, is `400` for the whole call; a signed token of an earlier generation, one from before a rewind included, gets `discard` per item (*decided here*) |
| `document_uid`, `resource_id` | The record's Document and Resource |
| `action` | `write` or `remove` |
| `kind` | `removal`; `update`, a day-to-day change; `redo`, from a declared redo, which the owner does not skip because its store already holds that revision; `bulk`, the fill of a newly added projection, which the platform follows from the acknowledgements with no report from the team that a Source was read (E4), a write offered again after a reset, or the new revision of a request the platform started (a platform refresh, §5.5; one that replaces a withdrawn version's revision is an `update`): bulk work never goes ahead of a day-to-day change (C5, which keeps the order ADR-0018 says stands; *decided here*) |
| `source_revision_id`, `canonical_revision_id` | The target revision; `null` for a removal |

A record with a pending redo that then gets a new revision is offered once,
as that raise makes it (`update` for a Source's new revision, `bulk` for a
platform refresh), and one processing settles both (#406); a record whose
target is a revision and that a new revision raises after a redo is declared,
before the redo's walk reaches it, is offered as that raise makes it, and the
walk passes it. Each of these two is a new target, which no store holds yet.
The redo's own raise is offered as `redo`, also for a record owed as `update`,
since the store may hold that revision already from the program before the
redo; the record keeps the time it became owed, so it comes ahead of the redos
and bulk work owed after it. All of them count in `redo_pending` (Declarations,
below) until they are acknowledged. *Decided here* (#433). Several changes
while a worker was down are offered once, with the latest target (F3).
The owner pulls again when it wants more; an empty answer means nothing is owed
now. An offer whose due time has passed is offered again, maybe to another
worker; the earlier holder's token stays valid for a confirmation while the
`seq` and the generation are unchanged (#406 D3-batch: a batch longer than the
wait still converges). After a raise, the one token of an earlier `seq` that
may still be confirmed is that of the record's kept offer (Kept offers, below; #520).

The key that signs the tokens is made once, when the platform's database is
created, and is backed up and restored with it; v1 does not rotate it (a
rotation policy, if the company sets one, reopens this). If the key leaks,
platform operations replace it: a one-off Job, run by the role that owns
`handoff_platform`, updates its row with the expression `schema.sql` uses, and
no pod is restarted, since the key is read at each call. Every token handed out before
is then `400` for the whole call, as a token whose signature fails. The owner
drops that work and takes again: each record whose offer it held is offered
again once that offer's due time, or its write window, and then the retry
interval of that failure have passed, since that expiry counts as a failure in
a row (Silence and Reports, below). A restore of a backup
taken before the change brings the old key back, and it is replaced again.
*Decided here* (#433).

**Still working.** `POST /handoff/v1/progress` (`working`) with
`{"items": [{"token", "stage", "progress"}]}`, 1 to 1000 items, `stage` and
`progress` optional (`progress` is `{"done", "total", "unit"}`), answers `200`
`{"results": [...]}`, one per item in order, each `{"result"}`: `taken` or
`ignored`. For the
current offer of the token's record, not in a write window, it moves the due
time to now plus `wait_s` (`removal_wait_s` for a removal) and keeps the item's `stage` and
`progress` for the row's `details` (§5.5); one the item leaves out clears the
earlier value. Anything else is `ignored` and
changes nothing: a write window is not extended (F1), and an earlier holder
does not extend the current holder's offer. There is no cap on the total
extension (B5), except for a kept offer: its due time moves no later than its
keep end, and its `stage` and `progress` are not stored (Kept offers, below; #520). The platform alerts once one offer passes 24 hours (F6).

**Confirmations.** Before every write to its own store, a removal included,
the owner calls `POST /handoff/v1/confirmations` (`confirm`) with
`{"tokens": [...]}`, 1 to 1000, and gets `200` `{"answers": [...]}`, one per
token in order, each `{"answer"}`, and for `write` also `write_within_s`: the
whole seconds left in the record's write window when the platform answered,
rounded down (F1). The owner's deadline is the moment it sent the confirmation
plus `write_within_s`, so a slow answer only shortens it; `0` means less than a
second is left, and the owner abandons the write. *Decided here.*
Deleting for good the data an acknowledged removal marked is not such a write
(The owner's obligations).

| Answer | When | The owner |
|---|---|---|
| `write` | The token's generation is the projection's current one and its `seq` is the record's, the record is not acknowledged at that `seq` in the projection's current generation, the target computed now is the token's, and no other write of the record is in its window. The token of the record's kept offer, whose `seq` is below the record's, gets `write` by its own conditions (Kept offers, below; #520) | Writes before its deadline, or abandons the write |
| `done` | The token's generation is the projection's current one, its `seq` is still the record's, and the record is acknowledged at that `seq` in that generation (`done` or `skipped`). The token of the record's kept offer gets `done` when the offer's own `seq` is acknowledged so, and that answer ends the kept offer (Kept offers, below; #520) | Drops its work; nothing is owed for it |
| `discard` | Anything else: a token of an earlier generation, or one whose `seq` is no longer the record's (any raise: a new revision, a deletion, a profile change, a redo), even when that `seq` was acknowledged before the raise, except the token of the record's kept offer while that offer has not ended (Kept offers, below; #520); a target that changed and is not raised yet (a Knowledge Profile change `declare` has not reached; a deletion, a supersession and a rebind raise the record in their own transaction); or another worker's write of the record in its window | Drops its work; the record is offered again when it is still owed |

The platform judges in the table's terms in this order: the token's generation
and `seq`, then the acknowledgement, then the target, then another worker's
window. *Decided here.* A token whose `seq` is below the record's goes past the
first step only when it is that of the record's kept offer and the offer has
not ended (Kept offers, below; #520).

A `discard` for a target that changed and is not raised yet does not end the
offer. The offer runs out at its due time and counts as a failure in a row, as
any silent offer does (Silence, below), so the record is offered again once the
retry interval of that failure has passed too (Reports, below), unless
`declare` raises it first, which ends the offer and offers the record at once
if it is still owed. A kept offer that runs out after this `discard` counts no
failure in a row and sets no interval (Kept offers, below; #520).
It may get `discard` again until `declare` reaches the Document. That needs the
walk to lag behind the change by more than the wait. *Decided here* (#433).

The answer to another worker's write in its window is `discard`: #406's model
answered "busy", and its owner dropped the work on any answer other than
`write`. If that write is never reported, the record is offered again.
*Decided here* (ADR-0018, Open). A token already let through answers `write`
again while its window is open, its `seq` is still the record's, that `seq` is
not acknowledged and the target stands, with the time left and without
extending the window, so an owner whose answer was lost may ask again. A
let-through token whose `seq` was raised during its window gets `discard`; one
whose `seq` was acknowledged (a `done` resent, or a `skipped`) gets `done`; one
whose target changed and is not raised yet gets `discard`. This holds for a
token of the projection's current generation only: after a Reset the token gets
`discard` even inside the window of its own write, and the window still holds
the record back (Declarations, below). A token that asks again after its window
has ended is judged as any token is: `write`, with a new window, when the
conditions of the table hold. *Decided here.* A kept offer's token asks again
by the rules of Kept offers, below (#520).

A `write` answer records the write as confirmed, opens the record's write
window, and makes the record possibly held. The calls lock the Documents in
`document_id` order, as declaration, finalization and Source Deletion's judgment
do, so a judgment either sees the confirmed write or finds that the
confirmation refused it. What the owner does after `discard` or `done` is its
own; the platform manages no conflict inside the projection's store (F1). The
owner's obligations around the write are listed below (The owner's
obligations); the platform takes no list of the Documents on a page (F2).

While a record's write window is open, the platform offers it to no one, its
removal included, so a removal waits at most one window behind a write in
progress (F1). An offer not yet confirmed holds nothing back: a raise of the
record's `seq` ends it, its token gets `discard`, and the record is offered
again at once, a removal included (D3; #406's model ends such an offer the
same way), unless the raise keeps the offer (Kept offers, below; #520). A raise also ends an offer whose write was let through, a kept offer's
included; its window stays open, so the record is offered again when the
window ends, also when the writer never reports. *Decided here.*

**Kept offers.** Ruled on 2026-12-09
([#485](https://github.com/davidlinnnn/data-ingestion/issues/485)), written
here on 2026-12-09 (#519) and built by #520; before it, a raise of
any kind ended an offer not yet confirmed, its token got `discard`, and the
record was offered again at once. Each rule names its evidence. **S**: it ran
in the model of #478
([conclusion](https://github.com/davidlinnnn/data-ingestion/issues/478#issuecomment-7516097457)),
whose 1,000-seed runs show safety: a store does not go back from a later
revision to an earlier one, and a deleted Document is not written back. **V**: the 18 scenarios of #514,
run on a prototype of the platform's handoff code
([conclusion](https://github.com/davidlinnnn/data-ingestion/issues/514#issuecomment-7552408306)),
for what a Source is shown. **T**: verified by #520's
tests, on the platform and, where it models the case, on `FakePlatform`
(`tests/test_handoff.py`, `tests/admission/test_kept_offers.py`,
`tests/admission/test_kept_offer_rows.py`); a scenario named beside a T (such as
s6) is #514's, first shown on that prototype and now a test of that name.

A raise of a record's `seq` **keeps** the record's current offer, which is then
a **kept offer**, when all three conditions hold. Any other raise ends the
offer.

1. The raise replaces a target that is a revision with a Canonical Revision of
   a later Source Revision (a higher `sequence`, §3). A record is one
   Document's under one Resource, so both revisions are that Document's under
   that Resource (S). The two revisions decide, whoever started the request
   that made the later one: the scan's rerun of a later Source Revision (§9)
   keeps an offer as a Source's own request does (*decided here*).
2. The offer is not confirmed, its due time has not passed, and no write
   window is open on the record (S).
3. For the first keep of an offer only: the revision being replaced, which is
   the offer's own, was not made by a Processing Profile version that is
   withdrawn (§3) at the raise. Canonical Acceptance holds that fact when it
   makes the new revision current. A kept offer stays kept at a further raise
   that meets conditions 1 and 2, whatever version made the revision being
   replaced: its keep end was fixed at the first keep, so a further raise
   extends nothing (*decided here*; T).

| Change | An offer not confirmed, due time not passed | A kept offer, not confirmed | An offer whose write is let through, kept or not | Evidence |
|---|---|---|---|---|
| A Canonical Revision of a later Source Revision becomes the target, and the revision it replaces was not made by a withdrawn version | Kept: the first keep, which sets the keep end | Stays kept: the target moves, the keep end does not | Ends; the window stays open | S; T for a kept offer whose write is let through |
| The same, and the revision it replaces was made by a withdrawn version. Two orders give this: the Source's later revision is accepted while the current revision is a withdrawn version's; or the scan reruns a later Source Revision whose request ended `VERSION_WITHDRAWN` (§9), and it is accepted before the scan's redo (§9) of the current revision | Ends | Stays kept: condition 3 is of the first keep only | Ends; the window stays open | T; *decided here* for both |
| A Canonical Revision of the same Source Revision becomes the target: a platform refresh, or the scan's redo (§9) of a withdrawn version's revision | Ends | Ends | Ends; the window stays open | S |
| A Redo (Declarations) | Ends | Ends | Ends; the window stays open | S |
| The target becomes nothing: a deletion, a rebind, a Knowledge Profile change that drops the projection | Ends; the removal is offered at once | Ends; the removal is offered at once | Ends; the window stays open, and the removal is offered when it ends | S for a deletion; T for a rebind and a Knowledge Profile change |
| A Reset, or a restore of the platform's database (Declarations) | Ends | Ends | Ends; the window stays open | S for a Reset; T for a restore |

Where the table says "ends", the rules of before #520 hold: the offer's token
gets `discard`, and the record, when still owed, is offered at once, or when
the open window ends. An offer whose due time has passed ended in silence at
that time, before the raise (Silence): it is not kept, and the raise offers the
record at once (S). One rule holds for every offer in a write window, kept or
not: a raise of any kind ends the offer and leaves the window (*decided
here*; T for a kept offer).

- **The keep end** is the time of the first keep plus the projection's
  registered `wait_s` (ruled, #485: the
  [supplement to C2](https://github.com/davidlinnnn/data-ingestion/issues/485#issuecomment-7552415892)
  and the
  [closing comment](https://github.com/davidlinnnn/data-ingestion/issues/485#issuecomment-7552972302);
  T: the prototype used a constant). The first keep is the Canonical
  Acceptance (§3) that made a later Source Revision's revision the record's
  target while the offer was open: not the admission of that revision's
  request, and not the offer's take (*decided here*: a record's target
  becomes a later revision only at Canonical Acceptance). A later keep of the
  same offer does not move it (T; s6). The keep end is enforced through the
  offer's due time only: the keep changes no due time and reads no
  registration, and a call judges a kept offer by whether it has ended, never
  by a keep end computed at that call. With `wait_s` unchanged the due time,
  set by the take or by a "still working" before the keep, already stands at
  no more than the first keep's time plus `wait_s`. A change of the
  registered `wait_s` reaches an offer at its next "still working", as for
  any offer's due time; until then the offer's due time, set with the earlier
  value, stands. So after a lowered `wait_s` an offer can end later than the
  keep end computed from the new value, at the latest at the due time it
  already had. The
  record stores the first keep's time, and whether a "still working" was
  taken on the offer since, both with the number of the offer they are of, so
  that marks left on an offer that has ended keep no later one (#520; §13).
- **`wait_s` is a condition of the keep.** A kept offer whose `confirm` comes
  after the offer has ended gets `discard`; the offer ends at its due time at
  the latest, and "still working" moves that no later than the keep end. So a
  projection's `wait_s` covers the time from a `take` to the
  `confirm`: the wait in the owner's own queue plus its longest round. The
  protection counts from the `take`; the protocol has no signal that work
  started (ruled, #485). In #478's model, with a round of 30 minutes, 4
  Documents to a page and each changed once an hour, an owner that takes only
  when it is free lost 0% of its rounds with a keep end of one round plus 5
  minutes, 3.6% with one round and 42.7% with half a round (S; each figure
  is one cell of 20 seeds of 100 hours, not a 1,000-seed run).
- **While an offer is kept**, the record has a current offer, so no `take`
  offers it to anyone, and the later revision waits: a record still has one
  offer and one write window at a time (A2). A further raise is judged by the
  table (S; s6 for a second later revision).
- **"Still working"** on a kept offer is `taken` while the offer has not
  ended and no write of it is let through; in its write window it is
  `ignored`, as for any offer (Still working). It moves the due time to the earlier of now plus `wait_s` and the
  first keep's time plus `wait_s`, with the registration the `api` holds at
  that call, as for any offer's due time, and stores no `stage` or `progress`.
  Every "still working" taken after the first keep therefore leaves the due
  time at the keep end. (S for the cap: without it, a worker that keeps
  sending "still working" holds the later revision back for good. V for the
  progress. T for the cap computed from `wait_s`: the prototype used a
  constant.)
- **A kept offer ends** in one of these ways. After each, the record, when
  owed, is offered at once, or when a write window still open on it ends; no
  retry interval follows (S; V for the ends #514 ran, each named below; T
  for the keep end and for the raises the table marks T).
  - Its `done` or `skipped` is taken (Reports; s1a and s1b a `done`, s4 a
    `skipped`). The acknowledgement is of the offer's `seq`, which is below the
    record's, so the record stays owed.
  - Before a `write` answer: its `failed` report is taken (s2), or its due
    time passes (s3a for silence). That due time is silence (Silence) when no
    "still working" was taken on the offer since the first keep, and the keep
    end when one was.
  - After a `write` answer: its `failed` report ends the offer and leaves the
    write window open until its `done` is taken or the window ends, as Reports
    has it (s5a). Without a `failed`, the offer ends when its `done` is taken
    or its write window ends (s5b for the window).
  - A `confirm`, or a `done` or `skipped` report, of its token finds the
    offer's `seq` already acknowledged in the projection's current
    generation, by an earlier holder's `skipped` or late `done`. The
    `confirm` answers `done` and the report is `ignored` as a resend
    (Reports); either ends the kept offer.
    Without this rule the kept holder's own `skipped`, sent after an earlier
    holder's was taken, would be `ignored` and the offer would run on to a
    stall although the owner answered. A `failed` of its token is taken and
    ends the offer by the rules above; a "still working" stays `taken` and
    ends nothing (*decided here*; T; s14 for the `confirm`).
  - A raise or a Reset that does not keep it (the table; s7 a deletion, s9 a
    Reset, s10 a Redo, s11 a platform refresh).
- **The end at the keep end** is the platform's own, for the later revision,
  as a raise's end is. It is neither a report nor silence: it leaves the
  record's last end as it was, shows no error and is no stall (§7.2; ruled,
  #485; T). A kept offer that ends in silence shows `PROGRESS_STALLED` as any
  silent offer does (§7.2; V: s3a, s5b, s8b). So a kept offer that sends one
  "still working" after the keep and then goes silent before its `confirm`
  ends at the keep end and shows no stall for that round.
- **Counting.** A kept offer's end without success (a `failed` report,
  silence, the keep end, or its write window ending with no `done`) is no
  failure of the record's `seq`: it adds nothing to the failures in a row, and
  nothing to the count toward `max_failed_reports` of the later revision,
  whose count starts at its own first take (Reports). The keep voids the
  stopping-offer mark, so a kept offer stops no record: the count of an
  earlier `seq` does not stop a record that has moved to a later one
  (*decided here*, told to the user under #485's E; T; s8a, s8b).
- **The end of an offer is recorded with the offer's own revision**, not with
  the record's target at that moment (The record). A kept offer's `failed`
  therefore shows on the rows §5.5 gives it for that revision, and not as a
  failure of the later one (T; s2, s5a, s8a).
- **`confirm` with a token whose `seq` is below the record's** gets `discard`,
  unless the token is that of the record's kept offer and the offer has not
  ended. The token of an earlier holder of the kept offer's `seq`, whose own
  offer ran out before the keep, gets `discard` too: what Offers allows an
  earlier holder ends at the keep (T; #514's fourth rule). The kept offer's
  token gets:
  - `write`, when its generation is the projection's current one, the offer's
    `seq` is not acknowledged in that generation, the target computed now is
    the record's and a revision, and no other write of the record is in its
    window. The answer records the write as confirmed at the token's `seq`,
    opens the write window and makes the record possibly held, as any `write`
    answer does; until the token's `done` is taken or the window ends, the
    record is offered to no one, its removal included. (S: over 1,000 seeds,
    3,244 offers kept and 1,152 writes of an earlier revision let through, and
    no store went back to an earlier revision; with a kept token let through
    after its offer had ended, stores went back 15 times.)
  - `done`, when the offer's `seq` is acknowledged in the projection's current
    generation, by an earlier holder's `skipped` or late `done`. That answer
    ends the kept offer, as the ends above say of this `confirm` and of a
    `done` or `skipped` report that is a resend (T; s14).
  - `discard`, when the target computed now is not the record's (a Knowledge
    Profile change `declare` has not reached). As for any token, that answer
    does not end the offer (T).

  A kept offer's token that was let through and asks again in its window gets
  `write` with the time left, as any let-through token does. After that window
  has ended, or after a raise during it, it gets `discard`: a kept offer has
  one write window (T).
- **A removal does not wait for a kept offer that is not confirmed.** The
  deletion's raise ends the offer, and the removal is offered at once, to a
  removals-only `take` as well (S: in the model's control that kept an offer
  at a deletion too, a Document judged deleted was written back, in 10 seeds;
  T for the removals-only `take`). Behind a kept offer's write that is let
  through, the removal waits at most one write window, where before #520 that
  write got `discard` (S).
- **The bound.** With `wait_s` unchanged during the keep (The keep end,
  above), the later revision is offered at the latest at the keep end plus
  `write_window_s`, which is 1,860 s after the first keep with the suggested
  values, and is served one round of the owner's processing after that. This
  follows from the rules above: the keep end, then one write window. #478's
  page scenarios measured 64.5 minutes at worst from the later revision's
  admission, not from the first keep, to served, with a round of 30 minutes
  and a keep end of one round plus 5 minutes (S; each cell is 20 seeds of 100
  hours).
- **A version withdrawn while an offer is kept** changes nothing on the
  record, and neither does a further raise that replaces a withdrawn
  version's revision. The kept offer runs to its end as any open offer does:
  the handoff is not told of a withdrawal, and a withdrawn version's revision
  stays served until its redo is accepted (§3). Condition 3 keeps the first
  keep from extending the life of an offer of such a revision; it does not
  keep that revision out of a store (T).

**Reports.** `POST /handoff/v1/reports` (`report`) with
`{"items": [{"token", "outcome", "error"}]}`, 1 to 1000 items, answers `200`
`{"results": [...]}`, one per item in order, each `{"result"}` (`taken`,
`ignored` or `refused`) with a `reason` when it is `refused`. `outcome` is
`done`, `skipped` or `failed`; `error` is the error block of §7.3, present exactly for `skipped` and
`failed`. A run of a Resource reports its Documents together, each one true for
its own Document (D1, D1′).

- **`done`** is the acknowledgement: the write the confirmation let through for
  this token's `seq` has landed, or the removal is done, so that nothing the
  projection serves finds the Document under the record's Resource (The
  owner's obligations). It is `taken` when the
  token's generation is current and its `seq` is above the acknowledged one
  (an acknowledgement of an earlier generation counting as none), and records
  the token's generation, `seq`, action and revision as acknowledged. The same
  generation and `seq` again is `ignored` (a resend); a lower `seq` is
  `ignored` and changes nothing (#406 ABA, NC2). A resend with a kept offer's
  token also ends that offer (Kept offers, above; #520). A `done` is taken only when the last write let
  through has the token's generation and `seq`; any other is `refused`,
  `UNCONFIRMED`, and changes nothing. A store that already holds the target
  still asks first, then reports, as #406's owner did (SC22, B4); its model
  never refused a report. *Decided here.*
  The platform judges a `done` in this order: the token's generation, then the
  acknowledged `seq`, then the write let through; so a `done` of a lower `seq`
  whose write was never let through is `ignored`, not `refused`. *Decided here*
  (#433).
  An acknowledgement of a `seq` below the record's leaves the record owed: it
  records a true, older state. A `done` taken from the write the window was
  opened for ends that window, so a removal owed behind it is offered at once
  (#406's model closes the window the same way), and so is the later revision
  behind a kept offer (Kept offers, above; #520).
- **`skipped`**: the owner decides not to write this target. Taken by the same
  `seq` rule as `done`, with no confirmation: it is no store write, so it leaves
  possibly held as it was, and a store that held an earlier revision still
  holds it. The record is settled at that `seq`, and the row shows `skipped`
  (§5.5). A kept offer's `skipped` is of a `seq` below the record's: it ends
  that offer, the record stays owed for its later target, and no row shows
  `skipped` for it (Kept offers, above, and §5.5; #520). A removal
  cannot be skipped: `refused`, `REMOVAL_NOT_SKIPPABLE`
  ([ADR-0014](../adr/0014-removal-by-projection-cleanup.md)). *Decided here.*
- **`failed`**: taken only from the current offer's token; an earlier holder's
  is `ignored`. The offer ends and the record keeps the error for its row; a
  write window opened for it stays open until it ends, since a write the owner
  gave up on may still land. With
  k failures in a row of this `seq`, the next offer comes no sooner than
  30 seconds × 2^(k−1), at most 1 hour, or 5 minutes for a removal (B6, F6),
  and the platform alerts at the fifth failure in a row of a record not stopped
  (F6, `kp_handoff_records_failing`).
  A new `seq`, or a `done` or `skipped` taken, starts k again from 0. A kept
  offer's end without success adds nothing to k and sets no interval (Kept
  offers, above; #520).
  Separately the platform counts the offers of a write for its generation and
  `seq`: each `take` that offers the write is one, however often a token
  confirms again; a removal's are not counted. The take that brings the count
  to the projection's `max_failed_reports` (8 unless registered, Identity and
  registration) marks its offer as the stopping offer, and the first end of
  that offer without success stops the record: a `failed` report, at the
  moment the platform's database clock records, or silence (below), at the due
  time that passed. The platform then offers the target no more, removals-only
  or not, and counts the stop in `kp_handoff_stops_total`, which has an alert
  of its own. A `done` or `skipped` on the stopping offer settles the
  record and stops nothing; "still working" moves its due time as for any
  offer. An earlier token's `confirm` that opens a window takes over the open
  offer; when the open offer is the stopping offer, the window becomes the
  stopping offer, and its end without success stops the record. Ruled 2026-12-08 (#479): the limit, 8 by default, and the row and the
  request (§5.5); ruled 2026-12-09 (#507): silence counts toward the limit, and
  the row of a record stopped by silence shows the platform's error (§5.5);
  *decided here*: counting per offer, the anchor to generation and `seq`,
  the registered value and its range, what restarts the count, and a removal
  never stopped. A stopped
  record stays owed: the summary counts it in `stopped` and in no owed count,
  and its row is `failed` and final (§5.5). A raise of the record (a new
  target: a new revision, a platform rerun, a rebind; or a Redo) or a Reset
  moves it to another `seq` or generation, which restarts the count at 0 and
  offers it at once. A raise that keeps the record's offer restarts the count
  the same way, voids the stopping-offer mark and offers the record once the
  kept offer ends, so a kept offer stops no record (Kept offers, above; #520). A Knowledge Profile change restarts it only when it
  changes the record's target: the projection dropped (the record walked to a
  removal) and added back; dropped and added back within one `declare` cycle,
  the record keeps its target and stays stopped. The count is compared with the
  value registered when each take is made (#507): a lower value marks the
  record's next offer, so its end without success stops it; a higher one
  spares no offer already marked and restarts no record already stopped. A
  late token of an earlier offer of the same `seq` still gets `write`
  (Confirmations); its `done` serves the target and ends the stop, its `failed`
  changes nothing more (the row keeps the error and time it stopped with), and
  its window ending in silence leaves the record stopped. A `failed` sent after
  its offer's wait has passed is `ignored`; that offer has ended in silence
  and counts as such, so a projection that always outlasts its `wait_s`
  without "still working" is stopped at the limit.
  A read of §5.9 (content, an artifact, or a Document's catalog fields and
  Source Metadata) that fails, once the reader's retries are spent, is
  reported `failed` with that failure's own reason as the error block's
  `reason`: the reason of the platform's answer (§12 lists those of the §5.9
  reads), or the reader's own reason for a read that got no answer (the SDK's
  `UNREACHABLE`); the platform does not interpret it (§7.3). Ruled 2026-12-07
  (#433; the catalog fields read, #443).

Every report is safe to resend. A `failed` of a dropped result, for example after
`discard`, is not sent: the record is offered again anyway. A `refused` item is
a defect in the owner's program, or a report overtaken by a newer write: it
changes nothing, and the record stays owed and is offered again.

**The owner's obligations.** The platform cannot see these broken; each is the
team's (ADR-0018, Consequences):

- After a `write` answer, the write lands before its deadline or is abandoned
  (F1).
- A Document's new content goes into the store only after that Document's own
  offer was confirmed, and a late publish does not write a removed Document
  back (F2).
- A `done` is true for that Document: everything the projection serves from it
  reflects the revision (D1′). A run of several Documents acknowledges them
  when it is wholly complete (D1).
- A page regenerated for another Document's change keeps a failing Document's
  old content, taken from the team's own store; never a removed Document's
  (D2).
- A removal's `done` means that from that moment no query, search, link or
  regenerated page of the projection finds the Document's data under the
  removal's Resource or cites it, a copy kept for going back included; the
  same Document under another Resource stays
  ([#406 rules](https://github.com/davidlinnnn/data-ingestion/issues/406#issuecomment-7455831896), item 1).
  Two obligations follow that `done`:
  - Data the team keeps after it, marked as removed instead of deleted, is
    deleted for good no later than 30 days after it (provisional; the
    platform deletes its own copy 30 days after the deletion is recorded,
    §8). The limit binds the team's online store, not its backups.
  - Marked data is used again only after the platform offers that Document
    again and the confirmation of that offer answers `write`; the team never
    brings it back on its own.

  Ruled on 2026-12-08 ([#474](https://github.com/davidlinnnn/data-ingestion/issues/474)
  A3, [#475](https://github.com/davidlinnnn/data-ingestion/issues/475#issuecomment-7517517105)):
  a removal may mark the data first and delete it later on these three
  conditions, which replace "every copy cleared" (ADR-0018 C0), and the 30
  days do not cover backups. *Decided here*:
  - The `done` asserts the first condition only. Data left past its limit
    does not make the acknowledgement untrue: a Reset offers the removal
    again and leaves the marked data as it is, so the team deletes it.
  - Marking is the removal's store write: it follows the confirmation and
    lands within the write window (F1, Confirmations). Deleting for good the
    data an acknowledged removal marked changes nothing a reader can find,
    and needs no offer and no confirmation.
  - The limit counts from the `done` that acknowledged the marking. A `done`
    after a Reset, for data already marked, starts no new limit. A removal
    offered again marks the data a restored store holds unmarked, and that
    data's limit counts from that `done`.
  - Marked data is used again only to write that offer's target, under that
    offer's Resource. Marked data of an earlier revision counts as absent: a
    `done` reflects the target (D1′). On a rebind (none in the pilot, #205),
    data marked under the old Resource may serve as input for the new
    Resource's write when it is that offer's target revision and that offer's
    confirmation answered `write`. What is written lands under the new
    Resource, and the data under the old Resource stays marked, with its own
    limit.
- A store restored from a backup is followed by a Reset; an acknowledgement
  made untrue by a program error, by a Reset once the program is fixed (B3′,
  F8). A backup holds the store as it was when taken. A Document removed
  since then may be in it unmarked, and the Reset offers its removal again.
  Data the backup holds marked stays marked, and its limit counts from its
  marking `done`. A removed Document still found after its `done`, or marked
  data used again with no confirmed offer so that it can be found again, is an
  acknowledgement made untrue.
- A Redo offers no removal again (C6, F8). Marked data stays marked through
  it, and nothing finds a removed Document in a copy a Redo fills. Marked data
  the team copies into such a copy keeps its mark and its limit.
- One processing at a time with a result equal to one processing (A2): the
  platform gives a record one offer and one write window at a time; the
  result is the owner's.
- A Document's catalog fields and Source Metadata, read through §5.9, are
  shown only to a reader who may read the Document's content, are removed with
  it on a removal under the same three conditions, and stay out of workflow
  history, logs, metrics and traces (#443, ruled 2026-12-07; the three
  conditions, ruled 2026-12-08, #475).

**Silence.** An offer whose due time passes with no report ends and counts as a
failure in a row for the interval above (#406). Its row shows
`PROGRESS_STALLED` until the next "still working" or report taken on the
record (§7.2). A write window that
ends with no report ends the offer the same way; the record stays possibly held
and is offered again while it is owed and not stopped (a record stopped
before its window ends stays stopped, Reports). When the offer is the stopping
offer (Reports), its silent end stops the record at its due time (#507).
That stop holds from the due time for every reader (the rows, the summary, a
take, the gauges) before any call stores it. A `take` call stores it, a
removals-only one included, at most 1000 per call and none in the 300 s after
a restore (Declarations); so does any call on the record. A report on the record
that stores it settles its request; otherwise the scan does, within its run
period (§9). A projection that does not pull keeps
its records owed: the Documents it holds stay `deleting` (B2), and the platform
alerts when it has work owed and has made no `take` call, a removals-only one
included, for 15 minutes (F4, F6). A removals-only `take` keeps
`kp_handoff_seconds_since_pull` down, so an owner that takes only removals while
its writes wait raises neither this alert nor `silent` (§8);
`kp_handoff_oldest_owed_seconds` shows that wait, and the rule on it is #78's.
A kept offer whose due time
passes, or whose write window ends with no report, ends with no failure in a
row, no interval and nothing counted for the later revision (Kept offers,
Counting). Before a `write` answer, when a "still working" was taken on it
since its first keep, that due time is its keep end, which is not silence and
shows no `PROGRESS_STALLED`. A kept offer's write window that ends with no
report is silence and shows `PROGRESS_STALLED`, whatever "still working" the
offer sent before its `confirm` (Kept offers, above; #520).

**Declarations.** Four declarations exist, each applied only when its integer is
above the last one applied for it, so a repeated run applies nothing twice
([ADR-0016](../adr/0016-declared-adoption-and-rollback-by-withdrawal.md); F7,
F7a):

| Declaration | Who, and how | Effect |
|---|---|---|
| Reset of a projection | Its team: `POST /handoff/v1/resets` (`declare_reset`) | Every acknowledgement of that projection is void: every record is possibly held, owed and offered again, writes as `bulk` (a record already owed for a day-to-day change keeps `update`, and one owed for a redo keeps `redo`, so a Reset during a Redo skips nothing) and removals as `removal`; a store that already matches confirms and acknowledges again (F8) |
| Redo of a projection | Its team: `POST /handoff/v1/redos` (`declare_redo`) | Each record whose target is a revision gets a new `seq` from the walk and is offered as `redo`, unless an earlier raise brought it to the redo first (Offers); acknowledgements stay true and no removal is offered again (C6, F8) |
| Restore of the platform's database | Platform operations: `restore` in `KP_HANDOFF_DECLARATIONS` | A reset of every projection |
| Retirement of a projection | Platform operations: `retire` in `KP_HANDOFF_DECLARATIONS` | The projection's records are removed; the deletions they held back are judged at the next run (F4) |

The two team routes take `{"number"}`, an integer from 1 the team raises, and
answer `200` `{"applied", "records"}`: `applied` true with the number of
records it affects (for a Reset every record of the projection, for a Redo
those whose target is a revision), or false with `records` 0 for the number
last applied. A lower number is
`409` `DECLARATION_STALE` and changes nothing. A higher Redo declared while
the last one is still being raised replaces it: the records are raised again
from the first. *Decided here.*

- **Reset**, the term for the declaration F8 names by its effect: it mints a new
  generation for the projection in one transaction, so the whole projection
  counts as reset at once and no judgment sees it half done. Records are
  rewritten under the new generation as they are next touched. A token of an
  earlier generation gets `discard`, and its reports and "still working" are
  `ignored`. The Reset ends the current offers, except a write window in
  progress, so the records are offered again at once. A write let
  through before the reset keeps its window: the record is not offered until
  the window ends, and that write's report is `ignored` (#406's fourth
  condition). A Document already shown `deleted` stays `deleted` to its Source
  while its removal is offered and confirmed again (F5; ADR-0017 point 9). A
  store that holds a removed Document's data marked already matches the
  removal: the team confirms and acknowledges again, and the limit of the
  earlier `done` stands (The owner's obligations). Its
  uses: a store restored from a backup, and a program error that made an
  acknowledgement untrue, after the program is fixed (F8). After a restore from
  a backup the team closes the projection's query side, restores the store,
  declares the Reset, checks that `declarations.reset` in the summary shows its
  number, and reopens the query side when `reset_pending` (below) is 0; after a
  program error, closing it is the team's call (B3′, F8). Closing and reopening are the team's own acts. *Decided here*
  (ADR-0018, Open).
- **Redo** is recorded at once, and `declare` raises the `seq` of the records
  whose target is a revision (above), passing a record an earlier raise
  brought to the redo first (Offers); they are offered as bulk work behind
  removals and day-to-day changes (C5). It changes no `served` row and no
  readiness, because rows read revisions, not `seq` (C6, §5.5); a row that is
  not `served` follows the redo's offer as it follows any offer: its take time,
  its `details` and its outcome. Deploy the
  new program before declaring: an update the old program finishes after the
  declaration settles that record's earlier `seq` only, so the record is
  offered again and stays in `redo_pending`.
- **`GET /handoff/v1/summary`** (`get_summary`) changes nothing and answers
  `{"owed": {"removal", "update", "redo", "bulk"}, "raising", "reset_pending",
  "redo_pending", "redo_count", "stopped", "declarations": {"reset", "redo"},
  "registration"}`:
  `raising`, the Documents a recorded Knowledge Profile change or redo has
  not reached yet (a team that changes over to the copy a redo fills first
  checks that `declarations.redo` shows its number, since a rewind may have
  lost the redo, then waits for `raising`, `redo_pending` and `reset_pending` to
  be 0, since a reset voids every acknowledgement given before it, the redo's
  among them; not for `owed.redo`, which leaves out a redo folded into an `update` or a `bulk`
  (Offers, above); until a walk has passed them
  `raising` also counts Documents whose records
  will not change, such as those of a Source whose profile changed for another
  projection); `reset_pending`, the records that existed at the last reset and are not
  acknowledged since; `redo_pending`, the records the last redo reached and
  that are not acknowledged since, whatever kind they are offered as: a record
  is reached by the first raise that brings it to the projection's last redo
  while its target is a revision before and after the raise (the walk's, or an
  earlier raise of a new revision), and leaves the count once a `done` or
  `skipped` of that raise's `seq` or a later one is taken, or once its target
  becomes nothing. A record whose target was nothing when the redo's raise came
  to it (a projection dropped from the Knowledge Profile and added back,
  whenever the drop happened) is not counted: its next target is a new write,
  not the redo's. `owed.redo` keeps its meaning, the records offered as `redo`
  (#433);
  `redo_count`, what a redo declared now would affect (the count F6 asks for
  before a redo); `stopped`, the records the platform offers no more after
  `max_failed_reports` offers of one write ended without success (Reports,
  above; #479, #507),
  which no `owed` count counts and `reset_pending` and `redo_pending` still
  do; the last number applied of each declaration; and
  the projection's registered values, `max_failed_reports` as in force (8 when
  its registration leaves it out).
- **`KP_HANDOFF_DECLARATIONS`** is a value of the platform's deployment
  repository, changed by pull request: `{"restore": N, "retire": {"<projection>":
  N}}`. The CronJob `kp-admission declare` applies it every minute and prints
  one line for each entry it applies or refuses: `{"kind", "projection",
  "number", "applied", "records"}`, with `reason` when refused (`projection` is
  absent for the restore; `reason` is `DECLARATION_STALE`,
  `PROFILE_NAMES_PROJECTION` or `PROJECTION_UNKNOWN`). A run applies the
  restore first, then the retirements in the order of their names, and a
  refused entry does not stop the others. The `api`, `enforce` and `declare`
  refuse to start
  without the value; it is `{}` until something is declared. A number once
  declared stays in the value: a `restore` or a
  `retire` number below the one applied, an absent `restore` after one was
  applied included, applies nothing, and the run logs it and
  exits 1. A retirement of a
  projection that a Knowledge Profile still names is not applied: the run logs
  it and exits 1, since a profile naming it would keep requests waiting on it.
  So is a retirement of a name the platform does not know: one that made no
  call or declaration and for which no record was ever raised.
  A retired projection is not live again: it gets no record, and its calls are
  answered as for records that are gone (`take` offers nothing, a confirmation
  gets `discard`, a report and "still working" are `ignored`, a Reset or a
  Redo it declares affects no record, and its summary counts nothing). A Knowledge
  Profile that names it afterwards gets nothing for it, and each run logs that
  and exits 1 until the profile drops the name.
  *Decided here.* The team destroys the projection's store before the
  retirement; nothing checks that (F4).
- **The restore's integer** is recorded as applied in the platform's database,
  which a later rewind can take back to before it, so the CronJob may apply the
  same integer again. That is intended: a rewound database needs the reset
  again, and each application mints new generations, never a value a token
  handed out before the rewind can carry, so no such token is taken afterwards
  (#406's third condition: the generation comes from the declaration, not from
  a counter in the restored database). *Decided here* (ADR-0018, Open). From the
  database's restore until the CronJob has applied it, the restored database
  carries no sign of the loss. So while `restore` in
  `KP_HANDOFF_DECLARATIONS` is above the number the database has applied, the
  `api` answers `503` `UNAVAILABLE` on `/handoff/v1/` to a registered
  projection, and `enforce` judges
  nothing. An `api` pod reads the value when it starts, so the runbook raises
  the number before any `api` pod serves on the
  restored database (#78). For 300 s after the restore is applied (the longest
  write window a registration may state) `take` offers nothing, so a write
  window lost with the rewind has ended before a removal of the same Document
  can be offered; a `take` in that time still counts as a pull. After the restore each team compares
  `declarations` in its summary with its own last numbers and declares again a
  Redo the rewind lost. *Decided here.*

**What a Source sees, read from the records.** A projection serves a revision of
a Document when the record in the Document's current Resource holds it as
served (The record, above): it keeps serving it while it writes a newer one,
after a `skipped`, and across a reset, until a later `done` replaces or clears
it. A row reads the record's last acknowledgement and the error of its last
`failed`, whatever their generation, and the record's `details` and the time
and target of its last take (`taken_at`, §5.5). A reset voids acknowledgements for the
handoff and the deletion judgment, not what a Source is shown
([ruled 2026-12-06, G1](https://github.com/davidlinnnn/data-ingestion/issues/414#issuecomment-7458988377), which
extends F5 from `deleted` to a `process` request's rows and to readiness),
except a stopped `failed` row of a request not yet settled, which a reset makes
an ordinary `failed` row again (Reports, #479). The
rows of a deletion not yet judged are F5's own case: its records are possibly
held again, so its rows follow §5.5. §5.5 computes the rows, §7.1
readiness and §7.2 the judgments from that; §8 judges a deletion from possibly
held: a Document is `deleted` when none of its records, for any projection,
is possibly held. A projection that does not pull, a reset not yet
acknowledged, and an open write window each hold back only their own records
(B2, F5, F1). The one platform-wide stop is a declared restore of the
platform's database not yet applied (Declarations, above).

**Retention.** Records are kept, a removed Document's included, until the
projection's retirement (#406's seventh condition). A store restored to a backup
taken before a purge could hold a removed Document again, and a reset needs the
record to offer its removal. Purging needs a bound: the oldest backup each
projection may restore. That rule is #264's, after the pilot; v1 purges none.
*Decided here.*

**Readiness changes.** The platform stores each Document's readiness and the
moment it last changed, which is `since` (§5.6). The same recompute settles the
Document's requests that wait for projections (§5.5). It runs after the calls
that can change them: the end of a `process` request's canonical processing and
Source Deletion's judgment (each in its own transaction, §5.5, §8), a report
taken, a Knowledge Profile change (for the Source's Documents), finalization
(for its Documents), and a rebind (#205 calls it for the Documents it moves). Each Document is
recomputed in a transaction of its own, so a large fan-out holds no long
transaction. The recompute follows the call's own commit; a call that ends in an
error or no answer is sent again, and the resend finishes the recompute. The
readiness a query answers is computed when it answers; only `since` comes from
the stored moment. Built on 2026-12-07 (#414) for readiness: the reports call
recomputes the Documents of its `done` items, taken or ignored, so a resend
finishes it; `set-profile` recomputes the Source's Documents; a deletion sets
its Document's readiness in its own transaction. The scan (§9) corrects any
other within one run's period. Built on 2026-12-07 (#332) for settling: the
recompute settles the Document's requests that wait for projections, the
reports call also recomputes the Documents of its `skipped` items, and the
transaction that records the end of canonical processing settles too; built
2026-12-09 (#479), it also recomputes the Document of each `failed` item that
stops its record, and (#507) of each item whose record's silent stop the call
stores. Built on
2026-12-08 (#333): the transaction that records a Document's first current
Canonical Revision (§3) records `canonical_ready` and its `since`, the only
readiness it can then have, since no projection serves a Document before it has
one; a later acceptance changes neither. The
transaction that records a deletion settles nothing: it records `cancelled`
for the Document's `process` requests not final (§5.5) and the readiness
`deleting` with its `since`. The judgment's transaction records the delete
request `enforced` (shown `succeeded`) with its rows and the readiness
`deleted` with its `since` (#334, 2026-12-08). A Reset and a retirement change
no readiness and no `process` request's row (G1; a retirement is refused while
a Knowledge Profile names the projection), so no recompute follows them (ruled
2026-12-07, #332). The one exception is a stopped row (#479): a Reset restarts
its record, and the row of a request not yet settled becomes an ordinary
`failed` row again, its `retryable`, `message` and `occurred_at` those of any
`failed` row (§5.5); such a request waits for the projection's next
answer, and a settled request keeps its recorded rows; a delete request's rows, read from the records until the
judgment (§5.5), follow them.

**When the platform is down or a call is lost.** While the api is down a
projection gets no offer and no `write` answer: nothing is written wrongly, and
work is late (ADR-0018). A lost answer to `take` leaves offers that run out
their wait and are offered again. A lost `confirm` answer is asked again with
the same token. A lost report is sent again. A worker that crashes comes back
with no state and takes new offers; a costly result lost before its store write
is done once more (A2). "One at a time" holds for writes, not for computation:
when a wait runs out while the first worker still works, two workers may
compute the same Document, and only one is let write (#406's eighth condition).

Each handoff write is durable before its answer is sent: on MongoDB, written
with `w: majority` and `j: true` (#239). A failover that loses writes already
answered is a rewind of the platform's database and is declared as a restore.
*Decided here.* A Document, or a rebind, created after the backup point of a
restored database is unknown to it: its records are lost with it, and nothing
offers its removal, so a projection may keep a copy of it. This is a known
limit, not handled here; #406's model did not cover it (ADR-0018, Open), and
how a restore finds such copies is not decided: it goes to the restore drill
(#78). Sources submit again the requests lost with the restore (§9); a
Document sent again gets a new `document_uid`, so that does not remove the
copy held under the lost one.

**Logs and metrics.** Each call's log line carries `projection`, `operation`
and its counts, a `take`'s line also `removals_only` (#476), and per item `document_uid`, `resource_id`, `seq`, `action`,
`kind` and the answer or result, with `reason` where one applies, and
`stopped: true` on the item of the call that stopped its record: the report of
the stopping offer's `failed` (#479), or, for a silent stop, the `take` whose
line logs the record's item with result `expired`, or the call on the record
that stores it, whatever the call's items then do (#507); never a
token's content or an error's message. For a kept offer (Kept offers, above; #520): `kept: true` on the item of a `working`, `confirm` or
`report` whose token is that of the record's kept offer, where the item's
`seq` is the token's, below the record's (why did a token of an earlier `seq`
get `write` or `taken`?); and an item with result `keep_ended`, carrying the
record's `document_uid` and `resource_id` and the kept offer's `seq`, on the
line of the handoff call that first sees a kept offer ended at its keep end,
a `take` or a call that carries its token (which Document's round was cut at
the keep end, and when?). A declaration's log line carries its
`operation`, kind, integer, `applied` and `records`, and a refused one's a
`reason` code. Metrics: `kp_api_calls_total` by
operation and status (§7.3); `kp_handoff_offers_total` by `projection` and
`kind`; `kp_handoff_takes_total` by `projection` and `removals_only` (`true`,
`false`), each `take` call, an empty one included (#476); `kp_handoff_answers_total` by `projection` and `answer`;
`kp_handoff_reports_total` by `projection`, `outcome` and `result`;
`kp_handoff_stops_total` by `projection`, each record stopped, once, counted by
the call that stores the stop (#479, #507): the `failed` report of the stopping
offer, or, for a silent stop, the `take` or the call on the record that
stores it; a silent stop that a raise, a Redo or a Reset ends before such a
call is not counted, as with `kp_handoff_offers_expired_total`;
`kp_handoff_offers_expired_total` by `projection`, counted when a handoff call
first sees the expiry (an expiry that only a raise or a reset sees ends the
offer and is not counted; a removals-only `take` offers no write and stores only
the silent stops that are due, so while an owner takes only removals the count
lags for other writes, each expiry counted when
a full `take`, or a report on that record, reads it; a kept offer that ends
in silence counts here as any silent offer, one that ends at its keep end
does not); `kp_handoff_offers_keep_ended_total` by `projection`, each kept
offer that ended at its keep end, counted when a handoff call first sees it,
as an expiry is, and not when only a raise or a Reset sees it (is this
projection's `wait_s` shorter than its queue plus its longest round, so that
rounds are lost? It shows only the kept offers that sent "still working"
after the keep: one that sent none ends in silence and is counted by
`kp_handoff_offers_expired_total`; #520); and gauges by `projection`
that the `declare` CronJob computes every minute, writes to the database, and
the `api` exports, as the adoption gauges (§3), read with `max` across the api
pods: `kp_handoff_owed` (by `projection` and `kind`), `kp_handoff_oldest_owed_seconds`,
`kp_handoff_seconds_since_pull`, `kp_handoff_records_failing` (five failures or
more in a row, a stopped record left out), `kp_handoff_records_stopped` (the
summary's `stopped`, #479), `kp_handoff_offers_over_24h`, `kp_handoff_offers_kept`
(the records whose kept offer has not ended: how many Documents have a later
revision waiting behind an earlier round now? #520), `kp_handoff_raising`,
`kp_handoff_reset_pending` and `kp_handoff_redo_pending`, and
`kp_handoff_declaration_applied` by
`projection` and `kind` (`reset`, `redo`, `restore`, `retire`), the number
last applied. A run that finishes sets
`kp_admission_job_last_run_timestamp_seconds{job="declare"}` (§9), so a run that stops is
seen. A run gives its walks at most 50 s and the next run resumes them, so
walks that do not finish show in `kp_handoff_raising`, not in the timestamp;
the gauges are measured before the run's walks. *Decided here.* The alerts of
B6, F4 and F6 are rules on these gauges and on `kp_handoff_stops_total` (#78):
the fifth failure in a row on `kp_handoff_records_failing`, which leaves
stopped records out, so one record does not raise both, and which is the only
failure alert for a removal; the stop on `kp_handoff_stops_total`, its own
alert (#479). A write whose offers end in silence raises the fifth-failure
alert first when its `max_failed_reports` is above 5, and the stop alert when
its stop is stored (#507). A projection
that stops pulling, with nothing else owed, makes no `take` call: no F4 alert
(no work owed is counted for a stopped record) and no stop counted until it
pulls again, while `kp_handoff_records_stopped` shows the stop within a minute
and the scan settles the request; a rule on that gauge is #78's. The restore drill of §13
reads `kp_handoff_reset_pending` (F7a).

A kept offer (Kept offers, above; #520) in the measures that exist:
`kp_handoff_offers_over_24h` counts it as any open offer, by its take's time,
and a keep adds at most `wait_s` to an offer's life;
`kp_handoff_records_failing`, `kp_handoff_stops_total` and
`kp_handoff_records_stopped` are not moved by it, since its end without
success adds no failure in a row and stops no record; `kp_handoff_owed` and
`kp_handoff_oldest_owed_seconds` count its record as owed from the time the
record first became owed, so the later revision's wait shows there, bounded
by the keep end plus `write_window_s` and one round;
`kp_handoff_answers_total` and `kp_handoff_reports_total` get no new label: a
kept offer's `write` is a `write`. A rule on
`kp_handoff_offers_keep_ended_total` is #78's.

## 8. Source Deletion

Ruled on 2026-12-03 ([ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md))
and built: the `cancelled` its `process` requests show on 2026-12-07 (§5.5,
#332), and the states a Source sees of the deletion on 2026-12-08 (#334).

Rewritten on 2026-12-06 for [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
(#408) and built on 2026-12-07 (#414): the judgment reads the handoff
records of §7.4, and only a declared restore of the platform's database not
yet applied suspends it platform-wide (§7.4; that stop is #412's).

| The delete request | The Document | Meaning | Who | Target |
|---|---|---|---|---|
| `processing` | `deleting` | The deletion is recorded: the catalog fields are cleared, the content reads refuse (§5.9), and each record's `seq` is raised (§7.4). Agents may still find the content in a projection | #31, in the call | Same call |
| `succeeded` | `deleted` | The platform judged that no projection can still find the Document: no record of it, for any projection, is possibly held (§7.4). A projection may still keep its data marked in its online store, deleted for good within 30 days of its report (provisional; backups are not bound, §7.4 The owner's obligations) | Projection owners remove it when it is offered (§7.4); #31 judges from the handoff records | 10 minutes, *unmeasured* |

- The two columns move together: the judgment that ends the request is the one
  that makes the Document `deleted`, and `since` (§5.6) is its time. `deleted`
  is as true as the projections' reports: the platform does not search their
  stores.
- There is no serving-time block in v1
  ([ADR-0014](../adr/0014-removal-by-projection-cleanup.md)): content stops
  being served when the projections have removed it. The same holds for a
  withdrawal and a rebind.
- The deletion reaches each projection as a removal it is offered, removals
  first (§7.4). A projection's acknowledgement of the removal is its
  completion; no `delete_request_id` is sent to projections, and the delete
  request's rows (§5.5) are read from the handoff records.
- When the deletion is recorded, `title`, `source_url` and `metadata` are
  cleared; the record keeps only identifiers, times and request IDs.
- Every `process` request of the Document that does not yet show `succeeded`
  or `failed` shows `cancelled` from that moment (§5.5), whatever phase it was
  in (except one that fails after a deletion an earlier image recorded, §13).
- Items of earlier batches finalized after the deletion is recorded →
  `DOCUMENT_DELETED`.
- A result arriving later ends its request's stored state but forms no
  Canonical Acceptance (§3), so it never restores the document; publishing a
  deleted document is ignored.
- A new submission of the same `document_id` after the deletion is recorded
  creates a new `document_uid`, while the earlier generation may still be
  `deleting`. Both are in the list (§5.7); the Document routes show the new
  one (§5.6).
- The deleted generation is visible for 30 days after it is `deleted` (its
  delete request, and `GET /v1/documents?readiness=deleted`), then `404`. A
  deletion not yet judged complete stays visible. Custody and derived data are
  purged 30 days after the deletion was recorded (#57, #56, #267), whether or
  not it is judged complete by then.
- v1 offers no application-triggered immediate purge. For a security incident
  the application deletes the document and the security team requests an
  immediate purge through the #56 governance path. That purge covers only what
  the platform holds (#267). A projection may keep the Document's data marked
  in its online store for up to 30 days (provisional) after its removal's
  `done`, and its
  backups may hold the data for as long as the team keeps them, which the 30
  days do not bind (§7.4 The owner's obligations).
  How an incident reaches the projections' teams is #56's (ruled 2026-12-08,
  #475).

How the pilot does it (#98), with the stored names. Built; the input of the
judgment and the alert's reasons on 2026-12-07 (#414), what a Source sees on
2026-12-08 (#334): the stored `applied` is shown as `processing`, `enforced`
as `succeeded`; the CronJob `kp-admission enforce` and its metrics keep their
names. What a Source sees is derived when a response is built, from the stored
state and `terminal_at`, which every image records, so a deletion an earlier
image recorded or judged shows by the same rules (§13).

- **`applied`, in the call.** One transaction locks the live Document, records
  the delete request `applied`, sets `deleted_at` (the time a Custody Purge,
  #267, counts from) and `delete_request_id`, clears `title`, `source_url` and
  `metadata`, records the readiness `deleting`, records `cancelled` for each
  `process` request of the Document not shown final (§5.5), keeping a waiting
  request's rows as they stand, then raises each of the Document's handoff
  records (§7.4), and records on the delete request the names of its rows: the
  projections the Source requires, then any other whose record holds the
  Document (§5.5). It also ends each
  one no dispatcher has started with the stored state `failed`,
  `DOCUMENT_DELETED`; a Source sees it `cancelled`, with no error. A request
  already started runs on and forms no acceptance
  (§3). A request whose outbox row a dispatcher holds at that moment counts as
  started; when that start fails, the dispatcher ends it the same way when it is
  next due.
- **`enforced`, by a CronJob.** `kp-admission enforce` runs every minute. For
  each applied deletion it locks the Document, as the confirmation does
  (§7.4), and reads whether any record of the Document, for any projection, is
  possibly held. With none, the request becomes `enforced`, `terminal_at` is
  that time, its rows are recorded, all `removed`, and the Document's
  readiness becomes `deleted`, in that one transaction. A confirmation either committed its `write` answer before this
  read, or finds the Document deleted and answers `discard`.
- **What holds a judgment back** is a record possibly held, per Document: its projection has not yet confirmed and acknowledged
  the removal, has not pulled (B2), was reset and has not acknowledged the
  Document again (F5), or has a write window open (F1). A retired projection
  holds nothing back (F4). The one stop of the whole run: while a declared
  restore of the platform's database is not yet applied, this CronJob judges
  nothing (§7.4 Declarations).
- **Alerting.** `kp_admission_deletions_unenforced{reason}` counts the
  deletions applied more than 10 minutes ago and not yet `enforced`: `held` (a
  record is possibly held), `silent` (held by a projection that has made no
  `take` call, a removals-only one included, for 15 minutes) or `reset` (held by a reset not yet acknowledged). A
  deletion counts once, under the first that holds: `silent`, then `reset`,
  then `held`. Each held deletion past that time is logged with its reason and
  the projections that hold it. `DELETION_STALLED` (§5.5) is the same
  condition (recorded more than 10 minutes ago and not judged), computed when
  a response is built; the gauge is its count at the last `enforce` run and has
  no series while a declared restore suspends the judgment. The CronJob writes the value to the
  database, and the `api` exports it, as with the adoption gauges (§3). While the
  CronJob does not run, the value is stale; a rule on
  `kp_admission_job_last_run_timestamp_seconds{job="enforce"}` (§9) shows it.
  A declared restore not yet applied is not a reason: while it stops the
  judgment, each run sets that timestamp and leaves the gauge with no series,
  and the stop shows as the `503` on `/handoff/v1/` and in
  `kp_handoff_declaration_applied`.
- **Measured** on 2026-11-24 (`docs/validation/98`): `applied` within 35 ms of
  1000 calls. On 2026-12-07 (`docs/validation/414`), on the handoff with the
  reference projection's 1-second pause after an empty pull: from the delete
  call's return to "not found" in its query p50 0.50 s, max 0.75 s, and to
  `enforced` with `enforce` run back to back p50 0.50 s, max 0.75 s, of 20;
  a deployment adds the CronJob's interval. The samples are phase-locked to
  the pause, so the maximum is not a bound (about one pause more), and one
  event loop carried the api, the projection and the query. The judgment's run
  time over many deletions is not measured since it reads the records; #99's
  capacity runs measure it. Not cluster numbers: #99 measures them, and
  another projection's share is its owner's.
- **Rebind.** No move between Resources exists in the pilot, so there is no
  move-out to judge. The rule for it: complete when no record of the old
  Resource is possibly held (§7.4).

## 9. Dispatch and durability

- The request and its outbox row commit in one transaction before `201` or
  `202`.
- Dispatchers (at least two) claim outbox rows with `FOR UPDATE SKIP LOCKED`,
  apply global and per-Source in-flight budgets with fair rotation and
  priority, and start the workflow with workflow ID = `request_id` and
  `REJECT_DUPLICATE`; `WorkflowExecutionAlreadyStarted` counts as success.
  In the transaction that marks the row dispatched, the started run, or the run
  already under that workflow ID, becomes the request's current attempt (§7.3).
  During a Temporal outage rows wait and retry with backoff.
- The reconciler (every 5 minutes) checks dispatched requests without a terminal
  outcome: running → left alone; closed → outcome recorded (§3); missing →
  re-dispatched with the same ID, the reason recorded and the current attempt
  cleared.
- Metrics (#189; names provisional until #78's naming rules). Each dispatcher
  serves its own pod's `kp_admission_dispatches_total{outcome}` on its
  `--metrics-port`, with the library's `_created` series and none of the `api`'s
  gauges, one count per claimed row: `dispatched` (started, or already started),
  `start_failed` (each failed start; the row retries), `document_deleted`,
  `version_withdrawn`; alert rules `sum` their rates across pods. The `api`
  measures from the database every 15 seconds
  `kp_admission_requests_awaiting_dispatch` (not dispatched, rows that the
  in-flight budgets hold back or that wait out a failed start's backoff
  included), `kp_admission_requests_awaiting_dispatch_oldest_seconds` (how long
  the oldest of them has existed, so it keeps growing through a Temporal outage
  or while the budgets are full; a request the reconciler puts back shows its
  whole age, usually for one sample until it is dispatched, so alert rules on it
  hold for a minute or more; 0 when none) and `kp_admission_requests_in_flight`
  (what the global budget of 1000 counts; a Source at its own 500 waits while
  this is lower). Every `api` pod reports about the same value, each on its own
  15-second phase, so alert rules take `max`, not `sum`; a pod that cannot reach
  the database keeps its last values, and reads 0 until its first measurement.
  Each reconciler run records `kp_admission_reconciled_requests{outcome}`
  (`running`, `recorded`, `redispatched`, `withdrawn`, zeros included) and
  `kp_admission_reconcile_duration_seconds`, each `expire` run
  `kp_admission_expired_batches{outcome}` (`expired`, `cleaned`, `left`); the
  `api` exports them as it does the scan's gauges, with
  `kp_admission_job_last_run_timestamp_seconds{job}` for `reconcile` and
  `expire`. A run that raises records nothing; an `expire` run that leaves
  batches records them and exits 1.
- A request of a withdrawn version (§3) does not wait for a result that would be
  discarded. A dispatcher that claims a queued one ends it, `failed` with
  `VERSION_WITHDRAWN`, and takes it out of the outbox. The reconciler
  terminates a running workflow of one and records the same. Neither changes the
  Source Revision's outcome, so the scan reruns it at once.
- **The scan** (`kp-admission scan`, a CronJob every 5 minutes, #98) reruns,
  refreshes and redoes Documents under the version adopted for their main
  file's media type. It replaces the redrive command and the refresh opened at
  each adoption (#57, 2026-11-22: nobody runs commands in a PROD pod). It skips
  a Document that is deleted, has an active request, or has no adopted version
  or a withdrawn one. A request that waits for projections is not active
  (§5.5), so a slow projection does not hold the scan off a Document. Each run
  also settles the requests whose stored state is `succeeded` and that are not
  final (§5.5; ADR-0017; built on 2026-12-07, #332). Each run also records the readiness of
  every Document not deleted, a value of §7.1 (#333): the backstop of a
  recompute a call did not finish (§7.4 Readiness changes; #414).
  For the others the first rule that holds decides:

  | # | The Document | The scan opens |
  |---|---|---|
  | 1 | The latest Source Revision's Canonical Revision is current, and the adopted version made it | Nothing |
  | 2 | It is current, another version made it, that version is withdrawn or in the latest adoption's refresh scope, and the latest Source Revision may be reopened | A request for it: `initiator: platform`, `low` |
  | 3 | The latest Source Revision has no Canonical Revision and may be reopened | A request for it: `initiator: operator`, `normal`, whatever the scope |
  | 4 | As 3 but it may not be reopened; the current revision, of an earlier Source Revision whose main file has the same media type, is a withdrawn version's or in the scope; that Source Revision may be reopened | A request for that Source Revision: `initiator: platform`, `low` |
  | 5 | Otherwise | Nothing; the current revision, if any, is still served |

  Whether a Source Revision may be reopened follows from the last request of it
  under the latest adoption, whoever made it. No state is kept besides the
  requests:

  | That request | Reopened |
  |---|---|
  | None | Yes |
  | Failed, retryable | When the interval since it ended has passed: 10 minutes after the first retryable failure in a row, 20 after the second, 40 after the third, 1 hour after each later one, with no count that stops it |
  | Failed with `VERSION_WITHDRAWN` | Yes, at once |
  | Failed, not retryable; rejected (`cause` `source`); succeeded with no Canonical Revision | Not before the next adoption |

  - The version that made the current revision is the Document's
    `current_adopted_version`. A withdrawn version's revisions are redone
    whatever a later scope says, until no Document is served by one. A scope of
    `none` stops refreshes only.
  - A run opens rule 3 first, then the redos of withdrawn versions, then
    refreshes, while fewer than 500 of the scan's requests wait for a
    dispatcher. The dispatcher's in-flight budgets then pace them; within one
    priority it takes the Source with the fewest in flight, then the oldest. A
    redo and a refresh are both `low`, so no refresh opens while a redo of a
    withdrawn version is planned or has not ended (ADR-0016: redos go first).
    Refreshes already queued when a version is withdrawn are not held back.
  - Every run reads each live Document, about five queries each. Its time at
    PROD volume is *unmeasured* (#99, #239).
  - Each request carries the adoption it was opened under. A platform request's
    end leaves the Source Revision's outcome (§3); no scan request counts
    against a quota.
  - The gauges, written by the CronJob and exported by the `api`:
    `kp_admission_reruns_retrying{reason}` (latest Source Revisions with at
    least 5 retryable failures in a row, by the last failure's reason, so that
    `PLATFORM_ERROR` and `WORKFLOW_ENDED_WITHOUT_RESULT` show apart from a
    service outage), `kp_admission_reruns_stopped{reason}` (those waiting for the
    next adoption), `kp_admission_documents_on_withdrawn{version}`,
    `kp_admission_documents_without_current{source_id}` (created more than an
    hour ago, with no current Canonical Revision, and no active request whose
    last report's `due_at` is still ahead), `kp_admission_requests_overdue{adopted_version}`
    (dispatched more than an hour ago, not ended, and past the `due_at` of its
    last report when it has one, §7.3), `kp_admission_requests_settled_by_scan`
    (one number: every request the last run settled, in its settling pass or
    its readiness pass, each one a recompute did not settle, §5.5; #332), and
    `kp_admission_job_last_run_timestamp_seconds{job}`. Alert rules are #78's.
  - Every final state the platform records outside the scan (`succeeded`,
    `cancelled`, the `failed` of a success that formed no Canonical
    Revision, and the `failed` of a request settled with a stopped row, #479)
    is counted by
    `kp_admission_requests_final_total{state, point}` (#332) in the process
    that records it, and only the `api`'s series are scraped. In the `api`:
    `canonical_end` through report intake, `recompute` after the handoff
    reports call and after finalization, and `deletion`. The reconciler's
    `canonical_end` and `set-profile`'s `recompute` are counted in a pod that
    ends before any scrape. The scan counts none: its settling pass and its
    readiness pass are both its gauge's. Each final state is also the log line
    `request final` (`request_id`, `document_uid`, `state`, `point` one of
    `canonical_end`, `recompute`, `scan`, `deletion`, and `rows` counted by row
    state), and the scan's run line carries `settled`.
    A request whose reports stopped counts in them only after its `due_at`, for
    the ten Markdown shapes at the 5 MB `main` limit of
    [#402](../validation/402/README.md) 1.4 to 4.0 hours after its summary
    started (4,102 to 10,937 seconds of budget, 718 to 3,199 of overview share,
    300 of slack; rerun at #401's method), and 8.6 hours for the worst shape found there, which is not
    a bound (computed at the profile's `summary_s_per_request`, not measured);
    the stall judgment (§7.2)
    has no gauge of its own.
    Changed on 2026-12-06 (#389): both counted every request past the hour, so a
    large document running inside its own budget counted too.
  - A refresh scope that lists Documents (only those that used an affected
    component, from a run manifest) is not built: nothing produces such a list
    for a CronJob to read. `made_by` is the narrowest scope.
- Durability: the admission database is one PostgreSQL instance on a
  network-backed persistent volume, with its write-ahead log archived
  continuously to storage outside that volume (a pilot go-live condition).
  - The instance or its node fails: no `202` is lost. Admission answers `503`
    until the instance runs again; after a node failure that takes an operator
    action.
  - The volume is lost: the database is restored from the archive. Requests
    acknowledged within the archive interval (target: one minute) may be lost,
    and their Sources submit them again. Operations declare the restore (§7.4,
    Declarations) before the handoff routes open and Source Deletion's
    judgment runs again.
  - Restore time is *unmeasured* until the restore drill (§13).

  Replication inside the cluster is a later deployment change and needs no code
  change. DEV/POC may run without the archive and is marked as not meeting this.
- Pilot pause: triggered by backlog depth, while the queued `process` requests
  that Sources made (`initiator: source`) number at least the deployment's
  threshold (none by default), so the scan's backlog never pauses intake;
  rejects new declarations only.

## 10. Workflow start input

Defined here, implemented by #80, aligned with the #91 manifest v2:

```json
{
  "request_id": "req_01J…",
  "document_uid": "doc_7f3…",
  "source_revision_id": "srv_3",
  "files": [
    { "path": "policy.pdf", "role": "main", "custody_ref": "s3://kp-custody/documents/doc_7f3…/files/bat_01J…/0/9f2c…", "sha256": "9f2c…", "size": 18342, "media_type": "application/pdf" }
  ],
  "adopted_version": "paper-pdf@1",
  "adoption_sequence": 7,
  "initiator": "source",
  "priority": "normal",
  "trace_id": "4bf92f3577b34da6"
}
```

Each file's `media_type` is its declaration in the matching form of §6.1
rule 2.

Admission starts the workflow whose type is the family of `adopted_version`,
the part before `@` (`paper-pdf` for `paper-pdf@1`, `markdown` for
`markdown@1`; #343), on the task queue `{family}-{number}.orchestration` of that
version's Worker Deployment.

`custody_ref` is `s3://{bucket}/{key}`; the bucket is the processing worker's
object store bucket, so source files and processing results share it.
Admission records it once, at finalization (§6.2), for the object the upload
wrote. Carried-over files, retries, the scan's requests and the start input copy
it unchanged. Readers split it into bucket and key and derive nothing from the
key.

The key of a source file is
`documents/{document_uid}/files/{batch_id}/{index}/{sha256}`: the batch item
that uploaded it and its digest in lowercase hex. Only that item's upload (§5.2)
writes under its keys. A document's source files, and the items processing
registers for it, sit under `documents/{document_uid}/`. That prefix is not
everything kept for a document: processing writes each request's Processing
Result, failure report and attempt records under `requests/{request_id}/`, so a
purge of one document also covers the `requests/` prefixes of that document's
requests (#57 owns the purge rule). Removing the files
of one Source Revision alone first checks the document's other Source
Revisions for references to the same objects. The key carries no tenant: a deployment serves
one tenant. Should one serve several, each tenant gets its own bucket and no
key gains a prefix (#57 scope 6, 2026-11-22), so stored references stay valid.

Processing side effects must be safe to repeat (the reconciler may re-dispatch).

## 11. Limits and retention

| Item | Value |
|---|---|
| Items per declaration | 50 (provisional) |
| Intake quota per Source | Token bucket of 50 declared items, refilled at 50 per minute (provisional). A declaration takes one token per item when it commits, and returns those of the items §6.4 answers `unchanged` after a rejection or a failure that is not retryable, and after `NO_CANONICAL_REVISION` but not after `PROJECTION_RETRIES_EXHAUSTED` (§6.4); with too few it is `429` and `Retry-After` is when there will be enough |
| `document_id` | 1–256 characters, `[A-Za-z0-9-_.~:]`, case-sensitive |
| `metadata` | ≤ 50 top-level keys, each 1–64 of `[A-Za-z0-9_.-]`; a nested key is any string. A value is any JSON value (#455, the user's ruling of 2026-12-07); at most 8 levels of arrays and objects, the `metadata` object being level 1 (ruled 2026-12-07): `{"a": [[1]]}` is 3 levels, and an empty array or object is a level; every integer (a number written with no fraction and no exponent) within a signed 64-bit integer, −2⁶³ to 2⁶³−1 (ruled 2026-12-07); a number written with a fraction or an exponent is a decimal, held as a double and not bound by this range (`9223372036854775808.0` and `1e19` are accepted, `9223372036854775808` is rejected); every number finite (no `NaN`, `Infinity` or a number beyond a double such as `1e400`). ≤ 8 KB as stored: the UTF-8 JSON text with `", "` and `": "` between members and every number written out in full, as PostgreSQL's `jsonb` writes it (`1e308` counts 309 bytes); the count is never less than the stored text. An integer of more than 4300 digits fails the whole request with `400`: the request parser's own limit, before any item rule |
| `title` | ≤ 1024 characters (#450, the user's ruling of 2026-12-07) |
| `source_url` | ≤ 2048 characters, not checked to be a URL (#450, the user's ruling of 2026-12-07) |
| Files per item | 1,000, `main` and attachments together (provisional; ruled 2026-12-07, #451) |
| File list per item | 1,000,000 bytes (provisional; ruled 2026-12-07, #451), measured on the item's `files` written as a JSON array of the file objects, each with exactly its five fields in the order `path`, `role`, `sha256`, `size`, `media_type`, the strings as declared and `size` as a plain decimal integer, with the separators `, ` and `: `; every character outside ASCII written as a `\uXXXX` escape (two escapes for a character above U+FFFF), `"` and `\` as `\"` and `\\`, U+0008, U+0009, U+000A, U+000C and U+000D as `\b`, `\t`, `\n`, `\f` and `\r`, and every other character below U+0020, and U+007F, as `\u00XX`. The request's own whitespace and fields it does not define do not count |
| Open batches per Source | Set in I2 configuration, *unmeasured* |
| Maximum file size | 50 MiB, the PROD requirement ([#88](https://github.com/davidlinnnn/data-ingestion/issues/88#issuecomment-6633160435)); configurable per deployment |
| Upload | One `PUT` per file (§5.2), accepted until the batch is finalized or expires; a repeated `PUT` changes nothing |
| Open batch | Expires 24 hours after creation |
| Uploads not admitted | Removed within 2 hours after the batch is finalized or expires (*unmeasured*) |
| `Idempotency-Key` | 24 hours |
| Request | `404` 30 days after its `terminal_at` (§5.5); one that is not final, a request waiting for projections or an unfinished deletion included, never expires; one that ended before #332 counts from its stored `terminal_at`; a `delete` request counts from its judgment. Built for a `process` request (#332) and a `delete` request (#334) |
| Batch | `404` 30 days after it has ended; the batch's record and its items' records are removed after that, not before its upload cleanup (§6.2). A batch has ended at the later of its `finalized_at` (its `expires_at` for an expired batch, §5.1) and the moment the last request its `queued` items name became final: the `terminal_at` §5.5 shows (`final_at`, else the stored `terminal_at`, §3), which the request's own `404` counts from. While one of those requests is not final the batch has not ended, so it stays while one of its requests waits for a projection (§5.4). A `queued` item is one admitted at finalize (§6.2) or made `queued` by §6.4 at declaration or finalize, so an expired batch can hold one. An `unchanged` item does not hold its batch, even while the request it names is not final (§5.4, §6.4). A request keeps its `batch_id` after the removal (§3). Not built: #250 builds the `404` and the removal |
| Deleted document | `404` 30 days after its deletion is judged complete (§8); a deletion not judged never expires. Built on 2026-12-08 (#334) |
| Handoff values | Registered per projection (§7.4), provisional until #99: wait 1800 s, which is also a kept offer's keep end counted from its first keep (#520), removal wait 120 s, write window 60 s (at most 300); after a failure 30 s doubling to 1 hour, 5 minutes for a removal; stops offering a write's target after `max_failed_reports` (default 8, at most 50) offers ended without success, by a `failed` report or by silence (#479, #507); alerts at the stop (#479), at 5 failures in a row of a record not stopped, at 15 minutes without a pull while work is owed, and at one offer past 24 hours (F6, F4) |
| Calls of the handoff | 1 to 1000 offers, tokens or items per call (§7.4); a token at most 512 characters |
| Handoff records | Kept until the projection's retirement, a removed Document's included (§7.4); purging them is #264's, after the pilot |
| Deletion targets | Recorded in the call; judged complete within 10 minutes (*unmeasured*); custody purge 30 days after it is recorded (`purge_at`, §5.6). Since 2026-11-15 (ADR-0014) content stops being served when the projections have removed it, not when the deletion is recorded |

A character here is a Unicode code point: the platform counts `title` and
`source_url` in code points, not in bytes or UTF-16 units.

## 12. Error reasons

| Reason | Level | HTTP |
|---|---|---|
| `INVALID_ARGUMENT`, `TOO_MANY_ITEMS`, `SIZE_MISMATCH` | request | 400 |
| `UNAUTHENTICATED` | request | 401 |
| `PERMISSION_DENIED` | request | 403 |
| `NOT_FOUND` | request | 404 |
| `BATCH_EXPIRED`, `BATCH_FINALIZED` | request | 409 |
| `LENGTH_REQUIRED` | request | 411 |
| `ALL_ITEMS_REJECTED`, `IDEMPOTENCY_KEY_REUSED`, `DIGEST_MISMATCH`, `MEDIA_TYPE_MISMATCH` | request | 422 |
| `RATE_LIMITED` | request | 429 |
| `AUTHZ_UNAVAILABLE`, `ADMISSION_PAUSED`, `UNAVAILABLE` | request | 503 |
| `INVALID_ARGUMENT`, `TOO_MANY_FILES`, `FILE_LIST_TOO_LARGE`, `FILE_TOO_LARGE`, `UNSUPPORTED_FORMAT`, `SOURCE_VERSION_REQUIRED`, `BINDING_CONFLICT`, `RESOURCE_NOT_FOUND`, `RESOURCE_REQUIRED`, `STALE_SOURCE_VERSION`, `VERSION_CONFLICT` | item, declaration | — |
| `INVALID_ARGUMENT`, `DOCUMENT_DELETED`, `STALE_DECLARATION`, `RESOURCE_NOT_FOUND`, `FILES_MISSING`, `UNSUPPORTED_FORMAT`, `STALE_SOURCE_VERSION`, `VERSION_CONFLICT` | item, finalization | — |

`SIZE_MISMATCH`, `LENGTH_REQUIRED`, `DIGEST_MISMATCH`, `MEDIA_TYPE_MISMATCH` and
`BATCH_FINALIZED` are returned by the upload endpoint (§5.2).

An item's `INVALID_ARGUMENT` at declaration is §6.1 rule 1, which includes
invalid `metadata`, a `title` or `source_url` over its limit (§11) and a string
or key holding U+0000 or a lone surrogate (in a file's `path` or `media_type`, a
lone surrogate is a whole-request `400`, §5.1), or rule 6
(a `source_version` of the other kind than the latest Source Revision's, §6.3).
Its `metadata` names the field and the rule (§4), one of the codes below, in
§6.1's order (`{i}` is a file's position, `{key}` a top-level `metadata` key).
The set may grow; a client that meets a rule it does not know shows `message`,
which is for people and may be reworded (#460, 2026-12-08).

| `metadata.rule` | `metadata.field` | `message` |
|---|---|---|
| `DOCUMENT_ID_FORMAT` | `document_id` | `document_id is not 1 to 256 characters of [A-Za-z0-9-_.~:].` |
| `DOCUMENT_ID_REPEATED` | `document_id` | `document_id is declared by an earlier item of this request.` |
| `MAIN_FILE_COUNT` | `files` | `files does not have exactly one file whose role is main.` |
| `FILE_ROLE` | `files.{i}.role` | `files.{i}.role is neither main nor attachment.` |
| `FILE_PATH_REPEATED` | `files.{i}.path` | `files.{i}.path repeats the path of an earlier file.` |
| `FILE_PATH_FORM` | `files.{i}.path` | `files.{i}.path starts with /, or has an empty or .. segment.` |
| `FILE_SHA256_FORMAT` | `files.{i}.sha256` | `files.{i}.sha256 is not 64 hexadecimal characters.` |
| `RESOURCES_COUNT` | `resources` | `resources does not hold exactly one non-empty key.` |
| `SOURCE_VERSION_FORMAT` | `source_version` | `source_version is neither an integer of at most 18 digits nor an RFC 3339 date-time with an offset.` |
| `METADATA_DEPTH` | `metadata` | `metadata is deeper than 8 levels of arrays and objects.` |
| `METADATA_KEY_COUNT` | `metadata` | `metadata has more than 50 top-level keys.` |
| `METADATA_KEY_FORMAT` | `metadata` | `A top-level key of metadata is not 1 to 64 characters of [A-Za-z0-9_.-].` |
| `METADATA_SIZE` | `metadata` | `metadata is larger than 8192 bytes as stored.` |
| `METADATA_NUMBER_NOT_FINITE` | `metadata.{key}` | `metadata.{key} holds a number that is not finite.` |
| `METADATA_INTEGER_RANGE` | `metadata.{key}` | `metadata.{key} holds an integer outside the signed 64-bit range.` |
| `TITLE_LENGTH` | `title` | `title is longer than 1024 characters.` |
| `SOURCE_URL_LENGTH` | `source_url` | `source_url is longer than 2048 characters.` |
| `UNSTORABLE_CHARACTER` | `title`, `source_url`, `resources.0`, `uploaded_by`, `files.{i}.path`, `files.{i}.media_type` or `metadata.{key}` | `{field} holds U+0000 or a lone surrogate.` |
| `SOURCE_VERSION_KIND` (rule 6; §6.2 rule 4) | `source_version` | `source_version is not of the kind, integer or date-time, of the document's latest Source Revision.` |

The other reasons of an item carry `{reason, message}` only.

The content reads (§5.9) answer `REVISION_NOT_FOUND` and `ARTIFACT_NOT_FOUND`
(`404`), `DOCUMENT_DELETED` and `CONTENT_NOT_RETAINED` (`410`), and
`CONTENT_MISSING`, `STORAGE_UNAVAILABLE` and `UNAVAILABLE` (`503`). The read of
a Document's catalog fields and Source Metadata (§5.9) answers
`DOCUMENT_NOT_FOUND` (`404`, status `NOT_FOUND`), `DOCUMENT_DELETED` (`410`) and
`UNAVAILABLE` (`503`). The Source-facing reads (§5.9) answer the content reads'
reasons and `PERMISSION_DENIED` (`403`), `DOCUMENT_NOT_FOUND` and
`CANONICAL_NOT_READY` (`404`, status `NOT_FOUND`), and `AUTHZ_UNAVAILABLE`
(`503`).

`ATTEMPT_NOT_RECORDED` (`503`) is the status report intake's answer to a report
that arrives before the dispatcher has recorded its attempt (§7.3).

`WORKFLOW_ENDED_WITHOUT_RESULT` (domain `admission.knowledge-platform`,
retryable) is a failed request's `error` when the reconciler finds its workflow
ended without an error block, such as terminated or timed out (§9).

Two more `error` reasons of that domain end a `process` request without changing
its Source Revision's outcome (§3): `DOCUMENT_DELETED` (not retryable,
`cause` `source`) when the deletion ended it before it started (§8), and
`VERSION_WITHDRAWN` (retryable) when its version was withdrawn before it ended
(§9). Under ADR-0017 a Source sees the first as a `cancelled` request with no
error (§5.5).

Four reasons of that domain are the platform's own judgments of a request
(ADR-0017; §5.5, §7.2; the first two built on 2026-12-07, #332, the third on
2026-12-08, #334, the fourth on 2026-12-09, #479), all with `cause` `platform`
and not retryable: `NO_CANONICAL_REVISION` (canonical processing succeeded and
formed no Canonical Revision), `PROGRESS_STALLED` (canonical processing is past
its time limit, or a projection's offer ran out its wait, §7.2: on a `waiting`
row, or on a stopped `failed` row whose last offer ended in silence, §5.5,
#507),
`DELETION_STALLED` (a deletion is past its cleanup target) and
`PROJECTION_RETRIES_EXHAUSTED` (a required projection failed or stayed silent
until the platform stopped offering it the Document, §5.5).

The handoff calls (§7.4) refuse an item, inside a `200`, with `UNCONFIRMED` (a
`done` whose write was never confirmed) or `REMOVAL_NOT_SKIPPABLE`; a
declaration with a lower integer than the last applied is `409`
`DECLARATION_STALE`.

`RESOURCE_NOT_EMPTY` (`409`) belongs to the Resource API (#85).

## 13. Deployment and validation

- One image, three roles: `api` (2 fixed replicas), `dispatcher` (≥ 2 replicas),
  CronJobs (reconciler every 5 minutes, declarative adoption every minute with
  `concurrencyPolicy: Forbid`, deletion enforcement every minute and the scan
  every 5 minutes, both with `concurrencyPolicy: Forbid`, the handoff's
  `declare` every minute with `concurrencyPolicy: Forbid` (§7.4, #412), batch
  expiry and upload cleanup hourly).
- The `api` role is FastAPI on one uvicorn worker per replica, with no HPA and no
  worker-count setting: the company sizes a fixed pod count for the peak. This
  role's peak is the sum of its Sources' intake quotas (§11), estimated at a few
  requests per second for the PROD burst (#88; *unmeasured*). One replica is
  expected to carry it and the second is for availability. When a capacity run
  finds a replica near one full core at peak, add uvicorn workers before replicas,
  because every pod also carries a mesh sidecar. #78 revises these numbers from
  the capacity runs.
- Its own PostgreSQL database, deployed without an operator: one instance on a
  persistent volume, continuous write-ahead-log archiving and a scheduled base
  backup to object storage (§9). Custody belongs to #57; topology and
  configuration loading to #78. This is the pilot's database (user ruling,
  2026-11-17,
  [#78](https://github.com/davidlinnnn/data-ingestion/issues/78#issuecomment-6949497546)):
  before the PROD release admission moves to the company-managed MongoDB
  ([#239](https://github.com/davidlinnnn/data-ingestion/issues/239)), which
  rewrites §3, §9 and this item.
- The `api` that takes a report's `candidate` (§7.3) is deployed before a worker
  that sends one (#81). The report refuses unknown fields, so in the other
  order every last report is `400` and the reconciler ends each request with no
  candidate.
- Likewise the `api` that takes a report's `due_at` (§7.3, #389) is deployed
  before a worker that sends it: in the other order every report after a
  summary is planned is `400`, so a request shows stalled after
  `update_interval_s` and the reconciler ends it.
- **The switch to the handoff records (#414), in TEST only.** No projection
  other than the reference projection ever ran the protocol before ADR-0018, and it
  ran only in TEST, so the switch is made there once, in this order: stop the
  old reference projection and drop its store (its tables `build` and
  `reader`; the new projection refuses to start on them); deploy the platform;
  run `scan` once and let it finish, so each Document's readiness is read again
  from the records before any new `done` (a first `done` that lands before the
  scan leaves `since` at its old value); then start the new projection, with
  `KP_PROJECTION_RESET` set to the next Reset number (the summary's
  `declarations.reset` plus 1) when
  `SELECT count(*) FROM handoff_record WHERE projection = 'retrieval' AND (acknowledged_seq IS NOT NULL OR possibly_held)`
  is not 0, since a dropped store holds nothing the records may say it holds
  (§7.4 Declarations). The setting may stay set, since the same number is not
  applied again, except after the platform's database is rewound to before it
  was applied, when it is applied again. Last, the migration of the next item
  is applied. *Decided here.*
- **Removals-only `take` at the rollout of #476.** No migration: the option
  narrows the two queries `take` already makes. Deploy the `api` before any
  caller that sends `removals_only`: an `api` from before #476 refuses a body
  that carries it with `400` `INVALID_ARGUMENT` (its body model forbids unknown
  fields), never ignores it, and the SDK sends the field only when `true`, so a
  caller that never asks for removals alone works against either. While the two
  replicas roll, or after a rollback, a caller that asks gets that `400` from an
  older replica; the example owners try such a take once and read the failure
  as nothing taken, so their removals wait as they did before #476. A rollback
  needs no step. *Decided here.*
- **Upgrading a database.** Each migration it has not had is applied once, in the
  order the summary below gives, as a one-off Job (no command in a PROD
  pod), by a database role that owns the tables it changes; each takes a brief
  lock, named in its item, and running one again changes nothing. Each has its
  place relative to the new image on every `api` and `dispatcher` pod and every
  CronJob:
  1. `migrations/0001-remove-protocol-as-built.sql`, only for a database at the
     schema of the build before #415, **after** the new image: the new code
     runs on that schema and neither reads nor writes the objects the migration
     drops. Before it the `feed-retention` CronJob and the `writes-lost` Job are
     deleted, since their commands do not exist, and no pod of the earlier build
     remains. **After 0001 the earlier image cannot be deployed again**: it
     writes `change_feed` inside the acceptance and deletion transactions and
     `source.added` in `set-profile`, so every acceptance and deletion on it
     fails. A projection's `KP_PIPELINES` entry loses `stages`,
     `start_deadline_s` and `update_interval_s` only after the rollout, since
     the earlier `api` refuses to start without them.
  2. `migrations/0002-handoff-redo-seq.sql` (#433), **before** the new image,
     which writes the column it adds.
  3. `migrations/0003-request-a-source-sees.sql` (#332), **before** the new
     image, which reads and writes what it adds: on `request`, `final_state`,
     `final_at` and `projections`, and the indexes `request_unsettled` and
     `request_by_revision`; on `canonical_revision`, the index
     `canonical_revision_by_request`; on `handoff_record`, `last_end_at`,
     `acknowledged_at` and `acknowledged_error`, into which it copies a skip's
     error from `last_error` where that error is the skip's for certain; on
     `handoff_projection`, `ended_generations`. Measured on 200,000 requests,
     156,334 Canonical Revisions and 100,000 records (PostgreSQL 17), each
     statement holds its lock: `ALTER TABLE request` ACCESS EXCLUSIVE for
     14 ms (its CHECK reads the table); the two indexes on `request` SHARE
     (writes wait) for 14 and 92 ms; the index on `canonical_revision` SHARE
     for 77 ms; the `ALTER TABLE`s of `handoff_projection` and
     `handoff_record`, catalog only, under 1 ms each; the copy row locks for
     44 ms (5,000 records). Sent as one string the file is one transaction
     that holds every lock to its end, 257 ms there, and the times grow with
     the tables. Each `ALTER TABLE` first waits for
     the open transactions on its table while every later statement on it
     waits behind, so the Job sets a `lock_timeout` and is retried when it
     runs out. After 0003 an open connection of any earlier image can fail at
     most one call, a `500` its caller repeats, as after 0002 (below): every
     earlier image reads `handoff_projection` with `SELECT *`, and one from
     before #433 reads `handoff_record` that way too; the new image is rolled
     out straight after 0003. After 0003 the image can be rolled back to that
     of #433 or to one before #433 (not after 0001): each one's tests of the
     handoff, the requests, batches, status, deletion, the scan and the
     examples pass on an empty database built from this image's schema, which
     equals the schema after 0003 (`test_migrations`): c98ef6e5, #433, 406
     passed, 2 skipped; e47ed298, before #433, 349 passed; none failed. They
     do not cover rows this image wrote. Under the earlier image, what this
     image recorded only in the new columns, such as a request's final state
     or a skip's own error, is not shown. After a rollback and a roll-forward,
     a request waiting for projections at the rollback shows `succeeded`
     under the earlier image and `processing` again after the roll-forward,
     until it settles; a request that ended under the earlier image shows
     like one that ended before #332; and a request whose Document the
     earlier image deleted is recorded `cancelled`, as of the deletion, by the
     first settle after the roll-forward (the next recompute or scan run), not
     by the deletion itself. The same holds for a Document deleted before
     this image ran: its request still active then is recorded `cancelled`
     when its canonical processing succeeds, except one that fails after the
     deletion, which shows `failed` with its stored error (a queued one the
     deletion ended shows `failed` with `DOCUMENT_DELETED`, as before #332).
     A request recorded `cancelled` so shows no rows: those of the deletion's
     moment cannot be read back, since a removal acknowledged after it clears
     what was served.
  4. `migrations/0004-document-by-id.sql` (#333), **before or after** the new
     image: the index `document_by_id` on `document` (`tenant_id`,
     `source_id`, `document_id`, `document_uid`), deleted generations
     included, which the Document's record and status (§5.6) and the list's
     pages (§5.7) read by. The image does not need it: without it each of
     those reads scans `document` and the list sorts it, so they slow as the
     table grows; with it each is an index scan in order (105,000 Documents,
     5,000 deleted generations, two Sources: one Document 8.2 ms to 0.17 ms, a
     first page of 1,001 28.9 ms to 6.7 ms, a middle page 19.6 ms to 5.7 ms).
     An earlier image reads nothing differently on it. `CREATE INDEX` holds
     SHARE on `document` for the build (reads go on; a declaration, a
     finalization, an acceptance, a deletion and a readiness recompute wait):
     40 ms at 50,000 Documents (13 MB), 79 ms at 105,000, 420 ms at 505,000
     (85 MB), PostgreSQL 17, growing with the table. It first waits for the
     open transactions that write `document`, and every later writer waits
     behind it. A writer that has locked its Document row (`FOR UPDATE` takes
     ROW SHARE, which SHARE does not block) then waits at its write holding
     that row lock, and other writers of that row wait on it, so the Job sets
     a `lock_timeout` well under a second (below `deadlock_timeout`, 1 s by
     default) and is retried. It is not
     built `CONCURRENTLY`: a concurrent build that fails leaves an invalid
     index that `IF NOT EXISTS` would then keep. After 0004 the image can be
     rolled back to the earlier image: its tests of the handoff, the
     requests, batches, status, deletion, the scan and the examples pass on
     an empty database built from this image's schema, which equals the
     schema after 0004 (`test_migrations`); measured against `dev` at
     4a31d7da (#458) on 2026-12-08: 976 passed, 15 skipped (its `test_migrations`, which
     compares with its own schema, left out); none failed. Rows this image
     wrote are covered by the measurement below.
  5. `migrations/0005-handoff-offered-revision.sql` (#469), **before** the new
     image, which writes what it adds: on `handoff_record`,
     `offered_canonical_revision_id`, the target of the record's last take, by
     which a request's row shows `taken_at` (§5.5). Its `ALTER TABLE` is
     catalog only and holds ACCESS EXCLUSIVE on `handoff_record` for 0.5 ms
     (median of five runs, 0.49 to 4.66 ms) on 100,000 records (39 MB),
     PostgreSQL 17. It first waits for the open transactions on the table
     while every later statement on it waits behind, so the Job sets a
     `lock_timeout` well under a second (below `deadlock_timeout`, 1 s by
     default) and is retried. No row is copied: a record last taken before it
     shows no time until a pod of this image next takes it. The earlier
     image runs on it with no failed call, since it names every column it reads
     of `handoff_record`, and it can be rolled back to: its tests of the handoff,
     the requests, batches, status, deletion, the scan and the examples pass on
     an empty database built from this image's schema, which equals the schema
     after 0005 (`test_migrations`); measured against `dev` at 6e23ba03 (#460)
     on 2026-12-08: 1,186 passed, 15 skipped (its `test_migrations`, which
     compares with its own schema, left out); none failed. Rows this image
     wrote are covered by the measurement below.
  6. `migrations/0006-handoff-failed-reports.sql` (#479), **before** the new
     image, which writes what it adds: on `handoff_record`, `failed_reports`
     (`NOT NULL DEFAULT 0`), `failed_generation`, `failed_seq` and
     `stopped_at`, the count of a write's `failed` reports (its offers
     from #507 on) and its stop
     (§7.4 Reports). Each `ADD COLUMN` has a constant default or none, so
     PostgreSQL stores the default in the catalog and copies no row: the
     `ALTER TABLE` holds ACCESS EXCLUSIVE on `handoff_record` for 0.8 ms
     (median of five runs, 0.69 to 0.83 ms) on 100,000 records (42 MB),
     PostgreSQL 17.10. The Job sets a `lock_timeout` well under a second and is
     retried, as for 0005. The earlier image names
     every column it reads and writes of `handoff_record`, so it runs on the
     schema after 0006 and can be rolled back to: its tests of the handoff,
     the requests, batches, status, deletion, the scan, the SDK and the
     examples pass on an empty database built from this image's schema, which
     equals the schema after 0006 (`test_migrations`); measured against `dev`
     at 9bd94dcd (#476) on 2026-12-09: 630 passed, 2 skipped, none failed
     (`docs/validation/479`). Rows this image wrote are covered by the
     measurement below.
  7. `migrations/0007-handoff-stopping-offer.sql` (#507), **before** the new
     image, which writes what it adds: on `handoff_record`, `stopping_offer`,
     the number of the stopping offer (§7.4 Reports), with no
     default. Like 0006 it changes only the catalog: the `ALTER TABLE` holds
     ACCESS EXCLUSIVE on `handoff_record` for 0.45 ms (median of five runs, 0.38
     to 0.50 ms) on 100,000 records (38 MB), PostgreSQL 17.10
     (`docs/validation/507/lock.txt`), and the Job sets
     a `lock_timeout` well under a second and is retried. The earlier image
     names every column it reads and writes of `handoff_record`, so it runs on
     the schema after 0007 and can be rolled back to: its tests of the
     handoff, the requests, batches, status, deletion, the scan, the SDK and
     the examples pass on an empty database built from this image's schema,
     which equals the schema after 0007 (`test_migrations`); measured against
     `dev` before #507 on 2026-12-09: 662 passed, 2 skipped, none failed
     (`docs/validation/507`). Rows this image wrote are covered by the
     measurement below.
  8. `migrations/0008-handoff-kept-offer.sql` (#520), **before** the new
     image, which writes what it adds: on `handoff_record`, `kept_offer`,
     `kept_seq` and `kept_at`, with no default, and `kept_working` (`NOT NULL
     DEFAULT false`): the number and the `seq` of the record's kept offer, the
     time of its first keep, and whether a "still working" was taken on it
     since (§7.4 Kept offers). Like 0006 it changes only the catalog: the
     `ALTER TABLE` holds ACCESS EXCLUSIVE on `handoff_record` for 0.63 ms
     (median of five runs, 0.61 to 0.99 ms) on 100,000 records (38 MB),
     PostgreSQL 17.10 (`docs/validation/520/lock.txt`), and the Job sets a
     `lock_timeout` well under a second and is retried. The earlier image
     names every column it reads and writes of `handoff_record`, so it runs on
     the schema after 0008 and can be rolled back to: its tests of the
     handoff, the requests, batches, status, deletion, the scan, the SDK and
     the examples pass on an empty database built from this image's schema,
     which equals the schema after 0008 (`test_migrations`); measured against
     `dev` before #520 on 2026-12-10: 708 passed, 2 skipped, none failed
     (`docs/validation/520`). Rows this image wrote are covered by the
     measurement below.

  **Readiness at the rollout of #333.** No data migration comes with it. The
  readiness a query answers is computed when it answers (§7.4 Readiness
  changes), so this image shows the values of §7.1 at once, on its routes,
  for every Document; only the stored value and its `since` wait. The first
  recompute of a Document, or the first scan run after the rollout (§9),
  records the new value with its own time as `since`: a Document with a
  Canonical Revision that no required projection serves becomes
  `canonical_ready`, one that some serve `partially_ready`, each with that
  moment as `since`, not the moment it took that state. Until then a route
  shows the new readiness with the `since` of the earlier stored value; that
  `since` then changes once, with no change of readiness. The first pass
  rewrites only the Documents with a Canonical Revision stored `not_ready`,
  each in a transaction of its own, at about 2.2 ms each: a forced worst case
  on 50,000 Documents (PostgreSQL 17), every stored value made to differ
  first, took 106 s for this image's pass (48,500 rewritten) and 111 s for
  the earlier image's (all 50,000). A pass longer than the scan's period only
  skips the next run (`concurrencyPolicy: Forbid`). After a rollback the
  reverse holds: the earlier image's first recompute or scan records
  `not_ready` for those Documents, again with its own time. While both
  images run, the scan is one CronJob on one image, and the other image's
  recomputes write their own values: after a projection's report, a
  `set-profile`, and a finalization, where the earlier image records
  `not_ready`. So the stored
  value and `since` of such a Document can alternate between the scan's and
  those recomputes' until one image is left; what each image answers is its
  own computation either way.

  What a Source sees while both run, or after a rollback, depends on the pod
  that answers. An earlier pod answers `GET /v1/documents/{document_id}` with
  the record and the status together, as before (`attention[]`, `deleted_at`,
  `latest.source_revision_id`, `serving` with only the projections that
  serve, each with its `source_revision_id`), and `not_ready` where this
  image says `canonical_ready` or
  `partially_ready`; it answers `GET /v1/documents/{document_id}/status`
  `404`; its list refuses a readiness value of #333 or a comma list with
  `400`, and ignores `needs_source_action`, returning every entry. No route
  of either image answers `500` on the other's data (measured both ways,
  #333). A Source reads the new routes once the rollout is done.

  **Deletion at the rollout of #334.** No migration and no schema change come
  with it, and the image can be rolled back to the earlier one with no step.
  What a Source sees of a deletion is computed when a response is built, from
  the stored state and `terminal_at`, which every image records (§8): a
  deletion the earlier image recorded and did not judge shows `processing` and
  `deleting`, with rows read from the handoff records alone, since that image
  recorded no names (a required projection that never held the Document has
  no row); one it judged shows `succeeded` and `deleted`, `since` its
  `terminal_at`, with no rows. Two kinds of deletion change visibility at the
  rollout, since the earlier image counts a generation's 30 days from the
  deletion and this one from the judgment. A deletion recorded more than 30
  days ago and never judged is `404` on the earlier image, on the Document's
  routes, in the list and on its delete request; on this image it reappears,
  `deleting`, its request `processing` with `DELETION_STALLED`. Such a
  deletion is already in `kp_admission_deletions_unenforced{reason}`, counted
  at every run of `enforce` on either image since 10 minutes after the
  deletion and logged with the projections that hold it, so the gauge shows
  each one before the rollout:
  `SELECT count(*) FROM document d JOIN request r ON r.request_id = d.delete_request_id WHERE r.state = 'applied' AND d.deleted_at < now() - interval '30 days'`
  counts them. And a deletion recorded more than 30 days ago and judged less
  than 30 days ago is `404` on the earlier image and visible on this one until
  30 days after the judgment:
  `SELECT count(*) FROM document d JOIN request r ON r.request_id = d.delete_request_id WHERE r.state = 'enforced' AND d.deleted_at < now() - interval '30 days' AND r.terminal_at > now() - interval '30 days'`
  counts them. The stored readiness differs and is not read for a deleted
  generation (the scan's backstop reads only live Documents): this image
  records `deleting` at the deletion and `deleted` at the judgment, the earlier
  image `deleted` at the deletion. While both run, the recompute after a
  removal report rewrites the other image's stored readiness of a deleted
  Document (an earlier pod stores `deleted` at once, this image `deleting`
  until the judgment). No route of this image reads the stored value for a
  deleted generation; an earlier pod shows its `readiness_since` as `since`,
  so there a deleted Document's `since` can move to the time of either image's
  recompute after a removal report, or of this image's judgment.

  While both run, an earlier pod answers as before: `deleted` from the
  deletion, the delete request `applied` then `enforced` with no rows,
  `deletion` `null`, `DELETE` answering `applied`, and the 30 days counted from
  the deletion. Each image's `enforce` judges the other's deletions by the
  same rule. One the earlier image's `enforce` judges keeps the names this
  image recorded and its stored readiness `deleting`; this image shows it
  `succeeded` and `deleted`, each recorded name a `removed` row. Measured both
  ways on 2026-12-08, each image writing three deletions (held; its removal
  acknowledged and not judged; judged) and the other reading them: every route
  answered `200` or `202`, none `500`; the other image's scan and a profile
  drop (`set-profile` as its command runs it, then a `declare` run) changed
  none of the stored `state`, `final_state`, `final_at`, `projections`,
  `terminal_at`, readiness or `since`; its `enforce` judged the acknowledged
  deletion and held the other; and this image, reading again the deletion the
  earlier `enforce` judged, showed it `succeeded` and `deleted`, `since` that
  judgment's `terminal_at`, its recorded name a `removed` row. The page reads
  join the delete request by its key: on 105,000 Documents (5,000 deleted
  generations of one Source, each with its delete request, a quarter not
  judged and 1,000 judged more than 30 days ago; PostgreSQL 17, with 0004),
  the median of five runs, before and after, was 0.07–0.09 ms and 0.08–0.09 ms
  for one Document (0.08–0.10 ms after with parallel workers off), 5.3 ms and
  6.3 ms for a first page of 1,001, 5.0 ms and
  6.5 ms for a middle page. Each stays an index scan in order with one
  primary-key lookup more per row, except that the planner runs the middle
  page after it in parallel (Gather Merge over a parallel index scan); with
  parallel workers off it is 5.0 ms and 5.2 ms. The status of a `deleting`
  generation reads its records once more (0.07 ms warm, 0.27 ms cold, one run
  each).

  **An item's field and rule at the rollout of #460.** No migration and no
  schema change come with it, and the image can be rolled back with no step. A
  refused item's `error` is stored whole in its batch's record and read back as
  stored: an item refused before the rollout reads back the earlier body
  (`message` "The item is malformed.", no `metadata`), and while both images
  run, either answers what was stored, whichever image stored it. A
  declaration replayed under its `Idempotency-Key` returns the body stored
  then.

  **A row's take time at the rollout of #469.** 0005 comes first (5. above).
  What a Source sees while both images run depends on the pod that answers.
  An earlier pod shows a live row without `taken_at`, and returns a row this
  image recorded final as stored, with it; this image shows `taken_at: null`
  on a row an earlier image recorded final. An earlier pod's `take` records the
  time but not its target, so this image judges that take by the target of the
  record's previous take: a row shows `null` although the Document was taken
  (or, if the target moved back between the two takes, the time of a take of
  another revision) until a pod of this image takes the record again; a row
  that becomes `served` shows `null` in any case. Neither image answers `500` on the
  other's rows: measured on 2026-12-08 with each image taking, settling and
  reading in turn on one database (an earlier take read by this image as
  `null`, a request this image settled read by an earlier pod with
  `taken_at`, one an earlier pod settled read here with `taken_at: null`;
  every request, status and list call `200`).

  **A projection's stop at the rollout of #479.** 0006 comes first (6.
  above), then every role's image, and only then, where a team wants a value
  other than 8, `max_failed_reports` in `KP_PIPELINES`: an earlier `api`
  refuses to start on a registration that names it. A rollback takes the value
  out first, then the image; 0006 stays. While both images run, or after a
  rollback, an earlier pod differs on what this image stopped, and neither
  answers `500` (measured on 2026-12-09 with `docs/validation/479/coexist.py`:
  each image reading and taking in turn on one database after 0006):
  - It shows a request this image settled `failed` with a stopped row as
    `failed` with `NO_CANONICAL_REVISION`, its rows as recorded: it tells the
    two failures after a canonical success apart by nothing but the stored
    state. No order avoids this; it lasts while an earlier pod answers.
  - It does not settle a request with a stopped row (a `failed` row is not
    final to it); a recompute or scan of this image settles it.
  - Its `take` offers stopped records, since its query has no stop filter. A
    `failed` it takes adds to the retry interval only; this image's next
    `failed` is counted and leaves the record stopped; a `done` acknowledges
    it and ends the stop.
  - Its summary has no `stopped`, and counts stopped records as owed; the SDK
    reads a missing `stopped` as 0.

  The count starts from the first `failed` a pod of this image takes, so a
  projection that reports each offer once reaches the default limit no sooner
  than 3,810 s (63.5 minutes: the retry intervals after the first seven) after
  that report, longer than a rolling update of the `api`. The `declare` CronJob
  and the `api` can change image in either order: an earlier `api` exports
  only the gauges it knows (`kp_handoff_records_stopped` is not one).

  **Silence toward the stop at the rollout of #507.** 0007 comes first (7.
  above), then every role's image; a rollback takes the image back and 0007
  stays. No record stops at the upgrade: the count it finds holds only the
  `failed` reports the image of #479 took, and from it every take of this
  image counts one offer. So a write whose offers all end in silence
  stops no sooner than 8 × `wait_s` + 3,810 s after this image's first take
  of it at the default limit (5 h 3.5 min with `wait_s` 1800), or 8 ×
  `write_window_s` + 3,810 s when each offer is confirmed and its window ends
  in silence (71.5 min with 60 s), less as `failed` reports were counted
  before. While both images run, or after a rollback, neither answers `500`
  (measured on 2026-12-09 with `docs/validation/507/coexist.py`: each image
  reading and taking in turn on one database after 0007, and the earlier
  image's schema as a negative control, which answers `500`). An earlier pod
  of #479's image differs in these ways, accepted:
  - A stop this image stored it honours: it reads the same columns, offers
    the record no more, and shows the same row and request.
  - A silent stop no call has stored yet it does not see: its read shows the
    row `waiting` with `PROGRESS_STALLED`, and its call on the record ends the
    offer as an expiry without the stop. This image then reads the record as
    not stopped, so a row not yet settled turns `waiting` again; a request
    the scan already settled stays `failed`. This image's next take marks the
    record's next offer again, since its count is already at the limit.
  - A `failed` it takes on an offer this image made counts that offer a
    second time (once at this image's take, once at its report), so such a
    record can stop one offer early; a `failed` on its own offer counts
    once, at the report.
  - Its summary counts a silent stop not stored yet as owed.

  **Kept offers at the rollout of #520.** 0008 comes first (8. above), then
  every role's image; a rollback takes the image back and 0008 stays. The
  calls and their fields do not change, so no owner changes its code or its
  SDK for the rollout; what changes is an answer: from this image on, the
  token of an offer that a later Source Revision kept gets `write` where it
  got `discard`. An offer open at the upgrade is kept like any other, by the
  first Canonical Acceptance of a later Source Revision that a pod of this
  image records. While both images run, or after a rollback, neither answers
  `500` (measured on 2026-12-10 with `docs/validation/520/coexist.py`: each
  image acting in turn on the kept offers the other left, on one database
  after 0008, and the earlier image's schema as a negative control, which
  answers `500`). A pod of the earlier image knows no kept offer. It differs
  in these ways, accepted:
  - A Canonical Acceptance it records ends the record's offer, a kept one
    included, as before #520.
  - To a kept offer's token its `confirm` answers `discard`, since the
    token's `seq` is not the record's, and no write of an earlier revision is
    let through by it. The round is lost, as before #520, but the offer
    stays open, which it did not before: the later revision waits until the
    offer's due time, up to `wait_s`, and the offer then runs out as the
    bullets below say.
  - A "still working" it takes on a kept offer moves the due time by `wait_s`
    with no keep end, and stores the stage, which the rows of both requests
    then show. So "still working" calls that keep reaching earlier pods hold
    the later revision back past the bound of §7.4 for as long as they do.
    This image puts the keep end back at the next "still working" it takes
    on that offer; if none reaches it, the offer ends under this image as
    silence, not at a keep end.
  - A kept offer's `failed` it takes counts as a failure in a row of the later
    revision, with its retry interval, and shows on the later request's row
    until that revision's own offer reports.
  - A kept offer's `done` it takes, for a write this image let through,
    acknowledges and serves the earlier revision, and leaves the offer open.
    The offer then ends at its token's next `confirm` under this image
    (`done`), or when its write window runs out, at most one `write_window_s`
    later: the later request's row then shows `PROGRESS_STALLED` until its
    own offer reports, though the write was reported.
  - A kept offer that runs out is, to it, a silent offer of the later
    revision, also at the keep end and at a write window's end: one failure
    in a row of the later revision, its retry interval, and
    `PROGRESS_STALLED` on the rows of both requests.
  - It ends a kept offer without clearing the record's kept marks. The marks
    name the offer they are of by its number, and a record's offer numbers
    are never reused, so after a roll forward this
    image reads the record's next offer, another number, as an ordinary one
    (the same script; its control, which reads an offer as kept whenever the
    marks have a value, takes such an offer for a kept one).
  The kept offers a pod of the earlier image leaves open go on as kept under
  this image. `kp_handoff_offers_kept` is written once `declare` runs this
  image, and `kp_handoff_offers_keep_ended_total` counts on this image's
  pods only.

  So a database at the build of #433 or later takes 0003, then the image; one
  from the build of #415 to before #433 takes 0002, 0003, then the image; one
  before #415 takes 0002, 0003, the image, then 0001. Any of them takes 0004
  before or after the image, and 0005, 0006, 0007 and 0008 before it. The image before #433 writes
  only the columns it names, so it runs on the schema after 0002, and the image
  can be rolled back to it after 0002 (not after 0001). It reads
  `handoff_record` with `SELECT *`, though, and psycopg prepares a statement
  after its fifth run: between 0002 and the new image each open connection of
  the earlier image fails at most one call ("cached plan must not change
  result type"), since the read runs in a transaction whose failure rolls it
  back and clears the connection's prepared statements. The call answers
  `500`, which the SDK's transport repeats, and a failed `declare` run is
  resumed by the next; the new image is rolled out straight after 0002. The
  image of #433 names the columns it reads of `handoff_record` but not of
  `handoff_projection` (3. above); the current image names both, so a later
  migration that adds a column to either does not do this to it.

  A redo is under way from its declaration until its team has changed over.
  The image before #433 neither sets nor clears the new column, and a redo
  declared on it is never counted, so a team with a redo under way at the
  upgrade, at a rollback, or while both images ran declares a new redo once
  the `api` runs this build: after the upgrade's rollout, and after a rollback
  only when the `api` is on this build again. The platform team announces each
  upgrade and rollback of the `api`; against the earlier image the SDK's
  `get_summary` raises `RuntimeError`, since the answer has no `redo_pending`.
  The team then waits on `raising`, `redo_pending` and `reset_pending` (§7.4
  Declarations). The `api` is upgraded before owners move to an SDK that reads
  `redo_pending`. *Decided here* (0001: #415; 0002: #433; 0003: #332; 0004
  and the rollout of the readiness values: #333; the rollout of the deletion's
  states: #334; the rollout of an item's field and rule: #460; 0005 and the
  rollout of a row's take time: #469; 0006 and the rollout of a projection's
  stop: #479; 0007 and the rollout of silence toward the stop: #507).
- Uploads are written to the custody bucket (§5.2, §10). Admission writes source
  files there and deletes those of the items that created no Source Revision,
  with the incomplete uploads under their keys (§6.2); it changes nothing else
  in the bucket.
- The `api` role carries upload bytes (§5.2): it streams each body into storage
  in parts and never holds a whole file in memory. On the upload route the
  ingress must allow bodies up to the maximum file size, pass the body through
  without buffering it first, and allow several minutes per request; #78 sets
  these values. Capacity runs include the PROD burst (#88) through the upload
  route.
- Status reports (§7.3) reach the `api` inside the cluster under `/report/`.
  Which paths an ingress exposes is the deployment's (ruled 2026-12-13,
  replacing "the ingress does not expose `/report/`, `/read/`, `/handoff/` and
  `/authz/`"): a Source reaches `/v1/` and the API pages `/docs`, `/redoc` and
  `/openapi.json`; SIT's ingress may open every path, and where it does the four internal
  prefixes are guarded by their credentials alone; which paths PROD closes is
  decided before PROD (#78). The `api` and `set-profile` read `KP_PIPELINES`:
  from #517 the environment `set-profile` runs in carries the `api`'s value
  with or before that image, as an earlier image does not read it, and nothing
  is taken out before a rollback. Canonical processing's
  orchestration worker reads `KP_ADMISSION_URL` (the `api`'s in-cluster address)
  and `KP_ADMISSION_TOKEN` (its credential, from a Secret), and without the
  token logs a warning and reports without a credential. Report intake counts in
  `kp_api_calls_total{operation="report_status"}` by status, and logs each
  report with `request_id`, `attempt_id`, `seq`, `stage`, `state`, `pipeline`,
  its result and, on failure, the error's `reason`, never its message.
- **CI tier:** Testcontainers PostgreSQL and Temporal; failpoints around each
  commit and start; an adjustable clock; the prototype's 19 scenarios as
  acceptance tests.
- **Cluster tier** (before the pilot and after infrastructure changes): database
  pod kill, loss of the database's node, a restore drill from the archive
  (measures the restore time and the lost interval), API and dispatcher pod
  kills, a one-hour Temporal outage extrapolated to 24 hours, a backlog pause,
  capacity runs, and the longest wait before a canonical attempt's first report
  and between two of its reports under the PROD burst, which set the canonical
  pipeline's two deadlines (§7.3). All *unmeasured*.
- A full 24-hour Temporal outage test before production.
- **Pass criteria:** every `202` maps to exactly one workflow; no loss or
  duplication; convergence within one reconciler period; deleted documents never
  return; deletion meets its two targets (§8: recorded, and judged complete). The restore drill
  is the one exception to "no loss" and to "deleted documents never return"
  (a deletion in the lost interval returns until its Source sends it again,
  §5.9): it passes when the lost interval is within
  the archive interval, the restore declaration (§7.4) has been applied, and
  every projection's `reset_pending` is 0.

## 14. Implementation tickets

| Ticket | Scope | Depends on |
|---|---|---|
| I1 Admission core (#95, done) | §3 schema, outbox, dispatcher, reconciler, the one-active-request constraint, Temporal start (§9, §10) | — |
| I2 Batch API (#96, done) | §5.1, §5.3, §5.4, §6, idempotency, quota, the adoption record | I1, #113, #184, #204, #114 |
| I2b File upload (#194, done) | §5.2, the upload cleanup (§6.2), minimal SDK | I2 |
| I3 Status (#97, done) | §5.5–§5.7, canonical processing's report intake and request outcomes (§3, §7.3), readiness and canonical attention (§7; `attention[]` removed by #333) | I1, #55 |
| I3a Canonical Acceptance record (#251, done) | `accepted`, the current Canonical Revision and its selection, the withdrawn versions, the candidate and `details` (§3, §5.5, §5.6, §7.3) | I3 |
| I2c Declarative adoption (#261, done) | the adoption record's declaration, refresh scope and withdrawn versions, the gate, `apply-adoption` (§3) | I3a |
| I3d Retention (#264, after the pilot) | the purge of handoff records of removed Documents, bounded by the oldest backup a projection may restore (§7.4, §11) | I7 |
| I4 Deletion and retry (#98, done) | §5.8, §8, retry (§6.4), the scan and the withdrawn version's requests (§9) | I1, I2, I2c, I3, #55 |
| I5 Validation harness (#99) | §13 tiers | I1–I4, #78 |
| I6 The request a Source sees (#332, done) | the shown state and `phase`, the projections' rows, settling, `cancelled`, `retried_by`, the scan's settling pass, the stall errors, the batch item and the `unchanged` item's `request_id` (§3, §5.1, §5.4, §5.5, §6.4, §7.2, §9, §11, §12; ADR-0017) | I3, I4, I7, I7b |
| I6a The Document a Source sees (#333, done) | the record and `/status` routes, the readiness values, `canonical`, `serving`, `latest`, the list's filters and `needs_source_action` (§5.6, §5.7, §7.1; ADR-0017) | I6 |
| I6b Deletion as a Source sees it (#334, done) | `processing` and `succeeded`, `deleting` and `deleted`, the delete request's rows and `DELETION_STALLED`, `deletion`, the 30 days counted from the judgment (§5.5, §5.6, §5.8, §8, §11; ADR-0017) | I6a, I7, I7b |
| The guides (#335, done) | the document submission guide restated for ADR-0017 | I6, I6a, I6b |
| I7 Handoff records and calls (#412, done) | the records, `take`, `working`, `confirm`, `report`, the declarations, `get_summary`, `kp-admission declare` and the handoff gauges (§7.4, §11, §12) | — |
| I7a SDK client (#413, done) | `kp_sdk.handoff` over the real api, the declaration calls (§7.4) | I7 |
| I7b Switch to the records (#414, done) | readiness's serving part and Source Deletion's judgment read the records, and a projection counts at once; the reference projection takes offers through the SDK; the switch order is §13's (§7.1, §7.4, §8, §13) | I7, I7a |
| I7c Removal of the protocol built before ADR-0018 (#415, done) | its routes, tables, CronJobs and SDK calls, and the Change Feed (§13) | I7b |
| I7d Projection owner guide (#416, done) | a new guide for owners, from §7.4 and the SDK start guide | I7a |
| I7e Kept offers (#520, done) | the keep and its three conditions, the keep end, "still working", `confirm` and the reports of a kept offer, its counting, its log fields, `kp_handoff_offers_keep_ended_total` and `kp_handoff_offers_kept`, the SDK's `FakePlatform`, the tests #520 lists, on the platform and on `FakePlatform`, and the rollout order for §13 (§5.5, §7.2, §7.4, §11) | I7, I7a |

The dependencies follow the tracker's edges as of 2026-11-19, when #97 was split
into I3 and I3a, without the
closed prototype #236; where the two differ, the tracker is current. The Resource API of §5.1 is #114 (done).
