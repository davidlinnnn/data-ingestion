"""Run by scripts/check-sdk-wheel inside an environment that holds the kp-sdk wheel and its
declared dependencies only (#473): one take, confirm and report against FakePlatform, and one
HandoffClient.take over httpx, so the installed httpx is used too."""

import asyncio
import importlib.util
import platform

import httpx

import kp_sdk
from kp_sdk.fake_platform import FakePlatform
from kp_sdk.handoff import Answer
from kp_sdk.handoff_client import HandoffClient


async def main() -> None:
    assert "site-packages" in kp_sdk.__file__, f"kp_sdk loaded from {kp_sdk.__file__}"
    for name in ("kp_admission", "kp_canonicalization", "kp_reference_projection"):
        assert importlib.util.find_spec(name) is None, f"{name} is importable"

    fake = FakePlatform(wait=60)
    fake.publish("d1", "r1", "crv-1", b"content")
    [work] = await fake.take()
    [confirmation] = await fake.confirm([work])
    assert confirmation.answer is Answer.WRITE, confirmation
    assert await fake.done([work]) == []
    assert fake.status("d1", "r1").state == "done"

    paths = []

    def answer(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json={"offers": []})

    transport = httpx.MockTransport(answer)
    async with HandoffClient("http://api", "secret", "wiki", transport=transport) as client:
        assert await client.take() == []
    assert paths == ["/handoff/v1/offers"], paths
    print(f"kp-sdk smoke passed: Python {platform.python_version()}, httpx {httpx.__version__}")


asyncio.run(main())
