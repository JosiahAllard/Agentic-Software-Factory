"""The partition, the rank order and the offer (Partition, Rank and NextOffer cases,
`requires:` among them), on snapshots built in memory."""
import unittest
from unittest import mock

from kitlib.git import cmd
from kitlib.host import registry
from kitlib.backlog import check
from kitlib.backlog import offer as omod
from kitlib.backlog import opener
from kitlib.backlog import plan as pmod
from kitlib.backlog import plan_narrow
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_read, store_ref
from kitlib.backlog import unblocks
from kitlib.backlog import views

from tests.backlog import ownertree, test_cli
from tests.backlog.helpers import TODAY, StoreCase, priced, rec, record_text
from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree


def snap(*records, rules=None):
    texts = {}
    for r in records:
        texts.update(r)
    rules = rules or rmod.Rules('upper', ('L0', 'L1'))
    parsed = [rmod.parse('backlog/%s.md' % stem, text, stem) for stem, text in texts.items()]
    return store_read.Snapshot(parsed, 'a' * 40, 'test', rules)


def offer_ids(s, holding=(), **kw):
    (offers, passed), refusals, _ranks = omod.next_offer(s, list(holding), **kw)
    assert not refusals, refusals
    return [o.rec.id for o in offers], {p.rec.id: p.why for p in passed}


class Partition(unittest.TestCase):

    def test_every_record_lands_in_exactly_one_bucket(self):
        s = snap(priced('AAA'), rec('BBB'), rec('CCC', state='blocked', blocked_on='live-client'),
                 rec('DDD', state='parked'),
                 priced('FFF', state='pulled', pulled_at='2026-10-01', pulled_by='b'),
                 rec('GGG', state='weird'), {'HHH': 'not a record\n'})
        b = omod.Banner(s)
        got = {k: [r.stem for r in v] for k, v in b.buckets.items() if v}
        self.assertEqual(got, {omod.PULLABLE: ['AAA'], omod.UNPRIORITISED_OPEN: ['BBB'],
                               omod.HELD: ['CCC'], omod.PARKED: ['DDD'],
                               omod.IN_FLIGHT: ['FFF'],
                               omod.UNCLASSIFIED: ['GGG'], omod.NOT_READ: ['HHH']})
        line = b.lines()[0]
        self.assertIn('7 records', line)
        self.assertIn('1 pullable', line)
        self.assertIn('1 parked', line)

    def test_held_groups_count_each_record_once(self):
        s = snap(rec('AAA', state='blocked', blocked_on=['owner', 'live-client'], owner_ask='q?'),
                 rec('BBB', state='blocked', blocked_on='live-client'))
        groups, multi = omod.Banner(s).held_groups()
        self.assertEqual(sum(n for _, n in groups), 2)
        self.assertEqual(multi, 1)

    def test_the_queue_warning(self):
        self.assertIn('QUEUE DEPTH: 1 pullable', omod.Banner(snap(priced('AAA'))).queue_warning())
        many = [priced('R%02d' % i, priority='1' if i < 3 else '4') for i in range(10)]
        self.assertIsNone(omod.Banner(snap(*many)).queue_warning())


class Rank(unittest.TestCase):

    def test_preempt_then_pin_then_priority_then_effort_then_id(self):
        s = snap(priced('AAA', priority='3'), priced('BBB', priority='1', effort='l'),
                 priced('CCC', priority='1', effort='s'), priced('DDD', priority='5', pin='1'),
                 priced('EEE', priority='5', preempt='because reasons', preempt_by='b',
                        preempt_at='2026-10-01'),
                 priced('FFF', priority='1', effort='s'))
        ranks = omod.ranked(s)
        self.assertEqual(sorted(ranks, key=ranks.get), ['EEE', 'DDD', 'CCC', 'FFF', 'BBB', 'AAA'])

    def test_unpriced_records_have_no_rank(self):
        s = snap(rec('AAA'), priced('BBB'))
        self.assertEqual(omod.ranked(s), {'BBB': 1})
        self.assertEqual(omod.rank_label(s.get('AAA'), omod.ranked(s)), '-')


def held_on(rid, *on, **over):
    """A held record blocked on each `item:` id of `on`."""
    return priced(rid, state='blocked', blocked_on=['item:%s' % o for o in on], **over)


class BlockerRank(unittest.TestCase):
    """The rank inherits the best price of the work a record holds (unblocks.py)."""

    def test_a_p4_blocking_a_p1_ranks_with_the_p1s(self):
        s = snap(priced('LOW', priority='4'), held_on('TOP', 'LOW', priority='1'),
                 priced('ONE', priority='1', effort='s'), priced('TWO', priority='2'))
        ranks = omod.ranked(s)
        self.assertLess(ranks['LOW'], ranks['TWO'])
        self.assertLess(ranks['ONE'], ranks['TWO'])

    def test_more_transitive_dependents_rank_first_in_a_band(self):
        # AAA holds one p2; ZZZ holds a p3 that holds a p2: ZZZ unblocks two, through the chain.
        s = snap(priced('AAA', priority='3'), held_on('A1', 'AAA', priority='2'),
                 priced('ZZZ', priority='3'), held_on('Z1', 'ZZZ', priority='3'),
                 held_on('Z2', 'Z1', priority='2'))
        u = unblocks.Unblocks(s)
        self.assertEqual((u.count['AAA'], u.count['ZZZ']), (1, 2))
        ranks = omod.ranked(s)
        self.assertLess(ranks['ZZZ'], ranks['AAA'])

    def test_the_tie_rules_give_this_exact_order(self):
        s = snap(
            # (a) R holds two p2s: best names the lower id.
            priced('R', priority='5'), held_on('A1', 'R'), held_on('A2', 'R'),
            # (b) X and Y: both effective p2 holding one record; own p2 beats effort `s`.
            priced('X', priority='3', effort='s'), held_on('X1', 'X'),
            priced('Y', priority='2', effort='l'), held_on('Y1', 'Y'),
            # (c) LOW (p4 holding a p1) above ONE (p1 holding nothing).
            priced('LOW', priority='4'), held_on('TOP', 'LOW', priority='1'),
            priced('ONE', priority='1'))
        self.assertEqual(unblocks.Unblocks(s).best['R'], (2, 'A1'))
        self.assertEqual(omod.ranked(s), {'LOW': 1, 'ONE': 2, 'TOP': 3, 'R': 4, 'Y': 5, 'X': 6,
                                          'A1': 7, 'A2': 8, 'X1': 9, 'Y1': 10})

    def test_a_pin_outranks_an_inherited_priority(self):
        s = snap(priced('LOW', priority='4'), held_on('TOP', 'LOW', priority='1'),
                 priced('PIN', priority='5', pin='1'))
        ranks = omod.ranked(s)
        self.assertLess(ranks['PIN'], ranks['LOW'])

    def test_a_cycle_terminates_and_is_reported(self):
        s = snap(held_on('AAA', 'BBB', priority='3'), held_on('BBB', 'AAA', priority='1'))
        u = unblocks.Unblocks(s)
        self.assertEqual((u.count['AAA'], u.count['BBB']), (1, 1))
        self.assertEqual(u.best['AAA'], (1, 'BBB'))
        self.assertEqual(u.cycle_line(),
                         'CYCLE: item: blockers AAA -> BBB -> AAA; nothing in it can be pulled '
                         '(check fails on it)')
        self.assertIsNone(unblocks.Unblocks(snap(priced('AAA'))).cycle_line())

    def test_why_names_the_count_and_the_inherited_source(self):
        s = snap(priced('LOW', priority='4'), held_on('TOP', 'LOW', priority='1'),
                 rec('UNP', state='blocked', blocked_on='item:LONE'), priced('LONE'))
        u = unblocks.Unblocks(s)
        self.assertEqual(u.why(s.get('LOW')), 'unblocks 1, best p1: TOP')
        self.assertEqual(u.why(s.get('LONE')), 'unblocks 1')
        self.assertIsNone(u.why(s.get('TOP')))

    def test_an_unpriced_blocker_is_offered_at_the_best_price_it_holds_up(self):
        # a blocker no one priced is never left unworked: it takes its dependents' best
        s = snap(rec('UNP'), held_on('TOP', 'UNP', priority='1'), priced('MID', priority='2'),
                 rec('LONE'))
        u = unblocks.Unblocks(s)
        self.assertEqual((u.effective(s.get('UNP')), u.best['UNP']), (1, (1, 'TOP')))
        self.assertIsNone(u.effective(s.get('LONE')))       # holds nothing up: no rank
        ranks = omod.ranked(s)
        self.assertLess(ranks['UNP'], ranks['MID'])
        self.assertNotIn('LONE', ranks)
        self.assertEqual(omod.inherited(s.get('UNP'), u), (1, 'TOP'))
        self.assertIsNone(omod.inherited(s.get('MID'), u))
        self.assertEqual(omod.rank_label(s.get('UNP'), ranks), str(ranks['UNP']))
        self.assertEqual(offer_ids(s)[0], ['UNP', 'MID'])
        self.assertEqual(views.offer_why(s.get('UNP'), u),
                         'unpriced; offered at p1 inherited from TOP (unblocks 1)')

    def test_a_pull_of_an_unpriced_record_is_in_order_only_when_it_holds_up_priced_work(self):
        pulled = dict(state='pulled', pulled_at='2026-10-01', pulled_by='b')
        ok = snap(rec('UNP', **pulled), held_on('TOP', 'UNP', priority='1'))
        self.assertEqual(check.check_pull_records(ok).findings, [])
        bad = snap(rec('UNP', **pulled))
        found = check.check_pull_records(bad).findings
        self.assertEqual(len(found), 1)
        self.assertIn('on an unpriced item (`priority: -`) that blocks no priced work',
                      found[0].message)


class NextOffer(unittest.TestCase):

    def test_the_offer_is_rank_order_up_to_the_cap(self):
        s = snap(*[priced('R%d' % i, priority=str(1 + i % 5)) for i in range(8)])
        ids, passed = offer_ids(s, cap=3)
        self.assertEqual(ids, ['R0', 'R5', 'R1'])
        self.assertEqual(set(passed), {'R2', 'R3', 'R4', 'R6', 'R7'})
        self.assertTrue(all('cap' in why for why in passed.values()))

    def test_only_pullable_records_are_offered(self):
        s = snap(priced('AAA'), rec('BBB'), rec('CCC', state='parked', priority='1',
                                                 priority_by='agent'),
                 priced('DDD', state='blocked', blocked_on='live-client'))
        self.assertEqual(offer_ids(s)[0], ['AAA'])

    def test_a_live_pull_occupies_its_scope(self):
        s = snap(priced('AAA', scope='link/**'), priced('BBB', scope='worker/**'),
                 priced('HOLD', state='pulled', pulled_at='2026-10-01', pulled_by='b',
                        scope='link/src/X.java'))
        ids, passed = offer_ids(s, holding=[s.get('HOLD')])
        self.assertEqual(ids, ['BBB'])
        self.assertIn('collides', passed['AAA'])

    def test_offers_do_not_collide_with_each_other(self):
        s = snap(priced('AAA', priority='1', scope='link/**'),
                 priced('BBB', priority='2', scope='link/x/**'),
                 priced('CCC', priority='3', scope='worker/**'))
        ids, passed = offer_ids(s)
        self.assertEqual(ids, ['AAA', 'CCC'])
        self.assertIn('collides', passed['BBB'])

    def test_an_undecidable_scope_is_a_collision_never_a_clearance(self):
        s = snap(priced('AAA', scope='*.java'), priced('BBB', scope='worker/**'))
        ids, passed = offer_ids(s)
        self.assertEqual(ids, ['BBB'])
        self.assertIn('undecidable', passed['AAA'])

    def test_an_undecidable_live_pull_refuses_the_offer(self):
        s = snap(priced('HOLD', state='pulled', pulled_at='2026-10-01', pulled_by='b',
                        scope='*.java'), priced('AAA'))
        result, refusals, _ = omod.next_offer(s, [s.get('HOLD')])
        self.assertIsNone(result)
        self.assertTrue(refusals)

    def test_session_filter_and_another_sessions_scope(self):
        s = snap(priced('AAA', priority='1', scope='link/**', session='gamma'),
                 priced('BBB', priority='2', scope='link/x/**', session='kit'),
                 priced('CCC', priority='3', scope='worker/**', session='kit'))
        ids, passed = offer_ids(s, session='kit')
        self.assertEqual(ids, ['CCC'])
        self.assertIn('AAA', passed['BBB'])
        self.assertNotIn('AAA', passed)
        self.assertIn('session `gamma`', omod.not_offered_why(s.get('AAA'), [], 'kit'))

    def test_a_seed_goes_first_and_takes_its_scope(self):
        s = snap(priced('AAA', priority='1', scope='link/**'),
                 priced('BBB', priority='5', scope='link/x/**'))
        (offers, _), _, _ = omod.next_offer(s, [], seeds=['BBB'])
        self.assertEqual([(o.rec.id, o.seeded) for o in offers], [('BBB', True)])

    def test_a_seed_that_collides_with_a_live_pull_is_passed_over(self):
        s = snap(priced('BBB', priority='5', scope='link/x/**'),
                 priced('HOLD', state='pulled', pulled_at='2026-10-01', pulled_by='b',
                        scope='link/**'))
        (offers, passed), _, _ = omod.next_offer(s, [s.get('HOLD')], seeds=['BBB'])
        self.assertEqual([o.rec.id for o in offers], [])
        self.assertIn('already taken by HOLD', {p.rec.id: p.why for p in passed}['BBB'])

    def test_an_unmet_requires_is_passed_over(self):
        s = snap(priced('AAA', priority='1', requires='item:BBB'), priced('BBB', priority='2'))
        ids, passed = offer_ids(s, unmet=lambda r: [('item:BBB', 'open')] if r.id == 'AAA' else [])
        self.assertEqual(ids, ['BBB'])
        self.assertIn('requires item:BBB', passed['AAA'])

    def test_why_a_record_is_not_offered(self):
        s = snap(rec('AAA', state='parked'), rec('BBB'),
                 rec('CCC', state='blocked', blocked_on='live-client'))
        self.assertEqual(omod.not_offered_why(s.get('AAA'), []), 'it is parked')
        self.assertIn('unprioritised', omod.not_offered_why(s.get('BBB'), []))
        self.assertIn('live-client', omod.not_offered_why(s.get('CCC'), []))


class Requires(unittest.TestCase):

    def test_item_met_only_when_closed_in_history(self):
        s = snap(priced('AAA', requires=['item:BBB', 'item:CCC', 'item:DDD', 'just a note']),
                 priced('BBB'))
        hist = {'CCC': 'abc1234 closes CCC: done and dusted', 'DDD': 'abc1234 retires DDD: no'}.get
        got = omod.unmet_requires(s.get('AAA'), s, hist, '.', 'main')
        self.assertEqual([m for m, _ in got], ['item:BBB', 'item:DDD'])


class RequiresCommitCodeMain(StoreCase):
    """`requires: commit:H` is tested against the code main, not the store's own branch."""
    remote = False

    def test_commit_is_met_on_the_code_main_when_the_store_branch_differs(self):
        self.repo.write('a.txt', 'a\n')
        on_main = self.repo.commit('on the code main', 'a.txt')
        self.repo.git('checkout', '-q', '-b', 'side')
        self.repo.write('b.txt', 'b\n')
        off_main = self.repo.commit('only on a side branch', 'b.txt')
        self.repo.git('checkout', '-q', 'main')
        self.repo.git('branch', 'datastore', 'main')
        ctx = pmod.Context(self.store, self.repo.root, main_branch='datastore', code_main='main')
        # the store's own branch holds neither commit's history: it is an unrelated root
        self.repo.git('checkout', '-q', '--orphan', 'orphanstore')
        self.repo.git('rm', '-rfq', '.')
        self.repo.git('commit', '-q', '--allow-empty', '-m', 'store root')
        self.repo.git('branch', '-f', 'datastore', 'orphanstore')
        self.repo.git('checkout', '-q', 'main')
        s = snap(priced('EX-A', requires=['commit:%s' % on_main]),
                 priced('EX-B', requires=['commit:%s' % off_main]))
        unmet = ctx.unmet(s)
        self.assertEqual(unmet(s.get('EX-A')), [])
        self.assertEqual([m for m, _ in unmet(s.get('EX-B'))], ['commit:%s' % off_main])


class CollisionHolder(unittest.TestCase):
    """A collision names who holds the scope; a pulled record's narrowed `scope:` lines are what
    it holds."""

    def hold(self, scope):
        return priced('HOLD', state='pulled', pulled_at='2026-10-01', pulled_by='kit/holder',
                      scope=scope)

    def test_a_collision_with_a_live_pull_names_the_holder_and_its_branch(self):
        s = snap(priced('AAA', scope='kitlib/backlog/**'), self.hold('kitlib/backlog/offer.py'))
        _ids, passed = offer_ids(s, holding=[s.get('HOLD')])
        self.assertEqual(passed['AAA'], 'scope kitlib/backlog/** collides with '
                         'kitlib/backlog/offer.py already taken by HOLD (in flight on kit/holder)')

    def test_a_narrowed_live_pull_clears_a_disjoint_record(self):
        wide = snap(priced('AAA', scope='kitlib/backlog/scope.py'), self.hold('kitlib/backlog/**'))
        ids, passed = offer_ids(wide, holding=[wide.get('HOLD')])
        self.assertEqual(ids, [])
        self.assertIn('already taken by HOLD (in flight on kit/holder)', passed['AAA'])
        narrowed = snap(priced('AAA', scope='kitlib/backlog/scope.py'),
                        self.hold('kitlib/backlog/offer.py'))
        ids, passed = offer_ids(narrowed, holding=[narrowed.get('HOLD')])
        self.assertEqual(ids, ['AAA'])
        self.assertNotIn('AAA', passed)

    def test_another_sessions_holder_is_still_named_by_session(self):
        s = snap(priced('AAA', priority='1', scope='binding/**', session='gamma'),
                 priced('BBB', priority='2', scope='binding/x/**', session='kit'))
        _ids, passed = offer_ids(s, session='kit')
        self.assertEqual(passed['BBB'], 'scope binding/x/** collides with binding/** already '
                         'taken by AAA (session gamma)')

    def test_a_record_offered_above_in_the_same_pass_is_named(self):
        s = snap(priced('AAA', priority='1', scope='binding/**'),
                 priced('BBB', priority='2', scope='binding/x/**'),
                 priced('CCC', priority='3', scope='worker/**'))
        ids, passed = offer_ids(s)
        self.assertEqual(ids, ['AAA', 'CCC'])
        self.assertEqual(passed['BBB'], 'scope binding/x/** collides with binding/** already '
                         'taken by AAA (offered above)')

    def test_a_seed_offered_first_is_named_as_offered_above(self):
        s = snap(priced('AAA', priority='1', scope='binding/**'),
                 priced('BBB', priority='5', scope='binding/x/**'))
        ids, passed = offer_ids(s, seeds=['BBB'])
        self.assertEqual(ids, ['BBB'])
        self.assertEqual(passed['AAA'], 'scope binding/** collides with binding/x/** already '
                         'taken by BBB (offered above)')

    def test_a_pull_with_no_branch_held_by_a_failed_probe_is_named_with_a_question_mark(self):
        from unittest import mock
        s = snap(priced('AAA', scope='kitlib/backlog/**'),
                 priced('HOLD', state='pulled', pulled_at='2026-10-01',
                        scope='kitlib/backlog/offer.py'))
        with mock.patch.object(omod, 'live_branches', return_value=(None, 'git failed')):
            holding, dead, why = omod.in_flight_split(s, '.', 'origin')
        self.assertEqual(([r.id for r in holding], dead, why), (['HOLD'], [], 'git failed'))
        _ids, passed = offer_ids(s, holding=holding)
        self.assertEqual(passed['AAA'], 'scope kitlib/backlog/** collides with '
                         'kitlib/backlog/offer.py already taken by HOLD (in flight on ?)')


class CollisionReserve(unittest.TestCase):
    """The collision reserve: a record passed over only on a live pull still reserves its
    scope; nothing passed over on that reserve, or for another reason, reserves (no cascade)."""

    def hold(self, scope='a/**'):
        return priced('P', priority='3', state='pulled', pulled_at='2026-10-01',
                      pulled_by='kit/p', scope=scope)

    def test_a_record_waiting_on_a_live_pull_reserves_its_scope_and_nothing_cascades(self):
        # H waits on P (a/x); L overlaps H (b/**) but not P; L2 overlaps only L (c/**).
        s = snap(self.hold('a/x'), priced('H', priority='1', scope=['a/**', 'b/**']),
                 priced('L', priority='2', scope=['b/y', 'c/**']),
                 priced('L2', priority='3', scope='c/z'))
        ids, passed = offer_ids(s, holding=[s.get('P')])
        self.assertEqual(ids, ['L2'])
        self.assertEqual(passed['H'], 'scope a/** collides with a/x already taken by P '
                         '(in flight on kit/p); p1 waits on p3 pull P on kit/p (lands first)')
        self.assertEqual(passed['L'], 'scope b/y collides with b/** already taken by H '
                         '(waiting on P on kit/p)')
        self.assertNotIn('L2', passed)

    def test_the_waiting_holder_counts_in_no_blocker_line(self):
        s = snap(self.hold('a/x'), priced('H', priority='1', scope=['a/**', 'b/**']),
                 priced('L', priority='2', scope='b/y'))
        (_offers, passed), _r, _ranks = omod.next_offer(s, [s.get('P')])
        self.assertEqual(omod.blocker_summary(passed), ['blocks 1: kit/p (P)'])

    def test_an_unmet_requires_reserves_nothing(self):
        s = snap(self.hold('a/x'),
                 priced('H', priority='1', scope=['a/**', 'b/**'], requires='item:Z'),
                 priced('L', priority='2', scope='b/y'))
        ids, passed = offer_ids(s, holding=[s.get('P')],
                                unmet=lambda r: [('item:Z', 'open')] if r.id == 'H' else [])
        self.assertEqual(ids, ['L'])
        self.assertIn('already taken by P', passed['H'])

    def test_a_record_also_held_by_capacity_or_an_undeclared_resource_reserves_nothing(self):
        # H collides only with live P, but P holds the one gpu H uses: H could not start.
        p = priced('P', priority='3', state='pulled', pulled_at='2026-10-01',
                   pulled_by='kit/p', scope='a/x', uses='gpu')
        for uses in ('gpu', 'tpu'):                 # full, and not declared
            s = snap(p, priced('H', priority='1', scope=['a/**', 'b/**'], uses=uses),
                     priced('L', priority='2', scope='b/y'))
            ids, passed = offer_ids(s, holding=[s.get('P')], capacity={'gpu': 1})
            self.assertEqual(ids, ['L'], uses)
            self.assertIn('already taken by P', passed['H'])
            self.assertNotIn('waiting on', passed.get('L', ''))
        s = snap(p, priced('H', priority='1', scope=['a/**', 'b/**'], uses='gpu'),
                 priced('L', priority='2', scope='b/y'))
        ids, passed = offer_ids(s, holding=[s.get('P')], capacity={'gpu': 2})
        self.assertEqual(ids, [])                   # with room, H reserves its scope again
        self.assertIn('(waiting on P on kit/p)', passed['L'])

    def test_a_batch_pass_or_a_hold_reserves_nothing(self):
        s = snap(self.hold('a/x'),
                 priced('H', priority='1', scope=['a/**', 'b/**'], batch='kit/other'),
                 priced('B', priority='1', scope='b/**', state='blocked', blocked_on='owner',
                        owner_ask='q?'),
                 priced('L', priority='2', scope='b/y'))
        ids, passed = offer_ids(s, holding=[s.get('P')], branch='kit/mine')
        self.assertEqual(ids, ['L'])
        self.assertIn('held for the batch', passed['H'])

    def test_a_record_held_by_a_live_pull_and_one_offered_above_reserves_nothing(self):
        s = snap(self.hold('a/x'), priced('TOP', priority='1', scope='b/x'),
                 priced('H', priority='2', scope=['a/**', 'b/**']),
                 priced('L', priority='3', scope='b/y'))
        ids, passed = offer_ids(s, holding=[s.get('P')])
        self.assertEqual(ids, ['TOP', 'L'])
        self.assertIn('H', passed)


class WaitsMark(unittest.TestCase):
    """The waits mark: a record passed over on a live pull it outranks, in a strictly
    higher band or as a pre-emption, is marked `p<n> waits on p<m> pull X on B (lands first)`; a
    tie within a band is not. A notice only: the live pull keeps its scope."""

    def hold(self, priority='3', **over):
        return priced('P', priority=priority, state='pulled', pulled_at='2026-10-01',
                      pulled_by='kit/p', scope='a/x', **over)

    def passed_over(self, s):
        (offers, passed), _r, _ranks = omod.next_offer(s, [s.get('P')])
        return [o.rec.id for o in offers], {p.rec.id: p for p in passed}

    def test_a_higher_band_is_marked_and_the_live_pull_keeps_its_scope(self):
        s = snap(self.hold('3'), priced('H', priority='1', scope='a/**'))
        ids, passed = self.passed_over(s)
        self.assertEqual(ids, [])
        self.assertEqual(passed['H'].why, 'scope a/** collides with a/x already taken by P '
                         '(in flight on kit/p); p1 waits on p3 pull P on kit/p (lands first)')
        self.assertEqual([r.id for r in passed['H'].waits], ['P'])
        self.assertNotIn('stop', passed['H'].why)
        self.assertNotIn('override', passed['H'].why)

    def test_a_tie_within_a_band_is_not_marked(self):
        s = snap(self.hold('2'), priced('H', priority='2', effort='s', scope='a/**'))
        _ids, passed = self.passed_over(s)
        self.assertEqual(passed['H'].why, 'scope a/** collides with a/x already taken by P '
                         '(in flight on kit/p)')
        self.assertEqual(passed['H'].waits, [])

    def test_a_lower_band_is_not_marked(self):
        s = snap(self.hold('1'), priced('H', priority='3', scope='a/**'))
        _ids, passed = self.passed_over(s)
        self.assertNotIn('waits on', passed['H'].why)

    def test_a_pre_emption_in_the_same_band_is_marked(self):
        s = snap(self.hold('2'), priced('H', priority='2', scope='a/**', preempt='needed first',
                                        preempt_by='b', preempt_at='2026-10-01'))
        _ids, passed = self.passed_over(s)
        self.assertIn('; p2 waits on p2 pull P on kit/p (lands first)', passed['H'].why)

    def test_next_prints_the_mark_on_the_passed_over_line(self):
        s = snap(self.hold('3'), priced('H', priority='1', scope='a/**'),
                 priced('T', priority='3', scope='a/y'))
        _ids, passed = offer_ids(s, holding=[s.get('P')])
        self.assertTrue(passed['H'].endswith('p1 waits on p3 pull P on kit/p (lands first)'))
        self.assertNotIn('waits on', passed.get('T', ''))      # ranked below P's band: no mark


class BlockerSummary(unittest.TestCase):
    """`blocker_summary` ranks the live pulls and other sessions' records by how many passed-over
    records they block."""

    def passed_for(self, s, holding=(), **kw):
        (_offers, passed), _refusals, _ranks = omod.next_offer(s, list(holding), **kw)
        return passed

    def test_the_pull_blocking_most_records_comes_first(self):
        hold_a = priced('HOLDA', state='pulled', pulled_at='2026-10-01', pulled_by='kit/a',
                        scope='a/**')
        hold_b = priced('HOLDB', state='pulled', pulled_at='2026-10-01', pulled_by='kit/b',
                        scope='b/**')
        s = snap(hold_a, hold_b, priced('R1', priority='1', scope='b/x'),
                 priced('R2', priority='2', scope='b/y'), priced('R3', priority='3', scope='a/x'))
        passed = self.passed_for(s, holding=[s.get('HOLDA'), s.get('HOLDB')])
        self.assertEqual(omod.blocker_summary(passed),
                         ['blocks 2: kit/b (HOLDB)', 'blocks 1: kit/a (HOLDA)'])

    def test_another_session_counts_and_an_offered_record_does_not(self):
        s = snap(priced('AAA', priority='1', scope='binding/**', session='gamma'),
                 priced('BBB', priority='2', scope='binding/x/**', session='kit'),
                 priced('CCC', priority='3', scope='w/**', session='kit'),
                 priced('DDD', priority='4', scope='w/y', session='kit'))
        passed = self.passed_for(s, session='kit')
        self.assertEqual(omod.blocker_summary(passed), ['blocks 1: session gamma (AAA)'])

    def test_it_keeps_the_top_few_and_is_empty_with_no_collision(self):
        self.assertEqual(omod.blocker_summary([]), [])
        recs = [priced('H%d' % i, state='pulled', pulled_at='2026-10-01', pulled_by='kit/h%d' % i,
                       scope='h%d/**' % i) for i in range(7)]
        recs += [priced('R%d' % i, priority='1', scope='h%d/x' % i) for i in range(7)]
        s = snap(*recs)
        passed = self.passed_for(s, holding=[s.get('H%d' % i) for i in range(7)])
        self.assertEqual(len(omod.blocker_summary(passed)), 5)
        # H0..H6 block 1, 2, 3, 1, 2, 3, 1 records: top five by count, ties by name
        more = [priced('X%d' % i, priority='1', scope=sc) for i, sc in
                enumerate(['h1/y', 'h2/y', 'h2/z', 'h5/y', 'h5/z', 'h6/y'])]
        s = snap(*(recs + more))
        passed = self.passed_for(s, holding=[s.get('H%d' % i) for i in range(7)])
        self.assertEqual(omod.blocker_summary(passed),
                         ['blocks 3: kit/h2 (H2)', 'blocks 3: kit/h5 (H5)', 'blocks 2: kit/h1 (H1)',
                          'blocks 2: kit/h6 (H6)', 'blocks 1: kit/h0 (H0)'])


# --- NARROWS: a record held only by a live pull's protected set (KIT-NEXT-NARROW-AUTO S2) ------

TREE = ['docs/x.md', 'kit/a.py', 'kit/b.py', 'kit/sub/c.py', 'kit/sub/d.py']


def live(rid='HOLD', scope='kit/**', body='', by='kit/b'):
    kw = {'body': body} if body else {}
    return priced(rid, state='pulled', pulled_at='2026-10-01', pulled_by=by, scope=scope, **kw)


class FilesSection(unittest.TestCase):

    def test_the_list_items_of_the_section_are_its_paths(self):
        body = ('## Observed\n- kit/no.py\n\n## Files\nIntro prose.\n- `kit/a.py` - the reason\n'
                '* kit/b.py\n- `kit/c.py` — a note\n- `kit/a.py`\n\n## Next\n- kit/z.py\n')
        self.assertEqual(omod.files_section(body), (['kit/a.py', 'kit/b.py', 'kit/c.py'], None))

    def test_the_section_ends_only_at_a_heading_of_level_one_or_two(self):
        self.assertEqual(omod.files_section('## Files\n- kit/a.py\n# Top\n- kit/b.py\n'),
                         (['kit/a.py'], None))
        self.assertEqual(omod.files_section('## files\n- kit/a.py\n## Next\n- kit/b.py\n'),
                         (['kit/a.py'], None))

    def test_a_heading_inside_a_fence_before_the_section_is_not_one(self):
        body = '```\n## Files\n- kit/no.py\n```\n## Files\n- kit/a.py\n'
        self.assertEqual(omod.files_section(body), (['kit/a.py'], None))
        self.assertEqual(omod.files_section('```\n## Files\n- kit/no.py\n```\n'), ([], None))

    def test_a_subheading_or_a_fence_inside_the_section_cannot_be_read(self):
        for body in ('## Files\n- kit/a.py\n### More\n- kit/b.py\n',
                     '## Files\n- kit/a.py\n```\n# not a heading\n```\n- kit/b.py\n',
                     '## Files\n~~~\n- kit/a.py\n~~~\n'):
            with self.subTest(body=body):
                paths, why = omod.files_section(body)
                self.assertIsNone(paths)
                self.assertTrue(why)

    def test_a_list_item_of_another_shape_cannot_be_read(self):
        # Read as prose, a `+` or numbered item would leave a partial plan.
        for item in ('+ `kit/b.py`', '1. `kit/b.py`', '2) kit/b.py', '+'):
            with self.subTest(item=item):
                paths, why = omod.files_section('## Files\n- kit/a.py\n%s\n' % item)
                self.assertIsNone(paths)
                self.assertIn('another list shape', why)
        self.assertEqual(omod.files_section('## Files\n- kit/a.py\n2026 was the year.\n'),
                         (['kit/a.py'], None))

    def test_an_item_that_is_not_one_path_cannot_be_read(self):
        # Reading `edit` or `kitlib/x/b.py:` as the path would leave the real file unprotected.
        for item in ('- edit `kitlib/x/b.py`', '- kitlib/x/b.py: rewrite', '- kit/a.py the reason',
                     '- `kit/a.py` the reason', '- `kit/a.py` `kit/b.py`', '- `kit/a.py` -'):
            with self.subTest(item=item):
                paths, why = omod.files_section('## Files\n%s\n' % item)
                self.assertIsNone(paths)
                self.assertIn('not one path', why)

    def test_no_section_or_an_empty_one_is_no_plan(self):
        self.assertEqual(omod.files_section('## Observed\n- kit/a.py\n'), ([], None))
        self.assertEqual(omod.files_section('## Files\n\n## Next\n'), ([], None))
        self.assertEqual(omod.files_section(None), ([], None))

    def test_an_item_that_is_not_a_plain_path_cannot_be_read(self):
        for item in ('- kit/**', '- kit\\a.py', '- /abs.py', '- ', '- `kit/*.py`'):
            with self.subTest(item=item):
                paths, why = omod.files_section('## Files\n%s\n' % item)
                self.assertIsNone(paths)
                self.assertTrue(why)


class Split(unittest.TestCase):

    def other(self, scope='kit/**'):
        return snap(live(scope=scope)).get('HOLD')

    def split(self, c, l, protected, plan, tree=TREE):
        return omod.split_all(c, [(self.other(l), protected, plan)], tree)

    def test_no_plan_narrows_the_broad_candidate_off_the_whole_live_member(self):
        out, why = self.split(['kit/**'], 'kit/sub/**', ['kit/sub/c.py'], False)
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/a.py', 'kit/b.py'])
        self.assertEqual(out.parts[0].other_keep, ['kit/sub/**'])
        self.assertEqual(out.c_changes, [('kit/**', ['kit/sub/**'], ['kit/a.py', 'kit/b.py'])])
        self.assertEqual(out.parts[0].l_changes, [])

    def test_no_plan_and_a_candidate_under_the_live_member_stays_held(self):
        out, why = self.split(['kit/sub/d.py'], 'kit/**', ['kit/a.py'], False)
        self.assertIsNone(out)
        self.assertIn('## Files', why)

    def test_a_plan_narrows_both_sides(self):
        out, why = self.split(['kit/**'], 'kit/**', ['kit/a.py', 'kit/sub/c.py'], True)
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/b.py', 'kit/sub/d.py'])
        self.assertEqual(out.parts[0].other_keep, ['kit/a.py', 'kit/sub/c.py'])

    def test_a_plan_takes_only_the_candidates_part_from_a_broader_live_member(self):
        out, _why = self.split(['kit/sub/d.py'], 'kit/**', ['kit/a.py'], True)
        self.assertEqual(out.keep, ['kit/sub/d.py'])
        self.assertEqual(out.parts[0].other_keep, ['kit/a.py', 'kit/b.py', 'kit/sub/c.py'])
        self.assertEqual(out.c_changes, [])

    def test_a_new_file_the_live_pull_adds_stays_its_own(self):
        out, _why = self.split(['kit/**'], 'kit/**', ['kit/a.py', 'kit/new.py'], True)
        self.assertEqual(out.keep, ['kit/b.py', 'kit/sub/**'])
        self.assertEqual(out.parts[0].other_keep, ['kit/a.py', 'kit/new.py'])

    def test_no_plan_narrows_a_bare_folder_candidate_off_a_file_inside_it(self):
        # ERRAND-VALUES-DOWN's shape: a bare folder (no `/**`) hit by one file of a live pull.
        out, why = self.split(['kit/sub'], 'kit/sub/c.py', ['kit/sub/c.py'], False)
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/sub/d.py'])
        self.assertEqual(out.c_changes, [('kit/sub', ['kit/sub/c.py'], ['kit/sub/d.py'])])
        self.assertEqual(out.parts[0].l_changes, [])

    def split_all(self, c, parts, tree=TREE):
        s = snap(*[live(rid, scope=scope, by='kit/%s' % rid.lower()) for rid, scope, _p, _f
                   in parts])
        return omod.split_all(c, [(s.get(rid), prot, plan) for rid, _s, prot, plan in parts],
                              tree)

    def test_two_live_pulls_on_different_files_narrow_the_candidate_clear_of_both(self):
        # MOVEMENT-S5's shape: one broad member, two live pulls each on its own file.
        out, why = self.split_all(['kit/**'], [('H1', 'kit/a.py', ['kit/a.py'], False),
                                               ('H2', 'kit/sub/c.py', ['kit/sub/c.py'], True)])
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/b.py', 'kit/sub/d.py'])
        self.assertEqual([(p.other.id, p.other_keep, p.l_changes) for p in out.parts],
                         [('H1', ['kit/a.py'], []), ('H2', ['kit/sub/c.py'], [])])
        self.assertEqual(out.c_changes, [('kit/**', ['kit/a.py', 'kit/sub/c.py'],
                                          ['kit/b.py', 'kit/sub/d.py'])])
        self.assertEqual([p.c_members for p in out.parts], [['kit/**'], ['kit/**']])

    def test_two_live_pulls_with_plans_each_give_up_the_overlap_outside_every_t(self):
        out, why = self.split_all(['kit/sub/**'], [('H1', 'kit/**', ['kit/a.py'], True),
                                                   ('H2', 'kit/sub/**', ['kit/sub/c.py'], True)])
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/sub/d.py'])
        # H1 keeps H2's protected kit/sub/c.py: no path either live pull gives up is left
        # held by nobody.
        self.assertEqual([p.other_keep for p in out.parts],
                         [['kit/a.py', 'kit/b.py', 'kit/sub/c.py'], ['kit/sub/c.py']])

    def test_a_file_one_live_pull_adds_in_another_s_given_up_part_stays_held(self):
        # H2's `## Files` names kit/new2.py, a file not yet in the tree, outside its own scope
        # but inside H1's kit/**: the candidate gives it up (it is in T) and H2 cannot keep it,
        # so H1 must, or no record holds it.
        out, why = self.split_all(['kit/**'],
                                  [('H1', 'kit/**', ['kit/a.py'], True),
                                   ('H2', 'kit/sub/**', ['kit/sub/c.py', 'kit/new2.py'], True)])
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/b.py', 'kit/sub/d.py'])
        self.assertEqual([p.other_keep for p in out.parts],
                         [['kit/a.py', 'kit/new2.py', 'kit/sub/c.py'], ['kit/sub/c.py']])

    def test_a_live_pull_without_files_inside_another_s_given_up_part_keeps_its_scope(self):
        # Three ways, mixed kinds: H3 (no `## Files`) sits in what H1 gives up; H3 keeps its
        # member, the candidate gives it up whole, H1 keeps only its T.
        out, why = self.split_all(['kit/**'], [('H1', 'kit/**', ['kit/a.py'], True),
                                               ('H3', 'kit/b.py', [], False)])
        self.assertIsNone(why)
        self.assertEqual(out.keep, ['kit/sub/**'])
        self.assertEqual([(p.other.id, p.other_keep) for p in out.parts],
                         [('H1', ['kit/a.py']), ('H3', ['kit/b.py'])])

    def test_one_hitter_s_exact_file_clash_keeps_the_whole_record_held(self):
        # H2 holds the very file the candidate names: no split, though H1 alone would narrow.
        out, why = self.split_all(['kit/**', 'kit/b.py'],
                                  [('H1', 'kit/a.py', ['kit/a.py'], False),
                                   ('H2', 'kit/b.py', ['kit/b.py'], False)])
        self.assertIsNone(out)
        self.assertIn('H2', why)

    def test_every_case_complement_cannot_narrow_stays_held(self):
        cases = [((['kit/a.py'], 'kit/**', ['kit/a.py'], True),           # a single file
                  'complement cannot narrow kit/a.py'),
                 ((['kit/sub/**'], 'kit/**', ['kit/sub/c.py', 'kit/sub/d.py'], True),
                  "nothing of the candidate's scope is left"),
                 ((['kit/**'], 'kit/**', ['kit/x\\y.py'], True),          # undecidable
                  'undecidable: '),
                 ((['kit/**'], 'kit/**', ['kit/a.py'], True, []),          # no tree
                  'complement cannot narrow kit/**'),
                 ((['kit/**'], 'kit/**', [], True),                        # nothing protected
                  "nothing of HOLD's scope is left")]
        for case, reason in cases:
            with self.subTest(case=case):
                out, why = self.split(*case)
                self.assertIsNone(out)
                self.assertTrue(why.startswith(reason), why)

    def test_a_protected_path_in_another_letter_case_stays_held(self):
        # The candidate side matches T in any letter case, the live pull's side in exact case:
        # a split would leave kit/a.py (or the new kit/new.py) in neither scope.
        for protected, reason in ((['Kit/a.py', 'kit/b.py'], 'protected path Kit/a.py is '
                                   'spelled kit/a.py in the tree'),
                                  (['Kit/new.py', 'kit/b.py'], 'protected path Kit/new.py '
                                   'differs in letter case from scope kit')):
            with self.subTest(protected=protected):
                out, why = self.split(['kit/**'], 'kit/**', protected, True)
                self.assertIsNone(out)
                self.assertTrue(why.startswith(reason), why)

    def test_the_narrows_line(self):
        s = snap(live(), priced('FOO', priority='3', scope='kit/**'))
        out, _ = omod.split_all(['kit/**'], [(s.get('HOLD'), ['kit/a.py', 'kit/sub/c.py'], True)],
                              TREE)
        self.assertEqual(omod.narrows_line(omod.Offer(s.get('FOO'), 4, split=out)),
                         'NARROWS FOO (rank 4) with HOLD on kit/b: FOO drops kit/a.py, '
                         'kit/sub/c.py from kit/** (keeps kit/b.py, kit/sub/d.py); HOLD drops '
                         'kit/b.py, kit/sub/d.py from kit/** (keeps kit/a.py, kit/sub/c.py)')
        s = snap(live(scope='kit/sub/**'), priced('FOO', priority='3', scope='kit/**'))
        out, _ = omod.split_all(['kit/**'], [(s.get('HOLD'), [], False)], TREE)
        self.assertEqual(omod.narrows_line(omod.Offer(s.get('FOO'), 4, split=out)),
                         'NARROWS FOO (rank 4) with HOLD on kit/b: FOO drops kit/sub/** from '
                         'kit/** (keeps kit/a.py, kit/b.py); HOLD keeps its scope (no ## Files)')


class NextNarrows(unittest.TestCase):
    """`next_offer(narrow=...)`: a record whose only collision is one live pull is offered with
    the split, at its rank, taking only the scope it keeps."""

    def narrow(self, protected, plan=True, seen=None, tree=TREE):
        def narrow(rec, others):
            if seen is not None:
                seen.append((rec.id,) + tuple(o.id for o in others))
            return omod.split_all(rec.all('scope'), [(o, protected, plan) for o in others],
                                  tree)[0]
        return narrow

    def offer(self, s, holding, **kw):
        (offers, passed), refusals, _ = omod.next_offer(s, holding, **kw)
        self.assertEqual(refusals, [])
        return offers, {p.rec.id: p for p in passed}

    def test_offered_at_its_rank_taking_only_what_it_keeps(self):
        s = snap(live(), priced('FOO', priority='3', scope='kit/**'),
                 priced('BAR', priority='4', scope='kit/b.py'),
                 priced('BAZ', priority='5', scope='kit/sub/c.py'))
        offers, passed = self.offer(s, [s.get('HOLD')],
                                    narrow=self.narrow(['kit/a.py', 'kit/sub/c.py']))
        self.assertEqual([o.rec.id for o in offers], ['FOO'])
        self.assertEqual(offers[0].split.keep, ['kit/b.py', 'kit/sub/d.py'])
        # BAR collides with what FOO keeps as well as with HOLD: no narrowing, passed over.
        self.assertIsNotNone(passed['BAR'].pair)
        # BAZ is in HOLD's protected set: no split leaves it anything, so it is held as today.
        self.assertIsNotNone(passed['BAZ'].pair)

    def test_without_narrow_nothing_changes(self):
        s = snap(live(), priced('FOO', priority='3', scope='kit/**'))
        offers, passed = self.offer(s, [s.get('HOLD')])
        self.assertEqual(offers, [])
        self.assertTrue(omod.wants_narrowing(list(passed.values())))

    def test_a_split_that_fails_keeps_todays_pass_over(self):
        s = snap(live(), priced('FOO', priority='3', scope='kit/a.py'))
        holding = [s.get('HOLD')]
        offers, passed = self.offer(s, holding, narrow=self.narrow(['kit/a.py']))
        self.assertEqual(offers, [])
        lines = omod.narrowings(list(passed.values()), holding,
                                {'kit/b': [('kit/b', ['kit/a.py'])]}, {},
                                {'kit/b': ([], None)})
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('NARROW FOO (rank 2): kit/a.py collides'), lines)

    def test_a_record_offered_above_keeping_a_live_pulls_string_is_its_own_holder(self):
        # HOLD's plan is all under other/: R (rank 1) is narrowed and keeps kit/**, the very
        # string HOLD holds. C then hits kit/** twice, HOLD's and R's: judged by who took each
        # entry, not by the string, so C is not narrowed onto R's kit/.
        tree = TREE + ['other/x.py', 'other/y.py']
        s = snap(live(scope=['kit/**', 'other/**']),
                 priced('R', priority='1', scope='kit/**'),
                 priced('C', priority='3', scope='kit/a.py'))
        seen = []
        offers, passed = self.offer(s, [s.get('HOLD')],
                                    narrow=self.narrow(['other/x.py'], seen=seen, tree=tree))
        self.assertEqual([o.rec.id for o in offers], ['R'])
        self.assertEqual(offers[0].split.keep, ['kit/**'])
        self.assertEqual(seen, [('R', 'HOLD')])
        self.assertIn('C', passed)

    def test_a_record_hit_by_two_live_pulls_is_narrowed_clear_of_both(self):
        # MOVEMENT-S5's shape: one broad member, each live pull on its own file.
        s = snap(live(scope='kit/a.py'), live('HOLD2', scope='kit/sub/c.py', by='kit/c'),
                 priced('FOO', priority='3', scope='kit/**'))
        seen = []
        offers, passed = self.offer(s, [s.get('HOLD'), s.get('HOLD2')],
                                    narrow=self.narrow([], plan=False, seen=seen))
        self.assertEqual(seen, [('FOO', 'HOLD', 'HOLD2')])
        self.assertEqual([o.rec.id for o in offers], ['FOO'])
        self.assertEqual(offers[0].split.keep, ['kit/b.py', 'kit/sub/d.py'])
        self.assertEqual(omod.narrows_line(offers[0]),
                         'NARROWS FOO (rank 3) with HOLD on kit/b, HOLD2 on kit/c: FOO drops '
                         'kit/a.py, kit/sub/c.py from kit/** (keeps kit/b.py, kit/sub/d.py); '
                         'HOLD keeps its scope (no ## Files); HOLD2 keeps its scope (no ## Files)')

    def test_a_bare_folder_hit_by_one_file_inside_it_is_narrowed(self):
        s = snap(live(scope='kit/sub/c.py'), priced('FOO', priority='3', scope='kit/sub'))
        offers, passed = self.offer(s, [s.get('HOLD')], narrow=self.narrow([], plan=False))
        self.assertEqual([o.rec.id for o in offers], ['FOO'])
        self.assertEqual(offers[0].split.keep, ['kit/sub/d.py'])

    def test_one_hitter_that_cannot_be_narrowed_keeps_the_record_held(self):
        # HOLD2 takes the very file FOO names (an exact-file clash): FOO waits, though HOLD
        # alone would narrow, and its NARROW line stays.
        s = snap(live(scope='kit/a.py'), live('HOLD2', scope='kit/b.py', by='kit/c'),
                 priced('FOO', priority='3', scope=['kit/**', 'kit/b.py']))
        holding = [s.get('HOLD'), s.get('HOLD2')]
        offers, passed = self.offer(s, holding, narrow=self.narrow([], plan=False))
        self.assertEqual(offers, [])
        self.assertIsNotNone(passed['FOO'].pair)
        self.assertTrue(omod.wants_narrowing(list(passed.values())))

    def test_a_collision_with_a_record_offered_above_is_no_narrowing(self):
        s = snap(live(scope='kit/sub/**'), priced('TOP', priority='1', scope='kit/b.py'),
                 priced('FOO', priority='3', scope='kit/**'))
        seen = []
        offers, passed = self.offer(s, [s.get('HOLD')],
                                    narrow=self.narrow(['kit/sub/c.py'], seen=seen))
        self.assertEqual(([o.rec.id for o in offers], seen), (['TOP'], []))
        self.assertIn('FOO', passed)

    def test_a_live_pull_and_a_record_offered_above_in_the_way_is_no_narrowing(self):
        s = snap(live(scope='kit/sub/**'), priced('TOP', priority='1', scope='kit/a.py'),
                 priced('FOO', priority='3', scope='kit/**'))
        seen = []
        offers, passed = self.offer(s, [s.get('HOLD')],
                                    narrow=self.narrow(['kit/sub/c.py'], plan=False, seen=seen))
        self.assertEqual(([o.rec.id for o in offers], seen), (['TOP'], []))
        self.assertIn('FOO', passed)

    def test_an_unpriced_or_held_record_is_never_narrowed(self):
        s = snap(live(), rec('FOO', scope='kit/**'),
                 priced('BAR', priority='3', scope='kit/**', state='blocked', blocked_on='owner',
                        owner_ask='q?'))
        seen = []
        offers, _passed = self.offer(s, [s.get('HOLD')],
                                     narrow=self.narrow(['kit/a.py'], seen=seen))
        self.assertEqual((offers, seen), ([], []))

    def test_it_counts_toward_the_cap(self):
        s = snap(live(), priced('FOO', priority='3', scope='kit/**'),
                 priced('ZED', priority='4', scope='other/**'))
        offers, passed = self.offer(s, [s.get('HOLD')], cap=1,
                                    narrow=self.narrow(['kit/a.py', 'kit/sub/c.py']))
        self.assertEqual([o.rec.id for o in offers], ['FOO'])
        self.assertEqual(passed['ZED'].why, 'not reached - the cap was already full')

    def test_the_fold_check_judges_the_kept_scope(self):
        s = snap(live(), priced('FOO', priority='3', scope='kit/**'))
        asked = []

        def folded(rec, scopes=None, where=None):
            asked.append(scopes)
            return None
        offers, _ = self.offer(s, [s.get('HOLD')], folded=folded,
                               narrow=self.narrow(['kit/a.py', 'kit/sub/c.py']))
        self.assertEqual([o.rec.id for o in offers], ['FOO'])
        self.assertEqual(asked, [['kit/b.py', 'kit/sub/d.py']])

    def test_a_seed_is_narrowed_the_same_way(self):
        s = snap(live(), priced('AAA', priority='1', scope='other/**'),
                 priced('FOO', priority='5', scope='kit/**'))
        offers, _ = self.offer(s, [s.get('HOLD')], seeds=['FOO'],
                               narrow=self.narrow(['kit/a.py', 'kit/sub/c.py']))
        self.assertEqual([(o.rec.id, o.seeded) for o in offers], [('FOO', True), ('AAA', False)])
        self.assertEqual(offers[0].split.keep, ['kit/b.py', 'kit/sub/d.py'])


class ProtectedSet(StoreCase):
    """`next`'s narrowing end to end on a real repository (plan_narrow.offer_for(narrow=True)): T is the
    live branch's diff, its worktree's dirty paths and its `## Files`, read from git; any part
    that cannot be read keeps today's pass-over."""

    def setUp(self):
        super().setUp()
        for p in ('kitlib/x/a.py', 'kitlib/x/b.py', 'kitlib/y/c.py', 'kitlib/y/d.py'):
            self.repo.write(p, 'x\n')
        self.repo.commit('code', 'kitlib')
        self.repo.git('push', '-q', 'origin', 'main')
        self.wt = self.repo.worktree('holder', 'kit/holder')
        self.repo.write('kitlib/x/a.py', 'changed\n', root=self.wt)
        self.repo.commit('work', 'kitlib/x/a.py', cwd=self.wt)
        self.repo.write('kitlib/x/new.py', 'new\n', root=self.wt)          # untracked, dirty

    def offer(self, files='## Files\n- kitlib/y/c.py\n'):
        self.seed(priced('HOLD', state='pulled', pulled_at=TODAY, pulled_by='kit/holder',
                         scope='kitlib/**', body=files),
                  priced('FOO', priority='3', scope='kitlib/**'))
        snap = self.store.load()
        offers, passed, _holding, _own = plan_narrow.offer_for(snap, self.ctx, narrow=True)
        return offers, {p.rec.id: p for p in passed}

    def test_t_is_the_diff_the_dirty_paths_and_the_files_section(self):
        offers, _passed = self.offer()
        self.assertEqual([o.rec.id for o in offers], ['FOO'])
        self.assertEqual(offers[0].split.keep, ['kitlib/x/b.py', 'kitlib/y/d.py'])
        self.assertEqual(offers[0].split.parts[0].other_keep,
                         ['kitlib/x/a.py', 'kitlib/x/new.py', 'kitlib/y/c.py'])

    def test_offer_for_without_narrow_is_todays_offer(self):
        self.seed(priced('HOLD', state='pulled', pulled_at=TODAY, pulled_by='kit/holder',
                         scope='kitlib/**', body='## Files\n- kitlib/y/c.py\n'),
                  priced('FOO', priority='3', scope='kitlib/**'))
        offers, passed, _h, _o = plan_narrow.offer_for(self.store.load(), self.ctx)
        self.assertEqual(offers, [])
        self.assertIn('FOO', [p.rec.id for p in passed])

    def test_a_files_section_that_cannot_be_read_keeps_the_pass_over(self):
        offers, passed = self.offer(files='## Files\n- kitlib/y/**\n')
        self.assertEqual(offers, [])
        self.assertIsNotNone(passed['FOO'].pair)

    def test_no_worktree_for_the_live_branch_keeps_the_pass_over(self):
        self.repo.git('worktree', 'remove', '--force', self.wt)
        offers, passed = self.offer()
        self.assertEqual(offers, [])
        self.assertIsNotNone(passed['FOO'].pair)

    def test_dirty_paths_count_both_sides_of_a_rename_and_a_staged_delete(self):
        self.repo.git('mv', 'kitlib/y/d.py', 'kitlib/y/e.py', cwd=self.wt)
        self.repo.git('rm', '-q', 'kitlib/x/b.py', cwd=self.wt)
        self.assertEqual(plan_narrow._dirty_paths(self.ctx, 'kit/holder'),
                         ['kitlib/x/b.py', 'kitlib/x/new.py', 'kitlib/y/d.py', 'kitlib/y/e.py'])

    def test_each_live_branch_is_diffed_once_per_offer(self):
        calls = []
        real = plan_narrow._live_changes

        def counted(*a, **kw):
            calls.append(a)
            return real(*a, **kw)
        self.seed(priced('HOLD', state='pulled', pulled_at=TODAY, pulled_by='kit/holder',
                         scope='kitlib/**', body='## Files\n- kitlib/y/c.py\n'),
                  priced('FOO', priority='3', scope='kitlib/**'),
                  priced('BAR', priority='4', scope='kitlib/x/**'))
        with mock.patch.object(plan_narrow, '_live_changes', counted):
            plan_narrow.offer_for(self.store.load(), self.ctx, narrow=True)
        self.assertEqual(len(calls), 1)

    def test_a_status_git_cannot_run_keeps_the_pass_over(self):
        real = pmod.cmd.run

        def run(args, cwd, *a, **kw):
            if args and args[0] == 'status':
                return None, 'git status failed'
            return real(args, cwd, *a, **kw)
        with mock.patch.object(pmod.cmd, 'run', run):
            offers, passed = self.offer()
        self.assertEqual(offers, [])
        self.assertIsNotNone(passed['FOO'].pair)



class Restore(unittest.TestCase):
    """`next`'s RESTORE line (KIT-NEXT-NARROW-AUTO S3a): once the record a `narrowed:` line names
    is closed, the `set` that gives the narrowed record its original member back and clears that
    line; merged with RELEASABLE when the record is also held on the closed one."""

    HIST = {'L-ONE': 'abc1234 closes L-ONE: landed'}.get

    def test_a_held_record_s_restore_merges_with_its_releasable_line(self):
        s = snap(rec('C-ONE', priority='3', priority_by='agent', state='blocked',
                     blocked_on='item:L-ONE', scope='kitlib/x/b.py',
                     narrowed='kitlib/** L-ONE kit/l'))
        out, _note = omod.releasable_holds(s, None, self.HIST)
        self.assertEqual([line for _r, line in out], [
            'RESTORE+RELEASABLE C-ONE (rank 1): L-ONE landed (closed in abc1234) -> `set C-ONE '
            '--scope "kitlib/**" --unset narrowed`; `unblock C-ONE --on item:L-ONE --reason '
            '"L-ONE closed"`'])
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [])

    def test_a_record_not_held_gets_the_plain_restore_line(self):
        s = snap(rec('C-ONE', priority='3', priority_by='agent', state='pulled',
                     pulled_at=TODAY, pulled_by='kit/c', scope='kitlib/x/b.py',
                     narrowed='kitlib/** L-ONE kit/l'))
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [
            'RESTORE C-ONE: L-ONE landed (closed in abc1234) -> `set C-ONE --scope "kitlib/**" '
            '--unset narrowed`'])

    def test_lines_naming_a_live_record_stay(self):
        s = snap(rec('C-ONE', priority='3', priority_by='agent', state='pulled',
                     pulled_at=TODAY, pulled_by='kit/c', scope=['kitlib/x/b.py', 'docs/a.md'],
                     narrowed=['kitlib/** L-ONE kit/l', 'docs/** M-ONE kit/m']),
                 rec('M-ONE', priority='3', priority_by='agent', state='pulled',
                     pulled_at=TODAY, pulled_by='kit/m', scope='docs/b.md'))
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [
            'RESTORE C-ONE: L-ONE landed (closed in abc1234) -> `set C-ONE --scope "kitlib/**" '
            '--scope "docs/a.md" --narrowed "docs/** M-ONE kit/m"`'])

    def test_no_line_while_the_other_record_is_live(self):
        s = snap(rec('C-ONE', priority='3', priority_by='agent', state='pulled',
                     pulled_at=TODAY, pulled_by='kit/c', scope='kitlib/x/b.py',
                     narrowed='kitlib/** L-ONE kit/l'),
                 rec('L-ONE', priority='3', priority_by='agent', state='pulled',
                     pulled_at=TODAY, pulled_by='kit/l', scope='kitlib/x/a.py'))
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [])

    def mine(self, **kw):
        return rec('C-ONE', priority='3', priority_by='agent', state='pulled', pulled_at=TODAY,
                   pulled_by='kit/c', scope='kitlib/x/b.py', narrowed='kitlib/** L-ONE kit/l',
                   **kw)

    def test_a_released_other_record_restores(self):
        s = snap(self.mine(), rec('L-ONE', priority='3', priority_by='agent'))
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [
            'RESTORE C-ONE: L-ONE released (open again) -> `set C-ONE --scope "kitlib/**" '
            '--unset narrowed`'])

    def test_a_retired_or_deleted_other_record_restores(self):
        for verb, said in (('retires', 'retired'), ('deletes', 'deleted')):
            hist = {'L-ONE': 'def5678 %s L-ONE: gone' % verb}.get
            self.assertEqual(omod.restore_lines(snap(self.mine()), None, hist), [
                'RESTORE C-ONE: L-ONE %s (in def5678) -> `set C-ONE --scope "kitlib/**" '
                '--unset narrowed`' % said])

    def held_on_l(self):
        return rec('C-ONE', priority='3', priority_by='agent', state='blocked',
                   blocked_on='item:L-ONE', scope='kitlib/x/b.py',
                   narrowed='kitlib/** L-ONE kit/l')

    def restore_type(self, s, hist):
        out, _note = omod.releasable_holds(s, None, hist)
        return [line for _r, line in out if line.startswith('RESTORE')] + \
            omod.restore_lines(s, None, hist)

    def test_a_held_record_gets_one_restore_line_when_its_other_record_was_released(self):
        s = snap(self.held_on_l(), rec('L-ONE', priority='3', priority_by='agent'))
        self.assertEqual(self.restore_type(s, self.HIST), [
            'RESTORE C-ONE: L-ONE released (open again) -> `set C-ONE --scope "kitlib/**" '
            '--unset narrowed`'])

    def test_a_held_record_gets_one_restore_line_when_its_other_record_was_retired_or_deleted(
            self):
        for verb, said in (('retires', 'retired'), ('deletes', 'deleted')):
            hist = {'L-ONE': 'def5678 %s L-ONE: gone' % verb}.get
            self.assertEqual(self.restore_type(snap(self.held_on_l()), hist), [
                'RESTORE C-ONE: L-ONE %s (in def5678) -> `set C-ONE --scope "kitlib/**" '
                '--unset narrowed`' % said])

    def test_a_held_record_gets_one_restore_line_when_its_other_record_landed(self):
        lines = self.restore_type(snap(self.held_on_l()), self.HIST)
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('RESTORE+RELEASABLE C-ONE'), lines)

    def test_a_blocked_other_record_or_an_unknown_history_does_not(self):
        s = snap(self.mine(), rec('L-ONE', priority='3', priority_by='agent', state='blocked',
                                  blocked_on='owner'))
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [])
        self.assertEqual(omod.restore_lines(snap(self.mine()), None, lambda rid: None), [])

    def test_a_member_narrowed_for_two_records_waits_until_both_have_ended(self):
        # A split against two live pulls: kitlib/** carries a line for each. Given back when
        # only L-ONE has landed, it would cover M-ONE's live paths again.
        def two(**kw):
            return rec('C-ONE', priority='3', priority_by='agent', pulled_at=TODAY,
                       pulled_by='kit/c', scope='kitlib/x/b.py',
                       narrowed=['kitlib/** L-ONE kit/l', 'kitlib/** M-ONE kit/m'], **kw)
        m_live = rec('M-ONE', priority='3', priority_by='agent', state='pulled',
                     pulled_at=TODAY, pulled_by='kit/m', scope='kitlib/y/c.py')
        s = snap(two(state='pulled'), m_live)
        self.assertEqual(omod.restore_lines(s, None, self.HIST), [])
        held = snap(two(state='blocked', blocked_on='item:L-ONE'), m_live)
        out, _note = omod.releasable_holds(held, None, self.HIST)
        self.assertEqual([line for _r, line in out if line.startswith('RESTORE')], [])
        both = {'L-ONE': 'abc1234 closes L-ONE: landed', 'M-ONE': 'fed4321 closes M-ONE: x'}.get
        self.assertEqual(omod.restore_lines(snap(two(state='pulled')), None, both), [
            'RESTORE C-ONE: L-ONE landed (closed in abc1234), M-ONE landed (closed in fed4321) '
            '-> `set C-ONE --scope "kitlib/**" --unset narrowed`'])


class NextCliNarrows(unittest.TestCase):
    """Through tools/backlog.py `next`: the offer row's `(narrows, below)`, the NARROWS line and
    the counts line's `| N narrows`."""

    def test_the_module_runs_on_the_owner_s_tree(self):
        self.assertIs(registry.ancestor_images, ownertree.images)

    def setUp(self):
        test_cli.Cli.setUp(self)
        for p in ('brain/a.py', 'brain/b.py', 'brain/c.py'):
            self.repo.write(p, 'x\n')
        self.repo.commit('code', 'brain')
        self.repo.git('push', '-q', 'origin', 'main')
        wt = self.repo.worktree('holder')
        self.repo.write('brain/a.py', 'changed\n', root=wt)
        self.repo.commit('work', 'brain/a.py', cwd=wt)

    def test_next_shows_the_narrowing_and_writes_nothing(self):
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        store = smod.Store(backend, rmod.Rules())
        backend.publish(store.load(), {
            'HOLD': record_text(id='HOLD', priority='2', priority_by='agent', state='pulled',
                                pulled_at=TODAY, pulled_by='kit/holder', scope='brain/**',
                                body='## Files\n- `brain/c.py`\n'),
            'FOO': record_text(id='FOO', priority='3', priority_by='agent', scope='brain/**')},
            'seed\n')
        before = self.repo.git('ls-remote', 'origin', smod.STORE_REF)
        rc, out = test_cli.Cli.run_tool(self, 'next')
        self.assertEqual(rc, 0, out)
        rows = [line for line in out.splitlines() if 'FOO' in line and '(narrows, below)' in line]
        self.assertEqual(len(rows), 1, out)
        self.assertIn('NARROWS FOO (rank 2) with HOLD on kit/holder: FOO drops brain/a.py, '
                      'brain/c.py from brain/** (keeps brain/b.py); HOLD drops brain/b.py from '
                      'brain/** (keeps brain/a.py, brain/c.py)', out)
        self.assertNotIn('NARROW FOO', out)
        self.assertTrue(out.rstrip('\n').endswith(
            'counts: 1 offered | 1 pullable | 0 passed over | 0 releasable | 0 narrow '
            '| 1 narrows'), out)
        self.assertEqual(self.repo.git('ls-remote', 'origin', smod.STORE_REF), before)


class LiveBranchesOnce(unittest.TestCase):
    """KIT-OFFER-LIVE-BRANCHES-ONCE: one `next` and one `pull` read the live branch set once
    (one `for-each-ref`, no `worktree list --porcelain`), however many callers ask for it."""

    def setUp(self):
        test_cli.Cli.setUp(self)
        self.repo.worktree('holder')
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        store = smod.Store(backend, rmod.Rules())
        backend.publish(store.load(), {
            'HOLD': record_text(id='HOLD', priority='2', priority_by='agent', state='pulled',
                                pulled_at=TODAY, pulled_by='kit/holder', scope='brain/**'),
            'FOO': record_text(id='FOO', priority='3', priority_by='agent', scope='tools/x/**')},
            'seed\n')

    def probes(self, *args):
        """The `(for-each-ref, worktree list --porcelain)` git calls of one backlog.py run."""
        calls = []
        real = cmd.call

        def counting(argv, *a, **kw):
            calls.append(tuple(argv))
            return real(argv, *a, **kw)

        with mock.patch.object(cmd, 'call', counting):
            rc, out = test_cli.Cli.run_tool(self, *args)
        self.assertEqual(rc, 0, out)
        return (sum(1 for c in calls if c[:1] == ('for-each-ref',) and 'refs/heads' in c),
                sum(1 for c in calls if c == ('worktree', 'list', '--porcelain')))

    def test_next_reads_the_live_branches_once(self):
        self.assertEqual(self.probes('next'), (1, 0))

    def test_pull_reads_the_live_branches_once(self):
        self.assertEqual(self.probes('--as', 'kit/wk', 'pull', 'FOO'), (1, 0))

    def test_a_set_that_widens_scope_and_adds_uses_reads_them_once(self):
        # plan_set splits the in-flight pulls twice over the one snapshot (scope, then uses): the
        # Context's memo is what makes the two one probe.
        with mock.patch.object(opener, 'repo_resources', return_value={'gpu': 2}):
            self.assertEqual(self.probes('--as', 'kit/holder', 'set', 'HOLD', '--scope',
                                         'brain/**', '--scope', 'brain2/**', '--uses', 'gpu'),
                             (1, 0))


class NextCliRestore(unittest.TestCase):
    """Through tools/backlog.py `next`: the RESTORE line for a record whose narrowed: line names
    a record the store's history closed, and the counts line's `| N restore`."""

    def setUp(self):
        test_cli.Cli.setUp(self)

    def test_next_prints_the_restore_and_counts_it(self):
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        store = smod.Store(backend, rmod.Rules())
        backend.publish(store.load(), {
            'C-ONE': record_text(id='C-ONE', priority='3', priority_by='agent', state='pulled',
                                 pulled_at=TODAY, pulled_by='kit/c', scope='brain/b.py',
                                 narrowed='brain/** L-ONE kit/l'),
            'L-ONE': record_text(id='L-ONE', priority='3', priority_by='agent', state='pulled',
                                 pulled_at=TODAY, pulled_by='kit/l', scope='brain/a.py')},
            'seed\n')
        backend.publish(store.load(), {'L-ONE': None}, 'closes L-ONE: landed\n')
        before = self.repo.git('ls-remote', 'origin', smod.STORE_REF)
        rc, out = test_cli.Cli.run_tool(self, 'next')
        self.assertEqual(rc, 0, out)
        self.assertRegex(out, r'RESTORE C-ONE: L-ONE landed \(closed in [0-9a-f]+\) -> '
                              r'`set C-ONE --scope "brain/\*\*" --unset narrowed`')
        counts = [line for line in out.splitlines() if line.startswith('counts: ')]
        self.assertEqual(len(counts), 1, out)
        self.assertTrue(counts[0].endswith(' | 1 restore'), out)
        self.assertEqual(self.repo.git('ls-remote', 'origin', smod.STORE_REF), before)


class RootHolds(unittest.TestCase):

    def test_a_held_record_priced_work_waits_on_is_named_with_its_end(self):
        later = 'date:2099-01-01 reached'      # an end the hub never reaches in a test
        s = snap(priced('TOP', priority='1', state='blocked', blocked_on='item:MID'),
                 priced('MID', priority='3', state='blocked', blocked_on='condition',
                        until='condition %s' % later),
                 priced('PRK', priority='4', state='parked', q='Q-5', parked_at='2026-10-01'),
                 priced('LOW', priority='2', state='blocked', blocked_on='item:PRK'),
                 rec('FREE'))
        self.assertEqual(omod.root_lines(s), [
            'ROOT HOLD MID on condition until condition %s blocks best p1: TOP (1 record)' % later,
            'ROOT HOLD PRK on parked on Q-5 blocks best p2: LOW (1 record)'])
        self.assertEqual(omod.root_lines(s, top=1)[1:], [])


if __name__ == '__main__':
    unittest.main()
