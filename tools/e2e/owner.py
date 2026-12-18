"""#625, #630: one example owner as a process of its own, for the owner-restart scenarios
(docs/validation/510/DESIGN.md §10.2, §11.7). The driver (`tools.e2e.run`) starts it, stops it
at its stop (SIGKILL, SIGTERM, or neither) and starts a second one on the same task queue and
store file.

    .venv/bin/python -m tools.e2e.owner < CONFIG    # one JSON line: the credential stays off argv

CONFIG: `url`, `credential`, `projection`, `temporal` ({`address`, `namespace`}), `queue`,
`owner` (`per_document` or `per_resource`), `store` (a file), `name` (who writes, as the store
records it), `stop` (null, `confirm`, `written`, `working`, `read` or `writing`) and `serve`
(true: the examples' entry point, which shuts the worker down on SIGTERM; false: none, so
SIGTERM ends the process as SIGKILL does). It runs the example's workflow and activities
unchanged on one Temporal worker and prints one JSON line before each handoff call and one with
its answer; at its stop it prints a `gate` line and that activity waits there. The first three
stops wait in the event loop; `read` waits in the thread of the store's first read; `writing`
waits LAND_S in the thread of the store's write, then writes, and from that gate on the
process's heartbeats go no further, as from a worker Temporal no longer hears. It exits when
its stdin closes, so no owner outlives the driver and goes on taking from the projection.
"""

import asyncio
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.client import Client as Temporal
from temporalio.worker import (
    ActivityInboundInterceptor,
    ActivityOutboundInterceptor,
    Interceptor,
    Worker,
)

from examples import per_document, per_resource
from examples.worker import serve
from kp_sdk.handoff import Answer, Confirmation
from kp_sdk.handoff_client import HandoffClient
from tools.e2e.verdict import LAND_S, STOP_AT

unheard = threading.Event()  # set: this process's heartbeats go no further


def emit(line: dict) -> None:
    print(json.dumps(line), flush=True)  # each line at once: the process may be killed next


def noted(at: str, op: str, works=(), **more: Any) -> dict:
    """One line: what happened, to which Documents, and the activity and attempt it was in (a
    thread started in an activity is in it too)."""
    made = None
    if activity.in_activity():
        info = activity.info()
        made = {
            "id": info.activity_id,
            "type": info.activity_type,
            "attempt": info.attempt,
            "started": info.started_time.timestamp(),
        }
    uids = [w if isinstance(w, str) else w.uid for w in works]
    return {"at": at, "op": op, "uids": uids, "t": time.time(), "activity": made} | more


class Unheard(Interceptor):
    """Drops every heartbeat once `unheard` is set (scenario 35): the process lives and works,
    and Temporal hears nothing of it."""

    def intercept_activity(self, next: ActivityInboundInterceptor) -> ActivityInboundInterceptor:
        return _UnheardIn(next)


class _UnheardIn(ActivityInboundInterceptor):
    def init(self, outbound: ActivityOutboundInterceptor) -> None:
        super().init(_UnheardOut(outbound))


class _UnheardOut(ActivityOutboundInterceptor):
    def heartbeat(self, *details: Any) -> None:
        if not unheard.is_set():
            super().heartbeat(*details)


class Printing:
    """An owner's handoff client that prints each call as it is sent and its answer as it
    comes, with the activity and attempt that made it. `stop` holds the owner for good: before
    a `confirm` is sent (`confirm`), after one answered `write` for every Document (`written`),
    or after the "still working" of `STOP_AT` generated Documents (`working`). Only the
    activity that reached the stop waits; the others go on."""

    def __init__(
        self, inner: HandoffClient, stop: str | None, out: Callable[[dict], None] = emit
    ) -> None:
        self.inner, self.stop, self.out = inner, stop, out

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def line(self, at: str, op: str, works=(), **more: Any) -> None:
        self.out(noted(at, op, works, **more))

    async def hold(self, point: str, works) -> None:
        self.line("gate", point, works)
        await asyncio.Event().wait()  # until SIGKILL

    async def take(self, *args, **kwargs):
        self.line("call", "take")
        works = await self.inner.take(*args, **kwargs)
        self.line("answer", "take", works, kinds=[w.kind for w in works])
        return works

    async def confirm(self, works):
        if self.stop == "confirm":
            await self.hold("confirm", works)
        self.line("call", "confirm", works)
        answers = await self.inner.confirm(works)
        left = [round(c.time_left(), 2) for c in answers]
        self.line("answer", "confirm", works, answers=[c.answer for c in answers], time_left_s=left)
        if self.stop == "written" and all(c.answer is Answer.WRITE for c in answers):
            await self.hold("written", works)
        return answers

    async def working(self, works, stage=None, progress=None):
        shown = progress and vars(progress)
        self.line("call", "working", works, stage=stage, progress=shown)
        await self.inner.working(works, stage, progress)
        self.line("answer", "working", works, stage=stage, progress=shown)
        if self.stop == "working" and progress and progress.done == STOP_AT:
            await self.hold("working", works)

    async def done(self, works):
        self.line("call", "done", works)
        refused = await self.inner.done(works)
        self.line("answer", "done", works, refused=[r.reason for r in refused])
        return refused

    async def failed(self, works, reason):
        self.line("call", "failed", works, reason=reason)
        refused = await self.inner.failed(works, reason)
        self.line("answer", "failed", works, reason=reason, refused=[r.reason for r in refused])
        return refused


def _read(path: Path) -> dict:
    if not path.exists():
        return {"entries": [], "pages": [], "writes": []}
    return json.loads(path.read_text())


def _replace(path: Path, state: dict, writer: str, op: str, uids: list[str]) -> None:
    """The whole file at once: a process killed in a write leaves the file as it was."""
    state["writes"].append({"by": writer, "op": op, "uids": uids, "at": time.time()})
    scratch = path.with_name(f"{path.name}.{os.getpid()}")
    scratch.write_text(json.dumps(state))
    os.replace(scratch, path)


# shortcut: no lock between read and replace, lock the file before two writes can overlap
class FileIndex(per_document.Index):
    """The per-document owner's store as a file the old and the new process share: each call
    reads it first, and a write replaces it and records who wrote which Documents."""

    def __init__(
        self, path: Path, writer: str, stop: str | None = None, out: Callable[[dict], None] = emit
    ) -> None:
        super().__init__()
        self.path, self.writer, self.stop, self.out = path, writer, stop, out

    def _load(self) -> dict:
        state = _read(self.path)
        self.entries = {
            e["uid"]: per_document.Entry(**{k: v for k, v in e.items() if k != "uid"})
            for e in state["entries"]
        }
        return state

    def _save(self, state: dict, op: str, uids: list[str]) -> None:
        state["entries"] = [{"uid": uid} | asdict(e) for uid, e in self.entries.items()]
        _replace(self.path, state, self.writer, op, uids)

    def get(self, uid: str):
        if self.stop == "read":
            self.out(noted("gate", "read", [uid]))
            threading.Event().wait()  # in the activity's thread, which a cancel does not end
        self._load()
        return super().get(uid)

    def put(self, uid: str, entry: per_document.Entry, confirmed: Confirmation) -> bool:
        if self.stop == "writing":  # a write still on its way while Temporal hears nothing
            unheard.set()
            self.out(noted("gate", "writing", [uid]))
            threading.Event().wait(LAND_S)
        state = self._load()
        if written := super().put(uid, entry, confirmed):
            self._save(state, "put", [uid])
        return written

    def delete(self, uid: str, resource_id: str, confirmed: Confirmation) -> bool:
        state = self._load()
        if cleared := super().delete(uid, resource_id, confirmed):
            self._save(state, "delete", [uid])
        return cleared


class FileWiki(per_resource.Wiki):
    """The per-Resource owner's store as a file, as `FileIndex`: entries and pages together."""

    def __init__(
        self, path: Path, writer: str, stop: str | None = None, out: Callable[[dict], None] = emit
    ) -> None:
        super().__init__()
        self.path, self.writer, self.stop, self.out = path, writer, stop, out

    def _load(self) -> dict:
        state = _read(self.path)
        self.entries = {
            (e["resource_id"], e["uid"]): per_resource.Entry(e["canonical_revision_id"], e["text"])
            for e in state["entries"]
        }
        self.pages = {(p["resource_id"], p["name"]): p["text"] for p in state["pages"]}
        return state

    def _save(self, state: dict, op: str, uids: list[str]) -> None:
        state["entries"] = [
            {"resource_id": r, "uid": uid} | asdict(e) for (r, uid), e in self.entries.items()
        ]
        state["pages"] = [
            {"resource_id": r, "name": name, "text": text} for (r, name), text in self.pages.items()
        ]
        _replace(self.path, state, self.writer, op, uids)

    def held(self, resource_id: str):
        if self.stop == "read":
            self.out(noted("gate", "read"))
            threading.Event().wait()  # in the activity's thread, which a cancel does not end
        self._load()
        return super().held(resource_id)

    def publish(self, resource_id: str, new, pages, confirmed) -> bool:
        state = self._load()
        if written := super().publish(resource_id, new, pages, confirmed):
            self._save(state, "publish", sorted(new))
        return written

    def remove(self, resource_id: str, uid: str, pages, confirmed) -> bool:
        state = self._load()
        if cleared := super().remove(resource_id, uid, pages, confirmed):
            self._save(state, "remove", [uid])
        return cleared


async def main() -> None:
    config = json.loads(sys.stdin.readline())
    # the driver keeps the pipe open: its end, however it comes, ends this owner too
    threading.Thread(target=lambda: sys.stdin.read() or os._exit(1), daemon=True).start()
    temporal = await Temporal.connect(
        config["temporal"]["address"], namespace=config["temporal"]["namespace"]
    )
    path, name, stop = Path(config["store"]), config["name"], config.get("stop")
    async with HandoffClient(config["url"], config["credential"], config["projection"]) as client:
        handoff: Any = Printing(client, stop)
        if config["owner"] == "per_document":
            workflows: list = [per_document.IndexDocuments]
            index = FileIndex(path, name, stop)
            activities = per_document.IndexActivities(handoff, index).activities()
        else:
            workflows = [per_resource.GenerateWiki]
            wiki = FileWiki(path, name, stop)
            activities = per_resource.WikiActivities(handoff, wiki).activities()
        worker = Worker(
            temporal,
            task_queue=config["queue"],
            workflows=workflows,
            activities=activities,
            interceptors=[Unheard()],
        )
        emit(noted("up", ""))
        if config.get("serve"):
            await serve(worker)  # the examples' entry point: SIGTERM shuts the worker down
        else:
            async with worker:
                await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
