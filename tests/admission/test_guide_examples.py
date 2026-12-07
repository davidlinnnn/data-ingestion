"""The document submission guide's JSON examples are what the routes return (#335): each block
marked `<!-- capture: name -->` (optionally `; omitted: key, key`) is compared with the response
tests/admission/guide_examples.py captures under that name. Ids, times and free text may be
shortened; keys, status values, null-ness and list lengths may not."""

import json
import re
from pathlib import Path
from typing import Any

import psycopg
import pytest

from tests.admission.guide_examples import capture, platform

pytestmark = pytest.mark.docker

GUIDE = Path(__file__).parents[2] / "docs/design/knowledge-platform-file-upload.md"
MARKED = re.compile(
    r"^[ \t]*<!-- capture: ([\w-]+)(?:; omitted: ([^>]*?))? -->\n[ \t]*```json\n(.*?)^[ \t]*```$",
    re.MULTILINE | re.DOTALL,
)
# Compared as values; every other leaf only by its JSON type and whether it is null.
COMPARED = {"state", "phase", "readiness", "kind", "status", "reason", "cause", "projection",
            "retryable", "needs_source_action", "initiator", "code", "domain", "held_by",
            "method", "carried_over", "counts"}  # fmt: skip
# The examples the guide shows, in its order.
SHOWN = (
    "declare", "finalize", "request-row-failed", "record", "status", "list", "delete",
    "delete-request-stalled", "status-deleting", "status-deleted", "request-failed",
    "batch-expired", "all-rejected",
)  # fmt: skip


def mismatches(shown: Any, real: Any, omitted: set[str], at: str = "") -> list[str]:
    """Where the guide's `shown` differs from the captured `real`."""
    if isinstance(shown, dict):
        if not isinstance(real, dict):
            return [f"{at}: an object in the guide, {type(real).__name__} in the response"]
        found = [f"{at}.{k}: not in the response" for k in shown if k not in real]
        found += [f"{at}.{k}: left out without `omitted`" for k in real
                  if k not in shown and k not in omitted]  # fmt: skip
        for k in shown.keys() & real.keys():
            if k in COMPARED and shown[k] != real[k]:
                found.append(f"{at}.{k}: {shown[k]!r} in the guide, {real[k]!r} in the response")
            elif k not in COMPARED:
                found += mismatches(shown[k], real[k], omitted, f"{at}.{k}")
        return found
    if isinstance(shown, list):
        if not isinstance(real, list) or len(shown) != len(real):
            return [f"{at}: {len(shown)} entries in the guide, {real!r} in the response"]
        return [m for i, (s, r) in enumerate(zip(shown, real, strict=True))
                for m in mismatches(s, r, omitted, f"{at}[{i}]")]  # fmt: skip
    if (shown is None) != (real is None) or (shown is not None and type(shown) is not type(real)):
        return [f"{at}: {shown!r} in the guide, {real!r} in the response"]
    return []


def examples(text: str) -> list[tuple[str, set[str], Any]]:
    return [
        (name, {k.strip() for k in (omitted or "").split(",") if k.strip()}, json.loads(block))
        for name, omitted, block in MARKED.findall(text)
    ]


async def test_every_example_in_the_guide_is_what_the_routes_return(dsn):
    async with (
        platform(dsn) as api,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn,
    ):
        got = await capture(api, conn)
    marked = examples(GUIDE.read_text())

    assert tuple(name for name, _, _ in marked) == SHOWN
    found = {name: mismatches(shown, got[name]["body"], omitted) for name, omitted, shown in marked}
    assert {name: m for name, m in found.items() if m} == {}


def test_a_changed_value_and_a_key_left_out_are_mismatches():
    """The comparison can fail: the negative control of the test above."""
    real = {"state": "processing", "phase": "projections", "error": None, "trace_id": "4bf9"}
    shown = {"state": "succeeded", "phase": "projections", "error": None}

    assert mismatches(shown, real, set()) == [
        ".trace_id: left out without `omitted`",
        ".state: 'succeeded' in the guide, 'processing' in the response",
    ]
    assert mismatches(shown | {"state": "processing"}, real, {"trace_id"}) == []
