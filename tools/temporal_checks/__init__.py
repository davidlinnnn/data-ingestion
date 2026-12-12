"""On-site checks of a deployed Temporal (#569), run from kp-canonicalization's development
environment: `python -m tools.temporal_checks.priority` and `... .routing`.

Each connects to TEMPORAL_ADDRESS and TEMPORAL_NAMESPACE, as the platform's roles do (no TLS, no
credential), creates only things named with its own prefix and a fresh run id, deletes them
before it ends, prints one verdict line starting PASS or FAIL with what it measured, and exits 0
or 1; 2 when it cannot start (a variable missing, a namespace it must not run in).
"""

import uuid
from collections.abc import Mapping

from temporalio.api.common.v1 import WorkflowExecution
from temporalio.api.workflowservice.v1 import DeleteWorkflowExecutionRequest
from temporalio.client import Client
from temporalio.service import RPCError, RPCStatusCode

VARIABLES = ("TEMPORAL_ADDRESS", "TEMPORAL_NAMESPACE")


def connection(environ: Mapping[str, str]) -> tuple[str, str]:
    """(address, namespace). Raises ValueError naming each variable that is unset or empty:
    unlike the worker, a check never defaults to a local server, which would pass in its place."""
    missing = [name for name in VARIABLES if not environ.get(name)]
    if missing:
        raise ValueError(
            f"set {' and '.join(missing)}: the Temporal frontend and namespace to check"
        )
    return environ["TEMPORAL_ADDRESS"], environ["TEMPORAL_NAMESPACE"]


def new_run_id() -> str:
    return uuid.uuid4().hex[:8]


async def delete_workflows(client: Client, workflow_ids: list[str]) -> list[str]:
    """Deletes each workflow, terminating one still open; returns those Temporal refused."""
    refused = []
    for workflow_id in workflow_ids:
        try:
            await client.workflow_service.delete_workflow_execution(
                DeleteWorkflowExecutionRequest(
                    namespace=client.namespace,
                    workflow_execution=WorkflowExecution(workflow_id=workflow_id),
                )
            )
        except RPCError as error:
            if error.status != RPCStatusCode.NOT_FOUND:  # never started: nothing to delete
                refused.append(f"{workflow_id} ({error.message})")
    return refused
