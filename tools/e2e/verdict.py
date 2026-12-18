"""#510: what the end-to-end flow's driver concludes from what a Source was shown. Pure: each
takes responses of `GET /v1/requests/{id}` and `GET /v1/documents/{id}/status` (admission spec
§5.5, §5.6) and returns the problems found, none when it passes."""

import hashlib
from datetime import datetime
from itertools import pairwise

from prometheus_client.parser import text_string_to_metric_families

REQUEST = [
    ("queued", None),
    ("processing", "canonical"),
    ("processing", "projections"),
    ("succeeded", None),
]
READINESS = ["not_ready", "canonical_ready", "partially_ready", "ready"]
RETRY_S = 30  # the least wait before an offer ended without success is made again (spec §7.4)
REOFFER_SLACK_S = 10  # past that wait, the owner's next take: it pulls every half second


def _name(step: tuple[str, str | None]) -> str:
    return step[0] if step[1] is None and step[0] != "processing" else f"{step[0]}/{step[1]}"


def path(samples: list[tuple[dict, dict]]) -> list[str]:
    """A `process` request and its Document, polled from finalization to the end, each sample
    the request and then the status: every state is one of §5.5's, neither goes back, the
    Document's `latest` is not behind the request read before it, the wait for projections was
    seen, and it ends `succeeded` and `ready`."""
    problems: list[str] = []
    seen: list[tuple[str, str | None]] = []
    readiness: list[str] = []
    for request, status in samples:
        step = (request["state"], request["phase"])
        if step not in REQUEST:
            problems.append(f"request state not in §5.5: {step[0]}/{step[1]}")
            continue
        if seen and REQUEST.index(step) < REQUEST.index(seen[-1]):
            problems.append(f"request went back: {_name(seen[-1])} -> {_name(step)}")
        seen.append(step)
        now = status["readiness"]
        if now not in READINESS:
            problems.append(f"readiness not expected: {now}")
            continue
        if readiness and READINESS.index(now) < READINESS.index(readiness[-1]):
            problems.append(f"readiness went back: {readiness[-1]} -> {now}")
        readiness.append(now)
        latest = (status["latest"]["state"], status["latest"]["phase"])
        if latest not in REQUEST:
            problems.append(f"latest state not in §5.5: {latest[0]}/{latest[1]}")
        elif REQUEST.index(latest) < REQUEST.index(step):
            problems.append(f"latest is behind the request: {_name(latest)} < {_name(step)}")
    if problems or not seen:
        return problems or ["no sample"]
    if (seen[-1], readiness[-1]) != (REQUEST[-1], "ready"):
        return [f"ended {_name(seen[-1])}, {readiness[-1]}"]
    if ("processing", "projections") not in seen:
        return ["processing/projections never seen"]
    return []


def ready(request: dict, status: dict, projections: list[str], version: str) -> list[str]:
    """The request settled `succeeded` with every named projection `served`, and the Document is
    `ready` with each serving `version`."""
    problems = []
    if request["state"] != "succeeded":
        problems.append(f"request is {request['state']}, not succeeded")
    elif not request["terminal_at"]:
        problems.append("terminal_at is empty")
    if status["readiness"] != "ready":
        problems.append(f"readiness is {status['readiness']}, not ready")
    canonical = (status["canonical"]["state"], status["canonical"]["source_version"])
    if canonical != ("ready", version):
        problems.append(f"canonical is {canonical[0]} at {canonical[1]}, not ready at {version}")
    rows = {row["projection"]: row for row in request["projections"]}
    serving = {row["projection"]: row for row in status["serving"]}
    for name in projections:
        if name not in rows:
            problems.append(f"row {name} is missing")
        elif rows[name]["state"] != "served":
            problems.append(f"row {name} is {rows[name]['state']}, not served")
        if name not in serving:
            problems.append(f"serving {name} is missing")
        elif (serving[name]["state"], serving[name]["source_version"]) != ("ready", version):
            problems.append(
                f"serving {name} is {serving[name]['state']} at"
                f" {serving[name]['source_version']}, not ready at {version}"
            )
    return problems


def within(seconds: float | None, limit: float) -> bool:
    """A measured time against its target, as a range: a broken measurement fails."""
    return seconds is not None and 0 <= seconds <= limit


# #588: the timeline and the mid-flight scenarios (docs/validation/510/DESIGN.md §9)

ACTIVE = [("queued", None), ("processing", "canonical")]  # spec §5.5: stored queued or processing
SERVES = ("ready", "stale")


def seconds(later: str, earlier: str) -> float:
    """Between two of the platform's timestamps, each with its zone."""
    a, b = datetime.fromisoformat(later), datetime.fromisoformat(earlier)
    assert a.tzinfo and b.tzinfo, "a platform timestamp without a zone"
    return (a - b).total_seconds()


def row(request: dict, projection: str) -> dict:
    return next((r for r in request["projections"] if r["projection"] == projection), {})


def _step(request: dict) -> tuple[str, str | None]:
    return request["state"], request.get("phase")


def agrees(status: dict) -> list[str]:
    """The readiness answered is the one §7.1 gives the `canonical` and `serving` of the same
    answer; a deletion's has neither."""
    readiness = status["readiness"]
    if readiness in ("deleting", "deleted"):
        return []
    serving = [row["state"] for row in status["serving"]]
    if (status["canonical"] or {}).get("state") in (None, "not_ready"):
        given = "not_ready"
    elif not any(s in SERVES for s in serving):
        given = "canonical_ready"
    elif not all(s in SERVES for s in serving):
        given = "partially_ready"
    else:
        given = "ready_stale" if "stale" in serving else "ready"
    return [] if given == readiness else [f"readiness {readiness}, but serving gives {given}"]


def writing(
    sample: tuple[float, dict, dict], hit_at: float | None, reference: str, writer: str
) -> bool:
    """Scenario 9's moment: at or after the query first found the version, `reference` serves it
    while `writer` holds its take, the Document `partially_ready` with its content `ready`."""
    t, request, status = sample
    mine = row(request, writer)
    return (
        hit_at is not None
        and t >= hit_at
        and _step(request) == ("processing", "projections")
        and row(request, reference).get("state") == "served"
        and mine.get("state") == "waiting"
        and mine.get("taken_at") is not None
        and status["readiness"] == "partially_ready"
        and status["canonical"]["state"] == "ready"
    )


def timeline(
    samples: list[tuple[float, dict, dict]], hit_at: float | None, reference: str, writer: str
) -> list[str]:
    """Scenario 9, each sample (time, request, status): scenario 5's path, canonical processing
    seen, every readiness agreeing with its serving, and the moment of `writing` once."""
    problems = [p for _, _, s in samples for p in agrees(s)]
    problems += path([(r, s) for _, r, s in samples])
    if ("processing", "canonical") not in [_step(r) for _, r, _ in samples]:
        problems.append("processing/canonical never seen")
    if not any(writing(sample, hit_at, reference, writer) for sample in samples):
        problems.append(
            f"no sample showed {reference} served, {writer} waiting with a take, partially_ready"
            " and the word found, together"
        )
    return problems


def inside(around: list[dict], what: str) -> list[str]:
    """`around`, the request read just before and after an action, shows it was in canonical
    processing (spec §5.5: stored `queued` or `processing`) all along."""
    return [
        f"not established: the request was {_name(_step(r))} {what}"
        for r in around
        if _step(r) not in ACTIVE
    ][:1]


def resent(
    batch: dict, request_id: str, around: list[dict], latest_request_id: str, status: str
) -> list[str]:
    """Scenario 10: the same files sent again while the version is in canonical processing
    (`queued`) or after (`unchanged`) name its request and open none (spec §6.4), and the
    declaration's own answer, `batch`, asks for no upload and no finalize (Source API §5.2);
    `around`, the request read before and after the resend, shows that moment was the one
    meant."""
    [item] = batch["items"]
    if status == "queued":
        problems = inside(around, "around the resend")
    else:
        done = [r for r in around if _step(r) in ACTIVE]
        problems = [
            f"not established: the request was {_name(_step(r))} around the resend" for r in done
        ][:1]
    if item["status"] != status:
        problems.append(f"the item is {item['status']}, not {status}")
    if item.get("request_id") != request_id:
        problems.append(f"the item names {item.get('request_id')}, not {request_id}")
    if latest_request_id != request_id:
        problems.append(f"the Document's latest request is {latest_request_id}, not {request_id}")
    if uploads := item.get("uploads"):
        problems.append(f"the declaration asked for {len(uploads)} upload")
    if batch["state"] != "finalized":
        problems.append(f"the declaration left the batch {batch['state']} for a finalize")
    return problems


def kept(moments: list[tuple[dict, dict, dict]], writer: str) -> list[str]:
    """Scenario 11, each moment the older version's request, the newer one's and the status read
    together: once, the older request succeeded on `writer`'s write of it, while the newer row
    waits with no take and no details, the Document `ready_stale` with `writer` serving the
    older version as stale (Source API §6.3)."""

    def together(old: dict, new: dict, status: dict) -> bool:
        mine = row(new, writer)
        serving = next((s for s in status["serving"] if s["projection"] == writer), {})
        return (
            old["state"] == "succeeded"
            and _step(new) == ("processing", "projections")
            and mine.get("state") == "waiting"
            and mine.get("taken_at") is None
            and mine.get("details") is None
            and status["readiness"] == "ready_stale"
            and (serving.get("state"), serving.get("source_version"))
            == ("stale", old["source_version"])
        )

    if any(together(*m) for m in moments):
        return []
    version = moments[0][0]["source_version"] if moments else "?"
    return [
        f"no sample showed the older request succeeded, the newer row {writer} waiting with no"
        f" take, ready_stale and {writer} serving version {version} as stale"
    ]


def forward(statuses: list[dict]) -> list[str]:
    """Scenario 12: the Canonical content's version never moves back (spec §3, step 5)."""
    versions = [int(v) for s in statuses if (v := (s["canonical"] or {}).get("source_version"))]
    return [f"canonical went back: {a} -> {b}" for a, b in pairwise(versions) if b < a][:1]


def deleted_midway(
    before: dict,
    process: list[dict],
    deletion: list[tuple[dict, dict]],
    names: list[str],
    holder: str | None = None,
) -> list[str]:
    """Scenarios 13 and 14: a deletion made while the request shows `processing`/`canonical`, or
    while `holder`'s write window is open (`before`, the request read just before). Every read
    after it shows the request `cancelled`; the Document shows no content while `deleting`; the
    deletion, held by `holder` meanwhile, completes with every row removed (Source API §8)."""
    problems = []
    # `queued` is not enough without a holder: it does not show that processing runs
    if _step(before) != ("processing", "projections" if holder else "canonical"):
        problems.append(
            f"not established: the request was {_name(_step(before))} before the deletion"
        )
    for request in process:
        if _step(request) != ("cancelled", None):
            problems.append(
                f"the process request showed {_name(_step(request))} after the deletion"
            )
            break
        if holder is None and request["projections"]:
            problems.append(
                "not established: canonical processing ended before the deletion (the cancelled"
                " request has rows)"
            )
            break
    if any(
        s["readiness"] not in ("deleting", "deleted") or s["canonical"] or s["serving"]
        for _, s in deletion
    ):
        problems.append("the status showed canonical content or serving during the deletion")
    if holder and not any(
        row(r, holder).get("state") == "waiting"
        and holder in ((s["deletion"] or {}).get("held_by") or [])
        for r, s in deletion
    ):
        problems.append(
            f"no sample showed {holder} holding the deletion while its write window was open"
        )
    if not deletion:
        return [*problems, "the deletion was never read"]
    last, status = deletion[-1]
    if (last["state"], status["readiness"]) != ("succeeded", "deleted"):
        return [*problems, f"the deletion ended {last['state']}, {status['readiness']}"]
    if {r["projection"]: r["state"] for r in last["projections"]} != dict.fromkeys(
        names, "removed"
    ):
        problems.append(f"delete rows: {last['projections']}")
    judged = status["deletion"] or {}
    if (judged.get("state"), judged.get("held_by")) != ("succeeded", []):
        problems.append(f"deletion after the judgment: {status['deletion']}")
    return problems


STALL = {  # spec §7.2: a stall's block, with the fixed message of a platform cause
    "domain": "admission.knowledge-platform",
    "reason": "PROGRESS_STALLED",
    "cause": "platform",
    "retryable": False,
    "message": "Not finished within the time limit; the platform owner is alerted.",
}


def _stall(error: dict | None) -> bool:
    return (
        bool(error)
        and {
            "domain": error.get("domain"),
            "reason": error.get("reason"),
            "cause": (error.get("metadata") or {}).get("cause"),
            "retryable": error.get("retryable"),
            "message": error.get("message"),
        }
        == STALL
    )


def stalled(
    samples: list[tuple[float, dict, dict]], writer: str, takes: list[float], wait_s: float
) -> list[str]:
    """Scenario 15, each sample (time, request, status) by the driver's clock, as `takes`, the
    owner's takes of the Document: an offer taken and never answered shows its row `waiting`,
    then `PROGRESS_STALLED` from its wait's end, is offered again once the wait and one retry
    interval passed, and not much later, shows the second take beside the stall until a report
    (spec §5.5), and is served; the row never shows `failed`, nor the request an error (spec
    §7.2, §7.4 Silence and Reports)."""
    problems = []
    least, most = wait_s + RETRY_S, wait_s + RETRY_S + REOFFER_SLACK_S
    if len(takes) < 2:
        problems.append(f"the owner took it {len(takes)} times")
    elif (again := round(takes[1] - takes[0], 2)) < least - 1:
        problems.append(f"offered again after {again} s, expected at least {least:.0f} s")
    elif again > most:
        problems.append(f"offered again after {again} s, expected at most {most:.0f} s")
    for t, request, _ in samples:
        if takes and t < takes[0] + wait_s - 1 and row(request, writer).get("error"):
            shown, wait = round(t - takes[0], 2), f"{wait_s:.0f}"
            problems.append(
                f"PROGRESS_STALLED shown {shown} s after the take, before the wait of {wait} s"
            )
            break
    rows = [row(r, writer) for _, r, _ in samples]
    stalls = [
        (mine, seconds(mine["taken_at"], mine["error"]["occurred_at"]))
        for (_, r, _), mine in zip(samples, rows, strict=True)
        if _step(r) == ("processing", "projections")
        and mine.get("state") == "waiting"
        and _stall(mine.get("error"))
        and mine.get("taken_at")
    ]
    if not any(abs(-before - wait_s) <= 1 for _, before in stalls):
        problems.append(
            f"no sample showed {writer} waiting with PROGRESS_STALLED at its wait's end"
        )
    if not any(before > 0 for _, before in stalls):  # taken after the stall's due time
        problems.append(f"no sample showed {writer}'s second take beside PROGRESS_STALLED")
    if any(mine.get("state") == "failed" for mine in rows):
        problems.append(f"row {writer} showed failed")
    if any(r["phase"] == "projections" and r.get("error") for _, r, _ in samples):
        problems.append("the request carried PROGRESS_STALLED while waiting for projections")
    if samples:
        _, last, _ = samples[-1]
        mine = rows[-1]
        if (last["state"], mine.get("state"), mine.get("error")) != ("succeeded", "served", None):
            stall = " with PROGRESS_STALLED" if _stall(mine.get("error")) else ""
            problems.append(f"ended {last['state']}, row {writer} {mine.get('state')}{stall}")
    return problems


def content_read(
    code: int, headers: dict, body: bytes, status: dict, uid: str, sha256: str | None = None
) -> list[str]:
    """Scenario 16: a Source's read of the current content, or with `sha256` of an artifact its
    manifest lists, by document_id: the answer's headers name what was read (Source API §9)."""
    headers = {k.lower(): v for k, v in headers.items()}
    if code != 200:
        return [f"answered {code}"]
    problems = []
    if headers.get("content-length") != str(len(body)):
        problems.append(f"Content-Length is {headers.get('content-length')}, the body {len(body)}")
    if headers.get("x-content-sha256") != hashlib.sha256(body).hexdigest():
        problems.append("X-Content-SHA256 is not the body's")
    if sha256 is not None and headers.get("x-content-sha256") != sha256:
        problems.append("the artifact is not the one the manifest lists")
    current = status["canonical"]["canonical_revision_id"]
    if headers.get("x-canonical-revision-id") != current:
        problems.append(
            f"X-Canonical-Revision-Id is {headers.get('x-canonical-revision-id')}, not {current}"
        )
    if headers.get("x-document-uid") != uid:
        problems.append(f"X-Document-Uid is {headers.get('x-document-uid')}, not {uid}")
    if sha256 is not None and headers.get("x-content-type-options") != "nosniff":
        problems.append(
            f"X-Content-Type-Options is {headers.get('x-content-type-options')}, not nosniff"
        )
    return problems


def not_ready(code: int, body: dict, before: dict, after: dict) -> list[str]:
    """Scenario 16: a read while the Document has no content, as the status read before and after
    shows, is `404 CANONICAL_NOT_READY` (Source API §9)."""
    problems = []
    if any(s["canonical"]["state"] != "not_ready" for s in (before, after)):
        problems.append("not established: canonical was ready around the read")
    reason = ((body.get("error") or {}).get("details") or [{}])[0].get("reason")
    if (code, reason) != (404, "CANONICAL_NOT_READY"):
        problems.append(f"answered {code} {reason}, not 404 CANONICAL_NOT_READY")
    return problems


# #625, #630: an owner's worker stopped and taken over (docs/validation/510/DESIGN.md §10, §11)


def _spec(documents: int, stop: str, end: str = "kill", beats: bool = True) -> dict:
    """One restart scenario: its Documents; where the old process stops (before its `confirm`,
    after a `write` answer `written`, after its second "still working", in its store's first
    `read`, or `writing`: in the store write after a `write` answer, which lands LAND_S later);
    how it ends (`kill`; `term`, a SIGTERM its entry point does not handle; `shutdown`, one it
    does; `shutdown-kill`, the same and SIGKILL GRACE_S later; `mute`, its heartbeats stop and
    it lives); and whether its steps' heartbeat timeout is short (BEAT_S) or their own timeout,
    as an owner with no heartbeat. `limit` is what ends the offer in hand at the stop."""
    limit = "write_window_s" if stop in ("written", "writing") else "wait_s"
    return {"documents": documents, "stop": stop, "limit": limit, "end": end, "beats": beats}


RESTARTS = {
    "19": _spec(1, "confirm"),
    "20": _spec(1, "written"),
    "21": _spec(4, "working"),
    "22": _spec(4, "written"),
    # #625's four, as an owner with no heartbeat and a retry a second later (§10)
    "23": _spec(1, "confirm", beats=False),
    "24": _spec(1, "written", beats=False),
    "25": _spec(4, "working", beats=False),
    "26": _spec(4, "written", beats=False),
    "27": _spec(1, "confirm", "term"),
    "28": _spec(4, "working", "term"),
    "29": _spec(1, "confirm", "shutdown"),
    "30": _spec(4, "working", "shutdown"),
    "31": _spec(1, "read", "shutdown-kill"),
    "32": _spec(4, "read", "shutdown-kill"),
    "33": _spec(1, "confirm", "shutdown", beats=False),
    "34": _spec(4, "working", "shutdown", beats=False),
    "35": _spec(1, "writing", "mute"),
}
BEAT_S = 10  # the heartbeat timeout a scenario with `beats` gives its workflow
STEP_S = 300  # and its activity timeout: far from the heartbeat timeout and any registered value
WINDOW_MARGIN_S = 10  # the examples' retry interval is the registered write window and this
GRACE_S = 10  # `shutdown-kill`: SIGKILL this long after SIGTERM, as a pod's grace period ending
LAND_S = 30  # `writing`: the old store write lands this long after it began
AGAIN_MARGIN_S = 8  # a retry due this long before the platform's next offer comes first
EXITS = {"kill": -9, "term": -15, "shutdown": 0, "shutdown-kill": -9, "mute": -9}
STEP_MARGIN_S = 20  # the retry's confirm comes this long after the write window ended (§10.4)
STEP_AFTER_RETAKE_S = 50  # 21, 22: past the limit, the retry interval and that margin
RACE_S = 10  # scenario 19: a retry this close to the wait's end could come on either side
LEAST_WAIT_S = 45  # 21, 22: the retry lands between the second take and its due time
# shortcut: one bound for the driver's poll, scale `poll` with `step` to run a long wait_s
MOST_BATCH_STEP_S = 300  # 21, 22: about 3070 of the example's 4000 history events (§10.13)


def restart_step(key: str, registered: dict) -> tuple[float, bool, list[str]]:
    """The activity timeout scenario `key` gives its workflow, from the projection's registered
    values, whether its row is expected to show a stall, and why those values cannot establish
    the scenario (§10.4, §10.6)."""
    wait_s, window = registered["wait_s"], registered["write_window_s"]
    problems = _one_silence_allowed(registered)
    spec = RESTARTS[key]
    if spec["documents"] == 1:
        step = window + STEP_MARGIN_S
        if spec["stop"] == "confirm" and abs(step + 1 - wait_s) < RACE_S:
            step = wait_s + STEP_MARGIN_S
        return step, spec["stop"] == "written" or step + 1 > wait_s, problems
    if wait_s < LEAST_WAIT_S:
        problems.append(
            f"not established: wait_s is {wait_s} s, below the {LEAST_WAIT_S} s that put the retry"
            " between the second take and its due time"
        )
    if spec["stop"] == "working" and window >= wait_s + RETRY_S:  # #625's demand of `step`
        problems.append(
            f"not established: write_window_s is {window} s, not below wait_s + {RETRY_S} ="
            f" {wait_s + RETRY_S} s: the activity timeout would not cover the write window"
        )
    step = (wait_s if spec["stop"] == "working" else window) + STEP_AFTER_RETAKE_S
    if step > MOST_BATCH_STEP_S:
        problems.append(
            f"not established: the activity timeout would be {step} s, above {MOST_BATCH_STEP_S}"
            " s: taking every half second, the workflow's history could reach the example's"
            " `events` first, and from then it takes removals only and continues as new, so the"
            " second take or the same run id could not be shown"
        )
    return step, True, problems


def _one_silence_allowed(registered: dict) -> list[str]:
    """Why a projection's registered values cannot establish a restart: a stop is one silent
    delivery, and the record must survive it."""
    most = registered.get("max_failed_reports")
    if not most or most < 2:
        return [
            f"not established: max_failed_reports is {most}: the first silent delivery would stop"
            " the record"
        ]
    return []


def plan(key: str, registered: dict) -> dict:
    """What scenario `key` gives its workflow (`step`, `beat`, `retry_after`, seconds), what its
    row is expected to show (`stall`) and how often each Document is taken (`takes`), from the
    projection's registered values, and why those values cannot establish it (`problems`).
    The scenarios with no heartbeat that are killed are #625's (`restart_step`): the retry is a
    second after the activity timeout. The others retry as the examples do, a write window and
    WINDOW_MARGIN_S after the attempt ended: BEAT_S after the last heartbeat of a worker that
    died, at once when it shut down. Their retry comes before the platform's next offer, or the
    scenario is not established (§11.8)."""
    spec = RESTARTS[key]
    batch = spec["documents"] > 1
    if spec["end"] == "kill" and not spec["beats"]:
        step, stall, problems = restart_step(key, registered)
        takes = 2 if batch else 1
        return dict(step=step, beat=step, retry_after=1.0, stall=stall, takes=takes) | {
            "problems": problems
        }
    limit, window = registered[spec["limit"]], registered["write_window_s"]
    problems = _one_silence_allowed(registered)
    retry_after = window + WINDOW_MARGIN_S
    beat = BEAT_S if spec["beats"] else STEP_S
    died = spec["end"] in ("kill", "term", "mute")  # noticed by its heartbeat, not told
    due = retry_after + (beat if died else 0)  # the retry, after the call that set the limit
    if abs(due - limit) < RACE_S:
        problems.append(
            f"not established: the retry is due about {due} s after the call that set the"
            f" {spec['limit']} of {limit} s: within {RACE_S} s, either could come first"
        )
    stall = due > limit
    if batch and due > limit + RETRY_S - AGAIN_MARGIN_S:
        problems.append(
            f"not established: the retry is due about {due} s after the call that set the"
            f" {spec['limit']}, not {AGAIN_MARGIN_S} s before the platform offers again at"
            f" {limit + RETRY_S} s"
        )
    if batch and due > MOST_BATCH_STEP_S:
        problems.append(
            f"not established: the retry is due after {due} s, above {MOST_BATCH_STEP_S} s:"
            " taking every half second, the workflow's history could reach the example's"
            " `events` first, and from then it continues as new, so the same run id could not"
            " be shown"
        )
    if spec["end"] == "mute" and not BEAT_S + 10 < LAND_S < window - KILL_MARGIN_S:
        problems.append(
            f"not established: the old write lands after {LAND_S} s, not between the heartbeat"
            f" timeout's end and the end of the write window of {window} s"
        )
    return dict(step=STEP_S, beat=beat, retry_after=retry_after, stall=stall, takes=1) | {
        "problems": problems
    }


def idle(owed: dict[str, int]) -> list[str]:
    """Nothing is owed to the projection before a restart scenario submits: a `take` cannot
    choose a Resource, so anything owed would be taken by the scenario's owner (§10.2)."""
    left = {kind: count for kind, count in owed.items() if count}
    return [f"not established: the projection owes {left} before the scenario"] if left else []


COUNTERS = {  # the name here: the metric, and the label a sample must carry
    "offers": ("kp_handoff_offers_total", {}),
    "write_answers": ("kp_handoff_answers_total", {"answer": "write"}),
    "expired": ("kp_handoff_offers_expired_total", {}),
    "stops": ("kp_handoff_stops_total", {}),
}


def counters(text: str, projection: str) -> dict[str, float]:
    """`projection`'s handoff counters in the api's metrics `text`: a series never made is 0,
    a counter whose family the text does not hold raises ValueError."""
    families = list(text_string_to_metric_families(text))
    for metric, _ in COUNTERS.values():
        if metric.removesuffix("_total") not in {family.name for family in families}:
            raise ValueError(f"the metrics text has no {metric}")
    samples = [s for family in families for s in family.samples]
    return {
        name: sum(
            s.value
            for s in samples
            if s.name == metric and s.labels.items() >= ({"projection": projection} | more).items()
        )
        for name, (metric, more) in COUNTERS.items()
    }


STOP_AT = 2  # scenario 21: the owner stops once it reported this many Documents generated
KILL_MARGIN_S = 10  # the kill comes this long before the offer or the window ends, or sooner
DONE_SLACK_S = 16  # the retry's done: its interval, the work again, a sticky queue's wait (§10.7)
STALL_SLACK_S = 5  # a stall is shown within this of its limit's end
SERVED_SLACK_S = 1.5  # a row shows served within a poll (0.5 s) and a second of its done (§5.5)
RETRY_SLACK_S = 6  # attempt 2's first call, past the activity timeout
EXIT_S = 5  # a worker told to stop, with nothing left in a thread, has exited within this
TAKEOVER_S = 30  # the new process is up within this
# a restarted owner's row and whether it carries the stall, in the order it may show them
LOOKS: list[tuple[str | None, bool]] = [("waiting", False), ("waiting", True), ("served", False)]


def _named(line: dict, uids: set[str]) -> bool:
    return bool(uids & set(line["uids"]))


def _did(lines: list[dict], uids: set[str]) -> list[dict]:
    """What was done to the Documents, in order: a take as answered, any other call as sent."""
    return [
        x
        for x in lines
        if _named(x, uids) and x["at"] == ("answer" if x["op"] == "take" else "call")
    ]


def _answered(lines: list[dict], op: str, uids: set[str]) -> list[dict]:
    return [x for x in lines if (x["at"], x["op"]) == ("answer", op) and _named(x, uids)]


def _by(line: dict) -> tuple[str | None, int | None]:
    made = line.get("activity") or {}
    return made.get("id"), made.get("attempt")


def _look(look: tuple) -> str:
    return f"{look[0]} with PROGRESS_STALLED" if look[1] else look[0]


def _generating(mine: dict, done: int, total: int) -> bool:
    details = mine.get("details") or {}
    progress = details.get("progress") or {}
    shown = (
        details.get("stage"),
        progress.get("done"),
        progress.get("total"),
        progress.get("unit"),
    )
    return shown == ("generate", done, total, "documents")


def _moments(key: str, run: dict) -> dict:
    """A restart's turns on the driver's clock, None for one that never came: `taken`, the
    first take; `base`, the last call that set the offer's limit (the take; for a stop while
    generating the last "still working"; after a `write` answer, that confirm); `started`,
    when the stopped activity started, and `began`, the same as Temporal dated it; `again`,
    the second take; `retry`, attempt 2's lines; and `retried_after`, attempt 2's start after
    attempt 1's, both as Temporal dated them."""
    uids = set(run["uids"])
    old = [x for x in run["lines"] if x["process"] == "old"]
    new = [x for x in run["lines"] if x["process"] == "new"]
    gate = next((x for x in old if x["at"] == "gate"), None)
    setting = {"confirm": "take", "read": "take", "working": "working"}.get(
        RESTARTS[key]["stop"], "confirm"
    )
    job, started, began = None, None, None
    if gate and gate.get("activity"):  # its start by Temporal's clock, read off the child's
        job, began = gate["activity"]["id"], gate["activity"]["started"]
        started = gate["seen"] - (gate["t"] - began)
    return {
        "old": old,
        "new": new,
        "gate": gate,
        "job": job,
        "started": started,
        "began": began,
        "taken": next((x["seen"] for x in _answered(old, "take", uids)), None),
        "base": next((x["seen"] for x in reversed(_answered(old, setting, uids))), None),
        "again": next((x["seen"] for x in _answered(new, "take", uids)), None),
        "retry": (retry := [x for x in new if job is not None and _by(x) == (job, 2)]),
        "retried_after": retry[0]["activity"]["started"] - began if retry else None,
    }


def _bracket(key: str, run: dict, m: dict) -> list[str]:
    """Why the stop is not shown to fall where scenario `key` wants it, and to be the stop it
    wants (§10.3, §11.7)."""
    spec, uids = RESTARTS[key], set(run["uids"])
    n, old, gate = spec["documents"], m["old"], m["gate"]
    stop, end = spec["stop"], spec["end"]
    confirmed_first = stop in ("written", "writing")
    if gate is None:
        return ["the old process never printed its gate line"]
    at = old.index(gate)
    problems = []
    did = [
        (x["op"], len(x["uids"]), (x.get("progress") or {}).get("done"))
        for x in _did(old[:at], uids)
    ]
    reports = {"working": STOP_AT + 1, "written": n}.get(stop, 0) if n > 1 else 0
    want = [("take", n, None)]
    want += [("working", n, k) for k in range(reports)]
    want += [("confirm", n, None)] if confirmed_first else []
    if did != want:
        problems.append(f"before its stop the old process did {did}, expected {want}")
    if confirmed_first:
        answers = [a for x in _answered(old[:at], "confirm", uids) for a in x["answers"]]
        if answers != ["write"] * n:
            problems.append(f"the confirm before the stop was answered {answers}, not {n} write")
    if late := [x["op"] for x in old[at + 1 :] if _named(x, uids)]:
        problems.append(f"the old process went on after its stop: {late}")
    if run["exit_code"] != EXITS[end]:
        how = {-9: "by SIGKILL (-9)", -15: "by SIGTERM (-15)", 0: "of itself (0)"}[EXITS[end]]
        problems.append(f"the old process exited {run['exit_code']}, not {how}")
    limit = run["registered"][spec["limit"]]
    if m["base"] is None or not 0 <= run["killed"] - m["base"] < limit - KILL_MARGIN_S:
        after = None if m["base"] is None else round(run["killed"] - m["base"], 2)
        problems.append(
            f"the kill came {after} s after the call that set the {spec['limit']} of {limit} s,"
            f" not within it less {KILL_MARGIN_S} s"
        )
    for when in ("before", "after"):
        for request, status in run[when]:
            mine = row(request, run["writer"])
            error = mine.get("error")
            if (
                _step(request) != ("processing", "projections")
                or mine.get("state") != "waiting"
                or not mine.get("taken_at")
                or error
                or status["readiness"] == "ready"
            ):
                shown = f" with {error.get('reason')}" if error else ""
                taken = "" if mine.get("taken_at") else ", not taken"
                problems.append(
                    f"{when} the kill the request was {_name(_step(request))}, the row"
                    f" {mine.get('state')}{shown}{taken}, the Document {status['readiness']}"
                )
            elif stop == "working" and not _generating(mine, STOP_AT, n):
                problems.append(
                    f"{when} the kill the row's details were {mine.get('details')}, not generate"
                    f" {STOP_AT}/{n} documents"
                )
    killed = [
        (p["state"], p["attempt"], p.get("failure")) for p in run["pending"] if p["id"] == m["job"]
    ]
    expected = {  # a worker that died is not known to have: its attempt still shows as running
        "shutdown": ("SCHEDULED", 2, "WorkerShutdown"),
        "shutdown-kill": ("SCHEDULED", 2, "WorkerShutdown"),
        "mute": ("SCHEDULED", 2, "HEARTBEAT"),
    }.get(end, ("STARTED", 1, None))
    if killed != [expected]:
        problems.append(f"Temporal showed the stopped activity as {killed}, not {expected}")
    if any((p["type"], p["state"]) == ("take", "STARTED") for p in run["pending"]):
        problems.append(
            "a take was running when the process was killed: the main loop waits out its timeout"
        )
    if confirmed_first and run["counters"]:
        let = run["counters"][1]["write_answers"] - run["counters"][0]["write_answers"]
        if let != n:
            problems.append(f"the platform counted {let:g} write answers before the kill, not {n}")
    confirmed = next(
        (x["seen"] for x in m["retry"] if (x["at"], x["op"]) == ("answer", "confirm")), None
    )
    since = None if confirmed is None or m["base"] is None else confirmed - m["base"]
    if confirmed_first and since is not None and since <= limit:
        problems.append(
            f"the retry's confirm came {since:.1f} s after the first, inside the write window of"
            f" {limit} s"
        )
    wait_s = run["registered"]["wait_s"]
    if None not in (confirmed, m["again"]):
        if not m["again"] < confirmed < m["again"] + wait_s:
            problems.append(
                f"the retry's confirm came {confirmed - m['again']:.1f} s after the second take,"
                f" not after it and within its wait of {wait_s} s"
            )
    return problems


def _row_shown(key: str, run: dict, samples: list[tuple[float, dict, dict]], m: dict) -> list[str]:
    """One Document of a restart as the Source was shown it (§10.5): scenario 5's path, each
    readiness agreeing with its serving, the request without an error, and the restarted
    owner's row waiting, then stalled from the limit's end, then served, with the take times
    and details the scenario expects."""
    spec, writer, base = RESTARTS[key], run["writer"], m["base"]
    n, limit = spec["documents"], run["registered"][spec["limit"]]
    problems = [p for _, _, s in samples for p in agrees(s)][:1]
    problems += path([(r, s) for _, r, s in samples])
    if any(r.get("error") for _, r, _ in samples if r.get("phase") == "projections"):
        problems.append("the request carried an error while waiting for projections")
    rows = [(t, mine) for t, r, _ in samples if (mine := row(r, writer))]
    reached = 0
    for _, mine in rows:
        state, error = mine.get("state"), mine.get("error")
        look = (state, _stall(error))
        if look not in LOOKS or (error and not _stall(error)):
            # nobody reports `failed` here: one shown means the timing went off (§10.5)
            carried = ""
            if error:
                other = "" if _stall(error) else ", which is not spec §7.2's stall"
                carried = f" with {error.get('reason')}{other}"
            problems.append(f"row {writer} showed {state}{carried}")
            break
        if LOOKS.index(look) < reached:
            problems.append(f"row {writer} went back from {_look(LOOKS[reached])} to {_look(look)}")
            break
        reached = LOOKS.index(look)
    waiting = [(t, mine) for t, mine in rows if mine.get("state") == "waiting"]
    takes = list(dict.fromkeys(mine["taken_at"] for _, mine in waiting if mine.get("taken_at")))
    if len(takes) != run["takes"]:
        problems.append(
            f"row {writer} showed {len(takes)} take times while waiting, expected {run['takes']}"
        )
    stalls = [(t, mine) for t, mine in waiting if _stall(mine.get("error"))]
    if spec["stop"] == "working" and base is not None:
        # until the limit, or the retry when it comes first: its reports move the progress
        until = min([base + limit - 1] + [x["seen"] - 0.5 for x in m["retry"][:1]])
        within = [mine for t, mine in waiting if base + 1 <= t < until]
        if not within or not all(_generating(mine, STOP_AT, n) for mine in within):
            problems.append(
                f"within the wait after the last still-working, row {writer} did not show"
                f" generate {STOP_AT}/{n} documents throughout"
            )
    if not run["stall_expected"]:
        if stalls:
            problems.append(
                f"row {writer} showed PROGRESS_STALLED, though the retry was due before the wait"
                " ended"
            )
        return problems
    if not stalls:
        return [*problems, f"no sample showed row {writer} waiting with PROGRESS_STALLED"]
    if base is not None and stalls[0][0] < base + limit - 1:
        problems.append(
            f"PROGRESS_STALLED shown {stalls[0][0] - base:.2f} s after the call that set the"
            f" {spec['limit']}, before its {limit} s"
        )
    if base is not None and stalls[0][0] > base + limit + STALL_SLACK_S:
        problems.append(
            f"row {writer} first showed PROGRESS_STALLED {stalls[0][0] - base:.2f} s after the"
            f" call that set the {spec['limit']}, more than {STALL_SLACK_S} s past its {limit} s"
        )
    occurred = list(dict.fromkeys(mine["error"]["occurred_at"] for _, mine in stalls))
    if len(occurred) != 1:
        problems.append(
            f"the stall carried {len(occurred)} times of occurrence: one silence has one deadline"
        )
    # the deadline that passed (spec §7.2) is the limit after the call `lead` past the take
    lead = 0.0 if None in (base, m["taken"]) else base - m["taken"]
    slack = 1 if n == 1 else 2
    low, high = (
        (limit, limit + lead + 2)
        if spec["limit"] == "write_window_s"
        else (
            limit + lead - slack,
            limit + lead + slack,
        )
    )
    gaps = [
        seconds(mine["error"]["occurred_at"], mine["taken_at"])
        for _, mine in stalls
        if mine.get("taken_at")
    ]
    first = sorted({round(g, 2) for g in gaps if g > 0})  # beside the first take
    if not first or not all(low <= g <= high for g in first):
        problems.append(
            f"the stall is dated {first} s after the take, expected {low:.1f} to {high:.1f} s"
        )
    if len(takes) == 2:
        if seconds(takes[1], occurred[0]) <= 0:
            problems.append(f"row {writer}'s second take time is not after the stall's deadline")
        kept = [
            mine["details"]
            for _, mine in waiting
            if mine.get("taken_at") == takes[1] and mine.get("details")
        ]
        if kept:
            problems.append(
                f"row {writer} showed details {kept[0]} after the second take: a take starts"
                " with none"
            )
    return problems


def _owner_side(key: str, run: dict, m: dict) -> list[str]:
    """What the owner did after the kill and what its store holds (§10.5): one write let
    through, to attempt 2 of the killed activity, and one `done` for all; nothing reported
    failed or refused; each Document stored once, by the new process, at the current
    revision; the batch published once, on pages that hold each Document once; and the same
    workflow execution completed."""
    uids, new, job = set(run["uids"]), m["new"], m["job"]
    n, problems = len(uids), []
    lived = RESTARTS[key]["end"] == "mute"  # the old process's write lands: the retry finds it
    confirms = _answered(new, "confirm", uids)
    writes = [x for x in confirms if "write" in x["answers"]]
    if len(writes) != 1:
        problems.append(f"{len(writes)} confirms were answered write after the kill, expected 1")
    for x in writes[:1]:
        if _by(x) != (job, 2):
            problems.append(
                f"the confirm answered write came from activity {_by(x)[0]} attempt {_by(x)[1]},"
                f" not attempt 2 of {job}"
            )
        if set(x["uids"]) != uids or set(x["answers"]) != {"write"}:
            problems.append(
                f"the retry's confirm carried {len(x['uids'])} Documents and was answered"
                f" {x['answers']}"
            )
    dones = [x for x in _did(new, uids) if x["op"] == "done"]
    if [set(x["uids"]) for x in dones] != [uids] or _by(dones[0]) != (job, 2):
        carried = [len(x["uids"]) for x in dones]
        problems.append(
            f"done calls after the kill carried {carried} Documents, expected one of all {n} from"
            " the retry"
            if carried
            else "done calls after the kill carried [] Documents, expected one of all"
        )
    if refused := [r for x in _answered(new, "done", uids) for r in x["refused"]]:
        problems.append(f"a done was refused: {refused}")
    if failed := [x.get("reason") for x in _did(new, uids) if x["op"] == "failed"]:
        problems.append(f"the owner reported failed: {failed[0]}")
    others = [x for x in confirms if x not in writes]
    if run["takes"] == 1 and others:
        problems.append(f"a second confirm after the kill was answered {others[0]['answers']}")
    if run["takes"] == 2:
        second = [(len(x["uids"]), x["answers"]) for x in others]
        if second != [(n, ["done"] * n)] or _by(others[0])[0] == job:
            problems.append(
                f"the second generation's confirm: {second}, expected one answered done for all {n}"
            )
    store = run["store"]
    if store is None:
        problems.append("the store file was never written")
    else:
        held = {e["uid"]: e for e in store["entries"]}
        if set(held) != uids:
            problems.append(f"the store holds {sorted(held)}, not the scenario's {n} Documents")
        if stale := sorted(
            u for u in uids & set(held) if held[u]["canonical_revision_id"] != run["canonical"][u]
        ):
            problems.append(f"the store does not hold the current Canonical Revision of {stale}")
        written = sorted(u for w in store["writes"] for u in w["uids"])
        if written != sorted(uids):
            problems.append(f"the store was written for {written}, expected each Document once")
        writer = "old" if lived else "new"
        if any(w["by"] != writer for w in store["writes"]):
            problems.append(f"the {'new' if lived else 'old'} process wrote the store")
        if lived:
            problems += _outlived(run, m, confirms)
        if n > 1:
            if len(store["writes"]) != 1:
                problems.append(
                    f"the batch was published in {len(store['writes'])} writes, not one"
                )
            pages = {p["name"]: p["text"] for p in store["pages"]}
            for uid in sorted(uids & set(held)):
                word = run["words"][uid]
                on_page, own = pages.get("full", "").count(word), held[uid]["text"].count(word)
                if on_page != own or not own:  # the Document's text is on the page, once
                    problems.append(
                        f"the full page mentions {uid}'s word {on_page} times, its own entry"
                        f" {own} times"
                    )
            if (rows := len(pages.get("overview", "").splitlines())) != n:
                problems.append(f"the overview page has {rows} lines, not one per Document")
    flow = run["workflow"]
    if flow["status"] != "COMPLETED":
        problems.append(f"the workflow is {flow['status']}, not COMPLETED")
    if flow["ended"] != flow["started"]:
        problems.append(
            f"the workflow ended as run {flow['ended']}, not the {flow['started']} that was started"
        )
    return problems


def _outlived(run: dict, m: dict, confirms: list[dict]) -> list[str]:
    """Scenario 35 (§11.5, §11.10 H): Temporal gave the old attempt up while its store write
    was still on its way; the write landed after that, inside its own window, and the retry
    asked only after it had."""
    problems = []
    if run["store_before"] is None or run["store_before"]["writes"]:
        problems.append(
            "not established: the old write had landed when Temporal tried the step again"
        )
    landed = [w["at"] for w in (run["store"] or {}).get("writes", []) if w["by"] == "old"]
    asked = [x["t"] for x in confirms[:1]]
    opened = next(
        (x["t"] for x in _answered(m["old"], "confirm", set(run["uids"]))), None
    )  # by the child's clock, as the store's
    window = run["registered"]["write_window_s"]
    if landed and opened is not None and not 0 <= landed[0] - opened < window:
        problems.append(
            f"the old write landed {landed[0] - opened:.1f} s after its confirm, not inside its"
            f" window of {window} s"
        )
    if landed and asked and asked[0] <= landed[0]:
        problems.append("the retry's confirm came before the old attempt's write had landed")
    return problems


def _counted(key: str, run: dict) -> list[str]:
    """What one restart cost (§10.6): the deliveries of each Document, which are its takes
    (spec §7.4 Reports), no record stopped, nothing owed at the end, and the platform's own
    counters when the instance gives them."""
    spec, uids = RESTARTS[key], set(run["uids"])
    n, problems = spec["documents"], []
    taken = [u for x in _answered(run["lines"], "take", uids) for u in x["uids"]]
    takes = [taken.count(u) for u in run["uids"]]
    if takes != [run["takes"]] * n:
        problems.append(
            f"each Document was taken {takes} times, expected {run['takes']}: a delivery is a"
            " take (spec §7.4 Reports)"
        )
    before, after = run["stopped"]
    if before != after:
        problems.append(f"the projection's stopped records went from {before} to {after}")
    if left := {kind: count for kind, count in run["owed"].items() if count}:
        problems.append(f"the projection owes {left} at the end")
    if run["counters"]:
        first, _, last = run["counters"]
        expired = n if run["stall_expected"] else 0
        for name, cost in {"offers": n * run["takes"], "expired": expired, "stops": 0}.items():
            if (got := last[name] - first[name]) != cost:
                problems.append(
                    f"the platform counted {got:g} {name} over the scenario, expected {cost}"
                )
    return problems


def _recovery(key: str, run: dict, samples: dict[str, list], m: dict) -> tuple[dict, list[str]]:
    """The times of §10.7 and §11.7 in seconds on the driver's clock, each with the range it
    must fall in, and the settings in force. The retry is due `retry_after` after the attempt
    ended: for a worker that shut down, at the stop; for one that died, at the activity timeout
    or, when it comes first, `beat` after the last heartbeat Temporal got."""
    spec, uids, killed, step = RESTARTS[key], run["uids"], run["killed"], run["step_s"]
    registered, writer = run["registered"], run["writer"]
    limit = registered[spec["limit"]]
    beat, wait, end = run["beat_s"], run["retry_after_s"], spec["end"]
    told = end in ("shutdown", "shutdown-kill")
    heartbeats = [p.get("heartbeat") for p in run["pending"] if p["id"] == m["job"]]
    heard = None  # the last heartbeat, after the activity's start, both as Temporal dated them
    if heartbeats and heartbeats[0] is not None:
        heard = heartbeats[0] - m["began"]
    ended = step if heard is None else min(step, heard + beat)  # the attempt, after its start

    def shown(found) -> list[float | None]:  # per Document, when a sample first showed it
        return [
            next((t for t, r, _ in samples.get(u, []) if found(row(r, writer))), None) for u in uids
        ]

    def since(t: float | None, start: float | None = killed) -> float | None:
        return None if t is None or start is None else round(t - start, 2)

    def span(low: float | None, more: float, less: float = 0) -> tuple[float | None, float | None]:
        return (None, None) if low is None else (low - less, low + more)

    served = shown(lambda mine: mine.get("state") == "served")
    stalled = shown(lambda mine: _stall(mine.get("error")))
    served, stalled = [t for t in served if t is not None], [t for t in stalled if t is not None]
    done = next((x["seen"] for x in _answered(m["new"], "done", set(uids))), None)
    retry = m["retry"][0]["seen"] if m["retry"] else None
    if told:
        to_retry = wait - 1.0
    else:  # what is left to the retry, less the second §10 took it to come
        to_retry = None if m["started"] is None else ended + wait - 1 - (killed - m["started"])
    second_began = None  # attempt 2's start on the driver's clock
    if None not in (m["started"], m["retried_after"]):
        second_began = m["started"] + m["retried_after"]
    lags = [lag for t in served if (lag := since(t, done)) is not None]  # each Document's row
    every = len(lags) == len(uids)
    times: dict = {
        "stop_to_served_s": since(max(served) if len(served) == len(uids) else None),
        "served_after_done_s": max(lags) if every else None,
        "stop_to_done_s": since(done),
        "stall_shown_s": None,
        "retry_after_start_s": m["retried_after"] and round(m["retried_after"], 2),
        "takeover_s": since(next((x["seen"] for x in m["new"]), None)),
    }
    up = TAKEOVER_S + (LAND_S if end == "mute" else 0)  # it starts once the old write landed
    ranges = {"stop_to_done_s": span(to_retry, DONE_SLACK_S), "takeover_s": (0, up)}
    if told:
        times["retry_after_stop_s"] = since(second_began)
        ranges["retry_after_stop_s"] = (wait - 0.5, wait + RETRY_SLACK_S)
    else:
        ranges["retry_after_start_s"] = (ended + wait - 1, ended + wait - 1 + RETRY_SLACK_S)
    if spec["beats"] and not told:
        times["last_heartbeat_after_start_s"] = None if heard is None else round(heard, 2)
        ranges["last_heartbeat_after_start_s"] = (0, step - beat)
    if end == "shutdown":
        times["exit_after_stop_s"] = since(run["exited"])
        ranges["exit_after_stop_s"] = (0, EXIT_S)
    if run["stall_expected"]:
        times["stall_shown_s"] = since(min(stalled) if len(stalled) == len(uids) else None)
        ranges["stall_shown_s"] = span(
            since(None if m["base"] is None else m["base"] + limit), STALL_SLACK_S, 1
        )
    if run["takes"] == 2:
        times["offered_again_s"] = since(m["again"], m["base"])
        ranges["offered_again_s"] = (limit + RETRY_S - 1, limit + RETRY_S + REOFFER_SLACK_S)
        times["second_take_after_stop_s"] = since(m["again"])
        times["retry_after_stop_s"] = since(retry)
        if None not in (m["again"], retry):
            times["first"] = "the second take" if m["again"] < retry else "Temporal's retry"
    problems = [
        f"served_after_done_s is {lag if lag is None else f'{lag:.2f}'}, not within -1.0 to"
        f" {SERVED_SLACK_S} s"
        for lag in (lags if every else [None])
        if lag is None or not -1 <= lag <= SERVED_SLACK_S
    ]
    for name, (low, high) in ranges.items():
        if times[name] is None or low is None or not low <= times[name] <= high:
            wanted = "its range" if low is None else f"{low:.1f} to {high:.1f} s"
            shown_time = times[name] if times[name] is None else f"{times[name]:.2f}"
            problems.append(f"{name} is {shown_time}, not within {wanted}")
    if spec["beats"] and not told and m["retried_after"] is not None:
        if m["retried_after"] > step / 2:  # what the heartbeat is for (§11.7)
            problems.append(
                f"the retry started {m['retried_after']:.1f} s after the attempt, not well before"
                f" the activity timeout of {step} s"
            )
    settings = {k: registered.get(k) for k in ("wait_s", "write_window_s", "max_failed_reports")}
    given = {"step_s": step, "beat_s": beat, "retry_after_s": wait}
    return times | settings | given, problems


def restarted(
    key: str, run: dict, samples: dict[str, list[tuple[float, dict, dict]]]
) -> tuple[list[str], dict, list[str]]:
    """Scenarios 19 to 35 (DESIGN.md §10, §11): `run` is what the driver recorded of one
    restart, the two owner processes' lines among it, with `killed` the moment of the stop
    whatever the stop was; `samples` is what the Source was shown of each Document, as (time,
    request, status). Returns the problems, those of a stop not shown to fall where the
    scenario wants it starting "not established"; the recovery times with the settings in
    force; and what this instance could not establish, as notes."""
    m = _moments(key, run)
    problems = [f"not established: {p}" for p in _bracket(key, run, m)]
    for uid in run["uids"]:
        problems += _row_shown(key, run, samples.get(uid, []), m)
    problems += _owner_side(key, run, m) + _counted(key, run)
    times, off = _recovery(key, run, samples, m)
    notes = []
    if run["counters"] is None:
        notes.append(
            "not compared on this instance: the handoff counters (the config names no metrics_url)"
        )
    registered = run["registered"]
    ends = RESTARTS[key]["limit"] == "write_window_s"
    if ends and registered["wait_s"] == registered["write_window_s"]:
        notes.append(
            "not established on this instance: which limit ended the offer (wait_s equals"
            f" write_window_s, {registered['wait_s']} s)"
        )
    return list(dict.fromkeys(problems + off)), times, notes


# #638: canonical processing failed (docs/validation/510/DESIGN.md §12)

# spec §7.2's sentence, copied rather than read from kp_admission.shown: the check stays independent
PLATFORM_FAILURE = "Processing failed for a platform reason; the platform owner is alerted."
FIXED = (PLATFORM_FAILURE, STALL["message"])  # the platform's fixed sentences (spec §7.2)
CANONICAL_DOMAIN = "kp-canonicalization"  # Source API §7's example
FAILED_PATH = [("queued", None), ("processing", "canonical"), ("failed", None)]
INTERNAL = ("://", "s3:", "127.0.0.1", "documents/", "requests/", "Traceback")
RERUN_FIRST_S = 600  # Source API §6.2: a retryable platform failure is rerun from 10 minutes on
RERUN_SLACK_S = 30  # past the scan's period: the scan's run and the request it opens


def error_shown(error: dict | None, expect: dict, secrets: list[str]) -> list[str]:
    """F2: the request's error is the expected `reason`, `cause` and `retryable`, from canonical
    processing, with the metadata keys and values `expect` names; its message is the platform's
    fixed sentence when the cause is not `source`, else the reporter's, and holds no internal
    text, none of `secrets` (object keys) included."""
    if not error:
        return ["the request has no error"]
    problems = []
    metadata = error.get("metadata") or {}
    for name, shown, wanted in (
        ("reason", error.get("reason"), expect["reason"]),
        ("retryable", error.get("retryable"), expect["retryable"]),
        ("metadata.cause", metadata.get("cause"), expect["cause"]),
    ):
        if shown != wanted:
            problems.append(f"{name} is {shown}, not {wanted}")
    if error.get("domain") != CANONICAL_DOMAIN:
        problems.append(f"domain is {error.get('domain')}, not {CANONICAL_DOMAIN}")
    problems += [f"metadata has no {k}" for k in expect["keys"] if not metadata.get(k)]
    problems += [
        f"metadata.{k} is {metadata.get(k)}, not {v}"
        for k, v in expect.get("values", {}).items()
        if metadata.get(k) != v
    ]
    message = error.get("message") or ""
    if expect["cause"] != "source" and message != PLATFORM_FAILURE:
        problems.append("message is not the fixed platform sentence")
    elif expect["cause"] == "source" and not message:
        problems.append("message is empty")
    elif expect["cause"] == "source" and message in FIXED:
        problems.append("a source failure shows a platform sentence")
    if any(x in message for x in [*INTERNAL, *secrets]):
        problems.append(f"message holds internal text: {message!r}")
    return problems


def failed_path(requests: list[dict]) -> list[str]:
    """F1: a request read from finalization on only moves forward through queued, canonical and
    failed, and ends failed with no phase, a terminal_at and no projection rows."""
    if not requests:
        return ["no sample"]
    problems = []
    seen: list[tuple[str, str | None]] = []
    for request in requests:
        step = _step(request)
        if step not in FAILED_PATH:
            problems.append(f"the request reached {_name(step)}")
        elif seen and FAILED_PATH.index(step) < FAILED_PATH.index(seen[-1]):
            problems.append(f"request went back: {_name(seen[-1])} -> {_name(step)}")
        else:
            seen.append(step)
    last = requests[-1]
    if last["state"] != "failed":
        problems.append(f"ended {last['state']}, not failed")
    elif last.get("phase") is not None:
        problems.append(f"ended failed/{last['phase']}")
    if not last.get("terminal_at"):
        problems.append("terminal_at is empty")
    if last.get("projections"):
        problems.append("projections is not empty")
    return list(dict.fromkeys(problems))


def item_follows(item: dict, request: dict) -> list[str]:
    """F3: the batch item shows its request's state (spec §5.4)."""
    problems = []
    if item.get("status") != request["state"]:
        problems.append(f"the batch item is {item.get('status')}, not {request['state']}")
    if item.get("request_id") != request["request_id"]:
        problems.append(
            f"the batch item names {item.get('request_id')}, not {request['request_id']}"
        )
    return problems


def after_failure(
    status: dict, request: dict, version: str, before: dict | None, projections: list[str]
) -> list[str]:
    """F4: the Document's `latest` is the failed request, and what it serves is unchanged: with
    no earlier version (`before` None) nothing; else the Canonical Revision of `before` and each
    of `projections`', now stale (spec §5.6, §7.1). A projection without a row fails."""
    problems = []
    latest = status["latest"] or {}
    if latest.get("request_id") != request["request_id"]:
        problems.append(f"latest names {latest.get('request_id')}, not {request['request_id']}")
    if latest.get("source_version") != version:
        problems.append(f"latest is version {latest.get('source_version')}, not {version}")
    if (latest.get("state"), latest.get("phase")) != ("failed", None):
        problems.append(f"latest is {latest.get('state')}/{latest.get('phase')}")
    if latest.get("error") != request["error"]:
        problems.append("latest.error differs from the request's")
    if before is None:
        readiness, row = "not_ready", ("not_ready", None)
        canonical = ("not_ready", None, None)
    else:
        old = before["canonical"]
        readiness, row = "ready_stale", ("stale", old["source_version"])
        canonical = ("stale", old["source_version"], old["canonical_revision_id"])
    if status["readiness"] != readiness:
        problems.append(f"readiness is {status['readiness']}, not {readiness}")
    shown = status["canonical"] or {}
    seen = (shown.get("state"), shown.get("source_version"), shown.get("canonical_revision_id"))
    if seen != canonical:
        problems.append(
            f"canonical is {seen[0]} at {seen[1]} ({seen[2]}),"
            f" not {canonical[0]} at {canonical[1]} ({canonical[2]})"
        )
    rows = {r["projection"]: r for r in status["serving"]}
    problems += [f"serving has no row for {n}" for n in projections if n not in rows]
    for r in rows.values():
        if (r["state"], r["source_version"]) != row:
            problems.append(
                f"serving {r['projection']} is {r['state']} at {r['source_version']},"
                f" not {row[0]} at {row[1]}"
            )
    return problems


def untouched(
    takes: list[float],
    finalized: float,
    hits: list[dict],
    earlier: str | None,
    holds: str | None,
    held: str | None,
) -> list[str]:
    """F5: no owner took the Document after the failed version's finalize, given the times of
    its `takes` and of the `finalized` answer on the driver's clock; the query's `hits` of it are
    all of the `earlier` Source Revision, none when there is none; the per-document owner's
    store `holds` what it `held` before."""
    problems = []
    if after := sum(t >= finalized for t in takes):
        problems.append(f"an owner took this Document {after} times after its finalize")
    revisions = sorted({h["source_revision_id"] for h in hits})
    if earlier is None and revisions:
        problems.append(f"the query finds a first version that failed: {revisions}")
    elif earlier is not None and not revisions:
        problems.append("the query no longer finds the earlier version")
    elif earlier is not None and revisions != [earlier]:
        problems.append(f"the query finds {', '.join(revisions)}, not {earlier}")
    if holds != held:
        problems.append(f"the per-document owner holds {holds}, not {held}")
    return problems


def rerun(old: dict, new: dict, status: dict, scan_s: float) -> list[str]:
    """Scenario 47: the platform's rerun of a retryable failure is the failed request's
    `retried_by` and the Document's `latest`, opened by the platform 10 minutes after the
    failure, within one scan period and its slack (Source API §6.1, §6.2)."""
    problems = []
    if old.get("retried_by") != new["request_id"]:
        problems.append(f"the failed request's retried_by is {old.get('retried_by')}")
    if old["state"] != "failed":
        problems.append(f"the failed request is now {old['state']}")
    if new.get("initiator") == "source":
        problems.append("the rerun's initiator is source")
    named = (status["latest"] or {}).get("request_id")
    if named != new["request_id"]:
        problems.append(f"latest names {named}, not {new['request_id']}")
    gap = seconds(new["created_at"], old["terminal_at"])
    top = RERUN_FIRST_S + scan_s + RERUN_SLACK_S
    if not RERUN_FIRST_S <= gap <= top:
        problems.append(
            f"the rerun came {gap} s after the failure, not within {RERUN_FIRST_S} to {top:g} s"
        )
    return problems


def faulted(applied: int, least: int, marker: str) -> list[str]:
    """The positive control of a model fault: the stand-in applied `marker` `least` times or
    more, or the failure judged was not the one meant."""
    if applied >= least:
        return []
    return [f"not established: the stand-in applied {marker} {applied} times, not {least}+"]


def sent_anew(new: str, failed: str) -> list[str]:
    """Scenario 37: fixed files under the rejected source_version open a new request."""
    return [] if new != failed else [f"the fixed files were answered with {failed} again"]
