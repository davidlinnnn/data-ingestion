"""The projection's reads at their HTTP seam: what each call sends, which answers it repeats and
what it returns or raises. tests/admission/test_reference_query.py runs `readable` against the
real api."""

import hashlib
import json

import httpx
import pytest

from kp_sdk import PlatformError
from kp_sdk.projection import ProjectionClient


def client(*answers: httpx.Response) -> tuple[ProjectionClient, list[httpx.Request]]:
    sent: list[httpx.Request] = []
    queue = list(answers)

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return queue.pop(0)

    async def no_wait(_: float) -> None:
        pass

    sdk = ProjectionClient(
        "http://api", "secret", transport=httpx.MockTransport(handle), sleep=no_wait
    )
    return sdk, sent


def error(status: int, reason: str) -> httpx.Response:
    body = {
        "error": {"code": status, "status": "X", "message": "m", "details": [{"reason": reason}]}
    }
    return httpx.Response(status, json=body)


def served(body: bytes, created_at: str = "2026-11-20T08:00:00Z") -> dict[str, str]:
    """The headers of a content read (spec §5.9)."""
    return {
        "content-length": str(len(body)),
        "x-content-sha256": hashlib.sha256(body).hexdigest(),
        "x-source-revision-created-at": created_at,
    }


async def test_a_lost_answer_or_a_5xx_is_sent_again():
    sdk, sent = client(
        httpx.Response(503, headers={"retry-after": "1"}),
        httpx.Response(500),
        httpx.Response(200, content=b"{}", headers=served(b"{}")),
    )

    assert (await sdk.content("d/1", "crv_1")).body == b"{}"

    assert [r.url.raw_path for r in sent] == [b"/read/v1/documents/d%2F1/revisions/crv_1"] * 3
    assert sent[0].headers["authorization"] == "Bearer secret"


async def test_a_refusal_raises_its_reason():
    sdk, _ = client(error(404, "REVISION_NOT_FOUND"), httpx.Response(404, text="no"))

    with pytest.raises(PlatformError) as refused:
        await sdk.content("doc_1", "crv_1")
    assert (refused.value.status, refused.value.reason) == (404, "REVISION_NOT_FOUND")
    with pytest.raises(PlatformError):  # a 404 without an error body still raises
        await sdk.content("doc_1", "crv_1")


async def test_content_calls_pass_opaque_strings_unparsed():
    sdk, sent = client(
        httpx.Response(200, content=b"{}", headers=served(b"{}")),
        httpx.Response(200, content=b"png", headers=served(b"png")),
    )

    assert (await sdk.content("doc_1", "crv_1")).body == b"{}"
    assert (await sdk.artifact("doc_1", "crv_1", "items/fig 1.png")).body == b"png"

    assert [str(r.url) for r in sent] == [
        "http://api/read/v1/documents/doc_1/revisions/crv_1",
        "http://api/read/v1/documents/doc_1/revisions/crv_1/artifacts/items%2Ffig%201.png",
    ]


async def test_a_retry_waits_the_retry_after_else_doubles_and_gives_up_after_the_attempts():
    """The rules the owner guide §6.2 states: a 429 or 5xx waits its Retry-After when it gives
    seconds, else 2 s doubled at each attempt; so does a lost connection; the last answer is
    raised."""
    waits: list[float] = []

    async def wait(seconds: float) -> None:
        waits.append(seconds)

    answers = [
        httpx.Response(503),
        httpx.Response(429, headers={"retry-after": "7"}),
        httpx.Response(503, headers={"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}),
        httpx.ConnectError("refused"),
        httpx.Response(500),
        error(503, "UNAVAILABLE"),
    ]

    def handle(request: httpx.Request) -> httpx.Response:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    sdk = ProjectionClient(
        "http://api",
        "secret",
        attempts=6,
        transport=httpx.MockTransport(handle),
        sleep=wait,
    )
    with pytest.raises(PlatformError) as refused:
        await sdk.content("doc_1", "crv_1")

    assert waits == [2, 7, 8, 16, 32]
    assert (refused.value.status, refused.value.reason) == (503, "UNAVAILABLE")

    answers[:] = [httpx.ConnectError("refused")] * 6
    with pytest.raises(PlatformError) as unreachable:
        await sdk.content("doc_1", "crv_1")
    assert (unreachable.value.status, unreachable.value.reason) == (0, "UNREACHABLE")


async def test_a_4xx_is_raised_at_once_and_readable_lists_again_once_from_the_first_page():
    sdk, sent = client(
        error(409, "CONFLICT"),
        httpx.Response(
            200, json={"decision_id": "d1", "resource_ids": ["r1"], "next_cursor": "p2"}
        ),
        error(503, "AUTHZ_UNAVAILABLE"),
        httpx.Response(
            200, json={"decision_id": "d2", "resource_ids": ["r1"], "next_cursor": "p2"}
        ),
        httpx.Response(200, json={"decision_id": "d3", "resource_ids": ["r2"]}),
        error(503, "AUTHZ_UNAVAILABLE"),
        error(503, "AUTHZ_UNAVAILABLE"),
    )

    with pytest.raises(PlatformError, match="CONFLICT"):
        await sdk.content("doc_1", "crv_1")
    assert len(sent) == 1

    assert await sdk.readable("alice") == ["r1", "r2"]
    assert [json.loads(r.content).get("cursor") for r in sent[1:]] == [None, "p2", None, "p2"]
    with pytest.raises(PlatformError, match="AUTHZ_UNAVAILABLE"):
        await sdk.readable("alice")
    assert len(sent) == 7


async def test_readable_restarts_after_no_answer():
    answers: list = [
        httpx.ReadTimeout("slow"),
        httpx.Response(200, json={"decision_id": "d1", "resource_ids": ["r1"]}),
    ]
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    sdk = ProjectionClient("http://api", "secret", transport=httpx.MockTransport(handle))

    assert await sdk.readable("alice") == ["r1"]
    assert [r.url.path for r in sent] == ["/authz/v1/list_resources"] * 2
    assert sent[0].extensions["timeout"]["read"] == 1.0


async def test_content_missing_is_raised_after_one_request_and_other_503s_are_still_repeated():
    """Storage lost the object (spec §5.9): nothing repairs it, so its Retry-After of an hour is
    not slept out. Other 503s, and one without a JSON body, are sent again."""
    missing = error(503, "CONTENT_MISSING")
    missing.headers["retry-after"] = "3600"
    sdk, sent = client(
        missing,
        error(503, "STORAGE_UNAVAILABLE"),
        httpx.Response(503, text="no"),
        httpx.Response(200, content=b"{}", headers=served(b"{}")),
    )

    with pytest.raises(PlatformError) as refused:
        await sdk.content("doc_1", "crv_1")
    assert (refused.value.status, refused.value.reason, len(sent)) == (503, "CONTENT_MISSING", 1)
    assert (await sdk.content("doc_1", "crv_1")).body == b"{}"
    assert len(sent) == 4


async def test_a_short_content_is_read_again_and_a_wrong_sha256_is_content_missing():
    """The reader checks the recorded size and SHA-256 the headers carry (spec §5.9) and gets
    the Source Revision's time."""
    body = b'{"blocks": []}'
    sdk, sent = client(
        httpx.Response(200, content=body[:5], headers=served(body)),
        httpx.Response(200, content=body, headers=served(body, "2026-11-19T10:00:00Z")),
        httpx.Response(200, content=b"png", headers=served(b"png") | served(b"gif")),
        httpx.Response(200, content=b"png"),
    )

    read = await sdk.content("doc_1", "crv_1")
    assert (read.body, read.source_revision_created_at) == (body, "2026-11-19T10:00:00Z")
    assert read.sha256 == hashlib.sha256(body).hexdigest()
    assert len(sent) == 2
    for message in ("SHA-256 differs", "headers missing"):
        with pytest.raises(PlatformError) as refused:
            await sdk.artifact("doc_1", "crv_1", "items/fig.png")
        assert (refused.value.status, refused.value.reason) == (503, "CONTENT_MISSING")
        assert refused.value.message == message
