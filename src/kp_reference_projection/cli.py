"""`kp-reference-projection`: the reference projection's puller process (#127, #414): workers
that take the Documents the platform offers the projection, write or remove them in its store and
report each (admission spec §7.4), until SIGTERM or SIGINT.

Environment:

- KP_PLATFORM_URL: the platform API's origin.
- KP_PROJECTION_CREDENTIAL: the service credential, registered under KP_PROJECTION_NAME both in
  KP_AUTHZ_PEP_CREDENTIALS, for the /read/v1/ reads, and in KP_PIPELINES, with the projection's
  `wait_s`, `removal_wait_s` and `write_window_s` (spec §7.4 Identity and registration).
- KP_PROJECTION_NAME: the projection, as the Knowledge Profiles name it (default `retrieval`).
- KP_PROJECTION_DATABASE_URL: its own PostgreSQL database; the schema is applied at start.
- KP_PROJECTION_WORKERS (default 4): the pulling loops. Several processes may pull at once (E3).
- KP_PROJECTION_METRICS_PORT (default 9100): Prometheus metrics at /metrics.
- KP_PROJECTION_RESET (optional, a number from 1): a Reset declared at start, before the first
  pull. A one-time step: at the switch to this protocol when `retrieval` already has records
  acknowledged or possibly held (spec §13), and after the store is restored from a backup (§7.4
  obligations), raised each time. The same number again is not applied, so the setting may stay;
  a lower one is refused and the process exits 1. Left in place, it is applied again after the
  platform's database is rewound to before it was applied, which voids acknowledgements again.

Exit codes: 0 after SIGTERM or SIGINT (the pull in progress finishes first, and may outlast the
pod's termination grace period); 1 when the Reset is refused or the platform is unreachable; 2 for a
missing or malformed setting, or a store that still holds the old protocol's tables (`build`,
`reader`): drop that database and start on an empty one. Its Deployment may use `RollingUpdate`.

Rolling out #443 (the entry's `title`, `source_url` and `metadata`): this process adds the columns
at its start. Entries written before keep the three NULL until that Document's next write or a
Reset; a puller of the earlier build still running writes rows without them; a query pod that
starts before its puller on a store without the columns answers `503` until the puller has run.

Metrics, for alerts (CODING_STANDARDS § Logs and metrics): `kp_projection_failures_total{step,
reason}`, steps `take`, `mark`, `store`, `content`, `fields` (the title, source_url and metadata
read), `confirm`, `write` (`WRITE_WINDOW_PASSED` when the store write could not land in time)
and `report` (a refused report under its reason); and the query's
`kp_projection_queries_total{outcome}`. What is owed and how late is the platform's `kp_handoff_*`
gauges. Log lines carry `document_uid`, `resource_id`, `kind`, `answer`, `step`,
`reason`, `reset`, `applied`, `count` and the old tables as they apply, never content, a token or an
error's message.
"""

import asyncio
import json
import logging
import os
import signal

import prometheus_client
import psycopg
import uvicorn
from psycopg_pool import AsyncConnectionPool

from kp_reference_projection import SCHEMA, query
from kp_reference_projection.projection import OLD_TABLES, Projection
from kp_sdk import PlatformError
from kp_sdk.handoff_client import HandoffClient
from kp_sdk.projection import ProjectionClient

log = logging.getLogger(__name__)
LOCK = 127_127  # the advisory lock that applies the schema one process at a time


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # a line per poll otherwise
    try:
        reset = os.environ.get("KP_PROJECTION_RESET") or None
        settings = {
            "url": os.environ["KP_PLATFORM_URL"],
            "credential": os.environ["KP_PROJECTION_CREDENTIAL"],
            "dsn": os.environ["KP_PROJECTION_DATABASE_URL"],
            "projection": os.environ.get("KP_PROJECTION_NAME", "retrieval"),
            "workers": _least(1, int(os.environ.get("KP_PROJECTION_WORKERS", "4"))),
            "metrics_port": int(os.environ.get("KP_PROJECTION_METRICS_PORT", "9100")),
            "reset": None if reset is None else _least(1, int(reset)),
        }
    except KeyError as missing:
        log.error("setting missing: %s", missing.args[0])
        return 2
    except ValueError:
        log.error("a numeric KP_PROJECTION_ setting is not a number or below its least value")
        return 2
    return asyncio.run(run(**settings))


def _least(low: int, value: int) -> int:
    if value < low:
        raise ValueError(value)
    return value


async def run(
    url: str,
    credential: str,
    dsn: str,
    projection: str,
    workers: int,
    metrics_port: int,
    reset: int | None = None,
) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        old = await (
            await conn.execute(
                "SELECT array_agg(relname ORDER BY relname) FROM pg_class WHERE relkind = 'r'"
                " AND relnamespace = 'public'::regnamespace AND relname = ANY(%s)",
                (list(OLD_TABLES),),
            )
        ).fetchone()
        if old and old[0]:
            log.error(
                "the store holds the old protocol's tables %s: drop the database and start on"
                " an empty one",
                ",".join(old[0]),
            )
            return 2
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
            await conn.execute(SCHEMA)
    prometheus_client.start_http_server(metrics_port)
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    async with (
        HandoffClient(url, credential, projection) as handoff,
        AsyncConnectionPool(dsn, kwargs={"autocommit": True}, min_size=1, max_size=workers) as pool,
    ):
        puller = Projection(handoff, pool)
        try:
            await puller.start(reset)
        except PlatformError as refused:
            log.error("reset not declared: reset=%s reason=%s", reset, refused.reason)
            return 1
        await puller.run(stop, workers)
    return 0


def query_main() -> int:
    """`kp-reference-projection-query`: the query API (#279), the second role, in its own
    process, so that queries scale apart from the puller; any number of replicas. It reads the
    store the puller's process writes and never applies the schema, so it starts after the
    puller of its build has (#443 added columns it reads).

    Environment: KP_PLATFORM_URL; KP_PROJECTION_CREDENTIAL, registered in
    KP_AUTHZ_PEP_CREDENTIALS for the authz API;
    KP_PROJECTION_DATABASE_URL, the puller's database; KP_QUERY_USERS, a JSON object from the
    SHA-256 hex of each user's bearer token to the user id (shortcut: a fixed list instead of the
    identity component of guide §5.1; the real query entry is #76's and #125's); KP_QUERY_PORT
    (default 8080) and KP_QUERY_METRICS_PORT (default 9101). Exit 2 for a missing or malformed
    setting."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        url, credential = os.environ["KP_PLATFORM_URL"], os.environ["KP_PROJECTION_CREDENTIAL"]
        dsn = os.environ["KP_PROJECTION_DATABASE_URL"]
        users = json.loads(os.environ["KP_QUERY_USERS"])
        port = int(os.environ.get("KP_QUERY_PORT", "8080"))
        metrics_port = int(os.environ.get("KP_QUERY_METRICS_PORT", "9101"))
    except KeyError as missing:
        log.error("setting missing: %s", missing.args[0])
        return 2
    except ValueError:
        log.error("KP_QUERY_USERS is not JSON, or a port is not a number")
        return 2
    if not isinstance(users, dict) or not all(isinstance(v, str) for v in users.values()):
        log.error("KP_QUERY_USERS is not an object of user ids")
        return 2
    prometheus_client.start_http_server(metrics_port)

    async def serve() -> None:
        sdk = ProjectionClient(url, credential)
        try:
            async with AsyncConnectionPool(
                dsn, kwargs={"autocommit": True}, min_size=1, max_size=4, timeout=2
            ) as pool:
                config = uvicorn.Config(query.app(sdk, pool, users), host="0.0.0.0", port=port)
                await uvicorn.Server(config).serve()
        finally:
            await sdk.aclose()

    asyncio.run(serve())
    return 0
