-- Adds the handoff record's count of failed reports and its stop (admission spec §7.4 Reports,
-- §13, #479): failed_reports, anchored to (failed_generation, failed_seq), and stopped_at, set by
-- the failed report that reaches the projection's max_failed_reports. Apply it before any pod
-- runs the image that brings it, which reads and writes the columns. An earlier image runs on it
-- unchanged: it names every column it reads of handoff_record and inserts none of these, which
-- take their defaults; it neither counts nor stops, and a raise or a Reset it makes moves the
-- record off the anchor, so a stop it did not see ends there. No row is copied: the count starts
-- at the first failed report the new image takes. It can run again and changes nothing then.
--
-- Lock, measured on PostgreSQL 17.10: ALTER TABLE takes ACCESS EXCLUSIVE on handoff_record,
-- catalog only: the NOT NULL DEFAULT 0 is a constant default, which PostgreSQL stores in the
-- catalog and every existing row reads without a rewrite, and the other three have none. 0.8 ms
-- (median of five, 0.69 to 0.83 ms) on 100,000 records (42 MB). It first waits for every open
-- transaction on the table, and every later statement on it waits behind it: apply it with a
-- lock_timeout well under a second (below deadlock_timeout, 1 s by default) and retry.

ALTER TABLE handoff_record
    ADD COLUMN IF NOT EXISTS failed_reports integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS failed_generation uuid,
    ADD COLUMN IF NOT EXISTS failed_seq bigint,
    ADD COLUMN IF NOT EXISTS stopped_at timestamptz;
