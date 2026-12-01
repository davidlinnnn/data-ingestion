"""The projection owner guide's example (#301 §8), `kp_sdk.minimal_projection`, against the real
api: a real admission database, Canonical Acceptance as #251 records it, and the real content
read over an object store that holds the accepted content object. A Document goes from accepted
to `ready`, by the bootstrap and by a feed event, then from deleted to gone from the store and
judged enforced."""

import hashlib
import json

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from kp_admission.api import app
from kp_admission.batches import Intake
from kp_admission.requests import Candidate, record_outcome
from kp_admission.storage import FakeObjectStore
from kp_sdk.minimal_projection import MinimalProjection
from kp_sdk.projection import ProjectionClient
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.test_reference_projection import (
    PIPELINES,
    delete,
    enforce,
    mirror,
    no_wait,
    sample,
)
from tests.admission.test_serving import profile
from tests.admission.test_status import credential, digest, document

pytestmark = pytest.mark.docker


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as connections:
        yield connections


@pytest.fixture
def objects() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture
def api(pool, objects) -> httpx.ASGITransport:
    return httpx.ASGITransport(
        app(
            FakeAuthorizer(),
            {digest("retrieval"): "retrieval"},
            {digest("s1"): credential("s1")},
            pool,
            Intake(objects),
            pipelines={digest("retrieval"): PIPELINES["retrieval"]},
        )
    )


async def accepted(conn, objects: FakeObjectStore, uid: str, srv: str, crv: str, text: str):
    """Canonical Acceptance of a content object that storage holds, as the content read finds."""
    body = json.dumps(
        {"canonical_revision_id": crv, "blocks": [{"ref": "#/texts/0", "markdown": text}]}
    ).encode()
    ref = f"documents/{uid}/revisions/{crv}.json"
    objects.keys.add(ref)
    objects.content[ref] = body
    request_id = "req_" + crv.removeprefix("crv_")
    await conn.execute(
        "INSERT INTO request (request_id, tenant_id, kind, document_uid, source_revision_id, state,"
        " initiator, priority, adopted_version, adoption_sequence, trace_id) VALUES"
        " (%s, 't1', 'process', %s, %s, 'processing', 'source', 'normal', 'paper-pdf@1', 7, 't')",
        (request_id, uid, srv),
    )
    candidate = Candidate(ref=ref, sha256=hashlib.sha256(body).hexdigest(), size=len(body))
    assert await record_outcome(conn, request_id, "succeeded", None, None, candidate)


def heartbeat_mismatches() -> float:
    return sample(
        "kp_serving_repairs_requested_total", projection="retrieval", reason="heartbeat_mismatch"
    )


async def readiness(api: httpx.ASGITransport, document_id: str = "A") -> str:
    async with httpx.AsyncClient(
        transport=api, base_url="http://api", headers={"authorization": "Bearer s1"}
    ) as source:
        return (await source.get(f"/v1/documents/{document_id}")).json()["readiness"]


async def test_a_document_goes_to_ready_and_a_deletion_removes_it(conn, api, objects, tmp_path):
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accepted(conn, objects, uid, srv, "crv_1", "Rules for trips.")
    sdk = ProjectionClient("http://api", "retrieval", "retrieval", transport=api, sleep=no_wait)
    projection = MinimalProjection(sdk, str(tmp_path / "retrieval.db"), "b1")

    await projection.start()

    assert await readiness(api) == "ready"
    assert projection.lookup(uid) == "Rules for trips."
    assert (await sdk.builds())["b1"]["state"] == "serving"
    await projection.heartbeat()
    assert projection.repair is None

    later, later_srv = await document(conn, "B")  # accepted after the switch: a feed event
    await accepted(conn, objects, later, later_srv, "crv_b1", "Rules for meals.")
    while await projection.step():
        pass
    assert await readiness(api, "B") == "ready"
    assert projection.lookup(later) == "Rules for meals."

    await delete(conn)
    assert await enforce(conn) == {"held": 1}
    while await projection.step():
        pass

    assert projection.lookup(uid) is None
    assert (await mirror(conn))[0] == (uid, "s1/hr-all", "removed", "crv_1")
    assert await enforce(conn) == {"enforced": 1}
    await projection.heartbeat()
    assert projection.repair is None
    await sdk.aclose()


async def test_a_restart_resumes_from_its_database_without_reading_everything_again(
    conn, api, objects, tmp_path
):
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accepted(conn, objects, uid, srv, "crv_1", "Rules for trips.")
    sdk = ProjectionClient("http://api", "retrieval", "retrieval", transport=api, sleep=no_wait)
    path = str(tmp_path / "retrieval.db")
    first = MinimalProjection(sdk, path, "b1")
    await first.start()
    first.db.close()  # the process ends

    restarted = MinimalProjection(sdk, path, "b1")
    await restarted.start()

    assert not await restarted.step()  # nothing new on the feed
    assert restarted.lookup(uid) == "Rules for trips."
    await restarted.heartbeat()
    assert restarted.repair is None
    await sdk.aclose()


async def test_a_heartbeat_that_does_not_match_is_answered_by_a_repair_view(
    conn, api, objects, tmp_path
):
    await profile(conn, "retrieval")
    uids = []
    for name in ("A", "B", "C"):
        uid, srv = await document(conn, name)
        await accepted(conn, objects, uid, srv, f"crv_{name.lower()}1", f"Text {name}.")
        uids.append(uid)
    sdk = ProjectionClient("http://api", "retrieval", "retrieval", transport=api, sleep=no_wait)
    projection = MinimalProjection(sdk, str(tmp_path / "retrieval.db"), "b1")
    await projection.start()
    mismatches = heartbeat_mismatches()
    await projection.heartbeat()
    assert heartbeat_mismatches() == mismatches
    with projection.db:  # the store loses an entry silently
        projection.db.execute("DELETE FROM entry WHERE document_uid = ?", (uids[1],))

    await projection.heartbeat()  # a mismatch: the answer asks for a view, which is sent

    assert heartbeat_mismatches() == mismatches + 1

    assert [row[2] for row in await mirror(conn)] == ["included", "removed", "included"]
    await projection.heartbeat()
    assert projection.repair is None
    await sdk.aclose()


async def test_a_document_of_a_source_whose_profile_lacks_the_projection_is_not_stored(
    conn, api, objects, tmp_path
):
    await profile(conn, "llm-wiki")
    uid, srv = await document(conn)
    await accepted(conn, objects, uid, srv, "crv_1", "Rules for trips.")
    sdk = ProjectionClient("http://api", "retrieval", "retrieval", transport=api, sleep=no_wait)
    projection = MinimalProjection(sdk, str(tmp_path / "retrieval.db"), "b1")
    await projection.start()

    await projection.reconcile(uid, "s1")  # as a feed event for it would

    assert projection.lookup(uid) is None
    assert await mirror(conn) == []
    await sdk.aclose()


async def test_content_storage_lost_abandons_the_write_without_waiting_out_retry_after(
    conn, api, objects, tmp_path
):
    """Spec §5.9: `503 CONTENT_MISSING` is not retried; the Document waits for its next event."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accepted(conn, objects, uid, srv, "crv_1", "Rules for trips.")
    ref = f"documents/{uid}/revisions/crv_1.json"
    objects.keys.discard(ref)
    del objects.content[ref]
    waits: list[float] = []

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    sdk = ProjectionClient("http://api", "retrieval", "retrieval", transport=api, sleep=wait)
    projection = MinimalProjection(sdk, str(tmp_path / "retrieval.db"), "b1")

    await projection.start()

    assert waits == []
    assert projection.lookup(uid) is None
    assert await mirror(conn) == [(uid, "s1/hr-all", "removed", "crv_1")]
    await sdk.aclose()
