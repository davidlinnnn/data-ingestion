"""summarize(): the Document Summary's orchestration in workflow code, for every format's
workflow (#155). It runs the summary Activities of kp_canonicalization.stages.summary under one
workflow timer of budgets(); what the summary says is the method package's."""

import asyncio
import math
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import Priority
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from kp_canonicalization.stages import (
        FAILURE_TYPE,
        ChunkInput,
        EnrichInput,
        OutcomeRef,
        OverviewInput,
        SummaryPlan,
    )


CHUNK_ROUNDS = 4  # a chunk's map, verify, a repair and its verify, one after another


def budgets(runtime: dict[str, Any], plan: SummaryPlan) -> tuple[float, float]:
    """(the summary's budget, the overview Activity's least share of it), in seconds, of plan
    (#372). With s = summary_s_per_request and n = summary_concurrency_per_document (runtime):
    the overview's share is ceil(plan.overview_requests / n) x s, the chunks' ceil(plan.chunks
    / n) x CHUNK_ROUNDS x s, and the budget their sum, at least summary_budget_s."""
    s, n = runtime["summary_s_per_request"], runtime["summary_concurrency_per_document"]
    overview = math.ceil(plan.overview_requests / n) * s
    chunks = math.ceil(plan.chunks / n) * CHUNK_ROUNDS * s
    return max(runtime["summary_budget_s"], chunks + overview), overview


async def summarize(
    input: EnrichInput, runtime: dict[str, Any], options: dict[str, Any]
) -> list[OutcomeRef]:
    """The Document Summary's OutcomeRef, from the Activities
    summary_sections, then summary_chunk per chunk (at most summary_concurrency_per_document at
    once, each with fairness key document_uid), then summary_overview, all with options.

    When the summary's budget (budgets(), from summary_sections' start) runs out before every
    chunk returned, the rest are cancelled and summary_overview is told the chunks are
    incomplete; a chunk that failed for good after its retries counts as incomplete too. A
    chunk's ProcessingFailure (ApplicationError of FAILURE_TYPE) is raised, failing the document.
    summary_overview gets what is left of the budget, or its least share when that is more, and a
    start-to-close timeout of that plus external_start_to_close_slack_s.
    """
    started = workflow.time()
    plan = await workflow.execute_activity(
        "summary_sections", input, result_type=SummaryPlan, **options
    )
    if plan.outcome is not None:
        return [plan.outcome]
    budget, overview_share = budgets(runtime, plan)
    deadline = started + budget
    fair = {
        **options,
        "priority": Priority(
            priority_key=workflow.info().priority.priority_key,
            fairness_key=input.document_uid,
        ),
    }
    gate = asyncio.Semaphore(runtime["summary_concurrency_per_document"])

    async def chunk(index: int) -> None:
        async with gate:
            await workflow.execute_activity("summary_chunk", ChunkInput(input, plan, index), **fair)

    tasks = [asyncio.ensure_future(chunk(index)) for index in range(plan.chunks)]
    complete = True
    if tasks:
        done, pending = await asyncio.wait(tasks, timeout=max(0.0, deadline - workflow.time()))
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        complete = not pending
        for task in done:
            error = task.exception()
            if error is None:
                continue
            cause = error.cause if isinstance(error, ActivityError) else None
            if isinstance(cause, ApplicationError) and cause.type == FAILURE_TYPE:
                raise error
            complete = False
    left = max(overview_share, deadline - workflow.time())
    timeout = timedelta(seconds=left + runtime["external_start_to_close_slack_s"])
    outcome = await workflow.execute_activity(
        "summary_overview",
        OverviewInput(input, plan, complete, left),
        result_type=OutcomeRef,
        **{**options, "start_to_close_timeout": timeout},
    )
    return [outcome]
