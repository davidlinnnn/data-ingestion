"""Gauges the admission CronJobs measure and the api exports (#98). A job's pod ends with its run,
so each run writes its values to job_gauge and the api's observe loop sets them, the pattern of
#261's adoption gauges. A gauge with one label stores its value in job_gauge.label; one with two
stores them as a JSON array (the handoff gauges by projection and kind, #412); one with none
stores ''. The dispatch gauges are the exception: the api measures them itself
(dispatcher.observe), and no job writes them."""

import json
from typing import Any

from prometheus_client import Gauge
from psycopg import AsyncConnection

_SPECS = (
    (
        "kp_admission_deletions_unenforced",
        "deletions applied more than 10 minutes ago and not enforced, each by the first reason"
        " that holds: silent (held by a projection with no take for 15 minutes),"  # handoff.SILENT
        " reset (held by a reset not acknowledged since) or held (a handoff record is possibly"
        " held)",
        ("reason",),
    ),
    (
        "kp_admission_documents_on_withdrawn",
        "live Documents whose current Canonical Revision a withdrawn version made",
        ("version",),
    ),
    (
        "kp_admission_documents_without_current",
        "live Documents created more than an hour ago with no current Canonical Revision",
        ("source_id",),
    ),
    (
        "kp_admission_requests_overdue",
        "process requests dispatched more than an hour ago and still queued or processing",
        ("adopted_version",),
    ),
    (
        "kp_admission_reruns_retrying",
        "latest Source Revisions with at least the warning count of retryable failures under"
        " the adoption, by the last failure's reason; the scan keeps retrying them",
        ("reason",),
    ),
    (
        "kp_admission_reruns_stopped",
        "latest Source Revisions the scan does not reopen until the next adoption, by the"
        " last request's reason: a non-retryable failure, a rejection or NO_CANDIDATE",
        ("reason",),
    ),
    (
        "kp_admission_requests_settled_by_scan",
        "process requests the scan's last run settled, each one a recompute after a report or"
        " a Knowledge Profile change did not settle (#332)",
        (),
    ),
    (
        "kp_admission_reconciled_requests",
        "dispatched requests the reconciler's last run settled or left, by outcome: running,"
        " recorded, redispatched or withdrawn",
        ("outcome",),
    ),
    ("kp_admission_reconcile_duration_seconds", "how long the reconciler's last run took", ()),
    (
        "kp_admission_expired_batches",
        "batches the last expiry run expired, cleaned, or left to the next run because storage"
        " failed, by outcome",
        ("outcome",),
    ),
    (
        "kp_admission_job_last_run_timestamp_seconds",
        "when each admission CronJob (enforce, scan, declare, reconcile, expire) last finished a"
        " run, Unix time",
        ("job",),
    ),
    # Measured by the api from the database (dispatcher.observe), not written by a job.
    (
        "kp_admission_requests_awaiting_dispatch",
        "process requests not dispatched, those the in-flight budgets hold back and those waiting"
        " out a failed start's backoff included",
        (),
    ),
    (
        "kp_admission_requests_awaiting_dispatch_oldest_seconds",
        "how long the oldest request awaiting dispatch has existed, a lost run the reconciler put"
        " back included; 0 when none awaits",
        (),
    ),
    (
        "kp_admission_requests_in_flight",
        "dispatched process requests still queued or processing, which the global in-flight"
        " budget (dispatcher.IN_FLIGHT) counts",
        (),
    ),
)
# The handoff gauges (admission spec §7.4 Logs and metrics), written by `declare`.
_HANDOFF_SPECS = (
    ("kp_handoff_owed", "records owed, by kind", ("projection", "kind")),
    ("kp_handoff_oldest_owed_seconds", "how long the record owed longest has been owed",
     ("projection",)),
    ("kp_handoff_seconds_since_pull", "seconds since the projection's last take",
     ("projection",)),
    ("kp_handoff_records_failing", "records with five failures or more in a row, not stopped",
     ("projection",)),
    ("kp_handoff_records_stopped", "records the platform offers no more after max_failed_reports"
     " deliveries of one write ended without success, until a new revision, a Redo or a Reset"
     " (#479, #507)",
     ("projection",)),
    ("kp_handoff_offers_over_24h", "open offers made more than 24 hours ago", ("projection",)),
    ("kp_handoff_offers_kept", "records whose kept offer has not ended: a later revision waits"
     " behind an earlier round (#520)",
     ("projection",)),
    ("kp_handoff_raising", "Documents a Knowledge Profile change or Redo has not reached yet",
     ("projection",)),
    ("kp_handoff_reset_pending", "records not acknowledged since the last reset",
     ("projection",)),
    ("kp_handoff_redo_pending", "records the last Redo reached, not acknowledged since",
     ("projection",)),
    ("kp_handoff_declaration_applied", "the number of each declaration last applied",
     ("projection", "kind")),
)  # fmt: skip
HANDOFF = tuple(name for name, _, _ in _HANDOFF_SPECS)
_LABELS = {name: labels for name, _, labels in _SPECS + _HANDOFF_SPECS}
GAUGES = {name: Gauge(name, doc, list(labels)) for name, doc, labels in _SPECS + _HANDOFF_SPECS}
_shown: dict[str, set[tuple[str, ...]]] = {name: set() for name in GAUGES}


async def record(conn: AsyncConnection, job: str, values: dict[str, dict[Any, float]]) -> None:
    """Replaces the values of each gauge in `values`, label value (a tuple of them for a gauge
    with two labels) to value, and marks the run of `job`, in one transaction."""
    async with conn.transaction():
        # Overlapping runs write one after another: else the later DELETE misses the earlier
        # run's rows and its INSERT collides with them (#497). observe's reads are not blocked.
        await conn.execute("LOCK TABLE job_gauge IN SHARE ROW EXCLUSIVE MODE")
        await conn.execute("DELETE FROM job_gauge WHERE name = ANY(%s)", (list(values),))
        for name, by_label in values.items():
            for label, value in by_label.items():
                stored = json.dumps(list(label)) if isinstance(label, tuple) else label
                await conn.execute(
                    "INSERT INTO job_gauge (name, label, value) VALUES (%s, %s, %s)",
                    (name, stored, value),
                )
        await conn.execute(
            "INSERT INTO job_gauge (name, label, value)"
            " VALUES ('kp_admission_job_last_run_timestamp_seconds', %s, extract(epoch FROM now()))"
            " ON CONFLICT (name, label) DO UPDATE SET value = EXCLUDED.value",
            (job,),
        )


async def observe(conn: AsyncConnection) -> None:
    """Sets the gauges from the jobs' last runs. A label a run no longer wrote is removed after
    the new values are set, so a scrape never reads a gauge missing."""
    rows = await (await conn.execute("SELECT name, label, value FROM job_gauge")).fetchall()
    found: dict[str, dict[tuple[str, ...], float]] = {name: {} for name in GAUGES}
    for name, label, value in rows:
        if name in found:
            count = len(_LABELS[name])
            key = tuple(json.loads(label)) if count > 1 else () if count == 0 else (label,)
            found[name][key] = value
    for name, gauge in GAUGES.items():
        for labels, value in found[name].items():
            (gauge.labels(*labels) if labels else gauge).set(value)
        for labels in _shown[name] - found[name].keys():
            if labels:  # a gauge with no label cannot be removed: it keeps its last value
                gauge.remove(*labels)
        _shown[name] = set(found[name])
