"""#479: an api of this image and one of the image before it on one database after migration 0006
(a rolling update, a rollback), each reading and writing what the other left:

    .venv/bin/python docs/validation/479/coexist.py --old DIR [--schema FILE]

`--old` is a tree unpacked with `git archive <commit> src tests`, such as `origin/dev` before
#479. The script starts one PostgreSQL 17 (Testcontainers) with the schema in `--schema` (this
tree's `schema.sql`, the schema after 0006, by default), then runs four steps, each a process of
its own tree, its real `kp_admission.api.app()` in process over httpx's ASGI transport:

1. new, `write`: Document A's request settles `failed` when the projection `rag`
   (`max_failed_reports` 1) reports it failed once; Document B's waits, its `rag` row stopped
   and its `wiki` row waiting. Then every record's retry interval is set as passed, as minutes
   later, so an earlier image's take offers what it holds owed.
2. old, `read`: the Source reads both requests and both Documents' status; `rag`, registered
   without the new key (the earlier image refuses it), takes, reports what it is offered
   `failed` and reads its summary.
3. new, `read`: the same calls.
4. old, `read` again, after step 3.

Each step prints one line per call and FAILED for a `500` or any status but the one expected,
and the reason a Source is shown for each request. Exit 1 when a step has a FAILED line.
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

    from kp_admission import handoff, knowledge_profile, status
    from kp_admission.requests import record_outcome
    from tests.admission.support import RAG, candidate, document, request

    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        for document_id, projections in (("A", ["rag"]), ("B", ["rag", "wiki"])):
            await knowledge_profile.set_profile(
                conn, tenant_id="t1", source_id="s1", projections=projections
            )
            uid, srv = await document(conn, document_id)
            request_id, _ = await request(conn, uid, srv)
            assert await record_outcome(
                conn, request_id, "succeeded", None, None, candidate(uid, request_id)
            )
            now = datetime.now(UTC)
            [offer] = await handoff.take(conn, RAG, 10, now)
            error = handoff.ErrorBlock(domain="rag", reason="UNREADABLE", message="x", retryable=True)
            item = handoff.ReportItem(token=offer.token, outcome="failed", error=error)
            [result], recompute = await handoff.report(conn, RAG, [item], now)
            await status.refresh(conn, recompute)
            print(f"write {document_id}: {request_id} rag reported failed: {result.result}")
        # Past the retry interval, as minutes later: an earlier image's take offers what is owed.
        await conn.execute("UPDATE handoff_record SET next_offer_at = now() - interval '1 s'")


async def read(dsn: str) -> int:
    import httpx
    from psycopg_pool import AsyncConnectionPool

    from kp_admission.api import app
    from kp_admission.registration import Pipeline
    from tests.admission.authz_fake import FakeAuthorizer
    from tests.admission.support import INTAKE, credential, digest

    values = {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60}
    pipelines = {
        digest(track): Pipeline(pipeline_id=f"kp-{track}", track=track, **values)
        for track in ("rag", "wiki")
    }
    failed = 0
    async with AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool:
        application = app(FakeAuthorizer(), {}, {digest("s1"): credential("s1")}, pool, INTAKE,
                          pipelines=pipelines)  # fmt: skip

        def client(token: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.ASGITransport(application),
                                     base_url="http://api",
                                     headers={"authorization": f"Bearer {token}"})  # fmt: skip

        async def call(http, method: str, path: str, body=None):
            nonlocal failed
            r = await http.request(method, path, json=body)
            ok = r.status_code == 200
            failed += not ok
            print(f"  {'ok' if ok else 'FAILED'} {method} {path}: {r.status_code}")
            return r.json() if ok else None

        async with pool.connection() as conn:
            cursor = await conn.execute(
                "SELECT d.document_id, r.request_id FROM request r JOIN document d USING"
                " (document_uid) ORDER BY d.document_id"
            )
            requests = await cursor.fetchall()
        async with client("s1") as source, client("rag") as rag:
            for document_id, request_id in requests:
                shown = await call(source, "GET", f"/v1/requests/{request_id}")
                if shown:
                    error = shown["error"] and shown["error"]["reason"]
                    rows = [(p["projection"], p["state"]) for p in shown["projections"]]
                    print(f"    {document_id}: {shown['state']}, error {error}, rows {rows}")
                await call(source, "GET", f"/v1/documents/{document_id}/status")
            taken = await call(rag, "POST", "/handoff/v1/offers", {"limit": 10})
            offers = (taken or {}).get("offers", [])
            print(f"    rag offered {len(offers)}")
            if offers:
                error = {"domain": "rag", "reason": "UNREADABLE", "message": "x", "retryable": True}
                items = [{"token": o["token"], "outcome": "failed", "error": error} for o in offers]
                reported = await call(rag, "POST", "/handoff/v1/reports", {"items": items})
                print(f"    reported failed: {[r['result'] for r in (reported or {}).get('results', [])]}")
            summary = await call(rag, "GET", "/handoff/v1/summary")
            if summary:
                print(f"    summary owed {summary['owed']}, stopped {summary.get('stopped', '-')}")
    return failed


def step(name: str, label: str, root: Path, dsn: str) -> int:
    """One step in its tree's process; a step that raises prints its exception's line only (a
    traceback names local paths)."""
    print(f"step {name} on the {label} image", flush=True)
    env = os.environ | {"COEXIST_TREE": str(root), "PYTHONPATH": f"{root}:{root / 'src'}"}
    run = subprocess.run([sys.executable, str(HERE), name, dsn], env=env, cwd=root, stdout=None,
                         stderr=subprocess.PIPE, text=True)  # fmt: skip
    raised = [line for line in run.stderr.splitlines() if re.match(r"[A-Za-z_][\w.]*: \S", line)]
    if run.returncode and raised:
        print(f"  FAILED {raised[-1]}", flush=True)
    return run.returncode


def main() -> int:
    if sys.argv[1] in ("write", "read"):
        sys.path[:0] = [str(tree()), str(tree() / "src")]
        coroutine = write(sys.argv[2]) if sys.argv[1] == "write" else read(sys.argv[2])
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
        results = [
            step("write", "new", NEW, dsn),
            step("read", "earlier", old, dsn),
            step("read", "new", NEW, dsn),
            step("read", "earlier", old, dsn),
        ]
    print(json.dumps({"steps_failed": sum(r != 0 for r in results)}))
    return 1 if any(results) else 0


if __name__ == "__main__":
    sys.exit(main())
