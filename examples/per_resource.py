"""Example owner (#407): Wiki pages per Resource, generated from a batch of its Documents, as a
Temporal workflow. Copy it and replace `Wiki` and `summarize` with your own.

The workflow keeps each Resource's Documents waiting until `Batching.size` of them have come or
the first has waited `Batching.window` seconds, then generates that Resource's pages in one
activity and reports the run's Documents together at its end (#325 D1, D1′). A removal is
handled at once, never behind a batch (D3), but after a generation of its Resource already
running: pages computed before the removal must not be published after it (F2). The wait
configured for the projection must cover `window` plus the generation time, or the batch
reports `working`.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from kp_sdk import PlatformError
    from kp_sdk.handoff import Answer, Handoff, Kind, Progress, Work

TAKE = 50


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
    rounds: int = 500  # pulls before continue-as-new, to keep the history short
    step: float = 1800.0  # seconds an activity may run
    waiting: list[Taken] = field(default_factory=list)  # carried across continue-as-new


@dataclass(frozen=True)
class Entry:
    canonical_revision_id: str
    text: str


class Wiki:
    """Stand-in for your own store: what each Document gave, and the pages made from it. Called
    off the event loop, a write takes the confirmation's `time_left()` as its transaction
    timeout, so it lands by then or not at all; this stand-in writes at once."""

    def __init__(self) -> None:
        self.entries: dict[tuple[str, str], Entry] = {}  # (resource_id, uid)
        self.pages: dict[tuple[str, str], str] = {}  # (resource_id, page name)

    def held(self, resource_id: str) -> dict[str, Entry]:
        return {uid: e for (r, uid), e in self.entries.items() if r == resource_id}

    def publish(
        self, resource_id: str, new: dict[str, Entry], pages: dict[str, str], timeout: float
    ) -> None:
        for uid, entry in new.items():
            self.entries[(resource_id, uid)] = entry
        self.pages.update({(resource_id, name): text for name, text in pages.items()})

    def remove(self, resource_id: str, uid: str, timeout: float) -> None:
        self.entries.pop((resource_id, uid), None)
        pages = render(self.held(resource_id))
        self.pages.update({(resource_id, name): text for name, text in pages.items()})


def render(entries: dict[str, Entry]) -> dict[str, str]:
    """Stand-in for page generation: every page may draw on every Document (#325 D0)."""
    texts = [entries[uid].text for uid in sorted(entries)]
    return {
        "overview": "\n".join(t.splitlines()[0] for t in texts if t),
        "full": "\n\n".join(texts),
    }


def summarize(body: bytes) -> str:
    """Stand-in for the costly step. Raises UnicodeDecodeError on a body it cannot read."""
    return body.decode()


class WikiActivities:
    def __init__(self, handoff: Handoff, wiki: Wiki) -> None:
        self.handoff, self.wiki = handoff, wiki

    @activity.defn
    async def take(self) -> list[Work]:
        return await self.handoff.take(TAKE)

    @activity.defn
    async def remove(self, work: Work) -> None:
        [c] = await self.handoff.confirm([work])
        left = c.time_left()  # read at the write
        if c.answer is Answer.WRITE and left > 0:  # else drop it, report nothing
            await asyncio.to_thread(self.wiki.remove, work.resource_id, work.uid, timeout=left)
            await self.handoff.done([work])  # every copy you hold is cleared (C0)

    @activity.defn
    async def generate(self, resource_id: str, batch: list[Taken]) -> None:
        works = [t.work for t in batch]
        before = self.wiki.held(resource_id)  # what the pages are generated from
        new: dict[str, Entry] = {}
        held_already, unreadable, missing = [], [], []
        for count, t in enumerate(batch):
            await self.handoff.working(works, "generate", Progress(count, len(batch), "documents"))
            revision = t.work.canonical_revision_id
            assert revision is not None
            held = before.get(t.work.uid)
            if t.work.kind != Kind.REDO and held and held.canonical_revision_id == revision:
                held_already.append(t.work)  # offered again: no costly work (A2)
                continue
            try:
                body = (await self.handoff.content(t.work.uid, revision)).body
                text = await asyncio.to_thread(summarize, body)  # off the event loop
            except UnicodeDecodeError:
                unreadable.append(t.work)
                continue
            except PlatformError:  # lost, or removed meanwhile (that report is then ignored)
                missing.append(t.work)
                continue
            new[t.work.uid] = Entry(revision, text)
        writing = [w for w in works if w.uid in new] + held_already  # held ones ask first too
        asked = zip(writing, await self.handoff.confirm(writing), strict=True)
        let_through = [(w, c) for w, c in asked if c.answer is Answer.WRITE]
        reported = [w for w, _ in let_through if w.uid not in new]  # held: nothing to write
        fresh = [(w, c) for w, c in let_through if w.uid in new]
        if fresh:  # a failed one keeps its old content on the pages (D2)
            written = {w.uid: new[w.uid] for w, _ in fresh}
            pages = render(before | written)
            left = min(c.time_left() for _, c in fresh)  # read at the write
            if left > 0:  # else abandon the write and report none of them
                await asyncio.to_thread(self.wiki.publish, resource_id, written, pages, left)
                reported += [w for w, _ in fresh]
        await self.handoff.done(reported)  # only what the published pages reflect (D1′)
        await self.handoff.failed(unreadable, "UNREADABLE")
        await self.handoff.failed(missing, "CONTENT_MISSING")

    @activity.defn
    async def give_up(self, works: list[Work], reason: str) -> None:
        await self.handoff.failed(works, reason)

    def activities(self) -> list:
        return [self.take, self.remove, self.generate, self.give_up]


@workflow.defn
class GenerateWiki:
    @workflow.run
    async def run(self, run: WikiRun) -> None:
        batching, self.step = run.batching, timedelta(seconds=run.step)
        queues: dict[str, list[Taken]] = {}
        for t in run.waiting:
            queues.setdefault(t.work.resource_id, []).append(t)
        running: set[asyncio.Task] = set()
        latest: dict[str, asyncio.Task] = {}  # each Resource's last change, done or not

        def change(resource_id: str, step, args: list, works: list[Work]) -> None:
            task = asyncio.create_task(self._after(latest.get(resource_id), step, args, works))
            latest[resource_id] = task
            running.add(task)

        for _ in range(run.rounds):
            works = await workflow.execute_activity_method(
                WikiActivities.take, start_to_close_timeout=self.step
            )
            now = workflow.now().timestamp()
            for work in works:
                queue = queues.setdefault(work.resource_id, [])
                queue[:] = [t for t in queue if t.work.uid != work.uid]
                if work.kind == Kind.REMOVAL:  # never behind a batch (D3)
                    change(work.resource_id, WikiActivities.remove, [work], [work])
                else:
                    queue.append(Taken(work, now))
                if not queue:
                    del queues[work.resource_id]
            for resource_id, queue in list(queues.items()):
                if len(queue) >= batching.size or now - queue[0].queued >= batching.window:
                    del queues[resource_id]
                    run_works = [t.work for t in queue]
                    change(resource_id, WikiActivities.generate, [resource_id, queue], run_works)
            running = {task for task in running if not task.done()}
            latest = {r: task for r, task in latest.items() if not task.done()}
            if not works:
                if run.until_idle and not queues and not running:
                    return
                await workflow.sleep(batching.poll)
        await asyncio.gather(*running)
        waiting = [t for q in queues.values() for t in q]
        workflow.continue_as_new(WikiRun(batching, run.until_idle, run.rounds, run.step, waiting))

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
            await workflow.execute_activity_method(
                WikiActivities.give_up,
                args=[works, "STEP_FAILED"],
                start_to_close_timeout=self.step,
            )
