"""#476: what happens in the worker to an async activity that outlasts its start_to_close
timeout and never heartbeats, as a removals-only take cut off at `removal_poll` would:

    .venv/bin/python docs/validation/476/cutoff.py

One activity sleeps 20 s under a 2 s timeout and one attempt, on a Temporal dev server.
Prints what the workflow saw and whether the coroutine ran on or was cancelled, and when."""
import asyncio, shutil, time, uuid
from datetime import timedelta
from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

T0 = [0.0]
seen = []

@activity.defn
async def hang() -> None:
    T0[0] = time.monotonic()
    try:
        await asyncio.sleep(20)
        seen.append(("ran on to the end", round(time.monotonic() - T0[0], 1)))
    except asyncio.CancelledError:
        seen.append(("cancelled", round(time.monotonic() - T0[0], 1), str(activity.cancellation_details())))
        raise

@workflow.defn
class W:
    @workflow.run
    async def run(self) -> str:
        try:
            await workflow.execute_activity(hang, start_to_close_timeout=timedelta(seconds=2),
                                            retry_policy=RetryPolicy(maximum_attempts=1))
        except ActivityError as e:
            return f"workflow saw {type(e.cause).__name__}"
        return "done"

async def main():
    async with await WorkflowEnvironment.start_local(dev_server_existing_path=shutil.which("temporal")) as env:
        q = uuid.uuid4().hex
        async with Worker(env.client, task_queue=q, workflows=[W], activities=[hang], workflow_runner=UnsandboxedWorkflowRunner()):
            print(await env.client.execute_workflow(W.run, id=q, task_queue=q))
            await asyncio.sleep(5)
            print(seen)

asyncio.run(main())
