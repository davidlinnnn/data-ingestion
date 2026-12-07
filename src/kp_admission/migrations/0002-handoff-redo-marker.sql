-- Adds the handoff record's redo marker (#433): the `seq` at which the projection's last Redo
-- reached the record, cleared by an acknowledgement of that `seq` or a later one, read by the
-- summary's `redo_pending` and `kp_handoff_redo_pending`. Run before the build that writes it;
-- the build before it names its columns and runs on. It can run again and changes nothing then.

ALTER TABLE handoff_record ADD COLUMN IF NOT EXISTS redo_seq bigint;
