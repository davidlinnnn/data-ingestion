#!/usr/bin/env python3
"""Print REPORT.md's tables from results/ (#478). PROTOTYPE. The report's numbers are pasted
from this output, so `python3 -B tables.py` is how a reader checks them."""
import sys
sys.dont_write_bytecode = True
import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / 'results'


def lines(name):
    return [json.loads(line) for line in (RESULTS / name).read_text().splitlines()]


def groups():
    print('| Group | Variant | Workload | PASS | FAIL | UNKNOWN | Seeds failing, by invariant | Kept offers | Kept writes let through | Store regressions | Late go after the kept offer ended |')
    print('|---|---|---|---|---|---|---|---|---|---|---|')
    for g in lines('groups.jsonl'):
        v = g['verdicts']
        s = g['sums']
        workload = g['workload'] + (', mid-run restore' if g['extra_restore'] else '') + \
            ('' if g['declared'] else ', undeclared') + (', every attempt slow' if g['label'].endswith('-slow') else '')
        print('| %s | %s | %s | %d | %d | %d | %s | %d | %d | %d | %d |' % (
            g['label'], g['variant'], workload, v.get('PASS', 0), v.get('FAIL', 0), v.get('UNKNOWN', 0),
            ', '.join('%s %d' % kv for kv in sorted(g['seeds_with'].items())) or '—',
            s['offers_kept'], s['confirm_go_kept'], s['store_regressions'], s['confirm_go_after_offer_ended']))


def kept_ends():
    print('| Group | ended by ack | failed | silence | hold | window | confirm `stale` | offers ended by a raise | work repeated | daily wait mean/max | removal wait mean/max | delete to judged mean/max |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|')
    for g in lines('groups.jsonl'):
        if g['label'].split('_')[0] not in ('P', 'K', 'K-nohold', 'K-delete', 'K-late', 'K-anyrev'):
            continue
        s, w, j = g['sums'], g['first_offer_wait'], g['judge_latency']
        print('| %s | %d | %d | %d | %d | %d | %d | %d | %d | %.2f / %d | %.2f / %d | %.1f / %d |' % (
            g['label'], s['kept_ended_ack'], s['kept_ended_failed'], s['kept_ended_silence'], s['kept_ended_hold'],
            s['kept_ended_window'], s['confirm_stale'], s['offers_revoked'], g['work_repeats'],
            w['daily']['mean'], w['daily']['max'], w['removal']['mean'], w['removal']['max'], j['mean'], j['max']))


def scenarios():
    rows = lines('deterministic.jsonl')
    print('cells %d, matching %d' % (len(rows), sum(r['matches_expected'] for r in rows)))
    print('| Scenario | ' + ' | '.join(('P', 'K', 'K-late', 'K-nohold', 'K-delete')) + ' |')
    print('|---|---|---|---|---|---|')
    names = []
    for r in rows:
        if r['scenario'].startswith('KEPT') and r['scenario'] not in names:
            names.append(r['scenario'])
    cell = {(r['scenario'], r['variant']): r for r in rows}
    for name in names:
        out = []
        for v in ('P', 'K', 'K-late', 'K-nohold', 'K-delete'):
            r = cell[(name, v)]
            out.append(('PASS' if not r['observed'] else ', '.join(r['observed']))
                       + ('' if r['matches_expected'] else ' **MISMATCH**'))
        print('| %s | %s |' % (name, ' | '.join(out)))
    k3 = [r for r in rows if not r['scenario'].startswith('KEPT') and r['variant'] == 'K']
    fired = [r['scenario'] for r in k3 if r['model']['metrics'].get('offers_kept')]
    print('round-3 scenarios under K: %d, all matching: %s; where an offer was kept: %s' % (
        len(k3), all(r['matches_expected'] for r in k3), fired or 'none'))
    kc = [r for r in rows if r['variant'].startswith('K/')]
    print('round-3 control cells with the rule: %d, all matching: %s' % (len(kc), all(r['matches_expected'] for r in kc)))
    r3 = [r for r in rows if not r['scenario'].startswith('KEPT') and not r['variant'].startswith('K')]
    print('round-3 cells through SK (no rule): %d, all matching: %s' % (len(r3), all(r['matches_expected'] for r in r3)))


def pages():
    d = json.loads((RESULTS / 'pages.json').read_text())
    print('Steady state: %d seeds x %d hours per cell; T = %s min; tick = %d s' % (
        d['steady'][0]['seeds'], d['hours'], d['T_min'], d['tick_seconds']))
    print('| n | edits per Document | rule | hold (min) | owner | discarded | closed form, per run | closed form, all n | offers per processing | landings per hour | acceptance to served, median / p95 / worst (min) | served within the edit window | kept offers ended (ack / failed / hold) | verdicts |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for r in d['steady']:
        lat = r['acceptance_to_served_min']
        k = r['kept_ended']
        print('| %d | %s | %s | %s | %s | %.1f%% | %.1f%% | %.1f%% | %.2f | %.2f | %s / %s / %s | %.1f%% | %s | %s |' % (
            r['n'], r['rate'], r['variant'], '—' if r['variant'] == 'P' else r['hold_min'],
            'prefetch' if r['prefetch'] else 'ready', 100 * r['discarded_share'], 100 * r['per_run_closed_form_share'],
            100 * r['ceiling_closed_form_share'], r['tokens_per_processing'], r['landings_per_hour'],
            lat['median'], lat['p95'], lat['max'], 100 * r['served_within_edit_window'],
            '—' if r['variant'] == 'P' else '%d / %d / %d' % (k.get('ack', 0), k.get('failed', 0), k.get('hold', 0)),
            'PASS %d' % r['verdicts']['PASS'] if r['verdicts']['PASS'] == r['seeds'] else r['verdicts']))
    print()
    print('First fill: every Document owed at t=1, %d seeds per cell, cap %d processings' % (
        d['first_fill'][0]['seeds'], d['first_fill'][0]['cap']))
    print('| n | edits per Document | rule | hold (min) | landed within the cap | processings to the first landing (mean) | closed form e^(nλT) | time to the first landing, median / p95 / worst (min) |')
    print('|---|---|---|---|---|---|---|---|')
    for r in d['first_fill']:
        t = r['first_landing_min']
        print('| %d | %s | %s | %s | %d of %d | %s | %s | %s |' % (
            r['n'], r['rate'], r['variant'], '—' if r['variant'] == 'P' else r['hold_min'], r['landed_within_cap'],
            r['seeds'], r['mean_processings_to_first_landing'], r['closed_form_processings_per_landing'],
            '%s / %s / %s' % (t['median'], t['p95'], t['max']) if t else 'never'))


if __name__ == '__main__':
    for part in sys.argv[1:] or ('groups', 'kept_ends', 'scenarios', 'pages'):
        globals()[part]()
        print()
