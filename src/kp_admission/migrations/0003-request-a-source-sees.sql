-- What a request a Source sees reads (#332, admission spec §5.5, §7.4): on a handoff record, when
-- its last offer ended and when its last acknowledgement was taken, and a skip's own error. Apply
-- it before any pod runs the image that brings it; the image before it runs on it unchanged. It
-- can run again and changes nothing then.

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
