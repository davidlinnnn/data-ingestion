"""#281's four measurements for the reference projection, on this machine:

    PYTHONPATH=. uv run python docs/validation/281/measure.py [--smoke]

PostgreSQL 17.10 in Docker (the test suite's image) holds the admission database, made from
`kp_admission`'s schema with its own transaction timeouts, and the projection's database. The
platform's api serves on a local port from its own thread and event loop. The content reads,
whose objects are not written here, answer from generated Markdown in front of the api. The
projection runs with the CLI's defaults: 4 workers and 1 narrowing worker, 5 attempts per call,
a 30 s retry, a 60 s heartbeat.

1. Load: Documents accepted at the PROD burst rate (50 a minute) for ten minutes, each with
   about 100 KB of Markdown. Each write is timed from its registration to its confirmation taken
   (the span of kp_projection_write_seconds; it includes the content read). The reader's lag is
   the platform's lag at the consumer's cursor, sampled every second.
2. Views: the load's own Build, of real Documents, repaired once; then synthetic Builds of
   1,000, 10,000 and 50,000 entries, each repaired twice: first over an empty mirror, then over a
   populated one. A synthetic entry's uid has no Document row, so the readiness recompute after
   its install is cheaper than a real one. The capture's hold (no report window open) and
   each page are timed by the projection; the replacement transaction (`serving._install`) by
   the api.

Writes evidence.json (evidence-smoke.json for --smoke) next to this file and checks each value
as a range with a lower bound."""

import argparse
import asyncio
import json
import random
import re
import socket
import statistics
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import uvicorn
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool
from testcontainers.community.postgres import PostgresContainer

from kp_admission import SCHEMA, feed, serving
from kp_admission.api import app
from kp_reference_projection import SCHEMA as STORE_SCHEMA
from kp_reference_projection.projection import Projection
from kp_sdk.projection import ProjectionClient
from tests.admission.authz_fake import FakeAuthorizer
from tests.admission.support import INTAKE
from tests.admission.test_reference_projection import PIPELINES
from tests.admission.test_serving import accepted, profile
from tests.admission.test_status import credential, digest, document

HERE = Path(__file__).parent
CONTENT = re.compile(r"/read/v1/documents/(?P<uid>[^/]+)/revisions/(?P<crv>[^/]+)")
WORDS = [f"w{n}" for n in range(5000)]
installs: list[float] = []  # the api's replacement transactions, in seconds


def markdown(size: int, rng: random.Random) -> list[str]:
    """Blocks of about `size` bytes of words, so the store's search index has real work."""
    blocks, total = [], 0
    while total < size:
        block = " ".join(rng.choices(WORDS, k=300))
        blocks.append(block)
        total += len(block)
    return blocks


def with_contents(application, contents: dict[str, list[str]]):
    async def asgi(scope, receive, send):
        found = scope["type"] == "http" and CONTENT.fullmatch(scope["path"])
        if found and found["crv"] in contents:
            blocks = [
                {"ref": f"#/texts/{i}", "kind": "text", "markdown": md}
                for i, md in enumerate(contents[found["crv"]])
            ]
            body = json.dumps({"canonical_revision_id": found["crv"], "blocks": blocks}).encode()
            headers = [(b"content-type", b"application/json")]
            await send({"type": "http.response.start", "status": 200, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return
        await application(scope, receive, send)

    return asgi


def timed_install():
    real = serving._install

    async def install(*args, **kwargs):
        started = time.monotonic()
        try:
            return await real(*args, **kwargs)
        finally:
            installs.append(time.monotonic() - started)

    serving._install = install


def serve_api(dsn: str, port: int, contents, ready: threading.Event, stop: threading.Event):
    async def main() -> None:
        async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
            application = app(
                FakeAuthorizer(),
                {digest("retrieval"): "retrieval"},
                {digest("s1"): credential("s1")},
                pool,
                INTAKE,
                pipelines={digest("retrieval"): PIPELINES["retrieval"]},
            )
            config = uvicorn.Config(
                with_contents(application, contents), port=port, log_config=None
            )
            server = uvicorn.Server(config)
            task = asyncio.create_task(server.serve())
            while not server.started:
                await asyncio.sleep(0.05)
            ready.set()
            while not stop.is_set():
                await asyncio.sleep(0.2)
            server.should_exit = True
            await task

    asyncio.run(main())


class Client(ProjectionClient):
    """Times each repair view page call."""

    pages: list[dict]

    async def repair_page(self, build_id, view_id, page, body):
        started = time.monotonic()
        answer = await super().repair_page(build_id, view_id, page, body)
        self.pages.append(
            {"at": started, "s": time.monotonic() - started, "bytes": len(json.dumps(body))}
        )
        return answer


class Timed(Projection):
    """Times each write, registration to confirmation."""

    writes: list[float]

    async def _write(self, *args, **kwargs):
        started = time.monotonic()
        written = await super()._write(*args, **kwargs)
        if written:
            self.writes.append(time.monotonic() - started)
        return written


def spread(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "min": ordered[0],
        "p50": statistics.median(ordered),
        "p99": ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))],
        "max": ordered[-1],
    }


async def load(conn, dsn, store_dsn, url, contents, documents: int, per_minute: float, size: int):
    rng = random.Random(281)
    sdk = Client(url, "retrieval", "retrieval")
    sdk.pages = []
    async with AsyncConnectionPool(store_dsn, kwargs={"autocommit": True}, max_size=8) as store:
        projection = Timed(sdk, store, "b1")
        projection.writes = []
        stop = asyncio.Event()
        await profile(conn, "retrieval")
        running = asyncio.create_task(projection.run(stop, 4, 1, 60))
        while not await (await conn.execute("SELECT 1 FROM build WHERE state = 'serving'")).fetchone():
            await asyncio.sleep(0.2)
        lags: list[float] = []

        async def sample() -> None:
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as sampler:
                while not stop.is_set():
                    row = await (
                        await sampler.execute("SELECT position FROM consumer_cursor")
                    ).fetchone()
                    if row:
                        lags.append(await feed.lag_s(sampler, row[0]))
                    await asyncio.sleep(1)

        sampling = asyncio.create_task(sample())
        started = time.monotonic()
        for i in range(documents):
            uid, srv = await document(conn, f"D{i}")
            crv = f"crv_d{i}"
            contents[crv] = markdown(size, rng)
            await accepted(conn, uid, srv, crv)
            await asyncio.sleep(max(0.0, started + (i + 1) * 60 / per_minute - time.monotonic()))
        for _ in range(600):
            async with store.connection() as projection_conn:
                [(stored,)] = await (
                    await projection_conn.execute(
                        "SELECT count(*) FROM entry WHERE markdown IS NOT NULL"
                    )
                ).fetchall()
            if stored == documents:
                break
            await asyncio.sleep(1)
        drained = time.monotonic() - started
        stop.set()
        await asyncio.gather(running, sampling)
        async with store.connection() as projection_conn:
            [(entries, markdown_bytes, relation_bytes)] = await (
                await projection_conn.execute(
                    "SELECT count(*), coalesce(sum(octet_length(markdown)), 0),"
                    " pg_total_relation_size('entry') FROM entry WHERE markdown IS NOT NULL"
                )
            ).fetchall()
    await sdk.aclose()
    return {
        "documents": documents,
        "per_minute": per_minute,
        "markdown_bytes_each": size,
        "stored": entries,
        "drained_s": drained,
        "write_seconds": spread(projection.writes),
        "lag_seconds": spread(lags),
        "build": {"entries": entries, "markdown_bytes": markdown_bytes, "entry_bytes": relation_bytes},
    }


async def views(store_dsn, url, sizes: list[int]):
    results = []
    sdk = Client(url, "retrieval", "retrieval", timeout=120)
    async with AsyncConnectionPool(store_dsn, kwargs={"autocommit": True}) as store:
        for size in [None, *sizes]:  # None: the load's own Build, of real Documents
            build_id = f"v{size}" if size else "b1"
            projection = Projection(sdk, store, "b1")
            if size is None:
                runs = {}
                for run in ("real_documents",):
                    sdk.pages, before = [], len(installs)
                    started = time.monotonic()
                    view = await projection.repair(build_id)
                    runs[run] = _run(view, started, sdk.pages, installs[before:])
                    print(build_id, run, json.dumps(runs[run]), flush=True)
                results.append({"entries": "load"} | runs)
                continue
            await sdk.report_build(build_id, {"state": "building"})
            async with store.connection() as conn:
                await conn.execute(
                    "INSERT INTO build (build_id, start_position) SELECT %s, cursor FROM reader",
                    (build_id,),
                )
                await conn.execute(
                    "INSERT INTO entry (build_id, document_uid, resource_id, source_id,"
                    " source_revision_id, canonical_revision_id, markdown, fact_version,"
                    " issued_at, reported) SELECT %s, 'doc_syn_' || g, 's1/hr-all', 's1',"
                    " 'srv_syn_' || g, 'crv_syn_' || g, 'x', nextval('fact_version'), now(),"
                    " true FROM generate_series(1, %s) g",
                    (build_id, size),
                )
            runs = {}
            for run in ("empty_mirror", "populated_mirror"):
                sdk.pages, before = [], len(installs)
                started = time.monotonic()
                view = await projection.repair(build_id)
                runs[run] = _run(view, started, sdk.pages, installs[before:])
                print(build_id, run, json.dumps(runs[run]), flush=True)
            results.append({"entries": size} | runs)
    await sdk.aclose()
    return results


def _run(view, started: float, pages: list[dict], installed: list[float]) -> dict:
    return {
        "view": view,
        "capture_s": pages[0]["at"] - started,
        "transfer_s": time.monotonic() - started,
        "pages": len(pages),
        "bytes": sum(p["bytes"] for p in pages),
        "last_page_s": pages[-1]["s"],
        "install_transaction_s": installed[-1] if installed else None,
    }


def check(evidence: dict) -> None:
    writes, lag = evidence["load"]["write_seconds"], evidence["load"]["lag_seconds"]
    assert evidence["load"]["stored"] == evidence["load"]["documents"]
    assert 0 < writes["min"] <= writes["max"] <= 600  # run_timeout_s caps a run
    assert 0 <= lag["min"] <= lag["max"]
    expected = {"load": ["real_documents"]} | {
        size: ["empty_mirror", "populated_mirror"] for size in evidence["sizes"]
    }
    rows = {row["entries"]: row for row in evidence["views"]}
    assert rows.keys() == expected.keys()
    for size, runs in expected.items():
        for run in runs:  # a view that did not install is a finding: it fails here
            measured = rows[size][run]
            assert measured["view"] == "installed", (size, run)
            assert 0 < measured["capture_s"] <= measured["transfer_s"]
            assert 0 < measured["install_transaction_s"] <= measured["last_page_s"]


async def main(smoke: bool) -> None:
    documents, per_minute = (20, 600.0) if smoke else (500, 50.0)
    sizes = [100, 1000] if smoke else [1000, 10000, 50000]
    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        server = container.get_connection_url()
        with psycopg.connect(server, autocommit=True) as admin:
            admin.execute("CREATE DATABASE admission")
            admin.execute("CREATE DATABASE projection")
        dsn, store_dsn = (make_conninfo(server, dbname=n) for n in ("admission", "projection"))
        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute(SCHEMA)  # with its transaction_timeout and idle timeout
        with psycopg.connect(store_dsn, autocommit=True) as c:
            c.execute(STORE_SCHEMA)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        timed_install()
        contents: dict[str, list[str]] = {}
        ready, stop = threading.Event(), threading.Event()
        api = threading.Thread(target=serve_api, args=(dsn, port, contents, ready, stop))
        api.start()
        ready.wait(30)
        url = f"http://127.0.0.1:{port}"
        try:
            async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
                measured = await load(conn, dsn, store_dsn, url, contents, documents, per_minute, 100_000)
            print("load", json.dumps(measured), flush=True)
            viewed = await views(store_dsn, url, sizes)
        finally:
            stop.set()
            api.join(30)
    evidence = {
        "measured_at": datetime.now(UTC).isoformat(),
        "environment": {
            "machine": "Mac, Docker Desktop",
            "postgres": "17.10-alpine",
            "python": sys.version.split()[0],
        },
        "load": measured,
        "sizes": sizes,
        "views": viewed,
    }
    name = "evidence-smoke.json" if smoke else "evidence.json"
    (HERE / name).write_text(json.dumps(evidence, indent=2) + "\n")
    check(evidence)
    print("written", HERE / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    asyncio.run(main(parser.parse_args().smoke))
