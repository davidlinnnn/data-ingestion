"""kp-admission command line: the api, dispatcher and reconciler roles (#95, #113, admission
spec §13), Change Feed retention and the Knowledge Profile write point (#126), batch expiry and
the two adoption commands (#96, admission spec §3), the upload cleanup (#194), declarative
adoption (#261), the enforcement judgment and the scan (#98).

The database comes from KP_ADMISSION_DATABASE_URL; Temporal from TEMPORAL_ADDRESS (default
localhost:7233) and TEMPORAL_NAMESPACE (default "default"), as for kp-canonicalization.
"""

import argparse
import asyncio
import contextlib
import json
import logging
import os
import signal
import sys
import traceback
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import prometheus_client
import psycopg
import pydantic
import uvicorn
from psycopg_pool import AsyncConnectionPool
from temporalio.client import Client

from kp_admission import (
    adoption,
    batches,
    deletion,
    feed,
    gate,
    gauges,
    handoff_declare,
    reports,
    scan,
    serving,
    status,
    uploads,
)
from kp_admission.api import CREDENTIALS, Credential, RequestLog, SourceCredential, app
from kp_admission.authz import AllowAll
from kp_admission.dispatcher import dispatch_due, task_queue, temporal_start
from kp_admission.reconciler import reconcile
from kp_admission.storage import S3ObjectStore

POLL_S = 1.0
POOL_SIZE = 5  # per api pod; the connection budget (#78 C14) counts it
POOL_WAIT_S = 2.0  # a /v1/ call waits this long for a connection, then answers 503
OBSERVE_S = 15.0

log = logging.getLogger(__name__)
SOURCES = pydantic.TypeAdapter(dict[str, batches.SourceSettings])
PIPELINES = pydantic.TypeAdapter(dict[str, reports.Pipeline])


class JsonFormatter(logging.Formatter):
    """One JSON object per log line, with the fields of a record's `correlation` extra. An
    exception is logged as the types and stack frames of its chain, without the messages: their
    text can quote a request body or a credential."""

    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }  # fmt: skip
        line.update(getattr(record, "correlation", None) or {})
        error, chain = record.exc_info[1] if record.exc_info else None, []
        while error and error not in chain:
            chain.append(error)
            error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
        if chain:
            line["exception"] = "caused by ".join(
                f"{type(error).__qualname__}\n{''.join(traceback.format_tb(error.__traceback__))}"
                for error in chain
            )
        return json.dumps(line)


def log_json_lines(*filters: logging.Filter) -> None:
    """Make the root logger write JsonFormatter lines at INFO and above to stderr, each record
    passed through `filters` first."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    for each in filters:
        handler.addFilter(each)
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


async def connect(lazy: bool = False) -> Client:
    return await Client.connect(
        os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
        namespace=os.environ.get("TEMPORAL_NAMESPACE", "default"),
        lazy=lazy,
    )


def main(argv: list[str] | None = None) -> int:
    """`kp-admission api [--metrics-port P]`: serve the platform API on KP_ADMISSION_API_PORT
    (default 8080) until SIGTERM or SIGINT; it finishes open requests, then ends by that signal, as
    uvicorn does. With P it serves kp_admission.api's metrics at http://0.0.0.0:P/metrics, and
    the gauges of kp_admission.feed, kp_admission.serving, kp_admission.adoption and the CronJobs'
    (kp_admission.gauges), measured every OBSERVE_S seconds. It reads KP_HANDOFF_DECLARATIONS as
    `kp-admission declare` does.
    KP_AUTHZ_PROVIDER selects the authz provider: `allow-all`, the only one, which it refuses
    unless KP_DEPLOYMENT is `pilot` (#113; the marker is #78's). KP_AUTHZ_PEP_CREDENTIALS registers
    the PEPs that may call the authz API, as a JSON object from the SHA-256 hex digest of each
    credential to its service identity. KP_CREDENTIALS registers the Source and client
    credentials (§7), as a JSON object from the SHA-256 hex digest of each credential to
    `{"credential_id", "tenant_id", "source_id", "scopes": ["submit", "manage_relations"]}` or
    `{"credential_id", "client_id", "delegate"}`; a Source may hold several at once. Every
    credential_id is distinct and every Source credential names the deployment's one tenant (Q7).
    KP_SOURCES holds each Source's settings (admission spec §2), as a JSON object from source_id
    to `{"ordering": "source_version" | "arrival", "default_resource_id": <its own key>}`; a
    Source not in it orders by source_version and has no default. KP_PIPELINES registers the
    status reporters (#97, admission spec §7.3), as a JSON object from the SHA-256 hex digest of
    each reporter's credential to `{"pipeline_id", "track", "stages", "start_deadline_s",
    "update_interval_s"}`; the credentials of one pipeline_id, several while one is rotated, carry
    the same registration, and no two pipelines share a track: `canonical` is canonical
    processing's, any other a projection's (§7.4), whose registration also carries its handoff
    values `wait_s`, `removal_wait_s` and `write_window_s`, the last at most 300. Without it every
    status report is 401 and no attempt is progress_stalled. The custody bucket is
    KP_S3_ENDPOINT and KP_S3_BUCKET with the AWS_* credentials, as for the processing workers; the
    credentials need s3:ListBucket, without which S3 answers a missing object with 403.
    KP_MAX_FILE_SIZE is the maximum file size in bytes (default 50 MB); with KP_PAUSE_BACKLOG,
    declarations are refused while that many process requests that Sources made are queued.
    KP_ADMISSION_PUBLIC_URL is the https origin Sources call through the ingress, such as
    https://kp.example: every upload URL a declaration returns names it (§5.1), whatever headers
    the ingress forwards. The api also writes uploads (§5.2), so its storage credentials need
    s3:PutObject and s3:AbortMultipartUpload as well.
    It starts while the database or storage is down; decisions are then unavailable.

    `kp-admission dispatcher`: start the workflows of due outbox rows, looking every POLL_S
    seconds, until SIGTERM or SIGINT. It starts while Temporal is down; the rows wait.

    `kp-admission reconcile`: one reconciler run. It prints how many requests went each way, as
    JSON, and fails when Temporal is unreachable.

    `kp-admission feed-retention`: one Change Feed retention run (kp_admission.feed.retain), daily
    at least. It prints the partitions it created and dropped, as JSON.

    `kp-admission set-profile --tenant T SOURCE [PROJECTION ...]`: set the Source's Knowledge
    Profile, the Projection Types it requires, and print its profile_seq as JSON.

    `kp-admission expire`: one batch expiry and upload cleanup run, the hourly CronJob: every
    batch open 24 hours is expired (§11), then the uploads not admitted of every batch that ended
    an hour before are deleted and its incomplete uploads aborted (§6.2,
    kp_admission.uploads.clean). It prints how many batches it expired, cleaned and left to the
    next run because storage failed, as JSON, and fails (exit 1) when it left any. It takes the
    custody bucket's settings as the api does; its credentials need s3:DeleteObject,
    s3:AbortMultipartUpload and s3:ListBucketMultipartUploads.

    `kp-admission apply-adoption --tenant T`: one run of declarative adoption (#261, §3), the
    CronJob that applies the deployment values' `adoption` mapping, given as JSON in
    KP_ADOPTION. Each media type's declaration is applied after the gate
    (kp_admission.gate); one JSON log line per media type carries media_type, declaration,
    version, result (applied, skipped, waiting or refused) and reason. It fails (exit 1) when
    any is refused, the gate raised (reason gate_unavailable) or the run raises, and exits 2
    when KP_ADOPTION is not a JSON object. It needs Temporal, and the custody bucket's settings
    as the api does, with s3:PutObject: a test workflow reads its file from there.

    `kp-admission adopt --tenant T [--refresh SCOPE] MEDIA_TYPE VERSION` and `kp-admission
    cancel-adoption --tenant T MEDIA_TYPE VERSION`: adoption by hand, for local development and
    tests (§3); SCOPE is `none` (the default), `all` or a JSON object such as
    `{"made_by": ["paper-pdf@1"]}`. Adopting supersedes the version adopted before for that
    media type; cancelling the adopted version leaves none, and fails (exit 1) for a version
    that is not the adopted one. Each prints the result as JSON and opens no refresh request
    (#98 does).

    `kp-admission enforce`: one run of Source Deletion's enforcement judgment (#98, §8), the
    CronJob that marks each applied deletion enforced once no Build holds its Document
    (kp_admission.deletion.enforce). It needs KP_PIPELINES as the api does, for liveness, and
    exits 2 without it; the deployment repo stops it from a database restore until the
    writes-lost Job has run. It prints how many deletions went each way, as JSON.

    `kp-admission declare`: one run of the handoff's CronJob (#412, §7.4 Declarations), every
    minute with concurrencyPolicy Forbid: it applies KP_HANDOFF_DECLARATIONS, a JSON object
    `{"restore": N, "retire": {"<projection>": N}}` (`{}` when nothing is declared), walks the
    Knowledge Profile changes and declared Redos for up to 50 seconds (the next run resumes
    them), then writes the handoff gauges with its timestamp. It prints one JSON line per
    declaration it applies or refuses, `{"kind", "projection"?, "number", "applied", "records",
    "reason"?}`, and fails (exit 1) when it refuses one (`DECLARATION_STALE`: below the number
    applied; for a retirement, `PROFILE_NAMES_PROJECTION` or `PROJECTION_UNKNOWN`) or a Knowledge
    Profile names a retired projection; it still applies the rest. The `api` and `enforce` read
    KP_HANDOFF_DECLARATIONS too: while its restore is above the one applied, /handoff/v1/
    answers 503 and enforce judges nothing. All three exit 2 without it.

    `kp-admission scan`: one run of the scan (#98, §9), the CronJob, every 5 minutes, that reruns
    content without a result, refreshes and redoes Canonical Revisions under the adopted version
    (kp_admission.scan). It prints how many requests it opened of each kind, as JSON.

    `kp-admission writes-lost EVENT`: operations' declaration that the admission database lost
    committed writes (a restore, a point-in-time restore, a failover that lost commits; DR §5.6),
    run by a Job of the deployment repo with the event's number, which each such declaration
    raises (#78's runbook). Every Build not retired is asked for a repair view, and Source
    Deletion's judgment stays suspended until a view captured after the run repairs each one
    (kp_admission.serving.writes_unrepaired). EVENT is a number from 1, above every earlier
    declaration's, kept in the deployment repo. The event applied last, run again, changes
    nothing, so the Job can run again; an event below it fails (exit 1) and changes nothing. It
    prints whether it applied the event and how many Builds it asked, as JSON.

    All log JSON lines to stderr and exit 2 without KP_ADMISSION_DATABASE_URL or on another
    configuration error."""
    parser = argparse.ArgumentParser(prog="kp-admission")
    roles = parser.add_subparsers(dest="role", required=True)
    roles.add_parser("api").add_argument("--metrics-port", type=int)
    roles.add_parser("dispatcher")
    roles.add_parser("reconcile")
    roles.add_parser("feed-retention")
    profile = roles.add_parser("set-profile")
    profile.add_argument("--tenant", required=True)
    profile.add_argument("source")
    profile.add_argument("projections", nargs="*")
    roles.add_parser("expire")
    roles.add_parser("enforce")
    roles.add_parser("declare")
    roles.add_parser("scan")
    roles.add_parser("writes-lost").add_argument("event", type=_positive)
    for command in ("adopt", "cancel-adoption"):
        adopting = roles.add_parser(command)
        adopting.add_argument("--tenant", required=True)
        adopting.add_argument("media_type")
        adopting.add_argument("version")
        if command == "adopt":
            adopting.add_argument("--refresh", type=_refresh, default="none")
    roles.add_parser("apply-adoption").add_argument("--tenant", required=True)
    args = parser.parse_args(argv)
    dsn = os.environ.get("KP_ADMISSION_DATABASE_URL")
    if not dsn:
        print("KP_ADMISSION_DATABASE_URL is required", file=sys.stderr)
        return 2
    if args.role == "api":
        if os.environ.get("KP_AUTHZ_PROVIDER") != "allow-all":
            print("KP_AUTHZ_PROVIDER must be allow-all, the only provider", file=sys.stderr)
            return 2
        if os.environ.get("KP_DEPLOYMENT") != "pilot":
            print("the allow-all authz provider needs KP_DEPLOYMENT=pilot", file=sys.stderr)
            return 2
        try:
            peps = json.loads(os.environ.get("KP_AUTHZ_PEP_CREDENTIALS", "{}"))
        except json.JSONDecodeError:
            peps = None
        if not isinstance(peps, dict) or not all(isinstance(v, str) for v in peps.values()):
            print("KP_AUTHZ_PEP_CREDENTIALS must be a JSON object of strings", file=sys.stderr)
            return 2
        try:
            credentials = CREDENTIALS.validate_json(os.environ.get("KP_CREDENTIALS", "{}"))
        except pydantic.ValidationError as error:
            where = [".".join(map(str, e["loc"])) for e in error.errors(include_input=False)]
            print(f"KP_CREDENTIALS is not valid at {', '.join(where)}", file=sys.stderr)
            return 2
        ids = [c.credential_id for c in credentials.values()]
        tenants = {c.tenant_id for c in credentials.values() if isinstance(c, SourceCredential)}
        if len(set(ids)) < len(ids) or len(tenants) > 1:
            print("KP_CREDENTIALS needs distinct credential_ids and one tenant_id", file=sys.stderr)
            return 2
        if (pipelines := _pipelines()) is None:
            return 2
        port = os.environ.get("KP_ADMISSION_API_PORT", "8080")
        if not port.isdecimal():
            print("KP_ADMISSION_API_PORT must be a port number", file=sys.stderr)
            return 2
        try:
            sources = SOURCES.validate_json(os.environ.get("KP_SOURCES", "{}"))
        except pydantic.ValidationError:
            print("KP_SOURCES is not valid", file=sys.stderr)
            return 2
        limits = {k: os.environ.get(k, "") for k in ("KP_MAX_FILE_SIZE", "KP_PAUSE_BACKLOG")}
        if not all(v.isdecimal() for v in limits.values() if v):
            print("KP_MAX_FILE_SIZE and KP_PAUSE_BACKLOG must be numbers", file=sys.stderr)
            return 2
        if not _storage_set():
            return 2
        public = urlsplit(os.environ.get("KP_ADMISSION_PUBLIC_URL", ""))
        if (
            public.scheme != "https"
            or not public.hostname
            or "@" in public.netloc
            or public.path not in ("", "/")
            or public.query
            or public.fragment
        ):
            print("KP_ADMISSION_PUBLIC_URL must be an https origin", file=sys.stderr)
            return 2
        if (declarations := _declarations()) is None:
            return 2
        intake = batches.Intake(
            S3ObjectStore.from_env(),
            sources,
            int(limits["KP_MAX_FILE_SIZE"] or batches.MAX_FILE_SIZE),
            int(limits["KP_PAUSE_BACKLOG"]) if limits["KP_PAUSE_BACKLOG"] else None,
            f"{public.scheme}://{public.netloc}",
        )
        log_json_lines(RequestLog())
        if args.metrics_port is not None:
            prometheus_client.start_http_server(args.metrics_port)
        return asyncio.run(
            run_api(dsn, peps, credentials, intake, int(port), pipelines, declarations.restore)
        )
    log_json_lines()
    if args.role == "enforce":
        if (pipelines := _pipelines()) is None:
            return 2
        if not pipelines:  # with no projection, no silent Build would suspend the judgment
            print("enforce needs KP_PIPELINES", file=sys.stderr)
            return 2
        if (declarations := _declarations()) is None:
            return 2
        by_track = {p.track: p for p in pipelines.values()}
        return asyncio.run(run_enforce(dsn, by_track, declarations.restore))
    if args.role == "declare":
        if (declarations := _declarations()) is None:
            return 2
        return asyncio.run(run_declare(dsn, declarations))
    if args.role == "scan":
        return asyncio.run(run_scan(dsn))
    if args.role == "feed-retention":
        return asyncio.run(run_feed_retention(dsn))
    if args.role == "set-profile":
        return asyncio.run(run_set_profile(dsn, args.tenant, args.source, args.projections))
    if args.role in ("adopt", "cancel-adoption"):
        refresh = getattr(args, "refresh", "none")
        return asyncio.run(
            run_adoption(dsn, args.tenant, args.role, args.media_type, args.version, refresh)
        )
    if args.role == "apply-adoption":
        try:
            declared = json.loads(os.environ.get("KP_ADOPTION", ""))
        except json.JSONDecodeError:
            declared = None
        if not isinstance(declared, dict):
            print("KP_ADOPTION must be a JSON object of media types", file=sys.stderr)
            return 2
        return asyncio.run(run_apply_adoption(dsn, args.tenant, declared)) if _storage_set() else 2
    if args.role == "writes-lost":
        return asyncio.run(run_writes_lost(dsn, args.event))
    if args.role == "expire":
        return asyncio.run(run_expiry(dsn)) if _storage_set() else 2
    return asyncio.run(run_dispatcher(dsn) if args.role == "dispatcher" else run_reconciler(dsn))


def _positive(value: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise argparse.ArgumentTypeError("a number from 1")
    return int(value)


def _pipelines() -> dict[str, reports.Pipeline] | None:
    """KP_PIPELINES by credential digest, or None, said on stderr, when it is not valid."""
    try:
        pipelines = PIPELINES.validate_json(os.environ.get("KP_PIPELINES", "{}"))
    except pydantic.ValidationError:
        pipelines = None
    # Several credentials may name one pipeline, to rotate them, with one registration.
    by_id = {p.pipeline_id: p for p in (pipelines or {}).values()}
    tracks = [p.track for p in by_id.values()]
    if (
        pipelines is None
        or any(by_id[p.pipeline_id] != p for p in pipelines.values())
        or len(set(tracks)) < len(tracks)
        or any(_lacks_handoff(p) for p in by_id.values())
    ):
        print("KP_PIPELINES is not valid", file=sys.stderr)
        return None
    return pipelines


def _declarations() -> handoff_declare.Declarations | None:
    """KP_HANDOFF_DECLARATIONS, or None, said on stderr, when it is absent or not valid: `{}`
    must be stated, so a role never misses a declared restore."""
    if (value := os.environ.get("KP_HANDOFF_DECLARATIONS")) is None:
        print("KP_HANDOFF_DECLARATIONS is required: `{}` when nothing is declared", file=sys.stderr)
        return None
    try:
        return handoff_declare.Declarations.model_validate_json(value)
    except pydantic.ValidationError as error:
        where = [
            ".".join(map(str, e["loc"])) or "(root)" for e in error.errors(include_input=False)
        ]
        print(f"KP_HANDOFF_DECLARATIONS is not valid at {', '.join(where)}", file=sys.stderr)
        return None


def _lacks_handoff(pipeline: reports.Pipeline) -> bool:
    """A projection's registration without its three handoff values (§7.4); the roles that
    serve or judge the handoff refuse it, the others never read KP_PIPELINES."""
    values = (pipeline.wait_s, pipeline.removal_wait_s, pipeline.write_window_s)
    return pipeline.track != "canonical" and None in values


def _storage_set() -> bool:
    storage = ("KP_S3_ENDPOINT", "KP_S3_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
    if all(os.environ.get(k) for k in storage):
        return True
    print(f"{', '.join(storage)} are required", file=sys.stderr)
    return False


async def run_api(
    dsn: str,
    peps: dict[str, str],
    credentials: dict[str, Credential],
    intake: batches.Intake,
    port: int,
    pipelines: dict[str, reports.Pipeline],
    restore: int,
) -> int:
    pool = AsyncConnectionPool(
        dsn, max_size=POOL_SIZE, kwargs={"autocommit": True}, timeout=POOL_WAIT_S, open=False
    )
    async with pool:
        config = uvicorn.Config(
            app(AllowAll(pool), peps, credentials, pool, intake, pipelines, restore),
            host="0.0.0.0",
            port=port,
            log_config=None,
        )
        by_track = {p.track: p for p in pipelines.values()}
        observing = asyncio.create_task(observe(pool, by_track))
        await uvicorn.Server(config).serve()
        observing.cancel()
    return 0


async def observe(pool: AsyncConnectionPool[Any], pipelines: dict[str, reports.Pipeline]) -> None:
    while True:
        try:
            async with pool.connection() as conn:
                await feed.observe(conn)
                await serving.silent(conn, pipelines, datetime.now(UTC))
                await adoption.observe(conn)
                await gauges.observe(conn)
        except Exception as error:  # the gauges keep their last values; the api keeps serving
            log.warning("feed and liveness metrics not measured: %s", type(error).__name__)
        await asyncio.sleep(OBSERVE_S)


async def run_enforce(dsn: str, pipelines: dict[str, reports.Pipeline], restore: int) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        print(json.dumps(await deletion.enforce(conn, pipelines, datetime.now(UTC), restore)))
    return 0


async def run_declare(dsn: str, declarations: handoff_declare.Declarations) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        ran = await handoff_declare.run(conn, declarations, datetime.now(UTC))
    for declared in ran.declared:
        print(json.dumps(declared.fields()))
    return 0 if ran.ok else 1


async def run_scan(dsn: str) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        print(json.dumps(await scan.run(conn, datetime.now(UTC))))
    return 0


async def run_feed_retention(dsn: str) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        print(json.dumps(await feed.retain(conn, datetime.now(UTC))))
    return 0


async def run_writes_lost(dsn: str, event: int) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        try:
            builds = await serving.lose_writes(conn, event)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
    print(json.dumps({"applied": builds is not None, "builds": builds or 0}))
    return 0


async def run_set_profile(dsn: str, tenant: str, source: str, projections: list[str]) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        seq = await feed.set_profile(
            conn, tenant_id=tenant, source_id=source, projections=projections
        )
        await status.refresh_source(conn, source)  # a dropped projection stops counting
    print(json.dumps({"profile_seq": seq}))
    return 0


async def run_dispatcher(dsn: str) -> int:
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    start = temporal_start(await connect(lazy=True), task_queue)
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        while not stop.is_set():
            await dispatch_due(conn, start)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), POLL_S)
    return 0


async def run_reconciler(dsn: str) -> int:
    client = await connect()
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        print(json.dumps(await reconcile(conn, client)))
    return 0


async def run_expiry(dsn: str) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        expired = await batches.expire(conn)
        cleaned, left = await uploads.clean(conn, S3ObjectStore.from_env())
    print(json.dumps({"expired": expired, "cleaned": cleaned, "left": left}))
    return 1 if left else 0


def _refresh(text: str) -> Any:
    scope = text if text in ("none", "all") else json.loads(text)
    pydantic.TypeAdapter(adoption.Refresh).validate_python(scope)
    return scope


async def run_apply_adoption(dsn: str, tenant_id: str, declared: dict[str, Any]) -> int:
    client = await connect(lazy=True)  # Temporal down: each media type is gate_unavailable
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        adoption_gate = gate.TemporalGate(conn, client, S3ObjectStore.from_env(), tenant_id)
        results = await adoption.apply(conn, tenant_id, declared, adoption_gate)
    failed = any(r.result == "refused" or r.reason == "gate_unavailable" for r in results)
    return 1 if failed else 0


async def run_adoption(
    dsn: str, tenant_id: str, command: str, media_type: str, version: str, refresh: Any = "none"
) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        if command == "adopt":
            sequence = await adoption.adopt(
                conn, tenant_id=tenant_id, media_type=media_type, version=version, refresh=refresh
            )
            print(json.dumps({"adopted_version": version, "adoption_sequence": sequence}))
            return 0
        cancelled = await adoption.cancel(conn, media_type=media_type, version=version)
        print(json.dumps({"cancelled": cancelled}))
        return 0 if cancelled else 1


if __name__ == "__main__":
    sys.exit(main())
