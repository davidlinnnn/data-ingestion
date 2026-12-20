"""#579: the end-to-end driver's queries outlive one lost connection, as the SDK's calls do.
#588: its owner wrappers find a Resource by its key in an offer's full identifier.
#625: the owner it restarts prints its calls, stops where told and keeps its store in a file."""

import asyncio
import json
import sys
import threading
import time

import httpx
import pytest

from examples import per_document, per_resource
from kp_sdk.handoff import Answer, Confirmation, Kind, Progress, Work
from tools.e2e.owner import FileIndex, FileWiki, Printing
from tools.e2e.run import (
    DEFAULT,
    LOCAL_ONLY,
    RESTARTS,
    SCENARIOS,
    Counting,
    Driver,
    Gate,
    Track,
    expected,
    left_out,
    spawned,
    without_controls,
)

CONFIG = {
    "platform_url": "https://kp.example",
    "source_credential": "km-1",
    "query_url": "https://query.example",
    "query_token": "q-1",
    "reference": "retrieval",
    "per_document": {"projection": "a"},
    "per_resource": {"projection": "b"},
}


def driver(tmp_path, answer, lost: int) -> tuple[Driver, list[float]]:
    """A Driver whose Source and query calls lose their connection `lost` times, then get
    `answer(request)`; returns it with the waits it took."""
    calls = {"n": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= lost:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return answer(request)

    waits: list[float] = []

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    d = Driver(CONFIG, tmp_path)
    mock = httpx.MockTransport(handle)
    d.source.http = httpx.Client(base_url=CONFIG["platform_url"], transport=mock)
    d.query = httpx.Client(base_url=CONFIG["query_url"], transport=mock)
    d.sleep = wait
    return d, waits


async def test_a_status_read_and_a_search_lost_once_are_sent_again(tmp_path):
    hit = {"document_uid": "u1", "stale": False}
    d, waits = driver(tmp_path, lambda r: httpx.Response(200, json={"results": [hit]}), lost=1)

    assert await d.get("/v1/requests/r1") == (200, {"results": [hit]})
    assert waits == [2]
    d, waits = driver(tmp_path, lambda r: httpx.Response(200, json={"results": [hit]}), lost=1)
    assert await d.search("zq", "u1") == [hit]
    assert waits == [2]


async def test_a_query_lost_on_every_attempt_raises_after_the_sdks_five(tmp_path):
    d, waits = driver(tmp_path, lambda r: httpx.Response(200, json={}), lost=5)

    with pytest.raises(httpx.RemoteProtocolError):
        await d.get("/v1/requests/r1")
    assert waits == [2, 4, 8, 16]


async def test_a_watcher_keeps_watching_after_one_lost_connection(tmp_path):
    track = Track("d1", "pdf", "1", "", "r1", "u1", 0.0, 0.0, poll=0)

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/status"):
            track.stop = True
            return httpx.Response(200, json={"readiness": "not_ready"})
        return httpx.Response(200, json={"state": "running", "projections": []})

    d, _ = driver(tmp_path, answer, lost=1)
    await d.watch(track, d.source, searching=False)

    assert [request["state"] for _, request, _ in track.samples] == ["running"]


class Inner:
    """A handoff client that offers `works` once and lets every write through."""

    def __init__(self, works: list[Work]) -> None:
        self.works = works

    async def take(self, *args, **kwargs) -> list[Work]:
        works, self.works = self.works, []
        return works

    async def confirm(self, works) -> list[Confirmation]:
        return [Confirmation(Answer.WRITE) for _ in works]


def work(uid: str, key: str) -> Work:
    return Work(uid, f"e2e/{key}", Kind.UPDATE, "crv_1")  # an offer names the full identifier


async def test_an_offer_of_a_hidden_resource_is_taken_but_kept_from_the_owner_once():
    owner = Counting(Inner([work("u1", "r-s15"), work("u2", "r-s1")]))  # type: ignore[arg-type]
    owner.hide.add("r-s15")

    assert [w.uid for w in await owner.take(20)] == ["u2"]
    assert [u for u, _ in owner.of("take", {"u1"})] == [["u1", "u2"]]
    owner.inner.works = [work("u1", "r-s15")]  # type: ignore[attr-defined]
    assert [w.uid for w in await owner.take(20)] == ["u1"]


async def test_a_gate_holds_the_confirm_of_its_resource_until_released():
    owner = Counting(Inner([]))  # type: ignore[arg-type]
    gate = owner.gates[("confirm", "r-s11")] = Gate()
    confirming = asyncio.create_task(owner.confirm([work("u1", "r-s11")]))
    await asyncio.wait_for(gate.reached.wait(), 1)
    assert not confirming.done() and owner.of("confirm", {"u1"}) == []

    gate.release.set()
    assert await confirming == [Confirmation(Answer.WRITE)]
    assert await owner.confirm([work("u2", "r-s1")]) == [Confirmation(Answer.WRITE)]


async def test_a_written_gate_holds_the_owner_after_a_write_answer_until_released():
    owner = Counting(Inner([]))  # type: ignore[arg-type]
    gate = owner.gates[("written", "r-s14")] = Gate()
    confirming = asyncio.create_task(owner.confirm([work("u1", "r-s14")]))
    await asyncio.wait_for(gate.reached.wait(), 1)
    assert not confirming.done()
    assert [u for u, _ in owner.of("confirm", {"u1"})] == [["u1"]]  # asked: the window is open

    gate.release.set()
    assert await confirming == [Confirmation(Answer.WRITE)]
    assert not gate.expired


async def test_a_gate_never_released_lets_the_owner_go_at_its_cap_and_says_so():
    owner = Counting(Inner([]))  # type: ignore[arg-type]
    gate = owner.gates[("confirm", "r-s11")] = Gate(cap=0.05)

    assert await owner.confirm([work("u1", "r-s11")]) == [Confirmation(Answer.WRITE)]
    assert gate.expired
    assert gate.problems() == ["not established: the owner's gate expired after 0 s"]


# #625: the owner-restart scenarios (docs/validation/510/DESIGN.md §10.2, §10.11)


class Platform:
    """A handoff client that answers at once and remembers what reached it."""

    def __init__(self, lines: list[dict]) -> None:
        self.lines, self.sent = lines, []

    async def take(self, *args, **kwargs) -> list[Work]:
        self.sent.append(("take", len(self.lines)))
        return []

    async def confirm(self, works) -> list[Confirmation]:
        self.sent.append(("confirm", len(self.lines)))
        return [Confirmation(Answer.WRITE, time.monotonic() + 60) for _ in works]

    async def working(self, works, stage=None, progress=None) -> None:
        self.sent.append(("working", len(self.lines)))

    async def done(self, works) -> list:
        self.sent.append(("done", len(self.lines)))
        return []


def printing(stop: str | None) -> tuple[Printing, Platform, list[dict]]:
    lines: list[dict] = []
    platform = Platform(lines)
    return Printing(platform, stop, lines.append), platform, lines  # type: ignore[arg-type]


async def reached(lines: list[dict]) -> None:
    for _ in range(200):
        if any(line["at"] == "gate" for line in lines):
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"no gate line in {lines}")


async def test_the_owner_wrapper_prints_a_call_before_it_is_sent_and_its_answer_after():
    owner, platform, lines = printing(None)

    await owner.done([work("u1", "r-s19")])
    await owner.confirm([work("u1", "r-s19")])

    assert platform.sent == [("done", 1), ("confirm", 3)]  # its call line was already out
    assert [(x["at"], x["op"], x["uids"]) for x in lines] == [
        ("call", "done", ["u1"]),
        ("answer", "done", ["u1"]),
        ("call", "confirm", ["u1"]),
        ("answer", "confirm", ["u1"]),
    ]
    assert lines[1]["refused"] == [] and lines[3]["answers"] == ["write"]


async def test_a_stop_before_confirm_never_sends_it_while_an_empty_take_goes_on():
    owner, platform, lines = printing("confirm")
    confirming = asyncio.create_task(owner.confirm([work("u1", "r-s19")]))
    await reached(lines)

    assert await owner.take(20) == []  # the take beside it is not held
    await asyncio.sleep(0.02)
    assert not confirming.done()
    assert [op for op, _ in platform.sent] == ["take"]
    assert [(x["at"], x["op"]) for x in lines if x["uids"]] == [("gate", "confirm")]
    confirming.cancel()


async def test_a_stop_after_a_write_answer_holds_the_owner_with_the_window_open():
    owner, platform, lines = printing("written")
    confirming = asyncio.create_task(owner.confirm([work("u1", "r-s20")]))
    await reached(lines)

    await asyncio.sleep(0.02)
    assert not confirming.done()
    assert [(x["at"], x["op"]) for x in lines] == [
        ("call", "confirm"),
        ("answer", "confirm"),
        ("gate", "written"),
    ]
    confirming.cancel()


async def test_a_stop_in_generation_waits_for_the_second_document_not_the_first():
    owner, platform, lines = printing("working")
    works = [work(f"u{n}", "r-s21") for n in range(4)]

    await owner.working(works, "generate", Progress(0, 4, "documents"))
    await owner.working(works, "generate", Progress(1, 4, "documents"))  # not held
    third = asyncio.create_task(owner.working(works, "generate", Progress(2, 4, "documents")))
    await reached(lines)

    await asyncio.sleep(0.02)
    assert not third.done()
    assert [op for op, _ in platform.sent] == ["working"] * 3  # the third was sent, then held
    assert lines[-1]["at"] == "gate" and lines[-2]["progress"]["done"] == 2
    third.cancel()


def test_a_file_index_is_read_by_another_object_and_names_who_wrote(tmp_path):
    path = tmp_path / "index.json"
    entry = per_document.Entry("e2e/r-s19", "crv_1", [3.0], "a title", None)
    open_window = Confirmation(Answer.WRITE, time.monotonic() + 60)

    assert FileIndex(path, "new").get("u1") is None
    assert FileIndex(path, "old").put("u1", entry, open_window)
    assert not FileIndex(path, "old").put("u2", entry, Confirmation(Answer.WRITE))  # no time left

    assert FileIndex(path, "new").get("u1") == entry
    stored = json.loads(path.read_text())
    assert [e["uid"] for e in stored["entries"]] == ["u1"]
    [write] = stored["writes"]  # when it landed, by the clock the owner's lines carry
    assert abs(write.pop("at") - time.time()) < 5
    assert write == {"by": "old", "op": "put", "uids": ["u1"]}


def test_a_file_stores_read_stop_prints_its_gate_and_stays_in_the_thread(tmp_path):
    """Scenarios 31 and 32: work in a thread that a cancel does not end."""
    index_lines: list[dict] = []
    wiki_lines: list[dict] = []
    index = FileIndex(tmp_path / "i.json", "old", "read", index_lines.append)
    wiki = FileWiki(tmp_path / "w.json", "old", "read", wiki_lines.append)
    for read, lines in ((index.get, index_lines), (wiki.held, wiki_lines)):
        thread = threading.Thread(target=read, args=["u1"], daemon=True)
        thread.start()
        thread.join(0.3)
        assert thread.is_alive()
        assert [(x["at"], x["op"]) for x in lines] == [("gate", "read")]


def test_a_file_indexs_writing_stop_lands_its_write_later_and_silences_the_heartbeats(
    tmp_path, monkeypatch
):
    """Scenario 35: the write is on its way while Temporal hears nothing of the process."""
    monkeypatch.setattr("tools.e2e.owner.LAND_S", 0.3)
    monkeypatch.setattr("tools.e2e.owner.unheard", heard := threading.Event())
    lines: list[dict] = []
    index = FileIndex(tmp_path / "i.json", "old", "writing", lines.append)
    entry = per_document.Entry("e2e/r-s35", "crv_1", [3.0], None, None)
    window = Confirmation(Answer.WRITE, time.monotonic() + 60)
    thread = threading.Thread(target=index.put, args=["u1", entry, window])
    thread.start()
    thread.join(0.1)
    assert thread.is_alive() and heard.is_set() and not (tmp_path / "i.json").exists()
    assert [(x["at"], x["op"], x["uids"]) for x in lines] == [("gate", "writing", ["u1"])]
    thread.join(2)
    assert [w["by"] for w in json.loads((tmp_path / "i.json").read_text())["writes"]] == ["old"]


def test_a_file_wiki_is_read_by_another_object_and_names_who_wrote(tmp_path):
    path = tmp_path / "wiki.json"
    new = {"u1": per_resource.Entry("crv_1", "one"), "u2": per_resource.Entry("crv_2", "two")}
    open_window = Confirmation(Answer.WRITE, time.monotonic() + 60)

    assert FileWiki(path, "old").publish("e2e/r-s21", new, {"full": "one\n\ntwo"}, [open_window])

    other = FileWiki(path, "new")
    assert other.held("e2e/r-s21") == new and other.held("e2e/r-s22") == {}
    assert other.pages == {("e2e/r-s21", "full"): "one\n\ntwo"}
    [write] = json.loads(path.read_text())["writes"]
    assert {k: v for k, v in write.items() if k != "at"} == {
        "by": "old",
        "op": "publish",
        "uids": ["u1", "u2"],
    }


CHILD = [
    sys.executable,
    "-c",
    "import sys, time; print(sys.stdin.readline(), flush=True); time.sleep(60)",
]


async def test_a_spawned_process_is_killed_when_its_block_raises():
    lines: list[dict] = []
    with pytest.raises(RuntimeError):
        async with spawned(CHILD, {"at": "up"}, "old", lines) as process:
            for _ in range(400):
                if lines:
                    break
                await asyncio.sleep(0.01)
            raise RuntimeError("the scenario failed")

    assert process.returncode == -9
    assert [(x["at"], x["process"]) for x in lines] == [("up", "old")]  # its stdin line, read back


async def test_a_spawned_process_is_killed_when_its_block_ends():
    async with spawned(CHILD, {}, "new", []) as process:
        pass
    assert process.returncode == -9


async def test_an_owner_that_exited_is_reported_with_its_code_without_the_wait(tmp_path):
    exits = [sys.executable, "-c", "import sys; sys.stdin.readline(); sys.exit(3)"]
    began = time.monotonic()
    async with spawned(exits, {}, "old", []) as child:
        with pytest.raises(
            ChildProcessError,
            match="the owner's process exited with code 3 before: the owner reaches its stop",
        ):
            await Driver(CONFIG, tmp_path).line(
                [], lambda x: False, "the owner reaches its stop", child=child
            )
    assert time.monotonic() - began < 30  # not the 120 s a missing line is waited for


async def test_a_line_already_printed_is_found_though_its_process_exited(tmp_path):
    exits = [sys.executable, "-c", "import sys; print(sys.stdin.readline(), flush=True)"]
    lines: list[dict] = []
    async with spawned(exits, {"at": "gate"}, "old", lines) as child:
        await child.wait()
        got = await Driver(CONFIG, tmp_path).line(
            lines, lambda x: x["at"] == "gate", "the owner reaches its stop", child=child
        )
    assert got["at"] == "gate"


def test_the_restart_scenarios_are_named_not_default():
    default: set[str] = set(DEFAULT.split(","))
    both = ["pdf", "markdown"]

    restarts = {str(n) for n in range(19, 36)}  # #625's four and #630's thirteen
    assert set(RESTARTS) == restarts and not default & restarts
    assert len(expected(default, both, False)) == 42
    assert len(expected(default | restarts, both, False)) == 42 + 17
    assert restarts <= SCENARIOS


def test_the_restart_scenarios_are_left_out_without_markdown():
    chosen = {"1", "9", "19", "20", "21", "22"}

    assert left_out(chosen, ["pdf"]) == ["19", "20", "21", "22"]
    assert left_out(chosen, ["markdown"]) == ["9"]
    assert left_out(chosen, ["pdf", "markdown"]) == []


def test_the_failure_scenarios_are_default_but_the_rerun():
    """#638: 36 to 46 give 19 results, each in its one format; 47 is named and needs 43."""
    default: set[str] = set(DEFAULT.split(","))
    failures = {str(n) for n in range(36, 47)} - {"37"}  # 37 rides on 36

    assert failures <= default and "47" not in default and "47" in SCENARIOS

    def ran(formats: list[str]) -> list[tuple[str, str]]:  # as main() does: left_out first
        chosen = failures - set(left_out(failures, formats))
        return [x for x in expected(chosen, formats, False) if x[1] != "-"]

    assert (len(ran(["pdf", "markdown"])), len(ran(["pdf"])), len(ran(["markdown"]))) == (19, 6, 13)
    assert ("37 fixed and sent again", "pdf") in ran(["pdf"])
    assert ("36 source error, first version: CORRUPT_PDF", "markdown") not in ran(["markdown"])
    rerun = failures | {"47"}
    rerun -= set(left_out(rerun, ["markdown"]))
    assert len(expected(rerun, ["markdown"], False)) == 13 + 1 + 1  # and the word control
    assert LOCAL_ONLY == {str(n) for n in range(39, 48)}  # 36 to 38 run on any instance


def test_the_scenarios_that_need_the_launchers_controls_are_left_out_without_them():
    """A deployed instance's config has no models_url and no object_store: 39 to 47 are not run,
    36 to 38 are; with both, nothing is left out."""
    chosen = set(DEFAULT.split(",")) - {"control"} | {"47"}
    local = {"models_url": "http://127.0.0.1:1", "object_store": {"endpoint": "http://127.0.0.1:2"}}
    assert without_controls(chosen, local) == []
    for missing in ("models_url", "object_store"):
        config = {k: v for k, v in local.items() if k != missing}
        assert without_controls(chosen, config) == [str(n) for n in range(39, 48)], missing
    assert without_controls({"1", "36", "38"}, {}) == []


def stalling(d: Driver, first_take_ago: float, wait_s: float = 120) -> Gate:
    """Scenario 15 in flight on `d`: its Document taken once, `first_take_ago` seconds ago."""
    d.a = Counting(None)  # type: ignore[arg-type]
    d.a.calls.append(("take", ["u15"], time.monotonic() - first_take_ago))
    d.registered = {"per-document": {"wait_s": wait_s}}
    gate = Gate()
    d.stall = (Track("d15", "markdown", "1", "", "r15", "u15", 0.0, 0.0, poll=0), gate)
    return gate


async def test_a_hold_that_would_cover_scenario_15s_second_offer_waits_for_that_take(tmp_path):
    """A held per-document owner takes removals only, so a 15-second hold begun just before the
    second offer is due made that take 14.8 s late (2026-12-20). The hold waits for it."""
    d = Driver(CONFIG, tmp_path)
    gate = stalling(d, first_take_ago=149)  # due in 1 s: wait_s 120 and the retry interval 30
    waiting = asyncio.create_task(d.owner_free(15))
    await asyncio.sleep(0.6)
    assert not waiting.done()
    gate.reached.set()
    await asyncio.wait_for(waiting, 2)


@pytest.mark.parametrize("ago", [0, 100])
async def test_a_hold_that_ends_before_the_second_offer_is_due_does_not_wait(tmp_path, ago):
    d = Driver(CONFIG, tmp_path)
    stalling(d, first_take_ago=ago)  # due in 150 and in 50 s: a 15 s hold ends well before
    await asyncio.wait_for(d.owner_free(15), 0.5)


async def test_a_hold_does_not_wait_without_scenario_15_or_after_its_second_take(tmp_path):
    d = Driver(CONFIG, tmp_path)
    await asyncio.wait_for(d.owner_free(15), 0.5)  # scenario 15 not chosen
    gate = stalling(d, first_take_ago=149)
    gate.reached.set()
    await asyncio.wait_for(d.owner_free(15), 0.5)
    d.a.calls.clear()  # submitted, not taken yet: due at least wait_s + 30 s away
    gate.reached.clear()
    await asyncio.wait_for(d.owner_free(15), 0.5)
