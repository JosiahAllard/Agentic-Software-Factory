"""kitlib.gate.rerun: the targeted rerun of a red whole gate (docs/gate-rerun-checkout.md "Targeted
rerun"). A red --full or default-mode run of a clean tree writes a red run; `gate.py --rerun` reruns
its failing test classes at the tip (each paired with a control at the base, which is information
only) and the steps it never reached, under one gate slot of the branch, and says FLAKE or REAL. A
landing takes a tip with no gate-OK record that lands it on a FLAKE rerun of its latest red run, and never lands
a tip a test failed on when that test failed twice over the branch's commits, whatever record it
has. Every missing, unreadable or altered record refuses."""
import os
import re
import shutil
import tempfile
import time
import unittest
from unittest import mock

from kitlib import gate as G
from kitlib.backlog import plan_edit
from kitlib.gate import rerun, runner
from kitlib.lock import run_end
from kitlib.records import gate_ok
from tests.gate import rerun_case

# A repository gate's gradle step log, red on one test (2026-10-28), cut down and its worktree
# path dropped: the class is a simple name, the method a display name, and no passing test shows.
GRADLE_LOG = '''gate_tiers gradle: 31 changed path(s) against b857e2a660 (--all)
gate_tiers: --- gradle-build: gradlew.bat build --offline --max-workers=4

> Task :app-api:test

ApiLayeringTest > api.errand <-> api.movement import files stay at or under their ceilings FAILED
    org.opentest4j.AssertionFailedError at ApiLayeringTest.java:77

> Task :worker:assemble


> Task :app-api:test

6000 tests completed, 1 failed

> Task :app-api:test FAILED
> Task :worldmap:test

FAILURE: Build failed with an exception.

* What went wrong:
Execution failed for task ':app-api:test'.
> There were failing tests. See the report at: file:///build/reports/tests/test/index.html

BUILD FAILED in 9m 27s
81 actionable tasks: 47 executed, 34 up-to-date
gate_tiers: --- gradle-build exited 1
    test tasks: 7 ran, 1 UP-TO-DATE, 1 FAILED
      FAILED     :app-api:test
gate_tiers gradle: FAILED - gradle-build: exit 1
'''
COVERS = ('gate.py --rerun covers kit_tests, unittest, gradle and dotnet reports only, and this '
          'log is none of them')

# A gradle or dotnet step's stand-in (`fake_runner.py gradle|dotnet`): its one test `the flaky
# one` fails as test_flaky does (FLAKY_STATE `red`, or `once` then `done`); `compile` fails the
# build before any test; dotnet's `swap` fails it and stops, as dotnet_each stops at the first
# failing project, then (`swapped`) passes it and fails a second project's test, Q.Tests. The gradle one writes its JUnit XML under mod/build (git-ignored) and
# prints its report url; both print the console lines kitlib.gate.reports reads.
FAKE_RUNNER = r'''import os
import pathlib
import sys

path, kind = os.environ.get('FLAKY_STATE', ''), sys.argv[1]
now = open(path, encoding='utf-8').read().strip() if os.path.isfile(path) else ''
if now in ('once', 'swap'):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('done' if now == 'once' else 'swapped')
red, mod = now in ('red', 'once', 'swap'), os.path.join(os.getcwd(), 'mod')
if kind == 'gradle' and now == 'compile':
    print("* What went wrong:\nExecution failed for task ':mod:compileJava'.\n"
          '> Compilation failed; see the compiler error output for details.\n\nBUILD FAILED')
    sys.exit(1)
if kind == 'gradle':
    res = os.path.join(mod, 'build', 'test-results', 'test')
    os.makedirs(res, exist_ok=True)
    with open(os.path.join(res, 'TEST-pkg.FooTest.xml'), 'w', encoding='utf-8') as f:
        f.write('<testsuite tests="2" failures="%d" errors="0"><testcase classname="pkg.FooTest" '
                'name="steady"/><testcase classname="pkg.FooTest" name="the flaky one">%s'
                '</testcase></testsuite>' % (red, '<failure message="m">x</failure>' * red))
    url = pathlib.Path(mod, 'build', 'reports', 'tests', 'test', 'index.html').as_uri()
    print('> Task :mod:test\n\n' + ("2 tests completed, 1 failed\n> Task :mod:test FAILED\n"
          "* What went wrong:\nExecution failed for task ':mod:test'.\n> There were failing "
          'tests. See the report at: %s\n\nBUILD FAILED' % url if red else
          'BUILD SUCCESSFUL\ngate_tiers gradle: OK'))
    sys.exit(int(red))
dll = os.path.join(os.getcwd(), 'proj', 'bin', 'Debug', 'net10.0', 'P.Tests.dll')
print('Test run for %s (.NETCoreApp,Version=v10.0)' % dll)
print('  Failed P.Tests.FooTests.TheFlakyOne [1 s]' if red else '')
print('%s!  - Failed: %5d, Passed: %5d, Skipped:     1, Total:     3, Duration: 1 s - '
      'P.Tests.dll (net10.0)' % ('Failed' if red else 'Passed', red, 2 - red))
if now == 'swapped':
    q = os.path.join(os.getcwd(), 'qproj', 'bin', 'Debug', 'net10.0', 'Q.Tests.dll')
    print('Test run for %s (.NETCoreApp,Version=v10.0)' % q)
    print('  Failed Q.Tests.BarTests.TheOtherOne [1 s]')
    print('Failed!  - Failed:     1, Passed:     1, Skipped:     0, Total:     2, Duration: 1 s - '
          'Q.Tests.dll (net10.0)')
    sys.exit(1)
print('' if red else 'gate_tiers dotnet: OK')
sys.exit(int(red))
'''
REPORT_FILES = {'.gitignore': '.claude/\nbuild/\n', 'fake_runner.py': FAKE_RUNNER}
GRADLE_ID = 'pkg.FooTest.the flaky one'
DOTNET_ID = 'P.Tests.FooTests.TheFlakyOne'


def report_gate(kind):
    return {'steps': [{'name': kind, 'always': True, 'pass': '^gate_tiers %s: OK' % kind,
                       'cmd': ['{python}', 'fake_runner.py', kind]},
                      {'name': 'after', 'always': True, 'cmd': rerun_case.AFTER, 'pass': '^ok$'}]}


def unittest_log(*blocks, summary='FAILED (failures=1)', ran=2):
    return '\n'.join(list(blocks) + ['-' * 70, 'Ran %d tests in 0.1s' % ran, '', summary, ''])


def fail_block(kind, method, paren):
    return '\n'.join(['=' * 70, '%s: %s (%s)' % (kind, method, paren), '-' * 70,
                      'Traceback (most recent call last):', 'AssertionError: boom'])


class ParseLog(unittest.TestCase):
    """parse_log: the failing ids of a kit_tests or unittest log, with the mode each failed in;
    anything it cannot account for is uncovered."""

    def kit_tests(self):
        return '\n'.join([
            'kit_tests: --both-tiers: tier fake git (KIT_FAKE_GIT=1)',
            '==== tests.gate.test_a (3 tests, 2s, FAILED) ====',
            'test_x (tests.gate.test_a.Case.test_x) ... FAIL',
            unittest_log(fail_block('FAIL', 'test_x', 'tests.gate.test_a.Case.test_x'), ran=3),
            'kit_tests [fake git]: FAILED, exit 1 in 2s (x); failed: tests.gate.test_a (FAILED)',
            'kit_tests: tier fake git: FAILED, exit 1',
            'kit_tests: --both-tiers: tier real git (KIT_FAKE_GIT=0)',
            '==== tests.gate.test_b (1 test, 1s, FAILED) ====',
            unittest_log(fail_block('ERROR', 'test_y', 'tests.gate.test_b.Other'),
                         summary='FAILED (errors=1)', ran=1),
            'kit_tests [real git]: FAILED, exit 1 in 1s (x); failed: tests.gate.test_b (FAILED)',
            'kit_tests: tier real git: FAILED, exit 1',
            'kit_tests: FAILED, exit 1: red tier(s): fake git, real git'])

    def test_kit_tests_failures_carry_the_mode_of_their_tier(self):
        failures, uncovered = rerun.parse_log(self.kit_tests())
        self.assertEqual(uncovered, [])
        self.assertEqual(failures, [
            {'id': 'tests.gate.test_a.Case.test_x', 'cls': 'tests.gate.test_a.Case',
             'env': {'KIT_FAKE_GIT': '1'}},
            {'id': 'tests.gate.test_b.Other.test_y', 'cls': 'tests.gate.test_b.Other',
             'env': {'KIT_FAKE_GIT': '0'}}])

    def test_a_timed_out_unit_is_uncovered(self):
        text = self.kit_tests().replace('(1 test, 1s, FAILED)', '(1 test, 1s, TIMEOUT)')
        _, uncovered = rerun.parse_log(text)
        self.assertTrue(any('TIMEOUT' in u for u in uncovered), uncovered)

    def test_a_unit_listed_as_failed_with_no_report_is_uncovered(self):
        text = self.kit_tests().replace('==== tests.gate.test_b', '==== tests.gate.test_c')
        _, uncovered = rerun.parse_log(text)
        self.assertTrue(any('no report' in u for u in uncovered), uncovered)

    def test_an_interrupted_run_is_uncovered(self):
        text = self.kit_tests() + '\nkit_tests: INTERRUPTED, exit 130 in tier real git'
        _, uncovered = rerun.parse_log(text)
        self.assertTrue(any('INTERRUPTED' in u for u in uncovered), uncovered)

    def test_a_plain_unittest_log(self):
        text = unittest_log(fail_block('FAIL', 'test_x', 'pkg.mod.Case.test_x'))
        self.assertEqual(rerun.parse_log(text), (
            [{'id': 'pkg.mod.Case.test_x', 'cls': 'pkg.mod.Case', 'env': {}}], []))

    def test_a_fixture_failure_reruns_its_class(self):
        text = unittest_log(fail_block('ERROR', 'setUpClass', 'pkg.mod.Case'),
                            summary='FAILED (errors=1)')
        self.assertEqual(rerun.parse_log(text)[0], [
            {'id': 'pkg.mod.Case.setUpClass', 'cls': 'pkg.mod.Case', 'env': {}}])

    def test_lines_that_do_not_add_up_to_the_summary_are_uncovered(self):
        text = unittest_log(fail_block('FAIL', 'test_x', 'pkg.mod.Case.test_x'),
                            summary='FAILED (failures=2)')
        self.assertNotEqual(rerun.parse_log(text)[1], [])

    def test_a_test_that_could_not_load_is_uncovered(self):
        text = unittest_log(fail_block('ERROR', 'pkg', 'unittest.loader._FailedTest.pkg'),
                            summary='FAILED (errors=1)')
        failures, uncovered = rerun.parse_log(text)
        self.assertEqual(failures, [])
        self.assertTrue(any('could not be loaded' in u for u in uncovered), uncovered)

    def test_an_unexpected_success_is_uncovered(self):
        text = unittest_log(fail_block('FAIL', 'test_x', 'pkg.mod.Case.test_x'),
                            summary='FAILED (failures=1, unexpected successes=1)')
        self.assertTrue(any('unexpected' in u for u in rerun.parse_log(text)[1]))

    def test_any_other_log_is_uncovered(self):
        self.assertEqual(rerun.parse_log('lint: 3 problems\n'), ([], [COVERS]))

    def test_a_gradle_log_is_read_from_its_reports_in_the_tree(self):
        """With no tree or start its reports are not read; this one's report url names no module
        folder in the tree (the parse itself: tests/gate/test_reports.py)."""
        self.assertEqual(rerun.parse_log(GRADLE_LOG),
                         ([], ['gradle: its test reports are not read here']))
        failures, uncovered = rerun.parse_log(GRADLE_LOG, os.getcwd(), 0.0)
        self.assertEqual(failures, [])
        self.assertTrue(any('is not a module folder in the tree' in u for u in uncovered),
                        uncovered)

    def test_a_dotnet_log_gives_its_failed_ids(self):
        log = ('Test run for x\\P.Tests\\bin\\Debug\\net10.0\\P.Tests.dll (.NETCoreApp)\n'
               '  Failed P.Tests.A.B [1 s]\n'
               'Failed!  - Failed:     1, Passed:     1, Skipped:     0, Total:     2, '
               'Duration: 1 s - P.Tests.dll (net10.0)\n')
        failures, uncovered = rerun.parse_log(log)
        self.assertEqual(([(f['id'], f['cls'], f['runner']) for f in failures], uncovered),
                         ([('P.Tests.A.B', 'P.Tests.A', 'dotnet')], []))

    def test_a_step_failing_on_more_than_its_exit_is_uncovered(self):
        entry = rerun.cover_step({'name': 'unit', 'status': 'FAIL', 'log': None,
                                  'reasons': ['exit 1', 'matched fail pattern']}, '', None, None)
        self.assertTrue(any('matched fail pattern' in u for u in entry['uncovered']))
        self.assertTrue(any('cannot be read' in u for u in entry['uncovered']))


class JudgeClass(unittest.TestCase):
    """judge_class: an id passes only in a whole run (exit 0, OK, at least one test ran) that
    shows it run."""

    def run_log(self, *progress, summary='OK', ran=1):
        return '\n'.join(list(progress) + ['', '-' * 70, 'Ran %d test in 0.0s' % ran, '',
                                           summary, ''])

    def test_a_whole_run_passes_the_id(self):
        text = self.run_log('test_a (m.C.test_a) ... ok')
        self.assertEqual(rerun.judge_class(text, 0, ['m.C.test_a']), (True, {'m.C.test_a': 'ok'}))

    def test_a_nonzero_exit_fails(self):
        text = self.run_log('test_a (m.C.test_a) ... ok')
        self.assertEqual(rerun.judge_class(text, 1, ['m.C.test_a']),
                         (False, {'m.C.test_a': 'run not ok'}))
        self.assertFalse(rerun.judge_class(text, None, ['m.C.test_a'])[0])

    def test_a_skipped_id_does_not_pass(self):
        text = self.run_log("test_a (m.C.test_a) ... skipped 'no'", summary='OK (skipped=1)')
        self.assertFalse(rerun.judge_class(text, 0, ['m.C.test_a'])[0])

    def test_an_id_the_run_did_not_show_does_not_pass(self):
        text = self.run_log('test_b (m.C.test_b) ... ok')
        self.assertEqual(rerun.judge_class(text, 0, ['m.C.test_a']),
                         (False, {'m.C.test_a': 'not run'}))

    def test_a_run_of_no_test_does_not_pass(self):
        self.assertFalse(rerun.judge_class(self.run_log(ran=0), 0, ['m.C.test_a'])[0])

    def test_a_docstring_line_carries_the_status(self):
        text = self.run_log('test_a (m.C.test_a)', 'What it checks. ... ok')
        self.assertTrue(rerun.judge_class(text, 0, ['m.C.test_a'])[0])

    def test_a_fixture_passes_when_a_test_of_its_class_passes(self):
        text = self.run_log('test_a (m.C.test_a) ... ok')
        self.assertTrue(rerun.judge_class(text, 0, ['m.C.setUpClass'])[0])
        self.assertFalse(rerun.judge_class(text, 0, ['m.D.setUpClass'])[0])


class AddLine(unittest.TestCase):
    def test_the_summary_stays_a_title_however_many_long_tests_failed(self):
        long = 'tests.gate.test_' + 'x' * 70
        classes = [{'cls': '%s.Case%d%s' % (long, n, 'Y' * 80),
                    'ids': ['%s.Case%d.test_%s' % (long, n, 'z' * 50)]} for n in range(5)]
        add = rerun.add_line(os.getcwd(), rerun_case.BRANCH, 'a' * 40, classes)
        summary = re.search(r'--summary "([^"]*)"', add).group(1)
        self.assertLessEqual(len(summary), plan_edit.SUMMARY_MAX, summary)
        self.assertIn('and 4 more', summary)
        why = re.search(r'--why-not-folded "([^"]*)"', add).group(1)
        for c in classes:
            self.assertIn(c['ids'][0], why)

    def test_a_report_class_takes_its_folder_as_scope_and_no_shell_character(self):
        classes = [{'cls': 'pkg.Foo$Inner', 'scope': 'app/api',
                    'ids': ['pkg.Foo$Inner.it says "no" to `x`']},
                   {'cls': 'tests.gate.test_none.Case', 'ids': ['tests.gate.test_none.Case.t']}]
        add = rerun.add_line(os.getcwd(), rerun_case.BRANCH, 'a' * 40, classes)
        # one quoted --scope a member: backlog.py takes one a flag, and no comma in one
        self.assertIn(' --scope "app/api" --scope "tests" --found-on ', add)
        quoted = re.findall(r'"([^"]*)"', add.split(' add ', 1)[1])
        self.assertEqual(len(quoted), 4, add)
        self.assertIn("pkg.Foo.Inner.it says 'no' to 'x'", quoted[3])
        self.assertFalse(any(ch in add for ch in '$`'), add)

    def test_a_module_at_the_tree_root_scopes_its_build_files_there(self):
        d = tempfile.mkdtemp(prefix='kit-rerun-')
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for name in ('build.gradle.kts', 'settings.gradle.kts', 'App.Tests.csproj', 'README.md'):
            with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
                f.write('x\n')
        for runner, want in (
                ('gradle', ' --scope "build.gradle.kts" --scope "settings.gradle.kts" --found-on '),
                ('dotnet', ' --scope "App.Tests.csproj" --found-on ')):
            with self.subTest(runner):
                add = rerun.add_line(d, rerun_case.BRANCH, 'a' * 40, [
                    {'cls': 'pkg.FooTest', 'runner': runner, 'scope': '', 'ids': ['pkg.FooTest.t']}])
                self.assertIn(want, add)
        empty = tempfile.mkdtemp(prefix='kit-rerun-')
        self.addCleanup(shutil.rmtree, empty, ignore_errors=True)
        add = rerun.add_line(empty, rerun_case.BRANCH, 'a' * 40, [
            {'cls': 'pkg.FooTest', 'runner': 'gradle', 'scope': '', 'ids': ['pkg.FooTest.t']}])
        self.assertIn(' --scope "none" --found-on ', add)
        self.assertNotIn('"tests"', add)


class ReportSteps(unittest.TestCase):
    """The red run's steps of report failures (a `runner`) rerun whole; its unittest classes, an
    old record's failures with no runner among them, rerun one by one."""
    RED = {'steps': [
        {'name': 'unit', 'status': 'FAIL', 'failures': [{'id': 'a.B.c', 'cls': 'a.B', 'env': {}}]},
        {'name': 'gradle', 'status': 'FAIL', 'failures': [
            {'id': 'p.C.x', 'cls': 'p.C', 'env': {}, 'runner': 'gradle', 'scope': 'mod',
             'report': {'task': ':mod:test'}, 'cwd': ''}]},
        {'name': 'after', 'status': 'NOT RUN'}]}

    def test_each_failure_reruns_its_own_way(self):
        self.assertEqual(rerun.classes_of(self.RED),
                         [{'cls': 'a.B', 'env': {}, 'cwd': '', 'ids': ['a.B.c']}])
        self.assertEqual(rerun.report_steps(self.RED),
                         [('gradle', self.RED['steps'][1]['failures'])])

    def test_a_report_class_passes_on_its_own_ids(self):
        """Another test failing its step fails the step (the verdict), not the class."""
        d = tempfile.mkdtemp(prefix='kit-rerun-')
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        log = os.path.join(d, 'dotnet.log')
        with open(log, 'w', encoding='utf-8') as f:
            f.write('Passed!  - Failed:     0, Passed:     2, Skipped:     0, Total:     2, '
                    'Duration: 1 s - P.Tests.dll (net10.0)\n')
        whole = [('dotnet', [{'id': 'P.Tests.A.B', 'cls': 'P.Tests.A', 'env': {}, 'cwd': '',
                              'runner': 'dotnet', 'scope': 'P.Tests',
                              'report': {'dll': 'P.Tests.dll', 'fw': 'net10.0', 'total': 2,
                                         'skipped': 0}}])]
        for status, tip in (('PASS', 'pass'), ('FAIL', 'pass')):
            with self.subTest(status):
                got = rerun.judge_reports(d, whole, [{'name': 'dotnet', 'status': status,
                                                      'log': log}], 0.0)
                self.assertEqual(got, [{'cls': 'P.Tests.A', 'step': 'dotnet', 'runner': 'dotnet',
                                        'env': {}, 'cwd': '', 'scope': 'P.Tests',
                                        'ids': {'P.Tests.A.B': 'ok'}, 'tip': tip, 'log': log,
                                        'control': 'not run', 'control_log': None}])
        got = rerun.judge_reports(d, whole, [], 0.0)
        self.assertEqual((got[0]['ids'], got[0]['tip']), ({'P.Tests.A.B': 'not run'}, 'fail'))
        # a step rerun whole that fails on its exit alone, its reports all passing, is said
        self.assertEqual(rerun.new_failures(d, {'steps': []}, [
            {'name': 'dotnet', 'status': 'FAIL', 'log': log, 'reasons': ['exit 1']}], 0.0,
            {'dotnet': ''}), ([], ['dotnet: FAIL with no failing test parsed']))


class RedRun(rerun_case.RerunCase):
    def test_a_red_full_run_records_its_failing_ids_and_the_steps_it_never_reached(self):
        wt, tip = self.work('red')
        out = self.red(wt)
        self.assertIsNone(gate_ok.read(self.repo.root, tip)[0], out.lines)
        reds, reruns = self.loaded(tip)
        self.assertEqual(len(reds), 1)
        self.assertEqual(reruns, [])
        red = reds[0]
        self.assertEqual((red['commit'], red['config_rev'], red['full']), (tip, tip, True))
        self.assertEqual(red['base'], self.main)
        steps = {s['name']: s for s in red['steps']}
        self.assertEqual(steps['unit']['status'], 'FAIL')
        self.assertEqual([f['id'] for f in steps['unit']['failures']], [rerun_case.ID])
        self.assertEqual(steps['unit']['uncovered'], [])
        self.assertEqual(steps['after']['status'], 'NOT RUN')

    def test_an_only_run_writes_no_red_run(self):
        wt, tip = self.work('red')
        out = runner.branch_gate(wt, only=['unit'], book_kw=self.book_kw,
                                 log_dir=os.path.join(self.tmp, 'own'))
        self.assertEqual(out.code, G.FAILED, out.lines)
        self.assertEqual(self.loaded(tip), ([], []))

    def test_a_default_mode_red_run_records_a_selected_red_run(self):
        wt, tip = self.work('red')
        out = runner.branch_gate(wt, book_kw=self.book_kw, log_dir=os.path.join(self.tmp, 'own'))
        self.assertEqual(out.code, G.FAILED, out.lines)
        reds, reruns = self.loaded(tip)
        self.assertEqual((len(reds), reruns), (1, []))
        self.assertEqual((reds[0]['config_rev'], reds[0]['full']), (tip, False))
        self.assertEqual([f['id'] for f in {s['name']: s for s in reds[0]['steps']}
                          ['unit']['failures']], [rerun_case.ID])

    def test_a_dirty_tree_writes_no_red_run(self):
        wt, tip = self.work('red')
        self.repo.write('loose.txt', 'x\n', root=wt)
        lines = []
        out = runner.branch_gate(wt, full=True, book_kw=self.book_kw, say=lines.append,
                                 log_dir=os.path.join(self.tmp, 'own'))
        self.assertEqual(out.code, G.FAILED, out.lines)
        self.assertEqual(self.loaded(tip), ([], []))
        self.assertTrue(any('no red-run record' in s for s in lines), lines)

    def test_a_rerun_with_no_red_run_is_refused(self):
        wt, tip = self.work('done')
        out = self.rerun(wt)
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('no red gate.py run', out.lines[0])
        self.assertEqual(self.book_calls, [])


class Stopped(rerun_case.RerunCase):
    def ask_stop(self):
        for d in self.store.live_runs():
            run_end.request_stop(self.store, d['id'], 'test')

    def test_a_stop_before_the_first_class_starts_none(self):
        wt, _ = self.work('once')
        self.red(wt)
        real, started = rerun._control_tree, []

        def control(*args):
            self.ask_stop()
            return real(*args)
        with mock.patch.object(rerun, '_control_tree', control), \
                mock.patch.object(rerun, '_start', lambda *args: started.append(args)):
            out = self.rerun(wt)
        self.assertEqual(out.code, G.STOPPED, out.lines + out.said)
        self.assertEqual(started, [])

    def test_a_stopped_rerun_runs_nothing_more_and_the_red_run_keeps_its_rerun(self):
        wt, tip = self.work('once')
        self.red(wt)
        real, real_steps, started, ran = rerun._start, runner.run_steps, [], []

        def start(launcher, argv, cwd, env, log, timeout=None):
            started.append(log)
            self.ask_stop()
            return real(launcher, argv, cwd, env, log, timeout)

        def run_steps(*args, **kw):
            ran.extend(real_steps(*args, **kw))
            return list(ran)
        with mock.patch.object(rerun, '_start', start), \
                mock.patch.object(runner, 'run_steps', run_steps):
            out = self.rerun(wt)
        self.assertEqual(out.code, G.STOPPED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('STOPPED: '), out.lines)
        self.assertEqual(len(started), 1, started)      # the tip's class, no control
        self.assertEqual(ran, [])                       # and not the step it never reached
        self.assertEqual(self.loaded(tip)[1], [])       # no rerun record
        out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)


class GradleStep(rerun_case.RerunCase):
    """A red gradle step's failing ids come from the JUnit XML it wrote; the rerun runs the step
    whole, in the red run's step order, and judges each id from the XML of that run."""
    GATE = report_gate('gradle')

    def work(self, state):
        self.set_state(state)
        return self.branch('feature', REPORT_FILES)

    def test_a_gradle_flake_passes_its_whole_step_rerun_and_the_tip_lands_on_it(self):
        wt, tip = self.work('once')
        self.red(wt)
        step = self.loaded(tip)[0][0]['steps'][0]
        self.assertEqual((step['name'], step['uncovered']), ('gradle', []))
        self.assertEqual(step['failures'], [
            {'id': GRADLE_ID, 'cls': 'pkg.FooTest', 'env': {}, 'runner': 'gradle', 'scope': 'mod',
             'report': {'task': ':mod:test'}, 'cwd': ''}])
        out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN FLAKE'), out.lines)
        self.assertIn(' add FLAKE-%s ' % GRADLE_ID.split('.')[-2].upper(), out.lines[-1])
        self.assertIn(' --scope "mod" --found-on ', out.lines[-1])
        self.assertTrue(any(s.startswith('PASS  pkg.FooTest at the tip, from the gradle reports')
                            for s in out.said), out.said)
        rr = self.loaded(tip)[1][0]
        self.assertEqual([(c['cls'], c['runner'], c['ids'], c['tip']) for c in rr['classes']],
                         [('pkg.FooTest', 'gradle', {GRADLE_ID: 'ok'}, 'pass')])
        self.assertEqual([s['name'] for s in rr['steps'] if s['name'] != 'windows'],
                         ['gradle', 'after'])
        self.assertIsNone(rerun.verify_flake(self.repo.root, tip))
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.OK, out.lines)

    def test_a_gradle_test_that_fails_its_rerun_is_real_and_never_lands(self):
        wt, tip = self.work('red')
        self.red(wt)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN REAL'), out.lines)
        rr = self.loaded(tip)[1][0]
        self.assertEqual([c['ids'] for c in rr['classes']], [{GRADLE_ID: 'failure'}])
        self.assertIn('%s failed on this tip and failed twice' % GRADLE_ID,
                      rerun.twice_refusal(self.repo.root, tip, self.main))

    def test_a_passing_rerun_whose_reports_do_not_show_the_id_passed_is_real(self):
        # the step passes, but its XML predates the rerun's start (stale): the red id is not
        # shown passed, so the rerun is REAL, not a FLAKE on the step's status alone
        wt, tip = self.work('once')
        self.red(wt)
        with mock.patch.object(rerun, 'since_of', lambda stamp: time.time() + 3600):
            out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN REAL'), out.lines)
        rr = self.loaded(tip)[1][0]
        self.assertEqual([s['status'] for s in rr['steps'] if s['name'] == 'gradle'], ['PASS'])
        self.assertEqual([(c['ids'], c['tip']) for c in rr['classes']],
                         [({GRADLE_ID: 'not run'}, 'fail')])

    def test_a_gradle_failure_that_is_not_failing_tests_is_not_rerun(self):
        wt, tip = self.work('compile')
        self.red(wt)
        n = len(self.book_calls)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('only a passing gate lands this tip', out.lines[0])
        self.assertIn('  gradle: gradle: a failure that is not failing tests', '\n'.join(out.lines))
        self.assertEqual(self.book_calls[n:], [])
        self.assertIn('uncovered', rerun.verify_flake(self.repo.root, tip))


class DotnetStep(rerun_case.RerunCase):
    """A red dotnet step's failing ids come from its `dotnet test` summaries, judged again from the
    summaries of its whole rerun."""
    GATE = report_gate('dotnet')
    work = GradleStep.work

    def test_a_dotnet_flake_passes_its_whole_step_rerun_and_the_tip_lands_on_it(self):
        wt, tip = self.work('once')
        self.red(wt)
        step = self.loaded(tip)[0][0]['steps'][0]
        self.assertEqual(([(f['id'], f['scope']) for f in step['failures']], step['uncovered']),
                         ([(DOTNET_ID, 'proj')], []))
        out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)
        self.assertIn(' --scope "proj" --found-on ', out.lines[-1])
        rr = self.loaded(tip)[1][0]
        self.assertEqual([(c['runner'], c['ids']) for c in rr['classes']],
                         [('dotnet', {DOTNET_ID: 'ok'})])
        self.assertIsNone(rerun.verify_flake(self.repo.root, tip))

    def test_a_test_the_red_run_never_reached_is_named_from_the_rerun_s_own_reports(self):
        # the red run stopped at P's failure; its rerun passes P and fails Q, which it never ran
        wt, tip = self.work('swap')
        self.red(wt)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN REAL'), out.lines)
        rr = self.loaded(tip)[1][0]
        self.assertEqual([(c['cls'], c['ids'], c['tip'], c['scope']) for c in rr['classes']], [
            ('P.Tests.FooTests', {DOTNET_ID: 'ok'}, 'pass', 'proj'),
            ('Q.Tests.BarTests', {'Q.Tests.BarTests.TheOtherOne': 'failed'}, 'fail', 'qproj')])
        said = '\n'.join(out.said)
        self.assertIn('PASS  P.Tests.FooTests at the tip', said)
        self.assertNotIn('FAIL  P.Tests.FooTests', said)
        self.assertIn('FAIL  Q.Tests.BarTests at the tip, failed in the step dotnet rerun whole, '
                      'which its red run did not fail it in', said)
        self.assertIn('failed in this rerun, not in its red run: Q.Tests.BarTests.TheOtherOne',
                      out.lines)
        # the add line is the passed red-run class's; a test that failed only here gets none
        self.assertIn(' add FLAKE-%s ' % DOTNET_ID.split('.')[-2].upper(), out.lines[-1])
        self.assertNotIn('BARTESTS', '\n'.join(out.lines))
