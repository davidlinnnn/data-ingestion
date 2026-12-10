"""The reference projection's query side (#279, #414): keyword search over its store, limited
to the Resources the user may read (#87 C2). A second role, in a process of its own, so that
queries scale apart from the puller and never wait on its writes; it only reads the store.

- **The user** comes from the bearer token, by its SHA-256 in `users`; a user id the caller
  names is never taken (authorization guide §5.1). An agent application that asks for the user
  names itself in `X-Actor-Id`, sent on as `actor` (§5.9).
- **The pre-filter** is every page of `list_resources`, read for each query and never cached
  (§5.4, §5.8). Without a decision (§5.6) the answer is `503` with no content. The stored
  `resource_id` is compared as an opaque string; nothing asks the platform about a Document at
  query time: removal is the puller's cleanup (ADR-0014), so a Document being removed is served,
  `stale` false, until its removal is written: nothing is blocked at serving time.
- **The search** is PostgreSQL full-text search of each entry's whole Markdown; ranking is not a
  goal (`search` is the one place to change it).
- **A result** carries `document_uid`, `resource_id`, the served Source and Canonical Revisions,
  the Source Revision's time, `stale` and a snippet. `stale` is what this projection knows at
  query time: the puller took an offer of another revision for the entry and has not written it
  (`offered`, kp_reference_projection.projection). An offer not taken yet does not show.
  `latest_only` leaves stale results out.
- **The snippet** quotes the entry's `cited` text, which withholds every block a `disputed`
  enrichment targets (LaTeX of a formula, a table's values); the search still matches them.
- **`tables`** gives the status of each PDF table of the Document (#295), so whatever table
  the snippet quotes, the result carries its status: an `unverified` value is never quoted
  without it (content spec §3.3). A Markdown source's own table has none and is not listed.
  shortcut: the snippet does not say which listed table it quotes; tie each fragment to its
  table's `ref` if a reader needs the binding the spec asks for.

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
    source_revision_created_at: datetime | None  # the content read's header (spec §5.9)
    canonical_revision_id: str
    # The name is #76's to settle; this projection's meaning is in the module docstring.
    stale: bool
    snippet: str
    tables: list[TableStatus]
    # As the entry's last write read them (#443); `readable` already limits every hit to a
    # Resource the user may read.
    title: str | None
    source_url: str | None
    metadata: dict[str, Any] | None


class Results(BaseModel):
    results: list[Hit]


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
            hits = await search(pool, body.query, readable, body.latest_only, body.limit)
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


async def search(
    pool: AsyncConnectionPool[Any], text: str, readable: list[str], latest_only: bool, limit: int
) -> list[Hit]:
    """The entries in `readable` whose Markdown matches `text`."""
    # shortcut: the 'simple' configuration does not segment Chinese or Japanese text; add a
    # segmenting configuration if the pilot corpus has CJK documents.
    async with pool.connection() as conn:
        rows = await conn.execute(
            "SELECT e.document_uid, e.resource_id, e.source_revision_id,"
            " e.source_revision_created_at, e.canonical_revision_id, s.stale,"
            " ts_headline('simple', e.cited, q,"
            " 'StartSel=**, StopSel=**, MaxWords=30, MinWords=10, MaxFragments=2'), e.tables,"
            " e.title, e.source_url, e.metadata"
            " FROM entry e, websearch_to_tsquery('simple', %(text)s) q,"
            " LATERAL (SELECT e.offered IS DISTINCT FROM e.canonical_revision_id AS stale) s"
            " WHERE e.resource_id = ANY(%(readable)s)"
            " AND to_tsvector('simple', e.markdown) @@ q AND NOT (%(latest_only)s AND s.stale)"
            " ORDER BY ts_rank(to_tsvector('simple', e.markdown), q) DESC, e.document_uid"
            " LIMIT %(limit)s",
            {"text": text, "readable": readable, "latest_only": latest_only, "limit": limit},
        )
        fields = list(Hit.model_fields)
        return [Hit(**dict(zip(fields, row, strict=True))) for row in await rows.fetchall()]


def _error(code: int, status: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "status": status, "message": message}}, code)
