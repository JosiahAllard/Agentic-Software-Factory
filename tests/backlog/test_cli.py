"""tools/backlog.py's arguments, output and exit codes, against a temp repository with a bare remote
and a temp home (no machine config unless a test writes one). The tool's main(argv) runs in this
process (tests/inproc.py) with the env a child would get; test_a_record_through_its_life and
test_bad_arguments_exit_2 run it as a real subprocess, so the process boundary stays covered."""
import json
import os
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from kitlib.backlog import opener
from kitlib.backlog import orphans
from kitlib.backlog import record as rmod
from kitlib.backlog import store as smod
from kitlib.backlog import store_ref
from kitlib.backlog.errors import Refusal
from kitlib.fs import writelock
from kitlib.worktree import classify, quiet
from tests.backlog import ownertree
from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.backlog.helpers import ADD_FLAGS, TODAY, kit_json_ref, priced
from tests import inproc
from tests.gitfixture import TempRepo, fixture_env, rmtree
from kitlib.config import user as kuser

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                    'tools', 'backlog.py')
BACKLOG = inproc.load_tool('backlog')


class Cli(unittest.TestCase):

    def setUp(self):
        # the store these writes go to is named: .kit.json committed once, in the template
        self.repo = TempRepo(bare_remote=True, prepare=kit_json_ref,
                             prepare_key='test_cli.Cli.kit_json_ref')
        self.addCleanup(self.repo.cleanup)
        home = self.home = tempfile.mkdtemp(prefix='kit-home-')
        self.addCleanup(rmtree, home)
        self.env = fixture_env({'USERPROFILE': home, 'HOME': home})

    def run_tool(self, *args):
        """backlog.py's main(argv) in this process: (exit code, stdout + stderr)."""
        rc, out, err = inproc.run_main(BACKLOG.main, ['-C', self.repo.root] + list(args),
                                       self.env, self.repo.root)
        return rc, out + err

    def run_process(self, *args):
        """backlog.py as a real child process: (exit code, stdout + stderr)."""
        p = subprocess.run(ownertree.argv(TOOL, '-C', self.repo.root, *args),
                           capture_output=True, text=True, encoding='utf-8', env=self.env,
                           timeout=120)
        return p.returncode, p.stdout + p.stderr

    def ok(self, *args):
        rc, out = self.run_tool(*args)
        self.assertEqual(rc, 0, out)
        return out

    def test_a_record_through_its_life(self):
        self.run_tool = self.run_process      # the process boundary: every call a real child
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--priority', '2', '--priority-by', 'agent', '--effort', 's')
        self.repo.git('checkout', '-b', 'tools/wk')
        out = self.ok('next')
        self.assertIn('FOO', out)
        self.assertTrue(out.startswith('BACKLOG '), out)
        self.assertIn('pulled_by:  tools/wk', self.ok('pull', 'FOO'))
        rc, out = self.run_tool('landable', 'tools/wk')
        self.assertEqual(rc, 0, out)         # its landing closes FOO in the ref store
        self.assertIn('  closes FOO, which it holds pulled (a slice branch needs a '
                      '`Part-of: FOO` line)', out)
        self.ok('close', 'FOO', '--reason', 'the work is finished')
        rc, out = self.run_tool('landable', 'tools/wk')
        self.assertEqual(rc, 0, out)
        rc, out = self.run_tool('show', 'FOO')
        self.assertEqual(rc, 0, out)
        self.assertIn('ENDED: FOO is no longer in', out)
        self.assertEqual(self.repo.git('status', '--porcelain'), '')
        log = self.repo.git('log', '--format=%s', smod.STORE_REF)
        self.assertEqual(log.split('\n')[0], 'closes FOO: the work is finished')

    def test_a_write_behind_another_local_writer_says_it_waits_then_writes(self):
        with mock.patch.dict(os.environ, self.env, clear=True):
            lock = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF,
                                        smod.STORE_REF).lock_path()
        taken, done = threading.Event(), threading.Event()

        def hold():
            with writelock.locked(lock, 5):
                taken.set()
                done.wait(30)
        t = threading.Thread(target=hold, daemon=True)
        t.start()
        self.addCleanup(t.join, 30)
        self.addCleanup(done.set)
        self.assertTrue(taken.wait(30))
        threading.Timer(0.5, done.set).start()
        out = self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py',
                      *ADD_FLAGS)
        first = out.split('\n')[0]
        self.assertTrue(first.startswith('waiting for the backlog store lock held by pid %d since '
                                         % os.getpid()), out)
        self.assertTrue(first.endswith('(up to %s s)' % smod.LOCK_WAIT), out)
        self.assertEqual(out.count('waiting for'), 1, out)
        self.assertIn('FOO', self.repo.git('ls-tree', '-r', '--name-only', smod.STORE_REF))

    def test_a_pull_in_the_main_checkout_is_refused_and_as_a_branch_pulls(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--priority', '2', '--priority-by', 'agent', '--effort', 's')
        tip = self.repo.git('ls-remote', 'origin', smod.STORE_REF)
        rc, out = self.run_tool('pull', 'FOO')
        self.assertEqual(rc, 2, out)
        self.assertTrue(out.startswith('REFUSED: '), out)
        self.assertIn('--as <branch>', out)
        self.assertEqual(self.repo.git('ls-remote', 'origin', smod.STORE_REF), tip)
        self.assertIn('pulled_by:  tools/wk', self.ok('--as', 'tools/wk', 'pull', 'FOO'))

    def test_next_and_pull_agree_on_a_record_the_branch_already_holds(self):
        # The branch holds a/**. X (p1) overlaps it and docs/y.md; Y (p2) is docs/y.md.
        for rid, prio, scopes in (('HELD', '3', ('a/**',)), ('X', '1', ('a/x.py', 'docs/y.md')),
                                  ('Y', '2', ('docs/y.md',))):
            scope_args = [a for s in scopes for a in ('--scope', s)]
            self.ok('add', rid, '--summary', 'a thing to do', *(scope_args + list(ADD_FLAGS)))
            self.ok('set', rid, '--priority', prio, '--priority-by', 'agent', '--effort', 's')
        self.repo.git('branch', 'tools/wk')
        self.ok('--as', 'tools/wk', 'pull', 'HELD', '--reason', 'the branch starts with this one')
        plain = self.ok('next')                      # the main checkout: no branch bundles
        self.assertIn('passed over X', plain)
        # X waits only on the live pull HELD, so it still reserves docs/y.md: Y waits behind it.
        self.assertIn('passed over Y (rank 3): scope docs/y.md collides with docs/y.md already '
                      'taken by X (waiting on HELD on tools/wk)', plain)
        mine = self.ok('--as', 'tools/wk', 'next')   # as the branch: X bundles onto it
        self.assertIn('passed over Y', mine)
        self.assertNotIn('passed over X', mine)
        self.assertIn('tools/wk', mine)
        # Neither `next` offers Y, and `pull` agrees: a plain pull of Y is refused.
        rc, out = self.run_tool('--as', 'tools/wk', 'pull', 'Y')
        self.assertEqual(rc, 2, out)
        self.assertTrue(out.startswith('REFUSED: '), out)
        self.assertIn('already taken by X', out)

    def test_a_bad_scope_on_another_branchs_pull_fails_next_and_pull_alike(self):
        # `add` refuses `a/*.py`, so the live pull is seeded through the library.
        self.repo.git('branch', 'tools/other')
        with mock.patch.dict(os.environ, self.env, clear=True):
            backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
            store = smod.Store(backend, rmod.Rules())
            backend.publish(store.load(), dict(
                priced('HOLD', state='pulled', pulled_at=TODAY, pulled_by='tools/other',
                       scope='a/*.py'), **priced('Y', scope='docs/y.md')), 'seed\n')
        for args in (('--as', 'tools/wk', 'next'), ('next',), ('--as', 'tools/wk', 'pull', 'Y')):
            rc, out = self.run_tool(*args)
            self.assertEqual(rc, 1, (args, out))
            self.assertIn('ERROR: `next` cannot compute an offer: an in-flight record has '
                          '`scope: a/*.py`', out, args)

    def test_a_pull_whose_worktree_went_dead_is_blocked_through_the_worktrees_probes(self):
        # tools/backlog.py opens the store with quiet.PROBES: with none, the holder's branch
        # would count as live and this block would be refused.
        other = 'tools/other'
        path = self.repo.worktree('other', other)
        self.repo.write('w.txt', 'work\n', root=path)
        self.repo.commit('work', 'w.txt', cwd=path)
        with mock.patch.dict(os.environ, self.env, clear=True):
            backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
            store = smod.Store(backend, rmod.Rules())
            backend.publish(store.load(), priced('FOO', state='pulled', pulled_at=TODAY,
                                                 pulled_by=other), 'seed\n')
        later = time.time() + 3 * 24 * 3600        # days on, nothing has touched the worktree
        run_probes = classify.run_probes           # no machine lock or process scan on this host
        with mock.patch.object(classify, 'time', types.SimpleNamespace(time=lambda: later)), \
                mock.patch.object(classify, 'run_probes', lambda ctx, machine, procs: run_probes(
                    ctx, lambda: ([], None), lambda: (([], 0, 1), None))):
            rc, out = self.run_tool('block', 'FOO', '--on', 'condition', '--until',
                                    'date:2099-01-01 reached', '--reason', 'its tree went quiet')
        self.assertEqual(rc, 0, out)
        self.assertIn('its worktree is dead', out)
        self.assertIn('blocked', self.ok('show', 'FOO'))

    def test_refusals_exit_2_and_write_nothing(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        tip = self.repo.git('ls-remote', 'origin', smod.STORE_REF)
        for args in (('set', 'FOO', '--priority-ruling', 'x'),
                     ('add', 'FOO', '--summary', 'again', '--scope', 'tools/y.py', *ADD_FLAGS),
                     ('add', 'BAR', '--summary', 'bad', '--scope', '*.py', *ADD_FLAGS),
                     ('pull', 'FOO'),
                     ('block', 'FOO', '--on', 'item:NOPE')):
            rc, out = self.run_tool(*args)
            self.assertEqual(rc, 2, (args, out))
            self.assertRegex(out, r'^(REFUSED|USAGE): ', args)
        self.assertEqual(self.repo.git('ls-remote', 'origin', smod.STORE_REF), tip)

    def test_bad_arguments_exit_2(self):
        for args in (('add', 'FOO'), ('frobnicate',), ('release', 'FOO'), ('retire', 'FOO')):
            rc, out = self.run_process(*args)
            self.assertEqual(rc, 2, (args, out))

    def test_retire_takes_no_owner_words_and_no_ruling(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        tip = self.repo.git('ls-remote', 'origin', smod.STORE_REF)
        for flag in ('--owner-said', '--ruling'):
            rc, out = self.run_tool('retire', 'FOO', '--why', 'no longer wanted at all', flag, 'x')
            self.assertEqual(rc, 2, out)
            self.assertIn('USAGE: unrecognized arguments: %s' % flag, out)
        self.assertEqual(self.repo.git('ls-remote', 'origin', smod.STORE_REF), tip)
        self.assertEqual(self.run_tool('show', 'FOO')[0], 0)

    def test_release_returns_the_callers_pull_to_open(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--priority', '2', '--priority-by', 'agent', '--effort', 's')
        self.repo.git('checkout', '-b', 'tools/wk')
        self.ok('pull', 'FOO')
        out = self.ok('release', 'FOO', '--reason', 'not this branch after all')
        self.assertIn('RELEASED FOO - state: pulled -> open', out)
        self.assertIn('was pulled_by: tools/wk\n', out)
        shown = self.ok('show', 'FOO')
        self.assertIn('state: open', shown)
        self.assertNotIn('pulled_by', shown)
        log = self.repo.git('log', '--format=%s', smod.STORE_REF)
        self.assertEqual(log.split('\n')[0],
                         'backlog: release FOO from tools/wk: not this branch after all')

    def test_a_design_pull_through_the_tool_then_its_claim(self):
        """`pull --design` reaches plan_claim through the tool's planner (pull_branch.plan_pull),
        and the branch's plain re-pull claims the scope (docs/backlog.md "Design pulls")."""
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--priority', '2', '--priority-by', 'agent', '--effort', 's')
        self.repo.git('checkout', '-b', 'tools/wk')
        out = self.ok('pull', 'FOO', '--design')
        self.assertIn('claims no scope until this branch pulls it again', out)
        self.assertRegex(self.ok('show', 'FOO'), r'design: [0-9a-f]{40}')
        out = self.ok('pull', 'FOO')
        self.assertIn('CLAIMED FOO - design pull -> build pull on tools/wk', out)
        shown = self.ok('show', 'FOO')
        self.assertRegex(shown, r'design_base: [0-9a-f]{40}')
        self.assertNotRegex(shown, r'\ndesign: ')

    def test_retire_deletes_the_record_and_frees_its_dependents(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('add', 'BAR', '--summary', 'another thing', '--scope', 'docs/y.md', *ADD_FLAGS)
        self.ok('block', 'BAR', '--on', 'item:FOO')
        out = self.ok('retire', 'FOO', '--why', 'no longer wanted at all')
        self.assertIn('RETIRED FOO', out)
        rc, out = self.run_tool('show', 'FOO')
        self.assertEqual(rc, 0, out)
        self.assertIn('ENDED: FOO is no longer in', out)
        shown = self.ok('show', 'BAR')
        self.assertIn('blocked_on: -', shown)
        self.assertIn('state: open', shown)
        log = self.repo.git('log', '--format=%s', smod.STORE_REF)
        self.assertEqual(log.split('\n')[0], 'retires FOO: no longer wanted at all')

    def test_set_flags_take_underscored_and_dashed_spellings(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--priority', '3', '--priority_by', 'agent')
        self.ok('set', 'FOO', '--priority-by', 'agent', '--priority', '4')
        self.assertIn('priority: 4', self.ok('show', 'FOO'))

    def test_set_add_and_drop_scope_edit_the_list_through_the_tool(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py',
                '--scope', 'tools/y.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--drop-scope', 'tools/x.py')
        self.ok('set', 'FOO', '--add-scope', 'tools/z.py')
        shown = self.ok('show', 'FOO')
        self.assertIn('tools/y.py', shown)
        self.assertIn('tools/z.py', shown)
        self.assertNotIn('tools/x.py', shown)

    def test_check_and_the_list_filters(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('add', 'BAR', '--summary', 'another thing', '--scope', 'docs/y.md', *ADD_FLAGS)
        self.ok('block', 'BAR', '--on', 'item:FOO')
        self.assertIn('GREEN', self.ok('check'))
        self.assertIn('BAR', self.ok('list', '--blocked', '--on', 'item:FOO'))
        self.ok('add', 'BAZ', '--summary', 'a third thing', '--scope', 'tools/z.py', *ADD_FLAGS)
        out = self.ok('list', '--needs-priority')
        self.assertLess(out.index('BAZ'), out.index('FOO'))
        self.assertNotIn('BAR', out)
        out = self.ok('list', '--area', 'docs')
        self.assertIn('BAR', out)
        self.assertNotIn('FOO', out)

    def test_next_ranks_and_tags_a_blocker_by_the_work_it_holds(self):
        # LOW (p4) holds TOP (p1): it ranks above MID (p2), and its row names what it unblocks.
        for rid, path in (('LOW', 'tools/a.py'), ('MID', 'tools/b.py'), ('TOP', 'tools/c.py'),
                          ('UNP', 'tools/d.py'), ('HELD', 'tools/e.py')):
            self.ok('add', rid, '--summary', 'thing %s' % rid, '--scope', path, *ADD_FLAGS)
        for rid, p in (('LOW', '4'), ('MID', '2'), ('TOP', '1'), ('HELD', '1')):
            self.ok('set', rid, '--priority', p, '--priority-by', 'agent')
        self.ok('block', 'TOP', '--on', 'item:LOW')
        self.ok('block', 'HELD', '--on', 'item:UNP')
        out = self.ok('next')
        nxt = out[out.index('NEXT ('):]
        self.assertLess(nxt.index('LOW'), nxt.index('MID'))
        self.assertIn('thing LOW  (unblocks 1, best p1: TOP)', nxt)
        # UNP (unpriced) holds HELD (p1): it is offered at p1, and needs no price to be
        self.assertIn('thing UNP  (unpriced; offered at p1 inherited from HELD (unblocks 1))', nxt)
        self.assertLess(nxt.index('UNP'), nxt.index('MID'))
        self.assertNotIn('UNP', self.ok('list', '--needs-priority'))

    def test_list_orphans_states_and_routes(self):
        def rec(i, branch, session='x'):
            fields = {'pulled_by': branch, 'pulled_session': session}
            return types.SimpleNamespace(id=i, get=fields.get)
        probed = []

        def liveness(branch):
            probed.append(branch)
            return (None, 't') if branch == 'dead' else ('process in tree', None)
        view = orphans.View(
            names={'bare', 'dead', 'busy', 'idle', 'far', 'main'},
            local={'bare', 'dead', 'busy', 'idle', 'main'}, on={'dead', 'busy', 'idle'}, main_on='main',
            bad={'bad name'}, liveness=liveness,
            idle=lambda b: (None, 9 * 3600.0) if b == 'idle' else ('active 1.0 h ago', None),
            info=lambda b, local: ('2026-11-07', 3 if local else 4), why='git said no')
        table = [(rec('A', 'gone'), r'^A  gone  session=x  no branch  -> backlog.py -C <checkout> release A --reason'),
                 (rec('B', 'bare'), r'^B  bare  last 2026-11-07  ahead 3  session=x  NO WORKTREE'
                                    r'  -> backlog.py -C <checkout> release B --reason .*refused unless quiet'),
                 (rec('B2', 'bare', None), r'session=none  NO WORKTREE  -> backlog.py -C <checkout> release B2 '
                                           r'--reason .*refused unless quiet'),
                 (rec('C', 'dead', None), r'session=none  NO LIVE AGENT  -> backlog.py -C <checkout> release C --reason'),
                 (rec('D', 'busy'), r'live: process in tree  -> backlog.py -C <checkout> release D .*quiet'),
                 (rec('D2', 'busy', None), r'live: process in tree  -> backlog.py -C <checkout> release D2 .*quiet'),
                 (rec('I', 'idle'), r'^I  idle  last 2026-11-07  ahead 3  session=x  IDLE 9.0 h'
                                    r'  -> backlog.py -C <checkout> release I --reason "<why>"$'),
                 (rec('I2', 'idle', None), r'session=none  IDLE 9.0 h  -> backlog.py -C <checkout> release I2 --reason "<why>"$'),
                 (rec('E', 'far'), r'ahead 4  session=x  remote only  -> ask its coordinator'),
                 (rec('F', 'main'), r'main checkout is on it  -> ask the owner \(hub.py questions add\)'),
                 (rec('G', 'bad name'), r'no branch name  -> ask its coordinator'),
                 (rec('H', ''), r'no branch name  -> ask its coordinator')]
        for r, want in table:
            self.assertRegex(orphans.render([r], view)[0], want)
        self.assertEqual(probed, ['dead', 'busy', 'busy', 'idle', 'idle'])      # only a branch with a worktree is probed
        gone = view._replace(on=None)
        self.assertRegex(orphans.render([rec('A', 'bare')], gone)[0],
                         r'unreadable: git said no  -> ask its coordinator')
        self.assertEqual(self.run_tool('list', '--orphans', '--area', 'docs')[0], 2)

    def test_list_orphans_reads_the_repository(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('set', 'FOO', '--priority', '2', '--priority-by', 'agent', '--effort', 's')
        self.assertNotIn('FOO', self.ok('list', '--orphans'))
        main = self.repo.git('branch', '--show-current')
        self.repo.git('checkout', '-b', 'tools/wk')
        self.ok('--session', 'kit-a', 'pull', 'FOO', '--reason', 'the test pulls it')
        self.assertRegex(self.ok('list', '--orphans'), r'FOO  tools/wk  .*main checkout is on it')
        self.repo.git('checkout', main)
        self.assertRegex(self.ok('list', '--orphans'),
                         r'FOO  tools/wk  last \d{4}-\d\d-\d\d  ahead \d+.*NO WORKTREE')
        tree = tempfile.mkdtemp(prefix='kit-wk-')
        self.addCleanup(rmtree, tree)
        self.repo.git('worktree', 'add', tree + os.sep + 'wk', 'tools/wk')
        self.repo.git('worktree', 'remove', '--force', tree + os.sep + 'wk')
        # the printed quiet release is a call that parses: a refusal or a release, never USAGE
        out = self.ok('list', '--orphans')
        self.assertIn('backlog.py -C <checkout> release FOO --reason', out)
        rc, said = self.run_tool('release', 'FOO', '--reason', 'the orphan check in a test')
        self.assertNotIn('USAGE', said)
        self.repo.git('worktree', 'add', tree + os.sep + 'wk', 'tools/wk')
        self.assertRegex(self.ok('list', '--orphans'), r'FOO  tools/wk  .*  (live: |NO LIVE AGENT)')

    def test_park_list_parked_and_unpark(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok('add', 'BAR', '--summary', 'another thing', '--scope', 'docs/y.md', *ADD_FLAGS)
        self.ok('set-status', 'FOO', 'parked', '--q', 'Q-002')
        self.assertRegex(self.ok('list', '--status', 'parked'), r'FOO .*\[q Q-002, parked 0d\]')
        self.ok('set-status', 'FOO', 'parked', '--q', 'Q-001')  # re-pointed on one
        out = self.ok('list', '--status', 'parked')
        self.assertRegex(out, r'FOO .*\[q Q-001, parked 0d\]')
        self.assertNotIn('BAR', out)
        self.assertIn('1 parked', out)
        out = self.ok('unpark', 'FOO')
        self.assertIn('UNPARKED FOO - state: open (was parked on Q-001)', out)
        shown = self.ok('show', 'FOO')
        self.assertIn('state: open', shown)
        self.assertNotIn('resume', shown)
        self.assertIn('GREEN', self.ok('check'))

    def test_an_invalid_record_on_the_ref_makes_check_red(self):
        self.ok('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
        snap = smod.Store(backend, rmod.Rules()).load()
        backend.publish(snap,{'BAD': 'id: BAD\nstate: open\n'}, 'hand edit\n')
        rc, out = self.run_tool('check')
        self.assertEqual(rc, 1, out)
        self.assertIn('RED', out)
        # a write is refused only for findings it adds, so the store can still be repaired
        rc, out = self.run_tool('add', 'BAZ', '--summary', 'more', '--scope', 'x/**', *ADD_FLAGS)
        self.assertEqual(rc, 0, out)

    def test_migrate_is_gone_and_exits_as_an_unknown_verb(self):
        """The one-shot store migration is removed: `migrate` is a usage error, and writes
        nothing."""
        for args in (('migrate',), ('migrate', '--dry-run')):
            with self.subTest(args):
                rc, out = self.run_process(*args)
                self.assertEqual(rc, 2, out)
                self.assertIn("invalid choice: 'migrate'", out)
        self.assertEqual(self.repo.git('ls-remote', 'origin', smod.STORE_REF), '')
        self.assertEqual(self.repo.git('status', '--porcelain'), '')


class RulingCitesUnchecked(unittest.TestCase):
    """A ledger the machine config names is never read by tools/backlog.py: `check` does not test
    a record's cited ruling against it, and no write takes a ruling: the role check decides an
    owner's price."""
    run_tool, run_process, ok = Cli.run_tool, Cli.run_process, Cli.ok  # Cli's sandbox only
    LEDGER = ('# Rulings ledger (test fixture)\n\n'
              '## R-9168 | 2026-09-25 08:08Z | kit | typed\n\nstand-in text\nItems: FOO\n\n'
              '## R-9007 | 2026-09-25 09:09Z | kit | typed\n\n'
              'Retired: superseded - replaced in the fixture (see -)\n')

    def setUp(self):
        Cli.setUp(self)
        self.ledger = os.path.join(self.home, 'rulings.md')
        with open(self.ledger, 'w', encoding='utf-8', newline='\n') as f:
            f.write(self.LEDGER)

    def configure(self, **extra):
        os.makedirs(os.path.dirname(kuser.config_file(self.home)), exist_ok=True)
        with open(kuser.config_file(self.home), 'w', encoding='utf-8') as f:
            json.dump(dict(ledger_path=self.ledger, **extra), f)

    def test_check_stays_green_over_cites_the_ledger_does_not_hold(self):
        # records an older tool priced with a cite: R-9999 is absent from the ledger, R-9007 retired
        with mock.patch.dict(os.environ, self.env, clear=True):
            backend = store_ref.RefBackend(self.repo.root, 'origin', smod.STORE_REF, smod.STORE_REF)
            store = smod.Store(backend, rmod.Rules())
            backend.publish(store.load(), dict(
                priced('FOO', priority='1', priority_by='owner', priority_ruling='R-9999',
                       scope='tools/foo.py'),
                **priced('BAR', priority='1', priority_by='owner', priority_ruling='R-9007',
                         scope='tools/bar.py')), 'seed\n')
        self.configure()
        # a real child: the machine config reaches backlog.py only through the env it inherits
        rc, out = self.run_process('--no-fetch', 'check')
        self.assertEqual(rc, 0, out)
        self.assertTrue(out.rstrip().endswith('GREEN'), out)
        self.assertNotIn('priority rulings', out)
        self.assertNotIn('hold rulings', out)

    def test_an_owner_price_takes_no_ruling(self):
        self.configure()
        self.ok('add', 'BAZ', '--summary', 'a thing to do', '--scope', 'tools/baz.py', *ADD_FLAGS)
        rc, out = self.run_tool('set', 'BAZ', '--priority', '2', '--priority-by', 'owner',
                                '--ruling', 'R-9999')
        self.assertEqual(rc, 2, out)
        self.assertIn('USAGE: unrecognized arguments: --ruling', out)
        self.ok('set', 'BAZ', '--priority', '2', '--priority-by', 'owner')
        shown = self.ok('show', 'BAZ')
        self.assertIn('priority_by: owner', shown)
        self.assertNotIn('priority_ruling', shown)


class OpenerProbes(unittest.TestCase):
    """The verbs that may stop another branch's pull open the store with the worktree's probes
    (kitlib.worktree.quiet PROBES), never with none: the opener is faked and stops main there."""

    def test_block_set_status_parked_and_release_open_with_the_worktrees_probes(self):
        home = tempfile.mkdtemp(prefix='kit-home-')
        self.addCleanup(rmtree, home)
        env = fixture_env({'USERPROFILE': home, 'HOME': home})
        seen = []

        def opened(root, fetch=True, session=None, branch=None, *, probes):
            seen.append(probes)
            raise Refusal('stopped at the opener')

        verbs = (['block', 'FOO', '--on', 'upstream:client', '--reason', 'its tree went quiet'],
                 ['set-status', 'FOO', 'parked'],
                 ['release', 'FOO', '--reason', 'its tree went quiet'])
        with mock.patch.object(opener, 'open_store', opened):
            for verb in verbs:
                rc, out, err = inproc.run_main(BACKLOG.main, ['-C', home, '--no-fetch'] + verb,
                                               env, home)
                self.assertEqual(rc, 2, out + err)
                self.assertIn('REFUSED: stopped at the opener', out + err)
        self.assertEqual(seen, [quiet.PROBES] * 3)


if __name__ == '__main__':
    unittest.main()
