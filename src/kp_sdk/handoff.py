"""What a projection owner codes against (#407): take the Documents the platform offers this
projection, read their Canonical content, report each one. Called from the team's own Temporal
activities (#325 E2); the platform keeps the handoff state (A3, B4), so the owner keeps no read
position and the SDK keeps no ledger.

The owner decides the unit and the parallelism (#325, 2026-12-05): `take` offers Documents one
by one with their Resource; a report takes any number of them, so a Resource run reports its
Documents together at its end (D1, D1′).

Every store write, an update or a removal, follows a `confirm` that answers `write` (#406, the
user's F1 ruling of 2026-12-06), and lands within the confirmed time or is abandoned.

Obligations that stay with the owner: a Document offered again costs one read of the owner's
store (A2), unless the offer is a REDO; an acknowledged removal means every copy the team holds
is cleared (C0); the wait configured for the projection covers the owner's batching (D3).

The wire is #406's and #408's: everything below the method signatures may change, the
signatures not. This module depends on the standard library only, so a Temporal workflow can
load `Work`.
"""

import argparse
import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from kp_sdk.projection import Served


class Kind(StrEnum):
    """Why a Document is offered. `take` offers removals first, then day-to-day updates, then
    bulk work (#325 C5)."""

    REMOVAL = "removal"  # clear it from every copy the team holds (C0, E5)
    UPDATE = "update"  # a new revision, or the Document is new to this projection
    REDO = "redo"  # a declared redo, bulk work: do it even if the store holds this revision (C6)
    BULK = "bulk"  # a declared restore, or this projection's first fill (B3′, E4)


class Answer(StrEnum):
    """`confirm`'s answer for one Document."""

    WRITE = "write"  # write it now, within the confirmed time, then report it
    DISCARD = "discard"  # this offer expired or was superseded: drop the work, report nothing
    DONE = "done"  # already written and acknowledged: report nothing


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
class Progress:
    """How far a long piece of work is, as the Source sees it."""

    done: int
    total: int
    unit: str


class Handoff(Protocol):
    """A projection's connection to the platform. Several workers may share a projection: a
    Document is with one of them at a time (E3). A Document not reported within the projection's
    configured wait is offered again (B4, B5)."""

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
        """One answer per Work, in order; ask right before the store write, removal included.
        After `write` the write lands within the confirmed time, a value the projection is
        configured with, or is abandoned; `working` does not extend that time."""
        ...

    async def done(self, works: Sequence[Work]) -> None:
        """Each written after `confirm` (what is published reflects it, D1′), or each removal
        cleared from every copy (C0). This is the acknowledgement (B4)."""
        ...

    async def skipped(self, works: Sequence[Work], reason: str, cause: str) -> None:
        """Each is deliberately not written; an acknowledgement too. `cause` names who acts,
        such as `source`."""
        ...

    async def failed(self, works: Sequence[Work], reason: str) -> None:
        """Each failed for `reason`, the owner's own word; offered again later, each time
        after a longer interval (B6). An old revision may stay published (D2)."""
        ...

    async def working(
        self, works: Sequence[Work], stage: str | None = None, progress: Progress | None = None
    ) -> None:
        """Each is still in progress: not offered again for another wait (B5). The Source
        sees `stage` and `progress`."""
        ...

    async def redo_all(self) -> None:
        """Declares "redo everything": every Document is offered again as BULK (C6). Called
        from the team's release step, never from processing code."""
        ...

    async def restored(self) -> None:
        """Declares that the projection's store was restored from a backup: every
        acknowledgement is taken as lost and every Document, removals included, is offered
        again (B3′)."""
        ...


def main(argv: list[str] | None = None, connect: Callable[[], Handoff] | None = None) -> None:
    """`kp-projection redo-all` or `kp-projection restored`, for the team's release step."""
    parser = argparse.ArgumentParser(prog="kp-projection", description="Projection declarations.")
    parser.add_argument("declaration", choices=["redo-all", "restored"])
    declaration = parser.parse_args(argv).declaration
    handoff = (connect or _connect)()
    asyncio.run(handoff.redo_all() if declaration == "redo-all" else handoff.restored())


def _connect() -> Handoff:
    # shortcut: no client of the real api yet; #408's implementation ticket adds it here.
    raise SystemExit("kp-projection: the platform side is not built yet (#408)")
