"""The request a Source sees (#332, admission spec §5.5, §7.2): the state and phase it is shown,
derived from the stored state, the projections' rows read from the handoff records, and settling:
the shown state recorded once every row is final. The projections' workers call the /handoff/v1/
routes; the Source reads its request."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from prometheus_client import REGISTRY
from psycopg.types.json import Jsonb

from kp_admission import (
    deletion,
    gauges,
    handoff,
    handoff_declare,
    knowledge_profile,
    reports,
    scan,
    status,
)
from kp_admission import shown as kp_shown
from kp_admission.api import RequestView
from kp_admission.dispatcher import dispatch_due
from kp_admission.requests import record_outcome
from kp_admission.shown import PLATFORM_FAILURE, STOPPED_FAILURE
from tests.admission import test_readiness
from tests.admission.support import PIPELINES, candidate, clock, request
from tests.admission.test_handoff import ERROR as SKIP
from tests.admission.test_handoff import accept
from tests.admission.test_readiness import finalized, profile, worked
from tests.admission.test_status import PIPELINE, document, report, run_a

pytestmark = pytest.mark.docker

api = test_readiness.api  # the fixture: the Source s1 and each projection, by token
ENDED = datetime(2026, 11, 19, 8, 3, tzinfo=UTC)  # canonical processing's end, as reported
# A failure of canonical processing, with the four fields its error block always carries.
FAILURE = {"domain": "kp-canonicalization", "reason": "X", "message": "m", "retryable": True}


async def succeeded(conn, uid: str, srv: str, initiator: str = "source") -> str:
    """A request of `srv` whose canonical processing succeeded with its own candidate."""
    request_id, _ = await request(conn, uid, srv, initiator=initiator)
    assert await record_outcome(
        conn, request_id, "succeeded", None, ENDED, candidate(uid, request_id)
    )
    return request_id


async def shown(api, request_id: str) -> dict[str, Any]:
    async with api("s1") as source:
        response = await source.get(f"/v1/requests/{request_id}")
    assert response.status_code == 200, response.text
    RequestView.model_validate(response.json())  # the shape the OpenAPI document publishes
    return response.json()


def waiting(projection: str) -> dict[str, Any]:
    return {"projection": projection, "state": "waiting", "error": None, "taken_at": None,
            "details": None}  # fmt: skip


async def test_after_canonical_success_the_request_waits_in_the_projections_phase(api, conn):
    """A1: one waiting row per projection the profile requires; the stored state stays."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))

    body = await shown(api, request_id)

    assert (body["state"], body["phase"], body["terminal_at"]) == (
        "processing", "projections", None
    )  # fmt: skip
    assert body["projections"] == [waiting("retrieval"), waiting("wiki")]
    cursor = await conn.execute("SELECT state FROM request WHERE request_id = %s", (request_id,))
    assert await cursor.fetchone() == ("succeeded",)


async def at_a_glance(api, request_id: str) -> tuple[Any, ...]:
    """What a take must not change: the request's state and phase, its error, the Document's
    readiness, and its list entry's flag."""
    body = await shown(api, request_id)
    async with api("s1") as source:
        status_ = (await source.get("/v1/documents/A/status")).json()
        [entry] = (await source.get("/v1/documents")).json()["documents"]
    return (body["state"], body["phase"], body["error"], status_["readiness"],
            entry["needs_source_action"])  # fmt: skip


async def test_a_taken_offer_shows_on_its_row_and_changes_no_state_readiness_or_flag(api, conn):
    """A take shows its time on the row, an RFC 3339 string, and nothing else changes: the row
    stays waiting with no error and no details, the request processing in the projections
    phase, the Document's readiness and the list's needs_source_action as before (#469)."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    before = await at_a_glance(api, request_id)
    taken = datetime.now(UTC)
    assert len(await handoff.take(conn, PIPELINES["retrieval"], 10, taken)) == 1

    body = await shown(api, request_id)

    assert await at_a_glance(api, request_id) == before
    assert before == ("processing", "projections", None, "canonical_ready", False)
    [retrieval, wiki] = body["projections"]
    at = taken.isoformat().replace("+00:00", "Z")
    assert retrieval == waiting("retrieval") | {"taken_at": at}
    assert wiki == waiting("wiki")


async def test_a_settled_requests_rows_keep_their_take_time_and_older_rows_show_none(api, conn):
    """Settling records each row with its take's time, and it changes no more when the projection
    takes a later version. A row recorded without the field, by an image before it, shows it
    null (#469)."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await worked(api, "retrieval", "skipped")
    await worked(api, "wiki")
    settled = await shown(api, request_id)
    took = settled["projections"][0]["taken_at"]
    await accept(conn, uid, await finalized(conn, uid))
    assert len(await handoff.take(conn, PIPELINES["retrieval"], 10, datetime.now(UTC))) == 1

    assert settled["state"] == "succeeded"
    assert took is not None and settled["projections"][1]["taken_at"] is None  # served
    assert await shown(api, request_id) == settled

    await conn.execute(  # as an image before #469 recorded them
        "UPDATE request SET projections = (SELECT jsonb_agg(p - %s) FROM"
        " jsonb_array_elements(projections) p) WHERE request_id = %s",
        ("taken_at", request_id),
    )
    older = await shown(api, request_id)
    assert older == settled | {"projections": [
        settled["projections"][0] | {"taken_at": None}, settled["projections"][1]
    ]}  # fmt: skip


def served(projection: str) -> dict[str, Any]:
    return {"projection": projection, "state": "served", "error": None, "taken_at": None,
            "details": None}  # fmt: skip


async def test_the_request_settles_when_every_row_is_final_and_then_changes_no_more(api, conn):
    """A2: each required projection's done for R settles the request at that moment; what the
    projections do afterwards shows on the Document, not on the request."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await worked(api, "retrieval")
    one = await shown(api, request_id)
    before = datetime.now(UTC)
    await worked(api, "wiki")
    after = datetime.now(UTC)
    settled = await shown(api, request_id)

    await accept(conn, uid, await finalized(conn, uid))
    await worked(api, "retrieval", "skipped")

    assert (one["state"], one["projections"]) == (
        "processing",
        [served("retrieval"), waiting("wiki")],
    )
    assert (settled["state"], settled["phase"]) == ("succeeded", None)
    assert settled["projections"] == [served("retrieval"), served("wiki")]
    assert before <= datetime.fromisoformat(settled["terminal_at"]) <= after
    assert await shown(api, request_id) == settled


def skipped(projection: str, occurred_at: str, taken_at: str | None) -> dict[str, Any]:
    """The row of a skip of test_handoff_api's ERROR: no cause, so the platform's message."""
    error = {"domain": "wiki.example", "reason": "TOO_LONG", "message": PLATFORM_FAILURE,
             "retryable": False, "metadata": {}, "occurred_at": occurred_at}  # fmt: skip
    return {"projection": projection, "state": "skipped", "error": error, "taken_at": taken_at,
            "details": None}  # fmt: skip


async def test_one_skipped_and_one_served_settle_and_so_do_two_skipped(api, conn):
    """A3: a skip is final; all rows skipped is succeeded, each row saying why."""
    await profile(conn, "retrieval", "wiki")
    one = await succeeded(conn, *await document(conn, "A"))
    await worked(api, "retrieval")
    before, asked = datetime.now(UTC), await clock(conn)
    await worked(api, "wiki", "skipped")
    one_shown = await shown(api, one)
    both = await succeeded(conn, *await document(conn, "B"))
    await worked(api, "retrieval", "skipped")
    await worked(api, "wiki", "skipped")
    both_shown = await shown(api, both)

    assert one_shown["state"] == "succeeded"
    [retrieval, wiki] = one_shown["projections"]
    assert retrieval == served("retrieval")
    assert wiki == skipped("wiki", wiki["error"]["occurred_at"], wiki["taken_at"])
    took = datetime.fromisoformat(wiki["taken_at"])
    reported = datetime.fromisoformat(wiki["error"]["occurred_at"])
    assert before <= took and asked <= reported  # the pod's clock; the database's (#481)
    assert both_shown["state"] == "succeeded"
    assert [r["state"] for r in both_shown["projections"]] == ["skipped", "skipped"]


async def test_with_no_required_projection_canonical_success_settles_the_request(api, conn):
    """A4: in the transaction that records canonical success (report intake and the reconciler
    both record it so; test_reconciler has the reconciler's run)."""
    before = datetime.now(UTC)
    request_id = await succeeded(conn, *await document(conn))
    body = await shown(api, request_id)

    assert (body["state"], body["phase"], body["projections"]) == ("succeeded", None, [])
    assert before <= datetime.fromisoformat(body["terminal_at"]) <= datetime.now(UTC)


async def test_a_platform_refresh_of_a_served_revision_settles_at_canonical_end(api, conn):
    """A14: its rows follow the same rules, so a projection serving R is served from the start."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await succeeded(conn, uid, srv)
    await worked(api, "retrieval")
    refresh = await succeeded(conn, uid, srv, initiator="platform")

    body = await shown(api, refresh)
    assert (body["state"], body["projections"]) == ("succeeded", [served("retrieval")])


async def test_the_scan_settles_a_request_its_recompute_missed(api, conn):
    """A5: a skip whose recompute did not run leaves readiness as it is, so the readiness pass
    does not touch the Document; the scan's own pass settles the request, and counts it. A GET
    never settles (it writes nothing)."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await handoff.take(conn, PIPELINES["retrieval"], 10, now)
    item = handoff.ReportItem(token=offer.token, outcome="skipped", error=SKIP)
    await handoff.report(conn, PIPELINES["retrieval"], [item], now)  # and no recompute
    missed = await shown(api, request_id)

    await scan.run(conn, datetime.now(UTC))

    assert missed["state"] == "processing"
    assert [r["state"] for r in missed["projections"]] == ["skipped"]
    assert (await shown(api, request_id))["state"] == "succeeded"
    # One number, exported by the api; the counter has no `scan` series (its pod is not scraped).
    await gauges.observe(conn)
    assert REGISTRY.get_sample_value("kp_admission_requests_settled_by_scan") == 1.0
    assert finals("scan") == 0.0


async def test_a_failed_row_shows_only_what_a_source_may_read_and_the_request_waits(api, conn):
    """A8, A12: a failure keeps the request processing; of the report's error block a Source
    reads domain, reason, retryable, metadata.cause and the platform's time of the report, and
    the reporter's message only when the cause is the source."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    reported = datetime.now(UTC)
    for pipeline, cause in ((PIPELINES["retrieval"], "source"), (PIPELINES["wiki"], "platform")):
        [offer] = await handoff.take(conn, pipeline, 10, reported)
        error = handoff.ErrorBlock(
            domain=pipeline.track, reason="BAD_TABLE", message="row 3: s3cr3t", retryable=True,
            metadata={"cause": cause, "category": "x"}, support_ref="run/7",
            occurred_at="2026-01-01T00:00:00Z",
        )  # fmt: skip
        item = handoff.ReportItem(token=offer.token, outcome="failed", error=error)
        [[result], _] = await handoff.report(conn, pipeline, [item], reported)
        assert result.result == "taken"

    body = await shown(api, request_id)

    assert (body["state"], body["phase"]) == ("processing", "projections")
    at = reported.isoformat().replace("+00:00", "Z")
    assert [r["error"] for r in body["projections"]] == [
        {"domain": "retrieval", "reason": "BAD_TABLE", "message": "row 3: s3cr3t",
         "retryable": True, "metadata": {"cause": "source"}, "occurred_at": at},
        {"domain": "wiki", "reason": "BAD_TABLE", "message": PLATFORM_FAILURE,
         "retryable": True, "metadata": {"cause": "platform"}, "occurred_at": at},
    ]  # fmt: skip
    assert [r["state"] for r in body["projections"]] == ["failed", "failed"]


async def test_a_silent_offer_shows_progress_stalled_on_a_waiting_row(api, conn):
    """A6: the offer's wait passed with no report; the error's time is the deadline that passed
    (§7.2). A projection that never takes shows no error."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    brief = PIPELINES["retrieval"].model_copy(update={"wait_s": 1})
    taken = datetime.now(UTC)
    assert len(await handoff.take(conn, brief, 10, taken)) == 1
    await asyncio.sleep(1.2)

    [retrieval, wiki] = (await shown(api, request_id))["projections"]

    due = taken + timedelta(seconds=1)
    assert retrieval["state"] == "waiting"
    assert retrieval["error"] == {
        "domain": "admission.knowledge-platform", "reason": "PROGRESS_STALLED",
        "message": "Not finished within the time limit; the platform owner is alerted.",
        "retryable": False, "metadata": {"cause": "platform"},
        "occurred_at": due.isoformat().replace("+00:00", "Z"),
    }  # fmt: skip
    assert wiki == waiting("wiki")


async def test_a_later_revision_served_settles_the_earlier_request(api, conn):
    """A13: a projection that never wrote R settles R's request when it serves a later one."""
    await profile(conn, "retrieval")
    uid, first = await document(conn)
    earlier = await succeeded(conn, uid, first)
    later = await succeeded(conn, uid, await finalized(conn, uid))
    await worked(api, "retrieval")  # one offer: the current target, version 2

    for request_id in (earlier, later):
        body = await shown(api, request_id)
        assert (body["state"], body["projections"]) == ("succeeded", [served("retrieval")])


async def test_a_request_that_ended_before_shows_what_it_showed(api, conn):
    """A11: no projections recorded: its stored state and terminal_at, and no rows."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    ended = {}
    for state in ("succeeded", "failed"):
        request_id, _ = await request(conn, uid, srv)
        await conn.execute(  # as the image before #332 ended it
            "UPDATE request SET state = %s, terminal_at = %s WHERE request_id = %s",
            (state, ENDED, request_id),
        )
        ended[state] = await shown(api, request_id)

    for state, body in ended.items():
        assert (body["state"], body["phase"], body["projections"]) == (state, None, [])
        assert body["terminal_at"] == "2026-11-19T08:03:00Z"


async def test_retried_by_names_the_next_request_of_the_revision_and_source_version(api, conn):
    """A17: the next process request of the Source Revision that is not a platform refresh."""
    uid, srv = await document(conn)
    first, _ = await request(conn, uid, srv)
    await record_outcome(conn, first, "failed", FAILURE, ENDED)
    alone = await shown(api, first)
    refresh, _ = await request(conn, uid, srv, initiator="platform")
    await record_outcome(conn, refresh, "failed", FAILURE, ENDED)
    after_refresh = await shown(api, first)
    retry, created = await request(conn, uid, srv, retry_of=first)
    assert created

    assert (alone["retried_by"], alone["source_version"]) == (None, "1")
    assert after_refresh["retried_by"] is None
    assert (await shown(api, first))["retried_by"] == retry
    assert (await shown(api, retry))["retried_by"] is None


async def test_a_request_expires_30_days_after_it_is_shown_final(api, conn):
    """§11: from the final time; a request waiting for projections never expires."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    waits = await succeeded(conn, uid, srv)
    await conn.execute("UPDATE request SET terminal_at = now() - interval '31 days'")
    async with api("s1") as source:
        assert (await source.get(f"/v1/requests/{waits}")).status_code == 200
        await worked(api, "retrieval")
        assert (await source.get(f"/v1/requests/{waits}")).status_code == 200
        await conn.execute("UPDATE request SET final_at = now() - interval '31 days'")
        assert (await source.get(f"/v1/requests/{waits}")).status_code == 404


async def test_a_reset_changes_no_row_and_settles_nothing(api, conn):
    """A9 and §7.4 (O5, ruled 2026-12-07): no recompute follows a Reset, because a Reset changes
    no row: a served row stays served and a failed one failed, and the request keeps waiting
    when a recompute runs anyway. (A retirement is refused while a Knowledge Profile names the
    projection: test_handoff_declare's test_retirement_waits_while_a_profile_names_it_then_
    removes_the_records, so it removes no record a row reads.)"""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await worked(api, "retrieval")
    await worked(api, "wiki", "failed")
    before = await shown(api, request_id)

    for projection in ("retrieval", "wiki"):
        await handoff_declare.reset(conn, projection, 1, datetime.now(UTC))
    await status.refresh(conn, [uid])
    after = await shown(api, request_id)

    assert [r["state"] for r in before["projections"]] == ["served", "failed"]
    assert (after["state"], after["projections"]) == ("processing", before["projections"])


async def test_a_request_waiting_for_projections_is_not_active(api, conn):
    """A18: the stored state is succeeded, so a new request of the same Source Revision (a
    resend, the scan's rerun) is made as before #332."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    waits = await succeeded(conn, uid, srv)

    again, created = await request(conn, uid, srv)

    assert (await shown(api, waits))["phase"] == "projections"
    assert created and again != waits


def finals(point: str) -> float:
    labels = {"state": "succeeded", "point": point}
    return REGISTRY.get_sample_value("kp_admission_requests_final_total", labels) or 0.0


async def test_settling_is_counted_and_logged_by_where_it_ran(api, conn, caplog):
    """For #78: kp_admission_requests_final_total by state and point, and a `request final`
    line with the rows counted by state."""
    before = {p: finals(p) for p in ("canonical_end", "recompute")}
    await succeeded(conn, *await document(conn, "A"))
    await profile(conn, "retrieval")
    request_id = await succeeded(conn, *await document(conn, "B"))
    with caplog.at_level(logging.INFO, logger="kp_admission.shown"):
        await worked(api, "retrieval")

    assert {p: finals(p) - n for p, n in before.items()} == {"canonical_end": 1, "recompute": 1}
    # By request_id: what ran before may have left the root logger at INFO (test_cli).
    logged = [r for r in caplog.records if r.getMessage() == "request final"]
    [line] = [r for r in logged if r.__dict__["correlation"]["request_id"] == request_id]
    assert line.correlation == {  # type: ignore[attr-defined]
        "request_id": request_id, "document_uid": "doc_s1_B", "state": "succeeded",
        "point": "recompute", "rows": {"served": 1},
    }  # fmt: skip


async def test_a_deletion_cancels_the_requests_not_shown_final_and_keeps_their_rows(api, conn):
    """A16: queued, canonical phase and projections phase all show cancelled with no error, the
    last with its rows as they stood when the deletion was recorded; a request already shown
    succeeded or failed stays so. A result that comes after changes nothing (§8)."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    settled = await succeeded(conn, uid, srv)
    await worked(api, "retrieval")
    await worked(api, "wiki")
    failed, _ = await request(conn, uid, srv)
    await record_outcome(conn, failed, "failed", FAILURE, ENDED)
    waits = await succeeded(conn, uid, await finalized(conn, uid))
    await worked(api, "retrieval")
    running, _ = await request(conn, uid, await finalized(conn, uid))
    await dispatch_due(conn, run_a)  # and the ended requests' outbox rows
    parse = reports.Report(**report(running, 1, "parse", "running"))
    assert (await reports.take(conn, PIPELINE, parse)).result == "recorded"
    queued, _ = await request(conn, uid, await finalized(conn, uid))
    before = await shown(api, waits)

    deleted_at = await clock(conn)  # the database stamps the deletion (#481)
    assert await deletion.delete(
        conn, tenant_id="t1", source_id="s1", document_id="A", trace_id="t"
    )
    await record_outcome(conn, running, "succeeded", None, ENDED, candidate(uid, running))
    bodies = {r: await shown(api, r) for r in (settled, failed, waits, running, queued)}

    assert (bodies[settled]["state"], bodies[failed]["state"]) == ("succeeded", "failed")
    for request_id in (waits, running, queued):
        body = bodies[request_id]
        assert (body["state"], body["phase"], body["error"]) == ("cancelled", None, None)
        assert deleted_at <= datetime.fromisoformat(body["terminal_at"]) <= await clock(conn)
    assert bodies[waits]["projections"] == before["projections"] == [
        served("retrieval"), waiting("wiki")
    ]  # fmt: skip
    assert bodies[running]["projections"] == bodies[queued]["projections"] == []


async def test_a_success_that_formed_no_canonical_revision_shows_failed(api, conn):
    """A15: NO_CANONICAL_REVISION, the platform's message, at the end of canonical processing;
    no rows, whatever the Source requires."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    request_id, _ = await request(conn, uid, srv)
    assert await record_outcome(conn, request_id, "succeeded", None, ENDED, None)

    body = await shown(api, request_id)

    assert (body["state"], body["phase"], body["projections"]) == ("failed", None, [])
    assert body["terminal_at"] == "2026-11-19T08:03:00Z"
    assert body["error"] == {
        "domain": "admission.knowledge-platform", "reason": "NO_CANONICAL_REVISION",
        "message": PLATFORM_FAILURE, "retryable": False, "metadata": {"cause": "platform"},
        "occurred_at": "2026-11-19T08:03:00Z",
    }  # fmt: skip


async def test_a_reset_keeps_a_stall_whether_or_not_a_call_stored_the_expiry(api, conn):
    """G1: an offer silent past its due time before a Reset is a stall, read before any call
    touches the record and after a locking call stores the Reset's rewrite."""
    await profile(conn, "retrieval")
    request_id = await succeeded(conn, *await document(conn))
    brief = PIPELINES["retrieval"].model_copy(update={"wait_s": 1})
    [offer] = await handoff.take(conn, brief, 10, datetime.now(UTC))
    item = handoff.WorkingItem(token=offer.token, stage="embed", progress=None)
    assert await handoff.working(conn, brief, [item], datetime.now(UTC))
    await asyncio.sleep(1.2)
    stalled = (await shown(api, request_id))["projections"]

    await handoff_declare.reset(conn, "retrieval", 1, datetime.now(UTC))
    read = (await shown(api, request_id))["projections"]
    late = handoff.ReportItem(token=offer.token, outcome="failed", error=SKIP)
    await handoff.report(conn, brief, [late], datetime.now(UTC))  # ignored; stores the rewrite
    stored = (await shown(api, request_id))["projections"]

    assert stalled[0]["error"]["reason"] == "PROGRESS_STALLED"
    assert stalled[0]["details"] == {"stage": "embed", "progress": None}
    assert read == stalled
    assert stored == stalled


async def test_the_scan_counts_a_request_whose_missed_recompute_also_left_readiness(api, conn):
    """A `done` whose recompute did not run leaves both readiness and the request behind; the
    scan's gauge counts the request it settles whichever of its passes reaches it first."""
    await profile(conn, "retrieval")
    request_id = await succeeded(conn, *await document(conn))
    now = datetime.now(UTC)
    [offer] = await handoff.take(conn, PIPELINES["retrieval"], 10, now)
    await handoff.confirm(conn, PIPELINES["retrieval"], [offer.token], now)
    item = handoff.ReportItem(token=offer.token, outcome="done")
    await handoff.report(conn, PIPELINES["retrieval"], [item], now)  # and no recompute

    await scan.run(conn, datetime.now(UTC))
    await gauges.observe(conn)

    assert (await shown(api, request_id))["state"] == "succeeded"
    assert REGISTRY.get_sample_value("kp_admission_requests_settled_by_scan") == 1.0


async def test_a_projection_the_source_drops_leaves_the_rows_and_does_not_come_back(api, conn):
    """§5.5: a projection the Source removes leaves the set, and adding it back later does not
    bring it back; so a request whose dropped projection was retired in between still settles."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    await profile(conn, "retrieval")  # wiki dropped
    await status.refresh_source(conn, "s1")  # as set-profile does
    await profile(conn, "retrieval", "wiki")
    await status.refresh_source(conn, "s1")
    readded = await shown(api, request_id)

    await profile(conn, "retrieval")  # dropped again, its removals done, then retired
    await status.refresh_source(conn, "s1")
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), datetime.now(UTC))).ok
    await worked(api, "wiki")
    retire = handoff_declare.Declarations(retire={"wiki": 1})
    assert (await handoff_declare.run(conn, retire, datetime.now(UTC))).ok
    await profile(conn, "retrieval", "wiki")
    await worked(api, "retrieval")
    retired = await shown(api, request_id)

    assert readded["projections"] == [waiting("retrieval")]
    assert (retired["state"], retired["projections"]) == ("succeeded", [served("retrieval")])


async def test_a_skip_with_no_stored_error_shows_no_error(api, conn):
    """A skip acknowledged before its error was stored on its own (0003 found none to copy)
    shows `error: null`, not a block of empty fields."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    await worked(api, "wiki", "skipped")
    stored_none = "UPDATE handoff_record SET acknowledged_error = NULL WHERE projection = 'wiki'"
    await conn.execute(stored_none)

    body = await shown(api, request_id)

    wiki = body["projections"][1]
    assert wiki == skipped("wiki", "", wiki["taken_at"]) | {"error": None}
    assert wiki["taken_at"] is not None


async def test_the_scan_counts_what_its_readiness_pass_settles(api, conn, monkeypatch):
    """A `done` landing after the scan's settling pass, its recompute lost, is settled by the
    readiness pass of the same run: the gauge counts it, as the scan's, and the counter does
    not (no scrape sees the scan's pod)."""
    await profile(conn, "retrieval")
    request_id = await succeeded(conn, *await document(conn))
    now = datetime.now(UTC)
    [offer] = await handoff.take(conn, PIPELINES["retrieval"], 10, now)
    await handoff.confirm(conn, PIPELINES["retrieval"], [offer.token], now)

    async def settling_pass_then_done(conn, now):
        item = handoff.ReportItem(token=offer.token, outcome="done")
        await handoff.report(conn, PIPELINES["retrieval"], [item], now)  # and no recompute
        return 0

    monkeypatch.setattr("kp_admission.shown.settle_missed", settling_pass_then_done)
    before = finals("recompute")
    await scan.run(conn, datetime.now(UTC))
    await gauges.observe(conn)

    assert (await shown(api, request_id))["state"] == "succeeded"
    assert REGISTRY.get_sample_value("kp_admission_requests_settled_by_scan") == 1.0
    assert finals("recompute") == before


async def test_a_dropped_projection_leaves_the_rows_when_the_profile_changes(api, conn):
    """§5.5 exact at its source: set-profile takes a removed name out of the unsettled
    requests' recorded projections in its own transaction, so a crash before its walk (no
    recompute here) and a re-add leave the name out, and the request settles."""
    await profile(conn, "retrieval", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    await profile(conn, "retrieval")  # wiki dropped; the walk never runs
    await profile(conn, "retrieval", "wiki")
    readded = await shown(api, request_id)
    await worked(api, "retrieval")
    settled = await shown(api, request_id)

    assert readded["projections"] == [waiting("retrieval")]
    assert (settled["state"], settled["projections"]) == ("succeeded", [served("retrieval")])


async def waits_or_ends(dsn: str, pid: int, task: asyncio.Task) -> None:
    """Returns once the backend `pid` waits for a lock or `task` has ended: the interleaving a
    test forces, whichever way the code under test goes."""
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as watch:
        for _ in range(2000):
            if task.done():
                return
            cursor = await watch.execute(
                "SELECT wait_event_type = 'Lock' FROM pg_stat_activity WHERE pid = %s", (pid,)
            )
            if (await cursor.fetchone()) == (True,):
                return
            await asyncio.sleep(0.005)
    raise AssertionError("neither waiting nor ended")


async def test_a_profile_change_and_a_declaration_naming_waiting_requests_do_not_deadlock(
    conn, dsn
):
    """A batch item names a request (`unchanged`: its revision's newest, which may be waiting),
    and writing it takes KEY SHARE on that request; a declaration writes its items in index
    order, not request_id order. A profile change locking the Source's waiting requests must
    not conflict with that lock, or the two deadlock (found in review of caa6cf53)."""
    await profile(conn, "retrieval", "wiki")
    low, high = sorted([await succeeded(conn, *await document(conn, name)) for name in "AB"])
    async with await psycopg.AsyncConnection.connect(dsn) as declaring:  # one transaction

        async def item(index: int, request_id: str) -> None:  # batches._insert_item's columns
            await declaring.execute(
                "INSERT INTO batch_item (batch_id, index, tenant_id, document_id, document_uid,"
                " status, request_id, source_revision_id, declared)"
                " SELECT 'bat_x', %s, 't1', d.document_id, d.document_uid, 'unchanged',"
                " r.request_id, r.source_revision_id, %s"
                " FROM request r JOIN document d USING (document_uid) WHERE r.request_id = %s",
                (index, Jsonb({}), request_id),
            )

        await declaring.execute(
            "INSERT INTO batch (batch_id, tenant_id, source_id, state, expires_at)"
            " VALUES ('bat_x', 't1', 's1', 'open', now() + interval '1 day')"
        )
        await item(0, high)
        change = asyncio.create_task(
            knowledge_profile.set_profile(
                conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
            )
        )
        await waits_or_ends(dsn, conn.info.backend_pid, change)
        await item(1, low)
        await declaring.commit()
        await change

    cursor = await conn.execute("SELECT projections FROM request ORDER BY request_id")
    assert [[p["projection"] for p in r[0]] for r in await cursor.fetchall()] == [["retrieval"]] * 2


@pytest.mark.parametrize(
    "after",
    [[], [["retrieval", "wiki"]], [["retrieval", "wiki", "rag"]]],
    ids=["drop", "readd", "more"],
)
async def test_a_profile_change_during_a_canonical_end_leaves_the_dropped_name_out(
    conn, dsn, monkeypatch, after: list[list[str]]
):
    """A canonical end records the projections the profile requires; a profile change that
    drops `wiki` meanwhile, then perhaps names it again, leaves it out of that request either
    way, as in either serial order (§5.5). The end is held open after its settle while the
    change runs, until the change waits for it or ends."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    request_id, _ = await request(conn, uid, srv)
    reached, release = asyncio.Event(), asyncio.Event()
    settle = kp_shown.settle

    async def held(c, document_uid, now, point):
        settled = await settle(c, document_uid, now, point)
        reached.set()
        await release.wait()
        return settled

    monkeypatch.setattr(kp_shown, "settle", held)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as ending:
        end = asyncio.create_task(
            record_outcome(ending, request_id, "succeeded", None, ENDED, candidate(uid, request_id))
        )
        await reached.wait()

        async def change() -> None:
            await profile(conn, "retrieval")
            for names in after:
                await profile(conn, *names)

        changing = asyncio.create_task(change())
        await waits_or_ends(dsn, conn.info.backend_pid, changing)
        release.set()
        await end
        await changing
    monkeypatch.setattr(kp_shown, "settle", settle)
    await status.refresh_source(conn, "s1")  # the walk after set-profile

    cursor = await conn.execute(
        "SELECT projections FROM request WHERE request_id = %s", (request_id,)
    )
    [(projections,)] = await cursor.fetchall()
    assert [p["projection"] for p in projections] == ["retrieval"]


async def test_a_profile_change_leaves_a_waiting_request_that_names_no_removed_name_alone(conn):
    """set-profile rewrites, and locks, only the waiting requests naming a name it removes."""
    await profile(conn, "retrieval")
    alone = await succeeded(conn, *await document(conn, "A"))
    await profile(conn, "retrieval", "wiki")
    narrowed = await succeeded(conn, *await document(conn, "B"))
    query = "SELECT request_id, updated_at, projections FROM request ORDER BY request_id"
    before = {r[0]: r[1:] for r in await (await conn.execute(query)).fetchall()}
    await profile(conn, "retrieval")
    after = {r[0]: r[1:] for r in await (await conn.execute(query)).fetchall()}

    assert after[alone] == before[alone]
    assert after[narrowed][1] == [{"projection": "retrieval"}]


DELETED = datetime(2026, 11, 19, 9, 0, tzinfo=UTC)  # as an image without shown.cancel records it


async def deleted_by_an_earlier_image(conn, uid: str) -> None:
    await conn.execute(
        "UPDATE document SET deleted_at = %s WHERE document_uid = %s", (DELETED, uid)
    )


async def final(conn, request_id: str) -> tuple:
    cursor = await conn.execute(
        "SELECT final_state, final_at FROM request WHERE request_id = %s", (request_id,)
    )
    return await cursor.fetchone()


@pytest.mark.parametrize("point", ["scan", "recompute"])
async def test_a_waiting_request_of_a_document_an_earlier_image_deleted_settles_cancelled(
    conn, point: str
):
    """A deletion recorded by an image without shown.cancel leaves its request waiting: the next
    settle records it `cancelled` at the deletion, and the scan finds it no more."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await deleted_by_an_earlier_image(conn, uid)
    now = datetime.now(UTC)

    if point == "scan":
        settled = await kp_shown.settle_missed(conn, now)
    else:
        _, settled = await status.refresh(conn, [uid])
    again = await kp_shown.settle_missed(conn, now)

    assert (settled, again) == (1, 0)
    assert await final(conn, request_id) == ("cancelled", DELETED)


async def test_a_request_active_when_an_earlier_image_deleted_its_document_ends_cancelled(conn):
    """The success case of a request still active at such a deletion: `cancelled`, as the
    deletion would have recorded it (§5.5)."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    request_id, _ = await request(conn, uid, srv)
    await deleted_by_an_earlier_image(conn, uid)

    assert await record_outcome(
        conn, request_id, "succeeded", None, ENDED, candidate(uid, request_id)
    )
    assert await final(conn, request_id) == ("cancelled", DELETED)


async def test_a_name_an_earlier_images_profile_change_dropped_leaves_the_request_at_its_settle(
    conn,
):
    """An earlier image's set-profile narrows no request (rollout or rollback): the next settle
    drops the name, and a re-add after it does not bring it back."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    earlier = "UPDATE source SET projections = %s, profile_seq = gen_random_uuid()::text"
    await conn.execute(earlier, (["retrieval"],))
    await status.refresh(conn, [uid])
    await conn.execute(earlier, (["retrieval", "wiki"],))
    await status.refresh(conn, [uid])

    cursor = await conn.execute(
        "SELECT projections FROM request WHERE request_id = %s", (request_id,)
    )
    assert await cursor.fetchone() == ([{"projection": "retrieval"}],)


async def test_a_request_an_earlier_image_deleted_settles_cancelled_with_no_rows(
    api, conn, monkeypatch
):
    """The rows as they stood at such a deletion cannot be read back: the removal may already be
    acknowledged, which clears what was served. The request is recorded `cancelled` at the
    deletion with no rows (§13), not with rows read after it."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await worked(api, "retrieval")

    async def without_cancel(*_: object) -> int:  # the image before #332's deletion
        return 0

    cancel = kp_shown.cancel
    monkeypatch.setattr(kp_shown, "cancel", without_cancel)
    assert await deletion.delete(
        conn, tenant_id="t1", source_id="s1", document_id="A", trace_id="t"
    )
    monkeypatch.setattr(kp_shown, "cancel", cancel)
    await worked(api, "retrieval")  # the removal acknowledged
    await status.refresh(conn, [uid])

    cursor = await conn.execute(
        "SELECT r.final_state, r.final_at = d.deleted_at, r.projections"
        " FROM request r JOIN document d USING (document_uid) WHERE r.request_id = %s",
        (request_id,),
    )
    assert await cursor.fetchone() == ("cancelled", True, [])


# ---- a row the platform stopped offering (#479) -------------------------------------------------

RETRYABLE = {
    "domain": "rag.example",
    "reason": "UNREADABLE",
    "message": "s3cr3t",
    "retryable": True,
}


async def stopped_by(api, cause: str | None = None) -> None:
    """The rag projection's worker reports its offer failed, retryable: its first failed report
    stops the record (`max_failed_reports` 1)."""
    error = RETRYABLE | ({"metadata": {"cause": cause}} if cause else {})
    async with api("rag") as http:
        [offer] = (await http.post("/handoff/v1/offers", json={"limit": 10})).json()["offers"]
        items = [{"token": offer["token"], "outcome": "failed", "error": error}]
        reported = await http.post("/handoff/v1/reports", json={"items": items})
        assert reported.json()["results"] == [{"result": "taken"}]


def failed_finals() -> float:
    labels = {"state": "failed", "point": "recompute"}
    return REGISTRY.get_sample_value("kp_admission_requests_final_total", labels) or 0.0


async def test_a_row_stopped_at_failed_fails_the_request_at_the_report(api, conn):
    """§5.5 (ruled 2026-12-08): the report that stops a record settles the request, with no scan,
    as `failed` with the platform's PROJECTION_RETRIES_EXHAUSTED; the stopped row keeps the
    owner's domain, reason and cause, with `retryable` false and the fixed message unless the
    cause is the source."""
    await profile(conn, "retrieval", "rag")
    request_id = await succeeded(conn, *await document(conn))
    await worked(api, "retrieval")
    counted = failed_finals()
    before = datetime.now(UTC)
    await stopped_by(api)
    after = datetime.now(UTC)

    body = await shown(api, request_id)

    assert (body["state"], body["phase"]) == ("failed", None)
    assert before <= datetime.fromisoformat(body["terminal_at"]) <= after
    [retrieval, rag] = body["projections"]
    assert retrieval == served("retrieval")
    assert rag["state"] == "failed" and rag["taken_at"] is not None
    assert rag["error"] == {
        "domain": "rag.example", "reason": "UNREADABLE", "message": STOPPED_FAILURE,
        "retryable": False, "metadata": {}, "occurred_at": rag["error"]["occurred_at"],
    }  # fmt: skip
    # The stop's time is the database's clock (#481): a container's clock may lag this one's.
    skew = timedelta(seconds=1)
    assert before - skew <= datetime.fromisoformat(rag["error"]["occurred_at"]) <= after + skew
    assert body["error"] == {
        "domain": "admission.knowledge-platform", "reason": "PROJECTION_RETRIES_EXHAUSTED",
        "message": kp_shown.RETRIES_EXHAUSTED, "retryable": False,
        "metadata": {"cause": "platform"}, "occurred_at": body["terminal_at"],
    }  # fmt: skip
    assert failed_finals() == counted + 1


async def test_a_stopped_row_of_the_sources_cause_keeps_its_message_and_asks_the_source(api, conn):
    await profile(conn, "rag")
    request_id = await succeeded(conn, *await document(conn))
    await stopped_by(api, "source")

    body = await shown(api, request_id)
    status_ = await test_readiness.seen(api)

    assert body["state"] == "failed"
    [rag] = body["projections"]
    assert (rag["error"]["message"], rag["error"]["retryable"]) == ("s3cr3t", False)
    assert rag["error"]["metadata"] == {"cause": "source"}
    assert status_["latest"]["state"] == "failed"


async def test_a_stopped_row_waits_for_the_other_rows_before_the_request_fails(api, conn):
    """Settling still needs every row final: the request stays `processing` with the stopped row
    shown, and fails once the other projection answers."""
    await profile(conn, "rag", "wiki")
    request_id = await succeeded(conn, *await document(conn))
    await stopped_by(api)
    waiting_ = await shown(api, request_id)
    await worked(api, "wiki")
    ended = await shown(api, request_id)

    assert (waiting_["state"], waiting_["phase"], waiting_["error"]) == (
        "processing", "projections", None
    )  # fmt: skip
    assert [r["state"] for r in waiting_["projections"]] == ["failed", "waiting"]
    assert waiting_["projections"][0]["error"]["retryable"] is False
    assert (ended["state"], [r["state"] for r in ended["projections"]]) == (
        "failed", ["failed", "served"]
    )  # fmt: skip


async def test_a_new_revision_before_the_settling_restarts_the_row_and_its_serving_wins(api, conn):
    """A raise restarts a stopped record: its row is an ordinary `failed` again, not final, and
    serving the later revision settles the earlier request `succeeded`."""
    await profile(conn, "rag", "wiki")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await stopped_by(api)
    await accept(conn, uid, await finalized(conn, uid))
    restarted = await shown(api, request_id)
    await worked(api, "wiki")
    await worked(api, "rag")

    assert restarted["state"] == "processing"
    assert restarted["projections"][0]["error"]["retryable"] is True
    assert (await shown(api, request_id))["state"] == "succeeded"


async def test_a_failed_request_stays_failed_when_its_projection_serves_later(api, conn):
    """Recovery shows on the Document: its readiness follows the serving; the request does not
    change (§5.5 Settling)."""
    await profile(conn, "rag")
    uid, srv = await document(conn)
    request_id = await succeeded(conn, uid, srv)
    await stopped_by(api)
    failed = await shown(api, request_id)
    await accept(conn, uid, await finalized(conn, uid))
    await worked(api, "rag")

    assert (await shown(api, request_id)) == failed
    assert (await test_readiness.seen(api))["readiness"] == "ready"


@pytest.mark.parametrize("stored", [True, False], ids=["stored", "unstored"])
@pytest.mark.parametrize("ends", ["offer", "write window"])
async def test_a_row_stopped_by_its_last_deliverys_silence_shows_the_platforms_stall(
    api, conn, ends, stored
):
    """§5.5 (ruled 2026-12-09, #507): a record stopped because its last delivery's offer, or the
    write window it confirmed, ended in silence shows the platform's block: PROGRESS_STALLED,
    not retryable, cause `platform`, the fixed message, at the due time that passed. The scan
    settles its request as `failed` with PROJECTION_RETRIES_EXHAUSTED; no take does, and the scan
    needs none to store the stop first."""
    await profile(conn, "rag")
    request_id = await succeeded(conn, *await document(conn))
    rag = PIPELINES["rag"]  # max_failed_reports 1, wait_s 1800, write_window_s 60
    taken, later = datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
    [offer] = await handoff.take(conn, rag, 10, taken)
    due = taken + timedelta(seconds=1800)
    if ends == "write window":
        assert [a.answer for a in await handoff.confirm(conn, rag, [offer.token], taken)] == [
            "write"
        ]
        due = taken + timedelta(seconds=60)
    if stored:
        assert await handoff.take(conn, rag, 10, later) == []  # stores the stop

    before = await shown(api, request_id)
    await scan.run(conn, later)
    body = await shown(api, request_id)

    assert before["state"] == "processing"
    [row] = body["projections"]
    assert row["state"] == "failed"
    assert row["error"] == {
        "domain": "admission.knowledge-platform", "reason": "PROGRESS_STALLED",
        "message": STOPPED_FAILURE, "retryable": False, "metadata": {"cause": "platform"},
        "occurred_at": due.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }  # fmt: skip
    assert (body["state"], body["error"]["reason"]) == ("failed", "PROJECTION_RETRIES_EXHAUSTED")


async def test_a_silent_stop_a_reset_ends_shows_an_ordinary_failed_row_with_retryable(api, conn):
    """A silent stop is stored, a late token confirms and its `failed` is taken (the row keeps the
    stop's error), then a Reset ends the stop before the request settles: the row is an ordinary
    `failed` row whose error carries all six fields, `retryable` false (§5.5, #507)."""
    await profile(conn, "rag")
    request_id = await succeeded(conn, *await document(conn))
    rag = PIPELINES["rag"]  # max_failed_reports 1
    taken, later = datetime.now(UTC), datetime.now(UTC) + timedelta(hours=1)
    [offer] = await handoff.take(conn, rag, 10, taken)
    assert await handoff.take(conn, rag, 10, later) == []  # stores the silent stop
    assert [a.answer for a in await handoff.confirm(conn, rag, [offer.token], later)] == ["write"]
    item = handoff.ReportItem(token=offer.token, outcome="failed", error=SKIP)
    assert (await handoff.report(conn, rag, [item], later))[0] == [handoff.Result(result="taken")]
    await handoff_declare.reset(conn, "rag", 1, later)

    body = await shown(api, request_id)

    assert body["state"] == "processing"
    [row] = body["projections"]
    assert row["state"] == "failed"
    assert {k: row["error"][k] for k in ("domain", "reason", "message", "retryable")} == {
        "domain": "admission.knowledge-platform", "reason": "PROGRESS_STALLED",
        "message": PLATFORM_FAILURE, "retryable": False,
    }  # fmt: skip


async def test_the_scan_settles_a_stop_its_recompute_missed_and_opens_no_rerun(api, conn):
    await profile(conn, "rag")
    request_id = await succeeded(conn, *await document(conn))
    now = datetime.now(UTC)
    [offer] = await handoff.take(conn, PIPELINES["rag"], 10, now)
    item = handoff.ReportItem(token=offer.token, outcome="failed", error=SKIP)
    _, recompute = await handoff.report(conn, PIPELINES["rag"], [item], now)  # and no recompute
    missed = await shown(api, request_id)

    await scan.run(conn, datetime.now(UTC))
    failed = await shown(api, request_id)
    await scan.run(conn, datetime.now(UTC))

    assert recompute == ["doc_s1_A"]
    assert (missed["state"], failed["state"]) == ("processing", "failed")
    assert failed["error"]["reason"] == "PROJECTION_RETRIES_EXHAUSTED"
    assert (await shown(api, request_id)) == failed
    cursor = await conn.execute("SELECT count(*) FROM request")
    assert await cursor.fetchone() == (1,)
