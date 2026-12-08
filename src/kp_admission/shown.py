"""What a Source is shown of a request (#332, #334, admission spec §5.5, §7.2), and when a `process`
request is recorded final. `requests` projects stored process request rows to what a Source
sees: its state and phase, derived from the stored state, the projections' rows, read from the
handoff records (handoff.rows), and its error; `state` alone gives a batch item's. `deletions`
does the same for delete requests. It imports only handoff, so requests can use it."""

import logging
from collections import Counter as Counts
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, LiteralString

from prometheus_client import Counter
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from kp_admission import handoff

# A platform failure's message can be an exception's text, which a Source does not see.
PLATFORM_FAILURE = "Processing failed for a platform reason; the platform owner is alerted."
STALLED = "Not finished within the time limit; the platform owner is alerted."
# A row the platform stopped offering (#479), and the request it fails.
STOPPED_FAILURE = (
    "Processing failed for a platform reason; the platform stopped retrying and the platform"
    " owner is alerted."
)
RETRIES_EXHAUSTED = (
    "A required projection failed and the platform stopped offering it this Document; see"
    " projections."
)
ERROR_DOMAIN = "admission.knowledge-platform"
# The cleanup target of §8 and §11, provisional until #99.
DELETION_TARGET = timedelta(minutes=10)

final_total = Counter(
    "kp_admission_requests_final_total",
    "process requests whose shown state was recorded final, by that state and where; counted"
    " only by the process that records it (#332, spec §9)",
    ["state", "point"],
)
log = logging.getLogger(__name__)
# Where a request is recorded final, as the count and the log name it.
Point = Literal["canonical_end", "recompute", "scan", "deletion"]


async def requests(
    conn: AsyncConnection,
    stored: Sequence[Mapping[str, Any]],
    now: datetime,
) -> list[dict[str, Any]]:
    """What a Source is shown of each stored process request (§5.5): its `state`, `phase`,
    `terminal_at`, `projections` and `error`, the rows of all of them read at once
    (handoff.rows). Each of `stored` holds the request's columns `state`, `error`,
    `terminal_at`, `final_state`, `final_at`, `projections`, `document_uid` and
    `source_revision_id`, `required`, the projections its Source's profile names, and
    `deadline`, canonical processing's (§7.2): an active request past it shows
    PROGRESS_STALLED."""
    phases = [state(s["state"], s["final_state"], s["projections"] is not None) for s in stored]
    waiting = [s for s, (_, phase) in zip(stored, phases, strict=True) if phase == "projections"]
    names = [
        [p["projection"] for p in s["projections"] if p["projection"] in s["required"]]
        for s in waiting
    ]
    facts = await handoff.rows(
        conn,
        [
            (s["document_uid"], s["source_revision_id"], n)
            for s, n in zip(waiting, names, strict=True)
        ],
        now,
    )
    rows = iter(facts)
    shown = []
    for s, (shown_state, phase) in zip(stored, phases, strict=True):
        recorded, final_at, final_state = s["projections"], s["final_at"], s["final_state"]
        deadline = s["deadline"]
        if phase == "projections":
            projections = [_row(f) for f in next(rows)]
        else:
            # A row recorded before the field existed has no take recorded (§13).
            projections = [{"taken_at": None} | r for r in recorded or []] if final_state else []
        error = _request_error(s["state"], shown_state, s["error"], final_at, recorded)
        if (shown_state == "queued" or phase == "canonical") and deadline and deadline < now:
            error = _stalled(deadline)
        # One that ended before #332 has neither, and shows its stored terminal_at.
        ended = final_at if final_state or recorded is not None else s["terminal_at"]
        shown.append({
            "state": shown_state, "phase": phase, "terminal_at": ended,
            "projections": projections, "error": error,
        })  # fmt: skip
    return shown


def retained(terminal_at: LiteralString) -> LiteralString:
    """SQL: a request or deleted generation still visible (§11) by the column `terminal_at`: not
    ended, or ended within 30 days. A delete request's terminal_at is its judgment (§8)."""
    return f"({terminal_at} IS NULL OR {terminal_at} > now() - interval '30 days')"


async def required(conn: AsyncConnection, tenant_id: str, source_id: str) -> list[str]:
    """The Source's required projections, in its Knowledge Profile's order: each counts from the
    profile change that adds it (§7.1)."""
    cursor = await conn.execute(
        "SELECT projections FROM source WHERE tenant_id = %s AND source_id = %s",
        (tenant_id, source_id),
    )
    row = await cursor.fetchone()
    return list(row[0]) if row else []


def deletion_state(stored: str | None) -> Literal["processing", "succeeded"]:
    """The state a Source is shown of a delete request's stored one: `succeeded` once judged
    (`enforced`, as every image records it), else `processing` (§8)."""
    return "succeeded" if stored == "enforced" else "processing"


def row_names(first: Sequence[str], others: Iterable[str]) -> list[str]:
    """A delete request's row names (§5.5): `first` in its order, then the others in name order."""
    return [*first, *sorted(set(others) - set(first))]


async def deletions(
    conn: AsyncConnection, stored: Sequence[Mapping[str, Any]], now: datetime
) -> list[dict[str, Any]]:
    """What a Source is shown of each stored delete request (§5.5): `state`, `processing` until
    the judgment (the stored `enforced`, §8) and `succeeded` from it, `phase` (none),
    `terminal_at`, `projections` and `error`: DELETION_STALLED from DELETION_TARGET after the
    deletion until the judgment, the condition of the kp_admission_deletions_unenforced gauge
    (§8 Alerting). Each of `stored` holds `document_uid`, `state`,
    `terminal_at`, `projections` (the names recorded at the deletion, the rows recorded at the
    judgment) and `deleted_at`. The rows of those not judged are read from the handoff records
    of all of them at once; a judged one shows its recorded rows, which change no more."""
    open_ = [s["document_uid"] for s in stored if deletion_state(s["state"]) == "processing"]
    records = await handoff.deletion_records(conn, open_, now) if open_ else {}
    shown = []
    for s in stored:
        names = [p["projection"] for p in s["projections"] or []]
        state = deletion_state(s["state"])
        if state == "succeeded":  # one an earlier image judged recorded only the names
            rows = [{"projection": p, "state": "removed"} for p in names]
            ended = s["terminal_at"]
        else:
            rows = deletion_rows(names, records.get(s["document_uid"], []))
            ended = None
        deadline = s["deleted_at"] + DELETION_TARGET
        error = _stalled(deadline, "DELETION_STALLED") if not ended and deadline < now else None
        shown.append({"state": state, "phase": None, "terminal_at": ended, "projections": rows,
                      "error": error})  # fmt: skip
    return shown


def deletion_rows(
    recorded: Sequence[str], records: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """A delete request's rows (§5.5): the projections recorded at the deletion, then any other
    with a record in `records` (handoff.deletion_records) in name order; `waiting` while any of
    its records is possibly held, else `removed`."""
    holding: dict[str, bool] = {}
    for r in records:
        holding[r["projection"]] = holding.get(r["projection"], False) or r["held"]
    return [
        {"projection": p, "state": "waiting" if holding.get(p) else "removed"}
        for p in row_names(recorded, holding)
    ]


def needs_action(shown: Mapping[str, Any]) -> bool:
    """§5.7's needs_source_action of a request as `requests` shows it: its own error, or one of
    its rows', has the cause `source`."""
    errors = [shown["error"], *(row["error"] for row in shown["projections"])]
    return any((e and (e.get("metadata") or {}).get("cause")) == "source" for e in errors)


def state(stored: str, final_state: str | None, recorded: bool) -> tuple[str, str | None]:
    """§5.5's table: (state, phase). `recorded`: the request's projections were recorded at its
    canonical success; a request that ended before #332 has none and shows its stored state."""
    if final_state:
        return final_state, None
    if stored == "processing":
        return "processing", "canonical"
    if stored == "succeeded" and recorded:
        return "processing", "projections"
    return stored, None


def _request_error(
    stored: str,
    state: str,
    error: dict[str, Any] | None,
    final_at: datetime | None,
    recorded: Sequence[Mapping[str, Any]] | None,
) -> dict[str, Any] | None:
    """The request's own `error` (§5.5 Errors): a failure of canonical processing as reported,
    with PLATFORM_FAILURE as the message unless its cause is the source; after canonical
    success, PROJECTION_RETRIES_EXHAUSTED when a recorded row is `failed` (only a stopped row
    settles so, #479), else NO_CANONICAL_REVISION (it formed none, and recorded no rows); none
    for a cancelled or succeeded request."""
    if state != "failed":
        return None
    if stored == "succeeded":
        stopped = any(row["state"] == "failed" for row in recorded or [])
        reason, message = (
            ("PROJECTION_RETRIES_EXHAUSTED", RETRIES_EXHAUSTED)
            if stopped
            else ("NO_CANONICAL_REVISION", PLATFORM_FAILURE)
        )
        return {
            "domain": ERROR_DOMAIN, "reason": reason, "message": message, "retryable": False,
            "metadata": {"cause": "platform"}, "occurred_at": _iso(final_at),
        }  # fmt: skip
    return platform_message(error)


def platform_message(error: dict[str, Any] | None) -> dict[str, Any] | None:
    """An error block as a Source sees it: PLATFORM_FAILURE as the message unless its cause is
    the source."""
    if error is None or (error.get("metadata") or {}).get("cause") == "source":
        return error
    return error | {"message": PLATFORM_FAILURE}


async def _rows(
    conn: AsyncConnection,
    document_uid: str,
    source_revision_id: str,
    recorded: Sequence[dict[str, Any]],
    required: Sequence[str],
    now: datetime,
) -> list[dict[str, Any]]:
    """The rows of a request not final yet: one per recorded projection the Source's Knowledge
    Profile still requires, as a Source is shown them."""
    names = [p["projection"] for p in recorded if p["projection"] in required]
    [facts] = await handoff.rows(conn, [(document_uid, source_revision_id, names)], now)
    return [_row(f) for f in facts]


def _row(f: handoff.RowFacts) -> dict[str, Any]:
    error = None
    if f.state in ("skipped", "failed"):
        error = f.error and _error(f.error, f.reported_at)  # an old image's skip stored none
        if error and f.stopped:  # final: the platform offers it no more (#479)
            cause = error["metadata"].get("cause")
            error["retryable"] = False
            error["message"] = error["message"] if cause == "source" else STOPPED_FAILURE
    elif f.stalled_at:
        error = _stalled(f.stalled_at)
    return {"projection": f.projection, "state": f.state, "error": error,
            "taken_at": _iso(f.taken_at), "details": f.details}  # fmt: skip


def _stalled(deadline: datetime, reason: str = "PROGRESS_STALLED") -> dict[str, Any]:
    """A stall (§7.2, §12): PROGRESS_STALLED or DELETION_STALLED, at the deadline that passed."""
    return {
        "domain": ERROR_DOMAIN, "reason": reason, "message": STALLED,
        "retryable": False, "metadata": {"cause": "platform"}, "occurred_at": _iso(deadline),
    }  # fmt: skip


def _error(block: dict[str, Any], occurred_at: datetime | None) -> dict[str, Any]:
    """The six fields of a projection's error block a Source may read (§5.5): the reporter's
    message only when the cause is the source, and as `occurred_at` the platform's time."""
    cause = (block.get("metadata") or {}).get("cause")
    return {
        "domain": block.get("domain"),
        "reason": block.get("reason"),
        "message": block.get("message") if cause == "source" else PLATFORM_FAILURE,
        "retryable": block.get("retryable"),
        "metadata": {"cause": cause} if cause else {},
        "occurred_at": _iso(occurred_at),
    }


def _iso(at: datetime | None) -> str | None:
    return at and at.astimezone(UTC).isoformat().replace("+00:00", "Z")


# The Document's requests not shown final, locked after the Document (§3's order): `_SETTLE`
# those waiting for projections (its predicate is index request_unsettled's), `_CANCEL` those
# and the active ones. `formed`: its success formed a Canonical Revision (index
# canonical_revision_by_request).
_OPEN = """
SELECT r.request_id, r.state, r.source_revision_id, r.projections, r.terminal_at,
       coalesce(s.projections, '{}') AS required, d.deleted_at,
       EXISTS (SELECT 1 FROM canonical_revision c WHERE c.request_id = r.request_id) AS formed
FROM request r JOIN document d ON d.document_uid = r.document_uid
LEFT JOIN source s ON s.tenant_id = d.tenant_id AND s.source_id = d.source_id
WHERE r.document_uid = %s AND r.kind = 'process' AND r.final_state IS NULL AND {states}
ORDER BY r.request_id
FOR UPDATE OF r
"""
_SETTLE = _OPEN.replace("{states}", "r.state = 'succeeded' AND r.projections IS NOT NULL")
_CANCEL = _OPEN.replace(
    "{states}",
    "(r.state IN ('queued', 'processing')"
    " OR (r.state = 'succeeded' AND r.projections IS NOT NULL))",
)


async def settle(conn: AsyncConnection, document_uid: str, now: datetime, point: Point) -> int:
    """Settles each of the Document's requests waiting for projections whose rows are all final
    (§5.5 Settling): records `now` and the rows as shown, which change no more, and the state:
    `failed` when a row is a stopped `failed` (#479), else `succeeded`.
    Two cases come first. A request of a Document whose deletion is recorded (by an image
    without `cancel`, §13) is recorded `cancelled` at the deletion, with no rows. A
    success that formed no Canonical Revision is recorded `failed` at its end, with no rows.
    Then it drops from the recorded projections each one the Source's profile no longer names:
    a profile change of this image drops them itself (knowledge_profile.set_profile, which waits
    for a canonical end in flight), one an earlier image made drops none (during the rollout or
    a rollback): this is for that, and catches it only if a settle runs before the name is
    added back. The caller holds the Document's lock, in its transaction.
    `point` names the caller, for the count and the log. Returns how many it recorded."""
    cursor = conn.cursor(row_factory=dict_row)
    settled = 0
    for r in await (await cursor.execute(_SETTLE, (document_uid,))).fetchall():
        # Deleted by an image without cancel (§13). No rows: those of the deletion's moment
        # cannot be read back, as an acknowledged removal clears what was served.
        if r["deleted_at"]:
            await _final(conn, r["request_id"], document_uid, "cancelled", r["deleted_at"],
                         [], point)  # fmt: skip
            settled += 1
            continue
        if not r["formed"]:
            await _final(conn, r["request_id"], document_uid, "failed",
                         r["terminal_at"] or now, [], point)  # fmt: skip
            settled += 1
            continue
        live = [p for p in r["projections"] if p["projection"] in r["required"]]
        if live != r["projections"]:  # dropped by an earlier image's profile change
            await conn.execute(
                "UPDATE request SET projections = %s, updated_at = now() WHERE request_id = %s",
                (Jsonb(live), r["request_id"]),
            )
        names = [p["projection"] for p in live]
        [facts] = await handoff.rows(conn, [(document_uid, r["source_revision_id"], names)], now)
        if not all(f.state in ("served", "skipped") or f.stopped for f in facts):
            continue
        ended = "failed" if any(f.stopped for f in facts) else "succeeded"
        await _final(conn, r["request_id"], document_uid, ended, now, [_row(f) for f in facts],
                     point)  # fmt: skip
        settled += 1
    return settled


async def cancel(conn: AsyncConnection, document_uid: str, now: datetime) -> int:
    """Records `cancelled` at `now`, the deletion's time, for each of the Document's requests not
    shown final, in the transaction that records its deletion (§5.5, §8), before its records are
    raised: one waiting for projections keeps its rows as they stand. Returns how many."""
    cursor = conn.cursor(row_factory=dict_row)
    found = await (await cursor.execute(_CANCEL, (document_uid,))).fetchall()
    for r in found:
        shown = r["projections"]
        if shown is not None:
            shown = await _rows(
                conn, document_uid, r["source_revision_id"], shown, r["required"], now
            )
        await _final(conn, r["request_id"], document_uid, "cancelled", now, shown, "deletion")
    return len(found)


async def _final(
    conn: AsyncConnection,
    request_id: str,
    document_uid: str,
    state: str,
    at: datetime,
    shown: list[dict[str, Any]] | None,
    point: Point,
) -> None:
    await conn.execute(
        "UPDATE request SET final_state = %s, final_at = %s, projections = %s,"
        " updated_at = now() WHERE request_id = %s",
        (state, at, None if shown is None else Jsonb(shown), request_id),
    )
    if point != "scan":  # the scan's pod ends before any scrape: its gauge counts these
        final_total.labels(state, point).inc()
    log.info(
        "request final",
        extra={"correlation": {"request_id": request_id, "document_uid": document_uid,
                               "state": state, "point": point,
                               "rows": dict(Counts(row["state"] for row in shown or []))}},
    )  # fmt: skip


PAGE = 500  # Documents per page of the scan's pass
# The Documents with a request waiting for its projections (index request_unsettled).
_MISSED = """
SELECT DISTINCT r.document_uid FROM request r
WHERE r.kind = 'process' AND r.state = 'succeeded' AND r.final_state IS NULL
  AND r.projections IS NOT NULL AND r.document_uid > %s
ORDER BY r.document_uid LIMIT %s
"""


async def settle_missed(conn: AsyncConnection, now: datetime) -> int:
    """The scan's backstop for a recompute that did not run (§5.5, §9): settle for each Document
    with a request waiting for projections, in a transaction of its own that locks the Document
    first. Returns how many it settled."""
    settled = 0
    after = ""
    while page := await (await conn.execute(_MISSED, (after, PAGE))).fetchall():
        after = page[-1][0]
        for (uid,) in page:
            async with conn.transaction():
                lock = "SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE"
                await conn.execute(lock, (uid,))
                settled += await settle(conn, uid, now, "scan")
    return settled
