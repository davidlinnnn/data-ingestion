"""How a step of the example owners (#407) fails: by its class name, never its message (#443,
#459). Copy it with either example."""

import asyncio
import logging
import traceback
from collections.abc import Awaitable, Callable

from temporalio.exceptions import ApplicationError

from kp_sdk import PlatformError

log = logging.getLogger(__name__)


def without_message(error: Exception) -> ApplicationError:
    """Temporal records an activity's failure in the workflow's history with its message, and
    temporalio logs it; a store's, a model's or a client's message may quote what it was given.
    So the failure leaves by its class name, and the log gets where it happened: the frames'
    files, lines, functions and source lines, no message and no locals, at WARNING as
    temporalio's own line: it fires once per attempt, and a retry may then succeed. Raise the
    result `from None`."""
    name = type(error).__name__
    log.warning("step failed: %s\n%s", name, "".join(traceback.format_tb(error.__traceback__)))
    return ApplicationError(name, type=name)


async def run_in_thread[T](call: Callable[[], T]) -> T:
    """`call` in a thread, off the event loop; its failure without its message."""
    try:
        return await asyncio.to_thread(call)
    except Exception as error:
        raise without_message(error) from None


async def read_platform[T](call: Callable[[], Awaitable[T]]) -> T:
    """A read from the platform. Temporal retries a failure; give_up then reports a
    PlatformError's own reason (§7.4 Reports), anything else as STEP_FAILED."""
    try:
        return await call()
    except PlatformError as error:  # codes only: no message and no cause the platform wrote
        raise ApplicationError(f"{error.status} {error.reason}", error.reason) from None
    except Exception as error:
        raise without_message(error) from None
