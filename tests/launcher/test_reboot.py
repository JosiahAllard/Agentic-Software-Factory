"""After a reboot (kitlib/launcher/reboot.py): plain entries start and agent entries are left to the
hub, a failed start never stops the run, and briefs reach every entry that has one."""
import os
import subprocess
import unittest
from unittest import mock

from kitlib.launcher import reboot, start
from kitlib.launcher import settings as S
from tests.launcher.fakes import FakeHost, Home, role_of, windows_text

# plain sessions (agent false): the ones after-reboot starts
ALPHA = {'repo': 'alpha', 'agent': False, 'stem': 'alpha-coord', 'state': 's.md', 'account': 1, 'name': 'alpha-coord-a1'}
BETA = {'repo': 'alpha', 'agent': False, 'stem': 'beta-coord', 'state': 's.md', 'account': 1, 'name': 'beta-coord-a1'}
COORD = {'repo': 'alpha', 'agent': True, 'stem': 'lead-coord', 'state': 's.md', 'account': 1, 'name': 'lead-coord-a1'}
HELPER = {'repo': 'alpha', 'agent': False, 'stem': 'alpha-help', 'state': 's.md', 'brief': 'b.md', 'account': 1,
          'name': 'alpha-help-a1'}
LINUX_TEST = {'Name': 'claude', 'ProcessId': 8, 'ExecutablePath': '/usr/bin/claude',
              'CommandLine': "claude --remote-control 'autostart-test' -n 'autostart-test'"}
WIN_TEST = dict(LINUX_TEST, Name='claude.exe')


class ProcessImages(unittest.TestCase):
    """The checks matched only Name == claude.exe, so on Linux (Name 'claude') none ever fired."""

    def test_linux_rows_match_running(self):
        with mock.patch('kitlib.platform.NAME', 'linux'):
            self.assertTrue(reboot.running([LINUX_TEST], reboot.TEST_NAME))
            self.assertFalse(reboot.running([LINUX_TEST], 'other'))

    def test_windows_rows_still_match(self):
        with mock.patch('kitlib.platform.NAME', 'windows'):
            self.assertTrue(reboot.running([WIN_TEST], reboot.TEST_NAME))
            self.assertFalse(reboot.running([LINUX_TEST], reboot.TEST_NAME))

    def test_a_second_test_run_is_skipped_on_linux(self):
        h = Home(self)
        host = FakeHost(h.root, procs=[LINUX_TEST])
        with mock.patch('kitlib.platform.NAME', 'linux'):
            out = reboot.run(h.settings, host, test=True)
        self.assertEqual(host.opened, [])
        self.assertEqual(out[-1], 'test session already running')


class FailingHost(FakeHost):
    """Opening a window whose script names `bad` raises `exc`."""

    def __init__(self, home, bad, exc, **kw):
        FakeHost.__init__(self, home, **kw)
        self.bad, self.exc = bad, exc

    def open_window(self, text, **kw):
        if "-n '%s" % self.bad in text:
            raise self.exc
        FakeHost.open_window(self, text, **kw)


class FailedStarts(unittest.TestCase):
    def setUp(self):
        self.h = Home(self)
        self.h.write_state('sessions.json', {'alpha': dict(ALPHA), 'beta': dict(BETA)})

    def check(self, exc, said):
        host = FailingHost(self.h.root, 'alpha-coord', exc)
        out = reboot.run(self.h.settings, host)
        self.assertTrue(any(line.startswith('FAILED to start alpha : ') and said in line for line in out), out)
        names = sorted(role_of(t) for t in host.opened)
        self.assertEqual(names, ['plain'])                              # beta still starts
        written = self.h.read_state('sessions.json')
        self.assertEqual(written['alpha'], ALPHA)                        # the failed entry is unchanged
        self.assertEqual(written['beta']['name'], 'beta-coord-a1')
        with open(os.path.join(self.h.state, reboot.LOG), encoding='utf-8') as f:
            self.assertIn('FAILED to start alpha', f.read())

    def test_a_runtime_error_from_the_window_is_logged_and_the_run_goes_on(self):
        self.check(RuntimeError('opening the window failed (powershell exit 1): x'), 'RuntimeError: opening')

    def test_a_timeout_is_logged_and_the_run_goes_on(self):
        self.check(subprocess.TimeoutExpired(['powershell'], 60), 'TimeoutExpired')

    def test_a_refusal_is_logged_as_before(self):
        self.check(S.LaunchError('No repo at x'), 'No repo at x')


class Briefs(unittest.TestCase):
    def test_after_reboot_passes_the_brief_of_every_plain_entry(self):
        h = Home(self)
        h.write_state('sessions.json', {'helper': dict(HELPER), 'alpha': dict(ALPHA, brief='c.md')})
        host = FakeHost(h.root)
        reboot.run(h.settings, host)
        briefs = sorted(t for t in host.opened if role_of(t) == 'plain')
        self.assertEqual(len(briefs), 2)
        self.assertTrue(any('Read your standing brief b.md first. ' in t for t in briefs))
        self.assertTrue(any('Read your standing brief c.md first. ' in t for t in briefs))

    def test_the_prompt_names_the_state_note_and_no_pm(self):
        h = Home(self)
        h.write_state('sessions.json', {'alpha': dict(ALPHA)})
        host = FakeHost(h.root)
        reboot.run(h.settings, host)
        text, = host.opened
        self.assertIn('read your state note s.md, then continue your queue.', text)
        self.assertNotIn('pm-session', text)
        self.assertNotIn('Project Manager', text)

    def test_entry_start_args_keeps_the_hand_off_rule_unless_any_brief(self):
        args = start.entry_start_args(None, 'helper', HELPER, '2', 'go')
        self.assertNotIn('brief', args)
        self.assertTrue(args['no_agent'])
        args = start.entry_start_args(None, 'helper', HELPER, '2', 'go', any_brief=True)
        self.assertEqual(args['brief'], 'b.md')
        self.assertEqual(start.entry_start_args(None, 'lead', dict(COORD, brief='c.md'), '2', 'go')['brief'], 'c.md')
        self.assertNotIn('brief', start.entry_start_args(None, 'lead', COORD, '2', 'go', any_brief=True))

    def test_dry_run_opens_and_logs_nothing(self):
        h = Home(self)
        h.write_state('sessions.json', {'helper': dict(HELPER)})
        host = FakeHost(h.root)
        out = reboot.run(h.settings, host, dry_run=True)
        self.assertTrue(any(line.startswith('would start alpha-help-a') for line in out), out)
        self.assertEqual(host.opened, [])
        self.assertFalse(os.path.exists(os.path.join(h.state, reboot.LOG)))
        self.assertEqual(h.read_state('sessions.json'), {'helper': HELPER})

    def test_dry_run_says_the_brief(self):
        h = Home(self)
        h.write_state('sessions.json', {'helper': dict(HELPER)})
        out = reboot.run(h.settings, FakeHost(h.root), dry_run=True)
        self.assertTrue(any(line.startswith('would start alpha-help-a') and 'brief=b.md' in line for line in out), out)


class HubOwnsCoordinators(unittest.TestCase):
    """The hub is the only restarter: its coord-restart job starts the coordinators, and runs
    after-reboot once after a boot for the plain sessions."""

    def test_the_plain_entry_starts_and_the_agent_entry_is_skipped(self):
        h = Home(self)
        h.write_state('sessions.json', {'lead': dict(COORD), 'helper': dict(HELPER)})
        host = FakeHost(h.root)
        out = reboot.run(h.settings, host)
        self.assertEqual(sorted(role_of(t) for t in host.opened), ['plain'])
        self.assertFalse(any("-n 'lead-coord" in t for t in host.opened))
        self.assertIn('lead a coordinator: the hub restarts it (coord-restart), skipped', out)
        self.assertTrue(any(line.startswith('started alpha-help-a') for line in out), out)
        self.assertEqual(h.read_state('sessions.json')['lead'], COORD)     # left as it was

    def test_an_entry_of_another_host_is_never_started_here(self):
        # A Codex entry is never started as a Claude session, `agent` or not (state.host_note).
        h = Home(self)
        h.write_state('sessions.json', {'kc': dict(COORD, stem='kc', host='codex'),
                                        'odd': dict(HELPER, host='codex'), 'helper': dict(HELPER, stem='h2')})
        host = FakeHost(h.root)
        out = reboot.run(h.settings, host)
        self.assertEqual(len(host.opened), 1)
        self.assertIn('kc host codex: not started here, skipped', out)
        self.assertIn('odd host codex without agent: not started here, skipped', out)

    def test_a_dry_run_says_the_skip_too(self):
        h = Home(self)
        h.write_state('sessions.json', {'lead': dict(COORD)})
        out = reboot.run(h.settings, FakeHost(h.root), dry_run=True)
        self.assertIn('lead a coordinator: the hub restarts it (coord-restart), skipped', out)
        self.assertFalse(any(line.startswith('would start lead-coord') for line in out), out)


class TopLevelFailures(unittest.TestCase):
    """The hidden task has no console: a failure before any entry is a FAILED log line, not a traceback."""

    def logged(self, h):
        with open(os.path.join(h.state, reboot.LOG), encoding='utf-8') as f:
            return f.read()

    def test_no_signed_in_account_logs_failed(self):
        h = Home(self, signed_out=('1', '2'))
        h.write_state('sessions.json', {'alpha': dict(ALPHA)})
        host = FakeHost(h.root)
        out = reboot.run(h.settings, host)
        self.assertTrue(any(line.startswith('FAILED, no session started : ') for line in out), out)
        self.assertEqual(host.opened, [])
        self.assertIn('FAILED, no session started', self.logged(h))

    def test_a_missing_or_bad_sessions_json_logs_failed(self):
        for bad in (None, 'not json'):
            h = Home(self)
            if bad is not None:
                with open(os.path.join(h.state, 'sessions.json'), 'w', encoding='utf-8') as f:
                    f.write(bad)
            host = FakeHost(h.root)
            out = reboot.run(h.settings, host)
            self.assertEqual([line for line in out if line.startswith('FAILED')][:1],
                             [line for line in out if line.startswith('FAILED, no session started : ')], out)
            self.assertIn('sessions.json', self.logged(h))
            self.assertEqual(host.opened, [])

    def test_a_bad_coordinators_json_is_not_read_and_the_sessions_still_start(self):
        h = Home(self)
        h.write_state('sessions.json', {'alpha': dict(ALPHA)})
        with open(os.path.join(h.state, 'coordinators.json'), 'w', encoding='utf-8') as f:
            f.write('{broken')
        host = FakeHost(h.root)
        out = reboot.run(h.settings, host)
        self.assertFalse(any(line.startswith('FAILED') for line in out), out)
        self.assertEqual([role_of(t) for t in host.opened], ['plain'])


class SaidAsItHappens(unittest.TestCase):
    """`after-reboot --test` waited WAIT_SECONDS with nothing said, then opened its window
    minimized: the owner took the silence for a failure."""

    class Watching(FakeHost):
        """Records what had been said when the run slept and when it opened a window."""

        def __init__(self, home, said):
            FakeHost.__init__(self, home)
            self.said, self.at_sleep, self.at_open = said, None, None

        def sleep(self, seconds):
            self.at_sleep = list(self.said)
            FakeHost.sleep(self, seconds)

        def open_window(self, text, **kw):
            self.at_open = list(self.said)
            FakeHost.open_window(self, text, **kw)

    def test_the_wait_is_said_before_it_starts_and_say_takes_every_line(self):
        h = Home(self)
        said = []
        host = self.Watching(h.root, said)
        out = reboot.run(h.settings, host, test=True, say=said.append)
        self.assertEqual(out, [])                                    # said, so not returned twice
        self.assertEqual(host.slept, [reboot.WAIT_SECONDS])
        self.assertEqual(host.at_sleep, ['start (test=True, dry_run=False)',
                                         'waiting %d s for the network before starting anything'
                                         % reboot.WAIT_SECONDS])
        self.assertEqual(host.at_open, host.at_sleep)
        self.assertEqual(len(said), 3, said)
        with open(os.path.join(h.state, reboot.LOG), encoding='utf-8') as f:
            self.assertEqual(f.read().count('waiting %d s' % reboot.WAIT_SECONDS), 1)

    def test_the_test_session_line_says_its_window_opens_minimized(self):
        windows_text(self)
        h = Home(self)
        host = FakeHost(h.root)
        out = reboot.run(h.settings, host, test=True)
        self.assertEqual(len(host.opened), 1)
        self.assertTrue(out[-1].startswith('started %s' % reboot.TEST_NAME), out)
        self.assertIn('minimized', out[-1])
        self.assertIn('taskbar', out[-1])
        self.assertIn(' --autocompact %d ' % start.DEFAULT_AUTOCOMPACT, host.opened[0])

    def test_a_refused_test_window_is_logged_not_raised(self):
        h = Home(self)
        host = FailingHost(h.root, reboot.TEST_NAME, S.LaunchError('duplicate session'))
        out = reboot.run(h.settings, host, test=True)
        self.assertTrue(out[-1].startswith('FAILED to start %s : duplicate session' % reboot.TEST_NAME), out)

    def test_a_missing_tmux_in_the_test_window_is_logged_not_raised(self):
        h = Home(self)
        host = FailingHost(h.root, reboot.TEST_NAME, RuntimeError('tmux not found'))
        try:
            out = reboot.run(h.settings, host, test=True)
        except RuntimeError as e:
            self.fail('run raised %r' % e)
        self.assertTrue(out[-1].startswith('FAILED to start %s : RuntimeError: tmux not found' % reboot.TEST_NAME), out)

    def test_a_dry_run_says_its_lines_too(self):
        h = Home(self)
        h.write_state('sessions.json', {'alpha': dict(ALPHA)})
        said = []
        self.assertEqual(reboot.run(h.settings, FakeHost(h.root), dry_run=True, say=said.append), [])
        self.assertTrue(any(line.startswith('would start alpha-coord-a1 (alpha)') for line in said), said)


if __name__ == '__main__':
    unittest.main()
