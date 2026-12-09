"""What a Source sees while an offer is kept (admission spec §5.5, §7.1, §7.2, §7.4 Kept offers;
#520): the 18 scenarios of #514, each step's request states and rows, readiness and `serving`,
read through the functions the api's routes call, beside the owner's store, which the test
plays. Times are minutes from the scenario's start; the projection's `wait_s` is 30 minutes and
its write window one. A row reads `state`, then its error as `REASON@minute`, the stage of its
details, and `taken@minute`.

At every read the scene also checks that what is shown is true of the store: a `served` row's
projection holds that revision or a later one, `ready` means every store holds the latest
accepted revision, a `serving` entry's version is in the store, and a request shown final
changes no more."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

import kp_admission.deletion
import kp_admission.requests
import kp_admission.status
from kp_admission import deletion, handoff, handoff_declare, knowledge_profile, shown, status
from kp_admission.registration import ErrorBlock, Pipeline
from kp_admission.requests import record_outcome
from tests.admission.support import candidate, document, newer, request

pytestmark = pytest.mark.docker

MOST = 2  # max_failed_reports of both projections: keeps the stopping scenarios short
PIPES = {
    track: Pipeline(
        pipeline_id=f"kp-{track}",
        track=track,
        wait_s=1800,
        removal_wait_s=120,
        write_window_s=60,
        max_failed_reports=MOST,
    )  # fmt: skip
    for track in ("wiki", "retrieval")
}
FINAL = ("succeeded", "failed", "cancelled")
_real = datetime


class _Meta(type):
    def __instancecheck__(cls, obj: object) -> bool:  # status._json's isinstance stays true
        return isinstance(obj, _real)


class Scene:
    """One Document of Source s1, whose Knowledge Profile names `projections`, on a clock the
    test moves: the Source's and the platform's changes, the owner's calls and its store."""

    def __init__(self, conn, projections: tuple[str, ...]) -> None:
        self.conn, self.projections = conn, projections
        self.start = self.now = _real.now(UTC).replace(second=0, microsecond=0)
        self.uid = ""
        self.srvs: list[str] = []
        self.labels: dict[str, str] = {}  # canonical_revision_id: v1, v2, v2'
        self.requests: dict[str, tuple[str, int]] = {}  # role: request_id, its version
        self.store: dict[str, str | None] = dict.fromkeys(projections)
        self.tokens: dict[str, tuple[str, str | None]] = {}  # token: projection, label
        self.final: dict[str, str] = {}

    def at(self, minutes: float) -> None:
        self.now = self.start + timedelta(minutes=minutes)

    def _minute(self, at: Any) -> str:
        if isinstance(at, str):
            at = _real.fromisoformat(at.replace("Z", "+00:00"))
        return f"{(at - self.start).total_seconds() / 60:g}"

    # -- the Source and the platform --

    async def accept(self, version: int, role: str | None = None, platform: bool = False) -> None:
        """Canonical Acceptance of Source Revision v`version`, the next one made on demand; with
        `platform`, of a platform refresh of it (v2')."""
        if not self.uid:
            await knowledge_profile.set_profile(
                self.conn, tenant_id="t1", source_id="s1", projections=list(self.projections)
            )
            self.uid, srv = await document(self.conn)
            self.srvs.append(srv)
        if version > len(self.srvs):
            self.srvs.append(await newer(self.conn, self.uid, version=str(version)))
            await self.conn.execute(
                "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s",
                (self.srvs[-1], self.uid),
            )
        fields = {"initiator": "platform", "adoption_sequence": 8} if platform else {}
        request_id, _ = await request(self.conn, self.uid, self.srvs[version - 1], **fields)
        assert await record_outcome(
            self.conn, request_id, "succeeded", None, None, candidate(self.uid, request_id)
        )
        self.labels["crv_" + request_id.removeprefix("req_")] = f"v{version}" + "'" * platform
        if role:
            self.requests[role] = request_id, version

    async def delete(self) -> None:
        assert await deletion.delete(
            self.conn, tenant_id="t1", source_id="s1", document_id="A", trace_id="t"
        )

    async def reset(self) -> None:
        await handoff_declare.reset(self.conn, "wiki", 1, self.now)

    async def redo(self) -> None:
        await handoff_declare.redo(self.conn, "wiki", 1, self.now)
        assert (await handoff_declare.run(self.conn, handoff_declare.Declarations(), self.now)).ok

    async def scan(self) -> None:
        """The scan's two backstops (§9): settle missed requests, correct readiness."""
        await shown.settle_missed(self.conn, self.now)
        await status.refresh_live(self.conn)

    # -- the owner --

    async def take(self, projection: str = "wiki") -> list[str]:
        """The tokens of a take, and `offered`: their revisions."""
        offers = await handoff.take(self.conn, PIPES[projection], 10, self.now)
        for o in offers:
            label = self.labels[o.canonical_revision_id] if o.canonical_revision_id else None
            self.tokens[o.token] = projection, label
        self.offered = [self.tokens[o.token][1] for o in offers]
        return [o.token for o in offers]

    async def working(self, token: str, stage: str = "synthesize") -> str:
        item = handoff.WorkingItem(token=token, stage=stage)
        projection = self.tokens[token][0]
        [result] = await handoff.working(self.conn, PIPES[projection], [item], self.now)
        return result.result

    async def confirm(self, token: str) -> str:
        projection = self.tokens[token][0]
        [answer] = await handoff.confirm(self.conn, PIPES[projection], [token], self.now)
        return answer.answer + (f" {answer.write_within_s}" if answer.write_within_s else "")

    def write(self, token: str) -> None:
        """The owner's store write, after a `write` answer."""
        projection, label = self.tokens[token]
        self.store[projection] = label

    async def report(self, token: str, outcome: str, reason: str | None = None) -> str:
        error = reason and ErrorBlock(
            domain="wiki.example", reason=reason, message="m", retryable=True
        )
        item = handoff.ReportItem(token=token, outcome=outcome, error=error)  # type: ignore[arg-type]
        pipeline = PIPES[self.tokens[token][0]]
        [result], recompute = await handoff.report(self.conn, pipeline, [item], self.now)
        await status.refresh(self.conn, recompute)  # as the route does after the report's commit
        return result.result

    async def written(self, token: str) -> None:
        """The owner's whole round: confirm, write, report done."""
        assert await self.confirm(token) == "write 60"
        self.write(token)
        assert await self.report(token, "done") == "taken"

    # -- what a Source is shown --

    def _row(self, p: dict[str, Any]) -> str:
        parts = [p["state"]]
        if p["error"]:
            parts.append(f"{p['error']['reason']}@{self._minute(p['error']['occurred_at'])}")
        if p["details"]:
            parts.append(p["details"]["stage"])
        if p["taken_at"]:
            parts.append(f"taken@{self._minute(p['taken_at'])}")
        named = f"{p['projection']} " if len(self.projections) > 1 else ""
        return named + " ".join(parts)

    def _version(self, label: str | None) -> int:
        return int(label[1]) if label else 0

    async def seen(self) -> list[str]:
        """Each request as `role state: rows`, then `readiness, serving`, then the stores."""
        lines = []
        for role, (request_id, version) in self.requests.items():
            shown_ = await status.request(self.conn, "t1", "s1", request_id)
            assert shown_
            line = f"{role} {shown_['state']}: " + "; ".join(map(self._row, shown_["projections"]))
            for p in shown_["projections"]:
                held = self._version(self.store[p["projection"]])
                assert p["state"] != "served" or held >= version, f"{line}: store v{held}"
            assert self.final.get(role, line) == line, f"{role} was final: {self.final[role]}"
            if shown_["state"] in FINAL:
                self.final[role] = line
            lines.append(line)
        doc = await status.document_status(self.conn, "t1", "s1", "A", None)
        assert doc
        holds = [self._version(self.store[p]) for p in self.projections]
        if doc["readiness"] == "ready":
            assert min(holds) == len(self.srvs), f"ready, stores {self.store}"
        if doc["readiness"] == "ready_stale":
            assert min(holds) > 0, f"ready_stale, stores {self.store}"
        serving = []
        for s in doc["serving"]:
            entry = f"{s['projection']} {s['state']}"
            if s["state"] in ("ready", "stale"):
                held = self._version(self.store[s["projection"]])
                assert held >= int(s["source_version"]), f"{entry}: store v{held}"
                entry += f" {s['source_version']}"
            serving.append(entry)
        lines.append(", ".join([doc["readiness"], *serving]))
        lines.append("store " + ", ".join(str(self.store[p]) for p in self.projections))
        return lines


@pytest.fixture
def scene(conn, monkeypatch, request) -> Scene:
    projections = getattr(request, "param", ("wiki",))
    scene = Scene(conn, projections)

    class Moved(_real, metaclass=_Meta):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return scene.now

    for module in (kp_admission.requests, kp_admission.deletion, kp_admission.status):
        monkeypatch.setattr(module, "datetime", Moved)
    return scene


NEW = "canonical_ready, wiki not_ready"  # the Document before any projection serves it


async def kept_start(s: Scene) -> str:
    """v1 accepted and taken at 0 (due 30), a "still working" at 5 (due 35), v2 accepted at
    10: the offer is kept, and its keep end is 40. Returns its token."""
    s.at(0)
    await s.accept(1, "older")
    [token] = await s.take()
    assert await s.seen() == ["older processing: waiting taken@0", NEW, "store None"]
    s.at(5)
    assert await s.working(token) == "taken"
    assert await s.seen() == ["older processing: waiting synthesize taken@0", NEW, "store None"]
    s.at(10)
    await s.accept(2, "newer")
    # the row of v1 keeps its take and shows no details; the row of v2 has neither
    assert await s.seen() == [
        "older processing: waiting taken@0", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    assert await s.take() == []
    return token


async def later_round(s: Scene, minute: float, label: str = "v2", older: str = "waiting") -> None:
    """The later revision is offered now, its rows show this take, and by `minute` it is
    written and acknowledged: every request settles and the Document is ready. `older` is the
    row of v1's request until then."""
    [token] = await s.take()
    assert s.offered == [label]
    taken = f"taken@{s._minute(s.now)}"
    stall = older.removeprefix("waiting").removeprefix("failed")
    stall = stall if "PROGRESS_STALLED" in stall else ""
    assert await s.seen() == [
        f"older processing: {older} {taken}", f"newer processing: waiting{stall} {taken}",
        NEW, f"store {s.store['wiki']}",
    ]  # fmt: skip
    s.at(minute)
    await s.written(token)
    assert await s.seen() == [
        "older succeeded: served", "newer succeeded: served", "ready, wiki ready 2",
        f"store {label}",
    ]  # fmt: skip


@pytest.mark.parametrize("served_before", [True, False], ids=["s1a", "s1b"])
async def test_a_kept_offers_done_serves_the_earlier_revision_and_settles_its_request(
    scene: Scene, served_before: bool
):
    """s1a, s1b: B1's five points. From the `done` of R the Document is `ready_stale` and R's
    request `succeeded`; R′ stays `processing` and `waiting`, with no `taken_at` and no details
    of R's round until its own take."""
    s, n = scene, 1
    first, before = [], NEW
    if served_before:
        s.at(0)
        await s.accept(1, "first")
        [token] = await s.take()
        await s.written(token)
        first, before, n = ["first succeeded: served"], "ready_stale, wiki stale 1", 2
        assert await s.seen() == [*first, "ready, wiki ready 1", "store v1"]
    s.at(1)
    await s.accept(n, "older")
    held = f"store {s.store['wiki']}"
    assert await s.seen() == [*first, "older processing: waiting", before, held]
    s.at(2)
    [kept] = await s.take()
    assert await s.seen() == [*first, "older processing: waiting taken@2", before, held]
    s.at(5)
    await s.working(kept)
    assert await s.seen() == [
        *first, "older processing: waiting synthesize taken@2", before, held,
    ]  # fmt: skip
    s.at(10)
    await s.accept(n + 1, "newer")
    waiting = [*first, "older processing: waiting taken@2", "newer processing: waiting"]
    assert await s.seen() == [*waiting, before, held]
    s.at(15)
    assert await s.working(kept, "embed") == "taken"
    assert await s.seen() == [*waiting, before, held]  # a kept offer's progress is not stored
    assert await s.take() == []
    s.at(20)
    assert await s.confirm(kept) == "write 60"
    s.write(kept)
    assert await s.seen() == [*waiting, before, f"store v{n}"]  # written, not yet acknowledged
    s.at(20.5)
    assert await s.report(kept, "done") == "taken"
    served = [*first, "older succeeded: served"]
    stale = f"ready_stale, wiki stale {n}"
    assert await s.seen() == [*served, "newer processing: waiting", stale, f"store v{n}"]
    [token] = await s.take()
    assert s.offered == [f"v{n + 1}"]
    assert await s.seen() == [
        *served, "newer processing: waiting taken@20.5", stale, f"store v{n}",
    ]  # fmt: skip
    s.at(25)
    await s.working(token, "embed")
    assert await s.seen() == [
        *served, "newer processing: waiting embed taken@20.5", stale, f"store v{n}",
    ]  # fmt: skip
    s.at(30)
    await s.written(token)
    assert await s.seen() == [
        *served, "newer succeeded: served", f"ready, wiki ready {n + 1}", f"store v{n + 1}",
    ]  # fmt: skip


async def test_s2_a_kept_offers_failed_shows_on_the_earlier_request_only(scene: Scene):
    s = scene
    kept = await kept_start(s)
    s.at(12)
    assert await s.report(kept, "failed", "OLD_ROUND_FAILED") == "taken"
    failed = "failed OLD_ROUND_FAILED@12"
    assert await s.seen() == [
        f"older processing: {failed} taken@0", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    await later_round(s, 14, older=failed)


async def test_s3a_a_kept_offers_silence_shows_a_stall_on_both_requests(scene: Scene):
    """No "still working" since the keep: the offer ends at 35, the due time the one at 5 set."""
    s = scene
    kept = await kept_start(s)
    s.at(36)
    stalled = "waiting PROGRESS_STALLED@35"
    silent = [
        f"older processing: {stalled} taken@0", f"newer processing: {stalled}", NEW, "store None",
    ]  # fmt: skip
    assert await s.seen() == silent  # before any call stores the expiry
    await s.scan()
    assert await s.seen() == silent
    assert await s.confirm(kept) == "discard"
    await later_round(s, 38, older=stalled)


async def test_s3b_a_kept_offer_that_reaches_its_keep_end_shows_no_stall(scene: Scene):
    """A "still working" at 25 and at 38 leave the due time at the keep end, 40. Its passing is
    the platform's own end: no row shows `PROGRESS_STALLED` (§7.2)."""
    s = scene
    kept = await kept_start(s)
    waiting = [
        "older processing: waiting taken@0", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    for minute in (25, 38):
        s.at(minute)
        assert await s.working(kept) == "taken"
        assert await s.seen() == waiting
    s.at(39.99)
    assert await s.take() == []
    s.at(40)
    assert await s.seen() == waiting
    await s.scan()
    assert await s.seen() == waiting
    assert await s.confirm(kept) == "discard"
    assert await s.seen() == waiting
    await later_round(s, 43)


async def test_s4_a_kept_offers_skipped_makes_no_row_skipped(scene: Scene):
    """The skip is of R, and the record's target is R′: R's request waits and settles with
    R′'s."""
    s = scene
    kept = await kept_start(s)
    s.at(12)
    assert await s.report(kept, "skipped", "OLD_ROUND_SKIPPED") == "taken"
    assert await s.seen() == [
        "older processing: waiting taken@0", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    await later_round(s, 14)


async def test_s5a_a_kept_offers_failed_after_its_write_holds_the_later_revision_one_window(
    scene: Scene,
):
    s = scene
    kept = await kept_start(s)
    s.at(12)
    assert await s.confirm(kept) == "write 60"
    assert await s.report(kept, "failed", "OLD_ROUND_FAILED") == "taken"
    failed = "failed OLD_ROUND_FAILED@12"
    assert await s.seen() == [
        f"older processing: {failed} taken@0", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    s.at(12.99)
    assert await s.take() == []  # the window stays open: the write may still land
    s.at(13)
    await later_round(s, 14, older=failed)


@pytest.mark.parametrize("worked", [False, True], ids=["s5b", "after still working"])
async def test_s5b_a_kept_offers_silent_write_window_shows_a_stall_on_both_requests(
    scene: Scene, worked: bool
):
    """Written and never reported: the platform does not know the store holds v1. It is
    silence whatever "still working" the offer sent before its `confirm` (§7.2)."""
    s = scene
    kept = await kept_start(s)
    if worked:
        s.at(11)
        assert await s.working(kept) == "taken"
    s.at(12)
    assert await s.confirm(kept) == "write 60"
    s.write(kept)
    s.at(13.5)
    stalled = "waiting PROGRESS_STALLED@13"
    assert await s.seen() == [
        f"older processing: {stalled} taken@0", f"newer processing: {stalled}", NEW, "store v1",
    ]  # fmt: skip
    await later_round(s, 14, older=stalled)


async def test_s6_a_third_revision_moves_the_target_and_the_second_is_never_offered(scene: Scene):
    s = scene
    kept = await kept_start(s)
    s.at(15)
    await s.accept(3, "third")
    waiting = ["newer processing: waiting", "third processing: waiting"]
    assert await s.seen() == ["older processing: waiting taken@0", *waiting, NEW, "store None"]
    s.at(20)
    await s.written(kept)
    stale = "ready_stale, wiki stale 1"
    assert await s.seen() == ["older succeeded: served", *waiting, stale, "store v1"]
    [token] = await s.take()
    assert s.offered == ["v3"]
    assert await s.seen() == [
        "older succeeded: served", "newer processing: waiting taken@20",
        "third processing: waiting taken@20", stale, "store v1",
    ]  # fmt: skip
    s.at(25)
    await s.written(token)
    assert await s.seen() == [
        "older succeeded: served", "newer succeeded: served", "third succeeded: served",
        "ready, wiki ready 3", "store v3",
    ]  # fmt: skip


async def test_s7_a_deletion_ends_a_kept_offer_and_nothing_is_written(scene: Scene):
    """Never confirmed, so nothing is held and no removal is owed."""
    s = scene
    kept = await kept_start(s)
    s.at(12)
    await s.delete()
    deleted = [
        "older cancelled: waiting taken@0", "newer cancelled: waiting", "deleting", "store None",
    ]  # fmt: skip
    assert await s.seen() == deleted
    assert await s.confirm(kept) == "discard"
    assert await s.take() == []
    assert await s.seen() == deleted


async def stopping_start(s: Scene) -> str:
    """v1's first offer fails at 1; its second, taken at 2 (due 32), is the stopping offer;
    v2 keeps it at 10. Returns its token."""
    s.at(0)
    await s.accept(1, "older")
    [first] = await s.take()
    s.at(1)
    await s.report(first, "failed", "OLD_ROUND_FAILED")
    failed = "failed OLD_ROUND_FAILED@1"
    assert await s.seen() == [f"older processing: {failed} taken@0", NEW, "store None"]
    s.at(2)
    [token] = await s.take()
    assert await s.seen() == [f"older processing: {failed} taken@2", NEW, "store None"]
    s.at(10)
    await s.accept(2, "newer")
    assert await s.seen() == [
        f"older processing: {failed} taken@2", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    return token


async def test_s8a_a_kept_stopping_offers_failed_stops_nothing(scene: Scene):
    s = scene
    kept = await stopping_start(s)
    s.at(12)
    assert await s.report(kept, "failed", "OLD_ROUND_FAILED") == "taken"
    failed = "failed OLD_ROUND_FAILED@12"
    assert await s.seen() == [
        f"older processing: {failed} taken@2", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    await later_round(s, 14, older=failed)


async def test_s8b_a_kept_stopping_offers_silence_stops_nothing(scene: Scene):
    s = scene
    await stopping_start(s)
    s.at(33)
    stalled = "waiting PROGRESS_STALLED@32"
    assert await s.seen() == [
        f"older processing: {stalled} taken@2", f"newer processing: {stalled}", NEW, "store None",
    ]  # fmt: skip
    await later_round(s, 35, older=stalled)


@pytest.mark.parametrize("change", ["reset", "redo", "platform refresh"], ids=["s9", "s10", "s11"])
async def test_a_reset_a_redo_or_a_platform_refresh_ends_a_kept_offer(scene: Scene, change: str):
    s = scene
    kept = await kept_start(s)
    s.at(12)
    if change == "reset":
        await s.reset()
    elif change == "redo":
        await s.redo()
    else:
        await s.accept(2, platform=True)
    assert await s.seen() == [
        "older processing: waiting taken@0", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    assert await s.confirm(kept) == "discard"
    await later_round(s, 14, label="v2'" if change == "platform refresh" else "v2")


@pytest.mark.parametrize("scene", [("wiki", "retrieval")], indirect=True)
async def test_s12_another_projection_serves_the_later_revision_while_one_keeps_its_offer(
    scene: Scene,
):
    s = scene
    s.at(0)
    await s.accept(1, "older")
    [kept] = await s.take()
    s.at(10)
    await s.accept(2, "newer")
    s.at(12)
    [other] = await s.take("retrieval")
    assert s.offered == ["v2"]
    await s.written(other)
    assert await s.seen() == [
        "older processing: wiki waiting taken@0; retrieval served",
        "newer processing: wiki waiting; retrieval served",
        "partially_ready, wiki not_ready, retrieval ready 2", "store None, v2",
    ]  # fmt: skip
    s.at(20)
    await s.written(kept)
    stale = "ready_stale, wiki stale 1, retrieval ready 2"
    assert await s.seen() == [
        "older succeeded: wiki served; retrieval served",
        "newer processing: wiki waiting; retrieval served", stale, "store v1, v2",
    ]  # fmt: skip
    [token] = await s.take()
    assert s.offered == ["v2"]
    s.at(25)
    await s.written(token)
    assert await s.seen() == [
        "older succeeded: wiki served; retrieval served",
        "newer succeeded: wiki served; retrieval served",
        "ready, wiki ready 2, retrieval ready 2", "store v2, v2",
    ]  # fmt: skip


async def test_s13_a_kept_token_asking_again_gets_the_time_left_and_no_second_window(scene: Scene):
    s = scene
    kept = await kept_start(s)
    waiting = ["older processing: waiting taken@0", "newer processing: waiting", NEW]
    s.at(12)
    assert await s.confirm(kept) == "write 60"  # the answer is lost
    assert await s.seen() == [*waiting, "store None"]
    s.at(12.5)
    assert await s.working(kept) == "ignored"  # in its window, as for any offer
    assert await s.confirm(kept) == "write 30"
    s.write(kept)
    assert await s.seen() == [*waiting, "store v1"]
    assert await s.report(kept, "done") == "taken"
    served = [
        "older succeeded: served", "newer processing: waiting", "ready_stale, wiki stale 1",
        "store v1",
    ]  # fmt: skip
    assert await s.seen() == served
    s.at(14)
    assert await s.confirm(kept) == "discard"
    assert await s.seen() == served
    [token] = await s.take()
    assert s.offered == ["v2"]
    s.at(15)
    await s.written(token)
    assert await s.seen() == [
        "older succeeded: served", "newer succeeded: served", "ready, wiki ready 2", "store v2",
    ]  # fmt: skip


@pytest.mark.parametrize("ends", ["confirm", "done", "skipped"])
async def test_s14_a_kept_token_whose_seq_an_earlier_holder_skipped_gets_done(
    scene: Scene, ends: str
):
    """Offer 1 of v1 runs out at 30; offer 2, taken at 31, is kept at 35. Offer 1's holder
    then reports `skipped`, which settles v1's `seq`. The kept holder's "still working" is
    taken and ends nothing; its `confirm` gets `done` and its own report `ignored`, and either
    ends the kept offer."""
    s = scene
    s.at(0)
    await s.accept(1, "older")
    [earlier] = await s.take()
    s.at(31)
    [kept] = await s.take()
    stalled = "waiting PROGRESS_STALLED@30"
    assert await s.seen() == [f"older processing: {stalled} taken@31", NEW, "store None"]
    s.at(35)
    await s.accept(2, "newer")
    assert await s.seen() == [
        f"older processing: {stalled} taken@31", f"newer processing: {stalled}", NEW,
        "store None",
    ]  # fmt: skip
    s.at(36)
    assert await s.report(earlier, "skipped", "OLD_ROUND_SKIPPED") == "taken"
    waiting = [
        "older processing: waiting taken@31", "newer processing: waiting", NEW, "store None",
    ]  # fmt: skip
    assert await s.seen() == waiting
    s.at(37)
    assert await s.working(kept) == "taken"
    assert await s.seen() == waiting
    if ends == "confirm":
        assert await s.confirm(kept) == "done"
    else:
        assert await s.report(kept, ends, "LATE" if ends == "skipped" else None) == "ignored"
    assert await s.seen() == waiting
    await later_round(s, 40)
