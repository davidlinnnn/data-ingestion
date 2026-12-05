"""The markdown family (#350; Markdown profile design §6): the workflow of
kp_canonicalization.markdown_workflow and the workers of kp_canonicalization.markdown_worker,
on four queues (orchestration, inference, vlm, summary)."""

from typing import Any

from kp_canonicalization.profile import Queue
from kp_canonicalization.stages import Ports, Runtime

# The runtime keys markdown's code reads, as dotted paths, each a number; else the profile does not
# load. Workflow code reads some of them (activity_options, summarize), where a bad value would
# retry the task forever.
REQUIRED_RUNTIME = (
    "heartbeat_interval_s",
    "heartbeat_timeout_s.inference",
    "heartbeat_timeout_s.vlm",
    "heartbeat_timeout_s.summary",
    "start_to_close_s.orchestration",
    "start_to_close_s.inference",
    *(
        f"activity_retry.{queue}.{key}"
        for queue in ("orchestration", "inference", "vlm", "summary")
        for key in ("initial_s", "multiplier", "cap_s", "max_attempts")
    ),
    "external_start_to_close_slack_s",
    "vlm_request_deadline_s.total",
    "vlm_concurrency_per_document",
    "summary_budget_s",
    "summary_concurrency_per_document",
    "summary_s_per_request",
    "summary_requests_per_worker",
    *(f"retry.{key}" for key in ("initial_s", "multiplier", "cap_s", "max_attempts")),
    "request_cap.per_item",
    "request_cap.per_planned_request",
    "request_cap.extra",
    "enrichment_stage_budget_s.hard",
    "preflight.max_bytes",
    "preflight.max_images",
    "preflight.max_image_pixels",
    "status_report_budget_s",
)


async def worker_options(queue: Queue, ports: Ports, runtime: Runtime) -> dict[str, Any]:
    from kp_canonicalization import markdown_worker

    return await markdown_worker.worker_options(queue, ports, runtime)
