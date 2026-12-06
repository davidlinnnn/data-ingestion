"""Projection report intake (#252, admission spec §7.4, canonical consumption DR §4–§5): Builds,
registrations, serving facts, heartbeats, attempts and backfill reports over the platform API
with a real database, taken until #415 removes them. Since #414 nothing a Source reads comes from
them (test_readiness.py). The tests send what a projection would, accept through #251's
acceptance, and set what #98 and #205 will write."""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from psycopg_pool import AsyncConnectionPool

from kp_admission import adoption, feed, handoff, serving, status
from kp_admission.api import app
from kp_admission.batches import Intake
from kp_admission.reports import Pipeline
from kp_admission.requests import record_outcome
from kp_admission.storage import FakeObjectStore
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import INTAKE, candidate, newer, resource
from tests.admission.test_batches import PDF, file, item, submit
from tests.admission.test_handoff import RETRIEVAL
from tests.admission.test_status import credential, digest, document

pytestmark = pytest.mark.docker

PIPELINES = {
    name: Pipeline(
        pipeline_id=f"kp-{name}",
        track=name,
        stages=["read", "index"],
        start_deadline_s=600,
        update_interval_s=600,
    )
    for name in ("retrieval", "wiki", "canonical")
}
RESOURCE = "s1/hr-all"  # the Resource test_status.document binds its Documents to


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as connections:
        yield connections


@pytest.fixture
def api(pool):
    """A client per bearer token: `s1` is the Source, a pipeline's track its reporter."""
    application = app(
        FakeAuthorizer(),
        {digest(track): track for track in PIPELINES},  # one credential reads and reports (C1)
        {digest("s1"): credential("s1")},
        pool,
        INTAKE,
        pipelines={digest(track): p for track, p in PIPELINES.items()},
    )

    def connect(token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {token}"},
        )

    return connect


async def profile(conn, *projections: str) -> str:
    return await feed.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=list(projections)
    )


async def accepted(conn, uid: str, srv: str, crv: str = "crv_1") -> None:
    """Canonical Acceptance (#251) of a run of Source Revision `srv` whose Canonical Revision is
    `crv`: it becomes the Document's current one."""
    request_id = "req_" + crv.removeprefix("crv_")
    await conn.execute(
        "INSERT INTO request (request_id, tenant_id, kind, document_uid, source_revision_id, state,"
        " initiator, priority, adopted_version, adoption_sequence, trace_id) VALUES"
        " (%s, 't1', 'process', %s, %s, 'processing', 'source', 'normal', 'paper-pdf@1', 7, 't')",
        (request_id, uid, srv),
    )
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )


async def revised(conn, uid: str, srv: str, version: str = "2") -> None:
    """A newer Source Revision of the Document, its latest, as finalization leaves it."""
    await newer(conn, uid, srv, version)
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (srv, uid)
    )
    await status.refresh(conn, [uid])


def fact(uid: str, srv: str, version: int, **fields: Any) -> dict[str, Any]:
    return {
        "document_uid": uid,
        "resource_id": RESOURCE,
        "source_revision_id": srv,
        "canonical_revision_id": "crv_1",
        "fact_version": version,
        "issued_at": "2026-11-22T08:00:00Z",
    } | fields


async def build(
    api, projection: str, build_id: str = "b1", state: str = "serving", **fields: Any
) -> httpx.Response:
    """The projection's Build state report; a `serving` one is caught up with the feed."""
    body: dict[str, Any] = {"state": state}
    if state == "serving":
        async with api(projection) as reader:
            head = (await reader.get("/read/v1/feed")).json()["next_cursor"]
        body |= {"switch_seq": 1, "replaces": None, "feed_position": head}
    async with api(projection) as reporter:
        return await reporter.put(f"/report/v1/builds/{build_id}", json=body | fields)


async def post(api, projection: str, path: str, body: dict[str, Any]) -> httpx.Response:
    async with api(projection) as reporter:
        return await reporter.post(f"/report/v1/builds/{path}", json=body)


async def included(api, projection: str, *facts: dict[str, Any], build_id: str = "b1"):
    body = {"facts": [f | {"state": f.get("state", "included")} for f in facts]}
    return await post(api, projection, f"{build_id}/facts", body)


async def seen(api, document_id: str = "A") -> dict[str, Any]:
    async with api("s1") as source:
        return (await source.get(f"/v1/documents/{document_id}")).json()


def states(view: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [(s["projection"], s["state"], s["source_version"]) for s in view["serving"]]


async def test_the_highest_fact_version_wins_and_a_removed_fact_ends_serving(api, conn):
    uid, srv = await document(conn)
    await profile(conn, "retrieval")
    await build(api, "retrieval")

    await included(api, "retrieval", fact(uid, srv, 5))
    removed = await included(api, "retrieval", fact(uid, srv, 7, state="removed"))
    late = await included(api, "retrieval", fact(uid, srv, 6))  # issued before the removal
    after = await seen(api)

    assert (removed.status_code, late.status_code) == (200, 200)
    assert late.json()["fenced"] == []
    assert (after["readiness"], after["serving"]) == ("not_ready", [])


async def test_a_switch_replaces_the_serving_build_and_a_late_report_retains_it(api, conn):
    uid, srv = await document(conn)
    await profile(conn, "retrieval")
    await build(api, "retrieval", "b1")
    await included(api, "retrieval", fact(uid, srv, 1))
    await build(api, "retrieval", "b2", state="building")
    await revised(conn, uid, "srv_2")
    await included(api, "retrieval", fact(uid, "srv_2", 1), build_id="b2")

    switched = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1")
    late = await build(api, "retrieval", "b1")  # the first switch's report, delivered again
    retired = await build(api, "retrieval", "b1", state="retired")

    assert (switched.status_code, switched.json()["state"]) == (200, "serving")
    assert (late.status_code, late.json()["state"]) == (200, "retained")
    assert (retired.status_code, retired.json()["state"]) == (200, "retired")


async def test_reports_come_from_a_registered_projection_about_a_build_it_reported(api, conn):
    uid, srv = await document(conn)
    body = {"facts": [fact(uid, srv, 1) | {"state": "included"}]}

    unknown = await post(api, "retrieval", "b1/facts", body)
    by_canonical = await post(api, "canonical", "b1/facts", body)
    by_a_source = await post(api, "s1", "b1/facts", body)
    invalid = await post(api, "retrieval", "b1/facts", {"facts": [fact(uid, srv, 0)]})

    assert (unknown.status_code, unknown.json()["error"]["details"][0]["reason"]) == (
        404,
        "NOT_FOUND",
    )
    assert (by_canonical.status_code, by_a_source.status_code) == (403, 401)
    assert invalid.status_code == 400


async def backfilled(api, projection: str, profile_seq: str, source_id: str = "s1"):
    async with api(projection) as reporter:
        body = {"profile_seq": profile_seq}
        return await reporter.put(f"/report/v1/sources/{source_id}/backfill", json=body)


async def test_a_backfill_report_names_a_profile_the_source_had(api, conn):
    """The old protocol's backfill report, taken until #415; since #414 it moves no readiness
    (ADR-0017)."""
    await document(conn)
    first = await profile(conn, "retrieval")
    added = await profile(conn, "retrieval", "wiki")
    await build(api, "wiki")

    early = await backfilled(api, "wiki", first)  # before the profile that added it
    done = await backfilled(api, "wiki", added)
    ahead = await backfilled(api, "wiki", "f" * 32)
    unknown = await backfilled(api, "wiki", added, source_id="s9")

    assert (early.status_code, done.status_code) == (204, 204)
    assert (ahead.status_code, unknown.status_code) == (400, 404)


async def registered(api, projection: str, *facts: dict[str, Any], build_id: str = "b1"):
    return await post(api, projection, f"{build_id}/registrations", {"facts": list(facts)})


async def test_a_registration_passes_the_check_or_records_nothing(api, conn):
    """DR §5.2, K1: a Wiki page registers one fact per source, all or none."""
    a, srv_a = await document(conn, "A")
    b, srv_b = await document(conn, "B")
    gone, srv_gone = await document(conn, "C")
    moved, srv_moved = await document(conn, "D")
    for i, (uid, srv) in enumerate(((a, srv_a), (b, srv_b), (gone, srv_gone), (moved, srv_moved))):
        await accepted(conn, uid, srv, f"crv_{i + 1}")
    await conn.execute("UPDATE document SET deleted_at = now() WHERE document_uid = %s", (gone,))
    await conn.execute(
        "UPDATE document SET resource_id = 's1/finance' WHERE document_uid = %s", (moved,)
    )
    await profile(conn, "wiki")
    await build(api, "wiki")

    older = await registered(
        api, "wiki", fact(a, srv_a, 1), fact(b, srv_b, 1, canonical_revision_id="crv_0")
    )
    deleted = await registered(api, "wiki", fact(gone, srv_gone, 2, canonical_revision_id="crv_3"))
    out = await registered(api, "wiki", fact(moved, srv_moved, 3, canonical_revision_id="crv_4"))
    nothing = [await serving.held(conn, uid) for uid in (a, b, gone, moved)]
    page = await registered(
        api, "wiki", fact(a, srv_a, 4), fact(b, srv_b, 4, canonical_revision_id="crv_2")
    )
    pending = await seen(api, "A")

    for refused, uid in ((older, b), (deleted, gone), (out, moved)):
        assert refused.status_code == 409
        detail = refused.json()["error"]["details"][0]
        assert (detail["reason"], detail["metadata"]) == ("SUPERSEDED", {"document_uid": uid})
    assert nothing == [[], [], [], []]
    assert (page.status_code, page.json()) == (200, {"repair_requested": None})
    assert await serving.held(conn, a) == [("wiki", "b1", RESOURCE, "pending")]
    assert (pending["readiness"], pending["serving"]) == ("not_ready", [])  # pending serves nothing


async def test_a_write_confirmed_after_the_deletion_stays_held_until_removed(api, conn):
    """SC15: the write is done and its confirmation in flight when the Document is deleted."""
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await registered(api, "retrieval", fact(uid, srv, 1))

    await conn.execute("UPDATE document SET deleted_at = now() WHERE document_uid = %s", (uid,))
    during = await serving.held(conn, uid)
    await included(api, "retrieval", fact(uid, srv, 2))  # the confirmation, a fresh version
    landed = await serving.held(conn, uid)
    again = await registered(api, "retrieval", fact(uid, srv, 3))
    await included(api, "retrieval", fact(uid, srv, 4, state="removed"))

    assert during == [("retrieval", "b1", RESOURCE, "pending")]
    assert landed == [("retrieval", "b1", RESOURCE, "included")]
    assert again.status_code == 409  # no new write of a deleted Document
    assert await serving.held(conn, uid) == []


async def test_a_fact_in_the_new_resource_leaves_the_old_resources_fact_held(api, conn):
    """Prototype scenario 16 (admission design, acceptance row 19), the facts' side: after a
    rebind the projection includes the Document in its new Resource, and the move out is not
    complete while the old Resource's fact is included."""
    uid, srv = await document(conn)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await included(api, "retrieval", fact(uid, srv, 1))

    await conn.execute(
        "UPDATE document SET resource_id = 's1/finance' WHERE document_uid = %s", (uid,)
    )
    await included(api, "retrieval", fact(uid, srv, 2, resource_id="s1/finance"))

    assert await serving.held(conn, uid) == [
        ("retrieval", "b1", "s1/finance", "included"),
        ("retrieval", "b1", RESOURCE, "included"),  # the move out is not complete (C3)
    ]


async def beat(api, projection: str, *entries: tuple[str, str, str], build_id: str = "b1"):
    body = {"count": len(entries), "digest": serving.digest(entries)}
    return await post(api, projection, f"{build_id}/heartbeats", body)


async def aged(conn, uid: str, interval: str) -> None:
    """The Document's facts as if recorded `interval` ago."""
    await conn.execute(
        "UPDATE serving_fact SET recorded_at = now() - %s::interval WHERE document_uid = %s",
        (interval, uid),
    )


def test_the_heartbeat_digest_is_the_xor_of_each_entrys_sha256():
    entry = ("doc_1", "s1/hr-all", "crv_1")
    other = ("doc_2", "s1/hr-all", "crv_1")
    one = hashlib.sha256(b"doc_1\x1fs1/hr-all\x1fcrv_1").hexdigest()

    assert serving.digest([]) == "0" * 64
    assert serving.digest([entry]) == one
    assert serving.digest([entry, other]) == serving.digest([other, entry])
    assert serving.digest([entry, other, other]) == one


async def test_an_old_report_after_a_tombstone_expired_is_fenced(api, conn):
    """SC19: a removal's tombstone expired; an `included` issued before it expired comes late."""
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await included(api, "retrieval", fact(uid, srv, 100, state="removed"))
    before_expiry = await included(api, "retrieval", fact(uid, srv, 99))  # a control: just older

    await aged(conn, uid, "31 days")
    issued = (datetime.now(UTC) - timedelta(days=40)).isoformat()  # before the removal, even
    late = await included(api, "retrieval", fact(uid, srv, 99, issued_at=issued))
    late_write = await registered(api, "retrieval", fact(uid, srv, 98, issued_at=issued))
    held = await serving.held(conn, uid)
    asked = await beat(api, "retrieval")
    fresh = await included(api, "retrieval", fact(uid, srv, 101))

    assert before_expiry.json() == {"fenced": [], "repair_requested": None}
    assert late.status_code == 200
    assert late.json()["fenced"] == [{"document_uid": uid, "resource_id": RESOURCE}]
    assert late.json()["repair_requested"]["reason"] == "fenced"
    assert gate(late_write) == (409, "FENCED", {"document_uid": uid})
    assert held == []
    assert asked.json()["repair_requested"]["reason"] == "fenced"  # until #260 repairs
    assert await serving.held(conn, uid) == [("retrieval", "b1", RESOURCE, "included")]
    assert fresh.json()["fenced"] == []


async def test_a_heartbeat_that_disagrees_with_the_mirror_requests_a_repair(api, conn):
    """SC20u: the mirror drifts silently, with the same count."""
    uid, srv = await document(conn)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await included(api, "retrieval", fact(uid, srv, 1))
    entry = (uid, RESOURCE, "crv_1")
    agrees = await beat(api, "retrieval", entry)

    await conn.execute("UPDATE serving_fact SET canonical_revision_id = 'crv_0'")
    drifted = await beat(api, "retrieval", entry)
    next_report = await included(api, "retrieval", fact(uid, srv, 2))

    assert (agrees.status_code, agrees.json()) == (200, {"repair_requested": None})
    asked = drifted.json()["repair_requested"]
    assert asked["reason"] == "heartbeat_mismatch"
    assert next_report.json()["repair_requested"] == asked


async def test_a_pending_fact_past_pending_max_requests_a_repair(api, conn):
    """SC22: the write succeeded, and its confirmation was lost in a crash."""
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "wiki")
    await build(api, "wiki")
    await registered(api, "wiki", fact(uid, srv, 1))
    entry = (uid, RESOURCE, "crv_1")
    young = await beat(api, "wiki", entry)

    await aged(conn, uid, "31 minutes")
    old = await beat(api, "wiki", entry)

    assert young.json() == {"repair_requested": None}
    assert old.json()["repair_requested"]["reason"] == "pending_expired"


def attempt(uid: str, srv: str, attempt_no: int, seq: int, state: str, **fields: Any):
    """A projection's status report for the Document's Canonical Revision crv_1."""
    return {
        "document_uid": uid,
        "source_revision_id": srv,
        "canonical_revision_id": "crv_1",
        "attempt_no": attempt_no,
        "attempt_id": f"run-{attempt_no}",
        "seq": seq,
        "stages_version": "1",
        "stage": "index",
        "state": state,
        "progress": None,
        "message": "",
        "method_version": "retrieval@3",
        "manifest_ref": None,
        "observed_at": "2026-11-22T08:00:00Z",
        "error": None,
    } | fields


async def tried(api, projection: str, body: dict[str, Any], build_id: str = "b1"):
    return await post(api, projection, f"{build_id}/status-reports", body)


def kinds(view: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    return [(a["kind"], a["action_owner"], a.get("track")) for a in view["attention"]]


async def test_a_unit_takes_the_reports_of_its_highest_attempt_in_seq_order(api, conn):
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")

    first = await tried(api, "retrieval", attempt(uid, srv, 1, 1, "running"))
    retry = await tried(api, "retrieval", attempt(uid, srv, 2, 1, "pending"))
    gap = await tried(api, "retrieval", attempt(uid, srv, 2, 3, "running"))
    resent = await tried(api, "retrieval", attempt(uid, srv, 2, 3, "running"))
    behind = await tried(api, "retrieval", attempt(uid, srv, 2, 2, "running"))
    older = await tried(api, "retrieval", attempt(uid, srv, 1, 2, "succeeded"))
    bad = await tried(api, "retrieval", attempt(uid, srv, 2, 4, "running", stage="parse"))
    no_error = await tried(api, "retrieval", attempt(uid, srv, 2, 4, "failed"))

    assert [r.status_code for r in (first, retry, gap, resent)] == [202, 202, 202, 200]
    assert behind.status_code == older.status_code == 409
    assert behind.json() == older.json() == {"attempt_no": 2, "seq": 3}
    assert bad.status_code == no_error.status_code == 400


def gate(response: httpx.Response) -> tuple[int, str, dict[str, str]]:
    detail = response.json()["error"]["details"][0]
    return response.status_code, detail["reason"], detail.get("metadata", {})


async def test_a_switch_that_fails_a_gate_changes_nothing(api, conn):
    """DR D2: the platform re-runs the mechanical gates on `serving`."""
    a, srv_a = await document(conn, "A")
    b, srv_b = await document(conn, "B")
    await profile(conn, "retrieval")
    await build(api, "retrieval", "b1")
    await included(api, "retrieval", fact(a, srv_a, 1), fact(b, srv_b, 1))
    await build(api, "retrieval", "b2", state="building")
    await included(api, "retrieval", fact(a, srv_a, 1), build_id="b2")

    async with api("retrieval") as reader:
        behind = (await reader.get("/read/v1/feed")).json()["next_cursor"]
    await profile(conn, "retrieval", "wiki")  # an event the candidate has not read
    await conn.execute("UPDATE change_feed SET occurred_at = now() - interval '6 minutes'")
    lagging = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1", feed_position=behind)
    wrong = await build(api, "retrieval", "b2", switch_seq=2, replaces="b9")
    short = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1")
    await included(api, "retrieval", fact(b, srv_b, 2), build_id="b2")
    await conn.execute("UPDATE document SET deleted_at = now() WHERE document_uid = %s", (b,))
    stray = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1")
    garbled = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1", feed_position="x")
    ahead = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1", feed_position="f" * 32)
    async with api("retrieval") as reporter:
        after = (await reporter.get("/report/v1/builds")).json()["builds"]

    assert gate(lagging) == (409, "GATE_FAILED", {"gate": "caught_up"})
    assert gate(wrong) == (409, "GATE_FAILED", {"gate": "replaces"})
    assert gate(short) == (409, "GATE_FAILED", {"gate": "coverage"})
    assert gate(stray) == (409, "GATE_FAILED", {"gate": "removed_documents"})
    assert garbled.status_code == ahead.status_code == 400
    assert [(b["build_id"], b["state"]) for b in after] == [("b1", "serving"), ("b2", "building")]


async def test_a_build_moves_only_forward_and_its_owner_retires_it(api, conn):
    await profile(conn, "retrieval")
    first = await build(api, "retrieval", "b1", state="building")
    back = await build(api, "retrieval", "b1", state="retained")  # the platform retains it
    await build(api, "retrieval", "b1")
    rebuilt = await build(api, "retrieval", "b1", state="building")
    retired = await build(api, "retrieval", "b1", state="retired")
    revived = await build(api, "retrieval", "b1", switch_seq=5)
    no_switch = await build(api, "retrieval", "b2", state="building")
    unnumbered = await build(api, "retrieval", "b2", state="serving", switch_seq=None)

    assert (first.status_code, first.json()) == (
        200,
        {"state": "building", "repair_requested": None},
    )
    for refused, was in ((back, "building"), (rebuilt, "serving"), (revived, "retired")):
        assert gate(refused) == (409, "BUILD_STATE", {"state": was})
    assert retired.json()["state"] == "retired"
    assert no_switch.status_code == 200
    assert unnumbered.status_code == 400


async def test_a_finalized_revision_makes_a_ready_document_stale_from_that_moment(pool, conn):
    store = FakeObjectStore()
    application = app(
        FakeAuthorizer(),
        {digest("retrieval"): "retrieval"},
        {digest("s1"): credential("s1")},
        pool,
        Intake(store),
        pipelines={digest("retrieval"): PIPELINES["retrieval"]},
    )

    def api(token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {token}"},
        )

    await resource(conn, RESOURCE)
    await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@1")
    await profile(conn, "retrieval")
    async with api("s1") as source:
        _, first = await submit(source, store, [item("A", "1", file("a.pdf", "a-1", PDF))])
    uid = first.json()["items"][0]["document_uid"]
    request_id = first.json()["items"][0]["request_id"]
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )
    now = datetime.now(UTC)
    [offer] = await handoff.take(conn, RETRIEVAL, 10, now)  # the projection writes it
    await handoff.confirm(conn, RETRIEVAL, [offer.token], now)
    _, written = await handoff.report(
        conn, RETRIEVAL, [handoff.ReportItem(token=offer.token, outcome="done")], now
    )
    await status.refresh(conn, written)  # as the reports route does
    ready = await seen(api)

    async with api("s1") as source:
        _, second = await submit(source, store, [item("A", "2", file("a.pdf", "a-2", PDF))])
    stale = await seen(api)

    assert second.status_code == 202
    assert (ready["readiness"], stale["readiness"]) == ("ready", "ready_stale")
    assert stale["since"] > ready["since"]
    assert states(stale) == [("retrieval", "stale", "1")]


async def test_a_document_written_over_keeps_its_served_revision_until_confirmed(api, conn):
    """While a projection writes a new revision over the one it serves, the `pending` fact keeps
    the revision served and holds the Document until the write is confirmed."""
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await included(api, "retrieval", fact(uid, srv, 1))
    await revised(conn, uid, "srv_2")
    await accepted(conn, uid, "srv_2", "crv_2")
    await registered(api, "retrieval", fact(uid, "srv_2", 2, canonical_revision_id="crv_2"))
    writing = await mirrored(conn, uid)
    held = await serving.held(conn, uid)
    await included(api, "retrieval", fact(uid, "srv_2", 3, canonical_revision_id="crv_2"))

    assert writing == ("pending", "srv_2", srv)
    assert held == [("retrieval", "b1", RESOURCE, "pending")]
    assert await mirrored(conn, uid) == ("included", "srv_2", None)


async def test_an_abandoned_write_over_a_served_revision_reports_what_the_store_holds(api, conn):
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await included(api, "retrieval", fact(uid, srv, 1))
    await revised(conn, uid, "srv_2")
    await accepted(conn, uid, "srv_2", "crv_2")
    await registered(api, "retrieval", fact(uid, "srv_2", 2, canonical_revision_id="crv_2"))

    await included(api, "retrieval", fact(uid, srv, 3))  # the write failed; srv_1 is stored

    assert await mirrored(conn, uid) == ("included", srv, None)
    assert await serving.held(conn, uid) == [("retrieval", "b1", RESOURCE, "included")]


async def mirrored(conn, uid: str) -> tuple:
    """The mirror's fact of the Document: (state, source_revision_id, served_source_revision_id)."""
    cursor = await conn.execute(
        "SELECT state, source_revision_id, served_source_revision_id FROM serving_fact"
        " WHERE document_uid = %s",
        (uid,),
    )
    [row] = await cursor.fetchall()
    return tuple(row)


async def test_a_build_writing_over_served_revisions_keeps_its_coverage(api, conn):
    """The coverage gate counts what a Build serves, so a rewrite under way does not fail it."""
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval", "b1")
    await included(api, "retrieval", fact(uid, srv, 1))
    await build(api, "retrieval", "b2", state="building")
    await included(api, "retrieval", fact(uid, srv, 1), build_id="b2")
    await registered(api, "retrieval", fact(uid, srv, 2), build_id="b2")

    switched = await build(api, "retrieval", "b2", switch_seq=2, replaces="b1")

    assert (switched.status_code, switched.json()["state"]) == (200, "serving")


async def test_a_switch_resent_after_its_commit_is_answered_serving(api, conn):
    a, srv_a = await document(conn, "A")  # only the replaced Build holds it
    b, srv_b = await document(conn, "B")  # only the new one
    await profile(conn, "retrieval")
    await build(api, "retrieval", "b1")
    await included(api, "retrieval", fact(a, srv_a, 1))
    await build(api, "retrieval", "b2", state="building")
    await included(api, "retrieval", fact(b, srv_b, 1), build_id="b2")
    async with api("retrieval") as reader:
        head = (await reader.get("/read/v1/feed")).json()["next_cursor"]
    switch = {"state": "serving", "switch_seq": 2, "replaces": "b1", "feed_position": head}

    # The switch commits and the api stops before it recomputed the Documents.
    await serving.report_build(conn, "retrieval", "b2", serving.BuildReport(**switch), 600)
    resent = await build(api, "retrieval", "b2", **switch)

    assert (resent.status_code, resent.json()["state"]) == (200, "serving")


async def test_two_switches_racing_leave_one_serving_build(api, conn, dsn):
    """Two first switches of a projection, of different Builds, neither seeing the other's row:
    the one that commits second is refused as a retry of it would be."""
    await profile(conn, "retrieval")
    async with await psycopg.AsyncConnection.connect(dsn) as other:  # a transaction, held open
        await other.execute(
            "INSERT INTO build (projection, build_id, state, switch_seq)"
            " VALUES ('retrieval', 'b0', 'serving', 1)"
        )
        racing = asyncio.create_task(build(api, "retrieval", "b1", switch_seq=2))
        await asyncio.sleep(0.3)  # b1's switch now waits for b0's to commit
        await other.commit()
        raced = await racing
    after = await build(api, "retrieval", "b1", state="building")

    assert gate(raced) == (409, "GATE_FAILED", {"gate": "replaces"})
    assert after.json()["state"] == "building"  # 409 BUILD_STATE were b1 serving


async def test_a_registration_naming_a_key_twice_keeps_its_highest_version(api, conn):
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")

    await registered(api, "retrieval", fact(uid, srv, 2), fact(uid, srv, 1))
    await included(api, "retrieval", fact(uid, srv, 2))  # not above the registration: older

    assert (await seen(api))["readiness"] == "not_ready"


async def test_a_retired_build_takes_no_more_reports(api, conn):
    """A registration's 200 permits a store write, and deletion's judgment skips retired Builds."""
    uid, srv = await document(conn)
    await accepted(conn, uid, srv)
    await profile(conn, "retrieval")
    await build(api, "retrieval")
    await build(api, "retrieval", state="retired")

    refused = [
        await registered(api, "retrieval", fact(uid, srv, 1)),
        await included(api, "retrieval", fact(uid, srv, 2)),
        await beat(api, "retrieval"),
        await tried(api, "retrieval", attempt(uid, srv, 1, 1, "running")),
    ]

    assert [gate(r) for r in refused] == [(409, "BUILD_STATE", {"state": "retired"})] * 4
    assert await serving.held(conn, uid) == []


async def test_the_builds_read_back_with_their_last_switch_and_highest_fact_version(api, conn):
    """#293: an owner whose own database was lost or restored reads its Builds back (§7.4)."""
    uid, srv = await document(conn)
    await profile(conn, "retrieval")
    await build(api, "retrieval", "b1")
    await included(api, "retrieval", fact(uid, srv, 7))
    await build(api, "retrieval", "b2", state="building")
    await included(api, "retrieval", fact(uid, srv, 8), build_id="b2")
    await build(api, "retrieval", "b2", switch_seq=3, replaces="b1")
    await build(api, "retrieval", "b1", state="retired")
    await build(api, "wiki", "w1", state="building")

    async with api("retrieval") as reporter:
        listed = await reporter.get("/report/v1/builds")
    async with api("canonical") as canonical:
        by_canonical = await canonical.get("/report/v1/builds")
    async with api("s1") as source:
        by_a_source = await source.get("/report/v1/builds")

    assert listed.json() == {
        "builds": [
            {"build_id": "b1", "state": "retired", "switch_seq": 1, "fact_version": 7},
            {"build_id": "b2", "state": "serving", "switch_seq": 3, "fact_version": 8},
        ]
    }
    assert (by_canonical.status_code, by_a_source.status_code) == (403, 401)
