"""The handoff declarations (admission spec §7.4 Declarations, #412): a projection team's Reset and
Redo, its summary, and one run of the CronJob `kp-admission declare`, which applies the
platform's `KP_HANDOFF_DECLARATIONS` (`restore`, `retire`), walks the Knowledge Profile changes
and the declared Redos one Document per transaction (kp_admission.handoff raises the records),
and writes the handoff gauges.

Each declaration is applied only when its integer is above the one applied last (ADR-0016): the
same integer again applies nothing, a lower one is refused. A Reset and a restore change only
projection rows: a record of an earlier generation counts as reset and is rewritten when a call
next locks it (kp_admission.handoff). The gauges read such a record as reset too.

A retired projection is never live again: it gets no records, no walks and no gauges but
`kp_handoff_declaration_applied`; its row stays, holding the numbers applied. A Knowledge Profile
that names it fails each run (exit 1) until the profile drops it. Its calls find no records:
`take` offers nothing, "still working" and reports are `ignored`, confirmations `discard`.

Lock order, added to kp_admission.handoff's (Documents, then records): the platform row, then
projection rows (by name), then walk rows, then Source rows, then Documents, then records. A
projection row is locked by a Reset, a Redo, the restore, a retirement and the redo walk; no
holder of a Document or record lock waits on one, since the calls and raises read it unlocked.

Gauges, by `projection`, measured by each run before its walks, written with the run's timestamp
once the walks have run (so the timestamp marks a finished run), and exported by the api
(kp_admission.gauges): `kp_handoff_owed` (by `projection` and `kind`: removal, update, redo,
bulk), `kp_handoff_oldest_owed_seconds`, `kp_handoff_seconds_since_pull`,
`kp_handoff_records_failing` (five failures or more in a row, an offer silent past its due time
counted, a stopped record left out), `kp_handoff_records_stopped` (#479),
`kp_handoff_offers_over_24h`, `kp_handoff_offers_kept` (the records whose kept offer has not
ended, #520), `kp_handoff_raising`, `kp_handoff_reset_pending`,
`kp_handoff_redo_pending`, and `kp_handoff_declaration_applied` (by `projection` and `kind`:
reset, redo, restore, retire)."""

import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Annotated, Any, Literal

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from pydantic import BaseModel, Field, StrictInt

from kp_admission import gauges, handoff
from kp_admission.errors import Refused
from kp_admission.registration import Pipeline

log = logging.getLogger(__name__)

WALK_BUDGET_S = 50.0  # each run walks this long, then stops for the next run to resume
STALE = "DECLARATION_STALE"  # a number below the one applied: nothing is applied

# A Reset or restore keeps when it ended the generation it replaces (handoff._rewrite).
ENDED = (
    "ended_generations = ended_generations || jsonb_build_object(generation::text, %s::timestamptz)"
)


class Declarations(BaseModel, frozen=True, extra="forbid"):
    """`KP_HANDOFF_DECLARATIONS`: the restore integer of the platform's database, and the
    retirement integer of each projection."""

    restore: StrictInt = Field(default=0, ge=0)
    retire: dict[str, Annotated[StrictInt, Field(ge=1)]] = {}


class Applied(BaseModel):
    """A team route's answer."""

    applied: bool
    records: int  # 0 when not applied


@dataclass(frozen=True)
class Declared:
    """What a call or a run did with one declaration, as its log line and `declare`'s output
    show it: applied with the records it affects, not applied (the number applied already), or
    refused with a reason code."""

    kind: Literal["reset", "redo", "restore", "retire"]
    number: int
    applied: bool
    records: int = 0
    projection: str | None = None  # none for the restore, which is the platform's
    reason: str | None = None

    def fields(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


class Owed(BaseModel):
    removal: int = 0
    update: int = 0
    redo: int = 0
    bulk: int = 0


class Numbers(BaseModel):
    reset: int
    redo: int


class Registration(BaseModel):
    wait_s: int | None
    removal_wait_s: int | None
    write_window_s: int | None
    max_failed_reports: int


class Summary(BaseModel):
    owed: Owed
    raising: int
    reset_pending: int
    redo_pending: int
    redo_count: int
    stopped: int
    declarations: Numbers
    registration: Registration


@dataclass
class Ran:
    """One run of `declare`: each declaration it applied or refused, and `ok` false when it
    refused one or a Knowledge Profile names a retired projection (the CronJob exits 1)."""

    ok: bool = True
    declared: list[Declared] = field(default_factory=list)

    def note(self, declared: Declared, **logged: Any) -> None:
        _log(declared, **logged)
        self.declared.append(declared)
        self.ok = self.ok and declared.reason is None


# ---- the team's declarations ---------------------------------------------------------------


async def reset(conn: AsyncConnection, projection: str, number: int, now: datetime) -> Applied:
    """`declare_reset`: a new random generation for the projection, in one transaction; every
    record of an earlier generation counts as reset. `records` is the projection's records."""
    return await _declare(conn, projection, "reset", number, now)


async def redo(conn: AsyncConnection, projection: str, number: int, now: datetime) -> Applied:
    """`declare_redo`: recorded at once; `declare` raises the records whose target is a revision
    (their count is `records`)."""
    return await _declare(conn, projection, "redo", number, now)


async def _declare(
    conn: AsyncConnection, projection: str, kind: Literal["reset", "redo"], number: int,
    now: datetime,
) -> Applied:  # fmt: skip
    async with conn.transaction():
        await handoff.projection_row(conn, projection, now)
        cursor = await conn.execute(
            f"SELECT {kind}_number FROM handoff_projection WHERE projection = %s FOR UPDATE",
            (projection,),
        )
        [(last,)] = await cursor.fetchall()
        if number < last:
            _log(Declared(kind, number, False, projection=projection, reason=STALE))
            raise Refused(
                409, "FAILED_PRECONDITION", STALE, f"number: below {last}, the {kind} applied last"
            )
        answer = Applied(applied=number > last, records=0)
        if answer.applied:
            if kind == "reset":
                await conn.execute(
                    "UPDATE handoff_projection SET generation = gen_random_uuid(), reset_at = %s,"
                    f" {ENDED}, reset_number = %s WHERE projection = %s",
                    (now, now, number, projection),
                )
            else:
                await conn.execute(
                    "UPDATE handoff_projection SET redo_number = %s, redo_after = ''"
                    " WHERE projection = %s",
                    (number, projection),
                )
            only = "" if kind == "reset" else " AND target_canonical_revision_id IS NOT NULL"
            cursor = await conn.execute(
                f"SELECT count(*) FROM handoff_record WHERE projection = %s{only}", (projection,)
            )
            [(answer.records,)] = await cursor.fetchall()
    _log(Declared(kind, number, answer.applied, answer.records, projection))
    return answer


def _log(declared: Declared, **logged: Any) -> None:
    """A declaration's line: its kind, number, `applied`, `records`, a refusal's reason, and the
    `logged` fields, which `declare`'s output does not show."""
    fields = {"operation": f"declare_{declared.kind}", **declared.fields(), **logged}
    log.log(
        logging.WARNING if declared.reason else logging.INFO,
        "handoff declaration %s",
        declared.kind,
        extra={"correlation": fields},
    )


# ---- what a projection reads -----------------------------------------------------------------

# The projection's records as the calls read them: one of an earlier generation (`stale`) counts
# as reset, possibly held and owed, with the kind and owed-since its rewrite will give it. The
# same rule as kp_admission.handoff._rewrite and handoff.holders: a change to one is a change to
# all three. A stopped record (handoff.stopped, the same rule, with a stopping delivery's silent
# end not stored yet, #507) counts in no owed count and not for the oldest owed, as take offers
# it no more; it is owed still for the pending counts.
_COLUMNS = ", ".join(f"r.{c}" for c in handoff.RECORD_COLUMNS)
_STOPPED = f"""r.generation = p.generation AND (({handoff.STOP_DUE.format(r="r.")})
               OR (r.stopped_at IS NOT NULL
                   AND (r.failed_generation, r.failed_seq) = (r.generation, r.seq)
                   AND (r.acknowledged_generation, r.acknowledged_seq)
                       IS DISTINCT FROM (r.generation, r.seq)))"""
_RECORDS = f"""
WITH r AS (
    SELECT {_COLUMNS}, r.generation <> p.generation AS stale, {_STOPPED} AS stopped,
           CASE WHEN r.generation = p.generation THEN r.kind
                WHEN r.target_canonical_revision_id IS NULL THEN 'removal'
                WHEN r.owed_since IS NOT NULL AND r.kind IN ('update', 'redo') THEN r.kind
                ELSE 'bulk' END AS owed_kind,
           CASE WHEN {_STOPPED} THEN NULL
                WHEN r.generation = p.generation THEN r.owed_since
                ELSE coalesce(r.owed_since, p.reset_at) END AS since
    FROM handoff_record r JOIN handoff_projection p USING (projection)
    WHERE r.projection = %(projection)s
)
SELECT
    count(*) FILTER (WHERE since IS NOT NULL AND owed_kind = 'removal') AS removal,
    count(*) FILTER (WHERE since IS NOT NULL AND owed_kind = 'update') AS update,
    count(*) FILTER (WHERE since IS NOT NULL AND owed_kind = 'redo') AS redo,
    count(*) FILTER (WHERE since IS NOT NULL AND owed_kind = 'bulk') AS bulk,
    coalesce(extract(epoch FROM %(now)s - min(since)), 0) AS oldest_owed_seconds,
    count(*) FILTER (WHERE NOT stale AND NOT stopped AND failures
        + (offer_state IS NOT NULL AND offer_due <= %(now)s)::int >= 5) AS records_failing,
    count(*) FILTER (WHERE NOT stale AND offer_state IS NOT NULL AND offer_due > %(now)s
        AND offered_at < %(now)s - interval '24 hours') AS offers_over_24h,
    count(*) FILTER (WHERE NOT stale AND offer_state IS NOT NULL AND offer_due > %(now)s
        AND kept_offer = offer_no) AS offers_kept,  -- handoff._kept, not ended
    count(*) FILTER (WHERE stale OR reset_unacked) AS reset_pending,
    -- an earlier image neither sets nor clears redo_seq: a mark counts only while a revision
    count(*) FILTER (WHERE redo_seq IS NOT NULL
                     AND target_canonical_revision_id IS NOT NULL) AS redo_pending,
    count(*) FILTER (WHERE target_canonical_revision_id IS NOT NULL) AS redo_count,
    count(*) FILTER (WHERE stopped) AS stopped
FROM r
"""

# The Documents a recorded Knowledge Profile change or Redo has not reached yet: a Source's live
# Documents past its walk, all of them while the walk is behind the Source's profile_seq or
# missing for a projection the profile names, and the records a Redo walk still has to raise.
_RAISING = """
SELECT count(*) FROM (
    SELECT d.document_uid
    FROM document d
    JOIN source s ON (s.tenant_id, s.source_id) = (d.tenant_id, d.source_id)
    LEFT JOIN handoff_profile_walk w
        ON (w.projection, w.tenant_id, w.source_id) = (%(projection)s, s.tenant_id, s.source_id)
    WHERE d.deleted_at IS NULL
      AND CASE WHEN w.projection IS NULL THEN %(projection)s = ANY(s.projections)
               WHEN w.applying <> s.profile_seq THEN true
               ELSE NOT w.finished AND d.document_uid > w.after_document_uid END
    UNION
    SELECT r.document_uid
    FROM handoff_record r JOIN handoff_projection p USING (projection)
    WHERE r.projection = %(projection)s AND p.redo_after IS NOT NULL
      AND r.target_canonical_revision_id IS NOT NULL AND r.redo_mark < p.redo_number
) reached_not
WHERE NOT EXISTS (  -- a retired projection's summary counts nothing (§7.4 Declarations)
    SELECT 1 FROM handoff_projection WHERE projection = %(projection)s AND retire_number > 0
)
"""


async def _measure(conn: AsyncConnection, projection: str, now: datetime) -> dict[str, Any]:
    cursor = conn.cursor(row_factory=dict_row)
    params = {"projection": projection, "now": now}
    values = await (await cursor.execute(_RECORDS, params)).fetchone()
    assert values
    [(values["raising"],)] = await (await conn.execute(_RAISING, params)).fetchall()
    return values


async def summary(conn: AsyncConnection, pipeline: Pipeline, now: datetime) -> Summary:
    """`get_summary`: changes nothing."""
    values = await _measure(conn, pipeline.track, now)
    cursor = await conn.execute(
        "SELECT reset_number, redo_number FROM handoff_projection WHERE projection = %s",
        (pipeline.track,),
    )
    reset_number, redo_number = await cursor.fetchone() or (0, 0)
    return Summary(
        owed=Owed(**{k: values[k] for k in ("removal", "update", "redo", "bulk")}),
        raising=values["raising"],
        reset_pending=values["reset_pending"],
        redo_pending=values["redo_pending"],
        redo_count=values["redo_count"],
        stopped=values["stopped"],
        declarations=Numbers(reset=reset_number, redo=redo_number),
        registration=Registration(
            wait_s=pipeline.wait_s,
            removal_wait_s=pipeline.removal_wait_s,
            write_window_s=pipeline.write_window_s,
            max_failed_reports=handoff.max_failed_reports(pipeline),
        ),
    )


async def restore_pending(conn: AsyncConnection, restore: int) -> bool:
    """Whether the declared restore is above the one the database applied: until it is applied,
    /handoff/v1/ answers 503 and `enforce` judges nothing."""
    cursor = await conn.execute("SELECT restore_applied FROM handoff_platform")
    [(applied,)] = await cursor.fetchall()
    return restore > applied


# ---- the CronJob -----------------------------------------------------------------------------


async def run(
    conn: AsyncConnection, declarations: Declarations, now: datetime,
    budget_s: float = WALK_BUDGET_S,
) -> Ran:  # fmt: skip
    """One run of `kp-admission declare` on an autocommit connection: the restore, each
    retirement, the gauges measured, the walks for at most `budget_s` seconds, then the gauges
    written with the job's timestamp. A run that stops anywhere is resumed by the next: every
    step is applied once."""
    ran = Ran()
    await _restore(conn, declarations.restore, now, ran)
    for projection, number in sorted(declarations.retire.items()):
        await _retire(conn, projection, number, ran)
    await _retired_named(conn, ran)
    walks = await _start_walks(conn)
    measured = await _gauges(conn, now)
    deadline = time.monotonic() + budget_s
    for walk in walks:
        while time.monotonic() < deadline and await _profile_step(conn, *walk, now):
            pass
    cursor = await conn.execute(
        "SELECT projection FROM handoff_projection WHERE redo_after IS NOT NULL"
        " AND retire_number = 0 ORDER BY 1"
    )
    for (projection,) in await cursor.fetchall():
        while time.monotonic() < deadline and await _redo_step(conn, projection, now):
            pass
    await gauges.record(conn, "declare", measured)
    return ran


async def _restore(conn: AsyncConnection, number: int, now: datetime, ran: Ran) -> None:
    """A reset of every projection: a new random generation for each, so no token handed out
    before a rewind of the database is current again, whatever integer the database holds."""
    async with conn.transaction():
        cursor = await conn.execute("SELECT restore_applied FROM handoff_platform FOR UPDATE")
        [(last,)] = await cursor.fetchall()
        if number < last:  # the configuration went backwards
            ran.note(Declared("restore", number, False, reason=STALE))
            return
        if number == last:
            return
        await conn.execute("SELECT 1 FROM handoff_projection ORDER BY projection FOR UPDATE")
        await conn.execute(
            f"UPDATE handoff_projection SET generation = gen_random_uuid(), reset_at = %s, {ENDED}",
            (now, now),
        )
        await conn.execute(
            "UPDATE handoff_platform SET restore_applied = %s, restore_applied_at = %s",
            (number, now),
        )
        [(records,)] = await (await conn.execute("SELECT count(*) FROM handoff_record")).fetchall()
    ran.note(Declared("restore", number, True, records))


async def _retire(conn: AsyncConnection, projection: str, number: int, ran: Ran) -> None:
    """The projection's records and walks removed, unless a Knowledge Profile names it (checked
    in the same transaction, which holds the Sources naming it against a profile change that
    would drop it) or the projection is unknown: no row, and no profile names it."""
    logged: dict[str, Any] = {}
    try:
        async with conn.transaction():
            declared = await _retirement(conn, projection, number)
    except _Refused as refused:
        declared, logged = refused.declared, refused.logged
    if declared is not None:
        ran.note(declared, **logged)


async def _retirement(conn: AsyncConnection, projection: str, number: int) -> Declared | None:
    def refused(reason: str, **logged: Any) -> _Refused:
        declared = Declared("retire", number, False, projection=projection, reason=reason)
        return _Refused(declared, **logged)

    cursor = await conn.execute(
        "SELECT retire_number FROM handoff_projection WHERE projection = %s FOR UPDATE",
        (projection,),
    )
    row = await cursor.fetchone()
    last = row[0] if row else 0
    if number == last:
        return None
    if number < last:  # the configuration went backwards
        raise refused(STALE)
    await conn.execute(
        "DELETE FROM handoff_profile_walk WHERE ctid IN (SELECT ctid FROM handoff_profile_walk"
        " WHERE projection = %s ORDER BY tenant_id, source_id FOR UPDATE)",
        (projection,),
    )
    cursor = await conn.execute(
        "SELECT tenant_id, source_id FROM source WHERE %s = ANY(projections)"
        " ORDER BY tenant_id, source_id FOR SHARE",
        (projection,),
    )
    if naming := await cursor.fetchall():  # a profile naming it would keep requests waiting
        # Entry i of the two lists is one Source: set-profile does not check the tenant.
        tenant_ids, source_ids = (list(column) for column in zip(*naming, strict=True))
        raise refused("PROFILE_NAMES_PROJECTION", tenant_ids=tenant_ids, source_ids=source_ids)
    if row is None:
        raise refused("PROJECTION_UNKNOWN")
    # Primary key order, as the calls lock records, so a retirement and a call never deadlock.
    # shortcut: one transaction deletes all of the projection's records, at pilot counts;
    # delete in batches by key when #99 measures one near the transaction timeout.
    await conn.execute(
        "SELECT 1 FROM handoff_record WHERE projection = %s"
        " ORDER BY document_uid, resource_id FOR UPDATE",
        (projection,),
    )
    cursor = await conn.execute("DELETE FROM handoff_record WHERE projection = %s", (projection,))
    records = cursor.rowcount
    await conn.execute(
        "UPDATE handoff_projection SET retire_number = %s WHERE projection = %s",
        (number, projection),
    )
    return Declared("retire", number, True, records, projection)


class _Refused(Exception):
    """Rolls a refused retirement's transaction back."""

    def __init__(self, declared: Declared, **logged: Any) -> None:
        self.declared, self.logged = declared, logged


async def _retired_named(conn: AsyncConnection, ran: Ran) -> None:
    """Fails the run while a Knowledge Profile names a retired projection: nothing is created
    for it, and requests would wait on it."""
    cursor = await conn.execute(
        "SELECT p.projection, array_agg(s.source_id ORDER BY s.source_id) FROM handoff_projection p"
        " JOIN source s ON p.projection = ANY(s.projections) WHERE p.retire_number > 0"
        " GROUP BY 1 ORDER BY 1"
    )
    for projection, source_ids in await cursor.fetchall():
        log.warning(
            "handoff: a Knowledge Profile names a retired projection",
            extra={"correlation": {"operation": "declare", "reason": "PROJECTION_RETIRED",
                                   "projection": projection, "source_ids": source_ids}},
        )  # fmt: skip
        ran.ok = False


async def _start_walks(conn: AsyncConnection) -> list[tuple[str, str, str]]:
    """Starts a walk for each Source and each projection its Knowledge Profile names or that has
    a projection row, at a Source whose profile_seq the walk does not apply yet; a walk under
    way for an earlier profile_seq starts over. None for a retired projection. The unfinished
    walks, by key."""
    # shortcut: every known projection is walked at every profile change of every Source, as
    # records carry no Source; add the Source to the record when a run's walks stop finishing
    # within its budget (kp_handoff_raising staying above 0 across runs).
    await conn.execute(
        "INSERT INTO handoff_profile_walk (projection, tenant_id, source_id, applying)"
        " SELECT p.projection, s.tenant_id, s.source_id, s.profile_seq FROM source s,"
        " (SELECT projection FROM handoff_projection UNION SELECT unnest(projections) FROM source"
        "  EXCEPT SELECT projection FROM handoff_projection WHERE retire_number > 0) p"
        " ON CONFLICT (projection, tenant_id, source_id) DO UPDATE"
        " SET applying = excluded.applying, after_document_uid = '', finished = false"
        " WHERE handoff_profile_walk.applying <> excluded.applying"
    )
    cursor = await conn.execute(
        "SELECT projection, tenant_id, source_id FROM handoff_profile_walk WHERE NOT finished"
        " ORDER BY projection, tenant_id, source_id"
    )
    return [tuple(row) for row in await cursor.fetchall()]


async def _profile_step(
    conn: AsyncConnection, projection: str, tenant_id: str, source_id: str, now: datetime
) -> bool:
    """One Document of a Knowledge Profile walk, in its own transaction: its records of the
    projection raised or created (`bulk` for a write). False when the walk has finished."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT after_document_uid, finished FROM handoff_profile_walk"
            " WHERE (projection, tenant_id, source_id) = (%s, %s, %s) FOR UPDATE",
            (projection, tenant_id, source_id),
        )
        row = await cursor.fetchone()
        if row is None or row[1]:  # retired meanwhile, or finished by another run
            return False
        cursor = await conn.execute(
            "SELECT min(document_uid) FROM document WHERE tenant_id = %s AND source_id = %s"
            " AND deleted_at IS NULL AND document_uid > %s",
            (tenant_id, source_id, row[0]),
        )
        [(uid,)] = await cursor.fetchall()
        if uid is not None:
            await conn.execute("SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,))
            await handoff.raise_document(conn, uid, now, "bulk", projections=[projection])
        await conn.execute(
            "UPDATE handoff_profile_walk SET after_document_uid = coalesce(%s, after_document_uid),"
            " finished = %s WHERE (projection, tenant_id, source_id) = (%s, %s, %s)",
            (uid, uid is None, projection, tenant_id, source_id),
        )
    return uid is not None


async def _redo_step(conn: AsyncConnection, projection: str, now: datetime) -> bool:
    """One Document of the projection's Redo walk, in its own transaction. False when the walk
    has finished; its position is written last."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT redo_number, redo_after FROM handoff_projection WHERE projection = %s"
            " FOR UPDATE",
            (projection,),
        )
        number, after = await cursor.fetchone() or (0, None)
        if after is None:
            return False
        cursor = await conn.execute(
            "SELECT min(document_uid) FROM handoff_record WHERE projection = %s"
            " AND document_uid > %s AND target_canonical_revision_id IS NOT NULL"
            " AND redo_mark < %s",
            (projection, after, number),
        )
        [(uid,)] = await cursor.fetchall()
        if uid is not None:
            await conn.execute("SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,))
            await handoff.redo_document(conn, uid, projection, now)
        await conn.execute(
            "UPDATE handoff_projection SET redo_after = %s WHERE projection = %s",
            (uid, projection),
        )
    return uid is not None


async def _gauges(conn: AsyncConnection, now: datetime) -> dict[str, dict[Any, float]]:
    """Each projection's gauges: those with a row or that a profile names; a retired one has only
    `kp_handoff_declaration_applied`. The take clock is the one handoff.holders reads for
    `silent`."""
    cursor = await conn.execute(
        "SELECT n.projection, p.reset_number, p.redo_number, p.retire_number,"
        " extract(epoch FROM %s - coalesce(p.last_take_at, p.created_at))"
        " FROM (SELECT projection FROM handoff_projection UNION SELECT unnest(projections)"
        "  FROM source) n LEFT JOIN handoff_projection p USING (projection) ORDER BY 1",
        (now,),
    )
    [(restored,)] = await (
        await conn.execute("SELECT restore_applied FROM handoff_platform")
    ).fetchall()
    values: dict[str, dict[Any, float]] = {name: {} for name in gauges.HANDOFF}
    for projection, reset_number, redo_number, retire_number, since in await cursor.fetchall():
        applied = {"reset": reset_number, "redo": redo_number, "retire": retire_number,
                   "restore": restored}  # fmt: skip
        for kind, number in applied.items():
            values["kp_handoff_declaration_applied"][(projection, kind)] = float(number or 0)
        if retire_number:
            continue
        measured = await _measure(conn, projection, now)
        for kind in ("removal", "update", "redo", "bulk"):
            values["kp_handoff_owed"][(projection, kind)] = measured[kind]
        for name in ("oldest_owed_seconds", "records_failing", "offers_over_24h", "offers_kept",
                     "raising", "reset_pending", "redo_pending"):  # fmt: skip
            values[f"kp_handoff_{name}"][projection] = float(measured[name])
        values["kp_handoff_records_stopped"][projection] = float(measured["stopped"])
        if since is not None:  # none for a projection a profile names and nothing raised yet
            values["kp_handoff_seconds_since_pull"][projection] = float(since)
    return values
