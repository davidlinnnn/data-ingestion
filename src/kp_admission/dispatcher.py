"""The dispatcher (admission spec §9): starts the canonical workflow of each due outbox row. Run
at least two; they claim rows with FOR UPDATE SKIP LOCKED, so none waits for a row another
holds."""

import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from prometheus_client import Counter
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from temporalio.client import Client
from temporalio.common import (
    Priority,
    SearchAttributeKey,
    SearchAttributePair,
    TypedSearchAttributes,
    WorkflowIDReusePolicy,
)
from temporalio.exceptions import WorkflowAlreadyStartedError

from kp_admission import adoption, deletion, gauges
from kp_admission.requests import end_withdrawn, main_media_type

# Start contract, mirrored by the workers (#207): add optional fields only; see workflow_start.json.
# The queues of a version that declares none (#343).
QUEUES = ("orchestration", "inference", "vlm", "summary", "d3")
SEARCH_ATTRIBUTES = {
    "document_uid": SearchAttributeKey.for_keyword("DocumentUid"),
    "source_revision_id": SearchAttributeKey.for_keyword("SourceRevisionId"),
    "trace_id": SearchAttributeKey.for_keyword("TraceId"),
}


def workflow_type(profile_id: str) -> str:
    """The canonical workflow of a Processing Profile version is its family's: `markdown` for
    `markdown@1` (#343)."""
    return profile_id.split("@")[0]


def deployment_name(profile_id: str) -> str:
    """The Worker Deployment of a Processing Profile version: `paper-pdf-2` for `paper-pdf@2`."""
    return profile_id.replace("@", "-")


def task_queue(profile_id: str, queue: str = "orchestration") -> str:
    """A task queue of a Processing Profile version, `paper-pdf-2.orchestration`."""
    return f"{deployment_name(profile_id)}.{queue}"


def priority(admission_priority: str) -> Priority:
    """Admission priority low waits behind normal; Temporal priority keys run 1 (first) to 5."""
    return Priority(priority_key=4 if admission_priority == "low" else 2)


StartWorkflow = Callable[[dict[str, Any]], Awaitable[str]]
"""Starts the workflow of a §10 start input with workflow ID = its request_id and returns its run
ID, or that of the run under that ID when one exists already; raises when it cannot tell that it
started."""

# Provisional until the cluster-tier Temporal outage run (§13).
BACKOFF_CAP_S = 60
# In-flight budgets, unmeasured until the cluster-tier capacity runs (§13): one Source may hold
# the whole PROD burst, 500 documents (#88), and two Sources may at once. Per-Source overrides
# wait for Source configuration (#78).
IN_FLIGHT = 1000
PER_SOURCE = 500

# The requests the budgets count, by Source; the claim and the api's gauge share it.
_IN_FLIGHT = """
in_flight AS (
    SELECT d.tenant_id, d.source_id, count(*) AS n
    FROM request r
    JOIN outbox o ON o.request_id = r.request_id
    JOIN document d ON d.document_uid = r.document_uid
    WHERE r.kind = 'process' AND r.state IN ('queued', 'processing')
      AND o.dispatched_at IS NOT NULL
    GROUP BY d.tenant_id, d.source_id
)"""

# Its columns are the §10 start input, in order.
# shortcut: dispatchers that claim at once can each take a budget's last place, so a budget can
# be exceeded by one per extra dispatcher; take an advisory lock once a budget is a hard limit.
_CLAIM = f"""
WITH {_IN_FLIGHT}
SELECT r.request_id, r.document_uid, r.source_revision_id, s.files, r.adopted_version,
       r.adoption_sequence, r.initiator, r.priority, r.trace_id, d.deleted_at IS NOT NULL AS deleted
FROM outbox o
JOIN request r ON r.request_id = o.request_id
JOIN source_revision s ON s.source_revision_id = r.source_revision_id
JOIN document d ON d.document_uid = r.document_uid
LEFT JOIN in_flight f ON f.tenant_id = d.tenant_id AND f.source_id = d.source_id
WHERE o.dispatched_at IS NULL AND o.available_at <= now()
  AND coalesce(f.n, 0) < %(per_source)s
  AND (SELECT coalesce(sum(n), 0) FROM in_flight) < %(in_flight)s
ORDER BY r.priority = 'low', coalesce(f.n, 0), o.available_at
LIMIT 1
FOR UPDATE OF o SKIP LOCKED
"""

_DISPATCHED = """
UPDATE outbox SET attempts = attempts + 1, dispatched_at = now() WHERE request_id = %s
"""

# Its run is the current attempt, whose status reports count from here (#97).
_ATTEMPT = """
UPDATE request SET attempt_id = %s, last_report = NULL, reported_at = NULL WHERE request_id = %s
"""

# clock_timestamp(), not now(): the backoff starts when the start failed, not when the
# transaction began, which can be rpc_timeout earlier. 2 ^ attempts overflows past 1023.
_RETRY = """
UPDATE outbox SET attempts = attempts + 1,
                  available_at = clock_timestamp()
                                 + least(%s, 2 ^ least(attempts, 30)) * interval '1 second'
WHERE request_id = %s
"""

# A failed start moves available_at, so each row cycles through the backoff in an outage and
# the wait counts from the request's creation instead.
# shortcut: a redispatched request counts from when the reconciler put it back, which a failed
# start also moves; keep a due-since time on the row if an outage after a redispatch must show.
_BACKLOG = f"""
WITH {_IN_FLIGHT}
SELECT count(*),
       coalesce(extract(epoch FROM now() - min(CASE WHEN o.redispatch_reason IS NULL
                                               THEN r.created_at ELSE o.available_at END)), 0),
       (SELECT coalesce(sum(n), 0) FROM in_flight)
FROM outbox o JOIN request r ON r.request_id = o.request_id
WHERE o.dispatched_at IS NULL
"""

log = logging.getLogger(__name__)

# Temporal's client metrics count RPCs, not these: a start that finds its run already started
# is a dispatch here, and the two ends start nothing.
OUTCOMES = ("dispatched", "start_failed", "document_deleted", "version_withdrawn")
DISPATCHES = Counter(
    "kp_admission_dispatches",
    "Due requests this dispatcher took, by outcome: dispatched (its workflow started, or was"
    " running already), start_failed (it waits and retries), document_deleted or"
    " version_withdrawn (it ended without a start)",
    ["outcome"],
)


async def dispatch_due(
    conn: AsyncConnection,
    start: StartWorkflow,
    *,
    in_flight: int = IN_FLIGHT,
    per_source: int = PER_SOURCE,
) -> int:
    """Starts the workflow of each due outbox row, in one transaction per row on an autocommit
    connection, while fewer than in_flight dispatched requests, and fewer than per_source of the
    row's Source, are still queued or processing; a request leaves the budgets when its outcome is
    recorded. Normal priority goes first; then the Source with the fewest requests in flight, so
    Sources take turns; then the oldest row. A request whose version is withdrawn for its media
    type is not started: it ends failed with VERSION_WITHDRAWN (#98) and leaves the outbox.
    Returns how many rows it recorded as dispatched. It
    stops at the first start that fails: that row is due again 1, 2, 4, … seconds after its 1st,
    2nd, 3rd, … failure, at most BACKOFF_CAP_S, and the others keep their place."""
    budgets = {"in_flight": in_flight, "per_source": per_source}
    dispatched = 0
    while True:
        async with conn.transaction():
            cursor = conn.cursor(row_factory=dict_row)
            start_input = await (await cursor.execute(_CLAIM, budgets)).fetchone()
            if start_input is None:
                return dispatched
            request_id = start_input["request_id"]
            if start_input.pop("deleted"):
                # The deletion skipped this row while a dispatcher held it (deletion._UNSTARTED),
                # and that start failed: nothing of a deleted Document starts (§8).
                await deletion.end_unstarted(conn, [request_id])
                await conn.execute("DELETE FROM outbox WHERE request_id = %s", (request_id,))
                log.info("request %s of a deleted Document ended", request_id)
                DISPATCHES.labels("document_deleted").inc()
                continue
            media_type = main_media_type(start_input["files"])
            if start_input["adopted_version"] in await adoption.withdrawn(conn, media_type):
                # Its result would be discarded (#251): it ends, and the scan reruns it at once.
                # This locks the Document after the outbox row, against the order of §3; a
                # deletion skips a held outbox row (deletion._UNSTARTED), so neither waits.
                await end_withdrawn(conn, request_id)
                await conn.execute("DELETE FROM outbox WHERE request_id = %s", (request_id,))
                log.info("request %s of a withdrawn version ended", request_id)
                DISPATCHES.labels("version_withdrawn").inc()
                continue
            try:
                run_id = await start(start_input)
            except Exception:
                log.warning("starting %s failed; it waits and retries", request_id, exc_info=True)
                await conn.execute(_RETRY, (BACKOFF_CAP_S, request_id))
                DISPATCHES.labels("start_failed").inc()
                return dispatched  # Temporal is likely down: the next row would fail too
            await conn.execute(_DISPATCHED, (request_id,))
            await conn.execute(_ATTEMPT, (run_id, request_id))
        dispatched += 1
        DISPATCHES.labels("dispatched").inc()


async def observe(conn: AsyncConnection) -> None:
    """Sets the dispatch gauges (kp_admission.gauges) from the database: the requests not
    dispatched, how long the oldest of them has waited, and the requests the global in-flight
    budget counts."""
    awaiting, oldest, in_flight = await (await conn.execute(_BACKLOG)).fetchone()  # type: ignore[misc]
    gauges.GAUGES["kp_admission_requests_awaiting_dispatch"].set(awaiting)
    gauges.GAUGES["kp_admission_requests_awaiting_dispatch_oldest_seconds"].set(oldest)
    gauges.GAUGES["kp_admission_requests_in_flight"].set(in_flight)


def temporal_start(
    client: Client,
    task_queue: Callable[[str], str],
    rpc_timeout: timedelta = timedelta(seconds=10),
) -> StartWorkflow:
    """The StartWorkflow of the canonical workflow, workflow_type(adopted_version), on `client`,
    with REJECT_DUPLICATE, on the task queue task_queue(adopted_version), giving up after
    rpc_timeout."""

    async def start(start_input: dict[str, Any]) -> str:
        try:
            handle = await client.start_workflow(
                workflow_type(start_input["adopted_version"]),
                start_input,
                id=start_input["request_id"],
                task_queue=task_queue(start_input["adopted_version"]),
                priority=priority(start_input["priority"]),
                search_attributes=TypedSearchAttributes(
                    [
                        SearchAttributePair(key, start_input[field])
                        for field, key in SEARCH_ATTRIBUTES.items()
                    ]
                ),
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                rpc_timeout=rpc_timeout,
            )
        except WorkflowAlreadyStartedError as started:
            if started.run_id:
                return started.run_id
            handle = client.get_workflow_handle(start_input["request_id"])
            return (await handle.describe(rpc_timeout=rpc_timeout)).run_id
        assert handle.first_execution_run_id
        return handle.first_execution_run_id

    return start
