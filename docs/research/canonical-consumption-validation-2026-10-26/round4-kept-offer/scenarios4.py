#!/usr/bin/env python3
"""Fixed schedules for round 4 (#478). PROTOTYPE.

Round 3's scenarios run unchanged through `SK`, round 3's `Scripted` on top of
`Kept`: round 3's `scenario()` builds its schedule with whatever class the name
`scenarios.Scripted` is bound to, and this module binds it to `SK`. Round 3's
files are not edited. Every round-3 cell is rerun (P and its controls through
`SK`, which must give round 3's answers), with the rule (`K`), and with the rule
under each round-3 control (`K/N-...`). The `KEPT-*` scenarios are new: each
crosses a kept offer with one row of the design page's §6.

Scripted runs use the minimum of every delay range: a pull 1 tick after an
offer becomes possible, a report 1 tick after it is sent.
"""
import sys
sys.dont_write_bytecode = True
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'round3-platform-ack'))
sys.path.insert(0, str(HERE))
import scenarios as r3      # noqa: E402
from model import ACK_WAIT, WRITE_WINDOW   # noqa: E402
from kept import Kept      # noqa: E402

ROUND3_CELLS = {name: dict(matrix) for name, matrix in r3.EXPECTED.items()}


class SK(r3.Scripted, Kept):
    """Round 3's scripted run on top of `Kept`, plus two worker behaviours the new scenarios
    need: `beat`, a retrieval worker that sends "still working" every ACK_WAIT/2 while it works
    (round 3 has that for the wiki only), and `hung`, a worker that never finishes and keeps
    sending "still working" until it is answered `ignored` (B5; the design page's (a))."""

    def __init__(self, *args, **kwargs):
        self.offer_revs = []    # the target of each entry of offer_log
        super().__init__(*args, **kwargs)

    def start_run(self, p, page, toks, cepoch):
        steps = self.plan.get((p, toks[0]['key'][1]), [])
        step = steps[0] if steps else {}
        if step.get('hung') and not (p == 'wiki' and page in self.projs[p]['locked']):
            steps.pop(0)
            self.metrics['runs'] += 1
            for tok in toks:
                self.work_runs[(tok['key'], tok['seq'])] += 1
                self.later(ACK_WAIT // 2, 'heartbeat', tok, cepoch)
            return
        super().start_run(p, page, toks, cepoch)
        if step.get('beat') and p != 'wiki' and (not steps or steps[0] is not step):
            for n in range(1, step.get('work', 1) // (ACK_WAIT // 2) + 1):
                for tok in toks:
                    self.later(n * (ACK_WAIT // 2), 'extend', tok, cepoch, 'working')

    def heartbeat(self, tok, cepoch):
        rec = self.keys.get(tok['key'])
        lease = rec and rec['lease']
        if lease is None or lease['id'] != tok['lease'] or lease['state'] != 'offered':
            self.metrics['hung_worker_stopped'] += 1     # answered `ignored`: it stops
            self.log('hung worker stops: still working is ignored %s lease=%d' % (tok['key'], tok['lease']))
            return
        self.extend(tok, cepoch, 'hung')
        self.metrics['heartbeats'] += 1
        self.later(ACK_WAIT // 2, 'heartbeat', tok, cepoch)

    # observations
    def offer_times(self, uid, action='write'):
        return [e[0] for e in self.offers_of(uid) if e[3] == action]

    def offered_revs(self, uid):
        return [rev for (t, key, seq, action, cls, w), rev in zip(self.offer_log, self.offer_revs)
                if key[1] == uid]

    def pull(self, p, stamp):
        n = len(self.offer_log)
        super().pull(p, stamp)
        for entry in self.offer_log[n:]:
            self.offer_revs.append(self.keys[entry[1]]['target'])


def only(kinds, check):
    """A need that applies to the named rule variants only (None is round 3's P)."""
    return lambda s: check(s) if s.kv in kinds else True


K = ('K', 'K-late', 'K-nohold', 'K-delete')
KEPT = {}       # name -> (expected per variant, builder)


def kept_scenario(name, expected):
    def register(builder):
        KEPT[name] = (expected, builder)
        return builder
    return register


def base(variant, p='retrieval', uids=('d0',)):
    return SK(variant, p, uids=uids)


ALL_PASS = {'P': set(), 'K': set(), 'K-late': set(), 'K-nohold': set(), 'K-delete': set()}


@kept_scenario('KEPT-done', ALL_PASS)
def _(v):   # R1's processing crosses R2's acceptance and lands; R2 is offered at its ack
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    return s, [
        only((None,), lambda s: s.metrics['confirm_stale'] == 1 or 'P: R1 not discarded'),
        only(('K',), lambda s: (s.metrics['offers_kept'], s.metrics['confirm_go_kept'], s.metrics['kept_ended_ack']) == (1, 1, 1) or 'kept path did not fire'),
        only(('K',), lambda s: s.offered_revs('d0') == [50, 60] or 'offers %s' % s.offered_revs('d0')),
        only(('K',), lambda s: s.offer_times('d0')[1] == 44 or 'R2 offered at %s, not at R1 ack (43) + pull' % s.offer_times('d0')),
        lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 60} or 'store',
        lambda s: s.row('retrieval', 'd0') == 'serving' or 'row']


@kept_scenario('KEPT-failed', ALL_PASS)
def _(v):   # R1 fails: R2 offered at once, the failure not counted against it
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30, fail=True), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    return s, [
        only(('K',), lambda s: s.metrics['kept_ended_failed'] == 1 or 'not ended by failed'),
        only(('K',), lambda s: s.offer_times('d0')[1] == 43 or 'R2 offered at %s, not at the failure (42) + pull' % s.offer_times('d0')),
        only(('K',), lambda s: s.keys[('retrieval', 'd0', 'r0')]['k'] == 0 or 'failure counted'),
        lambda s: s.row('retrieval', 'd0') == 'serving' or 'row']


@kept_scenario('KEPT-silent', dict(ALL_PASS, **{'K-late': {'L2'}}))
def _(v):   # R1's worker is silent past its wait, then reaches confirm after R2 landed
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=100), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    return s, [
        only(('K',), lambda s: s.metrics['kept_ended_silence'] == 1 or 'not ended by silence'),
        only(('K',), lambda s: s.offer_times('d0')[1] == 72 or 'R2 offered at %s, not at the due time (71) + pull' % s.offer_times('d0')),
        lambda s: s.metrics['confirm_stale'] == 1 or 'the silent worker was not refused',
        lambda s: s.metrics['store_regressions'] == 0 or 'store went back']


@kept_scenario('KEPT-hold', dict(ALL_PASS, **{'K-late': {'L2'}}))
def _(v):   # R1's worker keeps sending "still working" for 4 waits: the hold ends the kept offer
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=4 * ACK_WAIT, beat=True), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    return s, [
        only(('K', 'K-late', 'K-delete'), lambda s: s.metrics['kept_ended_hold'] == 1 or 'not ended by the hold'),
        only(('K',), lambda s: s.offer_times('d0')[1] == 20 + ACK_WAIT + 1 or 'R2 offered at %s, not at the hold end + pull' % s.offer_times('d0')),
        only(('K-nohold',), lambda s: s.offer_times('d0')[1] > 11 + 4 * ACK_WAIT or 'R2 offered at %s' % s.offer_times('d0')),
        lambda s: s.row('retrieval', 'd0') == 'serving' or 'row']


@kept_scenario('KEPT-hung', dict(ALL_PASS, **{'K-nohold': {'L0'}}))
def _(v):   # R1's worker hangs and keeps sending "still working" until it is ignored
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(hung=True), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    return s, [
        only((None,), lambda s: s.offer_times('d0')[1] == 21 or 'P offers R2 at once'),
        only(('K',), lambda s: s.offer_times('d0')[1] == 20 + ACK_WAIT + 1 or 'R2 offered at %s' % s.offer_times('d0')),
        lambda s: s.metrics['hung_worker_stopped'] == 1 or 'the hung worker did not stop',
        lambda s: s.row('retrieval', 'd0') == 'serving' or 'row']


@kept_scenario('KEPT-window', ALL_PASS)
def _(v):   # the worst case: R1 confirmed just before the hold ends, then its write never lands
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=59, post=WRITE_WINDOW + 15), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(12, 'x_revision', 'd0', 60)
    served = []
    s.watch = [lambda s: served.append(s.time) if not served and s.row('retrieval', 'd0') == 'serving'
               and s.keys[('retrieval', 'd0', 'r0')]['acked'][2] == 60 else None]
    s.served = served
    return s, [
        only(('K',), lambda s: s.metrics['kept_ended_window'] == 1 or 'not ended by the window'),
        only(('K',), lambda s: s.offer_times('d0')[1] == 70 + WRITE_WINDOW + 1 or 'R2 offered at %s' % s.offer_times('d0')),
        only(('K',), lambda s: s.served and s.served[0] - 12 > ACK_WAIT + WRITE_WINDOW or 'served %s' % s.served),
        lambda s: s.metrics['writes_abandoned_past_window'] == int(s.kv is not None) or 'abandon count']


@kept_scenario('KEPT-delete-held', ALL_PASS)
def _(v):   # a held Document is deleted while R1's offer is kept: the removal does not wait
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(15, 'x_revision', 'd0', 60)
    s.at(20, 'action', 'delete', ['d0'])
    return s, [
        only((None, 'K', 'K-late', 'K-nohold'), lambda s: s.offer_times('d0', 'remove') == [21] or 'removal offered at %s' % s.offer_times('d0', 'remove')),
        only(('K-delete',), lambda s: s.offer_times('d0', 'remove')[0] > 41 or 'removal offered at %s' % s.offer_times('d0', 'remove')),
        lambda s: s.enforced('d0') or 'not judged']


@kept_scenario('KEPT-delete-new', dict(ALL_PASS, **{'K-delete': {'S1_flipback'}}))
def _(v):   # a Document new to the projection is deleted while its first offer is kept
    s = base(v)
    s.never_held('d0', 8)
    s.plan[('retrieval', 'd0')] = [dict(work=30), dict(work=30)]
    s.at(15, 'x_revision', 'd0', 60)
    s.at(20, 'action', 'delete', ['d0'])
    s.watch = [lambda s: s.time >= 20 and not s.enforced('d0') and 'not judged at once',
               lambda s: s.time >= 20 and s.stores_holding('d0') and 'written after the deletion']
    return s, [only((None, 'K', 'K-late', 'K-nohold'), lambda s: s.metrics['confirm_stale'] == 1 + (s.kv is None) or 'the workers were not refused')]


@kept_scenario('KEPT-ABA', ALL_PASS)
def _(v):   # a kept R1 lands with its ack delayed; R2 lands; the late ack is ignored; then A again
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}, {}]
    s.reports[('ack', 'd0')] = [[101]]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    s.at(150, 'action', 'rollback', ['d0'])
    return s, [
        only(('K',), lambda s: s.metrics['offers_kept'] == 1 or 'not kept'),
        only(('K',), lambda s: s.metrics['acks_old_ignored'] == 1 or 'late ack not ignored'),
        lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 50} or 'store']


@kept_scenario('KEPT-E3', ALL_PASS)
def _(v):   # the first holder is silent; the second holder's offer is kept; the first comes back
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=100), dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(80, 'x_revision', 'd0', 60)
    return s, [
        only(('K',), lambda s: (s.metrics['confirm_go_kept'], s.metrics['commits']) == (1, 2) or 'kept write and R2'),
        only(('K',), lambda s: s.metrics['confirm_stale'] == 1 or 'the expired first holder was not refused'),
        lambda s: len({e[5] for e in s.offers_of('d0')}) == 2 or 'one worker',
        lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 60} or 'store']


@kept_scenario('KEPT-redo', dict(ALL_PASS, **{'K-late': {'L2'}}))
def _(v):   # a redo is declared while R1's offer is kept: the offer ends
    s = base(v, uids=('d0', 'd2'))
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(15, 'x_revision', 'd0', 60)
    s.at(20, 'x_redo')
    return s, [
        only(('K',), lambda s: (s.metrics['offers_kept'], s.metrics['confirm_go_kept']) == (1, 0) or 'kept across the redo'),
        lambda s: s.metrics['confirm_stale'] == 1 or 'R1 not refused',
        lambda s: s.redo_remaining('retrieval') == 0 or 'redo left',
        lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 60, ('d2', 'r0'): 3} or 'store']


@kept_scenario('KEPT-restore', ALL_PASS)
def _(v):   # a restore is declared while R1's offer is kept: the offer ends
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(15, 'x_revision', 'd0', 60)
    s.at(20, 'x_rewind', True)
    return s, [
        only(('K',), lambda s: (s.metrics['offers_kept'], s.metrics['confirm_go_kept']) == (1, 0) or 'kept across the restore'),
        lambda s: s.metrics['confirm_stale'] == 1 or 'R1 not refused',
        lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 60} or 'store']


@kept_scenario('KEPT-refresh', ALL_PASS)
def _(v):   # a platform refresh (same Source Revision) ends the offer
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'action', 'method_refresh', ['d0'])
    return s, [lambda s: s.metrics['offers_kept'] == 0 or 'kept across a refresh',
               lambda s: s.metrics['confirm_stale'] == 1 or 'R1 not refused']


@kept_scenario('KEPT-rollback', ALL_PASS)
def _(v):   # a rollback to the earlier revision (an earlier Source Revision) ends the offer
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'action', 'rollback', ['d0'])
    return s, [lambda s: s.metrics['offers_kept'] == 0 or 'kept across a rollback',
               lambda s: s.metrics['confirm_stale'] == 1 or 'R1 not refused']


@kept_scenario('KEPT-chain', ALL_PASS)
def _(v):   # R2 and R3 arrive during R1's processing: R2 is never offered on its own
    s = base(v)
    s.plan[('retrieval', 'd0')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(15, 'x_revision', 'd0', 60)
    s.at(25, 'x_revision', 'd0', 70)
    return s, [
        only(('K',), lambda s: s.offered_revs('d0') == [50, 70] or 'offers %s' % s.offered_revs('d0')),
        only(('K',), lambda s: s.metrics['offers_kept'] == 2 or 'not kept twice'),
        lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 70} or 'store']


@kept_scenario('KEPT-D1-partial', ALL_PASS)
def _(v):   # a wiki run of d0 and d2 crosses d0's new revision; d0 fails, the rest is published
    s = base(v, 'wiki', uids=('d0', 'd2'))
    s.plan[('wiki', 'd0')] = [dict(work=30, fail=True)]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(10, 'x_revision', 'd2', 60)
    s.at(20, 'x_revision', 'd0', 70)
    return s, [
        only(('K',), lambda s: s.metrics['kept_ended_failed'] == 1 or 'not ended by failed'),
        lambda s: s.projs['wiki']['copies']['c0'] == {('d0', 'r0'): 70, ('d2', 'r0'): 60} or 'store']


@kept_scenario('KEPT-D1-void', ALL_PASS)
def _(v):   # the same; the owner voids the run
    s = base(v, 'wiki', uids=('d0', 'd2'))
    s.plan[('wiki', 'd0')] = [dict(work=30, fail=True, void=True)]
    s.at(10, 'x_revision', 'd0', 50)
    s.at(10, 'x_revision', 'd2', 60)
    s.at(20, 'x_revision', 'd0', 70)
    return s, [
        only(('K',), lambda s: s.metrics['kept_ended_failed'] == 1 or 'not ended by failed'),
        lambda s: s.projs['wiki']['copies']['c0'] == {('d0', 'r0'): 70, ('d2', 'r0'): 60} or 'store']


@kept_scenario('KEPT-SC18', ALL_PASS)
def _(v):   # page {d0, d2}: d2's run is kept across d2's new revision while d0 is deleted
    s = base(v, 'wiki', uids=('d0', 'd2'))
    s.plan[('wiki', 'd2')] = [dict(work=30), {}]
    s.at(10, 'x_revision', 'd2', 50)
    s.at(15, 'x_revision', 'd2', 60)
    s.at(20, 'action', 'delete', ['d0'])
    return s, [
        only(('K',), lambda s: s.metrics['confirm_go_kept'] == 1 or 'kept write'),
        lambda s: s.offer_times('d0', 'remove') == [21] or 'removal offered at %s' % s.offer_times('d0', 'remove'),
        lambda s: s.projs['wiki']['copies']['c0'] == {('d2', 'r0'): 60} or 'store',
        lambda s: s.enforced('d0') or 'not judged']


@kept_scenario('KEPT-D3', ALL_PASS)
def _(v):   # the wiki batch outlasts the wait; R2 arrives while R1 is queued
    s = base(v, 'wiki', uids=('d0',))
    s.batch_wait['wiki'] = ACK_WAIT + 40
    s.at(10, 'x_revision', 'd0', 50)
    s.at(20, 'x_revision', 'd0', 60)
    return s, [
        only(('K',), lambda s: s.metrics['kept_ended_silence'] == 1 or 'not ended by silence'),
        lambda s: s.runs_of('d0') == 1 or 'generated %d times' % s.runs_of('d0'),
        lambda s: s.projs['wiki']['copies']['c0'] == {('d0', 'r0'): 60} or 'store']


def build(name, variant):
    """A scenario by name: a KEPT-* one from here, or round 3's with `SK` underneath."""
    if name in KEPT:
        s, need = KEPT[name][1](variant)
        s.name, s.need = name, need
        s.workload_hash = 'scripted:' + name
        s.external_end = max([e[0] for e in s.q if e[2] == 'action' or e[2].startswith('x_')] or [0])
        return s
    return r3.scenario_round3(name, variant)


r3.Scripted = SK
r3.scenario_round3 = r3.scenario
r3.scenario = build
for name, matrix in ROUND3_CELLS.items():
    rows = dict(matrix)
    rows['K'] = matrix['P']
    for control, want in matrix.items():
        if control != 'P':
            rows['K/' + control] = want
    r3.EXPECTED[name] = rows
for name, (expected, _) in KEPT.items():
    r3.EXPECTED[name] = expected


def observe(name, variant):
    return r3.observe(name, variant)


if __name__ == '__main__':
    import json
    only_names = [a for a in sys.argv[1:] if not a.startswith('-')]
    verbose = '-v' in sys.argv
    bad, rows = 0, []
    for name, matrix in r3.EXPECTED.items():
        if only_names and name not in only_names:
            continue
        for variant in matrix:
            s, row = observe(name, variant)
            rows.append(row)
            bad += not row['matches_expected']
            print('%-18s %-12s expected=%-17s observed=%-22s %s %s %s' % (
                name, variant, row['expected'], row['observed'],
                'ok' if row['matches_expected'] else 'MISMATCH', row['unmet'] or '', row['watch_notes'] or ''))
            if verbose or (only_names and not row['matches_expected']):
                print('\n'.join(s.trace))
    print('mismatches:', bad, 'cells:', len(rows))
    if '--write' in sys.argv:
        (HERE / 'results').mkdir(exist_ok=True)
        with (HERE / 'results' / 'deterministic.jsonl').open('w') as out:
            for row in rows:
                out.write(json.dumps(row, sort_keys=True, default=repr) + '\n')
