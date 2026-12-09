"""#335: the responses the Source API document (docs/api/source-api.md) shows, from the real routes.

Starts PostgreSQL 17 with Testcontainers, serves the platform API in process
(tests/admission/guide_examples.py) and walks one Document through its life: declared, uploaded,
finalized; canonical processing reports and succeeds; `retrieval` serves it, `llm-wiki` takes
it, fails and then serves it; a new version is rejected; a second Document stalls before its
first report, and its content is not ready to read; the first is deleted, passes its cleanup target, and is judged. Prints every
response and writes them to responses.json next to this file, ids, times and trace ids replaced
by stable placeholders so a rerun changes nothing.

    .venv/bin/python docs/validation/335/capture.py
"""

import asyncio
import json
import sys
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo
from testcontainers.community.postgres import PostgresContainer

sys.path.insert(0, str(Path(__file__).parents[3]))  # the test helpers build the scenario

from kp_admission import SCHEMA  # noqa: E402
from tests.admission.guide_examples import capture, normalised, platform  # noqa: E402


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
