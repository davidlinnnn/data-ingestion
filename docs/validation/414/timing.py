"""#414 box 9: on the handoff (admission spec §7.4), how long after a delete call the reference
projection's query stops finding the Document, its removal is acknowledged, and Source Deletion's
judgment marks it `enforced`.

Starts PostgreSQL 17 with Testcontainers and serves the platform API with uvicorn on its own port
(PORT; the run stops before anything when the port is taken). The reference projection runs as its
process does (`Projection.run`: 4 workers, a 1-second pause after an empty pull) over
`HandoffClient` on that port, and the query app answers over ASGI for a user who may read Source
s1's and s2's Resources. N Documents of s1 are accepted and found; then, one at a time, each is
deleted. From the delete call's return, three moments are polled every 10 ms: the query no longer
finds it, its `retrieval` record is acknowledged as removed (not possibly held), and an
`enforce` run, called back to back, marks it `enforced`. The CronJob's schedule adds up to one
interval to the last in a deployment.

The negative control is a Document of Source s2, whose Knowledge Profile names `retrieval` and
`wiki`: `wiki` takes and confirms its write and then never reports. After its deletion the
reference projection removes it, so the query stops finding it, but `wiki`'s record stays possibly
held: it must stay `applied`, and an `enforce` run dated 11 minutes later must leave the gauge at
`held` 1, `silent` 0 and `reset` 0. Writes evidence.json next to this file and exits 1 when a check
fails.

    .venv/bin/python docs/validation/414/timing.py
"""

import asyncio
import json
import socket
import statistics
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import uvicorn
from prometheus_client import REGISTRY
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool
from testcontainers.community.postgres import PostgresContainer

sys.path.insert(0, str(Path(__file__).parents[3]))  # the test helpers build the fixtures

from kp_admission import SCHEMA as ADMISSION  # noqa: E402
from kp_admission import deletion, gauges, knowledge_profile  # noqa: E402
from kp_admission.api import app  # noqa: E402
from kp_admission.batches import Intake  # noqa: E402
from kp_admission.storage import FakeObjectStore  # noqa: E402
from kp_reference_projection import SCHEMA, query  # noqa: E402
from kp_reference_projection.projection import Projection  # noqa: E402
from kp_sdk.handoff_client import HandoffClient  # noqa: E402
from kp_sdk.projection import ProjectionClient  # noqa: E402
from tests.admission.authz_fake import FakeAuthorizer  # noqa: E402
from tests.admission.support import RETRIEVAL, WIKI, credential, digest  # noqa: E402
from tests.admission.test_reference_projection import (  # noqa: E402
    CREDENTIAL,
    Platform,
    delete,
    published,
)
from tests.admission.test_reference_query import USERS  # noqa: E402

PORT = 18414
N = 20
TARGET_S = 600  # `enforced` within 10 minutes (spec §11)
WIKI_CREDENTIAL = "wiki-credential"


def free(port: int) -> bool:
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


async def found(client: httpx.AsyncClient, word: str) -> bool:
    response = await client.post("/v1/entries:search", json={"query": word},
                                 headers={"authorization": "Bearer alice-token"})  # fmt: skip
    response.raise_for_status()
    return bool(response.json()["results"])


async def removed(conn, uid: str) -> bool:
    row = await (
        await conn.execute(
            "SELECT acknowledged_action = 'remove' AND NOT possibly_held FROM handoff_record"
            " WHERE projection = 'retrieval' AND document_uid = %s",
            (uid,),
        )
    ).fetchone()
    return bool(row and row[0])


async def enforced(conn, uid: str) -> bool:
    await deletion.enforce(conn, datetime.now(UTC), restore=0)
    row = await (
        await conn.execute(
            "SELECT state FROM request WHERE kind = 'delete' AND document_uid = %s", (uid,)
        )
    ).fetchone()
    return bool(row and row[0] == "enforced")


async def until(check: Callable[[], Awaitable[bool]], what: str) -> None:
    """Polls `check` every 10 ms until it is true; fails past the target time."""
    deadline = time.monotonic() + TARGET_S
    while not await check():
        if time.monotonic() > deadline:
            raise TimeoutError(f"waited {TARGET_S} s for {what}")
        await asyncio.sleep(0.01)


def summary(samples: list[float]) -> dict:
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "p50_s": round(statistics.median(ordered), 3),
        "max_s": round(ordered[-1], 3),
        "min_s": round(ordered[0], 3),
    }


async def measure(admission: str, store_url: str) -> dict:
    objects = FakeObjectStore()
    async with (
        AsyncConnectionPool(admission, kwargs={"autocommit": True}) as pool,
        AsyncConnectionPool(store_url, kwargs={"autocommit": True}) as store,
        await psycopg.AsyncConnection.connect(admission, autocommit=True) as conn,
    ):
        authorizer = FakeAuthorizer(resource_ids=("s1/hr-all", "s2/hr-all"))
        application = app(
            authorizer,
            {digest(CREDENTIAL): "retrieval", digest(WIKI_CREDENTIAL): "wiki"},
            {digest("s1"): credential("s1"), digest("s2"): credential("s2")},
            pool,
            Intake(objects),
            pipelines={digest(CREDENTIAL): RETRIEVAL, digest(WIKI_CREDENTIAL): WIKI},
        )
        source = Platform(application, objects)  # its object store holds the content
        server = uvicorn.Server(
            uvicorn.Config(application, host="127.0.0.1", port=PORT, log_level="warning")
        )
        serving = asyncio.create_task(server.serve())

        async def listening() -> bool:
            return server.started

        await until(listening, "the api to start")
        base = f"http://127.0.0.1:{PORT}"
        await knowledge_profile.set_profile(
            conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
        )
        await knowledge_profile.set_profile(
            conn, tenant_id="t1", source_id="s2", projections=["retrieval", "wiki"]
        )
        stop = asyncio.Event()
        async with (
            HandoffClient(base, CREDENTIAL, "retrieval") as handoff,
            httpx.AsyncClient(
                base_url=base, headers={"authorization": "Bearer wiki-credential"}
            ) as wiki,
        ):
            puller = asyncio.create_task(Projection(handoff, store).run(stop, 4, 1.0))
            query_sdk = ProjectionClient(base, CREDENTIAL)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(query.app(query_sdk, store, USERS)),
                base_url="http://query",
            ) as client:
                ids = [f"D{i}" for i in range(N)]
                uids = {}
                for document_id in ids:
                    uid, _, _ = await published(conn, source, document_id, [f"w{document_id} x"])
                    uids[document_id] = uid
                control, _, _ = await published(conn, source, "C", ["wcontrol x"], source_id="s2")
                offers = (await wiki.post("/handoff/v1/offers", json={"limit": 10})).json()
                [token] = [o["token"] for o in offers["offers"] if o["document_uid"] == control]
                confirmed = await wiki.post("/handoff/v1/confirmations", json={"tokens": [token]})
                assert confirmed.json()["answers"][0]["answer"] == "write"
                for word in [f"w{d}" for d in ids] + ["wcontrol"]:
                    await until(lambda w=word: found(client, w), f"{word} to be found")

                gone, acknowledged, judged = [], [], []
                for document_id in ids:
                    uid = uids[document_id]
                    await delete(conn, document_id)
                    started = time.monotonic()
                    seen = {}
                    while len(seen) < 3:  # each moment stamped when its check returns
                        if "gone" not in seen and not await found(client, f"w{document_id}"):
                            seen["gone"] = time.monotonic() - started
                        if "removed" not in seen and await removed(conn, uid):
                            seen["removed"] = time.monotonic() - started
                        if "removed" in seen and "enforced" not in seen:
                            if await enforced(conn, uid):
                                seen["enforced"] = time.monotonic() - started
                        if time.monotonic() - started > TARGET_S:
                            break
                        await asyncio.sleep(0.01)
                    gone.append(seen.get("gone", float("inf")))
                    acknowledged.append(seen.get("removed", float("inf")))
                    judged.append(seen.get("enforced", float("inf")))

                await deletion.delete(conn, tenant_id="t1", source_id="s2", document_id="C",
                                      trace_id="control")  # fmt: skip
                await until(lambda: removed(conn, control), "retrieval to remove the control")
                retrieval_removed = not await found(client, "wcontrol")
                # judged as an `enforce` run 11 minutes later would: past the 10-minute target
                await deletion.enforce(conn, datetime.now(UTC) + timedelta(minutes=11), restore=0)
                await gauges.observe(conn)
                gauge = {
                    r: REGISTRY.get_sample_value("kp_admission_deletions_unenforced", {"reason": r})
                    for r in ("held", "silent", "reset")
                }
                [(control_state,)] = await (
                    await conn.execute(
                        "SELECT state FROM request WHERE kind = 'delete' AND document_uid = %s",
                        (control,),
                    )
                ).fetchall()
            stop.set()
            await puller
            await query_sdk.aclose()
        server.should_exit = True
        await serving
    return {
        "delete_to_not_found": summary(gone),
        "delete_to_removal_acknowledged": summary(acknowledged),
        "delete_to_enforced_runs_back_to_back": summary(judged),
        "control": {
            "retrieval_removed": retrieval_removed,
            "state": control_state,
            "gauge_11_minutes_later": gauge,
        },
    }


def within(reading: dict) -> bool:
    return 0 <= reading["min_s"] <= reading["max_s"] <= TARGET_S


def main() -> int:
    if not free(PORT):
        print(f"port {PORT} is taken: stop what holds it, or change PORT", file=sys.stderr)
        return 2
    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        url = container.get_connection_url()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("CREATE DATABASE admission")
            conn.execute("CREATE DATABASE projection")
        admission = make_conninfo(url, dbname="admission")
        store = make_conninfo(url, dbname="projection")
        with psycopg.connect(admission, autocommit=True) as conn:
            conn.execute(ADMISSION)
        with psycopg.connect(store, autocommit=True) as conn:
            conn.execute(SCHEMA)
        readings = asyncio.run(measure(admission, store))
    control = readings["control"]
    checks = {
        "not found within the target": within(readings["delete_to_not_found"]),
        "removal acknowledged within the target": within(
            readings["delete_to_removal_acknowledged"]
        ),
        "enforced within the target": within(readings["delete_to_enforced_runs_back_to_back"]),
        "the control is removed by retrieval": control["retrieval_removed"],
        "the control stays applied": control["state"] == "applied",
        "the control counts held, not silent or reset": control["gauge_11_minutes_later"]
        == {"held": 1.0, "silent": 0.0, "reset": 0.0},
    }
    date = datetime.now(UTC).date().isoformat()
    evidence = {"date_utc": date, "readings": readings, "checks": checks}
    (Path(__file__).parent / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
