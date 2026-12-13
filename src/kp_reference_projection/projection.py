"""The reference projection's puller (#127, #414): it takes the Documents the platform offers this
projection, writes each one's Canonical Markdown to its own PostgreSQL store or removes it, and
reports each, through `kp_sdk.handoff` (admission spec §7.4). The owner pattern of
`examples/per_document.py`, as a plain asyncio process with a real store.

- **A write.** A store that already holds the offered revision for that Resource reads no content
  (A2), unless the offer is a Redo. Otherwise the content is read and the entry built before
  `confirm`: everything costly is done before it. Only `Answer.WRITE` goes on; DISCARD and DONE
  drop the work and report nothing.
- **The window reaches through the COMMIT.** The store write reads the confirmation's
  `time_left()` once its transaction is open: below `MARGIN_S` plus a second it writes nothing;
  otherwise the time left less `MARGIN_S`, never 0 (PostgreSQL reads 0 as no limit), is the
  statement's timeout. Just before the COMMIT, which no statement timeout bounds, it reads the
  time again and rolls back below `MARGIN_S`. A write that cannot land in time reports `failed`,
  `WRITE_WINDOW_PASSED`, and is offered again (B6): a write committed after its window could put
  back a Document whose removal was confirmed and judged meanwhile. A removal follows the same
  rule and clears the entry of the offered Resource only (C0).
- **Reports.** `done` follows a write or a removal that landed; a store that already holds the
  revision confirms and reports `done` with no write. Only the work up to the store write is
  reported `failed`, the failed content reads of G2 included, with the platform's reason code
  when the platform failed the step and `STEP_FAILED` otherwise (the exception's class goes to
  the log and the metric only). A `done` whose call fails is left to the platform, which offers
  the Document again and finds the store holding it; a report the platform refuses is counted and
  logged, never logged as `done`.
- **Title, source_url and metadata.** Each write reads the Document's catalog fields and Source
  Metadata (`document_fields`, #443) after its content and stores them with the entry; a store
  that holds the revision reads them alone, no content, and writes them within the window only
  when they differ. A removal deletes them with the row. They never reach a log line or a metric.
- **Off the event loop.** The content's parse and the entry's texts run in a thread.
- **`stale`.** Each pull records the revision offered on the entry it targets (`offered`), before
  any `confirm`: bookkeeping for the query's `stale`, not content. An entry is stale while that
  revision differs from the one it holds; an offer not yet taken does not show.
- **A Reset**, the one-time step of a switch or of a store restored from a backup, is declared by
  `start` before the first pull; the same number again is not applied (§7.4 Declarations).

It keeps its store and, per entry, the revision last offered; the platform keeps the handoff state.
"""

import asyncio
import json
import logging
from contextlib import suppress
from typing import Any, NamedTuple

import psycopg
from prometheus_client import Counter
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from kp_sdk import PlatformError
from kp_sdk.handoff import (
    Answer,
    Confirmation,
    Declared,
    DocumentFields,
    Handoff,
    Kind,
    Refused,
    Work,
)

log = logging.getLogger(__name__)

TAKE = 20  # Documents per pull
WINDOW_PASSED = "WRITE_WINDOW_PASSED"  # the store write could not land in time (B6)
STEP_FAILED = "STEP_FAILED"  # reported for a failure that is not the platform's
MARGIN_S = 0.5  # the round trip before the statement and the COMMIT, which no timeout bounds
OLD_TABLES = ("build", "reader")  # the old protocol's store: refused at start

failures = Counter(
    "kp_projection_failures",
    "work that failed, by step (take, mark, store, content, fields, confirm, write, report) and"
    " reason",
    ["step", "reason"],
)


class Entry(NamedTuple):
    """What the store holds for an offered revision, built before `confirm`."""

    source_revision_id: str
    created_at: str
    markdown: str
    cited: str
    tables: list[dict[str, str]]


class _TooLate(Exception):
    """The window would end before the COMMIT: the transaction rolls back."""


UPSERT = (
    "INSERT INTO entry (document_uid, resource_id, source_revision_id, canonical_revision_id,"
    " source_revision_created_at, markdown, cited, tables, offered, title, source_url, metadata)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    " ON CONFLICT (document_uid, resource_id) DO UPDATE"
    " SET source_revision_id = EXCLUDED.source_revision_id,"
    " canonical_revision_id = EXCLUDED.canonical_revision_id,"
    " source_revision_created_at = EXCLUDED.source_revision_created_at,"
    " markdown = EXCLUDED.markdown, cited = EXCLUDED.cited, tables = EXCLUDED.tables,"
    " offered = EXCLUDED.offered, title = EXCLUDED.title, source_url = EXCLUDED.source_url,"
    " metadata = EXCLUDED.metadata"
)
UPDATE_FIELDS = (
    "UPDATE entry SET title = %s, source_url = %s, metadata = %s"
    " WHERE document_uid = %s AND resource_id = %s"
)


class Projection:
    """Pulls for the projection `handoff` is connected as, into the store in `store`."""

    def __init__(self, handoff: Handoff, store: AsyncConnectionPool[Any], take: int = TAKE):
        self.handoff, self.store, self.take = handoff, store, take

    async def start(self, reset: int | None) -> Declared | None:
        """KP_PROJECTION_RESET: the Reset declared once before the first pull, or nothing. A
        lower number than the one applied raises PlatformError `DECLARATION_STALE`."""
        if reset is None:
            return None
        declared = await self.handoff.declare_reset(reset)
        log.info("reset declared: reset=%s applied=%s count=%s", reset, declared.applied,
                 declared.records)  # fmt: skip
        return declared

    async def step(self) -> int:
        """One pull, each Document on its own in the order offered (removals first): how many
        came."""
        works = await self.handoff.take(self.take)
        try:
            await self._mark([w for w in works if w.kind != Kind.REMOVAL])
        except Exception as error:  # bookkeeping for `stale`: the work goes on
            failures.labels("mark", _cause(error)).inc()
            log.warning("mark failed: reason=%s", _cause(error))
        for work in works:
            await (self._remove(work) if work.kind == Kind.REMOVAL else self._write(work))
        return len(works)

    async def run(self, stop: asyncio.Event, workers: int, idle_s: float = 1.0) -> None:
        """`workers` loops of `step` until `stop`, each pausing `idle_s` when nothing came; the
        platform gives a Document to one of them at a time (E3)."""

        async def pull() -> None:
            while not stop.is_set():
                try:
                    came = await self.step()
                except Exception as error:  # the take: each work handles its own failure
                    failures.labels("take", _cause(error)).inc()
                    log.warning("pull failed: reason=%s", _cause(error))
                    came = 0
                if not came:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), idle_s)

        await asyncio.gather(*(pull() for _ in range(workers)))

    async def _write(self, work: Work) -> None:
        step = "store"
        try:
            assert work.canonical_revision_id is not None
            async with self.store.connection() as conn:
                held = await (
                    await conn.execute(
                        "SELECT title, source_url, metadata FROM entry WHERE (document_uid,"
                        " resource_id, canonical_revision_id) = (%s, %s, %s)",
                        (work.uid, work.resource_id, work.canonical_revision_id),
                    )
                ).fetchone()
            entry = None
            if not held or work.kind == Kind.REDO:  # offered again: one read, no content (A2)
                step = "content"
                served = await self.handoff.content(work.uid, work.canonical_revision_id)
                created_at = served.source_revision_created_at
                entry = await asyncio.to_thread(_entry, served.body, created_at)  # megabytes
            step = "fields"
            fields = await self.handoff.document_fields(work.uid)
            step = "confirm"
            [confirmed] = await self.handoff.confirm([work])
            if confirmed.answer is not Answer.WRITE:
                _log("dropped", work, answer=confirmed.answer)
                return
            step = "write"
            if entry is not None:
                landed = await self._put(work, entry, fields, confirmed)
            else:  # it holds the revision: the fields alone, when they changed (#443)
                row = (fields.title, fields.source_url, _jsonb(fields.metadata), work.uid,
                       work.resource_id)  # fmt: skip
                landed = _same(held, fields) or await self._within(confirmed, UPDATE_FIELDS, row)
        except Exception as error:
            await self._failed(work, step, error)
            return
        await self._report(work, landed)

    async def _remove(self, work: Work) -> None:
        step = "confirm"
        try:
            [confirmed] = await self.handoff.confirm([work])
            if confirmed.answer is not Answer.WRITE:
                _log("dropped", work, answer=confirmed.answer)
                return
            step = "write"
            cleared = await self._within(
                confirmed,
                "DELETE FROM entry WHERE document_uid = %s AND resource_id = %s",
                (work.uid, work.resource_id),  # another Resource's entry stays (C0)
            )
        except Exception as error:
            await self._failed(work, step, error)
            return
        await self._report(work, cleared)

    async def _put(
        self, work: Work, entry: Entry, fields: DocumentFields, confirmed: Confirmation
    ) -> bool:
        row = (work.uid, work.resource_id, entry.source_revision_id, work.canonical_revision_id,
               entry.created_at, entry.markdown, entry.cited, Jsonb(entry.tables),
               work.canonical_revision_id, fields.title, fields.source_url,
               _jsonb(fields.metadata))  # fmt: skip
        return await self._within(confirmed, UPSERT, row)

    async def _within(self, confirmed: Confirmation, statement: str, params: tuple) -> bool:
        """`statement` in a transaction that commits within the confirmation's time, or nothing
        written: False."""
        try:
            async with self.store.connection() as conn, conn.transaction():
                left = confirmed.time_left()  # read as the transaction opens, after the pool
                if left < MARGIN_S + 1:
                    raise _TooLate
                timeout = f"{int((left - MARGIN_S) * 1000)}ms"  # at least 1000: 0 is no limit
                await conn.execute("SELECT set_config('statement_timeout', %s, true)", (timeout,))
                await conn.execute(statement, params)
                if confirmed.time_left() < MARGIN_S:  # the COMMIT could land after the window
                    raise _TooLate
        except (_TooLate, psycopg.errors.QueryCanceled):  # rolled back: nothing written
            return False
        return True

    async def _mark(self, works: list[Work]) -> None:
        if not works:
            return
        async with self.store.connection() as conn:
            await conn.execute(
                "UPDATE entry e SET offered = o.crv FROM unnest(%s::text[], %s::text[],"
                " %s::text[]) AS o(uid, res, crv) WHERE (e.document_uid, e.resource_id)"
                " = (o.uid, o.res)",
                (
                    [w.uid for w in works],
                    [w.resource_id for w in works],
                    [w.canonical_revision_id for w in works],
                ),  # fmt: skip
            )

    async def _report(self, work: Work, landed: bool) -> None:
        if not landed:
            await self._failed(work, "write", WINDOW_PASSED)
            return
        try:
            refused = await self.handoff.done([work])
        except Exception as error:  # offered again after the wait; the store then holds it (M4)
            failures.labels("report", _cause(error)).inc()
            _log("report failed", work, reason=_cause(error))
            return
        if not _refused(refused):
            _log("done", work)

    async def _failed(self, work: Work, step: str, error: Exception | str) -> None:
        """`error` is the exception that failed the step, or the reason code itself."""
        if isinstance(error, str):
            cause = reason = error
        else:
            cause = _cause(error)
            reason = error.reason if isinstance(error, PlatformError) else STEP_FAILED
        failures.labels(step, cause).inc()
        _log("failed", work, step=step, reason=cause)
        try:
            _refused(await self.handoff.failed([work], reason))  # offered again later (B6)
        except Exception as error:
            failures.labels("report", _cause(error)).inc()
            _log("report failed", work, reason=_cause(error))


def _jsonb(value: dict[str, Any] | None) -> Jsonb | None:
    return None if value is None else Jsonb(value)


def _same(held: tuple, fields: DocumentFields) -> bool:
    """As JSON text, so that 1, 1.0 and true differ as they do in the Source's metadata."""
    now = (fields.title, fields.source_url, fields.metadata)
    return json.dumps(held, sort_keys=True) == json.dumps(now, sort_keys=True)


def _refused(refused: list[Refused]) -> bool:
    """Counts and logs each report the platform refused: a defect, or one a newer write
    overtook (§7.4 Reports). True when there was one."""
    for item in refused:
        failures.labels("report", item.reason).inc()
        _log("report refused", item.work, reason=item.reason)
    return bool(refused)


def _log(what: str, work: Work, **fields: object) -> None:
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    log.info("%s: document_uid=%s resource_id=%s kind=%s canonical_revision_id=%s%s", what,
             work.uid, work.resource_id, work.kind, work.canonical_revision_id, extra)  # fmt: skip


WITHHELD = "[withheld: disputed]"


def _entry(body: bytes, created_at: str) -> Entry:
    """The Source Revision, its time, and `_texts` of a content object (content spec §3)."""
    content = json.loads(body)
    return Entry(content["revision"]["source_revision_id"], created_at, *_texts(content))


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


def _cause(error: BaseException) -> str:
    """For the log and the metric: the platform's reason code, or the exception's class."""
    return error.reason if isinstance(error, PlatformError) else type(error).__name__
