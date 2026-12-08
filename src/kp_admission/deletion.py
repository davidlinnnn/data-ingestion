"""Source Deletion (admission spec §5.8, §8): the DELETE call applies the deletion in the
transaction that records it, and the enforce CronJob judges it enforced."""

import logging
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from kp_admission import gauges, handoff, handoff_declare, shown
from kp_admission.requests import ERROR_DOMAIN

# A queued request ended by the deletion: its stored state; a Source sees it `cancelled` (§5.5).
DOCUMENT_DELETED = {
    "domain": ERROR_DOMAIN,
    "reason": "DOCUMENT_DELETED",
    "message": "The document was deleted before its processing started.",
    "retryable": False,
    "metadata": {"cause": "source"},
}

_LIVE = "tenant_id = %s AND source_id = %s AND document_id = %s AND deleted_at IS NULL"

_INSERT = """
INSERT INTO request (request_id, tenant_id, kind, document_uid, state, initiator, priority,
                     trace_id)
VALUES (%s, %s, 'delete', %s, 'applied', 'source', 'normal', %s)
"""

# The Document's records, locked before the deletion's time is read (raise_document's order).
_RECORDS = """
SELECT 1 FROM handoff_record WHERE document_uid = %s
ORDER BY projection, document_uid, resource_id FOR UPDATE
"""

# One read of the database's clock, not now(): the transaction's start precedes its locks.
_APPLY = """
UPDATE document SET deleted_at = t.at, delete_request_id = %s, title = NULL, source_url = NULL,
                    metadata = NULL, readiness = 'deleting', readiness_since = t.at
FROM (SELECT clock_timestamp() AS at) t
WHERE document_uid = %s
RETURNING t.at
"""

# A row a dispatcher holds is being started: it runs on, and Canonical Acceptance discards its
# result (§8). Skipping it, not waiting, keeps the dispatcher's lock order from deadlocking.
_UNSTARTED = """
DELETE FROM outbox WHERE request_id IN (
    SELECT o.request_id FROM outbox o JOIN request r USING (request_id)
    WHERE r.document_uid = %s AND r.state = 'queued' AND o.dispatched_at IS NULL
    FOR UPDATE OF o SKIP LOCKED)
RETURNING request_id
"""

_END = """
UPDATE request SET state = 'failed', error = %s, terminal_at = now(), updated_at = now()
WHERE request_id = ANY(%s)
"""

# The generation deleted last, and whether it is still visible (§5.8, §11).
_DELETED = f"""
SELECT r.request_id, r.state, {shown.retained("r.terminal_at")}
FROM document d JOIN request r ON r.request_id = d.delete_request_id
WHERE d.tenant_id = %s AND d.source_id = %s AND d.document_id = %s
ORDER BY d.deleted_at DESC LIMIT 1
"""

log = logging.getLogger(__name__)


async def delete(
    conn: AsyncConnection, *, tenant_id: str, source_id: str, document_id: str, trace_id: str
) -> dict[str, Any] | None:
    """Source Deletion of the Source's Document `document_id` (§5.8): in one transaction a delete
    request is recorded `applied` (shown `processing`) with the projections its rows name (§5.5),
    the Document reads `deleting` with its catalog fields cleared, its process requests not
    shown final are recorded `cancelled` (§5.5), its handoff records are raised (§7.4), and its
    process requests not yet dispatched end `failed` with DOCUMENT_DELETED (the stored state; a
    Source sees `cancelled`). The deletion's time, its deleted_at and the `deleting` since, is
    the database's clock read once the Document and its records are locked, as a report reads
    its acknowledgement's: the two order as their transactions do (§5.5, #481). Without a
    current generation it returns the delete request of the one deleted last, in its state
    then, while that one is visible (§11), as a repeated call does; None otherwise."""
    params = (tenant_id, source_id, document_id)
    async with conn.transaction():
        # A statement of its own: one that waits for the lock reads rows as they were at its start.
        await conn.execute(f"SELECT 1 FROM document WHERE {_LIVE} FOR UPDATE", params)  # type: ignore[arg-type]
        cursor = await conn.execute(f"SELECT document_uid FROM document WHERE {_LIVE}", params)  # type: ignore[arg-type]
        if (live := await cursor.fetchone()) is None:
            row = await (await conn.execute(_DELETED, params)).fetchone()
            return _view(row[0], shown.deletion_state(row[1])) if row and row[2] else None
        uid, request_id = live[0], f"req_{uuid.uuid4().hex}"
        await conn.execute(_INSERT, (request_id, tenant_id, uid, trace_id))
        # shortcut: ordered while the database's clock does not step back between two
        # transactions that contend for a record, with one primary; order without a time (each
        # record's state at the deletion) when admission moves off PostgreSQL (#239).
        await conn.execute(_RECORDS, (uid,))
        [(deleted_at,)] = await (await conn.execute(_APPLY, (request_id, uid))).fetchall()
        # Before the raise: a cancelled request keeps its rows as they stand (§5.5).
        await shown.cancel(conn, uid, deleted_at)
        await handoff.raise_document(conn, uid, datetime.now(UTC))
        required = await shown.required(conn, tenant_id, source_id)
        holding = [h["projection"] for h in await handoff.holders(conn, uid, datetime.now(UTC))]
        names = shown.row_names(required, holding)
        await conn.execute(  # the names of its rows to come (§5.5)
            "UPDATE request SET projections = %s WHERE request_id = %s",
            (Jsonb([{"projection": p} for p in names]), request_id),
        )
        ended = [r for (r,) in await (await conn.execute(_UNSTARTED, (uid,))).fetchall()]
        await end_unstarted(conn, ended)
    log.info(
        "deletion applied",
        extra={"correlation": {"request_id": request_id, "document_uid": uid,
                               "requests_ended": len(ended), "projections": len(names)}},
    )  # fmt: skip
    return _view(request_id, "processing")


async def end_unstarted(conn: AsyncConnection, request_ids: list[str]) -> None:
    """Ends process requests of a deleted Document that no dispatcher started, failed with
    DOCUMENT_DELETED; their outbox rows are the caller's to delete."""
    if request_ids:
        await conn.execute(_END, (Jsonb(DOCUMENT_DELETED), request_ids))


def _view(request_id: str, state: str) -> dict[str, Any]:
    return {"request_id": request_id, "kind": "delete", "state": state}


async def enforce(conn: AsyncConnection, now: datetime, restore: int) -> Counter[str]:
    """One run of the enforcement judgment (§8) on an autocommit connection: each applied
    deletion becomes `enforced` once no handoff record of its Document, for any projection, is
    possibly held (§7.4), read with the Document locked as a confirmation locks it; the same
    transaction records the request's rows, which change no more (§5.5), its terminal_at and the
    Document's readiness `deleted`, all at the transaction's time. Records the
    kp_admission_deletions_unenforced gauge and returns how many deletions went each way:
    enforced or held. While `restore`, KP_HANDOFF_DECLARATIONS's, is above the restore the
    database applied, it judges none, clears the gauge's series, marks the run, and returns how
    many it left as suspended_restore, 0 included."""
    cursor = await conn.execute(
        "SELECT r.request_id, r.document_uid, d.deleted_at, r.projections FROM request r"
        " JOIN document d ON d.document_uid = r.document_uid"
        " WHERE r.kind = 'delete' AND r.state = 'applied' ORDER BY d.deleted_at"
    )
    applied = await cursor.fetchall()
    if await handoff_declare.restore_pending(conn, restore):
        log.warning(
            "enforcement judgment stopped: a declared restore is not applied",
            extra={"correlation": {"restore": restore, "deletions": len(applied)}},
        )
        # A finished run: its timestamp moves, and no reason is shown for what it did not judge.
        await gauges.record(conn, "enforce", {"kp_admission_deletions_unenforced": {}})
        return Counter({"suspended_restore": len(applied)})
    judged: Counter[str] = Counter()
    overdue: Counter[str] = Counter()
    for request_id, uid, applied_at, recorded in applied:
        async with conn.transaction():
            # A statement of its own: one that waits for the lock reads rows as of its start.
            await conn.execute("SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,))
            records = (await handoff.deletion_records(conn, [uid], now)).get(uid, [])
            holders = handoff.held(records)
            if not holders:
                names = [p["projection"] for p in recorded or []]
                rows = shown.deletion_rows(names, records)
                cursor = await conn.execute(
                    "UPDATE request SET state = 'enforced', terminal_at = now(),"
                    " updated_at = now(), projections = %s"
                    " WHERE request_id = %s AND state = 'applied'",
                    (Jsonb(rows), request_id),
                )
                judged_here = cursor.rowcount == 1  # 0: an overlapping run judged it first
                if judged_here:
                    await conn.execute(
                        "UPDATE document SET readiness = 'deleted', readiness_since = now()"
                        " WHERE document_uid = %s",
                        (uid,),
                    )
        if not holders:
            if not judged_here:
                continue
            judged["enforced"] += 1
            log.info(
                "deletion enforced",
                extra={"correlation": {"request_id": request_id, "document_uid": uid,
                                       "rows": len(rows)}},
            )  # fmt: skip
            continue
        judged["held"] += 1
        if now - applied_at > shown.DELETION_TARGET:
            # Counted once, by the first reason that holds: a silent projection, a reset, held.
            silent, reset = (any(h[k] for h in holders) for k in ("silent", "reset"))
            reason = "silent" if silent else "reset" if reset else "held"
            overdue[reason] += 1
            log.warning(  # the alert's cause: which projections still hold it
                "deletion past its target, still held",
                extra={"correlation": {"request_id": request_id, "document_uid": uid,
                                       "reason": reason,
                                       "held_by": sorted({h["projection"] for h in holders})}},
            )  # fmt: skip
    await gauges.record(
        conn,
        "enforce",
        {"kp_admission_deletions_unenforced": {r: float(overdue[r]) for r in REASONS}},
    )
    return judged


REASONS = ("held", "silent", "reset")
