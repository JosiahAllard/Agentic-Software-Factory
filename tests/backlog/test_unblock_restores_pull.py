"""An unblock that opens a record whose pull a `block` stopped gives the pull back while its branch
still holds the stopped tip, unlanded (kitlib.backlog.plan_claim restore_pull, plan_hold
plan_unblock and plan_answer; docs/backlog.md "Commands", the block/unblock row), with its
`pulled_session`. A scope that now collides with another live pull or folds into one's work, or
whose fold cannot be told, is restored all the same and each overlap is named, on a `warning:`
line and in the Unblocked body line. A record opened any other way (dependent_rewrites) gets a line that ends
the stopped pull, so no later unblock revives it."""
import os
import unittest
from unittest import mock

from kitlib.backlog import offer as omod
from kitlib.backlog.errors import Failure
from kitlib.backlog import plan_claim, plan_narrow
from kitlib.git import refs
from tests.backlog.helpers import BRANCH, TODAY, StoreCase, priced

OTHER = 'tools/other-branch'
NEWCOMER = 'tools/newcomer'
WHY = 'waits on the owner before it goes on'
ASK = 'Q-101: keep the cap?'
ENDS = {'owner': 'question:Q-101 answered', 'condition': 'date:2099-01-01 reached'}
AT = '2026-10-24T04:40:00-07:00'


class RestoreCase(StoreCase):
    remote = False

    def setUp(self):
        super().setUp()
        self.advance(OTHER)
        # The holder's worktree, as the classifier sees it: idle, so anybody may stop its pull.
        self.ctx.liveness = lambda b: (None, self.tip(b))

    def tip(self, branch):
        return self.repo.git('rev-parse', 'refs/heads/%s' % branch)

    def advance(self, branch, start='main', what='work', tree_of='main'):
        """Point `branch` at a new commit on top of `start`, one main does not hold, holding the
        tree of `tree_of`."""
        tree = self.repo.git('rev-parse', '%s^{tree}' % tree_of)
        sha = self.repo.git('commit-tree', tree, '-p', start, '-m', '%s on %s' % (what, branch))
        self.repo.git('branch', '-f', branch, sha)
        return sha

    def pulled(self, rid='FOO', holder=OTHER, **over):
        self.seed(priced(rid, state='pulled', pulled_at='2026-10-01', pulled_by=holder, **over))

    def block(self, rid='FOO', on=('owner',)):
        """Block `rid` on each of `on` in turn, each with its end (ENDS)."""
        for m in on:
            kw = dict(owner_ask=ASK) if m == 'owner' else {}
            change = self.verb('block', rid, [m], reason='%s: %s' % (ASK[:5], WHY),
                               until=ENDS[m], **kw)
        return change

    def unblock(self, rid='FOO', **kw):
        kw.setdefault('role_checked', True)
        return self.verb('unblock', rid, **kw)

    def assert_pulled(self, rid, holder):
        r = self.get(rid)
        self.assertEqual((r.get('state'), r.get('pulled_by'), r.get('pulled_at'),
                          r.all('blocked_on')), ('pulled', holder, TODAY, ['-']))
        holding, _dead, _why = omod.in_flight_split(self.store.load(), self.repo.root, 'origin')
        self.assertIn(rid, [h.id for h in holding])

    def assert_open(self, rid, why=None):
        r = self.get(rid)
        self.assertEqual((r.get('state'), r.get('pulled_by'), r.all('blocked_on')),
                         ('open', None, ['-']))
        if why is not None:
            self.assertIn(why, r.body)

    def assert_named(self, change, text):
        """`text` is on a `warning:` line of `change` and in the record's Unblocked line, which
        names every warning (restore_pull)."""
        self.assertTrue(any(line.startswith('  warning: ') and text in line
                            for line in change.lines), change.lines)
        last = self.get('FOO').body.rstrip().split('\n')[-1]
        self.assertTrue(last.startswith('Unblocked (%s): pull by %s restored at ' % (TODAY, OTHER)),
                        last)
        self.assertIn(text, last)

    def assert_nothing_named(self, change):
        self.assertFalse(any(line.startswith('  warning:') for line in change.lines))
        self.assertTrue(self.get('FOO').body.rstrip().endswith(
            'restored at %s.' % self.tip(OTHER)[:10]))


class Unblock(RestoreCase):

    def test_a_live_branch_gets_its_pull_back(self):
        self.pulled(pulled_session='kit-a')
        self.block()
        self.assertEqual((self.get('FOO').get('pulled_by'), self.get('FOO').get('pulled_session')),
                         (None, None))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assertEqual(self.get('FOO').get('pulled_session'), 'kit-a')
        self.assertIn('UNBLOCKED FOO - state: pulled, blocked_on: -', change.lines)
        self.assertIn('  pull restored - state: pulled, pulled_by: %s, pulled_at: %s'
                      % (OTHER, TODAY), change.lines)
        self.assertFalse(any(line.startswith('  warning:') for line in change.lines))
        self.assertTrue(self.get('FOO').body.rstrip().endswith(
            'Unblocked (%s): pull by %s restored at %s.' % (TODAY, OTHER, self.tip(OTHER)[:10])))

    def test_a_session_that_is_no_session_name_is_dropped(self):
        body = ('Stopped on branch %s at %s, branch kept.\nBlocked on upstream:client (%s): %s\n'
                'Stopped pull session: Not_A_Session' % (OTHER, self.tip(OTHER)[:10], TODAY, WHY))
        self.seed(priced('FOO', state='blocked', blocked_on='upstream:client', body=body))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assertIsNone(self.get('FOO').get('pulled_session'))
        self.assertIn('  pulled_session Not_A_Session dropped: not a session name', change.lines)

    def test_the_callers_own_branch_round_trips_to_its_pull(self):
        # block, unblock on the holder's own live branch: the pull is back.
        self.advance(BRANCH)
        self.pulled(holder=BRANCH)
        self.block(on=('condition',))
        self.unblock()
        self.assert_pulled('FOO', BRANCH)

    def test_an_idle_worktree_is_still_restored(self):
        # The classifier calls the idle tree dead; a holder waiting on the owner is idle by
        # nature, so the restore never asks it.
        self.pulled()
        self.block()
        self.ctx.liveness = lambda b: self.fail('the restore must not ask the idle probe')
        self.unblock()
        self.assert_pulled('FOO', OTHER)

    def test_work_on_top_of_the_stopped_tip_is_still_restored(self):
        self.pulled()
        self.block()
        stopped = self.tip(OTHER)
        head = self.advance(OTHER, start=OTHER)
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assertIn('  resume on %s at %s (stopped at %s)' % (OTHER, head[:10], stopped[:10]),
                      change.lines)

    def test_a_stop_that_keeps_no_branch_writes_no_session_line(self):
        self.pulled(pulled_session='kit-a')
        self.repo.git('branch', '-D', OTHER)
        self.block()
        body = self.get('FOO').body
        self.assertIn('Blocked on owner', body)
        self.assertNotIn('Stopped on branch', body)
        self.assertNotIn('Stopped pull session:', body)

    def test_a_dead_branch_opens_the_record_as_before(self):
        self.pulled()
        self.block()
        self.repo.git('branch', '-D', OTHER)
        change = self.unblock()
        self.assert_open('FOO', 'Unblocked (%s): pull by %s not restored: no branch or worktree '
                                'by that name.' % (TODAY, OTHER))
        self.assertIn('UNBLOCKED FOO - state: open, blocked_on: -', change.lines)
        self.assertIn('  pull by %s not restored: no branch or worktree by that name' % OTHER,
                      change.lines)

    def test_a_fresh_branch_at_main_gets_its_pull_back(self):
        # A branch with no commits of its own stops at a main commit: on main's first-parent
        # chain, so not landed (the landed half of the pair: the two tests below).
        self.repo.git('branch', '-f', OTHER, 'main')
        self.pulled()
        self.block()
        self.repo.write('later.txt', 'later\n')
        self.repo.commit('main moves on', 'later.txt')
        self.unblock()
        self.assert_pulled('FOO', OTHER)

    def test_a_landed_tip_is_not_restored(self):
        self.pulled()
        self.block()
        tip = self.tip(OTHER)
        self.repo.git('merge', '--no-ff', '-m', 'Merge %s' % OTHER, OTHER)
        change = self.unblock()
        self.assert_open('FOO', 'its stopped tip %s has landed on main' % tip[:10])
        self.assertIn('  pull by %s not restored: its stopped tip %s has landed on main'
                      % (OTHER, tip[:10]), change.lines)

    def test_a_landing_dated_before_the_block_day_is_still_landed(self):
        # The tip decides, not the committer day: a merge dated before the block counts.
        self.pulled()
        self.block()
        with mock.patch.dict(os.environ, {'GIT_COMMITTER_DATE': '2026-09-01T00:00:00+00:00',
                                          'GIT_AUTHOR_DATE': '2026-09-01T00:00:00+00:00'}):
            self.repo.git('merge', '--no-ff', '-m', 'Merge %s' % OTHER, OTHER)
        self.unblock()
        self.assert_open('FOO', 'has landed on main')

    def test_a_branch_reset_past_the_tip_is_not_restored(self):
        self.pulled()
        self.block()
        tip = self.tip(OTHER)
        self.advance(OTHER, what='redo')      # a fresh commit on main: the stopped tip is gone
        self.assertNotEqual(self.tip(OTHER), tip)
        self.unblock()
        self.assert_open('FOO', '%s no longer holds its stopped tip %s' % (OTHER, tip[:10]))

    def test_a_hand_named_branch_that_never_held_the_tip_is_not_restored(self):
        elsewhere = self.advance('tools/elsewhere')
        body = ('Stopped on branch %s at %s, branch kept.\nBlocked on upstream:client (%s): %s'
                % (OTHER, elsewhere[:10], TODAY, WHY))
        self.seed(priced('FOO', state='blocked', blocked_on='upstream:client', body=body))
        self.unblock()
        self.assert_open('FOO', '%s no longer holds its stopped tip %s' % (OTHER, elsewhere[:10]))

    def test_a_tip_git_does_not_know_is_not_restored(self):
        body = ('Stopped on branch %s at abcdef1234, branch kept.\nBlocked on upstream:client (%s): %s'
                % (OTHER, TODAY, WHY))
        self.seed(priced('FOO', state='blocked', blocked_on='upstream:client', body=body))
        self.unblock()
        self.assert_open('FOO', 'its stopped tip abcdef1234 is gone')

    def test_only_the_last_unblock_restores(self):
        self.pulled()
        self.block(on=('owner', 'condition'))
        change = self.unblock(on='owner', reason='Q-101 answered: keep the cap')
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('blocked_on'), r.get('pulled_by')),
                         ('blocked', ['condition'], None))
        self.assertFalse(any('restored' in line for line in change.lines))
        self.unblock(on='condition', reason='the client is back up now')
        self.assert_pulled('FOO', OTHER)

    def test_a_second_block_of_a_blocked_record_still_restores(self):
        self.pulled()
        self.block()
        self.block(on=('condition',))
        self.unblock(on='owner', reason='Q-101 answered: keep the cap')
        self.unblock(on='condition', reason='the client is back up now')
        self.assert_pulled('FOO', OTHER)

    def test_unblock_by_the_owner_route_restores(self):
        # The owner's hub route and the PM both reach plan_unblock with role_checked.
        self.pulled()
        self.block()
        self.ctx.branch = 'tools/pm-checkout'
        self.unblock(role_checked=True)
        self.assert_pulled('FOO', OTHER)

    def test_a_scope_that_folds_into_another_pulls_work_is_restored_and_named(self):
        self.pulled(scope='area/foo/**')
        self.block()
        path = self.repo.worktree('newcomer', NEWCOMER)
        self.repo.write('area/foo/x.py', 'x = 1\n', root=path)
        self.repo.commit('newcomer work', 'area/foo/x.py', cwd=path)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/bar/**'))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assert_named(change, 'scope folds into %s (' % NEWCOMER)

    def off_main_base(self):
        """A commit off main that added area/foo/shared.py, and one on it that changed the file:
        both branches below are cut from the first, as a real repository's can be after an off-main merge."""
        self.repo.git('checkout', '-q', '-b', 'off-main', 'main')
        self.repo.write('area/foo/shared.py', 'v1\n')
        self.repo.git('add', '-A')
        self.repo.git('commit', '-q', '-m', 'off main')
        base = self.repo.head()
        self.repo.write('area/foo/shared.py', 'v2\n')
        self.repo.git('commit', '-q', '-am', 'changed after')
        later = self.repo.head()
        self.repo.git('checkout', '-q', '-f', 'main')
        return base, later

    def test_a_base_both_branches_inherited_off_main_is_no_fold(self):
        base, _later = self.off_main_base()
        self.advance(OTHER, start=base, tree_of=base)
        self.pulled(scope='area/foo/shared.py')
        self.block()
        self.advance(NEWCOMER, start=base, tree_of=base)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/bar/**'))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assert_nothing_named(change)

    def test_a_change_after_the_shared_base_is_still_a_fold(self):
        base, later = self.off_main_base()
        self.advance(OTHER, start=base, tree_of=base)
        self.pulled(scope='area/foo/shared.py')
        self.block()
        self.advance(NEWCOMER, start=base, tree_of=later)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/bar/**'))
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assert_named(change, 'scope folds into %s (' % NEWCOMER)

    def newcomer_pull(self, start='main'):
        self.advance(NEWCOMER, start=start)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/bar/**'))

    def test_a_branch_git_cannot_answer_for_is_restored_as_cannot_tell(self):
        self.pulled(scope='area/foo/**')
        self.block()
        self.newcomer_pull()
        real = plan_narrow._one_branch

        def one_branch(ctx, name, *args):
            if name == NEWCOMER:
                raise Failure('git broke reading the newcomer')
            return real(ctx, name, *args)
        with mock.patch.object(plan_narrow, '_one_branch', one_branch):
            change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assert_named(change, "cannot tell whether its scope folds into %s's work (git could "
                                  "not answer)" % NEWCOMER)
        self.assertIn('    %s: git broke reading the newcomer' % NEWCOMER, change.lines)
        self.assertNotIn('git broke', self.get('FOO').body)

    def test_a_code_main_that_does_not_resolve_is_not_restored(self):
        # Whether the stopped tip landed cannot be told: the record opens for a lead.
        self.pulled(scope='area/foo/**')
        self.block()
        tip = self.tip(OTHER)
        with mock.patch.object(plan_narrow, '_code_main', return_value=('origin/nosuch', '')):
            change = self.unblock()
        why = ('cannot tell whether its stopped tip %s landed: code main origin/nosuch does not '
               'resolve here' % tip[:10])
        self.assert_open('FOO', 'pull by %s not restored: %s.' % (OTHER, why))
        self.assertIn('  pull by %s not restored: %s' % (OTHER, why), change.lines)

    def test_a_branch_with_no_shared_history_is_restored_as_cannot_tell(self):
        # The fold check cannot diff the other pull's branch: "cannot tell" is never "no overlap".
        self.pulled(scope='area/foo/**')
        self.block()
        tree = self.repo.git('rev-parse', 'main^{tree}')
        orphan = self.repo.git('commit-tree', tree, '-m', 'unrelated history')
        self.newcomer_pull(start=orphan)
        change = self.unblock()
        self.assert_pulled('FOO', OTHER)
        self.assert_named(change, 'cannot tell whether its scope folds into another pull\'s work '
                                  '(code main main shares no history with %s' % NEWCOMER)

    def test_a_later_block_of_the_opened_record_does_not_revive_the_old_pull(self):
        self.pulled()
        self.block()
        tip = self.tip(OTHER)
        self.repo.git('branch', '-D', OTHER)
        self.unblock()
        self.assert_open('FOO')
        self.repo.git('branch', OTHER, tip)   # the name comes back, at the very tip
        self.block(on=('condition',))
        self.unblock()
        self.assert_open('FOO')

    def test_a_release_ends_the_stopped_pull(self):
        body = ('Stopped on branch %s at %s, branch kept.\n'
                'Blocked on upstream:client (%s): %s\n\nReleased (%s): given back'
                % (OTHER, self.tip(OTHER)[:10], TODAY, WHY, TODAY))
        self.seed(priced('FOO', state='blocked', blocked_on='upstream:client', body=body))
        self.unblock()
        self.assert_open('FOO')

    def test_a_blocked_record_with_no_stopped_pull_opens_with_no_body_line(self):
        self.seed(priced('FOO', state='blocked', blocked_on='upstream:client', body='Some text.'))
        before = self.get('FOO').body
        self.unblock()
        self.assert_open('FOO')
        self.assertEqual(self.get('FOO').body, before)

    def assert_fails_unwritten(self, target, name, value):
        self.pulled()
        self.block()
        before = self.get('FOO').text
        with mock.patch.object(target, name, return_value=value):
            with self.assertRaises(Failure) as cm:
                self.unblock()
        self.assertIn('git broke', str(cm.exception))
        self.assertEqual(self.get('FOO').text, before)

    def test_a_branch_list_git_cannot_give_fails_and_writes_nothing(self):
        self.assert_fails_unwritten(omod, 'live_branches', (None, 'git broke'))

    def test_an_ancestry_git_cannot_tell_fails_and_writes_nothing(self):
        self.assert_fails_unwritten(refs, 'is_ancestor', (None, 'git broke'))

    def test_a_tip_git_cannot_resolve_fails_and_writes_nothing(self):
        self.assert_fails_unwritten(refs, 'resolve', (None, 'git broke'))


class Answer(RestoreCase):
    """The owner's answer filed by the Action Hub clears the owner blocker as unblock does,
    restore included."""

    def answer(self, rid='FOO'):
        return self.verb('answer', rid, 'Q-101', AT, title='Keep the cap?', label='Yes',
                         role_checked=True)

    def test_the_answer_restores_a_live_pull(self):
        self.pulled()
        self.block()
        change = self.answer()
        self.assert_pulled('FOO', OTHER)
        self.assertIn('  owner blocker cleared - state: pulled', change.lines)
        body = self.get('FOO').body
        self.assertIn('## Owner answer (Action Hub, %s)' % AT, body)
        self.assertTrue(body.rstrip().endswith('Unblocked (%s): pull by %s restored at %s.'
                                               % (TODAY, OTHER, self.tip(OTHER)[:10])))

    def test_the_answer_restores_over_a_newer_pulls_collision_and_names_it(self):
        # KIT-CODEX-FULL-REVIEW-BRIDGE, 2026-12-08: a pull made while the record was blocked
        # overlapped its scope; the answer must still give the branch its pull back.
        self.pulled(scope='area/shared/**')
        self.block()
        self.advance(NEWCOMER)
        self.seed(priced('BAR', state='pulled', pulled_at=TODAY, pulled_by=NEWCOMER,
                         scope='area/shared/x.py'))
        change = self.answer()
        self.assert_pulled('FOO', OTHER)
        self.assertIn('  owner blocker cleared - state: pulled', change.lines)
        self.assert_named(change, 'collides with area/shared/x.py already taken by BAR '
                                  '(in flight on %s)' % NEWCOMER)

    def test_the_answer_opens_a_dead_pull(self):
        self.pulled()
        self.block()
        self.repo.git('branch', '-D', OTHER)
        self.answer()
        self.assert_open('FOO')

    def test_an_answer_that_leaves_a_blocker_restores_nothing(self):
        self.pulled()
        self.block(on=('owner', 'condition'))
        self.answer()
        r = self.get('FOO')
        self.assertEqual((r.get('state'), r.all('blocked_on')), ('blocked', ['condition']))
        self.unblock(reason='the client is back up now')
        self.assert_pulled('FOO', OTHER)

    def test_a_record_opened_by_a_closed_item_keeps_no_stale_pull(self):
        # pull R on B, block on item:X, close X (R opens), block on the owner, answer: R opens,
        # it is not pulled back onto B.
        self.seed(priced('XYZ'))
        self.pulled()
        self.verb('block', 'FOO', ['item:XYZ'], reason='waits for XYZ to land first')
        change = self.verb('close', 'XYZ', 'done and landed', role_checked=True)
        self.assertIn('UNBLOCKED FOO - `item:XYZ` removed -> -; state: open', change.lines)
        self.assert_open('FOO', 'Unblocked (%s): opened by item:XYZ closing; pull by %s not '
                                'restored.' % (TODAY, OTHER))
        self.block()
        self.answer()
        self.assert_open('FOO')

    def end_blocker(self, verb, gone):
        self.seed(priced('XYZ'))
        self.pulled()
        self.verb('block', 'FOO', ['item:XYZ'], reason='waits for XYZ to land first')
        self.verb(verb, 'XYZ', 'not wanted after all', role_checked=True)
        self.assert_open('FOO', 'Unblocked (%s): opened by item:XYZ %s; pull by %s not restored.'
                         % (TODAY, gone, OTHER))
        self.block()
        self.answer()
        self.assert_open('FOO')

    def test_a_record_opened_by_a_retired_item_keeps_no_stale_pull(self):
        self.end_blocker('retire', 'retiring')

    def test_a_record_opened_by_a_deleted_item_keeps_no_stale_pull(self):
        self.end_blocker('delete', 'being deleted')


class BlockedPull(unittest.TestCase):

    def test_the_note_must_be_followed_by_the_blocked_line(self):
        note = 'Stopped on branch kit/x at abcdef1234, branch kept.'
        self.assertEqual(
            plan_claim.blocked_pull('%s\nBlocked on owner (2026-10-01): R-1: why' % note),
            ('kit/x', 'abcdef1234', None, None))
        self.assertEqual(
            plan_claim.blocked_pull('%s\nBlocked on owner (2026-10-01): R-1: why\n'
                                    'Stopped pull session: kit-a' % note),
            ('kit/x', 'abcdef1234', 'kit-a', None))
        self.assertIsNone(plan_claim.blocked_pull('%s\nReleased (2026-10-01): why' % note))
        self.assertIsNone(plan_claim.blocked_pull(note))
        self.assertIsNone(plan_claim.blocked_pull('no note'))
        self.assertIsNone(plan_claim.blocked_pull(
            '%s\nBlocked on owner (2026-10-01): why\n\nUnblocked (2026-10-02): pull by kit/x '
            'restored.' % note))


if __name__ == '__main__':
    unittest.main()
