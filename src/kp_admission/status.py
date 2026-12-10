"""Status queries (#97, admission spec §5.5–§5.7, §7): a Source's requests and Documents, each
Document's record and status (#333), its readiness and serving from the projections' handoff
records (§7.4, #414), and its latest request as the request route shows it (#332)."""

from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from psycopg import AsyncConnection, IsolationLevel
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
PURGE_AFTER = timedelta(days=30)  # a deleted Document's custody purge, from its deletion (§11)

_REQUEST = f"""
SELECT r.request_id, r.kind, r.state, d.document_id, r.document_uid, r.source_revision_id,
       r.initiator, r.retry_of, r.batch_id, r.created_at, r.updated_at, r.terminal_at, r.error,
       r.trace_id, r.last_report, r.reported_at, o.dispatched_at, r.final_state, r.final_at,
       r.projections, d.deleted_at,
       coalesce(s.projections, '{{}}') AS required, v.source_version,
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
  AND CASE WHEN r.kind = 'delete' THEN {shown.retained("r.terminal_at")}
           WHEN r.final_at IS NOT NULL THEN r.final_at > now() - interval '30 days'
           WHEN r.projections IS NOT NULL THEN true  -- waiting for projections
           ELSE {shown.retained("r.terminal_at")} END
"""


async def request(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    request_id: str,
    canonical: Pipeline | None = None,
) -> dict[str, Any] | None:
    """The request (§5.5) when it is of one of the Source's Documents, until 30 days after it is
    shown final (§11; one that ended before #332, after its stored terminal_at; a delete request,
    after its judgment); one not final never expires. Reads only: a request whose rows are all
    final shows `processing` until a recompute or the scan settles it, a delete request whose
    rows are all `removed` until the judgment. `canonical` is the registered pipeline: an active
    request past its deadline (§7.2) shows PROGRESS_STALLED."""
    cursor = conn.cursor(row_factory=dict_row)
    row = await (await cursor.execute(_REQUEST, (request_id, tenant_id, source_id))).fetchone()
    if row is None:
        return None
    row["deadline"] = _deadline(row.pop("reported_at"), row.pop("dispatched_at"), canonical)
    kind = shown.deletions if row["kind"] == "delete" else shown.requests
    [shown_] = await kind(conn, [row], datetime.now(UTC))
    row |= shown_
    for column in ("final_state", "final_at", "required", "deadline", "deleted_at"):
        del row[column]
    row["details"] = details(row.pop("last_report"))
    return {k: _json(v) for k, v in row.items()}


# A Source Revision's newest process request that is not a platform refresh, which never affects
# readiness or `latest` (§7.1): the one a Document and an unchanged batch item show.
NEWEST = """
SELECT request_id, state, error, terminal_at, reported_at, final_state, final_at, projections
FROM request
WHERE source_revision_id = %s AND kind = 'process' AND initiator <> 'platform'
ORDER BY created_at DESC, request_id DESC LIMIT 1
"""

# The latest Source Revision and its newest request (NEWEST), with the columns shown.requests
# reads, and the current Canonical Revision's Source Revision.
_DOCUMENTS = (
    """
SELECT d.document_uid, d.document_id, d.resource_id, d.title, d.source_url, d.metadata,
       d.deleted_at, d.readiness_since, d.current_canonical_revision_id,
       d.current_source_revision_id, d.current_adopted_version, c.source_version AS current_version,
       s.source_revision_id, s.source_version, r.request_id, r.state, r.error, r.terminal_at,
       r.reported_at, r.final_state, r.final_at, r.projections, o.dispatched_at,
       d.delete_request_id, x.state AS deletion_state, x.terminal_at AS judged_at,
       x.projections AS deletion_projections
FROM document d
LEFT JOIN source_revision s ON s.source_revision_id = d.latest_source_revision_id
LEFT JOIN source_revision c ON c.source_revision_id = d.current_source_revision_id
LEFT JOIN LATERAL ("""
    + NEWEST.replace("%s", "s.source_revision_id")
    + """) r ON true
LEFT JOIN outbox o ON o.request_id = r.request_id
LEFT JOIN request x ON x.request_id = d.delete_request_id
WHERE d.tenant_id = %(tenant_id)s AND d.source_id = %(source_id)s AND {tail}
"""
)
# Not deleted, or deleted and still visible (§11).
_VISIBLE = f"(d.deleted_at IS NULL OR {shown.retained('x.terminal_at')})"
# The current generation, else the one deleted last among those still visible (§5.6).
_CURRENT_GENERATION = (
    "d.document_id = %(document_id)s AND "
    + _VISIBLE
    + " ORDER BY d.deleted_at IS NOT NULL, d.deleted_at DESC LIMIT 1"
)
_GENERATION = """
SELECT d.document_uid, d.resource_id, d.deleted_at, d.current_canonical_revision_id
FROM document d LEFT JOIN request x ON x.request_id = d.delete_request_id
WHERE d.tenant_id = %(tenant_id)s AND d.source_id = %(source_id)s AND {tail}
"""
_RECORD = ("document_id", "document_uid", "resource_id", "title", "source_url", "metadata",
           "readiness")  # fmt: skip
_ENTRY = ("document_id", "document_uid", "readiness", "since", "latest", "needs_source_action",
          "metadata")  # fmt: skip
_STATUS = ("document_id", "document_uid", "readiness", "since", "canonical", "serving", "latest",
           "deletion")  # fmt: skip


async def record(
    conn: AsyncConnection, tenant_id: str, source_id: str, document_id: str
) -> dict[str, Any] | None:
    """The Source's Document as it submitted it, with its readiness (§5.6 The record): its
    current generation, else the one deleted last among those visible: a deletion not judged
    never expires, a judged one 30 days after its judgment (§11)."""
    async with _snapshot(conn):
        found = await _one(conn, tenant_id, source_id, document_id)
    return found and {k: found[1][k] for k in _RECORD}


async def generation(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    *,
    document_id: str | None = None,
    document_uid: str | None = None,
) -> dict[str, Any] | None:
    """The Source's Document a content read names (#472, §5.9): by `document_id` the generation
    `record` answers for, by `document_uid` that Document while visible as `record`'s are; its
    `document_uid`, `resource_id`, `deleted_at` and `current_canonical_revision_id`."""
    tail = (
        _CURRENT_GENERATION
        if document_uid is None
        else "d.document_uid = %(document_uid)s AND " + _VISIBLE
    )
    params = {"tenant_id": tenant_id, "source_id": source_id, "document_id": document_id,
              "document_uid": document_uid}  # fmt: skip
    cursor = conn.cursor(row_factory=dict_row)
    return await (await cursor.execute(_GENERATION.format(tail=tail), params)).fetchone()  # type: ignore[arg-type]


async def document_status(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    document_id: str,
    canonical: Pipeline | None,
) -> dict[str, Any] | None:
    """The status of the generation `record` answers for (§5.6 The status). `canonical` is the
    registered canonical pipeline: a request past its deadline shows PROGRESS_STALLED (§7.2)."""
    async with _snapshot(conn):
        found = await _one(conn, tenant_id, source_id, document_id)
        if found is None:
            return None
        row, view, required = found
        await _latest(conn, [row], [view], required, canonical)
        details = None if row["deleted_at"] else await _lag(conn, row)
        if row["deleted_at"]:
            view["deletion"] = await _deletion_summary(conn, row)
    return {k: view[k] for k in _STATUS} | {"details": details}


async def _deletion_summary(conn: AsyncConnection, row: Mapping[str, Any]) -> dict[str, Any]:
    """`deletion` (§5.6): the delete request as shown (§5.5), with held_by, the projections whose
    row is `waiting`, and purge_at, when the platform purges its own copy (#267)."""
    stored = {"document_uid": row["document_uid"], "state": row["deletion_state"],
              "terminal_at": row["judged_at"], "projections": row["deletion_projections"],
              "deleted_at": row["deleted_at"]}  # fmt: skip
    [request] = await shown.deletions(conn, [stored], datetime.now(UTC))
    return {
        "request_id": row["delete_request_id"],
        "state": request["state"],
        "requested_at": _json(row["deleted_at"]),
        "held_by": [r["projection"] for r in request["projections"] if r["state"] == "waiting"],
        "purge_at": _json(row["deleted_at"] + PURGE_AFTER),
        "error": request["error"],
    }


@asynccontextmanager
async def _snapshot(conn: AsyncConnection) -> AsyncIterator[None]:
    """One REPEATABLE READ, READ ONLY transaction, so a response's statements read one state: a
    commit between two of them shows in neither or both. `conn` is in autocommit, as the api's
    pool gives it; the transaction's settings are restored after it, so the pool's next user
    gets the defaults."""
    await conn.set_isolation_level(IsolationLevel.REPEATABLE_READ)
    try:
        await conn.set_read_only(True)
        async with conn.transaction():
            yield
    finally:
        await conn.set_isolation_level(None)
        await conn.set_read_only(None)


async def _one(
    conn: AsyncConnection, tenant_id: str, source_id: str, document_id: str
) -> tuple[dict[str, Any], dict[str, Any], list[str]] | None:
    """The current generation's row of _DOCUMENTS, its view without `latest`, and the Source's
    required projections."""
    params = {"tenant_id": tenant_id, "source_id": source_id, "document_id": document_id}
    rows = await _rows(conn, _CURRENT_GENERATION, params)
    if not rows:
        return None
    required = await shown.required(conn, tenant_id, source_id)
    [view] = await _views(conn, rows, required)
    return rows[0], view, required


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


class PageTokenError(ValueError):
    """A page_token the list did not return (§5.7): the caller's 400."""


async def documents(
    conn: AsyncConnection,
    tenant_id: str,
    source_id: str,
    *,
    page_size: int,
    page_token: str | None = None,
    resource_id: str | None = None,
    readiness: Collection[str] | None = None,
    projection: str | None = None,
    needs_source_action: bool | None = None,
    canonical: Pipeline | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """One page of the Source's Documents (§5.7), deleted ones within retention included, in
    (document_id, document_uid) order, and the next page's token, empty on the last page. It
    reads page_size Documents after page_token, in Resource `resource_id` (the full identifier)
    when given, then keeps those whose readiness is one of `readiness`, whose serving lists
    `projection` and whose needs_source_action is the one given, so a page may hold fewer. A
    page costs the same number of queries whatever its size. `canonical` as document_status.
    PageTokenError for a page_token this list did not return."""
    tail = _VISIBLE
    params: dict[str, Any] = {"tenant_id": tenant_id, "source_id": source_id}
    if resource_id is not None:
        tail += " AND d.resource_id = %(resource_id)s"
        params["resource_id"] = resource_id
    if page_token:
        document_id, _, uid = page_token.partition("/")  # a document_id holds no "/"
        if not (document_id and uid):
            raise PageTokenError(f"not a page token: {page_token!r}")
        tail += " AND (d.document_id, d.document_uid) > (%(after_id)s, %(after_uid)s)"
        params["after_id"], params["after_uid"] = document_id, uid
    params["limit"] = page_size + 1
    async with _snapshot(conn):
        rows = await _rows(
            conn, tail + " ORDER BY d.document_id, d.document_uid LIMIT %(limit)s", params
        )
        more, rows = len(rows) > page_size, rows[:page_size]
        required = await shown.required(conn, tenant_id, source_id)
        views = await _views(conn, rows, required)
        await _latest(conn, rows, views, required, canonical)
    entries = [
        {k: view[k] for k in _ENTRY}
        for view in views
        if (readiness is None or view["readiness"] in readiness)
        and (needs_source_action is None or view["needs_source_action"] == needs_source_action)
        and (projection is None
             or any(s["projection"] == projection and s["state"] != "not_ready"
                    for s in view["serving"]))
    ]  # fmt: skip
    token = f"{rows[-1]['document_id']}/{rows[-1]['document_uid']}" if more else ""
    return entries, token


async def _rows(conn: AsyncConnection, tail: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of _DOCUMENTS with `tail` after its own conditions: more, and the order."""
    cursor = conn.cursor(row_factory=dict_row)
    return await (await cursor.execute(_DOCUMENTS.format(tail=tail), params)).fetchall()  # type: ignore[arg-type]


_STORED = """
SELECT d.tenant_id, d.source_id, d.deleted_at, x.state,
       d.current_canonical_revision_id IS NOT NULL, d.latest_source_revision_id, d.readiness
FROM document d LEFT JOIN request x ON x.request_id = d.delete_request_id
WHERE d.document_uid = %s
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
            # A statement of its own: one that waits for the lock reads rows as of its start.
            await conn.execute("SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,))
            row = await (await conn.execute(_STORED, (uid,))).fetchone()
            if row is None:
                continue
            tenant_id, source_id, deleted_at, judged, canonical, latest, stored = row
            required = await shown.required(conn, tenant_id, source_id)
            served = (await handoff.served(conn, [uid])).get(uid, {})
            state = _readiness(_deletion(deleted_at, judged), canonical, required, served, latest)
            if state != stored:
                changed += 1
                await conn.execute(
                    "UPDATE document SET readiness = %s, readiness_since = now()"
                    " WHERE document_uid = %s",
                    (state, uid),
                )
            settled += await shown.settle(conn, uid, datetime.now(UTC), point)
    return changed, settled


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
                required[key] = await shown.required(conn, *key)
            serving = served.get(row["document_uid"], {})
            canonical = row["current_canonical_revision_id"] is not None
            latest = row["latest_source_revision_id"]
            given = _readiness(None, canonical, required[key], serving, latest)
            if given != row["readiness"]:
                differ.append(row["document_uid"])
        changed, also = await refresh(conn, differ, "scan")
        corrected, settled = corrected + changed, settled + also
    return corrected, settled


def readiness(
    deletion: Literal["deleting", "deleted"] | None,
    canonical: bool,
    required: Sequence[str],
    serving: Mapping[str, str],
    latest: str | None,
) -> Readiness:
    """§7.1, first match: `deletion` is the Document's deletion, recorded or judged (§8),
    `canonical` whether it has a current Canonical Revision, `serving` which Source Revision each
    projection serves. withdrawn has no source in the pilot (#56). A Document with no required
    projection is canonical_ready once it has Canonical content."""
    if deletion:
        return deletion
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
    deletion: Literal["deleting", "deleted"] | None,
    canonical: bool,
    required: Sequence[str],
    served: Mapping[str, handoff.Served],
    latest: Any,
) -> Readiness:
    """§7.1 over every required projection."""
    by_revision = {p: s.source_revision_id for p, s in served.items()}
    return readiness(deletion, canonical, required, by_revision, latest)


def _deletion(
    deleted_at: datetime | None, state: str | None
) -> Literal["deleting", "deleted"] | None:
    """A recorded deletion is `deleted` once its delete request is judged `enforced` (§8), as
    every image records the judgment, else `deleting`."""
    if deleted_at is None:
        return None
    return "deleted" if shown.deletion_state(state) == "succeeded" else "deleting"


def _serving(
    required: Sequence[str], served: Mapping[str, handoff.Served], latest: Any
) -> list[dict[str, Any]]:
    """A row per required projection (§5.6): not_ready while it serves no revision, ready when it
    serves the latest Source Revision, else stale."""
    rows = []
    for projection in required:
        s = served.get(projection)
        if s is None:
            rows.append({"projection": projection, "state": "not_ready", "source_version": None})
            continue
        state = "ready" if s.source_revision_id == latest else "stale"
        rows.append({"projection": projection, "state": state, "source_version": s.source_version})
    return rows


async def _views(
    conn: AsyncConnection, rows: Sequence[dict[str, Any]], required: Sequence[str]
) -> list[dict[str, Any]]:
    """The record and status fields (§5.6) of rows of _DOCUMENTS of one Source but `latest`,
    what is served read for all of them at once. Once a deletion is recorded there is no
    `canonical` or `serving`, and no catalog field (§8); document_status adds `deletion`."""
    served = await handoff.served(conn, [row["document_uid"] for row in rows])
    return [_view(row, required, served.get(row["document_uid"], {})) for row in rows]


def _view(
    row: Mapping[str, Any], required: Sequence[str], served: Mapping[str, handoff.Served]
) -> dict[str, Any]:
    latest = row["source_revision_id"]
    deletion = _deletion(row["deleted_at"], row["deletion_state"])
    content = row["current_canonical_revision_id"] is not None
    # Not the stored since: an earlier image's judgment stores none, its recompute another (§13).
    since = {None: row["readiness_since"], "deleting": row["deleted_at"],
             "deleted": row["judged_at"]}[deletion]  # fmt: skip
    view = {
        "document_id": row["document_id"],
        "document_uid": row["document_uid"],
        "resource_id": source_and_key(row["resource_id"])[1],
        "title": row["title"],
        "source_url": row["source_url"],
        "metadata": row["metadata"],
        "readiness": _readiness(deletion, content, required, served, latest),
        "since": _json(since),
        "deletion": None,
    }
    if deletion:
        return view | {"title": None, "source_url": None, "metadata": None, "canonical": None,
                       "serving": []}  # fmt: skip
    current = row["current_source_revision_id"]
    state = "not_ready" if not content else "ready" if current == latest else "stale"
    return view | {
        "canonical": {
            "state": state,
            "source_version": row["current_version"] if content else None,
            "canonical_revision_id": row["current_canonical_revision_id"],
        },
        "serving": _serving(required, served, latest),
    }


async def _latest(
    conn: AsyncConnection,
    rows: Sequence[Mapping[str, Any]],
    views: Sequence[dict[str, Any]],
    required: Sequence[str],
    canonical: Pipeline | None,
) -> None:
    """Adds to each view `latest`, the latest Source Revision and its newest request that is not
    a platform refresh as the request route shows it (§5.5, §5.6), and needs_source_action
    (§5.7), the requests' rows read for all of them at once; null and false once a deletion is
    recorded. `canonical` as document_status."""
    live = [row for row in rows if row["deleted_at"] is None and row["request_id"] is not None]
    stored = [
        {k: row[k] for k in ("state", "error", "terminal_at", "final_state", "final_at",
                             "projections", "document_uid", "source_revision_id")}
        | {"required": required,
           "deadline": _deadline(row["reported_at"], row["dispatched_at"], canonical)}
        for row in live
    ]  # fmt: skip
    requests = await shown.requests(conn, stored, datetime.now(UTC))
    by_uid = {row["document_uid"]: r for row, r in zip(live, requests, strict=True)}
    for row, view in zip(rows, views, strict=True):
        request = by_uid.get(row["document_uid"])
        view["latest"] = request and {
            "source_version": row["source_version"], "request_id": row["request_id"],
        } | {k: request[k] for k in ("state", "phase", "error")}  # fmt: skip
        view["needs_source_action"] = request is not None and shown.needs_action(request)


def _json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return value
