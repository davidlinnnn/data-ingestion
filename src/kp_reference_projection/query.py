"""The reference projection's query side (#279): keyword search over the store of its serving
Build, limited to the Resources the user may read (#87 C2) and answering with the result
contract of canonical consumption DR E4. A second role: it never runs in the reader's process
(DR A7), and it only reads the store.

- **The user** comes from the bearer token, by its SHA-256 in `users`; a user id the caller
  names is never taken (authorization guide §5.1). An agent application that asks for the user
  names itself in `X-Actor-Id`, sent on as `actor` (§5.9).
- **The pre-filter** is every page of `list_resources`, read for each query and never cached
  (§5.4, §5.8). Without a decision (§5.6) the answer is `503` with no content. The stored
  `resource_id` is compared as an opaque string; nothing asks the platform about a Document at
  query time: removal is the reader's cleanup (ADR-0014).
- **The search** is PostgreSQL full-text search of each entry's whole Markdown; ranking is not a
  goal (`search` is the one place to change it).
- **A result** carries `document_uid`, `resource_id`, the served Source and Canonical Revisions,
  the Source Revision's time, `stale` and a snippet. `stale` is what this projection knows at
  query time: the reader has queued an event of the Document that no run has finished, such
  as a newer revision being written. An event the reader has not read yet does not show.
  `latest_only` leaves stale results out.
- **The snippet** quotes the entry's `cited` text, which withholds every block a `disputed`
  enrichment targets (LaTeX of a formula, a table's values); the search still matches them.
- **`tables`** gives the status of each PDF table of the Document (#295), so whatever table
  the snippet quotes, the result carries its status: an `unverified` value is never quoted
  without it (content spec §3.3). A Markdown source's own table has none and is not listed.
  shortcut: the snippet does not say which listed table it quotes; tie each fragment to its
  table's `ref` if a reader needs the binding the spec asks for.
- **A composite serving Build** (#282) answers one result per product: the Documents of one
  Resource, their Markdown joined in `document_uid` order and searched as one text. It names
  each Document with its served revisions and its `tables` (`documents`), is `stale` when one
  has an event no run finished or the product has Documents waiting for its mini-batch, and
  quotes the joined `cited` texts, so no Document's `disputed` block is quoted.

The query is in a POST body, so no access log holds it. Log lines carry the user id, the
actor, counts, status codes, reason codes and trace ids; never the query or content. The
metric `kp_projection_queries_total{outcome}` counts queries `served`, `unauthenticated`,
`no_decision` and `store_unavailable` (both `503`); latency and status codes are the mesh's.
`/healthz` answers on the event loop.
"""

import hashlib
import logging
from datetime import datetime
from typing import Any

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import Counter
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from kp_sdk import PlatformError
from kp_sdk.projection import ProjectionClient

log = logging.getLogger(__name__)

FORWARDED = ("traceparent", "x-request-id")
queries = Counter("kp_projection_queries", "search queries by outcome", ["outcome"])


class Search(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    latest_only: bool = False
    limit: int = Field(default=10, ge=1, le=100)


class TableStatus(BaseModel):
    ref: str
    status: str


class Hit(BaseModel):
    document_uid: str
    resource_id: str
    source_revision_id: str
    source_revision_created_at: datetime | None  # null until the platform's state gives it (#268)
    canonical_revision_id: str
    # E4 leaves the name to #76; this projection's meaning is in the module docstring.
    stale: bool
    snippet: str
    tables: list[TableStatus]


class Member(BaseModel):
    """A Document of a composite product, with the revisions served."""

    document_uid: str
    source_revision_id: str
    source_revision_created_at: datetime | None
    canonical_revision_id: str
    tables: list[TableStatus]


class Product(BaseModel):
    """A composite product (#282): one result for the Documents of one Resource."""

    resource_id: str
    documents: list[Member]
    stale: bool
    snippet: str


class Results(BaseModel):
    results: list[Hit] | list[Product]


def app(sdk: ProjectionClient, pool: AsyncConnectionPool[Any], users: dict[str, str]) -> FastAPI:
    """The query API over the store in `pool`, asking the authz API through `sdk`; `users` maps
    the SHA-256 hex of each user's bearer token to the user id."""
    api = FastAPI(title="Reference projection query")

    @api.get("/healthz")
    async def healthz() -> Response:
        return Response()

    @api.post("/v1/entries:search", response_model=Results)
    async def search_entries(body: Search, request: Request) -> Results | JSONResponse:
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        user = users.get(hashlib.sha256(token.encode()).hexdigest()) if token else None
        if user is None:
            queries.labels("unauthenticated").inc()
            return _error(401, "UNAUTHENTICATED", "A registered bearer token is required.")
        forwarded = {name: value for name in FORWARDED if (value := request.headers.get(name))}
        actor = request.headers.get("x-actor-id")
        try:
            readable = await sdk.readable(user, actor, forwarded)
        except PlatformError as error:
            queries.labels("no_decision").inc()
            log.warning(
                "no decision: user=%s actor=%s status=%s reason=%s trace_id=%s",
                user,
                actor,
                error.status,
                error.reason,
                error.trace_id,
            )
            return _error(503, "UNAVAILABLE", "No decision could be made.")
        try:
            find = search_products if await composite(pool) else search
            hits = await find(pool, body.query, readable, body.latest_only, body.limit)
        except psycopg.Error as error:  # its text may quote the query: the type only
            queries.labels("store_unavailable").inc()
            parts = forwarded.get("traceparent", "").split("-")
            log.warning(
                "store unavailable: user=%s actor=%s reason=%s trace_id=%s",
                user,
                actor,
                type(error).__name__,
                parts[1] if len(parts) == 4 else None,
            )
            return _error(503, "UNAVAILABLE", "The store cannot be read.")
        queries.labels("served").inc()
        log.info("search served: user=%s resources=%s hits=%s", user, len(readable), len(hits))
        return Results(results=hits)

    return api


async def composite(pool: AsyncConnectionPool[Any]) -> bool:
    """Whether the serving Build keeps composite products (#282)."""
    async with pool.connection() as conn:
        serving = await (
            await conn.execute("SELECT composite FROM build WHERE state = 'serving'")
        ).fetchone()
    return bool(serving and serving[0])


async def search(
    pool: AsyncConnectionPool[Any], text: str, readable: list[str], latest_only: bool, limit: int
) -> list[Hit]:
    """The entries of the serving Build in `readable` whose Markdown matches `text`."""
    # shortcut: the 'simple' configuration does not segment Chinese or Japanese text; add a
    # segmenting configuration if the pilot corpus has CJK documents.
    async with pool.connection() as conn:
        rows = await conn.execute(
            "SELECT e.document_uid, e.resource_id, e.source_revision_id,"
            " e.source_revision_created_at, e.canonical_revision_id, s.stale,"
            # An entry written before `tables` existed quotes nothing until it is written again.
            " ts_headline('simple', CASE WHEN e.tables IS NULL THEN '' ELSE e.cited END, q,"
            " 'StartSel=**, StopSel=**, MaxWords=30, MinWords=10, MaxFragments=2'),"
            " coalesce(e.tables, '[]')"
            " FROM entry e JOIN build b ON b.build_id = e.build_id AND b.state = 'serving',"
            " websearch_to_tsquery('simple', %(text)s) q,"
            # No registration is needed here: a run that registers holds the work row until
            # it ends the registration. Another Build's backlog, a candidate's, is not ours.
            " LATERAL (SELECT EXISTS (SELECT 1 FROM work w WHERE w.document_uid = e.document_uid"
            " AND w.build_id = e.build_id) AS stale) s"
            " WHERE e.markdown IS NOT NULL AND e.resource_id = ANY(%(readable)s)"
            " AND to_tsvector('simple', e.markdown) @@ q AND NOT (%(latest_only)s AND s.stale)"
            " ORDER BY ts_rank(to_tsvector('simple', e.markdown), q) DESC, e.document_uid"
            " LIMIT %(limit)s",
            {"text": text, "readable": readable, "latest_only": latest_only, "limit": limit},
        )
        fields = list(Hit.model_fields)
        return [Hit(**dict(zip(fields, row, strict=True))) for row in await rows.fetchall()]


async def search_products(
    pool: AsyncConnectionPool[Any], text: str, readable: list[str], latest_only: bool, limit: int
) -> list[Product]:
    """The products of the serving Build, a composite one, in `readable` whose joined Markdown
    matches `text`."""
    # shortcut: joins and indexes each product's text per query, with no index; keep a product
    # row with its own index, written with its entries, if the pilot's products grow large.
    params = {"text": text, "readable": readable, "latest_only": latest_only, "limit": limit}
    async with pool.connection() as conn:
        rows = await conn.execute(
            "WITH product AS (SELECT e.build_id, e.resource_id,"
            " json_agg(json_build_object('document_uid', e.document_uid,"
            " 'source_revision_id', e.source_revision_id,"
            " 'source_revision_created_at', e.source_revision_created_at,"
            " 'canonical_revision_id', e.canonical_revision_id,"
            " 'tables', coalesce(e.tables, '[]'))"
            " ORDER BY e.document_uid) AS documents,"
            " string_agg(e.markdown, E'\\n\\n' ORDER BY e.document_uid) AS markdown,"
            " string_agg(CASE WHEN e.tables IS NULL THEN '' ELSE e.cited END, E'\\n\\n'"
            " ORDER BY e.document_uid) AS cited,"
            " bool_or(EXISTS (SELECT 1 FROM work w WHERE (w.build_id, w.document_uid)"
            " = (e.build_id, e.document_uid))) AS queued"
            " FROM entry e JOIN build b ON b.build_id = e.build_id AND b.state = 'serving'"
            " WHERE e.markdown IS NOT NULL AND e.resource_id = ANY(%(readable)s)"
            " GROUP BY e.build_id, e.resource_id)"
            " SELECT p.resource_id, p.documents, s.stale, ts_headline('simple', p.cited, q,"
            " 'StartSel=**, StopSel=**, MaxWords=30, MinWords=10, MaxFragments=2')"
            " FROM product p, websearch_to_tsquery('simple', %(text)s) q,"
            " LATERAL (SELECT p.queued OR EXISTS (SELECT 1 FROM waiting x"
            " WHERE (x.build_id, x.resource_id) = (p.build_id, p.resource_id))"
            " OR EXISTS (SELECT 1 FROM product_work r"
            " WHERE (r.build_id, r.resource_id) = (p.build_id, p.resource_id)) AS stale) s"
            " WHERE to_tsvector('simple', p.markdown) @@ q AND NOT (%(latest_only)s AND s.stale)"
            " ORDER BY ts_rank(to_tsvector('simple', p.markdown), q) DESC, p.resource_id"
            " LIMIT %(limit)s",
            params,
        )
        fields = list(Product.model_fields)
        return [Product(**dict(zip(fields, row, strict=True))) for row in await rows.fetchall()]


def _error(code: int, status: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "status": status, "message": message}}, code)
