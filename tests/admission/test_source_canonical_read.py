"""Source-facing Canonical reads (#472, admission spec §5.9): six /v1/ routes read a Document's
content and artifacts by `document_id` or `document_uid`, current or exact, for a Source credential
that holds `read`, only of the Source's own Documents, once the Authorizer allows the read; through
the real declaration, finalization and deletion on a real database. Such a credential also reads a
Document's record and status (#492, §5.6), asking the Authorizer the same way."""

import logging

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from kp_admission import adoption
from kp_admission.api import SourceCredential, app
from kp_admission.authz import Action, AllowAll, Decision, Ref
from kp_admission.batches import Intake
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import digest
from tests.admission.test_batches import MD, PNG, SOURCES, file, item, of, submit
from tests.admission.test_content_read import CANARY, Store, reason, sha, succeeded

pytestmark = pytest.mark.docker

# Bearer tokens unlike any id, so a log line holding one shows.
HR, FIN, HR_SUBMIT, HR_READ, PEP = (
    "tok-hr-7c41", "tok-fin-2b90", "tok-hr-submit-55e3", "tok-hr-read-91aa", "tok-pep-0d17"
)  # fmt: skip
ALL = ("submit", "manage_relations", "read")


def scoped(source_id: str, credential_id: str, *scopes: str) -> SourceCredential:
    return SourceCredential.model_validate(
        {"credential_id": credential_id, "tenant_id": "t1", "source_id": source_id,
         "scopes": scopes}
    )  # fmt: skip


CREDENTIALS = {
    digest(HR): scoped("hr-km", "hr-km-1", *ALL),
    digest(FIN): scoped("fin-km", "fin-km-1", *ALL),
    digest(HR_SUBMIT): scoped("hr-km", "hr-km-2", "submit"),
    digest(HR_READ): scoped("hr-km", "hr-km-3", "read"),
}


def image(name: str) -> tuple[str, str, str, bytes]:
    """A Markdown attachment image as the manifest lists it (content spec §4)."""
    data = b"\x89PNG\r\n\x1a\n" + f"{CANARY} {name}".encode()
    return f"{'d' * 64}/attachments/{sha(data)}.png", "picture_image", "image/png", data


KEPT, DROPPED, ADDED = image("kept"), image("dropped"), image("added")
A1 = item("A", "1", file("a.md", "a-1", MD), file("fig.png", "fig-1", PNG, role="attachment"))
A2 = A1 | {"source_version": "2", "files": [file("a.md", "a-2", MD)]}


class Recording(FakeAuthorizer):
    """The fake, recording each check as (subject, action, resource_id)."""

    def __init__(self) -> None:
        super().__init__()
        self.checked: list[tuple[Ref, Action, str]] = []

    async def check(self, subject, action, resource_id, *, actor=None, trace_id) -> Decision:
        self.checked.append((subject, action, resource_id))
        return await super().check(subject, action, resource_id, actor=actor, trace_id=trace_id)


@pytest.fixture
async def pool(dsn):
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as connections:
        yield connections


@pytest.fixture
def store() -> Store:
    return Store()


@pytest.fixture
def authorizer() -> Recording:
    return Recording()


@pytest.fixture
def api(pool, store, authorizer):
    """A client per bearer token: the Sources hr-km and fin-km, and a PEP under /read/v1/."""
    application = app(authorizer, {digest(PEP): "retrieval"}, CREDENTIALS, pool,
                      Intake(store, SOURCES))  # fmt: skip

    def connect(token: str = HR) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(application),
            base_url="http://api",
            headers={"authorization": f"Bearer {token}"},
        )

    return connect


@pytest.fixture
async def platform(api, conn):
    for token in (HR, FIN):
        async with api(token) as source:
            assert (await source.put("/v1/resources/hr-all")).status_code == 201
    await adoption.adopt(conn, tenant_id="t1", media_type=MD, version="md-standard@1")


async def submitted(api, store, version: dict) -> dict:
    """`version` submitted by hr-km: its item of the finalization."""
    async with api() as hr:
        _, finalized = await submit(hr, store, [version])
    return of(finalized.json(), version["document_id"])


async def accepted(api, store, conn, version: dict, artifacts) -> tuple[str, str]:
    """`version` submitted by hr-km and accepted with a manifest of `artifacts`:
    (document_uid, canonical_revision_id)."""
    entry = await submitted(api, store, version)
    crv = await succeeded(conn, store, entry["document_uid"], entry["request_id"], artifacts)
    return entry["document_uid"], crv


def routes(uid: str, crv: str, reference: str, document_id: str = "A") -> dict[str, str]:
    """The six routes by name."""
    return {
        "content by id": f"/v1/documents/{document_id}/canonical",
        "artifact by id": f"/v1/documents/{document_id}/canonical/artifacts/{reference}",
        "content": f"/v1/canonical/{uid}",
        "artifact": f"/v1/canonical/{uid}/artifacts/{reference}",
        "exact content": f"/v1/canonical/{uid}/revisions/{crv}",
        "exact artifact": f"/v1/canonical/{uid}/revisions/{crv}/artifacts/{reference}",
    }


HEADERS = ("content-type", "content-length", "x-content-sha256", "x-source-revision-created-at")


async def test_an_accepted_document_reads_through_all_six_routes_as_the_read_routes_serve_it(
    platform, api, store, conn
):
    uid, crv = await accepted(api, store, conn, A1, [KEPT])
    async with api() as hr:
        read = {name: await hr.get(path) for name, path in routes(uid, crv, KEPT[0]).items()}
        encoded = routes(uid, crv, KEPT[0].replace("/", "%2F"))  # as the SDK sends one (#127)
        one_segment = [
            (await hr.get(encoded[name])).content for name in encoded if "artifact" in name
        ]
    async with api(PEP) as pep:
        content = await pep.get(f"/read/v1/documents/{uid}/revisions/{crv}")
        artifact = await pep.get(f"/read/v1/documents/{uid}/revisions/{crv}/artifacts/{KEPT[0]}")

    assert {name: r.status_code for name, r in read.items()} == dict.fromkeys(read, 200)
    for name, answer in read.items():
        same = artifact if "artifact" in name else content
        assert answer.content == same.content, name
        assert [answer.headers[h] for h in HEADERS] == [same.headers[h] for h in HEADERS], name
        current = "exact" not in name
        assert answer.headers.get("x-canonical-revision-id") == (crv if current else None), name
        assert answer.headers.get("x-document-uid") == (uid if "by id" in name else None), name
        nosniff = "nosniff" if "artifact" in name else None
        assert answer.headers.get("x-content-type-options") == nosniff, name
    assert read["artifact"].content == KEPT[3]  # the control: the image itself
    assert one_segment == [KEPT[3]] * 3
    assert read["artifact"].headers["content-type"] == "image/png"


async def test_after_a_new_revision_current_reads_follow_it_and_the_old_one_stays_readable_exactly(
    platform, api, store, conn
):
    uid, old = await accepted(api, store, conn, A1, [KEPT, DROPPED])
    same_uid, new = await accepted(api, store, conn, A2, [KEPT, ADDED])
    async with api() as hr:
        now = {name: await hr.get(path) for name, path in routes(uid, old, KEPT[0]).items()}
        gone = {name: await hr.get(path) for name, path in routes(uid, old, DROPPED[0]).items()}

    assert same_uid == uid
    for name in ("content by id", "content", "artifact by id", "artifact"):
        assert (now[name].status_code, now[name].headers["x-canonical-revision-id"]) == (200, new)
    assert now["content"].json()["revision"]["canonical_revision_id"] == new
    assert now["exact content"].json()["revision"]["canonical_revision_id"] == old
    # An attachment image the new revision keeps has the same reference, read from either.
    assert now["artifact"].content == now["exact artifact"].content == KEPT[3]
    # One it dropped is no longer in the current revision; the old revision still lists it.
    assert [(gone[n].status_code, reason(gone[n])) for n in ("artifact by id", "artifact")] == [
        (404, "ARTIFACT_NOT_FOUND")
    ] * 2
    assert (gone["exact artifact"].status_code, gone["exact artifact"].content) == (200, DROPPED[3])


ABSENT = routes(f"doc_{'0' * 32}", f"crv_{'0' * 32}", KEPT[0], "absent")


def refused(answers: dict[str, httpx.Response]) -> dict[str, tuple[int, dict]]:
    """Each answer's status code and error, which holds no trace id."""
    return {name: (a.status_code, a.json()["error"]) for name, a in answers.items()}


async def test_another_source_s_document_is_404_document_not_found_as_one_that_does_not_exist(
    platform, api, store, conn
):
    uid, crv = await accepted(api, store, conn, A1, [KEPT])
    async with api(FIN) as fin:
        other = {name: await fin.get(path) for name, path in routes(uid, crv, KEPT[0]).items()}
        absent = {name: await fin.get(path) for name, path in ABSENT.items()}
    async with api() as hr:
        own = await hr.get(f"/v1/canonical/{uid}")

    assert refused(other) == refused(absent)
    assert {reason(a) for a in other.values()} == {"DOCUMENT_NOT_FOUND"}
    assert {a.status_code for a in other.values()} == {404}
    assert own.status_code == 200  # the control: its own Source reads it


async def test_reads_need_the_read_scope_and_a_read_only_credential_also_reads_record_and_status(
    platform, api, store, conn
):
    uid, crv = await accepted(api, store, conn, A1, [KEPT])
    six = routes(uid, crv, KEPT[0])
    others = [
        ("POST", "/v1/batches", {"json": {"items": [A2]}}),
        ("POST", "/v1/batches/bat_1/finalize", {}),
        ("PUT", "/v1/batches/bat_1/items/0/files/a.md", {"content": b"x"}),
        ("GET", "/v1/batches/bat_1", {}),
        ("GET", "/v1/requests/req_1", {}),
        ("GET", "/v1/documents", {}),
        ("DELETE", "/v1/documents/A", {}),
        ("PUT", "/v1/resources/hr-new", {}),
        ("GET", "/v1/resources", {}),
        ("GET", "/v1/resources/hr-all", {}),
        ("DELETE", "/v1/resources/hr-all", {}),
    ]
    async with api(HR_SUBMIT) as submitter:
        unscoped = [await submitter.get(path) for path in six.values()]
    async with api(HR_READ) as reader:
        read = [await reader.get(path) for path in six.values()]
        elsewhere = [await reader.request(m, path, **kwargs) for m, path, kwargs in others]
    async with api("tok-not-registered") as stranger:
        unregistered = [await stranger.get(path) for path in six.values()]

    assert [(a.status_code, reason(a)) for a in unscoped] == [(403, "PERMISSION_DENIED")] * 6
    assert [a.status_code for a in read] == [200] * 6  # the control: `read` alone reads
    assert [(a.status_code, reason(a)) for a in elsewhere] == [(403, "PERMISSION_DENIED")] * len(
        others
    )
    assert [(a.status_code, reason(a)) for a in unregistered] == [(401, "UNAUTHENTICATED")] * 6


async def test_the_pep_asks_for_read_on_the_document_s_resource_and_a_deny_looks_like_absence(
    platform, api, store, conn, authorizer
):
    uid, crv = await accepted(api, store, conn, A1, [KEPT])
    deleted, deleted_crv = await accepted(
        api, store, conn, item("B", "1", file("b.md", "b", MD)), []
    )
    pending = await submitted(api, store, item("C", "1", file("c.md", "c", MD)))
    named = {
        "live": routes(uid, crv, KEPT[0]),
        "deleted": routes(deleted, deleted_crv, KEPT[0], "B"),
        "not ready": routes(pending["document_uid"], crv, KEPT[0], "C"),
    }
    async with api() as hr:
        assert (await hr.delete("/v1/documents/B")).status_code == 202
        authorizer.checked.clear()
        allowed = await hr.get(f"/v1/canonical/{uid}")
        checked = list(authorizer.checked)
        authorizer.outcome = "deny"
        denied = {k: {n: await hr.get(path) for n, path in six.items()} for k, six in named.items()}
        absent = {name: await hr.get(path) for name, path in ABSENT.items()}
        authorizer.outcome = "unavailable"
        undecided = [await hr.get(path) for path in named["live"].values()]

    assert allowed.status_code == 200
    assert checked == [(Ref(type="source", id="hr-km"), "read", "hr-km/hr-all")]
    for kind, answers in denied.items():
        assert refused(answers) == refused(absent), kind
    assert {reason(a) for a in absent.values()} == {"DOCUMENT_NOT_FOUND"}
    assert [(a.status_code, reason(a)) for a in undecided] == [(503, "AUTHZ_UNAVAILABLE")] * 6
    assert all(int(a.headers["retry-after"]) >= 1 for a in undecided)


async def test_a_document_without_a_canonical_revision_yet_is_404_canonical_not_ready(
    platform, api, store, conn
):
    entry = await submitted(api, store, A1)
    uid = entry["document_uid"]
    current = {k: v for k, v in routes(uid, "", KEPT[0]).items() if "exact" not in k}
    async with api() as hr:
        answers = {name: await hr.get(path) for name, path in current.items()}
        absent = await hr.get(ABSENT["content"])
        assert (await hr.delete("/v1/documents/A")).status_code == 202
        deleted = {name: await hr.get(path) for name, path in current.items()}

    assert [(a.status_code, reason(a)) for a in answers.values()] == [
        (404, "CANONICAL_NOT_READY")
    ] * 4
    assert (absent.status_code, reason(absent)) == (404, "DOCUMENT_NOT_FOUND")
    # Deleted before any revision was accepted: deleted, not "not ready".
    assert [(a.status_code, reason(a)) for a in deleted.values()] == [(410, "DOCUMENT_DELETED")] * 4


async def test_a_deleted_document_is_410_and_a_new_generation_of_its_document_id_is_read_after_it(
    platform, api, store, conn
):
    old_uid, old_crv = await accepted(api, store, conn, A1, [KEPT])
    async with api() as hr:
        assert (await hr.delete("/v1/documents/A")).status_code == 202
        deleted = {n: await hr.get(path) for n, path in routes(old_uid, old_crv, KEPT[0]).items()}
    pending = await submitted(api, store, A1)
    async with api() as hr:
        before = await hr.get("/v1/documents/A/canonical")
    new_uid = pending["document_uid"]
    new_crv = await succeeded(conn, store, new_uid, pending["request_id"], [ADDED])
    async with api() as hr:
        after = await hr.get("/v1/documents/A/canonical")
        image = await hr.get(f"/v1/documents/A/canonical/artifacts/{ADDED[0]}")
        old = {n: await hr.get(path) for n, path in routes(old_uid, old_crv, KEPT[0]).items()}

    assert [(a.status_code, reason(a)) for a in deleted.values()] == [(410, "DOCUMENT_DELETED")] * 6
    assert new_uid != old_uid
    assert (before.status_code, reason(before)) == (404, "CANONICAL_NOT_READY")
    assert (after.status_code, after.headers["x-document-uid"]) == (200, new_uid)
    assert after.json()["revision"]["canonical_revision_id"] == new_crv
    assert (image.status_code, image.content) == (200, ADDED[3])
    assert {name: a.status_code for name, a in old.items() if "by id" not in name} == {
        name: 410 for name in old if "by id" not in name
    }


async def test_a_deleted_document_is_404_once_it_is_no_longer_visible(platform, api, store, conn):
    """§5.6, §11: 30 days after its deletion was judged."""
    uid, crv = await accepted(api, store, conn, A1, [KEPT])
    async with api() as hr:
        request_id = (await hr.delete("/v1/documents/A")).json()["request_id"]
        await conn.execute(
            "UPDATE request SET state = 'enforced', terminal_at = now() - interval '31 days'"
            " WHERE request_id = %s",
            (request_id,),
        )
        expired = {n: await hr.get(path) for n, path in routes(uid, crv, KEPT[0]).items()}

    assert [(a.status_code, reason(a)) for a in expired.values()] == [
        (404, "DOCUMENT_NOT_FOUND")
    ] * 6


async def test_each_decision_is_logged_and_no_log_line_holds_content_or_a_credential(
    platform, api, store, conn, authorizer, caplog
):
    uid, crv = await accepted(api, store, conn, A1, [KEPT])
    with caplog.at_level(logging.DEBUG):
        async with api() as hr:
            read = [await hr.get(path) for path in routes(uid, crv, KEPT[0]).values()]
            authorizer.outcome = "deny"
            denied = await hr.get(f"/v1/canonical/{uid}")
        async with api("tok-not-registered") as stranger:
            await stranger.get(f"/v1/canonical/{uid}")

    assert all(CANARY.encode() in r.content for r in read)  # the control: it was read
    assert denied.status_code == 404
    text = [f"{r.getMessage()} {r.__dict__}" for r in caplog.records]
    for secret in (CANARY, HR, "tok-not-registered"):
        assert not [line for line in text if secret in line], secret
    decided = [r.correlation for r in caplog.records if r.getMessage() == "canonical read decision"]  # type: ignore[attr-defined]
    assert [(d["document_uid"], d["outcome"], d["reason"]) for d in decided] == [
        *[(uid, "allow", None)] * 6,
        (uid, "deny", "no_relation"),
    ]
    assert all(d["decision_id"].startswith("dec_") for d in decided)


async def test_with_the_pilot_provider_a_deleted_document_whose_resource_is_gone_is_404(
    platform, pool, store, conn
):
    """The pilot provider denies a Resource that does not exist (#113), and a deny looks like
    absence; the Source may delete the Resource once its Documents' deletions are recorded."""
    application = app(AllowAll(pool), {}, CREDENTIALS, pool, Intake(store, SOURCES))
    transport = httpx.ASGITransport(application)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://api", headers={"authorization": f"Bearer {HR}"}
    ) as hr:
        _, finalized = await submit(hr, store, [A1])
        entry = of(finalized.json(), "A")
        await succeeded(conn, store, entry["document_uid"], entry["request_id"], [KEPT])
        assert (await hr.delete("/v1/documents/A")).status_code == 202
        deleted = await hr.get("/v1/documents/A/canonical")
        assert (await hr.delete("/v1/resources/hr-all")).status_code == 204
        gone = await hr.get("/v1/documents/A/canonical")
    answers = {}
    for token in (HR_READ, HR_SUBMIT):  # #492: the record and status, by scope
        async with httpx.AsyncClient(
            transport=transport, base_url="http://api", headers={"authorization": f"Bearer {token}"}
        ) as source:
            answers[token] = [await source.get(path) for path in record_and_status()]

    assert (deleted.status_code, reason(deleted)) == (410, "DOCUMENT_DELETED")  # the control
    assert (gone.status_code, reason(gone)) == (404, "DOCUMENT_NOT_FOUND")
    assert {(a.status_code, reason(a)) for a in answers[HR_READ]} == {(404, "NOT_FOUND")}
    record, status = answers[HR_SUBMIT]
    assert (record.status_code, status.status_code) == (200, 200)
    assert record.json()["readiness"] == status.json()["readiness"] == "deleting"
    assert status.json()["deletion"]["state"] == "processing"


def record_and_status(document_id: str = "A") -> list[str]:
    """§5.6's two routes, which a credential holding only `read` also reaches (#492)."""
    return [f"/v1/documents/{document_id}", f"/v1/documents/{document_id}/status"]


async def test_a_read_only_credential_reads_the_record_and_status_a_submit_credential_reads(
    platform, api, store, conn
):
    await accepted(api, store, conn, A1, [KEPT])
    await submitted(api, store, item("B", "1", file("b.md", "b", MD)))
    async with api() as hr:
        assert (await hr.delete("/v1/documents/B")).status_code == 202
    paths = record_and_status("A") + record_and_status("B")
    async with api(HR_SUBMIT) as submitter:
        expected = [await submitter.get(path) for path in paths]
    async with api(HR_READ) as reader:
        read = [await reader.get(path) for path in paths]

    assert [a.status_code for a in read] == [200] * 4
    assert [a.json() for a in read] == [a.json() for a in expected]
    assert read[1].json()["canonical"]["state"] == "ready"  # what the application waits for
    assert read[3].json()["deletion"]["request_id"].startswith("req_")


async def test_a_read_only_credential_s_record_and_status_ask_the_pep_and_a_deny_looks_like_absence(
    platform, api, store, conn, authorizer, caplog
):
    uid, _ = await accepted(api, store, conn, A1, [KEPT])
    deleted = await submitted(api, store, item("B", "1", file("b.md", "b", MD)))
    async with api() as hr:
        assert (await hr.delete("/v1/documents/B")).status_code == 202
    async with api(HR_SUBMIT) as submitter:
        missing = [await submitter.get(path) for path in record_and_status("absent")]
    authorizer.checked.clear()
    with caplog.at_level(logging.INFO):
        async with api(HR_READ) as reader:
            allowed = [await reader.get(path) for path in record_and_status()]
            checked = list(authorizer.checked)
            authorizer.outcome = "deny"
            denied = {d: [await reader.get(p) for p in record_and_status(d)] for d in ("A", "B")}
            absent = [await reader.get(path) for path in record_and_status("absent")]
            authorizer.outcome = "unavailable"
            undecided = [await reader.get(path) for path in record_and_status()]

    def errors(answers: list[httpx.Response]) -> list[tuple[int, dict]]:
        return [(a.status_code, a.json()["error"]) for a in answers]

    assert [a.status_code for a in allowed] == [200, 200]
    assert checked == [(Ref(type="source", id="hr-km"), "read", "hr-km/hr-all")] * 2
    # A deny, of a deleted Document too, is the route's own "no such document".
    assert errors(denied["A"]) == errors(denied["B"]) == errors(absent) == errors(missing)
    assert {(a.status_code, reason(a)) for a in absent} == {(404, "NOT_FOUND")}
    assert [(a.status_code, reason(a)) for a in undecided] == [(503, "AUTHZ_UNAVAILABLE")] * 2
    assert all(int(a.headers["retry-after"]) >= 1 for a in undecided)
    decided = [r.correlation for r in caplog.records if r.getMessage() == "canonical read decision"]  # type: ignore[attr-defined]
    assert [(d["document_uid"], d["outcome"]) for d in decided] == [
        *[(uid, "allow")] * 2,
        *[(uid, "deny")] * 2,
        *[(deleted["document_uid"], "deny")] * 2,
    ]


async def test_a_submit_credential_s_record_and_status_do_not_ask_the_pep(
    platform, api, store, conn, authorizer
):
    await accepted(api, store, conn, A1, [KEPT])
    authorizer.checked.clear()
    authorizer.outcome = "deny"
    answers = []
    for token in (HR_SUBMIT, HR):  # HR holds `read` beside `submit`
        async with api(token) as source:
            answers += [await source.get(path) for path in record_and_status()]

    assert [a.status_code for a in answers] == [200] * 4
    assert authorizer.checked == []


async def test_a_read_only_credential_gets_another_source_s_record_and_status_as_absent(
    platform, api, store
):
    async with api(FIN) as fin:
        await submit(fin, store, [item("F", "1", file("f.md", "f", MD))])
        own = [await fin.get(path) for path in record_and_status("F")]
    async with api(HR_READ) as reader:
        other = [await reader.get(path) for path in record_and_status("F")]
        absent = [await reader.get(path) for path in record_and_status("absent")]

    assert [a.status_code for a in own] == [200, 200]  # the control: fin-km reads its own
    assert [(a.status_code, a.json()["error"]) for a in other] == [
        (a.status_code, a.json()["error"]) for a in absent
    ]
    assert {a.status_code for a in other} == {404}


async def test_a_generation_created_after_the_decision_is_not_answered_to_a_read_only_credential(
    platform, api, store, conn, authorizer
):
    """The decision covers the generation it found; a new one, created between the decision and
    the read, could be in a Resource nobody asked about (#492)."""
    await accepted(api, store, conn, A1, [KEPT])
    allowed = authorizer.check

    async def replaced_during(subject, action, resource_id, *, actor=None, trace_id):
        decision = await allowed(subject, action, resource_id, actor=actor, trace_id=trace_id)
        authorizer.check = allowed  # once: the resubmission's own `place` check asks it too
        async with api() as hr:
            assert (await hr.delete("/v1/documents/A")).status_code == 202
            await submit(hr, store, [A1])
        return decision

    async with api(HR_READ) as reader:
        raced = []
        for path in record_and_status():
            authorizer.check = replaced_during
            raced.append(await reader.get(path))
        after = [await reader.get(path) for path in record_and_status()]
        absent = [await reader.get(path) for path in record_and_status("absent")]

    assert [(a.status_code, a.json()["error"]) for a in raced] == [
        (a.status_code, a.json()["error"]) for a in absent
    ]
    assert [a.status_code for a in after] == [200, 200]  # the control: the next call reads it
