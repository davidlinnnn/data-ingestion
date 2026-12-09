"""#520: how long migration 0008 holds its lock, on 100,000 handoff records:

    .venv/bin/python docs/validation/520/lock.py

One PostgreSQL 17.10 (Testcontainers) with this tree's schema; five runs, each dropping the four columns
and applying the migration file as it is, timed from the client. Every run must take under 100 ms.
Negative control: the same statement with a volatile default on `kept_at`, which rewrites the table,
must take over ten times the migration's slowest run, so the timing can see a rewrite."""

import statistics
import time
import uuid
import psycopg
from testcontainers.community.postgres import PostgresContainer
schema = open("src/kp_admission/schema.sql").read()
migration = open("src/kp_admission/migrations/0008-handoff-kept-offer.sql").read()
with PostgresContainer("postgres:17.10-alpine", driver=None) as c:
    with psycopg.connect(c.get_connection_url(), autocommit=True) as conn:
        conn.execute(schema)
        conn.execute("ALTER TABLE handoff_record DROP CONSTRAINT handoff_record_document_uid_fkey")
        conn.execute("""INSERT INTO handoff_record (projection, document_uid, resource_id, tenant_id, seq,
          generation, kind, owed_since, next_offer_at, created_at, last_error)
          SELECT 'retrieval', 'd' || i, 'r', 't', 1, %s, 'update', now(), now(), now(),
          '{"domain": "x", "reason": "y", "message": "a message of some length here"}'::jsonb
          FROM generate_series(1, 100000) i""", (str(uuid.uuid4()),))
        conn.execute("VACUUM ANALYZE handoff_record")
        size = conn.execute("SELECT pg_size_pretty(pg_total_relation_size('handoff_record'))").fetchone()[0]
        times = []
        for _ in range(5):
            conn.execute("ALTER TABLE handoff_record DROP COLUMN kept_offer, DROP COLUMN kept_seq,"
                         " DROP COLUMN kept_at, DROP COLUMN kept_working")
            t = time.perf_counter(); conn.execute(migration); times.append((time.perf_counter() - t) * 1000)
        print(f"{size}; ms: {sorted(round(x, 2) for x in times)}; median {statistics.median(times):.2f}")
        assert 0 < max(times) < 100, times
        conn.execute("ALTER TABLE handoff_record DROP COLUMN kept_offer, DROP COLUMN kept_seq,"
                     " DROP COLUMN kept_at, DROP COLUMN kept_working")
        rewriting = migration.replace("kept_at timestamptz", "kept_at timestamptz DEFAULT clock_timestamp()")
        assert rewriting != migration
        t = time.perf_counter(); conn.execute(rewriting); rewrite = (time.perf_counter() - t) * 1000
        print(f"negative control, a volatile default (the table is rewritten): {rewrite:.0f} ms")
        assert rewrite > 10 * max(times), (rewrite, times)
