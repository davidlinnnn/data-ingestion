"""How a step of the example owners (#407) fails: by its class name, never its message (#443,
#459); and how a worker that died in one is noticed: by its heartbeat (#630). Copy it with
either example."""

import asyncio
import functools
import traceback
from collections.abc import Callable, Coroutine
from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError


def without_message(error: Exception) -> ApplicationError:
    """Temporal records an activity's failure in the workflow's history with its message, and
    temporalio logs it; a store's, a model's or a client's message may quote what it was given.
    So the failure leaves by its class name, and the log gets where it happened: the frames'
    files, lines, functions and source lines, no message and no locals, at WARNING as
    temporalio's own line: it fires once per attempt, and a retry may then succeed. temporalio's
    activity logger adds the activity's identifiers in an activity, nothing outside one. Call it
    after the `except` block, not in it: an exception raised while `error` is handled, a failing
    log's too, carries `error` along as its context, message and all; and raise the result
    `from None`, since the caller may itself be in an `except` block."""
    name = type(error).__name__
    trace = "".join(traceback.format_tb(error.__traceback__))
    activity.logger.warning("step failed: %s\n%s", name, trace)
    return ApplicationError(name, type=name)


async def run_in_thread[T](call: Callable[[], T]) -> T:
    """`call` in a thread, off the event loop; its failure without its message. Only an
    `Exception` is wrapped: a `BaseException` such as `asyncio.CancelledError`, which is how
    Temporal cancels the activity, passes through unchanged, so a cancelled activity ends as
    cancelled, not failed."""
    try:
        return await asyncio.to_thread(call)
    except Exception as error:
        failed = error
    raise without_message(failed) from None


def beating[**P, T](
    step: Callable[P, Coroutine[Any, Any, T]],
) -> Callable[P, Coroutine[Any, Any, T]]:
    """The activity `step` with a heartbeat beside it: four in each heartbeat timeout its
    workflow gave it, none without one. A worker that died in the step is then noticed at that
    timeout, not at the step's own (Temporal sends one on in each 0.8 of it). The heartbeat
    shows only that the process and its event loop live: work that blocks goes in a thread
    (`run_in_thread`), or the heartbeat stops with it and a living step is tried again; work
    stuck in a thread is still for the step's own timeout to end. It carries no details: a
    step's last details go back to its workflow with its timeout."""

    @functools.wraps(step)
    async def beside(*args: P.args, **kwargs: P.kwargs) -> T:
        beats = asyncio.create_task(_beats())
        try:
            return await step(*args, **kwargs)
        finally:
            beats.cancel()

    return beside


async def _beats() -> None:
    timeout = activity.info().heartbeat_timeout if activity.in_activity() else None
    while timeout:
        activity.heartbeat()
        await asyncio.sleep(timeout.total_seconds() / 4)
