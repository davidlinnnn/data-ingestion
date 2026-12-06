"""The owner interface (#407, #413): what a projection observes through `Handoff` when it
reports, stays silent, fails or shares the work with another worker. Each test runs against the
in-memory platform and against the real api, through `HandoffClient`; `source` drives the
changes on either side (tests/handoff_sides.py)."""

# ruff: noqa: F811 (the fixtures of tests/handoff_sides.py are imported by name)

import asyncio
import dataclasses
import inspect
import itertools
import threading
import time

import pytest

from kp_sdk.fake_platform import FakePlatform, Row
from kp_sdk.handoff import Answer, Handoff, Kind, Progress, Work
from kp_sdk.projection import ProjectionClient
from tests.handoff_sides import (  # noqa: F401 (fixtures)
    REMOVAL_WAIT,
    RETRY,
    WAIT,
    WINDOW,
    Clock,
    clock,
    handoff,
    postgres,
    side,
    source,
)


async def written(handoff: Handoff, works: list[Work]) -> None:
    """The owner's whole run of these offers: confirm, write, report done."""
    assert await handoff.confirm(works) == [Answer.WRITE] * len(works)
    await handoff.done(works)


async def test_a_reported_document_is_not_offered_again_until_it_changes(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"one")
    [work] = await handoff.take(10)
    assert source.owed([work]) == [("d1", Kind.UPDATE, "crv-1")] and work.resource_id == "r1"
    await written(handoff, [work])
    clock.now += 10 * WAIT
    assert await handoff.take(10) == []

    await source.publish("d1", "r1", "crv-2", b"two")
    assert source.owed(await handoff.take(10)) == [("d1", Kind.UPDATE, "crv-2")]


async def test_a_silent_document_is_offered_again_after_the_wait_and_a_retry_interval(
    handoff, source, clock
):
    await source.publish("d1", "r1", "crv-1", b"one")
    await handoff.take()
    clock.now += WAIT + RETRY - 1  # silence counts as a failure (§7.4 Silence)
    assert await handoff.take() == []
    clock.now += 1
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_removal_has_its_own_shorter_wait(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    await handoff.take()
    clock.now += REMOVAL_WAIT + RETRY - 1
    assert await handoff.take() == []
    clock.now += 1
    assert source.owed(await handoff.take()) == [("d1", Kind.REMOVAL, None)]


async def test_still_working_reports_keep_a_long_job_past_the_wait_until_they_stop(
    handoff, source, clock
):
    await source.publish("d1", "r1", "crv-1", b"one")
    [work] = await handoff.take()
    for step in range(1, 4):  # three waits long in all
        clock.now += WAIT * 0.9
        await handoff.working([work], stage="generate", progress=Progress(step, 4, "pages"))
        assert await handoff.take() == []
    assert source.shows("d1", "r1", Row("processing", "generate", Progress(3, 4, "pages")))
    clock.now += WAIT + RETRY
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_failed_document_comes_back_after_growing_intervals_and_others_go_on(
    handoff, source, clock
):
    await source.publish("bad", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    intervals = []
    for round in range(3):
        await handoff.failed([work], "UNREADABLE")
        assert source.shows("bad", "r1", Row("failed", reason="UNREADABLE"))
        await source.publish(f"ok-{round}", "r1", "crv-1", b"y")
        assert source.owed(await handoff.take()) == [(f"ok-{round}", Kind.UPDATE, "crv-1")]
        start = clock.now
        while not (works := await handoff.take()):
            clock.now += 1
        intervals.append(clock.now - start)
        [work] = works
        assert source.owed(works) == [("bad", Kind.UPDATE, "crv-1")]
    assert intervals == [RETRY, 2 * RETRY, 4 * RETRY]


async def test_an_offer_past_its_wait_still_writes_while_its_target_stands_one_at_a_time(
    handoff, source, clock
):
    """#406 D3-batch: a batch longer than the wait still converges."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [late] = await handoff.take()
    clock.now += WAIT + RETRY
    [current] = await handoff.take()
    assert await handoff.confirm([late, current]) == [Answer.WRITE, Answer.DISCARD]
    await handoff.done([late])
    assert await handoff.confirm([current]) == [Answer.DONE]
    await source.publish("d1", "r1", "crv-2", b"y")
    assert await handoff.confirm([late]) == [Answer.DISCARD]  # superseded


async def test_a_confirmed_write_has_its_own_time_which_working_does_not_extend(
    handoff, source, clock
):
    await source.publish("d1", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    assert await handoff.confirm([work]) == [Answer.WRITE]
    clock.now += 30
    assert await handoff.confirm([work]) == [Answer.WRITE]  # asked again: the window stands
    clock.now += 29
    await handoff.working([work])
    assert await handoff.take() == []
    clock.now += 1 + RETRY  # the write did not land in time: abandoned, offered again
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_removal_waits_for_a_confirmed_write_only(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    writing, waiting = await handoff.take(2)
    assert await handoff.confirm([writing]) == [Answer.WRITE]
    await source.delete("d1")
    await source.delete("d2")
    assert await handoff.take(2) == []  # d1 not while its write may land; d2 was never written
    assert await handoff.confirm([waiting]) == [Answer.DISCARD]
    assert source.shows("d2", "r1", "removed")
    await handoff.done([writing])  # landed; its removal is owed now
    assert source.owed(await handoff.take()) == [("d1", Kind.REMOVAL, None)]


async def test_removals_come_first_then_updates_then_bulk_work(handoff, source):
    for uid in ("d1", "d2", "d3"):
        await source.publish(uid, "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(3))
    await source.publish("d1", "r1", "crv-2", b"x")
    await source.delete("d2")
    await source.publish("d5", "r1", "crv-1", b"x", first_fill=True)
    await source.publish("d4", "r1", "crv-1", b"x")
    assert source.owed(await handoff.take(4)) == [
        ("d2", Kind.REMOVAL, None),
        ("d1", Kind.UPDATE, "crv-2"),
        ("d4", Kind.UPDATE, "crv-1"),
        ("d5", Kind.BULK, "crv-1"),
    ]


async def test_a_removal_does_not_wait_for_a_document_in_hand_and_the_late_write_is_refused(
    handoff, source
):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.publish("d1", "r1", "crv-2", b"y")
    [update] = await handoff.take()  # sits in the owner's batch
    await source.delete("d1")
    [removal] = await handoff.take()
    assert source.owed([removal]) == [("d1", Kind.REMOVAL, None)]
    await written(handoff, [removal])
    assert await handoff.confirm([update]) == [Answer.DISCARD]  # the batch finishes late
    assert source.shows("d1", "r1", "removed")
    assert await handoff.take() == []


async def test_reports_of_an_expired_offer_leave_the_current_holder_alone(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    [late] = await handoff.take()
    clock.now += WAIT + RETRY
    [current] = await handoff.take()
    await handoff.failed([late], "BOOM")
    await handoff.working([late])
    assert await handoff.take() == [] and source.shows("d1", "r1", "processing")
    clock.now += WAIT + 2 * RETRY  # the late `working` did not extend the current offer
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]
    await written(handoff, [current])  # its target stands: let through and acknowledged
    assert source.shows("d1", "r1", "done")


async def test_a_new_revision_ends_an_unconfirmed_offer_and_is_offered_at_once(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-2")]
    assert await handoff.confirm([old]) == [Answer.DISCARD]


async def test_a_late_acknowledgement_of_the_first_target_in_a_b_a_leaves_the_record_owed(
    handoff, source, clock
):
    """#406 ABA: acknowledgements are ordered by the platform's raises, not by revisions."""
    await source.publish("d1", "r1", "crv-1", b"a")
    [first] = await handoff.take()
    assert await handoff.confirm([first]) == [Answer.WRITE]  # its done is delayed
    await source.publish("d1", "r1", "crv-2", b"b")
    clock.now += WINDOW  # the first write's window
    [second] = await handoff.take()
    await written(handoff, [second])
    await source.publish("d1", "r1", "crv-1", b"a")
    await handoff.done([first])
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_failure_of_a_superseded_revision_does_not_delay_the_new_one(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    await handoff.failed([old], "BOOM")
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-2")]


async def test_a_document_moved_to_another_resource_owes_a_removal_and_a_write(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.publish("d1", "r2", "crv-2", b"x")
    works = await handoff.take(2)
    assert [(w.resource_id, w.kind) for w in works] == [("r1", Kind.REMOVAL), ("r2", Kind.UPDATE)]


async def test_redo_all_offers_every_document_again_after_removals_and_updates(handoff, source):
    for uid in ("d1", "d2", "d3", "d4"):
        await source.publish(uid, "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(4))
    await source.redo_all()
    await source.delete("d2")
    await source.publish("d3", "r1", "crv-2", b"y")
    assert source.owed(await handoff.take(10)) == [
        ("d2", Kind.REMOVAL, None),
        ("d3", Kind.UPDATE, "crv-2"),
        ("d1", Kind.REDO, "crv-1"),
        ("d4", Kind.REDO, "crv-1"),
    ]
    assert source.shows("d1", "r1", "done")  # a Source sees no change (C6)


async def test_a_declared_restore_offers_every_document_and_every_removal_again(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(2))
    await source.delete("d2")
    await written(handoff, await handoff.take())
    await source.restored()
    assert source.owed(await handoff.take(10)) == [
        ("d2", Kind.REMOVAL, None),
        ("d1", Kind.BULK, "crv-1"),
    ]


async def test_a_skipped_document_is_acknowledged(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await handoff.skipped(await handoff.take(), "EMPTY", "source")
    assert await handoff.take() == []
    assert source.shows("d1", "r1", Row("skipped", reason="EMPTY (source)"))


async def test_two_workers_pulling_at_once_never_hold_the_same_document(handoff, source):
    for n in range(100):
        await source.publish(f"d{n:03}", "r1", "crv-1", b"x")
    holding: dict[str, str] = {}
    overlaps: list[str] = []
    seen: list[str] = []

    async def worker(name: str) -> None:
        while works := await handoff.take(3):
            for w in works:
                if w.uid in holding:
                    overlaps.append(w.uid)
                holding[w.uid] = name
                seen.append(w.uid)
            await asyncio.sleep(0.001)
            for w in works:
                if holding.get(w.uid) == name:
                    del holding[w.uid]
            await handoff.confirm(works)
            await handoff.done(works)

    await asyncio.gather(worker("a"), worker("b"))
    assert overlaps == [] and sorted(seen) == [f"d{n:03}" for n in range(100)]


@pytest.mark.parametrize("control", [False, True])
def test_two_threads_pulling_from_the_fake_never_hold_the_same_document(control):
    """The fake is shared between threads. The control's time moves past every wait and retry
    interval at each reading, so every offer is offered again at once and the workers collide."""
    platform = FakePlatform(
        wait=WAIT, now=itertools.count(step=10_000).__next__ if control else time.monotonic
    )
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
            await platform.confirm(works)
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


async def test_a_document_let_through_owes_its_removal_one_only_offered_owes_none(
    handoff, source, clock
):
    """Possibly held (§7.4 The record): a write let through, acknowledged or not."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    let_through, offered = await handoff.take(2)
    assert await handoff.confirm([let_through]) == [Answer.WRITE]  # never acknowledged
    await source.delete("d1")
    await source.delete("d2")
    clock.now += WINDOW
    assert source.owed(await handoff.take(2)) == [("d1", Kind.REMOVAL, None)]


async def test_a_report_of_a_work_rebuilt_by_the_owner_is_refused(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    with pytest.raises(ValueError, match="as take gave it"):
        await handoff.failed([Work(work.uid, work.resource_id, work.kind, "crv-1")], "BOOM")


async def test_redo_all_offers_no_removal_again_but_voiding_the_acknowledgements_does(
    handoff, source
):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    await written(handoff, await handoff.take())
    await source.redo_all()
    assert await handoff.take() == []  # a removal a program error undid is not repaired (F8)
    await source.restored()
    assert source.owed(await handoff.take()) == [("d1", Kind.REMOVAL, None)]
