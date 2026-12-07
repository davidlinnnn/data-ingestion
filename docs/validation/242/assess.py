"""#242 phase 2: B's write-back of each answer, the d3 table check on it, and the judges' packs.

    .venv/bin/python docs/validation/242/assess.py writeback ARCHIVE R
    scripts/heavy-lock 242-d3 -- .venv/bin/python docs/validation/242/assess.py d3 ARCHIVE R D3_PACKAGE D3_PYTHON
    .venv/bin/python docs/validation/242/assess.py results ARCHIVE R
    .venv/bin/python docs/validation/242/assess.py packs ARCHIVE R OUT
    .venv/bin/python docs/validation/242/assess.py second OUT   # the ids of the second round
    .venv/bin/python docs/validation/242/assess.py pack OUT second ID...
    .venv/bin/python docs/validation/242/assess.py pack OUT settled ID...   # where the rounds disagree
    .venv/bin/python docs/validation/242/assess.py score OUT

ARCHIVE and R are reparse.py's. OUT is the judges' directory, a neutral name (a link to R/judge)
because every pack carries its absolute paths and a judge must not learn the parser from them.

`writeback` maps each valid answer with B's own write-back, unchanged: protocol.parse, then
method.normalized_panel per panel, then policy.map_preserving_ownership. For #298's 55 it runs on
the assembly #298's content was mapped from (asserted: canonical mapping renders the original
table to the content object's block, byte for byte), with the one target key, because each crop
was its own request and the page's other tables were not re-parsed; that skips only
protocol.map_response's complete-page check, and where the page holds that one table the result
is asserted equal to protocol.map_response's. B's 7 run per page through protocol.map_response
on B's baselines, as B's runner assembled them, and also write B's document.json, bindings.json
and document.md. A refusal is the table's result (its exception class), never patched.

The unit is the crop. Its delivered content is its panels in B's order, each rendered as
canonical mapping renders a table (Markdown; B's grids have no spans), each under the panel's
label and title line where that is not empty (the text item B's write-back puts before it).

`d3` starts the d3-mini package's d3_server.py as a child on its own port and asks the
production check (d3_check.request and parse, table-status@1, t_d 0.306) about: each of the 55
original tables (the positive control: p must reproduce #298's d3_p), each delivered panel (the
panel's table node in the mapped document, the crop as evidence: what a workflow would check),
and, for a crop with several panels, the joined panels as one reconstruction.
"""

import glob
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "82"))
import prepare as p82  # noqa: E402
import reparse  # noqa: E402
import score as s82  # noqa: E402

RUN298 = reparse.RUN298
JUDGE298 = f"{RUN298}/judge"
D3_PORT = 8174  # not run.py's 8164
JUDGE_INVENTORY = HERE / "judge-inventory.json"
RESULTS = HERE / "results.json"
JUDGED = HERE / "judged.json"
B_EVALUATOR = f"{reparse.RESEARCH[1]}/pdf-core-eval-interfaces-2026-10-18/B/evaluator"
LEAKS = ("vlm", "reparse", "sonnet", "claude", "242-table", "anthropic", "plan b", "semantic_b")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def protocol(archive: Path):
    spec = importlib.util.spec_from_file_location("b_protocol", archive / reparse.B_DIR / "protocol.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def store_object(path: Path) -> bytes:
    """An object of #298's S3 stand-in from its part.1: 1 MiB blocks, each behind a 32-byte hash."""
    (part,) = glob.glob(f"{path}/*/part.1")
    blob, data, pos = Path(part).read_bytes(), b"", 0
    while pos < len(blob):
        data, pos = data + blob[pos + 32 : pos + 32 + (1 << 20)], pos + 32 + (1 << 20)
    return data


def answers(r: Path) -> dict[str, dict]:
    """Per table, its last result line, the answer file it names and whether it carries thinking
    (a thinking content block in the stream)."""
    out = {}
    for line in (r / "ledger.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row["event"] == "result":
            stem = r / "responses" / f"{row['id']}-a{row['attempt']}"
            sse = stem.with_suffix(".sse").read_text() if stem.with_suffix(".sse").exists() else ""
            if row.get("thinking_tokens") is None:  # the pilot's ledger lines predate the field
                found = re.findall(r'"thinking_tokens":(\d+)', sse)
                row["thinking_tokens"] = int(found[-1]) if found else None
            out[row["id"]] = {**row, "answer_file": str(stem.with_suffix(".txt")),
                              "thinking_blocks": sse.count('"content_block":{"type":"thinking"')
                              + sse.count('"content_block":{"type":"redacted_thinking"')}  # fmt: skip
    return out


def expanded(proto, payload: dict, keys: list[str]) -> dict:
    """protocol.map_response's own expansion of a parsed answer, before the policy maps it."""
    parsed = proto.parse(payload, keys)
    targets = []
    for target in parsed.targets:
        panels = [dict(panel_label=panel.panel_label, title=panel.title,
                       data=proto.method.normalized_panel(panel.model_dump(mode="json"))[0])
                  for panel in target.panels]  # fmt: skip
        targets.append(dict(target_key=target.target_key, caption="", conditions=target.conditions,
                            uncertainties=target.diagnostics, panels=panels))  # fmt: skip
    return {"targets": targets}


def delivered(document: dict, binding: dict) -> dict:
    """The crop's panels as canonical mapping renders them, with B's title lines."""
    from kp_canonicalization.methods.canonical_mapping import _tables

    rendered = _tables(document)
    panels, parts = [], []
    for p in binding["panels"]:
        title = document["texts"][int(p["title_ref"].rsplit("/", 1)[1])]["text"]
        table = document["tables"][int(p["table_ref"].rsplit("/", 1)[1])]
        assert table["self_ref"] == p["table_ref"]
        markdown = rendered[p["table_ref"]]
        parts.append(f"{title}\n\n{markdown}" if title else markdown)
        panels.append({"table_ref": p["table_ref"], "title": title, "markdown": markdown,
                       "rows": table["data"]["num_rows"], "cols": table["data"]["num_cols"],
                       "cells": len(table["data"]["table_cells"]),
                       "grid": [[c["text"] for c in sorted(table["data"]["table_cells"],
                                                           key=lambda c: c["start_col_offset_idx"])
                                 if c["start_row_offset_idx"] == row]
                                for row in range(table["data"]["num_rows"])]})  # fmt: skip
    return {"panels": panels, "markdown": "\n\n".join(parts)}


@lru_cache(maxsize=1)  # the inventory keeps a paper's tables together
def assembly_of(archive: Path, paper: str) -> bytes:
    """The assembly #298's content object of a paper was mapped from: the one stored assembly
    whose tables canonical mapping renders to the content's table blocks, byte for byte. Paper 14
    is run1-p14's (#298 README § Rerun)."""
    from kp_canonicalization.methods.canonical_mapping import _tables

    content = json.loads((archive / RUN298 / "content" / f"{paper}.json").read_text())
    blocks = {b["ref"]: b["markdown"] for b in content["blocks"] if b["ref"].startswith("#/tables/")}
    uid = content["revision"]["document_uid"]
    run = "run1-p14" if paper == "14" else "run1"
    found = []
    for path in glob.glob(str(archive / RUN298 / f"{run}/s3/*/documents/{uid}/items/*/assembly.json")):
        raw = store_object(Path(path))
        rendered = _tables(json.loads(raw)["document"])
        if all(rendered.get(ref) == markdown for ref, markdown in blocks.items()):
            found.append(raw)
    assert len(found) == 1, f"paper {paper}: {len(found)} assemblies render its content"
    return found[0]


def writeback(archive: Path, r: Path) -> None:
    from docling_core.types.doc.document import DoclingDocument

    proto = protocol(archive)
    inv = json.loads((r / "inventory.json").read_text())["tables"]
    got = answers(r)
    out = r / "writeback"
    out.mkdir(exist_ok=True)
    records = {}
    for t in [t for t in inv if t["group"] != "B"]:
        raw = assembly_of(archive, t["paper"])
        asm = json.loads(raw)
        record = {"id": t["id"], "assembly_sha256": sha(raw)}
        answer = got.get(t["id"])
        if not answer or answer["parse"] != "valid":
            records[t["id"]] = {**record, "state": "no_valid_answer"}
            continue
        key, payload = t["target_key"], proto.loads(Path(answer["answer_file"]).read_text())
        baseline = DoclingDocument.model_validate(asm["document"])
        try:
            doc, bindings = proto.policy.map_preserving_ownership(baseline, expanded(proto, payload, [key]),
                                                                 t["page"], [key])  # fmt: skip
        except Exception as error:  # B's refusal is the result
            records[t["id"]] = {**record, "state": f"refused:{type(error).__name__}", "reason": str(error)[:200]}
            continue
        if set(proto.adapter.inventory(baseline, t["page"])) == {key}:
            same, _ = proto.map_response(baseline, payload, t["page"], [key])
            assert same.model_dump(mode="json") == doc.model_dump(mode="json"), t["id"]
            record["page_check"] = "equal to protocol.map_response"
        document = doc.model_dump(mode="json")
        (out / f"{t['id']}-document.json").write_text(json.dumps(document))
        records[t["id"]] = {**record, "state": "mapped", **delivered(document, bindings[0]),
                            "caption": bindings[0]["caption_ownership"]["status"]}  # fmt: skip
    sol = {f"B-{j['name']}": j for j in json.loads((archive / reparse.SOL).read_text())["jobs"]}
    pages: dict[str, list[str]] = {}
    for tid, job in sol.items():
        pages.setdefault(job["page_name"], []).append(tid)
    for page, members in pages.items():
        job = sol[members[0]]
        baseline_path = reparse.found(archive, job["baseline"])
        assert sha(baseline_path.read_bytes()) == job["baseline_sha256"], page
        missing = [m for m in members if got.get(m, {}).get("parse") != "valid"]
        if missing:  # B: a failed or missing target withholds the whole page
            for m in members:
                records[m] = {"id": m, "state": "no_valid_answer" if m in missing else "page_withheld"}
            continue
        keys = [sol[m]["target_key"] for m in members]
        payload = {"targets": [proto.loads(Path(got[m]["answer_file"]).read_text())["targets"][0]
                               for m in members]}  # fmt: skip
        baseline = DoclingDocument.model_validate_json(baseline_path.read_text())
        try:
            doc, bindings = proto.map_response(baseline, payload, job["physical_page"], keys)
        except Exception as error:
            for m in members:
                records[m] = {"id": m, "state": f"refused:{type(error).__name__}", "reason": str(error)[:200]}
            continue
        markdown = proto.adapter.export_markdown(doc, bindings)
        dest = out / "pages" / page
        dest.mkdir(parents=True, exist_ok=True)
        document = doc.model_dump(mode="json")
        (dest / "document.json").write_text(json.dumps(document, ensure_ascii=False, indent=2))
        (dest / "bindings.json").write_text(json.dumps(bindings, ensure_ascii=False, indent=2))
        (dest / "document.md").write_text(markdown)
        for m in members:
            (binding,) = (b for b in bindings if b["target_key"] == sol[m]["target_key"])
            (out / f"{m}-document.json").write_text(json.dumps(document))
            records[m] = {"id": m, "state": "mapped", "page": page, **delivered(document, binding),
                          "caption": binding["caption_ownership"]["status"]}  # fmt: skip
    for tid, rec in records.items():
        (out / f"{tid}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1))
    print(json.dumps(dict(Counter(r["state"] for r in records.values())),
                     sort_keys=True), sum(len(r.get("panels", [])) > 1 for r in records.values()), "multi-panel")


# --- d3 ------------------------------------------------------------------------------------------


def d3_inputs(crop: bytes, document: dict) -> list[bytes]:
    outcome = json.dumps({"method_ref": {"id": "table-status", "version": 1}}).encode()
    return [crop, outcome, json.dumps({"document": document}).encode()]


def ask(key: str, body: dict) -> str:
    request = urllib.request.Request(f"http://127.0.0.1:{D3_PORT}/v1/systemone", data=json.dumps(body).encode(),
                                     headers={"authorization": f"Bearer {key}",
                                              "content-type": "application/json"})  # fmt: skip
    with urllib.request.urlopen(request, timeout=600) as reply:
        return reply.read().decode()


def judged(key: str, item: dict, inputs: list[bytes], reconstruction: str | None = None) -> dict:
    from kp_canonicalization.methods import d3_check

    body = d3_check.request(item, inputs)
    if reconstruction is not None:
        body["state"]["reconstruction"] = reconstruction
    started = time.monotonic()
    content = ask(key, body)
    signal = d3_check.parse(item, inputs, content).signals["d3"]
    return {"score": signal["score"], "p": signal["p"], "disputed": signal["p"] <= signal["t_d"],
            "seconds": round(time.monotonic() - started, 2),
            "reconstruction_sha256": sha(body["state"]["reconstruction"].encode())}  # fmt: skip


def d3(archive: Path, r: Path, package: Path, python: Path) -> None:
    from kp_canonicalization.methods import d3_check

    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", D3_PORT)) == 0:
            raise SystemExit(f"port {D3_PORT} is taken")
    key = secrets.token_hex(16)
    log = open(r / "d3-server.log", "a")
    server = subprocess.Popen(
        [str(python), str(package / "d3_server.py"), "--device", "mps", "--batch-size", "1", "--port", str(D3_PORT)],
        env={**os.environ, "DECISION_API_KEY": key, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
             "PYTORCH_ENABLE_MPS_FALLBACK": "0"},
        stdout=log, stderr=subprocess.STDOUT,
    )  # fmt: skip
    try:
        for _ in range(900):
            if server.poll() is not None:
                raise SystemExit("d3 server exited; see d3-server.log")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{D3_PORT}/health", timeout=2):
                    break
            except OSError:
                time.sleep(1)
        else:
            raise SystemExit("d3 server not ready after 900 s")
        models = urllib.request.Request(f"http://127.0.0.1:{D3_PORT}/v1/models",
                                        headers={"authorization": f"Bearer {key}"})  # fmt: skip
        with urllib.request.urlopen(models, timeout=30) as reply:
            served = json.loads(reply.read())
        print("d3 ready", json.dumps(served)[:300], flush=True)
        inv = {t["id"]: t for t in json.loads((r / "inventory.json").read_text())["tables"]}
        rows = []
        for tid, t in inv.items():
            crop = (r / "crops" / f"{tid}.png").read_bytes()
            rec = json.loads((r / "writeback" / f"{tid}.json").read_text())
            if t["group"] != "B":  # the positive control: #298's own table
                document = json.loads(assembly_of(archive, t["paper"]))["document"]
                item = {"target_ref": t["ref"]}
                row = {"id": tid, "kind": "original", **judged(key, item, d3_inputs(crop, document))}
                row["d3_p_298"] = t["d3_p"]
                rows.append(row)
                print(json.dumps(row), flush=True)
            if rec["state"] != "mapped":
                continue
            document = json.loads((r / "writeback" / f"{tid}-document.json").read_text())
            inputs = d3_inputs(crop, document)
            for n, panel in enumerate(rec["panels"]):
                row = {"id": tid, "kind": "panel", "panel": n,
                       **judged(key, {"target_ref": panel["table_ref"]}, inputs)}  # fmt: skip
                rows.append(row)
                print(json.dumps(row), flush=True)
            if len(rec["panels"]) > 1:
                doc = d3_check._document(inputs[2])
                joined = "\n\n".join(
                    (f"{p['title']}\n\n" if p["title"] else "")
                    + doc.tables[int(p["table_ref"].rsplit("/", 1)[1])].export_to_markdown(doc)
                    for p in rec["panels"])  # fmt: skip
                row = {"id": tid, "kind": "joined",
                       **judged(key, {"target_ref": rec["panels"][0]["table_ref"]}, inputs, joined)}  # fmt: skip
                rows.append(row)
                print(json.dumps(row), flush=True)
        (r / "d3.json").write_text(json.dumps({"served": served, "rows": rows}, indent=1) + "\n")
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()




# --- results -------------------------------------------------------------------------------------


def status_of(rows: list[dict]) -> str | None:
    """The crop's status from its panels' d3 rows: disputed when any panel is (each panel is its
    own table node, checked on its own), unverified when none is; None without a judged panel."""
    panels = [r for r in rows if r["kind"] == "panel"]
    return None if not panels else "disputed" if any(r["disputed"] for r in panels) else "unverified"


def retest(records: dict[str, dict], twins: dict[str, str]) -> dict[str, dict]:
    """Per B crop read twice (as itself and as its #298 twin): do the two answers agree cell by cell?"""
    out = {}
    for b, t in sorted(twins.items()):
        x, y = records.get(b, {}), records.get(t, {})
        if x.get("state") != "mapped" or y.get("state") != "mapped":
            out[b] = {"twin": t, "comparable": False}
            continue
        gx, gy = [p["grid"] for p in x["panels"]], [p["grid"] for p in y["panels"]]
        shapes = [[len(row) for row in g] for g in gx] == [[len(row) for row in g] for g in gy]
        differing = (sum(a != b for g1, g2 in zip(gx, gy, strict=True) for r1, r2 in zip(g1, g2, strict=True)
                         for a, b in zip(r1, r2, strict=True)) if shapes else None)  # fmt: skip
        digits = (sum(re.findall(r"\d+", a) != re.findall(r"\d+", b) for g1, g2 in zip(gx, gy, strict=True)
                      for r1, r2 in zip(g1, g2, strict=True) for a, b in zip(r1, r2, strict=True))
                  if shapes else None)  # fmt: skip
        out[b] = {"twin": t, "comparable": True, "panels": [len(gx), len(gy)], "same_shape": shapes,
                  "cells_differing": differing, "cells_digits_differing": digits, "identical": gx == gy}  # fmt: skip
    return out


def results(archive: Path, r: Path) -> None:
    inv = json.loads((r / "inventory.json").read_text())
    tables = inv["tables"]
    counts = json.loads((r / "counts.json").read_text())
    got = answers(r)
    spent = 0
    for line in (r / "ledger.jsonl").read_text().splitlines():
        row = json.loads(line)
        if row["event"] == "result":
            spent += reparse.charged(row["id"], row, counts)
    records = {t["id"]: json.loads((r / "writeback" / f"{t['id']}.json").read_text()) for t in tables}
    d3rows = json.loads((r / "d3.json").read_text())["rows"]
    by_id: dict[str, list[dict]] = {}
    for row in d3rows:
        by_id.setdefault(row["id"], []).append(row)
    out = []
    for t in tables:
        a, rec, rows = got.get(t["id"]), records[t["id"]], by_id.get(t["id"], [])
        control = next((x for x in rows if x["kind"] == "original"), None)
        joined = next((x for x in rows if x["kind"] == "joined"), None)
        out.append({
            "id": t["id"], "group": t["group"], "sent": a is not None,
            **({k: a.get(k) for k in ("outcome", "stop_reason", "parse", "latency_s", "input_tokens",
                                       "output_tokens", "thinking_tokens", "thinking_blocks")} if a else {}),
            "writeback": rec["state"], "panels": len(rec.get("panels", [])), "caption": rec.get("caption"),
            "markdown_sha256": sha(rec["markdown"].encode()) if "markdown" in rec else None,
            "d3_p_panels": [round(x["p"], 6) for x in rows if x["kind"] == "panel"],
            "d3_p_joined": joined and round(joined["p"], 6),
            "disputed_joined": joined and joined["disputed"],
            "status": status_of(rows),
            "control": control and {"p": round(control["p"], 6), "p_298": t["d3_p"],
                                    "diff": round(abs(control["p"] - t["d3_p"]), 6)},
        })  # fmt: skip
    twins = {t["id"]: t["same_table_298"] for t in tables if t["group"] == "B" and t.get("same_table_298")}
    inv298 = {t["id"]: t for t in json.loads((reparse.V298 / "inventory.json").read_text())["tables"]}
    controls = [x["control"] for x in out if x["control"]]

    def group_summary(rows: list[dict]) -> dict:
        return {"n": len(rows), "sent": sum(x["sent"] for x in rows),
                "valid": sum(x.get("parse") == "valid" for x in rows),
                "mapped": sum(x["writeback"] == "mapped" for x in rows),
                "multi_panel": sum(x["panels"] > 1 for x in rows),
                "with_thinking": sum(bool(x.get("thinking_blocks")) for x in rows),
                "disputed": sum(x["status"] == "disputed" for x in rows),
                "unverified": sum(x["status"] == "unverified" for x in rows),
                "not_checked": sum(x["status"] is None for x in rows),
                "disputed_joined": sum(bool(x["disputed_joined"]) for x in rows)}  # fmt: skip

    summary = {
        "spent_usd": round(spent / 1e6, 6),
        "groups": {g: {"all": group_summary([x for x in out if x["group"] == g]),
                       "single_panel": group_summary([x for x in out if x["group"] == g and x["panels"] <= 1])}
                   for g in ("fail", "pass", "B")},  # fmt: skip
        "multi_panel": [x["id"] for x in out if x["panels"] > 1],
        "not_mapped": {x["id"]: x["writeback"] for x in out if x["writeback"] != "mapped"},
        "thinking": {"answers_with_thinking": [x["id"] for x in out if x.get("thinking_blocks")],
                     "thinking_tokens_reported": sum(x.get("thinking_tokens") or 0 for x in out)},
        "control": {"n": len(controls), "max_diff": max((c["diff"] for c in controls), default=None),
                    "status_agrees": sum((c["p"] <= 0.306418651215859) == (c["p_298"] <= 0.306418651215859)
                                         for c in controls)},
        "html_in_298": sum(t.get("form") == "html" for t in tables if t["group"] != "B"),
        "retest": retest(records, twins),
        "twin_status_in_298": {b: inv298[t]["status"] for b, t in twins.items()},
    }  # fmt: skip
    RESULTS.write_text(json.dumps({"summary": summary, "tables": out}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


# --- the judges ----------------------------------------------------------------------------------


def selfcheck(out: Path, inventory: dict, excluded: list[str]) -> int:
    """Every packed table once, its images and material equal the inventory's hashes, nothing
    excluded is packed, and no pack's frame (paths, titles) or task text names the parser."""
    seen = Counter()
    for pack in sorted((out / "packs").glob("first-*.md")):  # later rounds repeat ids
        for line in pack.read_text().splitlines():
            if line.startswith("## "):
                seen[line.split()[1]] += 1
            if line.startswith(("# Pack", "Instructions", "- Page image", "- Zoomed", "- Write")):
                assert not any(w in line.lower() for w in LEAKS), f"{pack.name}: {line}"
    tables = {t["id"]: t for t in inventory["tables"]}
    assert set(seen) == set(tables) and set(seen.values()) == {1}, "a table is missing or twice"
    assert not set(excluded) & set(seen), "an excluded table is packed"
    for tid, t in tables.items():
        for kind, digest in t["images"].items():
            assert sha((out / "tables" / f"{tid}-{kind}.png").read_bytes()) == digest, (tid, kind)
        assert sha((out / "tables" / f"{tid}.json").read_bytes()) == t["material_sha256"], tid
    task = (out / "judge-task.md").read_text().lower()
    assert not any(w in task for w in LEAKS), "the task text names the parser"
    assert not any(w in str(out).lower() for w in LEAKS), "the directory names the parser"
    return len(seen)


def packs(archive: Path, r: Path, out: Path) -> None:
    """The 55's judge material: #298's images and text layer, the delivered crop in place of
    #298's table; #82's pack() over it; then B's 7 for the session with B's rubric."""
    judge = r / "judge"
    if not out.exists():
        judge.mkdir(exist_ok=True)
        out.symlink_to(judge)
    assert out.resolve() == judge.resolve(), f"{out} is not a link to {judge}"
    j298 = archive / JUDGE298
    (out / "tables").mkdir(exist_ok=True)
    shutil.copyfile(j298 / "keycomp.json", out / "keycomp.json")
    inv298 = {t["id"]: t for t in json.loads((reparse.V298 / "inventory.json").read_text())["tables"]}
    results_ = {t["id"]: t for t in json.loads(RESULTS.read_text())["tables"]}
    rows, excluded = [], []
    for t in json.loads((r / "inventory.json").read_text())["tables"]:
        if t["group"] == "B":
            continue
        rec = json.loads((r / "writeback" / f"{t['id']}.json").read_text())
        if rec["state"] != "mapped":
            excluded.append(t["id"])
            continue
        for kind, digest in inv298[t["id"]]["images"].items():
            src = j298 / "tables" / f"{t['id']}-{kind}.png"
            assert sha(src.read_bytes()) == digest, (t["id"], kind)
            shutil.copyfile(src, out / "tables" / src.name)
        material = json.loads((j298 / "tables" / f"{t['id']}.json").read_text())
        assert sha((j298 / "tables" / f"{t['id']}.json").read_bytes()) == inv298[t["id"]]["material_sha256"]
        material["markdown"] = rec["markdown"]
        grid = Counter(" ".join(c.split()) for p in rec["panels"] for row in p["grid"] for c in row if c.strip())
        rendered = sum((p82.markdown_cells(p["markdown"]) for p in rec["panels"]), Counter())
        (out / "tables" / f"{t['id']}.json").write_text(json.dumps(material, ensure_ascii=False, indent=1))
        rows.append({"id": t["id"], "kind": "table", "group_298": t["group"],
                     "grid_cells": sum(p["cells"] for p in rec["panels"]), "panels": len(rec["panels"]),
                     "status": results_[t["id"]]["status"], "form": "markdown",
                     "markdown_sha256": sha(rec["markdown"].encode()), "markdown_matches_grid": rendered == grid,
                     "material_sha256": sha((out / "tables" / f"{t['id']}.json").read_bytes()),
                     "images": inv298[t["id"]]["images"]})  # fmt: skip
    inventory = {"source": "#242: #298's 55 decidable disputed tables, each crop's answer written back by B's "
                           "write-back; #298's images, text layer and caption",
                 "tables": rows, "excluded_not_delivered": excluded,
                 "counts": {"packed": len(rows), "excluded": len(excluded),
                            "multi_panel": sum(t["panels"] > 1 for t in rows),
                            "markdown_matches_grid": sum(t["markdown_matches_grid"] for t in rows)}}  # fmt: skip
    JUDGE_INVENTORY.write_text(json.dumps(inventory, indent=1) + "\n")
    p82.INVENTORY = JUDGE_INVENTORY
    for old in (out / "packs").glob("first-*.md"):
        old.unlink()
    p82.pack(out, "first", [])
    print("self-check:", selfcheck(out, inventory, excluded), "tables packed once;", len(excluded), "excluded")
    bpack(archive, r, out.parent / f"{out.name}-b")


B_TASK = """# Evaluation of seven table reconstructions (B's frozen manual evaluator)

You evaluate seven table reconstructions, delivered on five pages, against their source crops,
with B's frozen rubric and worksheets. Read only this file, the files it names and the images
they name. Do not open any other file of the repository or of the archive.

- Rubric: `{rubric}`. Apply it as written; where a case is not covered, say what you did.
- Worksheets (templates; never edit them): {worksheets}
- Per page, the delivery: `document.json` (the saved Core), `bindings.json` (per target: the
  panels' table refs, `semantic_provider` and `semantic_panels`, caption ownership) and
  `document.md` (the rendered Markdown), beside `baseline.json` (the page before the write-back)
  and the source PDF page:
{pages}
- Source crops, one per job (the job name is the file name): `{crops}`. The worksheets'
  `registered_source_crop` and `source_image` paths name these same images (same sha256) at an
  old location that no longer exists; read the crop here instead.

Fill a copy of each worksheet under `{results}`, same file name, with every observation the
rubric asks for. Then add to the copy a top-level `result`:

```json
{{"passed": false, "numeric_correct": 0, "numeric_denominator": 0, "extra_numeric": 0,
  "error_count": 0, "comparisons_passed": 0, "comparisons_denominator": 0,
  "structure_review_complete": true, "overall_status": "pass|partial|fail", "rationale": ""}}
```

(for `table-math.json`: `{{"passed": false, "correct": 0, "denominator": 4, "rationale": ""}}`;
for `collateral.json`, one such object per collateral job under `result`, keyed by job).

When done, reply with one line per worksheet, `name passed numeric_correct/numeric_denominator
comparisons_passed/comparisons_denominator`, and nothing else.
"""


def bpack(archive: Path, r: Path, out: Path) -> None:
    judge = r / "judge-b"
    if not out.exists():
        judge.mkdir(exist_ok=True)
        out.symlink_to(judge)
    assert out.resolve() == judge.resolve()
    evaluator = archive / B_EVALUATOR
    (out / "worksheets").mkdir(exist_ok=True)
    (out / "crops").mkdir(exist_ok=True)
    (out / "results").mkdir(exist_ok=True)
    shutil.copyfile(evaluator / "rubric.md", out / "rubric.md")
    jobs = {j["name"]: j for j in json.loads((archive / reparse.SOL).read_text())["jobs"]}
    names, covered = [], []
    for f in sorted(evaluator.glob("*.json")):
        sheet = json.loads(f.read_text())
        if sheet.get("in_seven_call_round") is False:  # G1-T03: not attempted by the seven calls
            continue
        shutil.copyfile(f, out / "worksheets" / f.name)
        names.append(f.name)
        covered += [sheet["job"]] if sheet.get("job") else [k for k in sheet if k in jobs]
    assert sorted(covered) == sorted(jobs), f"the worksheets do not cover each job once: {covered}"
    pages = sorted(p.name for p in (r / "writeback" / "pages").iterdir())
    pdfs = {}
    for page in pages:
        shutil.copytree(r / "writeback" / "pages" / page, out / "pages" / page, dirs_exist_ok=True)
        (job,) = {j["baseline"]: j for j in jobs.values() if j["page_name"] == page}.values()
        shutil.copyfile(reparse.found(archive, job["baseline"]), out / "pages" / page / "baseline.json")
        pdf = archive / reparse.CORPUS / job["source_path"].rsplit("/", 1)[1]
        assert sha(pdf.read_bytes()) == job["source_sha256"], page
        pdfs[page] = (pdf, job["physical_page"])
    for name, job in jobs.items():
        crop = (r / "crops" / f"B-{name}.png").read_bytes()
        assert sha(crop) == job["image_sha256"], name
        (out / "crops" / f"{name}.png").write_bytes(crop)
    task = B_TASK.format(rubric=out / "rubric.md",
                         worksheets=", ".join(f"`{out / 'worksheets' / n}`" for n in names),
                         pages="\n".join(f"  - `{out / 'pages' / p}/`, source page {pdfs[p][1]} of `{pdfs[p][0]}`"
                                         for p in pages),
                         crops=out / "crops", results=out / "results")  # fmt: skip
    (out / "task.md").write_text(task)
    assert not any(w in (task + str(out)).lower() for w in LEAKS), "B's task names the parser"
    print(f"B pack: {len(names)} worksheets, {len(pages)} pages, task {out / 'task.md'}")


def need_second(first: dict[str, dict], status: dict[str, str], passed_298: set[str]) -> list[str]:
    """Criteria §6's second round (every first pass and not_a_table, every fail on an
    `unverified` table or with a wrong key comparison, the seeded fail sample) plus #298's own
    addition: every first-round fail of a table #298 passed."""
    fails = [i for i, v in first.items() if v["verdict"] == "fail"]
    targeted = {i for i in fails if status[i] == "unverified"
                or any(k["result"] == "wrong" for k in first[i]["key_comparisons"])}  # fmt: skip
    return sorted({i for i, v in first.items() if v["verdict"] == "pass" or v["bucket"] == "not_a_table"}
                  | set(p82.second_fail_sample(fails)) | targeted | (set(fails) & passed_298))  # fmt: skip


def passed_298() -> set[str]:
    return {t["id"] for t in json.loads((reparse.V298 / "compare.json").read_text())["tables"]
            if t["per_row"][1] == "pass"}  # fmt: skip


def second(out: Path) -> None:
    inv = json.loads(JUDGE_INVENTORY.read_text())
    first = {t["id"]: s82.load(out / "verdicts/first" / f"{t['id']}.json") for t in inv["tables"]}
    print(" ".join(need_second(first, {t["id"]: t["status"] for t in inv["tables"]}, passed_298())))


def final_verdicts(out: Path, ids: list[str], status: dict[str, str], passed: set[str]) -> dict[str, dict]:
    """Each table's final reading: the first, unless a required second disagrees on the outcome;
    then the settled third (missing: owed). Checks criteria §4's verdict rule on each."""
    first = {i: s82.load(out / "verdicts/first" / f"{i}.json") for i in ids}
    final = {}
    for i in ids:
        v = first[i]
        if i in need_second(first, status, passed):
            b = s82.load(out / "verdicts/second" / f"{i}.json")
            if (v["bucket"] or v["verdict"]) != (b["bucket"] or b["verdict"]):
                v = {**s82.load(out / "verdicts/settled" / f"{i}.json"), "settled": True}
        if v["bucket"] is None and v["verdict"] in ("pass", "fail") and v["errors_complete"]:
            share = len(v["errors"]) / v["data_points"]
            assert (v["verdict"] == "pass") == (share <= (0.05 if v["q13"] == "complex" else 0)), i
        final[i] = v
    return final


def outcome(v: dict | None, cellwise: bool = False) -> str:
    """A table's outcome; a crop with no delivered table is `not_delivered`, counted as a fail."""
    if v is None:
        return "not_delivered"
    if v["bucket"] or v["verdict"] not in ("pass", "fail"):
        return v["bucket"] or v["verdict"]
    return "pass" if (v["pass_cellwise"] if cellwise else v["verdict"] == "pass") else "fail"


def tally(rows: list[dict]) -> dict:
    """Pass rates over the whole group (a not-delivered crop is in the denominator), and the moves
    against #298's reading of the same table."""
    n = len(rows)
    return {"n": n,
            "pass": sum(x["per_row"] == "pass" for x in rows),
            "pass_cellwise": sum(x["cellwise"] == "pass" for x in rows),
            "not_delivered": sum(x["per_row"] == "not_delivered" for x in rows),
            "moves": dict(Counter(f"{x['per_row_298']}->{x['per_row']}" for x in rows)),
            "moves_cellwise": dict(Counter(f"{x['cellwise_298']}->{x['cellwise']}" for x in rows))}  # fmt: skip


def score(out: Path) -> None:
    inv = json.loads(JUDGE_INVENTORY.read_text())
    tables = {t["id"]: t for t in inv["tables"]}
    final = final_verdicts(out, list(tables), {i: t["status"] for i, t in tables.items()}, passed_298())
    c298 = {t["id"]: t for t in json.loads((reparse.V298 / "compare.json").read_text())["tables"]}
    rows = []
    for i in sorted([*tables, *inv["excluded_not_delivered"]]):
        v = final.get(i)
        rows.append({"id": i, "group_298": c298[i]["per_row"][1], "panels": tables.get(i, {}).get("panels", 0),
                     "status": tables.get(i, {}).get("status"),
                     "per_row": outcome(v), "cellwise": outcome(v, True),
                     "per_row_298": c298[i]["per_row"][1], "cellwise_298": c298[i]["cellwise"][1],
                     "q13": v and v["q13"], "errors": v and dict(Counter(e["type"] for e in v["errors"])),
                     "data_points": v and v["data_points"], "settled": bool(v and v.get("settled"))})  # fmt: skip
    summary = {scope: {g: tally([x for x in rows if x["group_298"] == g and keep(x)]) for g in ("fail", "pass")}
               | {"all": tally([x for x in rows if keep(x)])}
               for scope, keep in (("all", lambda x: True), ("single_panel", lambda x: x["panels"] <= 1))}  # fmt: skip
    summary["status_by_outcome"] = dict(Counter(f"{x['status']}/{x['per_row']}" for x in rows))
    JUDGED.write_text(json.dumps({"summary": summary, "tables": rows}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    command, args = sys.argv[1], [Path(a).expanduser() for a in sys.argv[2:]]
    if command == "writeback":
        writeback(*args[:2])
    elif command == "d3":
        d3(*args[:4])
    elif command == "results":
        results(*args[:2])
    elif command == "packs":
        packs(*args[:3])
    elif command == "pack":  # the later rounds: second, then settled
        p82.INVENTORY = JUDGE_INVENTORY
        p82.pack(args[0], sys.argv[3], sys.argv[4:])
    elif command == "second":
        second(args[0])
    elif command == "score":
        score(args[0])
    else:
        sys.exit(f"unknown command {command!r}: writeback, d3, results, packs, pack, second or score")
