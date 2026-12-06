"""Example owner (#407): one entry per Document, such as a search index, built as a Temporal
workflow that pulls from the platform. Copy it and replace `Index` and `embed` with your own.

The workflow pulls, runs each removal and write as its own activity and pulls again; several
workers may run it at once (#325 E3). Temporal's retry is the fast path; the platform's hand-over
again is the backstop (B4).
"""

import asyncio
import time
from dataclasses import dataclass
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from kp_sdk.handoff import Handoff, Kind, Work

PIPELINE = "embed-v1"  # bump it with a change to your processing, deploy, then declare redo_all
TAKE = 20  # Documents per pull
ROUNDS = 500  # pulls before continue-as-new, to keep the history short
IDLE = timedelta(seconds=5)
STEP = timedelta(minutes=5)


@dataclass(frozen=True)
class Entry:
    resource_id: str
    canonical_revision_id: str
    pipeline: str
    vector: list[float]


class Index:
    """Stand-in for your own store."""

    def __init__(self) -> None:
        self.entries: dict[str, Entry] = {}
        self.removed_at: dict[tuple[str, str], float] = {}
        self.reads = 0

    def get(self, uid: str) -> Entry | None:
        self.reads += 1
        return self.entries.get(uid)

    def put(self, uid: str, entry: Entry, taken_at: float) -> bool:
        """False when the Document was removed after it was handed over: a late write never
        brings a removed Document back. Your database does this check in the write itself."""
        if self.removed_at.get((uid, entry.resource_id), 0.0) > taken_at:
            return False
        self.entries[uid] = entry
        return True

    def delete(self, uid: str, resource_id: str) -> None:
        held = self.entries.get(uid)
        if held and held.resource_id == resource_id:  # a move leaves the new Resource's entry
            del self.entries[uid]
        self.removed_at[(uid, resource_id)] = time.time()


def embed(text: str) -> list[float]:
    """Stand-in for the costly step."""
    return [float(len(text))]


class IndexActivities:
    def __init__(self, handoff: Handoff, index: Index, pipeline: str = PIPELINE) -> None:
        self.handoff, self.index, self.pipeline = handoff, index, pipeline

    @activity.defn
    async def take(self) -> list[Work]:
        return await self.handoff.take(TAKE)

    @activity.defn
    async def write(self, work: Work, taken_at: float) -> None:
        assert work.canonical_revision_id is not None
        held = self.index.get(work.uid)
        mine = (work.resource_id, work.canonical_revision_id, self.pipeline)
        if held and (held.resource_id, held.canonical_revision_id, held.pipeline) == mine:
            await self.handoff.done([work])  # handed over again: one read, no costly work (A2)
            return
        served = await self.handoff.content(work.uid, work.canonical_revision_id)
        entry = Entry(
            work.resource_id, work.canonical_revision_id, self.pipeline, embed(served.body.decode())
        )
        if self.index.put(work.uid, entry, taken_at):
            await self.handoff.done([work])

    @activity.defn
    async def remove(self, work: Work) -> None:
        self.index.delete(work.uid, work.resource_id)
        await self.handoff.done([work])  # every copy you hold is cleared (C0)

    @activity.defn
    async def give_up(self, work: Work, reason: str) -> None:
        await self.handoff.failed([work], reason)  # handed over again later (B6)

    def all(self) -> list:
        return [self.take, self.write, self.remove, self.give_up]


@workflow.defn
class IndexDocuments:
    @workflow.run
    async def run(self, until_idle: bool = False) -> None:
        """Pulls for good; with `until_idle`, returns once nothing is owed (a scheduled drain)."""
        for _ in range(ROUNDS):
            works = await workflow.execute_activity_method(
                IndexActivities.take, start_to_close_timeout=STEP
            )
            if not works:
                if until_idle:
                    return
                await workflow.sleep(IDLE)
                continue
            taken_at = workflow.now().timestamp()
            removals = [w for w in works if w.kind == Kind.REMOVAL]
            await asyncio.gather(*(self._step(IndexActivities.remove, w) for w in removals))
            writes = [w for w in works if w.kind != Kind.REMOVAL]
            await asyncio.gather(*(self._step(IndexActivities.write, w, taken_at) for w in writes))
        workflow.continue_as_new(until_idle)

    async def _step(self, step, work: Work, *args: object) -> None:
        try:
            await workflow.execute_activity_method(
                step,
                args=[work, *args],
                start_to_close_timeout=STEP,
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
        except ActivityError:  # Temporal's retries are spent; the platform takes over
            await workflow.execute_activity_method(
                IndexActivities.give_up, args=[work, "STEP_FAILED"], start_to_close_timeout=STEP
            )
