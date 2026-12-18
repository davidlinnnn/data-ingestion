"""kp-admission command line: the api, dispatcher and reconciler roles (#95, #113, admission
spec §13), the Knowledge Profile write point (admission spec §2), batch expiry and
the two adoption commands (#96, admission spec §3), the upload cleanup (#194), declarative
adoption (#261), the enforcement judgment and the scan (#98).

The database comes from KP_ADMISSION_DATABASE_URL; Temporal from TEMPORAL_ADDRESS (default
localhost:7233) and TEMPORAL_NAMESPACE (default "default"), as for kp-canonicalization.
"""

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import signal
import sys
import traceback
from collections.abc import Callable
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
    dispatcher,
    gate,
    gauges,
    handoff_declare,
    knowledge_profile,
    reports,
    resources,
    scan,
    setup,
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
KEEP_ALIVE_S = 75  # above ingress-nginx's 60 s: the proxy in front closes idle ones first (#579)

log = logging.getLogger(__name__)
PEPS = pydantic.TypeAdapter(dict[str, pydantic.StrictStr])  # digest -> service identity
SOURCES = pydantic.TypeAdapter(dict[str, batches.SourceSettings])
PIPELINES = pydantic.TypeAdapter(dict[str, reports.Pipeline])
NOT_A_SOURCE_ID = "not a Source id: ASCII letters, digits, - and _"
NOT_A_RESOURCE_KEY = f"not a Resource key: 1 to {resources.MAX_KEY} ASCII letters, digits, - and _"
DIGEST = re.compile(r"[0-9a-f]{64}")  # a credential's SHA-256 as hexdigest and sha256sum print it
NOT_A_DIGEST = "not a SHA-256 hex digest: 64 lowercase hexadecimal characters; the key is not shown"
EMPTY_DIGEST = hashlib.sha256(b"").hexdigest()  # what an empty TOKEN gives: a credential never made
EMPTY_CREDENTIAL = "the SHA-256 of an empty credential: make the credential, then its digest"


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
    the gauges of kp_admission.adoption, the CronJobs' and the dispatch gauges
    (kp_admission.gauges), measured every OBSERVE_S seconds. It reads KP_HANDOFF_DECLARATIONS as
    `kp-admission declare` does.
    KP_AUTHZ_PROVIDER selects the authz provider: `allow-all`, the only one, which it refuses
    unless KP_DEPLOYMENT is `pilot` (#113; the marker is #78's). KP_AUTHZ_PEP_CREDENTIALS registers
    the PEPs that may call the authz API, as a JSON object from the SHA-256 hex digest of each
    credential to its service identity. KP_CREDENTIALS registers the Source and client
    credentials (§7), as a JSON object from the SHA-256 hex digest of each credential to
    `{"credential_id", "tenant_id", "source_id", "scopes": [...]}`, one or more of `submit`,
    `manage_relations` and `read` (#472), or `{"credential_id", "client_id", "delegate"}`; a
    Source may hold several at once. Every
    credential_id is distinct and every Source credential names the deployment's one tenant (Q7).
    KP_SOURCES holds each Source's settings (admission spec §2), as a JSON object from source_id
    to `{"ordering": "source_version" | "arrival", "default_resource_id": <its own key>}`; a
    Source not in it orders by source_version and has no default. Every source_id, in either
    setting, is ASCII letters, digits, `-` and `_`, and a default_resource_id 1 to 200 of them
    (#635, provisional until #86). KP_PIPELINES registers the
    status reporters (#97, admission spec §7.3), as a JSON object from the SHA-256 hex digest of
    each reporter's credential to `{"pipeline_id", "track", ...}`; the credentials of one
    pipeline_id, several while one is rotated, carry the same registration, and no two pipelines
    share a track: `canonical` is canonical processing's, which also carries `stages`,
    `start_deadline_s` and `update_interval_s`, any other a projection's (§7.4), which also carries
    its handoff values `wait_s`, `removal_wait_s` and `write_window_s`, the last at most 300, and
    may carry `max_failed_reports`, an integer from 1 to 50 (8 when left out, #479).
    Without it every status report is 401 and no attempt is progress_stalled. Each of
    KP_AUTHZ_PEP_CREDENTIALS, KP_CREDENTIALS, KP_PIPELINES, KP_SOURCES and KP_HANDOFF_DECLARATIONS
    that is not valid is named on stderr as `<SETTING> is not valid at <location> (<reason>)`, for
    every error, its checks across entries included; a location starts with the entry's key, such
    as a credential digest, or is `(root)`. A key of the three credential settings must be a
    SHA-256 hex digest, checked before the rest of its setting and never shown (#587); every
    projection's credential in KP_PIPELINES must also be in KP_AUTHZ_PEP_CREDENTIALS.
    The custody bucket is KP_S3_ENDPOINT and KP_S3_BUCKET with the AWS_* credentials, as for the
    processing workers; the credentials need s3:ListBucket, without which S3 answers a missing
    object with 403.
    KP_MAX_FILE_SIZE is the maximum file size in bytes (default 50 MB); with KP_PAUSE_BACKLOG,
    declarations are refused while that many process requests that Sources made are queued.
    KP_ADMISSION_PUBLIC_URL is the https origin Sources call through the ingress, such as
    https://kp.example: every upload URL a declaration returns names it (§5.1), whatever headers
    the ingress forwards. The api also writes uploads (§5.2), so its storage credentials need
    s3:PutObject and s3:AbortMultipartUpload as well.
    It starts while the database or storage is down; decisions are then unavailable.

    `kp-admission dispatcher [--metrics-port P]`: start the workflows of due outbox rows, looking
    every POLL_S seconds, until SIGTERM or SIGINT. It starts while Temporal is down; the rows
    wait. With P it serves its own counts (kp_admission.dispatcher.DISPATCHES) at
    http://0.0.0.0:P/metrics.

    `kp-admission reconcile`: one reconciler run. It prints how many requests went each way, as
    JSON, records them for the api's gauges, and fails when Temporal is unreachable.

    `kp-admission set-profile --tenant T SOURCE [PROJECTION ...]`: set the Source's Knowledge
    Profile, the Projection Types it requires, and print its profile_seq as JSON. It reads
    KP_PIPELINES as the api does and exits 2, changing nothing, without it, when it is not valid,
    or when a PROJECTION is not a track it registers other than `canonical` (#517).

    `kp-admission expire`: one batch expiry and upload cleanup run, the hourly CronJob: every
    batch open 24 hours is expired (§11), then the uploads not admitted of every batch that ended
    an hour before are deleted and its incomplete uploads aborted (§6.2,
    kp_admission.uploads.clean). It prints how many batches it expired, cleaned and left to the
    next run because storage failed, as JSON, records them for the api's gauges, and fails
    (exit 1) when it left any. It takes the custody bucket's settings as the api does; its
    credentials need s3:DeleteObject, s3:AbortMultipartUpload and s3:ListBucketMultipartUploads.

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
    CronJob that marks each applied deletion enforced once none of its Document's handoff
    records is possibly held (kp_admission.deletion.enforce). It prints how many deletions went
    each way, as JSON; while a declared restore is not applied, `{"suspended_restore": N}`.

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

    `kp-admission check-config`: the api's checks of KP_AUTHZ_PEP_CREDENTIALS, KP_CREDENTIALS,
    KP_PIPELINES, KP_SOURCES and KP_HANDOFF_DECLARATIONS, the same functions, for the deployment
    repository's CI to run with the image about to be deployed (#517). It runs every check,
    prints the api's line for each setting that fails, and exits 2 when one fails, 0 with no
    output otherwise; the first four may be absent, as for the api, and KP_HANDOFF_DECLARATIONS
    must be stated. It needs no KP_ADMISSION_DATABASE_URL and connects to nothing, and does not
    check the api's other settings (the authz provider, the port, the limits, storage, the public
    URL).

    `kp-admission apply-schema [--migration NAME]`, `kp-admission prepare-bucket` and
    `kp-admission register-search-attributes`: the one-off actions of a deployment, each a Job of
    the chart (#541, kp_admission.setup), which a second run leaves unchanged. Each prints what
    it did as JSON, says on stderr what it does not repair and exits 1 then. apply-schema applies
    schema.sql to a database holding none of its tables (`applied`), leaves one holding all of
    them (`present`) and refuses one holding part; its role must own the database. With
    --migration it runs that file of kp_admission/migrations instead, and exits 2 naming the
    files for a name that is not one. prepare-bucket needs no database: it creates
    KP_S3_BUCKET when absent and sets the worker-probes/ lifecycle rule, with credentials that
    may create a bucket and set its lifecycle. register-search-attributes needs no database: it
    adds the dispatcher's search attributes, as Keyword, to TEMPORAL_NAMESPACE, and refuses a
    name registered with another type.

    The others log JSON lines to stderr and exit 2 without KP_ADMISSION_DATABASE_URL or on
    another configuration error."""
    parser = argparse.ArgumentParser(prog="kp-admission")
    roles = parser.add_subparsers(dest="role", required=True)
    roles.add_parser("api").add_argument("--metrics-port", type=int)
    roles.add_parser("dispatcher").add_argument("--metrics-port", type=int)
    roles.add_parser("reconcile")
    profile = roles.add_parser("set-profile")
    profile.add_argument("--tenant", required=True)
    profile.add_argument("source")
    profile.add_argument("projections", nargs="*")
    roles.add_parser("expire")
    roles.add_parser("enforce")
    roles.add_parser("declare")
    roles.add_parser("scan")
    for command in ("adopt", "cancel-adoption"):
        adopting = roles.add_parser(command)
        adopting.add_argument("--tenant", required=True)
        adopting.add_argument("media_type")
        adopting.add_argument("version")
        if command == "adopt":
            adopting.add_argument("--refresh", type=_refresh, default="none")
    roles.add_parser("apply-adoption").add_argument("--tenant", required=True)
    roles.add_parser("check-config")
    roles.add_parser("apply-schema").add_argument("--migration")
    roles.add_parser("prepare-bucket")
    roles.add_parser("register-search-attributes")
    args = parser.parse_args(argv)
    if args.role == "check-config":  # no database: the deployment repository's CI runs it
        peps, credentials, pipelines = _peps(), _credentials(), _pipelines()
        checked = [peps, credentials, pipelines, _sources(), _declarations()]
        # As in the api: a projection's read registration is checked once both settings are valid.
        crossed = peps is None or pipelines is None or _projections_read(pipelines, peps)
        return 2 if any(setting is None for setting in checked) or not crossed else 0
    if args.role == "prepare-bucket":  # no database: the bucket owner's credentials only
        if not _storage_set():
            return 2
        store = S3ObjectStore.from_env()
        return _setup(lambda: setup.prepare_bucket(store.client, store.bucket))
    if args.role == "register-search-attributes":  # no database
        return _setup(lambda: asyncio.run(_register_search_attributes()))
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
        if (peps := _peps()) is None or (credentials := _credentials()) is None:
            return 2
        if (pipelines := _pipelines()) is None or not _projections_read(pipelines, peps):
            return 2
        port = os.environ.get("KP_ADMISSION_API_PORT", "8080")
        if not port.isdecimal():
            print("KP_ADMISSION_API_PORT must be a port number", file=sys.stderr)
            return 2
        if (sources := _sources()) is None:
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
    if args.role == "apply-schema":
        if args.migration is None:
            return _setup(lambda: setup.apply_schema(dsn))
        if args.migration not in setup.MIGRATIONS:
            print(
                f"no migration {args.migration}; there are: {', '.join(setup.MIGRATIONS)}",
                file=sys.stderr,
            )
            return 2
        return _setup(lambda: setup.apply_migration(dsn, args.migration))
    log_json_lines()
    if args.role == "enforce":
        if (declarations := _declarations()) is None:
            return 2
        return asyncio.run(run_enforce(dsn, declarations.restore))
    if args.role == "declare":
        if (declarations := _declarations()) is None:
            return 2
        return asyncio.run(run_declare(dsn, declarations))
    if args.role == "scan":
        return asyncio.run(run_scan(dsn))
    if args.role == "set-profile":
        if "KP_PIPELINES" not in os.environ:  # not `{}`, which would refuse every name
            print(
                "KP_PIPELINES is required: set-profile takes only the projections it registers",
                file=sys.stderr,
            )
            return 2
        if (pipelines := _pipelines()) is None:
            return 2
        registered = {p.track for p in pipelines.values()} - {"canonical"}
        if unknown := [name for name in args.projections if name not in registered]:
            print(
                f"KP_PIPELINES registers no projection named {', '.join(unknown)}", file=sys.stderr
            )
            return 2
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
    if args.role == "expire":
        return asyncio.run(run_expiry(dsn)) if _storage_set() else 2
    if args.role == "dispatcher":
        for outcome in dispatcher.OUTCOMES:  # in this role only: the api serves none of them
            dispatcher.DISPATCHES.labels(outcome)
        if args.metrics_port is not None:
            # Its own registry: the default one holds the api's gauges, at 0 in this role.
            registry = prometheus_client.CollectorRegistry()
            registry.register(dispatcher.DISPATCHES)
            prometheus_client.start_http_server(args.metrics_port, registry=registry)
        return asyncio.run(run_dispatcher(dsn))
    return asyncio.run(run_reconciler(dsn))


def _setup(action: Callable[[], dict]) -> int:
    """Run one of kp_admission.setup's actions: its result as JSON on stdout, or what it found on
    stderr and exit 1."""
    try:
        print(json.dumps(action()))
    except setup.SetupError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


async def _register_search_attributes() -> dict[str, list[str]]:
    return await setup.register_search_attributes(await connect())


def _peps() -> dict[str, str] | None:
    """KP_AUTHZ_PEP_CREDENTIALS, or None, said on stderr, when it is not valid."""
    value = os.environ.get("KP_AUTHZ_PEP_CREDENTIALS", "{}")
    if not _keys_are_digests("KP_AUTHZ_PEP_CREDENTIALS", value, None):
        return None
    # Parsed by json, as before #517, which keeps a duplicate key's last value and a lone surrogate.
    try:
        return PEPS.validate_python(json.loads(value))
    except json.JSONDecodeError as error:
        where = [f"(root) (Invalid JSON: {error.msg} at line {error.lineno} column {error.colno})"]
    except pydantic.ValidationError as error:
        where = _where(error)
    _not_valid("KP_AUTHZ_PEP_CREDENTIALS", where)
    return None


def _credentials() -> dict[str, Credential] | None:
    """KP_CREDENTIALS by credential digest, or None, said on stderr, when it is not valid."""
    value = os.environ.get("KP_CREDENTIALS", "{}")
    if not _keys_are_digests("KP_CREDENTIALS", value, "credential_id"):
        return None
    try:
        credentials = CREDENTIALS.validate_json(value)
    except pydantic.ValidationError as error:
        _not_valid("KP_CREDENTIALS", _where(error))
        return None
    ids: set[str] = set()
    tenant = None  # the deployment's one tenant (Q7), the first Source credential's
    where = []
    for digest, credential in credentials.items():
        if credential.credential_id in ids:
            where.append(f"{digest}.credential_id (another credential has this credential_id)")
        ids.add(credential.credential_id)
        if isinstance(credential, SourceCredential):
            if not resources.is_source_id(credential.source_id):
                where.append(f"{digest}.source_id ({NOT_A_SOURCE_ID})")
            tenant = tenant or credential.tenant_id
            if credential.tenant_id != tenant:
                where.append(
                    f"{digest}.tenant_id (another Source credential names another tenant_id)"
                )
    if where:
        _not_valid("KP_CREDENTIALS", where)
        return None
    return credentials


def _sources() -> dict[str, batches.SourceSettings] | None:
    """KP_SOURCES by source_id, or None, said on stderr, when it is not valid."""
    try:
        sources = SOURCES.validate_json(os.environ.get("KP_SOURCES", "{}"))
    except pydantic.ValidationError as error:
        _not_valid("KP_SOURCES", _where(error))
        return None
    where = []
    for source_id, settings in sources.items():
        if not resources.is_source_id(source_id):
            where.append(f"{source_id or '""'} ({NOT_A_SOURCE_ID})")  # an empty one, visibly
        default = settings.default_resource_id
        if default is not None and not resources.is_key(default):
            where.append(f"{source_id}.default_resource_id ({NOT_A_RESOURCE_KEY})")
    if where:
        _not_valid("KP_SOURCES", where)
        return None
    return sources


def _pipelines() -> dict[str, reports.Pipeline] | None:
    """KP_PIPELINES by credential digest, or None, said on stderr, when it is not valid."""
    value = os.environ.get("KP_PIPELINES", "{}")
    if not _keys_are_digests("KP_PIPELINES", value, "track"):
        return None
    try:
        pipelines = PIPELINES.validate_json(value)
    except pydantic.ValidationError as error:
        _not_valid("KP_PIPELINES", _where(error))
        return None
    # Several credentials may name one pipeline, to rotate them, with one registration.
    first: dict[str, reports.Pipeline] = {}
    tracks: dict[str, str] = {}  # each track's pipeline_id
    where = []
    for digest, pipeline in pipelines.items():
        if first.setdefault(pipeline.pipeline_id, pipeline) != pipeline:
            where.append(
                f"{digest} (another credential of its pipeline_id registers it differently)"
            )
        elif tracks.setdefault(pipeline.track, pipeline.pipeline_id) != pipeline.pipeline_id:
            where.append(f"{digest}.track (another pipeline registers this track)")
    if where:
        _not_valid("KP_PIPELINES", where)
        return None
    return pipelines


def _keys_are_digests(setting: str, value: str, label_field: str | None) -> bool:
    """Whether every key of `value`, the setting's JSON object, is the SHA-256 hex digest of a
    credential; said on stderr when not (#587). A key that is not one may be the credential itself,
    so no key is shown: the entry is named by its field `label_field`, else as "a key" (a value
    that is a string is not shown either: written the wrong way round, it may be the credential).
    The digest of an empty credential is refused too: the credential was never made."""
    try:
        entries = json.loads(value)
    except json.JSONDecodeError:
        return True  # the setting's own parse names the error
    if not isinstance(entries, dict):
        return True
    where = []
    for key, entry in entries.items():
        if key == EMPTY_DIGEST:
            reason = EMPTY_CREDENTIAL
        elif not DIGEST.fullmatch(key):
            reason = NOT_A_DIGEST
        else:
            continue
        label = entry.get(label_field) if label_field and isinstance(entry, dict) else None
        place = f"the key of {label_field} {label}" if isinstance(label, str) and label else "a key"
        where.append(f"{place} ({reason})")
    if where:
        _not_valid(setting, where)
    return not where


def _projections_read(pipelines: dict[str, reports.Pipeline], peps: dict[str, str]) -> bool:
    """Whether KP_AUTHZ_PEP_CREDENTIALS registers every projection's credential in KP_PIPELINES,
    which opens /read/v1/ to it (§7.4, #587); said on stderr when not."""
    where = [
        f"{digest}.track"
        " (a projection's credential that KP_AUTHZ_PEP_CREDENTIALS does not register)"
        for digest, pipeline in pipelines.items()
        if pipeline.track != "canonical" and digest not in peps
    ]
    if where:
        _not_valid("KP_PIPELINES", where)
    return not where


def _declarations() -> handoff_declare.Declarations | None:
    """KP_HANDOFF_DECLARATIONS, or None, said on stderr, when it is absent or not valid: `{}`
    must be stated, so a role never misses a declared restore."""
    if (value := os.environ.get("KP_HANDOFF_DECLARATIONS")) is None:
        print("KP_HANDOFF_DECLARATIONS is required: `{}` when nothing is declared", file=sys.stderr)
        return None
    try:
        return handoff_declare.Declarations.model_validate_json(value)
    except pydantic.ValidationError as error:
        _not_valid("KP_HANDOFF_DECLARATIONS", _where(error))
        return None


def _where(error: pydantic.ValidationError) -> list[str]:
    """Each error's location, a credential digest when it is a key, and its reason. The messages
    of these settings' models quote no input value (#517); a key, such as a misspelt field, is
    part of the location."""
    return [
        f"{'.'.join(map(str, e['loc'])) or '(root)'} ({e['msg']})"
        for e in error.errors(include_input=False)
    ]


def _not_valid(setting: str, where: list[str]) -> None:
    print(f"{setting} is not valid at {', '.join(where)}", file=sys.stderr)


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
            timeout_keep_alive=KEEP_ALIVE_S,
        )
        observing = asyncio.create_task(observe(pool))
        await uvicorn.Server(config).serve()
        observing.cancel()
    return 0


async def observe(pool: AsyncConnectionPool[Any]) -> None:
    while True:
        try:
            async with pool.connection() as conn:
                await adoption.observe(conn)
                await dispatcher.observe(conn)
                await gauges.observe(conn)
        except Exception as error:  # the gauges keep their last values; the api keeps serving
            log.warning("job metrics not measured: %s", type(error).__name__)
        await asyncio.sleep(OBSERVE_S)


async def run_enforce(dsn: str, restore: int) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        print(json.dumps(await deletion.enforce(conn, datetime.now(UTC), restore)))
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


async def run_set_profile(dsn: str, tenant: str, source: str, projections: list[str]) -> int:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        seq = await knowledge_profile.set_profile(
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
        counts = {"expired": float(expired), "cleaned": float(cleaned), "left": float(left)}
        await gauges.record(conn, "expire", {"kp_admission_expired_batches": counts})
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
