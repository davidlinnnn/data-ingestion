"""Exact-revision reads of Canonical content (#268, admission spec §5.9): the content object of one
Canonical Revision, and one artifact its manifest lists (content spec §4), for any Document's
revision, current or not (ADR-0003).

Each read takes one revision record, with its Document's state and its Source Revision's time, and
resolves every object key from that record, never from the caller's uid. A purged revision
answers CONTENT_NOT_RETAINED and a deleted Document DOCUMENT_DELETED, before any storage read.

The Source-facing reads under /v1/ (#472) first find the Source's own Document, by `document_id`
or `document_uid`, and ask the Authorizer whether the Source may read its Resource; then they read
its current revision, or the exact one they name, through these reads. A Document's record and
status ask the same for a credential that holds `read` but not `submit` (#492). Each decision is
logged once with its `decision_id`, `outcome` and a deny's `reason`; a deny is answered as a
Document that does not exist.

Beside them, a Document's catalog fields and Source Metadata as they are now (#443): one database
read, no storage, counted only by the API's `kp_api_calls_total`.

Metrics:
- `kp_canonical_reads_total` (count) by `kind` (content, artifact) and `result`: served,
  not_found, deleted, not_retained, missing (the record names an object storage says is absent:
  lost data, #57 scope 7), unavailable (storage did not answer) or interrupted (the stream
  stopped before its end).
- `kp_canonical_read_bytes_total` (count) of the bytes sent, by `kind`.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any, Literal

from prometheus_client import Counter
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from kp_admission import status
from kp_admission.authz import Authorizer, Ref
from kp_admission.batches import storable
from kp_admission.errors import Refused
from kp_admission.storage import ObjectMissing, ObjectStore, StorageUnavailable, item_key

Kind = Literal["content", "artifact"]
Result = Literal[
    "served", "not_found", "deleted", "not_retained", "missing", "unavailable", "interrupted"
]

# Content spec §4: no bucket, no prefix, no `.` or `..` segment.
REFERENCE = re.compile(r"[0-9a-f]{64}(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+")
MISSING_RETRY_S = 3600  # nothing repairs a lost object in the pilot: the Source resends

reads = Counter("kp_canonical_reads", "exact-revision content reads", ["kind", "result"])
sent = Counter("kp_canonical_read_bytes", "bytes the content reads sent", ["kind"])
log = logging.getLogger(__name__)

_REVISION = """
SELECT c.document_uid, c.content_ref, c.content_sha256, c.content_size, c.purged_at,
       d.deleted_at, s.created_at
FROM canonical_revision c
JOIN document d ON d.document_uid = c.document_uid
JOIN source_revision s ON s.source_revision_id = c.source_revision_id
WHERE c.canonical_revision_id = %s AND c.document_uid = %s
"""


@dataclass(frozen=True)
class Served:
    """An object to send: its bytes stream from storage after the response starts."""

    media_type: str
    sha256: str
    size: int
    source_revision_created_at: datetime
    body: AsyncIterator[bytes]


@dataclass(frozen=True)
class _Read:
    kind: Kind
    document_uid: str
    canonical_revision_id: str

    def done(self, result: Result, count: int = 0) -> None:
        reads.labels(self.kind, result).inc()
        correlation = {
            "document_uid": self.document_uid,
            "canonical_revision_id": self.canonical_revision_id,
            "kind": self.kind,
            "bytes": count,
            "result": result,
        }
        log.info("canonical read %s", result, extra={"correlation": correlation})

    def refuse(self, result: Result, refused: Refused) -> Refused:
        self.done(result)
        return refused


async def read_content(
    pool: AsyncConnectionPool[Any], store: ObjectStore, document_uid: str, crv: str
) -> Served:
    """The revision's content object, as accepted."""
    read = _Read("content", document_uid, crv)
    record = await _record(pool, read)
    body = await _open(store, read, record["content_ref"])
    return Served(
        "application/json",
        record["content_sha256"],
        record["content_size"],
        record["created_at"],
        _counted(read, body),
    )


async def read_artifact(
    pool: AsyncConnectionPool[Any], store: ObjectStore, document_uid: str, crv: str, reference: str
) -> Served:
    """One artifact the revision's manifest lists, with the manifest's media type and digest."""
    read = _Read("artifact", document_uid, crv)
    if not REFERENCE.fullmatch(reference):
        raise read.refuse("not_found", _NO_ARTIFACT())
    record = await _record(pool, read)
    # shortcut: each artifact read parses the whole content (1.1 MB in #81's corpus; up to 37 MiB,
    # 0.11 s and about 110 MiB for a 5 MB Markdown main, #402), cache it if #99 asks.
    content = await _whole(read, await _open(store, read, record["content_ref"]))
    manifest = await asyncio.to_thread(_manifest, content)
    if (entry := manifest.get(reference)) is None:
        raise read.refuse("not_found", _NO_ARTIFACT())
    body = await _open(store, read, item_key(record["document_uid"], reference))
    return Served(
        entry["media_type"],
        entry["sha256"],
        entry["size"],
        record["created_at"],
        _counted(read, body),
    )


async def readable(
    pool: AsyncConnectionPool[Any],
    authorizer: Authorizer,
    tenant_id: str,
    source_id: str,
    trace_id: str,
    *,
    document_id: str | None = None,
    document_uid: str | None = None,
) -> dict[str, Any]:
    """The Source's own Document a Source-facing read names (#472, §5.9), as status.generation
    finds it, once `authorizer` allows the Source to read the Document's Resource. No such
    Document, another Source's and a deny are alike DOCUMENT_NOT_FOUND; no decision is
    AUTHZ_UNAVAILABLE."""
    async with pool.connection() as conn:
        found = await status.generation(
            conn, tenant_id, source_id, document_id=document_id, document_uid=document_uid
        )
    if found is None:
        raise _NO_DOCUMENT()
    subject = Ref(type="source", id=source_id)
    decision = await authorizer.check(subject, "read", found["resource_id"], trace_id=trace_id)
    if decision.outcome == "unavailable":
        raise Refused(503, "UNAVAILABLE", "AUTHZ_UNAVAILABLE", "No decision could be made.")
    # The provider keeps no record, so the PEP does (authorization guide §5 rule 10); a deny's
    # reason is for operators only (rule 7).
    correlation = {"document_uid": found["document_uid"], "decision_id": decision.decision_id,
                   "outcome": decision.outcome, "reason": decision.reason}  # fmt: skip
    log.info("canonical read decision", extra={"correlation": correlation})
    if decision.outcome == "deny":
        raise _NO_DOCUMENT()
    return found


def current(document: dict[str, Any]) -> str:
    """The canonical_revision_id of the Document's current Canonical Revision (§3):
    DOCUMENT_DELETED once a deletion is recorded, CANONICAL_NOT_READY while it has none."""
    if document["deleted_at"] is not None:
        raise _DELETED()
    if (crv := document["current_canonical_revision_id"]) is None:
        raise Refused(
            404, "NOT_FOUND", "CANONICAL_NOT_READY", "The Document has no Canonical Revision yet."
        )
    return crv


async def read_document(pool: AsyncConnectionPool[Any], document_uid: str) -> dict[str, Any]:
    """The Document's current `title`, `source_url` and `metadata` (§6.5), each None when the
    Source sent none (#443)."""
    row = None
    if storable(document_uid):  # else no Document has it (#458)
        async with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cursor:
            await cursor.execute(
                "SELECT title, source_url, metadata, deleted_at FROM document"
                " WHERE document_uid = %s",
                (document_uid,),
            )
            row = await cursor.fetchone()
    if row is None:
        raise _NO_DOCUMENT()
    if row.pop("deleted_at") is not None:
        raise _DELETED()
    return row


async def _record(pool: AsyncConnectionPool[Any], read: _Read) -> dict[str, Any]:
    record = None
    if storable(read.document_uid) and storable(read.canonical_revision_id):  # else none (#458)
        async with pool.connection() as conn, conn.cursor(row_factory=dict_row) as cursor:
            await cursor.execute(_REVISION, (read.canonical_revision_id, read.document_uid))
            record = await cursor.fetchone()
    if record is None:
        raise read.refuse(
            "not_found",
            Refused(404, "NOT_FOUND", "REVISION_NOT_FOUND", "The Document has no such revision."),
        )
    if record["purged_at"] is not None:  # first: a purged Document is a deleted one too
        raise read.refuse(
            "not_retained",
            Refused(
                410,
                "FAILED_PRECONDITION",
                "CONTENT_NOT_RETAINED",
                "The revision's content is no longer retained.",
            ),
        )
    if record["deleted_at"] is not None:
        raise read.refuse("deleted", _DELETED())
    return record | {"created_at": record["created_at"].astimezone(UTC)}


async def _open(store: ObjectStore, read: _Read, key: str) -> AsyncIterator[bytes]:
    try:
        return await store.open(key)
    except ObjectMissing:
        raise read.refuse("missing", _MISSING()) from None
    except StorageUnavailable:
        raise read.refuse("unavailable", _UNAVAILABLE()) from None


async def _whole(read: _Read, body: AsyncIterator[bytes]) -> bytes:
    try:
        return b"".join([chunk async for chunk in body])
    except StorageUnavailable:
        raise read.refuse("unavailable", _UNAVAILABLE()) from None


def _manifest(content: bytes) -> dict[str, dict[str, Any]]:
    return {entry["ref"]: entry for entry in json.loads(content)["artifacts"]}


async def _counted(read: _Read, body: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """`body`, counting what it sends; logs once when the stream ends or stops."""
    count, result = 0, "interrupted"
    try:
        async for chunk in body:
            count += len(chunk)
            sent.labels(read.kind).inc(len(chunk))
            yield chunk
        result = "served"
    finally:
        read.done(result, count)


# Factories, not instances: re-raising one shared exception grows its traceback (#495).
_MISSING = partial(
    Refused,
    503,
    "UNAVAILABLE",
    "CONTENT_MISSING",
    "Storage no longer holds an object the revision records.",
    retry_after=MISSING_RETRY_S,
)
_DELETED = partial(
    Refused, 410, "FAILED_PRECONDITION", "DOCUMENT_DELETED", "The Document is deleted."
)
_NO_DOCUMENT = partial(Refused, 404, "NOT_FOUND", "DOCUMENT_NOT_FOUND", "No such Document.")
_NO_ARTIFACT = partial(
    Refused,
    404,
    "NOT_FOUND",
    "ARTIFACT_NOT_FOUND",
    "The revision's manifest lists no such artifact.",
)
_UNAVAILABLE = partial(
    Refused, 503, "UNAVAILABLE", "STORAGE_UNAVAILABLE", "Storage did not answer; retry."
)
