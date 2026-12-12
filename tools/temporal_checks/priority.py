"""The priority check (#137; guide 6.9 "Temporal", the task queue partitions): with the bulk tier
queued on a task queue, does every normal Activity run first? #131 measured it on a local dev
server (docs/validation/80/t2-tracer-bullet/priority.py); this runs it against TEMPORAL_ADDRESS
and TEMPORAL_NAMESPACE, the platform's namespace, whose dynamic config is the one to check.

    python -m tools.temporal_checks.priority [--trials N]

One trial, on a task queue of its own, kp-check-priority-<run id>-<trial>: it starts 8 workflows
with the platform's bulk priority (admission priority low), then an unversioned worker with one
Activity slot. While the first bulk Activity holds the slot, it starts 2 workflows with the
normal priority and waits until both have their Activity scheduled; then it releases the slot.
The trial passes when the normal Activities ran second and third (positions 1 and 2, in either
order: they share a priority). Temporal
orders tasks by priority within one partition of a task queue only, so with more than one
partition a bulk Activity of another partition can run first: a trial passes by chance as well.

It prints a line per trial, then the verdict, PASS when every trial passed, with the number of
partitions Temporal lists for its queue. It deletes its workflows after each trial and names on
stderr any it could not delete. Its worker is unversioned, so it creates no Worker Deployment and
the platform's promoter never sees it.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import ListTaskQueuePartitionsRequest
from temporalio.client import Client, WorkflowHandle
from temporalio.service import RPCError
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from kp_canonicalization.workflow import priority
from tools.temporal_checks import connection, delete_workflows, new_run_id

PREFIX = "kp-check-priority-"
BULK = 8
NORMAL = 2
LIMIT_S = 60.0  # each wait of a trial


@workflow.defn(name="kp-check-priority")
class Probe:
    @workflow.run
    async def run(self) -> None:
        await workflow.execute_activity(
            "kp-check-priority-work",
            workflow.info().workflow_id,
            start_to_close_timeout=timedelta(minutes=2),
        )


class Slot:
    """The worker's one Activity slot: records the order Activities ran in and holds the first
    until released."""

    def __init__(self) -> None:
        self.ran: list[str] = []
        self.started = asyncio.Event()
        self.released = asyncio.Event()

    @activity.defn(name="kp-check-priority-work")
    async def work(self, workflow_id: str) -> None:
        self.ran.append(workflow_id)
        self.started.set()
        await self.released.wait()


def names(run: str) -> tuple[str, list[str], list[str]]:
    """(task queue, bulk workflow IDs, normal workflow IDs) of one trial."""
    queue = PREFIX + run
    return (
        queue,
        [f"{queue}-bulk-{i}" for i in range(BULK)],
        [f"{queue}-normal-{i}" for i in range(NORMAL)],
    )


def positions(order: Sequence[str], normal: Sequence[str]) -> list[int | None]:
    """Where each normal workflow's Activity ran; None for one that never ran."""
    return [order.index(w) if w in order else None for w in normal]


def verdict(trials: Sequence[Sequence[int | None]], normal: int) -> bool:
    """The normal Activities ran right after the held bulk one, in any order, in every trial."""
    first = set(range(1, normal + 1))
    return bool(trials) and all(len(t) == normal and set(t) == first for t in trials)


async def scheduled(handle: WorkflowHandle) -> bool:
    return bool((await handle.describe()).raw_description.pending_activities)


async def trial(client: Client, run: str) -> tuple[list[int | None], str]:
    """The positions of the normal Activities, and why the trial stopped early, if it did."""
    queue, bulk, normal = names(run)
    slot = Slot()

    async def start(workflow_id: str, admission_priority: str) -> WorkflowHandle:
        return await client.start_workflow(
            Probe.run,
            id=workflow_id,
            task_queue=queue,
            priority=priority(admission_priority),
            execution_timeout=timedelta(minutes=5),
        )

    stopped = ""
    try:
        handles = [await start(w, "low") for w in bulk]
        async with Worker(
            client,
            task_queue=queue,
            workflows=[Probe],
            activities=[slot.work],
            workflow_runner=UnsandboxedWorkflowRunner(),
            max_concurrent_activities=1,
        ):
            try:
                async with asyncio.timeout(LIMIT_S):
                    await slot.started.wait()
                handles += [await start(w, "normal") for w in normal]
                async with asyncio.timeout(LIMIT_S):
                    while not all([await scheduled(h) for h in handles[BULK:]]):
                        await asyncio.sleep(0.1)
                slot.released.set()
                async with asyncio.timeout(LIMIT_S):
                    await asyncio.gather(*(h.result() for h in handles))
            except TimeoutError:
                stopped = f"; stopped after {LIMIT_S:.0f} s without progress"
            finally:
                slot.released.set()  # lets the worker shut down
    finally:
        refused = await delete_workflows(client, bulk + normal)
        if refused:
            print(f"left behind in {client.namespace}: {', '.join(refused)}", file=sys.stderr)
    return positions(slot.ran, normal), stopped


async def partitions(client: Client, queue: str) -> str:
    try:
        listed = await client.workflow_service.list_task_queue_partitions(
            ListTaskQueuePartitionsRequest(
                namespace=client.namespace, task_queue=TaskQueue(name=queue)
            )
        )
    except RPCError as error:
        return f"unknown ({error.message})"
    return str(len(listed.activity_task_queue_partitions))


async def run(client: Client, trials: int, run_id: str | None = None) -> int:
    run = run_id or new_run_id()
    measured = []
    for n in range(1, trials + 1):
        found, stopped = await trial(client, f"{run}-{n}")
        measured.append(found)
        print(f"trial {n}: normal Activities ran at positions {found} of {BULK + NORMAL}{stopped}")
    passed = sum(verdict([t], NORMAL) for t in measured)
    expected = list(range(1, NORMAL + 1))
    print(
        f"{'PASS' if verdict(measured, NORMAL) else 'FAIL'} priority: {passed} of {trials} trials "
        f"ran every normal Activity first (positions {measured}, expected {expected} in any "
        "order); "
        f"partitions {await partitions(client, names(f'{run}-1')[0])}; "
        f"namespace {client.namespace} at {client.service_client.config.target_host}"
    )
    return 0 if verdict(measured, NORMAL) else 1


def at_least_one(value: str) -> int:
    if not value.isdigit() or int(value) < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return int(value)


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.temporal_checks.priority",
        description="Does every normal Activity run before the queued bulk ones? (#569)",
    )
    parser.add_argument("--trials", type=at_least_one, default=3)
    args = parser.parse_args(argv)
    try:
        address, namespace = connection(environ)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    return asyncio.run(_main(address, namespace, args.trials))


async def _main(address: str, namespace: str, trials: int) -> int:
    try:
        client = await Client.connect(address, namespace=namespace)
    except RuntimeError as error:
        print(f"FAIL priority: cannot connect to {address}: {error}")
        return 1
    return await run(client, trials)


if __name__ == "__main__":
    sys.exit(main())
