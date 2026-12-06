"""The projection handoff (admission spec §7.4, ADR-0018, #412): one record per projection,
Document and Resource, and the four calls a projection makes on it. `take` hands out the owed
records, `working` extends an offer's wait, `confirm` lets a store write through or not, and
`report` takes the acknowledgement. `raise_document` raises a Document's records in the
transaction that changed it (Canonical Acceptance, Source Deletion; #205 for a rebind).

The rules follow #406's simulated model: a record's `seq` orders acknowledgements (ABA), one
offer and one write window at a time per record, a raise ends an offer, and an offer that is
silent past its due time ends as a failure, observed by the next call that touches the record.
A record written under an earlier generation of its projection counts as reset, and the call
that next locks it rewrites it under the current one. Every call is one transaction, committed
before it answers. Lock order: Documents (by document_id, document_uid), then records (by key).

Metrics: `kp_handoff_offers_total` by projection and kind, `kp_handoff_answers_total` by
projection and answer, `kp_handoff_reports_total` by projection, outcome and result, and
`kp_handoff_offers_expired_total` by projection, counted when a call observes the expiry."""

import base64
import hashlib
import hmac
import json
import logging
import uuid
from collections import Counter as Counts
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from prometheus_client import Counter
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, model_validator

from kp_admission.reports import ErrorBlock, Pipeline, Progress

log = logging.getLogger(__name__)

offers_made = Counter("kp_handoff_offers", "handoff offers made", ["projection", "kind"])
answers_given = Counter("kp_handoff_answers", "handoff confirmations", ["projection", "answer"])
reports_received = Counter(
    "kp_handoff_reports", "handoff reports", ["projection", "outcome", "result"]
)
offers_expired = Counter(
    "kp_handoff_offers_expired", "handoff offers silent past their due time", ["projection"]
)

# After k failures in a row the next offer waits 30 s × 2^(k-1), at most these (B6, F6).
RETRY_S, CAP_S, REMOVAL_CAP_S = 30, 3600, 300
TOKEN_MAX = 512
Token = Field(min_length=1, max_length=TOKEN_MAX)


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
    token: str = Token
    stage: str | None = None
    progress: Progress | None = None


class ReportItem(BaseModel, extra="forbid"):
    token: str = Token
    outcome: Literal["done", "skipped", "failed"]
    error: ErrorBlock | None = None

    @model_validator(mode="after")
    def _error_unless_done(self) -> "ReportItem":
        if (self.outcome == "done") != (self.error is None):
            raise ValueError("error is required for skipped and failed, and only for them")
        return self


class BadToken(ValueError):
    """A token whose signature fails or that another projection took: the whole call is 400."""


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
    "progress", "profile_mark", "redo_mark",
)  # fmt: skip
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


def _interval(failures: int, removal: bool) -> timedelta:
    return timedelta(
        seconds=min(RETRY_S * 2 ** (failures - 1), REMOVAL_CAP_S if removal else CAP_S)
    )


def _wait(pipeline: Pipeline, removal: bool) -> timedelta:
    seconds = pipeline.removal_wait_s if removal else pipeline.wait_s
    assert seconds, "a projection's registration carries its handoff values"
    return timedelta(seconds=seconds)


def _owed(r: Record) -> bool:
    settled = (r["acknowledged_generation"], r["acknowledged_seq"]) == (r["generation"], r["seq"])
    return not settled and (r["target_canonical_revision_id"] is not None or r["possibly_held"])


def _derive(r: Record, now: datetime) -> None:
    """owed_since from the rest: kept while owed (the record owed longest goes first)."""
    r["owed_since"] = (r["owed_since"] or now) if _owed(r) else None


def _window_open(r: Record, now: datetime) -> bool:
    return r["window_end"] is not None and r["window_end"] > now


def _end_offer(r: Record, how: str) -> None:
    if r["offer_state"]:
        r["offer_state"], r["last_end"] = None, how
        r["last_end_canonical_revision_id"] = r["target_canonical_revision_id"]


def _expire(r: Record, now: datetime) -> None:
    """An offer silent past its due time ends as a failure (#406 `expire`)."""
    if r["offer_state"] and r["offer_due"] <= now:
        r["failures"] += 1
        _end_offer(r, "expired")
        r["stalled_at"] = r["offer_due"]
        removal = r["target_canonical_revision_id"] is None
        r["next_offer_at"] = r["offer_due"] + _interval(r["failures"], removal)
        offers_expired.labels(r["projection"]).inc()


def _rewrite(r: Record, projection: Record, now: datetime) -> None:
    """A record of an earlier generation counts as reset (F8): possibly held, nothing
    acknowledged, owed. Its open offer ends; a write window in progress runs on."""
    if r["generation"] == projection["generation"]:
        return
    update = r["owed_since"] is not None and r["kind"] == "update"
    r["generation"], r["reset_unacked"], r["possibly_held"] = projection["generation"], True, True
    r["confirmed_generation"] = r["confirmed_seq"] = r["confirmed_offer"] = None
    r["confirmed_action"] = None
    _end_offer(r, "superseded")
    r["failures"] = 0
    if r["target_canonical_revision_id"] is None:
        r["kind"] = "removal"
    else:
        r["kind"] = "update" if update else "bulk"
    r["owed_since"] = r["owed_since"] or projection["reset_at"]
    r["next_offer_at"] = now


def _raise(r: Record, target: str | None, kind: str, projection: Record, mark: str | None,
           now: datetime) -> None:  # fmt: skip
    """A new `seq` for a new target (#406 `bump`): an offer of the old one ends, a write window
    in progress runs on, and a record owed as `update` stays `update`."""
    update = r["owed_since"] is not None and r["kind"] == "update"
    r["seq"] += 1
    r["target_canonical_revision_id"] = target
    r["kind"] = "removal" if target is None else ("update" if update else kind)
    r["failures"] = 0
    _end_offer(r, "superseded")
    r["profile_mark"], r["redo_mark"] = mark, projection["redo_number"]
    r["next_offer_at"] = now
    _derive(r, now)


def _new(projection: Record, key: tuple[str, str, str], tenant_id: str, now: datetime) -> Record:
    r: Record = dict.fromkeys(_SAVED)
    r.update(
        projection=key[0], document_uid=key[1], resource_id=key[2], tenant_id=tenant_id,
        created_at=now, seq=0, generation=projection["generation"], reset_unacked=False,
        possibly_held=False, kind="update", offers_made=0, failures=0, redo_mark=0,
        next_offer_at=now,
    )  # fmt: skip
    return r


async def _save(conn: AsyncConnection, r: Record) -> None:
    params = r | {"last_error": _json(r["last_error"]), "progress": _json(r["progress"])}
    await conn.execute(_UPDATE if "record_id" in r else _INSERT, params)


def _json(value: Any) -> Any:
    return None if value is None else Jsonb(value)


async def _projection(conn: AsyncConnection, name: str, now: datetime) -> Record:
    """The projection's row, created at its first use. Read first: an insert would wait on a
    transaction that updated the row (a declaration), and the callers hold Document locks."""
    query = "SELECT * FROM handoff_projection WHERE projection = %s"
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
) -> None:
    """Raises the `seq` of each record of the Document whose target changed, creating the
    record of a projection that should now hold a revision, inside the caller's transaction,
    which has locked the Document and written the change. A write is offered as `kind`, unless
    the record is owed as `update` already; a removal as `removal`."""
    cursor = conn.cursor(row_factory=dict_row)
    document = await (await cursor.execute(_DOCUMENT, ([document_uid],))).fetchone()
    assert document
    records = await (
        await cursor.execute(
            "SELECT * FROM handoff_record WHERE document_uid = %s"
            " ORDER BY projection, document_uid, resource_id FOR UPDATE",
            (document_uid,),
        )
    ).fetchall()
    held = {(r["projection"], r["document_uid"], r["resource_id"]): r for r in records}
    keys = set(held)
    for projection in document["projections"] or []:
        keys.add((projection, document_uid, document["resource_id"]))
    projections = {p: await _projection(conn, p, now) for p in sorted({k[0] for k in keys})}
    for key in sorted(keys):
        target = _target(document, key[0], key[2])
        r = held.get(key)
        if r is None:
            if target is None:
                continue
            r = _new(projections[key[0]], key, document["tenant_id"], now)
        else:
            before = dict(r)
            _rewrite(r, projections[key[0]], now)
            _expire(r, now)
            if r["target_canonical_revision_id"] == target:
                if r != before:
                    await _save(conn, r)
                continue
        _raise(r, target, kind, projections[key[0]], document["profile_seq"], now)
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
            raise BadToken("a token's signature fails")
        p = json.loads(_unb64(body))
        if p["p"] != _caller(projection):
            raise BadToken("a token another projection took")
        return _Token(
            int(p["r"]), int(p["s"]), uuid.UUID(bytes=_unb64(p["g"])), int(p["o"]),
            "remove" if p["a"] == "r" else "write", p["c"],
        )  # fmt: skip
    except BadToken:
        raise
    except (ValueError, KeyError, TypeError) as error:  # never quotes the token
        raise BadToken("a token that is not one the platform signed") from error


async def _tokens(conn: AsyncConnection, projection: str, tokens: list[str]) -> list[_Token]:
    """Every token checked before any record is read: one bad token fails the whole call."""
    cursor = await conn.execute("SELECT token_key FROM handoff_platform")
    [(key,)] = await cursor.fetchall()
    return [_verify(bytes(key), projection, t) for t in tokens]


async def _lock(
    conn: AsyncConnection, projection: str, tokens: list[_Token], now: datetime
) -> tuple[Record, dict[int, Record], dict[int, Record]]:
    """Locks the tokens' records of the calling projection, then reads its generation (so a
    Reset committing meanwhile orders before or after the whole call), and rewrites and expires
    them: (projection row, records by id, their state as read)."""
    cursor = conn.cursor(row_factory=dict_row)
    rows = await (
        await cursor.execute(
            "SELECT * FROM handoff_record WHERE projection = %s AND record_id = ANY(%s)"
            " ORDER BY document_uid, resource_id FOR UPDATE",
            (projection, sorted({t.record_id for t in tokens})),
        )
    ).fetchall()
    current = await _projection(conn, projection, now)
    records, before = {}, {}
    for r in rows:
        before[r["record_id"]] = dict(r)
        _rewrite(r, current, now)
        _expire(r, now)
        records[r["record_id"]] = r
    return current, records, before


async def _commit(
    conn: AsyncConnection, records: dict[int, Record], before: dict[int, Record], now: datetime
) -> None:
    for record_id, r in records.items():
        _derive(r, now)
        if r != before[record_id]:
            await _save(conn, r)


# ---- the four calls --------------------------------------------------------------------------

# The owed records with no current offer whose retry time and write window have passed, in offer
# order (C5): removals, day-to-day changes, then bulk work, each owed longest first. A record of
# an earlier generation counts as reset and owed, with the kind and time its rewrite gives it.
# shortcut: records not yet rewritten after a Reset are sorted on each take; add a rewrite walk
# to `declare` when #99 measures a projection's records in the millions.
_CANDIDATES = """
SELECT r.* FROM handoff_record r JOIN handoff_projection p USING (projection)
WHERE r.projection = %(projection)s
  AND (r.window_end IS NULL OR r.window_end <= %(now)s)
  AND (r.generation <> p.generation
       OR (r.owed_since IS NOT NULL AND r.next_offer_at <= %(now)s
           AND (r.offer_state IS NULL OR r.offer_due <= %(now)s)))
ORDER BY CASE WHEN r.target_canonical_revision_id IS NULL THEN 0
              WHEN r.generation = p.generation AND r.kind = 'update' THEN 1
              WHEN r.generation <> p.generation AND r.owed_since IS NOT NULL
                   AND r.kind = 'update' THEN 1
              ELSE 2 END,
         CASE WHEN r.generation = p.generation THEN r.owed_since
              ELSE coalesce(r.owed_since, p.reset_at) END,
         r.document_uid, r.resource_id
LIMIT %(limit)s FOR UPDATE OF r SKIP LOCKED
"""


async def _candidates(
    conn: AsyncConnection, projection: str, limit: int, now: datetime
) -> list[Record]:
    cursor = conn.cursor(row_factory=dict_row)
    params = {"projection": projection, "limit": limit, "now": now}
    return await (await cursor.execute(_CANDIDATES, params)).fetchall()


async def take(conn: AsyncConnection, pipeline: Pipeline, limit: int, now: datetime) -> list[Offer]:
    """`take` (§7.4 Offers): at most `limit` owed records, each now offered to this caller only;
    a record two callers pull at once goes to one of them (E3)."""
    projection = pipeline.track
    cursor = await conn.execute("SELECT token_key FROM handoff_platform")
    [(key,)] = await cursor.fetchall()
    offers: list[Offer] = []
    async with conn.transaction():
        rows = await _candidates(conn, projection, limit, now)
        current = await _projection(conn, projection, now)
        offered = []
        for r in rows:
            _rewrite(r, current, now)
            _expire(r, now)
            _derive(r, now)
            removal = r["target_canonical_revision_id"] is None
            if r["owed_since"] is not None and not r["offer_state"] and r["next_offer_at"] <= now:
                r["offers_made"] += 1
                r.update(offer_no=r["offers_made"], offer_state="offered", offered_at=now)
                r.update(offer_due=now + _wait(pipeline, removal), stage=None, progress=None)
                r["next_offer_at"] = r["offer_due"] + _interval(r["failures"] + 1, removal)
                offered.append(r)
            await _save(conn, r)
        revisions = await _source_revisions(
            conn, [r["target_canonical_revision_id"] for r in offered]
        )
        for r in offered:
            crv = r["target_canonical_revision_id"]
            offers.append(
                Offer(
                    token=_sign(bytes(key), projection, r),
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
    for o in offers:
        offers_made.labels(projection, o.kind).inc()
    _log(
        projection,
        "take",
        [
            (o.document_uid, o.resource_id, r["seq"], o.action, o.kind, "offered", None)
            for o, r in zip(offers, offered, strict=True)
        ],
    )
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
    async with conn.transaction():
        current, records, before = await _lock(conn, projection, tokens, now)
        for item, t in zip(items, tokens, strict=True):
            r = records.get(t.record_id)
            if (
                r is not None
                and t.generation == current["generation"]
                and r["offer_no"] == t.offer
                and r["offer_state"] == "offered"
            ):
                removal = t.action == "remove"
                r["offer_due"] = now + _wait(pipeline, removal)
                r["next_offer_at"] = r["offer_due"] + _interval(r["failures"] + 1, removal)
                progress = item.progress.model_dump() if item.progress else None
                r.update(stage=item.stage, progress=progress, stalled_at=None)
                results.append(Result(result="taken"))
            else:
                results.append(Result(result="ignored"))
            logged.append(_item(r, t, results[-1].result, None))
        await _commit(conn, records, before, now)
    _log(projection, "working", logged)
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
    assert pipeline.write_window_s, "a projection's registration carries its handoff values"
    parsed = await _tokens(conn, projection, tokens)
    answers: list[Answer] = []
    logged = []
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
        current, records, before = await _lock(conn, projection, parsed, now)
        for t in parsed:
            r = records.get(t.record_id)
            answer = _answer(r, t, current, documents, now)
            if answer == "write" and r is not None and not _mine(r, t, now):
                window = timedelta(seconds=pipeline.write_window_s)
                r.update(
                    confirmed_generation=t.generation, confirmed_seq=t.seq,
                    confirmed_action=t.action, confirmed_offer=t.offer, window_end=now + window,
                    offer_no=t.offer, offer_state="writing", offer_due=now + window,
                    possibly_held=True,
                )  # fmt: skip
                removal = t.action == "remove"
                r["next_offer_at"] = r["offer_due"] + _interval(r["failures"] + 1, removal)
            if answer == "write" and r is not None:
                left = int((r["window_end"] - now).total_seconds())
                answers.append(Answer(answer="write", write_within_s=left))
            else:
                answers.append(Answer(answer=answer))
            logged.append(_item(r, t, answer, None))
        await _commit(conn, records, before, now)
    for a in answers:
        answers_given.labels(projection, a.answer).inc()
    _log(projection, "confirm", logged)
    return answers


def _mine(r: Record, t: _Token, now: datetime) -> bool:
    """The record's write window is open and was opened for this token."""
    let_through = (r["confirmed_offer"], r["confirmed_generation"], r["confirmed_seq"])
    return _window_open(r, now) and let_through == (t.offer, t.generation, t.seq)


def _answer(
    r: Record | None, t: _Token, current: Record, documents: dict[str, Record], now: datetime
) -> Literal["write", "discard", "done"]:
    if r is None or t.generation != current["generation"] or t.seq != r["seq"]:
        return "discard"
    if (r["acknowledged_generation"], r["acknowledged_seq"]) == (current["generation"], t.seq):
        return "done"
    target = _target(documents[r["document_uid"]], r["projection"], r["resource_id"])
    if target != (t.canonical_revision_id if t.action == "write" else None):
        return "discard"  # deleted, superseded, rebound or out of the Knowledge Profile
    if _window_open(r, now) and not _mine(r, t, now):
        return "discard"  # another worker's write is in its window
    return "write"


async def report(
    conn: AsyncConnection, pipeline: Pipeline, items: list[ReportItem], now: datetime
) -> list[Result]:
    """`report` (§7.4 Reports), per item in order. `done` acknowledges the write its token's
    confirmation let through, and `skipped` a target the owner does not write: `taken` when the
    token's generation is current and its `seq` above the one acknowledged, else `ignored`; a
    `done` whose write was not the last let through is refused `UNCONFIRMED`, a skipped removal
    `REMOVAL_NOT_SKIPPABLE`. `failed` is taken from the current offer's token only and puts
    the next offer off by the retry interval. A refused or ignored item changes nothing."""
    projection = pipeline.track
    tokens = await _tokens(conn, projection, [i.token for i in items])
    results: list[Result] = []
    logged = []
    async with conn.transaction():
        current, records, before = await _lock(conn, projection, tokens, now)
        for item, t in zip(items, tokens, strict=True):
            r = records.get(t.record_id)
            result = _report(r, t, item, current, now)
            results.append(result)
            reason = result.reason or (item.error.reason if item.error else None)
            logged.append(_item(r, t, result.result, reason))
        await _commit(conn, records, before, now)
    for item, result in zip(items, results, strict=True):
        reports_received.labels(projection, item.outcome, result.result).inc()
    _log(projection, "report", logged)
    return results


def _report(
    r: Record | None, t: _Token, item: ReportItem, current: Record, now: datetime
) -> Result:
    generation = current["generation"]
    if r is None or t.generation != generation:
        return Result(result="ignored")
    error = item.error.model_dump() if item.error else None
    if item.outcome == "failed":
        if r["offer_no"] != t.offer or not r["offer_state"]:
            return Result(result="ignored")  # an earlier holder's
        r["failures"] += 1
        _end_offer(r, "failed")
        r.update(last_error=error, stalled_at=None)
        removal = r["target_canonical_revision_id"] is None
        r["next_offer_at"] = now + _interval(r["failures"], removal)
        return Result(result="taken")
    if item.outcome == "skipped" and t.action == "remove":
        return Result(result="refused", reason="REMOVAL_NOT_SKIPPABLE")
    if r["acknowledged_generation"] == generation and t.seq <= r["acknowledged_seq"]:
        return Result(result="ignored")  # a resend, or an older seq (#406 ABA, NC2)
    if item.outcome == "done":
        if (r["confirmed_generation"], r["confirmed_seq"]) != (t.generation, t.seq):
            return Result(result="refused", reason="UNCONFIRMED")
        r["served_canonical_revision_id"] = t.canonical_revision_id
        if t.action == "remove" and r["confirmed_action"] == "remove":
            r["possibly_held"] = False
        if _mine(r, t, now):  # the write landed: its window is over
            r["window_end"] = now
    else:
        r["last_error"] = error
    r.update(
        acknowledged_generation=generation, acknowledged_seq=t.seq,
        acknowledged_outcome=item.outcome, acknowledged_action=t.action,
        acknowledged_canonical_revision_id=t.canonical_revision_id, reset_unacked=False,
        stalled_at=None,
    )  # fmt: skip
    if t.seq == r["seq"]:  # settled: no offer stays open on it
        r["failures"] = 0
        _end_offer(r, item.outcome)
    return Result(result="taken")


def _item(
    r: Record | None, t: _Token, outcome: str, reason: str | None
) -> tuple[str | None, str | None, int, str, str | None, str, str | None]:
    if r is None:
        return (None, None, t.seq, t.action, None, outcome, reason)
    return (r["document_uid"], r["resource_id"], t.seq, t.action, r["kind"], outcome, reason)


def _log(
    projection: str,
    operation: str,
    items: list[tuple[str | None, str | None, int, str, str | None, str, str | None]],
) -> None:
    """One line per call: its counts, and per item its ids, `seq`, action, kind and answer or
    result; never a token or an error's message."""
    fields = ("document_uid", "resource_id", "seq", "action", "kind", "result", "reason")
    listed = [{k: v for k, v in zip(fields, i, strict=True) if v is not None} for i in items]
    counts = Counts(i[5] for i in items)
    log.info(
        "handoff %s",
        operation,
        extra={"correlation": {"projection": projection, "operation": operation,
                               "items_count": len(items), "counts": dict(counts),
                               "items": listed}},
    )  # fmt: skip
