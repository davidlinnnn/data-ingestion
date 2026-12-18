"""Example owner (#407): Wiki pages per Resource, generated from a batch of its Documents, as a
Temporal workflow. Copy it with `failures.py` beside it, imported from the copy's own package,
and replace `Wiki` and `summarize` with your own.

The workflow keeps each Resource's Documents waiting until `Batching.size` of them have come or
the first has waited `Batching.window` seconds, then generates that Resource's pages in one
activity and reports the run's Documents together at its end (#325 D1, D1′). A removal taken
starts at once, never behind a batch (D3), but after a generation of its Resource already
running: pages computed before the removal must not be published after it (F2). The wait
registered for the projection (`wait_s`) must cover the time from a take to the last
`confirm`: `window` plus the wait for a slot plus the generation time. A `working` report keeps
an offer open while nothing changes, and cannot stand in for that: when a later revision of a
Document comes, the offer in hand is kept only to its keep end, the first keep plus `wait_s`,
which `working` does not move, and a `confirm` after it gets `discard` (admission spec §7.4
Kept offers, "`wait_s` is a condition of the keep").

At most `WikiRun.in_flight` changes the full take started run at once, and that take asks for
no more than there is room for, so a removal it returns always finds a slot. At most
`max_waiting` taken Documents wait in batches; at it, the oldest batches start before their size
or window, which bounds what continue-as-new carries. The run continues as new when Temporal
suggests it or at `events` history events, once its running generations end; it does not take
in full while they end, nor while every slot is busy, and updates waiting meanwhile keep their
wait running. In either pause it takes removals only (#476) every `removal_poll` seconds, at
most `removals_in_flight` running at once, outside `in_flight`, and starts them at once; at
twice `events` history events it stops those takes and only waits, which bounds the history
whatever the pause lasts. A removal behind its Resource's running change waits for it (F2) and
reports `working` every `removal_poll` seconds meanwhile, so its offer does not end; that report
stops at twice `events` too. Such a removal, and one owed once the takes have stopped, can wait
the slowest running change, which with its retries can be several times `step`: a Source sees
`DELETION_STALLED` on the deletion from 10 minutes after it, until the removal is reported.

Every activity whose timeout is `step` sends a heartbeat (`failures.beating`): a worker that
dies in one is noticed `WikiRun.beat` (60 s) after its last heartbeat, not at `step` (1800 s),
which only has to exceed the activity's whole work, both renders and the write. A worker that
shuts down (`worker.py`, its entry point) hands its running activities back at once. Either way
the activity is tried again after `retry_after`, as one failed attempt of the three before the
step is given up.

A copy relies on four things the code does not check:
- One change (a generation or a removal) per Resource at a time. One execution pulls, and its
  workflow chains each Resource's changes (`latest`), so pages rendered before a removal are
  not published after it (F2). Scale with more Temporal workers for the activities. For more
  than one chain, the pulling execution routes each Resource's work to exactly one chain;
  executions that each pull cannot, since `take` cannot choose Resources. Whatever runs a
  chain is not ended while its activities run, and an execution started after an old one is
  terminated waits out the old one's running activities (`step`) before it pulls.
- The store enforces the deadline itself (see `Wiki`). That bounds how late a write lands,
  not what lands before it: a store write in a thread runs on after its attempt ended (timed
  out, or cancelled with its worker), and a token whose window is still open gets `write`
  again with the time left, so a retry inside that window could write and report `done`, which
  ends the window and lets a removal in, while the first attempt's write, still inside its own
  deadline, lands afterwards. So a generation or a removal is tried again no sooner than
  `WikiRun.retry_after` (70 s) after the attempt before it ended: the registered write window
  and 10 s (a worker cancels a step 5 s after its timeout, and until then the step may still
  confirm), by when every window that attempt opened has ended, the one of a second `confirm`
  too. Register a longer window, and raise it. It does not cover a worker cut off from Temporal
  that goes on working after Temporal gave its step up.
- `WikiRun.removal_poll` (60 s) plus one `working` call stays below the projection's
  registered `removal_wait_s` (120 s by default), so a queued removal's next `working` comes
  before its offer ends. Each call is cut off at `removal_poll`; one that takes longer than
  `removal_wait_s - removal_poll` can let the offer end, and the removal be offered again.
  The removals-only take is cut off at `removal_poll` too, so a hung call holds a pause no
  longer than one poll. The worker then cancels the activity (no heartbeat needed), which ends
  the SDK's repeats; an attempt already sent can still take offers nobody holds, each ending at
  `removal_wait_s` as one failure (docs/validation/476/cutoff.py).
- The entries and the pages commit in one transaction: a Document whose entry holds the
  revision is reported `done` with no new write, so its entry must mean the pages hold it.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, is_cancelled_exception

with workflow.unsafe.imports_passed_through():
    from examples.failures import beating, run_in_thread, without_message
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
    in_flight: int = 100  # changes the full take started, not ended: pending with that take
    removals_in_flight: int = 10  # removals a pause's removals-only take started: outside in_flight
    removal_poll: float = 60.0  # seconds between removals-only takes in a pause
    max_waiting: int = 500  # taken Documents waiting in batches: at it, the oldest batches start
    events: int = 4000  # history events before continue-as-new (a server setting's default: 4,096)
    step: float = 1800.0  # seconds an activity may run
    beat: float = 60.0  # seconds without its heartbeat before an activity is tried again
    retry_after: float = 70.0  # seconds before a generation or removal is tried again: window, 10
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
    @beating
    async def take(self, room: int) -> list[Work]:
        return await self.handoff.take(min(room, TAKE))

    @activity.defn
    async def take_removals(self, limit: int) -> list[Work]:
        return await self.handoff.take(min(limit, TAKE), removals_only=True)

    @activity.defn
    async def still_removing(self, works: list[Work]) -> None:
        await self.handoff.working(works, "queued")  # behind the Resource's running change

    @activity.defn
    @beating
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
    @beating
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
    @beating
    async def give_up(self, works: list[Work], reason: str) -> None:
        await self.handoff.failed(works, reason)

    def activities(self) -> list:
        return [
            self.take,
            self.take_removals,
            self.remove,
            self.still_removing,
            self.generate,
            self.give_up,
        ]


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
        self.beat = timedelta(seconds=run.beat)
        self.again = RetryPolicy(  # no sooner, and no later the second time (module docstring)
            initial_interval=timedelta(seconds=run.retry_after),
            backoff_coefficient=1.0,
            maximum_attempts=3,
        )
        self.poll = timedelta(seconds=run.removal_poll)  # also each removals-only call's limit
        queues: dict[str, list[Taken]] = {}
        for t in run.waiting:
            queues.setdefault(t.work.resource_id, []).append(t)
        running: set[asyncio.Task] = set()
        generating: set[asyncio.Task] = set()
        removing: set[asyncio.Task] = set()  # the removals a removals-only take started
        latest: dict[str, asyncio.Task] = {}  # each Resource's last change, done or not
        self.queued: dict[tuple[str, str], Work] = {}  # removals waiting behind a change (F2)

        def change(
            resource_id: str, step, args: list, works: list[Work], *groups: set[asyncio.Task]
        ) -> None:
            task = asyncio.create_task(self._after(latest.get(resource_id), step, args, works))
            latest[resource_id] = task
            for held in (running, *groups):
                held.add(task)
                task.add_done_callback(held.discard)

        def room() -> int:  # removals a removals-only take started are outside `in_flight`
            return run.in_flight - len(running) + len(removing)

        def stopped() -> bool:  # bounds the history whatever a pause lasts
            return workflow.info().get_current_history_length() >= 2 * run.events

        async def removals_meanwhile(until: Callable[[], bool]) -> None:
            """Until `until()`, every `removal_poll` seconds take removals only, no more than
            `removals_in_flight` running, and start them; once `stopped()`, only wait."""
            while not until() and not stopped():
                try:
                    await workflow.wait_condition(until, timeout=run.removal_poll)
                except TimeoutError:
                    # shortcut: a removal queued behind its Resource's change keeps its place,
                    # so with every place held no removals-only take is made; counting only
                    # running ones would let pending activities pass the bound. Raise
                    # `removals_in_flight` when removals often queue behind long generations.
                    if (free := run.removals_in_flight - len(removing)) > 0:
                        for work in await self._take_removals(free):
                            queue = queues.get(work.resource_id, [])
                            queue[:] = [t for t in queue if t.work.uid != work.uid]
                            if not queue:
                                queues.pop(work.resource_id, None)
                            change(
                                work.resource_id, WikiActivities.remove, [work], [work], removing
                            )
            await workflow.wait_condition(until)

        def start(now: float) -> None:
            """Starts the batches that fit under `in_flight`, oldest first: those ready and, while
            `max_waiting` Documents wait, those not ready yet (a bound on what continue-as-new
            carries)."""
            ready = {
                r
                for r, q in queues.items()
                if len(q) >= batching.size or now - q[0].queued >= batching.window
            }
            waiting = sum(len(q) for q in queues.values())
            for resource_id in sorted(queues, key=lambda r: (r not in ready, queues[r][0].queued)):
                if room() == 0 or (resource_id not in ready and waiting < run.max_waiting):
                    break
                queue = queues.pop(resource_id)
                waiting -= len(queue)
                change(
                    resource_id,
                    WikiActivities.generate,
                    [resource_id, queue],
                    [t.work for t in queue],
                    generating,
                )

        ticker = asyncio.create_task(self._keep_queued_working(run.removal_poll, stopped))
        while not continue_as_new_due(run.events):
            await removals_meanwhile(lambda: room() > 0)
            # take first, no more than there is room for: a removal owed starts at once
            works = await workflow.execute_activity_method(
                WikiActivities.take,
                room(),
                start_to_close_timeout=self.step,
                heartbeat_timeout=self.beat,
            )
            now = workflow.now().timestamp()
            for work in works:
                queue = queues.setdefault(work.resource_id, [])
                queue[:] = [t for t in queue if t.work.uid != work.uid]
                if work.kind == Kind.REMOVAL:  # never behind a batch (D3); the take fit the room
                    change(work.resource_id, WikiActivities.remove, [work], [work])
                else:
                    queue.append(Taken(work, now))
                if not queue:
                    del queues[work.resource_id]
            start(now)
            latest = {r: task for r, task in latest.items() if not task.done()}
            if not works:
                if run.until_idle and not queues and not running:
                    ticker.cancel()
                    return
                await workflow.sleep(batching.poll)
        await removals_meanwhile(lambda: not generating)
        await asyncio.gather(*running)
        ticker.cancel()
        waiting = [t for q in queues.values() for t in q]
        workflow.continue_as_new(replace(run, waiting=waiting))

    async def _after(self, previous: asyncio.Task | None, step, args: list, works: list[Work]):
        if previous:  # one change per Resource at a time: a late publish cannot follow a removal
            waiting = {(w.uid, w.resource_id): w for w in works if w.kind == Kind.REMOVAL}
            self.queued.update(waiting)
            try:
                await previous
            finally:
                for key in waiting:
                    self.queued.pop(key, None)
        await self._step(step, args, works)

    async def _keep_queued_working(self, poll: float, stopped: Callable[[], bool]) -> None:
        """Every `poll` seconds one `working` for the removals waiting behind their Resource's
        running change, so that none is offered again, and taken twice, meanwhile, while each
        call returns within `removal_wait_s - removal_poll` (module docstring); none once
        `stopped()`."""
        while True:
            await workflow.wait_condition(lambda: bool(self.queued) and not stopped())
            try:
                await workflow.wait_condition(lambda: not self.queued, timeout=poll)
            except TimeoutError:
                try:
                    await workflow.execute_activity_method(
                        WikiActivities.still_removing,
                        list(self.queued.values()),
                        start_to_close_timeout=self.poll,  # a slow call waits no more than a poll
                        retry_policy=RetryPolicy(maximum_attempts=1),
                    )
                except ActivityError as error:  # sent again at the next poll
                    if is_cancelled_exception(error):
                        raise

    async def _take_removals(self, limit: int) -> list[Work]:
        try:
            return await workflow.execute_activity_method(
                WikiActivities.take_removals,
                limit,
                start_to_close_timeout=self.poll,  # a hung call holds the pause one poll at most
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as error:  # one try: an api older than the option answers 400
            if is_cancelled_exception(error):  # the run is cancelled: not a failed take
                raise
            return []  # taken as nothing: the removal waits for a slot, as before #476

    async def _step(self, step, args: list, works: list[Work]) -> None:
        try:
            await workflow.execute_activity_method(
                step,
                args=args,
                start_to_close_timeout=self.step,
                heartbeat_timeout=self.beat,
                retry_policy=self.again,
            )
        except ActivityError:  # Temporal's retries are spent; the platform takes over
            try:
                await workflow.execute_activity_method(
                    WikiActivities.give_up,
                    args=[works, "STEP_FAILED"],
                    start_to_close_timeout=self.step,
                    heartbeat_timeout=self.beat,
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
            except ActivityError:  # no report: the offers end as silence and are offered again
                pass
