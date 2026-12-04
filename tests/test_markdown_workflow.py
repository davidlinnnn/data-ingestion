"""The markdown workflow on a real Temporal dev server (#350; Markdown profile design §6), with
in-process workers on the draft profile's four queues, the real parser and Picture OCR, and the
store, reporter, VLM and summary fakes."""

import contextlib
import hashlib
import json
import logging
import uuid
from pathlib import Path

import pytest
from temporalio.client import Client, WorkflowExecutionStatus

from kp_canonicalization.cli import start_request
from kp_canonicalization.families import make_worker
from kp_canonicalization.methods import markdown_mapping
from kp_canonicalization.ports.status_reporter import Progress
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import Ports, Runtime
from kp_canonicalization.workflow import priority, task_queue

pytestmark = pytest.mark.network

REPO = Path(__file__).parents[1]
MARKDOWN_PROFILE = Path(__file__).parent / "profiles" / "markdown-dev.yaml"
CORPUS = REPO / "docs/validation/351/corpus"


@pytest.fixture
def md_runtime() -> Runtime:
    profile = load_profile(MARKDOWN_PROFILE)
    return Runtime(profile=profile, build_id="test-r1", custody_bucket="kp-dev")


async def custody(ports: Ports, path: str, data: bytes, role: str, media_type: str) -> dict:
    sha = hashlib.sha256(data).hexdigest()
    await ports.store.put_if_absent(f"custody/{sha}", data)
    return {"path": path, "role": role, "custody_ref": f"s3://kp-dev/custody/{sha}",
            "sha256": sha, "size": len(data), "media_type": media_type}  # fmt: skip


async def start_input(
    ports: Ports, main: tuple[str, bytes], attachments: dict[str, bytes] | None = None
) -> dict:
    files = [await custody(ports, *main, "main", "text/markdown")]
    for path, data in (attachments or {}).items():
        files.append(await custody(ports, path, data, "attachment", "image/png"))
    request_id = f"req_{uuid.uuid4().hex[:12]}"
    return {
        "request_id": request_id,
        "document_uid": f"doc_{request_id}",
        "source_revision_id": "srv_1",
        "files": files,
        "adopted_version": "markdown@1",
        "adoption_sequence": 1,
        "initiator": "source",
        "priority": "normal",
        "trace_id": "4bf92f3577b34da6",
    }


async def m1_sop(ports: Ports) -> dict:
    root = CORPUS / "m1-sop"
    png = (root / "assets/check.png").read_bytes()
    main = ("m1-sop.md", (root / "m1-sop.md").read_bytes())
    return await start_input(ports, main, {"assets/check.png": png})


@contextlib.asynccontextmanager
async def workers(client: Client, ports: Ports, runtime: Runtime):
    async with contextlib.AsyncExitStack() as stack:
        for queue in runtime.profile.queues:
            await stack.enter_async_context(await make_worker(client, ports, runtime, queue))
        yield


async def process(client: Client, ports: Ports, runtime: Runtime, start: dict) -> dict:
    async with workers(client, ports, runtime):
        return await client.execute_workflow(
            "markdown",
            start,
            id=start["request_id"],
            task_queue=task_queue(runtime.profile.id),
            priority=priority(start["priority"]),
        )


async def test_the_m1_sop_runs_end_to_end_and_reports_four_stages(client, ports, md_runtime):
    start = await m1_sop(ports)

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    result = json.loads(await ports.store.get(outcome["manifest_ref"]))
    assert result["schema"] == "markdown-processing-result/v1"
    # One image used twice: one OCR item and one interpretation, both naming both pictures.
    enrichments = [(e["item_id"], e["target_refs"]) for e in result["enrichments"]]
    pictures = ["#/pictures/0", "#/pictures/1"]
    assert enrichments == [
        ("picture-ocr:#/pictures/0", pictures),
        *[
            (f"standalone-picture-interpretation:#/pictures/0/{field}", pictures)
            for field in ("caption", "chart_values", "description", "figure_type")
        ],
        ("document-summary:#", ["#"]),
    ]
    content = json.loads(await ports.store.get(outcome["candidate"]["ref"]))
    main = await ports.store.get(f"custody/{start['files'][0]['sha256']}")
    await markdown_mapping.validate(content, main, ports.store)  # every check, again
    assert [m["id"] for m in result["profile"]["methods"]][-2:] == [
        "canonical-mapping",
        "markdown-mapping",
    ]

    reports = ports.reporter.reports  # type: ignore[attr-defined]
    assert [(r.seq, r.stage, r.state, r.progress) for r in reports] == [
        (1, "prepare", "running", None),
        (2, "prepare", "succeeded", None),
        (3, "parse", "running", None),
        (4, "parse", "succeeded", None),
        (5, "enrich", "running", Progress(0, 3, "items")),
        (6, "enrich", "succeeded", Progress(3, 3, "items")),
        (7, "finalize", "running", None),
        (8, "finalize", "succeeded", None),
    ]
    assert {r.method_version for r in reports} == {"markdown@1"}
    assert reports[-1].candidate == outcome["candidate"]


async def test_a_missing_attachment_fails_the_request_once_with_a_failure_report(
    client, ports, md_runtime, caplog
):
    start = await start_input(ports, ("doc.md", b"# T\n\n![x](secret/gone.png)\n"))

    # INFO, as a worker logs (cli.log_json_lines); the SDK's DEBUG lines dump whole payloads.
    with caplog.at_level(logging.INFO):
        outcome = await process(client, ports, md_runtime, start)

    ref = f"requests/{start['request_id']}/failure.json"
    failure = json.loads(await ports.store.get(ref))
    assert outcome == {"outcome": "failed", "manifest_ref": ref, "error": failure["error"]}
    error = failure["error"]
    assert (error["reason"], error["metadata"]["cause"], error["retryable"]) == (
        "ATTACHMENT_MISSING", "source", False,
    )  # fmt: skip
    assert error["metadata"]["target"] == "secret/gone.png"  # for the Source only
    history = await client.get_workflow_handle(start["request_id"]).fetch_history()
    parse_attempts = [
        e.activity_task_started_event_attributes.attempt
        for e in history.events
        if e.HasField("activity_task_started_event_attributes")
    ]
    assert len(parse_attempts) >= 1 and max(parse_attempts) == 1  # nothing retried
    last = ports.reporter.reports[-1]  # type: ignore[attr-defined]
    assert (last.stage, last.state, last.manifest_ref) == ("parse", "failed", ref)
    assert "ATTACHMENT_MISSING" in caplog.text  # control: the failure is logged
    assert "secret/gone.png" not in caplog.text  # the markdown wrapper logs no file name


async def test_start_request_starts_the_workflow_of_the_adopted_versions_family(
    client, monkeypatch, ports, md_runtime
):
    async def connect(**_):
        return client

    monkeypatch.setattr("kp_canonicalization.cli.connect", connect)
    start = await m1_sop(ports)

    async with workers(client, ports, md_runtime):
        assert await start_request(start, wait=True) == 0

    described = await client.get_workflow_handle(start["request_id"]).describe()
    assert described.workflow_type == "markdown"
    assert described.status == WorkflowExecutionStatus.COMPLETED


async def test_the_runbook_without_images_runs_to_complete(client, ports, md_runtime):
    root = CORPUS / "runbook-en"
    main = (root / "runbook-en.md").read_bytes()
    start = await start_input(ports, ("runbook-en.md", main))

    outcome = await process(client, ports, md_runtime, start)

    assert outcome["outcome"] == "complete", outcome
    result = json.loads(await ports.store.get(outcome["manifest_ref"]))
    assert [e["item_id"] for e in result["enrichments"]] == ["document-summary:#"]
    content = json.loads(await ports.store.get(outcome["candidate"]["ref"]))
    await markdown_mapping.validate(content, main, ports.store)
    codes = [(x["code"], x["scope"]) for x in content["limitations"]]
    assert ("REMOTE_IMAGE_NOT_CAPTURED", "document") in codes  # its one remote image
