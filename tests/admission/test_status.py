"""Status (#97, admission spec §5.5–§5.7, §7, §7.3): canonical processing's status reports, the
request and Document queries, readiness and a Document's `latest`, over the platform API with a real
database. A fake start stands in for Temporal: it gives each dispatched request the run ID
`run-a`, and the tests send the reports that run would."""

from datetime import UTC, datetime, timedelta
from typing import Any, get_args

import httpx
import psycopg
import pytest
from prometheus_client import REGISTRY
from psycopg_pool import AsyncConnectionPool

from kp_admission import knowledge_profile, shown, status
from kp_admission.adoption import CHECK_PREFIX
from kp_admission.api import app
from kp_admission.dispatcher import dispatch_due
from kp_admission.reports import Pipeline
from kp_admission.requests import record_outcome
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import (
    INTAKE,
    candidate,
    credential,
    digest,
    document,
    request,
    revised,
)  # fmt: skip
from tests.admission.test_handoff import accept

pytestmark = pytest.mark.docker

CANONICAL = "canonical-credential-1"
ROTATED = "canonical-credential-2"  # its successor, while the first is rotated out
PIPELINE = Pipeline(
    pipeline_id="kp-canonicalization",
    track="canonical",
    stages=["prepare", "parse", "enrich", "finalize"],
    start_deadline_s=1800,
    update_interval_s=1800,
)
# The reports' times: minutes before the run, never a fixed date, so a failed request stays within
# the 30 days it is shown (§11). Once per run, so a resent report repeats.
SENT = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)


def reported_at(minutes: int) -> str:
    """`minutes` after SENT, in RFC 3339 as a report writes it."""
    return (SENT + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


REJECTED = {
    "domain": "kp-canonicalization",
    "reason": "PASSWORD_REQUIRED",
    "message": "PDF needs a password",
    "retryable": False,
    "metadata": {"cause": "source", "category": "source"},
    "support_ref": "temporal:req/run-a",
    "occurred_at": reported_at(5),
}
PLATFORM = REJECTED | {
    "reason": "PLATFORM_ERROR",
    "message": "storage unavailable",
    "retryable": True,
    "metadata": {"cause": "platform", "category": "platform"},
}


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as connections:
        yield connections


@pytest.fixture
def api(pool):
    application = app(
        FakeAuthorizer(),
        {},
        {digest(s): credential(s) for s in ("s1", "s2")},
        pool,
        INTAKE,
        pipelines={digest(CANONICAL): PIPELINE, digest(ROTATED): PIPELINE},
    )

    def connect(token: str = "s1") -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {token}"},
        )

    return connect


async def run_a(start_input: dict[str, Any]) -> str:
    return "run-a"


async def dispatched(conn, uid: str, srv: str, **fields: Any) -> str:
    request_id, _ = await request(conn, uid, srv, **fields)
    assert await dispatch_due(conn, run_a) == 1
    return request_id


def report(request_id: str, seq: int, stage: str, state: str, **fields: Any) -> dict[str, Any]:
    """A status report with the twelve fields of #129."""
    return {
        "request_id": request_id,
        "attempt_id": "run-a",
        "seq": seq,
        "stages_version": "1",
        "stage": stage,
        "state": state,
        "progress": None,
        "message": "",
        "method_version": "paper-pdf@1",
        "manifest_ref": None,
        "observed_at": reported_at(seq % 10),
        "error": None,
    } | fields


async def send(api, body: dict[str, Any]) -> httpx.Response:
    async with api(CANONICAL) as canonical:
        return await canonical.post(
            f"/report/v1/requests/{body['request_id']}/status-reports", json=body
        )


async def test_reports_move_a_request_to_processing_then_succeeded(api, conn):
    """With no projection required, the success settles the request at once (#332, §5.5): its
    terminal_at is that moment, not the report's observed_at."""
    uid, srv = await document(conn)
    request_id = await dispatched(conn, uid, srv)
    async with api() as source:
        assert (await source.get(f"/v1/requests/{request_id}")).json()["state"] == "queued"

        assert (await send(api, report(request_id, 1, "prepare", "running"))).status_code == 202
        processing = (await source.get(f"/v1/requests/{request_id}")).json()
        progress = {"done": 5, "total": 28, "unit": "pages"}
        parse = report(request_id, 2, "parse", "running", progress=progress)
        assert (await send(api, parse)).status_code == 202
        finalize = report(request_id, 3, "finalize", "succeeded", manifest_ref="requests/r.json",
                          candidate=candidate(uid, request_id).model_dump())  # fmt: skip
        before = datetime.now(UTC)
        assert (await send(api, finalize)).status_code == 202
        after = datetime.now(UTC)
        succeeded = await source.get(f"/v1/requests/{request_id}")

    assert processing["state"] == "processing"
    assert processing["details"]["stage"] == "prepare"
    body = succeeded.json()
    assert succeeded.status_code == 200
    assert {k: body[k] for k in ("request_id", "kind", "state", "document_id", "initiator")} == {
        "request_id": request_id,
        "kind": "process",
        "state": "succeeded",
        "document_id": "A",
        "initiator": "source",
    }
    assert before <= datetime.fromisoformat(body["terminal_at"]) <= after
    assert body["error"] is None
    assert body["details"] == {"attempt_id": "run-a", "seq": 3, "stage": "finalize",
                               "progress": None}  # fmt: skip


async def state_of(conn, request_id: str) -> tuple:
    cursor = await conn.execute(
        "SELECT r.state, r.last_report->>'seq', s.outcome FROM request r"
        " JOIN source_revision s USING (source_revision_id) WHERE request_id = %s",
        (request_id,),
    )
    return await cursor.fetchone()


async def test_reports_out_of_order_get_the_position_and_a_repeat_of_the_last_changes_nothing(
    api, conn
):
    request_id = await dispatched(conn, *await document(conn))
    assert (await send(api, report(request_id, 1, "prepare", "running"))).status_code == 202
    assert (await send(api, report(request_id, 3, "parse", "running"))).status_code == 202  # a gap

    repeat = await send(api, report(request_id, 3, "parse", "running"))
    behind = await send(api, report(request_id, 2, "prepare", "succeeded"))
    changed = await send(api, report(request_id, 3, "parse", "succeeded"))  # same seq, not a repeat

    assert repeat.status_code == 200
    assert (behind.status_code, behind.json()) == (409, {"attempt_id": "run-a", "seq": 3})
    assert (changed.status_code, changed.json()) == (409, {"attempt_id": "run-a", "seq": 3})
    assert await state_of(conn, request_id) == ("processing", "3", "pending")


async def test_both_credentials_of_a_pipeline_being_rotated_report(api, conn):
    request_id = await dispatched(conn, *await document(conn))
    assert (await send(api, report(request_id, 1, "prepare", "running"))).status_code == 202
    async with api(ROTATED) as successor:
        response = await successor.post(
            f"/report/v1/requests/{request_id}/status-reports",
            json=report(request_id, 2, "parse", "running"),
        )
    assert response.status_code == 202


async def test_only_the_current_attempt_changes_the_request(api, conn):
    request_id = await dispatched(conn, *await document(conn))

    other = await send(api, report(request_id, 1, "finalize", "succeeded", attempt_id="run-old"))

    assert (other.status_code, other.json()) == (409, {"attempt_id": "run-a", "seq": 0})
    assert await state_of(conn, request_id) == ("queued", None, "pending")


async def test_a_report_before_the_dispatcher_records_the_attempt_is_retried(api, conn):
    request_id, _ = await request(conn, *await document(conn))  # started, not yet recorded

    early = await send(api, report(request_id, 1, "prepare", "running"))

    assert early.status_code == 503
    assert early.headers["Retry-After"]
    assert early.json()["error"]["details"][0]["reason"] == "ATTEMPT_NOT_RECORDED"
    assert await state_of(conn, request_id) == ("queued", None, "pending")


@pytest.mark.parametrize(
    "change",
    [
        {"progress": "5 of 28"},  # not an object
        {"error": PLATFORM},  # an error without a failure
        {"stage": "publish"},  # a stage canonical processing did not register
        {"request_id": "req_other"},  # not the request of the path
        {"observed_at": "2026-11-19T08:00:00"},  # no time zone
        {"due_at": "2026-11-19T09:00:00"},  # no time zone either (#389)
    ],
)
async def test_a_report_that_breaks_the_contract_is_400_and_changes_nothing(api, conn, change):
    request_id = await dispatched(conn, *await document(conn))
    body = report(request_id, 1, "prepare", "running") | change
    async with api(CANONICAL) as canonical:
        response = await canonical.post(
            f"/report/v1/requests/{request_id}/status-reports", json=body
        )

    assert response.status_code == 400
    assert await state_of(conn, request_id) == ("queued", None, "pending")


async def test_a_report_missing_a_field_or_without_a_pipeline_credential_is_refused(api, conn):
    request_id = await dispatched(conn, *await document(conn))
    body = report(request_id, 1, "prepare", "running")
    del body["message"]
    async with api(CANONICAL) as canonical, api() as source:
        missing = await canonical.post(
            f"/report/v1/requests/{request_id}/status-reports", json=body
        )
        as_source = await source.post(
            f"/report/v1/requests/{request_id}/status-reports",
            json=report(request_id, 1, "prepare", "running"),
        )
        unknown = await canonical.post(
            "/report/v1/requests/req_none/status-reports",
            json=report("req_none", 1, "prepare", "running"),
        )

    assert (missing.status_code, as_source.status_code, unknown.status_code) == (400, 401, 404)


async def fail(api, request_id: str, error: dict[str, Any]) -> None:
    response = await send(api, report(request_id, 1, "prepare", "failed", error=error))
    assert response.status_code == 202


async def status_of(api, document_id: str = "A") -> dict[str, Any]:
    async with api() as source:
        response = await source.get(f"/v1/documents/{document_id}/status")
    assert response.status_code == 200, response.text
    return response.json()


async def request_of(api, request_id: str) -> dict[str, Any]:
    async with api() as source:
        return (await source.get(f"/v1/requests/{request_id}")).json()


def as_latest(request: dict[str, Any]) -> dict[str, Any]:
    """What a Document's `latest` repeats of its request (§5.6)."""
    return {k: request[k] for k in ("source_version", "request_id", "state", "phase", "error")}


async def test_a_first_revision_rejected_is_not_ready_with_no_canonical_content(api, conn):
    request_id = await dispatched(conn, *await document(conn))

    await fail(api, request_id, REJECTED)

    assert await state_of(conn, request_id) == ("failed", "1", "rejected")
    failed = await request_of(api, request_id)
    doc = await status_of(api)
    assert failed["error"] == REJECTED
    assert doc["readiness"] == "not_ready"
    assert doc["canonical"] == {
        "state": "not_ready", "source_version": None, "canonical_revision_id": None
    }  # fmt: skip
    assert doc["latest"] == as_latest(failed) and doc["latest"]["state"] == "failed"


async def test_a_rejected_latest_revision_leaves_its_canonical_content_stale(api, conn):
    uid, srv = await document(conn)
    first = await dispatched(conn, uid, srv)
    done = report(first, 1, "finalize", "succeeded", candidate=candidate(uid, first).model_dump())
    assert (await send(api, done)).status_code == 202
    crv = "crv_" + first.removeprefix("req_")
    await revised(conn, uid, "srv_s1_A_2")
    request_id = await dispatched(conn, uid, "srv_s1_A_2")

    await fail(api, request_id, REJECTED)

    doc = await status_of(api)
    assert doc["readiness"] == "canonical_ready"
    assert doc["canonical"] == {
        "state": "stale",
        "source_version": "1",
        "canonical_revision_id": crv,
    }
    assert doc["latest"] == as_latest(await request_of(api, request_id))
    assert (doc["latest"]["state"], doc["latest"]["error"]) == ("failed", REJECTED)


async def test_a_platform_failure_shows_on_latest_with_the_fixed_message(api, conn):
    uid, srv = await document(conn)
    first = await dispatched(conn, uid, srv)
    await fail(api, first, PLATFORM)
    failed = await status_of(api)
    shown_error = (await request_of(api, first))["error"]

    retry = await dispatched(conn, uid, srv, retry_of=first)
    retrying, retry_shown = await status_of(api), await request_of(api, retry)
    done = report(retry, 1, "finalize", "succeeded", candidate=candidate(uid, retry).model_dump())
    assert (await send(api, done)).status_code == 202

    # The message of a platform failure can be exception text: the Source sees a fixed one.
    assert shown_error == PLATFORM | {"message": status.PLATFORM_FAILURE}
    assert failed["latest"] == {
        "source_version": "1", "request_id": first, "state": "failed", "phase": None,
        "error": shown_error,
    }  # fmt: skip
    assert retrying["latest"] == as_latest(retry_shown)
    assert (retrying["latest"]["request_id"], retrying["latest"]["error"]) == (retry, None)
    # The retry succeeded with its candidate: the revision is accepted, no longer failed (#251).
    assert await state_of(conn, retry) == ("succeeded", "1", "accepted")


@pytest.mark.parametrize("outcome", ["failed", "succeeded"])
async def test_a_platform_refresh_changes_neither_readiness_nor_latest(api, conn, outcome):
    """§7.1: a platform refresh shows on neither, whether it succeeds or fails (scenario 13)."""
    uid, srv = await document(conn)
    source_request = await dispatched(conn, uid, srv)
    done = report(source_request, 1, "finalize", "succeeded",
                  candidate=candidate(uid, source_request).model_dump())  # fmt: skip
    assert (await send(api, done)).status_code == 202
    before = await status_of(api)
    refresh = await dispatched(conn, uid, srv, initiator="platform", priority="low")
    if outcome == "failed":
        await fail(api, refresh, PLATFORM)
    else:
        done = report(refresh, 1, "finalize", "succeeded",
                      candidate=candidate(uid, refresh).model_dump())  # fmt: skip
        assert (await send(api, done)).status_code == 202
    after = await status_of(api)

    assert (await state_of(conn, refresh))[0] == outcome
    assert before["latest"]["request_id"] == source_request
    assert (after["readiness"], after["latest"]) == (before["readiness"], before["latest"])


async def test_an_attempt_past_its_deadline_is_progress_stalled(api, conn):
    """As the request's error (#332, §5.5, §7.2), timed by the deadline that passed, and so on
    the Document's `latest`."""
    uid, srv = await document(conn)
    request_id = await dispatched(conn, uid, srv)
    seen = []

    async def look() -> None:
        seen.append(((await request_of(api, request_id))["error"], await status_of(api)))

    await look()
    await conn.execute("UPDATE outbox SET dispatched_at = now() - interval '31 minutes'")
    await look()
    assert (await send(api, report(request_id, 1, "prepare", "running"))).status_code == 202
    await look()
    await conn.execute("UPDATE request SET reported_at = now() - interval '31 minutes'")
    await look()

    for error, doc in seen:
        assert doc["latest"]["error"] == error
    assert seen[0][0] is None and seen[2][0] is None
    for error, _ in (seen[1], seen[3]):
        assert error == {
            "domain": "admission.knowledge-platform", "reason": "PROGRESS_STALLED",
            "message": "Not finished within the time limit; the platform owner is alerted.",
            "retryable": False, "metadata": {"cause": "platform"},
            "occurred_at": error["occurred_at"],
        }  # fmt: skip
    assert seen[1][0]["occurred_at"] < seen[3][0]["occurred_at"]


RECORD = {"document_id", "document_uid", "resource_id", "title", "source_url", "metadata",
          "readiness"}  # fmt: skip
STATUS = {"document_id", "document_uid", "readiness", "since", "canonical", "serving", "latest",
          "deletion", "details"}  # fmt: skip


async def test_the_record_and_the_status_name_their_own_fields_only(api, conn):
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "llm-wiki"]
    )
    uid, srv = await document(conn)
    crv = await accept(conn, uid, srv)
    async with api() as source:
        record = (await source.get("/v1/documents/A")).json()
    doc = await status_of(api)

    assert record == {
        "document_id": "A", "document_uid": uid, "resource_id": "hr-all", "title": "Travel",
        "source_url": None, "metadata": {"km": "HR"}, "readiness": "canonical_ready",
    }  # fmt: skip
    assert set(doc) == STATUS
    assert (doc["document_id"], doc["document_uid"], doc["readiness"]) == (
        "A", uid, "canonical_ready"
    )  # fmt: skip
    assert doc["canonical"] == {
        "state": "ready",
        "source_version": "1",
        "canonical_revision_id": crv,
    }
    assert doc["serving"] == [
        {"projection": p, "state": "not_ready", "source_version": None}
        for p in ("retrieval", "llm-wiki")
    ]
    assert (doc["deletion"], doc["details"]) == (None, None)


async def test_progress_while_enrich_runs_keeps_the_attempt_from_stalling(api, conn):
    """#389: canonical processing repeats `enrich running` with chunk progress while its summary
    runs; each one moves the time the stall judgment counts from (§7.2), and carries due_at."""
    uid, srv = await document(conn)
    request_id = await dispatched(conn, uid, srv)
    assert (await send(api, report(request_id, 1, "enrich", "running"))).status_code == 202
    await conn.execute("UPDATE request SET reported_at = now() - interval '29 minutes'")
    due = {"due_at": "2026-11-19T10:00:00Z"}
    chunks = {"done": 600, "total": 2500, "unit": "chunks"}
    progress = report(request_id, 2, "enrich", "running", progress=chunks) | due
    assert (await send(api, progress)).status_code == 202
    assert (await send(api, progress)).status_code == 200  # a resend with due_at repeats
    async with api() as source:
        request_body = (await source.get(f"/v1/requests/{request_id}")).json()
    cursor = await conn.execute(
        "SELECT now() - reported_at, last_report->>'due_at' FROM request WHERE request_id = %s",
        (request_id,),
    )
    since, due_at = await cursor.fetchone()

    assert 0 <= since.total_seconds() < 60 and due_at == due["due_at"]
    assert request_body["details"]["progress"] == chunks


async def test_enrich_starting_without_a_count_shows_null_progress_not_the_pages(api, conn):
    """#636: enrich reports `running` with no progress; the Source sees null there, not the
    count of the stage before it."""
    request_id = await dispatched(conn, *await document(conn))
    pages = {"done": 7, "total": 7, "unit": "pages"}
    parsed = report(request_id, 1, "parse", "succeeded", progress=pages)
    assert (await send(api, parsed)).status_code == 202
    async with api() as source:
        before = (await source.get(f"/v1/requests/{request_id}")).json()["details"]
    assert (await send(api, report(request_id, 2, "enrich", "running"))).status_code == 202
    async with api() as source:
        details = (await source.get(f"/v1/requests/{request_id}")).json()["details"]

    assert (before["stage"], before["progress"]) == ("parse", pages)  # control
    assert (details["stage"], details["progress"]) == ("enrich", None)


async def test_a_report_without_due_at_is_stored_as_before_it_existed(api, conn):
    request_id = await dispatched(conn, *await document(conn))
    body = report(request_id, 1, "prepare", "running")
    assert (await send(api, body)).status_code == 202
    cursor = await conn.execute("SELECT last_report FROM request WHERE request_id = %s",
                                (request_id,))  # fmt: skip
    (stored,) = await cursor.fetchone()
    # no due_at key: a resend of a report stored before #389 still repeats
    assert stored == body | {"candidate": None}


@pytest.mark.parametrize(("ended_days_ago", "status"), [(29, 200), (30, 404)])
async def test_a_request_is_404_30_days_after_its_terminal_outcome(
    api, conn, ended_days_ago, status
):
    request_id = await dispatched(conn, *await document(conn))
    await fail(api, request_id, PLATFORM)
    await conn.execute(
        "UPDATE request SET terminal_at = now() - %s * interval '1 day'", (ended_days_ago,)
    )
    async with api() as source:
        assert (await source.get(f"/v1/requests/{request_id}")).status_code == status


async def test_an_active_request_never_expires(api, conn):
    request_id = await dispatched(conn, *await document(conn))
    await conn.execute("UPDATE request SET created_at = now() - interval '400 days'")
    async with api() as source:
        assert (await source.get(f"/v1/requests/{request_id}")).status_code == 200


async def test_another_sources_document_and_request_are_404(api, conn):
    request_id = await dispatched(conn, *await document(conn, "A", source_id="s2"))
    async with api("s1") as s1, api("s2") as s2:
        theirs = [await s1.get(f"/v1/requests/{request_id}"), await s1.get("/v1/documents/A")]
        own = [await s2.get(f"/v1/requests/{request_id}"), await s2.get("/v1/documents/A")]
        listed = (await s1.get("/v1/documents")).json()

    assert [r.status_code for r in theirs] == [404, 404]
    assert [r.status_code for r in own] == [200, 200]
    assert listed == {"documents": [], "next_page_token": ""}


async def test_a_deleted_document_shows_no_content_until_a_new_generation_exists(api, conn):
    """§5.6: both routes answer for the same generation; once a deletion is recorded the status
    has no `canonical`, `serving` or `latest`, and the record no catalog fields (§8)."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    uid, srv = await document(conn, "A")
    await accept(conn, uid, srv)
    async with api() as source:
        assert (await source.delete("/v1/documents/A")).status_code == 202
        record = (await source.get("/v1/documents/A")).json()
        deleted = await status_of(api)
        await document(conn, "A", key="hr-mgr", generation=2)  # declared again: a new generation
        current = (await source.get("/v1/documents/A")).json()
        current_status = await status_of(api)
        listed = (await source.get("/v1/documents")).json()["documents"]

    assert record == {
        "document_id": "A", "document_uid": uid, "resource_id": "hr-all", "title": None,
        "source_url": None, "metadata": None, "readiness": "deleting",
    }  # fmt: skip
    assert set(deleted) == STATUS
    assert (deleted["document_uid"], deleted["readiness"]) == (uid, "deleting")
    assert (deleted["canonical"], deleted["serving"], deleted["latest"]) == (None, [], None)
    assert (deleted["deletion"]["state"], deleted["details"]) == ("processing", None)
    assert (current["document_uid"], current_status["document_uid"]) == ("doc_s1_A_2",) * 2
    assert (current["readiness"], current["resource_id"]) == ("not_ready", "hr-mgr")
    assert sorted(d["readiness"] for d in listed) == ["deleting", "not_ready"]


async def listing(source, **params: Any) -> list[str]:
    """Every page of the list, followed to its end: the document_ids."""
    found, token = [], ""
    while True:
        page = (await source.get("/v1/documents", params=params | {"page_token": token})).json()
        found += [d["document_id"] for d in page["documents"]]
        if not (token := page["next_page_token"]):
            return found


async def test_the_list_filters_and_pages_and_a_first_page_alone_misses_matches(api, conn):
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    for document_id, key in [("A", "hr-all"), ("B", "hr-all"), ("C", "fin"), ("D", "hr-all")]:
        await document(conn, document_id, key=key)
    async with api() as source:
        for document_id in "BC":
            assert (await source.delete(f"/v1/documents/{document_id}")).status_code == 202
    await conn.execute(  # C's deletion was judged 31 days ago (§11)
        "UPDATE request SET state = 'enforced', terminal_at = now() - interval '31 days'"
        " WHERE kind = 'delete' AND document_uid = 'doc_s1_C'"
    )
    async with api() as source:
        first = (await source.get("/v1/documents", params={"page_size": 1})).json()
        all_ = await listing(source, page_size=1)
        in_hr = await listing(source, page_size=1, resource_id="hr-all")
        not_ready_first = (
            await source.get("/v1/documents", params={"page_size": 2, "readiness": "not_ready"})
        ).json()
        not_ready = await listing(source, page_size=2, readiness="not_ready")
        served = await listing(source, projection="retrieval")
        bad = await source.get("/v1/documents", params={"page_token": "no-separator"})
    since = (await status_of(api))["since"]

    assert first["documents"][0] == {
        "document_id": "A", "document_uid": "doc_s1_A", "readiness": "not_ready",
        "since": since, "latest": None, "needs_source_action": False, "metadata": {"km": "HR"},
    }  # fmt: skip
    assert all_ == ["A", "B", "D"]  # C left retention
    assert in_hr == ["A", "B", "D"]
    assert [d["document_id"] for d in not_ready_first["documents"]] == ["A"]  # B is deleted
    assert not_ready == ["A", "D"]  # D is only on the second page
    assert served == []  # no projection has acknowledged a write
    assert bad.status_code == 400


BOTH = ["retrieval", "llm-wiki"]


@pytest.mark.parametrize(
    ("deletion", "canonical", "required", "serving", "expected"),
    [
        ("deleted", True, ["retrieval"], {"retrieval": "srv_2"}, "deleted"),
        ("deleting", True, ["retrieval"], {"retrieval": "srv_2"}, "deleting"),
        (None, False, ["retrieval"], {}, "not_ready"),
        (None, False, [], {}, "not_ready"),
        (None, True, [], {}, "canonical_ready"),
        (None, True, BOTH, {}, "canonical_ready"),
        (None, True, BOTH, {"graph": "srv_2"}, "canonical_ready"),  # not required
        (None, True, BOTH, {"retrieval": "srv_2"}, "partially_ready"),
        (None, True, BOTH, {"llm-wiki": "srv_1"}, "partially_ready"),  # how many, not how new
        (None, True, BOTH, {"retrieval": "srv_2", "llm-wiki": "srv_1"}, "ready_stale"),
        (None, True, ["retrieval"], {"retrieval": "srv_2", "graph": "srv_1"}, "ready"),
    ],
)
def test_readiness_is_the_first_match_of_section_7_1(
    deletion, canonical, required, serving, expected
):
    assert status.readiness(deletion, canonical, required, serving, latest="srv_2") == expected


async def test_the_receiver_answers_what_the_sender_reads(api, conn):
    """What canonical processing's HttpStatusReporter reads (its side of the contract is the
    workers' tests/ports/test_status_reporter.py): 2xx is delivered, a 409's body is the
    receiver's position, and any other status is not delivered."""
    request_id = await dispatched(conn, *await document(conn))
    async with api(CANONICAL) as client, api("unregistered") as stranger:

        async def sent(seq: int, attempt_id: str = "run-a", via=client) -> httpx.Response:
            return await via.post(
                f"/report/v1/requests/{request_id}/status-reports",
                json=report(request_id, seq, "parse", "running", attempt_id=attempt_id),
            )

        first, gap, repeat, stale = [await sent(seq) for seq in (1, 3, 3, 2)]
        other = await sent(1, attempt_id="run-b")
        refused = await sent(4, via=stranger)

    assert [r.is_success for r in (first, gap, repeat)] == [True, True, True]
    position = {"attempt_id": "run-a", "seq": 3}
    assert (stale.status_code, stale.json()) == (409, position)
    assert (other.status_code, other.json()) == (409, position)
    assert refused.status_code == 401
    assert await state_of(conn, request_id) == ("processing", "3", "pending")


async def test_a_report_of_an_adoption_test_workflow_is_taken_and_records_nothing(api, conn):
    """The adoption gate's test workflows (#261) report like any run; admission has no request
    for them, so a 404 would make the sender retry for its whole budget."""
    body = report(f"{CHECK_PREFIX}{'0' * 32}", 1, "prepare", "running")
    before = await (await conn.execute("SELECT count(*) FROM request")).fetchone()

    response = await send(api, body)

    assert response.status_code == 202
    assert await (await conn.execute("SELECT count(*) FROM request")).fetchone() == before


async def test_the_openapi_document_names_the_record_and_the_status(api):
    async with api() as source:
        document = (await source.get("/openapi.json")).json()

    def fields(path: str) -> set[str]:
        ok = document["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]
        name = ok["schema"]["$ref"].rsplit("/", 1)[1]
        return set(document["components"]["schemas"][name]["properties"])

    schemas = document["components"]["schemas"]
    listed = document["paths"]["/v1/documents"]["get"]
    [readiness] = [p for p in listed["parameters"] if p["name"] == "readiness"]
    latest = schemas["Latest"]["properties"]

    assert fields("/v1/documents/{document_id}") == RECORD
    assert fields("/v1/documents/{document_id}/status") == STATUS
    assert set(schemas["DocumentEntry"]["properties"]) == {
        "document_id", "document_uid", "readiness", "since", "latest", "needs_source_action",
        "metadata",
    }  # fmt: skip
    assert all(value in readiness["description"] for value in get_args(status.Readiness))
    assert latest["state"]["enum"] == ["queued", "processing", "succeeded", "failed", "cancelled"]
    assert latest["phase"]["anyOf"][0]["enum"] == ["canonical", "projections"]
    error = schemas[latest["error"]["anyOf"][0]["$ref"].rsplit("/", 1)[1]]
    assert error["additionalProperties"] is True  # a workflow's error block may carry more
    assert set(error["required"]) == {"domain", "reason", "message", "retryable"}
    assert error["properties"]["metadata"]["additionalProperties"] == {"type": "string"}


async def test_a_list_page_costs_the_same_queries_whatever_its_size(api, conn, monkeypatch):
    """§5.7: what is served and the latest requests' rows are read for the whole page."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval", "llm-wiki"]
    )
    for document_id in "ABCDE":  # each waits for both projections: rows to read
        await accept(conn, *await document(conn, document_id))
    executed = counting(monkeypatch)
    counts = {}
    async with api() as source:
        for size in (1, 5):
            executed.clear()
            page = (await source.get("/v1/documents", params={"page_size": size})).json()
            assert [d["latest"]["phase"] for d in page["documents"]] == ["projections"] * size
            counts[size] = len(executed)

    assert 0 < counts[1] == counts[5] <= 7


def counting(monkeypatch) -> list[str]:
    """The statements every cursor executes from now on, in order."""
    executed: list[str] = []
    real = psycopg.AsyncCursor.execute

    async def counted(self, query, *args, **kwargs):
        executed.append(query)
        return await real(self, query, *args, **kwargs)

    monkeypatch.setattr(psycopg.AsyncCursor, "execute", counted)
    return executed


async def test_the_record_reads_only_the_document_its_profile_and_what_is_served(
    api, conn, monkeypatch
):
    """§5.6: the record has readiness and no `latest`, so it reads no request rows."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    await accept(conn, *await document(conn))  # its request waits for retrieval: rows to read
    executed = counting(monkeypatch)
    async with api() as source:
        record = (await source.get("/v1/documents/A")).json()

    assert record["readiness"] == "canonical_ready"
    assert 0 < len(executed) <= 3


async def test_an_error_in_a_page_read_is_a_500_not_a_bad_page_token(api, conn, monkeypatch):
    """Only a page_token the list did not return is 400 (§5.7); any other ValueError while a
    page is read is the platform's: 500, counted as one."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)

    async def mismatched(conn, stored, *args):
        return []  # fewer requests shown than asked for

    monkeypatch.setattr(shown, "requests", mismatched)
    counted = {"operation": "list_documents_of_source", "status": "500"}
    before = REGISTRY.get_sample_value("kp_api_calls_total", counted) or 0.0
    async with api() as source:
        response = await source.get("/v1/documents")
        bad = await source.get("/v1/documents", params={"page_token": "no-separator"})

    assert response.status_code == 500
    assert REGISTRY.get_sample_value("kp_api_calls_total", counted) == before + 1
    assert bad.status_code == 400


async def test_latest_repeats_an_error_with_fields_the_error_block_does_not_name(api, conn):
    """A workflow's error block can carry more fields; `latest.error` repeats it as the
    request route shows it (§5.6), so neither the status nor the list refuses it."""
    uid, srv = await document(conn)
    request_id = await dispatched(conn, uid, srv)
    error = REJECTED | {"details": {"page": 3}}
    assert await record_outcome(conn, request_id, "failed", error, datetime.now(UTC))
    async with api() as source:
        doc = await source.get("/v1/documents/A/status")
        listed = await source.get("/v1/documents")
        shown_error = (await source.get(f"/v1/requests/{request_id}")).json()["error"]

    assert (doc.status_code, listed.status_code) == (200, 200)
    assert doc.json()["latest"]["error"] == shown_error == error
    assert listed.json()["documents"][0]["latest"]["error"] == error
