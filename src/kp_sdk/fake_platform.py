"""An in-memory platform that hands Documents to one projection as admission spec §7.4 says
(#407, #413), for owners' unit tests and the examples. It is not the contract: the same tests
run against the real api through `HandoffClient` (tests/test_handoff.py).

It keeps the spec's record for each (Document, Resource): the target and the `seq` the platform
raises at each change of it, the projection's generation, the last write `confirm` let through
and its window, the last acknowledgement, and the current offer. An offer silent past its due
time ends as a failure, observed by the next call that touches the record, as on the platform;
each offer of a write counts a delivery, and the `max_failed_reports`-th one that ends without
success stops the record (#479, #507). A revision ID published for the first time for a
Document is a later Source Revision's: an offer not yet confirmed is then kept, and the later
revision is offered when the kept offer ends (§7.4 Kept offers, #520). Safe to share between
threads.
"""

import copy
import dataclasses
import hashlib
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from kp_sdk import PlatformError
from kp_sdk.handoff import (
    Answer,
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
from kp_sdk.projection import Served

# After k failures in a row the next offer waits RETRY_S × 2^(k-1), at most these (§7.4 Reports).
RETRY_S, CAP_S, REMOVAL_CAP_S = 30.0, 3600.0, 300.0


@dataclass(frozen=True)
class Row:
    """What the Source sees of one Document at this projection."""

    state: str  # waiting, processing, done, skipped, failed, removed
    stage: str | None = None
    progress: Progress | None = None
    reason: str | None = None


@dataclass(frozen=True)
class _Token:
    key: tuple[str, str]
    seq: int
    generation: str
    offer: int
    target: str | None  # None: a removal


@dataclass
class _Record:
    generation: str
    target: str | None = None  # None: nothing to hold
    seq: int = 0
    kind: Kind = Kind.UPDATE
    possibly_held: bool = False
    reset_unacked: bool = False
    redo_seq: int | None = None  # the seq at which the last Redo reached it, not acknowledged
    confirmed: tuple[str, int, int] | None = None  # generation, seq and offer let through
    confirmed_removal: bool = False
    window_end: float | None = None
    acked: tuple[str, int] | None = None  # generation, seq
    acked_outcome: str | None = None
    acked_target: str | None = None
    owed_since: float | None = None
    next_offer_at: float = 0.0
    offers_made: int = 0
    offer_no: int = 0
    offer_state: str | None = None  # offered, writing
    offer_due: float = 0.0
    failures: int = 0
    failed_reports: int = 0  # deliveries of the write at `failed_at`, its generation and seq (#507)
    failed_at: tuple[str, int] | None = None
    stopping_offer: int | None = None  # the delivery whose unanswered end stops the write (#507)
    stopped_at: float | None = None
    last_end: str | None = None
    last_error: str | None = None
    stage: str | None = None
    progress: Progress | None = None
    kept_at: float | None = None  # the current offer is a kept offer: its first keep

    def owed(self) -> bool:
        settled = self.acked == (self.generation, self.seq)
        return not settled and (self.target is not None or self.possibly_held)

    def stopped(self) -> bool:
        """Offered no more: the registered number of deliveries of the write at this generation
        and seq ended without success, and it is not acknowledged."""
        here = (self.generation, self.seq)
        return self.stopped_at is not None and self.failed_at == here and self.acked != here

    def derive(self, now: float) -> None:
        self.owed_since = (self.owed_since or now) if self.owed() else None

    def window_open(self, now: float) -> bool:
        return self.window_end is not None and self.window_end > now

    def end_offer(self, how: str) -> None:
        """Ends the current offer. A kept offer's end is of the revision before the record's
        target, so it leaves the row of the target, and the next offer comes at once."""
        if self.offer_state:
            if self.kept_at is None:
                self.last_end = how
            self.offer_state, self.stopping_offer = None, None
            self.kept_at = None

    def stop(self, at: float, reason: str | None = None) -> None:
        """The stopping delivery ended without success; a later end changes nothing."""
        if self.stopped_at is None:
            self.stopped_at = at
            self.last_error = reason or self.last_error

    def retry_after(self, after: float, failures: int) -> None:
        cap = REMOVAL_CAP_S if self.target is None else CAP_S
        self.next_offer_at = after + min(RETRY_S * 2 ** (failures - 1), cap)

    def rank(self) -> int:
        if self.target is None:
            return 0
        return 1 if self.kind == Kind.UPDATE and self.owed_since is not None else 2


class FakePlatform:
    """The platform as one projection sees it. `wait`, `removal_wait`, `write_within` and
    `max_failed_reports` are the projection's registered `wait_s`, `removal_wait_s` (`wait` when
    not given), `write_window_s`, in seconds of `now`, and `max_failed_reports`."""

    def __init__(
        self,
        wait: float,
        removal_wait: float | None = None,
        write_within: float = 60.0,
        now: Callable[[], float] = time.monotonic,
        max_failed_reports: int = 8,
    ) -> None:
        self._wait, self._write_within, self._now = wait, write_within, now
        self._max_failed_reports = max_failed_reports
        self._removal_wait = wait if removal_wait is None else removal_wait
        self._generation = uuid.uuid4().hex
        self._declared = {"reset": 0, "redo": 0}
        self._records: dict[tuple[str, str], _Record] = {}
        self._tokens: dict[str, _Token] = {}
        self._bodies: dict[tuple[str, str], bytes] = {}
        self._known: set[tuple[str, str]] = set()  # every (uid, revision) published
        self._artifacts: dict[tuple[str, str, str], bytes] = {}
        self._fields: dict[str, DocumentFields | None] = {}  # by uid; None once deleted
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
        *,
        title: str | None = None,
        source_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """A new current revision of `uid` in `resource_id`, offered as an UPDATE; as BULK with
        `first_fill`, a Document that was there before this projection was added (E4), or a
        platform refresh of the Document's Source Revision. A revision ID not published before
        for `uid` is of a later Source Revision, so it keeps an offer in hand (§7.4 Kept offers);
        one published before (a return to it) and a `first_fill` end it. `title`,
        `source_url` and `metadata` apply as in `redeclare`."""
        with self._lock:
            now = self._now()
            self._apply_fields(uid, title, source_url, metadata)
            later = not first_fill and (uid, canonical_revision_id) not in self._known
            self._known.add((uid, canonical_revision_id))
            self._bodies[(uid, canonical_revision_id)] = body
            for reference, data in (artifacts or {}).items():
                self._artifacts[(uid, canonical_revision_id, reference)] = data
            for (other_uid, other_resource), other in self._records.items():
                if other_uid == uid and other_resource != resource_id:
                    self._raise(other, None, Kind.UPDATE, now)  # moved to another Resource
            r = self._records.setdefault(
                (uid, resource_id), _Record(self._generation, next_offer_at=now)
            )
            kind = Kind.BULK if first_fill else Kind.UPDATE
            self._raise(r, canonical_revision_id, kind, now, keep=later)

    def redeclare(
        self,
        uid: str,
        *,
        title: str | None = None,
        source_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """The Source declares `uid`'s content again, unchanged, with these values (admission
        spec §6.4, §6.5): a value replaces, None keeps, `{}` clears the metadata. Nothing is
        raised or offered; `document_fields` answers the new values. A uid not published, or
        deleted, raises KeyError: the platform has no such Document to declare again."""
        with self._lock:
            if self._fields.get(uid) is None:
                raise KeyError(uid)
            self._apply_fields(uid, title, source_url, metadata)

    def delete(self, uid: str) -> None:
        """`uid` is deleted, or no longer this projection's (E5): nothing is its target, and
        `document_fields` answers DOCUMENT_DELETED, as after a Source Deletion (§8)."""
        with self._lock:
            now = self._now()
            self._fields[uid] = None
            for (entry_uid, _), r in self._records.items():
                if entry_uid == uid:
                    self._raise(r, None, Kind.UPDATE, now)

    def lose(self, uid: str, canonical_revision_id: str) -> None:
        """Storage lost the revision's content (§5.9): its content read raises
        PlatformError(503, "CONTENT_MISSING"), as the platform's does."""
        with self._lock:
            self._bodies.pop((uid, canonical_revision_id), None)

    def status(self, uid: str, resource_id: str) -> Row:
        """The record as a Source sees it: its last acknowledgement whatever its generation,
        then its offer and its last failure."""
        with self._lock:
            r = self._touched(self._records[(uid, resource_id)], self._now())
            if r.target is None and not r.owed():
                return Row("removed")
            if r.acked_outcome == "done" and r.target is not None and r.acked_target == r.target:
                return Row("done")
            if r.acked_outcome == "skipped" and r.acked_target == r.target:
                return Row("skipped", reason=r.last_error)
            if r.stopped():  # final, whatever a late token's window does
                return Row("failed", reason=r.last_error)
            if r.offer_state:
                return Row("processing", r.stage, r.progress)
            if r.last_end == "failed":
                return Row("failed", reason=r.last_error)
            return Row("waiting")

    # Handoff

    async def take(self, limit: int = 1, *, removals_only: bool = False) -> list[Work]:
        with self._lock:
            now = self._now()
            ready = []
            for key, r in self._records.items():
                self._touched(r, now)
                r.derive(now)
                if r.owed() and not r.stopped() and not r.offer_state and r.next_offer_at <= now:
                    if not r.window_open(now) and not (removals_only and r.target is not None):
                        ready.append((key, r))
            ready.sort(key=lambda kr: (kr[1].rank(), kr[1].owed_since, kr[0]))
            works = []
            for (uid, resource_id), r in ready[: max(0, min(limit, 1000))]:  # as the API's
                r.offers_made += 1
                r.offer_no, r.offer_state, r.stage, r.progress = (
                    r.offers_made,
                    "offered",
                    None,
                    None,
                )
                r.offer_due = now + self._wait_for(r)
                r.retry_after(r.offer_due, r.failures + 1)
                if r.target is not None:  # a removal is never stopped
                    self._count_delivery(r)
                handle = uuid.uuid4().hex
                token = _Token((uid, resource_id), r.seq, r.generation, r.offer_no, r.target)
                self._tokens[handle] = token
                kind = Kind.REMOVAL if r.target is None else r.kind
                works.append(Work(uid, resource_id, kind, r.target, handle))
            return works

    async def content(self, uid: str, canonical_revision_id: str) -> Served:
        with self._lock:
            return self._served(self._bodies.get((uid, canonical_revision_id)))

    async def artifact(self, uid: str, canonical_revision_id: str, reference: str) -> Served:
        with self._lock:
            return self._served(self._artifacts.get((uid, canonical_revision_id, reference)))

    async def document_fields(self, uid: str) -> DocumentFields:
        with self._lock:
            if uid not in self._fields:
                raise PlatformError(404, "DOCUMENT_NOT_FOUND", "No such Document.", None)
            if (held := self._fields[uid]) is None:
                raise PlatformError(410, "DOCUMENT_DELETED", "The Document is deleted.", None)
            return copy.deepcopy(held)

    async def confirm(self, works: Sequence[Work]) -> list[Confirmation]:
        with self._lock:
            now, answers = self._now(), []
            for t, r in self._held(works, now):
                kept = self._kept_token(r, t)
                if t.generation != self._generation or (t.seq != r.seq and not kept):
                    answers.append(Confirmation(Answer.DISCARD))  # superseded, removed, reset
                elif r.acked == (self._generation, t.seq):
                    answers.append(Confirmation(Answer.DONE))
                    if kept:  # an earlier holder settled its seq: the kept offer ends
                        self._end_kept(r, r.acked_outcome or "done", now)
                elif r.window_open(now) and not self._mine(r, t, now):
                    answers.append(Confirmation(Answer.DISCARD))  # another worker's window
                else:
                    if not self._mine(r, t, now):
                        r.confirmed = (t.generation, t.seq, t.offer)
                        r.confirmed_removal = t.target is None
                        r.window_end = now + self._write_within
                        marked = r.offer_state is not None and r.stopping_offer == r.offer_no
                        r.offer_no, r.offer_state, r.offer_due = t.offer, "writing", r.window_end
                        r.stopping_offer = (
                            t.offer if marked else None
                        )  # the mark goes with its offer
                        if not kept:
                            r.retry_after(r.window_end, r.failures + 1)
                        r.possibly_held = True
                    left = int((r.window_end or now) - now)  # whole seconds, as on the platform
                    answers.append(_confirmation(Answer.WRITE, left, now, self._now))
                r.derive(now)
            return answers

    async def done(self, works: Sequence[Work]) -> list[Refused]:
        return _log_refused(works, self._report(works, "done", None))

    async def skipped(self, works: Sequence[Work], reason: str, cause: str) -> list[Refused]:
        return _log_refused(works, self._report(works, "skipped", f"{reason} ({cause})"))

    async def failed(self, works: Sequence[Work], reason: str) -> list[Refused]:
        return _log_refused(works, self._report(works, "failed", reason))

    async def working(
        self, works: Sequence[Work], stage: str | None = None, progress: Progress | None = None
    ) -> None:
        with self._lock:
            now = self._now()
            for t, r in self._held(works, now):
                current = t.generation == self._generation and r.offer_no == t.offer
                if current and r.offer_state == "offered":  # a write window is not extended (F1)
                    r.offer_due = now + self._wait_for(r)
                    if r.kept_at is not None:  # no later than its keep end, no progress kept
                        r.offer_due = min(r.offer_due, r.kept_at + self._wait)
                    else:
                        r.retry_after(r.offer_due, r.failures + 1)
                        r.stage, r.progress = stage, progress

    async def declare_reset(self, number: int) -> Declared:
        """A new generation: every record counts as reset when it is next touched (F8)."""
        with self._lock:
            if not self._declare("reset", number):
                return Declared(False, 0)
            self._generation = uuid.uuid4().hex
            return Declared(True, len(self._records))

    async def declare_redo(self, number: int) -> Declared:
        with self._lock:
            if not self._declare("redo", number):
                return Declared(False, 0)
            now, redone = self._now(), 0
            for r in self._records.values():
                if r.target is not None:
                    self._raise(r, r.target, Kind.REDO, now, again=True)
                    redone += 1
            return Declared(True, redone)

    async def get_summary(self) -> Summary:
        with self._lock:
            now = self._now()
            owed: dict[str, int] = dict.fromkeys(("removal", "update", "redo", "bulk"), 0)
            for r in self._records.values():
                if self._touched(r, now).owed() and not r.stopped():
                    owed["removal" if r.target is None else r.kind.value] += 1
            return Summary(
                owed=owed,
                raising=0,  # the fake raises each record at once
                reset_pending=sum(r.reset_unacked for r in self._records.values()),
                redo_pending=sum(r.redo_seq is not None for r in self._records.values()),
                redo_count=sum(r.target is not None for r in self._records.values()),
                declarations=dict(self._declared),
                registration={
                    "wait_s": int(self._wait),
                    "removal_wait_s": int(self._removal_wait),
                    "write_window_s": int(self._write_within),
                    "max_failed_reports": self._max_failed_reports,
                },
                stopped=sum(r.stopped() for r in self._records.values()),
            )

    def _apply_fields(
        self,
        uid: str,
        title: str | None,
        source_url: str | None,
        metadata: dict[str, Any] | None,
    ) -> None:
        """§6.5 on what `uid` holds, empty for a new Document or one published again after
        `delete`."""
        given = {"title": title, "source_url": source_url, "metadata": copy.deepcopy(metadata)}
        held = self._fields.get(uid) or DocumentFields(None, None, None)
        self._fields[uid] = dataclasses.replace(
            held, **{k: v for k, v in given.items() if v is not None}
        )

    def _declare(self, declaration: str, n: int) -> bool:
        """Whether `n` is applied: above the last one; the same again is not; lower is a 409
        and below 1 a 400, as the API answers."""
        if n < 1:
            raise PlatformError(400, "INVALID_ARGUMENT", "number: an integer from 1", None)
        if n < self._declared[declaration]:
            message = f"{declaration} {self._declared[declaration]} is applied already."
            raise PlatformError(409, "DECLARATION_STALE", message, None)
        if n == self._declared[declaration]:
            return False
        self._declared[declaration] = n
        return True

    def _report(self, works: Sequence[Work], outcome: str, error: str | None) -> list[str | None]:
        """Each item's refusal reason, None when taken or ignored (§7.4 Reports)."""
        with self._lock:
            now = self._now()
            refusals = []
            for t, r in self._held(works, now):
                refusals.append(self._settle(t, r, outcome, error, now))
                r.derive(now)
            return refusals

    def _settle(
        self, t: _Token, r: _Record, outcome: str, error: str | None, now: float
    ) -> str | None:
        if t.generation != self._generation:
            return None
        kept = self._kept_token(r, t)
        if outcome == "failed":
            if kept:  # no failure of the record's later seq, and no interval
                self._end_kept(r, "failed", now)
            elif r.offer_no == t.offer and r.offer_state:  # the current offer's only
                r.failures += 1
                if not r.stopped():  # a stopped row keeps the error it stopped with
                    r.last_error = error
                if r.offer_no == r.stopping_offer:
                    r.stop(now)
                r.end_offer("failed")
                r.retry_after(now, r.failures)
            return None
        if outcome == "skipped" and t.target is None:
            return "REMOVAL_NOT_SKIPPABLE"
        if r.acked is not None and r.acked[0] == self._generation and t.seq <= r.acked[1]:
            if kept:  # an earlier holder settled the kept offer's seq: its holder has answered
                self._end_kept(r, outcome, now)
            return None  # a resend, or an older seq (#406 ABA)
        if outcome == "done":
            if r.confirmed is None or r.confirmed[:2] != (t.generation, t.seq):
                return "UNCONFIRMED"
            if t.target is None and r.confirmed_removal:
                r.possibly_held = False
            if self._mine(r, t, now):  # the write landed: its window is over
                r.window_end = now
        else:
            r.last_error = error
        r.acked, r.acked_outcome, r.acked_target = (self._generation, t.seq), outcome, t.target
        r.reset_unacked = False
        if r.redo_seq is not None and t.seq >= r.redo_seq:  # not an earlier seq's
            r.redo_seq = None
        if t.seq == r.seq:  # settled: no offer stays open on it
            r.failures = 0
            r.end_offer(outcome)
        elif kept:  # the record stays owed for its later target
            self._end_kept(r, outcome, now)
        return None

    def _count_delivery(self, r: _Record) -> None:
        """One more delivery of the write at its generation and seq, the count read as none at any
        other; the one that reaches max_failed_reports stops the write if it ends unanswered."""
        if r.failed_at != (r.generation, r.seq):
            r.failed_reports, r.failed_at, r.stopped_at = 0, (r.generation, r.seq), None
        r.failed_reports += 1
        r.stopping_offer = r.offer_no if r.failed_reports >= self._max_failed_reports else None

    def _held(self, works: Sequence[Work], now: float) -> list[tuple[_Token, _Record]]:
        """Each Work's token and record, the record rewritten and expired as of now."""
        _check(works)
        if any(w._handle not in self._tokens for w in works):
            raise PlatformError(400, "INVALID_ARGUMENT", "A token the platform did not sign.", None)
        tokens = [self._tokens[w._handle] for w in works]
        return [(t, self._touched(self._records[t.key], now)) for t in tokens]

    def _touched(self, r: _Record, now: float) -> _Record:
        """A record of an earlier generation counts as reset (F8), owed as BULK unless it is
        owed already as UPDATE or REDO, which it stays; an offer silent past its due time ends as
        a failure (§7.4 Silence)."""
        if r.generation != self._generation:
            kept = r.owed_since is not None and r.kind in (Kind.UPDATE, Kind.REDO)
            r.generation, r.reset_unacked, r.possibly_held = self._generation, True, True
            r.confirmed, r.confirmed_removal = None, False
            r.end_offer("superseded")
            r.failures = 0
            r.kind = r.kind if kept else Kind.BULK
            r.owed_since = r.owed_since or now
            r.next_offer_at = now
        if r.offer_state and r.offer_due <= now and r.kept_at is not None:
            self._end_kept(r, "expired", r.offer_due)  # no failure of the later seq, no interval
        if r.offer_state and r.offer_due <= now:
            r.failures += 1
            if r.offer_no == r.stopping_offer:  # the stopping delivery, silent (#507)
                r.stop(r.offer_due, "PROGRESS_STALLED")
            r.end_offer("expired")
            r.retry_after(r.offer_due, r.failures)
        return r

    def _raise(
        self,
        r: _Record,
        target: str | None,
        kind: Kind,
        now: float,
        again: bool = False,
        keep: bool = False,
    ) -> None:
        """A new `seq` for a new target, or for a redo (`again`): an offer of the old one ends,
        a write window in progress runs on, and a record owed as UPDATE stays UPDATE, except
        at a redo, which the store may already hold from the old program. A redo
        marks the record reached until an acknowledgement of that `seq` or a later one; a
        target of nothing ends the mark. With `keep`, a later Source Revision's revision
        replacing a revision, an offer not yet confirmed lives on as a kept offer (§7.4 Kept
        offers): the first keep fixes its keep end, and it stops no record."""
        self._touched(r, now)
        if r.target == target and not again:
            return
        update = r.owed_since is not None and r.kind == Kind.UPDATE and not again
        kept = (
            keep
            and r.target is not None
            and target is not None
            and r.offer_state == "offered"
            and not r.window_open(now)
        )
        if kept and r.kept_at is None:
            r.kept_at, r.stage, r.progress = now, None, None
        r.seq += 1
        if target is None:
            r.redo_seq = None
        elif again:
            r.redo_seq = r.seq
        r.target, r.kind = target, Kind.UPDATE if update else kind
        r.failures = 0
        if kept:
            r.stopping_offer = None
        else:
            r.end_offer("superseded")
        r.next_offer_at = now
        r.derive(now)

    @staticmethod
    def _kept_token(r: _Record, t: _Token) -> bool:
        """The token is that of the record's kept offer, and the offer has not ended."""
        return bool(r.offer_state) and r.kept_at is not None and r.offer_no == t.offer

    @staticmethod
    def _end_kept(r: _Record, how: str, now: float) -> None:
        """No retry interval follows a kept offer's end."""
        r.end_offer(how)
        r.next_offer_at = now

    def _mine(self, r: _Record, t: _Token, now: float) -> bool:
        """The record's write window is open and was opened for this token."""
        return r.window_open(now) and r.confirmed == (t.generation, t.seq, t.offer)

    def _wait_for(self, r: _Record) -> float:
        return self._removal_wait if r.target is None else self._wait

    def _served(self, body: bytes | None) -> Served:
        if body is None:
            raise PlatformError(503, "CONTENT_MISSING", "No such revision or artifact.", None)
        return Served(body, hashlib.sha256(body).hexdigest(), "2026-12-06T00:00:00Z")
