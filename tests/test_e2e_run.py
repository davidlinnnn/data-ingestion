"""#579: the end-to-end driver's queries outlive one lost connection, as the SDK's calls do."""

import httpx
import pytest

from tools.e2e.run import Driver, Track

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
