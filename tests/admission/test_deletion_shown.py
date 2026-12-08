"""The deletion a Source sees (#334, admission spec §5.5-§5.8, §8, §11; ADR-0017): the Document is
`deleting` until the enforcement judgment and `deleted` from it, and a deleted generation leaves
the API 30 days after the judgment. The projections' workers call /handoff/v1/, the Source calls
/v1/, and `enforce` runs one judgment as its CronJob does."""

# ruff: noqa: F811 (the fixture api of test_readiness, imported, is a test parameter)

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, LiteralString

import psycopg
import pytest

from kp_admission import deletion, handoff, handoff_declare
from kp_admission.requests import record_outcome
from kp_admission.status import refresh
from tests.admission.support import candidate, newer, request
from tests.admission.test_handoff import accept, acknowledged, take
from tests.admission.test_readiness import api, listed, offers, profile, seen, worked  # noqa: F401
from tests.admission.test_status import counting, document

pytestmark = pytest.mark.docker


async def enforce(conn, now: datetime | None = None):
    return await deletion.enforce(conn, now or datetime.now(UTC), restore=0)


async def record(api, document_id: str = "A") -> dict[str, Any]:
    """The Document's record (§5.6)."""
    async with api("s1") as source:
        response = await source.get(f"/v1/documents/{document_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def delete(api, document_id: str = "A") -> dict[str, Any]:
    async with api("s1") as source:
        response = await source.delete(f"/v1/documents/{document_id}")
    assert response.status_code == 202, response.text
    return response.json()


async def held(api, conn, document_id: str = "A") -> str:
    """A Document of s1 that `retrieval`, its only required projection, wrote: its uid."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn, document_id)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    return uid


async def removed(conn, *uids: str) -> None:
    """`retrieval` takes the removals of `uids`, confirms each, clears its store, reports done."""
    now = datetime.now(UTC)
    offers = [o for o in await take(conn, now) if o.document_uid in uids]
    found = sorted((o.document_uid, o.action) for o in offers)
    assert found == [(u, "remove") for u in sorted(uids)]
    for offer in offers:
        await acknowledged(conn, offer, now)


async def clock(conn) -> datetime:
    """The database's clock, which stamps the deletion and the judgment."""
    return (await (await conn.execute("SELECT clock_timestamp()")).fetchone())[0]


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


async def test_a_deletion_is_deleting_until_judged_then_deleted_since_the_judgment(api, conn):
    """§7.1, §8: `deleting` from the deletion, through a removal acknowledged and not yet judged,
    to `deleted` at the judgment, which is its `since`; the emptied fields hold in both."""
    await held(api, conn)
    before = await clock(conn)
    await delete(api)
    after = await clock(conn)
    deleting, its_record = await seen(api), await record(api)
    await worked(api, "retrieval")  # the removal: confirmed, store cleared, done
    removed_ = await seen(api)
    judging = await clock(conn)
    assert await enforce(conn) == {"enforced": 1}
    judged = await clock(conn)
    deleted, deleted_record = await seen(api), await record(api)

    assert (deleting["readiness"], its_record["readiness"]) == ("deleting", "deleting")
    assert before <= at(deleting["since"]) <= after
    assert (removed_["readiness"], removed_["since"]) == ("deleting", deleting["since"])
    assert (deleted["readiness"], deleted_record["readiness"]) == ("deleted", "deleted")
    assert judging <= at(deleted["since"]) <= judged
    for status in (deleting, removed_, deleted):
        assert (status["canonical"], status["serving"], status["latest"]) == (None, [], None)
    for fields in (its_record, deleted_record):
        assert (fields["title"], fields["source_url"], fields["metadata"]) == (None, None, None)


async def test_a_deleted_generation_leaves_30_days_after_its_judgment_and_never_before(api, conn):
    """§11: a generation judged 31 days ago is 404 and out of the list; one judged 29 days ago
    is not; one recorded 31 days ago and never judged stays, however old."""
    await profile(conn, "retrieval")
    for document_id in "ABC":
        uid, srv = await document(conn, document_id)
        await accept(conn, uid, srv)
    await worked(api, "retrieval")
    for document_id in "ABC":
        await delete(api, document_id)
    await removed(conn, "doc_s1_A", "doc_s1_B")
    assert await enforce(conn) == {"enforced": 2, "held": 1}
    await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '31 days'")
    for document_id, days in (("A", 31), ("B", 29)):
        await conn.execute(
            "UPDATE request SET terminal_at = terminal_at - make_interval(days => %s)"
            " WHERE kind = 'delete' AND document_uid = %s",
            (days, f"doc_s1_{document_id}"),
        )
    async with api("s1") as source:
        gone = [
            (await source.get(path)).status_code
            for path in ("/v1/documents/A", "/v1/documents/A/status")
        ]

    assert gone == [404, 404]
    assert (await record(api, "B"))["readiness"] == "deleted"
    assert ((await seen(api, "C"))["readiness"], (await record(api, "C"))["readiness"]) == (
        "deleting",
        "deleting",
    )
    assert await listed(api) == ["B", "C"]


async def test_the_list_shows_a_deleting_generation_beside_the_new_one_and_filters_it(api, conn):
    """§5.7, §8: a deletion's generation is listed `deleting` with no `latest` and no flag, beside
    the generation declared after it, which the Document routes show."""
    old = await held(api, conn)
    await delete(api)
    new, _ = await document(conn, "A", generation=2)
    async with api("s1") as source:
        entries = (await source.get("/v1/documents")).json()["documents"]

    assert [(e["document_uid"], e["readiness"]) for e in entries] == [
        (old, "deleting"),
        (new, "not_ready"),
    ]
    assert (entries[0]["latest"], entries[0]["needs_source_action"]) == (None, False)
    assert await listed(api, readiness="deleting") == ["A"]
    assert await listed(api, readiness="deleted") == []
    assert (await seen(api))["document_uid"] == new


# ---- the delete request a Source sees, and the Document's `deletion` (S2) --------------------

# The fields every request shows (§5.5), a delete request's included.
REQUEST = {
    "request_id", "kind", "state", "phase", "document_id", "document_uid", "source_revision_id",
    "source_version", "initiator", "retry_of", "retried_by", "batch_id", "created_at",
    "updated_at", "terminal_at", "projections", "error", "trace_id", "details",
}  # fmt: skip


async def shown_request(api, request_id: str) -> dict[str, Any]:
    async with api("s1") as source:
        response = await source.get(f"/v1/requests/{request_id}")
    assert response.status_code == 200, response.text
    return response.json()


def rows(request: dict[str, Any]) -> list[tuple[str, str]]:
    return [(r["projection"], r["state"]) for r in request["projections"]]


async def declare(conn, **declared) -> None:
    """One run of `kp-admission declare`: the walks of a profile change, and `declared`."""
    await handoff_declare.run(conn, handoff_declare.Declarations(**declared), datetime.now(UTC))


async def test_delete_is_202_processing_and_the_status_names_who_holds_it(api, conn):
    """§5.5, §5.6, §5.8: the call records the deletion; the request is `processing` with a row
    `waiting` for the projection that holds the Document, which `deletion.held_by` names."""
    uid = await held(api, conn)
    before = await clock(conn)
    accepted = await delete(api)
    after = await clock(conn)
    deletion_ = (await seen(api))["deletion"]
    request = await shown_request(api, accepted["request_id"])

    assert accepted == {
        "request_id": accepted["request_id"],
        "kind": "delete",
        "state": "processing",
    }
    assert before <= at(deletion_["requested_at"]) <= after
    assert deletion_ == {
        "request_id": accepted["request_id"], "state": "processing",
        "requested_at": deletion_["requested_at"], "held_by": ["retrieval"],
        "purge_at": (at(deletion_["requested_at"]) + timedelta(days=30))
        .isoformat().replace("+00:00", "Z"),
        "error": None,
    }  # fmt: skip
    assert set(request) == REQUEST
    assert (request["kind"], request["state"], request["document_uid"]) == (
        "delete",
        "processing",
        uid,
    )
    assert (request["phase"], request["source_revision_id"], request["source_version"]) == (
        None,
    ) * 3
    assert (request["retried_by"], request["terminal_at"], request["error"]) == (None,) * 3
    assert request["projections"] == [{"projection": "retrieval", "state": "waiting"}]


async def test_a_removal_acknowledged_by_one_of_two_makes_its_row_removed_only(api, conn):
    """§5.5: a row is `removed` once its projection's records are not possibly held; the other
    still holds the Document, which stays `deleting`."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    request_id = (await delete(api))["request_id"]
    await worked(api, "retrieval")
    status, request = await seen(api), await shown_request(api, request_id)

    assert rows(request) == [("retrieval", "removed"), ("wiki", "waiting")]
    assert (status["readiness"], status["deletion"]["held_by"]) == ("deleting", ["wiki"])


async def test_the_judgment_makes_the_request_succeeded_and_the_document_deleted_at_one_time(
    api, conn
):
    """§8: every row `removed` is not yet `succeeded`: the judgment is; the request's
    terminal_at and the Document's since are that one moment, and a repeated DELETE returns the
    request in its state then."""
    await held(api, conn)
    request_id = (await delete(api))["request_id"]
    await worked(api, "retrieval")
    pending, pending_status = await shown_request(api, request_id), await seen(api)
    assert await enforce(conn) == {"enforced": 1}
    judged, status = await shown_request(api, request_id), await seen(api)
    again = await delete(api)

    assert (pending["state"], rows(pending)) == ("processing", [("retrieval", "removed")])
    assert (pending_status["readiness"], pending_status["deletion"]["held_by"]) == ("deleting", [])
    assert (judged["state"], rows(judged)) == ("succeeded", [("retrieval", "removed")])
    assert judged["terminal_at"] is not None
    assert judged["terminal_at"] == status["since"]
    assert (status["readiness"], status["deletion"]["state"]) == ("deleted", "succeeded")
    assert (status["deletion"]["held_by"], status["deletion"]["error"]) == ([], None)
    assert status["deletion"]["requested_at"] == pending_status["deletion"]["requested_at"]
    assert at(status["deletion"]["purge_at"]) == at(status["deletion"]["requested_at"]) + timedelta(
        days=30
    )  # counted from the deletion, not the judgment
    assert again == {"request_id": request_id, "kind": "delete", "state": "succeeded"}


async def test_a_silent_projection_holds_only_the_documents_it_holds(api, conn):
    """B2: a projection that does not pull for a day holds back the deletion of the Document it
    wrote, with its row `waiting`; a required projection that never held the other Document
    holds nothing back, and its row reads `removed` (§5.5)."""
    await profile(conn, "retrieval")
    for document_id in "AB":
        uid, srv = await document(conn, document_id)
        await accept(conn, uid, srv)
        if document_id == "A":
            await worked(api, "retrieval")
    written, never = await delete(api, "A"), await delete(api, "B")
    assert await enforce(conn, datetime.now(UTC) + timedelta(days=1)) == {"enforced": 1, "held": 1}

    a, b = (
        await shown_request(api, written["request_id"]),
        await shown_request(api, never["request_id"]),
    )
    assert (a["state"], rows(a)) == ("processing", [("retrieval", "waiting")])
    assert (b["state"], rows(b)) == ("succeeded", [("retrieval", "removed")])
    assert ((await seen(api, "A"))["readiness"], (await seen(api, "B"))["readiness"]) == (
        "deleting",
        "deleted",
    )


async def test_a_retirement_lets_the_next_run_judge_what_its_projection_held(api, conn):
    """F4: a retired projection's records are removed, so the deletion it held back is judged
    at the next run; its row, recorded at the deletion, reads `removed`."""
    await held(api, conn)
    request_id = (await delete(api))["request_id"]
    assert await enforce(conn) == {"held": 1}
    await profile(conn)  # a profile naming it refuses the retirement
    await declare(conn, retire={"retrieval": 1})
    assert await enforce(conn) == {"enforced": 1}
    request = await shown_request(api, request_id)

    assert (request["state"], rows(request)) == ("succeeded", [("retrieval", "removed")])
    assert (await seen(api))["readiness"] == "deleted"


async def test_a_restore_declared_and_not_applied_keeps_the_document_deleting(api, conn):
    """§7.4 Declarations: while a declared restore is not applied, enforce judges nothing,
    even with every row `removed`."""
    await held(api, conn)
    request_id = (await delete(api))["request_id"]
    await worked(api, "retrieval")
    stopped = await deletion.enforce(conn, datetime.now(UTC), restore=1)
    request, status = await shown_request(api, request_id), await seen(api)

    assert stopped == {"suspended_restore": 1}
    assert (request["state"], rows(request)) == ("processing", [("retrieval", "removed")])
    assert (status["readiness"], status["deletion"]["state"]) == ("deleting", "processing")


async def test_a_reset_after_the_judgment_changes_neither_deleted_nor_the_rows(api, conn):
    """F5, ADR-0017 point 9: the rows and held_by are recorded at the judgment; a Reset after it
    has the platform offer and confirm the removal again, and the Source sees no change."""
    await held(api, conn)
    request_id = (await delete(api))["request_id"]
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}
    judged, status = await shown_request(api, request_id), await seen(api)
    async with api("retrieval") as http:
        reset = await http.post("/handoff/v1/resets", json={"number": 1})
    after_reset, status_after = await shown_request(api, request_id), await seen(api)
    again = await worked(api, "retrieval")

    assert reset.json()["applied"] is True
    assert (judged["state"], rows(judged)) == ("succeeded", [("retrieval", "removed")])
    assert (status["readiness"], status["deletion"]["held_by"]) == ("deleted", [])
    assert (after_reset, status_after) == (judged, status)
    assert [o["action"] for o in again] == ["remove"]  # offered again, inside the platform
    assert (await shown_request(api, request_id), await seen(api)) == (judged, status)


async def test_a_projection_not_required_that_held_the_document_keeps_its_row_after_its_ack(
    api, conn
):
    """§5.5: the rows are the projections required at the deletion and any other whose record
    was possibly held then: wiki, dropped from the profile before its removal was acknowledged,
    is `waiting`, then `removed`, and still listed at the judgment."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    await profile(conn, "retrieval")
    request_id = (await delete(api))["request_id"]
    holding = await shown_request(api, request_id)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    # A removal stored as acknowledged before the deletion: the name recorded then keeps the row.
    await conn.execute(
        "UPDATE handoff_record SET acknowledged_at = acknowledged_at - interval '1 hour'"
        " WHERE projection = 'wiki'"
    )
    assert await enforce(conn) == {"enforced": 1}

    assert rows(holding) == [("retrieval", "waiting"), ("wiki", "waiting")]
    assert rows(await shown_request(api, request_id)) == [
        ("retrieval", "removed"),
        ("wiki", "removed"),
    ]


async def test_a_reset_before_the_judgment_adds_a_row_that_stays_after_the_ack(api, conn):
    """§5.5: a projection whose record becomes possibly held after the deletion (a Reset) joins
    the rows, `waiting`, and stays as `removed` once it acknowledges the removal again."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    await profile(conn, "retrieval")
    await declare(conn)  # the profile walk offers wiki the removal
    assert [o["action"] for o in await worked(api, "wiki")] == ["remove"]
    request_id = (await delete(api))["request_id"]
    before_reset = await shown_request(api, request_id)
    async with api("wiki") as http:
        assert (await http.post("/handoff/v1/resets", json={"number": 1})).status_code == 200
    reset = await shown_request(api, request_id)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    acknowledged_again = await shown_request(api, request_id)
    assert await enforce(conn) == {"enforced": 1}
    judged = await shown_request(api, request_id)

    assert rows(before_reset) == [("retrieval", "waiting")]
    assert rows(reset) == [("retrieval", "waiting"), ("wiki", "waiting")]
    assert rows(acknowledged_again) == [("retrieval", "removed"), ("wiki", "removed")]
    assert (judged["state"], rows(judged)) == (
        "succeeded",
        [("retrieval", "removed"), ("wiki", "removed")],
    )


# The api pod's clock against the database's (#481), as large as leaves the reports unchanged.
# Ahead: under the write window (60 s) a confirmed removal's report still lands in its window,
# and under removal_wait_s (120 s) its offer has not expired. Behind: a report's `now` decides
# nothing that an hour earlier changes.
AHEAD, BEHIND = timedelta(seconds=50), timedelta(hours=1)


def skewed(monkeypatch, by: timedelta) -> None:
    """The reports route's clock `by` ahead of the database's (behind when negative)."""
    report = handoff.report

    async def shifted(conn, pipeline, items, now):
        return await report(conn, pipeline, items, now + by)

    monkeypatch.setattr(handoff, "report", shifted)


async def dropped(api, conn) -> str:
    """A Document of s1 that retrieval and wiki wrote, then wiki dropped from the profile and
    offered the removal by the profile walk: its uid."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    await profile(conn, "retrieval")
    await declare(conn)
    return uid


async def test_a_removal_reported_before_the_deletion_gets_no_row_whatever_the_api_clock(
    api, conn, monkeypatch
):
    """§5.5 (#481): wiki acknowledged its removal before the deletion, so it held nothing then
    or later: no row, until and at the judgment, with the reports route's clock ahead."""
    await dropped(api, conn)
    skewed(monkeypatch, AHEAD)
    assert [o["action"] for o in await worked(api, "wiki")] == ["remove"]
    request_id = (await delete(api))["request_id"]
    deleting = await shown_request(api, request_id)
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}

    assert rows(deleting) == [("retrieval", "waiting")]
    assert rows(await shown_request(api, request_id)) == [("retrieval", "removed")]


async def test_a_removal_reported_after_the_deletion_stays_removed_whatever_the_api_clock(
    api, conn, monkeypatch
):
    """§5.5 (#481): wiki's record became possibly held after the deletion (a Reset); its removal,
    acknowledged after the deletion, keeps its row `removed`, with the reports route's clock
    behind, until and at the judgment."""
    await dropped(api, conn)
    await worked(api, "wiki")
    request_id = (await delete(api))["request_id"]
    async with api("wiki") as http:
        assert (await http.post("/handoff/v1/resets", json={"number": 1})).status_code == 200
    skewed(monkeypatch, -BEHIND)
    for projection in ("retrieval", "wiki"):
        await worked(api, projection)
    acknowledged_again = await shown_request(api, request_id)
    assert await enforce(conn) == {"enforced": 1}
    judged = await shown_request(api, request_id)

    assert rows(acknowledged_again) == [("retrieval", "removed"), ("wiki", "removed")]
    assert rows(judged) == [("retrieval", "removed"), ("wiki", "removed")]


async def test_the_deletion_has_one_database_time_for_deleted_at_and_since(api, conn):
    """§5.6, §8 (#481): the deletion's time, read from the database's clock once the call holds
    the Document's records, is both its deleted_at and the `deleting` readiness's since."""
    uid = await held(api, conn)
    before = await clock(conn)
    await delete(api)
    after = await clock(conn)
    cursor = await conn.execute(
        "SELECT deleted_at, readiness_since FROM document WHERE document_uid = %s", (uid,)
    )
    [(deleted_at, since)] = await cursor.fetchall()

    assert before <= deleted_at <= after
    assert since == deleted_at


async def test_a_removal_counted_after_the_deletion_changes_the_rows_never_the_judgment(api, conn):
    """§8 (#481): the judgment and held_by read only what is possibly held. wiki's removal,
    acknowledged before the deletion, is stored as after it: the rows gain wiki, `removed`, but
    held_by names retrieval alone, the judgment holds while retrieval holds, and judges the
    deletion once retrieval acknowledges its removal."""
    await dropped(api, conn)
    await worked(api, "wiki")
    request_id = (await delete(api))["request_id"]
    await conn.execute(
        "UPDATE handoff_record SET acknowledged_at = acknowledged_at + interval '1 hour'"
        " WHERE projection = 'wiki'"
    )
    shown, status = await shown_request(api, request_id), await seen(api)
    first = await enforce(conn)
    await worked(api, "retrieval")

    assert rows(shown) == [("retrieval", "waiting"), ("wiki", "removed")]
    assert status["deletion"]["held_by"] == ["retrieval"]
    assert first == {"held": 1}
    assert await enforce(conn) == {"enforced": 1}


async def test_one_record_still_held_keeps_its_projections_row_waiting(api, conn):
    """§5.5: a row is `waiting` while ANY record of the projection for the Document is possibly
    held. Written in hr-all, moved to hr-mgr and written there, the Document has two records of
    `retrieval`; with only hr-mgr's removal acknowledged the row is `waiting`, held_by names it,
    and the judgment holds it."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    await conn.execute(
        "UPDATE document SET resource_id = 's1/hr-mgr' WHERE document_uid = %s", (uid,)
    )
    later = await newer(conn, uid)
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (later, uid)
    )
    await accept(conn, uid, later)
    now = datetime.now(UTC)
    for offer in await take(conn, now, 100):
        if offer.action == "write" and offer.resource_id == "s1/hr-mgr":
            await acknowledged(conn, offer, now)
    request_id = (await delete(api))["request_id"]
    now = datetime.now(UTC)
    # hr-all's removal, offered at the move, stays unacknowledged.
    [removal] = [o for o in await take(conn, now, 100) if o.resource_id == "s1/hr-mgr"]
    await acknowledged(conn, removal, now)
    request, status = await shown_request(api, request_id), await seen(api)

    assert rows(request) == [("retrieval", "waiting")]
    assert status["deletion"]["held_by"] == ["retrieval"]
    assert await enforce(conn) == {"held": 1}


async def test_a_delete_request_leaves_30_days_after_it_succeeded_and_never_before(api, conn):
    """§5.5, §11: judged 31 days ago it is 404, 29 days ago it is not; recorded 31 days ago and
    never judged it stays `processing`."""
    await profile(conn, "retrieval")
    for document_id in "ABC":
        uid, srv = await document(conn, document_id)
        await accept(conn, uid, srv)
    await worked(api, "retrieval")
    requests = {d: (await delete(api, d))["request_id"] for d in "ABC"}
    await removed(conn, "doc_s1_A", "doc_s1_B")
    assert await enforce(conn) == {"enforced": 2, "held": 1}
    await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '31 days'")
    await conn.execute("UPDATE request SET created_at = created_at - interval '31 days'")
    for document_id, days in (("A", 31), ("B", 29)):
        await conn.execute(
            "UPDATE request SET terminal_at = terminal_at - make_interval(days => %s)"
            " WHERE request_id = %s",
            (days, requests[document_id]),
        )
    async with api("s1") as source:
        gone = (await source.get(f"/v1/requests/{requests['A']}")).status_code
        again = (await source.delete("/v1/documents/A")).status_code

    assert (gone, again) == (404, 404)
    assert (await shown_request(api, requests["B"]))["state"] == "succeeded"
    assert (await shown_request(api, requests["C"]))["state"] == "processing"


async def test_a_delete_after_a_new_declaration_deletes_the_new_generation(api, conn):
    """§5.8: once the document_id is declared again, DELETE deletes that generation; the routes
    show it, and the list both."""
    old = await held(api, conn)
    first = await delete(api)
    new, _ = await document(conn, "A", generation=2)
    shown_before = (await seen(api))["document_uid"]
    second = await delete(api)
    request = await shown_request(api, second["request_id"])
    async with api("s1") as source:
        entries = (await source.get("/v1/documents")).json()["documents"]

    assert shown_before == new
    assert second["request_id"] != first["request_id"]
    assert request["document_uid"] == new
    assert (await seen(api))["document_uid"] == new
    assert [(e["document_uid"], e["readiness"]) for e in entries] == [
        (old, "deleting"),
        (new, "deleting"),
    ]


async def test_a_delete_once_a_later_generation_expired_is_404_while_the_routes_show_the_earlier(
    api, conn
):
    """§5.8 as written (O2): an earlier generation still `deleting` stays on the routes (§5.6)
    after a later one, judged, has expired; DELETE is 404, since a later generation exists. The
    earlier deletion goes on, and its delete request stays readable."""
    old = await held(api, conn)
    earlier = (await delete(api))["request_id"]
    await document(conn, "A", generation=2)
    await delete(api)
    assert await enforce(conn) == {"enforced": 1, "held": 1}
    await conn.execute(
        "UPDATE request SET terminal_at = now() - interval '31 days'"
        " WHERE kind = 'delete' AND state = 'enforced'"
    )
    status = await seen(api)
    async with api("s1") as source:
        again = await source.delete("/v1/documents/A")

    assert (status["document_uid"], status["readiness"]) == (old, "deleting")
    assert again.status_code == 404, again.text
    assert (await shown_request(api, earlier))["state"] == "processing"
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}


async def test_the_cancelled_request_and_the_delete_request_agree(api, conn):
    """§5.5, §8: a process request waiting for its projection at the deletion is `cancelled`
    with its row as it stood, and its terminal_at is the deletion's time (#481); the delete
    request lists the same projection, `waiting`."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    process_id, _ = await request(conn, uid, srv)
    assert await record_outcome(
        conn, process_id, "succeeded", None, None, candidate(uid, process_id)
    )
    async with api("retrieval") as http:  # the write let through, not yet acknowledged
        [offer] = await offers(http)
        await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
    delete_id = (await delete(api))["request_id"]
    cancelled, deleting = await shown_request(api, process_id), await shown_request(api, delete_id)
    deletion_ = (await seen(api))["deletion"]

    assert (cancelled["state"], rows(cancelled)) == ("cancelled", [("retrieval", "waiting")])
    assert (deleting["state"], rows(deleting)) == ("processing", [("retrieval", "waiting")])
    assert at(cancelled["terminal_at"]) == at(deletion_["requested_at"])


async def test_the_status_of_a_deleting_document_costs_one_statement_more(api, conn, monkeypatch):
    """The record and a list page read nothing more for a deletion than for a live Document (B
    stays live beside A); the status of a `deleting` generation reads its records once more, and
    a `deleted` one nothing more."""
    await held(api, conn)
    uid, srv = await document(conn, "B")
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    executed = counting(monkeypatch)

    async def measured(*paths: str) -> list[int]:
        counts = []
        async with api("s1") as source:
            for path in paths:
                executed.clear()
                assert (await source.get(path)).status_code == 200
                counts.append(len(executed))
        return counts

    live = await measured("/v1/documents/A", "/v1/documents/A/status", "/v1/documents")
    await delete(api)
    deleting = await measured("/v1/documents/A", "/v1/documents/A/status", "/v1/documents")
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}
    deleted = await measured("/v1/documents/A/status")

    assert deleting == [live[0], deleting[1], live[2]]
    assert (live[0], deleting[1], deleted[0]) == (3, 4, 3)


async def test_a_deletion_not_judged_10_minutes_after_is_deletion_stalled_until_the_judgment(
    api, conn
):
    """§5.5, §7.2, §12: from 10 minutes after the deletion was recorded until the judgment, the
    delete request and the Document's `deletion` carry DELETION_STALLED, at the target that
    passed; at 9 minutes neither does."""
    await held(api, conn)
    request_id = (await delete(api))["request_id"]
    await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '9 minutes'")
    early = await shown_request(api, request_id), (await seen(api))["deletion"]
    await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '2 minutes'")
    stalled, summary = await shown_request(api, request_id), (await seen(api))["deletion"]
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}
    judged, judged_summary = await shown_request(api, request_id), (await seen(api))["deletion"]

    assert (early[0]["error"], early[1]["error"]) == (None, None)
    target = at(summary["requested_at"]) + timedelta(minutes=10)
    assert stalled["error"] == summary["error"] == {
        "domain": "admission.knowledge-platform", "reason": "DELETION_STALLED",
        "message": "Not finished within the time limit; the platform owner is alerted.",
        "retryable": False, "metadata": {"cause": "platform"},
        "occurred_at": target.isoformat().replace("+00:00", "Z"),
    }  # fmt: skip
    assert target <= await clock(conn)
    assert (judged["state"], judged["error"], judged_summary["error"]) == ("succeeded", None, None)


# ---- deletions an earlier image recorded, and the OpenAPI document (S4) -----------------------


async def test_deletions_an_earlier_image_recorded_show_as_section_8_says(api, conn):
    """§8, §13: an earlier image recorded no rows' names, stored readiness `deleted` at the
    deletion, and judged with `enforced` and terminal_at only. Its `applied` shows `processing`
    and `deleting`, rows from the records alone; its `enforced` shows `succeeded` and `deleted`
    at its terminal_at, with no rows (ADR-0017 point 8)."""
    await profile(conn, "retrieval")
    for document_id in "AB":
        uid, srv = await document(conn, document_id)
        await accept(conn, uid, srv)
    await worked(api, "retrieval")
    applied, enforced = (
        (await delete(api, "A"))["request_id"],
        (await delete(api, "B"))["request_id"],
    )
    await removed(conn, "doc_s1_B")
    # As the earlier image wrote them.
    await conn.execute("UPDATE request SET projections = NULL WHERE kind = 'delete'")
    await conn.execute("UPDATE document SET readiness = 'deleted' WHERE deleted_at IS NOT NULL")
    await conn.execute(
        "UPDATE request SET state = 'enforced', terminal_at = now() + interval '1 minute'"
        " WHERE request_id = %s",
        (enforced,),
    )
    a, a_status = await shown_request(api, applied), await seen(api, "A")
    b, b_status = await shown_request(api, enforced), await seen(api, "B")

    assert (a["state"], rows(a), a["terminal_at"]) == (
        "processing",
        [("retrieval", "waiting")],
        None,
    )
    assert (a_status["readiness"], a_status["since"]) == (
        "deleting",
        a_status["deletion"]["requested_at"],
    )
    assert (b["state"], b["projections"]) == ("succeeded", [])
    assert (b_status["readiness"], b_status["since"]) == ("deleted", b["terminal_at"])
    assert at(b["terminal_at"]) > at(b_status["deletion"]["requested_at"])


async def test_the_openapi_document_names_the_deletion_and_the_delete_answer(api):
    async with api("s1") as source:
        document = (await source.get("/openapi.json")).json()
    schemas = document["components"]["schemas"]
    status = schemas["DocumentStatus"]["properties"]["deletion"]
    accepted = document["paths"]["/v1/documents/{document_id}"]["delete"]["responses"]["202"]
    answer = schemas[accepted["content"]["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]]

    assert status["anyOf"][0]["$ref"].endswith("/Deletion")
    assert set(schemas["Deletion"]["properties"]) == {
        "request_id", "state", "requested_at", "held_by", "purge_at", "error",
    }  # fmt: skip
    assert schemas["Deletion"]["properties"]["state"]["enum"] == ["processing", "succeeded"]
    assert set(answer["properties"]) == {"request_id", "kind", "state"}
    assert answer["properties"]["state"]["enum"] == ["processing", "succeeded"]


# ---- the judgment beside a refresh and beside another run; a deletion beside a report --------


def paused(monkeypatch) -> tuple[asyncio.Event, asyncio.Event]:
    """Pauses the first `enforce` to read the records, holding the Document's lock: `inside` is
    set once it waits, and it goes on when `gate` is set."""
    gate, inside = asyncio.Event(), asyncio.Event()
    real = handoff.deletion_records

    async def reading(*args, **kwargs):
        found = await real(*args, **kwargs)
        if not inside.is_set():
            inside.set()
            await gate.wait()
        return found

    monkeypatch.setattr(handoff, "deletion_records", reading)
    return gate, inside


async def waiting_for_a_lock(conn) -> None:
    """Returns once another session waits for a row lock; fails when none does in 10 s."""
    async with asyncio.timeout(10):
        while not (await (await conn.execute(
            "SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
        )).fetchall()):  # fmt: skip
            await asyncio.sleep(0.01)


async def stored(conn, uid: str) -> tuple[str, datetime, datetime]:
    """The Document's stored readiness and since, and its delete request's terminal_at."""
    cursor = await conn.execute(
        "SELECT d.readiness, d.readiness_since, r.terminal_at FROM document d"
        " JOIN request r ON r.request_id = d.delete_request_id WHERE d.document_uid = %s",
        (uid,),
    )
    [found] = await cursor.fetchall()
    return found


async def test_a_refresh_that_waits_behind_the_judgment_keeps_deleted_and_its_since(
    api, conn, dsn, monkeypatch
):
    """§7.4 Readiness changes: a recompute that waits for the Document's lock while the judgment
    holds it reads the judgment once it has the lock: the stored readiness stays `deleted`, since
    the judgment's terminal_at."""
    uid = await held(api, conn)
    await delete(api)
    await worked(api, "retrieval")
    gate, inside = paused(monkeypatch)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as judge,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as recompute,
    ):
        judging = asyncio.create_task(deletion.enforce(judge, datetime.now(UTC), restore=0))
        await inside.wait()
        refreshing = asyncio.create_task(refresh(recompute, [uid]))
        await waiting_for_a_lock(conn)
        gate.set()
        assert await judging == {"enforced": 1}
        await refreshing
    readiness, since, judged = await stored(conn, uid)

    assert (readiness, since) == ("deleted", judged)


async def test_two_overlapping_runs_judge_a_deletion_once(api, conn, dsn, monkeypatch, caplog):
    """§8: of two `enforce` runs that overlap, the one that records the judgment counts and logs
    it; the other changes nothing, so since stays the judgment's terminal_at."""
    uid = await held(api, conn)
    request_id = (await delete(api))["request_id"]
    await worked(api, "retrieval")
    gate, inside = paused(monkeypatch)
    caplog.set_level("INFO", logger="kp_admission.deletion")
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as one,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other,
    ):
        first = asyncio.create_task(deletion.enforce(one, datetime.now(UTC), restore=0))
        await inside.wait()
        second = asyncio.create_task(deletion.enforce(other, datetime.now(UTC), restore=0))
        await waiting_for_a_lock(conn)
        gate.set()
        runs = [await first, await second]
    readiness, since, judged = await stored(conn, uid)
    logged = [
        r for r in caplog.records
        if r.getMessage() == "deletion enforced"
        and getattr(r, "correlation", {}).get("request_id") == request_id
    ]  # fmt: skip

    assert runs == [{"enforced": 1}, {}]
    assert (readiness, since) == ("deleted", judged)
    assert len(logged) == 1


async def removal_beside_a_deletion(api, conn, dsn, locking: LiteralString) -> str:
    """wiki, dropped from the profile, confirms its removal. A second session runs `locking` on
    the Document's uid and holds those row locks; a deletion starts and waits for them, and
    wiki's removal report commits meanwhile; then the second session lets go. Returns the
    delete request's id."""
    uid = await dropped(api, conn)
    async with api("wiki") as http:
        [offer] = await offers(http)
        confirmed = await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
        assert [a["answer"] for a in confirmed.json()["answers"]] == ["write"]
        async with await psycopg.AsyncConnection.connect(dsn) as holder:
            await holder.execute(locking, (uid,))
            deleting = asyncio.create_task(delete(api))
            await waiting_for_a_lock(conn)
            item = {"token": offer["token"], "outcome": "done"}
            reporting = asyncio.create_task(
                http.post("/handoff/v1/reports", json={"items": [item]})
            )
            # Its commit, not a lock wait: the report's recompute then waits for the Document.
            async with asyncio.timeout(10):
                while not (await (await conn.execute(
                    "SELECT 1 FROM handoff_record WHERE projection = 'wiki'"
                    " AND acknowledged_action = 'remove'"
                )).fetchall()):  # fmt: skip
                    await asyncio.sleep(0.01)
            await holder.rollback()
            request_id = (await deleting)["request_id"]
            assert (await reporting).status_code == 200
    return request_id


async def test_a_removal_committed_while_the_deletion_waits_for_the_document_gets_no_row(
    api, conn, dsn
):
    """§5.5 (#481), one clock: the deletion's transaction starts, then waits for the Document's
    lock; meanwhile wiki's removal report commits. The report came first, so wiki held nothing at
    the deletion: no row, until and at the judgment."""
    request_id = await removal_beside_a_deletion(
        api, conn, dsn, "SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE"
    )
    shown = await shown_request(api, request_id)
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}

    assert rows(shown) == [("retrieval", "waiting")]
    assert rows(await shown_request(api, request_id)) == [("retrieval", "removed")]


async def test_a_removal_committed_while_the_deletion_waits_for_a_record_gets_no_row(
    api, conn, dsn
):
    """§5.5 (#481): the deletion holds the Document and waits for retrieval's record, which it
    locks before wiki's; meanwhile wiki's removal report locks wiki's record and commits. The
    report came first, so wiki held nothing at the deletion: no row, until and at the judgment.
    The deletion reads its time only once it holds every record of the Document."""
    request_id = await removal_beside_a_deletion(
        api,
        conn,
        dsn,
        "SELECT 1 FROM handoff_record WHERE document_uid = %s AND projection = 'retrieval'"
        " FOR UPDATE",
    )
    shown = await shown_request(api, request_id)
    await worked(api, "retrieval")
    assert await enforce(conn) == {"enforced": 1}

    assert rows(shown) == [("retrieval", "waiting")]
    assert rows(await shown_request(api, request_id)) == [("retrieval", "removed")]
