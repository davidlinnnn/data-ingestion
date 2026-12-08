#!/usr/bin/env python3
"""Round 4 (#478): one wiki page of n Documents processed together. PROTOTYPE.

The design page's case beyond round 3's model limit (a page of two Documents at
most). One projection (`wiki`), one Resource, one page holding all n
Documents. One tick is 30 seconds, so round 3's ACK_WAIT of 60 ticks is the
registration's default `wait_s` of 1800 s. No faults: every delay is fixed.

The owner, as the design page assumes it:
- it runs one processing of the page at a time, of length T, back to back while
  it holds offers; a processing covers every offer the owner holds when it
  starts, and reads every Document of the page;
- it sends "still working" every ACK_WAIT/2 for every offer it holds, running
  (round 3's wiki) or queued for the next processing (round 3's wiki sends none
  while queued);
- the page lands only if every token's confirmation answers write (a `done`
  token is dropped from the page's write). The sim computes the answers first
  and confirms only when every one is write, so a discarded processing opens no
  write window: a real owner that confirms and then abandons would also hold
  those records back for one window. A discarded processing's tokens that would
  still get write go into the next processing, except kept ones: the owner
  reports those failed, so their newer revision is offered at once (a kept
  token's hold runs from its raise and would end during the next processing);
- after a processing it waits GATHER ticks before the next, so the offers its
  own reports free join the next processing;
- `prefetch` True (round 3's wiki): it takes offers while a processing runs
  and queues them for the next. `prefetch` False: it takes offers only when
  the page is free.

Edits: at t=1 every Document gets a new Source Revision (all n owed together:
a first fill, a Redo, or every Document changed); then each Document gets new
Source Revisions as a Poisson process at `rate` per tick until `horizon`.
"""
import sys
sys.dont_write_bytecode = True
import hashlib
import json
import math
from pathlib import Path
import random
sys.path.insert(0, str(Path(__file__).resolve().parent))
from kept import Kept, ACK_WAIT   # noqa: E402

TICKS_PER_HOUR = 120
GATHER = 4      # ticks the owner waits after a processing before the next starts: its reports are
                # taken (1-2 ticks) and the offers they free are taken (1 tick)


class Page(Kept):
    def __init__(self, seed, variant, n, T, rate, horizon, hold=ACK_WAIT, prefetch=True, first_fill=False):
        super().__init__(seed, variant, 'pages', actions=[], faults=False)
        self.n, self.T, self.rate, self.horizon = n, T, rate, horizon
        self.HOLD, self.prefetch, self.first_fill = hold, prefetch, first_fill
        self.retire_projection('retrieval')
        for key in [k for k in self.keys]:
            del self.keys[key]
        self.docs = {'p%02d' % i: dict(source='s0', resource='r0', source_revision=1, revision=1000 + i,
                                       previous=None, deleted=False, withdrawn=False, blocked=False)
                     for i in range(n)}
        self.next_revision = 2000
        copy = self.projs['wiki']['copies']['c0']
        copy.clear()
        for uid, d in self.docs.items():
            self.sr[d['revision']] = 1
            self.rec(('wiki', uid, 'r0')).update(seq=1, target=d['revision'], confirmed=(1, 'write'),
                                                 acked=(1, 'write', d['revision']))
            copy[(uid, 'r0')] = d['revision']
        edits = random.Random(seed * 1000003 + n)
        actions = [(1, 'source_update', [uid]) for uid in self.docs]
        if not first_fill:
            for uid in self.docs:
                t = 1.0
                while True:
                    t += edits.expovariate(rate)
                    if t > horizon:
                        break
                    actions.append((int(math.ceil(t)), 'source_update', [uid]))
        self.actions = sorted(actions)
        self.workload_hash = hashlib.sha256(json.dumps(self.actions).encode()).hexdigest()
        self.external_end = max(t for t, _, _ in self.actions)
        for t, kind, args in self.actions:
            self.at(t, 'action', kind, args)
        self.accepted = {uid: [] for uid in self.docs}   # [(revision, time)] not yet served
        self.latencies = []         # (accepted at, served after)
        self.processings = []       # dict per processing
        self.first_landing = None
        self.beating = False

    # fixed delays
    def work_delay(self, run):
        return self.T

    def post_delay(self, run):
        return 1

    def batch_delay(self, p, page):
        return 1

    def pull_delay(self):
        return 1

    def cap(self):
        return 1000

    def page(self, p, key):
        return (tuple(sorted(self.docs)), key[2])

    def action(self, kind, args):
        super().action(kind, args)
        if kind == 'source_update':
            self.accepted[args[0]].append((self.docs[args[0]]['revision'], self.time))

    # the owner
    def busy(self):
        return bool(self.projs['wiki']['locked'])

    def pull(self, p, stamp):
        P = self.projs[p]
        if not self.prefetch and self.busy() and P['next_pull'] == stamp:
            P['next_pull'] = None       # taken again when the page is free (unlock)
            return
        super().pull(p, stamp)

    def deliver(self, p, offers):
        super().deliver(p, offers)
        self.beat_queue()

    def beat_queue(self):
        if not self.beating and any(self.projs['wiki']['queue'].values()):
            self.beating = True
            self.later(ACK_WAIT // 2, 'owner_beat')

    def owner_beat(self):
        """Still working for every offer queued for the next processing."""
        self.beating = False
        P = self.projs['wiki']
        for toks in P['queue'].values():
            for tok in toks:
                self.extend(tok, P['cepoch'], 'queued')
        self.beat_queue()

    def start_run(self, p, page, toks, cepoch):
        P = self.projs[p]
        if page in P['locked']:     # picked up by the next processing of the page
            P['queue'].setdefault(page, []).extend(toks)
            self.beat_queue()
            return
        super().start_run(p, page, toks, cepoch)
        self.processings.append(dict(start=self.time, m=len(toks), outcome=None))

    def unlock(self, run):
        super().unlock(run)
        P = self.projs[run['p']]
        if run['page'] not in P['batching']:   # gather: the offers the run's own reports free join it
            P['batching'].add(run['page'])
            self.later(GATHER, 'batch', run['p'], run['page'], P['cepoch'])
        self.wake(run['p'])

    def answer(self, tok):
        """The answer `confirm` would give now, without registering anything: round 3's
        `confirm`, and `Kept.confirm` for a token below the record's seq."""
        rec = self.keys[tok['key']]
        lease = rec['lease']
        if tok['epoch'] != self.projs['wiki']['epoch']:
            return 'stale'
        if tok['seq'] == rec['seq']:
            if self.settled(rec):
                return 'done'
            return 'busy' if lease is not None and lease['state'] == 'writing' and lease['id'] != tok['lease'] else 'go'
        own = self.kept_lease(tok)
        if (self.rule and tok['seq'] < rec['seq'] and own is not None and own['seq'] == tok['seq']
                and self.live_kept(own) and rec['target'] is not None):
            return 'go'
        return 'stale'

    def finish(self, run, failed):
        P = self.projs[run['p']]
        if run['cepoch'] != P['cepoch']:
            return
        record = self.processings[-1]
        record['end'] = self.time
        answers = [self.answer(tok) for tok in run['toks']]
        if all(a in ('go', 'done') for a in answers):
            want = [tok for tok, a in zip(run['toks'], answers) if a == 'go']
            go = [tok for tok in want if self.confirm(tok) == 'go']
            assert len(go) == len(want), 'confirm disagreed with the answer computed before it'
            record['outcome'] = 'landed'
            if self.first_landing is None:
                self.first_landing = dict(time=self.time, processings=len(self.processings))
            self.later(self.post_delay(run), 'land', run, go, self.time, False)
            return
        record['outcome'] = 'discarded'
        self.metrics['processings_discarded'] += 1
        live = [tok for tok, a in zip(run['toks'], answers) if a == 'go']
        # A kept token's hold runs from its raise, so it would end during the next processing:
        # the owner reports it failed, which ends the kept offer and frees the newer revision at
        # once (not counted against it). Every other token still valid goes into the next one.
        for tok in live:
            if tok['seq'] < self.keys[tok['key']]['seq']:
                self.metrics['kept_released_on_discard'] += 1
                self.send(run['p'], 'failed', tok)
        live = [tok for tok in live if tok['seq'] == self.keys[tok['key']]['seq']]
        P['queue'].setdefault(run['page'], []).extend(live)   # still valid: into the next processing
        self.unlock(run)
        self.beat_queue()

    def receive(self, env):
        rec = self.keys.get(env['tok']['key'])
        before = rec and rec['acked']
        super().receive(env)
        after = rec and rec['acked']
        if after is not None and after != before and after[1] == 'write':
            uid = env['tok']['key'][1]
            # a later Source Revision counts for an earlier one (§5.5): every revision up to it
            pending = self.accepted[uid]
            while pending and pending[0][0] <= after[2]:
                rev, t = pending.pop(0)
                self.latencies.append((t, self.time - t))

    def run_first_fill(self, max_processings):
        while self.q and self.first_landing is None and len(self.processings) <= max_processings:
            self.step()
        return dict(landed=self.first_landing is not None,
                    processings=self.first_landing['processings'] if self.first_landing else len(self.processings),
                    time=self.first_landing['time'] if self.first_landing else self.time)

    def summary(self, result):
        window = [p for p in self.processings if p['start'] <= self.horizon and p['outcome']]
        landed = [p for p in window if p['outcome'] == 'landed']
        lam_T = self.rate * self.T
        return dict(verdict=result['verdict'], violations=result['violations'],
                    processings=len(window), landed=len(landed),
                    predicted_discards=sum(1 - math.exp(-p['m'] * lam_T) for p in window),
                    tokens_per_processing=sum(p['m'] for p in window) / max(1, len(window)),
                    first_landing=self.first_landing,
                    latencies=[lat for t, lat in self.latencies if t <= self.horizon],
                    served_in_window=sum(1 for t, lat in self.latencies if t <= self.horizon and t + lat <= self.horizon),
                    accepted=sum(1 for t, lat in self.latencies if t <= self.horizon),
                    edits=len(self.actions), regressions=result['metrics'].get('store_regressions', 0),
                    kept=result['metrics'].get('offers_kept', 0),
                    kept_ended=dict((k[len('kept_ended_'):], v) for k, v in result['metrics'].items()
                                    if k.startswith('kept_ended_')))


def steady(seed, variant, n, T, rate, horizon, hold, prefetch):
    s = Page(seed, variant, n, T, rate, horizon, hold, prefetch)
    return s.summary(s.run(max_steps=10 ** 7))


def first_fill(seed, variant, n, T, rate, hold, prefetch, max_processings):
    s = Page(seed, variant, n, T, rate, horizon=10 ** 9, hold=hold, prefetch=prefetch, first_fill=True)
    # first fill: the t=1 change, then Poisson edits drawn lazily over the run
    edits = random.Random(seed * 7919 + n)
    t_end = (max_processings + 2) * (T + 4)
    for uid in s.docs:
        t = 1.0
        while True:
            t += edits.expovariate(rate)
            if t > t_end:
                break
            s.at(int(math.ceil(t)), 'action', 'source_update', [uid])
    return s.run_first_fill(max_processings)


if __name__ == '__main__':
    for v in ('P', 'K'):
        out = steady(0, v, 4, 60, 1 / 120, 120 * 20, 60, True)
        print(v, {k: out[k] for k in ('verdict', 'violations', 'processings', 'landed', 'predicted_discards',
                                       'tokens_per_processing', 'kept', 'kept_ended', 'regressions')})
