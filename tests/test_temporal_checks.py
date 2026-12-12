"""The on-site Temporal checks (#569): the priority check (#137, guide 6.9 "Temporal") and the
routing check (#178's P8). What needs no server, then each program against a Temporal dev
server: what it reports and that it leaves nothing behind."""

import asyncio
import shutil

import pytest
from temporalio.api.workflowservice.v1 import (
    DescribeWorkerDeploymentRequest,
    ListWorkerDeploymentsRequest,
)
from temporalio.client import Client
from temporalio.common import VersioningBehavior, WorkerDeploymentVersion
from temporalio.service import RPCError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import UnsandboxedWorkflowRunner, Worker, WorkerDeploymentConfig

from tools.temporal_checks import connection, priority, routing

ENV = {"TEMPORAL_ADDRESS": "temporal.example:7233", "TEMPORAL_NAMESPACE": "platform-test"}
ONE_PARTITION = [
    "matching.numTaskqueueReadPartitions=1",
    "matching.numTaskqueueWritePartitions=1",
]
FAST = [  # the defaults are minutes (profiles/README.md § Patch)
    'matching.wv.VersionDrainageStatusRefreshInterval="2s"',
    'matching.wv.VersionDrainageStatusVisibilityGracePeriod="2s"',
    'matching.PollerHistoryTTL="5s"',
]


def test_the_connection_comes_from_the_two_variables():
    assert connection(ENV) == ("temporal.example:7233", "platform-test")


@pytest.mark.parametrize("missing", [{}, {"TEMPORAL_ADDRESS": ""}, {"TEMPORAL_NAMESPACE": ""}])
def test_a_missing_variable_is_named_and_nothing_defaults_to_a_local_server(missing):
    with pytest.raises(ValueError) as refused:
        connection({**ENV, **missing} if missing else {})

    absent = [k for k in ENV if not ({**ENV, **missing} if missing else {}).get(k)]
    assert all(name in str(refused.value) for name in absent)


@pytest.mark.parametrize("program", [priority, routing])
def test_either_program_exits_2_without_the_connection(program, capsys):
    assert program.main([], {}) == 2
    err = capsys.readouterr().err
    assert "TEMPORAL_ADDRESS" in err and "TEMPORAL_NAMESPACE" in err


@pytest.mark.parametrize("trials", ["0", "-1", "x"])
def test_the_priority_check_refuses_a_trial_count_below_one(trials):
    with pytest.raises(SystemExit) as refused:
        priority.main(["--trials", trials], ENV)
    assert refused.value.code == 2


def test_the_priority_check_names_everything_it_creates_after_its_run():
    queue, bulk, normal = priority.names("ab12cd34")

    assert queue == "kp-check-priority-ab12cd34"
    assert len(bulk) == priority.BULK and len(normal) == priority.NORMAL
    assert all(w.startswith(f"{queue}-") for w in bulk + normal)
    assert len(set(bulk + normal)) == len(bulk) + len(normal)
    assert priority.names("ef56ab78")[0] != queue


def test_the_positions_of_the_normal_activities_in_run_order():
    order = ["b0", "n0", "b1", "n1", "b2"]

    assert priority.positions(order, ["n0", "n1"]) == [1, 3]
    assert priority.positions(order, ["n0", "n9"]) == [1, None]


@pytest.mark.parametrize(
    ("trials", "passed"),
    [
        ([[1, 2], [1, 2], [1, 2]], True),
        ([[1, 2], [2, 3], [1, 2]], False),  # #131: one trial of three on the default partitions
        ([[1, None]], False),  # a normal Activity that never ran
        ([[2, 1]], True),  # the normal ones share a priority: either may go first
        ([[1, 3]], False),
        ([], False),  # no trial is no evidence
    ],
)
def test_the_priority_verdict_needs_every_normal_activity_first_in_every_trial(trials, passed):
    assert priority.verdict(trials, normal=2) is passed


def test_the_routing_check_names_its_own_deployment_and_queue():
    deployment, queue = routing.names("ab12cd34")

    assert deployment == "kp-check-routing-ab12cd34"
    assert queue == f"{deployment}.orchestration"


def test_the_routing_check_sees_every_deployment_that_is_not_its_own():
    assert routing.foreign(["paper-pdf-1", "kp-check-routing-0a1b2c3d", "markdown-1"]) == [
        "paper-pdf-1",
        "markdown-1",
    ]
    assert routing.foreign(["kp-check-routing-0a1b2c3d"]) == []


@pytest.mark.parametrize(
    ("readings", "failed"),
    [
        ({"before": "r1", "after": "r2", "current": "r2", "completed_s": 0.1}, []),
        ({"before": "r1", "after": "r2", "current": "r2", "completed_s": None}, ["state"]),
        ({"before": "r1", "after": "r1", "current": "r2", "completed_s": 0.1}, ["after"]),
        ({"before": None, "after": "r2", "current": "r2", "completed_s": 0.1}, ["before"]),
        ({"before": "r1", "after": "r2", "current": "r1", "completed_s": 0.1}, ["current"]),
    ],
)
def test_the_routing_verdict_names_each_reading_that_fails(readings, failed):
    assert [f.split(":")[0] for f in routing.failures(readings)] == failed


async def dev_server(*values: str):
    return await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal"),
        dev_server_extra_args=[a for v in values for a in ("--dynamic-config-value", v)],
    )


async def deployments(client: Client) -> list[str]:
    page = await client.workflow_service.list_worker_deployments(
        ListWorkerDeploymentsRequest(namespace=client.namespace)
    )
    return [d.name for d in page.worker_deployments]


@pytest.fixture
def deleted(monkeypatch) -> list[str]:
    """Each workflow ID a check asked Temporal to delete and Temporal accepted. Temporal deletes a
    closed workflow asynchronously (30 s and more on the dev server), so this is the reading."""
    accepted: list[str] = []
    for program in (priority, routing):

        async def spy(client: Client, workflow_ids: list[str], real=program.delete_workflows):
            refused = await real(client, workflow_ids)
            accepted.extend(w for w in workflow_ids if not any(r.startswith(w) for r in refused))
            return refused

        monkeypatch.setattr(program, "delete_workflows", spy)
    return accepted


@pytest.mark.network
async def test_on_one_partition_the_priority_check_passes_and_deletes_its_workflows(
    capsys, deleted
):
    async with await dev_server(*ONE_PARTITION) as env:
        code = await priority.run(env.client, trials=2, run_id="00aa11bb")

        out = capsys.readouterr().out
        assert await deployments(env.client) == []  # an unversioned worker: no promoter sees it

    assert code == 0, out
    lines = out.splitlines()
    assert lines[-1].startswith("PASS priority: 2 of 2 trials")
    assert "partitions 1" in lines[-1]
    started = [w for n in (1, 2) for w in sum(priority.names(f"00aa11bb-{n}")[1:], [])]
    assert sorted(deleted) == sorted(started)


@pytest.mark.network
async def test_the_routing_check_passes_and_deletes_its_deployment(capsys, deleted):
    async with await dev_server(*FAST) as env:
        code = await routing.run(env.client, run_id="00aa11bb")

        out = capsys.readouterr().out
        left = await deployments(env.client)

    assert code == 0, out
    (verdict,) = [line for line in out.splitlines() if line.startswith(("PASS", "FAIL"))]
    assert verdict.startswith("PASS routing:") and "COMPLETED" in verdict
    assert left == []
    assert deleted == routing.workflow_ids("00aa11bb")


@pytest.mark.network
async def test_the_routing_check_refuses_a_namespace_that_holds_another_deployment(capsys):
    """The platform's promoter retires every Worker Deployment not on `profiles`."""
    async with await dev_server(*FAST) as env:
        config = WorkerDeploymentConfig(
            WorkerDeploymentVersion("paper-pdf-1", "b1"),
            use_worker_versioning=True,
            default_versioning_behavior=VersioningBehavior.PINNED,
        )
        async with Worker(
            env.client, task_queue="paper-pdf-1.orchestration", workflows=[routing.Which],
            workflow_runner=UnsandboxedWorkflowRunner(), deployment_config=config,
        ):  # fmt: skip
            for _ in range(100):
                if await deployments(env.client):
                    break
                await asyncio.sleep(0.1)
            code = await routing.run(env.client, run_id="00aa11bb")
        try:
            await env.client.workflow_service.describe_worker_deployment(
                DescribeWorkerDeploymentRequest(
                    namespace=env.client.namespace, deployment_name="kp-check-routing-00aa11bb"
                )
            )
            created = True
        except RPCError:
            created = False

    assert code == 2
    assert "paper-pdf-1" in capsys.readouterr().err
    assert not created
