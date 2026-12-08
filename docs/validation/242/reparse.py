"""#242: the tables d3 flags, re-parsed by Claude Sonnet 5.5 from the cropped page image.

    .venv/bin/python docs/validation/242/reparse.py prepare ARCHIVE R
    .venv/bin/python docs/validation/242/reparse.py count ARCHIVE R
    .venv/bin/python docs/validation/242/reparse.py run ARCHIVE R CAP_USD [LIMIT] [--dry-run]
    .venv/bin/python docs/validation/242/reparse.py estimate R

ARCHIVE is the research archive (~/archive), R this ticket's raw directory; both outside git. `count`
and `run` read ANTHROPIC_API_KEY (`set -a; . ~/.config/kp-dev/anthropic.env; set +a` in the same
shell command) and send only pages of the 20 public corpus papers.

`prepare` fixes the input once: #298's 55 decidable `disputed` tables (38 per-row fails, 17
passes), each with the crop table-status registered as evidence (the page image at 144 dpi cut to
the layout box, the image d3 judged), read back from #298's object store and checked against the
sha256 the content object records; and #84 plan B's 7 fixed crops, checked against B's frozen
hashes. It writes R/inventory.json, R/crops/, and R/frozen.json: the settings, the fixed order and
each request body's sha256. It refuses to change an existing frozen.json.

The request is B's (prompt.txt, schema and Target line unchanged; the assembled text of B's 7 is
B's frozen text byte for byte) on the Messages API: model claude-sonnet-5-5, adaptive thinking,
effort high, max_tokens 32768 (B's completion cap, thinking included), no output_config.format
(B's schema is not expressible as structured outputs; B's json_object did not enforce it either),
no system prompt, no fallbacks, no caching, streamed. One request per table; a transport error
(no HTTP answer, or 429/5xx/529 before any output) is retried once. A deadline, refusal, truncated
or unparseable answer is that table's result.

`run` sends the next table of the fixed order only while the cost of the usage returned so far
plus that request's worst case (its counted input tokens and max_tokens) stays within CAP_USD and USD 10, whichever is lower.
An attempt with no returned usage is charged its worst case. R/ledger.jsonl holds an intent line
before each send and a result line after; the raw stream goes to R/responses/. LIMIT caps the
number of tables attempted, across runs. --dry-run prints the plan and sends nothing.
"""

import base64
import hashlib
import importlib.util
import json
import math
import os
import sys
import time
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
V298 = HERE.parent / "298"
RUN298 = "research/298-cell-matching-off"
CORPUS = "data-ingestion-wip-2026-10-21/untracked/docs/fixtures/agent-self-evolution-pilot-2026-10-11"
RESEARCH = ("data-ingestion-wip-2026-10-21/untracked/docs/research", "issue84-research-raw/docs/research")
B_DIR = f"{RESEARCH[0]}/pdf-core-eval-interfaces-2026-10-18/B"
SOL = f"{RESEARCH[0]}/pdf-core-b-model-challenger-2026-10-18/candidate.json"
PROMPT_SHA256 = "2fb4312bd73165da8b0295670bcaef573d68c361239ae42481f3e48987c88f1d"  # B's prompt.txt
SCHEMA_SHA256 = "961b438abd715080c7a1a38970aef820807bd421cc210dda61b18f2eecd73b8d"  # B's compact schema

API = "https://api.anthropic.com/v1"
MODEL, EFFORT, MAX_TOKENS = "claude-sonnet-5-5", "high", 32768
TIMEOUT_S = 600  # wall clock per request
PRICE_MICRO = (2, 10)  # USD per million tokens = micro-USD per token, input and output (pricing page 2026-12-08)
HARD_CAP = 10_000_000  # micro-USD: the owner's USD 10 (2026-12-08); a CAP_USD argument can only lower it
SEED = "242-order"
RETRYABLE = {429, 500, 502, 503, 504, 529}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def cost(input_tokens: int, output_tokens: int) -> int:
    """Micro-USD at the official per-token prices."""
    return input_tokens * PRICE_MICRO[0] + output_tokens * PRICE_MICRO[1]


def stratified(groups: dict[str, list[str]], seed: str) -> list[str]:
    """A seeded shuffle within each group, interleaved so that every prefix holds each group in
    proportion (largest deficit first, ties in the groups' given order)."""
    queues = {g: sorted(m, key=lambda i: sha(f"{seed}:{i}".encode())) for g, m in groups.items()}
    total = sum(len(m) for m in groups.values())
    taken = dict.fromkeys(groups, 0)
    order = []
    for k in range(1, total + 1):
        g = max((g for g in groups if taken[g] < len(groups[g])),
                key=lambda g: k * len(groups[g]) / total - taken[g])  # fmt: skip
        order.append(queues[g][taken[g]])
        taken[g] += 1
    return order


class Plan(NamedTuple):
    next: tuple[str, int] | None  # (table id, attempt number)
    spent: int  # micro-USD charged so far
    unsent: list[str]  # tables of the order without a result, when the plan stops


def charged(tid: str, res: dict | None, counts: dict[str, int]) -> int:
    """An attempt's returned usage; nothing for an HTTP error answer (no output was generated);
    otherwise (a crash after the intent line, a deadline, a broken stream) its worst case."""
    if res is not None and "output_tokens" in res:
        return cost(res["input_tokens"], res["output_tokens"])
    if res is not None and res.get("http_status") not in (None, 200):
        return 0
    return cost(counts[tid], MAX_TOKENS)


def plan(order: list[str], counts: dict[str, int], ledger: list[dict], cap: int, limit: int | None = None) -> Plan:
    """The hard stop. A table is finished once attempted, except that one transport error earns
    one more attempt. The order is never skipped: the first table that does not fit stops it."""
    attempts: dict[str, dict[int, dict | None]] = {}
    for line in ledger:
        slot = attempts.setdefault(line["id"], {})
        slot[line["attempt"]] = line if line["event"] == "result" else slot.get(line["attempt"])
    spent = sum(charged(tid, res, counts) for tid, tries in attempts.items() for res in tries.values())
    pending = []
    for tid in order:
        tries = attempts.get(tid, {})
        if not tries:
            pending.append((tid, 1))
        elif len(tries) == 1 and (tries.get(1) or {}).get("outcome") == "transport":
            pending.append((tid, 2))
    for n, (tid, attempt) in enumerate(pending):
        over_limit = attempt == 1 and limit is not None and len(attempts) >= limit
        if over_limit or spent + cost(counts[tid], MAX_TOKENS) > min(cap, HARD_CAP):
            return Plan(None, spent, [t for t, _ in pending[n:]])
        return Plan((tid, attempt), spent, [])
    return Plan(None, spent, [])


# --- the fixed input ---------------------------------------------------------------------------


def crop_from_store(ref: str, size: int, digest: str, index: dict[str, list[Path]]) -> bytes:
    """An evidence object of #298's S3 stand-in, read back from its on-disk form (data inline in
    xl.meta or in part.1, each 1 MiB block behind a 32-byte bitrot hash); its sha256 must be the
    one the content object records."""
    for objdir in index.get(ref.split("/")[0], []):
        for f in [*objdir.glob("*/part.1"), objdir / "xl.meta"]:
            blob = f.read_bytes()
            start = blob.find(b"\x89PNG\r\n\x1a\n")
            while start >= 0:
                data, pos = b"", start
                while len(data) < size:
                    n = min(1 << 20, size - len(data))
                    data, pos = data + blob[pos : pos + n], pos + n + 32
                if sha(data) == digest:
                    return data
                start = blob.find(b"\x89PNG\r\n\x1a\n", start + 1)
    raise SystemExit(f"crop {ref} not found with sha256 {digest}")


def image_size(png: bytes) -> tuple[int, int]:
    from PIL import Image

    with Image.open(BytesIO(png)) as image:
        return image.size


def visual_tokens(width: int, height: int) -> int:
    return math.ceil(width / 28) * math.ceil(height / 28)  # vision docs; no downscale up to 2576 px


def iou(a: tuple, b: tuple) -> float:
    inter = max(min(a[2], b[2]) - max(a[0], b[0]), 0) * max(min(a[3], b[3]) - max(a[1], b[1]), 0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def page_height(archive: Path, paper: str, page: int) -> float:
    import pypdfium2 as pdfium

    manifest = json.loads((archive / CORPUS / "manifest.json").read_text())
    (entry,) = (p for p in manifest["papers"] if str(p["index"]) == paper)
    with pdfium.PdfDocument(archive / CORPUS / entry["file"]) as pdf:
        return pdf[page - 1].get_height()


def found(archive: Path, path: str) -> Path:
    rel = path.split("docs/research/", 1)[1]
    for root in RESEARCH:
        if (archive / root / rel).exists():
            return archive / root / rel
    raise SystemExit(f"not in the archive: {rel}")


def prompt_parts(archive: Path) -> tuple[str, str]:
    prompt = (archive / B_DIR / "prompt.txt").read_bytes()
    schema = encoded(json.loads((archive / B_DIR / "schema.json").read_text()))
    assert sha(prompt) == PROMPT_SHA256 and sha(schema) == SCHEMA_SHA256, "B's prompt or schema changed"
    return prompt.decode(), schema.decode()


def text_of(prompt: str, schema: str, target_key: str, width: int, height: int) -> str:
    """B's runner.plan: prompt, schema and the Target line with the whole crop as bbox."""
    target = encoded({"target_key": target_key, "bbox": [0, 0, width, height]}).decode()
    return prompt + "\nSchema:\n" + schema + "\nTarget:\n" + target


def body(text: str, png: bytes) -> dict:
    """The Messages API request; B's order of parts (text, then image) kept."""
    return {"model": MODEL, "max_tokens": MAX_TOKENS, "thinking": {"type": "adaptive"},
            "output_config": {"effort": EFFORT},
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": text},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                             "data": base64.b64encode(png).decode()}}]}]}  # fmt: skip


def prepare(archive: Path, r: Path) -> None:
    inv298 = {t["id"]: t for t in json.loads((V298 / "inventory.json").read_text())["tables"]}
    evidence = {t["id"]: t for t in json.loads((V298 / "evidence.json").read_text())["tables"]}
    compare = {t["id"]: t for t in json.loads((V298 / "compare.json").read_text())["tables"]}
    ids = [i for i, e in evidence.items() if inv298[i]["status"] == "disputed" and not e["bucket"]
           and e["verdict"] in ("pass", "fail")]  # fmt: skip
    run = archive / RUN298
    index: dict[str, list[Path]] = {}
    for p in run.glob("run1*/s3/*/documents/*/items/*/crop.png"):
        index.setdefault(p.parent.name, []).append(p)
    (r / "crops").mkdir(parents=True, exist_ok=True)
    prompt, schema = prompt_parts(archive)
    tables, texts = [], {}
    contents: dict[str, dict] = {}
    for i in ids:
        t, c = inv298[i], compare[i]
        content = contents.setdefault(t["paper"], json.loads((run / "content" / f"{t['paper']}.json").read_text()))
        (item,) = (e for e in content["enrichments"]
                   if e["method_ref"]["id"] == "table-status" and e["target_refs"] == [t["ref"]])  # fmt: skip
        (art,) = (a for a in content["artifacts"] if a["ref"] == item["evidence_refs"][0])
        png = crop_from_store(art["ref"], art["size"], art["sha256"], index)
        (r / "crops" / f"{i}.png").write_bytes(png)
        w, h = image_size(png)
        assert abs(w - 2 * (t["bbox"]["r"] - t["bbox"]["l"])) <= 1.5, i  # table-status: points x 2.0
        assert c["per_row"][1] == evidence[i]["verdict"], i
        target_key = f"p{t['page']}:{t['ref']}"
        texts[i] = text_of(prompt, schema, target_key, w, h)
        tables.append({"id": i, "group": evidence[i]["verdict"], "paper": t["paper"], "page": t["page"],
                       "ref": t["ref"], "bbox": t["bbox"], "status": t["status"], "d3_p": t["d3_p"],
                       "q13": evidence[i]["q13"], "form": t["form"], "grid_cells": t["grid_cells"],
                       "per_row": c["per_row"][1], "cellwise": c["cellwise"][1],
                       "errors": c["errors"][1], "data_points": c["data_points"][1],
                       "target_key": target_key, "crop_sha256": sha(png), "crop_size": [w, h],
                       "visual_tokens": visual_tokens(w, h)})  # fmt: skip
    sol = json.loads((archive / SOL).read_text())
    for job in sol["jobs"]:
        png = found(archive, job["image"]).read_bytes()
        assert sha(png) == job["image_sha256"] and list(image_size(png)) == job["image_size"], job["name"]
        tid = f"B-{job['name']}"
        (r / "crops" / f"{tid}.png").write_bytes(png)
        w, h = job["image_size"]
        texts[tid] = text_of(prompt, schema, job["target_key"], w, h)
        assert texts[tid] == job["body_without_image"]["messages"][0]["content"][0]["text"], f"{tid}: not B's text"
        paper, page = str(int(job["source_path"].rsplit("/", 1)[1].split("-")[0])), job["physical_page"]
        height = page_height(archive, paper, page)
        box = tuple(v / 2 for v in job["crop_box_full_pixels"])  # B cut 144-dpi page images
        same = max(((iou(box, (t["bbox"]["l"], height - t["bbox"]["t"], t["bbox"]["r"], height - t["bbox"]["b"])), t["id"])
                    for t in inv298.values() if t["paper"] == paper and t["page"] == page), default=(0.0, None))  # fmt: skip
        tables.append({"id": tid, "group": "B", "paper": paper, "page": page,
                       "target_key": job["target_key"], "crop_sha256": sha(png), "crop_size": [w, h],
                       "visual_tokens": visual_tokens(w, h), "iou_298": round(same[0], 3),
                       "same_table_298": same[1] if same[0] >= 0.8 else None})  # fmt: skip
    groups = {g: [t["id"] for t in tables if t["group"] == g] for g in ("fail", "pass", "B")}
    counts = {g: len(m) for g, m in groups.items()}
    cellwise = sum(t.get("cellwise") == "pass" for t in tables)
    assert counts == {"fail": 38, "pass": 17, "B": 7} and len({t["id"] for t in tables}) == 62, counts
    assert cellwise == 15, cellwise  # #298: 15 of the 55 pass cell by cell
    assert max(max(t["crop_size"]) for t in tables) <= 2576 and max(t["visual_tokens"] for t in tables) <= 4784
    order = stratified(groups, SEED)
    overlap = {t["id"]: t["same_table_298"] for t in tables if t["group"] == "B" and t["same_table_298"] in ids}
    inventory = {"source": "#298 run1 (docs/validation/298) and #84 plan B's fixed crops",
                 "counts": {**counts, "all": len(tables), "cellwise_pass": cellwise, "b_also_in_55": overlap},
                 "tables": tables}  # fmt: skip
    frozen = {"model": MODEL, "effort": EFFORT, "thinking": "adaptive", "max_tokens": MAX_TOKENS,
              "timeout_s": TIMEOUT_S, "price_usd_per_mtok": list(PRICE_MICRO), "seed": SEED,
              "retry": "once, on a transport error only", "prompt_sha256": PROMPT_SHA256,
              "schema_sha256": SCHEMA_SHA256, "order": order,
              "body_sha256": {i: sha(encoded(body(texts[i], (r / "crops" / f"{i}.png").read_bytes())))
                              for i in order}}  # fmt: skip
    if (r / "frozen.json").exists():
        assert json.loads((r / "frozen.json").read_text()) == frozen, "frozen.json differs: the input is fixed"
    (r / "inventory.json").write_text(json.dumps(inventory, indent=1) + "\n")
    (r / "frozen.json").write_text(json.dumps(frozen, indent=1) + "\n")
    print(json.dumps({**inventory["counts"], "first_5": order[:5]}))


def load(archive: Path, r: Path, tid: str) -> bytes:
    """The frozen request body of a table, rebuilt and checked against its hash."""
    inv = {t["id"]: t for t in json.loads((r / "inventory.json").read_text())["tables"]}
    frozen = json.loads((r / "frozen.json").read_text())
    prompt, schema = prompt_parts(archive)
    w, h = inv[tid]["crop_size"]
    text = text_of(prompt, schema, inv[tid]["target_key"], w, h)
    raw = encoded(body(text, (r / "crops" / f"{tid}.png").read_bytes()))
    assert sha(raw) == frozen["body_sha256"][tid], f"{tid}: the request is not the frozen one"
    return raw


# --- the API -------------------------------------------------------------------------------------


def headers() -> dict[str, str]:
    return {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
            "content-type": "application/json"}  # fmt: skip


def count(archive: Path, r: Path) -> None:
    """Input tokens of every frozen request, by the count endpoint (free)."""
    import httpx

    path = r / "counts.json"
    counts = json.loads(path.read_text()) if path.exists() else {}
    with httpx.Client(timeout=60) as client:
        for tid in json.loads((r / "frozen.json").read_text())["order"]:
            if tid in counts:
                continue
            request = json.loads(load(archive, r, tid))
            del request["max_tokens"]
            resp = client.post(f"{API}/messages/count_tokens", headers=headers(), content=encoded(request))
            if resp.status_code != 200:
                raise SystemExit(f"{tid}: count_tokens HTTP {resp.status_code}: {resp.text[:300]}")
            counts[tid] = resp.json()["input_tokens"]
            path.write_text(json.dumps(counts, indent=1) + "\n")
    print(json.dumps({"requests": len(counts), "input_tokens": sum(counts.values())}))


def send(raw: bytes, out: Path) -> dict:
    """One streamed request: the result line's fields. The stream's bytes go to out, the answer's
    text to out with the suffix .txt."""
    import httpx

    begin, stream, fields = time.monotonic(), bytearray(), {}
    text, model, error = [], None, None

    def took() -> float:
        return round(time.monotonic() - begin, 1)

    try:
        with httpx.Client(timeout=httpx.Timeout(TIMEOUT_S, connect=20, read=300)) as client:
            with client.stream("POST", f"{API}/messages", headers=headers(),
                               content=raw[:-1] + b',"stream":true}') as resp:  # fmt: skip
                fields["http_status"] = resp.status_code
                if resp.status_code != 200:
                    stream += resp.read()
                    outcome = "transport" if resp.status_code in RETRYABLE else "http_error"
                    return {**fields, "outcome": outcome, "latency_s": took()}
                for line in resp.iter_lines():
                    stream += line.encode() + b"\n"
                    if time.monotonic() - begin > TIMEOUT_S:
                        fields.pop("input_tokens", None)
                        return {**fields, "outcome": "deadline", "latency_s": took()}
                    if not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:])
                    if event["type"] == "message_start":
                        model = event["message"]["model"]
                        fields["input_tokens"] = event["message"]["usage"]["input_tokens"]
                    elif event["type"] == "content_block_delta" and event["delta"]["type"] == "text_delta":
                        text.append(event["delta"]["text"])
                    elif event["type"] == "message_delta":
                        fields["stop_reason"] = event["delta"]["stop_reason"]
                        fields["output_tokens"] = event["usage"]["output_tokens"]
                        fields["thinking_tokens"] = event["usage"].get("output_tokens_details", {}).get("thinking_tokens")
                    elif event["type"] == "error":
                        error = event["error"]["type"]
    except httpx.TransportError as exc:
        fields["transport_error"] = type(exc).__name__
        fields.pop("input_tokens", None)  # usage unknown: charged the worst case
        outcome = "transport" if "http_status" not in fields else "stream_broken"
        return {**fields, "outcome": outcome, "latency_s": took()}
    finally:
        out.write_bytes(bytes(stream))
    if "output_tokens" not in fields:
        fields.pop("input_tokens", None)
        return {**fields, "outcome": "stream_error", "error": error, "latency_s": took()}
    answer = "".join(text)
    out.with_suffix(".txt").write_text(answer)
    stop = fields["stop_reason"]
    outcome = {"end_turn": "answer", "max_tokens": "max_tokens", "refusal": "refusal"}.get(stop, stop)
    return {**fields, "outcome": outcome, "model": model, "latency_s": took(),
            "answer_chars": len(answer), "answer_sha256": sha(answer.encode())}  # fmt: skip


def checked(archive: Path, answer: str, target_key: str) -> str:
    """B's strict parser and TableData write-back on the answer: 'valid' or the error's class."""
    spec = importlib.util.spec_from_file_location("b_protocol", archive / B_DIR / "protocol.py")
    assert spec and spec.loader
    protocol = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protocol)
    try:
        protocol.parse(protocol.loads(answer), [target_key])
    except Exception as exc:  # any failure is the table's recorded result
        return type(exc).__name__
    return "valid"


def ledger_of(r: Path) -> list[dict]:
    path = r / "ledger.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def append(r: Path, line: dict) -> None:
    with (r / "ledger.jsonl").open("a") as f:
        f.write(json.dumps(line) + "\n")
        f.flush()
        os.fsync(f.fileno())


def run(archive: Path, r: Path, cap_usd: float, limit: int | None, dry: bool) -> None:
    frozen = json.loads((r / "frozen.json").read_text())
    counts = json.loads((r / "counts.json").read_text())
    inv = {t["id"]: t for t in json.loads((r / "inventory.json").read_text())["tables"]}
    order, cap = frozen["order"], round(cap_usd * 1e6)
    assert set(counts) == set(order), "count every request first"
    ledger = ledger_of(r)
    (r / "responses").mkdir(exist_ok=True)
    while True:
        p = plan(order, counts, ledger, cap, limit)
        if p.next is None:
            print(json.dumps({"stopped": True, "spent_usd": p.spent / 1e6, "cap_usd": cap_usd,
                              "not_sent": p.unsent, "dry_run": dry}))  # fmt: skip
            return
        tid, attempt = p.next
        print(json.dumps({"next": tid, "attempt": attempt, "spent_usd": p.spent / 1e6,
                          "worst_case_usd": cost(counts[tid], MAX_TOKENS) / 1e6}), flush=True)  # fmt: skip
        if dry:  # as if each request cost its worst case
            ledger += [{"event": "intent", "id": tid, "attempt": attempt},
                       {"event": "result", "id": tid, "attempt": attempt, "outcome": "dry_run"}]  # fmt: skip
            continue
        raw = load(archive, r, tid)
        intent = {"event": "intent", "id": tid, "attempt": attempt, "utc": datetime.now(UTC).isoformat(),
                  "body_sha256": sha(raw), "counted_input_tokens": counts[tid]}  # fmt: skip
        append(r, intent)
        result = send(raw, r / "responses" / f"{tid}-a{attempt}.sse")
        if result["outcome"] in ("answer", "max_tokens"):
            answer = (r / "responses" / f"{tid}-a{attempt}.txt").read_text()
            result["parse"] = checked(archive, answer, inv[tid]["target_key"])
        line = {"event": "result", "id": tid, "attempt": attempt, **result}
        append(r, line)
        ledger += [intent, line]
        keys = ("id", "outcome", "parse", "stop_reason", "input_tokens", "output_tokens", "thinking_tokens", "latency_s",
                "http_status")
        print(json.dumps({k: line.get(k) for k in keys}), flush=True)


def estimate(r: Path) -> None:
    """Spent so far, and the total for all requests: the remaining ones at the minimum, mean and
    maximum output of those returned, and at max_tokens (the bound)."""
    order = json.loads((r / "frozen.json").read_text())["order"]
    counts = json.loads((r / "counts.json").read_text())
    ledger = ledger_of(r)
    spent = plan(order, counts, ledger, 0).spent
    outs = [x["output_tokens"] for x in ledger if x["event"] == "result" and "output_tokens" in x]
    attempted = {x["id"] for x in ledger}
    rest = [t for t in order if t not in attempted]
    rest_in = sum(counts[t] for t in rest)
    figures = {"spent_usd": spent / 1e6, "returned": len(outs), "remaining": len(rest),
               "input_tokens_all": sum(counts.values()),
               "input_tokens_per_request": {"min": min(counts.values()), "max": max(counts.values())},
               "input_usd_all": cost(sum(counts.values()), 0) / 1e6}  # fmt: skip
    if outs:
        figures["output_tokens_returned"] = {"min": min(outs), "mean": round(sum(outs) / len(outs)), "max": max(outs)}
        for name, per in (("low_min", min(outs)), ("mean", sum(outs) / len(outs)), ("high_max", max(outs)),
                          ("bound_max_tokens", MAX_TOKENS)):  # fmt: skip
            figures[f"total_usd_{name}"] = round((spent + cost(rest_in, round(per * len(rest)))) / 1e6, 2)
    print(json.dumps(figures, indent=1))


if __name__ == "__main__":
    command, args = sys.argv[1], sys.argv[2:]
    if command == "prepare":
        prepare(Path(args[0]).expanduser(), Path(args[1]).expanduser())
    elif command == "count":
        count(Path(args[0]).expanduser(), Path(args[1]).expanduser())
    elif command == "run":
        rest = [a for a in args[3:] if a != "--dry-run"]
        run(Path(args[0]).expanduser(), Path(args[1]).expanduser(), float(args[2]),
            int(rest[0]) if rest else None, "--dry-run" in args)  # fmt: skip
    elif command == "estimate":
        estimate(Path(args[0]).expanduser())
    else:
        sys.exit(f"unknown command {command!r}: prepare, count, run or estimate")
