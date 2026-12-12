"""Join a run's inference Activities (Temporal history) with the 1 s memory samples.

    .venv/bin/python -I analyze.py RUN_DIR SAMPLES.jsonl

RUN_DIR holds marks.tsv from run.sh. Writes RUN_DIR/activities.csv, RUN_DIR/papers.csv and
RUN_DIR/summary.json. Samples (node clock) and history (Temporal's) are both the kind VM's clock.

Memory per paper is read at idle points only: the sample just before the paper's first inference
Activity starts and the one after its last ends (the worker is idle between papers; within a
paper Activities follow each other in milliseconds, so a 1 s sample cannot be attributed to one).
"""

import asyncio
import base64
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from temporalio.client import Client

GIB = 1024**3


def payload(p: dict | None) -> object:
    try:
        return json.loads(base64.b64decode((p or {})["payloads"][0]["data"]))
    except Exception:  # noqa: BLE001
        return None


def t(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


async def history(client: Client, wid: str) -> list[dict]:
    return json.loads((await client.get_workflow_handle(wid).fetch_history()).to_json())["events"]


def inference_rows(events: list[dict]) -> list[dict]:
    by_id: dict[str, dict] = {}
    rows = []
    for e in events:
        kind = e["eventType"]
        a = next((v for k, v in e.items() if k.endswith("EventAttributes")), {})
        if kind == "EVENT_TYPE_ACTIVITY_TASK_SCHEDULED":
            if a["taskQueue"]["name"].endswith(".inference"):
                inp = payload(a.get("input")) or {}
                by_id[e["eventId"]] = row = {"type": a["activityType"]["name"],
                                             "pages": inp.get("pages"), "scheduled": t(e["eventTime"])}
                rows.append(row)
        elif kind == "EVENT_TYPE_ACTIVITY_TASK_STARTED" and a["scheduledEventId"] in by_id:
            by_id[a["scheduledEventId"]].update(started=t(e["eventTime"]), attempt=a.get("attempt", 1))
        elif kind.startswith("EVENT_TYPE_ACTIVITY_TASK_") and a.get("scheduledEventId") in by_id:
            row = by_id[a["scheduledEventId"]]
            row.update(closed=t(e["eventTime"]), status=kind[25:])
            if kind == "EVENT_TYPE_ACTIVITY_TASK_COMPLETED":
                res = payload(a.get("result"))
                row["reused"] = bool(isinstance(res, dict) and res.get("reused"))
    return rows


def before(samples: list[dict], when: float) -> dict | None:
    prior = [s for s in samples if s["t"] <= when]
    return prior[-1] if prior else None


def after(samples: list[dict], when: float) -> dict | None:
    return next((s for s in samples if s["t"] >= when), None)


def gib(x: float | None) -> float | None:
    return None if x is None else round(x / GIB, 3)


async def main() -> None:
    run = Path(sys.argv[1])
    samples = sorted((json.loads(x) for x in Path(sys.argv[2]).read_text().splitlines() if x.strip()),
                     key=lambda s: s["t"])
    papers = []
    for line in (run / "marks.tsv").read_text().splitlines():
        text = line.split("\t", 1)[1]
        if text.startswith("paper done "):
            _, _, label, wid, status = text.split(" ")
            papers.append({"label": label, "wid": wid, "status": status.split("_")[-1]})
    client = await Client.connect("127.0.0.1:18985", namespace="kp")
    acts = []
    for p in papers:
        rows = sorted(inference_rows(await history(client, p["wid"])), key=lambda r: r["started"])
        for r in rows:
            r["label"] = p["label"]
        p["acts"] = rows
        acts += rows
    acts.sort(key=lambda r: r["started"])
    # container of each Activity: the cid of the sample after it closed
    cid, n, pages_done = None, 0, 0
    for r in acts:
        end = after(samples, r["closed"])
        if end is None or end["cid"] != cid:
            cid, n, pages_done = end and end["cid"], 0, 0
        n += 1
        r["container"], r["n_in_container"], r["pages_before"] = cid, n, pages_done
        r["exec_s"] = r["closed"] - r["started"]
        if r["type"] == "parse_group":
            pages_done += r["pages"][1] - r["pages"][0] + 1
        s0, s1 = before(samples, r["started"]), after(samples, r["closed"])
        same = s0 and s1 and s0["cid"] == s1["cid"]
        r["cpu_s"] = (s1["usage_usec"] - s0["usage_usec"]) / 1e6 if same else None
        r["throttled"] = (s1["nr_throttled"] - s0["nr_throttled"]) if same else None
        # the first sample after the close: often already inside the next Activity
        r["cur_end_gib"], r["anon_end_gib"], r["peak_end_gib"] = (
            (gib(s1["current"]), gib(s1["anon"]), gib(s1["peak"])) if s1 else (None, None, None))
    with open(run / "activities.csv", "w", newline="") as f:
        keys = ["label", "type", "pages", "attempt", "status", "reused", "started", "closed",
                "exec_s", "container", "n_in_container", "pages_before", "cpu_s", "throttled",
                "cur_end_gib", "anon_end_gib", "peak_end_gib"]
        w = csv.DictWriter(f, keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(acts)
    out = []
    for p in papers:
        a = p["acts"]
        start, end = a[0]["started"], a[-1]["closed"]
        s0, s1 = before(samples, start), after(samples, end)
        window = [s for s in samples if start <= s["t"] <= end]
        cids = sorted({s["cid"] for s in window})
        parse = [r for r in a if r["type"] == "parse_group"]
        # s/page: parse_groups that are neither a container's first Activity (model load) nor a retry
        timed = [r for r in parse if r["n_in_container"] > 1 and r.get("attempt", 1) == 1]
        tp = sum(r["pages"][1] - r["pages"][0] + 1 for r in timed)
        ts = sum(r["exec_s"] for r in timed)
        cpu = [r for r in timed if r["cpu_s"] is not None]
        out.append({
            "label": p["label"], "status": p["status"],
            "pages": max(r["pages"][1] for r in parse), "groups": len(parse),
            "inference_activities": len(a),
            "retried": sum(1 for r in a if r.get("attempt", 1) > 1),
            "reused_fast": sum(1 for r in parse if r["exec_s"] < 0.2 or r.get("reused")),
            "containers": len(cids), "container_first": a[0]["container"],
            "container_pages_before": a[0]["pages_before"],
            "container_activities_before": a[0]["n_in_container"] - 1,
            "s_per_page": round(ts / tp, 3) if tp else None,
            "cpu_cores": round(sum(r["cpu_s"] for r in cpu) / sum(r["exec_s"] for r in cpu), 2) if cpu else None,
            "throttled_periods": sum(r["throttled"] or 0 for r in timed),
            "first_group_s": round(parse[0]["exec_s"], 2),
            "idle_anon_before": gib(s0 and s0["anon"]), "idle_cur_before": gib(s0 and s0["current"]),
            "anon_max": gib(max(s["anon"] for s in window)) if window else None,
            "cur_max": gib(max(s["current"] for s in window)) if window else None,
            "idle_anon_after": gib(s1 and s1["anon"]), "idle_cur_after": gib(s1 and s1["current"]),
            "peak_after": gib(s1 and s1["peak"]),
            "restarts_after": s1 and s1["restarts"],
        })
    with open(run / "papers.csv", "w", newline="") as f:
        w = csv.DictWriter(f, list(out[0]))
        w.writeheader()
        w.writerows(out)
    (run / "summary.json").write_text(json.dumps(out, indent=1))
    for o in out:
        print(o)


asyncio.run(main())
