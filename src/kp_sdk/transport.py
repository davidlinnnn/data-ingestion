"""The HTTP calls of the projection clients (#413): one connection to the platform API with a
service credential, and the repeat of a call that is safe to send again. What an answer means
is the caller's: this returns it, an error answer included. It depends on httpx and the standard
library only."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from kp_sdk import PlatformError

log: logging.Logger = logging.getLogger(__name__)


def repeatable(response: httpx.Response) -> bool:
    return response.status_code == 429 or response.status_code >= 500


class Transport:
    """Calls to the platform API at `base_url` with `credential`, each sent at most `attempts`
    times."""

    def __init__(
        self,
        base_url: str,
        credential: str,
        *,
        attempts: int = 5,
        timeout: float = 60,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.http: httpx.AsyncClient = httpx.AsyncClient(
            base_url=base_url,
            headers={"authorization": f"Bearer {credential}"},
            timeout=timeout,
            transport=transport,
        )
        self._attempts, self._sleep = attempts, sleep

    async def aclose(self) -> None:
        await self.http.aclose()

    async def send(
        self,
        method: str,
        path: str,
        check_length: bool = False,
        repeat: Callable[[httpx.Response], bool] = repeatable,
        **options: Any,
    ) -> httpx.Response:
        return (await self.timed(method, path, check_length, repeat, **options))[0]

    async def timed(
        self,
        method: str,
        path: str,
        check_length: bool = False,
        repeat: Callable[[httpx.Response], bool] = repeatable,
        **options: Any,
    ) -> tuple[httpx.Response, float]:
        """`send`'s answer, and the `time.monotonic()` instant the attempt that got it was sent.
        The first answer not to repeat. A lost connection, a body short of its Content-Length
        (`check_length`) and an answer `repeat` accepts (429 and 5xx by default) are sent again,
        after its Retry-After or a doubling wait; the last attempt's answer is returned as it
        is, and a connection lost at the last raises PlatformError `UNREACHABLE` (status 0)."""
        for attempt in range(1, self._attempts + 1):
            last = attempt == self._attempts
            try:
                sent = time.monotonic()
                response = await self.http.request(method, path, **options)
                if check_length and response.is_success and _short(response):
                    raise httpx.ReadError("body shorter than Content-Length")
            except httpx.TransportError as error:
                if last:
                    raise PlatformError(0, "UNREACHABLE", type(error).__name__, None) from error
                log.warning("%s: %s; repeating", method, type(error).__name__)
                await self._sleep(2**attempt)
                continue
            if repeat(response) and not last:
                wait = response.headers.get("retry-after", "")
                trace_id = response.headers.get("x-trace-id")
                log.warning(
                    "%s: %s; repeating (trace_id %s)", method, response.status_code, trace_id
                )
                await self._sleep(int(wait) if wait.isdecimal() else 2**attempt)
                continue
            return response, sent
        raise AssertionError("unreachable")


def _short(response: httpx.Response) -> bool:
    # An encoded body's Content-Length is not its decoded size; its SHA-256 still checks it.
    if "content-encoding" in response.headers:
        return False
    return len(response.content) < int(response.headers.get("content-length") or 0)
