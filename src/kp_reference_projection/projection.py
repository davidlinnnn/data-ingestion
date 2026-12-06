"""The reference projection's puller (#127, #414): it takes the Documents the platform offers this
projection, writes each one's Canonical Markdown to its own PostgreSQL store or removes it, and
reports each, through `kp_sdk.handoff` (admission spec §7.4). The owner pattern of
`examples/per_document.py`, as a plain asyncio process with a real store.

- **A write.** A store that already holds the offered revision for that Resource reads no content
  (A2), unless the offer is a Redo. Otherwise the content is read and the entry built before
  `confirm`: everything costly is done before it. Only `Answer.WRITE` goes on; DISCARD and DONE
  drop the work and report nothing.
- **The window.** The store write reads the confirmation's `time_left()` once its transaction is
  open. Below a second it writes nothing; otherwise that time, never 0 (PostgreSQL reads 0 as no
  limit), is the statement's timeout. A write that cannot land in time reports `failed`,
  `WRITE_WINDOW_PASSED`, and is offered again (B6). A removal follows the same rule and clears the
  entry of the offered Resource only (C0).
- **Reports.** `done` follows a write or a removal that landed; a store that already holds the
  revision confirms and reports `done` with no write. Only the work up to the store write is
  reported `failed`, the failed content reads of G2 included; a `done` whose call fails is left to
  the platform, which offers the Document again and finds the store holding it.
- **`stale`.** Each pull records the revision offered on the entry it targets (`offered`), before
  any `confirm`: bookkeeping for the query's `stale`, not content. An entry is stale while that
  revision differs from the one it holds; an offer not yet taken does not show.
- **A Reset**, the one-time step of a switch or of a store restored from a backup, is declared by
  `start` before the first pull; the same number again is not applied (§7.4 Declarations).

It keeps no read position, no Build and no heartbeat: the platform keeps the handoff state.
"""

import asyncio
import json
import logging
from contextlib import suppress
from typing import Any

import psycopg
from prometheus_client import Counter
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from kp_sdk import PlatformError
from kp_sdk.handoff import Answer, Confirmation, Declared, Handoff, Kind, Work

log = logging.getLogger(__name__)

TAKE = 20  # Documents per pull
WINDOW_PASSED = "WRITE_WINDOW_PASSED"  # the store write could not land in time (B6)
OLD_TABLES = ("build", "reader")  # the old protocol's store (#127 to #414): refused at start

failures = Counter(
    "kp_projection_failures",
    "work that failed, by step (take, content, confirm, write, report) and reason code",
    ["step", "reason"],
)

UPSERT = (
    "INSERT INTO entry (document_uid, resource_id, source_revision_id, canonical_revision_id,"
    " source_revision_created_at, markdown, cited, tables, offered)"
    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (document_uid, resource_id) DO UPDATE"
    " SET source_revision_id = EXCLUDED.source_revision_id,"
    " canonical_revision_id = EXCLUDED.canonical_revision_id,"
    " source_revision_created_at = EXCLUDED.source_revision_created_at,"
    " markdown = EXCLUDED.markdown, cited = EXCLUDED.cited, tables = EXCLUDED.tables,"
    " offered = EXCLUDED.offered"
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
        await self._mark([w for w in works if w.kind != Kind.REMOVAL])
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
                except Exception as error:  # a take, or the mark before any work
                    failures.labels("take", _reason(error)).inc()
                    log.warning("pull failed: reason=%s", _reason(error))
                    came = 0
                if not came:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(stop.wait(), idle_s)

        await asyncio.gather(*(pull() for _ in range(workers)))

    async def _write(self, work: Work) -> None:
        assert work.canonical_revision_id is not None
        step = "write"
        try:
            async with self.store.connection() as conn:
                held = await (
                    await conn.execute(
                        "SELECT 1 FROM entry WHERE (document_uid, resource_id,"
                        " canonical_revision_id) = (%s, %s, %s)",
                        (work.uid, work.resource_id, work.canonical_revision_id),
                    )
                ).fetchone()
            entry = None
            if not held or work.kind == Kind.REDO:  # offered again: one read, no content (A2)
                step = "content"
                served = await self.handoff.content(work.uid, work.canonical_revision_id)
                entry = _entry(json.loads(served.body), served.source_revision_created_at)
            step = "confirm"
            [confirmed] = await self.handoff.confirm([work])
            if confirmed.answer is not Answer.WRITE:
                _log("dropped", work, answer=confirmed.answer)
                return
            step = "write"
            landed = entry is None or await self._put(work, entry, confirmed)
        except Exception as error:
            await self._failed(work, step, _reason(error))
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
            await self._failed(work, step, _reason(error))
            return
        await self._report(work, cleared)

    async def _put(self, work: Work, entry: tuple, confirmed: Confirmation) -> bool:
        source_revision_id, created_at, markdown, cited, tables = entry
        row = (work.uid, work.resource_id, source_revision_id, work.canonical_revision_id,
               created_at, markdown, cited, Jsonb(tables), work.canonical_revision_id)  # fmt: skip
        return await self._within(confirmed, UPSERT, row)

    async def _within(self, confirmed: Confirmation, statement: str, params: tuple) -> bool:
        """`statement` in a transaction that lands within the confirmation's time, or nothing
        written: False."""
        try:
            async with self.store.connection() as conn, conn.transaction():
                left = confirmed.time_left()  # read as the transaction opens, after the pool
                if left < 1:
                    return False
                timeout = f"{int(left * 1000)}ms"  # at least 1000: 0 would mean no limit
                await conn.execute("SELECT set_config('statement_timeout', %s, true)", (timeout,))
                await conn.execute(statement, params)
        except psycopg.errors.QueryCanceled:  # the window ended during the write: rolled back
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
            await self.handoff.done([work])
        except Exception as error:  # offered again after the wait; the store then holds it (M4)
            failures.labels("report", _reason(error)).inc()
            _log("report failed", work, reason=_reason(error))
            return
        _log("done", work)

    async def _failed(self, work: Work, step: str, reason: str) -> None:
        failures.labels(step, reason).inc()
        _log("failed", work, step=step, reason=reason)
        try:
            await self.handoff.failed([work], reason)  # offered again later (B6)
        except Exception as error:
            failures.labels("report", _reason(error)).inc()
            _log("report failed", work, reason=_reason(error))


def _log(what: str, work: Work, **fields: object) -> None:
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    log.info("%s: document_uid=%s resource_id=%s kind=%s%s", what, work.uid, work.resource_id,
             work.kind, extra)  # fmt: skip


WITHHELD = "[withheld: disputed]"


def _entry(content: dict[str, Any], created_at: str) -> tuple:
    """The Source Revision, its time, and `_texts` of a content object (content spec §3)."""
    return content["revision"]["source_revision_id"], created_at, *_texts(content)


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


def _reason(error: BaseException) -> str:
    return error.reason if isinstance(error, PlatformError) else type(error).__name__
