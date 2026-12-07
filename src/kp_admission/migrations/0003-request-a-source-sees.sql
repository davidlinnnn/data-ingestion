-- What a request a Source sees reads (#332, admission spec §3, §5.5, §7.4): on a request, the
-- state it is shown once final, when, and its projections; on a handoff record, when its last
-- offer ended and when its last acknowledgement was taken, and a skip's own error. Apply it before
-- any pod runs the image that brings it; the image before it runs on it unchanged. It can run
-- again and changes nothing then. A request that ended before it keeps all three NULL: it shows
-- its stored state and terminal_at.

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
