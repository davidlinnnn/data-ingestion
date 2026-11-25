"""The reference projection's repair and recovery (#281): repair views (admission spec §7.4
Repair views, DR §5.4), the recovery after lost writes (§7.4 Lost writes), the re-bootstrap of
an expired cursor (DR A4, R-a) and the cursor reset after a restore (#57 design §7.2), on the
harness of test_reference_projection.py: the real api, the projection on its own database."""

import asyncio
import logging
import re

import httpx
import pytest

from kp_admission import feed
from kp_reference_projection import cli
from kp_reference_projection import projection as projection_module
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_builds import local
from tests.admission.test_reference_projection import (
    delete,
    enforce,
    entries,
    mirror,
    projection,
    ready_document,
    sample,
    settle,
)
from tests.admission.test_serving import accepted, revised
from tests.admission.test_status import document

platform, pool, store, reader = harness.platform, harness.pool, harness.store, harness.reader

pytestmark = pytest.mark.docker
VIEW_PAGE = re.compile(r"/repair-views/(?P<view>[^/]+)/pages/(?P<page>\d+)$")


async def consistent(conn, store) -> None:
    """The mirror holds exactly the store: each stored key `included` at its revision, every
    other key a `removed` tombstone or nothing."""
    stored = [(uid, res, "included", crv) for uid, res, crv, _ in await entries(store)]
    assert [row for row in await mirror(conn) if row[2] != "removed"] == stored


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


def pages_sent(platform) -> list[tuple[str, str]]:
    """(view_id, page) of every repair view page sent, in order."""
    found = [VIEW_PAGE.search(r.url.path) for r in platform.sent]
    return [(m["view"], m["page"]) for m in found if m]


async def tampered(conn, platform, store, reader, *names: str) -> None:
    for name in names:
        await ready_document(conn, platform, reader, name)
    async with store.connection() as projection_conn:
        await projection_conn.execute("UPDATE entry SET canonical_revision_id = 'crv_x'")
    platform.sent.clear()  # the view sent before the first switch is not one of these


def discard_first_page(reason: str):
    async def hook(request: httpx.Request) -> httpx.Response | None:
        if VIEW_PAGE.search(request.url.path) and not hook.done:  # type: ignore[attr-defined]
            hook.done = True  # type: ignore[attr-defined]
            info = {"reason": "VIEW_DISCARDED", "metadata": {"reason": reason}}
            error = {"code": 409, "status": "ABORTED", "message": "m", "details": [info]}
            return httpx.Response(409, json={"error": error})
        return None

    hook.done = False  # type: ignore[attr-defined]
    return hook


@pytest.mark.parametrize("reason", ["expired", "fenced", "writes_lost"])
async def test_a_discarded_view_is_captured_again_by_the_next_heartbeat(
    conn, platform, store, reader, monkeypatch, reason
):
    monkeypatch.setattr(projection_module, "VIEW_PAGE", 1)
    await tampered(conn, platform, store, reader, "A", "B")
    platform.hooks.append(discard_first_page(reason))

    first = await reader.heartbeat()
    second = await reader.heartbeat()
    third = await reader.heartbeat()

    views = pages_sent(platform)
    assert first["b1"]["repair_requested"] and second["b1"]["repair_requested"]
    assert third["b1"]["repair_requested"] is None
    assert len(views) == 3 and views[0][1] == "1"  # the discarded page 1, then a whole view
    assert views[1][0] == views[2][0] != views[0][0]
    await consistent(conn, store)


async def test_a_superseded_view_sends_no_more_pages_and_is_not_captured_again(
    conn, platform, store, reader, monkeypatch
):
    monkeypatch.setattr(projection_module, "VIEW_PAGE", 1)
    await tampered(conn, platform, store, reader, "A", "B")
    platform.hooks.append(discard_first_page("superseded"))
    await reader.heartbeat()

    assert pages_sent(platform) == [(pages_sent(platform)[0][0], "1")]


async def test_a_view_in_transfer_answers_every_request_its_pages_and_heartbeats_carry(
    conn, platform, store, reader, monkeypatch
):
    monkeypatch.setattr(projection_module, "VIEW_PAGE", 1)
    await tampered(conn, platform, store, reader, "A", "B")
    held, release = asyncio.Event(), asyncio.Event()

    async def hold_last_page(request: httpx.Request) -> None:
        found = VIEW_PAGE.search(request.url.path)
        if found and found["page"] == "2" and not held.is_set():  # the first view's only
            held.set()
            await release.wait()

    platform.hooks.append(hold_last_page)
    repairing = asyncio.create_task(reader.heartbeat())
    await held.wait()
    during = await reader.heartbeat()  # the request stands while the view is in transfer
    release.set()
    await repairing
    after = await reader.heartbeat()

    assert during["b1"]["repair_requested"]["reason"] == "heartbeat_mismatch"
    assert after["b1"]["repair_requested"] is None
    assert len({view for view, _ in pages_sent(platform)}) == 1
    assert [page for _, page in pages_sent(platform)] == ["1", "2"]


async def test_a_view_is_sent_once_before_a_switch_and_not_again_when_the_switch_is_retried(
    conn, platform, store, reader
):
    await ready_document(conn, platform, reader, "A")
    b2 = projection(platform, store, "b2")
    await b2.start()

    async def refuse_first_switch(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/builds/b2") and b"serving" in request.content:
            if not refuse_first_switch.done:  # type: ignore[attr-defined]
                refuse_first_switch.done = True  # type: ignore[attr-defined]
                info = {"reason": "GATE_FAILED", "metadata": {"gate": "caught_up"}}
                error = {"code": 409, "status": "ABORTED", "message": "m", "details": [info]}
                return httpx.Response(409, json={"error": error})
        return None

    refuse_first_switch.done = False  # type: ignore[attr-defined]
    platform.hooks.append(refuse_first_switch)
    await settle(b2)
    await settle(b2)

    b2_calls = [r for r in platform.sent if "/builds/b2" in r.url.path]
    views = [i for i, r in enumerate(b2_calls) if VIEW_PAGE.search(r.url.path)]
    sent = [i for i, r in enumerate(b2_calls) if b"serving" in r.content]
    assert len(views) == 1 and len(sent) == 2
    assert views[0] < sent[0]
    async with conn.transaction():
        states = dict(await (await conn.execute("SELECT build_id, state FROM build")).fetchall())
    assert states == {"b1": "retained", "b2": "serving"}


async def test_a_fact_unsent_for_24_hours_is_not_sent_again_and_a_view_restates_it(
    conn, platform, store, reader
):
    async def facts_down(request: httpx.Request) -> httpx.Response | None:
        return httpx.Response(503) if request.url.path.endswith("/facts") else None

    platform.hooks.append(facts_down)
    uid, srv = await document(conn, "A")
    platform.contents["crv_a1"] = ["# A"]
    await accepted(conn, uid, srv, "crv_a1")
    await reader.read_once()
    assert await reader.work_once()  # stored; the run fails on its confirmation
    platform.hooks.clear()
    async with store.connection() as projection_conn:
        await projection_conn.execute(
            "UPDATE entry SET issued_at = issued_at - interval '25 hours' WHERE NOT reported"
        )
    platform.sent.clear()

    first = await reader.heartbeat()
    second = await reader.heartbeat()

    assert not [r for r in platform.sent if r.url.path.endswith("/facts")]
    assert len({view for view, _ in pages_sent(platform)}) == 1
    assert first["b1"]["repair_requested"] is None  # a pending fact, not yet PENDING_MAX
    assert second["b1"]["repair_requested"] is None
    await consistent(conn, store)


async def test_an_expired_cursor_bootstraps_again_and_removes_a_document_deleted_meanwhile(
    conn, platform, store, reader
):
    """SC16 (DR A4, R-a): the reader paused past the feed's retention while A was deleted.
    The enumeration no longer returns A; only R-a reconciles it out of the store."""
    a, _ = await ready_document(conn, platform, reader, "A")
    b, _ = await ready_document(conn, platform, reader, "B")
    await delete(conn, "A")
    await conn.execute("UPDATE change_feed_horizon SET position = %s", (await feed.head(conn),))
    c, srv_c = await document(conn, "C")  # accepted after the drop: read from the new start
    platform.contents["crv_c1"] = ["# C"]
    await accepted(conn, c, srv_c, "crv_c1")

    await settle(reader)

    assert [e[0] for e in await entries(store)] == sorted([b, c])
    await consistent(conn, store)
    assert await enforce(conn) == {"enforced": 1}
    assert (await reader.heartbeat())["b1"]["repair_requested"] is None


async def test_a_capture_waits_for_every_report_window_open_so_no_version_is_in_flight(
    conn, platform, store, reader
):
    """DR §5.4 step 1: fact_version comes from a sequence, outside any transaction, and every
    allocation happens inside a report window. A capture taken while one is open could read a
    watermark above a version whose row it cannot see yet."""
    await ready_document(conn, platform, reader, "A")
    platform.sent.clear()

    async with reader.reports.window():
        capturing = asyncio.create_task(reader.repair("b1"))
        await asyncio.sleep(0.2)
        waited = not capturing.done() and not pages_sent(platform)

    assert waited
    assert await capturing == "installed"
    await consistent(conn, store)


async def local_cursor(store) -> str:
    async with store.connection() as projection_conn:
        [(cursor,)] = await (await projection_conn.execute("SELECT cursor FROM reader")).fetchall()
    return cursor


async def test_a_cursor_reset_from_the_settings_rewinds_once_and_a_replay_changes_nothing(
    conn, platform, store, reader
):
    """#57 design §7.2: after a restore to T, positions after T are given again to new events,
    so a reader that does not rewind skips them. The stand-in: the saved cursor is moved past
    B's acceptance, as a reused position would leave it (docs/validation/57 measured that)."""
    a, _ = await ready_document(conn, platform, reader, "A")
    restore_point = await local_cursor(store)
    await revised(conn, a, "srv_a2")
    platform.contents["crv_a2"] = ["# A2"]
    await accepted(conn, a, "srv_a2", "crv_a2")
    await settle(reader)  # read after T: replayed by the rewind
    before = await local(store, "SELECT * FROM entry ORDER BY document_uid, resource_id")
    b, srv_b = await document(conn, "B")
    platform.contents["crv_b1"] = ["# B"]
    await accepted(conn, b, srv_b, "crv_b1")
    async with store.connection() as projection_conn:
        await projection_conn.execute("UPDATE reader SET cursor = %s", (await feed.head(conn),))

    rewound = projection(platform, store, cursor_reset=(1, restore_point))
    await rewound.start()
    at_start = await local_cursor(store)
    await settle(rewound)
    again = projection(platform, store, cursor_reset=(1, restore_point))  # a later restart
    await again.start()

    assert at_start == restore_point
    assert await local_cursor(store) > restore_point  # the same setting does not rewind again
    assert [e[0] for e in await entries(store)] == sorted([a, b])
    after = await local(store, "SELECT * FROM entry WHERE document_uid = %s", a)
    assert after == [row for row in before if row[1] == a]  # the replay rewrote nothing
    await consistent(conn, store)


async def test_a_refused_old_cursor_stops_the_reader_until_a_reset_even_across_a_restart(
    conn, platform, store, reader
):
    """#57 design §7.2: a cursor reported from before a restore answers 400 while the feed has
    not reached it. The reader stops and says so on a gauge; the 400 can stop answering, so the
    stop lasts until a reset."""
    await ready_document(conn, platform, reader, "A")
    head = await feed.head(conn)
    ahead = f"{int(head[:16], 16) + 1000:016x}{0:016x}"
    async with store.connection() as projection_conn:
        await projection_conn.execute("UPDATE reader SET cursor = %s", (ahead,))

    await reader.read_once()
    halted = sample("kp_projection_reader_halted")
    reads = len([r for r in platform.sent if r.url.path == "/read/v1/feed"])
    restarted = projection(platform, store)
    await restarted.start()
    await restarted.read_once()
    still = len([r for r in platform.sent if r.url.path == "/read/v1/feed"]) == reads
    reset = projection(platform, store, cursor_reset=(1, None))  # None: bootstrap again
    await reset.start()
    await settle(reset)

    assert halted == 1 and still
    assert sample("kp_projection_reader_halted") == 0
    assert await local_cursor(store) <= await feed.head(conn)
    await consistent(conn, store)


@pytest.mark.parametrize(
    ("number", "to", "expected"),
    [("2", "00ff", (2, "00ff")), ("3", "", (3, None)), (None, None, None)],
)
def test_the_cursor_reset_is_read_from_the_deployments_settings(
    monkeypatch, root_logging, number, to, expected
):
    for name, value in (
        ("KP_PROJECTION_CURSOR_RESET", number),
        ("KP_PROJECTION_CURSOR_RESET_TO", to),
    ):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    for name in ("KP_PLATFORM_URL", "KP_PROJECTION_CREDENTIAL", "KP_PROJECTION_DATABASE_URL"):
        monkeypatch.setenv(name, "x")
    seen = {}

    async def run(**settings):
        seen.update(settings)
        return 0

    monkeypatch.setattr(cli, "run", run)
    httpx_level = logging.getLogger("httpx").level
    try:
        assert cli.main() == 0
    finally:
        logging.getLogger("httpx").setLevel(httpx_level)  # main() quiets httpx process-wide
    assert seen["cursor_reset"] == expected


@pytest.mark.parametrize("number", ["0", "-1", "one"])
def test_a_cursor_reset_that_is_not_a_number_from_1_exits_2(monkeypatch, root_logging, number):
    monkeypatch.setenv("KP_PROJECTION_CURSOR_RESET", number)
    for name in ("KP_PLATFORM_URL", "KP_PROJECTION_CREDENTIAL", "KP_PROJECTION_DATABASE_URL"):
        monkeypatch.setenv(name, "x")
    httpx_level = logging.getLogger("httpx").level
    try:
        assert cli.main() == 2
    finally:
        logging.getLogger("httpx").setLevel(httpx_level)
