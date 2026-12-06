"""The owner interface against the in-memory platform (#407): what a projection observes through
`Handoff` when it reports, stays silent, fails or shares the work with another worker. Written
against the interface plus a small driver, so the same tests can run against the real api."""

import asyncio
import dataclasses
import inspect
import threading

import pytest

from kp_sdk.fake_platform import FakePlatform, Row
from kp_sdk.handoff import Answer, Handoff, Kind, Progress, Work
from kp_sdk.projection import ProjectionClient

WAIT = 600.0  # the projection's configured wait, seconds
RETRY = 60.0


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, retry=RETRY, now=clock)


def owed(works: list[Work]) -> list[tuple[str, Kind, str | None]]:
    return [(w.uid, w.kind, w.canonical_revision_id) for w in works]


async def test_a_reported_document_is_not_offered_again_until_it_changes(platform, clock):
    platform.publish("d1", "r1", "crv-1", b"one")
    [work] = await platform.take(10)
    assert owed([work]) == [("d1", Kind.UPDATE, "crv-1")] and work.resource_id == "r1"
    await platform.done([work])
    clock.now += 10 * WAIT
    assert await platform.take(10) == []

    platform.publish("d1", "r1", "crv-2", b"two")
    assert owed(await platform.take(10)) == [("d1", Kind.UPDATE, "crv-2")]


async def test_a_silent_document_is_offered_again_after_the_wait(platform, clock):
    platform.publish("d1", "r1", "crv-1", b"one")
    await platform.take()
    clock.now += WAIT - 1
    assert await platform.take() == []
    clock.now += 1
    assert owed(await platform.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_removal_has_its_own_shorter_wait(clock):
    platform = FakePlatform(wait=WAIT, retry=RETRY, removal_wait=120, now=clock)
    platform.publish("d1", "r1", "crv-1", b"x")
    await platform.done(await platform.take())
    platform.delete("d1")
    await platform.take()
    clock.now += 120
    assert owed(await platform.take()) == [("d1", Kind.REMOVAL, None)]


async def test_still_working_reports_keep_a_long_job_past_the_wait_until_they_stop(platform, clock):
    platform.publish("d1", "r1", "crv-1", b"one")
    [work] = await platform.take()
    for step in range(1, 4):  # three waits long in all
        clock.now += WAIT * 0.9
        await platform.working([work], stage="generate", progress=Progress(step, 4, "pages"))
        assert await platform.take() == []
    assert platform.status("d1", "r1") == Row("processing", "generate", Progress(3, 4, "pages"))
    clock.now += WAIT
    assert owed(await platform.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_failed_document_comes_back_after_growing_intervals_and_others_go_on(
    platform, clock
):
    platform.publish("bad", "r1", "crv-1", b"x")
    [work] = await platform.take()
    intervals = []
    for round in range(3):
        await platform.failed([work], "UNREADABLE")
        assert platform.status("bad", "r1") == Row("failed", reason="UNREADABLE")
        platform.publish(f"ok-{round}", "r1", "crv-1", b"y")
        assert owed(await platform.take()) == [(f"ok-{round}", Kind.UPDATE, "crv-1")]
        start = clock.now
        while not (works := await platform.take()):
            clock.now += 1
        intervals.append(clock.now - start)
        [work] = works
        assert owed(works) == [("bad", Kind.UPDATE, "crv-1")]
    assert intervals == [RETRY, 2 * RETRY, 4 * RETRY]


async def test_confirm_lets_the_current_offer_write_and_tells_the_others_why_not(platform, clock):
    platform.publish("d1", "r1", "crv-1", b"x")
    [late] = await platform.take()
    clock.now += WAIT
    [current] = await platform.take()
    assert await platform.confirm([late, current]) == [Answer.DISCARD, Answer.WRITE]
    await platform.done([current])
    assert await platform.confirm([late]) == [Answer.DONE]
    platform.publish("d1", "r1", "crv-2", b"y")
    assert await platform.confirm([current]) == [Answer.DISCARD]  # superseded


async def test_a_confirmed_write_has_its_own_time_which_working_does_not_extend(clock):
    platform = FakePlatform(wait=WAIT, retry=RETRY, write_within=60, now=clock)
    platform.publish("d1", "r1", "crv-1", b"x")
    [work] = await platform.take()
    assert await platform.confirm([work]) == [Answer.WRITE]
    clock.now += 59
    await platform.working([work])
    assert await platform.take() == []
    clock.now += 1  # the write did not land in time: abandoned, offered again
    assert owed(await platform.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_removal_waits_for_a_confirmed_write_only(platform, clock):
    platform.publish("d1", "r1", "crv-1", b"x")
    platform.publish("d2", "r1", "crv-1", b"x")
    writing, waiting = await platform.take(2)
    assert await platform.confirm([writing]) == [Answer.WRITE]
    platform.delete("d1")
    platform.delete("d2")
    assert owed(await platform.take(2)) == [("d2", Kind.REMOVAL, None)]  # not d1 yet
    assert await platform.confirm([waiting]) == [Answer.DISCARD]
    await platform.done([writing])  # landed; its removal is owed now
    assert owed(await platform.take()) == [("d1", Kind.REMOVAL, None)]


async def test_removals_come_first_then_updates_then_bulk_work(platform):
    for uid in ("d1", "d2", "d3"):
        platform.publish(uid, "r1", "crv-1", b"x")
    await platform.done(await platform.take(3))
    platform.publish("d1", "r1", "crv-2", b"x")
    platform.delete("d2")
    platform.publish("d5", "r1", "crv-1", b"x", first_fill=True)
    platform.publish("d4", "r1", "crv-1", b"x")
    assert owed(await platform.take(4)) == [
        ("d2", Kind.REMOVAL, None),
        ("d1", Kind.UPDATE, "crv-2"),
        ("d4", Kind.UPDATE, "crv-1"),
        ("d5", Kind.BULK, "crv-1"),
    ]


async def test_a_removal_does_not_wait_for_a_document_in_hand_and_the_late_write_is_refused(
    platform,
):
    platform.publish("d1", "r1", "crv-1", b"x")
    [update] = await platform.take()  # sits in the owner's batch
    platform.delete("d1")
    [removal] = await platform.take()
    assert owed([removal]) == [("d1", Kind.REMOVAL, None)]
    await platform.done([removal])
    await platform.done([update])  # the batch finishes late
    assert platform.status("d1", "r1").state == "removed"
    assert await platform.take() == []


async def test_reports_of_an_expired_offer_leave_the_current_holder_alone(platform, clock):
    platform.publish("d1", "r1", "crv-1", b"x")
    [late] = await platform.take()
    clock.now += WAIT
    [current] = await platform.take()
    await platform.failed([late], "BOOM")
    await platform.working([late])
    assert await platform.take() == [] and platform.status("d1", "r1").state == "processing"
    clock.now += WAIT  # the late `working` did not extend the current offer
    assert owed(await platform.take()) == [("d1", Kind.UPDATE, "crv-1")]
    await platform.done([current])  # still true of the store: acknowledged
    assert platform.status("d1", "r1").state == "done"


async def test_done_for_a_superseded_revision_leaves_the_new_one_owed(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    [old] = await platform.take()
    platform.publish("d1", "r1", "crv-2", b"y")
    assert await platform.take() == []  # one processing of a Document at a time
    await platform.done([old])
    assert owed(await platform.take()) == [("d1", Kind.UPDATE, "crv-2")]


async def test_a_failure_of_a_superseded_revision_does_not_delay_the_new_one(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    [old] = await platform.take()
    platform.publish("d1", "r1", "crv-2", b"y")
    await platform.failed([old], "BOOM")
    assert owed(await platform.take()) == [("d1", Kind.UPDATE, "crv-2")]


async def test_a_document_moved_to_another_resource_owes_a_removal_and_a_write(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    await platform.done(await platform.take())
    platform.publish("d1", "r2", "crv-2", b"x")
    works = await platform.take(2)
    assert [(w.resource_id, w.kind) for w in works] == [("r1", Kind.REMOVAL), ("r2", Kind.UPDATE)]


async def test_redo_all_offers_every_document_again_after_removals_and_updates(platform):
    for uid in ("d1", "d2", "d3", "d4"):
        platform.publish(uid, "r1", "crv-1", b"x")
    await platform.done(await platform.take(4))
    platform.redo_all()
    platform.delete("d2")
    platform.publish("d3", "r1", "crv-2", b"y")
    assert owed(await platform.take(10)) == [
        ("d2", Kind.REMOVAL, None),
        ("d3", Kind.UPDATE, "crv-2"),
        ("d1", Kind.REDO, "crv-1"),
        ("d4", Kind.REDO, "crv-1"),
    ]
    assert platform.status("d1", "r1").state == "done"  # a Source sees no change (C6)


async def test_a_declared_restore_offers_every_document_and_every_removal_again(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    platform.publish("d2", "r1", "crv-1", b"x")
    await platform.done(await platform.take(2))
    platform.delete("d2")
    await platform.done(await platform.take())
    platform.restored()
    assert owed(await platform.take(10)) == [("d2", Kind.REMOVAL, None), ("d1", Kind.BULK, "crv-1")]


async def test_a_skipped_document_is_acknowledged(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    await platform.skipped(await platform.take(), "EMPTY", "source")
    assert await platform.take() == []
    assert platform.status("d1", "r1") == Row("skipped", reason="EMPTY (source)")


@pytest.mark.parametrize("wait, control", [(WAIT, False), (0.0, True)])
def test_two_workers_pulling_at_once_never_hold_the_same_document(wait, control):
    """The control expires every offer at once, so the workers must collide."""
    platform = FakePlatform(wait=wait, retry=RETRY)
    for n in range(200):
        platform.publish(f"d{n}", "r1", "crv-1", b"x")
    holding: dict[str, str] = {}
    overlaps: list[str] = []
    seen: list[str] = []
    guard = threading.Lock()

    async def worker(name: str) -> None:
        while works := await platform.take(3):
            with guard:
                for w in works:
                    if w.uid in holding:
                        overlaps.append(w.uid)
                    holding[w.uid] = name
                    seen.append(w.uid)
            await asyncio.sleep(0.001)
            with guard:
                for w in works:
                    if holding.get(w.uid) == name:
                        del holding[w.uid]
            await platform.done(works)

    threads = [threading.Thread(target=asyncio.run, args=(worker(n),)) for n in ("a", "b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if control:
        assert overlaps
    else:
        assert overlaps == [] and sorted(seen) == sorted(f"d{n}" for n in range(200))


BANNED = ("cursor", "position", "seq", "offset", "number", "regist", "build", "lease", "deadline")
BANNED += ("expir", "timer", "attempt", "epoch")


def owner_facing_names() -> set[str]:
    """Every public name an owner meets: types, their fields and members, calls and parameters."""
    names = {"Handoff", "Work", "Kind", "Answer", "Progress", "FakePlatform", "Row"}
    for enum in (Kind, Answer):
        names |= {m.value for m in enum} | {m.name.lower() for m in enum}
    for kind in (Work, Progress, Row):
        names |= {f.name for f in dataclasses.fields(kind) if not f.name.startswith("_")}
    for kind in (Handoff, FakePlatform):
        for name, member in vars(kind).items():
            if not name.startswith("_") and inspect.isfunction(member):
                names |= {name, *inspect.signature(member).parameters}
    return names


def banned(names: set[str]) -> list[str]:
    return sorted(n for n in names if any(word in n.lower() for word in BANNED))


def test_no_owner_facing_name_carries_a_protocol_internal():
    assert banned(owner_facing_names()) == []


def test_control_the_name_check_sees_the_old_protocols_names():
    old = {name for name in vars(ProjectionClient) if not name.startswith("_")}
    assert {"report_build", "report_cursor", "register"} <= set(banned(old))


async def test_a_document_offered_once_owes_its_removal_even_with_nothing_acknowledged(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    [old] = await platform.take()
    platform.publish("d1", "r1", "crv-2", b"y")
    await platform.done([old])  # the store holds crv-1; crv-2 is still owed
    platform.delete("d1")
    assert owed(await platform.take()) == [("d1", Kind.REMOVAL, None)]


async def test_a_report_of_a_work_rebuilt_by_the_owner_is_refused(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    [work] = await platform.take()
    with pytest.raises(ValueError, match="as take gave it"):
        await platform.failed([Work(work.uid, work.resource_id, work.kind, "crv-1")], "BOOM")


async def test_redo_all_offers_no_removal_again_but_voiding_the_acknowledgements_does(platform):
    platform.publish("d1", "r1", "crv-1", b"x")
    await platform.done(await platform.take())
    platform.delete("d1")
    await platform.done(await platform.take())
    platform.redo_all()
    assert await platform.take() == []  # a removal a program error undid is not repaired (F8)
    platform.restored()
    assert owed(await platform.take()) == [("d1", Kind.REMOVAL, None)]
