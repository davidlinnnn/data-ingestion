"""#510: the end-to-end flow's driver. It acts as a Source and as two projection owners against
one Knowledge Platform, local (`tools.e2e.up`) or deployed, and judges eight scenarios
(docs/validation/510/DESIGN.md §3) and, from #588, the timeline and the mid-flight ones (§9)
from what the Source routes and the query show.

    .venv/bin/python -m tools.e2e.run CONFIG.json [--scenarios 1,3,6,7,8,9,...,16,control]
        [--evidence OUT.json] [--files FILE ...]

CONFIG.json: docs/validation/510/README.md lists its keys; `about` is copied into the
output. The driver runs examples/
per_document.py and examples/per_resource.py unchanged as Temporal workers at
`temporal.address`, with stores it controls: the per-document owner's store fails the first
offer of a Document of the `-s8` Resource, and the per-Resource owner pauses in a batch of the
`-s3` Resource. Scenarios 2 and 5 ride on 1's submission, 4 on 3's; 6 and 7 need 1; 10 rides
on 9's. Scenarios 9 to 15 time their actions with the owners' gates (`Counting`), the moment
of submission and a long PDF; 16 needs `read_credential` in CONFIG.json and is not run unless
named.
`--files` adds one batch of the given files (.pdf, .md, or a directory holding one .md and the
files it refers to) and times it against the 1-hour target; `--scenarios none` runs only that.

Every Resource and document_id carries a new run id. Exit 0 when every scenario passed and
every control failed as expected.
"""

import argparse
import asyncio
import contextlib
import contextvars
import hashlib
import json
import logging
import mimetypes
import random
import secrets
import string
import sys
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC
from importlib.resources import files
from pathlib import Path
from typing import Any

import httpx
from temporalio.api.enums.v1 import PendingActivityState, TimeoutType
from temporalio.client import Client as Temporal
from temporalio.client import WorkflowFailureError
from temporalio.worker import Worker

from examples.per_document import Index, IndexActivities, IndexDocuments, IndexRun
from examples.per_resource import Batching, GenerateWiki, Wiki, WikiActivities, WikiRun
from kp_sdk import Client
from kp_sdk.handoff import Answer, Kind
from kp_sdk.handoff_client import HandoffClient
from tools.e2e import verdict
from tools.e2e.failures import FIXED_AGAIN, HELD, MODEL_FAULTS, RERUN, SOURCE_ERRORS, Failures

POLL_S = 0.5
LIMIT_S = 600  # each wait's limit; also the ruled targets of a normal update and a deletion
BATCH_LIMIT_S = 3600  # the ruled target of the first batch (#83 scope 1)
OBSERVE_S = 60  # how long the never-take control is watched
WINDOW_S = 3.0  # the per-Resource owner's batching window
HOLD_S = 5  # the per-Resource owner's pause per Document in the -s3 Resource
ATTEMPTS = 5  # a read's attempts on a lost connection, with the SDK's doubling wait (#579)
PAGES = 20  # a PDF this long stays in canonical processing for seconds (DESIGN.md §9.2)
HOLD_CAP_S = 45  # an owner held at a gate goes on after this: below wait_s and write_window_s
GATE_MARGIN_S = 10  # what the registered wait_s and write_window_s must exceed the cap by
HOLD_WRITE_S = 15  # scenario 14 holds the write window open this long: past an enforce run of 5 s
GATE_S = 120  # an owner reaches its gate within this, or the scenario fails
OWNER_FREE_S = 5  # a hold ends this long before scenario 15's second offer is due, or waits
REMOVAL_POLL_S = 2.0  # the per-document owner's removals-only take while a round runs
REMOVAL_SLACK_S = 5  # "offered at once" (spec §7.4 Reports): within the poll and this
KILL_AFTER_TAKE_S = 0.2  # a batch owner is stopped this long after an empty take came back (§10.3)
RESTART_SLACK_S = 120  # a restart scenario's workflow ends within its activity timeout and this
OWNER = [sys.executable, "-m", "tools.e2e.owner"]  # the owner a restart scenario stops
SOON_AGAIN_S = 1.0  # default scenarios stop no worker: no attempt outlives its failure (§11.12)
CUT_FACTOR, CUT_FLOOR_S = 3, 60  # scenario 13: the cut processing ends within this bound
MEDIA = {"pdf": "application/pdf", "markdown": "text/markdown"}
FINAL = ("succeeded", "failed", "cancelled")


class Local(httpx.HTTPTransport):
    """Sends every call to the local api's port: it names an https origin in its upload URLs,
    and the SDK refuses an upload URL on another origin than its base URL."""

    def __init__(self, to: str) -> None:
        super().__init__()
        self.to = httpx.URL(to)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        to = self.to
        request.url = request.url.copy_with(scheme=to.scheme, host=to.host, port=to.port)
        return super().handle_request(request)


class Failing(Index):
    """The per-document owner's store; a read of a uid in `failing` fails."""

    def __init__(self) -> None:
        super().__init__()
        self.failing: set[str] = set()

    def get(self, uid: str):
        if uid in self.failing:
            raise RuntimeError("the store is down")
        return super().get(uid)


def key(work) -> str:
    """The Source's own key of the Resource: an offer names it by its full identifier, the
    percent-encoded Source, `/` and the key (kp_admission.resources)."""
    return work.resource_id.split("/", 1)[-1]


@dataclass
class Gate:
    """Where an owner waits for the driver: `reached` once it arrives, on until `release`, or
    until `cap` seconds pass: then `expired`, and the moment the gate was for is not established."""

    reached: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    cap: float = HOLD_CAP_S
    expired: bool = False

    def problems(self) -> list[str]:
        if not self.expired:
            return []
        return [f"not established: the owner's gate expired after {self.cap:.0f} s"]


class Counting:
    """An owner's handoff client that records each call's Documents and time. `closed` holds
    every take back; a take of the -s8 Resource makes `store` fail that Document until its
    `failed` report; a "still working" of the -s3 Resource pauses HOLD_S. For #588, by
    Resource: `gates` holds the owner before a `confirm` ("confirm") or after one answered
    `write` ("written"), and a Document of a Resource in `hide` is taken from the platform and
    kept from the owner the first time, so nothing answers that offer."""

    def __init__(self, inner: HandoffClient, store: Failing | None = None) -> None:
        self.inner, self.store = inner, store
        self.calls: list[tuple[str, list[str], float]] = []
        self.closed = False
        self.failed_once: set[str] = set()
        self.gates: dict[tuple[str, str], Gate] = {}
        self.hide: set[str] = set()
        self.hidden: set[str] = set()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def of(self, operation: str, uids: set[str]) -> list[tuple[list[str], float]]:
        return [(u, t) for op, u, t in self.calls if op == operation and uids & set(u)]

    def record(self, operation: str, works) -> None:
        self.calls.append((operation, [w.uid for w in works], time.monotonic()))

    async def take(self, *args, **kwargs):
        if self.closed:
            return []
        works = await self.inner.take(*args, **kwargs)
        self.record("take", [w for w in works if w.kind is not Kind.REMOVAL])
        self.record("take_removal", [w for w in works if w.kind is Kind.REMOVAL])
        for w in works:
            if self.store and w.resource_id.endswith("-s8") and w.uid not in self.failed_once:
                self.store.failing.add(w.uid)
        hidden = [w for w in works if key(w) in self.hide and w.uid not in self.hidden]
        self.hidden |= {w.uid for w in hidden}
        return [w for w in works if w not in hidden]

    async def gate(self, point: str, works) -> None:
        for at in {(point, key(w)) for w in works}:
            gate = self.gates.get(at)
            if gate and not gate.release.is_set():
                gate.reached.set()
                try:
                    await asyncio.wait_for(gate.release.wait(), gate.cap)
                except TimeoutError:
                    gate.expired = True

    async def confirm(self, works):
        await self.gate("confirm", works)
        self.record("confirm", works)
        answers = await self.inner.confirm(works)
        if any(c.answer is Answer.WRITE for c in answers):
            await self.gate("written", works)
        return answers

    async def done(self, works):
        self.record("done", works)  # as the call starts: the window ends on the platform's side
        return await self.inner.done(works)

    async def failed(self, works, reason):
        refused = await self.inner.failed(works, reason)
        self.record("failed", works)
        for w in works:
            self.failed_once.add(w.uid)
            if self.store:
                self.store.failing.discard(w.uid)
        return refused

    async def working(self, works, stage=None, progress=None):
        result = await self.inner.working(works, stage, progress)
        if any(w.resource_id.endswith("-s3") for w in works):
            await asyncio.sleep(HOLD_S)
        return result


@dataclass
class Track:
    """One submission of one Document, and what the Source was shown of it."""

    document_id: str
    fmt: str
    version: str
    word: str
    request_id: str
    uid: str
    submitted: float
    finalized: float
    first_status: int = 0
    samples: list[tuple[float, dict, dict]] = field(default_factory=list)
    hit: dict | None = None
    hit_at: float | None = None
    stop: bool = False
    poll: float = POLL_S
    item: dict = field(default_factory=dict)  # as submitted: the same files can be sent again


def pdf(pages: list[list[str]]) -> bytes:
    """A PDF with a text layer, a page for each list of lines."""
    kids = " ".join(f"{4 + 2 * n} 0 R" for n in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for n, lines in enumerate(pages):
        text = "BT /F1 14 Tf 72 720 Td 20 TL " + " ".join(f"({x}) Tj T*" for x in lines) + " ET"
        objects += [
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + 2 * n} 0 R"
            " /Resources << /Font << /F1 3 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    size = len(objects) + 1
    return out + f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


def measure(path: Path) -> dict[str, Any]:
    """A file's `sha256` and `size`, as a declaration gives them (Source API §5.1)."""
    data = path.read_bytes()
    return {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


@contextlib.asynccontextmanager
async def spawned(command: list[str], config: dict, name: str, lines: list[dict]):
    """A child process given `config` as one line on its stdin, which stays open. Each JSON
    line it prints is added to `lines` with `process`, its `name`, and `seen`, when it was read
    on this clock. However the block ends, the process is killed and waited for: an owner left
    running would go on taking from its projection (DESIGN.md §10.2)."""
    pipe = asyncio.subprocess.PIPE
    process = await asyncio.create_subprocess_exec(*command, stdin=pipe, stdout=pipe)
    assert process.stdin and process.stdout
    stdout = process.stdout

    async def follow() -> None:
        async for raw in stdout:
            with contextlib.suppress(ValueError, TypeError):  # not a JSON object: not a line
                lines.append(json.loads(raw) | {"process": name, "seen": time.monotonic()})

    reader = asyncio.create_task(follow())
    try:
        process.stdin.write(json.dumps(config).encode() + b"\n")
        await process.stdin.drain()
        yield process
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
        await reader  # to the end of its output: what it printed last is read


TRACKS: contextvars.ContextVar[list["Track"]] = contextvars.ContextVar("tracks")


def watched(track: "Track") -> None:
    """`track` belongs to the scenario running in this context: stopped if it raises."""
    with contextlib.suppress(LookupError):
        TRACKS.get().append(track)


class Driver:
    def __init__(self, config: dict, scratch: Path) -> None:
        self.config, self.scratch = config, scratch
        self.run = secrets.token_hex(3)
        self.stall: tuple[Track, Gate] | None = None  # scenario 15: its Document, its gate
        transport = lambda: Local(config["local_http"]) if config.get("local_http") else None  # noqa: E731
        self.source = Client(
            config["platform_url"], config["source_credential"], transport=transport()
        )
        control = config.get("control")
        self.control = control and Client(
            config["platform_url"], control["source_credential"], transport=transport()
        )
        reader = config.get("read_credential")  # the main Source's, with `read` (scenario 16)
        self.reader = reader and Client(config["platform_url"], reader, transport=transport())
        self.query = httpx.Client(
            base_url=config["query_url"],
            headers={"authorization": f"Bearer {config['query_token']}"},
            timeout=60,
        )
        self.names = [
            config["reference"],
            config["per_document"]["projection"],
            config["per_resource"]["projection"],
        ]
        self.index, self.wiki = Failing(), Wiki()
        self.a: Counting
        self.b: Counting
        self.temporal: Temporal
        self.results: list[dict] = []
        self.watchers: list[asyncio.Task] = []
        self.sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
        self.finishing = asyncio.Event()  # every scenario not in the background has run
        self.registered: dict[str, dict] = {}  # each owner's registration, from its summary
        self.long_canonical: list[float] = []  # a 20-page PDF's canonical time, this run

    # the Source's calls, off the event loop: the SDK is synchronous

    async def read_again(
        self, http: httpx.Client, method: str, path: str, **options: Any
    ) -> httpx.Response:
        """A read, with the same attempts and waits as kp_sdk.Client on a lost connection; the
        last error is raised as it is (no PlatformError); 429 and 503 are not repeated."""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return await asyncio.to_thread(http.request, method, path, **options)
            except httpx.TransportError as error:
                if attempt == ATTEMPTS:
                    raise
                logging.warning("%s %s: %s; repeating", method, path, type(error).__name__)
                await self.sleep(2**attempt)
        raise AssertionError("unreachable")

    async def get(self, path: str, client: Client | None = None) -> tuple[int, dict]:
        response = await self.read_again((client or self.source).http, "GET", path)
        return response.status_code, response.json()

    async def request(self, request_id: str, client: Client | None = None) -> dict:
        return (await self.get(f"/v1/requests/{request_id}", client))[1]

    async def status(self, document_id: str, client: Client | None = None) -> dict:
        return (await self.get(f"/v1/documents/{document_id}/status", client))[1]

    async def register(self, resource: str, client: Client | None = None) -> None:
        put = (client or self.source).http.put
        (await asyncio.to_thread(put, f"/v1/resources/{resource}")).raise_for_status()

    async def search(self, word: str, uid: str | None = None) -> list[dict]:
        response = await self.read_again(  # a read, though a POST
            self.query, "POST", "/v1/entries:search", json={"query": word, "limit": 100}
        )
        response.raise_for_status()
        return [h for h in response.json()["results"] if uid in (None, h["document_uid"])]

    def file(self, name: str, fmt: str, word: str, pages: int = 1) -> list[dict]:
        lines = [f"End to end check {name}", f"This revision mentions {word} once"]
        if fmt == "pdf":
            path = self.scratch / f"{name}.pdf"
            more = [
                [f"Page {n} of the check", f"Line {n} of filler text"] for n in range(2, pages + 1)
            ]
            path.write_bytes(pdf([lines, *more]))
            return [
                {"path": "main.pdf", "role": "main", "media_type": MEDIA[fmt], "local": str(path)}
            ]
        path = self.scratch / f"{name}.md"
        path.write_text(f"# {lines[0]}\n\n{lines[1]}.\n\n![Three steps in order](check.png)\n")
        picture = self.scratch / "check.png"
        picture.write_bytes((files("kp_admission") / "check.png").read_bytes())
        return [
            {"path": "main.md", "role": "main", "media_type": MEDIA[fmt], "local": str(path)},
            {
                "path": "check.png",
                "role": "attachment",
                "media_type": "image/png",
                "local": str(picture),
            },
        ]

    async def submit(
        self,
        resource: str,
        documents: list[tuple[str, str, str]],
        client: Client | None = None,
        attach: dict[str, list[dict]] | None = None,
        pages: int = 1,
    ) -> list[Track]:
        """One batch of (document_id, format, source_version); each is then watched. A PDF has
        `pages` pages."""
        client = client or self.source
        # a given file's text is not known: no word to search for
        words = [
            "" if attach else "zq" + "".join(random.choices(string.ascii_lowercase, k=12))
            for _ in documents
        ]
        items: list[Mapping[str, Any]] = [
            {
                "document_id": document_id,
                "source_version": version,
                "resources": [resource],
                "title": document_id,
                "files": (attach or {}).get(document_id)
                or self.file(f"{document_id}-v{version}".replace(":", "-"), fmt, word, pages),
            }
            for (document_id, fmt, version), word in zip(documents, words, strict=True)
        ]
        submitted = time.monotonic()
        batch = await asyncio.to_thread(client.submit, items)
        finalized = time.monotonic()
        tracks = []
        for (document_id, fmt, version), word, item, sent in zip(
            documents, words, batch["items"], items, strict=True
        ):
            if "request_id" not in item:
                raise RuntimeError(f"{document_id} was not accepted: {item}")
            track = Track(
                document_id,
                fmt,
                version,
                word,
                item["request_id"],
                item["document_uid"],
                submitted,
                finalized,
                item=dict(sent),
            )
            self.watchers.append(asyncio.create_task(self.watch(track, client)))
            watched(track)
            tracks.append(track)
        return tracks

    async def watch(self, track: Track, client: Client, searching: bool = True) -> None:
        """Polls the request and then the Document's status, and the query until the first hit."""
        while not track.stop:
            code, request = await self.get(f"/v1/requests/{track.request_id}", client)
            track.first_status = track.first_status or code
            _, status = await self.get(f"/v1/documents/{track.document_id}/status", client)
            if code == 200:
                track.samples.append((time.monotonic(), request, status))
            if searching and track.word and track.hit is None and client is self.source:
                hits = [h for h in await self.search(track.word, track.uid) if not h["stale"]]
                if hits:
                    track.hit, track.hit_at = hits[0], time.monotonic()
            await asyncio.sleep(track.poll)

    async def until(self, what: str, condition, limit: float = LIMIT_S) -> None:
        end = time.monotonic() + limit
        while True:
            found = condition()
            if asyncio.iscoroutine(found):
                found = await found
            if found:
                return
            for task in self.watchers:
                if task.done() and not task.cancelled() and task.exception():
                    raise RuntimeError(f"a watcher stopped: {task.exception()!r}")
            if time.monotonic() > end:
                raise TimeoutError(f"not within {limit:.0f} s: {what}")
            await asyncio.sleep(POLL_S / 2)

    async def owner_free(self, hold_s: float) -> None:
        """Before a scenario holds the per-document owner for up to `hold_s`: a held owner takes
        removals only, so scenario 15's second offer needs it free when that offer comes due. A
        hold that would cover that moment waits for scenario 15's second take first."""
        if self.stall is None:
            return
        track, gate = self.stall
        takes = [t for _, t in self.a.of("take", {track.uid})]
        if not takes or gate.reached.is_set():
            return
        wait_s = self.registered["per-document"]["wait_s"]
        left = takes[0] + wait_s + verdict.RETRY_S - time.monotonic()
        if left < hold_s + OWNER_FREE_S:
            with contextlib.suppress(TimeoutError):  # scenario 15 then judges its own take
                limit = max(left, 0) + verdict.REOFFER_SLACK_S
                await self.until("scenario 15's second take", gate.reached.is_set, limit)

    async def final(self, track: Track, limit: float = LIMIT_S) -> tuple[dict, dict]:
        try:
            await self.until(
                f"{track.document_id}'s request is final",
                lambda: track.samples and track.samples[-1][1]["state"] in FINAL,
                limit,
            )
        except TimeoutError as late:
            raise TimeoutError(f"{late}; last seen {transitions(track)[-1:]}") from None
        _, request, status = track.samples[-1]
        return request, status

    # results

    def times(self, track: Track, request: dict) -> dict:
        first = lambda found: next(  # noqa: E731
            (round(t - track.finalized, 2) for t, r, s in track.samples if found(r, s)), None
        )
        done = lambda owner: next(  # noqa: E731
            (
                round(t - track.finalized, 2)
                for _, t in owner.of("done", {track.uid})
                if t >= track.finalized
            ),
            None,
        )
        return {
            "accept_s": round(track.finalized - track.submitted, 2),
            "queue_and_process_s": first(
                lambda r, s: r["phase"] == "projections" or r["state"] in FINAL
            ),
            "reference_served_s": first(
                lambda r, s: verdict.row(r, self.names[0]).get("state") == "served"
            ),
            "per_document_done_s": done(self.a),
            "per_resource_done_s": done(self.b),
            "end_s": request["terminal_at"]
            and round(verdict.seconds(request["terminal_at"], request["created_at"]), 2),
            "searchable_s": track.hit_at and round(track.hit_at - track.finalized, 2),
            # for reference only: queueing and processing cannot be told apart more finely
            "queued_last_seen_s": max(
                (
                    round(t - track.finalized, 2)
                    for t, r, _ in track.samples
                    if r["state"] == "queued"
                ),
                default=None,
            ),
        }

    def result(
        self,
        scenario: str,
        fmt: str,
        problems: list[str],
        times: dict | None = None,
        targets: dict | None = None,
        seen: Track | None = None,
        notes: list[str] | None = None,
        restart: dict | None = None,
        failure: dict | None = None,
    ) -> None:
        """`targets` names the times that have a ruled limit: each is checked as a range.
        `notes` names a sub-check this instance cannot establish: printed, not failed.
        `restart` is what a restart scenario recorded around its kill, for the evidence.
        `failure` is what a Source read of a failed request, its whole `error` (#638)."""
        times, targets = times or {}, targets or {}
        for name, limit in targets.items():
            if not verdict.within(times.get(name), limit):
                problems.append(f"{name} is {times.get(name)}, not within 0 to {limit} s")
        entry = {
            "scenario": scenario,
            "format": fmt,
            "pass": not problems,
            "problems": problems,
            "times": times,
            "targets": targets,
        }
        if notes:
            entry["notes"] = notes
        if seen:
            entry["seen"] = transitions(seen)
        if restart:
            entry["restart"] = restart
        if failure:
            entry["failure"] = failure
        self.results.append(entry)
        shown = {k: v for k, v in entry.items() if k not in ("seen", "restart", "failure")}
        print(json.dumps(shown), flush=True)

    async def attempt(self, scenario: str, fmt: str, body) -> Any:
        """A scenario that raises fails with what was last seen, its watchers stop; the run goes
        on."""
        tracks: list[Track] = []
        token = TRACKS.set(tracks)
        try:
            return await body
        except Exception as error:  # noqa: BLE001
            for track in tracks:
                track.stop = True
            self.result(scenario, fmt, [f"{type(error).__name__}: {error}"])
            return None
        finally:
            TRACKS.reset(token)

    # scenarios

    async def first_submission(self, fmt: str) -> Track | None:
        """Scenarios 1, 2 and 5: one Document, from declaration to every projection's done."""
        [track] = await self.submit(f"{self.run}-s1", [(f"{self.run}:d1-{fmt}", fmt, "1")])
        request, status = await self.final(track)
        if request["state"] == "succeeded":  # else there is nothing to wait for
            await self.until(f"the query finds {track.document_id}", lambda: track.hit)
        track.stop = True
        self.result(
            "1 submit to searchable",
            fmt,
            verdict.ready(request, status, self.names, "1"),
            self.times(track, request),
            {"searchable_s": LIMIT_S},
            track,
        )

        problems = self.one_by_one(track.uid) + self.holds(track.uid, status)
        if verdict.row(request, self.names[1]).get("state") != "served":
            problems.append("the per-document row is not served")
        self.result("2 per-document owner", fmt, problems)

        problems = verdict.path([(r, s) for _, r, s in track.samples])
        if track.first_status != 200:
            problems.append(f"the first request read answered {track.first_status}")
        self.result("5 status all the way", fmt, problems)
        return track

    def one_by_one(self, uid: str) -> list[str]:
        problems = []
        for operation in ("confirm", "done"):
            calls = self.a.of(operation, {uid})
            if not calls or any(len(uids) != 1 for uids, _ in calls):
                problems.append(f"per-document {operation} calls: {[len(u) for u, _ in calls]}")
        return problems

    async def mini_batch(self, formats: list[str]) -> None:
        """Scenarios 3 and 4: four Documents of one Resource, written and reported together."""
        mixed = [formats[i % len(formats)] for i in range(4)]
        self.b.closed = True  # the owner takes once all four wait for it: one batch
        try:
            tracks = await self.submit(
                f"{self.run}-s3", [(f"{self.run}:d3-{i}-{f}", f, "1") for i, f in enumerate(mixed)]
            )
            await self.until(
                "the four requests wait for projections",
                lambda: all(
                    t.samples and t.samples[-1][1]["phase"] == "projections" for t in tracks
                ),
            )
        finally:
            self.b.closed = False
        ends = [await self.final(t) for t in tracks]
        for t in tracks:
            t.stop = True
        uids = {t.uid for t in tracks}
        problems = [p for r, s in ends for p in verdict.ready(r, s, self.names, "1")]
        for operation in ("confirm", "done"):
            calls = [sorted(u) for u, _ in self.b.of(operation, uids)]
            if calls != [sorted(uids)]:
                problems.append(
                    f"per-Resource {operation} calls carried {[len(c) for c in calls]} Documents"
                )
        self.result(
            "3 mini-batch owner",
            "+".join(sorted(set(mixed))),
            problems,
            {"per_resource_done_s": self.times(tracks[0], ends[0][0])["per_resource_done_s"]},
        )

        name = self.names[2]

        def working(request: dict, status: dict) -> bool:
            mine, details = (
                verdict.row(request, name),
                verdict.row(request, name).get("details") or {},
            )
            return (
                (request["state"], request["phase"]) == ("processing", "projections")
                and mine.get("state") == "waiting"
                and mine.get("taken_at") is not None
                and details.get("stage") == "generate"
                and (details.get("progress") or {}).get("total") == 4
                and details["progress"]["unit"] == "documents"
                and status["canonical"]["state"] == "ready"
                and status["readiness"] != "ready"
            )

        seen = [t for t in tracks if any(working(r, s) for _, r, s in t.samples)]
        self.result(
            "4 progress while working",
            "+".join(sorted(set(mixed))),
            [] if seen else ["no sample showed the waiting row with its take time and progress"],
            seen=tracks[0],
        )

    async def new_version(self, first: Track) -> Track:
        """Scenario 6: new content of the same Document replaces the old everywhere."""
        fmt = first.fmt
        [track] = await self.submit(f"{self.run}-s1", [(first.document_id, fmt, "2")])
        request, status = await self.final(track)
        await self.until("the query finds the new revision", lambda: track.hit)
        track.stop = True
        problems = verdict.ready(request, status, self.names, "2")
        assert track.hit
        if track.hit["source_revision_id"] != request["source_revision_id"]:
            problems.append("the hit is not of the new Source Revision")
        await self.until(
            "the old revision's word is gone", lambda: self.gone(first.word, track.uid)
        )
        problems += self.holds(track.uid, status)
        self.result(
            "6 new version",
            fmt,
            problems,
            self.times(track, request),
            {"searchable_s": LIMIT_S},
            track,
        )
        return track

    async def gone(self, word: str, uid: str) -> bool:
        return not await self.search(word, uid)

    async def delete(self, track: Track) -> tuple[list[str], Track]:
        """`DELETE` of `track`'s Document, whose request is then watched as a Track."""
        called = time.monotonic()
        path = f"/v1/documents/{track.document_id}"
        response = await asyncio.to_thread(self.source.http.delete, path)
        problems = (
            [] if response.status_code == 202 else [f"DELETE answered {response.status_code}"]
        )
        deleted = response.json()
        if deleted.get("kind") != "delete":
            problems.append(f"kind is {deleted.get('kind')}")
        watch = Track(
            track.document_id,
            track.fmt,
            "",
            track.word,
            deleted["request_id"],
            track.uid,
            called,
            time.monotonic(),
        )
        task = asyncio.create_task(self.watch(watch, self.source, searching=False))
        self.watchers.append(task)
        watched(watch)
        return problems, watch

    async def deletion(self, track: Track) -> None:
        """Scenario 7: a Source Deletion reaches every projection and is judged complete."""
        fmt = track.fmt
        problems, watch = await self.delete(track)
        not_found: list[float] = []

        async def unfindable() -> bool:
            if not await self.search(track.word, track.uid):
                not_found.append(time.monotonic())
            return bool(not_found)

        await self.until("the query no longer finds it", unfindable)
        await self.until(
            "the delete request succeeded",
            lambda: watch.samples and watch.samples[-1][1]["state"] == "succeeded",
        )
        watch.stop = True
        _, request, status = watch.samples[-1]
        states = {r["projection"]: r["state"] for r in request["projections"]}
        if states != dict.fromkeys(self.names, "removed"):
            problems.append(f"delete rows: {states}")
        deletion = status["deletion"] or {}
        if (
            status["readiness"],
            deletion.get("state"),
            deletion.get("held_by"),
            status["canonical"],
        ) != ("deleted", "succeeded", [], None):
            problems.append(f"status after the judgment: {status['readiness']}, {deletion}")
        if odd := {s["readiness"] for _, _, s in watch.samples} - {"deleting", "deleted"}:
            problems.append(f"readiness seen during the deletion: {sorted(odd)}")
        if await self.search(track.word, track.uid):
            problems.append("the query still finds it")
        if self.stores_hold(track.uid):
            problems.append("an owner's store still holds it")
        times = {
            "deletion_s": round(verdict.seconds(request["terminal_at"], request["created_at"]), 2),
            "not_found_s": round(not_found[0] - watch.finalized, 2),
        }
        self.result("7 deletion", fmt, problems, times, {"deletion_s": LIMIT_S}, watch)

    async def retry(self, fmt: str) -> None:
        """Scenario 8: a write reported failed is offered again and then succeeds."""
        [track] = await self.submit(f"{self.run}-s8", [(f"{self.run}:d8-{fmt}", fmt, "1")])
        request, status = await self.final(track, 300)
        track.stop = True
        name = self.names[1]
        problems = verdict.ready(request, status, self.names, "1")

        def failing(request: dict, status: dict) -> bool:
            mine = verdict.row(request, name)
            return (
                (request["state"], request["phase"]) == ("processing", "projections")
                and mine.get("state") == "failed"
                and bool((mine.get("error") or {}).get("reason"))
                and status["readiness"] != "ready"
            )

        if not any(failing(r, s) for _, r, s in track.samples):
            problems.append("no sample showed the failed row while the request was processing")
        takes, failures = self.a.of("take", {track.uid}), self.a.of("failed", {track.uid})
        waited = None
        if (len(takes), len(failures)) != (2, 1):
            problems.append(
                f"the owner took it {len(takes)} times and reported failed {len(failures)} times"
            )
        else:
            waited = round(takes[1][1] - failures[0][1], 2)
            if not verdict.within(waited, LIMIT_S) or waited < verdict.RETRY_S - 1:
                problems.append(
                    f"offered again after {waited} s, expected at least {verdict.RETRY_S} s"
                )
        self.result(
            "8 failed then retried",
            fmt,
            problems,
            self.times(track, request) | {"offered_again_after_s": waited},
            seen=track,
        )

    async def never_taken(self, fmt: str) -> None:
        """The control: a Source whose one required projection never takes must not succeed."""
        control, name = self.control, self.config["control"]["projection"]
        resource = f"{self.run}-ctl"
        assert control
        await self.register(resource, control)
        [track] = await self.submit(resource, [(f"{self.run}:c1-{fmt}", fmt, "1")], control)
        await self.until(
            "the control's request waits for projections",
            lambda: track.samples and track.samples[-1][1]["phase"] == "projections",
        )
        start = len(track.samples) - 1
        await asyncio.sleep(OBSERVE_S)
        track.stop = True
        watched = track.samples[-1][0] - track.samples[start][0]
        problems = [] if watched >= OBSERVE_S - 5 else [f"watched only {watched:.0f} s"]
        for _, request, status in track.samples[start:]:
            mine = verdict.row(request, name)
            if (
                request["state"],
                request["phase"],
                mine.get("state"),
                mine.get("taken_at"),
                status["readiness"],
            ) != ("processing", "projections", "waiting", None, "canonical_ready"):
                problems.append(
                    f"seen {request['state']}/{request['phase']}, row {mine}, {status['readiness']}"
                )
                break
        _, request, status = track.samples[-1]
        if not verdict.ready(request, status, [name], "1"):
            problems.append("scenario 1's verdict passed a Document nobody took")
        self.result(
            "control: a projection that never takes",
            fmt,
            problems,
            {"observed_s": OBSERVE_S},
            seen=track,
        )

    # #588: the timeline and the mid-flight scenarios (DESIGN.md §9)

    def stores_hold(self, uid: str) -> bool:
        return uid in self.index.entries or any(u == uid for _, u in self.wiki.entries)

    def holds(self, uid: str, status: dict) -> list[str]:
        held = self.index.entries.get(uid)
        if not held or held.canonical_revision_id != status["canonical"]["canonical_revision_id"]:
            return ["the per-document store does not hold the current Canonical Revision"]
        return []

    def too_short(self) -> list[str]:
        """The owners' registered waits the gates must stay below (DESIGN.md §9.5)."""
        least = HOLD_CAP_S + GATE_MARGIN_S
        return [
            f"not established: the {owner} owner's {name} is {registration[name]} s, not above"
            f" the gates' {least} s (README: a deployed instance)"
            for owner, registration in self.registered.items()
            for name in ("wait_s", "write_window_s")
            if registration[name] <= least
        ]

    async def resend(self, track: Track, status: str) -> list[str]:
        """The same files of `track` declared again, between two reads of its request; judged on
        the declaration's own answer, before any finalize (scenario 10)."""
        item = dict(track.item) | {
            "files": [
                {k: v for k, v in f.items() if k != "local"} | measure(Path(f["local"]))
                for f in track.item["files"]
            ]
        }
        before = await self.request(track.request_id)
        response = await asyncio.to_thread(
            self.source.http.post,
            "/v1/batches",
            json={"items": [item]},
            headers={"idempotency-key": secrets.token_hex(16)},
        )
        after = await self.request(track.request_id)
        if response.status_code != 201:
            return [f"the declaration answered {response.status_code}"]
        latest = (await self.status(track.document_id))["latest"]["request_id"]
        return verdict.resent(response.json(), track.request_id, [before, after], latest, status)

    async def timeline(self) -> None:
        """Scenarios 9 and 10: a long PDF seen in canonical processing, then served by retrieval
        while the per-Resource owner holds its take before `confirm`; the same files sent again
        while it is in canonical processing and once it is done."""
        resource, reference, wiki = f"{self.run}-s9", self.names[0], self.names[2]
        gate = self.b.gates[("confirm", resource)] = Gate()
        try:
            [track] = await self.submit(resource, [(f"{self.run}:d9", "pdf", "1")], pages=PAGES)
            first = await self.resend(track, "queued")
            await self.until(
                "retrieval serves it while the per-Resource owner holds its take",
                lambda: (
                    track.samples
                    and (
                        track.samples[-1][1]["state"] in FINAL
                        or any(
                            verdict.writing(x, track.hit_at, reference, wiki) for x in track.samples
                        )
                    )
                ),
            )
        finally:
            gate.release.set()
        request, status = await self.final(track)
        if request["state"] == "succeeded":
            await self.until(f"the query finds {track.document_id}", lambda: track.hit)
        track.stop = True
        times = self.times(track, request)
        if times["queue_and_process_s"] is not None:
            self.long_canonical.append(times["queue_and_process_s"])
        self.result(
            "9 timeline: retrieval first, the wiki still writing",
            "pdf",
            gate.problems() + verdict.timeline(track.samples, track.hit_at, reference, wiki),
            times,
            {"searchable_s": LIMIT_S},
            track,
        )
        second = await self.resend(track, "unchanged")
        self.result(
            "10 resend the same files",
            "pdf",
            [f"in canonical processing: {p}" for p in first] + [f"once done: {p}" for p in second],
        )

    async def kept(self) -> None:
        """Scenario 11: version 2 accepted while the per-document owner holds its take of version 1
        before `confirm`; the write of version 1 lands first (Source API §6.3)."""
        resource, writer = f"{self.run}-s11", self.names[1]
        document_id = f"{self.run}:d11"
        await self.owner_free(
            HOLD_CAP_S
        )  # held until version 2 is accepted, the gate's cap at most
        gate = self.a.gates[("confirm", resource)] = Gate()
        moments: list[tuple[dict, dict, dict]] = []
        try:
            [old] = await self.submit(resource, [(document_id, "markdown", "1")])
            await self.until("the per-document owner holds version 1", gate.reached.is_set, GATE_S)
            [new] = await self.submit(resource, [(document_id, "markdown", "2")])
            await self.until(
                "version 2's content is accepted",
                lambda: (
                    new.samples
                    and (
                        new.samples[-1][1]["phase"] == "projections"
                        or new.samples[-1][1]["state"] in FINAL
                    )
                ),
            )
            self.a.closed = True  # the moment lasts from version 1's done to the next take
        finally:
            gate.release.set()

        async def seen() -> bool:
            moment = (
                await self.request(old.request_id),
                await self.request(new.request_id),
                await self.status(document_id),
            )
            moments.append(moment)
            return not verdict.kept([moment], writer)

        try:
            with contextlib.suppress(TimeoutError):
                await self.until("version 1 served first", seen, HOLD_CAP_S)
        finally:
            self.a.closed = False
        request, status = await self.final(new)
        await self.until("the query finds version 2", lambda: new.hit)
        await self.until("version 1's word is gone", lambda: self.gone(old.word, new.uid))
        old_request, _ = await self.final(old)
        old.stop = new.stop = True
        problems = gate.problems()
        accepted = next((t for t, r, _ in new.samples if r["phase"] == "projections"), None)
        confirms = self.a.of("confirm", {old.uid})
        if accepted is None or not confirms or confirms[0][1] < accepted:
            problems.append(
                "not established: version 1 was not confirmed after version 2 was seen accepted"
            )
        problems += verdict.kept(moments, writer) + verdict.ready(request, status, self.names, "2")
        if (old_request["state"], verdict.row(old_request, writer).get("state")) != (
            "succeeded",
            "served",
        ):
            problems.append(f"version 1's request ended {old_request['state']}")
        problems += self.holds(new.uid, status)
        self.result(
            "11 new version while the owner writes the old",
            "markdown",
            problems,
            self.times(new, request),
            seen=new,
        )

    async def overtaken(self) -> None:
        """Scenario 12: version 2 finalized while version 1 is in canonical processing; both run,
        and version 2 is the current one whichever ends first (spec §3)."""
        resource, document_id = f"{self.run}-s12", f"{self.run}:d12"
        [old] = await self.submit(resource, [(document_id, "pdf", "1")], pages=PAGES)
        before = await self.request(old.request_id)
        [new] = await self.submit(resource, [(document_id, "pdf", "2")])
        after = await self.request(old.request_id)
        problems = verdict.inside([before, after], "when version 2 was finalized")
        old_request, _ = await self.final(old)
        request, _ = await self.final(new)
        await self.until("the query finds version 2", lambda: new.hit)
        await self.until("version 1's word is gone", lambda: self.gone(old.word, new.uid))
        old.stop = new.stop = True
        if (canonical := self.times(old, old_request)["queue_and_process_s"]) is not None:
            self.long_canonical.append(canonical)
        status = await self.status(document_id)
        problems += [f"version 1: {p}" for p in verdict.ready(old_request, status, self.names, "2")]
        problems += verdict.ready(request, status, self.names, "2")
        problems += verdict.forward(
            [s for _, _, s in sorted(old.samples + new.samples, key=lambda x: x[0])]
        )
        problems += self.holds(new.uid, status)
        self.result(
            "12 new version while the old is in canonical processing",
            "pdf",
            problems,
            self.times(new, request),
            seen=old,
        )

    async def judged(self, track: Track, watch: Track, process: list[dict]) -> None:
        """Until the deletion `watch` follows is judged, reading `track`'s request each time."""

        async def done() -> bool:
            process.append(await self.request(track.request_id))
            return bool(watch.samples) and watch.samples[-1][1]["state"] == "succeeded"

        await self.until("the delete request succeeded", done)
        watch.stop = True

    async def cancelled(self) -> None:
        """Scenario 13: a deletion while the request is in canonical processing. The processing
        runs on and its result must not be accepted: checked again once the other scenarios ran
        and a bound passed, CUT_FACTOR times the longest canonical time of the same 20-page PDF
        in this run (9, 12), at least CUT_FLOOR_S. No Source route shows that processing end,
        so the bound is no proof (DESIGN.md §9.2)."""
        resource, document_id = f"{self.run}-s13", f"{self.run}:d13"
        [track] = await self.submit(resource, [(document_id, "pdf", "1")], pages=PAGES)
        track.stop = True  # from here this request is read in the reads around the deletion
        reads: list[dict] = []

        async def left_queued() -> bool:
            code, read = await self.get(f"/v1/requests/{track.request_id}")
            reads.append(read)
            return code == 200 and read["state"] != "queued"

        # `queued` does not show that processing runs: `processing` is stored at its first report
        await self.until("scenario 13's request left queued", left_queued)
        before = reads[-1]
        problems, watch = await self.delete(track)
        process: list[dict] = []
        await self.judged(track, watch, process)
        problems += verdict.deleted_midway(
            before, process, [(r, s) for _, r, s in watch.samples], self.names
        )
        _, request, _ = watch.samples[-1]
        times: dict[str, Any] = {
            "deletion_s": round(verdict.seconds(request["terminal_at"], request["created_at"]), 2)
        }
        await self.finishing.wait()
        if self.long_canonical:
            bound = max(CUT_FLOOR_S, CUT_FACTOR * max(self.long_canonical))
            times["cut_processing_bound_s"] = round(bound, 2)
            await asyncio.sleep(max(0.0, watch.submitted + bound - time.monotonic()))
        else:
            problems.append(
                "not established: no 20-page PDF's canonical time in this run (scenario 9 or 12)"
                " bounds the processing the deletion cut"
            )
        status = await self.status(document_id)
        if (status["readiness"], status["canonical"]) != ("deleted", None):
            problems.append(f"at the end: {status['readiness']}, canonical {status['canonical']}")
        if (await self.request(track.request_id))["state"] != "cancelled":
            problems.append("at the end the process request is not cancelled")
        if await self.search(track.word, track.uid):
            problems.append("at the end the query finds it")
        for owner, name in ((self.a, "per-document"), (self.b, "per-Resource")):
            if any(owner.of(op, {track.uid}) for op in ("take", "take_removal", "confirm")):
                problems.append(f"the {name} owner was offered it")
        self.result(
            "13 deletion during canonical processing",
            "pdf",
            problems,
            times,
            {"deletion_s": LIMIT_S},
            watch,
        )

    async def behind_write(self) -> None:
        """Scenario 14: a deletion while the per-document owner's write window is open; the
        removal waits for that write's `done` and then comes at once (spec §7.4 Confirmations,
        Reports), within one write window of the `confirm`."""
        resource, writer = f"{self.run}-s14", self.names[1]
        window = self.registered["per-document"]["write_window_s"]
        await self.owner_free(HOLD_WRITE_S)
        gate = self.a.gates[("written", resource)] = Gate()
        try:
            [track] = await self.submit(resource, [(f"{self.run}:d14", "markdown", "1")])
            await self.until(
                "the per-document owner's write window is open", gate.reached.is_set, GATE_S
            )
            track.stop = True
            before = await self.request(track.request_id)
            problems, watch = await self.delete(track)
            process = [await self.request(track.request_id)]
            await asyncio.sleep(HOLD_WRITE_S)
            held = list(watch.samples)
        finally:
            gate.release.set()
        await self.judged(track, watch, process)
        problems = gate.problems() + problems
        problems += verdict.deleted_midway(
            before, process, [(r, s) for _, r, s in watch.samples], self.names, writer
        )
        notes = []
        enforce = ((self.config.get("about") or {}).get("loops_s") or {}).get("enforce")
        if enforce is None or enforce >= HOLD_WRITE_S:
            notes.append(
                "not established on this instance: the deletion not judged complete while the"
                f" window was open; the enforce period is {enforce or 'not given'}, the window"
                f" held {HOLD_WRITE_S} s"
            )
        elif any(r["state"] == "succeeded" for _, r, _ in held):
            problems.append("the deletion was judged complete while the write window was open")
        uid = track.uid
        confirms, dones = self.a.of("confirm", {uid}), self.a.of("done", {uid})
        removals = self.a.of("take_removal", {uid})
        if not confirms or not dones or not removals:
            problems.append(
                f"per-document: {len(confirms)} confirm, {len(dones)} done,"
                f" {len(removals)} removal takes"
            )
        else:
            done, removal = dones[0][1], removals[0][1]
            soon = REMOVAL_POLL_S + REMOVAL_SLACK_S
            if removal < done:
                problems.append("the removal was offered while the write window was open")
            elif removal > done + soon:
                problems.append(
                    f"the removal was offered {removal - done:.2f} s after the write's done,"
                    f" not at once (within {soon:.0f} s)"
                )
            if removal > confirms[0][1] + window:
                problems.append(
                    f"the removal was offered {removal - confirms[0][1]:.2f} s after the confirm,"
                    f" past the write window of {window} s"
                )
        if self.stores_hold(uid):
            problems.append("an owner's store still holds it")
        if await self.search(track.word, uid):
            problems.append("the query still finds it")
        _, request, _ = watch.samples[-1]
        times = {
            "deletion_s": round(verdict.seconds(request["terminal_at"], request["created_at"]), 2),
            "window_held_s": HOLD_WRITE_S,
        }
        self.result(
            "14 deletion during an owner's write",
            "markdown",
            problems,
            times,
            {"deletion_s": LIMIT_S},
            watch,
            notes,
        )

    async def silent(self) -> None:
        """Scenario 15: an offer the per-document owner takes and never answers stalls at its
        wait's end and is offered again one retry interval later (spec §7.4 Silence); the second
        take is held before `confirm` until the row shows it beside the stall (spec §5.5)."""
        resource, writer = f"{self.run}-s15", self.names[1]
        wait_s = self.registered["per-document"]["wait_s"]
        self.a.hide.add(resource)
        gate = self.a.gates[("confirm", resource)] = Gate()
        [track] = await self.submit(resource, [(f"{self.run}:d15", "markdown", "1")])
        self.stall = (track, gate)
        limit = wait_s + verdict.RETRY_S + LIMIT_S
        try:
            await self.until("the per-document owner takes it again", gate.reached.is_set, limit)

            def second_take() -> bool:
                if not track.samples:
                    return False
                mine = verdict.row(track.samples[-1][1], writer)
                error = mine.get("error") or {}
                return bool(
                    mine.get("taken_at")
                    and error.get("occurred_at")
                    and verdict.seconds(mine["taken_at"], error["occurred_at"]) > 0
                )

            with contextlib.suppress(TimeoutError):
                await self.until("the second take beside the stall", second_take, HOLD_CAP_S)
        finally:
            gate.release.set()
        request, status = await self.final(track, limit)
        track.stop = True
        takes = [t for _, t in self.a.of("take", {track.uid})]
        problems = gate.problems() + verdict.stalled(track.samples, writer, takes, wait_s)
        problems += verdict.ready(request, status, self.names, "1")
        again = round(takes[1] - takes[0], 2) if len(takes) > 1 else None
        self.result(
            "15 owner silent past its wait",
            "markdown",
            problems,
            self.times(track, request) | {"offered_again_after_s": again, "wait_s": wait_s},
            seen=track,
        )

    async def read(self, fmt: str) -> None:
        """Scenario 16: the Source reads its Document's Canonical content and one artifact with a
        credential that has `read`, and gets CANONICAL_NOT_READY before there is any."""
        reader = self.reader
        assert reader
        [track] = await self.submit(f"{self.run}-s16", [(f"{self.run}:d16-{fmt}", fmt, "1")])
        path = f"/v1/documents/{track.document_id}/canonical"
        before = await self.status(track.document_id, reader)
        early = await self.read_again(reader.http, "GET", path)
        after = await self.status(track.document_id, reader)
        problems = verdict.not_ready(early.status_code, early.json(), before, after)
        request, _ = await self.final(track)
        track.stop = True
        if request["state"] != "succeeded":
            problems.append(f"the request ended {request['state']}")
        status = await self.status(track.document_id, reader)
        current = await self.read_again(reader.http, "GET", path)
        body = current.content
        problems += verdict.content_read(
            current.status_code, dict(current.headers), body, status, track.uid
        )
        content = current.json() if current.status_code == 200 else {}
        if (content.get("revision") or {}).get("canonical_revision_id") != status["canonical"][
            "canonical_revision_id"
        ]:
            problems.append("the content's revision is not the current one")
        if not (manifest := content.get("artifacts")):
            problems.append("the content lists no artifact")
        else:
            [first, *_] = manifest
            artifact = await self.read_again(reader.http, "GET", f"{path}/artifacts/{first['ref']}")
            problems += [
                f"artifact: {p}"
                for p in verdict.content_read(
                    artifact.status_code,
                    dict(artifact.headers),
                    artifact.content,
                    status,
                    track.uid,
                    first["sha256"],
                )
            ]
        self.result("16 Source reads Canonical content", fmt, problems)

    # #625: an owner's worker killed and taken over (DESIGN.md §10)

    async def counters(self, projection: str) -> dict[str, float] | None:
        """`projection`'s handoff counters now, None when the config names no `metrics_url`."""
        if not (url := self.config.get("metrics_url")):
            return None
        response = await asyncio.to_thread(httpx.get, url, timeout=30)
        return verdict.counters(response.raise_for_status().text, projection)

    async def around(self, tracks: list[Track]) -> list[tuple[dict, dict]]:
        """Each Document's request and status, read now."""
        return [
            (await self.request(t.request_id), await self.status(t.document_id)) for t in tracks
        ]

    async def restart(self, key: str) -> None:
        """Scenarios 19 to 35: the example owner runs in a child process that stops where the
        scenario says and is ended there as it says (`verdict.RESTARTS`); a second process on
        the same task queue and store file takes the same workflow execution over. The driver's
        own owner of that projection takes nothing meanwhile. Judged by `verdict.restarted`
        (DESIGN.md §10, §11)."""
        spec = verdict.RESTARTS[key]
        each = spec["documents"] == 1
        owner, mine = ("per-document", self.a) if each else ("per-Resource", self.b)
        settings = self.config["per_document" if each else "per_resource"]
        projection, name, client = settings["projection"], RESULTS[key][0], mine.inner
        registered, end = self.registered[owner], spec["end"]
        plan = verdict.plan(key, registered)
        step, problems = plan["step"], plan["problems"]
        given = {"step": step, "beat": plan["beat"], "retry_after": plan["retry_after"]}
        mine.closed = True
        try:
            summary = await client.get_summary()
            if problems := problems + verdict.idle(summary.owed):
                return self.result(name, "markdown", problems)
            counted = [await self.counters(projection)]
            tracks = await self.submit(
                f"{self.run}-s{key}",
                [(f"{self.run}:d{key}-{n}", "markdown", "1") for n in range(spec["documents"])],
            )
            await self.until(  # owed by then: a first take that finds nothing ends the workflow
                "the requests wait for projections",
                lambda: all(
                    t.samples and t.samples[-1][1]["phase"] == "projections" for t in tracks
                ),
            )
            queue, store = f"e2e-{self.run}-s{key}", self.scratch / f"store-s{key}.json"
            if each:
                index = IndexRun(until_idle=True, idle=POLL_S, removal_poll=REMOVAL_POLL_S, **given)
                handle = await self.temporal.start_workflow(
                    IndexDocuments.run, index, id=queue, task_queue=queue
                )
            else:
                batching = Batching(size=spec["documents"], window=WINDOW_S, poll=POLL_S)
                wiki = WikiRun(batching, until_idle=True, removal_poll=REMOVAL_POLL_S, **given)
                handle = await self.temporal.start_workflow(
                    GenerateWiki.run, wiki, id=queue, task_queue=queue
                )
            child = {
                "url": self.config.get("local_http") or self.config["platform_url"],
                "credential": settings["credential"],
                "projection": projection,
                "temporal": self.config["temporal"],
                "queue": queue,
                "owner": "per_document" if each else "per_resource",
                "store": str(store),
                "serve": end.startswith("shutdown"),  # else SIGTERM ends it as SIGKILL does
            }
            lines: list[dict] = []
            store_now = lambda: json.loads(store.read_text()) if store.exists() else None  # noqa: E731
            try:
                async with spawned(
                    OWNER, child | {"name": "old", "stop": spec["stop"]}, "old", lines
                ) as old:
                    try:
                        gate = await self.line(
                            lines, lambda x: x["at"] == "gate", "the owner reaches its stop", 0, old
                        )
                        before = await self.around(tracks)
                        counted.append(await self.counters(projection))
                        if not each:  # between two takes of the main loop, not in one (§10.3)
                            await self.line(
                                lines, empty_take, "an empty take comes back", len(lines), old
                            )
                            await asyncio.sleep(KILL_AFTER_TAKE_S)
                    except (TimeoutError, ChildProcessError) as late:  # no moment for the kill
                        for track in tracks:
                            track.stop = True
                        problems = [f"not established: {late}"]
                        return self.result(name, "markdown", problems, seen=tracks[0])
                    killed, before_retry = time.monotonic(), None
                    if end == "mute":  # its heartbeats stopped at the gate: it is left to live
                        killed = gate["seen"]
                        try:
                            await self.until(
                                "Temporal tries the step again",
                                lambda: tried_again(handle),
                                plan["beat"] + GATE_S,
                            )
                            before_retry = store_now() or {"writes": []}
                            await self.until(
                                "the old write lands",
                                lambda: (store_now() or {"writes": []})["writes"],
                                verdict.LAND_S + GATE_S,
                            )
                        except TimeoutError as late:
                            for track in tracks:
                                track.stop = True
                            problems = [f"not established: {late}"]
                            return self.result(name, "markdown", problems, seen=tracks[0])
                    elif end != "kill":
                        old.terminate()
                    if end == "shutdown-kill":  # a pod's grace period ends
                        await asyncio.sleep(verdict.GRACE_S)
                    if end in ("kill", "shutdown-kill", "mute") and old.returncode is None:
                        old.kill()
                    with contextlib.suppress(TimeoutError):  # one that stays is killed below
                        await asyncio.wait_for(old.wait(), GATE_S)
                    code, exited = old.returncode, time.monotonic()
                after = await self.around(tracks)
                pending = await pending_of(handle)
                async with spawned(OWNER, child | {"name": "new", "stop": None}, "new", lines):
                    # a workflow that does not end is judged as that, with all that was seen
                    with contextlib.suppress(TimeoutError, WorkflowFailureError):
                        await asyncio.wait_for(handle.result(), step + RESTART_SLACK_S)
                    with contextlib.suppress(TimeoutError):
                        for track in tracks:
                            await self.final(track, POLL_S * 20)
                ended = await handle.describe()
            finally:
                with contextlib.suppress(Exception):  # ended already, when all went well
                    await handle.terminate()
            for track in tracks:
                track.stop = True
            last = await client.get_summary()
            counted.append(await self.counters(projection))
            ends = [(t.samples[-1][1], t.samples[-1][2]) for t in tracks]
            run = {
                "uids": [t.uid for t in tracks],
                "writer": projection,
                "registered": registered,
                "step_s": step,
                "beat_s": plan["beat"],
                "retry_after_s": plan["retry_after"],
                "takes": plan["takes"],
                "stall_expected": plan["stall"],
                "lines": lines,
                "killed": killed,
                "exited": exited,
                "exit_code": code,
                "store_before": before_retry,
                "before": before,
                "after": after,
                "pending": pending,
                "owed": last.owed,
                "stopped": [summary.stopped, last.stopped],
                "counters": None if None in counted else counted,
                "store": store_now(),
                "canonical": {
                    t.uid: (s["canonical"] or {}).get("canonical_revision_id")
                    for t, (_, s) in zip(tracks, ends, strict=True)
                },
                "words": {t.uid: t.word for t in tracks},
                "workflow": {
                    "started": handle.first_execution_run_id,
                    "ended": ended.run_id,
                    "status": ended.status.name if ended.status else None,
                },
            }
        finally:
            mine.closed = False
        problems, times, notes = verdict.restarted(key, run, {t.uid: t.samples for t in tracks})
        for request, status in ends:
            problems += verdict.ready(request, status, self.names, "1")
        times |= (
            {"batching_window_s": WINDOW_S, "batch_size": spec["documents"]} if not each else {}
        )
        self.result(
            name, "markdown", problems, times, seen=tracks[0], notes=notes, restart=shown(run)
        )

    async def line(
        self, lines: list[dict], found, what: str, after: int = 0, child: Any = None
    ) -> dict:
        """The first of `lines` from index `after` that `found` accepts, awaited to within 10 ms:
        the kill is timed against the owner's own lines. Raises TimeoutError after GATE_S, and
        ChildProcessError once `child`, the process that prints them, has exited without it."""
        end, code = time.monotonic() + GATE_S, None
        while True:
            if got := next((x for x in lines[after:] if found(x)), None):
                return got
            if code is not None:  # seen exited one pass ago: its last lines have been read
                raise ChildProcessError(
                    f"the owner's process exited with code {code} before: {what}"
                )
            if time.monotonic() > end:
                raise TimeoutError(f"not within {GATE_S} s: {what}")
            code = child and child.returncode
            await asyncio.sleep(0.01)

    async def batch(self, paths: list[Path]) -> None:
        """--files: one batch of real files; each counts as searchable once the reference
        projection's row is `served` (their text is not known, so no word is searched)."""
        resource = f"{self.run}-batch"
        await self.register(resource)
        documents, attach = [], {}
        for number, path in enumerate(paths):
            document_id = f"{self.run}:b{number}"
            if path.is_dir():  # a manual: its one .md, the rest attachments at their own paths
                inside = sorted(f for f in path.rglob("*") if f.is_file())
                (main,) = [f for f in inside if f.suffix.lower() == ".md"]
                fmt = "markdown"
                attach[document_id] = [
                    {
                        "path": f.relative_to(path).as_posix(),
                        "role": "main" if f == main else "attachment",
                        "media_type": MEDIA[fmt] if f == main else mimetypes.guess_type(f.name)[0],
                        "local": str(f),
                    }
                    for f in inside
                ]
            else:
                fmt = "pdf" if path.suffix.lower() == ".pdf" else "markdown"
                attach[document_id] = [
                    {
                        "path": f"main{path.suffix.lower()}",
                        "role": "main",
                        "media_type": MEDIA[fmt],
                        "local": str(path),
                    }
                ]
            documents.append((document_id, fmt, "1"))
        tracks = await self.submit(resource, documents, attach=attach)
        for t in tracks:
            t.poll = 5.0  # many Documents for up to an hour: light on the instance being timed

        def served(t):
            return any(
                verdict.row(r, self.names[0]).get("state") == "served" for _, r, _ in t.samples
            )

        await self.until(
            "every file is served by the reference projection",
            lambda: all(
                served(t) or (t.samples and t.samples[-1][1]["state"] in ("failed", "cancelled"))
                for t in tracks
            ),
            BATCH_LIMIT_S,
        )
        for t in tracks:
            t.stop = True
        unserved = [
            f"{t.document_id} ended {t.samples[-1][1]['state']}" for t in tracks if not served(t)
        ]
        times = [self.times(t, t.samples[-1][1])["reference_served_s"] for t in tracks if served(t)]
        last = max(times, default=None)
        self.result(
            "batch of files",
            "files",
            unserved,
            {"all_served_s": last},
            {"all_served_s": BATCH_LIMIT_S},
        )

    async def scenarios(self, chosen: set[str], batch: list[Path]) -> None:
        formats = self.config["formats"]
        for name in sorted(chosen & OWN_RESOURCE):  # 6 and 7 use 1's, 10 uses 9's
            await self.register(f"{self.run}-s{name}")
        gated = chosen & GATED
        if gated and (short := self.too_short()):
            for key in sorted(gated):
                for name in RESULTS[key]:
                    self.result(name, FORMAT[key], list(short))
            chosen = chosen - gated
        background: list[asyncio.Task] = []  # run beside the others: each waits a minute or more
        if "15" in chosen:
            background.append(
                asyncio.create_task(self.attempt(RESULTS["15"][0], "markdown", self.silent()))
            )
        control = None
        if "control" in chosen:
            if self.control:
                control = asyncio.create_task(
                    self.attempt(
                        "control: a projection that never takes",
                        formats[-1],
                        self.never_taken(formats[-1]),
                    )
                )
            else:
                self.result(
                    "control: a projection that never takes",
                    formats[-1],
                    ["the config has no control credentials: leave `control` out of --scenarios"],
                )
        firsts: dict[str, Track | None] = {}
        for fmt in formats:
            if "1" in chosen:
                firsts[fmt] = await self.attempt(
                    "1 submit to searchable", fmt, self.first_submission(fmt)
                )
        if "3" in chosen:
            await self.attempt(
                "3 mini-batch owner", "+".join(sorted(formats)), self.mini_batch(formats)
            )
        for fmt, first in firsts.items():
            latest = first
            if first and "6" in chosen:
                latest = await self.attempt("6 new version", fmt, self.new_version(first))
            if latest and "7" in chosen:
                await self.attempt("7 deletion", fmt, self.deletion(latest))
        for fmt in formats:
            if "8" in chosen:
                await self.attempt("8 failed then retried", fmt, self.retry(fmt))
        if "9" in chosen:
            await self.attempt(RESULTS["9"][0], "pdf", self.timeline())
        if "12" in chosen:
            await self.attempt(RESULTS["12"][0], "pdf", self.overtaken())
        for fmt in formats if "16" in chosen else []:
            if self.reader:
                await self.attempt(RESULTS["16"][0], fmt, self.read(fmt))
            else:
                self.result(RESULTS["16"][0], fmt, ["the config has no read_credential"])
        if "13" in chosen:  # its last checks wait for the others: the processing it cut runs on
            background.append(
                asyncio.create_task(self.attempt(RESULTS["13"][0], "pdf", self.cancelled()))
            )
        if "11" in chosen:
            await self.attempt(RESULTS["11"][0], "markdown", self.kept())
        if "14" in chosen:
            await self.attempt(RESULTS["14"][0], "markdown", self.behind_write())
        failures = Failures(self)
        if "36" in chosen:
            await failures.source_errors(formats)
        if "38" in chosen:
            await self.attempt(RESULTS["38"][0], "pdf", failures.on_ready())
        for key, name, service, action, expect, least in MODEL_FAULTS:
            if key in chosen:
                keep = "47" in chosen and key == "39"
                await self.attempt(
                    name,
                    FORMAT[key],
                    failures.model_fault(key, name, service, action, expect, least, keep),
                )
        if "47" in chosen:  # ten minutes and more: beside the others
            background.append(
                asyncio.create_task(self.attempt(RESULTS["47"][0], "markdown", failures.rerun()))
            )
        for key in HELD:
            if key in chosen:
                await self.attempt(RESULTS[key][0], "markdown", failures.held(key))
        if batch:
            await self.attempt("batch of files", "files", self.batch(batch))
        self.finishing.set()
        if control:
            await control
        for task in background:
            await task
        for key in RESTARTS:  # last and one by one: each owner takes whatever its projection owes
            if key in chosen:
                await self.attempt(RESULTS[key][0], "markdown", self.restart(key))
        # last, when the index holds this run's Documents: the query does not answer everything
        found = await self.search("zq" + secrets.token_hex(8))
        self.result("control: a word in no document", "-", [f"{len(found)} hits"] if found else [])

    async def main(self, chosen: set[str], batch: list[Path]) -> None:
        config = self.config
        url = config.get("local_http") or config["platform_url"]
        temporal = await Temporal.connect(
            config["temporal"]["address"], namespace=config["temporal"]["namespace"]
        )
        self.temporal, queue = temporal, f"e2e-{self.run}"
        per_document, per_resource = config["per_document"], config["per_resource"]
        async with (
            HandoffClient(url, per_document["credential"], per_document["projection"]) as a,
            HandoffClient(url, per_resource["credential"], per_resource["projection"]) as b,
        ):
            self.a, self.b = Counting(a, self.index), Counting(b)
            for owner, client in (("per-document", a), ("per-Resource", b)):
                self.registered[owner] = (await client.get_summary()).registration
            index = IndexActivities(self.a, self.index)  # type: ignore[arg-type]
            wiki = WikiActivities(self.b, self.wiki)  # type: ignore[arg-type]
            workers = (
                Worker(
                    temporal,
                    task_queue=f"{queue}-index",
                    workflows=[IndexDocuments],
                    activities=index.activities(),
                ),
                Worker(
                    temporal,
                    task_queue=f"{queue}-wiki",
                    workflows=[GenerateWiki],
                    activities=wiki.activities(),
                ),
            )
            async with workers[0], workers[1]:
                runs = [
                    await temporal.start_workflow(
                        IndexDocuments.run,
                        IndexRun(idle=POLL_S, removal_poll=2.0, retry_after=SOON_AGAIN_S),
                        id=f"{queue}-index",
                        task_queue=f"{queue}-index",
                    ),
                    await temporal.start_workflow(
                        GenerateWiki.run,
                        WikiRun(
                            Batching(size=4, window=WINDOW_S, poll=POLL_S),
                            removal_poll=2.0,
                            retry_after=SOON_AGAIN_S,
                        ),
                        id=f"{queue}-wiki",
                        task_queue=f"{queue}-wiki",
                    ),
                ]
                try:
                    await self.scenarios(chosen, batch)
                finally:
                    for task in self.watchers:
                        task.cancel()
                    for run in runs:
                        with contextlib.suppress(Exception):  # the next one still ends
                            await run.terminate()


DEFAULT = "1,3,6,7,8,9,11,12,13,14,15,36,38,39,40,41,42,43,44,45,46,control"
RESTARTS = tuple(verdict.RESTARTS)  # an owner's worker stopped and taken over (DESIGN.md §10, §11)
# 16 needs a credential with `read`; the restarts run one after another (README)
SCENARIOS = {*DEFAULT.split(","), "16", "47", *RESTARTS}
RESULTS = {
    "1": ["1 submit to searchable", "2 per-document owner", "5 status all the way"],
    "3": ["3 mini-batch owner", "4 progress while working"],
    "6": ["6 new version"],
    "7": ["7 deletion"],
    "8": ["8 failed then retried"],
    "9": ["9 timeline: retrieval first, the wiki still writing", "10 resend the same files"],
    "11": ["11 new version while the owner writes the old"],
    "12": ["12 new version while the old is in canonical processing"],
    "13": ["13 deletion during canonical processing"],
    "14": ["14 deletion during an owner's write"],
    "15": ["15 owner silent past its wait"],
    "16": ["16 Source reads Canonical content"],
    "19": ["19 per-document owner killed before confirm"],
    "20": ["20 per-document owner killed in its write window"],
    "21": ["21 per-Resource owner killed while generating"],
    "22": ["22 per-Resource owner killed in its write window"],
    "23": ["23 no heartbeat: per-document owner killed before confirm"],
    "24": ["24 no heartbeat: per-document owner killed in its write window"],
    "25": ["25 no heartbeat: per-Resource owner killed while generating"],
    "26": ["26 no heartbeat: per-Resource owner killed in its write window"],
    "27": ["27 per-document owner ended by a SIGTERM it does not handle"],
    "28": ["28 per-Resource owner ended by a SIGTERM it does not handle"],
    "29": ["29 per-document owner shut down by SIGTERM"],
    "30": ["30 per-Resource owner shut down by SIGTERM"],
    "31": ["31 per-document owner shut down, its thread busy past the grace period"],
    "32": ["32 per-Resource owner shut down, its thread busy past the grace period"],
    "33": ["33 no heartbeat: per-document owner shut down by SIGTERM"],
    "34": ["34 no heartbeat: per-Resource owner shut down by SIGTERM"],
    "35": ["35 per-document owner alive and unheard while its write lands"],
    # #638: canonical processing failed (DESIGN.md §12); 37 rides on 36
    "36": [
        *(f"36 source error, first version: {reason}" for reason, *_ in SOURCE_ERRORS),
        "37 fixed and sent again",
    ],
    "38": ["38 source error on a ready document"],
    **{
        key: [n for k, n, *_ in MODEL_FAULTS if k == key]
        for key in dict.fromkeys(k for k, *_ in MODEL_FAULTS)
    },
    **{key: [name] for key, (name, _) in HELD.items()},
    "47": [RERUN],
}
# a result of one format, in a scenario whose results are of both
RESULT_FORMATS = {
    **{f"36 source error, first version: {r}": [fmt] for r, fmt, *_ in SOURCE_ERRORS},
    "37 fixed and sent again": [fmt for r, fmt, *_ in SOURCE_ERRORS if r in FIXED_AGAIN],
}
OWN_RESOURCE = {"1", "3", "8", "9", "11", "12", "13", "14", "15", "16", *RESTARTS}
OWN_RESOURCE |= {"36", "38", "39", "40", "41", "42", "43", "44", "45", "46"}
# #638: they need the local launcher's model stand-in and object store (DESIGN.md §12.1)
LOCAL_ONLY = {"39", "40", "41", "42", "43", "44", "45", "46", "47"}
GATED = {"9", "11", "14", "15"}  # each holds an owner at a gate for up to HOLD_CAP_S
FORMAT = {  # each of these runs in one format only
    "9": "pdf",
    "11": "markdown",
    "12": "pdf",
    "13": "pdf",
    "14": "markdown",
    "15": "markdown",
    **dict.fromkeys(RESTARTS, "markdown"),
    "38": "pdf",
    "41": "pdf",
    **dict.fromkeys(("39", "40", "42", "43", "44", "45", "46", "47"), "markdown"),
}


def expected(chosen: set[str], formats: list[str], batch: bool) -> list[tuple[str, str]]:
    """Every result a run of `chosen` must report, as (scenario, format)."""
    out = [("control: a word in no document", "-")]
    for key in sorted(chosen & RESULTS.keys()):
        each = (
            ["+".join(sorted(formats))]
            if key == "3"
            else [FORMAT[key]]
            if key in FORMAT
            else formats
        )
        out += [
            (name, fmt)
            for name in RESULTS[key]
            for fmt in (
                [f for f in RESULT_FORMATS[name] if f in formats]
                if name in RESULT_FORMATS
                else each
            )
        ]
    if "control" in chosen:
        out.append(("control: a projection that never takes", formats[-1]))
    if batch:
        out.append(("batch of files", "files"))
    return out


def left_out(chosen: set[str], formats: list[str]) -> list[str]:
    """The chosen scenarios that run in one format only, when the run does not start it."""
    return sorted((k for k in chosen if k in FORMAT and FORMAT[k] not in formats), key=int)


def without_controls(chosen: set[str], config: dict) -> list[str]:
    """The chosen scenarios that need the local launcher's fault controls, when `config` has not
    both: a deployed instance has none (README)."""
    if config.get("models_url") and config.get("object_store"):
        return []
    return sorted(chosen & LOCAL_ONLY, key=int)


async def pending_of(handle) -> list[dict]:
    """The workflow's pending activities as Temporal shows them now: each one's state and
    attempt, when its last heartbeat came, and how the attempt before this one failed."""

    def failed(p) -> str | None:
        if not p.HasField("last_failure"):
            return None
        failure = p.last_failure
        if failure.HasField("timeout_failure_info"):
            kind = TimeoutType.Name(failure.timeout_failure_info.timeout_type)
            return kind.removeprefix("TIMEOUT_TYPE_")
        return failure.application_failure_info.type or failure.message

    return [
        {
            "id": p.activity_id,
            "type": p.activity_type.name,
            "state": PendingActivityState.Name(p.state).removeprefix("PENDING_ACTIVITY_STATE_"),
            "attempt": p.attempt,
            "heartbeat": p.last_heartbeat_time.ToDatetime(UTC).timestamp()
            if p.HasField("last_heartbeat_time")
            else None,
            "failure": failed(p),
        }
        for p in (await handle.describe()).raw_description.pending_activities
    ]


async def tried_again(handle) -> bool:
    return any(p["attempt"] > 1 for p in await pending_of(handle))


def empty_take(line: dict) -> bool:
    """An owner's line of a take that came back with nothing."""
    return (line["at"], line["op"], line["uids"]) == ("answer", "take", [])


def shown(run: dict) -> dict:
    """What a restart scenario recorded, for the evidence: times in seconds from the kill, the
    owner's lines that name a Document or a stop, and no response bodies or stored text."""
    killed, uids = run["killed"], set(run["uids"])
    lines = [
        {k: v for k, v in x.items() if k not in ("t", "seen")} | {"s": round(x["seen"] - killed, 2)}
        for x in run["lines"]
        if uids & set(x["uids"]) or x["at"] in ("gate", "up")
    ]
    store = run["store"] or {}
    return {
        "lines": lines,
        "empty_takes": sum(empty_take(x) for x in run["lines"]),
        "exit_code": run["exit_code"],
        "exited_s": round(run["exited"] - killed, 2),
        "pending_at_the_kill": run["pending"],
        "store_when_tried_again": run["store_before"],
        "owed_at_the_end": run["owed"],
        "stopped": run["stopped"],
        "counters": run["counters"],
        "store_writes": store.get("writes"),
        "store_holds": {e["uid"]: e["canonical_revision_id"] for e in store.get("entries", [])},
        "workflow": run["workflow"],
    }


def transitions(track: Track) -> list[dict]:
    """What the Source was shown, one entry per change."""
    out: list[dict] = []
    for t, request, status in track.samples:
        shown = {
            "state": request["state"],
            "phase": request.get("phase"),
            "rows": {  # a row's error by its reason: scenario 15's stall
                r["projection"]: f"{r['state']} {(r.get('error') or {}).get('reason', '')}".strip()
                for r in request["projections"]
            },
            "readiness": status["readiness"],
        }
        if not out or {k: v for k, v in out[-1].items() if k != "t"} != shown:
            out.append({"t": round(t - track.finalized, 2)} | shown)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(prog="tools.e2e.run")
    parser.add_argument("config", type=Path)
    parser.add_argument("--scenarios", default=DEFAULT)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--files", type=Path, nargs="*", default=[])
    args = parser.parse_args()
    chosen = set(args.scenarios.split(",")) - {"none"}
    if (
        chosen - SCENARIOS
        or (chosen & {"6", "7"} and "1" not in chosen)
        or ("47" in chosen and "39" not in chosen)
    ):
        parser.error(f"--scenarios takes {sorted(SCENARIOS)}; 6 and 7 need 1, 47 needs 39")
    config = json.loads(args.config.read_text())
    formats = config["formats"]
    left = left_out(chosen, formats)
    if left:  # a scenario of one format is not run, nor expected, without that format
        shown = ", ".join(f"{k} ({FORMAT[k]})" for k in left)
        print(f"left out: {shown}: the run starts only {formats}; 10 rides on 9")
    if local := [k for k in without_controls(chosen, config) if k not in left]:
        print(f"left out: {', '.join(local)}: the config has no models_url and object_store")
    left += local
    chosen -= set(left)
    # scenario 8's store failure is meant: no traceback per attempt
    logging.getLogger("temporalio").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory(prefix="kp-e2e-files-") as scratch:
        driver = Driver(config, Path(scratch))
        asyncio.run(driver.main(chosen, args.files))
    ran = {(r["scenario"], r["format"]) for r in driver.results}
    for scenario, fmt in expected(chosen, config["formats"], bool(args.files)):
        if (scenario, fmt) not in ran:  # a result that never appears fails, it does not drop out
            driver.result(scenario, fmt, ["did not run"])
    passed = all(r["pass"] for r in driver.results)
    report = {
        "about": config.get("about"),
        "run": driver.run,
        "pass": passed,
        "left_out": left,
        "driver": {
            "wait_limit_s": LIMIT_S,
            "poll_s": POLL_S,
            "batching_window_s": WINDOW_S,
            "hold_s": HOLD_S,
            "long_pdf_pages": PAGES,
            "gate_cap_s": HOLD_CAP_S,
            "write_window_held_s": HOLD_WRITE_S,
            "registered": driver.registered,
        },
        "results": driver.results,
    }
    if args.evidence:
        args.evidence.write_text(json.dumps(report, indent=1) + "\n")
    print(table(report))
    return 0 if passed else 1


def table(report: dict) -> str:
    about = report["about"] or {}
    lines = [
        f"platform: {json.dumps(about) if about else 'the config has no `about`'}",
        f"driver: {json.dumps(report['driver'])}",
        f"commit {about.get('commit')}  models {about.get('models')}"
        + (
            "  (model times do not stand for the company environment)"
            if about.get("models") == "fake"
            else ""
        ),
    ]
    for r in report["results"]:
        times = "  ".join(
            f"{k}={v}" + (f" (target <= {r['targets'][k]})" if k in r["targets"] else "")
            for k, v in r["times"].items()
        )
        lines.append(f"{'PASS' if r['pass'] else 'FAIL'}  {r['scenario']} [{r['format']}]  {times}")
        lines += [f"      {p}" for p in r["problems"]]
        lines += [f"      note: {n}" for n in r.get("notes", [])]
    return "\n".join([*lines, "ALL PASS" if report["pass"] else "NOT PASSED"])


if __name__ == "__main__":
    sys.exit(main())
