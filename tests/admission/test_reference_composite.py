"""The reference projection's composite product and its mini-batch (#282), on the harness of
test_reference_projection.py: the real api, the projection on its own database. A composite
Build keeps one store entry per source; the Documents of one Resource make one product, built
once N of them wait or the oldest waited T (DR A9, §5.2, B5 R-b, SC18)."""

import asyncio
import json

import httpx
import pytest

from kp_admission import feed, status
from kp_reference_projection.projection import Projection
from tests.admission import test_reference_projection as harness
from tests.admission.test_reference_projection import (
    delete,
    enforce,
    entries,
    mirror,
    projection,
    readiness,
    sample,
    settle,
)
from tests.admission.test_serving import accepted, profile, revised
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
    [beat] = [r for r in platform.sent if r.url.path.endswith("/heartbeats")][-1:]
    assert json.loads(beat.content)["count"] == 2  # one per source of the product


async def test_sc18_a_rebuild_registered_with_a_deleted_source_writes_nothing_then_drops_it(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=1)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    await revised(conn, e, "srv_e2")
    platform.contents["crv_e2"] = ["# E", "E body v2"]
    deleted = asyncio.Event()

    async def delete_d_first(request: httpx.Request) -> None:
        if request.url.path.endswith("/registrations") and not deleted.is_set():
            deleted.set()  # D is deleted between the rebuild's state reads and its registration
            await delete(conn, "D")

    platform.hooks.append(delete_d_first)
    await accepted(conn, e, "srv_e2", "crv_e2")
    await settle(p)

    assert registrations(platform)[1:] == [[d, e], [e]]
    assert platform.reads("crv_e2") == 1  # nothing written under the refused registration
    assert await mirror(conn) == [
        (d, "s1/hr-all", "removed", "crv_d1"),
        (e, "s1/hr-all", "included", "crv_e2"),
    ]
    assert [row[:3] for row in await entries(store)] == [(e, "s1/hr-all", "crv_e2")]
    assert await enforce(conn) == {"enforced": 1}
    assert (await p.heartbeat())["b1"]["repair_requested"] is None


async def drain(p: Projection) -> None:
    """One worker, until nothing is due."""
    while await p.work_once():
        pass


async def test_a_source_arriving_during_its_products_run_waits_for_it_and_then_runs_once(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=1)
    d = await submitted(conn, platform, "D")
    await p.read_once()
    e = await submitted(conn, platform, "E")  # its event comes while D's run holds the product
    inside, release = asyncio.Event(), asyncio.Event()
    running = most = 0

    async def hold(request: httpx.Request) -> None:
        nonlocal running, most
        if not request.url.path.endswith("/registrations"):
            return
        running += 1
        most = max(most, running)
        if not inside.is_set():
            inside.set()
            await release.wait()
        running -= 1

    platform.hooks.append(hold)
    first = asyncio.create_task(drain(p))
    await inside.wait()
    await p.read_once()
    await drain(p)  # a second worker: E's route, and nothing more while D's run holds
    release.set()
    await first
    await settle(p)

    assert most == 1  # without the claim on the product it is 2 (checked by mutation)
    assert registrations(platform) == [[d], [d, e]]
    assert [row[:3] for row in await entries(store)] == [
        (d, "s1/hr-all", "crv_d1"),
        (e, "s1/hr-all", "crv_e1"),
    ]
    assert (await p.heartbeat())["b1"]["repair_requested"] is None


async def rebind(conn, uid: str, key: str) -> None:
    """As the rebind of #205 will record it: the binding and its narrowing event, together."""
    async with conn.transaction():
        await conn.execute(
            "UPDATE document SET resource_id = %s WHERE document_uid = %s", (f"s1/{key}", uid)
        )
        await feed.append(
            conn,
            "inclusion_changed",
            tenant_id="t1",
            source_id="s1",
            document_uid=uid,
            priority="narrowing",
        )
    await status.refresh(conn, [uid])


async def waiting(store) -> list[tuple]:
    async with store.connection() as conn:
        rows = await conn.execute(
            "SELECT document_uid, resource_id, canonical_revision_id FROM waiting"
            " ORDER BY document_uid"
        )
        return await rows.fetchall()


async def age(store) -> None:
    """The oldest wait passes T."""
    async with store.connection() as conn:
        await conn.execute("UPDATE waiting SET since = since - interval '2 hours'")


async def test_a_batch_starts_at_n_documents_or_once_the_oldest_waited_t(conn, platform, store):
    p = await composite(conn, platform, store, size=3, wait_s=3600)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    await feed.observe(conn)

    assert registrations(platform) == []
    assert (await readiness(platform, "D"), await readiness(platform, "E")) == (
        "not_ready",
        "not_ready",
    )
    lag = {"projection": "retrieval"}
    assert sample("kp_feed_consumer_lag_seconds", **lag) == 0  # the cursor went on and was sent
    assert sample("kp_projection_batch_waiting") == 2
    assert 0 < sample("kp_projection_batch_wait_seconds") < 60

    f = await submitted(conn, platform, "F")
    await settle(p)
    assert registrations(platform) == [[d, e, f]]

    g = await submitted(conn, platform, "G")
    await settle(p)
    assert (registrations(platform)[1:], await waiting(store)) == ([], [(g, "s1/hr-all", "crv_g1")])
    await age(store)
    await settle(p)

    assert registrations(platform)[1:] == [[d, e, f, g]]
    assert await readiness(platform, "G") == "ready"
    assert (sample("kp_projection_batch_waiting"), sample("kp_projection_batch_wait_seconds")) == (
        0,
        0,
    )


async def test_documents_waiting_across_a_crash_in_their_batch_are_all_written_after_it(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=3)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    entered = asyncio.Event()

    async def crash_point(request: httpx.Request) -> None:
        if request.url.path.endswith("/registrations"):
            entered.set()
            await asyncio.Event().wait()  # the process dies here

    platform.hooks.append(crash_point)
    f = await submitted(conn, platform, "F")
    await p.read_once()
    run = asyncio.create_task(drain(p))
    await entered.wait()
    run.cancel()
    platform.hooks.clear()
    g = await submitted(conn, platform, "G")  # while the process is down

    restarted = projection(platform, store, composite=True, batch_size=3, batch_wait_s=3600)
    await restarted.start()
    await settle(restarted)

    assert registrations(platform)[-1] == [d, e, f, g]  # the batch takes every one waiting
    assert [row[0] for row in await entries(store)] == sorted([d, e, f, g])
    assert await waiting(store) == []
    assert (await restarted.heartbeat())["b1"]["repair_requested"] is None


async def test_a_waiting_document_deleted_leaves_its_batch_and_one_rebound_waits_anew(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    await submitted(conn, platform, "D")
    e = await submitted(conn, platform, "E", key="legal")
    await settle(p)
    await delete(conn, "D")
    await rebind(conn, e, "hr-all")
    await settle(p)

    assert await waiting(store) == [(e, "s1/hr-all", "crv_e1")]
    f = await submitted(conn, platform, "F")
    await settle(p)

    assert registrations(platform) == [[e, f]]
    assert await mirror(conn) == [
        (e, "s1/hr-all", "included", "crv_e1"),
        (f, "s1/hr-all", "included", "crv_f1"),
    ]  # D has no fact at all, so none `included`
    assert await enforce(conn) == {"enforced": 1}


async def test_a_source_rebound_out_of_a_product_is_removed_without_waiting_for_a_batch(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)

    await rebind(conn, e, "legal")
    await settle(p)

    assert registrations(platform)[1:] == [[d]]  # the product rewritten from D alone
    assert await mirror(conn) == [
        (d, "s1/hr-all", "included", "crv_d1"),
        (e, "s1/hr-all", "removed", "crv_e1"),
    ]
    assert await waiting(store) == [(e, "s1/legal", "crv_e1")]  # its new product's batch
    assert await readiness(platform, "E") == "not_ready"


async def test_a_source_deleted_from_a_product_is_removed_without_waiting_for_a_batch(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    await delete(conn, "D")
    held = await enforce(conn)

    await settle(p)

    assert held == {"held": 1}
    assert registrations(platform)[1:] == [[e]]
    assert await mirror(conn) == [
        (d, "s1/hr-all", "removed", "crv_d1"),
        (e, "s1/hr-all", "included", "crv_e1"),
    ]
    assert await enforce(conn) == {"enforced": 1}


def reported(platform, uid: str) -> list[tuple[str, str, str | None]]:
    """The attempt reports sent for `uid`: (canonical revision, state, reason)."""
    bodies = [
        json.loads(request.content)
        for request in platform.sent
        if request.url.path.endswith("/status-reports")
    ]
    return [
        (b["canonical_revision_id"], b["state"], (b["error"] or {}).get("reason"))
        for b in bodies
        if b["document_uid"] == uid
    ]


async def test_a_source_revised_after_its_batch_began_refuses_the_whole_registration_once(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    platform.contents["crv_d2"] = ["# D", "D body v2"]
    revised_once = asyncio.Event()

    async def revise_d_first(request: httpx.Request) -> None:
        if request.url.path.endswith("/registrations") and not revised_once.is_set():
            revised_once.set()  # after the batch read the states, before it registers
            await revised(conn, d, "srv_d2")
            await accepted(conn, d, "srv_d2", "crv_d2")

    platform.hooks.append(revise_d_first)
    await settle(p)

    assert registrations(platform) == [[d, e], [d, e]]
    assert platform.reads("crv_d1") == 0  # nothing written under the refused registration
    assert await mirror(conn) == [
        (d, "s1/hr-all", "included", "crv_d2"),
        (e, "s1/hr-all", "included", "crv_e1"),
    ]
    assert reported(platform, e) == [
        ("crv_e1", "pending", None),
        ("crv_e1", "running", None),
        ("crv_e1", "succeeded", None),
    ]
    assert reported(platform, d)[2:] == [
        ("crv_d1", "failed", "SUPERSEDED"),
        ("crv_d2", "running", None),
        ("crv_d2", "succeeded", None),
    ]
    assert await waiting(store) == []
