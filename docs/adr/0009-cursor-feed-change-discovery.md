# No broker between the platform and its projections

No message broker sits between the platform and its projections. The handoff
state stays in the admission database, and a projection asks the platform API
for the Documents it is owed
([ADR-0018](0018-platform-holds-handoff-state-thin-projection-side.md), A3 and
F3). A projection's parallelism belongs to its own execution layer: several of
its workers may pull at once, and the platform hands a Document to one of them
at a time (ADR-0018, E3).

A broker such as NATS JetStream was considered and deferred, not rejected. It
would replace the projections' pulling with pushed messages, which costs little
at this load. It does not remove the platform's records: the authoritative
facts commit in PostgreSQL, so publishing them needs an outbox and a relay
beside them, and the answer before a write, the `deleted` judgment, a Source's
rows and "only the latest target" still read the records; a broker could take
over the dispatch only (the answer the user accepted, ADR-0018). It adds a
second access-control surface, because a message's identities reveal that a
Document exists in a Resource. Its strongest feature, a durable consumer shared
by many workers, duplicates what the execution layer already provides for work
that runs for minutes to hours (distribution, redelivery, a visible backlog).
Throughput is not a reason either: the near-term target of 10,000 document
updates a day averages 0.12 a second, and the enterprise horizon of 100,000 a
day averages about 1.2 and peaks around 12. These are estimates, not
measurements, expected to sit far below what one PostgreSQL primary handles;
[#88](https://github.com/davidlinnnn/data-ingestion/issues/88) measures them.
The costs that grow with volume are processing and vector storage, which a
broker does not change.

Revisit when at least one trigger holds and a named operator runs the cluster:
measured handoff traffic becomes a primary load on the admission database;
consumers sit outside the platform's network or trust boundary, need
cross-region replication, can only subscribe to a broker, or cannot run a
durable execution layer; producers or consumers from a second domain need a
shared event backbone (more projections pulling from the platform do not
count); or a company mandate requires one. A managed broker service satisfies
the operator requirement but is not itself a trigger. Lower latency is not a
trigger either.

Decided on 2026-10-22 during the
[publication grilling](https://github.com/davidlinnnn/data-ingestion/issues/55)
together with a cursor feed, which was removed on 2026-12-07 (#415); this
record keeps the decision against a broker
([its last full text](https://github.com/davidlinnnn/data-ingestion/blob/bf0999dcfb59eda31f7a2226ed5af3d0b4ec628a/docs/adr/0009-cursor-feed-change-discovery.md),
and the [independent review](../research/change-feed-alternatives-2026-11-19/README.md)
of 2026-11-19). It follows the
[admission outbox decision](https://github.com/davidlinnnn/data-ingestion/issues/31)
that rejected a separate broker for dispatch.
