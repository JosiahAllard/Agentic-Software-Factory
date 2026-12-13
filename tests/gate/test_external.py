"""kitlib.gate.external and `gate.py external`: a pipeline run's gate-OK record taken into this
checkout's record folder, through kitlib.gate.ghactions with an injected gh answer function
(tests.gate.test_ghactions.FakeGh), a temp repository and a scratch record folder."""
import json
import os
import unittest
from unittest import mock

import kitlib.config as kconfig
from kitlib import gate as G
from kitlib.gate import external
from kitlib.gate import ghactions as gha
from kitlib.gate import result
from kitlib.landing import checks
from kitlib.records import gate_ok, place
from tests import inproc
from tests.gate.test_ghactions import BRANCH, ActionsRepo, FakeGh
from tests.home import result_drive

KIT = {'version': '0.1', 'commit': 'a' * 40}
STEPS = [{'name': 'unit', 'result': 'pass', 'seconds': 2.0}]


class ExternalCase(unittest.TestCase):

    def setUp(self):
        self.drive = result_drive(self)
        self.r = ActionsRepo(self)
        self.gh = FakeGh()
        self.said = []

    def repo_name(self):
        return place.repo_name(kconfig.load(self.r.root), self.r.root)

    def record(self, tip=None, **kw):
        """The record the runner's gate.py writes for the tip, as its own gate builds it."""
        tip = tip or self.r.tip
        kw.setdefault('config_rev', tip)
        kw.setdefault('base', self.r.main)
        kw.setdefault('mode', 'select')
        steps = kw.pop('steps', STEPS)
        cfg = kw.pop('gate', None)
        return gate_ok.build(self.r.root, tip,
                             gate_ok.gate_config_at(self.r.root, tip) if cfg is None else cfg,
                             KIT, kw.pop('repo', None) or self.repo_name(),
                             '2026-12-13T10:00:00Z', steps, **kw)

    def green(self, rec=None, run_id=7, **run_kw):
        self.gh.add_run(run_id, self.r.tip, **run_kw)
        self.gh.add_record(run_id, self.r.tip, self.record() if rec is None else rec)

    def take(self, wait_s=0, tip=None):
        return external.take(self.r.root, tip or self.r.tip, wait_s,
                             gha.Actions(api=self.gh, clock=lambda: 0.0, sleep=lambda s: None),
                             say=self.said.append)

    def result(self):
        rec, _why = result.read(self.r.root, BRANCH)
        return rec


class Accept(ExternalCase):

    def test_a_green_run_imports_with_ran_on_and_writes_a_final_result_record(self):
        self.green()
        out = self.take()
        self.assertEqual(out.code, G.OK, out.lines)
        self.assertTrue(out.lines[0].startswith('GATE OK (external: run https://github.com/o/r/'
                                                'actions/runs/7, job 7.1)'), out.lines)
        rec, why = gate_ok.verify_record(self.r.root, self.r.tip)
        self.assertIsNotNone(rec, why)
        self.assertEqual((rec['ran_on']['node'], rec['ran_on']['job'], rec['input_keys'],
                          rec['mode']), ('github-actions', '7.1', None, 'select'))
        res = self.result()
        self.assertEqual((res['verdict'], res['tip'], res['log'], res['gate_ok_record']),
                         ('pass', self.r.tip, 'https://github.com/o/r/actions/runs/7',
                          out.facts['record']))
        self.assertTrue(any(line.startswith('result record: ') for line in self.said))

    def test_land_tip_check_takes_an_imported_select_or_full_record(self):
        for mode, full in (('select', False), ('full', True)):
            with self.subTest(mode=mode):
                self.gh = FakeGh()
                self.green(self.record(mode=mode, full=full))
                with mock.patch.object(gate_ok, 'verify_record', return_value=(None, 'none')):
                    self.assertEqual(self.take().code, G.OK)
                rec, why = gate_ok.verify_record(self.r.root, self.r.tip)
                self.assertIsNotNone(rec, why)
                self.assertEqual(gate_ok.mode_of(rec), mode)

    def test_one_failed_attempt_then_a_pass_says_flake_and_the_add_line(self):
        self.green(attempt=2)
        out = self.take()
        self.assertEqual(out.code, G.OK, out.lines)
        flake = [line for line in out.lines if line.startswith('FLAKE? ')]
        self.assertEqual(len(flake), 1)
        self.assertIn('attempt 1 of run 7 failed (gate failure)', flake[0])
        self.assertIn('https://github.com/o/r/actions/runs/7/attempts/1', flake[0])
        add = out.lines[out.lines.index(flake[0]) + 1]
        self.assertIn(' add FLAKE-%s --summary "flaky: job gate in the external gate '
                      'at %s" --scope "none" --found-on %s' % ('ACTIONS-' + 'GATE',
                                                               self.r.tip[:10], BRANCH), add)
        self.assertIn('attempts/1"', add)


class Refusals(ExternalCase):

    def refused(self, want, code=G.REFUSED, local=None, **kw):
        out = self.take(**kw)
        self.assertEqual(out.code, code, out.lines)
        self.assertIn(want, '\n'.join(out.lines))
        if local is not None:
            self.assertEqual(any('gate.py -C %s' % self.r.root in line for line in out.lines),
                             local)
        self.assertIsNone(gate_ok.verify_record(self.r.root, self.r.tip)[0])
        return out

    def test_no_run_within_the_wait_is_exit_7(self):
        out = self.refused('NO RUN: ', code=result.TIMEOUT)
        self.assertEqual(self.result()['code'], result.TIMEOUT)

    def test_a_red_latest_attempt_is_exit_1_naming_the_run_and_both_ways_on(self):
        self.green(conclusion='failure')
        out = self.refused('FAILED: external gate', code=G.FAILED, local=True)
        text = '\n'.join(out.lines)
        self.assertIn('https://github.com/o/r/actions/runs/7', text)
        self.assertIn('the owner reruns that run', text)
        self.assertEqual(self.result()['verdict'], 'fail')

    def test_a_skip_or_reused_step_is_refused_and_gates_here(self):
        for word in ('skip', 'reused'):
            with self.subTest(word=word):
                self.gh = FakeGh()
                self.green(self.record(steps=STEPS + [{'name': 'gpu', 'result': word}]))
                self.refused('did not run gpu there', local=True)

    def test_a_record_git_or_this_kit_disagrees_with_is_refused(self):
        good = self.record()
        cases = [
            (dict(good, tree='f' * 40), 'names tree'),
            (dict(good, author='x <x@x.test>'), 'names author'),
            (self.record(repo='other'), "of repository 'other'"),
            (self.record(config_rev=self.r.main), 'not the commit itself'),
            (self.record(gate={'steps': []}), 'another gate config'),
        ]
        for rec, want in cases:
            with self.subTest(want=want):
                self.gh = FakeGh()
                self.green(rec)
                self.refused(want, local=True)

    def test_a_record_of_another_commit_is_refused(self):
        self.green(dict(self.record(), commit=self.r.main))
        self.refused('no gate-OK record of')

    def test_an_unknown_base_is_refused_fetch_first(self):
        self.green(dict(self.record(), base='e' * 40))
        self.refused('fetch first', local=False)

    def test_an_existing_local_record_is_kept(self):
        self.green()
        path, mine = gate_ok.record_pass(self.r.root, self.r.tip,
                                         gate_ok.gate_config_at(self.r.root, self.r.tip), KIT,
                                         self.repo_name(), '2026-12-13T09:00:00Z', STEPS,
                                         config_rev=self.r.tip)
        out = self.take()
        self.assertEqual(out.code, G.REFUSED)
        self.assertIn('already has a gate-OK record here', out.lines[0])
        self.assertEqual(gate_ok.verify_record(self.r.root, self.r.tip)[0], mine)
        self.assertEqual(self.gh.asked, [])
        self.assertIsNone(self.result())

    def test_a_dirty_tree_a_tip_not_head_or_a_detached_head_is_refused(self):
        self.green()
        self.refused('is not HEAD', tip=self.r.main)
        self.r.repo.write('a.txt', 'changed\n')
        self.refused('is not clean')
        self.r.repo.git('checkout', '-q', 'a.txt')
        self.r.repo.git('checkout', '-q', '--detach')
        self.refused('on no branch')
        self.assertEqual(self.gh.asked, [])

    def test_a_refusal_of_the_adapter_is_refused_with_its_why(self):
        self.r.repo.git('remote', 'set-url', 'origin', 'https://gitlab.com/o/r.git')
        self.refused('is no github.com owner/repo', local=False)
        self.assertEqual(self.result()['verdict'], 'refused')


class Advice(ExternalCase):
    """kitlib.landing.checks.external_advice: the no-record refusal names `gate.py external`
    only where the base has the workflow."""

    def test_it_names_external_only_with_the_workflow_at_the_base(self):
        got = checks.external_advice(self.r.root, 'refs/remotes/origin/main', 'K/gate.py', 'W')
        self.assertTrue(got.startswith('; or, once the coordinator has pushed that reviewed tip'))
        self.assertTrue(got.endswith('python "K/gate.py" external -C "W"'), got)
        bare = ActionsRepo(self, workflow=False)
        self.assertEqual(checks.external_advice(bare.root, 'refs/remotes/origin/main',
                                                'K/gate.py', 'W'), '')


class Cli(ExternalCase):
    """`gate.py external`: its arguments and exit codes."""

    def run_tool(self, *argv):
        tool = inproc.load_tool('gate')
        seen = {}

        def fake_take(root, tip, wait_s, adapter, say=None):
            seen.update(root=root, tip=tip, wait_s=wait_s, adapter=adapter)
            return G.Outcome(G.OK, ['GATE OK (external: x)'])
        with mock.patch.object(external, 'take', fake_take):
            code, out, err = inproc.run_main(tool.main, ['external'] + list(argv),
                                             dict(os.environ), self.r.root)
        return code, out, err, seen

    def test_it_takes_head_of_c_and_the_wait(self):
        code, out, _err, seen = self.run_tool('-C', self.r.root, '--wait', '5')
        self.assertEqual((code, out), (0, 'GATE OK (external: x)\n'))
        self.assertEqual((os.path.normcase(seen['root']), seen['tip'], seen['wait_s']),
                         (os.path.normcase(self.r.root), self.r.tip, 5.0))
        self.assertIsInstance(seen['adapter'], gha.Actions)
        _code, _out, _err, seen = self.run_tool('-C', self.r.root)
        self.assertEqual(seen['wait_s'], 3600)

    def test_a_bad_wait_or_a_run_id_is_usage(self):
        for argv in (['--wait', '-1'], ['--wait', 'nan'], ['--run', '7'], ['https://x']):
            with self.subTest(argv=argv):
                code, _out, err, seen = self.run_tool('-C', self.r.root, *argv)
                self.assertEqual(code, G.USAGE)
                self.assertIn('USAGE', err)
                self.assertEqual(seen, {})


if __name__ == '__main__':
    unittest.main()
