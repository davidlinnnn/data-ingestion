"""Example owner (#407): one entry per Document, such as a search index, built as a Temporal
workflow that pulls from the platform. Copy it with `failures.py` beside it, imported from the
copy's own package, and replace `Index` and `embed` with your own.

The workflow pulls, runs each removal and write as its own activity and pulls again; several
workers may run it at once (#325 E3). Temporal's retry is the fast path; a new offer from the
platform is the backstop (B4). The run continues as new when Temporal suggests it or at
`IndexRun.events` history events. While a round runs, every `removal_poll` seconds the run
takes removals only (#476), at most `removals_in_flight` running beside the round, and starts
them at once; the round ends with them, so at most `TAKE` plus `removals_in_flight` activities
run at once, the removals-only take included. That take is cut off at `removal_poll`, so a hung
call holds the round no longer than one poll; an attempt it already sent can still take offers
nobody holds, each ending at `removal_wait_s` as one failure (docs/validation/476/cutoff.py). A
cancelled run cancels the round's activities.

Each write is its own confirmed write of one Document: a removal waits for a write's window,
and a write that asks after the removal is turned away, so the activities need no order. The
store enforces the deadline itself (see `Index`). That bounds how late a write lands, not what
lands before it: a store write in a thread runs on after its attempt ended (timed out, or
cancelled with its worker), and a token whose window is still open gets `write` again with the
time left, so a retry inside that window could write and report `done`, which ends the window
and lets a removal in, while the first attempt's write, still inside its own deadline, lands
afterwards. So a write or a removal is tried again no sooner than `IndexRun.retry_after`
(70 s) after the attempt before it ended: the registered write window and 10 s (a worker
cancels a step 5 s after its timeout, and until then the step may still confirm), by when
every window that attempt opened has ended. Register a longer window, and raise it. It does
not cover a worker cut off from Temporal that goes on working after Temporal gave its step up.

Every activity whose timeout is `step` sends a heartbeat (`failures.beating`): a worker that
dies in one is noticed `IndexRun.beat` (60 s) after its last heartbeat, not at `step` (300 s),
which only has to exceed the activity's whole work. A worker that shuts down (`worker.py`, its
entry point) hands its running activities back at once. Either way the activity is tried again
after `retry_after`, as one failed attempt of the three before the step is given up.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from examples.failures import beating, run_in_thread, without_message
    from kp_sdk import PlatformError
    from kp_sdk.handoff import Answer, Confirmation, Handoff, Kind, Work

TAKE = 20  # Documents per pull
WINDOW_PASSED = "WRITE_WINDOW_PASSED"  # the write could not start in time: offered again (B6)


@dataclass(frozen=True)
class IndexRun:
    """The workflow's one input: workflow code reads no module state a later build could change."""

    until_idle: bool = False  # return once nothing is owed (a scheduled drain)
    events: int = 4000  # history events before continue-as-new (a server setting's default: 4,096)
    idle: float = 5.0  # seconds between pulls when nothing came
    removals_in_flight: int = 20  # removals taken while a round runs, at most, beside it
    removal_poll: float = 60.0  # seconds between removals-only takes while a round runs
    step: float = 300.0  # seconds an activity may run
    beat: float = 60.0  # seconds without its heartbeat before an activity is tried again
    retry_after: float = 70.0  # seconds before a write or removal is tried again: window and 10


@dataclass(frozen=True)
class Entry:
    resource_id: str
    canonical_revision_id: str
    vector: list[float]
    # read in `write` beside the content: shown only to a reader who may read the Document's content
    title: str | None = field(default=None, repr=False)
    source_url: str | None = field(default=None, repr=False)


class Index:
    """Stand-in for your own store, called off the event loop as `embed` is. A write reads the
    confirmation's `time_left()` as its transaction opens; below a second it writes nothing
    and returns False. A real store enforces the time left itself, so nothing lands after it.
    PostgreSQL's `statement_timeout` bounds each statement, not the transaction: before each
    statement set it transaction-scoped (`SET LOCAL`, or `set_config('statement_timeout', ...,
    true)`) to the time still left minus a margin for the network, in whole milliseconds, and
    roll back instead when that is below 1 ms (0 means no limit); before COMMIT read the time
    left again and roll
    back when it is below a margin longer than the slowest commit, since the setting is not
    documented to bound COMMIT. A store whose client-side timeout does not stop the write on
    the server refuses below a margin longer than its worst write latency instead of one
    second. This stand-in writes at once."""

    def __init__(self) -> None:
        self.entries: dict[str, Entry] = {}
        self.reads = 0

    def get(self, uid: str) -> Entry | None:
        self.reads += 1
        return self.entries.get(uid)

    def put(self, uid: str, entry: Entry, confirmed: Confirmation) -> bool:
        if confirmed.time_left() < 1:  # read as the transaction opens, after any queue
            return False
        self.entries[uid] = entry
        return True

    def delete(self, uid: str, resource_id: str, confirmed: Confirmation) -> bool:
        if confirmed.time_left() < 1:
            return False
        held = self.entries.get(uid)
        if held and held.resource_id == resource_id:  # a move leaves the new Resource's entry
            del self.entries[uid]
        return True


async def read_platform[T](call: Callable[[], Awaitable[T]]) -> T:
    """A read from the platform. Temporal retries a failure; give_up then reports a
    PlatformError's own reason (§7.4 Reports), anything else as STEP_FAILED."""
    try:
        return await call()
    except Exception as error:
        failed = error  # raised after the block (failures.py)
    if isinstance(failed, PlatformError):  # codes only: no message and no cause the platform wrote
        raise ApplicationError(f"{failed.status} {failed.reason}", failed.reason) from None
    raise without_message(failed) from None


def embed(text: str) -> list[float]:
    """Stand-in for the costly step."""
    return [float(len(text))]


class IndexActivities:
    def __init__(self, handoff: Handoff, index: Index) -> None:
        self.handoff, self.index = handoff, index

    @activity.defn
    @beating
    async def take(self) -> list[Work]:
        return await self.handoff.take(TAKE)

    @activity.defn
    async def take_removals(self, limit: int) -> list[Work]:
        return await self.handoff.take(min(limit, TAKE), removals_only=True)

    @activity.defn
    @beating
    async def write(self, work: Work) -> None:
        revision = work.canonical_revision_id
        assert revision is not None
        held = await run_in_thread(lambda: self.index.get(work.uid))
        same = held and (held.resource_id, held.canonical_revision_id) == (
            work.resource_id,
            revision,
        )
        if held and same and work.kind != Kind.REDO:  # offered again: no costly work (A2)
            await self.refresh(work, held)
            return
        # both read here, in the activity: never in a workflow
        served = await read_platform(lambda: self.handoff.content(work.uid, revision))
        fields = await read_platform(lambda: self.handoff.document_fields(work.uid))
        vector = await run_in_thread(lambda: embed(served.body.decode()))  # off the event loop
        entry = Entry(work.resource_id, revision, vector, fields.title, fields.source_url)
        [c] = await self.handoff.confirm([work])  # everything costly is done: only the write left
        if c.answer is Answer.WRITE:  # else drop it, report nothing
            written = await run_in_thread(lambda: self.index.put(work.uid, entry, c))
            await self.report([work], written)

    async def refresh(self, work: Work, held: Entry) -> None:
        """The store holds the revision; the Source may have changed only its title or source_url,
        which raises no offer: one read of those, none of the content."""
        fields = await read_platform(lambda: self.handoff.document_fields(work.uid))
        fresh = replace(held, title=fields.title, source_url=fields.source_url)
        [c] = await self.handoff.confirm([work])  # ask first, even with nothing to write
        if c.answer is Answer.WRITE and fresh == held:
            await self.handoff.done([work])
        elif c.answer is Answer.WRITE:  # only those two changed: write them
            written = await run_in_thread(lambda: self.index.put(work.uid, fresh, c))
            await self.report([work], written)

    @activity.defn
    @beating
    async def remove(self, work: Work) -> None:
        [c] = await self.handoff.confirm([work])
        if c.answer is Answer.WRITE:
            cleared = await run_in_thread(lambda: self.index.delete(work.uid, work.resource_id, c))
            await self.report([work], cleared)  # every copy you hold is cleared (C0)

    async def report(self, works: list[Work], written: bool) -> None:
        # the refused items returned are not read: the SDK logs each, and the record stays owed
        if written:
            await self.handoff.done(works)
        else:  # the window passed before the store's transaction opened
            await self.handoff.failed(works, WINDOW_PASSED)

    @activity.defn
    @beating
    async def give_up(self, work: Work, reason: str) -> None:
        await self.handoff.failed([work], reason)  # offered again later (B6)

    def activities(self) -> list:
        return [self.take, self.take_removals, self.write, self.remove, self.give_up]


def continue_as_new_due(events: int) -> bool:
    """Temporal suggests continuing as new, or the history holds `events` events: the form of
    Temporal's own sample, both read as of the current workflow task."""
    info = workflow.info()
    return info.is_continue_as_new_suggested() or info.get_current_history_length() >= events


@workflow.defn
class IndexDocuments:
    @workflow.run
    async def run(self, run: IndexRun) -> None:
        self.step, self.beat = timedelta(seconds=run.step), timedelta(seconds=run.beat)
        self.again = RetryPolicy(  # no sooner, and no later the second time (module docstring)
            initial_interval=timedelta(seconds=run.retry_after),
            backoff_coefficient=1.0,
            maximum_attempts=3,
        )
        while not continue_as_new_due(run.events):
            works = await workflow.execute_activity_method(
                IndexActivities.take, start_to_close_timeout=self.step, heartbeat_timeout=self.beat
            )
            if not works:
                if run.until_idle:
                    return
                await workflow.sleep(run.idle)
                continue
            this_round = asyncio.create_task(self._round(works))
            await self._removals_meanwhile(this_round, run)
        workflow.continue_as_new(run)

    async def _round(self, works: list[Work]) -> None:
        removals = [w for w in works if w.kind == Kind.REMOVAL]
        await asyncio.gather(*(self._step(IndexActivities.remove, w) for w in removals))
        writes = [w for w in works if w.kind != Kind.REMOVAL]
        await asyncio.gather(*(self._step(IndexActivities.write, w) for w in writes))

    async def _removals_meanwhile(self, this_round: asyncio.Task, run: IndexRun) -> None:
        """While the round runs, every `removal_poll` seconds take removals only, no more than
        `removals_in_flight` running, and start them: they need no order (module docstring).
        The round ends with them."""
        removing: set[asyncio.Task] = set()
        try:
            while not this_round.done():
                try:
                    await workflow.wait_condition(this_round.done, timeout=run.removal_poll)
                except TimeoutError:
                    if (free := run.removals_in_flight - len(removing)) > 0:
                        for work in await self._take_removals(free, run.removal_poll):
                            task = asyncio.create_task(self._step(IndexActivities.remove, work))
                            removing.add(task)
                            task.add_done_callback(removing.discard)
            await asyncio.gather(this_round, *removing)
        finally:  # a cancelled run cancels the round's activities too; a done task ignores it
            for task in (this_round, *removing):
                task.cancel()

    async def _take_removals(self, limit: int, poll: float) -> list[Work]:
        try:
            return await workflow.execute_activity_method(
                IndexActivities.take_removals,
                limit,
                start_to_close_timeout=timedelta(seconds=poll),  # a hung call: one poll at most
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as error:  # one try: an api older than the option answers 400
            if is_cancelled_exception(error):  # the run is cancelled: not a failed take
                raise
            return []  # taken as nothing: the removal waits for the next round, as before #476

    async def _step(self, step, work: Work) -> None:
        try:
            await workflow.execute_activity_method(
                step,
                work,
                start_to_close_timeout=self.step,
                heartbeat_timeout=self.beat,
                retry_policy=self.again,
            )
        except ActivityError as error:  # Temporal's retries are spent; the platform takes over
            if is_cancelled_exception(error):  # the run is cancelled: no report after it
                raise
            details = error.cause.details if isinstance(error.cause, ApplicationError) else ()
            try:
                await workflow.execute_activity_method(
                    IndexActivities.give_up,
                    args=[work, details[0] if details else "STEP_FAILED"],  # a failed read's reason
                    start_to_close_timeout=self.step,
                    heartbeat_timeout=self.beat,
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
            except ActivityError:  # no report: the offer ends as silence and is offered again
                pass
