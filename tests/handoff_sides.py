"""One fixture, two platforms (#413): a test of `Handoff` gets `handoff`, either the in-memory
`FakePlatform` or `HandoffClient` against the real api (in-process, over ASGI, on a fresh
PostgreSQL database), and `source`, a driver that plays the Source's and the platform's changes
on that side. `clock` moves the time of both: the fake reads it, and on the api side it stands in
for `datetime.now` in the api's routes and in the raises of Canonical Acceptance and Source
Deletion, from the real time at the test's start.

The api side mints its own revision IDs, so the driver names each revision by the test's label
(`crv-1`) and `owed` maps them back. Its rebind and its return to an earlier revision (A→B→A)
change the Document by hand in a transaction that locks it, as the raise sites do: #205 builds
the rebind, and no code path makes an older revision current again. What a Source sees is #414's
on the api side: `shows` checks the fake's row only."""

import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from psycopg import AsyncConnection, sql
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

import kp_admission.api
import kp_admission.deletion
import kp_admission.requests
from kp_admission import deletion, feed
from kp_admission.api import app
from kp_admission.batches import Intake
from kp_admission.handoff import raise_document
from kp_admission.registration import Pipeline
from kp_admission.requests import Candidate, record_outcome
from kp_admission.storage import FakeObjectStore
from kp_sdk.fake_platform import FakePlatform, Row
from kp_sdk.handoff import Kind, Work
from kp_sdk.handoff_client import HandoffClient
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.conftest import fresh_database, postgres  # noqa: F401 (a fixture)
from tests.admission.support import FILES, newer, request

WAIT, REMOVAL_WAIT, WINDOW = 600, 120, 60  # the projection's registered values, seconds
RETRY = 30  # the first interval after a failure, the platform's (§7.4 Reports)
PROJECTION, CREDENTIAL = "retrieval", "retrieval-credential-413"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


Owed = tuple[str, Kind, str | None]


class FakeSource:
    """The driver of `FakePlatform`: its revision IDs are the labels."""

    def __init__(self, fake: FakePlatform) -> None:
        self.fake = fake

    async def publish(
        self, uid: str, resource_id: str, revision: str, body: bytes, first_fill: bool = False
    ) -> None:
        self.fake.publish(uid, resource_id, revision, body, first_fill=first_fill)

    async def delete(self, uid: str) -> None:
        self.fake.delete(uid)

    def label(self, canonical_revision_id: str | None) -> str | None:
        return canonical_revision_id

    async def redo_all(self) -> None:
        self.fake.redo_all()

    async def restored(self) -> None:
        self.fake.restored()

    def owed(self, works: Sequence[Work]) -> list[Owed]:
        return [(w.uid, w.kind, self.label(w.canonical_revision_id)) for w in works]

    def shows(self, uid: str, resource_id: str, row: Row | str) -> bool:
        """The row the Source sees, or its state."""
        seen = self.fake.status(uid, resource_id)
        return (seen.state if isinstance(row, str) else seen) == row


class ApiSource(FakeSource):
    """The driver of the real api: Documents of Source s1, whose Knowledge Profile names the
    projection, accepted with `body` as their content object."""

    def __init__(self, conn: AsyncConnection, store: FakeObjectStore, now) -> None:
        self.conn, self.store, self.now = conn, store, now
        self.labels: dict[str, str] = {}  # canonical_revision_id: label
        self.accepted: dict[str, dict[str, str]] = {}  # uid: {label: canonical_revision_id}
        self.resources: dict[str, str] = {}

    async def publish(
        self, uid: str, resource_id: str, revision: str, body: bytes, first_fill: bool = False
    ) -> None:
        if uid not in self.resources:
            srv = await self._create(uid, resource_id)
        else:
            if resource_id != self.resources[uid]:
                await self._change(uid, "resource_id", resource_id)
            if revision in self.accepted[uid]:  # A→B→A
                await self._change(
                    uid, "current_canonical_revision_id", self.accepted[uid][revision]
                )
                return
            srv = await newer(self.conn, uid)
        initiator = "platform" if first_fill else "source"  # a platform refresh is offered as bulk
        request_id, _ = await request(self.conn, uid, srv, initiator=initiator)
        crv = "crv_" + request_id.removeprefix("req_")
        key = f"documents/{uid}/revisions/{crv}.json"
        self.store.keys.add(key)
        self.store.content[key] = body
        candidate = Candidate(ref=key, sha256=hashlib.sha256(body).hexdigest(), size=len(body))
        assert await record_outcome(self.conn, request_id, "succeeded", None, None, candidate)
        self.labels[crv] = revision
        self.accepted[uid][revision] = crv

    async def delete(self, uid: str) -> None:
        assert await deletion.delete(
            self.conn, tenant_id="t1", source_id="s1", document_id=f"papers/{uid}", trace_id="t"
        )

    def label(self, canonical_revision_id: str | None) -> str | None:
        return canonical_revision_id and self.labels[canonical_revision_id]

    async def redo_all(self) -> None:
        pytest.skip("#412 declarations not merged")

    async def restored(self) -> None:
        pytest.skip("#412 declarations not merged")

    def shows(self, uid: str, resource_id: str, row: Row | str) -> bool:
        return True  # the rows read from the records are #414's

    async def _create(self, uid: str, resource_id: str) -> str:
        srv = f"srv_{uuid.uuid4().hex[:12]}"
        await self.conn.execute(
            "INSERT INTO document (document_uid, tenant_id, source_id, document_id, resource_id)"
            " VALUES (%s, 't1', 's1', %s, %s)",
            (uid, f"papers/{uid}", resource_id),
        )
        await self.conn.execute(
            "INSERT INTO source_revision (source_revision_id, tenant_id, document_uid,"
            " source_version, files, sequence) VALUES (%s, 't1', %s, '1', %s, 1)",
            (srv, uid, Jsonb(FILES)),
        )
        self.resources[uid], self.accepted[uid] = resource_id, {}
        return srv

    async def _change(self, uid: str, column: str, value: str) -> None:
        async with self.conn.transaction():
            await self.conn.execute(
                "SELECT 1 FROM document WHERE document_uid = %s FOR UPDATE", (uid,)
            )
            update = sql.SQL("UPDATE document SET {} = %s WHERE document_uid = %s")
            await self.conn.execute(update.format(sql.Identifier(column)), (value, uid))
            await raise_document(self.conn, uid, self.now())
        if column == "resource_id":
            self.resources[uid] = value


def registration(name: str = PROJECTION) -> Pipeline:
    return Pipeline(
        pipeline_id=f"kp-{name}",
        track=name,
        stages=["index"],
        start_deadline_s=600,
        update_interval_s=600,
        wait_s=WAIT,
        removal_wait_s=REMOVAL_WAIT,
        write_window_s=WINDOW,
    )


def digest(credential: str) -> str:
    return hashlib.sha256(credential.encode()).hexdigest()


@pytest.fixture(params=["fake", pytest.param("api", marks=pytest.mark.docker)])
async def side(request, clock, monkeypatch):
    if request.param == "fake":
        fake = FakePlatform(wait=WAIT, removal_wait=REMOVAL_WAIT, write_within=WINDOW, now=clock)
        yield fake, FakeSource(fake)
        return
    start = datetime.now(UTC)

    def now() -> datetime:
        return start + timedelta(seconds=clock.now)

    class Moved(datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return now()

    for module in (kp_admission.api, kp_admission.requests, kp_admission.deletion):
        monkeypatch.setattr(module, "datetime", Moved)
    dsn = await fresh_database(request.getfixturevalue("postgres"))
    store = FakeObjectStore()
    async with (
        AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool,
        await AsyncConnection.connect(dsn, autocommit=True) as conn,
    ):
        await feed.set_profile(conn, tenant_id="t1", source_id="s1", projections=[PROJECTION])
        application = app(
            FakeAuthorizer(),
            {digest(CREDENTIAL): PROJECTION},
            {},
            pool,
            Intake(store),
            pipelines={digest(CREDENTIAL): registration()},
        )
        client = HandoffClient(
            "http://api", CREDENTIAL, PROJECTION, transport=httpx.ASGITransport(application)
        )
        yield client, ApiSource(conn, store, now)
        await client.aclose()


@pytest.fixture
def handoff(side):
    return side[0]


@pytest.fixture
def source(side):
    return side[1]
