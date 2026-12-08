"""Design pulls (docs/backlog.md "Design pulls"): `pull --design` writes `design:`, the code main
the design reads, and claims no scope or resource (offer.claims), so it collides with nothing and
nothing collides with it. Its branch's plain re-pull claims the scope (plan_claim.claim_design)
with the checks a pull runs, moves `design:` to `design_base:`, and prints the STALE note when
main changed the scope since: a note, never a refusal. offer.section_span, the one reading of a
level-2 section's extent. End to end through Store.write on a no-remote ref store; the guard's
read of a branch's design pulls (opener.design_pulls) on a real two-store layout."""
import json
import os
import unittest
from unittest import mock

from kitlib.backlog import check as checkmod
from kitlib.backlog import offer as omod
from kitlib.backlog import opener
from kitlib.backlog import plan as pmod
from kitlib.backlog import plan_claim
from kitlib.backlog import policy
from kitlib.backlog.errors import Failure, Refusal, Usage
from kitlib.config import pmdata

from tests.backlog.helpers import BRANCH, TODAY, StoreCase, messages, priced
from tests.backlog.test_unblock_restores_pull import NEWCOMER, OTHER, RestoreCase
from tests.gitfixture import TempRepo, fixture_env
from tests.home import temp_home

HOLDER = 'kit/holder'
GONE = 'kit/gone-branch'
EARLIER = '2026-10-01'


def held(rid='HOLD', scope='kitlib/backlog/**', **over):
    return priced(rid, state='pulled', pulled_at=TODAY, pulled_by=HOLDER, scope=scope, **over)


class DesignPull(StoreCase):
    remote = False

    def setUp(self):
        super().setUp()
        self.repo.git('branch', HOLDER)
        self.ctx = pmod.Context(self.store, self.repo.root, branch=BRANCH, today=TODAY,
                                resources={'dev-clone': 1})

    def head(self):
        return self.repo.git('rev-parse', 'HEAD').strip()

    def took(self, change, rows):
        self.assertEqual(getattr(change, 'rows', None) or None, rows)
        self.assertEqual(change.subject.endswith(policy.COLLISION_MARK), bool(rows))

    def test_a_design_pull_of_a_record_a_live_pull_collides_with_claims_nothing(self):
        self.seed(held(), priced('FOO', scope='kitlib/backlog/scope.py'))
        change = self.verb('pull', 'FOO', design=True)
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('pulled_by'), r.get('design'), r.get('preempt')),
                         ('pulled', BRANCH, self.head(), None))
        self.assertEqual(change.subject, 'backlog: pull FOO onto %s for its design' % BRANCH)
        self.took(change, None)

    def test_a_design_pull_out_of_order_for_another_reason_still_needs_a_reason(self):
        self.seed(priced('TOP', priority='1', scope='docs/**'),
                  priced('FOO', priority='5', scope='docs/x.md'))
        with self.assertRaises(Refusal) as cm:
            self.verb('pull', 'FOO', design=True)
        self.assertIn('not in `next`\'s offer', str(cm.exception))

    def test_a_design_pull_holds_no_scope_or_resource(self):
        self.seed(held('DES', uses='dev-clone', design=self.head()),
                  priced('FOO', scope='kitlib/backlog/scope.py', uses='dev-clone'))
        snap = self.store.load()
        self.assertEqual(omod.claims(snap.readable), [snap.get('FOO')])
        self.assertEqual(omod.resource_load([snap.get('DES')], {'dev-clone': 1}),
                         {'dev-clone': []})
        change = self.verb('pull', 'FOO')
        self.assertEqual((self.get('FOO').get('state'), self.get('FOO').get('preempt')),
                         ('pulled', None))
        self.took(change, None)
        result = checkmod.check_pull_records(self.store.load())
        self.assertEqual((result.findings, result.warnings), ([], []))

    def test_the_branchs_plain_re_pull_claims_the_scope(self):
        self.seed(priced('FOO', scope='pkg/**'))
        self.verb('pull', 'FOO', design=True)
        base = self.get('FOO').get('design')
        change = self.verb('pull', 'FOO')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('design'), r.get('design_base')),
                         ('pulled', None, base))
        self.assertEqual(change.subject, 'backlog: pull FOO onto %s, claiming its scope' % BRANCH)
        self.assertTrue(any(l.startswith('CLAIMED FOO') for l in change.lines), change.lines)
        self.assertFalse([l for l in change.lines if l.startswith('STALE')])
        self.took(change, None)

    def test_the_claim_refuses_on_a_live_collision_and_a_lead_takes_the_row(self):
        self.seed(held(), priced('FOO', scope='kitlib/backlog/scope.py'))
        self.verb('pull', 'FOO', design=True)
        for kw in ({}, {'may_collide': True}, {'reason': 'needed now'}):
            with self.subTest(**kw):
                with self.assertRaises(Refusal) as cm:
                    self.verb('pull', 'FOO', **kw)
                self.assertIn('`pull-collision`', str(cm.exception))
                self.assertIn('HOLD (in flight on %s)' % HOLDER, str(cm.exception))
                self.assertIsNotNone(self.get('FOO').get('design'))
        change = self.verb('pull', 'FOO', reason='needed now', may_collide=True)
        r = self.get('FOO')
        self.assertEqual((r.get('design'), r.get('preempt')), (None, 'needed now'))
        self.took(change, ['pull-collision'])

    def test_stale_is_a_note_at_the_claim_and_at_a_later_pull(self):
        self.seed(priced('FOO', scope='pkg/**'))
        self.verb('pull', 'FOO', design=True)
        base = self.get('FOO').get('design')
        self.repo.write('pkg/a.py', 'x = 1\n')
        self.repo.write('other/b.py', 'y = 1\n')
        self.repo.commit('main moves', 'pkg/a.py', 'other/b.py')
        want = ('STALE: main changed pkg/a.py in the design\'s scope since %s; ask a design '
                'reviewer to re-check ## Design' % base[:10])
        change = self.verb('pull', 'FOO')
        self.assertIn(want, change.lines)
        self.assertEqual(self.get('FOO').get('design_base'), base)
        self.verb('release', 'FOO', 'back to the queue')
        self.assertEqual(self.get('FOO').get('design_base'), base)
        self.assertIn(want, self.verb('pull', 'FOO').lines)

    def test_stale_is_a_note_when_git_cannot_tell(self):
        """A code main that does not resolve (`_code_main` gives no sha, or fails) or a base git
        does not hold: a NOTE, never a refusal and never a crash."""
        note = 'NOTE: cannot tell whether main changed the design\'s scope since aaaaaaaaaa: %s'
        for kw, why in (({'return_value': ('main', '')}, 'the code main does not resolve'),
                        ({'side_effect': Failure('no main here')}, 'no main here')):
            with self.subTest(why=why), mock.patch.object(plan_claim.narrow, '_code_main', **kw):
                self.assertEqual(plan_claim.stale_lines(self.ctx, 'a' * 40, ['pkg/**']),
                                 [note % why])
        self.seed(priced('FOO', scope='pkg/**', design_base='0' * 40))
        change = self.verb('pull', 'FOO')
        notes = [l for l in change.lines if l.startswith('NOTE: cannot tell whether main')]
        self.assertEqual(len(notes), 1, change.lines)
        self.assertEqual(self.get('FOO').get('state'), 'pulled')

    def dead(self, rid, **over):
        """A dead pull of this session (no branch by its `pulled_by`): one a takeover takes."""
        self.store.session = 'kit'
        return priced(rid, state='pulled', pulled_at=EARLIER, pulled_by=GONE, session='kit',
                      **over)

    def test_a_takeover_of_a_dead_design_pull_runs_no_collision_check(self):
        self.seed(held(), self.dead('DES', scope='kitlib/backlog/scope.py', design=self.head()))
        change = self.verb('pull', 'DES')
        r = self.get('DES')
        self.assertEqual((r.get('pulled_by'), r.get('design')), (BRANCH, self.head()))
        self.assertFalse([l for l in change.lines if 'collides' in l], change.lines)
        self.took(change, None)
        with self.assertRaises(Refusal) as cm:        # the claim runs the checks it skipped
            self.verb('pull', 'DES')
        self.assertIn('`pull-collision`', str(cm.exception))

    def test_a_takeover_of_a_dead_pull_with_design_base_prints_stale(self):
        base = self.head()
        self.repo.write('pkg/a.py', 'x = 1\n')
        self.repo.commit('main moves', 'pkg/a.py')
        self.seed(self.dead('DEAD', scope='pkg/**', design_base=base))
        change = self.verb('pull', 'DEAD')
        self.assertIn('took over a dead pull from %s' % GONE, '\n'.join(change.lines))
        self.assertIn('STALE: main changed pkg/a.py in the design\'s scope since %s; ask a '
                      'design reviewer to re-check ## Design' % base[:10], change.lines)

    def test_release_drops_design(self):
        self.seed(priced('FOO', scope='pkg/**'))
        self.verb('pull', 'FOO', design=True)
        self.verb('release', 'FOO', 'not needed this week')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.get('design'), r.get('design_base')),
                         ('open', None, None))

    def test_a_design_pull_of_a_pulled_record_is_usage(self):
        self.seed(held())
        with self.assertRaises(Usage):
            self.verb('pull', 'HOLD', design=True)

    def test_set_refuses_the_design_keys(self):
        self.seed(held('FOO', design=self.head()))
        for changes, unset in (([('design', [self.head()])], []),
                               ([('design_base', [self.head()])], []),
                               ([], ['design']), ([], ['design_base'])):
            with self.subTest(changes=changes, unset=unset):
                with self.assertRaises(Refusal) as cm:
                    self.verb('set', 'FOO', changes, unset)
                self.assertIn('is written only by `pull', str(cm.exception))

    def test_the_schema_reads_the_keys(self):
        sha = 'a' * 40
        self.assertEqual(messages(state='pulled', pulled_at=TODAY, pulled_by=BRANCH, design=sha,
                                  design_base='b' * 64), [])
        self.assertIn('`design` is set, and this is not an item with `state: pulled`',
                      messages(design=sha))
        self.assertIn('`design_base`: `xyz` is not a commit id - 40 or 64 lower-case hex',
                      messages(design_base='xyz'))


class BlockedDesignPull(RestoreCase):
    """A design pull a `block` stopped comes back from the unblock as a design pull (plan_claim
    restore_pull reads the STOPPED_DESIGN line plan_block writes): it claims nothing, so a live
    build pull its scope meets is no warning."""

    def test_an_unblocked_design_pull_comes_back_as_one_and_claims_nothing(self):
        design = self.tip('main')
        self.pulled(scope='area/shared/**', design=design)
        self.advance(NEWCOMER)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/shared/x.py'))
        self.block()
        self.assertIsNone(self.get('FOO').get('design'))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assertEqual(self.get('FOO').get('design'), design)
        self.assert_nothing_named(change)
        snap = self.store.load()
        holding, _dead, _why = omod.in_flight_split(snap, self.repo.root, 'origin')
        self.assertEqual([r.id for r in omod.claims(holding)], ['BAR'])
        self.assertEqual(checkmod.check_pull_records(snap).findings, [])


class DesignPullsRead(unittest.TestCase):
    """opener.design_pulls, the guard's read: the live store as the PM data worktree names it,
    from a linked worktree's root (store_live.live_store_root), no fetch."""
    STORE, BRANCH = 'kit/backlog', 'kit/x'

    def setUp(self):
        patch = mock.patch.dict(os.environ, fixture_env(), clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        temp_home(self)
        self.repo = TempRepo(bare_remote=True)
        self.addCleanup(self.repo.cleanup)
        main = self.repo.head()
        pmdata.write(self.repo.common_dir(), 'pmdata', 'private', main)
        pm = self.repo.worktree('pm', branch='pmdata')
        self.repo.write('.kit.json', json.dumps({'backlog': {'store': self.STORE}}) + '\n',
                        root=pm)
        paths = ['.kit.json']
        mine = {'state': 'pulled', 'pulled_at': TODAY, 'pulled_by': self.BRANCH}
        for rid, fields in (('DES', dict(mine, design=main)),
                            ('OTHER', dict(mine, pulled_by='kit/other', design=main)),
                            ('BUILD', dict(mine, design_base=main)),
                            ('OPEN', {})):
            self.repo.write(self.STORE + '/%s.md' % rid, priced(rid, **fields)[rid], root=pm)
            paths.append(self.STORE + '/%s.md' % rid)
        self.repo.commit('the live store', *paths, cwd=pm)
        self.wt = self.repo.worktree('x', branch=self.BRANCH)

    def test_only_the_branchs_own_design_pulls_are_read(self):
        self.assertEqual(opener.design_pulls(self.wt, self.BRANCH), (['DES'], None))
        self.assertEqual(opener.design_pulls(self.wt, 'kit/other'), (['OTHER'], None))
        self.assertEqual(opener.design_pulls(self.wt, 'kit/none'), ([], None))
        self.assertEqual(opener.design_pulls(self.repo.root, self.BRANCH), (['DES'], None))

    def test_a_store_that_cannot_be_read_gives_why(self):
        with mock.patch.object(pmdata, 'read', side_effect=pmdata.PmDataError('bad json')):
            got, why = opener.design_pulls(self.wt, self.BRANCH)
        self.assertIsNone(got)
        self.assertIn('bad json', why)


class SectionSpan(unittest.TestCase):
    BODY = ('# Title\n'
            '## Files\n'
            '- `a.py`\n'
            '### a deeper heading stays inside\n'
            '```\n'
            '## a heading in a fence is no heading\n'
            '```\n'
            '## Next\n'
            'text\n')

    def test_the_span_ends_at_the_next_level_one_or_two_heading_outside_a_fence(self):
        self.assertEqual(omod.section_span(self.BODY, 'files'), (1, 7))
        self.assertEqual(omod.section_span(self.BODY, 'next'), (7, 10))
        self.assertEqual(omod.section_span('## FILES  \n- x\n# Top\n', 'files'), (0, 2))
        self.assertIsNone(omod.section_span(self.BODY, 'design'))
        self.assertIsNone(omod.section_span('```\n## Files\n```\n', 'files'))

    def test_files_section_still_refuses_a_fence_or_a_subheading_in_the_span(self):
        self.assertEqual(omod.files_section(self.BODY.replace('```\n', '')
                                            .replace('### a deeper heading stays inside\n', '')
                                            .replace('## a heading in a fence is no heading\n',
                                                     '')), (['a.py'], None))
        fence = '## Files\n- `a.py`\n```\n## X\n```\n- `b.py`\n'
        self.assertEqual(omod.files_section(fence),
                         (None, '`## Files` holds a code fence (`````)'))
        self.assertEqual(omod.files_section('## Files\n- `a.py`\n### sub\n'),
                         (None, '`## Files` holds a subheading (`### sub`)'))


if __name__ == '__main__':
    unittest.main()
