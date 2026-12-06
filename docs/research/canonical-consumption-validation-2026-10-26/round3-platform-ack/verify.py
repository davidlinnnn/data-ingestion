#!/usr/bin/env python3
"""Recompute round 3's evidence and report from the raw records (#406). PROTOTYPE.

`verify.py --write` rebuilds results/evidence.json and REPORT.md from
results/raw/. `verify.py` checks that both equal what the raw records give.
Without results/raw/ (it is not committed) the report is checked against
results/evidence.json only, and the output says so.
"""
import sys
sys.dont_write_bytecode = True
from collections import Counter
import hashlib
import json

from model import ROOT, INVARIANTS, workload
from run import DATA, GROUPS, CODE
from scenarios import EXPECTED, NOT_APPLICABLE, observe

ROUND2 = {   # from ../round2/REPORT.md
    'W-real': 'b4c910e5b01b11a4050524b8e8cc732f9413cfb118556a7e7c4f6b643f93038d',
    'W-rewind': '07f7c8083e7feb9c244426baedbbe242653f1e9d369db99c516e82e488720371',
    'W-drift': 'db442a835fa8c3446a120fb04c33c816e5f14142741a4a8f8916c02cfc5c01fd',
    'round2/model.py': 'debe2c8d30ce6e6dd456f181464c427b3f0413cea427c78629346dc37242eb52',
    'part_b.py': '97b602f4afba5ae583628fecaa832d364ce96ef682782816d0d63ae47fa23796',
}
LIVENESS = ('L0', 'L1', 'L2', 'Lq', 'L5')
SUMS = ('offers', 'offers_removal', 'offers_daily', 'offers_bulk', 'acks_accepted', 'acks_old_ignored',
        'confirm_go', 'confirm_stale', 'confirm_busy', 'confirm_done', 'commits', 'runs',
        'skips_by_one_read', 'expired_offered', 'expired_writing', 'offers_revoked', 'failed_reports',
        'writes_abandoned_past_window', 'late_ineligible', 'late_revision', 'redo_declared',
        'redo_records', 'restores_declared', 'reports_rejected_epoch', 'restore_gate_flips',
        'fact_based_flip_backs', 'S1_boundaries', 'judged_while_a_projection_is_silent',
        'alerts_never_succeeds', 'report_giveups', 'crash_lost_reports', 'extends', 'switch_waits',
        'runs_partial', 'runs_void', 'action_delete')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stats(values):
    if not values:
        return dict(n=0)
    ordered = sorted(values)
    return dict(n=len(ordered), mean=round(sum(ordered) / len(ordered), 3),
                p95=ordered[max(0, -(-95 * len(ordered) // 100) - 1)], max=ordered[-1])


def workload_digests():
    digests = {}
    for name in ('W-real', 'W-rewind', 'W-drift'):
        pairs = [(s, hashlib.sha256(json.dumps(workload(s, name)).encode()).hexdigest()) for s in range(1000)]
        digests[name] = dict(digest=hashlib.sha256(json.dumps(pairs).encode()).hexdigest(), by_seed=dict(pairs))
        assert digests[name]['digest'] == ROUND2[name], name
    return digests


def summarize(label, variant, name, declared, extra, rows, digests):
    assert [r['seed'] for r in rows] == list(range(1000)), label
    summary = dict(label=label, variant=variant, workload=name, declared=declared, runs=len(rows),
                   verdicts=Counter(), failed_seeds=Counter(), quiescent=0, sums=Counter(),
                   first_witness={}, classes={}, work_repeats=0)
    latency, judge, seeds = {}, [], []
    for r in rows:
        assert (r['variant'], r['workload'], r['declared'], r['extra_restore']) == (variant, name, declared, extra), label
        assert r['workload_hash'] == digests[name]['by_seed'][r['seed']], (label, r['seed'])
        assert set(r['violations']) <= set(INVARIANTS), (label, r['seed'])
        verdict = 'FAIL' if r['violations'] else ('UNKNOWN' if r['unknown'] else 'PASS')
        assert verdict == r['verdict'] and (verdict != 'PASS' or r['quiescent'])
        summary['verdicts'][verdict] += 1
        summary['quiescent'] += r['quiescent']
        summary['failed_seeds'].update(r['violations'].keys())
        for key in SUMS:
            summary['sums'][key] += r['metrics'].get(key, 0)
        summary['work_repeats'] += r['work_repeats']
        for invariant, witness in r['witnesses'].items():
            summary['first_witness'].setdefault(invariant, dict(seed=r['seed'], time=witness['time'],
                                                                detail=witness['detail'], trace=witness['trace']))
        cls = '+'.join(sorted(r['violations'])) or ('UNKNOWN' if r['unknown'] else 'converged')
        summary['classes'].setdefault(cls, dict(seeds=0, smallest=r['seed']))['seeds'] += 1
        for key, (n, total, longest) in r['latency'].items():
            agg = latency.setdefault(key, [0, 0, 0])
            agg[0], agg[1], agg[2] = agg[0] + n, agg[1] + total, max(agg[2], longest)
        judge += r['judge_latency']
        seeds.append([r['seed'], verdict, sorted(r['violations']), r['metrics'].get('fact_based_flip_backs', 0),
                      r['metrics'].get('S1_boundaries', 0)])
    summary['converged'] = sum(1 for r in rows if r['quiescent'] and not set(r['violations']) & set(LIVENESS))
    summary['offer_wait'] = {key: dict(first_offers=n, mean=round(total / n, 3), max=longest)
                             for key, (n, total, longest) in sorted(latency.items())}
    summary['deletion_to_judgment'] = stats(judge)
    summary['seeds'] = seeds
    for key in ('verdicts', 'failed_seeds', 'sums'):
        summary[key] = dict(summary[key])
    return summary


def deterministic():
    rows = []
    for name, matrix in EXPECTED.items():
        for variant in matrix:
            _, row = observe(name, variant)
            rows.append(dict(scenario=name, variant=variant, expected=row['expected'], observed=row['observed'],
                             unmet=row['unmet'], watch_notes=row['watch_notes'], matches=row['matches_expected']))
    return rows


def build():
    digests = workload_digests()
    assert sha(ROOT.parent / 'round2' / 'model.py') == ROUND2['round2/model.py']
    assert sha(ROOT.parent / 'part_b.py') == ROUND2['part_b.py']
    metadata = json.loads((DATA / 'metadata.json').read_text())
    code = {name: sha(ROOT / name) for name in CODE}
    assert code == metadata['code'], 'the code changed after the batches ran'
    groups = {}
    for label, variant, name, declared, extra in GROUPS:
        path = DATA / 'raw' / (label + '.jsonl')
        assert sha(path) == metadata['raw_sha256'][label], label
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        groups[label] = summarize(label, variant, name, declared, extra, rows, digests)
    a, b = groups['P_W-rewind_undeclared'], groups['P_W-drift']
    same = [x[1:] for x in a['seeds']] == [x[1:] for x in b['seeds']] and a['sums'] == b['sums']
    scenarios = deterministic()
    stored = [json.loads(line) for line in (DATA / 'deterministic.jsonl').read_text().splitlines()]
    assert [(r['scenario'], r['variant'], r['observed'], r['matches_expected']) for r in stored] == \
        [(r['scenario'], r['variant'], r['observed'], r['matches']) for r in scenarios]
    return dict(groups=groups, scenarios=scenarios, undeclared_equals_drift=same,
                workload_digests={k: v['digest'] for k, v in digests.items()}, code=code,
                round2={k: ROUND2[k] for k in ('round2/model.py', 'part_b.py')},
                environment={k: metadata[k] for k in ('python', 'platform', 'workers', 'command', 'start', 'end')},
                raw_sha256=metadata['raw_sha256'], wall_seconds=metadata['wall_seconds'])


def table(head, rows):
    return ['| ' + ' | '.join(head) + ' |', '| ' + ' | '.join('---' for _ in head) + ' |'] + \
           ['| ' + ' | '.join(str(c) for c in row) + ' |' for row in rows]


def report(e):
    g = e['groups']
    lines = ['# Ticket 406, round 3 — report', '',
             'Generated by `verify.py --write` from `results/raw/` and checked by `verify.py`. '
             'The protocol, its rules and every predicate are in `MAPPING.md`. This is a prototype: '
             'it answers whether the mechanism holds in the model, and the limits at the end say what the model leaves out.', '',
             '## What ran', '',
             'Command: `%s`, then `python3 -B verify.py --write`. Python `%s` on `%s`, %d workers. Seeds 0–999 in every group.' %
             (e['environment']['command'], e['environment']['python'].split()[0], e['environment']['platform'],
              e['environment']['workers']), '']
    lines += table(['Workload', 'SHA-256 of ordered seed/hash pairs', 'Equal to round 2'],
                   [[w, d, 'yes'] for w, d in e['workload_digests'].items()])
    lines += ['', 'Round 2\'s `model.py` and round 1\'s `part_b.py` have the hashes round 2\'s report records; neither was edited.', '']
    lines += table(['File', 'SHA-256'], [[n, h] for n, h in e['code'].items()])
    lines += ['', '## Main results', '',
              'A cell counts seeds with at least one violation. UNKNOWN is never counted as PASS. L1, L2, Lq and L5 are checked only at quiescence.', '']
    head = ['Group', 'PASS', 'FAIL', 'UNKNOWN', 'Quiescent'] + INVARIANTS
    lines += table(head, [[label, s['verdicts'].get('PASS', 0), s['verdicts'].get('FAIL', 0), s['verdicts'].get('UNKNOWN', 0),
                           s['quiescent']] + [s['failed_seeds'].get(i, 0) for i in INVARIANTS] for label, s in g.items()])
    lines += ['', '## Undeclared rewind and W-drift', '',
              'No pass verdict is given for these two groups. Their per-seed outcomes and summed counters are %s, as `MAPPING.md` predicts.' %
              ('identical' if e['undeclared_equals_drift'] else '**not identical**'), '']
    for label in ('P_W-rewind_undeclared', 'P_W-drift'):
        s = g[label]
        lines += ['**%s**: converged (quiescent, no liveness violation) in %d of 1000 seeds; S1 violated in %d seeds (%d event boundaries); '
                  'fact-based flip-back in %d seeds (%d flips).' %
                  (label, s['converged'], s['failed_seeds'].get('S1', 0), s['sums']['S1_boundaries'],
                   s['failed_seeds'].get('S1_flipback', 0), s['sums']['fact_based_flip_backs']), '']
        lines += table(['Outcome class', 'Seeds', 'Smallest seed'],
                       [[c, v['seeds'], v['smallest']] for c, v in sorted(s['classes'].items(), key=lambda kv: -kv[1]['seeds'])]) + ['']
    lines += ['## Fixed scenarios', '']
    lines += table(['Scenario', 'Variant', 'Expected', 'Observed', 'Unmet observations', 'Match'],
                   [[r['scenario'], r['variant'], ', '.join(r['expected']) or 'none', ', '.join(r['observed']) or 'none',
                     '; '.join(r['unmet'] + r['watch_notes']) or '—', 'yes' if r['matches'] else '**no**'] for r in e['scenarios']])
    lines += [''] + ['%s: not applicable. %s' % (k, v) for k, v in NOT_APPLICABLE.items()] + ['']
    lines += ['## Costs in the model (ticks and counts, not production values)', '']
    cost = ['offers', 'acks_accepted', 'commits', 'skips_by_one_read', 'expired_offered', 'expired_writing',
            'offers_revoked', 'confirm_stale', 'confirm_busy', 'confirm_done', 'writes_abandoned_past_window',
            'late_ineligible', 'late_revision', 'redo_records', 'offers_bulk']
    main = ('P_W-real', 'P_W-rewind_declared', 'P_W-real_mid-restore')
    lines += table(['Counter (sum over 1000 seeds)'] + list(main),
                   [[c] + [g[m]['sums'][c] for m in main] for c in cost] +
                   [['work_repeats'] + [g[m]['work_repeats'] for m in main]])
    lines += ['', 'Wait from a record becoming owed to its first offer, by class and by whether a redo was in progress:', '']
    lines += table(['Group', 'Class', 'First offers', 'Mean', 'Max'],
                   [[m, k, v['first_offers'], v['mean'], v['max']] for m in main for k, v in g[m]['offer_wait'].items()])
    cf = json.loads((DATA / 'redo-counterfactual.json').read_text())
    lines += ['', 'The "redo" rows above are confounded: in W-real the redo runs while `retrieval` is paused and `wiki` is frozen. '
              '`redo_counterfactual.py` reruns the same 1,000 seeds with the redo taken out (all %d and %d PASS):' %
              (cf['with_redo']['passed'], cf['without_redo']['passed']), '']
    lines += table(['Class', 'Mean wait with the redo', 'Max', 'Mean wait without it', 'Max'],
                   [[c, cf['with_redo'][c]['mean'], cf['with_redo'][c]['max'], cf['without_redo'][c]['mean'],
                     cf['without_redo'][c]['max']] for c in ('removal', 'daily', 'bulk')])
    lines += ['', 'Time from a deletion to its judgment. The workloads pause `retrieval` for 120 ticks on even seeds and freeze `wiki` for 55, '
              'which dominates these values; a Document judged again after a declared restore is counted again:', '']
    lines += table(['Group', 'Deletions judged', 'Mean', 'p95', 'Max'],
                   [[m, d.get('n'), d.get('mean'), d.get('p95'), d.get('max')] for m in g
                    for d in [g[m]['deletion_to_judgment']]])
    lines += ['', '## First witnesses (smallest failing seed per group and invariant)', '']
    for label, s in g.items():
        for invariant, w in sorted(s['first_witness'].items()):
            lines += ['### %s — %s, seed %d, t=%d' % (label, invariant, w['seed'], w['time']), '',
                      '`' + json.dumps(w['detail'], sort_keys=True)[:600] + '`', '', '```text'] + w['trace'][-12:] + ['```', '']
    limits = (ROOT / 'MAPPING.md').read_text().split('## Limits known before the run')[1].strip()
    lines += ['## Limits', '', limits, '']
    return '\n'.join(lines)


def main():
    have_raw = (DATA / 'raw').is_dir() and any((DATA / 'raw').iterdir())
    if have_raw:
        evidence = build()
        text = json.dumps(evidence, indent=1, sort_keys=True) + '\n'
    else:
        text = (DATA / 'evidence.json').read_text()
        evidence = json.loads(text)
        print('results/raw/ is absent: checking REPORT.md against results/evidence.json only')
    rendered = report(evidence)
    if '--write' in sys.argv:
        assert have_raw
        (DATA / 'evidence.json').write_text(text)
        (ROOT / 'REPORT.md').write_text(rendered)
        print('written')
    else:
        assert (DATA / 'evidence.json').read_text() == text, 'evidence.json differs from the raw records'
        assert (ROOT / 'REPORT.md').read_text() == rendered, 'REPORT.md differs from the evidence'
        print('ok')


if __name__ == '__main__':
    main()
