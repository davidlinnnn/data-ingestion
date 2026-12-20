"""Batches: declaration, finalization, the batch's status and its expiry (admission spec §5.1,
§5.3, §5.4, §6, §11; #96).

Placement checks and storage are asked before a transaction takes its connection, so a
declaration or finalization never holds a locked row while it waits on either. Finalization and
re-declaration lock the document row (§3); a document created at finalization is guarded by the
`document_live_id` index instead.
"""

import asyncio
import hashlib
import json
import math
import re
import string
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import cached_property
from typing import Annotated, Any, Literal
from urllib.parse import quote

import psycopg
from prometheus_client import Counter
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from kp_admission import adoption, shown
from kp_admission.authz import Authorizer, Decision, Ref
from kp_admission.errors import Refused
from kp_admission.requests import create_process_request
from kp_admission.resources import resource_id
from kp_admission.status import NEWEST, refresh
from kp_admission.storage import ObjectStore, StorageUnavailable, source_key

MAX_ITEMS = 50  # per declaration (§11, provisional)
MAX_FILES = 1000  # per item, main and attachments (§11, provisional)
MAX_FILE_LIST_SIZE = 1_000_000  # bytes of an item's files as §11 measures them (provisional)
QUOTA_ITEMS, QUOTA_PER_S = 50, 50 / 60  # each Source's bucket and refill (§11, provisional)
OPEN_FOR = timedelta(hours=24)
IDEMPOTENCY_FOR = timedelta(hours=24)
MAX_FILE_SIZE = 50 * 2**20
MAX_TITLE, MAX_SOURCE_URL = 1024, 2048  # characters (§11)
MAX_METADATA_KEYS = 50  # top-level keys (§11)
ROLES = ("main", "attachment")  # of a declared file (§6.1 rule 1)
# Levels of arrays and objects, the metadata object being level 1 (§11, ruled 2026-12-07).
MAX_METADATA_DEPTH = 8
# A metadata integer fits a signed 64-bit integer (§11, ruled 2026-12-07): MongoDB's (#239).
MIN_METADATA_INT, MAX_METADATA_INT = -(2**63), 2**63 - 1

items_decided = Counter(
    "kp_admission_items", "batch items decided", ["operation", "status", "reason"]
)

_DOCUMENT_ID = re.compile(r"[A-Za-z0-9\-_.~:]{1,256}")
_METADATA_KEY = re.compile(r"[A-Za-z0-9_.\-]{1,64}")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")  # text holds no NUL, UTF-8 no lone surrogate
_INTEGER_VERSION = re.compile(r"[0-9]{1,18}")
# An upper-case Z only: datetime.fromisoformat refuses a lower-case one (#597).
_RFC3339 = re.compile(r"\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})")
# ASCII only: str.lower() folds U+212A KELVIN SIGN to "k", which no media type token holds.
_ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)

_MESSAGES = {
    "TOO_MANY_FILES": f"The item has more than {MAX_FILES} files.",
    "FILE_LIST_TOO_LARGE": "The item's file list is too large; shorten its paths or media types.",
    "FILE_TOO_LARGE": "A file is larger than the maximum file size.",
    "UNSUPPORTED_FORMAT": "No Processing Profile version is adopted for the main file's format.",
    "SOURCE_VERSION_REQUIRED": "The Source orders by source_version; the item has none.",
    "BINDING_CONFLICT": "The document is bound to another Resource.",
    "RESOURCE_NOT_FOUND": "The Source registered no Resource with this key.",
    "RESOURCE_REQUIRED": "A new document needs a Resource and the Source has no default.",
    "STALE_SOURCE_VERSION": "A higher source_version is already admitted.",
    "VERSION_CONFLICT": "This source_version is already admitted with other content.",
    "DOCUMENT_DELETED": "The document was deleted after the declaration.",
    "STALE_DECLARATION": "Another batch created the document after the declaration; declare again.",
    "FILES_MISSING": "A file to upload is not in place.",
}
Rule = Literal[
    "DOCUMENT_ID_FORMAT",
    "DOCUMENT_ID_REPEATED",
    "MAIN_FILE_COUNT",
    "FILE_ROLE",
    "FILE_PATH_REPEATED",
    "FILE_PATH_FORM",
    "FILE_SHA256_FORMAT",
    "RESOURCES_COUNT",
    "SOURCE_VERSION_FORMAT",
    "METADATA_DEPTH",
    "METADATA_KEY_COUNT",
    "METADATA_KEY_FORMAT",
    "METADATA_SIZE",
    "METADATA_NUMBER_NOT_FINITE",
    "METADATA_INTEGER_RANGE",
    "TITLE_LENGTH",
    "SOURCE_URL_LENGTH",
    "UNSTORABLE_CHARACTER",
    "SOURCE_VERSION_KIND",
]
# An INVALID_ARGUMENT's rule and its message, which names the field and never a value (§12).
_RULES: dict[Rule, str] = {
    "DOCUMENT_ID_FORMAT": "{} is not 1 to 256 characters of [A-Za-z0-9-_.~:].",
    "DOCUMENT_ID_REPEATED": "{} is declared by an earlier item of this request.",
    "MAIN_FILE_COUNT": "{} does not have exactly one file whose role is main.",
    "FILE_ROLE": "{} is neither main nor attachment.",
    "FILE_PATH_REPEATED": "{} repeats the path of an earlier file.",
    "FILE_PATH_FORM": "{} starts with /, or has an empty or .. segment.",
    "FILE_SHA256_FORMAT": "{} is not 64 hexadecimal characters.",
    "RESOURCES_COUNT": "{} does not hold exactly one non-empty key.",
    "SOURCE_VERSION_FORMAT": "{} is neither an integer of at most 18 digits nor an RFC 3339"
    " date-time with an offset.",
    "METADATA_DEPTH": f"{{}} is deeper than {MAX_METADATA_DEPTH} levels of arrays and objects.",
    "METADATA_KEY_COUNT": f"{{}} has more than {MAX_METADATA_KEYS} top-level keys.",
    "METADATA_KEY_FORMAT": "A top-level key of {} is not 1 to 64 characters of [A-Za-z0-9_.-].",
    "METADATA_SIZE": "{} is larger than 8192 bytes as stored.",
    "METADATA_NUMBER_NOT_FINITE": "{} holds a number that is not finite.",
    "METADATA_INTEGER_RANGE": "{} holds an integer outside the signed 64-bit range.",
    "TITLE_LENGTH": f"{{}} is longer than {MAX_TITLE} characters.",
    "SOURCE_URL_LENGTH": f"{{}} is longer than {MAX_SOURCE_URL} characters.",
    "UNSTORABLE_CHARACTER": "{} holds U+0000 or a lone surrogate.",
    "SOURCE_VERSION_KIND": "{} is not of the kind, integer or date-time, of the document's latest"
    " Source Revision.",
}


@dataclass(frozen=True)
class Violation:
    """The INVALID_ARGUMENT rule an item breaks first (§6.1, §12): `field` is its dotted path in
    the item, made of field names, positions and a top-level metadata key of its own format."""

    field: str
    rule: Rule


class SourceSettings(BaseModel, frozen=True, extra="forbid"):
    """What admission reads of a Source's registration besides its credentials (§2)."""

    ordering: Literal["source_version", "arrival"] = "source_version"
    default_resource_id: str | None = Field(default=None, min_length=1)  # one of its own keys


@dataclass(frozen=True)
class Intake:
    """The deployment's settings of the batch API. Declarations pause while at least
    `pause_backlog` process requests a Source made are queued (§9), never without it: the
    scan's reruns and refreshes never pause intake. `public_url` is the origin
    Sources call, which every upload URL names (§5.1); without it, the URL the request reached."""

    store: ObjectStore
    sources: Mapping[str, SourceSettings] = field(default_factory=dict)
    max_file_size: int = MAX_FILE_SIZE
    pause_backlog: int | None = None
    public_url: str | None = None


def schema_only(**keywords: Any) -> Any:
    """JSON Schema keywords the OpenAPI document shows and validation does not apply: the
    platform's own rules check them, so an item rule still rejects its item alone (§6.1 rule 1)
    and too many items is still TOO_MANY_ITEMS (#597)."""
    return Field(json_schema_extra=keywords)


# §5.1, §6.1. The docstrings are the Source's OpenAPI text (#597).
class DeclaredFile(BaseModel, use_attribute_docstrings=True):
    """One file of the version; all five fields are required. See Source API document §5.2."""

    path: str = Field(min_length=1, max_length=1024, examples=["policy.pdf"])
    """The file's relative path in the document, unique in the item: not starting with `/`, with
    no empty segment and no `..`. Spaces and non-ASCII characters are allowed. It becomes the
    last part of the upload URL. Empty or over 1024 characters, the whole call is `400`."""
    role: Annotated[str, schema_only(enum=list(ROLES))] = Field(examples=["main"])
    """`main`: the document's main file, exactly one per item, whose `media_type` must be one the
    platform processes (pilot: `application/pdf` or `text/markdown`). `attachment`: every other
    file of the version, such as an image a Markdown file shows (Source API document §5.5)."""
    sha256: Annotated[str, schema_only(pattern=f"^{_SHA256.pattern}$")] = Field(
        examples=["53346a8acb0ecef81e5167671ac46369729031ef67e30964ee0702c42c9c8133"]
    )
    """The file's SHA-256 in 64 hexadecimal characters. The platform uses it to tell whether the
    file changed, and checks the uploaded bytes against it."""
    size: int = Field(ge=0, examples=[18342])
    """The file's size in bytes; below 0, the whole call is `400`. The upload's `Content-Length`
    must equal it. A file over the
    deployment's limit (50 MiB by default) rejects the item (`FILE_TOO_LARGE`)."""
    media_type: str = Field(min_length=1, max_length=255, examples=["application/pdf"])
    """The file's real type; its letter case and parameters do not count. Attachments may be any
    type, but one of PDF, PNG, JPEG, GIF, WebP and TIFF must be declared by its own name (a JPEG
    is `image/jpeg`). Empty or over 255 characters, the whole call is `400`. See Source API
    document §5.2."""


class DeclaredItem(BaseModel, use_attribute_docstrings=True):
    """One version of one document. A string in it holding U+0000 or a lone surrogate rejects
    the item (`INVALID_ARGUMENT`), except a lone surrogate in a file's `path` or `media_type`,
    which makes the whole call `400`. See Source API document §5.2."""

    document_id: Annotated[str, schema_only(pattern=f"^{_DOCUMENT_ID.pattern}$")] = Field(
        examples=["hr:leave-policy"]
    )
    """Your id of the document, used again to resend, read and delete it: 1 to 256 characters of
    `A-Z a-z 0-9 - _ . ~ :`, case-sensitive, in one item of a declaration only."""
    source_version: (
        Annotated[str, schema_only(pattern=f"^(?:{_INTEGER_VERSION.pattern}|{_RFC3339.pattern})$")]
        | None
    ) = Field(default=None, examples=["3"])
    """A string holding an integer of up to 18 digits, or an RFC 3339 date-time with an
    upper-case `Z` or a numeric offset, such as `"3"`; as a JSON number it makes the whole call
    `400`. One document keeps to one of the two kinds. A version below the latest recorded one
    rejects the item (`STALE_SOURCE_VERSION`). A Source ordered by arrival leaves it out. See Source
    API document §5.2."""
    title: Annotated[str, schema_only(maxLength=MAX_TITLE)] | None = Field(
        default=None,
        examples=["Leave policy"],
        description=f"A catalog field; a value sent replaces the stored one. At most {MAX_TITLE}"
        " characters: a longer one rejects the item with INVALID_ARGUMENT.",
    )
    source_url: Annotated[str, schema_only(maxLength=MAX_SOURCE_URL)] | None = Field(
        default=None,
        examples=["https://km.example/hr/leave-policy"],
        description="A catalog field, not checked as a URL; a value sent replaces the stored one."
        f" At most {MAX_SOURCE_URL} characters: a longer one rejects the item with"
        " INVALID_ARGUMENT.",
    )
    resources: (
        Annotated[
            list[Annotated[str, schema_only(minLength=1)]], schema_only(minItems=1, maxItems=1)
        ]
        | None
    ) = Field(default=None, examples=[["hr-all"]])
    """One registered Resource key, in an array. Required for a new document unless your Source
    has a default Resource; an existing document keeps its Resource, so leave it out then."""
    uploaded_by: str | None = Field(default=None, examples=["sso:user-1"])
    """Who submitted the document, as you say; recorded only, never used to authorize."""
    metadata: (
        Annotated[
            dict[str, Any],
            schema_only(
                maxProperties=MAX_METADATA_KEYS,
                propertyNames={"pattern": f"^{_METADATA_KEY.pattern}$"},
            ),
        ]
        | None
    ) = Field(
        default=None,
        examples=[{"km_folder": "HR/Policies"}],
        # Source Metadata (admission spec §6.5, §11)
        description="Your own annotations, any JSON object. Sent, it replaces the whole stored"
        " object; null or left out keeps it; {} clears it. Everyone who may read the document can"
        f" read it. At most {MAX_METADATA_KEYS} top-level keys of 1 to 64 characters of"
        f" `A-Z a-z 0-9 _ . -`, at most {MAX_METADATA_DEPTH} levels of arrays and objects (the"
        " object being the first), at most 8192 bytes as stored, every integer (a number written"
        " with no fraction and no exponent) within a signed 64-bit integer, every number finite;"
        " outside these the item is rejected with INVALID_ARGUMENT. See Source API document §11.",
    )
    files: Annotated[list[DeclaredFile], schema_only(maxItems=MAX_FILES)] = Field(
        description=f"Every file of this version, `main` and attachments together: exactly one"
        f" `main`, at most {MAX_FILES} files (provisional, see Source API document §11)."
    )

    @cached_property
    def metadata_violation(self) -> "Violation | None":
        """The first rule of §11 `metadata` breaks, an unstorable string or key last; asked once
        per item, by the digest, faults() and the item rule alike."""
        return _invalid_metadata(self.metadata)

    def faults(self) -> list[str]:
        """The fields that reject the item with INVALID_ARGUMENT and that its record leaves out
        (§6.1 rule 1, #455): a string or key holding U+0000 or a lone surrogate, which text and
        jsonb cannot hold, and metadata outside §11 (its depth is the ruled one: jsonb would
        hold more). Asked once per item."""
        fields = self.model_dump(exclude={"metadata"})  # their shape is the model's, not deep
        faults = [name for name, value in fields.items() if not storable(value)]
        return faults if self.metadata_violation is None else [*faults, "metadata"]


def storable(value: Any) -> bool:
    """No U+0000 or lone surrogate in a string or key, every number finite; `value` is no
    deeper than metadata's limit."""
    if isinstance(value, str):
        return not _UNSTORABLE.search(value)
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict | list):
        members = [*value, *value.values()] if isinstance(value, dict) else value
        return all(storable(m) for m in members)
    return True


@dataclass
class Caller:
    tenant_id: str
    source_id: str
    trace_id: str


@dataclass
class _Document:
    uid: str
    resource_id: str
    latest: dict[str, Any] | None  # source_revision_id, source_version, files, outcome


@dataclass
class _Outcome:
    status: str
    reason: str | None = None
    request_id: str | None = None
    source_revision_id: str | None = None
    free: bool = False  # its intake token is returned (§6.4, #98)
    violation: Violation | None = None

    @classmethod
    def rejected(cls, why: str | Violation) -> "_Outcome":
        if isinstance(why, Violation):
            return cls("rejected", "INVALID_ARGUMENT", violation=why)
        return cls("rejected", why)


class _Again(Exception):
    """Something changed between the reads and the transaction: start over."""


def body_sha256(items: list[DeclaredItem]) -> str:
    # Python mode: the JSON mode's serializer fails on a value the item rules reject (#455).
    canonical = json.dumps([_hashed(i) for i in items], sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _hashed(item: DeclaredItem) -> dict[str, Any]:
    """The item as its digest reads it. Metadata past the ruled depth is never walked in full,
    so it is one placeholder: such a body was never valid, and how deep the request parser
    goes depends on the process's stack."""
    deeper = (broken := item.metadata_violation) is not None and broken.rule == "METADATA_DEPTH"
    return item.model_dump(exclude={"metadata"}) | {
        "metadata": "#455 too deep" if deeper else item.metadata
    }


def _deeper(value: Any, levels: int) -> bool:
    """Whether `value` has more than `levels` levels of arrays and objects; it looks no deeper."""
    if not isinstance(value, dict | list):
        return False
    if levels == 0:
        return True
    members = value.values() if isinstance(value, dict) else value
    # A call per nested container only: a wide value of scalars is one loop.
    return any(_deeper(m, levels - 1) for m in members if isinstance(m, dict | list))


# --- Data access: one operation, one function. ---


async def _replay(
    conn: AsyncConnection, caller: Caller, key: str, digest: str
) -> tuple[int, dict] | None:
    row = await (
        await conn.execute(
            "SELECT body_sha256, status, response, created_at > now() - %s FROM idempotency_key"
            " WHERE tenant_id = %s AND source_id = %s AND key = %s",
            (IDEMPOTENCY_FOR, caller.tenant_id, caller.source_id, key),
        )
    ).fetchone()
    if row is None:
        return None
    if not row[3]:  # expired: the key is free again
        await conn.execute(
            "DELETE FROM idempotency_key WHERE tenant_id = %s AND source_id = %s AND key = %s",
            (caller.tenant_id, caller.source_id, key),
        )
        return None
    if row[0] != digest:
        raise Refused(
            422,
            "FAILED_PRECONDITION",
            "IDEMPOTENCY_KEY_REUSED",
            "The Idempotency-Key was used with another body.",
        )
    return row[1], row[2]


async def _remember(
    conn: AsyncConnection, caller: Caller, key: str, digest: str, status: int, body: dict
) -> bool:
    """False when a concurrent declaration with the same key committed first."""
    cursor = await conn.execute(
        "INSERT INTO idempotency_key (tenant_id, source_id, key, body_sha256, status, response)"
        " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (caller.tenant_id, caller.source_id, key, digest, status, Jsonb(body)),
    )
    return cursor.rowcount == 1


async def _backlog(conn: AsyncConnection) -> int:
    row = await (
        await conn.execute(
            "SELECT count(*) FROM request"
            " WHERE kind = 'process' AND state = 'queued' AND initiator = 'source'"
        )
    ).fetchone()
    return row[0] if row else 0


async def _return_quota(conn: AsyncConnection, caller: Caller, items: int) -> None:
    """Gives back `items` tokens that _take_quota took in this transaction."""
    await conn.execute(
        "UPDATE intake_quota SET tokens = least(tokens + %s, %s)"
        " WHERE tenant_id = %s AND source_id = %s",
        (items, QUOTA_ITEMS, caller.tenant_id, caller.source_id),
    )


async def _take_quota(conn: AsyncConnection, caller: Caller, items: int) -> float:
    """Takes `items` tokens from the Source's bucket and returns 0, or takes none and returns the
    seconds until there are enough. The row stays locked until the transaction ends."""
    await conn.execute(
        "INSERT INTO intake_quota (tenant_id, source_id, tokens, refilled_at)"
        " VALUES (%s, %s, %s, now()) ON CONFLICT DO NOTHING",
        (caller.tenant_id, caller.source_id, QUOTA_ITEMS),
    )
    row = await (
        await conn.execute(
            "SELECT tokens, refilled_at, now() FROM intake_quota"
            " WHERE tenant_id = %s AND source_id = %s FOR UPDATE",
            (caller.tenant_id, caller.source_id),
        )
    ).fetchone()
    assert row
    at = max(row[1], row[2])  # now() is this transaction's start, which may precede the last take
    tokens = min(QUOTA_ITEMS, row[0] + (at - row[1]).total_seconds() * QUOTA_PER_S)
    if tokens < items:
        return (items - tokens) / QUOTA_PER_S
    await conn.execute(
        "UPDATE intake_quota SET tokens = %s, refilled_at = %s"
        " WHERE tenant_id = %s AND source_id = %s",
        (tokens - items, at, caller.tenant_id, caller.source_id),
    )
    return 0.0


_DOCUMENT = """
SELECT d.document_uid, d.resource_id, r.source_revision_id, r.source_version, r.files, r.outcome,
       d.deleted_at IS NOT NULL
FROM document d LEFT JOIN source_revision r ON r.source_revision_id = d.latest_source_revision_id
WHERE {where}
"""


def _document_of(row: tuple | None) -> _Document | None:
    if row is None:
        return None
    latest: dict[str, Any] | None = None
    if row[2]:
        latest = dict(
            zip(("source_revision_id", "source_version", "files", "outcome"), row[2:6], strict=True)
        )
    return _Document(row[0], row[1], latest)


async def _locked(conn: AsyncConnection, where: str, params: tuple) -> None:
    # A statement of its own: one that waits for the lock reads rows as they were when it began.
    await conn.execute(f"SELECT 1 FROM document d WHERE {where} FOR UPDATE", params)  # type: ignore[arg-type]


async def _live_document(
    conn: AsyncConnection, caller: Caller, document_id: str, lock: bool
) -> _Document | None:
    where = "d.tenant_id = %s AND d.source_id = %s AND d.document_id = %s AND d.deleted_at IS NULL"
    params = (caller.tenant_id, caller.source_id, document_id)
    if lock:
        await _locked(conn, where, params)
    query = _DOCUMENT.format(where=where)
    return _document_of(await (await conn.execute(query, params)).fetchone())  # type: ignore[arg-type]


async def _document_by_uid(conn: AsyncConnection, uid: str) -> tuple[_Document, bool] | None:
    """The document with this uid, locked, and whether it is deleted."""
    await _locked(conn, "d.document_uid = %s", (uid,))
    query = _DOCUMENT.format(where="d.document_uid = %s")
    row = await (await conn.execute(query, (uid,))).fetchone()  # type: ignore[arg-type]
    document = _document_of(row)
    return None if row is None or document is None else (document, row[6])


async def _active_request(conn: AsyncConnection, uid: str, srv: str) -> str | None:
    row = await (
        await conn.execute(
            "SELECT request_id FROM request WHERE document_uid = %s AND source_revision_id = %s"
            " AND kind = 'process' AND state IN ('queued', 'processing')",
            (uid, srv),
        )
    ).fetchone()
    return row[0] if row else None


async def _last_failed_request(
    conn: AsyncConnection, uid: str, srv: str
) -> tuple[str, bool] | None:
    """The revision's newest failed request that is not a platform refresh (§6.4), and whether
    its failure is retryable; one without the flag counts as retryable. A VERSION_WITHDRAWN one
    counts: it is retryable, as the scan's rerun of it is at once."""
    row = await (
        await conn.execute(
            "SELECT request_id, coalesce((error ->> 'retryable')::boolean, true) FROM request"
            " WHERE document_uid = %s AND source_revision_id = %s AND kind = 'process'"
            " AND state = 'failed' AND initiator <> 'platform' ORDER BY created_at DESC LIMIT 1",
            (uid, srv),
        )
    ).fetchone()
    return (row[0], row[1]) if row else None


async def apply_catalog(conn: AsyncConnection, uid: str, item: dict[str, Any]) -> None:
    """§6.5: a submitted title or source_url replaces the value; metadata replaces the object."""
    metadata = item.get("metadata")
    await conn.execute(
        "UPDATE document SET title = coalesce(%s, title), source_url = coalesce(%s, source_url),"
        " metadata = coalesce(%s, metadata) WHERE document_uid = %s",
        (
            item.get("title"),
            item.get("source_url"),
            None if metadata is None else Jsonb(metadata),
            uid,
        ),
    )


async def _record_version(conn: AsyncConnection, srv: str, version: str) -> None:
    """§6.4: a higher source_version of the same content becomes its Source Revision's."""
    await conn.execute(
        "UPDATE source_revision SET source_version = %s WHERE source_revision_id = %s",
        (version, srv),
    )


async def _lock_resource(conn: AsyncConnection, full_id: str) -> bool:
    """Locks the Resource's row against its deletion, which locks it FOR UPDATE, so a document is
    never left bound to a deleted Resource (#114, authorization guide §4.6); shared, so bindings
    into one Resource do not wait on each other. False when it does not exist."""
    row = await (
        await conn.execute(
            "SELECT 1 FROM authz.resource WHERE resource_id = %s FOR SHARE", (full_id,)
        )
    ).fetchone()
    return row is not None


async def _create_document(
    conn: AsyncConnection, caller: Caller, uid: str, item: dict[str, Any]
) -> bool:
    """False when another document with the same document_id was created meanwhile."""
    try:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO document (document_uid, tenant_id, source_id, document_id,"
                " resource_id) VALUES (%s, %s, %s, %s, %s)",
                (uid, caller.tenant_id, caller.source_id, item["document_id"], item["resource_id"]),
            )
        return True
    except psycopg.errors.UniqueViolation:
        return False


async def _create_revision(
    conn: AsyncConnection, caller: Caller, uid: str, item: dict[str, Any], files: list[dict]
) -> str:
    srv = f"srv_{uuid.uuid4().hex}"
    # Under the Document's lock, so no two Source Revisions of it count the same sequence.
    await conn.execute(
        "INSERT INTO source_revision (source_revision_id, tenant_id, document_uid, source_version,"
        " files, sequence) SELECT %s, %s, %s, %s, %s, coalesce(max(sequence), 0) + 1"
        " FROM source_revision WHERE document_uid = %s",
        (srv, caller.tenant_id, uid, item.get("source_version"), Jsonb(files), uid),
    )
    await conn.execute(
        "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s", (srv, uid)
    )
    return srv


async def _insert_batch(conn: AsyncConnection, caller: Caller, batch_id: str) -> datetime:
    row = await (
        await conn.execute(
            "INSERT INTO batch (batch_id, tenant_id, source_id, state, expires_at)"
            " VALUES (%s, %s, %s, 'open', now() + %s) RETURNING expires_at",
            (batch_id, caller.tenant_id, caller.source_id, OPEN_FOR),
        )
    ).fetchone()
    assert row
    return row[0]


async def _insert_item(
    conn: AsyncConnection,
    caller: Caller,
    batch_id: str,
    index: int,
    item: dict[str, Any],
    uid: str | None,
    outcome: _Outcome,
    placement: dict | None,
) -> None:
    await conn.execute(
        "INSERT INTO batch_item (batch_id, index, tenant_id, document_id, document_uid, status,"
        " request_id, source_revision_id, error, declared, placement)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            batch_id,
            index,
            caller.tenant_id,
            str(item.get("document_id", "")),
            uid,
            outcome.status,
            outcome.request_id,
            outcome.source_revision_id,
            _error(outcome) and Jsonb(_error(outcome)),
            Jsonb(item),
            placement and Jsonb(placement),
        ),
    )


async def _update_item(
    conn: AsyncConnection, batch_id: str, index: int, outcome: _Outcome, placement: dict | None
) -> None:
    await conn.execute(
        "UPDATE batch_item SET status = %s, request_id = %s, source_revision_id = %s, error = %s,"
        " placement = %s WHERE batch_id = %s AND index = %s",
        (
            outcome.status,
            outcome.request_id,
            outcome.source_revision_id,
            _error(outcome) and Jsonb(_error(outcome)),
            placement and Jsonb(placement),
            batch_id,
            index,
        ),
    )


@dataclass
class _Batch:
    state: str
    overdue: bool  # open, past expires_at, not yet marked expired
    created_at: datetime
    expires_at: datetime
    finalized_at: datetime | None


async def _batch(
    conn: AsyncConnection, caller: Caller, batch_id: str, lock: bool = False
) -> _Batch | None:
    """The Source's batch; None for another Source's."""
    row = await (
        await conn.execute(
            "SELECT state, state = 'open' AND expires_at <= now(), created_at, expires_at,"
            " finalized_at FROM batch WHERE batch_id = %s AND tenant_id = %s AND source_id = %s"
            + (" FOR UPDATE" if lock else ""),
            (batch_id, caller.tenant_id, caller.source_id),
        )
    ).fetchone()
    return None if row is None else _Batch(*row)


async def _delete_batch(conn: AsyncConnection, batch_id: str) -> None:
    await conn.execute("DELETE FROM batch WHERE batch_id = %s", (batch_id,))


async def _mark_finalized(conn: AsyncConnection, batch_id: str) -> None:
    await conn.execute(
        "UPDATE batch SET state = 'finalized', finalized_at = now() WHERE batch_id = %s",
        (batch_id,),
    )


async def _declared_items(
    conn: AsyncConnection, batch_id: str
) -> list[tuple[int, str, dict, dict]]:
    """(index, document_uid, the item as declared, its placement record) of each declared item."""
    rows = await (
        await conn.execute(
            "SELECT index, document_uid, declared, placement FROM batch_item"
            " WHERE batch_id = %s AND status = 'declared' ORDER BY index",
            (batch_id,),
        )
    ).fetchall()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


async def _items(conn: AsyncConnection, batch_id: str) -> list[tuple]:
    return await (
        await conn.execute(
            "SELECT i.index, i.document_id, i.document_uid, i.status, i.request_id,"
            " i.source_revision_id, i.error, r.state, r.final_state, r.projections IS NOT NULL"
            " FROM batch_item i"
            " LEFT JOIN request r ON r.request_id = i.request_id"
            " WHERE i.batch_id = %s ORDER BY i.index",
            (batch_id,),
        )
    ).fetchall()


async def expire(conn: AsyncConnection, batch_id: str | None = None) -> int:
    """Marks every open batch 24 hours old as expired, or only `batch_id`, with its declared items
    (§11), and returns how many. The hourly CronJob runs it for all."""
    only = "" if batch_id is None else " AND batch_id = %(batch_id)s"
    params = {"batch_id": batch_id}
    async with conn.transaction():
        rows = await (
            await conn.execute(
                "SELECT batch_id FROM batch WHERE state = 'open' AND expires_at <= now()"
                + only
                + " ORDER BY batch_id FOR UPDATE",
                params,
            )
        ).fetchall()
        ids = [row[0] for row in rows]
        for expiring in ids:
            await conn.execute(
                "UPDATE batch_item SET status = 'expired'"
                " WHERE batch_id = %s AND status = 'declared'",
                (expiring,),
            )
            await conn.execute(
                "UPDATE batch SET state = 'expired' WHERE batch_id = %s", (expiring,)
            )
    return len(ids)


# --- The rules (§6). ---


def _at(at: datetime) -> str:
    return at.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _error(outcome: _Outcome) -> dict | None:
    if outcome.reason is None:
        return None
    if (broken := outcome.violation) is None:
        return {"reason": outcome.reason, "message": _MESSAGES[outcome.reason]}
    return {
        "reason": outcome.reason,
        "message": _RULES[broken.rule].format(broken.field),
        "metadata": {"field": broken.field, "rule": broken.rule},
    }


def _version(value: str) -> int | datetime | None:
    """An integer or an RFC 3339 time with its offset (§6.3); None for anything else."""
    if _INTEGER_VERSION.fullmatch(value):
        return int(value)
    if not _RFC3339.fullmatch(value):
        return None
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return None
    return at if at.tzinfo else None


def _invalid(item: DeclaredItem, repeated: bool) -> Violation | None:
    """§6.1 rule 1's first INVALID_ARGUMENT clause the item breaks, in the specification's order;
    of several files the lowest index, of a repeated path the later file. It breaks one whenever
    faults() names a field."""
    files = item.files
    first = {}  # each path's first index
    for i, f in enumerate(files):
        first.setdefault(f.path, i)

    def bad_file(
        name: str, rule: Rule, broken: Callable[[int, DeclaredFile], bool]
    ) -> Violation | None:
        i = next((i for i, f in enumerate(files) if broken(i, f)), None)
        return None if i is None else Violation(f"files.{i}.{name}", rule)

    if not _DOCUMENT_ID.fullmatch(item.document_id):
        return Violation("document_id", "DOCUMENT_ID_FORMAT")
    if repeated:
        return Violation("document_id", "DOCUMENT_ID_REPEATED")
    if [f.role for f in files].count("main") != 1:
        return Violation("files", "MAIN_FILE_COUNT")
    if violation := (
        bad_file("role", "FILE_ROLE", lambda i, f: f.role not in ROLES)
        or bad_file("path", "FILE_PATH_REPEATED", lambda i, f: first[f.path] != i)
        or bad_file("path", "FILE_PATH_FORM", lambda i, f: _odd_path(f.path))
        or bad_file("sha256", "FILE_SHA256_FORMAT", lambda i, f: not _SHA256.fullmatch(f.sha256))
    ):
        return violation
    if item.resources is not None and (len(item.resources) != 1 or not item.resources[0]):
        return Violation("resources", "RESOURCES_COUNT")
    if item.source_version is not None and _version(item.source_version) is None:
        return Violation("source_version", "SOURCE_VERSION_FORMAT")
    if (violation := item.metadata_violation) and violation.rule != "UNSTORABLE_CHARACTER":
        return violation
    if len(item.title or "") > MAX_TITLE:
        return Violation("title", "TITLE_LENGTH")
    if len(item.source_url or "") > MAX_SOURCE_URL:
        return Violation("source_url", "SOURCE_URL_LENGTH")
    # Every string faults() looks at, in its order, then metadata's.
    strings = [
        ("document_id", item.document_id),
        ("source_version", item.source_version),
        ("title", item.title),
        ("source_url", item.source_url),
        *((f"resources.{i}", key) for i, key in enumerate(item.resources or [])),
        ("uploaded_by", item.uploaded_by),
        *(
            (f"files.{i}.{name}", getattr(f, name))
            for i, f in enumerate(files)
            for name in ("path", "role", "sha256", "media_type")
        ),
    ]
    for name, value in strings:
        if not storable(value):
            return Violation(name, "UNSTORABLE_CHARACTER")
    return item.metadata_violation


def _odd_path(path: str) -> bool:
    segments = path.split("/")
    return path.startswith("/") or ".." in segments or "" in segments


def _invalid_metadata(metadata: dict[str, Any] | None) -> Violation | None:
    """§11's metadata rules, safe on any parsed value, in §6.1 rule 1's order: depth first, as
    the digest reads past it no further (§5.1); the key count and the key format; size before
    the walks over the values, so they see at most 8 levels and 8 KB; then, of the top-level
    keys, the first in code point order, as the digest sorts them, a number not finite, an
    integer out of range and, last, an unstorable string or key."""
    if metadata is None:
        return None
    if _deeper(metadata, MAX_METADATA_DEPTH):
        return Violation("metadata", "METADATA_DEPTH")
    if len(metadata) > MAX_METADATA_KEYS:
        return Violation("metadata", "METADATA_KEY_COUNT")
    if not all(_METADATA_KEY.fullmatch(k) for k in metadata):
        return Violation("metadata", "METADATA_KEY_FORMAT")
    if _left(metadata, 8192, MAX_METADATA_DEPTH) < 0:
        return Violation("metadata", "METADATA_SIZE")
    checks: list[tuple[Rule, Callable[[Any], bool]]] = [
        ("METADATA_NUMBER_NOT_FINITE", _finite),
        ("METADATA_INTEGER_RANGE", _within_64_bits),
        ("UNSTORABLE_CHARACTER", storable),
    ]
    for rule, holds in checks:
        if key := next((k for k in sorted(metadata) if not holds(metadata[k])), None):
            return Violation(f"metadata.{key}", rule)
    return None


def _structure(item: DeclaredItem, max_file_size: int) -> str | None:
    """§6.1 rule 1 after its INVALID_ARGUMENT clauses."""
    if len(item.files) > MAX_FILES:
        return "TOO_MANY_FILES"
    # json.dumps' default separators count more than a compact encoding: the safe side.
    if len(json.dumps([f.model_dump() for f in item.files])) > MAX_FILE_LIST_SIZE:
        return "FILE_LIST_TOO_LARGE"
    if any(f.size > max_file_size for f in item.files):
        return "FILE_TOO_LARGE"
    return None


def _within_64_bits(value: Any) -> bool:
    if isinstance(value, dict | list):
        members = value.values() if isinstance(value, dict) else value
        return all(_within_64_bits(m) for m in members)
    return not isinstance(value, int) or MIN_METADATA_INT <= value <= MAX_METADATA_INT


def _finite(value: Any) -> bool:
    if isinstance(value, dict | list):
        members = value.values() if isinstance(value, dict) else value
        return all(_finite(m) for m in members)
    return not isinstance(value, float) or math.isfinite(value)


def _left(value: Any, budget: int, levels: int) -> int:
    """`budget` less the bytes of `value` as jsonb writes it: ", " and ": " between members, a
    number with all its digits (1e308 is 309 of them). Below 0 once spent or once `value` has
    more than `levels` levels of arrays and objects; it then stops looking."""
    if not isinstance(value, dict | list):
        return budget - _stored_bytes(value)
    if levels == 0:
        return -1
    budget -= 2 * max(len(value), 1)  # brackets and ", " between members
    pairs = value.items() if isinstance(value, dict) else ((None, v) for v in value)
    for key, member in pairs:
        if budget < 0:
            break
        if key is not None:
            budget -= _stored_bytes(key) + 2  # ": "
        budget = _left(member, budget, levels - 1)
    return budget


def _stored_bytes(scalar: Any) -> int:
    if isinstance(scalar, float):
        return len(format(Decimal(repr(scalar)), "f"))
    # A lone surrogate counts here as 3 bytes; storable rejects it.
    return len(json.dumps(scalar, ensure_ascii=False).encode(errors="surrogatepass"))


def _main(item: dict[str, Any]) -> dict[str, Any]:
    return next(f for f in item["files"] if f["role"] == "main")


def _matching(media_type: str) -> str:
    """A declared media type's matching form (§6.1 rule 2): the part before the first `;`, without
    surrounding spaces and tabs, its ASCII letters in lower case; as sent when that leaves
    nothing."""
    head = media_type.split(";", 1)[0].strip(" \t")
    return head.translate(_ASCII_LOWER) if head else media_type


def _content(files: list[dict]) -> set[tuple[str, str]]:
    return {(f["path"], f["sha256"]) for f in files}


def _order(item: dict[str, Any], latest: dict | None, ordering: str) -> str | Violation | None:
    """§6.3 against the latest Source Revision: a rejection reason, "same" or "newer" (a higher
    source_version) for §6.4, or None when the item makes a new Source Revision."""
    if latest is None:
        return None
    same = _content(item["files"]) == _content(latest["files"])
    if ordering == "arrival" or latest["source_version"] is None:
        return "same" if same else None
    new, old = _version(item["source_version"]), _version(latest["source_version"])
    if type(new) is not type(old):
        return Violation("source_version", "SOURCE_VERSION_KIND")  # one kind per document
    assert new is not None and old is not None
    if new < old:  # type: ignore[operator]
        return "STALE_SOURCE_VERSION"
    if same:
        return "same" if new == old else "newer"
    if new == old:
        return None if latest["outcome"] == "rejected" else "VERSION_CONFLICT"
    return None


async def _same_content(
    conn: AsyncConnection,
    caller: Caller,
    document: _Document,
    item: dict[str, Any],
    batch_id: str,
    adopted: tuple[str, int],
    order: str,
) -> _Outcome:
    """§6.4, with the catalog fields and a higher source_version recorded in every case."""
    latest = document.latest
    assert latest
    srv = latest["source_revision_id"]
    await apply_catalog(conn, document.uid, item)
    if order == "newer":
        await _record_version(conn, srv, item["source_version"])
    if active := await _active_request(conn, document.uid, srv):
        return _Outcome("queued", request_id=active, source_revision_id=srv)
    failed = await _last_failed_request(conn, document.uid, srv)
    # A failure that is not retryable fails again under the same version (#98).
    if latest["outcome"] == "failed" and failed and failed[1]:
        request_id, _ = await create_process_request(
            conn,
            tenant_id=caller.tenant_id,
            document_uid=document.uid,
            source_revision_id=srv,
            initiator="source",
            priority="normal",
            adopted_version=adopted[0],
            adoption_sequence=adopted[1],
            trace_id=caller.trace_id,
            batch_id=batch_id,
            retry_of=failed[0],
        )
        return _Outcome("queued", request_id=request_id, source_revision_id=srv)
    newest = await (await conn.execute(NEWEST, (srv,))).fetchone()
    # Rerunning it could only end as before: the resend costs no token (#98). Nor after a
    # success on a revision not accepted: it formed no Canonical Revision (NO_CANONICAL_REVISION,
    # §5.5), the platform's fault, and the scan reruns it (#666).
    settled = (
        latest["outcome"] == "rejected"
        or (latest["outcome"] == "failed" and bool(failed))
        or (latest["outcome"] == "pending" and newest is not None and newest[1] == "succeeded")
    )
    return _Outcome(
        "unchanged", request_id=newest[0] if newest else None, source_revision_id=srv, free=settled
    )


def _record(decision: Decision) -> dict[str, Any]:
    record: dict[str, Any] = {
        "decision_id": decision.decision_id,
        "evaluated_at": decision.evaluated_at.isoformat(),
    }
    return record | ({"reason": decision.reason} if decision.reason else {})


async def _place(authorizer: Authorizer, caller: Caller, full_ids: set[str]) -> dict[str, Decision]:
    """The placement decision for each Resource; 503 AUTHZ_UNAVAILABLE when one is unavailable."""
    ordered = sorted(full_ids)
    subject = Ref(type="source", id=caller.source_id)
    made = await asyncio.gather(
        *(authorizer.check(subject, "place", rid, trace_id=caller.trace_id) for rid in ordered)
    )
    if any(d.outcome == "unavailable" for d in made):
        raise Refused(503, "UNAVAILABLE", "AUTHZ_UNAVAILABLE", "No decision could be made.")
    return dict(zip(ordered, made, strict=True))


def _resource(
    item: DeclaredItem, document: _Document | None, settings: SourceSettings, source_id: str
) -> str | None:
    """The full identifier the item is placed into (§6.1 rules 4 and 5)."""
    if item.resources:
        return resource_id(source_id, item.resources[0])
    if document:
        return document.resource_id
    if settings.default_resource_id:
        return resource_id(source_id, settings.default_resource_id)
    return None


def _upload_url(base: str, batch_id: str, index: int, path: str) -> str:
    return f"{base.rstrip('/')}/v1/batches/{batch_id}/items/{index}/files/{quote(path)}"


async def declare(
    pool: AsyncConnectionPool,
    authorizer: Authorizer,
    intake: Intake,
    caller: Caller,
    items: list[DeclaredItem],
    idempotency_key: str | None,
    base_url: str,
) -> tuple[int, dict[str, Any]]:
    """§5.1 and §6.1: (201, the batch) or (422, ALL_ITEMS_REJECTED's body); Refused for the
    other whole-request outcomes."""
    if len(items) > MAX_ITEMS:
        raise Refused(400, "INVALID_ARGUMENT", "TOO_MANY_ITEMS", f"At most {MAX_ITEMS} items.")
    digest = body_sha256(items)
    faults = [i.faults() for i in items]
    first: dict[str, int] = {}  # each document_id's first index: one item per document
    for index, item in enumerate(items):
        first.setdefault(item.document_id, index)
    # Decided once, before any lock or retry; the record leaves out only a refused item's fields.
    invalid = [_invalid(item, first[item.document_id] != k) for k, item in enumerate(items)]
    assert all(bad or not fault for bad, fault in zip(invalid, faults, strict=True))
    settings = intake.sources.get(caller.source_id, SourceSettings())
    while True:
        try:
            return await _declare_once(
                pool,
                authorizer,
                intake,
                settings,
                caller,
                items,
                faults,
                invalid,
                idempotency_key,
                digest,
                base_url,
            )
        except _Again:
            continue
        except Refused as refused:
            # The same key may have committed since the first look: its response wins.
            if refused.code in (429, 503) and idempotency_key:
                async with pool.connection() as conn:
                    if replayed := await _replay(conn, caller, idempotency_key, digest):
                        return replayed
            raise


async def _declare_once(
    pool: AsyncConnectionPool,
    authorizer: Authorizer,
    intake: Intake,
    settings: SourceSettings,
    caller: Caller,
    items: list[DeclaredItem],
    faults: list[list[str]],
    invalid: list[Violation | None],
    key: str | None,
    digest: str,
    base_url: str,
) -> tuple[int, dict[str, Any]]:
    async with pool.connection() as conn:
        if key and (replayed := await _replay(conn, caller, key, digest)):
            return replayed
        if intake.pause_backlog is not None and await _backlog(conn) >= intake.pause_backlog:
            raise Refused(503, "UNAVAILABLE", "ADMISSION_PAUSED", "Admission is paused.")
        known = {
            i.document_id: await _live_document(conn, caller, i.document_id, False)
            for i, bad in zip(items, faults, strict=True)
            if not bad
        }
    resources = {
        rid
        for i, bad in zip(items, faults, strict=True)
        if not bad and (rid := _resource(i, known[i.document_id], settings, caller.source_id))
    }
    decisions = await _place(authorizer, caller, resources)

    batch_id = f"bat_{uuid.uuid4().hex}"
    async with pool.connection() as conn, conn.transaction():
        # Taken first, so every declaration locks the quota row before any document row.
        if wait_s := await _take_quota(conn, caller, len(items)):
            raise Refused(
                429,
                "RESOURCE_EXHAUSTED",
                "RATE_LIMITED",
                f"At most {QUOTA_ITEMS} declared items per minute.",
                retry_after=max(1, math.ceil(wait_s)),
            )
        expires_at = await _insert_batch(conn, caller, batch_id)
        rows: list[tuple[dict, str | None, _Outcome, dict | None, dict]] = []
        # Locks follow document_id order, so concurrent declarations cannot deadlock.
        for index in sorted(range(len(items)), key=lambda k: items[k].document_id):
            item = items[index]
            # The record and the answer leave out the fields that reject the item.
            stored: dict[str, Any] = item.model_dump(exclude=set(faults[index])) | {"index": index}
            for f in stored.get("files", []):
                f["sha256"] = f["sha256"].lower()
                f["media_type"] = _matching(f["media_type"])
            response: dict[str, Any] = {
                "index": index,
                "document_id": stored.get("document_id", ""),
            }
            uid, placement = None, None
            reason: str | Violation | None = invalid[index] or _structure(
                item, intake.max_file_size
            )
            adopted = None
            if not reason:
                adopted = await adoption.current(conn, _main(stored)["media_type"])
                if adopted is None:
                    reason = "UNSUPPORTED_FORMAT"
            if not reason and settings.ordering == "source_version" and item.source_version is None:
                reason = "SOURCE_VERSION_REQUIRED"
            document = None
            if not reason:
                document = await _live_document(conn, caller, item.document_id, True)
                full_id = _resource(item, document, settings, caller.source_id)
                if document and item.resources and full_id != document.resource_id:
                    reason = "BINDING_CONFLICT"
                elif full_id is None:
                    reason = "RESOURCE_REQUIRED"
                elif full_id not in decisions:
                    raise _Again  # the document appeared or moved after the reads
                else:
                    placement = {"declaration": _record(decisions[full_id])}
                    stored["resource_id"] = full_id
                    if decisions[full_id].outcome == "deny":
                        reason = "RESOURCE_NOT_FOUND"
            if reason:
                outcome = _Outcome.rejected(reason)
            else:
                assert adopted
                latest = document.latest if document else None
                order = _order(stored, latest, settings.ordering)
                if not isinstance(order, Violation) and order in ("same", "newer"):
                    assert document
                    outcome = await _same_content(
                        conn, caller, document, stored, batch_id, adopted, order
                    )
                    uid = document.uid
                elif order:
                    outcome = _Outcome.rejected(order)
                else:
                    uid = document.uid if document else f"doc_{uuid.uuid4().hex}"
                    stored["new"] = document is None
                    previous = {
                        (f["path"], f["sha256"]): f for f in (latest or {}).get("files", [])
                    }
                    carried = [f for f in stored["files"] if (f["path"], f["sha256"]) in previous]
                    stored["carried"] = {
                        f["path"]: previous[(f["path"], f["sha256"])]["custody_ref"]
                        for f in carried
                    }
                    response["uploads"] = [
                        {
                            "path": f["path"],
                            "method": "PUT",
                            "url": _upload_url(base_url, batch_id, index, f["path"]),
                        }
                        for f in stored["files"]
                        if f["path"] not in stored["carried"]
                    ]
                    response["carried_over"] = [f["path"] for f in carried]
                    outcome = _Outcome("declared")
            items_decided.labels("declare", outcome.status, outcome.reason or "").inc()
            response |= {"document_uid": uid, "status": outcome.status}
            response |= {"request_id": outcome.request_id, "error": _error(outcome)}
            rows.append((stored, uid, outcome, placement, response))

        if free := sum(row[2].free for row in rows):
            await _return_quota(conn, caller, free)
        rows.sort(key=lambda row: row[0]["index"])
        listed = [{k: v for k, v in row[4].items() if v is not None} for row in rows]
        if all(row[2].status == "rejected" for row in rows):
            await _delete_batch(conn, batch_id)
            status, body = 422, _all_rejected(listed)
        else:
            for stored, uid, outcome, placement, _ in rows:
                await _insert_item(
                    conn, caller, batch_id, stored["index"], stored, uid, outcome, placement
                )
            state = "open"
            if not any(row[2].status == "declared" for row in rows):
                state = "finalized"  # §5.1: nothing to upload
                await _mark_finalized(conn, batch_id)
            status = 201
            body = {
                "batch_id": batch_id,
                "state": state,
                "expires_at": _at(expires_at),
                "items": listed,
            }
        if key and not await _remember(conn, caller, key, digest, status, body):
            raise _Again  # the same key committed first: replay it
    return status, body


def _all_rejected(items: list[dict]) -> dict[str, Any]:
    return {"reason": "ALL_ITEMS_REJECTED", "message": "Every item is rejected.", "items": items}


async def finalize(
    pool: AsyncConnectionPool,
    authorizer: Authorizer,
    intake: Intake,
    caller: Caller,
    batch_id: str,
) -> tuple[int, dict[str, Any]]:
    """§5.3 and §6.2: (202, the batch) or (422, ALL_ITEMS_REJECTED's body); repeating it
    returns the batch as it stands. Refused for 404, 409 BATCH_EXPIRED and the 503s."""
    settings = intake.sources.get(caller.source_id, SourceSettings())
    async with pool.connection() as conn:
        found = await _batch(conn, caller, batch_id)
        if found is None:
            raise _not_found()
        if found.overdue:
            await expire(conn, batch_id)
        if found.state == "expired" or found.overdue:
            raise _expired()
        declared = await _declared_items(conn, batch_id) if found.state == "open" else []
    decisions = await _place(authorizer, caller, {d[2]["resource_id"] for d in declared})
    keys = {
        (index, f["path"]): source_key(uid, batch_id, index, f["sha256"])
        for index, uid, item, _ in declared
        for f in item["files"]
        if f["path"] not in item["carried"]
    }
    try:
        present = await asyncio.gather(*(intake.store.head(k) for k in keys.values()))
    except StorageUnavailable:
        raise Refused(
            503, "UNAVAILABLE", "UNAVAILABLE", "Storage cannot say whether the files are in place."
        ) from None
    in_place = dict(zip(keys, present, strict=True))

    expired = False
    async with pool.connection() as conn:
        async with conn.transaction():
            found = await _batch(conn, caller, batch_id, lock=True)
            assert found
            if found.overdue:
                expired = True
            elif found.state == "open":
                for index, uid, item, placement in sorted(
                    declared, key=lambda d: d[2]["document_id"]
                ):
                    decision = decisions[item["resource_id"]]
                    outcome = await _finalize_item(
                        conn,
                        caller,
                        settings,
                        intake,
                        batch_id,
                        index,
                        uid,
                        item,
                        decision,
                        in_place,
                    )
                    items_decided.labels("finalize", outcome.status, outcome.reason or "").inc()
                    record = placement | {"finalization": _record(decision)}
                    await _update_item(conn, batch_id, index, outcome, record)
                await _mark_finalized(conn, batch_id)
        if expired:
            await expire(conn, batch_id)
            raise _expired()
        if found.state == "expired":
            raise _expired()
        view = await _view(conn, caller, batch_id)
        # A new latest Source Revision can make a served Document ready_stale (§7.1); on every
        # call, so a retry after a crash before this line still records the change.
        await refresh(
            conn, sorted({i["document_uid"] for i in view["items"] if "document_uid" in i})
        )
    if all(item["status"] == "rejected" for item in view["items"]):
        return 422, _all_rejected(view["items"])
    return 202, view


async def _finalize_item(
    conn: AsyncConnection,
    caller: Caller,
    settings: SourceSettings,
    intake: Intake,
    batch_id: str,
    index: int,
    uid: str,
    item: dict[str, Any],
    decision: Decision,
    in_place: dict[tuple[int, str], bool],
) -> _Outcome:
    """§6.2 for one declared item, first failure wins."""
    found = await _document_by_uid(conn, uid)
    if (found and found[1]) or (not found and not item["new"]):
        return _Outcome.rejected("DOCUMENT_DELETED")
    if not found and await _live_document(conn, caller, item["document_id"], True):
        return _Outcome.rejected("STALE_DECLARATION")
    if (
        decision.outcome == "deny"
        or not found
        and not await _lock_resource(conn, item["resource_id"])
    ):
        return _Outcome.rejected("RESOURCE_NOT_FOUND")
    if not all(present for (i, _), present in in_place.items() if i == index):
        return _Outcome.rejected("FILES_MISSING")
    adopted = await adoption.current(conn, _main(item)["media_type"])
    if adopted is None:
        return _Outcome.rejected("UNSUPPORTED_FORMAT")
    document = found[0] if found else None
    order = _order(item, document.latest if document else None, settings.ordering)
    if not isinstance(order, Violation) and order in ("same", "newer"):
        assert document
        return await _same_content(conn, caller, document, item, batch_id, adopted, order)
    if order:
        return _Outcome.rejected(order)
    if document is None and not await _create_document(conn, caller, uid, item):
        return _Outcome.rejected("STALE_DECLARATION")
    files = [
        f
        | {
            "custody_ref": item["carried"].get(f["path"])
            or f"s3://{intake.store.bucket}/{source_key(uid, batch_id, index, f['sha256'])}"
        }
        for f in item["files"]
    ]
    srv = await _create_revision(conn, caller, uid, item, files)
    await apply_catalog(conn, uid, item)
    request_id, _ = await create_process_request(
        conn,
        tenant_id=caller.tenant_id,
        document_uid=uid,
        source_revision_id=srv,
        initiator="source",
        priority="normal",
        adopted_version=adopted[0],
        adoption_sequence=adopted[1],
        trace_id=caller.trace_id,
        batch_id=batch_id,
    )
    return _Outcome("queued", request_id=request_id, source_revision_id=srv)


async def view(pool: AsyncConnectionPool, caller: Caller, batch_id: str) -> dict[str, Any]:
    """§5.4: the batch, each item's status following its request; 404 when the Source has no
    such batch."""
    async with pool.connection() as conn:
        return await _view(conn, caller, batch_id)


async def _view(conn: AsyncConnection, caller: Caller, batch_id: str) -> dict[str, Any]:
    found = await _batch(conn, caller, batch_id)
    if found is None:
        raise _not_found()
    expired = found.overdue
    items, counts = [], {}
    for (
        index,
        document_id,
        uid,
        status,
        request_id,
        srv,
        error,
        stored,
        final_state,
        recorded,
    ) in await _items(conn, batch_id):
        if stored and status == "queued":  # the state its request shows (§5.4, §5.5)
            status = shown.state(stored, final_state, recorded)[0]
        if status == "declared" and (expired or found.state == "expired"):
            status = "expired"
        counts[status] = counts.get(status, 0) + 1
        entry = {
            "index": index,
            "document_id": document_id,
            "document_uid": uid,
            "status": status,
            "request_id": request_id,
            "source_revision_id": srv,
            "error": error,
        }
        items.append({k: v for k, v in entry.items() if v is not None})
    body = {
        "batch_id": batch_id,
        "state": "expired" if expired else found.state,
        "created_at": _at(found.created_at),
        "expires_at": _at(found.expires_at),
        "finalized_at": found.finalized_at and _at(found.finalized_at),
        "counts": counts,
        "items": items,
        "next_page_token": "",  # shortcut: a batch holds at most MAX_ITEMS, one page
    }
    return {k: v for k, v in body.items() if v is not None}


def _not_found() -> Refused:
    return Refused(404, "NOT_FOUND", "NOT_FOUND", "The Source has no such batch.")


def _expired() -> Refused:
    return Refused(409, "FAILED_PRECONDITION", "BATCH_EXPIRED", "The batch expired.")
