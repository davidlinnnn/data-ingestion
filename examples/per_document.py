"""Example owner (#407): one entry per Document, such as a search index, built as a Temporal
workflow that pulls from the platform. Copy it and replace `Index` and `embed` with your own.

The workflow pulls, runs each removal and write as its own activity and pulls again; several
workers may run it at once (#325 E3). Temporal's retry is the fast path; a new offer
from the platform is the backstop (B4).
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from kp_sdk.handoff import Handoff, Kind, Work

PIPELINE = "embed-v1"  # bump it with a change to your processing, deploy, then declare redo_all
TAKE = 20  # Documents per pull


@dataclass(frozen=True)
class IndexRun:
    """The workflow's one input: workflow code reads no module state a later build could change."""

    until_idle: bool = False  # return once nothing is owed (a scheduled drain)
    rounds: int = 500  # pulls before continue-as-new, to keep the history short
    idle: float = 5.0  # seconds between pulls when nothing came
    step: float = 300.0  # seconds an activity may run


@dataclass(frozen=True)
class Pulled:
    works: list[Work]
    at: float  # by the store's clock, read before the pull, so a later removal is later


@dataclass(frozen=True)
class Entry:
    resource_id: str
    canonical_revision_id: str
    pipeline: str
    vector: list[float]


class Index:
    """Stand-in for your own store."""

    def __init__(self, now: Callable[[], float] = time.time) -> None:
        self.now = now  # your database's clock: the one both times below are read from
        self.entries: dict[str, Entry] = {}
        self.removed_at: dict[tuple[str, str], float] = {}
        self.reads = 0

    def get(self, uid: str) -> Entry | None:
        self.reads += 1
        return self.entries.get(uid)

    def put(self, uid: str, entry: Entry, taken_at: float) -> bool:
        """False when the Document was removed after it was offered: a late write never
        brings a removed Document back. Your database does this check in the write itself."""
        if self.removed_at.get((uid, entry.resource_id), 0.0) > taken_at:
            return False
        self.entries[uid] = entry
        return True

    def delete(self, uid: str, resource_id: str) -> None:
        held = self.entries.get(uid)
        if held and held.resource_id == resource_id:  # a move leaves the new Resource's entry
            del self.entries[uid]
        self.removed_at[(uid, resource_id)] = self.now()


def embed(text: str) -> list[float]:
    """Stand-in for the costly step."""
    return [float(len(text))]


class IndexActivities:
    def __init__(self, handoff: Handoff, index: Index, pipeline: str = PIPELINE) -> None:
        self.handoff, self.index, self.pipeline = handoff, index, pipeline

    @activity.defn
    async def take(self) -> Pulled:
        at = self.index.now()
        return Pulled(await self.handoff.take(TAKE), at)

    @activity.defn
    async def write(self, work: Work, taken_at: float) -> None:
        assert work.canonical_revision_id is not None
        held = self.index.get(work.uid)
        mine = (work.resource_id, work.canonical_revision_id, self.pipeline)
        if held and (held.resource_id, held.canonical_revision_id, held.pipeline) == mine:
            await self.handoff.done([work])  # offered again: one read, no costly work (A2)
            return
        served = await self.handoff.content(work.uid, work.canonical_revision_id)
        vector = await asyncio.to_thread(embed, served.body.decode())  # off the event loop
        entry = Entry(work.resource_id, work.canonical_revision_id, self.pipeline, vector)
        if self.index.put(work.uid, entry, taken_at):
            await self.handoff.done([work])

    @activity.defn
    async def remove(self, work: Work) -> None:
        self.index.delete(work.uid, work.resource_id)
        await self.handoff.done([work])  # every copy you hold is cleared (C0)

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
            pulled = await workflow.execute_activity_method(
                IndexActivities.take, start_to_close_timeout=self.step
            )
            if not pulled.works:
                if run.until_idle:
                    return
                await workflow.sleep(run.idle)
                continue
            removals = [w for w in pulled.works if w.kind == Kind.REMOVAL]
            await asyncio.gather(*(self._step(IndexActivities.remove, w) for w in removals))
            writes = [w for w in pulled.works if w.kind != Kind.REMOVAL]
            await asyncio.gather(*(self._step(IndexActivities.write, w, pulled.at) for w in writes))
        workflow.continue_as_new(run)

    async def _step(self, step, work: Work, *args: object) -> None:
        try:
            await workflow.execute_activity_method(
                step,
                args=[work, *args],
                start_to_close_timeout=self.step,
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
        except ActivityError:  # Temporal's retries are spent; the platform takes over
            await workflow.execute_activity_method(
                IndexActivities.give_up,
                args=[work, "STEP_FAILED"],
                start_to_close_timeout=self.step,
            )
