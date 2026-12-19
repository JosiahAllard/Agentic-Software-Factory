"""The window script's order and the call that opens it (kitlib/launcher/window.py)."""
import os
import re
import unittest
from unittest import mock

from kitlib.launcher import window
from kitlib.proc import console
from tests.launcher.fakes import windows_text
from tests.platforms import windows_only


class ClaudeCommand(unittest.TestCase):
    def setUp(self):
        windows_text(self)

    DEFAULT = ("claude --agent a --model 'm' --effort high --autocompact 5 --add-dir 'd' "
               "--permission-mode auto --remote-control 'n' -n 'n' 'it''s'")

    def test_the_default_command_line_is_unchanged(self):
        self.assertEqual(window.claude_command('n', "it's", 'a', 'm', 'high', 5, add_dir='d'), self.DEFAULT)
        self.assertEqual(window.claude_command('n', 'p', remote_control=True),
                         "claude --permission-mode auto --remote-control 'n' -n 'n' 'p'")

    def test_none_keeps_every_session_kind_byte_identical(self):
        c = window.claude_command
        self.assertEqual(c('n', 'p', 'a', permission_mode=None),
                         "claude --agent a --permission-mode auto --remote-control 'n' -n 'n' 'p'")

    def test_a_given_mode_replaces_the_default(self):
        got = window.claude_command('n', "it's", 'a', 'm', 'high', 5, add_dir='d', permission_mode='acceptEdits')
        self.assertEqual(got, self.DEFAULT.replace('--permission-mode auto', '--permission-mode acceptEdits'))
        self.assertEqual(got.count('--permission-mode'), 1)
        self.assertEqual(window.claude_command('n', 'p', permission_mode='default'),
                         "claude --permission-mode default --remote-control 'n' -n 'n' 'p'")

    def test_an_unknown_mode_raises(self):
        for bad in ('', 'yolo', 'AUTO', 'bypassPermissions', 'dontAsk'):
            with self.assertRaises(ValueError):
                window.claude_command('n', 'p', permission_mode=bad)

    def test_no_remote_control_drops_only_that_pair(self):
        got = window.claude_command('n', "it's", 'a', 'm', 'high', 5, add_dir='d', remote_control=False)
        self.assertEqual(got, self.DEFAULT.replace(" --remote-control 'n'", ''))
        self.assertIn(" -n 'n' ", got)


@unittest.skipIf(window._linux(), 'the PowerShell window script; Linux writes a bash one')
class CurlyQuotes(unittest.TestCase):
    """PowerShell reads U+2018 to U+201B as single quotes: q doubles each, the readers undo it."""

    def test_q_doubles_every_single_quote_character(self):
        for c in "'\u2018\u2019\u201a\u201b":
            self.assertEqual(window.q('it%ss' % c), "'it%s%ss'" % (c, c))
        self.assertEqual(window.q('it\u2019s'), "'it\u2019\u2019s'")

    def test_a_script_with_curly_quotes_reads_back_through_unlisted(self):
        from kitlib.launcher import unlisted
        name = 'deep-x\u2019y'
        prompt = "fix the owner\u2019s \u2018bug\u2019 isn't \u201a\u201b"
        folder = 'C:/a\u2019b'
        cmd = window.claude_command(name, prompt, 'deep-worker', model='m\u2018x', effort='high',
                                    add_dir='D:/d\u201bz', remote_control=True)
        script = window.script(name, 'deep-worker', folder, cmd, config_dir='C:/cfg\u2019s',
                               agent_temp='C:/t\u201amp')
        got = unlisted.read_window(script, name)
        self.assertEqual((got['prompt'], got['folder']), (prompt, folder))
        self.assertEqual((got['model'], got['add_dir']), ('m\u2018x', 'D:/d\u201bz'))
        self.assertEqual((got['config_dir'], got['agent_temp']), ('C:/cfg\u2019s', 'C:/t\u201amp'))

    def test_a_mixed_pair_reads_as_its_second_character(self):
        from kitlib.launcher import unlisted
        self.assertEqual(unlisted._unq("'a\u2019\u2018b'"), 'a\u2018b')
        self.assertEqual(unlisted._unq("'a\u2019\u2019b'"), 'a\u2019b')


class ScriptOrder(unittest.TestCase):
    def setUp(self):
        windows_text(self)
        self.text = window.script('alpha-coord-a2', 'coordinator', '/repos/alpha', 'claude --x',
                                  config_dir='/acct2', agent_temp='/agent-temp')

    def at(self, part):
        i = self.text.find(part)
        self.assertNotEqual(i, -1, part)
        return i

    def test_env_load_then_clear_then_persist_then_mark_then_account(self):
        # The scheduled jobs' marker (spawn.SCHEDULED_ENV) is cleared after the user environment
        # loads: a window the carrier started is no scheduled job (docs/lock-api.md "Who may").
        order = [self.at("$Host.UI.RawUI.WindowTitle = 'alpha-coord-a2'"),
                 self.at(window.USER_ENV),
                 self.at(window.CLEAR_CLAUDE),
                 self.at("Remove-Item Env:MACHINE_LOCK_SCHEDULED -ErrorAction SilentlyContinue"),
                 self.at(window.PERSIST),
                 self.at("$env:PM_KIT_ROLE = 'coordinator'"),
                 self.at("$env:PM_KIT_SESSION_NAME = 'alpha-coord-a2'"),
                 self.at("$env:CLAUDE_CONFIG_DIR = '/acct2'"),
                 self.at("$env:TEMP = '/agent-temp'"),
                 self.at("Set-Location '/repos/alpha'"),
                 self.at('claude --x')]
        self.assertEqual(order, sorted(order))
        self.assertTrue(self.text.endswith('claude --x'))

    # The whole script, word for word: a Claude window's bytes do not change (an extra line fails here).
    PINNED = [
        "$Host.UI.RawUI.WindowTitle = 'alpha-coord-a2'",
        "foreach ($k in [Environment]::GetEnvironmentVariables('User').Keys) { if (@('Path','TEMP','TMP') "
        "-notcontains $k) { Set-Item -Path ('env:' + $k) -Value ([Environment]::GetEnvironmentVariable($k, "
        "'User')) } }",
        "Get-ChildItem Env: | Where-Object { $_.Name -match '^(CLAUDE|ANTHROPIC)' } | ForEach-Object "
        "{ [Environment]::SetEnvironmentVariable($_.Name, $null, 'Process') }",
        'Remove-Item Env:MACHINE_LOCK_SCHEDULED -ErrorAction SilentlyContinue',
        "$env:CLAUDE_CODE_FORCE_SESSION_PERSISTENCE = '1'",
        "$env:PM_KIT_ROLE = 'coordinator'",
        "$env:PM_KIT_SESSION_NAME = 'alpha-coord-a2'",
        "$env:CLAUDE_CONFIG_DIR = '/acct2'",
        "if (-not (Test-Path '/agent-temp')) { New-Item -ItemType Directory -Force '/agent-temp' | Out-Null }",
        "$env:AGENT_TEMP = '/agent-temp'", "$env:TEMP = '/agent-temp'", "$env:TMP = '/agent-temp'",
        "Set-Location '/repos/alpha'", 'claude --x']

    def test_the_claude_script_is_pinned_whole(self):
        self.assertEqual(self.text, '; '.join(self.PINNED))

    def test_a_cli_host_adds_its_one_line_after_the_name(self):
        text = window.script('alpha-coord-a2', 'coordinator', '/repos/alpha', 'claude --x',
                             config_dir='/acct2', agent_temp='/agent-temp', cli_host='codex')
        self.assertEqual(text, '; '.join(self.PINNED[:7] + ["$env:PM_KIT_HOST = 'codex'"] + self.PINNED[7:]))

    def test_the_clear_covers_the_child_session_marker_and_spares_the_kit_marks(self):
        pattern = re.search(r"-match '([^']+)'", window.CLEAR_CLAUDE).group(1)
        for name in ('CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_FORCE_SESSION_PERSISTENCE',
                     'ANTHROPIC_BASE_URL', 'claude_code_child_session'):
            self.assertTrue(re.search(pattern, name, re.IGNORECASE), name)    # PowerShell -match ignores case
        for name in ('PM_KIT_ROLE', 'PM_KIT_SESSION_NAME', 'TEMP', 'MY_CLAUDE'):
            self.assertFalse(re.search(pattern, name, re.IGNORECASE), name)
        self.assertIn("'Process'", window.CLEAR_CLAUDE)
        self.assertEqual(window.PERSIST, "$env:CLAUDE_CODE_FORCE_SESSION_PERSISTENCE = '1'")

    def test_the_user_env_load_skips_path_temp_and_tmp(self):
        self.assertIn("@('Path','TEMP','TMP') -notcontains $k", window.USER_ENV)
        self.assertIn("GetEnvironmentVariables('User')", window.USER_ENV)

    def test_the_default_folder_removes_config_dir_after_the_clear(self):
        text = window.script('n', 'plain', '/r', 'claude')
        self.assertNotIn('$env:CLAUDE_CONFIG_DIR =', text)
        self.assertLess(text.index(window.CLEAR_CLAUDE), text.index('Remove-Item Env:CLAUDE_CONFIG_DIR'))
        self.assertNotIn('$env:TEMP', text)


class FakeRun(object):
    def __init__(self, code=0, stderr=''):
        self.code, self.stderr, self.calls = code, stderr, []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        return type('R', (), {'returncode': self.code, 'stderr': self.stderr, 'stdout': ''})()


class OpenWindow(unittest.TestCase):
    TEXT = "Set-Location '/r'; claude 'it''s'"

    def setUp(self):
        windows_text(self)

    def test_runner_script_runs_conhost_minimized_with_the_encoded_script(self):
        r = window.runner_script(self.TEXT)
        self.assertTrue(r.startswith('$null = (New-Object -ComObject WScript.Shell).Run('))
        self.assertTrue(r.endswith(", 7, $false)"))
        b64 = re.search(r'-EncodedCommand ([A-Za-z0-9+/=]+)', r).group(1)
        self.assertEqual(window.decode(b64), self.TEXT)
        self.assertIn("'conhost.exe powershell.exe -NoExit -EncodedCommand ", r)

    @windows_only("the console code page ('oem') is Windows only")
    def test_open_window_passes_the_runner_to_powershell(self):
        run = FakeRun()
        window.open_window(self.TEXT, run=run)
        (argv, kw), = run.calls
        self.assertEqual(argv[:4], ['powershell', '-NoProfile', '-NonInteractive', '-Command'])
        self.assertEqual(argv[4], window.runner_script(self.TEXT))
        self.assertEqual((kw['timeout'], kw['capture_output'], kw['errors']), (60, True, 'replace'))
        self.assertEqual(kw['encoding'], console.output_encoding(kw['creationflags']))

    @mock.patch('kitlib.launcher.window.output_encoding', lambda flags: 'utf-8')   # no console read
    def test_the_window_starts_without_another_hosts_or_the_callers_marks(self):
        # A Codex root's PM_KIT_HOST and thread id never reach the Claude window it opens; the
        # lock token and an ordinary variable do (sessionmark.child_environment).
        with mock.patch.dict(os.environ, {'PM_KIT_HOST': 'codex', 'CODEX_THREAD_ID': 't1',
                                          'MACHINE_LOCK_RUN': 'r:1:2', 'KEEP_ME': 'k', 'CLAUDE_X': 'c',
                                          'CODEX_HOME': 'h'}):
            run = FakeRun()
            window.open_window(self.TEXT, run=run)
            codex = FakeRun()
            window.open_window(self.TEXT, run=codex, cli_host='codex')
        (_, kw), = run.calls
        env = kw['env']
        self.assertNotIn('PM_KIT_HOST', env)
        self.assertNotIn('CODEX_THREAD_ID', env)
        self.assertEqual((env['MACHINE_LOCK_RUN'], env['KEEP_ME']), ('r:1:2', 'k'))
        self.assertEqual((env.get('CLAUDE_X'), 'CODEX_HOME' in env), ('c', False))   # scrubbed as a Claude child
        (_, kw), = codex.calls
        self.assertEqual((kw['env'].get('CODEX_HOME'), 'CLAUDE_X' in kw['env']), ('h', False))
        self.assertNotIn('PM_KIT_HOST', kw['env'])     # its own script line sets it
        self.assertEqual(kw['env']['KEEP_ME'], 'k')

    @mock.patch('kitlib.launcher.window.output_encoding', lambda flags: 'utf-8')   # no console read
    def test_a_failed_open_is_a_runtime_error(self):
        with self.assertRaisesRegex(RuntimeError, r'powershell exit 1\): boom'):
            window.open_window(self.TEXT, run=FakeRun(1, 'boom\n'))


if __name__ == '__main__':
    unittest.main()
