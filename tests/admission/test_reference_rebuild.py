"""Two recoveries #281 left open (#281 follow-up): the projection's own database recreated empty
while the platform still serves its Build, and lost writes that rewind the platform past more
than one switch, with the Builds between retired locally."""

import pytest

from kp_admission import serving
from kp_reference_projection import SCHEMA
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_projection import (
    projection,
    readiness,
    ready_document,
    settle,
)
from tests.admission.test_reference_repair import consistent_build, platform_builds
from tests.admission.test_serving import accepted, revised

platform, pool, store, reader = harness.platform, harness.pool, harness.store, harness.reader

pytestmark = pytest.mark.docker


async def recreated(store) -> None:
    """The projection's database lost and created again, empty, at the same address."""
    async with store.connection() as conn:
        await conn.execute("DROP SCHEMA public CASCADE")
        await conn.execute("CREATE SCHEMA public")
        await conn.execute(SCHEMA)


async def test_a_recreated_database_serving_the_same_build_converges(conn, platform, store, reader):
    await ready_document(conn, platform, reader, "A")
    await recreated(store)

    restarted = projection(platform, store, "b1")
    await restarted.start()
    await settle(restarted)
    await restarted.heartbeat()
    await restarted.heartbeat()

    assert await platform_builds(conn) == {"b1": "serving"}
    assert await readiness(platform) == "ready"
    await consistent_build(conn, store, "b1")


async def test_a_recreated_database_with_a_new_build_replaces_the_serving_one(
    conn, platform, store, reader
):
    await ready_document(conn, platform, reader, "A")
    await recreated(store)

    rebuilt = projection(platform, store, "b2")
    await rebuilt.start()
    await settle(rebuilt)
    await rebuilt.heartbeat()

    assert (await platform_builds(conn))["b2"] == "serving"
    assert await readiness(platform) == "ready"
    await consistent_build(conn, store, "b2")


async def test_lost_writes_past_two_switches_with_the_builds_between_retired_locally(
    conn, platform, store, reader
):
    """b2 replaced b1, b3 replaced b2, each retired at once; the platform is then restored to
    before b2 replaced b1: b1 serves again, b2 and b3 are unknown to it."""
    a, _ = await ready_document(conn, platform, reader, "A")
    b2 = projection(platform, store, "b2", retention_s=0)
    await b2.start()
    await settle(b2)
    await b2.retire_expired()
    b3 = projection(platform, store, "b3", retention_s=0)
    await b3.start()
    await settle(b3)
    await b3.retire_expired()
    await revised(conn, a, "srv_a2")
    platform.contents["crv_a2"] = ["# A2"]
    await accepted(conn, a, "srv_a2", "crv_a2")
    await settle(b3)
    assert await platform_builds(conn) == {"b1": "retired", "b2": "retired", "b3": "serving"}
    for table in ("serving_fact", "repair_page", "projection_attempt", "build"):
        await conn.execute(f"DELETE FROM {table} WHERE build_id IN ('b2', 'b3')")
    await conn.execute("UPDATE build SET state = 'serving' WHERE build_id = 'b1'")
    await serving.lose_writes(conn, 1)

    for _ in range(3):
        await b3.heartbeat()

    assert (await platform_builds(conn))["b3"] == "serving"
    assert (await platform_builds(conn))["b1"] == "retired"
    assert await readiness(platform) == "ready"
    await consistent_build(conn, store, "b3")
