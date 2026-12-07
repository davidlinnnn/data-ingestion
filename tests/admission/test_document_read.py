"""A Document's catalog fields and Source Metadata read by a projection (#443, admission spec §5.9):
`GET /read/v1/documents/{document_uid}` answers the current `title`, `source_url` and `metadata`
to the registered service identities that read Canonical content, through the real declaration,
deletion and handoff on a real database."""

# ruff: noqa: F811 (the fixtures of test_deletion, imported, are test parameters)

from datetime import UTC, datetime

import httpx
import pytest
from prometheus_client import REGISTRY
from psycopg_pool import AsyncConnectionPool

from kp_admission import handoff, knowledge_profile
from kp_admission.api import app
from kp_admission.authz import AllowAll
from kp_admission.batches import Intake
from kp_sdk.projection import ProjectionClient
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import digest
from tests.admission.test_batches import (
    CREDENTIALS,
    PDF,
    SOURCES,
    A,
    as_sent,
    declare_raw,
    file,
    item,
    of,
    processed,
    submit,
    upload,
)
from tests.admission.test_deletion import api, platform, pool, store  # noqa: F401 (fixtures)
from tests.admission.test_handoff import acknowledged, take

pytestmark = pytest.mark.docker

READER = "retrieval"  # a projection, registered for the /read/v1/ routes


def reason(response: httpx.Response) -> str:
    return response.json()["error"]["details"][0]["reason"]


async def accepted_uids(api, store, conn, *items: dict) -> list[str]:
    """Declares, uploads and finalizes `items` as hr-km, each accepted; their document_uids."""
    async with api() as hr:
        declared, finalized = await submit(hr, store, list(items))
    for entry in finalized.json()["items"]:
        await processed(conn, entry["request_id"], "accepted")
    return [of(declared, i["document_id"])["document_uid"] for i in items]


async def test_a_projection_reads_the_declared_title_source_url_and_metadata_and_null_if_unsent(
    platform, api, store, conn
):
    full = A | {"source_url": "https://km/a", "metadata": {"km_folder": "HR", "owner": "ops"}}
    bare = item("B", "1", file("b.pdf", "b-1", PDF))
    a, b = await accepted_uids(api, store, conn, full, bare)
    counted = {"operation": "read_document", "status": "200"}
    before = REGISTRY.get_sample_value("kp_api_calls_total", counted) or 0.0
    async with api(READER) as reader:
        read_a = await reader.get(f"/read/v1/documents/{a}")
        read_b = await reader.get(f"/read/v1/documents/{b}")

    assert (read_a.status_code, read_a.headers["content-type"]) == (200, "application/json")
    assert read_a.json() == {
        "title": "Travel",
        "source_url": "https://km/a",
        "metadata": {"km_folder": "HR", "owner": "ops"},
    }
    assert read_a.headers["x-trace-id"]
    assert read_b.json() == {"title": None, "source_url": None, "metadata": None}
    assert REGISTRY.get_sample_value("kp_api_calls_total", counted) == before + 2


# Eight levels (the object, then seven arrays), both ends of a signed 64-bit integer, a decimal
# beyond a double's precision, one past 1e16, and a key repeated (§6.5, §11, #455).
RAW = (
    '{"o": {"a": [1, {"b": [true, null, {"c": "x"}]}]}, "deep": [[[[[[["x"]]]]]]],'
    ' "i": 9223372036854775807, "n": -9223372036854775808, "d": 3.14159265358979323846,'
    ' "x": 1e22, "k": 1, "k": 2}'
)
READ_BACK = {
    "o": {"a": [1, {"b": [True, None, {"c": "x"}]}]},
    "deep": [[[[[[["x"]]]]]]],
    "i": 2**63 - 1,
    "n": -(2**63),
    "d": 3.141592653589793,
    "x": 10**22,
    "k": 2,
}


@pytest.fixture
async def sdk(pool, store):
    """The SDK's read side as the projection, on its own copy of the api over the same database."""
    application = app(
        AllowAll(pool), {digest(READER): READER}, CREDENTIALS, pool, Intake(store, SOURCES)
    )
    client = ProjectionClient("http://api", READER, transport=httpx.ASGITransport(application))
    yield client
    await client.aclose()


async def test_nested_metadata_declared_through_the_batch_reads_back_in_the_stored_form(
    platform, api, store, conn, sdk
):
    """§5.9: the read returns `metadata` in §6.5's stored form, as `GET /v1/documents/{id}`
    does: an integer exact, a decimal the nearest double, the last of a repeated key."""
    async with api() as hr:
        declared = await declare_raw(hr, [A | {"metadata": "@raw"}], RAW)
        assert declared.status_code == 201, declared.text
        upload(store, declared.json(), [A])
        await hr.post(f"/v1/batches/{declared.json()['batch_id']}/finalize")
        source_view = (await hr.get("/v1/documents/A")).json()["metadata"]
    uid = of(declared.json(), "A")["document_uid"]
    async with api(READER) as reader:
        read = await reader.get(f"/read/v1/documents/{uid}")
    through_sdk = await sdk.document_fields(uid)

    assert read.status_code == 200, read.text
    assert as_sent(read.json()["metadata"]) == as_sent(READ_BACK) == as_sent(source_view)
    assert as_sent(through_sdk.metadata) == as_sent(READ_BACK)
    assert (read.json()["title"], through_sdk.title) == ("Travel", "Travel")


async def test_a_declaration_that_changes_only_the_fields_offers_nothing_and_the_read_sees_it(
    platform, api, store, conn
):
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="hr-km", projections=[READER]
    )
    [uid] = await accepted_uids(api, store, conn, A)
    now = datetime.now(UTC)
    [write] = await take(conn, now)
    await acknowledged(conn, write, now)
    seq = await record_seq(conn, uid)

    again = A | {"title": "Trips", "metadata": {"km_folder": "Travel"}}
    async with api() as hr:
        declared = (await hr.post("/v1/batches", json={"items": [again]})).json()
        async with api(READER) as reader:
            read = await reader.get(f"/read/v1/documents/{uid}")

    assert of(declared, "A")["status"] == "unchanged"
    assert await take(conn, datetime.now(UTC)) == []
    assert await record_seq(conn, uid) == seq
    assert read.json() == {
        "title": "Trips",
        "source_url": None,
        "metadata": {"km_folder": "Travel"},
    }


async def record_seq(conn, uid: str) -> int:
    [(seq,)] = await (
        await conn.execute("SELECT seq FROM handoff_record WHERE document_uid = %s", (uid,))
    ).fetchall()
    return seq


async def test_a_deleted_document_is_410_and_an_unknown_one_404(platform, api, store, conn):
    [uid] = await accepted_uids(api, store, conn, A | {"metadata": {"k": "v"}})
    async with api() as hr:
        assert (await hr.delete("/v1/documents/A")).status_code == 202
    async with api(READER) as reader:
        deleted = await reader.get(f"/read/v1/documents/{uid}")
        unknown = await reader.get("/read/v1/documents/doc_unknown")

    assert (deleted.status_code, deleted.json()["error"]["status"], reason(deleted)) == (
        410, "FAILED_PRECONDITION", "DOCUMENT_DELETED"
    )  # fmt: skip
    assert "Travel" not in deleted.text
    assert (unknown.status_code, unknown.json()["error"]["status"], reason(unknown)) == (
        404, "NOT_FOUND", "DOCUMENT_NOT_FOUND"
    )  # fmt: skip


@pytest.mark.parametrize("token", [None, "hr-km", "not-registered"])
async def test_a_call_without_a_read_identity_is_refused_as_the_content_read_is(
    platform, api, store, conn, token
):
    [uid] = await accepted_uids(api, store, conn, A)
    async with api(token or "") as caller:
        if token is None:
            caller.headers.pop("authorization")
        fields = await caller.get(f"/read/v1/documents/{uid}")
        content = await caller.get(f"/read/v1/documents/{uid}/revisions/crv_x")

    assert [(r.status_code, reason(r)) for r in (fields, content)] == [(401, "UNAUTHENTICATED")] * 2
    assert "Travel" not in fields.text


async def test_a_read_while_the_database_is_down_is_a_503_that_says_when_to_retry(store):
    down = AsyncConnectionPool("host=127.0.0.1 port=9", timeout=0.5, open=False)
    await down.open(wait=False)
    try:
        peps = {digest(READER): READER}
        application = app(FakeAuthorizer(), peps, CREDENTIALS, down, Intake(store))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {READER}"},
        ) as reader:
            response = await reader.get("/read/v1/documents/doc_1")
    finally:
        await down.close()

    assert (response.status_code, reason(response)) == (503, "UNAVAILABLE")
    assert response.headers["retry-after"] == "1"


async def test_the_openapi_document_has_the_read_with_its_errors(api):
    async with api(READER) as reader:
        paths = (await reader.get("/openapi.json")).json()["paths"]

    operation = paths["/read/v1/documents/{document_uid}"]["get"]
    assert operation["operationId"].startswith("read_document")
    assert {"200", "4XX", "404", "410", "503"} <= set(operation["responses"])
    assert "DOCUMENT_NOT_FOUND" in operation["responses"]["404"]["description"]
    assert "DOCUMENT_DELETED" in operation["responses"]["410"]["description"]


def test_the_offer_carries_identifiers_only():
    """#443: the offer is as on dev; the fields are read through the route above."""
    assert set(handoff.Offer.model_fields) == {
        "token", "document_uid", "resource_id", "action", "kind", "source_revision_id",
        "canonical_revision_id",
    }  # fmt: skip
