"""The kit-git server (kitlib.kitmcp.git; docs/mcp-port.md F8): each tool gives what its CLI's
kitlib call gives on the same fixture - the same exit code and lines, and nothing written by a
refusal - and the tool's own checks (server.linked_worktree, the schema, the ceiling).

Parity: a refusal runs both calls on one state, which neither changes; a call that writes (a
commit, a merge) runs through the tool, the fixture is put back, and the kitlib call runs on the
same state, the lines compared with commit hashes masked.
"""
import json
import os
import re
import unittest

from kitlib import attribution, syncbase
from kitlib.commit import run as C
from kitlib.host import sessionmark
from kitlib.kitmcp import server as srv
from tests.commit import test_commit as TC
from tests.commit import test_commit_narrowed as TN
from tests.gitfixture import real_fixture
from tests.home import machine_config
from tests.realgit import real_git
from tests.syncbase import test_sync as TS

WORKER = {sessionmark.ENV: 'worker'}         # its role file lists mcp-kit-git
HOST = 'claude'
SHA = re.compile(r'\b[0-9a-f]{7,40}\b')


def setUpModule():
    TC.setUpModule()        # hermetic git and no doc_budget.py in the kit root commit reads


def masked(lines):
    return [SHA.sub('<sha>', line) for line in lines]


class Parity:
    """Mixin: `self.server`, `state()` (what a refusal must leave alone), `direct(**args)` (the
    CLI's kitlib call, an Outcome)."""

    def tool(self, name, **args):
        args.setdefault('checkout', self.top)
        return self.server.call(name, args)

    def same_refusal(self, name, **args):
        """Both calls on one state: the same code and lines, a non-zero code, nothing written."""
        before = self.state()
        want = self.direct(**args)
        self.assertEqual(self.state(), before, 'the kitlib call wrote')
        payload, is_error = self.tool(name, **args)
        self.assertFalse(is_error, payload)
        self.assertEqual((payload['code'], payload['lines']), (want.code, want.lines))
        self.assertNotEqual(want.code, 0, want.lines)
        self.assertEqual(self.state(), before, 'the tool wrote')
        return '\n'.join(want.lines)

    def tool_error(self, name, code, **args):
        before = self.state()
        payload, is_error = self.tool(name, **args)
        self.assertTrue(is_error, payload)
        self.assertEqual(payload['error']['code'], code, payload)
        self.assertEqual(self.state(), before)
        return payload['error']


class CommitWorld(Parity, TC.LinkedCase):
    """commit's fixture: kitlib.commit.run.commit as tools/commit.py calls it."""

    def setUp(self):
        super().setUp()
        self.top = os.path.realpath(self.wt)
        self.server = srv.Server('kit-git', environ=WORKER, host=HOST)

    def state(self):
        head = self.t.git('rev-parse', '-q', '--verify', 'HEAD', cwd=self.wt, check=False)    # unborn: ''
        return (head, self.git('status', '--porcelain', '--untracked-files=all'),
                self.git('diff', '--cached', '--name-only'))

    def direct(self, subject='s', paths=(), body=None, model=None, allow_empty=False, checkout=None):
        return C.commit(C.request(checkout or self.top, subject, paths, b=body or '', model=model,
                                  provider=HOST, allow_empty=allow_empty, cwd=self.top, env=WORKER))


class CommitParity(CommitWorld):

    def test_usage_errors(self):
        self.put('a.py', 'x\n')
        for name, args, words in (
                ('no paths', {'paths': []}, 'USAGE: name the paths to commit'),
                ('allow_empty with paths', {'paths': ['a.py'], 'allow_empty': True}, '--allow-empty takes no paths'),
                ('no model', {'paths': ['a.py']}, '--model'),
                ('a directory', {'paths': ['.'], 'model': 'M'}, 'USAGE'),
                ('outside the worktree', {'paths': ['../x.py'], 'model': 'M'}, 'USAGE')):
            with self.subTest(name):
                text = self.same_refusal('commit', subject='s', **args)
                self.assertIn(words, text)

    def test_refusals(self):
        self.put('a.py', 'x\n')
        self.put('b.py', 'y\n')
        self.git('add', '--', 'b.py')
        self.assertIn('--allow-empty commits nothing staged',
                      self.same_refusal('commit', subject='s', paths=[], allow_empty=True, model='M'))
        self.git('reset', '-q', '--', 'b.py')
        self.assertIn('nothing', self.same_refusal('commit', subject='s', paths=['seed.txt'], model='M').lower())
        self.put('CLAUDE.md', 'x\n')                   # owner-only: an agent commit never carries it
        self.assertIn('CLAUDE.md', self.same_refusal('commit', subject='s', paths=['CLAUDE.md'], model='M'))
        self.assertIn('git add failed', self.same_refusal('commit', subject='s', paths=['missing.txt'], model='M'))

    def test_a_foreign_staged_file(self):
        self.put('a.py', 'x\n')
        self.put('b.py', 'y\n')
        self.git('add', '--', 'b.py')
        self.assertIn('already staged and not in your list (another session?): b.py',
                      self.same_refusal('commit', subject='s', paths=['a.py'], model='M'))

    def test_an_unsynced_merge_in_progress(self):
        side = self.git('commit-tree', 'HEAD^{tree}', '-p', 'HEAD', '-m', 'unpushed')
        self.git('merge', '-q', '--no-ff', '--no-commit', side)
        self.put('a.txt', 'mine\n')
        self.assertIn('refused: the merge in progress brings in %s' % side[:7],
                      self.same_refusal('commit', subject='s', paths=['a.txt'], model='M'))

    def test_a_failed_doc_budget_verdict(self):
        # Advice after the commit, not a refusal: both calls commit (code 0) and say the same.
        TC.TheDocBudgetVerdict.stub(self, 1, 'DOC BUDGET FAILED: too long')
        self.put('docs/a.md', 'x\n')
        payload, is_error = self.tool('commit', subject='s', paths=['docs/a.md'], model='M')
        self.assertFalse(is_error, payload)
        self.put('docs/a.md', 'y\n')
        want = self.direct(subject='s', paths=['docs/a.md'], model='M')
        self.assertEqual((payload['code'], masked(payload['lines'])), (want.code, masked(want.lines)))
        self.assertEqual(want.code, 0, want.lines)
        self.assertIn('fix it in a follow-up commit', '\n'.join(want.lines))

    def test_a_machine_path_in_the_message_and_staged(self):
        machine_config(self.home, {'machine_path_folders': ['GitHub']})
        self.put('a.py', 'x\n')
        self.assertIn('carries a machine path',
                      self.same_refusal('commit', subject='see C:\\GitHub\\x', paths=['a.py'], model='M'))
        self.put('b.py', TC.AStagedMachinePathIsRefused.LINE)
        self.assertIn('hard-coded machine path', self.same_refusal('commit', subject='s', paths=['b.py'], model='M'))

    def test_an_unborn_branch_with_allow_empty(self):
        self.git('checkout', '-q', '--orphan', 'kit/unborn')
        self.git('rm', '-r', '-q', '--cached', '--', '.')
        self.assertIn('no HEAD to keep', self.same_refusal('commit', subject='s', paths=[], allow_empty=True,
                                                           model='M'))

    def test_the_main_checkout_is_refused_with_commit_pys_text(self):
        main = os.path.realpath(self.t.root)
        want = self.direct(checkout=main, paths=[], allow_empty=True, model='M')
        self.assertEqual(want.code, C.USAGE, want.lines)
        err = self.tool_error('commit', 'bad-checkout', checkout=main, subject='s', paths=[], allow_empty=True,
                              model='M')
        self.assertEqual(err['message'], [line for line in want.lines if line.startswith('REFUSED')][0]
                         if len(want.lines) > 1 else want.lines[0])
        self.assertIn('commit.py -C <worktree>', err['message'])

    def test_a_commit_carries_commit_pys_trailers(self):
        self.put('a.py', 'x\n')
        self.put('b.py', 'y\n')
        payload, is_error = self.tool('commit', subject='s', paths=['a.py'], body='why', model='Test Model')
        self.assertFalse(is_error, payload)
        self.assertEqual(payload['code'], 0, payload)
        by_tool = self.message()
        self.assertIn(TC.COAUTHOR, by_tool)
        self.assertEqual(self.git('show', '--name-only', '--format=', 'HEAD'), 'a.py')
        want = self.direct(subject='s', paths=['b.py'], body='why', model='Test Model')
        self.assertEqual(want.code, 0, want.lines)
        self.assertEqual(self.message(), by_tool)
        self.assertEqual(masked(payload['lines']), [line.replace('b.py', 'a.py') for line in masked(want.lines)])

    def test_the_model_variable_is_read_from_the_servers_environment(self):
        self.put('a.py', 'x\n')
        env = dict(WORKER, **{attribution.MODEL_ENV: 'Env Model'})
        server = srv.Server('kit-git', environ=env, host=HOST)
        payload, is_error = server.call('commit', {'checkout': self.top, 'subject': 's', 'paths': ['a.py']})
        self.assertFalse(is_error, payload)
        self.assertEqual(payload['code'], 0, payload)
        self.assertIn('Claude Env Model <noreply@anthropic.com>', self.message())


class NarrowedParity(CommitWorld, TN.NarrowedCase):

    def test_a_path_given_to_another_record(self):
        self.narrowed_pair()
        self.put('kit/b/x.py', 'x\n')
        self.assertIn('REFUSED: needs kit/b/x.py, held by L-ONE on kit/l (narrowed for C-ONE)',
                      self.same_refusal('commit', subject='s', paths=['kit/b/x.py'], model='M'))


class ToolOnly(CommitWorld):
    """The tool's own checks, before any kitlib call."""

    def state(self):
        return self.head(), self.git('status', '--porcelain', '--untracked-files=all')

    def test_another_hosts_folder_is_refused_by_name(self):
        codex = os.path.join(self.t.root, '.codex', 'worktrees', 'cx')
        self.t._own('worktree', 'add', '-q', codex, '-b', 'kit/cx')
        for name in ('commit', 'sync_base'):
            with self.subTest(name):
                args = {'subject': 's', 'paths': ['a.py']} if name == 'commit' else {'target': 'abc'}
                err = self.tool_error(name, 'refused', checkout=os.path.realpath(codex), model='M', **args)
                self.assertIn('another host\'s worktree folder', err['message'])
                self.assertEqual(err['instead'], '')

    def test_a_loose_linked_worktree_is_refused(self):
        loose = os.path.join(self.t.base, 'loose')
        self.t._own('worktree', 'add', '-q', loose, '-b', 'kit/loose')
        err = self.tool_error('commit', 'refused', checkout=os.path.realpath(loose), subject='s', paths=['a.py'])
        self.assertIn('is not one folder directly in .claude/worktrees', err['message'])

    def test_not_a_work_tree_and_a_relative_path(self):
        plain = os.path.join(self.t.base, 'plain')
        os.makedirs(plain)
        self.assertEqual(self.tool_error('commit', 'bad-checkout', checkout=plain, subject='s', paths=[])['field'],
                         'checkout')
        self.tool_error('sync_base', 'bad-checkout', checkout='rel/wt', target='abc')
        out = C.commit(C.request(plain, 's', ['a.py'], model='M', provider=HOST, cwd=plain, env=WORKER))
        self.assertEqual(out.code, C.USAGE, out.lines)       # the CLI's own answer: a usage error
        self.assertIn('is not in a git work tree', out.lines[0])

    def test_an_identity_or_owner_argument_is_refused(self):
        for name, extra in (('commit', {'owner_authored': True}), ('commit', {'owner_approved': ['x']}),
                            ('commit', {'lander_main_checkout': True}), ('commit', {'body_file': 'x'}),
                            ('commit', {'role': 'pm'}), ('sync_base', {'session': 'kit'}),
                            ('sync_base', {'wait': True}), ('sync_base', {'host': 'codex'})):
            with self.subTest(name, extra=extra):
                args = dict({'subject': 's', 'paths': []} if name == 'commit' else {'target': 'abc'}, **extra)
                self.tool_error(name, 'invalid', **args)

    def test_the_ceiling_refuses_a_role_without_mcp_kit_git(self):
        for role in ('coordinator', 'docs-writer', 'helper', 'analyst'):
            with self.subTest(role):
                server = srv.Server('kit-git', environ={sessionmark.ENV: role}, host=HOST)
                self.assertEqual(server.tool_list(), [])
                payload, is_error = server.call('commit', {'checkout': self.top, 'subject': 's', 'paths': []})
                self.assertTrue(is_error)
                self.assertEqual(payload['error']['code'], 'refused')
                self.assertIn('mcp-kit-git', payload['error']['message'])
        for role in ('worker', 'weak-worker', 'senior-worker', 'strong-worker', 'deep-worker'):
            with self.subTest(role):
                self.assertEqual(len(srv.Server('kit-git', environ={sessionmark.ENV: role}).tool_list()), 2)


class SyncWorld(Parity, TS.SyncCase):
    """sync_base's fixture: kitlib.syncbase.sync as tools/sync_base.py --no-wait calls it, in a
    linked worktree directly in this host's worktree folder."""

    def setUp(self):
        super().setUp()
        self.r.git('worktree', 'remove', '--force', self.repo)
        self.repo = os.path.join(self.main, '.claude', 'worktrees', 'linked')
        self.r.git('worktree', 'add', '-q', self.repo, self.BASE)
        self.repo = self.top = os.path.realpath(self.repo)
        self.server = srv.Server('kit-git', environ=WORKER, host=HOST)

    def state(self):
        return (self.head(), self.git('status', '--porcelain', '--untracked-files=all'),
                os.path.exists(self.git_path('MERGE_HEAD')))

    def direct(self, target, model=None, base=None, checkout=None):
        return syncbase.sync(checkout or self.top, target, model, base, wait=False, provider=HOST, env=WORKER)

    def writes_alike(self, target, model=None):
        """The tool's merge, the fixture put back, then the kitlib call's: the same code and lines
        (hashes masked). Returns the tool's payload."""
        before = self.head()
        payload, is_error = self.tool('sync_base', target=target, model=model or self.MODEL)
        self.assertFalse(is_error, payload)
        if os.path.exists(self.git_path('MERGE_HEAD')):
            self.git('merge', '--abort')
        self.git('reset', '-q', '--hard', before)
        want = self.direct(target, model or self.MODEL)
        self.assertEqual((payload['code'], masked(payload['lines'])), (want.code, masked(want.lines)))
        return payload


class SyncParity(SyncWorld):

    def test_usage_errors(self):
        target = self.stage_clean()
        for name, args, words in (('no model', {}, attribution.missing_model(HOST)),
                                  ('flag-shaped base', {'model': 'M', 'base': '-x'}, 'not a rev'),
                                  ('blank base', {'model': 'M', 'base': ' '}, '--base needs a branch name')):
            with self.subTest(name):
                text = self.same_refusal('sync_base', target=target, **args)
                self.assertIn(words, text)
                self.assertTrue(text.startswith('USAGE') or 'refused' in text, text)

    def test_refusals(self):
        self.git('switch', '-q', '-c', 'work')
        self.assertIn('NOT FOUND', self.same_refusal('sync_base', target='deadbeefdeadbeef', model='M'))
        self.assertIn('NOT FOUND', self.same_refusal('sync_base', target='-x', model='M'))
        tip = self.add_commit('docs/x.md', 'x\n', 'branch only')
        self.assertIn('is not on origin/master', self.same_refusal('sync_base', target=tip, model='M'))

    def test_a_dirty_tree(self):
        target = self.stage_a_conflict()
        self.write('docs/rows.md', 'dirty\n')
        self.assertIn('uncommitted changes', self.same_refusal('sync_base', target=target, model='M'))

    def test_the_main_checkout_is_refused_with_sync_base_pys_text(self):
        target = self.stage_clean()
        main = os.path.realpath(self.main)
        want = self.direct(target, 'M', checkout=main)
        self.assertEqual(want.code, syncbase.USAGE, want.lines)
        err = self.tool_error('sync_base', 'bad-checkout', checkout=main, target=target, model='M')
        self.assertEqual(err['message'], '\n'.join(want.lines))
        self.assertIn('sync_base.py -C <worktree>', err['message'])

    def test_already_contained(self):
        self.git('switch', '-q', '-c', 'work')
        base = self.git('rev-parse', 'origin/master')
        payload = self.writes_alike(base)
        self.assertEqual(payload['code'], 0, payload)

    def test_a_clean_merge_carries_the_trailer(self):
        target = self.stage_clean()
        payload = self.writes_alike(target)
        self.assertEqual(payload['code'], 0, payload)
        self.assertTrue(self.merged(target))
        self.assertIn('Claude Test Model <noreply@anthropic.com>', self.trailers_of_head())

    def test_conflicts(self):
        target = self.stage_a_conflict()
        payload = self.writes_alike(target)
        self.assertEqual(payload['code'], syncbase.FAILED, payload)
        self.assertTrue(any('docs/rows.md' in line for line in payload['lines']), payload)

    def test_a_configured_remote_that_is_not_a_rev(self):
        target = self.stage_clean()
        self.write('.kit.json', json.dumps({'repo': {'main_branch': 'master', 'remote': '-x'}}))
        self.assertIn("sync_base: refused: not a rev: '-x'", self.same_refusal('sync_base', target=target, model='M'))

    def test_regrowth(self):
        target = TS.Regrowth.stage_regrowth(self)
        payload = self.writes_alike(target)
        self.assertEqual(payload['code'], syncbase.FAILED, payload)
        self.assertIn('REGROWTH - the base deleted text', '\n'.join(payload['lines']))


@real_fixture('the same fixture as tests/syncbase/test_sync.py OwnerOnlyFiles')
@real_git('merge-tree, check-attr and merge-base --all over a three-way merge')
class SyncOwnerOnly(SyncWorld, TS.OwnerCase):
    """An owner-only change the merge would carry: both calls merge, refuse and abort the merge."""

    def test_an_unapproved_branch_change_is_refused_and_aborted(self):
        self.approve()
        target = self.stage(TS.OwnerCase.bottom(self), TS.OwnerCase.top(self))
        text = self.same_refusal('sync_base', target=target, model='M')
        self.assertIn('owner-only %s' % self.F, text)
        self.assertIn('The merge was aborted: nothing was merged.', text)



class SyncInFlight(SyncWorld):
    """The tool never waits for a landing in flight (--no-wait)."""
    CONFIG = TS.WaitsForALandingInFlight.CONFIG

    def lock(self):
        return TS.WaitsForALandingInFlight.lock(self)

    def test_a_landing_in_flight_is_not_waited_for(self):
        target, _merge, _record = TS.WaitsForALandingInFlight.stage_a_landing(self)
        payload = self.writes_alike(target)
        self.assertEqual(payload['code'], 0, payload)
        self.assertIn('not waited for (--no-wait)', '\n'.join(payload['lines']))


if __name__ == '__main__':
    unittest.main()
