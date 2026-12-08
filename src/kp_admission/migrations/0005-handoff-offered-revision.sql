-- Adds the handoff record's offered_canonical_revision_id (admission spec §5.5, §7.4, §13): the
-- target of the record's last take, written with offered_at, NULL for a removal. A request's
-- row shows the take's time (taken_at) only when that take was of its Source Revision or a
-- later one. Apply it before any pod runs the image that brings it, which writes the column. An
-- earlier image runs on it unchanged: it names every column it reads of handoff_record, so no
-- prepared statement fails, and it leaves the column as it was when it takes an offer. No row
-- is copied: a record last taken before it shows no time until a pod of the image that brings
-- it takes it again. It can run again and changes nothing then.
--
-- Lock, measured on PostgreSQL 17: ALTER TABLE takes ACCESS EXCLUSIVE on handoff_record, catalog
-- only (no default, no rewrite): 0.5 ms (median of five, 0.49 to 4.66 ms) on 100,000 records
-- (39 MB). It first waits for every open transaction on the table, and every later statement on
-- it waits behind it: apply it with a lock_timeout well under a second (below deadlock_timeout,
-- 1 s by default) and retry.

ALTER TABLE handoff_record ADD COLUMN IF NOT EXISTS offered_canonical_revision_id text;
