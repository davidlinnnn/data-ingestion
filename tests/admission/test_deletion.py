"""Source Deletion (#98, admission spec §5.8, §8): the admission rules prototype's scenarios 14, 15
and 19 as acceptance tests over the platform API, the enforcement judgment on the handoff records
(§7.4, #414) and its gauge, and scenario 4, a resend beside the scan.

Where the prototype differs from the current spec, the spec wins: since ADR-0014 there is no
serving-time block, so the call records the deletion and the Document reads `deleting` at once
(scenario 14's "still ready after received" step has no counterpart), and `deleted` from the
judgment (ADR-0017; the rest of what a Source sees is test_deletion_shown's). Scenario 19's
batch 404 is #250's retention."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import psycopg
import pytest
from prometheus_client import REGISTRY
from psycopg_pool import AsyncConnectionPool

from kp_admission import (
    adoption,
    deletion,
    gauges,
    handoff,
    handoff_declare,
    knowledge_profile,
    scan,
)
from kp_admission.api import ShownError, app
from kp_admission.authz import AllowAll
from kp_admission.batches import Intake
from kp_admission.dispatcher import dispatch_due
from kp_admission.requests import record_outcome
from kp_admission.storage import FakeObjectStore
from tests.admission.support import PIPELINES, candidate, stored_error
from tests.admission.test_batches import (
    C1,
    CREDENTIALS,
    PDF,
    SOURCES,
    A,
    file,
    of,
    processed,
    submit,
    upload,
)
from tests.admission.test_handoff import accept, acknowledged, take, waiting
from tests.admission.test_handoff import delete as handoff_delete
from tests.admission.test_handoff import document as handoff_document
from tests.admission.test_status import credential, digest

pytestmark = pytest.mark.docker


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as connections:
        yield connections


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture
def api(pool, store):
    """A client per bearer token: hr-km and s1 are Sources, a pipeline's track its reporter."""
    application = app(
        AllowAll(pool),
        {digest(track): track for track in PIPELINES},
        CREDENTIALS | {digest("s1"): credential("s1")},
        pool,
        Intake(store, SOURCES),
        pipelines={digest(track): p for track, p in PIPELINES.items()},
    )

    def connect(token: str = "hr-km") -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {token}"},
        )

    return connect


@pytest.fixture
async def platform(api, conn):
    async with api() as hr:
        assert (await hr.put("/v1/resources/hr-all")).status_code == 201
    await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@1")


async def enforce(conn, now: datetime | None = None):
    return await deletion.enforce(conn, now or datetime.now(UTC), restore=0)


async def started(start_input: dict) -> str:
    return f"run-{start_input['request_id']}"


# A delete request's fields (§5.5): a process request's.
DELETE_REQUEST = (
    "request_id kind state phase document_id document_uid source_revision_id source_version"
    " initiator retry_of retried_by batch_id created_at updated_at terminal_at projections error"
    " trace_id details"
).split()


async def test_14_a_deletion_applies_at_once_repeats_and_a_new_c_is_a_new_generation(
    platform, api, store, conn
):
    async with api() as hr:
        _, first = await submit(hr, store, [C1])
        await processed(conn, of(first.json(), "C")["request_id"], "accepted")
        c2 = C1 | {"source_version": "2", "files": [file("c.pdf", "c-2", PDF)]}
        before = (await hr.post("/v1/batches", json={"items": [c2]})).json()
        upload(store, before, [c2])
        old_uid = of(before, "C")["document_uid"]

        deleted = await hr.delete("/v1/documents/C")
        seen = (await hr.get("/v1/documents/C")).json()
        again = await hr.delete("/v1/documents/C")
        rejected = await hr.post(f"/v1/batches/{before['batch_id']}/finalize")
        judged = await enforce(conn)
        request = (await hr.get(f"/v1/requests/{deleted.json()['request_id']}")).json()

        declared, finalized = await submit(hr, store, [C1 | {"title": "New C"}])
        current = (await hr.get("/v1/documents/C")).json()
        listed = (await hr.get("/v1/documents", params={"readiness": "deleted"})).json()

    assert deleted.status_code == 202
    assert deleted.json() == {
        "request_id": deleted.json()["request_id"], "kind": "delete", "state": "processing"
    }  # fmt: skip
    assert (seen["readiness"], seen["title"], seen["metadata"]) == ("deleting", None, None)
    assert again.status_code == 202 and again.json() == deleted.json()
    assert rejected.json()["items"][0]["error"]["reason"] == "DOCUMENT_DELETED"
    assert judged == {"enforced": 1}
    assert (request["kind"], request["state"], request["document_uid"]) == (
        "delete", "succeeded", old_uid
    )  # fmt: skip
    assert sorted(request) == sorted(DELETE_REQUEST)
    new_uid = of(declared, "C")["document_uid"]
    assert new_uid != old_uid and of(finalized.json(), "C")["status"] == "queued"
    assert current["document_uid"] == new_uid
    assert [d["document_uid"] for d in listed["documents"]] == [old_uid]


async def test_a_deletion_offers_its_removal_and_reads_deleted_on_the_read_plane(
    platform, api, store, conn
):
    """SC16's platform side: a projection that wrote the Document is offered its removal, and its
    content reads answer DOCUMENT_DELETED."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="hr-km", projections=["retrieval"]
    )
    async with api() as hr:
        declared, finalized = await submit(hr, store, [A])
        uid, request_id = of(declared, "A")["document_uid"], of(finalized.json(), "A")["request_id"]
        await processed(conn, request_id, "accepted")
        now = datetime.now(UTC)
        [write] = await take(conn, now)
        await acknowledged(conn, write, now)
        await hr.delete("/v1/documents/A")
        crv = "crv_" + request_id.removeprefix("req_")
        async with api("retrieval") as reader:
            read = await reader.get(f"/read/v1/documents/{uid}/revisions/{crv}")
    offered = await take(conn, datetime.now(UTC))

    assert (read.status_code, read.json()["error"]["details"][0]["reason"]) == (
        410, "DOCUMENT_DELETED"
    )  # fmt: skip
    assert [(o.document_uid, o.action, o.kind) for o in offered] == [(uid, "remove", "removal")]


async def test_a_deletion_ends_its_requests_not_dispatched_and_leaves_a_dispatched_one(
    platform, api, store, conn
):
    async with api() as hr:
        _, waiting = await submit(hr, store, [A])
        await hr.delete("/v1/documents/A")
        ended = (await hr.get(f"/v1/requests/{of(waiting.json(), 'A')['request_id']}")).json()
    starts = await dispatch_due(conn, started)

    # Stored failed with DOCUMENT_DELETED (§12); a Source sees it cancelled (#332, §5.5).
    assert (ended["state"], ended["error"]) == ("cancelled", None)
    assert await stored(conn, ended["request_id"]) == ("failed", "DOCUMENT_DELETED")
    ShownError.model_validate(await stored_error(conn, ended["request_id"]))  # older images show it
    assert starts == 0  # nothing of the deleted Document is started


async def test_a_deletion_does_not_wait_for_a_request_a_dispatcher_holds(
    platform, api, store, conn, dsn
):
    """The dispatcher locks an outbox row before the Document; the deletion skips that row, so the
    two lock orders cannot wait on each other, and the held request counts as started."""
    async with api() as hr:
        _, waiting = await submit(hr, store, [A])
        request_id = of(waiting.json(), "A")["request_id"]
        async with await psycopg.AsyncConnection.connect(dsn) as dispatcher:
            await dispatcher.execute(
                "SELECT 1 FROM outbox WHERE request_id = %s FOR UPDATE", (request_id,)
            )
            deleted = await asyncio.wait_for(hr.delete("/v1/documents/A"), timeout=5)
        held = (await hr.get(f"/v1/requests/{request_id}")).json()

    assert deleted.json()["state"] == "processing"
    assert held["state"] == "cancelled"  # shown from the deletion on, though still queued
    assert await stored(conn, request_id) == ("queued", None)
    # Had that start failed, the row is due again: it ends instead of starting.
    assert await dispatch_due(conn, started) == 0
    async with api() as hr:
        ended = (await hr.get(f"/v1/requests/{request_id}")).json()
    assert (ended["state"], ended["error"]) == ("cancelled", None)
    assert await stored(conn, request_id) == ("failed", "DOCUMENT_DELETED")
    assert not await (await conn.execute("SELECT 1 FROM outbox")).fetchall()


async def stored(conn, request_id: str) -> tuple[str, str | None]:
    """The request's stored state and error reason, which admission's own rules read."""
    cursor = await conn.execute(
        "SELECT state, error->>'reason' FROM request WHERE request_id = %s", (request_id,)
    )
    [found] = await cursor.fetchall()
    return found


async def test_15_a_late_success_of_a_deleted_document_does_not_restore_it(
    platform, api, store, conn
):
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="hr-km", projections=["retrieval"]
    )
    async with api() as hr:
        declared, finalized = await submit(hr, store, [A])
        uid, request_id = of(declared, "A")["document_uid"], of(finalized.json(), "A")["request_id"]
        assert await dispatch_due(conn, started) == 1
        await hr.delete("/v1/documents/A")
        running = (await hr.get(f"/v1/requests/{request_id}")).json()
        running_stored = await stored(conn, request_id)
        late = await record_outcome(
            conn, request_id, "succeeded", None, None, candidate(uid, request_id)
        )
        seen = (await hr.get("/v1/documents/A")).json()
    offered = [o for o in await take(conn, datetime.now(UTC)) if o.document_uid == uid]
    cursor = await conn.execute(
        "SELECT current_canonical_revision_id FROM document WHERE document_uid = %s", (uid,)
    )

    # Shown cancelled from the deletion on; dispatched before it, it runs on and its stored
    # state takes its result.
    assert running["state"] == "cancelled"
    assert running_stored == ("queued", None)
    assert late and await stored(conn, request_id) == ("succeeded", None)
    assert seen["readiness"] == "deleting"  # recorded, not judged
    assert await cursor.fetchall() == [(None,)]
    assert offered == []  # no projection is offered the late revision


async def test_19_a_deleted_document_and_its_delete_request_are_404_after_30_days(
    platform, api, store, conn
):
    async with api() as hr:
        await submit(hr, store, [A])
        deleted = (await hr.delete("/v1/documents/A")).json()
        assert await enforce(conn) == {"enforced": 1}  # no projection holds it
        await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '31 days'")
        await conn.execute(
            "UPDATE request SET terminal_at = terminal_at - interval '31 days'"
            " WHERE kind = 'delete'"
        )
        document = await hr.get("/v1/documents/A")
        request = await hr.get(f"/v1/requests/{deleted['request_id']}")
        again = await hr.delete("/v1/documents/A")
        unknown = await hr.delete("/v1/documents/nothing")
    async with api("fin-km") as other:
        theirs = await other.delete("/v1/documents/A")

    assert [r.status_code for r in (document, request, again, unknown, theirs)] == [404] * 5


async def written(conn) -> str:
    """A Document of Source s1 that `retrieval` was offered, confirmed and acknowledged."""
    uid, srv = await handoff_document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await acknowledged(conn, next(o for o in await take(conn, now) if o.document_uid == uid), now)
    return uid


async def removed(conn, uid: str) -> None:
    """`retrieval` takes the Document's removal, confirms it, clears its store, reports done."""
    now = datetime.now(UTC)
    offers = [o for o in await take(conn, now) if o.document_uid == uid]
    assert [o.action for o in offers] == ["remove"]
    await acknowledged(conn, offers[0], now)


async def state(conn, uid: str) -> str:
    cursor = await conn.execute(
        "SELECT state FROM request WHERE kind = 'delete' AND document_uid = %s", (uid,)
    )
    [(found,)] = await cursor.fetchall()
    return found


async def test_a_held_record_holds_only_its_own_deletion(conn):
    """§8: a Document is judged when none of its records is possibly held. A projection silent
    for a day pauses nothing."""
    held = await written(conn)
    free, srv = await handoff_document(conn)  # accepted and offered, never confirmed
    await accept(conn, free, srv)
    await handoff_delete(conn, held)
    await handoff_delete(conn, free)

    first = await enforce(conn, datetime.now(UTC) + timedelta(days=1))  # no take for a day
    states = await state(conn, held), await state(conn, free)
    await removed(conn, held)
    second = await enforce(conn)

    assert first == {"enforced": 1, "held": 1}
    assert states == ("applied", "enforced")
    assert second == {"enforced": 1}
    assert await state(conn, held) == "enforced"


async def test_a_reset_holds_a_deletion_not_yet_judged_and_keeps_one_judged(conn, dsn):
    """F5, G1: after a reset the projection's records count as possibly held again until it
    acknowledges each again; a deletion already judged stays judged."""
    judged, waiting_ = await written(conn), await written(conn)
    await handoff_delete(conn, judged)
    await removed(conn, judged)
    assert await enforce(conn) == {"enforced": 1}
    await handoff_delete(conn, waiting_)
    await removed(conn, waiting_)  # acknowledged, not yet judged

    await handoff_declare.reset(conn, "retrieval", 1, datetime.now(UTC))
    after_reset = await enforce(conn)
    await removed(conn, waiting_)  # offered again under the new generation
    again = await enforce(conn)

    assert after_reset == {"held": 1}
    assert again == {"enforced": 1}
    assert (await state(conn, judged), await state(conn, waiting_)) == ("enforced", "enforced")


async def test_a_record_whose_projection_has_no_row_still_holds(conn):
    uid = await written(conn)
    await handoff_delete(conn, uid)
    await conn.execute("DELETE FROM handoff_projection")

    assert await enforce(conn) == {"held": 1}


async def test_the_judgment_locks_the_document_as_a_confirmation_does(conn, dsn):
    """§8: the judgment reads the records with the Document locked, so a confirmation either
    committed its write before the read or answers discard after it."""
    uid, srv = await handoff_document(conn)
    await accept(conn, uid, srv)
    await handoff_delete(conn, uid)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as holder,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as judge,
    ):
        async with holder.transaction():
            await holder.execute(
                "SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,)
            )
            judging = asyncio.create_task(enforce(judge))
            await waiting(conn, judge.info.backend_pid, "transactionid")
        assert await judging == {"enforced": 1}


async def test_a_run_stopped_by_an_unapplied_restore_judges_nothing_and_says_so(conn):
    """§7.4 Declarations: the one platform-wide stop. The run finishes, so it marks its job's
    timestamp, and leaves no kp_admission_deletions_unenforced series: the stop shows as the 503
    on /handoff/v1/ and in kp_handoff_declaration_applied, not as a reason."""
    uid = await written(conn)
    await handoff_delete(conn, uid)
    await removed(conn, uid)
    await conn.execute(
        "INSERT INTO job_gauge (name, label, value) VALUES"
        " ('kp_admission_deletions_unenforced', 'held', 7),"
        " ('kp_admission_job_last_run_timestamp_seconds', 'enforce', 1)"
    )
    now = datetime.now(UTC)

    stopped = await deletion.enforce(conn, now, restore=1)
    rows = await (await conn.execute("SELECT name, label, value FROM job_gauge")).fetchall()
    await gauges.observe(conn)
    exported = REGISTRY.get_sample_value("kp_admission_deletions_unenforced", {"reason": "held"})
    await handoff_declare.run(conn, handoff_declare.Declarations(restore=1), now)
    later = now + handoff.RESTORE_HOLD + timedelta(seconds=1)  # no offer before (#412)
    [removal_again] = [o for o in await take(conn, later) if o.document_uid == uid]
    await acknowledged(conn, removal_again, later)

    assert stopped == {"suspended_restore": 1}
    assert await state(conn, uid) == "applied"
    [(name, label, marked)] = rows
    assert (name, label) == ("kp_admission_job_last_run_timestamp_seconds", "enforce")
    # This run's mark, not the seeded 1; the database's clock may trail ours by a little.
    assert now.timestamp() - 5 <= marked <= now.timestamp() + 60
    assert exported is None
    assert await deletion.enforce(conn, now, restore=1) == {"enforced": 1}


REASONS = {"held", "silent", "reset"}  # the gauge's labels, every one written on every judging run


async def unenforced(conn, now: datetime) -> dict[str, float | None]:
    """One judging run at `now`, then each reason of kp_admission_deletions_unenforced as the api
    exports it; every reason is written on every run."""
    await enforce(conn, now)
    await gauges.observe(conn)
    cursor = await conn.execute(
        "SELECT label FROM job_gauge WHERE name = 'kp_admission_deletions_unenforced'"
    )
    assert {label for (label,) in await cursor.fetchall()} == REASONS
    return {
        r: REGISTRY.get_sample_value("kp_admission_deletions_unenforced", {"reason": r})
        for r in REASONS
    }


async def overdue(conn) -> str:
    """A deletion of a Document `retrieval` holds, applied 11 minutes ago, and one it does not
    hold, which is enforced and counts under no reason."""
    uid = await written(conn)
    free, srv = await handoff_document(conn)
    await accept(conn, free, srv)
    await handoff_delete(conn, uid)
    await handoff_delete(conn, free)
    await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '11 minutes'")
    return uid


async def test_unenforced_reason_held(conn):
    await overdue(conn)

    assert await unenforced(conn, datetime.now(UTC)) == {"held": 1, "silent": 0, "reset": 0}
    assert REGISTRY.get_sample_value(
        "kp_admission_job_last_run_timestamp_seconds", {"job": "enforce"}
    )


async def test_unenforced_reason_silent(conn):
    """F4: held by a projection that has not pulled for 15 minutes, read as
    kp_handoff_seconds_since_pull reads it."""
    await overdue(conn)
    later = datetime.now(UTC) + timedelta(minutes=15, seconds=1)

    assert await unenforced(conn, later) == {"held": 0, "silent": 1, "reset": 0}


async def test_a_removals_only_take_is_a_take_so_its_projection_is_not_silent(conn):
    """#476: the take clock counts a removals-only take; the deletion it holds is `held`."""
    await overdue(conn)
    later = datetime.now(UTC) + timedelta(minutes=15, seconds=1)
    await take(conn, later, removals_only=True)

    assert await unenforced(conn, later) == {"held": 1, "silent": 0, "reset": 0}


async def test_unenforced_reason_reset(conn):
    """F5: held by a reset the projection has not acknowledged the Document again since; the
    Document it never confirmed counts as reset too, until its removal is acknowledged."""
    await overdue(conn)
    await handoff_declare.reset(conn, "retrieval", 1, datetime.now(UTC))

    assert await unenforced(conn, datetime.now(UTC)) == {"held": 0, "silent": 0, "reset": 2}


async def test_a_deletion_counts_once_silent_first_then_reset(conn):
    await overdue(conn)
    await handoff_declare.reset(conn, "retrieval", 1, datetime.now(UTC))
    later = datetime.now(UTC) + timedelta(minutes=15, seconds=1)

    assert await unenforced(conn, later) == {"held": 0, "silent": 2, "reset": 0}


async def test_4_a_platform_failure_resent_and_scanned_has_one_rerun_at_a_time(
    platform, api, store, conn
):
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="hr-km", projections=["retrieval"]
    )
    async with api() as hr:
        declared, finalized = await submit(hr, store, [A])
        uid, failed = of(declared, "A")["document_uid"], of(finalized.json(), "A")["request_id"]
        await processed(conn, failed, "failed")
        seen = (await hr.get("/v1/documents/A/status")).json()
        retry = of((await hr.post("/v1/batches", json={"items": [A]})).json(), "A")
        again = of((await hr.post("/v1/batches", json={"items": [A]})).json(), "A")
        scanned = await scan.run(conn, datetime.now(UTC) + timedelta(hours=2))
        await processed(conn, retry["request_id"], "accepted")
        now = datetime.now(UTC)
        [offer] = [o for o in await take(conn, now) if o.document_uid == uid]
        await acknowledged(conn, offer, now)
        ready = (await hr.get("/v1/documents/A/status")).json()

    assert seen["readiness"] == "not_ready"
    assert (seen["latest"]["request_id"], seen["latest"]["state"]) == (failed, "failed")
    assert retry["status"] == "queued" and retry["request_id"] != failed
    assert "uploads" not in retry
    assert again["request_id"] == retry["request_id"]
    assert scanned == {}  # the resend's request is active
    assert (ready["readiness"], ready["latest"]["error"]) == ("ready", None)
