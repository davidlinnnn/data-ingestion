"""The deletion a Source sees (#334, admission spec §5.5-§5.8, §8, §11; ADR-0017): the Document is
`deleting` until the enforcement judgment and `deleted` from it, and a deleted generation leaves
the API 30 days after the judgment. The projections' workers call /handoff/v1/, the Source calls
/v1/, and `enforce` runs one judgment as its CronJob does."""

# ruff: noqa: F811 (the fixture api of test_readiness, imported, is a test parameter)

from datetime import UTC, datetime
from typing import Any

import pytest

from kp_admission import deletion
from tests.admission.test_handoff import accept, acknowledged, take
from tests.admission.test_readiness import api, listed, profile, seen, worked  # noqa: F401
from tests.admission.test_status import document

pytestmark = pytest.mark.docker


async def enforce(conn, now: datetime | None = None):
    return await deletion.enforce(conn, now or datetime.now(UTC), restore=0)


async def record(api, document_id: str = "A") -> dict[str, Any]:
    """The Document's record (§5.6)."""
    async with api("s1") as source:
        response = await source.get(f"/v1/documents/{document_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def delete(api, document_id: str = "A") -> dict[str, Any]:
    async with api("s1") as source:
        response = await source.delete(f"/v1/documents/{document_id}")
    assert response.status_code == 202, response.text
    return response.json()


async def held(api, conn, document_id: str = "A") -> str:
    """A Document of s1 that `retrieval`, its only required projection, wrote: its uid."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn, document_id)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    return uid


async def removed(conn, *uids: str) -> None:
    """`retrieval` takes the removals of `uids`, confirms each, clears its store, reports done."""
    now = datetime.now(UTC)
    offers = [o for o in await take(conn, now) if o.document_uid in uids]
    found = sorted((o.document_uid, o.action) for o in offers)
    assert found == [(u, "remove") for u in sorted(uids)]
    for offer in offers:
        await acknowledged(conn, offer, now)


async def clock(conn) -> datetime:
    """The database's clock, which stamps the deletion and the judgment."""
    return (await (await conn.execute("SELECT clock_timestamp()")).fetchone())[0]


def at(text: str) -> datetime:
    return datetime.fromisoformat(text)


async def test_a_deletion_is_deleting_until_judged_then_deleted_since_the_judgment(api, conn):
    """§7.1, §8: `deleting` from the deletion, through a removal acknowledged and not yet judged,
    to `deleted` at the judgment, which is its `since`; the emptied fields hold in both."""
    await held(api, conn)
    before = await clock(conn)
    await delete(api)
    after = await clock(conn)
    deleting, its_record = await seen(api), await record(api)
    await worked(api, "retrieval")  # the removal: confirmed, store cleared, done
    removed_ = await seen(api)
    judging = await clock(conn)
    assert await enforce(conn) == {"enforced": 1}
    judged = await clock(conn)
    deleted, deleted_record = await seen(api), await record(api)

    assert (deleting["readiness"], its_record["readiness"]) == ("deleting", "deleting")
    assert before <= at(deleting["since"]) <= after
    assert (removed_["readiness"], removed_["since"]) == ("deleting", deleting["since"])
    assert (deleted["readiness"], deleted_record["readiness"]) == ("deleted", "deleted")
    assert judging <= at(deleted["since"]) <= judged
    for status in (deleting, removed_, deleted):
        assert (status["canonical"], status["serving"], status["latest"]) == (None, [], None)
    for fields in (its_record, deleted_record):
        assert (fields["title"], fields["source_url"], fields["metadata"]) == (None, None, None)


async def test_a_deleted_generation_leaves_30_days_after_its_judgment_and_never_before(api, conn):
    """§11: a generation judged 31 days ago is 404 and out of the list; one judged 29 days ago
    is not; one recorded 31 days ago and never judged stays, however old."""
    await profile(conn, "retrieval")
    for document_id in "ABC":
        uid, srv = await document(conn, document_id)
        await accept(conn, uid, srv)
    await worked(api, "retrieval")
    for document_id in "ABC":
        await delete(api, document_id)
    await removed(conn, "doc_s1_A", "doc_s1_B")
    assert await enforce(conn) == {"enforced": 2, "held": 1}
    await conn.execute("UPDATE document SET deleted_at = deleted_at - interval '31 days'")
    for document_id, days in (("A", 31), ("B", 29)):
        await conn.execute(
            "UPDATE request SET terminal_at = terminal_at - make_interval(days => %s)"
            " WHERE kind = 'delete' AND document_uid = %s",
            (days, f"doc_s1_{document_id}"),
        )
    async with api("s1") as source:
        gone = [
            (await source.get(path)).status_code
            for path in ("/v1/documents/A", "/v1/documents/A/status")
        ]

    assert gone == [404, 404]
    assert (await record(api, "B"))["readiness"] == "deleted"
    assert ((await seen(api, "C"))["readiness"], (await record(api, "C"))["readiness"]) == (
        "deleting",
        "deleting",
    )
    assert await listed(api) == ["B", "C"]


async def test_the_list_shows_a_deleting_generation_beside_the_new_one_and_filters_it(api, conn):
    """§5.7, §8: a deletion's generation is listed `deleting` with no `latest` and no flag, beside
    the generation declared after it, which the Document routes show."""
    old = await held(api, conn)
    await delete(api)
    new, _ = await document(conn, "A", generation=2)
    async with api("s1") as source:
        entries = (await source.get("/v1/documents")).json()["documents"]

    assert [(e["document_uid"], e["readiness"]) for e in entries] == [
        (old, "deleting"),
        (new, "not_ready"),
    ]
    assert (entries[0]["latest"], entries[0]["needs_source_action"]) == (None, False)
    assert await listed(api, readiness="deleting") == ["A"]
    assert await listed(api, readiness="deleted") == []
    assert (await seen(api))["document_uid"] == new
