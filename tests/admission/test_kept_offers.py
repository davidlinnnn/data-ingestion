"""Kept offers on PostgreSQL (admission spec §7.4 Kept offers, #520): what only the platform's
side can show. The keep end from the registered `wait_s` and a change of it, a withdrawn
Processing Profile version, a Knowledge Profile change, a restore, and workers calling at once.
What an owner sees through `Handoff` is in tests/test_handoff.py, on both sides; what a Source
sees is in test_kept_offer_rows.py. `clock` is the time of Canonical Acceptance, which sets the
first keep, and each call passes it as its `now`."""

import asyncio
from datetime import UTC, datetime, timedelta

import psycopg
import pytest

import kp_admission.requests
from kp_admission import handoff, handoff_declare, knowledge_profile
from kp_admission.registration import Pipeline
from kp_admission.requests import record_outcome
from tests.admission.support import RETRIEVAL, candidate, newer, request, revision
from tests.admission.test_acceptance import withdraw

pytestmark = pytest.mark.docker

KEPT_AFTER = 600  # seconds from the take to the later revision's acceptance


class Clock:
    def __init__(self) -> None:
        self.start = self.now = datetime.now(UTC).replace(microsecond=0)

    def at(self, seconds: float) -> datetime:
        """Moves to `seconds` after the start."""
        self.now = self.start + timedelta(seconds=seconds)
        return self.now


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clock = Clock()

    class Moved(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return clock.now

    monkeypatch.setattr(kp_admission.requests, "datetime", Moved)
    return clock


def registered(wait_s: int) -> Pipeline:
    return RETRIEVAL.model_copy(update={"wait_s": wait_s})


async def accept(conn, uid: str, srv: str, **fields) -> str:
    """Canonical Acceptance of a run of `srv`, at the clock's time: its Canonical Revision."""
    request_id, _ = await request(conn, uid, srv, **fields)
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )
    return "crv_" + request_id.removeprefix("req_")


async def kept(conn, clock: Clock, pipeline: Pipeline = RETRIEVAL, **first) -> tuple[str, str, str]:
    """A Document whose first revision is offered at the clock's start, and the offer kept
    KEPT_AFTER seconds later by a later Source Revision: (document_uid, the kept token, the
    later Canonical Revision). `first` are fields of the first revision's request."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    uid, srv = await revision(conn, "s1")
    await accept(conn, uid, srv, **first)
    [offer] = await handoff.take(conn, pipeline, 10, clock.at(0))
    clock.at(KEPT_AFTER)
    later = await accept(conn, uid, await newer(conn, uid))
    return uid, offer.token, later


async def offered(conn, now: datetime, pipeline: Pipeline = RETRIEVAL) -> list[str | None]:
    """A take's offers, by Canonical Revision."""
    return [o.canonical_revision_id for o in await handoff.take(conn, pipeline, 10, now)]


async def answers(conn, now: datetime, *tokens: str, pipeline: Pipeline = RETRIEVAL) -> list[str]:
    return [a.answer for a in await handoff.confirm(conn, pipeline, list(tokens), now)]


async def working(conn, now: datetime, token: str, pipeline: Pipeline = RETRIEVAL) -> str:
    item = handoff.WorkingItem(token=token, stage="generate")
    [result] = await handoff.working(conn, pipeline, [item], now)
    return result.result


async def test_the_keep_end_is_the_first_keep_plus_the_registered_wait_s(conn, clock):
    """Registered 900 s: taken at 0, kept at 600, so the keep end is 1500, where a "still
    working" at 800 would otherwise have moved the due time to 1700."""
    pipeline = registered(900)
    _, token, later = await kept(conn, clock, pipeline)

    assert await working(conn, clock.at(800), token, pipeline) == "taken"
    assert await offered(conn, clock.at(1499), pipeline) == []
    assert await offered(conn, clock.at(1500), pipeline) == [later]
    assert await answers(conn, clock.now, token, pipeline=pipeline) == ["discard"]


async def test_a_raised_wait_s_reaches_a_kept_offer_at_its_next_still_working(conn, clock):
    """Registered 900 s, then 3600 s during the keep. The due time the take set (900) stands
    until a "still working", which then counts the keep end with the new value: 600 + 3600."""
    _, silent, later = await kept(conn, clock, registered(900))
    assert await offered(conn, clock.at(899), registered(3600)) == []
    assert await offered(conn, clock.at(900), registered(3600)) == [later]
    assert await answers(conn, clock.now, silent, pipeline=registered(3600)) == ["discard"]


async def test_a_raised_wait_s_moves_the_keep_end_from_the_next_still_working(conn, clock):
    _, token, later = await kept(conn, clock, registered(900))
    assert await working(conn, clock.at(700), token, registered(3600)) == "taken"
    assert await offered(conn, clock.at(4199), registered(3600)) == []
    assert await offered(conn, clock.at(4200), registered(3600)) == [later]


async def test_a_lowered_wait_s_leaves_a_kept_offers_due_time_until_its_next_still_working(
    conn, clock
):
    """Registered 1800 s, then 600 s during the keep. A "still working" under 1800 put the due
    time at the keep end, 2400; under 600 the keep end counts as 1200, and nothing reads it
    until the next "still working", which at 1300 moves the due time there: the offer has ended
    at its keep end, and the later revision is offered at once."""
    _, token, later = await kept(conn, clock)
    assert await working(conn, clock.at(700), token) == "taken"
    lowered = registered(600)

    assert await offered(conn, clock.at(1300), lowered) == []  # the due time it had stands
    assert await working(conn, clock.now, token, lowered) == "taken"
    assert await offered(conn, clock.now, lowered) == [later]
    assert await answers(conn, clock.now, token, pipeline=lowered) == ["discard"]


@pytest.mark.parametrize("initiator", ["source", "platform"])
async def test_a_later_revision_that_replaces_a_withdrawn_versions_revision_keeps_no_offer(
    conn, clock, initiator
):
    """Condition 3: the Source's own later revision, and the scan's rerun of one (§9), accepted
    while the current revision is a withdrawn version's. The offer ends as before #520."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    uid, srv = await revision(conn, "s1")
    await accept(conn, uid, srv, adopted_version="paper-pdf@2", adoption_sequence=8)
    [offer] = await handoff.take(conn, RETRIEVAL, 10, clock.at(0))
    await withdraw(conn, "paper-pdf@2")

    later = await accept(conn, uid, await newer(conn, uid), initiator=initiator)

    assert await answers(conn, clock.now, offer.token) == ["discard"]
    assert await offered(conn, clock.now) == [later]


async def test_a_later_revision_of_another_media_type_keeps_no_offer_of_a_withdrawn_versions(
    conn, clock
):
    """Condition 3 reads the replaced revision's version, whatever the later revision's main
    file is: a Markdown revision replaces a PDF one made by a withdrawn version."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    uid, srv = await revision(conn, "s1")
    await accept(conn, uid, srv, adopted_version="paper-pdf@2", adoption_sequence=8)
    [offer] = await handoff.take(conn, RETRIEVAL, 10, clock.at(0))
    await withdraw(conn, "paper-pdf@2")
    markdown = await newer(conn, uid)
    await conn.execute(
        "UPDATE source_revision SET files = jsonb_set(files, '{0,media_type}',"
        " '\"text/markdown\"') WHERE source_revision_id = %s",
        (markdown,),
    )

    later = await accept(conn, uid, markdown, adopted_version="markdown@1")

    assert await answers(conn, clock.now, offer.token) == ["discard"]
    assert await offered(conn, clock.now) == [later]


async def test_an_offer_already_kept_stays_kept_when_a_withdrawn_versions_revision_is_replaced(
    conn, clock
):
    """Condition 3 is of the first keep only: the second later revision replaces one a withdrawn
    version made, moves the target and leaves the keep end, 600 + 1800."""
    uid, srv = await revision(conn, "s1")
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    await accept(conn, uid, srv)
    [offer] = await handoff.take(conn, RETRIEVAL, 10, clock.at(0))
    clock.at(KEPT_AFTER)
    await accept(conn, uid, await newer(conn, uid), adopted_version="paper-pdf@2")
    await withdraw(conn, "paper-pdf@2")
    clock.at(900)
    latest = await accept(conn, uid, await newer(conn, uid, version="3"))

    assert await working(conn, clock.at(1000), offer.token) == "taken"
    assert await offered(conn, clock.at(KEPT_AFTER + 1800 - 1)) == []
    assert await answers(conn, clock.now, offer.token) == ["write"]
    [result], _ = await handoff.report(
        conn, RETRIEVAL, [handoff.ReportItem(token=offer.token, outcome="done")], clock.now
    )
    assert result.result == "taken"
    assert await offered(conn, clock.now) == [latest]


async def test_a_version_withdrawn_while_an_offer_is_kept_changes_nothing(conn, clock):
    """The handoff is not told of a withdrawal: the kept offer of the withdrawn version's
    revision runs to its end as any open offer does."""
    _, token, later = await kept(conn, clock, adopted_version="paper-pdf@2", adoption_sequence=8)
    await withdraw(conn, "paper-pdf@2")

    assert await offered(conn, clock.at(700)) == []
    assert await answers(conn, clock.now, token) == ["write"]


async def test_a_profile_change_not_yet_raised_discards_a_kept_token_and_leaves_its_offer(
    conn, clock
):
    """The Knowledge Profile drops the projection and `declare` has not reached the Document:
    `discard`, the offer stays, and when it runs out it counts no failure in a row and sets no
    interval. The projection is added back before the walk, so the record keeps its target."""
    _, token, later = await kept(conn, clock)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=[])

    assert await answers(conn, clock.at(700), token) == ["discard"]
    assert await offered(conn, clock.now) == []  # the offer has not ended
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    assert await offered(conn, clock.at(1799)) == []
    assert await offered(conn, clock.at(1800)) == [later]  # at its due time, no interval


async def test_a_profile_change_that_drops_the_projection_ends_a_kept_offer_at_its_walk(
    conn, clock
):
    _, token, _ = await kept(conn, clock)
    await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=[])
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), clock.at(700))).ok

    assert await answers(conn, clock.now, token) == ["discard"]
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    assert await answers(conn, clock.now, token) == ["discard"]  # the offer ended at the walk


async def test_a_restore_of_the_platforms_database_ends_a_kept_offer(conn, clock):
    """§7.4 Declarations: a restore is a Reset of every projection."""
    _, token, later = await kept(conn, clock)
    declared = handoff_declare.Declarations(restore=1)
    assert (await handoff_declare.run(conn, declared, clock.at(700))).ok

    assert await answers(conn, clock.now, token) == ["discard"]
    assert await offered(conn, clock.at(700 + 299)) == []  # nothing in the 300 s after it
    assert await offered(conn, clock.at(700 + 300)) == [later]


async def test_workers_calling_at_once_never_have_two_writes_of_a_record_let_through(conn, dsn):
    """Four workers take, confirm and report one Document's record while later revisions are
    accepted, each call on its own connection. Between a `write` answer and its `done` no
    other worker gets `write`, and the store never goes back to an earlier Source Revision."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    uid, srv = await revision(conn, "s1")
    order = {await accept(conn, uid, srv): 0}
    writing, written, kept_writes, done = 0, [0], 0, asyncio.Event()

    async def source() -> None:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as mine:
            for n in range(1, 25):
                crv = await accept(mine, uid, await newer(mine, uid, version=str(n + 1)))
                order[crv] = n
                await asyncio.sleep(0.01)
        done.set()

    async def worker() -> None:
        nonlocal writing, kept_writes
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as mine:
            while not (done.is_set() and written[-1] == 24):
                now = datetime.now(UTC)
                for offer in await handoff.take(mine, RETRIEVAL, 1, now):
                    await asyncio.sleep(0.005)  # a later revision may arrive: the offer is kept
                    [answer] = await handoff.confirm(mine, RETRIEVAL, [offer.token], now)
                    if answer.answer != "write":
                        continue
                    writing += 1
                    assert writing == 1, "two writes of one record let through at once"
                    await asyncio.sleep(0.002)
                    n = order[offer.canonical_revision_id or ""]
                    assert n >= written[-1], "the store went back to an earlier revision"
                    kept_writes += n < max(order.values())
                    written.append(n)
                    item = handoff.ReportItem(token=offer.token, outcome="done")
                    await handoff.report(mine, RETRIEVAL, [item], now)
                    writing -= 1
                await asyncio.sleep(0.001)

    await asyncio.wait_for(asyncio.gather(source(), *(worker() for _ in range(4))), 60)

    assert written[-1] == 24
    assert kept_writes > 0  # the race was run: a kept offer's write was let through
