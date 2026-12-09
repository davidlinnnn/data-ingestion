"""#512: the 21 Processing Results #233 registered (the corpus #81 maps), mapped by the slimmed
canonical-mapping and validated, with #81's per-paper run and its two negative controls, then
each content read by path for the fields #512 removed.

    uv run python docs/validation/512/corpus.py RUN OUT

RUN and OUT as for docs/validation/81/map_corpus.py, whose paper() this runs; #81's
evidence.json is left as recorded on 2026-11-24. Writes corpus.json here: per paper #81's row,
the removed fields found at their paths (each list must be empty), the input boxes docling gave
from the top left, the delivered boxes whose top is not above their bottom, and the fields the
Processing Result still holds (the content leaves them out, the result keeps them).

#233's summaries predate `overview_text` (#383), which today's SCHEMA requires, so untouched dev
refuses them too (`enrichments.N.content.overview_text`). Each is given the value the
document-summary method writes now, joined() of its overview sentences, and counted.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "81"))
import map_corpus  # noqa: E402

from kp_canonicalization.methods.document_summary import joined  # noqa: E402
from kp_canonicalization.ports.object_store import S3ObjectStore  # noqa: E402

BOX = {"l", "t", "r", "b"}
NATIVE = ("texts", "tables", "pictures", "key_value_items", "form_items")


def locators(content: dict) -> list[dict]:
    found = []
    for block in content["blocks"]:
        found += block["locators"]
        for entry in block.get("native_text", []):
            found += entry["locators"]
    for omitted in content["omitted"]:
        found += omitted.get("locators", [])
    return found


def removed(content: dict) -> dict[str, list[str]]:
    """Each removed field where the old schema had it; every list must be empty."""
    boxes = [loc["bbox"] for loc in locators(content) if "bbox" in loc]
    es = content["enrichments"]
    return {
        "bbox other than {l,t,r,b}": sorted({",".join(sorted(b)) for b in boxes if set(b) != BOX}),
        "method_ref other than {id,version}": [e["item_id"] for e in es
                                               if set(e["method_ref"]) != {"id", "version"}],
        "evidence_refs or signals": [e["item_id"] for e in es
                                     if {"evidence_refs", "signals"} & set(e)],
        "table-status content other than {grid}": [
            e["item_id"] for e in es if e["method_ref"]["id"] == "table-status"
            and set(e["content"]) != {"grid"}],
        "runtime_identity": ["processing"] if "runtime_identity" in content["processing"] else [],
        "methods other than {id,version,components}": [
            m["id"] for m in content["processing"]["methods"]
            if set(m) != {"id", "version", "components"}],
        "artifact kind other than page_image, picture_image": [
            a["ref"] for a in content["artifacts"]
            if a["kind"] not in ("page_image", "picture_image")],
    }  # fmt: skip


FILLED: list[str] = []  # the request ids whose summary was given its overview_text


async def whole(store: S3ObjectStore, result: dict) -> dict:
    result = await WHOLE(store, result)
    for e in result["enrichments"]:
        summary = e["content"]
        if e["method_ref"]["id"] == "document-summary" and summary and "overview_text" not in summary:
            summary["overview_text"] = joined([o["text"] for o in summary["overview"]])
            FILLED.append(result["request"]["request_id"])
    return result


WHOLE, map_corpus.whole = map_corpus.whole, whole


async def paper(store: S3ObjectStore, request_id: str, out: Path, index: str) -> dict:
    row = await map_corpus.paper(store, request_id, out, index)
    if row["outcome"] != "valid":
        return row
    result = json.loads(await store.get(f"requests/{request_id}/result.json"))
    document = json.loads(await store.get(result["native"]["assembly_ref"]))["document"]
    content = json.loads((out / f"{index}.json").read_bytes())
    provs = [p for c in NATIVE for n in document.get(c, []) for p in n.get("prov", [])]
    boxes = [loc["bbox"] for loc in locators(content) if "bbox" in loc]
    es = result["enrichments"]
    return row | {
        "removed_found": removed(content),
        "input_boxes": len(provs),
        "input_boxes_top_left": sum(1 for p in provs if p["bbox"]["coord_origin"] == "TOPLEFT"),
        "delivered_boxes": len(boxes),
        "delivered_top_not_above_bottom": sum(1 for b in boxes if b["t"] <= b["b"]),
        "result_keeps": {
            "module_digest": sum(1 for m in result["profile"]["methods"] if "module_digest" in m),
            "runtime_identity": "runtime_identity" in result["profile"],
            "method_ref_digest": sum(1 for e in es if "digest" in e["method_ref"]),
            "signals_nonempty": sum(1 for e in es if e["signals"]),
            "evidence_refs_nonempty": sum(1 for e in es if e["evidence_refs"]),
            "table_status_html": sum(1 for e in es if e["method_ref"]["id"] == "table-status"
                                     and e["content"] and "html" in e["content"]),
        },  # fmt: skip
    }


async def main(argv: list[str]) -> int:
    run, out = Path(argv[0]).expanduser(), Path(argv[1]).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    state = json.loads((run / "requests.json").read_text())
    before = json.loads((HERE.parent / "81/evidence.json").read_text())
    clone = Path(tempfile.mkdtemp(prefix="kp-s3-512-"))
    shutil.copytree(run / "s3", clone / "s3")
    name, port = map_corpus.s3_up(clone / "s3")
    try:
        os.environ |= {"KP_S3_ENDPOINT": f"http://127.0.0.1:{port}", "KP_S3_BUCKET": state["bucket"],
                       "AWS_ACCESS_KEY_ID": "kpdev", "AWS_SECRET_ACCESS_KEY": "kpdev-secret"}  # fmt: skip
        store = S3ObjectStore.from_env()
        rows = {}
        for index, entry in state["papers"].items():
            rows[index] = {"sha256": entry["sha256"]} | await paper(
                store, entry["request_id"], out, index
            )
            print(index, rows[index]["outcome"], flush=True)
    finally:
        subprocess.run(["docker", "stop", name], capture_output=True)
        shutil.rmtree(clone)
    (HERE / "corpus.json").write_text(json.dumps(rows, indent=1) + "\n")
    valid = [r for r in rows.values() if r["outcome"] == "valid"]
    checks = {
        "papers": len(rows),
        "summaries given overview_text (#383)": len(FILLED),
        "all valid": len(valid) == len(rows),
        "controls refused": all(r["negative_controls"] == {"COVERAGE": "COVERAGE",
                                "REFERENCE_UNLISTED": "REFERENCE_UNLISTED"} for r in valid),
        "no removed field": all(not any(r["removed_found"].values()) for r in valid),
        "blocks and enrichments as #81": all(
            (r["blocks"], r["enrichments"]) == (before[i]["blocks"], before[i]["enrichments"])
            for i, r in rows.items() if r["outcome"] == "valid"),
        "input boxes top-left": sum(r["input_boxes_top_left"] for r in valid),
        "delivered boxes": sum(r["delivered_boxes"] for r in valid),
        "delivered top not above bottom": sum(r["delivered_top_not_above_bottom"] for r in valid),
        "result keeps digests, runtime, signals": all(
            r["result_keeps"]["module_digest"] and r["result_keeps"]["runtime_identity"]
            and r["result_keeps"]["method_ref_digest"] for r in valid),
        "result signals / evidence_refs / html (sums)": [
            sum(r["result_keeps"][k] for r in valid)
            for k in ("signals_nonempty", "evidence_refs_nonempty", "table_status_html")],
    }  # fmt: skip
    print(json.dumps(checks, indent=1), flush=True)
    ok = checks["all valid"] and checks["controls refused"] and checks["no removed field"]
    return 0 if ok and checks["blocks and enrichments as #81"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
