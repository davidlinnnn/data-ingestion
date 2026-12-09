"""#507: EXPLAIN (ANALYZE, BUFFERS) of take's _STOPPING and _OWED queries on 200,000 owed records of
one projection, 1% with an open offer and 0.1% stopped by silence and not stored:

    .venv/bin/python docs/validation/507/explain.py

One PostgreSQL 17.10 (Testcontainers) with this tree's schema; the queries without their
FOR UPDATE SKIP LOCKED, so EXPLAIN ANALYZE takes no lock. The foreign key to `document` is
dropped so the records need no Documents."""

import sys
import uuid
from datetime import UTC, datetime
import psycopg
from testcontainers.community.postgres import PostgresContainer
sys.path.insert(0, "src")
from kp_admission import handoff

schema = open("src/kp_admission/schema.sql").read()
gen = str(uuid.uuid4())
with PostgresContainer("postgres:17.10-alpine", driver=None) as c:
    url = c.get_connection_url()
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(schema)
        conn.execute("ALTER TABLE handoff_record DROP CONSTRAINT handoff_record_document_uid_fkey")
        # 200k owed, 1% with an open offer, 0.1% marked stopping and past due
        conn.execute("""
INSERT INTO handoff_record (projection, document_uid, resource_id, tenant_id, seq, generation, kind,
  owed_since, next_offer_at, offer_no, offer_state, offer_due, stopping_offer, created_at)
SELECT 'retrieval', 'd' || i, 'r', 't', 1, %s, 'update', now() - interval '1 day', now(),
  CASE WHEN i %% 100 = 0 THEN 1 END, CASE WHEN i %% 100 = 0 THEN 'offered' END,
  CASE WHEN i %% 100 = 0 THEN now() + interval '1 hour' END, NULL, now()
FROM generate_series(1, 200000) i""", (gen,))
        conn.execute("UPDATE handoff_record SET stopping_offer = 1, offer_due = now() - interval '1 minute' WHERE offer_state IS NOT NULL AND (substr(document_uid, 2))::int % 1000 = 0")
        conn.execute("ANALYZE handoff_record")
        params = {"projection": "retrieval", "generation": gen, "now": datetime.now(UTC), "limit": 10, "removals_only": False}
        for name, q in (("_STOPPING", handoff._STOPPING), ("_OWED", handoff._OWED)):
            q = q.replace("FOR UPDATE SKIP LOCKED", "")
            rows = conn.execute("EXPLAIN (ANALYZE, BUFFERS) " + q, params).fetchall()
            print(f"== {name}"); print("\n".join(r[0] for r in rows))
