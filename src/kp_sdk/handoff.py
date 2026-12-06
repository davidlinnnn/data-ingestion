"""What a projection owner codes against (#407): take the Documents the platform offers this
projection, read their Canonical content, report each one. Called from the team's own Temporal
activities (#325 E2); the platform keeps the handoff state (A3, B4), so the owner keeps no read
position and the SDK keeps no ledger.

The owner decides the unit and the parallelism (#325, 2026-12-05): `take` offers Documents one
by one with their Resource; a report takes any number of them, so a Resource run reports its
Documents together at its end (D1, D1′).

Every store write, an update or a removal, follows a `confirm` that answers `write` (#406, the
user's F1 ruling of 2026-12-06), and lands within the answer's `write_within` seconds or is
abandoned. A store that already holds the revision still asks first, then reports `done`
(admission spec §7.4 Reports): a `done` with no write let through for that offer is refused.

Obligations that stay with the owner: a Document offered again costs one read of the owner's
store (A2), unless the offer is a REDO; an acknowledged removal means every copy the team holds
is cleared (C0); the wait configured for the projection covers the owner's batching (D3); a
late publish never puts a removed Document back on a page (F2). A team declares a Redo or a
Reset with an integer it raises each time (F7a), not from its processing code.

The wire is admission spec §7.4's; `kp_sdk.handoff_client.HandoffClient` speaks it and
`kp_sdk.fake_platform.FakePlatform` keeps the same rules in memory. This module depends on the
standard library only, so a Temporal workflow can load `Work`.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar, Protocol

if TYPE_CHECKING:
    from kp_sdk.projection import Served

log = logging.getLogger(__name__)


class Kind(StrEnum):
    """Why a Document is offered. `take` offers removals first, then day-to-day updates, then
    bulk work (#325 C5)."""

    REMOVAL = "removal"  # clear it from every copy the team holds (C0, E5)
    UPDATE = "update"  # a new revision, or the Document is new to this projection
    REDO = "redo"  # a declared redo, bulk work: do it even if the store holds this revision (C6)
    BULK = "bulk"  # acknowledgements declared void, or this projection's first fill (B3′, E4)


@dataclass(frozen=True)
class Answer:
    """`confirm`'s answer for one Document, compared by `value` alone: `Answer.WRITE`, write it
    now and report it; `Answer.DISCARD`, the target changed, the projection was reset or another
    worker writes it: drop the work, report nothing; `Answer.DONE`, already acknowledged: report
    nothing. `write_within` is the seconds left from the moment `confirm` returned: the write
    lands by then or is abandoned, and 0 (always so for `discard` and `done`) leaves no time."""

    value: str  # write, discard, done
    write_within: float = field(default=0.0, compare=False)

    WRITE: ClassVar["Answer"]
    DISCARD: ClassVar["Answer"]
    DONE: ClassVar["Answer"]


Answer.WRITE, Answer.DISCARD, Answer.DONE = Answer("write"), Answer("discard"), Answer("done")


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
class Refused:
    """A report the platform refused: `UNCONFIRMED`, a `done` with no write let through for that
    offer, or `REMOVAL_NOT_SKIPPABLE`. A defect in the owner's program, or a report overtaken by
    a newer write: it changes nothing, and the Document is offered again (§7.4 Reports)."""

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
    the last Reset; `redo_count`, what a Redo declared now would affect; the integer last applied
    of each declaration (`reset`, `redo`); and the projection's `configured` values (`wait_s`,
    `removal_wait_s`, `write_window_s`)."""

    owed: dict[str, int]
    raising: int
    reset_pending: int
    redo_count: int
    declarations: dict[str, int]
    configured: dict[str, int]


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

    async def take(self, limit: int = 1) -> list[Work]:
        """Up to `limit` Documents now owed, removals first; empty when none is."""
        ...

    async def content(self, uid: str, canonical_revision_id: str) -> "Served":
        """The Canonical content of that exact revision, as `ProjectionClient.content`."""
        ...

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> "Served":
        """An artifact the revision's content lists, as `ProjectionClient.artifact`."""
        ...

    async def confirm(self, works: Sequence[Work]) -> list[Answer]:
        """One answer per Work, in order; ask right before the store write, removal included,
        and also when the store already holds the revision. After `write` the write lands
        within the answer's `write_within` or is abandoned; `working` does not extend it."""
        ...

    async def done(self, works: Sequence[Work]) -> list[Refused]:
        """Each written after `confirm` answered `write` for it (what is published reflects it,
        D1′), or each removal cleared from every copy (C0). This is the acknowledgement (B4).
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
        sees `stage` and `progress`."""
        ...

    async def declare_reset(self, n: int) -> Declared:
        """Reset (B3′, F8): every acknowledgement of the projection is void, and every
        Document, removals included, is offered again. For a store restored from a backup, and
        for acknowledgements a program error made untrue, once it is fixed. `n` is the team's
        integer for its Resets, from 1, raised each time: the same again is not applied, a lower
        one raises PlatformError `DECLARATION_STALE` (409)."""
        ...

    async def declare_redo(self, n: int) -> Declared:
        """Redo (C6): every Document whose target is a revision is offered again as REDO; the
        acknowledgements stay true and no removal is offered again. Deploy the new program
        first. `n` as for `declare_reset`, counted apart."""
        ...

    async def get_summary(self) -> Summary:
        """The projection's handoff as the platform holds it; changes nothing."""
        ...


def _check(works: Sequence[Work]) -> None:
    if any(not work._handle for work in works):
        raise ValueError("Report each Work as take gave it, not one built by the owner.")


def _refused(works: Sequence[Work], reasons: Sequence[str | None]) -> list[Refused]:
    """The refused reports, each logged with the record's identifiers, never its token."""
    refused = [Refused(w, r) for w, r in zip(works, reasons, strict=True) if r is not None]
    for r in refused:
        log.warning(
            "report refused: %s document_uid=%s resource_id=%s canonical_revision_id=%s kind=%s",
            r.reason, r.work.uid, r.work.resource_id, r.work.canonical_revision_id, r.work.kind,
        )  # fmt: skip
    return refused
