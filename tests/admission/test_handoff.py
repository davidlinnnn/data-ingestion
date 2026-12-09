"""The projection handoff on PostgreSQL (#412, admission spec §7.4): the records, take, working,
confirm and report, and the raises of Canonical Acceptance and Source Deletion. Each test
passes its own `now`, starting at the real time, since the raises use the real time; the #406
scenario a test follows is named in its docstring."""

import asyncio
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from prometheus_client import REGISTRY

from kp_admission import deletion, handoff, handoff_declare, knowledge_profile
from kp_admission.errors import Refused
from kp_admission.registration import ErrorBlock
from kp_admission.requests import record_outcome
from tests.admission.support import RAG, RETRIEVAL, candidate, newer, request, revision

pytestmark = pytest.mark.docker

WAIT, WINDOW = timedelta(seconds=1800), timedelta(seconds=60)
LATER = timedelta(days=1)  # past every wait, window and retry interval
ERROR = ErrorBlock(domain="wiki.example", reason="TOO_LONG", message="not logged", retryable=False)


async def document(conn, *projections: str) -> tuple[str, str]:
    """A Document of Source s1, whose Knowledge Profile names `projections`, with one Source
    Revision: (document_uid, source_revision_id)."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=list(projections or ["retrieval"])
    )
    return await revision(conn, "s1")


async def accept(conn, uid: str, srv: str, initiator: str = "source") -> str:
    """Canonical Acceptance of a run of `srv`: its Canonical Revision becomes the current one."""
    request_id, _ = await request(conn, uid, srv, initiator=initiator)
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )
    return "crv_" + request_id.removeprefix("req_")


async def delete(conn, uid: str) -> None:
    assert await deletion.delete(
        conn, tenant_id="t1", source_id="s1", document_id=f"papers/{uid}", trace_id="t"
    )


async def take(
    conn, now: datetime, limit: int = 10, removals_only: bool = False
) -> list[handoff.Offer]:
    return await handoff.take(conn, RETRIEVAL, limit, now, removals_only=removals_only)


async def confirm(conn, now: datetime, *tokens: str) -> list[handoff.Answer]:
    return await handoff.confirm(conn, RETRIEVAL, list(tokens), now)


async def report(
    conn, now: datetime, token: str, outcome: str = "done", pipeline=RETRIEVAL
) -> handoff.Result:
    error = ERROR if outcome != "done" else None
    item = handoff.ReportItem(token=token, outcome=outcome, error=error)  # type: ignore[arg-type]
    [result], _ = await handoff.report(conn, pipeline, [item], now)
    return result


async def acknowledged(conn, offer: handoff.Offer, now: datetime) -> None:
    """The owner's whole run of one offer: confirm, write, report done."""
    assert [a.answer for a in await confirm(conn, now, offer.token)] == ["write"]
    assert await report(conn, now, offer.token) == handoff.Result(result="taken")


WRITE = handoff.Answer(answer="write", write_within_s=60)
DISCARD = handoff.Answer(answer="discard")
DONE = handoff.Answer(answer="done")
TAKEN = handoff.Result(result="taken")
IGNORED = handoff.Result(result="ignored")


async def test_accepted_document_is_offered_until_done_and_again_as_update(conn):
    uid, srv = await document(conn)
    first = await accept(conn, uid, srv)
    now = datetime.now(UTC)

    [offer] = await take(conn, now)
    assert (offer.document_uid, offer.resource_id, offer.action, offer.kind) == (
        uid,
        "res_1",
        "write",
        "update",
    )
    assert (offer.source_revision_id, offer.canonical_revision_id) == (srv, first)
    assert await confirm(conn, now, offer.token) == [WRITE]
    assert await report(conn, now, offer.token) == TAKEN
    assert await take(conn, now + LATER) == []

    second = await accept(conn, uid, srv2 := await newer(conn, uid))
    [again] = await take(conn, now + LATER)
    assert (again.kind, again.action, again.source_revision_id, again.canonical_revision_id) == (
        "update",
        "write",
        srv2,
        second,
    )


def seconds(n: float) -> timedelta:
    return timedelta(seconds=n)


async def waiting(conn, pid: int, event: str) -> None:
    """Until the backend `pid` waits on a lock of the kind `event` (pg_stat_activity)."""
    for _ in range(200):
        cursor = await conn.execute(
            "SELECT wait_event FROM pg_stat_activity WHERE pid = %s", (pid,)
        )
        if await cursor.fetchone() == (event,):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"backend {pid} never waited on a {event} lock")


async def test_concurrent_takes_never_hand_out_one_record_twice(conn, dsn):
    """E3: take A holds its records' locks while take B pulls. Both are held after their
    record locks by a lock on canonical_revision, which a take reads last; B reaches it only
    by skipping A's records instead of waiting on them."""
    for _ in range(20):
        await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as locker,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as a,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as b,
    ):
        async with locker.transaction():
            await locker.execute("LOCK TABLE canonical_revision IN ACCESS EXCLUSIVE MODE")
            pulling_a = asyncio.create_task(handoff.take(a, RETRIEVAL, 10, now))
            await waiting(conn, a.info.backend_pid, "relation")
            pulling_b = asyncio.create_task(handoff.take(b, RETRIEVAL, 20, now))
            await waiting(conn, b.info.backend_pid, "relation")  # not "transactionid"
        first, second = await pulling_a, await pulling_b

    offered = [o.document_uid for o in first + second]
    assert (len(first), len(second), len(set(offered))) == (10, 10, 20)


async def test_offer_silent_past_wait_is_offered_again_and_first_holder_gets_write(conn):
    """#406 D3-batch: the team's batch outlasts the wait, so the record is offered again; the
    first holder's token still gets `write` while the seq is unchanged and nobody writes, and
    the Document is written once."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [first] = await take(conn, now)
    assert await take(conn, now + WAIT - seconds(1)) == []

    # Silent past its wait: a failure in a row, offered again after 30 s.
    assert await take(conn, now + WAIT + seconds(29)) == []
    [second] = await take(conn, now + WAIT + seconds(30))
    assert second.document_uid == uid and second.token != first.token

    later = now + WAIT + seconds(40)
    assert await confirm(conn, later, first.token) == [WRITE]
    assert await report(conn, later, first.token) == TAKEN
    assert await confirm(conn, later, second.token) == [DONE]  # the second batch drops it
    assert await report(conn, later, second.token) == IGNORED
    assert await take(conn, later + LATER) == []


async def test_confirm_discards_during_another_window_and_repeats_write_without_extending(conn):
    """#406 E3-two-workers: the first holder is silent, the second writes; the first is held
    off while the window is open, and the second asking again gets the time left."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    [first] = await take(conn, now)
    t = now + WAIT + seconds(30)
    [second] = await take(conn, t)

    assert await confirm(conn, t, second.token) == [WRITE]
    assert await confirm(conn, t + seconds(5), first.token) == [DISCARD]
    assert await confirm(conn, t + seconds(20), second.token) == [
        handoff.Answer(answer="write", write_within_s=40)
    ]
    assert await confirm(conn, t + seconds(50), second.token) == [
        handoff.Answer(answer="write", write_within_s=10)
    ]
    # Its window closed with nothing else in one: let through again, with a new window (model).
    assert await confirm(conn, t + seconds(61), second.token) == [WRITE]


async def test_failed_keeps_open_window_and_removal_waits_for_it(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    assert await confirm(conn, now, offer.token) == [WRITE]

    assert await report(conn, now + seconds(5), offer.token, "failed") == TAKEN
    # The write given up on may still land: its window runs on, for its own token too.
    assert await confirm(conn, now + seconds(10), offer.token) == [
        handoff.Answer(answer="write", write_within_s=50)
    ]
    assert await take(conn, now + seconds(40)) == []

    await delete(conn, uid)
    assert await take(conn, now + seconds(59)) == []
    [removal] = await take(conn, now + seconds(61))
    assert (removal.document_uid, removal.action, removal.kind) == (uid, "remove", "removal")
    assert (removal.source_revision_id, removal.canonical_revision_id) == (None, None)


async def test_late_done_of_first_target_in_a_b_a_is_ignored_and_record_stays_owed(conn):
    """#406 ABA: A, B, then A again; the first A's acknowledgement arrives after B's. No code
    path makes an older Canonical Revision current again, so the test sets A back by hand in a
    transaction that locks the Document, as the raise sites do."""
    uid, srv = await document(conn)
    a = await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [first] = await take(conn, now)
    assert await confirm(conn, now, first.token) == [WRITE]  # its done is delayed

    await accept(conn, uid, await newer(conn, uid))
    assert await take(conn, now + seconds(30)) == []  # the first write's window
    [second] = await take(conn, now + seconds(61))
    await acknowledged(conn, second, now + seconds(61))

    async with conn.transaction():
        await conn.execute("SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,))
        await conn.execute(
            "UPDATE document SET current_canonical_revision_id = %s WHERE document_uid = %s",
            (a, uid),
        )
        await handoff.raise_document(conn, uid, datetime.now(UTC))

    assert await report(conn, now + seconds(62), first.token) == IGNORED
    [third] = await take(conn, now + seconds(62))
    assert (third.action, third.canonical_revision_id, third.source_revision_id) == (
        "write",
        a,
        srv,
    )


async def test_unconfirmed_done_and_skipped_removal_are_refused_and_change_nothing(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)

    assert await report(conn, now, offer.token) == handoff.Result(
        result="refused", reason="UNCONFIRMED"
    )
    assert await take(conn, now + seconds(1)) == []  # its offer is still the current one
    await acknowledged(conn, offer, now + seconds(1))  # not acknowledged by the refused done

    await delete(conn, uid)
    deleted = max(datetime.now(UTC), now + seconds(1))  # the raise stamps the real time
    [removal] = await take(conn, deleted)
    assert await report(conn, deleted, removal.token, "skipped") == handoff.Result(
        result="refused", reason="REMOVAL_NOT_SKIPPABLE"
    )
    await acknowledged(conn, removal, deleted + seconds(1))
    assert await take(conn, now + LATER) == []


async def test_skipped_settles_without_confirm_and_leaves_possibly_held(conn):
    """Possibly held is read through deletion: a held Document's deletion offers a removal,
    one never held offers nothing."""
    never, srv = await document(conn)
    await accept(conn, never, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    assert await report(conn, now, offer.token, "skipped") == TAKEN
    assert await take(conn, now + LATER) == []
    await delete(conn, never)
    assert await take(conn, now + LATER) == []  # still not held

    held, srv = await document(conn)
    await accept(conn, held, srv)
    [offer] = await take(conn, now + LATER)
    await acknowledged(conn, offer, now + LATER)
    await accept(conn, held, await newer(conn, held))
    [offer] = await take(conn, now + 2 * LATER)
    assert await report(conn, now + 2 * LATER, offer.token, "skipped") == TAKEN
    assert await take(conn, now + 3 * LATER) == []
    await delete(conn, held)
    [removal] = await take(conn, now + 3 * LATER)  # still held
    assert (removal.document_uid, removal.action) == (held, "remove")


async def test_confirm_discards_once_the_knowledge_profile_drops_the_projection(conn):
    """The target is computed at confirmation: a Knowledge Profile that no longer names the
    projection leaves nothing to write, before any raise reaches the record."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
    assert await confirm(conn, now, offer.token) == [DISCARD]


async def test_a_discard_for_a_target_not_yet_raised_leaves_the_offer_until_its_due_time(conn):
    """§7.4 Confirmations (#433): the discard ends nothing; the offer runs out its due time,
    which counts as a failure in a row, and the record is offered again, to `discard` again
    while `declare` has not reached it."""
    uid, srv = await document(conn)
    crv = await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
    assert await confirm(conn, now, offer.token) == [DISCARD]
    assert await take(conn, now + seconds(1)) == []  # still the current offer
    assert await take(conn, now + WAIT + seconds(29)) == []
    [again] = await take(conn, now + WAIT + seconds(30))
    assert (again.document_uid, again.canonical_revision_id) == (uid, crv)
    due = now + WAIT + seconds(30) + WAIT
    assert await confirm(conn, due - WAIT, again.token) == [DISCARD]
    assert await take(conn, due + seconds(59)) == []  # the second failure in a row: 60 s
    assert [o.document_uid for o in await take(conn, due + seconds(60))] == [uid]


async def test_a_key_change_refuses_every_earlier_token_and_its_record_comes_back_after_the_wait(
    conn,
):
    """§7.4 Offers (#433): v1 does not rotate the signing key; a change of it, made in the
    database, fails each call that carries a token signed before it, and the record held by
    that offer is offered again once the offer runs out, as a failure in a row."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    key = "SELECT token_key FROM handoff_platform"
    before = await (await conn.execute(key)).fetchall()
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    assert await (await conn.execute(key)).fetchall() == before  # a declare run keeps it
    await conn.execute("UPDATE handoff_platform SET token_key = decode(md5(random()::text), 'hex')")
    with pytest.raises(Refused) as refused:
        await confirm(conn, now, offer.token)
    assert (refused.value.code, refused.value.reason) == (400, "INVALID_ARGUMENT")
    with pytest.raises(Refused):
        await report(conn, now, offer.token, "failed")
    assert await take(conn, now + WAIT + seconds(29)) == []
    [again] = await take(conn, now + WAIT + seconds(30))
    await acknowledged(conn, again, now + WAIT + seconds(30))


@pytest.mark.parametrize(
    "reason",
    [
        "REVISION_NOT_FOUND", "ARTIFACT_NOT_FOUND", "DOCUMENT_DELETED", "CONTENT_NOT_RETAINED",
        "CONTENT_MISSING", "STORAGE_UNAVAILABLE", "UNAVAILABLE", "UNREACHABLE",
    ],
)  # fmt: skip
async def test_a_failed_report_keeps_a_content_reads_own_reason(conn, reason):
    """§7.4 Reports (#433): a failed content read is reported `failed` with the read's own
    reason, and the platform takes it as it is for the record's row."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    error = ErrorBlock(domain="retrieval", reason=reason, message=reason, retryable=True)
    item = handoff.ReportItem(token=offer.token, outcome="failed", error=error)
    assert (await handoff.report(conn, RETRIEVAL, [item], now))[0] == [TAKEN]
    cursor = await conn.execute(
        "SELECT last_end, last_error->>'reason' FROM handoff_record WHERE document_uid = %s",
        (uid,),
    )
    assert await cursor.fetchall() == [("failed", reason)]


async def test_an_acknowledged_removal_leaves_the_record_not_possibly_held(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await delete(conn, uid)
    deleted = max(datetime.now(UTC), now + seconds(1))
    [removal] = await take(conn, deleted)
    await acknowledged(conn, removal, deleted)

    # No call of this slice shows it; Source Deletion's judgment (#414) reads it.
    cursor = await conn.execute(
        "SELECT possibly_held FROM handoff_record WHERE document_uid = %s", (uid,)
    )
    assert await cursor.fetchall() == [(False,)]


async def test_removal_waits_for_the_window_of_a_write_that_never_reports(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    assert await confirm(conn, now, offer.token) == [WRITE]

    await delete(conn, uid)
    assert await confirm(conn, now + seconds(1), offer.token) == [DISCARD]
    assert await take(conn, now + seconds(59)) == []
    [removal] = await take(conn, now + seconds(61))
    assert (removal.document_uid, removal.action) == (uid, "remove")


async def test_sc23_write_landing_after_the_deletion_is_followed_by_its_removal(conn):
    """#406 SC23 as scripted: a Document new to the projection is offered and confirmed, then
    deleted, then the confirmed write lands within its window and is reported; the removal is
    offered once the window is over, and acknowledged."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    assert await confirm(conn, now, offer.token) == [WRITE]
    await delete(conn, uid)
    assert await take(conn, now + seconds(4)) == []

    assert await report(conn, now + seconds(8), offer.token) == TAKEN  # a true, older state
    [removal] = await take(conn, now + seconds(8))  # its window ended with the write
    assert (removal.document_uid, removal.action, removal.kind) == (uid, "remove", "removal")
    await acknowledged(conn, removal, now + seconds(9))
    assert await take(conn, now + LATER) == []


async def test_unconfirmed_offer_ends_at_deletion_and_the_removal_is_offered_at_once(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await accept(conn, uid, await newer(conn, uid))
    [update] = await take(conn, datetime.now(UTC))  # the raise stamps the real time

    await delete(conn, uid)
    deleted = datetime.now(UTC)
    [removal] = await take(conn, deleted)
    assert (removal.document_uid, removal.action) == (uid, "remove")
    assert await confirm(conn, deleted, update.token) == [DISCARD]


async def test_holder_past_its_wait_gets_discard_after_the_removal_is_acknowledged(conn):
    """#406 C0-late-write as scripted: the Document is held; a worker takes its update and works
    past its wait, a second worker writes and acknowledges it, the Document is deleted, and the
    removal is offered and acknowledged; the first worker's late confirmation is discarded."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await accept(conn, uid, await newer(conn, uid))
    now = datetime.now(UTC)  # the raise stamps the real time
    [late] = await take(conn, now)

    t = now + WAIT + seconds(30)
    [second] = await take(conn, t)
    await acknowledged(conn, second, t)
    await delete(conn, uid)
    deleted = max(datetime.now(UTC), t + seconds(1))
    [removal] = await take(conn, deleted)
    assert (removal.document_uid, removal.action) == (uid, "remove")
    await acknowledged(conn, removal, deleted)

    assert await confirm(conn, deleted + seconds(1), late.token) == [DISCARD]
    assert await take(conn, deleted + LATER) == []


async def test_holder_not_yet_confirmed_at_deletion_gets_discard_and_record_is_not_held(conn):
    """#406 C0-late-write: a worker past its wait asks to write after the deletion. The
    Document is new to the projection, so nothing is held and no removal is owed."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [late] = await take(conn, now)
    [current] = await take(conn, now + WAIT + seconds(30))

    await delete(conn, uid)
    later = now + WAIT + seconds(40)
    assert await confirm(conn, later, late.token, current.token) == [DISCARD, DISCARD]
    assert await take(conn, later + LATER) == []


async def test_confirm_waits_for_a_deletion_holding_the_document(conn, dsn, monkeypatch):
    """The deletion is paused after it marked the Document deleted and before it raises the
    records, so only the Document lock orders the confirmation after it."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    real, applied, release = handoff.raise_document, asyncio.Event(), asyncio.Event()

    async def paused(*args, **kwargs):
        applied.set()
        await release.wait()
        await real(*args, **kwargs)

    monkeypatch.setattr(handoff, "raise_document", paused)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as d,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as c,
    ):
        deleting = asyncio.create_task(delete(d, uid))
        await asyncio.wait_for(applied.wait(), 10)
        confirming = asyncio.create_task(confirm(c, now, offer.token))
        for _ in range(100):  # until the confirmation waits on a lock, or has answered
            cursor = await conn.execute(
                "SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s",
                (c.info.backend_pid,),
            )
            if confirming.done() or (await cursor.fetchone()) == ("Lock",):
                break
            await asyncio.sleep(0.05)
        release.set()
        await deleting
        answers = await confirming

    assert answers == [DISCARD]
    assert await take(conn, now + LATER) == []  # not held: no removal owed


async def test_failed_doubles_the_interval_to_the_cap(conn):
    """B6: 30 s doubling to 1 hour, or to 5 minutes for a removal; other Documents are offered
    meanwhile. Past the seventh failed report of a write, silence takes it to the cap; the
    eighth and ninth deliveries are taken under a registered value of 10, as the eighth would
    otherwise stop the record (#479, #507)."""
    ten = RETRIEVAL.model_copy(update={"max_failed_reports": 10})
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    t = datetime.now(UTC)
    for interval in (30, 60, 120, 240, 480, 960, 1920):
        [offer] = await take(conn, t)
        assert await report(conn, t, offer.token, "failed") == TAKEN
        assert await take(conn, t + seconds(interval - 1)) == []
        t += seconds(interval)
    for _ in range(2):  # the eighth and ninth failures in a row: silent offers
        [offer] = await handoff.take(conn, ten, 10, t)
        assert offer.document_uid == uid
        t += WAIT
        assert await take(conn, t + seconds(3600 - 1)) == []
        t += seconds(3600)

    other, srv = await document(conn)
    await accept(conn, other, srv)
    [offer] = await take(conn, t - seconds(1))
    assert offer.document_uid == other
    await acknowledged(conn, offer, t - seconds(1))

    [offer] = await take(conn, t)
    await acknowledged(conn, offer, t)
    await delete(conn, uid)
    for interval in (30, 60, 120, 240, 300, 300):
        [offer] = await take(conn, t)
        assert (offer.document_uid, offer.action) == (uid, "remove")
        assert await report(conn, t, offer.token, "failed") == TAKEN
        assert await take(conn, t + seconds(interval - 1)) == []
        t += seconds(interval)


async def test_take_offers_removals_before_updates(conn):
    """C5: removals first, then day-to-day changes, each owed longest first."""
    held, srv = await document(conn)
    await accept(conn, held, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    older, srv = await document(conn)
    await accept(conn, older, srv)
    newer_, srv = await document(conn)
    await accept(conn, newer_, srv)
    await delete(conn, held)

    offers = await take(conn, datetime.now(UTC))
    assert [(o.document_uid, o.kind) for o in offers] == [
        (held, "removal"),
        (older, "update"),
        (newer_, "update"),
    ]


async def removals_owed(conn, n: int = 1) -> list[str]:
    """`n` Documents `retrieval` wrote and acknowledged, then deleted in order: their removals are
    owed, the first longest."""
    uids = []
    for _ in range(n):
        uid, srv = await document(conn)
        await accept(conn, uid, srv)
        uids.append(uid)
    now = datetime.now(UTC)
    for offer in await take(conn, now):
        await acknowledged(conn, offer, now)
    for uid in uids:
        await delete(conn, uid)
    return uids


async def test_a_removals_only_take_offers_the_removals_in_order_and_leaves_the_writes(conn):
    """#476: only the removals, owed longest first, at most `limit`; the writes owed are not
    offered, so the next take offers them at once."""
    first, second = await removals_owed(conn, 2)
    older, srv = await document(conn)
    await accept(conn, older, srv)
    newer_, srv = await document(conn)
    await accept(conn, newer_, srv)
    now = datetime.now(UTC)

    one = await take(conn, now, limit=1, removals_only=True)
    rest = await take(conn, now, removals_only=True)
    none = await take(conn, now, removals_only=True)
    writes = await take(conn, now)

    assert [(o.document_uid, o.kind, o.action) for o in one + rest] == [
        (first, "removal", "remove"),
        (second, "removal", "remove"),
    ]
    assert none == []
    assert [(o.document_uid, o.kind) for o in writes] == [(older, "update"), (newer_, "update")]


async def test_a_removals_only_take_after_a_reset_offers_the_removal_not_the_bulk_write(conn):
    """#476: a record not yet rewritten since a Reset is a removal by its target, not by the kind
    it was last offered as."""
    [gone] = await removals_owed(conn)
    kept, srv = await document(conn)
    await accept(conn, kept, srv)
    now = datetime.now(UTC)
    [removal, write] = await take(conn, now)
    await acknowledged(conn, removal, now)
    await acknowledged(conn, write, now)
    await handoff_declare.reset(conn, "retrieval", 1, now + LATER)

    removals = await take(conn, now + LATER, removals_only=True)
    writes = await take(conn, now + LATER)

    assert [(o.document_uid, o.kind) for o in removals] == [(gone, "removal")]
    assert [(o.document_uid, o.kind) for o in writes] == [(kept, "bulk")]


async def test_a_removals_only_take_and_a_take_at_once_never_hand_out_one_record_twice(conn, dsn):
    """E3 across the two ways: the removals-only take holds its records' locks while the other
    pulls past them (held after the record locks by a lock on canonical_revision, as above)."""
    gone = await removals_owed(conn, 6)
    for _ in range(4):
        await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as locker,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as a,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as b,
    ):
        async with locker.transaction():
            await locker.execute("LOCK TABLE canonical_revision IN ACCESS EXCLUSIVE MODE")
            pulling_a = asyncio.create_task(handoff.take(a, RETRIEVAL, 3, now, removals_only=True))
            await waiting(conn, a.info.backend_pid, "relation")
            pulling_b = asyncio.create_task(handoff.take(b, RETRIEVAL, 20, now))
            await waiting(conn, b.info.backend_pid, "relation")
        first, second = await pulling_a, await pulling_b

    assert [o.document_uid for o in first] == gone[:3]
    assert [o.kind for o in second] == ["removal"] * 3 + ["update"] * 4
    assert {o.document_uid for o in first}.isdisjoint(o.document_uid for o in second)


async def test_a_platform_refresh_is_offered_as_bulk(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv, initiator="platform")
    [offer] = await take(conn, datetime.now(UTC))
    assert offer.kind == "bulk"


async def test_working_extends_the_wait_and_is_ignored_in_a_write_window(conn):
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    item = handoff.WorkingItem(token=offer.token, stage="embed")

    assert await handoff.working(conn, RETRIEVAL, [item], now + WAIT - seconds(1)) == [TAKEN]
    assert await take(conn, now + WAIT + seconds(31)) == []  # its wait runs from the extension
    assert await confirm(conn, now + WAIT, offer.token) == [WRITE]
    assert await handoff.working(conn, RETRIEVAL, [item], now + WAIT + seconds(1)) == [IGNORED]
    assert await take(conn, now + WAIT + seconds(61)) == []  # silent past its window: 30 s more
    [again] = await take(conn, now + WAIT + seconds(90))
    assert await handoff.working(conn, RETRIEVAL, [item], now + WAIT + seconds(90)) == [IGNORED]
    assert again.token != offer.token


async def test_an_older_done_taken_while_a_newer_offer_is_open_does_not_offer_the_record_again(
    conn,
):
    """The acknowledgement of an older seq leaves the open offer of the newer one."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [first] = await take(conn, now)
    assert await confirm(conn, now, first.token) == [WRITE]
    await accept(conn, uid, await newer(conn, uid))
    [second] = await take(conn, now + seconds(61))

    assert await report(conn, now + seconds(62), first.token) == TAKEN
    assert await take(conn, now + seconds(63)) == []
    assert await confirm(conn, now + seconds(63), second.token) == [WRITE]


def expired() -> float:
    labels = {"projection": "retrieval"}
    return REGISTRY.get_sample_value("kp_handoff_offers_expired_total", labels) or 0.0


async def test_a_settling_done_from_an_earlier_holder_ends_the_current_offer(conn):
    """The first holder's write lands and is reported while a second holder of the same seq
    writes; the record is settled and its offer does not later expire as a failure."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    [first] = await take(conn, now)
    assert await confirm(conn, now, first.token) == [WRITE]
    t = now + seconds(61 + 30)  # its window ended silently: offered again after 30 s
    [second] = await take(conn, t)
    assert await confirm(conn, t, second.token) == [WRITE]

    assert await report(conn, t + seconds(1), first.token) == TAKEN
    before = expired()
    assert await confirm(conn, t + LATER, second.token) == [DONE]
    assert expired() == before
    assert await report(conn, t + LATER, second.token) == IGNORED
    assert await take(conn, t + LATER) == []


async def test_a_record_of_an_earlier_generation_counts_as_reset(conn):
    """After a Reset, earlier tokens are discarded and their reports ignored, a write let through
    before keeps its window, a settled record is owed again as bulk and one owed for a day-to-day
    change stays update."""
    settled, srv = await document(conn)
    await accept(conn, settled, srv)
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    for offer in await take(conn, now):
        await acknowledged(conn, offer, now)
    await accept(conn, uid, await newer(conn, uid))
    now = datetime.now(UTC)  # the raise stamps the real time
    [update] = await take(conn, now + seconds(1))
    assert await confirm(conn, now + seconds(1), update.token) == [WRITE]

    await handoff_declare.reset(conn, "retrieval", 1, now + seconds(2))
    summary = await handoff_declare.summary(conn, RETRIEVAL, now + seconds(2))  # not rewritten yet
    assert summary.owed == handoff_declare.Owed(update=1, bulk=1)
    assert await confirm(conn, now + seconds(3), update.token) == [DISCARD]
    assert await report(conn, now + seconds(3), update.token) == IGNORED
    [bulk] = await take(conn, now + seconds(60))  # not uid: the earlier write's window
    assert (bulk.document_uid, bulk.kind, bulk.action) == (settled, "bulk", "write")
    assert await confirm(conn, now + seconds(60), bulk.token) == [WRITE]  # not done
    [again] = await take(conn, now + seconds(62))
    assert (again.document_uid, again.kind) == (uid, "update")
    await acknowledged(conn, again, now + seconds(62))
    assert await report(conn, now + seconds(62), bulk.token) == TAKEN
    assert await take(conn, now + LATER) == []


async def test_an_offer_silent_past_its_due_time_before_a_reset_is_counted_expired(conn):
    """The call that stores a Reset's rewrite counts the offer that had ended in silence before
    the Reset, as it counts any expiry it observes."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await handoff_declare.reset(conn, "retrieval", 1, now + LATER)
    before = expired()

    [again] = await take(conn, now + LATER + seconds(1))

    assert again.token != offer.token
    assert expired() == before + 1


@pytest.mark.parametrize(
    ("ends", "stalled", "entries"),
    [
        ([10], None, True),  # A: the Reset came before the offer's due time (T + 1800)
        ([10, 3600], None, True),  # C: Reset 1 ended it before its due time; Reset 2 finds none
        ([3600, 7200], 1800, True),  # C3: silent past its due time before Reset 1, then Reset 2
        ([-10, 3600], None, True),  # a restore ends a generation as a Reset does
        ([10], None, False),  # A, its generation ended before 0003: judged at that Reset
        ([10, 3600], 1800, False),  # C, its generation ended before 0003: judged at the last Reset
    ],
)
async def test_an_offer_ended_by_a_reset_is_judged_at_the_reset_that_ended_it(
    conn, ends: list[int], stalled: int | None, entries: bool
):
    """G1 with several Resets: an offer is silent only if its due time passed before the Reset or
    restore (a negative time) that first followed its generation, or, for a generation with no
    entry (ended before 0003), before the last; read before any call and as a take stores it."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    # The profile walk done first, so the restore's run rewrites no record itself.
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    await take(conn, now)
    resets = restores = 0
    for after in ends:
        if after < 0:
            restores += 1
            declared = handoff_declare.Declarations(restore=restores)
            assert (await handoff_declare.run(conn, declared, now + seconds(-after))).ok
        else:
            resets += 1
            await handoff_declare.reset(conn, "retrieval", resets, now + seconds(after))
    if not entries:
        await conn.execute("UPDATE handoff_projection SET ended_generations = '{}'")
    at = now + seconds(abs(ends[-1]) + 3600)  # past the offer's due time in every case
    want = None if stalled is None else now + seconds(stalled)
    before = expired()

    [[read]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], at)
    await take(conn, at)
    [[stored]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], at)

    assert (read.state, read.stalled_at) == ("waiting", want)
    assert (stored.state, stored.stalled_at) == ("waiting", want)
    assert expired() == before + (stalled is not None)


# ---- max_failed_reports (#479) -----------------------------------------------------------------

STOP_AT = 8  # max_failed_reports when the registration leaves it out


async def failed_rounds(
    conn, now: datetime, n: int, pipeline=RETRIEVAL
) -> tuple[datetime, handoff.Offer]:
    """`n` rounds of the owner taking the one owed write and reporting it failed, each past the
    last round's retry interval, with `pipeline` registered: the time after the last round and its
    offer."""
    for _ in range(n):
        now += LATER
        [offer] = await handoff.take(conn, pipeline, 10, now)
        assert await report(conn, now, offer.token, "failed", pipeline) == TAKEN
    return now, offer


async def test_a_write_reported_failed_max_times_is_offered_no_more_until_a_new_revision(conn):
    """§7.4 Reports: the eighth failed report of one target stops the record. A take offers it
    no more, a removals-only one neither, the summary counts it `stopped` and not owed; a new
    revision restarts the count."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now, _ = await failed_rounds(conn, datetime.now(UTC), STOP_AT - 1)
    [offer] = await take(conn, now + LATER)  # seven: offered again
    assert await report(conn, now + LATER, offer.token, "failed") == TAKEN

    assert await take(conn, now + 10 * LATER) == []
    assert await take(conn, now + 10 * LATER, removals_only=True) == []
    summary = await handoff_declare.summary(conn, RETRIEVAL, now + 10 * LATER)
    assert (summary.owed, summary.stopped) == (handoff_declare.Owed(), 1)

    await accept(conn, uid, await newer(conn, uid))
    later, _ = await failed_rounds(conn, now + 10 * LATER, STOP_AT - 1)
    [offer] = await take(conn, later + LATER)  # counted from 0 again
    summary = await handoff_declare.summary(conn, RETRIEVAL, later + LATER)
    assert summary.stopped == 0
    assert await report(conn, later + LATER, offer.token, "failed") == TAKEN
    assert await take(conn, later + 10 * LATER) == []  # and stopped again at the eighth


async def test_a_stopped_record_is_owed_again_in_the_summary_once_a_reset_is_declared(conn):
    """A Reset moves a stopped record off its anchor at once: before any walk or take rewrites
    the record under the new generation, the summary counts it owed and pending, not stopped."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    one = RETRIEVAL.model_copy(update={"max_failed_reports": 1})
    now, _ = await failed_rounds(conn, datetime.now(UTC), 1, one)
    before = await handoff_declare.summary(conn, RETRIEVAL, now)
    await handoff_declare.reset(conn, "retrieval", 1, now)

    after = await handoff_declare.summary(conn, RETRIEVAL, now)
    owed = sum(after.owed.model_dump().values())
    assert (before.stopped, sum(before.owed.model_dump().values())) == (1, 0)
    assert (after.stopped, owed, after.reset_pending) == (0, 1, 1)


async def silent_rounds(conn, now: datetime, n: int) -> datetime:
    """`n` deliveries of the one owed write, each taken past the last one's retry interval and
    left silent: the time of the last one's take."""
    for _ in range(n):
        now += LATER
        assert len(await take(conn, now)) == 1
    return now


SILENT = {
    "domain": "admission.knowledge-platform", "reason": "PROGRESS_STALLED", "retryable": False,
    "metadata": {"cause": "platform"},
}  # fmt: skip


def stops() -> float:
    labels = {"projection": "retrieval"}
    return REGISTRY.get_sample_value("kp_handoff_stops_total", labels) or 0.0


async def test_an_unstored_stopping_expiry_agrees_in_the_summary_the_gauges_and_the_row(conn):
    """#507: the eighth delivery's due time passes and no call touches the record. The summary,
    the gauges' measure and the Source's row read it stopped at that due time, with the platform's
    error; the next take offers nothing and stores the stop, counted once, at the same time."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    eighth = await silent_rounds(conn, datetime.now(UTC), STOP_AT)
    due, now = eighth + WAIT, eighth + WAIT + LATER

    summary = await handoff_declare.summary(conn, RETRIEVAL, now)
    [[row]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now)
    measured = await handoff_declare._measure(conn, "retrieval", now)
    counted = stops()
    offers = await take(conn, now)
    stored, again = stops() - counted, await take(conn, now + LATER)
    [[after]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now + LATER)

    assert (summary.stopped, summary.owed) == (1, handoff_declare.Owed())
    assert (measured["stopped"], measured["records_failing"]) == (1, 0)
    assert (row.state, row.stopped, row.error, row.reported_at) == ("failed", True, SILENT, due)
    assert (offers, again, stops() - counted) == ([], [], stored)
    assert stored == 1
    assert (after.state, after.stopped, after.error, after.reported_at) == (
        "failed",
        True,
        SILENT,
        due,
    )


@pytest.mark.parametrize("removals_only", [False, True])
async def test_a_take_offers_no_record_it_locked_to_store_a_stop(conn, monkeypatch, removals_only):
    """A Reset that commits between the take's two reads of the projection rewrites the record
    whose stop the take locked to store: owed again, but this take does not offer it, so a take
    stays within `limit` and a removals-only take offers no write (#507)."""
    one = RETRIEVAL.model_copy(update={"max_failed_reports": 1})
    stopping, srv = await document(conn)
    await accept(conn, stopping, srv)
    now = datetime.now(UTC) + LATER
    assert len(await handoff.take(conn, one, 10, now)) == 1
    await accept(conn, *await document(conn))  # owed, offered at the next full take
    now += WAIT + LATER
    real, reads = handoff.projection_row, []

    async def reset_between(c, projection, at):
        reads.append(at)
        if len(reads) == 2:  # the take's second read: a Reset has just committed
            await handoff_declare.reset(c, projection, 1, at)
        return await real(c, projection, at)

    monkeypatch.setattr(handoff, "projection_row", reset_between)
    offers = await handoff.take(conn, one, 1, now, removals_only=removals_only)

    assert [o.document_uid for o in offers if o.document_uid == stopping] == []
    assert len(offers) == (0 if removals_only else 1)


async def test_a_confirm_does_not_move_a_mark_left_on_an_ended_offer(conn):
    """An image before #507 ends the marked offer without clearing the mark, the record is raised,
    and that image offers it at the new `seq` without counting. This image's `confirm` of that
    offer must not carry the stale mark: the summary, the row and the take agree it is not
    stopped (#507)."""
    one = RETRIEVAL.model_copy(update={"max_failed_reports": 1})
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC) + LATER
    assert len(await handoff.take(conn, one, 10, now)) == 1  # offer 1, marked
    cursor = await conn.execute(
        "UPDATE handoff_record SET offer_state = NULL WHERE document_uid = %s"
        " RETURNING failed_seq, failed_reports, stopping_offer",
        (uid,),
    )
    stale = await cursor.fetchone()  # the earlier image's expiry: the mark stays
    srv = await newer(conn, uid)
    await accept(conn, uid, srv)  # raised: a new seq
    now += LATER
    [offer] = await handoff.take(conn, one, 10, now)
    await conn.execute(  # as the earlier image's take: the count and the mark left as they were
        "UPDATE handoff_record SET failed_seq = %s, failed_reports = %s, stopping_offer = %s"
        " WHERE document_uid = %s",
        (*stale, uid),
    )
    assert [a.answer for a in await handoff.confirm(conn, one, [offer.token], now)] == ["write"]
    now += WINDOW + LATER

    summary = await handoff_declare.summary(conn, one, now)
    [[row]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now)
    offers = await handoff.take(conn, one, 10, now)

    assert (summary.stopped, row.stopped) == (0, False)
    assert [o.document_uid for o in offers] == [uid]


async def test_a_silent_stop_after_an_earlier_revisions_failure_shows_the_platforms_error(conn):
    """The row of a stop by silence shows the platform's error, not a `failed` report of an
    earlier target that the record kept (#507)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now, _ = await failed_rounds(conn, datetime.now(UTC), 1)
    srv = await newer(conn, uid)
    await accept(conn, uid, srv)
    now = await silent_rounds(conn, now, STOP_AT) + LATER

    [[row]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now)
    assert (row.state, row.stopped, row.error) == ("failed", True, SILENT)


async def test_a_removal_reported_failed_is_never_stopped(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await acknowledged(conn, (await take(conn, now))[0], now)
    await delete(conn, uid)
    now, _ = await failed_rounds(conn, now, 2 * STOP_AT)
    [offer] = await take(conn, now + LATER)
    assert offer.action == "remove"


async def test_a_reset_restarts_a_stopped_record(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now, _ = await failed_rounds(conn, datetime.now(UTC), STOP_AT)
    await handoff_declare.reset(conn, "retrieval", 1, now + LATER)
    later, _ = await failed_rounds(conn, now + LATER, STOP_AT - 1)
    assert len(await take(conn, later + LATER)) == 1


async def test_a_stopped_row_stays_failed_whatever_a_late_token_does_until_its_done(conn):
    """The late token of an earlier offer of the same `seq` still gets `write` (§7.4
    Confirmations). Its silent window leaves the row `failed` with the stop's error and time,
    not `waiting`; its `failed`, taken, changes neither (#507); its `done` makes the row
    `served`."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC) + LATER
    [late] = await take(conn, now)  # its offer ends in silence: the first delivery
    now, _ = await failed_rounds(conn, now, STOP_AT - 1)
    [[stopped]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now)
    stopped_at = stopped.reported_at

    assert await confirm(conn, now, late.token) == [WRITE]
    [[silent]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now + LATER)
    assert await confirm(conn, now + LATER, late.token) == [WRITE]  # a new window
    other = ERROR.model_copy(update={"reason": "LATE"})
    item = handoff.ReportItem(token=late.token, outcome="failed", error=other)
    assert (await handoff.report(conn, RETRIEVAL, [item], now + LATER))[0] == [TAKEN]
    [[failed]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now + LATER)
    assert await report(conn, now + LATER, late.token) == TAKEN
    [[served]] = await handoff.rows(conn, [(uid, srv, ["retrieval"])], now + LATER)
    summary = await handoff_declare.summary(conn, RETRIEVAL, now + LATER)

    assert (stopped.state, stopped.stopped, stopped.error) == ("failed", True, ERROR.model_dump())
    assert stopped_at is not None and abs(stopped_at - datetime.now(UTC)) < timedelta(minutes=1)
    assert (silent.state, silent.stopped, silent.reported_at) == ("failed", True, stopped_at)
    assert (failed.error, failed.reported_at) == (ERROR.model_dump(), stopped_at)
    assert (served.state, served.stopped, summary.stopped) == ("served", False, 0)


async def test_the_registered_max_failed_reports_stops_at_its_value_and_a_change_spares_a_stop(
    conn,
):
    """`max_failed_reports` (§7.4 Identity and registration): the summary shows the value in
    force, 8 when the registration leaves it out. A take compares the count of deliveries with
    the value registered when it is made (#507): a lower value stops a record at the end of its
    next delivery, a higher one after the take spares no delivery it marked, and none restarts a
    record already stopped."""
    two = RETRIEVAL.model_copy(update={"max_failed_reports": 2})
    fifty = RETRIEVAL.model_copy(update={"max_failed_reports": 50})
    first, srv = await document(conn)
    await accept(conn, first, srv)
    now, _ = await failed_rounds(conn, datetime.now(UTC), 2, two)
    assert await take(conn, now + 10 * LATER) == []  # stopped at 2
    second, srv = await document(conn)
    await accept(conn, second, srv)
    now, _ = await failed_rounds(conn, now + 10 * LATER, 3)  # three under 8: offered still
    now, _ = await failed_rounds(conn, now, 1, two)  # the fourth, under 2: stopped
    third, srv = await document(conn)
    await accept(conn, third, srv)
    now += LATER
    [offer] = await handoff.take(conn, two, 10, now)
    assert await report(conn, now, offer.token, "failed", fifty) == TAKEN  # one under 2
    [offer] = await handoff.take(conn, two, 10, now + LATER)  # the second: marked
    assert await report(conn, now + LATER, offer.token, "failed", fifty) == TAKEN  # 50 now
    now += LATER

    summaries = [await handoff_declare.summary(conn, p, now) for p in (RETRIEVAL, two, fifty)]

    assert await take(conn, now + 10 * LATER) == []  # none, whatever is registered now
    assert [s.registration.max_failed_reports for s in summaries] == [8, 2, 50]
    assert summaries[0].stopped == 3


async def test_two_projections_each_stop_at_their_own_registered_value(conn):
    """rag registers 1, retrieval leaves it out (8): one failed report stops rag's record only."""
    uid, srv = await document(conn, "retrieval", "rag")
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    for pipeline in (RETRIEVAL, RAG):
        [offer] = await handoff.take(conn, pipeline, 10, now)
        await report(conn, now, offer.token, "failed", pipeline)
    later = now + LATER

    assert len(await handoff.take(conn, RETRIEVAL, 10, later)) == 1
    assert await handoff.take(conn, RAG, 10, later) == []
