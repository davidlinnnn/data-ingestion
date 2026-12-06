#!/usr/bin/env python3
"""Does a declared redo delay removals and daily changes (C5)? PROTOTYPE.

W-real's redo falls in the same period as the workload's pause and freeze, so
the report's "redo in progress" split is confounded. This reruns P on W-real
with and without the team's redo and compares the wait to the first offer.
"""
import sys
sys.dont_write_bytecode = True
import json
from model import ROOT, Sim


class NoRedo(Sim):
    def declare_redo(self, p):
        return 0


def waits(cls):
    agg, passed = {}, 0
    for seed in range(1000):
        result = cls(seed, 'P', 'W-real').run()
        passed += result['verdict'] == 'PASS'
        for key, (n, total, longest) in result['latency'].items():
            a = agg.setdefault(key.split('|')[0], [0, 0, 0])
            a[0], a[1], a[2] = a[0] + n, a[1] + total, max(a[2], longest)
    return dict(passed=passed, **{k: dict(first_offers=a[0], mean=round(a[1] / a[0], 2), max=a[2])
                                  for k, a in sorted(agg.items())})


if __name__ == '__main__':
    out = dict(with_redo=waits(Sim), without_redo=waits(NoRedo))
    (ROOT / 'results' / 'redo-counterfactual.json').write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    print(json.dumps(out, sort_keys=True))
