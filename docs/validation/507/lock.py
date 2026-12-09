"""#507: how long migration 0007 holds its lock, on 100,000 handoff records:

    .venv/bin/python docs/validation/507/lock.py

One PostgreSQL 17.10 (Testcontainers) with this tree's schema; five runs, each dropping the column
and applying the migration file as it is, timed from the client."""

import statistics
import time
import uuid
import psycopg
from testcontainers.community.postgres import PostgresContainer
schema = open("src/kp_admission/schema.sql").read()
migration = open("src/kp_admission/migrations/0007-handoff-stopping-offer.sql").read()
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
            conn.execute("ALTER TABLE handoff_record DROP COLUMN stopping_offer")
            t = time.perf_counter(); conn.execute(migration); times.append((time.perf_counter() - t) * 1000)
        print(f"{size}; ms: {sorted(round(x, 2) for x in times)}; median {statistics.median(times):.2f}")
