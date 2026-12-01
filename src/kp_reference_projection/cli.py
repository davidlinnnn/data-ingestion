"""`kp-reference-projection`: the reference projection's reader process (#127, #280, #281): the
Change Feed reader, its workers, the heartbeat of every Build not retired with the repair views
it asks for and the recovery after the platform lost writes, and the retirement of expired
Builds, until SIGTERM or SIGINT. An expired cursor bootstraps again.

Environment:

- KP_PLATFORM_URL: the platform API's origin.
- KP_PROJECTION_CREDENTIAL: the service credential, registered under KP_PROJECTION_NAME both in
  KP_AUTHZ_PEP_CREDENTIALS and in KP_PIPELINES, with `stages` ["write"] (spec §7.4).
- KP_PROJECTION_NAME: the projection, as the Knowledge Profiles name it (default `retrieval`).
- KP_PROJECTION_BUILD_ID: the Build that should serve (default `b1`; ruling A2 on #280). An id
  not seen before starts a new Build, which reads every Source and switches once it passes the
  gates; the one it replaces is retained. The id of a retained Build switches back to it, a
  rollback. A candidate no longer named is given up: its data cleared, it is reported retired.
- KP_PROJECTION_RETENTION_S (default 604800, 7 days, DR D2): how long a replaced Build is kept.
- KP_PROJECTION_APPROVAL_REF, KP_PROJECTION_EVIDENCE_REF (optional): recorded with the switch and
  sent with it; not in production, so no approval is waited for (ruling A3).
- KP_PROJECTION_DATABASE_URL: its own PostgreSQL database; the schema is applied at start.
- KP_PROJECTION_WORKERS (default 4) and KP_PROJECTION_NARROWING_WORKERS (default 1): the fixed
  worker counts; narrowing workers take deletions and rebinds only.
- KP_PROJECTION_HEARTBEAT_S (default 60): below the pipeline's update_interval_s.
- KP_PROJECTION_METRICS_PORT (default 9100): Prometheus metrics at /metrics.
- KP_PROJECTION_CURSOR_RESET (optional) and KP_PROJECTION_CURSOR_RESET_TO: after the platform's
  database is restored to an earlier time (#57 design §7.2, #78's runbook), the deployment sets
  a number from 1, above every earlier one, and the feed position to rewind to, or no position
  to bootstrap again. The start applies it once and records the number, so the setting may
  stay; a lower or equal number changes nothing. A reader stopped on a cursor report refused as
  ahead of the feed (`kp_projection_reader_halted` 1) reads again only after a reset.
- KP_PROJECTION_COMPOSITE (`true` or `false`, default `false`; #282): whether a Build created
  from then on keeps composite products, one per Resource, made of its Documents. A Build keeps
  the layout it was created with (DR B4): name a new KP_PROJECTION_BUILD_ID to change it.
- KP_PROJECTION_MINI_BATCH_SIZE (N, default 10, from 1) and KP_PROJECTION_MINI_BATCH_WAIT_S (T,
  default 300, from 0): a composite product's mini-batch starts once N of its Documents wait,
  or once the oldest waited T. A waiting Document's attempt is `pending`, so T must stay below
  the pipeline's `start_deadline_s`, or the platform shows it `progress_stalled` (spec §7.2). A
  deletion or a rebind out of a product rewrites it at once.

Exit codes: 0 after SIGTERM or SIGINT (the run in progress finishes first; a run cut short is
taken again at the next start); 1 on a failure, such as a retired KP_PROJECTION_BUILD_ID, which
needs a new one, retired here or on the platform; 2 for a missing or malformed setting; 3 when
another process already runs against the same database; 4 when the database lost writes the
platform took of KP_PROJECTION_BUILD_ID, before anything is written or reported:
`BUILD_NOT_HELD`, the platform holds the Build and the database does not (recreated), or
`DATABASE_BEHIND`, the platform holds a switch or a fact of it the database lost, or a switch
above every one the database recorded (restored from a backup). Its facts would be taken as
older and change nothing (spec §7.4), so a new KP_PROJECTION_BUILD_ID rebuilds: its start
reports retired each Build the database does not hold, the serving one too, and it reads every
Source and switches. Stop the process and the query before the database is restored or
recreated: a database restored under a running process is not compared. One process
per database, so its Deployment uses the `Recreate` strategy; a run in progress may take up to
600 s, so a shorter termination grace period only means that run is taken again at the next
start.

Metrics, for alerts (CODING_STANDARDS § Logs and metrics): `kp_projection_write_seconds` (a
registration to its confirmation), `kp_projection_removal_seconds` (a narrowing event to its removal
taken), `kp_projection_failures_total{step, reason}` (feed reads, cursor reports, runs, source
passes, switches, backfill reports, retirements, heartbeats, repair views and switches resent in a
recovery that failed: `read_feed` (`CURSOR_EXPIRED` counts each bootstrap), `report_cursor`,
`reconcile`, `reconcile_source`, `switch`, `backfill`, `retire`, `heartbeat`, `repair`, `recover`;
in a composite Build `route`, `product` (`TooManyDocuments`: a product above the 1000 facts one
registration takes, which fails every run until Documents leave it: alert on it) and `content`, a
Document whose content was refused with `404` or `410`), `kp_projection_given_up_total{reason}` (a
composite product's Document refused 5 times, not tried again before its next event),
`kp_projection_backlog{priority}` (a new Build's first reads are `background`),
`kp_projection_source_passes`, `kp_projection_repair_view_seconds` (a view's capture to its
install), `kp_projection_repair_request_age_seconds` (the oldest repair request standing at the last
heartbeat: alert when it stays above a few heartbeats) and `kp_projection_reader_halted` (1 while
the reader stopped on a cursor refused as ahead of the feed: alert on 1),
`kp_projection_mini_batch_waiting` and `kp_projection_mini_batch_wait_seconds` (the Documents of
composite Builds waiting for their mini-batch, and the longest wait: the platform's lag cannot see
it) and `kp_projection_reader_caught_up` (1 once the reader, since the process started, read the
feed to its head with no work waiting but a candidate's: after a restore, the query and Source
Deletion's judgment wait for it); the reader's lag is the platform's
`kp_feed_consumer_lag_seconds{projection}`, and the views it took are
`kp_serving_repair_views_total`. Log lines carry `projection`, `build_id`, `switch_seq`,
`source_id`, `profile_seq`, `document_uid`, `resource_id`, `fact_version`, `state`, `attempt_no`,
`kind`, `position`, `reason`, `gate`, `view_id`, `page`, `pages`, `watermark`, `count`, `reset` and
`composite` as they apply, never content or an error's message.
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
from kp_reference_projection.projection import (
    MINI_BATCH_SIZE,
    MINI_BATCH_WAIT_S,
    RETENTION_S,
    Behind,
    Projection,
    Retired,
)
from kp_sdk.projection import ProjectionClient

log = logging.getLogger(__name__)
LOCK = 127_127  # the advisory lock that keeps one process per database


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # a line per poll otherwise
    try:
        settings = {
            "url": os.environ["KP_PLATFORM_URL"],
            "credential": os.environ["KP_PROJECTION_CREDENTIAL"],
            "dsn": os.environ["KP_PROJECTION_DATABASE_URL"],
            "projection": os.environ.get("KP_PROJECTION_NAME", "retrieval"),
            "build_id": os.environ.get("KP_PROJECTION_BUILD_ID", "b1"),
            "workers": int(os.environ.get("KP_PROJECTION_WORKERS", "4")),
            "narrowing_workers": int(os.environ.get("KP_PROJECTION_NARROWING_WORKERS", "1")),
            "heartbeat_s": float(os.environ.get("KP_PROJECTION_HEARTBEAT_S", "60")),
            "metrics_port": int(os.environ.get("KP_PROJECTION_METRICS_PORT", "9100")),
            "retention_s": float(os.environ.get("KP_PROJECTION_RETENTION_S", RETENTION_S)),
            "approval_ref": os.environ.get("KP_PROJECTION_APPROVAL_REF") or None,
            "evidence_ref": os.environ.get("KP_PROJECTION_EVIDENCE_REF") or None,
            "cursor_reset": _cursor_reset(),
            "composite": _flag(os.environ.get("KP_PROJECTION_COMPOSITE", "false")),
            "mini_batch_size": _least(
                1, int(os.environ.get("KP_PROJECTION_MINI_BATCH_SIZE", MINI_BATCH_SIZE))
            ),
            "mini_batch_wait_s": _least(
                0, float(os.environ.get("KP_PROJECTION_MINI_BATCH_WAIT_S", MINI_BATCH_WAIT_S))
            ),
        }
    except KeyError as missing:
        log.error("setting missing: %s", missing.args[0])
        return 2
    except ValueError:
        log.error(
            "a numeric KP_PROJECTION_ setting is not a number or below its least value,"
            " or KP_PROJECTION_COMPOSITE is neither true nor false"
        )
        return 2
    return asyncio.run(run(**settings))


def _flag(value: str) -> bool:
    if value not in ("true", "false"):
        raise ValueError(value)
    return value == "true"


def _least[N: (int, float)](low: N, value: N) -> N:
    if value < low:
        raise ValueError(value)
    return value


def _cursor_reset() -> tuple[int, str | None] | None:
    if not (number := os.environ.get("KP_PROJECTION_CURSOR_RESET")):
        return None
    if int(number) < 1:
        raise ValueError(number)
    return int(number), os.environ.get("KP_PROJECTION_CURSOR_RESET_TO") or None


async def run(
    url: str,
    credential: str,
    dsn: str,
    projection: str,
    build_id: str,
    workers: int,
    narrowing_workers: int,
    heartbeat_s: float,
    metrics_port: int,
    retention_s: float = RETENTION_S,
    approval_ref: str | None = None,
    evidence_ref: str | None = None,
    cursor_reset: tuple[int, str | None] | None = None,
    composite: bool = False,
    mini_batch_size: int = MINI_BATCH_SIZE,
    mini_batch_wait_s: float = MINI_BATCH_WAIT_S,
) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as lock:
        [(held,)] = await (
            await lock.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,))
        ).fetchall()
        if not held:
            log.error("another process holds the projection's database")
            return 3
        await lock.execute(SCHEMA)
        prometheus_client.start_http_server(metrics_port)
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        size = workers + narrowing_workers + 2
        sdk = ProjectionClient(url, credential, projection)
        code = 0
        try:
            async with AsyncConnectionPool(
                dsn, kwargs={"autocommit": True}, min_size=1, max_size=size
            ) as pool:
                await Projection(
                    sdk,
                    pool,
                    build_id,
                    retention_s=retention_s,
                    approval_ref=approval_ref,
                    evidence_ref=evidence_ref,
                    cursor_reset=cursor_reset,
                    composite=composite,
                    mini_batch_size=mini_batch_size,
                    mini_batch_wait_s=mini_batch_wait_s,
                ).run(stop, workers, narrowing_workers, heartbeat_s)
        except* Retired:
            log.error("build retired: build_id=%s; name a new KP_PROJECTION_BUILD_ID", build_id)
            code = 1
        except* Behind as group:
            [behind] = group.exceptions
            assert isinstance(behind, Behind)
            log.error(
                "database behind the platform: build_id=%s reason=%s;"
                " name a new KP_PROJECTION_BUILD_ID",
                build_id,
                behind.reason,
            )
            code = 4
        finally:
            await sdk.aclose()
    return code


def query_main() -> int:
    """`kp-reference-projection-query`: the query API (#279), the second role, in its own
    process (DR A7); any number of replicas. It reads the store the reader's process writes and
    never applies the schema.

    Environment: KP_PLATFORM_URL; KP_PROJECTION_CREDENTIAL, registered in
    KP_AUTHZ_PEP_CREDENTIALS for the authz API; KP_PROJECTION_DATABASE_URL, the reader's
    database; KP_QUERY_USERS, a JSON object from the SHA-256 hex of each user's bearer token to
    the user id (shortcut: a fixed list instead of the identity component of guide §5.1; the
    real query entry is #76's and #125's); KP_QUERY_PORT (default 8080) and
    KP_QUERY_METRICS_PORT (default 9101). Exit 2 for a missing or malformed setting."""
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
        sdk = ProjectionClient(url, credential, os.environ.get("KP_PROJECTION_NAME", "retrieval"))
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
