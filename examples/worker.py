"""The entry point of an example owner's worker (#630): it runs the worker until the process is
told to stop, then shuts it down. Copy it with either example.

Kubernetes stops a pod with SIGTERM. A Python process that does not handle it ends at once
(by pid_namespaces(7), as process 1 of a container it is not given the signal, and is killed
when the pod's grace period ends; not measured here), and Temporal tries each step it was
running again its heartbeat timeout after its last heartbeat and then the workflow's retry
interval. A worker that shuts down cancels its running steps instead, and Temporal tries each
again on another worker after the workflow's retry interval, as one failed attempt of the
step's three. Work in a thread is not stopped by the cancel: the process ends when the thread
does, or when the pod's grace period ends. `Worker`'s `graceful_shutdown_timeout` gives running
steps that long to end before they are cancelled; keep it below the pod's grace period."""

import asyncio
import signal

from temporalio.worker import Worker


async def serve(worker: Worker) -> None:
    """Runs `worker` until the process gets SIGTERM or SIGINT, then shuts it down."""
    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        async with worker:  # leaving it shuts the worker down
            await stop.wait()
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)
