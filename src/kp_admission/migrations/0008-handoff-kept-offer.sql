-- Prototype #514 (not for merge): the handoff record's hold_end, the moment a kept offer ends at
-- the latest (#478's rule 1). NULL: the current offer, if any, is not kept.

ALTER TABLE handoff_record ADD COLUMN IF NOT EXISTS hold_end timestamptz;
