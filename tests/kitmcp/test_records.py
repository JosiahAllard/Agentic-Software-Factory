"""The `kit-records` server (kitlib.kitmcp.records over kitlib.kitmcp.server and kitlib.backlog.write):
the session ceiling for the owner, a `capabilities: all` role and an unlisted one; each backlog write
as backlog.py runs it, with the server's session; a row only the owner may take refused on this path
for the owner too (docs/mcp-port.md F2); each error kind; the audit line `via` mcp.

The writes run on a throwaway repository with a bare origin and a pm_data folder in a temp home's
machine config, as tests/backlog/test_audit.py's Tool runs the CLI, on the owner's process tree
(tests/backlog/ownertree.py) so an unmarked session is the owner."""
import json
import os
import tempfile
import unittest
from unittest import mock

from kitlib.backlog import errors as berr
from kitlib.backlog import opener, policy
from kitlib.backlog import store as smod
from kitlib.host import sessionmark
from kitlib.kitmcp import records
from kitlib.kitmcp import server as srv
from tests import inproc
from tests.backlog.helpers import ADD_FLAGS, ADD_WHY, kit_json_ref
from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.gitfixture import TempRepo, fixture_env, rmtree
from tests.home import machine_config

BACKLOG = inproc.load_tool('backlog')
NAMES = ['backlog_add', 'backlog_pull', 'backlog_set', 'backlog_block', 'backlog_unblock', 'backlog_release',
         'backlog_close', 'backlog_retire']
OWNER = {sessionmark.SESSION_NAME_ENV: 'kit-owner'}         # the owner's own session: no mark, a name
DEEP = {sessionmark.ENV: 'deep-worker'}
ADD = {'summary': 'a thing to do', 'scope': ['tools/x.py'], 'found_on': 'none', 'why_not_folded': ADD_WHY}


class Case(unittest.TestCase):
    def setUp(self):
        self.repo = TempRepo(bare_remote=True, prepare=kit_json_ref, prepare_key='test_cli.Cli.kit_json_ref')
        self.addCleanup(self.repo.cleanup)
        self.home = tempfile.mkdtemp(prefix='kit-home-')
        self.addCleanup(rmtree, self.home)
        self.data = tempfile.mkdtemp(prefix='kit-pmdata-')
        self.addCleanup(rmtree, self.data)
        machine_config(self.home, {'pm_data': {'path': self.data}}, case=self)
        self.env = fixture_env({'USERPROFILE': self.home, 'HOME': self.home})
        for name in (sessionmark.ENV, sessionmark.SESSION_NAME_ENV):
            self.env.pop(name, None)
        self.log = os.path.join(self.data, 'audit', 'backlog.jsonl')

    def server(self, mark=None):
        """The server as the plugin entry starts it in a session whose environment is the fixture's
        and `mark`. This process's own environment is the fixture's without the mark: the role
        check must read the Server's (Caller.environ), never os.environ."""
        env = dict(self.env, **(mark or {}))
        patch = mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        return srv.Server('kit-records', environ=env)

    def call(self, server, name, **args):
        args.setdefault('checkout', os.path.realpath(self.repo.root))
        return server.call(name, args)

    def ok(self, server, name, **args):
        payload, is_error = self.call(server, name, **args)
        self.assertFalse(is_error, payload)
        self.assertEqual(payload['code'], 0, payload)
        return payload['lines']

    def error(self, server, name, code, **args):
        payload, is_error = self.call(server, name, **args)
        self.assertTrue(is_error, payload)
        self.assertEqual(payload['error']['code'], code, payload)
        return payload['error']

    def cli(self, *args):
        """backlog.py as the owner, in this process (to set up what the server then meets)."""
        rc, out, err = inproc.run_main(BACKLOG.main, ['-C', self.repo.root] + list(args), self.env, self.repo.root)
        self.assertEqual(rc, 0, out + err)

    def tip(self):
        return self.repo.git('ls-remote', 'origin', smod.STORE_REF).split('\t')[0]

    def lines(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding='utf-8') as fh:
            return [json.loads(x) for x in fh.read().splitlines()]

    def record(self, rid):
        out = []
        rc, text, err = inproc.run_main(BACKLOG.main, ['-C', self.repo.root, 'show', rid], self.env, self.repo.root)
        self.assertEqual(rc, 0, text + err)
        out.extend(text.splitlines())
        return out


class Ceiling(Case):
    def test_the_owner_and_a_capabilities_all_role_get_the_eight_tools(self):
        for mark in ({}, OWNER, DEEP, {sessionmark.ENV: 'consultant'}):
            with self.subTest(mark=mark):
                listed = self.server(mark).tool_list()
                self.assertEqual([t['name'] for t in listed], NAMES)
                for t in listed:
                    self.assertEqual(t['annotations'], {'readOnlyHint': False, 'destructiveHint': True})
                    self.assertFalse({'session', 'role', 'branch', 'as'} & set(t['inputSchema']['properties']))
                    self.assertEqual(t['inputSchema']['required'][:2], ['checkout', 'id'])

    def test_an_unlisted_or_unmarked_host_session_gets_none_and_every_call_is_refused(self):
        for mark in ({sessionmark.ENV: 'senior-worker'}, {sessionmark.ENV: 'no-such-role'},
                     {sessionmark.ENV: 'pm'}):          # pm: the retired PM role is unlisted
            with self.subTest(mark=mark):
                server = self.server(mark)
                self.assertEqual(server.tool_list(), [])
                err = self.error(server, 'backlog_add', 'refused', id='FOO', **ADD)
                self.assertIn('mcp-kit-records', err['message'])
        with mock.patch.object(policy, 'unowned', return_value='a host above'):
            self.assertEqual(self.server().tool_list(), [])
        self.assertEqual(self.tip(), '')                    # nothing was written

    def test_each_schema_is_the_verbs_words(self):
        for verb in records.VERBS:
            with self.subTest(verb=verb):
                schema = records.TOOLS['backlog_' + verb][1]
                required, optional = policy.VERB_FIELDS[verb]
                extra = list(policy.SET_PARAMS) if verb == 'set' else []
                self.assertEqual(set(schema['properties']), {'checkout', 'id'} | set(required) | set(optional) | set(extra))
                self.assertEqual(schema['required'], ['checkout', 'id'] + list(required))
                self.assertFalse(schema['additionalProperties'])


class Writes(Case):
    def test_add_and_set_as_a_role_run_as_the_cli_with_the_servers_session_and_audit_via_mcp(self):
        server = self.server(OWNER)
        lines = self.ok(server, 'backlog_add', id='FOO', **ADD)
        self.assertTrue(any(l.startswith('WROTE ') for l in lines), lines)
        lines = self.ok(server, 'backlog_set', id='FOO', priority=2, priority_by='owner', effort='s',
                        add_scope=['tools/y.py'], body='more words')
        self.assertTrue(any(l.startswith('WROTE ') for l in lines), lines)
        shown = '\n'.join(self.record('FOO'))
        self.assertIn('priority: 2', shown)
        self.assertIn('priority_by: owner', shown)
        self.assertIn('effort: s', shown)
        self.assertIn('scope: tools/y.py', shown)
        self.assertIn('more words', shown)
        self.assertEqual([(x['verb'], x['id'], x['role'], x['session'], x['via'], x['store_sha'])
                          for x in self.lines()], [('set', 'FOO', 'owner', 'kit-owner', 'mcp', self.tip())])

    def test_a_pull_is_owned_by_the_servers_session(self):
        """pulled_session is the server's PM_KIT_SESSION_NAME (Caller.session): a subagent's call runs
        in its session's server, so its pull carries the parent session's name."""
        server = self.server(OWNER)
        self.ok(server, 'backlog_add', id='FOO', **ADD)
        self.repo.git('checkout', '-q', '-b', 'kit/foo')        # the checkout's own branch is the pull's
        self.ok(server, 'backlog_pull', id='FOO', reason='the next thing to build')
        shown = [l.strip() for l in self.record('FOO')]
        self.assertIn('pulled_by: kit/foo', shown)
        self.assertIn('pulled_session: kit-owner', shown)

    def test_a_write_that_changes_nothing_says_so(self):
        server = self.server(OWNER)
        self.ok(server, 'backlog_add', id='FOO', **ADD)
        self.ok(server, 'backlog_set', id='FOO', priority=2, priority_by='agent', effort='s')
        self.assertEqual(self.ok(server, 'backlog_set', id='FOO', priority=2, priority_by='agent', effort='s')[-1],
                         'nothing changed; nothing was written')

    def test_an_owner_row_is_refused_for_the_owner_too_and_the_cli_takes_it(self):
        """No guard entry runs here: the server's own write.run refuses it (docs/mcp-port.md F2)."""
        self.cli('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.cli('block', 'FOO', '--on', 'owner', '--reason', 'waits on the owner', '--owner-ask', 'T-1',
                 '--until', 'todo:T-1 done')
        before = self.tip()
        server = self.server()
        err = self.error(server, 'backlog_close', 'refused', id='FOO', reason='the work is finished')
        self.assertIn('`close-held`', err['message'])
        self.assertIn("the owner's own included", err['message'])
        self.assertEqual(self.tip(), before)
        self.cli('close', 'FOO', '--reason', 'the work is finished')
        self.assertNotEqual(self.tip(), before)

    def test_a_block_with_no_end_gets_the_end_refusal(self):
        """The server's block meets plan.hold_end_error as the CLI's does, and writes nothing."""
        server = self.server(OWNER)
        self.ok(server, 'backlog_add', id='FOO', **ADD)
        before = self.tip()
        err = self.error(server, 'backlog_block', 'usage', id='FOO', on=['owner'], reason='waits on the owner')
        self.assertIn('`FOO --on owner` needs `--until`', err['message'])
        self.assertTrue(err['instead'].startswith('`block FOO --on item:<ID>`'), err)
        self.assertEqual(self.tip(), before)

    def test_a_role_check_refusal_is_the_clis(self):
        self.cli('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        err = self.error(self.server({sessionmark.ENV: 'consultant'}), 'backlog_retire', 'refused', id='FOO',
                         why='no longer wanted')
        self.assertIn('consultant', err['message'])


class Errors(Case):
    def test_each_error_kind(self):
        server = self.server(OWNER)
        self.assertEqual(self.error(server, 'backlog_close', 'invalid', id='FOO')['field'], 'reason')
        self.assertEqual(self.error(server, 'backlog_close', 'invalid', id='FOO', reason='r', as_='x')['field'], 'as_')
        self.assertEqual(self.error(server, 'backlog_add', 'invalid', id='FOO', **dict(ADD, scope=[1]))['field'], 'scope')
        self.assertIn('may not be blank', self.error(server, 'backlog_close', 'usage', id='FOO', reason='  ')['message'])
        self.assertIn('`close` needs the record id', self.error(server, 'backlog_close', 'usage', id='', reason='r')['message'])
        self.error(server, 'backlog_close', 'bad-checkout', id='FOO', reason='r', checkout='relative/path')
        self.assertIn('NOPE', self.error(server, 'backlog_close', 'not-found', id='NOPE', reason='done')['message'])
        with mock.patch.object(opener, 'open_for', side_effect=berr.Failure('the store is unreadable')):
            self.assertIn('unreadable', self.error(server, 'backlog_close', 'failed', id='FOO', reason='r')['message'])
        self.assertEqual(self.tip(), '')


if __name__ == '__main__':
    unittest.main()
