"""#514 prototype (not for merge): what a Source sees when a kept offer of an older Source
Revision runs while a newer one waits. Each scenario drives the platform's real functions
(handoff.take/working/confirm/report, record_outcome, deletion.delete, handoff_declare) against a
fresh PostgreSQL database built from kp_admission's schema, on a fixed clock this script
advances, and after every step reads what the api would show: the request (status.request:
state and rows from handoff.rows via shown.requests) and the Document's status
(status.document_status: readiness and serving), beside what is true (the owner's store, which
this script plays, and the handoff record). Five checks (#514 scope item 4) run at every step;
a failure is printed, never patched around.

Run from the repo root: `uv run python docs/validation/514/kept_offer_rows.py [scenario ...]
[--out DIR] [--stall all|by-offer|none]
[--details none|older] [--skip target|own]`. Needs Docker (testcontainers), as the tests do.
"""

import asyncio
import json
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from psycopg.conninfo import make_conninfo  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402
from testcontainers.community.postgres import PostgresContainer  # noqa: E402

import kp_admission.deletion  # noqa: E402
import kp_admission.requests  # noqa: E402
import kp_admission.status  # noqa: E402
from kp_admission import (  # noqa: E402
    SCHEMA,
    deletion,
    handoff,
    handoff_declare,
    knowledge_profile,
    shown,
    status,
)
from kp_admission.registration import ErrorBlock, Pipeline, Progress  # noqa: E402
from kp_admission.requests import record_outcome  # noqa: E402
from tests.admission.support import candidate, document, newer, request  # noqa: E402

TEMPLATE = "kept_template"
MOST = 2  # max_failed_reports registered for both projections: keeps the stopping case short
PIPES = {
    track: Pipeline(
        pipeline_id=f"kp-{track}", track=track, wait_s=1800, removal_wait_s=120,
        write_window_s=60, max_failed_reports=MOST,
    )  # fmt: skip
    for track in ("wiki", "retrieval")
}
OLD_ERROR = ErrorBlock(domain="wiki.example", reason="OLD_ROUND_FAILED", message="m", retryable=True)
NEW_ERROR = ErrorBlock(domain="wiki.example", reason="NEW_ROUND_FAILED", message="m", retryable=True)

# ---- the clock -----------------------------------------------------------------------------

_real = datetime


class _Meta(type):
    def __instancecheck__(cls, obj: object) -> bool:  # status._json's isinstance stays true
        return isinstance(obj, _real)


class Clock:
    start = _real.now(UTC).replace(second=0, microsecond=0)
    t = start


CLOCK = Clock()


class Moved(_real, metaclass=_Meta):
    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return CLOCK.t


for _module in (kp_admission.requests, kp_admission.deletion, kp_admission.status):
    _module.datetime = Moved  # type: ignore[attr-defined]


def rel(at: Any) -> str | None:
    """A time as minutes from the scenario's start; a database-clock time is marked `db`."""
    if at is None:
        return None
    if isinstance(at, str):
        at = _real.fromisoformat(at.replace("Z", "+00:00"))
    minutes = (at - Clock.start).total_seconds() / 60
    if abs(minutes - round(minutes)) > 1e-6 and abs(minutes) < 1:
        return "db"  # the database's clock (acknowledged_at, deleted_at): real time, not ours
    return f"t+{minutes:g}"


# ---- a scenario's world ------------------------------------------------------------------------


@dataclass
class Offered:
    projection: str
    label: str | None  # None: a removal
    at: datetime
    offer_no: int
    kind: str = ""


@dataclass
class World:
    name: str
    conn: psycopg.AsyncConnection
    projections: list[str]
    uid: str = ""
    document_id: str = ""
    labels: dict[str, str] = field(default_factory=dict)  # crv -> label
    sequence: dict[str, int] = field(default_factory=dict)  # label -> sequence
    srvs: list[str] = field(default_factory=list)
    requests: dict[str, str] = field(default_factory=dict)  # role ("older", "newer", ...) -> id
    request_label: dict[str, str] = field(default_factory=dict)  # role -> label
    store: dict[str, str | None] = field(default_factory=dict)  # projection -> label it holds
    tokens: dict[str, Offered] = field(default_factory=dict)  # token -> offer
    dues: dict[tuple[str, int], datetime] = field(default_factory=dict)  # last due seen per offer
    old_details: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    failures: list[dict[str, Any]] = field(default_factory=list)
    settled: dict[str, Any] = field(default_factory=dict)  # role -> shown at its final state
    newer_taken: dict[str, bool] = field(default_factory=dict)
    kept_seen: dict[str, bool] = field(default_factory=dict)

    # -- the Source and the platform --

    async def start(self) -> None:
        await knowledge_profile.set_profile(
            self.conn, tenant_id="t1", source_id="s1", projections=self.projections
        )
        self.uid, srv = await document(self.conn)  # Source s1, Resource s1/hr-all, its latest
        self.document_id = "A"
        self.srvs.append(srv)
        self.store = dict.fromkeys(self.projections)
        self.newer_taken = dict.fromkeys(self.projections, False)
        self.kept_seen = dict.fromkeys(self.projections, False)

    async def finalize(self) -> str:
        """A newer Source Revision, the Document's latest, as finalization leaves it."""
        srv = await newer(self.conn, self.uid, version=str(len(self.srvs) + 1))
        self.srvs.append(srv)
        await self._latest(srv)
        return srv

    async def _latest(self, srv: str) -> None:
        await self.conn.execute(
            "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s",
            (srv, self.uid),
        )

    async def accept(self, version: int, role: str | None = None, platform: bool = False) -> str:
        """Canonical Acceptance of Source Revision v`version`: its request succeeds and its
        Canonical Revision becomes current (raising the records), as record_outcome does it."""
        srv = self.srvs[version - 1]
        fields = {"initiator": "platform", "adoption_sequence": 8} if platform else {}
        request_id, _ = await request(self.conn, self.uid, srv, **fields)
        assert await record_outcome(
            self.conn, request_id, "succeeded", None, None, candidate(self.uid, request_id)
        )
        label = f"v{version}" + ("'" if platform else "")
        self.labels["crv_" + request_id.removeprefix("req_")] = label
        self.sequence[label] = version
        if role:
            self.requests[role], self.request_label[role] = request_id, label
        return request_id

    async def delete(self) -> None:
        assert await deletion.delete(
            self.conn, tenant_id="t1", source_id="s1", document_id=self.document_id, trace_id="t"
        )

    async def reset(self, projection: str = "wiki") -> None:
        await handoff_declare.reset(self.conn, projection, 1, CLOCK.t)

    async def redo(self, projection: str = "wiki") -> None:
        await handoff_declare.redo(self.conn, projection, 1, CLOCK.t)
        assert (await handoff_declare.run(self.conn, handoff_declare.Declarations(), CLOCK.t)).ok

    async def scan(self) -> None:
        """The scan's two backstops (§9): settle missed requests, correct readiness."""
        await shown.settle_missed(self.conn, CLOCK.t)
        await status.refresh_live(self.conn)

    # -- the owner --

    async def take(self, projection: str = "wiki") -> list[str]:
        offers = await handoff.take(self.conn, PIPES[projection], 10, CLOCK.t)
        out = []
        for o in offers:
            label = self.labels.get(o.canonical_revision_id) if o.canonical_revision_id else None
            record = await self.record(projection)
            self.tokens[o.token] = Offered(projection, label, CLOCK.t, record["offer_no"], o.kind)
            if label is not None and self._newer(label):
                self.newer_taken[projection] = True
            out.append(o.token)
        return out

    async def working(self, token: str, stage: str, done: int, total: int) -> str:
        o = self.tokens[token]
        progress = Progress(done=done, total=total, unit="stages")
        item = handoff.WorkingItem(token=token, stage=stage, progress=progress)
        [result] = await handoff.working(self.conn, PIPES[o.projection], [item], CLOCK.t)
        if o.label is not None and not self._newer(o.label):
            self.old_details.append({"stage": stage, "progress": progress.model_dump()})
        return result.result

    async def confirm(self, token: str) -> str:
        o = self.tokens[token]
        [answer] = await handoff.confirm(self.conn, PIPES[o.projection], [token], CLOCK.t)
        return answer.answer + (f"({answer.write_within_s}s)" if answer.write_within_s else "")

    def write(self, token: str) -> None:
        """The owner's store write, after a `write` answer: the store holds the token's revision."""
        o = self.tokens[token]
        self.store[o.projection] = o.label

    async def report(self, token: str, outcome: str, error: ErrorBlock | None = None) -> str:
        o = self.tokens[token]
        item = handoff.ReportItem(token=token, outcome=outcome, error=error)  # type: ignore[arg-type]
        [result], recompute = await handoff.report(self.conn, PIPES[o.projection], [item], CLOCK.t)
        await status.refresh(self.conn, recompute)  # as api.py does after the report's commit
        return result.result + (f" {result.reason}" if result.reason else "")

    async def remove(self, token: str) -> None:
        self.store[self.tokens[token].projection] = None

    # -- reading --

    def _newer(self, label: str) -> bool:
        newer_label = self.request_label.get("newer")
        return newer_label is not None and self.sequence[label] >= self.sequence[newer_label]

    async def record(self, projection: str) -> dict[str, Any]:
        cursor = self.conn.cursor(row_factory=dict_row)
        r = await (
            await cursor.execute(
                f"{handoff._SELECT} WHERE document_uid = %s AND projection = %s",
                (self.uid, projection),
            )
        ).fetchone()
        return dict(r) if r else {}

    async def step(self, event: str) -> None:
        """Reads what the api shows and what is true, then runs the five checks."""
        snap: dict[str, Any] = {"t": rel(CLOCK.t), "event": event, "requests": {}}
        for role, request_id in self.requests.items():
            shown_ = await status.request(self.conn, "t1", "s1", request_id)
            assert shown_
            snap["requests"][role] = {
                "label": self.request_label[role],
                "state": shown_["state"],
                "phase": shown_["phase"],
                "error": (shown_["error"] or {}).get("reason"),
                "rows": [
                    {
                        "projection": p["projection"],
                        "state": p["state"],
                        "reason": (p["error"] or {}).get("reason"),
                        "occurred_at": rel((p["error"] or {}).get("occurred_at")),
                        "details": p["details"],
                        "taken_at": rel(p["taken_at"]),
                    }
                    for p in shown_["projections"]
                ],
            }
        doc = await status.document_status(self.conn, "t1", "s1", self.document_id, None)
        assert doc
        snap["readiness"] = doc["readiness"]
        snap["serving"] = [
            (s["projection"], s["state"], s["source_version"]) for s in doc["serving"]
        ]
        snap["store"] = dict(self.store)
        snap["records"] = {}
        for p in self.projections:
            r = await self.record(p)
            if not r:
                continue
            virtual = dict(r)
            handoff._expire(virtual, CLOCK.t)  # as rows() reads it
            if r["offer_state"] and r["offer_due"]:
                self.dues[p, r["offer_no"]] = r["offer_due"]
            if r["hold_end"] is not None:
                self.kept_seen[p] = True
            snap["records"][p] = {
                "seq": r["seq"],
                "target": self.labels.get(r["target_canonical_revision_id"]),
                "served": self.labels.get(r["served_canonical_revision_id"]),
                "offer": r["offer_state"] and f"#{r['offer_no']} {r['offer_state']}",
                "voffer": virtual["offer_state"],  # as rows() reads it: a silent end counts
                "offer_label": self.labels.get(r["offered_canonical_revision_id"]),
                "due": rel(r["offer_due"]) if r["offer_state"] else None,
                "hold_end": rel(r["hold_end"]),
                "window_end": rel(r["window_end"]),
                "failures": virtual["failures"],
                "count": (r["failed_reports"], r["failed_seq"]),
                "stopping_offer": r["stopping_offer"],
                "stopped": handoff.stopped(virtual),
                "next_offer_at": rel(virtual["next_offer_at"]),
                "last_end": (virtual["last_end"],
                             self.labels.get(virtual["last_end_canonical_revision_id"])),
                "stalled_at": rel(virtual["stalled_at"]),
            }  # fmt: skip
        self.steps.append(snap)
        self._check(snap)

    # -- the five checks --

    def _fail(self, snap: dict[str, Any], check: str, detail: str) -> None:
        self.failures.append({"scenario": self.name, "step": len(self.steps), "t": snap["t"],
                              "event": snap["event"], "check": check, "detail": detail})  # fmt: skip

    def _check(self, snap: dict[str, Any]) -> None:
        old_dues = {
            rel(due) for (p, no), due in self.dues.items() for o in self.tokens.values()
            if o.projection == p and o.offer_no == no and o.label and not self._newer(o.label)
        }  # fmt: skip
        old_takes = {
            rel(o.at) for o in self.tokens.values() if o.label and not self._newer(o.label)
        }
        for role, req in snap["requests"].items():
            at_least = self.sequence[req["label"]]
            for row in req["rows"]:
                held = self.store.get(row["projection"])
                # 1. served -> the projection's store holds R or later
                if row["state"] == "served" and (held is None or self.sequence[held] < at_least):
                    self._fail(snap, "1 served-true",
                               f"{role} {req['label']} row {row['projection']} served, store {held}")  # fmt: skip
                # 3. the newer request's rows carry nothing of the older round
                if role != "older" and role != "first":
                    if row["reason"] == OLD_ERROR.reason:
                        self._fail(snap, "3 no-old-round",
                                   f"{role} row {row['projection']} shows the older round's error")  # fmt: skip
                    if row["reason"] == "PROGRESS_STALLED" and row["occurred_at"] in old_dues:
                        self._fail(snap, "3 no-old-round",
                                   f"{role} row {row['projection']} PROGRESS_STALLED at"
                                   f" {row['occurred_at']}: an older offer's due")  # fmt: skip
                    if row["taken_at"] is not None and row["taken_at"] in old_takes:
                        self._fail(snap, "3 no-old-round",
                                   f"{role} row {row['projection']} taken_at {row['taken_at']}:"
                                   " an older offer's take")  # fmt: skip
                    if row["details"] is not None and row["details"] in self.old_details:
                        self._fail(snap, "3 no-old-round",
                                   f"{role} row {row['projection']} details {row['details']}:"
                                   " the older round's")  # fmt: skip
            # 4. a request shown final changes no more
            final = req["state"] in ("succeeded", "failed", "cancelled")
            seen = {k: req[k] for k in ("state", "error", "rows")}
            if role in self.settled and self.settled[role] != seen:
                self._fail(snap, "4 final-unchanged",
                           f"{role} was {self.settled[role]}, now {seen}")  # fmt: skip
            elif final and role not in self.settled:
                self.settled[role] = seen
        # 2. readiness against the stores
        latest = f"v{len(self.srvs)}"
        holds = [self.store.get(p) for p in self.projections]
        if snap["readiness"] == "ready" and any(
            h is None or self.sequence[h] < self.sequence.get(latest, 99) for h in holds
        ):
            self._fail(snap, "2 readiness-true", f"ready, stores {holds}, latest {latest}")
        if snap["readiness"] == "ready_stale" and any(h is None for h in holds):
            self._fail(snap, "2 readiness-true", f"ready_stale, stores {holds}")
        for projection, state_, version in snap["serving"]:
            h = self.store.get(projection)
            if state_ in ("ready", "stale") and (h is None or self.sequence[h] < int(version)):
                self._fail(snap, "2 readiness-true",
                           f"serving {projection} {state_} v{version}, store {h}")  # fmt: skip
        # 5. a kept offer's end neither stops the newer target nor counts against it
        for p, rec in snap["records"].items():
            if not self.kept_seen[p] or self.newer_taken[p] or rec["voffer"] or rec["target"] is None:
                continue
            window = _later(rec["window_end"], snap["t"])
            if rec["stopped"] or rec["failures"] != 0:
                self._fail(snap, "5 kept-end",
                           f"{p}: stopped {rec['stopped']}, failures {rec['failures']}")  # fmt: skip
            if not window and rec["next_offer_at"] != snap["t"] and _later(rec["next_offer_at"], snap["t"]):
                self._fail(snap, "5 kept-end",
                           f"{p}: newer target not offered before {rec['next_offer_at']}")  # fmt: skip

    def expect(self, what: str, got: Any, want: Any) -> None:
        """A scenario's precondition or expected platform answer; a miss is recorded."""
        if got != want:
            self.failures.append({"scenario": self.name, "step": len(self.steps), "t": rel(CLOCK.t),
                                  "event": what, "check": "expect",
                                  "detail": f"got {got!r}, wanted {want!r}"})  # fmt: skip


def _later(a: str | None, b: str | None) -> bool:
    return a is not None and b is not None and float(a[2:]) > float(b[2:])


def at(minutes: float) -> None:
    CLOCK.t = Clock.start + timedelta(minutes=minutes)


# ---- scenarios -------------------------------------------------------------------------------
# Roles: "first" the Document's earlier served revision, "older" the kept offer's revision's
# request, "newer" the revision accepted while the offer is kept, "third" one after it.


async def kept_done(w: World, served_before: bool) -> None:
    n = 1
    if served_before:
        at(0)
        await w.accept(1, "first")
        [t0] = await w.take()
        w.expect("confirm v1", await w.confirm(t0), "write(60s)")
        w.write(t0)
        await w.report(t0, "done")
        await w.step("v1 written and acknowledged")
        await w.finalize()
        n = 2
    at(1)
    await w.accept(n, "older")
    await w.step(f"v{n} accepted")
    at(2)
    [t1] = await w.take()
    await w.step(f"take: v{n} offered")
    at(5)
    w.expect("working", await w.working(t1, "synthesize", 1, 5), "taken")
    await w.step(f"working on v{n}: synthesize 1/5")
    at(10)
    await w.finalize()
    await w.accept(n + 1, "newer")
    await w.step(f"v{n + 1} accepted: the v{n} offer is kept")
    w.expect("kept", (await w.record("wiki"))["hold_end"] is not None, True)
    at(15)
    w.expect("working kept", await w.working(t1, "synthesize", 3, 5), "taken")
    await w.step(f"working on kept v{n}: synthesize 3/5")
    w.expect("take while kept", await w.take(), [])
    at(20)
    w.expect("confirm kept", await w.confirm(t1), "write(60s)")
    w.write(t1)
    await w.step(f"confirm kept v{n}: write; owner writes v{n}")
    at(20.5)  # inside the window (t+20 to t+21)
    w.expect("done kept", await w.report(t1, "done"), "taken")
    await w.step(f"done of v{n} (report + recompute)")
    [t2] = await w.take()
    w.expect("next offer", w.tokens[t2].label, f"v{n + 1}")
    await w.step(f"take: v{n + 1} offered")
    at(25)
    await w.working(t2, "embed", 1, 2)
    await w.step(f"working on v{n + 1}: embed 1/2")
    at(30)
    w.expect("confirm newer", await w.confirm(t2), "write(60s)")
    w.write(t2)
    await w.report(t2, "done")
    await w.step(f"v{n + 1} written and done")


async def s1a(w: World) -> None:
    """Older done; the Document already served an earlier version."""
    await kept_done(w, served_before=True)


async def s1b(w: World) -> None:
    """Older done; a new Document."""
    await kept_done(w, served_before=False)


async def kept_start(w: World) -> str:
    """v1 accepted and taken at t+0 (due t+30), v2 accepted at t+10: the offer is kept (hold
    end t+40)."""
    at(0)
    await w.accept(1, "older")
    [t1] = await w.take()
    await w.step("v1 accepted, taken")
    at(5)
    await w.working(t1, "synthesize", 1, 5)
    await w.step("working on v1: synthesize 1/5")
    at(10)
    await w.finalize()
    await w.accept(2, "newer")
    w.expect("kept", (await w.record("wiki"))["hold_end"] is not None, True)
    await w.step("v2 accepted: the v1 offer is kept")
    return t1


async def newer_done(w: World, label: str = "v2", minutes: float | None = None) -> None:
    offers = await w.take()
    w.expect("next offer", [w.tokens[t].label for t in offers], [label])
    await w.step(f"take: {offers and w.tokens[offers[0]].label} offered"
                 f" ({offers and w.tokens[offers[0]].kind})")
    if not offers:
        return
    [t2] = offers
    if minutes is not None:
        at(minutes)
    w.expect("confirm newer", await w.confirm(t2), "write(60s)")
    w.write(t2)
    await w.report(t2, "done")
    await w.step(f"{label} written and done")


async def s2(w: World) -> None:
    """The kept offer reports failed before confirm."""
    t1 = await kept_start(w)
    at(12)
    w.expect("failed", await w.report(t1, "failed", OLD_ERROR), "taken")
    await w.step("kept v1 reports failed")
    await newer_done(w, minutes=14)


async def s3a(w: World) -> None:
    """The kept offer goes silent: its due time (t+35, from the working at t+5) passes."""
    t1 = await kept_start(w)
    at(36)
    await w.step("t+36: kept v1 silent past its due (no call yet)")
    await w.scan()
    await w.step("scan")
    w.expect("confirm after silence", await w.confirm(t1), "discard")
    await newer_done(w, minutes=38)


async def s3b(w: World) -> None:
    """The kept offer keeps working until its hold end (t+40)."""
    t1 = await kept_start(w)
    at(25)
    w.expect("working", await w.working(t1, "synthesize", 3, 5), "taken")
    await w.step("working on kept v1 (due capped at the hold end)")
    at(38)
    w.expect("working", await w.working(t1, "synthesize", 4, 5), "taken")
    await w.step("working on kept v1 again")
    at(41)
    await w.step("t+41: past the hold end")
    w.expect("confirm after hold", await w.confirm(t1), "discard")
    await w.step("confirm kept v1 after the hold: discard")
    await newer_done(w, minutes=43)


async def s4(w: World) -> None:
    """The kept offer reports skipped."""
    t1 = await kept_start(w)
    at(12)
    w.expect("skipped", await w.report(t1, "skipped", OLD_ERROR.model_copy(
        update={"reason": "OLD_ROUND_SKIPPED", "metadata": {"cause": "source"}})), "taken")  # fmt: skip
    await w.step("kept v1 reports skipped")
    await newer_done(w, minutes=14)


async def s5a(w: World) -> None:
    """The kept offer confirms (write), then reports failed: the window holds v2 back."""
    t1 = await kept_start(w)
    at(12)
    w.expect("confirm kept", await w.confirm(t1), "write(60s)")
    await w.step("confirm kept v1: write (window to t+13)")
    w.expect("failed", await w.report(t1, "failed", OLD_ERROR), "taken")
    await w.step("kept v1 reports failed after write (window still open)")
    w.expect("take in window", await w.take(), [])
    at(13.5)
    await newer_done(w, minutes=14)


async def s5b(w: World) -> None:
    """The kept offer confirms (write) and its window passes with no report."""
    t1 = await kept_start(w)
    at(12)
    w.expect("confirm kept", await w.confirm(t1), "write(60s)")
    w.write(t1)
    await w.step("confirm kept v1: write; owner writes v1 and never reports")
    at(13.5)
    await w.step("t+13.5: the window passed in silence")
    await newer_done(w, minutes=14)


async def s6(w: World) -> None:
    """A third version arrives while the offer is kept; v2 is never offered."""
    t1 = await kept_start(w)
    at(15)
    await w.finalize()
    await w.accept(3, "third")
    rec = await w.record("wiki")
    w.expect("still kept, hold unchanged", rel(rec["hold_end"]), "t+40")
    await w.step("v3 accepted: still kept, hold end unchanged")
    at(20)
    w.expect("confirm kept", await w.confirm(t1), "write(60s)")
    w.write(t1)
    await w.report(t1, "done")
    await w.step("kept v1 written and done")
    await newer_done(w, label="v3", minutes=25)


async def s7(w: World) -> None:
    """The Document is deleted while the offer is kept (never confirmed: nothing to remove)."""
    t1 = await kept_start(w)
    at(12)
    await w.delete()
    await w.step("deletion recorded")
    w.expect("confirm after delete", await w.confirm(t1), "discard")
    offers = await w.take()
    w.expect("nothing held, no removal", offers, [])
    await w.step("take: nothing offered")


async def stopping_start(w: World) -> str:
    """v1 taken MOST times: the second offer is the stopping offer; then v2 keeps it."""
    at(0)
    await w.accept(1, "older")
    [t1] = await w.take()
    at(1)
    await w.report(t1, "failed", OLD_ERROR)
    await w.step("v1 offer 1 fails")
    at(2)
    [t2] = await w.take()
    rec = await w.record("wiki")
    w.expect("stopping mark", rec["stopping_offer"], rec["offer_no"])
    await w.step(f"take: v1 offer 2, the stopping offer ({MOST} = max_failed_reports)")
    at(10)
    await w.finalize()
    await w.accept(2, "newer")
    w.expect("kept", (await w.record("wiki"))["hold_end"] is not None, True)
    await w.step("v2 accepted: the stopping offer is kept")
    return t2


async def s8a(w: World) -> None:
    t2 = await stopping_start(w)
    at(12)
    w.expect("failed", await w.report(t2, "failed", OLD_ERROR), "taken")
    await w.step("kept stopping offer reports failed")
    await newer_done(w, minutes=14)


async def s8b(w: World) -> None:
    await stopping_start(w)
    at(33)
    await w.step("t+33: kept stopping offer silent past its due (t+32)")
    offers = await w.take()
    w.expect("take after silent stopping offer", [w.tokens[t].label for t in offers], ["v2"])
    await w.step(f"take: {[w.tokens[t].label for t in offers]}")
    if not offers:
        await w.scan()
        await w.step("scan")
        await newer_done(w, minutes=35)
        return
    [t3] = offers
    at(35)
    w.expect("confirm newer", await w.confirm(t3), "write(60s)")
    w.write(t3)
    await w.report(t3, "done")
    await w.step("v2 written and done")


async def s9(w: World) -> None:
    """A Reset while the offer is kept: it ends the offer."""
    t1 = await kept_start(w)
    at(12)
    await w.reset()
    await w.step("Reset")
    w.expect("confirm after reset", await w.confirm(t1), "discard")
    await newer_done(w, minutes=14)


async def s10(w: World) -> None:
    """A Redo while the offer is kept: it ends the offer."""
    t1 = await kept_start(w)
    at(12)
    await w.redo()
    await w.step("Redo declared and walked")
    w.expect("confirm after redo", await w.confirm(t1), "discard")
    await newer_done(w, minutes=14)


async def s11(w: World) -> None:
    """A platform rerun of v2 while v1's offer is kept: same Source Revision, the offer ends."""
    t1 = await kept_start(w)
    at(12)
    await w.accept(2, platform=True)
    await w.step("platform rerun of v2 accepted (v2')")
    w.expect("confirm after rerun", await w.confirm(t1), "discard")
    await newer_done(w, label="v2'", minutes=14)


async def s12(w: World) -> None:
    """Two required projections; retrieval writes v2 while wiki's v1 offer is kept."""
    t1 = await kept_start(w)
    at(12)
    [r2] = await w.take("retrieval")
    w.expect("retrieval offered v2", w.tokens[r2].label, "v2")
    w.expect("confirm", await w.confirm(r2), "write(60s)")
    w.write(r2)
    await w.report(r2, "done")
    await w.step("retrieval takes, writes and acknowledges v2")
    at(20)
    w.expect("confirm kept", await w.confirm(t1), "write(60s)")
    w.write(t1)
    await w.report(t1, "done")
    await w.step("wiki's kept v1 written and done")
    await newer_done(w, minutes=25)


async def s13(w: World) -> None:
    """The kept offer's confirm answer is lost; the owner asks again with the same token."""
    t1 = await kept_start(w)
    at(12)
    w.expect("confirm kept", await w.confirm(t1), "write(60s)")
    await w.step("confirm kept v1: write (answer lost)")
    at(12.5)
    w.expect("re-ask in window", await w.confirm(t1), "write(30s)")
    w.write(t1)
    await w.step("same token asks again: write with the time left")
    await w.report(t1, "done")
    await w.step("kept v1 done")
    at(14)
    # its offer has ended, so it is an earlier token like any other: discard, as §7.4 has it
    w.expect("re-ask after done", await w.confirm(t1), "discard")
    await w.step("same token asks after its done")
    await newer_done(w, minutes=15)


async def s14(w: World) -> None:
    """An earlier holder's `skipped` acknowledges the kept offer's seq; the kept token then asks:
    `done` (#478's rule 5), which ends the kept offer."""
    at(0)
    await w.accept(1, "older")
    [t1] = await w.take()
    await w.step("v1 accepted, taken (offer 1, due t+30)")
    at(31)
    [t2] = await w.take()
    w.expect("same revision again", w.tokens[t2].label, "v1")
    await w.step("offer 1 silent; take: v1 again (offer 2, due t+61)")
    at(35)
    await w.finalize()
    await w.accept(2, "newer")
    w.expect("kept", (await w.record("wiki"))["hold_end"] is not None, True)
    await w.step("v2 accepted: offer 2 kept (hold end t+65)")
    at(36)
    skipped = OLD_ERROR.model_copy(update={"reason": "OLD_ROUND_SKIPPED"})
    w.expect("earlier holder skipped", await w.report(t1, "skipped", skipped), "taken")
    await w.step("offer 1's holder reports skipped: v1's seq acknowledged")
    at(37)
    w.expect("kept token asks", await w.confirm(t2), "done")
    await w.step("kept token (offer 2) confirms: done")
    offers = await w.take()
    w.expect("take after the kept token's done", [w.tokens[t].label for t in offers], ["v2"])
    await w.step(f"take: {[w.tokens[t].label for t in offers]}")
    if offers:
        at(40)
        [t3] = offers
        w.expect("confirm newer", await w.confirm(t3), "write(60s)")
        w.write(t3)
        await w.report(t3, "done")
        await w.step("v2 written and done")


SCENARIOS = {
    "s1a-done-served-before": (s1a, ["wiki"]),
    "s1b-done-new-document": (s1b, ["wiki"]),
    "s2-failed-before-confirm": (s2, ["wiki"]),
    "s3a-silent": (s3a, ["wiki"]),
    "s3b-hold-end": (s3b, ["wiki"]),
    "s4-skipped": (s4, ["wiki"]),
    "s5a-write-then-failed": (s5a, ["wiki"]),
    "s5b-write-window-silent": (s5b, ["wiki"]),
    "s6-third-version": (s6, ["wiki"]),
    "s7-deletion": (s7, ["wiki"]),
    "s8a-stopping-offer-failed": (s8a, ["wiki"]),
    "s8b-stopping-offer-silent": (s8b, ["wiki"]),
    "s9-reset": (s9, ["wiki"]),
    "s10-redo": (s10, ["wiki"]),
    "s11-platform-rerun": (s11, ["wiki"]),
    "s12-two-projections": (s12, ["wiki", "retrieval"]),
    "s13-lost-confirm-answer": (s13, ["wiki"]),
    "s14-kept-token-gets-done": (s14, ["wiki"]),
}


# ---- output ----------------------------------------------------------------------------------


def _row_text(row: dict[str, Any]) -> str:
    details = row["details"]
    d = details and f"{details['stage']} {details['progress']['done']}/{details['progress']['total']}"
    parts = [row["state"], row["reason"] and f"{row['reason']}@{row['occurred_at']}", d,
             row["taken_at"] and f"taken {row['taken_at']}"]  # fmt: skip
    return " ".join(p for p in parts if p)


def _request_text(req: dict[str, Any] | None, many: bool) -> str:
    if req is None:
        return ""
    rows = "; ".join((f"{r['projection']}: " if many else "") + _row_text(r) for r in req["rows"])
    error = f" [{req['error']}]" if req["error"] else ""
    return f"**{req['state']}**{error}: {rows or '(no rows)'}"


def table(w: World) -> str:
    roles = list(w.requests)
    many = len(w.projections) > 1
    head = ["#", "t", "event"] + [f"{r} ({w.request_label[r]})" for r in roles]
    head += ["readiness", "serving", "store", "record (wiki)"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for i, s in enumerate(w.steps, 1):
        rec = s["records"].get("wiki", {})
        rec_text = rec and (
            f"seq {rec['seq']} target {rec['target']} served {rec['served']} "
            f"offer {rec['offer'] or '-'}({rec['offer_label']}) hold {rec['hold_end'] or '-'} "
            f"fail {rec['failures']} count {rec['count'][0]}@seq{rec['count'][1]} "
            f"stop {rec['stopped']} next {rec['next_offer_at']} last {rec['last_end'][0]}/"
            f"{rec['last_end'][1]}"
        )
        serving = ", ".join(f"{p} {st} {v or ''}".strip() for p, st, v in s["serving"])
        store = ", ".join(f"{p}={v}" for p, v in s["store"].items())
        cells = [str(i), s["t"], s["event"]]
        cells += [_request_text(s["requests"].get(r), many) for r in roles]
        cells += [s["readiness"], serving or "[]", store, rec_text]
        lines.append("| " + " | ".join(c.replace("|", "/") for c in cells) + " |")
    return "\n".join(lines)


async def run(dsn_template: str, names: list[str]) -> list[World]:
    worlds = []
    for name in names:
        fn, projections = SCENARIOS[name]
        db = f"s_{uuid.uuid4().hex[:10]}"
        async with await psycopg.AsyncConnection.connect(dsn_template, autocommit=True) as admin:
            await admin.execute(
                sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                    sql.Identifier(db), sql.Identifier(TEMPLATE)
                )
            )
        dsn = make_conninfo(dsn_template, dbname=db)
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
            Clock.start = _real.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
            CLOCK.t = Clock.start
            w = World(name, conn, projections)
            await w.start()
            await fn(w)
            worlds.append(w)
    return worlds


def main() -> None:
    args = sys.argv[1:]
    out = None
    if "--out" in args:
        i = args.index("--out")
        out = Path(args[i + 1]).expanduser()
        del args[i : i + 2]
    if "--stall" in args:
        i = args.index("--stall")
        handoff.KEPT_STALL = args[i + 1]
        del args[i : i + 2]
    for flag, name in (("--details", "KEPT_DETAILS"), ("--skip", "KEPT_SKIP")):
        if flag in args:
            i = args.index(flag)
            setattr(handoff, name, args[i + 1])
            del args[i : i + 2]
    names = args or list(SCENARIOS)
    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        url = container.get_connection_url()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(f"CREATE DATABASE {TEMPLATE}")
        with psycopg.connect(make_conninfo(url, dbname=TEMPLATE), autocommit=True) as conn:
            conn.execute(SCHEMA)
        worlds = asyncio.run(run(url, names))
    text = []
    for w in worlds:
        text.append(f"## {w.name}\n\n{SCENARIOS[w.name][0].__doc__ or ''}\n\n{table(w)}\n")
        for f in w.failures:
            text.append(f"- FAIL {f['scenario']} check {f['check']} at step {f['step']} ({f['t']},"
                        f" {f['event']}):"
                        f" {f['detail']}")  # fmt: skip
        text.append("")
    failures = [f for w in worlds for f in w.failures]
    text.append(f"TOTAL check failures: {len(failures)}")
    print("\n".join(text))
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "tables.md").write_text("\n".join(text))
        raw = {w.name: {"steps": w.steps, "failures": w.failures} for w in worlds}
        (out / "raw.json").write_text(json.dumps(raw, indent=1, default=str))


if __name__ == "__main__":
    main()
