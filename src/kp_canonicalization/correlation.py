"""The request's correlation ids on every line an Activity logs (#584): the request_id,
document_uid, source_revision_id and trace_id of the start input travel with each Activity the
request schedules, its summary_chunks children's included, in the HEADER Temporal header.
ActivityIds adds them, with the Activity's own ids, to each record logged while it runs, through
any logger: a stage's module logger and a library's too."""

import contextvars
import logging
from typing import Any

from temporalio import activity, workflow
from temporalio.api.common.v1 import Payload
from temporalio.worker import (
    ActivityInboundInterceptor,
    ExecuteActivityInput,
    ExecuteWorkflowInput,
    Interceptor,
    StartActivityInput,
    StartChildWorkflowInput,
    WorkflowInboundInterceptor,
    WorkflowInterceptorClassInput,
    WorkflowOutboundInterceptor,
)

HEADER = "kp-correlation"
FIELDS = ("request_id", "document_uid", "source_revision_id", "trace_id")

_ids: contextvars.ContextVar[dict[str, str]] = contextvars.ContextVar("kp_correlation")


class Correlation(Interceptor):
    """A worker's interceptor: workflows pass HEADER on, Activities read it."""

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _Activity(next)

    def workflow_interceptor_class(
        self, input: WorkflowInterceptorClassInput
    ) -> type[WorkflowInboundInterceptor]:
        return _Workflow


class ActivityIds(logging.Filter):
    """Adds to a record logged in an Activity the Activity's ids, as temporalio's activity
    logger does, when its logger did not, and the request's correlation ids."""

    def filter(self, record: logging.LogRecord) -> bool:
        if not activity.in_activity():
            return True
        if not getattr(record, "temporal_activity", None):
            info = activity.info()
            record.temporal_activity = {
                "workflow_id": info.workflow_id,
                "workflow_run_id": info.workflow_run_id,
                "activity_type": info.activity_type,
            }
        record.correlation = _ids.get({}) | (getattr(record, "correlation", None) or {})
        return True


class _Activity(ActivityInboundInterceptor):
    async def execute_activity(self, input: ExecuteActivityInput) -> Any:
        if header := input.headers.get(HEADER):
            # Not reset: temporalio logs a failed Activity after this returns, in the same task.
            _ids.set(activity.payload_converter().from_payload(header, dict))
        return await self.next.execute_activity(input)


class _Workflow(WorkflowInboundInterceptor):
    header: Payload | None = None

    def init(self, outbound: WorkflowOutboundInterceptor) -> None:
        super().init(_Outbound(outbound, self))

    async def execute_workflow(self, input: ExecuteWorkflowInput) -> Any:
        # A child has its parent's; the request's own workflow takes them from its start input.
        self.header = input.headers.get(HEADER)
        start = input.args[0] if input.args else None
        if self.header is None and isinstance(start, dict):
            ids = {k: start[k] for k in FIELDS if isinstance(start.get(k), str)}
            self.header = workflow.payload_converter().to_payload(ids)
        return await super().execute_workflow(input)


class _Outbound(WorkflowOutboundInterceptor):
    def __init__(self, next: WorkflowOutboundInterceptor, inbound: _Workflow) -> None:
        super().__init__(next)
        self._inbound = inbound

    def start_activity(self, input: StartActivityInput) -> workflow.ActivityHandle[Any]:
        self._add(input)
        return super().start_activity(input)

    async def start_child_workflow(
        self, input: StartChildWorkflowInput
    ) -> workflow.ChildWorkflowHandle[Any, Any]:
        self._add(input)
        return await super().start_child_workflow(input)

    def _add(self, input: StartActivityInput | StartChildWorkflowInput) -> None:
        if self._inbound.header is not None:
            input.headers = {**input.headers, HEADER: self._inbound.header}
