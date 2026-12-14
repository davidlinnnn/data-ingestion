"""The reconciler on Testcontainers PostgreSQL and Temporal (#95, admission spec §9)."""

import asyncio
import time
from collections import Counter

import pytest
from prometheus_client import REGISTRY
from temporalio import workflow
from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.workflowservice.v1 import DeleteWorkflowExecutionRequest
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import UnsandboxedWorkflowRunner, Worker

from kp_admission import gauges, knowledge_profile, reports, status
from kp_admission.api import ShownError
from kp_admission.dispatcher import dispatch_due, temporal_start
from kp_admission.reconciler import reconcile
from kp_admission.requests import record_outcome
from tests.admission.support import candidate, queue, request, revision, runs, stored_error
from tests.admission.test_status import PIPELINE, report

pytestmark = pytest.mark.docker

ERROR = {
    "domain": "kp-canonicalization",
    "reason": "PASSWORD_REQUIRED",
    "retryable": False,
    "metadata": {"cause": "source", "category": "source"},
}


@workflow.defn(name="paper-pdf")
class CannedWorkflow:
    """Ends as its start input's trace_id says, as the paper-pdf workflow returns."""

    @workflow.run
    async def run(self, start: dict) -> dict:
        ref = f"requests/{start['request_id']}/result.json"
        if start["trace_id"] == "complete":
            return {"outcome": "complete", "manifest_ref": ref}
        if start["trace_id"] == "accepted":
            own = candidate(start["document_uid"], start["request_id"])
            return {"outcome": "complete", "manifest_ref": ref, "candidate": own.model_dump()}
        if start["trace_id"] == "malformed":
            return {"outcome": "complete", "manifest_ref": ref, "candidate": {"ref": ""}}
        return {"outcome": "failed", "manifest_ref": ref, "error": ERROR}


async def test_the_reconciler_records_ended_workflows_and_leaves_running_ones(conn, temporal):
    ids = {
        trace: (await request(conn, *await revision(conn), trace_id=trace))[0]
        for trace in ("complete", "failed")
    }
    for name in ("terminated", "running"):  # on a queue that no worker polls
        ids[name] = (await request(conn, *await revision(conn), adopted_version="paper-pdf@9"))[0]
    # A platform refresh that fails leaves its Source Revision's outcome alone (spec §3).
    ids["refresh"] = (
        await request(conn, *await revision(conn), trace_id="failed", initiator="platform")
    )[0]
    assert await dispatch_due(conn, temporal_start(temporal, queue)) == 5
    async with Worker(
        temporal, task_queue=queue("paper-pdf@1"), workflows=[CannedWorkflow],
        workflow_runner=UnsandboxedWorkflowRunner(),
    ):  # fmt: skip
        for name in ("complete", "failed", "refresh"):
            await temporal.get_workflow_handle(ids[name]).result()
    await temporal.get_workflow_handle(ids["terminated"]).terminate()

    began = time.time()
    assert await reconcile(conn, temporal) == Counter(recorded=4, running=1)

    await gauges.observe(conn)  # the api's measure of this run

    def value(name: str, **labels: str) -> float | None:
        return REGISTRY.get_sample_value(name, labels)

    outcomes = ("running", "recorded", "redispatched", "withdrawn")
    assert {o: value("kp_admission_reconciled_requests", outcome=o) for o in outcomes} == {
        "running": 1, "recorded": 4, "redispatched": 0, "withdrawn": 0,
    }  # fmt: skip
    assert 0 < value("kp_admission_reconcile_duration_seconds") < 60  # type: ignore[operator]
    last_run = value("kp_admission_job_last_run_timestamp_seconds", job="reconcile")
    assert began - 1 <= last_run <= time.time() + 1  # type: ignore[operator]

    cursor = await conn.execute(
        "SELECT request_id, state, terminal_at IS NOT NULL, error, outcome"
        " FROM request JOIN source_revision USING (source_revision_id)"
    )
    by_id = {row[0]: row[1:] for row in await cursor.fetchall()}
    assert by_id[ids["complete"]] == ("succeeded", True, None, "pending")  # no candidate
    assert by_id[ids["failed"]] == ("failed", True, ERROR, "rejected")
    assert by_id[ids["refresh"]] == ("failed", True, ERROR, "pending")
    state, ended, error, outcome = by_id[ids["terminated"]]
    assert (state, ended, outcome) == ("failed", True, "failed")
    assert {key: error[key] for key in ("domain", "reason", "retryable", "metadata")} == {
        "domain": "admission.knowledge-platform",
        "reason": "WORKFLOW_ENDED_WITHOUT_RESULT",
        "retryable": True,
        "metadata": {"status": "TERMINATED"},
    }
    assert error["occurred_at"].endswith("Z")
    ShownError.model_validate(error)  # the request's `error` a Source is shown, message aside
    assert by_id[ids["running"]] == ("queued", False, None, "pending")
    assert await reconcile(conn, temporal) == Counter(running=1)


async def test_the_reconciler_accepts_a_lost_report_s_candidate_once(conn, temporal):
    """#251: the reconciler records the acceptance a lost last report would have, a malformed
    candidate ends the request without one, and an acceptance a report recorded first stays: a
    report and the reconciler both arriving is the resend of test_acceptance."""
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
    )
    ids = {}
    for trace in ("accepted", "malformed", "reported"):
        uid, srv = await revision(conn)
        ids[trace] = (uid, (await request(conn, uid, srv, trace_id=trace))[0])
    assert await dispatch_due(conn, temporal_start(temporal, queue)) == 3
    async with Worker(
        temporal, task_queue=queue("paper-pdf@1"), workflows=[CannedWorkflow],
        workflow_runner=UnsandboxedWorkflowRunner(),
    ):  # fmt: skip
        for _, request_id in ids.values():
            await temporal.get_workflow_handle(request_id).result()
    reported_uid, reported_id = ids["reported"]
    assert await record_outcome(
        conn, reported_id, "succeeded", None, None, candidate(reported_uid, reported_id)
    )
    before = await seqs(conn)

    assert await reconcile(conn, temporal) == Counter(recorded=2)

    current = {}
    for trace, (uid, _) in ids.items():
        cursor = await conn.execute(
            "SELECT current_canonical_revision_id FROM document WHERE document_uid = %s", (uid,)
        )
        [(current[trace],)] = await cursor.fetchall()
    accepted_uid, accepted_id = ids["accepted"]
    assert current == {
        "accepted": "crv_" + accepted_id.removeprefix("req_"),
        "malformed": None,
        "reported": "crv_" + reported_id.removeprefix("req_"),
    }
    # The lost report arrives after all: it is taken and accepts nothing again.
    [(attempt_id,)] = await (
        await conn.execute("SELECT attempt_id FROM request WHERE request_id = %s", (accepted_id,))
    ).fetchall()
    late = report(accepted_id, 1, "finalize", "succeeded", attempt_id=attempt_id,
                  candidate=candidate(accepted_uid, accepted_id).model_dump())  # fmt: skip
    taken = await reports.take(conn, PIPELINE, reports.Report.model_validate(late))
    assert taken.result == "recorded"
    raised = [uid for uid, seq in (await seqs(conn)).items() if before.get(uid) != seq]
    assert raised == [accepted_uid]  # once, and not again for the reported one
    cursor = await conn.execute("SELECT count(*) FROM canonical_revision")
    assert await cursor.fetchone() == (2,)


async def seqs(conn) -> dict[str, int]:
    """Each Document's handoff record `seq`: raised by each acceptance that changes its current
    Canonical Revision (§3 step 5)."""
    cursor = await conn.execute("SELECT document_uid, seq FROM handoff_record")
    return dict(await cursor.fetchall())


async def test_the_reconciler_redispatches_a_lost_workflow_under_the_same_id(conn, temporal):
    request_id, _ = await request(conn, *await revision(conn))
    start = temporal_start(temporal, queue)
    assert await dispatch_due(conn, start) == 1
    await conn.execute(  # a report of the run about to be lost
        "UPDATE request SET last_report = '{\"seq\": 1}', reported_at = now()"
        " WHERE request_id = %s",
        (request_id,),
    )
    await temporal.workflow_service.delete_workflow_execution(
        DeleteWorkflowExecutionRequest(
            namespace=temporal.namespace,
            workflow_execution=WorkflowExecution(workflow_id=request_id),
        )
    )
    for _ in range(50):  # the server deletes in the background
        try:
            await temporal.get_workflow_handle(request_id).describe()
        except RPCError as gone:
            assert gone.status == RPCStatusCode.NOT_FOUND
            break
        await asyncio.sleep(0.1)

    assert await reconcile(conn, temporal) == Counter(redispatched=1)

    cursor = await conn.execute(
        "SELECT dispatched_at, redispatch_reason, attempt_id, last_report, reported_at"
        " FROM outbox JOIN request USING (request_id) WHERE request_id = %s",
        (request_id,),
    )
    dispatched_at, reason, *attempt = await cursor.fetchone()
    assert dispatched_at is None
    assert attempt == [None, None, None]  # the lost run's reports no longer count
    assert "not found" in reason
    assert await dispatch_due(conn, start) == 1
    assert await runs(temporal, request_id) == 1
    assert await reconcile(conn, temporal) == Counter(running=1)


async def test_a_missing_namespace_raises_and_sends_nothing_back(conn, temporal, temporal_address):
    await request(conn, *await revision(conn))
    assert await dispatch_due(conn, temporal_start(temporal, queue)) == 1
    elsewhere = await Client.connect(temporal_address, namespace="missing")

    with pytest.raises(RPCError) as raised:
        await reconcile(conn, elsewhere)

    assert raised.value.status == RPCStatusCode.NOT_FOUND
    cursor = await conn.execute("SELECT dispatched_at IS NOT NULL, redispatch_reason FROM outbox")
    assert await cursor.fetchone() == (True, None)


async def test_the_reconciler_terminates_a_running_workflow_of_a_withdrawn_version(conn, temporal):
    """#98: the workflow of a withdrawn version would block its revision's rerun; it ends as
    VERSION_WITHDRAWN and the revision's outcome stays."""
    withdrawn = (await request(conn, *await revision(conn), adopted_version="paper-pdf@8"))[0]
    running = (await request(conn, *await revision(conn), adopted_version="paper-pdf@9"))[0]
    assert await dispatch_due(conn, temporal_start(temporal, queue)) == 2  # no worker polls
    await conn.execute(
        "INSERT INTO withdrawn_version (tenant_id, media_type, version)"
        " VALUES ('t1', 'application/pdf', 'paper-pdf@8')"
    )

    assert await reconcile(conn, temporal) == Counter(withdrawn=1, running=1)

    described = await temporal.get_workflow_handle(withdrawn).describe()
    cursor = await conn.execute(
        "SELECT request_id, state, error ->> 'reason', outcome"
        " FROM request JOIN source_revision USING (source_revision_id)"
    )
    by_id = {row[0]: row[1:] for row in await cursor.fetchall()}
    assert described.status == WorkflowExecutionStatus.TERMINATED
    assert by_id[withdrawn] == ("failed", "VERSION_WITHDRAWN", "pending")
    ShownError.model_validate(await stored_error(conn, withdrawn))
    assert by_id[running] == ("queued", None, "pending")


async def test_a_success_the_reconciler_records_settles_a_request_with_no_projection(
    conn, temporal
):
    """#332 (spec §5.5 Settling): the reconciler records canonical success in the transaction a
    report would, so a request whose Source requires no projection is succeeded at once."""
    uid, srv = await revision(conn)
    request_id = (await request(conn, uid, srv, trace_id="accepted"))[0]
    assert await dispatch_due(conn, temporal_start(temporal, queue)) == 1
    async with Worker(
        temporal, task_queue=queue("paper-pdf@1"), workflows=[CannedWorkflow],
        workflow_runner=UnsandboxedWorkflowRunner(),
    ):  # fmt: skip
        await temporal.get_workflow_handle(request_id).result()

    assert await reconcile(conn, temporal) == Counter(recorded=1)

    shown = await status.request(conn, "t1", "s1", request_id)
    assert shown is not None
    assert (shown["state"], shown["phase"], shown["projections"]) == ("succeeded", None, [])
