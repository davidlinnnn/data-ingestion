"""A declared media type is matched ignoring letter case and parameters (#547 for the main file,
#553 for attachments; admission spec §6.1 rule 2): admission stores every file's matching form, and
that form is what the upload's detection, the Source Revision, the dispatcher, the
withdrawn-version checks and the workers see. The first test carries a Markdown file declared with
`; charset=UTF-8`, and its image declared in another spelling, from the declaration through
admission's own start to a complete outcome of the Markdown workers."""

import hashlib
import json
from importlib.resources import files
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from kp_admission import adoption
from kp_admission.api import app
from kp_admission.authz import AllowAll
from kp_admission.batches import Intake
from kp_admission.dispatcher import dispatch_due, task_queue, temporal_start
from kp_admission.storage import FakeObjectStore
from kp_canonicalization.profile import load_profile
from kp_canonicalization.stages import Ports, PrepareInput, Runtime, markdown, prepare
from tests.admission.test_uploads import CREDENTIALS, PNG, put
from tests.dev_settings import dev_settings
from tests.test_markdown_workflow import CORPUS, MARKDOWN_PROFILE, workers

pytestmark = pytest.mark.docker

PDF, MARKDOWN = "application/pdf", "text/markdown"
CHECK_PDF = (files("kp_admission") / "check.pdf").read_bytes()
SOP = CORPUS / "m1-sop"


@pytest.fixture
def md_runtime() -> Runtime:
    return Runtime(
        profile=load_profile(MARKDOWN_PROFILE),
        build_id="test-r1",
        custody_bucket="kp-dev",
        settings=dev_settings("markdown"),
    )


@pytest.fixture
def store() -> FakeObjectStore:
    return FakeObjectStore(bucket="kp-dev")  # the workers' custody bucket


@pytest.fixture
async def hr(dsn, store, conn):
    """hr-km's client, with its Resource hr-all; PDF and Markdown adopted as the DEV profiles'
    versions, so the workers' prepare finds its own."""
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(AllowAll(pool), {}, CREDENTIALS, pool, Intake(store))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": "Bearer hr-km"},
        ) as client:
            assert (await client.put("/v1/resources/hr-all")).status_code == 201
            await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@1")
            await adoption.adopt(conn, tenant_id="t1", media_type=MARKDOWN, version="markdown@1")
            yield client


def declared(path: str, role: str, data: bytes, media_type: str) -> dict[str, Any]:
    return {"path": path, "role": role, "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data), "media_type": media_type}  # fmt: skip


def an_item(document_id: str, *entries: tuple, version: str = "1") -> dict[str, Any]:
    return {"document_id": document_id, "source_version": version, "resources": ["hr-all"],
            "files": [declared(*entry) for entry in entries]}  # fmt: skip


async def admit(
    client: httpx.AsyncClient, document_id: str, *entries: tuple, version: str = "1"
) -> dict:
    """Declares one item of `entries` (path, role, bytes, media type), uploads every file to
    upload and finalizes: the finalized item."""
    item = an_item(document_id, *entries, version=version)
    batch = await client.post("/v1/batches", json={"items": [item]})
    assert batch.status_code == 201, batch.text
    [entry] = batch.json()["items"]
    assert entry["status"] == "declared", entry
    content = {path: data for path, _, data, _ in entries}
    for upload in entry["uploads"]:
        assert (await put(client, upload["url"], content[upload["path"]])).status_code == 204
    finalized = await client.post(f"/v1/batches/{batch.json()['batch_id']}/finalize")
    assert finalized.status_code == 202, finalized.text
    [item] = finalized.json()["items"]
    assert item["status"] == "queued", item
    return item


async def into_custody(start_input: dict, store: FakeObjectStore, ports: Ports) -> None:
    """Copies each file the start input names from admission's store to the workers' (both
    stand-ins of the one custody bucket)."""
    for file in start_input["files"]:
        key = urlsplit(file["custody_ref"]).path.lstrip("/")
        await ports.store.put_if_absent(key, store.content[key])


def main_type(start_input: dict) -> str:
    return next(f["media_type"] for f in start_input["files"] if f["role"] == "main")


@pytest.mark.network
@pytest.mark.parametrize("image_type", ["image/png; x=1", "IMAGE/PNG"])
async def test_a_markdown_document_with_types_spelled_otherwise_runs_from_declaration_to_complete(
    hr, store, conn, client, ports, md_runtime, image_type
):
    main = (SOP / "m1-sop.md").read_bytes()
    png = (SOP / "assets/check.png").read_bytes()
    item = await admit(
        hr, "sop",
        ("m1-sop.md", "main", main, "Text/Markdown; charset=UTF-8"),
        ("assets/check.png", "attachment", png, image_type),
    )  # fmt: skip
    started: list[dict] = []
    start = temporal_start(client, task_queue)

    async def start_in_custody(start_input: dict) -> str:
        started.append(start_input)
        await into_custody(start_input, store, ports)
        return await start(start_input)

    async with workers(client, ports, md_runtime):
        assert await dispatch_due(conn, start_in_custody) == 1
        outcome = await client.get_workflow_handle(item["request_id"]).result()

    assert main_type(started[0]) == MARKDOWN
    assert outcome["outcome"] == "complete", outcome
    content = json.loads(await ports.store.get(outcome["candidate"]["ref"]))
    assert [(f["role"], f["media_type"]) for f in content["source_files"]] == [
        ("main", MARKDOWN),
        ("attachment", "image/png"),
    ]


@pytest.mark.parametrize(
    ("spelled", "matching"),
    [
        ("Text/Markdown", MARKDOWN),
        ("APPLICATION/PDF", PDF),
        ("application/pdf; x=1", PDF),
        (" text/markdown ", MARKDOWN),
        ("text/markdown;", MARKDOWN),  # an empty parameter (RFC 9110 §5.6.6)
        ("text/markdown; garbage", MARKDOWN),  # a parameter is not read
    ],
)
async def test_a_main_type_in_another_case_or_with_parameters_is_admitted_in_matching_form(
    hr, store, conn, ports, runtime, md_runtime, spelled, matching
):
    data = CHECK_PDF if matching == PDF else b"# Notes\n\nText.\n"
    await admit(hr, "doc", ("doc", "main", data, spelled))
    started: list[dict] = []

    async def run_a(start_input: dict) -> str:
        started.append(start_input)
        return "run-a"

    assert await dispatch_due(conn, run_a) == 1

    assert main_type(started[0]) == matching
    await into_custody(started[0], store, ports)
    prepared = PrepareInput(started[0], "run_1")
    if matching == PDF:  # no INVALID_START_INPUT: prepare compares application/pdf exactly
        assert (await prepare.run(prepared, ports, runtime)).page_count >= 1
    else:
        assert (await markdown.run_prepare(prepared, ports, md_runtime)).main.media_type == MARKDOWN


async def test_a_withdrawn_version_ends_at_dispatch_whatever_the_main_types_spelling(hr, conn):
    """A lookup of the spelling as declared would miss the withdrawn version and start it."""
    item = await admit(hr, "doc", ("doc.md", "main", b"# T\n", "Text/Markdown; charset=UTF-8"))

    async def passed(*_: Any) -> tuple[bool, str]:
        return True, ""

    cancel = {"declaration": 1, "version": "none", "refresh": "none", "withdrawn": ["markdown@1"]}
    results = await adoption.apply(conn, "t1", {MARKDOWN: cancel}, passed)
    assert {r.media_type: r.result for r in results}[MARKDOWN] == "applied"
    started: list[dict] = []

    async def run_a(start_input: dict) -> str:
        started.append(start_input)
        return "run-a"

    assert await dispatch_due(conn, run_a) == 0

    assert started == []
    row = await (
        await conn.execute(
            "SELECT state, error ->> 'reason' FROM request WHERE request_id = %s",
            (item["request_id"],),
        )
    ).fetchone()
    assert row == ("failed", "VERSION_WITHDRAWN")


async def upload_attachment(
    client: httpx.AsyncClient, image_type: str, data: bytes = PNG
) -> httpx.Response:
    """Declares a PDF with the attachment a.png of `data` (PNG bytes) declared `image_type`, and
    uploads the attachment."""
    item = an_item("doc", ("doc.pdf", "main", CHECK_PDF, PDF),
                   ("a.png", "attachment", data, image_type))  # fmt: skip
    batch = (await client.post("/v1/batches", json={"items": [item]})).json()
    [url] = [u["url"] for u in batch["items"][0]["uploads"] if u["path"] == "a.png"]
    return await put(client, url, data)


async def test_an_attachments_type_with_a_parameter_passes_detection(hr):
    assert (await upload_attachment(hr, "image/png; x=1")).status_code == 204


@pytest.mark.parametrize("image_type", ["image/jpeg; x=1", "IMAGE/JPEG"])
async def test_an_attachments_type_unlike_its_bytes_in_any_spelling_fails_detection(hr, image_type):
    sent = await upload_attachment(hr, image_type)

    assert sent.status_code == 422
    assert sent.json()["error"]["details"][0]["reason"] == "MEDIA_TYPE_MISMATCH"


async def test_an_attachment_declared_a_detected_type_with_a_parameter_needs_its_bytes(hr):
    """§5.2: `image/png; x=1` names image/png, a type the platform detects, so bytes without its
    signature are refused, not left to stand as an undetected type's would."""
    sent = await upload_attachment(hr, "image/png; x=1", b"plain text, no signature\n")

    assert sent.status_code == 422
    assert sent.json()["error"]["details"][0]["reason"] == "MEDIA_TYPE_MISMATCH"


async def attachment_types(conn, document_uid: str) -> list[tuple[str, str]]:
    """Each Source Revision's attachment (media_type, custody_ref), in finalization order."""
    rows = await (
        await conn.execute(
            "SELECT files FROM source_revision WHERE document_uid = %s ORDER BY sequence",
            (document_uid,),
        )
    ).fetchall()
    return [
        (f["media_type"], f["custody_ref"])
        for (files,) in rows
        for f in files
        if f["role"] == "attachment"
    ]


async def test_the_same_files_with_an_attachments_type_spelled_otherwise_are_the_same(hr, conn):
    """§6.3: the resend is answered as the one in the first spelling, and the latest Source
    Revision keeps its record, in matching form."""
    main = ("doc.md", "main", b"# T\n\n![](a.png)\n", MARKDOWN)
    item = await admit(hr, "doc", main, ("a.png", "attachment", PNG, "IMAGE/PNG"))
    answers = []
    for spelling in ("IMAGE/PNG", "image/png; x=1"):
        again = an_item("doc", main, ("a.png", "attachment", PNG, spelling))
        resent = await hr.post("/v1/batches", json={"items": [again]})
        assert resent.status_code == 201, resent.text
        answers.append(resent.json()["items"])

    assert answers[0] == answers[1]
    assert [(e["status"], e["request_id"]) for e in answers[1]] == [("queued", item["request_id"])]
    assert [t for t, _ in await attachment_types(conn, item["document_uid"])] == ["image/png"]


async def test_a_carried_over_attachment_declared_otherwise_is_recorded_in_matching_form(hr, conn):
    """A carried-over file is not uploaded, so no detection reads its type."""
    png = ("a.png", "attachment", PNG)
    first = await admit(hr, "doc", ("doc.md", "main", b"# T1\n", MARKDOWN), (*png, "image/png"))
    await admit(
        hr, "doc", ("doc.md", "main", b"# T2\n", MARKDOWN), (*png, "image/png; x=1"), version="2"
    )

    [(type_1, ref_1), (type_2, ref_2)] = await attachment_types(conn, first["document_uid"])
    assert ref_2 == ref_1  # carried over
    assert (type_1, type_2) == ("image/png", "image/png")
