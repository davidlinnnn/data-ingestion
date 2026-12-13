"""`Handoff` against the platform API (#413): the calls of admission spec §7.4 under `/handoff/v1/`,
and the reads of §5.9: content, artifacts, and a Document's catalog fields and Source Metadata.
An owner's code and tests do not change
when `FakePlatform` is swapped for this client.

Each call is safe to repeat (§7.4: a lost answer is asked again, a report sent again), so a lost
connection, a 429 or a 5xx is sent again through `kp_sdk.transport`; what is still refused raises
kp_sdk.PlatformError, a 409 included: no handoff call answers a bare position. A `take` whose answer
is lost leaves its offers waiting out the wait, and the owner does not see them; a declaration sent
again answers `applied` false once the number is applied, by this call or an earlier sending. A list
longer than the platform's 1000 items goes in several calls, and an empty one makes no call. It
depends on httpx and the standard library only.

What the platform's answers carry beyond the owner interface stays here: an answer's
`write_within_s` becomes `Confirmation.time_left()`, counted from the sending of the attempt that
got the answer (§7.4 Confirmations: never later than the platform's window), each part of a long
list from its own, and a `write` with 0 left on the wire becomes DISCARD; an item `refused` is
returned and logged, one `taken` or `ignored` is not. Each offer taken is logged at INFO with
the take's `trace_id` and the offer's `document_uid`, `resource_id`, `kind`,
`source_revision_id` and `canonical_revision_id`, never its token (#584). The error block of
`failed` and `skipped` (§7.3) is filled from the owner's `reason`: `domain` is the projection's
name, `message` the reason again, `retryable` true for `failed` and false for `skipped`, whose
`cause` goes in `metadata.cause`.
"""

import logging
from collections.abc import Sequence
from typing import Any

import httpx

from kp_sdk import _refused
from kp_sdk.handoff import (
    Confirmation,
    Declared,
    DocumentFields,
    Kind,
    Progress,
    Refused,
    Summary,
    Work,
    _check,
    _confirmation,
    _log_refused,
)
from kp_sdk.projection import ProjectionClient, Served
from kp_sdk.transport import Transport

_MOST = 1000  # items per call (§7.4)

log: logging.Logger = logging.getLogger(__name__)


class HandoffClient:
    """Projection `projection`'s connection to the platform API at `base_url`, with its service
    credential, registered for the projection in `KP_PIPELINES` and for the /read/v1/ reads."""

    def __init__(
        self,
        base_url: str,
        credential: str,
        projection: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # Repeats, waits and timeouts are the transport's defaults: the client's own business.
        self._http = Transport(base_url, credential, transport=transport)
        self._api = ProjectionClient(base_url, credential, transport=transport)
        self._projection = projection

    async def aclose(self) -> None:
        await self._http.aclose()
        await self._api.aclose()

    async def __aenter__(self) -> "HandoffClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        if limit < 1:
            return []
        body: dict[str, Any] = {"limit": min(limit, _MOST)}
        if removals_only:  # only then: an earlier api refuses the field even when false
            body["removals_only"] = True
        response = await self._http.send("POST", "/handoff/v1/offers", json=body)
        offers = _answered(response)["offers"]
        for o in offers:  # what the owner's own lines join the platform's on (#584)
            log.info(
                "offer taken: trace_id=%s document_uid=%s resource_id=%s kind=%s"
                " source_revision_id=%s canonical_revision_id=%s",
                response.headers.get("x-trace-id"), o["document_uid"], o["resource_id"],
                o["kind"], o.get("source_revision_id"), o["canonical_revision_id"],
            )  # fmt: skip
        return [
            Work(
                o["document_uid"],
                o["resource_id"],
                Kind(o["kind"]),
                o["canonical_revision_id"],
                o["token"],
            )
            for o in offers
        ]

    async def content(self, uid: str, canonical_revision_id: str) -> Served:
        return await self._api.content(uid, canonical_revision_id)

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> Served:
        return await self._api.artifact(uid, canonical_revision_id, reference)

    async def document_fields(self, uid: str) -> DocumentFields:
        return await self._api.document_fields(uid)

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        _check(works)
        confirmations = []
        for part in _parts(works):
            body = {"tokens": [w._handle for w in part]}
            response, sent = await self._http.timed("POST", "/handoff/v1/confirmations", json=body)
            listed = _answered(response)["answers"]
            for a in listed:
                confirmations.append(_confirmation(a["answer"], a.get("write_within_s", 0), sent))
        return confirmations

    async def done(self, works: Sequence[Work]) -> list[Refused]:
        return await self._report(works, "done", None)

    async def skipped(self, works: Sequence[Work], reason: str, cause: str) -> list[Refused]:
        error = self._error(reason, retryable=False) | {"metadata": {"cause": cause}}
        return await self._report(works, "skipped", error)

    async def failed(self, works: Sequence[Work], reason: str) -> list[Refused]:
        return await self._report(works, "failed", self._error(reason, retryable=True))

    async def working(
        self, works: Sequence[Work], stage: str | None = None, progress: Progress | None = None
    ) -> None:
        _check(works)
        shown = None if progress is None else vars(progress)
        for part in _parts(works):
            items = [{"token": w._handle, "stage": stage, "progress": shown} for w in part]
            await self._post("/handoff/v1/progress", {"items": items})

    async def declare_reset(self, number: int) -> Declared:
        return _declared(await self._post("/handoff/v1/resets", {"number": number}))

    async def declare_redo(self, number: int) -> Declared:
        return _declared(await self._post("/handoff/v1/redos", {"number": number}))

    async def get_summary(self) -> Summary:
        body = await self._send("GET", "/handoff/v1/summary")
        if "redo_pending" not in body:  # a changeover must not go ahead on a count never made
            raise RuntimeError("summary: no redo_pending: the api is older than this client")
        return Summary(
            owed=body["owed"],
            raising=body["raising"],
            reset_pending=body["reset_pending"],
            redo_pending=body["redo_pending"],
            redo_count=body["redo_count"],
            declarations=body["declarations"],
            registration=body["registration"],
            stopped=body.get("stopped", 0),  # an earlier api stops no record (#479)
        )

    def _error(self, reason: str, retryable: bool) -> dict[str, Any]:
        """The error block of §7.3 from the owner's reason: the projection's name is its domain."""
        return {
            "domain": self._projection,
            "reason": reason,
            "message": reason,
            "retryable": retryable,
        }

    async def _report(
        self, works: Sequence[Work], outcome: str, error: dict | None
    ) -> list[Refused]:
        _check(works)
        extra = {} if error is None else {"error": error}
        reasons = []
        for part in _parts(works):
            items = [{"token": w._handle, "outcome": outcome} | extra for w in part]
            results = (await self._post("/handoff/v1/reports", {"items": items}))["results"]
            reasons += [r.get("reason", "") if r["result"] == "refused" else None for r in results]
        return _log_refused(works, reasons)

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return await self._send("POST", path, json=body)

    async def _send(self, method: str, path: str, **options: Any) -> dict[str, Any]:
        return _answered(await self._http.send(method, path, **options))


def _answered(response: httpx.Response) -> dict[str, Any]:
    if response.is_error:
        raise _refused(response, response.headers.get("x-trace-id"))
    return response.json()


def _parts(works: Sequence[Work]) -> list[Sequence[Work]]:
    return [works[i : i + _MOST] for i in range(0, len(works), _MOST)]


def _declared(body: dict[str, Any]) -> Declared:
    return Declared(applied=body["applied"], records=body["records"])
