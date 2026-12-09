"""The projection handoff (admission spec §7.4, ADR-0018, #412): one record per projection,
Document and Resource, and the four calls a projection makes on it. `take` hands out the owed
records, `working` extends an offer's wait, `confirm` lets a store write through or not, and
`report` takes the acknowledgement. `raise_document` raises a Document's records in the
transaction that changed it (Canonical Acceptance, Source Deletion; #205 for a rebind).

The rules follow #406's simulated model: a record's `seq` orders acknowledgements (ABA), one
offer and one write window at a time per record, a raise ends an offer, and an offer that is
silent past its due time ends as a failure, observed by the next call that touches the record.
A record written under an earlier generation of its projection counts as reset, and the call
that next locks it rewrites it under the current one. Each call changes its records in one
transaction, committed before it answers; `take` reads the signing key before that transaction
and records the time of the pull after it. Lock order: Documents (by document_id,
document_uid), then records (by key); `take` locks in offer order but never waits (SKIP LOCKED).

Metrics, counted after the call's commit:

- `kp_handoff_offers_total` (count) by `projection` (its track) and `kind`: removal, update,
  redo, bulk.
- `kp_handoff_answers_total` (count) of the confirmations, by `projection` and `answer`: write,
  discard, done.
- `kp_handoff_reports_total` (count) by `projection`, `outcome` (done, skipped, failed) and
  `result` (taken, ignored, refused).
- `kp_handoff_takes_total` (count) by `projection` and `removals_only` (true, false): each `take`
  call, an empty one included (#476).
- `kp_handoff_offers_expired_total` (count) by `projection`: offers silent past their due time,
  counted by the handoff call (a take or a call on the record) that stores the expiry, not at
  the due time. A raise or a redo that stores one counts none: it runs in its caller's
  transaction, which may roll back; an offer of the current generation it leaves is counted by
  the next handoff call.
- `kp_handoff_stops_total` (count) by `projection`: each record stopped (§7.4 Reports, #479,
  #507), once, counted by the call that stores the stop: the `failed` report of the stopping
  delivery, or, for a delivery that ended in silence, the take or the call on the record that
  stores its expiry. A stop that a raise, a redo or a Reset ends before such a call stores it is
  not counted. A series is created at 0 for each registered projection when the api starts, so
  the first stop shows as an increase.
- `kp_handoff_offers_keep_ended_total` (count) by `projection`: kept offers that ended at
  their keep end (§7.4 Kept offers, #520), counted as an expiry is, by the handoff call that
  stores the end, and not when a raise or a redo does. One that sent no "still working" since
  its first keep ends in silence and counts as an expiry. A series is created at 0 as for the
  stops.
"""

import base64
import hashlib
import hmac
import json
import logging
import uuid
from collections import Counter as Counts
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, cast

from prometheus_client import Counter
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from kp_admission.errors import Refused
from kp_admission.registration import WRITE_WINDOW_MAX_S, ErrorBlock, Pipeline, Progress

log = logging.getLogger(__name__)

offers_made = Counter("kp_handoff_offers", "handoff offers made", ["projection", "kind"])
answers_given = Counter("kp_handoff_answers", "handoff confirmations", ["projection", "answer"])
reports_received = Counter(
    "kp_handoff_reports", "handoff reports", ["projection", "outcome", "result"]
)
takes_made = Counter("kp_handoff_takes", "handoff take calls", ["projection", "removals_only"])
stops_made = Counter(
    "kp_handoff_stops",
    "records stopped when their max_failed_reports-th delivery ended without success (#479, #507)",
    ["projection"],
)  # fmt: skip
offers_expired = Counter(
    "kp_handoff_offers_expired", "handoff offers silent past their due time", ["projection"]
)
offers_keep_ended = Counter(
    "kp_handoff_offers_keep_ended",
    "kept offers that ended at their keep end, a later revision waiting behind them (#520)",
    ["projection"],
)

# After k failures in a row the next offer waits 30 s × 2^(k-1), at most these (B6, F6).
RETRY_S, CAP_S, REMOVAL_CAP_S = 30, 3600, 300
Token = Annotated[str, Field(min_length=1, max_length=512)]
RESTORE_HOLD = timedelta(seconds=WRITE_WINDOW_MAX_S)  # a window a rewind lost may run (#412)
SILENT = timedelta(minutes=15)  # F4: a projection with no take for this long has stopped pulling
MAX_FAILED_REPORTS = 8  # a projection's max_failed_reports when its registration leaves it out
ERROR_DOMAIN = "admission.knowledge-platform"
# The error of a record stopped by its last offer's silence (§5.5, ruled 2026-12-09, #507): what
# the Source's row reads, with the fixed message shown gives every platform cause; `retryable`
# stays stored for a row a Reset ends the stop of, which shows the block as it is.
SILENT_STOP = {
    "domain": ERROR_DOMAIN,
    "reason": "PROGRESS_STALLED",
    "retryable": False,
    "metadata": {"cause": "platform"},
}
# Stopped by silence, stored or not: the stopping offer is open past its due time (§7.4, #507).
STOP_DUE = (
    "{r}offer_state IS NOT NULL AND {r}offer_due <= %(now)s AND {r}stopping_offer IS NOT NULL"
    " AND {r}offer_no = {r}stopping_offer"
)


class Offer(BaseModel):
    token: str
    document_uid: str
    resource_id: str
    action: Literal["write", "remove"]
    kind: Literal["removal", "update", "redo", "bulk"]
    source_revision_id: str | None
    canonical_revision_id: str | None


class Answer(BaseModel):
    answer: Literal["write", "discard", "done"]
    write_within_s: int | None = None  # for `write` only: seconds left in the write window


class Result(BaseModel):
    result: Literal["taken", "ignored", "refused"]
    reason: str | None = None  # for `refused`


class WorkingItem(BaseModel, extra="forbid"):
    token: Token
    stage: str | None = None
    progress: Progress | None = None


class ReportItem(BaseModel, extra="forbid"):
    token: Token
    outcome: Literal["done", "skipped", "failed"]
    error: ErrorBlock | None = None

    @model_validator(mode="after")
    def _error_unless_done(self) -> "ReportItem":
        if (self.outcome == "done") != (self.error is None):
            raise ValueError("error is required for skipped and failed, and only for them")
        return self


@dataclass(frozen=True)
class _Token:
    record_id: int
    seq: int
    generation: uuid.UUID
    offer: int
    action: Literal["write", "remove"]
    canonical_revision_id: str | None


# ---- the record ------------------------------------------------------------------------------

_SAVED = (
    "seq", "target_canonical_revision_id", "generation", "reset_unacked", "possibly_held",
    "confirmed_generation", "confirmed_seq", "confirmed_action", "confirmed_offer", "window_end",
    "acknowledged_generation", "acknowledged_seq", "acknowledged_outcome", "acknowledged_action",
    "acknowledged_canonical_revision_id", "served_canonical_revision_id", "kind", "owed_since",
    "next_offer_at", "offers_made", "offer_no", "offer_state", "offered_at", "offer_due",
    "failures", "last_end", "last_end_canonical_revision_id", "last_error", "stalled_at", "stage",
    "progress", "profile_mark", "redo_mark", "redo_seq", "last_end_at", "acknowledged_at",
    "acknowledged_error", "offered_canonical_revision_id", "failed_reports", "failed_generation",
    "failed_seq", "stopped_at", "stopping_offer", "kept_offer", "kept_seq", "kept_at",
    "kept_working",
)  # fmt: skip
# Every read names its columns: a statement psycopg has prepared (after five runs) that reads
# `*` fails once per connection when a migration adds a column (#433).
RECORD_COLUMNS = ("record_id", "projection", "document_uid", "resource_id", "tenant_id",
                  "created_at", *_SAVED)  # fmt: skip
_SELECT = f"SELECT {', '.join(RECORD_COLUMNS)} FROM handoff_record"
PROJECTION_COLUMNS = ("projection", "generation", "reset_at", "ended_generations",
                      "reset_number", "redo_number", "redo_after", "retire_number",
                      "last_take_at", "created_at")  # fmt: skip
_PROJECTION = f"SELECT {', '.join(PROJECTION_COLUMNS)} FROM handoff_projection"
_UPDATE = (
    f"UPDATE handoff_record SET {', '.join(f'{c} = %({c})s' for c in _SAVED)}"
    " WHERE record_id = %(record_id)s"
)
_INSERT = (
    "INSERT INTO handoff_record (projection, document_uid, resource_id, tenant_id, created_at, "
    f"{', '.join(_SAVED)}) VALUES (%(projection)s, %(document_uid)s, %(resource_id)s,"
    f" %(tenant_id)s, %(created_at)s, {', '.join(f'%({c})s' for c in _SAVED)})"
)

Record = dict[str, Any]
# What a raise keeps (§7.4 Kept offers): "offers", an offer not yet confirmed and one already
# kept; "kept_offers", only one already kept (the revision replaced is a withdrawn version's).
Keep = Literal["offers", "kept_offers"]


def _next_offer(r: Record, after: datetime, failures: int) -> None:
    """Not offered again before `after` plus the retry interval of `failures` in a row."""
    cap = REMOVAL_CAP_S if r["target_canonical_revision_id"] is None else CAP_S
    r["next_offer_at"] = after + timedelta(seconds=min(RETRY_S * 2 ** (failures - 1), cap))


def _wait(pipeline: Pipeline, removal: bool) -> timedelta:
    # kp-admission refuses to start on a projection registered without its handoff values.
    return timedelta(seconds=cast(int, pipeline.removal_wait_s if removal else pipeline.wait_s))


def _owed(r: Record) -> bool:
    settled = (r["acknowledged_generation"], r["acknowledged_seq"]) == (r["generation"], r["seq"])
    return not settled and (r["target_canonical_revision_id"] is not None or r["possibly_held"])


def max_failed_reports(pipeline: Pipeline) -> int:
    """The projection's registered value, or the default when its registration leaves it out."""
    return pipeline.max_failed_reports or MAX_FAILED_REPORTS


def stopped(r: Record) -> bool:
    """The record is stopped (§7.4 Reports): its max_failed_reports-th delivery at its
    generation and `seq` ended without success, and no acknowledgement has settled that `seq`.
    Read from the record alone, so a later change of the registered value leaves a stop as it
    is. A silent end not stored yet counts once `_expire` has run on the record."""
    here = (r["generation"], r["seq"])
    return (
        r["stopped_at"] is not None
        and (r["failed_generation"], r["failed_seq"]) == here
        and (r["acknowledged_generation"], r["acknowledged_seq"]) != here
    )


def _derive(r: Record, now: datetime) -> None:
    """owed_since from the rest: kept while owed (the record owed longest goes first)."""
    r["owed_since"] = (r["owed_since"] or now) if _owed(r) else None


def _window_open(r: Record, now: datetime) -> bool:
    return r["window_end"] is not None and r["window_end"] > now


def _kept(r: Record) -> bool:
    """The record's current offer is a kept offer (§7.4 Kept offers). Told by the offer's number:
    an earlier image ends an offer and leaves the kept columns as they were (§13)."""
    return bool(r["offer_state"]) and r["kept_offer"] == r["offer_no"]


def _end_offer(r: Record, how: str, at: datetime | None = None) -> None:
    """Ends the current offer. A supersession (a raise, a Reset, a kept offer's keep end) is no
    answer of the projection, so it leaves the last end, which a request's row reads (§5.5), as
    it was. Any other end is recorded with the offer's own revision, which for a kept offer is
    not the record's target."""
    if r["offer_state"]:
        r["offer_state"] = r["stopping_offer"] = None
        r.update(kept_offer=None, kept_seq=None, kept_at=None, kept_working=False)
        if how != "superseded":
            r["last_end"], r["last_end_at"] = how, at
            # a record last taken before 0005 has no offered revision: its target
            offered = r["offered_canonical_revision_id"] or r["target_canonical_revision_id"]
            r["last_end_canonical_revision_id"] = offered


def _expire(r: Record, now: datetime) -> Literal["expired", "keep_ended"] | None:
    """An offer silent past its due time ends as a failure (#406 `expire`), and stops the record
    at that due time when it is the stopping delivery (#507). A kept offer's end is no failure of
    the record's later `seq` and sets no interval; before a `write` answer, with a "still
    working" taken since its first keep, that due time is its keep end, which is not silence
    (§7.4 Kept offers). How the offer ended, None when it has not."""
    if not (r["offer_state"] and r["offer_due"] <= now):
        return None
    if _kept(r):
        at = r["offer_due"]
        if r["offer_state"] == "offered" and r["kept_working"]:
            _end_kept(r, "superseded", at)  # the platform's own end, as a raise's
            return "keep_ended"
        _end_kept(r, "expired", at)
        r["stalled_at"] = at
        return "expired"
    r["failures"] += 1
    if r["offer_no"] == r["stopping_offer"]:  # before _end_offer, which clears the mark
        _stop(r, r["offer_due"], SILENT_STOP)
    _end_offer(r, "expired", r["offer_due"])
    r["stalled_at"] = r["offer_due"]
    _next_offer(r, r["offer_due"], r["failures"])
    return "expired"


def _stop(r: Record, at: datetime, error: dict[str, Any] | None = None) -> None:
    """The stopping delivery ended without success (§7.4 Reports); a stop already recorded, and
    the error it shows, stay as they are."""
    if r["stopped_at"] is None:
        r["stopped_at"] = at
        r["last_error"] = error or r["last_error"]


def _count_delivery(r: Record, most: int) -> None:
    """One more delivery of the record's write at its generation and `seq`, the count read as
    none at any other (#507): the one that reaches `most` is marked, and its end without success
    stops the record."""
    if (r["failed_generation"], r["failed_seq"]) != (r["generation"], r["seq"]):
        r.update(failed_reports=0, failed_generation=r["generation"], failed_seq=r["seq"],
                 stopped_at=None)  # fmt: skip
    r["failed_reports"] += 1
    r["stopping_offer"] = r["offer_no"] if r["failed_reports"] >= most else None


def _rewrite(
    r: Record, projection: Record, now: datetime
) -> Literal["expired", "keep_ended"] | None:
    """A record of an earlier generation counts as reset (F8): possibly held, nothing
    acknowledged, owed. Its open offer ends; a write window in progress runs on. The gauges and
    the summary (handoff_declare._RECORDS) and the deletion judgment (`holders`) read a record
    not yet rewritten by the same rule: a change to one is a change to all three. An offer
    already past its due time at the Reset that ended its generation ended in silence first,
    so a stall shows the same whether or not a call stored the expiry before the rewrite (G1);
    those readers count no failure or offer of a record of an earlier generation. Returns
    how that offer ended at its due time, as `_expire` does."""
    if r["generation"] == projection["generation"]:
        return None
    # The Reset that first followed the record's generation; one older than 0003: the last.
    ended = projection["ended_generations"].get(str(r["generation"]))
    expired = _expire(r, datetime.fromisoformat(ended) if ended else projection["reset_at"])
    # An owed update or redo is still owed as that: a redo must not become a fill the owner
    # may acknowledge because its store already holds the revision.
    kept = r["kind"] if r["owed_since"] is not None and r["kind"] in ("update", "redo") else None
    r["generation"], r["reset_unacked"], r["possibly_held"] = projection["generation"], True, True
    r["confirmed_generation"] = r["confirmed_seq"] = r["confirmed_offer"] = None
    r["confirmed_action"] = None
    _end_offer(r, "superseded")
    r["failures"] = 0
    if r["target_canonical_revision_id"] is None:
        r["kind"] = "removal"
    else:
        r["kind"] = kept or "bulk"
    r["owed_since"] = r["owed_since"] or projection["reset_at"]
    r["next_offer_at"] = now
    return expired


def _raise(r: Record, target: str | None, kind: str, projection: Record, mark: str | None,
           now: datetime, keep: Keep | None = None) -> None:  # fmt: skip
    """A new `seq` for a new target (#406 `bump`): an offer of the old one ends, unless `keep`
    keeps it (§7.4 Kept offers), a write window in progress runs on, and a record owed as
    `update` stays `update` unless the raise is a redo's, which the store may already hold from
    the old program (#433). The first raise that
    brings a record whose target is a revision to the projection's last Redo marks it reached
    (`redo_seq`, §7.4 `redo_pending`), whatever kind it is offered as; a target of nothing
    ends the mark, and a later target of it is a new write, not the Redo's. The caller has
    expired an offer past its due time, so an offer still open here is within its wait."""
    update = r["owed_since"] is not None and r["kind"] == "update" and kind != "redo"
    targeted = r["target_canonical_revision_id"] is not None
    reached = targeted and r["redo_mark"] < projection["redo_number"]
    kept = (
        (keep == "offers" or (keep == "kept_offers" and _kept(r)))
        and targeted
        and target is not None
        and r["offer_state"] == "offered"
        and not _window_open(r, now)
    )
    if kept and not _kept(r):  # the first keep fixes the keep end; a later one moves nothing
        r.update(kept_offer=r["offer_no"], kept_seq=r["seq"], kept_at=now, kept_working=False)
    r["seq"] += 1
    if r["target_canonical_revision_id"] != target:  # a row shows only its target's details
        r["stage"] = r["progress"] = None
    r["target_canonical_revision_id"] = target
    r["kind"] = "removal" if target is None else ("update" if update else kind)
    r["failures"] = 0
    if kept:  # the count of the offer's seq stops no record that has moved to a later one
        r["stopping_offer"] = None
    else:
        _end_offer(r, "superseded")
    r["profile_mark"], r["redo_mark"] = mark, projection["redo_number"]
    if target is None:
        r["redo_seq"] = None
    elif reached:
        r["redo_seq"] = r["seq"]
    r["next_offer_at"] = now
    _derive(r, now)


def _new(projection: Record, key: tuple[str, str, str], tenant_id: str, now: datetime) -> Record:
    r: Record = dict.fromkeys(_SAVED)
    r.update(
        projection=key[0], document_uid=key[1], resource_id=key[2], tenant_id=tenant_id,
        created_at=now, seq=0, generation=projection["generation"], reset_unacked=False,
        possibly_held=False, kind="update", offers_made=0, failures=0, redo_mark=0,
        next_offer_at=now, failed_reports=0, kept_working=False,
    )  # fmt: skip
    return r


async def _save(conn: AsyncConnection, r: Record) -> None:
    params = r | {
        "last_error": _json(r["last_error"]),
        "progress": _json(r["progress"]),
        "acknowledged_error": _json(r["acknowledged_error"]),
    }
    await conn.execute(_UPDATE if "record_id" in r else _INSERT, params)


def _json(value: Any) -> Any:
    return None if value is None else Jsonb(value)


async def projection_row(conn: AsyncConnection, name: str, now: datetime) -> Record:
    """The projection's row, created at its first use. Read first: an insert would wait on a
    transaction that updated the row (a declaration), and the callers hold Document locks."""
    query = f"{_PROJECTION} WHERE projection = %s"
    cursor = conn.cursor(row_factory=dict_row)
    if row := await (await cursor.execute(query, (name,))).fetchone():
        return row
    await conn.execute(
        "INSERT INTO handoff_projection (projection, generation, reset_at, created_at)"
        " VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (name, uuid.uuid4(), now, now),
    )
    row = await (await cursor.execute(query, (name,))).fetchone()
    assert row
    return row


# ---- raises ----------------------------------------------------------------------------------

_DOCUMENT = """
SELECT d.document_uid, d.tenant_id, d.resource_id, d.deleted_at IS NOT NULL AS deleted,
       d.current_canonical_revision_id AS current, s.projections, s.profile_seq
FROM document d LEFT JOIN source s ON (s.tenant_id, s.source_id) = (d.tenant_id, d.source_id)
WHERE d.document_uid = ANY(%s)
"""


def _target(document: Record, projection: str, resource_id: str) -> str | None:
    """What the projection should hold under the record's Resource now (§7.4 Target, E5)."""
    if (
        document["deleted"]
        or document["resource_id"] != resource_id
        or projection not in (document["projections"] or [])
    ):
        return None
    return document["current"]


async def raise_document(
    conn: AsyncConnection,
    document_uid: str,
    now: datetime,
    kind: Literal["update", "bulk"] = "update",
    projections: Collection[str] | None = None,
    keep: Keep | None = None,
) -> None:
    """Raises the `seq` of each record of the Document whose target changed, creating the
    record of a projection that should now hold a revision, inside the caller's transaction,
    which has locked the Document and written the change. A write is offered as `kind`, unless
    the record is owed as `update` already; a removal as `removal`. With `projections`, only
    their records (a Knowledge Profile walk's step). Never a retired projection's. `keep` is
    Canonical Acceptance's alone, when the revision it made current is of a later Source
    Revision than the one it replaced: the raise then keeps a record's open offer by §7.4 Kept
    offers. Every other raise ends it."""
    cursor = conn.cursor(row_factory=dict_row)
    document = await (await cursor.execute(_DOCUMENT, ([document_uid],))).fetchone()
    assert document
    records = await (
        await cursor.execute(
            f"{_SELECT} WHERE document_uid = %s"
            " ORDER BY projection, document_uid, resource_id FOR UPDATE",
            (document_uid,),
        )
    ).fetchall()
    existing = {(r["projection"], r["document_uid"], r["resource_id"]): r for r in records}
    keys = set(existing)
    for projection in document["projections"] or []:
        keys.add((projection, document_uid, document["resource_id"]))
    if projections is not None:
        keys = {k for k in keys if k[0] in projections}
    rows = {p: await projection_row(conn, p, now) for p in sorted({k[0] for k in keys})}
    keys = {k for k in keys if not rows[k[0]]["retire_number"]}  # a retired one gets no records
    for key in sorted(keys):
        target = _target(document, key[0], key[2])
        r = existing.get(key)
        if r is None:
            if target is None:
                continue
            r = _new(rows[key[0]], key, document["tenant_id"], now)
        else:
            before = dict(r)
            # Neither the rewrite's expiry nor this raise's is counted: the caller commits, or
            # rolls back, after we return, so no count here can follow it. An offer of the current
            # generation not expired here is left to the next handoff call, which counts it.
            _rewrite(r, rows[key[0]], now)
            if r["target_canonical_revision_id"] == target:
                if r != before:
                    await _save(conn, r)
                continue
            _expire(r, now)  # at its due time, before this raise
        _raise(r, target, kind, rows[key[0]], document["profile_seq"], now, keep)
        await _save(conn, r)


async def redo_document(
    conn: AsyncConnection, document_uid: str, projection: str, now: datetime
) -> None:
    """Raises, for a declared Redo, the `seq` of each record of the projection and Document whose
    target is a revision and that does not reflect the projection's redo number yet, inside the
    caller's transaction, which has locked the Document: offered as `redo`, a record owed as
    `update` included, since its store may hold that revision from the old program (C6, #433)."""
    cursor = conn.cursor(row_factory=dict_row)
    records = await (
        await cursor.execute(
            f"{_SELECT} WHERE projection = %s AND document_uid = %s"
            " ORDER BY document_uid, resource_id FOR UPDATE",
            (projection, document_uid),
        )
    ).fetchall()
    current = await projection_row(conn, projection, now)  # after the locks: generation rule
    for r in records:
        before = dict(r)
        _rewrite(r, current, now)  # its expiry not counted, as in raise_document
        target = r["target_canonical_revision_id"]
        if target is not None and r["redo_mark"] < current["redo_number"]:
            _expire(r, now)  # not counted, as in raise_document
            _raise(r, target, "redo", current, r["profile_mark"], now)
        if r != before:
            await _save(conn, r)


# ---- tokens ----------------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _caller(projection: str) -> str:
    return _b64(hashlib.sha256(projection.encode()).digest()[:12])


def _sign(key: bytes, projection: str, r: Record) -> str:
    payload = {
        "p": _caller(projection),
        "r": r["record_id"],
        "s": r["seq"],
        "g": _b64(r["generation"].bytes),
        "o": r["offer_no"],
        "a": "r" if r["target_canonical_revision_id"] is None else "w",
        "c": r["target_canonical_revision_id"],
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = hmac.new(key, f"v1.{body}".encode(), hashlib.sha256).digest()
    return f"v1.{body}.{_b64(mac)}"


def _verify(key: bytes, projection: str, token: str) -> _Token:
    try:
        version, body, mac = token.split(".")
        expected = hmac.new(key, f"v1.{body}".encode(), hashlib.sha256).digest()
        if version != "v1" or not hmac.compare_digest(_unb64(mac), expected):
            raise _bad("tokens: a token whose signature fails")
        p = json.loads(_unb64(body))
        if p["p"] != _caller(projection):
            raise _bad("tokens: a token another projection took")
        return _Token(
            int(p["r"]), int(p["s"]), uuid.UUID(bytes=_unb64(p["g"])), int(p["o"]),
            "remove" if p["a"] == "r" else "write", p["c"],
        )  # fmt: skip
    except Refused:
        raise
    except (ValueError, KeyError, TypeError) as error:  # never quotes the token
        raise _bad("tokens: a token the platform did not sign") from error


def _bad(message: str) -> Refused:
    return Refused(400, "INVALID_ARGUMENT", "INVALID_ARGUMENT", message)


async def _key(conn: AsyncConnection) -> bytes:
    """The key that signs the tokens, read on each call: a pod keeps no state."""
    cursor = await conn.execute("SELECT token_key FROM handoff_platform")
    [(key,)] = await cursor.fetchall()
    return bytes(key)


async def _tokens(conn: AsyncConnection, projection: str, tokens: list[str]) -> list[_Token]:
    """Every token checked before any record is read: one bad token fails the whole call with
    400 INVALID_ARGUMENT."""
    key = await _key(conn)
    return [_verify(key, projection, t) for t in tokens]


@dataclass
class _Ended:
    """The offers a handoff call found ended at their due time on the records it locked: counted
    and logged once the call has committed."""

    expired: int = 0
    keep_ended: list["_Item"] = field(default_factory=list)

    def settle(self, r: Record, current: Record, now: datetime) -> None:
        """Rewrites and expires a record, as every call does to one it has locked."""
        seq = r["kept_seq"]  # the end clears it
        for how in (_rewrite(r, current, now), _expire(r, now)):
            if how == "expired":
                self.expired += 1
            elif how == "keep_ended":
                item = (r["document_uid"], r["resource_id"], seq, "write", None, how, None,
                        None, None)  # fmt: skip
                self.keep_ended.append(item)

    def count(self, projection: str) -> None:
        if self.expired:
            offers_expired.labels(projection).inc(self.expired)
        if self.keep_ended:
            offers_keep_ended.labels(projection).inc(len(self.keep_ended))


async def _lock(
    conn: AsyncConnection, projection: str, tokens: list[_Token], now: datetime
) -> tuple[Record, dict[int, Record], dict[int, Record], _Ended]:
    """Locks the tokens' records of the calling projection, then reads its generation (so a
    Reset committing meanwhile orders before or after the whole call), and rewrites and expires
    them: (projection row, records by id, their state as read, the offers that ended)."""
    cursor = conn.cursor(row_factory=dict_row)
    rows = await (
        await cursor.execute(
            f"{_SELECT} WHERE projection = %s AND record_id = ANY(%s)"
            " ORDER BY document_uid, resource_id FOR UPDATE",
            (projection, sorted({t.record_id for t in tokens})),
        )
    ).fetchall()
    current = await projection_row(conn, projection, now)
    records, before, ended = {}, {}, _Ended()
    for r in rows:
        before[r["record_id"]] = dict(r)
        ended.settle(r, current, now)
        records[r["record_id"]] = r
    return current, records, before, ended


def _stopped_now(r: Record | None, before: dict[int, Record], said: set[int]) -> bool:
    """Whether this call has recorded the record's stop, true for its first item only (`said`
    keeps them): checked after each item, so a stop its lock stored counts even when an item
    then ends it."""
    if r is None or r["record_id"] in said or not _stored_stop(before[r["record_id"]], r):
        return False
    said.add(r["record_id"])
    return True


async def _save_changed(
    conn: AsyncConnection, records: dict[int, Record], before: dict[int, Record], now: datetime
) -> None:
    for record_id, r in records.items():
        _derive(r, now)
        if r != before[record_id]:
            await _save(conn, r)


# ---- the four calls --------------------------------------------------------------------------

# The owed records of the current generation with no current offer whose retry time and write
# window have passed, in offer order (C5): removals, day-to-day changes, then bulk work, each
# owed longest first; with `removals_only`, the removals alone (#476), told by the target as the
# offer's action and order are; none stopped (`stopped`: being owed, its seq is unacknowledged).
# handoff_record_owed reads only the owed records.
_OWED = f"""
{_SELECT}
WHERE projection = %(projection)s AND owed_since IS NOT NULL AND generation = %(generation)s
  AND next_offer_at <= %(now)s AND (offer_state IS NULL OR offer_due <= %(now)s)
  AND (window_end IS NULL OR window_end <= %(now)s)
  AND (NOT %(removals_only)s OR target_canonical_revision_id IS NULL)
  AND (stopped_at IS NULL OR (failed_generation, failed_seq) <> (generation, seq))
  AND NOT ({STOP_DUE.format(r="")})
ORDER BY CASE kind WHEN 'removal' THEN 0 WHEN 'update' THEN 1 ELSE 2 END, owed_since,
         document_uid, resource_id
LIMIT %(limit)s FOR UPDATE SKIP LOCKED
"""

# The owed records stopped by silence that no call has stored: `take` stores them (#507).
# shortcut: scans the projection's owed records as _OWED does (EXPLAIN on 200k owed: 9 ms, _OWED
# 34 ms); add a partial index on stopping_offer when #99 measures owed records in the millions.
_STOPPING = f"""
{_SELECT}
WHERE projection = %(projection)s AND owed_since IS NOT NULL AND generation = %(generation)s
  AND {STOP_DUE.format(r="")}
LIMIT 1000 FOR UPDATE SKIP LOCKED
"""

# The records not rewritten since a Reset, all owed, none stopped (the rewrite moves a record off
# its count's generation), ranked as their rewrite will rank them. The two ranges read
# handoff_record_generation, so no record is read when there are none.
# shortcut: after a Reset each take reads and sorts every record not yet rewritten; add a
# rewrite walk to `declare` when #99 measures a projection's records in the millions.
_RESET = f"""
{_SELECT}
WHERE projection = %(projection)s
  AND (generation < %(generation)s OR generation > %(generation)s)
  AND (window_end IS NULL OR window_end <= %(now)s)
  AND (NOT %(removals_only)s OR target_canonical_revision_id IS NULL)
ORDER BY CASE WHEN target_canonical_revision_id IS NULL THEN 0
              WHEN owed_since IS NOT NULL AND kind = 'update' THEN 1 ELSE 2 END,
         coalesce(owed_since, %(reset_at)s), document_uid, resource_id
LIMIT %(limit)s FOR UPDATE SKIP LOCKED
"""


def _offer_order(r: Record, projection: Record) -> tuple[int, datetime, str, str]:
    if r["target_canonical_revision_id"] is None:
        rank = 0
    elif r["kind"] == "update" and r["owed_since"] is not None:
        rank = 1
    else:
        rank = 2
    since = r["owed_since"] or projection["reset_at"]
    return rank, since, r["document_uid"], r["resource_id"]


async def _candidates(
    conn: AsyncConnection, projection: Record, limit: int, now: datetime, removals_only: bool
) -> tuple[list[Record], list[Record]]:
    """Locked: the records whose silent stop `take` is to store, which it never offers, and the
    records it may offer, in offer order, at most `limit`."""
    cursor = conn.cursor(row_factory=dict_row)
    params = projection | {"limit": limit, "now": now, "removals_only": removals_only}
    stopping = await (await cursor.execute(_STOPPING, params)).fetchall()
    rows = await (await cursor.execute(_RESET, params)).fetchall()
    rows += await (await cursor.execute(_OWED, params)).fetchall()
    return stopping, sorted(rows, key=lambda r: _offer_order(r, projection))[:limit]


async def take(
    conn: AsyncConnection,
    pipeline: Pipeline,
    limit: int,
    now: datetime,
    removals_only: bool = False,
) -> list[Offer]:
    """`take` (§7.4 Offers): at most `limit` owed records, each now offered to this caller only;
    a record two callers pull at once goes to one of them (E3). With `removals_only`, only the
    removals, in the same order (#476); either way it is a take for the take clock. Nothing
    within RESTORE_HOLD after a restore of the platform's database was applied: a write window
    the rewind lost may still be open. Each offer of a write counts a delivery (#507), and the
    take stores the stops of deliveries that ended in silence, whatever it offers."""
    most = max_failed_reports(pipeline)
    projection = pipeline.track
    cursor = await conn.execute("SELECT token_key, restore_applied_at FROM handoff_platform")
    [(key, restored)] = await cursor.fetchall()
    key = bytes(key)
    restoring = restored is not None and now < restored + RESTORE_HOLD
    offers: list[Offer] = []
    offered: list[Record] = []
    stored: list[Record] = []
    ended = _Ended()
    async with conn.transaction():
        row = await projection_row(conn, projection, now)
        stopping, rows = (
            ([], []) if restoring else await _candidates(conn, row, limit, now, removals_only)
        )
        current = await projection_row(conn, projection, now)  # after the locks: generation rule
        for i, r in enumerate(stopping + rows):
            before = dict(r)
            ended.settle(r, current, now)
            _derive(r, now)
            owed = (
                r["owed_since"] is not None and not r["offer_state"] and r["next_offer_at"] <= now
            )
            if _stored_stop(before, r):
                stored.append(r)
            elif owed and i >= len(stopping) and not stopped(r):  # a stopping row: never offered
                removal = r["target_canonical_revision_id"] is None
                r["offers_made"] += 1
                r.update(offer_no=r["offers_made"], offer_state="offered", offered_at=now)
                r["offered_canonical_revision_id"] = r["target_canonical_revision_id"]
                r.update(offer_due=now + _wait(pipeline, removal), stage=None, progress=None)
                _next_offer(r, r["offer_due"], r["failures"] + 1)
                if not removal:  # a removal is never stopped
                    _count_delivery(r, most)
                offered.append(r)
            await _save(conn, r)
        revisions = await _source_revisions(
            conn, [r["target_canonical_revision_id"] for r in offered]
        )
        for r in offered:
            crv = r["target_canonical_revision_id"]
            offers.append(
                Offer(
                    token=_sign(key, projection, r),
                    document_uid=r["document_uid"],
                    resource_id=r["resource_id"],
                    action="remove" if crv is None else "write",
                    kind=r["kind"],
                    source_revision_id=revisions.get(crv) if crv else None,
                    canonical_revision_id=crv,
                )
            )
    # Outside the transaction: concurrent takes would otherwise wait on the projection row.
    await conn.execute(
        "UPDATE handoff_projection SET last_take_at = greatest(last_take_at, %s)"
        " WHERE projection = %s",
        (now, projection),
    )
    takes_made.labels(projection, str(removals_only).lower()).inc()
    for o in offers:
        offers_made.labels(projection, o.kind).inc()
    ended.count(projection)
    _count_stops(projection, {r["record_id"] for r in stored})
    items: list[_Item] = [
        (o.document_uid, o.resource_id, r["seq"], o.action, o.kind, "offered", None, None, None)
        for o, r in zip(offers, offered, strict=True)
    ]
    items += [
        (r["document_uid"], r["resource_id"], r["seq"], "write", r["kind"], "expired", None, True,
         None)
        for r in stored
    ]  # fmt: skip
    _log(projection, "take", items + ended.keep_ended, removals_only=removals_only)
    return offers


async def _source_revisions(conn: AsyncConnection, crvs: list[str | None]) -> dict[str, str]:
    cursor = await conn.execute(
        "SELECT canonical_revision_id, source_revision_id FROM canonical_revision"
        " WHERE canonical_revision_id = ANY(%s)",
        ([c for c in crvs if c],),
    )
    return dict(await cursor.fetchall())


async def working(
    conn: AsyncConnection, pipeline: Pipeline, items: list[WorkingItem], now: datetime
) -> list[Result]:
    """`working` (§7.4 Still working): the current offer of each token's record, outside a
    write window, waits again from now and keeps its stage and progress; anything else is
    `ignored` and changes nothing."""
    projection = pipeline.track
    tokens = await _tokens(conn, projection, [i.token for i in items])
    results: list[Result] = []
    logged = []
    said: set[int] = set()
    async with conn.transaction():
        current, records, before, ended = await _lock(conn, projection, tokens, now)
        for item, t in zip(items, tokens, strict=True):
            r = records.get(t.record_id)
            kept = r is not None and _kept_token(r, t)
            if (
                r is not None
                and t.generation == current["generation"]
                and r["offer_no"] == t.offer
                and r["offer_state"] == "offered"
            ):
                wait = _wait(pipeline, t.action == "remove")
                r["offer_due"], r["stalled_at"] = now + wait, None
                if _kept(r):  # no later than its keep end, and no details of its round shown
                    r["offer_due"] = min(r["offer_due"], r["kept_at"] + wait)
                    r["kept_working"], r["next_offer_at"] = True, r["offer_due"]
                else:
                    _next_offer(r, r["offer_due"], r["failures"] + 1)
                    progress = item.progress.model_dump() if item.progress else None
                    r.update(stage=item.stage, progress=progress)
                results.append(Result(result="taken"))
            else:
                results.append(Result(result="ignored"))
            stops = _stopped_now(r, before, said)
            logged.append(_item(r, t, results[-1].result, None, stops, kept))
        await _save_changed(conn, records, before, now)
    ended.count(projection)
    _count_stops(projection, said)
    _log(projection, "working", logged + ended.keep_ended)
    return results


async def confirm(
    conn: AsyncConnection, pipeline: Pipeline, tokens: list[str], now: datetime
) -> list[Answer]:
    """`confirm` (§7.4 Confirmations), per token in order: `write`, with the seconds left in
    the write window, when its generation and `seq` are current, the target computed now is
    its own, the record is not acknowledged at that `seq`, and no other write is in its window;
    `done` when acknowledged at that `seq`; `discard` otherwise. A `write` opens the window and
    makes the record possibly held; the same token asks again within its window and gets the
    time left. The Documents are locked first, so a deletion either sees the write or the
    write is refused."""
    projection = pipeline.track
    window = timedelta(seconds=cast(int, pipeline.write_window_s))
    parsed = await _tokens(conn, projection, tokens)
    answers: list[Answer] = []
    logged = []
    said: set[int] = set()
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT DISTINCT document_uid FROM handoff_record"
            " WHERE projection = %s AND record_id = ANY(%s)",
            (projection, sorted({t.record_id for t in parsed})),
        )
        uids = [uid for (uid,) in await cursor.fetchall()]
        # A statement of its own: one that waits for the lock reads rows as they were at its start.
        await conn.execute(
            "SELECT 1 FROM document WHERE document_uid = ANY(%s)"
            " ORDER BY document_id, document_uid FOR UPDATE",
            (uids,),
        )
        cursor = conn.cursor(row_factory=dict_row)
        rows = await (await cursor.execute(_DOCUMENT, (uids,))).fetchall()
        documents = {d["document_uid"]: d for d in rows}
        current, records, before, ended = await _lock(conn, projection, parsed, now)
        for t in parsed:
            r = records.get(t.record_id)
            kept = r is not None and _kept_token(r, t)
            answer = _answer(r, t, current, documents, now)
            if answer == "done" and r is not None and kept:
                _end_kept(r, r["acknowledged_outcome"], now)  # an earlier holder settled its seq
            if answer == "write" and r is not None and not _mine(r, t, now):
                marked = r["offer_state"] is not None and r["stopping_offer"] == r["offer_no"]
                r.update(
                    confirmed_generation=t.generation, confirmed_seq=t.seq,
                    confirmed_action=t.action, confirmed_offer=t.offer, window_end=now + window,
                    offer_no=t.offer, offer_state="writing", offer_due=now + window,
                    possibly_held=True,
                )  # fmt: skip
                # The mark goes with the open offer it sits on; one on an ended one is void (#507).
                r["stopping_offer"] = t.offer if marked else None
                if kept:  # its window's end is followed by no interval
                    r["next_offer_at"] = r["offer_due"]
                else:
                    _next_offer(r, r["offer_due"], r["failures"] + 1)
            if answer == "write" and r is not None:
                left = int((r["window_end"] - now).total_seconds())
                answers.append(Answer(answer="write", write_within_s=left))
            else:
                answers.append(Answer(answer=answer))
            logged.append(_item(r, t, answer, None, _stopped_now(r, before, said), kept))
        await _save_changed(conn, records, before, now)
    ended.count(projection)
    _count_stops(projection, said)
    for a in answers:
        answers_given.labels(projection, a.answer).inc()
    _log(projection, "confirm", logged + ended.keep_ended)
    return answers


def _kept_token(r: Record, t: _Token) -> bool:
    """The token is that of the record's kept offer, and the offer has not ended."""
    return _kept(r) and r["offer_no"] == t.offer


def _end_kept(r: Record, how: str, at: datetime) -> None:
    """A kept offer's end is followed by no retry interval: the record, when owed, is offered
    at once, or when a write window still open on it ends (§7.4 Kept offers)."""
    _end_offer(r, how, at)
    r["next_offer_at"] = at


def _mine(r: Record, t: _Token, now: datetime) -> bool:
    """The record's write window is open and was opened for this token."""
    let_through = (r["confirmed_offer"], r["confirmed_generation"], r["confirmed_seq"])
    return _window_open(r, now) and let_through == (t.offer, t.generation, t.seq)


def _answer(
    r: Record | None, t: _Token, current: Record, documents: dict[str, Record], now: datetime
) -> Literal["write", "discard", "done"]:
    if r is None or t.generation != current["generation"]:
        return "discard"
    kept = _kept_token(r, t)  # the one token of an earlier `seq` that may still be confirmed
    if t.seq != r["seq"] and not kept:
        return "discard"
    if (r["acknowledged_generation"], r["acknowledged_seq"]) == (current["generation"], t.seq):
        return "done"
    target = _target(documents[r["document_uid"]], r["projection"], r["resource_id"])
    # A kept offer's write stands while the record's later target does: any other change of
    # the Document ended the offer at its raise, or is a profile change not raised yet.
    stands = r["target_canonical_revision_id"] if kept else t.canonical_revision_id
    if target != (stands if t.action == "write" else None):
        return "discard"  # deleted, superseded, rebound or out of the Knowledge Profile
    if _window_open(r, now) and not _mine(r, t, now):
        return "discard"  # another worker's write is in its window
    return "write"


async def report(
    conn: AsyncConnection, pipeline: Pipeline, items: list[ReportItem], now: datetime
) -> tuple[list[Result], list[str]]:
    """`report` (§7.4 Reports), per item in order. `done` acknowledges the write its token's
    confirmation let through, and `skipped` a target the owner does not write: `taken` when the
    token's generation is current and its `seq` above the one acknowledged, else `ignored`; a
    `done` whose write was not the last let through is refused `UNCONFIRMED`, a skipped removal
    `REMOVAL_NOT_SKIPPABLE`. `failed` is taken from the current offer's token only and puts
    the next offer off by the retry interval. A refused or ignored item changes nothing. Also
    returns the Documents whose readiness the caller recomputes after the commit (§7.4
    Readiness changes): those of each `done` or `skipped` taken or ignored (a skip settles a
    request, §5.5) and of each record the call stops (#479, #507). An acknowledgement's time
    is the database's clock read once the records are locked, not `now` (#481)."""
    projection = pipeline.track
    tokens = await _tokens(conn, projection, [i.token for i in items])
    results: list[Result] = []
    recompute: set[str] = set()
    logged = []
    said: set[int] = set()
    async with conn.transaction():
        current, records, before, ended = await _lock(conn, projection, tokens, now)
        # shortcut: ordered while the database's clock does not step back between two
        # transactions that contend for the record, with one primary; order without a time
        # (each record's state at the deletion) when admission moves off PostgreSQL (#239).
        [(acknowledged_at,)] = await (await conn.execute("SELECT clock_timestamp()")).fetchall()
        for item, t in zip(items, tokens, strict=True):
            r = records.get(t.record_id)
            kept = r is not None and _kept_token(r, t)
            result = _report(r, t, item, current, now, acknowledged_at)
            results.append(result)
            stops_now = _stopped_now(r, before, said)
            # An ignored `done` is also a resend whose first answer was lost (§7.4); a stop
            # makes its row final, which may settle a request (§5.5, #479).
            if r is not None and (
                (item.outcome != "failed" and result.result != "refused") or stops_now
            ):
                recompute.add(r["document_uid"])
            reason = result.reason or (item.error.reason if item.error else None)
            logged.append(_item(r, t, result.result, reason, stops_now, kept))
        await _save_changed(conn, records, before, now)
    ended.count(projection)
    for item, result in zip(items, results, strict=True):
        reports_received.labels(projection, item.outcome, result.result).inc()
    _count_stops(projection, said)
    _log(projection, "report", logged + ended.keep_ended)
    return results, sorted(recompute)


def _report(
    r: Record | None,
    t: _Token,
    item: ReportItem,
    current: Record,
    now: datetime,
    acknowledged_at: datetime,
) -> Result:
    generation = current["generation"]
    if r is None or t.generation != generation:
        return Result(result="ignored")
    kept = _kept_token(r, t)
    error = item.error.model_dump() if item.error else None
    if item.outcome == "failed":
        if r["offer_no"] != t.offer or not r["offer_state"]:
            return Result(result="ignored")  # an earlier holder's
        if not stopped(r):  # a stopped row keeps the error it stopped with (#507)
            r["last_error"] = error
        r["stalled_at"] = None
        if kept:  # no failure of the record's later `seq`, and no interval (§7.4 Counting)
            _end_kept(r, "failed", now)
            return Result(result="taken")
        r["failures"] += 1
        if r["offer_no"] == r["stopping_offer"]:  # before _end_offer, which clears the mark
            _stop(r, acknowledged_at)
        _end_offer(r, "failed", now)
        _next_offer(r, now, r["failures"])
        return Result(result="taken")
    if item.outcome == "skipped" and t.action == "remove":
        return Result(result="refused", reason="REMOVAL_NOT_SKIPPABLE")
    if r["acknowledged_generation"] == generation and t.seq <= r["acknowledged_seq"]:
        if kept:  # an earlier holder settled the kept offer's seq: its holder has answered
            _end_kept(r, r["acknowledged_outcome"], now)
        return Result(result="ignored")  # a resend, or an older seq (#406 ABA, NC2)
    if item.outcome == "done":
        if (r["confirmed_generation"], r["confirmed_seq"]) != (t.generation, t.seq):
            return Result(result="refused", reason="UNCONFIRMED")
        r["served_canonical_revision_id"] = t.canonical_revision_id
        if t.action == "remove" and r["confirmed_action"] == "remove":
            r["possibly_held"] = False
        if _mine(r, t, now):  # the write landed: its window is over
            r["window_end"] = now
    if r["redo_seq"] is not None and t.seq >= r["redo_seq"]:  # not an earlier seq's (#433)
        r["redo_seq"] = None
    r.update(
        acknowledged_generation=generation, acknowledged_seq=t.seq,
        acknowledged_outcome=item.outcome, acknowledged_action=t.action,
        acknowledged_canonical_revision_id=t.canonical_revision_id, reset_unacked=False,
        stalled_at=None, acknowledged_at=acknowledged_at, acknowledged_error=error,
    )  # fmt: skip
    if t.seq == r["seq"]:  # settled: no offer stays open on it
        r["failures"] = 0
        _end_offer(r, item.outcome, now)
    elif kept:  # the record stays owed for its later target
        _end_kept(r, item.outcome, now)
    return Result(result="taken")


def _stored_stop(before: Record, r: Record) -> bool:
    """Whether this call recorded the record's stop (#479, #507), whatever its items then do; not
    a stop a Reset or raise in the same rewrite already moved the record off."""
    anchored = (r["failed_generation"], r["failed_seq"]) == (r["generation"], r["seq"])
    return before["stopped_at"] is None and r["stopped_at"] is not None and anchored


def _count_stops(projection: str, said: set[int]) -> None:
    if said:
        stops_made.labels(projection).inc(len(said))


_Item = tuple[
    str | None, str | None, int, str, str | None, str, str | None, bool | None, bool | None
]


def _item(
    r: Record | None, t: _Token, outcome: str, reason: str | None, stops: bool, kept: bool
) -> _Item:
    """`stopped` only on the item whose call stops the record, `kept` only on one whose token
    is the record's kept offer's."""
    if r is None:
        return (None, None, t.seq, t.action, None, outcome, reason, stops or None, None)
    return (r["document_uid"], r["resource_id"], t.seq, t.action, r["kind"], outcome, reason,
            stops or None, kept or None)  # fmt: skip


def _log(projection: str, operation: str, items: list[_Item], **call: Any) -> None:
    """One line per call: its counts and `call` (a take's `removals_only`), and per item its ids,
    `seq`, action, kind and answer or result, `stopped` on the item whose call stopped its
    record (#479, #507), and `kept` on one whose token is a kept offer's, with an item
    `keep_ended` for a kept offer the call found ended at its keep end (#520); never a token or
    an error's message."""
    fields = ("document_uid", "resource_id", "seq", "action", "kind", "result", "reason",
              "stopped", "kept")  # fmt: skip
    listed = [{k: v for k, v in zip(fields, i, strict=True) if v is not None} for i in items]
    counts = Counts(i[5] for i in items)
    log.info(
        "handoff %s",
        operation,
        extra={"correlation": {"projection": projection, "operation": operation,
                               "items_count": len(items), "counts": dict(counts),
                               "items": listed} | call},
    )  # fmt: skip


# A record of an earlier generation, or one rewritten by a Reset and not acknowledged since,
# counts as reset and is possibly held: the rule of `_rewrite`, a change to one is a change to
# all three. `silent` reads the take clock as handoff_declare._gauges does.
# `removed`: only a record possibly held is offered a removal (§7.4), so it held then or later.
# Both of its times are the database's clock, each read with the record locked (#481).
_HOLDERS = """
SELECT document_uid, projection, silent, reset, held FROM (
    SELECT r.document_uid, r.projection, r.resource_id,
           p.projection IS NULL OR coalesce(p.last_take_at, p.created_at) < %(silent_before)s
               AS silent,
           r.generation IS DISTINCT FROM p.generation OR r.reset_unacked AS reset,
           r.possibly_held OR r.generation IS DISTINCT FROM p.generation AS held,
           r.acknowledged_action = 'remove' AND r.acknowledged_at >= d.deleted_at AS removed
    FROM handoff_record r JOIN document d USING (document_uid)
    LEFT JOIN handoff_projection p USING (projection)
    WHERE r.document_uid = ANY(%(uids)s)) records
WHERE held OR removed
ORDER BY document_uid, projection, resource_id
"""


async def deletion_records(
    conn: AsyncConnection, uids: Collection[str], now: datetime
) -> dict[str, list[dict[str, Any]]]:
    """Per Document, the records a deletion judgment and a delete request's rows read (§5.5, §8),
    one query however many: each record possibly held, and each whose removal was acknowledged
    since the deletion, with `projection`, `held` (possibly held), `silent` (its projection's
    last take, or its creation, more than SILENT before `now`; a record whose projection has no
    row counts as silent and holds) and `reset` (it counts as reset). Reads without locks.
    "Since the deletion" follows the order of the transactions that recorded the deletion and
    the acknowledgement (§5.5)."""
    cursor = conn.cursor(row_factory=dict_row)
    params = {"uids": list(uids), "silent_before": now - SILENT}
    found: dict[str, list[dict[str, Any]]] = {}
    for r in await (await cursor.execute(_HOLDERS, params)).fetchall():
        found.setdefault(r.pop("document_uid"), []).append(r)
    return found


def held(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The records of `deletion_records` that are possibly held: each holds its deletion back."""
    return [r for r in records if r["held"]]


async def holders(conn: AsyncConnection, document_uid: str, now: datetime) -> list[dict[str, Any]]:
    """The Document's records that are possibly held (§8 How the pilot does it), one per
    record, as deletion_records gives them."""
    return held((await deletion_records(conn, [document_uid], now)).get(document_uid, []))


@dataclass(frozen=True)
class Served:
    source_revision_id: str
    source_version: str | None  # as the Source Revision carries it now (#258)


async def served(conn: AsyncConnection, uids: Collection[str]) -> dict[str, dict[str, Served]]:
    """Per Document and projection, the Source Revision the projection's record in the
    Document's current Resource holds as served (§7.4 The record): set by a `done`, so a write
    confirmed and not yet acknowledged counts for nothing."""
    cursor = await conn.execute(
        "SELECT r.document_uid, r.projection, c.source_revision_id, s.source_version"
        " FROM handoff_record r"
        " JOIN document d ON d.document_uid = r.document_uid AND d.resource_id = r.resource_id"
        " JOIN canonical_revision c ON c.canonical_revision_id = r.served_canonical_revision_id"
        " JOIN source_revision s ON s.source_revision_id = c.source_revision_id"
        " WHERE r.document_uid = ANY(%s)",
        (list(uids),),
    )
    found: dict[str, dict[str, Served]] = {}
    for uid, projection, srv, version in await cursor.fetchall():
        found.setdefault(uid, {})[projection] = Served(srv, version)
    return found


@dataclass(frozen=True)
class RowFacts:
    """A required projection's row on a `process` request (§5.5), as the platform holds it."""

    projection: str
    state: Literal["served", "skipped", "failed", "waiting"]
    # the skip's or failure's error block; a silent stop's: SILENT_STOP
    error: dict[str, Any] | None
    reported_at: datetime | None  # when the platform took that report, or the stop's time
    stalled_at: datetime | None  # a waiting row's: the due time its silent offer passed
    details: dict[str, Any] | None  # the last "still working" of a target of R or later
    taken_at: datetime | None  # the record's last take, when it was of a target of R or later
    stopped: bool = False  # a failed row the platform offers no more: final (§7.4 Reports)


async def rows(
    conn: AsyncConnection, wanted: Sequence[tuple[str, str, Sequence[str]]], now: datetime
) -> list[list[RowFacts]]:
    """For each (document_uid, source_revision_id R, projections) of `wanted`, the row of each of
    those projections, in order, for a request of the Document's Source Revision R (§5.5,
    §7.2): from the projection's record in the Document's current Resource, whatever its
    generation (G1), compared by Source Revision, never by `seq`. Four queries however many
    Documents `wanted` names, so a page of them costs what one does. Reads without locks and
    writes nothing; a record is read as the next call that locks it would leave it (`_lock`:
    rewritten under a Reset, then its silent offer expired)."""
    if not wanted:
        return []
    cursor = conn.cursor(row_factory=dict_row)
    records = await (
        await cursor.execute(
            f"SELECT {', '.join(f'r.{c}' for c in RECORD_COLUMNS)} FROM handoff_record r"
            " JOIN document d ON d.document_uid = r.document_uid AND d.resource_id = r.resource_id"
            " WHERE r.document_uid = ANY(%s) AND r.projection = ANY(%s)",
            ([uid for uid, _, _ in wanted], list({p for _, _, names in wanted for p in names})),
        )
    ).fetchall()
    current = {
        p["projection"]: p
        for p in await (
            await cursor.execute(
                f"{_PROJECTION} WHERE projection = ANY(%s)",
                (list({r["projection"] for r in records}),),
            )
        ).fetchall()
    }
    found: dict[tuple[str, str], Record] = {}
    for record in records:
        r = dict(record)
        if (projection := current.get(r["projection"])) is not None:  # else no Reset is known
            _rewrite(r, projection, now)
        _expire(r, now)
        found[r["document_uid"], r["projection"]] = r
    crvs = {
        r[column]
        for r in found.values()
        for column in ("served_canonical_revision_id", "acknowledged_canonical_revision_id",
                       "last_end_canonical_revision_id", "target_canonical_revision_id",
                       "offered_canonical_revision_id")
    }  # fmt: skip
    cursor = await conn.execute(
        "SELECT c.canonical_revision_id, s.sequence FROM canonical_revision c"
        " JOIN source_revision s ON s.source_revision_id = c.source_revision_id"
        " WHERE c.canonical_revision_id = ANY(%s)",
        ([c for c in crvs if c],),
    )
    sequences: dict[str, int] = dict(await cursor.fetchall())
    cursor = await conn.execute(
        "SELECT source_revision_id, sequence FROM source_revision"
        " WHERE source_revision_id = ANY(%s)",
        ([srv for _, srv, _ in wanted],),
    )
    at_least: dict[str, int] = dict(await cursor.fetchall())
    return [
        [_row(p, found.get((uid, p)), sequences, at_least[srv]) for p in names]
        for uid, srv, names in wanted
    ]


def _row(projection: str, r: Record | None, sequences: dict[str, int], at_least: int) -> RowFacts:
    """§5.5's first row that holds: served, skipped, failed, else waiting."""
    if r is None:
        return RowFacts(projection, "waiting", None, None, None, None, None)

    def reaches(crv: str | None) -> bool:  # a revision of R or a later Source Revision
        return crv is not None and sequences.get(crv, 0) >= at_least

    if reaches(r["served_canonical_revision_id"]):
        return RowFacts(projection, "served", None, None, None, None, None)
    working = r["stage"] is not None or r["progress"] is not None
    details = (
        {"stage": r["stage"], "progress": r["progress"]}
        if working and reaches(r["target_canonical_revision_id"])
        else None
    )
    taken = r["offered_at"] if reaches(r["offered_canonical_revision_id"]) else None
    acknowledged = r["acknowledged_canonical_revision_id"]
    if (
        r["acknowledged_outcome"] == "skipped"
        and acknowledged == r["target_canonical_revision_id"]
        and reaches(acknowledged)
    ):
        error, at = r["acknowledged_error"], r["acknowledged_at"]
        return RowFacts(projection, "skipped", error, at, None, details, taken)
    # Before the last end: a late token's silent window ends no stop (§7.4 Confirmations).
    if stopped(r) and reaches(r["target_canonical_revision_id"]):
        error, at = r["last_error"], r["stopped_at"]
        return RowFacts(projection, "failed", error, at, None, details, taken, stopped=True)
    if r["last_end"] == "failed" and reaches(r["last_end_canonical_revision_id"]):
        error, at = r["last_error"], r["last_end_at"]
        return RowFacts(projection, "failed", error, at, None, details, taken)
    return RowFacts(projection, "waiting", None, None, r["stalled_at"], details, taken)
