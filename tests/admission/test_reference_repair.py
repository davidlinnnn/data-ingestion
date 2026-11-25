"""The reference projection's repair and recovery (#281): repair views (admission spec §7.4
Repair views, DR §5.4), the recovery after lost writes (§7.4 Lost writes), the re-bootstrap of
an expired cursor (DR A4, R-a) and the cursor reset after a restore (#57 design §7.2), on the
harness of test_reference_projection.py: the real api, the projection on its own database."""

import pytest

from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_projection import entries, mirror, ready_document

platform, pool, store, reader = harness.platform, harness.pool, harness.store, harness.reader

pytestmark = pytest.mark.docker


async def consistent(conn, store) -> None:
    """The mirror holds exactly the store: each stored key `included` at its revision."""
    stored = [(uid, res, "included", crv) for uid, res, crv, _ in await entries(store)]
    assert await mirror(conn) == stored


async def test_a_tampered_store_is_repaired_by_the_next_heartbeat(conn, platform, store, reader):
    await ready_document(conn, platform, reader, "A")
    await ready_document(conn, platform, reader, "B")
    async with store.connection() as projection_conn:
        await projection_conn.execute(
            "UPDATE entry SET canonical_revision_id = 'crv_x' WHERE markdown = '# A\n\nbody'"
        )

    tampered = await reader.heartbeat()
    after = await reader.heartbeat()

    assert tampered["b1"]["repair_requested"]["reason"] == "heartbeat_mismatch"
    assert after["b1"]["repair_requested"] is None
    await consistent(conn, store)
    assert ("crv_x",) in [(e[2],) for e in await entries(store)]
