"""Example owner (#407): Wiki pages per Resource, generated from a batch of its Documents, as a
Temporal workflow. Copy it and replace `Wiki` and `summarize` with your own.

The workflow keeps each Resource's Documents waiting until `Batching.size` of them have come or
the first has waited `Batching.window` seconds, then generates that Resource's pages in one
activity and reports the run's Documents together at its end (#325 D1, D1′). A removal is
handled at once, never behind a batch (D3). The wait configured for the projection must cover
`window` plus the generation time, or the batch reports `working`.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from kp_sdk import PlatformError
    from kp_sdk.handoff import Handoff, Kind, Progress, Work

PIPELINE = "wiki-v1"  # bump it with a change to your generation, deploy, then declare redo_all
TAKE = 50


@dataclass(frozen=True)
class Batching:
    size: int = 20  # Documents of one Resource that start a run
    window: float = 300.0  # seconds the first waiting Document may wait
    poll: float = 5.0  # seconds between pulls when nothing came


@dataclass(frozen=True)
class Pulled:
    works: list[Work]
    at: float  # by the store's clock, read before the pull, so a later removal is later


@dataclass(frozen=True)
class Taken:
    work: Work
    at: float  # Pulled.at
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
    pipeline: str
    text: str


class Wiki:
    """Stand-in for your own store: what each Document gave, and the pages made from it."""

    def __init__(self, now: Callable[[], float] = time.time) -> None:
        self.now = now  # your database's clock: the one both times below are read from
        self.entries: dict[tuple[str, str], Entry] = {}  # (resource_id, uid)
        self.pages: dict[tuple[str, str], str] = {}  # (resource_id, page name)
        self.removed_at: dict[tuple[str, str], float] = {}

    def publish(self, resource_id: str, new: dict[str, tuple[Entry, float]]) -> set[str]:
        """Writes the entries and regenerates the Resource's pages; returns the uids written. A
        Document removed after it was offered is left out (D2). Entries not in `new`, a
        failed new revision's among them, keep their old content."""
        written = set()
        for uid, (entry, taken_at) in new.items():
            if self.removed_at.get((resource_id, uid), 0.0) <= taken_at:
                self.entries[(resource_id, uid)] = entry
                written.add(uid)
        self._pages(resource_id)
        return written

    def remove(self, resource_id: str, uid: str) -> None:
        self.entries.pop((resource_id, uid), None)
        self.removed_at[(resource_id, uid)] = self.now()
        self._pages(resource_id)

    def _pages(self, resource_id: str) -> None:
        texts = [e.text for (r, _), e in sorted(self.entries.items()) if r == resource_id]
        self.pages[(resource_id, "overview")] = "\n".join(t.splitlines()[0] for t in texts if t)
        self.pages[(resource_id, "full")] = "\n\n".join(texts)


def summarize(body: bytes) -> str:
    """Stand-in for the costly step. Raises UnicodeDecodeError on a body it cannot read."""
    return body.decode()


class WikiActivities:
    def __init__(self, handoff: Handoff, wiki: Wiki, pipeline: str = PIPELINE) -> None:
        self.handoff, self.wiki, self.pipeline = handoff, wiki, pipeline

    @activity.defn
    async def take(self) -> Pulled:
        at = self.wiki.now()
        return Pulled(await self.handoff.take(TAKE), at)

    @activity.defn
    async def remove(self, work: Work) -> None:
        self.wiki.remove(work.resource_id, work.uid)
        await self.handoff.done([work])  # every copy you hold is cleared (C0)

    @activity.defn
    async def generate(self, resource_id: str, batch: list[Taken]) -> None:
        works = [t.work for t in batch]
        new: dict[str, tuple[Entry, float]] = {}
        unreadable, missing = [], []
        for count, t in enumerate(batch):
            await self.handoff.working(works, "generate", Progress(count, len(batch), "documents"))
            revision = t.work.canonical_revision_id
            assert revision is not None
            held = self.wiki.entries.get((resource_id, t.work.uid))
            if held and (held.canonical_revision_id, held.pipeline) == (revision, self.pipeline):
                new[t.work.uid] = (held, t.at)  # offered again: no costly work (A2)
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
            new[t.work.uid] = (Entry(revision, self.pipeline, text), t.at)
        written = self.wiki.publish(resource_id, new)
        # Only what the published pages reflect is acknowledged (D1′).
        await self.handoff.done([w for w in works if w.uid in written])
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
        for _ in range(run.rounds):
            pulled = await workflow.execute_activity_method(
                WikiActivities.take, start_to_close_timeout=self.step
            )
            now = workflow.now().timestamp()
            for work in pulled.works:
                queue = queues.setdefault(work.resource_id, [])
                queue[:] = [t for t in queue if t.work.uid != work.uid]
                if work.kind == Kind.REMOVAL:  # at once, never behind a batch (D3)
                    step = self._step(WikiActivities.remove, [work], [work])
                    running.add(asyncio.create_task(step))
                else:
                    queue.append(Taken(work, pulled.at, now))
                if not queue:
                    del queues[work.resource_id]
            for resource_id, queue in list(queues.items()):
                if len(queue) >= batching.size or now - queue[0].queued >= batching.window:
                    del queues[resource_id]
                    step = self._step(
                        WikiActivities.generate, [resource_id, queue], [t.work for t in queue]
                    )
                    running.add(asyncio.create_task(step))
            running = {task for task in running if not task.done()}
            if not pulled.works:
                if run.until_idle and not queues and not running:
                    return
                await workflow.sleep(batching.poll)
        await asyncio.gather(*running)
        waiting = [t for q in queues.values() for t in q]
        workflow.continue_as_new(WikiRun(batching, run.until_idle, run.rounds, run.step, waiting))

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
