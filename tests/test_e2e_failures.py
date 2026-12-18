"""#638: the verdicts of the canonical failure scenarios (docs/validation/510/DESIGN.md §12) see
each wrong observation: one counter-example per check."""

import copy

import pytest

from tools.e2e import verdict

FIXED = "Processing failed for a platform reason; the platform owner is alerted."
NAMES = ["retrieval", "a", "b"]
KEY = "documents/doc_1/batches/bat_1/0/abc"


def error(**changes) -> dict:
    shown = {
        "domain": "kp-canonicalization",
        "reason": "SOURCE_NOT_FOUND",
        "message": FIXED,
        "retryable": False,
        "metadata": {"cause": "platform", "category": "integrity"},
        "support_ref": "temporal:req_1/run",
        "occurred_at": "2026-12-19T10:00:00Z",
    }
    return shown | changes


def failed(**changes) -> dict:
    shown = {
        "request_id": "req_1",
        "state": "failed",
        "phase": None,
        "terminal_at": "2026-12-19T10:00:01Z",
        "projections": [],
        "error": error(),
    }
    return shown | changes


EXPECT = {"reason": "SOURCE_NOT_FOUND", "cause": "platform", "retryable": False, "keys": []}


def test_a_platform_failure_shown_as_documented_passes() -> None:
    assert verdict.error_shown(error(), EXPECT, [KEY]) == []


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"reason": "PLATFORM_ERROR"}, "reason is PLATFORM_ERROR, not SOURCE_NOT_FOUND"),
        (
            {"domain": "admission.knowledge-platform"},
            "domain is admission.knowledge-platform, not kp-canonicalization",
        ),
        ({"retryable": True}, "retryable is True, not False"),
        ({"metadata": {"cause": "source"}}, "metadata.cause is source, not platform"),
        ({"message": "Source object is absent"}, "message is not the fixed platform sentence"),
    ],
)
def test_each_wrong_field_of_the_error_fails(changes: dict, problem: str) -> None:
    assert problem in verdict.error_shown(error(**changes), EXPECT, [KEY])


def test_no_error_at_all_fails() -> None:
    assert verdict.error_shown(None, EXPECT, [KEY]) == ["the request has no error"]


def test_a_source_failure_carries_the_reporters_message() -> None:
    source = {"reason": "ATTACHMENT_MISSING", "cause": "source", "retryable": False,
              "keys": ["line", "target"]}  # fmt: skip
    shown = error(reason="ATTACHMENT_MISSING", message="Image target matches no attachment",
                  metadata={"cause": "source", "line": "3", "target": "gone.png"})  # fmt: skip
    assert verdict.error_shown(shown, source, [KEY]) == []
    assert verdict.error_shown(shown | {"message": FIXED}, source, [KEY]) == [
        "a source failure shows a platform sentence"
    ]
    assert verdict.error_shown(shown | {"message": ""}, source, [KEY]) == ["message is empty"]
    del shown["metadata"]["target"]
    assert verdict.error_shown(shown, source, [KEY]) == ["metadata has no target"]


def test_expected_metadata_values_are_checked() -> None:
    limit = {"reason": "PAGE_LIMIT_EXCEEDED", "cause": "source", "retryable": False,
             "keys": [], "values": {"limit": "64", "actual": "65"}}  # fmt: skip
    shown = error(reason="PAGE_LIMIT_EXCEEDED", message="Source exceeds the processing limit",
                  metadata={"cause": "source", "limit": "64", "actual": "66"})  # fmt: skip
    assert verdict.error_shown(shown, limit, [KEY]) == ["metadata.actual is 66, not 65"]


@pytest.mark.parametrize(
    "leak",
    [
        f"cannot read {KEY}",
        "http://127.0.0.1:18500/x",
        "s3:bucket",
        "Traceback (most",
        "requests/req_1/failure.json",
    ],
)
def test_internal_text_in_a_source_message_fails(leak: str) -> None:
    source = EXPECT | {"reason": "CORRUPT_PDF", "cause": "source"}
    shown = error(reason="CORRUPT_PDF", message=leak, metadata={"cause": "source"})
    assert verdict.error_shown(shown, source, [KEY]) == [f"message holds internal text: {leak!r}"]


def test_a_failed_request_seen_moving_forward_passes() -> None:
    seen = [{"state": "queued", "phase": None}, {"state": "processing", "phase": "canonical"}]
    assert verdict.failed_path([*seen, failed()]) == []


@pytest.mark.parametrize(
    ("last", "problem"),
    [
        (failed(state="succeeded"), "ended succeeded, not failed"),
        (failed(phase="canonical"), "ended failed/canonical"),
        (failed(terminal_at=None), "terminal_at is empty"),
        (failed(projections=[{"projection": "a"}]), "projections is not empty"),
    ],
)
def test_a_failed_request_shown_otherwise_fails(last: dict, problem: str) -> None:
    assert problem in verdict.failed_path([last])


def test_a_failed_request_that_reached_projections_or_went_back_fails() -> None:
    projections = {"state": "processing", "phase": "projections"}
    assert verdict.failed_path([projections, failed()]) == [
        "the request reached processing/projections"
    ]
    back = [{"state": "processing", "phase": "canonical"}, {"state": "queued", "phase": None}]
    assert verdict.failed_path([*back, failed()]) == [
        "request went back: processing/canonical -> queued"
    ]
    assert verdict.failed_path([]) == ["no sample"]


def test_the_batch_item_follows_its_request() -> None:
    assert verdict.item_follows({"status": "failed", "request_id": "req_1"}, failed()) == []
    assert verdict.item_follows({"status": "processing", "request_id": "req_1"}, failed()) == [
        "the batch item is processing, not failed"
    ]
    assert verdict.item_follows({"status": "failed", "request_id": "req_2"}, failed()) == [
        "the batch item names req_2, not req_1"
    ]


def first_status() -> dict:
    return {
        "readiness": "not_ready",
        "canonical": {"state": "not_ready", "source_version": None, "canonical_revision_id": None},
        "serving": [{"projection": n, "state": "not_ready", "source_version": None} for n in NAMES],
        "latest": {
            "source_version": "1",
            "request_id": "req_1",
            "state": "failed",
            "phase": None,
            "error": error(),
        },  # fmt: skip
    }


def kept_status() -> dict:
    status = first_status()
    status |= {
        "readiness": "ready_stale",
        "canonical": {"state": "stale", "source_version": "1", "canonical_revision_id": "crv_1"},
        "serving": [{"projection": n, "state": "stale", "source_version": "1"} for n in NAMES],
    }
    status["latest"]["source_version"] = "2"
    return status


BEFORE = {"canonical": {"state": "ready", "source_version": "1", "canonical_revision_id": "crv_1"}}


def test_a_first_version_that_failed_has_nothing_to_serve() -> None:
    assert verdict.after_failure(first_status(), failed(), "1", None, NAMES) == []


def test_a_later_version_that_failed_leaves_the_earlier_served_stale() -> None:
    assert verdict.after_failure(kept_status(), failed(), "2", BEFORE, NAMES) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda s: s.update(readiness="ready"), "readiness is ready, not ready_stale"),
        (
            lambda s: s["canonical"].update(canonical_revision_id="crv_2"),
            "canonical is stale at 1 (crv_2), not stale at 1 (crv_1)",
        ),
        (
            lambda s: s["serving"][1].update(state="ready"),
            "serving a is ready at 1, not stale at 1",
        ),
        (lambda s: s["latest"].update(request_id="req_9"), "latest names req_9, not req_1"),
        (lambda s: s["latest"].update(source_version="1"), "latest is version 1, not 2"),
        (lambda s: s["latest"].update(state="processing"), "latest is processing/None"),
        (lambda s: s["latest"].update(error=None), "latest.error differs from the request's"),
    ],
)
def test_a_status_that_disagrees_with_the_failure_fails(change, problem: str) -> None:
    status = kept_status()
    change(status)
    assert problem in verdict.after_failure(status, failed(), "2", BEFORE, NAMES)


def test_a_first_version_shown_with_content_fails() -> None:
    status = first_status()
    status["serving"][0] |= {"state": "ready", "source_version": "1"}
    assert verdict.after_failure(status, failed(), "1", None, NAMES) == [
        "serving retrieval is ready at 1, not not_ready at None"
    ]
    status = first_status()
    status["canonical"]["state"] = "ready"
    assert "canonical is ready at None (None), not not_ready at None (None)" in (
        verdict.after_failure(status, failed(), "1", None, NAMES)
    )


def hits(revision: str) -> list[dict]:
    return [{"document_uid": "doc_1", "source_revision_id": revision, "stale": True}]


def test_nothing_reached_the_projections() -> None:
    assert verdict.untouched([], 10.0, [], None, None, None) == []
    assert verdict.untouched([9.9], 10.0, hits("srv_1"), "srv_1", "crv_1", "crv_1") == []


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (([9.0, 10.0], 10.0, [], None, None, None), "an owner took this Document 1 times after"),
        (
            ([], 10.0, hits("srv_2"), None, None, None),
            "the query finds a first version that failed",
        ),
        (([], 10.0, hits("srv_2"), "srv_1", "crv_1", "crv_1"), "the query finds srv_2, not srv_1"),
        (
            ([], 10.0, [], "srv_1", "crv_1", "crv_1"),
            "the query no longer finds the earlier version",
        ),
        (([], 10.0, [], None, "crv_2", None), "the per-document owner holds crv_2, not None"),
        (
            ([], 10.0, hits("srv_1"), "srv_1", "crv_2", "crv_1"),
            "the per-document owner holds crv_2",
        ),
    ],
)
def test_anything_that_reached_a_projection_fails(args: tuple, problem: str) -> None:
    assert any(p.startswith(problem) for p in verdict.untouched(*args)), verdict.untouched(*args)


def test_a_fault_the_stand_in_never_applied_is_not_established() -> None:
    assert verdict.faulted(2, 2, "kpfaultvlminvalid0a0b0c") == []
    assert verdict.faulted(1, 2, "kpfaultvlminvalid0a0b0c") == [
        "not established: the stand-in applied kpfaultvlminvalid0a0b0c 1 times, not 2+"
    ]


def test_fixed_files_answered_with_the_failed_request_fail() -> None:
    assert verdict.sent_anew("req_2", "req_1") == []
    assert verdict.sent_anew("req_1", "req_1") == ["the fixed files were answered with req_1 again"]


def test_a_projection_missing_from_serving_fails() -> None:
    status = kept_status()
    del status["serving"][2]
    assert verdict.after_failure(status, failed(), "2", BEFORE, NAMES) == [
        "serving has no row for b"
    ]


def rerun_pair() -> tuple[dict, dict, dict]:
    old = failed(retried_by="req_2", terminal_at="2026-12-19T10:00:00Z")
    new = {"request_id": "req_2", "initiator": "operator", "created_at": "2026-12-19T10:10:20Z"}
    status = {"latest": {"request_id": "req_2"}}
    return old, new, status


def test_a_platform_rerun_in_its_interval_passes() -> None:
    assert verdict.rerun(*rerun_pair(), scan_s=30) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda o, n, s: o.update(retried_by=None), "the failed request's retried_by is None"),
        (lambda o, n, s: o.update(state="succeeded"), "the failed request is now succeeded"),
        (lambda o, n, s: n.update(initiator="source"), "the rerun's initiator is source"),
        (lambda o, n, s: s["latest"].update(request_id="req_1"), "latest names req_1, not req_2"),
        (
            lambda o, n, s: n.update(created_at="2026-12-19T10:09:59Z"),
            "the rerun came 599.0 s after the failure, not within 600 to 660 s",
        ),
        (
            lambda o, n, s: n.update(created_at="2026-12-19T10:11:01Z"),
            "the rerun came 661.0 s after the failure, not within 600 to 660 s",
        ),
    ],
)
def test_a_rerun_shown_otherwise_fails(change, problem: str) -> None:
    old, new, status = copy.deepcopy(rerun_pair())
    change(old, new, status)
    assert problem in verdict.rerun(old, new, status, scan_s=30)


@pytest.fixture
def stand_in():
    """The launcher's model stand-in on a free port, with faults of its own."""
    import threading
    from http.server import ThreadingHTTPServer

    from tools.e2e import up

    handler = type("Fresh", (up.StandIn,), {"faults": up.Faults()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def vlm_request(picture: bytes, text: str = "") -> dict:
    import base64

    url = "data:image/png;base64," + base64.b64encode(picture).decode()
    content = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": url}}]
    return {
        "response_format": {"json_schema": {"name": "standalone-picture-interpretation"}},
        "messages": [{"role": "user", "content": content}],
    }


@pytest.mark.network
def test_the_stand_in_fails_only_its_markers_service_until_healed(stand_in) -> None:
    import httpx

    from tools.e2e.failures import marker, png_with

    vlm, summary = marker("vlm", "401"), marker("summary", "503")
    post = lambda body: httpx.post(f"{stand_in}/v1/chat/completions", json=body)  # noqa: E731
    assert post(vlm_request(png_with(vlm))).status_code == 401
    assert post(vlm_request(png_with(""), text=summary)).status_code == 200  # another service's
    httpx.post(f"{stand_in}/e2e/heal/{vlm}").raise_for_status()
    assert post(vlm_request(png_with(vlm))).status_code == 200
    assert httpx.get(f"{stand_in}/e2e/faults").json() == {
        vlm: {"applied": 1, "held": False, "healed": True}
    }
    assert httpx.post(f"{stand_in}/e2e/heal/not-a-marker").status_code == 404
    assert httpx.post(f"{stand_in}/e2e/faults").status_code == 404


@pytest.mark.network
def test_the_stand_in_holds_an_answer_until_released(stand_in) -> None:
    import threading
    import time

    import httpx

    from tools.e2e.failures import marker, png_with

    held = marker("vlm", "hold")
    answers: list[int] = []
    body = vlm_request(png_with(held))
    send = lambda: answers.append(httpx.post(f"{stand_in}/v1/x", json=body).status_code)  # noqa: E731
    sender = threading.Thread(target=send)
    sender.start()
    while not httpx.get(f"{stand_in}/e2e/faults").json().get(held, {}).get("held"):
        time.sleep(0.05)
    assert answers == []
    httpx.post(f"{stand_in}/e2e/release/{held}").raise_for_status()
    sender.join(5)
    assert answers == [200]
