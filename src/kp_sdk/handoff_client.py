"""`Handoff` against the platform API (#413): the calls of admission spec §7.4 under
`/handoff/v1/`, and the content reads of §5.9 through `ProjectionClient`. An owner's code and
tests do not change when `FakePlatform` is swapped for this client.

Each call is safe to repeat (§7.4: a lost answer is asked again, a report sent again), so a lost
connection, a 429 or a 5xx is sent again as `ProjectionClient` does; what is still refused
raises kp_sdk.PlatformError. A list longer than the platform's 1000 items goes in several calls,
and an empty one makes no call. It depends on httpx and the standard library only.

What the platform's answers carry beyond the owner interface stays here: an answer's
`write_within_s` becomes `Answer.write_within`, counted from when the confirmation was sent
(§7.4 Confirmations); an item `refused` is returned and logged, one `taken` or `ignored` is not.
The error block of `failed` and `skipped` (§7.3) is filled from the owner's `reason`: `domain`
is the projection's name, `message` the reason again, `retryable` true for `failed` and false
for `skipped`, whose `cause` goes in `metadata.cause`.
"""

import time
from collections.abc import Sequence
from typing import Any

import httpx

from kp_sdk.handoff import (
    Answer,
    Declared,
    Kind,
    Progress,
    Refused,
    Summary,
    Work,
    _check,
    _refused,
)
from kp_sdk.projection import ProjectionClient, Served

_MOST = 1000  # items per call (§7.4)


class HandoffClient:
    """Projection `projection`'s connection to the platform API at `base_url`, with its service
    credential, registered for the projection in `KP_PIPELINES` and for the content reads."""

    def __init__(
        self,
        base_url: str,
        credential: str,
        projection: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # Repeats, waits and timeouts are ProjectionClient's defaults: the client's own business.
        self._api = ProjectionClient(base_url, credential, projection, transport=transport)
        self._projection = projection

    async def aclose(self) -> None:
        await self._api.aclose()

    async def take(self, limit: int = 1) -> list[Work]:
        if limit < 1:
            return []
        body = {"limit": min(limit, _MOST)}
        offers = (await self._post("/handoff/v1/offers", body))["offers"]
        return [
            Work(
                o["document_uid"],
                o["resource_id"],
                Kind(o["kind"]),
                o["canonical_revision_id"],
                o["token"],
            )  # fmt: skip
            for o in offers
        ]

    async def content(self, uid: str, canonical_revision_id: str) -> Served:
        return await self._api.content(uid, canonical_revision_id)

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> Served:
        return await self._api.artifact(uid, canonical_revision_id, reference)

    async def confirm(self, works: Sequence[Work]) -> list[Answer]:
        _check(works)
        answers = []
        for part in _parts(works):
            sent = time.monotonic()
            body = {"tokens": [w._handle for w in part]}
            listed = (await self._post("/handoff/v1/confirmations", body))["answers"]
            left = sent - time.monotonic()  # the owner's deadline is the sending plus the answer
            for a in listed:
                answers.append(Answer(a["answer"], max(0.0, a.get("write_within_s", 0) + left)))
        return answers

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

    async def declare_reset(self, n: int) -> Declared:
        return _declared(await self._post("/handoff/v1/resets", {"number": n}))

    async def declare_redo(self, n: int) -> Declared:
        return _declared(await self._post("/handoff/v1/redos", {"number": n}))

    async def get_summary(self) -> Summary:
        body = (await self._api._call("GET", "/handoff/v1/summary")).json()
        return Summary(
            owed=body["owed"],
            raising=body["raising"],
            reset_pending=body["reset_pending"],
            redo_count=body["redo_count"],
            declarations=body["declarations"],
            configured=body["registration"],
        )

    def _error(self, reason: str, retryable: bool) -> dict[str, Any]:
        """The error block of §7.3 from the owner's reason: the projection's name is its domain."""
        return {"domain": self._projection, "reason": reason, "message": reason,
                "retryable": retryable}  # fmt: skip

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
        return _refused(works, reasons)

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        return (await self._api._call("POST", path, json=body)).json()


def _parts(works: Sequence[Work]) -> list[Sequence[Work]]:
    return [works[i : i + _MOST] for i in range(0, len(works), _MOST)]


def _declared(body: dict[str, Any]) -> Declared:
    # What `records` is when nothing was applied the spec leaves open; 0 when it is absent.
    return Declared(applied=body["applied"], records=body.get("records") or 0)
