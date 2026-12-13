"""What `HandoffClient` sends (#413, admission spec §7.4): the request bodies the owner interface
does not show, read off a recording transport. Its behaviour against the real api is
tests/test_handoff.py's."""

import asyncio
import copy
import json
import logging
import pickle
import time

import httpx
import pytest
from temporalio.converter import DataConverter

from kp_sdk import PlatformError
from kp_sdk.handoff import Answer, Confirmation, Declared, Handoff, Kind, Summary, Work
from kp_sdk.handoff_client import HandoffClient
from kp_sdk.transport import Transport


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


IS_ONE: type[Handoff] = HandoffClient  # the client implements the owner interface


def client(recording: Recording) -> HandoffClient:
    return HandoffClient(
        "http://api", "credential", "wiki", transport=httpx.MockTransport(recording)
    )


def works(n: int) -> list[Work]:
    return [Work(f"d{i}", "r1", Kind.UPDATE, "crv_1", f"token-{i}") for i in range(n)]


async def test_failed_and_skipped_send_the_error_block_filled_from_the_owners_reason():
    recording = Recording()
    async with client(recording) as sdk:
        await sdk.failed(works(1), "UNREADABLE")
        await sdk.skipped(works(1), "EMPTY", "source")
        await sdk.done(works(1))
        [failed, skipped, done] = [body["items"][0] for _, body in recording.sent]  # type: ignore[index]
        assert failed == {
            "token": "token-0",
            "outcome": "failed",
            "error": {
                "domain": "wiki",
                "reason": "UNREADABLE",
                "message": "UNREADABLE",
                "retryable": True,
            },
        }
        assert skipped["error"] == {
            "domain": "wiki",
            "reason": "EMPTY",
            "message": "EMPTY",
            "retryable": False,
            "metadata": {"cause": "source"},
        }
        assert done == {"token": "token-0", "outcome": "done"}


async def test_take_sends_removals_only_only_when_asked_and_an_earlier_apis_400_is_raised():
    """#476: without `removals_only` the body is the one an earlier api takes; with it, the field
    is sent, and that api's 400 for the field it does not know is raised, not read as empty."""
    empty = httpx.Response(200, json={"offers": []})
    recording = Recording({"/handoff/v1/offers": empty})
    async with client(recording) as sdk:
        await sdk.take(5)
        await sdk.take(5, removals_only=False)
        await sdk.take(5, removals_only=True)
    assert [body for _, body in recording.sent] == [
        {"limit": 5},
        {"limit": 5},
        {"limit": 5, "removals_only": True},
    ]

    unknown = {
        "error": {
            "code": 400,
            "status": "INVALID_ARGUMENT",
            "message": "body.removals_only: Extra inputs are not permitted",
            "details": [{"reason": "INVALID_ARGUMENT", "domain": "admission.knowledge-platform"}],
        }
    }
    earlier = Recording({"/handoff/v1/offers": httpx.Response(400, json=unknown)})
    async with client(earlier) as sdk:
        with pytest.raises(PlatformError) as refused:
            await sdk.take(5, removals_only=True)
    assert (refused.value.status, refused.value.reason) == (400, "INVALID_ARGUMENT")
    assert len(earlier.sent) == 1  # not sent again


async def test_an_empty_list_sends_nothing_and_a_long_one_goes_in_calls_of_a_thousand():
    recording = Recording()
    async with client(recording) as sdk:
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

    async with HandoffClient(
        "http://api", "c", "wiki", transport=httpx.MockTransport(refuse_second)
    ) as sdk:
        [refused] = await sdk.done(two)
        assert (refused.work, refused.reason) == (two[1], "UNCONFIRMED")


def answering(*answers: dict, delay: float = 0) -> httpx.MockTransport:
    """Answers each confirmation call with `answers` in turn, one per token, after `delay`."""

    async def confirm(request: httpx.Request) -> httpx.Response:
        tokens = json.loads(request.content)["tokens"]
        await asyncio.sleep(delay)
        listed = [answers[i % len(answers)] for i in range(len(tokens))]
        return httpx.Response(200, json={"answers": listed})

    return httpx.MockTransport(confirm)


async def test_time_left_counts_from_the_first_sending_of_each_part():
    write = {"answer": "write", "write_within_s": 2}
    async with HandoffClient(
        "http://api", "c", "wiki", transport=answering(write, delay=0.5)
    ) as sdk:
        confirmations = await sdk.confirm(works(1001))  # two calls of half a second each
        first, second = confirmations[0].time_left(), confirmations[1000].time_left()
        assert 0.8 <= first <= 1.0 and 1.3 <= second <= 1.5
        time.sleep(0.2)
        assert confirmations[0].time_left() <= first - 0.2


async def test_time_left_counts_from_the_attempt_that_got_the_answer():
    calls = 0

    async def lost_then_answered(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:  # a slow first attempt, then a 503 the client repeats at once
            await asyncio.sleep(0.5)
            return httpx.Response(503, headers={"retry-after": "0"})
        listed = [{"answer": "write", "write_within_s": 2}]
        return httpx.Response(200, json={"answers": listed})

    transport = httpx.MockTransport(lost_then_answered)
    async with HandoffClient("http://api", "c", "wiki", transport=transport) as sdk:
        [write] = await sdk.confirm(works(1))
    assert calls == 2 and 1.8 <= write.time_left() <= 2


async def test_a_confirmation_compares_by_its_answer_and_cannot_leave_its_process():
    write = {"answer": "write", "write_within_s": 2}
    async with HandoffClient("http://api", "c", "wiki", transport=answering(write)) as sdk:
        [first] = await sdk.confirm(works(1))
        [second] = await sdk.confirm(works(1))
    assert first == second == Confirmation(Answer.WRITE)
    for leave in (pickle.dumps, copy.deepcopy):
        with pytest.raises(TypeError, match="stays in the activity that confirmed"):
            leave(first)
    with pytest.raises(TypeError):  # nor as an activity's argument or result
        DataConverter.default.payload_converter.to_payloads([first])


async def test_the_client_closes_both_its_connections_on_leaving_its_block():
    async with client(Recording()) as sdk:
        pass
    assert sdk._http.http.is_closed and sdk._api.http.is_closed


async def test_a_write_with_no_time_left_reaches_the_owner_as_discard():
    answers = [{"answer": "write", "write_within_s": 0}, {"answer": "done"}, {"answer": "discard"}]
    async with HandoffClient("http://api", "c", "wiki", transport=answering(*answers)) as sdk:
        confirmations = await sdk.confirm(works(3))
        assert [c.answer for c in confirmations] == [Answer.DISCARD, Answer.DONE, Answer.DISCARD]
        assert [c.time_left() for c in confirmations] == [0, 0, 0]


async def test_an_answer_the_interface_does_not_know_raises():
    async with HandoffClient(
        "http://api", "c", "wiki", transport=answering({"answer": "maybe"})
    ) as sdk:
        with pytest.raises(ValueError, match="maybe"):
            await sdk.confirm(works(1))


async def test_a_bare_409_on_a_handoff_call_is_an_error_not_a_position():
    async def bare(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"position": 7})

    async with HandoffClient("http://api", "c", "wiki", transport=httpx.MockTransport(bare)) as sdk:
        with pytest.raises(PlatformError) as refused:
            await sdk.done(works(1))
        assert (refused.value.status, refused.value.reason) == (409, "UNKNOWN")


async def test_a_summary_without_redo_pending_is_an_error_not_a_zero():
    """An api older than the client (#433) never computed the count a changeover waits for."""
    summary = {
        "owed": {"removal": 0, "update": 0, "redo": 0, "bulk": 0},
        "raising": 0,
        "reset_pending": 0,
        "redo_count": 0,
        "declarations": {"reset": 0, "redo": 1},
        "registration": {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60},
    }
    recording = Recording({"/handoff/v1/summary": httpx.Response(200, json=summary)})
    async with client(recording) as sdk:
        with pytest.raises(RuntimeError, match="redo_pending.*older than this client"):
            await sdk.get_summary()


async def test_a_summary_without_stopped_reads_0_and_one_with_it_its_count():
    """#479: an api older than the client has no stopped record, so 0 is the count."""
    summary = {
        "owed": {"removal": 0, "update": 0, "redo": 0, "bulk": 0},
        "raising": 0, "reset_pending": 0, "redo_pending": 0, "redo_count": 0,
        "declarations": {"reset": 0, "redo": 0},
        "registration": {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60},
    }  # fmt: skip
    newer = summary | {"stopped": 3}
    for body, count in ((summary, 0), (newer, 3)):
        recording = Recording({"/handoff/v1/summary": httpx.Response(200, json=body)})
        async with client(recording) as sdk:
            assert (await sdk.get_summary()).stopped == count


async def test_the_declarations_and_the_summary_speak_the_spec_shapes():
    stale = {
        "error": {
            "code": 409,
            "status": "ABORTED",
            "message": "reset 3 is applied already",
            "details": [{"reason": "DECLARATION_STALE"}],
        }
    }
    summary = {
        "owed": {"removal": 1, "update": 2, "redo": 0, "bulk": 3},
        "raising": 4,
        "reset_pending": 5,
        "redo_pending": 8,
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
    async with client(recording) as sdk:
        assert await sdk.declare_redo(2) == Declared(applied=True, records=7)
        with pytest.raises(PlatformError) as refused:
            await sdk.declare_reset(1)
        assert (refused.value.status, refused.value.reason) == (409, "DECLARATION_STALE")
        assert await sdk.get_summary() == Summary(
            owed={"removal": 1, "update": 2, "redo": 0, "bulk": 3},
            raising=4,
            reset_pending=5,
            redo_pending=8,
            redo_count=6,
            declarations={"reset": 3, "redo": 1},
            registration={"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60},
        )
        assert recording.sent == [
            ("/handoff/v1/redos", {"number": 2}),
            ("/handoff/v1/resets", {"number": 1}),
            ("/handoff/v1/summary", None),
        ]


async def test_take_logs_each_offers_correlation_ids_and_the_takes_trace_id(caplog):
    """#584: what an owner's log joins the platform's on, with no code of the owner's; never
    the token."""
    offers = [
        {"token": "secret-token", "document_uid": "doc_1", "resource_id": "r1", "action": "write",
         "kind": "update", "source_revision_id": "srv_1", "canonical_revision_id": "crv_1"},
        {"token": "secret-token", "document_uid": "doc_2", "resource_id": "r1", "action": "remove",
         "kind": "removal", "source_revision_id": None, "canonical_revision_id": None},
    ]  # fmt: skip
    answer = httpx.Response(200, json={"offers": offers}, headers={"x-trace-id": "t1"})
    async with client(Recording({"/handoff/v1/offers": answer})) as sdk:
        with caplog.at_level(logging.INFO, logger="kp_sdk"):
            await sdk.take(2)

    assert [r.getMessage() for r in caplog.records if r.name.startswith("kp_sdk")] == [
        "offer taken: trace_id=t1 document_uid=doc_1 resource_id=r1 kind=update"
        " source_revision_id=srv_1 canonical_revision_id=crv_1",
        "offer taken: trace_id=t1 document_uid=doc_2 resource_id=r1 kind=removal"
        " source_revision_id=None canonical_revision_id=None",
    ]
    own = [r.getMessage() for r in caplog.records if r.name.startswith("kp_sdk")]
    assert not any("secret" in m for m in own)


@pytest.mark.parametrize("status", [502, 503, 504])
async def test_a_proxys_502_503_or_504_is_sent_again(status):
    """#584: a proxy's own answer, without the platform's X-Trace-Id, counts as lost."""
    answers = [httpx.Response(status), httpx.Response(200, json={"offers": []})]
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    http = Transport(
        "http://api", "c", transport=httpx.MockTransport(lambda _: answers.pop(0)), sleep=sleep
    )
    response = await http.send("POST", "/handoff/v1/offers", json={"limit": 1})
    await http.aclose()
    assert (response.status_code, slept) == (200, [2])
