"""#335: the responses the document submission guide shows, from the real routes.

Starts PostgreSQL 17 with Testcontainers, serves the platform API in process
(tests/admission/guide_examples.py) and walks one Document through its life: declared, uploaded,
finalized; canonical processing reports and succeeds; `retrieval` serves it, `llm-wiki` fails
and then serves it; a new version is rejected; a second Document stalls before its first report;
the first is deleted, passes its cleanup target, and is judged. Prints every response and writes
them to responses.json next to this file, ids, times and trace ids replaced by stable
placeholders so a rerun changes nothing.

    .venv/bin/python docs/validation/335/capture.py
"""

import asyncio
import json
import re
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from testcontainers.community.postgres import PostgresContainer

sys.path.insert(0, str(Path(__file__).parents[3]))  # the test helpers build the scenario

from kp_admission import SCHEMA  # noqa: E402
from tests.admission.guide_examples import capture, platform  # noqa: E402

ID = re.compile(r"\b(req|doc|srv|crv|bat)_[0-9a-f]{8,}")
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z")
TRACE = re.compile(r'"trace_id": "[0-9a-f]{32}"')


def normalised(text: str) -> str:
    seen: dict[str, str] = {}

    def short(match: re.Match[str]) -> str:
        kind = match.group(1)
        n = sum(1 for k in seen.values() if k.startswith(kind))
        return seen.setdefault(match.group(0), f"{kind}_{n + 1}")

    text = ID.sub(short, text)
    return TRACE.sub('"trace_id": "<trace_id>"', TIME.sub("<time>", text))


async def run(dsn: str) -> dict:
    async with platform(dsn) as api, await psycopg.AsyncConnection.connect(
        dsn, autocommit=True
    ) as conn:
        return await capture(api, conn)


def main() -> int:
    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        url = container.get_connection_url()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("CREATE DATABASE capture")
        dsn = make_conninfo(url, dbname="capture")
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(SCHEMA)
        got = asyncio.run(run(dsn))
    print(json.dumps(got, indent=2, ensure_ascii=False))
    out = Path(__file__).with_name("responses.json")
    out.write_text(normalised(json.dumps(got, indent=2, ensure_ascii=False)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
