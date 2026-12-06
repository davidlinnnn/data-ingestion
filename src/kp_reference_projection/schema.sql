-- The reference projection's own database (#127, #414), applied at every start, so idempotent.
-- A store of the old protocol (tables `build`, `reader`, before #414) is refused at start, not
-- migrated: it is dropped at the switch and a new one made (admission spec §13).

-- The store, one row per (Document, Resource); a removal deletes its row. `offered` is the
-- revision last offered for it: the query reads `stale` while it differs from the one held.
CREATE TABLE IF NOT EXISTS entry (
    document_uid               text NOT NULL,
    resource_id                text NOT NULL,
    source_revision_id         text NOT NULL,
    canonical_revision_id      text NOT NULL,
    source_revision_created_at timestamptz,
    markdown                   text NOT NULL,
    cited                      text NOT NULL,  -- blocks a `disputed` enrichment targets withheld
    tables                     jsonb NOT NULL,  -- each PDF table's status, `[{ref, status}]` (#295)
    offered                    text NOT NULL,
    PRIMARY KEY (document_uid, resource_id)
);
-- shortcut: a tsvector holds at most 1 MB, so a far larger Markdown fails its write here;
-- index a prefix or chunks if the pilot meets one.
CREATE INDEX IF NOT EXISTS entry_search ON entry USING gin (to_tsvector('simple', markdown));
