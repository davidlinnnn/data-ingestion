"""A minimal projection on the consumer SDK, the example of the projection owner guide (#301 §8).

ADR-0018 (2026-12-06) replaces the protocol this example follows, and the guide is withdrawn;
the examples of the new interface are `examples/per_document.py` and `examples/per_resource.py`.
It stays as the tested example of the protocol as built.

It keeps one Build of one projection, stores each Document's Canonical content as text in a
SQLite file, and meets every obligation of the protocol in its simplest form: it reads the
Change Feed, registers before it writes, confirms each write with a new `fact_version`, reports
its removals, sends heartbeats and repair views, and switches its Build to `serving` once it has
read the Documents its Sources hold. Everything it must still know after a crash is in the
SQLite file: the cursor, the last `fact_version` allocated, the switch sent, the unfinished
registrations and the facts not yet reported. One process runs it; it handles one event at a
time, so the work of one Document is serialised. It reports no attempts: those only feed the
platform's attention.

    sdk = ProjectionClient(url, credential, "retrieval")
    await MinimalProjection(sdk, "retrieval.db", build_id="b1").run()
"""

import asyncio
import hashlib
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from kp_sdk import PlatformError
from kp_sdk.projection import ProjectionClient

HEARTBEAT_S = 60  # below the pipeline's update_interval_s, or the Build loses liveness
PAGE = 1000  # the most facts, or view entries, one call carries

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS entry (   -- the store: what a query finds
    document_uid TEXT, resource_id TEXT, source_id TEXT NOT NULL,
    source_revision_id TEXT NOT NULL, canonical_revision_id TEXT NOT NULL,
    fact_version INTEGER NOT NULL, text TEXT NOT NULL,
    PRIMARY KEY (document_uid, resource_id));
CREATE TABLE IF NOT EXISTS registration (   -- registered, not yet written and confirmed
    document_uid TEXT, resource_id TEXT,
    source_revision_id TEXT NOT NULL, canonical_revision_id TEXT NOT NULL,
    fact_version INTEGER NOT NULL, PRIMARY KEY (document_uid, resource_id));
CREATE TABLE IF NOT EXISTS outbox (fact_version INTEGER PRIMARY KEY, fact TEXT NOT NULL);
"""


class MinimalProjection:
    def __init__(self, sdk: ProjectionClient, path: str, build_id: str) -> None:
        self.sdk, self.build_id = sdk, build_id
        self.db = sqlite3.connect(path, autocommit=False)  # each `with self.db` is one commit
        with self.db:
            self.db.executescript(SCHEMA)
        self.repair: dict[str, Any] | None = None  # the platform's last repair request

    async def run(self) -> None:
        await self.start()
        last_beat = 0.0
        while True:
            read = await self.step()
            if asyncio.get_running_loop().time() - last_beat > HEARTBEAT_S:
                await self.heartbeat()
                last_beat = asyncio.get_running_loop().time()
            if not read:
                await asyncio.sleep(1)

    async def start(self) -> None:
        """Compares the platform's Builds with this database, finishes what a crash left, reads
        every Document once if the feed has no cursor yet, then switches the Build to serving."""
        listed = (await self.sdk.builds()).get(self.build_id)
        if listed and listed["state"] == "retired":
            raise SystemExit(f"Build {self.build_id} is retired: start a new Build")
        lost = listed and (
            listed["fact_version"] > self._get("allocated", 0)
            or listed["switch_seq"] > self._get("switch_seq", 0)
        )
        if lost:  # the platform holds facts or a switch this database never recorded (§7.4)
            raise SystemExit(f"database lost writes of {self.build_id}: start a new Build")
        if not listed:
            self._note(await self.sdk.report_build(self.build_id, {"state": "building"}))
        await self._send_outbox()
        for uid, resource_id in self.db.execute(
            "SELECT document_uid, resource_id FROM registration"
        ):
            await self._abandon(uid, resource_id)  # the crash cut its write short
        if self._get("cursor") is None:
            await self.bootstrap()
        if not listed or listed["state"] != "serving":
            await self.switch()

    async def bootstrap(self) -> None:
        """Fixes the feed position first, then reads every Document: those the Sources list and
        those this store holds that they no longer list (DR A4, R-a)."""
        head = (await self.sdk.feed(None))["next_cursor"]
        stored = dict(self.db.execute("SELECT document_uid, source_id FROM entry"))
        for source_id in await self.sdk.sources():
            for uid in await self.reconcile_source(source_id):
                stored.pop(uid, None)
        for uid, source_id in stored.items():
            await self.reconcile(uid, source_id)
        with self.db:
            self._put("cursor", head)

    async def switch(self) -> None:
        """Sends a repair view, then switches this Build to serving after the one that serves."""
        await self.send_view()
        builds = await self.sdk.builds()
        serving = [b for b, s in builds.items() if s["state"] == "serving" and b != self.build_id]
        seq = max([s["switch_seq"] for s in builds.values()] + [0]) + 1
        with self.db:  # recorded before it is sent (spec §7.4)
            self._put("switch_seq", seq)
        report = {
            "state": "serving",
            "switch_seq": seq,
            "replaces": serving[0] if serving else None,
            "feed_position": self._get("cursor"),
            "approval_ref": None,  # a production method change needs the owner's approval
            "evidence_ref": None,
        }
        self._note(await self.sdk.report_build(self.build_id, report))

    async def step(self) -> bool:
        """Reads one page of the feed, reconciles each event, then reports the position."""
        try:
            page = await self.sdk.feed(self._get("cursor"))
        except PlatformError as error:
            if error.reason != "CURSOR_EXPIRED":
                raise
            await self.bootstrap()  # beyond the feed's retention: read everything again
            return True
        for event in page["events"]:
            if event.get("document_uid"):  # every kind with a Document, known or not
                await self.reconcile(event["document_uid"], event["source_id"], event["position"])
            elif event["kind"] == "source_profile_changed":
                await self.reconcile_source(event["source_id"])
        with self.db:  # only after each event's effect is durable
            self._put("cursor", page["next_cursor"])
        try:  # after every read, an empty one too: only this report sees a restored feed
            await self.sdk.report_cursor(page["next_cursor"])
        except PlatformError as error:
            if error.status == 400:  # ahead of the feed: the platform's database was restored
                raise SystemExit("cursor ahead of the feed: wait for a rewind") from None
            if error.reason != "CURSOR_BACKWARDS":  # the platform keeps its own; ours goes on
                raise
        return bool(page["events"])

    async def reconcile(self, uid: str, source_id: str, at_least: str | None = None) -> None:
        """Brings the store to the Document's current state, whatever the event said."""
        state = await self.sdk.document_state(uid, at_least)  # None: the platform never had it
        listed = self._lists(await self.sdk.source_profile(source_id))
        resource_id = state["resource_id"] if state else None
        current = state["current"] if state and state["status"] == "active" and listed else None
        held = list(self.db.execute("SELECT resource_id FROM entry WHERE document_uid = ?", (uid,)))
        for (held_in,) in held:
            if current is None or held_in != resource_id:  # gone, or moved to another Resource
                self._remove(uid, held_in)
        if current is None or resource_id is None:
            return await self._send_outbox()
        crv = current["canonical_revision_id"]
        if self._stored(uid, resource_id) == crv:
            return await self._send_outbox()
        fact = self._register_locally(uid, resource_id, current)
        try:
            self._note(await self.sdk.register(self.build_id, [fact]))
        except PlatformError as error:
            if error.reason not in ("SUPERSEDED", "FENCED"):
                raise
            return await self._abandon(uid, resource_id)  # a later event brings it back
        try:
            content = await self.sdk.content(uid, crv)
        except PlatformError as error:
            if not 400 <= error.status < 500 and error.reason != "CONTENT_MISSING":
                raise  # the platform's outage: the event is read again
            # Deleted or purged since, or lost by storage: the next event brings it back (§5.9).
            return await self._abandon(uid, resource_id)
        text = "\n\n".join(block["markdown"] for block in json.loads(content.body)["blocks"])
        with self.db:
            version = self._allocate()
            self.db.execute(
                "INSERT OR REPLACE INTO entry VALUES (?, ?, ?, ?, ?, ?, ?)",
                (uid, resource_id, source_id, fact["source_revision_id"], crv, version,
                 text),
            )  # fmt: skip
            self.db.execute(
                "DELETE FROM registration WHERE document_uid = ? AND resource_id = ?",
                (uid, resource_id),
            )
            self._enqueue(fact | {"fact_version": version, "state": "included"})
        await self._send_outbox()

    async def reconcile_source(self, source_id: str) -> list[str]:
        """Reads each Document of the Source when the Knowledge Profile holds this projection,
        removes them when it does not, then reports the backfill done. Returns the uids."""
        profile = await self.sdk.source_profile(source_id)
        on = self._lists(profile)
        uids, after = [], None
        while on:
            page = await self.sdk.source_documents(source_id, after)
            uids += page["document_uids"]
            if not (after := page["next_after"]):
                break
        for uid in uids:
            await self.reconcile(uid, source_id)
        if not on:
            for uid, resource_id in list(
                self.db.execute(
                    "SELECT document_uid, resource_id FROM entry WHERE source_id = ?", (source_id,)
                )
            ):
                self._remove(uid, resource_id)
            await self._send_outbox()
        if profile is not None:
            await self.sdk.report_backfill(source_id, profile["profile_seq"])
        return uids

    def lookup(self, uid: str) -> str | None:
        """The query side, reduced to one Document's text."""
        row = self.db.execute("SELECT text FROM entry WHERE document_uid = ?", (uid,)).fetchone()
        return row and row[0]

    async def heartbeat(self) -> None:
        """Count and digest over the store plus the unfinished registrations (spec §7.4)."""
        keys = {(e["document_uid"], e["resource_id"]): e for e in self._view_entries()}
        digest = 0  # a key with both counts once, as its registration (listed after its entry)
        for e in keys.values():
            joined = "\x1f".join((e["document_uid"], e["resource_id"], e["canonical_revision_id"]))
            digest ^= int.from_bytes(hashlib.sha256(joined.encode()).digest())
        hexdigest = f"{digest:064x}"
        self._note(await self.sdk.heartbeat(self.build_id, len(keys), hexdigest))
        if self.repair:
            await self.send_view()

    async def send_view(self) -> None:
        """The whole Build captured in one transaction, then sent page by page."""
        for _ in range(3):
            with self.db:  # one snapshot: the watermark and the entries agree
                watermark, entries = self._get("allocated", 0), self._view_entries()
            pages = [entries[i : i + PAGE] for i in range(0, len(entries), PAGE)] or [[]]
            head = {"captured_at": _now(), "watermark": watermark, "pages": len(pages)}
            view_id = uuid.uuid4().hex
            try:
                for number, chunk in enumerate(pages, 1):
                    body = head | {"entries": chunk}
                    self._note(await self.sdk.repair_page(self.build_id, view_id, number, body))
                return
            except PlatformError as error:
                if error.reason != "VIEW_DISCARDED" or error.metadata.get("reason") == "superseded":
                    raise
        raise RuntimeError("repair views keep being discarded")

    def _register_locally(self, uid: str, resource_id: str, current: dict) -> dict[str, Any]:
        with self.db:
            version = self._allocate()
            fact = {
                "document_uid": uid,
                "resource_id": resource_id,
                "source_revision_id": current["source_revision_id"],
                "canonical_revision_id": current["canonical_revision_id"],
                "fact_version": version,
                "issued_at": _now(),
            }
            self.db.execute(
                "INSERT OR REPLACE INTO registration VALUES (?, ?, ?, ?, ?)",
                (uid, resource_id, fact["source_revision_id"], fact["canonical_revision_id"],
                 version),
            )  # fmt: skip
        return fact

    async def _abandon(self, uid: str, resource_id: str) -> None:
        """Ends a registration that will not be written: reports what the store holds."""
        with self.db:
            last = self._last_revisions(uid, resource_id)
            self.db.execute(
                "DELETE FROM registration WHERE document_uid = ? AND resource_id = ?",
                (uid, resource_id),
            )
            row = self.db.execute(
                "SELECT source_revision_id, canonical_revision_id FROM entry"
                " WHERE document_uid = ? AND resource_id = ?",
                (uid, resource_id),
            ).fetchone()
            version = self._allocate()
            if row:
                self.db.execute(
                    "UPDATE entry SET fact_version = ? WHERE document_uid = ? AND resource_id = ?",
                    (version, uid, resource_id),
                )
            srv, crv = row or last
            self._enqueue(
                {"document_uid": uid, "resource_id": resource_id, "source_revision_id": srv,
                 "canonical_revision_id": crv, "fact_version": version, "issued_at": _now(),
                 "state": "included" if row else "removed"}
            )  # fmt: skip
        await self._send_outbox()

    def _remove(self, uid: str, resource_id: str) -> None:
        with self.db:
            srv, crv = self._last_revisions(uid, resource_id)
            self.db.execute(
                "DELETE FROM entry WHERE document_uid = ? AND resource_id = ?", (uid, resource_id)
            )
            self._enqueue(
                {"document_uid": uid, "resource_id": resource_id, "source_revision_id": srv,
                 "canonical_revision_id": crv, "fact_version": self._allocate(),
                 "issued_at": _now(), "state": "removed"}
            )  # fmt: skip

    def _last_revisions(self, uid: str, resource_id: str) -> tuple[str, str]:
        """The revisions a removed fact names: the entry's, else the registration's."""
        for table in ("entry", "registration"):
            row = self.db.execute(
                f"SELECT source_revision_id, canonical_revision_id FROM {table}"
                " WHERE document_uid = ? AND resource_id = ?",
                (uid, resource_id),
            ).fetchone()
            if row:
                return row
        raise LookupError(f"neither an entry nor a registration of {uid} in {resource_id}")

    async def _send_outbox(self) -> None:
        """Reports the facts not yet taken, oldest first; each is safe to resend."""
        rows = list(self.db.execute("SELECT fact_version, fact FROM outbox ORDER BY 1"))
        for i in range(0, len(rows), PAGE):
            chunk = rows[i : i + PAGE]
            answer = await self.sdk.report_facts(self.build_id, [json.loads(f) for _, f in chunk])
            self._note(answer)  # a fenced fact is not sent again: the repair covers it
            with self.db:
                self.db.executemany(
                    "DELETE FROM outbox WHERE fact_version = ?", [(v,) for v, _ in chunk]
                )

    def _lists(self, profile: dict[str, Any] | None) -> bool:
        """Whether the Source's Knowledge Profile holds this projection."""
        return profile is not None and self.sdk.projection in profile["projections"]

    def _note(self, answer: dict[str, Any]) -> None:
        self.repair = answer.get("repair_requested")

    def _view_entries(self) -> list[dict[str, Any]]:
        """Store entries as `included`, then unfinished registrations as `pending`: a key with
        both is listed both ways (spec §7.4)."""
        rows = self.db.execute(
            "SELECT document_uid, resource_id, 'included', source_revision_id,"
            " canonical_revision_id, fact_version FROM entry"
            " UNION ALL SELECT document_uid, resource_id, 'pending', source_revision_id,"
            " canonical_revision_id, fact_version FROM registration ORDER BY 1, 2, 3"
        )
        names = ("document_uid", "resource_id", "state", "source_revision_id",
                 "canonical_revision_id", "fact_version")  # fmt: skip
        return [dict(zip(names, row, strict=True)) for row in rows]

    def _stored(self, uid: str, resource_id: str) -> str | None:
        row = self.db.execute(
            "SELECT canonical_revision_id FROM entry WHERE document_uid = ? AND resource_id = ?",
            (uid, resource_id),
        ).fetchone()
        return row and row[0]

    def _allocate(self) -> int:
        """The next fact_version; the caller's transaction records what it is for."""
        version = int(self._get("allocated", 0)) + 1
        self._put("allocated", version)
        return version

    def _enqueue(self, fact: dict[str, Any]) -> None:
        self.db.execute(
            "INSERT INTO outbox VALUES (?, ?)", (fact["fact_version"], json.dumps(fact))
        )

    def _get(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def _put(self, key: str, value: Any) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, json.dumps(value)))


def _now() -> str:
    return datetime.now(UTC).isoformat()
