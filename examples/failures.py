"""How a step of the example owners (#407) fails: by its class name, never its message (#443,
#459). Copy it with either example."""

import asyncio
import traceback
from collections.abc import Callable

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
