"""The reference projection's repair and recovery (#281): repair views (admission spec §7.4
Repair views, DR §5.4), the recovery after lost writes (§7.4 Lost writes), the re-bootstrap of
an expired cursor (DR A4, R-a) and the cursor reset after a restore (#57 design §7.2), on the
harness of test_reference_projection.py: the real api, the projection on its own database."""

import asyncio
import json
import logging
import re

import httpx
import pytest

from kp_admission import feed, serving
from kp_reference_projection import cli
from kp_reference_projection import projection as projection_module
from kp_reference_projection.projection import Projection
from kp_sdk import PlatformError
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_builds import local
from tests.admission.test_reference_projection import (
    entries,
    mirror,
    projection,
    readiness,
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


async def test_a_superseded_view_sends_no_more_pages_and_the_next_heartbeat_answers_the_request(
    conn, platform, store, reader, monkeypatch
):
    """A view captured later than this one started while this one's first page was on its way:
    the platform answers `superseded`. Nothing more of it is sent and nothing is captured
    again in that call; the request still stands, so the next heartbeat's view answers it."""
    monkeypatch.setattr(projection_module, "VIEW_PAGE", 1)
    await tampered(conn, platform, store, reader, "A", "B")
    answers: list[str] = []

    async def later_view_first(request: httpx.Request) -> httpx.Response | None:
        found = VIEW_PAGE.search(request.url.path)
        if not found or found["view"] == "later" or answers:
            return None
        # The clock that stamps the real views: the host's may run behind the database's.
        async with store.connection() as local:
            [(later,)] = await (await local.execute("SELECT clock_timestamp()")).fetchall()
        body = {"captured_at": later.isoformat(), "watermark": 0, "pages": 2}
        await reader.sdk.repair_page("b1", "later", 1, body | {"entries": []})
        response = await platform.asgi.handle_async_request(request)
        await response.aread()
        answers.append(json.loads(response.content)["error"]["details"][0]["metadata"]["reason"])
        return response

    platform.hooks.append(later_view_first)
    first = [view for view, _ in pages_sent(platform)]
    await reader.heartbeat()
    sent = [(view, page) for view, page in pages_sent(platform) if view != "later"]
    await reader.heartbeat()

    assert first == [] and answers == ["superseded"] and len(sent) == 1 and sent[0][1] == "1"
    assert (await reader.heartbeat())["b1"]["repair_requested"] is None
    await consistent(conn, store)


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

    assert await reader.work_once()  # the failed run again: its flush skips the old fact too
    first = await reader.heartbeat()
    second = await reader.heartbeat()

    assert not [r for r in platform.sent if r.url.path.endswith("/facts")]
    assert len({view for view, _ in pages_sent(platform)}) == 1
    assert first["b1"]["repair_requested"] is None  # a pending fact, not yet PENDING_MAX
    assert second["b1"]["repair_requested"] is None
    await consistent(conn, store)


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


async def restored_before_b2_replaced_b1(
    conn, platform, store, reader, retire: bool = True
) -> tuple[str, Projection]:
    """b2 replaced b1, b1 was retired at the end of its retention (unless not `retire`), then A
    was revised (b2 serves it). The platform's database is then restored to before b2 replaced
    b1: b1 serves again and b2 is unknown. Only the serving tables are rewound here; the
    Document's own records are not part of what this recovery puts back."""
    a, _ = await ready_document(conn, platform, reader, "A")
    b2 = projection(platform, store, "b2", retention_s=0)
    await b2.start()
    await settle(b2)
    if retire:
        await b2.retire_expired()
    await revised(conn, a, "srv_a2")
    platform.contents["crv_a2"] = ["# A2"]
    await accepted(conn, a, "srv_a2", "crv_a2")
    await settle(b2)
    assert await readiness(platform) == "ready"
    for table in ("serving_fact", "repair_page", "projection_attempt", "build"):
        await conn.execute(f"DELETE FROM {table} WHERE build_id = 'b2'")
    await conn.execute("UPDATE build SET state = 'serving' WHERE build_id = 'b1'")
    await serving.lose_writes(conn, 1)
    if retire:  # b1 serves A's older revision again; a retained b1 followed the feed to A2
        assert await readiness(platform) != "ready"
    return a, b2


async def test_after_lost_writes_the_builds_are_put_back_in_order_and_readiness_returns(
    conn, platform, store, reader
):
    _, b2 = await restored_before_b2_replaced_b1(conn, platform, store, reader)
    platform.sent.clear()

    await b2.heartbeat()  # b2: 404, so b2 was erased
    await b2.heartbeat()

    states = dict(await (await conn.execute("SELECT build_id, state FROM build")).fetchall())
    assert states == {"b1": "retired", "b2": "serving"}
    assert await readiness(platform) == "ready"
    assert await serving.writes_unrepaired(conn) == []
    steps = []
    for r in platform.sent:
        if r.method == "PUT" and "/builds/" in r.url.path:
            build_id = r.url.path.split("/builds/")[1].split("/")[0]
            kind = "view" if VIEW_PAGE.search(r.url.path) else json.loads(r.content)["state"]
            steps.append((build_id, kind))
    first = {step: steps.index(step) for step in reversed(steps)}
    assert first[("b2", "building")] < first[("b2", "view")] < first[("b2", "serving")]
    assert first[("b2", "serving")] < first[("b1", "retired")]
    [(phase,)] = await local(store, "SELECT recovery FROM reader")
    assert phase is None
    await consistent_build(conn, store, "b2")


async def test_retiring_before_the_switch_is_sent_again_fails_the_replaces_gate(
    conn, platform, store, reader
):
    """The order matters: retired first, b1 no longer serves, and b2's switch names it."""
    _, b2 = await restored_before_b2_replaced_b1(conn, platform, store, reader)
    await b2.sdk.report_build("b2", {"state": "building"})
    assert await b2.repair("b2") == "installed"
    await b2.sdk.report_build("b1", {"state": "retired"})
    [(seq, position)] = await local(
        store, "SELECT switch_seq, feed_position FROM switch WHERE build_id = 'b2'"
    )

    with pytest.raises(PlatformError) as refused:
        await b2.sdk.report_build(
            "b2",
            {"state": "serving", "switch_seq": seq, "replaces": "b1", "feed_position": position},
        )

    assert (refused.value.reason, refused.value.metadata) == ("GATE_FAILED", {"gate": "replaces"})


async def platform_builds(conn) -> dict[str, str]:
    return dict(await (await conn.execute("SELECT build_id, state FROM build")).fetchall())


async def consistent_build(conn, store, build_id: str) -> None:
    async with store.connection() as projection_conn:
        rows = await projection_conn.execute(
            "SELECT document_uid, resource_id, 'included', canonical_revision_id FROM entry"
            " WHERE build_id = %s AND markdown IS NOT NULL ORDER BY 1, 2",
            (build_id,),
        )
        stored = await rows.fetchall()
    rows = await conn.execute(
        "SELECT document_uid, resource_id, state, canonical_revision_id FROM serving_fact"
        " WHERE build_id = %s AND state <> 'removed' ORDER BY 1, 2",
        (build_id,),
    )
    assert await rows.fetchall() == stored


async def test_a_resent_switch_refused_until_caught_up_keeps_the_recovery_across_a_restart(
    conn, platform, store, reader
):
    """b1 is still retained locally, its retention over: retiring it before b2's switch is
    resent would leave the switch naming a Build the platform no longer serves."""
    _, b2 = await restored_before_b2_replaced_b1(conn, platform, store, reader, retire=False)

    async def behind_once(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/builds/b2") and b'"serving"' in request.content:
            if not behind_once.done:  # type: ignore[attr-defined]
                behind_once.done = True  # type: ignore[attr-defined]
                info = {"reason": "GATE_FAILED", "metadata": {"gate": "caught_up"}}
                error = {"code": 409, "status": "ABORTED", "message": "m", "details": [info]}
                return httpx.Response(409, json={"error": error})
        return None

    behind_once.done = False  # type: ignore[attr-defined]
    platform.hooks.append(behind_once)
    await b2.heartbeat()
    [(phase,)] = await local(store, "SELECT recovery FROM reader")
    held = dict(await (await conn.execute("SELECT build_id, state FROM build")).fetchall())
    restarted = projection(platform, store, "b2", retention_s=0)
    await restarted.start()
    await restarted.retire_expired()  # held back while the recovery runs
    await restarted.heartbeat()
    states = dict(await (await conn.execute("SELECT build_id, state FROM build")).fetchall())
    await restarted.retire_expired()  # once the recovery is done

    assert phase == "switches"
    assert held == {"b1": "serving", "b2": "building"}
    assert states == {"b1": "retained", "b2": "serving"}
    assert await platform_builds(conn) == {"b1": "retired", "b2": "serving"}
    assert await local(store, "SELECT recovery FROM reader") == [(None,)]
    assert await readiness(platform) == "ready"


async def test_a_recovery_resends_no_switch_while_the_reader_waits_for_a_cursor_reset(
    conn, platform, store, reader
):
    """Spec §7.4 Lost writes: a switch is resent with a position read after the cursor was
    rewound. A reader stopped on a cursor ahead of the feed has not been rewound yet."""
    _, b2 = await restored_before_b2_replaced_b1(conn, platform, store, reader)
    async with store.connection() as projection_conn:
        await projection_conn.execute("UPDATE reader SET halted_at = now()")

    await b2.heartbeat()
    waiting = await platform_builds(conn)
    reset = projection(platform, store, "b2", cursor_reset=(1, None))
    await reset.start()
    await reset.heartbeat()

    assert waiting == {"b1": "serving", "b2": "building"}
    assert await platform_builds(conn) == {"b1": "retired", "b2": "serving"}
    assert await local(store, "SELECT recovery FROM reader") == [(None,)]
