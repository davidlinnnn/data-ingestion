"""#510: the end-to-end flow's verdicts see a broken run (docs/validation/510/DESIGN.md §4)."""

from collections.abc import Mapping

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
