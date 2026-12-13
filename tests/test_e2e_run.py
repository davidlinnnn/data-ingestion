"""#579: the end-to-end driver's queries outlive one lost connection, as the SDK's calls do.
#588: its owner wrappers find a Resource by its key in an offer's full identifier."""

import asyncio

import httpx
import pytest

from kp_sdk.handoff import Answer, Confirmation, Kind, Work
from tools.e2e.run import Counting, Driver, Gate, Track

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
