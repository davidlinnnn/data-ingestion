# Knowledge Platform design checkpoint

[Documentation guide](../README.md)

## Reading order: the projection handoff

The handoff between the platform and its projections is the design of
[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
(ruled 2026-12-05 and 2026-12-06). Read in this order:

1. [Projection owner guide](knowledge-platform-projection-owner-guide.md)
   (zh-TW): part 1, the design in prose; part 2, the state machines of a
   handoff record, an offer, the declarations and what a Source sees; part 3,
   the SDK guide and the two example owners.
2. [Admission specification](knowledge-platform-admission-spec.md) §7.4, the
   contract: the record, the four calls, the declarations. Then the sections
   that read the records: §5.5 (a request's rows), §7.1 (readiness), §8
   (Source Deletion), and §5.9 (content reads).
3. [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md):
   the rulings A to G, what they reverse and why, and what is open.
   [ADR-0017](../adr/0017-source-visible-status-states-confirmed-facts.md)
   for what a Source is shown.
4. [`CONTEXT.md`](../../CONTEXT.md): Handoff Record, Offer, Confirmation,
   Acknowledgement, Reset, Redo.

Built on 2026-12-07: #412 (the platform's records, calls and declarations),
#413 (the SDK's client), #414 (readiness, the deletion judgment and the
reference projection on the records) and #415 (removal of the protocol built
before ADR-0018).

## Index

Which document to read. Decisions are made on the
[wayfinder map](https://github.com/davidlinnnn/data-ingestion/issues/52) and its
tickets; where a document differs from them, they win. Each document is one of
four kinds, and says which in a status line at its top:

- **Contract**: what implementers build from. Kept up to date when a decision changes.
- **Design result**: the outcome of a closed design ticket. Not revised for later
  decisions unless a dated note in the text says so.
- **Design record**: round-by-round notes of the decisions in force and their reasons;
  a replaced decision is deleted or rewritten. Read the contract instead.
- **Notes**: standing notes, added to over time.

| Document | Kind | Ticket | Covers |
|---|---|---|---|
| [Admission specification](knowledge-platform-admission-spec.md) | Contract | #31; built by #95–#99, #194, #268 | Batch API, admission rules, status, deletion, exact-revision content reads, dispatch and durability, limits, error reasons |
| [Source API document](../api/source-api.md), with [`openapi-v1.json`](../api/openapi-v1.json) | Contract companion | #526 | The one document a Source's backend developer reads, with no platform background: who calls the API, a quick start, each `/v1/` call, request and document status, errors and retries, limits, and each route's stability. Fields are in the OpenAPI document, which `scripts/openapi-v1` generates from the code; its JSON examples are checked against the real routes. #584 added §6.5, the ids that follow one document from the declaration to a projection's log; #592 added §6.6, two state diagrams and eight scenarios step by step; #645 added §5.6, a PDF document's rejections and limits, and to §6.2 what a Source can do about a non-retryable platform failure it cannot wait for |
| [Document submission guide](knowledge-platform-file-upload.md) (zh-TW) | Contract companion | #96, #194, #184 | How a Source hands documents to the platform, for designers and DevOps: design and decisions, why the API has these calls, architecture and sequence diagrams, failure table, deployment needs, implementation status, the large-file assessment. The caller's instructions moved to the Source API document on 2026-12-09; §6.8–§6.10 (setting formats, the first deployment, pilot PostgreSQL and MinIO) moved to the deployment document on 2026-12-12 (#573), their headings stay as pointers |
| [Deployment document](../operations/knowledge-platform-deployment.md) (zh-TW) | Contract companion | #573 | The one document the person who deploys the platform reads, shipped in `knowledge-platform-chart` at the same path, with no design background: setting formats, the first deployment's nine steps and acceptance, pilot PostgreSQL and MinIO, the authorization endpoint's settings and operations, the on-site checklist. Moved unchanged from the document submission guide's §6.8–§6.10, the authorization guide's §6.2–§6.6 and the `kp-admission` README's on-site checklist, with three corrections to the settings table checked against `cli.py`; #579 added the proxy idle-timeout row in §5 and its symptom in §2 step 8; #587 added the commands that make a credential and its digest, whose Vault holds each credential, and `check-config`'s two digest checks; #596 corrected statements against the chart, the code and vendor documents, and added the procedure to add a projection; its second pull request added the scope and environments, upgrade and rollback, backup and restore, the platform's credentials and Secrets, scrape targets and alert rules (§6–§9), and states compatibility by a release's source time instead of ticket numbers; #618 changed how steps 1, 3, 4, 6 and 7 of §2 are confirmed after a deployment trial from the three product repos alone, and added what to hand a Source and the ingress certificate's CA; #628 added a release's `vX.Y.Z` tag to how a release is recognised; on 2026-12-18 §2's Knowledge Profile bullet added what follows when a projection is dropped from a list: when its removals are done, how long its registration stays, where the retirement's conditions are; #635 added the character rule of a Source id and `default_resource_id` (§1), and named it in §4's `KP_CREDENTIALS` row and in a row of §6; on 2026-12-20 §2's row for a request that stays in `phase: projections` added dropping a projection that was listed before it takes; #655 ships the ADRs and `CODING_STANDARDS.md` in all three product repos, and the opening table and the bullet on a value only a newer image accepts say so |
| [Admission design notes](knowledge-platform-admission.md) | Design record | #31 | Rounds 1–5 and their reasons |
| [Authorization](knowledge-platform-authorization.md) | Design result | #85 | Decision interface, model and pilot provider |
| [Projection owner guide](knowledge-platform-projection-owner-guide.md) (zh-TW) | Contract companion | #416; built by #412–#415 | The one document a projection owner reads on the handoff of [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md) (specified in the specification's §7.4; the platform's side is built, #412, the SDK's client, #413, readiness and the deletion judgment on the records, #414, and the protocol before ADR-0018 removed, #415): the design, its state machines with the specification's sentences, the SDK `kp_sdk.handoff` with the two example owners, the reference projection and the in-memory platform, what to watch when reading the Canonical content, the names that differ between the SDK and the specification, and what waits for which ticket. It states no contract of its own: the specification wins. In line with #412 to #415 since 2026-12-07; the guide withdrawn on 2026-12-06 is linked from its head |
| [Projection SDK start](knowledge-platform-projection-sdk-start.md) (zh-TW) | Notes | #407 | Moved into the projection owner guide's third part on 2026-12-06 (#416); the page is a pointer |
| [Authorization guide](knowledge-platform-authorization-guide.md) (zh-TW) | Contract | #204, #114, #127 | The design of authorization, for the platform team: summary, system diagram with the provider options, sequence diagrams for ingestion, Retrieval and LLM-Wiki, the Resource registration contract (§4.7), the deployment shape (§6.1), implementation status and open questions. The authz API's contract and the reader-side guide (§4.1–§4.6, §5) moved to the authz API document on 2026-12-12 (#570); settings and operations (§6.2–§6.6) moved to the deployment document the same day (#573); their headings stay as pointers |
| [authz API document](../api/authz-api.md) (zh-TW) | Contract | #204, #127; moved by #570 | The one document a reader-side team (Retrieval, LLM-Wiki, MCP) reads to call `/authz/v1/check` and `/authz/v1/list_resources`, with no platform background: terms, who calls with which credential, a first call, the API specification (conventions, the two calls, status codes and errors, decision semantics, Resource identifiers) and the reader-side obligations. Moved unchanged from the authorization guide's §4.1–§4.6 and §5, with their section numbers |
| [Canonical content specification](knowledge-platform-canonical-content-spec.md) | Contract | #81, #316; read by #268 | The content object of a Canonical Revision, one schema for every source format (paper PDF built; Markdown specified, its mapper is #346): fields, blocks and Markdown, enrichments and tables, references and the artifact manifest, validation, schema and mapper versions |
| [Canonical persistence](knowledge-platform-canonical-persistence.md) (zh-TW) | Design result | #57 | Database, the acceptance point, content and artifact custody, retention and purge, tenant, recovery, exact-revision reads; with the [scenario table](knowledge-platform-canonical-persistence-scenarios.md) |
| [Canonical consumption](https://github.com/davidlinnnn/data-ingestion/blob/3c264f06c0ee40b0e96de4be2de38cdef91a8a2f/docs/design/knowledge-platform-canonical-consumption.md) | Design result, deleted 2026-12-06 | #55 | The #55 decisions on consumption and publication for Wiki and Retrieval. Its handoff is replaced by [ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md), so the file was deleted; the link is its last text |
| [Data security](knowledge-platform-data-security.md) (zh-TW) | Design result | #87 | Data-security governance principles and the Agent Platform boundary |
| [Processing workflow v2](knowledge-platform-processing-workflow-v2.md) | Design result | #91 | Stage graph, durability and retry units, failure semantics, Processing Result |
| [Processing inference and capacity](knowledge-platform-processing-inference-capacity.md) | Design result | #93 | External inference call rules, worker pools, capacity model |
| [Markdown Processing Profile](knowledge-platform-markdown-profile.md) | Design result | #312; built by #342–#355 | How a Markdown document becomes a Canonical Revision: parser and source lines, what each construct becomes, images and attachments, Enrichment Methods, the workflow and its queues, limits and source failures, accuracy validation, capacity, release |
| [Canonical design](knowledge-platform-canonical-design.md) | Design result | #32 | Canonical representation, acceptance and lifecycle |
| [Canonical contract and cases](knowledge-platform-canonical-contract-draft.md) (zh-TW) | Design result | #32 | Logical contract and the three-format cases |
| [First adoption](knowledge-platform-first-adoption.md) (zh-TW) | Design result | #54 | First-adoption workload and operating envelope |
| [Source handoff](knowledge-platform-source-handoff.md) | Design result | #53 | Captured-source identity and authorization handoff |
| [Logical system design](knowledge-platform-logical-design.md) | Design result | #58 | Overall responsibilities, the 2026-09-28 baseline |
| [Overall design review](knowledge-platform-overall-review.md) | Design result | #58 | Contract outlines, failure walkthroughs, persistence alternatives |
| [Internal product strategy](knowledge-platform-internal-product-strategy.md) (zh-TW) | Notes | none | Product direction |
| [Map notes](knowledge-platform-map-notes.md) | Notes | #52 | The map's long-form standing notes |

Decisions that are hard to reverse are also recorded as ADRs in
[`docs/adr/`](../adr/). Domain terms are in [CONTEXT.md](../../CONTEXT.md). The
HLD and Architecture Baseline at the repository root are an earlier direction
package; see the last section.

## Notes on each document

The current [wayfinder map](https://github.com/davidlinnnn/data-ingestion/issues/52)
started with source-to-publication system design. The user confirmed the overall
logical decision on 2026-09-28 after Q1–Q25 and independent spike incorporation.
The map's standing charter, authority and working-method notes are in
[map notes](knowledge-platform-map-notes.md).

- [Logical system design](knowledge-platform-logical-design.md): confirmed
  responsibilities, Corpus and revision behavior, workflows and detailed owners.
- [Overall design review](knowledge-platform-overall-review.md): contract outlines,
  failure walkthroughs, persistence alternatives and follow-through checkpoints.
- [Independent spike](../reviews/knowledge-platform-overall-spike-2026-09-28.md):
  the reviewed historical snapshot, clarifications and subsequent confirmation.

- [Canonical representation and acceptance](knowledge-platform-canonical-design.md):
  Q1–Q9 confirm acceptance, source/projection responsibilities, evidence precision,
  parser-output disposition, accepted-revision immutability, rule-based selection
  and post-acceptance invalidation. Q10–Q11 establish new Canonical Revisions for
  adopted Enrichment and automatic reprocessing after scoped platform method adoption.
  Q12–Q13 confirm attachment-change reuse and historical acceptance versus source-target
  applicability. Q14 adds shared-Corpus knowledge organization and interlinking to
  the three-format cases. Revised Q14 uses conceptual consumer walkthroughs here;
  executable checks address only decision-critical Canonical unknowns. Wiki/Retrieval
  implementation and effectiveness validation belong to Projection. Q15 fixes
  references to locations within exact revisions without promising automatic
  cross-revision component matching. Q16 preserves necessary structure while allowing
  validated, traceable textual Enrichment for diagram meaning; a structured flow model
  is not universally required. Q17 treats changed-content source support as an
  existing acceptance check: whole-document reprocessing is permitted, compatible
  artifact reuse remains optional, and no separate locator-migration mechanism is
  required. Q18 stops acceptance when an effective withdrawal already covers the
  candidate; late processing success cannot create a new accepted result, and later
  authorization restoration requires reevaluation. Q19's multiple exchange-format
  proposal is withdrawn: define one schema with version identification first, and
  address future schema migration only for a concrete change. The complete logical
  contract and validation plan received [final confirmation](https://github.com/davidlinnnn/data-ingestion/issues/32#issuecomment-6096650145)
  on 2026-10-10.

- [Canonical contract and three-format cases](knowledge-platform-canonical-contract-draft.md):
  confirmed first-version logical structure, illustrative three-format cases,
  PDF reconciliation, capability boundaries and research-disposition tables. Q23 confirms
  capability boundaries and conditional requirements, keeping method/profile selection
  with Processing and product adoption with Projection. Integration/validation
  handoff completeness was confirmed on 2026-10-10; native dependencies are unchanged.
  Q20 confirms distinct in-document attachment occurrences
  sharing one fixed package artifact. Q21 confirms the six information groups,
  exact-candidate validation/acceptance records and minimal duplication principles.
  Q22 confirms the three-format question/answer baselines for necessary meaning
  and Source Evidence. Q24 confirms redelivery, distinct reprocessing candidates and
  rule-based selection. The draft assembles lifecycle handoffs and V01–V11 mapping
  validation procedures; they are not runtime results. Q25 confirms revision-scoped
  references, source-appropriate locator/index conventions and necessary unknown/no-content
  distinctions. Three complete same-schema candidates, a populated provider-field
  disposition example and attachment/method updates passed final whole-contract
  review on 2026-10-10. The provider schema roundtrip passed; mapping and consumer
  runtime remain unrun. Formal wire encoding and implementation follow the remaining
  design inputs and specification handoffs.

[Historical ADR reconciliation](../reviews/knowledge-platform-historical-adr-reconciliation-2026-10-09.md)
records the inventory through Canonical Q25 and retrospective ADRs 0004–0006;
original decision dates and later recording dates remain distinct. The inventory
was included in the confirmed final review on 2026-10-10.

[Captured-source handoff](knowledge-platform-source-handoff.md) records the
confirmed Q1–Q14 decisions, including complete capture inputs, deployment-neutral
delivery, change-ordering/conflict principles, authorization trust, governance
acknowledgement meanings and package-scoped attachment identity. Initial global
shared-attachment management and automatic cross-document deduplication are excluded.
The source-facing decision was resolved on 2026-10-05 after the illustrative
PDF/Markdown/PPTX cases, owner handoff and independent spike. The incorporated
clarification covers attachment-only changes; admission/canonical design own the
old-capture/refreshed-precondition validation case. The [logical design](knowledge-platform-logical-design.md)
also carries the accepted unified lifecycle/status-query requirement; implementation
phasing is undecided. Concrete mechanisms, numeric freshness/retention targets,
storage selections and detailed APIs remain with their named owners. This checkpoint
records progress and does not constitute an implementation-ready spec.
Decision details remain in the linked issues; the map remains their index.

[First-adoption workload and operating envelope](knowledge-platform-first-adoption.md)
was confirmed on 2026-10-11 after Q1–Q22 and final validation/handoff review. It selects
a research-team paper pilot about AI agent self-evolution: manual controlled submission,
20 initial text-layer PDFs, two weeks and up to 50 active papers. The document preserves
the chosen arrival, freshness, concurrency, recovery and retention targets; background
ingestion is decoupled from online retrieval/fetch. The independent pilot has no existing
production data/traffic takeover or migration obligation. Pilot processing outages may
pause new admissions while protecting accepted work; production must support bounded,
durable task buffering when safe admission remains possible. V01–V08 define the approved
validation scenarios and observations. Required inventory, source-policy bindings, named
roles, resources/costs and runtime evidence remain explicit gated handoffs to the existing
design owners. Targets may be revised and revalidated for production; confirmed data and
governance contracts retain their authority. This is design confirmation, not measured
platform capability or implementation readiness.

[Knowledge Platform admission design notes](knowledge-platform-admission.md)
record the #31 admission decisions (rounds 1–5) and their reasons, including the
upload path through the platform API. The
[admission specification](knowledge-platform-admission-spec.md) states the
current contract for implementers: API, admission rules, status, Source
Deletion, dispatch, limits and validation. Its rules are modelled in the
[admission rules prototype](https://github.com/davidlinnnn/data-ingestion/blob/prototype/31-admission-rules/docs/prototypes/admission-rules.prototype.html). The
storage product remains open (#57).

The [Source API document](../api/source-api.md) is what a Source's backend
developer reads, with the generated [`openapi-v1.json`](../api/openapi-v1.json):
from these two alone a new Source submits documents and follows their status
(#526, 2026-12-09). The [document submission guide](knowledge-platform-file-upload.md)
keeps the design and the deployment requirements: why clients push files through a platform
upload endpoint after company policy excluded presigned URLs (2026-10-30 and
2026-11-07), the options compared, why the API has these calls (reviewed on
2026-11-19), the architecture and sequence diagrams and the deployment
requirements; how to deploy is in the
[deployment document](../operations/knowledge-platform-deployment.md) (#573). Neither states a contract of its own: the specification's §5
stays the contract.

[PDF processing workflow v2](knowledge-platform-processing-workflow-v2.md)
records the #91 decisions (Q1–Q32): the stage graph, Activity and per-item
durability units, the two failure tiers, Enrichment Methods and their status
rule, the Processing Result handed to Canonical, admission integration and the
V1–V6 validation work. Inference call rules and capacity remain with #93.

[Authorization: decision interface, model and pilot provider](knowledge-platform-authorization.md)
records the #85 decisions (Q1–Q20): Resource-level relations with the document
binding held by the platform, the `check` and `list_resources` interface, the
pilot PostgreSQL provider with a post-MVP move to SpiceDB, the pilot Resource
Service API, credential issuance and the GAM requirements list for #86.

[Authorization guide](knowledge-platform-authorization-guide.md) is the account
of how authorization is used, and the
[authz API document](../api/authz-api.md) is the current contract of the authz
API from 2026-11-14 (moved out of the guide on 2026-12-12, #570). The guide
covers who calls what, the provider options (the allow-all pilot, company
GAM, an application's GAM-compatible endpoint, the platform's built-in
provider), what a Source and a PEP each do when documents are submitted, a
question is answered and a Wiki page is read; the settings and what operators
watch moved to the deployment document's §4 (#573). The
design result above keeps the decisions and their reasons.

The canonical consumption and publication record (#55 decisions A–E, G1–G9, J1,
K1–K2) was deleted on 2026-12-06: its handoff rules are replaced by
[ADR-0018](../adr/0018-platform-holds-handoff-state-thin-projection-side.md)
and the specification's §7.4, and the documents of a replaced decision are not
kept in the tree.

[Data-security governance](knowledge-platform-data-security.md) records the #87
decisions (rounds A–G): the company classification mapped with no classification
attribute in v1, on-prem-only processing egress with a registered egress list,
derived data as sensitive as its inputs, privileged access, encryption and
isolation principles, record/warn/gate detection modes, the P0→P1→P2 identity
path and the Agent Platform data obligations, and the manager-facing Platform
Security Baseline v1.

[Internal product strategy](knowledge-platform-internal-product-strategy.md)
records the confirmed 2026-10-17 internal product direction, owner handoffs and
company identity/authorization requirements (tSSO, GAM or GAM-compatible, data-owner
Resource management). Read it with the governance research it cites; it adds no
MVP gate and selects no provider.

## Earlier direction and candidate history

The [HLD](../../HLD.md) and [Architecture Baseline](../../ARCHITECTURE-BASELINE.md)
provide the proposed direction package. Its [review brief](../reviews/architecture-direction-review.md)
retains pending outcomes; the [scope review memo](../reviews/hld-stage-scope-review.md)
explains why detailed mechanisms were removed from that review's commitments.

Earlier detailed contracts, rationale and rejected alternatives remain available
at the immutable [prior Baseline](https://github.com/davidlinnnn/data-ingestion/blob/babda22bfc0eeb06bed5a6af7d94717f648c5265/ARCHITECTURE-BASELINE.md),
[prior glossary](https://github.com/davidlinnnn/data-ingestion/blob/babda22bfc0eeb06bed5a6af7d94717f648c5265/CONTEXT.md),
and [seed registrations](https://github.com/davidlinnnn/data-ingestion/blob/babda22bfc0eeb06bed5a6af7d94717f648c5265/docs/registries/foundation-seed-registrations.md).
Their original normative wording applies to that historical candidate, not to
undecided mechanisms in this map. The root [CONTEXT.md](../../CONTEXT.md) is the
current glossary.
