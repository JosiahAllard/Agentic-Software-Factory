"""Holds an older plugin wrote with no end (docs/backlog.md "block --until"): the hub's
unblock-conditions job binds an owner hold to its open hub asks (plan_hold.plan_bind) or lapses
a hold due (plan_hold.plan_lapse, which checks the record again as it is now), both its own
writes under Session: hub-condition; `next` shows a lapsed record while it is open
(offer.lapsed_lines) and names each held record priced work waits on (offer.root_lines)."""
import unittest

from kitlib.backlog import conditions as condmod
from kitlib.backlog import offer as omod
from kitlib.backlog import plan_hold
from kitlib.backlog.errors import Refusal

from tests.backlog.helpers import StoreCase, priced, rec
from tests.backlog.test_offer import snap

FROM = '2026-10-01'                         # legacy_from in these tests: lapses on 10-08
DUE = '2026-10-08'
LATER = 'date:2099-01-01 reached'           # an end the hub never reaches in a test
NOTE = 'Blocked on deliberate (2026-09-20): R-9234: until the rework'
DELIBERATE = dict(state='blocked', blocked_on='deliberate', body=NOTE)


class HubCase(StoreCase):
    remote = False

    def hub(self, today=DUE):
        self.ctx.offer_session = plan_hold.HUB_CONDITION
        self.ctx.today = today

    def lapse(self, rid, member, since='2026-09-20', who='kit-a1'):
        return self.verb('lapse', rid, member, since, who, legacy_from=FROM)


class Lapse(HubCase):

    def test_only_the_hub_binds_or_lapses(self):
        self.seed(priced('FOO', **DELIBERATE),
                  priced('BAR', state='blocked', blocked_on='owner', owner_ask='Q-101: which?'))
        self.ctx.today = DUE
        tip = self.remote_tip()
        for name, args in (('lapse', ('FOO', 'deliberate')),
                           ('bind', ('BAR', ['question:Q-101 answered'], 'r'))):
            with self.assertRaises(Refusal) as cm:
                self.verb(name, *args)
            self.assertIn("is the Action Hub's own write (Session: hub-condition", str(cm.exception))
        self.assertEqual(self.remote_tip(), tip)

    def test_a_hold_lapses_on_its_day_and_not_before(self):
        self.seed(priced('FOO', **DELIBERATE))
        self.hub(today='2026-10-07')
        change = self.lapse('FOO', 'deliberate')
        self.assertEqual(change.writes, {})
        self.assertIn('lapses on %s' % DUE, change.lines[0])
        self.assertEqual(self.get('FOO').get('state'), 'blocked')
        self.hub()
        self.lapse('FOO', 'deliberate')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('blocked_on')), ('open', ['-']))
        self.assertIn('Lapsed (%s): deliberate hold set 2026-09-20 by kit-a1: R-9234: until the '
                      'rework; it had no checkable end' % DUE, r.body)

    def test_a_lapse_planned_from_an_older_read_writes_nothing(self):
        # the hub judged the hold due on its read; the record gained an end before the write
        self.seed(priced('FOO', **DELIBERATE))
        old = self.get('FOO')
        got = condmod.legacy_end(old, DUE, lambda _m: ('2026-09-20', 'kit-a1'),
                                 lambda _i: None, legacy_from=FROM)
        self.assertEqual(got.lapses, [('deliberate', '2026-09-20', 'kit-a1')])
        self.verb('block', 'FOO', ['condition'], until=LATER)
        self.verb('unblock', 'FOO', on='deliberate', reason='it has an end now')
        self.hub()
        tip = self.remote_tip()
        change = self.lapse('FOO', 'deliberate')
        self.assertEqual(change.writes, {})
        self.assertIn('has an end now, or is gone', change.lines[0])
        self.assertEqual(self.remote_tip(), tip)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('blocked_on')), ('blocked', ['condition']))

    def test_a_member_that_gained_an_end_does_not_lapse(self):
        self.seed(priced('FOO', state='blocked', blocked_on='live-client',
                         body='Blocked on live-client (2026-09-20): a live run first'))
        self.verb('block', 'FOO', ['live-client'], until='todo:T-7 done')
        self.hub()
        self.assertEqual(self.lapse('FOO', 'live-client').writes, {})
        self.assertEqual(self.get('FOO').all('until'), ['live-client todo:T-7 done'])

    def test_a_park_with_no_question_lapses_open(self):
        self.seed(priced('FOO', state='parked', parked_at='2026-09-20'))
        self.hub()
        self.lapse('FOO', condmod.PARKED, since=None, who=None)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.has('parked_at')), ('open', False))
        self.assertIn('Lapsed (%s): parked hold set 2026-09-20 by -: parked with no question'
                      % DUE, r.body)

    def test_a_lapsed_record_is_offered_and_shown_until_it_is_held_again(self):
        self.seed(priced('FOO', **DELIBERATE))
        self.hub()
        self.lapse('FOO', 'deliberate')
        s = self.store.load()
        ranks = omod.ranked(s)
        self.assertIn('FOO', ranks)
        lines = omod.lapsed_lines(s, None, ranks)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('LAPSED FOO rank %s: Lapsed (%s): deliberate hold'
                                            % (ranks['FOO'], DUE)), lines[0])
        self.assertTrue(lines[0].endswith('; re-block it with an end or work it'))
        self.assertEqual(omod.lapsed_lines(s, 'other', ranks), [])       # another session's
        self.ctx.offer_session = None
        self.verb('block', 'FOO', ['condition'], until=LATER)
        self.assertEqual(omod.lapsed_lines(self.store.load(), None, {}), [])


class Bind(HubCase):

    def test_an_owner_hold_is_bound_once_and_then_ends_on_its_ask(self):
        self.seed(priced('FOO', state='blocked', blocked_on='owner', owner_ask='Q-101: which?'))
        self.hub()
        change = self.verb('bind', 'FOO', ['question:Q-101 answered'], 'its open ask')
        self.assertEqual(change.lines, ['BOUND FOO on owner until question:Q-101 answered'])
        r = self.get('FOO')
        self.assertEqual(r.all('until'), ['owner question:Q-101 answered'])
        self.assertIn('Bound (%s): owner hold until question:Q-101 answered; its open ask' % DUE,
                      r.body)
        self.assertTrue(condmod.has_end(r, 'owner'))
        tip = self.remote_tip()
        again = self.verb('bind', 'FOO', ['question:Q-101 answered'], 'its open ask')
        self.assertEqual((again.writes, self.remote_tip()), ({}, tip))

    def test_bind_refuses_a_record_not_held_on_the_owner_and_a_cond_not_an_owner_event(self):
        self.seed(priced('FOO', **DELIBERATE),
                  priced('BAR', state='blocked', blocked_on='owner', owner_ask='Q-101: which?'))
        self.hub()
        with self.assertRaises(Refusal) as cm:
            self.verb('bind', 'FOO', ['question:Q-101 answered'], 'r')
        self.assertIn('is not held on the owner', str(cm.exception))
        with self.assertRaises(Refusal) as cm:
            self.verb('bind', 'BAR', [LATER], 'r')
        self.assertIn('is not an owner event', str(cm.exception))


class RootHolds(unittest.TestCase):

    def test_a_held_record_priced_work_waits_on_is_named_with_its_end(self):
        s = snap(priced('TOP', priority='1', state='blocked', blocked_on='item:MID'),
                 priced('MID', priority='3', state='blocked', blocked_on='condition',
                        until='condition %s' % LATER),
                 priced('PRK', priority='4', state='parked', q='Q-5', parked_at='2026-10-01'),
                 priced('LOW', priority='2', state='blocked', blocked_on='item:PRK'),
                 rec('FREE'))
        self.assertEqual(omod.root_lines(s), [
            'ROOT HOLD MID on condition until condition %s blocks best p1: TOP (1 record)' % LATER,
            'ROOT HOLD PRK on parked on Q-5 blocks best p2: LOW (1 record)'])
        self.assertEqual(omod.root_lines(s, top=1)[1:], [])


if __name__ == '__main__':
    unittest.main()
