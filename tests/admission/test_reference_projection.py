"""The reference projection (#127, #414) end to end: the real api with a real admission database,
its content reads answered from an in-process object store, and the projection on its own
database, connected over HTTP by `kp_sdk.handoff_client.HandoffClient`. Canonical Acceptance comes
from a successful report with a candidate (#251); each test drives the puller step by step."""

import asyncio
import dataclasses
import hashlib
import json
import logging
import os
import signal
import socket
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest
import uvicorn
from prometheus_client import REGISTRY, generate_latest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import namedtuple_row
from psycopg_pool import AsyncConnectionPool

from kp_admission import deletion, handoff_declare, knowledge_profile
from kp_admission.api import app
from kp_admission.batches import Intake
from kp_admission.requests import Candidate, record_outcome
from kp_admission.storage import FakeObjectStore
from kp_reference_projection import SCHEMA, cli, projection
from kp_reference_projection.projection import Projection
from kp_sdk.handoff import Confirmation
from kp_sdk.handoff_client import HandoffClient
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import RETRIEVAL, credential, digest, document, revised

pytestmark = pytest.mark.docker

CREDENTIAL = "retrieval-credential"
Hook = Callable[[httpx.Request], Awaitable[httpx.Response | None]]


class Platform(httpx.AsyncBaseTransport):
    """The real api in process, its content reads answered from `objects`. `hooks` run before each
    request, and the first answer one returns replaces the platform's; `sent` keeps the
    requests."""

    def __init__(self, application, objects: FakeObjectStore) -> None:
        self.asgi = httpx.ASGITransport(application)
        self.objects = objects
        self.hooks: list[Hook] = []
        self.sent: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.sent.append(request)
        for hook in list(self.hooks):
            if (answer := await hook(request)) is not None:
                return answer
        return await self.asgi.handle_async_request(request)

    def reads(self, crv: str) -> int:
        return sum(1 for r in self.sent if r.url.path.endswith(f"/revisions/{crv}"))

    def reports(self, outcome: str) -> list[dict[str, Any]]:
        return [
            item
            for r in self.sent
            if r.url.path == "/handoff/v1/reports"
            for item in json.loads(r.content)["items"]
            if item["outcome"] == outcome
        ]


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as connections:
        yield connections


async def new_database(postgres: str) -> str:
    name = f"projection_{uuid.uuid4().hex[:12]}"
    async with await psycopg.AsyncConnection.connect(postgres, autocommit=True) as conn:
        await conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    return make_conninfo(postgres, dbname=name)


@pytest.fixture
async def store(postgres):
    """The projection's own database, on the same server, holding its SCHEMA."""
    url = await new_database(postgres)
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(SCHEMA)
    async with AsyncConnectionPool(url, kwargs={"autocommit": True}) as connections:
        yield connections


@pytest.fixture
def authorizer() -> FakeAuthorizer:
    return FakeAuthorizer(resource_ids=("s1/hr-all",))


def application(pool, objects: FakeObjectStore, authorizer: FakeAuthorizer):
    """The api with the projection's credential, for its content reads and its handoff, and
    Source s1's."""
    return app(
        authorizer,
        {digest(CREDENTIAL): RETRIEVAL.track},
        {digest("s1"): credential("s1")},
        pool,
        Intake(objects),
        pipelines={digest(CREDENTIAL): RETRIEVAL},
    )


@pytest.fixture
def platform(pool, authorizer) -> Platform:
    objects = FakeObjectStore()
    return Platform(application(pool, objects, authorizer), objects)


@pytest.fixture
async def handoff(platform):
    async with HandoffClient(
        "http://api", CREDENTIAL, RETRIEVAL.track, transport=platform
    ) as client:
        yield client


@pytest.fixture
async def reader(conn, handoff, store) -> Projection:
    """The puller, for Source s1, whose Knowledge Profile names the projection."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=[RETRIEVAL.track]
    )
    return Projection(handoff, store)


async def settle(p: Projection) -> None:
    """Pulls until nothing is offered: a failed Document waits out its retry interval."""
    while await p.step():
        pass


def content(srv: str, crv: str, blocks: list[str], **fields: Any) -> dict[str, Any]:
    """A Canonical content object (content spec §3) of text blocks."""
    return {
        "revision": {"canonical_revision_id": crv, "source_revision_id": srv},
        "blocks": [
            {"ref": f"#/texts/{i}", "kind": "text", "markdown": md} for i, md in enumerate(blocks)
        ],
    } | fields


async def accepted(conn, platform: Platform, uid: str, srv: str, crv: str, body: dict) -> None:
    """Canonical Acceptance (#251) of a run of `srv` whose Canonical Revision `crv` holds `body`,
    stored where the content read finds it."""
    request_id = "req_" + crv.removeprefix("crv_")
    data = json.dumps(body).encode()
    key = f"documents/{uid}/revisions/{crv}.json"
    platform.objects.keys.add(key)
    platform.objects.content[key] = data
    await conn.execute(
        "INSERT INTO request (request_id, tenant_id, kind, document_uid, source_revision_id, state,"
        " initiator, priority, adopted_version, adoption_sequence, trace_id) VALUES"
        " (%s, 't1', 'process', %s, %s, 'processing', 'source', 'normal', 'paper-pdf@1', 7, 't')",
        (request_id, uid, srv),
    )
    candidate = Candidate(ref=key, sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    assert await record_outcome(conn, request_id, "succeeded", None, None, candidate)


async def published(
    conn, platform: Platform, document_id: str = "A", blocks: list[str] | None = None, **fields
) -> tuple[str, str, str]:
    """Document `document_id` of Source s1 accepted with its first revision: (uid, srv, crv)."""
    uid, srv = await document(conn, document_id, **fields)
    crv = f"crv_{document_id.lower()}1"
    await accepted(conn, platform, uid, srv, crv, content(srv, crv, blocks or [f"# {document_id}"]))
    return uid, srv, crv


async def view(platform: Platform, document_id: str = "A") -> dict[str, Any]:
    async with httpx.AsyncClient(
        transport=platform.asgi, base_url="http://api", headers={"authorization": "Bearer s1"}
    ) as source:
        return (await source.get(f"/v1/documents/{document_id}/status")).json()


async def readiness(platform: Platform, document_id: str = "A") -> str:
    return (await view(platform, document_id))["readiness"]


async def entries(store) -> list[tuple]:
    """The store's rows: (document_uid, resource_id, canonical_revision_id, markdown), named."""
    async with store.connection() as conn:
        rows = await conn.cursor(row_factory=namedtuple_row).execute(
            "SELECT document_uid, resource_id, canonical_revision_id, markdown FROM entry"
            " ORDER BY document_uid, resource_id"
        )
        return await rows.fetchall()


async def record(conn, uid: str) -> tuple:
    """The Document's record: (acknowledged_seq, last_end, reason), named."""
    cursor = conn.cursor(row_factory=namedtuple_row)
    row = await (
        await cursor.execute(
            "SELECT acknowledged_seq, last_end, last_error->>'reason' AS reason"
            " FROM handoff_record WHERE document_uid = %s",
            (uid,),
        )
    ).fetchone()
    assert row is not None
    return row


async def enforce(conn) -> dict[str, int]:
    return await deletion.enforce(conn, datetime.now(UTC), restore=0)


async def delete(conn, document_id: str = "A") -> None:
    await deletion.delete(
        conn, tenant_id="t1", source_id="s1", document_id=document_id, trace_id="t"
    )


def sample(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def window(platform: Platform, seconds: int) -> Hook:
    """The platform's `write` answers carry `seconds` left in the write window."""

    async def answer(request: httpx.Request) -> httpx.Response | None:
        if request.url.path != "/handoff/v1/confirmations":
            return None
        answered = await platform.asgi.handle_async_request(request)
        body = json.loads(await answered.aread())
        for a in body["answers"]:
            if a["answer"] == "write":
                a["write_within_s"] = seconds
        return httpx.Response(answered.status_code, json=body)

    return answer


def clocked(reader: Projection, *left: float) -> None:
    """Each confirmation's `time_left()` reads `left` in turn, its last value from then on: the
    confirmation's own clock, not a sleep."""
    confirm = reader.handoff.confirm

    async def confirmed(works):
        answers = await confirm(works)
        return [dataclasses.replace(c, _clock=readings(c, left)) for c in answers]

    reader.handoff.confirm = confirmed  # type: ignore[method-assign]


def readings(confirmation: Confirmation, left: tuple[float, ...]) -> Callable[[], float]:
    values = iter(left)
    last = [left[-1]]

    def clock() -> float:
        last[0] = next(values, last[0])
        return confirmation._ends - last[0]

    return clock


def refusing(platform: Platform, reason: str) -> Hook:
    """The platform refuses every report it is sent, for `reason`."""

    async def answer(request: httpx.Request) -> httpx.Response | None:
        if request.url.path != "/handoff/v1/reports":
            return None
        items = json.loads(request.content)["items"]
        return httpx.Response(200, json={"results": [{"result": "refused", "reason": reason}
                                                     for _ in items]})  # fmt: skip

    return answer


async def test_an_accepted_document_is_written_acknowledged_and_ready(
    conn, platform, store, reader
):
    uid, _, crv = await published(conn, platform, blocks=["# Travel", "Rules for trips."])
    before = await readiness(platform)

    await settle(reader)

    assert (before, await readiness(platform)) == ("canonical_ready", "ready")
    assert await entries(store) == [(uid, "s1/hr-all", crv, "# Travel\n\nRules for trips.")]
    assert (await record(conn, uid))[1] == "done"


async def test_a_new_revision_reads_ready_stale_until_its_write_is_acknowledged(
    conn, platform, store, reader
):
    uid, _, _ = await published(conn, platform)
    await settle(reader)
    ready = await view(platform)
    await revised(conn, uid, "srv_2")
    await accepted(conn, platform, uid, "srv_2", "crv_a2", content("srv_2", "crv_a2", ["# A2"]))
    stale = await view(platform)
    during: list[str] = []

    async def look(request: httpx.Request) -> None:
        if request.url.path == "/handoff/v1/reports":  # written, not yet acknowledged
            during.append(await readiness(platform))

    platform.hooks.append(look)
    await settle(reader)
    written = await view(platform)

    assert [v["readiness"] for v in (ready, stale, written)] == ["ready", "ready_stale", "ready"]
    assert during == ["ready_stale"]
    assert ready["since"] < stale["since"] < written["since"]
    assert await entries(store) == [(uid, "s1/hr-all", "crv_a2", "# A2")]


async def test_a_deletion_is_judged_only_once_its_removal_is_confirmed_cleared_and_acknowledged(
    conn, platform, store, reader
):
    uid, _, _ = await published(conn, platform)
    await settle(reader)
    await delete(conn)
    before = await enforce(conn)
    during: list = []

    async def look(request: httpx.Request) -> None:
        if request.url.path == "/handoff/v1/reports":  # confirmed and cleared, not acknowledged
            during.extend([await entries(store), await enforce(conn)])

    platform.hooks.append(look)
    await settle(reader)

    assert before == {"held": 1}
    assert during == [[], {"held": 1}]
    assert await enforce(conn) == {"enforced": 1}
    assert (await view(platform))["readiness"] == "deleted"


async def test_a_reset_keeps_a_judged_deletion_and_readiness_and_holds_an_unjudged_one(
    conn, platform, store, reader
):
    """X deleted and judged; Y ready; Z deleted and its removal acknowledged, not yet judged.
    After a Reset (G1, F5): X stays judged, Y's readiness and since are unchanged, Z waits for
    its removal to be acknowledged again. Y's store holds its revision: no content read again."""
    x, _, _ = await published(conn, platform, "X")
    await published(conn, platform, "Y")
    z, _, _ = await published(conn, platform, "Z")
    await settle(reader)
    await delete(conn, "X")
    await settle(reader)
    assert await enforce(conn) == {"enforced": 1}
    await delete(conn, "Z")
    await settle(reader)
    y_before = await view(platform, "Y")

    await reader.start(1)
    after_reset = await enforce(conn)
    y_after = await view(platform, "Y")
    await settle(reader)

    assert after_reset == {"held": 1}  # Z, by the reset
    assert (y_after["readiness"], y_after["since"]) == ("ready", y_before["since"])
    assert await enforce(conn) == {"enforced": 1}
    judged = "SELECT document_uid FROM request WHERE kind = 'delete' AND state = 'enforced'"
    assert sorted(u for (u,) in await (await conn.execute(judged)).fetchall()) == sorted([x, z])
    assert platform.reads("crv_y1") == 1
    assert (await reader.handoff.get_summary()).reset_pending == 0


async def test_an_offer_the_store_holds_confirmed_as_discard_reports_nothing(
    conn, platform, store, reader
):
    """The store already holds the offered revision: it still confirms, and on `discard` it
    reports nothing."""
    await published(conn, platform)
    await settle(reader)
    await reader.start(1)  # every acknowledgement void: offered again as bulk
    dones = len(platform.reports("done"))
    deleted: list[bool] = []

    async def delete_first(request: httpx.Request) -> None:
        if request.url.path == "/handoff/v1/confirmations" and not deleted:
            deleted.append(True)
            await delete(conn)  # between the take and the confirmation

    platform.hooks.append(delete_first)
    assert await reader.step() == 1

    assert deleted and len(platform.reports("done")) == dones
    assert platform.reports("failed") == []


async def test_a_write_whose_time_ran_out_writes_nothing_and_is_not_acknowledged(
    conn, platform, store, reader
):
    """The platform answered `write` with 1 second left: by the time the store's transaction
    opens, less is left."""
    uid, _, _ = await published(conn, platform)
    platform.hooks.append(window(platform, 1))
    failed = sample("kp_projection_failures_total", step="write", reason="WRITE_WINDOW_PASSED")

    await settle(reader)

    assert await entries(store) == []
    assert platform.reports("done") == []
    assert await record(conn, uid) == (None, "failed", "WRITE_WINDOW_PASSED")
    assert await readiness(platform) == "canonical_ready"
    counted = sample("kp_projection_failures_total", step="write", reason="WRITE_WINDOW_PASSED")
    assert counted - failed == 1


async def test_a_removal_whose_time_ran_out_clears_nothing_and_its_deletion_stays_held(
    conn, platform, store, reader
):
    uid, _, crv = await published(conn, platform)
    await settle(reader)
    await delete(conn)
    platform.hooks.append(window(platform, 1))

    await settle(reader)

    assert await entries(store) == [(uid, "s1/hr-all", crv, "# A")]
    assert len(platform.reports("done")) == 1  # the write's
    assert (await record(conn, uid))[1:] == ("failed", "WRITE_WINDOW_PASSED")
    assert await enforce(conn) == {"held": 1}


async def test_a_write_that_cannot_land_in_its_window_is_rolled_back(conn, platform, store, reader):
    """The window's time is the write's statement timeout: a write held up past it lands
    nothing. A second connection takes the entry's row lock once the write is confirmed."""
    uid, _, crv = await published(conn, platform)
    await settle(reader)
    await revised(conn, uid, "srv_2")
    await accepted(conn, platform, uid, "srv_2", "crv_a2", content("srv_2", "crv_a2", ["# A2"]))
    confirmed = window(platform, 2)
    locker = await psycopg.AsyncConnection.connect(store.conninfo)  # not autocommit: holds it

    async def lock_then_confirm(request: httpx.Request) -> httpx.Response | None:
        answer = await confirmed(request)
        if answer is not None:
            await locker.execute("SELECT 1 FROM entry FOR UPDATE")
        return answer

    platform.hooks.append(lock_then_confirm)
    try:
        async with asyncio.timeout(10):  # with no timeout the write would wait for ever
            await settle(reader)
    finally:
        await locker.close()

    assert await entries(store) == [(uid, "s1/hr-all", crv, "# A")]
    assert len(platform.reports("done")) == 1
    assert (await record(conn, uid))[1:] == ("failed", "WRITE_WINDOW_PASSED")


@pytest.mark.parametrize(
    ("status", "reason"), [(503, "CONTENT_MISSING"), (410, "DOCUMENT_DELETED")]
)
async def test_a_content_read_that_fails_is_reported_failed_with_its_own_reason(
    conn, platform, store, reader, status, reason
):
    """G2, §7.4 Reports (#433): `failed` with the read's own reason."""
    uid, _, crv = await published(conn, platform)
    error = {"code": status, "status": "X", "message": "m", "details": [{"reason": reason}]}

    async def refuse(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith(f"/revisions/{crv}"):
            return httpx.Response(status, headers={"retry-after": "0"}, json={"error": error})
        return None

    platform.hooks.append(refuse)
    await settle(reader)

    assert await entries(store) == []
    assert await record(conn, uid) == (None, "failed", reason)
    assert [r for r in platform.sent if r.url.path == "/handoff/v1/confirmations"] == []


async def test_a_done_whose_call_fails_is_not_reported_failed(conn, platform, store, reader):
    """Only the work up to the store write is reported `failed`: a write that landed is left for
    the platform to offer again."""
    uid, _, crv = await published(conn, platform)

    async def lose(request: httpx.Request) -> httpx.Response | None:
        if request.url.path == "/handoff/v1/reports":
            return httpx.Response(500, headers={"retry-after": "0"})
        return None

    platform.hooks.append(lose)
    lost = sample("kp_projection_failures_total", step="report", reason="UNKNOWN")
    await settle(reader)

    assert await entries(store) == [(uid, "s1/hr-all", crv, "# A")]
    assert platform.reports("failed") == []
    assert sample("kp_projection_failures_total", step="report", reason="UNKNOWN") > lost
    assert (await record(conn, uid))[0] is None


async def test_an_offer_kept_by_a_later_revision_is_written_and_the_later_one_follows(
    conn, platform, store, reader
):
    """§7.4 Kept offers (#520): a later revision accepted before the confirm no longer discards
    the round in hand."""
    uid, _, crv = await published(conn, platform)
    moved = asyncio.Event()

    async def overtake(request: httpx.Request) -> None:
        if request.url.path.endswith(f"/revisions/{crv}") and not moved.is_set():
            moved.set()  # a newer revision is accepted between the content read and confirm
            await revised(conn, uid, "srv_2")
            body = content("srv_2", "crv_a2", ["# A2"])
            await accepted(conn, platform, uid, "srv_2", "crv_a2", body)

    platform.hooks.append(overtake)
    await settle(reader)

    assert await entries(store) == [(uid, "s1/hr-all", "crv_a2", "# A2")]
    assert len(platform.reports("done")) == 2  # the kept offer's write, then the later one's
    assert await readiness(platform) == "ready"


async def test_a_write_whose_window_ends_before_its_commit_is_rolled_back(
    conn, platform, store, reader
):
    """60 s left as the transaction opens, 0.1 s left just before its COMMIT: a COMMIT then could
    land after the window, so nothing is stored."""
    uid, _, _ = await published(conn, platform)
    clocked(reader, 60, 0.1)

    await settle(reader)

    assert await entries(store) == []
    assert platform.reports("done") == []
    assert await record(conn, uid) == (None, "failed", "WRITE_WINDOW_PASSED")


async def test_a_removal_whose_window_ends_before_its_commit_is_rolled_back(
    conn, platform, store, reader
):
    uid, _, crv = await published(conn, platform)
    await settle(reader)
    await delete(conn)
    clocked(reader, 60, 0.1)

    await settle(reader)

    assert await entries(store) == [(uid, "s1/hr-all", crv, "# A")]
    assert (await record(conn, uid))[1:] == ("failed", "WRITE_WINDOW_PASSED")
    assert await enforce(conn) == {"held": 1}


@pytest.mark.parametrize("outcome", ["done", "failed"])
async def test_a_refused_report_is_counted_and_logged_never_as_done(
    conn, platform, store, reader, caplog, outcome
):
    uid, _, crv = await published(conn, platform)
    if outcome == "failed":
        platform.hooks.append(window(platform, 1))  # the write cannot land: reported failed
    platform.hooks.append(refusing(platform, "UNCONFIRMED"))
    caplog.set_level(logging.INFO, logger="kp_reference_projection")
    before = sample("kp_projection_failures_total", step="report", reason="UNCONFIRMED")

    assert await reader.step() == 1

    own = [r.message for r in caplog.records if r.name == projection.__name__]
    refused = (
        f"report refused: document_uid={uid} resource_id=s1/hr-all kind=update"
        f" canonical_revision_id={crv}"
    )
    assert [m for m in own if m.startswith("report refused")] == [f"{refused} reason=UNCONFIRMED"]
    assert not any(m.startswith("done") for m in own)
    after = sample("kp_projection_failures_total", step="report", reason="UNCONFIRMED")
    assert after - before == 1


async def test_a_failure_that_is_not_the_platforms_is_reported_as_step_failed(
    conn, platform, store, reader, monkeypatch
):
    """The exception's class goes to the metric and the log, never to the platform (P3)."""
    uid, _, _ = await published(conn, platform)

    def broken(body: bytes, created_at: str):
        raise KeyError("revision")

    monkeypatch.setattr(projection, "_entry", broken)
    before = sample("kp_projection_failures_total", step="content", reason="KeyError")
    await settle(reader)

    assert [r["error"]["reason"] for r in platform.reports("failed")] == ["STEP_FAILED"]
    assert (await record(conn, uid))[2] == "STEP_FAILED"
    after = sample("kp_projection_failures_total", step="content", reason="KeyError")
    assert after - before == 1


async def test_a_mark_that_fails_drops_no_work(conn, platform, store, reader, monkeypatch):
    uid, _, crv = await published(conn, platform)

    async def broken(works) -> None:
        if works:
            raise psycopg.OperationalError("store gone")

    monkeypatch.setattr(reader, "_mark", broken)
    before = sample("kp_projection_failures_total", step="mark", reason="OperationalError")
    await settle(reader)

    assert await entries(store) == [(uid, "s1/hr-all", crv, "# A")]
    assert (await record(conn, uid))[1] == "done"
    after = sample("kp_projection_failures_total", step="mark", reason="OperationalError")
    assert after - before == 1


async def test_a_redo_is_rewritten_though_the_store_holds_its_revision(
    conn, platform, store, reader
):
    """A Redo asks for the revision again with the method fixed: the store holding it is no
    reason to skip the read."""
    uid, _, crv = await published(conn, platform)
    await settle(reader)
    await reader.handoff.declare_redo(1)
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), datetime.now(UTC))).ok

    await settle(reader)

    assert platform.reads(crv) == 2  # read and written again
    assert await entries(store) == [(uid, "s1/hr-all", crv, "# A")]
    assert len(platform.reports("done")) == 2


async def test_a_removal_clears_only_its_own_resources_entry(conn, platform, store, reader):
    """C0: the offer names the Resource; another Resource's entry of the Document stays."""
    uid, srv, crv = await published(conn, platform)
    await settle(reader)
    async with store.connection() as own:
        await own.execute(
            "INSERT INTO entry SELECT document_uid, 's1/legal', source_revision_id,"
            " canonical_revision_id, source_revision_created_at, markdown, cited, tables, offered"
            " FROM entry WHERE document_uid = %s",
            (uid,),
        )
    await delete(conn)

    await settle(reader)

    assert await entries(store) == [(uid, "s1/legal", crv, "# A")]


async def test_a_reset_lower_than_the_one_applied_exits_1(
    conn, platform, store, reader, monkeypatch, caplog
):
    await reader.start(2)
    monkeypatch.setattr(cli, "HandoffClient", lambda url, credential, name: HandoffClient(
        url, credential, name, transport=platform))  # fmt: skip

    async with asyncio.timeout(10):  # a reset let through would pull until stopped
        code = await cli.run("http://api", CREDENTIAL, store.conninfo, "retrieval", 1, 0, reset=1)

    assert code == 1
    assert "reset not declared: reset=1 reason=DECLARATION_STALE" in caplog.text


async def test_the_puller_adds_the_fields_columns_to_a_store_made_before_them(
    conn, platform, store, reader, monkeypatch
):
    """#443: the puller applies the schema at its start, the query role never does; a store made
    before the columns gets them, empty, before any pull."""
    async with store.connection() as own:
        await own.execute(  # the store as #414 made it
            "ALTER TABLE entry DROP COLUMN title, DROP COLUMN source_url, DROP COLUMN metadata"
        )
    await reader.start(2)
    monkeypatch.setattr(cli, "HandoffClient", lambda url, credential, name: HandoffClient(
        url, credential, name, transport=platform))  # fmt: skip

    async with asyncio.timeout(10):  # the lower reset stops it after the schema, before a pull
        code = await cli.run("http://api", CREDENTIAL, store.conninfo, "retrieval", 1, 0, reset=1)
    async with store.connection() as own:
        rows = await own.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'entry'"
            " AND column_name IN ('title', 'source_url', 'metadata') ORDER BY 1"
        )
        added = [name for (name,) in await rows.fetchall()]

    assert (code, added) == (1, ["metadata", "source_url", "title"])


@pytest.mark.parametrize("table", ["build", "reader"])
async def test_a_store_of_the_old_protocol_is_refused_with_exit_2(postgres, table, caplog):
    url = await new_database(postgres)
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(sql.SQL("CREATE TABLE {} (one int)").format(sql.Identifier(table)))
        async with asyncio.timeout(10):  # a store taken would run until stopped
            code = await cli.run("http://api", "c", url, "retrieval", workers=1, metrics_port=0)
        made = await (await conn.execute("SELECT to_regclass('entry')")).fetchone()

    assert (code, made) == (2, (None,))  # refused before the schema
    assert f"old protocol's tables {table}" in caplog.text


async def test_the_reset_setting_is_declared_before_the_first_pull_and_applies_once(
    conn, platform, store, reader
):
    """KP_PROJECTION_RESET: each start with it declares it; the same number is applied once, so
    the acknowledgements made since stay true."""
    uid, _, _ = await published(conn, platform)

    first = await reader.start(1)
    sent_first = [r.url.path for r in platform.sent][-1:]
    await settle(reader)
    again = await reader.start(1)
    offered = await reader.step()

    assert sent_first == ["/handoff/v1/resets"]
    assert (first and first.applied, again and again.applied) == (True, False)
    assert offered == 0 and (await record(conn, uid))[1] == "done"
    assert (await reader.handoff.get_summary()).declarations["reset"] == 1


@pytest.fixture
def httpx_level():
    level = logging.getLogger("httpx").level
    yield
    logging.getLogger("httpx").setLevel(level)  # main() quiets httpx for the whole process


def test_a_missing_setting_exits_2(monkeypatch, root_logging, httpx_level):
    monkeypatch.delenv("KP_PLATFORM_URL", raising=False)
    assert cli.main() == 2


@pytest.mark.parametrize("value", ["0", "x"])
def test_a_malformed_reset_exits_2(monkeypatch, root_logging, httpx_level, value):
    for name in ("KP_PLATFORM_URL", "KP_PROJECTION_CREDENTIAL", "KP_PROJECTION_DATABASE_URL"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("KP_PROJECTION_RESET", value)
    assert cli.main() == 2


async def test_the_running_puller_serves_a_document_and_stops_on_its_signal(conn, platform, reader):
    stop = asyncio.Event()
    task = asyncio.create_task(reader.run(stop, workers=2, idle_s=0.05))
    await published(conn, platform)
    for _ in range(100):
        if await readiness(platform) == "ready":
            break
        await asyncio.sleep(0.05)
    stop.set()
    await asyncio.wait_for(task, 5)

    assert await readiness(platform) == "ready"


async def test_a_canary_in_the_content_stays_out_of_logs_reports_and_metrics(
    conn, platform, store, reader, caplog
):
    canary = f"CANARY-{uuid.uuid4().hex}"
    caplog.set_level(logging.DEBUG)
    uid, _, crv = await published(conn, platform, blocks=[f"# {canary}", canary])
    await settle(reader)
    stored = await entries(store)
    await delete(conn)
    await settle(reader)

    sent = b"".join(r.content for r in platform.sent)
    assert canary not in caplog.text
    assert canary.encode() not in sent
    assert canary.encode() not in generate_latest(REGISTRY)
    assert canary in stored[0][3]  # it did pass through the projection
    assert uid in caplog.text  # and each sink sees what it is given
    assert any(r.url.path.endswith(f"/{uid}/revisions/{crv}") for r in platform.sent)


@pytest.mark.network
async def test_the_process_serves_a_document_and_ends_0_on_sigterm(
    conn, pool, authorizer, postgres
):
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=[RETRIEVAL.track]
    )
    ports = []
    for _ in range(2):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            ports.append(probe.getsockname()[1])
    api_port, metrics_port = ports
    objects = FakeObjectStore()
    publisher = Platform(application(pool, objects, authorizer), objects)
    server = uvicorn.Server(uvicorn.Config(publisher.asgi.app, port=api_port, log_config=None))
    serving = asyncio.create_task(server.serve())
    async with asyncio.timeout(10):
        while not server.started and not serving.done():
            await asyncio.sleep(0.05)
    url = await new_database(postgres)
    env = os.environ | {
        "KP_PLATFORM_URL": f"http://127.0.0.1:{api_port}",
        "KP_PROJECTION_CREDENTIAL": CREDENTIAL,
        "KP_PROJECTION_DATABASE_URL": url,
        "KP_PROJECTION_WORKERS": "1",
        "KP_PROJECTION_METRICS_PORT": str(metrics_port),
        "KP_PROJECTION_RESET": "1",
    }
    code = "import sys; from kp_reference_projection.cli import main; sys.exit(main())"
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, env=env, stderr=asyncio.subprocess.PIPE
    )
    try:
        uid, _, _ = await published(conn, publisher)
        deadline = time.monotonic() + 30
        while (state := await readiness(publisher)) != "ready" and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        async with httpx.AsyncClient() as scraper:
            metrics = (await scraper.get(f"http://127.0.0.1:{metrics_port}/metrics")).text
        reset = await (await conn.execute("SELECT reset_number FROM handoff_projection")).fetchone()
    finally:
        process.send_signal(signal.SIGTERM)
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), 10)
        except TimeoutError:
            process.kill()
            raise
        finally:
            server.should_exit = True
            await serving

    assert (state, reset) == ("ready", (1,))
    assert "kp_projection_failures" in metrics
    assert process.returncode == 0, stderr.decode()[-2000:]
