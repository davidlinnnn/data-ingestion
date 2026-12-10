"""The migrations, in order: 0001 removes the projection protocol the handoff replaced (#415), 0002
adds the handoff record's redo marker (#433), 0003 adds what the request a Source sees reads
(#332), 0004 adds the index the Document's record and status and the list read by (#333), 0005
the record's offered revision (#469), 0006 its failed reports and stop (#479), 0007 its
stopping delivery (#507). From a
database built by the schema before #415, filled, each migration run twice leaves
the catalog of a database built by today's schema, keeps the rows of what stays, and the
Knowledge Profile then gives new marks to the walk. And 0003 on a database the image before it
filled."""

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb

import kp_admission
from kp_admission import SCHEMA, handoff_declare, knowledge_profile
from kp_admission.requests import record_outcome
from tests.admission.support import candidate, request, revision
from tests.admission.test_handoff import TAKEN, accept, document, report, take

pytestmark = pytest.mark.docker

BEFORE = Path(__file__).parent / "fixtures/schema-pre-415.sql"
MIGRATIONS = sorted((Path(kp_admission.__file__).parent / "migrations").glob("*.sql"))
REDO_SEQ = Path(kp_admission.__file__).parent / "migrations/0002-handoff-redo-seq.sql"
REQUEST_ROWS = Path(kp_admission.__file__).parent / "migrations/0003-request-a-source-sees.sql"
OFFERED = Path(kp_admission.__file__).parent / "migrations/0005-handoff-offered-revision.sql"
FAILED = Path(kp_admission.__file__).parent / "migrations/0006-handoff-failed-reports.sql"
STOPPING = Path(kp_admission.__file__).parent / "migrations/0007-handoff-stopping-offer.sql"
# Applied before today's code writes a record, as the upgrade does (spec §13): that code writes
# their columns.
KEPT_OFFER = Path(kp_admission.__file__).parent / "migrations/0008-handoff-kept-offer.sql"
BEFORE_CODE = [REDO_SEQ, REQUEST_ROWS, OFFERED, FAILED, STOPPING, KEPT_OFFER]
DROPPED = [
    "build", "serving_fact", "repair_page", "writes_lost", "projection_attempt", "change_feed",
    "change_feed_horizon", "consumer_cursor",
]  # fmt: skip
OLD_MARK = "0000000000000a2b0000000000000001"  # a profile_seq as the feed's position gave it
OTHER = ("pg_catalog", "information_schema", "pg_toast")

CATALOG = {
    "tables": "SELECT table_schema, table_name, table_type FROM information_schema.tables"
    " WHERE table_schema <> ALL(%(other)s)",
    # Not the column's position: a dropped column leaves a gap that a fresh table has not.
    "columns": "SELECT table_schema, table_name, column_name, data_type, column_default,"
    " is_nullable FROM information_schema.columns WHERE table_schema <> ALL(%(other)s)",
    "indexes": "SELECT schemaname, tablename, indexname, indexdef FROM pg_indexes"
    " WHERE schemaname <> ALL(%(other)s)",
    "constraints": "SELECT n.nspname, c.conrelid::regclass::text, c.conname,"
    " pg_get_constraintdef(c.oid) FROM pg_constraint c JOIN pg_namespace n"
    " ON n.oid = c.connamespace WHERE n.nspname <> ALL(%(other)s)",
    "sequences": "SELECT sequence_schema, sequence_name FROM information_schema.sequences",
    "functions": "SELECT n.nspname, p.proname FROM pg_proc p JOIN pg_namespace n"
    " ON n.oid = p.pronamespace WHERE n.nspname <> ALL(%(other)s)",
    "triggers": "SELECT event_object_table, trigger_name FROM information_schema.triggers",
    "settings": "SELECT unnest(setconfig) FROM pg_db_role_setting s JOIN pg_database d"
    " ON d.oid = s.setdatabase WHERE d.datname = current_database() AND s.setrole = 0",
}
KEPT = {
    "source": "SELECT tenant_id, source_id, projections, profile_seq FROM source",
    "document": "SELECT * FROM document",
    "handoff_record": "SELECT to_jsonb(r) FROM handoff_record r",
    "handoff_profile_walk": "SELECT * FROM handoff_profile_walk",
}


async def built(postgres: str, schema: str, migrations: list[Path] | None = None) -> str:
    """A new database of the server, built by `schema`, then `migrations` (a template copies no
    database setting)."""
    name = f"test_{uuid.uuid4().hex[:12]}"
    async with await psycopg.AsyncConnection.connect(postgres, autocommit=True) as conn:
        await conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(postgres, dbname=name)
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        await conn.execute(schema)  # type: ignore[arg-type]
        for migration in migrations or []:
            await conn.execute(migration.read_text())  # type: ignore[arg-type]
    return url


async def fill(conn) -> str:
    """Rows in every table the migration drops, and the kept rows the protocol as built wrote
    beside them: a Source whose profile_seq is a feed position, an accepted Document with its
    handoff record, and the profile walk applying that mark. Returns the Document's uid."""
    await conn.execute(
        "INSERT INTO source (tenant_id, source_id, projections, profile_seq, added, backfilled)"
        " VALUES ('t1', 's1', '{retrieval}', %s, %s, %s)",
        (OLD_MARK, Jsonb({"retrieval": ""}), Jsonb({"retrieval": OLD_MARK})),
    )
    uid, srv = await revision(conn)
    request_id, _ = await request(conn, uid, srv)
    assert await record_outcome(
        conn, request_id, "succeeded", None, None, candidate(uid, request_id)
    )
    assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now())).ok
    crv = "crv_" + request_id.removeprefix("req_")
    await conn.execute(
        "INSERT INTO change_feed (tenant_id, kind, source_id, document_uid, priority)"
        " VALUES ('t1', 'current_revision_changed', 's1', %s, 'normal')",
        (uid,),
    )
    await conn.execute("INSERT INTO consumer_cursor VALUES ('retrieval', %s)", (OLD_MARK,))
    await conn.execute(
        "INSERT INTO build (projection, build_id, state) VALUES ('wiki', 'b1', 'serving')"
    )
    await conn.execute(
        "INSERT INTO serving_fact (projection, build_id, document_uid, resource_id, state,"
        " source_revision_id, canonical_revision_id, fact_version)"
        " VALUES ('wiki', 'b1', %s, 'res_1', 'included', %s, %s, 1)",
        (uid, srv, crv),
    )
    await conn.execute("INSERT INTO repair_page VALUES ('wiki', 'b1', 1, '[]')")
    await conn.execute("INSERT INTO writes_lost (event) VALUES (1)")
    await conn.execute(
        "INSERT INTO projection_attempt (projection, build_id, document_uid,"
        " canonical_revision_id, source_revision_id, attempt_no, last_report)"
        " VALUES ('wiki', 'b1', %s, %s, %s, 1, '{}')",
        (uid, crv, srv),
    )
    return uid


def now() -> datetime:
    return datetime.now(UTC)


async def catalog(conn) -> dict[str, set[tuple]]:
    found = {}
    for part, query in CATALOG.items():
        cursor = await conn.execute(query, {"other": list(OTHER)})  # type: ignore[arg-type]
        found[part] = {tuple(row) for row in await cursor.fetchall()}
    return found


async def kept(conn) -> dict[str, list[Any]]:
    return {t: await (await conn.execute(q)).fetchall() for t, q in KEPT.items()}  # type: ignore[arg-type]


async def counts(conn, tables: list[str]) -> dict[str, int]:
    found = {}
    for table in tables:
        cursor = await conn.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))
        )
        [(found[table],)] = await cursor.fetchall()
    return found


async def test_the_migrations_each_twice_leave_todays_schema_and_the_kept_rows(postgres):
    old_url, new_url = await built(postgres, BEFORE.read_text()), await built(postgres, SCHEMA)
    async with (
        await psycopg.AsyncConnection.connect(old_url, autocommit=True) as old,
        await psycopg.AsyncConnection.connect(new_url, autocommit=True) as new,
    ):
        for migration in BEFORE_CODE:
            await old.execute(migration.read_text())  # type: ignore[arg-type]
        uid = await fill(old)
        partitions = await old.execute(
            "SELECT count(*) FROM change_feed WHERE tableoid <> 'change_feed'::regclass"
        )
        assert await partitions.fetchone() == (1,)  # the feed's row is in a partition
        filled, rows = await counts(old, DROPPED), await kept(old)
        assert rows["handoff_record"] and rows["handoff_profile_walk"]

        for migration in MIGRATIONS:
            for _ in range(2):
                await old.execute(migration.read_text())  # type: ignore[arg-type]

        migrated, fresh = await catalog(old), await catalog(new)
        after = await kept(old)

    assert all(filled.values()), filled
    assert fresh["settings"] == {
        ("transaction_timeout=60s",), ("idle_in_transaction_session_timeout=30s",)
    }  # fmt: skip
    for part in CATALOG:
        assert migrated[part] == fresh[part], part
    assert after == rows
    assert {(r[0], r[3]) for r in after["source"]} == {("t1", OLD_MARK)}
    assert uid in {r[0] for r in after["document"]}


async def test_after_the_migrations_a_profile_change_gives_a_new_mark_and_walks_again(postgres):
    url = await built(postgres, BEFORE.read_text())
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as conn:
        for migration in BEFORE_CODE:
            await conn.execute(migration.read_text())  # type: ignore[arg-type]
        await fill(conn)
        for migration in MIGRATIONS:
            await conn.execute(migration.read_text())  # type: ignore[arg-type]

        unchanged = await knowledge_profile.set_profile(
            conn, tenant_id="t1", source_id="s1", projections=["retrieval"]
        )
        changed = await knowledge_profile.set_profile(
            conn, tenant_id="t1", source_id="s1", projections=["retrieval", "wiki"]
        )
        assert (await handoff_declare.run(conn, handoff_declare.Declarations(), now())).ok
        cursor = await conn.execute(
            "SELECT projection, applying, finished FROM handoff_profile_walk ORDER BY projection"
        )
        walks = await cursor.fetchall()

    assert unchanged == OLD_MARK
    assert changed != OLD_MARK
    assert walks == [("retrieval", changed, True), ("wiki", changed, True)]


async def test_0003_twice_leaves_todays_schema_and_gives_a_skip_its_own_error(postgres):
    """#332: on a database the image before it filled, where a skip's error is in last_error,
    0003 run twice leaves today's catalog and copies that error to acknowledged_error; a failure's
    error stays where it is."""
    url, fresh_url = await built(postgres, SCHEMA), await built(postgres, SCHEMA)
    async with (
        await psycopg.AsyncConnection.connect(url, autocommit=True) as conn,
        await psycopg.AsyncConnection.connect(fresh_url, autocommit=True) as fresh,
    ):
        skipped, srv = await document(conn)
        await accept(conn, skipped, srv)
        failed, srv = await document(conn)
        await accept(conn, failed, srv)
        at = now()
        for offer in await take(conn, at):
            outcome = "skipped" if offer.document_uid == skipped else "failed"
            assert await report(conn, at, offer.token, outcome) == TAKEN
        await conn.execute(  # as the image before #332 left them
            "UPDATE handoff_record SET last_error = coalesce(acknowledged_error, last_error);"
            " ALTER TABLE handoff_record DROP COLUMN last_end_at, DROP COLUMN acknowledged_at,"
            " DROP COLUMN acknowledged_error;"
            " DROP INDEX request_unsettled, request_by_revision, canonical_revision_by_request;"
            " ALTER TABLE request DROP COLUMN final_state, DROP COLUMN final_at,"
            " DROP COLUMN projections;"
            " ALTER TABLE handoff_projection DROP COLUMN ended_generations"
        )

        for _ in range(2):
            await conn.execute(REQUEST_ROWS.read_text())  # type: ignore[arg-type]

        migrated, today = await catalog(conn), await catalog(fresh)
        cursor = await conn.execute(
            "SELECT document_uid, acknowledged_error->>'reason', last_error->>'reason'"
            " FROM handoff_record ORDER BY document_uid = %s",
            (skipped,),
        )
        records = await cursor.fetchall()

    for part in CATALOG:
        assert migrated[part] == today[part], part
    assert records == [(failed, None, "TOO_LONG"), (skipped, "TOO_LONG", "TOO_LONG")]
