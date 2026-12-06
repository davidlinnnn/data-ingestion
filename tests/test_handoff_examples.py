"""The two example owners of #407 as Temporal workflows against the in-memory platform. Both use
the SDK unchanged: changing the unit (a Document, a Resource) or the batch's size and timing is
a change to the owner's workflow only."""

import asyncio
import re
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from temporalio.client import Client
from temporalio.worker import Worker

from examples.per_document import Index, IndexActivities, IndexDocuments, IndexRun
from examples.per_resource import (
    Batching,
    GenerateWiki,
    Taken,
    Wiki,
    WikiActivities,
    WikiRun,
)
from kp_sdk.fake_platform import FakePlatform
from kp_sdk.handoff import Kind, Work
from tests.test_handoff import RETRY, WAIT, Clock

pytestmark = pytest.mark.network
LIMIT = 60  # seconds for any workflow to finish: a stuck workflow task hangs, not fails


def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, retry=RETRY, now=clock)


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(LIMIT):
        while not condition():
            await asyncio.sleep(0.05)


# One entry per Document


async def index_documents(client: Client, activities: IndexActivities) -> None:
    queue = uuid.uuid4().hex
    async with Worker(
        client, task_queue=queue, workflows=[IndexDocuments], activities=activities.activities()
    ):
        handle = await client.start_workflow(
            IndexDocuments.run, IndexRun(until_idle=True), id=queue, task_queue=queue
        )
        await asyncio.wait_for(handle.result(), LIMIT)


async def test_the_per_document_owner_writes_reports_and_writes_the_next_revision(client):
    fake, index = platform(Clock()), Index()
    fake.publish("d1", "r1", "crv-1", b"one")
    fake.publish("d2", "r1", "crv-1", b"three")
    await index_documents(client, IndexActivities(fake, index))
    assert {uid: e.canonical_revision_id for uid, e in index.entries.items()} == {
        "d1": "crv-1",
        "d2": "crv-1",
    }
    assert fake.status("d1", "r1").state == fake.status("d2", "r1").state == "done"
    assert await fake.take() == []

    fake.publish("d1", "r1", "crv-2", b"four")
    fake.delete("d2")
    await index_documents(client, IndexActivities(fake, index))
    assert {uid: e.vector for uid, e in index.entries.items()} == {"d1": [4.0]}
    assert fake.status("d2", "r1").state == "removed"


class Reads(FakePlatform):
    """Counts content reads; the first `done` is lost, as when the worker dies before it."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, retry=RETRY, now=clock)
        self.content_reads, self.lose = 0, 1

    async def content(self, uid: str, canonical_revision_id: str):
        self.content_reads += 1
        return await super().content(uid, canonical_revision_id)

    async def done(self, works: Sequence[Work]) -> None:
        if self.lose:
            self.lose -= 1
            raise ConnectionError("the worker died before the report")
        await super().done(works)


async def test_a_document_offered_again_costs_one_read_of_the_owners_store():
    clock = Clock()
    fake, index = Reads(clock), Index()
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one")
    [work] = await fake.take()
    with pytest.raises(ConnectionError):
        await owner.write(work)
    clock.now += WAIT
    [again] = await fake.take()
    assert again == work
    reads = index.reads
    await owner.write(again)
    assert (index.reads - reads, fake.content_reads) == (1, 1)
    assert fake.status("d1", "r1").state == "done"


async def test_a_redo_is_not_skipped_though_the_store_holds_that_revision():
    fake, index = Reads(Clock()), Index()
    fake.lose = 0
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one")
    await owner.write((await fake.take())[0])
    fake.redo_all()
    [work] = await fake.take()
    assert work.kind == Kind.REDO
    await owner.write(work)
    assert fake.content_reads == 2 and await fake.take() == []


async def test_a_write_that_arrives_after_the_removal_does_not_bring_the_document_back():
    clock = Clock()
    fake, index = platform(clock), Index()
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one")
    [update] = await owner.take()
    fake.delete("d1")
    [removal] = await owner.take()  # not behind the update in hand (D3)
    await owner.remove(removal)
    await owner.write(update)  # the slow write comes last: confirm turns it away
    assert index.entries == {} and fake.status("d1", "r1").state == "removed"


# Wiki pages per Resource


async def generate_wiki(
    client: Client, activities: WikiActivities, batching: Batching, meanwhile=None
) -> None:
    queue = uuid.uuid4().hex
    async with Worker(
        client, task_queue=queue, workflows=[GenerateWiki], activities=activities.activities()
    ):
        handle = await client.start_workflow(
            GenerateWiki.run, WikiRun(batching, until_idle=True), id=queue, task_queue=queue
        )
        if meanwhile:
            await meanwhile()
        await asyncio.wait_for(handle.result(), LIMIT)


BATCHINGS = [
    Batching(size=3, window=600, poll=0.1),  # a run per three Documents
    Batching(size=100, window=0.5, poll=0.1),  # a run per half second
]


@pytest.mark.parametrize("batching", BATCHINGS, ids=["by-count", "by-time"])
async def test_a_resource_run_reports_together_and_a_failed_revision_keeps_its_old_content(
    client, batching
):
    clock = Clock()
    fake, wiki = platform(clock), Wiki()
    for uid in ("d1", "d2", "d3"):
        fake.publish(uid, "r1", "crv-1", f"{uid} first".encode())
    await generate_wiki(client, WikiActivities(fake, wiki), batching)
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first\nd3 first"

    fake.publish("d1", "r1", "crv-2", b"d1 second")
    fake.publish("d2", "r1", "crv-2", b"\xff unreadable")
    fake.publish("d4", "r1", "crv-1", b"d4 first")
    await generate_wiki(client, WikiActivities(fake, wiki), batching)
    assert wiki.pages[("r1", "overview")] == "d1 second\nd2 first\nd3 first\nd4 first"
    states = {uid: fake.status(uid, "r1").state for uid in ("d1", "d2", "d3", "d4")}
    assert states == {"d1": "done", "d2": "failed", "d3": "done", "d4": "done"}
    assert await fake.take() == []
    clock.now += RETRY
    assert [(w.uid, w.canonical_revision_id) for w in await fake.take()] == [("d2", "crv-2")]


async def test_a_removal_during_batching_is_handled_at_once_and_stays_off_the_page(client):
    clock = Clock()
    fake, wiki = platform(clock), Wiki()
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")

    async def remove_while_waiting() -> None:
        await until(lambda: fake.status("d1", "r1").state == "processing")  # in the batch
        fake.delete("d1")
        await until(lambda: fake.status("d1", "r1").state == "removed")
        assert fake.status("d2", "r1").state == "processing"  # its batch is still waiting

    await generate_wiki(
        client,
        WikiActivities(fake, wiki),
        Batching(size=10, window=3, poll=0.1),
        meanwhile=remove_while_waiting,
    )
    assert wiki.pages[("r1", "overview")] == "d2 first"
    assert fake.status("d2", "r1").state == "done"
    assert fake.status("d1", "r1").state == "removed"


class Gated(FakePlatform):
    """Holds the first `confirm` until the test opens the gate: a generation still running."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, retry=RETRY, now=clock)
        self.entered, self.gate = asyncio.Event(), asyncio.Event()

    async def confirm(self, works: Sequence[Work]):
        if not self.entered.is_set():
            self.entered.set()
            await self.gate.wait()
        return await super().confirm(works)


async def test_a_removal_waits_for_the_running_generation_so_its_pages_cannot_bring_it_back(
    client,
):
    fake, wiki = Gated(Clock()), Wiki()
    fake.entered.set()  # the first round runs freely
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    batching = Batching(size=2, window=600, poll=0.1)
    await generate_wiki(client, WikiActivities(fake, wiki), batching)
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first"

    fake.entered.clear()
    fake.publish("d2", "r1", "crv-2", b"d2 second")
    fake.publish("d3", "r1", "crv-1", b"d3 first")

    async def remove_while_generating() -> None:
        await asyncio.wait_for(fake.entered.wait(), LIMIT)  # its pages hold d1's old text
        fake.delete("d1")
        await until(lambda: fake.status("d1", "r1").state in ("processing", "removed"))
        await asyncio.sleep(0.5)  # time enough for an unordered removal to finish
        assert fake.status("d1", "r1").state != "removed"
        fake.gate.set()

    await generate_wiki(
        client, WikiActivities(fake, wiki), batching, meanwhile=remove_while_generating
    )
    assert wiki.pages[("r1", "overview")] == "d2 second\nd3 first"
    assert fake.status("d1", "r1").state == "removed"


async def test_a_batch_that_finishes_after_a_removal_does_not_put_the_document_back():
    clock = Clock()
    fake, wiki = platform(clock), Wiki()
    owner = WikiActivities(fake, wiki)
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    taken = await owner.take()
    fake.delete("d1")
    await owner.remove((await owner.take())[0])
    await owner.generate("r1", [Taken(w, 0.0) for w in taken])
    assert wiki.entries == {} and wiki.pages[("r1", "overview")] == ""
    assert fake.status("d1", "r1").state == "removed"


GUIDE = Path(__file__).parents[1] / "docs/design/knowledge-platform-projection-owner-guide.md"
RUN = [
    Path(__file__).parents[1] / p for p in ("examples/per_document.py", "examples/per_resource.py")
]


def test_the_start_guides_code_is_the_code_ci_runs():
    blocks = re.findall(r"^```python\n(.*?)^```$", GUIDE.read_text(), re.MULTILINE | re.DOTALL)
    sources = [p.read_text() for p in [*RUN, Path(__file__)]]
    assert len(blocks) == 3
    assert [b for b in blocks if not any(b in s for s in sources)] == []
