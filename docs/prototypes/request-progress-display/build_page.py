"""PROTOTYPE #605, throwaway. Builds the replay page's data and writes it into the page.

    python3 build_page.py [RAW_POLLS.json]

RAW_POLLS.json is the `.polls.json` the e2e driver of this branch writes next to its evidence
(every changed answer of `GET /v1/requests/{id}` and the Document's status, per scenario). Given,
it is reduced to the fields the displays read and saved as data/e2e-polls.json; without it,
that file is read. data/burst17.json comes from build_burst.py. Findings are in findings.py.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

from findings import FINDINGS

HERE = Path(__file__).parent
PAGE = HERE / "progress-display.prototype.html"
# #586 run 2 (Sonnet 5.5 and a local d3-mini, one document at a time): finalize -> canonical
# accepted, the median of three of each format.
CANONICAL_S = {"pdf": 55.9, "markdown": 15.3}
NAMES = {"e2e-per-document": "per-document", "e2e-per-resource": "per-resource", "e2e-absent": "absent"}


def ts(text: str) -> float:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def reduce(raw: list[dict]) -> list[dict]:
    """Keeps what a display can read; times become seconds since the epoch (rebased later)."""

    def error(e):
        return e and {"reason": e["reason"], "retryable": e.get("retryable"),
                      "cause": (e.get("metadata") or {}).get("cause")}  # fmt: skip

    out = []
    for p in raw:
        if p.get("event"):
            out.append(p)
            continue
        r, s = p["request"], p["status"]
        out.append({
            "t": p["t"], "scenario": p["scenario"], "document_id": p["document_id"],
            "req": {
                "id": r["request_id"], "kind": r["kind"], "state": r["state"], "phase": r["phase"],
                "created": ts(r["created_at"]), "error": error(r["error"]),
                "retry_of": r["retry_of"], "retried_by": r["retried_by"],
                "projections": [{"projection": NAMES.get(x["projection"], x["projection"]),
                                 "state": x["state"], "error": error(x.get("error")),
                                 "taken_at": x.get("taken_at") and ts(x["taken_at"]),
                                 "details": x.get("details")} for x in r["projections"]],
                "details": r.get("details") and {k: r["details"].get(k) for k in ("stage", "progress")},
            },
            "status": {
                "readiness": s.get("readiness"),
                "latest": s.get("latest") and {"id": s["latest"]["request_id"],
                                               "state": s["latest"]["state"], "phase": s["latest"]["phase"]},
                "deletion": s.get("deletion") and {"state": s["deletion"]["state"],
                                                   "held_by": s["deletion"]["held_by"]},
            },
        })  # fmt: skip
    return out


def e2e_scenario(polls: list[dict], name: str, fmt: str, rescale: bool = True, doc: str | None = None) -> dict:
    """One e2e scenario of one format: its requests' steps from the scenario's start, the
    canonical window stretched to #586's real-model time when `rescale`."""
    start = next(p["t"] for p in polls if p.get("event") and p["scenario"] == name and p["format"] in (fmt, "markdown+pdf"))
    mine = [p for p in polls if not p.get("event") and p["scenario"] == name
            and (fmt in p["document_id"] or not p["document_id"].endswith(("-pdf", "-markdown")))
            and (doc is None or p["document_id"].endswith(doc))]
    ids = list(dict.fromkeys(p["req"]["id"] for p in mine))
    letters = {}
    for i in ids:
        kind = next(p["req"]["kind"] for p in mine if p["req"]["id"] == i)
        letters[i] = "D" if kind == "delete" else f"R{sum(1 for v in letters.values() if v.startswith('R')) + 1}"
    t0 = min(min(p["req"]["created"] for p in mine), start)
    stretch = (lambda t: t)
    note = ""
    first = [p for p in mine if p["req"]["id"] == ids[0]]
    done = next((p["t"] for p in first if p["req"]["phase"] == "projections" or p["req"]["state"] in ("succeeded", "failed")), None)
    began = next((p["t"] for p in first if p["req"]["state"] != "queued"), None)
    if rescale and first[0]["req"]["kind"] == "process" and done and began:
        # Only processing/canonical is model time: queued (dispatch, first report) stays as recorded.
        c, a, b = first[0]["req"]["created"] - t0, began - t0, done - t0
        k = max(1.0, (CANONICAL_S[fmt] - (a - c)) / (b - a))
        stretch = lambda t, a=a, b=b, k=k: t if t <= a else (a + (t - a) * k if t <= b else a + (b - a) * k + (t - b))
        note = (f"finalize 到 Canonical content 在這次假模型的錄製裡是 {b - c:.1f} 秒；<code>processing</code>/<code>canonical</code> 那一段拉長，"
                f"使全程等於 #586 用真實模型量到的 {'PDF' if fmt == 'pdf' else 'Markdown'} 中位數 {CANONICAL_S[fmt]} 秒。"
                "其他時段照錄下的：owner 是測試用的，時限與等待是測試設定。")  # fmt: skip
    rel = lambda t: round(stretch(t - t0), 2)

    def view(p):
        r = dict(p["req"])
        r["name"] = letters[r["id"]]
        r["retried_by"] = r["retried_by"] and letters.get(r["retried_by"], "另一個 request")
        r["projections"] = [x | {"taken_at": x["taken_at"] and rel(x["taken_at"])} for x in r["projections"]]
        s = dict(p["status"])
        if s["deletion"]:
            s["deletion"] = s["deletion"] | {"held_by": [NAMES.get(h, h) for h in s["deletion"]["held_by"]]}
        if s["latest"]:
            s["latest"] = {"request": letters.get(s["latest"]["id"], "?"), "state": s["latest"]["state"], "phase": s["latest"]["phase"]}
        for k in ("id", "created"):
            r.pop(k)
        return {"req": r, "status": s}

    requests, follow = [], []
    for i in ids:
        ps = [p for p in mine if p["req"]["id"] == i]
        created = rel(ps[0]["req"]["created"])
        steps = []
        if ps[0]["req"]["kind"] == "process":  # what the finalize answer says before any poll
            first_view = view(ps[0])
            steps.append({"t": created, "req": first_view["req"] | {"state": "queued", "phase": None, "projections": [], "details": None, "error": None},
                          "status": first_view["status"]})  # fmt: skip
        for p in ps:
            v = view(p)
            steps.append({"t": max(created, rel(p["t"])), **v})
        requests.append({"name": letters[i], "steps": steps})
        follow.append({"t": created, "name": letters[i]})
    deletion = next((r for r in requests if r["name"] == "D"), None)
    if deletion:
        # The driver stops polling the process request at the deletion; what it shows from then is
        # what the driver's checks assert (PASS): `cancelled`, its rows as they were (§6.6, 6 and 7).
        at = deletion["steps"][0]["t"]
        if not any(r["name"].startswith("R") for r in requests):  # scenario 6: R was never polled
            status = {"readiness": "not_ready", "latest": {"request": "R1", "state": "processing", "phase": "canonical"}, "deletion": None}
            base = {"name": "R1", "kind": "process", "error": None, "retried_by": None, "retry_of": None, "projections": [], "details": None}
            requests.insert(0, {"name": "R1", "steps": [
                {"t": 0.05, "req": base | {"state": "queued", "phase": None}, "status": status | {"latest": {"request": "R1", "state": "queued", "phase": None}}},
                {"t": round(at - 0.3, 2), "req": base | {"state": "processing", "phase": "canonical", "details": {"stage": "parse", "progress": {"done": 0, "total": 20, "unit": "pages"}}}, "status": status},
            ]})  # fmt: skip
            follow.insert(0, {"t": 0.05, "name": "R1"})
        for r in requests:
            if r["name"].startswith("R"):
                last_step = r["steps"][-1]
                r["steps"].append({"t": at, "req": last_step["req"] | {"state": "cancelled", "phase": None},
                                   "status": deletion["steps"][0]["status"]})  # fmt: skip
        note += " R 被刪除之後驅動程式不再輪詢它：它的 <code>cancelled</code> 是驅動程式的檢查斷言並通過的。"
    last = max(s["t"] for r in requests for s in r["steps"])
    return {"requests": requests, "follow": follow, "end": round(last + 5, 1), "basisText": note.strip(), "t0": t0, "rel": rel}


def burst(data: dict, only: str | None = None) -> dict:
    """The 17 papers at once; `only` picks one of them."""
    requests = []
    for r in data["requests"]:
        if only and r["document_id"] != only:
            continue
        steps = [{"t": s["t"], "req": {"name": r["document_id"], "kind": "process", "state": s["state"],
                                        "phase": s["phase"], "error": None, "retried_by": None,
                                        "projections": s["rows"], "details": s["details"]},
                  "status": {"readiness": s["readiness"]}} for s in r["steps"]]  # fmt: skip
        requests.append({"name": r["document_id"], "pages": r["pages"], "steps": steps, "work": r["work"]})
    end = max(s["t"] for r in requests for s in r["steps"]) + 10
    return {"requests": requests, "follow": [{"t": 0, "name": requests[0]["name"]}], "end": round(end, 1)}


def constructed(kind: str) -> dict:
    """Two cases the driver cannot cause, from the Source API's §6.2 and §7: a retryable
    platform failure of canonical processing, and a version the source side must fix."""
    rows = lambda *states: [{"projection": p, "state": s, "error": None, "taken_at": None, "details": None}
                            for p, s in zip(("retrieval", "llm-wiki"), states)]  # fmt: skip
    req = lambda name, state, phase=None, **kw: {"name": name, "kind": "process", "state": state, "phase": phase,
                                                 "error": None, "retried_by": None, "projections": [], "details": None} | kw  # fmt: skip
    fail = {"reason": "PARSE_FAILED", "retryable": True, "cause": "platform"}
    if kind == "rejected":
        bad = {"reason": "PASSWORD_REQUIRED", "retryable": False, "cause": "source"}
        st = lambda r, state, phase=None: {"readiness": r, "latest": {"request": "R2", "state": state, "phase": phase}}
        steps = [
            {"t": 0, "req": req("R2", "queued"), "status": st("ready_stale", "queued")},
            {"t": 0.4, "req": req("R2", "processing", "canonical", details={"stage": "prepare", "progress": None}), "status": st("ready_stale", "processing", "canonical")},
            {"t": 1.2, "req": req("R2", "failed", error=bad, details={"stage": "prepare", "progress": None}), "status": st("ready_stale", "failed")},
        ]  # fmt: skip
        return {"requests": [{"name": "R2", "steps": steps}], "follow": [{"t": 0, "name": "R2"}], "end": 60}
    canon, retry_at = CANONICAL_S["pdf"], 15 * 60 if kind == "rerun" else 120
    st = lambda r, name, state, phase=None: {"readiness": r, "latest": {"request": name, "state": state, "phase": phase}}
    r1 = [
        {"t": 0, "req": req("R1", "queued"), "status": st("not_ready", "R1", "queued")},
        {"t": 0.4, "req": req("R1", "processing", "canonical", details={"stage": "parse", "progress": {"done": 0, "total": 24, "unit": "pages"}}), "status": st("not_ready", "R1", "processing", "canonical")},
        {"t": 40, "req": req("R1", "failed", error=fail, details={"stage": "parse", "progress": {"done": 10, "total": 24, "unit": "pages"}}), "status": st("not_ready", "R1", "failed")},
        {"t": retry_at, "req": req("R1", "failed", error=fail, retried_by="R2", details={"stage": "parse", "progress": {"done": 10, "total": 24, "unit": "pages"}}), "status": st("not_ready", "R2", "queued")},
    ]  # fmt: skip
    b = retry_at
    r2 = [
        {"t": b, "req": req("R2", "queued", retry_of="R1"), "status": st("not_ready", "R2", "queued")},
        {"t": b + 0.4, "req": req("R2", "processing", "canonical"), "status": st("not_ready", "R2", "processing", "canonical")},
        {"t": b + canon, "req": req("R2", "processing", "projections", projections=rows("waiting", "waiting")), "status": st("canonical_ready", "R2", "processing", "projections")},
        {"t": b + canon + 0.6, "req": req("R2", "processing", "projections", projections=rows("served", "waiting")), "status": st("partially_ready", "R2", "processing", "projections")},
        {"t": b + canon + 120, "req": req("R2", "succeeded", projections=rows("served", "served")), "status": st("ready", "R2", "succeeded")},
    ]  # fmt: skip
    # The Source follows R1 until it learns of R2: its own resend's answer, or a poll that shows retried_by.
    return {"requests": [{"name": "R1", "steps": r1}, {"name": "R2", "steps": r2}],
            "follow": [{"t": 0, "name": "R1"}] + ([{"t": b, "name": "R2"}] if kind == "resend" else []),
            "end": round(b + canon + 130, 1)}  # fmt: skip


def main() -> None:
    raw = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    store = HERE / "data/e2e-polls.json"
    if raw:
        store.write_text(json.dumps(reduce(json.loads(raw.read_text()))) + "\n")
    polls = json.loads(store.read_text())
    burst17 = json.loads((HERE / "data/burst17.json").read_text())
    scenarios = []
    for spec in FINDINGS:
        source = spec["source"]
        if source[0] == "e2e":
            built = e2e_scenario(polls, *source[1:3], rescale=spec.get("rescale", True), doc=source[3] if len(source) > 3 else None)
        elif source[0] == "burst":
            built = burst(burst17, source[1] if len(source) > 1 else None)
        else:
            built = constructed(source[1])
        built.pop("t0", None)
        built.pop("rel", None)
        sc = {k: v for k, v in spec.items() if k != "source"} | built
        sc["basisText"] = (spec.get("basisText", "") + " " + built.get("basisText", "")).strip()
        sc["batch"] = spec.get("batch", False)
        sc["end"] = spec.get("end", built["end"])
        scenarios.append(sc)
    data = {
        "policies": {
            "advice": {"label": "2 秒起，×1.5，最多 30 秒（§6.4 的建議）", "first": 2, "factor": 1.5, "cap": 30},
            "fixed5": {"label": "每 5 秒", "every": 5},
            "recorded": {"label": "每 0.5 秒（錄製時）", "every": 0.5},
        },
        "scenarios": scenarios,
    }
    text = PAGE.read_text()
    block = "/*BEGIN DATA*/\nconst DATA = " + json.dumps(data, ensure_ascii=False) + ";\n/*END DATA*/"
    text, n = re.subn(r"/\*BEGIN DATA\*/.*?/\*END DATA\*/", lambda _: block, text, flags=re.S)
    assert n == 1
    PAGE.write_text(text)
    print(f"{len(scenarios)} scenarios, page {len(text) // 1024} KiB")


if __name__ == "__main__":
    main()
