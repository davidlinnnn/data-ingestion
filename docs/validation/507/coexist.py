"""#507: an api of this image and one of the image before it (#504's) on one database after
migration 0007 (a rolling update, a rollback), each reading and writing what the other left:

    .venv/bin/python docs/validation/507/coexist.py --old DIR [--schema FILE]

`--old` is a tree unpacked with `git archive <commit> src tests`, such as `origin/dev` before
#507. The script starts one PostgreSQL 17 (Testcontainers) with the schema in `--schema` (this
tree's `schema.sql`, the schema after 0007, by default), then runs five steps, each a process of
its own tree, its real `kp_admission.api.app()` in process over httpx's ASGI transport:

1. new, `write`: the projection `rag` (`max_failed_reports` 1) takes Documents C and D, which
   marks both offers. C's offer is moved past its due time and the next take stores its silent
   stop; the scan settles request C `failed`. D's offer stays open.
2. new, `read`; 3. earlier, `read`; 4. new, `read`; 5. earlier, `read`: the Source reads both
   requests and both Documents' status; `rag` takes, reports every offer `failed` over HTTP and
   reads its summary. Before step 3, D's open offer is moved past its due time, so the earlier
   image is the first to see its silent stop, not stored yet.

After each step every record's retry interval is set as passed, a stand-in for minutes going by.
A read step checks every status (200), every value against EXPECTED (the README's table) and its
number of calls; it prints FAILED for any difference. Exit 1 when a step has a FAILED line.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve()
NEW = HERE.parents[3]


def tree() -> Path:
    return Path(os.environ.get("COEXIST_TREE", NEW)).resolve()


async def write(dsn: str) -> None:
    import psycopg

    from kp_admission import handoff, knowledge_profile, scan
    from kp_admission.requests import record_outcome
    from tests.admission.support import RAG, candidate, document, request

    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        await knowledge_profile.set_profile(conn, tenant_id="t1", source_id="s1", projections=["rag"])
        for document_id in ("C", "D"):
            uid, srv = await document(conn, document_id)
            request_id, _ = await request(conn, uid, srv)
            assert await record_outcome(
                conn, request_id, "succeeded", None, None, candidate(uid, request_id)
            )
            now = datetime.now(UTC)
            [offer] = await handoff.take(conn, RAG, 10, now)
            print(f"write {document_id}: {request_id} rag offered: {offer.document_uid == uid}")
        await conn.execute(
            "UPDATE handoff_record SET offer_due = %s - interval '1 s' FROM document d"
            " WHERE d.document_uid = handoff_record.document_uid AND d.document_id = 'C'",
            (now,),
        )
        print(f"write C: the next take offers {len(await handoff.take(conn, RAG, 10, now))}")
        await scan.run(conn, now)
        print("write C: the scan ran")


# What each image shows and does on the rows the steps before it left (README's table): each
# request's state and reason, each Document's `rag` row state and reason, what `rag` is offered,
# and its summary's `stopped`.
EXPECTED = {
    2: {"C": ("failed", "PROJECTION_RETRIES_EXHAUSTED"), "D": ("processing", None),
        "C rag": ("failed", "PROGRESS_STALLED"), "D rag": ("waiting", None),
        "rag offered": 0, "rag stopped": 1, "calls": 6},
    # The earlier image ends D's silent offer as an expiry, not a stop, and retries it 30 s on.
    3: {"C": ("failed", "PROJECTION_RETRIES_EXHAUSTED"), "D": ("processing", None),
        "C rag": ("failed", "PROGRESS_STALLED"), "D rag": ("waiting", "PROGRESS_STALLED"),
        "rag offered": 0, "rag stopped": 1, "calls": 6},
    # D flipped back to waiting; this image's take marks its offer again and `failed` stops it.
    4: {"C": ("failed", "PROJECTION_RETRIES_EXHAUSTED"), "D": ("processing", None),
        "C rag": ("failed", "PROGRESS_STALLED"), "D rag": ("waiting", "PROGRESS_STALLED"),
        "rag offered": 1, "rag stopped": 2, "calls": 7},
    5: {"C": ("failed", "PROJECTION_RETRIES_EXHAUSTED"), "D": ("failed", "PROJECTION_RETRIES_EXHAUSTED"),
        "C rag": ("failed", "PROGRESS_STALLED"), "D rag": ("failed", "UNREADABLE"),
        "rag offered": 0, "rag stopped": 2, "calls": 6},
}  # fmt: skip


async def read(dsn: str, number: str) -> int:
    """The Source reads both requests and Documents; `rag` takes, reports what it is offered
    `failed` and reads its summary. Every call must answer 200, every value must be
    EXPECTED[number]'s, and the step must make EXPECTED[number]["calls"] calls."""
    import httpx
    from psycopg_pool import AsyncConnectionPool

    from kp_admission.api import app
    from kp_admission.registration import Pipeline
    from tests.admission.authz_fake import FakeAuthorizer
    from tests.admission.support import INTAKE, credential, digest

    want = EXPECTED[int(number)]
    values = {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60}
    rag = Pipeline(pipeline_id="kp-rag", track="rag", max_failed_reports=1, **values)
    pipelines = {digest("rag"): rag}
    failed = calls = 0

    def check(what: str, got, expected) -> None:
        nonlocal failed
        failed += got != expected
        print(f"  {'ok' if got == expected else 'FAILED'} {what}: {got!r}"
              + ("" if got == expected else f", expected {expected!r}"))  # fmt: skip

    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(FakeAuthorizer(), {}, {digest("s1"): credential("s1")}, pool, INTAKE,
                          pipelines=pipelines)  # fmt: skip

        def client(token: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.ASGITransport(application),
                                     base_url="http://api",
                                     headers={"authorization": f"Bearer {token}"})  # fmt: skip

        async def call(http, method: str, path: str, body=None) -> dict:
            nonlocal calls
            calls += 1
            r = await http.request(method, path, json=body)
            check(f"{method} {path.split('/')[2] if path.startswith('/v1') else path}",
                  r.status_code, 200)  # fmt: skip
            return r.json() if r.status_code == 200 else {}

        async with pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT d.document_id, r.request_id FROM request r JOIN document d USING"
                " (document_uid) ORDER BY d.document_id"
            )
            requests = await cursor.fetchall()
        async with client("s1") as source:
            for document_id, request_id in requests:
                shown = await call(source, "GET", f"/v1/requests/{request_id}")
                error = shown.get("error") and shown["error"]["reason"]
                check(f"request {document_id}", (shown.get("state"), error), want[document_id])
                [row] = shown.get("projections") or [{}]
                error = row.get("error") and row["error"]["reason"]
                check(f"{document_id} rag row", (row.get("state"), error), want[f"{document_id} rag"])
                await call(source, "GET", f"/v1/documents/{document_id}/status")
        for track in ("rag",):
            async with client(track) as http:
                offers = (await call(http, "POST", "/handoff/v1/offers", {"limit": 10})).get(
                    "offers", []
                )
                check(f"{track} offered", len(offers), want[f"{track} offered"])
                if offers:
                    error = {"domain": track, "reason": "UNREADABLE", "message": "x",
                             "retryable": True}  # fmt: skip
                    items = [{"token": o["token"], "outcome": "failed", "error": error}
                             for o in offers]  # fmt: skip
                    reported = await call(http, "POST", "/handoff/v1/reports", {"items": items})
                    results = [r["result"] for r in reported.get("results", [])]
                    check(f"{track} reported failed", results, ["taken"] * len(offers))
                summary = await call(http, "GET", "/handoff/v1/summary")
                check(f"{track} summary stopped", summary.get("stopped"), want[f"{track} stopped"])
    check("calls", calls, want["calls"])
    return failed


def step(name: str, image: str, number: int, root: Path, dsn: str) -> int:
    """One step in its tree's process; a step that raises prints its exception's line only (a
    traceback names local paths)."""
    print(f"step {number} {name} on the {image} image", flush=True)
    env = os.environ | {"COEXIST_TREE": str(root), "PYTHONPATH": f"{root}:{root / 'src'}"}
    run = subprocess.run([sys.executable, str(HERE), name, dsn, str(number)], env=env, cwd=root,
                         stdout=None, stderr=subprocess.PIPE, text=True)  # fmt: skip
    raised = [line for line in run.stderr.splitlines() if re.match(r"[A-Za-z_][\w.]*: \S", line)]
    if run.returncode and raised:
        print(f"  FAILED {raised[-1]}", flush=True)
    return run.returncode


def main() -> int:
    if sys.argv[1] in ("write", "read"):
        sys.path[:0] = [str(tree()), str(tree() / "src")]
        coroutine = write(sys.argv[2]) if sys.argv[1] == "write" else read(*sys.argv[2:4])
        return 1 if asyncio.run(coroutine) else 0
    old = Path(sys.argv[sys.argv.index("--old") + 1]).resolve()
    schema = NEW / "src/kp_admission/schema.sql"
    if "--schema" in sys.argv:
        schema = Path(sys.argv[sys.argv.index("--schema") + 1]).resolve()
    import psycopg
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer("postgres:17.10-alpine", driver=None) as container:
        dsn = container.get_connection_url()
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(schema.read_text())
        print(f"schema: {'--schema' if '--schema' in sys.argv else 'this tree'}'s schema.sql")
        results = []
        for number, (name, image) in enumerate((("write", "new"), ("read", "new"),
                ("read", "earlier"), ("read", "new"), ("read", "earlier")), 1):  # fmt: skip
            results.append(step(name, image, number, NEW if image == "new" else old, dsn))
            # Past every retry interval, a stand-in for minutes going by: the next take offers
            # all a projection is owed. Before step 3, D's open offer also passes its due time.
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute("UPDATE handoff_record SET next_offer_at = now() - interval '1 s'")
                if number == 2:
                    conn.execute("UPDATE handoff_record SET offer_due = now() - interval '1 s'"
                                 " WHERE offer_state IS NOT NULL")  # fmt: skip
    print(json.dumps({"steps_failed": sum(r != 0 for r in results)}))
    return 1 if any(results) else 0


if __name__ == "__main__":
    sys.exit(main())
