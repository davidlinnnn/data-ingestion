"""The projection's own database recreated empty or restored from a backup (#293, spec §7.4 "A
projection's own database lost or restored"): the Build it served is not reported again, and a
new Build replaces it."""

import json
import logging

import pytest

from kp_reference_projection import SCHEMA, cli
from kp_reference_projection.projection import Behind, Projection
from kp_sdk.projection import ProjectionClient
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_projection import (
    found,
    no_wait,
    projection,
    readiness,
    ready_document,
    settle,
)
from tests.admission.test_reference_repair import consistent_build, platform_builds

platform, pool, store, reader = harness.platform, harness.pool, harness.store, harness.reader

pytestmark = pytest.mark.docker


async def recreated(store) -> None:
    """The projection's database lost and created again, empty, at the same address."""
    async with store.connection() as conn:
        await conn.execute("DROP SCHEMA public CASCADE")
        await conn.execute("CREATE SCHEMA public")
        await conn.execute(SCHEMA)


TABLES = (
    "reader", "build", "switch", "work", "source_work", "backfilled", "entry", "registration",
    "attempt",
)  # fmt: skip


async def backed_up(store) -> None:
    """A backup of the projection's database: every table and both sequences."""
    async with store.connection() as conn:
        await conn.execute("DROP SCHEMA IF EXISTS backup CASCADE")
        await conn.execute("CREATE SCHEMA backup")
        for table in TABLES:
            await conn.execute(f"CREATE TABLE backup.{table} AS TABLE public.{table}")
        for sequence in ("fact_version", "switch_seq"):
            await conn.execute(f"CREATE TABLE backup.{sequence} AS TABLE public.{sequence}")


async def restored(store) -> None:
    """The projection's database restored from the backup."""
    async with store.connection() as conn, conn.transaction():
        for table in TABLES:
            await conn.execute(f"TRUNCATE public.{table}")
            await conn.execute(f"INSERT INTO public.{table} SELECT * FROM backup.{table}")
        for sequence in ("fact_version", "switch_seq"):
            await conn.execute(
                f"SELECT setval('public.{sequence}', last_value, is_called) FROM backup.{sequence}"
            )


async def switched(platform, store, build_id: str, **options) -> Projection:
    """The projection asked to serve `build_id`, started and run until it serves."""
    p = projection(platform, store, build_id, **options)
    await p.start()
    await settle(p)
    return p


def switches(platform, build_id: str) -> list[dict]:
    """The switches of `build_id` sent, with the answer each had."""
    return [
        json.loads(r.content)
        for r in platform.sent
        if r.method == "PUT"
        and r.url.path.endswith(f"/builds/{build_id}")
        and b'"serving"' in r.content
    ]


async def served(conn, store, platform, build_id: str, *uids: str) -> None:
    """`build_id` serves, and its store, the mirror and the query agree on the Documents."""
    assert (await platform_builds(conn))[build_id] == "serving"
    assert await readiness(platform) == "ready"
    await consistent_build(conn, store, build_id)
    assert sorted(await found(store, "body")) == sorted(uids)


def versions_sent(platform) -> list[int]:
    return [
        f["fact_version"]
        for r in platform.sent
        if r.method == "POST" and r.url.path.endswith(("/registrations", "/facts"))
        for f in json.loads(r.content)["facts"]
    ]


async def beat(p: Projection) -> dict:
    """One turn of the process's heartbeat loop: expired Builds retired, then the heartbeat."""
    await p.retire_expired()
    return await p.heartbeat()


def calls(platform) -> list[tuple[str, str]]:
    return [(r.method, r.url.path) for r in platform.sent]


async def test_a_recreated_database_asked_for_the_build_the_platform_holds_sends_nothing(
    conn, platform, store, reader
):
    await ready_document(conn, platform, reader, "A")
    await recreated(store)
    platform.sent.clear()

    with pytest.raises(Behind) as ended:
        await projection(platform, store, "b1").start()

    assert (ended.value.build_id, ended.value.reason) == ("b1", "BUILD_NOT_HELD")
    assert calls(platform) == [("GET", "/report/v1/builds")]


async def test_the_process_ends_4_naming_the_build_and_the_reason(
    conn, platform, store, reader, monkeypatch, caplog
):
    await ready_document(conn, platform, reader, "A")
    await recreated(store)
    monkeypatch.setattr(
        cli,
        "ProjectionClient",
        lambda *a: ProjectionClient(*a, transport=platform, sleep=no_wait, attempts=2),
    )

    with caplog.at_level(logging.ERROR, cli.__name__):
        code = await cli.run(
            "http://api", "retrieval", store.conninfo, "retrieval", "b1", 1, 1, 60, 0
        )

    assert code == 4
    [line] = [r.getMessage() for r in caplog.records if r.name == cli.__name__]
    assert "build_id=b1 reason=BUILD_NOT_HELD" in line
    assert "KP_PROJECTION_BUILD_ID" in line


@pytest.mark.parametrize("after", ["facts", "switch"])
async def test_a_restored_database_asked_for_the_build_it_holds_sends_nothing(
    conn, platform, store, reader, after
):
    """After the restore point the platform took facts of b1, or a switch back to it."""
    await ready_document(conn, platform, reader, "A")
    if after == "switch":
        await switched(platform, store, "b2")
    await backed_up(store)
    if after == "facts":
        await ready_document(conn, platform, reader, "B")
    else:
        await switched(platform, store, "b1")
    await restored(store)
    platform.sent.clear()

    with pytest.raises(Behind) as ended:
        await projection(platform, store, "b1").start()

    assert (ended.value.build_id, ended.value.reason) == ("b1", "DATABASE_BEHIND")
    assert calls(platform) == [("GET", "/report/v1/builds")]


@pytest.mark.parametrize("retained", [False, True])
async def test_a_recreated_database_rebuilds_in_a_new_build_that_replaces_the_serving_one(
    conn, platform, store, reader, retained
):
    """With `retained`, b2 had replaced b1 before the database was lost: b1 is still retained."""
    uid, _ = await ready_document(conn, platform, reader, "A")
    if retained:
        await switched(platform, store, "b2")
    serving, lost = ("b2", {"b1": "retired"}) if retained else ("b1", {})
    await recreated(store)

    rebuilt = await switched(platform, store, "b3")
    await beat(rebuilt)

    [switch] = switches(platform, "b3")
    assert switch["replaces"] == serving  # so the platform retained it at the switch
    # Their data gone with the database, the Builds replaced are then reported retired (§7.4).
    assert await platform_builds(conn) == lost | {serving: "retired", "b3": "serving"}
    await served(conn, store, platform, "b3", uid)
    assert (await beat(rebuilt))["b3"]["repair_requested"] is None


AFTER_THE_RESTORE_POINT = {
    # what the platform took after the backup: the Builds it ends with, the one b3 replaced
    "facts of b1": ({"b1": "retained", "b3": "serving"}, "b1"),
    "b2 switched, not held": ({"b1": "retained", "b2": "retired", "b3": "serving"}, "b2"),
    "b2 switched, held as a candidate": (
        {"b1": "retained", "b2": "retained", "b3": "serving"},
        "b2",
    ),
}


@pytest.mark.parametrize("after", AFTER_THE_RESTORE_POINT)
async def test_a_restored_database_rebuilds_in_a_new_build_that_replaces_the_serving_one(
    conn, platform, store, reader, after
):
    a, _ = await ready_document(conn, platform, reader, "A")
    uids = [a]
    candidate = projection(platform, store, "b2")
    if after == "b2 switched, held as a candidate":
        await candidate.start()  # reported building, its Sources not read yet
    await backed_up(store)
    if after == "facts of b1":
        uids.append((await ready_document(conn, platform, reader, "B"))[0])
    else:
        await candidate.start()
        await settle(candidate)
    await restored(store)
    [(top,)] = await (await conn.execute("SELECT max(fact_version) FROM serving_fact")).fetchall()
    platform.sent.clear()

    rebuilt = await switched(platform, store, "b3")
    for _ in range(2):
        await beat(rebuilt)

    builds, replaced = AFTER_THE_RESTORE_POINT[after]
    assert await platform_builds(conn) == builds
    [switch] = switches(platform, "b3")
    assert switch["replaces"] == replaced
    await served(conn, store, platform, "b3", *uids)
    assert versions_sent(platform) and min(versions_sent(platform)) > top  # none taken as older
    for build_id, state in builds.items():
        if state == "retained":  # held: their mirror agrees with the store again
            await consistent_build(conn, store, build_id)
    assert all(a["repair_requested"] is None for a in (await beat(rebuilt)).values())
