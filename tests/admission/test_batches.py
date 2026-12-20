"""The batch API (#96, admission spec §5.1, §5.3, §5.4, §6, §11): the admission rules prototype's
scenarios 1–3, 5–12 and 14 as acceptance tests, over the platform API with a real database, the
pilot's allow-all provider and the object store's fake.

The prototype predates the current spec, which wins where they differ: a file uploaded with the
wrong digest never appears in storage (§5.2), so finalization sees it missing; a new document
gets its document_uid at declaration (§6.1 rule 8); a Source places documents only into its own
Resources (ADR-0013), so the prototype's revoked grant is a deleted Resource here. Steps that
belong to other tickets (processing outcomes, Source Deletion) are written to the database."""

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from temporalio.converter import DataConverter

from kp_admission import adoption, handoff, knowledge_profile, scan, status
from kp_admission.api import SourceCredential, app
from kp_admission.authz import AllowAll
from kp_admission.batches import (
    QUOTA_ITEMS,
    DeclaredItem,
    Intake,
    SourceSettings,
    _invalid_metadata,
    body_sha256,
    expire,
)
from kp_admission.dispatcher import dispatch_due
from kp_admission.requests import end_withdrawn, record_outcome
from kp_admission.resources import resource_id
from kp_admission.storage import FakeObjectStore, source_key
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import RAG, candidate, request, revision

pytestmark = pytest.mark.docker

PDF, MD, PNG = "application/pdf", "text/markdown", "image/png"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def credential(source_id: str) -> SourceCredential:
    return SourceCredential.model_validate(
        {
            "credential_id": f"{source_id}-1",
            "tenant_id": "t1",
            "source_id": source_id,
            "scopes": ["submit", "manage_relations"],
        }
    )


CREDENTIALS = {digest(s): credential(s) for s in ("hr-km", "fin-km", "manual")}
SOURCES = {"manual": SourceSettings(ordering="arrival", default_resource_id="inbox")}


def file(path: str, content: str, media_type: str, role: str = "main") -> dict[str, Any]:
    return {
        "path": path,
        "role": role,
        "sha256": digest(content),
        "size": 1000,
        "media_type": media_type,
    }


def item(document_id: str, version: str | None, *files: dict, **fields: Any) -> dict[str, Any]:
    declared = {"document_id": document_id, "files": list(files), "resources": ["hr-all"]}
    return declared | ({"source_version": version} if version else {}) | fields


A = item("A", "1", file("a.pdf", "a-1", PDF), title="Travel")
B2 = item(
    "B",
    "2",
    file("policy.md", "b-main-1", MD),
    file("assets/flow.png", "b-img-1", PNG, "attachment"),
)
B3 = item(
    "B",
    "3",
    file("policy.md", "b-main-1", MD),
    file("assets/flow.png", "b-img-2", PNG, "attachment"),
)
C1 = item("C", "1", file("c.pdf", "c-1", PDF), title="Old title")
D = item("D", "1", file("d.xls", "d-1", "application/vnd.ms-excel"))


def fresh(document_id: str) -> dict[str, Any]:
    return item(document_id, "1", file(f"{document_id}.pdf", document_id, PDF))


def item_of(document_id: str, count: int, media_type: str = PNG) -> dict[str, Any]:
    """An item of `count` files, a PDF main and attachments of `media_type`."""
    files = [
        file(f"{n:04d}.bin", f"{document_id}-{n}", media_type, "attachment") for n in range(count)
    ]
    files[0] |= {"role": "main", "media_type": PDF}
    return item(document_id, "1", *files)


def sized(
    document_id: str, size: int, char: str, cost: int, count: int = 1000, media_type: str = PNG
) -> dict[str, Any]:
    """An item of `count` files whose `files`, written as JSON with the default separators and
    non-ASCII escaped (§11), is `size` bytes: each path grows by `char`, which takes `cost` bytes
    so written, then by ASCII letters."""
    declared = item_of(document_id, count, media_type=media_type)
    left = size - len(json.dumps(declared["files"]))  # every path ASCII so far
    for step, fill in ((cost, char), (1, "a")):
        for f in declared["files"]:
            grow = min(1024 - len(f["path"]), left // step)
            f["path"], left = fill * grow + f["path"], left - grow * step
    assert left == 0
    return declared


OVER_LIMIT = item_of("big", 1001)
OVER_SIZE = sized("big", 1_000_001, "中", 6)


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        yield pool


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore()


@pytest.fixture
def api(pool, store):
    def connect(source: str = "hr-km", authorizer=None, **settings: Any) -> httpx.AsyncClient:
        intake = Intake(store, SOURCES, **settings)
        application = app(authorizer or AllowAll(pool), {}, CREDENTIALS, pool, intake)
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {source}"},
        )

    return connect


@pytest.fixture
async def platform(api, conn):
    """Resources hr-all of hr-km and inbox of manual; PDF and Markdown adopted."""
    async with api() as hr, api("manual") as manual:
        assert (await hr.put("/v1/resources/hr-all")).status_code == 201
        assert (await manual.put("/v1/resources/inbox")).status_code == 201
    await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@1")
    await adoption.adopt(conn, tenant_id="t1", media_type=MD, version="md-standard@1")


def upload(store: FakeObjectStore, declared: dict, items: list[dict], *skip: str) -> int:
    """Places every file the declaration listed for upload, except the items named in `skip`."""
    placed = 0
    for entry in declared["items"]:
        if entry["status"] != "declared" or entry["document_id"] in skip:
            continue
        sha = {f["path"]: f["sha256"] for f in items[entry["index"]]["files"]}
        for upload_ in entry["uploads"]:
            key = source_key(
                entry["document_uid"], declared["batch_id"], entry["index"], sha[upload_["path"]]
            )
            store.keys.add(key)
            placed += 1
    return placed


async def submit(client: httpx.AsyncClient, store, items: list[dict], **headers: str):
    """Declares, uploads and finalizes: (declaration, finalization)."""
    declared = await client.post("/v1/batches", json={"items": items}, headers=headers)
    assert declared.status_code == 201, declared.text
    upload(store, declared.json(), items)
    finalized = await client.post(f"/v1/batches/{declared.json()['batch_id']}/finalize")
    return declared.json(), finalized


async def processed(conn, request_id: str, outcome: str) -> None:
    """Canonical processing's outcome: rejected (content), failed (platform, retryable) or
    failed_for_good (platform, not retryable) as status reports and the reconciler record it
    (#97), accepted by Canonical Acceptance (#251)."""
    if outcome == "accepted":
        [(uid,)] = await (
            await conn.execute(
                "SELECT document_uid FROM request WHERE request_id = %s", (request_id,)
            )
        ).fetchall()
        assert await record_outcome(
            conn, request_id, "succeeded", None, None, candidate(uid, request_id)
        )
        return
    cause = "source" if outcome == "rejected" else "platform"
    error = {"domain": "kp-canonicalization", "reason": "R", "message": "m",
             "retryable": outcome == "failed", "metadata": {"cause": cause}}  # fmt: skip
    assert await record_outcome(conn, request_id, "failed", error, None)


def reasons_of(body: dict) -> list[str | None]:
    return [i.get("error", {}).get("reason") for i in body["items"]]


def of(body: dict, document_id: str) -> dict:
    return next(i for i in body["items"] if i["document_id"] == document_id)


@pytest.fixture
async def seeded(platform, api, store, conn):
    """hr-km holds B (v2, with a picture) and C (v1), both accepted."""
    async with api() as hr:
        _, finalized = await submit(hr, store, [B2, C1])
    for entry in finalized.json()["items"]:
        await processed(conn, entry["request_id"], "accepted")


async def test_1_a_batch_of_four_uploads_only_what_changed(seeded, api, store, conn):
    items = [A, B3, C1 | {"title": "New title"}, D]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})
        body = declared.json()
        assert declared.status_code == 201
        assert (
            of(body, "A")["status"] == "declared" and of(body, "A")["uploads"][0]["path"] == "a.pdf"
        )
        assert [u["path"] for u in of(body, "B")["uploads"]] == ["assets/flow.png"]
        assert of(body, "B")["carried_over"] == ["policy.md"]
        assert of(body, "C")["status"] == "unchanged"
        assert of(body, "D")["error"]["reason"] == "UNSUPPORTED_FORMAT"
        url = of(body, "B")["uploads"][0]["url"]
        assert url == f"http://api/v1/batches/{body['batch_id']}/items/1/files/assets/flow.png"

        assert upload(store, body, items) == 2
        finalized = await hr.post(f"/v1/batches/{body['batch_id']}/finalize")
        assert finalized.status_code == 202
        assert of(finalized.json(), "A")["status"] == "queued"
        assert of(finalized.json(), "B")["status"] == "queued"

        batch = (await hr.get(f"/v1/batches/{body['batch_id']}")).json()
    assert batch["state"] == "finalized"
    assert batch["counts"] == {"queued": 2, "unchanged": 1, "rejected": 1}
    title = await (
        await conn.execute("SELECT title FROM document WHERE document_id = 'C'")
    ).fetchone()
    assert title == ("New title",)
    # B's new Source Revision keeps the carried-over file's reference and records the new one's.
    files = await (
        await conn.execute(
            "SELECT r.files FROM source_revision r JOIN request q USING (source_revision_id)"
            " WHERE q.request_id = %s",
            (of(finalized.json(), "B")["request_id"],),
        )
    ).fetchone()
    assert files
    refs = {f["path"]: f["custody_ref"] for f in files[0]}
    uid, batch_id = of(body, "B")["document_uid"], body["batch_id"]
    assert (
        refs["assets/flow.png"]
        == f"s3://kp-custody/documents/{uid}/files/{batch_id}/1/{digest('b-img-2')}"
    )
    assert refs["policy.md"].startswith(f"s3://kp-custody/documents/{uid}/files/bat_")
    carried = refs["policy.md"]  # the seed's object, uploaded by an earlier batch
    assert carried.endswith(f"/0/{digest('b-main-1')}") and batch_id not in carried


async def test_2_a_repeated_declaration_or_finalization_returns_the_first_answer(
    platform, api, store, conn
):
    async with api() as hr:
        first = await hr.post("/v1/batches", json={"items": [A]}, headers={"idempotency-key": "k2"})
        again = await hr.post("/v1/batches", json={"items": [A]}, headers={"idempotency-key": "k2"})
        other = await hr.post(
            "/v1/batches",
            json={"items": [A | {"title": "Changed"}]},
            headers={"idempotency-key": "k2"},
        )
        assert (first.status_code, again.status_code) == (201, 201)
        assert again.json() == first.json()
        assert other.status_code == 422
        assert other.json()["error"]["details"][0]["reason"] == "IDEMPOTENCY_KEY_REUSED"

        batch_id = first.json()["batch_id"]
        upload(store, first.json(), [A])
        finalized = await hr.post(f"/v1/batches/{batch_id}/finalize")
        repeated = await hr.post(f"/v1/batches/{batch_id}/finalize")
        assert finalized.status_code == repeated.status_code == 202
        assert of(repeated.json(), "A")["request_id"] == of(finalized.json(), "A")["request_id"]
        await processed(conn, of(finalized.json(), "A")["request_id"], "accepted")

        await conn.execute(
            "UPDATE idempotency_key SET created_at = created_at - interval '25 hours'"
        )
        later = await hr.post("/v1/batches", json={"items": [A]}, headers={"idempotency-key": "k2"})
    assert later.status_code == 201 and later.json()["batch_id"] != batch_id
    assert of(later.json(), "A")["status"] == "unchanged"
    batches = await (await conn.execute("SELECT count(*) FROM batch")).fetchone()
    assert batches == (2,)


async def test_3_a_request_is_queued_right_after_202_before_any_workflow(platform, api, store):
    async with api() as hr:
        _, finalized = await submit(hr, store, [A])
        request_id = of(finalized.json(), "A")["request_id"]
        queued = await hr.get(f"/v1/requests/{request_id}")
        document = await hr.get("/v1/documents/A/status")

    assert finalized.status_code == 202
    assert (queued.status_code, queued.json()["state"]) == (200, "queued")
    assert document.json()["readiness"] == "not_ready"  # nothing serves it yet
    assert document.json()["latest"]["request_id"] == request_id


async def test_5_a_rejected_revision_is_fixed_under_the_same_source_version(
    seeded, api, store, conn
):
    async with api() as hr:
        declared, finalized = await submit(hr, store, [B3])
        assert [u["path"] for u in of(declared, "B")["uploads"]] == ["assets/flow.png"]
        await processed(conn, of(finalized.json(), "B")["request_id"], "rejected")

        resent = await hr.post("/v1/batches", json={"items": [B3]})
        assert of(resent.json(), "B")["status"] == "unchanged"

        fixed = B3 | {
            "files": [B3["files"][0], file("assets/flow.png", "b-img-3", PNG, "attachment")]
        }
        declared, finalized = await submit(hr, store, [fixed])
    assert [u["path"] for u in of(declared, "B")["uploads"]] == ["assets/flow.png"]
    assert of(finalized.json(), "B")["status"] == "queued"


async def test_6_stale_conflicting_and_unversioned_items_are_rejected(seeded, api):
    other_main = B2 | {"files": [file("policy.md", "b-main-X", MD), B2["files"][1]]}
    async with api() as hr, api("manual") as manual:
        stale = await hr.post("/v1/batches", json={"items": [B2 | {"source_version": "1"}]})
        conflict = await hr.post("/v1/batches", json={"items": [other_main]})
        unversioned = {k: v for k, v in B3.items() if k != "source_version"}
        missing = await hr.post("/v1/batches", json={"items": [unversioned]})
        by_arrival = await manual.post(
            "/v1/batches",
            json={"items": [{"document_id": "M", "files": [file("m.pdf", "m-1", PDF)]}]},
        )

    assert stale.status_code == 422  # every item rejected: no batch
    assert stale.json()["items"][0]["error"]["reason"] == "STALE_SOURCE_VERSION"
    assert conflict.json()["items"][0]["error"]["reason"] == "VERSION_CONFLICT"
    assert missing.json()["items"][0]["error"]["reason"] == "SOURCE_VERSION_REQUIRED"
    assert by_arrival.status_code == 201 and of(by_arrival.json(), "M")["status"] == "declared"


async def test_7_too_many_items_is_400_and_too_frequent_declarations_429(platform, api, conn):
    many = [fresh(f"x{k}") for k in range(51)]
    async with api() as hr:
        too_many = await hr.post("/v1/batches", json={"items": many})
        thirty = await hr.post("/v1/batches", json={"items": [fresh(f"y{k}") for k in range(30)]})
        again = await hr.post("/v1/batches", json={"items": [fresh(f"z{k}") for k in range(30)]})
        await conn.execute("UPDATE intake_quota SET refilled_at = refilled_at - interval '1 hour'")
        later = await hr.post("/v1/batches", json={"items": [fresh(f"z{k}") for k in range(30)]})

    assert too_many.status_code == 400
    assert too_many.json()["error"]["details"][0]["reason"] == "TOO_MANY_ITEMS"
    assert thirty.status_code == 201
    assert again.status_code == 429
    assert again.json()["error"]["details"][0]["reason"] == "RATE_LIMITED"
    assert int(again.headers["retry-after"]) == 12  # 10 items short, at 50 a minute
    assert later.status_code == 201


async def test_8_a_pause_refuses_declarations_and_still_finalizes_open_batches(
    platform, api, store, conn
):
    # The scan's requests are never a backlog, of either priority (#98).
    await request(conn, *await revision(conn), initiator="platform", priority="low")
    await request(conn, *await revision(conn), initiator="operator", priority="normal")
    async with api() as hr, api(pause_backlog=1) as paused:
        declared = (await paused.post("/v1/batches", json={"items": [A]})).json()
        upload(store, declared, [A])
        _, queued = await submit(hr, store, [fresh("Q")])  # one queued request: the backlog

        refused = await paused.post("/v1/batches", json={"items": [fresh("E")]})
        finalized = await paused.post(f"/v1/batches/{declared['batch_id']}/finalize")

    assert refused.status_code == 503 and refused.headers["retry-after"]
    assert refused.json()["error"]["details"][0]["reason"] == "ADMISSION_PAUSED"
    assert finalized.status_code == 202 and of(finalized.json(), "A")["status"] == "queued"


async def test_9_no_decision_refuses_the_whole_request_and_a_deleted_resource_rejects_at_finalize(
    platform, api, store, conn
):
    async with api(authorizer=FakeAuthorizer("unavailable")) as down:
        refused = await down.post("/v1/batches", json={"items": [A]})
    assert refused.status_code == 503 and refused.headers["retry-after"]
    assert refused.json()["error"]["details"][0]["reason"] == "AUTHZ_UNAVAILABLE"
    assert await (await conn.execute("SELECT count(*) FROM batch")).fetchone() == (0,)

    m = {"document_id": "M", "files": [file("m.pdf", "m-1", PDF)]}
    async with api("manual") as manual:
        declared = (await manual.post("/v1/batches", json={"items": [m]})).json()
        upload(store, declared, [m])
        assert (await manual.delete("/v1/resources/inbox")).status_code == 204  # nothing bound yet
        finalized = await manual.post(f"/v1/batches/{declared['batch_id']}/finalize")

    assert finalized.status_code == 422
    assert finalized.json()["error"]["details"][0]["reason"] == "ALL_ITEMS_REJECTED"
    assert finalized.json()["items"][0]["error"]["reason"] == "RESOURCE_NOT_FOUND"
    # Both decisions stay on record: allowed at declaration, denied at finalization (#85).
    row = await (await conn.execute("SELECT placement FROM batch_item")).fetchone()
    assert row
    declaration, finalization = row[0]["declaration"], row[0]["finalization"]
    assert "reason" not in declaration and finalization["reason"] == "resource_not_found"
    assert declaration["decision_id"] != finalization["decision_id"]


async def test_10_missing_files_reject_only_their_item_and_an_open_batch_expires(
    platform, api, store, conn
):
    items = [A, fresh("E"), fresh("F")]
    async with api() as hr:
        declared = (await hr.post("/v1/batches", json={"items": items})).json()
        # E never uploaded; F's upload had the wrong digest, so its object never appeared (§5.2).
        assert upload(store, declared, items, "E", "F") == 1
        finalized = await hr.post(f"/v1/batches/{declared['batch_id']}/finalize")
        assert finalized.status_code == 202
        assert of(finalized.json(), "A")["status"] == "queued"
        assert of(finalized.json(), "E")["error"]["reason"] == "FILES_MISSING"
        assert of(finalized.json(), "F")["error"]["reason"] == "FILES_MISSING"

        rejected = await hr.post("/v1/batches", json={"items": [D]})
        assert rejected.status_code == 422
        assert rejected.json()["error"]["details"][0]["reason"] == "ALL_ITEMS_REJECTED"
        assert await (await conn.execute("SELECT count(*) FROM batch")).fetchone() == (1,)

        g = (await hr.post("/v1/batches", json={"items": [fresh("G")]})).json()
        await conn.execute(
            "UPDATE batch SET expires_at = expires_at - interval '25 hours' WHERE batch_id = %s",
            (g["batch_id"],),
        )
        assert await expire(conn) == 1
        assert await expire(conn) == 0
        batch = (await hr.get(f"/v1/batches/{g['batch_id']}")).json()
        late = await hr.post(f"/v1/batches/{g['batch_id']}/finalize")

    assert batch["state"] == "expired" and batch["items"][0]["status"] == "expired"
    assert late.status_code == 409
    assert late.json()["error"]["details"][0]["reason"] == "BATCH_EXPIRED"


async def test_an_open_batch_past_its_expiry_is_expired_before_the_hourly_run(platform, api, conn):
    async with api() as hr:
        g = (await hr.post("/v1/batches", json={"items": [fresh("G")]})).json()
        await conn.execute("UPDATE batch SET expires_at = now() - interval '1 second'")
        late = await hr.post(f"/v1/batches/{g['batch_id']}/finalize")
    assert late.status_code == 409
    state = await (await conn.execute("SELECT state FROM batch")).fetchone()
    assert state == ("expired",)


async def test_11_a_binding_conflict_and_another_sources_documents_stay_apart(seeded, api):
    async with api() as hr:
        assert (await hr.put("/v1/resources/hr-mgr")).status_code == 201
        conflict = await hr.post("/v1/batches", json={"items": [B3 | {"resources": ["hr-mgr"]}]})
        batch_id = (await hr.post("/v1/batches", json={"items": [fresh("H")]})).json()["batch_id"]
    async with api("fin-km") as fin:
        # fin-km's "hr-all" is its own key, which it never registered.
        into_hr = await fin.post("/v1/batches", json={"items": [fresh("X")]})
        others = await fin.get(f"/v1/batches/{batch_id}")

    assert conflict.json()["items"][0]["error"]["reason"] == "BINDING_CONFLICT"
    assert into_hr.json()["items"][0]["error"]["reason"] == "RESOURCE_NOT_FOUND"
    assert others.status_code == 404


async def test_a_document_is_declared_into_a_key_registered_before_the_key_rule(
    platform, api, store, conn
):
    # A key the Resource API now refuses (#635), registered before the rule: still a Resource.
    await conn.execute(
        "INSERT INTO authz.resource (resource_id, tenant_id, created_by_source)"
        " VALUES (%s, 't1', 'hr-km')",
        (resource_id("hr-km", "hr/policies"),),
    )
    async with api() as hr:
        _, finalized = await submit(hr, store, [fresh("P") | {"resources": ["hr/policies"]}])
        record = await hr.get("/v1/documents/P")

    assert (finalized.status_code, of(finalized.json(), "P")["status"]) == (202, "queued")
    assert record.json()["resource_id"] == "hr/policies"


async def test_12_concurrent_programs_finalize_in_turn_against_the_then_latest_revision(
    seeded, api, store, conn
):
    b4 = B3 | {
        "source_version": "4",
        "files": [B3["files"][0], file("assets/flow.png", "b-img-4", PNG, "attachment")],
    }
    b5 = B3 | {"source_version": "5", "files": [file("policy.md", "b-main-5", MD), b4["files"][1]]}
    async with api() as hr:
        x = (await hr.post("/v1/batches", json={"items": [B3]})).json()
        y = (await hr.post("/v1/batches", json={"items": [b4]})).json()
        upload(store, x, [B3])
        upload(store, y, [b4])
        assert (
            of((await hr.post(f"/v1/batches/{y['batch_id']}/finalize")).json(), "B")["status"]
            == "queued"
        )
        stale = await hr.post(f"/v1/batches/{x['batch_id']}/finalize")
        assert stale.json()["items"][0]["error"]["reason"] == "STALE_SOURCE_VERSION"

        z = (await hr.post("/v1/batches", json={"items": [b5]})).json()
        w = (await hr.post("/v1/batches", json={"items": [b5]})).json()
        upload(store, z, [b5])
        upload(store, w, [b5])
        first = (await hr.post(f"/v1/batches/{z['batch_id']}/finalize")).json()
        second = (await hr.post(f"/v1/batches/{w['batch_id']}/finalize")).json()

    assert of(second, "B")["status"] == "queued"
    assert of(second, "B")["request_id"] == of(first, "B")["request_id"]
    cursor = await conn.execute(  # finalization numbers B's Source Revisions in its order (#251)
        "SELECT source_version, sequence FROM source_revision s JOIN document d USING"
        " (document_uid) WHERE d.document_id = 'B' ORDER BY sequence"
    )
    assert await cursor.fetchall() == [("2", 1), ("4", 2), ("5", 3)]


async def test_14_an_item_declared_before_a_deletion_is_rejected_and_a_new_c_is_a_new_document(
    seeded, api, store, conn
):
    c2 = C1 | {"source_version": "2", "files": [file("c.pdf", "c-2", PDF)]}
    async with api() as hr:
        before = (await hr.post("/v1/batches", json={"items": [c2]})).json()
        upload(store, before, [c2])
        old_uid = of(before, "C")["document_uid"]
        assert (await hr.delete("/v1/documents/C")).status_code == 202  # §8
        rejected = await hr.post(f"/v1/batches/{before['batch_id']}/finalize")
        assert rejected.json()["items"][0]["error"]["reason"] == "DOCUMENT_DELETED"

        declared, finalized = await submit(hr, store, [C1 | {"title": "New C"}])
    new_uid = of(declared, "C")["document_uid"]
    assert of(declared, "C")["status"] == "declared" and new_uid != old_uid
    assert of(finalized.json(), "C")["status"] == "queued"
    assert of(finalized.json(), "C")["document_uid"] == new_uid


async def test_a_document_another_batch_created_meanwhile_is_a_stale_declaration(
    platform, api, store
):
    async with api() as hr:
        first = (await hr.post("/v1/batches", json={"items": [A]})).json()
        second = (await hr.post("/v1/batches", json={"items": [A]})).json()
        assert of(first, "A")["document_uid"] != of(second, "A")["document_uid"]
        upload(store, second, [A])  # first's files missing too: step 1 comes first (§6.2)
        assert (await hr.post(f"/v1/batches/{second['batch_id']}/finalize")).status_code == 202
        stale = await hr.post(f"/v1/batches/{first['batch_id']}/finalize")

    assert stale.json()["items"][0]["error"]["reason"] == "STALE_DECLARATION"


async def passed(media_type: str, version: str, adopted_before: bool, queues) -> tuple[bool, str]:
    return True, ""


async def declare_version(conn, version: str) -> int:
    """Declarative adoption (#261) of `version` for PDF, past a gate that passes."""
    entries = {PDF: {"declaration": 1, "version": version, "refresh": "none"},
               MD: {"declaration": 1, "version": "md-standard@1", "refresh": "none"}}  # fmt: skip
    results = await adoption.apply(conn, "t1", entries, passed)
    assert {r.result for r in results} == {"applied"}
    return next(r.sequence for r in results if r.media_type == PDF and r.sequence)


@pytest.mark.parametrize("by", ["command", "declaration"])
async def test_a_finalized_request_runs_the_adopted_version_with_its_sequence_and_trace_id(
    platform, api, store, conn, by
):
    if by == "command":
        sequence = await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@2")
    else:
        sequence = await declare_version(conn, "paper-pdf@2")
    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    async with api() as hr:
        declared = (await hr.post("/v1/batches", json={"items": [A]})).json()
        upload(store, declared, [A])
        finalized = await hr.post(
            f"/v1/batches/{declared['batch_id']}/finalize",
            headers={"traceparent": f"00-{trace}-00f067aa0ba902b7-01"},
        )
    row = await (
        await conn.execute(
            "SELECT adopted_version, adoption_sequence, trace_id, batch_id, initiator FROM request"
            " WHERE request_id = %s",
            (of(finalized.json(), "A")["request_id"],),
        )
    ).fetchone()
    assert row == ("paper-pdf@2", sequence, trace, declared["batch_id"], "source")


async def declared_cancel(conn) -> None:
    """A declared cancellation (#261): `version: none`."""
    entries = {PDF: {"declaration": 1, "version": "none", "refresh": "none"},
               MD: {"declaration": 1, "version": "md-standard@1", "refresh": "none"}}  # fmt: skip
    results = await adoption.apply(conn, "t1", entries, passed)
    assert {r.result for r in results} == {"applied"}


@pytest.mark.parametrize("by", ["command", "declaration"])
async def test_without_an_adopted_version_the_format_is_unsupported_at_finalize(
    platform, api, store, conn, by
):
    async with api() as hr:
        declared = (await hr.post("/v1/batches", json={"items": [A, fresh("B")]})).json()
        upload(store, declared, [A, fresh("B")])
        if by == "command":
            await adoption.cancel(conn, media_type=PDF, version="paper-pdf@1")
        else:
            await declared_cancel(conn)
        finalized = await hr.post(f"/v1/batches/{declared['batch_id']}/finalize")
        after = await hr.post("/v1/batches", json={"items": [fresh("C")]})

    assert finalized.status_code == 422
    assert {i["error"]["reason"] for i in finalized.json()["items"]} == {"UNSUPPORTED_FORMAT"}
    assert after.json()["items"][0]["error"]["reason"] == "UNSUPPORTED_FORMAT"


@pytest.mark.parametrize(
    "media_type",
    [
        "text/plain; charset=utf-8",
        ";charset=utf-8",
        "   ",
        "text//markdown",
        "text /markdown",
        "text/x-markdown",
        "text/marKdown",  # KELVIN SIGN: str.lower() would make it text/markdown
        "image/jpg",
    ],
)
async def test_a_type_not_adopted_stays_unsupported_in_any_spelling(platform, api, media_type):
    async with api() as hr:
        declared = await hr.post(
            "/v1/batches", json={"items": [item("X", "1", file("x", "x-1", media_type))]}
        )

    assert declared.status_code == 422
    assert reasons_of(declared.json()) == ["UNSUPPORTED_FORMAT"]


async def test_the_same_files_with_the_type_spelled_otherwise_are_unchanged(
    platform, api, store, conn
):
    """§6.3: a file's media_type is not part of the content; the revision keeps its record."""
    async with api() as hr:
        _, first = await submit(hr, store, [B2])
        [admitted] = first.json()["items"]
        await processed(conn, admitted["request_id"], "accepted")
        spelled = B2 | {"files": [B2["files"][0] | {"media_type": "Text/Markdown; charset=UTF-8"},
                                  B2["files"][1]]}  # fmt: skip
        again = await hr.post("/v1/batches", json={"items": [spelled]})

    [entry] = again.json()["items"]
    assert entry["status"] == "unchanged", entry
    assert entry["request_id"] == admitted["request_id"]
    rows = await (
        await conn.execute(
            "SELECT files FROM source_revision WHERE document_uid = %s", (entry["document_uid"],)
        )
    ).fetchall()
    assert [[f["media_type"] for f in files] for (files,) in rows] == [[MD, PNG]]


async def test_storage_that_cannot_answer_is_503_and_the_batch_stays_open(platform, api, store):
    async with api() as hr:
        declared = (await hr.post("/v1/batches", json={"items": [A]})).json()
        upload(store, declared, [A])
        store.down = True
        refused = await hr.post(f"/v1/batches/{declared['batch_id']}/finalize")
        store.down = False
        batch = (await hr.get(f"/v1/batches/{declared['batch_id']}")).json()
        finalized = await hr.post(f"/v1/batches/{declared['batch_id']}/finalize")

    assert refused.status_code == 503 and refused.headers["retry-after"]
    assert refused.json()["error"]["details"][0]["reason"] == "UNAVAILABLE"
    assert batch["state"] == "open"
    assert finalized.status_code == 202


async def test_an_item_of_more_than_1000_files_is_rejected_alone(platform, api):
    """#451: the limit counts main and attachments; the item's neighbours are unaffected."""
    async with api() as hr:
        mixed = await hr.post("/v1/batches", json={"items": [OVER_LIMIT, item_of("ok", 1000)]})
        alone = await hr.post("/v1/batches", json={"items": [OVER_LIMIT]})

    assert mixed.status_code == 201
    assert [(i["status"], i.get("error", {}).get("reason")) for i in mixed.json()["items"]] == [
        ("rejected", "TOO_MANY_FILES"),
        ("declared", None),
    ]
    assert alone.status_code == 422
    assert alone.json()["error"]["details"][0]["reason"] == "ALL_ITEMS_REJECTED"
    assert alone.json()["items"][0]["error"] == {
        "reason": "TOO_MANY_FILES",
        "message": "The item has more than 1000 files.",
    }


@pytest.mark.parametrize(
    ("char", "cost", "count", "media_type"),
    [("中", 6, 1000, PNG), ("😀", 12, 1000, PNG), ('"', 2, 1000, PNG), ("\\", 2, 1000, PNG),
     ("a", 1, 500, "image/" + "é" * 249)],
    ids=["cjk", "emoji", "quote", "backslash", "non-ascii-media-type"],
)  # fmt: skip
async def test_a_file_list_at_its_size_limit_is_accepted_and_one_byte_more_is_rejected(
    platform, api, char, cost, count, media_type
):
    """#451: the file list is measured as JSON with non-ASCII and other characters escaped;
    only the item over the limit is rejected."""
    at = sized("at", 1_000_000, char, cost, count, media_type)
    over = sized("over", 1_000_001, char, cost, count, media_type)
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": [at, over]})

    assert declared.status_code == 201
    assert [(i["status"], i.get("error", {}).get("reason")) for i in declared.json()["items"]] == [
        ("declared", None),
        ("rejected", "FILE_LIST_TOO_LARGE"),
    ]


async def test_the_file_limits_are_checked_in_their_order(platform, api):
    """§6.1 rule 1: the number of files before the list size, the list size before a file's."""
    count_and_list = sized("count", 1_000_001, "a", 1, 1001)
    list_and_file = sized("list", 1_000_001, "a", 1)
    list_and_file["files"][1]["size"] = 50 * 2**20 + 1
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": [count_and_list, list_and_file]})

    assert [i["error"]["reason"] for i in declared.json()["items"]] == [
        "TOO_MANY_FILES",
        "FILE_LIST_TOO_LARGE",
    ]


@pytest.mark.parametrize(
    ("over", "reason"),
    [(OVER_LIMIT, "TOO_MANY_FILES"), (OVER_SIZE, "FILE_LIST_TOO_LARGE")],
    ids=["count", "size"],
)
async def test_a_resend_of_content_admitted_over_a_file_limit_is_rejected(
    platform, api, store, conn, over, reason
):
    """§6.1 rule 1 comes before §6.4: a Source Revision admitted before the limits, declared
    again with the same content, is rejected, not unchanged or queued."""
    async with api() as hr:
        _, finalized = await submit(hr, store, [item_of("big", 1)])
        await conn.execute(
            "UPDATE source_revision SET files = %s WHERE source_revision_id = %s",
            (Jsonb(over["files"]), of(finalized.json(), "big")["source_revision_id"]),
        )
        resent = await hr.post("/v1/batches", json={"items": [over]})

    assert resent.status_code == 422
    assert resent.json()["items"][0]["error"]["reason"] == reason


async def test_the_largest_accepted_file_list_starts_within_the_workflow_payload_limit(
    platform, api, store, conn
):
    """#451: the largest accepted item (1,000 files at exactly the size limit, the longest
    bucket name S3 allows, a two-digit item index) starts within the workflow payload limit."""
    store.bucket = "b" * 63
    items = [fresh(f"small-{n}") for n in range(10)] + [sized("big", 1_000_000, "a", 1)]
    async with api() as hr:
        _, finalized = await submit(hr, store, items)
    started: list[dict[str, Any]] = []

    async def capture(start_input: dict[str, Any]) -> str:
        started.append(start_input)
        return f"run_{len(started)}"

    assert of(finalized.json(), "big")["request_id"]
    assert await dispatch_due(conn, capture) == 11
    [largest] = [s for s in started if len(s["files"]) == 1000]
    assert largest["files"][0]["custody_ref"].startswith(f"s3://{'b' * 63}/")
    assert largest["files"][0]["custody_ref"].split("/")[-2] == "10"
    [payload] = await DataConverter.default.encode([largest])
    assert 1_000_000 < payload.ByteSize() < 2_000_000


async def test_malformed_items_are_rejected_one_by_one(platform, api, conn):
    bad = [
        fresh("bad id!"),
        item("two-mains", "1", file("a.pdf", "1", PDF), file("b.pdf", "2", PDF)),
        fresh("big") | {"files": [file("big.pdf", "x", PDF) | {"size": 50 * 2**20 + 1}]},
        fresh("meta") | {"metadata": {"bad key": "v"}},
        fresh("no-resource") | {"resources": None},
        fresh("ok") | {"files": [file("ok.pdf", "ok", PDF) | {"sha256": digest("ok").upper()}]},
        fresh("ok") | {"files": [file("ok.pdf", "x", PDF) | {"size": 50 * 2**20 + 1}]},
        fresh("week") | {"source_version": "2026-W47-3T10:00:00Z"},  # ISO 8601, not RFC 3339
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": bad})
    assert reasons_of(declared.json()) == [
        "INVALID_ARGUMENT",
        "INVALID_ARGUMENT",
        "FILE_TOO_LARGE",
        "INVALID_ARGUMENT",
        "RESOURCE_REQUIRED",
        None,
        "INVALID_ARGUMENT",  # a second item for "ok": the duplicate comes before its size
        "INVALID_ARGUMENT",
    ]
    stored = await (
        await conn.execute("SELECT declared FROM batch_item WHERE document_id = 'ok' AND index = 5")
    ).fetchone()
    assert stored and stored[0]["files"][0]["sha256"] == digest("ok")  # lowercase in the key


async def test_an_item_rejected_for_its_metadata_is_recorded_without_it(platform, api, conn):
    """#455: a rejected value is not kept, whatever made it invalid; 1000 x 1e308 would be
    311 KB in the record."""
    items = [
        fresh("size") | {"metadata": {"k": [1e308] * 1000}},
        fresh("count") | {"metadata": {f"k{n}": n for n in range(51)}},
        fresh("key") | {"metadata": {"bad key": 1}},
        fresh("title") | {"title": "t" * 1025, "metadata": {"k": 1}},
        fresh("fine") | {"metadata": {"k": 1}},
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})
    rows = await (
        await conn.execute(
            "SELECT document_id, declared->'metadata' FROM batch_item WHERE batch_id = %s"
            " ORDER BY index",
            (declared.json()["batch_id"],),
        )
    ).fetchall()

    assert rows == [
        ("size", None),
        ("count", None),
        ("key", None),
        ("title", {"k": 1}),
        ("fine", {"k": 1}),
    ]


async def test_an_item_over_1000_files_with_an_unstorable_string_is_rejected_once(
    platform, api, conn
):
    """#455 with #451: the storage rule comes first, one INVALID_ARGUMENT, and the record
    leaves out the field it cannot hold; the other item is declared."""
    in_title = item_of("title", 1001) | {"title": "a\x00b"}
    in_path = item_of("path", 1001)
    in_path["files"][1]["path"] = "a\x00b.bin"
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": [in_title, in_path, fresh("fine")]})
    kept = await (
        await conn.execute(
            "SELECT document_id, declared ? 'title', declared ? 'files' FROM batch_item"
            " WHERE batch_id = %s ORDER BY index",
            (declared.json()["batch_id"],),
        )
    ).fetchall()

    assert declared.status_code == 201
    assert reasons_of(declared.json()) == ["INVALID_ARGUMENT", "INVALID_ARGUMENT", None]
    assert kept == [("title", False, True), ("path", True, False), ("fine", True, True)]


async def test_a_title_over_1024_or_a_source_url_over_2048_characters_rejects_the_item(
    platform, api
):
    """§11 (#450): the limits are inclusive."""
    prefix = "https://km.example/"
    items = [
        fresh("t1024") | {"title": "t" * 1024},
        fresh("t1025") | {"title": "t" * 1025},
        fresh("u2048") | {"source_url": prefix + "u" * (2048 - len(prefix))},
        fresh("u2049") | {"source_url": prefix + "u" * (2049 - len(prefix))},
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})

    assert declared.status_code == 201
    assert reasons_of(declared.json()) == [None, "INVALID_ARGUMENT", None, "INVALID_ARGUMENT"]


async def test_the_title_limit_counts_characters_not_bytes(platform, api):
    """1024 CJK characters are 3072 bytes in UTF-8, 1024 emoji 4096 bytes and 2048 UTF-16
    units, and both are within the limit (#450)."""
    items = [
        fresh("zh1024") | {"title": "請" * 1024},
        fresh("zh1025") | {"title": "請" * 1025},
        fresh("emoji1024") | {"title": "😀" * 1024},
        fresh("emoji1025") | {"title": "😀" * 1025},
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})

    assert reasons_of(declared.json()) == [None, "INVALID_ARGUMENT", None, "INVALID_ARGUMENT"]


async def test_an_over_long_item_is_rejected_alone_and_the_others_are_declared(platform, api):
    items = [fresh("long") | {"title": "t" * 1025}, fresh("fine") | {"title": "Fine"}]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})

    body = declared.json()
    assert declared.status_code == 201 and body["state"] == "open"
    assert of(body, "long")["status"] == "rejected"
    assert of(body, "long")["error"]["reason"] == "INVALID_ARGUMENT"
    assert of(body, "fine")["status"] == "declared"
    assert [u["path"] for u in of(body, "fine")["uploads"]] == ["fine.pdf"]


async def test_a_same_content_resend_with_an_over_long_title_changes_nothing(platform, api, store):
    """§6.4 applies the catalog fields of a same-content resend; a rejected one applies none of
    them (§6.5, #450)."""
    first = A | {"source_url": "https://km.example/a", "metadata": {"km_folder": "HR"}}
    resend = first | {
        "title": "t" * 1025,
        "source_url": "https://km.example/moved",
        "metadata": {"km_folder": "Finance"},
    }
    async with api() as hr:
        await submit(hr, store, [first])
        before = (await hr.get("/v1/documents/A")).json()
        declared = await hr.post("/v1/batches", json={"items": [resend]})
        after = (await hr.get("/v1/documents/A")).json()

    assert (before["title"], before["source_url"], before["metadata"]) == (
        "Travel",
        "https://km.example/a",
        {"km_folder": "HR"},
    )
    assert (after["title"], after["source_url"], after["metadata"]) == (
        before["title"],
        before["source_url"],
        before["metadata"],
    )
    assert declared.status_code == 422
    assert reasons_of(declared.json()) == ["INVALID_ARGUMENT"]


def as_sent(value: Any) -> str:
    """JSON text that tells 1 from 1.0 and from true, so a comparison checks the types too."""
    return json.dumps(value, sort_keys=True)


async def test_metadata_holds_any_json_value_and_reads_back_as_sent(platform, api, store):
    """#455: a value is any JSON value, nested objects included, and a nested key any string."""
    metadata = {
        "s": "x" * 600,
        "n": 42,
        "f": 1.5,
        "b": True,
        "z": None,
        "l": [1, "a", None, [False]],
        "o": {"": 1, "any key, 中文 😀": {"p": [{"q": None}]}},
    }
    async with api() as hr:
        await submit(hr, store, [A | {"metadata": metadata}])
        one = (await hr.get("/v1/documents/A")).json()
        listed = (await hr.get("/v1/documents")).json()["documents"]

    assert as_sent(one["metadata"]) == as_sent(metadata)
    [entry] = [d for d in listed if d["document_id"] == "A"]
    assert as_sent(entry["metadata"]) == as_sent(metadata)


async def test_metadata_is_at_most_8_kb_whatever_one_value_holds(platform, api):
    """#455: no limit per value; 8192 bytes in all ('{"k": "' and '"}' are 9 of them)."""
    items = [
        fresh("at") | {"metadata": {"k": "x" * 8183}},
        fresh("over") | {"metadata": {"k": "x" * 8184}},
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})

    assert reasons_of(declared.json()) == [None, "INVALID_ARGUMENT"]


async def test_metadata_size_counts_a_number_as_stored_with_all_its_digits(platform, api, store):
    """#455: the 8 KB bound what is stored and read back. jsonb writes 1e308 as 309 digits, so
    '{"n": [' + 20 such numbers and their ', ' + '], "s": "' + 1956 x + '"}' is 8192 bytes,
    and the read gives back exactly that text."""
    at = {"n": [1e308] * 20, "s": "x" * 1956}
    items = [
        A | {"metadata": at},
        fresh("over") | {"metadata": at | {"s": "x" * 1957}},
        fresh("many") | {"metadata": {"k": [1e308] * 1000}},  # 7 KB sent, 311 KB stored
    ]
    async with api() as hr:
        declared, _ = await submit(hr, store, items)
        one = (await hr.get("/v1/documents/A")).json()
        listed = await hr.get("/v1/documents")

    assert reasons_of(declared) == [None, "INVALID_ARGUMENT", "INVALID_ARGUMENT"]
    assert len(json.dumps(one["metadata"], ensure_ascii=False).encode()) == 8192
    assert one["metadata"]["n"][0] == 10**308
    [entry] = [d for d in listed.json()["documents"] if d["document_id"] == "A"]
    assert entry["metadata"] == one["metadata"]


async def test_metadata_numbers_read_back_as_the_specification_says(platform, api, store):
    """§6.5 (#455): an integer comes back exact; a decimal as the nearest double; a large
    exponent written out in full; the last of a repeated key wins. Both reads."""
    raw = '{"i": %s, "n": %s, "d": 3.14159265358979323846, "e": 1E2, "z": -0.0, "x": 1e22,'
    raw = raw % (2**63 - 1, -(2**63)) + ' "f": 12345678901234567890.5, "k": 1, "k": 2}'
    async with api() as hr:
        declared = await declare_raw(hr, [A | {"metadata": "@raw"}], raw)
        assert declared.status_code == 201, declared.text
        upload(store, declared.json(), [A])
        await hr.post(f"/v1/batches/{declared.json()['batch_id']}/finalize")
        one = (await hr.get("/v1/documents/A")).json()
        listed = (await hr.get("/v1/documents")).json()["documents"]

    read_back = {
        "i": 2**63 - 1,
        "n": -(2**63),
        "d": 3.141592653589793,
        "e": 100.0,
        "z": 0.0,
        "x": 10**22,
        "f": 12345678901234567000,
        "k": 2,
    }
    assert as_sent(one["metadata"]) == as_sent(read_back)
    [entry] = [d for d in listed if d["document_id"] == "A"]
    assert as_sent(entry["metadata"]) == as_sent(read_back)


async def test_a_large_decimal_read_back_is_rejected_when_sent_back_as_read(platform, api, store):
    """§6.5: 1e22 reads back as an integer longer than 64 bits; sent back as read, the item is
    rejected, sent as first written (with its exponent) it is accepted."""
    async with api() as hr:
        declared = await declare_raw(hr, [A | {"metadata": "@raw"}], '{"x": 1e22}')
        upload(store, declared.json(), [A])
        await hr.post(f"/v1/batches/{declared.json()['batch_id']}/finalize")
        read = (await hr.get("/v1/documents/A")).json()["metadata"]
        items = [fresh("read") | {"metadata": read}, fresh("written") | {"metadata": "@raw"}]
        sent_back = await declare_raw(hr, items, '{"x": 1e22}')

    assert read == {"x": 10**22}
    assert reasons_of(sent_back.json()) == ["INVALID_ARGUMENT", None]


async def test_a_metadata_integer_beyond_64_bits_rejects_its_item(platform, api):
    """§11 (ruled 2026-12-07): an integer fits a signed 64-bit integer, at any depth."""
    items = [
        fresh("max") | {"metadata": {"k": 2**63 - 1}},
        fresh("over") | {"metadata": {"k": 2**63}},
        fresh("min") | {"metadata": {"k": [-(2**63)]}},
        fresh("under") | {"metadata": {"k": {"n": -(2**63) - 1}}},
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})

    assert reasons_of(declared.json()) == [None, "INVALID_ARGUMENT", None, "INVALID_ARGUMENT"]


@pytest.mark.parametrize(
    ("written", "reason"),
    [
        ("9223372036854775808", "INVALID_ARGUMENT"),
        ("9223372036854775808.0", None),
        ("1e19", None),
    ],
)
async def test_the_64_bit_rule_goes_by_how_a_number_is_written(written, reason, platform, api):
    """§11: an integer is a number written with no fraction and no exponent; any other is a
    decimal, held as a double and not bound by the 64-bit range."""
    async with api() as hr:
        declared = await declare_raw(hr, [fresh("n") | {"metadata": "@raw"}], f'{{"k": {written}}}')

    assert reasons_of(declared.json()) == [reason]


async def test_an_integer_over_4300_digits_fails_the_whole_request_with_400(platform, api):
    """§11: Python's parser stops at 4300 digits, before any item rule."""
    items = [fresh("long") | {"metadata": "@raw"}, fresh("good")]
    async with api() as hr:
        longer = await declare_raw(hr, items, '{"k": %s}' % ("9" * 4301))

    assert longer.status_code == 400


async def test_metadata_top_level_keys_keep_their_count_and_format(platform, api):
    """#455: at most 50 top-level keys of [A-Za-z0-9_.-]{1,64}; a nested key is any string."""
    items = [
        fresh("k50") | {"metadata": {f"k{n}": n for n in range(50)}},
        fresh("k51") | {"metadata": {f"k{n}": n for n in range(51)}},
        fresh("top") | {"metadata": {"bad key": {"x": 1}}},
        fresh("nested") | {"metadata": {"ok": {"bad key!": 1}}},
    ]
    async with api() as hr:
        declared = await hr.post("/v1/batches", json={"items": items})

    assert reasons_of(declared.json()) == [None, "INVALID_ARGUMENT", "INVALID_ARGUMENT", None]


async def declare_raw(client: httpx.AsyncClient, items: list[dict], raw: str, **headers: str):
    """Declares `items` with each string "@raw" written as the JSON text `raw`: text a client's
    encoder refuses to write (NaN, a lone surrogate's escape)."""
    body = json.dumps({"items": items}).replace('"@raw"', raw)
    headers = {"content-type": "application/json"} | headers
    return await client.post("/v1/batches", content=body, headers=headers)


def nested(depth: int) -> str:
    """A metadata object `depth` levels deep, itself level 1."""
    return '{"k": %s}' % ("[" * (depth - 1) + "]" * (depth - 1))


UNSTORABLE_METADATA = {
    "9 levels": nested(9),
    "9 levels of objects": '{"a":' * 9 + "1" + "}" * 9,
    "9 levels, the last an empty object": '{"a":' * 8 + "{}" + "}" * 8,
    "4000 levels of arrays": nested(4000),
    "1300 levels of objects": '{"k": %s}' % ('{"a":' * 1300 + "1" + "}" * 1300),
    "NaN": '{"k": NaN}',
    "Infinity": '{"k": [Infinity]}',
    "-Infinity": '{"k": {"x": -Infinity}}',
    "beyond a double": '{"k": 1e400}',
    "NUL in a value": '{"k": "a\\u0000b"}',
    "NUL in a nested key": '{"k": {"a\\u0000b": 1}}',
    "NUL in a top-level key": '{"a\\u0000b": 1}',
    "lone high surrogate": '{"k": "a\\ud800b"}',
    "lone low surrogate in a nested key": '{"k": {"\\udc00": 1}}',
    "surrogates in the wrong order": '{"k": "\\ude00\\ud83d"}',
}


@pytest.mark.parametrize("raw", UNSTORABLE_METADATA.values(), ids=UNSTORABLE_METADATA.keys())
async def test_metadata_jsonb_cannot_hold_as_sent_rejects_its_item_alone(raw, platform, api):
    """#455: deeper than 8 levels (ruled 2026-12-07), a number that is not finite, or a NUL or a
    lone surrogate in a string or key at any depth."""
    async with api() as hr:
        items = [fresh("bad") | {"metadata": "@raw"}, fresh("good")]
        declared = await declare_raw(hr, items, raw)

    assert declared.status_code == 201
    assert reasons_of(declared.json()) == ["INVALID_ARGUMENT", None]


async def test_metadata_at_the_depth_limit_reads_back_as_sent_from_both_reads(platform, api, store):
    """#455: 8 levels, the deepest metadata stored (ruled 2026-12-07), and both reads serialize
    it; an escaped surrogate pair is one character and is kept."""
    arrays, objects = "[" * 7 + "]" * 7, '{"a":' * 7 + "1" + "}" * 7
    pair = '"\\ud83d\\ude00"'
    raw = f'{{"deep": {arrays}, "objects": {objects}, "pair": {{{pair}: {pair}}}}}'
    async with api() as hr:
        declared = await declare_raw(hr, [A | {"metadata": "@raw"}], raw)
        assert declared.status_code == 201, declared.text
        upload(store, declared.json(), [A])
        await hr.post(f"/v1/batches/{declared.json()['batch_id']}/finalize")
        titled = await declare_raw(hr, [A | {"title": "@raw"}], '"\\ud83d\\ude00"')
        one = (await hr.get("/v1/documents/A")).json()
        listed = (await hr.get("/v1/documents")).json()["documents"]

    assert reasons_of(declared.json()) == [None]
    assert reasons_of(titled.json()) == [None]
    assert as_sent(one["metadata"]) == as_sent(json.loads(raw))
    [entry] = [d for d in listed if d["document_id"] == "A"]
    assert as_sent(entry["metadata"]) == as_sent(json.loads(raw))
    assert one["title"] == "😀"


def in_field(field: str) -> dict[str, Any]:
    """An item whose `field` holds the string "@raw"."""
    item = fresh("bad")
    if field in ("path", "role", "sha256", "media_type"):
        return item | {"files": [item["files"][0] | {field: "@raw"}]}
    return item | {field: ["@raw"] if field == "resources" else "@raw"}


NUL, SURROGATE = '"a\\u0000b"', '"a\\ud800b"'
UNSTORABLE_STRINGS = [
    pytest.param(field, raw, id=f"{field}-{name}")
    for field in (
        "document_id",
        "source_version",
        "title",
        "source_url",
        "resources",
        "uploaded_by",
        "path",
        "role",
        "sha256",
        "media_type",
    )
    for name, raw in (("NUL", NUL), ("surrogate", SURROGATE))
    if (field, name) not in (("path", "surrogate"), ("media_type", "surrogate"))
]


@pytest.mark.parametrize(("field", "raw"), UNSTORABLE_STRINGS)
async def test_a_string_jsonb_or_text_cannot_hold_rejects_its_item_alone(field, raw, platform, api):
    """#455: a NUL or a lone surrogate in any string of an item, whether or not the field's
    format already excludes it."""
    async with api() as hr:
        declared = await declare_raw(hr, [in_field(field), fresh("good")], raw)

    assert declared.status_code == 201
    assert reasons_of(declared.json()) == ["INVALID_ARGUMENT", None]


@pytest.mark.parametrize("field", ["path", "media_type"])
async def test_a_lone_surrogate_in_a_length_checked_file_field_fails_the_request(
    field, platform, api
):
    """The model's own length check cannot read a lone surrogate, so the whole request is 400
    before any item rule (#455 leaves it so: moving the check is a change nobody ruled)."""
    async with api() as hr:
        declared = await declare_raw(hr, [in_field(field), fresh("good")], SURROGATE)

    assert declared.status_code == 400


async def test_an_unstorable_document_id_is_answered_and_recorded_as_empty(platform, api):
    """#455: the Source tells the item by its index; the batch records the item without the
    fields jsonb cannot hold, and a replay and the batch's view answer the same."""
    items = [fresh("bad") | {"document_id": "@raw"}, fresh("good")]
    async with api() as hr:
        declared = await declare_raw(hr, items, SURROGATE, **{"idempotency-key": "k-455"})
        replayed = await declare_raw(hr, items, SURROGATE, **{"idempotency-key": "k-455"})
        batch = await hr.get(f"/v1/batches/{declared.json()['batch_id']}")
        alone = await declare_raw(hr, items[:1], NUL)

    assert declared.json()["items"][0] == {
        "index": 0,
        "document_id": "",
        "status": "rejected",
        "error": {
            "reason": "INVALID_ARGUMENT",
            "message": "document_id is not 1 to 256 characters of [A-Za-z0-9-_.~:].",
            "metadata": {"field": "document_id", "rule": "DOCUMENT_ID_FORMAT"},
        },
    }
    assert replayed.json() == declared.json()
    assert [(i["document_id"], i["status"]) for i in batch.json()["items"]] == [
        ("", "rejected"),
        ("good", "declared"),
    ]
    assert alone.status_code == 422
    assert reasons_of(alone.json()) == ["INVALID_ARGUMENT"]


PINNED = {"path": "a.pdf", "role": "main", "sha256": "AB" * 32, "size": 1000, "media_type": PDF}
ATTACHED = file("assets/flow.png", "x", PNG, "attachment") | {"sha256": "cd" * 32, "size": 0}


@pytest.mark.parametrize(
    ("items", "made_before_455"),
    [
        (
            [{"document_id": "A", "files": [PINNED]}],
            "5627fd27ddfe1b848d6238e705f8360c2db6e5529845eabbdca96f67a4c62789",
        ),
        (
            [
                {
                    "document_id": "km:Ä-1",
                    "source_version": "2026-12-07T10:00:00+08:00",
                    "title": "差旅規定 😀",
                    "source_url": 'https://km.example/a?x=1&y="q"',
                    "resources": ["hr-all"],
                    "uploaded_by": "u@example",
                    "metadata": {"km_folder": "人事/規章", "a.b-c_d": "", "z": "line\nbreak\t\\"},
                    "files": [PINNED, ATTACHED],
                }
            ],
            "62887794887fc76b0591815f04a279e8b8b78717567643d4ea4cdc3ac61c1fdf",
        ),
        (
            [
                {
                    "document_id": "A",
                    "source_version": None,
                    "title": None,
                    "source_url": None,
                    "resources": None,
                    "uploaded_by": None,
                    "metadata": None,
                    "files": [PINNED],
                }
            ],
            "5627fd27ddfe1b848d6238e705f8360c2db6e5529845eabbdca96f67a4c62789",
        ),
        (
            [
                {"document_id": "B", "source_version": "3", "metadata": {}, "files": [PINNED]},
                {"document_id": "bad id!", "files": [PINNED | {"role": "x"}]},
            ],
            "18602845346999da9876d28061847c9a644a4a6b9cc349b90bc31f67ced10dcd",
        ),
    ],
    ids=["minimal", "every field", "explicit nulls", "two items"],
)
def test_a_declaration_digest_is_the_one_made_before_455(items, made_before_455):
    """A deploy keeps the replay of a declaration made before it (§5.1 Idempotency-Key): the
    digests were computed at e6f01b17."""
    assert body_sha256([DeclaredItem.model_validate(i) for i in items]) == made_before_455


def deep(levels: int, kind: str, leaf: Any = 1) -> Any:
    """A value `levels` levels of arrays or of objects deep, built without recursion."""
    value: Any = leaf
    for _ in range(levels):
        value = [value] if kind == "arrays" else {"a": value}
    return value


@pytest.mark.parametrize(
    "metadata",
    [
        {"k": "a\ud800"},
        {"k": {"\udc00": 1}},
        {"k": deep(5000, "arrays")},
        {"k": deep(5000, "objects")},
        {"k": float("nan")},
    ],
    ids=["surrogate value", "surrogate key", "5000 arrays", "5000 objects", "NaN"],
)
def test_the_metadata_rule_answers_any_value_without_raising(metadata):
    """#455: the rule is safe by itself, not by the order its callers ask in."""
    assert _invalid_metadata(metadata) is not None


def test_metadata_past_the_depth_limit_is_never_walked_in_full():
    """#455: the digest and the item rule look no deeper than the limit. 100,000 levels, which
    no full walk survives (the request parser stops near 10,000), make the item rejected and
    are hashed as one placeholder whatever they hold."""
    arrays, objects = (
        DeclaredItem.model_validate(
            {"document_id": "A", "files": [PINNED], "metadata": {"k": deep(100_000, kind)}}
        )
        for kind in ("arrays", "objects")
    )

    assert body_sha256([arrays]) == body_sha256([objects])
    assert (arrays.faults(), objects.faults()) == (["metadata"], ["metadata"])


@pytest.mark.parametrize("kind", ["arrays", "objects"])
def test_the_digest_tells_bodies_apart_up_to_the_depth_limit(kind):
    """#455: only metadata past the limit is hashed as the placeholder; a valid body at the
    limit keeps its own digest, or a different body would replay another's answer."""

    def digest(levels: int, leaf: int) -> str:
        item = {
            "document_id": "A",
            "files": [PINNED],
            "metadata": {"k": deep(levels - 1, kind, leaf)},
        }
        return body_sha256([DeclaredItem.model_validate(item)])

    assert digest(8, leaf=1) != digest(8, leaf=2)
    assert digest(9, leaf=1) == digest(9, leaf=2)


@pytest.mark.parametrize("kind", ["arrays", "objects"])
async def test_metadata_5000_levels_deep_rejects_its_item_and_replays(kind, platform, api):
    """#455: within what the request parser takes, through the route, with a replay."""
    raw = json.dumps({"k": deep(5000, kind)}) if kind == "objects" else nested(5000)
    items = [fresh("deep") | {"metadata": "@raw"}, fresh("good")]
    async with api() as hr:
        declared = await declare_raw(hr, items, raw, **{"idempotency-key": "k-deep"})
        replayed = await declare_raw(hr, items, raw, **{"idempotency-key": "k-deep"})

    assert declared.status_code == 201
    assert reasons_of(declared.json()) == ["INVALID_ARGUMENT", None]
    assert replayed.json() == declared.json()


async def test_a_platform_failed_revision_declared_again_is_retried_without_upload(
    platform, api, store, conn
):
    async with api() as hr:
        _, finalized = await submit(hr, store, [A])
        failed = of(finalized.json(), "A")["request_id"]
        await processed(conn, failed, "failed")
        retried = (await hr.post("/v1/batches", json={"items": [A]})).json()
        again = (await hr.post("/v1/batches", json={"items": [A]})).json()

    assert of(retried, "A")["status"] == "queued" and "uploads" not in of(retried, "A")
    assert of(again, "A")["request_id"] == of(retried, "A")["request_id"] != failed
    retry_of = await (
        await conn.execute(
            "SELECT retry_of FROM request WHERE request_id = %s", (of(retried, "A")["request_id"],)
        )
    ).fetchone()
    assert retry_of == (failed,)


async def test_a_revision_failed_for_good_declared_again_is_unchanged(platform, api, store, conn):
    """A failure that is not retryable fails again under the same version: resending it opens no
    request and costs no intake token (#98), as resending rejected content does."""
    tokens = "SELECT tokens FROM intake_quota"
    async with api() as hr:
        _, finalized = await submit(hr, store, [A, C1])
        await processed(conn, of(finalized.json(), "A")["request_id"], "failed_for_good")
        await processed(conn, of(finalized.json(), "C")["request_id"], "rejected")
        before = await (await conn.execute(tokens)).fetchone()
        resent = (await hr.post("/v1/batches", json={"items": [A, C1]})).json()
        after = await (await conn.execute(tokens)).fetchone()
    requests = await (await conn.execute("SELECT count(*) FROM request")).fetchone()

    assert [of(resent, d)["status"] for d in "AC"] == ["unchanged", "unchanged"]
    # The newest request of the revision, to follow (#332, §6.4).
    assert of(resent, "A")["request_id"] == of(finalized.json(), "A")["request_id"]
    assert requests == (2,)
    assert before and after and after[0] >= before[0]  # neither item took a token (refill aside)


async def test_a_revision_a_stopped_projection_failed_sent_again_is_unchanged_and_charged(
    platform, api, store, conn
):
    """#479, §6.4: a request failed by a stopped row leaves its revision `accepted`, so resending
    the same content opens no request, names the failed request and takes an intake token; the
    batch item shows the request's state."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="hr-km", projections=["rag"]
    )
    tokens = "SELECT tokens FROM intake_quota"
    async with api() as hr:
        declared, finalized = await submit(hr, store, [A])
        failed = of(finalized.json(), "A")["request_id"]
        await processed(conn, failed, "accepted")
        now = datetime.now(UTC)
        [offer] = await handoff.take(conn, RAG, 10, now)
        error = handoff.ErrorBlock(domain="rag", reason="UNREADABLE", message="x", retryable=True)
        item_ = handoff.ReportItem(token=offer.token, outcome="failed", error=error)
        _, recompute = await handoff.report(conn, RAG, [item_], now)
        await status.refresh(conn, recompute)
        before = await (await conn.execute(tokens)).fetchone()
        resent = (await hr.post("/v1/batches", json={"items": [A]})).json()
        after = await (await conn.execute(tokens)).fetchone()
        batch = (await hr.get(f"/v1/batches/{declared['batch_id']}")).json()
    requests = await (await conn.execute("SELECT count(*) FROM request")).fetchone()

    assert of(resent, "A")["status"] == "unchanged"
    assert of(resent, "A")["request_id"] == failed
    assert requests == (1,)
    assert before and after and after[0] < before[0]  # one token taken (refill aside)
    assert of(batch, "A")["status"] == "failed"


async def test_a_revision_that_formed_no_canonical_revision_sent_again_is_unchanged_and_free(
    platform, api, store, conn
):
    """#666, §6.4: a success that formed no Canonical Revision (NO_CANONICAL_REVISION) leaves its
    revision `pending`; resending the same content opens no request, names that request and costs
    no intake token. The scan's rerun of the revision in flight makes it `queued` (first row)."""
    tokens = "SELECT tokens FROM intake_quota"
    async with api() as hr:
        _, finalized = await submit(hr, store, [A])
        ended = of(finalized.json(), "A")["request_id"]
        assert await record_outcome(conn, ended, "succeeded", None, None)
        error = (await hr.get(f"/v1/requests/{ended}")).json()["error"]
        # A full bucket: no refill can hide a token taken.
        await conn.execute("UPDATE intake_quota SET tokens = %s", (QUOTA_ITEMS,))
        before = await (await conn.execute(tokens)).fetchone()
        resent = (await hr.post("/v1/batches", json={"items": [A]})).json()
        after = await (await conn.execute(tokens)).fetchone()
        requests = await (await conn.execute("SELECT count(*) FROM request")).fetchone()
        [(uid, srv)] = await (
            await conn.execute(
                "SELECT document_uid, source_revision_id FROM request WHERE request_id = %s",
                (ended,),
            )
        ).fetchall()
        rerun, _ = await request(conn, uid, srv, initiator="operator")  # the scan's (§9, rule 3)
        during = (await hr.post("/v1/batches", json={"items": [A]})).json()

    assert error["reason"] == "NO_CANONICAL_REVISION"
    assert (of(resent, "A")["status"], of(resent, "A")["request_id"]) == ("unchanged", ended)
    assert requests == (1,)
    assert after == before == (QUOTA_ITEMS,)
    assert (of(during, "A")["status"], of(during, "A")["request_id"]) == ("queued", rerun)


async def test_a_revision_left_pending_by_a_withdrawn_version_sent_again_is_charged(
    platform, api, store, conn
):
    """#666's free resend is for a request stored `succeeded` only: one ended VERSION_WITHDRAWN
    also leaves its revision `pending`, and resending it before the scan's rerun takes a token."""
    tokens = "SELECT tokens FROM intake_quota"
    async with api() as hr:
        _, finalized = await submit(hr, store, [A])
        ended = of(finalized.json(), "A")["request_id"]
        assert await end_withdrawn(conn, ended)
        await conn.execute("UPDATE intake_quota SET tokens = %s", (QUOTA_ITEMS,))
        resent = (await hr.post("/v1/batches", json={"items": [A]})).json()
        after = await (await conn.execute(tokens)).fetchone()

    assert (of(resent, "A")["status"], of(resent, "A")["request_id"]) == ("unchanged", ended)
    assert after == (QUOTA_ITEMS - 1,)


async def test_concurrent_finalizations_of_one_new_document_admit_one(platform, api, store, conn):
    async with api() as hr:
        first = (await hr.post("/v1/batches", json={"items": [A]})).json()
        second = (await hr.post("/v1/batches", json={"items": [A]})).json()
        upload(store, first, [A])
        upload(store, second, [A])
        answers = await asyncio.gather(
            *(hr.post(f"/v1/batches/{b['batch_id']}/finalize") for b in (first, second))
        )

    reasons = sorted(str(a.json()["items"][0].get("error", {}).get("reason")) for a in answers)
    assert reasons == ["None", "STALE_DECLARATION"]
    assert await (await conn.execute("SELECT count(*) FROM document")).fetchone() == (1,)


async def test_concurrent_finalizations_of_one_batch_give_the_same_request(
    platform, api, store, conn
):
    async with api() as hr:
        declared = (await hr.post("/v1/batches", json={"items": [A]})).json()
        upload(store, declared, [A])
        answers = await asyncio.gather(
            *(hr.post(f"/v1/batches/{declared['batch_id']}/finalize") for _ in range(3))
        )

    assert {a.status_code for a in answers} == {202}
    assert len({of(a.json(), "A")["request_id"] for a in answers}) == 1
    assert await (await conn.execute("SELECT count(*) FROM request")).fetchone() == (1,)


async def test_concurrent_declarations_with_one_key_create_one_batch(platform, api, conn):
    async with api() as hr:
        answers = await asyncio.gather(
            *(
                hr.post("/v1/batches", json={"items": [A]}, headers={"idempotency-key": "k"})
                for _ in range(3)
            )
        )

    assert {a.status_code for a in answers} == {201}
    assert len({a.json()["batch_id"] for a in answers}) == 1
    assert await (await conn.execute("SELECT count(*) FROM batch")).fetchone() == (1,)


# A higher source_version with the same content is §6.4 and records the version (#258).
C2 = C1 | {"source_version": "2", "title": "Renamed", "metadata": {"km_folder": "HR"}}


async def test_a_higher_version_of_processed_content_is_unchanged_and_recorded(seeded, api, conn):
    async with api() as hr:
        seen = await shown(hr, "C")
        srv = await revision_of(hr, seen)
        refresh, _ = await request(conn, seen["document_uid"], srv, initiator="platform")
        await record_outcome(conn, refresh, "failed", {"reason": "X"}, datetime.now(UTC))
        before = await shown(hr, "C")
        current = await current_revision(conn, before["document_uid"])
        declared = await hr.post("/v1/batches", json={"items": [C2]})
        after = await shown(hr, "C")
        current_after = await current_revision(conn, before["document_uid"])

    entry = of(declared.json(), "C")
    assert entry["status"] == "unchanged" and "uploads" not in entry
    # #332, §6.4: the newest request a Document shows, which a platform refresh never is (§7.2)
    assert entry["request_id"] == before["latest"]["request_id"] == seen["latest"]["request_id"]
    assert refresh != seen["latest"]["request_id"]
    assert declared.json()["state"] == "finalized"
    assert after["latest"] == before["latest"] | {"source_version": "2"}
    assert (after["title"], after["metadata"]) == ("Renamed", {"km_folder": "HR"})
    # The time is the Source Revision's creation, which a version rewrite does not move (#268).
    assert current[2] is not None and current_after == current


async def shown(hr, document_id: str) -> dict[str, Any]:
    """The Document's record and its status together (§5.6)."""
    record = (await hr.get(f"/v1/documents/{document_id}")).json()
    return record | (await hr.get(f"/v1/documents/{document_id}/status")).json()


async def revision_of(hr, document: dict[str, Any]) -> str:
    """The latest Source Revision of a Document's status, as its request names it (§5.5)."""
    request_id = document["latest"]["request_id"]
    return (await hr.get(f"/v1/requests/{request_id}")).json()["source_revision_id"]


async def current_revision(conn, uid: str) -> tuple:
    """The Document's current (Source Revision, Canonical Revision, the Source Revision's
    creation time), which content reads carry (§5.9)."""
    cursor = await conn.execute(
        "SELECT d.current_source_revision_id, d.current_canonical_revision_id, s.created_at"
        " FROM document d JOIN source_revision s ON s.source_revision_id ="
        " d.current_source_revision_id WHERE d.document_uid = %s",
        (uid,),
    )
    [found] = await cursor.fetchall()
    return tuple(found)


async def resent_higher(api, store, conn, outcome: str | None) -> tuple[dict, str, dict]:
    """A at v1, its request left queued or processed to `outcome`, then the same files at v2:
    (v2's item, v1's request, the Document after)."""
    a2 = A | {"source_version": "2", "title": "Renamed", "metadata": {"km_folder": "HR"}}
    async with api() as hr:
        _, finalized = await submit(hr, store, [A])
        first = of(finalized.json(), "A")["request_id"]
        if outcome:
            await processed(conn, first, outcome)
        before = await shown(hr, "A")
        entry = of((await hr.post("/v1/batches", json={"items": [a2]})).json(), "A")
        after = await shown(hr, "A")
        revisions = (await revision_of(hr, before), await revision_of(hr, after))
    assert "uploads" not in entry
    assert revisions[0] == revisions[1]
    assert after["latest"]["source_version"] == "2"
    assert (after["title"], after["metadata"]) == ("Renamed", {"km_folder": "HR"})
    return entry, first, after


async def test_a_higher_version_of_content_in_processing_returns_its_request(
    platform, api, store, conn
):
    entry, first, _ = await resent_higher(api, store, conn, None)
    assert (entry["status"], entry["request_id"]) == ("queued", first)


async def test_a_higher_version_of_platform_failed_content_is_retried(platform, api, store, conn):
    entry, first, _ = await resent_higher(api, store, conn, "failed")
    async with api() as hr:
        retry = (await hr.get(f"/v1/requests/{entry['request_id']}")).json()
    assert entry["status"] == "queued" and entry["request_id"] != first
    assert retry["retry_of"] == first


async def test_a_higher_version_of_rejected_content_is_unchanged_and_still_rejected(
    platform, api, store, conn
):
    entry, _, after = await resent_higher(api, store, conn, "rejected")
    assert entry["status"] == "unchanged"
    assert (after["latest"]["state"], after["latest"]["source_version"]) == ("failed", "2")
    assert after["latest"]["error"]["metadata"]["cause"] == "source"


def c(version: str, content: str) -> dict[str, Any]:
    return C1 | {"source_version": version, "files": [file("c.pdf", content, PDF)]}


async def test_later_items_are_ordered_against_the_recorded_version(seeded, api):
    async with api() as hr:
        recorded = of((await hr.post("/v1/batches", json={"items": [C2]})).json(), "C")
        assert recorded["status"] == "unchanged"
        answers = [
            of((await hr.post("/v1/batches", json={"items": [i]})).json(), "C")
            for i in (c("1", "c-x"), c("2", "c-x"), c("3", "c-x"))
        ]
    assert [a.get("error", {}).get("reason") for a in answers] == [
        "STALE_SOURCE_VERSION",
        "VERSION_CONFLICT",
        None,
    ]
    assert answers[2]["status"] == "declared" and answers[2]["uploads"]


async def test_the_recorded_version_only_grows_and_a_rejected_item_leaves_it(seeded, api):
    c3 = C1 | {"source_version": "3"}
    async with api() as hr:
        await hr.post("/v1/batches", json={"items": [c3]})
        lower = await hr.post("/v1/batches", json={"items": [C2]})
        unbound = await hr.post(
            "/v1/batches", json={"items": [C1 | {"source_version": "4", "resources": ["fin"]}]}
        )
        latest = (await hr.get("/v1/documents/C/status")).json()["latest"]

    assert lower.json()["items"][0]["error"]["reason"] == "STALE_SOURCE_VERSION"
    assert unbound.json()["items"][0]["error"]["reason"] == "BINDING_CONFLICT"
    assert latest["source_version"] == "3"


async def test_finalization_rechecks_a_higher_version_against_the_then_latest_content(
    seeded, api, store
):
    async with api() as hr:
        later = (await hr.post("/v1/batches", json={"items": [c("3", "c-y")]})).json()
        upload(store, later, [c("3", "c-y")])
        _, earlier = await submit(hr, store, [c("2", "c-y")])
        finalized = await hr.post(f"/v1/batches/{later['batch_id']}/finalize")
        document = await shown(hr, "C")
        revision = await revision_of(hr, document)

    entry, admitted = of(finalized.json(), "C"), of(earlier.json(), "C")
    assert (entry["status"], entry["request_id"]) == ("queued", admitted["request_id"])
    assert revision == admitted["source_revision_id"]
    assert (document["latest"]["source_version"], document["latest"]["request_id"]) == (
        "3", admitted["request_id"]
    )  # fmt: skip


async def test_an_item_waiting_for_the_document_is_ordered_against_the_version_recorded_meanwhile(
    seeded, api, conn, dsn
):
    """The holder stands in for a concurrent finalization that records v3 under the document's
    lock while the declaration of v2 waits for it."""
    async with await psycopg.AsyncConnection.connect(dsn) as holder, api() as hr:
        async with holder.transaction():
            await holder.execute("SELECT 1 FROM document WHERE document_id = 'C' FOR UPDATE")
            await holder.execute(
                "UPDATE source_revision SET source_version = '3' WHERE document_uid ="
                " (SELECT document_uid FROM document WHERE document_id = 'C')"
            )
            waiting = asyncio.create_task(hr.post("/v1/batches", json={"items": [C2]}))
            for _ in range(100):
                row = await (
                    await conn.execute(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE wait_event_type = 'Lock' AND datname = current_database()"
                    )
                ).fetchone()
                if row and row[0]:
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("the declaration never waited for the document")
        declared = await waiting
        latest = (await hr.get("/v1/documents/C/status")).json()["latest"]

    assert declared.json()["items"][0]["error"]["reason"] == "STALE_SOURCE_VERSION"
    assert latest["source_version"] == "3"


async def test_concurrent_finalizations_of_one_document_admit_one_and_keep_the_higher_version(
    seeded, api, store
):
    items = [c("2", "c-y"), c("3", "c-y")]
    async with api() as hr:
        declared = [(await hr.post("/v1/batches", json={"items": [i]})).json() for i in items]
        for body, i in zip(declared, items, strict=True):
            upload(store, body, [i])
        answers = await asyncio.gather(
            *(hr.post(f"/v1/batches/{body['batch_id']}/finalize") for body in declared)
        )
        latest = (await hr.get("/v1/documents/C/status")).json()["latest"]

    entries = [of(a.json(), "C") for a in answers]
    # v2 first: v3 is §6.4 and returns v2's request. v3 first: v2 is stale.
    assert {e.get("request_id") for e in entries} - {None} == {latest["request_id"]}
    assert latest["source_version"] == "3"


async def test_a_resend_and_the_scan_at_once_leave_one_active_request(
    platform, api, store, conn, dsn
):
    async with api() as hr:
        _, finalized = await submit(hr, store, [A])
        srv = of(finalized.json(), "A")["source_revision_id"]
        for _ in range(5):
            [(active,)] = await (
                await conn.execute("SELECT request_id FROM request WHERE state = 'queued'")
            ).fetchall()
            await processed(conn, active, "failed")  # retryable
            await conn.execute("UPDATE request SET terminal_at = now() - interval '1 hour'")
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other:
                await asyncio.gather(
                    hr.post("/v1/batches", json={"items": [A]}), scan.run(other, datetime.now(UTC))
                )
            cursor = await conn.execute(
                "SELECT count(*) FROM request WHERE source_revision_id = %s AND state = 'queued'",
                (srv,),
            )
            assert await cursor.fetchone() == (1,)


async def test_an_item_follows_the_state_its_request_shows(platform, api, store, conn):
    """#332 (§5.4): processing while the request waits for its projections, cancelled once the
    Document is deleted."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="hr-km", projections=["retrieval"]
    )
    async with api() as hr:
        declared, finalized = await submit(hr, store, [A])
        await processed(conn, of(finalized.json(), "A")["request_id"], "accepted")
        waits = (await hr.get(f"/v1/batches/{declared['batch_id']}")).json()
        await hr.delete("/v1/documents/A")
        deleted = (await hr.get(f"/v1/batches/{declared['batch_id']}")).json()

    assert (of(waits, "A")["status"], waits["counts"]) == ("processing", {"processing": 1})
    assert (of(deleted, "A")["status"], deleted["counts"]) == ("cancelled", {"cancelled": 1})
