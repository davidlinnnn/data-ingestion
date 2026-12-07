"""The projection protocol replaced by the handoff (#415): its 14 routes answer 404 to a registered
caller and no metric counts them, while a kept route under the same prefix is still served."""

import httpx
import pytest
from prometheus_client import REGISTRY
from psycopg_pool import AsyncConnectionPool

from kp_admission.api import app
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import INTAKE, RETRIEVAL, digest
from tests.admission.test_api import PEPS, TOKEN

pytestmark = pytest.mark.docker

PIPELINE_TOKEN = "retrieval-pipeline-token"

# Each route's name, the `operation` label it had, to its method and path.
REMOVED = {
    "list_builds": ("GET", "/report/v1/builds"),
    "report_build_state": ("PUT", "/report/v1/builds/{build_id}"),
    "report_backfill": ("PUT", "/report/v1/sources/{source_id}/backfill"),
    "register_facts": ("POST", "/report/v1/builds/{build_id}/registrations"),
    "report_heartbeat": ("POST", "/report/v1/builds/{build_id}/heartbeats"),
    "report_repair_view": (
        "PUT",
        "/report/v1/builds/{build_id}/repair-views/{view_id}/pages/{page}",
    ),
    "report_projection_status": ("POST", "/report/v1/builds/{build_id}/status-reports"),
    "report_serving_facts": ("POST", "/report/v1/builds/{build_id}/facts"),
    "read_feed": ("GET", "/read/v1/feed"),
    "report_cursor": ("PUT", "/read/v1/consumers/{projection}/cursor"),
    "document_state": ("GET", "/read/v1/documents/{document_uid}/state"),
    "list_sources": ("GET", "/read/v1/sources"),
    "source_profile": ("GET", "/read/v1/sources/{source_id}/profile"),
    "list_documents": ("GET", "/read/v1/sources/{source_id}/documents"),
}


@pytest.fixture
async def api(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        pipelines = {digest(PIPELINE_TOKEN): RETRIEVAL}
        application = app(FakeAuthorizer(), PEPS, {}, pool, INTAKE, pipelines=pipelines)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(application), base_url="http://api"
        ) as client:
            client.app = application  # type: ignore[attr-defined]
            yield client


def bearer(path: str) -> dict[str, str]:
    """The registered credential of the prefix: a PEP under /read/, a pipeline under /report/."""
    return {"authorization": f"Bearer {TOKEN if path.startswith('/read/') else PIPELINE_TOKEN}"}


def counted(operation: str) -> list[tuple[str, dict[str, str]]]:
    return [
        (s.name, s.labels)
        for metric in REGISTRY.collect()
        if metric.name == "kp_api_calls"
        for s in metric.samples
        if s.labels.get("operation") == operation
    ]


@pytest.mark.parametrize(("operation", "call"), REMOVED.items(), ids=list(REMOVED))
async def test_a_removed_route_is_404_to_a_registered_caller_and_not_counted(api, operation, call):
    method, template = call
    path = template.format(
        build_id="b1", source_id="s1", view_id="v1", page=1, projection="retrieval",
        document_uid="doc_1",
    )  # fmt: skip

    response = await api.request(method, path, headers=bearer(path), json={})

    assert response.status_code == 404, response.text
    assert counted(operation) == []


async def test_control_a_kept_route_under_each_prefix_is_served_and_counted(api):
    before = REGISTRY.get_sample_value(
        "kp_api_calls_total", {"operation": "report_status", "status": "403"}
    )
    body = {
        "request_id": "req_1", "attempt_id": "a1", "seq": 1, "stages_version": "1",
        "stage": "index", "state": "running", "progress": None, "message": "",
        "method_version": "1", "manifest_ref": None, "observed_at": "2026-12-07T00:00:00Z",
        "error": None,
    }  # fmt: skip
    report = await api.post(
        "/report/v1/requests/req_1/status-reports", headers=bearer("/report/"), json=body
    )
    read = await api.get("/read/v1/documents/doc_1/revisions/crv_1", headers=bearer("/read/"))

    assert report.status_code == 403  # a projection does not report canonical processing
    assert (
        REGISTRY.get_sample_value(
            "kp_api_calls_total", {"operation": "report_status", "status": "403"}
        )
        == (before or 0) + 1
    )
    assert read.json()["error"]["details"][0]["reason"] == "REVISION_NOT_FOUND"
    assert counted("read_content") != []


def test_the_api_document_has_no_removed_route(api):
    paths = api.app.openapi()["paths"]
    served = {(method.upper(), path) for path, item in paths.items() for method in item}

    assert ("GET", "/read/v1/documents/{document_uid}/revisions/{canonical_revision_id}") in served
    assert served & set(REMOVED.values()) == set()
