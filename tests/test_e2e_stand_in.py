"""#638: the launcher's model stand-in (tools.e2e.up) answers the driver's fault markers. The
launcher stays in this repo, so these tests do too."""

import base64
import threading
import time
from http.server import ThreadingHTTPServer

import httpx
import pytest

from tools.e2e import up
from tools.e2e.failures import marker, png_with


@pytest.fixture
def stand_in():
    """The launcher's model stand-in on a free port, with faults of its own."""
    handler = type("Fresh", (up.StandIn,), {"faults": up.Faults()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def vlm_request(picture: bytes, text: str = "") -> dict:
    url = "data:image/png;base64," + base64.b64encode(picture).decode()
    content = [{"type": "text", "text": text}, {"type": "image_url", "image_url": {"url": url}}]
    return {
        "response_format": {"json_schema": {"name": "standalone-picture-interpretation"}},
        "messages": [{"role": "user", "content": content}],
    }


@pytest.mark.network
def test_the_stand_in_fails_only_its_markers_service_until_healed(stand_in) -> None:
    vlm, summary = marker("vlm", "401"), marker("summary", "503")
    post = lambda body: httpx.post(f"{stand_in}/v1/chat/completions", json=body)  # noqa: E731
    assert post(vlm_request(png_with(vlm))).status_code == 401
    assert post(vlm_request(png_with(""), text=summary)).status_code == 200  # another service's
    httpx.post(f"{stand_in}/e2e/heal/{vlm}").raise_for_status()
    assert post(vlm_request(png_with(vlm))).status_code == 200
    assert httpx.get(f"{stand_in}/e2e/faults").json() == {
        vlm: {"applied": 1, "held": False, "healed": True}
    }
    assert httpx.post(f"{stand_in}/e2e/heal/not-a-marker").status_code == 404
    assert httpx.post(f"{stand_in}/e2e/faults").status_code == 404


@pytest.mark.network
def test_the_stand_in_holds_an_answer_until_released(stand_in) -> None:
    held = marker("vlm", "hold")
    answers: list[int] = []
    body = vlm_request(png_with(held))
    send = lambda: answers.append(httpx.post(f"{stand_in}/v1/x", json=body).status_code)  # noqa: E731
    sender = threading.Thread(target=send)
    sender.start()
    while not httpx.get(f"{stand_in}/e2e/faults").json().get(held, {}).get("held"):
        time.sleep(0.05)
    assert answers == []
    httpx.post(f"{stand_in}/e2e/release/{held}").raise_for_status()
    sender.join(5)
    assert answers == [200]
