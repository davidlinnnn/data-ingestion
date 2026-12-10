-- Admission records (admission spec §3). Every record carries tenant_id.
-- shortcut: applied whole to an empty database; a deployed one is changed by the SQL files of
-- kp_admission/migrations until #78 chooses a migration tool.

CREATE TABLE batch (
    batch_id     text PRIMARY KEY,
    tenant_id    text NOT NULL,
    source_id    text NOT NULL,
    state        text NOT NULL CHECK (state IN ('open', 'finalized', 'expired')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    finalized_at timestamptz,
    -- Its uploads not admitted are deleted (§6.2); retention keeps the batch until then (§11).
    cleaned_at   timestamptz
);

CREATE TABLE document (
    document_uid      text PRIMARY KEY,
    tenant_id         text NOT NULL,
    source_id         text NOT NULL,
    document_id       text NOT NULL,
    resource_id       text NOT NULL,
    title             text,
    source_url        text,
    metadata          jsonb,
    deleted_at        timestamptz,
    delete_request_id text,
    -- The current Canonical Revision and what selection compares, on this row so it reads only
    -- the locked row (spec §3).
    current_source_revision_id    text,
    current_canonical_revision_id text,
    current_source_revision_sequence bigint,
    current_adoption_sequence     bigint,
    current_adopted_version       text,
    -- Written by every acceptance transaction, so on MongoDB a concurrent deletion conflicts
    -- with it (#251, #239).
    acceptance_version            bigint NOT NULL DEFAULT 0,
    -- Set with each Source Revision finalization creates; §6.3 orders against it.
    latest_source_revision_id     text,
    created_at                    timestamptz NOT NULL DEFAULT now(),
    -- The readiness last computed (spec §7.1) and when it took that value: `since` of §5.6.
    readiness                     text NOT NULL DEFAULT 'not_ready',
    readiness_since               timestamptz NOT NULL DEFAULT now()
);

-- A source_id is unique per tenant, so a Source is (tenant_id, source_id).
CREATE UNIQUE INDEX document_live_id ON document (tenant_id, source_id, document_id)
    WHERE deleted_at IS NULL;

-- A Knowledge Profile change refreshes a Source's live Documents in pages by uid (status).
CREATE INDEX document_by_source ON document (source_id, document_uid) WHERE deleted_at IS NULL;

-- A Document's record and status, and the list's pages, read a Source's Documents by
-- document_id, deleted generations within retention included (spec §5.6, §5.7).
CREATE INDEX document_by_id ON document (tenant_id, source_id, document_id, document_uid);

CREATE TABLE source_revision (
    source_revision_id text PRIMARY KEY,
    tenant_id          text NOT NULL,
    document_uid       text NOT NULL REFERENCES document,
    source_version     text,
    -- 1, 2, … per document in finalization order: which Source Revision is newer (spec §3).
    sequence           bigint NOT NULL,
    -- The files of the §10 start input: [{path, role, custody_ref, sha256, size, media_type}].
    files              jsonb NOT NULL,
    outcome            text NOT NULL DEFAULT 'pending'
                       CHECK (outcome IN ('pending', 'accepted', 'rejected', 'failed')),
    -- When finalization made it, the time a reader's results carry; §6.4 leaves it (#268).
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_uid, sequence)
);

CREATE TABLE request (
    request_id         text PRIMARY KEY,  -- the Temporal workflow ID
    tenant_id          text NOT NULL,
    kind               text NOT NULL CHECK (kind IN ('process', 'delete')),
    document_uid       text NOT NULL REFERENCES document,
    source_revision_id text REFERENCES source_revision,
    state              text NOT NULL,
    initiator          text NOT NULL CHECK (initiator IN ('source', 'operator', 'platform')),
    retry_of           text REFERENCES request,
    batch_id           text REFERENCES batch,
    priority           text NOT NULL CHECK (priority IN ('normal', 'low')),
    -- Fixed when the request is made, so a later adoption does not change what it runs (§10).
    adopted_version    text,
    adoption_sequence  bigint,
    trace_id           text NOT NULL,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    terminal_at        timestamptz,
    error              jsonb,
    -- The current attempt, the run the dispatcher started (#97); only its reports count.
    attempt_id         text,
    last_report        jsonb,  -- the current attempt's last status report taken
    reported_at        timestamptz,  -- when it was taken
    -- What a Source is shown once it is final (§5.5), and when: NULL before, and for a request
    -- that ended before #332, which shows its stored state and terminal_at.
    final_state        text CHECK (final_state IN ('succeeded', 'failed', 'cancelled')),
    final_at           timestamptz,
    -- The required projections, [{"projection": p}], from canonical success; the rows as shown
    -- once final. NULL: not recorded; []: the Source required none.
    projections        jsonb,
    CHECK (
        (kind = 'process' AND state IN ('queued', 'processing', 'succeeded', 'failed')
         AND source_revision_id IS NOT NULL AND adopted_version IS NOT NULL
         AND adoption_sequence IS NOT NULL)
        OR (kind = 'delete' AND state IN ('received', 'applied', 'enforced'))
    )
);

-- The requests waiting for their projections, for settling and the scan's pass (§5.5, #332).
CREATE INDEX request_unsettled ON request (document_uid)
    WHERE kind = 'process' AND state = 'succeeded' AND final_state IS NULL
      AND projections IS NOT NULL;
-- A Source Revision's process requests in order, for its newest and a request's retry (#332).
CREATE INDEX request_by_revision ON request (source_revision_id, created_at, request_id)
    WHERE kind = 'process';

-- At most one process request in queued or processing per Source Revision (Q9.7a).
CREATE UNIQUE INDEX request_one_active ON request (document_uid, source_revision_id)
    WHERE kind = 'process' AND state IN ('queued', 'processing');

-- An accepted Canonical Revision (#251, spec §3): one per request, written by the acceptance
-- transaction whether or not it becomes the Document's current one. content_ref is the candidate's
-- string as it came (#57 scopes 3, 4 decide its form).
CREATE TABLE canonical_revision (
    canonical_revision_id text PRIMARY KEY,  -- crv_ and the request id's 32 hex digits
    tenant_id          text NOT NULL,
    document_uid       text NOT NULL REFERENCES document,
    source_revision_id text NOT NULL REFERENCES source_revision,
    request_id         text NOT NULL REFERENCES request,
    adopted_version    text NOT NULL,  -- the Processing Profile version that made it
    adoption_sequence  bigint NOT NULL,
    content_ref        text NOT NULL,
    content_sha256     text NOT NULL,
    content_size       bigint NOT NULL,
    accepted_at        timestamptz NOT NULL DEFAULT now(),
    -- Set by a purge (#267, #269); the reads then answer CONTENT_NOT_RETAINED (#268).
    purged_at          timestamptz
);
-- Whether a request's success formed a Canonical Revision: settling and the scan (#332).
CREATE INDEX canonical_revision_by_request ON canonical_revision (request_id);

-- Processing Profile versions withdrawn per main-file media type (#251, #57 B6): a success of
-- one of them is not accepted. Written by declarative adoption (#261).
CREATE TABLE withdrawn_version (
    tenant_id    text NOT NULL,
    media_type   text NOT NULL,
    version      text NOT NULL,
    withdrawn_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (media_type, version)
);

ALTER TABLE document ADD FOREIGN KEY (delete_request_id) REFERENCES request;
ALTER TABLE document ADD FOREIGN KEY (current_source_revision_id) REFERENCES source_revision;
ALTER TABLE document ADD FOREIGN KEY (latest_source_revision_id) REFERENCES source_revision;

CREATE TABLE outbox (
    request_id    text PRIMARY KEY REFERENCES request,
    tenant_id     text NOT NULL,
    available_at  timestamptz NOT NULL DEFAULT now(),
    attempts      integer NOT NULL DEFAULT 0,
    dispatched_at timestamptz,
    redispatch_reason text  -- why the reconciler put a dispatched row back (§9)
);

CREATE INDEX outbox_due ON outbox (available_at) WHERE dispatched_at IS NULL;

CREATE TABLE batch_item (
    batch_id           text NOT NULL REFERENCES batch,
    index              integer NOT NULL,
    tenant_id          text NOT NULL,
    document_id        text NOT NULL,
    -- Given at declaration; the document row exists from finalization (§6.2).
    document_uid       text,
    status             text NOT NULL
                       CHECK (status IN ('declared', 'unchanged', 'queued', 'rejected', 'expired')),
    request_id         text REFERENCES request,
    source_revision_id text REFERENCES source_revision,
    error              jsonb,
    declared           jsonb NOT NULL,  -- the item as declared: files and catalog fields (§5.1)
    -- The placement decisions (#85) under declaration and finalization: decision_id,
    -- evaluated_at, and a deny's reason.
    placement          jsonb,
    PRIMARY KEY (batch_id, index)
);

CREATE TABLE idempotency_key (
    tenant_id   text NOT NULL,
    source_id   text NOT NULL,
    key         text NOT NULL,
    body_sha256 text NOT NULL,
    -- Written in the declaration's own transaction: a repeat waits for it, then replays it.
    status      integer NOT NULL,
    response    jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, source_id, key)
);

-- A Source and its Knowledge Profile (admission spec §2). profile_seq is an opaque mark, new at
-- each change of the projections and compared for equality only (§7.4 profile walk).
CREATE TABLE source (
    tenant_id   text NOT NULL,
    source_id   text NOT NULL,
    projections text[] NOT NULL,
    profile_seq text NOT NULL,
    PRIMARY KEY (tenant_id, source_id)
);

-- An open transaction holds its row locks and holds back vacuum, so the database ends long ones,
-- for every session, an operator's too. The values are provisional until #78 sets them.
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET transaction_timeout = %L', current_database(), '60s');
    EXECUTE format('ALTER DATABASE %I SET idle_in_transaction_session_timeout = %L',
                   current_database(), '30s');
END $$;

-- Each Source's intake quota, a token bucket (§11).
CREATE TABLE intake_quota (
    tenant_id   text NOT NULL,
    source_id   text NOT NULL,
    tokens      double precision NOT NULL,
    refilled_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, source_id)
);

-- The adoption record (§3): the Processing Profile version new process requests of a main-file
-- media type run. The highest sequence of a media type is its adopted version unless cancelled.
CREATE TABLE adoption (
    sequence        bigint PRIMARY KEY,  -- the adoption_sequence of the requests made under it
    tenant_id       text NOT NULL,
    media_type      text NOT NULL,
    adopted_version text,  -- none on a declared cancellation (#261), which is cancelled at once
    adopted_at      timestamptz NOT NULL DEFAULT now(),
    cancelled_at    timestamptz,
    -- The deployment values' declaration number (#261); none on the local adopt command's rows.
    declaration     bigint,
    -- The refresh scope (#98): "none", "all" or {"made_by": [version, ...]}.
    refresh         jsonb NOT NULL DEFAULT '"none"',
    CHECK (adopted_version IS NOT NULL OR cancelled_at IS NOT NULL),
    UNIQUE (tenant_id, media_type, declaration)
);

-- Each test workflow of the adoption gate (#261); the unique attempt keeps one open per version.
CREATE TABLE adoption_check (
    check_id   text PRIMARY KEY,  -- its workflow ID
    tenant_id  text NOT NULL,
    media_type text NOT NULL,
    version    text NOT NULL,
    attempt    integer NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (media_type, version, attempt)
);

-- apply-adoption's runs (#261), which the api measures into gauges: the CronJob's pod is gone.
CREATE TABLE adoption_run (
    tenant_id  text NOT NULL,
    media_type text NOT NULL,
    result     text NOT NULL,
    reason     text NOT NULL,
    runs       bigint NOT NULL,
    PRIMARY KEY (media_type, result, reason)
);

CREATE TABLE adoption_status (
    media_type text PRIMARY KEY,
    tenant_id  text NOT NULL,
    result     text NOT NULL,  -- of the latest run
    reason     text NOT NULL,
    since      timestamptz NOT NULL  -- when the result last changed
);

-- The gauges each run of the admission CronJobs measured (#98, #189), which the api exports
-- (kp_admission.gauges): the CronJob's pod is gone.
CREATE TABLE job_gauge (
    name  text NOT NULL,
    label text NOT NULL,
    value double precision NOT NULL,
    PRIMARY KEY (name, label)
);

-- A projection of the handoff (spec §7.4 "The projection itself"), keyed by its track: its
-- generation, the declarations applied to it and its last take. The pilot holds one tenant.
CREATE TABLE handoff_projection (
    projection    text PRIMARY KEY,
    generation    uuid NOT NULL,  -- random, minted again by each Reset and restore (F8)
    reset_at      timestamptz NOT NULL,  -- when `generation` was minted
    -- Each earlier generation, by its text, and when the Reset or restore that ended it ran:
    -- one entry per Reset or restore, about 80 bytes, never pruned. A generation with none (ended
    -- before 0003, or by a Reset or restore an earlier image applied) is judged at reset_at.
    ended_generations jsonb NOT NULL DEFAULT '{}',
    reset_number  bigint NOT NULL DEFAULT 0,
    redo_number   bigint NOT NULL DEFAULT 0,
    redo_after    text,  -- the redo walk's last document_uid; NULL: no walk
    retire_number bigint NOT NULL DEFAULT 0,
    last_take_at  timestamptz,
    created_at    timestamptz NOT NULL
);

CREATE SEQUENCE handoff_record_id;

-- The handoff record (spec §7.4 "The record"): one per projection, Document and Resource, kept
-- until the projection's retirement (§11). owed_since and next_offer_at are derived from the
-- rest for `take` and valid while `generation` is the projection's current one.
CREATE TABLE handoff_record (
    record_id     bigint NOT NULL UNIQUE DEFAULT nextval('handoff_record_id'),  -- a token's key
    projection    text NOT NULL,
    document_uid  text NOT NULL REFERENCES document,
    resource_id   text NOT NULL,
    tenant_id     text NOT NULL,
    seq           bigint NOT NULL,
    target_canonical_revision_id text,  -- the target `seq` stands for; NULL: nothing
    generation    uuid NOT NULL,  -- the generation it was last written under
    reset_unacked boolean NOT NULL DEFAULT false,  -- rewritten by a Reset, not acknowledged since
    possibly_held boolean NOT NULL DEFAULT false,
    confirmed_generation uuid,  -- the last write let through
    confirmed_seq        bigint,
    confirmed_action     text CHECK (confirmed_action IN ('write', 'remove')),
    confirmed_offer      bigint,  -- the offer number of its token
    window_end           timestamptz,
    acknowledged_generation uuid,
    acknowledged_seq        bigint,
    acknowledged_outcome    text CHECK (acknowledged_outcome IN ('done', 'skipped')),
    acknowledged_action     text CHECK (acknowledged_action IN ('write', 'remove')),
    acknowledged_canonical_revision_id text,
    acknowledged_at         timestamptz,  -- when the last acknowledgement was taken
    acknowledged_error      jsonb,  -- the §7.3 error block of a skipped acknowledgement
    served_canonical_revision_id text,
    kind          text NOT NULL CHECK (kind IN ('removal', 'update', 'redo', 'bulk')),
    owed_since    timestamptz,  -- NULL: not owed
    next_offer_at timestamptz NOT NULL,  -- not offered before it
    offers_made   bigint NOT NULL DEFAULT 0,  -- each offer's number, never reused
    offer_no      bigint,  -- the current offer's number
    offer_state   text CHECK (offer_state IN ('offered', 'writing')),  -- NULL: no current offer
    offered_at    timestamptz,  -- the last take, kept after its offer ends
    offered_canonical_revision_id text,  -- its target; NULL: a removal, or no take recorded
    offer_due     timestamptz,  -- the wait's end, or the write window's when writing
    failures      integer NOT NULL DEFAULT 0,  -- in a row, of this seq
    -- How the last offer ended other than by a raise or a Reset, for which target, and when.
    -- 'superseded' is written by images before #332 only.
    last_end      text CHECK (last_end IN ('done', 'skipped', 'failed', 'expired', 'superseded')),
    last_end_canonical_revision_id text,
    last_end_at   timestamptz,
    last_error    jsonb,  -- the §7.3 error block of the last failed
    stalled_at    timestamptz,  -- an offer ended by silence; cleared by working or a report
    stage         text,
    progress      jsonb,
    profile_mark  text,  -- the Source's profile_seq the record reflects
    redo_mark     bigint NOT NULL DEFAULT 0,  -- the projection's redo number it reflects
    redo_seq      bigint,  -- the seq at which the last Redo reached it; NULL: none pending
    -- failed_reports: the deliveries of a write taken at (failed_generation, failed_seq), read as
    -- none at any other (#507; #479's image counts its failed reports there too). stopping_offer:
    -- the delivery that reached max_failed_reports, until its offer ends; stopped_at: when it
    -- ended without success. Stopped while that anchor is current and its seq not acknowledged
    -- (§7.4 Reports, #479, #507).
    failed_reports    integer NOT NULL DEFAULT 0,
    failed_generation uuid,
    failed_seq        bigint,
    stopped_at        timestamptz,
    stopping_offer    bigint,
    -- The kept offer (§7.4 Kept offers, #520): the current offer is kept while kept_offer equals
    -- offer_no (an earlier image ends an offer without clearing these). kept_seq: that offer's
    -- seq; kept_at: its first keep; kept_working: a "still working" was taken on it since.
    kept_offer    bigint,
    kept_seq      bigint,
    kept_at       timestamptz,
    kept_working  boolean NOT NULL DEFAULT false,
    created_at    timestamptz NOT NULL,
    PRIMARY KEY (projection, document_uid, resource_id)
);

-- take reads the owed records of the current generation through the first, the records not
-- rewritten since a Reset through the second.
CREATE INDEX handoff_record_owed ON handoff_record (projection, owed_since)
    WHERE owed_since IS NOT NULL;
CREATE INDEX handoff_record_generation ON handoff_record (projection, generation);
CREATE INDEX handoff_record_by_document ON handoff_record (document_uid);

-- A Knowledge Profile walk of `kp-admission declare` (spec §7.4), per Source and projection.
CREATE TABLE handoff_profile_walk (
    projection  text NOT NULL,
    tenant_id   text NOT NULL,
    source_id   text NOT NULL,
    applying    text NOT NULL,  -- the Source's profile_seq it applies
    after_document_uid text NOT NULL DEFAULT '',
    finished    boolean NOT NULL DEFAULT false,
    PRIMARY KEY (projection, tenant_id, source_id)
);

-- The restore number applied (spec §7.4 "The restore's integer") and the key that signs the
-- handoff tokens, restored with the database so a token from before a rewind still verifies.
CREATE TABLE handoff_platform (
    one                boolean PRIMARY KEY DEFAULT true CHECK (one),
    restore_applied    bigint NOT NULL DEFAULT 0,
    restore_applied_at timestamptz,
    token_key          bytea NOT NULL
);

INSERT INTO handoff_platform (token_key)
    VALUES (decode(replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''), 'hex'));

-- Authorization records (authorization design §5.1, #113), in their own schema so that a
-- later provider and its database role can own them.
CREATE SCHEMA authz;

CREATE TABLE authz.resource (
    resource_id       text PRIMARY KEY,  -- the full identifier: Source and key (#114)
    tenant_id         text NOT NULL,
    name              text,  -- for display; optional
    created_by_source text NOT NULL,  -- the maintainer (§3.1)
    created_at        timestamptz NOT NULL DEFAULT now()
);

-- One row per effective write, Resource creation and deletion included. No foreign key to
-- authz.resource: the history outlives a deleted Resource.
CREATE TABLE authz.relation_change (
    change_id           text PRIMARY KEY,
    tenant_id           text NOT NULL,
    resource_id         text NOT NULL,
    op                  text NOT NULL
                        CHECK (op IN ('create_resource', 'delete_resource', 'grant', 'revoke')),
    relation            text CHECK (relation IN ('maintainer', 'reader')),
    subject_type        text CHECK (subject_type IN ('user', 'client', 'source')),
    subject_id          text,
    actor_source_id     text NOT NULL,
    actor_credential_id text NOT NULL,
    at                  timestamptz NOT NULL DEFAULT now(),
    -- A grant or revoke names its relation and subject; creation and deletion name neither.
    CHECK ((op IN ('grant', 'revoke'))
           = (relation IS NOT NULL AND subject_type IS NOT NULL AND subject_id IS NOT NULL))
);
