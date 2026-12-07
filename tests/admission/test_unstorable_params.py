"""Path and query parameters holding U+0000, which PostgreSQL's text cannot hold (#458, admission
spec §4): no route answers 500. A path parameter answers as an identifier that does not exist,
the route's own answer; a query parameter is 400 INVALID_ARGUMENT."""

import logging
import uuid

import httpx
import pytest
from fastapi.routing import iter_route_contexts
from prometheus_client import REGISTRY
from psycopg_pool import AsyncConnectionPool

from kp_admission.api import SourceCredential, app
from kp_admission.authz import AllowAll
from tests.admission.support import INTAKE, PIPELINES, digest
from tests.admission.test_status import report

pytestmark = pytest.mark.docker

NUL = "a%00b"
SOURCE = SourceCredential.model_validate(
    {"credential_id": "s1-1", "tenant_id": "t1", "source_id": "s1",
     "scopes": ["submit", "manage_relations"]}
)  # fmt: skip
# The registered caller of each prefix: the Source, a PEP, canonical processing, a projection.
TOKENS = {"/v1/": "s1", "/read/": "pep", "/report/": "canonical", "/handoff/": "retrieval"}


@pytest.fixture
async def api(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(
            AllowAll(pool),
            {digest("pep"): "retrieval"},
            {digest("s1"): SOURCE},
            pool,
            INTAKE,
            pipelines={digest(track): p for track, p in PIPELINES.items()},
        )
        transport = httpx.ASGITransport(application)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            client.app = application  # type: ignore[attr-defined]
            yield client


async def call(api: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    token = next(t for prefix, t in TOKENS.items() if path.startswith(prefix))
    return await api.request(
        method, path, headers={"authorization": f"Bearer {token}"} | kwargs.pop("headers", {}),
        **kwargs,
    )  # fmt: skip


def answer(response: httpx.Response) -> tuple[int, dict]:
    return response.status_code, response.json()["error"]


ARTIFACT = f"artifacts/{'0' * 64}/figure.png"
# (method, path with %00, the same path with a well-formed identifier that does not exist)
UNKNOWN_IDENTIFIER = {
    "get_document": ("GET", "/v1/documents/{}", "absent"),
    "delete_document": ("DELETE", "/v1/documents/{}", "absent"),
    "get_batch": ("GET", "/v1/batches/{}", "bat_absent"),
    "finalize": ("POST", "/v1/batches/{}/finalize", "bat_absent"),
    "upload_file": ("PUT", "/v1/batches/{}/items/0/files/paper.pdf", "bat_absent"),
    "get_request": ("GET", "/v1/requests/{}", "req_absent"),
    "get_resource": ("GET", "/v1/resources/{}", "absent"),
    "delete_resource": ("DELETE", "/v1/resources/{}", "absent"),
    "read_document": ("GET", "/read/v1/documents/{}", "doc_absent"),
    "read_content document_uid": ("GET", "/read/v1/documents/{}/revisions/crv_1", "doc_absent"),
    "read_content canonical_revision_id": (
        "GET", "/read/v1/documents/doc_1/revisions/{}", "crv_absent"
    ),
    "read_artifact document_uid": ("GET", f"/read/v1/documents/{{}}/revisions/crv_1/{ARTIFACT}",
                                    "doc_absent"),
    "read_artifact canonical_revision_id": (
        "GET", f"/read/v1/documents/doc_1/revisions/{{}}/{ARTIFACT}", "crv_absent"
    ),
}  # fmt: skip


@pytest.mark.parametrize(
    ("method", "template", "absent"), UNKNOWN_IDENTIFIER.values(), ids=list(UNKNOWN_IDENTIFIER)
)
async def test_a_path_identifier_holding_nul_answers_as_one_that_does_not_exist(
    api, method, template, absent
):
    body = {"content": b"x"} if method == "PUT" else {}

    held = await call(api, method, template.format(NUL), **body)
    unknown = await call(api, method, template.format(absent), **body)

    assert held.status_code == 404, held.text
    assert answer(held) == answer(unknown)


async def test_a_resource_key_holding_nul_is_not_registered_but_malformed(api):
    """A key PUT cannot take is 400, as one over 200 characters (authorization guide §4.7)."""
    held = await call(api, "PUT", f"/v1/resources/{NUL}")
    too_long = await call(api, "PUT", f"/v1/resources/{'k' * 201}")

    assert held.status_code == too_long.status_code == 400
    error = held.json()["error"]
    assert (error["status"], error["details"][0]["reason"]) == ("INVALID_ARGUMENT",) * 2
    assert error["message"].startswith("key: ") and "a\x00b" not in error["message"]
    assert (await call(api, "GET", "/v1/resources")).json()["resources"] == []


async def test_a_lone_surrogate_cannot_arrive_the_url_decoding_replaces_it(api):
    """Invalid UTF-8 in a URL decodes to U+FFFD, which PostgreSQL stores: an ordinary unknown id."""
    held = await call(api, "GET", "/v1/documents/a%ED%A0%80b")

    assert answer(held) == answer(await call(api, "GET", "/v1/documents/absent"))


QUERIES = {
    "resource_id": "/v1/documents?resource_id={}",
    "page_token": "/v1/documents?page_token={}/doc_1",
    "projection": "/v1/documents?projection={}",
    "page_token of resources": "/v1/resources?page_token={}",
}


@pytest.mark.parametrize("template", QUERIES.values(), ids=list(QUERIES))
async def test_a_query_parameter_holding_nul_is_invalid(api, template):
    response = await call(api, "GET", template.format(NUL))

    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert (error["status"], error["details"][0]["reason"]) == ("INVALID_ARGUMENT",) * 2
    name = template.split("?")[1].split("=")[0]
    assert error["message"].startswith(f"{name}: ") and "a\x00b" not in error["message"]


async def test_a_query_parameter_the_route_does_not_declare_is_ignored(api):
    response = await call(api, "GET", f"/v1/documents?unused={NUL}")

    assert response.status_code == 200, response.text


async def test_a_reference_holding_nul_is_no_artifact_before_anything_else(api):
    """§5.9: a reference of the wrong form answers ARTIFACT_NOT_FOUND before any other row."""
    held = await call(api, "GET", f"/read/v1/documents/{NUL}/revisions/{NUL}/artifacts/{NUL}")
    malformed = await call(
        api, "GET", "/read/v1/documents/doc_1/revisions/crv_1/artifacts/figure.png"
    )

    assert held.status_code == 404, held.text
    assert answer(held) == answer(malformed)
    assert malformed.json()["error"]["details"][0]["reason"] == "ARTIFACT_NOT_FOUND"


async def test_a_status_report_of_a_request_id_holding_nul_is_no_such_request(api):
    """§7.3: a request that does not exist is 404; the body names the same request."""

    async def send(request_id: str) -> httpx.Response:
        path = f"/report/v1/requests/{request_id}/status-reports"
        body = report(httpx.URL(f"http://api/{request_id}").path[1:], 1, "index", "running")
        return await call(api, "POST", path, json=body)

    held = await send(NUL)

    assert held.status_code == 404, held.text
    assert answer(held) == answer(await send("req_absent"))


def parameters() -> list[tuple[str, str, str, str]]:
    """(method, path, the parameter that holds U+0000, where) for every path and query parameter
    of every route the app serves, from its route table: a route added later is walked too."""
    unopened = AsyncConnectionPool("host=127.0.0.1 port=9", open=False)
    application = app(AllowAll(unopened), {}, {}, unopened, INTAKE)
    walked = []
    for route in iter_route_contexts(application.routes):
        dependant, template = getattr(route.original_route, "dependant", None), route.path_format
        if dependant is None or template is None:  # /openapi.json
            continue
        plain = {
            p.alias: "0" if p.field_info.annotation is int else "x" for p in dependant.path_params
        }
        for method in route.methods or ():
            for p in dependant.path_params:
                path = template.format_map(plain | {p.alias: NUL})
                walked.append((method, path, p.alias, "path"))
            for p in dependant.query_params:
                path = template.format_map(plain) + f"?{p.alias}={NUL}"
                walked.append((method, path, p.alias, "query"))
    return walked


@pytest.mark.parametrize(("method", "path", "name", "where"), parameters(), ids=str)
async def test_every_parameter_of_every_route_holding_nul_is_answered_before_its_body(
    api, method, path, name, where
):
    """Not 500, and judged before the body: an empty one would be 400 at the body otherwise."""
    response = await call(api, method, path, **({} if method == "GET" else {"json": {}}))

    assert response.status_code in (400, 404), response.text
    assert not response.json()["error"]["message"].startswith("body.")


CONTENT = "/read/v1/documents/{}/revisions/{}"
READS = {
    "content, document_uid": ("content", CONTENT, "uid"),
    "content, canonical_revision_id": ("content", CONTENT, "crv"),
    "artifact, document_uid": ("artifact", f"{CONTENT}/{ARTIFACT}", "uid"),
    "artifact, canonical_revision_id": ("artifact", f"{CONTENT}/{ARTIFACT}", "crv"),
}


@pytest.mark.parametrize(("kind", "template", "held"), READS.values(), ids=list(READS))
async def test_a_read_of_an_identifier_holding_nul_is_counted_and_logged_as_a_miss(
    api, caplog, kind, template, held
):
    """§5.9's reads keep their contract: the miss's answer, count and log line."""
    other = uuid.uuid4().hex  # the identifier that does not hold U+0000 selects the log line
    uid, crv = (NUL, f"crv_{other}") if held == "uid" else (f"doc_{other}", NUL)
    labels = {"kind": kind, "result": "not_found"}
    before = REGISTRY.get_sample_value("kp_canonical_reads_total", labels) or 0.0

    with caplog.at_level(logging.INFO, logger="kp_admission.content"):
        response = await call(api, "GET", template.format(uid, crv))

    assert response.status_code == 404, response.text
    assert REGISTRY.get_sample_value("kp_canonical_reads_total", labels) == before + 1
    [line] = [
        r for r in caplog.records
        if other in str(r.__dict__.get("correlation", {}).values())
    ]  # fmt: skip
    assert line.getMessage() == "canonical read not_found"
