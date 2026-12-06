#!/usr/bin/env python3
"""Round 3 batches (#406). PROTOTYPE. Writes results/raw/*.jsonl (not committed),
results/deterministic.jsonl, results/traces/ and results/metadata.json."""
import sys
sys.dont_write_bytecode = True
import concurrent.futures
from datetime import datetime, timezone
import hashlib
import json
import platform
import time

from model import ROOT, Sim
from scenarios import EXPECTED, observe

DATA = ROOT / 'results'
GROUPS = [   # label, variant, workload, declared, extra declared restore mid-workload
    ('P_W-real', 'P', 'W-real', True, False),
    ('P_W-rewind_declared', 'P', 'W-rewind', True, False),
    ('P_W-real_mid-restore', 'P', 'W-real', True, True),
    ('P_W-rewind_undeclared', 'P', 'W-rewind', False, False),
    ('P_W-drift', 'P', 'W-drift', True, False),
    ('D-only_W-real', 'D-only', 'W-real', True, False),
    ('N-epoch_W-real_mid-restore', 'N-epoch', 'W-real', True, True),
] + [('%s_W-real' % v, v, 'W-real', True, False)
     for v in ('N-order', 'N-rev', 'N-reg', 'N-reoffer', 'N-window', 'N-wback')]
CODE = ('model.py', 'scenarios.py', 'MAPPING.md', 'run.py')


def utc():
    return datetime.now(timezone.utc).isoformat()


def chunk(variant, workload, declared, extra, seeds):
    rows = []
    for seed in seeds:
        row = Sim(seed, variant, workload, declare=declared, extra_restore=extra).run()
        del row['trace_tail']
        rows.append(row)
    return rows


def main():
    for directory in (DATA, DATA / 'raw', DATA / 'traces'):
        directory.mkdir(exist_ok=True)
    metadata = dict(start=utc(), python=sys.version, platform=platform.platform(), workers=10,
                    seed_start=0, seed_stop=999, command='python3 -B run.py',
                    code={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in CODE},
                    groups=[list(g) for g in GROUPS], wall_seconds={})
    started = time.perf_counter()
    with (DATA / 'deterministic.jsonl').open('w') as out:
        for name, matrix in EXPECTED.items():
            for variant in matrix:
                sim, row = observe(name, variant)
                out.write(json.dumps(row, sort_keys=True, default=repr) + '\n')
                (DATA / 'traces' / ('%s_%s.txt' % (name, variant))).write_text('\n'.join(sim.trace) + '\n')
    metadata['wall_seconds']['deterministic'] = time.perf_counter() - started
    with concurrent.futures.ProcessPoolExecutor(max_workers=10) as pool:
        for label, variant, workload, declared, extra in GROUPS:
            started = time.perf_counter()
            futures = [pool.submit(chunk, variant, workload, declared, extra, list(range(b, b + 20)))
                       for b in range(0, 1000, 20)]
            rows = sorted((row for f in futures for row in f.result()), key=lambda r: r['seed'])
            with (DATA / 'raw' / (label + '.jsonl')).open('w') as out:
                for row in rows:
                    out.write(json.dumps(row, sort_keys=True, default=repr) + '\n')
            metadata['wall_seconds'][label] = time.perf_counter() - started
            print('%s %d rows %.1fs' % (label, len(rows), metadata['wall_seconds'][label]), flush=True)
    metadata['end'] = utc()
    metadata['raw_sha256'] = {label: hashlib.sha256((DATA / 'raw' / (label + '.jsonl')).read_bytes()).hexdigest()
                              for label, *_ in GROUPS}
    (DATA / 'metadata.json').write_text(json.dumps(metadata, indent=2, sort_keys=True) + '\n')
    print('COMPLETE', flush=True)


if __name__ == '__main__':
    main()
