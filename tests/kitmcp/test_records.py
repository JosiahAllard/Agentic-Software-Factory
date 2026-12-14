"""The `kit-records` server (kitlib.kitmcp.records over kitlib.kitmcp.server and kitlib.backlog.write):
the session ceiling for the owner, a role that lists the server, a `capabilities: all` role and an
unlisted one; each backlog write as backlog.py runs it, with the server's session; a row only the
owner may take refused on this path for the owner too (docs/mcp-port.md F2); each error kind; the
audit line `via` mcp; ledger_add as ledger.py add runs it, behind the roles.py `ledger-add` row.

The writes run on a throwaway repository with a bare origin and a pm_data folder in a temp home's
machine config, as tests/backlog/test_audit.py's Tool runs the CLI, on the owner's process tree
(tests/backlog/ownertree.py) so an unmarked session is the owner."""
import json
import os
import tempfile
import unittest
from unittest import mock

from kitlib.backlog import errors as berr
from kitlib.backlog import opener, policy, roles
from kitlib.backlog import store as smod
from kitlib.host import registry, sessionmark
from kitlib.kitmcp import records
from kitlib.kitmcp import server as srv
from kitlib.ledger import rulebook
from kitlib.ledger import write as lwrite
from tests import inproc
from tests.backlog.helpers import ADD_FLAGS, ADD_WHY, kit_json_ref
from tests.backlog.ownertree import setUpModule, tearDownModule  # noqa: F401 - the owner's tree
from tests.gitfixture import TempRepo, fixture_env, rmtree
from tests.home import machine_config
from tests.ledger.test_rulebook import KIT, log_text, rid

BACKLOG = inproc.load_tool('backlog')
NAMES = ['backlog_add', 'backlog_pull', 'backlog_set', 'backlog_block', 'backlog_unblock', 'backlog_release',
         'backlog_close', 'backlog_retire', 'ledger_add']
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
        machine_config(self.home, dict({'pm_data': {'path': self.data}}, **self.config()), case=self)
        self.env = fixture_env({'USERPROFILE': self.home, 'HOME': self.home})
        for name in (sessionmark.ENV, sessionmark.SESSION_NAME_ENV):
            self.env.pop(name, None)
        self.log = os.path.join(self.data, 'audit', 'backlog.jsonl')

    def config(self):
        """The machine config's keys beside pm_data."""
        return {}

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
    def test_the_owner_a_listing_role_and_a_capabilities_all_role_get_the_tools(self):
        """The owner, a role whose capabilities list mcp-kit-records (the coordinator, a builder,
        the docs writer) and a `capabilities: all` role get every tool."""
        for mark in ({}, OWNER, DEEP, {sessionmark.ENV: 'consultant'}, {sessionmark.ENV: 'coordinator'},
                     {sessionmark.ENV: 'senior-worker'}, {sessionmark.ENV: 'docs-writer'}):
            with self.subTest(mark=mark):
                listed = self.server(mark).tool_list()
                self.assertEqual([t['name'] for t in listed], NAMES)
                for t in listed:
                    self.assertEqual(t['annotations'], {'readOnlyHint': False, 'destructiveHint': True})
                    self.assertFalse({'session', 'role', 'branch', 'as', 'host', 'when'}
                                     & set(t['inputSchema']['properties']))
                    if t['name'].startswith('backlog_'):
                        self.assertEqual(t['inputSchema']['required'][:2], ['checkout', 'id'])

    def test_an_unlisted_or_unmarked_host_session_gets_none_and_every_call_is_refused(self):
        for mark in ({sessionmark.ENV: 'analyst'}, {sessionmark.ENV: 'no-such-role'},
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
        # a coordinator's price of the owner-held record (the call the Codex hook leaves to the server)
        err = self.error(self.server({sessionmark.ENV: 'coordinator'}), 'backlog_set', 'refused', id='FOO',
                         priority=4, priority_by='agent')
        self.assertIn('`set-price-owner`', err['message'])
        self.assertEqual(self.tip(), before)
        self.cli('close', 'FOO', '--reason', 'the work is finished')
        self.assertNotEqual(self.tip(), before)

    def test_a_coordinator_prices_an_agent_priced_record(self):
        """A coordinator-marked server's price of a record with no owner hold or price is written
        (set-price, a lead's row): the call the Codex hook leaves to the server."""
        self.cli('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.ok(self.server({sessionmark.ENV: 'coordinator'}), 'backlog_set', id='FOO', priority=4,
                priority_by='agent')
        shown = [l.strip() for l in self.record('FOO')]
        self.assertIn('priority: 4', shown)
        self.assertIn('priority_by: agent', shown)

    def owner_priced(self):
        self.cli('add', 'FOO', '--summary', 'a thing to do', '--scope', 'tools/x.py', *ADD_FLAGS)
        self.cli('set', 'FOO', '--priority', '2', '--priority-by', 'owner')
        return self.server({sessionmark.ENV: 'coordinator'})

    def audited(self, verb):
        self.assertEqual([(x['verb'], x['id'], x['role'], x['via'], x['store_sha'])
                          for x in self.lines() if x['via'] == 'mcp'],
                         [(verb, 'FOO', 'coordinator', 'mcp', self.tip())])

    def test_a_coordinator_retires_an_owner_priced_record(self):
        """The owner's price is no owner gate: a coordinator-marked server's retire of it is a
        lead's `retire`, written and audited via mcp."""
        server = self.owner_priced()
        before = self.tip()
        self.ok(server, 'backlog_retire', id='FOO', why='superseded by a later record')
        self.assertNotEqual(self.tip(), before)
        self.assertTrue(any('ENDED: FOO is no longer' in l for l in self.record('FOO')))
        self.audited('retire')

    def test_a_coordinator_reprices_an_owner_price_naming_who_priced_it(self):
        """With `priority_by` the move is set-price-over-owner, a lead's, written and audited via
        mcp; without it the usage error names the parameter to add, and nothing is written."""
        server = self.owner_priced()
        before = self.tip()
        err = self.error(server, 'backlog_set', 'usage', id='FOO', priority=4)
        self.assertEqual(err['instead'], "give priority_by with the new price: agent for your own "
                         "price, owner for the owner's word (backlog.py --priority-by, kit-records "
                         "priority_by)")
        self.assertEqual(self.tip(), before)
        self.ok(server, 'backlog_set', id='FOO', priority=4, priority_by='agent')
        shown = [l.strip() for l in self.record('FOO')]
        self.assertIn('priority: 4', shown)
        self.assertIn('priority_by: agent', shown)
        self.audited('set')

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


class Ledger(Case):
    """ledger_add: ledger.py add over MCP on a one-file ledger in the temp home, behind the roles.py
    `ledger-add` row (the leads); test_no_row_refuses_every_role is the fail-closed answer of a
    roles.py without it."""

    ENTRY = {'repo': 'kit', 'prov': 'selected', 'q': 'Is it so?', 'a': 'Yes.', 'decides': 'It is so.',
             'source': 'a test'}

    def config(self):
        self.rulings = tempfile.mkdtemp(prefix='kit-rulings-')
        self.addCleanup(rmtree, self.rulings)
        os.makedirs(os.path.join(self.rulings, 'rules'))
        self.ledger = os.path.join(self.rulings, 'LEDGER.md')
        for path, text in ((self.ledger, log_text()),
                           (os.path.join(self.rulings, 'rules', 'kit.md'), KIT.replace('Alpha_Checkout', 'kit'))):
            with open(path, 'w', encoding='utf-8', newline='\n') as fh:
                fh.write(text)
        return {'ledger_path': self.ledger}

    def text(self):
        with open(self.ledger, encoding='utf-8') as fh:
            return fh.read()

    def test_the_owner_and_the_coordinator_add_an_entry_as_the_cli_does(self):
        for n, mark in ((4, OWNER), (5, {sessionmark.ENV: 'coordinator'})):
            with self.subTest(mark=mark):
                self.assertEqual(self.ok(self.server(mark), 'ledger_add', **self.ENTRY), [rid(n)])
                self.assertIn('It is so.', lwrite.show(self.text(), rid(n)))
        self.assertEqual(self.lines(), [])          # a ledger entry is no backlog write: no audit line

    def test_a_rule_change_writes_the_rulebook_with_the_entry(self):
        books = lwrite.load_books(os.path.join(self.rulings, 'rules'))
        checked = rulebook.digest(books, rulebook.target(books, 'kit'), 'Landing', 'landing.fast', 'It is so.')
        self.ok(self.server(OWNER), 'ledger_add', rule='landing.fast', topic='Landing', checked=checked,
                **self.ENTRY)
        self.assertIn('[rule kit.md landing.fast set]', lwrite.show(self.text(), rid(4)))
        with open(os.path.join(self.rulings, 'rules', 'kit.md'), encoding='utf-8') as fh:
            self.assertIn('- landing.fast: It is so. (from %s)' % rid(4), fh.read())

    def test_a_role_the_row_does_not_give_is_refused_in_the_roles_wording_and_nothing_is_written(self):
        before = self.text()
        for role in ('senior-worker', 'docs-writer', 'deep-worker'):
            with self.subTest(role=role):
                err = self.error(self.server({sessionmark.ENV: role}), 'ledger_add', 'refused', **self.ENTRY)
                self.assertIn('`ledger-add`', err['message'])
                self.assertIn("this session's role is %s (kitlib/backlog/roles.py)" % role, err['message'])
                self.assertTrue(err['message'].endswith('; ask a session whose role may'), err)
        server = self.server()      # the ceiling, read at start, passed: the handler checks again
        with mock.patch.object(policy, 'unowned', return_value='a host above'):
            err = self.error(server, 'ledger_add', 'refused', **self.ENTRY)
        self.assertIn('; unmarked but not the owner: a host above;', err['message'])
        self.assertEqual(self.text(), before)

    def test_no_row_refuses_every_role(self):
        with mock.patch.dict(roles.ACTIONS):
            roles.ACTIONS.pop(records.LEDGER_ROW, None)
            err = self.error(self.server(OWNER), 'ledger_add', 'refused', **self.ENTRY)
        self.assertIn('refused for every role', err['message'])

    def test_unpaired_rule_words_are_usage_before_the_write(self):
        before = self.text()
        err = self.error(self.server(OWNER), 'ledger_add', 'usage', rule='landing.fast', **self.ENTRY)
        self.assertIn("--rule needs --topic, the rule's heading", err['message'])
        err = self.error(self.server(OWNER), 'ledger_add', 'usage', topic='Landing', **self.ENTRY)
        self.assertIn('--topic needs --rule KEY', err['message'])
        err = self.error(self.server(OWNER), 'ledger_add', 'usage', rule='landing.fast', topic='Landing',
                         **self.ENTRY)
        self.assertIn('--rule needs --checked', err['message'])
        self.assertEqual(self.error(self.server(OWNER), 'ledger_add', 'invalid', **dict(self.ENTRY, prov='made-up'))
                         ['field'], 'prov')
        self.assertEqual(self.text(), before)

    def test_a_commit_carries_the_entrys_host_and_the_callers_words(self):
        got = lwrite.Written(rid(4), ['a warning'], 'abc1234', 'pushed kit/x')
        self.server(OWNER)          # this process's environment, as the entry starts the server
        server = srv.Server('kit-records', environ=dict(self.env, **OWNER), host='claude')
        with mock.patch.object(lwrite, 'add_entry', return_value=got) as add:
            lines = self.ok(server, 'ledger_add', push=True, title='T', model='M', branch_ok=True, **self.ENTRY)
        self.assertEqual(lines, [rid(4), 'warning: a warning', 'commit abc1234', 'pushed kit/x'])
        _, kw = add.call_args
        self.assertEqual(kw['commit'], lwrite.Commit(True, 'T', True, 'M', 'claude'))
        self.assertEqual(kw['here'], os.path.realpath(self.repo.root))
        self.assertIsNone(kw['rule'])
        with mock.patch.object(lwrite, 'add_entry', return_value=got._replace(warnings=[], sha=None, pushed=None)) as add:
            self.ok(server, 'ledger_add', **self.ENTRY)
        self.assertIsNone(add.call_args[1]['commit'])

    def test_with_no_entry_host_the_commit_host_is_pm_kit_host_else_the_default(self):
        """The plugin entry passes no host (mcp/kit_server.py): the server environment's
        PM_KIT_HOST names it, blank or unset is the hosts.json default; this process's own
        PM_KIT_HOST is never read."""
        got = lwrite.Written(rid(4), [], 'abc1234', None)
        self.server(OWNER)
        other = next(name for name in registry.load() if name != registry.default())
        os.environ[registry.ENV] = other            # this process's: not the server's
        for value, want in ((other, other), ('', registry.default()), (None, registry.default())):
            with self.subTest(value=value):
                env = dict(self.env, **OWNER)
                env.pop(registry.ENV, None)
                if value is not None:
                    env[registry.ENV] = value
                server = srv.Server('kit-records', environ=env)
                with mock.patch.object(lwrite, 'add_entry', return_value=got) as add:
                    self.ok(server, 'ledger_add', commit=True, **self.ENTRY)
                self.assertEqual(add.call_args[1]['commit'].provider, want)

    def test_a_host_name_hosts_json_lacks_is_usage_and_nothing_is_written(self):
        self.server(OWNER)
        for env, host in (({registry.ENV: 'no-such-host'}, None), ({}, 'no-such-host')):
            with self.subTest(env=env, host=host):
                server = srv.Server('kit-records', environ=dict(self.env, **dict(OWNER, **env)), host=host)
                with mock.patch.object(lwrite, 'add_entry') as add:
                    err = self.error(server, 'ledger_add', 'usage', push=True, **self.ENTRY)
                self.assertTrue(err['message'].startswith('host: '), err)
                self.assertIn('no-such-host', err['message'])
                add.assert_not_called()
        with mock.patch.object(lwrite, 'add_entry', return_value=lwrite.Written(rid(4), [], None, None)) as add:
            self.ok(srv.Server('kit-records', environ=dict(self.env, **dict(OWNER, **{registry.ENV: 'no-such-host'}))),
                    'ledger_add', **self.ENTRY)      # no commit: no host is read
        add.assert_called_once()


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
