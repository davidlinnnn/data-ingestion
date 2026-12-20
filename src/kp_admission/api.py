"""The platform API (#113, authorization design Q12, §4.3), with its OpenAPI document at
/openapi.json and a health route at /healthz. So far the internal authz API: the Authorizer for
the PEPs outside this process, open only to registered PEP service identities; under /v1/, open
only to registered credentials (§7), the Resource registration of a Source (#114, authorization
design §6.1) and its batches: declare, finalize and get_batch (#96, admission spec §5.1, §5.3,
§5.4), its requests and Documents with their status (#97, admission spec §5.5–§5.7), and the
Canonical content and artifacts of its own Documents (#472, admission spec §5.9); under
/read/v1/ the Canonical content and artifact reads (#268, admission spec §5.9) and a Document's
catalog fields and Source Metadata (#443), open only to the
same registered service identities as the authz API; and under /report/v1/ the status report intake
(#97, admission spec §7.3), open only to the registered pipelines; under /handoff/v1/ the
projections' handoff calls take, working, confirm and report, their teams' Reset and Redo
declarations and their summary (#412, admission spec §7.4), open only to the registered
projection pipelines and 503 while a declared restore is not applied.
Each has its own prefix because /v1/ is the Source-facing surface that an ingress exposes.

Every request has a trace id (admission spec §4): the trace id of its `traceparent` header, or a
generated one when the header is absent or invalid. Every response returns it in X-Trace-Id and
every error in its body. A handler reads it with trace_id(); RequestLog adds it to each log line
written while the request is served.

Metrics, in the prometheus_client default registry; the names are provisional until #78's naming
conventions:
- `kp_authz_decisions_total` (count) by `operation` (check, list_resources), `outcome` (allow,
  deny, unavailable) and `pep`, the calling PEP's service identity.
- `kp_authz_decision_duration_seconds` (histogram, seconds), the Authorizer's time per decision, by
  `operation`.
- `kp_api_calls_total` (count) of the /v1/, /read/v1/, /report/v1/ and /handoff/v1/ calls that
  reached an operation, by `operation` (its route's name, such as register_resource) and `status`,
  the HTTP status code: for report_status 202 recorded, 200 a repeat, 409 out of order or another
  attempt, 503 an attempt not recorded yet.
- `kp_admission_items_total` (count) of the batch items decided, by `operation` (declare,
  finalize), `status` (declared, unchanged, queued, rejected) and `reason`, a rejection's reason
  code (admission spec §12), empty otherwise.
- kp_admission.handoff's counters (#412).
"""

import hashlib
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from functools import partial
from types import MappingProxyType
from typing import Annotated, Any, Literal, get_args

import psycopg
from fastapi import APIRouter, Depends, FastAPI, Header, Path, Query, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPBearer
from prometheus_client import Counter, Histogram
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field, TypeAdapter
from pydantic.json_schema import SkipJsonSchema
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from kp_admission import (
    adoption,
    batches,
    content,
    deletion,
    handoff,
    handoff_declare,
    reports,
    resources,
    status,
    uploads,
)
from kp_admission.authz import (
    PAGE_SIZE,
    Action,
    AllowAll,
    Authorizer,
    Decision,
    Operation,
    Outcome,
    Ref,
)
from kp_admission.errors import ErrorStatus, Refused
from kp_admission.registration import ErrorBlock
from kp_admission.resources import Resource
from kp_admission.storage import FakeObjectStore

log = logging.getLogger(__name__)

decisions = Counter("kp_authz_decisions", "authz API decisions", ["operation", "outcome", "pep"])
decision_duration = Histogram(
    "kp_authz_decision_duration_seconds", "Authorizer time per authz API decision", ["operation"]
)
calls = Counter("kp_api_calls", "platform API /v1/ calls", ["operation", "status"])

AUTHZ = "authz.knowledge-platform"
ADMISSION = "admission.knowledge-platform"
V1 = "/v1/"  # the Source-facing routes
READ = "/read/"  # the governed reads, for projections
REPORT = "/report/"  # status reports, for the registered pipelines
HANDOFF = "/handoff/"  # the handoff calls, for the registered projections
RETRY_AFTER_S = 1

# /docs's groups: the Source's by docs/api/source-api.md's sections, then the Internal ones.
RESOURCES, SUBMITTING, REQUESTS = "Resources", "Submitting", "Requests"
DOCUMENTS, CONTENT = "Documents", "Canonical content"
_INTERNAL = "For the platform's own services, not for a Source."
TAGS = [
    {
        "name": RESOURCES,
        "description": "Register, read, list and delete your Resource keys. A document goes into"
        " a Resource you registered. See Source API document §5.1.",
    },
    {
        "name": SUBMITTING,
        "description": "Send versions of your documents: declare a batch, upload each file it"
        " asks for, then finalize it; read a batch's outcome. See Source API document §5.",
    },
    {
        "name": REQUESTS,
        "description": "Follow the platform's work on one accepted version or one deletion until"
        " it is final. See Source API document §6.",
    },
    {
        "name": DOCUMENTS,
        "description": "Read a document's record and status, list your documents, and delete a"
        " document. See Source API document §7, and Source API document §8 for a deletion.",
    },
    {
        "name": CONTENT,
        "description": "Read the Canonical content of your own documents, and the files it lists."
        " See Source API document §9.",
    },
    *(
        {"name": f"Internal: {name}", "description": _INTERNAL}
        for name in (
            "authorization",
            "projection reads",
            "status reports",
            "projection handoff",
            "health",
        )
    ),
]

# Keyed by log field (trace_id, x_request_id, pep, source_id or client_id, credential_id):
# RequestLog writes it onto each line as it is.
_request: ContextVar[dict[str, str]] = ContextVar("request")
_QUERY_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")  # a client's parameter name a message may repeat
# W3C Trace Context §3.2: version 00 has exactly these fields; a later one may append more (§3.2.4).
_FILE_PATH = re.compile(  # an upload's file path; a Source may send one as a reference (#472)
    r"^(/v1/batches/[^/]+/items/[^/]+/files/|/v1/documents/.+?/canonical/artifacts/"
    r"|/v1/canonical/[^/]+/(?:revisions/[^/]+/)?artifacts/).+"
)
_TRACEPARENT = re.compile(
    r"(?!ff)([0-9a-f]{2})-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-[0-9a-f]{2}(-.*)?"
)


class Subject(Ref, frozen=True):
    type: Literal["user", "source", "client"]


class Actor(Ref, frozen=True):
    type: Literal["client"]


class ResourceRef(Ref, frozen=True):
    type: Literal["resource"]


class CheckRequest(BaseModel):
    subject: Subject
    actor: Actor | None = None
    action: Action
    resource: ResourceRef


class ListRequest(BaseModel):
    subject: Subject
    actor: Actor | None = None
    action: Action
    cursor: str | None = None


class CheckResponse(Decision, frozen=True):
    """A check decision as a 200 carries it."""

    outcome: Literal["allow", "deny"]


class ResourcePage(Decision, frozen=True):
    """A list_resources decision as a 200 carries it: the list is the answer, so no outcome."""

    outcome: SkipJsonSchema[Outcome] = Field(exclude=True)


# The Source-facing models' docstrings are the Source's OpenAPI text; spec sections go in comments.


# AIP-193 (admission spec §4).
class ErrorInfo(BaseModel, use_attribute_docstrings=True):
    """Why the call failed, for code to decide on."""

    type: str = Field(default="type.googleapis.com/google.rpc.ErrorInfo", alias="@type")
    """Always `type.googleapis.com/google.rpc.ErrorInfo`."""
    reason: str
    """The code to decide on, such as `BATCH_EXPIRED`. New codes may appear: Source API document
    §10.2 says what to do with one you do not know."""
    domain: str
    """Which component of the platform answered, such as `admission.knowledge-platform`."""
    metadata: dict[str, str] | SkipJsonSchema[None] = None
    """Further details of the reason, as strings, when it has any."""


class ErrorBody(BaseModel, use_attribute_docstrings=True):
    """The error, in Google's AIP-193 form. Decide on `details[0].reason`, never on `message` or
    `status`. See Source API document §10.1."""

    code: int
    """The answer's HTTP status code."""
    status: ErrorStatus
    """The google.rpc code name that goes with `code`. Never decide on it: one HTTP code may carry
    several reasons, so decide on `details[0].reason` (Source API document §10.1)."""
    message: str
    """For people; it may be reworded."""
    details: list[ErrorInfo]
    """Its first entry's `reason` is the code to decide on."""


class ErrorResponse(BaseModel, use_attribute_docstrings=True):
    """A call that failed as a whole. See Source API document §10.1."""

    error: ErrorBody
    """The error."""
    trace_id: str
    """The answer's `X-Trace-Id`: log it, and quote it when you report a problem (Source API
    document §13)."""
    items: list[dict[str, Any]] | SkipJsonSchema[None] = Field(
        default=None,
        description="Only with ALL_ITEMS_REJECTED: each item's outcome, as a declaration or"
        " finalize answers it, its `error` an ItemError (Source API document §10.3).",
    )


CredentialScope = Literal["submit", "manage_relations", "read"]


class SourceCredential(BaseModel, frozen=True, extra="forbid"):
    """A Source's credential (§7, admission spec §2): every call made with it is the Source's,
    in its tenant."""

    credential_id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    scopes: frozenset[CredentialScope] = Field(min_length=1)


class ClientCredential(BaseModel, frozen=True, extra="forbid"):
    """An agent or consumer client's credential, `client:<client_id>` in decisions (§7). The
    delegate flag, acting for users, has no effect before identity stage P1 (#87 F1)."""

    credential_id: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    delegate: bool = False


Credential = SourceCredential | ClientCredential
# The registered credentials, keyed by the SHA-256 hex digest of each.
CREDENTIALS = TypeAdapter(dict[str, Credential])

_credential: ContextVar[Credential] = ContextVar("credential")


class Registration(BaseModel, use_attribute_docstrings=True):
    """The body of a Resource registration, which may be left out."""

    name: str | None = Field(default=None, max_length=200, examples=["HR, all staff"])
    """A display name for the Resource, up to 200 characters."""


class Registered(Resource, frozen=True):
    """The Resource as registered. See Source API document §5.1."""

    change_id: str | SkipJsonSchema[None] = None
    """Only on the first registration (`201`): a record of the change, for the platform."""


class ResourceList(BaseModel, use_attribute_docstrings=True):
    """One page of your Resources. See Source API document §5.1."""

    resources: list[Resource]
    """Your Resources on this page."""
    next_page_token: str = ""  # AIP-158
    """Send it as `page_token` for the next page; empty on the last page."""


class Declaration(BaseModel):
    """The versions to declare, one item each. See Source API document §5.2."""

    # maxItems shown only: more items are 400 TOO_MANY_ITEMS, not the parser's own 400 (§5.1).
    items: Annotated[
        list[batches.DeclaredItem], batches.schema_only(maxItems=batches.MAX_ITEMS)
    ] = Field(
        min_length=1,
        description=f"1 to {batches.MAX_ITEMS} items (provisional, see Source API document §11),"
        " each one version of one document; a `document_id` in one item only.",
    )


# Admission spec §4, §12.
class ItemError(BaseModel, use_attribute_docstrings=True):
    """Why an item was refused. See Source API document §10.3."""

    reason: str
    """The code to decide on, such as `RESOURCE_NOT_FOUND`; new codes may appear."""
    message: str = Field(
        description="For people; it may be reworded, so compare reason and metadata.rule instead"
    )
    metadata: dict[str, str] | SkipJsonSchema[None] = Field(
        default=None,
        description="INVALID_ARGUMENT only, so far: `field`, the path of the field in the item"
        " (such as `files.1.sha256`), and `rule`, the rule it breaks, a code to compare; other"
        " reasons may gain keys.",
    )


class Upload(BaseModel, use_attribute_docstrings=True):
    """A file to send. See Source API document §5.3."""

    path: str
    """The file's `path`, as declared."""
    method: Literal["PUT"]
    """Always `PUT`."""
    url: str
    """Where to send the file, already URL-encoded: use it exactly as given. If it does not have
    the base URL's origin, do not send your credential to it."""


DOCUMENT_UID = "The platform's id of the document; a new document's becomes its own once an item"
DOCUMENT_UID += " of it is accepted."


# Admission spec §5.1, §6.1.
class DeclaredOutcome(BaseModel, use_attribute_docstrings=True):
    """One item of a declaration's answer. See Source API document §5.2."""

    index: int
    """The item's position in your declaration, from 0."""
    document_id: str
    """Your `document_id`; empty when the one you sent held U+0000 or a lone surrogate, so match
    items by `index`."""
    document_uid: str | SkipJsonSchema[None] = Field(default=None, description=DOCUMENT_UID)
    status: Literal["declared", "unchanged", "queued", "rejected"]
    """`declared`: upload each file in `uploads` (there may be none), then finalize.
    `unchanged`: the same files as the latest version, which is not processed again; nothing to
    upload or finalize. `queued`: the same files as the latest version, whose request
    `request_id` is `queued` or `processing` with `phase` `canonical`; nothing to upload or
    finalize, follow `request_id`. `rejected`: refused, see `error`. See Source API document
    §5.2."""
    uploads: list[Upload] | SkipJsonSchema[None] = None
    """With `declared`: the files to upload, those that differ from the latest version."""
    carried_over: list[str] | SkipJsonSchema[None] = None
    """With `declared`: the paths of the files you need not send again."""
    request_id: str | SkipJsonSchema[None] = None
    """With `queued`, the request to follow; with `unchanged`, that version's latest request
    when there is one."""
    error: ItemError | SkipJsonSchema[None] = None
    """With `rejected`: why."""


class Declared(BaseModel, use_attribute_docstrings=True):
    """The answer to a declaration, items in the order you sent them. See Source API document
    §5.2."""

    batch_id: str
    """The batch's id, which the upload URLs and finalize name."""
    state: Literal["open", "finalized"]
    """`open`: an item is `declared`, so upload its files and finalize. `finalized`: no item is
    `declared`, so there is nothing to upload or finalize."""
    expires_at: str
    """When the batch expires if it is not finalized: 24 hours after the declaration."""
    items: list[DeclaredOutcome]
    """Each item's outcome, in the order you sent them."""


# Admission spec §5.4.
class BatchItem(BaseModel, use_attribute_docstrings=True):
    """One item of a batch. See Source API document §5.4."""

    index: int
    """The item's position in the declaration, from 0."""
    document_id: str
    """Your `document_id`."""
    document_uid: str | SkipJsonSchema[None] = Field(default=None, description=DOCUMENT_UID)
    status: str = Field(
        description="`declared` before finalize, `expired` when the batch expired first;"
        " `unchanged` or `rejected` as decided. An accepted item shows its request's `state`"
        " (`queued`, `processing`, `succeeded`, `failed` or `cancelled`): after finalize an item"
        " is accepted when its status is neither `unchanged` nor `rejected`. See Source API"
        " document §5.4."
    )
    request_id: str | SkipJsonSchema[None] = None
    """An accepted item's request; for an `unchanged` item, that version's latest request when
    there is one."""
    source_revision_id: str | SkipJsonSchema[None] = None
    """For an accepted or `unchanged` item, the id of that version's files (Source API document
    §6.5)."""
    error: ItemError | SkipJsonSchema[None] = None
    """With `rejected`: why."""


class BatchView(BaseModel, use_attribute_docstrings=True):
    """A batch and each item's outcome; finalize answers the same. See Source API document
    §5.4."""

    batch_id: str
    """The batch's id."""
    state: Literal["open", "finalized", "expired"]
    """`open` before finalize; `finalized` after it, or at once when the declaration left no
    item `declared`; `expired` when 24 hours passed before finalize."""
    created_at: str
    """When the batch was declared."""
    expires_at: str
    """When an open batch expires: 24 hours after the declaration."""
    finalized_at: str | SkipJsonSchema[None] = None
    """When the batch was finalized: by finalize, or by the declaration when it left no item
    `declared`."""
    counts: dict[str, int]
    """The number of items in each `status`."""
    items: list[BatchItem]
    """Each item, in the order of the declaration."""
    next_page_token: str = ""
    """Empty: every item is on this page."""


# admission spec §6.5
class DocumentFields(BaseModel):
    """A Document's `title`, `source_url` and Source Metadata as they are now; null where the
    Source sent none."""

    title: str | None
    source_url: str | None
    metadata: dict[str, Any] | None


READINESS = "One value or several separated by commas, of: " + ", ".join(get_args(status.Readiness))
READINESS += ". See Source API document §7."
# `withdrawn` stays for a release that adds withdrawal (admission spec §7.1).
READINESS_MEANING = (
    "Whether the document can be found now. `not_ready`: no Canonical content yet."
    " `canonical_ready`: Canonical content exists, and none of your projections serves any"
    " version of the document yet, or your Source has no projections. `partially_ready`: some"
    " projections serve it, some do not yet. `ready_stale`: every projection serves it, at least"
    " one an older version. `ready`: every projection serves the latest version. `deleting`: the"
    " deletion is recorded; a projection may still find it. `deleted`: the deletion is complete:"
    " no projection can find it. `withdrawn`: defined, and does not occur in the pilot. See"
    " Source API document §7."
)
SINCE = "When `readiness` last changed."
METADATA_NOW = "As last sent; null when none was sent, and once a deletion is recorded."


# Admission spec §5.6.
class DocumentRecord(BaseModel, use_attribute_docstrings=True):
    """What you submitted, as it is now, and one word for its readiness. See Source API document
    §7."""

    document_id: str
    """Your `document_id`."""
    document_uid: str
    """The platform's id of the document; submitted again after its deletion, a `document_id`
    names a new document with a new one."""
    resource_id: str
    """The key of the Resource the document is in."""
    title: str | None = Field(description=METADATA_NOW)
    source_url: str | None = Field(description=METADATA_NOW)
    metadata: dict[str, Any] | None = Field(description=METADATA_NOW)
    readiness: status.Readiness = Field(description=READINESS_MEANING)


class Canonical(BaseModel, use_attribute_docstrings=True):
    """The document's current Canonical content. See Source API document §7."""

    state: Literal["not_ready", "ready", "stale"]
    """`not_ready`: no content yet. `ready`: content of the latest version. `stale`: content of
    an older version."""
    source_version: str | None
    """The `source_version` of the version the content was made of; null when `not_ready`, and
    for a version sent without one."""
    canonical_revision_id: str | None
    """The id of the content you would read now (Source API document §9); null when
    `not_ready`."""


class Serving(BaseModel, use_attribute_docstrings=True):
    """Which version of the document one projection serves. See Source API document §7."""

    projection: str
    """The projection's name, such as `retrieval`."""
    state: Literal["not_ready", "ready", "stale"]
    """`not_ready`: it serves no version yet. `ready`: it serves the latest version. `stale`: it
    serves an older version."""
    source_version: str | None
    """The `source_version` it serves; null when `not_ready`, and for a version sent without
    one."""


# Admission spec §5.5, §7.2.
class ShownError(ErrorBlock, extra="allow", use_attribute_docstrings=True):
    """An error of a request or of a projection's row; it may carry further fields. An error
    whose `metadata.cause` is `source` is yours to fix (except `DOCUMENT_DELETED`); any other is
    the platform's or a projection team's, and you need do nothing. See Source API document §6.2."""

    metadata: dict[str, str] = {}
    """`cause`: `source` when the fix is yours. Other keys are the platform's and may change: a
    person may read them, code should not rely on them."""


REQUEST_STATE = (
    "`queued`: accepted; processing has not started or not reported yet. `processing`: at work,"
    " see `phase`; from processing's first report, waiting for capacity shows as `processing`."
    " `succeeded`: Canonical"
    " content made, and every projection serves this version (or a later one) or chose not to"
    " take the document. `failed`: see `error` (Source API document §6.2). `cancelled`: the"
    " document was deleted before the request ended. `succeeded`, `failed` and `cancelled` are"
    " final. Treat an unknown value as not final."
)
SEE_STATES = " See Source API document §6.1."
PHASE = (
    "While `processing`: `canonical` while the Canonical content is made; `projections` once it"
    " exists and can be read, while the platform waits for your projections to serve this"
    " version, with no time limit. Null otherwise."
)
LATEST_ERROR = "The request's error: why it failed, or a stall while it is not final (Source API"
LATEST_ERROR += " document §6.4); null otherwise."


# Admission spec §5.6, as the request shows it (§5.5).
class Latest(BaseModel, use_attribute_docstrings=True):
    """The latest accepted version and its newest request, as the request shows them; the
    platform's redos are not counted. It is not the current Canonical content. See Source API
    document §7."""

    source_version: str | None
    """That version's `source_version`."""
    request_id: str
    """Its newest request: follow it for the details."""
    state: Literal["queued", "processing", "succeeded", "failed", "cancelled"] = Field(
        description=REQUEST_STATE + SEE_STATES
    )
    phase: Literal["canonical", "projections"] | None = Field(description=PHASE)
    error: ShownError | None = Field(description=LATEST_ERROR)


DELETION_STATE = (
    "`processing` while a projection may still find the document, then `succeeded`; once every"
    " row is `removed`, it may stay `processing` until the platform's next judgment. Treat an"
    " unknown value as not done."
)


# Admission spec §5.6, §8.
class Deletion(BaseModel, use_attribute_docstrings=True):
    """The document's deletion: null until one is recorded. See Source API document §8."""

    request_id: str
    """The deletion's request."""
    state: Literal["processing", "succeeded"] = Field(description=DELETION_STATE)
    requested_at: str
    """When the deletion was recorded."""
    held_by: list[str]  # the projections whose row is `waiting` (§5.5)
    """The projections that may still find the document."""
    purge_at: str
    """30 days after the deletion: when the platform is to erase its own copy. That erasure is not
    built yet: until it is, the platform keeps its copy, which no call returns."""
    error: ShownError | None
    """`DELETION_STALLED` when the deletion is not complete 10 minutes after it was recorded; you
    do nothing. Null otherwise."""


# Admission spec §5.8.
class DeleteAccepted(BaseModel, use_attribute_docstrings=True):
    """The deletion's request, in its state when the call returned; follow it with
    `GET /v1/requests/{request_id}`. See Source API document §8."""

    request_id: str
    """The deletion's request."""
    kind: Literal["delete"]
    """Always `delete`."""
    state: Literal["processing", "succeeded"] = Field(description=DELETION_STATE)


# Admission spec §5.5.
class ProjectionRow(BaseModel, use_attribute_docstrings=True):
    """One projection's row of a request. A deletion's row has only `projection` and `state`.
    See Source API document §6.3."""

    projection: str
    """The projection's name."""
    state: str = Field(
        description="Of a version's request: `served` (it serves this version or a later one),"
        " `skipped` (it chose not to take the document; `error` says why), `failed` (it reported"
        " a failure; final only once the platform stopped handing it the document), `waiting`"
        " (no answer yet). Of a deletion's request: `waiting` (it may still find the document)"
        " or `removed` (it removed the document)."
    )
    error: ShownError | None = Field(
        default=None,
        description="Why a row is `skipped`, `failed` or stalled. Only on a version's request.",
    )
    taken_at: str | None = Field(
        default=None,
        description="When the projection last took this version or a later one, for display"
        " only; null on a `served` row and whenever the platform has no such record. Only on a"
        " version's request.",
    )
    details: dict[str, Any] | None = Field(
        default=None,
        description="The projection's last reported stage, for display only. Only on a"
        " version's request.",
    )


# Admission spec §5.5.
class RequestView(BaseModel, use_attribute_docstrings=True):
    """The platform's work on one accepted version or one deletion. Poll it until `state` is
    final. See Source API document §6."""

    request_id: str
    """The request's id."""
    kind: Literal["process", "delete"]
    """`process`: the work on one accepted version. `delete`: one deletion (Source API document
    §8)."""
    state: Literal["queued", "processing", "succeeded", "failed", "cancelled"] = Field(
        description=REQUEST_STATE + " A deletion's request is `processing`, then `succeeded`; once"
        " every row is `removed`, it may stay `processing` until the platform's next judgment"
        " (Source API document §8)." + SEE_STATES
    )
    phase: Literal["canonical", "projections"] | None = Field(
        description=PHASE + " Always null on a deletion's request."
    )
    document_id: str
    """Your `document_id`."""
    document_uid: str
    """The platform's id of the document."""
    source_revision_id: str | None
    """The id of this version's files; null for a deletion."""
    source_version: str | None
    """The version's `source_version`; null for a deletion and for a version sent without
    one."""
    initiator: Literal["source", "operator", "platform"]
    """`source`: your submission or deletion. `operator`: the platform's scan re-runs content
    without an outcome. `platform`: the platform redoes the version because its processing
    method changed."""
    retry_of: str | None
    """The failed request that your resend of the same files replaced, after a retryable
    failure."""
    retried_by: str | None
    """The next request for the same version: your resend or the platform's re-run."""
    batch_id: str | None
    """The batch that submitted the version, when there is one."""
    created_at: str
    """When the request was created."""
    updated_at: str
    """When the platform last updated the request."""
    terminal_at: str | None
    """When the request became final; null before."""
    error: ShownError | None
    """Why it failed, or a stall while it is not final; null otherwise. See Source API document
    §6.2."""
    projections: list[ProjectionRow]
    """On a version's request, a row for each of your projections once the Canonical content
    exists; empty before, and on a request that made none. On a deletion's request, a row for
    each projection from the start. See Source API document §6.3."""
    trace_id: str
    """The trace id of the call that created the request: your finalize, your declaration that
    resent the same files, or your `DELETE`; a request the platform started has its own."""
    details: dict[str, Any] | None = Field(
        description="Where processing last reported in `phase` `canonical`; null before its"
        " first report and again when processing restarts, unchanged in the `projections`"
        " phase. `stage` and `progress` are for display only: do not decide a state on them;"
        " stage names and progress units may change, and within one request the unit can"
        " change and `done` can go back. `attempt_id` and `seq` are the platform's: do not"
        " rely on them. See Source API document §6.1."
    )


# Admission spec §5.6.
class DocumentStatus(BaseModel, use_attribute_docstrings=True):
    """What can be used now (`canonical`, `serving`), how far the latest submission got
    (`latest`), and the deletion (`deletion`). See Source API document §7."""

    document_id: str
    """Your `document_id`."""
    document_uid: str
    """The platform's id of the document."""
    readiness: status.Readiness = Field(description=READINESS_MEANING)
    since: str = Field(description=SINCE)
    canonical: Canonical | None
    """The current Canonical content; null once a deletion is recorded."""
    serving: list[Serving]
    """A row for each projection; empty once a deletion is recorded."""
    latest: Latest | None
    """The latest accepted version and its newest request; null once a deletion is recorded."""
    deletion: Deletion | None
    """The deletion; null until one is recorded."""
    details: dict[str, Any] | None
    """For the platform; never decide on it."""


# Admission spec §5.7.
class DocumentEntry(BaseModel, use_attribute_docstrings=True):
    """A document as the list shows it. See Source API document §7."""

    document_id: str
    """Your `document_id`."""
    document_uid: str
    """The platform's id of the document; after a deletion and a new submission one
    `document_id` may appear twice, with two of them."""
    readiness: status.Readiness = Field(description=READINESS_MEANING)
    since: str = Field(description=SINCE)
    latest: Latest | None
    """The latest accepted version and its newest request; null once a deletion is recorded."""
    needs_source_action: bool
    """True while the `latest` request carries an error whose `metadata.cause` is `source`, its
    own or a row's: the fix is yours. Decide what to fix on it, not on `readiness`."""
    metadata: dict[str, Any] | None = Field(description=METADATA_NOW)


class DocumentList(BaseModel, use_attribute_docstrings=True):
    """One page of your documents, ordered by `document_id`. See Source API document §7."""

    documents: list[DocumentEntry]
    """At most `page_size` documents; with filters, those of the page read that match, so fewer,
    even none, while more may follow."""
    next_page_token: str = ""  # AIP-158
    """Send it as `page_token` for the next page; read until it is empty."""


class TakeBody(BaseModel, extra="forbid"):
    limit: int = Field(ge=1, le=1000, strict=True)
    # admission spec §7.4 Offers, #476
    removals_only: bool = Field(
        default=False,
        strict=True,
        description="Only the removals owed, in the same order and limit.",
    )


class WorkingBody(BaseModel, extra="forbid"):
    items: list[handoff.WorkingItem] = Field(min_length=1, max_length=1000)


class ConfirmBody(BaseModel, extra="forbid"):
    tokens: list[handoff.Token] = Field(min_length=1, max_length=1000)


class DeclarationBody(BaseModel, extra="forbid"):
    number: int = Field(ge=1, strict=True)


class ReportBody(BaseModel, extra="forbid"):
    items: list[handoff.ReportItem] = Field(min_length=1, max_length=1000)


class Offers(BaseModel):
    offers: list[handoff.Offer]


class Answers(BaseModel):
    answers: list[handoff.Answer]


class Results(BaseModel):
    results: list[handoff.Result]


Key = Annotated[
    str,
    Path(
        min_length=1,
        max_length=resources.MAX_KEY,
        description="Your Resource key, as you registered it, case-sensitive.",
    ),
]
# The key being registered: only it takes the key rule, so a key registered before the rule
# is still read and deleted.
NewKey = Annotated[
    str,
    Path(
        min_length=1,
        max_length=resources.MAX_KEY,
        pattern=resources.ID_PATTERN,
        description=f"Your Resource key: 1 to {resources.MAX_KEY} ASCII letters, digits, `-` and"
        " `_`, case-sensitive; another is `400 INVALID_ARGUMENT`. Widening the characters later is"
        " additive, narrowing them is not. See Source API document §11.",
    ),
]
DocumentId = Annotated[str, Path(max_length=256, description="Your `document_id`.")]
DocumentUid = Annotated[
    str,
    Path(
        max_length=64,
        description="The platform's id of the document, as an answer or a projection's results"
        " give it.",
    ),
]
RevisionId = Annotated[
    str,
    Path(
        max_length=64,
        description="The id of one Canonical content of the document: the"
        " `X-Canonical-Revision-Id` of a current read, or the status's"
        " `canonical.canonical_revision_id`.",
    ),
]
BatchId = Annotated[
    str, Path(max_length=64, description="The `batch_id` the declaration answered.")
]
RequestId = Annotated[
    str,
    Path(max_length=64, description="A `request_id`, from finalize, a declaration or a `DELETE`."),
]
Reference = Annotated[
    str,
    Path(
        description="A file reference the content lists, such as a picture's `image`; it may"
        " hold `/` as it is or as `%2F`."
    ),
]
PageSize = Annotated[
    int, Query(ge=0, description="Entries per page, at most 1000; 0 or a larger value gives 1000.")
]
PageToken = Annotated[
    str | None,
    Query(description="The `next_page_token` of the previous page; leave it out for the first."),
]


def trace_id() -> str:
    """The trace id of the request being served; a handler records this one."""
    return _request.get()["trace_id"]


class RequestLog(logging.Filter):
    """Adds the trace_id of the request being served, and its x_request_id and pep when known, to
    each record logged while it is served, as the `correlation` extra JsonFormatter writes; and
    leaves the file path out of an upload's access line, and the reference out of a Source-facing
    artifact read's."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.__dict__["correlation"] = _request.get({}) | getattr(record, "correlation", {})
        # uvicorn's access line is (client, method, path, version, status); a file path stays out.
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            record.args = tuple(
                _FILE_PATH.sub(r"\1…", a) if i == 2 and isinstance(a, str) else a
                for i, a in enumerate(record.args)
            )
        return True


class Traced:
    """Gives each request its trace id and returns it in X-Trace-Id on every response."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        match = _TRACEPARENT.fullmatch(headers.get("traceparent", ""))
        valid = match and not (match[1] == "00" and match[3])
        # A version-4 UUID is 32 lowercase hex characters and never all zeros.
        request = {"trace_id": match[2] if match and valid else uuid.uuid4().hex}
        if request_id := headers.get("x-request-id"):
            request["x_request_id"] = request_id[:128]  # the caller's text, on every log line
        token, started = _request.set(request), False

        async def traced(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message).append("X-Trace-Id", request["trace_id"])
            await send(message)

        try:
            await self._app(scope, receive, traced)
        except Exception:
            if started:
                raise
            # Starlette would answer outside this middleware, without the trace id.
            log.exception("unhandled error")
            await PlainTextResponse("Internal Server Error", 500)(scope, receive, traced)
        finally:
            _request.reset(token)


class ServiceOnly:
    """Answers 401 to a call under one of `prefixes` that carries none of the registered service
    credentials `identities` maps to a service identity, before anything reads its body, and
    records the identity of the others on the request under `field`: `pep` for the PEPs under
    /authz/ and /read/, `pipeline` for the reporters under /report/ and /handoff/."""

    def __init__(
        self, app: ASGIApp, identities: Mapping[str, str], prefixes: tuple[str, ...], field: str
    ) -> None:
        self._app, self._identities, self._prefixes, self._field = app, identities, prefixes, field

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(self._prefixes):
            identity = self._identities.get(_bearer_digest(scope))
            if identity is None:
                log.warning("call without a registered %s credential from %s", self._field,
                            _peer(scope))  # fmt: skip
                rejected = _error(
                    401,
                    "UNAUTHENTICATED",
                    "A registered service credential is required.",
                    domain=_domain(scope["path"]),
                )
                await rejected(scope, receive, send)
                return
            _request.set(_request.get() | {self._field: identity})
        await self._app(scope, receive, send)


class Credentialed:
    """Answers 401 to a call under /v1/ that carries no registered credential, before anything
    reads its body, and records the Source or client and the credential_id of the others on the
    request."""

    def __init__(self, app: ASGIApp, credentials: Mapping[str, Credential]) -> None:
        self._app, self._credentials = app, credentials

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith(V1):
            await self._app(scope, receive, send)
            return
        credential = self._credentials.get(_bearer_digest(scope))
        if credential is None:
            log.warning("API call without a registered credential from %s", _peer(scope))
            rejected = _error(
                401, "UNAUTHENTICATED", "A registered credential is required.", domain=ADMISSION
            )
            await rejected(scope, receive, send)
            return
        caller = (
            {"source_id": credential.source_id}
            if isinstance(credential, SourceCredential)
            else {"client_id": credential.client_id}
        )
        _request.set(_request.get() | caller | {"credential_id": credential.credential_id})
        token = _credential.set(credential)
        try:
            await self._app(scope, receive, send)
        finally:
            _credential.reset(token)


class Counted:
    """Counts each call under /v1/, /read/, /report/ or /handoff/ that reached a route, by the
    route's name and status code."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith((V1, READ, REPORT, HANDOFF)):
            await self._app(scope, receive, send)
            return
        status = 500  # unless a response starts

        async def counted(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self._app(scope, receive, counted)
        finally:
            if route := scope.get("route"):  # the router sets it on this scope when it matches
                calls.labels(route.name, str(status)).inc()


def app(
    authorizer: Authorizer,
    peps: Mapping[str, str],
    credentials: Mapping[str, Credential],
    pool: AsyncConnectionPool[Any],
    intake: batches.Intake,
    pipelines: Mapping[str, reports.Pipeline] = MappingProxyType({}),
    restore: int = 0,
) -> FastAPI:
    """`peps` maps the SHA-256 hex digest of each registered PEP credential to the PEP's service
    identity, `credentials` that of each Source and client credential to it. A call under /authz/
    without a registered PEP credential, or under /v1/ without a registered credential, gets 401
    whatever else it carries; a body that is not the JSON the operation takes, sent as
    application/json, gets 400. On /authz/ a decision is 200, without the fields that do not
    apply, and no decision is 503. /healthz answers 200 to anyone without reading the database.

    Under /v1/ a Source reaches only the keys it registered; `pool` holds them. A key it did not
    register is 404, a credential without the scope an operation needs 403, and a client
    credential holds none. A batch is the Source's own too: another Source's is 404. So is a
    Document whose Canonical content a `read` credential reads (#472), and the Authorizer's deny
    of that read; a credential holding `read` but not `submit` also reads a Document's record and
    status, asking the Authorizer the same way (#492).

    Under /read/v1/ a registered PEP reads Canonical content and artifacts, and a Document's
    catalog fields and Source Metadata as they are now (#443).

    `pipelines` maps that of each reporter's service credential to its registration (#97); under
    /report/v1/ only those reach a route, and only the `canonical` one reports a request's
    status; every other one is a projection, named by its track (admission spec §7.4).
    Under /handoff/v1/ a projection's pipeline takes, confirms and reports its offers (#412,
    §7.4); canonical processing's is 403, and a token the platform did not sign for the calling
    projection fails the whole call with 400. Its team declares a Reset or a Redo and reads its
    summary there. While `restore`, KP_HANDOFF_DECLARATIONS's, is above the restore the database
    applied, every /handoff/v1/ call is 503."""
    traced = {"headers": {"X-Trace-Id": {"description": _TRACE, "schema": {"type": "string"}}}}
    error = traced | {"model": ErrorResponse}
    errors = error | {"description": "400 INVALID_ARGUMENT or 401 UNAUTHENTICATED"}
    unavailable = error | {"description": "UNAVAILABLE: no decision could be made"}
    # Both only name what a caller sends in the OpenAPI document; the middleware reads them.
    declared = [Depends(HTTPBearer(auto_error=False)), Depends(_traceparent)]
    # On every router but /read/v1/'s, whose reads answer it as a miss (§5.9), and on /healthz.
    guarded = [*declared, Depends(_refuse_unstorable)]
    authz = APIRouter(
        prefix="/authz/v1",
        tags=["Internal: authorization"],
        dependencies=guarded,
        responses={"200": traced, "4XX": errors, "503": unavailable},
    )

    @authz.post("/check", response_model=CheckResponse, response_model_exclude_none=True)
    async def check(body: CheckRequest) -> Decision | JSONResponse:
        return await _decide(
            "check",
            authorizer.check(
                body.subject, body.action, body.resource.id, actor=body.actor, trace_id=trace_id()
            ),
        )

    @authz.post("/list_resources", response_model=ResourcePage, response_model_exclude_none=True)
    async def list_resources(body: ListRequest) -> Decision | JSONResponse:
        return await _decide(
            "list_resources",
            authorizer.list_resources(
                body.subject, body.action, actor=body.actor, cursor=body.cursor, trace_id=trace_id()
            ),
        )

    v1 = APIRouter(
        prefix="/v1",
        dependencies=guarded,
        responses={
            "200": traced,
            "4XX": error
            | {
                "description": "Decide on `details[0].reason`: Source API document §10.2 lists each"
                " reason and what to do next."
            },
            "503": error
            | {
                "description": "Wait `Retry-After` seconds and repeat the call. See Source API"
                " document §10.2."
            },
        },
    )
    not_found = partial(  # a factory: a shared exception re-raised grows its traceback (#495)
        Refused,
        404,
        "NOT_FOUND",
        "RESOURCE_NOT_FOUND",
        "The Source registered no Resource with this key.",
    )

    @v1.put(
        "/resources/{key:path}",
        tags=[RESOURCES],
        summary="Register a Resource",
        response_model=Registered,
        response_model_exclude_none=True,
        responses={"201": traced | {"model": Registered, "description": "Registered now"}},
    )
    async def register_resource(
        key: NewKey, response: Response, body: Registration | None = None
    ) -> Registered:
        """Registers your Resource key: `201` the first time, `200` after, so you may call it
        before every submission. A document goes into a Resource you registered. Every document
        in one Resource has the same readers, and a key is never reused for a different set of
        readers. Needs `manage_relations`. See Source API document §5.1."""
        # authorization design §6.1, ADR-0013
        source = _source("manage_relations")
        async with pool.connection() as conn:
            resource, change_id = await resources.register(
                conn,
                tenant_id=source.tenant_id,
                source_id=source.source_id,
                key=key,
                name=body and body.name,
                credential_id=source.credential_id,
            )
        if change_id:
            response.status_code = 201
        return Registered(**resource.model_dump(), change_id=change_id)

    @v1.get(
        "/resources",
        tags=[RESOURCES],
        summary="List your Resources",
        response_model=ResourceList,
        response_model_exclude_none=True,
    )
    async def list_resources_of_source(
        page_size: PageSize = 0, page_token: PageToken = None
    ) -> ResourceList:
        """Lists your Resource keys, a page at a time. Needs `submit` or `manage_relations`. See
        Source API document §5.1."""
        source = _source("submit", "manage_relations")
        size = min(page_size or PAGE_SIZE, PAGE_SIZE)
        async with pool.connection() as conn:
            page = await resources.list_page(
                conn, source_id=source.source_id, after=page_token or None, limit=size + 1
            )
        more = len(page) > size
        return ResourceList(
            resources=page[:size], next_page_token=page[size - 1].key if more else ""
        )

    @v1.get(
        "/resources/{key:path}",
        tags=[RESOURCES],
        summary="Read a Resource",
        response_model=Resource,
        response_model_exclude_none=True,
    )
    async def get_resource(key: Key) -> Resource:
        """Reads one of your Resource keys; one you did not register is `404 RESOURCE_NOT_FOUND`.
        Needs `submit` or `manage_relations`. See Source API document §5.1."""
        # authorization design §6.1
        source = _source("submit", "manage_relations")
        async with pool.connection() as conn:
            if found := await resources.get(conn, source_id=source.source_id, key=key):
                return found
        raise not_found()

    @v1.delete(
        "/resources/{key:path}",
        tags=[RESOURCES],
        summary="Delete a Resource",
        status_code=204,
        response_class=Response,
    )
    async def delete_resource(key: Key) -> None:
        """Deletes one of your Resource keys: `204`, or `409 RESOURCE_NOT_EMPTY` while a document
        not yet deleted is in it. A repeated delete whose first `204` you missed is `404
        RESOURCE_NOT_FOUND`: treat it as deleted. Needs `manage_relations`. See Source API
        document §5.1."""
        # 409 RESOURCE_NOT_EMPTY while a Document without Source Deletion applied is bound
        source = _source("manage_relations")
        async with pool.connection() as conn:  # a key it did not register is 404, not a deny
            if not await resources.get(conn, source_id=source.source_id, key=key):
                raise not_found()
        decision = await authorizer.check(
            Ref(type="source", id=source.source_id),
            "manage",
            resources.resource_id(source.source_id, key),
            trace_id=trace_id(),
        )
        if decision.outcome == "unavailable":
            raise Refused(503, "UNAVAILABLE", "AUTHZ_UNAVAILABLE", "No decision could be made.")
        if decision.outcome == "deny":
            raise Refused(
                403, "PERMISSION_DENIED", "PERMISSION_DENIED", "The Source may not manage it."
            )
        async with pool.connection() as conn:
            outcome = await resources.delete(
                conn,
                tenant_id=source.tenant_id,
                source_id=source.source_id,
                key=key,
                credential_id=source.credential_id,
            )
        if outcome == "not_found":
            raise not_found()
        if outcome == "not_empty":
            raise Refused(
                409, "FAILED_PRECONDITION", "RESOURCE_NOT_EMPTY", "Documents are bound to it."
            )

    @v1.post(
        "/batches",
        tags=[SUBMITTING],
        summary="Declare a batch",
        status_code=201,
        responses={"201": traced | {"model": Declared, "description": "Declared"}},
    )
    async def declare(
        body: Declaration,
        request: Request,
        idempotency_key: Annotated[
            str | None,
            Header(
                max_length=255,
                description="Optional, up to 255 characters, such as a UUID. Repeat the same key"
                " and body when a declaration times out: within 24 hours a repeat answers the"
                " first call's status code and body (except a `429` or `503`, which is not kept,"
                " so the repeat is a new try), but its trace id is this call's own. For one"
                " trace id on both, send a `traceparent` with the same trace id on the first call"
                " and on the repeat. See Source API document §5.2.",
            ),
        ] = None,
    ) -> JSONResponse:
        """Declares versions, one item each (the body's `items` says how many), with each file's
        SHA-256 and size but not its bytes; the answer says, per item, which files to upload.
        Then upload them and finalize. Send an `Idempotency-Key`, and repeat the same key and body
        when a declaration times out. Needs `submit`. See Source API document §5.2."""
        # admission spec §5.1, §6.1
        status, answer = await batches.declare(
            pool,
            authorizer,
            intake,
            _caller(),
            body.items,
            idempotency_key,
            intake.public_url or str(request.base_url),
        )
        return _answer(status, answer)

    @v1.post(
        "/batches/{batch_id}/finalize",
        tags=[SUBMITTING],
        summary="Finalize a batch",
        status_code=202,
        responses={"202": traced | {"model": BatchView, "description": "Finalized"}},
    )
    async def finalize(batch_id: BatchId) -> JSONResponse:
        """Call it once every upload has answered `204`. It accepts the whole batch at once and
        answers the batch: an item whose `status` is neither `unchanged` nor `rejected` is
        accepted, with a `request_id` to follow. A repeat answers the batch as it is now, so
        repeat it when a `202` was lost. Needs `submit`. See Source API document §5.4."""
        # admission spec §5.3, §6.2; repeating it returns the batch
        return _answer(*await batches.finalize(pool, authorizer, intake, _caller(), batch_id))

    @v1.put(
        "/batches/{batch_id}/items/{index}/files/{path:path}",
        tags=[SUBMITTING],
        summary="Upload a file",
        status_code=204,
        response_class=Response,
        responses={"204": traced | {"description": "Stored"}},
        # Described only: a declared Header() would answer before receive's 411 does.
        openapi_extra={
            "requestBody": {
                "required": True,
                "description": "The file's bytes, the whole file in one request",
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            },
            "parameters": [
                {
                    "name": "Content-Length",
                    "in": "header",
                    "required": True,
                    "description": "The declared size; without it, 411 LENGTH_REQUIRED",
                    "schema": {"type": "integer", "minimum": 0},
                }
            ],
        },
    )
    async def upload_file(
        batch_id: BatchId,
        index: Annotated[int, Path(description="The item's `index` in the declaration.")],
        path: Annotated[
            str,
            Path(
                description="The file's declared `path`, URL-encoded: send to the upload `url`"
                " exactly as the declaration gave it."
            ),
        ],
        request: Request,
    ) -> Response:
        """Sends one file of an item's `uploads` to its `url`, exactly as the declaration gave
        it: the file's raw bytes, the whole file in one request, with a `Content-Length` equal to
        the declared `size`. `204` means the file is stored; a repeat of the same file is `204`
        again. Needs `submit`. See Source API document §5.3."""
        # admission spec §5.2: stages one declared file
        try:
            await uploads.receive(
                pool,
                intake.store,
                _caller(),
                batch_id,
                index,
                path,
                request.headers.get("content-length"),
                request.stream(),
            )
        except ClientDisconnect:
            log.warning("upload interrupted", extra={"correlation": {"batch_id": batch_id}})
            return Response(status_code=499)  # never sent; counted as the interrupted upload
        return Response(status_code=204)

    @v1.get(
        "/batches/{batch_id}", tags=[SUBMITTING], summary="Read a batch", response_model=BatchView
    )
    async def get_batch(batch_id: BatchId) -> JSONResponse:
        """The batch and each item's outcome: `declared` before finalize, then the outcome, an
        accepted item showing its request's state. Not needed for one document. Needs `submit`.
        See Source API document §5.4."""
        # admission spec §5.4
        return JSONResponse(await batches.view(pool, _caller(), batch_id))

    @v1.get(
        "/requests/{request_id}",
        tags=[REQUESTS],
        summary="Read a request",
        response_model=RequestView,
    )
    async def get_request(request_id: RequestId) -> JSONResponse:
        """The platform's work on one accepted version or one deletion: poll it until `state` is
        `succeeded`, `failed` or `cancelled`. Another Source's request is `404`, and so is a
        request 30 days after it became final. Needs `submit`. See Source API document §6."""
        # admission spec §5.5; 404 for another Source's, or 30 days after it is shown final
        # Not validated: a workflow's error block may carry fields RequestView does not name.
        source = _source("submit")
        async with pool.connection() as conn:
            found = await status.request(
                conn, source.tenant_id, source.source_id, request_id, by_track.get("canonical")
            )
        if found is None:
            raise Refused(404, "NOT_FOUND", "NOT_FOUND", "The Source has no such request.")
        return JSONResponse(found)

    by_track = {p.track: p for p in pipelines.values()}
    for track in by_track.keys() - {"canonical"}:  # at 0, so a first one shows as an increase
        handoff.stops_made.labels(track)
        handoff.offers_keep_ended.labels(track)

    async def document_caller(document_id: str) -> tuple[SourceCredential, str | None]:
        """The caller of a Document's record or status (§5.6), and the document_uid the
        Authorizer allowed it to read. A `submit` credential is not asked about (None), since the
        Source manages what it submitted; one holding only `read` is, as a content read is (#492).
        """
        source = _source("submit", "read")
        if "submit" in source.scopes:
            return source, None
        try:
            found = await content.readable(pool, authorizer, source.tenant_id, source.source_id,
                                           trace_id(), document_id=document_id)  # fmt: skip
        except Refused as refused:
            if refused.reason != "DOCUMENT_NOT_FOUND":
                raise
            raise _no_such_document() from None  # this route's own "no such document"
        return source, found["document_uid"]

    def shown(found: dict[str, Any] | None, allowed: str | None) -> dict[str, Any]:
        """`found`, unless it is another generation than the decision covered: one created
        between the two reads is in a Resource nobody asked about."""
        if found is None or allowed not in (None, found["document_uid"]):
            raise _no_such_document()
        return found

    @v1.get(
        "/documents/{document_id}",
        tags=[DOCUMENTS],
        summary="Read a document's record",
        response_model=DocumentRecord,
    )
    async def get_document(document_id: DocumentId) -> dict[str, Any]:
        """What you submitted, as it is now, and one word for its readiness. The `document_id`
        names the current document, else the one deleted last while it is visible; one your
        Source never used is `404`. Needs `submit` or `read`. See Source API document §7."""
        # admission spec §5.6: its current generation, else the one deleted last
        source, allowed = await document_caller(document_id)
        async with pool.connection() as conn:
            found = await status.record(conn, source.tenant_id, source.source_id, document_id)
        return shown(found, allowed)

    @v1.get(
        "/documents/{document_id}/status",
        tags=[DOCUMENTS],
        summary="Read a document's status",
        response_model=DocumentStatus,
    )
    async def get_document_status(
        document_id: DocumentId,
    ) -> JSONResponse:
        """What can be used now (`canonical`, `serving`), how far the latest submission got
        (`latest`), and the deletion (`deletion`), of the document the record answers for. Needs
        `submit` or `read`. See Source API document §7."""
        # admission spec §5.6: the generation get_document answers for
        # Not validated: `latest.error` is a workflow's error block, which may carry more fields.
        source, allowed = await document_caller(document_id)
        async with pool.connection() as conn:
            found = await status.document_status(
                conn, source.tenant_id, source.source_id, document_id, by_track.get("canonical")
            )
        return JSONResponse(shown(found, allowed))

    @v1.delete(
        "/documents/{document_id}",
        tags=[DOCUMENTS],
        summary="Delete a document",
        status_code=202,
        response_model=DeleteAccepted,
    )
    async def delete_document(document_id: DocumentId) -> JSONResponse:
        """Records the deletion, which cannot be undone, and answers its request: the document is
        then `deleting`, its `title`, `source_url` and `metadata` are cleared, its Canonical
        content can no longer be read, and its requests not yet final show `cancelled`. A
        repeated call answers the same request in its state then. Needs `submit`. See Source API
        document §8."""
        # admission spec §5.8, §8: the same request while no later generation exists
        source = _source("submit")
        async with pool.connection() as conn:
            found = await deletion.delete(
                conn,
                tenant_id=source.tenant_id,
                source_id=source.source_id,
                document_id=document_id,
                trace_id=trace_id(),
            )
        if found is None:
            raise _no_such_document()
        return JSONResponse(found, status_code=202)

    @v1.get(
        "/documents", tags=[DOCUMENTS], summary="List your documents", response_model=DocumentList
    )
    async def list_documents_of_source(
        resource_id: Annotated[
            str | None, Query(description="Only the documents in the Resource with this key.")
        ] = None,
        readiness: Annotated[str | None, Query(description=READINESS)] = None,
        projection: Annotated[
            str | None, Query(description="Only the documents this projection serves.")
        ] = None,
        needs_source_action: Annotated[
            bool | None,
            Query(
                description="`true`: only the documents that need you; `false`: only the others."
            ),
        ] = None,
        page_size: PageSize = 0,
        page_token: PageToken = None,
    ) -> JSONResponse:
        """Your documents, ordered by `document_id`, deleted ones within 30 days included. The
        filters apply after a page is read, so a page may hold fewer entries than `page_size`,
        even none, with more to follow: read until `next_page_token` is empty. Needs `submit`.
        See Source API document §7."""
        # admission spec §5.7, AIP-158 pages; `projection` keeps those whose serving lists it
        wanted = None if readiness is None else readiness.split(",")
        if wanted is not None and not set(wanted) <= set(get_args(status.Readiness)):
            raise _invalid(f"readiness: one or more of {', '.join(get_args(status.Readiness))}")
        source = _source("submit")
        async with pool.connection() as conn:
            try:
                entries, token = await status.documents(
                    conn,
                    source.tenant_id,
                    source.source_id,
                    page_size=min(page_size or PAGE_SIZE, PAGE_SIZE),
                    page_token=page_token,
                    resource_id=resource_id
                    and resources.resource_id(source.source_id, resource_id),
                    readiness=wanted,
                    projection=projection,
                    needs_source_action=needs_source_action,
                    canonical=by_track.get("canonical"),
                )
            except status.PageTokenError:
                raise _invalid("page_token: not a token this list returned") from None
        # Not validated against DocumentList, for get_document_status's reason.
        return JSONResponse({"documents": entries, "next_page_token": token})

    async def canonical(
        crv: str | None = None, reference: str | None = None, **names: str
    ) -> StreamingResponse:
        """A Source-facing read (#472, admission spec §5.9) of the Source's own Document that
        `names` names by document_id or document_uid: its content, or the artifact `reference`,
        of the revision `crv`, else of its current one."""
        source = _source("read")
        document = await content.readable(
            pool, authorizer, source.tenant_id, source.source_id, trace_id(), **names
        )
        uid, headers = document["document_uid"], {}
        if "document_id" in names:
            headers["X-Document-Uid"] = uid
        if crv is None:
            crv = headers["X-Canonical-Revision-Id"] = content.current(document)
        if reference is None:
            return _stream(await content.read_content(pool, intake.store, uid, crv), headers)
        headers["X-Content-Type-Options"] = "nosniff"  # a backend may pass it on to a browser
        artifact = await content.read_artifact(pool, intake.store, uid, crv, reference)
        return _stream(artifact, headers)

    current_headers = {
        "X-Canonical-Revision-Id": "The id of the content read: keep it, the only way to name"
        " that content once a later version replaces it."
    }
    by_id_headers = current_headers | {
        "X-Document-Uid": "The `document_uid` of the document this `document_id` names now."
    }
    nosniff_header = {"X-Content-Type-Options": "`nosniff`: keep it when you pass the file on."}
    gone = error | {"description": "DOCUMENT_DELETED, or CONTENT_NOT_RETAINED once erased"}
    unavailable_read = error | {
        "description": "AUTHZ_UNAVAILABLE, STORAGE_UNAVAILABLE or UNAVAILABLE: wait `Retry-After`"
        " seconds and repeat the call. CONTENT_MISSING: storage lost this content version or a"
        " file of it; a retry does not help: delete the document and send it again."
    }

    def read_route(
        media_type: str, description: str, headers: dict[str, str], missing: str
    ) -> dict[str, Any]:
        return {
            "response_class": StreamingResponse,
            "responses": {
                "200": _served(media_type, description, headers),
                "404": error | {"description": f"DOCUMENT_NOT_FOUND, {missing}"},
                "410": gone,
                "503": unavailable_read,
            },
        }

    as_stored = "The Canonical content, as stored."
    a_file = "The file, with the `media_type` the content lists."
    no_current = "or CANONICAL_NOT_READY"
    no_artifact = "CANONICAL_NOT_READY or ARTIFACT_NOT_FOUND"

    @v1.get(
        "/documents/{document_id}/canonical",
        tags=[CONTENT],
        summary="Read a document's content",
        **read_route("application/json", as_stored, by_id_headers, no_current),
    )
    async def get_document_canonical(document_id: DocumentId) -> StreamingResponse:
        """The current Canonical content, as JSON, of the document this `document_id` names. Read
        it once the status's `canonical.state` is `ready` or `stale`; before, it is `404
        CANONICAL_NOT_READY`. Keep the answer's `X-Canonical-Revision-Id`. Needs `read`. See
        Source API document §9."""
        # admission spec §5.9
        return await canonical(document_id=document_id)

    @v1.get(
        "/documents/{document_id}/canonical/artifacts/{reference:path}",
        tags=[CONTENT],
        summary="Read a file of a document's content",
        **read_route(
            "application/octet-stream", a_file, by_id_headers | nosniff_header, no_artifact
        ),
    )
    async def get_document_artifact(
        document_id: DocumentId, reference: Reference
    ) -> StreamingResponse:
        """A file the current content lists, such as a page image, by the reference the content
        gives. Needs `read`. See Source API document §9."""
        # admission spec §5.9: an artifact the current revision's manifest lists
        return await canonical(reference=reference, document_id=document_id)

    @v1.get(
        "/canonical/{document_uid}",
        tags=[CONTENT],
        summary="Read content by document_uid",
        **read_route("application/json", as_stored, current_headers, no_current),
    )
    async def get_canonical(document_uid: DocumentUid) -> StreamingResponse:
        """The current Canonical content of the document with this `document_uid`, such as one a
        projection's results name. Needs `read`. See Source API document §9."""
        # admission spec §5.9
        return await canonical(document_uid=document_uid)

    @v1.get(
        "/canonical/{document_uid}/artifacts/{reference:path}",
        tags=[CONTENT],
        summary="Read a file by document_uid",
        **read_route(
            "application/octet-stream",
            a_file,
            current_headers | nosniff_header,
            no_artifact,
        ),
    )
    async def get_canonical_artifact(
        document_uid: DocumentUid, reference: Reference
    ) -> StreamingResponse:
        """A file the current content of this document lists. Needs `read`. See Source API
        document §9."""
        # admission spec §5.9: an artifact the current revision's manifest lists
        return await canonical(reference=reference, document_uid=document_uid)

    @v1.get(
        "/canonical/{document_uid}/revisions/{canonical_revision_id}",
        tags=[CONTENT],
        summary="Read one exact content",
        **read_route("application/json", as_stored, {}, "or REVISION_NOT_FOUND"),
    )
    async def get_canonical_revision(
        document_uid: DocumentUid, canonical_revision_id: RevisionId
    ) -> StreamingResponse:
        """That exact Canonical content, current or not. To read a content and its files
        consistently while a new version may arrive, read the current content once, then its
        files by this exact content's id. Needs `read`. See Source API document §9."""
        # admission spec §5.9: one Canonical Revision, current or not
        return await canonical(canonical_revision_id, document_uid=document_uid)

    @v1.get(
        "/canonical/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference:path}",
        tags=[CONTENT], summary="Read a file of one exact content",
        **read_route("application/octet-stream", a_file, nosniff_header,
                "REVISION_NOT_FOUND or ARTIFACT_NOT_FOUND"),
    )  # fmt: skip
    async def get_canonical_revision_artifact(
        document_uid: DocumentUid, canonical_revision_id: RevisionId, reference: Reference
    ) -> StreamingResponse:
        """A file that exact content lists. Needs `read`. See Source API document §9."""
        # admission spec §5.9: an artifact the revision's manifest lists
        return await canonical(canonical_revision_id, reference, document_uid=document_uid)

    report = APIRouter(
        prefix="/report/v1",
        tags=["Internal: status reports"],
        dependencies=guarded,
        responses={
            "200": traced | {"description": "A repeat of the last report: nothing changed"},
            "4XX": error | {"description": "400, 401, 403 or 404"},
            "409": traced
            | {"model": reports.Position, "description": "Out of order: the position"},
            "503": error | {"description": "ATTEMPT_NOT_RECORDED or UNAVAILABLE: retry"},
        },
    )
    pipeline_of = {p.pipeline_id: p for p in pipelines.values()}

    @report.post("/requests/{request_id}/status-reports", status_code=202)
    async def report_status(
        request_id: Annotated[str, Path(max_length=64)], body: reports.Report
    ) -> Response:
        """Takes canonical processing's status report of the request's current attempt: its
        stage, its progress and, at the end, its outcome. A Source sees the latest report as the
        request's `details` (Source API document §6.1), and a failure as its `error` (Source API
        document §6.2)."""
        # admission spec §7.3
        pipeline = pipeline_of[_request.get()["pipeline"]]
        if pipeline.track != "canonical":
            raise Refused(
                403, "PERMISSION_DENIED", "PERMISSION_DENIED", "Only canonical processing reports."
            )
        if body.request_id != request_id:
            raise _invalid("request_id: not the request of the path")
        if request_id.startswith(adoption.CHECK_PREFIX):
            return Response(status_code=202)  # an adoption gate's test workflow (#261)
        async with pool.connection() as conn:
            taken = await reports.take(conn, pipeline, body)
        match taken.result:
            case "recorded":
                return Response(status_code=202)
            case "repeated":
                return Response(status_code=200)
            case "not_found":
                raise Refused(404, "NOT_FOUND", "NOT_FOUND", "No such process request.")
            case "bad_stage":
                raise _invalid("stage: not a stage the pipeline registered")
            case "no_attempt":
                raise Refused(
                    503, "UNAVAILABLE", "ATTEMPT_NOT_RECORDED", "The attempt is not recorded yet."
                )
        assert taken.position
        return JSONResponse(taken.position.model_dump(), 409)

    def calling_pipeline() -> reports.Pipeline:
        """The calling projection's registration (admission spec §7.4)."""
        pipeline = pipeline_of[_request.get()["pipeline"]]
        if pipeline.track == "canonical":
            raise Refused(
                403, "PERMISSION_DENIED", "PERMISSION_DENIED", "Only projections take offers."
            )
        return pipeline

    async def restored() -> None:
        """503 while the declared restore of the platform's database is not applied (§7.4)."""
        async with pool.connection() as conn:
            if await handoff_declare.restore_pending(conn, restore):
                raise Refused(
                    503, "UNAVAILABLE", "UNAVAILABLE", "A declared restore is not applied yet."
                )

    handing_off = APIRouter(
        prefix="/handoff/v1",
        tags=["Internal: projection handoff"],
        # After the U+0000 check (§4): the caller before its body, so canonical processing gets 403.
        dependencies=[*guarded, Depends(calling_pipeline), Depends(restored)],
        responses={
            "4XX": error | {"description": "400, 401 or 403"},
            "503": error | {"description": "UNAVAILABLE: retry"},
        },
    )

    @handing_off.post("/offers", name="take", response_model=Offers)
    async def take_offers(
        body: TakeBody,
        pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)],
    ) -> JSONResponse:
        """At most `limit` owed records, only removals with `removals_only`, each offered to this
        caller. The SDK's `Handoff.take`: see the projection owner guide
        (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §7.4 Offers
        async with pool.connection() as conn:
            offers = await handoff.take(
                conn, pipeline, body.limit, datetime.now(UTC), body.removals_only
            )
        return JSONResponse({"offers": [o.model_dump() for o in offers]})

    @handing_off.post("/progress", name="working", response_model=Results)
    async def report_progress(
        body: WorkingBody,
        pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)],
    ) -> JSONResponse:
        """Still working: each current offer waits again. The SDK's `Handoff.working`: see the
        projection owner guide (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §7.4 Still working
        async with pool.connection() as conn:
            results = await handoff.working(conn, pipeline, body.items, datetime.now(UTC))
        return JSONResponse({"results": [r.model_dump(exclude_none=True) for r in results]})

    @handing_off.post("/confirmations", name="confirm", response_model=Answers)
    async def confirm_writes(
        body: ConfirmBody,
        pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)],
    ) -> JSONResponse:
        """Before each store write: write, done or discard per token. The SDK's
        `Handoff.confirm`: see the projection owner guide
        (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §7.4 Confirmations
        async with pool.connection() as conn:
            answers = await handoff.confirm(conn, pipeline, body.tokens, datetime.now(UTC))
        return JSONResponse({"answers": [a.model_dump(exclude_none=True) for a in answers]})

    @handing_off.post("/reports", name="report", response_model=Results)
    async def report_outcomes(
        body: ReportBody,
        pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)],
    ) -> JSONResponse:
        """done, skipped or failed per token. The SDK's `Handoff.done`, `skipped` and `failed`:
        see the projection owner guide (docs/design/knowledge-platform-projection-owner-guide.md).
        """
        # admission spec §7.4 Reports
        async with pool.connection() as conn:
            results, recompute = await handoff.report(conn, pipeline, body.items, datetime.now(UTC))
            # shortcut: up to 1000 Documents recomputed inside the call, one transaction each
            # (about 1-3 s); move them to a queue when #99 measures a report near its timeout.
            await status.refresh(conn, recompute)
        return JSONResponse({"results": [r.model_dump(exclude_none=True) for r in results]})

    @handing_off.post("/resets", name="declare_reset", response_model=handoff_declare.Applied)
    async def declare_reset(
        body: DeclarationBody, pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)]
    ) -> handoff_declare.Applied:
        """A Reset of the projection; a lower number is 409. The SDK's `Handoff.declare_reset`:
        see the projection owner guide (docs/design/knowledge-platform-projection-owner-guide.md).
        """
        # admission spec §7.4 Declarations
        async with pool.connection() as conn:
            return await handoff_declare.reset(conn, pipeline.track, body.number, datetime.now(UTC))

    @handing_off.post("/redos", name="declare_redo", response_model=handoff_declare.Applied)
    async def declare_redo(
        body: DeclarationBody, pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)]
    ) -> handoff_declare.Applied:
        """A Redo of the projection; a lower number is 409. The SDK's `Handoff.declare_redo`: see
        the projection owner guide (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §7.4 Declarations
        async with pool.connection() as conn:
            return await handoff_declare.redo(conn, pipeline.track, body.number, datetime.now(UTC))

    @handing_off.get("/summary", name="get_summary", response_model=handoff_declare.Summary)
    async def get_summary(
        pipeline: Annotated[reports.Pipeline, Depends(calling_pipeline)],
    ) -> handoff_declare.Summary:
        """What the projection is owed, raising, pending and declared; changes nothing. The SDK's
        `Handoff.get_summary`: see the projection owner guide
        (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §7.4
        async with pool.connection() as conn:
            return await handoff_declare.summary(conn, pipeline, datetime.now(UTC))

    read = APIRouter(
        prefix="/read/v1",
        tags=["Internal: projection reads"],
        dependencies=declared,
        responses={
            "200": traced,
            "4XX": error | {"description": "400, 401, 404 or 410"},
            "503": error
            | {
                "description": "STORAGE_UNAVAILABLE or UNAVAILABLE: retry;"
                " CONTENT_MISSING: storage lost the object, no retry repairs it"
            },
        },
    )

    @read.get(
        "/documents/{document_uid}/revisions/{canonical_revision_id}",
        response_class=StreamingResponse,
        responses={
            "200": _served("application/json", "The content object, as accepted"),
            "404": error | {"description": "REVISION_NOT_FOUND"},
            "410": gone,
        },
    )
    async def read_content(document_uid: str, canonical_revision_id: str) -> StreamingResponse:
        """The Canonical Revision's content object, current or not. The SDK's `Handoff.content`:
        see the projection owner guide (docs/design/knowledge-platform-projection-owner-guide.md)
        for reading it."""
        # admission spec §5.9
        return _stream(
            await content.read_content(pool, intake.store, document_uid, canonical_revision_id)
        )

    @read.get(
        "/documents/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference:path}",
        response_class=StreamingResponse,
        responses={
            "200": _served("application/octet-stream", "The artifact"),
            "404": error | {"description": "REVISION_NOT_FOUND or ARTIFACT_NOT_FOUND"},
            "410": gone,
        },
    )
    async def read_artifact(
        document_uid: str, canonical_revision_id: str, reference: str
    ) -> StreamingResponse:
        """One artifact the revision's manifest lists, with the manifest's media type. The SDK's
        `Handoff.artifact`: see the projection owner guide
        (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §5.9
        return _stream(
            await content.read_artifact(
                pool, intake.store, document_uid, canonical_revision_id, reference
            )
        )

    @read.get(
        "/documents/{document_uid}",
        response_model=DocumentFields,
        responses={
            "404": error | {"description": "DOCUMENT_NOT_FOUND"},
            "410": error | {"description": "DOCUMENT_DELETED"},
        },
    )
    async def read_document(document_uid: str) -> dict[str, Any]:
        """The Document's `title`, `source_url` and Source Metadata as they are now. The SDK's
        `Handoff.document_fields`: see the projection owner guide
        (docs/design/knowledge-platform-projection-owner-guide.md)."""
        # admission spec §5.9, #443
        return await content.read_document(pool, document_uid)

    # /docs (Swagger UI) and /redoc load their scripts from FastAPI's default CDN (2026-12-09).
    api = FastAPI(title="Knowledge Platform API", version="1", openapi_tags=TAGS)
    for route in v1.routes:  # the router's traced 200 is only the 200 routes' answer
        if isinstance(route, APIRoute) and route.status_code not in (None, 200):
            route.responses.pop("200", None)
    api.include_router(authz)
    api.include_router(v1)
    api.include_router(read)
    api.include_router(report)
    api.include_router(handing_off)
    api.add_middleware(Counted)
    api.add_middleware(Credentialed, credentials=credentials)
    api.add_middleware(ServiceOnly, identities=peps, prefixes=("/authz/", READ), field="pep")
    reporters = {credential: p.pipeline_id for credential, p in pipelines.items()}
    api.add_middleware(
        ServiceOnly, identities=reporters, prefixes=(REPORT, HANDOFF), field="pipeline"
    )
    api.add_middleware(Traced)  # added last, so it runs first: a 401 carries the trace id too

    @api.get("/healthz", tags=["Internal: health"], dependencies=[Depends(_refuse_unstorable)])
    async def healthz() -> Response:
        return Response()

    @api.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        first = error.errors()[0]
        where = ".".join(map(str, first["loc"]))
        message = f"{where}: {first['msg']}"
        return _error(400, "INVALID_ARGUMENT", message, domain=_domain(request.url.path))

    @api.exception_handler(HTTPException)
    async def unreadable(request: Request, error: HTTPException) -> Response:
        if error.status_code == 400:  # FastAPI could not decode the body
            return _error(
                400, "INVALID_ARGUMENT", str(error.detail), domain=_domain(request.url.path)
            )
        return await http_exception_handler(request, error)

    @api.exception_handler(Refused)
    async def refused(request: Request, error: Refused) -> JSONResponse:
        return _error(
            error.code,
            error.status,
            error.message,
            error.reason,
            ADMISSION,
            error.metadata,
            error.retry_after,
            error.items,
        )

    @api.exception_handler(psycopg.OperationalError)  # PoolTimeout included
    async def database_down(request: Request, error: psycopg.OperationalError) -> JSONResponse:
        log.warning("database unavailable", extra={"correlation": {"error": type(error).__name__}})
        message = "The database is unavailable."
        return _error(503, "UNAVAILABLE", message, domain=_domain(request.url.path))

    return api


async def _traceparent(
    traceparent: Annotated[
        str | None,
        Header(
            description="Optional W3C Trace Context. The platform then uses its trace id and"
            " answers it in `X-Trace-Id`; one that is not valid is ignored. See Source API"
            " document §6.5."
        ),
    ] = None,
) -> None:
    pass


async def _refuse_unstorable(request: Request) -> None:
    """400 for a path or query parameter, declared or not, whose value PostgreSQL cannot store,
    before the route's other checks, as for a parameter over its length limit (#458, admission
    spec §4); a query parameter's name is repeated only when it is a short identifier."""
    # Raised as FastAPI's own 400 is, so each prefix answers it with its own domain.
    for name, value in request.path_params.items():
        if isinstance(value, str) and not batches.storable(value):
            raise RequestValidationError([{"loc": ("path", name), "msg": "holds U+0000"}])
    for name, value in request.query_params.multi_items():
        if not batches.storable(value):
            shown = _QUERY_NAME.fullmatch(name)
            loc, msg = (("query", name), "holds") if shown else (("query",), "a parameter holds")
            raise RequestValidationError([{"loc": loc, "msg": f"{msg} U+0000"}])


async def _decide(operation: Operation, decision: Awaitable[Decision]) -> Decision | JSONResponse:
    start = time.monotonic()
    made = await decision
    decision_duration.labels(operation).observe(time.monotonic() - start)
    decisions.labels(operation, made.outcome, _request.get()["pep"]).inc()
    if made.outcome == "unavailable":
        return _error(503, "UNAVAILABLE", "No decision could be made.")
    return made


def source_openapi() -> dict[str, Any]:
    """The OpenAPI document of the /v1/ routes alone, with the schemas they reach: what a
    Source is given (docs/api/openapi-v1.json, written by scripts/openapi-v1). Building the
    document opens no connection."""
    unopened = AsyncConnectionPool("host=127.0.0.1 port=9", open=False)
    intake = batches.Intake(FakeObjectStore())
    document = app(AllowAll(unopened), {}, {}, unopened, intake).openapi()
    document["info"]["title"] = "Knowledge Platform Source API"
    document["paths"] = {p: item for p, item in document["paths"].items() if p.startswith(V1)}
    used = {t for item in document["paths"].values() for op in item.values() for t in op["tags"]}
    document["tags"] = [tag for tag in document["tags"] if tag["name"] in used]
    schemas, reached, pending = document["components"]["schemas"], {}, [document["paths"]]
    while pending:
        text = json.dumps(pending.pop())
        for name in re.findall(r'"#/components/schemas/([^"]+)"', text):
            if name not in reached:
                reached[name] = schemas[name]
                pending.append(schemas[name])
    document["components"]["schemas"] = dict(sorted(reached.items()))
    return document


def _source(*scopes: CredentialScope) -> SourceCredential:
    """The caller's credential, when it is a Source's that holds one of `scopes`."""
    credential = _credential.get()
    if isinstance(credential, SourceCredential) and credential.scopes & set(scopes):
        return credential
    needed = " or ".join(scopes)
    raise Refused(403, "PERMISSION_DENIED", "PERMISSION_DENIED", f"The credential needs {needed}.")


def _no_such_document() -> Refused:
    # A new one per call: a raised instance keeps every traceback it was raised with.
    return Refused(404, "NOT_FOUND", "NOT_FOUND", "The Source has no such document.")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _bearer_digest(scope: Scope) -> str:
    """The digest of the request's bearer token; empty without one. An empty token is none: the
    digest of an empty credential, registered by mistake, must open nothing (#587)."""
    scheme, _, token = Headers(scope=scope).get("authorization", "").partition(" ")
    return _digest(token) if scheme.lower() == "bearer" and token else ""


def _peer(scope: Scope) -> str | None:
    return scope["client"][0] if scope.get("client") else None


def _domain(path: str) -> str:
    return AUTHZ if path.startswith("/authz/") else ADMISSION


def _invalid(message: str) -> Refused:
    return Refused(400, "INVALID_ARGUMENT", "INVALID_ARGUMENT", message)


def _error(
    code: int,
    status: ErrorStatus,
    message: str,
    reason: str | None = None,
    domain: str = AUTHZ,
    metadata: dict[str, str] | None = None,
    retry_after: int | None = None,
    items: list[dict[str, Any]] | None = None,
) -> JSONResponse:
    details = [ErrorInfo(reason=reason or status, domain=domain, metadata=metadata)]
    # Every /v1/ and /read/v1/ 429 and 503 says when to retry (admission spec §5.1).
    if code == 503 and domain == ADMISSION:
        retry_after = retry_after or RETRY_AFTER_S
    retry = {"Retry-After": str(retry_after)} if retry_after else None
    body = ErrorResponse(
        error=ErrorBody(code=code, status=status, message=message, details=details),
        trace_id=trace_id(),
        items=items,
    )
    return JSONResponse(
        body.model_dump(by_alias=True, exclude_none=True), status_code=code, headers=retry
    )


_TIME = TypeAdapter(datetime)


def _stream(
    served: content.Served, extra: Mapping[str, str] = MappingProxyType({})
) -> StreamingResponse:
    """The served bytes, with the recorded size and digest, which the reader checks, and `extra`."""
    headers = {
        **extra,
        "Content-Length": str(served.size),
        "X-Content-SHA256": served.sha256,
        "X-Source-Revision-Created-At": _TIME.dump_python(
            served.source_revision_created_at, mode="json"
        ),
    }
    return StreamingResponse(served.body, media_type=served.media_type, headers=headers)


_TRACE = "The call's trace id, also an error body's `trace_id`: log it."


def _served(
    media_type: str, description: str, extra: Mapping[str, str] = MappingProxyType({})
) -> dict[str, Any]:
    """A 200 of `_stream` in the OpenAPI document; `extra` maps each further header to what it
    holds."""
    text = {"schema": {"type": "string"}}
    return {
        "description": description,
        "content": {media_type: {"schema": {"type": "string", "format": "binary"}}},
        "headers": {
            "X-Trace-Id": text | {"description": _TRACE},
            "X-Content-SHA256": text
            | {"description": "The recorded SHA-256 of the body, in lowercase hex: check it."},
            "X-Source-Revision-Created-At": text
            | {
                "description": "When finalize first accepted the files this content was made of"
                " (RFC 3339)."
            },
        }
        | {name: text | {"description": held} for name, held in extra.items()},
    }


def _caller() -> batches.Caller:
    source = _source("submit")
    return batches.Caller(source.tenant_id, source.source_id, trace_id())


def _answer(status: int, body: dict[str, Any]) -> JSONResponse:
    """A 2XX as it is; ALL_ITEMS_REJECTED as an AIP-193 error that lists every item."""
    if status >= 400:
        raise Refused(
            status, "FAILED_PRECONDITION", body["reason"], body["message"], items=body["items"]
        )
    return JSONResponse(body, status_code=status)
