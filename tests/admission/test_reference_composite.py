"""The reference projection's composite product and its mini-batch (#282), on the harness of
test_reference_projection.py: the real api, the projection on its own database. A composite
Build keeps one store entry per source; the Documents of one Resource make one product, built
once N of them wait or the oldest waited T (DR A9, §5.2, B5 R-b, SC18)."""

import json

import pytest

from kp_reference_projection.projection import Projection
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_projection import (
    entries,
    mirror,
    projection,
    readiness,
    settle,
)
from tests.admission.test_serving import accepted, profile
from tests.admission.test_status import document

platform, pool, store = harness.platform, harness.pool, harness.store

pytestmark = pytest.mark.docker


async def composite(conn, platform, store, size: int = 2, wait_s: float = 3600, **options):
    """A composite Build in Source s1's first Knowledge Profile, started and serving."""
    await profile(conn, "retrieval")
    started = projection(
        platform, store, composite=True, batch_size=size, batch_wait_s=wait_s, **options
    )
    await started.start()
    await settle(started)
    return started


async def submitted(conn, platform, document_id: str, key: str = "hr-all") -> str:
    """A Document accepted with its first Canonical Revision, crv_<id>1."""
    uid, srv = await document(conn, document_id, key=key)
    platform.contents[f"crv_{document_id.lower()}1"] = [f"# {document_id}", f"{document_id} body"]
    await accepted(conn, uid, srv, f"crv_{document_id.lower()}1")
    return uid


def registrations(platform) -> list[list[str]]:
    """The Documents of each registration sent, in order."""
    return [
        sorted(fact["document_uid"] for fact in json.loads(request.content)["facts"])
        for request in platform.sent
        if request.url.path.endswith("/registrations")
    ]


async def test_two_documents_of_a_resource_register_at_once_and_are_both_included_and_ready(
    conn, platform, store
):
    p: Projection = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")

    await settle(p)

    assert registrations(platform) == [[d, e]]
    assert await mirror(conn) == [
        (d, "s1/hr-all", "included", "crv_d1"),
        (e, "s1/hr-all", "included", "crv_e1"),
    ]
    assert (await readiness(platform, "D"), await readiness(platform, "E")) == ("ready", "ready")
    assert [row[:3] for row in await entries(store)] == [
        (d, "s1/hr-all", "crv_d1"),
        (e, "s1/hr-all", "crv_e1"),
    ]
    assert (await p.heartbeat())["b1"]["repair_requested"] is None
