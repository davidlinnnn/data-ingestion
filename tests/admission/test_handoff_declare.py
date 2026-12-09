"""The handoff declarations on PostgreSQL (#412, admission spec §7.4 Declarations): Reset and
Redo of a projection, the summary, and the CronJob `kp-admission declare` with its walks, the
platform restore and retirement. Each test passes its own `now`, starting at the real time, as
tests/admission/test_handoff.py does."""

import asyncio
import uuid
from datetime import UTC, datetime

import psycopg
import pytest
from prometheus_client import REGISTRY

from kp_admission import gauges, handoff, handoff_declare, knowledge_profile
from kp_admission.errors import Refused
from kp_admission.handoff_declare import STALE, Applied, Declared, Owed, Ran
from tests.admission.support import WIKI, newer
from tests.admission.test_handoff import (
    DISCARD,
    DONE,
    IGNORED,
    LATER,
    RETRIEVAL,
    TAKEN,
    WINDOW,
    WRITE,
    accept,
    acknowledged,
    confirm,
    delete,
    document,
    report,
    seconds,
    take,
    waiting,
)

pytestmark = pytest.mark.docker


async def reset(conn, number: int, now: datetime) -> Applied:
    return await handoff_declare.reset(conn, "retrieval", number, now)


async def summary(conn, now: datetime) -> handoff_declare.Summary:
    return await handoff_declare.summary(conn, RETRIEVAL, now)


async def test_reset_makes_a_settled_record_confirm_write_until_acknowledged_again(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    assert await confirm(conn, now, offer.token) == [DONE]

    assert await reset(conn, 1, now) == Applied(applied=True, records=1)
    [again] = await take(conn, now + seconds(1))
    assert (again.document_uid, again.kind, again.action) == (uid, "bulk", "write")
    assert await confirm(conn, now + seconds(1), again.token) == [WRITE]  # not done
    assert await report(conn, now + seconds(1), again.token) == TAKEN
    assert await confirm(conn, now + seconds(2), again.token) == [DONE]
    assert await take(conn, now + LATER) == []


async def test_reset_voids_old_tokens_reoffers_every_record_and_keeps_an_open_window(conn):
    """#406 RESTORE-in-window and B3-projection-restore: every old token is discarded and its
    reports ignored; every record, a removed Document's included, is offered again; a write let
    through before the Reset runs out its window first; reset_pending falls to 0 with the new
    acknowledgements."""
    removed, srv = await document(conn)
    await accept(conn, removed, srv)
    settled, srv = await document(conn)
    await accept(conn, settled, srv)
    writing, srv = await document(conn)
    await accept(conn, writing, srv)
    now = datetime.now(UTC)
    offers = {o.document_uid: o for o in await take(conn, now)}
    for uid in (removed, settled):
        await acknowledged(conn, offers[uid], now)
    await delete(conn, removed)
    now = max(datetime.now(UTC), now + seconds(1))
    [removal] = await take(conn, now)
    await acknowledged(conn, removal, now)
    assert await confirm(conn, now, offers[writing].token) == [WRITE]  # its window is open

    assert await reset(conn, 1, now) == Applied(applied=True, records=3)
    assert (await summary(conn, now)).reset_pending == 3
    old = [offers[settled].token, offers[writing].token, removal.token]
    assert await confirm(conn, now + seconds(1), *old) == [DISCARD] * 3
    assert [await report(conn, now + seconds(1), t) for t in old] == [IGNORED] * 3

    again = {o.document_uid: o for o in await take(conn, now + seconds(1))}
    assert {u: (o.kind, o.action) for u, o in again.items()} == {
        removed: ("removal", "remove"),
        settled: ("bulk", "write"),
    }
    [late] = await take(conn, now + WINDOW + seconds(1))
    assert (late.document_uid, late.kind) == (writing, "update")  # it was owed as update
    for offer in [*again.values(), late]:
        await acknowledged(conn, offer, now + WINDOW + seconds(1))
    assert (await summary(conn, now + WINDOW + seconds(1))).reset_pending == 0
    assert await take(conn, now + LATER) == []


async def test_a_record_created_after_a_reset_is_not_pending(conn):
    """reset_pending counts only the records that existed at the Reset."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    await reset(conn, 1, now)
    await accept(conn, *await document(conn))
    assert (await summary(conn, now)).reset_pending == 1


async def test_declared_numbers_apply_once_and_a_lower_one_is_stale(conn):
    now = datetime.now(UTC)
    await accept(conn, *await document(conn))
    assert await reset(conn, 2, now) == Applied(applied=True, records=1)
    assert await reset(conn, 2, now) == Applied(applied=False, records=0)
    with pytest.raises(Refused) as stale:
        await reset(conn, 1, now)
    assert (stale.value.code, stale.value.reason) == (409, "DECLARATION_STALE")
    assert await handoff_declare.redo(conn, "retrieval", 1, now) == Applied(applied=True, records=1)
    assert await handoff_declare.redo(conn, "retrieval", 1, now) == Applied(
        applied=False, records=0
    )
    with pytest.raises(Refused):
        await handoff_declare.redo(conn, "retrieval", 0, now)
    declared = (await summary(conn, now)).declarations
    assert (declared.reset, declared.redo) == (2, 1)


async def test_a_call_waiting_on_a_record_reads_the_generation_after_its_lock(conn, dsn):
    """A confirmation with a token of the first generation waits on the record's lock; meanwhile
    a Reset commits and another call rewrites the record under the new generation. The waiting
    call reads the generation only once it holds the lock, so it answers discard."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    item = handoff.WorkingItem(token=offer.token)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as holder,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as asking,
    ):
        async with holder.transaction():
            await holder.execute(
                "SELECT 1 FROM handoff_record WHERE document_uid = %s FOR UPDATE", (uid,)
            )
            confirming = asyncio.create_task(confirm(asking, now, offer.token))
            await waiting(conn, asking.info.backend_pid, "transactionid")
            await reset(conn, 1, now)
            # The holder's own call rewrites the record under the new generation.
            assert await handoff.working(holder, RETRIEVAL, [item], now) == [IGNORED]
        assert await confirming == [DISCARD]


async def test_redo_reoffers_revision_targets_as_redo_after_updates_and_counts_first(conn):
    """#406 C6-redo: redo_count answers before the declaration; only records whose target is a
    revision are offered again, as `redo`, behind removals and day-to-day updates."""
    removed, srv = await document(conn)
    await accept(conn, removed, srv)
    held, srv = await document(conn)
    await accept(conn, held, srv)
    gone, srv = await document(conn)
    await accept(conn, gone, srv)
    now = datetime.now(UTC)
    for offer in await take(conn, now):
        await acknowledged(conn, offer, now)
    await delete(conn, removed)
    now = max(datetime.now(UTC), now + seconds(1))
    [removal] = await take(conn, now)
    await acknowledged(conn, removal, now)
    assert (await summary(conn, now)).redo_count == 2

    assert await handoff_declare.redo(conn, "retrieval", 1, now) == Applied(applied=True, records=2)
    assert (await summary(conn, now)).raising == 2
    await delete(conn, gone)  # a removal owed alongside
    updated, srv = await document(conn)
    await accept(conn, updated, srv)
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    assert (await summary(conn, now)).raising == 0

    now = max(datetime.now(UTC), now + seconds(1))
    offers = await take(conn, now)
    assert [(o.document_uid, o.kind) for o in offers] == [
        (gone, "removal"),
        (updated, "update"),
        (held, "redo"),
    ]


async def test_a_reset_during_a_redo_leaves_the_owed_redo_a_redo(conn):
    """A record raised by a Redo and not yet acknowledged is still owed as `redo` after a Reset,
    in the summary before its rewrite and in the offer after: as `bulk` the owner could
    acknowledge the revision it holds without redoing it."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await handoff_declare.redo(conn, "retrieval", 1, now)
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    assert (await summary(conn, now)).owed == Owed(redo=1)

    await handoff_declare.reset(conn, "retrieval", 1, now)
    assert (await summary(conn, now)).owed == Owed(redo=1)
    [again] = await take(conn, max(datetime.now(UTC), now + seconds(1)))
    assert (again.document_uid, again.kind) == (uid, "redo")


async def test_a_redo_raises_once_a_record_an_acceptance_raised_after_the_declaration(conn):
    """A Document accepted after the Redo is offered once, as update, and the redo walk leaves
    it; one processing settles both."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await handoff_declare.redo(conn, "retrieval", 1, now)
    await accept(conn, uid, await newer(conn, uid))
    now = max(datetime.now(UTC), now + seconds(1))
    [update] = await take(conn, now)
    assert update.kind == "update"

    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    assert await confirm(conn, now, update.token) == [WRITE]  # the walk did not end its offer
    assert await report(conn, now, update.token) == TAKEN
    assert await take(conn, now + LATER) == []


async def run(conn, now: datetime, **declared) -> handoff_declare.Ran:
    return await handoff_declare.run(conn, handoff_declare.Declarations(**declared), now)


async def test_a_stopped_run_is_resumed_and_each_record_is_offered_once(conn, monkeypatch):
    """A Knowledge Profile adds wiki and retrieval declares a Redo; the first run stops in the
    profile walk's second Document, the second in the Redo walk's second, as killed pods would;
    the third finishes both walks."""
    uids = set()
    for _ in range(3):
        uid, srv = await document(conn)
        await accept(conn, uid, srv)
        uids.add(uid)
    now = datetime.now(UTC)
    for offer in await take(conn, now):
        await acknowledged(conn, offer, now)
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki"]
    )
    await handoff_declare.redo(conn, "retrieval", 1, now)
    assert (await summary(conn, now)).raising == 3
    assert (await handoff_declare.summary(conn, WIKI, now)).raising == 3

    def stopping(real, second):
        calls = []

        async def stop_at_the_second(*args, **kwargs):
            if second(*args, **kwargs):
                calls.append(args)
                if len(calls) == 2:
                    raise RuntimeError("killed")
            return await real(*args, **kwargs)

        return stop_at_the_second

    def wiki_only(*args, projections=None, **kwargs) -> bool:
        return projections == ["wiki"]

    with monkeypatch.context() as patched:
        patched.setattr(handoff, "raise_document", stopping(handoff.raise_document, wiki_only))
        with pytest.raises(RuntimeError):
            await run(conn, now)
    assert (await handoff_declare.summary(conn, WIKI, now)).raising == 2
    await gauges.observe(conn)
    last_run = {"job": "declare"}
    assert (
        REGISTRY.get_sample_value("kp_admission_job_last_run_timestamp_seconds", last_run) is None
    )
    walked = []
    real_raise = handoff.raise_document

    async def counting(*args, **kwargs):
        if wiki_only(*args, **kwargs):
            walked.append(args[1])
        return await real_raise(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(handoff, "raise_document", counting)
        patched.setattr(handoff, "redo_document", stopping(handoff.redo_document, lambda *a: True))
        with pytest.raises(RuntimeError):
            await run(conn, now)
    assert len(walked) == 2  # resumed after the first Document, not started over
    assert (await handoff_declare.summary(conn, WIKI, now)).raising == 0
    assert (await summary(conn, now)).raising == 2
    assert (await run(conn, now)).ok
    assert (await summary(conn, now)).raising == 0

    later = now + seconds(1)
    for pipeline, kind in ((WIKI, "bulk"), (RETRIEVAL, "redo")):
        offers = await handoff.take(conn, pipeline, 10, later)
        assert sorted((o.document_uid, o.kind) for o in offers) == sorted(
            (uid, kind) for uid in uids
        )
        for offer in offers:
            assert await handoff.confirm(conn, pipeline, [offer.token], later) == [WRITE]
            [result], _ = await handoff.report(
                conn, pipeline, [handoff.ReportItem(token=offer.token, outcome="done")], later
            )
            assert result == TAKEN
        assert await handoff.take(conn, pipeline, 10, later + LATER) == []


TABLES = ("handoff_platform", "handoff_projection", "handoff_record", "handoff_profile_walk")


async def backup(conn) -> None:
    for table in TABLES:
        await conn.execute(f"CREATE TABLE backup_{table} AS SELECT * FROM {table}")


async def rewind(conn) -> None:
    """The handoff tables as the backup holds them: a rewind of the platform's database, as far
    as the handoff reads it."""
    for table in TABLES:
        await conn.execute(f"DELETE FROM {table}")
        await conn.execute(f"INSERT INTO {table} SELECT * FROM backup_{table}")


async def generations(conn) -> set:
    cursor = await conn.execute("SELECT generation FROM handoff_projection")
    return {g for (g,) in await cursor.fetchall()}


async def test_a_restore_mints_new_generations_again_after_each_rewind(conn):
    """#406 EPOCH: the restore applied after a rewind, and again after a second rewind to the
    same backup, mints a generation no earlier one equals; tokens handed out before each rewind
    get discard, and nothing is offered for 300 s after each application."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    seen = await generations(conn)
    await backup(conn)
    [lost] = await take(conn, now)  # handed out after the backup point
    await rewind(conn)
    assert await handoff_declare.restore_pending(conn, 1)

    assert await run(conn, now, restore=1) == Ran(declared=[Declared("restore", 1, True, 1)])
    assert not await handoff_declare.restore_pending(conn, 1)
    assert await run(conn, now, restore=1) == Ran()  # applied once
    assert await take(conn, now + seconds(299)) == []  # a lost window may still be open
    await exported(conn, now + seconds(299), restore=1)
    assert gauge("kp_handoff_seconds_since_pull") == 0  # a pull, though nothing offered
    [after] = await take(conn, now + seconds(300))
    assert await confirm(conn, now + seconds(300), lost.token) == [DISCARD]  # per item, not 400
    assert await report(conn, now + seconds(300), lost.token) == IGNORED
    assert not (await generations(conn)) & seen
    seen |= await generations(conn)

    await rewind(conn)
    assert (await run(conn, now + seconds(400), restore=1)).declared != []
    assert not (await generations(conn)) & seen
    assert await confirm(conn, now + seconds(700), after.token, lost.token) == [DISCARD] * 2


async def test_a_restore_below_the_one_applied_applies_nothing_and_fails_the_run(conn):
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    assert (await run(conn, now, restore=2)).ok
    before = await generations(conn)
    assert await run(conn, now, restore=1) == Ran(
        False, [Declared("restore", 1, False, reason=STALE)]
    )
    assert await generations(conn) == before


async def test_retirement_waits_while_a_profile_names_it_then_removes_the_records(conn, caplog):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)  # held: its removal would be owed
    # t0's s1 is what a mistyped `set-profile --tenant` leaves: one source_id, two Sources.
    others = [("t1", "s0", ["retrieval"]), ("t1", "s2", ["wiki"]), ("t0", "s1", ["retrieval"])]
    for tenant, source, projections in others:
        await knowledge_profile.set_profile(
            conn, tenant_id=tenant, source_id=source, projections=projections
        )

    named = Declared("retire", 2, False, 0, "retrieval", "PROFILE_NAMES_PROJECTION")
    assert await run(conn, now, retire={"retrieval": 2}) == Ran(False, [named])
    # The log line names each Source to change, entry i of both lists one Source (#517).
    [line] = [
        r.correlation
        for r in caplog.records
        if getattr(r, "correlation", {}).get("reason") == "PROFILE_NAMES_PROJECTION"
    ]
    assert (line["tenant_ids"], line["source_ids"]) == (["t0", "t1", "t1"], ["s1", "s0", "s1"])
    for tenant, source in (("t0", "s1"), ("t1", "s0"), ("t1", "s1")):
        await knowledge_profile.set_profile(
            conn, tenant_id=tenant, source_id=source, projections=[]
        )
    applied = Declared("retire", 2, True, 1, "retrieval")
    assert await run(conn, now, retire={"retrieval": 2}) == Ran(True, [applied])
    assert await take(conn, now + LATER) == []  # no record, so no removal
    assert await run(conn, now, retire={"retrieval": 2}) == Ran()
    stale = Declared("retire", 1, False, 0, "retrieval", STALE)
    assert await run(conn, now, retire={"retrieval": 1}) == Ran(False, [stale])


async def test_a_knowledge_profile_that_drops_the_projection_is_walked_to_removals(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
    assert await take(conn, now + seconds(1)) == []  # recorded, not yet walked

    assert (await run(conn, now)).ok
    [removal] = await take(conn, now + seconds(1))
    assert (removal.document_uid, removal.action, removal.kind) == (uid, "remove", "removal")


async def test_raising_falls_to_zero_once_a_walk_finishes_and_stays_there(conn):
    """A Document accepted after a walk finished gets its records at acceptance: nothing is left
    for a walk to reach."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    assert (await summary(conn, now)).raising == 1  # no run has walked the Source yet
    assert (await run(conn, now)).ok
    assert (await summary(conn, now)).raising == 0
    await accept(conn, *await document(conn))
    assert (await summary(conn, now)).raising == 0
    assert (await run(conn, now)).ok
    assert (await summary(conn, now)).raising == 0


async def exported(conn, now: datetime, **declared) -> None:
    """A declare run's gauges, as the api's observe loop sets them."""
    assert (await run(conn, now, **declared)).ok
    await gauges.observe(conn)


def gauge(name: str, projection: str = "retrieval", **labels: str) -> float | None:
    return REGISTRY.get_sample_value(name, {"projection": projection, **labels})


async def retired(conn) -> tuple[str, datetime]:
    """retrieval retired while it held a Document: (its uid, the time after)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
    assert (await run(conn, now, retire={"retrieval": 1})).ok
    return uid, now


async def test_a_retired_projection_gets_no_records_walks_or_gauges_but_its_numbers(conn):
    uid, now = await retired(conn)
    srv = await newer(conn, uid)
    await accept(conn, uid, srv)  # wiki gets a record, retrieval none
    await handoff_declare.redo(conn, "retrieval", 1, now)
    await exported(conn, now)

    cursor = await conn.execute("SELECT DISTINCT projection FROM handoff_record")
    assert await cursor.fetchall() == [("wiki",)]  # a call shows no other projection's records
    cursor = await conn.execute("SELECT DISTINCT projection FROM handoff_profile_walk")
    assert await cursor.fetchall() == [("wiki",)]
    assert gauge("kp_handoff_owed", kind="update") is None
    assert gauge("kp_handoff_raising") is None
    assert gauge("kp_handoff_declaration_applied", kind="retire") == 1
    assert gauge("kp_handoff_owed", "wiki", kind="bulk") is not None


async def test_a_retired_projection_calls_and_gets_fixed_answers(conn):
    """Its records are gone: a take offers nothing, its old tokens are discarded and their
    "still working" and reports ignored; no call raises."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=[])
    assert (await run(conn, now, retire={"retrieval": 1})).ok

    item = handoff.WorkingItem(token=offer.token)
    assert await take(conn, now + LATER) == []
    assert await handoff.working(conn, RETRIEVAL, [item], now) == [IGNORED]
    assert await confirm(conn, now, offer.token) == [DISCARD]
    assert await report(conn, now, offer.token) == IGNORED


async def test_a_profile_naming_a_retired_projection_fails_each_run_and_gets_nothing(conn, caplog):
    uid, now = await retired(conn)
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["wiki", "retrieval"]
    )

    assert await run(conn, now) == Ran(ok=False)
    assert await run(conn, now) == Ran(ok=False)  # for as long as a profile names it
    assert (await summary(conn, now)).raising == 0  # a retired projection's counts nothing
    srv = await newer(conn, uid)
    await accept(conn, uid, srv)
    assert await take(conn, now + LATER) == []
    reasons = [r.correlation.get("reason") for r in caplog.records if hasattr(r, "correlation")]
    assert "PROJECTION_RETIRED" in reasons
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
    assert (await run(conn, now)).ok


async def test_a_retirement_of_an_unknown_projection_is_refused_and_creates_nothing(conn):
    now = datetime.now(UTC)
    unknown = Declared("retire", 1, False, 0, "nobody", "PROJECTION_UNKNOWN")
    assert await run(conn, now, retire={"nobody": 1}) == Ran(False, [unknown])
    cursor = await conn.execute("SELECT 1 FROM handoff_projection WHERE projection = 'nobody'")
    assert await cursor.fetchall() == []


async def test_a_run_with_no_walk_time_walks_nothing_and_the_next_resumes(conn):
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki"]
    )
    declared = handoff_declare.Declarations()

    assert (await handoff_declare.run(conn, declared, now, budget_s=0)).ok
    assert (await handoff_declare.summary(conn, WIKI, now)).raising == 1
    assert (await handoff_declare.run(conn, declared, now)).ok
    assert (await handoff_declare.summary(conn, WIKI, now)).raising == 0


async def test_a_walk_starts_again_when_the_profile_changes_after_a_run(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    for offer in await take(conn, now):
        await acknowledged(conn, offer, now)
    assert (await run(conn, now)).ok  # walks retrieval for the first profile

    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=[])
    assert (await run(conn, now)).ok
    [removal] = await take(conn, now + seconds(1))
    assert (removal.document_uid, removal.kind) == (uid, "removal")
    await acknowledged(conn, removal, now + seconds(1))
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    assert (await run(conn, now)).ok
    [write] = await take(conn, now + seconds(2))
    assert (write.document_uid, write.action, write.kind) == (uid, "write", "bulk")


async def test_a_profile_change_gives_a_new_mark_and_starts_the_walk_again(conn):
    """profile_seq is an opaque mark compared for equality: each change of the Knowledge Profile
    gives a new one, a return to an earlier profile included, and the walk applying the old mark
    starts over; an unchanged profile keeps its mark and its finished walk."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    assert (await run(conn, now)).ok

    first = await mark(conn)
    same = await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    kept = await walk(conn)
    wider = await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki"]
    )
    behind = await handoff_declare.summary(conn, RETRIEVAL, now)
    assert (await run(conn, now)).ok
    walked = await walk(conn)
    back = await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )

    assert same == first and kept == (first, True)
    assert len({first, wider, back}) == 3
    # A UUID with its hyphens, never equal to a 32-hex mark already stored.
    assert [str(uuid.UUID(m)) for m in (wider, back)] == [wider, back]
    assert behind.raising == 1  # the walk of retrieval is behind the new mark
    assert walked == (wider, True)
    assert await mark(conn) == back


async def mark(conn) -> str:
    cursor = await conn.execute("SELECT profile_seq FROM source WHERE source_id = 's1'")
    [(found,)] = await cursor.fetchall()
    return found


async def walk(conn) -> tuple[str, bool]:
    """retrieval's profile walk of s1: (the mark it applies, finished)."""
    cursor = await conn.execute(
        "SELECT applying, finished FROM handoff_profile_walk"
        " WHERE projection = 'retrieval' AND source_id = 's1'"
    )
    [found] = await cursor.fetchall()
    return tuple(found)


async def queued(conn, *pids: int) -> None:
    """Until the backends wait on one row: the first on its holder's transaction, the rest on
    the row's tuple lock (pg_stat_activity)."""
    for _ in range(200):
        cursor = await conn.execute(
            "SELECT wait_event FROM pg_stat_activity WHERE pid = ANY(%s)", (list(pids),)
        )
        events = sorted(str(e) for (e,) in await cursor.fetchall())
        if events == sorted(["transactionid"] + ["tuple"] * (len(pids) - 1)):
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"backends {pids} never queued on one row")


async def test_concurrent_identical_resets_apply_once(conn, dsn):
    """Two identical Resets at once, both waiting on the projection row: one applies, the other
    reads the number it applied."""
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    await reset(conn, 1, now)
    first = await generations(conn)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as holder,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as a,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as b,
    ):
        async with holder.transaction():
            await holder.execute("SELECT 1 FROM handoff_projection FOR UPDATE")
            resets = [asyncio.create_task(reset(c, 2, now)) for c in (a, b)]
            await queued(conn, a.info.backend_pid, b.info.backend_pid)
        answers = await asyncio.gather(*resets)

    assert sorted(x.applied for x in answers) == [False, True]
    second = await generations(conn)
    assert second != first
    cursor = await conn.execute("SELECT reset_at FROM handoff_projection")
    assert await cursor.fetchall() == [(now,)]


async def test_a_walk_step_waits_for_an_acceptance_of_its_document(conn, dsn):
    """An acceptance holds the Document while a walk reaches it: the walk reads the Document
    once the acceptance commits, so the record ends on the newer revision."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    assert (await run(conn, now)).ok
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki"]
    )
    srv = await newer(conn, uid)
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as accepting,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as walking,
    ):
        async with accepting.transaction():
            crv = await accept(accepting, uid, srv)
            walk = asyncio.create_task(run(walking, now))
            await waiting(conn, walking.info.backend_pid, "transactionid")
        assert (await walk).ok

    offers = await take(conn, now + seconds(1))
    assert [(o.document_uid, o.canonical_revision_id) for o in offers] == [(uid, crv)]


async def test_the_gauges_read_records_not_yet_rewritten_after_a_reset_as_reset(conn):
    settled, srv = await document(conn)
    await accept(conn, settled, srv)
    failing, srv = await document(conn)
    await accept(conn, failing, srv)
    t = datetime.now(UTC)
    for offer in await take(conn, t):
        if offer.document_uid == settled:
            await acknowledged(conn, offer, t)
        else:
            await report(conn, t, offer.token, "failed")
    for interval in (30, 60, 120, 240):
        t += seconds(interval)
        [offer] = await take(conn, t)
        await report(conn, t, offer.token, "failed")
    await exported(conn, t)
    assert gauge("kp_handoff_records_failing") == 1

    await reset(conn, 1, t)
    await exported(conn, t + seconds(60))
    owed = {k: gauge("kp_handoff_owed", kind=k) for k in ("removal", "update", "redo", "bulk")}
    assert owed == {"removal": 0, "update": 1, "redo": 0, "bulk": 1}
    assert gauge("kp_handoff_records_failing") == 0  # its failures end with the reset
    cursor = await conn.execute(  # the run did not rewrite them: the gauges read them as reset
        "SELECT count(*) FROM handoff_record r JOIN handoff_projection p USING (projection)"
        " WHERE r.generation <> p.generation"
    )
    assert await cursor.fetchall() == [(2,)]


async def test_a_settled_record_not_yet_rewritten_is_owed_since_the_reset(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    t = datetime.now(UTC)
    [offer] = await take(conn, t)
    await acknowledged(conn, offer, t)
    await exported(conn, t)
    assert gauge("kp_handoff_oldest_owed_seconds") == 0

    await reset(conn, 1, t + seconds(10))
    await exported(conn, t + seconds(70))
    assert gauge("kp_handoff_oldest_owed_seconds") == 60
    assert gauge("kp_handoff_owed", kind="bulk") == 1


# ---- redo_pending (#433): when a team changes over after a Redo --------------------------------


async def redone(conn, now: datetime, number: int = 1) -> None:
    """A Redo declared and walked to its end."""
    await handoff_declare.redo(conn, "retrieval", number, now)
    assert (await run(conn, now)).ok
    assert (await summary(conn, now)).raising == 0


async def test_a_done_of_a_seq_before_the_redo_raise_leaves_redo_pending(conn):
    """A write the old program had let through lands after the Redo reached its record: that
    `done` is taken but settles the earlier `seq` only, so the record still counts."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await accept(conn, uid, await newer(conn, uid))
    [old] = await take(conn, now + seconds(1))
    assert await confirm(conn, now + seconds(1), old.token) == [WRITE]
    await redone(conn, now + seconds(2))
    assert (await summary(conn, now + seconds(2))).owed == Owed(redo=1)  # not `update` (#433)
    assert await report(conn, now + seconds(3), old.token) == TAKEN
    assert (await summary(conn, now + seconds(3))).redo_pending == 1

    [new] = await take(conn, now + seconds(3))
    await acknowledged(conn, new, now + seconds(3))
    assert (await summary(conn, now + seconds(3))).redo_pending == 0


async def test_an_acceptance_before_the_walk_reaches_the_record_counts_in_redo_pending(conn):
    """The acceptance's raise brings the record to the Redo first, so the walk passes it by:
    neither `raising` nor `owed.redo` counts it, `redo_pending` does."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await handoff_declare.redo(conn, "retrieval", 1, now)
    await accept(conn, uid, await newer(conn, uid))
    assert (await run(conn, now)).ok
    counted = await summary(conn, now)
    assert (counted.raising, counted.owed, counted.redo_pending) == (0, Owed(update=1), 1)

    [update] = await take(conn, now + seconds(1))
    await acknowledged(conn, update, now + seconds(1))
    assert (await summary(conn, now + seconds(1))).redo_pending == 0


async def test_a_deletion_ends_redo_pending_and_a_new_document_never_counts(conn):
    held, srv = await document(conn)
    await accept(conn, held, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await redone(conn, now)
    assert (await summary(conn, now)).redo_pending == 1

    fresh, srv = await document(conn)
    await accept(conn, fresh, srv)  # new to the projection after the Redo: a new write
    assert (await summary(conn, now)).redo_pending == 1
    await delete(conn, held)
    counted = await summary(conn, now)
    assert (counted.redo_pending, counted.owed) == (0, Owed(removal=1, update=1))


async def test_a_record_dropped_and_added_back_during_a_redo_is_a_new_write(conn):
    """A target of nothing ends the mark; the target that comes back is not the Redo's (#433)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await redone(conn, now)
    for projections in ([], ["retrieval"]):
        await knowledge_profile.set_profile(
            conn, tenant_id="t1", source_id="s1", projections=projections
        )
        assert (await run(conn, now)).ok
    counted = await summary(conn, now)
    assert (counted.redo_pending, counted.owed) == (0, Owed(bulk=1))


async def test_a_mark_left_on_a_record_whose_target_is_nothing_is_not_counted(conn):
    """An earlier image neither sets nor clears the mark: one it left on a record it raised to
    nothing (before a rollback, or while both images ran) never counts (#433)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await delete(conn, uid)
    await conn.execute("UPDATE handoff_record SET redo_seq = seq")  # as the earlier image left it
    assert (await summary(conn, now)).redo_pending == 0
    await exported(conn, now)
    assert gauge("kp_handoff_redo_pending") == 0


async def test_a_second_redo_needs_the_acknowledgement_of_its_own_raise(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await redone(conn, now)
    [first] = await take(conn, now + seconds(1))
    assert await confirm(conn, now + seconds(1), first.token) == [WRITE]
    await redone(conn, now + seconds(1), number=2)
    assert await report(conn, now + seconds(2), first.token) == TAKEN
    assert (await summary(conn, now + seconds(2))).redo_pending == 1
    [second] = await take(conn, now + seconds(2))
    await acknowledged(conn, second, now + seconds(2))
    assert (await summary(conn, now + seconds(2))).redo_pending == 0


async def test_redo_pending_is_a_gauge(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await redone(conn, now)
    await exported(conn, now)  # measured before the run's walks: the walk above has run
    assert gauge("kp_handoff_redo_pending") == 1


async def round_of_calls(conn, i: int, now: datetime) -> None:
    """Every read of a record once: an acceptance, a take and its reports after a reset, a Redo's
    walk, its offer taken and acknowledged, the summary."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await reset(conn, i, now)
    for offer in await take(conn, now, 1000):
        await acknowledged(conn, offer, now)
    await redone(conn, now, i)
    for offer in await take(conn, now, 1000):
        await acknowledged(conn, offer, now)
    assert (await summary(conn, now)).redo_pending == 0


async def test_a_column_added_while_statements_are_prepared_fails_no_call(conn, dsn):
    """psycopg prepares a statement after its fifth run; a migration that adds a column to
    `handoff_record` must not break a prepared read of it on a connection already open (#433)."""
    now = datetime.now(UTC)
    for i in range(1, 8):
        await round_of_calls(conn, i, now + seconds(i))
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other:
        await other.execute("ALTER TABLE handoff_record ADD COLUMN added_later bigint")
    await round_of_calls(conn, 8, now + seconds(8))


async def test_a_column_added_to_the_projection_row_while_statements_are_prepared_fails_no_call(
    conn, dsn
):
    """The same for `handoff_projection`, which every call reads (projection_row) and a
    request's rows read (#332)."""
    now = datetime.now(UTC)
    for i in range(1, 8):
        await round_of_calls(conn, i, now + seconds(i))
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other:
        await other.execute("ALTER TABLE handoff_projection ADD COLUMN added_later bigint")
    await round_of_calls(conn, 8, now + seconds(8))
