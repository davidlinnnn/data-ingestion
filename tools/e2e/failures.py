"""#638: the canonical failure scenarios 36 to 47 of the end-to-end driver
(docs/validation/510/DESIGN.md §12). The driver makes each failure from outside the platform:
broken files of its own; a `kpfault` marker the launcher's model stand-in answers with a fault
(tools.e2e.up.Faults); or, while the stand-in holds a VLM answer back, a change to the local
object store. Every failure is judged by verdict's F1 to F5; what a Source read of it, the whole
`error` included, goes into the evidence."""

import asyncio
import importlib
import io
import secrets
import struct
import time
import zlib
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any

import boto3
import httpx
from pypdf import PdfReader, PdfWriter

from kp_admission.storage import source_key
from tools.e2e import verdict

if TYPE_CHECKING:
    from tools.e2e.run import Driver, Track

SETTLE_S = 5.0  # after a failure, the owners' (0.5 s) and the reference projection's (1 s) pulls
HELD_WITHIN_S = 120  # a held VLM answer is reached within this, or the moment is not established
RERUN_LIMIT_S = 900  # scenario 47 waits for the platform's rerun this long (10 minutes and more)
MARKDOWN_MAX = 5242880  # markdown@1's preflight.max_bytes, Source API §5.5's default

# Scenario 36: (reason, format, expected metadata keys, expected metadata values).
SOURCE_ERRORS: list[tuple[str, str, list[str], dict[str, str]]] = [
    ("CORRUPT_PDF", "pdf", [], {}),
    ("PASSWORD_REQUIRED", "pdf", [], {}),
    ("PAGE_LIMIT_EXCEEDED", "pdf", [], {"limit": "64", "actual": "65"}),
    (
        "SIZE_LIMIT_EXCEEDED",
        "markdown",
        [],
        {"limit": str(MARKDOWN_MAX), "actual": str(MARKDOWN_MAX + 1)},
    ),
    ("ENCODING_UNSUPPORTED", "markdown", [], {}),
    ("NESTING_LIMIT_EXCEEDED", "markdown", ["line"], {"limit": "100"}),
    ("ATTACHMENT_MISSING", "markdown", ["line"], {"target": "gone.png"}),
]
FIXED_AGAIN = ("CORRUPT_PDF", "ATTACHMENT_MISSING")  # scenario 37 sends these fixed
# Scenarios 39 to 43: (key, result, service, action, expected error, least faults applied).
MODEL_FAULTS: list[tuple[str, str, str, str, dict[str, Any], int]] = [
    (
        "39",
        "39 VLM answers 503",
        "vlm",
        "503",
        {"reason": "ENRICHMENT_INCOMPLETE", "retryable": True, "keys": ["item_id"]},
        1,
    ),
    (
        "40",
        "40 summary answers 503",
        "summary",
        "503",
        {
            "reason": "ENRICHMENT_INCOMPLETE",
            "retryable": True,
            "keys": [],
            "values": {"item_id": "document-summary:#"},
        },
        1,
    ),
    (
        "41",
        "41 d3 answers 503",
        "d3",
        "503",
        {"reason": "QUALITY_CHECK_INCOMPLETE", "retryable": True, "keys": ["item_id"]},
        1,
    ),
    (
        "42",
        "42 VLM answers invalid twice",
        "vlm",
        "invalid",
        {
            "reason": "ENRICHMENT_INCOMPLETE",
            "retryable": False,
            "keys": ["item_id"],
            "values": {"category": "method"},
        },
        2,
    ),
    (
        "43",
        "43 VLM refuses the request: 401",
        "vlm",
        "401",
        {
            "reason": "INFERENCE_REQUEST_REJECTED",
            "retryable": True,
            "keys": ["item_id"],
            "values": {"status": "401"},
        },
        1,
    ),
    (
        "43",
        "43 VLM refuses the request: 400",
        "vlm",
        "400",
        {
            "reason": "INFERENCE_REQUEST_REJECTED",
            "retryable": False,
            "keys": ["item_id"],
            "values": {"status": "400"},
        },
        1,
    ),
]
# Scenarios 44 to 46: what the driver does to storage while a VLM answer is held back.
HELD: dict[str, tuple[str, dict[str, Any]]] = {
    "44": (
        "44 platform: the main file gone before finalize",
        {"reason": "SOURCE_NOT_FOUND", "retryable": False, "keys": []},
    ),
    "45": (
        "45 platform: the main file changed before finalize",
        {"reason": "SOURCE_DIGEST_MISMATCH", "retryable": False, "keys": []},
    ),
    "46": (
        "46 platform: an unclassified Activity failure",
        {"reason": "PLATFORM_ERROR", "retryable": True, "keys": ["activity"]},
    ),
}
RERUN = "47 platform reruns a retryable failure"


def marker(service: str, action: str) -> str:
    """A word the model stand-in answers with `action` in a request to `service`."""
    return f"kpfault{service}{action}{secrets.token_hex(3)}"


def png_with(text: str) -> bytes:
    """The check picture with `text` in a tEXt chunk: a VLM request carries only the image, and
    a PNG goes to the model unchanged (standalone-picture-interpretation's request)."""
    png = (files("kp_admission") / "check.png").read_bytes()
    data = b"Comment\x00" + text.encode()
    chunk = struct.pack(">I", len(data)) + b"tEXt" + data
    chunk += struct.pack(">I", zlib.crc32(b"tEXt" + data))
    end = png.rindex(b"IEND") - 4  # before the IEND chunk's length
    return png[:end] + chunk + png[end:]


def markdown(scratch: Path, name: str, text: str | bytes, picture: bytes | None) -> list[dict]:
    """A Markdown item: main.md, and check.png when `picture` is given."""
    main = scratch / f"{name}.md"
    main.write_bytes(text if isinstance(text, bytes) else text.encode())
    out = [{"path": "main.md", "role": "main", "media_type": "text/markdown", "local": str(main)}]
    if picture is not None:
        image = scratch / f"{name}.png"
        image.write_bytes(picture)
        out.append(
            {
                "path": "check.png",
                "role": "attachment",
                "media_type": "image/png",
                "local": str(image),
            }
        )
    return out


def pdf_item(scratch: Path, name: str, data: bytes) -> list[dict]:
    path = scratch / f"{name}.pdf"
    path.write_bytes(data)
    return [
        {"path": "main.pdf", "role": "main", "media_type": "application/pdf", "local": str(path)}
    ]


def encrypt(pdf: bytes, password: str = "secret") -> bytes:
    """tests.pdfs.encrypt's twin: that module stays out of kp-admission's tree (it needs Pillow)."""
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf)))
    writer.encrypt(user_password=password, owner_password=password, algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def broken(scratch: Path, reason: str, name: str, word: str) -> list[dict]:
    """Scenario 36's file for `reason`, holding `word` where the format can."""
    from tools.e2e.run import pdf

    line = [f"End to end check {name}", f"This revision mentions {word} once"]
    match reason:
        case "CORRUPT_PDF":  # %PDF- passes the upload's type check (kp_admission.uploads)
            return pdf_item(scratch, name, b"%PDF-1.4\n" + secrets.token_bytes(512))
        case "PASSWORD_REQUIRED":
            return pdf_item(scratch, name, encrypt(pdf([line])))
        case "PAGE_LIMIT_EXCEEDED":
            return pdf_item(scratch, name, pdf([line] + [[f"Page {n}"] for n in range(2, 66)]))
        case "SIZE_LIMIT_EXCEEDED":
            head = f"# {line[0]}\n\n{line[1]}.\n\n".encode()
            return markdown(scratch, name, head + b"x" * (MARKDOWN_MAX + 1 - len(head)), None)
        case "ENCODING_UNSUPPORTED":
            return markdown(scratch, name, f"# Caf\xe9 {word}\n".encode("latin-1"), None)
        case "NESTING_LIMIT_EXCEEDED":
            return markdown(scratch, name, f"# {line[0]}\n\n" + "> " * 101 + f"{word}\n", None)
        case "ATTACHMENT_MISSING":
            return markdown(scratch, name, f"# {line[0]}\n\n{line[1]}.\n\n![x](gone.png)\n", None)
    raise ValueError(reason)


def word() -> str:
    return "zq" + secrets.token_hex(6)


class Failures:
    """The scenarios, run by `driver` (tools.e2e.run.Driver)."""

    def __init__(self, driver: "Driver") -> None:
        self.d = driver
        config = driver.config
        self.models = config.get("models_url")
        store = config.get("object_store")
        self.bucket = store and store["bucket"]
        self.s3 = store and boto3.client(
            "s3",
            endpoint_url=store["endpoint"],
            aws_access_key_id=store["access_key_id"],
            aws_secret_access_key=store["secret_access_key"],
            region_name="us-east-1",
        )
        self.rerun_of: tuple[Track, dict, str] | None = None  # 39's 503 for scenario 47

    # the model stand-in's routes (tools.e2e.up.StandIn)

    async def faults(self) -> dict:
        assert self.models
        response = await asyncio.to_thread(httpx.get, f"{self.models}/e2e/faults")
        return response.raise_for_status().json()

    async def steer(self, action: str, fault: str) -> None:
        assert self.models
        url = f"{self.models}/e2e/{action}/{fault}"
        (await asyncio.to_thread(httpx.post, url)).raise_for_status()

    async def applied(self, fault: str) -> int:
        return (await self.faults()).get(fault, {}).get("applied", 0)

    def missing_controls(self, needs: tuple[str, ...]) -> list[str]:
        missing = [n for n in needs if not self.d.config.get(n)]
        return (
            [f"not established: the config has no {', '.join(missing)} (a local launcher's)"]
            if missing
            else []
        )

    # judging one failure

    async def judge(
        self,
        track: "Track",
        expect: dict[str, Any],
        before: dict | None = None,
        earlier: "Track | None" = None,
        internal: list[str] | None = None,
    ) -> tuple[list[str], dict]:
        """F1 to F5 for `track`, a version whose request is to fail; `before` is the status read
        before it was sent and `earlier` the version it replaces, when there is one. Returns the
        problems and what the Source read, for the evidence."""
        d = self.d
        await d.final(track)
        await asyncio.sleep(SETTLE_S)
        request = await d.request(track.request_id)
        status = await d.status(track.document_id)
        _, batch = await d.get(f"/v1/batches/{request['batch_id']}")
        track.stop = True
        item = next((i for i in batch["items"] if i["document_id"] == track.document_id), {})
        cause = expect.get("cause", "platform")
        problems = verdict.failed_path([r for _, r, _ in track.samples] + [request])
        problems += verdict.error_shown(request["error"], expect | {"cause": cause}, internal or [])
        problems += verdict.item_follows(item, request)
        problems += verdict.after_failure(status, request, track.version, before, d.names)
        takes = [t for owner in (d.a, d.b) for _, t in owner.of("take", {track.uid})]
        hits = []
        for w in {track.word, earlier and earlier.word} - {"", None}:
            hits += await d.search(w, track.uid)
        held = d.index.entries.get(track.uid)
        problems += verdict.untouched(
            takes,
            track.finalized,
            hits,
            earlier and earlier.samples[-1][1]["source_revision_id"],
            held and held.canonical_revision_id,
            before["canonical"]["canonical_revision_id"] if before else None,
        )
        shown = {
            "request_id": request["request_id"],
            "source_version": track.version,
            "error": request["error"],
            "retried_by": request.get("retried_by"),
            "readiness": status["readiness"],
        }
        return problems, shown

    async def ready_first(self, resource: str, document_id: str, fmt: str) -> tuple["Track", dict]:
        """Version 1 of a Document, good, served everywhere; returns it and its status."""
        d = self.d
        [first] = await d.submit(resource, [(document_id, fmt, "1")])
        request, status = await d.final(first)
        problems = verdict.ready(request, status, d.names, "1")
        if problems:
            raise RuntimeError(f"version 1 is not ready: {problems}")
        await d.until(f"the query finds {document_id}", lambda: first.hit)
        await d.until(
            f"the per-document owner holds {document_id}", lambda: first.uid in d.index.entries
        )
        first.stop = True
        return first, await d.status(document_id)

    async def remove(self, track: "Track") -> None:
        """Delete a Document whose failure the scan would rerun in 10 minutes."""
        _, watch = await self.d.delete(track)
        watch.stop = True

    async def submit_files(
        self, resource: str, document_id: str, fmt: str, version: str, files_: list[dict], text: str
    ) -> "Track":
        [track] = await self.d.submit(
            resource, [(document_id, fmt, version)], attach={document_id: files_}
        )
        track.word = text  # submit leaves a given file's word unknown
        return track

    # scenarios

    async def source_errors(self, formats: list[str]) -> None:
        """Scenarios 36 and 37: one Document per broken file, first versions, in one batch; then
        the CORRUPT_PDF and ATTACHMENT_MISSING ones sent fixed under the same source_version."""
        d = self.d
        resource = f"{d.run}-s36"
        cases = [c for c in SOURCE_ERRORS if c[1] in formats]
        words = {reason: word() for reason, *_ in cases}
        attach = {
            f"{d.run}:s36-{reason.lower()}": broken(
                d.scratch, reason, f"{d.run}-{reason}", words[reason]
            )
            for reason, *_ in cases
        }
        tracks = await d.submit(
            resource,
            [(f"{d.run}:s36-{r.lower()}", fmt, "1") for r, fmt, *_ in cases],
            attach=attach,
        )
        judged = []
        for track, (reason, fmt, keys, values) in zip(tracks, cases, strict=True):
            track.word = words[reason] if reason != "CORRUPT_PDF" else ""
            expect = {
                "reason": reason,
                "cause": "source",
                "retryable": False,
                "keys": keys,
                "values": values,
            }
            judged.append(
                d.attempt(
                    f"36 source error, first version: {reason}",
                    fmt,
                    self.one(track, expect, f"36 source error, first version: {reason}"),
                )
            )
        await asyncio.gather(*judged)
        for reason, fmt, *_ in cases:
            if reason in FIXED_AGAIN:
                failed = next(t for t in tracks if t.document_id.endswith(reason.lower()))
                await d.attempt("37 fixed and sent again", fmt, self.fixed(failed, resource))

    async def one(self, track: "Track", expect: dict, name: str, **judging: Any) -> None:
        problems, shown = await self.judge(track, expect, **judging)
        self.d.result(name, track.fmt, problems, seen=track, failure=shown)

    async def fixed(self, failed: "Track", resource: str) -> None:
        """Scenario 37: the same document_id and source_version, good files."""
        d = self.d
        [track] = await d.submit(resource, [(failed.document_id, failed.fmt, "1")])
        problems = verdict.sent_anew(track.request_id, failed.request_id)
        request, status = await d.final(track)
        problems += verdict.ready(request, status, d.names, "1")
        if request["state"] == "succeeded":
            await d.until(f"the query finds {track.document_id}", lambda: track.hit)
        track.stop = True
        old = await d.request(failed.request_id)
        d.result(
            "37 fixed and sent again",
            failed.fmt,
            problems,
            d.times(track, request),
            seen=track,
            failure={  # not judged (DESIGN.md §12.4): recorded for the user
                "failed_request_retried_by": old.get("retried_by"),
                "new_request_retry_of": request.get("retry_of"),
                "new_request_id": request["request_id"],
            },
        )

    async def on_ready(self) -> None:
        """Scenario 38: version 2 of a ready PDF is a broken file."""
        d = self.d
        resource, document_id = f"{d.run}-s38", f"{d.run}:d38"
        first, before = await self.ready_first(resource, document_id, "pdf")
        files_ = broken(d.scratch, "CORRUPT_PDF", f"{d.run}-d38-v2", "")
        track = await self.submit_files(resource, document_id, "pdf", "2", files_, "")
        expect = {"reason": "CORRUPT_PDF", "cause": "source", "retryable": False, "keys": []}
        await self.one(
            track, expect, "38 source error on a ready document", before=before, earlier=first
        )

    async def model_fault(
        self, key: str, name: str, service: str, action: str, expect: dict, least: int, keep: bool
    ) -> None:
        """Scenarios 39 to 43: a first version whose model service answers with a fault."""
        d = self.d
        fmt = "pdf" if service == "d3" else "markdown"
        if short := self.missing_controls(("models_url",)):
            d.result(name, fmt, short)
            return
        fault, text = marker(service, action), word()
        document_id = f"{d.run}:d{key}-{action}"
        if service == "d3":
            # this repo's only, as the local launcher is; out of sight of the tree's pyright
            pdfs = importlib.import_module("tests.pdfs")
            page = pdfs.Page(
                lines=[f"End to end check {key}", f"This revision mentions {text} once"],
                table=[["Name", "Value", "Unit"], [fault, "12", "kg"], ["Other", "7", "kg"]],
            )
            files_ = pdf_item(d.scratch, f"{d.run}-{key}-{action}", pdfs.write_pdf([page]))
        else:
            body = f"# End to end check {key}\n\nThis revision mentions {text} once.\n\n"
            if service == "summary":  # a section under 500 characters is not summarized
                body += f"The summary reads {fault}. " + "Filler text for the summary. " * 24
                body += "\n\n"
            body += "![Three steps in order](check.png)\n"
            picture = png_with(fault) if service == "vlm" else png_with("")
            files_ = markdown(d.scratch, f"{d.run}-{key}-{action}", body, picture)
        track = await self.submit_files(f"{d.run}-s{key}", document_id, fmt, "1", files_, text)
        problems, shown = await self.judge(track, expect)
        applied = await self.applied(fault)
        problems = verdict.faulted(applied, least, fault) + problems
        shown["faults_applied"] = applied
        d.result(name, fmt, problems, seen=track, failure=shown)
        if keep:
            self.rerun_of = (track, shown, fault)
        elif expect["retryable"]:
            await self.remove(track)

    async def held(self, key: str) -> None:
        """Scenarios 44 to 46: version 2 of a ready Markdown Document, its VLM answer held back
        while the driver removes or changes an object canonical processing reads at finalize."""
        d = self.d
        name, expect = HELD[key]
        if short := self.missing_controls(("models_url", "object_store")):
            d.result(name, "markdown", short)
            return
        assert self.s3
        resource, document_id = f"{d.run}-s{key}", f"{d.run}:d{key}"
        first, before = await self.ready_first(resource, document_id, "markdown")
        fault, text = marker("vlm", "hold"), word()
        body = f"# End to end check {key}\n\nThis revision mentions {text} once.\n\n"
        body += "![Three steps in order](check.png)\n"
        files_ = markdown(d.scratch, f"{d.run}-{key}-v2", body, png_with(fault))
        track = await self.submit_files(resource, document_id, "markdown", "2", files_, text)
        problems: list[str] = []
        internal: list[str] = []
        try:
            end = time.monotonic() + HELD_WITHIN_S
            while not (await self.faults()).get(fault, {}).get("held"):
                if time.monotonic() > end:
                    problems.append(
                        f"not established: no VLM answer was held within {HELD_WITHIN_S} s"
                    )
                    break
                await asyncio.sleep(0.2)
            else:
                batch_id = (await d.request(track.request_id))["batch_id"]
                internal = await asyncio.to_thread(self.act, key, track, batch_id, files_[0])
        finally:
            await self.steer("release", fault)
        found, shown = await self.judge(
            track, expect, before=before, earlier=first, internal=internal
        )
        if not expect["retryable"]:  # Source API §6.2: the same files again are unchanged
            found += [f"sent again: {p}" for p in await d.resend(track, "unchanged")]
        d.result(name, "markdown", problems + found, seen=track, failure=shown)
        if expect["retryable"]:
            await self.remove(track)

    def act(self, key: str, track: "Track", batch_id: str, main: dict) -> list[str]:
        """What scenario `key` does to the object store; returns the keys it touched."""
        assert self.s3
        from tools.e2e.run import measure

        sha = measure(Path(main["local"]))["sha256"]
        custody = source_key(track.uid, batch_id, 0, sha)
        if key == "44":
            self.s3.delete_object(Bucket=self.bucket, Key=custody)
            return [custody]
        if key == "45":
            self.s3.put_object(Bucket=self.bucket, Key=custody, Body=b"# Changed after finalize\n")
            return [custody]
        listed = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=f"documents/{track.uid}/items/")
        gone = [
            o["Key"] for o in listed.get("Contents", []) if o["Key"].endswith("/inventory.json")
        ]
        for each in gone:
            self.s3.delete_object(Bucket=self.bucket, Key=each)
        if not gone:
            raise RuntimeError("not established: no inventory object to delete")
        return gone

    async def rerun(self) -> None:
        """Scenario 47: once 39's 503 is healed, the platform runs the failed version again in a
        new request, 10 minutes or more after the failure, and it succeeds."""
        d = self.d
        if not self.rerun_of:
            d.result(RERUN, "markdown", ["not established: 39's 503 did not run"])
            return
        old_track, shown, fault = self.rerun_of
        scan = ((d.config.get("about") or {}).get("loops_s") or {}).get("scan")
        if scan is None:
            d.result(RERUN, "markdown", ["not established: the config gives no scan period"])
            return
        await self.steer("heal", fault)
        old_id = shown["request_id"]

        async def reopened() -> bool:
            return (await d.status(old_track.document_id))["latest"]["request_id"] != old_id

        await d.until("the platform reruns the failed version", reopened, RERUN_LIMIT_S)
        status = await d.status(old_track.document_id)
        new_id = status["latest"]["request_id"]
        from tools.e2e.run import Track  # the driver's own record of a request it follows

        track = Track(
            old_track.document_id,
            "markdown",
            "1",
            old_track.word,
            new_id,
            old_track.uid,
            time.monotonic(),
            time.monotonic(),
        )
        d.watchers.append(asyncio.create_task(d.watch(track, d.source)))
        request, status = await d.final(track)
        problems = verdict.ready(request, status, d.names, "1")
        if request["state"] == "succeeded":
            await d.until("the query finds the rerun", lambda: track.hit)
        track.stop = True
        old = await d.request(old_id)
        problems += verdict.rerun(old, request, status, scan)
        d.result(
            RERUN,
            "markdown",
            problems,
            seen=track,
            failure={
                "failed": old_id,
                "retried_by": old.get("retried_by"),
                "rerun": new_id,
                "initiator": request.get("initiator"),
                "retry_of": request.get("retry_of"),
                "failed_at": old["terminal_at"],
                "rerun_created_at": request["created_at"],
            },
        )
