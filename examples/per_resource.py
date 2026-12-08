"""Example owner (#407): Wiki pages per Resource, generated from a batch of its Documents, as a
Temporal workflow. Copy it with `failures.py` beside it, imported from the copy's own package,
and replace `Wiki` and `summarize` with your own.

The workflow keeps each Resource's Documents waiting until `Batching.size` of them have come or
the first has waited `Batching.window` seconds, then generates that Resource's pages in one
activity and reports the run's Documents together at its end (#325 D1, D1′). A removal is
handled at once, never behind a batch (D3), but after a generation of its Resource already
running: pages computed before the removal must not be published after it (F2). The wait
configured for the projection must cover `window` plus the generation time, or the batch
reports `working`.

At most `WikiRun.in_flight` changes run at once, and a pull asks for no more than there is room
for: a removal owed starts as soon as a slot frees. At most `max_held` taken Documents wait in
batches; at it, the oldest batches start before their size or window, which bounds what
continue-as-new carries. The run continues as new when Temporal suggests it or at `events`
history events, once its running changes end; it takes nothing while they end, nor while every
slot is busy, and updates waiting meanwhile keep their wait running.

A copy relies on three things the code does not check:
- One change (a generation or a removal) per Resource at a time. One execution pulls, and its
  workflow chains each Resource's changes (`latest`), so pages rendered before a removal are
  not published after it (F2). Scale with more Temporal workers for the activities. For more
  than one chain, the pulling execution routes each Resource's work to exactly one chain;
  executions that each pull cannot, since `take` cannot choose Resources. Whatever runs a
  chain is not ended while its activities run, and an execution started after an old one is
  terminated waits out the old one's running activities (`step`) before it pulls.
- The store enforces the deadline itself (see `Wiki`), and `WikiRun.step` (1800 s) must
  exceed the work before the last `confirm` (both renders) plus the registered write window.
  A store write in a thread runs on after its attempt times out, and a token whose window is
  still open gets `write` again with the time left: the retry could write and report `done`,
  which ends the window and lets a removal in, while the first attempt's write, still inside
  its own deadline, lands afterwards. The bound counts from the last `confirm` because a
  second `confirm` after the window ended opens a new window.
- The entries and the pages commit in one transaction: a Document whose entry holds the
  revision is reported `done` with no new write, so its entry must mean the pages hold it.
"""

import asyncio
from dataclasses import dataclass, field, replace
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from examples.failures import run_in_thread, without_message
    from kp_sdk import PlatformError
    from kp_sdk.handoff import Answer, Confirmation, Handoff, Kind, Progress, Work

TAKE = 50
WINDOW_PASSED = "WRITE_WINDOW_PASSED"  # the write could not start in time: offered again (B6)
RUN_CHANGED = "RUN_CHANGED"  # the run changed twice while it rendered: the next run takes it


@dataclass(frozen=True)
class Batching:
    size: int = 20  # Documents of one Resource that start a run
    window: float = 300.0  # seconds the first waiting Document may wait
    poll: float = 5.0  # seconds between pulls when nothing came


@dataclass(frozen=True)
class Taken:
    work: Work
    queued: float  # by the workflow's clock, for the batching window


@dataclass(frozen=True)
class WikiRun:
    """The workflow's one input: workflow code reads no module state a later build could change."""

    batching: Batching
    until_idle: bool = False  # return once nothing is owed, waiting or running
    in_flight: int = 100  # changes started and not ended, so pending activities stay below it
    max_held: int = 500  # taken Documents waiting in batches: at it, the oldest batches start early
    events: int = 4000  # history events before continue-as-new (below Temporal's 4,096)
    step: float = 1800.0  # seconds an activity may run
    waiting: list[Taken] = field(default_factory=list)  # carried across continue-as-new


@dataclass(frozen=True)
class Entry:
    canonical_revision_id: str
    text: str


class Wiki:
    """Stand-in for your own store: what each Document gave, and the pages made from it, called
    off the event loop. A write reads the shortest `time_left()` of its confirmations as its
    transaction opens; below a second it writes nothing and returns False. A real store
    enforces the time left itself, so nothing lands after it. PostgreSQL's `statement_timeout`
    bounds each statement, not the transaction: before each statement set it transaction-scoped
    (`SET LOCAL`, or `set_config('statement_timeout', ..., true)`) to the time still left minus
    a margin for the network, in whole milliseconds, and roll back instead when that is below
    1 ms (0 means no limit); before COMMIT read the time left again and roll back when it is
    below a margin longer than the slowest commit, since the setting is not documented to
    bound COMMIT. A store whose client-side timeout does not stop the write on the server
    refuses below a margin longer than its worst write latency instead of one second.

    The entries and the pages are one transaction, so the order inside `publish` means
    nothing. With two stores, `publish` writes the pages first and the entries last (an entry
    marks that the pages hold its revision), and `remove` the entry first and the pages last
    (a run after a crash renders from the entries, so a removed Document's entry would bring
    its text back); after a crash between the two writes the pages still show the removed
    text until the retry, and no `done` was sent. The pages come rendered: nothing costly runs
    inside the window except the second render of a run that changed (`generate`). This
    stand-in writes at once."""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], Entry] = {}  # (resource_id, uid)
        self.pages: dict[tuple[str, str], str] = {}  # (resource_id, page name)

    def held(self, resource_id: str) -> dict[str, Entry]:
        return {uid: e for (r, uid), e in self.entries.items() if r == resource_id}

    def publish(
        self,
        resource_id: str,
        new: dict[str, Entry],
        pages: dict[str, str],
        confirmed: list[Confirmation],
    ) -> bool:
        if min(c.time_left() for c in confirmed) < 1:  # read as the transaction opens
            return False
        for uid, entry in new.items():
            self.entries[(resource_id, uid)] = entry
        self.pages.update({(resource_id, name): text for name, text in pages.items()})
        return True

    def remove(
        self, resource_id: str, uid: str, pages: dict[str, str], confirmed: Confirmation
    ) -> bool:
        if confirmed.time_left() < 1:
            return False
        self.entries.pop((resource_id, uid), None)
        self.pages.update({(resource_id, name): text for name, text in pages.items()})
        return True


def render(entries: dict[str, Entry]) -> dict[str, str]:
    """Stand-in for page generation: every page may draw on every Document (#325 D0)."""
    texts = [entries[uid].text for uid in sorted(entries)]
    return {
        "overview": "\n".join(t.splitlines()[0] for t in texts if t),
        "full": "\n\n".join(texts),
    }


def summarize(body: bytes) -> str | None:
    """Stand-in for the costly step. None for a body it cannot read: `run_in_thread` hides the
    class of what it raises, so the call site could not tell an unreadable body from a failed
    step."""
    try:
        return body.decode()
    except UnicodeDecodeError:
        return None


class WikiActivities:
    def __init__(self, handoff: Handoff, wiki: Wiki) -> None:
        self.handoff, self.wiki = handoff, wiki

    @activity.defn
    async def take(self, limit: int) -> list[Work]:
        return await self.handoff.take(limit)

    @activity.defn
    async def remove(self, work: Work) -> None:
        held = await run_in_thread(lambda: self.wiki.held(work.resource_id))
        held.pop(work.uid, None)
        # before confirm: the window is the write's
        pages = await run_in_thread(lambda: render(held))
        [c] = await self.handoff.confirm([work])
        if c.answer is Answer.WRITE:  # else drop it, report nothing
            args = (work.resource_id, work.uid, pages, c)
            await self.report([work], await run_in_thread(lambda: self.wiki.remove(*args)))  # C0

    @activity.defn
    async def generate(self, resource_id: str, batch: list[Taken]) -> None:
        works = [t.work for t in batch]
        before = await run_in_thread(lambda: self.wiki.held(resource_id))  # the pages' sources
        new: dict[str, Entry] = {}
        held_already, unreadable = [], []
        failed_reads: dict[str, list[Work]] = {}  # by the read's own reason
        for count, t in enumerate(batch):
            await self.handoff.working(works, "generate", Progress(count, len(batch), "documents"))
            revision = t.work.canonical_revision_id
            assert revision is not None
            held = before.get(t.work.uid)
            if t.work.kind != Kind.REDO and held and held.canonical_revision_id == revision:
                held_already.append(t.work)  # offered again: no costly work (A2)
                continue
            try:
                read = (await self.handoff.content(t.work.uid, revision)).body
            except Exception as error:
                read = error  # raised after the block (failures.py)
            if isinstance(read, PlatformError):  # any reason: lost, removed meanwhile, no answer
                failed_reads.setdefault(read.reason, []).append(t.work)
                continue
            if isinstance(read, Exception):
                raise without_message(read) from None
            text = await run_in_thread(lambda body=read: summarize(body))  # off the event loop
            if text is None:
                unreadable.append(t.work)
                continue
            new[t.work.uid] = Entry(revision, text)
        pages = await run_in_thread(lambda: render(before | new))  # all costly before confirm
        writing = [w for w in works if w.uid in new] + held_already  # held ones ask first too
        asked = zip(writing, await self.handoff.confirm(writing), strict=True)
        let_through = [(w, c) for w, c in asked if c.answer is Answer.WRITE]
        await self.handoff.done([w for w, _ in let_through if w.uid not in new])  # held
        fresh = [(w, c) for w, c in let_through if w.uid in new]
        if fresh and len(fresh) < len(new):  # some not let through: pages without them, ask again
            through = {w.uid: new[w.uid] for w, _ in fresh}
            pages = await run_in_thread(lambda: render(before | through))
            again = zip(fresh, await self.handoff.confirm([w for w, _ in fresh]), strict=True)
            kept = [(w, c) for (w, _), c in again if c.answer is Answer.WRITE]
            if len(kept) < len(fresh):  # changed again: no third render
                await self.handoff.failed([w for w, _ in kept], RUN_CHANGED)
                kept = []
            fresh = kept
        if fresh:  # a failed one keeps its old content on the pages (D2)
            written = {w.uid: new[w.uid] for w, _ in fresh}
            args = (resource_id, written, pages, [c for _, c in fresh])
            published = await run_in_thread(lambda: self.wiki.publish(*args))
            await self.report([w for w, _ in fresh], published)  # what the pages reflect (D1′)
        await self.handoff.failed(unreadable, "UNREADABLE")
        for reason, failed in failed_reads.items():
            await self.handoff.failed(failed, reason)

    async def report(self, works: list[Work], written: bool) -> None:
        # the refused items returned are not read: the SDK logs each, and the record stays owed
        if written:
            await self.handoff.done(works)
        else:  # the window passed before the store's transaction opened
            await self.handoff.failed(works, WINDOW_PASSED)

    @activity.defn
    async def give_up(self, works: list[Work], reason: str) -> None:
        await self.handoff.failed(works, reason)

    def activities(self) -> list:
        return [self.take, self.remove, self.generate, self.give_up]


def continue_as_new_due(events: int) -> bool:
    """Temporal suggests continuing as new, or the history holds `events` events: the form of
    Temporal's own sample, both read as of the current workflow task."""
    info = workflow.info()
    return info.is_continue_as_new_suggested() or info.get_current_history_length() >= events


@workflow.defn
class GenerateWiki:
    @workflow.run
    async def run(self, run: WikiRun) -> None:
        batching, self.step = run.batching, timedelta(seconds=run.step)
        queues: dict[str, list[Taken]] = {}
        removals: list[Work] = []  # taken, waiting for room
        for t in run.waiting:
            if t.work.kind == Kind.REMOVAL:
                removals.append(t.work)
            else:
                queues.setdefault(t.work.resource_id, []).append(t)
        running: set[asyncio.Task] = set()
        latest: dict[str, asyncio.Task] = {}  # each Resource's last change, done or not

        def change(resource_id: str, step, args: list, works: list[Work]) -> None:
            task = asyncio.create_task(self._after(latest.get(resource_id), step, args, works))
            latest[resource_id] = task
            running.add(task)
            task.add_done_callback(running.discard)

        def room() -> int:
            return run.in_flight - len(running)

        def start(now: float) -> None:
            """Starts what fits under `in_flight`: removals, then batches oldest first, those
            ready and, while `max_held` Documents wait, those not ready yet (a bound on what
            continue-as-new carries)."""
            while removals and room() > 0:  # never behind a batch (D3)
                work = removals.pop(0)
                change(work.resource_id, WikiActivities.remove, [work], [work])
            ready = {
                r
                for r, q in queues.items()
                if len(q) >= batching.size or now - q[0].queued >= batching.window
            }
            held = sum(len(q) for q in queues.values())
            for resource_id in sorted(queues, key=lambda r: (r not in ready, queues[r][0].queued)):
                if room() == 0 or (resource_id not in ready and held < run.max_held):
                    break
                queue = queues.pop(resource_id)
                held -= len(queue)
                change(
                    resource_id,
                    WikiActivities.generate,
                    [resource_id, queue],
                    [t.work for t in queue],
                )

        while not continue_as_new_due(run.events):
            await workflow.wait_condition(lambda: room() > 0)
            # take first, no more than there is room for: a removal owed starts at once
            works = await workflow.execute_activity_method(
                WikiActivities.take, min(TAKE, room()), start_to_close_timeout=self.step
            )
            now = workflow.now().timestamp()
            for work in works:
                removals[:] = [w for w in removals if w.uid != work.uid]
                queue = queues.setdefault(work.resource_id, [])
                queue[:] = [t for t in queue if t.work.uid != work.uid]
                if work.kind == Kind.REMOVAL:
                    removals.append(work)
                else:
                    queue.append(Taken(work, now))
                if not queue:
                    del queues[work.resource_id]
            start(now)
            latest = {r: task for r, task in latest.items() if not task.done()}
            if not works:
                if run.until_idle and not queues and not running and not removals:
                    return
                await workflow.sleep(batching.poll)
        await asyncio.gather(*running)
        waiting = [Taken(w, 0.0) for w in removals] + [t for q in queues.values() for t in q]
        workflow.continue_as_new(replace(run, waiting=waiting))

    async def _after(self, previous: asyncio.Task | None, step, args: list, works: list[Work]):
        if previous:  # one change per Resource at a time: a late publish cannot follow a removal
            await previous
        await self._step(step, args, works)

    async def _step(self, step, args: list, works: list[Work]) -> None:
        try:
            await workflow.execute_activity_method(
                step,
                args=args,
                start_to_close_timeout=self.step,
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
        except ActivityError:  # Temporal's retries are spent; the platform takes over
            try:
                await workflow.execute_activity_method(
                    WikiActivities.give_up,
                    args=[works, "STEP_FAILED"],
                    start_to_close_timeout=self.step,
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
            except ActivityError:  # no report: the offers end as silence and are offered again
                pass
