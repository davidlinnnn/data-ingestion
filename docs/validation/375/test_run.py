"""run.py's plant rotation, its cache and ledger, and its cap stop, without a model.

    PYTHONPATH=. .venv/bin/python -m pytest docs/validation/375/test_run.py
"""

import asyncio
import json

import pytest
import run

from kp_canonicalization.ports.inference import Completion


def test_tiers_rotate_their_own_types_and_number_needs_a_digit():
    assert [run.kind("severe", k, "a 3% gain") for k in range(3)] == ["fabrication", "reversal", "fabrication"]
    assert [run.kind("moderate", k, "a 3% gain") for k in range(2)] == ["number", "causation"]
    assert run.kind("moderate", 0, "a gain") == "causation"


class Chat:
    def __init__(self):
        self.sent = 0

    async def complete(self, request):
        self.sent += 1
        body = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 100, "completion_tokens": 7}}
        return Completion("{}", None, "m", None, body["usage"], json.dumps(body).encode())


def model(tmp_path, monkeypatch) -> tuple[run.Model, Chat]:
    monkeypatch.setattr(run, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(run, "CACHE", tmp_path / "cache")
    m = run.Model("itemX", None)
    m.chat = Chat()
    return m, m.chat


def test_a_rerun_reuses_stored_answers_in_order_and_the_ledger_counts_only_sends(tmp_path, monkeypatch):
    request = {"messages": [{"role": "user", "content": "x" * 26}]}
    m, chat = model(tmp_path, monkeypatch)
    for _ in range(2):  # the same request twice: two sends, two answers kept
        asyncio.run(m.post("d", "chunk", "verify", request))
    again, chat2 = model(tmp_path, monkeypatch)
    for _ in range(3):  # a rerun gets both back, and sends only the third
        asyncio.run(again.post("d", "chunk", "verify", request))
    assert (chat.sent, chat2.sent) == (2, 1)
    assert run.spent("itemX") == 3 * 107
    assert [c.get("cached", False) for c in again.calls] == [True, True, False]


def test_no_send_once_the_ledger_would_pass_the_cap(tmp_path, monkeypatch):
    m, chat = model(tmp_path, monkeypatch)
    monkeypatch.setattr(run, "CAP", 107)
    asyncio.run(m.post("d", "chunk", "verify", {"messages": [{"role": "user", "content": "a"}]}))
    with pytest.raises(SystemExit, match="stop"):
        asyncio.run(m.post("d", "chunk", "verify", {"messages": [{"role": "user", "content": "b"}]}))
    assert chat.sent == 1
