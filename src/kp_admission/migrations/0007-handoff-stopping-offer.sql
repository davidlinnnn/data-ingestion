-- Adds the handoff record's stopping delivery (admission spec §7.4 Reports, §13, #507):
-- stopping_offer, the offer number of the delivery whose end without success stops the record,
-- set by the take that makes the max_failed_reports-th delivery and cleared when that offer
-- ends; failed_reports now counts the deliveries at its anchor. Apply it before any pod runs the
-- image that brings it, which reads and writes the column. An earlier image runs on it
-- unchanged: it names every column it reads of handoff_record and inserts none of this one,
-- which stays NULL; it neither marks nor stops by silence. No row is copied. It can run again
-- and changes nothing then.
--
-- Lock: ALTER TABLE takes ACCESS EXCLUSIVE on handoff_record, catalog only, as 0006's columns
-- (a nullable column with no default rewrites nothing). It first waits for every open
-- transaction on the table, and every later statement on it waits behind it: apply it with a
-- lock_timeout well under a second (below deadlock_timeout, 1 s by default) and retry.

ALTER TABLE handoff_record ADD COLUMN IF NOT EXISTS stopping_offer bigint;
