"""summarize(): the Document Summary's orchestration in workflow code, for every format's
workflow (#155). It runs the summary Activities of kp_canonicalization.stages.summary under one
workflow timer of the plan's budget_s; what the summary says is the method package's."""

import asyncio
from collections.abc import Iterable
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import Priority
from temporalio.exceptions import ActivityError, ApplicationError, ChildWorkflowError

with workflow.unsafe.imports_passed_through():
    from kp_canonicalization.stages import (
        FAILURE_TYPE,
        ChunkInput,
        ChunksInput,
        EnrichInput,
        OutcomeRef,
        OverviewInput,
        SummaryPlan,
    )

SUMMARY_CHUNKS = "summary_chunks"  # the child workflow type that runs a batch of chunks (#374)


def _processing_failure(error: BaseException) -> bool:
    cause = error.cause if isinstance(error, ActivityError) else None
    return isinstance(cause, ApplicationError) and cause.type == FAILURE_TYPE


async def run_chunks(
    input: EnrichInput,
    plan: SummaryPlan,
    indices: Iterable[int],
    runtime: dict[str, Any],
    options: dict[str, Any],
) -> bool:
    """summary_chunk for each of indices, at most summary_concurrency_per_document at once, each
    with fairness key document_uid. True when every chunk returned; a chunk that failed for good
    after its retries makes it False. A chunk's ProcessingFailure (ApplicationError of
    FAILURE_TYPE) is raised. Cancelled, it cancels the chunks it started and waits for them."""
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

    tasks = [asyncio.ensure_future(chunk(index)) for index in indices]
    try:
        if tasks:
            await asyncio.wait(tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    complete = True
    for task in tasks:
        error = task.exception()
        if error is None:
            continue
        if _processing_failure(error):
            raise error
        complete = False
    return complete


async def _in_children(input: EnrichInput, plan: SummaryPlan, runtime: dict[str, Any]) -> bool:
    """The plan's chunks in child workflows of plan.chunks_per_child, one after another, so that
    each history stays below Temporal's event warning; as run_chunks."""
    info = workflow.info()
    complete = True
    for first in range(0, plan.chunks, plan.chunks_per_child):
        last = min(first + plan.chunks_per_child, plan.chunks)
        try:
            complete &= await workflow.execute_child_workflow(
                SUMMARY_CHUNKS,
                ChunksInput(input, plan, first, last, runtime),
                id=f"{info.workflow_id}/summary/{info.run_id}/{first}",
                result_type=bool,
            )
        except ChildWorkflowError as err:
            if isinstance(err.cause, ActivityError):  # a chunk's ProcessingFailure
                # its own cause kept: an ActivityError's cause is its __cause__
                raise err.cause from err.cause.cause
            raise
    return complete


async def summarize(
    input: EnrichInput, runtime: dict[str, Any], options: dict[str, Any]
) -> list[OutcomeRef]:
    """The Document Summary's OutcomeRef, from the Activities
    summary_sections, then summary_chunk per chunk (run_chunks), then summary_overview, all with
    options. A plan of more than its chunks_per_child chunks runs them in summary_chunks child
    workflows of that many chunks each, one after another, on this workflow's task queue (#374).

    When the plan's budget_s (from summary_sections' start) runs out before every
    chunk returned, the rest are cancelled (with their child workflow) and summary_overview is
    told the chunks are incomplete; a chunk that failed for good after its retries, or a child
    that ended otherwise, counts as incomplete too. A chunk's ProcessingFailure is raised as its
    ActivityError, failing the document.
    summary_overview gets what is left of it, or the plan's overview_share_s when that is more,
    and a start-to-close timeout of that plus external_start_to_close_slack_s.
    """
    started = workflow.time()
    plan = await workflow.execute_activity(
        "summary_sections", input, result_type=SummaryPlan, **options
    )
    if plan.outcome is not None:
        return [plan.outcome]
    deadline = started + plan.budget_s
    if 0 < plan.chunks_per_child < plan.chunks:
        chunks = _in_children(input, plan, runtime)
    else:
        chunks = run_chunks(input, plan, range(plan.chunks), runtime, options)
    task = asyncio.ensure_future(chunks)
    done, _ = await asyncio.wait([task], timeout=max(0.0, deadline - workflow.time()))
    if not done:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        complete = False
    elif (error := task.exception()) is None:
        complete = task.result()
    elif _processing_failure(error):
        raise error
    else:
        complete = False
    left = max(plan.overview_share_s, deadline - workflow.time())
    timeout = timedelta(seconds=left + runtime["external_start_to_close_slack_s"])
    outcome = await workflow.execute_activity(
        "summary_overview",
        OverviewInput(input, plan, complete, left),
        result_type=OutcomeRef,
        **{**options, "start_to_close_timeout": timeout},
    )
    return [outcome]
