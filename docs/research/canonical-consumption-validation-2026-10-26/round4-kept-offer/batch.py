#!/usr/bin/env python3
"""Round 4 (#478) batch runner. PROTOTYPE.

`python3 -B batch.py reproduce` reruns round 3's thirteen groups with round 3's
model, unchanged, and compares each raw file's SHA-256 with round 3's
results/metadata.json. `python3 -B batch.py groups` runs every group of
GROUPS below. Raw records go outside git, to RAW; one summary line per group
goes to results/groups.jsonl.
"""
import sys
sys.dont_write_bytecode = True
import concurrent.futures
from collections import Counter
import hashlib
import json
from pathlib import Path
import time

HERE = Path(__file__).resolve().parent
ROUND3 = HERE.parent / 'round3-platform-ack'
sys.path.insert(0, str(ROUND3))
sys.path.insert(0, str(HERE))
from model import Sim            # noqa: E402  round 3's model, not edited
import run as round3_run         # noqa: E402
from kept import Kept            # noqa: E402

RAW = Path('/Users/david/archive/data-ingestion-478-evidence/raw')
WORKERS = 6
SEEDS = range(1000)
MAIN = [('W-real', 'W-real', True, False), ('W-rewind_declared', 'W-rewind', True, False),
        ('W-real_mid-restore', 'W-real', True, True)]
MEASURED = [('W-rewind_undeclared', 'W-rewind', False, False), ('W-drift', 'W-drift', True, False)]
ROUND3_SHA = json.loads((ROUND3 / 'results' / 'metadata.json').read_text())['raw_sha256']
GROUPS = ([('%s_%s' % (v, name), v, w, d, x) for v in ('P', 'K') for name, w, d, x in MAIN + MEASURED]
          + [('%s_W-real' % v, v, 'W-real', True, False) for v in ('K-late', 'K-nohold', 'K-delete')]
          + [('K-late_W-real_mid-restore', 'K-late', 'W-real', True, True)]
          + [('K-anyrev_%s' % name, 'K-anyrev', w, d, x) for name, w, d, x in MAIN]
          # round 3's controls with the rule: each must still fail as it did without it
          + [('K+%s_W-real' % v, 'K/' + v, 'W-real', True, False)
             for v in ('D-only', 'N-order', 'N-rev', 'N-reg', 'N-reoffer', 'N-window', 'N-wback')]
          + [('K+N-epoch_W-real_mid-restore', 'K/N-epoch', 'W-real', True, True)]
          # a stress group: every attempt slow, so many more retrieval offers are kept
          + [('%s_W-real-slow' % v, v, 'W-real', True, False) for v in ('P', 'K', 'K-late', 'K-delete')])
SUMS = ('offers', 'offers_kept', 'confirm_go_kept', 'confirm_go_after_offer_ended', 'confirm_done_kept',
        'kept_ended_ack', 'kept_ended_failed', 'kept_ended_silence', 'kept_ended_hold', 'kept_ended_window',
        'store_regressions', 'offers_revoked', 'confirm_go', 'confirm_stale', 'confirm_busy', 'commits',
        'late_revision', 'late_ineligible', 'writes_abandoned_past_window', 'expired_offered')


class Slow(Kept):
    """Every attempt takes 25-85 ticks (round 3: 15% do). Not a round-3 workload."""
    def work_delay(self, run):
        self.r.random()     # the same draws as round 3, so the rest of the seed's stream is unshifted
        self.metrics['slow_attempts'] += 1
        return self.r.randint(25, 85)


def chunk(cls_name, variant, workload, declared, extra, seeds):
    cls = dict(Sim=Sim, Kept=Kept, Slow=Slow)[cls_name]
    rows = []
    for seed in seeds:
        row = cls(seed, variant, workload, declare=declared, extra_restore=extra).run()
        del row['trace_tail']
        rows.append(row)
    return rows


def spread(values):
    values = sorted(values)
    if not values:
        return None
    return dict(n=len(values), mean=round(sum(values) / len(values), 2), median=values[len(values) // 2],
                p95=values[int(.95 * (len(values) - 1))], max=values[-1])


def waits(rows):
    """Wait to the first offer of each new seq, per class, over all seeds (round 3's latency)."""
    agg = {}
    for row in rows:
        for key, (n, total, longest) in row['latency'].items():
            a = agg.setdefault(key.split('|')[0], [0, 0, 0])
            a[0], a[1], a[2] = a[0] + n, a[1] + total, max(a[2], longest)
    return {k: dict(first_offers=a[0], mean=round(a[1] / a[0], 2), max=a[2]) for k, a in sorted(agg.items())}


def run_groups(groups, out_dir, cls_name):
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=WORKERS) as pool:
        for label, variant, workload, declared, extra in groups:
            started = time.perf_counter()
            name = 'Slow' if label.endswith('-slow') else cls_name
            futures = [pool.submit(chunk, name, variant, workload, declared, extra, list(range(b, b + 20)))
                       for b in range(SEEDS.start, SEEDS.stop, 20)]
            rows = sorted((row for f in futures for row in f.result()), key=lambda r: r['seed'])
            path = out_dir / (label + '.jsonl')
            with path.open('w') as out:
                for row in rows:
                    out.write(json.dumps(row, sort_keys=True, default=repr) + '\n')
            verdicts = Counter(row['verdict'] for row in rows)
            violations = Counter(v for row in rows for v in row['violations'])
            line = dict(label=label, variant=variant, workload=workload, declared=declared, extra_restore=extra,
                        seeds='%d-%d' % (SEEDS.start, SEEDS.stop - 1), verdicts=dict(verdicts),
                        seeds_with=dict(violations), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                        wall_seconds=round(time.perf_counter() - started, 1),
                        sums={k: sum(row['metrics'].get(k, 0) for row in rows) for k in SUMS},
                        seeds_with_metric={k: sum(bool(row['metrics'].get(k)) for row in rows)
                                           for k in ('offers_kept', 'store_regressions',
                                                     'confirm_go_after_offer_ended')},
                        work_repeats=sum(row['work_repeats'] for row in rows),
                        first_offer_wait=waits(rows),
                        judge_latency=spread([x for row in rows for x in row['judge_latency']]))
            if label in ROUND3_SHA:     # the same label in round 3: the raw file must be identical
                line['identical_to_round3'] = line['sha256'] == ROUND3_SHA[label]
            summary.append(line)
            print(json.dumps(line, sort_keys=True), flush=True)
    return summary


def main():
    what = sys.argv[1]
    if what == 'reproduce':
        expected = ROUND3_SHA
        summary = run_groups(round3_run.GROUPS, RAW / 'round3-rerun', 'Sim')
        bad = [s['label'] for s in summary if s['sha256'] != expected[s['label']]]
        (HERE / 'results').mkdir(exist_ok=True)
        (HERE / 'results' / 'reproduce.jsonl').write_text(
            ''.join(json.dumps(dict(s, round3_sha256=expected[s['label']], identical=s['label'] not in bad),
                               sort_keys=True) + '\n' for s in summary))
        print('IDENTICAL' if not bad else 'DIFFERENT %s' % bad, flush=True)
        sys.exit(1 if bad else 0)
    elif what == 'groups':
        only = sys.argv[2:]
        groups = [g for g in GROUPS if not only or g[0] in only]
        summary = run_groups(groups, RAW / 'round4', 'Kept')   # P through Kept: identical to round 3
        (HERE / 'results').mkdir(exist_ok=True)
        path = HERE / 'results' / 'groups.jsonl'
        old = {}
        if path.exists():
            old = {json.loads(l)['label']: l for l in path.read_text().splitlines()}
        for s in summary:
            old[s['label']] = json.dumps(s, sort_keys=True)
        path.write_text(''.join(old[g[0]] + '\n' for g in GROUPS if g[0] in old))
        print('COMPLETE', flush=True)


if __name__ == '__main__':
    main()
