"""The `kit-coord` server (kitlib.kitmcp.coord over kitlib.kitmcp.server): the session ceiling (the
role read once, at start), worktree_new and worktree_remove from the main checkout on this host's
worktree folder only, design_review_publish (verdicts.publish_design) writing the pointer only on a
pass, and the two entries (Claude serves it; Codex refuses it, Q2).

Each case runs on a throwaway repository with a bare origin (tests/gitfixture.py); the first-use
repo prep is patched out."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from kitlib.backlog import policy
from kitlib.git import repo as gitrepo
from kitlib.host import sessionmark
from kitlib.kitmcp import coord
from kitlib.kitmcp import server as srv
from kitlib.landing import verdicts as V
from kitlib.records import design_review as dr
from kitlib.worktree import prep as gitprep
from tests import gitfixture
from tests.lock.helpers import REPO, clean_env

NAMES = ['worktree_new', 'worktree_remove', 'design_review_publish']
COORD = {sessionmark.ENV: 'coordinator'}
CHECKS = 'Checks: ' + ', '.join('%s PASS' % c for c in V.DESIGN_CHECKS)


class Case(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, gitfixture.fixture_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        prep = mock.patch.object(gitprep, 'run', return_value=[])
        prep.start()
        self.addCleanup(prep.stop)
        self.fx = gitfixture.TempRepo(branch='main', bare_remote=True)
        self.addCleanup(self.fx.cleanup)
        self.main = os.path.realpath(self.fx.root)
        self.server = srv.Server('kit-coord', environ=COORD)       # as the plugin entry starts it: no host

    def call(self, name, server=None, **args):
        args.setdefault('checkout', self.main)
        return (server or self.server).call(name, args)

    def ok(self, name, **args):
        payload, is_error = self.call(name, **args)
        self.assertFalse(is_error, payload)
        return payload

    def error(self, name, code, **args):
        payload, is_error = self.call(name, **args)
        self.assertTrue(is_error, payload)
        self.assertEqual(payload['error']['code'], code, payload)
        return payload['error']

    def tree(self, *parts, branch=None, detach=False):
        """A linked worktree at <main>/<parts>: on a new branch (default kit/<last part>), or detached."""
        path = os.path.join(self.main, *parts)
        if detach:
            self.fx.git('worktree', 'add', '-q', '--detach', path, 'main')
        else:
            self.fx.git('worktree', 'add', '-q', path, '-b', branch or 'kit/%s' % parts[-1])
        return path

    def outside(self, name='scratch'):
        path = os.path.join(os.path.realpath(self.fx.base), name)
        self.fx.git('worktree', 'add', '-q', '--detach', path, 'main')
        return path

    def registered(self, path):
        listed = self.fx.git('worktree', 'list', '--porcelain')
        return os.path.normcase(os.path.realpath(path)) in [
            os.path.normcase(os.path.realpath(l[len('worktree '):])) for l in listed.splitlines()
            if l.startswith('worktree ')]


class Ceiling(Case):

    def test_a_role_without_the_capability_gets_no_tools_and_every_call_is_refused(self):
        for env in ({sessionmark.ENV: 'strong-worker'}, {sessionmark.ENV: 'no-such-role'}):
            with self.subTest(env=env):
                server = srv.Server('kit-coord', environ=env)
                self.assertEqual(server.tool_list(), [])
                err = self.error('worktree_new', 'refused', server=server, branch='kit/x')
                self.assertIn('mcp-kit-coord', err['message'])
                self.assertTrue(err['instead'])
                self.assertFalse(os.path.exists(os.path.join(self.main, '.claude', 'worktrees', 'x')))

    def test_an_unlisted_session_is_refused_and_the_owner_passes(self):
        with mock.patch.object(policy, 'unowned', return_value='a host above'):
            self.assertEqual(srv.Server('kit-coord', environ={}).tool_list(), [])
        with mock.patch.object(policy, 'unowned', return_value=None):
            self.assertEqual([t['name'] for t in srv.Server('kit-coord', environ={}).tool_list()], NAMES)

    def test_the_coordinator_gets_the_three_write_tools(self):
        listed = self.server.tool_list()
        self.assertEqual([t['name'] for t in listed], NAMES)
        for t in listed:
            self.assertEqual(t['annotations'], {'readOnlyHint': False, 'destructiveHint': True})
            self.assertFalse({'session', 'role'} & set(t['inputSchema']['properties']))
            self.assertIn('checkout', t['inputSchema']['required'])

    def test_the_read_server_has_no_ceiling(self):
        self.assertTrue(srv.Server('kit', environ={sessionmark.ENV: 'strong-worker'}).tool_list())


class WorktreeNew(Case):

    def test_it_makes_the_worktree_from_the_main_checkout(self):
        payload = self.ok('worktree_new', branch='kit/fresh')
        self.assertEqual(payload['code'], 0, payload)
        path = os.path.join(self.main, '.claude', 'worktrees', 'fresh')
        self.assertTrue(self.registered(path), payload)

    def test_a_linked_checkout_and_a_bad_branch_are_refused(self):
        linked = self.tree('.claude', 'worktrees', 'held')
        self.error('worktree_new', 'bad-checkout', checkout=linked, branch='kit/other')
        self.assertIn('is not a new branch name', self.error('worktree_new', 'usage', branch='Kit/Bad')['message'])
        self.assertFalse(os.path.exists(os.path.join(self.main, '.claude', 'worktrees', 'other')))


class WorktreeRemove(Case):

    def kept(self, target, path=None):
        err = self.error('worktree_remove', 'refused', target=target)
        self.assertTrue(self.registered(path or target), err)
        return err

    def test_a_landed_tree_in_the_folder_is_removed(self):
        path = self.tree('.claude', 'worktrees', 'landed')
        payload = self.ok('worktree_remove', target=path)
        self.assertEqual(payload['code'], 0, payload)
        self.assertFalse(self.registered(path), payload)

    def test_every_target_outside_the_one_folder_is_refused_and_kept(self):
        landed = self.tree('.claude', 'worktrees', 'landed')
        self.assertIn('worktree_remove.py', self.kept(self.outside())['instead'])   # its own checks decide
        codex = self.kept(self.tree('.codex', 'worktrees', 'cx'))
        self.assertIn('another host\'s worktree folder', codex['message'])
        self.assertIn('owner\'s', codex['message'])
        self.assertEqual(codex['instead'], '')                                 # no route round the owner
        self.assertEqual(self.kept(self.main)['instead'], '')
        os.makedirs(os.path.join(landed, 'sub'))
        self.assertEqual(self.kept(os.path.join(landed, 'sub'), landed)['instead'], '')
        self.assertEqual(self.error('worktree_remove', 'bad-checkout', target='rel/x')['field'], 'target')

    def test_the_checkout_must_be_the_main_one(self):
        landed = self.tree('.claude', 'worktrees', 'landed')
        self.error('worktree_remove', 'bad-checkout', checkout=landed, target=landed)
        self.assertTrue(self.registered(landed))


class Publish(Case):

    def setUp(self):
        super().setUp()
        self.work = self.tree('.claude', 'worktrees', 'designed')
        folder = tempfile.mkdtemp(prefix='kit-coord-design-')
        self.addCleanup(shutil.rmtree, folder, True)
        self.design = os.path.join(folder, 'design.md')
        with open(self.design, 'wb') as f:
            f.write(b'# design\n')
        self.sha = hashlib.sha256(b'# design\n').hexdigest()

    def report(self, verdict='APPROVE', sha=None, branch='kit/designed'):
        return 'Branch: %s\n%s\nDesign-file: %s sha256:%s\nDesign: %s' % (
            branch, CHECKS, self.design, sha or self.sha, verdict)

    def git_dir(self, tree):
        path, why = gitrepo.git_path(tree, dr.POINTER)
        self.assertIsNone(why)
        return os.path.dirname(path)

    def publish(self, said, tree=None, rid='a1b2c3', code=None):
        server = srv.Server('kit-coord', environ=COORD, review=said)
        payload, is_error = self.call('design_review_publish', server=server, checkout=tree or self.work,
                                      reviewer=rid)
        if code is not None:
            self.assertTrue(is_error, payload)
            self.assertEqual(payload['error']['code'], code, payload)
        return payload

    def nothing_written(self, tree=None):
        d = self.git_dir(tree or self.work)
        self.assertFalse(os.path.exists(os.path.join(d, dr.POINTER)))
        self.assertFalse(os.path.exists(os.path.join(d, dr.PASS_FILE)))

    def test_an_approving_review_writes_the_pointer_and_never_the_pass(self):
        payload = self.publish(lambda rid: (True, 'pm-kit:analyst', self.report()))
        self.assertTrue(payload['ok'], payload)
        self.assertIn(self.sha, payload['lines'][0])
        self.assertEqual(dr.read_pointer(self.git_dir(self.work)), 'a1b2c3')
        self.assertFalse(os.path.exists(os.path.join(self.git_dir(self.work), dr.PASS_FILE)))

    def test_a_review_that_does_not_approve_writes_nothing(self):
        for name, said, words in (
                ('no reader', None, 'no design review reader'),
                ('not an agent', lambda rid: None, 'is not an agent id'),
                ('revise', lambda rid: (True, 'analyst', self.report('REVISE')), 'said REVISE'),
                ('wrong type', lambda rid: (True, 'strong-worker', self.report()), 'not analyst'),
                ('changed', lambda rid: (True, 'analyst', self.report(sha='0' * 64)), 'changed since its review'),
                ('other branch', lambda rid: (True, 'analyst', self.report(branch='kit/other')), 'no Branch: block')):
            with self.subTest(name):
                err = self.publish(said, code='refused')['error']
                self.assertIn(words, err['message'])
                self.assertIn('kit-design-review', err['instead'])         # the coordinator's own Write
                self.nothing_written()
        self.assertIn('one agent id', self.publish(lambda rid: None, rid='a b', code='refused')['error']['message'])

    def test_a_checkout_outside_this_hosts_folder_is_refused(self):
        approve = lambda rid: (True, 'analyst', self.report())             # noqa: E731
        main = self.publish(approve, tree=self.main, code='bad-checkout')['error']['message']
        self.assertIn('is in the MAIN checkout', main)                    # main_refusal's own text
        self.assertIn('so a design review was not written', main)
        self.assertIn('design_review_publish -C <worktree>', main)
        self.assertIn(os.path.normcase(os.path.realpath(self.work)), os.path.normcase(main))
        scratch = self.outside()
        self.assertIn('kit-design-review', self.publish(approve, tree=scratch, code='refused')['error']['instead'])
        self.nothing_written(scratch)
        codex = self.tree('.codex', 'worktrees', 'designed-cx', branch='kit/designed-cx')
        err = self.publish(approve, tree=codex, code='refused')['error']
        self.assertIn('owner\'s', err['message'])
        self.assertEqual(err['instead'], '')
        self.nothing_written(codex)
        self.nothing_written()

    def test_record_is_passed_through_with_the_servers_session_and_environment(self):
        """`record` reaches verdicts.publish_design with the session and environment the server read once,
        never an argument's (the record write itself: tests/landing/test_verdicts.py RecordApproval)."""
        seen = []

        def publish(worktree, rid, reader, **kw):
            seen.append((rid, kw))
            return ['published'], None
        env = dict(COORD, **{sessionmark.SESSION_NAME_ENV: 'kit-a'})
        server = srv.Server('kit-coord', environ=env, review=lambda rid: None)
        with mock.patch.object(V, 'publish_design', publish):
            for given, want in (({'record': 'FOO'}, 'FOO'), ({}, None)):
                with self.subTest(given=given):
                    seen[:] = []
                    payload, is_error = self.call('design_review_publish', server=server, checkout=self.work,
                                                  reviewer='a1b2c3', **given)
                    self.assertFalse(is_error, payload)
                    self.assertEqual(seen, [('a1b2c3', {'record': want, 'session': 'kit-a', 'environ': env})])

    def test_a_detached_head_is_refused(self):
        loose = self.tree('.claude', 'worktrees', 'loose', detach=True)
        err = self.publish(lambda rid: (True, 'analyst', self.report()), tree=loose, code='refused')['error']
        self.assertIn('detached HEAD', err['message'])
        self.nothing_written(loose)


class HostFromTheEntry(Case):
    """PM_KIT_HOST never moves the folder: the entry's host (Caller.host), else hosts.json's default."""

    def setUp(self):
        super().setUp()
        os.environ['PM_KIT_HOST'] = 'codex'

    def test_a_codex_tree_is_refused_and_kept_and_new_trees_go_in_the_claude_folder(self):
        for server in (self.server, srv.Server('kit-coord', environ=COORD, host='claude')):
            with self.subTest(host=server.caller.host):
                codex = self.tree('.codex', 'worktrees', 'cx-%s' % server.caller.host)
                err = self.error('worktree_remove', 'refused', server=server, target=codex)
                self.assertIn('owner\'s', err['message'])
                self.assertTrue(self.registered(codex))
                slug = 'fresh-%s' % server.caller.host
                payload = self.ok('worktree_new', server=server, branch='kit/' + slug)
                self.assertEqual(payload['code'], 0, payload)
                self.assertTrue(self.registered(os.path.join(self.main, '.claude', 'worktrees', slug)), payload)
                self.assertFalse(os.path.exists(os.path.join(self.main, '.codex', 'worktrees', slug)))


class Entries(unittest.TestCase):
    """The Claude entry serves kit-coord to a coordinator; the Codex entry refuses it (Q2)."""

    def run_entry(self, entry, *args, env=None, text=''):
        return subprocess.run([sys.executable, entry, *args], input=text, capture_output=True, text=True,
                              encoding='utf-8', env=dict(clean_env(), **(env or {})), cwd=REPO, timeout=60,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_claude_lists_the_coordinator_tools(self):
        requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
        r = self.run_entry(os.path.join(REPO, 'mcp', 'kit_server.py'), 'kit-coord', env=COORD,
                           text=''.join(json.dumps(q) + '\n' for q in requests))
        self.assertEqual(r.returncode, 0, r.stderr)
        second = json.loads(r.stdout.splitlines()[1])
        self.assertEqual([t['name'] for t in second['result']['tools']], NAMES)

    def test_codex_refuses_the_claude_only_servers(self):
        for name in ('kit-coord', 'kit-land'):
            with self.subTest(name):
                r = self.run_entry(os.path.join(REPO, 'hosts', 'codex', 'shell', 'mcp', 'kit_server.py'), name)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertEqual(r.stdout, '')
        self.assertIn('not served on Codex yet', self.run_entry(
            os.path.join(REPO, 'hosts', 'codex', 'shell', 'mcp', 'kit_server.py'), 'kit-coord').stderr)


if __name__ == '__main__':
    unittest.main()
