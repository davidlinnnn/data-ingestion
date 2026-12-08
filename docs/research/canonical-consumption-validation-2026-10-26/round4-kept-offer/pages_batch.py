#!/usr/bin/env python3
"""Round 4 (#478): the page scenarios' grid. PROTOTYPE.

`python3 -B pages_batch.py` runs every cell, writes the raw per-seed rows to
RAW/pages/ (outside git) and the per-cell summary to results/pages.json.
One tick is 30 s; T = 60 ticks is 30 minutes; the hold is in ticks.
"""
import sys
sys.dont_write_bytecode = True
import concurrent.futures
import json
import math
from pathlib import Path
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pages    # noqa: E402

RAW = Path('/Users/david/archive/data-ingestion-478-evidence/raw/pages')
WORKERS = 6
T = 60
RATES = {'1/day': 1 / 2880, '1/hour': 1 / 120, '1/10min': 1 / 20}
HOURS = 100
STEADY_SEEDS = range(20)
FILL_SEEDS = range(500)
FILL_CAP = 200          # processings before a first fill counts as "never"
RULES = [('P', 60), ('K', 60), ('K', 120)]     # (variant, hold in ticks); 60 ticks = wait_s 1800 s = T

STEADY = ([(n, r, v, h, pf) for n in (4, 20) for r in RATES for v, h in RULES for pf in (False, True)]
          + [(1, '1/hour', v, h, False) for v, h in RULES]
          + [(4, '1/hour', 'K', 30, pf) for pf in (False, True)]
          + [(n, r, 'K', 70, False) for n in (4, 20) for r in ('1/hour', '1/10min')])
FILL = ([(n, r, v, h) for n in (1, 4, 20) for r in ('1/day', '1/hour') for v, h in RULES]
        + [(4, '1/10min', v, h) for v, h in RULES])


def spread(values):
    values = sorted(values)
    if not values:
        return None
    return dict(n=len(values), median=values[len(values) // 2], p95=values[int(.95 * (len(values) - 1))],
                max=values[-1])


def minutes(ticks):
    return None if ticks is None else ticks / 2


def steady_cell(cell):
    n, rate, variant, hold, prefetch = cell
    rows = [pages.steady(seed, variant, n, T, RATES[rate], HOURS * pages.TICKS_PER_HOUR, hold, prefetch)
            for seed in STEADY_SEEDS]
    return cell, rows


def fill_cell(cell):
    n, rate, variant, hold = cell
    rows = [pages.first_fill(seed, variant, n, T, RATES[rate], hold, False, FILL_CAP) for seed in FILL_SEEDS]
    return cell, rows


def summarize_steady(cell, rows):
    n, rate, variant, hold, prefetch = cell
    lam_t = RATES[rate] * T
    processings = sum(r['processings'] for r in rows)
    landed = sum(r['landed'] for r in rows)
    lat = spread([x for r in rows for x in r['latencies']])
    kept_ended = {}
    for r in rows:
        for k, v in r['kept_ended'].items():
            kept_ended[k] = kept_ended.get(k, 0) + v
    return dict(n=n, rate=rate, variant=variant, hold_min=minutes(hold), prefetch=prefetch,
                seeds=len(rows), hours=HOURS, verdicts={v: sum(r['verdict'] == v for r in rows)
                                                        for v in ('PASS', 'FAIL', 'UNKNOWN')},
                violations=sorted({k for r in rows for k in r['violations']}),
                processings=processings, landed=landed,
                discarded_share=round(1 - landed / processings, 4) if processings else None,
                per_run_closed_form_share=round(sum(r['predicted_discards'] for r in rows) / processings, 4)
                if processings else None,
                ceiling_closed_form_share=round(1 - math.exp(-n * lam_t), 4),
                tokens_per_processing=round(sum(r['tokens_per_processing'] * r['processings'] for r in rows)
                                            / max(1, processings), 2),
                landings_per_hour=round(landed / (len(rows) * HOURS), 3),
                acceptance_to_served_min={k: (minutes(v) if k != 'n' else v) for k, v in lat.items()} if lat else None,
                served_within_edit_window=round(sum(r['served_in_window'] for r in rows)
                                                / max(1, sum(r['accepted'] for r in rows)), 4),
                kept=sum(r['kept'] for r in rows), kept_ended=kept_ended,
                regressions=sum(r['regressions'] for r in rows))


def summarize_fill(cell, rows):
    n, rate, variant, hold = cell
    lam_t = RATES[rate] * T
    landed = [r for r in rows if r['landed']]
    procs = [r['processings'] for r in landed]
    return dict(n=n, rate=rate, variant=variant, hold_min=minutes(hold), seeds=len(rows), cap=FILL_CAP,
                landed_within_cap=len(landed),
                mean_processings_to_first_landing=round(sum(procs) / len(procs), 2) if procs else None,
                closed_form_processings_per_landing=round(math.exp(n * lam_t), 2),
                first_landing_min=spread([minutes(r['time']) for r in landed]))


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    out = dict(tick_seconds=30, T_min=minutes(T), wait_s_default_min=30, hours=HOURS,
               steady=[], first_fill=[])
    with concurrent.futures.ProcessPoolExecutor(max_workers=WORKERS) as pool:
        for cell, rows in pool.map(steady_cell, STEADY):
            name = 'steady_n%d_%s_%s_hold%d_%s' % (cell[0], cell[1].replace('/', 'per'), cell[2], cell[3],
                                                   'prefetch' if cell[4] else 'ready')
            (RAW / (name + '.jsonl')).write_text(''.join(json.dumps(r, sort_keys=True) + '\n' for r in rows))
            out['steady'].append(summarize_steady(cell, rows))
            print(json.dumps(out['steady'][-1], sort_keys=True), flush=True)
        for cell, rows in pool.map(fill_cell, FILL):
            name = 'fill_n%d_%s_%s_hold%d' % (cell[0], cell[1].replace('/', 'per'), cell[2], cell[3])
            (RAW / (name + '.jsonl')).write_text(''.join(json.dumps(r, sort_keys=True) + '\n' for r in rows))
            out['first_fill'].append(summarize_fill(cell, rows))
            print(json.dumps(out['first_fill'][-1], sort_keys=True), flush=True)
    out['wall_seconds'] = round(time.perf_counter() - started, 1)
    (HERE / 'results').mkdir(exist_ok=True)
    (HERE / 'results' / 'pages.json').write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    print('COMPLETE', flush=True)


if __name__ == '__main__':
    main()
