"""The reference projection's composite product and its mini-batch (#282), on the harness of
test_reference_projection.py: the real api, the projection on its own database. A composite
Build keeps one store entry per Document; the Documents of one Resource make one product, built
once N of them wait or the oldest waited T (DR A9, §5.2, B5 R-b, SC18)."""

import asyncio
import json
import logging

import httpx
import pytest

from kp_admission import feed, status
from kp_reference_projection import cli
from kp_reference_projection.projection import TRIES, Projection
from tests.admission import test_reference_projection as harness
from tests.admission import test_reference_query as query_harness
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
from tests.admission.test_reference_query import enriched, search, serve_content
from tests.admission.test_serving import accepted, profile, revised
from tests.admission.test_status import document

pool, store = harness.pool, harness.store
# The query harness's platform: its authz API lets the user read s1/hr-all.
authorizer, platform, client = (
    query_harness.authorizer,
    query_harness.platform,
    query_harness.client,
)

pytestmark = pytest.mark.docker


async def composite(conn, platform, store, size: int = 2, wait_s: float = 3600, **options):
    """A composite Build in Source s1's first Knowledge Profile, started and serving."""
    await profile(conn, "retrieval")
    started = projection(
        platform, store, composite=True, mini_batch_size=size, mini_batch_wait_s=wait_s, **options
    )
    await started.start()
    await settle(started)
    return started


async def submitted(conn, platform, document_id: str, key: str = "hr-all") -> str:
    """A Document accepted with its first Canonical Revision, crv_<id>1."""
    uid, srv = await document(conn, document_id, key=key)
    blocks = [f"# {document_id}", f"{document_id} body {document_id.lower()}term"]
    platform.contents[f"crv_{document_id.lower()}1"] = blocks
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
    assert json.loads(beat.content)["count"] == 2  # one per Document of the product


async def test_sc18_a_rebuild_registered_with_a_deleted_document_writes_nothing_then_drops_it(
    conn, platform, store, client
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
    sent = [request.url.path for request in platform.sent]
    refused, taken = [i for i, path in enumerate(sent) if path.endswith("/registrations")][1:]
    read = [i for i, path in enumerate(sent) if path.endswith("/revisions/crv_e2")]
    assert refused < taken < read[0] and len(read) == 1  # nothing read under the refused one
    assert await mirror(conn) == [
        (d, "s1/hr-all", "removed", "crv_d1"),
        (e, "s1/hr-all", "included", "crv_e2"),
    ]
    assert [row[:3] for row in await entries(store)] == [(e, "s1/hr-all", "crv_e2")]
    assert (await products(client, "dterm"), await products(client, "E")) == (
        [],
        [("s1/hr-all", [e])],
    )
    assert await enforce(conn) == {"enforced": 1}
    assert (await p.heartbeat())["b1"]["repair_requested"] is None


async def drain(p: Projection) -> None:
    """One worker, until nothing is due."""
    while await p.work_once():
        pass


async def test_a_document_arriving_during_its_products_run_waits_for_it_and_then_runs_once(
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


async def test_a_mini_batch_starts_at_n_documents_or_once_the_oldest_waited_t(
    conn, platform, store
):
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
    assert sample("kp_projection_mini_batch_waiting") == 2
    assert 0 < sample("kp_projection_mini_batch_wait_seconds") < 60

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
    assert (
        sample("kp_projection_mini_batch_waiting"),
        sample("kp_projection_mini_batch_wait_seconds"),
    ) == (
        0,
        0,
    )


async def test_documents_waiting_across_a_crash_in_their_mini_batch_are_all_written_after_it(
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

    restarted = projection(
        platform, store, composite=True, mini_batch_size=3, mini_batch_wait_s=3600
    )
    await restarted.start()
    await settle(restarted)

    assert registrations(platform)[-1] == [d, e, f, g]  # the mini-batch takes every one waiting
    assert [row[0] for row in await entries(store)] == sorted([d, e, f, g])
    assert await waiting(store) == []
    assert (await restarted.heartbeat())["b1"]["repair_requested"] is None


async def test_documents_waiting_below_n_across_a_restart_start_their_mini_batch_at_n(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=3)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)

    restarted = projection(
        platform, store, composite=True, mini_batch_size=3, mini_batch_wait_s=3600
    )
    await restarted.start()
    await settle(restarted)
    before = registrations(platform)
    f = await submitted(conn, platform, "F")
    await settle(restarted)

    assert (before, registrations(platform)) == ([], [[d, e, f]])


async def test_a_waiting_document_deleted_leaves_its_mini_batch_and_one_rebound_waits_anew(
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


async def test_a_document_rebound_out_of_a_product_is_removed_without_waiting_for_a_mini_batch(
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
    assert await waiting(store) == [(e, "s1/legal", "crv_e1")]  # its new product's mini-batch
    assert await readiness(platform, "E") == "not_ready"


async def test_a_document_deleted_from_a_product_is_removed_without_waiting_for_a_mini_batch(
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


async def test_a_removal_rewrites_its_product_with_the_documents_then_waiting(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    f = await submitted(conn, platform, "F")  # below N and within T
    await settle(p)

    await delete(conn, "D")
    await settle(p)

    # One rewrite, not two: the removal's takes F along rather than leave it for its N or T.
    assert registrations(platform)[1:] == [[e, f]]
    assert [row[0] for row in await entries(store)] == sorted([e, f])
    assert (await mirror(conn))[0][:3] == (d, "s1/hr-all", "removed")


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


async def test_a_document_revised_after_its_mini_batch_began_refuses_the_whole_registration_once(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    platform.contents["crv_d2"] = ["# D", "D body v2"]
    revised_once = asyncio.Event()

    async def revise_d_first(request: httpx.Request) -> None:
        if request.url.path.endswith("/registrations") and not revised_once.is_set():
            revised_once.set()  # after the mini-batch read the states, before it registers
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


async def products(client: httpx.AsyncClient, text: str, **fields) -> list[tuple[str, list[str]]]:
    response = await search(client, text, **fields)
    assert response.status_code == 200, response.text
    return [
        (hit["resource_id"], [document["document_uid"] for document in hit["documents"]])
        for hit in response.json()["results"]
    ]


async def test_a_product_is_one_result_matched_across_its_documents_quoting_no_disputed_block(
    conn, platform, store, client
):
    p = await composite(conn, platform, store, size=2)
    d, srv = await document(conn, "D")
    serve_content(platform, "crv_d1", enriched("crv_d1"))  # `motion`; `kinetic` only disputed
    await accepted(conn, d, srv, "crv_d1")
    e = await submitted(conn, platform, "E")
    await settle(p)

    response = (await search(client, "motion eterm")).json()  # one term in each Document
    [hit] = (await search(client, "kinetic")).json()["results"]

    assert [(r["resource_id"], r["stale"]) for r in response["results"]] == [("s1/hr-all", False)]
    assert [
        (s["document_uid"], s["source_revision_id"], s["canonical_revision_id"])
        for s in response["results"][0]["documents"]
    ] == [(d, srv, "crv_d1"), (e, e.replace("doc_", "srv_", 1), "crv_e1")]
    [speed] = (await search(client, "7.5")).json()["results"]
    assert [s["tables"] for s in speed["documents"]] == [
        [
            {"ref": "#/tables/0", "status": "disputed"},
            {"ref": "#/tables/1", "status": "unverified"},
        ],
        [],
    ]
    assert "7.5" in speed["snippet"]  # the unverified value, its status in its Document's entry
    assert "kinetic" not in hit["snippet"] and "42.7" not in hit["snippet"]
    assert "[withheld: disputed]" in hit["snippet"]
    await revised(conn, e, "srv_e2")
    platform.contents["crv_e2"] = ["# E v2"]
    await accepted(conn, e, "srv_e2", "crv_e2")
    await settle(p)  # E's new revision waits for its mini-batch: the product is stale
    assert await products(client, "motion") == [("s1/hr-all", [d, e])]
    assert await products(client, "motion", latest_only=True) == []


async def test_a_tampered_product_is_repaired_by_the_next_heartbeat_with_a_row_per_document(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    async with store.connection() as projection_conn:
        await projection_conn.execute(
            "UPDATE entry SET canonical_revision_id = 'crv_x' WHERE document_uid = %s", (d,)
        )

    tampered = await p.heartbeat()
    after = await p.heartbeat()

    assert tampered["b1"]["repair_requested"]["reason"] == "heartbeat_mismatch"
    assert after["b1"]["repair_requested"] is None
    [view] = [json.loads(r.content) for r in platform.sent if "/repair-views/" in r.url.path][-1:]
    assert [(row["document_uid"], row["canonical_revision_id"]) for row in view["entries"]] == [
        (d, "crv_x"),
        (e, "crv_e1"),
    ]
    assert await mirror(conn) == [
        (d, "s1/hr-all", "included", "crv_x"),
        (e, "s1/hr-all", "included", "crv_e1"),
    ]


async def attention(platform, document_id: str) -> list[tuple[str, str]]:
    async with httpx.AsyncClient(
        transport=platform.asgi, base_url="http://api", headers={"authorization": "Bearer s1"}
    ) as source:
        body = (await source.get(f"/v1/documents/{document_id}")).json()
    return [(item["kind"], item["track"]) for item in body["attention"]]


async def test_a_document_waiting_past_the_start_deadline_is_progress_stalled_on_the_projection(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d = await submitted(conn, platform, "D")
    await settle(p)
    before = await attention(platform, "D")

    # Past the pipeline's start_deadline_s (600 s) with no report after the `pending` one.
    await conn.execute("UPDATE projection_attempt SET reported_at = now() - interval '11 minutes'")

    assert reported(platform, d) == [("crv_d1", "pending", None)]
    assert (before, await attention(platform, "D")) == ([], [("progress_stalled", "retrieval")])


async def test_a_document_routed_again_during_its_products_run_is_not_left_pending(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=1)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    inside, release = asyncio.Event(), asyncio.Event()

    async def hold(request: httpx.Request) -> None:
        if request.url.path.endswith("/registrations") and not inside.is_set():
            inside.set()
            await release.wait()

    platform.hooks.append(hold)
    await revised(conn, e, "srv_e2")
    platform.contents["crv_e2"] = ["# E v2"]
    await accepted(conn, e, "srv_e2", "crv_e2")
    await p.read_once()
    run = asyncio.create_task(drain(p))  # E's product run, which registers D again
    await inside.wait()
    for _ in range(2):  # events of D, unchanged, routed while the run holds it
        await routed(conn, p, d)
    release.set()
    await run
    await settle(p)
    await conn.execute("UPDATE projection_attempt SET reported_at = now() - interval '11 minutes'")

    # D's last report is the route's `pending`; D is served at its Source Revision (#302).
    assert reported(platform, d)[-1][1] == "pending"
    assert await attention(platform, "D") == []


async def routed(conn, p: Projection, uid: str) -> None:
    """An event of `uid`, unchanged, read and routed."""
    async with conn.transaction():
        await feed.append(
            conn,
            "current_revision_changed",
            tenant_id="t1",
            source_id="s1",
            document_uid=uid,
            priority="normal",
        )
    await p.read_once()
    await drain(p)


async def test_a_document_routed_before_and_after_its_products_store_is_not_stalled(
    conn, platform, store
):
    """#302's reproduction: the second route deletes the waiting row and ends no `pending`."""
    p = await composite(conn, platform, store, size=1)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    stage = 0

    async def hook(request: httpx.Request) -> None:
        nonlocal stage
        if request.url.path.endswith("/registrations") and stage == 0:
            stage = 1  # D is registered and not yet written: the route leaves a `pending`
            await routed(conn, p, d)
        elif request.url.path.endswith("/facts") and stage == 1:
            stage = 2  # D is written: the route deletes the waiting row
            await routed(conn, p, d)

    platform.hooks.append(hook)
    await revised(conn, e, "srv_e2")
    platform.contents["crv_e2"] = ["# E v2"]
    await accepted(conn, e, "srv_e2", "crv_e2")
    await settle(p)
    await conn.execute("UPDATE projection_attempt SET reported_at = now() - interval '11 minutes'")

    assert stage == 2
    assert await waiting(store) == []
    assert reported(platform, d)[-1][1] == "pending"
    assert await attention(platform, "D") == []


async def test_a_pending_the_platform_did_not_take_is_sent_again_by_the_retried_route(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    down = True

    async def outage(request: httpx.Request) -> httpx.Response | None:
        reporting = request.url.path.endswith("/status-reports")
        return httpx.Response(503) if down and reporting else None

    platform.hooks.append(outage)
    d = await submitted(conn, platform, "D")
    await p.read_once()
    assert await p.work_once()  # the route waits D and its `pending` fails: retried
    lost = await waiting(store)
    down = False
    await settle(p)  # no new event of D
    await conn.execute("UPDATE projection_attempt SET reported_at = now() - interval '11 minutes'")

    assert lost == [(d, "s1/hr-all", "crv_d1")]
    # Past start_deadline_s: the platform holds D's `pending`, so its clock ran.
    assert await attention(platform, "D") == [("progress_stalled", "retrieval")]


async def test_a_document_whose_content_is_always_refused_is_given_up_and_the_others_are_written(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d = await submitted(conn, platform, "D")
    e, srv = await document(conn, "E")
    await accepted(conn, e, srv, "crv_e1")  # no content for crv_e1: refused with 404 each time
    given_up = sample("kp_projection_given_up_total", reason="CONTENT_REFUSED")

    await settle(p)

    assert sample("kp_projection_given_up_total", reason="CONTENT_REFUSED") - given_up == 1
    tried = [
        json.loads(request.content)
        for request in platform.sent
        if request.url.path.endswith("/status-reports")
        and json.loads(request.content)["document_uid"] == e
        and json.loads(request.content)["state"] == "failed"
    ]
    assert [b["error"]["retryable"] for b in tried] == [True] * (TRIES - 1) + [False]
    assert await mirror(conn) == [
        (d, "s1/hr-all", "included", "crv_d1"),
        (e, "s1/hr-all", "removed", "crv_e1"),  # its registrations ended, nothing stored
    ]
    assert await readiness(platform, "D") == "ready"
    assert await attention(platform, "E") == [("processing_failed", "retrieval")]
    assert await waiting(store) == []

    platform.contents["crv_e1"] = ["# E", "E body eterm"]
    await routed(conn, p, e)  # its next event starts it again
    await settle(p)
    await age(store)
    await settle(p)

    assert (await mirror(conn))[1] == (e, "s1/hr-all", "included", "crv_e1")
    assert (await readiness(platform, "E"), await attention(platform, "E")) == ("ready", [])


async def test_a_content_read_refused_with_403_fails_the_run_without_counting_against_the_document(
    conn, platform, store
):
    """#302: only `404` and `410` are the Document's own problem; another 4xx, such as a
    credential's, is retried with the whole run, as an outage is."""
    p = await composite(conn, platform, store, size=1)
    error = {"code": 403, "status": "PERMISSION_DENIED", "message": "m"}
    answer = httpx.Response(403, json={"error": error | {"details": [{"reason": "DENIED"}]}})
    refused = 0

    async def denied_once(request: httpx.Request) -> httpx.Response | None:
        nonlocal refused
        if request.url.path.endswith("/revisions/crv_d1") and not refused:
            refused += 1
            return answer
        return None

    platform.hooks.append(denied_once)
    before = sample("kp_projection_failures_total", step="product", reason="DENIED")
    counted = sample("kp_projection_failures_total", step="content", reason="CONTENT_REFUSED")
    d = await submitted(conn, platform, "D")
    await settle(p)  # the run fails, and is retried at once (retry_s 0)

    assert refused == 1
    assert sample("kp_projection_failures_total", step="product", reason="DENIED") - before == 1
    assert (
        sample("kp_projection_failures_total", step="content", reason="CONTENT_REFUSED") == counted
    )
    assert [r for r in reported(platform, d) if r[2] == "CONTENT_REFUSED"] == []
    assert (await mirror(conn), await readiness(platform, "D")) == (
        [(d, "s1/hr-all", "included", "crv_d1")],
        "ready",
    )


async def test_a_refused_document_is_tried_again_after_a_backoff_that_doubles(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=1, retry_s=60)
    e, srv = await document(conn, "E")
    await accepted(conn, e, srv, "crv_e1")  # no content for crv_e1: refused with 404 each time
    await settle(p)
    await settle(p)  # within its backoff: not tried again
    first = platform.reads("crv_e1")
    backoff = []
    for _ in range(2):
        async with store.connection() as projection_conn:
            [(seconds,)] = await (
                await projection_conn.execute(
                    "SELECT extract(epoch FROM not_before - now()) FROM waiting"
                )
            ).fetchall()
            backoff.append(float(seconds))
            await projection_conn.execute("UPDATE waiting SET not_before = now()")  # it passed
        await settle(p)

    assert (first, platform.reads("crv_e1")) == (1, 3)
    assert 50 < backoff[0] <= 60 and 110 < backoff[1] <= 120


async def test_a_composite_build_over_documents_already_served_backfills_by_product_and_switches(
    conn, platform, store, client
):
    await profile(conn, "retrieval")
    b1 = projection(platform, store)  # per Document
    await b1.start()
    d, e, f = [await submitted(conn, platform, name) for name in "DEF"]
    await settle(b1)
    before = backfills(platform)
    b2 = projection(
        platform, store, "b2", composite=True, mini_batch_size=4, mini_batch_wait_s=3600
    )
    await b2.start()

    await settle(b2)
    waited = (await platform_builds(conn), registered(platform, "b2"), backfills(platform))
    await age(store)
    await settle(b2)

    # Below N: the pass, and so the switch, wait for T, while b1 serves on.
    assert waited == ({"b1": "serving", "b2": "building"}, [], before)
    assert await platform_builds(conn) == {"b1": "retained", "b2": "serving"}
    assert (registered(platform, "b2"), backfills(platform)) == ([[d, e, f]], before + 1)
    assert await products(client, "dterm") == [("s1/hr-all", [d, e, f])]
    assert (await readiness(platform, "D"), await attention(platform, "D")) == ("ready", [])
    assert (await b2.heartbeat())["b2"]["repair_requested"] is None


async def platform_builds(conn) -> dict[str, str]:
    rows = await conn.execute("SELECT build_id, state FROM build ORDER BY build_id")
    return dict(await rows.fetchall())


def registered(platform, build_id: str) -> list[list[str]]:
    return [
        sorted(fact["document_uid"] for fact in json.loads(request.content)["facts"])
        for request in platform.sent
        if request.url.path.endswith(f"/builds/{build_id}/registrations")
    ]


def backfills(platform) -> int:
    """The backfill reports of Source s1 sent."""
    return sum(1 for r in platform.sent if r.url.path.endswith("/sources/s1/backfill"))


async def test_an_expired_cursor_bootstraps_again_and_removes_a_member_deleted_meanwhile(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d, e = await submitted(conn, platform, "D"), await submitted(conn, platform, "E")
    await settle(p)
    await delete(conn, "D")
    await conn.execute("UPDATE change_feed_horizon SET position = %s", (await feed.head(conn),))
    g = await submitted(conn, platform, "G")  # after the drop: read from the new start

    await settle(p)  # the store's source_id lets R-a find D, which the enumeration no longer lists
    await age(store)
    await settle(p)

    assert [row[:3] for row in await entries(store)] == [
        (e, "s1/hr-all", "crv_e1"),
        (g, "s1/hr-all", "crv_g1"),
    ]
    assert (await mirror(conn))[0][:3] == (d, "s1/hr-all", "removed")
    assert await enforce(conn) == {"enforced": 1}
    assert (await p.heartbeat())["b1"]["repair_requested"] is None


async def test_a_document_revised_while_it_waits_ends_served_with_no_attempt_left_open(
    conn, platform, store
):
    p = await composite(conn, platform, store, size=2)
    d = await submitted(conn, platform, "D")
    await settle(p)
    await revised(conn, d, "srv_d2")  # while crv_d1 waits: its `pending` is left behind
    platform.contents["crv_d2"] = ["# D v2"]
    await accepted(conn, d, "srv_d2", "crv_d2")
    await settle(p)
    await submitted(conn, platform, "E")
    await settle(p)

    await conn.execute(
        "UPDATE projection_attempt SET reported_at = reported_at - interval '11 minutes'"
    )

    assert [state for crv, state, _ in reported(platform, d) if crv == "crv_d1"] == ["pending"]
    assert (await readiness(platform, "D"), await attention(platform, "D")) == ("ready", [])


def main_with(monkeypatch, settings: dict[str, str]) -> tuple[int, dict]:
    for name in ("KP_PLATFORM_URL", "KP_PROJECTION_CREDENTIAL", "KP_PROJECTION_DATABASE_URL"):
        monkeypatch.setenv(name, "x")
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    seen: dict = {}

    async def run(**given):
        seen.update(given)
        return 0

    monkeypatch.setattr(cli, "run", run)
    httpx_level = logging.getLogger("httpx").level
    try:
        return cli.main(), seen
    finally:
        logging.getLogger("httpx").setLevel(httpx_level)  # main() quiets httpx process-wide


def test_the_composite_layout_and_its_mini_batch_are_read_from_the_settings(
    monkeypatch, root_logging
):
    for name in (
        "KP_PROJECTION_COMPOSITE",
        "KP_PROJECTION_MINI_BATCH_SIZE",
        "KP_PROJECTION_MINI_BATCH_WAIT_S",
    ):
        monkeypatch.delenv(name, raising=False)
    _, default = main_with(monkeypatch, {})
    code, seen = main_with(
        monkeypatch,
        {
            "KP_PROJECTION_COMPOSITE": "true",
            "KP_PROJECTION_MINI_BATCH_SIZE": "3",
            "KP_PROJECTION_MINI_BATCH_WAIT_S": "0",
        },
    )

    assert (default["composite"], default["mini_batch_size"], default["mini_batch_wait_s"]) == (
        False,
        10,
        300,
    )
    assert (code, seen["composite"], seen["mini_batch_size"], seen["mini_batch_wait_s"]) == (
        0,
        True,
        3,
        0,
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("KP_PROJECTION_COMPOSITE", "yes"),
        ("KP_PROJECTION_MINI_BATCH_SIZE", "0"),
        ("KP_PROJECTION_MINI_BATCH_SIZE", "ten"),
        ("KP_PROJECTION_MINI_BATCH_WAIT_S", "-1"),
    ],
)
def test_a_malformed_composite_setting_exits_2(monkeypatch, root_logging, name, value):
    assert main_with(monkeypatch, {name: value})[0] == 2


async def test_a_product_above_the_registration_limit_fails_before_registering_and_still_removes(
    conn, platform, store
):
    """#302: a registration takes 1–1000 facts and a product registers every member at once
    (DR §5.2), so a product of 1002 Documents cannot be registered. Its run fails with its own
    reason before sending one; a deletion from it is still removed."""
    p = await composite(conn, platform, store, size=1000, retry_s=3600)
    first = [await submitted(conn, platform, f"N{i:04}") for i in range(1000)]
    await settle(p)  # 1000, the most one registration takes: written
    await submitted(conn, platform, "Y")
    await submitted(conn, platform, "Z")
    await settle(p)
    await age(store)
    sent = len(registrations(platform))
    before = sample("kp_projection_failures_total", step="product", reason="TooManyDocuments")
    await settle(p)  # the mini-batch is due: the run fails, retried after retry_s
    failed = sample("kp_projection_failures_total", step="product", reason="TooManyDocuments")
    refused = len(registrations(platform)) - sent

    await delete(conn, "N0000")
    await settle(p)  # its narrowing run removes it, then fails again with 1001 left
    removed = [row for row in await mirror(conn) if row[0] == first[0]]

    assert sent == 1 and refused == 0  # nothing sent past the limit
    assert failed - before == 1
    assert removed == [(first[0], "s1/hr-all", "removed", "crv_n00001")]
    assert sample("kp_projection_failures_total", step="product", reason="TooManyDocuments") == (
        failed + 1
    )


async def test_a_document_whose_content_storage_lost_is_given_up_at_once(conn, platform, store):
    """Spec §5.9: no retry repairs a lost object; the Document waits for its next event."""
    p = await composite(conn, platform, store, size=2)
    await submitted(conn, platform, "D")
    e, srv = await document(conn, "E")
    lost = {"code": 503, "status": "UNAVAILABLE", "message": "m"}
    lost["details"] = [{"reason": "CONTENT_MISSING"}]

    async def storage_lost(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/revisions/crv_e1"):
            return httpx.Response(503, headers={"retry-after": "3600"}, json={"error": lost})
        return None

    platform.hooks.append(storage_lost)
    await accepted(conn, e, srv, "crv_e1")
    await settle(p)

    tried = [
        json.loads(request.content)["error"]
        for request in platform.sent
        if request.url.path.endswith("/status-reports")
        and json.loads(request.content)["document_uid"] == e
        and json.loads(request.content)["state"] == "failed"
    ]
    assert [(t["reason"], t["retryable"]) for t in tried] == [("CONTENT_MISSING", False)]
    assert platform.reads("crv_e1") == 1
    assert await readiness(platform, "D") == "ready"
    assert await waiting(store) == []
