"""The paper-pdf family: the workflow, stages and workers of kp_canonicalization.workflow and
kp_canonicalization.worker."""

from typing import Any

from kp_canonicalization.profile import Queue
from kp_canonicalization.stages import Ports, Runtime

# The runtime keys paper-pdf's code reads, as dotted paths, each a number; else the profile does not
# load. Workflow code reads some of them, where a bad value would retry the task forever.
REQUIRED_RUNTIME = (
    "heartbeat_interval_s",
    "heartbeat_timeout_s.inference",
    "heartbeat_timeout_s.vlm",
    "heartbeat_timeout_s.summary",
    "heartbeat_timeout_s.d3",
    "start_to_close_s.orchestration",
    "start_to_close_s.inference",
    *(
        f"activity_retry.{queue}.{key}"
        for queue in ("orchestration", "inference", "vlm", "summary", "d3")
        for key in ("initial_s", "multiplier", "cap_s", "max_attempts")
    ),
    "external_start_to_close_slack_s",
    "vlm_request_deadline_s.connect",
    "vlm_request_deadline_s.total",
    "d3_request_deadline_s.connect",
    "d3_request_deadline_s.total",
    "d3_concurrency_per_document",
    "summary_request_deadline_s.connect",
    "summary_request_deadline_s.total",
    "summary_budget_s",
    "summary_concurrency_per_document",
    "summary_s_per_request",
    "summary_requests_per_worker",
    *(f"retry.{key}" for key in ("initial_s", "multiplier", "cap_s", "max_attempts")),
    "vlm_concurrency_per_document",
    "request_cap.per_item",
    "request_cap.per_planned_request",
    "request_cap.extra",
    "enrichment_stage_budget_s.hard",
    "parse_group_pages",
    "preflight.max_pages",
    "preflight.max_bytes",
    "preflight.max_page_pixels",
    "status_report_budget_s",
)


async def worker_options(queue: Queue, ports: Ports, runtime: Runtime) -> dict[str, Any]:
    from kp_canonicalization import worker  # loads docling and pypdfium: paper-pdf workers only

    return await worker.worker_options(queue, ports, runtime)
