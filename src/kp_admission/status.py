"""Status queries (#97, admission spec §5.5–§5.7, §7): a Source's requests and Documents, with
each Document's readiness and serving, from the projections' handoff records (§7.4, #414), and
attention."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from kp_admission import adoption, handoff, shown
from kp_admission.reports import Pipeline, details
from kp_admission.resources import source_and_key
from kp_admission.shown import PLATFORM_FAILURE as PLATFORM_FAILURE

Readiness = Literal[
    "deleted", "deleting", "withdrawn", "not_ready", "canonical_ready", "partially_ready",
    "ready_stale", "ready",
]  # fmt: skip
PAGE = 500  # Documents per page of a refresh fan-out

_REQUEST = """
SELECT r.request_id, r.kind, r.state, d.document_id, r.document_uid, r.source_revision_id,
       r.initiator, r.retry_of, r.batch_id, r.created_at, r.updated_at, r.terminal_at, r.error,
       r.trace_id, r.last_report, r.reported_at, o.dispatched_at, r.final_state, r.final_at,
       r.projections,
       coalesce(s.projections, '{}') AS required, v.source_version,
       (SELECT n.request_id FROM request n
        WHERE n.document_uid = r.document_uid AND n.source_revision_id = r.source_revision_id
          AND n.kind = 'process' AND n.initiator <> 'platform'
          AND (n.created_at, n.request_id) > (r.created_at, r.request_id)
        ORDER BY n.created_at, n.request_id LIMIT 1) AS retried_by
FROM request r JOIN document d ON d.document_uid = r.document_uid
LEFT JOIN source s ON s.tenant_id = d.tenant_id AND s.source_id = d.source_id
LEFT JOIN source_revision v ON v.source_revision_id = r.source_revision_id
LEFT JOIN outbox o ON o.request_id = r.request_id
WHERE r.request_id = %s AND d.tenant_id = %s AND d.source_id = %s
  AND CASE WHEN r.kind = 'delete' THEN d.deleted_at > now() - interval '30 days'
           WHEN r.final_at IS NOT NULL THEN r.final_at > now() - interval '30 days'
           WHEN r.projections IS NOT NULL THEN true  -- waiting for projections
           ELSE r.terminal_at IS NULL OR r.terminal_at > now() - interval '30 days' END
"""
_DELETE = (
    "request_id kind state document_id document_uid source_revision_id initiator retry_of"
    " batch_id created_at updated_at terminal_at error trace_id"
).split()


async def request(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    request_id: str,
    canonical: Pipeline | None = None,
) -> dict[str, Any] | None:
    """The request (§5.5) when it is of one of the Source's Documents, until 30 days after it is
    shown final (§11; one that ended before #332, after its stored terminal_at), a delete request
    until 30 days after the deletion was applied (§8); a process request not final never
    expires. Reads only: a request whose rows are all final shows `processing` until a recompute
    or the scan settles it. `canonical` is the registered pipeline: an active request past its
    deadline (§7.2) shows PROGRESS_STALLED. A delete request shows the fields it had before."""
    cursor = conn.cursor(row_factory=dict_row)
    row = await (await cursor.execute(_REQUEST, (request_id, tenant_id, source_id))).fetchone()
    if row is None:
        return None
    if row["kind"] == "delete":  # its shape is #334's: until then, as before #332
        before = {k: row[k] for k in _DELETE} | {"details": details(row["last_report"])}
        return {k: _json(v) for k, v in before.items()} | {
            "error": shown.platform_message(row["error"])
        }
    deadline = _deadline(row.pop("reported_at"), row.pop("dispatched_at"), canonical)
    row |= await shown.request(conn, row, deadline, datetime.now(UTC))
    for column in ("final_state", "final_at", "required"):
        del row[column]
    row["details"] = details(row.pop("last_report"))
    return {k: _json(v) for k, v in row.items()}


# A Source Revision's newest process request that is not a platform refresh, which never affects
# readiness or attention (§7.2): the one a Document and an unchanged batch item show.
NEWEST = """
SELECT request_id, state, error, terminal_at, reported_at FROM request
WHERE source_revision_id = %s AND kind = 'process' AND initiator <> 'platform'
ORDER BY created_at DESC, request_id DESC LIMIT 1
"""

# The latest Source Revision and its newest request (NEWEST).
_DOCUMENTS = (
    """
SELECT d.document_uid, d.document_id, d.resource_id, d.title, d.source_url, d.metadata,
       d.deleted_at, d.readiness_since, d.current_canonical_revision_id,
       d.current_adopted_version, s.source_revision_id, s.source_version, s.outcome,
       r.request_id, r.state, r.error, r.terminal_at, r.reported_at, o.dispatched_at
FROM document d
LEFT JOIN source_revision s ON s.source_revision_id = d.latest_source_revision_id
LEFT JOIN LATERAL ("""
    + NEWEST.replace("%s", "s.source_revision_id")
    + """) r ON true
LEFT JOIN outbox o ON o.request_id = r.request_id
WHERE d.tenant_id = %(tenant_id)s AND d.source_id = %(source_id)s AND {tail}
"""
)


async def document(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    document_id: str,
    pipelines: Mapping[str, Pipeline],
) -> dict[str, Any] | None:
    """The Source's Document (§5.6): its current generation, else the one deleted last, for 30
    days after its deletion was applied (§11). `pipelines` are the registered ones by track."""
    tail = (
        "d.document_id = %(document_id)s"
        " AND (d.deleted_at IS NULL OR d.deleted_at > now() - interval '30 days')"
        " ORDER BY d.deleted_at IS NOT NULL, d.deleted_at DESC"
    )
    params = {"tenant_id": tenant_id, "source_id": source_id, "document_id": document_id}
    rows = await _rows(conn, tail + " LIMIT 1", params)
    if not rows:
        return None
    row, uid = rows[0], rows[0]["document_uid"]
    required = await _required(conn, tenant_id, source_id)
    served = (await handoff.served(conn, [uid])).get(uid, {})
    view = _view(row, required, served, pipelines.get("canonical"))
    return view | {"details": await _lag(conn, row) if view["readiness"] != "deleted" else None}


async def _lag(conn: AsyncConnection, row: Mapping[str, Any]) -> dict[str, Any] | None:
    """The method-version lag (§5.6): the current Canonical Revision's Processing Profile version
    is not the one adopted now; None without a lag or a current revision."""
    if (made_by := row["current_adopted_version"]) is None:
        return None
    adopted = await adoption.adopted_for(conn, made_by)
    if adopted in (None, made_by):
        return None
    return {
        "method_version_lag": {
            "canonical_revision_id": row["current_canonical_revision_id"],
            "processing_profile_version": made_by,
            "adopted_version": adopted,
        }
    }


async def documents(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    *,
    page_size: int,
    page_token: str | None = None,
    resource_id: str | None = None,
    readiness: str | None = None,
    projection: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """One page of the Source's Documents (§5.7), deleted ones within retention included, in
    (document_id, document_uid) order, and the next page's token, empty on the last page. It
    reads page_size Documents after page_token, in Resource `resource_id` (the full identifier)
    when given, then keeps those of `readiness` and whose serving lists `projection`, so a page
    may hold fewer. ValueError for a page_token this list did not return."""
    tail = "(d.deleted_at IS NULL OR d.deleted_at > now() - interval '30 days')"
    params: dict[str, Any] = {"tenant_id": tenant_id, "source_id": source_id}
    if resource_id is not None:
        tail += " AND d.resource_id = %(resource_id)s"
        params["resource_id"] = resource_id
    if page_token:
        document_id, _, uid = page_token.partition("/")  # a document_id holds no "/"
        if not (document_id and uid):
            raise ValueError(f"not a page token: {page_token!r}")
        tail += " AND (d.document_id, d.document_uid) > (%(after_id)s, %(after_uid)s)"
        params["after_id"], params["after_uid"] = document_id, uid
    params["limit"] = page_size + 1
    rows = await _rows(
        conn, tail + " ORDER BY d.document_id, d.document_uid LIMIT %(limit)s", params
    )
    more, rows = len(rows) > page_size, rows[:page_size]
    required = await _required(conn, tenant_id, source_id)
    served = await handoff.served(conn, [row["document_uid"] for row in rows])
    entries = []
    for row in rows:
        view = _view(row, required, served.get(row["document_uid"], {}), None)
        if readiness not in (None, view["readiness"]) or (
            projection is not None and all(s["projection"] != projection for s in view["serving"])
        ):
            continue
        entries.append(
            {k: view[k] for k in ("document_id", "document_uid", "readiness", "metadata")}
            | {"latest": {"source_version": view["latest"]["source_version"]}}
        )
    token = f"{rows[-1]['document_id']}/{rows[-1]['document_uid']}" if more else ""
    return entries, token


async def _rows(conn: AsyncConnection, tail: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of _DOCUMENTS with `tail` after its own conditions: more, and the order."""
    cursor = conn.cursor(row_factory=dict_row)
    return await (await cursor.execute(_DOCUMENTS.format(tail=tail), params)).fetchall()  # type: ignore[arg-type]


_STORED = """
SELECT d.tenant_id, d.source_id, d.deleted_at IS NOT NULL,
       d.current_canonical_revision_id IS NOT NULL, d.latest_source_revision_id, d.readiness
FROM document d WHERE d.document_uid = %s FOR UPDATE
"""


async def refresh(
    conn: AsyncConnection, uids: Sequence[str], point: shown.Point = "recompute"
) -> tuple[int, int]:
    """Records each Document's readiness and, when it changed, the moment: `since` (§5.6). Each
    in a transaction of its own, so a large fan-out holds no long transaction, and with the
    Document locked, so two refreshes of it record in the order they read. A report or state
    change that can move a Document's readiness calls it after its own transaction. It also
    settles the Document's requests whose rows are all final (§5.5), as `point`. Returns how
    many readiness values it changed and how many requests it settled."""
    changed = settled = 0
    for uid in uids:
        async with conn.transaction():
            row = await (await conn.execute(_STORED, (uid,))).fetchone()
            if row is None:
                continue
            tenant_id, source_id, deleted, canonical, latest, stored = row
            required = await _required(conn, tenant_id, source_id)
            served = (await handoff.served(conn, [uid])).get(uid, {})
            state = _readiness(deleted, canonical, required, served, latest)
            if state != stored:
                changed += 1
                await conn.execute(
                    "UPDATE document SET readiness = %s, readiness_since = now()"
                    " WHERE document_uid = %s",
                    (state, uid),
                )
            settled += await shown.settle(conn, uid, datetime.now(UTC), point)
    return changed, settled


async def _required(conn: AsyncConnection, tenant_id: str, source_id: str) -> list[str]:
    """The Source's required projections, in its Knowledge Profile's order: each counts from the
    profile change that adds it (§7.1)."""
    cursor = await conn.execute(
        "SELECT projections FROM source WHERE tenant_id = %s AND source_id = %s",
        (tenant_id, source_id),
    )
    row = await cursor.fetchone()
    return list(row[0]) if row else []


async def refresh_source(conn: AsyncConnection, source_id: str) -> None:
    """refresh, in pages, for every Document of the Source not deleted: after its Knowledge
    Profile changed."""
    after = None
    while page := await _documents(conn, source_id, after):
        await refresh(conn, page)
        after = page[-1]


async def _documents(conn: AsyncConnection, source_id: str, after: str | None) -> list[str]:
    """Up to PAGE uids of the Source's Documents that are not deleted, in uid order after
    `after`; a shorter page is the last."""
    cursor = await conn.execute(
        "SELECT document_uid FROM document WHERE source_id = %s AND deleted_at IS NULL"
        " AND document_uid > %s ORDER BY document_uid LIMIT %s",
        (source_id, after or "", PAGE),
    )
    return [uid for (uid,) in await cursor.fetchall()]


_LIVE = (
    "SELECT document_uid, tenant_id, source_id, current_canonical_revision_id,"
    " latest_source_revision_id, readiness"
    " FROM document WHERE deleted_at IS NULL AND document_uid > %s ORDER BY document_uid LIMIT %s"
)


async def refresh_live(conn: AsyncConnection) -> tuple[int, int]:
    """The scan's backstop for a recompute that did not run: reads the Documents not deleted a
    page at a time, with no lock, and refreshes only those whose stored readiness differs from
    what the handoff records give now, settling as the scan. Returns how many it corrected and
    how many requests it settled."""
    corrected = settled = 0
    after = ""
    required: dict[tuple[str, str], list[str]] = {}
    cursor = conn.cursor(row_factory=dict_row)
    while rows := await (await cursor.execute(_LIVE, (after, PAGE))).fetchall():
        after = rows[-1]["document_uid"]
        served = await handoff.served(conn, [row["document_uid"] for row in rows])
        differ = []
        for row in rows:
            if (key := (row["tenant_id"], row["source_id"])) not in required:
                required[key] = await _required(conn, *key)
            serving = served.get(row["document_uid"], {})
            canonical = row["current_canonical_revision_id"] is not None
            latest = row["latest_source_revision_id"]
            given = _readiness(False, canonical, required[key], serving, latest)
            if given != row["readiness"]:
                differ.append(row["document_uid"])
        changed, also = await refresh(conn, differ, "scan")
        corrected, settled = corrected + changed, settled + also
    return corrected, settled


def readiness(
    deleted: bool,
    canonical: bool,
    required: Sequence[str],
    serving: Mapping[str, str],
    latest: str | None,
) -> Readiness:
    """§7.1, first match: `canonical` is whether the Document has a current Canonical Revision,
    `serving` which Source Revision each projection serves. deleting is #334's, and withdrawn
    has no source in the pilot (#56). A Document with no required projection is canonical_ready
    once it has Canonical content."""
    if deleted:
        return "deleted"
    if not canonical:
        return "not_ready"
    serving_now = [p for p in required if p in serving]
    if not serving_now:
        return "canonical_ready"
    if len(serving_now) < len(required):
        return "partially_ready"
    if any(serving[p] != latest for p in required):
        return "ready_stale"
    return "ready"


def attention(row: Mapping[str, Any], canonical: Pipeline | None, now: datetime) -> list[dict]:
    """§7.2 from canonical processing: the latest Source Revision rejected, failed with no active
    request, or its active request past the pipeline's deadline."""
    version, error, outcome = row["source_version"], row["error"] or {}, row["outcome"]
    active = row["state"] in ("queued", "processing")
    found: list[dict[str, Any]] = []
    if outcome == "rejected":
        found.append(
            {"kind": "source_revision_rejected", "action_owner": "source",
             "source_version": version, "message": error.get("message", ""),
             "since": _json(row["terminal_at"])}
        )  # fmt: skip
    if outcome == "failed" and not active:
        found.append(
            {"kind": "processing_failed", "action_owner": "platform", "track": "canonical",
             "source_version": version, "message": PLATFORM_FAILURE,
             "since": _json(row["terminal_at"])}
        )  # fmt: skip
    if active:
        deadline = _deadline(row["reported_at"], row["dispatched_at"], canonical)
        if deadline and deadline < now:
            found.append(
                {"kind": "progress_stalled", "action_owner": "platform", "track": "canonical",
                 "source_version": version,
                 "message": "Canonical processing has not reported within its deadline.",
                 "since": _json(deadline)}
            )  # fmt: skip
    return found


def _deadline(
    reported_at: datetime | None, dispatched_at: datetime | None, canonical: Pipeline | None
) -> datetime | None:
    """When an active request's canonical processing is judged stalled (§7.2): no report within
    update_interval_s of its last one, or none within start_deadline_s of its dispatch. None
    without the pipeline, and before dispatch: admission's own backlog."""
    if canonical is None:
        return None
    update_s, start_s = canonical.update_interval_s, canonical.start_deadline_s
    assert update_s and start_s  # canonical processing registers them
    if reported_at:
        return reported_at + timedelta(seconds=update_s)
    return dispatched_at and dispatched_at + timedelta(seconds=start_s)


def _readiness(
    deleted: bool,
    canonical: bool,
    required: Sequence[str],
    served: Mapping[str, handoff.Served],
    latest: Any,
) -> Readiness:
    """§7.1 over every required projection."""
    by_revision = {p: s.source_revision_id for p, s in served.items()}
    return readiness(deleted, canonical, required, by_revision, latest)


def _serving(
    required: Sequence[str], served: Mapping[str, handoff.Served], latest: Any
) -> list[dict[str, Any]]:
    """A row per required projection that serves the Document: `ready` when it serves the latest
    Source Revision, else `stale`."""
    rows = []
    for projection in required:
        if (s := served.get(projection)) is None:
            continue
        state = "ready" if s.source_revision_id == latest else "stale"
        rows.append(
            {"projection": projection, "state": state,
             "source_revision_id": s.source_revision_id, "source_version": s.source_version}
        )  # fmt: skip
    return rows


def _view(
    row: dict[str, Any],
    required: Sequence[str],
    served: Mapping[str, handoff.Served],
    canonical: Pipeline | None,
) -> dict[str, Any]:
    """The Document's view (§5.6). A list (§5.7) shows no attention and passes no pipeline.
    Attention carries canonical processing's items only: ADR-0017 removes it, and #332 shows a
    projection's problems on a request's rows."""
    latest = row["source_revision_id"]
    content = row["current_canonical_revision_id"] is not None
    state = _readiness(row["deleted_at"] is not None, content, required, served, latest)
    since = row["deleted_at"] or row["readiness_since"]
    return {
        "document_id": row["document_id"],
        "document_uid": row["document_uid"],
        "resource_id": source_and_key(row["resource_id"])[1],
        "title": row["title"],
        "source_url": row["source_url"],
        "metadata": row["metadata"],
        "readiness": state,
        "since": _json(since),
        "latest": {
            "source_revision_id": row["source_revision_id"],
            "source_version": row["source_version"],
            "request_id": row["request_id"],
        },
        "serving": _serving(required, served, latest),
        "attention": [] if state == "deleted" else attention(row, canonical, datetime.now(UTC)),
        "deleted_at": _json(row["deleted_at"]),
    }


def _json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value
