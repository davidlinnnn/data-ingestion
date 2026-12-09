"""What a projection owner codes against (#407): take the Documents the platform offers this
projection, read their Canonical content, report each one. Called from the team's own Temporal
activities (#325 E2); the platform keeps the handoff state (A3, B4), so the owner keeps no read
position and the SDK keeps no ledger.

The owner decides the unit and the parallelism (#325, 2026-12-05): `take` offers Documents one
by one with their Resource; a report takes any number of them, so a Resource run reports its
Documents together at its end (D1, D1′).

Every store write, an update or a removal, follows a `confirm` that answers `write` (#406, the
user's F1 ruling of 2026-12-06), and lands within the confirmation's `time_left()` or is
abandoned. A store that already holds the revision still asks first, then reports `done`
(admission spec §7.4 Reports): a `done` is refused when the last write let through is not at
the token's generation and `seq`.

Obligations that stay with the owner: a Document offered again costs one read of the owner's
store (A2), unless the offer is a REDO; an acknowledged removal means nothing the projection
serves finds the Document under that Resource, a copy kept for going back included, and data
kept marked is deleted for good within 30 days and used again only after a new offer is
confirmed (admission spec §7.4 The owner's obligations; C0 as amended on 2026-12-08); the wait
configured for the projection covers the owner's batching (D3); a
late publish never puts a removed Document back on a page (F2). A team declares a Redo or a
Reset with an integer it raises each time (F7a).

The wire is admission spec §7.4's; `kp_sdk.handoff_client.HandoffClient` speaks it and
`kp_sdk.fake_platform.FakePlatform` keeps the same rules in memory. This module depends on the
standard library only, so a Temporal workflow can load `Work`.
"""

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, NoReturn, Protocol

if TYPE_CHECKING:
    from kp_sdk.projection import Served

log: logging.Logger = logging.getLogger(__name__)


class Kind(StrEnum):
    """Why a Document is offered. `take` offers removals first, then day-to-day updates, then
    bulk work (#325 C5)."""

    REMOVAL = "removal"  # make it unfindable under its Resource, every copy (C0 as amended, E5)
    UPDATE = "update"  # a new revision, or the Document is new to this projection
    REDO = "redo"  # a declared redo, bulk work: do it even if the store holds this revision (C6)
    BULK = "bulk"  # a new projection's first fill (E4), a write after a Reset, a platform refresh


class Answer(StrEnum):
    """`confirm`'s answer for one Document: WRITE, write it now, within the confirmation's
    `time_left()`, and report it; DISCARD, the target changed, the projection was reset, another
    worker writes it or the platform answered with no time left: drop the work, report nothing;
    DONE, already acknowledged: report nothing. A WRITE may still have no time left by the
    moment of the write: the time is always read at the write."""

    WRITE = "write"
    DISCARD = "discard"
    DONE = "done"


@dataclass(frozen=True)
class Confirmation:
    """`confirm`'s answer for one Work, and for a WRITE the time its store write has."""

    answer: Answer
    _ends: float = field(default=0.0, repr=False, compare=False)  # on `_clock`
    _clock: Callable[[], float] = field(default=time.monotonic, repr=False, compare=False)

    def time_left(self) -> float:
        """Seconds left for the store write, counted from the sending of the call that got this
        answer, at least 0: read it when the store's transaction opens and write nothing below a
        second. It is a reading of this process's clock, not for passing between activities."""
        return max(0.0, self._ends - self._clock())

    def __reduce__(self) -> NoReturn:
        raise TypeError(
            "A Confirmation stays in the activity that confirmed: its time is this process's"
            " clock. Pass the Work and confirm again where the write happens."
        )


@dataclass(frozen=True)
class Work:
    """One Document handed to this projection: write `canonical_revision_id` for `resource_id`,
    or remove it from `resource_id` (`kind` REMOVAL, revision None). Report it back as it is:
    the report answers this offer."""

    uid: str
    resource_id: str
    kind: Kind
    canonical_revision_id: str | None
    _handle: str = field(default="", repr=False, compare=False)  # opaque; the wire's (#406)


@dataclass(frozen=True)
class DocumentFields:
    """A Document's `title`, `source_url` and Source Metadata as the Source last set them, each
    None where it set none (admission spec §6.5). Show them only to a reader who may read the
    Document's content, remove them with it on a removal under the same conditions (admission
    spec §7.4 The owner's obligations; C0 as amended on 2026-12-08), and keep them out of a
    workflow's history, logs, metrics and traces: read them in the activity that writes. Their
    values stay out of the repr."""

    title: str | None = field(repr=False)
    source_url: str | None = field(repr=False)
    metadata: dict[str, Any] | None = field(repr=False)  # any JSON value under a key


@dataclass(frozen=True)
class Refused:
    """A report the platform refused: `UNCONFIRMED`, a `done` when the last write let through is not
    at the token's generation and `seq`, or `REMOVAL_NOT_SKIPPABLE`. A defect in
    the owner's program, or a report overtaken by a newer write: it changes nothing, and the
    Document is offered again (§7.4 Reports)."""

    work: Work
    reason: str


@dataclass(frozen=True)
class Declared:
    """A declaration's answer: `applied`, with the records it affects, or not, for the integer
    last applied."""

    applied: bool
    records: int


@dataclass(frozen=True)
class Summary:
    """The projection's handoff as the platform holds it (§7.4 Declarations): the records owed
    by kind (`removal`, `update`, `redo`, `bulk`); `raising`, Documents a recorded Knowledge
    Profile change or Redo has not reached yet; `reset_pending`, records not acknowledged since
    the last Reset; `redo_pending`, records the last Redo reached and not acknowledged since,
    whatever kind they are offered as: a team that changes over to a copy a Redo fills waits for
    `raising`, `redo_pending` and `reset_pending` to be 0; `redo_count`, what a Redo declared
    now would affect; the integer last applied of each declaration (`reset`, `redo`); the
    projection's `registration` (`wait_s`, `removal_wait_s`, `write_window_s` and, from #479,
    `max_failed_reports`); and `stopped`, records the platform offers no more after
    `max_failed_reports` deliveries of one write ended without success, by a `failed` report or
    by silence (#507), until a new revision, a Redo or a Reset (0 from an api older than #479)."""

    owed: dict[str, int]
    raising: int
    reset_pending: int
    redo_pending: int
    redo_count: int
    declarations: dict[str, int]
    registration: dict[str, int]
    stopped: int = 0


@dataclass(frozen=True)
class Progress:
    """How far a long piece of work is, as the Source sees it."""

    done: int
    total: int
    unit: str


class Handoff(Protocol):
    """A projection's connection to the platform. Several workers may share a projection: a
    Document is with one of them at a time (E3). A Document not reported within the projection's
    configured wait, one for removals and one for writes, is offered again (B4, B5, F6)."""

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        """Up to `limit` Documents now owed, removals first; empty when none is. With
        `removals_only`, only removals (REMOVAL), in the same order; it is a take as any other
        for the platform's alert of no take. An api older than this parameter refuses it:
        PlatformError 400 `INVALID_ARGUMENT`. A take whose answer is lost leaves its offers
        waiting out the wait; the owner does not see them."""
        ...

    async def content(self, uid: str, canonical_revision_id: str) -> "Served":
        """The Canonical content of that exact revision, as `ProjectionClient.content`."""
        ...

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> "Served":
        """An artifact the revision's content lists, as `ProjectionClient.artifact`."""
        ...

    async def document_fields(self, uid: str) -> DocumentFields:
        """The Document's `title`, `source_url` and Source Metadata as they are now, not as of
        a revision. A change of only these is offered to no projection: the next read sees it.
        A deleted Document raises PlatformError `DOCUMENT_DELETED` (410), an unknown one
        `DOCUMENT_NOT_FOUND` (404)."""
        ...

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        """One confirmation per Work, in order; ask right before the store write, removal
        included, and also when the store already holds the revision. After WRITE the write
        lands within `time_left()`, read at the write, or is abandoned; `working` does not
        extend it. The platform's answer of a write with no time left comes back as DISCARD,
        but a WRITE may still have none left by the write."""
        ...

    async def done(self, works: Sequence[Work]) -> list[Refused]:
        """Each written after `confirm` answered `write` for it (what is published reflects it,
        D1′), or each removal made unfindable under its Resource, a copy kept for going back
        included (C0 as amended). This is the acknowledgement (B4).
        Returns the refused ones, also logged at WARNING; an empty list sends nothing."""
        ...

    async def skipped(self, works: Sequence[Work], reason: str, cause: str) -> list[Refused]:
        """Each is deliberately not written; an acknowledgement too. `cause` names who acts,
        such as `source`. A removal cannot be skipped. Returns the refused ones, as `done`."""
        ...

    async def failed(self, works: Sequence[Work], reason: str) -> list[Refused]:
        """Each failed for `reason`, the owner's own word; offered again later, each time
        after a longer interval (B6). An old revision may stay published (D2). Returns the
        refused ones, as `done`."""
        ...

    async def working(
        self, works: Sequence[Work], stage: str | None = None, progress: Progress | None = None
    ) -> None:
        """Each is still in progress: not offered again for another wait (B5). The Source
        sees `stage` and `progress`. While a later revision of the Document waits behind the
        offer (a kept offer, §7.4 Kept offers), the offer lasts no later than its keep end,
        the first keep plus the registered wait, and neither is shown."""
        ...

    async def declare_reset(self, number: int) -> Declared:
        """Reset (B3′, F8): every acknowledgement of the projection is void, and every
        Document, removals included, is offered again. For a store restored from a backup, and
        for acknowledgements a program error made untrue, once it is fixed. `number` is the team's
        integer for its Resets, from 1, raised each time: the same again is not applied, a lower
        one raises PlatformError `DECLARATION_STALE` (409), below 1 `INVALID_ARGUMENT` (400).
        `applied` false means this number is applied, by this call or an earlier sending of
        it: read `get_summary().declarations`."""
        ...

    async def declare_redo(self, number: int) -> Declared:
        """Redo (C6): every Document whose target is a revision is offered again as REDO; the
        acknowledgements stay true and no removal is offered again. Deploy the new program
        first. `number` as for `declare_reset`, counted apart."""
        ...

    async def get_summary(self) -> Summary:
        """The projection's handoff as the platform holds it; changes nothing. Raises
        RuntimeError when the api's summary has no `redo_pending` (an api older than this SDK):
        a deployment error to fix, not an answer of the platform to retry, and never a 0 a
        changeover could go ahead on."""
        ...


def _check(works: Sequence[Work]) -> None:
    if any(not work._handle for work in works):
        raise ValueError("Report each Work as take gave it, not one built by the owner.")


def _confirmation(
    answer: str, write_within_s: float, sent: float, clock: Callable[[], float] = time.monotonic
) -> Confirmation:
    """The wire's answer to a confirmation sent at `sent` on `clock`; an unknown answer raises
    ValueError. A write the platform answered with no time left is a discard: nothing could
    land in it. A computed 0 later is not: a held revision is still acknowledged after it."""
    if answer == Answer.WRITE and write_within_s <= 0:
        return Confirmation(Answer.DISCARD)
    return Confirmation(Answer(answer), sent + write_within_s, clock)


def _log_refused(works: Sequence[Work], reasons: Sequence[str | None]) -> list[Refused]:
    """The refused reports, each logged with the record's identifiers, never its token."""
    refused = [Refused(w, r) for w, r in zip(works, reasons, strict=True) if r is not None]
    for r in refused:
        log.warning(
            "report refused: %s document_uid=%s resource_id=%s canonical_revision_id=%s kind=%s",
            r.reason,
            r.work.uid,
            r.work.resource_id,
            r.work.canonical_revision_id,
            r.work.kind,
        )
    return refused
