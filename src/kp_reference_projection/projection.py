"""The reader, the work table, the Builds, `reconcile_doc` and the repairs of the reference
projection (#127, #280, #281).

- **One reader, one cursor, for every Build** (DR A7). The reader reads the Change Feed and turns
  each event into a row of the work table for each Build not retired, one per (Build,
  `document_uid`), in the transaction that saves its cursor; it reports the cursor only after
  that commit, so an event is durable before its position is (DR A3). It reports the cursor on
  every read, with or without events, which the platform's lag gauge reads. A
  `source_profile_changed` event becomes a source-level reconciliation per Build.
- **Workers** take rows by priority, `narrowing` first, and run `reconcile_doc` for the (Build,
  uid). A row is one (Build, uid), so runs of a uid in a Build are serialised and its backlog
  runs once; an event that comes during a run bumps `requested`, and the run then leaves the row
  for one more run (DR A9). Coalescing keeps a row's highest priority, so a deletion is never
  demoted behind an update. A merged run never spans a deletion (DR A3): a run reads the state
  after the newest event it merged, so it sees the deletion, and a resubmitted Document gets a
  new `document_uid`.
- **A source-level reconciliation** (`ReconcileSource`, DR A9) reads the Source's Knowledge
  Profile again on each pass, then queues the Source's Documents at `background` priority a page
  at a time, each page once the one before it has run. Requests for the same (Build, Source)
  merge; one that comes during a pass makes one more pass. A pass that ends while the profile
  lists this projection is that Build's backfill of the Source (spec §7.4), reported once the
  Build serves.
- **`reconcile_doc`** converges on the Document's current state, whatever order its events came
  in: it removes what the state or the Source's profile no longer allows (DR B1, D1), registers
  before it writes, confirms after, and reports what its store holds when it drops a write (DR
  §5.2, spec §7.4).
- **A composite Build** (#282, opt-in when the Build is created) keeps one product per Resource:
  the entries of its Documents, one per Document, so every fact, heartbeat row and repair view
  row is a Document's. A worker's run of a uid only routes it (`_route`): a product it left is
  rewritten at once, and it waits for its Resource's mini-batch, durably and with a `pending`
  attempt, while the cursor goes on. A mini-batch starts once N Documents of the Resource wait
  or the oldest waited T; a rewrite the product needs anyway, a removal or a retry, takes every
  Document then waiting with it, so the product is generated once. `reconcile_product` runs one
  product at a time (DR A9): it reads every member's state again, removes those gone, registers
  every other one in one call (DR §5.2, B5 R-b), writes them in one transaction and confirms
  each. A Document whose content is refused is tried again on its own with backoff, then
  reported `failed` until its next event; meanwhile the product keeps what the store held.
- **The Builds** (DR §4, D2). `build_id` is the Build that should serve (KP_PROJECTION_BUILD_ID,
  ruling A2 on #280). One not seen before is created at start as a candidate: it follows the
  feed from the reader's position and reconciles every Source from there. Once it has read every
  Source and has nothing left to run, and a read finds no more events, it switches, naming the
  Build it replaces; the platform runs the gates again and a refused switch is tried after the
  next read. The replaced Build is `retained` and keeps following the feed; naming it again is a
  rollback. A retained Build past `retention_s` and a candidate no longer named have their data
  cleared and are reported `retired`. Not in production, so a switch waits for no approval
  (ruling A3): the refs given are recorded and sent.
- **Repairs** (spec §7.4 Repair views, DR §5.4). A heartbeat that answers a repair request, a
  fact unsent 24 hours, and each new switch send the Build's whole state as a view: captured
  with no report window open, so with no version in flight, then sent page by page. One view
  per Build is in transfer; a discarded one is captured again at the next heartbeat.
- **Recovery** (spec §7.4 Lost writes). A `writes_lost` request, or a heartbeat's 404 for a
  Build it reported, starts the spec's order, recorded in the reader's row so it survives a
  restart: Builds reported again, views, switches resent, then retirements and backfills.
- **Its own database lost or restored** (spec §7.4, #293). The start reads the platform's Builds
  back first. The Build asked to serve, if the platform holds what the database lost of it, is
  never reported again (its facts would be taken as older, DR C2): the process ends, and a new
  Build rebuilds. That Build numbers above the platform's; each Build the database does not hold
  is reported retired at the start, the serving one too, as no query finds its data any more.
- **The cursor** (DR A4, #57 design §7.2). An expired cursor bootstraps again: from the feed's
  head, each Source and each Document the store holds (R-a). A reset from the deployment's
  settings rewinds it once. A cursor report refused as ahead of the feed stops the reader until
  a reset: the platform's database went back to before that position.
"""

import asyncio
import hashlib
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any, Literal, NamedTuple

from prometheus_client import Counter, Gauge, Histogram
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from kp_sdk import PlatformError
from kp_sdk.projection import ProjectionClient

log = logging.getLogger(__name__)

PRIORITY = {"narrowing": 0, "normal": 1, "background": 2}
STAGES = ["write"]  # what KP_PIPELINES registers for this projection (spec §7.3)
METHOD_VERSION = "reference-projection@1"
LIVE = ["building", "serving", "retained"]  # the Builds that follow the feed and take work
RETENTION_S = 7 * 24 * 3600  # DR D2's default
REPORT_LIFETIME_S = 24 * 3600  # a report is resent this long from issued_at, then a view (§7.4)
VIEW_PAGE = 1000  # entries per repair view page, the most a page takes (spec §7.4)
REGISTRATION_FACTS = 1000  # the most facts one registration takes (spec §7.4)
MINI_BATCH_SIZE = 10  # N: a composite product is built once this many of its Documents wait
MINI_BATCH_WAIT_S = 300.0  # T: or once the oldest waited this long; below start_deadline_s (§7.2)
TRIES = 5  # runs that fail one Document before it is given up until its next event
VIEW_FIELDS = (
    "document_uid",
    "resource_id",
    "state",
    "source_revision_id",
    "canonical_revision_id",
    "fact_version",
)

write_seconds = Histogram(
    "kp_projection_write_seconds",
    "time from a registration to the confirmation of its store write",
    buckets=(0.1, 0.5, 1, 5, 15, 60, 300, 900, 1800),
)
removal_seconds = Histogram(
    "kp_projection_removal_seconds",
    "time from a narrowing event to the removed fact the platform took",
    buckets=(1, 5, 15, 60, 120, 300, 600, 1200, 3600),
)
failures = Counter(
    "kp_projection_failures_total",
    "calls or runs that failed, by step and reason (a platform reason code or an error type)",
    ["step", "reason"],
)
given_up = Counter(
    "kp_projection_given_up_total",
    "Documents a composite product stopped trying until their next event, by reason",
    ["reason"],
)
backlog = Gauge("kp_projection_backlog", "Documents waiting in the work table", ["priority"])
source_passes = Gauge(
    "kp_projection_source_passes", "source-level reconciliations not finished, every Build"
)
view_seconds = Histogram(
    "kp_projection_repair_view_seconds",
    "time from a repair view's capture to its last page installed",
    buckets=(0.1, 0.5, 1, 5, 15, 60, 300, 900, 3600),
)
halted = Gauge(
    "kp_projection_reader_halted",
    "1 while the reader stopped on a cursor report refused as invalid (400), until a reset",
)
caught_up = Gauge(
    "kp_projection_reader_caught_up",
    "1 once the reader, since the process started, read the feed to its head with no work"
    " waiting but a candidate's: a restored store holds nothing the feed removed after its"
    " restore point",
)
repair_age = Gauge(
    "kp_projection_repair_request_age_seconds",
    "age of the oldest repair request standing at the last heartbeat, 0 for none",
)
# The platform's lag gauge cannot see a mini-batch's wait: the cursor moved on when it queued.
mini_batch_waiting = Gauge(
    "kp_projection_mini_batch_waiting",
    "Documents of composite Builds waiting for their mini-batch",
)
mini_batch_wait = Gauge(
    "kp_projection_mini_batch_wait_seconds",
    "how long the Document waiting longest for its mini-batch has waited, 0 for none",
)

# The claim locks the Build's row in share mode, so `_retire` sees every run its state allowed.
CLAIM = (
    "UPDATE work SET claimed = true WHERE (build_id, document_uid) = ("
    " SELECT w.build_id, w.document_uid FROM work w JOIN build b USING (build_id)"
    " WHERE b.state = ANY(%s) AND NOT w.claimed AND w.not_before <= now() AND w.priority <= %s"
    " ORDER BY w.priority, w.queued_at LIMIT 1 FOR UPDATE OF w SKIP LOCKED FOR SHARE OF b)"
    " RETURNING build_id, document_uid, source_id, requested, at_least, narrowed_at,"
    " (SELECT composite FROM build WHERE build.build_id = work.build_id)"
)
CLAIM_SOURCE = (
    "UPDATE source_work SET claimed = true WHERE (build_id, source_id) = ("
    " SELECT s.build_id, s.source_id FROM source_work s JOIN build b USING (build_id)"
    " WHERE b.state = ANY(%s) AND NOT s.claimed AND s.not_before <= now()"
    # A page is queued once the one before it has run, so the work table stays small.
    " AND NOT EXISTS (SELECT 1 FROM work w WHERE (w.build_id, w.source_id)"
    " = (s.build_id, s.source_id))"
    # A pass ends, and counts as the Source's backfill, once its Documents no longer wait.
    # shortcut: any wait of the Source holds the pass, so arrivals that never pause for T hold
    # it; record when enumeration ended and wait only for older waits if a busy Source shows it.
    " AND NOT (s.enumerated AND EXISTS (SELECT 1 FROM waiting x"
    " WHERE (x.build_id, x.source_id) = (s.build_id, s.source_id)))"
    " ORDER BY s.build_id, s.source_id LIMIT 1 FOR UPDATE OF s SKIP LOCKED FOR SHARE OF b)"
    " RETURNING build_id, source_id, requested, pass_requested, profile_seq, listed, after,"
    " enumerated"
)
QUEUE = (
    "INSERT INTO work (build_id, document_uid, source_id, priority, at_least, narrowed_at)"
    " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (build_id, document_uid) DO UPDATE SET"
    " priority = least(work.priority, excluded.priority),"
    " at_least = coalesce(excluded.at_least, work.at_least), requested = work.requested + 1,"
    " not_before = now(), narrowed_at = coalesce(work.narrowed_at, excluded.narrowed_at)"
)
CLAIM_PRODUCT = (
    "UPDATE product_work SET claimed = true WHERE (build_id, resource_id) = ("
    " SELECT p.build_id, p.resource_id FROM product_work p JOIN build b USING (build_id)"
    " WHERE b.state = ANY(%s) AND NOT p.claimed AND p.not_before <= now() AND p.priority <= %s"
    " ORDER BY p.priority, p.not_before LIMIT 1 FOR UPDATE OF p SKIP LOCKED FOR SHARE OF b)"
    " RETURNING build_id, resource_id, requested, narrowed_at"
)
QUEUE_PRODUCT = (
    "INSERT INTO product_work (build_id, resource_id, priority, narrowed_at)"
    " VALUES (%s, %s, %s, %s) ON CONFLICT (build_id, resource_id) DO UPDATE SET"
    " priority = least(product_work.priority, excluded.priority),"
    " requested = product_work.requested + 1, not_before = now(),"
    " narrowed_at = coalesce(product_work.narrowed_at, excluded.narrowed_at)"
)
# A mini-batch starts once N Documents of a Resource wait or the oldest waited T; a Document a
# run failed is tried again at its own time, and counts toward neither.
PROMOTE = (
    "INSERT INTO product_work (build_id, resource_id, priority)"
    " SELECT build_id, resource_id, %(normal)s FROM waiting GROUP BY build_id, resource_id"
    " HAVING count(*) FILTER (WHERE failures = 0) >= %(size)s"
    " OR min(since) FILTER (WHERE failures = 0) <= now() - make_interval(secs => %(wait)s)"
    " OR bool_or(failures > 0 AND not_before <= now())"
    " ON CONFLICT (build_id, resource_id) DO NOTHING"
)


class Member(NamedTuple):
    """A Document of a composite product, as a run's state read found it."""

    source_id: str
    current: dict[str, Any]
    waited: str | None  # the revision of its wait, if it waited


class Unsettled(Exception):
    """The state kept moving while the run wrote: the run is retried."""


class TooManyDocuments(Exception):
    """A composite product has more Documents than one registration takes: the run is retried
    and fails again until some leave."""


class Retired(Exception):
    """The Build asked to serve was retired: a retired Build never serves again (spec §7.4)."""


class Behind(Exception):
    """The database lost writes the platform took of the Build asked to serve: recreated
    (`BUILD_NOT_HELD`) or restored from a backup (`DATABASE_BEHIND`). Its facts would now be
    taken as older and change nothing (DR C2), so a new Build replaces it (spec §7.4)."""

    def __init__(self, build_id: str, reason: Literal["BUILD_NOT_HELD", "DATABASE_BEHIND"]) -> None:
        super().__init__(build_id, reason)
        self.build_id, self.reason = build_id, reason


class _Reports:
    """Reports that change what a heartbeat counts hold a window; the heartbeat waits until
    none is open and holds new ones back, so no report is in flight while it counts (§7.4)."""

    def __init__(self) -> None:
        self._open, self._counting = 0, False
        self._changed = asyncio.Condition()
        self._counter = asyncio.Lock()  # a heartbeat and a capture count one at a time

    @asynccontextmanager
    async def window(self) -> AsyncIterator[None]:
        async with self._changed:
            await self._changed.wait_for(lambda: not self._counting)
            self._open += 1
        try:
            yield
        finally:
            async with self._changed:
                self._open -= 1
                self._changed.notify_all()

    @asynccontextmanager
    async def quiet(self) -> AsyncIterator[None]:
        async with self._counter:
            async with self._changed:
                self._counting = True
                await self._changed.wait_for(lambda: self._open == 0)
            try:
                yield
            finally:
                async with self._changed:
                    self._counting = False
                    self._changed.notify_all()


class Projection:
    """Projection `sdk.projection` over its store in `pool`'s database, which holds SCHEMA, with
    `build_id` the Build that should serve. One process runs it: `start` takes back every claim
    (the CLI holds a lock)."""

    def __init__(
        self,
        sdk: ProjectionClient,
        pool: AsyncConnectionPool[Any],
        build_id: str,
        *,
        poll_s: float = 1.0,
        retry_s: float = 30.0,
        run_timeout_s: float = 600.0,
        page: int = 100,
        retention_s: float = RETENTION_S,
        approval_ref: str | None = None,
        evidence_ref: str | None = None,
        cursor_reset: tuple[int, str | None] | None = None,
        composite: bool = False,
        mini_batch_size: int = MINI_BATCH_SIZE,
        mini_batch_wait_s: float = MINI_BATCH_WAIT_S,
    ) -> None:
        self.sdk, self.pool, self.build_id = sdk, pool, build_id
        # Whether `build_id`, when it is created, keeps composite products (#282).
        self.composite = composite
        self.mini_batch_size, self.mini_batch_wait_s = mini_batch_size, mini_batch_wait_s
        self.poll_s, self.retry_s, self.run_timeout_s, self.page = (
            poll_s,
            retry_s,
            run_timeout_s,
            page,
        )
        self.retention_s = retention_s
        self.approval_ref, self.evidence_ref = approval_ref, evidence_ref
        self.cursor_reset = cursor_reset
        self.reports = _Reports()
        self._viewing: set[str] = set()  # the Builds with a repair view in transfer

    # The Builds

    async def start(self) -> None:
        """Takes back the claims of a process that ended, fixes the reader's starting position
        at the feed's head when it has none, gives up every candidate other than `build_id`,
        retires every Build the platform lists and the database does not hold, the serving one
        too, and creates `build_id` when it is new. Raises Retired for a `build_id` retired here
        or on the platform, and Behind when the database lost writes of it: both before it
        writes or reports anything."""
        caught_up.set(0)
        listed = await self._read_back()
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE work SET claimed = false WHERE claimed")
            await conn.execute("UPDATE source_work SET claimed = false WHERE claimed")
            await conn.execute("UPDATE product_work SET claimed = false WHERE claimed")
            if not await (await conn.execute("SELECT 1 FROM reader")).fetchone():
                head = (await self.sdk.feed(None))["next_cursor"]
                await conn.execute("INSERT INTO reader (cursor) VALUES (%s)", (head,))
        await self._reset_cursor()
        await self._record_unheld(listed)
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute("SELECT build_id, state, composite FROM build")
            ).fetchall()
            builds = {build_id: state for build_id, state, _ in rows}
            if any(b == self.build_id and c != self.composite for b, _, c in rows):
                log.warning(
                    "composite kept from the build's creation: build_id=%s composite=%s",
                    self.build_id,
                    not self.composite,
                )
            # A recorded switch, sent or not, means the Build was reported `building` before.
            switched = await (
                await conn.execute("SELECT 1 FROM switch WHERE build_id = %s", (self.build_id,))
            ).fetchone()
        state = builds.get(self.build_id)
        recovering = await self._recovering()
        for other, other_state in builds.items():
            if other == self.build_id or recovering:
                continue
            took = listed.get(other, {})
            if other_state == "building" and took.get("state") == "serving":
                # The platform took its switch and the record of it was lost, to a crash or to a
                # restore from before it: that Build serves, and stays.
                await self._took(other, took["switch_seq"])
            elif other_state in ("building", "retiring"):
                # A candidate given up, a retirement cut short, or a Build not held.
                await self._retire(other)
        if state is None:
            await self._create()
        if state in (None, "building") and not switched:
            await self.sdk.report_build(self.build_id, {"state": "building"})

    async def _read_back(self) -> dict[str, dict[str, Any]]:
        """Compares the Builds the platform lists with the database, before anything is reported
        (spec §7.4 "A projection's own database lost or restored"), and returns them. Raises
        Retired when the platform lists `build_id` retired, and Behind when the platform holds of
        `build_id` what the database lost. Otherwise it numbers switches and facts above the
        platform's from now on, and puts the other Builds it holds in the state listed where the
        database is the one behind."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("SELECT build_id, state FROM build")).fetchall()
            local = dict(rows)
            rows = await (await conn.execute("SELECT switch_seq, build_id FROM switch")).fetchall()
            recorded = set(rows)
            # The sequence, not the rows: a repair view's watermark, which the platform stamps
            # on its keys, is a number of the sequence the Builds share, not a row of this one.
            [(facts,)] = await (
                await conn.execute(
                    "SELECT CASE WHEN is_called THEN last_value ELSE 0 END FROM fact_version"
                )
            ).fetchall()
        mine = local.get(self.build_id)
        if mine in ("retiring", "retired"):
            raise Retired(self.build_id)
        listed = await self.sdk.builds()
        named = listed.get(self.build_id)
        if named and named["state"] == "retired":  # by a start on a database that went on
            raise Retired(self.build_id)
        # A switch is recorded here before it is sent, so one the platform holds above every
        # record was lost with a restore. The table tells, not the sequence: a crash can leave
        # a sequence ahead of what it handed out.
        last = max((number for number, _ in recorded), default=0)
        ahead = any(b["switch_seq"] > last for b in listed.values())
        if named:
            if mine is None:
                raise Behind(self.build_id, "BUILD_NOT_HELD")
            lost = named["fact_version"] > facts or (
                named["switch_seq"] and (named["switch_seq"], self.build_id) not in recorded
            )
            # A candidate still building had no part in the switches lost: it goes on.
            if lost or (ahead and mine != "building"):
                raise Behind(self.build_id, "DATABASE_BEHIND")
        if ahead:
            log.warning("database behind the platform: projection=%s", self.sdk.projection)
        async with self.pool.connection() as conn:
            for name in ("fact_version", "switch_seq"):
                top = max((b[name] for b in listed.values()), default=0)
                await conn.execute(
                    f"SELECT setval('{name}', %s) FROM {name}"
                    " WHERE %s > CASE WHEN is_called THEN last_value ELSE 0 END",
                    (top, top),
                )
        for build_id, b in listed.items():
            state = local.get(build_id)
            if build_id == self.build_id or state not in LIVE:
                continue
            if b["state"] == "retired":  # final, and reported before it is recorded here
                target = "retiring"
            elif ahead and b["state"] == "retained" and state in ("serving", "building"):
                target = "retained"
            elif ahead and (b["state"], state) == ("serving", "retained"):
                await self._took(build_id, b["switch_seq"])
                continue
            else:
                continue
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE build SET state = %s, retained_at = coalesce(retained_at, now())"
                    " WHERE build_id = %s",
                    (target, build_id),
                )
        return listed

    async def _record_unheld(self, listed: dict[str, dict[str, Any]]) -> None:
        """Records each Build the platform lists and this database does not hold as `retiring`,
        the one serving too, so the start reports it `retired` (DR §4): its data went with the
        database, so no query finds it, and a Build that reports nothing holds back Source
        Deletion's judgment (DR C3, R-c)."""
        async with self.pool.connection() as conn:
            for build_id, b in listed.items():
                if b["state"] == "retired":
                    continue
                recorded = await conn.execute(
                    "INSERT INTO build (build_id, state, start_position) SELECT %s, 'retiring',"
                    " cursor FROM reader ON CONFLICT DO NOTHING",
                    (build_id,),
                )
                if recorded.rowcount:
                    log.warning("build not held: build_id=%s state=%s", build_id, b["state"])

    async def _reset_cursor(self) -> None:
        """Applies `cursor_reset`, (number, position), once: a number above the last one applied
        rewinds the saved cursor to the position, or bootstraps again when it is None (#57
        design §7.2). The setting stays in the deployment, so a restart must not apply it
        again; a lower or equal number changes nothing."""
        async with self.pool.connection() as conn:
            [(applied, stopped)] = await (
                await conn.execute("SELECT reset, halted_at IS NOT NULL FROM reader")
            ).fetchall()
        halted.set(stopped)
        if self.cursor_reset is None or self.cursor_reset[0] <= applied:
            if self.cursor_reset and self.cursor_reset[0] < applied:
                log.warning(
                    "cursor reset ignored: reset=%s applied=%s", self.cursor_reset[0], applied
                )
            return
        number, position = self.cursor_reset
        if position is None:
            await self._bootstrap(number)
            return
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("UPDATE work SET at_least = NULL")  # positions of the lost timeline
            await conn.execute(
                "UPDATE reader SET cursor = %s, reset = %s, halted_at = NULL", (position, number)
            )
        halted.set(0)
        log.warning("cursor reset: reset=%s position=%s", number, position)

    async def _create(self) -> None:
        """A new Build follows the feed from the reader's saved position and reconciles every
        Source from there: the start is fixed before the Sources are listed (DR D2, A4)."""
        sources = await self.sdk.sources()
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO build (build_id, start_position, composite)"
                " SELECT %s, cursor, %s FROM reader",
                (self.build_id, self.composite),
            )
            for source_id in sources:
                await conn.execute(
                    "INSERT INTO source_work (build_id, source_id) VALUES (%s, %s)",
                    (self.build_id, source_id),
                )
        log.info("build created: build_id=%s count=%s", self.build_id, len(sources))

    async def _switch(self, feed_position: str) -> None:
        """Switches `build_id` to `serving` once its own checks pass: every Source reconciled, no
        Document waiting (the read having found no more events) and no fewer entries than the
        serving Build. The platform runs every gate again from its mirror (spec §7.4), which alone
        knows the deleted Documents; a refusal is tried again after the next read."""
        async with self.pool.connection() as conn, conn.transaction():
            [(state, waiting)] = await (
                await conn.execute(
                    "SELECT state, EXISTS (SELECT 1 FROM work w WHERE w.build_id = b.build_id)"
                    " OR EXISTS (SELECT 1 FROM source_work s WHERE s.build_id = b.build_id)"
                    # shortcut: any wait holds the switch, so arrivals that never pause for
                    # T hold it; switch at a feed position before the oldest wait if one does.
                    " OR EXISTS (SELECT 1 FROM waiting x WHERE x.build_id = b.build_id)"
                    " OR EXISTS (SELECT 1 FROM product_work p WHERE p.build_id = b.build_id)"
                    " FROM build b WHERE build_id = %s",
                    (self.build_id,),
                )
            ).fetchall()
            if state not in ("building", "retained") or waiting:
                return
            [(own, replaced, replaces)] = await (
                await conn.execute(
                    "SELECT count(*) FILTER (WHERE e.build_id = %s),"
                    " count(*) FILTER (WHERE b.state = 'serving'),"
                    " (SELECT build_id FROM build WHERE state = 'serving')"
                    " FROM entry e JOIN build b USING (build_id) WHERE e.markdown IS NOT NULL",
                    (self.build_id,),
                )
            ).fetchall()
            if own < replaced:  # D2's coverage gate, as this store counts it
                return
            # Recorded before it is sent, so a resend after a crash carries the same number.
            await conn.execute(
                "INSERT INTO switch (switch_seq, build_id, evidence_position, approval_ref,"
                " evidence_ref) SELECT nextval('switch_seq'), %s, %s, %s, %s WHERE NOT EXISTS"
                " (SELECT 1 FROM switch WHERE build_id = %s AND taken_at IS NULL)",
                (self.build_id, feed_position, self.approval_ref, self.evidence_ref, self.build_id),
            )
            [(switch_seq, approval_ref, evidence_ref, viewed_at)] = await (
                await conn.execute(
                    "UPDATE switch SET feed_position = %s, replaces = %s"
                    " WHERE build_id = %s AND taken_at IS NULL"
                    " RETURNING switch_seq, approval_ref, evidence_ref, viewed_at",
                    (feed_position, replaces, self.build_id),
                )
            ).fetchall()
        if viewed_at is None and not await self._view_before(switch_seq):
            return
        report = _serving(switch_seq, replaces, feed_position, approval_ref, evidence_ref)
        try:
            answer = await self.sdk.report_build(self.build_id, report)
        except PlatformError as error:
            failures.labels("switch", error.reason).inc()
            log.warning(
                "switch refused: build_id=%s switch_seq=%s reason=%s gate=%s",
                self.build_id,
                switch_seq,
                error.reason,
                error.metadata.get("gate"),
            )
            return
        if answer["state"] != "serving":  # a number the platform had already passed
            async with self.pool.connection() as conn:
                await conn.execute("DELETE FROM switch WHERE switch_seq = %s", (switch_seq,))
            log.warning("switch late: build_id=%s switch_seq=%s", self.build_id, switch_seq)
            return
        await self._took(self.build_id, switch_seq)

    async def _view_before(self, switch_seq: int) -> bool:
        """Sends `build_id`'s repair view before its switch (DR §5.4 review m8), once per switch
        record, so a refused switch tried again after each read does not send it again."""
        try:
            view = await self.repair(self.build_id)
        except PlatformError as error:
            failures.labels("switch", error.reason).inc()
            log.warning("switch view failed: build_id=%s reason=%s", self.build_id, error.reason)
            return False
        if view != "installed":
            return False  # in transfer or discarded: tried again after the next read
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE switch SET viewed_at = now() WHERE switch_seq = %s", (switch_seq,)
            )
        return True

    async def _took(self, build_id: str, switch_seq: int) -> None:
        """Records the switch the platform took: the Build serves, the one it replaced is
        `retained` from now (DR D2)."""
        async with self.pool.connection() as conn, conn.transaction():
            # Two statements: one Build serves at any moment, and a query sees both or neither.
            await conn.execute(
                "UPDATE build SET state = 'retained', retained_at = now() WHERE state = 'serving'"
            )
            await conn.execute(
                "UPDATE build SET state = 'serving', retained_at = NULL WHERE build_id = %s",
                (build_id,),
            )
            await conn.execute(
                "UPDATE switch SET taken_at = now() WHERE switch_seq = %s", (switch_seq,)
            )
        log.info("build serving: build_id=%s switch_seq=%s", build_id, switch_seq)

    async def retire_expired(self) -> None:
        """Retires each retained Build past its retention, except `build_id`, which a rollback
        is switching to, and finishes a retirement waiting for its runs to end (DR D2). Nothing
        while a recovery after lost writes runs: it retires only after its switches."""
        if await self._recovering():
            return
        async with self.pool.connection() as conn:
            rows = await conn.execute(
                "SELECT build_id FROM build WHERE build_id <> %s AND (state = 'retiring' OR"
                " (state = 'retained' AND retained_at < now() - make_interval(secs => %s)))"
                " ORDER BY build_id",
                (self.build_id, self.retention_s),
            )
            expired = [build_id for (build_id,) in await rows.fetchall()]
        for build_id in expired:
            await self._retire(build_id)

    async def _retire(self, build_id: str) -> None:
        """Stops the Build taking work, and once no run of it is in progress clears its data and
        reports it `retired`, which is final (DR §4): nothing is sent for it after."""
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute(
                "UPDATE build SET state = 'retiring' WHERE build_id = %s", (build_id,)
            )
            busy = await (
                await conn.execute(
                    "SELECT 1 FROM work WHERE build_id = %s AND claimed UNION ALL"
                    " SELECT 1 FROM source_work WHERE build_id = %s AND claimed UNION ALL"
                    " SELECT 1 FROM product_work WHERE build_id = %s AND claimed",
                    (build_id, build_id, build_id),
                )
            ).fetchone()
            if busy:
                return  # committed as `retiring`: the next pass finishes it
            for table in (
                "work",
                "source_work",
                "waiting",
                "product_work",
                "backfilled",
                "registration",
                "entry",
                "attempt",
            ):
                await conn.execute(f"DELETE FROM {table} WHERE build_id = %s", (build_id,))
        await self.sdk.report_build(build_id, {"state": "retired"})
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE build SET state = 'retired' WHERE build_id = %s", (build_id,)
            )
        log.info("build retired: build_id=%s", build_id)

    async def report_backfills(self) -> None:
        """Reports each backfill the serving Build completed and has not reported (spec §7.4):
        recorded first, so a failed report is sent again on the next call."""
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT build_id, source_id, profile_seq FROM backfilled JOIN build"
                    " USING (build_id) WHERE state = 'serving' AND NOT reported"
                )
            ).fetchall()
        for build_id, source_id, profile_seq in rows:
            try:
                await self.sdk.report_backfill(source_id, profile_seq)
            except PlatformError as error:
                failures.labels("backfill", error.reason).inc()
                log.warning("backfill refused: source_id=%s reason=%s", source_id, error.reason)
                # A profile_seq the platform no longer has (a restore took it back) answers 400;
                # the replayed pass records the current one, so the others still go.
                if error.status == 400:
                    continue
                return
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE backfilled SET reported = true WHERE build_id = %s AND source_id = %s"
                    " AND profile_seq = %s",
                    (build_id, source_id, profile_seq),
                )
            log.info(
                "backfill reported: build_id=%s source_id=%s profile_seq=%s",
                build_id,
                source_id,
                profile_seq,
            )

    # The reader

    async def read_once(self) -> int:
        """Reads one page after the saved cursor, queues its events and reports the cursor;
        once a read finds no more, tries the switch of `build_id` and reports the backfills
        not reported yet. Returns the events read."""
        async with self.pool.connection() as conn:
            [(cursor, stopped)] = await (
                await conn.execute("SELECT cursor, halted_at IS NOT NULL FROM reader")
            ).fetchall()
        if stopped:  # until a cursor reset
            return 0
        try:
            page = await self.sdk.feed(cursor, self.page)
        except PlatformError as error:
            if error.reason != "CURSOR_EXPIRED":
                raise
            failures.labels("read_feed", error.reason).inc()
            await self._bootstrap()
            return 1  # read again, from the new start
        await self.enqueue(page["events"], page["next_cursor"])
        try:
            await self.sdk.report_cursor(page["next_cursor"])
        except PlatformError as error:
            # CURSOR_BACKWARDS: the platform's position wins there; the reader goes on from its own.
            failures.labels("report_cursor", error.reason).inc()
            if error.status == 400:
                # Ahead of the feed: the platform's database was restored to before this cursor,
                # and events after the restore point may sit below it (#57 design §7.2).
                async with self.pool.connection() as conn:
                    await conn.execute("UPDATE reader SET halted_at = now()")
                halted.set(1)
                log.error(
                    "reader stopped: projection=%s position=%s reason=%s; reset the cursor",
                    self.sdk.projection,
                    page["next_cursor"],
                    error.reason,
                )
                return 0
            log.warning(
                "cursor refused: projection=%s reason=%s", self.sdk.projection, error.reason
            )
        if not page["events"]:
            await self._switch(page["next_cursor"])
            await self.report_backfills()
            async with self.pool.connection() as conn:
                # A candidate's work does not count: no query reads it before its switch.
                waiting = await (
                    await conn.execute(
                        "SELECT 1 FROM work JOIN build USING (build_id) WHERE state <> 'building'"
                        " UNION ALL SELECT 1 FROM source_work JOIN build USING (build_id)"
                        " WHERE state <> 'building'"
                        # A product's removals wait here; a mini-batch's wait adds, so it does not.
                        " UNION ALL SELECT 1 FROM product_work JOIN build USING (build_id)"
                        " WHERE state <> 'building'"
                    )
                ).fetchone()
            if not waiting:
                caught_up.set(1)
        return len(page["events"])

    async def _bootstrap(self, reset: int | None = None) -> None:
        """Reads everything again from the feed's head (DR A4), for every Build that follows the
        feed: the start is fixed first, then each Source is reconciled, and so is each Document
        the store holds, which also removes one the enumeration no longer returns (R-a). `reset`
        is the number of the cursor reset this applies."""
        head = (await self.sdk.feed(None))["next_cursor"]
        sources = await self.sdk.sources()
        async with self.pool.connection() as conn, conn.transaction():
            live = await (
                await conn.execute(
                    "SELECT build_id FROM build WHERE state = ANY(%s) FOR SHARE", (LIVE,)
                )
            ).fetchall()
            for (build_id,) in live:
                for source_id in sources:
                    await _queue_source(conn, build_id, source_id)
            await conn.execute(
                "INSERT INTO work (build_id, document_uid, source_id, priority)"
                " SELECT DISTINCT e.build_id, e.document_uid, e.source_id, %s FROM entry e"
                " JOIN build b USING (build_id) WHERE b.state = ANY(%s)"
                " AND e.markdown IS NOT NULL AND e.source_id IS NOT NULL"
                " ON CONFLICT (build_id, document_uid) DO UPDATE SET"
                " requested = work.requested + 1, not_before = now()",
                (PRIORITY["background"], LIVE),
            )
            [(unsourced,)] = await (
                await conn.execute(
                    "SELECT count(*) FROM entry e JOIN build b USING (build_id)"
                    " WHERE b.state = ANY(%s) AND e.markdown IS NOT NULL AND e.source_id IS NULL",
                    (LIVE,),
                )
            ).fetchall()
            if unsourced:  # stored before #281 recorded the Source: R-a cannot queue them
                log.warning("entries without a source skipped: count=%s", unsourced)
            # A position read before a restore may never be reached again (#57 design §7.2).
            await conn.execute("UPDATE work SET at_least = NULL")
            await conn.execute(
                "UPDATE reader SET cursor = %s, halted_at = NULL, reset = coalesce(%s, reset)",
                (head, reset),
            )
        halted.set(0)
        log.warning("cursor bootstrapped: position=%s count=%s reset=%s", head, len(sources), reset)

    async def enqueue(self, events: list[dict[str, Any]], next_cursor: str) -> None:
        """Queues each event for every Build not retired and saves `next_cursor`, in one
        transaction. `source_profile_changed` queues a source-level reconciliation; another
        event without a `document_uid` (a kind this reader does not know) is logged and
        skipped; one with a `document_uid` is reconciled whatever its kind (DR A2, ruling
        2026-11-22)."""
        async with self.pool.connection() as conn, conn.transaction():
            live = await (
                # Shared: a retirement waits for this transaction, or this one sees it.
                await conn.execute(
                    "SELECT build_id FROM build WHERE state = ANY(%s) FOR SHARE", (LIVE,)
                )
            ).fetchall()
            for event in events:
                uid = event.get("document_uid")
                if uid is None and event["kind"] != "source_profile_changed":
                    log.info("event skipped: kind=%s position=%s", event["kind"], event["position"])
                    continue
                for (build_id,) in live:
                    if uid is None:
                        await _queue_source(conn, build_id, event["source_id"])
                        continue
                    narrowing = event["priority"] == "narrowing"
                    await conn.execute(
                        QUEUE,
                        (
                            build_id,
                            uid,
                            event["source_id"],
                            PRIORITY.get(event["priority"], PRIORITY["normal"]),
                            event["position"],
                            event["occurred_at"] if narrowing else None,
                        ),
                    )
            await conn.execute("UPDATE reader SET cursor = %s", (next_cursor,))
            counts = await conn.execute("SELECT priority, count(*) FROM work GROUP BY priority")
            waiting = dict(await counts.fetchall())
            [(passes,)] = await (await conn.execute("SELECT count(*) FROM source_work")).fetchall()
            [(batched, oldest)] = await (
                await conn.execute(
                    "SELECT count(*), coalesce(extract(epoch FROM now() - min(since)), 0)"
                    " FROM waiting"
                )
            ).fetchall()
        for name, value in PRIORITY.items():
            backlog.labels(name).set(waiting.get(value, 0))
        source_passes.set(passes)
        mini_batch_waiting.set(batched)
        mini_batch_wait.set(oldest)

    # Workers

    async def work_once(self, narrowing_only: bool = False) -> bool:
        """Runs the first row by priority, or only a `narrowing` one: `reconcile_doc`, or
        `_route` in a composite Build; with no row due, a composite product's run of that
        priority; with neither and not `narrowing_only`, one step of a source-level
        reconciliation. False when nothing is due. A failed run is retried after `retry_s`."""
        limit = PRIORITY["narrowing"] if narrowing_only else PRIORITY["background"]
        async with self.pool.connection() as conn:
            claimed = await (await conn.execute(CLAIM, (LIVE, limit))).fetchone()
        if not claimed:
            if await self._product_step(limit):
                return True
            return False if narrowing_only else await self._source_step()
        build_id, uid, source_id, requested, at_least, narrowed_at, composite = claimed
        try:
            async with asyncio.timeout(self.run_timeout_s):
                run = self._route if composite else self.reconcile_doc
                await run(build_id, uid, source_id, at_least, narrowed_at)
        except Exception as error:
            failures.labels("route" if composite else "reconcile", _reason(error)).inc()
            log.warning(
                "run failed: build_id=%s document_uid=%s reason=%s", build_id, uid, _reason(error)
            )
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE work SET claimed = false, not_before = now()"
                    " + make_interval(secs => %s) WHERE build_id = %s AND document_uid = %s",
                    (self.retry_s, build_id, uid),
                )
            return True
        async with self.pool.connection() as conn:
            done = await conn.execute(
                "DELETE FROM work WHERE build_id = %s AND document_uid = %s AND requested = %s",
                (build_id, uid, requested),
            )
            if not done.rowcount:  # an event came during the run: one more run
                await conn.execute(
                    "UPDATE work SET claimed = false WHERE build_id = %s AND document_uid = %s",
                    (build_id, uid),
                )
        return True

    async def _product_step(self, limit: int) -> bool:
        """Starts each mini-batch that is due, then runs `reconcile_product` for the first
        product of priority `limit` or above; False when none is due."""
        async with self.pool.connection() as conn:
            await conn.execute(
                PROMOTE,
                {
                    "normal": PRIORITY["normal"],
                    "size": self.mini_batch_size,
                    "wait": self.mini_batch_wait_s,
                },
            )
            claimed = await (await conn.execute(CLAIM_PRODUCT, (LIVE, limit))).fetchone()
        if not claimed:
            return False
        build_id, resource_id, requested, narrowed_at = claimed
        try:
            async with asyncio.timeout(self.run_timeout_s):
                await self.reconcile_product(build_id, resource_id, narrowed_at)
        except Exception as error:
            failures.labels("product", _reason(error)).inc()
            log.warning(
                "product run failed: build_id=%s resource_id=%s reason=%s",
                build_id,
                resource_id,
                _reason(error),
            )
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE product_work SET claimed = false, not_before = now()"
                    " + make_interval(secs => %s) WHERE build_id = %s AND resource_id = %s",
                    (self.retry_s, build_id, resource_id),
                )
            return True
        async with self.pool.connection() as conn:
            done = await conn.execute(
                "DELETE FROM product_work WHERE build_id = %s AND resource_id = %s"
                " AND requested = %s",
                (build_id, resource_id, requested),
            )
            if not done.rowcount:  # requested again during the run: one more run
                await conn.execute(
                    "UPDATE product_work SET claimed = false WHERE build_id = %s"
                    " AND resource_id = %s",
                    (build_id, resource_id),
                )
        return True

    async def _source_step(self) -> bool:
        async with self.pool.connection() as conn:
            claimed = await (await conn.execute(CLAIM_SOURCE, (LIVE,))).fetchone()
        if not claimed:
            return False
        build_id, source_id = claimed[:2]
        try:
            await self._pass(*claimed)
        except Exception as error:
            failures.labels("reconcile_source", _reason(error)).inc()
            log.warning(
                "source pass failed: build_id=%s source_id=%s reason=%s",
                build_id,
                source_id,
                _reason(error),
            )
            async with self.pool.connection() as conn:
                await conn.execute(
                    "UPDATE source_work SET claimed = false, not_before = now()"
                    " + make_interval(secs => %s) WHERE build_id = %s AND source_id = %s",
                    (self.retry_s, build_id, source_id),
                )
        return True

    async def _pass(
        self,
        build_id: str,
        source_id: str,
        requested: int,
        pass_requested: int | None,
        profile_seq: str | None,
        listed: bool | None,
        after: str | None,
        enumerated: bool,
    ) -> None:
        """One step of a pass over the Source: it begins by reading the profile, then queues a
        page of Documents, and once every Document queued has run it ends; a request that came
        during the pass begins another (DR A9)."""
        key = (build_id, source_id)
        if pass_requested is None:
            profile = await self.sdk.source_profile(source_id)
            pass_requested, after = requested, None
            listed = _lists(profile, self.sdk.projection)
            profile_seq = profile["profile_seq"] if profile else None
        if not enumerated:
            page = await self.sdk.source_documents(source_id, after, self.page)
            async with self.pool.connection() as conn, conn.transaction():
                for uid in page["document_uids"]:
                    await conn.execute(
                        QUEUE, (build_id, uid, source_id, PRIORITY["background"], None, None)
                    )
                await conn.execute(
                    "UPDATE source_work SET claimed = false, pass_requested = %s, profile_seq = %s,"
                    " listed = %s, after = %s, enumerated = %s"
                    " WHERE build_id = %s AND source_id = %s",
                    (
                        pass_requested,
                        profile_seq,
                        listed,
                        page["next_after"],
                        not page["next_after"],
                        *key,
                    ),
                )
            return
        async with self.pool.connection() as conn, conn.transaction():
            if listed:
                await conn.execute(
                    "INSERT INTO backfilled (build_id, source_id, profile_seq) VALUES (%s, %s, %s)"
                    " ON CONFLICT (build_id, source_id) DO UPDATE SET"
                    " profile_seq = excluded.profile_seq, reported = false",
                    (*key, profile_seq),
                )
            done = await conn.execute(
                "DELETE FROM source_work WHERE build_id = %s AND source_id = %s AND requested = %s",
                (*key, pass_requested),
            )
            if not done.rowcount:  # requested again during the pass: one more
                await conn.execute(
                    "UPDATE source_work SET claimed = false, pass_requested = NULL,"
                    " enumerated = false WHERE build_id = %s AND source_id = %s",
                    key,
                )
        log.info(
            "source reconciled: build_id=%s source_id=%s profile_seq=%s listed=%s",
            build_id,
            source_id,
            profile_seq,
            listed,
        )

    # reconcile_doc

    async def reconcile_doc(
        self,
        build_id: str,
        uid: str,
        source_id: str,
        at_least: str | None = None,
        narrowed_at: datetime | None = None,
    ) -> None:
        """Brings the Build's store entries of `uid`, a Document of `source_id`, to the
        Document's current state."""
        dropped = None
        for _ in range(3):
            async with self.reports.window():
                await self._flush(build_id, uid, narrowed_at)
            state = await self.sdk.document_state(uid, at_least)
            listed = _lists(await self.sdk.source_profile(source_id), self.sdk.projection)
            current, keep = _kept(state, listed)
            for resource_id in await self._held(build_id, uid):
                if resource_id != keep:  # gone, or rebound to another Resource
                    async with self.reports.window():
                        await self._drop(
                            build_id, uid, resource_id, keep_content=False, narrowed_at=narrowed_at
                        )
            if keep is None or current is None:
                return
            if await self._served(build_id, uid, keep, current["canonical_revision_id"]):
                return
            if dropped == (keep, current["canonical_revision_id"]):
                break  # the state did not move: the next run tries again after retry_s
            if await self._write(build_id, uid, source_id, keep, current):
                return
            dropped = (keep, current["canonical_revision_id"])
        raise Unsettled

    async def _held(self, build_id: str, uid: str) -> set[str]:
        async with self.pool.connection() as conn:
            rows = await conn.execute(
                "SELECT resource_id FROM entry WHERE build_id = %s AND document_uid = %s"
                " AND markdown IS NOT NULL UNION SELECT resource_id FROM registration"
                " WHERE build_id = %s AND document_uid = %s",
                (build_id, uid, build_id, uid),
            )
            return {resource_id for (resource_id,) in await rows.fetchall()}

    async def _served(self, build_id: str, uid: str, resource_id: str, crv: str) -> bool:
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT 1 FROM entry e WHERE build_id = %s AND document_uid = %s"
                    " AND resource_id = %s AND canonical_revision_id = %s"
                    " AND markdown IS NOT NULL AND NOT EXISTS (SELECT 1 FROM registration r"
                    " WHERE (r.build_id, r.document_uid, r.resource_id)"
                    " = (e.build_id, e.document_uid, e.resource_id))",
                    (build_id, uid, resource_id, crv),
                )
            ).fetchone()
        return row is not None

    async def _write(
        self, build_id: str, uid: str, source_id: str, resource_id: str, current: dict[str, str]
    ) -> bool:
        """Registers, reads the content, writes and confirms; False when the write was dropped
        (`SUPERSEDED`, or the content read refused), after reporting what the store holds. On
        `CONTENT_MISSING` it drops the write and returns True: the Document's next event reads
        it again (spec §5.9)."""
        srv, crv = current["source_revision_id"], current["canonical_revision_id"]
        attempt = await self._attempt(build_id, uid, srv, crv)
        await attempt.report("running")
        started = time.monotonic()
        try:
            async with self.reports.window():
                fact = await self._register_locally(build_id, uid, resource_id, srv, crv)
                try:
                    await self.sdk.register(build_id, [fact])
                except PlatformError as error:
                    if error.reason != "SUPERSEDED":
                        raise
                    # An earlier send of it may have been recorded: report the store (§7.4).
                    await self._drop(build_id, uid, resource_id, keep_content=True)
                    await attempt.report("failed", "SUPERSEDED")
                    return False
            try:
                content = await self.sdk.content(uid, crv)
            except PlatformError as error:
                missing = error.reason == "CONTENT_MISSING"
                if not (400 <= error.status < 500 or missing):
                    raise
                # Deleted, no longer kept or unknown: the state read decides on the next pass.
                # Lost by storage: nothing repairs it, the next event reads again (spec §5.9).
                async with self.reports.window():
                    await self._drop(build_id, uid, resource_id, keep_content=True)
                await attempt.report("failed", error.reason if missing else "CONTENT_REFUSED")
                return missing
            markdown, cited, tables = _texts(json.loads(content.body))
            created_at = current.get("source_revision_created_at")  # in the state from #268
            async with self.reports.window():
                row = (uid, resource_id, source_id, srv, crv, markdown, cited, tables, created_at)
                await self._store(build_id, [row])
                await self._flush(build_id, uid)
        except Exception as error:
            with suppress(PlatformError):
                await attempt.report("failed", _reason(error), retryable=True)
            raise
        write_seconds.observe(time.monotonic() - started)
        await attempt.report("succeeded")
        return True

    async def _register_locally(
        self, build_id: str, uid: str, resource_id: str, srv: str, crv: str
    ) -> dict:
        async with self.pool.connection() as conn:
            [(version, issued_at)] = await (
                await conn.execute(
                    "INSERT INTO registration (build_id, document_uid, resource_id,"
                    " source_revision_id, canonical_revision_id, fact_version, issued_at)"
                    " VALUES (%s, %s, %s, %s, %s, nextval('fact_version'), now())"
                    " ON CONFLICT (build_id, document_uid, resource_id) DO UPDATE SET"
                    " source_revision_id = excluded.source_revision_id,"
                    " canonical_revision_id = excluded.canonical_revision_id,"
                    " fact_version = excluded.fact_version, issued_at = excluded.issued_at"
                    " RETURNING fact_version, issued_at",
                    (build_id, uid, resource_id, srv, crv),
                )
            ).fetchall()
        return _fact(uid, resource_id, srv, crv, version, issued_at)

    async def _store(self, build_id: str, rows: list[tuple[Any, ...]]) -> None:
        """The writes of the Build's `rows`, each (uid, Resource, Source, srv, crv, markdown,
        cited, tables, the Source Revision's time), and the end of their registrations, in one
        transaction, so a product is never half written; `included` follows."""
        async with self.pool.connection() as conn, conn.transaction():
            for uid, resource_id, *written, tables, created_at in rows:
                key = (build_id, uid, resource_id)
                await conn.execute(
                    "DELETE FROM registration WHERE build_id = %s AND document_uid = %s"
                    " AND resource_id = %s",
                    key,
                )
                await conn.execute(
                    "INSERT INTO entry (build_id, document_uid, resource_id, source_id,"
                    " source_revision_id, canonical_revision_id, markdown, cited, tables,"
                    " source_revision_created_at, fact_version, issued_at) VALUES"
                    " (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, nextval('fact_version'), now())"
                    " ON CONFLICT (build_id, document_uid, resource_id) DO UPDATE SET"
                    " source_id = excluded.source_id,"
                    " source_revision_id = excluded.source_revision_id,"
                    " canonical_revision_id = excluded.canonical_revision_id,"
                    " markdown = excluded.markdown, cited = excluded.cited,"
                    " tables = excluded.tables,"
                    " source_revision_created_at = excluded.source_revision_created_at,"
                    " fact_version = excluded.fact_version, issued_at = excluded.issued_at,"
                    " reported = false",
                    (*key, *written, None if tables is None else Jsonb(tables), created_at),
                )

    async def _drop(
        self,
        build_id: str,
        uid: str,
        resource_id: str,
        *,
        keep_content: bool,
        narrowed_at: datetime | None = None,
    ) -> None:
        """Ends the key's registration and reports, under a new fact_version, what the store
        holds: its stored revisions `included` when `keep_content` and it has them, else
        `removed`. The caller holds a report window."""
        key = (build_id, uid, resource_id)
        async with self.pool.connection() as conn, conn.transaction():
            registered = await (
                await conn.execute(
                    "DELETE FROM registration WHERE build_id = %s AND document_uid = %s"
                    " AND resource_id = %s RETURNING source_revision_id, canonical_revision_id",
                    key,
                )
            ).fetchone()
            updated = await conn.execute(
                "UPDATE entry SET fact_version = nextval('fact_version'), issued_at = now(),"
                " reported = false, markdown = CASE WHEN %s THEN markdown END,"
                " cited = CASE WHEN %s THEN cited END, tables = CASE WHEN %s THEN tables END"
                " WHERE build_id = %s AND document_uid = %s AND resource_id = %s",
                (keep_content, keep_content, keep_content, *key),
            )
            if not updated.rowcount and registered:
                await conn.execute(
                    "INSERT INTO entry (build_id, document_uid, resource_id, source_revision_id,"
                    " canonical_revision_id, markdown, fact_version, issued_at)"
                    " VALUES (%s, %s, %s, %s, %s, NULL, nextval('fact_version'), now())",
                    (*key, *registered),
                )
        await self._flush(build_id, uid, narrowed_at)

    async def _flush(self, build_id: str, uid: str, narrowed_at: datetime | None = None) -> None:
        """Sends the facts of `uid` the platform has not taken yet, as first issued; a removal
        taken counts toward the time since `narrowed_at`, the narrowing event's."""
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT resource_id, source_revision_id, canonical_revision_id,"
                    " markdown IS NOT NULL, fact_version, issued_at FROM entry"
                    " WHERE build_id = %s AND document_uid = %s AND NOT reported"
                    " AND issued_at > now() - make_interval(secs => %s)",
                    (build_id, uid, REPORT_LIFETIME_S),
                )
            ).fetchall()
        if not rows:
            return
        facts = [
            _fact(uid, res, srv, crv, version, issued_at)
            | {"state": "included" if stored else "removed"}
            for res, srv, crv, stored, version, issued_at in rows
        ]
        answer = await self.sdk.report_facts(build_id, facts)
        for key in answer["fenced"]:  # never sent again (DR §5.3); the repair is #281's
            log.warning("fact fenced: build_id=%s document_uid=%s", build_id, key["document_uid"])
        async with self.pool.connection() as conn:
            for fact in facts:
                await conn.execute(
                    "UPDATE entry SET reported = true WHERE build_id = %s AND document_uid = %s"
                    " AND resource_id = %s AND fact_version = %s",
                    (build_id, uid, fact["resource_id"], fact["fact_version"]),
                )
        for fact in facts:
            log.info(
                "fact reported: build_id=%s document_uid=%s resource_id=%s state=%s"
                " fact_version=%s",
                build_id,
                uid,
                fact["resource_id"],
                fact["state"],
                fact["fact_version"],
            )
            if narrowed_at and fact["state"] == "removed":
                removal_seconds.observe((datetime.now(UTC) - narrowed_at).total_seconds())
        if answer["repair_requested"]:
            log.warning(
                "repair requested: build_id=%s reason=%s",
                build_id,
                answer["repair_requested"]["reason"],
            )

    async def _attempt(self, build_id: str, uid: str, srv: str, crv: str) -> "_Attempt":
        async with self.pool.connection() as conn:
            no = await _next_attempt(conn, build_id, uid, crv)
        return _Attempt(self.sdk, build_id, uid, srv, crv, no)

    # Composite products (#282)

    async def _route(
        self,
        build_id: str,
        uid: str,
        source_id: str,
        at_least: str | None = None,
        narrowed_at: datetime | None = None,
    ) -> None:
        """Hands `uid`, a Document of `source_id` in a composite Build, to its products. Each
        product that holds it and that it left is rewritten without waiting for a mini-batch (DR
        A3, ADR-0014); it waits for the mini-batch of its Resource's product, with a `pending`
        attempt that starts the platform's clock (spec §7.2), unless that product serves its
        current revision. It writes no entry: only its product's run does (DR A9)."""
        state = await self.sdk.document_state(uid, at_least)
        listed = _lists(await self.sdk.source_profile(source_id), self.sdk.projection)
        current, keep = _kept(state, listed)
        left = await self._held(build_id, uid) - {keep}
        srv, crv = _revisions(current) if current else (None, None)
        waits = bool(keep and crv and not await self._served(build_id, uid, keep, crv))
        async with self.pool.connection() as conn, conn.transaction():
            for resource_id in left:
                await conn.execute(
                    QUEUE_PRODUCT, (build_id, resource_id, PRIORITY["narrowing"], narrowed_at)
                )
            row = await (
                await conn.execute(
                    "SELECT resource_id, canonical_revision_id, attempt_no FROM waiting"
                    " WHERE build_id = %s AND document_uid = %s FOR UPDATE",
                    (build_id, uid),
                )
            ).fetchone()
            if row and (not waits or row[0] != keep):  # a rebind waits anew
                await conn.execute(
                    "DELETE FROM waiting WHERE build_id = %s AND document_uid = %s",
                    (build_id, uid),
                )
            pending = None
            if waits and srv and crv:
                # Once per revision waited for: a second `pending` would restart the clock.
                if row is None or tuple(row[:2]) != (keep, crv):
                    pending = await _next_attempt(conn, build_id, uid, crv)
                else:  # the one the platform has not taken yet, if any, is sent again
                    pending = row[2]
                # A new event starts its tries again; its wait goes on.
                await conn.execute(
                    "INSERT INTO waiting (build_id, document_uid, resource_id, source_id,"
                    " source_revision_id, canonical_revision_id, attempt_no)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (build_id, document_uid)"
                    " DO UPDATE SET source_revision_id = excluded.source_revision_id,"
                    " canonical_revision_id = excluded.canonical_revision_id,"
                    " attempt_no = coalesce(excluded.attempt_no, waiting.attempt_no),"
                    " failures = 0, not_before = now()",
                    (build_id, uid, keep, source_id, srv, crv, pending),
                )
        if pending and srv and crv:
            await self._report_pending(build_id, uid, srv, crv, pending)

    async def _report_pending(self, build_id: str, uid: str, srv: str, crv: str, no: int) -> None:
        """Reports the waiting row's `pending` attempt `no`, then marks it taken."""
        await _Attempt(self.sdk, build_id, uid, srv, crv, no).report("pending")
        async with self.pool.connection() as conn:
            await conn.execute(
                "UPDATE waiting SET attempt_no = NULL WHERE build_id = %s AND document_uid = %s"
                " AND canonical_revision_id = %s AND attempt_no = %s",
                (build_id, uid, crv, no),
            )

    async def reconcile_product(
        self, build_id: str, resource_id: str, narrowed_at: datetime | None = None
    ) -> None:
        """Brings the Build's composite product of `resource_id`, the entries of its Documents,
        to each Document's current state. Those gone are removed first; if anything changed, the
        product is written again from every member not waiting for a retry, all registered in
        one call (DR §5.2, B5 R-b) and written in one transaction. A Document whose content is
        refused is left as the store holds it and tried again on its own, with backoff. One in
        backoff stays as stored, unregistered: a registration of a revision no longer current
        is refused, and its removal is still checked on every pass."""
        attempts: dict[tuple[str, str], _Attempt] = {}
        try:
            for _ in range(3):
                if await self._rewrite(build_id, resource_id, narrowed_at, attempts):
                    for attempt in attempts.values():  # a revision the run did not write
                        await attempt.report("failed", "SUPERSEDED")
                    return
            raise Unsettled
        except Exception as error:
            for attempt in attempts.values():
                with suppress(PlatformError):
                    await attempt.report("failed", _reason(error), retryable=True)
            raise

    async def _rewrite(
        self,
        build_id: str,
        resource_id: str,
        narrowed_at: datetime | None,
        attempts: dict[tuple[str, str], "_Attempt"],
    ) -> bool:
        """One pass of `reconcile_product`; False when its registration was refused as
        superseded, so every state is read again. `attempts` are those open, by (uid, crv)."""
        key = {"b": build_id, "r": resource_id}
        async with self.pool.connection() as conn:
            members = await (
                await conn.execute(
                    "SELECT document_uid, max(source_id), bool_and(due), max(waited) FROM ("
                    " SELECT document_uid, source_id, true AS due, NULL AS waited FROM entry"
                    " WHERE build_id = %(b)s AND resource_id = %(r)s AND markdown IS NOT NULL"
                    " UNION ALL SELECT document_uid, NULL, true, NULL FROM registration"
                    " WHERE build_id = %(b)s AND resource_id = %(r)s"
                    " UNION ALL SELECT document_uid, source_id, not_before <= now(),"
                    " canonical_revision_id FROM waiting"
                    " WHERE build_id = %(b)s AND resource_id = %(r)s"
                    ") m GROUP BY document_uid ORDER BY document_uid",
                    key,
                )
            ).fetchall()
        lists_us: dict[str, bool] = {}  # by Source
        keep: dict[str, Member] = {}
        gone: dict[str, str | None] = {}  # uid: the revision it waited for
        for uid, source_id, due, waited in members:
            async with self.reports.window():
                await self._flush(build_id, uid)
            # Its route's read passed the event's position (DR A6); this one comes after it.
            state = await self.sdk.document_state(uid)
            if source_id and source_id not in lists_us:
                profile = await self.sdk.source_profile(source_id)
                lists_us[source_id] = _lists(profile, self.sdk.projection)
            current, held = _kept(state, bool(lists_us.get(source_id)))
            if held != resource_id or current is None:
                gone[uid] = waited
            elif due:
                keep[uid] = Member(source_id, current, waited)
        for uid, waited in gone.items():  # removals first, and they wait for nothing
            async with self.reports.window():
                await self._drop(
                    build_id, uid, resource_id, keep_content=False, narrowed_at=narrowed_at
                )
            await self._settle(build_id, resource_id, uid, waited)
        async with self.pool.connection() as conn:
            stored = dict(
                await (
                    await conn.execute(
                        "SELECT document_uid, canonical_revision_id FROM entry e"
                        " WHERE build_id = %(b)s AND resource_id = %(r)s"
                        " AND markdown IS NOT NULL AND NOT EXISTS (SELECT 1 FROM registration g"
                        " WHERE (g.build_id, g.document_uid, g.resource_id)"
                        " = (e.build_id, e.document_uid, e.resource_id))",
                        key,
                    )
                ).fetchall()
            )
        fresh = [u for u, (_, c, _) in keep.items() if stored.get(u) != c["canonical_revision_id"]]
        if not fresh and not gone:  # nothing changed: the product stays as it is
            for uid, (_, current, waited) in keep.items():
                await self._settle(build_id, resource_id, uid, waited, current)
            return True
        if not keep:
            return True
        # One registration per product (DR §5.2); the cap stays (ruled 2026-12-02).
        if len(keep) > REGISTRATION_FACTS:
            log.warning(
                "product too large: build_id=%s resource_id=%s count=%s",
                build_id,
                resource_id,
                len(keep),
            )
            raise TooManyDocuments
        for uid in fresh:
            _, current, _ = keep[uid]
            unit = (uid, current["canonical_revision_id"])
            if unit not in attempts:
                attempts[unit] = await self._attempt(build_id, uid, *_revisions(current))
                await attempts[unit].report("running")
        started = time.monotonic()
        async with self.reports.window():
            facts = [
                await self._register_locally(build_id, uid, resource_id, *_revisions(current))
                for uid, (_, current, _) in keep.items()
            ]
            try:
                await self.sdk.register(build_id, facts)
            except PlatformError as error:
                if error.reason != "SUPERSEDED":
                    raise
                for uid in keep:  # an earlier send may have been recorded: report the store
                    await self._drop(build_id, uid, resource_id, keep_content=True)
                named = error.metadata.get("document_uid")
                for unit in [unit for unit in attempts if unit[0] == named]:
                    await attempts.pop(unit).report("failed", "SUPERSEDED")
                return False
        texts: dict[str, tuple[str, str, list[dict[str, str]], str | None]] = {}
        for uid in fresh:
            _, current, _ = keep[uid]
            try:
                content = await self.sdk.content(uid, current["canonical_revision_id"])
                markdown, cited, tables = _texts(json.loads(content.body))
            except PlatformError as error:
                # Gone, purged or lost (spec §5.9) is this Document's; an outage is not.
                if error.reason == "CONTENT_MISSING":
                    reason = error.reason
                elif error.status not in (404, 410):
                    raise
                else:
                    reason = "CONTENT_REFUSED"  # as `reconcile_doc` reports it
            except (ValueError, KeyError, TypeError) as error:  # not a content object
                reason = _reason(error)
            else:
                texts[uid] = (markdown, cited, tables, current.get("source_revision_created_at"))
                continue
            await self._retry_later(build_id, resource_id, uid, keep.pop(uid), attempts, reason)
        async with self.pool.connection() as conn:
            kept = await conn.execute(
                "SELECT document_uid, markdown, cited, tables, source_revision_created_at"
                " FROM entry WHERE build_id = %s AND resource_id = %s AND document_uid = ANY(%s)",
                (build_id, resource_id, [uid for uid in keep if uid not in texts]),
            )
            unchanged = {uid: tuple(rest) for uid, *rest in await kept.fetchall()}
        rows = [
            (uid, resource_id, source_id, *_revisions(current), *(texts.get(uid) or unchanged[uid]))
            for uid, (source_id, current, _) in keep.items()
        ]
        if rows:
            async with self.reports.window():
                await self._store(build_id, rows)
                for uid in keep:
                    await self._flush(build_id, uid)
            write_seconds.observe(time.monotonic() - started)
        for uid, (_, current, waited) in keep.items():
            if attempt := attempts.pop((uid, current["canonical_revision_id"]), None):
                await attempt.report("succeeded")
            await self._settle(build_id, resource_id, uid, waited, current)
        log.info(
            "product written: build_id=%s resource_id=%s count=%s", build_id, resource_id, len(rows)
        )
        return True

    async def _retry_later(
        self,
        build_id: str,
        resource_id: str,
        uid: str,
        member: Member,
        attempts: dict[tuple[str, str], "_Attempt"],
        reason: str,
    ) -> None:
        """Leaves the Document whose content read failed as the store holds it, and has it tried
        again on its own after `retry_s` doubled per failure, `TRIES` times; then `failed` until
        its next event. `CONTENT_MISSING` is given up at once (spec §5.9)."""
        tries_max = 1 if reason == "CONTENT_MISSING" else TRIES
        source_id, current, _ = member
        srv, crv = _revisions(current)
        failures.labels("content", reason).inc()
        async with self.reports.window():
            await self._drop(build_id, uid, resource_id, keep_content=True)
        async with self.pool.connection() as conn, conn.transaction():
            pending = await _next_attempt(conn, build_id, uid, crv)  # used below tries_max
            row = await (
                await conn.execute(
                    "INSERT INTO waiting (build_id, document_uid, resource_id, source_id,"
                    " source_revision_id, canonical_revision_id, attempt_no, failures,"
                    " not_before) VALUES (%s, %s, %s, %s, %s, %s, %s, 1,"
                    " now() + make_interval(secs => %s)) ON CONFLICT (build_id, document_uid)"
                    " DO UPDATE SET failures = waiting.failures + 1, not_before = now()"
                    " + make_interval(secs => %s * 2 ^ waiting.failures),"
                    " attempt_no = excluded.attempt_no"
                    " WHERE (waiting.resource_id, waiting.canonical_revision_id)"
                    " = (excluded.resource_id, excluded.canonical_revision_id)"
                    " RETURNING failures",
                    (
                        build_id,
                        uid,
                        resource_id,
                        source_id,
                        srv,
                        crv,
                        pending,
                        self.retry_s,
                        self.retry_s,
                    ),
                )
            ).fetchone()
            if row and row[0] >= tries_max:
                await conn.execute(
                    "DELETE FROM waiting WHERE build_id = %s AND document_uid = %s",
                    (build_id, uid),
                )
        attempt = attempts.pop((uid, crv))
        if row is None:  # rebound or revised meanwhile: that wait goes on
            await attempt.report("failed", reason, retryable=True)
            return
        tries = row[0]
        if tries >= tries_max:  # its waiting row is gone: nothing tries it before its next event
            given_up.labels(reason).inc()
        await attempt.report("failed", reason, retryable=tries < tries_max)
        log.warning(
            "document failed: build_id=%s resource_id=%s document_uid=%s reason=%s count=%s",
            build_id,
            resource_id,
            uid,
            reason,
            tries,
        )
        if tries < tries_max:  # back in the wait, so the platform's clock runs again
            await self._report_pending(build_id, uid, srv, crv, pending)

    async def _settle(
        self,
        build_id: str,
        resource_id: str,
        uid: str,
        waited: str | None,
        current: dict[str, Any] | None = None,
    ) -> None:
        """Ends the wait of `uid` for this product when it waited for `waited`, the revision the
        run read, or for `current`, the one the product now serves; a newer revision's wait,
        queued during the run, goes on."""
        crv = current["canonical_revision_id"] if current else None
        async with self.pool.connection() as conn:
            await conn.execute(
                "DELETE FROM waiting WHERE build_id = %s AND document_uid = %s"
                " AND resource_id = %s AND canonical_revision_id = ANY(%s)",
                (build_id, uid, resource_id, [r for r in (waited, crv) if r]),
            )

    # Heartbeat

    async def heartbeat(self) -> dict[str, dict[str, Any]]:
        """Sends, for each Build not retired (`building` and `retained` too, spec §7.4), the
        count and digest of its store entries and unfinished registrations, a registration
        winning for a key with both, with no report in flight. Returns the answers by Build."""
        answers, gave_up, lost = {}, set(), False
        async with self.reports.quiet():
            async with self.pool.connection() as conn:
                rows = await conn.execute(
                    "SELECT build_id FROM build WHERE state <> 'retired' ORDER BY build_id"
                )
                builds = [build_id for (build_id,) in await rows.fetchall()]
            for build_id in builds:
                try:  # one Build's failure does not cost the others their liveness
                    answers[build_id], given_up = await self._beat(build_id)
                    if given_up:
                        gave_up.add(build_id)
                except PlatformError as error:
                    failures.labels("heartbeat", error.reason).inc()
                    log.warning("heartbeat failed: build_id=%s reason=%s", build_id, error.reason)
                    # A Build it reported that the platform does not know: lost writes erased it.
                    lost |= error.status == 404 and error.reason == "NOT_FOUND"
        lost |= any(
            (a["repair_requested"] or {}).get("reason") == "writes_lost" for a in answers.values()
        )
        try:
            viewed = await self._recover(lost)
        except PlatformError as error:  # tried again at the next heartbeat: the phase is kept
            failures.labels("recover", error.reason).inc()
            log.warning("recovery failed: reason=%s", error.reason)
            viewed = set()
        oldest = 0.0
        for build_id, answer in answers.items():
            if requested := answer["repair_requested"]:
                log.warning(
                    "repair requested: build_id=%s reason=%s", build_id, requested["reason"]
                )
                since = datetime.fromisoformat(requested["requested_at"])
                oldest = max(oldest, (datetime.now(UTC) - since).total_seconds())
            # shortcut: the view is sent inside the heartbeat, so the other Builds' heartbeats wait
            # for it (50,000 entries took 21 s, docs/validation/281); send views from their own
            # task when a Build's transfer nears the pipeline's update_interval_s.
            if (requested or build_id in gave_up) and build_id not in viewed:
                try:
                    await self.repair(build_id)
                except PlatformError as error:
                    failures.labels("repair", error.reason).inc()
                    log.warning("repair failed: build_id=%s reason=%s", build_id, error.reason)
        repair_age.set(oldest)
        return answers

    async def _beat(self, build_id: str) -> tuple[dict[str, Any], bool]:
        """The heartbeat's answer, and whether a fact unsent past REPORT_LIFETIME_S was given up
        to a repair view instead."""
        async with self.pool.connection() as conn:
            given_up = await conn.execute(
                "UPDATE entry SET reported = true WHERE build_id = %s AND NOT reported"
                " AND issued_at <= now() - make_interval(secs => %s)",
                (build_id, REPORT_LIFETIME_S),
            )
            unsent = await conn.execute(
                "SELECT DISTINCT document_uid FROM entry WHERE build_id = %s AND NOT reported",
                (build_id,),
            )
            uids = [uid for (uid,) in await unsent.fetchall()]
        for uid in uids:  # a fact a failed report left behind is sent before it is counted
            await self._flush(build_id, uid)
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "SELECT document_uid, resource_id, canonical_revision_id FROM registration"
                    " WHERE build_id = %s UNION ALL SELECT document_uid, resource_id,"
                    " canonical_revision_id FROM entry e WHERE build_id = %s"
                    " AND markdown IS NOT NULL AND NOT EXISTS (SELECT 1 FROM registration r"
                    " WHERE (r.build_id, r.document_uid, r.resource_id)"
                    " = (e.build_id, e.document_uid, e.resource_id))",
                    (build_id, build_id),
                )
            ).fetchall()
        # shortcut: digests the whole store per heartbeat; keep a running XOR past ~1e5 keys.
        digest = 0
        for row in rows:
            digest ^= int.from_bytes(hashlib.sha256("\x1f".join(row).encode()).digest())
        answer = await self.sdk.heartbeat(build_id, len(rows), f"{digest:064x}")
        if given_up.rowcount:
            log.warning("facts given up: build_id=%s count=%s", build_id, given_up.rowcount)
        return answer, bool(given_up.rowcount)

    # Recovery after lost writes

    async def _recovering(self) -> bool:
        async with self.pool.connection() as conn:
            [(phase,)] = await (await conn.execute("SELECT recovery FROM reader")).fetchall()
        return phase is not None

    async def _recover(self, lost: bool = False) -> set[str]:
        """Puts the Builds back after the platform lost committed writes (spec §7.4 Lost writes),
        starting when `lost`, in the spec's order: each Build not retired reported `building`
        (taken when the platform no longer knows it) and sent a view; each switch the platform
        took sent again in `switch_seq` order, with the reader's position; only then each
        retired Build reported `retired`, so every switch resent names in `replaces` the Build
        the platform serves; the backfills reported again. Durable: a switch refused until the
        reader catches up (`400`, `GATE_FAILED`) is tried again at the next heartbeat, and
        retirement waits. Returns the Builds sent a view."""
        async with self.pool.connection() as conn:
            if lost:
                await conn.execute("UPDATE reader SET recovery = 'builds'")
                log.warning("recovery started: projection=%s", self.sdk.projection)
            [(phase,)] = await (await conn.execute("SELECT recovery FROM reader")).fetchall()
            live = await conn.execute(
                "SELECT build_id FROM build WHERE state = ANY(%s) ORDER BY build_id", (LIVE,)
            )
            builds = [build_id for (build_id,) in await live.fetchall()]
        viewed: set[str] = set()
        if phase == "builds":
            for build_id in builds:
                try:
                    await self.sdk.report_build(build_id, {"state": "building"})
                except PlatformError as error:
                    if error.reason != "BUILD_STATE":  # the platform knows it serving or retained
                        raise
            for build_id in builds:
                if await self.repair(build_id) != "installed":
                    return viewed  # all again at the next heartbeat
                viewed.add(build_id)
            async with self.pool.connection() as conn:
                await conn.execute("UPDATE reader SET recovery = 'switches'")
        elif phase is None:
            return viewed
        async with self.pool.connection() as conn:
            [(position, stopped)] = await (
                await conn.execute("SELECT cursor, halted_at IS NOT NULL FROM reader")
            ).fetchall()
            if stopped:  # the cursor is from before the restore: rewind it first (#57 design §7.2)
                log.warning("recovery waits for a cursor reset: projection=%s", self.sdk.projection)
                return viewed
            taken = await (
                await conn.execute(
                    "SELECT switch_seq, build_id, replaces, approval_ref, evidence_ref FROM switch"
                    " WHERE taken_at IS NOT NULL ORDER BY switch_seq"
                )
            ).fetchall()
            retired = await conn.execute(
                "SELECT build_id FROM build WHERE state = 'retired' ORDER BY build_id"
            )
            gone = [build_id for (build_id,) in await retired.fetchall()]
        for switch_seq, build_id, replaces, approval_ref, evidence_ref in taken:
            report = _serving(switch_seq, replaces, position, approval_ref, evidence_ref)
            try:
                # A switch the platform still shows answers as late, and changes nothing.
                await self.sdk.report_build(build_id, report)
            except PlatformError as error:
                if error.reason == "BUILD_STATE":
                    continue  # retired there too: nothing to put back
                failures.labels("recover", error.reason).inc()
                log.warning(
                    "switch resend refused: build_id=%s switch_seq=%s reason=%s gate=%s",
                    build_id,
                    switch_seq,
                    error.reason,
                    error.metadata.get("gate"),
                )
                if error.status == 400 or error.reason == "GATE_FAILED":
                    return viewed
                raise
        for build_id in gone:
            await self.sdk.report_build(build_id, {"state": "retired"})
        async with self.pool.connection() as conn, conn.transaction():
            await conn.execute("UPDATE backfilled SET reported = false")
            await conn.execute("UPDATE reader SET recovery = NULL")
        log.warning("recovery done: projection=%s count=%s", self.sdk.projection, len(taken))
        return viewed

    # Repair

    async def repair(self, build_id: str) -> str | None:
        """Captures the Build's repair view and sends it page by page (spec §7.4 Repair views,
        DR §5.4): `installed`, or None when a view of it is already in transfer or this one was
        discarded. Nothing is captured again here: a discard `expired`, `fenced` or
        `writes_lost` leaves a request that the next heartbeat answers with a fresh view;
        `superseded` leaves none, as a later view in transfer answers it."""
        if build_id in self._viewing:
            return None
        self._viewing.add(build_id)
        try:
            # Every allocation of a fact_version is inside a report window: with none open, every
            # version up to the watermark is in the rows read, and every later one is above it.
            async with self.reports.quiet(), self.pool.connection() as conn:
                [(watermark, captured_at)] = await (
                    await conn.execute(
                        "SELECT CASE WHEN is_called THEN last_value ELSE 0 END, clock_timestamp()"
                        " FROM fact_version"
                    )
                ).fetchall()
                # shortcut: holds the whole Build in memory; page it by key past ~1e6 entries.
                rows = await (
                    await conn.execute(
                        "SELECT document_uid, resource_id, 'included', source_revision_id,"
                        " canonical_revision_id, fact_version FROM entry WHERE build_id = %s"
                        " AND markdown IS NOT NULL UNION ALL SELECT document_uid, resource_id,"
                        " 'pending', source_revision_id, canonical_revision_id, fact_version"
                        " FROM registration WHERE build_id = %s ORDER BY 1, 2, 3",
                        (build_id, build_id),
                    )
                ).fetchall()
            view_id, started = uuid.uuid4().hex, time.monotonic()
            pages = [rows[i : i + VIEW_PAGE] for i in range(0, len(rows), VIEW_PAGE)] or [[]]
            for number, chunk in enumerate(pages, 1):
                body = {
                    "captured_at": captured_at.isoformat(),
                    "watermark": watermark,
                    "pages": len(pages),
                    "entries": [dict(zip(VIEW_FIELDS, row, strict=True)) for row in chunk],
                }
                try:
                    answer = await self.sdk.repair_page(build_id, view_id, number, body)
                except PlatformError as error:
                    if error.reason != "VIEW_DISCARDED":
                        raise
                    reason = error.metadata.get("reason")
                    log.warning(
                        "repair view discarded: build_id=%s view_id=%s page=%s reason=%s",
                        build_id,
                        view_id,
                        number,
                        reason,
                    )
                    return None
        finally:
            self._viewing.discard(build_id)
        view_seconds.observe(time.monotonic() - started)
        log.info(
            "repair view installed: build_id=%s view_id=%s pages=%s watermark=%s count=%s",
            build_id,
            view_id,
            len(pages),
            watermark,
            len(rows),
        )
        return answer["view"]

    # The process

    async def run(
        self, stop: asyncio.Event, workers: int, narrowing_workers: int, heartbeat_s: float
    ):
        """The reader, `narrowing_workers` that take only narrowing work, `workers` that take
        any, and the heartbeat with the retirement of expired Builds, until `stop` is set.
        Raises Retired when `build_id` was retired."""
        await self.start()

        async def reading() -> None:
            while not stop.is_set():
                try:
                    if await self.read_once():
                        continue
                except PlatformError as error:
                    failures.labels("read_feed", error.reason).inc()
                    log.warning("feed read failed: reason=%s", error.reason)
                await _pause(stop, self.poll_s)

        async def working(narrowing_only: bool) -> None:
            while not stop.is_set():
                if not await self.work_once(narrowing_only):
                    await _pause(stop, self.poll_s)

        async def beating() -> None:
            while not stop.is_set():
                try:
                    await self.retire_expired()
                except PlatformError as error:
                    failures.labels("retire", error.reason).inc()
                    log.warning("retirement failed: reason=%s", error.reason)
                try:
                    await self.heartbeat()
                except PlatformError as error:
                    failures.labels("heartbeat", error.reason).inc()
                    log.warning("heartbeat failed: reason=%s", error.reason)
                await _pause(stop, heartbeat_s)

        async with asyncio.TaskGroup() as group:
            group.create_task(reading())
            group.create_task(beating())
            for _ in range(narrowing_workers):
                group.create_task(working(True))
            for _ in range(workers):
                group.create_task(working(False))


async def _queue_source(conn: AsyncConnection, build_id: str, source_id: str) -> None:
    await conn.execute(
        "INSERT INTO source_work (build_id, source_id) VALUES (%s, %s)"
        " ON CONFLICT (build_id, source_id) DO UPDATE SET"
        " requested = source_work.requested + 1, not_before = now()",
        (build_id, source_id),
    )


class _Attempt:
    """The status reports of one attempt at a unit (Build, Document, Canonical Revision)."""

    def __init__(
        self, sdk: ProjectionClient, build_id: str, uid: str, srv: str, crv: str, no: int
    ) -> None:
        self.sdk, self.build_id, self.seq = sdk, build_id, 0
        self.body = {
            "document_uid": uid,
            "source_revision_id": srv,
            "canonical_revision_id": crv,
            "attempt_no": no,
            "attempt_id": uuid.uuid4().hex,
            "stages_version": "1",
            "stage": STAGES[-1],
            "progress": None,
            "message": "",
            "method_version": METHOD_VERSION,
            "manifest_ref": None,
        }

    async def report(self, state: str, reason: str | None = None, retryable: bool = False):
        self.seq += 1
        error = reason and {
            "domain": "reference-projection",
            "reason": reason,
            "message": "The write was not completed.",  # fixed: no content in a report
            "retryable": retryable,
        }
        body = self.body | {
            "seq": self.seq,
            "state": state,
            "observed_at": datetime.now(UTC).isoformat(),
            "error": error or None,
        }
        position = await self.sdk.report_attempt(self.build_id, body)
        if position:
            log.warning(
                "attempt report out of order: build_id=%s attempt_no=%s",
                self.build_id,
                self.body["attempt_no"],
            )


def _serving(
    switch_seq: int,
    replaces: str | None,
    feed_position: str,
    approval_ref: str | None,
    evidence_ref: str | None,
) -> dict[str, Any]:
    """A switch report (spec §7.4 Builds); the refs only when given."""
    refs = {"approval_ref": approval_ref, "evidence_ref": evidence_ref}
    return {
        "state": "serving",
        "switch_seq": switch_seq,
        "replaces": replaces,
        "feed_position": feed_position,
    } | {k: v for k, v in refs.items() if v}


def _revisions(current: dict[str, Any]) -> tuple[str, str]:
    return current["source_revision_id"], current["canonical_revision_id"]


def _fact(uid: str, res: str, srv: str, crv: str, version: int, issued_at: datetime) -> dict:
    return {
        "document_uid": uid,
        "resource_id": res,
        "source_revision_id": srv,
        "canonical_revision_id": crv,
        "fact_version": version,
        "issued_at": issued_at.isoformat(),
    }


WITHHELD = "[withheld: disputed]"


def _texts(content: dict[str, Any]) -> tuple[str, str, list[dict[str, str]]]:
    """The body Markdown (content spec §3.2); the same with each block a `disputed`
    enrichment targets withheld, for snippets (#279); and each PDF table's status (#295), so a
    snippet that quotes an `unverified` table's values carries its status. A figure's OCR text
    is not in the body, so the d3 signal that its `unverified` lacks is never needed here. A
    table's status is its `table-status` entry's (content spec §3.3); a Markdown source's own
    table (`grid`) has none."""
    statuses: dict[str, str] = {}
    tabled: dict[str, str] = {}
    for item in content.get("enrichments", []):
        for ref in item["target_refs"]:
            if statuses.get(ref) != "disputed":
                statuses[ref] = item["status"]
            if item["method_ref"]["id"] == "table-status":
                tabled[ref] = item["status"]
    blocks = content["blocks"]
    markdown = "\n\n".join(block["markdown"] for block in blocks)
    cited = "\n\n".join(
        WITHHELD if statuses.get(block["ref"]) == "disputed" else block["markdown"]
        for block in blocks
    )
    tables = [
        {"ref": block["ref"], "status": tabled[block["ref"]]}
        for block in blocks
        if block["ref"] in tabled
    ]
    return markdown, cited, tables


def _lists(profile: dict[str, Any] | None, projection: str) -> bool:
    return bool(profile) and projection in profile["projections"]


async def _next_attempt(conn: Any, build_id: str, uid: str, crv: str) -> int:
    """The next attempt number at the unit (Build, Document, Canonical Revision)."""
    [(no,)] = await (
        await conn.execute(
            "INSERT INTO attempt (build_id, document_uid, canonical_revision_id, attempt_no)"
            " VALUES (%s, %s, %s, 1) ON CONFLICT (build_id, document_uid, canonical_revision_id)"
            " DO UPDATE SET attempt_no = attempt.attempt_no + 1 RETURNING attempt_no",
            (build_id, uid, crv),
        )
    ).fetchall()
    return no


def _kept(state: dict[str, Any] | None, listed: bool) -> tuple[dict[str, Any] | None, str | None]:
    """The Document's current revision and the Resource it is served under, or None for each:
    served only when active, current (DR §6) and in a profile that lists us (B1, D1)."""
    current = state["current"] if state and state["status"] == "active" else None
    return current, state["resource_id"] if state and current and listed else None


def _reason(error: BaseException) -> str:
    return error.reason if isinstance(error, PlatformError) else type(error).__name__


async def _pause(stop: asyncio.Event, seconds: float) -> None:
    with suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)
