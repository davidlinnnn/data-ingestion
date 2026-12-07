-- What a request a Source sees reads (#332, admission spec §3, §5.5, §7.4): on a request, the
-- state it is shown once final, when, and its projections; on a handoff record, when its last
-- offer ended and when its last acknowledgement was taken, and a skip's own error. Apply it before
-- any pod runs the image that brings it. The image before it runs on it after at most one failure
-- per connection and statement (measured with psycopg 3.3.6): it reads handoff_record with
-- SELECT * in five statements (raise_document, redo_document, _lock, take's _OWED and _RESET),
-- which psycopg prepares after five runs; once
-- the columns are added, each such prepared statement fails once with "cached plan must not
-- change result type" and its transaction rolls back (an acceptance, a deletion, a declare walk
-- step, or a take, working, confirm or report call), then runs again prepared anew. Roll the new
-- image out right after. It reads no request with SELECT *. It can run again and changes
-- nothing then. A request that ended before it keeps all three NULL: it shows
-- its stored state and terminal_at.
--
-- Locks, measured on 200,000 requests (51 MB) and 100,000 handoff records (PostgreSQL 17):
--   ALTER TABLE request        ACCESS EXCLUSIVE (reads and writes wait); its CHECK scans the
--                              table: 19 ms
--   CREATE INDEX x2 on request SHARE on request (reads go on, writes wait): request_unsettled
--                              16 ms, request_by_revision 124 ms
--   CREATE INDEX canonical_revision_by_request  SHARE on canonical_revision (156,036 rows,
--                              47 MB): 86 ms
--   ALTER TABLE handoff_record ACCESS EXCLUSIVE, catalog only: 1 ms
--   UPDATE handoff_record      row locks on the skips it copies: 65 ms for 5,000
-- The times grow with the table. Sent as one string the file is one transaction and holds every
-- lock to its end (about 0.32 s here). Each ALTER first waits for every open transaction on its
-- table, and everything behind it waits too: apply it with a lock_timeout and retry. CREATE INDEX
-- CONCURRENTLY is not used: it cannot run inside a transaction, which one string is.

ALTER TABLE request
    ADD COLUMN IF NOT EXISTS final_state text
        CHECK (final_state IN ('succeeded', 'failed', 'cancelled')),
    ADD COLUMN IF NOT EXISTS final_at timestamptz,
    ADD COLUMN IF NOT EXISTS projections jsonb;
CREATE INDEX IF NOT EXISTS request_unsettled ON request (document_uid)
    WHERE kind = 'process' AND state = 'succeeded' AND final_state IS NULL
      AND projections IS NOT NULL;
CREATE INDEX IF NOT EXISTS request_by_revision
    ON request (source_revision_id, created_at, request_id) WHERE kind = 'process';
CREATE INDEX IF NOT EXISTS canonical_revision_by_request ON canonical_revision (request_id);

ALTER TABLE handoff_record
    ADD COLUMN IF NOT EXISTS last_end_at timestamptz,
    ADD COLUMN IF NOT EXISTS acknowledged_at timestamptz,
    ADD COLUMN IF NOT EXISTS acknowledged_error jsonb;

-- The image before #332 kept a skip's error in last_error. Copied only where that error is the
-- skip's for certain: the last acknowledgement and the last end are the same skip. No time is
-- copied: none was recorded.
UPDATE handoff_record SET acknowledged_error = last_error
WHERE acknowledged_error IS NULL AND last_error IS NOT NULL
  AND acknowledged_outcome = 'skipped' AND last_end = 'skipped'
  AND acknowledged_canonical_revision_id = last_end_canonical_revision_id;
