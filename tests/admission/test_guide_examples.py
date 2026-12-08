"""The document submission guide's JSON examples are what the routes return (#335): each block
marked `<!-- capture: name -->` (optionally `; omitted: key, key`, top-level keys the example
leaves out) is compared with the response tests/admission/guide_examples.py captures under that
name. Every value must be the response's, except a placeholder: a string holding `…`, an RFC
3339 time or a 32-hex trace id stands for any string. Every other `json` block in §5 is marked
`<!-- request body -->`."""

import json
import re
from pathlib import Path
from typing import Any

import psycopg
import pytest

from tests.admission.guide_examples import TIME, capture, normalised, platform

ROOT = Path(__file__).parents[2]
GUIDE = ROOT / "docs/design/knowledge-platform-file-upload.md"
RESPONSES = ROOT / "docs/validation/335/responses.json"
MARKED = re.compile(
    r"^[ \t]*<!-- capture: ([\w-]+)(?:; omitted: ([^>]*?))? -->\n[ \t]*```json\n(.*?)^[ \t]*```$",
    re.MULTILINE | re.DOTALL,
)
HEX32 = re.compile(r"[0-9a-f]{32}")
MARKER = re.compile(r"\s*<!-- (capture: .*|request body) -->")
# The examples the guide shows, in its order, with the HTTP status its text gives each.
SHOWN = {
    "declare": 201, "finalize": 202, "request-row-failed": 200, "request-row-taken": 200,
    "record": 200, "status": 200,
    "list": 200, "delete": 202, "status-deleting": 200, "status-deleted": 200,
    "delete-request-stalled": 200, "read-not-ready": 404, "batch-expired": 409, "all-rejected": 422,
    "invalid-item": 422,
}  # fmt: skip


def placeholder(value: Any) -> bool:
    return isinstance(value, str) and bool(
        "…" in value or TIME.fullmatch(value) or HEX32.fullmatch(value)
    )


def mismatches(
    shown: Any, real: Any, omitted: frozenset[str] = frozenset(), at: str = ""
) -> list[str]:
    """Where the guide's `shown` differs from the captured `real`; `omitted` names top-level keys
    `shown` leaves out."""
    if isinstance(shown, dict):
        if not isinstance(real, dict):
            return [f"{at}: an object in the guide, {real!r} in the response"]
        found = [f"{at}.{k}: not in the response" for k in shown if k not in real]
        found += [f"{at}.{k}: left out without `omitted`" for k in real
                  if k not in shown and k not in omitted]  # fmt: skip
        found += [f"{at}.{k}: `omitted` but not left out" for k in sorted(omitted)
                  if k in shown or k not in real]  # fmt: skip
        for k in (k for k in shown if k in real):
            found += mismatches(shown[k], real[k], frozenset(), f"{at}.{k}")
        return found
    if isinstance(shown, list):
        if not isinstance(real, list) or len(shown) != len(real):
            return [f"{at}: {len(shown)} entries in the guide, {real!r} in the response"]
        return [m for i, (s, r) in enumerate(zip(shown, real, strict=True))
                for m in mismatches(s, r, frozenset(), f"{at}[{i}]")]  # fmt: skip
    if placeholder(shown) and isinstance(real, str):
        return []
    if shown != real or type(shown) is not type(real):
        return [f"{at}: {shown!r} in the guide, {real!r} in the response"]
    return []


def examples(text: str) -> list[tuple[str, frozenset[str], Any]]:
    return [
        (name, frozenset(k.strip() for k in (omitted or "").split(",") if k.strip()),
         json.loads(block))
        for name, omitted, block in MARKED.findall(text)
    ]  # fmt: skip


def unmarked(text: str) -> list[int]:
    """The line numbers of §5's `json` blocks with neither marker on the line before."""
    lines = text.splitlines()
    start = next(n for n, line in enumerate(lines) if line.startswith("## 5."))
    end = next(n for n, line in enumerate(lines) if line.startswith("## 6."))
    return [n + 1 for n in range(start, end)
            if lines[n].strip() == "```json"
            and not MARKER.fullmatch(lines[n - 1])]  # fmt: skip


@pytest.mark.docker
async def test_every_example_in_the_guide_is_what_the_routes_return(dsn):
    async with (
        platform(dsn) as api,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn,
    ):
        got = await capture(api, conn)
    text = GUIDE.read_text()
    marked = examples(text)

    assert normalised(json.dumps(got, indent=2, ensure_ascii=False)) + "\n" == RESPONSES.read_text()
    assert unmarked(text) == []
    assert [name for name, _, _ in marked] == list(SHOWN)
    assert {name: got[name]["status"] for name in SHOWN} == SHOWN
    found = {name: mismatches(shown, got[name]["body"], omitted) for name, omitted, shown in marked}
    assert {name: m for name, m in found.items() if m} == {}


def test_each_kind_of_difference_is_a_mismatch():
    """The comparison can fail: the negative control of the test above."""
    real = {"state": "processing", "source_version": "2", "trace_id": "4bf9" * 8, "error": None}
    shown = {"state": "succeeded", "source_version": "3", "error": None}

    assert mismatches(shown, real) == [
        ".trace_id: left out without `omitted`",
        ".state: 'succeeded' in the guide, 'processing' in the response",
        ".source_version: '3' in the guide, '2' in the response",
    ]
    stale = frozenset({"trace_id", "batch_id"})
    assert mismatches(shown | {"state": "processing", "source_version": "2"}, real, stale) == [
        ".batch_id: `omitted` but not left out"
    ]
    assert mismatches(real | {"trace_id": "0af7" * 8, "source_version": "…"}, real) == []
    assert unmarked("## 5. x\n\n```json\n{}\n```\n## 6. y\n") == [3]
