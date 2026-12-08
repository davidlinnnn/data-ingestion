#!/usr/bin/env python3
"""One-off counts behind REPORT.md's prose (#478). PROTOTYPE. `python3 -B probes.py` prints them;
results/probes.json keeps them.

1. Deletion raises on W-real under K: what kind of offer each found, and whether a kept offer
   not yet confirmed was still open after the raise (it must not be).
2. Kept raises on W-real under K, by the workload action that caused them.
3. K-late on W-real: where each late `go` came from, read before `confirm` changes the record.
4. The N-window trap: a let-through write that lands past its window after a newer write landed,
   with and without the rule.
"""
import sys
sys.dont_write_bytecode = True
from collections import Counter
import json
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from kept import Kept   # noqa: E402
import scenarios4 as s4   # noqa: E402
from model import ACK_WAIT, WRITE_WINDOW   # noqa: E402


class Probe(Kept):
    def action(self, kind, args):
        self.cause = kind
        super().action(kind, args)

    def bump(self, key, rec, target, cls):
        lease = rec['lease']
        before = self.metrics['offers_kept']
        if target is None and lease is not None:
            self.counts['deletion_raise_found_%s_%s' % ('kept' if lease.get('kept') else 'plain', lease['state'])] += 1
        super().bump(key, rec, target, cls)
        if target is None and lease is not None and lease.get('kept') and lease['state'] == 'offered':
            self.counts['kept_unconfirmed_still_open_after_deletion_raise'] += rec['lease'] is lease
        if self.metrics['offers_kept'] > before:
            self.counts['kept_by_%s' % getattr(self, 'cause', 'none')] += 1

    def confirm(self, tok):
        rec = self.keys[tok['key']]
        lease = rec['lease']
        if lease is None:
            where = 'no open offer'
        elif lease['id'] == tok['lease']:
            where = 'its own offer, past due or hold, not yet expired'
        else:
            where = 'the newer offer, %s' % lease['state']
        if self.landed.get((tok['key'], tok['epoch']), 0) > tok['seq']:
            where = 'after a later write landed'
        before = self.metrics['confirm_go_after_offer_ended']
        answer = super().confirm(tok)
        if self.metrics['confirm_go_after_offer_ended'] > before:
            self.counts['late_go: %s: %s' % (tok['p'], where)] += 1
        return answer


def batch(variant, seeds=range(1000)):
    counts = Counter()
    for seed in seeds:
        s = Probe.__new__(Probe)
        s.counts = counts
        Probe.__init__(s, seed, variant, 'W-real')
        s.run()
    return dict(sorted(counts.items()))


def window_trap():
    """KEPT-window's schedule under N-window (the owner lands past its window), and the same
    crossing without the rule: R1 confirmed, then R2 accepted, then R1 lands past the window."""
    out = {}
    for variant in ('K/N-window', 'K', 'N-window', 'P'):
        s = s4.SK(variant, 'retrieval', uids=('d0',))
        if variant.startswith('K'):     # KEPT-window: R2 at t=12 keeps R1; R1 confirmed at t=70
            s.plan[('retrieval', 'd0')] = [dict(work=59, post=WRITE_WINDOW + 15), {}]
            s.at(10, 'x_revision', 'd0', 50)
            s.at(12, 'x_revision', 'd0', 60)
        else:                           # R1 confirmed at t=12, R2 at t=13, R1 lands at t=72
            s.plan[('retrieval', 'd0')] = [dict(work=1, post=WRITE_WINDOW + 15), {}]
            s.at(10, 'x_revision', 'd0', 50)
            s.at(13, 'x_revision', 'd0', 60)
        s.external_end = 13
        result = s.run()
        out[variant] = dict(violations=sorted(result['violations']),
                            store_regressions=result['metrics'].get('store_regressions', 0),
                            abandoned=result['metrics'].get('writes_abandoned_past_window', 0))
    return out


if __name__ == '__main__':
    assert ACK_WAIT == 60
    out = dict(K_W_real=batch('K'), K_late_W_real=batch('K-late'), window_trap=window_trap())
    (HERE / 'results' / 'probes.json').write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    print(json.dumps(out, indent=1, sort_keys=True))
