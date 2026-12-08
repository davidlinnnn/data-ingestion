#!/usr/bin/env python3
"""Round 4 (#478): the kept-alive rule as a variant of round 3's model. PROTOTYPE.

Round 3's `model.py` is imported and not edited: `Kept` subclasses its `Sim`.
With variant `P`, `Kept` takes the same transitions as round 3's `Sim` (the
batch runner checks that the raw records are byte-identical). Variant `K` adds
the rule of the #478 design page, §1:

- the decision is made at the raise (`bump`), on the Source Revision, not on
  the class: an unconfirmed offer that is not past its due time is kept when
  the old and the new target are revisions of the same record (same Document,
  same Resource) and the new one's Source Revision is later;
- the kept offer keeps its own `seq` and revision and gets a hold end, the time
  of the first such raise plus `HOLD` (the design page's `wait_s`); "still
  working" moves its due time out but not past the hold end, and does not store
  the stage for the newer target;
- at `confirm`, a token whose `seq` is below the record's gets a go only when
  its epoch is current, its offer is the record's live offer (same lease, the
  offer's own `seq`, state offered, before its due time and its hold end), the
  target computed now is a revision, and no other write is in its window;
- the newer target is offered only after the kept offer ends: its `done`
  (acknowledgement), `failed`, silence, the hold end, or the end of its write
  window. A kept offer's end is not counted against the newer target (no
  backoff, no failure in a row).

Every other raise ends the offer as round 3 does. The controls:

- `K-late`: a token whose offer was ever kept may still be let through after
  that offer ended, so after the newer revision was offered or landed. L2 must
  fail.
- `K-nohold`: no hold end.
- `K-delete`: a raise to "nothing" (deletion, withdrawal, block, profile drop,
  rebind away) also keeps the offer, and the kept token is let through whatever
  the target is now.
- `K-anyrev`: not a control but a probe: every raise from a revision to a
  revision keeps the offer (a refresh and the model's rollback too), to see
  whether the Source Revision test carries any of the safety.
"""
import sys
sys.dont_write_bytecode = True
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'round3-platform-ack'))
from model import Sim, ACK_WAIT, WRITE_WINDOW   # noqa: E402

RULES = ['K', 'K-late', 'K-nohold', 'K-delete', 'K-anyrev']


class Kept(Sim):
    """`variant` is a rule (`K`, a control), a round-3 variant (`P`, `N-window`, ...: no
    rule), or both as `rule/round-3 variant` (`K/N-window`)."""
    HOLD = ACK_WAIT     # the design page's hold: `wait_s`

    def __init__(self, seed=0, variant='K', *args, **kwargs):
        rule, base = variant.split('/') if '/' in variant else (
            (variant, 'P') if variant.startswith('K') else (None, variant))
        assert rule is None or rule in RULES, variant
        self.kv, self.label = rule, variant
        self.sr = {}            # revision -> its Source Revision
        self.kept_leases = set()
        self.landed = {}        # (record, epoch) -> highest seq whose write landed
        super().__init__(seed, base, *args, **kwargs)
        for d in self.docs.values():
            self.sr[d['revision']] = d['source_revision']

    @property
    def rule(self):
        return self.kv is not None

    def run(self, *args, **kwargs):
        result = super().run(*args, **kwargs)
        result['variant'] = self.label
        return result

    def action(self, kind, args):
        """The Source Revision of a new revision: a Source's update is a later one; a refresh
        keeps the Source Revision of the revision it replaces. The model's `rollback` returns
        to an earlier revision, whose Source Revision is already known."""
        if kind in ('source_update', 'method_refresh'):
            d = self.docs[args[0]]
            self.sr[self.next_revision + 1] = (d['source_revision'] + 1 if kind == 'source_update'
                                               else self.sr[d['revision']])
        super().action(kind, args)

    def deliver(self, p, offers):
        for tok in offers:      # the offer's own seq and revision, as the token carries them
            lease = self.keys[tok['key']]['lease']
            lease['seq'], lease['rev'] = tok['seq'], tok['rev']
        super().deliver(p, offers)

    # ---- the raise ------------------------------------------------------------
    def keeps(self, rec, old, target):
        lease = rec['lease']
        if not self.rule or lease is None or lease['state'] != 'offered' or lease['deadline'] <= self.time:
            return False        # an offer already past its due time at the raise is not kept
        if self.kv == 'K-delete' and target is None:
            return True
        if self.kv == 'K-anyrev':     # any revision to revision raise: a refresh, a rollback too
            return old is not None and target is not None
        return old is not None and target is not None and self.sr[target] > self.sr[old]

    def bump(self, key, rec, target, cls):
        lease = rec['lease']
        keep = self.keeps(rec, rec['target'], target)
        if keep:
            rec['lease'] = None     # Sim.bump would end it
        super().bump(key, rec, target, cls)
        if not keep:
            return
        rec['lease'] = lease
        self.metrics['offers_kept'] += 1
        self.kept_leases.add(lease['id'])
        if not lease.get('kept'):
            lease['kept'] = True
            lease['hold_end'] = None if self.kv == 'K-nohold' else self.time + self.HOLD
            if lease['hold_end'] is not None:
                lease['deadline'] = min(lease['deadline'], lease['hold_end'])
                self.at(lease['hold_end'], 'expire', key, lease['id'])
        self.log('KEEP offer %s lease=%d seq=%d rev=%s hold_end=%s' %
                 (key, lease['id'], lease['seq'], lease['rev'], lease['hold_end']))

    # ---- the kept offer's life ------------------------------------------------
    def kept_lease(self, tok):
        rec = self.keys.get(tok['key'])
        lease = rec and rec['lease']
        return lease if lease is not None and lease['id'] == tok['lease'] and lease.get('kept') else None

    def live_kept(self, lease):
        return (lease['state'] == 'offered' and self.time < lease['deadline']
                and (lease['hold_end'] is None or self.time < lease['hold_end']))

    def extend(self, tok, cepoch, progress=None):
        lease = self.kept_lease(tok)
        if lease is None:
            return super().extend(tok, cepoch, progress)
        P = self.projs[tok['p']]
        if cepoch != P['cepoch'] or self.time < P['lost_until'] or not self.live_kept(lease):
            return
        end = self.time + ACK_WAIT
        if lease['hold_end'] is not None:
            end = min(end, lease['hold_end'])
        lease['deadline'] = end     # not past the hold end; the stage is not the newer target's
        self.at(end, 'expire', tok['key'], tok['lease'])
        self.metrics['extends'] += 1
        self.metrics['extends_kept'] += 1

    def expire(self, key, lease_id):
        rec = self.keys[key]
        lease = rec['lease']
        if lease is None or lease['id'] != lease_id or not lease.get('kept'):
            return super().expire(key, lease_id)
        if lease['state'] == 'offered':
            if lease['hold_end'] is not None and lease['hold_end'] <= self.time:
                how = 'hold'
            elif lease['deadline'] <= self.time:
                how = 'silence'
            else:
                return
        elif lease['deadline'] <= self.time:
            how = 'window'
        else:
            return
        self.metrics['kept_ended_' + how] += 1
        self.log('kept offer ends (%s) %s lease=%d' % (how, key, lease_id))
        self.close(key, rec, False)     # not counted against the newer target

    def receive(self, env):
        tok = env['tok']
        if (env['kind'] == 'failed' and self.live(tok['p']) and tok['epoch'] == self.projs[tok['p']]['epoch']
                and self.kept_lease(tok) is not None):
            rec = self.keys[tok['key']]
            rec['failed_seq'] = tok['seq']      # R1's error; the row of the newer target reads seq
            self.metrics['failed_reports'] += 1
            self.metrics['kept_ended_failed'] += 1
            self.log('report failed of a kept offer %s seq=%d' % (tok['key'], tok['seq']))
            self.close(tok['key'], rec, False)
            return
        if env['kind'] == 'ack' and self.kept_lease(tok) is not None:
            self.metrics['kept_ended_ack'] += 1
        super().receive(env)

    def confirm(self, tok):
        rec = self.keys[tok['key']]
        P = self.projs[tok['p']]
        if not self.rule or tok['seq'] >= rec['seq'] or tok['epoch'] != P['epoch']:
            return super().confirm(tok)
        lease = rec['lease']
        own = self.kept_lease(tok)
        if own is not None and rec['acked'] is not None and rec['acked'][0] == tok['seq']:
            # not in the design page's list: the kept offer's seq is acknowledged already
            self.metrics['confirm_done'] += 1
            self.metrics['confirm_done_kept'] += 1
            self.log('confirm %s seq=%d -> done (kept offer acknowledged); the offer ends' % (tok['key'], tok['seq']))
            self.close(tok['key'], rec, False)
            return 'done'
        if self.kv == 'K-late':    # control: once kept, a token may write later
            live = tok['lease'] in self.kept_leases
        else:
            live = own is not None and own['seq'] == tok['seq'] and self.live_kept(own)
        target_ok = rec['target'] is not None or self.kv == 'K-delete'
        busy = lease is not None and lease['state'] == 'writing' and lease['id'] != tok['lease']
        if not (live and target_ok) or busy:
            return super().confirm(tok)     # stale, as round 3 answers a raised seq
        if own is not None or lease is None:
            rec['lease'] = dict(id=tok['lease'], worker=tok['worker'], state='writing', kept=True,
                                seq=tok['seq'], rev=tok['rev'], hold_end=None,
                                deadline=self.time + WRITE_WINDOW)
            self.at(self.time + WRITE_WINDOW, 'expire', tok['key'], tok['lease'])
        rec['confirmed'] = (tok['seq'], tok['action'])
        self.metrics['confirm_go'] += 1
        self.metrics['confirm_go_kept'] += 1
        if own is None:
            self.metrics['confirm_go_after_offer_ended'] += 1
        self.log('confirm %s seq=%d (record seq=%d) %s -> go (kept offer)' %
                 (tok['key'], tok['seq'], rec['seq'], tok['action']))
        return 'go'

    def land(self, run, go, confirmed_at, failed):
        """Round 3's landing, plus one measurement: a token's write that lands after a write of a
        later seq of the same record landed (same epoch). The store then goes back a revision:
        the hazard of #478, which L2 sees only if nothing rewrites the record before quiescence."""
        commits = self.metrics['commits']
        super().land(run, go, confirmed_at, failed)
        if self.metrics['commits'] == commits:
            return
        for tok in go:
            mark = (tok['key'], tok['epoch'])
            if tok['seq'] < self.landed.get(mark, 0):
                self.metrics['store_regressions'] += 1
                self.log('REGRESSION %s seq=%d %s rev=%s lands after seq=%d' %
                         (tok['key'], tok['seq'], tok['action'], tok['rev'], self.landed[mark]))
            self.landed[mark] = max(tok['seq'], self.landed.get(mark, 0))

    def rewind_platform(self, p, saved, declared):
        self.landed = {}    # sequence numbers go back with the records
        super().rewind_platform(p, saved, declared)
