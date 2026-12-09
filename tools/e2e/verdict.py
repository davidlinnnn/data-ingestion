"""#510: what the end-to-end flow's driver concludes from what a Source was shown. Pure: each
takes responses of `GET /v1/requests/{id}` and `GET /v1/documents/{id}/status` (admission spec
§5.5, §5.6) and returns the problems found, none when it passes."""

REQUEST = [
    ("queued", None),
    ("processing", "canonical"),
    ("processing", "projections"),
    ("succeeded", None),
]
READINESS = ["not_ready", "canonical_ready", "partially_ready", "ready"]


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
