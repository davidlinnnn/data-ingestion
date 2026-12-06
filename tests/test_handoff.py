"""The owner interface (#407, #413): what a projection observes through `Handoff` when it
reports, stays silent, fails or shares the work with another worker. Each test runs against the
in-memory platform and against the real api, through `HandoffClient`; `source` drives the
changes on either side (tests/handoff_sides.py)."""

# ruff: noqa: F811 (the fixtures of tests/handoff_sides.py are imported by name)

import asyncio
import dataclasses
import inspect
import itertools
import logging
import threading
import time

import pytest

from kp_sdk import PlatformError
from kp_sdk.fake_platform import FakePlatform, Row
from kp_sdk.handoff import Answer, Declared, Handoff, Kind, Progress, Refused, Summary, Work
from kp_sdk.handoff_client import HandoffClient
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


async def test_a_redo_offers_every_document_again_after_removals_and_updates(handoff, source):
    source.needs_declarations()
    for uid in ("d1", "d2", "d3", "d4"):
        await source.publish(uid, "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(4))
    assert await handoff.declare_redo(1) == Declared(applied=True, records=4)
    await source.delete("d2")
    await source.publish("d3", "r1", "crv-2", b"y")
    assert source.owed(await handoff.take(10)) == [
        ("d2", Kind.REMOVAL, None),
        ("d3", Kind.UPDATE, "crv-2"),
        ("d1", Kind.REDO, "crv-1"),
        ("d4", Kind.REDO, "crv-1"),
    ]
    assert source.shows("d1", "r1", "done")  # a Source sees no change (C6)


async def test_a_reset_offers_every_document_and_every_removal_again(handoff, source):
    source.needs_declarations()
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(2))
    await source.delete("d2")
    await written(handoff, await handoff.take())
    assert (await handoff.declare_reset(1)).applied
    assert (await handoff.get_summary()).reset_pending == 2
    works = await handoff.take(10)
    assert source.owed(works) == [("d2", Kind.REMOVAL, None), ("d1", Kind.BULK, "crv-1")]
    await written(handoff, works)  # the store matches: it confirms and acknowledges again
    assert (await handoff.get_summary()).reset_pending == 0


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


ANSWERS = (Answer.WRITE, Answer.DISCARD, Answer.DONE)


def owner_facing_names() -> set[str]:
    """Every public name an owner meets: types, their fields and members, calls and parameters."""
    names = {"Handoff", "Work", "Kind", "Answer", "Progress", "Refused", "Declared", "Summary"}
    names |= {"FakePlatform", "Row", "HandoffClient"}
    names |= {m.value for m in Kind} | {m.name.lower() for m in Kind}
    names |= {a.value for a in ANSWERS} | {"write", "discard", "done"}
    for kind in (Work, Answer, Progress, Refused, Declared, Summary, Row):
        names |= {f.name for f in dataclasses.fields(kind) if not f.name.startswith("_")}
    for kind in (Handoff, FakePlatform, HandoffClient):
        for name, member in vars(kind).items():
            if not name.startswith("_") and inspect.isfunction(member):
                names |= {name, *inspect.signature(member).parameters}
    for kind in (FakePlatform, HandoffClient):
        names |= set(inspect.signature(kind).parameters)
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


async def test_a_redo_offers_no_removal_again_but_a_reset_does(handoff, source):
    source.needs_declarations()
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    await written(handoff, await handoff.take())
    await handoff.declare_redo(1)
    assert await handoff.take() == []  # a removal a program error undid is not repaired (F8)
    await handoff.declare_reset(1)
    assert source.owed(await handoff.take()) == [("d1", Kind.REMOVAL, None)]


async def test_a_declaration_sent_again_is_not_applied_and_a_lower_one_is_an_error(handoff, source):
    source.needs_declarations()
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(2))
    summary = await handoff.get_summary()
    assert (summary.redo_count, summary.declarations) == (2, {"reset": 0, "redo": 0})
    assert summary.configured == {
        "wait_s": WAIT,
        "removal_wait_s": REMOVAL_WAIT,
        "write_window_s": WINDOW,
    }
    assert await handoff.declare_redo(2) == Declared(applied=True, records=2)
    assert (await handoff.declare_redo(2)).applied is False
    with pytest.raises(PlatformError) as stale:
        await handoff.declare_redo(1)
    assert (stale.value.status, stale.value.reason) == (409, "DECLARATION_STALE")
    assert (await handoff.declare_reset(1)).applied
    assert (await handoff.declare_reset(1)).applied is False
    summary = await handoff.get_summary()
    assert summary.declarations == {"reset": 1, "redo": 2}
    assert summary.owed == {"removal": 0, "update": 0, "redo": 0, "bulk": 2}
    assert summary.raising == 0


async def test_an_unconfirmed_done_is_refused_visibly_and_changes_nothing(handoff, source, caplog):
    await source.publish("d1", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    caplog.set_level(logging.WARNING, "kp_sdk.handoff")
    assert await handoff.done([work]) == [Refused(work, "UNCONFIRMED")]
    [line] = [r for r in caplog.records if r.name == "kp_sdk.handoff"]
    assert line.levelno == logging.WARNING
    logged = line.getMessage()
    assert "d1" in logged and "r1" in logged and "UNCONFIRMED" in logged
    assert work._handle not in logged + str(line.__dict__)
    assert await handoff.take() == []  # still this offer's
    await written(handoff, [work])
    assert await handoff.done([work]) == []  # a resend


async def test_a_removal_cannot_be_skipped(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    [removal] = await handoff.take()
    assert await handoff.skipped([removal], "EMPTY", "source") == [
        Refused(removal, "REMOVAL_NOT_SKIPPABLE")
    ]
    await written(handoff, [removal])


async def test_confirm_gives_the_time_left_to_write_and_none_after_the_window(
    handoff, source, clock
):
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    first, second = await handoff.take(2)
    [answer] = await handoff.confirm([first])
    assert answer == Answer.WRITE and WINDOW - 1 <= answer.write_within <= WINDOW
    clock.now += WINDOW / 2
    [again] = await handoff.confirm([first])  # the same window: its time left
    assert again == Answer.WRITE and WINDOW / 2 - 1 <= again.write_within <= WINDOW / 2
    await handoff.done([first])
    [done] = await handoff.confirm([first])
    assert done == Answer.DONE and done.write_within == 0
    [late] = await handoff.confirm([second])
    clock.now += WINDOW - 0.5  # less than a second left: the owner abandons the write
    [last] = await handoff.confirm([second])
    assert late.write_within > 0 and last == Answer.WRITE and last.write_within == 0


async def test_an_empty_list_is_an_empty_answer(handoff, source):
    assert await handoff.confirm([]) == []
    assert await handoff.done([]) == []
    assert await handoff.skipped([], "EMPTY", "source") == []
    assert await handoff.failed([], "BOOM") == []
    await handoff.working([])
