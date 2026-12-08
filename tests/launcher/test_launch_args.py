"""launch.py handoff --state: an existing file only (arguments and exit codes)."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'tools'))
import launch                                                       # noqa: E402
from tests.launcher.fakes import FakeHost, Home, windows_text                     # noqa: E402


class HandoffState(unittest.TestCase):
    def test_a_missing_file_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, 'no-such-state.md')
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as e:
                launch.parser().parse_args(['handoff', '--session', 'alpha', '--account', '2', '--state', missing])
            self.assertEqual(e.exception.code, 2)
            self.assertIn('no such file: ' + missing, err.getvalue())

    def test_a_relative_path_is_made_absolute(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'state-r2.md'), 'w', encoding='utf-8') as f:
                f.write('note\n')
            here = os.getcwd()
            os.chdir(d)
            try:
                expected = os.path.join(os.getcwd(), 'state-r2.md')
                a = launch.parser().parse_args(['handoff', '--session', 'alpha', '--account', '2',
                                                '--state', 'state-r2.md'])
            finally:
                os.chdir(here)
            self.assertTrue(os.path.isabs(a.state))
            self.assertEqual(os.path.normcase(a.state), os.path.normcase(expected))

    def test_an_existing_file_is_taken_and_no_state_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            note = os.path.join(d, 'state-r2.md')
            with open(note, 'w', encoding='utf-8') as f:
                f.write('note\n')
            a = launch.parser().parse_args(['handoff', '--session', 'alpha', '--account', '2', '--state', note])
            self.assertEqual(a.state, note)
        a = launch.parser().parse_args(['handoff', '--session', 'alpha', '--account', '2'])
        self.assertIsNone(a.state)


class TopicArgs(unittest.TestCase):
    """launch.py topic: --worktree, --brief and --slug are required; run passes them through."""

    def setUp(self):
        windows_text(self)

    def test_each_required_argument_missing_exits_2(self):
        full = ['topic', '--worktree', 'w', '--brief', 'b.md', '--slug', 'ab']
        for drop in ('--worktree', '--brief', '--slug'):
            with self.subTest(drop=drop):
                i = full.index(drop)
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
                    launch.parser().parse_args(full[:i] + full[i + 2:])
                self.assertEqual(e.exception.code, 2)
        a = launch.parser().parse_args(full + ['--plan'])
        self.assertEqual((a.worktree, a.brief, a.slug, a.account, a.plan), ('w', 'b.md', 'ab', 'auto', True))

    def test_run_starts_a_topic_session(self):
        from kitlib.git import repo as gitrepo
        h = Home(self, accounts=('1',))
        host = FakeHost(h.root)
        host.where = gitrepo.LINKED
        wt = h.repos['alpha']
        with open(os.path.join(wt, 'b.md'), 'w', encoding='utf-8') as f:
            f.write('brief\n')
        a = launch.parser().parse_args(['topic', '--worktree', wt, '--brief', 'b.md', '--slug', 'ab',
                                        '--account', '1'])
        launch.run(a, h.settings, host)
        text, = host.opened
        self.assertIn("$env:PM_KIT_ROLE = 'topic'", text)
        self.assertIn("-n 'topic-ab'", text)


class HostArgs(unittest.TestCase):
    """launch.py start --host: a registry host name; refused beside --session (the entry's own `host`
    chooses); root_cli builds the named host adapter's root_command with the stable kit."""

    def setUp(self):
        windows_text(self)

    def test_host_choices_and_session_refusal(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
            launch.parser().parse_args(['start', '--repo', 'alpha', '--host', 'nope'])
        self.assertEqual(e.exception.code, 2)
        h = Home(self, accounts=('1',))
        host = FakeHost(h.root)
        a = launch.parser().parse_args(['start', '--session', 'k', '--host', 'codex'])
        with self.assertRaisesRegex(launch.S.LaunchError, 'drop --host'):
            launch.run(a, h.settings, host)
        a = launch.parser().parse_args(['start', '--repo', 'alpha', '--host', 'codex', '--account', '1'])
        with self.assertRaisesRegex(launch.S.LaunchError, '^--host codex: drop --account'):
            launch.run(a, h.settings, host)
        self.assertEqual(host.opened, [])

    def test_root_cli_is_the_adapters_root_command_on_the_stable_kit(self):
        from hosts.codex.adapter import launcher as codex_launcher
        build = launch.root_cli('C:/stable')('codex')
        self.assertIs(build.func, codex_launcher.root_command)
        self.assertEqual(build.keywords, {'kit': 'C:/stable'})


class HandoffStateWiring(unittest.TestCase):
    def test_run_passes_the_state_file_to_the_successors_first_message(self):
        h = Home(self, accounts=('1', '2'))
        h.write_state('sessions.json', {'alpha': {'repo': 'alpha', 'agent': True, 'stem': 'alpha-coord',
                                                   'state': 'entry-state.md', 'account': 1,
                                                   'name': 'alpha-coord-a1'}})
        h.write_state('coordinators.json', {'alpha': 1})
        host = FakeHost(h.root)
        note = os.path.join(h.root, 'state-r2.md')
        with open(note, 'w', encoding='utf-8') as f:
            f.write('note\n')
        a = launch.parser().parse_args(['handoff', '--session', 'alpha', '--account', '2', '--state', note])
        launch.run(a, h.settings, host)
        text, = host.opened
        self.assertIn('state-r2.md', text)
        self.assertNotIn('entry-state.md', text)


class FillHoldArgs(unittest.TestCase):
    """launch.py fill-hold: a set or a clear names --repo or --machine (not both); --machine
    sets, lists and clears the machine's hold."""

    def run_args(self, h, *argv):
        return launch.run(launch.parser().parse_args(['fill-hold'] + list(argv)), h.settings,
                          FakeHost(h.root))

    def test_a_set_or_a_clear_needs_a_target(self):
        h = Home(self)
        for argv in (['--clear'], ['--reason', 'r'], ['--until', '2999-01-01T00:00']):
            with self.assertRaises(launch.S.LaunchError) as e:
                self.run_args(h, *argv)
            self.assertIn('--repo NAME or --machine', str(e.exception))

    def test_repo_and_machine_together_exit_2(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as e:
            launch.parser().parse_args(['fill-hold', '--repo', 'alpha', '--machine', '--clear'])
        self.assertEqual(e.exception.code, 2)

    def test_the_machine_hold_sets_lists_and_clears(self):
        h = Home(self)
        self.assertEqual(self.run_args(h), ['No hold.'])
        self.assertIn('Held the machine', self.run_args(h, '--machine', '--reason', 'r')[0])
        listed = self.run_args(h)
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0].startswith('machine: r (set '))
        self.assertEqual(self.run_args(h, '--machine', '--clear'), ['Cleared the hold on the machine.'])
        self.assertEqual(self.run_args(h), ['No hold.'])


if __name__ == '__main__':
    unittest.main()
