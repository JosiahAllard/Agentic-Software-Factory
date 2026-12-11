"""The `kit-land` server (kitlib.kitmcp.land over kitlib.kitmcp.server): the session ceiling, the
verdict tools' roles.py row and session, each tool's checkout, verdict_add and verdict_carry as
verdict.py's queueing calls answer, land_submit as land.py --submit (its arity checks, the
arguments submit_landing gets, the same lines and code as the CLI on a refusal, its event-log
note), gate_run's start, and land_result and gate_result as the shared functions answer by run id.

The verdict, checkout and argument cases run on a throwaway repository with a bare origin
(tests/gitfixture.py); the submit parity and land_result cases on the landing fixtures
(tests/landing/test_land_submit.py), gate_result on the detached gate's
(tests/gate/test_detached.py). A result tool's wait is the shared function's own, so each case
binds it to no wait (functools.partial) and checks the tool answers exactly what that function
answers."""
import functools
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from kitlib import gate as G
from kitlib import kitroot
from kitlib.coordstate import log as coordlog
from kitlib.gate import detached
from kitlib.gate import result as gresult
from kitlib.host import sessionmark
from kitlib.kitmcp import land
from kitlib.kitmcp import server as srv
from kitlib.landing import submit
from kitlib.lock.store import LockError
from kitlib.records import verdict_entry
from tests import gitfixture
from tests.gate import test_detached as td
from tests.landing import test_land_submit as tls
from tests.landing.test_land import BRANCH, KIT_ROOT

NAMES = ['verdict_add', 'verdict_carry', 'land_submit', 'land_result', 'gate_run', 'gate_result']
SESSION = 'coord-1'
COORD = {sessionmark.ENV: 'coordinator', sessionmark.SESSION_NAME_ENV: SESSION}


def adapter_module(**readers):
    """A review host's adapter module whose ADAPTER makes only `readers`."""
    return SimpleNamespace(ADAPTER=SimpleNamespace(**readers))


class Case(unittest.TestCase):
    """self.main: the main checkout of a repository with a bare origin; self.tree: a linked
    worktree in the claude worktree folder on kit/a, one commit (notes.txt) ahead of main."""

    def setUp(self):
        env = mock.patch.dict(os.environ, gitfixture.fixture_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.fx = gitfixture.TempRepo(branch='main', bare_remote=True)
        self.addCleanup(self.fx.cleanup)
        self.main = os.path.realpath(self.fx.root)
        self.tree = self.fx.worktree('a')
        self.fx.write('notes.txt', 'n\n', root=self.tree)
        self.tip = self.fx.commit('notes', 'notes.txt', cwd=self.tree)
        self.loads = []
        self.server = self.make()

    def load(self):
        self.loads.append(1)
        return adapter_module()

    def make(self, environ=None, load_adapter=None):
        return srv.Server('kit-land', environ=dict(COORD) if environ is None else environ,
                          load_adapter=load_adapter or self.load)

    def call(self, name, server=None, **args):
        return (server or self.server).call(name, args)

    def ok(self, name, server=None, **args):
        payload, is_error = self.call(name, server, **args)
        self.assertFalse(is_error, payload)
        return payload

    def error(self, name, code, server=None, **args):
        payload, is_error = self.call(name, server, **args)
        self.assertTrue(is_error, payload)
        self.assertEqual(payload['error']['code'], code, payload)
        return payload['error']

    def entry(self, **over):
        e = {'checkout': self.main, 'branch': 'kit/a', 'tip': self.tip, 'verdict': 'LAND',
             'risk': 'Low', 'reviewer': 'pm-kit:reviewer', 'reviewer_model': 'opus',
             'reviewer_id': 'agent-r1', 'author': 'Kit Test / strong-worker',
             'range': '%s..%s' % (self.fx.initial, self.tip)}
        e.update(over)
        return e

    def queued(self, branch='kit/a'):
        path = verdict_entry.entry_path(self.fx.common_dir(), branch)
        if not os.path.isfile(path):
            return None
        with open(path, encoding='utf-8') as f:
            return json.load(f)


class Ceiling(Case):

    def test_the_coordinator_and_the_lander_get_the_six_tools(self):
        for role in ('coordinator', 'lander'):
            with self.subTest(role=role):
                listed = self.make({sessionmark.ENV: role}).tool_list()
                self.assertEqual([t['name'] for t in listed], NAMES)
                for t in listed:
                    self.assertEqual(t['annotations'], {'readOnlyHint': False, 'destructiveHint': True})
                    self.assertFalse({'session', 'role'} & set(t['inputSchema']['properties']))

    def test_a_role_without_the_capability_gets_no_tools_and_every_call_is_refused(self):
        for env in ({sessionmark.ENV: 'strong-worker', sessionmark.SESSION_NAME_ENV: SESSION},
                    {sessionmark.ENV: 'no-such-role'}):
            with self.subTest(env=env):
                server = self.make(env)
                self.assertEqual(server.tool_list(), [])
                err = self.error('verdict_add', 'refused', server, **self.entry())
                self.assertIn('mcp-kit-land', err['message'])
                err = self.error('land_result', 'refused', server, run_id='a' * 16)
                self.assertIn('mcp-kit-land', err['message'])
                self.assertIsNone(self.queued())

    def test_only_the_coordinator_and_the_lander_list_the_capability(self):
        listing = re.compile(r'^capabilities:\s*\[(.*)\]\s*$', re.M)
        folder = os.path.join(KIT_ROOT, 'content', 'roles')
        named = []
        for name in sorted(os.listdir(folder)):
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                m = listing.search(f.read())
            if m and 'mcp-kit-land' in [c.strip() for c in m.group(1).split(',')]:
                named.append(name)
        self.assertEqual(named, ['coordinator.md', 'lander.md'])


class VerdictTools(Case):

    def test_verdict_add_queues_with_the_servers_session(self):
        payload = self.ok('verdict_add', **self.entry(records=['KIT-X']))
        self.assertEqual((payload['code'], payload['lines'][-1]), (0, 'QUEUED kit/a %s' % self.tip),
                         payload)
        got = self.queued()
        self.assertEqual((got['session'], got['reviewer_id'], got['records']),
                         (SESSION, 'agent-r1', ['KIT-X']))
        # agent_code_review, then (none made) agent_models and agent_verdict: each ask loads
        self.assertEqual(self.loads, [1, 1, 1])

    def test_a_bad_verdict_or_risk_is_the_queues_usage_and_queues_nothing(self):
        for field, value, line in (
                ('verdict', 'MAYBE', "USAGE: verdict is one of LAND | LAND WITH FOLLOW-UP, not 'MAYBE'"),
                ('risk', 'Huge', "USAGE: risk is one of Low | Medium | High, not 'Huge'")):
            with self.subTest(field=field):
                payload = self.ok('verdict_add', **self.entry(**{field: value}))
                self.assertEqual((payload['code'], payload['lines']), (2, [line]))
                self.assertIsNone(self.queued())
        self.assertEqual(self.loads, [])                # no reader asked for a malformed entry

    def test_a_non_string_record_is_invalid(self):
        err = self.error('verdict_add', 'invalid', **self.entry(follow_ups=['KIT-X', 3]))
        self.assertEqual(err['field'], 'follow_ups')
        self.assertIsNone(self.queued())

    def test_a_loader_that_raises_answers_not_done_and_the_server_answers_the_next_call(self):
        def broken():
            self.loads.append(1)
            raise ImportError('missing adapter')
        server = self.make(load_adapter=broken)
        for _ in range(2):                              # each ask loads afresh
            payload = self.ok('verdict_add', server, **self.entry())
            self.assertEqual(payload['code'], 1, payload)
            self.assertEqual(payload['lines'], ['NOT DONE: cannot load the selected review host: '
                                                'missing adapter'])
        self.assertEqual(self.loads, [1, 1])
        self.assertIsNone(self.queued())
        payload = self.ok('verdict_carry', server, checkout=self.main, branch='kit/a')
        self.assertEqual((payload['code'], payload['lines']), (1, ['NOT QUEUED: kit/a']))

    def test_a_server_with_no_readers_refuses_verdict_add_and_queues_nothing(self):
        server = srv.Server('kit-land', environ=dict(COORD))          # no load_adapter
        self.assertIsNone(server.caller.readers)
        payload = self.ok('verdict_add', server, **self.entry())
        self.assertEqual(payload['code'], 2, payload)
        self.assertEqual(len(payload['lines']), 1)
        self.assertTrue(payload['lines'][0].startswith('REFUSED: this server was built with no '
                                                       'review host readers'), payload)
        self.assertIsNone(self.queued())

    def test_verdict_carry_answers_as_verdict_py_carry(self):
        self.ok('verdict_add', **self.entry())
        payload = self.ok('verdict_carry', checkout=self.main, branch='kit/a')
        self.assertEqual(payload['code'], 1, payload)
        self.assertTrue(payload['lines'][0].startswith('NOT CARRIED: '), payload)

    def test_no_session_is_refused_and_nothing_is_queued(self):
        server = self.make({sessionmark.ENV: 'coordinator'})
        for name, args in (('verdict_add', self.entry()),
                           ('verdict_carry', {'checkout': self.main, 'branch': 'kit/a'})):
            with self.subTest(name=name):
                err = self.error(name, 'refused', server, **args)
                self.assertIn('PM_KIT_SESSION_NAME', err['message'])
        self.assertIsNone(self.queued())
        self.assertEqual(self.loads, [])

    def test_the_lander_passes_the_ceiling_but_not_the_verdict_queue_row(self):
        """The lander lists mcp-kit-land, but roles.py's verdict-queue row is the leads'
        (server.row_refusal): its verdict tools are refused, its other tools are served."""
        lander = self.make({sessionmark.ENV: 'lander', sessionmark.SESSION_NAME_ENV: SESSION})
        for name, args in (('verdict_add', self.entry()),
                           ('verdict_carry', {'checkout': self.main, 'branch': 'kit/a'})):
            with self.subTest(name=name):
                err = self.error(name, 'refused', lander, **args)
                self.assertEqual(err['message'] + (' ' + err['instead'] if err['instead'] else ''),
                                 srv.row_refusal(land.VERDICT_ROW, {sessionmark.ENV: 'lander'}))
        self.assertIsNone(self.queued())
        self.assertEqual(self.ok('land_result', lander, run_id='zz')['code'], G.USAGE)


class Checkouts(Case):

    def test_the_main_only_tools_refuse_a_linked_worktree(self):
        calls = (('verdict_add', self.entry(checkout=self.tree)),
                 ('verdict_carry', {'checkout': self.tree, 'branch': 'kit/a'}),
                 ('land_submit', {'checkout': self.tree, 'branches': ['kit/a'],
                                  'expect_tips': [self.tip], 'reviewed_by': ['agent-r1']}))
        with mock.patch.object(submit, 'submit_landing') as sub:
            for name, args in calls:
                with self.subTest(name=name):
                    err = self.error(name, 'bad-checkout', **args)
                    self.assertIn('is not the main checkout', err['message'])
        sub.assert_not_called()
        self.assertIsNone(self.queued())

    def test_gate_run_refuses_the_main_checkout_and_a_tree_outside_its_folder(self):
        outside = os.path.join(os.path.realpath(self.fx.base), 'scratch')
        self.fx.git('worktree', 'add', '-q', '--detach', outside, 'main')
        with mock.patch.object(detached, 'start_gate') as start:
            err = self.error('gate_run', 'bad-checkout', checkout=self.main)
            self.assertIn('is in the MAIN checkout', err['message'])
            self.assertIn('gate.py -C <worktree>', err['message'])
            err = self.error('gate_run', 'refused', checkout=outside)
            self.assertIn('is not one folder directly in', err['message'])
        start.assert_not_called()

    def test_gate_run_starts_the_kits_gate_on_the_worktree_with_the_servers_environment(self):
        env = dict(COORD, MARK='this server')
        server = self.make(env)
        started = G.Outcome(G.OK, ['STARTED gate kit/a at x: run %s' % ('a' * 16)])
        with mock.patch.object(detached, 'start_gate', return_value=started) as start:
            payload = self.ok('gate_run', server, checkout=self.tree)
        self.assertEqual((payload['code'], payload['lines']), (0, started.lines))
        (top, tool), kw = start.call_args
        self.assertEqual(os.path.normcase(top), os.path.normcase(os.path.realpath(self.tree)))
        self.assertEqual(tool, kitroot.tool('gate'))
        self.assertIs(kw['environ'], server.caller.environ)
        self.assertEqual(kw['environ']['MARK'], 'this server')


class LandSubmitArgs(Case):
    """land_submit's own checks and what it hands submit_landing (mocked)."""

    def submit_args(self, **over):
        a = {'checkout': self.main, 'branches': ['kit/a'], 'expect_tips': [self.tip],
             'reviewed_by': ['agent-r1']}
        a.update(over)
        return a

    def test_land_py_s_arity_checks_are_usage_and_nothing_is_called(self):
        with mock.patch.object(submit, 'submit_landing') as sub:
            for over, field, text in (
                    ({'branches': []}, 'branches', 'name the branch to land (or several: a batch)'),
                    ({'expect_tips': []}, 'expect_tips', 'one expect_tip per branch is required'),
                    ({'wait': -1}, 'wait', 'wait is 0 or more seconds')):
                with self.subTest(field=field):
                    err = self.error('land_submit', 'usage', **self.submit_args(**over))
                    self.assertEqual((err['field'], err['message']), (field, text))
            err = self.error('land_submit', 'invalid', **self.submit_args(reviewed_by=[1]))
            self.assertEqual(err['field'], 'reviewed_by')
        sub.assert_not_called()

    def test_submit_landing_gets_the_kits_land_py_its_flags_no_wait_result_and_the_environment(self):
        env = dict(COORD, MARK='this server')
        server = self.make(env)
        said = G.Outcome(G.OK, ['SUBMITTED kit/a'], output='out.log')
        with mock.patch.object(submit, 'submit_landing', return_value=said) as sub:
            payload = self.ok('land_submit', server, **self.submit_args(
                expect_main=self.fx.initial, summary='add notes', wait=5, log_dir='L', fresh=True))
        self.assertEqual((payload['code'], payload['lines']), (0, ['SUBMITTED kit/a']))
        (top, tool, branches, tips, reviewed_by), kw = sub.call_args
        self.assertEqual((os.path.normcase(top), tool, branches, tips, reviewed_by),
                         (os.path.normcase(self.main), kitroot.tool('land'), ['kit/a'], [self.tip],
                          ['agent-r1']))
        self.assertIs(kw.pop('environ'), server.caller.environ)
        self.assertEqual(kw, {'expect_main': self.fx.initial, 'summary': 'add notes', 'fresh': True,
                              'keep_branch': False, 'wait': 5, 'log_dir': 'L', 'wait_result': False})

    def test_a_taken_submission_notes_one_land_submit_event(self):
        temp = tempfile.mkdtemp(prefix='kit-agent-temp-')
        self.addCleanup(gitfixture.rmtree, temp)
        env = dict(COORD, AGENT_TEMP=temp)
        files = coordlog.start(env, slug='repo-x').files
        said = G.Outcome(G.OK, ['SUBMITTED kit/a'], output='out.log')
        with mock.patch.object(submit, 'submit_landing', return_value=said):
            self.ok('land_submit', self.make(env), **self.submit_args())
        events = [e for e in coordlog.read_events(files.events)[0] if e['kind'] == 'land_submit']
        self.assertEqual(len(events), 1, events)
        e = events[0]
        self.assertEqual((e['branches'], e['tips'], e['reviewed_by'], e['output']),
                         (['kit/a'], [self.tip], 'agent-r1', 'out.log'))


class LandSubmitParity(tls.SubmitCase):
    """land_submit on a real refusal: the lines and code tools/land.py --submit gives, nothing
    written, and no event noted."""

    def setUp(self):
        super().setUp()
        _, self.tip = self.branch('feature', {'a.py': 'a\n'})
        self.queue(BRANCH, self.tip)
        self.temp = tempfile.mkdtemp(prefix='kit-agent-temp-')
        self.addCleanup(gitfixture.rmtree, self.temp)
        self.environ = dict(COORD, AGENT_TEMP=self.temp)
        self.files = coordlog.start(self.environ, slug='repo-x').files

    def cli(self, *reviewed_by):
        argv = [tls.LAND_PY, '-C', self.repo.root, BRANCH, '--expect-tip', self.tip]
        for r in reviewed_by:
            argv += ['--reviewed-by', r]
        r = subprocess.run([sys.executable] + argv + ['--submit'], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL, cwd=KIT_ROOT,
                           env=dict(os.environ, KIT_PINNED='live'))
        return r.returncode, r.stdout.splitlines()

    def tool(self, *reviewed_by):
        server = srv.Server('kit-land', environ=self.environ)
        payload, is_error = server.call('land_submit', {
            'checkout': self.repo.root, 'branches': [BRANCH], 'expect_tips': [self.tip],
            'reviewed_by': list(reviewed_by)})
        self.assertFalse(is_error, payload)
        return payload['code'], payload['lines']

    def test_a_refused_submission_answers_as_land_py_does(self):
        for given, code in (((), G.USAGE), (('agent-r9',), G.REFUSED)):
            with self.subTest(given=given):
                want = self.cli(*given)
                self.assertEqual(want[0], code, want)
                self.assertEqual(self.tool(*given), want)
                rec, why = gresult.read(self.repo.root, BRANCH, 'land')
                self.assertIsNone(rec, (rec, why))
        self.assertEqual(coordlog.read_events(self.files.events)[0], [])


class LandResult(tls.SubmitCase):
    """land_result answers what submit.result_of answers for the run id: each RESULT verdict,
    a landing still running, and an id that is malformed or names no submission."""
    landed = tls.ResultOf.landed
    gone = tls.ResultOf.gone

    def answer(self, run_id, **kw):
        kw.setdefault('wait_s', 0)
        kw.setdefault('alive', self.gone)
        real = submit.result_of
        want = real(run_id, **kw)
        with mock.patch.object(submit, 'result_of', functools.partial(real, **kw)):
            payload, is_error = srv.Server('kit-land', environ=dict(COORD)).call(
                'land_result', {'run_id': run_id})
        self.assertFalse(is_error, payload)
        self.assertEqual((payload['code'], payload['lines']), (want.code, want.lines))
        return payload

    def assert_result(self, payload, verdict, code, tip):
        self.assertEqual(payload['code'], code, payload['lines'])
        self.assertTrue(payload['lines'][-2].startswith('RESULT %s land %s at %s: '
                                                        % (verdict, BRANCH, tip[:10])), payload)

    def test_a_landing_that_lands_answers_pass(self):
        _, tip = self.branch('feature', {'a.py': 'a\n'})
        rid, _, got = self.landed([BRANCH], [tip])
        self.assertEqual(got.code, G.OK, got.lines)
        self.assert_result(self.answer(rid), 'pass', G.OK, tip)

    def test_a_refusal_answers_refused(self):
        self.branch('feature', {'a.py': 'a\n'})
        rid, _, _ = self.landed([BRANCH], [self.repo.initial])
        self.assert_result(self.answer(rid), 'refused', G.REFUSED, self.repo.initial)

    def test_a_conflict_answers_fail(self):
        _, tip = self.branch('feature', {'README.md': 'branch\n'})
        self.repo.write('README.md', 'main\n')
        self.repo.commit('main edit', 'README.md')
        self.repo.git('push', '-q', 'origin', 'main')
        rid, _, _ = self.landed([BRANCH], [tip])
        self.assert_result(self.answer(rid), 'fail', G.FAILED, tip)

    def test_the_machine_locks_refusal_answers_not_run(self):
        _, tip = self.branch('feature', {'a.py': 'a\n'})

        def busy(kind, repo, slug, **kw):
            raise LockError(6, 'the queue is full')
        rid, _, _ = self.landed([BRANCH], [tip], book=busy)
        self.assert_result(self.answer(rid), 'not-run', 6, tip)

    def test_an_exception_answers_error(self):
        _, tip = self.branch('feature', {'a.py': 'a\n'})

        def boom():
            raise RuntimeError('boom')
        rid, _, _ = self.landed([BRANCH], [tip],
                                run=lambda lander: setattr(lander, 'preconditions', boom))
        self.assert_result(self.answer(rid), 'error', G.FAILED, tip)

    def test_a_landing_still_running_is_pending(self):
        _, tip = self.branch('feature', {'a.py': 'a\n'})
        out, _ = self.submit([BRANCH], [tip], expect_main=self.main)
        rid = out.facts['run_id']
        payload = self.answer(rid, alive=lambda pid, ctime=None: True)
        self.assertEqual((payload['code'], payload['lines']), (gresult.TIMEOUT, [
            'PENDING land %s at %s: call land_result %s again' % (BRANCH, tip[:10], rid)]))

    def test_a_malformed_or_unknown_id_is_usage(self):
        for rid in ('zz', 'c' * 16):
            with self.subTest(rid=rid):
                payload = self.answer(rid)
                self.assertEqual(payload['code'], G.USAGE, payload)
                self.assertEqual(len(payload['lines']), 1)
                self.assertTrue(payload['lines'][0].startswith('USAGE: '), payload)
        self.assertIn('16 lower-case hex digits', self.answer('zz')['lines'][0])


class GateResult(td.StartGateCase):
    """gate_result answers what detached.gate_result_of answers for the run id."""

    def setUp(self):
        super().setUp()
        out = self.start()
        self.rid, self.output, self.startfile = (out.facts['run_id'], out.facts['output'],
                                                 out.facts['start'])
        with open(self.output, 'w', encoding='utf-8') as f:
            f.write(''.join('line %d\n' % i for i in range(30)))
        self.up = True

    def answer(self, run_id=None, **kw):
        run_id = run_id or self.rid
        kw.setdefault('wait_s', 0)
        kw.setdefault('alive', lambda pid, ctime: self.up)
        real = detached.gate_result_of
        want = real(run_id, **kw)
        with mock.patch.object(detached, 'gate_result_of', functools.partial(real, **kw)):
            payload, is_error = srv.Server('kit-land', environ=dict(COORD)).call(
                'gate_result', {'run_id': run_id})
        self.assertFalse(is_error, payload)
        self.assertEqual((payload['code'], payload['lines']), (want.code, want.lines))
        return payload

    def test_the_final_record_of_its_id_answers(self):
        for verdict, code in (('fail', G.FAILED), ('pass', G.OK)):
            with self.subTest(verdict=verdict):
                self.put(self.rid, verdict)
                payload = self.answer()
                self.assertEqual(payload['code'], code)
                self.assertTrue(payload['lines'][0].startswith('RESULT %s gate kit/x at %s: '
                                                               % (verdict, self.tip[:10])), payload)

    def test_a_later_gate_supersedes_it_as_code_4(self):
        with open(self.startfile, encoding='utf-8') as f:
            since = json.load(f)['started_at']
        self.put(td.RID2, started_at=since)
        self.up = False
        payload = self.answer()
        self.assertEqual(payload['code'], G.REFUSED)
        self.assertTrue(payload['lines'][0].startswith('SUPERSEDED gate kit/x %s by %s'
                                                       % (self.rid, td.RID2)), payload)

    def test_a_gate_still_running_is_pending(self):
        self.put(td.RID2, started_at='2000-01-01T00:00:00Z')
        payload = self.answer()
        self.assertEqual((payload['code'], payload['lines']), (gresult.TIMEOUT, [
            'PENDING gate kit/x at %s: call gate_result %s again' % (self.tip[:10], self.rid)]))

    def test_a_malformed_or_unknown_id_is_usage(self):
        for rid in ('zz', 'c' * 16):
            with self.subTest(rid=rid):
                payload = self.answer(rid)
                self.assertEqual(payload['code'], G.USAGE, payload)
                self.assertTrue(payload['lines'][0].startswith('USAGE: '), payload)


if __name__ == '__main__':
    unittest.main()
