"""The owner interface (#407, #413): what a projection observes through `Handoff` when it
reports, stays silent, fails or shares the work with another worker. Each test runs against the
in-memory platform and against the real api, through `HandoffClient`; `source` drives the
changes on either side (tests/handoff_sides.py). Those that drive the fake from two threads, read
its clock or its limits, or read the names of the interface run on the fake alone; a Source's
view (`source.expect_fake_view`) is checked on the fake alone (tests/handoff_sides.py)."""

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
from kp_sdk.handoff import (
    Answer,
    Confirmation,
    Declared,
    DocumentFields,
    Handoff,
    Kind,
    Progress,
    Refused,
    Summary,
    Work,
)
from kp_sdk.handoff_client import HandoffClient
from tests.handoff_sides import REMOVAL_WAIT, RETRY, WAIT, WINDOW, Clock


async def asked(handoff: Handoff, works: list[Work]) -> list[Answer]:
    return [c.answer for c in await handoff.confirm(works)]


async def written(handoff: Handoff, works: list[Work]) -> None:
    """The owner's whole run of these offers: confirm, write, report done."""
    assert await asked(handoff, works) == [Answer.WRITE] * len(works)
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
    source.expect_fake_view("d1", "r1", Row("processing", "generate", Progress(3, 4, "pages")))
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
        source.expect_fake_view("bad", "r1", Row("failed", reason="UNREADABLE"))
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
    assert await asked(handoff, [late, current]) == [Answer.WRITE, Answer.DISCARD]
    await handoff.done([late])
    assert await asked(handoff, [current]) == [Answer.DONE]
    await source.publish("d1", "r1", "crv-2", b"y")
    assert await asked(handoff, [late]) == [Answer.DISCARD]  # superseded


async def test_a_confirmed_write_has_its_own_time_which_working_does_not_extend(
    handoff, source, clock
):
    await source.publish("d1", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    assert await asked(handoff, [work]) == [Answer.WRITE]
    clock.now += 30
    assert await asked(handoff, [work]) == [Answer.WRITE]  # asked again: the window stands
    clock.now += 29
    await handoff.working([work])
    assert await handoff.take() == []
    clock.now += 1 + RETRY  # the write did not land in time: abandoned, offered again
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_removal_waits_for_a_confirmed_write_only(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    writing, waiting = await handoff.take(2)
    assert await asked(handoff, [writing]) == [Answer.WRITE]
    await source.delete("d1")
    await source.delete("d2")
    assert await handoff.take(2) == []  # d1 not while its write may land; d2 was never written
    assert await asked(handoff, [waiting]) == [Answer.DISCARD]
    source.expect_fake_view("d2", "r1", "removed")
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


async def test_a_removals_only_take_offers_the_removals_alone_and_leaves_the_writes(
    handoff, source
):
    """#476: only removals, in the same order, at most `limit`; none owed, none offered; the writes
    stay owed and the next take offers them at once."""
    for uid in ("d1", "d2", "d3"):
        await source.publish(uid, "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(3))
    await source.delete("d2")
    await source.delete("d3")
    await source.publish("d1", "r1", "crv-2", b"x")
    await source.publish("d4", "r1", "crv-1", b"x")

    first = await handoff.take(1, removals_only=True)
    second = await handoff.take(10, removals_only=True)
    await written(handoff, first + second)
    none = await handoff.take(10, removals_only=True)
    writes = await handoff.take(10)

    assert source.owed(first + second) == [("d2", Kind.REMOVAL, None), ("d3", Kind.REMOVAL, None)]
    assert none == []
    assert source.owed(writes) == [("d1", Kind.UPDATE, "crv-2"), ("d4", Kind.UPDATE, "crv-1")]


async def test_a_removals_only_worker_and_another_pulling_at_once_never_hold_the_same_document(
    handoff, source
):
    """#476 with E3: one worker takes removals only, the other everything owed."""
    for n in range(40):
        await source.publish(f"d{n:03}", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(40))
    for n in range(20):
        await source.delete(f"d{n:03}")
    for n in range(40, 60):
        await source.publish(f"d{n:03}", "r1", "crv-1", b"x")
    holding: dict[str, str] = {}
    overlaps: list[str] = []
    seen: dict[str, list[Kind]] = {"removals": [], "all": []}

    async def worker(name: str, removals_only: bool) -> None:
        while works := await handoff.take(3, removals_only=removals_only):
            for w in works:
                if w.uid in holding:
                    overlaps.append(w.uid)
                holding[w.uid] = name
                seen[name].append(w.kind)
            await asyncio.sleep(0.001)
            for w in works:
                if holding.get(w.uid) == name:
                    del holding[w.uid]
            await written(handoff, works)

    await asyncio.gather(worker("removals", True), worker("all", False))
    assert overlaps == [] and set(seen["removals"]) <= {Kind.REMOVAL}
    assert seen["removals"]  # the removals-only worker took some: the race was run
    assert len(seen["removals"]) + len(seen["all"]) == 40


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
    assert await asked(handoff, [update]) == [Answer.DISCARD]  # the batch finishes late
    source.expect_fake_view("d1", "r1", "removed")
    assert await handoff.take() == []


async def test_reports_of_an_expired_offer_leave_the_current_holder_alone(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    [late] = await handoff.take()
    clock.now += WAIT + RETRY
    [current] = await handoff.take()
    await handoff.failed([late], "BOOM")
    await handoff.working([late])
    assert await handoff.take() == []
    source.expect_fake_view("d1", "r1", "processing")
    clock.now += WAIT + 2 * RETRY  # the late `working` did not extend the current offer
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]
    await written(handoff, [current])  # its target stands: let through and acknowledged
    source.expect_fake_view("d1", "r1", "done")


async def test_a_later_revision_keeps_an_unconfirmed_offer_and_is_offered_once_its_write_is_done(
    handoff, source
):
    """§7.4 Kept offers: the round in hand writes, and the later revision follows it."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    assert await handoff.take() == []  # one offer at a time: the later revision waits
    assert await asked(handoff, [old]) == [Answer.WRITE]
    assert await handoff.take() == []  # and one write window
    assert await handoff.done([old]) == []
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-2")]
    assert await asked(handoff, [old]) == [Answer.DISCARD]  # a kept offer has one write window


async def test_a_late_acknowledgement_of_the_first_target_in_a_b_a_leaves_the_record_owed(
    handoff, source, clock
):
    """#406 ABA: acknowledgements are ordered by the platform's raises, not by revisions."""
    await source.publish("d1", "r1", "crv-1", b"a")
    [first] = await handoff.take()
    assert await asked(handoff, [first]) == [Answer.WRITE]  # its done is delayed
    await source.publish("d1", "r1", "crv-2", b"b")
    clock.now += WINDOW  # the first write's window
    [second] = await handoff.take()
    await written(handoff, [second])
    await source.publish("d1", "r1", "crv-1", b"a")
    await handoff.done([first])
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_late_done_of_an_earlier_seq_never_let_through_is_ignored_not_refused(
    handoff, source
):
    """§7.4 Reports (#433): the acknowledged `seq` is judged before the write let through. The
    kept offer of the earlier `seq` ends by its `failed`; its token's late `done` then finds a
    later `seq` acknowledged."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()  # never confirmed
    await source.publish("d1", "r1", "crv-2", b"y")
    await handoff.failed([old], "BOOM")
    await written(handoff, await handoff.take())
    assert await handoff.done([old]) == []


async def test_a_content_read_that_fails_is_reported_failed_with_its_own_reason(
    handoff, source, clock
):
    """§7.4 Reports (#433): the owner reports a failed read `failed` with the read's own
    reason; the record comes back after the retry interval."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    await source.lose("d1", "crv-1")
    assert work.canonical_revision_id
    with pytest.raises(PlatformError) as lost:
        await handoff.content(work.uid, work.canonical_revision_id)
    assert (lost.value.status, lost.value.reason) == (503, "CONTENT_MISSING")
    assert await handoff.failed([work], lost.value.reason) == []
    source.expect_fake_view("d1", "r1", Row("failed", reason="CONTENT_MISSING"))
    clock.now += RETRY - 1
    assert await handoff.take() == []
    clock.now += 1
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_kept_offers_failure_neither_delays_nor_shows_on_the_later_revision(
    handoff, source
):
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    await handoff.failed([old], "BOOM")
    source.expect_fake_view("d1", "r1", "waiting")  # the failure is the earlier revision's
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-2")]
    assert await asked(handoff, [old]) == [Answer.DISCARD]


async def test_a_document_moved_to_another_resource_owes_a_removal_and_a_write(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.publish("d1", "r2", "crv-2", b"x")
    works = await handoff.take(2)
    assert [(w.resource_id, w.kind) for w in works] == [("r1", Kind.REMOVAL), ("r2", Kind.UPDATE)]


async def test_a_redo_offers_every_document_again_after_removals_and_updates(handoff, source):
    for uid in ("d1", "d2", "d3", "d4"):
        await source.publish(uid, "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(4))
    assert await handoff.declare_redo(1) == Declared(applied=True, records=4)
    await source.walk()
    await source.delete("d2")
    await source.publish("d3", "r1", "crv-2", b"y")
    assert source.owed(await handoff.take(10)) == [
        ("d2", Kind.REMOVAL, None),
        ("d3", Kind.UPDATE, "crv-2"),
        ("d1", Kind.REDO, "crv-1"),
        ("d4", Kind.REDO, "crv-1"),
    ]
    source.expect_fake_view("d1", "r1", "done")  # a Source sees no change (C6)


async def test_a_record_owed_update_that_the_redo_reaches_is_offered_as_redo(handoff, source):
    """#433: the Redo's own raise is a `redo`, so a store that holds the revision from the old
    program still does the work again."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.publish("d1", "r1", "crv-2", b"y")
    await handoff.declare_redo(1)
    await source.walk()
    summary = await handoff.get_summary()
    assert (summary.owed["update"], summary.owed["redo"], summary.redo_pending) == (0, 1, 1)
    [redo] = await handoff.take()
    assert source.owed([redo]) == [("d1", Kind.REDO, "crv-2")]
    await written(handoff, [redo])
    assert (await handoff.get_summary()).redo_pending == 0


async def test_redo_pending_holds_a_pending_redo_that_gets_a_new_revision(handoff, source):
    """#433 (b): a new revision turns the owed redo into one update, which settles both."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await handoff.declare_redo(1)
    await source.walk()
    assert (await handoff.get_summary()).redo_pending == 1
    await source.publish("d1", "r1", "crv-2", b"y")
    summary = await handoff.get_summary()
    assert (summary.owed["update"], summary.owed["redo"], summary.redo_pending) == (1, 0, 1)
    await written(handoff, await handoff.take())
    assert (await handoff.get_summary()).redo_pending == 0


async def test_a_done_the_old_program_finishes_after_the_redo_leaves_redo_pending(handoff, source):
    """§7.4 Redo: it "settles that record's earlier `seq` only", so the record stays counted."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    [c] = await handoff.confirm([old])
    assert c.answer is Answer.WRITE
    await handoff.declare_redo(1)
    await source.walk()
    assert await handoff.done([old]) == []
    assert (await handoff.get_summary()).redo_pending == 1
    await written(handoff, await handoff.take())
    assert (await handoff.get_summary()).redo_pending == 0


async def redo_offered(handoff, source) -> Work:
    """d1 written, then a Redo declared and walked: its `redo` offer."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await handoff.declare_redo(1)
    await source.walk()
    [redo] = await handoff.take()
    return redo


async def test_a_failed_redo_keeps_redo_pending(handoff, source):
    assert await handoff.failed([await redo_offered(handoff, source)], "CONTENT_MISSING") == []
    assert (await handoff.get_summary()).redo_pending == 1


async def test_a_skipped_redo_leaves_redo_pending(handoff, source):
    redo = await redo_offered(handoff, source)
    assert await handoff.skipped([redo], "UNSUPPORTED", "source") == []
    assert (await handoff.get_summary()).redo_pending == 0


async def test_a_deletion_during_the_redo_leaves_redo_pending(handoff, source):
    await redo_offered(handoff, source)
    await source.delete("d1")
    assert (await handoff.get_summary()).redo_pending == 0


async def test_an_update_after_the_redo_is_acknowledged_is_not_redo_pending(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await handoff.declare_redo(1)
    await source.walk()
    [redo] = await handoff.take()
    assert source.owed([redo]) == [("d1", Kind.REDO, "crv-1")]
    await written(handoff, [redo])
    await source.publish("d1", "r1", "crv-2", b"y")
    summary = await handoff.get_summary()
    assert (summary.owed["update"], summary.redo_pending) == (1, 0)


async def test_a_reset_offers_every_document_and_every_removal_again(handoff, source):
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


async def test_after_a_reset_a_removals_only_take_offers_the_removal_and_leaves_the_bulk_write(
    handoff, source
):
    """#476 after a Reset: the records not yet rewritten are offered through the Reset's own
    query; removals only still means the removal alone."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(2))
    await source.delete("d2")
    await written(handoff, await handoff.take())
    assert (await handoff.declare_reset(1)).applied
    removals = await handoff.take(10, removals_only=True)
    assert source.owed(removals) == [("d2", Kind.REMOVAL, None)]
    await written(handoff, removals)
    assert source.owed(await handoff.take(10)) == [("d1", Kind.BULK, "crv-1")]


async def test_a_skipped_document_is_acknowledged(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await handoff.skipped(await handoff.take(), "EMPTY", "source")
    assert await handoff.take() == []
    source.expect_fake_view("d1", "r1", Row("skipped", reason="EMPTY (source)"))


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


# The spec's own words where an owner meets them (§7.4 Declarations), and nowhere else.
SPEC_WORDS = {("declare_reset", "number"), ("declare_redo", "number")}
SPEC_WORDS |= {("Summary", "registration")}


def owner_facing_names() -> set[str]:
    """Every public name an owner meets: types, their fields and members, calls and parameters,
    but for SPEC_WORDS."""
    names = {"Handoff", "Work", "Kind", "Answer", "Confirmation", "Progress", "Refused"}
    names |= {"Declared", "Summary", "FakePlatform", "Row", "HandoffClient", "DocumentFields"}
    names |= {m.value for m in Kind} | {m.name.lower() for m in Kind}
    names |= {m.value for m in Answer} | {m.name.lower() for m in Answer}
    owned: set[tuple[str, str]] = set()
    for kind in (Work, Confirmation, Progress, Refused, Declared, Summary, Row, DocumentFields):
        owned |= {(kind.__name__, f.name) for f in dataclasses.fields(kind)}
    for kind in (Handoff, FakePlatform, HandoffClient, Confirmation):
        for name, member in vars(kind).items():
            if inspect.isfunction(member):
                owned |= {(kind.__name__, name)}
                owned |= {(name, p) for p in inspect.signature(member).parameters}
    for kind in (FakePlatform, HandoffClient):
        owned |= {(kind.__name__, p) for p in inspect.signature(kind).parameters}
    names |= {name for where, name in owned - SPEC_WORDS if not name.startswith("_")}
    return names


def banned(names: set[str]) -> list[str]:
    return sorted(n for n in names if any(word in n.lower() for word in BANNED))


def test_no_owner_facing_name_carries_a_protocol_internal():
    assert banned(owner_facing_names()) == []


def test_control_the_name_check_sees_the_old_protocols_names():
    assert banned({"report_build", "register", "lease", "take"}) == [
        "lease",
        "register",
        "report_build",
    ]


async def test_a_document_let_through_owes_its_removal_one_only_offered_owes_none(
    handoff, source, clock
):
    """Possibly held (§7.4 The record): a write let through, acknowledged or not."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    let_through, offered = await handoff.take(2)
    assert await asked(handoff, [let_through]) == [Answer.WRITE]  # never acknowledged
    await source.delete("d1")
    await source.delete("d2")
    clock.now += WINDOW
    assert source.owed(await handoff.take(2)) == [("d1", Kind.REMOVAL, None)]


async def test_a_report_of_a_work_rebuilt_by_the_owner_is_refused(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    [work] = await handoff.take()
    with pytest.raises(ValueError, match="as take gave it"):
        await handoff.failed([Work(work.uid, work.resource_id, work.kind, "crv-1")], "BOOM")


NESTED = {"km": {"folder": "HR", "tags": ["travel", 2]}, "public": True}  # any JSON value, #455


def fields(read: DocumentFields) -> tuple:
    return (read.title, read.source_url, read.metadata)


async def test_a_projection_reads_a_documents_title_source_url_and_metadata(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x", title="Travel", source_url="https://km/1",
                         metadata=NESTED)  # fmt: skip
    await source.publish("d2", "r1", "crv-1", b"y")
    assert fields(await handoff.document_fields("d1")) == ("Travel", "https://km/1", NESTED)
    assert fields(await handoff.document_fields("d2")) == (None, None, None)
    with pytest.raises(PlatformError) as unknown:
        await handoff.document_fields("d9")
    assert (unknown.value.status, unknown.value.reason) == (404, "DOCUMENT_NOT_FOUND")


async def test_a_change_of_only_the_fields_offers_nothing_and_the_next_read_sees_it(
    handoff, source, clock
):
    """a22: no raise; the new values are what the next read answers."""
    await source.publish("d1", "r1", "crv-1", b"x", title="Travel", metadata={"k": "v"})
    await written(handoff, await handoff.take())
    await source.redeclare("d1", title="Trips", metadata={})  # {} clears the map (§6.5)
    clock.now += 10 * WAIT
    assert await handoff.take() == []
    assert fields(await handoff.document_fields("d1")) == ("Trips", None, {})


async def test_after_a_deletion_the_fields_read_fails_as_the_content_read_does(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x", title="Travel", source_url="https://km/1")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    with pytest.raises(PlatformError) as deleted:
        await handoff.document_fields("d1")
    assert (deleted.value.status, deleted.value.reason) == (410, "DOCUMENT_DELETED")


def test_the_fields_stay_out_of_a_repr_and_the_work_carries_identifiers_only():
    read = DocumentFields("T-CANARY", "https://U-CANARY", {"k": "M-CANARY"})
    assert "CANARY" not in repr(read) + str(read)
    assert [f.name for f in dataclasses.fields(Work) if not f.name.startswith("_")] == [
        "uid", "resource_id", "kind", "canonical_revision_id"
    ]  # fmt: skip


async def test_a_redo_offers_no_removal_again_but_a_reset_does(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    await written(handoff, await handoff.take())
    await handoff.declare_redo(1)
    await source.walk()
    assert await handoff.take() == []  # a removal a program error undid is not repaired (F8)
    await handoff.declare_reset(1)
    assert source.owed(await handoff.take()) == [("d1", Kind.REMOVAL, None)]


async def test_a_redo_not_yet_acknowledged_stays_redo_through_a_reset(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await handoff.declare_redo(1)
    await source.walk()
    await handoff.declare_reset(1)
    assert source.owed(await handoff.take()) == [("d1", Kind.REDO, "crv-1")]
    assert (await handoff.get_summary()).owed["redo"] == 1


async def test_a_declaration_sent_again_is_not_applied_and_a_lower_one_is_an_error(handoff, source):
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take(2))
    summary = await handoff.get_summary()
    assert (summary.redo_count, summary.declarations) == (2, {"reset": 0, "redo": 0})
    assert summary.registration == {
        "wait_s": WAIT,
        "removal_wait_s": REMOVAL_WAIT,
        "write_window_s": WINDOW,
        "max_failed_reports": 8,  # the default (#479)
    }
    assert await handoff.declare_redo(2) == Declared(applied=True, records=2)
    assert (await handoff.declare_redo(2)).applied is False
    await source.walk()  # the Redo reaches every record before the Reset
    assert (await handoff.get_summary()).owed["redo"] == 2
    with pytest.raises(PlatformError) as stale:
        await handoff.declare_redo(1)
    assert (stale.value.status, stale.value.reason) == (409, "DECLARATION_STALE")
    assert (await handoff.declare_reset(1)).applied
    assert (await handoff.declare_reset(1)).applied is False
    with pytest.raises(PlatformError) as invalid:
        await handoff.declare_redo(0)
    assert (invalid.value.status, invalid.value.reason) == (400, "INVALID_ARGUMENT")
    await source.walk()
    summary = await handoff.get_summary()
    assert summary.declarations == {"reset": 1, "redo": 2}
    assert summary.owed == {"removal": 0, "update": 0, "redo": 2, "bulk": 0}  # owed redo stays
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


async def test_confirm_gives_the_time_left_to_write_and_a_discard_when_none_is_left(
    handoff, source, clock
):
    await source.publish("d1", "r1", "crv-1", b"x")
    await source.publish("d2", "r1", "crv-1", b"x")
    first, second = await handoff.take(2)
    [write] = await handoff.confirm([first])
    assert write.answer is Answer.WRITE and WINDOW - 1 <= write.time_left() <= WINDOW
    clock.now += WINDOW / 2
    [again] = await handoff.confirm([first])  # the same window: its time left
    assert again.answer is Answer.WRITE and WINDOW / 2 - 1 <= again.time_left() <= WINDOW / 2
    await handoff.done([first])
    assert await handoff.confirm([first]) == [Confirmation(Answer.DONE)]  # equal on both sides
    [done] = await handoff.confirm([first])
    assert done.time_left() == 0
    [late] = await handoff.confirm([second])
    assert late.answer is Answer.WRITE and late.time_left() > 0
    clock.now += WINDOW - 0.5  # less than a second left: nothing could land in it
    [last] = await handoff.confirm([second])
    assert last.answer is Answer.DISCARD and last.time_left() == 0


def test_time_left_counts_down_on_the_fakes_clock_from_the_confirmation():
    clock = Clock()
    fake = FakePlatform(wait=WAIT, write_within=WINDOW, now=clock)
    fake.publish("d1", "r1", "crv-1", b"x")
    [work] = asyncio.run(fake.take())
    [write] = asyncio.run(fake.confirm([work]))
    clock.now += 10
    assert write.time_left() == WINDOW - 10
    clock.now += WINDOW
    assert write.time_left() == 0


def test_the_fake_takes_as_the_api_does_at_most_1000_and_none_below_1():
    fake = FakePlatform(wait=WAIT)
    for i in range(1001):
        fake.publish(f"d{i}", "r1", "crv-1", b"x")
    assert asyncio.run(fake.take(0)) == asyncio.run(fake.take(-1)) == []
    assert len(asyncio.run(fake.take(1001))) == 1000


async def test_an_empty_list_is_an_empty_answer(handoff, source):
    assert await asked(handoff, []) == []
    assert await handoff.done([]) == []
    assert await handoff.skipped([], "EMPTY", "source") == []
    assert await handoff.failed([], "BOOM") == []
    await handoff.working([])


# ---- max_failed_reports (#479) -----------------------------------------------------------------

STOP_AT = 8  # the default: neither side's registration names max_failed_reports
CAP = 3600  # the longest retry interval of a write (§7.4 Reports)


async def failed_rounds(handoff, clock, n: int) -> Work:
    """`n` rounds of taking the one owed Document, past any retry interval, and reporting it
    failed: the last round's work."""
    for _ in range(n):
        clock.now += CAP
        [work] = await handoff.take(10)
        await handoff.failed([work], "UNREADABLE")
    return work


async def test_a_write_failed_max_failed_reports_times_is_offered_no_more_until_it_changes(
    handoff, source, clock
):
    """The eighth failed report of one write stops it: no take offers it, removals-only or not,
    the summary counts it `stopped` and in no owed count, and the Source sees it failed. A new
    revision offers it at once and counts from 0 again."""
    await source.publish("bad", "r1", "crv-1", b"x")
    await failed_rounds(handoff, clock, STOP_AT - 1)
    clock.now += CAP
    still = await handoff.take(10)
    await handoff.failed(still, "UNREADABLE")
    clock.now += 10 * CAP
    stopped = await handoff.take(10), await handoff.take(10, removals_only=True)
    summary = await handoff.get_summary()
    source.expect_fake_view("bad", "r1", Row("failed", reason="UNREADABLE"))
    await source.publish("bad", "r1", "crv-2", b"y")
    again = await handoff.take(10)
    await handoff.failed(again, "UNREADABLE")
    await failed_rounds(handoff, clock, STOP_AT - 2)

    assert source.owed(still) == [("bad", Kind.UPDATE, "crv-1")]
    assert stopped == ([], [])
    assert (summary.stopped, sum(summary.owed.values()), summary.reset_pending) == (1, 0, 0)
    assert summary.registration["max_failed_reports"] == STOP_AT
    assert source.owed(again) == [("bad", Kind.UPDATE, "crv-2")]
    clock.now += CAP
    [seventh] = await handoff.take(10)
    assert source.owed([seventh]) == [("bad", Kind.UPDATE, "crv-2")]
    await handoff.failed([seventh], "UNREADABLE")
    clock.now += 10 * CAP
    assert await handoff.take(10) == []  # and stopped again at the eighth


async def silent_rounds(handoff, clock, n: int) -> list[Work]:
    """`n` deliveries of the one owed Document, each taken and left silent past its wait and any
    retry interval: their works."""
    works = []
    for _ in range(n):
        works += await handoff.take(10)
        clock.now += WAIT + CAP
    return works


SILENT_STOP = Row("failed", reason="PROGRESS_STALLED")  # the row of a stop by silence (#507)


async def test_a_write_whose_deliveries_end_in_silence_is_offered_no_more_at_the_limit(
    handoff, source, clock
):
    """Silence counts once per delivery (#507): the seventh still leaves the write offered, the
    eighth stops it, whatever take asks, and the Source sees the platform's stall."""
    await source.publish("slow", "r1", "crv-1", b"x")
    assert len(await silent_rounds(handoff, clock, STOP_AT - 1)) == STOP_AT - 1
    [eighth] = await handoff.take(10)
    clock.now += WAIT + 10 * CAP
    stopped = await handoff.take(10), await handoff.take(10, removals_only=True)
    summary = await handoff.get_summary()

    assert source.owed([eighth]) == [("slow", Kind.UPDATE, "crv-1")]
    assert stopped == ([], [])
    assert (summary.stopped, sum(summary.owed.values())) == (1, 0)
    source.expect_fake_view("slow", "r1", SILENT_STOP)


async def test_a_write_window_that_ends_in_silence_counts_its_delivery(handoff, source, clock):
    await source.publish("slow", "r1", "crv-1", b"x")
    for _ in range(STOP_AT - 1):
        works = await handoff.take(10)
        assert await asked(handoff, works) == [Answer.WRITE]
        clock.now += WINDOW + CAP
    [eighth] = await handoff.take(10)
    assert await asked(handoff, [eighth]) == [Answer.WRITE]
    clock.now += WINDOW + 10 * CAP

    assert await handoff.take(10) == []
    assert (await handoff.get_summary()).stopped == 1
    source.expect_fake_view("slow", "r1", SILENT_STOP)


async def test_failed_reports_and_silences_together_stop_at_the_limit(handoff, source, clock):
    """Four `failed` reports and three silences leave the write offered; the eighth delivery,
    silent, stops it."""
    await source.publish("bad", "r1", "crv-1", b"x")
    for n in range(STOP_AT - 1):
        clock.now += CAP
        [work] = await handoff.take(10)
        if n % 2 == 0:
            await handoff.failed([work], "UNREADABLE")
        else:
            clock.now += WAIT
    clock.now += CAP
    [eighth] = await handoff.take(10)
    clock.now += WAIT + 10 * CAP

    assert source.owed([eighth]) == [("bad", Kind.UPDATE, "crv-1")]
    assert await handoff.take(10) == []
    assert (await handoff.get_summary()).stopped == 1
    source.expect_fake_view("bad", "r1", SILENT_STOP)  # the last delivery decides (#507)


async def test_a_stop_whose_last_delivery_reported_failed_shows_that_report(handoff, source, clock):
    await source.publish("bad", "r1", "crv-1", b"x")
    await silent_rounds(handoff, clock, STOP_AT - 1)
    [eighth] = await handoff.take(10)
    await handoff.failed([eighth], "UNREADABLE")
    clock.now += 10 * CAP

    assert await handoff.take(10) == []
    source.expect_fake_view("bad", "r1", Row("failed", reason="UNREADABLE"))


async def test_one_delivery_counts_once_however_often_its_token_confirms_again(
    handoff, source, clock
):
    """A token whose window ended gets a new window (§7.4 Confirmations); those windows ending in
    silence are one delivery, not one each."""
    await source.publish("slow", "r1", "crv-1", b"x")
    [first] = await handoff.take(10)
    for _ in range(4):
        assert await asked(handoff, [first]) == [Answer.WRITE]
        clock.now += WINDOW + 1
    clock.now += CAP
    await silent_rounds(handoff, clock, STOP_AT - 2)
    [eighth] = await handoff.take(10)
    clock.now += WAIT + 10 * CAP

    assert source.owed([eighth]) == [("slow", Kind.UPDATE, "crv-1")]
    assert await handoff.take(10) == []


async def test_still_working_keeps_the_last_delivery_from_stopping_the_write(
    handoff, source, clock
):
    """A delivery kept open by "still working" never ends, so it counts no more than itself: the
    eighth, kept ten waits long, still writes and serves."""
    await source.publish("slow", "r1", "crv-1", b"x")
    await silent_rounds(handoff, clock, STOP_AT - 1)
    [eighth] = await handoff.take(10)
    for _ in range(10):
        clock.now += WAIT - 1
        await handoff.working([eighth], stage="summarize")
    summary = await handoff.get_summary()
    await written(handoff, [eighth])

    assert summary.stopped == 0
    assert (await handoff.get_summary()).stopped == 0
    source.expect_fake_view("slow", "r1", "done")


async def test_a_removal_silent_more_times_than_the_limit_is_still_offered(handoff, source, clock):
    """Removals are not counted (#507, as #479): a removal is never stopped."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    for _ in range(STOP_AT + 2):
        assert source.owed(await handoff.take(10)) == [("d1", Kind.REMOVAL, None)]
        clock.now += REMOVAL_WAIT + CAP

    assert (await handoff.get_summary()).stopped == 0


@pytest.mark.parametrize("stored", [True, False], ids=["stored", "unstored"])
@pytest.mark.parametrize("restart", ["revision", "redo", "reset"])
async def test_a_new_revision_a_redo_or_a_reset_restarts_a_silently_stopped_write_from_0(
    handoff, source, clock, restart, stored
):
    """Whether or not a take has stored the silent stop before the restart (#507)."""
    await source.publish("slow", "r1", "crv-1", b"x")
    await silent_rounds(handoff, clock, STOP_AT)
    if stored:
        assert await handoff.take(10) == []
    if restart == "revision":
        await source.publish("slow", "r1", "crv-2", b"y")
    elif restart == "redo":
        await handoff.declare_redo(1)
    else:
        await handoff.declare_reset(1)
    await source.walk()
    assert len(await silent_rounds(handoff, clock, STOP_AT - 1)) == STOP_AT - 1
    assert len(await handoff.take(10)) == 1  # the eighth delivery since the restart
    clock.now += WAIT + 10 * CAP

    assert await handoff.take(10) == []


async def test_an_eighth_end_not_yet_stored_is_stopped_for_every_reader(handoff, source, clock):
    """No call touches the record after the eighth delivery's due time: the summary, the next
    take and the Source's row already answer stopped."""
    await source.publish("slow", "r1", "crv-1", b"x")
    await silent_rounds(handoff, clock, STOP_AT - 1)
    await handoff.take(10)
    clock.now += WAIT

    summary = await handoff.get_summary()
    assert (summary.stopped, sum(summary.owed.values())) == (1, 0)
    source.expect_fake_view("slow", "r1", SILENT_STOP)
    clock.now += 10 * CAP
    assert await handoff.take(10) == []


async def test_the_fake_and_the_api_answer_one_call_sequence_alike(handoff, source, clock):
    """One sequence, every answer written down; both sides must give this transcript. Delivery 7's
    token confirms after delivery 8, the stopping one, was taken: its window takes the record
    and the mark with it, so its window's silence stops the write (#507). A late token's `done`
    still ends the stop."""
    seen: list[object] = []
    await source.publish("d", "r1", "crv-1", b"x")
    await silent_rounds(handoff, clock, STOP_AT - 2)
    [seventh] = await handoff.take(10)
    clock.now += WAIT + CAP
    [eighth] = await handoff.take(10)
    seen.append(await asked(handoff, [seventh]))
    await handoff.working([eighth])  # the eighth's offer is no longer the record's
    seen.append(await asked(handoff, [eighth]))  # another worker's window
    clock.now += WINDOW + 1
    seen.append(await handoff.failed([seventh], "LATE"))  # its window ended: ignored
    seen.append((await handoff.get_summary()).stopped)
    clock.now += CAP
    seen.append(await handoff.take(10))
    clock.now += 10 * CAP
    seen.append(await handoff.take(10))
    seen.append(await asked(handoff, [seventh]))  # a late token of the stopped write writes
    await handoff.done([seventh])
    seen.append((await handoff.get_summary()).stopped)

    assert seen == [
        [Answer.WRITE], [Answer.DISCARD], [], 1, [], [], [Answer.WRITE], 0
    ]  # fmt: skip
    source.expect_fake_view("d", "r1", "done")


async def test_an_earlier_token_whose_window_follows_the_stopping_take_carries_the_stop(
    handoff, source, clock
):
    """Delivery 7's token confirms after delivery 8 is taken: once the count is at the limit, the
    open offer's end without success stops the write, whichever token holds it (#507)."""
    await source.publish("slow", "r1", "crv-1", b"x")
    [*_, seventh] = await silent_rounds(handoff, clock, STOP_AT - 1)
    await handoff.take(10)
    assert await asked(handoff, [seventh]) == [Answer.WRITE]
    clock.now += WINDOW + 1

    assert await handoff.take(10) == []
    assert (await handoff.get_summary()).stopped == 1
    source.expect_fake_view("slow", "r1", SILENT_STOP)


async def test_an_old_token_confirming_after_every_take_is_stopped_at_the_limit(
    handoff, source, clock
):
    """A worker that answers each new offer by confirming the first delivery's token again still
    reaches the limit: each take counts, and the window it opens carries the mark (#507)."""
    await source.publish("slow", "r1", "crv-1", b"x")
    [first] = await handoff.take(10)
    clock.now += WAIT + CAP
    takes = 1
    while takes < 3 * STOP_AT and await handoff.take(10):
        takes += 1
        assert await asked(handoff, [first]) == [Answer.WRITE]
        clock.now += WINDOW + CAP

    assert takes == STOP_AT
    assert (await handoff.get_summary()).stopped == 1


async def test_a_removal_reported_failed_is_never_stopped(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    await written(handoff, await handoff.take())
    await source.delete("d1")
    await failed_rounds(handoff, clock, STOP_AT + 2)
    clock.now += CAP

    assert source.owed(await handoff.take(10, removals_only=True)) == [("d1", Kind.REMOVAL, None)]
    assert (await handoff.get_summary()).stopped == 0


async def test_a_reset_offers_a_stopped_write_again_and_counts_from_0(handoff, source, clock):
    await source.publish("bad", "r1", "crv-1", b"x")
    await failed_rounds(handoff, clock, STOP_AT)
    await handoff.declare_reset(1)
    await source.walk()
    pending = await handoff.get_summary()
    await failed_rounds(handoff, clock, STOP_AT - 1)
    clock.now += CAP

    assert (pending.stopped, pending.reset_pending) == (0, 1)
    assert source.owed(await handoff.take(10)) == [("bad", Kind.UPDATE, "crv-1")]  # owed so


async def test_a_late_token_of_a_stopped_write_still_writes_and_its_done_serves_it(
    handoff, source, clock
):
    """The token of an earlier offer of the same write still gets `write` (§7.4 Confirmations):
    while its window is open the Source still sees the stopped row failed, with the error it
    stopped with even after that token's `failed` (#507), and its `done` serves the Document and
    ends the stop."""
    await source.publish("bad", "r1", "crv-1", b"x")
    [late] = await handoff.take(10)  # and silence past the wait: the first delivery (#507)
    clock.now += WAIT
    await failed_rounds(handoff, clock, STOP_AT - 1)

    assert await asked(handoff, [late]) == [Answer.WRITE]
    source.expect_fake_view("bad", "r1", Row("failed", reason="UNREADABLE"))
    assert await handoff.failed([late], "LATE") == []
    source.expect_fake_view("bad", "r1", Row("failed", reason="UNREADABLE"))
    await handoff.done([late])
    source.expect_fake_view("bad", "r1", "done")
    assert (await handoff.get_summary()).stopped == 0


async def test_a_redo_offers_a_stopped_write_again_and_counts_from_0(handoff, source, clock):
    await source.publish("bad", "r1", "crv-1", b"x")
    await failed_rounds(handoff, clock, STOP_AT)
    await handoff.declare_redo(1)
    await source.walk()
    await failed_rounds(handoff, clock, STOP_AT - 1)
    clock.now += CAP

    assert source.owed(await handoff.take(10)) == [("bad", Kind.REDO, "crv-1")]


# ---- kept offers (§7.4 Kept offers, #520) ------------------------------------------------------

KEPT_AFTER = 600  # seconds from the take to the later revision that keeps the offer
LATER = [("d1", Kind.UPDATE, "crv-2")]


async def kept(handoff, source, clock) -> Work:
    """The offer of d1's crv-1, taken now and kept KEPT_AFTER seconds later by crv-2: its keep
    end is that moment plus WAIT."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    clock.now += KEPT_AFTER
    await source.publish("d1", "r1", "crv-2", b"y")
    return old


async def test_a_silent_kept_offer_ends_at_its_own_due_time_and_the_later_revision_follows_at_once(
    handoff, source, clock
):
    """No "still working" since the keep: the offer runs out at the due time its take set, and
    no retry interval follows (§7.4 Counting)."""
    start = clock.now
    old = await kept(handoff, source, clock)
    clock.now = start + WAIT - 1
    assert await handoff.take() == []
    clock.now += 1
    assert source.owed(await handoff.take()) == LATER
    assert await asked(handoff, [old]) == [Answer.DISCARD]  # `wait_s` is a condition of the keep


async def test_still_working_moves_a_kept_offer_to_its_keep_end_and_no_further(
    handoff, source, clock
):
    """The keep end is the first keep plus `wait_s`: a "still working" reaches it and none
    passes it, nor does a further later revision, which only moves the target."""
    start = clock.now
    old = await kept(handoff, source, clock)
    keep_end = start + KEPT_AFTER + WAIT
    clock.now += 300
    await handoff.working([old], stage="generate", progress=Progress(1, 4, "pages"))
    source.expect_fake_view("d1", "r1", Row("processing"))  # a kept offer's progress is not kept
    await source.publish("d1", "r1", "crv-3", b"z")
    clock.now = keep_end - 1
    await handoff.working([old])
    assert await handoff.take() == []
    assert await asked(handoff, [old]) == [Answer.WRITE]  # still within the keep
    await handoff.done([old])
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-3")]


async def test_a_further_later_revision_does_not_move_the_keep_end(handoff, source, clock):
    """The keep end is counted from the first keep: with a third revision 300 s after it, the
    offer still ends WAIT after the first."""
    start = clock.now
    old = await kept(handoff, source, clock)
    clock.now += 300
    await source.publish("d1", "r1", "crv-3", b"z")
    clock.now += 300
    await handoff.working([old])
    clock.now = start + KEPT_AFTER + WAIT
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-3")]
    assert await asked(handoff, [old]) == [Answer.DISCARD]


async def test_a_kept_offer_that_sent_still_working_ends_at_its_keep_end(handoff, source, clock):
    start = clock.now
    old = await kept(handoff, source, clock)
    clock.now += 300
    await handoff.working([old])
    clock.now = start + KEPT_AFTER + WAIT - 1
    await handoff.working([old])
    assert await handoff.take() == []
    clock.now += 1
    assert source.owed(await handoff.take()) == LATER  # at the keep end, with no interval
    assert await asked(handoff, [old]) == [Answer.DISCARD]
    source.expect_fake_view("d1", "r1", Row("processing"))  # the later revision's own round


async def test_a_kept_offers_write_window_holds_the_later_revision_until_it_ends(
    handoff, source, clock
):
    """One write window: a "still working" in it changes nothing, the token asked again gets the
    time left, and the later revision is offered the moment the window ends in silence."""
    old = await kept(handoff, source, clock)
    assert await asked(handoff, [old]) == [Answer.WRITE]
    clock.now += WINDOW - 2
    await handoff.working([old])
    [again] = await handoff.confirm([old])
    assert again.answer is Answer.WRITE and 0 < again.time_left() <= 2
    assert await handoff.take() == []
    clock.now += 2
    assert source.owed(await handoff.take()) == LATER
    assert await asked(handoff, [old]) == [Answer.DISCARD]  # no second window


async def test_a_kept_offers_failed_after_its_write_leaves_the_window_and_a_late_done_serves(
    handoff, source, clock
):
    """§7.4 Reports: a write the owner gave up on may still land, so its window stays open."""
    old = await kept(handoff, source, clock)
    assert await asked(handoff, [old]) == [Answer.WRITE]
    await handoff.failed([old], "BOOM")
    assert await asked(handoff, [old]) == [Answer.DISCARD]  # the offer has ended
    assert await handoff.take() == []  # the window holds the record
    assert await handoff.done([old]) == []  # the write landed after all
    source.expect_fake_view("d1", "r1", "waiting")
    assert source.owed(await handoff.take()) == LATER


async def test_a_further_revision_in_a_kept_offers_write_window_follows_the_write(
    handoff, source, clock
):
    """A raise in the window ends the offer and leaves the window: the token asked again gets
    `discard`, the write completes, and the latest revision is offered."""
    old = await kept(handoff, source, clock)
    assert await asked(handoff, [old]) == [Answer.WRITE]
    await source.publish("d1", "r1", "crv-3", b"z")
    assert await asked(handoff, [old]) == [Answer.DISCARD]  # one write window, ended by the raise
    assert await handoff.take() == []
    assert await handoff.done([old]) == []
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-3")]


async def two_holders_then_kept(handoff, source, clock) -> tuple[Work, Work]:
    """Two holders of crv-1's `seq`: the first's offer ran out, the second's is kept by crv-2."""
    await source.publish("d1", "r1", "crv-1", b"x")
    [earlier] = await handoff.take()
    clock.now += WAIT + RETRY
    [holder] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    return earlier, holder


async def test_an_earlier_holder_of_a_kept_offers_seq_is_discarded(handoff, source, clock):
    """What an earlier holder may still confirm ends at the keep (§7.4 Kept offers)."""
    earlier, holder = await two_holders_then_kept(handoff, source, clock)
    assert await asked(handoff, [earlier, holder]) == [Answer.DISCARD, Answer.WRITE]


@pytest.mark.parametrize("ends", ["confirm", "done", "skipped", "failed"])
async def test_a_kept_offer_whose_seq_an_earlier_holder_settled_ends_at_its_holders_next_answer(
    handoff, source, clock, ends
):
    """The earlier holder's `skipped` settles the kept offer's `seq`. The kept holder's `confirm`
    then gets `done`, and its `done` or `skipped` is a resend: each ends the kept offer, as its
    `failed` does. A "still working" is taken and ends nothing."""
    earlier, holder = await two_holders_then_kept(handoff, source, clock)
    assert await handoff.skipped([earlier], "EMPTY", "source") == []
    await handoff.working([holder])
    assert await handoff.take() == []
    if ends == "confirm":
        assert await asked(handoff, [holder]) == [Answer.DONE]
    elif ends == "done":
        assert await handoff.done([holder]) == []
    elif ends == "skipped":
        assert await handoff.skipped([holder], "EMPTY", "source") == []
    else:
        assert await handoff.failed([holder], "BOOM") == []
    assert source.owed(await handoff.take()) == LATER


async def test_an_earlier_holders_late_done_settles_a_kept_offers_seq(handoff, source, clock):
    await source.publish("d1", "r1", "crv-1", b"x")
    [earlier] = await handoff.take()
    assert await asked(handoff, [earlier]) == [Answer.WRITE]  # its done is delayed
    clock.now += WINDOW + RETRY
    [holder] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    assert await handoff.done([earlier]) == []
    assert await asked(handoff, [holder]) == [Answer.DONE]
    assert source.owed(await handoff.take()) == LATER


@pytest.mark.parametrize("ends", ["failed", "silence", "keep end"])
async def test_a_kept_stopping_offer_stops_nothing_and_the_later_revision_counts_from_0(
    handoff, source, clock, ends
):
    """The offer that would stop the write is kept: the keep voids the mark, and the later
    revision's count starts at its own first take."""
    await source.publish("d1", "r1", "crv-1", b"x")
    await silent_rounds(handoff, clock, STOP_AT - 1)
    [last] = await handoff.take(10)
    await source.publish("d1", "r1", "crv-2", b"y")
    if ends == "failed":
        await handoff.failed([last], "BOOM")
    elif ends == "keep end":
        await handoff.working([last])
    if ends != "failed":
        clock.now += WAIT
    assert (await handoff.get_summary()).stopped == 0
    assert source.owed(await handoff.take(10)) == LATER
    assert len(await silent_rounds(handoff, clock, STOP_AT - 1)) == STOP_AT - 2  # seven in all


async def test_a_deletion_ends_a_kept_offer_and_its_removal_is_offered_at_once(
    handoff, source, clock
):
    """A removal does not wait for a kept offer that is not confirmed, and a Document judged
    deleted is not written back."""
    await source.publish("d1", "r1", "crv-0", b"w")
    await written(handoff, await handoff.take())  # held, so the deletion owes a removal
    await source.publish("d1", "r1", "crv-1", b"x")
    [old] = await handoff.take()
    await source.publish("d1", "r1", "crv-2", b"y")
    await source.delete("d1")
    assert await asked(handoff, [old]) == [Answer.DISCARD]
    removal = await handoff.take(removals_only=True)
    assert source.owed(removal) == [("d1", Kind.REMOVAL, None)]
    await written(handoff, removal)
    source.expect_fake_view("d1", "r1", "removed")


@pytest.mark.parametrize("change", ["reset", "redo", "refresh", "return", "rebind"])
async def test_any_other_change_ends_a_kept_offer(handoff, source, clock, change):
    """Only a later Source Revision keeps (§7.4 Kept offers, the table): the token gets
    `discard`, and the record is offered at once as the change makes it."""
    old = await kept(handoff, source, clock)
    offered = [("d1", Kind.UPDATE, "crv-2")]  # after a Reset too: owed as an update already
    if change == "reset":
        await handoff.declare_reset(1)
    elif change == "redo":
        await handoff.declare_redo(1)
        await source.walk()
        offered = [("d1", Kind.REDO, "crv-2")]
    elif change == "refresh":
        await source.publish("d1", "r1", "crv-2b", b"y", first_fill=True)
        offered = [("d1", Kind.UPDATE, "crv-2b")]  # owed as an update already
    elif change == "return":
        await source.publish("d1", "r1", "crv-1", b"x")  # an earlier revision is current again
        offered = [("d1", Kind.UPDATE, "crv-1")]
    else:
        await source.publish("d1", "r2", "crv-2", b"y")
        offered = [("d1", Kind.UPDATE, "crv-2")]
    assert await asked(handoff, [old]) == [Answer.DISCARD]
    assert source.owed(await handoff.take(10)) == offered


async def test_the_fake_and_the_api_answer_one_kept_offer_sequence_alike(handoff, source, clock):
    """One sequence over a kept offer, every answer written down; both sides must give this
    transcript: kept at the first later revision, moved by the second, capped at its keep end,
    written in one window, and followed by the latest revision."""
    seen: list[object] = []
    start = clock.now
    old = await kept(handoff, source, clock)
    seen.append(await handoff.take(10))
    clock.now += 300
    await handoff.working([old], stage="generate")
    await source.publish("d1", "r1", "crv-3", b"z")
    clock.now = start + KEPT_AFTER + WAIT - 1  # a second before the keep end
    seen.append(await asked(handoff, [old]))
    await handoff.working([old])  # in its window: ignored
    seen.append(await handoff.take(10))
    clock.now += 1  # the keep end has passed; the window has not
    seen.append(await asked(handoff, [old]))
    seen.append(await handoff.failed([old], "LATE"))
    seen.append(await handoff.take(10))
    seen.append(await asked(handoff, [old]))
    seen.append(await handoff.done([old]))
    seen.append(source.owed(await handoff.take(10)))
    seen.append((await handoff.get_summary()).stopped)

    assert seen == [
        [], [Answer.WRITE], [], [Answer.WRITE], [], [], [Answer.DISCARD], [],
        [("d1", Kind.UPDATE, "crv-3")], 0,
    ]  # fmt: skip
