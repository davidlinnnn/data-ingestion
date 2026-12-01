"""DR §7's fault scenarios on the projection's side (#281): SC15, SC21, SC22 and SC23, with the
projection's own faults injected at the HTTP seam of #127's harness (SC16 is in
test_reference_repair.py). Each ends with the store, the platform's mirror and the query results
in agreement, and the enforcement judgment where a deletion is involved."""

# ruff: noqa: F811 (the fixtures of the query harness are imported by name)

import asyncio

import httpx
import pytest

from kp_admission import feed
from tests.admission.test_reference_projection import (
    CONTENT,
    delete,
    enforce,
    entries,
    mirror,
    projection,
    settle,
)
from tests.admission.test_reference_query import (  # noqa: F401 (fixtures)
    authorizer,
    client,
    found,
    platform,
    pool,
    reader,
    store,
)
from tests.admission.test_serving import accepted, aged
from tests.admission.test_status import document

pytestmark = pytest.mark.docker


async def agreed(conn, store, client) -> list[str]:
    """The store, the mirror and the query agree; returns the uids stored."""
    stored = await entries(store)
    held = [row for row in await mirror(conn) if row[2] != "removed"]
    assert held == [(uid, res, "included", crv) for uid, res, crv, _ in stored]
    uids = sorted({row[0] for row in stored})
    assert sorted(await found(client, "body")) == uids
    return uids


async def offered(conn, platform, name: str) -> str:
    """Document `name` accepted with content holding the word `body`; not read yet."""
    uid, srv = await document(conn, name, key="hr-all")
    platform.contents[f"crv_{name.lower()}1"] = [f"# {name}", "body"]
    await accepted(conn, uid, srv, f"crv_{name.lower()}1")
    return uid


def included_report(request: httpx.Request) -> bool:
    return request.url.path.endswith("/facts") and b'"included"' in request.content


async def crashed_on(reader, platform, hook) -> None:
    """Runs the next work item until `hook` parks it, then drops it, as a process that died."""
    parked = asyncio.Event()

    async def park(request: httpx.Request) -> None:
        if hook(request):
            parked.set()
            await asyncio.Event().wait()

    platform.hooks.append(park)
    run = asyncio.create_task(reader.work_once())
    await parked.wait()
    run.cancel()
    platform.hooks.remove(park)


async def test_sc15_a_deletion_while_a_confirmation_is_in_flight_and_the_process_dies(
    conn, platform, store, reader, client
):
    """The write landed and its confirmation was on its way when the process died; the Document
    was deleted meanwhile. The registration's `pending` fact holds the judgment until the
    restarted process removes the content."""
    await offered(conn, platform, "A")
    await reader.read_once()
    await crashed_on(reader, platform, included_report)
    await delete(conn, "A")

    while_present = await enforce(conn)
    restarted = projection(platform, store)
    await restarted.start()
    await settle(restarted)

    assert "enforced" not in while_present
    assert await agreed(conn, store, client) == []
    assert await enforce(conn) == {"enforced": 1}
    assert (await restarted.heartbeat())["b1"]["repair_requested"] is None


async def test_sc16_an_expired_cursor_bootstraps_again_and_removes_a_document_deleted_meanwhile(
    conn, platform, store, reader, client
):
    """The reader paused past the feed's retention while A was deleted (DR A4, R-a). The
    enumeration no longer returns A; only R-a reconciles it out of the store."""
    await offered(conn, platform, "A")
    b = await offered(conn, platform, "B")
    await settle(reader)
    await delete(conn, "A")
    await conn.execute("UPDATE change_feed_horizon SET position = %s", (await feed.head(conn),))
    c = await offered(conn, platform, "C")  # after the drop: read from the new start

    await settle(reader)

    assert await agreed(conn, store, client) == sorted([b, c])
    assert await enforce(conn) == {"enforced": 1}
    assert (await reader.heartbeat())["b1"]["repair_requested"] is None


async def test_sc21_a_repair_and_a_write_retried_across_it_converge(
    conn, platform, store, reader, client
):
    """A repair view is captured while a write is under way, and the write's confirmation is
    sent twice (its first answer lost). In #55's simulation the mark-and-sweep repair and the
    retries overwrote each other for 130-163 runs; here one view and one write converge."""
    uid = await offered(conn, platform, "A")
    viewed: list[str | None] = []
    answered_once = False

    async def view_during_content_read(request: httpx.Request) -> None:
        if CONTENT.fullmatch(request.url.path) and not viewed:
            viewed.append(await reader.repair("b1"))

    async def lose_first_answer(request: httpx.Request) -> httpx.Response | None:
        nonlocal answered_once
        if included_report(request) and not answered_once:
            answered_once = True
            await platform.asgi.handle_async_request(request)  # taken, its answer lost
            return httpx.Response(503)
        return None

    platform.hooks += [view_during_content_read, lose_first_answer]
    await settle(reader)

    assert viewed == ["installed"]
    assert await agreed(conn, store, client) == [uid]
    assert (await reader.heartbeat())["b1"]["repair_requested"] is None


async def test_sc22_a_confirmation_lost_in_a_crash_does_not_leave_pending_stuck(
    conn, platform, store, reader, client
):
    """The write succeeded and the process died before the platform took its confirmation; the
    `pending` fact ages past PENDING_MAX. The store keeps the confirmation unsent, so the
    restarted process sends it before it counts, and no repair is needed."""
    uid = await offered(conn, platform, "A")
    await reader.read_once()
    await crashed_on(reader, platform, included_report)
    await aged(conn, uid, "31 minutes")

    restarted = projection(platform, store)
    await restarted.start()
    beat = await restarted.heartbeat()
    await settle(restarted)

    assert beat["b1"]["repair_requested"] is None
    assert await agreed(conn, store, client) == [uid]


async def test_sc23_a_view_taken_during_a_write_then_a_deletion_then_the_write_lands(
    conn, platform, store, reader, client
):
    """The view lists the write's registration as `pending`; the Document is deleted before the
    write lands. Its confirmation, above the watermark, is a late landing, which keeps the
    deletion held until the deletion's own event removes the content."""
    await offered(conn, platform, "A")
    viewed: list[str | None] = []
    before_landing = {}

    async def view_then_delete(request: httpx.Request) -> None:
        if CONTENT.fullmatch(request.url.path) and not viewed:
            viewed.append(await reader.repair("b1"))
            await delete(conn, "A")
            before_landing.update(await enforce(conn))  # the content is about to be stored

    platform.hooks.append(view_then_delete)
    await reader.read_once()
    assert await reader.work_once()  # the write lands after the view and the deletion
    landed = await enforce(conn)
    await settle(reader)

    assert viewed == ["installed"]
    assert "enforced" not in before_landing
    assert "enforced" not in landed
    assert await agreed(conn, store, client) == []
    assert await enforce(conn) == {"enforced": 1}
    assert (await reader.heartbeat())["b1"]["repair_requested"] is None
