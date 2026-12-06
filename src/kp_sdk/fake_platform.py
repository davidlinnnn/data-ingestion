"""An in-memory platform that offers Documents to one projection as the #325 rulings say (#407),
for owners' unit tests and the examples. It is not the contract: tests written against `Handoff`
are meant to run against the real api once #408's implementation exists.

It keeps one entry per (Document, Resource), so a Document moved to another Resource owes a
removal from the old one and a write to the new one at once. A removal does not wait for an offer
in an owner's hand (D3), only for a write `confirm` let through. Safe to share between threads.
"""

import hashlib
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from kp_sdk import PlatformError
from kp_sdk.handoff import Answer, Kind, Progress, Work
from kp_sdk.projection import Served

# Seconds; B6 sets no count limit, only a growing interval, capped as F6 proposes.
RETRY_CAP = {True: 300.0, False: 3600.0}  # keyed by "is a removal"
_PRIORITY = {Kind.REMOVAL: 0, Kind.UPDATE: 1, Kind.REDO: 2, Kind.BULK: 2}
_NEVER = object()  # nothing acknowledged yet


@dataclass(frozen=True)
class Row:
    """What the Source sees of one Document at this projection."""

    state: str  # waiting, processing, done, skipped, failed, removed
    stage: str | None = None
    progress: Progress | None = None
    reason: str | None = None


@dataclass
class _Entry:
    target: str | None  # the revision owed; None owes a removal
    bulk: Kind | None = None  # REDO or BULK while that is owed
    acked: object = _NEVER
    due: float = 0.0  # not offered before this time
    handle: str | None = None  # the current offer
    offered: bool = False  # ever: the owner's store may hold it
    confirmed: bool = False  # the current offer's write was let through
    held_until: float = 0.0
    failures: int = 0
    row: Row = Row("waiting")

    @property
    def kind(self) -> Kind:
        return Kind.REMOVAL if self.target is None else self.bulk or Kind.UPDATE

    def owed(self) -> bool:
        return self.bulk is not None or self.acked != self.target

    def show(self, row: Row) -> None:
        if self.acked != self.target:  # a redo of what is acknowledged shows nothing (C6)
            self.row = row


class FakePlatform:
    """The platform as one projection sees it. `wait` and `removal_wait` are the projection's
    configured waits for a write and a removal (F6, `wait` for both when only it is given),
    `retry` the first interval after a failure and `write_within` the time a write `confirm` lets
    through has to land, all in seconds of `now`."""

    def __init__(
        self,
        wait: float,
        retry: float,
        removal_wait: float | None = None,
        write_within: float = 60.0,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._wait, self._retry, self._write_within, self._now = wait, retry, write_within, now
        self._removal_wait = wait if removal_wait is None else removal_wait
        self._entries: dict[tuple[str, str], _Entry] = {}
        self._bodies: dict[tuple[str, str], bytes] = {}
        self._artifacts: dict[tuple[str, str, str], bytes] = {}
        self._lock = threading.Lock()

    # What a Source and the platform do: the test's driver

    def publish(
        self,
        uid: str,
        resource_id: str,
        canonical_revision_id: str,
        body: bytes,
        artifacts: dict[str, bytes] | None = None,
        first_fill: bool = False,
    ) -> None:
        """A new current revision of `uid` in `resource_id`, owed as an UPDATE; as BULK with
        `first_fill`, a Document that was there before this projection was added (E4)."""
        with self._lock:
            self._bodies[(uid, canonical_revision_id)] = body
            for reference, data in (artifacts or {}).items():
                self._artifacts[(uid, canonical_revision_id, reference)] = data
            for (other_uid, other_resource), other in self._entries.items():
                if other_uid == uid and other_resource != resource_id:
                    self._remove(other)  # moved to another Resource (#205, E5)
            entry = self._entries.setdefault((uid, resource_id), _Entry(target=None))
            entry.target, entry.failures = canonical_revision_id, 0
            entry.bulk = Kind.BULK if first_fill else None
            entry.due, entry.row = self._now(), Row("waiting")

    def delete(self, uid: str) -> None:
        """`uid` is deleted, or no longer this projection's (E5): every Resource owes a removal."""
        with self._lock:
            for (entry_uid, _), entry in self._entries.items():
                if entry_uid == uid:
                    self._remove(entry)

    def status(self, uid: str, resource_id: str) -> Row:
        with self._lock:
            return self._entries[(uid, resource_id)].row

    def redo_all(self) -> None:
        """The team declares "redo everything" (C6): every current Document is offered again as
        REDO, no removal. A driver call until #408's implementation ticket adds the declaration
        (F7a) to `Handoff`."""
        with self._lock:
            for entry in self._entries.values():
                if entry.target is not None and not entry.owed():
                    entry.bulk, entry.due = Kind.REDO, self._now()  # acknowledged: no change shown

    def restored(self) -> None:
        """The team declares every acknowledgement void (B3′, F8): every Document, removals
        included, is offered again. For a store restored from a backup, and for acknowledgements
        a program error made untrue; "redo everything" offers no removal again."""
        with self._lock:
            for entry in self._entries.values():
                was_owed = entry.owed()
                entry.acked = _NEVER
                if not was_owed:
                    entry.bulk = Kind.BULK if entry.target is not None else None
                    entry.due = self._now()
                    entry.row = Row("waiting")

    # Handoff

    async def take(self, limit: int = 1) -> list[Work]:
        with self._lock:
            now = self._now()
            ready = [
                (key, e)
                for key, e in self._entries.items()
                if e.owed() and e.due <= now and (e.handle is None or e.held_until <= now)
            ]
            ready.sort(key=lambda item: (_PRIORITY[item[1].kind], item[1].due))
            works = []
            for (uid, resource_id), entry in ready[:limit]:
                entry.handle, entry.held_until = uuid.uuid4().hex, now + self._wait_for(entry)
                entry.offered, entry.confirmed = True, False
                entry.show(Row("processing"))
                works.append(Work(uid, resource_id, entry.kind, entry.target, entry.handle))
            return works

    async def content(self, uid: str, canonical_revision_id: str) -> Served:
        with self._lock:
            return self._served(self._bodies.get((uid, canonical_revision_id)))

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> Served:
        with self._lock:
            return self._served(self._artifacts.get((uid, canonical_revision_id, reference)))

    async def confirm(self, works: Sequence[Work]) -> list[Answer]:
        _check(works)
        with self._lock:
            now, answers = self._now(), []
            for work in works:
                entry = self._entries.get((work.uid, work.resource_id))
                if entry is None or work.canonical_revision_id != entry.target:
                    answers.append(Answer.DISCARD)  # superseded, or removed
                elif not entry.owed():
                    answers.append(Answer.DONE)
                elif entry.handle == work._handle and now < entry.held_until:
                    entry.confirmed, entry.held_until = True, now + self._write_within
                    answers.append(Answer.WRITE)
                else:
                    answers.append(Answer.DISCARD)  # expired: offered again, maybe elsewhere
            return answers

    async def done(self, works: Sequence[Work]) -> None:
        self._settle(works, Row("done"))

    async def skipped(self, works: Sequence[Work], reason: str, cause: str) -> None:
        self._settle(works, Row("skipped", reason=f"{reason} ({cause})"))

    async def failed(self, works: Sequence[Work], reason: str) -> None:
        with self._lock:
            for work, entry in self._held(works):
                if work.canonical_revision_id != entry.target:
                    entry.handle = None  # superseded: the current revision is owed now
                    continue
                entry.failures += 1
                cap = RETRY_CAP[entry.target is None]
                interval = min(self._retry * 2 ** (entry.failures - 1), cap)
                entry.handle, entry.due = None, self._now() + interval
                entry.show(Row("failed", reason=reason))

    async def working(
        self, works: Sequence[Work], stage: str | None = None, progress: Progress | None = None
    ) -> None:
        with self._lock:
            for _, entry in self._held(works):
                if entry.confirmed:
                    continue  # the confirmed time is not extended (F1)
                entry.held_until = self._now() + self._wait_for(entry)
                entry.show(Row("processing", stage, progress))

    def _wait_for(self, entry: _Entry) -> float:
        return self._removal_wait if entry.target is None else self._wait

    def _settle(self, works: Sequence[Work], row: Row) -> None:
        _check(works)
        with self._lock:
            for work in works:
                entry = self._entries.get((work.uid, work.resource_id))
                if entry is None:
                    continue
                if work.canonical_revision_id == entry.target:
                    # True of the store whoever holds it now (D1′): the result of one processing.
                    entry.acked, entry.handle, entry.failures, entry.bulk = (
                        entry.target,
                        None,
                        0,
                        None,
                    )
                    entry.row = row if entry.target is not None else Row("removed")
                elif work._handle == entry.handle:
                    entry.handle = None  # done with a superseded revision: the current one is owed

    def _remove(self, entry: _Entry) -> None:
        if entry.target is None:
            return
        now = self._now()
        entry.target, entry.bulk, entry.failures, entry.due = None, None, 0, now
        if not entry.offered:
            entry.acked, entry.row = None, Row("removed")  # never written: nothing to clear
            return
        entry.row = Row("waiting")
        if not (entry.confirmed and now < entry.held_until):
            entry.handle = None  # a removal does not wait for an offer in hand (D3)

    def _held(self, works: Sequence[Work]) -> list[tuple[Work, _Entry]]:
        """The entries these offers still hold: a report of an expired one is not news."""
        _check(works)
        pairs = ((w, self._entries.get((w.uid, w.resource_id))) for w in works)
        return [(w, e) for w, e in pairs if e is not None and e.handle == w._handle]

    def _served(self, body: bytes | None) -> Served:
        if body is None:
            raise PlatformError(503, "CONTENT_MISSING", "No such revision or artifact.", None)
        return Served(body, hashlib.sha256(body).hexdigest(), "2026-12-06T00:00:00Z")


def _check(works: Sequence[Work]) -> None:
    if any(not work._handle for work in works):
        raise ValueError("Report each Work as take gave it, not one built by the owner.")
