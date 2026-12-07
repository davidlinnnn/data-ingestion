-- The index the Document's record and status and the list's pages read by (#333, admission spec
-- §5.6, §5.7, §13): a Source's Documents by document_id, deleted generations within retention
-- included, which neither document_live_id nor document_by_source holds (both are of live
-- Documents only). Without it each of those reads scans the whole document table and the list
-- sorts it; the image that brings it gives the same answers without it, only slower, so it can
-- be applied before or after that image. An earlier image reads nothing differently on it. It
-- can run again and changes nothing then.
--
-- Lock, measured on PostgreSQL 17: CREATE INDEX takes SHARE on document (reads go on; a
-- declaration, a finalization, an acceptance, a deletion and the scan's readiness rewrite wait)
-- for the build: 40 ms on 50,000 Documents (13 MB), 79 ms on 105,000, 420 ms on 505,000
-- (85 MB). The time grows with the table. It first waits for every open transaction that
-- writes document, and every later writer waits behind it. A writer that has already locked
-- its Document row (SELECT ... FOR UPDATE takes ROW SHARE, which SHARE does not block) then
-- waits at its UPDATE or INSERT while holding that row lock, so the build and a writer can
-- form a cycle. Apply it with a lock_timeout below deadlock_timeout (1 s by default), so the
-- build gives up first: a failed build is retried, a failed write is a Source's error. CREATE
-- INDEX CONCURRENTLY is not used: a concurrent build that fails leaves an invalid index that
-- IF NOT EXISTS would then keep.

CREATE INDEX IF NOT EXISTS document_by_id
    ON document (tenant_id, source_id, document_id, document_uid);
