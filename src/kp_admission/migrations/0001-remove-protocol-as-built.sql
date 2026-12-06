-- Removes the projection protocol that the handoff replaced (#415): the Builds, the serving
-- mirror, the attempts, the lost-writes declarations, the Change Feed with its partitions, and
-- the Knowledge Profile's backfill bookkeeping. Run once no pod of an earlier build remains, as
-- that code writes these objects; it can run again and changes nothing then.

DROP TABLE IF EXISTS projection_attempt, repair_page, writes_lost, serving_fact, build,
    consumer_cursor, change_feed_horizon, change_feed;  -- the partitions go with change_feed
DROP SEQUENCE IF EXISTS change_feed_seq;
ALTER TABLE source DROP COLUMN IF EXISTS added, DROP COLUMN IF EXISTS backfilled;
