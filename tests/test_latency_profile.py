"""#586: the latency profile's tools (docs/validation/586): the self-test runs in CI, an export
keeps no payload, a summary child joins its request, and a missing input fails by name."""

import base64
import csv
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "docs/validation/586"


def module(name: str):
    spec = importlib.util.spec_from_file_location(f"latency_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


export, profile = module("export"), module("profile")
DAY = "2026-12-13T00:00:"
SECRET = {"files": [{"path": "q3/board-minutes.pdf", "custody_ref": "s3://b/documents/x/0/ab"}]}


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def ev(i: int, t: str, kind: str, **attributes) -> dict:
    snake = "".join(f"_{c}" if c.isupper() else c for c in kind).lstrip("_").upper()
    name = kind[0].lower() + kind[1:] + "EventAttributes"
    return {"eventId": str(i), "eventTime": DAY + t, "eventType": f"EVENT_TYPE_{snake}",
            "taskId": "1", name: attributes}  # fmt: skip


def history(workflow_type: str, activity: str, queue: str) -> list[dict]:
    payload = {"payloads": [{"metadata": {"encoding": b64("json/plain")},
                             "data": b64(json.dumps(SECRET))}]}  # fmt: skip
    q = {"name": f"paper-pdf-1.{queue}", "kind": "TASK_QUEUE_KIND_NORMAL"}
    return [
        ev(1, "01Z", "WorkflowExecutionStarted", workflowType={"name": workflow_type},
           taskQueue={"name": "paper-pdf-1.orchestration"}, input=payload),
        ev(2, "02Z", "ActivityTaskScheduled", activityId="1", activityType={"name": activity},
           taskQueue=q, input=payload),
        ev(3, "02.5Z", "ActivityTaskStarted", scheduledEventId="2", attempt=2,
           lastFailure={"message": "q3/board-minutes.pdf is broken"}),
        ev(4, "03Z", "ActivityTaskCompleted", scheduledEventId="2", startedEventId="3",
           result=payload),
        ev(5, "04Z", "WorkflowExecutionCompleted", result=payload),
    ]  # fmt: skip


def test_the_profile_selftest_passes() -> None:
    done = subprocess.run(
        [sys.executable, "-I", str(HERE / "profile.py"), "--selftest"],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == "selftest ok"


def test_an_exported_history_keeps_the_times_and_names_and_no_payload(tmp_path: Path) -> None:
    events = history("paper-pdf", "parse_group", "inference")
    entry = export.write_history(tmp_path, "req_1", "run-1", None, events)
    text = (tmp_path / entry["file"]).read_text()
    for leaked in ("board-minutes", "custody", "payloads", "broken", b64(json.dumps(SECRET))[:20]):
        assert leaked not in text
    kept = json.loads(text)["events"]
    assert kept[0]["workflowExecutionStartedEventAttributes"] == {
        "workflowType": {"name": "paper-pdf"},
        "taskQueue": {"name": "paper-pdf-1.orchestration"},
    }
    assert kept[1]["activityTaskScheduledEventAttributes"] == {
        "activityType": {"name": "parse_group"},
        "taskQueue": {"name": "paper-pdf-1.inference"},
    }
    assert kept[2]["activityTaskStartedEventAttributes"] == {"scheduledEventId": "2", "attempt": 2}
    wf = profile.parse_history(kept)
    assert wf["type"] == "paper-pdf" and wf["activities"][0]["execution_s"] == 0.5


def write_run(run: Path, histories: bool = True, final_state: str | None = None) -> None:
    """A complete export of one succeeded request with a summary child, as export.py names it.
    With `final_state`, the export has that column and the request formed no acceptance."""
    ns = run / "histories" / "kp"
    ns.mkdir(parents=True)
    child = "req_1/summary/run-1/0"  # summarize.py's child id: the parent's id and run, slashes
    entries = []
    if histories:
        parent = history("paper-pdf", "finalize", "orchestration")
        chunks = history("summary_chunks", "summary_chunk", "summary")
        entries = [
            export.write_history(ns, "req_1", "run-1", None, parent),
            export.write_history(ns, child, "run-c", "req_1", chunks),
        ]
    (ns / "_list.json").write_text(json.dumps(entries))
    tables = {
        "request": [{"request_id": "req_1", "kind": "process", "document_uid": "u1",
                     "batch_id": "b1", "state": "succeeded"}],
        "batch": [{"batch_id": "b1", "created_at": DAY + "00Z", "finalized_at": DAY + "00.5Z"}],
        "outbox": [{"request_id": "req_1", "dispatched_at": DAY + "00.9Z"}],
        "canonical_revision": [{"request_id": "req_1", "accepted_at": DAY + "05Z"}],
        "document": [{"document_uid": "u1", "document_id": "s:d1"}],
    }  # fmt: skip
    if final_state is not None:
        tables["request"][0]["final_state"] = final_state
        tables["canonical_revision"][0] = {"request_id": "req_other", "accepted_at": DAY + "05Z"}
    (run / "db").mkdir()
    for name, rows in tables.items():
        with (run / "db" / f"{name}.csv").open("w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (run / "logs").mkdir()
    line = {"time": DAY + "06Z", "level": "INFO", "logger": "kp_admission.handoff",
            "message": "handoff take", "projection": "retrieval", "operation": "take",
            "items_count": 1, "counts": {"offered": 1},
            "items": [{"document_uid": "u1", "resource_id": "r", "seq": 1, "action": "write",
                       "kind": "paper", "result": "offered"}]}  # fmt: skip
    (run / "logs" / "api.log").write_text(json.dumps(line) + "\n")


def test_a_summary_child_joins_its_request(tmp_path: Path) -> None:
    write_run(tmp_path)
    [doc] = profile.documents(profile.load(tmp_path), "retrieval")
    assert sorted(a["activity_type"] for a in doc["activities"]) == ["finalize", "summary_chunk"]
    assert doc["stages"]["canonical accepted -> taken (retrieval)"] == 1.0


@pytest.mark.parametrize("missing", ["db/batch.csv", "logs", "histories"])
def test_a_missing_input_fails_by_name(tmp_path: Path, missing: str) -> None:
    write_run(tmp_path)
    path = tmp_path / missing
    shutil.rmtree(path) if path.is_dir() else path.unlink()
    with pytest.raises(SystemExit, match=missing):
        profile.load(tmp_path)


def test_a_succeeded_request_without_its_history_fails(tmp_path: Path) -> None:
    write_run(tmp_path, histories=False)
    with pytest.raises(SystemExit, match="req_1"):
        profile.documents(profile.load(tmp_path), "retrieval")


def test_a_request_cut_by_a_deletion_is_profiled_without_an_acceptance(tmp_path: Path) -> None:
    """Seen on a cluster: the Document was deleted while it was processed. The workflow ran to
    its end, the request is stored `succeeded` with final state `cancelled`, and no acceptance
    exists. That is no missing input."""
    write_run(tmp_path, final_state="cancelled")
    [doc] = profile.documents(profile.load(tmp_path), "retrieval")
    assert (doc["state"], doc["format"]) == ("cancelled", "PDF")
    assert doc["stages"]["finalize -> canonical accepted"] is None
    assert doc["stages"]["canonical accepted -> taken (retrieval)"] is None
    assert doc["stages"]["workflow started -> finalize Activity closed"] is not None


@pytest.mark.parametrize("final_state", ["", "succeeded"])
def test_a_request_that_ended_well_without_its_acceptance_still_fails(
    tmp_path: Path, final_state: str
) -> None:
    write_run(tmp_path, final_state=final_state)
    with pytest.raises(SystemExit, match="req_1"):
        profile.documents(profile.load(tmp_path), "retrieval")


def test_the_export_asks_for_the_final_state() -> None:
    assert "final_state" in export.QUERIES["request"]


def test_a_projection_no_log_line_names_fails(tmp_path: Path) -> None:
    write_run(tmp_path)
    with pytest.raises(SystemExit, match="rag-index"):
        profile.documents(profile.load(tmp_path), "rag-index")


def test_proxy_metadata_never_stops_the_call() -> None:
    proxy = module("proxy")
    odd = b'{"response_format": {"json_schema": "x"}}'  # request_meta raises on it
    assert proxy.metadata(proxy.request_meta, odd) == {"meta_error": "AttributeError"}
    assert proxy.metadata(proxy.request_meta, b"%PDF-1.7 \xff") == {}


def test_export_finds_a_child_in_temporal_s_own_json() -> None:
    from temporalio.api.enums.v1 import EventType
    from temporalio.api.history.v1 import HistoryEvent
    from temporalio.client import WorkflowHistory

    started = EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_STARTED
    event = HistoryEvent(event_id=5, event_type=started)
    run = event.child_workflow_execution_started_event_attributes.workflow_execution
    run.workflow_id, run.run_id = "req_1/summary/run-1/0", "run-c"
    events = WorkflowHistory("req_1", [event]).to_json_dict()["events"]
    assert export.child_runs(events) == [("req_1/summary/run-1/0", "run-c")]


def test_a_log_without_handoff_lines_leaves_the_projection_stages_empty(tmp_path: Path) -> None:
    write_run(tmp_path)
    (tmp_path / "logs" / "api.log").write_text('{"logger": "uvicorn.access"}\n')
    [doc] = profile.documents(profile.load(tmp_path), "retrieval")
    assert doc["stages"]["canonical accepted -> taken (retrieval)"] is None
    assert doc["stages"]["finalize -> canonical accepted"] == 4.5


def test_export_reads_the_previous_log_of_each_restarted_container_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An api pod with a sidecar whose api container alone restarted: `--all-containers
    --previous` fails on the sidecar, so each restarted container is read by name."""
    fake = tmp_path / "bin" / "kubectl"
    fake.parent.mkdir()
    fake.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *"get pods"*) echo pod/kp-api-1 ;;\n'
        '  *jsonpath*) printf "api 1\\nistio-proxy 0\\n" ;;\n'
        '  *"--previous"*"-c api"*|*"-c api"*"--previous"*) echo "before the restart" ;;\n'
        '  *"--previous"*) echo "previous terminated container not found" >&2; exit 1 ;;\n'
        '  *logs*) echo "after the restart" ;;\n'
        "esac\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:{__import__('os').environ['PATH']}")
    args = export.argparse.Namespace(
        k8s_namespace="kp", kubeconfig=None, context=None,
        selector="app.kubernetes.io/component=api", since=export.since_time("2026-12-13T00:00:00Z"),
    )  # fmt: skip
    assert export.export_kubectl_logs(args, tmp_path) == 1
    logs = {p.name: p.read_text() for p in (tmp_path / "logs").iterdir()}
    assert logs == {
        "kp-api-1.log": "after the restart\n",
        "kp-api-1.api.previous.log": "before the restart\n",
    }
