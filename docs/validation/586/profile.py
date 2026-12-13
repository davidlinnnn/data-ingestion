"""#586: per-stage time profile of the Documents in an export.py folder.

    uv run python docs/validation/586/profile.py RUN [--since T] [--until T] \\
        [--projection NAME] [--out DIR]
    uv run python docs/validation/586/profile.py --selftest

RUN holds db/*.csv, histories/<namespace>/ and logs/ as export.py writes them, and optionally
proxy-*.jsonl (proxy.py, on a machine of one's own only). It takes the process requests whose
batch was finalized in [--since, --until), and writes into --out (default RUN): profile.md (the
tables of the README), stages.csv, documents.csv, activities.csv and, with proxy logs,
model_calls.csv. A missing input, a succeeded request without its workflow history and a
--projection no handoff line names stop it with a message. Standard library only.

Clocks: a stage that starts on one clock and ends on another (the database's, Temporal's, the api
pod's node's) compares two; db/clock.json holds one reading of the database's against the export
machine's, reported and not applied. Every time here is UTC.
"""

import argparse
import csv
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

TABLES = ("request", "batch", "outbox", "canonical_revision", "document")
FORMAT = {"paper-pdf": "PDF", "markdown": "Markdown"}
PHASES = {
    "prepare": {"prepare"},
    "parse": {"parse_group", "parse", "assemble"},
    "enrich": {"inventory", "enrich_local", "enrich_vlm", "summary_sections", "summary_chunk",
               "summary_overview", "check"},
    "finalize": {"finalize"},
}  # fmt: skip
BRANCHES = {
    "local (OCR, table status)": {"enrich_local"},
    "VLM (pictures, formula, code)": {"enrich_vlm"},
    "summary": {"summary_sections", "summary_chunk", "summary_overview"},
    "d3 quality check": {"check"},
}
SPLIT = ("work", "queue", "retry", "workflow task", "other")
CLOSED = {"Completed", "Failed", "TimedOut", "Canceled", "Terminated", "ContinuedAsNew"}


def stage_names(projection: str) -> list[str]:
    """Every row of the stage table, in order: a stage a document lacks counts n 0, never drops."""
    return [
        "declare -> finalize (batch)",
        "finalize -> dispatched (outbox)",
        "dispatched -> workflow started",
        *[f"phase {p}" for p in PHASES],
        *[f"  enrich: {b}" for b in BRANCHES],
        "workflow started -> finalize Activity closed",
        *[f"  of which {k}" for k in SPLIT],
        "finalize Activity closed -> canonical accepted",
        f"canonical accepted -> taken ({projection})",
        f"taken -> served ({projection})",
        "finalize -> canonical accepted",
        f"finalize -> served ({projection})",
    ]


# ---------------------------------------------------------------- parsing


def ts(text: str | None) -> datetime | None:
    """An RFC 3339 time with up to nanoseconds, or PostgreSQL's `2026-12-12 16:27:40.8+00`."""
    if not text:
        return None
    text = text.strip().replace(" ", "T").replace("Z", "+00:00")
    m = re.match(r"(.*?\d\d:\d\d:\d\d)(\.\d+)?(.*)$", text)
    if not m:
        raise ValueError(f"not a time: {text!r}")
    frac = (m.group(2) or ".0")[:7].ljust(7, "0")
    zone = m.group(3) or "+00:00"
    if re.fullmatch(r"[+-]\d\d", zone):
        zone += ":00"
    return datetime.fromisoformat(m.group(1) + frac + zone).astimezone(timezone.utc)


def zoned(text: str) -> datetime | None:
    """A command-line time: refused without a zone, which would be read as UTC unasked."""
    if not re.search(r"\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d(:?\d\d)?)$", text.strip()):
        raise argparse.ArgumentTypeError(f"{text!r} needs a zone, such as Z")
    return ts(text)


def secs(later: datetime | None, earlier: datetime | None) -> float | None:
    if later is None or earlier is None:
        return None
    return (later - earlier).total_seconds()


def event_type(e: dict) -> str:
    t = e["eventType"]
    if t.startswith("EVENT_TYPE_"):
        t = "".join(w.capitalize() for w in t[11:].split("_"))
    return t


def attrs(e: dict) -> dict:
    return next((v for k, v in e.items() if k.endswith("EventAttributes")), {})


def parse_history(events: list[dict]) -> dict:
    """The workflow's start and close, each Activity execution and each workflow task. Temporal
    records only the last attempt's start of an Activity: its scheduled -> started holds the
    earlier attempts and their backoff."""
    wf: dict = {"activities": [], "wfts": [], "close": None, "close_status": None}
    by_id: dict[str, dict] = {}
    for e in events:
        kind, a, t, eid = event_type(e), attrs(e), ts(e["eventTime"]), e["eventId"]
        if kind == "WorkflowExecutionStarted":
            wf.update(start=t, type=a["workflowType"]["name"])
        elif kind.removeprefix("WorkflowExecution") in CLOSED:
            wf["close"], wf["close_status"] = t, kind.removeprefix("WorkflowExecution")
        elif kind == "ActivityTaskScheduled":
            row = {"activity_type": a["activityType"]["name"], "task_queue": a["taskQueue"]["name"],
                   "scheduled": t, "started": None, "closed": None, "status": "open",
                   "attempt": None}  # fmt: skip
            by_id[eid] = row
            wf["activities"].append(row)
        elif kind == "ActivityTaskStarted":
            by_id[a["scheduledEventId"]].update(started=t, attempt=a.get("attempt", 1))
        elif kind.startswith("ActivityTask") and kind != "ActivityTaskCancelRequested":
            by_id[a["scheduledEventId"]].update(closed=t, status=kind.removeprefix("ActivityTask"))
        elif kind == "WorkflowTaskScheduled":
            queue = a["taskQueue"].get("normalName") or a["taskQueue"]["name"]
            row = {"activity_type": "(workflow task)", "task_queue": queue, "scheduled": t,
                   "started": None, "closed": None, "status": "open",
                   "attempt": a.get("attempt", 1)}  # fmt: skip
            by_id[eid] = row
            wf["wfts"].append(row)
        elif kind == "WorkflowTaskStarted":
            by_id[a["scheduledEventId"]]["started"] = t
        elif kind in ("WorkflowTaskCompleted", "WorkflowTaskFailed", "WorkflowTaskTimedOut"):
            by_id[a["scheduledEventId"]].update(closed=t, status=kind.removeprefix("WorkflowTask"))
    for row in wf["activities"] + wf["wfts"]:
        row["queue_wait_s"] = secs(row["started"], row["scheduled"])
        row["execution_s"] = secs(row["closed"], row["started"])
    return wf


def split(acts: list[dict], wfts: list[dict], start, end) -> dict[str, float]:
    """start -> end cut into, first match wins: work (some Activity other than `report`
    executing), queue (one waiting for its first attempt), retry (one between a first schedule
    and its last attempt's start: earlier attempts and backoff), workflow task (the workflow's
    own task queued or running), other (history writes, timers, `report`). The five add up."""
    out = dict.fromkeys(SPLIT, 0.0)
    if start is None or end is None:
        return out
    spans = []
    for a in acts:
        if a["activity_type"] == "report":
            continue
        if a["started"] and a["closed"]:
            spans.append((a["started"], a["closed"], "work"))
        if a["started"]:
            waited = "queue" if (a["attempt"] or 1) == 1 else "retry"
            spans.append((a["scheduled"], a["started"], waited))
    for w in wfts:
        if w["closed"]:
            spans.append((w["scheduled"], w["closed"], "workflow task"))
    cuts = sorted({start, end, *[t for s0, s1, _ in spans for t in (s0, s1) if start <= t <= end]})
    for a, b in zip(cuts, cuts[1:], strict=False):
        mid = a + (b - a) / 2
        here = {k for s0, s1, k in spans if s0 <= mid < s1}
        kind = next((k for k in SPLIT[:-1] if k in here), "other")
        out[kind] += (b - a).total_seconds()
    return out


def lane(task_queue: str) -> str:
    return task_queue.rpartition(".")[2]


# ---------------------------------------------------------------- statistics and output


def pct(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile."""
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    return v[max(0, math.ceil(p / 100 * len(v)) - 1)]


def summary(values: list) -> tuple:
    """(n, median, p90 nearest-rank, max)."""
    v = [x for x in values if x is not None]
    if not v:
        return (0, None, None, None)
    return (len(v), statistics.median(v), pct(v, 90), max(v))


def f(x, digits: int = 3) -> str:
    return "-" if x is None else f"{x:.{digits}f}"


def md(headers: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def write_csv(path: Path, headers: list[str], rows: list[list]) -> None:
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


# ---------------------------------------------------------------- inputs


def need(path: Path) -> Path:
    if not path.exists():
        raise SystemExit(f"{path} is missing: export.py writes it")
    return path


def load(run: Path) -> dict:
    db = {}
    for name in TABLES:
        with need(run / "db" / f"{name}.csv").open() as fh:
            db[name] = list(csv.DictReader(fh))
    flows = []
    for ns_dir in sorted(need(run / "histories").iterdir()):
        for entry in json.loads(need(ns_dir / "_list.json").read_text()):
            # an export older than this tool named a file by its ids, a slash made "_"
            name = entry.get("file") or f"{entry['id']}__{entry['run_id']}.json".replace("/", "_")
            wf = parse_history(json.loads(need(ns_dir / name).read_text())["events"])
            wf.update(id=entry["id"], parent_id=entry.get("parent_id"))
            flows.append(wf)
    logs = sorted(need(run / "logs").rglob("*.log"))
    if not logs:
        raise SystemExit(f"{run / 'logs'} holds no *.log file: export.py writes the api's log")
    seen, api = set(), []
    for path in logs:
        for line in path.read_text(errors="replace").splitlines():
            if line.startswith("{") and line not in seen:  # two dumps of one pod hold a line twice
                seen.add(line)
                try:
                    api.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    calls = [json.loads(x) for p in sorted(run.glob("proxy-*.jsonl"))
             for x in p.read_text().splitlines() if x.strip()]  # fmt: skip
    clock = run / "db" / "clock.json"
    return {"db": db, "flows": flows, "api": api, "calls": calls,
            "clock": json.loads(clock.read_text()) if clock.exists() else None}  # fmt: skip


def handoff_items(api: list[dict]) -> dict[tuple, list[dict]]:
    """(projection, document uid) -> its items in kp_admission.handoff's lines (handoff._log), in
    time order, each with the line's time and operation: the only record of a projection's take,
    confirm and report."""
    out: dict[tuple, list[dict]] = defaultdict(list)
    for o in api:
        if o.get("logger") != "kp_admission.handoff":
            continue
        for item in o.get("items") or []:
            out[(o.get("projection"), item.get("document_uid"))].append(
                {**item, "t": ts(o["time"]), "operation": o.get("operation")}
            )
    for items in out.values():
        items.sort(key=lambda i: i["t"])
    return out


def taken_and_served(items: list[dict]) -> tuple[datetime | None, datetime | None]:
    """The first write offered (`take`, result `offered`), and when that offer's write was done:
    a `report` item `taken` with no reason after a `confirm` of the same seq answered `write`.
    The log carries no report outcome: handoff.report takes a `done` only after its confirm, and
    a `skipped` or `failed` carries an error whose reason is logged. Not counted: an expired or
    ended offer, a removal, an ignored resend, a refused report."""
    take = next((i for i in items if i["operation"] == "take" and i.get("action") == "write"
                 and i.get("result") == "offered"), None)  # fmt: skip
    if take is None:
        return None, None
    same = [i for i in items if i.get("seq") == take.get("seq") and i["t"] >= take["t"]]
    confirm = next((i["t"] for i in same if i["operation"] == "confirm"
                    and i.get("result") == "write"), None)  # fmt: skip
    served = confirm and next((i["t"] for i in same if i["operation"] == "report"
                               and i["t"] >= confirm and i.get("action") == "write"
                               and i.get("result") == "taken" and not i.get("reason")), None)  # fmt: skip
    return take["t"], served or None


# ---------------------------------------------------------------- the profile


def documents(data: dict, projection: str, since=None, until=None) -> list[dict]:
    """One entry per process request in the window: its stage values and its Activities."""
    db = data["db"]
    batches = {b["batch_id"]: b for b in db["batch"]}
    outbox = {o["request_id"]: o for o in db["outbox"]}
    accepted = {c["request_id"]: ts(c["accepted_at"]) for c in db["canonical_revision"]}
    names = {d["document_uid"]: d["document_id"] for d in db["document"]}
    requests = [r for r in db["request"] if r["kind"] == "process"]
    acceptances = defaultdict(list)  # a projection's event after the next acceptance is not ours
    for r in requests:
        if accepted.get(r["request_id"]):
            acceptances[r["document_uid"]].append(accepted[r["request_id"]])
    runs, children = defaultdict(list), defaultdict(list)
    for wf in data["flows"]:
        runs[wf["id"]].append(wf)
        if wf["parent_id"]:
            children[wf["parent_id"]].append(wf)
    handoff = handoff_items(data["api"])
    named = sorted({p for p, _ in handoff if p})
    if named and projection not in named:  # a misspelt name would leave the rows empty unsaid
        raise SystemExit(f"no handoff line names projection {projection!r}; the log names {named}")
    if not named:
        print("no handoff line in the log: no projection took a Document; its stages stay empty",
              file=sys.stderr)  # fmt: skip
    out = []
    for r in requests:
        rid, uid = r["request_id"], r["document_uid"]
        batch = batches.get(r["batch_id"] or "", {})
        finalized = ts(batch.get("finalized_at"))
        if finalized is None or (since and finalized < since) or (until and finalized >= until):
            continue
        mine = runs.get(rid, [])
        acc = accepted.get(rid)
        # ended otherwise than well: it may have formed no acceptance (a Document deleted meanwhile)
        unaccepted = r.get("final_state") not in (None, "", "succeeded")
        if r["state"] == "succeeded" and not (mine and (acc or unaccepted)):
            raise SystemExit(f"request {rid} succeeded but its workflow history or its canonical"
                             " acceptance is missing from the export")  # fmt: skip
        wf = max(mine, key=lambda w: w["start"]) if mine else None
        acts = [a for w in mine + children[rid] for a in w["activities"]]
        wfts = [a for w in mine + children[rid] for a in w["wfts"]]
        main = [a for a in acts if a["activity_type"] != "report"]
        fin = [a["closed"] for a in acts if a["activity_type"] == "finalize" and a["closed"]]
        fin_closed = max(fin, default=None)
        dispatched = ts(outbox.get(rid, {}).get("dispatched_at"))
        later = [t for t in acceptances[uid] if acc and t > acc]
        take, served = taken_and_served([
            i for i in handoff.get((projection, uid), [])
            if acc and i["t"] >= acc and (not later or i["t"] < min(later))
        ])  # fmt: skip

        def span(types: set[str], items=main) -> float | None:
            rs = [a for a in items if a["activity_type"] in types]
            if not rs or not all(a["closed"] for a in rs):
                return None
            return secs(max(a["closed"] for a in rs), min(a["scheduled"] for a in rs))

        start = wf["start"] if wf else None
        cut = split(acts, wfts, start, fin_closed) if fin_closed else {}
        values = [
            secs(finalized, ts(batch.get("created_at"))),
            secs(dispatched, finalized),
            secs(start, dispatched),
            *[span(types) for types in PHASES.values()],
            *[span(types) for types in BRANCHES.values()],
            secs(fin_closed, start),
            *[cut.get(k) for k in SPLIT],
            secs(acc, fin_closed),
            secs(take, acc),
            secs(served, take),
            secs(acc, finalized),
            secs(served, finalized),
        ]
        out.append({
            "document": names.get(uid, uid),
            "format": FORMAT.get(wf["type"], wf["type"]) if wf else "?",
            "state": r.get("final_state") or r["state"],
            "workflow": wf["close_status"] if wf else "not exported",
            "stages": dict(zip(stage_names(projection), values, strict=True)),
            "activities": acts + wfts,
            "window": (start, wf["close"] if wf else None),
            "finalized": finalized,
        })  # fmt: skip
    return sorted(out, key=lambda d: d["finalized"])


def stage_rows(docs: list[dict], projection: str) -> list[list]:
    rows = []
    for fmt in sorted({d["format"] for d in docs}):
        for name in stage_names(projection):
            n, med, p90, mx = summary([d["stages"][name] for d in docs if d["format"] == fmt])
            rows.append([fmt, name, n, f(med), f(p90), f(mx)])
    return rows


def doc_columns(projection: str) -> dict[str, tuple[str, ...]]:
    """Column of the per-document table -> the stages it adds up."""
    return {
        "finalize -> wf start": ("finalize -> dispatched (outbox)",
                                 "dispatched -> workflow started"),
        "parse": ("phase parse",),
        "enrich": ("phase enrich",),
        "of which d3": ("  enrich: d3 quality check",),
        "-> accepted": ("finalize -> canonical accepted",),
        "accepted -> served": (f"canonical accepted -> taken ({projection})",
                               f"taken -> served ({projection})"),
        "-> served": (f"finalize -> served ({projection})",),
        "work": ("  of which work",),
        "queue": ("  of which queue",),
        "retry": ("  of which retry",),
        "wf task": ("  of which workflow task",),
    }  # fmt: skip


def document_rows(docs: list[dict], projection: str) -> list[list]:
    rows = []
    for d in docs:
        cells = []
        for stages in doc_columns(projection).values():
            values = [d["stages"][s] for s in stages]
            cells.append(f(None if None in values else sum(values), 2))
        rows.append([d["document"], d["format"], d["state"], d["workflow"], *cells])
    return rows


def activity_rows(docs: list[dict]) -> list[list]:
    """Queue wait of first attempts only; execution of the last attempt only (the one the
    history records a start of)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for d in docs:
        for a in d["activities"]:
            groups[(d["format"], lane(a["task_queue"]), a["activity_type"])].append(a)
    rows = []
    for key, rs in sorted(groups.items()):
        first = [a["queue_wait_s"] for a in rs if (a["attempt"] or 1) == 1]
        _, qm, qp, qx = summary(first)
        execution = [a["execution_s"] for a in rs]
        _, em, ep, ex = summary(execution)
        rows.append([*key, len(rs), f(qm), f(qp), f(qx), f(em), f(ep), f(ex),
                     f(sum(x for x in execution if x is not None), 1),
                     sum(1 for a in rs if (a["attempt"] or 1) > 1),
                     sum(1 for a in rs if a["status"] != "Completed")])  # fmt: skip
    return rows


def call_rows(docs: list[dict], calls: list[dict]) -> list[list]:
    """Model calls from proxy.py's logs (a call that names a `model`), each given the format of
    the one document whose workflow was open when it started ('?' when none or several were)."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for c in calls:
        if not c.get("req_model"):
            continue
        t0 = datetime.fromtimestamp(c["t0"], timezone.utc)
        open_ = {d["format"] for d in docs if d["window"][0] and d["window"][1]
                 and d["window"][0] <= t0 <= d["window"][1]}  # fmt: skip
        fmt = open_.pop() if len(open_) == 1 else "?"
        groups[(fmt, c["service"], c.get("schema") or "-")].append(c)
    rows = []
    for key, cs in sorted(groups.items()):
        n, med, p90, mx = summary([c["t1"] - c["t0"] for c in cs])
        rows.append([*key, n, sum(1 for c in cs if not 200 <= c["status"] < 300),
                     f(med, 2), f(p90, 2), f(mx, 2)])  # fmt: skip
    return rows


STAGE_HEAD = ["format", "stage", "n", "median s", "p90 s", "max s"]
DOC_HEAD = ["document", "format", "state", "workflow", *[f"{c} s" for c in doc_columns("")]]
ACT_HEAD = ["format", "lane", "activity type", "n", "queue med", "queue p90", "queue max",
            "exec med", "exec p90", "exec max", "exec sum", "retried", "not completed"]  # fmt: skip
CALL_HEAD = ["format", "service", "schema", "calls", "not 2xx", "p50 s", "p90 s", "max s"]


def report(data: dict, projection: str, since=None, until=None) -> tuple[str, dict]:
    docs = documents(data, projection, since, until)
    tables = {
        "stages": (STAGE_HEAD, stage_rows(docs, projection)),
        "documents": (DOC_HEAD, document_rows(docs, projection)),
        "activities": (ACT_HEAD, activity_rows(docs)),
    }
    if data["calls"]:
        tables["model_calls"] = (CALL_HEAD, call_rows(docs, data["calls"]))
    clock = data["clock"]
    text = [
        f"{len(docs)} process requests; projection timed to served: `{projection}`.",
        f"Database clock minus the export machine's: {clock['db_minus_export_host_s']} s"
        f" (round trip {clock['round_trip_s']} s), not applied." if clock and
        "db_minus_export_host_s" in clock else "No clock reading in db/clock.json.",
    ]  # fmt: skip
    for name, (head, rows) in tables.items():
        text += ["", f"### {name}", "", md(head, rows)]
    return "\n".join(text) + "\n", tables


# ---------------------------------------------------------------- self-check


def selftest() -> None:
    day = "2026-12-13T00:00:"

    def ev(i, t, kind, **a):
        name = kind[0].lower() + kind[1:] + "EventAttributes"
        snake = re.sub(r"(?<!^)(?=[A-Z])", "_", kind).upper()
        return {"eventId": str(i), "eventTime": day + t, "eventType": f"EVENT_TYPE_{snake}",
                name: a}  # fmt: skip

    def act(i, kind, queue, scheduled, started, closed, attempt=1):
        q = {"name": f"paper-pdf-1.{queue}"}
        return [
            ev(i, scheduled, "ActivityTaskScheduled", activityType={"name": kind}, taskQueue=q),
            ev(i + 1, started, "ActivityTaskStarted", scheduledEventId=str(i), attempt=attempt),
            ev(i + 2, closed, "ActivityTaskCompleted", scheduledEventId=str(i)),
        ]

    started = {"workflowType": {"name": "paper-pdf"}}
    one = [
        ev(1, "01Z", "WorkflowExecutionStarted", **started),
        ev(2, "01Z", "WorkflowTaskScheduled",
           taskQueue={"name": "x-sticky", "normalName": "paper-pdf-1.orchestration"}),
        ev(3, "01.250Z", "WorkflowTaskStarted", scheduledEventId="2"),
        ev(4, "01.300Z", "WorkflowTaskCompleted", scheduledEventId="2"),
        *act(5, "parse_group", "inference", "01.200Z", "02.800Z", "05.050Z"),
        *act(8, "assemble", "inference", "05.100Z", "10.100Z", "10.600Z", attempt=3),
        *act(11, "enrich_local", "inference", "10.600Z", "10.600Z", "12.600Z"),
        *act(14, "enrich_vlm", "vlm", "10.600Z", "10.700Z", "14.600Z"),
        *act(17, "check", "d3", "14.600Z", "14.700Z", "16.700Z"),
        *act(20, "report", "orchestration", "16.700Z", "16.700Z", "16.800Z"),
        *act(23, "finalize", "orchestration", "16.800Z", "16.800Z", "17Z"),
        ev(26, "18Z", "WorkflowExecutionCompleted"),
    ]  # fmt: skip
    two = [
        ev(1, "16.100Z", "WorkflowExecutionStarted", **started),
        *act(2, "finalize", "orchestration", "16.200Z", "16.200Z", "17.300Z"),
        ev(5, "17.400Z", "WorkflowExecutionUpdateAccepted"),  # not a close
        ev(6, "17.400Z", "WorkflowExecutionCompleted"),
    ]
    wf1, wf2 = parse_history(one), parse_history(two)
    pg, asm, *_ = wf1["activities"]
    assert abs(pg["queue_wait_s"] - 1.6) < 1e-6 and abs(pg["execution_s"] - 2.25) < 1e-6
    assert pg["status"] == "Completed" and lane(pg["task_queue"]) == "inference"
    assert asm["attempt"] == 3 and abs(asm["execution_s"] - 0.5) < 1e-6
    [wft] = wf1["wfts"]
    assert wft["task_queue"] == "paper-pdf-1.orchestration" and wft["queue_wait_s"] == 0.25
    assert secs(wf1["close"], wf1["start"]) == 17 and wf1["close_status"] == "Completed"
    assert wf2["close_status"] == "Completed" and secs(wf2["close"], wf2["start"]) == 1.3
    assert ts("2026-12-12 16:27:40.899372+00") == datetime(
        2026, 12, 12, 16, 27, 40, 899372, timezone.utc
    )
    assert pct(list(range(1, 21)), 90) == 18 and pct([], 90) is None
    for text in ("2026-12-13T00:00:00", "2026-12-13"):
        try:
            zoned(text)
        except argparse.ArgumentTypeError:
            continue
        raise AssertionError(f"{text} has no zone")
    assert zoned("2026-12-13T08:00:00+08:00") == datetime(2026, 12, 13, tzinfo=timezone.utc)
    wf1.update(id="req_1", parent_id=None)
    wf2.update(id="req_2", parent_id=None)

    def line(op, t, *items, projection="retrieval"):  # the shape of handoff._log's line
        listed = [{"document_uid": "u1", "resource_id": "r1", "kind": "paper", **i} for i in items]
        return {"time": day + t, "level": "INFO", "logger": "kp_admission.handoff",
                "message": f"handoff {op}", "trace_id": "t", "pipeline": projection,
                "projection": projection, "operation": op, "items_count": len(listed),
                "counts": {}, "items": listed}  # fmt: skip

    write = {"action": "write"}
    log = [
        line("take", "17.200Z", {"seq": 1, **write, "result": "offered"}),  # req_1's, superseded
        line("take", "17.550Z", {"seq": 2, **write, "result": "offered"}, projection="other"),
        line("take", "17.600Z", {"seq": 1, **write, "result": "keep_ended"}),
        line("take", "17.700Z", {"seq": 1, **write, "result": "expired", "stopped": True}),
        line("take", "17.800Z", {"seq": 2, "action": "remove", "result": "offered"}),
        line("take", "17.900Z", {"seq": 2, **write, "result": "offered"}),
        line("report", "18Z", {"seq": 2, **write, "result": "taken", "reason": "NOT_MINE"}),  # skip
        line("report", "18.050Z", {"seq": 2, **write, "result": "taken", "reason": ""}),  # skip
        line("confirm", "18.100Z", {"seq": 1, **write, "result": "write"}),  # req_1's, late:
        line("report", "18.120Z", {"seq": 1, **write, "result": "taken"}),  # after req_2's accept
        line("confirm", "18.150Z", {"seq": 2, **write, "result": "discard"}),
        line("confirm", "18.200Z", {"seq": 2, **write, "result": "write"}),
        line("report", "18.250Z", {"seq": 2, "action": "remove", "result": "taken"}),
        line("report", "18.300Z", {"seq": 2, **write, "result": "taken", "reason": "X"}),  # failed
        line("report", "18.320Z", {"seq": 2, **write, "result": "refused",
                                   "reason": "UNCONFIRMED"}),
        line("report", "18.350Z", {"seq": 2, **write, "result": "ignored"}),  # a resend
        line("report", "18.380Z", {"seq": 2, **write, "result": "keep_ended", "kept": True}),
        line("report", "18.400Z", {"seq": 2, **write, "result": "taken"}),
        {"time": day + "18.5Z", "logger": "uvicorn.access", "message": "PUT"},
    ]  # fmt: skip
    data = {
        "db": {
            "request": [{"request_id": "req_1", "kind": "process", "document_uid": "u1",
                         "batch_id": "b1", "state": "succeeded"},
                        {"request_id": "req_2", "kind": "process", "document_uid": "u1",
                         "batch_id": "b2", "state": "succeeded"},
                        {"request_id": "req_3", "kind": "delete", "document_uid": "u1",
                         "batch_id": "", "state": "succeeded"}],
            "batch": [{"batch_id": "b1", "created_at": "2026-12-13 00:00:00.5+00",
                       "finalized_at": "2026-12-13 00:00:00.75+00"},
                      {"batch_id": "b2", "created_at": day + "15.900Z",
                       "finalized_at": day + "16Z"}],
            "outbox": [{"request_id": "req_1", "dispatched_at": day + "00.95Z"},
                       {"request_id": "req_2", "dispatched_at": day + "16.050Z"}],
            "canonical_revision": [{"request_id": "req_1", "accepted_at": day + "17.100Z"},
                                   {"request_id": "req_2", "accepted_at": day + "17.500Z"}],
            "document": [{"document_uid": "u1", "document_id": "s:d1"}],
        },
        "flows": [wf1, wf2], "api": log, "clock": None,
        "calls": [{"service": "vlm", "req_model": "m", "schema": "p", "status": 200,
                   "t0": wf1["start"].timestamp() + 2, "t1": wf1["start"].timestamp() + 4},
                  {"service": "api", "req_model": None, "status": 201,
                   "t0": wf1["start"].timestamp() + 2, "t1": wf1["start"].timestamp() + 3}],
    }  # fmt: skip
    p = "retrieval"
    text, tables = report(data, p)
    first, second = documents(data, p)
    expected = {  # every stage of both requests, the empty ones too
        "declare -> finalize (batch)": (0.25, 0.1),
        "finalize -> dispatched (outbox)": (0.2, 0.05),
        "dispatched -> workflow started": (0.05, 0.05),
        "phase prepare": (None, None),
        "phase parse": (9.4, None),
        "phase enrich": (6.1, None),
        "phase finalize": (0.2, 1.1),
        "  enrich: local (OCR, table status)": (2.0, None),
        "  enrich: VLM (pictures, formula, code)": (4.0, None),
        "  enrich: summary": (None, None),
        "  enrich: d3 quality check": (2.1, None),
        "workflow started -> finalize Activity closed": (16.0, 1.2),
        "  of which work": (8.95, 1.1),
        "  of which queue": (1.7, 0.0),  # parse_group from 01.2 (over the workflow task), check
        "  of which retry": (5.0, 0.0),  # assemble's earlier attempts
        "  of which workflow task": (0.2, 0.0),
        "  of which other": (0.15, 0.1),  # 05.05 -> 05.1, and `report` running alone
        "finalize Activity closed -> canonical accepted": (0.1, 0.2),
        f"canonical accepted -> taken ({p})": (0.1, 0.4),  # 17.2 is req_1's: req_2 accepted 17.5
        f"taken -> served ({p})": (None, 0.5),
        "finalize -> canonical accepted": (16.35, 1.5),
        f"finalize -> served ({p})": (None, 2.4),
    }
    assert list(first["stages"]) == list(expected) == stage_names(p)
    for name, values in expected.items():
        for doc, value in zip((first, second), values, strict=True):
            got = doc["stages"][name]
            ok = got is None if value is None else got is not None and abs(got - value) < 1e-6
            assert ok, (doc["document"], name, got, value)
    assert [r[1] for r in tables["stages"][1]] == stage_names(p)
    assert tables["stages"][1][3] == ["PDF", "phase prepare", 0, "-", "-", "-"]
    rows = {tuple(r[:3]): r[3:] for r in tables["activities"][1]}
    assert rows[("PDF", "inference", "assemble")] == [1, "-", "-", "-", "0.500", "0.500",
                                                      "0.500", "0.5", 1, 0]  # fmt: skip
    assert rows[("PDF", "orchestration", "finalize")] == [2, "0.000", "0.000", "0.000", "0.650",
                                                          "1.100", "1.100", "1.3", 0, 0]  # fmt: skip
    assert tables["model_calls"][1] == [["PDF", "vlm", "p", 1, 0, "2.00", "2.00", "2.00"]]
    assert "| s:d1 | PDF | succeeded | Completed |" in text
    print("selftest ok")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="profile.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("run", type=Path, nargs="?", help="the folder export.py wrote")
    parser.add_argument("--since", type=zoned, help="batch finalized at or after, with a zone")
    parser.add_argument("--until", type=zoned, help="batch finalized before, with a zone")
    parser.add_argument("--projection", default="retrieval", help="the projection timed to served")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--selftest", action="store_true", help="check this tool and exit")
    args = parser.parse_args(argv)
    if args.selftest:
        selftest()
        return 0
    if args.run is None:
        parser.error("RUN is required")
    out = args.out or args.run
    out.mkdir(parents=True, exist_ok=True)
    text, tables = report(load(args.run), args.projection, args.since, args.until)
    for name, (head, rows) in tables.items():
        write_csv(out / f"{name}.csv", head, rows)
    (out / "profile.md").write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
