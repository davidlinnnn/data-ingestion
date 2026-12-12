"""The reads a projection makes besides the handoff: the two Canonical content reads (#268,
admission spec §5.9), a Document's catalog fields and Source Metadata (#443, §5.9) and, for a
projection's query side, the Resources a user may read
(`readable`, authorization guide §5).

`crv_` revision IDs, `resource_id` and the image references inside content are opaque strings:
nothing here parses them.

Every call is safe to repeat, so a lost connection, a 429 or a 5xx is sent again, after its
Retry-After when it has one; what is still refused raises kp_sdk.PlatformError. Two
exceptions: `503 CONTENT_MISSING` raises at once, since no wait repairs lost data (spec §5.9),
and `readable` gets one more listing from the first page, as the guide allows. It depends on
httpx and the standard library only.
"""

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from kp_sdk import PlatformError, _refused
from kp_sdk.handoff import DocumentFields
from kp_sdk.transport import Transport, repeatable

log: logging.Logger = logging.getLogger(__name__)

DOCUMENT = "/read/v1/documents/{uid}"
CONTENT = "/read/v1/documents/{uid}/revisions/{crv}"
ARTIFACT = "/read/v1/documents/{uid}/revisions/{crv}/artifacts/{reference}"
AUTHZ_TIMEOUT_S = 1.0  # above the platform's 500 ms, so its 503 comes first (guide §5.12)


@dataclass(frozen=True)
class Served:
    """A Canonical content or artifact read whose body has the recorded size and SHA-256."""

    body: bytes
    sha256: str  # the recorded one, lowercase hex
    source_revision_created_at: str  # RFC 3339 UTC: the time a reader's results carry


class ProjectionClient:
    """A projection's client of the platform API at `base_url`, with its service credential,
    registered in `KP_AUTHZ_PEP_CREDENTIALS` for the /read/v1/ routes (spec §7.4) and the /authz/v1/
    routes (deployment document § 4.1)."""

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
        self._transport = Transport(
            base_url,
            credential,
            attempts=attempts,
            timeout=timeout,
            transport=transport,
            sleep=sleep,
        )
        self.http: httpx.AsyncClient = self._transport.http

    async def aclose(self) -> None:
        await self.http.aclose()

    # Canonical content (#268)

    async def content(self, uid: str, canonical_revision_id: str) -> Served:
        """The Canonical content object of that exact revision. A short body is read again; a
        lost object, or a body of another SHA-256, raises `CONTENT_MISSING` (503) at once."""
        path = CONTENT.format(uid=_q(uid), crv=_q(canonical_revision_id))
        return await self._read(path)

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> Served:
        """An artifact the revision's content lists, by its opaque reference; as `content`."""
        path = ARTIFACT.format(uid=_q(uid), crv=_q(canonical_revision_id), reference=_q(reference))
        return await self._read(path)

    async def document_fields(self, uid: str) -> DocumentFields:
        """The Document's `title`, `source_url` and Source Metadata as they are now (spec §5.9,
        §6.5); a refusal raises PlatformError with the read's reason."""
        body = (await self._call("GET", DOCUMENT.format(uid=_q(uid)))).json()
        return DocumentFields(body["title"], body["source_url"], body["metadata"])

    async def _read(self, path: str) -> Served:
        response = await self._call("GET", path, check_length=True)
        recorded = response.headers.get("x-content-sha256")
        created_at = response.headers.get("x-source-revision-created-at")
        if recorded is None or created_at is None:  # nothing to check the body against
            raise _unchecked(response, "headers missing")
        if hashlib.sha256(response.content).hexdigest() != recorded:
            raise _unchecked(response, "SHA-256 differs")
        return Served(response.content, recorded, created_at)

    # The authz API, for a projection's query side (authorization guide §5)

    async def readable(
        self, user: str, actor: str | None = None, headers: dict[str, str] | None = None
    ) -> list[str]:
        """Every Resource `user` may read: all pages of `list_resources` (guide §5.4), with
        `actor` the agent application that asks for the user and `headers` the caller's
        `traceparent` and `x-request-id` (§5.9, §5.11). Anything but a 200, a lost connection
        or a timeout reads once more from the first page, then raises PlatformError: the
        caller gives no content (§5.6). Each answer is used once (§5.8)."""
        body: dict[str, Any] = {"subject": {"type": "user", "id": user}, "action": "read"}
        if actor:
            body["actor"] = {"type": "client", "id": actor}
        for attempt in (1, 2):
            try:
                return await self._list_all(body, headers or {})
            except PlatformError as error:
                if attempt == 2:
                    raise
                log.warning("list_resources: %s %s (trace_id %s); from the first page again",
                            error.status, error.reason, error.trace_id)  # fmt: skip
        raise AssertionError("unreachable")

    async def _list_all(self, body: dict[str, Any], headers: dict[str, str]) -> list[str]:
        ids: list[str] = []
        cursor = None
        while True:
            page = body | ({"cursor": cursor} if cursor else {})
            try:
                response = await self.http.post(
                    "/authz/v1/list_resources", json=page, headers=headers, timeout=AUTHZ_TIMEOUT_S
                )
            except httpx.TransportError as error:  # a timeout too: no decision (§5.6)
                raise PlatformError(0, "UNREACHABLE", type(error).__name__, None) from error
            trace_id = response.headers.get("x-trace-id")
            if response.status_code != 200:
                raise _refused(response, trace_id)
            answer = response.json()
            log.info(
                "resources listed: decision_id=%s trace_id=%s count=%s",
                answer["decision_id"],
                trace_id,
                len(answer["resource_ids"]),
            )
            ids += answer["resource_ids"]
            if not (cursor := answer.get("next_cursor")):  # an empty page is not the end
                return ids

    async def _call(
        self, method: str, path: str, check_length: bool = False, **options: Any
    ) -> httpx.Response:
        """`check_length`: a body short of its Content-Length is repeated like a lost connection.
        A lost object is not repeated (spec §5.9)."""
        response = await self._transport.send(method, path, check_length, _repeat, **options)
        if response.is_error:
            raise _refused(response, response.headers.get("x-trace-id"))
        return response


def _repeat(response: httpx.Response) -> bool:
    return repeatable(response) and not _content_missing(response)


def _q(segment: str) -> str:
    return quote(segment, safe="")


def _unchecked(response: httpx.Response, message: str) -> PlatformError:
    """A 200 whose body cannot be shown to be the recorded one: handled as lost (spec §5.9)."""
    trace_id = response.headers.get("x-trace-id")
    log.warning("content read: %s (trace_id %s)", message, trace_id)
    return PlatformError(503, "CONTENT_MISSING", message, trace_id)


def _content_missing(response: httpx.Response) -> bool:
    """Storage lost the object: nothing in the pilot repairs it, so no wait helps (spec §5.9)."""
    try:
        return response.json()["error"]["details"][0]["reason"] == "CONTENT_MISSING"
    except (ValueError, KeyError, TypeError, IndexError):
        return False
