"""The projection handoff on PostgreSQL (#412, admission spec §7.4): the records, take, working,
confirm and report, and the raises of Canonical Acceptance and Source Deletion. Each test
passes its own `now`, starting at the real time, since the raises use the real time; the #406
scenario a test follows is named in its docstring."""

from datetime import UTC, datetime, timedelta

import pytest

from kp_admission import deletion, feed, handoff
from kp_admission.reports import ErrorBlock, Pipeline
from kp_admission.requests import record_outcome
from tests.admission.support import candidate, request, revision

pytestmark = pytest.mark.docker

RETRIEVAL = Pipeline(
    pipeline_id="kp-retrieval",
    track="retrieval",
    stages=["index"],
    start_deadline_s=600,
    update_interval_s=600,
    wait_s=1800,
    removal_wait_s=120,
    write_window_s=60,
)
WAIT, WINDOW = timedelta(seconds=1800), timedelta(seconds=60)
LATER = timedelta(days=1)  # past every wait, window and retry interval
ERROR = ErrorBlock(domain="wiki.example", reason="TOO_LONG", message="not logged", retryable=False)


async def document(conn, *projections: str) -> tuple[str, str]:
    """A Document of Source s1, whose Knowledge Profile names `projections`, with one Source
    Revision: (document_uid, source_revision_id)."""
    await feed.set_profile(
        conn, tenant_id="t1", source_id="s1", projections=list(projections or ["retrieval"])
    )
    return await revision(conn, "s1")


async def accept(conn, uid: str, srv: str) -> str:
    """Canonical Acceptance of a run of `srv`: its Canonical Revision becomes the current one."""
    request_id, _ = await request(conn, uid, srv)
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )
    return "crv_" + request_id.removeprefix("req_")


async def newer(conn, uid: str) -> str:
    """A newer Source Revision of the Document."""
    cursor = await conn.execute(
        "INSERT INTO source_revision (source_revision_id, tenant_id, document_uid,"
        " source_version, files, sequence) SELECT 'srv_' || md5(random()::text), 't1',"
        " document_uid, '2', files, sequence + 1 FROM source_revision WHERE document_uid = %s"
        " ORDER BY sequence DESC LIMIT 1 RETURNING source_revision_id",
        (uid,),
    )
    [(srv,)] = await cursor.fetchall()
    return srv


async def delete(conn, uid: str) -> None:
    assert await deletion.delete(
        conn, tenant_id="t1", source_id="s1", document_id=f"papers/{uid}", trace_id="t"
    )


async def take(conn, now: datetime, limit: int = 10) -> list[handoff.Offer]:
    return await handoff.take(conn, RETRIEVAL, limit, now)


async def confirm(conn, now: datetime, *tokens: str) -> list[handoff.Answer]:
    return await handoff.confirm(conn, RETRIEVAL, list(tokens), now)


async def report(conn, now: datetime, token: str, outcome: str = "done") -> handoff.Result:
    error = ERROR if outcome != "done" else None
    item = handoff.ReportItem(token=token, outcome=outcome, error=error)  # type: ignore[arg-type]
    [result] = await handoff.report(conn, RETRIEVAL, [item], now)
    return result


async def acknowledged(conn, offer: handoff.Offer, now: datetime) -> None:
    """The owner's whole run of one offer: confirm, write, report done."""
    assert [a.answer for a in await confirm(conn, now, offer.token)] == ["write"]
    assert await report(conn, now, offer.token) == handoff.Result(result="taken")


WRITE = handoff.Answer(answer="write", write_within_s=60)
DISCARD = handoff.Answer(answer="discard")
DONE = handoff.Answer(answer="done")
TAKEN = handoff.Result(result="taken")
IGNORED = handoff.Result(result="ignored")


async def test_accepted_document_is_offered_until_done_and_again_as_update(conn):
    uid, srv = await document(conn)
    first = await accept(conn, uid, srv)
    now = datetime.now(UTC)

    [offer] = await take(conn, now)
    assert (offer.document_uid, offer.resource_id, offer.action, offer.kind) == (
        uid,
        "res_1",
        "write",
        "update",
    )
    assert (offer.source_revision_id, offer.canonical_revision_id) == (srv, first)
    assert await confirm(conn, now, offer.token) == [WRITE]
    assert await report(conn, now, offer.token) == TAKEN
    assert await take(conn, now + LATER) == []

    second = await accept(conn, uid, srv2 := await newer(conn, uid))
    [again] = await take(conn, now + LATER)
    assert (again.kind, again.action, again.source_revision_id, again.canonical_revision_id) == (
        "update",
        "write",
        srv2,
        second,
    )
