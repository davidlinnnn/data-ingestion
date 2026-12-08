"""#476: the example owners' removals-only takes measured on a Temporal dev server, with the loads
of #465's harness (docs/validation/465/measure.py, of which this is a copy) and four more:

    .venv/bin/python docs/validation/476/measure.py [--root DIR] [--out FILE] [LOAD ...]

`--root` runs the examples and the SDK of another tree instead of this one's: the code before
#476, unpacked with `git archive`. Its `WikiRun` and `IndexRun` have no removal fields; the
pending bound is then `in_flight` alone.

Each load runs `examples/per_resource.py` (or `per_document.py`) as it is, against the in-memory
platform on a frozen clock (an offer is made once and never offered again), on its own task
queue of the one dev server this script starts on a free port, with Temporal's defaults (2,000
pending activities, a suggestion to continue as new at 4,096 events or 4 MiB). The fake's
handles are given the length of a real handoff token (221 characters,
`kp_admission.handoff._sign` with a 36-character revision id), and identifiers the platform's
form (`doc_` and 32 hex digits), so what continue-as-new carries has the size it would have.
A failing store raises on every publish: each change takes its three attempts (1 s and 2 s apart)
and then `give_up`. Activities that block run on a default executor of 400 threads, not the
interpreter's few, so a slow store holds a thread per call as a real driver would hold a
connection. The examples' WARNING line per failed attempt is off (`logging.disable`).

A load with `remove_at` deletes, that many seconds into the run, a Document that was written
before the run, on a Resource of its own, and times from the delete call until the fake shows
it removed (taken, removed by the store, `done`): the wait a Source sees on its delete request,
which shows DELETION_STALLED 10 minutes after the deletion. With `victims` it deletes that many
at once, each on its own Resource, and times until the last is removed. A load with `events`
lowers the count at which a run continues as new, so that the wait before continue-as-new
falls inside the slow generations: there the removals-only takes must stop at twice `events`.
A load with `removals_only` must make at least one removals-only take, and one with
`removed_within` must remove its Document within that many seconds (`removal_poll` and the
removal's own time): the tree before #476 fails exactly these checks, its negative control.

For every run of the chain: its events, its takes, its workflow tasks failed by cause, its replay
by `Replayer`; for every continue-as-new, the bytes it carried and which input turned true first
after the run's last take: the count (`events`), Temporal's suggestion, or both. Over the chain:
the longest gap between two takes, the batch sizes (first attempts of `generate`), the peak of
pending activities sampled every half second. Writes evidence.json next to this file (merging
the loads run into what is there) and checks each load's ranges, printing a FAILED line per
check that does not hold."""

import asyncio
import collections
import json
import logging
import random
import shutil
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if "--root" in sys.argv:  # the tree before #476
    i = sys.argv.index("--root")
    ROOT = Path(sys.argv[i + 1]).resolve()
    del sys.argv[i : i + 2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import kp_sdk.fake_platform as fake_platform  # noqa: E402
from temporalio import activity  # noqa: E402
from temporalio.api.enums.v1 import (  # noqa: E402
    SuggestContinueAsNewReason,
    WorkflowTaskFailedCause,
)
from temporalio.testing import WorkflowEnvironment  # noqa: E402
from temporalio.worker import Replayer, Worker  # noqa: E402

import examples.per_document as pd  # noqa: E402
import examples.per_resource as pr  # noqa: E402

logging.disable(logging.WARNING)  # a traceback per failed attempt would load this process
TOKEN = 221
DELETION_TARGET = 600.0  # seconds: kp_admission.shown.DELETION_TARGET
LOADS = {
    "fail_5000": dict(docs=5000, store="fail"),
    "fail_10000": dict(docs=10000, store="fail"),
    "wait_5000": dict(docs=5000, size=100, window=2, store="ok"),
    "in_flight_500_fail_5000": dict(docs=5000, store="fail", in_flight=500),
    "index_fail_800": dict(kind="index", docs=800, store="fail"),
    "waiting_fail_20000": dict(docs=20000, resources=1000, size=20, store="fail", remove_at=60),
    "waiting_ok_20000": dict(docs=20000, resources=1000, size=20, store="ok", remove_at=60),
    "removal_slow_5": dict(docs=400, store="slow", seconds=5, remove_at=8),
    "removal_slow_120": dict(
        docs=300, store="slow", seconds=120, remove_at=30, removals_only=True, removed_within=65
    ),
    "removal_staggered_120": dict(docs=300, store="staggered", seconds=120, remove_at=150),
    # #476: the wait before continue-as-new, a per-Document round, many removals at capacity
    "removal_continuing_120": dict(
        docs=100, store="slow", seconds=120, in_flight=200, events=100, remove_at=30,
        removals_only=True, removed_within=65,
    ),
    "removal_stopped_300": dict(  # the pause starts near event 130: one poll, then the stop
        docs=100, store="slow", seconds=300, in_flight=200, events=70, remove_at=150,
        removals_only=True,
    ),
    "index_removal_slow_120": dict(
        kind="index", docs=40, store="slow", seconds=120, remove_at=30, removals_only=True,
        removed_within=65,
    ),
    "removals_at_capacity_200": dict(
        docs=300, store="slow", seconds=120, victims=200, remove_at=30, removals_only=True
    ),
}


class _Handle:
    def __init__(self) -> None:
        self.hex = (uuid.uuid4().hex * 7)[:TOKEN]


class _Uuid:
    uuid4 = staticmethod(_Handle)


fake_platform.uuid = _Uuid  # the fake's handle stands in for the wire's token
assert len(fake_platform.uuid.uuid4().hex) == TOKEN


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def ident(prefix: str, i: int) -> str:
    return f"{prefix}_{i:032x}"


class Store(pr.Wiki):
    def __init__(self, mode: str, seconds: float) -> None:
        super().__init__()
        self.mode, self.seconds = mode, seconds

    def publish(self, *args):
        if self.mode == "fail":
            raise RuntimeError("refused")
        if self.mode == "slow":
            time.sleep(self.seconds)
        if self.mode == "staggered":  # between half and all of `seconds`
            time.sleep(random.uniform(self.seconds / 2, self.seconds))
        return super().publish(*args)


class FailingIndex(pd.Index):
    def put(self, *args):
        raise RuntimeError("refused")


class SlowIndex(pd.Index):
    def __init__(self, seconds: float) -> None:
        super().__init__()
        self.seconds = seconds

    def put(self, *args):
        time.sleep(self.seconds)
        return super().put(*args)



def counting(owner: pr.WikiActivities, sizes: list[int]) -> list:
    real = owner.generate

    @activity.defn(name="generate")
    async def generate(resource_id: str, batch: list[pr.Taken]) -> None:
        if activity.info().attempt == 1:
            sizes.append(len(batch))
        await real(resource_id, batch)

    return [generate if a.__name__ == "generate" else a for a in owner.activities()]


def decided(events: list, count: int) -> dict:
    """At the first workflow task started after the run's last take was scheduled at which the
    count or Temporal's suggestion holds: which, the event, the history's bytes, the reasons."""
    takes = [
        e.event_id
        for e in events
        if e.activity_task_scheduled_event_attributes.activity_type.name == "take"
    ]
    for e in events:
        if e.event_id > (takes[-1] if takes else 0) and e.HasField(
            "workflow_task_started_event_attributes"
        ):
            a = e.workflow_task_started_event_attributes
            by_count, by_flag = e.event_id >= count, a.suggest_continue_as_new
            if by_count or by_flag:
                by = "both" if by_count and by_flag else "count" if by_count else "flag"
                return dict(by=by, event=e.event_id, bytes=a.history_size_bytes,
                            reasons=list(a.suggest_continue_as_new_reasons))
    return dict(by="none")


async def run_load(client, name: str, o: dict) -> dict:
    kind, n, resources = o.get("kind", "wiki"), o["docs"], o.get("resources", 0)
    random.seed(name)  # the staggered store's times (threads draw in the order they run)
    fake = fake_platform.FakePlatform(wait=1800, now=Clock())
    victims = [(ident("doc", 10**9 + v), ident("res", 10**9 + v)) for v in range(o.get("victims", 1))]
    index = SlowIndex(o.get("seconds", 0.0)) if o["store"] == "slow" else pd.Index()
    if "remove_at" in o:  # written before the run: its deletion owes a removal
        for victim, victim_resource in victims:
            fake.publish(victim, victim_resource, ident("crv", 10**9), b"x")
            [work] = await fake.take(1)
            if kind == "wiki":
                owner = pr.WikiActivities(fake, pr.Wiki())
                await owner.generate(victim_resource, [pr.Taken(work, 0.0)])
            else:
                await pd.IndexActivities(fake, pd.Index()).write(work)
            assert fake.status(victim, victim_resource).state == "done"
    for i in range(n):
        resource = ident("res", (i if resources == 0 else i % resources) if kind == "wiki" else 0)
        fake.publish(ident("doc", i), resource, ident("crv", i), b"x")
    sizes: list[int] = []
    in_flight = o.get("in_flight", 100)
    if kind == "wiki":
        owner = pr.WikiActivities(fake, Store(o["store"], o.get("seconds", 0.0)))
        activities = counting(owner, sizes)
        batching = pr.Batching(size=o.get("size", 1), window=o.get("window", 600), poll=1.0)
        run = pr.WikiRun(batching, until_idle=True, in_flight=in_flight, events=o.get("events", 4000))
        workflow, count = pr.GenerateWiki, run.events
        # with #476 one `still_removing` more: it can be pending as a queued removal starts
        bound = in_flight + (run.removals_in_flight + 1 if hasattr(run, "removals_in_flight") else 0)
    else:
        index = FailingIndex() if o["store"] == "fail" else index
        activities = pd.IndexActivities(fake, index).activities()
        run = pd.IndexRun(until_idle=True, idle=1.0, events=o.get("events", 4000))
        workflow, count = pd.IndexDocuments, run.events
        bound = pd.TAKE + getattr(run, "removals_in_flight", 0)
    queue, samples, removal = uuid.uuid4().hex, [], {}
    start = time.monotonic()
    async with Worker(client, task_queue=queue, workflows=[workflow], activities=activities,
                      max_concurrent_activities=max(200, 2 * in_flight)):
        handle = await client.start_workflow(workflow.run, run, id=queue, task_queue=queue)

        async def sample() -> None:
            while True:
                try:
                    raw = (await client.get_workflow_handle(queue).describe()).raw_description
                    samples.append(len(raw.pending_activities))
                except Exception:  # between two runs of the chain
                    pass
                await asyncio.sleep(0.5)

        async def remove(at: float) -> None:
            await asyncio.sleep(at)
            for victim, _ in victims:
                fake.delete(victim)
            deleted = time.monotonic()
            while any(fake.status(*v).state != "removed" for v in victims):
                await asyncio.sleep(0.2)
            removal["removed_s"] = round(time.monotonic() - deleted, 1)

        helpers = [asyncio.create_task(sample())]
        if "remove_at" in o:
            helpers.append(asyncio.create_task(remove(o["remove_at"])))
        try:
            await asyncio.wait_for(handle.result(), o.get("timeout", 3600))
            finished = True
        except TimeoutError:
            finished = False
            await handle.terminate()
        for helper in helpers:
            helper.cancel()
    wall = round(time.monotonic() - start, 1)
    rows, run_id, take_times = [], handle.first_execution_run_id, []
    while run_id:
        history = await client.get_workflow_handle(queue, run_id=run_id).fetch_history()
        events = history.events
        names = {
            e.event_id: e.activity_task_scheduled_event_attributes.activity_type.name
            for e in events
            if e.HasField("activity_task_scheduled_event_attributes")
        }
        take_times += [  # either take: the removals-only one is a take too
            e.event_time.ToDatetime(UTC)
            for e in events
            if names.get(e.event_id) in ("take", "take_removals")
        ]
        removals_only = [i for i, name in names.items() if name == "take_removals"]
        failed = collections.Counter(
            WorkflowTaskFailedCause.Name(e.workflow_task_failed_event_attributes.cause)
            for e in events
            if e.HasField("workflow_task_failed_event_attributes")
        )
        replay = await Replayer(workflows=[workflow]).replay_workflow(
            history, raise_on_replay_failure=False
        )
        last = events[-1]
        row = dict(events=len(events), takes=list(names.values()).count("take"),
                   removals_only_takes=len(removals_only),
                   last_removals_only_take_event=max(removals_only, default=None),
                   removals_only_take_events=sorted(removals_only),
                   working_calls=list(names.values()).count("still_removing"),
                   failed_tasks=dict(failed), replay_ok=replay.replay_failure is None)
        if last.HasField("workflow_execution_continued_as_new_event_attributes"):
            carried = last.workflow_execution_continued_as_new_event_attributes
            row["carried_bytes"] = sum(len(p.data) for p in carried.input.payloads)
            row["decided"] = decided(events, count)
            run_id = carried.new_execution_run_id
        else:
            run_id = ""
        rows.append(row)
    gaps = [(b - a).total_seconds() for a, b in zip(take_times, take_times[1:], strict=False)]
    sizes.sort()
    return dict(
        load=o, finished=finished, wall_s=wall, runs=len(rows), pending_bound=bound,
        removals_only_takes=sum(r["removals_only_takes"] for r in rows),
        longest_run_events=max(r["events"] for r in rows),
        longest_take_gap_s=round(max(gaps, default=0), 1),
        generations=len(sizes), batch_median=sizes[len(sizes) // 2] if sizes else None,
        batch_min=sizes[0] if sizes else None, batch_max=sizes[-1] if sizes else None,
        removal_s=removal.get("removed_s"),
        max_carried_bytes=max((r["carried_bytes"] for r in rows if "decided" in r), default=None),
        peak_pending=max(samples, default=0),
        failed_tasks=sum((collections.Counter(r["failed_tasks"]) for r in rows),
                         collections.Counter()),
        every_run_replays=all(r["replay_ok"] for r in rows),
        decided=collections.Counter(r["decided"]["by"] for r in rows if "decided" in r),
        max_bytes_at_decision=max((r["decided"].get("bytes", 0) for r in rows if "decided" in r),
                                  default=0),
        runs_detail=rows,
    )


EVENTS_REASON = SuggestContinueAsNewReason.SUGGEST_CONTINUE_AS_NEW_REASON_TOO_MANY_HISTORY_EVENTS


def by_count(d: dict) -> bool:
    """The count decided: alone, or with Temporal's suggestion made for the event count only (a
    size-triggered suggestion at the same task is the case "the count decides" does not cover)."""
    return d["by"] == "count" or (d["by"] == "both" and d["reasons"] == [EVENTS_REASON])


def checks(name: str, r: dict) -> list[str]:
    """Ranges with a lower bound; a list of what does not hold."""
    o = r["load"]
    continued = [x for x in r["runs_detail"] if "decided" in x]
    expect = [
        ("finished", r["finished"]),
        ("every run replays", r["every_run_replays"]),
        ("no failed workflow task", not r["failed_tasks"]),
        ("0 < longest run <= 10,240 events", 0 < r["longest_run_events"] <= 10240),
        ("0 < peak pending <= in_flight + removals_in_flight + 1 (the takes included; for an"
         " index, TAKE + removals_in_flight)", 0 < r["peak_pending"] <= r["pending_bound"]),
        ("every continue point carried 0 < bytes < 512 KiB",
         all(0 < x["carried_bytes"] < 512 * 1024 for x in continued)),
        ("every continue point decided by the count; a suggestion with it only for the event count",
         all(by_count(x["decided"]) for x in continued)),
    ]
    if o.get("removals_only"):  # the tree before #476 fails this: its negative control
        expect.append(("at least one removals-only take", r["removals_only_takes"] >= 1))
    if "removed_within" in o:  # removal_poll (60 s) and the removal's own time; fails before #476
        expect.append((f"0 < removal <= {o['removed_within']} s",
                       0 < (r["removal_s"] or 0) <= o["removed_within"]))
    if "events" in o:  # each removals-only take decided below twice `events`
        expect.append(("every removals-only take scheduled below 2 x events + 20", all(
            x["last_removals_only_take_event"] is None
            or x["last_removals_only_take_event"] < 2 * o["events"] + 20
            for x in r["runs_detail"])))
    if "remove_at" in o:
        expect.append(("0 < removal < 10 min", 0 < (r["removal_s"] or 0) < DELETION_TARGET))
        expect.append(("0 < longest take gap < 10 min",
                       0 < r["longest_take_gap_s"] < DELETION_TARGET))
    return [f"FAILED {name}: {what}" for what, holds in expect if not holds]


async def main(names: list[str], path: Path) -> None:
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(400))
    evidence = json.loads(path.read_text()) if path.exists() else {}
    async with await WorkflowEnvironment.start_local(
        dev_server_existing_path=shutil.which("temporal")
    ) as env:
        for name in names:
            r = await run_load(env.client, name, LOADS[name])
            r["checks_failed"] = checks(name, r)
            evidence[name] = r
            short = {k: v for k, v in r.items() if k not in ("runs_detail", "load")}
            print(name, json.dumps(short, default=str), flush=True)
            for line in r["checks_failed"]:
                print(line, flush=True)
            path.write_text(json.dumps(evidence, indent=1, default=str) + "\n")


if __name__ == "__main__":
    args = sys.argv[1:]
    out = Path(__file__).with_name("evidence.json")  # with --root, pass --out
    if "--out" in args:  # for loads run side by side, merged afterwards
        i = args.index("--out")
        out, args = Path(args[i + 1]), args[:i] + args[i + 2:]
    asyncio.run(main(args or list(LOADS), out))
