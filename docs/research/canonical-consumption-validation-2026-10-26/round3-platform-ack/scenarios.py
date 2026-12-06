"""Fixed schedules for round 3 (#406). PROTOTYPE.

Each scenario states the violations it expects per variant (EXPECTED) and the
observations it requires (the `need` list); neither is a knob of the model.
"""
import sys
sys.dont_write_bytecode = True
from model import Sim, ACK_WAIT, WRITE_WINDOW


class FixedSchedule:
    """Minimum delays for every protocol follow-up; no scenario RNG."""
    def randint(self, low, high):
        return low

    def random(self):
        return .5


class Scripted(Sim):
    def __init__(self, variant, p='retrieval', uids=('d0', 'd2'), both=False):
        super().__init__(0, variant, 'scripted', actions=[], full_trace=True, faults=False)
        self.r = FixedSchedule()
        self.plan, self.reports, self.batch_wait = {}, {}, {}
        self.offer_cap = 4
        self.crash_after_land = self.first_copy_then_crash = False
        self.watch, self.notes, self.need = [], [], []
        self.p = p
        if not both:
            self.retire_projection('wiki' if p == 'retrieval' else 'retrieval')
        for uid, d in self.docs.items():
            if uid not in uids:
                d['withdrawn'] = True
        for key in [k for k in self.keys if k[1] not in uids]:
            del self.keys[key]
        for P in self.projs.values():
            for copy in P['copies'].values():
                for key in [k for k in copy if k[0] not in uids]:
                    del copy[key]
        self.saved['initial'] = self.snapshot()

    def never_held(self, uid, start):
        """The Document is new to the projection: nothing stored, nothing acknowledged."""
        key = (self.p, uid, 'r0')
        del self.projs[self.p]['copies']['c0'][key[1:]]
        self.keys[key].update(confirmed=None, acked=None, not_before=start)
        self.at(start, 'recover', self.p)

    def step_of(self, run):
        if 'plan' not in run:
            steps = self.plan.get((run['p'], run['toks'][0]['key'][1]), [])
            run['plan'] = steps.pop(0) if steps else {}
        return run['plan']

    def work_delay(self, run):
        return self.step_of(run).get('work', 1)

    def work_fails(self, run):
        return self.step_of(run).get('fail', False)

    def void_run(self, run):
        return self.step_of(run).get('void', False)

    def post_delay(self, run):
        return self.step_of(run).get('post', 1)

    def write_fails(self, run):
        return False

    def batch_delay(self, p, page):
        return self.batch_wait.get(p, 1)

    def copy_delays(self, env):
        planned = self.reports.get((env['kind'], env['tok']['key'][1]), [])
        return planned.pop(0) if planned else [1]

    def pull_delay(self):
        return 1

    def cap(self):
        return self.offer_cap

    def land(self, run, go, confirmed_at, failed):
        if self.first_copy_then_crash:      # C0: the crash falls between the two copies
            self.first_copy_then_crash = False
            copy = self.projs[run['p']]['copies']['c0']
            for tok in go:
                copy[tok['key'][1:]] = tok['rev']
            self.log('store write c0 only, then crash')
            self.action('crash', [run['p']])
            return
        super().land(run, go, confirmed_at, failed)
        if self.crash_after_land:
            self.crash_after_land = False
            self.action('crash', [run['p']])

    def step(self):
        kind = super().step()
        for check in self.watch:
            note = check(self)
            if note and note not in self.notes:
                self.notes.append('t=%d %s' % (self.time, note))
        return kind

    # scripted events
    def x_revision(self, uid, revision):
        self.next_revision = revision - 1
        self.action('source_update', [uid])

    def x_rewind(self, declared):
        self.rewind_platform(self.p, self.saved['initial'], declared)

    def x_restore_store(self, snapshot):
        self.projs[self.p]['copies']['c0'] = dict(snapshot)
        self.log('projection store restored to its backup')
        self.declare_restore(self.p)

    def x_redo(self):
        self.declare_redo(self.p)

    def x_retire(self, p):
        self.retire_projection(p)

    def offers_of(self, uid):
        return [entry for entry in self.offer_log if entry[1][1] == uid]

    def runs_of(self, uid):
        return sum(n for (key, seq), n in self.work_runs.items() if key[1] == uid)


P_ONLY = {'P': set()}
EXPECTED = {
    # round 2, rerun
    'SC15': {'P': set(), 'N-reg': {'S1'}},
    'SC16': P_ONLY,
    'SC18': {'P': set(), 'N-wback': {'S1'}},
    'SC19': {'P': set(), 'N-order': {'S1_flipback'}},
    'SC20r': P_ONLY,
    'SC20u': {'P': {'L2'}},
    'NC2': {'P': set(), 'N-reoffer': {'L5'}},
    'SC21': P_ONLY,
    'SC22': {'P': set(), 'N-reoffer': {'Lq'}},
    'SC23': {'P': set(), 'D-only': {'S1'}},
    # new
    'A2-crash': P_ONLY,
    'B4-lost-ack': {'P': set(), 'N-reoffer': {'Lq'}},
    'B5-long': P_ONLY,
    'B5-silent': P_ONLY,
    'B6-never-succeeds': P_ONLY,
    'B2-silent-projection': P_ONLY,
    'B2-offered-never-written': P_ONLY,
    'B3-projection-restore': P_ONLY,
    'RESTORE-in-window': P_ONLY,
    'RESTORE-then-delete': P_ONLY,
    'EPOCH': {'P': set(), 'N-epoch': {'L5'}},
    'C6-redo': P_ONLY,
    'C0-two-copies': P_ONLY,
    'C0-late-write': {'P': set(), 'D-only': {'S1'}},
    'D1-partial': P_ONLY,
    'D1-void': P_ONLY,
    'D3-batch': P_ONLY,
    'D3-removal': P_ONLY,
    'E3-two-workers': P_ONLY,
    'REBIND': P_ONLY,
    'ABA': {'P': set(), 'N-rev': {'L2'}, 'N-order': set()},
    'WINDOW': {'P': set(), 'N-window': {'S1'}},
}
NOT_APPLICABLE = {
    'SC24': 'The scenario tests the lifetime of a repair-view transfer. The new protocol has no '
            'repair view, no view pages and no tombstone expiry, so there is no transfer to outlive.',
}
HORIZON = {'B6-never-succeeds': 600, 'B2-silent-projection': 400}


def scenario(name, variant):
    need = []
    if name == 'SC15':      # write, delete, late ack, removal
        s = Scripted(variant, uids=('d0',))
        s.never_held('d0', 8)
        s.plan[('retrieval', 'd0')] = [dict(post=0)]
        s.reports[('ack', 'd0')] = [[2]]
        s.at(11, 'action', 'delete', ['d0'])
        need = [lambda s: s.enforced('d0') or 'd0 not judged deleted at the end']
        s.watch = [lambda s: s.time < 12 and s.docs['d0']['deleted'] and s.enforced('d0')
                   and 'judged before the removal was acknowledged']
    elif name == 'SC16':    # a projection away longer than the old feed retention
        s = Scripted(variant, uids=('d0',))
        s.at(1, 'action', 'pause', ['retrieval', 99])
        s.at(10, 'action', 'delete', ['d0'])
        s.watch = [lambda s: s.time < 100 and s.enforced('d0') and 'judged while its holder was away']
        need = [lambda s: s.enforced('d0') or 'not judged after the projection returned']
    elif name == 'SC18':    # page {d0, d2}: d2 regenerates while d0 is deleted
        s = Scripted(variant, 'wiki')
        s.plan[('wiki', 'd2')] = [dict(work=5)]
        s.at(10, 'x_revision', 'd2', 50)
        s.at(13, 'action', 'delete', ['d0'])
        need = [lambda s: s.projs['wiki']['copies']['c0'].get(('d2', 'r0')) == 50 or 'd2 not regenerated']
    elif name == 'SC19':    # an old write acknowledgement arrives long after the removal
        s = Scripted(variant, uids=('d0',))
        s.reports[('ack', 'd0')] = [[125]]
        s.at(1, 'x_revision', 'd0', 50)
        s.at(5, 'action', 'delete', ['d0'])
        need = [lambda s: s.metrics['acks_old_ignored'] == 1 or s.variant != 'P' or 'old ack not seen']
    elif name in ('SC20r', 'SC20u'):   # the platform's records go back; declared or not
        s = Scripted(variant)
        s.at(10, 'x_revision', 'd0', 50)
        s.at(20, 'x_rewind', name == 'SC20r')
        need = [lambda s: s.metrics['restores_declared'] == (name == 'SC20r') or 'declaration count']
    elif name == 'NC2':     # the removal's acknowledgement is lost; an old write ack arrives
        s = Scripted(variant, uids=('d0',))
        s.reports[('ack', 'd0')] = [[1], []]
        s.at(1, 'x_revision', 'd0', 50)
        s.at(10, 'action', 'delete', ['d0'])
        old = dict(p='retrieval', key=('retrieval', 'd0', 'r0'), seq=1, epoch=0, lease=0,
                   action='write', rev=1, redo=False, cls='daily', worker='w0')
        s.at(14, 'receive', dict(kind='ack', tok=old, p='retrieval'))
        need = [lambda s: len([e for e in s.offers_of('d0') if e[3] == 'remove']) == 2 or s.variant != 'P' or 'removal not offered twice',
                lambda s: s.metrics['acks_old_ignored'] == 1 or s.variant != 'P' or 'old ack not ignored']
    elif name == 'SC21':    # round 2's witness: a confirmed write lands after another key moved on
        s = Scripted(variant)
        s.plan[('retrieval', 'd0')] = [dict(post=5)]
        s.at(9, 'x_revision', 'd0', 50)
        s.at(11, 'action', 'withdraw', ['d2', True])
        need = [lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r0'): 50} or 'store',
                lambda s: s.metrics['acks_accepted'] == 2 and s.metrics['confirm_go'] == 2 or 'both records not confirmed and acknowledged']
    elif name == 'SC22':    # the page write lands, the worker dies before any ack is sent
        s = Scripted(variant, 'wiki')
        s.crash_after_land = True
        s.at(10, 'x_revision', 'd0', 50)
        need = [lambda s: s.runs_of('d0') == 1 or 'costly work repeated',
                lambda s: s.metrics['skips_by_one_read'] == 1 or s.variant != 'P' or 'no skip by one read']
    elif name == 'SC23':    # confirmed, then deleted, then the write lands
        s = Scripted(variant, uids=('d0',))
        s.never_held('d0', 8)
        s.plan[('retrieval', 'd0')] = [dict(post=8)]
        s.at(12, 'action', 'delete', ['d0'])
        need = [lambda s: s.metrics['late_ineligible'] == 1 or 'the late landing did not happen',
                lambda s: s.enforced('d0') or 'not judged at the end']
    elif name == 'A2-crash':   # costly work done, crash before the store write
        s = Scripted(variant, uids=('d0',))
        s.plan[('retrieval', 'd0')] = [dict(work=5, post=3)]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(18, 'action', 'crash', ['retrieval'])
        need = [lambda s: s.runs_of('d0') == 2 or 'work not redone exactly once',
                lambda s: s.metrics['commits'] == 1 or 'store written more than once']
    elif name == 'B4-lost-ack':
        s = Scripted(variant, uids=('d0',))
        s.reports[('ack', 'd0')] = [[]]
        s.at(10, 'x_revision', 'd0', 50)
        need = [lambda s: s.runs_of('d0') == 1 or 'costly work repeated',
                lambda s: len(s.offers_of('d0')) == 2 or s.variant != 'P' or 'not offered again']
    elif name == 'B5-long':    # a long job that keeps reporting "still working"
        s = Scripted(variant, 'wiki', uids=('d0',))
        s.plan[('wiki', 'd0')] = [dict(work=4 * ACK_WAIT)]
        s.at(10, 'x_revision', 'd0', 50)
        need = [lambda s: len(s.offers_of('d0')) == 1 or 'offered again despite still-working',
                lambda s: s.metrics['extends'] >= 4 or 'no extensions']
    elif name == 'B5-silent':  # the same long job with no report
        s = Scripted(variant, uids=('d0',))
        s.plan[('retrieval', 'd0')] = [dict(work=4 * ACK_WAIT)]
        s.at(10, 'x_revision', 'd0', 50)
        need = [lambda s: len(s.offers_of('d0')) == 2 or 'not offered again after silence',
                lambda s: s.metrics['commits'] == 1 or 'written twice',
                lambda s: s.metrics['confirm_done'] == 1 or 'the silent worker was not told it is done']
    elif name == 'B6-never-succeeds':
        s = Scripted(variant)
        s.offer_cap = 1
        s.plan[('retrieval', 'd0')] = [dict(fail=True) for _ in range(40)]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(40, 'x_revision', 'd2', 60)

        def gaps_grow(s):
            times = [entry[0] for entry in s.offers_of('d0')]
            gaps = [b - a for a, b in zip(times, times[1:])]
            return (len(gaps) >= 6 and gaps == sorted(gaps) and gaps[-1] > gaps[0]) or 'gaps %s' % gaps
        need = [gaps_grow,
                lambda s: [e[0] for e in s.offers_of('d2')] == [41] or 'd2 held up: offered at %s' % [e[0] for e in s.offers_of('d2')],
                lambda s: s.projs['retrieval']['copies']['c0'][('d2', 'r0')] == 60 or 'd2 not written',
                lambda s: s.row('retrieval', 'd0') == 'failed' or 'row is not failed',
                lambda s: s.row('retrieval', 'd2') == 'serving' or 'd2 row',
                lambda s: s.metrics['alerts_never_succeeds'] == 1 or 'no alert']
    elif name == 'B2-silent-projection':   # d0 is held by wiki; d2 is owed to wiki and was never written
        s = Scripted(variant, both=True)
        del s.projs['wiki']['copies']['c0'][('d2', 'r0')]
        s.keys[('wiki', 'd2', 'r0')].update(confirmed=None, acked=None)
        s.at(1, 'action', 'pause', ['wiki', 10 ** 6])
        s.at(10, 'action', 'delete', ['d0'])
        s.at(10, 'action', 'delete', ['d2'])
        s.at(300, 'x_retire', 'wiki')
        s.watch = [lambda s: 30 < s.time < 300 and (s.enforced('d0') or not s.enforced('d2'))
                   and 'while wiki is silent: d0 judged or d2 not judged']
        need = [lambda s: s.enforced('d0') or 'd0 not judged after the declared retirement']
    elif name == 'B2-offered-never-written':   # offered, deleted before any go
        s = Scripted(variant, uids=('d0',))
        s.never_held('d0', 8)
        s.plan[('retrieval', 'd0')] = [dict(work=30)]
        s.at(12, 'action', 'delete', ['d0'])
        s.watch = [lambda s: s.time >= 12 and not s.enforced('d0') and 'not judged at once',
                   lambda s: s.stores_holding('d0') and 'written after the deletion']
        need = [lambda s: s.metrics['confirm_stale'] == 1 or 'the worker was not refused']
    elif name == 'B3-projection-restore':
        s = Scripted(variant)
        backup = dict(s.projs['retrieval']['copies']['c0'])
        s.reports[('ack', 'd2')] = [[40]]
        s.at(10, 'action', 'delete', ['d0'])
        s.at(30, 'x_revision', 'd2', 50)
        s.at(40, 'x_restore_store', backup)
        need = [lambda s: s.metrics['reports_rejected_epoch'] == 1 or 'pre-restore ack not rejected',
                lambda s: s.metrics['restore_gate_flips'] == 1 or 'no gated flip for d0',
                lambda s: not s.stores_holding('d0') or 'the restored copy of d0 was not removed']
    elif name == 'RESTORE-in-window':   # a restore is declared while a confirmed write has not landed
        s = Scripted(variant, uids=('d0',))
        s.plan[('retrieval', 'd0')] = [dict(post=30)]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(14, 'x_rewind', True)
        s.at(15, 'action', 'delete', ['d0'])
        need = [lambda s: s.enforced('d0') or 'not judged',
                lambda s: s.metrics['reports_rejected_epoch'] == 1 or 'the pre-restore ack was not rejected']
    elif name == 'RESTORE-then-delete':   # a deletion arrives while the pass is running
        s = Scripted(variant)
        s.offer_cap = 1
        s.at(10, 'x_rewind', True)
        s.at(11, 'action', 'delete', ['d2'])
        s.watch = [lambda s: s.enforced('d2') and s.stores_holding('d2') and 'judged while stored']
        need = [lambda s: s.offer_log[0][1][1] == 'd2' and s.offer_log[0][3] == 'remove' or 'the removal was not first',
                lambda s: s.enforced('d2') or 'not judged']
    elif name == 'EPOCH':   # the rewind takes sequence numbers back; an old token then equals a new one
        s = Scripted(variant, uids=('d0',))
        s.reports[('ack', 'd0')] = [[1], [8]]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(14, 'x_revision', 'd0', 60)
        s.at(20, 'x_rewind', True)
        s.at(21, 'action', 'delete', ['d0'])
        need = [lambda s: s.metrics['reports_rejected_epoch'] == 1 or 'the pre-restore ack was not rejected',
                lambda s: s.enforced('d0') or 'not judged']
    elif name == 'C6-redo':
        s = Scripted(variant, uids=('d0', 'd2', 'd4', 'd6'))
        s.offer_cap = 1
        s.at(10, 'x_redo')
        s.at(11, 'x_revision', 'd2', 50)
        s.at(12, 'action', 'delete', ['d4'])
        s.watch = [lambda s: any(s.row('retrieval', u) != 'serving' for u in ('d0', 'd6'))
                   and 'a row changed during the redo']

        def order(s):
            seen = [(entry[1][1], entry[4]) for entry in s.offer_log]
            want = [('d2', 'daily'), ('d4', 'removal'), ('d0', 'bulk'), ('d6', 'bulk')]
            return seen == want or 'order %s' % seen
        need = [order,
                lambda s: all(s.runs_of(u) == 1 for u in ('d0', 'd2', 'd6')) or 'not redone exactly once',
                lambda s: s.metrics['skips_by_one_read'] == 0 or 'a redo was skipped']
    elif name == 'C0-two-copies':
        s = Scripted(variant, uids=('d0',))
        s.projs['retrieval']['copies']['c1'] = dict(s.projs['retrieval']['copies']['c0'])
        s.first_copy_then_crash = True
        s.at(10, 'x_revision', 'd0', 50)
        key = ('retrieval', 'd0', 'r0')
        s.watch = [lambda s: s.keys[key]['acked'][2] == 50
                   and any(c.get(('d0', 'r0')) != 50 for c in s.projs['retrieval']['copies'].values())
                   and 'acknowledged while a copy lacks the revision']
        need = [lambda s: s.runs_of('d0') == 2 or 'second attempt did not write both copies']
    elif name == 'C0-late-write':   # a worker past its wait writes after the removal
        s = Scripted(variant, uids=('d0',))
        s.plan[('retrieval', 'd0')] = [dict(work=100)]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(80, 'action', 'delete', ['d0'])
        need = [lambda s: s.enforced('d0') or 'not judged',
                lambda s: s.metrics['confirm_stale'] == 1 or s.variant != 'P' or 'late worker not refused']
    elif name in ('D1-partial', 'D1-void'):   # one Document of a Resource run fails
        s = Scripted(variant, 'wiki')
        s.plan[('wiki', 'd0')] = [dict(fail=True, void=name == 'D1-void')]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(10, 'x_revision', 'd2', 60)
        store = s.projs['wiki']['copies']['c0']
        if name == 'D1-partial':
            seen = []
            s.watch = [lambda s: seen.append(1) if store[('d2', 'r0')] == 60 and store[('d0', 'r0')] == 1 else None,
                       lambda s: store[('d0', 'r0')] not in (1, 50) and 'the failed Document lost its old content']
            need = [lambda s: s.metrics['runs_partial'] == 1 or 'no partial run',
                    lambda s: bool(seen) or 'the page never showed d2 new beside d0 old']
        else:
            need = [lambda s: s.metrics['runs_void'] == 1 or 'no void run']
        s.watch.append(lambda s: s.keys[('wiki', 'd0', 'r0')]['acked'][2] == 50
                       and store[('d0', 'r0')] != 50 and 'acknowledged a Document that is not on the page')
    elif name == 'D3-batch':   # the team's batch queue outlasts the registered wait
        s = Scripted(variant, 'wiki', uids=('d0',))
        s.batch_wait['wiki'] = ACK_WAIT + 40
        s.at(10, 'x_revision', 'd0', 50)
        need = [lambda s: len(s.offers_of('d0')) == 2 or 'no second offer',
                lambda s: s.runs_of('d0') == 1 or 'generated twice']
    elif name == 'D3-removal':   # a removal passes a batch that is still waiting
        s = Scripted(variant, 'wiki')
        s.batch_wait['wiki'] = 50
        s.at(10, 'x_revision', 'd2', 50)
        s.at(20, 'action', 'delete', ['d0'])
        s.watch = [lambda s: s.time == 40 and not s.enforced('d0') and 'the removal waited for the batch']
        need = [lambda s: s.projs['wiki']['copies']['c0'] == {('d2', 'r0'): 50} or 'store']
    elif name == 'E3-two-workers':   # the first holder is silent; both reach the write
        s = Scripted(variant, uids=('d0',))
        s.plan[('retrieval', 'd0')] = [dict(work=72), dict(work=5, post=5)]
        s.at(10, 'x_revision', 'd0', 50)
        need = [lambda s: s.metrics['confirm_busy'] == 1 or 'second writer not held off',
                lambda s: s.metrics['commits'] == 1 or 'written twice',
                lambda s: len({entry[5] for entry in s.offers_of('d0')}) == 2 or 'same worker twice']
    elif name == 'REBIND':
        s = Scripted(variant, uids=('d0',))
        s.at(10, 'action', 'rebind', ['d0', 'r1'])
        need = [lambda s: s.projs['retrieval']['copies']['c0'] == {('d0', 'r1'): 1} or 'store',
                lambda s: sorted(e[3] for e in s.offers_of('d0')) == ['remove', 'write'] or 'offers']
    elif name == 'ABA':     # A -> B -> A with the first A's acknowledgement delayed
        s = Scripted(variant, uids=('d0',))
        s.reports[('ack', 'd0')] = [[101]]
        s.plan[('retrieval', 'd0')] = [{}, {}, dict(work=60)]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(20, 'x_revision', 'd0', 60)
        s.at(70, 'action', 'rollback', ['d0'])
        need = [lambda s: s.variant != 'P' or s.metrics['acks_old_ignored'] == 1 or 'late ack not ignored']
    elif name == 'WINDOW':  # the owner's obligation: a confirmed write lands in the window or not at all
        s = Scripted(variant, uids=('d0',))
        s.plan[('retrieval', 'd0')] = [dict(post=WRITE_WINDOW + 15)]
        s.at(10, 'x_revision', 'd0', 50)
        s.at(20, 'action', 'delete', ['d0'])
        need = [lambda s: s.enforced('d0') or 'not judged']
    else:
        raise ValueError(name)
    s.name, s.need = name, need
    s.workload_hash = 'scripted:' + name
    s.external_end = max([e[0] for e in s.q if e[2] in ('action',) or e[2].startswith('x_')] or [0])
    return s


def observe(name, variant):
    s = scenario(name, variant)
    result = s.run(horizon=HORIZON.get(name))
    expected, actual = EXPECTED[name][variant], set(result['violations'])
    missed = [str(note) for note in (check(s) for check in s.need) if note is not True and note] if not expected else []
    matches = (expected <= actual if expected else not actual) and result['unknown'] is None
    if not expected:
        matches = matches and not missed and not s.notes
    return s, dict(scenario=name, variant=variant, expected=sorted(expected), observed=sorted(actual),
                   unmet=missed, watch_notes=s.notes, matches_expected=bool(matches), model=result)


if __name__ == '__main__':
    import sys
    only = sys.argv[1:]
    bad = 0
    for name, matrix in EXPECTED.items():
        for variant in matrix:
            if only and name not in only:
                continue
            s, row = observe(name, variant)
            bad += not row['matches_expected']
            print('%-22s %-9s expected=%-16s observed=%-22s %s %s %s' % (
                name, variant, row['expected'], row['observed'],
                'ok' if row['matches_expected'] else 'MISMATCH', row['unmet'] or '', row['watch_notes'] or ''))
            if only and '-v' in only or (only and not row['matches_expected']):
                print('\n'.join(s.trace))
    print('mismatches:', bad)
