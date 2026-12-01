"""The projection's own database recreated empty or restored from a backup (#293, spec §7.4 "A
projection's own database lost or restored"): the Build it served is not reported again, and a
new Build replaces it."""

import json
import logging

import pytest

from kp_reference_projection import SCHEMA, cli
from kp_reference_projection.projection import Behind, Projection, Retired
from kp_sdk.projection import ProjectionClient
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_projection import (
    delete,
    enforce,
    found,
    no_wait,
    projection,
    readiness,
    ready_document,
    sample,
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


async def tables(conn, schema: str) -> list[str]:
    """Every table of `schema`, so one the schema adds later is backed up too."""
    rows = await conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = %s", (schema,))
    return [name for (name,) in await rows.fetchall()]


async def backed_up(store) -> None:
    """A backup of the projection's database: every table and both sequences."""
    async with store.connection() as conn:
        await conn.execute("DROP SCHEMA IF EXISTS backup CASCADE")
        await conn.execute("CREATE SCHEMA backup")
        for table in await tables(conn, "public"):
            await conn.execute(f"CREATE TABLE backup.{table} AS TABLE public.{table}")
        for sequence in ("fact_version", "switch_seq"):
            await conn.execute(f"CREATE TABLE backup.{sequence} AS TABLE public.{sequence}")


async def restored(store, ahead: int = 0) -> None:
    """The projection's database restored from the backup, its sequences `ahead` of the numbers
    its tables hold: a crash leaves gaps in a sequence (PostgreSQL, Sequence Manipulation
    Functions)."""
    async with store.connection() as conn, conn.transaction():
        for table in await tables(conn, "public"):
            await conn.execute(f"TRUNCATE public.{table}")
            await conn.execute(f"INSERT INTO public.{table} SELECT * FROM backup.{table}")
        for sequence in ("fact_version", "switch_seq"):
            await conn.execute(
                f"SELECT setval('public.{sequence}', last_value + %s, is_called)"
                f" FROM backup.{sequence}",
                (ahead,),
            )


async def switched(platform, store, build_id: str) -> Projection:
    """The projection asked to serve `build_id`, started and run until it serves."""
    p = projection(platform, store, build_id)
    await p.start()
    await settle(p)
    return p


def switches(platform, build_id: str) -> list[dict]:
    """The switches of `build_id` sent, with the answer each had."""
    sent = [
        json.loads(r.content)
        for r in platform.sent
        if r.method == "PUT" and r.url.path.endswith(f"/builds/{build_id}")
    ]
    return [b for b in sent if b["state"] == "serving"]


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


async def begun(platform, store, build_id: str) -> None:
    """A new Build started, its process ended before the switch: a restart mid-rebuild."""
    first = projection(platform, store, build_id)
    await first.start()
    await first.read_once()  # its Sources are still queued: no switch yet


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


@pytest.mark.parametrize("database", ["restored", "recreated"])
async def test_a_database_asked_for_a_build_the_platform_retired_sends_nothing(
    conn, platform, store, reader, database
):
    """b1 served when the backup was made; a new Build b3 retired it since."""
    await ready_document(conn, platform, reader, "A")
    await backed_up(store)
    await recreated(store)
    await begun(platform, store, "b3")
    await (restored(store) if database == "restored" else recreated(store))
    platform.sent.clear()

    with pytest.raises(Retired):
        await projection(platform, store, "b1").start()

    assert calls(platform) == [("GET", "/report/v1/builds")]
    assert await platform_builds(conn) == {"b1": "retired", "b3": "building"}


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


@pytest.mark.parametrize(
    ("after", "ahead"),
    [
        ("facts", 0),
        ("switch", 0),
        ("switch", 50),
        ("its own switch", 0),
        ("its own switch", 50),
        ("switched away", 50),
    ],
)
async def test_a_restored_database_asked_for_the_build_it_holds_sends_nothing(
    conn, platform, store, reader, after, ahead
):
    """After the restore point the platform took facts of b1, a switch back to it, the first
    switch of b2, a candidate when the backup was made, or the switch from b1 to b2."""
    await ready_document(conn, platform, reader, "A")
    named = "b2" if after == "its own switch" else "b1"
    candidate = projection(platform, store, "b2")
    if after == "switch":
        await switched(platform, store, "b2")
    elif after == "switched away":
        await candidate.start()
    elif after == "its own switch":  # its facts all written before the backup, its switch after
        await candidate.start()
        await candidate.read_once()
        while await candidate.work_once():
            pass
    await backed_up(store)
    if after == "facts":
        await ready_document(conn, platform, reader, "B")
    elif after == "switch":
        await switched(platform, store, "b1")
    else:
        await settle(candidate)
    await restored(store, ahead)
    platform.sent.clear()

    with pytest.raises(Behind) as ended:
        await projection(platform, store, named).start()

    assert (ended.value.build_id, ended.value.reason) == (named, "DATABASE_BEHIND")
    assert calls(platform) == [("GET", "/report/v1/builds")]


async def test_a_restore_that_lost_only_facts_numbered_below_its_sequence_goes_on_safely(
    conn, platform, store, reader
):
    """The limit of the check: a sequence that came back ahead of the facts the platform took
    after the restore point hides them. The Build goes on, and nothing it sends is older."""
    await ready_document(conn, platform, reader, "A")
    await backed_up(store)
    b, _ = await ready_document(conn, platform, reader, "B")
    await restored(store, ahead=50)
    [(top,)] = await (await conn.execute("SELECT max(fact_version) FROM serving_fact")).fetchall()
    platform.sent.clear()

    same = await switched(platform, store, "b1")
    await beat(same)

    assert versions_sent(platform) and min(versions_sent(platform)) > top
    assert await readiness(platform, "B") == "ready"
    await consistent_build(conn, store, "b1")
    assert (await beat(same))["b1"]["repair_requested"] is None


async def test_a_build_repaired_by_a_view_starts_again_on_its_database(
    conn, platform, store, reader
):
    """A view stamps its keys with a watermark from the sequence the Builds share, above the
    candidate's own facts once another number was taken after them: nothing was lost."""
    await ready_document(conn, platform, reader, "A")
    candidate = projection(platform, store, "b2")
    await candidate.start()
    await candidate.read_once()
    while await candidate.work_once():
        pass
    async with store.connection() as local:  # another Build's number, or a write rolled back
        await local.execute("SELECT nextval('fact_version')")
        [(own,)] = await (
            await local.execute("SELECT max(fact_version) FROM entry WHERE build_id = 'b2'")
        ).fetchall()
    assert await candidate.repair("b2") == "installed"
    assert (await candidate.sdk.builds())["b2"]["fact_version"] > own

    await projection(platform, store, "b2").start()  # a deploy before its next fact


@pytest.mark.parametrize("retained", [False, True])
async def test_a_recreated_database_rebuilds_in_a_new_build_once_the_lost_ones_are_retired(
    conn, platform, store, reader, retained
):
    """With `retained`, b2 had replaced b1 before the database was lost: b1 is still retained."""
    uid, _ = await ready_document(conn, platform, reader, "A")
    if retained:
        await switched(platform, store, "b2")
    lost = dict.fromkeys(["b1", "b2"] if retained else ["b1"], "retired")
    await recreated(store)

    await begun(platform, store, "b3")
    during = await platform_builds(conn), await readiness(platform)
    rebuild = await switched(platform, store, "b3")
    await beat(rebuild)

    # No query finds their data any more, so the start retires them, the serving one too (§7.4).
    assert during == (lost | {"b3": "building"}, "not_ready")
    [switch] = switches(platform, "b3")
    assert switch["replaces"] is None
    assert await platform_builds(conn) == lost | {"b3": "serving"}
    await served(conn, store, platform, "b3", uid)
    assert (await beat(rebuild))["b3"]["repair_requested"] is None


AFTER_THE_RESTORE_POINT = {
    # what the platform took after the backup: the Builds it ends with, the one b3 replaced
    "facts of b1": ({"b1": "retained", "b3": "serving"}, "b1"),
    "b2 switched, not held": ({"b1": "retained", "b2": "retired", "b3": "serving"}, None),
    "b2 switched, held as a candidate": (
        {"b1": "retained", "b2": "retained", "b3": "serving"},
        "b2",
    ),
    "b2 switched, held as a candidate, sequences ahead": (
        {"b1": "retained", "b2": "retained", "b3": "serving"},
        "b2",
    ),
    "b2 switched, held as a candidate, then replaced": (
        {"b1": "retained", "b2": "retained", "b3": "serving"},
        "b1",
    ),
    "b1 switched back": ({"b1": "retained", "b2": "retained", "b3": "serving"}, "b1"),
    "b1 retired": ({"b1": "retired", "b2": "retained", "b3": "serving"}, "b2"),
}


@pytest.mark.parametrize("after", AFTER_THE_RESTORE_POINT)
async def test_a_restored_database_rebuilds_in_a_new_build(conn, platform, store, reader, after):
    a, _ = await ready_document(conn, platform, reader, "A")
    uids = [a]
    b2 = projection(platform, store, "b2", retention_s=0)
    if after in ("b1 switched back", "b1 retired"):
        await switched(platform, store, "b2")  # b1 is retained
    elif after.startswith("b2 switched, held as a candidate"):
        await b2.start()  # reported building, its Sources not read yet
    await backed_up(store)
    if after == "facts of b1":
        uids.append((await ready_document(conn, platform, reader, "B"))[0])
    elif after == "b1 switched back":
        await switched(platform, store, "b1")
    elif after == "b1 retired":
        await b2.retire_expired()
    else:
        await b2.start()
        await settle(b2)
        if after.endswith("then replaced"):
            await switched(platform, store, "b1")
    await restored(store, ahead=50 if after.endswith("sequences ahead") else 0)
    [(top,)] = await (await conn.execute("SELECT max(fact_version) FROM serving_fact")).fetchall()
    platform.sent.clear()

    await begun(platform, store, "b3")
    rebuild = await switched(platform, store, "b3")
    for _ in range(2):
        await beat(rebuild)

    builds, replaced = AFTER_THE_RESTORE_POINT[after]
    assert await platform_builds(conn) == builds
    async with store.connection() as local:
        held = dict(await (await local.execute("SELECT build_id, state FROM build")).fetchall())
    assert held == builds  # the database took the platform's states
    [switch] = switches(platform, "b3")
    assert switch["replaces"] == replaced
    await served(conn, store, platform, "b3", *uids)
    assert versions_sent(platform) and min(versions_sent(platform)) > top  # none taken as older
    for build_id, state in builds.items():
        if state == "retained":  # held: their mirror agrees with the store again
            await consistent_build(conn, store, build_id)
    assert all(a["repair_requested"] is None for a in (await beat(rebuild)).values())


async def test_a_document_deleted_while_the_new_build_rebuilds_is_judged_and_holds_no_switch(
    conn, platform, store, reader
):
    """A Build left serving without its data would keep A in its mirror: the judgment would
    wait for it, and the new Build would fail `coverage` against it."""
    await ready_document(conn, platform, reader, "A")
    await ready_document(conn, platform, reader, "B")
    await recreated(store)
    await delete(conn, "A")

    await begun(platform, store, "b3")
    during = await enforce(conn)
    rebuild = await switched(platform, store, "b3")
    await beat(rebuild)

    assert during["enforced"] == 1
    assert (await platform_builds(conn))["b3"] == "serving"
    assert await readiness(platform, "B") == "ready"
    await consistent_build(conn, store, "b3")


async def test_content_deleted_after_the_restore_point_is_removed_once_the_reader_caught_up(
    conn, platform, store, reader
):
    """A restored store holds A again while the mirror says removed, so Source Deletion's
    judgment can call A enforced: the runbook holds the judgment and the query until the
    reader of the new Build's process caught up."""
    a, _ = await ready_document(conn, platform, reader, "A")
    b, _ = await ready_document(conn, platform, reader, "B")
    await backed_up(store)
    await delete(conn, "A")
    await settle(reader)
    await restored(store)
    assert sorted(await found(store, "body")) == sorted([a, b])
    [(mirror,)] = await (
        await conn.execute("SELECT state FROM serving_fact WHERE document_uid = %s", (a,))
    ).fetchall()
    assert mirror == "removed"

    rebuild = projection(platform, store, "b3")
    await rebuild.start()
    assert sample("kp_projection_reader_caught_up") == 0
    while await rebuild.read_once():
        pass
    assert sample("kp_projection_reader_caught_up") == 0  # at the head, A's removal waiting
    while a in await found(store, "body"):
        assert await rebuild.work_once()
    await rebuild.read_once()

    assert sample("kp_projection_reader_caught_up") == 1
    assert await found(store, "body") == [b]  # gone from the Build the database held
    async with store.connection() as local:  # the new Build's rebuild need not end first
        assert await (
            await local.execute(
                "SELECT 1 FROM work WHERE build_id = 'b3'"
                " UNION ALL SELECT 1 FROM source_work WHERE build_id = 'b3'"
            )
        ).fetchone()
