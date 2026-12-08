"""#465: what continue-as-new carries for `max_waiting` - 1 waiting Documents, by key form.

    .venv/bin/python docs/validation/465/carried_size.py

The input of `GenerateWiki`'s next run, encoded by temporalio's default payload converter as the
workflow encodes it: 499 waiting Documents (the most a run with `max_waiting` 500 carries), each
with a real token's length (221 characters), the platform's identifiers (`doc_` and 32 hex
digits) and a `resource_id` of `resources.resource_id("km", key)` with a key of 200 characters,
the API's limit. The JSON converter writes a non-ASCII character as `\\uXXXX` (6 bytes) and one
outside the Basic Multilingual Plane as a surrogate pair (12 bytes). Prints the bytes per key
form and checks them against Temporal's blob-size warning (512 KiB) and limit (2 MiB)."""

import sys
import uuid
from pathlib import Path

from temporalio.converter import DataConverter

sys.path.insert(0, str(Path(__file__).parents[3]))

from examples.per_resource import Batching, Taken, WikiRun  # noqa: E402
from kp_admission.resources import resource_id  # noqa: E402
from kp_sdk.handoff import Kind, Work  # noqa: E402

WAITING, TOKEN, KEY = 499, 221, 200
WARN, LIMIT = 512 * 1024, 2 * 1024 * 1024
KEYS = {"ascii": "k", "cjk": "知", "astral": "𠀀"}


def carried(key: str) -> int:
    def ident() -> str:
        return f"doc_{uuid.uuid4().hex}"

    waiting = [
        Taken(Work(ident(), resource_id("km", key), Kind.UPDATE, ident(), "t" * TOKEN), 0.0)
        for _ in range(WAITING)
    ]
    payloads = DataConverter.default.payload_converter.to_payloads([WikiRun(Batching(), waiting=waiting)])
    return sum(len(p.data) for p in payloads)


if __name__ == "__main__":
    sizes = {form: carried(char * KEY) for form, char in KEYS.items()}
    for form, size in sizes.items():
        print(f"{form:7} {size:>9,} bytes  {size / 1024:7.1f} KiB  over 512 KiB: {size > WARN}")
    assert sizes["ascii"] < WARN < sizes["cjk"] < sizes["astral"] < LIMIT, sizes
