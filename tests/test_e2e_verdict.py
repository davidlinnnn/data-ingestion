"""#510: the end-to-end flow's verdicts see a broken run (docs/validation/510/DESIGN.md §4)."""

from tools.e2e import verdict

NAMES = ["retrieval", "a", "b"]


def request(state: str, phase: str | None = None, rows: str | None = None) -> dict:
    projections = [{"projection": n, "state": rows} for n in NAMES] if rows else []
    return {"state": state, "phase": phase, "projections": projections, "terminal_at": None}


def status(readiness: str, latest: tuple[str, str | None], serving: str = "not_ready") -> dict:
    version = "1" if serving == "ready" else None
    return {
        "readiness": readiness,
        "canonical": {
            "state": "not_ready" if readiness == "not_ready" else "ready",
            "source_version": None if readiness == "not_ready" else "1",
        },
        "serving": [{"projection": n, "state": serving, "source_version": version} for n in NAMES],
        "latest": {"state": latest[0], "phase": latest[1]},
    }


def sample(state: str, phase: str | None, readiness: str) -> tuple[dict, dict]:
    return request(state, phase), status(readiness, (state, phase))


GOOD = [
    sample("queued", None, "not_ready"),
    sample("processing", "canonical", "not_ready"),
    sample("processing", "projections", "canonical_ready"),
    sample("processing", "projections", "partially_ready"),
    sample("succeeded", None, "ready"),
]


def test_a_run_that_only_moves_forward_passes() -> None:
    assert verdict.path(GOOD) == []


def test_the_fast_states_need_not_be_seen() -> None:
    assert verdict.path([GOOD[2], GOOD[4]]) == []


def test_a_request_that_goes_back_fails() -> None:
    back = [*GOOD, sample("processing", "projections", "ready")]
    assert verdict.path(back) == ["request went back: succeeded -> processing/projections"]


def test_a_readiness_that_goes_back_fails() -> None:
    back = [*GOOD[:4], sample("processing", "projections", "canonical_ready"), GOOD[4]]
    assert verdict.path(back) == ["readiness went back: partially_ready -> canonical_ready"]


def test_a_run_never_seen_waiting_for_projections_fails() -> None:
    assert verdict.path([GOOD[0], GOOD[1], GOOD[4]]) == ["processing/projections never seen"]


def test_a_state_outside_the_specification_fails() -> None:
    odd = [GOOD[2], sample("processing", None, "canonical_ready"), GOOD[4]]
    assert verdict.path(odd) == ["request state not in §5.5: processing/None"]


def test_a_run_that_does_not_end_ready_fails() -> None:
    assert verdict.path(GOOD[:4]) == ["ended processing/projections, partially_ready"]


def test_a_document_behind_its_request_fails() -> None:
    behind = (request("succeeded"), status("ready", ("processing", "projections")))
    assert verdict.path([GOOD[2], behind]) == [
        "latest is behind the request: processing/projections < succeeded"
    ]


def test_served_by_every_projection_passes() -> None:
    done = request("succeeded", rows="served") | {"terminal_at": "2026-12-09T00:00:00Z"}
    assert verdict.ready(done, status("ready", ("succeeded", None), "ready"), NAMES, "1") == []


def test_a_projection_that_never_takes_is_not_ready() -> None:
    waiting = request("processing", "projections", rows="waiting")
    found = verdict.ready(
        waiting, status("canonical_ready", ("processing", "projections")), NAMES, "1"
    )
    assert "request is processing, not succeeded" in found
    assert "readiness is canonical_ready, not ready" in found
    assert "row a is waiting, not served" in found


def test_a_missing_row_is_not_ready() -> None:
    done = request("succeeded", rows="served") | {"terminal_at": "t"}
    found = verdict.ready(done, status("ready", ("succeeded", None), "ready"), [*NAMES, "c"], "1")
    assert found == ["row c is missing", "serving c is missing"]


def test_a_time_is_checked_as_a_range() -> None:
    assert verdict.within(12.5, 600) and verdict.within(0, 600)
    assert not verdict.within(-0.1, 600) and not verdict.within(600.1, 600)
    assert not verdict.within(None, 600)


def test_a_document_whose_latest_is_outside_the_specification_fails() -> None:
    odd = (request("succeeded"), status("ready", ("done", None)))
    assert verdict.path([GOOD[2], odd]) == ["latest state not in §5.5: done/None"]


def test_content_of_an_earlier_version_is_not_ready() -> None:
    done = request("succeeded", rows="served") | {"terminal_at": "t"}
    old = status("ready", ("succeeded", None), "ready")
    assert verdict.ready(done, old, [], "2") == ["canonical is ready at 1, not ready at 2"]
