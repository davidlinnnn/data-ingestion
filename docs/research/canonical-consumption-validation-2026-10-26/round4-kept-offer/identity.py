#!/usr/bin/env python3
"""Is `Kept` with variant P round 3's `Sim`? (#478) PROTOTYPE. Compares round 4's P raw records
with round 3's archived ones. Round 4 adds one measurement (`store_regressions`, and its log
line, which can enter a witness's trace tail); with those taken out the rows must be equal."""
import sys
sys.dont_write_bytecode = True
import json
from pathlib import Path

OLD = Path('/Users/david/archive/data-ingestion-406-evidence/raw')
NEW = Path('/Users/david/archive/data-ingestion-478-evidence/raw/round4')


def strip(row):
    row['metrics'].pop('store_regressions', None)
    for w in row['witnesses'].values():
        w['trace'] = [line for line in w['trace'] if 'REGRESSION' not in line]
        w['trace'] = w['trace'][-20:]   # the tail window shifts by the lines taken out
    return row


for label in ('P_W-real', 'P_W-rewind_declared', 'P_W-real_mid-restore', 'P_W-rewind_undeclared', 'P_W-drift'):
    old = [json.loads(line) for line in (OLD / (label + '.jsonl')).read_text().splitlines()]
    new = [json.loads(line) for line in (NEW / (label + '.jsonl')).read_text().splitlines()]
    raw_equal = (OLD / (label + '.jsonl')).read_bytes() == (NEW / (label + '.jsonl')).read_bytes()
    differ = sum(strip(a) != strip(b) for a, b in zip(old, new))
    print('%s rows %d/%d byte-identical file %s, rows differing after the measurement is taken out: %d'
          % (label, len(old), len(new), raw_equal, differ))
