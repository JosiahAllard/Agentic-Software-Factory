"""The `kit` read server (kitlib.kitmcp.read over kitlib.kitmcp.server): each tool calls the kitlib
function its CLI calls with the arguments the CLI would pass, and returns its lines and exit code;
each tool's error result; the server's contract (the session from the environment only, no
identity argument, the error mapping, `instead` on every error); and mcp/kit_server.py as a process.

The shared functions are patched where a real run would read the machine (the ledger's machine
config, the backlog store, the lock store, the preflight report); codemap, checkout and
worktree_paths run for real on a temp repository."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from kitlib import kitmcp, kitroot
from kitlib.backlog import errors as berr
from kitlib.backlog import offer as omod
from kitlib.config import ConfigError
from kitlib.host import content as hc
from kitlib.host import sessionmark
from kitlib.kitmcp import read
from kitlib.kitmcp import server as srv
from kitlib.ledger import errors as lerr
from kitlib.ledger import views as lviews
from kitlib.modulemap import MapError
from tests import gitfixture
from tests.lock.helpers import REPO, clean_env

ENTRY = os.path.join(REPO, 'mcp', 'kit_server.py')
# docs/mcp-port.md "Servers and tools": the `kit` server's tools.
NAMES = ('doc_find', 'doc_section', 'doc_tools', 'codemap', 'module_map_scope', 'ledger_rules', 'ledger_list',
         'ledger_show', 'backlog_next', 'backlog_show', 'backlog_find', 'backlog_list', 'preflight', 'landed',
         'review_pack', 'branch_overlap', 'worktree_paths', 'land_queue')


def outcome(code, *lines):
    return SimpleNamespace(code=code, lines=list(lines))


def emit(code, *lines):
    """A shared function's stand-in: says `lines` through its out callback (the second argument),
    returns `code`."""
    def run(root, out, **kw):
        for line in lines:
            out(line)
        return code
    return run


class Case(unittest.TestCase):
    def setUp(self):
        self.repo = gitfixture.TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.top = srv.checkout({'checkout': self.repo.root})
        self.server = srv.Server('kit', environ={})

    def call(self, name, server=None, **args):
        args.setdefault('checkout', self.repo.root)
        return (server or self.server).call(name, args)

    def ok(self, name, **args):
        payload, is_error = self.call(name, **args)
        self.assertFalse(is_error, payload)
        self.assertIs(payload['ok'], True)
        return payload

    def error(self, name, code, **args):
        payload, is_error = self.call(name, **args)
        self.assertTrue(is_error, payload)
        self.assertIs(payload['ok'], False)
        err = payload['error']
        self.assertEqual(err['code'], code, err)
        self.assertEqual(sorted(set(err) - {'trace'}), ['code', 'field', 'instead', 'message'])
        return err


class Docs(Case):
    def test_doc_find(self):
        with mock.patch('kitlib.docs.index.run', side_effect=emit(1, 'no entry')) as run:
            self.assertEqual(self.ok('doc_find', words='lock api'), {'ok': True, 'code': 1, 'lines': ['no entry']})
        self.assertEqual(run.call_args.args[0], self.top)
        self.assertEqual(run.call_args.kwargs, {'find': 'lock api'})
        self.assertEqual(self.error('doc_find', 'usage', words='  ')['field'], 'words')
        self.assertEqual(self.error('doc_find', 'invalid')['field'], 'words')

    def test_doc_section_and_doc_tools(self):
        with mock.patch('kitlib.docs.index.run', side_effect=emit(0, '## H', 'text')) as run:
            self.assertEqual(self.ok('doc_section', heading='H', doc='a.md')['lines'], ['## H', 'text'])
            self.assertEqual(run.call_args.kwargs, {'section': 'H', 'doc': 'a.md'})
            self.ok('doc_tools')
            self.assertEqual(run.call_args.kwargs, {'tools': True})
        self.error('doc_section', 'invalid')
        self.assertEqual(self.error('doc_tools', 'invalid', stale=True)['field'], 'stale')

    def test_codemap_runs_on_the_checkout(self):
        self.repo.write('pkg/a.py', 'class Box:\n    def lid(self):\n        pass\n')
        lines = self.ok('codemap', file='pkg/a.py')['lines']
        self.assertEqual(lines[0], 'pkg/a.py  3 lines')
        self.assertTrue(any('class Box' in line for line in lines), lines)
        self.assertTrue(any('lid()' in line for line in lines), lines)
        self.assertEqual(self.error('codemap', 'usage', path='pkg')['field'], 'path')

    def test_module_map_scope(self):
        with mock.patch('kitlib.config.load', return_value='cfg') as load, \
                mock.patch('kitlib.modulemap.check.run', return_value=outcome(0, 'scope: base')) as run:
            self.assertEqual(self.ok('module_map_scope', base='main')['lines'], ['scope: base'])
        load.assert_called_once_with(self.top)
        run.assert_called_once_with(self.top, 'cfg', 'scope', base_rev='main')
        self.assertEqual(self.error('module_map_scope', 'usage', base='-x')['field'], 'base')

    def test_a_config_or_map_error_is_a_refusal_not_internal(self):
        with mock.patch('kitlib.config.load', side_effect=ConfigError('bad "modules"')):
            err = self.error('module_map_scope', 'refused')
        self.assertEqual(err['message'], 'kit configuration: bad "modules"')
        with mock.patch('kitlib.config.load', return_value='cfg'), \
                mock.patch('kitlib.modulemap.check.run', side_effect=MapError('no map')):
            self.assertEqual(self.error('module_map_scope', 'failed')['message'], 'NOT CHECKED: no map')


class Ledger(Case):
    def setUp(self):
        super().setUp()
        p = mock.patch('kitlib.ledger.views.ledger_files', return_value=('found', ['r']))
        self.files = p.start()
        self.addCleanup(p.stop)

    def test_ledger_rules(self):
        with mock.patch('kitlib.ledger.views.rules_lines', return_value=(['## T', 'rule'], ['no book'], 1)) as rl:
            self.assertEqual(self.ok('ledger_rules', repo='kit', topic='x'),
                             {'ok': True, 'code': 1, 'lines': ['## T', 'rule'], 'warnings': ['no book']})
        self.files.assert_called_once_with(self.top)
        rl.assert_called_once_with('found', repo='kit', every=False, sources=False, topic='x')
        # Neither --repo nor --all: the shared function's own Usage.
        self.assertIn('--repo', self.error('ledger_rules', 'usage')['message'])

    def test_a_failed_read_carries_its_warnings(self):
        with mock.patch('kitlib.ledger.views.rules_lines',
                        side_effect=lerr.Failed('no rulebooks in R', warnings=['book b would not load'])):
            err = self.error('ledger_rules', 'failed', all=True)
        self.assertEqual(err['message'], 'book b would not load; no rulebooks in R')

    def test_ledger_list(self):
        with mock.patch('kitlib.ledger.views.list_lines', return_value=['K-1 | 2026-12-01 | x']) as ll:
            self.assertEqual(self.ok('ledger_list', prov='typed', since='2026-12-01')['lines'],
                             ['K-1 | 2026-12-01 | x'])
        ll.assert_called_once_with('found', repo=None, prov='typed', since='2026-12-01')
        with mock.patch('kitlib.ledger.views.list_lines', side_effect=lviews.FilterUsage('bad since')):
            self.error('ledger_list', 'usage', prov='typed', since='x')
        self.assertEqual(self.error('ledger_list', 'invalid', prov='made-up', since='2026-12-01')['field'], 'prov')

    def test_ledger_show(self):
        with mock.patch('kitlib.ledger.views.show_block', return_value='### K-1\nbody') as sb:
            self.assertEqual(self.ok('ledger_show', id='K-1')['lines'], ['### K-1', 'body'])
        sb.assert_called_once_with('found', 'K-1')
        with mock.patch('kitlib.ledger.views.show_block', side_effect=lerr.Failed('not found: K-9')):
            self.assertEqual(self.error('ledger_show', 'failed', id='K-9')['message'], 'not found: K-9')
        with mock.patch('kitlib.ledger.views.show_block', side_effect=lerr.Refused('git refused')):
            self.error('ledger_show', 'refused', id='K-1')


class Backlog(Case):
    def setUp(self):
        super().setUp()
        self.ctx, self.snap = object(), object()
        p1 = mock.patch('kitlib.backlog.opener.open_for', return_value=self.ctx)
        p2 = mock.patch('kitlib.backlog.opener.load_for_read', return_value=(self.snap, None))
        self.open_for, self.load = p1.start(), p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def view(self, name, *lines, raises=None):
        def run(ctx, snap, out, *a, **kw):
            self.assertIs(ctx, self.ctx)
            self.assertIs(snap, self.snap)
            for line in lines:
                out(line)
            if raises is not None:
                raise raises
        return mock.patch('kitlib.backlog.views.' + name, side_effect=run)

    def test_backlog_next_reads_the_local_copy_as_the_servers_session(self):
        from kitlib.worktree import quiet as wquiet
        self.load.return_value = (self.snap, 'a note')
        with self.view('next_lines', 'NEXT (1 offered)') as v:
            self.assertEqual(self.ok('backlog_next', cap=2, **{'with': ['A-1']})['lines'],
                             ['NOTE: a note', 'NEXT (1 offered)'])
        self.open_for.assert_called_once_with(self.top, fetch=False, session=None, branch=None,
                                              probes=wquiet.PROBES)
        self.load.assert_called_once_with(self.ctx, 'next')
        self.assertEqual(v.call_args.kwargs, {'show_all': False, 'cap': 2, 'seeds': ['A-1']})
        self.assertEqual(self.error('backlog_next', 'invalid', **{'with': [1]})['field'], 'with')

    def test_the_session_is_the_environments_never_an_argument(self):
        for env, want in (({sessionmark.SESSION_NAME_ENV: 'kit-a1'}, 'kit-a1'),
                          ({sessionmark.SESSION_NAME_ENV: ''}, None), ({}, None)):
            with self.subTest(env=env):
                self.open_for.reset_mock()
                with self.view('find_lines', 'hit'):
                    self.ok('backlog_find', server=srv.Server('kit', environ=env), text='x')
                self.assertEqual(self.open_for.call_args.kwargs['session'], want)
        self.assertEqual(self.error('backlog_find', 'invalid', text='x', session='kit-a1')['field'], 'session')

    def test_backlog_show_and_an_ended_record(self):
        with self.view('show_lines', 'A-1  rank 1') as v:
            self.assertEqual(self.ok('backlog_show', id='A-1')['lines'], ['A-1  rank 1'])
        self.assertEqual(v.call_args.args[3], 'A-1')
        with self.view('show_lines', raises=berr.Ended('A-1 was closed by abc123')):
            self.assertEqual(self.ok('backlog_show', id='A-1'),
                             {'ok': True, 'code': 0, 'lines': ['ENDED: A-1 was closed by abc123']})
        with self.view('show_lines', raises=berr.NotFound('no record A-9')):
            self.assertEqual(self.error('backlog_show', 'not-found', id='A-9')['message'], 'no record A-9')

    def test_backlog_list(self):
        with self.view('list_lines', 'row') as v:
            self.ok('backlog_list', blocked=True, status='open', area='kit')
        self.assertEqual(v.call_args.kwargs, {'orphans': False, 'blocked': True, 'on': None,
                                              'needs_priority': False, 'status': 'open', 'area': 'kit'})
        self.assertEqual(self.error('backlog_list', 'invalid', status='done')['field'], 'status')

    def test_a_refusal_carries_its_instead(self):
        self.open_for.side_effect = berr.Refusal('the default store is empty. Instead: name the store with -C')
        err = self.error('backlog_list', 'refused')
        self.assertEqual((err['message'], err['instead']), ('the default store is empty.', 'name the store with -C'))
        self.open_for.side_effect = berr.Usage('`find` needs some text to look for')
        self.assertEqual(self.error('backlog_find', 'usage', text='x')['instead'], '')
        self.open_for.side_effect = berr.Failure('git failed')
        self.error('backlog_find', 'failed', text='x')

    def test_a_partition_error_is_partition_not_internal(self):
        with self.view('next_lines', raises=omod.PartitionError('3 files in no bucket')):
            err = self.error('backlog_next', 'partition')
        self.assertIn('3 files in no bucket', err['message'])


class Branches(Case):
    def test_preflight_never_fetches(self):
        lines = ['repo  Z:\\a\\b', 'dirty  0']
        with mock.patch('kitlib.config.load', return_value='cfg'), \
                mock.patch('kitlib.preflight.report.report', return_value=lines) as rep, \
                mock.patch('kitlib.preflight.report.brief', return_value=lines[:1]):
            self.assertEqual(self.ok('preflight')['lines'], ['repo  Z:/a/b'])
            self.assertEqual(self.ok('preflight', full=True)['lines'], ['repo  Z:/a/b', 'dirty  0'])
        self.assertEqual(rep.call_args.args[:2], (self.top, 'cfg'))
        self.assertEqual(rep.call_args.kwargs, {'base': None, 'fetch': False, 'python': kitroot.python()})
        self.assertEqual(self.error('preflight', 'usage', base='-x')['field'], 'base')
        with mock.patch('kitlib.config.load', side_effect=ConfigError('bad')):
            self.error('preflight', 'refused')

    def test_landed(self):
        with mock.patch('kitlib.landed.look', return_value=outcome(1, 'NOT LANDED: kit/x')) as look:
            self.assertEqual(self.ok('landed', ref='kit/x'), {'ok': True, 'code': 1, 'lines': ['NOT LANDED: kit/x']})
        look.assert_called_once_with(self.top, 'kit/x')
        for bad in ('', '-x'):
            self.assertEqual(self.error('landed', 'usage', ref=bad)['field'], 'ref')

    def test_review_pack(self):
        with mock.patch('kitlib.reviewpack.pack', return_value=outcome(0, 'PACK')) as pack:
            self.ok('review_pack', ref='kit/x', diff='a.py')
        pack.assert_called_once_with(self.top, 'kit/x', None, 'a.py')
        self.assertEqual(self.error('review_pack', 'invalid')['field'], 'ref')

    def test_branch_overlap(self):
        with mock.patch('kitlib.worktree.overlap.look', return_value=outcome(0, 'CLEAR')) as look:
            self.assertEqual(self.ok('branch_overlap', files=['a/**'])['lines'], ['CLEAR'])
        look.assert_called_once_with(self.top, files=['a/**'], branch=None, base=None)
        self.error('branch_overlap', 'usage', files=['a'], ref='kit/x')
        self.error('branch_overlap', 'usage')

    def test_a_work_tree_branch_overlap_cannot_name(self):
        """overlap.work_tree's two failures: 'usage' is the caller's to fix (a usage error on
        checkout); any other is no answer (an ok result, CANNOT ANSWER, code CANNOT)."""
        from kitlib.worktree import overlap
        for fail, why in (('usage', '-C: R is in no git work tree'), ('cannot', 'git could not name it')):
            with self.subTest(fail=fail), \
                    mock.patch('kitlib.worktree.overlap.work_tree', return_value=(None, fail, why)) as wt, \
                    mock.patch('kitlib.worktree.overlap.look') as look:
                payload, is_error = self.call('branch_overlap', files=['a'])
                if fail == 'usage':
                    self.assertTrue(is_error, payload)
                    self.assertEqual((payload['error']['code'], payload['error']['field'],
                                      payload['error']['message']), ('usage', 'checkout', why))
                else:
                    self.assertFalse(is_error, payload)
                    self.assertEqual(payload, {'ok': True, 'code': overlap.CANNOT,
                                               'lines': ['CANNOT ANSWER: %s' % why]})
                wt.assert_called_once_with(self.top)
                look.assert_not_called()

    def test_worktree_paths_runs_on_the_checkout(self):
        wt = srv.checkout({'checkout': self.repo.worktree('wt', branch='kit/wt')})
        got = self.ok('worktree_paths', checkout=wt, paths=['notes/a.txt', self.repo.root])
        self.assertEqual(got['code'], 2)
        self.assertEqual(os.path.normcase(got['lines'][0]), os.path.normcase(os.path.join(wt, 'notes', 'a.txt')))
        self.assertTrue(got['lines'][1].startswith('REFUSED: '), got['lines'])
        main = self.ok('worktree_paths', paths=['a.txt'])
        self.assertEqual(main['code'], 2)
        self.assertIn('MAIN checkout', main['lines'][0])
        # No path is a usage error, as the CLI's `PATH...` (nargs='+') makes it.
        self.assertEqual(self.error('worktree_paths', 'usage', checkout=wt, paths=[])['field'], 'paths')

    def test_land_queue(self):
        with mock.patch('kitlib.lock.store.Store') as store, \
                mock.patch('kitlib.landing.lander.queue', return_value=outcome(0, 'lock  free')) as queue:
            self.assertEqual(self.ok('land_queue')['lines'], ['lock  free'])
        queue.assert_called_once_with(self.top, store.return_value)

    def test_a_refused_land_queue_refuses_the_call(self):
        from kitlib import gate
        refused = outcome(gate.REFUSED, 'REFUSED: the landing queue of R cannot be read: boom')
        with mock.patch('kitlib.lock.store.Store'), mock.patch('kitlib.landing.lander.queue', return_value=refused):
            err = self.error('land_queue', 'refused')
        self.assertEqual(err['message'], 'the landing queue of R cannot be read: boom')


class Contract(Case):
    def test_the_tools(self):
        self.assertEqual(tuple(read.TOOLS), NAMES)
        listed = self.server.tool_list()
        self.assertEqual([t['name'] for t in listed], list(NAMES))
        for t in listed:
            self.assertEqual(t['annotations'], {'readOnlyHint': True, 'destructiveHint': False})

    def test_no_schema_takes_an_identity_and_every_one_takes_a_checkout(self):
        for name, (_, schema) in read.TOOLS.items():
            with self.subTest(name):
                self.assertFalse({'session', 'role', 'branch'} & set(schema['properties']))
                self.assertIn('checkout', schema['required'])
                self.assertIs(schema['additionalProperties'], False)

    def test_the_servers_are_kit_server_names(self):
        self.assertLessEqual(set(kitmcp.SERVERS), set(hc.KIT_SERVERS))
        self.assertEqual(set(hc.KIT_SERVERS.values()) - set(hc.CAPABILITIES), set())
        self.assertEqual(hc.WRITE_SERVERS, ('kit-records', 'kit-coord', 'kit-land', 'kit-git'))
        self.assertIs(kitmcp.tool_module('kit'), read)

    def test_a_bad_checkout(self):
        self.assertEqual(self.error('doc_tools', 'bad-checkout', checkout='repo')['field'], 'checkout')
        plain = tempfile.mkdtemp(dir=self.repo.base)
        with mock.patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': self.repo.base}):
            self.error('doc_tools', 'bad-checkout', checkout=plain)
        payload, is_error = self.server.call('doc_tools', {})
        self.assertEqual((is_error, payload['error']['field']), (True, 'checkout'))

    def test_an_unknown_tool_and_an_internal_error(self):
        self.assertEqual(self.error('lock_snapshot', srv.UNKNOWN_TOOL)['field'], 'name')
        with mock.patch('kitlib.docs.index.run', side_effect=RuntimeError('bug')):
            err = self.error('doc_tools', 'internal')
        self.assertEqual(err['message'], 'RuntimeError: bug')

    def test_refusal_maps_only_kitlib_refusals(self):
        self.assertIsNone(srv.refusal(OSError('disk')))
        self.assertIsNone(srv.refusal(ValueError('x')))
        self.assertEqual(srv.refusal(lerr.Usage('u')).error['code'], 'usage')
        self.assertEqual(srv.refusal(berr.Ended('e')).error['code'], 'not-found')   # its handler shows it


class Entry(unittest.TestCase):
    """mcp/kit_server.py as a process: initialize and tools/list read nothing."""

    def run_entry(self, *args, text=''):
        return subprocess.run([sys.executable, ENTRY, *args], input=text, capture_output=True, text=True,
                              encoding='utf-8', env=clean_env(), cwd=REPO, timeout=60,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_it_lists_the_read_tools(self):
        requests = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}},
                    {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
        r = self.run_entry('kit', text=''.join(json.dumps(q) + '\n' for q in requests))
        self.assertEqual(r.returncode, 0, r.stderr)
        first, second = [json.loads(line) for line in r.stdout.splitlines()]
        self.assertEqual(first['result']['serverInfo']['name'], 'kit')
        self.assertEqual([t['name'] for t in second['result']['tools']], list(NAMES))

    def test_a_server_not_built_or_none_exits_2(self):
        for args in (('kit-nope',), (), ('kit', 'more')):
            with self.subTest(args=args):
                r = self.run_entry(*args)
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn('name one built kit MCP server', r.stderr)
                self.assertEqual(r.stdout, '')


if __name__ == '__main__':
    unittest.main()
