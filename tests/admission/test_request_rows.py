"""The rows of a request, read from the projections' handoff records (#332, admission spec §5.5,
§7.2, §7.4 What a Source sees): `handoff.rows` over what the four calls, the declarations and
the raises leave. Each test passes its own `now`, starting at the real time, as the handoff
tests do."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal

import pytest

from kp_admission import handoff, handoff_declare, knowledge_profile
from kp_admission.registration import ErrorBlock, Pipeline, Progress
from tests.admission.support import RETRIEVAL, WIKI, newer
from tests.admission.test_handoff import ERROR, LATER, TAKEN, WAIT, accept, document, seconds

pytestmark = pytest.mark.docker

FAILED = ErrorBlock(
    domain="retrieval.example", reason="STEP_FAILED", message="not shown", retryable=True
)
PROGRESS = Progress(done=2, total=5, unit="stages")


async def database_clock(conn) -> datetime:
    [(at,)] = await (await conn.execute("SELECT clock_timestamp()")).fetchall()
    return at


async def rows(conn, uid: str, srv: str, now: datetime) -> dict[str, handoff.RowFacts]:
    [found] = await handoff.rows(conn, [(uid, srv, ["retrieval", "wiki"])], now)
    return {r.projection: r for r in found}


async def states(conn, uid: str, srv: str, now: datetime) -> dict[str, str]:
    return {p: r.state for p, r in (await rows(conn, uid, srv, now)).items()}


async def take(conn, now: datetime, pipeline: Pipeline = RETRIEVAL) -> handoff.Offer:
    [offer] = await handoff.take(conn, pipeline, 10, now)
    return offer


async def report(
    conn,
    now: datetime,
    offer: handoff.Offer,
    outcome: Literal["done", "skipped", "failed"],
    pipeline: Pipeline = RETRIEVAL,
) -> None:
    error = {"skipped": ERROR, "failed": FAILED}.get(outcome)
    item = handoff.ReportItem(token=offer.token, outcome=outcome, error=error)
    assert (await handoff.report(conn, pipeline, [item], now))[0] == [TAKEN]


async def done(conn, now: datetime, offer: handoff.Offer, pipeline: Pipeline = RETRIEVAL) -> None:
    [answer] = await handoff.confirm(conn, pipeline, [offer.token], now)
    assert answer.answer == "write"
    await report(conn, now, offer, "done", pipeline)


async def working(conn, now: datetime, offer: handoff.Offer) -> None:
    item = handoff.WorkingItem(token=offer.token, stage="embed", progress=PROGRESS)
    assert await handoff.working(conn, RETRIEVAL, [item], now) == [TAKEN]


async def test_a_done_for_r_or_a_later_revision_serves_the_row(conn):
    """A projection serves R when its record holds R or a later Source Revision as served; one
    that never takes leaves its row waiting with no error."""
    uid, first = await document(conn, "retrieval", "wiki")
    await accept(conn, uid, first)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    second = await newer(conn, uid)

    assert await states(conn, uid, first, now) == {"retrieval": "served", "wiki": "waiting"}
    assert await states(conn, uid, second, now) == {"retrieval": "waiting", "wiki": "waiting"}
    wiki = (await rows(conn, uid, first, now + LATER))["wiki"]
    assert (wiki.error, wiki.stalled_at, wiki.details) == (None, None, None)  # never taken

    await accept(conn, uid, second)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    assert (await states(conn, uid, first, now))["retrieval"] == "served"
    assert (await states(conn, uid, second, now))["retrieval"] == "served"


async def test_a_skip_carries_its_error_and_time_and_belongs_to_one_target(conn):
    """`skipped` is final for the target it was reported for: a new target makes the row waiting
    again until the projection answers for it."""
    uid, first = await document(conn, "retrieval", "wiki")
    await accept(conn, uid, first)
    now = datetime.now(UTC)
    taken = await take(conn, now)
    before = await database_clock(conn)
    await report(conn, now, taken, "skipped")
    after = await database_clock(conn)

    skipped = (await rows(conn, uid, first, now))["retrieval"]
    assert skipped.state == "skipped"
    assert skipped.reported_at and before <= skipped.reported_at <= after  # the database's (#481)
    assert skipped.error is not None and skipped.error["reason"] == "TOO_LONG"

    second = await newer(conn, uid)
    await accept(conn, uid, second)
    for srv in (first, second):
        row = (await rows(conn, uid, srv, datetime.now(UTC)))["retrieval"]
        assert (row.state, row.error) == ("waiting", None)


async def test_a_redo_and_a_reset_change_no_row_and_a_failed_after_a_redo_keeps_the_skip(conn):
    """Rows read revisions, not `seq` (C6), and the last acknowledgement whatever its generation
    (G1): a served row stays served and a skipped one skipped, with the skip's own error, after a
    Redo's offer fails and after a Reset. Only the time of the Redo's take shows on the row that
    is not served, and the Reset leaves it."""
    uid, srv = await document(conn, "retrieval", "wiki")
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    await report(conn, now, await take(conn, now, WIKI), "skipped", WIKI)
    before = await rows(conn, uid, srv, now)

    for projection in ("retrieval", "wiki"):
        await handoff_declare.redo(conn, projection, 1, now)
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    redo = await take(conn, now + seconds(1), WIKI)
    assert redo.kind == "redo"
    await report(conn, now + seconds(1), redo, "failed", WIKI)
    after = await rows(conn, uid, srv, now + seconds(1))
    assert after == before | {"wiki": replace(before["wiki"], taken_at=now + seconds(1))}

    for projection in ("retrieval", "wiki"):
        await handoff_declare.reset(conn, projection, 1, now + seconds(2))
    assert await rows(conn, uid, srv, now + seconds(2)) == after
    assert before["wiki"].error is not None and before["wiki"].error["reason"] == "TOO_LONG"


async def test_a_redo_changes_no_served_row_and_other_rows_follow_its_offer(conn):
    """§5.5, §7.4 Declarations: the Redo's declaration and raise change no row. Its offers are
    offers: a served row stays served through the take and the done; a row that is not served
    follows the offer as any offer: the take shows its time and clears `details`, a `done`
    serves a skipped row, and a silent offer turns a failed row into a stalled waiting one."""
    one, srv = await document(conn, "retrieval", "wiki")
    await accept(conn, one, srv)
    two, srv_two = await document(conn, "retrieval", "wiki")
    await accept(conn, two, srv_two)
    now = datetime.now(UTC)
    for offer in await handoff.take(conn, RETRIEVAL, 10, now):
        if offer.document_uid == one:
            await done(conn, now, offer)
        else:
            await report(conn, now, offer, "failed")
    for offer in await handoff.take(conn, WIKI, 10, now):
        item = handoff.WorkingItem(token=offer.token, stage="embed", progress=PROGRESS)
        assert await handoff.working(conn, WIKI, [item], now) == [TAKEN]
        await report(conn, now, offer, "skipped", WIKI)
    before = await rows(conn, one, srv, now)
    assert (before["retrieval"].state, before["wiki"].state) == ("served", "skipped")
    assert before["wiki"].details == {"stage": "embed", "progress": PROGRESS.model_dump()}

    for projection in ("retrieval", "wiki"):
        await handoff_declare.redo(conn, projection, 1, now)
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    assert await rows(conn, one, srv, now) == before  # the raise shows nothing

    later = now + LATER
    redos = {o.document_uid: o for o in await handoff.take(conn, RETRIEVAL, 10, later)}
    [wiki] = [o for o in await handoff.take(conn, WIKI, 10, later) if o.document_uid == one]
    assert {o.kind for o in [*redos.values(), wiki]} == {"redo"}
    taken = await rows(conn, one, srv, later)
    assert taken["retrieval"] == before["retrieval"]
    assert taken["wiki"] == replace(before["wiki"], details=None, taken_at=later)

    await done(conn, later, redos[one])
    await done(conn, later, wiki, WIKI)
    answered = await rows(conn, one, srv, later)
    assert answered["retrieval"] == before["retrieval"]
    assert answered["wiki"].state == "served"

    silent = (await rows(conn, two, srv_two, later + WAIT))["retrieval"]
    assert (silent.state, silent.stalled_at, silent.taken_at) == ("waiting", later + WAIT, later)


async def test_a_failed_report_fails_the_row_across_a_reset_until_the_next_report(conn):
    """A failed row carries the report's error and time, stays failed while the next offer is
    open and across a Reset (ruled 2026-12-07), and changes at the projection's next report."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await report(conn, now, await take(conn, now), "failed")
    failed = (await rows(conn, uid, srv, now))["retrieval"]
    assert (failed.state, failed.reported_at) == ("failed", now)
    assert failed.error is not None and failed.error["reason"] == "STEP_FAILED"

    await take(conn, now + seconds(60))  # the next offer, open: only its time shows
    failed = replace(failed, taken_at=now + seconds(60))
    assert (await rows(conn, uid, srv, now + seconds(60)))["retrieval"] == failed
    await handoff_declare.reset(conn, "retrieval", 1, now + seconds(61))
    assert (await rows(conn, uid, srv, now + seconds(61)))["retrieval"] == failed

    after = now + seconds(62)
    await done(conn, after, await take(conn, after))
    assert (await states(conn, uid, srv, after))["retrieval"] == "served"


async def test_a_failed_for_an_older_target_counts_only_for_older_requests(conn):
    """A failure counts for the requests of its target's Source Revision or an earlier one; a
    raise to a newer target supersedes the offer and changes no row (O2)."""
    uid, first = await document(conn)
    await accept(conn, uid, first)
    now = datetime.now(UTC)
    await report(conn, now, await take(conn, now), "failed")
    await take(conn, now + seconds(60))  # an offer open when the raise comes
    second = await newer(conn, uid)
    await accept(conn, uid, second)

    later = datetime.now(UTC) + seconds(60)
    assert (await states(conn, uid, first, later))["retrieval"] == "failed"
    assert (await states(conn, uid, second, later))["retrieval"] == "waiting"


async def test_a_silent_offer_stalls_the_row_until_working_or_a_report(conn):
    """An offer whose wait passes with no report stalls the row, seen before any call touches
    the record again; a take does not clear it, a "still working" does. A failure followed by a
    silent offer is a stall, not a failure (O1)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await take(conn, now)

    due = now + WAIT
    assert (await rows(conn, uid, srv, due - seconds(1)))["retrieval"].stalled_at is None
    stalled = (await rows(conn, uid, srv, due))["retrieval"]
    assert (stalled.state, stalled.stalled_at, stalled.error) == ("waiting", due, None)

    again = await take(conn, now + LATER)
    assert (await rows(conn, uid, srv, now + LATER))["retrieval"].stalled_at == due
    await working(conn, now + LATER, again)
    assert (await rows(conn, uid, srv, now + LATER))["retrieval"].stalled_at is None

    await report(conn, now + LATER, again, "failed")
    then = now + 2 * LATER
    await take(conn, then)
    row = (await rows(conn, uid, srv, then + WAIT + seconds(1)))["retrieval"]
    assert (row.state, row.stalled_at) == ("waiting", then + WAIT)


async def test_details_are_the_last_working_of_the_target_and_null_once_served(conn):
    """`details` is the last "still working" of the record's target, kept after the offer ends
    and cleared when a raise changes the target (O3); a served row has none."""
    uid, first = await document(conn)
    await accept(conn, uid, first)
    now = datetime.now(UTC)
    offer = await take(conn, now)
    await working(conn, now, offer)
    shown = {"stage": "embed", "progress": PROGRESS.model_dump()}
    assert (await rows(conn, uid, first, now))["retrieval"].details == shown
    await report(conn, now, offer, "failed")
    assert (await rows(conn, uid, first, now))["retrieval"].details == shown

    second = await newer(conn, uid)
    await accept(conn, uid, second)
    for srv in (first, second):
        assert (await rows(conn, uid, srv, now))["retrieval"].details is None

    later = datetime.now(UTC) + LATER
    offer = await take(conn, later)
    await working(conn, later, offer)
    assert (await rows(conn, uid, second, later))["retrieval"].details == shown
    await done(conn, later, offer)
    assert (await rows(conn, uid, second, later))["retrieval"].details is None


async def test_a_take_shows_its_time_on_a_waiting_row_and_never_taken_shows_none(conn):
    """The row's take time is when the projection last took the Document; a projection that
    never took it has none. Taking changes nothing else on the row."""
    uid, srv = await document(conn, "retrieval", "wiki")
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    before = await rows(conn, uid, srv, now)
    await take(conn, now)

    after = await rows(conn, uid, srv, now)
    assert before["retrieval"].taken_at is None
    assert after["wiki"].taken_at is None
    taken = after["retrieval"]
    assert (taken.state, taken.error, taken.stalled_at, taken.details) == (
        "waiting", None, None, None
    )  # fmt: skip
    assert taken.taken_at == now


async def test_a_take_counts_for_its_target_revision_and_the_earlier_requests(conn):
    """A take of R's revision shows on R's row and on an earlier request's, never on a later
    request's: the later one shows none until its own revision is taken. A raise leaves the
    earlier take's time on R's row."""
    uid, first = await document(conn)
    await accept(conn, uid, first)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    second = await newer(conn, uid)
    await accept(conn, uid, second)
    third = await newer(conn, uid, version="3")
    later = datetime.now(UTC) + LATER

    assert (await rows(conn, uid, second, later))["retrieval"].taken_at is None
    await report(conn, later, await take(conn, later), "failed")
    assert (await rows(conn, uid, first, later))["retrieval"].taken_at is None  # served
    assert (await rows(conn, uid, second, later))["retrieval"].taken_at == later
    await accept(conn, uid, third)
    assert (await rows(conn, uid, second, later))["retrieval"].taken_at == later
    assert (await rows(conn, uid, third, later))["retrieval"].taken_at is None

    last = later + LATER
    await take(conn, last)
    assert (await rows(conn, uid, second, last))["retrieval"].taken_at == last
    assert (await rows(conn, uid, third, last))["retrieval"].taken_at == last


async def test_a_take_of_a_revision_no_other_fact_names_shows_after_a_newer_raise(conn):
    """The take's own revision decides: v1 served, v2 taken and not answered, v3 accepted and not
    taken; v2's row shows v2's take, though only the take names v2's revision."""
    uid, first = await document(conn)
    await accept(conn, uid, first)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    second = await newer(conn, uid)
    await accept(conn, uid, second)
    later = datetime.now(UTC) + seconds(1)
    await take(conn, later)
    third = await newer(conn, uid, version="3")
    await accept(conn, uid, third)

    row = (await rows(conn, uid, second, later))["retrieval"]
    assert (row.state, row.taken_at) == ("waiting", later)


async def test_a_silent_offer_taken_again_shows_the_second_take_and_the_stall_until_working(conn):
    """A take does not clear a stall: the row shows the second take beside PROGRESS_STALLED until
    a "still working" clears it, and `details` are the projection's own as before. A Reset keeps
    the time until the next take."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await take(conn, now)
    due = now + WAIT
    stalled = (await rows(conn, uid, srv, due))["retrieval"]
    assert (stalled.state, stalled.stalled_at, stalled.taken_at) == ("waiting", due, now)

    again = await take(conn, now + LATER)
    row = (await rows(conn, uid, srv, now + LATER))["retrieval"]
    assert (row.state, row.stalled_at, row.taken_at) == ("waiting", due, now + LATER)
    await working(conn, now + LATER, again)
    row = (await rows(conn, uid, srv, now + LATER))["retrieval"]
    assert (row.stalled_at, row.taken_at) == (None, now + LATER)
    assert row.details == {"stage": "embed", "progress": PROGRESS.model_dump()}

    await handoff_declare.reset(conn, "retrieval", 1, now + LATER + seconds(1))
    reset = (await rows(conn, uid, srv, now + LATER + seconds(1)))["retrieval"]
    assert reset.taken_at == now + LATER
    await take(conn, now + LATER + seconds(2))
    taken = (await rows(conn, uid, srv, now + LATER + seconds(2)))["retrieval"]
    assert taken.taken_at == now + LATER + seconds(2)


async def test_a_served_row_and_a_removal_take_show_no_offer_time(conn):
    """A served row shows no take, as it shows no details. A removal is no take of a revision:
    after a profile drops the projection, its removal's take shows nothing for R."""
    uid, srv = await document(conn, "retrieval", "wiki")
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    held = await take(conn, now, WIKI)
    [answer] = await handoff.confirm(conn, WIKI, [held.token], now)
    assert answer.answer == "write"  # held: a profile drop owes its removal
    found = await rows(conn, uid, srv, now)
    assert (found["retrieval"].state, found["retrieval"].taken_at) == ("served", None)
    assert found["wiki"].taken_at == now

    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    later = now + LATER
    removal = await take(conn, later, WIKI)
    assert removal.action == "remove"
    assert (await rows(conn, uid, srv, later))["wiki"].taken_at is None


async def test_a_record_of_an_earlier_generation_shows_what_it_showed(conn):
    """A Reset rewrites a record only when a call next touches it. Read before that, the record
    shows its last acknowledgement, and an offer the Reset ended never shows as a stall."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    served = await rows(conn, uid, srv, now)

    other, other_srv = await document(conn)
    await accept(conn, other, other_srv)
    now = datetime.now(UTC)
    await take(conn, now)  # open, due at now + WAIT
    await handoff_declare.reset(conn, "retrieval", 1, now + seconds(1))

    assert await rows(conn, uid, srv, now + LATER) == served
    row = (await rows(conn, other, other_srv, now + LATER))["retrieval"]
    assert (row.state, row.stalled_at) == ("waiting", None)


async def test_only_the_record_of_the_current_resource_counts(conn):
    """A record in another Resource serves nothing, as for readiness (§7.1)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    await conn.execute("UPDATE document SET resource_id = 'res_2' WHERE document_uid = %s", (uid,))
    assert (await states(conn, uid, srv, now))["retrieval"] == "waiting"


async def test_a_record_whose_projection_has_no_row_reads_as_stored(conn):
    """A record whose projection has no handoff_projection row (`holders` allows for one) reads
    as stored: no Reset is known for it."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await done(conn, now, await take(conn, now))
    await conn.execute("DELETE FROM handoff_projection WHERE projection = 'retrieval'")
    assert (await states(conn, uid, srv, now))["retrieval"] == "served"
