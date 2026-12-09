"""Every `pull` refusal, stopped-pull refusal and `next` passed-over row ends with one suggested
action, a full backlog.py command (kitlib/backlog/suggest.py over plan.Context.command;
docs/backlog.md "Commands"). Each test reads the action off the message's end; for unblock,
drop-scope, fold, release and close the suggested words are run through the plan function too and
must pass. No refusal is loosened: every case below still refuses. End to end through Store.write
on a no-remote ref store."""
import os
import shlex
import unittest
from unittest import mock

from kitlib import kitroot
from kitlib.backlog import offer as omod
from kitlib.backlog import opener
from kitlib.backlog import plan as pmod
from kitlib.backlog import plan_narrow
from kitlib.backlog import pull_branch
from kitlib.backlog import suggest
from kitlib.backlog import views
from kitlib.backlog.errors import Refusal
from kitlib.worktree.quiet import TimeBar

from tests.backlog.helpers import BRANCH, TODAY, StoreCase, parse, priced, rec
from tests.backlog import test_worktree_live_store as livestore

HOLDER = 'kit/holder'
GONE = 'kit/gone-branch'
EARLIER = '2026-10-01'
LIVE = ('active 2.0 h ago (newest: x), under the 24 h dead bar', None)


def held(rid, scope, by=HOLDER, **over):
    return priced(rid, state='pulled', pulled_at=TODAY, pulled_by=by, scope=scope, **over)


class Case(StoreCase):
    remote = False

    def setUp(self):
        super().setUp()
        self.repo.git('branch', HOLDER)
        self.cmd = kitroot.command('backlog', self.repo.root)

    def refused(self, *args, **kw):
        with self.assertRaises(Refusal) as cm:
            self.verb(*args, **kw)
        return str(cm.exception)

    def action(self, msg, marker='. Next: `'):
        """The command `msg` ends with, after `marker`."""
        self.assertTrue(msg.endswith('`'), msg)
        at = msg.rfind(marker)
        self.assertNotEqual(at, -1, msg)
        return msg[at + len(marker):-1]

    def words(self, command):
        """`command`'s words after the kit tool and `-C` this checkout."""
        self.assertTrue(command.startswith(self.cmd + ' '), command)
        return shlex.split(command[len(self.cmd) + 1:])

    def branch_with(self, branch, *paths):
        self.repo.git('checkout', '-q', '-b', branch)
        for p in paths:
            self.repo.write(p, 'x\n')
        self.repo.git('add', '-A')
        self.repo.git('commit', '-q', '-m', 'work on %s' % branch)
        self.repo.git('checkout', '-q', '-f', 'main')

    def state(self, rid):
        return self.get(rid).get('state')

    def context(self, branch=BRANCH, **kw):
        self.ctx = pmod.Context(self.store, self.repo.root, branch=branch, today=TODAY, **kw)


class Renderer(Case):

    def test_a_command_names_the_callers_checkout_session_and_as(self):
        self.assertEqual(self.ctx.command('show', 'FOO'), self.cmd + ' show FOO')
        self.store.session = 'kit'
        self.ctx.caller = ('/given/checkout', 'kit/given')
        own = kitroot.command('backlog', '/given/checkout')
        self.assertEqual(self.ctx.command('show', 'FOO'),
                         own + ' --session kit --as kit/given show FOO')
        self.assertEqual(self.ctx.command('pull', 'FOO', as_branch='kit/b', session=None),
                         own + ' --as kit/b pull FOO')

    def test_words_are_quoted_and_placeholders_kept(self):
        self.assertEqual(pmod.shell_word('kit/a-b_c.py'), 'kit/a-b_c.py')
        self.assertEqual(pmod.shell_word('a b'), "'a b'")
        self.assertEqual(pmod.shell_word('docs/**'), "'docs/**'")
        self.assertEqual(pmod.shell_word(''), "''")
        self.assertEqual(pmod.shell_word(pmod.WHY), '"<why>"')
        self.assertEqual(pmod.shell_word('<branch>'), '<branch>')
        self.assertIsNone(pmod.shell_word("it's"))
        self.assertIsNone(self.ctx.command('close', 'FOO', '--reason', "it's done"))


class NotOpen(Case):

    def test_a_batch_hold_names_the_lift(self):
        self.seed(priced('FOO', batch='kit/other'))
        msg = self.refused('pull', 'FOO')
        self.assertTrue(msg.endswith('`%s set FOO --unset batch`' % self.cmd), msg)

    def test_a_met_end_is_unblocked_one_member_at_a_time(self):
        self.seed(priced('FOO', state='blocked', blocked_on=['deliberate', 'item:BAR'],
                         until='deliberate date:2026-10-01 reached'), priced('BAR', '3'))
        words = self.words(self.action(self.refused('pull', 'FOO')))
        self.assertEqual(words, ['unblock', 'FOO', '--on', 'deliberate', '--reason',
                                 'date:2026-10-01 reached'])
        self.verb('unblock', 'FOO', on=words[3], reason=words[5])
        self.assertEqual(self.get('FOO').all('blocked_on'), ['item:BAR'])
        # one unblock clears only its member: the next refusal names the next member's action
        words = self.words(self.action(self.refused('pull', 'FOO')))
        self.assertEqual(words, ['pull', 'BAR'])
        self.verb(*words)
        self.assertEqual(self.state('BAR'), 'pulled')

    def test_an_owner_hold_waits_on_the_hub_id_its_until_cites(self):
        self.seed(priced('FOO', state='blocked', blocked_on='owner', owner_ask='Q-5 first',
                         until='owner question:Q-5 answered'))
        msg = self.refused('pull', 'FOO')
        self.assertTrue(msg.endswith('. Next: `%s questions show Q-5`' % kitroot.command('hub')),
                        msg)
        self.assertNotIn('--on owner', self.action(msg))

    def test_an_owner_hold_citing_nothing_is_shown(self):
        self.seed(priced('FOO', state='blocked', blocked_on='owner', owner_ask='a plain question'))
        self.assertEqual(self.words(self.action(self.refused('pull', 'FOO'))), ['show', 'FOO'])

    def test_a_retired_hold_is_shown(self):
        self.seed(rec('MIN', priority='-1', priority_by='-'))
        msg = self.refused('pull', 'MIN')
        self.assertIn('retired owner hold', msg)
        self.assertEqual(self.words(self.action(msg)), ['show', 'MIN'])

    def test_a_parked_record_is_unparked(self):
        self.seed(priced('FOO', state='parked', parked_at='2026-10-01', q='Q-101'))
        self.assertEqual(self.words(self.action(self.refused('pull', 'FOO'))), ['unpark', 'FOO'])

    def test_a_review_mark_names_the_clear(self):
        self.seed(priced('FOO', review='hub 2026-10-01'))
        msg = self.refused('pull', 'FOO')
        self.assertTrue(msg.endswith('`%s clear-review FOO --reason "<why>"`' % self.cmd), msg)

    def test_a_short_closed_members_reason_is_left_to_the_runner(self):
        # "AB closed" is under MIN_REASON, so `unblock` would refuse it as the reason. A close
        # clears its own dependents, so FOO is seeded after it (a hold the close did not reach).
        self.seed(priced('AB', '3', state='pulled', pulled_at=TODAY, pulled_by=BRANCH))
        self.verb('close', 'AB', 'its work landed on main')
        self.seed(priced('FOO', state='blocked', blocked_on=['deliberate', 'item:AB']))
        msg = self.refused('pull', 'FOO')
        words = self.words(self.action(msg))
        self.assertEqual(words, ['unblock', 'FOO', '--on', 'item:AB', '--reason', '<why>'], msg)
        with self.assertRaises(Refusal):
            self.verb('unblock', 'FOO', on='item:AB', reason='AB closed')
        self.verb('unblock', 'FOO', on=words[3], reason='AB closed on main today')
        self.assertEqual(self.get('FOO').all('blocked_on'), ['deliberate'])

    def test_an_unmet_item_requirement_is_pulled_first(self):
        self.seed(priced('FOO', '1', requires='item:BAR'), priced('BAR', '3'))
        self.assertEqual(self.words(self.action(self.refused('pull', 'FOO'))), ['pull', 'BAR'])

    def test_any_other_unmet_requirement_is_shown(self):
        self.seed(priced('FOO', requires='item:NOPE'))
        self.assertEqual(self.words(self.action(self.refused('pull', 'FOO'))), ['show', 'FOO'])


class Collisions(Case):

    def test_a_scope_collision_drops_the_hit_members_and_then_pulls(self):
        self.seed(held('HOLD', 'kitlib/backlog/**'),
                  priced('FOO', scope=['kitlib/backlog/scope.py', 'docs/foo.md']))
        msg = self.refused('pull', 'FOO', reason='the owner wants it today')
        self.assertIn('collides with a live pull', msg)
        words = self.words(self.action(msg))
        self.assertEqual(words, ['set', 'FOO', '--drop-scope', 'kitlib/backlog/scope.py'])
        self.verb('set', 'FOO', [], drop_scope=[words[3]])
        self.verb('pull', 'FOO')
        self.assertEqual(self.state('FOO'), 'pulled')

    def test_a_pull_outside_the_offer_ends_with_its_rows_action(self):
        self.seed(held('HOLD', 'kitlib/backlog/**'),
                  priced('FOO', scope=['kitlib/backlog/scope.py', 'docs/foo.md']))
        msg = self.refused('pull', 'FOO')
        self.assertIn('is not in `next`\'s offer', msg)
        self.assertEqual(self.words(self.action(msg)),
                         ['set', 'FOO', '--drop-scope', 'kitlib/backlog/scope.py'])

    def test_every_member_hit_lists_the_orphans(self):
        self.seed(held('HOLD', 'kitlib/backlog/**'), priced('FOO', scope='kitlib/backlog/scope.py'))
        msg = self.refused('pull', 'FOO', reason='the owner wants it today')
        self.assertEqual(self.words(self.action(msg)), ['list', '--orphans'])

    def test_a_resource_only_collision_lists_the_orphans(self):
        self.context(resources={'dev-clone': 1})
        self.seed(held('X', 'area/x/**', uses='dev-clone'), priced('FOO', uses='dev-clone'))
        msg = self.refused('pull', 'FOO', reason='the owner wants it today')
        self.assertIn('dev-clone', msg)
        self.assertEqual(self.words(self.action(msg)), ['list', '--orphans'])

    def test_a_scope_and_a_resource_collision_together_are_shown(self):
        # dropping the hit scope member alone would leave the resource collision
        self.context(resources={'dev-clone': 1})
        self.seed(held('HOLD', 'kitlib/backlog/**', uses='dev-clone'),
                  priced('FOO', scope=['kitlib/backlog/scope.py', 'docs/foo.md'],
                         uses='dev-clone'))
        msg = self.refused('pull', 'FOO', reason='the owner wants it today')
        self.assertIn('dev-clone', msg)
        self.assertIn('kitlib/backlog/scope.py', msg)
        self.assertEqual(self.words(self.action(msg)), ['show', 'FOO'])

    def test_a_pull_past_the_cap_is_offered_the_top_pull(self):
        self.context(cap=1)
        self.seed(priced('OFF', '1'), priced('LATE', '3'))
        msg = self.refused('pull', 'LATE')
        self.assertEqual(self.words(self.action(msg)), ['pull', 'OFF'])

    def test_a_narrowing_of_a_live_pull_is_a_leads_pull(self):
        self.repo.write('brain/b.py', 'x\n')       # tracked at main: the part HOLD gives up
        self.repo.git('add', '-A')
        self.repo.git('commit', '-q', '-m', 'brain/b.py on main')
        tree =self.repo.worktree('n', HOLDER + '-n')    # the holder's tree: its dirty paths
        self.repo.write('brain/a.py', 'x\n', root=tree)
        self.repo.git('add', '-A', cwd=tree)
        self.repo.git('commit', '-q', '-m', 'work on the holder', cwd=tree)
        self.seed(held('HOLD', 'brain/**', by=HOLDER + '-n', body='## Files\n\n- `brain/a.py`'),
                  priced('FOO', '3', scope='brain/b.py'))
        msg = self.refused('pull', 'FOO')
        self.assertIn('(NARROWS)', msg)
        self.assertEqual(self.words(self.action(msg, '; a lead runs `')), ['pull', 'FOO'])


class LiveHitPairs(unittest.TestCase):
    """plan_narrow.live_hits' `pairs` out-list, and the actions suggest.collision reads off it."""

    def pulled(self, rid, scope):
        return parse(stem=rid, id=rid, scope=scope, state='pulled', pulled_at=TODAY,
                     pulled_by=HOLDER, priority='2', priority_by='agent')

    def setUp(self):
        self.ctx = pmod.Context(mock.Mock(session=None), '/checkout', branch=BRANCH, today=TODAY)
        self.show = kitroot.command('backlog', '/checkout') + ' show FOO'

    def test_pairs_name_each_hit_and_none_for_an_uncomparable_pull(self):
        holding = [self.pulled('BAD', 'kitlib/*.py'), self.pulled('OK', 'docs/**')]
        pairs = []
        hits = plan_narrow.live_hits(['kitlib/backlog/plan.py', 'docs/a.md'], holding, pairs=pairs)
        self.assertEqual(hits, plan_narrow.live_hits(['kitlib/backlog/plan.py', 'docs/a.md'],
                                                     holding))
        self.assertEqual(pairs, [None, ('docs/a.md', 'docs/**')])
        foo = parse(id='FOO', scope=['kitlib/backlog/plan.py', 'docs/a.md'])
        self.assertEqual(suggest.collision(self.ctx, foo, pairs, []), self.show)

    def test_a_hit_member_the_record_does_not_hold_as_written_is_shown(self):
        # a narrowed pull's keep: the hit member is no literal `scope:` line of the record
        foo = parse(id='FOO', scope=['kitlib/x/**', 'docs/a.md'])
        self.assertEqual(suggest.collision(self.ctx, foo, [('kitlib/x/a.py', 'kitlib/**')], []),
                         self.show)
        self.assertEqual(suggest.drop(self.ctx, parse(id='FOO', scope=["docs/it's.md", 'a.md']),
                                      ["docs/it's.md"]), self.show)
        self.assertTrue(suggest.collision(self.ctx, foo, [], ['dev-clone']).endswith(
            ' list --orphans'))
        self.assertEqual(suggest.collision(self.ctx, foo, [('docs/a.md', 'docs/**')],
                                           ['dev-clone']), self.show)

    def test_an_unquotable_as_branch_never_prints_none(self):
        # every word of these actions but the `--as` is plain: each falls back to a bare `show`
        # (or `next`), which reads no branch
        self.ctx.caller = ('/checkout', "kit/it's")
        bare = kitroot.command('backlog', '/checkout')
        foo = parse(id='FOO', scope=['docs/a.md'])
        offer = mock.Mock(rec=foo)
        self.assertEqual(suggest.top(self.ctx, []), bare + ' next')
        self.assertEqual(suggest.top(self.ctx, [offer]), bare + ' show FOO')
        self.assertEqual(suggest.pull(self.ctx, 'FOO'), bare + ' show FOO')
        self.assertEqual(suggest.orphans(self.ctx, 'FOO'), bare + ' show FOO')
        self.assertEqual(suggest.collision(self.ctx, foo, [], ['dev-clone']), bare + ' show FOO')
        self.assertEqual(suggest.drop(self.ctx, foo, ['docs/a.md']), bare + ' show FOO')
        late = omod.PassedOver(foo, 2, 'not reached', kind='not reached')
        self.assertEqual(suggest.row(self.ctx, None, late, []), bare + ' next')


class Fold(Case):

    def test_one_holder_branch_is_a_leads_pull_as_that_branch(self):
        self.branch_with(HOLDER + '-f', 'kitlib/x/a.py')
        self.repo.git('branch', '-D', HOLDER)
        self.seed(held('HOLD', 'docs/held.md', by=HOLDER + '-f'),
                  priced('FOO', scope='kitlib/x/**'))
        msg = self.refused('pull', 'FOO')
        self.assertIn('its scope overlaps the work of %s-f' % HOLDER, msg)
        words = self.words(self.action(msg, '. A lead runs `'))
        self.assertEqual(words, ['--as', HOLDER + '-f', 'pull', 'FOO'])
        self.context(branch=words[1])
        self.verb(*words[2:])
        self.assertEqual(self.get('FOO').get('pulled_by'), HOLDER + '-f')

    def test_several_branches_or_a_remote_label_are_shown(self):
        # suggest.fold reads only the snapshot's readable records
        fake = mock.Mock(readable=[parse(id='H', state='pulled', pulled_by='kit/a',
                                         pulled_at=TODAY)])
        show = self.cmd + ' show FOO'
        self.assertEqual(suggest.fold(self.ctx, fake, 'FOO', ['kit/a', 'kit/b']), (show, False))
        self.assertEqual(suggest.fold(self.ctx, fake, 'FOO', ['origin/kit/a']), (show, False))
        self.assertEqual(suggest.fold(self.ctx, fake, 'FOO', ['kit/a']),
                         (self.cmd + ' --as kit/a pull FOO', True))


class Takeover(Case):

    def setUp(self):
        super().setUp()
        self.store.session = 'kit'

    def pulled(self, rid, by, session='kit', **over):
        return priced(rid, state='pulled', pulled_at=EARLIER, pulled_by=by, session=session,
                      **over)

    def land(self, branch):
        self.repo.git('checkout', '-q', '-b', branch)
        self.repo.write('landed/%s.txt' % branch.replace('/', '-'), 'x\n')
        self.repo.commit('work', 'landed')
        self.repo.git('checkout', '-q', 'main')
        when = '%sT12:00:00+0000' % EARLIER
        with mock.patch.dict(os.environ, GIT_COMMITTER_DATE=when, GIT_AUTHOR_DATE=when):
            self.repo.git('merge', '-q', '--no-ff', '-m', 'Merge %s: its summary' % branch,
                          branch)
        self.repo.git('branch', '-D', branch)

    def test_a_landed_dead_pull_is_closed(self):
        self.land(GONE)
        for session in ('other', 'kit'):        # busy, then the landed refusal
            with self.subTest(session=session):
                self.seed(self.pulled('DEAD', GONE, session=session))
                words = self.words(self.action(self.refused('pull', 'DEAD')))
                self.assertEqual(words[:5], ['--session', 'kit', 'close', 'DEAD', '--reason'])
                self.assertRegex(words[5], r'^landed in [0-9a-f]{7,} Merge %s: ' % GONE)
        self.verb('close', 'DEAD', words[5])
        self.assertIsNone(self.get('DEAD'))

    def test_a_dead_pull_of_another_session_is_released(self):
        self.seed(self.pulled('DEAD', GONE, session='other'))
        words = self.words(self.action(self.refused('pull', 'DEAD')))
        self.assertEqual(words, ['--session', 'kit', 'release', 'DEAD', '--reason', '<why>'])
        self.verb('release', 'DEAD', 'its session ended')
        self.assertEqual(self.state('DEAD'), 'open')

    def test_a_branch_probe_that_fails_is_shown(self):
        self.seed(self.pulled('DEAD', GONE))
        with mock.patch.object(omod, 'live_branches', return_value=(None, 'git failed')):
            words = self.words(self.action(self.refused('pull', 'DEAD')))
        self.assertEqual(words, ['--session', 'kit', 'show', 'DEAD'])


class Stopping(Case):
    """stop_pull's refusals: the holder's own form, or the release once the quiet bar lifts."""

    def setUp(self):
        super().setUp()
        self.store.session = 'kit-a'
        self.ctx.liveness = lambda b: LIVE
        self.seed(priced('FOO', state='pulled', pulled_at=TODAY, pulled_by=HOLDER))

    def test_a_live_pull_names_its_holders_release_and_it_runs(self):
        msg = self.refused('release', 'FOO', 'done with it')
        self.assertIn('Its holder releases it: from that branch, or as that branch', msg)
        words = self.words(self.action(msg, 'from any checkout: `'))
        self.assertEqual(words, ['--as', HOLDER, 'release', 'FOO', '--reason', '<why>'])
        self.context(branch=words[1])
        self.verb('release', 'FOO', 'done with it')
        self.assertEqual(self.state('FOO'), 'open')

    def test_the_quiet_bar_suggests_the_release_after_it_lifts(self):
        bar = TimeBar('active 1.0 h ago (newest: x), under the 4 h quiet bar: 3.0 h left, retry '
                      'after 2026-10-07 18:00', '2026-10-07 18:00')
        self.ctx.quiet = lambda b, main: (bar, None)
        msg = self.refused('release', 'FOO', 'done with it')
        self.assertIn('Not a quiet release either: %s. Retry after 2026-10-07 18:00: `' % bar, msg)
        self.assertEqual(self.words(self.action(msg, 'Retry after 2026-10-07 18:00: `')),
                         ['--session', 'kit-a', 'release', 'FOO', '--reason', '<why>'])

    def test_any_other_quiet_refusal_names_the_holders_form(self):
        self.ctx.quiet = lambda b, main: ('the tree is locked with `git worktree lock`: x', None)
        msg = self.refused('release', 'FOO', 'done with it')
        self.assertIn('Not a quiet release either: the tree is locked', msg)
        self.assertNotIn('Retry after', msg)
        self.assertEqual(self.words(self.action(msg, 'from any checkout: `')),
                         ['--as', HOLDER, 'release', 'FOO', '--reason', '<why>'])


class CallerOfAWorktree(unittest.TestCase):
    """opener.open_store from a linked worktree under `--as`: the store is the PM data
    worktree's live one, but a suggested command repeats the caller's own -C and `--as`
    (Context.caller), so it runs from where the refused command ran."""

    # the live store in the PM data worktree, FOO pulled by kit/wk, and the worktree wk
    setUp = livestore.WorktreeLiveStore.setUp

    def test_a_refusal_names_the_worktree_and_the_as_branch(self):
        ctx = opener.open_store(self.wt, fetch=False, branch='kit/other', probes=opener.NO_PROBES)
        self.assertNotEqual(os.path.normcase(ctx.root), os.path.normcase(self.wt))
        with self.assertRaises(Refusal) as cm:
            ctx.store.write(lambda s: pull_branch.plan_pull(s, ctx, 'FOO'))
        msg = str(cm.exception)
        own = kitroot.command('backlog', self.wt)
        self.assertIn('`%s --as kit/other ' % own, msg)


class Rows(Case):
    """`next`: every passed-over row ends with `-> next: <command>`, one per kind."""

    def test_every_kind_of_row_carries_its_action(self):
        self.context(resources={'dev-clone': 1})
        self.branch_with('kit/folder', 'kitlib/x/a.py')
        self.seed(held('HOLD', 'kitlib/backlog/**', uses='dev-clone'),
                  held('HOLD2', 'docs/held.md', by='kit/folder'),
                  priced('BAT', '1', batch='kit/other'),
                  priced('SCO', '1', scope=['kitlib/backlog/scope.py', 'docs/sco.md']),
                  priced('CAP', '1', uses='dev-clone'),
                  priced('REQ', '1', requires='item:BAR'),
                  priced('FLD', '1', scope='kitlib/x/**'),
                  priced('OFF', '2'), priced('BAR', '3'))
        out = []
        views.next_lines(self.ctx, self.store.load(), out.append, cap=1)
        rows = {line.split()[2]: line for line in out if line.startswith('  passed over ')}
        want = {'BAT': ['set', 'BAT', '--unset', 'batch'],
                'SCO': ['set', 'SCO', '--drop-scope', 'kitlib/backlog/scope.py'],
                'CAP': ['list', '--orphans'],
                'REQ': ['pull', 'BAR'],
                'FLD': ['--as', 'kit/folder', 'pull', 'FLD'],
                'BAR': ['pull', 'OFF']}
        self.assertEqual(sorted(rows), sorted(want), out)
        for rid, words in want.items():
            with self.subTest(rid=rid):
                self.assertIn(' -> next: `', rows[rid])
                self.assertEqual(self.words(self.action(rows[rid], ' -> next: `')), words)

    def test_a_row_of_no_known_kind_is_shown(self):
        p = omod.PassedOver(parse(id='FOO'), 1, 'scope undecidable, so this is a collision: x')
        self.assertEqual(suggest.row(self.ctx, None, p, []), self.cmd + ' show FOO')
        late = omod.PassedOver(parse(id='FOO'), 2, 'not reached', kind='not reached')
        self.assertEqual(suggest.row(self.ctx, None, late, []), self.cmd + ' next')


if __name__ == '__main__':
    unittest.main()
