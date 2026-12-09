-- Adds the handoff record's kept offer (admission spec §7.4 Kept offers, §13, #520): kept_offer,
-- the offer number of the offer a raise kept; kept_seq, that offer's seq; kept_at, the time of
-- its first keep; kept_working, whether a "still working" was taken on it since. The record's
-- current offer is kept only while kept_offer equals offer_no: an earlier image ends an offer
-- without clearing these, and its next offer has another number. Apply it before any pod runs
-- the image that brings it, which reads and writes the columns. An earlier image runs on it
-- unchanged: it names every column it reads of handoff_record and inserts none of these. No row
-- is copied. It can run again and changes nothing then.
--
-- Lock: ALTER TABLE takes ACCESS EXCLUSIVE on handoff_record, catalog only, as 0006's columns
-- (a nullable column with no default, or a constant default, rewrites nothing). It first waits
-- for every open transaction on the table, and every later statement on it waits behind it:
-- apply it with a lock_timeout well under a second (below deadlock_timeout, 1 s by default) and
-- retry.

ALTER TABLE handoff_record
    ADD COLUMN IF NOT EXISTS kept_offer bigint,
    ADD COLUMN IF NOT EXISTS kept_seq bigint,
    ADD COLUMN IF NOT EXISTS kept_at timestamptz,
    ADD COLUMN IF NOT EXISTS kept_working boolean NOT NULL DEFAULT false;
