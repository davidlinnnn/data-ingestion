"""#479: an api of this image and one of the image before it on one database after migration 0006
(a rolling update, a rollback), each reading and writing what the other left:

    .venv/bin/python docs/validation/479/coexist.py --old DIR [--schema FILE]

`--old` is a tree unpacked with `git archive <commit> src tests`, such as `origin/dev` before
#479. The script starts one PostgreSQL 17 (Testcontainers) with the schema in `--schema` (this
tree's `schema.sql`, the schema after 0006, by default), then runs four steps, each a process of
its own tree, its real `kp_admission.api.app()` in process over httpx's ASGI transport:

1. new, `write`: Document A's request settles `failed` when the projection `rag`
   (`max_failed_reports` 1) reports it failed once; Document B's waits, its `rag` row stopped
   and its `wiki` row owed and not stopped.
2. new, `read`; 3. earlier, `read`; 4. new, `read`; 5. earlier, `read`: the Source reads both
   requests and both Documents' status; `rag` and `wiki` each take, report every offer `failed`
   over HTTP and read their summary. The new image registers `rag` with `max_failed_reports` 1,
   the earlier one without it (it refuses the key).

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


# What each image shows and does on the rows the write step left (README's table): request A's
# state and reason, request B's state, what `rag` and `wiki` are offered, and the summaries'
# `stopped` (None: the image has no such field).
EXPECTED = {
    "new": {"A": ("failed", "PROJECTION_RETRIES_EXHAUSTED"), "B": ("processing", None),
            "rag offered": 0, "wiki offered": 1, "rag stopped": 2, "wiki stopped": 0, "calls": 9},
    "earlier": {"A": ("failed", "NO_CANONICAL_REVISION"), "B": ("processing", None),
                "rag offered": 2, "wiki offered": 1, "rag stopped": None, "wiki stopped": None,
                "calls": 10},
}  # fmt: skip


async def read(dsn: str, image: str) -> int:
    """The Source reads both requests and Documents; `rag` and `wiki` each take, report what they
    are offered `failed` and read their summary. Every call must answer 200, every value must be
    EXPECTED[image]'s, and the step must make EXPECTED[image]["calls"] calls."""
    import httpx
    from psycopg_pool import AsyncConnectionPool

    from kp_admission.api import app
    from kp_admission.registration import Pipeline
    from tests.admission.authz_fake import FakeAuthorizer
    from tests.admission.support import INTAKE, credential, digest

    want = EXPECTED[image]
    values = {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60}
    # The new image is registered as the rollout ends, with rag's value; the earlier one refuses it.
    limit = {"max_failed_reports": 1} if "max_failed_reports" in Pipeline.model_fields else {}
    pipelines = {
        digest("rag"): Pipeline(pipeline_id="kp-rag", track="rag", **values, **limit),
        digest("wiki"): Pipeline(pipeline_id="kp-wiki", track="wiki", **values),
    }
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
                await call(source, "GET", f"/v1/documents/{document_id}/status")
        for track in ("rag", "wiki"):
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


def step(name: str, image: str, root: Path, dsn: str) -> int:
    """One step in its tree's process; a step that raises prints its exception's line only (a
    traceback names local paths)."""
    print(f"step {name} on the {image} image", flush=True)
    env = os.environ | {"COEXIST_TREE": str(root), "PYTHONPATH": f"{root}:{root / 'src'}"}
    run = subprocess.run([sys.executable, str(HERE), name, dsn, image], env=env, cwd=root,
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
        for name, image in (("write", "new"), ("read", "new"), ("read", "earlier"),
                            ("read", "new"), ("read", "earlier")):  # fmt: skip
            results.append(step(name, image, NEW if image == "new" else old, dsn))
            # Past every retry interval, a stand-in for minutes going by: the next take offers
            # all a projection is owed (and, to the earlier image, what this one stopped).
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute("UPDATE handoff_record SET next_offer_at = now() - interval '1 s'")
    print(json.dumps({"steps_failed": sum(r != 0 for r in results)}))
    return 1 if any(results) else 0


if __name__ == "__main__":
    sys.exit(main())
