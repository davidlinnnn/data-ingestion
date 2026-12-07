"""A Source's Knowledge Profile (admission spec §2): the Projection Types it requires, and its
profile_seq, an opaque mark that the handoff's profile walk compares for equality (§7.4).

shortcut: `status` and the walk name a Source by its source_id alone, as the pilot deployment
holds one tenant; add the tenant when a deployment holds two.
"""

from psycopg import AsyncConnection


async def set_profile(
    conn: AsyncConnection, *, tenant_id: str, source_id: str, projections: list[str]
) -> str:
    """Sets the Source's Knowledge Profile and returns its profile_seq: a new one at each change,
    the same one for an unchanged profile."""
    cursor = await conn.execute(
        "INSERT INTO source (tenant_id, source_id, projections, profile_seq)"
        " VALUES (%s, %s, %s, gen_random_uuid()::text) ON CONFLICT (tenant_id, source_id)"
        " DO UPDATE SET projections = excluded.projections, profile_seq = excluded.profile_seq"
        " WHERE source.projections <> excluded.projections RETURNING profile_seq",
        (tenant_id, source_id, projections),
    )
    if changed := await cursor.fetchone():
        return changed[0]
    cursor = await conn.execute(
        "SELECT profile_seq FROM source WHERE tenant_id = %s AND source_id = %s",
        (tenant_id, source_id),
    )
    [(kept,)] = await cursor.fetchall()
    return kept
