"""The Source-facing OpenAPI document (#526): docs/api/openapi-v1.json holds only the /v1/
routes, says what each one takes and answers, and is what the app generates now."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
from psycopg_pool import AsyncConnectionPool
from temporalio.client import WorkflowExecutionStatus

from kp_admission import deletion, handoff, reconciler, requests, shown
from kp_admission.api import ProjectionRow, RequestView, ShownError, app, source_openapi
from kp_admission.authz import AllowAll
from tests.admission.support import INTAKE, digest
from tests.admission.test_batches import credential

ROOT = Path(__file__).parents[2]
SHIPPED = ROOT / "docs/api/openapi-v1.json"
UPLOAD = "/v1/batches/{batch_id}/items/{index}/files/{path}"


def operations(document: dict) -> dict[tuple[str, str], dict]:
    return {(method.upper(), path): operation for path, item in document["paths"].items()
            for method, operation in item.items()}  # fmt: skip


def test_the_document_holds_only_the_v1_routes_and_the_schemas_they_reach():
    document = source_openapi()
    text = json.dumps(document)

    assert document["paths"] and all(path.startswith("/v1/") for path in document["paths"])
    assert ("POST", "/v1/batches") in operations(document)
    for internal in ("TakeBody", "Offers", "CheckRequest", "ReportBody"):
        assert internal not in document["components"]["schemas"]
    for name in document["components"]["schemas"]:
        assert f'"#/components/schemas/{name}"' in text, f"{name} is reached by no route"
    for ref in set(text.split('"$ref": "')[1:]):
        assert ref.split('"')[0].rsplit("/", 1)[1] in document["components"]["schemas"]
    assert document["components"]["securitySchemes"]


def test_the_upload_takes_the_file_bytes_and_a_content_length():
    upload = operations(source_openapi())[("PUT", UPLOAD)]

    body = upload["requestBody"]
    assert body["required"] is True
    assert body["content"]["application/octet-stream"]["schema"] == {
        "type": "string", "format": "binary"
    }  # fmt: skip
    [length] = [p for p in upload["parameters"] if p["name"] == "Content-Length"]
    assert (length["in"], length["required"]) == ("header", True)
    assert "411" in length["description"]


def test_the_request_route_answers_a_described_request():
    document = source_openapi()
    ok = operations(document)[("GET", "/v1/requests/{request_id}")]["responses"]["200"]
    ref = ok["content"]["application/json"]["schema"]["$ref"]
    view = document["components"]["schemas"][ref.rsplit("/", 1)[1]]

    assert {"request_id", "kind", "state", "phase", "error", "projections", "trace_id"} <= set(
        view["properties"]
    )


def test_the_request_schema_names_what_the_route_returns():
    """RequestView describes an answer it does not validate: each request the routes returned in
    the #335 capture (test_guide_examples keeps the capture current) has exactly its fields."""
    captured = json.loads((ROOT / "docs/validation/335/responses.json").read_text())
    requests = [c["body"] for c in captured.values()
                if isinstance(c["body"], dict) and "projections" in c["body"]]  # fmt: skip

    assert {r["kind"] for r in requests} == {"process", "delete"}
    for request in requests:
        assert set(request) == set(RequestView.model_fields)
        RequestView.model_validate(request)
        for row in request["projections"]:
            assert set(row) <= set(ProjectionRow.model_fields)


def test_an_error_s_metadata_maps_strings_to_strings():
    """Source API document §6.2: every value in an error's `metadata` is a string."""
    error = source_openapi()["components"]["schemas"]["ShownError"]

    assert error["properties"]["metadata"]["additionalProperties"] == {"type": "string"}


async def test_every_error_the_platform_shows_a_source_has_string_metadata():
    """The blocks the platform makes for a request's or a row's `error`, as a Source is shown
    them, are ShownErrors. A reported block is an ErrorBlock, validated when it is taken; the
    workflow's own block, which the reconciler records unvalidated, is canonical processing's
    ProcessingFailure, whose metadata is typed dict[str, str]."""
    now = datetime.now(UTC)
    ended = SimpleNamespace(
        status=WorkflowExecutionStatus.TERMINATED, close_time=now, id="req_x", run_id="run_x"
    )
    _, without_result, _ = await reconciler._outcome(cast(Any, None), cast(Any, ended))
    errors = [
        shown.platform_message(without_result),
        shown.platform_message(requests.VERSION_WITHDRAWN),
        shown.platform_message(deletion.DOCUMENT_DELETED),
        shown._request_error("succeeded", "failed", None, now, [{"state": "failed"}]),
        shown._request_error("succeeded", "failed", None, now, []),
        shown._stalled(now),
        shown._stalled(now, "DELETION_STALLED"),
        shown._error(handoff.SILENT_STOP, now),
    ]

    for error in errors:
        ShownError.model_validate(error)


def test_a_route_answering_201_202_or_204_lists_no_200_and_keeps_its_trace_header():
    document = source_openapi()
    found = {key: sorted(op["responses"]) for key, op in operations(document).items()}

    assert found[("POST", "/v1/batches")] == ["201", "4XX", "503"]
    assert found[("POST", "/v1/batches/{batch_id}/finalize")] == ["202", "4XX", "503"]
    assert found[("PUT", UPLOAD)] == ["204", "4XX", "503"]
    assert found[("DELETE", "/v1/resources/{key}")] == ["204", "4XX", "503"]
    assert found[("DELETE", "/v1/documents/{document_id}")] == ["202", "4XX", "503"]
    assert found[("PUT", "/v1/resources/{key}")] == ["200", "201", "4XX", "503"]
    assert found[("GET", "/v1/requests/{request_id}")] == ["200", "4XX", "503"]
    traced = document["paths"]["/v1/batches"]["post"]["responses"]["201"]
    assert "X-Trace-Id" in traced["headers"]


def test_the_shipped_document_is_what_the_app_generates():
    generated = json.dumps(source_openapi(), indent=2, ensure_ascii=False) + "\n"

    assert SHIPPED.read_text() == generated, (
        "docs/api/openapi-v1.json differs from the app's /v1/ routes: regenerate it with"
        " scripts/openapi-v1 and commit it"
    )


async def test_an_upload_without_content_length_is_411():
    """What the document says of Content-Length, answered before the database is read."""
    unopened = AsyncConnectionPool("host=127.0.0.1 port=9", open=False)
    application = app(AllowAll(unopened), {}, {digest("hr"): credential("hr")}, unopened, INTAKE)

    async def chunks() -> AsyncIterator[bytes]:  # httpx sends no Content-Length for a stream
        yield b"%PDF"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(application),
        base_url="http://api",
        headers={"authorization": "Bearer hr"},
    ) as hr:
        response = await hr.put("/v1/batches/bat_x/items/0/files/a.pdf", content=chunks())

    assert response.status_code == 411, response.text
    assert response.json()["error"]["details"][0]["reason"] == "LENGTH_REQUIRED"
