"""gauges.record under overlapping job runs (#497)."""

import asyncio

import psycopg

from kp_admission import gauges
from tests.admission.test_deletion_shown import waiting_for_a_lock

UNENFORCED = "kp_admission_deletions_unenforced"


async def test_two_overlapping_records_of_a_gauge_both_succeed_and_the_later_one_stays(conn, dsn):
    async with (
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as one,
        await psycopg.AsyncConnection.connect(dsn, autocommit=True) as other,
    ):
        async with one.transaction():  # the first run's record, not yet committed
            await gauges.record(one, "enforce", {UNENFORCED: {"held": 1, "silent": 1}})
            second = asyncio.create_task(gauges.record(other, "enforce", {UNENFORCED: {"held": 2}}))
            await waiting_for_a_lock(conn)
        await second

    rows = await (await conn.execute(
        "SELECT label, value FROM job_gauge WHERE name = %s", (UNENFORCED,)
    )).fetchall()  # fmt: skip
    assert rows == [("held", 2)]
