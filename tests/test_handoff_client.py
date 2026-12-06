"""What `HandoffClient` sends (#413, admission spec §7.4): the request bodies the owner interface
does not show, read off a recording transport. Its behaviour against the real api is
tests/test_handoff.py's."""

import asyncio
import json

import httpx
import pytest

from kp_sdk import PlatformError
from kp_sdk.handoff import Answer, Declared, Handoff, Kind, Summary, Work
from kp_sdk.handoff_client import HandoffClient


class Recording:
    """Answers each call from `answers` by path and keeps every request's path and body."""

    def __init__(self, answers: dict[str, httpx.Response] | None = None, delay: float = 0) -> None:
        self.answers, self.delay = answers or {}, delay
        self.sent: list[tuple[str, dict | None]] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        self.sent.append((request.url.path, body))
        await asyncio.sleep(self.delay)
        if body and request.url.path == "/handoff/v1/reports":
            return httpx.Response(200, json={"results": [{"result": "taken"}] * len(body["items"])})
        return self.answers[request.url.path]


def client(recording: Recording) -> Handoff:  # the client is one
    return HandoffClient(
        "http://api", "credential", "wiki", transport=httpx.MockTransport(recording)
    )


def works(n: int) -> list[Work]:
    return [Work(f"d{i}", "r1", Kind.UPDATE, "crv_1", f"token-{i}") for i in range(n)]


async def test_failed_and_skipped_send_the_error_block_filled_from_the_owners_reason():
    recording = Recording()
    sdk = client(recording)
    await sdk.failed(works(1), "UNREADABLE")
    await sdk.skipped(works(1), "EMPTY", "source")
    await sdk.done(works(1))
    [failed, skipped, done] = [body["items"][0] for _, body in recording.sent]  # type: ignore[index]
    assert failed == {
        "token": "token-0",
        "outcome": "failed",
        "error": {"domain": "wiki", "reason": "UNREADABLE", "message": "UNREADABLE",
                  "retryable": True},
    }  # fmt: skip
    assert skipped["error"] == {
        "domain": "wiki",
        "reason": "EMPTY",
        "message": "EMPTY",
        "retryable": False,
        "metadata": {"cause": "source"},
    }
    assert done == {"token": "token-0", "outcome": "done"}


async def test_an_empty_list_sends_nothing_and_a_long_one_goes_in_calls_of_a_thousand():
    recording = Recording()
    sdk = client(recording)
    assert await sdk.done([]) == [] and await sdk.failed([], "BOOM") == []
    assert await sdk.skipped([], "EMPTY", "source") == [] and await sdk.confirm([]) == []
    await sdk.working([])
    assert recording.sent == []

    assert await sdk.done(works(2500)) == []
    sizes = [len(body["items"]) for _, body in recording.sent]  # type: ignore[index]
    assert sizes == [1000, 1000, 500]


async def test_a_refused_item_is_returned_with_its_work_and_reason():
    two = works(2)

    async def refuse_second(request: httpx.Request) -> httpx.Response:
        results = [{"result": "taken"}, {"result": "refused", "reason": "UNCONFIRMED"}]
        return httpx.Response(200, json={"results": results})

    sdk = HandoffClient("http://api", "c", "wiki", transport=httpx.MockTransport(refuse_second))
    [refused] = await sdk.done(two)
    assert (refused.work, refused.reason) == (two[1], "UNCONFIRMED")


async def test_write_within_counts_from_the_sending_of_the_confirmation():
    answers = [{"answer": "write", "write_within_s": 2}, {"answer": "discard"}]
    confirmations = httpx.Response(200, json={"answers": answers})
    recording = Recording({"/handoff/v1/confirmations": confirmations}, delay=0.5)
    write, discard = await client(recording).confirm(works(2))
    assert (write, discard) == (Answer.WRITE, Answer.DISCARD)
    assert 1.0 <= write.write_within <= 1.5 and discard.write_within == 0
    assert recording.sent == [("/handoff/v1/confirmations", {"tokens": ["token-0", "token-1"]})]


async def test_the_declarations_and_the_summary_speak_the_spec_shapes():
    stale = {"error": {"code": 409, "status": "ABORTED", "message": "reset 3 is applied already",
                       "details": [{"reason": "DECLARATION_STALE"}]}}  # fmt: skip
    summary = {
        "owed": {"removal": 1, "update": 2, "redo": 0, "bulk": 3},
        "raising": 4,
        "reset_pending": 5,
        "redo_count": 6,
        "declarations": {"reset": 3, "redo": 1},
        "registration": {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60},
    }
    recording = Recording(
        {
            "/handoff/v1/redos": httpx.Response(200, json={"applied": True, "records": 7}),
            "/handoff/v1/resets": httpx.Response(409, json=stale),
            "/handoff/v1/summary": httpx.Response(200, json=summary),
        }
    )
    sdk = client(recording)
    assert await sdk.declare_redo(2) == Declared(applied=True, records=7)
    with pytest.raises(PlatformError) as refused:
        await sdk.declare_reset(1)
    assert (refused.value.status, refused.value.reason) == (409, "DECLARATION_STALE")
    assert await sdk.get_summary() == Summary(
        owed={"removal": 1, "update": 2, "redo": 0, "bulk": 3},
        raising=4,
        reset_pending=5,
        redo_count=6,
        declarations={"reset": 3, "redo": 1},
        configured={"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60},
    )
    assert recording.sent == [
        ("/handoff/v1/redos", {"number": 2}),
        ("/handoff/v1/resets", {"number": 1}),
        ("/handoff/v1/summary", None),
    ]
