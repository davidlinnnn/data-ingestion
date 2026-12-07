"""The reference projection's query endpoint (#279) end to end: the real api with its authz API
over a paging fake (#204), the puller of #414 filling the projection's store, and the query app
over HTTP. Each test drives the puller step by step, then searches as a user."""

# ruff: noqa: F811 (the fixtures of test_reference_projection, imported, are test parameters)

import json
import logging
from datetime import datetime

import httpx
import pytest
from prometheus_client import REGISTRY, generate_latest
from psycopg_pool import AsyncConnectionPool

from kp_reference_projection import cli, projection, query
from kp_reference_projection.projection import Projection
from kp_sdk.projection import ProjectionClient
from tests.admission.support import digest, document, revised
from tests.admission.test_reference_projection import (  # noqa: F401 (fixtures)
    CREDENTIAL,
    Platform,
    accepted,
    authorizer,
    content,
    delete,
    enforce,
    handoff,
    platform,
    pool,
    published,
    reader,
    settle,
    store,
    view,
)

pytestmark = pytest.mark.docker

USERS = {digest("alice-token"): "alice"}


async def no_wait(_: float) -> None:
    pass


@pytest.fixture
async def client(platform, store):  # noqa: F811
    sdk = ProjectionClient("http://api", CREDENTIAL, transport=platform, sleep=no_wait)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(query.app(sdk, store, USERS)), base_url="http://query"
    ) as http:
        yield http
    await sdk.aclose()


async def search(client: httpx.AsyncClient, text: str, **fields) -> httpx.Response:
    return await client.post(
        "/v1/entries:search",
        json={"query": text} | fields,
        headers={"authorization": "Bearer alice-token"},
    )


async def found(client: httpx.AsyncClient, text: str, **fields) -> list[str]:
    response = await search(client, text, **fields)
    assert response.status_code == 200, response.text
    return [hit["document_uid"] for hit in response.json()["results"]]


async def written(
    conn, platform: Platform, reader: Projection, document_id: str, key: str, blocks: list[str]
) -> str:
    uid, _, _ = await published(conn, platform, document_id, blocks, key=key)
    await settle(reader)
    return uid


async def written_as(conn, platform: Platform, reader: Projection, body) -> str:
    """Document A accepted with the content object `body(srv, crv)` and written."""
    uid, srv = await document(conn)
    await accepted(conn, platform, uid, srv, "crv_e1", body(srv, "crv_e1"))
    await settle(reader)
    return uid


async def test_only_a_user_who_may_list_the_resource_finds_its_document(
    conn, platform, reader, client, authorizer
):
    uid = await written(conn, platform, reader, "A", "hr-all", ["# Travel", "Rules for trips."])

    allowed = await found(client, "trips")
    authorizer.resource_ids = ("s1/legal",)

    assert (allowed, await found(client, "trips")) == ([uid], [])


async def two_documents(conn, platform, reader) -> tuple[str, str]:
    a = await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])
    b = await written(conn, platform, reader, "B", "legal", ["Contracts for trips."])
    return a, b


async def test_every_page_of_the_list_is_read_including_after_an_empty_page(
    conn, platform, reader, client, authorizer
):
    a, b = await two_documents(conn, platform, reader)
    authorizer.resource_ids, authorizer.page_size = ("s1/hr-all", "s1/legal"), 1
    paged = await found(client, "trips")  # B's Resource is on the second page
    authorizer.pages = ((), ("s1/legal",))
    after_empty = await found(client, "trips")  # B's Resource follows an empty page

    assert (sorted(paged), after_empty) == (sorted([a, b]), [b])
    first_pages = [r for r in platform.sent if r.url.path.endswith("/list_resources")
                   and b"cursor" not in r.content]  # fmt: skip
    assert len(first_pages) == 2  # one listing per query: nothing reused


async def refuse_authz(request: httpx.Request) -> httpx.Response | None:
    if request.url.path.startswith("/authz/"):
        error = {"code": 503, "status": "UNAVAILABLE", "message": "No decision could be made.",
                 "details": [{"reason": "UNAVAILABLE"}]}  # fmt: skip
        return httpx.Response(503, json={"error": error})
    return None


async def unreachable_authz(request: httpx.Request) -> httpx.Response | None:
    if request.url.path.startswith("/authz/"):
        raise httpx.ConnectError("refused")
    return None


@pytest.mark.parametrize("failure", [refuse_authz, unreachable_authz])
async def test_no_decision_gives_no_content(conn, platform, reader, client, failure):
    await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])

    platform.hooks.append(failure)
    response = await search(client, "trips")

    assert response.status_code == 503
    assert "results" not in response.json()
    assert sum(r.url.path.startswith("/authz/") for r in platform.sent) == 2  # retried once


async def test_a_failed_page_reads_again_from_the_first_page(
    conn, platform, reader, client, authorizer
):
    a, b = await two_documents(conn, platform, reader)
    authorizer.resource_ids, authorizer.page_size = ("s1/hr-all", "s1/legal"), 1
    failed: list[bytes] = []

    async def fail_page_two_once(request: httpx.Request) -> httpx.Response | None:
        if b"cursor" in request.content and not failed:
            failed.append(request.content)
            return httpx.Response(500)
        return None

    platform.hooks.append(fail_page_two_once)
    hits = await found(client, "trips")

    listed = [r.content for r in platform.sent if r.url.path.endswith("/list_resources")]
    assert sorted(hits) == sorted([a, b])
    assert [b"cursor" in body for body in listed] == [False, True, False, True]


async def test_a_caller_without_a_registered_token_is_refused(reader, client):
    response = await client.post("/v1/entries:search", json={"query": "trips"},
                                 headers={"authorization": "Bearer mallory"})  # fmt: skip

    assert response.status_code == 401


async def test_the_trace_headers_and_the_actor_go_on_to_the_authz_api(
    conn, platform, reader, client
):
    await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])
    trace = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    await client.post("/v1/entries:search", json={"query": "trips"}, headers={
        "authorization": "Bearer alice-token", "traceparent": trace, "x-request-id": "r-1",
        "x-actor-id": "research-agent"})  # fmt: skip

    [listing] = [r for r in platform.sent if r.url.path.endswith("/list_resources")]
    assert (listing.headers["traceparent"], listing.headers["x-request-id"]) == (trace, "r-1")
    assert json.loads(listing.content)["actor"] == {"type": "client", "id": "research-agent"}
    assert json.loads(listing.content)["subject"] == {"type": "user", "id": "alice"}


async def stored_texts(projection_store) -> list[tuple]:
    async with projection_store.connection() as conn:
        rows = await conn.execute("SELECT resource_id, markdown, cited FROM entry ORDER BY 1")
        return await rows.fetchall()


async def test_a_deleted_document_is_not_found_once_the_puller_removed_it(
    conn, platform, reader, client
):
    await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])
    await delete(conn)
    before = await found(client, "trips")  # removal is the puller's cleanup (ADR-0014)

    await settle(reader)

    assert (len(before), await found(client, "trips")) == (1, [])
    assert await stored_texts(reader.store) == []  # no copy left


async def test_a_result_names_its_served_revision_and_latest_only_leaves_out_a_stale_one(
    conn, platform, reader, client
):
    uid = await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])
    await revised(conn, uid, "srv_2")
    body = content("srv_2", "crv_a2", ["Rules for trips, revised."])
    await accepted(conn, platform, uid, "srv_2", "crv_a2", body)
    during: list = []

    async def look(request: httpx.Request) -> None:
        if request.url.path == "/handoff/v1/confirmations" and not during:  # taken, not written
            during.extend([(await search(client, "trips")).json()["results"]])
            during.append(await found(client, "trips", latest_only=True))

    platform.hooks.append(look)
    await settle(reader)
    [fresh] = (await search(client, "trips", latest_only=True)).json()["results"]

    times = dict(await (await conn.execute(
        "SELECT source_revision_id, created_at FROM source_revision")).fetchall())  # fmt: skip
    [[hit], latest_only] = during
    assert hit == {
        "document_uid": uid,
        "resource_id": "s1/hr-all",
        "source_revision_id": "srv_s1_A",
        "source_revision_created_at": times["srv_s1_A"].isoformat().replace("+00:00", "Z"),
        "canonical_revision_id": "crv_a1",
        "stale": True,
        "snippet": "Rules for **trips**",
        "tables": [],
        "title": "Travel",
        "source_url": None,
        "metadata": {"km": "HR"},
    }
    assert latest_only == []
    assert (fresh["source_revision_id"], fresh["canonical_revision_id"], fresh["stale"]) == (
        "srv_2",
        "crv_a2",
        False,
    )
    assert datetime.fromisoformat(fresh["source_revision_created_at"]) == times["srv_2"]


NESTED = {"km": {"folder": "HR", "tags": ["travel", 2]}, "n": 2**63 - 1}  # any JSON value (#455)


async def test_only_a_reader_who_may_read_the_document_gets_its_title_source_url_and_metadata(
    conn, platform, reader, client, authorizer
):
    uid, _, _ = await published(conn, platform, "A", ["Rules for trips."])
    await conn.execute(
        "UPDATE document SET source_url = 'https://km/a', metadata = %s WHERE document_uid = %s",
        (json.dumps(NESTED), uid),
    )
    await settle(reader)
    [hit] = (await search(client, "trips")).json()["results"]
    allowed, authorizer.resource_ids = authorizer.resource_ids, ("s1/legal",)
    other = (await search(client, "trips")).json()["results"]
    authorizer.resource_ids = allowed
    await delete(conn)
    await settle(reader)

    assert (hit["title"], hit["source_url"], hit["metadata"]) == ("Travel", "https://km/a", NESTED)
    assert other == [] and await found(client, "trips") == []
    async with reader.store.connection() as store:
        assert await (await store.execute("SELECT count(*) FROM entry")).fetchone() == (0,)


def fields_reads(platform: Platform, uid: str) -> int:
    return sum(1 for r in platform.sent if r.url.path == f"/read/v1/documents/{uid}")


async def held_after_a_reset(conn, platform, reader, change: str, first: str = "") -> str:
    """A, its row set by `first` before its write, `change` applied to its row alone (§6.5, no
    offer), then a Reset: the `bulk` offer of the revision the store holds."""
    uid, _, _ = await published(conn, platform, "A", ["Rules for trips."])
    for update in (first, "settle", change, "reset"):
        if update == "settle":
            await settle(reader)
        elif update == "reset":
            await reader.start(1)
        elif update:
            await conn.execute(f"UPDATE document SET {update} WHERE document_uid = %s", (uid,))
    await settle(reader)
    return uid


async def entry_version(store) -> str | None:
    """The entry row's xmin, which any write of the row changes; None before the row."""
    async with store.connection() as own:
        row = await (await own.execute("SELECT xmin::text FROM entry")).fetchone()
    return row and row[0]


async def test_a_held_revision_with_the_same_fields_is_acknowledged_with_no_write(
    conn, platform, reader, client
):
    at_confirm: list[str | None] = []

    async def look(request: httpx.Request) -> None:  # after the offered revision is marked
        if request.url.path == "/handoff/v1/confirmations":
            at_confirm.append(await entry_version(reader.store))

    platform.hooks.append(look)
    uid = await held_after_a_reset(conn, platform, reader, "")
    [hit] = (await search(client, "trips")).json()["results"]
    assert (hit["title"], hit["metadata"]) == ("Travel", {"km": "HR"})
    assert (platform.reads("crv_a1"), fields_reads(platform, uid)) == (1, 2)
    assert await entry_version(reader.store) == at_confirm[-1]  # no write after the confirm
    assert len(platform.reports("done")) == 2 and platform.reports("failed") == []


async def test_a_held_revision_whose_fields_changed_writes_them_without_its_content(
    conn, platform, reader, client
):
    uid = await held_after_a_reset(conn, platform, reader, "title = 'Trips', metadata = '{}'")
    [hit] = (await search(client, "trips")).json()["results"]
    assert (hit["title"], hit["metadata"], hit["canonical_revision_id"]) == ("Trips", {}, "crv_a1")
    assert (platform.reads("crv_a1"), fields_reads(platform, uid)) == (1, 2)


@pytest.mark.parametrize(
    ("first", "then"),
    [("1", "true"), ("1", "1.0"), ("0", "false"), ("1", "2")],  # the last: a change any == sees
)
async def test_a_metadata_value_of_another_json_type_is_a_change(
    conn, platform, reader, client, first, then
):
    await held_after_a_reset(
        conn,
        platform,
        reader,
        f"metadata = '{{\"n\": {then}}}'",
        f"metadata = '{{\"n\": {first}}}'",
    )
    [hit] = (await search(client, "trips")).json()["results"]
    assert json.dumps(hit["metadata"]) == f'{{"n": {then}}}'


async def test_a_query_on_a_store_without_the_fields_columns_answers_503(
    conn, platform, reader, client
):
    """The query role never applies the schema: before its puller has run, it cannot read."""
    await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])
    async with reader.store.connection() as own:
        await own.execute(
            "ALTER TABLE entry DROP COLUMN title, DROP COLUMN source_url, DROP COLUMN metadata"
        )
    assert (await search(client, "trips")).status_code == 503


async def test_a_failed_fields_read_is_reported_with_its_own_reason(conn, platform, reader):
    async def gone(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if path.startswith("/read/v1/documents/") and "/revisions/" not in path:
            body = {"error": {"code": 410, "status": "FAILED_PRECONDITION", "message": "gone",
                              "details": [{"reason": "DOCUMENT_DELETED"}]}}  # fmt: skip
            return httpx.Response(410, json=body)
        return None

    platform.hooks.append(gone)
    before = (
        REGISTRY.get_sample_value(
            "kp_projection_failures_total", {"step": "fields", "reason": "DOCUMENT_DELETED"}
        )
        or 0.0
    )
    await published(conn, platform, "A", ["Rules for trips."])
    await settle(reader)

    assert [i["error"]["reason"] for i in platform.reports("failed")] == ["DOCUMENT_DELETED"]
    after = REGISTRY.get_sample_value(
        "kp_projection_failures_total", {"step": "fields", "reason": "DOCUMENT_DELETED"}
    )
    assert after == before + 1


def item(ref: str, status: str, method: str = "table-status") -> dict:
    return {"item_id": ref, "target_refs": [ref], "status": status, "signals": [],
            "method_ref": {"id": method, "version": "1", "digest": "0"},
            "scope": "item", "origin": "reconstruction", "content": ""}  # fmt: skip


def enriched(srv: str, crv: str, canary: str = "") -> dict:
    """A content object (content spec §3) with a disputed formula and table and an unverified
    formula and table; the search term `kinetic` is only in the disputed formula."""
    return {
        "revision": {"canonical_revision_id": crv, "source_revision_id": srv},
        "blocks": [
            {"ref": "#/texts/0", "kind": "text", "markdown": f"Energy of motion. {canary}"},
            {"ref": "#/texts/1", "kind": "formula", "markdown": "$$\nE = kinetic + m c^2\n$$"},
            {"ref": "#/texts/2", "kind": "formula", "markdown": "$$\np = m v\n$$"},
            {"ref": "#/tables/0", "kind": "table", "markdown": "| mass | 42.7 |"},
            {"ref": "#/tables/1", "kind": "table", "markdown": "| speed | 7.5 |"},
        ],
        "enrichments": [
            item("#/texts/1", "disputed", "formula"),
            item("#/texts/2", "unverified", "formula"),
            item("#/tables/0", "disputed"),
            item("#/tables/1", "unverified"),
            {**item("#", "disputed", "document-summary"), "target_refs": ["#"]},  # no block
        ],
    }


async def test_a_snippet_withholds_disputed_formulas_and_tables_but_the_search_matches_them(
    conn, platform, reader, client
):
    uid = await written_as(conn, platform, reader, enriched)

    [hit] = (await search(client, "kinetic", limit=1)).json()["results"]

    assert hit["document_uid"] == uid
    assert "kinetic" not in hit["snippet"] and "42.7" not in hit["snippet"]
    assert "[withheld: disputed]" in hit["snippet"]
    [quoted] = (await search(client, "motion")).json()["results"]
    assert "p = m v" in quoted["snippet"]  # the unverified formula is quoted


# Two tables #298 judged wrong (`docs/validation/298`), their structure and error kind kept and
# their text synthetic (#84 U5). P15-T02, delivered `unverified`: two side-by-side sub-tables in
# one grid, their two header rows collapsed into one with the sub-table names over the label
# columns, a wrapped row label split into its own row; most values sit under no key. The
# `Bench-A` check shows the quoted value lies past the snippet's 30 words from the table's start.
SHIFTED = "\n".join(
    ["| Bench-A | | | | Bench-B | | X | Y |", "|---|---|---|---|---|---|---|---|"]
    + [
        f"| Agent-{n} | {n}1.5 | {n}2.5 | {n}3.5 | Agent-{n} | {n}4.5 | {n}5.5 | {n}6.5 |"
        for n in range(1, 7)
    ]
    + ["| Plus | | | | Plus | | | |"]
    + ["| Agent-7 | 71.5 | 72.5 | 77.7 | Agent-7 | 74.5 | 75.5 | 76.5 |"]
)
# P09-T00, delivered `disputed`: the model family column dropped, one label spanning a
# 10-row block that is not its own, and two blocks both keyed only `k2`.
SPANNED = (
    "<table><tr><th>Model</th><th>Method</th><th>Average</th></tr>"
    '<tr><td rowspan="10">small</td><td>m1</td><td>88.8</td></tr>'
    + "".join(f"<tr><td>m{n}</td><td>5{n}.0</td></tr>" for n in range(2, 11))
    + "".join(f"<tr><td>k2</td><td>m{n}</td><td>6{n}.0</td></tr>" for n in range(1, 5))
    + "".join(f"<tr><td>k2</td><td>m{n}</td><td>7{n}.0</td></tr>" for n in range(1, 5))
    + "</table>"
)
SPANNED_VALUES = [
    "88.8",
    *(f"5{n}.0" for n in range(2, 11)),
    *(f"{d}{n}.0" for d in (6, 7) for n in range(1, 5)),
]


def table_cases(srv: str, crv: str) -> dict:
    """A content object with the two judged tables and a Markdown source's own table (`grid`,
    no status, #316)."""
    grid = {"num_rows": 1, "num_cols": 2, "cells": []}
    return {
        "revision": {"canonical_revision_id": crv, "source_revision_id": srv},
        "blocks": [
            {"ref": "#/texts/0", "kind": "text", "markdown": "Results of the agents."},
            {"ref": "#/tables/0", "kind": "table", "markdown": SHIFTED},
            {"ref": "#/tables/1", "kind": "table", "markdown": SPANNED},
            {"ref": "#/tables/2", "kind": "table", "grid": grid, "markdown": "| own | 99.9 |"},
        ],
        "enrichments": [item("#/tables/0", "unverified"), item("#/tables/1", "disputed")],
    }


async def test_a_result_carries_the_status_of_each_table_it_may_quote(
    conn, platform, reader, client
):
    """The consumer check of #295: `unverified` values only with their status, `disputed`
    values never, a source's own table as it is."""
    await written_as(conn, platform, reader, table_cases)
    statuses = [
        {"ref": "#/tables/0", "status": "unverified"},
        {"ref": "#/tables/1", "status": "disputed"},
    ]

    [deep] = (await search(client, "77.7")).json()["results"]  # past 30 words into the table
    [withheld] = (await search(client, "88.8")).json()["results"]
    [own] = (await search(client, "99.9")).json()["results"]

    assert "77.7" in deep["snippet"] and "Bench-A" not in deep["snippet"]
    for value in SPANNED_VALUES:  # nothing of the disputed table, whatever the search
        assert all(value not in hit["snippet"] for hit in (deep, withheld, own)), value
    assert "99.9" in own["snippet"]
    assert deep["tables"] == withheld["tables"] == own["tables"] == statuses


async def test_no_canary_reaches_the_logs_or_the_metrics(conn, platform, reader, client, caplog):
    canary = "CANARY7f3a9c"
    caplog.set_level(logging.DEBUG)

    def canaried(srv: str, crv: str) -> dict:
        body = enriched(srv, crv, canary)
        body["blocks"][1]["markdown"] = f"$$\n{canary} = 1\n$$"  # in the disputed block too
        return body

    uid, srv = await document(conn)
    await conn.execute(
        "UPDATE document SET title = %s, source_url = %s, metadata = %s WHERE document_uid = %s",
        (f"T-{canary}", f"https://km/{canary}", json.dumps({"k": {"deep": canary}}), uid),
    )
    await accepted(conn, platform, uid, srv, "crv_e1", canaried(srv, "crv_e1"))
    await settle(reader)
    served = await found(client, canary)
    [hit] = (await search(client, canary)).json()["results"]
    platform.hooks.insert(0, refuse_authz)
    unavailable = await search(client, canary)
    platform.hooks[0] = unreachable_authz
    unreachable = await search(client, canary)

    assert (served, unavailable.status_code, unreachable.status_code) == ([uid], 503, 503)
    assert hit["title"] == f"T-{canary}"  # the fields reached the store: the check has a subject
    logged = "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
    assert caplog.records and canary not in logged
    assert canary not in generate_latest().decode()

    # The control: a line through the puller's logger that held a field is caught the same way.
    projection.log.info("leak %s", hit["source_url"])
    logged = "\n".join(f"{r.getMessage()} {r.exc_text or ''}" for r in caplog.records)
    assert canary in logged


@pytest.mark.parametrize("users", [None, "not json", '["alice"]'])
def test_the_query_process_exits_2_on_a_missing_or_malformed_setting(
    monkeypatch, root_logging, users
):
    for name, value in {"KP_PLATFORM_URL": "http://api", "KP_PROJECTION_CREDENTIAL": "c",
                        "KP_PROJECTION_DATABASE_URL": "postgresql://x"}.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    if users is None:
        monkeypatch.delenv("KP_QUERY_USERS", raising=False)
    else:
        monkeypatch.setenv("KP_QUERY_USERS", users)

    httpx_log = logging.getLogger("httpx")
    level = httpx_log.level
    try:
        assert cli.query_main() == 2
    finally:
        httpx_log.setLevel(level)  # query_main() quiets httpx for the whole process


@pytest.mark.parametrize(
    "listing", [{"outcome": "deny"}, {"pages": ((), ())}], ids=["deny", "all pages empty"]
)
async def test_a_denied_or_empty_listing_finds_nothing(
    conn, platform, reader, client, authorizer, listing
):
    await written(conn, platform, reader, "A", "hr-all", ["Rules for trips."])
    for name, value in listing.items():
        setattr(authorizer, name, value)

    assert await found(client, "trips") == []


async def test_an_unreadable_store_gives_no_content_and_is_counted(platform, reader):
    broken = AsyncConnectionPool("postgresql://nobody@127.0.0.1:1/none", open=False, timeout=0.2)
    await broken.open(wait=False)
    sdk = ProjectionClient("http://api", CREDENTIAL, transport=platform, sleep=no_wait)
    before = (
        REGISTRY.get_sample_value("kp_projection_queries_total", {"outcome": "store_unavailable"})
        or 0.0
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(query.app(sdk, broken, USERS)), base_url="http://query"
    ) as http:
        health = await http.get("/healthz")
        response = await search(http, "trips")
    await broken.close()
    await sdk.aclose()

    assert (health.status_code, response.status_code) == (200, 503)
    assert "results" not in response.json()
    after = REGISTRY.get_sample_value(
        "kp_projection_queries_total", {"outcome": "store_unavailable"}
    )
    assert after == before + 1


async def test_end_to_end_a_document_is_written_queried_updated_deleted_and_judged(
    conn, platform, reader, client
):
    """The flow CI runs on the handoff (#414): Canonical Acceptance, the reference projection's
    write, a query, a new revision, the deletion, its removal and the judgment."""
    uid, _, _ = await published(conn, platform, blocks=["Rules for trips."])
    await settle(reader)
    first = (await search(client, "trips")).json()["results"]
    ready = await view(platform)
    await revised(conn, uid, "srv_2")
    body = content("srv_2", "crv_a2", ["Rules for trips, revised."])
    await accepted(conn, platform, uid, "srv_2", "crv_a2", body)
    await settle(reader)
    updated = (await search(client, "revised")).json()["results"]
    await delete(conn)
    held = await enforce(conn)
    await settle(reader)

    assert [(h["document_uid"], h["canonical_revision_id"]) for h in first] == [(uid, "crv_a1")]
    assert ready["readiness"] == "ready"
    assert [(h["canonical_revision_id"], h["stale"]) for h in updated] == [("crv_a2", False)]
    assert (held, await found(client, "trips")) == ({"held": 1}, [])
    assert await enforce(conn) == {"enforced": 1}
    assert (await view(platform))["readiness"] == "deleted"
