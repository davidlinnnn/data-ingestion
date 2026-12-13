"""#510: what the end-to-end flow's driver concludes from what a Source was shown. Pure: each
takes responses of `GET /v1/requests/{id}` and `GET /v1/documents/{id}/status` (admission spec
§5.5, §5.6) and returns the problems found, none when it passes."""

import hashlib
from datetime import datetime
from itertools import pairwise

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
    """Scenarios 13 and 14: a deletion made while the request is in canonical processing, or
    while `holder`'s write window is open (`before`, the request read just before). Every read
    after it shows the request `cancelled`; the Document shows no content while `deleting`; the
    deletion, held by `holder` meanwhile, completes with every row removed (Source API §8)."""
    problems = []
    # `queued` is not enough without a holder: nothing runs yet, so no processing is cut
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
