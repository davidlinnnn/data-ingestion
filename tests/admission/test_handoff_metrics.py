"""The handoff's metrics and log lines (#412, admission spec §7.4 Logs and metrics): the gauges
`kp-admission declare` writes and the api exports, the counters, and the declarations' lines."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from prometheus_client import REGISTRY

from kp_admission import gauges, handoff, handoff_declare
from kp_admission.errors import Refused
from tests.admission.support import RETRIEVAL, newer
from tests.admission.test_handoff import (
    IGNORED,
    LATER,
    TAKEN,
    WAIT,
    WINDOW,
    WRITE,
    accept,
    confirm,
    document,
    failed_rounds,
    report,
    seconds,
    take,
)

pytestmark = pytest.mark.docker

GAUGES = {
    "kp_handoff_owed": ("projection", "kind"),
    "kp_handoff_oldest_owed_seconds": ("projection",),
    "kp_handoff_seconds_since_pull": ("projection",),
    "kp_handoff_records_failing": ("projection",),
    "kp_handoff_records_stopped": ("projection",),
    "kp_handoff_offers_over_24h": ("projection",),
    "kp_handoff_offers_kept": ("projection",),
    "kp_handoff_raising": ("projection",),
    "kp_handoff_reset_pending": ("projection",),
    "kp_handoff_redo_pending": ("projection",),
    "kp_handoff_declaration_applied": ("projection", "kind"),
}
COUNTERS = {
    "kp_handoff_offers": ("projection", "kind"),
    "kp_handoff_answers": ("projection", "answer"),
    "kp_handoff_reports": ("projection", "outcome", "result"),
    "kp_handoff_offers_expired": ("projection",),
    "kp_handoff_takes": ("projection", "removals_only"),
    "kp_handoff_stops": ("projection",),
    "kp_handoff_offers_keep_ended": ("projection",),
}


async def exported(conn, now: datetime) -> None:
    """A declare run's gauges, as the api's observe loop sets them."""
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now)).ok
    await gauges.observe(conn)


def gauge(name: str, **labels: str) -> float | None:
    return REGISTRY.get_sample_value(name, {"projection": "retrieval", **labels})


async def test_the_fifth_failure_in_a_row_counts_the_record_failing(conn):
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    t = datetime.now(UTC)
    counted = []
    for interval in (30, 60, 120, 240, 480):
        [offer] = await take(conn, t)
        await report(conn, t, offer.token, "failed")
        await exported(conn, t)
        counted.append(gauge("kp_handoff_records_failing"))
        t += seconds(interval)
    assert counted == [0, 0, 0, 0, 1]


async def test_every_handoff_metric_is_exported_under_its_name_and_labels(conn):
    await accept(conn, *await document(conn))
    now = datetime.now(UTC)
    await take(conn, now)
    await exported(conn, now)
    assert gauge("kp_handoff_raising") == 1  # written before the run's walk
    await exported(conn, now)

    families = {m.name: m for m in REGISTRY.collect()}
    for name, labels in GAUGES.items():
        samples = families[name].samples
        assert samples and {tuple(s.labels) for s in samples} == {labels}, name
    for name, labels in COUNTERS.items():
        assert families[name].type == "counter", name
        assert all(tuple(s.labels) == labels for s in families[name].samples), name
    assert gauge("kp_handoff_owed", kind="update") == 1
    assert gauge("kp_handoff_declaration_applied", kind="restore") == 0
    assert gauge("kp_handoff_raising") == 0  # the first run walked it
    assert REGISTRY.get_sample_value(
        "kp_admission_job_last_run_timestamp_seconds", {"job": "declare"}
    )


def takes(removals_only: str) -> float:
    labels = {"projection": "retrieval", "removals_only": removals_only}
    return REGISTRY.get_sample_value("kp_handoff_takes_total", labels) or 0.0


async def test_a_take_counts_and_logs_whether_it_was_removals_only_and_sets_the_take_clock(
    conn, caplog
):
    """#476: each call is counted, an empty one included, and its line says which way it took;
    a removals-only take restarts the clock the no-take alert reads."""
    await accept(conn, *await document(conn))
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    before = takes("true"), takes("false")
    later = datetime.now(UTC) + seconds(3600)

    assert await take(conn, later, removals_only=True) == []  # a write is owed, no removal
    await exported(conn, later)
    since = gauge("kp_handoff_seconds_since_pull")
    [offer] = await take(conn, later)

    assert since == 0
    assert (takes("true"), takes("false")) == (before[0] + 1, before[1] + 1)
    lines = [r.correlation for r in caplog.records if r.name == "kp_admission.handoff"]
    assert [(c["removals_only"], c["items_count"]) for c in lines] == [(True, 0), (False, 1)]
    assert offer.kind == "update"


async def test_a_declaration_logs_its_kind_number_applied_and_records(conn, caplog):
    await accept(conn, *await document(conn))
    caplog.set_level(logging.INFO, "kp_admission.handoff_declare")
    now = datetime.now(UTC)
    await handoff_declare.reset(conn, "retrieval", 2, now)
    await handoff_declare.reset(conn, "retrieval", 2, now)
    with pytest.raises(Refused):
        await handoff_declare.reset(conn, "retrieval", 1, now)
    await handoff_declare.run(conn, handoff_declare.Declarations(restore=1), now)
    await handoff_declare.run(conn, handoff_declare.Declarations(restore=0), now)

    lines = [r.correlation for r in caplog.records]  # type: ignore[attr-defined]
    reset = {"operation": "declare_reset", "kind": "reset", "projection": "retrieval"}
    restore = {"operation": "declare_restore", "kind": "restore"}
    assert lines == [
        reset | {"number": 2, "applied": True, "records": 1},
        reset | {"number": 2, "applied": False, "records": 0},
        reset | {"number": 1, "applied": False, "records": 0, "reason": "DECLARATION_STALE"},
        restore | {"number": 1, "applied": True, "records": 1},
        restore | {"number": 0, "applied": False, "records": 0, "reason": "DECLARATION_STALE"},
    ]
    assert [r.levelname for r in caplog.records] == ["INFO", "INFO", "WARNING", "INFO", "WARNING"]


def stops() -> float:
    return REGISTRY.get_sample_value("kp_handoff_stops_total", {"projection": "retrieval"}) or 0.0


async def test_a_stop_is_counted_once_logged_and_gauged_and_leaves_the_failing_count(conn, caplog):
    """#479: kp_handoff_stops_total counts the report that stops a record, not a late token's
    `failed` past the limit; kp_handoff_records_stopped counts the stopped records, which
    kp_handoff_records_failing leaves out; the stopping item's log entry says `stopped`."""
    six = RETRIEVAL.model_copy(update={"max_failed_reports": 6})  # the silence is one (#507)
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC) + LATER
    [late] = await take(conn, now)  # its offer ends in silence
    before = stops()
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    seen = len(caplog.records)  # what ran before may have left the root logger at INFO (test_cli)
    now, _ = await failed_rounds(conn, now, 4, six)
    await exported(conn, now)
    failing = gauge("kp_handoff_records_failing"), gauge("kp_handoff_records_stopped")
    now, _ = await failed_rounds(conn, now, 1, six)
    logged = [r.correlation for r in caplog.records[seen:] if r.name == "kp_admission.handoff"]
    await exported(conn, now)
    stopped = gauge("kp_handoff_records_failing"), gauge("kp_handoff_records_stopped")
    counted = stops()
    assert await confirm(conn, now, late.token) == [WRITE]
    await report(conn, now, late.token, "failed", six)  # a late token's: past the limit

    assert failing == (1, 0)  # five in a row: the silent offer and four failed reports
    assert stopped == (0, 1)
    assert (counted, stops()) == (before + 1, before + 1)
    *earlier, stopping = [c["items"][0] for c in logged if c["operation"] == "report"]
    assert len(earlier) == 4 and not any("stopped" in item for item in earlier), earlier
    assert stopping["stopped"] is True


def expired() -> float:
    labels = {"projection": "retrieval"}
    return REGISTRY.get_sample_value("kp_handoff_offers_expired_total", labels) or 0.0


async def test_a_silent_stop_is_counted_once_by_the_call_that_stores_it(conn, caplog):
    """#507: a stop by silence is counted, with its expiry, by the call that stores it: a take
    (removals-only too), whose line logs it `expired` and `stopped`, and a second take adds
    nothing; a report on the record the same way. A raise that ends it before any call stores
    it counts none."""
    one = RETRIEVAL.model_copy(update={"max_failed_reports": 1})
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    seen = len(caplog.records)
    counted = []
    now = datetime.now(UTC)
    for ends in ("take", "report", "raise"):
        uid, srv = await document(conn)
        await accept(conn, uid, srv)
        now += LATER
        [offer] = await handoff.take(conn, one, 10, now)
        now += WAIT
        before = stops(), expired()
        if ends == "take":
            assert await handoff.take(conn, one, 10, now, removals_only=True) == []
            assert await handoff.take(conn, one, 10, now) == []
        elif ends == "report":
            assert await report(conn, now, offer.token, "failed", one) == IGNORED
        else:
            await accept(conn, uid, await newer(conn, uid))
        counted.append((stops() - before[0], expired() - before[1]))
        summary = await handoff_declare.summary(conn, one, now)  # the stopped stay so
        assert summary.stopped == {"take": 1, "report": 2, "raise": 2}[ends]

    assert counted == [(1, 1), (1, 1), (0, 0)]
    lines = [r.correlation for r in caplog.records[seen:] if r.name == "kp_admission.handoff"]
    takes = [c for c in lines if c["operation"] == "take" and c["items_count"]]
    stored = [i for c in takes for i in c["items"] if i.get("stopped")]
    assert [(i["result"], i["action"]) for i in stored] == [("expired", "write")]
    reported = [i for c in lines if c["operation"] == "report" for i in c["items"]]
    assert [i.get("stopped") for i in reported] == [True]


@pytest.mark.parametrize("call", ["late take", "working", "confirm", "done"])
async def test_the_call_that_stores_a_silent_stop_counts_it_once(conn, call):
    """#507: the call that stores a stop counts it once, whatever its own items then do: a take
    long after the due time, past the record's next offer time, which offers within its limit a
    record owed since later; `working` and `confirm`, each
    with the token twice; a `done` that then ends the stop it stored (the window of the
    stopping offer lapsed before the report)."""
    one = RETRIEVAL.model_copy(update={"max_failed_reports": 1})
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC) + LATER
    [offer] = await handoff.take(conn, one, 10, now)
    if call == "done":
        assert await handoff.confirm(conn, one, [offer.token], now) == [WRITE]
        now += WINDOW + timedelta(seconds=1)
    else:
        now += WAIT + (10 * LATER if call == "late take" else timedelta())
    before = stops()

    if call == "late take":  # a record owed since later than the stopped one gets the one place
        other, srv = await document(conn)
        await accept(conn, other, srv)
        assert [o.document_uid for o in await handoff.take(conn, one, 1, now)] == [other]
    elif call == "working":
        items = [handoff.WorkingItem(token=offer.token)] * 2
        assert [r.result for r in await handoff.working(conn, one, items, now)] == ["ignored"] * 2
    elif call == "confirm":
        await handoff.confirm(conn, one, [offer.token] * 2, now)
    else:
        item = handoff.ReportItem(token=offer.token, outcome="done")
        assert (await handoff.report(conn, one, [item], now))[0] == [TAKEN]

    assert stops() - before == 1
    summary = await handoff_declare.summary(conn, one, now)
    assert summary.stopped == (0 if call == "done" else 1)


@pytest.mark.parametrize("call", ["take", "working"])
async def test_a_silent_stop_a_reset_voids_before_any_call_stores_it_is_not_counted(conn, call):
    """#507: the stopping offer's due time passes, no call stores the stop, then a Reset is
    declared. The next call rewrites the record to the new generation: not stopped, so not
    counted, and a take offers it at once."""
    one = RETRIEVAL.model_copy(update={"max_failed_reports": 1})
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC) + LATER
    [offer] = await handoff.take(conn, one, 10, now)
    now += WAIT + LATER
    await handoff_declare.reset(conn, "retrieval", 1, now)
    before = stops()

    if call == "take":
        assert [o.document_uid for o in await handoff.take(conn, one, 10, now)] == [uid]
    else:
        items = [handoff.WorkingItem(token=offer.token)]
        assert [r.result for r in await handoff.working(conn, one, items, now)] == ["ignored"]

    assert stops() - before == 0
    assert (await handoff_declare.summary(conn, one, now)).stopped == 0


def keep_ended() -> float:
    labels = {"projection": "retrieval"}
    return REGISTRY.get_sample_value("kp_handoff_offers_keep_ended_total", labels) or 0.0


async def kept_offer(conn) -> tuple[handoff.Offer, datetime, datetime]:
    """An offer taken now and kept by a later Source Revision, with a "still working" a minute
    later: (the offer, the take's time, a moment past its keep end)."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await accept(conn, uid, await newer(conn, uid))  # the first keep, at the real time
    item = handoff.WorkingItem(token=offer.token, stage="generate")
    assert await handoff.working(conn, RETRIEVAL, [item], now + seconds(60)) == [TAKEN]
    return offer, now, datetime.now(UTC) + WAIT + seconds(1)


def items(caplog, seen: int, operation: str) -> list[dict]:
    lines = [r.correlation for r in caplog.records[seen:] if r.name == "kp_admission.handoff"]
    return [i for c in lines if c["operation"] == operation for i in c["items"]]


async def test_a_kept_offer_is_gauged_and_its_calls_are_logged_kept_with_the_tokens_seq(
    conn, caplog
):
    """§7.4 Logs and metrics (#520): `kp_handoff_offers_kept` counts the record while its kept
    offer has not ended; the item of a `working`, `confirm` or `report` with the kept token says
    `kept`, with the token's `seq`, below the record's; an ordinary token's item does not."""
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    seen = len(caplog.records)
    offer, now, _ = await kept_offer(conn)
    await exported(conn, now + seconds(120))
    kept = gauge("kp_handoff_offers_kept")
    assert await confirm(conn, now + seconds(120), offer.token) == [WRITE]
    assert await report(conn, now + seconds(120), offer.token) == TAKEN
    await exported(conn, now + seconds(120))
    [later] = await take(conn, now + seconds(120))
    assert await confirm(conn, now + seconds(120), later.token) == [WRITE]

    assert (kept, gauge("kp_handoff_offers_kept")) == (1, 0)
    logged = [items(caplog, seen, operation) for operation in ("working", "confirm", "report")]
    assert [[(i["seq"], i.get("kept"), i["result"]) for i in call] for call in logged] == [
        [(1, True, "taken")],
        [(1, True, "write"), (2, None, "write")],
        [(1, True, "taken")],
    ]


@pytest.mark.parametrize("seen_by", ["take", "confirm", "raise"])
async def test_a_keep_end_is_counted_and_logged_once_by_the_handoff_call_that_first_sees_it(
    conn, caplog, seen_by
):
    """`kp_handoff_offers_keep_ended_total` and an item `keep_ended`, with the kept offer's
    `seq`, on the line of the take or of the call that carries its token; a second call adds
    nothing, and a raise that sees it first counts none. It is no expiry."""
    caplog.set_level(logging.INFO, "kp_admission.handoff")
    offer, _, past = await kept_offer(conn)
    seen, before = len(caplog.records), (keep_ended(), expired())

    if seen_by == "take":
        assert len(await take(conn, past)) == 1
    elif seen_by == "confirm":
        assert [a.answer for a in await confirm(conn, past, offer.token)] == ["discard"]
    else:
        await handoff_declare.redo(conn, "retrieval", 1, past)
        assert (await handoff_declare.run(conn, handoff_declare.Declarations(), past)).ok
    await take(conn, past)
    await confirm(conn, past, offer.token)

    counted = 0 if seen_by == "raise" else 1
    assert (keep_ended() - before[0], expired() - before[1]) == (counted, 0)
    logged = items(caplog, seen, "take") + items(caplog, seen, "confirm")
    ended = [(i["seq"], i["document_uid"]) for i in logged if i["result"] == "keep_ended"]
    assert ended == [(1, offer.document_uid)] * counted


async def test_a_kept_offer_that_ends_in_silence_counts_as_an_expiry_not_a_keep_end(conn):
    """No "still working" since the keep: the offer runs out at its own due time."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    await take(conn, now)
    await accept(conn, uid, await newer(conn, uid))
    before = keep_ended(), expired()

    assert len(await take(conn, now + WAIT)) == 1

    assert (keep_ended() - before[0], expired() - before[1]) == (0, 1)


async def test_a_kept_offer_that_has_ended_is_not_gauged_whoever_stored_its_end(conn):
    """`kp_handoff_offers_kept` reads a kept offer past its due time as ended before any call
    stores that, and one an earlier image ended (it clears the offer, not the marks, #520) too."""
    _, now, past = await kept_offer(conn)
    await exported(conn, now + seconds(120))
    kept = gauge("kp_handoff_offers_kept")
    await exported(conn, past)
    unstored = gauge("kp_handoff_offers_kept")
    await conn.execute("UPDATE handoff_record SET offer_state = NULL")
    await exported(conn, now + seconds(120))

    assert (kept, unstored, gauge("kp_handoff_offers_kept")) == (1, 0, 0)


async def test_an_offer_is_not_kept_by_the_marks_an_earlier_image_left_on_an_ended_one(conn):
    """#520's rollback: an image before the kept offers ends a kept offer without clearing the
    record's marks. They name that offer's number, so the record's next offer is an ordinary
    one: its "still working" stores its stage and it is not gauged as kept."""
    uid, srv = await document(conn)
    await accept(conn, uid, srv)
    now = datetime.now(UTC)
    [offer] = await take(conn, now)
    await conn.execute(
        "UPDATE handoff_record SET kept_offer = offer_no - 1, kept_seq = seq, kept_at = %s"
        " WHERE document_uid = %s",
        (now, uid),
    )

    item = handoff.WorkingItem(token=offer.token, stage="generate")
    assert await handoff.working(conn, RETRIEVAL, [item], now + seconds(60)) == [TAKEN]
    await exported(conn, now + seconds(60))

    cursor = await conn.execute("SELECT stage FROM handoff_record WHERE document_uid = %s", (uid,))
    assert await cursor.fetchall() == [("generate",)]
    assert gauge("kp_handoff_offers_kept") == 0
