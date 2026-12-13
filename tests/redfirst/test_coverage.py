"""`redfirst.py --check-runners` (kitlib/redfirst/coverage.py): .NET test files no runner takes,
first matches that run another project, runners naming no tracked project; and the clean case."""
import importlib.util
import io
import json
import os
import unittest
from contextlib import redirect_stdout
from unittest import mock

from kitlib.redfirst import coverage as C
from tests import gitfixture

KIT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location('kit_redfirst_entry_for_coverage_tests',
                                               os.path.join(KIT, 'tools', 'redfirst.py'))
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

A = {'glob': 'a/A.Tests/*Tests.cs', 'kind': 'dotnet', 'csproj': 'a/A.Tests/A.Tests.csproj'}
B = {'glob': 'b/B.Tests/*Tests.cs', 'kind': 'dotnet', 'csproj': 'b/B.Tests/B.Tests.csproj'}
FILES = ['a/A.Tests/A.Tests.csproj', 'a/A.Tests/XTests.cs', 'a/A.Tests/Helper.cs',
         'b/B.Tests/B.Tests.csproj', 'b/B.Tests/YTests.cs', 'b/B.Tests/Sub/ZTests.cs',
         'src/LooseTests.cs']


class Findings(unittest.TestCase):
    def test_clean(self):
        lines, counts = C.findings([A, B], FILES)
        self.assertEqual(lines, [])
        self.assertEqual(counts, (3, 2, 2))      # src/LooseTests.cs is in no project

    def test_no_runner_names_each_file_of_the_uncovered_project(self):
        lines, _ = C.findings([A], FILES)
        self.assertEqual([line.split()[:3] for line in lines],
                         [['NO', 'RUNNER', 'b/B.Tests/YTests.cs'],
                          ['NO', 'RUNNER', 'b/B.Tests/Sub/ZTests.cs']])

    def test_first_match_naming_another_csproj_is_wrong(self):
        wide = {'glob': '*Tests.cs', 'kind': 'dotnet', 'csproj': 'a/A.Tests/A.Tests.csproj'}
        lines, _ = C.findings([wide, B], FILES)
        self.assertEqual([line.split()[:3] for line in lines],
                         [['WRONG', 'RUNNER', 'b/B.Tests/YTests.cs'],
                          ['WRONG', 'RUNNER', 'b/B.Tests/Sub/ZTests.cs']])

    def test_first_match_of_another_kind_is_wrong(self):
        other = {'glob': 'b/*', 'kind': 'command', 'command': ['x', '{path}']}
        lines, _ = C.findings([A, other, B], FILES)
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(line.startswith('WRONG RUNNER') and 'a command runner' in line
                            for line in lines))

    def test_a_runner_redfirst_refuses_is_refused(self):
        lines, _ = C.findings([A, {'glob': 'b/*', 'kind': 'dotnet'}], FILES)
        self.assertEqual([line.split()[:2] for line in lines],
                         [['REFUSED', 'b/B.Tests/YTests.cs'], ['REFUSED', 'b/B.Tests/Sub/ZTests.cs']])

    def test_runner_naming_no_tracked_project(self):
        gone = {'glob': 'c/*Tests.cs', 'kind': 'dotnet', 'csproj': 'c/C.Tests/C.Tests.csproj'}
        lines, _ = C.findings([A, B, gone], FILES)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('NO PROJECT'))
        self.assertIn('c/C.Tests/C.Tests.csproj', lines[0])

    def test_backslash_and_case_in_a_csproj_are_the_same_path(self):
        a = dict(A, csproj='a\\A.Tests\\A.Tests.csproj')
        b = dict(B, csproj='b/b.tests/B.TESTS.csproj')
        self.assertEqual(C.findings([a, b], FILES)[0], [])

    def test_no_test_project_is_clean(self):
        self.assertEqual(C.findings([], ['src/LooseTests.cs', 'README.md']), ([], (0, 0, 0)))

    def test_a_root_project_holds_every_test_file_outside_deeper_ones(self):
        files = ['Root.Tests.csproj', 'RTests.cs', 'deep/QTests.cs'] + FILES[:3]
        root = {'glob': '*Tests.cs', 'kind': 'dotnet', 'csproj': 'Root.Tests.csproj'}
        self.assertEqual(C.findings([A, root], files), ([], (3, 2, 2)))
        lines, _ = C.findings([A], files)
        self.assertEqual([line.split()[2] for line in lines], ['RTests.cs', 'deep/QTests.cs'])


class Cli(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, gitfixture.fixture_env(), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.fx = gitfixture.TempRepo(branch='main')
        self.addCleanup(self.fx.cleanup)
        for rel in FILES:
            self.fx.write(rel, '')

    def plant(self, runners):
        self.fx.write('.kit.json', json.dumps({'redfirst': {'runners': runners}}) + '\n')
        self.fx.commit('tree', '.kit.json', *FILES)

    def run_tool(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = tool.main(['-C', self.fx.root] + list(args))
        return rc, out.getvalue().splitlines()

    def test_findings_exit_1_naming_each(self):
        gone = {'glob': 'c/*Tests.cs', 'kind': 'dotnet', 'csproj': 'c/C.Tests/C.Tests.csproj'}
        self.plant([A, gone])
        rc, lines = self.run_tool('--check-runners')
        self.assertEqual(rc, 1)
        self.assertEqual([line.split()[0] for line in lines[:-1]], ['NO', 'NO', 'NO'])
        self.assertEqual(sum(line.startswith('NO PROJECT') for line in lines), 1)
        self.assertTrue(lines[-1].startswith(C.BAD + '3 finding(s)'))

    def test_clean_tree_exit_0(self):
        self.plant([A, B])
        rc, lines = self.run_tool('--check-runners')
        self.assertEqual((rc, lines), (0, [C.OK + '3 test file(s) in 2 test project(s), 2 runner(s)']))

    def test_run_only_flags_are_usage(self):
        self.plant([A, B])
        for extra in (['--base', 'HEAD'], ['--head', 'HEAD'], ['--also', 'x'], ['--log-dir', 'd']):
            rc, lines = self.run_tool('--check-runners', *extra)
            self.assertEqual(rc, 2, extra)
            self.assertIn(extra[0], lines[0])

    def test_a_folder_in_no_git_checkout_is_usage(self):
        plain = os.path.join(self.fx.base, 'plain')
        os.makedirs(plain)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = tool.main(['-C', plain, '--check-runners'])
        self.assertEqual(rc, 2)
        self.assertIn('no git checkout', out.getvalue())

    def test_neither_or_both_modes_is_usage(self):
        self.plant([A, B])
        with redirect_stdout(io.StringIO()), mock.patch('sys.stderr', io.StringIO()):
            self.assertEqual(self.run_tool()[0], 2)
            self.assertEqual(self.run_tool('--check-runners', '--tests', 'x')[0], 2)


if __name__ == '__main__':
    unittest.main()
