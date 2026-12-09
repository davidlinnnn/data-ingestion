"""One Document's life as a Source sees it, for the Source API document's examples (#335, #526):
`capture` drives the platform API in process and returns every response the document shows, by the
name its `<!-- capture: name -->` marker gives. The Source and the projections call the routes;
canonical processing reports through /report/v1/. Not routes: the dispatcher's start (a fake
Temporal starter), the adoption and the Knowledge Profile, backdated times (the failure backoff,
the stalls, the batch expiry) and `enforce`, the deletion judgment's CronJob function.
docs/validation/335/capture.py prints it; tests/admission/test_guide_examples.py compares. A new
capture also takes its step in the scenario of docs/validation/335/README.md and of capture.py's
docstring, and responses.json a fresh capture."""

import hashlib
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

from kp_admission import adoption, deletion, knowledge_profile
from kp_admission.api import app
from kp_admission.authz import AllowAll
from kp_admission.batches import Intake
from kp_admission.dispatcher import dispatch_due
from kp_admission.storage import FakeObjectStore
from tests.admission.support import RETRIEVAL, candidate, digest
from tests.admission.test_batches import credential
from tests.admission.test_status import PIPELINE, REJECTED, report, run_a

PDF, PNG = "application/pdf", "image/png"
LLM_WIKI = RETRIEVAL.model_copy(update={"pipeline_id": "kp-llm-wiki", "track": "llm-wiki"})
PIPELINES = {"canonical": PIPELINE, "retrieval": RETRIEVAL, "llm-wiki": LLM_WIKI}
# A projection's failure as its owner reports it: the Source can do nothing about it.
WIKI_FAILED = {"domain": "llm-wiki", "reason": "SYNTHESIS_FAILED", "message": "model timeout",
               "retryable": True, "metadata": {"cause": "platform"}}  # fmt: skip
# Every capture with its HTTP status, in the order taken; the document shows some of them.
STATUS = {
    "request-queued": 200, "request-row-taken": 200, "request-row-failed": 200, "declare": 201,
    "finalize": 202,
    "finalize-following": 202, "request-failed": 200, "declare-unchanged": 201,
    "batch-unchanged": 200, "record": 200, "status": 200, "request-stalled": 200, "list": 200,
    "read-not-ready": 404, "delete": 202, "status-deleting": 200, "delete-request-stalled": 200,
    "status-deleted": 200, "request-cancelled": 200, "batch-expired": 409, "all-rejected": 422,
    "invalid-item": 422,
}  # fmt: skip
ID = re.compile(r"\b(req|doc|srv|crv|bat)_[0-9a-f]{8,}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
TRACE = re.compile(r'"trace_id": "[0-9a-f]{32}"')

Connect = Callable[[str], httpx.AsyncClient]
KM_SCOPES = frozenset({"submit", "manage_relations", "read"})


def normalised(text: str) -> str:
    """`text` with each id numbered by first appearance, times and trace ids as placeholders:
    the same on every run (docs/validation/335/responses.json)."""
    seen: dict[str, str] = {}

    def short(match: re.Match[str]) -> str:
        kind = match.group(1)
        n = sum(1 for k in seen.values() if k.startswith(kind))
        return seen.setdefault(match.group(0), f"{kind}_{n + 1}")

    text = ID.sub(short, text)
    return TRACE.sub('"trace_id": "<trace_id>"', TIME.sub("<time>", text))


def pdf(text: str) -> bytes:
    return b"%PDF-1.7\n" + text.encode() + b"\n%%EOF\n"


def png(text: str) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + text.encode()


def declared(path: str, role: str, content: bytes, media_type: str) -> dict[str, Any]:
    return {"path": path, "role": role, "sha256": hashlib.sha256(content).hexdigest(),
            "size": len(content), "media_type": media_type}  # fmt: skip


@asynccontextmanager
async def platform(dsn: str) -> AsyncIterator[Connect]:
    """The api in process: Source `km` (submit, manage_relations, read) and a client per pipeline,
    by its track as the bearer token."""
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(
            AllowAll(pool),
            {},
            {digest("km"): credential("km").model_copy(update={"scopes": KM_SCOPES})},
            pool,
            Intake(FakeObjectStore(), public_url="https://kp.example"),
            pipelines={digest(track): p for track, p in PIPELINES.items()},
        )

        def connect(token: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(application),
                base_url="https://kp.example",
                headers={"authorization": f"Bearer {token}"},
            )

        yield connect


def shown(response: httpx.Response) -> dict[str, Any]:
    return {"status": response.status_code,
            "body": response.json() if response.content else None}  # fmt: skip


async def submit(
    km: httpx.AsyncClient, item: dict[str, Any], files: dict[str, bytes]
) -> tuple[httpx.Response, httpx.Response]:
    """Declare, a PUT of every file the declaration lists (each 204), finalize: the declaration's
    and the finalization's responses."""
    declaration = await km.post("/v1/batches", json={"items": [item]})
    assert declaration.status_code == 201, declaration.text
    for entry in declaration.json()["items"][0]["uploads"]:
        upload = await km.put(entry["url"], content=files[entry["path"]])
        assert upload.status_code == 204, upload.text
    finalized = await km.post(f"/v1/batches/{declaration.json()['batch_id']}/finalize")
    assert finalized.status_code == 202, finalized.text
    return declaration, finalized


async def reported(api: Connect, body: dict[str, Any]) -> None:
    async with api("canonical") as canonical:
        response = await canonical.post(
            f"/report/v1/requests/{body['request_id']}/status-reports", json=body
        )
    assert response.status_code == 202, response.text


async def taken(api: Connect, projection: str) -> list[str]:
    """The tokens of every offer the projection takes now."""
    async with api(projection) as http:
        offers = (await http.post("/handoff/v1/offers", json={"limit": 100})).json()["offers"]
    tokens = [o["token"] for o in offers]
    assert tokens, f"{projection} was offered nothing"
    return tokens


async def worked(
    api: Connect,
    projection: str,
    error: dict[str, Any] | None = None,
    tokens: list[str] | None = None,
) -> None:
    """The projection's worker: every offer taken (or the offers of `tokens`, taken before),
    confirmed, reported done, or failed with `error` before any write."""
    tokens = tokens or await taken(api, projection)
    async with api(projection) as http:
        if error is None:
            confirmed = await http.post("/handoff/v1/confirmations", json={"tokens": tokens})
            assert {a["answer"] for a in confirmed.json()["answers"]} == {"write"}
        outcome = {"outcome": "failed", "error": error} if error else {"outcome": "done"}
        items = [{"token": t} | outcome for t in tokens]
        results = (await http.post("/handoff/v1/reports", json={"items": items})).json()
        assert {r["result"] for r in results["results"]} == {"taken"}, results


async def capture(api: Connect, conn: AsyncConnection) -> dict[str, dict[str, Any]]:
    """Every response the document shows, by name, with its HTTP status."""
    got: dict[str, dict[str, Any]] = {}
    await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@1")
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="km", projections=["retrieval", "llm-wiki"]
    )
    main, flow = pdf("leave policy"), png("flow v1")
    item = {"document_id": "hr:leave-policy", "source_version": "2", "title": "Leave policy",
            "source_url": "https://km.example/hr/leave-policy", "resources": ["hr-all"],
            "metadata": {"km_folder": "HR/Policies"},
            "files": [declared("policy.pdf", "main", main, PDF),
                      declared("assets/flow.png", "attachment", flow, PNG)]}  # fmt: skip
    async with api("km") as km:
        assert (await km.put("/v1/resources/hr-all")).status_code == 201
        _, finalized = await submit(km, item, {"policy.pdf": main, "assets/flow.png": flow})
        request_id = finalized.json()["items"][0]["request_id"]
        got["request-queued"] = shown(await km.get(f"/v1/requests/{request_id}"))

    # Canonical processing: dispatched, reports, its success with the candidate.
    assert await dispatch_due(conn, run_a) == 1
    await reported(api, report(request_id, 1, "prepare", "running"))
    uid = finalized.json()["items"][0]["document_uid"]
    done = candidate(uid, request_id).model_dump()
    await reported(api, report(request_id, 2, "finalize", "succeeded", candidate=done))

    await worked(api, "retrieval")
    wiki = await taken(api, "llm-wiki")  # taken, not reported yet
    async with api("km") as km:
        got["request-row-taken"] = shown(await km.get(f"/v1/requests/{request_id}"))
    await worked(api, "llm-wiki", WIKI_FAILED, wiki)
    async with api("km") as km:
        got["request-row-failed"] = shown(await km.get(f"/v1/requests/{request_id}"))
    # The failure backoff (30 s, spec §11) skipped: the record is offered again now.
    await conn.execute(
        "UPDATE handoff_record SET next_offer_at = now() - interval '1 second'"
        " WHERE projection = 'llm-wiki'"
    )
    await worked(api, "llm-wiki")

    # Version 3 changes only the attachment, and canonical processing rejects it. A second batch
    # declares the same content first and finalizes while that request is processing.
    flow3 = png("flow v2")
    changed = declared("assets/flow.png", "attachment", flow3, PNG)
    item3 = item | {"source_version": "3", "files": [item["files"][0], changed]}
    async with api("km") as km:
        declaration = await km.post("/v1/batches", json={"items": [item3]})
        following = await km.post("/v1/batches", json={"items": [item3]})
        for batch in (declaration, following):
            [upload] = batch.json()["items"][0]["uploads"]
            assert (await km.put(upload["url"], content=flow3)).status_code == 204
        finalized = await km.post(f"/v1/batches/{declaration.json()['batch_id']}/finalize")
        got["declare"], got["finalize"] = shown(declaration), shown(finalized)
    rejected_id = finalized.json()["items"][0]["request_id"]
    assert await dispatch_due(conn, run_a) == 1
    await reported(api, report(rejected_id, 1, "prepare", "running"))
    async with api("km") as km:
        late = await km.post(f"/v1/batches/{following.json()['batch_id']}/finalize")
        got["finalize-following"] = shown(late)
    # Its first finalize already shows the request it follows as processing (A1 of #335).
    [follows] = late.json()["items"]
    assert (follows["status"], follows["request_id"]) == ("processing", rejected_id), follows
    await reported(api, report(rejected_id, 2, "prepare", "failed", error=REJECTED))
    async with api("km") as km:
        got["request-failed"] = shown(await km.get(f"/v1/requests/{rejected_id}"))
        # The same content again: settled, so unchanged, naming the request it follows (§6.4).
        again = await km.post("/v1/batches", json={"items": [item3]})
        got["declare-unchanged"] = shown(again)
        got["batch-unchanged"] = shown(await km.get(f"/v1/batches/{again.json()['batch_id']}"))
        got["record"] = shown(await km.get("/v1/documents/hr:leave-policy"))
        got["status"] = shown(await km.get("/v1/documents/hr:leave-policy/status"))

    # A second Document, dispatched, with no report past start_deadline_s.
    travel = pdf("travel policy")
    other = {"document_id": "hr:travel-policy", "source_version": "1", "resources": ["hr-all"],
             "files": [declared("travel.pdf", "main", travel, PDF)]}  # fmt: skip
    async with api("km") as km:
        _, finalized = await submit(km, other, {"travel.pdf": travel})
    stalled_id = finalized.json()["items"][0]["request_id"]
    assert await dispatch_due(conn, run_a) == 1
    await conn.execute(
        "UPDATE outbox SET dispatched_at = dispatched_at - interval '31 minutes'"
        " WHERE request_id = %s",
        (stalled_id,),
    )
    async with api("km") as km:
        got["request-stalled"] = shown(await km.get(f"/v1/requests/{stalled_id}"))
        got["list"] = shown(await km.get("/v1/documents"))
        # Its Canonical content, which it has none of yet (#472).
        got["read-not-ready"] = shown(await km.get("/v1/documents/hr:travel-policy/canonical"))

        # The deletion: recorded in the call, past its cleanup target, then judged.
        got["delete"] = shown(await km.delete("/v1/documents/hr:leave-policy"))
        delete_id = got["delete"]["body"]["request_id"]
        got["status-deleting"] = shown(await km.get("/v1/documents/hr:leave-policy/status"))
    await conn.execute(
        "UPDATE document SET deleted_at = deleted_at - interval '11 minutes'"
        " WHERE document_uid = %s",
        (uid,),
    )
    async with api("km") as km:
        got["delete-request-stalled"] = shown(await km.get(f"/v1/requests/{delete_id}"))
    await worked(api, "retrieval")
    await worked(api, "llm-wiki")
    assert await deletion.enforce(conn, datetime.now(UTC), restore=0) == {"enforced": 1}
    async with api("km") as km:
        got["status-deleted"] = shown(await km.get("/v1/documents/hr:leave-policy/status"))

        # The stalled request when its Document is deleted.
        assert (await km.delete("/v1/documents/hr:travel-policy")).status_code == 202
        got["request-cancelled"] = shown(await km.get(f"/v1/requests/{stalled_id}"))

        # Two whole-request failures.
        expense = pdf("expense policy")
        late = {"document_id": "hr:expense-policy", "source_version": "1", "resources": ["hr-all"],
                "files": [declared("expense.pdf", "main", expense, PDF)]}  # fmt: skip
        batch_id = (await km.post("/v1/batches", json={"items": [late]})).json()["batch_id"]
        await conn.execute(
            "UPDATE batch SET expires_at = now() - interval '1 second' WHERE batch_id = %s",
            (batch_id,),
        )
        got["batch-expired"] = shown(await km.post(f"/v1/batches/{batch_id}/finalize"))
        unknown = other | {"document_id": "hr:new", "resources": ["hr-unknown"]}
        got["all-rejected"] = shown(await km.post("/v1/batches", json={"items": [unknown]}))
        # An item refused as INVALID_ARGUMENT: a digest cut short.
        form = pdf("leave form")
        cut = {"document_id": "hr:leave-form", "source_version": "1", "resources": ["hr-all"],
               "files": [declared("form.pdf", "main", form, PDF),
                         declared("assets/sign.png", "attachment", png("sign"), PNG)
                         | {"sha256": "9f2c"}]}  # fmt: skip
        got["invalid-item"] = shown(await km.post("/v1/batches", json={"items": [cut]}))
    assert {name: g["status"] for name, g in got.items()} == STATUS
    assert list(got) == list(STATUS)
    return got
