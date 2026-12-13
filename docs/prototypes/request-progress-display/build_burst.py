"""PROTOTYPE #605, throwaway. Rebuilds what `GET /v1/requests/{id}` showed, moment by moment, for
the 17 papers submitted at once in #586's kind run (one inference worker, model stand-ins).

    python3 build_burst.py ARCHIVE_DIR OUT.json

ARCHIVE_DIR is that run's export (`documents.csv`, `activities.csv`, `db/`, `logs/current/`).
No poll was recorded then; the answer is rebuilt from what decides it (admission code):
- `queued` until the first status report is recorded (kp_admission.reports `_RECORD`), then
  `processing` / `canonical`;
- `details.stage` / `details.progress` from each recorded report: a parse report after the k-th
  parse group carries that group's last page (kp_canonicalization.workflow `_report`);
- `processing` / `projections` from the last report (finalize succeeded) on;
- the `retrieval` row: `waiting` from then, `taken_at` at its take, `served` at its report.
The run's two test owners were not running during this batch: their rows are left out, and
readiness and the final state are those of a Source whose only projection is `retrieval`.
"""

import csv
import json
import sys
from datetime import datetime
from pathlib import Path


def ts(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def main(archive: Path, out: Path) -> None:
    docs = [r for r in csv.DictReader((archive / "documents.csv").open()) if r["run"] == "batch-17"]
    ids = {r["request_id"]: r for r in docs}
    request = {r["request_id"]: r for r in csv.DictReader((archive / "db/request.csv").open())}
    batch_id = {request[i]["batch_id"] for i in ids}
    assert len(batch_id) == 1
    [batch] = [b for b in csv.DictReader((archive / "db/batch.csv").open()) if b["batch_id"] in batch_id]
    t0 = ts(batch["finalized_at"])
    outbox = {r["request_id"]: r for r in csv.DictReader((archive / "db/outbox.csv").open())}
    groups: dict[str, list[tuple[float, int]]] = {i: [] for i in ids}
    # What the workflow really did: each Activity's queue wait and execution (the page's "fact").
    work: dict[str, list[list]] = {i: [] for i in ids}
    for a in csv.DictReader((archive / "activities.csv").open()):
        if a["workflow_id"] not in ids or a["status"] != "Completed":
            continue
        if a["activity_type"] == "parse_group":
            groups[a["workflow_id"]].append((ts(a["completed"]), int(a["pages"].split("-")[1])))
        if a["activity_type"] != "report":
            work[a["workflow_id"]].append([round(ts(a[k]) - t0, 2) for k in ("scheduled", "started", "completed")]
                                          + [a["activity_type"], a["lane"]])  # fmt: skip
    reports: dict[str, list[dict]] = {i: [] for i in ids}
    uid = {request[i]["document_uid"]: i for i in ids}
    retrieval: dict[str, dict[str, float]] = {i: {} for i in ids}
    for log in sorted((archive / "logs/current").glob("kp-api-*.log")):
        for line in log.open():
            if "status report recorded" not in line and "kp_admission.handoff" not in line:
                continue
            d = json.loads(line)
            if d.get("message") == "status report recorded" and d["request_id"] in ids:
                reports[d["request_id"]].append(d)
            elif d.get("projection") == "retrieval":
                for item in d.get("items", []):
                    i = uid.get(item["document_uid"])
                    if i and d["operation"] == "take" and item["result"] == "offered":
                        retrieval[i].setdefault("taken", ts(d["time"]))
                    if i and d["operation"] == "report" and item["result"] == "taken":
                        retrieval[i].setdefault("served", ts(d["time"]))
    timelines = []
    for i, doc in sorted(ids.items(), key=lambda kv: int(kv[1]["document_id"].split(":b")[1])):
        rs = sorted(reports[i], key=lambda d: d["seq"])
        assert [d["seq"] for d in rs] == list(range(1, len(rs) + 1)), (i, [d["seq"] for d in rs])
        pages = int(doc["manifest_pages"])
        done = [p for _, p in sorted(groups[i])]
        k = 0
        steps = [{"t": 0.0, "state": "queued", "phase": None, "details": None, "rows": [],
                  "readiness": "not_ready", "basis": "finalize: batch.finalized_at"}]  # fmt: skip
        for d in rs:
            progress = None
            if d["stage"] == "parse" and d["state"] == "running":
                if k == 0 and not any(s["details"] and s["details"]["stage"] == "parse" for s in steps):
                    progress = {"done": 0, "total": pages, "unit": "pages"}
                else:
                    progress = {"done": done[k], "total": pages, "unit": "pages"}
                    k += 1
            elif d["stage"] == "parse" and d["state"] == "succeeded":
                progress = {"done": pages, "total": pages, "unit": "pages"}
            ended = d["stage"] == "finalize" and d["state"] == "succeeded"
            steps.append({
                "t": round(ts(d["time"]) - t0, 2),
                "state": "processing",
                "phase": "projections" if ended else "canonical",
                "details": {"seq": d["seq"], "stage": d["stage"], "progress": progress},
                "rows": [{"projection": "retrieval", "state": "waiting", "taken_at": None,
                          "error": None}] if ended else [],  # fmt: skip
                "readiness": "canonical_ready" if ended else "not_ready",
                "basis": f"status report seq {d['seq']} recorded ({d['stage']} {d['state']})",
            })
        assert k == len(done), (i, k, len(done))
        r = retrieval[i]
        last = steps[-1]
        if "taken" in r:
            steps.append(last | {"t": round(r["taken"] - t0, 2), "rows": [
                {"projection": "retrieval", "state": "waiting", "taken_at": round(r["taken"] - t0, 2),
                 "error": None}], "basis": "handoff take (retrieval)"})  # fmt: skip
        if "served" in r:
            steps.append({"t": round(r["served"] - t0, 2), "state": "succeeded", "phase": None,
                          "details": last["details"], "readiness": "ready",
                          "rows": [{"projection": "retrieval", "state": "served", "taken_at": None,
                                    "error": None}],
                          "basis": "handoff report (retrieval); one projection, so final at once"})  # fmt: skip
        gaps = [b["t"] - a["t"] for a, b in zip(steps[1:], steps[2:]) if a["phase"] == "canonical"]
        timelines.append({
            "document_id": doc["document_id"].split(":")[1],
            "pages": pages,
            "dispatched_s": round(ts(outbox[i]["dispatched_at"]) - t0, 2),
            "first_report_s": steps[1]["t"],
            "longest_report_gap_s": round(max(gaps), 1),
            "steps": steps,
            "work": sorted(work[i]),
        })
    out.write_text(json.dumps({"finalized_at": batch["finalized_at"], "requests": timelines}, indent=1) + "\n")
    for t in timelines:
        print(t["document_id"], t["pages"], "dispatched", t["dispatched_s"], "first report",
              t["first_report_s"], "canonical until", next(s["t"] for s in t["steps"] if s["phase"] == "projections"),
              "longest gap", t["longest_report_gap_s"])  # fmt: skip


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
