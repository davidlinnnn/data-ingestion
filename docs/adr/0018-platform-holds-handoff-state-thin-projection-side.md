# Keep the handoff state on the platform and offer a Document again until the projection acknowledges it

The handoff between the platform and a projection is redesigned around one
record that the platform keeps: for each projection and each Document, the
revision the projection last acknowledged. A Document whose current revision
is not acknowledged is owed to that projection and is offered to it again.
The protocol as built puts that state, and the mechanisms that repair it, on
the projection's side: a registration and a numbered fact for every write, a
count and digest heartbeat, repair views, Builds with switch gates, and
recovery orders after a lost write. The user judged that side too thick.

This record states what was ruled. **The protocol that carries it out is not
designed and not simulated.** Until
[#408](https://github.com/davidlinnnn/data-ingestion/issues/408) lands, the
[admission specification](../design/knowledge-platform-admission-spec.md) §7.4
and the
[projection owner guide](../design/knowledge-platform-projection-owner-guide.md)
describe the protocol as built; each section this record replaces carries a
dated note.

**The goal**

- **The whole projection side is thin** (A1). That means the owner's code and
  the consumer SDK together. A mechanism moves to the platform or goes.
- **"Only once"** (A2) means: one processing of a Document at a time, a result
  equal to a single processing, and a repeated offer that costs one read. The
  one case left is a crash after the costly work and before the store write is
  durable; that work is done once more.
- **No broker** (A3). The platform keeps the state in its own database.
  [ADR-0009](0009-cursor-feed-change-discovery.md) stands.
- **What a Source sees does not change** (A4).
  [ADR-0017](0017-source-visible-status-states-confirmed-facts.md) is not
  reopened, and registration before a write stays.
- **The unit and the parallelism are the projection's.** The SDK hands
  Documents over one by one, each with its Resource. How many a projection
  works on at once, what its unit of work is, and whether it batches are its
  own choices.

**When something goes wrong**

- **An unacknowledged Document is offered again** (B4). The platform compares
  the Document's current revision with the projection's last status for it;
  the status report is the acknowledgement. The unit is the Document, not the
  event. The projection's own durable execution layer retries first; the
  platform's new offer is the path that remains when that fails.
- **No periodic check** (B1′). The acknowledgement is taken as what the
  projection's store holds. The platform does not ask the projection to list
  its store and does not compare a digest. A mismatch caused by a program
  error is repaired by fixing the program and declaring that everything be
  offered again.
- **The wait is registered by each projection** (B5). A projection registers
  how long the platform waits for an offered Document before it offers it
  again. A "still working" report keeps the wait from running out; only
  silence past the limit leads to a new offer.
- **A Document that never succeeds keeps being offered** (B6), at growing
  intervals and with an alert to the projection's team. There is no count
  limit. A Source sees what ADR-0017 says: the request stays `processing` and
  that projection's row shows `failed`, which is not a final answer.
- **A projection that does not pull holds back only what it holds** (B2). The
  Documents it still holds stay `deleting`; a Document it never held is judged
  as usual. The platform alerts.
- **A restore is declared by a person** (B3′), whether it is the platform's
  database or a projection's. Every acknowledgement of the affected projections
  is treated as lost and every Document is offered again. Until that ends,
  deletion judgments pause (a platform restore) or that projection's query
  side stays closed (a projection restore).

**Rebuilding and changing over**

- **The platform knows the projection, not its copies** (C0). It does not know
  how many copies of its data a projection holds. No call names a copy, and
  there is no switch, retention or retire call. An acknowledged removal means
  that every copy the team holds is cleared: a copy kept for going back is
  either kept cleared or dropped, as the team's obligation. The changeover and
  the way back are the team's own.
- **A projection may keep serving old data while it builds new data** (C1).
- **"Redo everything" is a declaration** (C6). A team declares it for its own
  projection. The platform offers every Document again, as bulk work. While it
  runs a Source sees no change and deletions are judged as usual. It serves a
  compatible change redone in place and the fill of a new copy. It is not the
  restore declaration, which treats acknowledgements as lost.
- **The platform records no approval and no validation evidence** of a method
  change (C4). Those stay the team's own process.
- **Order of offers** (C5): removals, then day-to-day changes, then bulk work.
  Bulk work never delays the first two and carries no promise of when it ends.

**A product made of several Documents**

The user's fact: a Resource holds many Documents and yields many Wiki pages,
and one Document may feed several pages.

- **Wiki acknowledges per run of a Resource** (D1): only when that run is
  wholly complete.
- **Each Document's report is true for that Document** (D1′). A Document is
  acknowledged only when the published pages reflect its current revision.
  The Documents a run wrote are acknowledged together when it completes. When
  one fails, the Wiki chooses between publishing the rest (it acknowledges
  them, reports the failed one `failed` and keeps its old content, D2) and
  holding the whole run (it acknowledges none). The contract does not choose.
  Acknowledging a Document that did not make it into the pages is never
  allowed.
- **A failing Document keeps its old content on the page** (D2). While a
  Document's new revision keeps failing, a page regenerated for another
  Document's change keeps the content of the revision the Wiki already holds,
  from the owner's own copy, and the Wiki's row for it stays `failed` or
  `waiting`. This never applies to a removed Document.
- **The platform does not know whether a projection batches** (D3). A Document
  waiting in the team's own queue shows `waiting`, which needs no report. The
  registered wait covers the batch window, or the team reports "still
  working". A removal does not wait for a batch.
- **Whether a Resource's pages change together** is the Wiki team's own choice
  (D4). The contract says nothing about it.

**What the owner team writes and deploys**

- **The SDK is a library** (E2): a Python library the team calls from its own
  Temporal activities. It brings no process to deploy; the team deploys only
  its own workers.
- **Several workers may pull at once** (E3). A Document is with one of them at
  a time, which the platform ensures; with no acknowledgement it is offered
  again after the registered wait (B5).
- **The platform knows the fill of a newly added projection** (E4) from the
  acknowledgements. The team does not report that a Source has been read.
- **The platform decides what a projection should have** (E5). It offers a
  projection only the Documents it should have, and offers the removal when
  the Source no longer wants the projection. The team does not read the
  Source's Knowledge Profile.

Decided by the user on 2026-12-05 and 2026-12-06, in a review of the handoff
recorded on #325
([goal](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7438958210),
[failures](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7440709650),
[rebuilding](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453006415),
[composite products](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453227368),
[the owner's side](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7453300075),
[closing rulings](https://github.com/davidlinnnn/data-ingestion/issues/325#issuecomment-7455489338)).
The user's reasons, in the user's words:

- On where the state lives: "我原本想像是平台要記這些狀態 … 如果跟 nats
  jetstream 貼近，應該是這個 message broker (or queue) 應該要有機制去防止多個
  worker 重複消費同個 task … 我認為改協定沒關係，只要是合理的設計都可以".
- On the protocol as built: "看起來現在已經實作的設計不能滿足我要的，而且
  projection 的邏輯太厚".
- On "only once": "我們要確保同件文件在 consumer 接走後不論如何只能被處理一次".
- On the unit: "我們應該只需要做到可以 feed document 單位給後面即可? batch
  任何的情境都由後面 projection layer 自行處理".
- On a periodic check of the store: "我認為複查不是一個好設計跟做法".
- On the wait: "就是 ack & ack wait 的概念 … 由 projection 登記".
- On Builds: "身為平台方我可以不干涉他的版本控制？".
- On a Resource's run: "做完的定義都是指，那次 Resource (KM space, or called
  bundle) 全部做完完成後，才會 ack 平台".
- On batching: "平台不需要知道背後 projection 批次與否的邏輯".
- On a failure inside a run: "如果有任一失敗，那就看 wiki 的邏輯是什麼".

## What this reverses

The canonical consumption design record
([#55](https://github.com/davidlinnnn/data-ingestion/issues/55)) is "DR" below.

- **DR C1 and A3**, as the only path: "the durable execution layer retries
  until success", with the platform never offering a change again. The
  execution layer's retry stays as the first path (B4).
- **DR G2** (the count and digest heartbeat), the heartbeat comparison, the
  repair view as the repair of a drifted mirror (**DR G5**), and the
  specification's sentence that a heartbeat is computed with no report of the
  Build in flight (B1′).
- **DR R-c**, its scope: any Build without liveness paused every enforcement
  judgment. Only the Documents the silent projection holds wait (B2).
- **DR G7 and K2**, on the owner's side: the recovery order after the admission
  database loses committed writes; and the start comparison of a projection
  whose own database was lost or restored
  ([#293](https://github.com/davidlinnnn/data-ingestion/issues/293)). Both are
  replaced by the declared restore (B3′).
  [#294](https://github.com/davidlinnnn/data-ingestion/issues/294) is no
  longer needed.
- **`PENDING_MAX`** as one platform-wide 30 minutes followed by the repair of a
  whole Build (B5), and as the bound on a batch window (D3).
- **The owner's 24-hour limit** on resending a report, after which the owner
  sends a repair view instead (B6 with B1′): a Document that does not succeed
  keeps being offered.
- **DR D2**, the Builds the platform manages: a new Build as a second feed
  consumer, the switch gates, `switch_seq`, `replaces`, retention, the
  platform's rollback and retirement, `approval_ref` and `evidence_ref`; with
  them the Build lifecycle as built
  ([#280](https://github.com/davidlinnnn/data-ingestion/issues/280)) and the
  read that lists a projection's Builds (#293) (C0, C4). "Deletion covers
  building and retained Builds" (DR §6) becomes the team's obligation.
- **DR B1 and review M7**, the owner's report that a Source's backfill is
  complete: the platform knows the fill from the acknowledgements (E4).
  Whether the backfill route that ADR-0017 point 6 kept is removed is #408's.
- **The owner reading the Source's Knowledge Profile** to learn whether its
  projection should hold a Document: the platform decides and offers (E5). DR
  D1 stands: a projection turned off for a Source removes what it wrote.
- **ADR-0017, point 7**: a Build switch no longer takes a row's answer away,
  because the platform sees no switch.
- **DR B5**, its letter: the revision written must equal the current one. A
  regenerated page may write again the content of the revision the Wiki
  already holds (D2). The check itself stays.
- **The open items of the owner guide's §12** and both questions of
  [#313](https://github.com/davidlinnnn/data-ingestion/issues/313) (which
  revision a key shared by several pages reports; whether a Document in retry
  keeps its old content) are answered by D1, D1′, D2 and D4.

What stands: ADR-0009 (the Change Feed, "a change may appear more than once",
"Parallelism belongs to that execution layer", no broker);
[ADR-0014](0014-removal-by-projection-cleanup.md); ADR-0017 apart from point
7; DR G1 and K1 (register before write); DR A3's order (narrowing first, bulk
work never ahead of daily updates), which C5 keeps; the part of DR D2 that
lets the old Build serve while the new one is built (C1). A **Build** stays
the owner's own term for one copy of its data
([CONTEXT.md](../../CONTEXT.md)); the handoff protocol no longer carries it.

## Consequences

- The platform cannot see a kept copy that the team's code forgot to clear of
  a removed Document, nor a changeover made before the new copy was filled.
  In the first case a Source is shown `deleted` while the kept copy still
  holds the content, and going back to that copy makes it findable again. The
  user was shown this cost of C0 and accepted it. Both cases are treated as
  B1′ treats any wrong acknowledgement: the program is fixed and everything is
  offered again. Making each copy visible to the platform later is an added
  field on the protocol.
- A wrong acknowledgement is found by people, not by the platform.
- A projection that never pulls again keeps the removals of the Documents it
  holds at `deleting` for as long as it is silent.
- Bulk work can wait behind removals and daily changes for as long as they
  keep arriving.
- [#341](https://github.com/davidlinnnn/data-ingestion/issues/341) and #294
  were written for the protocol as built and are closed.
  [#326](https://github.com/davidlinnnn/data-ingestion/issues/326) and #313
  are held until #408 opens the tickets that rewrite the guides.
  [#332](https://github.com/davidlinnnn/data-ingestion/issues/332) and
  [#334](https://github.com/davidlinnnn/data-ingestion/issues/334) each have
  one acceptance item that C0, B2 or B3′ contradicts and wait for #406.

## Decided by the main line, not by the user

These follow from the rulings but were not put to the user as questions. Each
is [#406](https://github.com/davidlinnnn/data-ingestion/issues/406)'s to
confirm or change.

1. The projection keeps no read position: the platform knows what is owed.
2. The projection side has no ledger and no counter of its own for the
   handoff.
3. With C6 and E4, the projection-side bootstrap and the pass over each Source
   have no use left.
4. An offer can serve as the registration before a write that A4 keeps.

## Open

- The protocol: its calls, the platform's records, how acknowledgements that
  arrive late, twice or out of order are ordered (the built protocol uses
  `fact_version`), the limits and the intervals between offers, and what
  offering everything again costs. None of it is designed or simulated; #406
  designs it and runs it on the
  [#55 simulator](../research/canonical-consumption-validation-2026-10-26/).
- How an offer relates to the Change Feed and its cursor (ADR-0009).
- What registration before a write (A4) looks like once the platform knows
  every offer it made.
- The owner's interface in the SDK
  ([#407](https://github.com/davidlinnnn/data-ingestion/issues/407)).

The mechanics are designed and simulated in
[#406](https://github.com/davidlinnnn/data-ingestion/issues/406) and written
into the specification in
[#408](https://github.com/davidlinnnn/data-ingestion/issues/408).
