# Knowledge Platform Source API

**Status:** Contract companion. It explains the contract and adds none of its own: where it
and the [admission specification](../design/knowledge-platform-admission-spec.md) differ, the
specification wins. Written 2026-12-09 (#526) from what `dev` serves; every JSON response
below is checked against the real routes by a test.

This is the one document a backend developer needs to send documents to the Knowledge
Platform and follow what happens to them. It assumes no knowledge of the platform. Field
types, required fields and value lists are in [`openapi-v1.json`](openapi-v1.json), the
OpenAPI 3.1 document of the same routes; this document says what the calls are for, in what
order to make them, and what to do with each answer.

## Contents

1. [Terms](#1-terms)
2. [Who calls the API](#2-who-calls-the-api)
3. [Quick start](#3-quick-start)
4. [Conventions](#4-conventions)
5. [Submitting](#5-submitting): register a Resource, declare, upload, finalize, a Markdown document, a PDF document
6. [Following a request](#6-following-a-request)
   - [6.6 Scenarios and timelines](#66-scenarios-and-timelines): two state diagrams and eight situations step by step
7. [Documents](#7-documents): record, status, list
8. [Deleting a document](#8-deleting-a-document)
9. [Reading Canonical content](#9-reading-canonical-content)
10. [Errors and retries](#10-errors-and-retries)
11. [Limits](#11-limits)
12. [Stability](#12-stability): each route's stability, and the Python SDK `kp-sdk`
13. [Reporting a problem](#13-reporting-a-problem)

## 1. Terms

| Term | Meaning |
|---|---|
| Source | Your system: the one that holds documents and hands them to the platform. The platform gives it a credential; every call is made as the Source, never as an end user. |
| Resource | A group of documents with the same readers, named by your own key (for example a space or folder id). Whoever may read a Resource may read every document in it. Register each key before you use it. |
| Document | One of your documents, named by your `document_id`. The platform also gives it a `document_uid`; after you delete a document and submit the same `document_id` again, it is a new document with a new `document_uid`. |
| Version | One submitted state of a document: a `main` file (pilot: a PDF or a Markdown file) and any attachments, with your `source_version`. |
| Batch | One submission of up to 50 items (§11), each item one version of one document. A batch is declared, its files uploaded, and then finalized. |
| Request | The platform's work on one accepted version (`kind: process`) or on one deletion (`kind: delete`), named by `request_id`. You poll it to learn the outcome. |
| Canonical content | What processing makes of a version: the document's text, structure and images in one format, which you can read back (§9). |
| Projection | A downstream service the platform hands documents to, such as search (`retrieval`) or a wiki (`llm-wiki`). The platform configures which projections your Source has; a document is fully available once each of them serves it. Their names appear in responses. |
| Rejected version | A version that processing refused for a reason you can fix, such as a PDF that needs a password: its request is `failed` with `error.metadata.cause` `source` (§6.2). Not the same as a `rejected` item, which was refused at declaration or finalize and has no request. |
| Readiness | One word for whether a document can be found now (§7). |

## 2. Who calls the API

```mermaid
flowchart LR
  B["Browser"]
  subgraph yours["Your system (the Source)"]
    BE["Your backend<br/>holds the credential"]
  end
  subgraph kp["Knowledge Platform"]
    API["Source API /v1/"]
  end
  B -- "your own API and login<br/>file upload" --> BE
  BE -- "HTTPS, Authorization: Bearer credential<br/>JSON calls and file PUTs" --> API
```

- **Your backend calls the API; a browser never does.** The credential is a fixed bearer
  token: anyone who holds it acts as your Source, so it must not reach a browser. The API
  sends no CORS headers, and it does not know your end users.
- **Files go browser → your backend → platform.** Your backend receives the file in your
  own upload endpoint, computes its SHA-256 and size, declares it and sends its bytes with a
  `PUT` (§5).
- **Who may see what.** For content your backend reads through this API, the platform checks
  only that the credential is your Source's, so which end user sees which document is your
  backend's decision (§9, Authorization). In the pilot the platform also lets every reader of
  its search and wiki services read every registered Resource: anything you submit can be
  found there by any of their users.

The calls a submission makes, in order:

```mermaid
sequenceDiagram
  autonumber
  participant S as Your backend
  participant P as Source API
  S->>P: PUT /v1/resources/{key} (once per Resource, repeatable)
  P-->>S: 201 the first time, 200 after
  S->>P: POST /v1/batches (items: document_id, version, Resource key, each file's sha256 and size)
  P-->>S: 201 batch_id and, per item, uploads[]: the files to send
  loop each file in uploads[], in parallel if you like
    S->>P: PUT the upload url (Content-Length, the file's bytes)
    P-->>S: 204, or 400/422 if the bytes do not match the declaration
  end
  S->>P: POST /v1/batches/{batch_id}/finalize
  P-->>S: 202 per item: accepted with a request_id, unchanged, or rejected
  loop until the request is final
    S->>P: GET /v1/requests/{request_id}
    P-->>S: state: queued, processing, succeeded, failed or cancelled
  end
```

Processing happens in the background after finalize; nothing calls you back.

## 3. Quick start

What you need from the platform team before you start: the base URL (`https://kp.example`
below), your Source's credential with the scopes `submit` and `manage_relations`, and the
rest of §4's list (Before you start).

With curl. Each call reads the credential from the file `kp-auth` (`-H @kp-auth`, curl 7.55 or
later), so it is in no command's arguments, where `ps` shows it to anyone on the machine, and
not in your shell history. Make the file once: run this line alone, then type the credential
(it is not shown) and press Enter. `read` and `printf` are built into the shell, so the
credential is in no process's arguments, and the file is readable by you only:

```sh
read -rs KP_TOKEN && (umask 077; rm -f kp-auth; printf 'Authorization: Bearer %s\n' "$KP_TOKEN" > kp-auth); unset KP_TOKEN
```

Then:

```sh
# Prepare: the SHA-256 and size of the file
shasum -a 256 policy.pdf     # 64 hexadecimal characters
wc -c < policy.pdf           # bytes

# Once per Resource: register the key. 201 the first time, 200 after
curl -X PUT https://kp.example/v1/resources/hr-all -H @kp-auth

# 1. Declare. 201 with batch_id and items[0].uploads[0].url
curl -X POST https://kp.example/v1/batches \
  -H @kp-auth -H "Content-Type: application/json" \
  -d '{"items":[{"document_id":"hr:leave-policy","source_version":"1","resources":["hr-all"],
       "files":[{"path":"policy.pdf","role":"main","sha256":"9f2c…","size":18342,"media_type":"application/pdf"}]}]}'

# 2. Upload to the url the answer gave. 204
curl -X PUT "https://kp.example/v1/batches/bat_01H…/items/0/files/policy.pdf" \
  -H @kp-auth -H "Content-Type: application/pdf" \
  --data-binary @policy.pdf

# 3. Finalize. 202. An item whose status is neither unchanged nor rejected is accepted:
#    keep its request_id
curl -X POST https://kp.example/v1/batches/bat_01H…/finalize -H @kp-auth

# Then: poll the request until its state is succeeded, failed or cancelled
curl https://kp.example/v1/requests/req_01H… -H @kp-auth
```

The same in Python with [`httpx`](https://www.python-httpx.org/):

```python
import hashlib
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import httpx

BASE = "https://kp.example"
TOKEN = "…"  # from your secret store, never from a browser
FINAL = {"succeeded", "failed", "cancelled"}


def submit(path: Path, document_id: str, version: str, resource: str) -> str | None:
    """Sends one PDF; returns the request to follow: a new one, one already working on the same
    files, or for unchanged content the latest request of that version, platform redos not
    counted (None when it has none)."""
    data = path.read_bytes()
    with httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as kp:
        kp.put(f"/v1/resources/{quote(resource, safe='')}").raise_for_status()
        item = {
            "document_id": document_id,
            "source_version": version,
            "resources": [resource],
            "files": [{"path": path.name, "role": "main", "media_type": "application/pdf",
                       "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}],
        }
        declared = kp.post("/v1/batches", json={"items": [item]},
                           headers={"Idempotency-Key": str(uuid.uuid4())})
        declared.raise_for_status()  # 422 ALL_ITEMS_REJECTED: see the body's items[].error
        batch = declared.json()
        if batch["state"] == "finalized":  # nothing to upload: unchanged, or already queued
            return batch["items"][0].get("request_id")
        for upload in batch["items"][0]["uploads"]:
            if not upload["url"].startswith(BASE + "/"):
                raise RuntimeError("upload URL on another origin: do not send the credential")
            kp.put(upload["url"], content=data).raise_for_status()  # 204
        final = kp.post(f"/v1/batches/{batch['batch_id']}/finalize")
        final.raise_for_status()
        outcome = final.json()["items"][0]
        if outcome["status"] == "rejected":
            raise RuntimeError(outcome["error"])
        return outcome.get("request_id")


def wait(request_id: str, limit_s: float = 10 * 3600) -> dict:
    """Polls until the request is final; a long text document can take hours (§6.4)."""
    deadline = time.monotonic() + limit_s
    with httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}) as kp:
        delay = 2.0
        while time.monotonic() < deadline:
            request = kp.get(f"/v1/requests/{request_id}").raise_for_status().json()
            if request["state"] in FINAL:
                return request
            time.sleep(delay)
            delay = min(delay * 2, 30.0)
    raise TimeoutError(request_id)
```

The example has one file, so it uploads `data` for every entry of `uploads[]`; with
attachments, upload each file by its `path`. It retries nothing: §10 says which errors to
retry and how. When the API's certificate is signed by a private CA, both examples fail with
a certificate error until you give them that CA (§4, A private CA).

What you can leave out at first:

| Item | Why it can wait |
|---|---|
| `Idempotency-Key` | Optional. Without it, a repeated declaration makes another batch and uses quota again, but the same content is never accepted twice. |
| `title`, `source_url`, `metadata`, `uploaded_by` | Optional; they do not change processing. Sent later with the same files, the first three may not reach search and the wiki (§5.2). |
| `carried_over` | Not empty only when you resend a document with several files. |
| `GET /v1/documents/{document_id}/status` | The request tells you how one submission went. The document's status says whether it can be found now and which version each projection serves (§7). |
| `GET /v1/batches/{batch_id}` | The progress of a whole batch; not needed for one document. |

## 4. Conventions

**Browsing the API.** The platform serves an interactive view of its whole API at
`https://kp.example/docs` (Swagger UI) and `https://kp.example/redoc`. The routes for you are
the `/v1/` ones, which [`openapi-v1.json`](openapi-v1.json) holds alone; the view groups them
by this document's sections: Resources (§5.1), Submitting (§5), Requests (§6), Documents (§7,
§8) and Canonical content (§9). The groups named `Internal: …` are the platform's own
services, not for you. Swagger's
**Authorize** button takes your credential and sends it with each call you try: paste it only
on your own machine, never on a shared or public one, and close the page when done. It is a
tool for you, not a pattern for your product: the credential never goes into your frontend's
browser code (§2).

**Before you start.** Ask the platform team for:

- Your credential. It has one or more scopes: `submit` (send and delete documents, read
  batches, requests and the document list), `manage_relations` (register and delete
  Resources) and `read` (read Canonical content, §9). A call the credential has no scope for
  is `403 PERMISSION_DENIED`. A credential with `read` alone may also read one document's
  record and status (§7), and nothing else.
- Four settings, which no call returns: how versions are ordered (by
  `source_version` by default; a Source ordered by arrival omits `source_version`); whether
  it has a default Resource (by default it has none); the largest file the deployment accepts
  (50 MiB, 52,428,800 bytes, by default); and its projections (by default none, so a document with Canonical content stays
  `canonical_ready`, §7).
- Your `source_id`. No call takes it: the platform knows your Source from the credential.
  Quote it when you report a problem.
- When the API's TLS certificate is signed by a private CA: that CA's certificate, a PEM file.
  Without it every call fails with a certificate error (`CERTIFICATE_VERIFY_FAILED` in
  Python, `curl: (60) SSL certificate problem` in curl); how to give it to your client is
  below.
- If you will read Canonical content (§9): where to read the Canonical content specification,
  which defines its format.

**A private CA.** curl, httpx and `kp-sdk` trust the public CAs they know. When the API's
certificate is signed by a private CA, give each client that CA's certificate (`kp-ca.pem`
below). With curl, add `--cacert kp-ca.pem` to every curl call of this document:

```sh
curl --cacert kp-ca.pem https://kp.example/v1/resources -H @kp-auth
```

```python
import ssl

import httpx
import kp_sdk

trusted = ssl.create_default_context(cafile="kp-ca.pem")
# httpx, such as the quick start's client (§3)
kp = httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {TOKEN}"}, verify=trusted)
# kp-sdk (§12) has no verify parameter: give it an httpx transport that trusts the CA
sdk = kp_sdk.Client(BASE, TOKEN, transport=httpx.HTTPTransport(verify=trusted))
```

Or set the environment variable `SSL_CERT_FILE=kp-ca.pem` for the process before it makes a
client: httpx 0.28 then trusts that file for every client made with the default `verify`,
synchronous and asynchronous, `kp-sdk`'s included. Either way the client trusts only the CAs
in that file. `verify` and `transport` set it for one client; `SSL_CERT_FILE` sets it for the
whole process, since Python's `ssl` module reads the same variable: every client in the
process that uses Python's default trust, such as `urllib`, then trusts only that file too.
A client given `transport` ignores the proxy environment variables (`HTTPS_PROXY` and the
like); behind a proxy, use `SSL_CERT_FILE`, or name the proxy in the transport:
`httpx.HTTPTransport(verify=trusted, proxy="http://proxy.example:3128")`. Without the CA,
`kp-sdk` tries the call again as for a lost connection (about 30 seconds with the defaults)
and then raises `PlatformError` with `status` 0, `reason` `UNREACHABLE` and `message`
`ConnectError`; its `__cause__` is the `httpx.ConnectError`, whose message names the
certificate error.

| Item | Rule |
|---|---|
| Authentication | `Authorization: Bearer <credential>` on every call. Missing or unknown: `401 UNAUTHENTICATED`, before the body is read. The curl examples read the header from the file `kp-auth` (`-H @kp-auth`), made as §3 shows. |
| Format | JSON bodies (except a file upload), snake_case names. |
| Times | RFC 3339 in UTC, such as `2026-11-20T08:02:00Z`; the number of fractional digits varies. |
| Ids | `bat_…`, `req_…`, `doc_…`, `srv_…`, `crv_…` are opaque strings: store them, never parse them. |
| Unknown fields | Ignore them. Responses gain fields over time (§12). |
| Unknown values | An unknown `state` of a request or deletion means "not final yet". |
| Missing values | In the declare, finalize and batch answers a field without a value is left out; an empty list is a value: a `declared` item of the declare answer has `uploads` and `carried_over`, either of which may be `[]`. In request, document and list answers a field without a value is `null`. |
| Not yours | A batch, request or document of another Source is `404`, the same as one that does not exist. |
| Paging | `page_size`, `page_token` and `next_page_token`; an empty `next_page_token` is the last page. |
| Retry hints | `429` and `503` carry `Retry-After` in seconds. `503 CONTENT_MISSING` carries one too (an hour), but no retry repairs it (§10.2). |
| Tracing | Every answer of the platform carries `X-Trace-Id`; an error body carries the same value as `trace_id`. You may send a W3C `traceparent` header, and the platform then uses its trace id. A `502`, `503` or `504` without `X-Trace-Id` is a proxy's answer, not the platform's (§10.2). Which ids to keep, and how one finds a document in every log: §6.5. |

## 5. Submitting

### 5.1 Register a Resource: `PUT /v1/resources/{key}`

Needs `manage_relations`. The key is your own name for a group of documents with the same
readers: 1 to 200 characters, each an ASCII letter, digit, `-` or `_`, case-sensitive, so it
needs no URL encoding; another key is `400 INVALID_ARGUMENT`. This character rule waits for
the authorization service's own rule (#86): widening it is an additive change (§12),
narrowing it is not. The body may be left out, or carry a display `name` of up to 200 characters.

```sh
curl -X PUT https://kp.example/v1/resources/hr-all -H @kp-auth
```

The first call is `201` (its answer also carries a `change_id`, a record of the change for
the platform), a repeat `200`, so you may call it before every submission (the
credential then needs both `submit` and `manage_relations`). A document goes into a Resource
your Source registered; a key you did not register rejects the item (`RESOURCE_NOT_FOUND`).

Two obligations come with a key: every document in one Resource has the same readers, and a
key is never reused for a different set of readers. Put documents with fewer readers in a
Resource of their own.

`GET /v1/resources` lists your keys and `GET /v1/resources/{key}` reads one (either needs
`submit` or `manage_relations`), and
`DELETE /v1/resources/{key}` deletes one: `204`, or `409 RESOURCE_NOT_EMPTY` while a document
not yet deleted is in it. A repeated delete whose first `204` you missed is
`404 RESOURCE_NOT_FOUND`: treat it as deleted.

### 5.2 Declare: `POST /v1/batches`

Needs `submit`. You list the versions you want to submit, with each file's SHA-256 and size
but not its bytes; the platform checks its rules and answers which files to upload.

```sh
curl -X POST https://kp.example/v1/batches \
  -H @kp-auth \
  -H "Idempotency-Key: 7c9e4b1a-…" \
  -H "Content-Type: application/json" \
  --data @declare.json
```

`declare.json`, with every field an item can have:

<!-- request body -->
```json
{
  "items": [
    {
      "document_id": "hr:leave-policy",
      "source_version": "3",
      "title": "Leave policy",
      "source_url": "https://km.example/hr/leave-policy",
      "resources": ["hr-all"],
      "uploaded_by": "sso:user-1",
      "metadata": { "km_folder": "HR/Policies" },
      "files": [
        { "path": "policy.pdf", "role": "main", "sha256": "9f2c…", "size": 18342, "media_type": "application/pdf" },
        { "path": "assets/flow.png", "role": "attachment", "sha256": "1ab0…", "size": 220114, "media_type": "image/png" }
      ]
    }
  ]
}
```

The types are in the OpenAPI document (`DeclaredItem`, `DeclaredFile`). What each field means:

- **`document_id`**: your id of the document, used again to resend, read and delete it.
  1 to 256 characters of `A–Z a–z 0–9 - _ . ~ :`, case-sensitive, no `/`.
- **`source_version`**: a string holding an integer of up to 18 digits, or an RFC 3339 time
  with a zone, such as `"3"`. One document keeps to one of the two kinds. As a JSON number it
  makes the whole call `400`. A version below the latest recorded one is rejected
  (`STALE_SOURCE_VERSION`); the same version with different files is rejected
  (`VERSION_CONFLICT`) unless that version was a rejected version (§1). A
  higher version with the same files creates no new `source_revision_id`: the item is `unchanged` or
  `queued`, as any resend of the same files (below), and the platform records the higher
  number. A Source ordered by arrival leaves it out.
- **`resources`**: one registered key, in an array. Required for a new document unless your
  Source has a default Resource; an existing document keeps its Resource, so leave it out
  then. Another key for an existing document is `BINDING_CONFLICT`: moving a document is not
  possible yet.
- **`title`** (up to 1024 characters) and **`source_url`** (up to 2048 characters, not
  checked as a URL): catalog fields; a value sent replaces the stored one. Sent with
  the same files, a new value may not reach search and the wiki (below the item table).
- **`metadata`**: your own annotations, any JSON object. Sent, it replaces the whole stored
  object; `null` or left out keeps it; `{}` clears it. Sent with the same files, it may
  not reach search and the wiki (below the item table). Everyone who may read the document can
  read it, so put only what its readers may see. The size and number rules are in §11.
  Numbers come back as the platform stored them: integers as sent; decimals as the nearest
  double (`1E2` comes back as `100.0`), and a decimal of `1e16` or more written out in full
  without a fraction (`1e22` comes back as `10000000000000000000000`). Key order is not kept;
  of a repeated key the last wins.
- **`uploaded_by`**: who submitted it, as you say; recorded only, never used to authorize.
- **`files`**: every file of this version, `main` and attachments together, at most 1,000.
  All five fields of a file are required:
  - `path`: the file's relative path in the document, up to 1024 characters, unique, not
    starting with `/`, with no empty segment and no `..`. Spaces and non-ASCII characters
    are allowed. It becomes the last part of the upload URL.
  - `role`: exactly one `main`; the rest `attachment`. Of a PDF document the platform
    processes only the `main` file: its attachments are stored, and its Canonical content
    lists each in `source_files` by its `sha256`. A Markdown document's attachments: §5.5.
  - `sha256`: 64 hexadecimal characters. The platform uses it to tell whether the file
    changed, and checks the uploaded bytes against it.
  - `size`: bytes. A file over the limit is rejected at once; the upload's `Content-Length`
    must equal it.
  - `media_type`: the file's real type, up to 255 characters. Its letter case and parameters
    do not count, for the `main` file and every attachment: `Text/Markdown; charset=UTF-8` is
    `text/markdown`, and `IMAGE/PNG; x=1` is `image/png`, so a type with a parameter is checked
    as the type it names (`image/png; x=1` needs PNG bytes). The platform stores each type in
    that form, and the document's Canonical content lists it so in `source_files[].media_type`.
    The same files sent again with a type spelled otherwise are answered as any resend of the
    same files, `unchanged` or `queued` (below): whether files are the same is decided by
    `path` and `sha256`. The `main` file's type must be one
    the platform processes: in the pilot `application/pdf` or `text/markdown` (§5.5).
    Attachments may be any type, but the platform looks at the bytes of six it recognises (PDF,
    PNG, JPEG, GIF, WebP, TIFF), and those must be declared by their own name: a JPEG is
    `image/jpeg`, and `image/jpg` fails its upload.

The answer is `201`:

<!-- capture: declare -->
```json
{
  "batch_id": "bat_01K…",
  "state": "open",
  "expires_at": "2026-10-22T09:00:00Z",
  "items": [
    { "index": 0, "document_id": "hr:leave-policy", "document_uid": "doc_7f3…", "status": "declared",
      "uploads": [ { "path": "assets/flow.png", "method": "PUT", "url": "https://kp.example/v1/batches/bat_01K…/items/0/files/assets/flow.png" } ],
      "carried_over": ["policy.pdf"] }
  ]
}
```

The `document_uid` of a new document becomes its own once the item is accepted; a new
document declared again after an item that was never accepted may get another one. This
example is a resend where only the attachment changed: `uploads[]` lists only the files
that differ from the latest version, and `carried_over` the ones you need not send again.
Items come back in the order you sent them, `index` counting from 0. Each item's `status`:

| `status` | Meaning | Next |
|---|---|---|
| `declared` | Waiting for its files and finalize | Upload each file in `uploads[]`, then finalize. `uploads[]` may be empty (you only removed an attachment): upload nothing, but still finalize. |
| `unchanged` | Same files as the latest version, and `queued` does not apply: for example its request is `processing` with `phase` `projections`, or `succeeded`. `title`, `source_url` and `metadata` are updated, and a higher `source_version` is recorded. Search and the wiki may keep the old values of those three (below). Nothing is processed again. It carries the `request_id` of that version's latest request when there is one; platform redos are not counted (`initiator` `platform`, §6.1), so after the platform redoes the version you still get the request from before the redo. | Nothing to upload or finalize. It does not mean that version succeeded: if it was rejected, the same files are still `unchanged`. Nor does it mean the document is ready: its request may still be waiting for projections. Follow its `request_id`, or the document's status (§7). |
| `queued` | Same files as the latest version, and the request it names is `queued` or `processing` with `phase` `canonical`: either an earlier request of that version, yours or a re-run the platform started (§6.1), or a new one your resend started because the version failed with a platform-side error of §6.2's last row ("Anything else") and `retryable: true`. After `VERSION_WITHDRAWN`, do not resend: the platform re-runs the version itself (§6.2). A resend once that re-run exists names it. Before then it is `unchanged`, naming the withdrawn request, unless the version had already failed before, in which case it starts a new request. Carries `request_id`. `title`, `source_url` and `metadata` are updated, and a higher `source_version` is recorded. | Nothing to upload or finalize; follow `request_id`. |
| `rejected` | Refused, with `error` (§10) | Fix it and declare again. |

A resend of the same files, step by step: §6.6, scenario 3.

**A change of only `title`, `source_url` or `metadata`.** When you declare the same files
with new values, the platform stores them at once: `GET /v1/documents/{document_id}`
returns them (§7). That change alone is not handed to the projections, so search and the
wiki may go on showing the old values. Nothing in the item or in the document's status shows
this: `readiness` stays as it was, and a higher `source_version` you sent shows in every
`serving` row of that version, whether or not that projection has the new values.

New content sends them on: once its Canonical content is made, the platform hands the
document to each projection again, and a projection that uses these fields reads them if it
writes that version. A higher `source_version` with the same files is not new content. If an
old value must not stay where search and the wiki can show it, delete the document: a
projection removes these values with the document (§8 says what removal means and when it is
complete). You can then send it again; §6.2's last row ("Anything else") says what that
costs.

You need neither upload nor finalize when no item is `declared` (the answer's `state` is
then already `finalized`), or when every item is rejected: that is
`422 ALL_ITEMS_REJECTED`, no batch is created, and the body's `items` gives each item's
`error` (§10).

**Idempotency.** Send an `Idempotency-Key` (up to 255 characters, such as a UUID) and repeat
the same key and body when a declaration times out: within 24 hours you get the first answer
back, and while the first call is still running the repeat waits for it (or answers `429` or
`503`, which you retry the same way). "The same body" means the same items compared as parsed
JSON: key order and whitespace do not matter. The answer you get back is the first call's
status and body, as they were then: for the batch's current state, read
`GET /v1/batches/{batch_id}` or repeat finalize. Only the trace id is the repeat's own: its
`X-Trace-Id`, and the `trace_id` in the body of a repeated `422` (§4, Tracing). If you need
one trace id for both, send a `traceparent` with the same trace id on the first call and on
the repeat (§6.5): each answers with that trace id, even when the first answer never came. The same key with a
different body is `422 IDEMPOTENCY_KEY_REUSED`. `429` and `503` are not stored under the
key, so retry them with the same key; `422 ALL_ITEMS_REJECTED` is stored. A new declaration,
even with the same body, after you fixed something, takes a new key.

### 5.3 Upload: `PUT /v1/batches/{batch_id}/items/{index}/files/{path}`

Needs `submit`. One `PUT` per entry of `uploads[]`, in parallel if you like, to the entry's
`url` exactly as given: it is already URL-encoded. Do not build it yourself.

```sh
curl -X PUT "https://kp.example/v1/batches/bat_01K…/items/0/files/assets/flow.png" \
  -H @kp-auth \
  -H "Content-Type: image/png" \
  --data-binary @assets/flow.png
```

- The body is the file's raw bytes, the whole file in one request: no multipart form, no
  chunked transfer encoding, no resume.
- `Content-Length` is required and must equal the declared `size`; without it the answer is
  `411 LENGTH_REQUIRED`. curl and httpx send it for you.
- `Content-Type` is optional and ignored: the platform checks the bytes. Send
  `application/octet-stream` (as the OpenAPI document does) or the declared `media_type`;
  curl's `--data-binary` otherwise sends `application/x-www-form-urlencoded`, which is harmless
  but misleading in logs.
- The `url` should have the base URL's origin. If it does not, do not send your credential
  to it: treat it as an error.
- Uploads belong to their batch: a file sent in another batch does not count.

`204` with no body means the file is stored. A repeated `PUT` of the same file is `204`
again and changes nothing. A file that does not match its declaration is not kept:

| Answer | Cause | Next |
|---|---|---|
| `400 SIZE_MISMATCH` | `Content-Length` or the bytes received differ from `size` | Check the file; if it really changed, declare again. |
| `422 DIGEST_MISMATCH` | The SHA-256 differs from `sha256` | If the file is as declared and the transfer was corrupted, `PUT` the right bytes to the same `url`. If the file really changed, declare again. |
| `422 MEDIA_TYPE_MISMATCH` | The bytes are one of the six recognised types and the declaration names another, or the declaration names one of the six and the bytes are not it | Fix the declaration or the file, and declare again. |
| `404` | The path is not in `uploads[]` (a `carried_over` file included), or no such batch or item | That file needs no upload. |
| `409 BATCH_FINALIZED` | The batch is already finalized (for example a replayed declaration returned its earlier, `open` answer) | Repeat finalize or `GET /v1/batches/{batch_id}` to see the outcome; declare again only for new content. |
| `409 BATCH_EXPIRED` | 24 hours passed | Declare again. |
| `503 UNAVAILABLE`, a broken connection | Storage or database did not answer, or the connection dropped | Send the whole `PUT` again. The file may or may not be stored; sending it again is safe either way. |

A mismatch leaves the batch open: upload the right bytes, or let it expire and declare again.

### 5.4 Finalize: `POST /v1/batches/{batch_id}/finalize`

Needs `submit`, no body. Call it once every upload has answered `204`. It accepts the whole
batch in one transaction and answers `202`: once you have the `202`, nothing is lost or
accepted twice.

```sh
curl -X POST https://kp.example/v1/batches/bat_01K…/finalize \
  -H @kp-auth
```

The answer is the batch, the same shape as `GET /v1/batches/{batch_id}` (`BatchView`); this
example leaves out `created_at`, `expires_at`, `finalized_at`, `counts` and
`next_page_token`:

<!-- capture: finalize; omitted: created_at, expires_at, finalized_at, counts, next_page_token -->
```json
{
  "batch_id": "bat_01K…", "state": "finalized",
  "items": [
    { "index": 0, "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
      "status": "queued", "request_id": "req_01K…", "source_revision_id": "srv_01K…" }
  ]
}
```

Each item has one of three outcomes:

| Outcome | `status` | Next |
|---|---|---|
| Accepted | The state of its request: usually `queued`. When another batch's request for the same files is still `queued` or `processing` with `phase` `canonical`, the item follows that request and shows its state. Carries `request_id` and `source_revision_id`. | Keep `request_id` and follow it (§6). |
| Already the latest | `unchanged`, with `source_revision_id` and, when there is one, that version's latest `request_id`, platform redos not counted (§5.2). For example another batch sent the same files first, and its request has its Canonical content: it may still be waiting for projections (§5.2). | Nothing. Follow `request_id` if you want that version's outcome. |
| Rejected | `rejected`, with `error` | See §10. |

**The rule for "accepted":** `status` is neither `unchanged` nor `rejected`. Do not test for a
`request_id`: an `unchanged` item may have one too.

When every item is rejected (for example the only item's file was never uploaded), finalize
answers `422 ALL_ITEMS_REJECTED` with each item's `error`; the batch is closed (its `state`
is `finalized`, every item `rejected`), so fix and declare again. Finalize may be repeated: a repeat answers the batch as it is now, with the
same items and requests, each accepted item showing its request's current state. That is
also the answer when your first `202` was lost. A `503` leaves the batch open and unchanged:
retry after `Retry-After`. A batch not finalized within 24 hours of its declaration expires
(`409 BATCH_EXPIRED`): `GET /v1/batches/{batch_id}` then shows `state: expired` and each
`declared` item as `expired`. That route's `state` is `open`, `finalized` or `expired`, and its
items show `declared` before finalize, then their outcome, an accepted item following the
state of the request the batch gave it, at declaration or finalize. A later resend that
starts a new request, or the platform's re-run, does not show in the batch: to follow a
batch's documents, see §6.4.

### 5.5 A Markdown document

A Markdown document goes through the same three calls. Its `main` file is the Markdown file,
and every image file the text shows is an attachment of the same item. Declare the `main`
file's `media_type` as `text/markdown`. Letter case and parameters do not count (§5.2):
`text/markdown; charset=UTF-8` and `Text/Markdown` are `text/markdown`. The `charset` value is
not read; the file must be UTF-8 whatever it says (`ENCODING_UNSUPPORTED` below).

<!-- request body -->
```json
{
  "items": [
    {
      "document_id": "ops:gc-runbook",
      "source_version": "1",
      "resources": ["ops-all"],
      "files": [
        { "path": "gc.md", "role": "main", "sha256": "5d41…", "size": 8214, "media_type": "text/markdown" },
        { "path": "img/flow.png", "role": "attachment", "sha256": "1ab0…", "size": 220114, "media_type": "image/png" }
      ]
    }
  ]
}
```

Here `gc.md` shows the picture as `![The flow](img/flow.png)`.

- **The `main` file** is UTF-8 text; a leading byte order mark is allowed. The platform reads
  CommonMark and tables. It does not interpret other syntax (task lists, strikethrough,
  footnotes, math, admonitions): that text is kept as you wrote it. Front matter (`---` to
  `---`, starting on the file's first line) is left out of the content.
- **An image written as a path** must name one attachment of the item. The path is read
  from the directory of the `main` file's `path`; a leading `/` starts at the top of the
  item's files, and `.` and `..` segments are applied. The result must equal one
  attachment's `path` character for character, upper and lower case included. A
  percent-encoded character counts as the character it stands for, so `my%20img.png` names
  the attachment `my img.png`. Write a space as `%20`, or put the path in `<…>`: with a
  bare space, `![x](my img.png)` is not an image in CommonMark and stays text, with no
  error. A `?query`, a `#fragment` and a backslash are part of the name, not separators.
- **The image formats the platform reads** are PNG, JPEG, GIF (its first frame) and WebP,
  told by the attachment's declared `media_type`. An attachment in another format (SVG,
  TIFF, BMP) does not fail the document: its picture is in the content without an image
  and without a description.
- **An image written as a URL** is never fetched: anything that begins with a URI scheme
  (a letter, then letters, digits, `+`, `-` or `.`, then `:`, as in `https://…` or `data:…`)
  or with `//`. Its picture is in the content with that address, percent-encoded where a
  URL needs it, and no image. Send the image as an attachment and name it by path if readers
  need it. A file name with `:` in its first segment, such as `fig:1.png`, reads as a URL:
  rename the file.
- **An HTML `<img>`** is not a picture: the content keeps the HTML as text.
- **Other attachments** are stored and not processed: a file no image shows, and a file only
  a link points at. A linked Markdown file is not followed.

Today these checks run when the document is processed, not at declare or finalize. An item
that breaks one is accepted (`202`), and its request then ends `failed` with an `error`
whose `metadata.cause` is `source` (§6.2): fix the files and declare again. Only the first
failure is reported, so check every image path before you send. The `reason` values today,
which may grow:

| `reason` | What is wrong |
|---|---|
| `ATTACHMENT_MISSING` | An image's path names no attachment of the item, is empty, climbs above the top of the item's files, or does not percent-decode as UTF-8 |
| `ATTACHMENT_UNREADABLE` | An attachment an image shows cannot be decoded, for example a damaged file. (A file of another format than its `media_type` is already refused at upload, §5.3.) |
| `ENCODING_UNSUPPORTED` | The `main` file is not UTF-8 |
| `SIZE_LIMIT_EXCEEDED` | The `main` file is over its size limit |
| `IMAGE_LIMIT_EXCEEDED` | The text shows more distinct attachments, in a format the platform reads, than the limit |
| `PIXEL_LIMIT_EXCEEDED` | One image has more pixels than the limit |
| `NESTING_LIMIT_EXCEEDED` | Block quotes and list items are nested deeper than the limit |

The error's `metadata` also says where, for the person who fixes the file: `line` (the line
in the `main` file, as a string such as `"49"`), `target` (the image's path as written, for
`ATTACHMENT_MISSING`), `path` (the attachment, for `ATTACHMENT_UNREADABLE` and
`PIXEL_LIMIT_EXCEEDED`), and `limit` and `actual` for a limit. Show them to a person; do not build logic on them, as these keys may
change (§6.2).

The first three limits are each deployment's settings; ask the platform team before you rely
on a value. §11's rule that a provisional limit is never lowered does not cover them. A
raised limit applies to what you send from then on: a version that already failed is not
run again until the platform adopts a new method version, and the same files sent again are
`unchanged`. To have the same files processed before then, delete the document and send it
again (§8; §6.2's last row says what that costs). The defaults:

| Item | Default |
|---|---|
| `main` file | 5 MiB (5,242,880 bytes). This is below the file size limit of §11, so a larger Markdown file is accepted at declare and fails when it is processed. |
| Distinct attachments the text shows as images, in a format the platform reads | 100; attachments with the same `sha256` count once |
| Pixels of one image | 20 million |
| Nesting of block quotes and list items | 100 levels; the same in every deployment, and changed only with a new method version |

Markdown has been processed with real models up to a `main` file of about 1 MB. Larger
files, up to the limit, have only been run with a stand-in for the summary service: they
complete, but the summary's quality, time and cost at that size are not measured. Time and
cost follow the amount of text the summary reads, not the file's bytes.

Each picture's reference, the text read from it and its description are in the Canonical
content (§9). A picture that was not captured (a URL, or a format the platform does not
read) has `image` `null` and keeps what you wrote in `source_target`.

### 5.6 A PDF document

A PDF document goes through the same three calls. Its `main` file is the PDF, declared as
`application/pdf`. Only the `main` file is processed; attachments are stored (§5.2). The
file's size is checked at declare, against §11's file size (`FILE_TOO_LARGE`, §10.3).

Today the checks below run when the document is processed, not at declare or finalize. An
item that breaks one is accepted (`202`), and its request then ends `failed` with an `error`
whose `metadata.cause` is `source` and `retryable` is `false` (§6.2): fix the file and declare
again. Only the first failure is reported. The `reason` values today, which may grow:

| `reason` | What is wrong |
|---|---|
| `PASSWORD_REQUIRED` | The PDF needs a password to open |
| `CORRUPT_PDF` | The PDF cannot be opened or read, for example a damaged or cut-off file, or it has no pages |
| `PAGE_LIMIT_EXCEEDED` | The PDF has more pages than the limit |
| `PIXEL_LIMIT_EXCEEDED` | One page has more pixels than the limit, counted as the platform renders the page to read it |

For a limit, the error's `metadata` also has `limit` and `actual`, and for
`PIXEL_LIMIT_EXCEEDED` `page`, the page's number counted from 1 (a string such as `"2"`).
Show them to a person; do not build logic on them, as these keys may change (§6.2).

Both limits are each deployment's settings; ask the platform team before you rely on a value.
§11's rule that a provisional limit is never lowered does not cover them. A raised limit
applies to what you send from then on: a version that already failed is not run again until
the platform adopts a new method version, and the same files sent again are `unchanged`. To
have the same file processed before then, delete the document and send it again (§8; §6.2's
last row says what that costs). The defaults:

| Item | Default |
|---|---|
| Pages | 64 |
| Pixels of one page | 20 million. The page is rendered at 144 dpi, so its pixels are its width × height in points (1/72 inch) × 4, and the limit is a page of about 5,000,000 square points (0.62 m²). A1 (594 × 841 mm, about 16 million pixels) and smaller sizes fit; A0 (841 × 1189 mm, about 32 million) does not. An A4 or US Letter page is about 2 million. |

## 6. Following a request

`GET /v1/requests/{request_id}` needs `submit`. Poll it until `state` is final.

```sh
curl https://kp.example/v1/requests/req_01J… -H @kp-auth
```

An example: version 2 has its Canonical content; one projection serves it and the other
reported a failure. The fields are `RequestView` in the OpenAPI document.

<!-- capture: request-row-failed -->
```json
{
  "request_id": "req_01J…", "kind": "process", "state": "processing", "phase": "projections",
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "source_revision_id": "srv_01J…", "source_version": "2",
  "initiator": "source", "retry_of": null, "retried_by": null, "batch_id": "bat_01J…",
  "created_at": "2026-10-15T09:10:00Z", "updated_at": "2026-10-15T09:13:00Z", "terminal_at": null,
  "error": null,
  "projections": [
    { "projection": "retrieval", "state": "served", "error": null, "taken_at": null, "details": null },
    { "projection": "llm-wiki", "state": "failed",
      "error": { "domain": "llm-wiki", "reason": "SYNTHESIS_FAILED",
                 "message": "Processing failed for a platform reason; the platform owner is alerted.",
                 "retryable": true, "metadata": { "cause": "platform" },
                 "occurred_at": "2026-10-15T09:14:00Z" },
      "taken_at": "2026-10-15T09:12:00Z",
      "details": null }
  ],
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "details": { "attempt_id": "run-a", "seq": 2, "stage": "finalize", "progress": null }
}
```

### 6.1 States

`succeeded`, `failed` and `cancelled` are final: once shown, they never change.

| `state` | `phase` | Meaning | Next |
|---|---|---|---|
| `queued` | `null` | Accepted; processing has not started, or has not reported yet. The usual state in finalize's `202`. From processing's first report on, time spent waiting for processing capacity shows as `processing` / `canonical`, not `queued`. | Keep polling. |
| `processing` | `canonical` | Making the Canonical content. | Keep polling. |
| `processing` | `projections` | The Canonical content exists and can be read; the platform waits for your projections to serve this version. This phase has no time limit. | If you need only the Canonical content, stop here. Otherwise keep polling. |
| `succeeded` | `null` | Canonical content made, and every projection serves this version (or a later one) or chose not to take the document. | Done. If a row is `skipped` with an error whose `metadata.cause` is `source`, the fix is yours (§6.3). |
| `failed` | `null` | Either no Canonical content was made, or it was, but a projection kept failing or never answered and the platform stopped handing it this version (`PROJECTION_RETRIES_EXHAUSTED`). The reason is in `error`. | See §6.2. |
| `cancelled` | `null` | The document was deleted before this request ended. No `error`. | Nothing. Declaring again creates a new document; do it only if you still want one. |

A request of a deletion (`kind: delete`) is §8.

How a request moves between these states, and what you see at each step of eight common
situations: §6.6.

`trace_id` is the trace id of the call that created the request: your finalize, your
declaration that resent the same files after a retryable failure (§6.2), or your `DELETE`; a
request the platform started has the platform's own. `initiator` is `source` for your submissions, `operator` when the platform's scan re-runs
content without an outcome, and `platform` when the platform redoes a version because its
processing method changed. `retried_by` names the next request for the same version (your
resend or the platform's re-run), and `retry_of` the failed request your resend of the same
content replaced, after a retryable failure. `batch_id` is the batch whose declaration or
finalize made the request; `null` for a request the platform started and for a deletion.
`terminal_at` is when the request became final. `details` is where processing last reported
in `phase` `canonical`, `null` before its first report and again when processing restarts;
in the `projections` phase it stays as it was, and each projection's progress is on its row
(§6.3). Its `stage` and `progress` (`null`, or `done` of `total` `unit`s, such as 10 of 50
`pages`) are for display only: do not decide a state on them. A `null` `progress` means the
stage has no count to report, not that nothing is done: `enrich` reports no count when it
starts and may go without one for long; a stall shows only as `error.reason` (§6.4). Stage
names and progress units may change. Within one request the unit can change from one report
to the next, `done` can go back, and it need not reach `total`. Its other fields,
`attempt_id` and `seq`, are the platform's: do not rely on them.

### 6.2 What a `failed` request means, and who acts

A `failed` request that made no Canonical content changes nothing: the document keeps its
earlier content, and the projections keep serving what they served. Take the **first** row
that matches `error`:

| `error` | Meaning | Next |
|---|---|---|
| `reason` is `DOCUMENT_DELETED` | The document was deleted before processing began (only requests that ended this way before a platform upgrade). | Nothing. |
| `metadata.cause` is `source` | This version cannot be processed as sent, for example a PDF that needs a password. The reasons a file is refused for: §5.5 for Markdown, §5.6 for a PDF. | Read `reason` and `message`, fix the file and declare again; the rejected version's `source_version` may be reused. |
| `reason` is `VERSION_WITHDRAWN` | The platform withdrew the method version that processed it. | Nothing, and no resend. Within 5 minutes the platform re-runs it in a new request: follow `retried_by`, or the document status's `latest.request_id`. |
| `reason` is `NO_CANONICAL_REVISION` | Processing reported success but made no Canonical content. | Nothing, and no resend: the platform re-runs it, at once when the method version is withdrawn, otherwise once each time it adopts a new method version. |
| `reason` is `PROJECTION_RETRIES_EXHAUSTED` | The Canonical content was made and is the document's current content, but a projection failed or stayed silent until the platform stopped; that row's `error` says why. | If that row's `metadata.cause` is `source`, send new content. Otherwise nothing: its team is alerted, and the document's status shows when it serves the document; this request stays `failed`. The same files sent again are `unchanged`, use quota and re-run nothing: to start over, send new content, or delete the document and send it again. |
| Anything else | A platform-side failure; the platform owner is alerted. `message` is a fixed English sentence. | Nothing: the platform re-runs it in a new request; follow `retried_by`, or the document status's `latest.request_id`. With `retryable: true` it retries at intervals growing from 10 minutes to an hour; with `false` it re-runs once after it adopts a new method version. To retry sooner, declare the same files again: a retryable failure gives a `queued` item with a new `request_id`; a non-retryable one is `unchanged`. If you cannot wait for a non-retryable one, there are two ways, and either may fail the same way. Send new content (with a higher `source_version`, if you send versions): the platform keeps its results per document and reuses them for the parts that did not change, so this helps only when the failing part changed. Or delete the document and send it again (§8), which reuses nothing. A deletion cannot be undone: the document's earlier content can no longer be read, and each projection stops serving it once it has removed it. What you send again is a new document, with a new `document_uid`: declare it with its `resources`, `title`, `source_url` and `metadata`. Quote `error.support_ref` if you report it. |

**The rule:** an error whose `metadata.cause` is `source` is yours to fix (except
`DOCUMENT_DELETED`); any other error is the platform's or a projection team's, and you need
do nothing. A projection row's `error` follows the same rule.

The fields of `error`: `domain` (which component reported it), `reason` (a code; processing
adds new ones over time, so do not keep a closed list), `message` (for a person: it may be
reworded and may use the platform's own terms, so never decide on it), `retryable` (whether
the same method may succeed on a retry), `metadata.cause` (`source` or not; other keys are the
platform's and may change, such as `category`, processing's own class of the failure, and
§5.5's `line`: a person may read them, code should not rely on them), and, when present,
`support_ref` and `occurred_at`. Every value in `metadata` is a string, a number too
(`"line": "49"`).

### 6.3 Projection rows

Once the Canonical content exists, `projections` has a row for each of your projections. It
is empty before that, and on a request that made no Canonical content.

| Row `state` | Meaning | Final for that projection |
|---|---|---|
| `served` | It serves this version, or a later one. | Yes |
| `skipped` | It chose not to take this document; `error` says why. | Yes |
| `failed` | It reported a failure. The platform hands it the document again; a team acts unless `metadata.cause` is `source`. After the projection's configured number of attempts (8 by default) all fail or go unanswered, the platform stops: the row's `retryable` turns `false`, and if the last attempt went unanswered the `error` is the platform's `PROGRESS_STALLED`. | Only once the platform stopped |
| `waiting` | It has no answer yet. A projection that took the document and did not answer within its own time limit shows `PROGRESS_STALLED` until it reports. | No |

Once every row is final, the request becomes `succeeded` (all `skipped` included), or `failed`
if one of the rows is a stopped `failed`; it becomes `succeeded` right after the Canonical content if
your Source has no projections. The platform checks this when a projection reports and
every 5 minutes, so the request turns final at the latest at the next check after its last
row does. After that the rows do not change; later changes show in the document's status.

`taken_at` is when the projection last took this version (or a later one), for display only;
it is `null` on a `served` row and whenever the platform has no such record. It does not
prove the projection is working: one that broke after taking the document looks the same
until its time limit passes and the row shows `PROGRESS_STALLED`. `details` is the
projection's last reported `stage` and `progress`, for display only. They are the
projection's own words, which the platform does not interpret: a stage may share a name
with a platform state, such as `queued`, and say nothing about the request's state; a
projection that handles several documents together may count that group, not this document.
It is the last report, not what the projection is doing now: it stays after that piece of
work ends, and is `null` on a `served` row. The same request a moment earlier,
while `llm-wiki` had taken the document and not yet reported:

<!-- capture: request-row-taken -->
```json
{
  "request_id": "req_01J…", "kind": "process", "state": "processing", "phase": "projections",
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "source_revision_id": "srv_01J…", "source_version": "2",
  "initiator": "source", "retry_of": null, "retried_by": null, "batch_id": "bat_01J…",
  "created_at": "2026-10-15T09:10:00Z", "updated_at": "2026-10-15T09:13:00Z", "terminal_at": null,
  "error": null,
  "projections": [
    { "projection": "retrieval", "state": "served", "error": null, "taken_at": null, "details": null },
    { "projection": "llm-wiki", "state": "waiting", "error": null,
      "taken_at": "2026-10-15T09:12:00Z", "details": null }
  ],
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736",
  "details": { "attempt_id": "run-a", "seq": 2, "stage": "finalize", "progress": null }
}
```

**A newer version while a projection works on an older one** is scenario 4 of §6.6.

### 6.4 Polling

- **Interval:** nothing is required. Start at a few seconds and grow to about 30 seconds.
  This is advice, not a measured value. Polling uses no quota.
- **How long:** no processing time is promised. It grows with the amount of text in the
  document, not with its size in bytes, and with how many documents are ahead of it. While
  the platform already processes as many documents as it runs at once, a new request stays
  `queued`, without `PROGRESS_STALLED`; once processing has reported, waiting for capacity
  shows as `processing` / `canonical` (§6.1). A long text document can take hours, so give
  polling a total limit of hours, not minutes (10 hours for the largest text documents).
- **Stalls:** a request that has started and stops reporting for too long shows
  `error.reason` `PROGRESS_STALLED` (`metadata.cause` `platform`) while staying `queued` or
  `processing`. The platform owner is alerted and you do nothing; the next report clears it.
  In `phase: canonical` it may also mean only that the request waits behind many other
  documents; you still do nothing.
  A `queued` or `phase: canonical` request without that error is still progressing normally.
  The `projections` phase has no time limit.
- **Many documents:** for an overview, poll each document's status, or the document list
  (§7), and read the request only of the document a user opens. A batch does not follow
  later requests (§5.4).
- **Retention:** a request answers `404` 30 days after it became final. A request still
  waiting for projections never expires. A batch answers `404` 30 days after all its items
  are final: an item whose status follows its request when that request is final, an
  `expired` item at the batch's `expires_at`, and a `rejected` or `unchanged` item when the
  batch gave it that status. So a batch, an expired one included, stays while a request it
  holds is not final, and answers `404` no earlier than a request it made: a request you can
  read names a batch you can read. The batch's `404` is not built yet, and until it is a batch stays readable.

### 6.5 One document end to end

The ids below name a document's way from your declaration to a projection. All but
`trace_id` come in the answers you already read. On the platform's log lines:

- a line of one of your calls carries that call's `trace_id`;
- a line of a request's processing carries the request's `request_id`, `document_uid`,
  `source_revision_id` and `trace_id`: the lines of its workflow, and the lines each of its
  steps writes in the step's own task or in a thread the step hands work to. A library's own
  threads, such as the PDF parser's page threads, carry none of them;
- a line recording a status report of the processing carries the `request_id`, not the other
  three: its `trace_id` is the report call's own;
- a line of a handoff call to a projection carries the call's `trace_id` and, for each item in
  its `items`, the item's `document_uid`.

So `request_id` is the pivot: a version's processing lines, found by its `document_uid` and
`source_revision_id`, name the `request_id`, and the `request_id` finds the rest of that
processing, its status reports included. A projection's team that uses the platform's SDK and
lets its INFO lines through logs each document it is handed with its `document_uid`,
`source_revision_id` and `canonical_revision_id`.

| Id | Names | Made | Where you see it |
|---|---|---|---|
| `trace_id` | One call, or every call that sent the same `traceparent` trace id (below) | By the platform for each call, or taken from your `traceparent` | The `X-Trace-Id` of each answer of the platform, an error body's `trace_id`, and a request's `trace_id`: the call that created it (§6.1) |
| `batch_id` | One declaration and its files | At declare | The declare and finalize answers, `GET /v1/batches/{batch_id}`, the request |
| `document_uid` | One document, for as long as it exists. The same `document_id` sent again after a deletion is a new document with a new one | At declare; it is the document's own once an item is accepted (§5.2) | Declare, finalize, the batch, the request, the record, the status, the list, `X-Document-Uid` of a content read by `document_id`, the content's `revision.document_uid`, and a projection's results (§9) |
| `source_revision_id` | One version's files: a new one each time the files change. An `unchanged` or `queued` item names the latest one | At finalize | Finalize (accepted and `unchanged` items), the batch, the request, the content's `revision.source_revision_id`. Not in the declare answer |
| `request_id` | The platform's work on one version, or one deletion. One version may have several: a resend after a retryable failure, a re-run of the platform's (§6.2) | When the work is accepted | Declare (`unchanged` and `queued` items), finalize, the batch, the request, the status's `latest.request_id`, the delete answer (§8), the content's `revision.request_id` |
| `canonical_revision_id` | The Canonical content one request made of a version | When that content is accepted | The status's `canonical.canonical_revision_id`, a current read's `X-Canonical-Revision-Id`, the content's `revision.canonical_revision_id` (§9). Only while it is the current content: no answer names it once a later version replaces it |

**What to keep from each call.** Log these in your own backend; none of them is a secret.

| Call | Keep |
|---|---|
| Declare | Its `X-Trace-Id` and the `batch_id`; for each item, its `index`, `document_uid` and `status`, and `request_id` when it has one. An `unchanged` or `queued` item has no `source_revision_id` here: read it from its request (§6) or `GET /v1/batches/{batch_id}`, since no finalize follows when no item is `declared` (§5.2) |
| Each upload | Its `X-Trace-Id`, with the `batch_id` and the item's `index` |
| Finalize | Its `X-Trace-Id`; for each item, its `document_uid`, `status`, `source_revision_id` and `request_id` |
| A request you poll | Its final `state`; when failed, `error.reason` and `error.support_ref` |
| A content read (§9) | Its `X-Canonical-Revision-Id`, the only way to name that content once a later version replaces it |
| `DELETE` | Its `X-Trace-Id` and the answer's `request_id` (§8) |
| A call that failed | Its `X-Trace-Id`; an answer without one came from a proxy (§10.2) |

**Which key finds what.**

| To find | Key |
|---|---|
| Everything about one document | `document_uid` |
| One version: its processing, its Canonical content and what each projection did with it | `document_uid` and `source_revision_id` |
| One processing of a version | `request_id` |
| One call, or the calls that sent one `traceparent` trace id | `trace_id` |

From a finalize answer: follow the item's `request_id` (§6). Once the status's
`canonical.state` is `ready` or `stale`, its `canonical.canonical_revision_id` names the
current Canonical content; it is your version's while the content's
`revision.source_revision_id` is the item's, since a later version replaces it, and from then
on only the `X-Canonical-Revision-Id` you kept names it. To report a problem with a document,
quote its `document_uid` and `source_revision_id` (§13): the platform team finds that
version's processing lines by them and, through their `request_id`, the rest of the
processing's lines; it finds the platform's handoffs of the document to each projection
by its `document_uid`; a projection's team finds its lines by the `document_uid`, and the
version by the `source_revision_id` on the SDK's line for each document it is handed. A
deletion has no `source_revision_id`: use the `document_uid` alone.

**`traceparent`.** Without it every call has its own `trace_id`, and a request has the one of
the call that created it. To give the calls of one batch a single trace id, send the same
trace id on its declaration, its uploads and its finalize, each with its own parent id:

```sh
TRACE=$(openssl rand -hex 16)   # 32 lowercase hexadecimal characters, not all zeros
curl -X POST https://kp.example/v1/batches/bat_01K…/finalize \
  -H @kp-auth \
  -H "traceparent: 00-$TRACE-$(openssl rand -hex 8)-01"
```

The platform then answers `X-Trace-Id: $TRACE` on each of them, writes it on its log lines of
those calls, and records it as the `trace_id` of each request those calls create, which its
processing lines carry. An item that follows a request another call created (§5.4) keeps that
call's. The platform uses the header for nothing else. A header that is not valid W3C Trace
Context (upper-case letters, an all-zero id, a wrong length) is ignored and the call gets an
id of its own; `X-Trace-Id` shows the one used.

**`kp-sdk`** logs what this section asks you to keep from the declaration, the uploads and
finalize, with no code of yours: for each of these calls the platform answers with success, one
line per item of the declare and finalize answers and one per uploaded file, on the Python
logger `kp_sdk` at INFO, which your logging configuration has to let through. A call that ends
in `PlatformError` has its `trace_id` on the exception (and on a `refused:` line at WARNING when
the platform or a proxy answered): `None` when no answer came or the answer had no `X-Trace-Id`
(§10.2). It does not poll, read content or delete, so the other rows are yours.

```text
declare: trace_id=… batch_id=bat_… index=0 document_uid=doc_… status=declared
upload: trace_id=… batch_id=bat_… index=0 document_uid=doc_…
finalize: trace_id=… batch_id=bat_… index=0 document_uid=doc_… status=queued source_revision_id=srv_… request_id=req_…
```

It logs no `document_id`, file path or URL, and sends no `traceparent`. The `httpx` library it
uses logs each request's URL at INFO, an upload's file path included: keep the `httpx` logger at
`WARNING` when you let INFO through.

### 6.6 Scenarios and timelines

The tables of §5.2, §5.4, §6.1, §6.3, §7 and §8 define each value. This section puts them side
by side: for eight situations, what you see at each step and what you do. It adds no rule:
each scenario names the sections it follows, and those sections win. Scenario 4 holds what
§6.3 used to say about a newer version while a projection works on an older one.

**How a `process` request moves** (§6.1):

```mermaid
stateDiagram-v2
  direction LR
  state "Making the Canonical content" as making {
    state "queued" as q
    state "processing / canonical" as c
    [*] --> q
    q --> c
  }
  state "processing / projections" as p
  state "succeeded" as ok
  state "failed" as fail
  state "cancelled" as canc
  [*] --> making: you finalize, you resend after a retryable failure, or the platform re-runs or redoes it
  making --> p: Canonical content made
  making --> ok: Canonical content made, and every row is already final (no projections, or they serve this or a later version)
  making --> fail: no Canonical content (§6.2)
  p --> ok: every row final, none a stopped failed
  p --> fail: every row final, one a failed the platform stopped at (PROJECTION_RETRIES_EXHAUSTED)
  making --> canc: you delete the document
  p --> canc: you delete the document
```

`succeeded`, `failed` and `cancelled` never change. A retry is a new request, never the same
one again. A deletion's own request (§8) shows `processing`, then `succeeded`.

**How a document's `readiness` moves** (§7):

```mermaid
stateDiagram-v2
  state "Not deleted" as live {
    state "not_ready" as nr
    state "canonical_ready" as cr
    state "partially_ready" as pr
    state "ready_stale" as rs
    state "ready" as rd
    [*] --> nr
    nr --> cr: Canonical content made
    cr --> pr: a projection serves it, another not yet
    cr --> rd: every projection serves the latest version
    pr --> rd: the last projection serves the latest version
    pr --> rs: the last projection serves it, one an older version
    cr --> rs: every projection serves it, one an older version
    rd --> rs: you finalize a newer version
    rs --> rd: every projection serves the latest version
    rd --> pr: a projection is added to your Source
    rs --> pr: a projection is added to your Source
  }
  state "deleting" as dg
  state "deleted" as dd
  [*] --> live: your first finalize
  live --> dg: you delete the document
  dg --> dd: no projection can find it
```

A document whose Source has no projections stays `canonical_ready` once it has content.
`withdrawn` does not occur in the pilot.

**How to read the tables.** The examples have two projections, `retrieval` and `llm-wiki`;
yours are the ones the platform team configured (§4). A request's projection rows are its
`projections` (§6.3): "none yet" means the list is empty. "(no call)" means you made no call
that returns an item in that step. A poll shows one moment, so you may not see every step: a
short one, such as `queued`, can pass between two polls. No step has a
promised duration beyond the limits named below (§6.4).

#### Scenario 1: one submission, from `queued` to `ready`

Follows §5.4, §6.1, §6.3 and §7. A new document, version 1.

| Step | Item `status` | Request | `readiness` | `retrieval` row | `llm-wiki` row | You |
|---|---|---|---|---|---|---|
| You declare (§5.2) | `declared` | none yet | none yet: the document exists from your first finalize, so its status is `404` | none yet | none yet | Upload each file, then finalize. |
| You finalize | `queued`, with `request_id` | `queued` | `not_ready` | none yet | none yet | Keep the `request_id` and poll it (§6.4). |
| Processing starts | (no call) | `processing` / `canonical` | `not_ready` | none yet | none yet | Keep polling. |
| The Canonical content is made | (no call) | `processing` / `projections` | `canonical_ready` | `waiting` | `waiting` | Read the content now if you need it (§9; needs the `read` scope). Otherwise keep polling. |
| One projection serves it | (no call) | `processing` / `projections` | `partially_ready` | `served` | `waiting` | Keep polling (scenario 2). |
| Both serve it | (no call) | `succeeded` | `ready` | `served` | `served` | Done. |

A request whose rows are all final turns final at the latest at the platform's next check,
every 5 minutes (§6.3).

#### Scenario 2: one projection serves it, the other still writes

Follows §6.3 (`taken_at`, `details`) and §7 (`partially_ready`).

| Step | Item `status` | Request | `readiness` | `retrieval` row | `llm-wiki` row | You |
|---|---|---|---|---|---|---|
| The Canonical content is made | (no call) | `processing` / `projections` | `canonical_ready` | `waiting` | `waiting`, `taken_at` `null` | Nothing. |
| `llm-wiki` takes the document | (no call) | `processing` / `projections` | `canonical_ready` | `waiting` | `waiting`, `taken_at` set | Nothing. |
| `retrieval` serves it | (no call) | `processing` / `projections` | `partially_ready`; `canonical.state` is `ready` | `served` | `waiting`, `taken_at` set; `details` may show its stage | Nothing. The document can be found in `retrieval` now. Keep polling if you need `llm-wiki`. |
| `llm-wiki` serves it | (no call) | `succeeded` | `ready` | `served` | `served`, `taken_at` `null` | Done. |

`taken_at` and `details` are for display only. A `taken_at` does not prove the projection is
still working: scenario 8 is one that took the document and went silent.

#### Scenario 3: you send the same files again

Follows §5.2 (the item table) and §6.2. Version 1 was finalized; its request is R.

| Step | Item `status` | Request R | `readiness` | `retrieval` row | `llm-wiki` row | You |
|---|---|---|---|---|---|---|
| R is `queued` or `processing` / `canonical`, and you declare the same files | `queued`, with R's `request_id`. The answer's `state` is `finalized` and there is no `uploads[]` | as it was | as it was (`not_ready` for a new document) | none yet | none yet | Nothing to upload or finalize. Follow R. |
| R is `processing` / `projections` or `succeeded`, and you declare the same files | `unchanged`, with R's `request_id` | as it was | as it was | as it was | as it was | Nothing to upload or finalize. `unchanged` does not mean `ready`: follow R, or the document's status. |

- Neither resend creates a request: the status's `latest.request_id` stays R.
- In both, the `title`, `source_url` and `metadata` you sent are applied, and a higher
  `source_version` is recorded. After an `unchanged` resend, search and the wiki may keep
  their old values (§5.2).
- Each resend uses declaration quota, except an `unchanged` item after a rejected version or
  after processing failed with `retryable: false` (§11). After `PROJECTION_RETRIES_EXHAUSTED`
  it uses quota (§6.2).
- If R `failed` with an error of §6.2's last row ("Anything else") and `retryable: true`, the
  same files give `queued` with a new `request_id` (§6.2). After a rejected version or a
  failure that is not retryable, they give `unchanged`. After `VERSION_WITHDRAWN`, do not
  resend: the platform re-runs it (§6.2).

#### Scenario 4: a newer version while a projection works on an older one

Follows §6.3 and §7. Version 1 is the document's first. A projection, here `llm-wiki`, has
taken version 1 and is still working on it when version 2 gets its Canonical content. Its round on version 1 still lands, and
version 2 is handed to it afterwards. R1 is version 1's request, R2 version 2's.

| Step | Item `status` | R1 and its rows | R2 and its rows | `readiness` | You |
|---|---|---|---|---|---|
| `llm-wiki` works on version 1 | (no call) | `processing` / `projections`; `retrieval` `served`, `llm-wiki` `waiting` with `taken_at` | none yet | `partially_ready` | Nothing. |
| You finalize version 2 | `queued`, with R2's `request_id` | as it was | `queued`; rows none yet | `partially_ready` | Follow R2. |
| Version 2's Canonical content is made | (no call) | as it was | `processing` / `projections`; `retrieval` `waiting`, then `served`; `llm-wiki` `waiting`, `taken_at` `null`, `details` `null` | `partially_ready`; `canonical.state` `ready` | Nothing. |
| `llm-wiki` reports version 1 written | (no call) | `succeeded`; both rows `served` | as it was: `llm-wiki` `waiting` | `ready_stale`; `serving` shows `llm-wiki` `stale` with version 1 | Nothing. Version 1 can be found in `llm-wiki`. |
| `llm-wiki` takes version 2 | (no call) | as it was | `llm-wiki` `waiting`, `taken_at` set | `ready_stale` | Nothing. |
| `llm-wiki` writes version 2 | (no call) | as it was | `succeeded`; both rows `served` | `ready` | Done. |

- **The older version can be found first.** R1 turns `succeeded` when its last row is final,
  without waiting for version 2. With other projections, `readiness` is what §7 gives:
  `ready_stale` once every projection serves some version, `partially_ready` before.
- **The newer version is at most one round late.** At worst, counted from the moment its
  Canonical content is accepted (not from when you submitted it): the projection's own time
  limit (longer if its team raises that limit meanwhile), plus the time allowed for one write
  (at most 300 seconds), plus its round on the newer version.
- If the projection goes silent on the older round past its time limit, the rows of both
  requests show `PROGRESS_STALLED` until it next reports. When the platform itself ends the
  older round to hand over the newer version, no error shows.
- If the projection reports the older round `failed`, the older request's row is `failed`
  and not final; the newer request's row does not show that failure. If it reports that it
  chose not to write the older version, no row turns `skipped`: the older request keeps
  waiting and turns final together with the newer one.

You do nothing in any of these cases: once the newer version is written, the document is
`ready`.

#### Scenario 5: a newer version while the older one is still in canonical processing

Follows §6.1, §6.3 ("or a later one") and §7; the order rule is the
[admission specification](../design/knowledge-platform-admission-spec.md)'s §3, Canonical
Acceptance. A new document. R1 is version 1's request, R2 version 2's.

| Step | Item `status` | R1 and its rows | R2 and its rows | `readiness` | You |
|---|---|---|---|---|---|
| You finalize version 1 | `queued`, with R1's `request_id` | `queued`, then `processing` / `canonical`; rows none yet | none yet | `not_ready` | Follow R1. |
| You finalize version 2 while R1 is in canonical processing | `queued`, with R2's `request_id` | as it was | `queued`; rows none yet | `not_ready` | Follow R2. R1 is not cancelled: both versions are processed. |
| Both are processed, in either order | (no call) | `processing` / `canonical`, then `processing` / `projections`, or straight to `succeeded` when every projection already serves version 2 | `processing` / `canonical`, then `processing` / `projections` | `canonical_ready` from the first Canonical content on, then what §7 gives | Nothing. |
| Every projection serves version 2 | (no call) | `succeeded`; both rows `served` | `succeeded`; both rows `served` | `ready` | Done. |

- Which version finishes first changes nothing at the end. Version 2's content is the
  document's from the moment it is made: `canonical.source_version` turns `"2"` and never goes
  back to `"1"`, even when version 1's content is made after it.
- If version 1's content is made first, `canonical.state` is `stale` until version 2's is, and
  a projection may serve version 1 for a while (`ready_stale`).
- R1's rows turn `served` once each projection serves version 1 or 2: a later version counts.

#### Scenario 6: you delete the document while it is in canonical processing

Follows §6.1 (`cancelled`) and §8; the rows of a deletion's request are the specification's
§5.5. A new document, version 1, whose request R is `queued` or `processing` / `canonical`.
D is the deletion's request.

| Step | Item `status` | R and its rows | D and its rows | `readiness` | You |
|---|---|---|---|---|---|
| R is in canonical processing | (no call) | `queued` or `processing` / `canonical`; rows none yet | none yet | `not_ready` | Nothing. |
| You `DELETE` (§8) | (no item) `202`, with D's `request_id`, `kind` `delete` and `state` `processing` | `cancelled`, `phase` `null`, no `error`; rows none | `processing`; `retrieval` `removed`, `llm-wiki` `removed`: neither ever held the document | `deleting`; `canonical` `null`, `serving` empty, `latest` `null`, `deletion.held_by` empty | Follow D, or the status's `deletion`. |
| The platform's next judgment, every minute | (no call) | `cancelled` | `succeeded` | `deleted` | Done. |

- `deleted` means no projection can find it. A projection may still keep its data marked for
  up to 30 days, and the platform keeps its own copy until its purge is built (§8).
- Processing that already started runs on, but its result is discarded: the content never
  comes back (the specification's §5.5 and §8).
- Declaring the same `document_id` again creates a new document (§8). If your `DELETE` timed
  out, retry it before you declare again: a `DELETE` after that deletes the new document.

#### Scenario 7: you delete the document while a projection writes it

Follows §8; a `cancelled` request's rows, and the removal that waits for a write, are the
specification's §5.5 and §7.4. Version 1 of a new document has its Canonical content, its
request R is `processing` / `projections`, and `llm-wiki` has started writing it. D is the
deletion's request.

| Step | Item `status` | R and its rows | D and its rows | `readiness` | You |
|---|---|---|---|---|---|
| `llm-wiki` writes version 1 | (no call) | `processing` / `projections`; `retrieval` `served`, `llm-wiki` `waiting` with `taken_at` | none yet | `partially_ready` | Nothing. |
| You `DELETE` | (no item) `202`, with D's `request_id` | `cancelled`; its rows stay as they were when you deleted | `processing`; `retrieval` `waiting`, `llm-wiki` `waiting` | `deleting`; `held_by` names both | Follow D. |
| `retrieval` removes it | (no call) | `cancelled` | `retrieval` `removed`, `llm-wiki` `waiting` | `deleting`; `held_by` names `llm-wiki` | Nothing. `llm-wiki` may still find it. |
| `llm-wiki`'s write ends, then it removes the document | (no call) | `cancelled` | both rows `removed`; D may stay `processing` | `deleting`; `held_by` empty | Nothing. |
| The platform's next judgment, every minute | (no call) | `cancelled` | `succeeded` | `deleted` | Done. |

- The platform does not stop a write already under way: `llm-wiki`'s write may still land.
  The platform hands it the removal when that write ends, at the latest when the time allowed
  for one write (at most 300 seconds) runs out.
- If `llm-wiki` had taken the document but not yet started its write, nothing waits for it:
  its row of D is `removed` from the start, as in scenario 6, even though R's row showed a
  `taken_at`. You cannot tell the two cases apart before you delete.
- A deletion not complete 10 minutes after you made it carries `DELETION_STALLED`. You do
  nothing (§8).
- `deleted` means no projection can find it. A projection may still keep its data marked for
  up to 30 days, and the platform keeps its own copy until its purge is built (§8).

#### Scenario 8: a projection takes the document and never answers

Follows §6.3 (`waiting` and `failed` rows) and §6.2; the timing of the next
attempt is the specification's §7.4, Reports. Version 1 of a new document has its Canonical
content, and `retrieval` serves it.

| Step | Item `status` | Request | `readiness` | `retrieval` row | `llm-wiki` row | You |
|---|---|---|---|---|---|---|
| `llm-wiki` takes the document | (no call) | `processing` / `projections`, `error` `null` | `partially_ready` | `served` | `waiting`, `taken_at` set, `error` `null` | Nothing. |
| `llm-wiki`'s own time limit passes with no answer | (no call) | `processing` / `projections`; its own `error` stays `null` | `partially_ready` | `served` | `waiting`, `error` `PROGRESS_STALLED` (`metadata.cause` `platform`, `retryable` `false`, `occurred_at` the deadline that passed) | Nothing: the error is not yours to fix (§6.2). |
| The platform hands it the document again, and `llm-wiki` takes it | (no call) | as before | `partially_ready` | `served` | `waiting`, the new `taken_at`, still `PROGRESS_STALLED` until `llm-wiki` next reports | Nothing. |
| `llm-wiki` writes it and reports | (no call) | `succeeded` | `ready` | `served` | `served`, no `error` | Done. |

- The next attempt does not come at once: a silent attempt counts as a failure, and the next
  one comes no sooner than 30 seconds after it, a wait that doubles with each further failure
  in a row, up to an hour.
- If every attempt goes unanswered, after the projection's configured number of attempts (8 by
  default) the platform stops: the row turns `failed` with `retryable` `false` and
  `PROGRESS_STALLED`, and the request `failed` with `PROJECTION_RETRIES_EXHAUSTED`. You do
  nothing: its team is alerted (§6.2).

## 7. Documents

Two routes read a document by `document_id`. Both need `submit` or `read`.

**The record**, `GET /v1/documents/{document_id}`: what you submitted, as it is now, and one
word for its readiness.

```sh
curl https://kp.example/v1/documents/hr:leave-policy -H @kp-auth
```

<!-- capture: record -->
```json
{
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…", "resource_id": "hr-all",
  "title": "Leave policy", "source_url": "https://km.example/hr/leave-policy",
  "metadata": { "km_folder": "HR/Policies" },
  "readiness": "ready_stale"
}
```

**The status**, `GET /v1/documents/{document_id}/status`: what can be used now (`canonical`,
`serving`), how far the latest submission got (`latest`), and the deletion (`deletion`).

```sh
curl https://kp.example/v1/documents/hr:leave-policy/status -H @kp-auth
```

<!-- capture: status -->
```json
{
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "readiness": "ready_stale", "since": "2026-10-15T09:31:00Z",
  "canonical": { "state": "stale", "source_version": "2", "canonical_revision_id": "crv_…" },
  "serving": [
    { "projection": "retrieval", "state": "stale", "source_version": "2" },
    { "projection": "llm-wiki", "state": "stale", "source_version": "2" }
  ],
  "latest": { "source_version": "3", "request_id": "req_01K…", "state": "failed", "phase": null,
              "error": { "domain": "kp-canonicalization", "reason": "PASSWORD_REQUIRED",
                         "message": "PDF needs a password",
                         "metadata": { "cause": "source", "category": "source" },
                         "retryable": false, "occurred_at": "2026-10-15T09:31:00Z",
                         "support_ref": "temporal:req_01K…/…" } },
  "deletion": null,
  "details": null
}
```

Both examples are after version 3 was rejected: the latest version is 3, but the Canonical
content and both projections still hold version 2, so `canonical` and `serving` are `stale`
and `readiness` is `ready_stale`; `latest` is version 3's request, with its error.

- `canonical.state`: `not_ready` (no content yet), `ready` (content of the latest version)
  or `stale` (of an older one). `canonical_revision_id` is the revision you would read now
  (§9).
- `serving`: one row per projection: `not_ready`, `ready` or `stale`, with the
  `source_version` it serves.
- `latest`: the latest accepted version and its newest request (`state`, `phase`, `error`,
  as the request shows them; platform redos are not counted). It is not the current
  Canonical content.
- `since`: when `readiness` last changed.
- `details`: for the platform; never decide on it.

`readiness`:

| `readiness` | Meaning |
|---|---|
| `not_ready` | No Canonical content yet. |
| `canonical_ready` | Canonical content exists, and none of your projections serves any version of the document yet; or your Source has no projections. |
| `partially_ready` | Some projections serve it, some do not yet. |
| `ready_stale` | Every projection serves it, at least one an older version. |
| `ready` | Every projection serves the latest version. |
| `deleting` | The deletion is recorded; a projection may still find it (§8). |
| `deleted` | The deletion is complete: no projection can find it. |

A projection added to your Source counts at once: your `ready` documents become
`partially_ready` until it serves them. While a projection writes a new version it still
serves the old one, so the document is `ready_stale`, never back to `not_ready`. The value
`withdrawn` is defined and does not occur in the pilot.

How readiness moves, and its value at each step of eight situations: §6.6.

**Where to look when something is wrong.** The status has no error of its own; errors are
on requests.

| To learn | Look at |
|---|---|
| Whether the latest submission finished, and why it failed | The status's `latest`; the full request by its `request_id` |
| Which projection has a problem | That request's `projections` rows |
| Which of many documents need you | `GET /v1/documents?needs_source_action=true` |
| Whether a deletion finished | The deletion's request, or the status's `deletion` (§8) |

**The list**, `GET /v1/documents`, needs `submit`. Filters: `resource_id` (a key),
`readiness` (one value or several separated by commas), `projection` (documents it serves),
`needs_source_action` (`true` or `false`); paging with `page_size` (at most 1000) and
`page_token`. Entries are ordered by `document_id`. The filters apply after a page is read,
so a page may hold fewer entries than `page_size`, even none, with more to follow: read until
`next_page_token` is empty. Deleted documents still within 30 days are listed too, so after a
delete and a new submission one `document_id` may appear twice, with two `document_uid`s.

<!-- capture: list -->
```json
{
  "documents": [
    { "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
      "readiness": "ready_stale", "since": "2026-10-15T09:31:00Z",
      "latest": { "source_version": "3", "request_id": "req_01K…", "state": "failed", "phase": null,
                  "error": { "domain": "kp-canonicalization", "reason": "PASSWORD_REQUIRED",
                             "message": "PDF needs a password",
                             "metadata": { "cause": "source", "category": "source" },
                             "retryable": false, "occurred_at": "2026-10-15T09:31:00Z",
                             "support_ref": "temporal:req_01K…/…" } },
      "needs_source_action": true,
      "metadata": { "km_folder": "HR/Policies" } },
    { "document_id": "hr:travel-policy", "document_uid": "doc_9a1…",
      "readiness": "not_ready", "since": "2026-10-15T09:40:00Z",
      "latest": { "source_version": "1", "request_id": "req_01M…", "state": "queued", "phase": null,
                  "error": { "domain": "admission.knowledge-platform", "reason": "PROGRESS_STALLED",
                             "message": "Not finished within the time limit; the platform owner is alerted.",
                             "retryable": false, "metadata": { "cause": "platform" },
                             "occurred_at": "2026-10-15T10:11:00Z" } },
      "needs_source_action": false,
      "metadata": null }
  ],
  "next_page_token": ""
}
```

`needs_source_action` is `true` while the `latest` request carries an error with
`metadata.cause` `source`, its own or a row's: the first document above. The second one
stalled before processing began, which is the platform's to fix, so it is `false`. The flag
stays until `latest` becomes another request: you send new content, or the platform re-runs
the rejected version after it adopts a new method (so it can change without a call of
yours). An `unchanged` or rejected resend creates no request and leaves it as it is; after a
deletion it is `false`. Use this flag, not "not `ready`", to decide what to fix: adding a
projection makes every document `partially_ready`.

**Which document a `document_id` names.** The current one; after you delete it and before
you submit it again, the one deleted last, while it is visible (§8). A `document_id` your
Source never used is `404`. A credential with `read` and not `submit` gets `404` also when
the platform does not allow it to read the document (in the pilot: after a deleted document's
Resource is deleted too, while a `submit` credential still sees it `deleting` or `deleted`),
and cannot read requests (`GET /v1/requests/{request_id}` is `403`). A `latest.request_id`
may already answer `404` on its own route once 30 days have passed since it became final.

## 8. Deleting a document

`DELETE /v1/documents/{document_id}` needs `submit`.

```sh
curl -X DELETE https://kp.example/v1/documents/hr:leave-policy -H @kp-auth
```

The answer is `202` with these three fields only; follow the whole deletion request with
`GET /v1/requests/{request_id}`:

<!-- capture: delete -->
```json
{ "request_id": "req_01P…", "kind": "delete", "state": "processing" }
```

When the call returns, the deletion is recorded and cannot be undone: the document is
`deleting`, its `title`, `source_url` and `metadata` are cleared, its Canonical content can
no longer be read, and each of its `process` requests not yet final shows `cancelled`. A
projection may still find it until each projection has removed it. A repeated call returns
the same request in its state then. The status now:

<!-- capture: status-deleting -->
```json
{
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "readiness": "deleting", "since": "2026-10-16T08:00:00Z",
  "canonical": null, "serving": [], "latest": null,
  "deletion": { "request_id": "req_01P…", "state": "processing", "requested_at": "2026-10-16T08:00:00Z",
                "held_by": ["retrieval", "llm-wiki"], "purge_at": "2026-11-15T08:00:00Z", "error": null },
  "details": null
}
```

`held_by` lists the projections that may still find the document (`serving` is empty from
the deletion on). An empty `held_by` does not mean a projection has erased every copy: it
may mark the data first and erase it from its live storage within 30 days of removing it
(provisional; backups are not bound by it). `purge_at`, 30 days after the deletion, is when
the platform is to erase its own copy; that erasure is not built yet, and until it is the
platform keeps its copy, which no call returns.

**When it completes.** The platform judges deletions every minute. Once no projection can
find the document, the request becomes `succeeded` and the document `deleted`, together:

<!-- capture: status-deleted -->
```json
{
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "readiness": "deleted", "since": "2026-10-16T08:13:00Z",
  "canonical": null, "serving": [], "latest": null,
  "deletion": { "request_id": "req_01P…", "state": "succeeded", "requested_at": "2026-10-16T08:00:00Z",
                "held_by": [], "purge_at": "2026-11-15T08:00:00Z", "error": null },
  "details": null
}
```

Poll the request, or the status's `deletion`, until `succeeded`; treat an unknown `state` as
not done. A deletion request's rows have only `projection` and `state`: `waiting` (may
still find it) or `removed`. When every row is `removed` the request may stay `processing`
until the next judgment.

A deletion while the document is in canonical processing, or while a projection writes it,
step by step: §6.6, scenarios 6 and 7.

**`DELETION_STALLED`.** A deletion not complete 10 minutes after it was recorded carries
`DELETION_STALLED`, on the request and on the status's `deletion.error`. You do nothing: the
platform owner is alerted, and calling `DELETE` again only returns the same request. The
error goes when the request becomes `succeeded`. Here both projections have yet to remove the
document:

<!-- capture: delete-request-stalled -->
```json
{
  "request_id": "req_01P…", "kind": "delete", "state": "processing",
  "document_id": "hr:leave-policy", "document_uid": "doc_7f3…",
  "source_revision_id": null, "source_version": null, "phase": null,
  "initiator": "source", "retry_of": null, "retried_by": null, "batch_id": null,
  "created_at": "2026-10-16T08:00:00Z", "updated_at": "2026-10-16T08:00:00Z", "terminal_at": null,
  "error": { "domain": "admission.knowledge-platform", "reason": "DELETION_STALLED",
             "message": "Not finished within the time limit; the platform owner is alerted.",
             "retryable": false, "metadata": { "cause": "platform" },
             "occurred_at": "2026-10-16T08:10:00Z" },
  "projections": [
    { "projection": "retrieval", "state": "waiting" },
    { "projection": "llm-wiki", "state": "waiting" }
  ],
  "trace_id": "0af7651916cd43dd8448eb211c80319c",
  "details": null
}
```

The document's record, status and deletion request answer until 30 days after the deletion
completed, then `404`. A later submission of the same `document_id` is a new document, and a
`DELETE` then deletes the new one: if a `DELETE` timed out, retry it before you declare the
document again.

## 9. Reading Canonical content

A credential with `read` reads the Canonical content of your Source's own documents, and the
files it lists: page images and pictures. The content's format is the
[Canonical content specification](../design/knowledge-platform-canonical-content-spec.md).

```sh
# The current content of the document (JSON); the answer carries X-Canonical-Revision-Id and X-Document-Uid
curl https://kp.example/v1/documents/hr:handbook/canonical -H @kp-auth
# A page image the content lists, by the reference the content gives
curl https://kp.example/v1/documents/hr:handbook/canonical/artifacts/3a12…52bf/pages/382c…41ea4.png \
  -H @kp-auth -o page.png
```

| Route | Reads |
|---|---|
| `GET /v1/documents/{document_id}/canonical` | The current content of the document this `document_id` names |
| `GET /v1/documents/{document_id}/canonical/artifacts/{reference}` | A file the current content lists |
| `GET /v1/canonical/{document_uid}` | The current content |
| `GET /v1/canonical/{document_uid}/artifacts/{reference}` | A file the current content lists |
| `GET /v1/canonical/{document_uid}/revisions/{canonical_revision_id}` | That exact revision's content, current or not |
| `GET /v1/canonical/{document_uid}/revisions/{canonical_revision_id}/artifacts/{reference}` | A file that exact revision lists |

- **Which id.** Use the first two when you hold your `document_id`. A projection's results
  (a search hit, a wiki page) name only the `document_uid`: open those with the other four.
  A `canonical_revision_id` comes from the `X-Canonical-Revision-Id` of a current read, or
  from the status's `canonical`.
- **Current** is the revision in the status's `canonical.canonical_revision_id` when you read
  it; the revision you got is the answer's `X-Canonical-Revision-Id`. Older revisions stay
  readable by the exact-revision routes. To read a content and its pictures consistently while
  a new version may arrive, read the current content once, then fetch its files by the
  exact-revision route with that `X-Canonical-Revision-Id`.
- **When to read.** When the status's `canonical.state` is `ready` or `stale`. Before that a
  current read is `404 CANONICAL_NOT_READY`; a request that failed without making content
  leaves none for its version.
- **Pictures.** A picture's reference is in its block's `image`; its `markdown` is
  `![alt](reference)`. A reference the current content does not list (a picture of an older
  revision) is `404 ARTIFACT_NOT_FOUND` on a current read; use the exact-revision route. A
  `{reference}` may hold `/` as it is, or as `%2F`.
- **The answer** is the stored bytes: the content as `application/json`, a file with the
  `media_type` the content lists. Every answer carries `Content-Length` and
  `X-Content-SHA256` (check it), and `X-Source-Revision-Created-At`; a current read adds
  `X-Canonical-Revision-Id`, a read by `document_id` adds `X-Document-Uid`, and a file read
  adds `X-Content-Type-Options: nosniff`. A body shorter than `Content-Length` was cut: read
  again. The right length with the wrong SHA-256: treat it as `CONTENT_MISSING`.
- **From your backend only.** An `<img>` cannot carry the credential. Your backend reads and
  passes the bytes on, keeping `Content-Type` and `nosniff`; an SVG is served as
  `application/octet-stream`, so do not change it to an image type.
- **Authorization.** The platform asks whether your Source may read the document's
  Resource; in the pilot it always may. So deciding which end users see which document is
  your backend's job. This will change: when the platform's authorization replaces the
  pilot's allow-all, the calling application must pass its end user's identity (how is decided
  then), the platform decides whether that user may read the document (a user who may not gets
  the same `404` as for a document that does not exist), and a read without a user identity
  gets no content. Your credential still reads only your Source's documents. An application other than the Source uses the Source's credential with
  `read`; no credential reads across Sources.
- **Cost.** Every file read loads the whole content object on the platform; there is no batch
  read.

A document with no current content yet is `404` with a reason other than
`DOCUMENT_NOT_FOUND`:

<!-- capture: read-not-ready -->
```json
{
  "error": {
    "code": 404, "status": "NOT_FOUND",
    "message": "The Document has no Canonical Revision yet.",
    "details": [ { "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                   "reason": "CANONICAL_NOT_READY", "domain": "admission.knowledge-platform" } ]
  },
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

## 10. Errors and retries

### 10.1 The error body

A call that fails as a whole answers this body (Google's AIP-193 form); the example is a
finalize of an expired batch. Decide on `error.details[0].reason`, never on `message` (it
may be reworded) nor on `error.status` (one HTTP code may carry several). Log `trace_id`.

<!-- capture: batch-expired -->
```json
{
  "error": {
    "code": 409,
    "status": "FAILED_PRECONDITION",
    "message": "The batch expired.",
    "details": [
      { "@type": "type.googleapis.com/google.rpc.ErrorInfo",
        "reason": "BATCH_EXPIRED", "domain": "admission.knowledge-platform" }
    ]
  },
  "trace_id": "4bf92f3577b34da6a3ce929d0e0e4736"
}
```

Three answers have another body, with the same `X-Trace-Id` header: a `404` for a path that
is no route, a `405` for the wrong method, and an unexpected `500`. A `500` has no contract:
retry it only where a repeat is safe (an upload, finalize, a read, a declaration under the
same `Idempotency-Key`), and report it with its `X-Trace-Id`.

### 10.2 Errors of a call

| Answer | Meaning | Next |
|---|---|---|
| `401 UNAUTHENTICATED`, `403 PERMISSION_DENIED` | The credential is unknown, or lacks the scope | Fix the credential; do not retry. |
| `400 INVALID_ARGUMENT`, `400 TOO_MANY_ITEMS` | The body or a parameter is malformed, or a declaration has more items than §11 allows (50) | Fix and send again. |
| `404 NOT_FOUND` | No such batch, item, path, request or document, another Source's, past retention, or (a `read`-only credential) not allowed | Do not retry. |
| `404 DOCUMENT_NOT_FOUND`, `404 REVISION_NOT_FOUND`, `404 ARTIFACT_NOT_FOUND` | A content read (§9) names no such document, version or file | Check the ids; do not retry. |
| `404 CANONICAL_NOT_READY` | No content yet (§9) | Read once the status's `canonical.state` is not `not_ready`. |
| `410 DOCUMENT_DELETED`, `410 CONTENT_NOT_RETAINED` | A content read of a deleted document, or of a revision erased. Once you also delete the deleted document's Resource, the read is `404 DOCUMENT_NOT_FOUND` instead. | Do not retry. |
| `409 BATCH_EXPIRED` | The batch expired | Declare again. |
| `409 BATCH_FINALIZED` | An upload after finalize. A repeated finalize is never `BATCH_FINALIZED`. | Repeat finalize or read the batch to see the outcome. |
| `409 RESOURCE_NOT_EMPTY` | Deleting a Resource that still holds documents | Delete the documents first. |
| `411 LENGTH_REQUIRED`, `400 SIZE_MISMATCH` | An upload without `Content-Length`, or of the wrong length | Fix and send again. |
| `422 DIGEST_MISMATCH`, `422 MEDIA_TYPE_MISMATCH` | An upload's bytes differ from the declaration | Check the file; declare again if it changed. |
| `422 ALL_ITEMS_REJECTED` | Every item is rejected: at declaration no batch is made, at finalize the batch is closed | Read each `items[].error` (§10.3), fix, declare again. |
| `422 IDEMPOTENCY_KEY_REUSED` | One `Idempotency-Key` with another body | Use a new key for a new declaration. |
| `429 RATE_LIMITED` | Your Source's declaration quota is used up (§11) | Wait `Retry-After` seconds and retry; a declaration with the same `Idempotency-Key`. |
| `503 ADMISSION_PAUSED` | The platform paused new declarations (uploads and finalize go on) | Same. |
| `503 UNAVAILABLE`, `503 AUTHZ_UNAVAILABLE`, `503 STORAGE_UNAVAILABLE` | A platform dependency did not answer | Same. |
| `503 CONTENT_MISSING` | Storage lost this content version; the platform is alerted | A retry does not help: delete the document and send it again. |
| Any other `reason` | One you do not know yet | `429` or `503`: wait `Retry-After` seconds and retry. Any other `4xx`: do not send the same call again; log `message` and `trace_id`, and report it (§13). |
| A broken connection, a timeout, or a `502`, `503` or `504` without `X-Trace-Id` | The answer was lost. An answer without `X-Trace-Id` came from a proxy in front of the platform, which may or may not have passed the call on. | Send the whole `PUT` again; finalize may be repeated; repeat a declaration with the same `Idempotency-Key`. |

The contract sets no number of retries. A finalize whose `202` was lost is safe to repeat:
you get the same batch and the same requests.

A connection your client keeps open between calls is closed by the platform, or by a proxy in
front of it, once it has been idle for a while. A call sent on it just then fails with a
closed or reset connection and no answer: open a new connection and send it again. A `GET`
is always safe to send again; a write only as the last row above, §5.1 and §8 say (retry a
`DELETE` of a document before you declare it again).

### 10.3 Errors of an item

A declaration and a finalize also give each item its own outcome. A rejected item carries
`error` with `reason`, a code to decide on (as is `metadata.rule` of an `INVALID_ARGUMENT`,
below), and `message`, for a person: it may be reworded
and may use the platform's own terms. The other items go on. When every item is rejected the
call is `422 ALL_ITEMS_REJECTED` and the body adds `items`:

<!-- capture: all-rejected -->
```json
{
  "error": { "code": 422, "status": "FAILED_PRECONDITION", "message": "Every item is rejected.",
             "details": [ { "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": "ALL_ITEMS_REJECTED", "domain": "admission.knowledge-platform" } ] },
  "trace_id": "060e919ac53a497e8272beccd846e7c1",
  "items": [ { "index": 0, "document_id": "hr:new", "status": "rejected",
               "error": { "reason": "RESOURCE_NOT_FOUND", "message": "The Source registered no Resource with this key." } } ]
}
```

| `reason` | When | Meaning | Next |
|---|---|---|---|
| `INVALID_ARGUMENT` | Both | A field breaks a rule; `error.metadata` names it (below). For example: `document_id` characters or length, the same `document_id` twice in one declaration, not exactly one `main` file, a repeated `path` or one with `..`, a `sha256` that is not 64 hexadecimal characters, not exactly one key in `resources`, the form of `source_version` or a change of its kind, the rules of `metadata`, `title` or `source_url` over their length. | Fix that field and declare again. |
| `TOO_MANY_FILES` | Declare | More files than §11 allows (1,000) | Fewer files. |
| `FILE_LIST_TOO_LARGE` | Declare | The file list is over its size limit (§11) | Shorter paths or fewer files. |
| `FILE_TOO_LARGE` | Declare | A file is over the size limit | That file cannot be sent. |
| `UNSUPPORTED_FORMAT` | Both | The `main` file's type is not processed (pilot: `application/pdf` and `text/markdown`) | Another format, or the type's own name: `text/markdown`, not `text/x-markdown`. |
| `SOURCE_VERSION_REQUIRED` | Declare | Your Source orders by version and the item has none | Add `source_version`. |
| `RESOURCE_REQUIRED` | Declare | A new document without `resources`, and no default Resource | Add `resources`. |
| `RESOURCE_NOT_FOUND` | Both | The key is not registered, or was deleted after the declaration | Register it (§5.1), declare again. |
| `BINDING_CONFLICT` | Declare | An existing document names another Resource | Leave `resources` out, or give its key. |
| `STALE_SOURCE_VERSION` | Both | Lower than the latest recorded version | That version is out of date; nothing to send. |
| `VERSION_CONFLICT` | Both | The same version with other files, and that version was not rejected | A higher `source_version` if the content changed. |
| `FILES_MISSING` | Finalize | A file in `uploads[]` was not uploaded | Declare, upload and finalize again. |
| `STALE_DECLARATION` | Finalize | Another batch created the same `document_id` first | Declare again. |
| `DOCUMENT_DELETED` | Finalize | The document was deleted after the declaration | Nothing; declare again only if you still want it. |

An item refused as `INVALID_ARGUMENT` adds `metadata.field` and `metadata.rule`. Neither
`field` nor `message` repeats a value you sent. For example, the second file's `sha256` cut
short:

<!-- capture: invalid-item -->
```json
{
  "error": { "code": 422, "status": "FAILED_PRECONDITION", "message": "Every item is rejected.",
             "details": [ { "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                            "reason": "ALL_ITEMS_REJECTED", "domain": "admission.knowledge-platform" } ] },
  "trace_id": "060e919ac53a497e8272beccd846e7c1",
  "items": [ { "index": 0, "document_id": "hr:leave-form", "status": "rejected",
               "error": { "reason": "INVALID_ARGUMENT", "message": "files.1.sha256 is not 64 hexadecimal characters.",
                          "metadata": { "field": "files.1.sha256", "rule": "FILE_SHA256_FORMAT" } } } ]
}
```

- `field` is the path in the item: names joined by `.`, array positions as numbers from 0
  (`files.1.path`, `resources.0`), and a `metadata` key only at its top level
  (`metadata.km_folder`; everything after `metadata.` is the key). A rule on a whole field
  (the number of `main` files, `metadata`'s depth or size) names just the field (`files`,
  `metadata`). Prefixed with `body.items.<index>.`, it is how a whole-call `400` names a
  field.
- `rule` is a code; new codes may appear, so show `message` for one you do not know.
- An item that breaks several rules gets the first one only, the same one on every resend.
- A string in the item holding U+0000 or a lone surrogate is `INVALID_ARGUMENT`; when it is
  the `document_id` that holds it, the item's `document_id` comes back as an empty string, so
  match items by `index`. A lone surrogate in a file's `path` or `media_type` makes the whole
  call `400`.

## 11. Limits

Values in this table marked *provisional* may change before the pilot release. From it on, a
provisional limit may be raised but never lowered, so a client built within today's limits
keeps working. File size is each deployment's setting; ask the platform team before you rely
on a value.

| Item | Limit |
|---|---|
| Items per declaration | 50 (provisional) |
| Declaration quota per Source | A token bucket of 50 declared items, refilled at 50 a minute (provisional). Items `unchanged` after a rejected version or after a failure with `retryable: false` do not count, except after `PROJECTION_RETRIES_EXHAUSTED`, which counts (§6.2): their tokens are returned after the declaration, so it still needs enough tokens for all its items. Polling never counts. |
| Files per item | 1,000, `main` and attachments together (provisional) |
| File list per item | 1,000,000 bytes (provisional), measured as the `files` array written as JSON with the five fields per file, `, ` and `: ` separators and non-ASCII characters as `\uXXXX`. Roughly: 1,000 files of up to 8-digit sizes leave about 840 ASCII characters (or about 140 CJK characters) of `path` per file. |
| File size | 50 MiB (52,428,800 bytes) by default; the deployment's value comes from the platform team |
| Upload | One `PUT` per file, the whole file; no parts, no resume |
| Batch lifetime | 24 hours from the declaration |
| `Idempotency-Key` | Up to 255 characters; kept 24 hours |
| `document_id` | 1 to 256 characters of `A–Z a–z 0–9 - _ . ~ :`, case-sensitive |
| Resource key | 1 to 200 characters of `A–Z a–z 0–9 - _`, case-sensitive; the characters wait for the authorization service's own rule (#86): widening them is additive (§12), narrowing them is not |
| `title`, `source_url` | 1024 and 2048 characters (Unicode code points) |
| `metadata` | At most 50 top-level keys, each 1 to 64 characters of `A–Z a–z 0–9 _ . -` (nested keys may be any string); at most 8 levels of arrays and objects, `metadata` itself the first; 8192 bytes as stored UTF-8 JSON. Integers (no point, no exponent) within −2⁶³ to 2⁶³−1; send a longer number as a string. A decimal or exponent number is a double and must be finite. Some JSON libraries write a large double as an integer (JavaScript writes `1e19` as `10000000000000000000`): send such a number as a string. |
| Main file formats | `application/pdf` and `text/markdown` in the pilot |
| A Markdown document | Its own limits, checked when it is processed: §5.5 |
| A PDF document | Its own limits, checked when it is processed: §5.6 |

## 12. Stability

Four routes are **additive-only** from 2026-12-09: new routes and new optional fields may
come; nothing in their requests or responses is renamed, removed or given another meaning,
and no new required field is added. Finalize's answer is covered as finalize returns it, even
though it has the same shape as `GET /v1/batches/{batch_id}`. Every other `/v1/` route may still change before the pilot release, and is
additive-only from it on. Either way, ignore fields you do not know.

One exception, ruled 2026-12-16 (#635): `PUT /v1/resources/{key}` refuses a key outside
§11's characters with `400 INVALID_ARGUMENT`, the answer a 201-character key gets. A key
registered before it can still be read, listed and deleted, and documents can still be
declared into it; registering it again is refused the same way. Accepting more characters
later is an additive change; accepting fewer is not.

On these four routes, a new value comes only where you can act without knowing it. A new
error `reason`, or a new `rule` in an error's `metadata`, may be added, also for an item that
is accepted today (content screening, for one): handle an unknown one by §10.2's last row, or
as a rejected item. A batch's `state` and an item's own `status` values (`declared`,
`unchanged`, `rejected`, `expired`) get no new values on these routes. An accepted item's
`status` is its request's state, which follows `GET /v1/requests/{request_id}`'s row below.

| Route | Stability |
|---|---|
| `PUT /v1/resources/{key}` | Additive-only, with the exception above |
| `POST /v1/batches` | Additive-only |
| `PUT /v1/batches/{batch_id}/items/{index}/files/{path}` | Additive-only |
| `POST /v1/batches/{batch_id}/finalize` | Additive-only |
| `GET /v1/resources`, `GET /v1/resources/{key}`, `DELETE /v1/resources/{key}` | May change before the pilot release |
| `GET /v1/batches/{batch_id}` | May change before the pilot release |
| `GET /v1/requests/{request_id}` | May change before the pilot release |
| `GET /v1/documents`, `GET /v1/documents/{document_id}`, `GET /v1/documents/{document_id}/status`, `DELETE /v1/documents/{document_id}` | May change before the pilot release |
| The six Canonical content reads (§9) | May change before the pilot release |

[`openapi-v1.json`](openapi-v1.json) is generated from the platform's code and a test fails
when the two differ, so it describes the routes as they are served. Two things to know when
you generate a client from it: it lists today's values of `state`, `readiness` and similar
fields as closed enums, while §4 asks you to treat an unknown value as "not final", so make
your client accept values it does not know; and its descriptions are written for you, in this
document's terms, and point to its sections ("Source API document §5.2").

**The Python SDK.** `kp-sdk` is a minimal Python client of the three submitting calls: it
declares, uploads and finalizes (§5.2–§5.4), and nothing else. Registering a Resource (§5.1),
following a request (§6), reading documents and content (§7, §9) and deleting (§8) are HTTP
calls of your own, as in §3. Its source is in the platform's repository under `sdk/`; ask the
platform team for its wheel, which is built at that repository's root with
`uv build --wheel sdk` (into `sdk/dist/`). It needs Python 3.12 or later and httpx 0.28 or
later. Its version
stays 0.1.0 until the pilot release, so install a newer build over an older one with
`pip install --force-reinstall`.

```python
from kp_sdk import Client, PlatformError

kp = Client("https://kp.example", TOKEN)  # TOKEN from your secret store
try:
    batch = kp.submit([{
        "document_id": "hr:leave-policy", "source_version": "3", "resources": ["hr-all"],
        "title": "Leave policy",
        "files": [
            {"path": "policy.pdf", "role": "main", "media_type": "application/pdf",
             "local": "/srv/km/leave-policy/policy.pdf"},
            {"path": "assets/flow.png", "role": "attachment", "media_type": "image/png",
             "local": "/srv/km/leave-policy/flow.png"},
        ],
    }])
except PlatformError as error:  # error.items: each item's outcome, when every item is rejected
    print(error.status, error.reason, error.trace_id)
    raise
for item in batch["items"]:
    if item["status"] not in ("unchanged", "rejected"):
        print(item["request_id"])  # accepted: follow it (§6)
```

- `Client(base_url, credential, *, attempts=5, timeout=300, transport=None)` (its `sleep`
  parameter is for tests): `base_url` is the API's origin and `credential` your Source's
  credential. `attempts` is how many times one call is tried, `timeout` httpx's timeout in
  seconds, and `transport` an httpx transport for all its calls (§4, A private CA).
- `submit(items)` takes a list of items, each with the fields §5.2 lists, except that each file
  gives `local`, the path of its bytes on your machine, in place of `sha256` and `size`: the
  SDK computes those. A file's `path`, `role` and `media_type` are as in §5.2. Each call of
  `submit` is a new declaration under a new `Idempotency-Key`.
- It returns the answer as a `dict`: finalize's (§5.4), or, when no item is `declared`, the
  declaration's (§5.2): no finalize follows, and its items carry no `source_revision_id`. An
  item rejected while others go on raises nothing: check each item's `status`, and keep an
  accepted item's `request_id` by §5.4's rule.
- It raises `kp_sdk.PlatformError` when a call fails, with `status` (the HTTP status),
  `reason` (§10; `UNKNOWN` when the body is not §10.1's error body, such as the `404` of a path
  that is no route, a `405` or a `500`), `message`, `trace_id`, `metadata` (the error's
  `details[0].metadata`, §10.1, or `{}`), and `items`, each item's outcome, when every item is
  rejected (`422 ALL_ITEMS_REJECTED`). A `429`, `502`, `503` or `504` is tried again after its
  `Retry-After` (1 second without one), and a lost connection or a timeout after 2, 4, 8 and
  16 seconds, up to `attempts` tries in all. `status` is 0 when no answer came: `reason`
  `UNREACHABLE` (a certificate the client does not trust included, §4), or `UPLOAD_URL` when
  an upload `url` is on another origin, to which it sends nothing. A `local` file it cannot
  read raises Python's `OSError`: before any call, or during its upload if the file went away
  after the declaration.
- When `submit` raises, the exception does not say how far it got. Fix what `reason` asks (for
  status 0, wait), then call `submit` again with the same items: it declares anew. A batch
  the failed call left open accepts nothing and expires after 24 hours (§5.4). An item the
  failed call already got accepted, when the answer to its finalize was lost, comes back
  `unchanged` or `queued` (§5.2): the same files are never accepted twice.

What it logs: §6.5.

## 13. Reporting a problem

Send the platform team:

- your `source_id`;
- the `X-Trace-Id` of the failing call (also the error body's `trace_id`);
- the `request_id`, and `error.reason` and `error.support_ref` when the request has them;
- for a document, its `document_uid` and `source_revision_id` (§6.5).

Never log or send the credential itself.
