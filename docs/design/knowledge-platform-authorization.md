# Knowledge Platform authorization: decision interface, model and pilot provider

**Status:** design result of [#85](https://github.com/davidlinnnn/data-ingestion/issues/85), closed 2026-10-26. The text is not revised for later
decisions unless a dated note in it says so; those decisions are on the
[wayfinder map](https://github.com/davidlinnnn/data-ingestion/issues/52) and its tickets, which win where they differ.
From 2026-11-14 the current contract of the authz API is the
[authorization guide](knowledge-platform-authorization-guide.md) (zh-TW); this
document keeps the decisions and their reasons.

The design result of
[Define the authorization decision interface, model and built-in provider for the pilot](https://github.com/davidlinnnn/data-ingestion/issues/85),
confirmed with the user on 2026-10-23 and 2026-10-26 (grilling rounds A–D,
Q1–Q20, and round E, E1–E5, from an independent review). It builds on the
[#56 authorization architecture](https://github.com/davidlinnnn/data-ingestion/issues/56#issuecomment-6269618785),
[#53 Q12/Q13](https://github.com/davidlinnnn/data-ingestion/issues/53#issuecomment-5991845520),
the [admission specification](knowledge-platform-admission-spec.md) and
[ADR-0007](../adr/0007-derived-product-readers-within-input-intersection.md).
Domain terms follow `CONTEXT.md`. Supporting research:
[PDP provisioning modes and CSP practices](../research/knowledge-platform-pdp-modes-csp-practices-2026-10-26.md).

Company GAM facts (research pack topic 3) had not returned when this design
closed. As #93 did for TPM, every GAM-dependent value is a parameter or a
requirement in §9 for
[#86](https://github.com/davidlinnnn/data-ingestion/issues/86) to verify; none
blocks the pilot, which uses the built-in provider. One GAM fact is known: GAM
is built on SpiceDB (user, 2026-10-26).

Amended on 2026-10-26 by
[#55](https://github.com/davidlinnnn/data-ingestion/issues/55) (ruling J1): there
is no cross-Source placement in v1. A Source binds Documents only to Resources it
created, and a Document binds to exactly one Resource, so in v1
`place = maintainer`. A placed Document would have two owners, its Source for
content and lifecycle and the Resource's maintainer for readers, and cross-Source
Document copies cover the need. Deferred, each addable later as an additive
change: the `contributor` relation and its endpoints; eviction, meaning the
`:evict` operation, its E2 and E3 consequences and the spec amendment for a
Document without a binding; and the maintainer's listing of other Sources'
Documents, the exception to #31's visibility rule. Rebind stays: the Document's
Source moves it between two Resources it created. The affected places below are
marked; see the [#55 design record](https://github.com/davidlinnnn/data-ingestion/blob/3c264f06c0ee40b0e96de4be2de38cdef91a8a2f/docs/design/knowledge-platform-canonical-consumption.md).

Amended on 2026-11-13 by
[#113](https://github.com/davidlinnnn/data-ingestion/issues/113) (user rulings):
the pilot does no access control, which reverses Q9 for the pilot.

- The pilot provider is **allow-all**. `check` returns `allow` for every action
  (`read`, `place`, `manage`) and every subject on a Resource that exists. An
  unknown Resource is still `deny` (`resource_not_found`), and a failed or
  timed-out lookup is `unavailable`. `list_resources` returns every Resource of
  the tenant. The `actor` is recorded and not evaluated, as before.
- Accepted consequences: every authenticated user reads every Document and
  product of the tenant. Any Source sees every Resource and may place into,
  rebind into or delete another Source's Resource, so #55's rule that a Source
  places only into Resources it created is not enforced in the pilot.
- The allow-all provider is selectable only in pilot configuration; a
  production deployment refuses to start with it (the marker belongs to #78).
  SpiceDB (F-1, #115) or the GAM adapter (#86) replaces it before production.
- No PostgreSQL relation-table provider is built. The `resource` and
  `relation_change` records stay (§5.1). The `relation` record and the reader
  endpoints (§6.2) wait for the first real provider.
- The conformance suite (§5.2) is written and first run by that first real
  provider. I-A tests the allow-all provider and the authz API.
- The interface (§4), the authz API (Q12, §4.3) and the normative schema
  (§3.1) do not change, so no PEP changes when the real provider arrives.

Amended on 2026-11-14 (user rulings after
[#113](https://github.com/davidlinnnn/data-ingestion/issues/113);
[ADR-0013](../adr/0013-resource-identified-by-source-key.md)): a Resource is
identified by its Source's own key, which reverses Q13's platform-generated id
and G12. The deciding fact (user, 2026-11-14): the first knowledge-management
Source already keeps "this user reads this space" in GAM, on objects named by
its own space keys (path 1), and will not adopt a platform id.

- **Identity.** The Source supplies the key. Within a tenant a Resource is
  identified by its Source and that key. In its own calls a Source writes the
  key alone, since its credential gives the Source; wherever a Resource is named
  without a Source credential (the decision interface, a `list_resources`
  result, the binding, an index's copy) the identifier carries both. The
  platform does not parse the key. The encoding is #114's.
- **Registration.** The Source registers each key once, by a call it may
  repeat: registering a key it already registered returns the same Resource and
  creates no change record (a different `name` replaces the display name), so
  the Source keeps no record of what it has registered. A
  declaration that names an unregistered key is still refused
  (`RESOURCE_NOT_FOUND`).
- **`place` and `manage`.** Under the GAM adapter the maintainer is the
  platform's own Resource record, the Source that registered the key; GAM holds
  no relation for a Source. Admission's two placement checks therefore ask GAM
  nothing.
- **`read`.** Under the GAM adapter a read decision asks GAM about the Source's
  existing object. Each Source's configuration names its GAM object type and the
  permission that means read; #86 verifies both. The Source writes reader
  relations in GAM itself, so the reader endpoints (§6.2) do not apply to it.
- Not changed: the interface (§4), the authz API and its wire format, the
  Decision, the normative schema (§3.1), the allow-all pilot provider and the
  code #113 delivered, all of which treat a Resource identifier as an opaque
  string.
- The affected places below are marked. #114 builds the registration endpoint
  and the Resource record's key; #86 verifies the GAM facts (G12, G13).
- §12 records a direction that is not adopted: limiting each agent application
  to some of a Source's Resources.

Amended on 2026-11-14 (API review; user rulings the same day). An
[independent review](../research/knowledge-platform-authz-api-review-2026-11-14.md)
checked the authz API against SpiceDB, OpenFGA and AuthZEN, and against
operation in the company cluster. No PEP had integrated with the API, so the
wire changes below break no caller.
[#204](https://github.com/davidlinnnn/data-ingestion/issues/204) builds the code
changes.

- **`unavailable` is `503`.** Over HTTP a decision that cannot be made is
  `503 UNAVAILABLE`, an AIP-193 error that carries `trace_id`. `allow` and
  `deny` stay `200`. Mesh telemetry sees status codes only, so while every
  outcome was `200` an authorization outage read as full success. The
  in-process interface does not change: it returns the three outcomes and never
  raises.
- **`list_resources` response.** Its `200` response no longer carries
  `outcome`: the list is the answer, and an empty list is a normal result.
  `check` keeps `outcome` as a string, which in a `200` is `allow` or `deny`.
- **`trace_id`.** It is the trace id of the request's `traceparent` header, or
  one the platform generates when the header is absent or invalid. The request
  body no longer carries it. The convention covers the whole platform API and is
  in the [admission specification](knowledge-platform-admission-spec.md) §4.
- **Paging.** A page may hold fewer ids than the page size, or none; only a
  missing `next_cursor` ends the list. A cursor is opaque, is valid only with
  the same subject, action and actor, and may expire. A cursor the provider
  cannot use is answered `400 INVALID_ARGUMENT`, and the caller starts again
  from the first page; the allow-all provider never refuses one. The pages
  together are the complete set of Resources on which `check` with the same
  subject, action and actor allows, including access gained through nesting
  inside the provider.
- **PEP rule.** Any answer other than `200` is no decision, and the PEP fails
  closed. It may repeat the call once, since both operations are safe to repeat;
  a repeated list starts from the first page. A PEP forwards the `traceparent`
  and `x-request-id` headers of the request it is serving.
- **Freshness.** Q11 and §4.2 promise that a decision reflects every relation
  committed before the call. A GAM provider cannot promise that: SpiceDB's
  default consistency for checks and lookups is `minimize_latency`, and the
  platform holds no freshness token for relations that a Source writes in GAM
  itself (ADR-0013). For a GAM provider the guarantee is that a decision
  reflects every relation committed more than `gam_max_staleness` before the
  call; #56 accepts the value (G5). The allow-all provider and a provider the
  platform writes to keep Q11 as written.
- **User ids.** The subject of a user decision is the account id that the
  company's authentication component extracts from the verified tSSO token. It
  is not an email address (user, 2026-11-14), so the `@` and `.` that SpiceDB
  object ids do not admit do not arise from that. #86 verifies the id against
  SpiceDB's object id pattern and the object type GAM uses for a user (G14).
- **Conditional results.** When a provider reports that a permission holds only
  under a condition it cannot evaluate (a SpiceDB caveat), `check` is `deny`
  and `list_resources` leaves the Resource out (G15).
- **Schema file under GAM.** With a GAM provider the schema file (§3.1) is the
  semantic reference and not what GAM evaluates: `maintainer` is the platform's
  Resource record, and `read` is the Source's own permission on its own object
  type. The conformance suite (§5.2) is stated as interface behaviour, with
  fixtures per provider. `decided_by` is an opaque string that a PEP records
  and never parses.
- **Reach of a Source.** A Source names a Resource by its own key and its
  credential supplies the Source (ADR-0013), so through the Source-facing API it
  reaches only the Resources it registered. The 2026-11-13 consequence that a
  Source may place into, rebind into or delete another Source's Resource no
  longer arises there. That every authenticated user reads every Document of
  the tenant still holds for the pilot.
- **A Source's own decision endpoint: a direction, not adopted.** On
  2026-11-14 the user raised a narrower form of the mode Q8 did not open: a
  Source hosts an endpoint with the same interface as GAM, and the platform
  points its GAM adapter at it. Q8 stands. The guide (§2.4) lists the idea as
  its option (2) with the conditions for adopting it: only the read calls the
  adapter makes, the conformance suite passed, answers only for the Source's
  own Resources, an answer to Q8's three objections (derived-product audiences,
  explaining a decision, a bound on revocation), and one provider per
  deployment until `list_resources` across providers is designed. The guide
  numbers the options differently from Q8: its (2) is Q8's mode (3), and its
  (3) is the built-in provider, Q8's mode (2).
- Not changed: the two operations, the request shapes apart from `trace_id`,
  the Decision's other fields and the allow-all provider's decisions.
- The affected places below are marked. Deployment requirements go to #78, the
  PEP rule to #127, the GAM questions to #86 (G4, G5, G14, G15), and rebind moves
  from #114 to [#205](https://github.com/davidlinnnn/data-ingestion/issues/205).
- The [authorization guide](knowledge-platform-authorization-guide.md) (zh-TW)
  states the API as one current text, with system and sequence diagrams for
  ingestion, Retrieval and LLM-Wiki and the guide for PEP implementers and
  operators. It is the authz API's contract from this date; where §4 below
  differs from it, the guide wins.

Amended on 2026-11-15 (user ruling; [ADR-0014](../adr/0014-removal-by-projection-cleanup.md)).
After a Source Deletion, a withdrawal or a rebind, content stops being served
when the projections have cleaned up, within a cleanup time limit; v1 has no
serving-time block. E2's disclosure stop becomes that cleanup, and its rule
that an index's copy of a Resource is never authority for a read decision is
withdrawn: a read PEP filters and checks on the Resource its own store records
for a Document, which the removals and writes the platform offers keep current
(wording updated 2026-12-07: ADR-0018). The evaluation order of
§3.2 no longer resolves the binding from the platform at query time. #56 keeps
the time limit and no longer designs a block. E2, §3.2 and §11 are marked.

## 1. Scope and owners

| Topic | Owner |
|---|---|
| Decision interface, authorization model, pilot provider, Resource Service, credential issuance details, GAM requirements list | this document |
| How each enforcement point uses decisions: reuse bounds, revocation, withdrawal and eviction (deferred in v1, #55) effects, protected observations, decision and change-record retention and disclosure, delegation proof | #56 |
| Admission's use of decisions, submission binding, Source registration fields | #31 (closed), [admission specification](knowledge-platform-admission-spec.md) |
| Product removal after rebind or eviction (deferred in v1) | #55 |
| Consumer access, search filtering, client registration use | #76 |
| Placement of the authz API and its data in the deployment, configuration format | #78 |
| GAM verification, GAM adapter, migration between providers | #86 (outside the map, gates a GAM production release) |
| Human UI | #79 (post-MVP) |
| Implementation: I-A provider and authz API, I-B Resource Service API, F-1 post-MVP SpiceDB migration | #113, #114, #115 |

## 2. Decisions

| Q | Decision |
|---|---|
| Q1 | The authorization engine holds **Resource-level relations only**. The Document→Resource binding stays in the platform's admission record in every provider mode; a PEP looks up the binding, then asks the PDP about the Resource. No document tuples are written to any engine. Per-document exceptions, if ever needed, are an extension. Closes the #56 open point on who writes document→resource relations into GAM under path 1: nobody; the platform holds them. [ADR-0008](../adr/0008-resource-level-authorization-relations.md). |
| Q2 | Outcomes are `allow`, `deny` and `unavailable`. A Resource that does not exist or is not visible yields `deny`, never `unavailable`, and the caller is never told why. `unavailable` means only that no trustworthy decision could be made (error, timeout). Each decision carries `decision_id`, `outcome`, `evaluated_at`, `valid_until`, `decided_by` (provider and model version), the request (subject, actor, action, resource), `trace_id`, and for a deny an operator-only `reason` (E4). The provider persists nothing; each PEP records the fields it needs in its own record, as admission already does. Retention and disclosure belong to #56. |
| Q3 | Subjects: `user` (tSSO `sub`), `source` (the Source a service-account credential belongs to), `client` (an agent or consumer application's own identity). A delegated request carries `subject=user` and `actor=client` and follows the E1 rule, so a client never widens the user's access. Platform-internal workloads are authorized by deployment configuration and are outside this model. No groups in v1; adding a group type later is an additive schema change. |
| Q4 | Resource relations `maintainer` (source), `contributor` (source), `reader` (user, client). Permissions: `place = maintainer + contributor`, `read = reader`, `manage = maintainer`. A maintainer is not a reader. In v1 the maintainer is the Source that created the Resource, written automatically at creation. Superseded on 2026-10-26 by #55: v1 has no `contributor` relation, and `place = maintainer`. |
| Q5 | Flat Resources in v1: no hierarchy, no intersection, one Resource per Document. #31's `resources[1..N]` stays limited to one; no combination rule (union or intersection) exists, and relaxing the limit needs a new decision. Hierarchy is an additive later change; its intended semantics are recorded in §3.3 but not adopted. |
| Q6 | Wiki and Retrieval products are not object types. A product inherits its Resource's readers (ADR-0007); `read` on a Resource covers all its published products. Projections may narrow, never widen. |
| Q7 | Tenant takes no part in decisions. Tenant is bound one-to-one to a deployment, so each deployment has one authorization store. The cross-tenant check stays the PEP's structural check before any decision (admission Q3.1 step 1). Isolation for a shared multi-tenant deployment is decided with #78 when one is chosen. |
| Q8 | Two provider modes behind one interface and one model: (1) a GAM adapter for production (#86) and (2) the built-in provider for the pilot. Mode (3), where the platform defers decisions to a Source's own PDP, is **not opened**, neither as a live callback nor as a named synchronisation mode. A Source system that calls the Resource Service API programmatically is ordinary mode (2) use. A missing relation is always `deny`. Revisits the 2026-10-19 path-3 deferral with the research evidence: none of the surveyed search or RAG products documents a customer PDP callback for search filtering, and a black-box decision leaves the platform accountable for disclosure without the means to compute derived-product audiences, explain decisions or bound revocation. A live callback would be reconsidered only for a real case, limited to single-object reads of that Source's own documents that feed no derived product, with the external allow necessary but not sufficient. This refines #56's reconsideration conditions (handed to #56). Noted on 2026-11-14: a narrower form, an endpoint with GAM's interface behind the GAM adapter, is recorded as a direction in the API review amendment; this decision stands. |
| Q9 | The pilot provider is a **PostgreSQL relation table** in a separate schema of the admission database. Deciding facts: the v1 model is one flat table with three relations and no hierarchy or groups, so a check is one indexed lookup; keeping relations in the admission database gives commit-time consistency with the binding and no new service, whereas SpiceDB needs its own deployment, PostgreSQL 15 or newer, commit-timestamp tracking for Watch and ZedToken handling for freshness (§5.3). The model's normative form is a SpiceDB schema file (§3.1); a provider-agnostic conformance suite verifies every provider. An allow-all mock is never selectable in pilot or production configuration; test fakes exist only in tests. After the MVP the built-in provider moves to SpiceDB (user decision, follow-up F-1). **Superseded for the pilot on 2026-11-13 by #113:** the pilot uses an allow-all provider, selectable only in pilot configuration, and no relation-table provider is built (note at the top). |
| Q10 | Two operations: `check(subject, actor?, action, resource)` and `list_resources(subject, actor?, action, cursor?)`. `list_resources` is paginated from the first version, because adding pagination later would silently truncate existing callers. No batch check and no list-subjects in v1; both are additive later. |
| Q11 | A decision reflects all relations committed before the call. `valid_until` bounds reuse; the pilot default is no reuse (`valid_until = evaluated_at`), and #56 sets the maximum. No consistency parameter in v1; a GAM freshness token, if needed, is an optional field added later. **Restated on 2026-11-14** for a GAM provider: bounded staleness, not every committed relation; see the API review amendment at the top. |
| Q12 | The PDP is exposed as an internal **authz API** in the platform API deployment, backed by the admission database. Admission calls it in-process; projection PEPs call it over the network (#55 Q1: projections never connect to the platform database). Only registered PEP service identities may call it. A failed or timed-out query yields `unavailable`. |
| Q13 | Resource lifecycle API: create, list, get, delete (§6.1). `resource_id` is platform-generated and opaque; `name` is display text. The default Resource stays a Source registration field (spec §2). API only with curl examples; no CLI before #79. **Superseded on 2026-11-14** (ADR-0013): the Source supplies the key, and creation is a registration the Source may repeat; see the amendment at the top. |
| Q14 | Relation management: readers and contributors only; the maintainer is fixed in v1 and a transfer is an operator procedure. Subject IDs are opaque and not checked against any directory. Writes are idempotent, effective on commit, and return a change record. Superseded on 2026-10-26 by #55: readers only in v1; contributors are deferred. |
| Q15 | A maintainer may list the catalog fields of the Documents in its Resource and **evict** a Document. An evicted Document belongs to no Resource and gets no processing request; disclosure stops on the E2 path; its Source binds it again by rebind or by its next submission (E3). Rebind requires the Document's Source to hold `place` on both the current and the new Resource, as #31 decided. Superseded on 2026-10-26 by #55: the listing and eviction are deferred; rebind stays, and in v1 `place` on both means the Source created both. |
| Q16 | Service-account credentials are registered by the platform operator in deployment configuration and delivered out of band. Each belongs to one Source; decisions use `source:<id>` as subject and records also keep the credential ID. A Source may hold several credentials for overlapping rotation; removal from configuration revokes. Agent clients register the same way as `client:<id>`. No mandatory expiry in the pilot. |
| Q17 | The GAM requirements list G1–G12 (§9) goes to #86; GAM values stay parameters. |
| Q18 | Implementation tickets I-A (#113: provider, authz API, conformance suite) and I-B (#114: Resource Service API, blocked by I-A); follow-up F-1 (#115: post-MVP SpiceDB migration, outside the map). #96 is re-blocked from this ticket to I-A. |
| Q19 | Validation owners as in §10. |
| Q20 | Outputs: this document, ADR-0008, `CONTEXT.md` terms (Resource Maintainer, Resource Contributor, Resource Reader, Eviction, Authorization Decision) and the handoffs in §11. |
| E1 | (review F1) Delegation rule: a delegated request is allowed only when `check(user, action, resource)` is `allow` **and** the actor is a client registered as a delegate in platform configuration. The client's own `reader` relations play no part in a delegated request; they apply only when the client reads under its own identity. §12 records a direction, not adopted, that narrows the registration to a scope per Resource. |
| E2 | (review F2) Eviction and a rebind that moves a Document out of a Resource stop disclosure on the Source Deletion path (spec §8): a serving-time block by `document_uid`, then product removal through #55. Initial targets 1 minute and 10 minutes, as for Source Deletion; #56 owns them. A search index's copy of `resource_id` is never authority for a read decision. Eviction is deferred in v1 by #55 (2026-10-26); the disclosure stop for a rebind stays. Superseded on 2026-11-15 (ADR-0014): no serving-time block in v1; disclosure stops when the projections have cleaned up, within the cleanup time limit, and a PEP uses the Resource its own store records. |
| E3 | (review F3) Spec §6.1 amendment for a Document without a binding (§6.3). Eviction does not stop the Document's Source from placing it again while it still holds `place`; durable removal is: revoke the contributor, then evict. Deferred in v1 by #55 (2026-10-26) together with eviction and contributors. |
| E4 | (review F4) A deny's operator-only `reason` is `resource_not_found` or `no_relation`. Admission derives its other internal reasons: other tenant from its structural check, revoked from a placement that passed at declaration and failed at finalization. A GAM adapter derives `resource_not_found` from the platform's own `resource` records. |
| E5 | (review F8) I-A does not run the conformance suite against SpiceDB; F-1 does. |

## 3. Authorization model

### 3.1 Normative schema

The model is defined by this SpiceDB schema. The pilot's PostgreSQL provider
implements the same semantics; the conformance suite (§5.2) checks both.

```zed
definition user {}
definition client {}
definition source {}

definition resource {
    relation maintainer: source
    relation reader: user | client

    permission manage = maintainer
    permission place  = maintainer
    permission read   = reader
}
```

Amended on 2026-10-26 by #55: the v1 schema has no `relation contributor:
source`, and `place` is `maintainer` alone instead of `maintainer + contributor`.
Adding the contributor relation back later is an additive schema change.

Since 2026-11-13 (#113) the normative definition is the file
[`authz.zed`](../../src/kp_admission/authz.zed), model-1; the block above is a
copy of it, and the file wins where they differ.

### 3.2 Actions used by enforcement points

| Action | Subject | Used by |
|---|---|---|
| `place` | source | Admission declaration and finalization (spec §6.1 rule 5, §6.2 rule 2); rebind, on both Resources; Resource list/get visibility |
| `read` | user, client (or user with actor client) | Document and product reads, search filtering via `list_resources`, agent access |
| `manage` | source | Resource deletion, relation changes; document listing and eviction are deferred in v1 (#55) |

Changed on 2026-11-14 (ADR-0013): under the GAM adapter `place` and `manage`
are decided from the platform's Resource record, the Source that registered
the key, and not from a relation in GAM.

Evaluation order at a read PEP: the structural tenant check; resolve the
Document's current binding from the admission record or the serving-time block
(E2), never from an index-time copy; no binding (evicted; not in v1) or a deleted or
withdrawn Document → no disclosure, without asking the PDP; otherwise
`check(read)` on the bound Resource. Platform withdrawal, Source Deletion and
enterprise restrictions are applied by the PEP in addition to the decision
(#53 Q12, #56); an `allow` never overrides them. A delegated request follows
the E1 rule.

Changed on 2026-11-15 (ADR-0014): the PEP takes the Document's Resource from
its own store, which it keeps current from the removals and writes the
platform offers (wording updated 2026-12-07: ADR-0018), and does not ask
the platform at query time. A Document its store no longer holds is not
disclosed; one whose removal has not reached the store yet still is, for at
most the cleanup time limit.

### 3.3 Worked `{workspace, team}` example

An organization describes audiences by workspace and team, for example the
research division (workspace `rd`) with an NLP team and a CV team. In v1 each
audience that needs its own reader set is one flat Resource:

| Resource | `name` | Readers |
|---|---|---|
| `res_01` | rd / nlp | NLP team members |
| `res_02` | rd / cv | CV team members |
| `res_03` | rd / all | All research-division members |

```text
resource:res_01#maintainer@source:rd_papers
resource:res_01#reader@user:alice
resource:res_03#maintainer@source:rd_papers
resource:res_03#reader@user:alice
resource:res_03#reader@user:carol
```

- A paper for the NLP team goes into `res_01`; Alice reads it, Carol does not.
- A paper for the whole division goes into `res_03`, not into both team
  Resources, because a Document belongs to exactly one Resource (#31) and a
  product's readers are its Resource's readers (ADR-0007).
- Only `rd_papers` places into these Resources. Another Source, such as an NLP
  lab tool, places into Resources it created; the example's earlier
  `contributor` tuple for it was removed on 2026-10-26 by #55, and a
  cross-Source Document copy covers sharing.
- `list_resources(user:alice, read)` returns `res_01, res_03`; search filters
  on `resource_id IN (res_01, res_03)`.

Intended hierarchy extension, **not adopted**, recorded so a later decision
starts from it: a `parent: resource` relation with `read` and `manage`
inherited downward, `place` not inherited, and no intersection. With it,
`rd / all` readers would read `rd / nlp` and `rd / cv` without separate grants.
Adopting it requires a decision, a schema change and the matching GAM
capability.

## 4. Decision interface

### 4.1 Operations

```text
check(subject, actor?, action, resource) -> Decision
list_resources(subject, actor?, action, cursor?) -> { resource_ids[], next_cursor?, Decision fields }
```

Illustrative request and response shapes (the wire format belongs to I-A):

```json
POST check
{ "subject": {"type": "user", "id": "alice"},
  "actor":   {"type": "client", "id": "research-agent"},
  "action":  "read",
  "resource": {"type": "resource", "id": "res_01"} }

{ "decision_id": "dec_7f3a…", "outcome": "allow",
  "evaluated_at": "2026-10-26T10:02:00.120Z",
  "valid_until":  "2026-10-26T10:02:00.120Z",
  "decided_by": "builtin-pg/model-1", "trace_id": "…" }
```

```json
POST list_resources
{ "subject": {"type": "user", "id": "alice"}, "action": "read" }

{ "resource_ids": ["res_01", "res_03"], "next_cursor": null,
  "decision_id": "dec_81c0…", "outcome": "allow",
  "evaluated_at": "2026-10-26T10:02:00.130Z",
  "valid_until":  "2026-10-26T10:02:00.130Z",
  "decided_by": "builtin-pg/model-1", "trace_id": "…" }
```

An empty list is a normal result with `outcome: allow`. If the query fails,
`outcome` is `unavailable` and no `resource_ids` are returned. Pagination
gives no snapshot guarantee: a Resource granted or revoked between pages may
or may not appear.

A deny's decision record also carries an operator-only `reason`
(`resource_not_found`, `no_relation`); PEPs never return it to callers (E4).

Wire format, set on 2026-11-13 by #113
([`api.py`](../../src/kp_admission/api.py)): `POST /authz/v1/check` and
`POST /authz/v1/list_resources` with the shapes above plus a required
`trace_id`, sent as `Content-Type: application/json`, and `Authorization:
Bearer` with a registered PEP credential. Every decision is `200`, whatever its
outcome, and echoes the request with `actor_verified: false`; fields that do
not apply are left out, never null, `next_cursor` on the last page among them.
A missing or unregistered credential is `401 UNAUTHENTICATED`, decided before
the body is read; a body that is not the operation's JSON is `400
INVALID_ARGUMENT`; both are AIP-193 errors. The platform API is FastAPI. Its
OpenAPI document is served at `/openapi.json`, with Swagger UI at `/docs` and
ReDoc at `/redoc`; the two pages load their scripts from FastAPI's default CDN
(ruled 2026-12-09, reversing the earlier choice not to serve them).

Changed on 2026-11-14 (API review amendment at the top): `unavailable` is
`503` and no longer a `200`; the `list_resources` response carries no
`outcome`; `trace_id` comes from the `traceparent` header and is no longer a
body field. The paging rules and the rule for PEPs are in the same amendment.

### 4.2 Outcomes and validity

| Situation | Outcome |
|---|---|
| Relation present | `allow` |
| No relation | `deny` (`no_relation`) |
| Unknown Resource | `deny` (`resource_not_found`) |
| Delegated request, user allowed, client not registered as delegate | `deny` |
| Delegated request, client registered, user not allowed | `deny`, even if the client has its own `reader` relation (E1) |
| Database error, timeout, provider cannot evaluate | `unavailable` |

A Resource of another tenant never reaches the PDP: the PEP's structural
tenant check rejects it first (Q7).

- A decision reflects every relation committed before the call (Q11).
- The pilot provider caches nothing and reuses nothing, so a reader revocation
  committed at 10:00 hides the Resource, including Documents added at 10:01,
  from the next query. A check racing the revocation's commit may return either
  outcome, and that decision cannot be reused.
- A change of a Document's binding (rebind; eviction is deferred in v1) is not a relation change:
  search indexes hold a copy of `resource_id`, so disclosure stops on the E2
  path, not on the next decision.
- A provider with caches (GAM) must meet the same guarantee through a freshness
  token or a bounded staleness that #56 accepts (G5).

Changed on 2026-11-14 (API review amendment at the top): for a GAM provider the
first bullet reads "every relation committed more than `gam_max_staleness`
before the call", because the platform holds no freshness token for relations
a Source writes in GAM itself. A conditional result of the provider is `deny`.

### 4.3 Deployment and availability

```text
platform API deployment (admission, Resource API, authz API) ──▶ PostgreSQL (admission DB, authz schema)
      ▲ in-process                   ▲ HTTP, internal network
  admission PEP              Retrieval / Wiki / MCP PEPs (registered service identities)
```

The authz API adds no dependency to admission beyond its own database: when
that database is down, admission is down anyway. Admission maps `unavailable`
to `503 AUTHZ_UNAVAILABLE`; read PEPs fail closed. Serving reads therefore
depend on the platform API deployment and the admission database too, so
pilot read availability is bounded by theirs (handed to #78).

## 5. Pilot provider

Superseded on 2026-11-13 by #113: the pilot provider is allow-all (note at the
top). Of §5.1 the pilot keeps the `resource` and `relation_change` records;
the `relation` record and the §5.2 suite start with the first real provider.
That provider's switch exports no relation table: maintainer tuples come from
`resource.created_by_source`, and readers must be granted before the switch,
because a missing relation is `deny` (Q8).

### 5.1 Logical records

Logical records; the physical schema belongs to I-A.

| Record | Key fields | Notes |
|---|---|---|
| `resource` | `resource_id`, `tenant_id`, `name`, `created_by_source`, `created_at` | Platform-generated opaque ID |
| `relation` | (`resource_id`, `relation`, `subject_type`, `subject_id`) | Unique; `relation` in maintainer, reader (contributor deferred in v1, #55) |
| `relation_change` | `change_id`, `resource_id`, `op`, `relation`, `subject`, `actor_source_id`, `actor_credential_id`, `at` | One per effective write, including Resource creation and deletion |

A check is one indexed lookup; `list_resources` is one indexed scan by subject.
The binding stays in admission's `document.resource_id`. There is no decision
record: the provider persists nothing (Q2).

### 5.2 Conformance suite

One provider-agnostic suite of fixed cases, run against every provider: the
PostgreSQL provider (I-A), the SpiceDB provider (F-1) and the GAM adapter
(#86). It covers each permission in §3.1, deny with each `reason`, the
delegation cases of §4.2 (user allowed or not, client registered or not,
client's own `reader` relation ignored when acting as delegate), `unavailable`
on provider failure, `list_resources` paging, and revocation visible to the
next call.
PEP tests use fakes that implement the same interface and can return each
outcome.

### 5.3 Post-MVP move to SpiceDB (F-1)

After the MVP the built-in provider moves to SpiceDB, the engine GAM is built
on. F-1 deploys SpiceDB, exports the relation table as tuples in the §3.3
format, passes the conformance suite, then switches. PEPs and the interface do
not change. Operational facts for #78 and F-1: SpiceDB recommends PostgreSQL 15
or newer; its Watch API needs `track_commit_timestamp=on`; its data is
versioned by transaction IDs, so dump-and-restore needs SpiceDB's repair
procedure; with caching on, freshness relies on ZedTokens. Sources in the
[engine facts](#sources).

## 6. Resource Service API (pilot)

All endpoints authenticate the credential, derive the tenant and Source from
it, and follow the admission visibility rules: what the caller may not see
returns `404`; an insufficient permission of the caller's own credential returns
`403`. A Resource the caller sees (it holds `place`) but may not manage, for
example a contributor calling a `manage` endpoint, returns `403`: this is the
"visible but not permitted" error #31 reserved for future relations. With
`place = maintainer` in v1 (#55) this case does not arise until contributors
are added. Every write endpoint requires a `manage_relations` credential.

### 6.1 Resources

| Operation | Endpoint | Requires | Result |
|---|---|---|---|
| Create | `POST /v1/resources {name}` | `manage_relations` credential | `201 {resource_id}`; the caller's Source becomes maintainer |
| List | `GET /v1/resources` | `submit` or `manage_relations` credential | Resources on which the caller's Source holds `place` |
| Get | `GET /v1/resources/{id}` | same; `place` on it | Resource and the caller's relation to it |
| Delete | `DELETE /v1/resources/{id}` | `manage` | `204`, relations removed; `409 RESOURCE_NOT_EMPTY` while any Document without Source Deletion applied is bound; no force |

- A Source configuration whose `default_resource_id` names a deleted Resource
  leads to `RESOURCE_NOT_FOUND` at admission under the existing rules.
- Onboarding with a default Resource: the operator registers the Source and its
  credentials; the Source creates its Resource through the API; the operator
  then sets the returned `resource_id` as `default_resource_id` in the Source
  configuration (spec §2).
- When a Source is removed from configuration, its Resources keep their
  relations and Documents; moving the maintainer role is an operator procedure.

Changed on 2026-11-14 (ADR-0013): *Create* becomes a registration of the
Source's own key, which the Source may repeat, and returns no generated id;
`{id}` in the other rows is that key, and *List* returns the keys the caller's
Source registered. The default-Resource onboarding no longer waits for a
returned id. #114 fixes the endpoint's shape.

Built on 2026-11-18 by #114: the endpoints' current contract is the
[authorization guide](knowledge-platform-authorization-guide.md) §4.7, and the
full identifier's encoding is in its §4.6.

### 6.2 Relations

Deferred on 2026-11-13 by #113 until the first real provider: the allow-all
pilot provider has no `relation` record to write.

| Operation | Endpoint | Requires |
|---|---|---|
| Grant or remove a reader | `PUT` / `DELETE /v1/resources/{id}/readers/{user:… or client:…}` | `manage` |
| Grant or remove a contributor (deferred in v1, #55) | `PUT` / `DELETE /v1/resources/{id}/contributors/{source_id}` | `manage` |
| Read relations | `GET /v1/resources/{id}/relations` | `manage` |

- Writes are idempotent: a repeated `PUT` or a `DELETE` of an absent relation
  returns `200` with the current state and creates no change record.
- An effective write commits a `relation_change` and returns it
  (`change_id`, actor, operation, time). It applies to the next decision.
- Subject IDs are not validated; a mistyped ID grants access to nobody.
- The maintainer relation has no endpoint in v1.

### 6.3 Documents in a Resource

Rebind is built by
[#205](https://github.com/davidlinnnn/data-ingestion/issues/205) (split out of
#114 on 2026-11-14); its request names the new Resource by the Source's key.

Superseded on 2026-10-26 by #55: v1 offers only Rebind. List and Evict, the
listing exception, the scenario table and the spec amendment for a Document
without a binding are deferred, because in v1 a Resource holds only its
maintainer's Documents and no Document loses its binding. They stay here as the
starting point for the later additive change.

| Operation | Endpoint | Requires | Effect |
|---|---|---|---|
| List (deferred in v1) | `GET /v1/resources/{id}/documents` | `manage` | Catalog fields only: `document_uid`, `source_id`, `document_id`, `title`, placed time; never Source Metadata |
| Evict (deferred in v1) | `POST /v1/resources/{id}/documents/{document_uid}:evict` | `manage` | The Document's binding is removed; no processing request; disclosure stops on the E2 path; a change record names the Document |
| Rebind | `POST /v1/documents/{document_id}:rebind {resource_id}` | Caller is the Document's Source with `place` on the current and the new Resource | Binding moves; no processing request; the old Resource's disclosure stops on the E2 path; #55 schedules missing projection work |

The document listing is a deliberate exception to #31's rule that a Source sees
only its own Documents: a maintainer sees other Sources' catalog fields in its
own Resource because it must be able to evict. It is handed to #56's disclosure
list. Evict and rebind take the same per-Document row lock as finalization, so
neither can interleave with a finalization of the same Document.

| Situation | Outcome |
|---|---|
| Maintainer M granted Source S2 contributor on R; S2 placed a harmful Document D; M revokes S2, then evicts D | S2 can place nothing more; D leaves R and disclosure stops on the E2 path |
| M evicts D without revoking S2; S2's daily sync resubmits D with `resources: [R]` | D is placed into R again: eviction is not durable while S2 holds `place` (E3) |
| S2 wants evicted D in its own R2 | D has no current Resource, so S2 needs `place` on R2 only: rebind, or name `resources` on its next submission |
| S2's contributor grant on R was revoked; S2 wants to move D from R to R2 | Rejected (no `place` on R); S2 may still delete D, and M may evict it |
| M wants to read D | Denied: a maintainer is not a reader; M sees catalog fields only |

An evicted Document appears in status with `resource_id: null` and readiness
`not_ready`. Admission needs this amendment, handed to #31 and #96 (E3), only
once eviction is added; it is not needed in v1 (#55):

- Spec §3: `document.resource_id` may be null after eviction.
- Spec §6.1 rule 4: for an existing Document without a binding, item
  `resources` or the Source default is accepted and is not a
  `BINDING_CONFLICT`; neither present → `RESOURCE_REQUIRED`.
- Spec §6.1 rule 5: the placement check applies as for a new Document.
- If the item's result is `unchanged`, the binding is committed at declaration
  together with the result, because finalization never runs for it; otherwise
  it is committed at finalization step 6.

### 6.4 Examples

Illustrative; the host and response bodies belong to I-B.

Superseded on 2026-11-18 by #114: the current examples, for registering,
listing and deleting a Resource by its key, are in the
[authorization guide](knowledge-platform-authorization-guide.md) §4.7. The
examples below keep the 2026-10-26 shape.

```sh
# Create a Resource; the caller's Source becomes its maintainer
curl -X POST "$KP/v1/resources" -H "Authorization: Bearer $MANAGE_TOKEN" \
  -H 'Content-Type: application/json' -d '{"name": "rd / nlp"}'
# 201 {"resource_id": "res_01", "name": "rd / nlp", "change_id": "chg_…"}

# Grant a reader
curl -X PUT "$KP/v1/resources/res_01/readers/user:alice" \
  -H "Authorization: Bearer $MANAGE_TOKEN"
# 201 {"change_id": "chg_…"}; repeating it returns 200 with no change record

# Evict a Document placed by another Source (deferred in v1 by #55)
curl -X POST "$KP/v1/resources/res_01/documents/doc_9b2e…:evict" \
  -H "Authorization: Bearer $MANAGE_TOKEN"
# 200 {"change_id": "chg_…"}
```

## 7. Credentials

- The platform operator registers each credential in deployment configuration
  (format: #78) and delivers it out of band.
- A credential belongs to exactly one Source and holds `submit` and/or
  `manage_relations` (spec §2). Holding a credential grants nothing by itself;
  authority comes from the Source's relations.
- Decisions use `source:<id>`; admission records, decisions and change records
  also keep the credential ID.
- Rotation: a Source may hold several credentials; add the new one, switch,
  remove the old one. Removal revokes.
- Agent and consumer clients register the same way as `client:<id>`, with a
  delegate flag for acting on behalf of users.
- No mandatory expiry in the pilot. tSSO token verification and delegation
  proof belong to #56 and #76.

## 8. Initial parameters

Initial values, not SLOs; I-A revises them after measurement.

| Parameter | Initial value | Basis |
|---|---|---|
| `authz_timeout` | 500 ms | A same-cluster single-table PostgreSQL query is far below this; conservative bound (Q12) |
| Decision reuse maximum | 0 (no reuse) | Q11; #56 may raise it |
| `list_resources` page size | 1000 | Pilot readers see a handful of Resources; one page in practice |
| `gam_max_staleness` | open | G5, from GAM facts |
| GAM QPS requirement | 2 × admission item rate + search and read rate | G8; read rate from #88 and #76 |

Measured on 2026-11-13 by #113 ([readings](../validation/113/README.md)): the
allow-all provider's slowest p99, a full `list_resources` page over the authz
API at 32 calls at once, is 22 ms on one machine, so `authz_timeout` stays
500 ms.

## 9. GAM requirements list (for #86)

| # | Requirement | Why | Parameter or check |
|---|---|---|---|
| G1 | GAM can express or map the §3.1 model: `resource` with maintainer, reader; subjects user, source, client. `parent` inheritance, asked in the #31 checklist on #86, is no longer required in v1; nor, since #55 on 2026-10-26, is `contributor`, which a later additive change would add | Semantic-level compatibility | Compare against the schema file |
| G2 | Service identities (Source, client) can be subjects, not only tSSO users | Placement checks use the Source; delegation checks the client. Since 2026-11-14 placement asks GAM nothing (ADR-0013), so only the client remains | #31 checklist on #86 |
| G3 | A check distinguishes deny from error | Q2: an error must never read as deny or allow | p99 latency ≤ `authz_timeout` |
| G4 | Lists the Resources a subject can read (LookupResources or equivalent), paginated. Widened on 2026-11-14: LookupResources with cursor and limit, or CheckBulkPermissions over the platform's own Resource records; whether GAM limits or rate-limits either; how long a cursor stays valid | Search filtering; the Zanzibar paper defines no such API. LookupResources takes one object type, so the adapter makes one lookup per Source and drops keys the platform has no record of | Limit ≥ the largest number of Resources one user can read |
| G5 | Freshness: a freshness token (`at_least_as_fresh`) or fully consistent reads, or a documented maximum staleness. Added on 2026-11-14: which consistency GAM applies to check and lookup, and whether a caller can choose `fully_consistent` | Q11 revocation guarantee. The platform holds no token for relations a Source writes in GAM itself, so only the staleness bound or a fully consistent read can serve | `gam_max_staleness`; #56 decides what is acceptable |
| G6 | Path-1 writes made directly in GAM are attributable (who, when) and their audit is available to the platform | #53 Q12: authorization relations set by an authorized, attributable actor | — |
| G7 | Change feed (Watch or changelog) | Optional; needed only if PEPs reuse decisions, which v1 does not | — |
| G8 | Availability, SLA, outage behaviour, QPS limits | Authorization is an admission dependency; fail-closed on outage. Since 2026-11-14 admission's placement checks do not call GAM (ADR-0013); reads still depend on it | GAM QPS requirement (§8) |
| G9 | Delegation is one relation check for the user plus the platform's own delegate-registration check for the client | E1; GAM needs nothing beyond G2 | — |
| G10 | The project's objects are isolated from other projects (namespace) | Q7 | — |
| G11 | Tuple export and import | Migration between the built-in provider and GAM (#86 scope 4) | — |
| G12 | A platform-generated Resource ID can be registered as a GAM object with its initial maintainer | Who creates Resource objects under path 1; #31 expects the GAM administrator. **Superseded on 2026-11-14** (ADR-0013): the platform registers no object. Instead, given a Source's object type and read permission, the platform can check and list on the objects that Source already keeps in GAM under its own keys | — |
| G13 | (2026-11-14) The platform can define an object type and relations of its own in GAM | Where an application scope (§12) would be stored; not needed until §12 is adopted | — |
| G14 | (2026-11-14) The object type GAM uses for a tSSO user, and that the account id from the tSSO token is the object id unchanged | A user id that is not a valid object id makes every check an engine error | SpiceDB object id pattern, at most 1024 bytes |
| G15 | (2026-11-14) Whether any Source's schema in GAM uses caveats on the read permission | A conditional result is `deny` and is left out of lists; a Source relying on caveats would lose reads | — |
| G16 | (2026-11-15) What GAM does when a Source deletes an object and later creates one with the same id: whether relations or cached results of the old object can apply to the new one | A reused key exposes the Documents still bound to it (ADR-0013); the Source's obligation not to reuse a key rests on this | — |

## 10. Validation owners

| Check | Owner |
|---|---|
| Decision correctness: every permission, deny cases, delegation, `unavailable`, `list_resources` paging, revocation on the next call | Conformance suite of the first real provider, F-1 or #86 (moved from I-A on 2026-11-13 by #113) |
| Allow-all pilot provider: `resource_not_found`, `unavailable`, paging, refused outside pilot configuration; authz API rejects unregistered callers | I-A |
| Resource API permissions, `404`/`403`/`409`, idempotent writes, change records, rebind (evict deferred in v1, #55) | I-B |
| Admission `503 AUTHZ_UNAVAILABLE` and the two placement checks | #99 |
| Search filtering on `list_resources` | #76 with #55 |
| End-to-end time from a revocation or rebind commit (eviction deferred in v1) to no disclosure, including products | #56 (with #55 for products) |
| GAM G1–G16 | #86 |
| SpiceDB provider parity | F-1 |

## 11. Handoffs

| To | What |
|---|---|
| #31 / #96 | The spec §3 and §6.1 amendment of §6.3 (E3; deferred in v1 with eviction, #55), the Resource API endpoints of §6, the operator-only deny `reason` and the derivation of the other internal reasons (E4); #96 is blocked by I-A |
| #56 | Decision reuse maximum; delegation proof and the E1 rule; retention and disclosure of decisions, operator-only reasons and change records; the E2 disclosure stop after rebind (and eviction, deferred in v1 by #55) with its 1-minute and 10-minute initial targets; the maintainer document listing as a disclosure exception (§6.3; deferred in v1); the PEP evaluation order (§3.2); no per-Document reader exceptions in v1, so ADR-0007's precondition holds; the Q8 refinement of the path-3 reconsideration conditions. Since 2026-11-15 (ADR-0014): the cleanup time limit in place of the 1-minute block |
| #55 | Eviction, like rebind, removes a Document from its Resource's products; the handoff channel must carry it (E2). In v1 only rebind applies; #55 deferred eviction |
| #76 | `list_resources` for search, client registration and the E1 delegation rule, the `actor` field; search must not treat its index copy of `resource_id` as authority (E2) |
| #78 | authz API placement in the platform API deployment, authz schema in the admission database, serving read availability bounded by the platform API deployment and admission database (§4.3), credential configuration and the default-Resource onboarding order (§6.1), F-1 operational facts (§5.3) |
| #86 | G1–G16, the conformance suite, tuple format |
| #114 | (2026-11-14) Registration of the Source's own key in place of *Create*, and the Resource record's key (ADR-0013) |
| #204 | (2026-11-14) The code of the API review amendment: `503` for `unavailable`, the `list_resources` response, the shared `trace_id` handling, a health route, decision metrics and log fields, a test fake that pages |
| #205 | (2026-11-14) Rebind (§6.3), split out of #114; blocked by #126 and #114 |
| #96, #194 | (2026-11-14) A declared `resources` value is the Source's key, turned into the full identifier by #114's function; `trace_id` from the shared handling of #204 |
| #127 | (2026-11-14) The PEP rule of the API review amendment: no decision unless `200`, one repeat, `next_cursor` followed to the end, `traceparent` and `x-request-id` forwarded |
| #78 | (2026-11-14) A `preStop` delay and a surge-one, unavailable-zero rollout for the platform API; HTTP probes on the health route, since a TCP probe passes on the sidecar alone; scraping of the decision metrics; mesh retry and outlier settings for a `503` from the authz API |
| #87 | Aspects 1 (identity and delegation), 2 (access control, fail-closed), 11 (knowledge poisoning: contributor grants, `place` not inherited, eviction; in v1, after #55, only that a Source places solely into Resources it created) and 14 (decision and change records) |

## 12. Application scope: a direction, not adopted

Recorded on 2026-11-14 with the user. Nothing here is built or scheduled, and
no ticket is opened; this section is the record to start from when the need is
confirmed.

**Need.** Several agent applications may serve one Source's Documents to users,
and each application may be allowed only some of that Source's Resources. An
application is a concept of this platform: the Source keeps user-to-Resource
relations only (in GAM, per the 2026-11-14 amendment) and knows nothing of
applications.

**Rule.** A user reads a Resource through an application only when both hold:
the user may read the Resource, as today, and the application's scope covers
the Resource. This narrows E1, whose delegate registration covers every Resource
of the deployment. A client's own `reader` relations still play no part in a
delegated request.

| Point | Direction |
|---|---|
| Where the two halves meet | Inside the PDP. A PEP makes one call, `check(user, actor = client, read, resource)` or `list_resources` with the actor, and receives one Decision that names both. Either half unavailable makes the Decision `unavailable` |
| Default | Closed. An application with no scope reads nothing, and a newly registered Resource is covered only by a Source-wide grant |
| Grant levels | Every Resource of a Source, present and future; or named Resources |
| Who writes a grant | The Source, with its own credential, through the platform API (`manage`); each change is a `relation_change` record. The operator registers the client, as now (§7) |
| Store | GAM, if the platform can define an object type of its own there (G13); otherwise one table in the authz schema. No policy engine of the platform's own. A table would be an exception to the 2026-11-13 ruling against a PostgreSQL relation-table provider and needs the user's ruling |
| Precondition | Identity stage P1 (#87 F1): the application's identity is verified and the user's token is one the platform can verify. Until then `actor_verified` is false and a scope would limit nothing |
| No user present | Not opened for agent applications. A consumer that builds its own index reads under its own identity and enforces per user when it serves (#126, #127); that case is separate |

**Open.** For grants of named Resources, someone on the Source side decides each
one: a space attribute in the Source system, or an administration tool that
calls the API with the Source's credential.

**Steps when adopted**, in order:

1. Confirm identity stage P1 is in service.
2. Add the relation and the Source-wide grant to the model as model-2, and
   revise E1.
3. Add the grant and revoke endpoints.
4. Choose the store (G13).
5. Compute the intersection in `check` and `list_resources`.
6. Extend the conformance suite with the four combinations of the two halves.

**Evidence.** A survey of vendor documentation on 2026-11-14 found this
two-sided bound stated as a rule by Microsoft Graph (Selected permissions),
GitHub Apps, Snowflake, Databricks and RFC 9700 §2.3, and found that defaults
which were open when a scope or a user token was missing have since been changed
or carry warnings:
[application scope and user entitlement](../research/knowledge-platform-application-scope-csp-practices-2026-11-14.md).

## Sources

- #85 ticket and the #31 handoff comments on it (contract assumptions, Source
  as subject, Resource API operations, `409 RESOURCE_NOT_EMPTY`):
  <https://github.com/davidlinnnn/data-ingestion/issues/85>
- Admission design, Resource binding at admission:
  [knowledge-platform-admission.md](knowledge-platform-admission.md#resource-binding-at-admission-q31-q34-q35-q310a)
- PDP provisioning research (search and RAG products, external PDP patterns,
  AuthZEN 1.0):
  [knowledge-platform-pdp-modes-csp-practices-2026-10-26.md](../research/knowledge-platform-pdp-modes-csp-practices-2026-10-26.md)
- Application scope survey (delegated access as an intersection, defaults,
  search), 2026-11-14:
  [knowledge-platform-application-scope-csp-practices-2026-11-14.md](../research/knowledge-platform-application-scope-csp-practices-2026-11-14.md)
- Engine facts, checked 2026-10-23:
  - SpiceDB consistency and ZedTokens: <https://authzed.com/docs/spicedb/concepts/consistency>
  - SpiceDB datastores (PostgreSQL requirements): <https://authzed.com/docs/spicedb/concepts/datastores>
  - SpiceDB list endpoints at scale: <https://authzed.com/docs/spicedb/modeling/protecting-a-list-endpoint>
  - OpenFGA consistency (no snapshot token): <https://openfga.dev/docs/interacting/consistency>
  - OpenFGA search with permissions (ListObjects limits): <https://openfga.dev/docs/interacting/search-with-permissions>
  - Cedar (no relationship storage): <https://docs.cedarpolicy.com/overview/terminology.html>
  - OpenID AuthZEN Authorization API 1.0: <https://openid.net/specs/authorization-api-1_0.html>
  - Zanzibar, new enemy problem and zookies: <https://www.usenix.org/system/files/atc19-pang.pdf>
