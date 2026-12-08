"""Path and query parameters holding U+0000, which PostgreSQL's text cannot hold (#458, admission
spec §4): no route answers 500. Outside /read/v1/ such a parameter is 400 INVALID_ARGUMENT,
judged after the credential and before the route's other checks; the reads answer it as an
identifier that does not exist."""

import logging
import uuid

import httpx
import pytest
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
TOKENS = {
    "/v1/": "s1", "/read/": "pep", "/report/": "canonical", "/handoff/": "retrieval",
    "/authz/": "pep", "/healthz": "anyone",
}  # fmt: skip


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
            yield client


async def call(api: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    token = next((t for prefix, t in TOKENS.items() if path.startswith(prefix)), None)
    assert token, f"add the registered caller of the prefix of {path} to TOKENS"
    return await api.request(
        method, path, headers={"authorization": f"Bearer {token}"} | kwargs.pop("headers", {}),
        **kwargs,
    )  # fmt: skip


def answer(response: httpx.Response) -> tuple[int, dict]:
    return response.status_code, response.json()["error"]


def invalid(response: httpx.Response) -> str:
    """The message of a 400 INVALID_ARGUMENT, which never repeats the value."""
    assert response.status_code == 400, response.text
    error = response.json()["error"]
    assert (error["status"], error["details"][0]["reason"]) == ("INVALID_ARGUMENT",) * 2
    assert "a\x00b" not in response.text and "a\\u0000b" not in response.text
    return error["message"]


ARTIFACT = f"artifacts/{'0' * 64}/figure.png"
# (method, path with %00, the parameter that holds it), outside /read/v1/
REFUSED = {
    "get_document": ("GET", "/v1/documents/{}", "document_id"),
    "delete_document": ("DELETE", "/v1/documents/{}", "document_id"),
    "get_batch": ("GET", "/v1/batches/{}", "batch_id"),
    "finalize": ("POST", "/v1/batches/{}/finalize", "batch_id"),
    "upload_file batch_id": ("PUT", "/v1/batches/{}/items/0/files/paper.pdf", "batch_id"),
    "upload_file path": ("PUT", "/v1/batches/bat_1/items/0/files/{}", "path"),
    "get_request": ("GET", "/v1/requests/{}", "request_id"),
    "register_resource": ("PUT", "/v1/resources/{}", "key"),
    "get_resource": ("GET", "/v1/resources/{}", "key"),
    "delete_resource": ("DELETE", "/v1/resources/{}", "key"),
    "get_document_canonical": ("GET", "/v1/documents/{}/canonical", "document_id"),
    "get_canonical": ("GET", "/v1/canonical/{}", "document_uid"),
    "get_canonical_revision": ("GET", "/v1/canonical/doc_1/revisions/{}", "canonical_revision_id"),
    "get_canonical_artifact": ("GET", "/v1/canonical/doc_1/artifacts/{}", "reference"),
    "get_document_artifact": ("GET", "/v1/documents/{}/canonical/artifacts/a", "document_id"),
    "get_canonical_revision_artifact": (
        "GET",
        "/v1/canonical/doc_1/revisions/crv_1/artifacts/{}",
        "reference",
    ),
    "report_status": ("POST", "/report/v1/requests/{}/status-reports", "request_id"),
}


@pytest.mark.parametrize(("method", "template", "name"), REFUSED.values(), ids=list(REFUSED))
async def test_a_path_parameter_holding_nul_is_invalid(api, method, template, name):
    """As a parameter over its length limit is, whatever the body or Content-Length."""
    if template.startswith("/report/"):  # a full report naming the same request
        body = {"json": report("a\x00b", 1, "index", "running")}
    else:
        body = {"content": b"x"} if method == "PUT" else {}

    response = await call(api, method, template.format(NUL), **body)

    assert invalid(response) == f"path.{name}: holds U+0000"


async def test_nul_is_judged_after_the_credential_and_before_the_rest_as_a_length_limit_is(dsn):
    """401 first; then a credential without the scope gets 400, as for an id over its limit."""
    no_submit = SOURCE.model_copy(update={"scopes": frozenset({"manage_relations"})})
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(AllowAll(pool), {}, {digest("s1"): no_submit}, pool, INTAKE)
        transport = httpx.ASGITransport(application)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as api:
            unknown = await call(api, "GET", "/v1/documents/absent")
            too_long = await call(api, "GET", f"/v1/documents/{'d' * 257}")
            held = await call(api, "GET", f"/v1/documents/{NUL}")
            both = await call(api, "GET", f"/v1/documents/{'d' * 257}{NUL}")
            anonymous = await api.get(f"/v1/documents/{NUL}")

    assert unknown.status_code == 403
    assert too_long.status_code == held.status_code == both.status_code == 400
    assert invalid(held) == invalid(both) == "path.document_id: holds U+0000"
    assert anonymous.status_code == 401


async def test_invalid_utf8_in_a_url_arrives_as_u_fffd_an_ordinary_identifier(api):
    """A lone surrogate cannot arrive: decoding a URL replaces invalid UTF-8 with U+FFFD."""
    held = await call(api, "GET", "/v1/documents/a%ED%A0%80b")

    assert answer(held) == answer(await call(api, "GET", "/v1/documents/absent"))


QUERIES = {
    "resource_id": ("/v1/documents?resource_id={}", "query.resource_id: holds U+0000"),
    "page_token": ("/v1/documents?page_token={}/doc_1", "query.page_token: holds U+0000"),
    "projection": ("/v1/documents?projection={}", "query.projection: holds U+0000"),
    "page_token of resources": ("/v1/resources?page_token={}", "query.page_token: holds U+0000"),
    "undeclared": ("/v1/documents?unused={}", "query.unused: holds U+0000"),
    "a name not repeated": ("/v1/documents?a%20b%22={}", "query: a parameter holds U+0000"),
}


@pytest.mark.parametrize(("template", "message"), QUERIES.values(), ids=list(QUERIES))
async def test_a_query_parameter_holding_nul_is_invalid(api, template, message):
    """Declared or not; its name is repeated only when it is a short identifier."""
    response = await call(api, "GET", template.format(NUL))

    assert invalid(response) == message


# (path with %00, the same path with a well-formed identifier that does not exist)
UNKNOWN_IDENTIFIER = {
    "read_document": ("/read/v1/documents/{}", "doc_absent"),
    "read_content document_uid": ("/read/v1/documents/{}/revisions/crv_1", "doc_absent"),
    "read_content canonical_revision_id": ("/read/v1/documents/doc_1/revisions/{}", "crv_absent"),
    "read_artifact document_uid": (f"/read/v1/documents/{{}}/revisions/crv_1/{ARTIFACT}",
                                    "doc_absent"),
    "read_artifact canonical_revision_id": (
        f"/read/v1/documents/doc_1/revisions/{{}}/{ARTIFACT}", "crv_absent"
    ),
}  # fmt: skip


@pytest.mark.parametrize(
    ("template", "absent"), UNKNOWN_IDENTIFIER.values(), ids=list(UNKNOWN_IDENTIFIER)
)
async def test_a_read_of_an_identifier_holding_nul_answers_as_one_that_does_not_exist(
    api, template, absent
):
    held = await call(api, "GET", template.format(NUL))

    assert held.status_code == 404, held.text
    assert answer(held) == answer(await call(api, "GET", template.format(absent)))


async def test_a_reference_holding_nul_is_no_artifact_before_anything_else(api):
    """§5.9: a reference of the wrong form answers ARTIFACT_NOT_FOUND before any other row."""
    held = await call(api, "GET", f"/read/v1/documents/{NUL}/revisions/{NUL}/artifacts/{NUL}")
    malformed = await call(
        api, "GET", "/read/v1/documents/doc_1/revisions/crv_1/artifacts/figure.png"
    )

    assert held.status_code == 404, held.text
    assert answer(held) == answer(malformed)
    assert malformed.json()["error"]["details"][0]["reason"] == "ARTIFACT_NOT_FOUND"


def walk() -> list[tuple[str, str, str, str]]:
    """(method, path, where, the parameter holding U+0000) for every path and query parameter of
    every operation in the app's OpenAPI document, dependencies' parameters included: a route
    added later is walked too. The one route hidden from the schema is /openapi.json, FastAPI's
    own, which takes no parameter and reads no database. The reads' lookups are proved by the
    explicit tests above: the walk's artifact reference is of the wrong form and answers first.

    shortcut: a route with include_in_schema=False, or a mounted app, is not walked; check one
    by hand when the first is added."""
    unopened = AsyncConnectionPool("host=127.0.0.1 port=9", open=False)
    paths = app(AllowAll(unopened), {}, {}, unopened, INTAKE).openapi()["paths"]
    walked = []
    for template, operations in paths.items():
        for method, operation in operations.items():
            parameters = [p for p in operation.get("parameters", []) if p["in"] != "header"]
            plain = {
                p["name"]: "0" if p["schema"].get("type") == "integer" else "x"
                for p in parameters
                if p["in"] == "path"
            }
            for p in parameters:
                path = template.format_map(plain | ({p["name"]: NUL} if p["in"] == "path" else {}))
                query = f"?{p['name']}={NUL}" if p["in"] == "query" else ""
                walked.append((method.upper(), path + query, p["in"], p["name"]))
            # A parameter the route does not declare, which every operation can be sent.
            unused = f"?unused={NUL}"
            walked.append((method.upper(), template.format_map(plain) + unused, "query", "unused"))
    return walked


WALKED = walk()
# Operations the walk must find, so that it cannot pass by finding nothing.
FLOOR = {
    ("GET", "/v1/documents/{}"),
    ("DELETE", "/v1/documents/{}"),
    ("GET", "/v1/documents"),
    ("PUT", "/v1/resources/{}"),
    ("PUT", "/v1/batches/{}/items/0/files/x"),
    ("POST", "/report/v1/requests/{}/status-reports"),
    ("GET", "/read/v1/documents/{}"),
    ("GET", "/read/v1/documents/x/revisions/{}/artifacts/x"),
    ("POST", "/v1/batches"),
    ("POST", "/authz/v1/check"),
    ("POST", "/handoff/v1/offers"),
    ("GET", "/healthz"),
}


def test_the_walk_finds_the_route_table():
    found = {(method, path.replace(NUL, "{}").split("?")[0]) for method, path, *_ in WALKED}

    assert FLOOR <= found
    assert len(WALKED) >= 51


@pytest.mark.parametrize(("method", "path", "where", "name"), WALKED, ids=str)
async def test_every_parameter_of_every_route_holding_nul_is_refused_or_a_read_miss(
    api, method, path, where, name
):
    """400 naming the parameter outside /read/v1/, judged before the body (an empty one would be
    400 at the body otherwise); a read answers as for an identifier that does not exist."""
    response = await call(api, method, path, **({} if method == "GET" else {"json": {}}))

    if not path.startswith("/read/v1/"):
        assert invalid(response) == f"{where}.{name}: holds U+0000"
        domain = "authz" if path.startswith("/authz/") else "admission"
        assert response.json()["error"]["details"][0]["domain"] == f"{domain}.knowledge-platform"
        return
    absent = await call(api, method, path.replace(NUL, "absent"))
    assert response.status_code == 404, response.text
    assert answer(response) == answer(absent)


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


async def test_the_authz_api_refuses_nul_with_the_error_its_own_400s_carry(api):
    """Its domain is authz.knowledge-platform, as for a body that fails validation."""
    held = await call(api, "POST", f"/authz/v1/check?unused={NUL}", json={})
    malformed = await call(api, "POST", "/authz/v1/check", json={})

    assert held.status_code == malformed.status_code == 400
    held_error, own = held.json()["error"], malformed.json()["error"]
    assert held_error.pop("message") == "query.unused: holds U+0000"
    own.pop("message")
    assert held_error == own
