"""The handoff declarations on PostgreSQL (#412, admission spec §7.4 Declarations): Reset and
Redo of a projection, the summary, and the CronJob `kp-admission declare` with its walks, the
platform restore and retirement. Each test passes its own `now`, starting at the real time, as
tests/admission/test_handoff.py does."""

import asyncio
from datetime import UTC, datetime

import psycopg
import pytest

from kp_admission import feed, handoff, handoff_declare
from kp_admission.errors import Refused
from kp_admission.handoff_declare import Applied
from tests.admission.support import newer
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


WIKI = RETRIEVAL.model_copy(update={"pipeline_id": "kp-wiki", "track": "wiki"})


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
    await feed.set_profile(conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki"])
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

    wiki_only = lambda *args, **kwargs: args[4:] == (["wiki"],)  # noqa: E731
    with monkeypatch.context() as patched:
        patched.setattr(handoff, "raise_document", stopping(handoff.raise_document, wiki_only))
        with pytest.raises(RuntimeError):
            await run(conn, now)
    assert (await handoff_declare.summary(conn, WIKI, now)).raising == 2
    with monkeypatch.context() as patched:
        patched.setattr(handoff, "redo_document", stopping(handoff.redo_document, lambda *a: True))
        with pytest.raises(RuntimeError):
            await run(conn, now)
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
            [result] = await handoff.report(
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

    ran = await run(conn, now, restore=1)
    assert (ran.ok, ran.applied) == (True, [
        {"kind": "restore", "number": 1, "applied": True, "records": 1}
    ])  # fmt: skip
    assert not await handoff_declare.restore_pending(conn, 1)
    assert (await run(conn, now, restore=1)).applied == []  # applied once
    assert await take(conn, now + seconds(299)) == []  # a lost window may still be open
    pulled = await conn.execute("SELECT last_take_at FROM handoff_projection")
    assert await pulled.fetchall() == [(now + seconds(299),)]  # a pull, though nothing offered
    [after] = await take(conn, now + seconds(300))
    assert await confirm(conn, now + seconds(300), lost.token) == [DISCARD]  # per item, not 400
    assert await report(conn, now + seconds(300), lost.token) == IGNORED
    assert not (await generations(conn)) & seen
    seen |= await generations(conn)

    await rewind(conn)
    assert (await run(conn, now + seconds(400), restore=1)).applied != []
    assert not (await generations(conn)) & seen
    assert await confirm(conn, now + seconds(700), after.token, lost.token) == [DISCARD] * 2


async def test_a_restore_below_the_one_applied_applies_nothing_and_fails_the_run(conn):
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    assert (await run(conn, now, restore=2)).ok
    before = await generations(conn)
    assert await run(conn, now, restore=1) == handoff_declare.Ran(ok=False)
    assert await generations(conn) == before


async def test_retirement_waits_while_a_profile_names_it_then_removes_the_records(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)  # held: its removal would be owed

    assert await run(conn, now, retire={"retrieval": 1}) == handoff_declare.Ran(ok=False)
    await feed.set_profile(conn, tenant_id="t1", source_id="s1", projections=[])
    ran = await run(conn, now, retire={"retrieval": 1})
    assert (ran.ok, ran.applied) == (True, [
        {"projection": "retrieval", "kind": "retire", "number": 1, "applied": True, "records": 1}
    ])  # fmt: skip
    assert await take(conn, now + LATER) == []  # no record, so no removal
    assert await run(conn, now, retire={"retrieval": 1}) == handoff_declare.Ran()


async def test_a_knowledge_profile_that_drops_the_projection_is_walked_to_removals(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await acknowledged(conn, offer, now)
    await feed.set_profile(conn, tenant_id="t1", source_id="s1", projections=["wiki"])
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
