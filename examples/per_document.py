"""Example owner (#407): one entry per Document, such as a search index, built as a Temporal
workflow that pulls from the platform. Copy it and replace `Index` and `embed` with your own.

The workflow pulls, runs each removal and write as its own activity and pulls again; several
workers may run it at once (#325 E3). Temporal's retry is the fast path; a new offer from the
platform is the backstop (B4).

Each write is its own confirmed write of one Document: a removal waits for a write's window,
and a write that asks after the removal is turned away, so the activities need no order. The
store enforces the deadline itself (see `Index`), and `IndexRun.step` (300 s) must exceed the
work before `confirm` plus the registered write window. A store write in a thread runs on
after its attempt times out, and a token whose window is still open gets `write` again with
the time left: the retry could write and report `done`, which ends the window and lets a
removal in, while the first attempt's write, still inside its own deadline, lands
afterwards. With the largest window (300 s), raise `step`.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from kp_sdk import PlatformError
    from kp_sdk.handoff import Answer, Confirmation, Handoff, Kind, Work

TAKE = 20  # Documents per pull
WINDOW_PASSED = "WRITE_WINDOW_PASSED"  # the write could not start in time: offered again (B6)


@dataclass(frozen=True)
class IndexRun:
    """The workflow's one input: workflow code reads no module state a later build could change."""

    until_idle: bool = False  # return once nothing is owed (a scheduled drain)
    rounds: int = 500  # pulls before continue-as-new, to keep the history short
    idle: float = 5.0  # seconds between pulls when nothing came
    step: float = 300.0  # seconds an activity may run


@dataclass(frozen=True)
class Entry:
    resource_id: str
    canonical_revision_id: str
    vector: list[float]
    # read in `write` beside the content: shown with a hit to a reader who may read the Document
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


async def quiet[T](call: Callable[[], T]) -> T:
    """`call` in a thread, off the event loop. Temporal records a failure in the workflow's
    history with its message, and a store's or a model's message may quote its input: an
    exception leaves by its class name only."""
    try:
        return await asyncio.to_thread(call)
    except Exception as error:
        raise ApplicationError(type(error).__name__) from None


def embed(text: str) -> list[float]:
    """Stand-in for the costly step."""
    return [float(len(text))]


class IndexActivities:
    def __init__(self, handoff: Handoff, index: Index) -> None:
        self.handoff, self.index = handoff, index

    @activity.defn
    async def take(self) -> list[Work]:
        return await self.handoff.take(TAKE)

    @activity.defn
    async def write(self, work: Work) -> None:
        assert work.canonical_revision_id is not None
        held = await asyncio.to_thread(self.index.get, work.uid)
        same = held and (held.resource_id, held.canonical_revision_id) == (
            work.resource_id,
            work.canonical_revision_id,
        )
        if held and same and work.kind != Kind.REDO:  # offered again: no costly work (A2)
            await self.refresh(work, held)
            return
        try:
            served = await self.handoff.content(work.uid, work.canonical_revision_id)
            fields = await self.handoff.document_fields(work.uid)  # here, never in a workflow
        except PlatformError as error:  # Temporal retries it; give_up reports its own reason
            # codes only: workflow history holds no message and no cause the platform wrote
            raise ApplicationError(f"{error.status} {error.reason}", error.reason) from None
        vector = await quiet(lambda: embed(served.body.decode()))  # off the event loop
        revision = work.canonical_revision_id
        entry = Entry(work.resource_id, revision, vector, fields.title, fields.source_url)
        [c] = await self.handoff.confirm([work])  # everything costly is done: only the write left
        if c.answer is Answer.WRITE:  # else drop it, report nothing
            written = await quiet(lambda: self.index.put(work.uid, entry, c))
            await self.report([work], written)

    async def refresh(self, work: Work, held: Entry) -> None:
        """The store holds the revision; the Source may have changed only its title or source_url,
        which raises no offer: one read of those, none of the content."""
        try:
            fields = await self.handoff.document_fields(work.uid)
        except PlatformError as error:  # as in `write`
            raise ApplicationError(f"{error.status} {error.reason}", error.reason) from None
        fresh = replace(held, title=fields.title, source_url=fields.source_url)
        [c] = await self.handoff.confirm([work])  # ask first, even with nothing to write
        if c.answer is Answer.WRITE and fresh == held:
            await self.handoff.done([work])
        elif c.answer is Answer.WRITE:  # only those two changed: write them
            await self.report([work], await quiet(lambda: self.index.put(work.uid, fresh, c)))

    @activity.defn
    async def remove(self, work: Work) -> None:
        [c] = await self.handoff.confirm([work])
        if c.answer is Answer.WRITE:
            cleared = await asyncio.to_thread(self.index.delete, work.uid, work.resource_id, c)
            await self.report([work], cleared)  # every copy you hold is cleared (C0)

    async def report(self, works: list[Work], written: bool) -> None:
        # the refused items returned are not read: the SDK logs each, and the record stays owed
        if written:
            await self.handoff.done(works)
        else:  # the window passed before the store's transaction opened
            await self.handoff.failed(works, WINDOW_PASSED)

    @activity.defn
    async def give_up(self, work: Work, reason: str) -> None:
        await self.handoff.failed([work], reason)  # offered again later (B6)

    def activities(self) -> list:
        return [self.take, self.write, self.remove, self.give_up]


@workflow.defn
class IndexDocuments:
    @workflow.run
    async def run(self, run: IndexRun) -> None:
        self.step = timedelta(seconds=run.step)
        for _ in range(run.rounds):
            works = await workflow.execute_activity_method(
                IndexActivities.take, start_to_close_timeout=self.step
            )
            if not works:
                if run.until_idle:
                    return
                await workflow.sleep(run.idle)
                continue
            removals = [w for w in works if w.kind == Kind.REMOVAL]
            await asyncio.gather(*(self._step(IndexActivities.remove, w) for w in removals))
            writes = [w for w in works if w.kind != Kind.REMOVAL]
            await asyncio.gather(*(self._step(IndexActivities.write, w) for w in writes))
        workflow.continue_as_new(run)

    async def _step(self, step, work: Work) -> None:
        try:
            await workflow.execute_activity_method(
                step,
                work,
                start_to_close_timeout=self.step,
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
        except ActivityError as error:  # Temporal's retries are spent; the platform takes over
            details = error.cause.details if isinstance(error.cause, ApplicationError) else ()
            try:
                await workflow.execute_activity_method(
                    IndexActivities.give_up,
                    args=[work, details[0] if details else "STEP_FAILED"],  # a failed read's reason
                    start_to_close_timeout=self.step,
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
            except ActivityError:  # no report: the offer ends as silence and is offered again
                pass
