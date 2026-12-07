"""Readiness from the handoff records (#414, admission spec §7.1, §7.4 "What a Source sees, read
from the records" and "Readiness changes"): a projection serves the revision its record in the
Document's current Resource holds as served, recomputed after the reports route and by the scan.
The projections' workers call the /handoff/v1/ routes; the Source reads its Document."""

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from psycopg_pool import AsyncConnectionPool

from kp_admission import adoption, handoff, handoff_declare, knowledge_profile, scan, status
from kp_admission.api import app
from kp_admission.batches import Intake
from kp_admission.requests import record_outcome
from kp_admission.storage import FakeObjectStore
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import INTAKE, PIPELINES, candidate, newer, resource, revision
from tests.admission.test_batches import PDF, file, item, submit
from tests.admission.test_handoff import accept
from tests.admission.test_handoff_api import ERROR
from tests.admission.test_status import credential, digest, document

pytestmark = pytest.mark.docker


@pytest.fixture
async def api(dsn):
    """A client per bearer token: `s1` is the Source, a pipeline's track its projection."""
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(
            FakeAuthorizer(),
            {},
            {digest("s1"): credential("s1")},
            pool,
            INTAKE,
            pipelines={digest(track): p for track, p in PIPELINES.items()},
        )

        def connect(token: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(application),
                base_url="http://api",
                headers={"authorization": f"Bearer {token}"},
            )

        yield connect


async def profile(conn, *projections: str) -> None:
    await knowledge_profile.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=list(projections)
    )


async def finalized(conn, uid: str) -> str:
    """A newer Source Revision, version 2, made the Document's latest as finalization does."""
    srv = await newer(conn, uid)
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (srv, uid)
    )
    await status.refresh(conn, [uid])
    return srv


async def offers(http: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await http.post("/handoff/v1/offers", json={"limit": 100})
    assert response.status_code == 200, response.text
    return response.json()["offers"]


async def worked(api, projection: str, outcome: str = "done") -> list[dict[str, Any]]:
    """The projection's worker: every offer taken, confirmed when it writes, reported `outcome`."""
    async with api(projection) as http:
        taken = await offers(http)
        tokens = [o["token"] for o in taken]
        if tokens and outcome == "done":
            confirmed = await http.post("/handoff/v1/confirmations", json={"tokens": tokens})
            assert {a["answer"] for a in confirmed.json()["answers"]} == {"write"}
        error = {} if outcome == "done" else {"error": ERROR}
        if tokens:
            items = [{"token": t, "outcome": outcome} | error for t in tokens]
            reported = await http.post("/handoff/v1/reports", json={"items": items})
            assert {r["result"] for r in reported.json()["results"]} == {"taken"}
    return taken


async def seen(api, document_id: str = "A") -> dict[str, Any]:
    """The Document's status (§5.6)."""
    async with api("s1") as source:
        response = await source.get(f"/v1/documents/{document_id}/status")
    assert response.status_code == 200, response.text
    return response.json()


async def listed(api, **params: str) -> list[str]:
    async with api("s1") as source:
        found = (await source.get("/v1/documents", params=params)).json()
    return [d["document_id"] for d in found["documents"]]


def states(view: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    """The serving rows of the projections that serve a revision."""
    return [
        (s["projection"], s["state"], s["source_version"])
        for s in view["serving"]
        if s["state"] != "not_ready"
    ]


async def test_readiness_reads_what_the_record_of_each_projection_serves(api, conn):
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)

    before = await seen(api)
    await worked(api, "retrieval")
    one = await seen(api)
    by_retrieval, by_wiki = (
        await listed(api, projection="retrieval"),
        await listed(api, projection="wiki"),
    )
    await worked(api, "wiki")
    both = await seen(api)
    srv2 = await finalized(conn, uid)
    stale = await seen(api)
    await accept(conn, uid, srv2)
    owed = await seen(api)  # accepted, not yet acknowledged
    async with api("retrieval") as http:  # a write over the served revision, let through
        [offer] = await offers(http)
        await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
        writing = await seen(api)
        done = [{"token": offer["token"], "outcome": "done"}]
        await http.post("/handoff/v1/reports", json={"items": done})
    behind = await seen(api)
    await worked(api, "wiki")
    caught_up = await seen(api)

    assert (before["readiness"], states(before)) == ("canonical_ready", [])
    assert (one["readiness"], states(one)) == ("partially_ready", [("retrieval", "ready", "1")])
    assert (by_retrieval, by_wiki) == (["A"], [])
    assert both["readiness"] == "ready" and both["since"] > one["since"]
    assert both["serving"] == [
        {"projection": p, "state": "ready", "source_version": "1"} for p in ("retrieval", "wiki")
    ]
    assert stale["readiness"] == "ready_stale" and stale["since"] > both["since"]
    assert states(stale) == [("retrieval", "stale", "1"), ("wiki", "stale", "1")]
    assert (owed["readiness"], states(owed), owed["since"]) == (
        "ready_stale", states(stale), stale["since"]
    )  # fmt: skip
    assert (writing["readiness"], states(writing)) == ("ready_stale", states(stale))
    assert states(behind) == [("retrieval", "ready", "2"), ("wiki", "stale", "1")]
    assert behind["readiness"] == "ready_stale"
    assert caught_up["readiness"] == "ready" and caught_up["since"] > stale["since"]


async def test_a_write_confirmed_or_in_another_resource_serves_nothing(api, conn):
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)

    async with api("retrieval") as http:
        [offer] = await offers(http)
        await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
        confirmed = await seen(api)
        await http.post("/handoff/v1/reports", json={"items": [
            {"token": offer["token"], "outcome": "done"}
        ]})  # fmt: skip
    acknowledged = await seen(api)
    await conn.execute("UPDATE source_revision SET source_version = '9'")  # #258's rewrite
    renumbered = await seen(api)
    await conn.execute(
        "UPDATE document SET resource_id = 's1/other' WHERE document_uid = %s", (uid,)
    )
    moved = await seen(api)

    assert (confirmed["readiness"], states(confirmed)) == ("canonical_ready", [])
    assert acknowledged["readiness"] == "ready"
    assert states(renumbered) == [("retrieval", "ready", "9")]  # read when it answers
    assert (moved["readiness"], states(moved)) == ("canonical_ready", [])


async def test_a_reset_and_a_skip_change_no_readiness(api, conn):
    """G1: a reset voids acknowledgements for the handoff, not what a Source is shown; a skip
    keeps the revision served before."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    ready = await seen(api)

    async with api("retrieval") as http:
        reset = await http.post("/handoff/v1/resets", json={"number": 1})
    after_reset = await seen(api)
    await status.refresh(conn, [uid])
    await scan.run(conn, datetime.now(UTC))
    recomputed = await seen(api)
    srv2 = await finalized(conn, uid)
    await accept(conn, uid, srv2)
    stale = await seen(api)
    [offer] = await worked(api, "retrieval", "skipped")
    skipped = await seen(api)

    assert reset.json()["applied"] is True
    for view in (after_reset, recomputed):
        assert (view["readiness"], view["serving"], view["since"]) == (
            "ready", ready["serving"], ready["since"]
        )  # fmt: skip
    assert (offer["action"], offer["source_revision_id"]) == ("write", srv2)
    assert (skipped["readiness"], states(skipped)) == ("ready_stale", [("retrieval", "stale", "1")])
    assert skipped["since"] == stale["since"]


async def test_a_removal_acknowledged_clears_what_the_projection_serves(api, conn):
    """A projection dropped from the Knowledge Profile removes its copy; added again, it counts
    at once and serves nothing until it writes again."""
    await profile(conn, "retrieval", "wiki")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    await worked(api, "wiki")

    async def changed(*projections: str) -> None:
        await profile(conn, *projections)
        await handoff_declare.run(conn, handoff_declare.Declarations(), datetime.now(UTC))
        await status.refresh_source(conn, "s1")

    await changed("retrieval")
    dropped = await seen(api)
    [removal] = await worked(api, "wiki")
    await changed("retrieval", "wiki")
    added = await seen(api)

    assert (dropped["readiness"], states(dropped)) == ("ready", [("retrieval", "ready", "1")])
    assert removal["action"] == "remove"
    assert (added["readiness"], states(added)) == (
        "partially_ready", [("retrieval", "ready", "1")]
    )  # fmt: skip
    assert added["since"] > dropped["since"]


async def test_a_resent_report_finishes_the_recompute_its_first_send_missed(api, conn):
    """§7.4: the recompute follows the report's commit; a report whose answer was lost is sent
    again, `ignored`, and the resend records `since`."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    created = await seen(api)

    async with api("retrieval") as http:
        [offer] = await offers(http)
        await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
        item = handoff.ReportItem(token=offer["token"], outcome="done")
        # The api's pod ends after the report's commit, before its recompute.
        await handoff.report(conn, PIPELINES["retrieval"], [item], datetime.now(UTC))
        missed = await seen(api)
        resent = await http.post("/handoff/v1/reports", json={"items": [item.model_dump()]})
    finished = await seen(api)

    assert (missed["readiness"], missed["since"]) == ("ready", created["since"])
    assert resent.json() == {"results": [{"result": "ignored"}]}
    assert finished["readiness"] == "ready" and finished["since"] > created["since"]


async def test_the_scan_records_readiness_a_recompute_left_behind(api, conn):
    """The scan is the backstop of a recompute that did not run, and corrects a stored readiness
    the records do not give, such as a readiness stored before the migration."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await document(conn, "B")
    await conn.execute(  # B as a readiness stored before the migration: ready, a day ago
        "UPDATE document SET readiness = 'ready', readiness_since = now() - interval '1 day'"
        " WHERE document_id = 'B'"
    )
    async with api("retrieval") as http:
        [offer] = [o for o in await offers(http) if o["document_uid"] == uid]
        await http.post("/handoff/v1/confirmations", json={"tokens": [offer["token"]]})
    item = handoff.ReportItem(token=offer["token"], outcome="done")
    await handoff.report(conn, PIPELINES["retrieval"], [item], datetime.now(UTC))
    missed, left = await seen(api), await seen(api, "B")

    await scan.run(conn, datetime.now(UTC))
    recorded, corrected = await seen(api), await seen(api, "B")

    assert missed["readiness"] == "ready" and left["readiness"] == "not_ready"
    assert recorded["since"] > missed["since"]
    assert corrected["readiness"] == "not_ready" and corrected["since"] > left["since"]


async def test_the_scan_refreshes_only_a_readiness_the_records_no_longer_give(conn):
    """The scan reads every live Document's readiness per page and refreshes those the records
    no longer give: a run over correct Documents counts none; one left behind is corrected and
    counted."""
    await profile(conn, "retrieval")
    for document_id in "ABC":
        await document(conn, document_id)
    await status.refresh_live(conn)  # each one's readiness as the records give it
    given = await readinesses(conn)

    correct, _ = await status.refresh_live(conn)
    await conn.execute("UPDATE document SET readiness = 'ready' WHERE document_id = 'B'")
    left, _ = await status.refresh_live(conn)

    assert (correct, left) == (0, 1)
    assert await readinesses(conn) == given


async def readinesses(conn) -> list[tuple[str, str]]:
    cursor = await conn.execute("SELECT document_id, readiness FROM document ORDER BY 1")
    return await cursor.fetchall()


async def test_a_refresh_that_finds_the_readiness_right_leaves_its_since(api, conn):
    """What the scan's read flagged may be right by the time the Document is locked: the
    recheck writes nothing."""
    await profile(conn, "retrieval")
    await document(conn)
    await status.refresh_live(conn)
    before = await seen(api)

    changed, _ = await status.refresh(conn, [before["document_uid"]])

    assert (changed, await seen(api)) == (0, before)


async def test_a_projection_failure_shows_on_no_document_field(api, conn):
    """ADR-0017 removes `attention[]`: a projection's failure shows on its request's row (§5.5),
    and the Document repeats only its request's own error."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    async with api("retrieval") as http:
        [offer] = await offers(http)
        failed = [{"token": offer["token"], "outcome": "failed", "error": ERROR}]
        assert (await http.post("/handoff/v1/reports", json={"items": failed})).status_code == 200

    view = await seen(api)
    assert "attention" not in view
    assert (view["readiness"], view["latest"]["error"]) == ("canonical_ready", None)


async def test_a_finalized_revision_makes_a_ready_document_stale_from_that_moment(dsn, conn):
    store = FakeObjectStore()
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(
            FakeAuthorizer(),
            {},
            {digest("s1"): credential("s1")},
            pool,
            Intake(store),
            pipelines={digest("retrieval"): PIPELINES["retrieval"]},
        )

        def api(token: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(application),
                base_url="http://api",
                headers={"authorization": f"Bearer {token}"},
            )

        await resource(conn, "s1/hr-all")
        await adoption.adopt(conn, tenant_id="t1", media_type=PDF, version="paper-pdf@1")
        await profile(conn, "retrieval")
        async with api("s1") as source:
            _, first = await submit(source, store, [item("A", "1", file("a.pdf", "a-1", PDF))])
        uid = first.json()["items"][0]["document_uid"]
        request_id = first.json()["items"][0]["request_id"]
        assert await record_outcome(
            conn, request_id, "succeeded", None, None, candidate(uid, request_id)
        )
        await worked(api, "retrieval")
        ready = await seen(api)

        async with api("s1") as source:
            _, second = await submit(source, store, [item("A", "2", file("a.pdf", "a-2", PDF))])
        stale = await seen(api)

    assert second.status_code == 202
    assert (ready["readiness"], stale["readiness"]) == ("ready", "ready_stale")
    assert stale["since"] > ready["since"]
    assert states(stale) == [("retrieval", "stale", "1")]


async def test_a_profile_change_refreshes_every_page_of_the_source_and_skips_a_deleted_one(
    conn, monkeypatch
):
    uids = sorted([(await revision(conn))[0] for _ in range(5)])
    await conn.execute("UPDATE document SET readiness = 'ready'")  # stale: nothing serves them
    await conn.execute(
        "UPDATE document SET deleted_at = now(), readiness = 'deleted' WHERE document_uid = %s",
        (uids[1],),
    )
    await profile(conn, "retrieval")
    pages, refresh = [], status.refresh

    async def spied(conn, page):
        pages.append(list(page))
        return await refresh(conn, page)

    monkeypatch.setattr(status, "PAGE", 2)
    monkeypatch.setattr(status, "refresh", spied)
    await status.refresh_source(conn, "s1")
    readiness = dict(
        await (await conn.execute("SELECT document_uid, readiness FROM document")).fetchall()
    )

    assert pages == [[uids[0], uids[2]], [uids[3], uids[4]]]
    assert readiness == {u: "deleted" if u == uids[1] else "not_ready" for u in uids}


async def test_a_source_requiring_no_projection_stays_canonical_ready(api, conn):
    uid, srv = await document(conn)
    created = await seen(api)
    await accept(conn, uid, srv)

    accepted = await seen(api)

    assert created["readiness"] == "not_ready"
    assert (accepted["readiness"], accepted["serving"]) == ("canonical_ready", [])
    assert accepted["canonical"]["state"] == "ready"


async def added(conn, *projections: str) -> None:
    """A Knowledge Profile change as `set-profile` and the declare walk apply it."""
    await profile(conn, *projections)
    await handoff_declare.run(conn, handoff_declare.Declarations(), datetime.now(UTC))
    await status.refresh_source(conn, "s1")


async def test_an_added_projection_makes_ready_documents_partially_ready_then_ready_again(
    api, conn
):
    """§7.1: a projection counts from the profile change that adds it, at once."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    ready = await seen(api)

    await added(conn, "retrieval", "wiki")
    partial = await seen(api)
    await worked(api, "wiki")
    again = await seen(api)

    assert ready["readiness"] == "ready"
    assert (partial["readiness"], states(partial)) == (
        "partially_ready", [("retrieval", "ready", "1")]
    )  # fmt: skip
    assert partial["since"] > ready["since"]
    assert again["readiness"] == "ready" and again["since"] > partial["since"]


async def test_a_later_projection_that_skips_leaves_the_document_partially_ready(api, conn):
    """§7.2's last row: nothing shows, and the Document stays partially_ready."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")
    await added(conn, "retrieval", "wiki")
    partial = await seen(api)

    [offer] = await worked(api, "wiki", "skipped")
    skipped = await seen(api)

    assert offer["action"] == "write"
    assert (skipped["readiness"], skipped["since"]) == ("partially_ready", partial["since"])


async def test_documents_stored_with_the_earlier_values_show_the_new_ones_and_the_scan_records_them(
    api, conn
):
    """An upgrade: the image before #333 stored `not_ready` for a Document with Canonical content
    that no required projection, or not every one, serves. A response computes readiness when it
    answers; the scan's first run records the new value, with its own time as `since` (§13)."""
    await profile(conn, "retrieval", "wiki")
    states_ = {}
    for document_id in "ABCDE":
        uid, srv = await document(conn, document_id)
        if document_id != "A":  # A: no Canonical Revision
            await accept(conn, uid, srv)
        states_[document_id] = uid
    await worked(api, "retrieval")  # B, C, D, E: retrieval serves them
    async with api("wiki") as http:  # D and E: wiki too
        tokens = [
            o["token"]
            for o in await offers(http)
            if o["document_uid"] in (states_["D"], states_["E"])
        ]
        await http.post("/handoff/v1/confirmations", json={"tokens": tokens})
        items = [{"token": t, "outcome": "done"} for t in tokens]
        await http.post("/handoff/v1/reports", json={"items": items})
    await finalized(conn, states_["E"])  # E: a newer Source Revision nobody serves yet
    await conn.execute("DELETE FROM handoff_record WHERE document_uid = %s", (states_["B"],))
    # As the earlier image stores them, a day ago: not_ready unless every projection serves.
    await conn.execute(
        "UPDATE document SET readiness = CASE document_id WHEN 'D' THEN 'ready'"
        " WHEN 'E' THEN 'ready_stale' ELSE 'not_ready' END,"
        " readiness_since = '2026-12-01T00:00:00Z'"
    )
    expected = {
        "A": "not_ready", "B": "canonical_ready", "C": "partially_ready", "D": "ready",
        "E": "ready_stale",
    }  # fmt: skip

    shown = {d: await seen(api, d) for d in "ABCDE"}
    corrected, _ = await status.refresh_live(conn)
    recorded = {d: await seen(api, d) for d in "ABCDE"}

    assert {d: v["readiness"] for d, v in shown.items()} == expected
    assert {v["since"] for v in shown.values()} == {"2026-12-01T00:00:00Z"}
    assert corrected == 2  # B and C
    assert await readinesses(conn) == sorted(expected.items())
    for d, view in recorded.items():
        assert view["readiness"] == expected[d]
        moved = view["since"] > "2026-12-01T00:00:00Z"
        assert moved == (d in "BC"), d


@pytest.mark.parametrize("projections", [(), ("retrieval",), ("retrieval", "wiki")])
async def test_the_first_acceptance_records_canonical_ready_and_the_scan_corrects_nothing(
    api, conn, projections
):
    """§7.4 Readiness changes: the acceptance's own transaction records it, since nothing can
    serve a Document before its first Canonical Revision."""
    await profile(conn, *projections)
    uid, srv = await document(conn)
    created = await seen(api)

    await accept(conn, uid, srv)
    accepted = await seen(api)
    corrected, _ = await status.refresh_live(conn)

    assert (accepted["readiness"], corrected) == ("canonical_ready", 0)
    assert accepted["since"] > created["since"]
    assert await readinesses(conn) == [("A", "canonical_ready")]


async def test_a_later_acceptance_leaves_readiness_and_since(api, conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    first = await seen(api)

    await accept(conn, uid, await finalized(conn, uid))
    second = await seen(api)

    assert (second["readiness"], second["since"]) == ("canonical_ready", first["since"])


async def test_an_update_whose_projections_serve_the_older_revision_is_ready_stale(api, conn):
    """§5.6: the newer Source Revision's Canonical content is ready while the projections still
    serve the one before it."""
    await profile(conn, "retrieval")
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    await worked(api, "retrieval")

    crv = await accept(conn, uid, await finalized(conn, uid))
    updated = await seen(api)

    assert updated["readiness"] == "ready_stale"
    assert updated["canonical"] == {
        "state": "ready", "source_version": "2", "canonical_revision_id": crv
    }  # fmt: skip
    assert updated["serving"] == [
        {"projection": "retrieval", "state": "stale", "source_version": "1"}
    ]
