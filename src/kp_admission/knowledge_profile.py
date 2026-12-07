"""A Source's Knowledge Profile (admission spec §2): the Projection Types it requires, and its
profile_seq, an opaque mark that the handoff's profile walk compares for equality (§7.4).

shortcut: `status` and the walk name a Source by its source_id alone, as the pilot deployment
holds one tenant; add the tenant when a deployment holds two.
"""

from psycopg import AsyncConnection

# A Source's process requests waiting for projections that name a name the profile change
# removes, read through request_unsettled and locked in request_id order, as settle locks a
# Document's; then those names leave their recorded projections (§5.5).
#
# Lock rule: a transaction that locks requests of more than one Document takes them in
# request_id order, with a lock that does not conflict with KEY SHARE. Writing a foreign key to
# a request (a batch item naming it) takes KEY SHARE on it, in an order of its own, without the
# requests' order: FOR UPDATE here deadlocked with a declaration. NO KEY UPDATE still waits for
# settle's and cancel's FOR UPDATE, so the two still take turns on a request. And a
# transaction that reads the profile to record it on a request (requests.record_outcome) holds
# the Source's KEY SHARE to its commit, which this transaction's FOR UPDATE of the Source waits
# for: else a request it cannot see yet keeps a name it removes, for good if it is added back.
_WAITING = """
SELECT u.request_id FROM request u JOIN document d ON d.document_uid = u.document_uid
WHERE d.tenant_id = %s AND d.source_id = %s AND u.kind = 'process' AND u.state = 'succeeded'
  AND u.final_state IS NULL AND u.projections IS NOT NULL
  AND EXISTS (SELECT 1 FROM jsonb_array_elements(u.projections) e
              WHERE e ->> 'projection' = ANY(%s))
ORDER BY u.request_id FOR NO KEY UPDATE OF u
"""
_NARROW = """
UPDATE request r SET updated_at = now(), projections = (
    SELECT coalesce(jsonb_agg(e ORDER BY n), '[]')
    FROM jsonb_array_elements(r.projections) WITH ORDINALITY AS t(e, n)
    WHERE NOT e ->> 'projection' = ANY(%s))
WHERE r.request_id = ANY(%s)
"""


async def set_profile(
    conn: AsyncConnection, *, tenant_id: str, source_id: str, projections: list[str]
) -> str:
    """Sets the Source's Knowledge Profile and returns its profile_seq: a new one at each change,
    the same one for an unchanged profile. In the same transaction a name the change removes
    leaves the recorded projections of the Source's requests waiting for projections (§5.5), so
    adding it back, before or after the recompute walk, does not bring it back. A canonical end
    in flight, which records the profile on its request, finishes first: this waits for its
    hold on the Source, then sees its request waiting (the lock rule above)."""
    async with conn.transaction():
        cursor = await conn.execute(
            "SELECT projections FROM source WHERE tenant_id = %s AND source_id = %s FOR UPDATE",
            (tenant_id, source_id),
        )
        before = await cursor.fetchone()
        cursor = await conn.execute(
            "INSERT INTO source (tenant_id, source_id, projections, profile_seq)"
            " VALUES (%s, %s, %s, gen_random_uuid()::text) ON CONFLICT (tenant_id, source_id)"
            " DO UPDATE SET projections = excluded.projections, profile_seq = excluded.profile_seq"
            " WHERE source.projections <> excluded.projections RETURNING profile_seq",
            (tenant_id, source_id, projections),
        )
        if changed := await cursor.fetchone():
            if removed := [p for p in (before[0] if before else []) if p not in projections]:
                cursor = await conn.execute(_WAITING, (tenant_id, source_id, removed))
                waiting = [request_id for (request_id,) in await cursor.fetchall()]
                await conn.execute(_NARROW, (removed, waiting))
            return changed[0]
        cursor = await conn.execute(
            "SELECT profile_seq FROM source WHERE tenant_id = %s AND source_id = %s",
            (tenant_id, source_id),
        )
        [(kept,)] = await cursor.fetchall()
        return kept
