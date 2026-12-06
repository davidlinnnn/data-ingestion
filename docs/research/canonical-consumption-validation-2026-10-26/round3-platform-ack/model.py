#!/usr/bin/env python3
"""Round 3 (#406) discrete-event model: the platform keeps the handoff state.

PROTOTYPE. Throwaway code that answers one question: does "the platform records
what each projection acknowledged and offers again what is not acknowledged"
hold under the round-2 workloads and faults? Stdlib only. Rules and predicates
are mapped in MAPPING.md; the round-2 files are imported, never edited.
"""
import sys
sys.dont_write_bytecode = True
from collections import Counter, deque
from copy import deepcopy
import hashlib
import heapq
import importlib.util
import json
from pathlib import Path
import random

ROOT = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('round2_model', ROOT.parent / 'round2' / 'model.py')
round2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(round2)
workload, FAMILIES = round2.workload, round2.FAMILIES

VARIANTS = ['P', 'D-only', 'N-order', 'N-rev', 'N-reg', 'N-reoffer', 'N-window', 'N-wback', 'N-epoch']
INVARIANTS = ['S1', 'S1_flipback', 'L0', 'L1', 'L2', 'Lq', 'L5']
PROJECTIONS = ['retrieval', 'wiki']
ACK_WAIT, WRITE_WINDOW, RETRY_LIFETIME = 60, 45, 90
BACKOFF_BASE, BACKOFF_CAP, REMOVAL_CAP, ALERT_K = 4, 64, 16, 5
RANK = {'removal': 0, 'daily': 1, 'bulk': 2}
WORKER_KINDS = {'batch', 'start_run', 'finish', 'land', 'extend', 'outbox'}


class Sim:
    def __init__(self, seed=0, variant='P', name='W-real', actions=None,
                 full_trace=False, faults=True, declare=True, extra_restore=False):
        assert variant in VARIANTS
        self.seed, self.variant, self.name = seed, variant, name
        self.faults, self.declare = faults, declare
        self.r = random.Random(seed ^ 0x406A5)
        self.q, self.serial, self.time, self.steps = [], 0, 0, 0
        self.trace = [] if full_trace else deque(maxlen=100)
        self.last_events = deque(maxlen=30)
        self.failures, self.witnesses, self.metrics = Counter(), {}, Counter()
        self.unknown = None
        self.docs = {'d%d' % i: dict(source='s%d' % (i % 2), resource='r0', source_revision=1,
                                     revision=i + 1, previous=None, deleted=False,
                                     withdrawn=False, blocked=False) for i in range(8)}
        self.next_revision = 8
        self.profiles = {'s0': set(PROJECTIONS), 's1': {'retrieval'}}
        self.moved_out = set()
        self.projs = {p: dict(copies={'c0': {}}, serving='c0', switched=False, epoch=0, cepoch=0,
                              paused_until=0, lost_until=0, next_pull=None, rr=0, retired=False,
                              queue={}, batching=set(), locked=set())
                      for p in PROJECTIONS}
        self.keys = {}
        self.ids = 0
        self.previous = {}
        self.saved = {}
        self.work_runs = Counter()
        self.latency = {}        # (class, redo in progress) -> [first offers, total wait, longest wait]
        self.deleted_at, self.judge_latency = {}, []
        self.offer_log = []
        for p in PROJECTIONS:
            for uid in self.docs:
                want = self.desired(uid, p)
                if want is not None:
                    key = (p, uid, want[0])
                    self.rec(key).update(seq=1, target=want[1], confirmed=(1, 'write'),
                                         acked=(1, 'write', want[1]))
                    self.projs[p]['copies']['c0'][key[1:]] = want[1]
        self.actions = actions if actions is not None else workload(seed, name)
        self.workload_hash = hashlib.sha256(json.dumps(self.actions).encode()).hexdigest()
        self.external_end = max([t for t, _, _ in self.actions] or [0])
        for t, kind, args in self.actions:
            self.at(t, 'action', kind, args)
        self.extra_restore = extra_restore
        if extra_restore:   # not a workload action: a declared restore in the middle of the workload
            self.restore_time = 60 + (seed * 37) % 240
            self.at(self.restore_time, 'x_extra_restore', PROJECTIONS[seed % 2])

    def x_extra_restore(self, p):
        self.rewind_platform(p, self.saved['half'], declared=True)

    # ---- scheduling, logging --------------------------------------------
    def at(self, t, kind, *args):
        assert t >= self.time, (t, self.time, kind)
        self.serial += 1
        heapq.heappush(self.q, (t, self.serial, kind, args))

    def later(self, delay, kind, *args):
        self.at(self.time + delay, kind, *args)

    def log(self, text):
        self.trace.append('%04d %s' % (self.time, text))

    def fail(self, invariant, detail):
        self.failures[invariant] += 1
        if invariant not in self.witnesses:
            self.witnesses[invariant] = dict(seed=self.seed, variant=self.variant, time=self.time,
                                             step=self.steps, detail=detail, trace=list(self.trace)[-25:])
            self.log('VIOLATION %s %s' % (invariant, json.dumps(detail, sort_keys=True, default=repr)))

    # ---- hooks a scripted scenario overrides ----------------------------
    def work_delay(self, run):
        slow = self.faults and self.r.random() < .15
        self.metrics['slow_attempts'] += slow
        return self.r.randint(25, 85) if slow else self.r.randint(1, 9)

    def work_fails(self, run):
        return self.faults and self.r.random() < .12

    def void_run(self, run):
        return self.r.random() < .5

    def post_delay(self, run):
        return self.r.randint(15, 40) if self.faults and self.r.random() < .15 else self.r.randint(1, 6)

    def write_fails(self, run):
        return self.faults and self.r.random() < .12

    def batch_delay(self, p, page):
        return self.r.randint(25, 85) if self.faults and self.r.random() < .15 else self.r.randint(1, 9)

    def copy_delays(self, env):
        if not self.faults:
            return [1]
        return [self.r.randint(90, 180) if self.r.random() < .1 else self.r.randint(1, 40)
                for _ in range(self.r.randint(1, 3))]

    def arrive_fails(self, env):
        return self.faults and self.r.random() < .12

    def pull_delay(self):
        return self.r.randint(1, 7)

    def cap(self):
        return self.r.randint(1, 4)

    # ---- the documents and what each projection should hold (E5) ---------
    def current(self, uid):
        d = self.docs[uid]
        return None if d['deleted'] or d['withdrawn'] else d['revision']

    def desired(self, uid, p):
        d = self.docs[uid]
        if d['deleted'] or d['withdrawn'] or d['blocked'] or p not in self.profiles[d['source']]:
            return None
        return (d['resource'], d['revision'])

    def family(self, uid):
        return next(pair for pair in FAMILIES if uid in pair)

    def page(self, p, key):
        return ((self.family(key[1]) if p == 'wiki' else (key[1],)), key[2])

    def live(self, p):
        return not self.projs[p]['retired']

    # ---- the platform's record: one per (projection, Document, Resource) -
    def rec(self, key):
        if key not in self.keys:
            self.keys[key] = dict(seq=0, target=None, cls='daily', since=0, confirmed=None, acked=None,
                                  lease=None, k=0, not_before=0, redo=False, restoring=False,
                                  offered_seq=None, failed_seq=None, progress=None)
        return self.keys[key]

    def settled(self, rec):
        a = rec['acked']
        if a is None or rec['restoring']:
            return False
        if self.variant == 'N-rev':   # no sequence number: the revision is compared
            same = (a[1] == 'remove') if rec['target'] is None else (a[1] == 'write' and a[2] == rec['target'])
            return same and not rec['redo']
        return a[0] == rec['seq']

    def held(self, rec):
        """May the projection's store contain this Document? The deletion judgment reads only this."""
        a, c = rec['acked'], rec['confirmed']
        if self.variant == 'N-reg':   # no registration: only an acknowledged write counts
            return a is not None and a[1] == 'write'
        if c is None:
            return False
        if self.variant == 'N-rev':
            return not (a is not None and a[1] == 'remove' and c[1] == 'remove')
        return not (a is not None and a[1] == 'remove' and a[0] == c[0])

    def owed(self, rec):
        return not self.settled(rec) and (rec['target'] is not None or self.held(rec))

    def bump(self, key, rec, target, cls):
        was_daily = self.owed(rec) and rec['cls'] == 'daily'
        rec.update(target=target, seq=rec['seq'] + 1, since=self.time, k=0, not_before=self.time)
        rec['cls'] = 'removal' if target is None else ('daily' if was_daily else cls)
        if target is None:
            rec['redo'] = False
        lease = rec['lease']
        if lease is not None and (lease['state'] == 'offered' or self.variant == 'D-only'):
            rec['lease'] = None   # an offer not yet confirmed dies with its target
            self.metrics['offers_revoked'] += 1
        self.log('target %s seq=%d target=%s class=%s' % (key, rec['seq'], target, rec['cls']))

    def retarget(self, cls):
        for p in PROJECTIONS:
            if not self.live(p):
                continue
            for uid in self.docs:
                want = self.desired(uid, p)
                keys = {k for k in self.keys if k[0] == p and k[1] == uid}
                if want is not None:
                    keys.add((p, uid, want[0]))
                for key in sorted(keys):
                    rec = self.rec(key)
                    target = want[1] if want is not None and want[0] == key[2] else None
                    if target != rec['target']:
                        self.bump(key, rec, target, cls)
            self.wake(p)

    def offerable(self, rec):
        if rec['lease'] is not None or self.time < rec['not_before'] or not self.owed(rec):
            return False
        return not (self.variant == 'N-reoffer' and rec['offered_seq'] == rec['seq'])

    def wake(self, p):
        """Long-poll semantics: a pull happens when something can be offered."""
        P = self.projs[p]
        if not self.live(p):
            return
        waiting = [max(self.time, rec['not_before']) for key, rec in self.keys.items()
                   if key[0] == p and rec['lease'] is None and self.owed(rec)
                   and not (self.variant == 'N-reoffer' and rec['offered_seq'] == rec['seq'])]
        if not waiting:
            return
        t = max(min(waiting), P['paused_until'], P['lost_until']) + self.pull_delay()
        if P['next_pull'] is None or t < P['next_pull']:
            P['next_pull'] = t
            self.at(t, 'pull', p, t)

    def pull(self, p, stamp):
        P = self.projs[p]
        if P['next_pull'] != stamp or not self.live(p):
            return
        P['next_pull'] = None
        if self.time < max(P['paused_until'], P['lost_until']):
            self.wake(p)
            return
        ready = sorted((RANK[rec['cls']], rec['since'], key) for key, rec in self.keys.items()
                       if key[0] == p and self.offerable(rec))
        offers = []
        for _, _, key in ready[:self.cap()]:
            rec = self.keys[key]
            self.ids += 1
            P['rr'] ^= 1
            action = 'remove' if rec['target'] is None else 'write'
            rec['lease'] = dict(id=self.ids, worker='w%d' % P['rr'], state='offered',
                                deadline=self.time + ACK_WAIT)
            if rec['offered_seq'] != rec['seq']:
                lat = self.latency.setdefault('%s|%s' % (rec['cls'], 'redo' if self.redo_remaining(p) else 'no-redo'), [0, 0, 0])
                wait = self.time - rec['since']
                lat[0], lat[1], lat[2] = lat[0] + 1, lat[1] + wait, max(lat[2], wait)
            rec['offered_seq'] = rec['seq']
            if self.variant == 'D-only':   # the offer itself is the registration
                rec['confirmed'] = (rec['seq'], action)
            tok = dict(p=p, key=key, seq=rec['seq'], epoch=P['epoch'], lease=self.ids, action=action,
                       rev=rec['target'], redo=rec['redo'], cls=rec['cls'], worker=rec['lease']['worker'])
            self.at(self.time + ACK_WAIT, 'expire', key, self.ids)
            self.metrics['offers'] += 1
            self.metrics['offers_' + rec['cls']] += 1
            self.offer_log.append((self.time, key, rec['seq'], action, rec['cls'], tok['worker']))
            self.log('offer %s seq=%d %s rev=%s class=%s to %s lease=%d' %
                     (key, rec['seq'], action, rec['target'], rec['cls'], tok['worker'], self.ids))
            offers.append(tok)
        self.deliver(p, offers)
        self.wake(p)

    def fresh(self, tok, rec):
        if tok['epoch'] != self.projs[tok['p']]['epoch'] and self.variant != 'N-epoch':
            return False
        if self.variant == 'N-rev':
            return (tok['rev'] if tok['action'] == 'write' else None) == rec['target']
        return tok['seq'] == rec['seq']

    def confirm(self, tok):
        """Registration before a write: the fence, the currency check and the 'may hold' record."""
        rec = self.keys[tok['key']]
        if not self.fresh(tok, rec):
            answer = 'stale'
        elif self.settled(rec):
            answer = 'done'
        elif rec['lease'] is not None and rec['lease']['state'] == 'writing' and rec['lease']['id'] != tok['lease']:
            answer = 'busy'
        else:
            answer = 'go'
            rec['lease'] = dict(id=tok['lease'], worker=tok['worker'], state='writing',
                                deadline=self.time + WRITE_WINDOW)
            rec['confirmed'] = (tok['seq'], tok['action'])
            self.at(self.time + WRITE_WINDOW, 'expire', tok['key'], tok['lease'])
        self.metrics['confirm_' + answer] += 1
        self.log('confirm %s seq=%d %s -> %s' % (tok['key'], tok['seq'], tok['action'], answer))
        return answer

    def close(self, key, rec, unsuccessful):
        rec['lease'] = None
        if unsuccessful:
            rec['k'] += 1
            cap = REMOVAL_CAP if rec['target'] is None else BACKOFF_CAP
            rec['not_before'] = self.time + min(BACKOFF_BASE * 2 ** (rec['k'] - 1), cap)
            if rec['k'] == ALERT_K:
                self.metrics['alerts_never_succeeds'] += 1
        self.wake(key[0])

    def expire(self, key, lease_id):
        rec = self.keys[key]
        lease = rec['lease']
        if lease is None or lease['id'] != lease_id or lease['deadline'] > self.time:
            return
        self.metrics['expired_' + lease['state']] += 1
        self.log('expire %s lease=%d state=%s' % (key, lease_id, lease['state']))
        self.close(key, rec, True)

    def extend(self, tok, cepoch, progress=None):
        P = self.projs[tok['p']]
        if cepoch != P['cepoch'] or self.time < P['lost_until']:
            return
        rec = self.keys[tok['key']]
        lease = rec['lease']
        if lease is not None and lease['id'] == tok['lease'] and lease['state'] == 'offered':
            lease['deadline'] = self.time + ACK_WAIT
            rec['progress'] = progress
            self.at(lease['deadline'], 'expire', tok['key'], tok['lease'])
            self.metrics['extends'] += 1

    def receive(self, env):
        tok, kind = env['tok'], env['kind']
        key, p = tok['key'], tok['p']
        if not self.live(p):
            return
        rec = self.keys[key]
        if tok['epoch'] != self.projs[p]['epoch'] and self.variant != 'N-epoch':
            self.metrics['reports_rejected_epoch'] += 1
            self.log('REJECT report of an earlier restore epoch %s seq=%d' % (key, tok['seq']))
            return
        mine = rec['lease'] is not None and rec['lease']['id'] == tok['lease']
        if kind == 'failed':
            if mine:
                rec['failed_seq'] = tok['seq']
                self.log('report failed %s seq=%d' % (key, tok['seq']))
                self.metrics['failed_reports'] += 1
                self.close(key, rec, True)
            return
        a = rec['acked']
        if self.variant in ('N-order', 'N-rev') or a is None or tok['seq'] > a[0]:
            rec['acked'] = (tok['seq'], tok['action'], tok['rev'])
            rec['restoring'] = False
            if tok['redo'] and (self.variant == 'N-rev' or tok['seq'] == rec['seq']):
                rec['redo'] = False
            self.metrics['acks_accepted'] += 1
            self.log('ack %s seq=%d %s rev=%s settled=%s' %
                     (key, tok['seq'], tok['action'], tok['rev'], self.settled(rec)))
        else:
            self.metrics['acks_duplicate' if tok['seq'] == a[0] else 'acks_old_ignored'] += 1
            if tok['seq'] < a[0]:
                self.log('IGNORE old ack %s seq=%d < acknowledged seq=%d' % (key, tok['seq'], a[0]))
        if mine:
            if self.settled(rec):
                rec['k'] = 0
            self.close(key, rec, False)
        else:
            self.wake(p)

    # ---- declarations (B3', C6, item 9) -----------------------------------
    def declare_restore(self, p):
        P = self.projs[p]
        P['epoch'] += 1
        for key, rec in self.keys.items():
            if key[0] != p:
                continue
            daily = self.owed(rec) and rec['cls'] == 'daily'
            if rec['lease'] is not None and rec['lease']['state'] == 'offered':
                rec['lease'] = None   # a go already given keeps its window; nothing is offered until it closes
            rec.update(seq=rec['seq'] + 1, confirmed=(rec['seq'] + 1, 'unknown'), acked=None,
                       k=0, not_before=self.time, since=self.time, restoring=True,
                       cls='removal' if rec['target'] is None else ('daily' if daily else 'bulk'))
        self.metrics['restores_declared'] += 1
        self.log('DECLARE restore %s epoch=%d' % (p, P['epoch']))
        self.wake(p)

    def declare_redo(self, p):
        count = 0
        for key, rec in self.keys.items():
            if key[0] != p or rec['target'] is None:
                continue
            daily = self.owed(rec) and rec['cls'] == 'daily'
            rec.update(seq=rec['seq'] + 1, redo=True, k=0, not_before=self.time,
                       cls='daily' if daily else 'bulk')
            if not daily:
                rec['since'] = self.time
            if rec['lease'] is not None and rec['lease']['state'] == 'offered':
                rec['lease'] = None
            count += 1
        self.metrics['redo_declared'] += 1
        self.metrics['redo_records'] += count
        self.log('DECLARE redo %s records=%d' % (p, count))
        self.wake(p)
        return count

    def redo_remaining(self, p):
        return sum(rec['redo'] for key, rec in self.keys.items() if key[0] == p)

    def retire_projection(self, p):
        self.projs[p]['retired'] = True
        for key in [k for k in self.keys if k[0] == p]:
            del self.keys[key]
        self.log('DECLARE retire %s' % p)

    # ---- workload ---------------------------------------------------------
    def action(self, kind, args):
        self.metrics['action_' + kind] += 1
        self.log('action %s %s' % (kind, args))
        if kind in ('source_update', 'method_refresh', 'rollback', 'delete', 'withdraw', 'rebind', 'block'):
            d = self.docs[args[0]]
            if kind in ('source_update', 'method_refresh'):
                d['source_revision'] += kind == 'source_update'
                self.next_revision += 1
                d['previous'], d['revision'] = d['revision'], self.next_revision
            elif kind == 'rollback':
                if d['previous'] is not None:
                    d['revision'], d['previous'] = d['previous'], d['revision']
            elif kind == 'delete':
                d['deleted'] = True
                self.deleted_at.setdefault(args[0], self.time)
            elif kind == 'withdraw':
                d['withdrawn'] = args[1]
            elif kind == 'block':
                d['blocked'] = args[1]
            elif kind == 'rebind':
                if d['resource'] != args[1]:
                    self.moved_out.add((args[0], d['resource']))
                d['resource'] = args[1]
            self.retarget('daily')
        elif kind == 'profile':
            source, p, added = args
            (self.profiles[source].add if added else self.profiles[source].discard)(p)
            self.retarget('bulk')   # a newly added projection fills as bulk work (E4, C5)
        elif kind in ('pause', 'liveness_loss'):
            p, duration = args
            self.projs[p]['paused_until' if kind == 'pause' else 'lost_until'] = self.time + duration
            self.at(self.time + duration, 'recover', p)
        elif kind == 'crash':
            P = self.projs[args[0]]
            P['cepoch'] += 1
            P['queue'].clear()
            P['batching'].clear()
            P['locked'].clear()
        elif kind == 'build':      # C0: a second copy is the team's own; C6 fills it
            P = self.projs[args[0]]
            P['copies'].setdefault('c1', {})
            self.declare_redo(args[0])
        elif kind == 'switch':     # the team changes over once its redo has no record left
            P = self.projs[args[0]]
            if 'c1' not in P['copies']:
                return
            if self.redo_remaining(args[0]):
                self.metrics['switch_waits'] += 1
                self.later(5, 'action', kind, args)
                return
            P['serving'], P['switched'] = 'c1', True
        elif kind == 'switch_back':
            P = self.projs[args[0]]
            if P['switched'] and 'c0' in P['copies']:
                P['serving'] = 'c0'
        elif kind == 'retire':
            P = self.projs[args[0]]
            if P['switched'] and len(P['copies']) == 2:
                del P['copies']['c1' if P['serving'] == 'c0' else 'c0']
        elif kind in ('rewind', 'silent_rewind'):
            self.rewind_platform('retrieval', self.saved[args[1]],
                                 declared=kind == 'rewind' and self.declare)
        else:
            raise AssertionError(kind)

    def recover(self, p):
        self.wake(p)

    def rewind_platform(self, p, saved, declared):
        """The platform's records of one projection go back: sequence number, confirmed write
        and acknowledgement. Stores, Documents, the restore epoch and open offers do not."""
        for key, rec in self.keys.items():
            if key[0] == p:
                rec['seq'], rec['confirmed'], rec['acked'] = deepcopy(saved.get(key, (0, None, None)))
        self.metrics['platform_rewinds'] += 1
        self.log('rewind platform records of %s declared=%s' % (p, declared))
        if declared:
            self.declare_restore(p)
        else:
            self.metrics['silent_rewinds'] += 1
            self.wake(p)

    # ---- the projection's workers (the owner's code plus the SDK) ---------
    def frozen(self, p, kind, *args):
        until = self.projs[p]['lost_until']
        if self.time < until:
            self.at(until, kind, *args)
            return True
        return False

    def deliver(self, p, offers):
        P = self.projs[p]
        for tok in offers:
            page = self.page(p, tok['key'])
            if p == 'wiki' and tok['action'] == 'write':   # D3: writes may wait for a batch
                P['queue'].setdefault(page, []).append(tok)
                if page not in P['batching']:
                    P['batching'].add(page)
                    self.later(self.batch_delay(p, page), 'batch', p, page, P['cepoch'])
            else:                                          # a removal never waits for a batch
                self.later(0, 'start_run', p, page, [tok], P['cepoch'])

    def batch(self, p, page, cepoch):
        P = self.projs[p]
        if cepoch != P['cepoch'] or self.frozen(p, 'batch', p, page, cepoch):
            return
        P['batching'].discard(page)
        newest = {}
        for tok in P['queue'].pop(page, []):
            newest[tok['key']] = tok
        if newest:
            self.start_run(p, page, list(newest.values()), cepoch)

    def copy_page(self, store, page):
        return {key: rev for key, rev in store.items() if key[0] in page[0] and key[1] == page[1]}

    def start_run(self, p, page, toks, cepoch):
        P = self.projs[p]
        if cepoch != P['cepoch'] or self.frozen(p, 'start_run', p, page, toks, cepoch):
            return
        removal = toks[0]['action'] == 'remove'
        sloppy = self.variant == 'N-wback' and removal
        if p == 'wiki' and not sloppy:
            if page in P['locked']:    # the owner runs one generation per page at a time
                self.later(2, 'start_run', p, page, toks, cepoch)
                return
            P['locked'].add(page)
        work = []
        for tok in toks:
            key = tok['key'][1:]
            have = [copy.get(key) for copy in P['copies'].values()]
            same = all(h is None for h in have) if tok['action'] == 'remove' else all(h == tok['rev'] for h in have)
            if tok['redo'] or not same:
                work.append(tok)
                self.work_runs[(tok['key'], tok['seq'])] += 1
            else:
                self.metrics['skips_by_one_read'] += 1
        run = dict(p=p, page=page, toks=toks, work=work, cepoch=cepoch, locks=p == 'wiki' and not sloppy,
                   snapshot={name: self.copy_page(copy, page) for name, copy in P['copies'].items()})
        self.metrics['runs'] += 1
        delay = self.work_delay(run) if work else 1
        failed = bool(work) and self.work_fails(run)
        if p == 'wiki':
            for n in range(1, delay // (ACK_WAIT // 2) + 1):
                for tok in toks:
                    self.later(n * (ACK_WAIT // 2), 'extend', tok, cepoch, 'generating')
        self.later(delay, 'finish', run, failed)

    def unlock(self, run):
        if run['locks']:
            self.projs[run['p']]['locked'].discard(run['page'])

    def finish(self, run, failed):
        p = run['p']
        P = self.projs[p]
        if run['cepoch'] != P['cepoch'] or self.frozen(p, 'finish', run, failed):
            return
        toks = list(run['toks'])
        if failed:
            self.metrics['attempt_failures'] += 1
            lost = run['work'] if len(toks) == 1 or self.void_run(run) else run['work'][:1]
            self.metrics['runs_void' if len(lost) == len(run['work']) and len(toks) > 1 else 'runs_partial'] += len(toks) > 1
            for tok in lost:
                self.send(p, 'failed', tok)
            lost_keys = {tok['key'] for tok in lost}
            toks = [tok for tok in toks if tok['key'] not in lost_keys] if len(lost) < len(run['work']) else []
        go = toks if self.variant == 'D-only' else [tok for tok in toks if self.confirm(tok) == 'go']
        if not go:
            self.unlock(run)
            return
        self.later(self.post_delay(run), 'land', run, go, self.time, self.write_fails(run))

    def land(self, run, go, confirmed_at, failed):
        p = run['p']
        P = self.projs[p]
        if run['cepoch'] != P['cepoch'] or self.frozen(p, 'land', run, go, confirmed_at, failed):
            return
        if self.time - confirmed_at > WRITE_WINDOW and self.variant not in ('N-window', 'D-only'):
            self.metrics['writes_abandoned_past_window'] += 1   # the owner's obligation
            self.log('ABANDON write past window %s' % [tok['key'] for tok in go])
            self.unlock(run)
            return
        if failed:
            self.metrics['store_write_failures'] += 1
            for tok in go:
                self.send(p, 'failed', tok)
            self.unlock(run)
            return
        for name, copy in P['copies'].items():      # C0: every copy the team holds
            if p == 'wiki':    # a page is published whole, from what the run read when it began
                content = dict(run['snapshot'].get(name, self.copy_page(copy, run['page'])))
                for key in self.copy_page(copy, run['page']):
                    del copy[key]
            else:
                content = copy
            for tok in go:
                key = tok['key'][1:]
                if tok['action'] == 'remove':
                    content.pop(key, None)
                else:
                    content[key] = tok['rev']
            if p == 'wiki':
                copy.update(content)
        for tok in go:
            uid, resource = tok['key'][1:]
            if tok['action'] == 'write':
                d = self.docs[uid]
                gone = d['deleted'] or d['withdrawn'] or d['blocked'] or d['resource'] != resource
                self.metrics['late_ineligible'] += gone
                self.metrics['late_revision'] += tok['rev'] != self.current(uid)
            self.log('store %s %s rev=%s copies=%s' % (tok['action'], tok['key'], tok['rev'], sorted(P['copies'])))
            self.send(p, 'ack', tok)
        self.metrics['commits'] += 1
        self.unlock(run)

    def send(self, p, kind, tok):
        env = dict(kind=kind, tok=tok, p=p, issued=self.time, cepoch=self.projs[p]['cepoch'],
                   state=dict(done=False))
        self.later(self.r.randint(1, 4) if self.faults else 0, 'outbox', env)

    def outbox(self, env):
        P = self.projs[env['p']]
        if env['cepoch'] != P['cepoch']:
            self.metrics['crash_lost_reports'] += 1
            return
        if env['state']['done'] or self.frozen(env['p'], 'outbox', env):
            return
        if self.time - env['issued'] >= RETRY_LIFETIME:
            self.metrics['report_giveups'] += 1    # nothing else to do: the platform offers again
            return
        delays = self.copy_delays(env)
        self.metrics['report_copies'] += len(delays)
        for delay in delays:
            self.later(delay, 'arrive', env)

    def arrive(self, env):
        if self.arrive_fails(env):
            self.metrics['report_retries'] += 1
            if not env['state']['done']:
                self.later(self.r.randint(1, 20), 'outbox', env)
            return
        env['state']['done'] = True
        self.receive(env)

    # ---- judgments and invariants -----------------------------------------
    def enforced(self, uid, resource=None):
        return not any(self.held(rec) for key, rec in self.keys.items()
                       if key[1] == uid and (resource is None or key[2] == resource))

    def row(self, p, uid):
        """What a Source sees for one projection (ADR-0017): computed from revisions, not sequence."""
        want = self.desired(uid, p)
        if want is None:
            return None
        rec = self.keys.get((p, uid, want[0]))
        if rec and rec['acked'] and rec['acked'][1] == 'write' and rec['acked'][2] == want[1]:
            return 'serving'
        return 'failed' if rec and rec['failed_seq'] == rec['seq'] else 'waiting'

    def stores_holding(self, uid):
        return sorted('%s/%s' % (p, name) for p, P in self.projs.items() if self.live(p)
                      for name, copy in P['copies'].items() if any(key[0] == uid for key in copy))

    def safety(self):
        for uid, d in self.docs.items():
            if not d['deleted']:
                continue
            judged = self.enforced(uid)
            if self.previous.get(uid, False) and not judged:
                self.metrics['flip_backs'] += 1
                holders = [rec for key, rec in self.keys.items() if key[1] == uid and self.held(rec)]
                if all(rec['restoring'] for rec in holders):
                    self.metrics['restore_gate_flips'] += 1
                else:
                    self.metrics['fact_based_flip_backs'] += 1
                    self.fail('S1_flipback', dict(uid=uid))
            if judged and not self.previous.get(uid, False):
                self.log('JUDGED deleted %s' % uid)
                if uid in self.deleted_at:
                    self.judge_latency.append(self.time - self.deleted_at.pop(uid))
                self.metrics['judged_while_a_projection_is_silent'] += any(
                    self.time < max(P['paused_until'], P['lost_until']) for P in self.projs.values())
            self.previous[uid] = judged
            stores = self.stores_holding(uid)
            if judged and stores:
                self.metrics['S1_boundaries'] += 1
                self.fail('S1', dict(uid=uid, stores=stores))

    def liveness(self):
        for p, P in self.projs.items():
            if not self.live(p):
                continue
            wanted = {}
            for uid in self.docs:
                want = self.desired(uid, p)
                if want is not None:
                    wanted[(uid, want[0])] = want[1]
            view = {key[1:]: rec['acked'][2] for key, rec in self.keys.items()
                    if key[0] == p and rec['acked'] is not None and rec['acked'][1] == 'write'}
            for name, copy in P['copies'].items():
                if copy != wanted:
                    self.fail('L1', dict(copy='%s/%s' % (p, name), store=repr(copy), desired=repr(wanted)))
                if copy != view:
                    self.fail('L2', dict(copy='%s/%s' % (p, name), store=repr(copy), acknowledged=repr(view)))
        left = [(key, 'owed' if self.owed(rec) else 'lease' if rec['lease'] else 'restoring' if rec['restoring'] else 'redo')
                for key, rec in self.keys.items()
                if self.owed(rec) or rec['lease'] or rec['restoring'] or rec['redo']]
        if left:
            self.fail('Lq', dict(left=left))
        for uid, d in self.docs.items():
            if (d['deleted'] or d['withdrawn']) and not self.enforced(uid):
                self.fail('L5', dict(uid=uid, scope='document'))
        for uid, resource in sorted(self.moved_out):
            if self.docs[uid]['resource'] != resource and not self.enforced(uid, resource):
                self.fail('L5', dict(uid=uid, resource=resource, scope='moved-out'))

    def snapshot(self):
        return {key: deepcopy((rec['seq'], rec['confirmed'], rec['acked'])) for key, rec in self.keys.items()}

    def step(self):
        self.time, _, kind, args = heapq.heappop(self.q)
        self.steps += 1
        self.last_events.append((self.time, kind))
        getattr(self, kind)(*args)
        self.safety()
        if self.time >= 200 and 't200' not in self.saved:
            self.saved['t200'] = self.snapshot()
        if self.extra_restore and self.time >= self.restore_time // 2 and 'half' not in self.saved:
            self.saved['half'] = self.snapshot()
        return kind

    def run(self, max_steps=30000, horizon=None):
        while self.q and self.steps < max_steps and (horizon is None or self.q[0][0] <= horizon):
            self.step()
        if self.q and horizon is None:
            kinds = Counter(event[2] for event in self.q)
            if self.time >= self.external_end and 'action' not in kinds:
                self.fail('L0', dict(reason='offer/report cycle at execution bound', queue=dict(kinds),
                                     cycle=list(self.last_events)))
            else:
                self.unknown = 'Execution bound before quiescence: ' + repr(dict(kinds))
        elif not self.q:
            assert not any(P['locked'] or P['queue'] for P in self.projs.values())
            self.liveness()
        result = dict(seed=self.seed, variant=self.variant, workload=self.name, declared=self.declare,
                      extra_restore=self.extra_restore,
                      violations=dict(self.failures), witnesses=self.witnesses, metrics=dict(self.metrics),
                      unknown=self.unknown, steps=self.steps, time=self.time, quiescent=not self.q,
                      workload_hash=self.workload_hash, trace_tail=list(self.trace)[-30:],
                      work_repeats=sum(n - 1 for n in self.work_runs.values()),
                      latency=self.latency, judge_latency=self.judge_latency)
        result['verdict'] = 'FAIL' if self.failures else ('UNKNOWN' if self.unknown else 'PASS')
        return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--variant', default='P', choices=VARIANTS)
    parser.add_argument('--workload', default='W-real')
    parser.add_argument('--seeds', type=int, default=5)
    parser.add_argument('--undeclared', action='store_true')
    parser.add_argument('--trace', type=int, help='print the full trace of one seed')
    a = parser.parse_args()
    if a.trace is not None:
        s = Sim(a.trace, a.variant, a.workload, full_trace=True, declare=not a.undeclared)
        out = s.run()
        print('\n'.join(s.trace))
        print(json.dumps({k: out[k] for k in ('verdict', 'violations', 'unknown', 'steps', 'time')}, default=repr))
    else:
        tally = Counter()
        for seed in range(a.seeds):
            out = Sim(seed, a.variant, a.workload, declare=not a.undeclared).run()
            tally[out['verdict']] += 1
            for name in out['violations']:
                tally[name] += 1
            if out['verdict'] != 'PASS':
                print(seed, out['verdict'], sorted(out['violations']), out['unknown'])
        print(dict(tally))
