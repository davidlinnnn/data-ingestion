"""Records and Temporal checks shared by the admission tests and the crash harness."""

import asyncio
import hashlib
import uuid
from datetime import datetime
from typing import Any

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from temporalio.client import Client

from kp_admission import status
from kp_admission.api import SourceCredential
from kp_admission.batches import Intake
from kp_admission.registration import Pipeline
from kp_admission.requests import Candidate, create_process_request
from kp_admission.storage import FakeObjectStore

INTAKE = Intake(FakeObjectStore())  # for tests that call no batch route

FILES = [
    {
        "path": "paper.pdf",
        "role": "main",
        "custody_ref": f"s3://kp-custody/documents/doc_1/files/bat_1/0/{'a' * 64}",
        "sha256": "a" * 64,
        "size": 18342,
        "media_type": "application/pdf",
    }
]


def candidate(document_uid: str, request_id: str) -> Candidate:
    """The Canonical content object of a successful run, at its revision's key (spec §7.3)."""
    crv = "crv_" + request_id.removeprefix("req_")
    return Candidate(
        ref=f"documents/{document_uid}/revisions/{crv}.json", sha256="c" * 64, size=2048
    )


def queue(adopted_version: str) -> str:
    """A task queue per Processing Profile version; the real format is #135's."""
    return f"test-{adopted_version.replace('@', '-')}"


async def revision(conn: AsyncConnection, source_id: str = "s1") -> tuple[str, str]:
    """A new document with one Source Revision: (document_uid, source_revision_id)."""
    uid, srv = f"doc_{uuid.uuid4().hex[:12]}", f"srv_{uuid.uuid4().hex[:12]}"
    await conn.execute(
        "INSERT INTO document (document_uid, tenant_id, source_id, document_id, resource_id)"
        " VALUES (%s, 't1', %s, %s, 'res_1')",
        (uid, source_id, f"papers/{uid}"),
    )
    await conn.execute(
        "INSERT INTO source_revision (source_revision_id, tenant_id, document_uid,"
        " source_version, files, sequence) VALUES (%s, 't1', %s, '1', %s, 1)",
        (srv, uid, Jsonb(FILES)),
    )
    return uid, srv


async def newer(conn: AsyncConnection, uid: str, srv: str | None = None, version: str = "2") -> str:
    """A newer Source Revision of the Document, numbered after its latest as finalization
    numbers it: `srv`, or a new ID."""
    srv = srv or f"srv_{uuid.uuid4().hex[:12]}"
    await conn.execute(
        "INSERT INTO source_revision (source_revision_id, tenant_id, document_uid,"
        " source_version, files, sequence) SELECT %s, 't1', %s, %s, %s, max(sequence) + 1"
        " FROM source_revision WHERE document_uid = %s",
        (srv, uid, version, Jsonb(FILES), uid),
    )
    return srv


async def resource(conn: AsyncConnection, resource_id: str = "res_01") -> str:
    """A Resource record under `resource_id`, which the provider treats as opaque."""
    await conn.execute(
        "INSERT INTO authz.resource (resource_id, tenant_id, name, created_by_source)"
        " VALUES (%s, 't1', 'rd / nlp', 'rd_papers')",
        (resource_id,),
    )
    return resource_id


async def clock(conn: AsyncConnection) -> datetime:
    """The database's clock, which stamps a deletion, a judgment and an acknowledgement (#481)."""
    [(at,)] = await (await conn.execute("SELECT clock_timestamp()")).fetchall()
    return at


async def changes(conn: AsyncConnection) -> list[tuple]:
    """The Resource changes recorded (#114), oldest first: (op, resource_id, source, credential)."""
    cursor = await conn.execute(
        "SELECT op, resource_id, actor_source_id, actor_credential_id FROM authz.relation_change"
        " ORDER BY at"
    )
    return await cursor.fetchall()


async def bind(conn: AsyncConnection, resource: str, deleted: bool) -> None:
    """A Document of Source km bound to `resource`, with Source Deletion applied when `deleted`."""
    await conn.execute(
        "INSERT INTO document (document_uid, tenant_id, source_id, document_id, resource_id,"
        " deleted_at) VALUES (%s, 't1', 'km', %s, %s, %s)",
        (f"doc_{resource}_{deleted}", f"d-{deleted}", resource, "now()" if deleted else None),
    )


async def request(conn: AsyncConnection, uid: str, srv: str, **fields: Any) -> tuple[str, bool]:
    defaults: dict[str, Any] = {
        "tenant_id": "t1",
        "initiator": "source",
        "priority": "normal",
        "adopted_version": "paper-pdf@1",
        "adoption_sequence": 7,
        "trace_id": "4bf92f3577b34da6",
    }
    return await create_process_request(
        conn, document_uid=uid, source_revision_id=srv, **(defaults | fields)
    )


async def runs(client: Client, request_id: str) -> int:
    """Workflow executions, open or closed, with workflow ID request_id, once visibility lists
    any (it trails the start by a moment); 0 when none appears within 5 seconds."""
    for _ in range(50):
        if count := (await client.count_workflows(f"WorkflowId = '{request_id}'")).count:
            return count
        await asyncio.sleep(0.1)
    return 0


# ---- a Source, its Documents and the projections the handoff tests register ----------------

RETRIEVAL = Pipeline(
    pipeline_id="kp-retrieval",
    track="retrieval",
    wait_s=1800,
    removal_wait_s=120,
    write_window_s=60,
)
WIKI = RETRIEVAL.model_copy(update={"pipeline_id": "kp-wiki", "track": "wiki"})
CANONICAL = Pipeline(
    pipeline_id="kp-canonical",
    track="canonical",
    stages=["index"],
    start_deadline_s=600,
    update_interval_s=600,
)
# A projection whose first offer of a write that ends without success stops the record (#479, #507).
RAG = Pipeline.model_validate(
    RETRIEVAL.model_dump() | {"pipeline_id": "kp-rag", "track": "rag", "max_failed_reports": 1}
)
PIPELINES = {p.track: p for p in (RETRIEVAL, WIKI, RAG, CANONICAL)}  # by token: the track


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def credential(source_id: str) -> SourceCredential:
    return SourceCredential.model_validate(
        {"credential_id": f"{source_id}-1", "tenant_id": "t1", "source_id": source_id,
         "scopes": ["submit"]}
    )  # fmt: skip


async def document(
    conn, document_id: str = "A", source_id: str = "s1", key: str = "hr-all", generation: int = 1
):
    """A Document of `source_id` with one Source Revision, its latest: (uid, srv)."""
    uid = f"doc_{source_id}_{document_id}" + (f"_{generation}" if generation > 1 else "")
    srv = uid.replace("doc_", "srv_", 1)
    await conn.execute(
        "INSERT INTO document (document_uid, tenant_id, source_id, document_id, resource_id,"
        " title, metadata) VALUES (%s, 't1', %s, %s, %s, 'Travel', '{\"km\": \"HR\"}')",
        (uid, source_id, document_id, f"{source_id}/{key}"),
    )
    await conn.execute(
        "INSERT INTO source_revision (source_revision_id, tenant_id, document_uid,"
        " source_version, files, sequence) VALUES (%s, 't1', %s, '1', %s, 1)",
        (srv, uid, Jsonb(FILES)),
    )
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (srv, uid)
    )
    return uid, srv


async def revised(conn, uid: str, srv: str, version: str = "2") -> None:
    """A newer Source Revision of the Document, its latest, as finalization leaves it."""
    await newer(conn, uid, srv, version)
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (srv, uid)
    )
    await status.refresh(conn, [uid])


async def stored_error(conn: AsyncConnection, request_id: str) -> dict[str, Any] | None:
    """A request's stored error block: the request route shows it, with the platform's message
    unless its cause is the source."""
    cursor = await conn.execute("SELECT error FROM request WHERE request_id = %s", (request_id,))
    [(error,)] = await cursor.fetchall()
    return error
