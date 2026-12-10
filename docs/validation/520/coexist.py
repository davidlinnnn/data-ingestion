"""#520: an api of this image and one of the image before it on one database after migration
0008 (a rolling update, a rollback, a roll forward), each acting on the kept offers the other
left:

    .venv/bin/python docs/validation/520/coexist.py --old DIR [--schema FILE] [--kept-if-marked]

`--old` is a tree unpacked with `git archive <commit> src tests`, such as `dev` before #520.
The script starts one PostgreSQL 17 (Testcontainers) with the schema in `--schema` (this tree's
`schema.sql`, the schema after 0008, by default), then runs five steps, each a process of its
own tree, its real `kp_admission.api.app()` in process over httpx's ASGI transport. The
projection is `rag` (`wait_s` 1800, `write_window_s` 60).

1. this image: Documents A, B, C, D, F, G and H are accepted and taken, and a later Source
   Revision of each is accepted, so the seven offers are kept. The kept tokens of B, F and G
   are confirmed (`write`).
2. the earlier image: the Source reads; `rag` sends A's kept token a "still working" and a
   `confirm`, B's, F's and G's a `done`, C's a `failed`; G's write window and H's offer are
   moved past their due time, so this image's take stores their end; a new Document E is
   accepted and taken. D is left.
3. this image (the roll forward), F's write window moved past its due time first: the Source
   reads; `rag` takes the later revisions of C, F, G and H, ordinary offers on records whose
   kept marks the earlier image left (C, G, H), and sends C's a "still working" with a stage;
   D's and A's kept tokens are confirmed and reported `done`; B's is confirmed.
4. the earlier image again: `rag` confirms and reports `done` every token it holds or takes.
5. this image: the Source reads the end state.

After each step every record's retry interval is set as passed, a stand-in for minutes going by.
Every call must answer 200 and every value must be the one the step names; a difference prints
FAILED, and the script exits 1 when a step has a FAILED line. `--kept-if-marked` is the negative
control: this image then reads an offer as kept when its record's kept marks have a value,
without comparing the offer's number.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve()
NEW = HERE.parents[3]
DOCUMENTS = ("A", "B", "C", "D", "F", "G", "H")
KEPT = ("SELECT count(*) FROM handoff_record WHERE offer_state IS NOT NULL"
        " AND kept_offer = offer_no")  # fmt: skip
# The open offers of these Documents pass their due time (a write window's end, for one let
# through).
PAST = ("UPDATE handoff_record r SET offer_due = now() - interval '1 s' FROM document d"
        " WHERE d.document_uid = r.document_uid AND d.document_id = ANY(%s)"
        " AND r.offer_state IS NOT NULL")  # fmt: skip


async def accept(conn, document_id: str, version: int) -> str:
    """Canonical Acceptance of the Document's Source Revision `version`: its request."""
    from kp_admission.requests import record_outcome
    from tests.admission.support import candidate, document, newer, request

    if version == 1:
        uid, srv = await document(conn, document_id)
    else:
        cursor = await conn.execute(
            "SELECT document_uid FROM document WHERE document_id = %s", (document_id,)
        )
        [(uid,)] = await cursor.fetchall()
        srv = await newer(conn, uid, version=str(version))
        await conn.execute(
            "UPDATE document SET latest_source_revision_id = %s WHERE document_uid = %s",
            (srv, uid),
        )
    request_id, _ = await request(conn, uid, srv)
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )
    return request_id


class Step:
    """One step's calls and checks, on the state the steps before left in `state`."""

    def __init__(self, application, conn, state: dict) -> None:
        self.application, self.conn, self.state = application, conn, state
        self.failed = 0

    def check(self, what: str, got, expected) -> None:
        self.failed += got != expected
        print(f"  {'ok' if got == expected else 'FAILED'} {what}: {got!r}"
              + ("" if got == expected else f", expected {expected!r}"))  # fmt: skip

    async def call(self, caller: str, method: str, path: str, body=None) -> dict:
        import httpx

        transport = httpx.ASGITransport(self.application)
        headers = {"authorization": f"Bearer {caller}"}
        async with httpx.AsyncClient(
            transport=transport, base_url="http://api", headers=headers
        ) as http:
            r = await http.request(method, path, json=body)
        if r.status_code != 200:
            self.check(f"{method} {path.rsplit('/', 1)[-1]}", r.status_code, 200)
        self.calls = getattr(self, "calls", 0) + 1
        return r.json() if r.status_code == 200 else {}

    async def rows(self, expected: dict[str, str]) -> None:
        """The Source reads every request and every Document's status: each request as
        `state: row state[ error reason][ stage][ taken]`, then the Document's readiness."""
        for document_id, requests in self.state["requests"].items():
            shown = []
            for request_id in requests:
                r = await self.call("s1", "GET", f"/v1/requests/{request_id}")
                [row] = r.get("projections") or [{}]
                parts = [row.get("state"), row.get("error") and row["error"]["reason"],
                         row.get("details") and row["details"]["stage"],
                         row.get("taken_at") and "taken"]  # fmt: skip
                shown.append(f"{r.get('state')}: " + " ".join(p for p in parts if p))
            status = await self.call("s1", "GET", f"/v1/documents/{document_id}/status")
            got = " | ".join([*shown, str(status.get("readiness"))])
            self.check(f"Source reads {document_id}", got, expected[document_id])

    async def take(self, expected: list[str]) -> None:
        """`rag` takes: the Documents offered, each token kept as `<Document><its seq>`."""
        offers = (await self.call("rag", "POST", "/handoff/v1/offers", {"limit": 10})).get(
            "offers", []
        )
        uids = {uid: d for d, uid in self.state["uids"].items()}
        cursor = await self.conn.execute("SELECT document_uid, seq FROM handoff_record")
        seqs = dict(await cursor.fetchall())
        names = sorted(f"{uids[o['document_uid']]}{seqs[o['document_uid']]}" for o in offers)
        for o in offers:
            name = f"{uids[o['document_uid']]}{seqs[o['document_uid']]}"
            self.state["tokens"][name] = o["token"]
        self.check("rag takes", names, expected)

    async def working(self, name: str, expected: str) -> None:
        item = {"token": self.state["tokens"][name], "stage": "embed"}
        r = await self.call("rag", "POST", "/handoff/v1/progress", {"items": [item]})
        self.check(f"working {name}", [x["result"] for x in r.get("results", [])], [expected])

    async def confirm(self, name: str, expected: str) -> None:
        body = {"tokens": [self.state["tokens"][name]]}
        r = await self.call("rag", "POST", "/handoff/v1/confirmations", body)
        self.check(f"confirm {name}", [a["answer"] for a in r.get("answers", [])], [expected])

    async def report(self, name: str, outcome: str, expected: str) -> None:
        item: dict = {"token": self.state["tokens"][name], "outcome": outcome}
        if outcome == "failed":
            item["error"] = {"domain": "rag", "reason": "UNREADABLE", "message": "x",
                             "retryable": True}  # fmt: skip
        r = await self.call("rag", "POST", "/handoff/v1/reports", {"items": [item]})
        self.check(f"report {name} {outcome}", [x["result"] for x in r.get("results", [])],
                   [expected])  # fmt: skip

    async def kept(self, expected: int) -> None:
        """The records whose open offer is kept, by this image's rule (the offer's number)."""
        [(count,)] = await (await self.conn.execute(KEPT)).fetchall()
        self.check("kept offers", count, expected)


WAITING = "processing: waiting taken | processing: waiting | canonical_ready"
DONE = "succeeded: served | succeeded: served | ready"


async def step1(s: Step) -> None:
    from kp_admission import knowledge_profile

    await knowledge_profile.set_profile(s.conn, tenant_id="t1", source_id="s1", projections=["rag"])
    for d in DOCUMENTS:
        s.state["requests"][d] = [await accept(s.conn, d, 1)]
    cursor = await s.conn.execute("SELECT document_id, document_uid FROM document")
    s.state["uids"] = dict(await cursor.fetchall())
    await s.take([f"{d}1" for d in DOCUMENTS])
    for d in DOCUMENTS:
        s.state["requests"][d].append(await accept(s.conn, d, 2))
    await s.kept(7)
    await s.take([])
    for d in "BFG":
        await s.confirm(f"{d}1", "write")
    await s.rows(dict.fromkeys(DOCUMENTS, WAITING))


async def step2(s: Step) -> None:
    """The earlier image knows no kept offer. It shows the same rows, answers a token of the
    earlier `seq` `discard`, stores a kept offer's stage, which then shows on the later
    request's row too, and counts the kept offer's `failed` as a failure of the later revision,
    whose row shows it."""
    await s.rows(dict.fromkeys(DOCUMENTS, WAITING))
    await s.working("A1", "taken")
    await s.confirm("A1", "discard")
    for d in "BFG":
        await s.report(f"{d}1", "done", "taken")  # the write this image let through
    await s.report("C1", "failed", "taken")
    await s.conn.execute(PAST, (["G", "H"],))  # the earlier image stores these two ends
    s.state["requests"]["E"] = [await accept(s.conn, "E", 1)]
    cursor = await s.conn.execute("SELECT document_id, document_uid FROM document")
    s.state["uids"] = dict(await cursor.fetchall())
    await s.take(["E1"])
    await s.kept(4)  # A, B, D and F: the offers of C, G and H ended, their marks left
    await s.rows({
        "A": "processing: waiting embed taken | processing: waiting embed | canonical_ready",
        "B": "succeeded: served | processing: waiting | ready_stale",
        "C": "processing: failed UNREADABLE taken | processing: failed UNREADABLE"
             " | canonical_ready",
        "D": WAITING,
        "E": "processing: waiting taken | canonical_ready",
        "F": "succeeded: served | processing: waiting | ready_stale",
        "G": "succeeded: served | processing: waiting PROGRESS_STALLED | ready_stale",
        "H": "processing: waiting PROGRESS_STALLED taken | processing: waiting PROGRESS_STALLED"
             " | canonical_ready",
    })  # fmt: skip


async def step3(s: Step) -> None:
    """The roll forward. C's later revision is an ordinary offer on a record whose kept marks
    name an offer that has ended: its "still working" stores its stage, as no kept offer's
    does; the failure the earlier image counted stays on its row until it is written. The kept
    offers the earlier image left open go on as kept."""
    await s.take(["C2", "F2", "G2", "H2"])
    await s.kept(3)
    await s.working("C2", "taken")
    await s.confirm("D1", "write")
    await s.report("D1", "done", "taken")
    await s.working("A1", "taken")
    await s.confirm("A1", "write")
    await s.report("A1", "done", "taken")
    await s.confirm("B1", "done")  # its seq is acknowledged: the kept offer ends
    await s.kept(0)
    await s.take(["A2", "B2", "D2"])
    served = "succeeded: served | processing: waiting taken | ready_stale"
    await s.rows({
        "A": served, "B": served, "D": served,
        "C": "processing: failed UNREADABLE embed taken | processing: failed UNREADABLE embed"
             " taken | canonical_ready",
        "E": "processing: waiting taken | canonical_ready",
        "F": "succeeded: served | processing: waiting PROGRESS_STALLED taken | ready_stale",
        "G": "succeeded: served | processing: waiting PROGRESS_STALLED taken | ready_stale",
        "H": "processing: waiting PROGRESS_STALLED taken | processing: waiting PROGRESS_STALLED"
             " taken | canonical_ready",
    })  # fmt: skip


async def step4(s: Step) -> None:
    await s.take([])
    for name in ("A2", "B2", "C2", "D2", "E1", "F2", "G2", "H2"):
        await s.confirm(name, "write")
        await s.report(name, "done", "taken")
    await s.rows({**dict.fromkeys(DOCUMENTS, DONE), "E": "succeeded: served | ready"})


async def step5(s: Step) -> None:
    await s.take([])
    await s.kept(0)
    await s.rows({**dict.fromkeys(DOCUMENTS, DONE), "E": "succeeded: served | ready"})


async def run(dsn: str, number: int, state_file: Path) -> int:
    import psycopg
    from psycopg_pool import AsyncConnectionPool

    from kp_admission import handoff
    from kp_admission.api import app
    from kp_admission.registration import Pipeline
    from tests.admission.authz_fake import FakeAuthorizer
    from tests.admission.support import INTAKE, credential, digest

    if os.environ.get("COEXIST_KEPT_IF_MARKED") and hasattr(handoff, "_kept"):
        handoff._kept = lambda r: bool(r["offer_state"]) and r["kept_offer"] is not None
    values = {"wait_s": 1800, "removal_wait_s": 120, "write_window_s": 60}
    rag = Pipeline(pipeline_id="kp-rag", track="rag", max_failed_reports=5, **values)
    state = json.loads(state_file.read_text())
    async with (
        AsyncConnectionPool(dsn, kwargs={"autocommit": True}) as pool,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn,
    ):
        application = app(FakeAuthorizer(), {}, {digest("s1"): credential("s1")}, pool, INTAKE,
                          pipelines={digest("rag"): rag})  # fmt: skip
        step = Step(application, conn, state)
        await (step1, step2, step3, step4, step5)[number - 1](step)
    state_file.write_text(json.dumps(state))
    print(f"  {step.calls} calls, every one 200" if not step.failed else "  step FAILED")
    return step.failed


def step(number: int, image: str, root: Path, dsn: str, state_file: Path) -> int:
    """One step in its tree's process; a step that raises prints its exception's line only (a
    traceback names local paths)."""
    print(f"step {number} on the {image} image", flush=True)
    env = os.environ | {"PYTHONPATH": f"{root}:{root / 'src'}"}
    run_ = subprocess.run([sys.executable, str(HERE), "step", dsn, str(number), str(state_file)],
                          env=env, cwd=root, stdout=None, stderr=subprocess.PIPE, text=True)  # fmt: skip
    raised = [line for line in run_.stderr.splitlines() if re.match(r"[A-Za-z_][\w.]*: \S", line)]
    if run_.returncode and raised:
        print(f"  FAILED {raised[-1]}", flush=True)
    return run_.returncode


def main() -> int:
    if sys.argv[1] == "step":
        sys.path[:0] = [os.getcwd(), os.path.join(os.getcwd(), "src")]
        return 1 if asyncio.run(run(sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]))) else 0
    old = Path(sys.argv[sys.argv.index("--old") + 1]).resolve()
    schema = NEW / "src/kp_admission/schema.sql"
    if "--schema" in sys.argv:
        schema = Path(sys.argv[sys.argv.index("--schema") + 1]).resolve()
    if "--kept-if-marked" in sys.argv:
        os.environ["COEXIST_KEPT_IF_MARKED"] = "1"
    import psycopg
    from testcontainers.community.postgres import PostgresContainer

    with (
        PostgresContainer("postgres:17.10-alpine", driver=None) as container,
        tempfile.TemporaryDirectory() as scratch,  # the tokens stay out of the output
    ):
        dsn = container.get_connection_url()
        state_file = Path(scratch) / "state.json"
        state_file.write_text(json.dumps({"requests": {}, "tokens": {}, "uids": {}}))
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(schema.read_text())
        print(f"schema: {'--schema' if '--schema' in sys.argv else 'this tree'}'s schema.sql"
              + ("; kept if marked (negative control)" if "--kept-if-marked" in sys.argv else ""))  # fmt: skip
        results = []
        for number, image in enumerate(("new", "earlier", "new", "earlier", "new"), 1):
            root = NEW if image == "new" else old
            results.append(step(number, image, root, dsn, state_file))
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute("UPDATE handoff_record SET next_offer_at = %s", (datetime.now(UTC),))
                if number == 2:  # this image is the first to see F's window ended in silence
                    conn.execute(PAST, (["F"],))
    print(json.dumps({"steps_failed": sum(r != 0 for r in results)}))
    return 1 if any(results) else 0


if __name__ == "__main__":
    sys.exit(main())
