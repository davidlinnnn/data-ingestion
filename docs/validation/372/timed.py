"""#372, #353's timed.py with the summary's excerpts and cap entries as kinds of their own: the
worker command with every object-store call and model send timed, for attributing the summary's
per-request time. No product code changes: it wraps S3ObjectStore and OpenAIChat in this
process only, then runs the worker command.

    .venv/bin/python docs/validation/372/timed.py OUT.json worker --queue summary --profile ...

OUT.json is rewritten every second: {"<op> <kind>": {"calls", "s"}}, kind the key's role
(receipts, responses, chunks, excerpts, sections, request-cap, other), and "send model" for the
model call itself.
"""

import json
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

from kp_canonicalization import cli
from kp_canonicalization.ports.inference import OpenAIChat
from kp_canonicalization.ports.object_store import S3ObjectStore

TOTALS: dict[str, dict[str, float]] = defaultdict(lambda: {"calls": 0, "s": 0.0})
LOCK = threading.Lock()


def kind(key: str) -> str:
    for part in ("/receipts", "/responses/", "/chunks/", "/excerpts/", "/sections.json",
                 "/request-cap/"):
        if part in key:
            return part.strip("/").removesuffix(".json")
    return "other"


def timed(name: str, original, label=kind):
    async def wrapper(self, key, *args):
        begin = time.perf_counter()
        try:
            return await original(self, key, *args)
        finally:
            with LOCK:
                row = TOTALS[f"{name} {label(key)}"]
                row["calls"] += 1
                row["s"] += time.perf_counter() - begin

    return wrapper


for op in ("put_if_absent", "put", "get", "head", "list_prefix"):
    setattr(S3ObjectStore, op, timed(op, getattr(S3ObjectStore, op)))
OpenAIChat.complete = timed("send", OpenAIChat.complete, lambda request: "model")


def dump(path: Path) -> None:
    while True:
        time.sleep(1)
        with LOCK:
            data = json.dumps(TOTALS, indent=1, sort_keys=True)
        path.with_suffix(".tmp").write_text(data)
        path.with_suffix(".tmp").replace(path)  # a reader never sees half a file


if __name__ == "__main__":
    threading.Thread(target=dump, args=(Path(sys.argv[1]),), daemon=True).start()
    sys.exit(cli.main(sys.argv[2:]))
