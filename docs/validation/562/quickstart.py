"""Guide 6.9 step 9 for the #562 rehearsal: the Source API quick start (docs/api/source-api.md §3, its
Python form) through the ingress stand-in, checked against the expectations table under step 9, as
the Source `quickstart` (values-562.yaml), which requires no projection. Then the two #553 items: a
Markdown attachment declared `IMAGE/PNG; x=1` is accepted and stored as `image/png`; one declared
`image/png; x=1` whose bytes are not a PNG is MEDIA_TYPE_MISMATCH at upload. Before them, a
Markdown document long enough to be summarized, the one item that calls the summary service.

The stand-in is plain http on 127.0.0.1:18780; the Host header and the upload URLs keep the
public origin (admission.publicUrl), whose scheme and host the company's ingress terminates.
Prints one JSON line per check and exits 1 when any fails. Needs KUBECONFIG (psql through kubectl).

    .venv/bin/python docs/validation/562/quickstart.py FILES [summary]
    # FILES: kp_admission's check.* files; summary: only the summarized document
"""

import hashlib
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

PUBLIC, LOCAL = "https://kp-e2e.example", "http://127.0.0.1:18780"
FINAL = {"succeeded", "failed", "cancelled"}
files_dir = Path(sys.argv[1])
run = uuid.uuid4().hex[:6]
only_summary = sys.argv[2:] == ["summary"]  # the summary addendum: that item alone
failed = False
kp = httpx.Client(base_url=LOCAL, timeout=30, headers={
    "Authorization": "Bearer rehearsal-quickstart", "Host": urlsplit(PUBLIC).netloc})  # fmt: skip


def check(what: str, ok: bool, seen: object) -> None:
    global failed
    failed |= not ok
    print(json.dumps({"check": what, "ok": ok, "seen": seen}), flush=True)


def entry(path: str, role: str, media_type: str, data: bytes) -> dict:
    return {"path": path, "role": role, "media_type": media_type,
            "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}  # fmt: skip


def declare(document_id: str, files: list[tuple[dict, bytes]]) -> tuple[dict, dict[str, int]]:
    """Declares one item and uploads each file to its URL; returns the batch and each upload's
    status by path."""
    item = {"document_id": document_id, "source_version": "1", "resources": ["qs-all"],
            "files": [f for f, _ in files]}  # fmt: skip
    answer = kp.post("/v1/batches", json={"items": [item]},
                     headers={"Idempotency-Key": str(uuid.uuid4())})  # fmt: skip
    batch = answer.json()
    check(f"{document_id}: declare 201", answer.status_code == 201, answer.status_code)
    uploads = batch["items"][0].get("uploads", [])
    check(f"{document_id}: uploads[].url on the public origin",
          bool(uploads) and all(u["url"].startswith(PUBLIC + "/") for u in uploads),
          [u["url"] for u in uploads])  # fmt: skip
    data = {f["path"]: d for f, d in files}
    statuses = {}
    for upload in uploads:
        path = urlsplit(upload["url"]).path
        sent = kp.put(path, content=data[upload["path"]])
        statuses[upload["path"]] = sent.status_code
        if sent.status_code != 204:
            details = sent.json().get("error", {}).get("details") or [{}]
            statuses[upload["path"] + ":error"] = details[0].get("reason")  # source-api §10.1
    return batch, statuses


def finalize(document_id: str, batch: dict) -> str | None:
    answer = kp.post(f"/v1/batches/{batch['batch_id']}/finalize")
    item = answer.json()["items"][0] if answer.status_code == 202 else {}
    check(f"{document_id}: finalize 202 with request_id",
          answer.status_code == 202 and "request_id" in item, answer.status_code)  # fmt: skip
    return item.get("request_id")


def follow(document_id: str, request_id: str, see_processing: bool = True) -> dict:
    """Polls the request to a final state; checks the states seen and the document's status.
    see_processing False: a short Markdown document can pass processing between two polls."""
    seen: list[str] = []
    body: dict = {}
    for _ in range(600):
        body = kp.get(f"/v1/requests/{request_id}").json()
        state = body["state"] + (f"/{body['phase']}" if body.get("phase") else "")
        if not seen or seen[-1] != state:
            seen.append(state)
        if body["state"] in FINAL:
            break
        time.sleep(0.5)
    check(f"{document_id}: request succeeded with no projections",
          body["state"] == "succeeded" and body.get("projections") == [], seen)  # fmt: skip
    if see_processing:
        check(f"{document_id}: request queued, then processing/canonical",
              seen[0].startswith("queued") and "processing/canonical" in seen, seen)  # fmt: skip
    status = kp.get(f"/v1/documents/{quote(document_id, safe='')}/status").json()
    check(f"{document_id}: status canonical_ready, canonical ready, serving empty, latest is it",
          status.get("readiness") == "canonical_ready"
          and status.get("canonical", {}).get("state") == "ready"
          and status.get("serving") == [] and status.get("latest", {}).get("request_id") == request_id,
          status)  # fmt: skip
    return body


first = kp.put("/v1/resources/qs-all").status_code
again = kp.put("/v1/resources/qs-all").status_code
check("register Resource: 201, then 200", (first, again) in ((201, 200), (200, 200)), [first, again])

# A section of 500 characters or more: the shorter ones of the adoption check's files and the
# driver's documents get no summary sentence, so they send the summary service no request
# (document_summary MIN_SECTION_SIZE, outcome no_text). This one does.
section = " ".join(
    f"Step {n} of the field procedure records the reading, compares it with the previous"
    f" shift and files the result in the shared log before the next inspection begins."
    for n in range(1, 9)
)
long_md = f"# Field procedure\n\n## Readings\n\n{section}\n\n## Review\n\n{section}\n".encode()
doc = f"qs:md-summary-{run}"
batch, uploads = declare(doc, [(entry("procedure.md", "main", "text/markdown", long_md), long_md)])
check(f"{doc}: upload 204", list(uploads.values()) == [204], uploads)
if (request := finalize(doc, batch)) is not None:
    follow(doc, request, see_processing=False)
if only_summary:
    sys.exit(1 if failed else 0)

pdf = (files_dir / "check.pdf").read_bytes()
doc = f"qs:pdf-{run}"
batch, uploads = declare(doc, [(entry("policy.pdf", "main", "application/pdf", pdf), pdf)])
check(f"{doc}: upload 204", list(uploads.values()) == [204], uploads)
if (request := finalize(doc, batch)) is not None:
    follow(doc, request)

# #553: an attachment's declared type is stored in its matching form
md, png = (files_dir / "check.md").read_bytes(), (files_dir / "check.png").read_bytes()
doc = f"qs:md-553-{run}"
batch, uploads = declare(doc, [(entry("check.md", "main", "text/markdown", md), md),
                               (entry("check.png", "attachment", "IMAGE/PNG; x=1", png), png)])
check(f"{doc}: both uploads 204 (attachment declared IMAGE/PNG; x=1)",
      sorted(uploads.values()) == [204, 204], uploads)  # fmt: skip
if (request := finalize(doc, batch)) is not None:
    follow(doc, request)
stored = subprocess.run(
    ["kubectl", "-n", "kp", "exec", "deploy/kp-sit-postgres", "--", "psql", "-U", "kp", "-d",
     "admission", "-Atc", "SELECT r.files FROM source_revision r JOIN document d USING"
     f" (document_uid) WHERE d.source_id = 'quickstart' AND d.document_id = '{doc}'"],
    capture_output=True, text=True, check=True).stdout  # fmt: skip
types = {f["path"]: f["media_type"] for f in json.loads(stored or "[]")}
check(f"{doc}: the Source Revision stores image/png", types.get("check.png") == "image/png", types)

doc = f"qs:md-553-mismatch-{run}"
batch, uploads = declare(doc, [(entry("check.md", "main", "text/markdown", md), md),
                               (entry("x.png", "attachment", "image/png; x=1", md), md)])
check(f"{doc}: non-PNG bytes declared image/png; x=1 -> 422 MEDIA_TYPE_MISMATCH",
      uploads.get("x.png") == 422 and uploads.get("x.png:error") == "MEDIA_TYPE_MISMATCH", uploads)

sys.exit(1 if failed else 0)
