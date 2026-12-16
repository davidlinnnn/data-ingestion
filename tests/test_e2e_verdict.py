"""#510: the end-to-end flow's verdicts see a broken run (docs/validation/510/DESIGN.md §4)."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

import pytest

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


# #588: the timeline and the mid-flight scenarios (docs/validation/510/DESIGN.md §9)


def row(name: str, state: str, **fields) -> dict:
    return {"projection": name, "state": state, "error": None, "taken_at": None} | fields


def served(state: str, phase: str | None, rows: dict[str, dict] | None = None) -> dict:
    found = request(state, phase)
    return found | {"projections": list((rows or {}).values()), "error": None}


def showing(readiness: str, serving: Mapping[str, tuple[str, str | None]], version="1") -> dict:
    canonical = {"state": "not_ready", "source_version": None, "canonical_revision_id": None}
    if readiness != "not_ready":
        canonical = {"state": "ready", "source_version": version, "canonical_revision_id": "crv"}
    return {
        "readiness": readiness,
        "canonical": canonical,
        "serving": [
            {"projection": n, "state": s, "source_version": v} for n, (s, v) in serving.items()
        ],
        "latest": {"state": "processing", "phase": "projections"},
    }


NONE = dict.fromkeys(NAMES, ("not_ready", None))
SOME = {"retrieval": ("ready", "1"), "a": ("ready", "1"), "b": ("not_ready", None)}
ALL = dict.fromkeys(NAMES, ("ready", "1"))


def test_a_readiness_that_agrees_with_its_serving_passes() -> None:
    assert verdict.agrees(showing("canonical_ready", NONE)) == []
    assert verdict.agrees(showing("partially_ready", SOME)) == []
    assert verdict.agrees(showing("ready", ALL)) == []
    stale = ALL | {"b": ("stale", "1")}
    assert verdict.agrees(showing("ready_stale", stale, "2")) == []
    assert verdict.agrees(showing("not_ready", NONE)) == []


def test_a_readiness_ahead_of_its_serving_fails() -> None:
    assert verdict.agrees(showing("partially_ready", NONE)) == [
        "readiness partially_ready, but serving gives canonical_ready"
    ]
    assert verdict.agrees(showing("ready", SOME)) == [
        "readiness ready, but serving gives partially_ready"
    ]


def test_a_deletion_has_no_serving_to_agree_with() -> None:
    assert verdict.agrees(showing("deleting", NONE) | {"canonical": None, "serving": []}) == []
    assert verdict.agrees(showing("not_ready", NONE) | {"canonical": None}) == []


def test_a_platform_timestamp_without_a_zone_is_refused() -> None:
    with pytest.raises(AssertionError):
        verdict.seconds("2026-12-13T00:00:01", TAKEN)
    with pytest.raises(AssertionError):
        verdict.seconds(TAKEN, "2026-12-13T00:00:01")


TAKEN = "2026-12-13T00:00:00+00:00"


def moment(
    t: float,
    readiness: str,
    rows: str,
    state: str = "processing",
    phase: str | None = "projections",
):
    """retrieval served, b waiting with a take, at `t`, as the timeline needs, unless changed."""
    shown = {
        "retrieval": row("retrieval", "served"),
        "a": row("a", "served"),
        "b": row("b", rows, taken_at=TAKEN if rows == "waiting" else None),
    }
    serving = SOME if readiness == "partially_ready" else ALL
    if readiness == "canonical_ready":
        serving = NONE
    found = served(state, phase, shown) | {"terminal_at": TAKEN if state == "succeeded" else None}
    shown_status = showing(readiness, serving) | {"latest": {"state": state, "phase": phase}}
    return t, found, shown_status


def early(t: float, state: str, phase: str | None) -> tuple[float, dict, dict]:
    return (
        t,
        served(state, phase),
        showing("not_ready", NONE) | {"latest": {"state": state, "phase": phase}},
    )


TIMELINE = [
    early(0.0, "queued", None),
    early(0.5, "processing", "canonical"),
    moment(3.0, "partially_ready", "waiting"),
    moment(4.0, "partially_ready", "waiting"),
    moment(9.0, "ready", "served", "succeeded", None),
]


def test_retrieval_first_while_the_wiki_writes_passes() -> None:
    assert verdict.timeline(TIMELINE, 3.5, "retrieval", "b") == []


def test_a_hit_only_after_the_wiki_wrote_is_not_the_timeline() -> None:
    assert verdict.timeline(TIMELINE, 8.0, "retrieval", "b") == [
        "no sample showed retrieval served, b waiting with a take, partially_ready"
        " and the word found, together"
    ]


def test_the_wiki_row_without_a_take_is_not_the_timeline() -> None:
    untaken = [*TIMELINE[:2], moment(3.0, "partially_ready", "failed"), TIMELINE[4]]
    assert verdict.timeline(untaken, 2.0, "retrieval", "b") == [
        "no sample showed retrieval served, b waiting with a take, partially_ready"
        " and the word found, together"
    ]


def changed(sample: tuple, request: dict | None = None, status: dict | None = None) -> tuple:
    t, found, shown = sample
    return t, found | (request or {}), shown | (status or {})


MOMENT = moment(3.0, "partially_ready", "waiting")


def rows_with(**rows: dict) -> dict:
    found: dict = MOMENT[1]
    kept = [r for r in found["projections"] if r["projection"] not in rows]
    return {"projections": kept + list(rows.values())}


@pytest.mark.parametrize(
    ("sample", "hit_at"),
    [
        (MOMENT, None),  # the query never found it
        (MOMENT, 3.5),  # found only after this sample
        (changed(MOMENT, {"state": "succeeded", "phase": None}), 2.0),
        (changed(MOMENT, {"phase": "canonical"}), 2.0),
        (changed(MOMENT, rows_with(retrieval=row("retrieval", "waiting"))), 2.0),
        (changed(MOMENT, rows_with(b=row("b", "served", taken_at=TAKEN))), 2.0),
        (changed(MOMENT, rows_with(b=row("b", "waiting"))), 2.0),  # no take
        (changed(MOMENT, status={"readiness": "ready_stale"}), 2.0),
        (changed(MOMENT, status={"canonical": {"state": "not_ready"}}), 2.0),
    ],
)
def test_each_part_of_the_timeline_moment_is_needed(sample: tuple, hit_at: float | None) -> None:
    assert verdict.writing(MOMENT, 2.0, "retrieval", "b")
    assert not verdict.writing(sample, hit_at, "retrieval", "b")


def test_a_timeline_never_seen_in_canonical_processing_fails() -> None:
    fast = [TIMELINE[0], *TIMELINE[2:]]
    assert verdict.timeline(fast, 3.5, "retrieval", "b") == ["processing/canonical never seen"]


def test_a_timeline_whose_readiness_disagrees_with_its_serving_fails() -> None:
    t, found, shown = moment(3.0, "partially_ready", "waiting")
    wrong = [*TIMELINE[:2], (t, found, shown | {"serving": showing("x", NONE)["serving"]})]
    assert verdict.timeline([*wrong, TIMELINE[4]], 2.0, "retrieval", "b")[0] == (
        "readiness partially_ready, but serving gives canonical_ready"
    )


def test_a_timeline_that_goes_back_fails_as_scenario_5_does() -> None:
    back = [*TIMELINE, early(10.0, "processing", "canonical")]
    assert "request went back: succeeded -> processing/canonical" in verdict.timeline(
        back, 3.5, "retrieval", "b"
    )


def declared(status: str, request_id: str = "r1", state: str = "finalized", **item) -> dict:
    """The declaration's own answer to a resend of one item (Source API §5.2)."""
    return {"state": state, "items": [{"status": status, "request_id": request_id} | item]}


def test_a_resend_while_processing_is_queued_with_the_same_request() -> None:
    around = [served("queued", None), served("processing", "canonical")]
    assert verdict.resent(declared("queued"), "r1", around, "r1", "queued") == []


def test_a_resend_while_processing_that_opens_a_request_fails() -> None:
    around = [served("processing", "canonical"), served("processing", "canonical")]
    assert verdict.resent(declared("queued", "r2"), "r1", around, "r2", "queued") == [
        "the item names r2, not r1",
        "the Document's latest request is r2, not r1",
    ]


def test_a_resend_not_inside_canonical_processing_is_not_established() -> None:
    around = [served("processing", "canonical"), served("processing", "projections")]
    assert verdict.resent(declared("unchanged"), "r1", around, "r1", "queued") == [
        "not established: the request was processing/projections around the resend",
        "the item is unchanged, not queued",
    ]


def test_a_resend_once_done_is_unchanged() -> None:
    around = [served("succeeded", None)] * 2
    assert verdict.resent(declared("unchanged"), "r1", around, "r1", "unchanged") == []
    assert verdict.resent(declared("queued"), "r1", around, "r1", "unchanged") == [
        "the item is queued, not unchanged"
    ]


def test_a_resend_meant_once_done_while_still_active_is_not_established() -> None:
    around = [served("processing", "canonical"), served("succeeded", None)]
    assert verdict.resent(declared("unchanged"), "r1", around, "r1", "unchanged") == [
        "not established: the request was processing/canonical around the resend"
    ]


def test_a_resend_that_asks_for_an_upload_or_a_finalize_fails() -> None:
    around = [served("succeeded", None)] * 2
    upload = declared("unchanged", uploads=[{"path": "main.pdf"}])
    assert verdict.resent(upload, "r1", around, "r1", "unchanged") == [
        "the declaration asked for 1 upload"
    ]
    left_open = declared("unchanged", state="open")
    assert verdict.resent(left_open, "r1", around, "r1", "unchanged") == [
        "the declaration left the batch open for a finalize"
    ]


def kept(old: str, new_row: dict, readiness: str, a_serving: tuple[str, str]) -> tuple:
    old_request = served(old, None if old == "succeeded" else "projections")
    new = served("processing", "projections", {"a": new_row}) | {"source_version": "2"}
    shown = showing(readiness, ALL | {"a": a_serving}, "2")
    return old_request | {"source_version": "1"}, new, shown


def test_the_older_version_served_first_passes() -> None:
    moments = [kept("succeeded", row("a", "waiting", details=None), "ready_stale", ("stale", "1"))]
    assert verdict.kept(moments, "a") == []


def test_a_newer_row_showing_the_older_take_fails() -> None:
    taken = row("a", "waiting", taken_at=TAKEN, details=None)
    moments = [kept("succeeded", taken, "ready_stale", ("stale", "1"))]
    assert verdict.kept(moments, "a") == [
        "no sample showed the older request succeeded, the newer row a waiting with no take,"
        " ready_stale and a serving version 1 as stale"
    ]


def test_an_older_request_still_waiting_is_not_the_kept_write() -> None:
    moments = [kept("processing", row("a", "waiting"), "ready_stale", ("stale", "1"))]
    assert verdict.kept(moments, "a") != []


WAITING = row("a", "waiting", details=None)


@pytest.mark.parametrize(
    "moment",
    [
        kept("succeeded", row("a", "served", details=None), "ready_stale", ("stale", "1")),
        kept(
            "succeeded", row("a", "waiting", details={"stage": "x"}), "ready_stale", ("stale", "1")
        ),
        kept("succeeded", WAITING, "ready", ("stale", "1")),
        kept("succeeded", WAITING, "ready_stale", ("ready", "1")),
        kept("succeeded", WAITING, "ready_stale", ("stale", "2")),  # stale, but not the older one
        (lambda o, n, s: (o, n | {"state": "succeeded", "phase": None}, s))(
            *kept("succeeded", WAITING, "ready_stale", ("stale", "1"))
        ),
    ],
)
def test_each_part_of_the_kept_moment_is_needed(moment: tuple) -> None:
    assert verdict.kept([moment], "a") != []


def version(source_version: str | None) -> dict:
    return {"canonical": {"source_version": source_version}}


def test_canonical_content_that_only_moves_forward_passes() -> None:
    assert verdict.forward([version(None), version("1"), version("2"), version("2")]) == []


def test_a_document_with_no_canonical_content_has_no_version_to_compare() -> None:
    assert verdict.forward([{"canonical": None}, version("1")]) == []


def test_canonical_content_that_moves_back_fails() -> None:
    assert verdict.forward([version("2"), version("1")]) == ["canonical went back: 2 -> 1"]


def deleting(holder_row: str = "waiting", held: list[str] | None = None) -> tuple[dict, dict]:
    rows = {n: {"projection": n, "state": "removed"} for n in NAMES}
    rows["a"] = {"projection": "a", "state": holder_row}
    found = {"state": "processing", "projections": list(rows.values())}
    deletion = {"state": "processing", "held_by": ["a"] if held is None else held}
    return found, {"readiness": "deleting", "canonical": None, "serving": [], "deletion": deletion}


def deleted() -> tuple[dict, dict]:
    rows = [{"projection": n, "state": "removed"} for n in NAMES]
    deletion = {"state": "succeeded", "held_by": []}
    shown = {"readiness": "deleted", "canonical": None, "serving": [], "deletion": deletion}
    return {"state": "succeeded", "projections": rows}, shown


CANCELLED = served("cancelled", None)


def test_a_deletion_in_canonical_processing_passes() -> None:
    before = served("processing", "canonical")
    seen = [deleting("removed", []), deleted()]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES) == []
    assert verdict.deleted_midway(before, [CANCELLED], [deleted()], NAMES) == []


def test_a_deletion_not_made_in_canonical_processing_is_not_established() -> None:
    before = served("processing", "projections")
    assert verdict.deleted_midway(before, [CANCELLED], [deleted()], NAMES) == [
        "not established: the request was processing/projections before the deletion"
    ]


def test_a_deletion_before_processing_started_is_not_established() -> None:
    """`queued` does not show that processing runs. Seen on a cluster: the DELETE came 10 ms
    after finalize, before any workflow started, and no processing was cut."""
    before = served("queued", None)
    assert verdict.deleted_midway(before, [CANCELLED], [deleted()], NAMES) == [
        "not established: the request was queued before the deletion"
    ]


def test_a_request_that_runs_on_after_the_deletion_fails() -> None:
    before = served("processing", "canonical")
    on = served("processing", "projections")
    assert verdict.deleted_midway(before, [CANCELLED, on], [deleted()], NAMES) == [
        "the process request showed processing/projections after the deletion"
    ]


def test_a_deletion_that_shows_content_fails() -> None:
    before = served("processing", "canonical")
    found, shown = deleting("removed", [])
    seen = (found, shown | {"canonical": {"state": "ready"}})
    assert verdict.deleted_midway(before, [CANCELLED], [seen, deleted()], NAMES) == [
        "the status showed canonical content or serving during the deletion"
    ]


def test_a_cancelled_request_with_rows_missed_canonical_processing() -> None:
    before = served("processing", "canonical")
    with_rows = served("cancelled", None, {"a": row("a", "waiting")})
    assert verdict.deleted_midway(before, [with_rows], [deleted()], NAMES) == [
        "not established: canonical processing ended before the deletion (the cancelled request"
        " has rows)"
    ]


def test_a_deletion_read_without_its_deletion_block_is_a_problem_not_an_error() -> None:
    before = served("processing", "projections")
    found, shown = deleting()
    seen = [(found, shown | {"deletion": None}), deleted()]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES, holder="a") == [
        "no sample showed a holding the deletion while its write window was open"
    ]
    last, done = deleted()
    assert verdict.deleted_midway(
        before, [CANCELLED], [deleting(), (last, done | {"deletion": None})], NAMES, holder="a"
    ) == ["deletion after the judgment: None"]


def test_a_deletion_that_does_not_complete_fails() -> None:
    before = served("processing", "canonical")
    assert verdict.deleted_midway(before, [CANCELLED], [deleting("removed", [])], NAMES) == [
        "the deletion ended processing, deleting"
    ]


def test_a_deletion_behind_a_write_passes_when_the_writer_holds_it() -> None:
    before = served("processing", "projections")
    seen = [deleting(), deleted()]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES, holder="a") == []


def test_a_cancelled_request_has_the_rows_of_the_write_it_was_cut_in() -> None:
    before = served("processing", "projections")
    with_rows = served("cancelled", None, {"a": row("a", "waiting")})
    assert verdict.deleted_midway(before, [with_rows], [deleting(), deleted()], NAMES, "a") == []


def test_a_deletion_behind_a_write_not_made_while_writing_is_not_established() -> None:
    before = served("processing", "canonical")
    assert verdict.deleted_midway(before, [CANCELLED], [deleting(), deleted()], NAMES, "a") == [
        "not established: the request was processing/canonical before the deletion"
    ]


def test_a_deletion_held_by_a_projection_whose_row_is_removed_is_not_the_held_write() -> None:
    before = served("processing", "projections")
    seen = [deleting("removed"), deleted()]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES, holder="a") == [
        "no sample showed a holding the deletion while its write window was open"
    ]


@pytest.mark.parametrize("shown", [{"readiness": "ready"}, {"serving": [{"projection": "a"}]}])
def test_a_deletion_that_shows_a_readiness_or_serving_fails(shown: dict) -> None:
    before = served("processing", "canonical")
    found, status = deleting("removed", [])
    seen = [(found, status | shown), deleted()]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES) == [
        "the status showed canonical content or serving during the deletion"
    ]


def test_a_deletion_never_read_fails() -> None:
    before = served("processing", "canonical")
    assert verdict.deleted_midway(before, [CANCELLED], [], NAMES) == ["the deletion was never read"]


def test_a_deletion_judged_with_a_row_not_removed_fails() -> None:
    before = served("processing", "canonical")
    last, shown = deleted()
    rows = [{"projection": n, "state": "removed"} for n in NAMES[:2]]
    seen = [(last | {"projections": rows}, shown)]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES) == [f"delete rows: {rows}"]


def test_a_deletion_that_never_showed_the_writer_holding_it_fails() -> None:
    before = served("processing", "projections")
    seen = [deleting("removed", []), deleted()]
    assert verdict.deleted_midway(before, [CANCELLED], seen, NAMES, holder="a") == [
        "no sample showed a holding the deletion while its write window was open"
    ]


WAIT = 60.0


def stall(
    t: float,
    taken: str | None,
    occurred: str | None,
    state: str = "waiting",
    phase: str = "projections",
):
    error = None
    if occurred:
        error = {
            "domain": "admission.knowledge-platform",
            "reason": "PROGRESS_STALLED",
            "metadata": {"cause": "platform"},
            "retryable": False,
            "message": "Not finished within the time limit; the platform owner is alerted.",
            "occurred_at": occurred,
        }
    a = row("a", state, taken_at=taken, error=error)
    request_state = "succeeded" if state == "served" else "processing"
    found = served(request_state, phase if request_state == "processing" else None, {"a": a})
    return t, found, showing("ready" if state == "served" else "partially_ready", ALL)


FIRST, SECOND = "2026-12-13T00:00:00+00:00", "2026-12-13T00:01:31+00:00"
DUE = "2026-12-13T00:01:00+00:00"
SILENT = [
    stall(1.0, FIRST, None),
    stall(30.0, FIRST, None),
    stall(61.0, FIRST, DUE),
    stall(92.0, SECOND, DUE),
    stall(93.0, None, None, "served"),
]


def test_a_silent_owner_stalled_then_offered_again_passes() -> None:
    assert verdict.stalled(SILENT, "a", [0.5, 91.5], WAIT) == []


def test_an_offer_given_again_before_its_retry_interval_fails() -> None:
    assert verdict.stalled(SILENT, "a", [0.5, 70.0], WAIT) == [
        "offered again after 69.5 s, expected at least 90 s"
    ]


def test_a_stall_shown_before_the_wait_passed_fails() -> None:
    early_stall = [stall(30.0, FIRST, "2026-12-13T00:00:30+00:00"), *SILENT[2:]]
    assert verdict.stalled(early_stall, "a", [0.5, 91.5], WAIT) == [
        "PROGRESS_STALLED shown 29.5 s after the take, before the wait of 60 s"
    ]


def test_a_silent_owner_never_shown_stalled_fails() -> None:
    quiet = [SILENT[0], SILENT[1], SILENT[4]]
    assert verdict.stalled(quiet, "a", [0.5, 91.5], WAIT) == [
        "no sample showed a waiting with PROGRESS_STALLED at its wait's end",
        "no sample showed a's second take beside PROGRESS_STALLED",
    ]


@pytest.mark.parametrize("takes", [[], [0.5]])
def test_a_silent_owner_not_offered_it_twice_fails(takes: list[float]) -> None:
    assert verdict.stalled(SILENT, "a", takes, WAIT) == [f"the owner took it {len(takes)} times"]


@pytest.mark.parametrize("off", [{"state": "failed"}, {"phase": "canonical"}])
def test_a_stall_on_a_row_not_waiting_for_projections_is_not_the_stall(off: dict) -> None:
    def moved(sample: tuple) -> tuple:
        t, found, shown = sample
        if "state" in off:
            found = found | {"projections": [r | off for r in found["projections"]]}
        return t, found | {k: v for k, v in off.items() if k == "phase"}, shown

    odd = [*SILENT[:2], moved(SILENT[2]), moved(SILENT[3]), SILENT[4]]
    found = verdict.stalled(odd, "a", [0.5, 91.5], WAIT)
    assert found[:2] == [
        "no sample showed a waiting with PROGRESS_STALLED at its wait's end",
        "no sample showed a's second take beside PROGRESS_STALLED",
    ]


def test_a_request_stalled_in_canonical_processing_is_not_a_projection_stall() -> None:
    t, found, shown = SILENT[0]
    canonical = (
        0.2,
        found | {"phase": "canonical", "error": {"reason": "PROGRESS_STALLED"}},
        shown,
    )
    assert verdict.stalled([canonical, *SILENT], "a", [0.5, 91.5], WAIT) == []


def test_a_stall_dated_off_its_wait_fails() -> None:
    late = "2026-12-13T00:01:10+00:00"
    off = [*SILENT[:2], stall(71.0, FIRST, late), stall(92.0, SECOND, late), SILENT[4]]
    assert verdict.stalled(off, "a", [0.5, 91.5], WAIT) == [
        "no sample showed a waiting with PROGRESS_STALLED at its wait's end"
    ]


def test_a_stall_without_its_take_time_is_a_problem_not_an_error() -> None:
    untimed = [*SILENT[:2], stall(61.0, None, DUE), *SILENT[3:]]
    assert verdict.stalled(untimed, "a", [0.5, 91.5], WAIT) == [
        "no sample showed a waiting with PROGRESS_STALLED at its wait's end"
    ]


def test_a_second_take_that_clears_the_stall_before_any_report_fails() -> None:
    cleared = [*SILENT[:3], stall(92.0, SECOND, None), SILENT[4]]
    assert verdict.stalled(cleared, "a", [0.5, 91.5], WAIT) == [
        "no sample showed a's second take beside PROGRESS_STALLED"
    ]


def test_an_offer_given_again_long_after_its_retry_interval_fails() -> None:
    assert verdict.stalled(SILENT, "a", [0.5, 140.0], WAIT) == [
        "offered again after 139.5 s, expected at most 100 s"
    ]


@pytest.mark.parametrize(
    "field",
    [
        {"domain": "llm-wiki"},
        {"reason": "PROJECTION_FAILED"},
        {"metadata": {"cause": "source"}},
        {"metadata": None},
        {"retryable": True},
        {"message": "Processing failed for a platform reason; the platform owner is alerted."},
    ],
)
def test_each_part_of_the_stall_error_is_needed(field: dict) -> None:
    def off(sample: tuple) -> tuple:
        t, found, shown = sample
        rows = [
            r | {"error": r["error"] | field} if r["error"] else r for r in found["projections"]
        ]
        return t, found | {"projections": rows}, shown

    assert verdict.stalled([off(s) for s in SILENT], "a", [0.5, 91.5], WAIT) == [
        "no sample showed a waiting with PROGRESS_STALLED at its wait's end",
        "no sample showed a's second take beside PROGRESS_STALLED",
    ]


def test_a_silent_owner_shown_failed_fails() -> None:
    failed = [*SILENT[:3], stall(70.0, FIRST, DUE, "failed"), *SILENT[3:]]
    assert verdict.stalled(failed, "a", [0.5, 91.5], WAIT) == ["row a showed failed"]


def test_a_request_error_while_waiting_for_projections_fails() -> None:
    t, found, shown = SILENT[2]
    wrong = [*SILENT[:2], (t, found | {"error": {"reason": "PROGRESS_STALLED"}}, shown)]
    assert verdict.stalled([*wrong, *SILENT[3:]], "a", [0.5, 91.5], WAIT) == [
        "the request carried PROGRESS_STALLED while waiting for projections"
    ]


def test_a_silent_owner_that_never_writes_fails() -> None:
    assert verdict.stalled(SILENT[:4], "a", [0.5, 91.5], WAIT) == [
        "ended processing, row a waiting with PROGRESS_STALLED"
    ]


BODY = b'{"revision": {"canonical_revision_id": "crv"}}'
SHA = __import__("hashlib").sha256(BODY).hexdigest()
CURRENT = {
    "content-length": str(len(BODY)),
    "x-content-sha256": SHA,
    "x-canonical-revision-id": "crv",
    "x-document-uid": "doc_1",
}


def test_a_content_read_whose_headers_match_passes() -> None:
    assert verdict.content_read(200, CURRENT, BODY, showing("ready", ALL), "doc_1") == []
    artifact = CURRENT | {"x-content-type-options": "nosniff"}
    assert verdict.content_read(200, artifact, BODY, showing("ready", ALL), "doc_1", SHA) == []


def test_a_content_read_with_a_wrong_digest_or_revision_fails() -> None:
    wrong = CURRENT | {"x-content-sha256": "0" * 64, "x-canonical-revision-id": "crv_old"}
    assert verdict.content_read(200, wrong, BODY, showing("ready", ALL), "doc_1") == [
        "X-Content-SHA256 is not the body's",
        "X-Canonical-Revision-Id is crv_old, not crv",
    ]


def test_an_artifact_read_without_nosniff_or_off_its_manifest_fails() -> None:
    assert verdict.content_read(200, CURRENT, BODY, showing("ready", ALL), "doc_1", "f" * 64) == [
        "the artifact is not the one the manifest lists",
        "X-Content-Type-Options is None, not nosniff",
    ]


def test_a_content_read_refused_or_of_another_document_fails() -> None:
    assert verdict.content_read(404, CURRENT, BODY, showing("ready", ALL), "doc_1") == [
        "answered 404"
    ]
    other = CURRENT | {"x-document-uid": "doc_2"}
    assert verdict.content_read(200, other, BODY, showing("ready", ALL), "doc_1") == [
        "X-Document-Uid is doc_2, not doc_1"
    ]


def test_a_content_read_cut_short_fails() -> None:
    assert verdict.content_read(200, CURRENT, BODY[:-1], showing("ready", ALL), "doc_1") == [
        f"Content-Length is {len(BODY)}, the body {len(BODY) - 1}",
        "X-Content-SHA256 is not the body's",
    ]


NOT_READY = {"error": {"details": [{"reason": "CANONICAL_NOT_READY"}]}}


def test_a_read_before_any_content_is_canonical_not_ready() -> None:
    before = showing("not_ready", NONE)
    assert verdict.not_ready(404, NOT_READY, before, before) == []


def test_a_read_before_content_that_answers_otherwise_fails() -> None:
    before = showing("not_ready", NONE)
    other = {"error": {"details": [{"reason": "DOCUMENT_NOT_FOUND"}]}}
    assert verdict.not_ready(404, other, before, before) == [
        "answered 404 DOCUMENT_NOT_FOUND, not 404 CANONICAL_NOT_READY"
    ]


def test_a_read_before_content_refused_otherwise_than_404_fails() -> None:
    before = showing("not_ready", NONE)
    assert verdict.not_ready(400, NOT_READY, before, before) == [
        "answered 400 CANONICAL_NOT_READY, not 404 CANONICAL_NOT_READY"
    ]


def test_a_read_before_content_answered_without_an_error_block_fails() -> None:
    before = showing("not_ready", NONE)
    assert verdict.not_ready(404, {}, before, before) == [
        "answered 404 None, not 404 CANONICAL_NOT_READY"
    ]
    assert verdict.not_ready(404, {"error": {"details": None}}, before, before) == [
        "answered 404 None, not 404 CANONICAL_NOT_READY"
    ]


def test_a_read_after_content_came_is_not_established() -> None:
    before, after = showing("not_ready", NONE), showing("canonical_ready", NONE)
    assert verdict.not_ready(404, NOT_READY, before, after) == [
        "not established: canonical was ready around the read"
    ]


# #625: an owner's worker killed and taken over (docs/validation/510/DESIGN.md §10). Since
# #630 these are scenarios 23 to 26: the owner with no heartbeat, its retry a second later.

LOCAL = {"wait_s": 60, "write_window_s": 75, "max_failed_reports": 8}


@pytest.mark.parametrize(("key", "step"), [("23", 95), ("24", 95), ("25", 110), ("26", 125)])
def test_the_activity_timeout_follows_the_registered_values(key: str, step: int) -> None:
    assert verdict.restart_step(key, LOCAL) == (step, True, [])


def test_scenario_23_expects_no_stall_where_temporal_retries_first() -> None:
    recommended = LOCAL | {"wait_s": 1800, "write_window_s": 60}
    assert verdict.restart_step("23", recommended) == (80, False, [])
    assert verdict.restart_step("24", recommended) == (80, True, [])  # a window always ends first


def test_scenario_23_moves_its_timeout_off_a_wait_it_would_race() -> None:
    close = LOCAL | {"wait_s": 100}  # 75 + 20 + 1 is within 10 s of the wait
    assert verdict.restart_step("23", close) == (120, True, [])
    assert verdict.restart_step("23", LOCAL | {"wait_s": 106}) == (95, False, [])
    assert verdict.restart_step("23", LOCAL | {"wait_s": 86}) == (95, True, [])
    assert verdict.restart_step("24", close) == (95, True, [])  # 20's window ends first anyway


@pytest.mark.parametrize("key", ["23", "24", "25", "26"])
def test_one_allowed_delivery_is_not_established(key: str) -> None:
    _, _, problems = verdict.restart_step(key, LOCAL | {"max_failed_reports": 1})
    assert problems == [
        "not established: max_failed_reports is 1: the first silent delivery would stop the record"
    ]
    assert verdict.restart_step(key, {"wait_s": 60, "write_window_s": 75})[2] != []  # not given


def test_registered_values_that_cannot_order_the_batch_scenarios_are_not_established() -> None:
    short = LOCAL | {"wait_s": 44, "write_window_s": 60}
    for key in ("25", "26"):
        assert verdict.restart_step(key, short)[2] == [
            "not established: wait_s is 44 s, below the 45 s that put the retry between the second"
            " take and its due time"
        ]
    assert verdict.restart_step("23", short)[2] == []
    wide = LOCAL | {"write_window_s": 90}
    assert verdict.restart_step("25", wide)[2] == [
        "not established: write_window_s is 90 s, not below wait_s + 30 = 90 s: the activity"
        " timeout would not cover the write window"
    ]
    assert verdict.restart_step("26", wide)[2] == []


def outlasts(step: int) -> list[str]:
    return [
        f"not established: the activity timeout would be {step} s, above 300 s: taking every half"
        " second, the workflow's history could reach the example's `events` first, and from then it"
        " takes removals only and continues as new, so the second take or the same run id could"
        " not be shown"
    ]


def test_scenario_25_with_a_wait_of_1800_s_is_not_established() -> None:
    long = LOCAL | {"wait_s": 1800}
    assert verdict.restart_step("25", long) == (1850, True, outlasts(1850))
    assert verdict.restart_step("26", long)[2] == []  # its timeout follows the write window
    assert verdict.restart_step("23", long)[2] == []  # the per-document history stays short


def test_a_batch_scenario_runs_up_to_a_timeout_of_300_s() -> None:
    assert verdict.restart_step("25", LOCAL | {"wait_s": 250}) == (300, True, [])
    assert verdict.restart_step("25", LOCAL | {"wait_s": 251}) == (301, True, outlasts(301))
    assert verdict.restart_step("26", LOCAL | {"wait_s": 600, "write_window_s": 250})[2] == []
    assert verdict.restart_step("26", LOCAL | {"wait_s": 600, "write_window_s": 251})[2] == (
        outlasts(301)
    )


def test_scenario_26_at_the_longest_write_window_a_projection_registers_is_not_established() -> (
    None
):
    longest = LOCAL | {"wait_s": 600, "write_window_s": 300}
    assert verdict.restart_step("26", longest) == (350, True, outlasts(350))


def test_the_per_document_scenarios_run_at_the_longest_write_window() -> None:
    longest = LOCAL | {"wait_s": 330, "write_window_s": 300}  # 19 moves off the wait: 330 + 20
    assert verdict.restart_step("23", longest) == (350, True, [])
    assert verdict.restart_step("24", longest) == (320, True, [])


def test_a_projection_that_owes_work_before_the_scenario_is_not_established() -> None:
    assert verdict.idle({"removal": 0, "update": 0, "redo": 0, "bulk": 0}) == []
    assert verdict.idle({"removal": 0, "update": 2, "redo": 0, "bulk": 0}) == [
        "not established: the projection owes {'update': 2} before the scenario"
    ]


METRICS = """\
# HELP kp_handoff_offers_total handoff offers made
# TYPE kp_handoff_offers_total counter
kp_handoff_offers_total{kind="update",projection="a"} 7.0
kp_handoff_offers_total{kind="removal",projection="a"} 2.0
kp_handoff_offers_total{kind="update",projection="b"} 40.0
# HELP kp_handoff_offers_created handoff offers made
# TYPE kp_handoff_offers_created gauge
kp_handoff_offers_created{kind="update",projection="a"} 1.7e+09
# HELP kp_handoff_answers_total handoff confirmations
# TYPE kp_handoff_answers_total counter
kp_handoff_answers_total{answer="write",projection="a"} 5.0
kp_handoff_answers_total{answer="done",projection="a"} 3.0
# HELP kp_handoff_offers_expired_total handoff offers silent past their due time
# TYPE kp_handoff_offers_expired_total counter
# HELP kp_handoff_stops_total records stopped
# TYPE kp_handoff_stops_total counter
kp_handoff_stops_total{projection="a"} 0.0
kp_handoff_stops_total{projection="b"} 6.0
"""


def test_the_handoff_counters_of_one_projection_are_read_from_the_metrics_text() -> None:
    assert verdict.counters(METRICS, "a") == {
        "offers": 9.0,
        "write_answers": 5.0,
        "expired": 0.0,  # the family is there with no series yet, as the api shows it at start
        "stops": 0.0,
    }
    assert verdict.counters(METRICS, "b") == {
        "offers": 40.0,
        "write_answers": 0.0,
        "expired": 0.0,
        "stops": 6.0,
    }


@pytest.mark.parametrize(
    "metric",
    [
        "kp_handoff_offers_total",
        "kp_handoff_answers_total",
        "kp_handoff_offers_expired_total",
        "kp_handoff_stops_total",
    ],
)
def test_a_counter_whose_family_the_metrics_text_lacks_is_not_read_as_zero(metric: str) -> None:
    without = "\n".join(x for x in METRICS.splitlines() if f"{metric}" not in x) + "\n"
    with pytest.raises(ValueError, match=f"the metrics text has no {metric}"):
        verdict.counters(without, "a")


def at(t: float) -> str:
    """The platform's time at second `t` of the driver's clock."""
    return (datetime(2026, 12, 15, tzinfo=UTC) + timedelta(seconds=t)).isoformat()


WALL = 1000.0  # the child's wall clock at the driver's second 0
W = "b"  # the restarted owner's projection: SOME has it not ready, ALL ready
STALLED = {
    "domain": "admission.knowledge-platform",
    "reason": "PROGRESS_STALLED",
    "metadata": {"cause": "platform"},
    "retryable": False,
    "message": "Not finished within the time limit; the platform owner is alerted.",
}


def act(number: str, kind: str, attempt: int, started: float) -> dict:
    return {"id": number, "type": kind, "attempt": attempt, "started": WALL + started}


def said(process: str, seen: float, what: str, op: str, uids=(), by=None, **more) -> dict:
    line = {"process": process, "seen": seen, "t": WALL + seen, "at": what, "op": op}
    return line | {"uids": list(uids), "activity": by} | more


def call(process: str, seen: float, op: str, uids, by: dict, answer=None, **more) -> list[dict]:
    """A call's line and, 0.05 s later, its answer's; a take names its Documents only then."""
    sent = [] if op == "take" else uids
    return [
        said(process, seen, "call", op, sent, by, **more),
        said(process, seen + 0.05, "answer", op, uids, by, **more, **(answer or {})),
    ]


def progress(done: int, total: int) -> dict:
    return {"stage": "generate", "progress": {"done": done, "total": total, "unit": "documents"}}


def look(
    t: float,
    state: str = "waiting",
    taken: float | None = None,
    stalled: float | None = None,
    details: dict | None = None,
) -> tuple[float, dict, dict]:
    """The Source's view at `t`: the restarted owner's row, the other two served."""
    error = None if stalled is None else STALLED | {"occurred_at": at(stalled)}
    taken_at = None if taken is None else at(taken)
    mine = row(W, state, taken_at=taken_at, error=error, details=details)
    rows = {"retrieval": row("retrieval", "served"), "a": row("a", "served"), W: mine}
    ended = state == "served"
    step = ("succeeded", None) if ended else ("processing", "projections")
    found = served(*step, rows) | {"terminal_at": at(t) if ended else None}
    shown = showing("ready" if ended else "partially_ready", ALL if ended else SOME)
    return t, found, shown | {"latest": {"state": step[0], "phase": step[1]}}


def good(key: str) -> tuple[dict, dict]:
    """A run of restart scenario `key` that passes, with the launcher's registration: the take
    at 1.05 s, the killed activity started at 1.1 s, and what follows from the design's
    timeline (DESIGN.md §10.4). Returns the record and each Document's samples."""
    spec = verdict.RESTARTS[key]
    n, stop = spec["documents"], spec["stop"]
    takes = 2 if n > 1 else 1
    uids = [f"u{i}" for i in range(1, n + 1)]
    step, _, _ = verdict.restart_step(key, LOCAL)
    job = "write" if n == 1 else "generate"
    first, second = act("2", job, 1, 1.1), act("2", job, 2, 1.1 + step + 1)
    lines = [said("old", 0.5, "up", ""), *call("old", 1.0, "take", uids, act("1", "take", 1, 1.0))]
    t, base = 1.1, 1.05
    for k in range({"25": 3, "26": 4}.get(key, 0)):
        lines += call("old", t, "working", uids, first, **progress(k, n))
        t, base = t + 0.1, t + 0.05
    if stop == "written":
        lines += call("old", t, "confirm", uids, first, {"answers": ["write"] * n})
        t, base = t + 0.1, t + 0.05
    lines.append(said("old", t, "gate", stop, uids, first))
    lines += call("old", t + 0.3, "take", [], act("3", "take", 1, t + 0.3))  # beside the stop
    killed = t + 0.55
    due = base + LOCAL[spec["limit"]]  # the platform ends the offer
    again, retried = due + 30.3, 1.1 + step + 1  # the second take; attempt 2 starts
    lines.append(said("new", killed + 1.5, "up", ""))
    if n > 1:
        lines += call("new", again - 0.05, "take", uids, act("7", "take", 1, again - 0.05))
        for k in range(n):
            lines += call("new", retried + 0.1 * k, "working", uids, second, **progress(k, n))
    asked = retried + (0.5 if n > 1 else 0)  # attempt 2's first call is at `retried`
    lines += call("new", asked, "confirm", uids, second, {"answers": ["write"] * n})
    lines += call("new", asked + 0.1, "done", uids, second, {"refused": []})
    if n > 1:
        other = act("8", "generate", 1, asked + 0.3)
        for k in range(n):
            lines += call("new", asked + 0.3 + 0.1 * k, "working", uids, other, **progress(k, n))
        lines += call("new", asked + 0.8, "confirm", uids, other, {"answers": ["done"] * n})

    shown = progress(2, n) if key == "25" else progress(3, n) if key == "26" else None
    around = look(killed, taken=1.05, details=shown)
    seen = [
        early(0.2, "queued", None),
        early(0.5, "processing", "canonical"),
        look(0.9),
        look(3.0, taken=1.05, details=shown),
        look(due - 2, taken=1.05, details=shown),
        look(due + 0.5, taken=1.05, stalled=due, details=shown),
    ]
    if n > 1:
        seen += [
            look(again - 1, taken=1.05, stalled=due, details=shown),
            look(again + 0.5, taken=again, stalled=due),
        ]
    seen += [
        look(asked - 0.2, taken=again if n > 1 else 1.05, stalled=due),
        look(asked + 0.5, "served"),
    ]
    counted = {"offers": 10.0, "write_answers": 5.0, "expired": 2.0, "stops": 0.0}
    let = n if stop == "written" else 0
    texts = [f"{u} mentions zq{u} once" for u in uids]
    run = {
        "uids": uids,
        "writer": W,
        "registered": dict(LOCAL),
        "step_s": step,
        "beat_s": step,
        "retry_after_s": 1.0,
        "takes": takes,
        "stall_expected": True,
        "lines": lines,
        "killed": killed,
        "exit_code": -9,
        "before": [around[1:]] * n,
        "after": [around[1:]] * n,
        "pending": [{"id": "2", "type": job, "state": "STARTED", "attempt": 1}],
        "owed": dict.fromkeys(("removal", "update", "redo", "bulk"), 0),
        "stopped": [0, 0],
        "counters": [
            counted,
            counted | {"offers": 10.0 + n, "write_answers": 5.0 + let},
            counted | {"offers": 10.0 + n * takes, "expired": 2.0 + n},
        ],
        "store": {
            "entries": [
                {"uid": u, "canonical_revision_id": "crv", "text": text}
                for u, text in zip(uids, texts, strict=True)
            ],
            "pages": [
                {"resource_id": "e2e/r", "name": "overview", "text": "\n".join(texts)},
                {"resource_id": "e2e/r", "name": "full", "text": "\n\n".join(texts)},
            ]
            if n > 1
            else [],
            "writes": [{"by": "new", "op": "publish" if n > 1 else "put", "uids": uids}],
        },
        "canonical": dict.fromkeys(uids, "crv"),
        "words": {u: f"zq{u}" for u in uids},
        "workflow": {"started": "run-1", "ended": "run-1", "status": "COMPLETED"},
    }
    return run, {u: list(seen) for u in uids}


KEYS = ["23", "24", "25", "26"]
EACH, BATCH = ["23", "24"], ["25", "26"]


def judged(key: str, run: dict, samples: dict) -> list[str]:
    problems, _, _ = verdict.restarted(key, run, samples)
    return problems


def lines_of(run: dict, process: str, what: str, op: str) -> list[dict]:
    return [x for x in run["lines"] if (x["process"], x["at"], x["op"]) == (process, what, op)]


def resample(samples: dict, change) -> dict:
    """Every Document's samples with each (t, row, request, status) passed through `change`,
    which returns the new row or None to keep it."""
    out = {}
    for uid, seen in samples.items():
        out[uid] = []
        for t, found, shown in seen:
            mine = verdict.row(found, W)
            new = change(t, mine, found, shown) if mine else None
            if new is not None:
                rows = [new if r["projection"] == W else r for r in found["projections"]]
                found = found | {"projections": rows}
            out[uid].append((t, found, shown))
    return out


@pytest.mark.parametrize("key", KEYS)
def test_a_restart_that_went_as_designed_passes(key: str) -> None:
    run, samples = good(key)
    problems, times, notes = verdict.restarted(key, run, samples)
    assert (problems, notes) == ([], [])
    step = run["step_s"]
    assert times["retry_after_start_s"] == step + 1
    asked = 1.1 + step + 1 + (0.5 if key in BATCH else 0)
    assert times["stop_to_done_s"] == round(asked + 0.15 - run["killed"], 2)
    assert times["stop_to_served_s"] == round(asked + 0.5 - run["killed"], 2)
    assert times["takeover_s"] == 1.5
    assert times["wait_s"] == 60 and times["write_window_s"] == 75 and times["step_s"] == step
    if key in BATCH:
        assert times["first"] == "the second take"
        assert times["offered_again_s"] == 90.3 if key == "25" else 105.3


# the kill is shown to fall where the scenario wants it, or the scenario is not established


@pytest.mark.parametrize("key", KEYS)
def test_a_restart_without_its_gate_line_is_not_established(key: str) -> None:
    run, samples = good(key)
    run["lines"] = [x for x in run["lines"] if x["at"] != "gate"]
    assert "not established: the old process never printed its gate line" in judged(
        key, run, samples
    )


@pytest.mark.parametrize("code", [0, -15, None])
def test_an_old_process_that_was_not_killed_is_not_established(code: int | None) -> None:
    run, samples = good("23")
    run["exit_code"] = code
    assert judged("23", run, samples) == [
        f"not established: the old process exited {code}, not by SIGKILL (-9)"
    ]


@pytest.mark.parametrize(("key", "op"), [("23", "confirm"), ("24", "done"), ("25", "take")])
def test_an_old_process_that_went_on_after_its_gate_is_not_established(key: str, op: str) -> None:
    run, samples = good(key)
    gate = next(i for i, x in enumerate(run["lines"]) if x["at"] == "gate")
    run["lines"][gate + 1 : gate + 1] = call("old", run["killed"] - 0.1, op, run["uids"], {})
    assert f"not established: the old process went on after its stop: ['{op}', '{op}']"[:60] in [
        p[:60] for p in judged(key, run, samples)
    ]


@pytest.mark.parametrize("key", ["23", "25"])
def test_a_confirm_before_the_kill_is_not_the_moment_before_confirm(key: str) -> None:
    run, samples = good(key)
    gate = next(i for i, x in enumerate(run["lines"]) if x["at"] == "gate")
    by = run["lines"][gate]["activity"]
    run["lines"][gate:gate] = call("old", 1.07, "confirm", run["uids"], by, {"answers": ["write"]})
    found = judged(key, run, samples)
    assert found[0].startswith("not established: before its stop the old process did [('take', ")
    assert "('confirm', " in found[0]


@pytest.mark.parametrize("key", ["24", "26"])
@pytest.mark.parametrize("answer", ["discard", "done"])
def test_a_confirm_not_answered_write_opened_no_window(key: str, answer: str) -> None:
    run, samples = good(key)
    [confirmed] = lines_of(run, "old", "answer", "confirm")
    confirmed["answers"] = [answer] * len(run["uids"])
    assert judged(key, run, samples)[0] == (
        f"not established: the confirm before the stop was answered {confirmed['answers']},"
        f" not {len(run['uids'])} write"
    )


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize(
    ("change", "shown"),
    [
        (look(2.0, "served"), "the request was succeeded, the row served"),
        (look(2.0, taken=1.05, stalled=1.5), "the row waiting with PROGRESS_STALLED"),
        (look(2.0), "the row waiting, not taken"),
    ],
)
def test_a_row_not_waiting_with_its_take_around_the_kill_is_not_established(
    when: str, change: tuple, shown: str
) -> None:
    run, samples = good("23")
    run[when] = [change[1:]]
    [problem] = judged("23", run, samples)
    assert problem.startswith(f"not established: {when} the kill") and shown in problem


@pytest.mark.parametrize("when", ["before", "after"])
def test_scenario_25_needs_the_progress_it_stopped_at_around_the_kill(when: str) -> None:
    run, samples = good("25")
    run[when] = [look(2.0, taken=1.05, details=progress(1, 4))[1:]] * 4
    assert judged("25", run, samples) == [
        f"not established: {when} the kill the row's details were {progress(1, 4)}, not generate"
        " 2/4 documents"
    ]


@pytest.mark.parametrize(("key", "limit"), [("23", 60), ("24", 75), ("25", 60), ("26", 75)])
def test_a_kill_too_close_to_the_offers_end_is_the_silence_not_the_restart(
    key: str, limit: int
) -> None:
    run, samples = good(key)
    run["killed"] += limit - 10  # from 0.5 s after the call that set the limit
    found = judged(key, run, samples)
    assert found[0].startswith("not established: the kill came ")
    assert found[0].endswith(f"of {limit} s, not within it less 10 s")
    run["killed"] -= 1
    assert not [p for p in judged(key, run, samples) if p.startswith("not established")]


@pytest.mark.parametrize(
    "pending",
    [
        [{"id": "2", "type": "write", "state": "STARTED", "attempt": 2}],
        [{"id": "2", "type": "write", "state": "SCHEDULED", "attempt": 1}],
        [],
    ],
)
def test_an_activity_temporal_does_not_show_started_once_is_not_established(pending) -> None:
    run, samples = good("23")
    run["pending"] = pending
    shown = [(p["state"], p["attempt"], None) for p in pending]
    assert judged("23", run, samples) == [
        f"not established: Temporal showed the stopped activity as {shown}, not"
        " ('STARTED', 1, None)"
    ]


def test_a_take_running_at_the_kill_holds_the_batch_owners_main_loop() -> None:
    run, samples = good("25")
    run["pending"].append({"id": "5", "type": "take", "state": "STARTED", "attempt": 1})
    assert judged("25", run, samples) == [
        "not established: a take was running when the process was killed: the main loop waits"
        " out its timeout"
    ]
    run, samples = good("23")  # the per-document owner's removals-only take may be cut: 2 s
    run["pending"].append({"id": "5", "type": "take_removals", "state": "STARTED", "attempt": 1})
    assert judged("23", run, samples) == []


@pytest.mark.parametrize("key", ["24", "26"])
def test_the_platform_counted_the_write_answers_before_the_kill(key: str) -> None:
    run, samples = good(key)
    run["counters"][1] = run["counters"][1] | {"write_answers": 5.0}
    assert judged(key, run, samples) == [
        f"not established: the platform counted 0 write answers before the kill, not"
        f" {len(run['uids'])}"
    ]


def retried_at(run: dict, t: float) -> None:
    """Moves attempt 2's confirm and done to `t`, as a wrong activity timeout would."""
    for x in run["lines"]:
        if x["process"] == "new" and (x["activity"] or {}).get("attempt") == 2:
            x["seen"] = t if x["op"] != "done" else t + 0.1


def test_a_retry_that_confirms_inside_the_old_write_window_is_not_scenario_24() -> None:
    run, samples = good("24")
    retried_at(run, 1.15 + 75 - 1)
    assert (
        "not established: the retry's confirm came 74.0 s after the first, inside the write"
        " window of 75 s" in judged("24", run, samples)
    )


@pytest.mark.parametrize("key", BATCH)
@pytest.mark.parametrize("off", [-1, 61])
def test_a_retry_not_between_the_second_take_and_its_due_time_is_another_order(
    key: str, off: float
) -> None:
    run, samples = good(key)
    [again] = lines_of(run, "new", "answer", "take")
    retried_at(run, again["seen"] + off)
    assert (
        f"not established: the retry's confirm came {off:.1f} s after the second take, not"
        " after it and within its wait of 60 s" in judged(key, run, samples)
    )


# what the Source was shown


def test_a_request_or_a_row_shown_failed_fails() -> None:
    run, samples = good("23")
    t, found, shown = look(80.0, "failed", taken=1.05)
    failed = (t, found | {"state": "failed", "phase": None}, shown)
    wrong = {"u1": [*samples["u1"][:-2], failed, *samples["u1"][-2:]]}
    assert "request state not in §5.5: failed/None" in judged("23", run, wrong)
    row_failed = {"u1": [*samples["u1"][:-2], look(80.0, "failed"), *samples["u1"][-2:]]}
    assert judged("23", run, row_failed) == ["row b showed failed"]
    skipped = {"u1": [*samples["u1"][:-1], look(98.0, "skipped")]}
    assert "row b showed skipped" in judged("23", run, skipped)


@pytest.mark.parametrize(
    "field",
    [
        {"domain": "llm-wiki"},
        {"reason": "WRITE_WINDOW_PASSED"},
        {"metadata": {"cause": "source"}},
        {"retryable": True},
        {"message": "Processing failed for a platform reason; the platform owner is alerted."},
    ],
)
def test_each_fixed_value_of_the_restarts_stall_is_needed(field: dict) -> None:
    run, samples = good("23")
    off = resample(
        samples,
        lambda t, mine, *_: mine | {"error": mine["error"] | field} if mine["error"] else None,
    )
    reason = field.get("reason", "PROGRESS_STALLED")
    assert judged("23", run, off)[0] == (
        f"row b showed waiting with {reason}, which is not spec §7.2's stall"
    )


@pytest.mark.parametrize(("key", "base"), [("23", 1.05), ("24", 1.15), ("25", 1.35), ("26", 1.55)])
def test_a_stall_shown_before_the_limit_passed_fails(key: str, base: float) -> None:
    run, samples = good(key)
    limit = LOCAL[verdict.RESTARTS[key]["limit"]]
    due = base + limit
    early_stall = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"error": STALLED | {"occurred_at": at(due)}} if t == due - 2 else None
        ),
    )
    assert judged(key, run, early_stall)[0] == (
        f"PROGRESS_STALLED shown {limit - 2:.2f} s after the call that set the"
        f" {verdict.RESTARTS[key]['limit']}, before its {limit} s"
    )


@pytest.mark.parametrize("key", KEYS)
def test_a_restart_never_shown_stalled_fails(key: str) -> None:
    run, samples = good(key)
    quiet = resample(samples, lambda t, mine, *_: mine | {"error": None})
    found = judged(key, run, quiet)
    assert "no sample showed row b waiting with PROGRESS_STALLED" in found
    assert "stall_shown_s is None" in " ".join(found)


def test_a_stall_where_temporal_retries_first_fails() -> None:
    run, samples = good("23")
    run["stall_expected"] = False
    run["counters"][2] = run["counters"][2] | {"expired": 2.0}  # none counted
    assert judged("23", run, samples) == [
        "row b showed PROGRESS_STALLED, though the retry was due before the wait ended"
    ]
    quiet = resample(samples, lambda t, mine, *_: mine | {"error": None})
    problems, times, _ = verdict.restarted("23", run, quiet)
    assert problems == [] and times["stall_shown_s"] is None


@pytest.mark.parametrize(
    ("key", "gap", "expected"),
    [
        ("23", 75.0, "59.0 to 61.0"),  # dated by the write window: the other registered value
        ("24", 60.0, "75.0 to 77.1"),  # dated by the wait
        ("25", 75.3, "58.3 to 62.3"),
        ("26", 60.5, "75.0 to 77.5"),
    ],
)
def test_a_stall_dated_by_the_other_registered_value_fails(
    key: str, gap: float, expected: str
) -> None:
    run, samples = good(key)
    moved = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"error": mine["error"] | {"occurred_at": at(1.05 + gap)}}
            if mine["error"]
            else None
        ),
    )
    found = judged(key, run, moved)
    assert f"the stall is dated [{gap}] s after the take, expected {expected} s" in found


@pytest.mark.parametrize("key", EACH)
def test_a_take_time_that_changes_without_a_second_take_fails(key: str) -> None:
    run, samples = good(key)
    moved = resample(
        samples, lambda t, mine, *_: mine | {"taken_at": at(70.0)} if mine["error"] else None
    )
    assert "row b showed 2 take times while waiting, expected 1" in judged(key, run, moved)


@pytest.mark.parametrize("key", BATCH)
def test_a_second_take_the_row_never_shows_fails(key: str) -> None:
    run, samples = good(key)
    same = resample(
        samples, lambda t, mine, *_: mine | {"taken_at": at(1.05)} if mine["taken_at"] else None
    )
    assert "row b showed 1 take times while waiting, expected 2" in judged(key, run, same)


@pytest.mark.parametrize("key", BATCH)
def test_details_kept_after_the_second_take_fail(key: str) -> None:
    run, samples = good(key)
    first = at(1.05)
    kept = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"details": progress(2, 4)} if mine["taken_at"] not in (None, first) else None
        ),
    )
    assert judged(key, run, kept) == [
        f"row b showed details {progress(2, 4)} after the second take: a take starts with none"
    ]


def test_a_second_take_dated_before_the_stall_is_not_the_reoffer() -> None:
    run, samples = good("25")
    first = at(1.05)
    before = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"taken_at": at(50.0)} if mine["taken_at"] not in (None, first) else None
        ),
    )
    assert "row b's second take time is not after the stall's deadline" in judged("25", run, before)


def test_scenario_25_shows_its_progress_until_the_wait_ends() -> None:
    run, samples = good("25")
    lost = resample(samples, lambda t, mine, *_: mine | {"details": None} if t == 3.0 else None)
    assert judged("25", run, lost) == [
        "within the wait after the last still-working, row b did not show generate 2/4"
        " documents throughout"
    ]


@pytest.mark.parametrize("key", KEYS)
def test_a_row_that_goes_back_fails(key: str) -> None:
    run, samples = good(key)
    back = {u: [*seen, look(seen[-1][0] + 1, taken=1.05)] for u, seen in samples.items()}
    found = judged(key, run, back)
    assert "row b went back from served to waiting" in found
    assert "request went back: succeeded -> processing/projections" in found
    cleared = resample(  # the stall gone before any report took it away
        samples, lambda t, mine, *_: mine | {"error": None} if t > run["step_s"] else None
    )
    assert "row b went back from waiting with PROGRESS_STALLED to waiting" in judged(
        key, run, cleared
    )


def test_a_restart_whose_readiness_goes_back_or_does_not_end_ready_fails() -> None:
    run, samples = good("23")
    seen = samples["u1"]
    t, found, shown = seen[3]
    back = {"u1": [*seen[:4], (t + 1, found, showing("canonical_ready", NONE) | shown["latest"])]}
    back["u1"][-1] = (t + 1, found, showing("canonical_ready", NONE) | {"latest": shown["latest"]})
    assert "readiness went back: partially_ready -> canonical_ready" in judged(
        "23", run, {"u1": back["u1"] + seen[4:]}
    )
    assert "ended processing/projections, partially_ready" in judged("23", run, {"u1": seen[:-1]})
    t, found, shown = seen[4]
    errored = (t, found | {"error": {"reason": "PROGRESS_STALLED"}}, shown)
    assert "the request carried an error while waiting for projections" in judged(
        "23", run, {"u1": [*seen[:4], errored, *seen[5:]]}
    )
    off = (t, found, shown | {"readiness": "ready"})
    assert "readiness ready, but serving gives partially_ready" in judged(
        "23", run, {"u1": [*seen[:4], off, *seen[5:]]}
    )


# the owner's side


@pytest.mark.parametrize("key", KEYS)
def test_a_store_that_does_not_hold_the_current_revision_fails(key: str) -> None:
    run, samples = good(key)
    run["store"]["entries"][0]["canonical_revision_id"] = "crv_old"
    assert judged(key, run, samples) == [
        "the store does not hold the current Canonical Revision of ['u1']"
    ]


@pytest.mark.parametrize("key", KEYS)
def test_a_document_written_twice_or_by_the_old_process_fails(key: str) -> None:
    run, samples = good(key)
    run["store"]["writes"].append(dict(run["store"]["writes"][0]))
    assert judged(key, run, samples)[0].startswith("the store was written ")
    run, samples = good(key)
    run["store"]["writes"][0]["by"] = "old"
    assert judged(key, run, samples) == ["the old process wrote the store"]


@pytest.mark.parametrize("key", KEYS)
def test_a_store_never_written_fails(key: str) -> None:
    run, samples = good(key)
    run["store"] = None
    assert "the store file was never written" in judged(key, run, samples)


def test_a_batch_store_with_a_document_missing_or_extra_fails() -> None:
    run, samples = good("25")
    run["store"]["entries"].pop()
    assert "the store holds ['u1', 'u2', 'u3'], not the scenario's 4 Documents" in judged(
        "25", run, samples
    )
    run, samples = good("25")
    run["store"]["entries"].append({"uid": "u9", "canonical_revision_id": "crv"})
    assert judged("25", run, samples) == [
        "the store holds ['u1', 'u2', 'u3', 'u4', 'u9'], not the scenario's 4 Documents"
    ]


def test_a_batch_published_in_two_writes_is_not_one_batch() -> None:
    run, samples = good("26")
    run["store"]["writes"] = [
        {"by": "new", "op": "publish", "uids": ["u1", "u2"]},
        {"by": "new", "op": "publish", "uids": ["u3", "u4"]},
    ]
    assert judged("26", run, samples) == ["the batch was published in 2 writes, not one"]


def test_pages_without_a_document_or_with_one_twice_fail() -> None:
    run, samples = good("25")
    full = run["store"]["pages"][1]
    whole = full["text"]
    full["text"] = whole.replace("u4 mentions zqu4 once", "")
    assert judged("25", run, samples) == [
        "the full page mentions u4's word 0 times, its own entry 1 times"
    ]
    full["text"] = whole + "\n\nu4 mentions zqu4 once"
    assert judged("25", run, samples) == [
        "the full page mentions u4's word 2 times, its own entry 1 times"
    ]
    full["text"] = whole
    run["store"]["pages"][0]["text"] = "one\ntwo\nthree"
    assert judged("25", run, samples) == ["the overview page has 3 lines, not one per Document"]
    run, samples = good("25")  # a word in neither: the Document's text is not known to be there
    run["store"]["pages"][1]["text"] = whole.replace("zqu4", "zzzz")
    run["store"]["entries"][3]["text"] = "u4 mentions nothing"
    assert judged("25", run, samples) == [
        "the full page mentions u4's word 0 times, its own entry 0 times"
    ]


@pytest.mark.parametrize("key", KEYS)
def test_a_failed_report_or_a_refused_done_after_the_kill_fails(key: str) -> None:
    run, samples = good(key)
    by = lines_of(run, "new", "call", "done")[0]["activity"]
    run["lines"] += call("new", 200.0, "failed", run["uids"], by, reason="WRITE_WINDOW_PASSED")
    assert judged(key, run, samples) == ["the owner reported failed: WRITE_WINDOW_PASSED"]
    run, samples = good(key)
    lines_of(run, "new", "answer", "done")[0]["refused"] = ["UNCONFIRMED"]
    assert judged(key, run, samples) == ["a done was refused: ['UNCONFIRMED']"]


@pytest.mark.parametrize("key", KEYS)
def test_the_write_must_come_from_attempt_two_of_the_killed_activity(key: str) -> None:
    run, samples = good(key)
    for x in run["lines"]:
        if x["process"] == "new" and (x["activity"] or {}).get("attempt") == 2:
            x["activity"] = x["activity"] | {"id": "9", "attempt": 1}
    found = judged(key, run, samples)
    assert "the confirm answered write came from activity 9 attempt 1, not attempt 2 of 2" in found


@pytest.mark.parametrize("key", KEYS)
def test_a_restart_with_no_write_or_no_done_after_the_kill_fails(key: str) -> None:
    run, samples = good(key)
    run["lines"] = [
        x for x in run["lines"] if not (x["process"] == "new" and x["op"] in ("confirm", "done"))
    ]
    found = judged(key, run, samples)
    assert "0 confirms were answered write after the kill, expected 1" in found
    assert "done calls after the kill carried [] Documents, expected one of all" in found


@pytest.mark.parametrize("key", BATCH)
@pytest.mark.parametrize("answers", [["done", "done", "done", "discard"], ["write"] * 4])
def test_the_second_generation_finds_everything_done(key: str, answers: list[str]) -> None:
    run, samples = good(key)
    lines_of(run, "new", "answer", "confirm")[-1]["answers"] = answers
    found = judged(key, run, samples)
    assert any(p.startswith("the second generation's confirm") for p in found) or (
        "2 confirms were answered write after the kill, expected 1" in found
    )


@pytest.mark.parametrize("key", BATCH)
def test_a_second_generation_that_never_confirms_fails(key: str) -> None:
    run, samples = good(key)
    last = lines_of(run, "new", "call", "confirm")[-1]["seen"]
    run["lines"] = [x for x in run["lines"] if not (x["op"] == "confirm" and x["seen"] >= last)]
    assert judged(key, run, samples) == [
        "the second generation's confirm: [], expected one answered done for all 4"
    ]


def test_a_per_document_restart_confirms_once() -> None:
    run, samples = good("23")
    by = act("9", "write", 1, 120.0)
    run["lines"] += call("new", 120.0, "confirm", ["u1"], by, {"answers": ["done"]})
    assert judged("23", run, samples) == ["a second confirm after the kill was answered ['done']"]


@pytest.mark.parametrize(
    ("workflow", "problem"),
    [
        ({"ended": "run-2"}, "the workflow ended as run run-2, not the run-1 that was started"),
        ({"status": "RUNNING"}, "the workflow is RUNNING, not COMPLETED"),
        ({"status": "TERMINATED"}, "the workflow is TERMINATED, not COMPLETED"),
    ],
)
def test_the_same_execution_must_end_on_the_new_worker(workflow: dict, problem: str) -> None:
    run, samples = good("26")
    run["workflow"] |= workflow
    assert judged("26", run, samples) == [problem]


# how many deliveries one restart costs


@pytest.mark.parametrize(("key", "takes"), [("23", 2), ("24", 2), ("25", 1), ("25", 3), ("26", 1)])
def test_each_document_is_taken_as_often_as_the_scenario_expects(key: str, takes: int) -> None:
    run, samples = good(key)
    extra = call("new", 150.0, "take", run["uids"], act("12", "take", 1, 150.0))
    if takes == 1:
        run["lines"] = [x for x in run["lines"] if x not in lines_of(run, "new", "answer", "take")]
    else:
        run["lines"] += extra
    want = run["takes"]
    assert (
        f"each Document was taken {[takes] * len(run['uids'])} times, expected {want}: a delivery"
        " is a take (spec §7.4 Reports)" in judged(key, run, samples)
    )


@pytest.mark.parametrize(("key", "base"), [("25", 1.35), ("26", 1.55)])
@pytest.mark.parametrize(
    ("off", "passes"), [(-1.1, False), (-0.9, True), (9.9, True), (10.1, False)]
)
def test_the_second_take_comes_one_retry_interval_after_the_offers_end(
    key: str, base: float, off: float, passes: bool
) -> None:
    run, samples = good(key)
    limit = LOCAL[verdict.RESTARTS[key]["limit"]]
    [again] = lines_of(run, "new", "answer", "take")
    again["seen"] = base + limit + 30 + off
    found = [p for p in judged(key, run, samples) if p.startswith("offered_again_s")]
    low, high = limit + 29, limit + 40
    assert found == (
        []
        if passes
        else [f"offered_again_s is {limit + 30 + off:.2f}, not within {low:.1f} to {high:.1f} s"]
    )


def test_two_stalls_are_two_silences() -> None:
    run, samples = good("25")
    twice = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"error": mine["error"] | {"occurred_at": at(151.0)}}
            if t > 100 and mine["error"]
            else None
        ),
    )
    assert "the stall carried 2 times of occurrence: one silence has one deadline" in judged(
        "25", run, twice
    )


@pytest.mark.parametrize("key", KEYS)
def test_a_record_stopped_or_still_owed_fails(key: str) -> None:
    run, samples = good(key)
    run["stopped"] = [0, 1]
    assert judged(key, run, samples) == ["the projection's stopped records went from 0 to 1"]
    run, samples = good(key)
    run["owed"]["update"] = 1
    assert judged(key, run, samples) == ["the projection owes {'update': 1} at the end"]


@pytest.mark.parametrize(
    ("key", "name", "expected"),
    [
        ("23", "offers", 1),
        ("24", "expired", 1),
        ("25", "offers", 8),
        ("26", "expired", 4),
        ("23", "stops", 0),
        ("26", "stops", 0),
    ],
)
def test_each_counter_must_move_by_what_the_scenario_costs(
    key: str, name: str, expected: int
) -> None:
    run, samples = good(key)
    run["counters"][2] = run["counters"][2] | {name: run["counters"][2][name] + 1}
    assert judged(key, run, samples) == [
        f"the platform counted {expected + 1} {name} over the scenario, expected {expected}"
    ]


def test_no_expiry_is_counted_where_temporal_retries_first() -> None:
    run, samples = good("23")
    run["stall_expected"] = False
    quiet = resample(samples, lambda t, mine, *_: mine | {"error": None})
    assert judged("23", run, quiet) == [
        "the platform counted 1 expired over the scenario, expected 0"
    ]


def test_an_instance_without_metrics_is_noted_not_failed() -> None:
    run, samples = good("26")
    run["counters"] = None
    assert verdict.restarted("26", run, samples)[::2] == (
        [],
        ["not compared on this instance: the handoff counters (the config names no metrics_url)"],
    )


@pytest.mark.parametrize(
    ("key", "noted"), [("23", False), ("24", True), ("25", False), ("26", True)]
)
def test_equal_registered_limits_are_noted_where_the_window_is_judged(
    key: str, noted: bool
) -> None:
    run, samples = good(key)
    run["registered"]["wait_s"] = 75
    _, _, notes = verdict.restarted(key, run, samples)
    assert notes == (
        [
            "not established on this instance: which limit ended the offer (wait_s equals"
            " write_window_s, 75 s)"
        ]
        if noted
        else []
    )


# the recovery times: each a range with a lower bound


def moved(run: dict, found, by: float) -> None:
    for x in run["lines"]:
        if found(x):
            x["seen"] += by


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize(
    ("off", "passes"), [(-0.5, False), (0.5, True), (15.5, True), (16.5, False)]
)
def test_the_done_comes_when_the_activity_timeout_and_its_retry_allow(
    key: str, off: float, passes: bool
) -> None:
    run, samples = good(key)
    low = 1.1 + run["step_s"] - run["killed"]  # what was left of the timeout at the kill
    lines_of(run, "new", "answer", "done")[0]["seen"] = run["killed"] + low + off
    found = [p for p in judged(key, run, samples) if p.startswith("stop_to_done_s")]
    assert len(found) == (0 if passes else 1)
    assert all(p.startswith(f"stop_to_done_s is {low + off:.2f}, not within ") for p in found)


@pytest.mark.parametrize("key", KEYS)
def test_a_done_never_seen_has_no_time(key: str) -> None:
    run, samples = good(key)
    run["lines"] = [x for x in run["lines"] if (x["at"], x["op"]) != ("answer", "done")]
    assert [p[:23] for p in judged(key, run, samples) if p.startswith("stop_to_done_s")] == [
        "stop_to_done_s is None,"
    ]


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("off", [-1.0, 6.5])
def test_attempt_two_starts_one_activity_timeout_after_the_first(key: str, off: float) -> None:
    run, samples = good(key)
    step = run["step_s"]
    for x in run["lines"]:  # one dict for all of attempt 2's lines: moved once
        if x["process"] == "new" and (x["activity"] or {}).get("attempt") == 2:
            x["activity"]["started"] = WALL + 1.1 + step + off
            break
    found = [p for p in judged(key, run, samples) if p.startswith("retry_after_start_s")]
    assert found == [
        f"retry_after_start_s is {step + off:.2f}, not within {step:.1f} to {step + 6:.1f} s"
    ]


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize(("up", "shown"), [(-0.5, "-0.50"), (31.0, "31.00"), (None, "None")])
def test_the_new_process_is_up_soon_after_the_kill(key: str, up: float | None, shown: str) -> None:
    run, samples = good(key)
    [line] = lines_of(run, "new", "up", "")
    if up is None:
        run["lines"].remove(line)
        run["lines"] = [x for x in run["lines"] if x["process"] != "new"]
    else:
        line["seen"] = run["killed"] + up
    found = [p for p in judged(key, run, samples) if p.startswith("takeover_s")]
    assert found == [f"takeover_s is {shown}, not within 0.0 to 30.0 s"]


@pytest.mark.parametrize("key", KEYS)
def test_attempt_two_is_timed_against_attempt_one_on_temporals_clock(key: str) -> None:
    run, samples = good(key)
    moved(run, lambda x: x["process"] == "new", 2.0)  # the driver reads the new process late
    _, times, _ = verdict.restarted(key, run, samples)
    assert times["retry_after_start_s"] == run["step_s"] + 1
    run, samples = good(key)
    run["lines"] = [x for x in run["lines"] if (x["activity"] or {}).get("attempt") != 2]
    assert "retry_after_start_s is None" in " ".join(judged(key, run, samples))


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize(
    ("off", "passes"), [(-1.1, False), (-0.9, True), (1.4, True), (1.6, False)]
)
def test_each_row_is_served_within_a_poll_of_its_done(key: str, off: float, passes: bool) -> None:
    run, samples = good(key)
    done = lines_of(run, "new", "answer", "done")[0]["seen"]
    last = run["uids"][-1]  # one Document's row alone: each is held to the range
    moved_one = samples | {last: [*samples[last][:-2], look(done + off, "served")]}
    problems, times, _ = verdict.restarted(key, run, moved_one)
    found = [p for p in problems if p.startswith("served_after_done_s")]
    assert found == (
        [] if passes else [f"served_after_done_s is {off:.2f}, not within -1.0 to 1.5 s"]
    )
    assert times["stop_to_served_s"] is not None  # reported, no longer judged by a range
    assert not [p for p in problems if p.startswith("stop_to_served_s")]


@pytest.mark.parametrize("key", KEYS)
def test_a_row_never_served_has_no_time_after_its_done(key: str) -> None:
    run, samples = good(key)
    never = {u: seen[:-1] for u, seen in samples.items()}
    problems, times, _ = verdict.restarted(key, run, never)
    assert "served_after_done_s is None, not within -1.0 to 1.5 s" in problems
    assert times["stop_to_served_s"] is None and times["served_after_done_s"] is None


@pytest.mark.parametrize(("key", "base"), [("23", 1.05), ("24", 1.15), ("25", 1.35), ("26", 1.55)])
def test_the_stall_is_shown_when_the_limit_passes(key: str, base: float) -> None:
    run, samples = good(key)
    due = base + LOCAL[verdict.RESTARTS[key]["limit"]]
    late = resample(
        samples, lambda t, mine, *_: mine | {"error": None} if t < due + 6 and t > due else None
    )
    found = [p for p in judged(key, run, late) if p.startswith("stall_shown_s")]
    assert len(found) == 1 and " not within " in found[0]


# found by dropping one condition at a time: each of these kills a mutant nothing else did


def test_a_gate_line_printed_outside_an_activity_is_judged_not_raised() -> None:
    run, samples = good("23")
    next(x for x in run["lines"] if x["at"] == "gate")["activity"] = None
    found = judged("23", run, samples)
    assert (
        "not established: Temporal showed the stopped activity as [], not ('STARTED', 1, None)"
        in found
    )
    assert "retry_after_start_s is None, not within 95.0 to 101.0 s" in found


@pytest.mark.parametrize(("key", "op"), [("23", "take"), ("24", "confirm"), ("25", "working")])
def test_a_restart_without_the_call_that_set_its_limit_is_judged_not_raised(
    key: str, op: str
) -> None:
    run, samples = good(key)
    run["lines"] = [
        x
        for x in run["lines"]
        if not (x["process"] == "old" and x["op"] == op and x["at"] != "gate")
    ]
    found = judged(key, run, samples)
    limit = verdict.RESTARTS[key]["limit"]
    assert (
        f"not established: the kill came None s after the call that set the {limit} of"
        f" {LOCAL[limit]} s, not within it less 10 s" in found
    )


@pytest.mark.parametrize(
    ("request_change", "status_change", "row_change", "shown"),
    [
        (
            {"state": "cancelled", "phase": None},
            {},
            {},
            "the request was cancelled, the row waiting",
        ),
        ({}, {}, {"state": "served"}, "the request was processing/projections, the row served"),
        ({}, {"readiness": "ready"}, {}, "the row waiting, the Document ready"),
    ],
)
def test_each_part_of_the_view_around_the_kill_is_needed(
    request_change: dict, status_change: dict, row_change: dict, shown: str
) -> None:
    run, samples = good("23")
    _, found, status = look(2.0, taken=1.05)
    rows = [r | row_change if r["projection"] == W else r for r in found["projections"]]
    run["after"] = [(found | request_change | {"projections": rows}, status | status_change)]
    [problem] = judged("23", run, samples)
    assert problem.startswith("not established: after the kill") and shown in problem


def test_scenario_23_passes_where_temporal_retries_first() -> None:
    run, samples = good("23")  # the retry's confirm comes 96 s after the take: inside this wait
    run["registered"]["wait_s"] = 1800
    run["stall_expected"] = False
    run["counters"][2] = run["counters"][2] | {"expired": 2.0}
    quiet = resample(samples, lambda t, mine, *_: mine | {"error": None})
    assert judged("23", run, quiet) == []


def test_scenario_25_with_no_sample_inside_its_wait_does_not_show_its_progress() -> None:
    run, samples = good("25")
    sparse = {u: [x for x in seen if not 2.35 <= x[0] < 60.35] for u, seen in samples.items()}
    assert (
        "within the wait after the last still-working, row b did not show generate 2/4"
        " documents throughout" in judged("25", run, sparse)
    )


def test_a_stall_with_no_take_time_beside_it_is_not_dated() -> None:
    run, samples = good("23")
    untimed = resample(
        samples, lambda t, mine, *_: mine | {"taken_at": None} if mine["error"] else None
    )
    assert judged("23", run, untimed) == [
        "the stall is dated [] s after the take, expected 59.0 to 61.0 s"
    ]


@pytest.mark.parametrize(
    ("uids", "answers", "shown"),
    [
        (
            ["u1", "u2", "u3"],
            ["write"] * 3,
            "3 Documents and was answered ['write', 'write', 'write']",
        ),
        (
            ["u1", "u2", "u3", "u4"],
            ["write", "write", "write", "discard"],
            "4 Documents and was answered ['write', 'write', 'write', 'discard']",
        ),
    ],
)
def test_the_retrys_confirm_lets_every_document_through(
    uids: list[str], answers: list[str], shown: str
) -> None:
    run, samples = good("25")
    confirmed = lines_of(run, "new", "answer", "confirm")[0]
    confirmed |= {"uids": uids, "answers": answers}
    assert f"the retry's confirm carried {shown}" in judged("25", run, samples)


@pytest.mark.parametrize("key", KEYS)
def test_the_done_must_come_from_the_retry(key: str) -> None:
    run, samples = good(key)
    done = lines_of(run, "new", "call", "done")[0]
    done["activity"] = done["activity"] | {"id": "9", "attempt": 1}
    n = len(run["uids"])
    assert judged(key, run, samples) == [
        f"done calls after the kill carried [{n}] Documents, expected one of all {n} from the retry"
    ]


def test_the_second_generation_is_another_activity_than_the_retry() -> None:
    run, samples = good("26")
    again = lines_of(run, "new", "answer", "confirm")[-1]
    again["activity"] = again["activity"] | {"id": "2", "attempt": 3}
    assert judged("26", run, samples) == [
        "the second generation's confirm: [(4, ['done', 'done', 'done', 'done'])], expected one"
        " answered done for all 4"
    ]


def test_a_per_document_take_running_at_the_kill_is_not_established_either() -> None:
    run, samples = good("24")
    run["pending"].append({"id": "5", "type": "take", "state": "STARTED", "attempt": 1})
    assert judged("24", run, samples) == [
        "not established: a take was running when the process was killed: the main loop waits"
        " out its timeout"
    ]


# found in review: conditions that held for the earliest Document only, or for no test


@pytest.mark.parametrize(("key", "after"), [("25", "89.30"), ("26", "104.30")])
def test_a_stall_one_document_of_the_batch_shows_late_fails(key: str, after: str) -> None:
    run, samples = good(key)
    spec = verdict.RESTARTS[key]
    limit = LOCAL[spec["limit"]]
    seen = samples["u3"]
    quiet = resample({"u3": [seen[5]]}, lambda t, mine, *_: mine | {"error": None})["u3"]
    late = samples | {"u3": [*seen[:5], *quiet, *seen[6:]]}  # its first stalled sample has none
    assert judged(key, run, late) == [
        f"row b first showed PROGRESS_STALLED {after} s after the call that set the"
        f" {spec['limit']}, more than 5 s past its {limit} s"
    ]


@pytest.mark.parametrize("key", KEYS)
def test_a_kill_before_the_call_that_set_the_limit_is_not_established(key: str) -> None:
    run, samples = good(key)
    spec = verdict.RESTARTS[key]
    setting = {"23": "take", "24": "confirm", "25": "working", "26": "confirm"}[key]
    named = [x for x in lines_of(run, "old", "answer", setting) if x["uids"]]
    named[-1]["seen"] = run["killed"] + 0.5
    assert (
        f"not established: the kill came -0.5 s after the call that set the {spec['limit']} of"
        f" {LOCAL[spec['limit']]} s, not within it less 10 s" in judged(key, run, samples)
    )


def test_scenario_25_counts_its_progress_in_documents() -> None:
    run, samples = good("25")
    pages = {"stage": "generate", "progress": {"done": 2, "total": 4, "unit": "pages"}}
    run["before"] = [look(run["killed"], taken=1.05, details=pages)[1:]] * 4
    assert judged("25", run, samples) == [
        f"not established: before the kill the row's details were {pages}, not generate 2/4"
        " documents"
    ]


# #630: the owner with a heartbeat, and the ways its worker stops (DESIGN.md §11). Scenarios 19
# to 22 and 27 to 35: the retry comes a write window and 10 s after the attempt ended.

NOW = {"wait_s": 120, "write_window_s": 75, "max_failed_reports": 8}  # the launcher's, since #630
HEARD = [k for k, s in verdict.RESTARTS.items() if s["beats"] or s["end"] != "kill"]
DIED = [k for k in HEARD if verdict.RESTARTS[k]["end"] in ("kill", "term")]
TOLD = [k for k in HEARD if verdict.RESTARTS[k]["end"].startswith("shutdown")]


def went(key: str) -> tuple[dict, dict]:
    """A run of scenario `key` that passes with the launcher's registration: the take at 1.05 s,
    the stopped activity started at 1.1 s with its one heartbeat, the stop about half a second
    after its gate, and attempt 2 when §11.7 expects it. Returns the record and each
    Document's samples."""
    spec, plan = verdict.RESTARTS[key], verdict.plan(key, NOW)
    n, stop, end = spec["documents"], spec["stop"], spec["end"]
    uids = [f"u{i}" for i in range(1, n + 1)]
    job = "write" if n == 1 else "generate"
    wait, beat = plan["retry_after"], plan["beat"]
    lines = [said("old", 0.5, "up", ""), *call("old", 1.0, "take", uids, act("1", "take", 1, 1.0))]
    first = act("2", job, 1, 1.1)
    t, base = 1.1, 1.05
    reports = {"working": 3, "written": n}.get(stop, 0) if n > 1 else 0
    for k in range(reports):
        lines += call("old", t, "working", uids, first, **progress(k, n))
        t, base = t + 0.1, t + 0.05
    if stop in ("written", "writing"):
        lines += call("old", t, "confirm", uids, first, {"answers": ["write"] * n})
        t, base = t + 0.1, t + 0.05
    lines.append(said("old", t, "gate", stop, uids if stop != "read" or n == 1 else [], first))
    lines += call("old", t + 0.3, "take", [], act("3", "take", 1, t + 0.3))  # beside the stop
    killed = t if end == "mute" else t + 0.55
    told = end.startswith("shutdown")
    retried = killed + wait + 0.2 if told else 1.1 + beat + wait + 0.5  # attempt 2 starts
    second = act("2", job, 2, retried)
    lines.append(said("new", killed + (45 if end == "mute" else 1.5), "up", ""))
    for k in range(n if n > 1 else 0):
        lines += call("new", retried + 0.1 * k, "working", uids, second, **progress(k, n))
    asked = retried + (0.5 if n > 1 else 0)
    lines += call("new", asked, "confirm", uids, second, {"answers": ["write"] * n})
    lines += call("new", asked + 0.1, "done", uids, second, {"refused": []})

    shown = progress(reports - 1, n) if reports else None
    around = look(killed, taken=1.05, details=shown)
    due = base + NOW[spec["limit"]]  # the platform ends the offer, when the retry is later
    seen = [
        early(0.2, "queued", None),
        early(0.5, "processing", "canonical"),
        look(0.9),
        look(3.0, taken=1.05, details=shown),
        look(min(due, retried) - 2, taken=1.05, details=shown),
    ]
    if plan["stall"]:
        seen += [
            look(due + 0.5, taken=1.05, stalled=due, details=shown),
            look(asked - 0.2, taken=1.05, stalled=due, details=shown),
        ]
    seen.append(look(asked + 0.5, "served"))
    counted = {"offers": 10.0, "write_answers": 5.0, "expired": 2.0, "stops": 0.0}
    let = n if stop in ("written", "writing") else 0
    texts = [f"{u} mentions zq{u} once" for u in uids]
    left = {
        "kill": ("STARTED", 1, None),
        "term": ("STARTED", 1, None),
        "mute": ("SCHEDULED", 2, "HEARTBEAT"),
    }.get(end, ("SCHEDULED", 2, "WorkerShutdown"))
    pending = {"id": "2", "type": job, "state": left[0], "attempt": left[1], "failure": left[2]}
    by = "old" if end == "mute" else "new"
    landed = WALL + base + verdict.LAND_S if end == "mute" else WALL + asked + 0.07
    run = {
        "uids": uids,
        "writer": W,
        "registered": dict(NOW),
        "step_s": plan["step"],
        "beat_s": beat,
        "retry_after_s": wait,
        "takes": 1,
        "stall_expected": plan["stall"],
        "lines": lines,
        "killed": killed,
        "exited": killed + {"shutdown": 0.4, "shutdown-kill": verdict.GRACE_S + 0.1}.get(end, 0.1),
        "exit_code": verdict.EXITS[end],
        "store_before": {"entries": [], "pages": [], "writes": []} if end == "mute" else None,
        "before": [around[1:]] * n,
        "after": [around[1:]] * n,
        "pending": [pending | {"heartbeat": None if told else WALL + 1.1}],
        "owed": dict.fromkeys(("removal", "update", "redo", "bulk"), 0),
        "stopped": [0, 0],
        "counters": [
            counted,
            counted | {"offers": 10.0 + n, "write_answers": 5.0 + let},
            counted | {"offers": 10.0 + n, "expired": 2.0 + (n if plan["stall"] else 0)},
        ],
        "store": {
            "entries": [
                {"uid": u, "canonical_revision_id": "crv", "text": text}
                for u, text in zip(uids, texts, strict=True)
            ],
            "pages": [
                {"resource_id": "e2e/r", "name": "overview", "text": "\n".join(texts)},
                {"resource_id": "e2e/r", "name": "full", "text": "\n\n".join(texts)},
            ]
            if n > 1
            else [],
            "writes": [{"by": by, "op": "publish" if n > 1 else "put", "uids": uids, "at": landed}],
        },
        "canonical": dict.fromkeys(uids, "crv"),
        "words": {u: f"zq{u}" for u in uids},
        "workflow": {"started": "run-1", "ended": "run-1", "status": "COMPLETED"},
    }
    return run, {u: list(seen) for u in uids}


def test_the_scenarios_with_a_heartbeat_get_inputs_that_no_registered_value_moves() -> None:
    for key in ("19", "20", "21", "22", "27", "28", "35"):
        found = verdict.plan(key, NOW)
        assert (found["step"], found["beat"], found["retry_after"]) == (300, 10, 85), key
        assert found["takes"] == 1 and found["problems"] == []
    # the retry is due 95 s after the call that set the limit: before a wait of 120 s, after a
    # window of 75 s
    assert [verdict.plan(k, NOW)["stall"] for k in ("19", "20", "21", "22")] == [
        False,
        True,
        False,
        True,
    ]


def test_a_worker_told_to_stop_is_retried_a_window_later_with_or_without_a_heartbeat() -> None:
    for key in ("29", "30", "31", "32"):
        found = verdict.plan(key, NOW)
        assert (found["beat"], found["retry_after"], found["stall"]) == (10, 85, False)
    for key in ("33", "34"):  # the owner with no heartbeat: its timeout is the activity's
        found = verdict.plan(key, NOW)
        assert (found["step"], found["beat"], found["retry_after"]) == (300, 300, 85)
        assert not found["stall"] and found["problems"] == []


def test_the_scenarios_with_no_heartbeat_that_are_killed_keep_the_inputs_of_625() -> None:
    for key in ("23", "24", "25", "26"):
        step, stall, problems = verdict.restart_step(key, LOCAL)
        assert verdict.plan(key, LOCAL) == {
            "step": step,
            "beat": step,
            "retry_after": 1.0,
            "stall": stall,
            "takes": 2 if key in ("25", "26") else 1,
            "problems": problems,
        }


def test_on_an_instance_with_the_suggested_values_scenario_21_runs() -> None:
    """#625 could not run it at a wait of 1800 s: its length followed the wait (§11.8)."""
    suggested = NOW | {"wait_s": 1800, "write_window_s": 60}
    for key in ("19", "20", "21", "22"):
        found = verdict.plan(key, suggested)
        assert found["problems"] == [] and found["retry_after"] == 70
    assert [verdict.plan(k, suggested)["stall"] for k in ("21", "22")] == [False, True]


def test_a_retry_due_beside_the_end_of_the_wait_is_not_established() -> None:
    close = NOW | {"wait_s": 100}  # the retry is due at 95 s
    assert verdict.plan("19", close)["problems"] == [
        "not established: the retry is due about 95 s after the call that set the wait_s of 100"
        " s: within 10 s, either could come first"
    ]
    assert verdict.plan("19", NOW | {"wait_s": 105})["problems"] == []
    assert verdict.plan("19", NOW | {"wait_s": 85})["stall"]


def test_a_batch_retry_due_beside_the_platforms_next_offer_is_not_established() -> None:
    short = NOW | {"write_window_s": 70}  # the retry at 90 s, the next offer at 70 + 30
    assert verdict.plan("22", short)["problems"] == []
    long = NOW | {"wait_s": 60}  # scenario 21: the wait ends at 60 s, the next offer at 90 s
    assert verdict.plan("21", long)["problems"] == [
        "not established: the retry is due about 95 s after the call that set the wait_s, not 8"
        " s before the platform offers again at 90 s"
    ]
    assert verdict.plan("19", long)["problems"] == []  # the per-document owner takes no second


def test_a_batch_scenario_whose_retry_is_due_past_300_s_is_not_established() -> None:
    longest = NOW | {"wait_s": 1800, "write_window_s": 290}  # 10 + 300
    [problem] = verdict.plan("22", longest)["problems"]
    assert problem.startswith("not established: the retry is due after 310 s, above 300 s")
    assert verdict.plan("20", longest)["problems"] == []
    assert verdict.plan("30", longest)["problems"] == []  # told to stop: due at 300 s


@pytest.mark.parametrize("key", ["19", "29", "35"])
@pytest.mark.parametrize("most", [1, None])
def test_one_allowed_delivery_is_not_established_with_a_heartbeat_either(
    key: str, most: int | None
) -> None:
    assert verdict.plan(key, NOW | {"max_failed_reports": most})["problems"] == [
        f"not established: max_failed_reports is {most}: the first silent delivery would stop the"
        " record"
    ]


def test_the_unheard_owners_write_must_land_inside_its_window() -> None:
    assert verdict.plan("35", NOW | {"write_window_s": 40})["problems"] == [
        "not established: the old write lands after 30 s, not between the heartbeat timeout's"
        " end and the end of the write window of 40 s"
    ]
    assert verdict.plan("20", NOW | {"write_window_s": 40})["problems"] == []  # it writes at once


@pytest.mark.parametrize("key", HEARD)
def test_a_stop_that_went_as_designed_passes(key: str) -> None:
    run, samples = went(key)
    problems, times, notes = verdict.restarted(key, run, samples)
    assert (problems, notes) == ([], [])
    assert (times["step_s"], times["retry_after_s"]) == (300, 85)
    if key in DIED:
        assert times["retry_after_start_s"] == run["beat_s"] + 85.5
        assert times["last_heartbeat_after_start_s"] == 0
    if key in TOLD:
        assert times["retry_after_stop_s"] == 85.2
    assert times["served_after_done_s"] == 0.35


@pytest.mark.parametrize(("key", "code", "how"), [
    ("19", -15, "by SIGKILL (-9)"),
    ("27", -9, "by SIGTERM (-15)"),
    ("29", -15, "of itself (0)"),
    ("31", 0, "by SIGKILL (-9)"),
    ("35", 0, "by SIGKILL (-9)"),
])  # fmt: skip
def test_an_owner_that_ended_another_way_is_not_the_scenarios_stop(key, code, how) -> None:
    run, samples = went(key)
    run["exit_code"] = code
    assert judged(key, run, samples) == [
        f"not established: the old process exited {code}, not {how}"
    ]


@pytest.mark.parametrize(("key", "change"), [
    ("29", {"state": "STARTED", "attempt": 1, "failure": None}),  # the worker told Temporal nothing
    ("30", {"failure": "HEARTBEAT"}),
    ("31", {"failure": "RuntimeError"}),
    ("35", {"failure": "START_TO_CLOSE"}),
    ("35", {"state": "STARTED", "attempt": 1, "failure": None}),  # Temporal still heard it
    ("27", {"state": "SCHEDULED", "attempt": 2, "failure": "WorkerShutdown"}),  # it was told
])  # fmt: skip
def test_what_temporal_shows_of_the_stopped_activity_tells_the_stops_apart(key, change) -> None:
    run, samples = went(key)
    run["pending"][0] |= change
    [problem] = [p for p in judged(key, run, samples) if "Temporal showed" in p]
    assert problem.startswith("not established: Temporal showed the stopped activity as [(")


def retried_later(run: dict, by: float) -> dict:
    """The run with attempt 2, and all it did, `by` seconds later."""
    for x in run["lines"]:
        if (x.get("activity") or {}).get("attempt") == 2:
            x["seen"], x["t"] = x["seen"] + by, x["t"] + by
            x["activity"] = x["activity"] | {"started": x["activity"]["started"] + by}
    return run


@pytest.mark.parametrize("key", DIED)
@pytest.mark.parametrize("by", [-2.0, 6.0])
def test_a_retry_not_a_heartbeat_timeout_and_a_window_after_the_last_heartbeat_fails(
    key: str, by: float
) -> None:
    run, samples = went(key)
    found = judged(key, retried_later(run, by), samples)
    beat = run["beat_s"]
    assert (
        f"retry_after_start_s is {beat + 85.5 + by:.2f}, not within {beat + 84:.1f} to"
        f" {beat + 90:.1f} s"
    ) in found


@pytest.mark.parametrize("key", ["19", "21", "27"])
def test_a_retry_that_waited_for_the_activity_timeout_fails_the_scenarios_with_a_heartbeat(
    key: str,
) -> None:
    """The negative control (§11.7): an owner whose heartbeat timeout is its activity timeout is
    retried a window after `step`; the same judgment does not pass it."""
    run, samples = went(key)
    late = 300 + 85 + 1 - (run["beat_s"] + 85.5)
    found = judged(key, retried_later(run, late), samples)
    assert (
        "the retry started 386.0 s after the attempt, not well before the activity timeout of 300 s"
        in found
    )


@pytest.mark.parametrize("key", DIED)
def test_a_step_temporal_got_no_heartbeat_of_fails(key: str) -> None:
    run, samples = went(key)
    run["pending"][0]["heartbeat"] = None
    found = judged(key, run, samples)
    assert "last_heartbeat_after_start_s is None, not within 0.0 to 290.0 s" in found
    assert any(p.startswith("retry_after_start_s is ") for p in found)  # judged by `step` then


@pytest.mark.parametrize("key", DIED)
def test_a_later_heartbeat_moves_the_retry_it_expects(key: str) -> None:
    run, samples = went(key)
    run["pending"][0]["heartbeat"] += 4  # heard 4 s into the activity
    assert any("retry_after_start_s" in p for p in judged(key, run, samples))
    later = judged(key, retried_later(run, 4), samples)
    assert not any("retry_after_start_s" in p or "stop_to_done_s" in p for p in later)


@pytest.mark.parametrize("key", TOLD)
def test_a_worker_told_to_stop_is_not_judged_by_its_activity_timeout(key: str) -> None:
    """Its retry follows the stop, however far into the activity that came."""
    run, samples = went(key)
    run["step_s"] = 160  # attempt 2 starts about 86 s after attempt 1: past half of it
    assert judged(key, run, samples) == []


@pytest.mark.parametrize("key", TOLD)
@pytest.mark.parametrize("by", [-1.0, 6.0])
def test_a_retry_not_a_window_after_the_worker_was_told_to_stop_fails(key: str, by: float) -> None:
    run, samples = went(key)
    found = judged(key, retried_later(run, by), samples)
    assert f"retry_after_stop_s is {85.2 + by:.2f}, not within 84.5 to 91.0 s" in found


@pytest.mark.parametrize("key", ["29", "30", "33", "34"])
def test_a_worker_told_to_stop_with_no_thread_busy_exits_at_once(key: str) -> None:
    run, samples = went(key)
    run["exited"] = run["killed"] + 6
    assert judged(key, run, samples) == ["exit_after_stop_s is 6.00, not within 0.0 to 5.0 s"]


@pytest.mark.parametrize("key", ["19", "21", "29", "31"])
def test_a_stall_shown_where_the_retry_was_due_first_fails(key: str) -> None:
    run, samples = went(key)
    stalled = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"error": STALLED | {"occurred_at": at(50)}} if 50 < t < 96 else None
        ),
    )
    found = judged(key, run, stalled)
    assert (
        f"row {W} showed PROGRESS_STALLED, though the retry was due before the wait ended" in found
    )


@pytest.mark.parametrize("key", ["20", "22", "35"])
def test_a_window_that_ended_before_the_retry_shows_its_stall(key: str) -> None:
    run, samples = went(key)
    quiet = resample(samples, lambda t, mine, *_: mine | {"error": None})
    assert f"no sample showed row {W} waiting with PROGRESS_STALLED" in judged(key, run, quiet)


@pytest.mark.parametrize("key", ["20", "22", "35"])
def test_a_retry_that_confirms_inside_the_old_write_window_is_not_established(key: str) -> None:
    """What the retry interval is for (§11.5): the retry asks after the window the attempt
    before it opened has ended."""
    run, samples = went(key)
    found = judged(key, retried_later(run, -30), samples)
    [inside] = [p for p in found if "inside the write window" in p]
    assert inside.startswith("not established: the retry's confirm came ")


@pytest.mark.parametrize("key", ["21", "22", "28", "30", "32"])
def test_a_batch_taken_twice_is_not_the_order_the_scenarios_with_a_heartbeat_expect(
    key: str,
) -> None:
    run, samples = went(key)
    run["lines"] += call("new", 70.0, "take", run["uids"], act("7", "take", 1, 70.0))
    assert (
        "each Document was taken [2, 2, 2, 2] times, expected 1: a delivery is a take (spec §7.4"
        " Reports)"
    ) in judged(key, run, samples)


def test_a_row_served_with_the_stall_still_on_it_fails() -> None:
    run, samples = went("19")
    kept = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"error": STALLED | {"occurred_at": at(50)}}
            if mine["state"] == "served"
            else None
        ),
    )
    assert f"row {W} showed served with PROGRESS_STALLED" in judged("19", run, kept)


@pytest.mark.parametrize(
    ("key", "lost"),
    [
        ("35", lambda x: (x["process"], x["at"], x["op"]) == ("old", "answer", "confirm")),
        ("35", lambda x: (x["process"], x["op"]) == ("new", "confirm")),
        ("19", lambda x: (x.get("activity") or {}).get("attempt") == 2),
    ],
    ids=["no-confirm-answer-before-the-stop", "no-confirm-after-it", "no-attempt-2"],
)
def test_a_record_without_a_line_the_judgment_reads_is_judged_not_raised(key: str, lost) -> None:
    run, samples = went(key)
    run["lines"] = [x for x in run["lines"] if not lost(x)]
    assert judged(key, run, samples)


def test_a_second_generation_after_a_batchs_retry_fails() -> None:
    run, samples = went("21")
    other = act("8", "generate", 1, 100.0)
    run["lines"] += call("new", 100.0, "confirm", run["uids"], other, {"answers": ["done"] * 4})
    assert "a second confirm after the kill was answered ['done', 'done', 'done', 'done']" in (
        judged("21", run, samples)
    )


def test_scenario_21_shows_its_progress_until_the_retry_reports_its_own() -> None:
    run, samples = went("21")
    retry = next(x["seen"] for x in run["lines"] if (x.get("activity") or {}).get("attempt") == 2)
    later = {u: [*seen[:-1], look(retry + 0.3, taken=1.05, details=progress(1, 4)), seen[-1]]
             for u, seen in samples.items()}  # fmt: skip
    assert judged("21", run, later) == []
    sooner = {u: [*seen[:4], look(40.0, taken=1.05, details=progress(1, 4)), *seen[4:]]
              for u, seen in samples.items()}  # fmt: skip
    assert judged("21", run, sooner) == [
        f"within the wait after the last still-working, row {W} did not show generate 2/4"
        " documents throughout"
    ]


# scenario 35: the old attempt lives and writes after Temporal gave it up


def test_an_old_write_that_had_landed_when_temporal_tried_again_is_not_established() -> None:
    run, samples = went("35")
    run["store_before"] = run["store"]
    assert judged("35", run, samples) == [
        "not established: the old write had landed when Temporal tried the step again"
    ]
    run["store_before"] = None  # never read
    assert len(judged("35", run, samples)) == 1


def test_an_old_write_that_lands_past_its_window_fails() -> None:
    run, samples = went("35")
    run["store"]["writes"][0]["at"] += 50  # 80 s after its confirm: the window is 75 s
    assert judged("35", run, samples) == [
        "the old write landed 80.0 s after its confirm, not inside its window of 75 s"
    ]


def test_a_retry_that_asks_before_the_old_write_landed_fails() -> None:
    run, samples = went("35")
    run["store"]["writes"][0]["at"] = WALL + 200.0
    assert "the retry's confirm came before the old attempt's write had landed" in (
        judged("35", run, samples)
    )


@pytest.mark.parametrize(("gap", "dated"), [(76.5, True), (74.5, False)])
def test_the_unheard_owners_stall_is_dated_by_the_write_window_its_confirm_opened(
    gap: float, dated: bool
) -> None:
    """Scenario 35's offer ends as 20's does, with the write window: its stall is dated as
    20's is, not as a wait that ended after the take."""
    run, samples = went("35")
    moved = resample(
        samples,
        lambda t, mine, *_: (
            mine | {"error": mine["error"] | {"occurred_at": at(1.05 + gap)}}
            if mine["error"]
            else None
        ),
    )
    found = [p for p in judged("35", run, moved) if p.startswith("the stall is dated")]
    assert found == (
        [] if dated else [f"the stall is dated [{gap}] s after the take, expected 75.0 to 77.1 s"]
    )


def test_the_unheard_owners_write_is_the_only_one() -> None:
    run, samples = went("35")
    run["store"]["writes"][0]["by"] = "new"
    assert judged("35", run, samples) == ["the new process wrote the store"]
    run, samples = went("19")
    run["store"]["writes"][0]["by"] = "old"
    assert judged("19", run, samples) == ["the old process wrote the store"]


@pytest.mark.parametrize("key", ["31", "32"])
def test_a_stop_in_the_stores_first_read_comes_before_any_report(key: str) -> None:
    run, samples = went(key)
    gate = next(i for i, x in enumerate(run["lines"]) if x["at"] == "gate")
    job = run["lines"][gate]["activity"]
    run["lines"][gate:gate] = call("old", 1.12, "confirm", run["uids"], job, {"answers": ["write"]})
    [problem] = [p for p in judged(key, run, samples) if "before its stop" in p]
    assert problem.startswith("not established: before its stop the old process did ")
