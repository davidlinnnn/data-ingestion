"""The two example owners of #407 as Temporal workflows, against the in-memory platform and, for
their main runs, against the real api (#413). Both use the SDK unchanged: changing the unit (a
Document, a Resource) or the batch's size and timing is a change to the owner's workflow only.
The runs that need the fake's clock or a fake that misbehaves run on the fake alone."""

import asyncio
import logging
import os
import re
import shutil
import signal
import threading
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from temporalio import activity, workflow
from temporalio.api.enums.v1 import TimeoutType, WorkflowTaskFailedCause
from temporalio.api.failure.v1 import Failure
from temporalio.client import Client, WorkflowFailureError, WorkflowHandle, WorkflowHistory
from temporalio.common import RetryPolicy
from temporalio.converter import DefaultFailureConverter, default
from temporalio.exceptions import ApplicationError, CancelledError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import (
    ActivityInboundInterceptor,
    ActivityOutboundInterceptor,
    Interceptor,
    Replayer,
    UnsandboxedWorkflowRunner,
    Worker,
)
from temporalio.workflow import NondeterminismError

import examples.per_resource
from examples.failures import run_in_thread, without_message
from examples.per_document import (
    Entry,
    Index,
    IndexActivities,
    IndexDocuments,
    IndexRun,
    embed,
    read_platform,
)
from examples.per_resource import (
    Batching,
    GenerateWiki,
    Taken,
    Wiki,
    WikiActivities,
    WikiRun,
)
from examples.per_resource import Entry as WikiEntry
from examples.worker import serve
from kp_sdk import PlatformError
from kp_sdk.fake_platform import FakePlatform, Row
from kp_sdk.handoff import Answer, Confirmation, Kind, Refused, Work
from tests.handoff_sides import REMOVAL_WAIT, RETRY, WAIT, WINDOW, ApiSource, Clock

pytestmark = pytest.mark.network
LIMIT = 60  # seconds for any workflow to finish: a stuck workflow task hangs, not fails
RETRY_AFTER = 0.2  # these runs' retry interval: the examples' own waits out a write window


def platform(clock: Clock) -> FakePlatform:
    return FakePlatform(wait=WAIT, now=clock)


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(LIMIT):
        while not condition():
            await asyncio.sleep(0.05)


# One entry per Document


async def index_documents(
    client: Client, activities: IndexActivities, meanwhile=None, interceptors=(), **run
) -> WorkflowHandle:
    queue = uuid.uuid4().hex
    run.setdefault("retry_after", RETRY_AFTER)
    async with Worker(
        client,
        task_queue=queue,
        workflows=[IndexDocuments],
        activities=activities.activities(),
        interceptors=interceptors,
    ):
        handle = await client.start_workflow(
            IndexDocuments.run, IndexRun(until_idle=True, **run), id=queue, task_queue=queue
        )
        if meanwhile:
            await meanwhile()
        await asyncio.wait_for(handle.result(), LIMIT)
    return handle


CANARY = "CANARY4e1b"  # ASCII: the history's payloads are JSON bytes, which a search reads as is
MARK = "doc-UIDMARK"  # the positive control: an identifier the history must hold
MARKED = {
    "title": f"T-{CANARY}",
    "source_url": f"https://km/{CANARY}",
    "metadata": {"km": {"folder": CANARY}},
}


async def recorded(handle: WorkflowHandle) -> tuple[bytes, list]:
    """The workflow's history as its events' bytes (payloads included as they are), and the
    events."""
    events = (await handle.fetch_history()).events
    return b"".join(e.SerializeToString() for e in events), list(events)


def logged(caplog) -> str:
    return "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)


def lines(caplog, start: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage().startswith(start)]


def assert_failed_by_name(caplog, events: list, error: str, where: str) -> None:
    """The step's failure left by its class name: the history's last failure is the name with no
    cause, and each of temporalio's own lines raises it; the owner logs once per attempt, at
    WARNING, where it failed, with the activity's identifiers; no line holds the canary."""
    failures = [
        e.activity_task_failed_event_attributes.failure
        for e in events
        if e.HasField("activity_task_failed_event_attributes")
    ]
    assert failures and failures[-1].message == error
    assert not failures[-1].HasField("cause")
    completing, own = lines(caplog, "Completing activity as failed"), lines(caplog, "step failed:")
    raised = f"ApplicationError: {error}: {error}"  # its type, then its message
    assert completing and all(raised in (r.exc_text or "") for r in completing)
    assert len(own) == len(completing)  # once per attempt: a retry that then succeeds leaves no
    assert {r.levelname for r in own} == {"WARNING"}  # ERROR
    assert all("'activity_id'" in r.getMessage() for r in own)
    text = logged(caplog)
    assert CANARY not in text
    assert re.search(rf"line \d+, in {where}\b", text), text


async def test_the_per_document_owner_keeps_title_and_source_url_and_its_history_none_of_them(
    client, handoff, source, caplog
):
    """#443: the fields are read in the `write` activity and stored; no workflow input, activity
    input or result carries them, no log line either, and a removal clears them."""
    caplog.set_level(logging.DEBUG)
    index = Index()
    await source.publish(MARK, "r1", "crv-1", b"one", **MARKED)
    seen, _ = await recorded(await index_documents(client, IndexActivities(handoff, index)))
    entry = index.entries[MARK]
    assert (entry.title, entry.source_url) == (MARKED["title"], MARKED["source_url"])
    assert CANARY not in repr(entry)
    assert MARK.encode() in seen and CANARY.encode() not in seen
    assert caplog.records and CANARY not in logged(caplog)
    logging.getLogger("examples").info("leak %s", entry.title)  # the control
    assert CANARY in logged(caplog)

    await source.delete(MARK)
    await index_documents(client, IndexActivities(handoff, index))
    assert index.entries == {}


class Breaking(Index):
    """A store whose call `at` fails with an error that quotes a title, as a database's may."""

    def __init__(self, at: str) -> None:
        super().__init__()
        self.at = at

    def broken(self, name: str) -> None:
        if name == self.at:
            raise RuntimeError(f"duplicate key (title)=(T-{CANARY})")

    def get(self, uid: str) -> Entry | None:
        self.broken("get")
        return super().get(uid)

    def put(self, uid: str, entry: Entry, confirmed: Confirmation) -> bool:
        self.broken("put")
        return super().put(uid, entry, confirmed)

    def delete(self, uid: str, resource_id: str, confirmed: Confirmation) -> bool:
        self.broken("delete")
        return super().delete(uid, resource_id, confirmed)


class Failures(FakePlatform):
    """Records each `failed` report's reason; with `at` "read", its fields read fails with an
    error that quotes a title, with "content" its content read with one that quotes the text (no
    client of ours does; another one may)."""

    def __init__(self, at: str) -> None:
        super().__init__(wait=WAIT, now=Clock())
        self.reasons: list[str] = []
        self.at = at

    async def document_fields(self, uid: str):
        if self.at == "read":
            raise ValueError(f"unexpected title T-{CANARY}")
        return await super().document_fields(uid)

    async def content(self, uid: str, canonical_revision_id: str):
        if self.at == "content":
            raise ValueError(f"unexpected text d1 {CANARY}")
        return await super().content(uid, canonical_revision_id)

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        if self.at == "render-again" and "d2" in [w.uid for w in works]:
            self.at = ""
            self.delete("d2")  # d2 is not let through (a later revision would be: #520)
        return await super().confirm(works)

    async def failed(self, works: Sequence[Work], reason: str) -> list[Refused]:
        if works:
            self.reasons.append(reason)
        return await super().failed(works, reason)


@pytest.mark.parametrize("at", ["get", "put", "delete", "read"])
async def test_a_step_that_fails_puts_none_of_the_three_in_the_history_the_logs_or_the_report(
    client, caplog, at
):
    """#443: an activity's failure is recorded in the history with its message, and temporalio
    logs it; a store's or a read's error, which quotes a title, reaches neither but by its class
    name. The owner's own log line says where it failed: function and line, no message."""
    caplog.set_level(logging.DEBUG)
    fake, index = Failures(at), Breaking(at)
    fake.publish(MARK, "r1", "crv-1", b"one", **MARKED)
    if at == "delete":  # written first, then removed
        index.at = ""
        await index_documents(client, IndexActivities(fake, index))
        index.at = at
        fake.delete(MARK)
    seen, events = await recorded(await index_documents(client, IndexActivities(fake, index)))
    error = "ValueError" if at == "read" else "RuntimeError"
    assert error.encode() in seen  # the failure is recorded: the search can see it
    assert MARK.encode() in seen and CANARY.encode() not in seen
    assert fake.reasons == ["STEP_FAILED"]
    assert_failed_by_name(caplog, events, error, "document_fields" if at == "read" else "broken")


class LogDown(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage().startswith("step failed:"):
            raise RuntimeError("the log is down")
        return True


@pytest.mark.parametrize("at", ["put", "read", "content"])
async def test_a_failure_while_logging_one_chains_nothing_of_it(client, caplog, monkeypatch, at):
    """The owner logs the failure out of the `except` block: a log that fails then raises its own
    error, with nothing of the step's chained to it."""
    caplog.set_level(logging.DEBUG)
    down = LogDown()
    activity.logger.base_logger.addFilter(down)
    try:
        fake = Failures(at)
        fake.publish(MARK, "r1", "crv-1", f"d1 {CANARY}".encode(), **MARKED)
        if at == "content":
            handle = await generate_wiki(client, WikiActivities(fake, Wiki()), BATCHINGS[1])
        else:
            handle = await index_documents(client, IndexActivities(fake, Breaking(at)))
    finally:
        activity.logger.base_logger.removeFilter(down)
    seen, events = await every_run(client, handle)
    assert b"the log is down" in seen and CANARY.encode() not in seen
    assert fake.reasons == ["STEP_FAILED"]
    assert lines(caplog, "Completing activity as failed") and CANARY not in logged(caplog)


async def unavailable():
    raise PlatformError(503, "STORAGE_UNAVAILABLE", "Storage did not answer.", None)


async def unparsable():
    raise ValueError("unparsable")


async def content_fails():
    fake = Failures("content")
    fake.publish("d1", "r1", "crv-1", b"one")
    await WikiActivities(fake, Wiki()).generate("r1", [Taken(w, 0.0) for w in await fake.take()])


STEPS_AFTER_A_BLOCK = {
    "run_in_thread": lambda: run_in_thread(lambda: 1 / 0),
    "read_platform-PlatformError": lambda: read_platform(unavailable),
    "read_platform-other": lambda: read_platform(unparsable),
    "per_resource-content": content_fails,
}


@pytest.mark.parametrize("step", STEPS_AFTER_A_BLOCK)
async def test_a_failure_raised_in_the_callers_own_except_block_chains_nothing_of_it(caplog, step):
    """A copy may call the helper while its own `except` handles an error that quotes content:
    the failure temporalio records has no cause, and what its log line prints holds none of it."""
    caplog.set_level(logging.DEBUG)
    try:
        raise ValueError(f"cannot parse {CANARY}")
    except ValueError:
        with pytest.raises(ApplicationError) as raised:
            await STEPS_AFTER_A_BLOCK[step]()
    failure = Failure()
    DefaultFailureConverter().to_failure(raised.value, default().payload_converter, failure)
    assert not failure.HasField("cause")
    assert CANARY not in "".join(traceback.format_exception(raised.value)) + logged(caplog)


def test_a_failure_outside_an_activity_is_logged_without_an_activitys_identifiers(caplog):
    caplog.set_level(logging.DEBUG)
    try:
        raise ValueError(f"text {CANARY}")
    except ValueError as error:
        failed = error
    assert without_message(failed).message == "ValueError"
    [own] = lines(caplog, "step failed:")
    assert own.levelname == "WARNING" and "activity_id" not in own.getMessage()
    assert CANARY not in logged(caplog)


async def test_a_cancelled_thread_call_is_cancelled_not_wrapped():
    release = threading.Event()
    call = asyncio.create_task(run_in_thread(lambda: release.wait(5)))
    await asyncio.sleep(0.05)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    release.set()


async def test_the_per_document_owner_writes_reports_and_writes_the_next_revision(
    client, handoff, source
):
    index = Index()
    await source.publish("d1", "r1", "crv-1", b"one")
    await source.publish("d2", "r1", "crv-1", b"three")
    await index_documents(client, IndexActivities(handoff, index))
    assert {uid: source.label(e.canonical_revision_id) for uid, e in index.entries.items()} == {
        "d1": "crv-1",
        "d2": "crv-1",
    }
    source.expect_fake_view("d1", "r1", "done")
    source.expect_fake_view("d2", "r1", "done")
    assert await handoff.take() == []

    await source.publish("d1", "r1", "crv-2", b"four")
    await source.delete("d2")
    await index_documents(client, IndexActivities(handoff, index))
    assert {uid: e.vector for uid, e in index.entries.items()} == {"d1": [4.0]}
    source.expect_fake_view("d2", "r1", "removed")
    assert await handoff.take() == []


async def test_the_per_document_owner_reports_a_failed_read_with_its_own_reason(
    client, handoff, source, clock
):
    """§7.4 Reports (#433): once Temporal's retries are spent, `give_up` reports the read's own
    reason, not STEP_FAILED. The api side reads no Source row: the reason it takes is pinned by
    tests/admission/test_handoff.py::test_a_failed_report_keeps_a_content_reads_own_reason."""
    await source.publish("d1", "r1", "crv-1", b"one")
    await source.lose("d1", "crv-1")
    await index_documents(client, IndexActivities(handoff, Index()))
    source.expect_fake_view("d1", "r1", Row("failed", reason="CONTENT_MISSING"))
    clock.now += RETRY
    assert source.owed(await handoff.take()) == [("d1", Kind.UPDATE, "crv-1")]


async def test_a_write_of_the_old_program_that_lands_after_the_redo_is_done_again(handoff, source):
    """#433: the old program's write lands with a late `done` after the Redo reached the record;
    the new program is offered a `redo`, not the revision its store already holds."""
    index = Index()
    await source.publish("d1", "r1", "crv-1", b"one")
    [old] = await handoff.take()
    [c] = await handoff.confirm([old])
    assert c.answer is Answer.WRITE
    await handoff.declare_redo(1)
    await source.walk()
    assert old.canonical_revision_id
    index.entries["d1"] = Entry("r1", old.canonical_revision_id, [-1.0])  # the old program's
    assert await handoff.done([old]) == []
    assert (await handoff.get_summary()).redo_pending == 1
    [new] = await handoff.take()
    await IndexActivities(handoff, index).write(new)
    assert index.entries["d1"].vector == embed("one")
    assert (await handoff.get_summary()).redo_pending == 0


async def test_after_a_reset_the_per_document_owner_asks_before_acknowledging_what_it_holds(
    handoff, source
):
    index = Index()
    owner = IndexActivities(handoff, index)
    await source.publish("d1", "r1", "crv-1", b"one")
    await owner.write((await handoff.take())[0])
    await handoff.declare_reset(1)
    [work] = await handoff.take()
    assert work.kind == Kind.BULK
    await owner.write(work)  # the index holds crv-1 already
    assert (await handoff.get_summary()).reset_pending == 0 and await handoff.take() == []


class Reads(FakePlatform):
    """Counts content reads; the first `done` is lost, as when the worker dies before it."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, now=clock)
        self.content_reads, self.fields_reads, self.dones_lost = 0, 0, 1

    async def content(self, uid: str, canonical_revision_id: str):
        self.content_reads += 1
        return await super().content(uid, canonical_revision_id)

    async def document_fields(self, uid: str):
        self.fields_reads += 1
        return await super().document_fields(uid)

    async def done(self, works: Sequence[Work]) -> list[Refused]:
        if self.dones_lost and works:
            self.dones_lost -= 1
            raise ConnectionError("the worker died before the report")
        return await super().done(works)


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
    fake.dones_lost = 0
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one")
    await owner.write((await fake.take())[0])
    await fake.declare_redo(1)
    [work] = await fake.take()
    assert work.kind == Kind.REDO
    await owner.write(work)
    assert fake.content_reads == 2 and await fake.take() == []


class Puts(Index):
    def __init__(self) -> None:
        super().__init__()
        self.puts = 0

    def put(self, uid: str, entry: Entry, confirmed: Confirmation) -> bool:
        self.puts += 1
        return super().put(uid, entry, confirmed)


async def held_after_a_reset(change: dict) -> tuple[Reads, Puts]:
    """d1 written with a title, then `change` declared alone, then a Reset: the `bulk` offer of
    the revision the store holds, written by the per-document owner."""
    fake, index = Reads(Clock()), Puts()
    fake.dones_lost = 0
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one", title="Travel")
    await owner.write((await fake.take())[0])
    if change:
        fake.redeclare("d1", **change)
    await fake.declare_reset(1)
    [work] = await fake.take()
    assert work.kind == Kind.BULK
    await owner.write(work)
    assert fake.status("d1", "r1").state == "done" and await fake.take() == []
    return fake, index


async def test_a_held_revision_with_the_same_title_and_source_url_is_acknowledged_unwritten():
    fake, index = await held_after_a_reset({})
    assert (fake.content_reads, fake.fields_reads, index.puts) == (1, 2, 1)


async def test_a_held_revision_whose_title_or_source_url_changed_writes_them_without_content():
    fake, index = await held_after_a_reset({"title": "Trips", "source_url": "https://km/1"})
    entry = index.entries["d1"]
    assert (entry.title, entry.source_url, entry.vector) == ("Trips", "https://km/1", embed("one"))
    assert (fake.content_reads, fake.fields_reads, index.puts) == (1, 2, 2)


async def test_a_write_that_arrives_after_the_removal_does_not_bring_the_document_back():
    clock = Clock()
    fake, index = platform(clock), Index()
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one")
    await owner.write((await owner.take())[0])
    fake.publish("d1", "r1", "crv-2", b"two")
    [update] = await owner.take()
    fake.delete("d1")
    [removal] = await owner.take()  # not behind the update in hand (D3)
    await owner.remove(removal)
    # The slow write comes last. Its read of the deleted Document refuses, as the platform's
    # content read does too (§5.9); a write that read before the deletion is turned away by
    # confirm (tests/test_handoff.py: a removal does not wait for a document in hand).
    with pytest.raises(ApplicationError, match="410 DOCUMENT_DELETED"):
        await owner.write(update)
    assert index.entries == {} and fake.status("d1", "r1").state == "removed"


class Midway(FakePlatform):
    """Runs `meanwhile` once, after the next fields read has answered."""

    meanwhile: Callable[[], Awaitable[None]] | None = None

    async def document_fields(self, uid: str):
        fields = await super().document_fields(uid)
        if (run := self.meanwhile) is not None:
            self.meanwhile = None
            await run()
        return fields


async def test_a_write_whose_reads_came_before_the_removal_is_turned_away_by_confirm():
    clock = Clock()
    fake, index = Midway(wait=WAIT, now=clock), Puts()
    owner = IndexActivities(fake, index)
    fake.publish("d1", "r1", "crv-1", b"one")
    await owner.write((await owner.take())[0])
    fake.publish("d1", "r1", "crv-2", b"two")
    [update] = await owner.take()

    async def removed() -> None:
        fake.delete("d1")
        [removal] = await owner.take()
        await owner.remove(removal)

    fake.meanwhile = removed
    await owner.write(update)  # read both before the removal; confirm answers discard (F2)
    assert index.entries == {} and fake.status("d1", "r1").state == "removed"
    assert index.puts == 1  # the first write only: the store was not even asked


# Wiki pages per Resource


async def generate_wiki(
    client: Client,
    activities: WikiActivities,
    batching: Batching,
    meanwhile=None,
    interceptors=(),
    **run,
) -> WorkflowHandle:
    queue = uuid.uuid4().hex
    run.setdefault("retry_after", RETRY_AFTER)
    async with Worker(
        client,
        task_queue=queue,
        workflows=[GenerateWiki],
        activities=activities.activities(),
        interceptors=interceptors,
    ):
        handle = await client.start_workflow(
            GenerateWiki.run, WikiRun(batching, until_idle=True, **run), id=queue, task_queue=queue
        )
        if meanwhile:
            await meanwhile()
        await asyncio.wait_for(handle.result(), LIMIT)
    return handle


BATCHINGS = [
    Batching(size=3, window=600, poll=0.1),  # a run per three Documents
    Batching(size=100, window=0.5, poll=0.1),  # a run per half second
]


@pytest.mark.parametrize("batching", BATCHINGS, ids=["by-count", "by-time"])
async def test_a_resource_run_reports_together_and_a_failed_revision_keeps_its_old_content(
    client, handoff, source, clock, batching
):
    wiki = Wiki()
    for uid in ("d1", "d2", "d3"):
        await source.publish(uid, "r1", "crv-1", f"{uid} first".encode())
    await generate_wiki(client, WikiActivities(handoff, wiki), batching)
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first\nd3 first"

    await source.publish("d1", "r1", "crv-2", b"d1 second")
    await source.publish("d2", "r1", "crv-2", b"\xff unreadable")
    await source.publish("d4", "r1", "crv-1", b"d4 first")
    await generate_wiki(client, WikiActivities(handoff, wiki), batching)
    assert wiki.pages[("r1", "overview")] == "d1 second\nd2 first\nd3 first\nd4 first"
    source.expect_fake_view("d2", "r1", Row("failed", reason="UNREADABLE"))
    for uid in ("d1", "d3", "d4"):
        source.expect_fake_view(uid, "r1", "done")
    assert await handoff.take() == []
    clock.now += RETRY
    assert source.owed(await handoff.take()) == [("d2", Kind.UPDATE, "crv-2")]


async def histories(client: Client, handle: WorkflowHandle) -> list[WorkflowHistory]:
    """Every run of the chain from the first: a run that continues-as-new names the next."""
    run_id, chain = handle.first_execution_run_id, []
    while run_id:
        chain.append(await client.get_workflow_handle(handle.id, run_id=run_id).fetch_history())
        last = chain[-1].events[-1].workflow_execution_continued_as_new_event_attributes
        run_id = last.new_execution_run_id  # empty on the run that did not continue
    return chain


async def every_run(client: Client, handle: WorkflowHandle) -> tuple[bytes, list]:
    """`recorded` over every run of the chain: a failure may land in any of them."""
    events = [e for history in await histories(client, handle) for e in history.events]
    return b"".join(e.SerializeToString() for e in events), events


class BreakingWiki(Wiki):
    """A store, a page generator or a summarizer that fails at `at` with an error that quotes
    the content it was given, as a model's or a database's may."""

    def __init__(self, at: str) -> None:
        super().__init__()
        self.at = at

    def broken(self, name: str) -> None:
        if name == self.at:
            raise RuntimeError(f"cannot use the text 'd1 {CANARY}'")

    def held(self, resource_id: str) -> dict[str, WikiEntry]:
        self.broken("held")
        return super().held(resource_id)

    def publish(self, *args) -> bool:
        self.broken("publish")
        return super().publish(*args)

    def remove(self, *args) -> bool:
        self.broken("remove")
        return super().remove(*args)


STEPS = ["render", "summarize", "publish", "held", "content", "render-again"]
REMOVAL = ["remove", "remove-held", "remove-render"]  # the removal run's steps


@pytest.mark.parametrize("at", STEPS + REMOVAL)
async def test_a_resource_step_that_fails_puts_no_content_in_the_history_the_logs_or_the_report(
    client, caplog, monkeypatch, at
):
    """#459: as #443's test for the per-Document owner. The failure leaves the activity by its
    class name; the owner's own log line says where, with no message."""
    caplog.set_level(logging.DEBUG)
    fake, wiki = Failures(at), BreakingWiki(at)
    for name in ("render", "summarize"):
        call = getattr(examples.per_resource, name)

        def breaking(*args, _call=call, _name=name):
            if _name == "render" and set(args[0]) == {MARK}:  # the pages without d2
                wiki.broken("render-again")
            wiki.broken(_name)
            return _call(*args)

        monkeypatch.setattr(examples.per_resource, name, breaking)
    fake.publish(MARK, "r1", "crv-1", f"d1 {CANARY}".encode())
    if at == "render-again":  # the first confirm lets d1 through, not d2: a second render
        fake.publish("d2", "r1", "crv-1", b"d2 first")
    if at in REMOVAL:  # written first, then removed
        wiki.at = ""
        await generate_wiki(client, WikiActivities(fake, wiki), BATCHINGS[1])
        wiki.at = at.split("-")[-1]
        fake.delete(MARK)
    handle = await generate_wiki(client, WikiActivities(fake, wiki), BATCHINGS[1])
    seen, events = await every_run(client, handle)
    error = "ValueError" if at == "content" else "RuntimeError"
    assert error.encode() in seen  # the failure is recorded: the search can see it
    assert MARK.encode() in seen and CANARY.encode() not in seen
    assert fake.reasons == ["STEP_FAILED"]
    assert_failed_by_name(caplog, events, error, "content" if at == "content" else "broken")
    logging.getLogger("examples").info("leak %s", CANARY)  # the control: the search finds one
    assert CANARY in logged(caplog)


class Unavailable(FakePlatform):
    """Storage does not answer for d2's content, past the reader's retries."""

    async def content(self, uid: str, canonical_revision_id: str):
        if uid == "d2":
            raise PlatformError(503, "STORAGE_UNAVAILABLE", "Storage did not answer.", None)
        return await super().content(uid, canonical_revision_id)


async def test_a_resource_run_reports_a_failed_read_with_its_own_reason():
    """§7.4 Reports (#433): the read's own reason, whichever error it is."""
    fake, wiki = Unavailable(wait=WAIT, now=Clock()), Wiki()
    for uid in ("d1", "d2"):
        fake.publish(uid, "r1", "crv-1", uid.encode())
    await WikiActivities(fake, wiki).generate("r1", [Taken(w, 0.0) for w in await fake.take(2)])
    assert fake.status("d1", "r1") == Row("done")
    assert fake.status("d2", "r1") == Row("failed", reason="STORAGE_UNAVAILABLE")


async def test_a_resource_run_asks_first_for_what_it_holds():
    """A Reset offers again what the store holds; the run confirms it before `done`."""
    fake, wiki = platform(Clock()), Wiki()
    owner = WikiActivities(fake, wiki)
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    await owner.generate("r1", [Taken(w, 0.0) for w in await fake.take()])
    await fake.declare_reset(1)
    held = await fake.take()
    assert [w.kind for w in held] == [Kind.BULK]
    await owner.generate("r1", [Taken(w, 0.0) for w in held])
    assert (await fake.get_summary()).reset_pending == 0 and await fake.take() == []


class Late(FakePlatform):
    """`lag` seconds pass between `confirm` and the store write: all but half a second of the
    write's time unless a test sets it."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, write_within=WINDOW, now=clock)
        self.clock, self.lag = clock, WINDOW - 0.5

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        confirmations = await super().confirm(works)
        self.clock.now += self.lag
        return confirmations


PASSED = Row("failed", reason="WRITE_WINDOW_PASSED")


async def test_a_write_with_less_than_a_second_left_is_abandoned_and_reported_failed():
    fake, index, wiki = Late(Clock()), Index(), Wiki()
    fake.publish("d1", "r1", "crv-1", b"one")
    await IndexActivities(fake, index).write((await fake.take())[0])
    assert index.entries == {} and fake.status("d1", "r1") == PASSED  # no done
    fake.clock.now += WAIT
    await WikiActivities(fake, wiki).generate("r1", [Taken(w, 0.0) for w in await fake.take()])
    assert wiki.entries == wiki.pages == {} and fake.status("d1", "r1") == PASSED


async def test_a_removal_with_less_than_a_second_left_is_abandoned_and_reported_failed():
    fake, index, wiki = Late(Clock()), Index(), Wiki()
    fake.lag = 0
    fake.publish("d1", "r1", "crv-1", b"one")
    fake.publish("d2", "r2", "crv-1", b"two")
    taken = {w.uid: w for w in await fake.take(2)}
    await IndexActivities(fake, index).write(taken["d1"])
    await WikiActivities(fake, wiki).generate("r2", [Taken(taken["d2"], 0.0)])
    fake.delete("d1")
    fake.delete("d2")
    fake.lag = WINDOW - 0.5
    removals = {w.uid: w for w in await fake.take(2)}
    await IndexActivities(fake, index).remove(removals["d1"])
    await WikiActivities(fake, wiki).remove(removals["d2"])
    assert "d1" in index.entries and ("r2", "d2") in wiki.entries
    assert fake.status("d1", "r1") == fake.status("d2", "r2") == PASSED


async def test_one_publish_keeps_the_shortest_deadline_of_its_confirmations():
    clock = Clock()
    fake, wiki = Late(clock), Wiki()
    fake.lag = 0
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    works = await fake.take(2)
    await fake.confirm([w for w in works if w.uid == "d1"])  # an earlier attempt let d1 through
    clock.now += WINDOW - 1.2  # d1 asks again with a second left, d2 with a whole window
    fake.lag = 0.5
    await WikiActivities(fake, wiki).generate("r1", [Taken(w, 0.0) for w in works])
    assert wiki.pages == {} and fake.status("d1", "r1") == fake.status("d2", "r1") == PASSED


class Queued(FakePlatform):
    """After it answers, the one executor thread is busy until the test lets it go, and the
    window passes meanwhile: the store write waits in the queue behind it."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, write_within=WINDOW, now=clock)
        self.clock, self.answered, self.go = clock, False, threading.Event()
        self.reports: list[str] = []

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        confirmations = await super().confirm(works)

        def busy() -> None:
            self.go.wait(LIMIT)
            self.clock.now += WINDOW

        asyncio.get_running_loop().run_in_executor(None, busy)
        self.answered = True
        return confirmations

    async def done(self, works: Sequence[Work]) -> list[Refused]:
        self.reports.append("done")
        return await super().done(works)

    async def failed(self, works: Sequence[Work], reason: str) -> list[Refused]:
        self.reports.append(reason)
        return await super().failed(works, reason)


async def test_a_write_queued_behind_a_busy_thread_past_its_window_is_abandoned():
    fake, index = Queued(Clock()), Index()
    fake.publish("d1", "r1", "crv-1", b"one")
    [work] = await fake.take()
    with ThreadPoolExecutor(1) as one:
        asyncio.get_running_loop().set_default_executor(one)
        writing = asyncio.create_task(IndexActivities(fake, index).write(work))
        await until(lambda: fake.answered)
        fake.go.set()
        await writing
    assert index.entries == {} and fake.reports == ["WRITE_WINDOW_PASSED"]
    assert fake.status("d1", "r1") == Row("waiting")  # the window ended first: the offer expired


def slow(clock: Clock, render: Callable) -> Callable:
    """Page generation that takes twice the write window."""

    def rendering(entries):
        clock.now += 2 * WINDOW
        return render(entries)

    return rendering


async def test_a_slow_render_does_not_eat_the_write_window_of_a_publish_or_a_removal(
    monkeypatch,
):
    clock = Clock()
    fake, wiki = FakePlatform(wait=WAIT, write_within=WINDOW, now=clock), Wiki()
    owner = WikiActivities(fake, wiki)
    monkeypatch.setattr(examples.per_resource, "render", slow(clock, examples.per_resource.render))
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    await owner.generate("r1", [Taken(w, 0.0) for w in await fake.take(2)])
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first"
    assert fake.status("d1", "r1").state == "done"
    fake.delete("d1")
    await owner.remove((await fake.take())[0])
    assert wiki.pages[("r1", "overview")] == "d2 first"
    assert fake.status("d1", "r1").state == "removed"


async def test_a_resource_run_that_dies_before_done_is_acknowledged_next_time_without_rework():
    clock = Clock()
    fake, wiki = Reads(clock), Wiki()
    owner = WikiActivities(fake, wiki)
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    with pytest.raises(ConnectionError):  # after the publish
        await owner.generate("r1", [Taken(w, 0.0) for w in await fake.take(2)])
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first"
    clock.now += WAIT
    again = await fake.take(2)
    assert len(again) == 2
    await owner.generate("r1", [Taken(w, 0.0) for w in again])
    assert fake.content_reads == 2  # no costly work the second time
    assert fake.status("d1", "r1").state == fake.status("d2", "r1").state == "done"
    assert await fake.take() == []


async def test_a_document_the_store_holds_is_acknowledged_after_confirm_with_no_time_check():
    fake, index, wiki = Late(Clock()), Index(), Wiki()
    fake.publish("d1", "r1", "crv-1", b"one")
    fake.publish("d2", "r2", "crv-1", b"two")
    index.entries["d1"] = Entry("r1", "crv-1", [3.0])
    wiki.entries[("r2", "d2")] = WikiEntry("crv-1", "two")
    d1, d2 = await fake.take(2)
    await IndexActivities(fake, index).write(d1)
    await WikiActivities(fake, wiki).generate("r2", [Taken(d2, 0.0)])
    assert fake.status("d1", "r1").state == fake.status("d2", "r2").state == "done"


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


class Pulls(FakePlatform):
    """Counts the pulls."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, now=clock)
        self.pulls = 0

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        self.pulls += 1
        return await super().take(limit, removals_only=removals_only)


class Counted(WikiActivities):
    """Counts the changes (generations and removals) running at once, each held `hold`
    seconds or until its gate (by Resource or uid) opens, and records the order they start in."""

    def __init__(
        self, handoff, wiki: Wiki, hold: float = 0.2, gates: dict[str, asyncio.Event] | None = None
    ) -> None:
        super().__init__(handoff, wiki)
        self.hold, self.gates, self.running, self.peak = hold, gates or {}, 0, 0
        self.started: list[tuple[str, str]] = []

    async def counted(self, name: str, key: str, call: Callable[[], Awaitable[None]]) -> None:
        self.started.append((name, key))
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            if key in self.gates:
                await self.gates[key].wait()
            else:
                await asyncio.sleep(self.hold)
            await call()
        finally:
            self.running -= 1

    @activity.defn(name="generate")
    async def generate(self, resource_id: str, batch: list[Taken]) -> None:
        await self.counted(
            "generate", resource_id, lambda: WikiActivities.generate(self, resource_id, batch)
        )

    @activity.defn(name="remove")
    async def remove(self, work: Work) -> None:
        await self.counted("remove", work.uid, lambda: WikiActivities.remove(self, work))


async def test_a_resource_run_never_runs_more_changes_than_in_flight(client):
    fake, wiki = platform(Clock()), Wiki()
    for i in range(12):
        fake.publish(f"d{i}", f"r{i}", "crv-1", f"d{i}".encode())
    owner = Counted(fake, wiki)
    await generate_wiki(client, owner, Batching(size=1, window=600, poll=0.1), in_flight=3)
    assert owner.peak == 3  # never above, and reached
    assert len(owner.started) == 12 and len(wiki.pages) == 24


async def test_documents_whose_window_passes_together_start_no_more_than_in_flight(client):
    fake, wiki = platform(Clock()), Wiki()
    for i in range(6):
        fake.publish(f"d{i}", f"r{i}", "crv-1", f"d{i}".encode())
    owner = Counted(fake, wiki)
    await generate_wiki(client, owner, Batching(size=10, window=1, poll=0.1), in_flight=2)
    assert owner.peak == 2 and len(owner.started) == 6


async def test_a_run_holding_max_waiting_documents_starts_its_oldest_batches_early(client):
    fake, wiki = Pulls(Clock()), Wiki()
    fake.publish("d0", "r0", "crv-1", b"d0")
    owner = Counted(fake, wiki, hold=0)

    async def one_resource_at_a_time() -> None:
        await until(lambda: fake.pulls >= 2)  # d0 waits alone, below max_waiting
        for i in (1, 2):
            fake.publish(f"d{i}", f"r{i}", "crv-1", f"d{i}".encode())
            await until(lambda n=i: len(owner.started) == n)  # two wait: the older one starts
            assert owner.started[-1] == ("generate", f"r{i - 1}")
        fake.publish("e2", "r2", "crv-1", b"e2")  # r2 fills its batch

    batching = Batching(size=2, window=600, poll=0.1)  # the window is not reached
    await generate_wiki(client, owner, batching, meanwhile=one_resource_at_a_time, max_waiting=2)
    assert owner.started == [("generate", f"r{i}") for i in range(3)]


# Continue-as-new: when Temporal suggests it, or at `events` history events

ROUND = 100  # events of one round past `events`: a per_document round of 20, a drain of a few


async def runs(client: Client, handle: WorkflowHandle, workflow) -> list[tuple[list, object]]:
    """Every run of the chain: its events and its replay's failure (None)."""
    replayer = Replayer(workflows=[workflow])
    return [
        (
            list(h.events),
            (await replayer.replay_workflow(h, raise_on_replay_failure=False)).replay_failure,
        )
        for h in await histories(client, handle)
    ]


@workflow.defn(name="GenerateWiki")
class TimerFirst(GenerateWiki):
    """`GenerateWiki` with a changed loop: a timer before its first take."""

    @workflow.run
    async def run(self, run: WikiRun) -> None:
        await workflow.sleep(0.01)
        await super().run(run)


async def test_a_changed_loop_fails_the_replay_of_a_run_the_old_one_recorded(client):
    """The negative control of every replay here: `Replayer` does report a nondeterminism."""
    fake = platform(Clock())
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    batching = Batching(size=1, window=600, poll=0.1)
    handle = await generate_wiki(client, WikiActivities(fake, Wiki()), batching)
    [(_, same)] = await runs(client, handle, GenerateWiki)
    [history] = await histories(client, handle)
    # unsandboxed: the sandbox cannot import this test module, which defines TimerFirst
    replayer = Replayer(workflows=[TimerFirst], workflow_runner=UnsandboxedWorkflowRunner())
    changed = (
        await replayer.replay_workflow(history, raise_on_replay_failure=False)
    ).replay_failure
    assert same is None
    assert isinstance(changed, NondeterminismError) and "TMPRL1100" in str(changed)


def suggested_at(events: list) -> int | None:
    """The first workflow task started event that suggests continuing as new."""
    return next(
        (
            e.event_id
            for e in events
            if e.workflow_task_started_event_attributes.suggest_continue_as_new
        ),
        None,
    )


async def test_the_per_document_run_continues_as_new_at_events_and_every_run_replays(client):
    fake, index = platform(Clock()), Index()
    for i in range(60):
        fake.publish(f"d{i}", "r1", "crv-1", f"d{i}".encode())
    handle = await index_documents(client, IndexActivities(fake, index), events=60)
    chain = await runs(client, handle, IndexDocuments)
    assert len(chain) >= 3 and [failure for _, failure in chain] == [None] * len(chain)
    assert all(60 <= len(events) < 60 + ROUND for events, _ in chain[:-1])
    assert len(index.entries) == 60


async def test_the_resource_run_continues_as_new_carrying_its_waiting_ones_and_every_run_replays(
    client,
):
    fake, wiki = Pulls(Clock()), Wiki()
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")

    async def complete_the_batch_later() -> None:
        # empty pulls of ~11 events: 3 runs of 30 or more. Each pull costs about a second: the
        # dev server fires a 0.1 s `workflow.sleep` after 1.0 s (measured; an empty take, 3 ms)
        await until(lambda: fake.pulls >= 10)
        fake.publish("d3", "r1", "crv-1", b"d3 first")

    batching = Batching(size=3, window=600, poll=0.1)
    handle = await generate_wiki(
        client, WikiActivities(fake, wiki), batching, complete_the_batch_later, events=30
    )
    chain = await runs(client, handle, GenerateWiki)
    assert len(chain) >= 3 and [failure for _, failure in chain] == [None] * len(chain)
    carried = [
        b"".join(
            p.data for p in e.workflow_execution_continued_as_new_event_attributes.input.payloads
        )
        for e in (events[-1] for events, _ in chain[:-1])
    ]
    both = [b'"d1"' in c and b'"d2"' in c for c in carried]  # then none, once r1's batch ran
    assert sum(both) >= 2 and all(
        b or b'"waiting":[]' in c for b, c in zip(both, carried, strict=True)
    )
    assert all(30 <= len(events) < 30 + ROUND for events, _ in chain[:-1])
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first\nd3 first"


def closed(events: list) -> tuple[int, int]:
    """Activities scheduled, and activities that completed, failed, timed out or were cancelled."""
    ends = (
        "activity_task_completed_event_attributes",
        "activity_task_failed_event_attributes",
        "activity_task_timed_out_event_attributes",
        "activity_task_canceled_event_attributes",
    )
    scheduled = sum(e.HasField("activity_task_scheduled_event_attributes") for e in events)
    return scheduled, sum(any(e.HasField(end) for end in ends) for e in events)


async def test_a_resource_run_continues_only_after_its_changes_finish(client):
    fake, wiki = platform(Clock()), Wiki()
    for i in range(40):
        fake.publish(f"d{i}", f"r{i}", "crv-1", f"d{i}".encode())
    owner = Counted(fake, wiki, hold=0.3)
    batching = Batching(size=1, window=600, poll=0.1)
    handle = await generate_wiki(client, owner, batching, in_flight=5, events=60)
    chain = await runs(client, handle, GenerateWiki)
    assert len(chain) >= 3 and [failure for _, failure in chain] == [None] * len(chain)
    for events, _ in chain[:-1]:
        scheduled, ended = closed(events)
        assert scheduled >= 1 and ended == scheduled  # nothing left running at the continue
    assert len(owner.started) == 40 and len(wiki.pages) == 80


@pytest.fixture
async def client():
    """A Temporal dev server; tests using it are marked network. The examples' own, not the
    workers' (tests/worker_fixtures.py), which kp-admission's tree does not carry (#540)."""
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal")
    ) as env:
        yield env.client


SUGGEST = 50  # the dev server suggests continuing as new at this many events, not 4,096
PENDING = 10  # the dev server's pending-activities limit, lowered from Temporal's 2,000


@pytest.fixture
async def limited(request):
    """A dev server of its own with one dynamic config value changed (the test's parameter)."""
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal"),
        dev_server_extra_args=["--dynamic-config-value", request.param],
    ) as env:
        yield env.client


SUGGESTING = pytest.mark.parametrize(
    "limited", [f"limit.historyCount.suggestContinueAsNew={SUGGEST}"], indirect=True
)
LOW_PENDING = pytest.mark.parametrize(
    "limited", [f"limit.numPendingActivities.error={PENDING}"], indirect=True
)


@SUGGESTING
@pytest.mark.parametrize("example", ["per_document", "per_resource"])
async def test_a_run_continues_as_new_when_temporal_suggests_it_and_every_run_replays(
    limited, example
):
    fake = platform(Clock())
    for i in range(60):
        fake.publish(f"d{i}", f"r{i}", "crv-1", f"d{i}".encode())
    never = 1_000_000  # `events` out of reach: only Temporal's suggestion ends a run
    if example == "per_document":
        owner, workflow = IndexActivities(fake, Index()), IndexDocuments
        handle = await index_documents(limited, owner, events=never)
    else:
        owner, workflow = WikiActivities(fake, Wiki()), GenerateWiki
        batching = Batching(size=1, window=600, poll=0.1)
        handle = await generate_wiki(limited, owner, batching, events=never, in_flight=5)
    chain = await runs(limited, handle, workflow)
    assert len(chain) >= 3 and [failure for _, failure in chain] == [None] * len(chain)
    for events, _ in chain[:-1]:
        at = suggested_at(events)
        assert at is not None and SUGGEST <= at <= len(events) < at + ROUND
    assert all(fake.status(f"d{i}", f"r{i}").state == "done" for i in range(60))


def failed_tasks(events: list) -> list[str]:
    return [
        WorkflowTaskFailedCause.Name(e.workflow_task_failed_event_attributes.cause)
        for e in events
        if e.HasField("workflow_task_failed_event_attributes")
    ]


def thirty_resources() -> tuple[FakePlatform, Wiki]:
    fake, wiki = platform(Clock()), Wiki()
    for i in range(30):
        fake.publish(f"d{i}", f"r{i}", "crv-1", f"d{i}".encode())
    return fake, wiki


@LOW_PENDING
async def test_at_a_lowered_pending_limit_the_bounded_run_fails_no_workflow_task(limited):
    fake, wiki = thirty_resources()
    batching = Batching(size=1, window=600, poll=0.1)
    owner = WikiActivities(fake, wiki)
    handle = await generate_wiki(limited, owner, batching, in_flight=PENDING // 2)
    _, events = await every_run(limited, handle)
    assert failed_tasks(events) == [] and len(wiki.pages) == 60


@LOW_PENDING
async def test_at_a_lowered_pending_limit_a_run_bounded_above_it_fails_its_workflow_task(limited):
    """The negative control: the same load with `in_flight` above the limit, which the server
    refuses."""
    fake, wiki = thirty_resources()
    queue = uuid.uuid4().hex
    owner = WikiActivities(fake, wiki)
    async with Worker(
        limited,
        task_queue=queue,
        workflows=[GenerateWiki],
        activities=owner.activities(),
    ):
        run = WikiRun(Batching(size=1, window=600, poll=0.1), until_idle=True, in_flight=100)
        handle = await limited.start_workflow(GenerateWiki.run, run, id=queue, task_queue=queue)
        causes: list[str] = []

        async def refused() -> bool:
            causes[:] = failed_tasks((await handle.fetch_history()).events)
            return bool(causes)

        async with asyncio.timeout(LIMIT):
            while not await refused():
                await asyncio.sleep(0.2)
        await handle.terminate()
    assert causes[0] == "WORKFLOW_TASK_FAILED_CAUSE_PENDING_ACTIVITIES_LIMIT_EXCEEDED"
    assert wiki.pages == {}


async def written(fake: FakePlatform, wiki: Wiki, uid: str, resource_id: str) -> None:
    """`uid` published to `resource_id` and written there, so that its deletion owes a removal."""
    fake.publish(uid, resource_id, "crv-1", f"{uid} first".encode())
    await WikiActivities(fake, wiki).generate(
        resource_id, [Taken(w, 0.0) for w in await fake.take()]
    )
    assert fake.status(uid, resource_id).state == "done"


async def test_a_document_moved_to_another_resource_is_removed_from_the_first(client):
    fake, wiki = platform(Clock()), Wiki()
    await written(fake, wiki, "d1", "r1")
    fake.publish("d1", "r2", "crv-2", b"d1 moved")  # one take: removal from r1, update to r2
    await generate_wiki(client, WikiActivities(fake, wiki), Batching(size=1, window=600, poll=0.1))
    assert fake.status("d1", "r2").state == "done"
    assert fake.status("d1", "r1").state == "removed"


async def test_a_removal_owed_while_the_run_is_full_starts_when_a_slot_frees(client):
    fake, wiki = platform(Clock()), Wiki()
    await written(fake, wiki, "d9", "r9")
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r2", "crv-1", b"d2 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def delete_while_full() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d9")
        gate.set()

    batching = Batching(size=1, window=600, poll=0.1)
    await generate_wiki(client, owner, batching, meanwhile=delete_while_full, in_flight=1)
    assert owner.started == [("generate", "r1"), ("remove", "d9"), ("generate", "r2")]
    assert fake.status("d9", "r9").state == "removed" and len(wiki.pages) == 6


async def test_a_removal_starts_before_a_ready_batch_the_run_already_holds(client):
    fake, wiki = platform(Clock()), Wiki()
    await written(fake, wiki, "d9", "r9")
    fake.publish("d0", "r3", "crv-1", b"d0 first")  # taken first, then waits for its window
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, hold=0, gates={"r1": gate})
    batching = Batching(size=2, window=3, poll=0.1)

    async def delete_while_r3_becomes_ready() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d9")
        await asyncio.sleep(batching.window + 0.5)  # r3's window passes while r1 runs
        gate.set()

    await generate_wiki(
        client, owner, batching, meanwhile=delete_while_r3_becomes_ready, in_flight=1
    )
    assert owner.started == [("generate", "r1"), ("remove", "d9"), ("generate", "r3")]


async def test_a_run_takes_no_more_removals_than_it_has_room_for(client):
    fake, wiki = platform(Clock()), Wiki()
    for i in range(5):
        await written(fake, wiki, f"d{i}", f"r{i}")
    for i in range(5):
        fake.delete(f"d{i}")
    owner = Counted(fake, wiki)
    await generate_wiki(client, owner, Batching(size=1, window=600, poll=0.1), in_flight=2)
    assert owner.peak == 2 and sorted(owner.started) == [("remove", f"d{i}") for i in range(5)]


class Gated(FakePlatform):
    """Holds the first `confirm` until the test opens the gate: a generation still running."""

    def __init__(self, clock: Clock) -> None:
        super().__init__(wait=WAIT, now=clock)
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
    await owner.generate("r1", [Taken(w, 0.0) for w in await owner.take(1)])
    fake.publish("d1", "r1", "crv-2", b"d1 second")
    taken = await owner.take(1)
    fake.delete("d1")
    await owner.remove((await owner.take(1))[0])
    await owner.generate("r1", [Taken(w, 0.0) for w in taken])
    assert wiki.entries == {} and wiki.pages[("r1", "overview")] == ""
    assert fake.status("d1", "r1").state == "removed"


# Removals in a pause (#476): every `removal_poll` seconds a removals-only take, outside
# `in_flight`. POLL is above the dev server's timer delay (a 0.1 s sleep fires after 1.0 s).

POLL = 1.0
SOON = 15  # seconds: a removal owed in a pause is removed within a few polls


async def soon(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(SOON):
        while not condition():
            await asyncio.sleep(0.05)


class Takes(FakePlatform):
    """Counts the takes, the removals-only ones apart, and records each `working` call's uids;
    with `old`, a removals-only take is refused as an api older than the option refuses it."""

    def __init__(self, clock: Clock, removal_wait: float | None = None, old: bool = False):
        super().__init__(wait=WAIT, removal_wait=removal_wait, now=clock)
        self.removals_only_takes, self.old, self.workings = 0, old, []

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        if removals_only:
            self.removals_only_takes += 1
            if self.old:
                message = "body.removals_only: Extra inputs are not permitted"
                raise PlatformError(400, "INVALID_ARGUMENT", message, None)
        return await super().take(limit, removals_only=removals_only)

    async def working(self, works, stage=None, progress=None) -> None:
        self.workings.append({w.uid for w in works})
        await super().working(works, stage, progress)


def scheduled(events: list, name: str) -> list[int]:
    """The event ids at which activity `name` was scheduled."""
    return [
        e.event_id
        for e in events
        if e.activity_task_scheduled_event_attributes.activity_type.name == name
    ]


async def test_a_removal_owed_while_the_run_is_full_is_taken_alone_before_a_slot_frees(client):
    fake, wiki = Takes(Clock()), Wiki()
    await written(fake, wiki, "d9", "r9")
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def delete_while_full() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d9")
        await soon(lambda: fake.status("d9", "r9").state == "removed")
        assert not gate.is_set() and fake.removals_only_takes >= 1
        gate.set()

    batching = Batching(size=1, window=600, poll=0.1)
    await generate_wiki(
        client, owner, batching, meanwhile=delete_while_full, in_flight=1, removal_poll=POLL
    )
    assert owner.started == [("generate", "r1"), ("remove", "d9")]
    assert owner.peak == 2  # the removal ran beside the full slot: outside `in_flight`


async def test_removals_taken_in_a_pause_run_at_most_removals_in_flight_beside_in_flight(client):
    fake, wiki = platform(Clock()), Wiki()
    for i in range(6):
        await written(fake, wiki, f"d{i}", f"r{i}")
    for i in range(6):
        fake.delete(f"d{i}")
    gates = {"d0": asyncio.Event(), "d1": asyncio.Event()}  # the full take's two hold the slots
    owner = Counted(fake, wiki, hold=1.5, gates=gates)

    async def open_once_the_rest_started() -> None:
        await until(lambda: len(owner.started) == 6)
        for gate in gates.values():
            gate.set()

    await generate_wiki(
        client,
        owner,
        Batching(size=1, window=600, poll=0.1),
        meanwhile=open_once_the_rest_started,
        in_flight=2,
        removals_in_flight=2,
        removal_poll=POLL,
    )
    assert owner.peak == 4  # in_flight 2 and removals_in_flight 2: never above, and reached
    assert sorted(owner.started) == [("remove", f"d{i}") for i in range(6)]


async def test_a_removal_taken_in_a_pause_leaves_the_full_takes_room_alone(client):
    """A slot that frees goes to the full take even while the removal taken alone still runs."""
    fake, wiki = Takes(Clock()), Wiki()
    await written(fake, wiki, "d9", "r9")
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    held, removing = asyncio.Event(), asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": held, "d9": removing})

    async def free_the_slot_while_the_removal_runs() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d9")
        await soon(lambda: ("remove", "d9") in owner.started)
        fake.publish("d2", "r2", "crv-1", b"d2 first")
        held.set()
        await soon(lambda: ("generate", "r2") in owner.started)
        assert not removing.is_set()
        removing.set()

    batching = Batching(size=1, window=600, poll=0.1)
    await generate_wiki(
        client,
        owner,
        batching,
        free_the_slot_while_the_removal_runs,
        in_flight=1,
        removal_poll=POLL,
    )
    assert fake.status("d9", "r9").state == "removed" and len(wiki.pages) == 6


async def test_a_removal_owed_before_continue_as_new_is_taken_while_the_generations_end(client):
    fake, wiki = Takes(Clock()), Wiki()
    await written(fake, wiki, "d9", "r9")
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def delete_in_the_pause() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        await until(
            lambda: fake.removals_only_takes >= 1
        )  # slots are free: only this pause takes so
        fake.delete("d9")
        await soon(lambda: fake.status("d9", "r9").state == "removed")
        assert not gate.is_set()
        gate.set()

    batching = Batching(size=1, window=600, poll=0.1)
    handle = await generate_wiki(
        client, owner, batching, delete_in_the_pause, in_flight=5, events=100, removal_poll=POLL
    )
    chain = await runs(client, handle, GenerateWiki)
    assert len(chain) >= 2 and [failure for _, failure in chain] == [None] * len(chain)
    started, ended = closed(chain[0][0])
    assert ended == started  # nothing left running at the continue
    assert owner.started == [("generate", "r1"), ("remove", "d9")]


async def test_at_twice_events_the_removals_only_takes_stop_and_the_run_still_continues(client):
    fake, wiki = Takes(Clock()), Wiki()
    await written(fake, wiki, "d9", "r9")
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})
    events = 60

    async def delete_once_the_takes_stopped() -> None:
        await until(lambda: fake.removals_only_takes >= 1)
        seen = -1
        async with asyncio.timeout(LIMIT):
            while seen != fake.removals_only_takes:  # none for four polls: they stopped
                seen = fake.removals_only_takes
                await asyncio.sleep(4 * POLL)
        fake.delete("d9")
        await asyncio.sleep(3 * POLL)
        assert fake.status("d9", "r9").state != "removed" and fake.removals_only_takes == seen
        gate.set()

    handle = await generate_wiki(
        client,
        owner,
        Batching(size=1, window=600, poll=0.1),
        delete_once_the_takes_stopped,
        in_flight=5,
        events=events,
        removal_poll=POLL,
    )
    chain = await runs(client, handle, GenerateWiki)
    assert len(chain) >= 2 and [failure for _, failure in chain] == [None] * len(chain)
    first = chain[0][0]
    takes = scheduled(first, "take_removals")
    assert takes and max(takes) < 2 * events + 20  # in the workflow task that read it below
    assert scheduled(first, "remove") == []  # d9 is removed by the next run
    assert fake.status("d9", "r9").state == "removed"


async def test_at_twice_events_a_queued_removal_stops_reporting_working(client):
    """The `working` of a removal behind its Resource's running change stops with the takes, so
    the history stays bounded; the removal still runs once the change ends."""
    fake, wiki = Takes(Clock()), Wiki()
    await written(fake, wiki, "d1", "r1")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def queue_a_removal_until_the_reports_stop() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        start = len(fake.workings)  # `written` reported its own generation's `working`

        def for_d1() -> int:
            return sum("d1" in w for w in fake.workings[start:])

        fake.delete("d1")
        await until(lambda: for_d1() >= 1)
        seen = -1
        async with asyncio.timeout(LIMIT):
            while seen != for_d1():  # none for four polls: they stopped
                seen = for_d1()
                await asyncio.sleep(4 * POLL)
        gate.set()

    await generate_wiki(
        client,
        owner,
        Batching(size=1, window=600, poll=0.1),
        queue_a_removal_until_the_reports_stop,
        in_flight=5,
        events=40,
        removal_poll=POLL,
    )
    assert owner.started == [("generate", "r1"), ("remove", "d1")]
    assert fake.status("d1", "r1").state == "removed"


async def test_a_removal_queued_behind_its_resources_generation_reports_working_meanwhile(
    client,
):
    """The removal waits for the generation (F2); its offer does not end meanwhile, so it is
    neither offered again and taken twice nor counted as a failure."""
    clock = Clock()
    fake, wiki = Takes(clock, removal_wait=REMOVAL_WAIT), Wiki()
    await written(fake, wiki, "d1", "r1")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def let_the_clock_run_while_it_waits() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d1")
        for _ in range(4):  # 4 × 90 s, three times REMOVAL_WAIT, each step under it
            seen = len(fake.workings)
            await soon(lambda n=seen: any("d1" in w for w in fake.workings[n:]))
            clock.now += REMOVAL_WAIT * 3 / 4
        gate.set()

    await generate_wiki(
        client,
        owner,
        Batching(size=1, window=600, poll=0.1),
        let_the_clock_run_while_it_waits,
        in_flight=5,
        removal_poll=POLL,
    )
    assert owner.started == [("generate", "r1"), ("remove", "d1")]
    assert fake.status("d1", "r1").state == "removed"
    assert fake.status("d2", "r1").state == "done"


class Batches(Counted):
    """Records each generation's Resource and Documents."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.batches: list[tuple[str, set[str]]] = []

    @activity.defn(name="generate")
    async def generate(self, resource_id: str, batch: list[Taken]) -> None:
        self.batches.append((resource_id, {t.work.uid for t in batch}))
        await Counted.generate(self, resource_id, batch)


async def test_a_removal_taken_in_a_pause_leaves_the_batch_its_document_waits_in(client):
    fake, wiki = Takes(Clock()), Wiki()
    await written(fake, wiki, "d1", "r1")
    fake.publish("d1", "r1", "crv-2", b"d1 second")  # waits in r1's batch
    fake.publish("d5", "r5", "crv-1", b"d5")
    fake.publish("d6", "r5", "crv-1", b"d6")  # r5's batch fills and holds the one slot
    gate = asyncio.Event()
    owner = Batches(fake, wiki, hold=0, gates={"r5": gate})

    async def delete_while_full() -> None:
        await until(lambda: owner.started == [("generate", "r5")])
        fake.delete("d1")
        await soon(lambda: fake.status("d1", "r1").state == "removed")
        fake.publish("d2", "r1", "crv-1", b"d2")
        fake.publish("d3", "r1", "crv-1", b"d3")
        gate.set()

    batching = Batching(size=2, window=3, poll=0.1)
    await generate_wiki(client, owner, batching, delete_while_full, in_flight=1, removal_poll=POLL)
    assert owner.batches == [("r5", {"d5", "d6"}), ("r1", {"d2", "d3"})]


class GatedIndex(IndexActivities):
    """Holds each write until the test opens the gate: a round still running."""

    def __init__(self, handoff, index: Index, gate: asyncio.Event) -> None:
        super().__init__(handoff, index)
        self.gate, self.entered = gate, asyncio.Event()

    @activity.defn(name="write")
    async def write(self, work: Work) -> None:
        self.entered.set()
        await self.gate.wait()
        await IndexActivities.write(self, work)


class Hanging(Takes):
    """The first removals-only take, and the first `working` for a removal, never return: the
    worker cancels them when it stops."""

    def __init__(self, clock: Clock, removal_wait: float | None = None) -> None:
        super().__init__(clock, removal_wait)
        self.hung_take, self.hung_working = asyncio.Event(), asyncio.Event()

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        if removals_only and not self.hung_take.is_set():
            self.hung_take.set()
            self.removals_only_takes += 1
            await asyncio.Event().wait()
        return await super().take(limit, removals_only=removals_only)

    async def working(self, works, stage=None, progress=None) -> None:
        if not self.hung_working.is_set() and any(w.kind == Kind.REMOVAL for w in works):
            self.hung_working.set()
            self.workings.append({w.uid for w in works})
            await asyncio.Event().wait()
        await super().working(works, stage, progress)


async def cancelled_while_a_removals_only_take_hangs(
    client: Client, workflow, run, activities: list, fake: Hanging, before=None
) -> list:
    """Starts the run, cancels it once its removals-only take (or what `before` waits for)
    hangs, and returns its events: the run must end cancelled, not carry on as if nothing had
    been taken."""
    queue = uuid.uuid4().hex
    async with Worker(client, task_queue=queue, workflows=[workflow], activities=activities):
        handle = await client.start_workflow(workflow.run, run, id=queue, task_queue=queue)
        await (before() if before else until(fake.hung_take.is_set))
        await handle.cancel()
        with pytest.raises(WorkflowFailureError) as failed:
            await asyncio.wait_for(handle.result(), SOON)
        events = list((await handle.fetch_history()).events)
    assert isinstance(failed.value.cause, CancelledError)
    return events


async def test_a_resource_run_cancelled_while_it_takes_removals_only_ends_cancelled(client):
    fake, wiki = Hanging(Clock()), Wiki()
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    owner = Counted(fake, wiki, gates={"r1": asyncio.Event()})  # every slot stays busy
    run = WikiRun(
        Batching(size=1, window=600, poll=0.1), until_idle=True, in_flight=1, removal_poll=POLL
    )
    await cancelled_while_a_removals_only_take_hangs(
        client, GenerateWiki, run, owner.activities(), fake
    )


async def test_a_document_run_cancelled_while_it_takes_removals_only_cancels_its_round(client):
    fake = Hanging(Clock())
    fake.publish("d1", "r1", "crv-1", b"one")
    owner = GatedIndex(fake, Index(), asyncio.Event())  # the round's write stays running
    run = IndexRun(until_idle=True, removal_poll=POLL)
    events = await cancelled_while_a_removals_only_take_hangs(
        client, IndexDocuments, run, owner.activities(), fake
    )
    writes = set(scheduled(events, "write"))
    cancelled = {
        e.activity_task_cancel_requested_event_attributes.scheduled_event_id
        for e in events
        if e.HasField("activity_task_cancel_requested_event_attributes")
    }
    assert writes and writes <= cancelled  # the round's activities are cancelled, not left


async def test_a_resource_run_cancelled_while_a_queued_removal_reports_working_ends_cancelled(
    client,
):
    fake, wiki = Hanging(Clock()), Wiki()
    await written(fake, wiki, "d1", "r1")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    owner = Counted(fake, wiki, gates={"r1": asyncio.Event()})

    async def a_working_hangs() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d1")
        await until(fake.hung_working.is_set)

    run = WikiRun(
        Batching(size=1, window=600, poll=0.1), until_idle=True, in_flight=5, removal_poll=POLL
    )
    await cancelled_while_a_removals_only_take_hangs(
        client, GenerateWiki, run, owner.activities(), fake, a_working_hangs
    )


async def test_a_removals_only_take_that_hangs_holds_the_pause_no_longer_than_one_poll(client):
    fake, wiki = Hanging(Clock()), Wiki()
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def free_the_slot_while_the_take_hangs() -> None:
        await until(fake.hung_take.is_set)
        fake.publish("d2", "r2", "crv-1", b"d2 first")
        gate.set()
        await soon(lambda: ("generate", "r2") in owner.started)  # the full take ran

    batching = Batching(size=1, window=600, poll=0.1)
    await generate_wiki(
        client, owner, batching, free_the_slot_while_the_take_hangs, in_flight=1, removal_poll=POLL
    )


async def test_a_round_whose_removals_only_take_hangs_ends_within_one_poll(client):
    fake, gate = Hanging(Clock()), asyncio.Event()
    fake.publish("d1", "r1", "crv-1", b"one")
    owner = GatedIndex(fake, Index(), gate)

    async def end_the_round_while_the_take_hangs() -> None:
        await until(fake.hung_take.is_set)
        gate.set()

    async with asyncio.timeout(SOON):
        await index_documents(client, owner, end_the_round_while_the_take_hangs, removal_poll=POLL)
    assert fake.status("d1", "r1").state == "done"


async def test_a_working_that_hangs_holds_the_queued_removals_reports_no_longer_than_one_poll(
    client,
):
    """On the fake's clock: the next `working` comes a poll later, and the removal's offer
    does not end, so it is taken once."""
    clock = Clock()
    fake, wiki = Hanging(clock, removal_wait=REMOVAL_WAIT), Wiki()
    await written(fake, wiki, "d1", "r1")
    fake.publish("d2", "r1", "crv-1", b"d2 first")
    gate = asyncio.Event()
    owner = Counted(fake, wiki, gates={"r1": gate})

    async def let_the_clock_run_past_the_hung_report() -> None:
        await until(lambda: owner.started == [("generate", "r1")])
        fake.delete("d1")
        await until(fake.hung_working.is_set)
        for _ in range(3):
            seen = len(fake.workings)
            await soon(lambda n=seen: any("d1" in w for w in fake.workings[n:]))
            clock.now += REMOVAL_WAIT / 2
        gate.set()

    await generate_wiki(
        client,
        owner,
        Batching(size=1, window=600, poll=0.1),
        let_the_clock_run_past_the_hung_report,
        in_flight=5,
        removal_poll=POLL,
    )
    assert owner.started == [("generate", "r1"), ("remove", "d1")]
    assert fake.status("d1", "r1").state == "removed"


async def indexed_then_busy(
    client: Client, fake: FakePlatform, gate: asyncio.Event
) -> tuple[Index, GatedIndex]:
    """d9 written by a first run; d1 published for a run whose writes wait at `gate`."""
    index = Index()
    fake.publish("d9", "r9", "crv-1", b"nine")
    await index_documents(client, IndexActivities(fake, index))
    fake.publish("d1", "r1", "crv-1", b"one")
    return index, GatedIndex(fake, index, gate)


async def test_a_round_of_the_per_document_run_takes_its_removals_while_its_writes_run(client):
    fake, gate = Takes(Clock()), asyncio.Event()
    index, owner = await indexed_then_busy(client, fake, gate)

    async def delete_while_the_round_runs() -> None:
        await until(owner.entered.is_set)
        fake.delete("d9")
        await soon(lambda: fake.status("d9", "r9").state == "removed")
        assert not gate.is_set() and "d9" not in index.entries
        gate.set()

    await index_documents(client, owner, delete_while_the_round_runs, removal_poll=POLL)
    assert fake.status("d1", "r1").state == "done"


@pytest.mark.parametrize("example", ["per_document", "per_resource"])
async def test_on_an_api_older_than_the_option_a_run_takes_its_removals_as_before(client, example):
    """An older api answers a removals-only take 400: the activity tries once, the run reads it
    as nothing taken, and the removal waits as before #476; no workflow task fails."""
    fake, gate = Takes(Clock(), old=True), asyncio.Event()

    async def delete_while_busy(busy: Callable[[], bool]) -> None:
        await until(busy)
        fake.delete("d9")
        await until(lambda: fake.removals_only_takes >= 2)  # refused twice
        assert fake.status("d9", "r9").state != "removed"
        gate.set()

    if example == "per_document":
        _, index_owner = await indexed_then_busy(client, fake, gate)
        handle = await index_documents(
            client,
            index_owner,
            lambda: delete_while_busy(index_owner.entered.is_set),
            removal_poll=POLL,
        )
    else:
        wiki = Wiki()
        await written(fake, wiki, "d9", "r9")
        fake.publish("d1", "r1", "crv-1", b"d1 first")
        owner = Counted(fake, wiki, gates={"r1": gate})
        handle = await generate_wiki(
            client,
            owner,
            Batching(size=1, window=600, poll=0.1),
            lambda: delete_while_busy(lambda: owner.started == [("generate", "r1")]),
            in_flight=1,
            removal_poll=POLL,
        )
    _, events = await every_run(client, handle)
    assert failed_tasks(events) == [] and scheduled(events, "take_removals")
    assert fake.status("d9", "r9").state == "removed"


GUIDE = Path(__file__).parents[1] / "docs/design/knowledge-platform-projection-owner-guide.md"
RUN = [
    Path(__file__).parents[1] / "examples" / p
    for p in ("failures.py", "per_document.py", "per_resource.py", "worker.py")
]


def test_the_owner_guides_code_is_the_code_ci_runs():
    blocks = re.findall(r"^```python\n(.*?)^```$", GUIDE.read_text(), re.MULTILINE | re.DOTALL)
    sources = [p.read_text() for p in [*RUN, Path(__file__)]]
    assert len(blocks) == 5
    assert [b for b in blocks if not any(b in s for s in sources)] == []


def slow_second(clock: Clock, render: Callable, meanwhile: Callable | None = None) -> Callable:
    """Page generation whose second call, the pages without what was not let through, takes
    twice the write window; `meanwhile` runs during it."""
    calls = []

    def rendering(entries):
        calls.append(entries)
        if len(calls) == 2:
            clock.now += 2 * WINDOW
            if meanwhile:
                meanwhile()
        return render(entries)

    return rendering


async def test_a_slow_second_render_asks_again_and_publishes_what_was_let_through(
    handoff, source, clock, monkeypatch
):
    rendering = slow_second(clock, examples.per_resource.render)
    monkeypatch.setattr(examples.per_resource, "render", rendering)
    wiki = Wiki()
    await source.publish("d1", "r1", "crv-1", b"d1 first")
    await source.publish("d2", "r1", "crv-1", b"d2 first")
    batch = [Taken(w, 0.0) for w in await handoff.take(2)]
    await source.delete("d2")  # d2's offer ends: not let through (a later revision keeps it, #520)
    await WikiActivities(handoff, wiki).generate("r1", batch)
    assert wiki.pages[("r1", "overview")] == "d1 first"
    source.expect_fake_view("d1", "r1", "done")
    assert await handoff.take() == []  # d1 acknowledged; d2 was never held: no removal owed


async def test_a_later_revision_during_a_generation_is_written_after_the_one_in_hand(
    handoff, source
):
    """§7.4 Kept offers (#520): d2's later revision does not take d2 out of the run. The pages
    hold what was taken, every Document is acknowledged, and the later revision is offered."""
    wiki = Wiki()
    await source.publish("d1", "r1", "crv-1", b"d1 first")
    await source.publish("d2", "r1", "crv-1", b"d2 first")
    batch = [Taken(w, 0.0) for w in await handoff.take(2)]
    await source.publish("d2", "r1", "crv-2", b"d2 second")
    await WikiActivities(handoff, wiki).generate("r1", batch)
    assert wiki.pages[("r1", "overview")] == "d1 first\nd2 first"
    source.expect_fake_view("d1", "r1", "done")
    assert source.owed(await handoff.take()) == [("d2", Kind.UPDATE, "crv-2")]


async def test_the_pages_without_what_was_not_let_through_keep_the_resources_other_content(
    handoff, source
):
    """d1 and d2 change, and the platform refreshes d2 before the first ask (a later revision
    would keep its offer, #520): the pages take d1's new text and keep d2's old text and d3
    (D2)."""
    wiki = Wiki()
    owner = WikiActivities(handoff, wiki)
    for uid in ("d1", "d2", "d3"):
        await source.publish(uid, "r1", "crv-1", f"{uid} first".encode())
    await owner.generate("r1", [Taken(w, 0.0) for w in await handoff.take(3)])
    await source.publish("d1", "r1", "crv-2", b"d1 second")
    await source.publish("d2", "r1", "crv-2", b"d2 second")
    batch = [Taken(w, 0.0) for w in await handoff.take(2)]
    await source.publish("d2", "r1", "crv-2b", b"d2 again", first_fill=True)  # not let through
    await owner.generate("r1", batch)
    assert wiki.pages[("r1", "overview")] == "d1 second\nd2 first\nd3 first"
    assert source.label(wiki.entries[("r1", "d2")].canonical_revision_id) == "crv-1"
    source.expect_fake_view("d1", "r1", "done")


async def test_a_run_that_changes_again_while_it_renders_is_left_to_the_next_run(monkeypatch):
    clock = Clock()
    fake, wiki = FakePlatform(wait=WAIT, write_within=WINDOW, now=clock), Wiki()
    for uid in ("d1", "d2", "d3"):
        fake.publish(uid, "r1", "crv-1", f"{uid} first".encode())
    batch = [Taken(w, 0.0) for w in await fake.take(3)]
    fake.delete("d3")  # not let through at the first ask (a later revision would be: #520)

    def change_d2() -> None:
        fake.delete("d2")  # not let through at the second

    rendering = slow_second(clock, examples.per_resource.render, change_d2)
    monkeypatch.setattr(examples.per_resource, "render", rendering)
    await WikiActivities(fake, wiki).generate("r1", batch)
    assert wiki.pages == {} and fake.status("d1", "r1") == Row("failed", reason="RUN_CHANGED")


# The key replaced after a take (§7.4 Offers): every call with a token answers `400`.


def counted(handoff, monkeypatch) -> list[str]:
    """The token calls made through `handoff`, by name."""
    calls: list[str] = []
    for name in ("working", "confirm", "done", "skipped", "failed"):
        call = getattr(handoff, name)

        async def counting(*args, _call=call, _name=name, **kwargs):
            calls.append(_name)
            return await _call(*args, **kwargs)

        monkeypatch.setattr(handoff, name, counting)
    return calls


class KeyReplacedIndex(IndexActivities):
    def __init__(self, handoff, index: Index, replace) -> None:
        super().__init__(handoff, index)
        self.replace = replace

    @activity.defn(name="take")
    async def take(self) -> list[Work]:
        works = await super().take()
        if works and self.replace:
            await self.replace()
            self.replace = None
        return works


class KeyReplacedWiki(WikiActivities):
    def __init__(self, handoff, wiki: Wiki, replace) -> None:
        super().__init__(handoff, wiki)
        self.replace = replace

    @activity.defn(name="take")
    async def take(self, room: int) -> list[Work]:
        works = await super().take(room)
        if works and self.replace:
            await self.replace()
            self.replace = None
        return works


async def test_after_a_key_change_the_per_document_run_lets_the_work_go_and_it_comes_back(
    client, handoff, source, clock, monkeypatch
):
    """`give_up` is best effort: when its `failed` is refused too, the run carries on, the
    offer ends as silence at its due time, and the work is offered again (§7.4 Silence)."""
    if not isinstance(source, ApiSource):
        pytest.skip("the fake signs no token: a key change is driven on the api side only")
    await source.publish("d1", "r1", "crv-1", b"one")
    index = Index()
    calls = counted(handoff, monkeypatch)
    await index_documents(client, KeyReplacedIndex(handoff, index, source.replace_key))
    assert calls == ["confirm"] * 3 + ["failed"] * 3  # Temporal's three attempts each
    assert index.entries == {} and await handoff.take() == []
    clock.now += WAIT + RETRY
    await index_documents(client, IndexActivities(handoff, index))
    assert index.entries["d1"].vector == embed("one")
    assert await handoff.take() == []


async def test_after_a_key_change_the_resource_run_lets_the_work_go_and_it_comes_back(
    client, handoff, source, clock, monkeypatch
):
    if not isinstance(source, ApiSource):
        pytest.skip("the fake signs no token: a key change is driven on the api side only")
    await source.publish("d1", "r1", "crv-1", b"d1 first")
    wiki = Wiki()
    calls = counted(handoff, monkeypatch)
    await generate_wiki(client, KeyReplacedWiki(handoff, wiki, source.replace_key), BATCHINGS[1])
    assert calls == ["working"] * 3 + ["failed"] * 3  # Temporal's three attempts each
    assert wiki.pages == {} and await handoff.take() == []
    clock.now += WAIT + RETRY
    await generate_wiki(client, WikiActivities(handoff, wiki), BATCHINGS[1])
    assert wiki.pages[("r1", "overview")] == "d1 first"
    assert await handoff.take() == []


# #630: a step's heartbeat, the wait before its retry, and the worker's entry point


class Beats(Interceptor):
    """Each heartbeat an activity sends, by the activity's type and with its details; those of
    the types in `dropped` go no further, as from a worker that Temporal no longer hears."""

    def __init__(self, dropped: Sequence[str] = ()) -> None:
        self.dropped, self.sent = set(dropped), []

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _BeatsIn(next, self)


class _BeatsIn(ActivityInboundInterceptor):
    def __init__(self, next: ActivityInboundInterceptor, beats: Beats) -> None:
        super().__init__(next)
        self.beats = beats

    def init(self, outbound: ActivityOutboundInterceptor) -> None:
        super().init(_BeatsOut(outbound, self.beats))


class _BeatsOut(ActivityOutboundInterceptor):
    def __init__(self, next: ActivityOutboundInterceptor, beats: Beats) -> None:
        super().__init__(next)
        self.beats = beats

    def heartbeat(self, *details) -> None:
        kind = self.info().activity_type
        self.beats.sent.append((kind, details))
        if kind not in self.beats.dropped:
            super().heartbeat(*details)


class StuckOnce(Index):
    """A store whose first read never returns until `release` is set: a step that stays busy."""

    def __init__(self) -> None:
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()

    def get(self, uid: str) -> Entry | None:
        if not self.entered.is_set():
            self.entered.set()
            self.release.wait(LIMIT)
        return super().get(uid)


def started(events: list, name: str) -> list:
    """The started events of the activities of type `name`: each carries its last attempt's
    number and the failure of the attempt before it."""
    ids = {
        e.event_id
        for e in events
        if e.activity_task_scheduled_event_attributes.activity_type.name == name
    }
    return [
        e.activity_task_started_event_attributes
        for e in events
        if e.activity_task_started_event_attributes.scheduled_event_id in ids
    ]


async def test_a_write_temporal_stops_hearing_is_tried_again_at_the_heartbeat_timeout(client):
    """A worker that dies sends no more heartbeats: the write is tried again `beat` after the
    last one, not at `step`."""
    fake, index, beats = platform(Clock()), StuckOnce(), Beats(dropped=["write"])
    fake.publish("d1", "r1", "crv-1", b"one")
    begun = asyncio.get_running_loop().time()
    try:
        handle = await index_documents(
            client, IndexActivities(fake, index), interceptors=[beats], beat=1, step=LIMIT
        )
    finally:
        index.release.set()
    assert asyncio.get_running_loop().time() - begun < LIMIT / 2
    [write] = started((await recorded(handle))[1], "write")
    assert write.attempt == 2
    timed_out = write.last_failure.timeout_failure_info.timeout_type
    assert timed_out == TimeoutType.TIMEOUT_TYPE_HEARTBEAT
    assert fake.status("d1", "r1").state == "done"


class Slow(Index):
    """A store whose first read takes `seconds`: a step that outlasts its heartbeat timeout."""

    def __init__(self, seconds: float) -> None:
        super().__init__()
        self.seconds = seconds

    def get(self, uid: str) -> Entry | None:
        seconds, self.seconds = self.seconds, 0
        threading.Event().wait(seconds)
        return super().get(uid)


async def test_a_write_longer_than_its_heartbeat_timeout_is_not_tried_again_and_sends_no_details(
    client,
):
    """The control of the test above: with its heartbeats let through, a write that outlasts
    `beat` ends in its first attempt. No heartbeat carries details (#475: they return to the
    workflow with a timeout)."""
    fake, beats = platform(Clock()), Beats()
    fake.publish("d1", "r1", "crv-1", b"one")
    handle = await index_documents(
        client, IndexActivities(fake, Slow(7)), interceptors=[beats], beat=5, step=LIMIT
    )
    [write] = started((await recorded(handle))[1], "write")
    assert write.attempt == 1
    assert len([kind for kind, _ in beats.sent if kind == "write"]) >= 4  # 7 s, one per 1.25 s
    assert {details for _, details in beats.sent} == {()}


class Timed(Breaking):
    """A store that fails as `Breaking` and notes when each write was tried."""

    def __init__(self, at: str) -> None:
        super().__init__(at)
        self.tried: list[float] = []

    def put(self, uid: str, entry: Entry, confirmed: Confirmation) -> bool:
        self.tried.append(time.monotonic())
        return super().put(uid, entry, confirmed)


async def test_a_failed_write_is_tried_again_after_the_retry_interval_each_time(client):
    """The wait is the same before the third attempt as before the second: Temporal's default
    would double it."""
    fake, index = Failures("put"), Timed("put")
    fake.publish("d1", "r1", "crv-1", b"one")
    await index_documents(client, IndexActivities(fake, index), retry_after=2)
    first, second = (b - a for a, b in zip(index.tried, index.tried[1:], strict=False))
    assert len(index.tried) == 3 and fake.reasons == ["STEP_FAILED"]
    assert 2 <= first <= 3.5 and 2 <= second <= 3.5


def heartbeat_timeouts(events: list) -> dict[str, float]:
    """The heartbeat timeout each activity type was scheduled with, in seconds: 0 is none."""
    return {
        (a := e.activity_task_scheduled_event_attributes).activity_type.name: (
            a.heartbeat_timeout.ToTimedelta().total_seconds()
        )
        for e in events
        if e.HasField("activity_task_scheduled_event_attributes")
    }


class Yielding(Failures):
    """The fake as a platform across a network: each call a step starts with lets the event
    loop run, so the heartbeat beside the step has its turn (the fake alone answers first)."""

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        await asyncio.sleep(0)
        return await super().take(limit, removals_only=removals_only)

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        await asyncio.sleep(0)
        return await super().confirm(works)

    async def failed(self, works: Sequence[Work], reason: str) -> list[Refused]:
        await asyncio.sleep(0)
        return await super().failed(works, reason)


@pytest.mark.parametrize("example", ["per_document", "per_resource"])
async def test_every_step_whose_timeout_is_step_has_the_heartbeat_timeout_and_beats(
    client, example
):
    """The take, the report of a step given up and a removal too: a worker that dies in one
    would hold the run, or the Document, for `step` (§11.10 F)."""
    beats, handles = Beats(), []

    async def run(fake: Failures, store) -> None:
        if example == "per_document":
            owner = IndexActivities(fake, store)
            handles.append(await index_documents(client, owner, interceptors=[beats], beat=30))
        else:
            owner = WikiActivities(fake, store)
            handles.append(
                await generate_wiki(client, owner, ONE_BATCH, interceptors=[beats], beat=30)
            )

    failing, fine = Yielding("put"), Yielding("")
    failing.publish("d1", "r1", "crv-1", b"d1 first")
    fine.publish("d1", "r1", "crv-1", b"d1 first")
    if example == "per_document":
        await run(failing, Breaking("put"))
        index = Index()
        await run(fine, index)
        fine.delete("d1")
        await run(fine, index)
    else:
        await run(failing, BreakingWiki("publish"))
        wiki = Wiki()
        await run(fine, wiki)
        fine.delete("d1")
        await run(fine, wiki)
    assert failing.reasons == ["STEP_FAILED"] and fine.status("d1", "r1").state == "removed"
    main = "write" if example == "per_document" else "generate"
    timeouts = {
        t: s for h in handles for t, s in heartbeat_timeouts((await recorded(h))[1]).items()
    }
    assert {t: s for t, s in timeouts.items() if s} == dict.fromkeys(
        ["take", main, "give_up", "remove"], 30
    )
    assert {kind for kind, _ in beats.sent} == {"take", main, "give_up", "remove"}


class StuckWiki(Wiki):
    """A store whose first read never returns until `release` is set."""

    def __init__(self) -> None:
        super().__init__()
        self.entered, self.release = threading.Event(), threading.Event()

    def held(self, resource_id: str) -> dict[str, WikiEntry]:
        if not self.entered.is_set():
            self.entered.set()
            self.release.wait(LIMIT)
        return super().held(resource_id)


ONE_BATCH = Batching(size=1, window=600, poll=0.1)


async def test_a_generation_temporal_stops_hearing_is_tried_again_at_the_heartbeat_timeout(client):
    fake, wiki, beats = platform(Clock()), StuckWiki(), Beats(dropped=["generate"])
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    begun = asyncio.get_running_loop().time()
    try:
        handle = await generate_wiki(
            client, WikiActivities(fake, wiki), ONE_BATCH, interceptors=[beats], beat=1, step=LIMIT
        )
    finally:
        wiki.release.set()
    assert asyncio.get_running_loop().time() - begun < LIMIT / 2
    [generate] = started((await recorded(handle))[1], "generate")
    assert generate.attempt == 2
    assert generate.last_failure.timeout_failure_info.timeout_type == (
        TimeoutType.TIMEOUT_TYPE_HEARTBEAT
    )
    assert fake.status("d1", "r1").state == "done"


class TimedWiki(BreakingWiki):
    """A store that fails as `BreakingWiki` and notes when each publish was tried."""

    def __init__(self, at: str) -> None:
        super().__init__(at)
        self.tried: list[float] = []

    def publish(self, *args) -> bool:
        self.tried.append(time.monotonic())
        return super().publish(*args)


async def test_a_failed_generation_is_tried_again_after_the_retry_interval_each_time(client):
    fake, wiki = Failures(""), TimedWiki("publish")
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    handle = await generate_wiki(
        client, WikiActivities(fake, wiki), ONE_BATCH, retry_after=2, beat=30
    )
    first, second = (b - a for a, b in zip(wiki.tried, wiki.tried[1:], strict=False))
    assert len(wiki.tried) == 3 and fake.reasons == ["STEP_FAILED"]
    assert 2 <= first <= 3.5 and 2 <= second <= 3.5
    assert heartbeat_timeouts((await recorded(handle))[1]) == {
        "take": 30,
        "generate": 30,
        "give_up": 30,
    }


async def test_a_worker_told_to_stop_hands_its_running_write_to_another_worker_at_once(client):
    """SIGTERM reaches `serve`, which shuts the worker down: the write it was running, its work
    still busy in a thread, is cancelled and tried again elsewhere after the retry interval,
    with neither `beat` nor `step` to wait for."""
    fake, index = platform(Clock()), StuckOnce()
    fake.publish("d1", "r1", "crv-1", b"one")
    queue, activities = uuid.uuid4().hex, IndexActivities(fake, index).activities()

    def worker() -> Worker:
        return Worker(client, task_queue=queue, workflows=[IndexDocuments], activities=activities)

    # a `serve` that installs no handler fails this test, not the whole pytest process
    previous = signal.signal(signal.SIGTERM, lambda *_: None)
    try:
        stopping = asyncio.create_task(serve(worker()))
        run = IndexRun(until_idle=True, retry_after=1, beat=LIMIT, step=LIMIT)
        handle = await client.start_workflow(IndexDocuments.run, run, id=queue, task_queue=queue)
        await until(index.entered.is_set)
        begun = asyncio.get_running_loop().time()
        os.kill(os.getpid(), signal.SIGTERM)
        await asyncio.wait_for(stopping, SOON)  # it does not wait for the thread
        assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL  # `serve` removed its own
        async with worker():
            await asyncio.wait_for(handle.result(), LIMIT)
    finally:
        index.release.set()
        signal.signal(signal.SIGTERM, previous)
    assert asyncio.get_running_loop().time() - begun < LIMIT / 2
    [write] = started((await recorded(handle))[1], "write")
    assert write.attempt == 2
    assert write.last_failure.application_failure_info.type == "WorkerShutdown"
    assert fake.status("d1", "r1").state == "done"


@workflow.defn(name="IndexDocuments")
class Before630(IndexDocuments):
    """`IndexDocuments` scheduling the steps that go through `_step` (`write`, `remove`) as
    before #630: no heartbeat timeout, and Temporal's own wait before a retry; no `give_up`."""

    @workflow.run
    async def run(self, run: IndexRun) -> None:
        await super().run(run)

    async def _step(self, step, work: Work) -> None:
        await workflow.execute_activity_method(
            step,
            work,
            start_to_close_timeout=self.step,
            retry_policy=RetryPolicy(maximum_attempts=3),
        )


@workflow.defn(name="GenerateWiki")
class WikiBefore630(GenerateWiki):
    """`GenerateWiki` scheduling the steps that go through `_step` (`generate`, `remove`) as
    before #630, as `Before630` does."""

    @workflow.run
    async def run(self, run: WikiRun) -> None:
        await super().run(run)

    async def _step(self, step, args: list, works: list[Work]) -> None:
        await workflow.execute_activity_method(
            step,
            args=args,
            start_to_close_timeout=self.step,
            retry_policy=RetryPolicy(maximum_attempts=3),
        )


async def replay_of_a_run_before_630(client, old, current, run, activities) -> tuple:
    """A run of `old` to its end, then its history replayed on `current`: each step's heartbeat
    timeout as recorded, and the replay's failure (None)."""
    queue = uuid.uuid4().hex
    async with Worker(
        client,
        task_queue=queue,
        workflows=[old],
        activities=activities,
        workflow_runner=UnsandboxedWorkflowRunner(),  # the sandbox cannot import this module
    ):
        handle = await client.start_workflow(old.run, run, id=queue, task_queue=queue)
        await asyncio.wait_for(handle.result(), LIMIT)
    history = await handle.fetch_history()
    replayed = await Replayer(workflows=[current]).replay_workflow(
        history, raise_on_replay_failure=False
    )
    return heartbeat_timeouts(list(history.events)), replayed.replay_failure


async def test_a_run_recorded_before_the_heartbeat_replays_on_the_run_with_it(client):
    """A run recorded as before #630 replays on the current `IndexDocuments`: the heartbeat
    timeout and the retry interval are options of a step, not steps, so a copy that takes them
    over needs no new execution and no `workflow.patched`. Recorded the old way: `write`, the
    step this run schedules through `_step`. Not: `take`, scheduled by the inherited loop with
    its heartbeat timeout, and `give_up`, which `Before630` does not schedule and no step here
    fails into. The negative control is
    `test_a_changed_loop_fails_the_replay_of_a_run_the_old_one_recorded`."""
    fake = platform(Clock())
    fake.publish("d1", "r1", "crv-1", b"one")
    beats, failure = await replay_of_a_run_before_630(
        client,
        Before630,
        IndexDocuments,
        IndexRun(until_idle=True),
        IndexActivities(fake, Index()).activities(),
    )
    assert beats["write"] == 0  # recorded without one
    assert failure is None


async def test_a_resource_run_recorded_before_the_heartbeat_replays_on_the_run_with_it(client):
    """A run recorded as before #630 replays on the current `GenerateWiki`, for the same
    reason. Recorded the old way: `generate`, the step this run schedules through `_step`. Not:
    `take`, scheduled by the inherited loop with its heartbeat timeout, and `give_up`, which
    `WikiBefore630` does not schedule and no step here fails into. The negative control is
    `test_a_changed_loop_fails_the_replay_of_a_run_the_old_one_recorded`."""
    fake = platform(Clock())
    fake.publish("d1", "r1", "crv-1", b"d1 first")
    beats, failure = await replay_of_a_run_before_630(
        client,
        WikiBefore630,
        GenerateWiki,
        WikiRun(ONE_BATCH, until_idle=True),
        WikiActivities(fake, Wiki()).activities(),
    )
    assert beats["generate"] == 0  # recorded without one
    assert failure is None
