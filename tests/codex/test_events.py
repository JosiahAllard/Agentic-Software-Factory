"""hosts.codex.adapter.events: Codex's hook payloads parsed into kitlib.host.Action."""
import os
import unittest
from unittest import mock

from hosts.codex.adapter.events import CodexAction, parse, patch_targets
from kitlib.host import Action

CWD = 'C:/r/.codex/worktrees/w'


def event(tool, data, **extra):
    ev = dict(hook_event_name='PreToolUse', tool_name=tool, tool_input=data, cwd=CWD)
    ev.update(extra)
    return ev


def bash(command, shell='powershell.exe', **data):
    return event('Bash', dict(data, command=command, shell=shell))


class Patch(unittest.TestCase):
    def test_every_target_including_both_rename_ends(self):
        patch = ('*** Begin Patch\n*** Add File: a.py\n+new\n*** Delete File: b.py\n'
                 '*** Update File: c.py\n*** Move to: d.py\n@@\n-old\n+new\n*** End Patch')
        self.assertEqual(patch_targets(patch), (('Add', 'a.py'), ('Delete', 'b.py'), ('Update', 'c.py'), ('Move', 'd.py')))
        got = parse('PreToolUse', event('apply_patch', {'command': patch}))
        self.assertIsInstance(got, tuple)
        self.assertEqual([a.path for a in got], ['a.py', 'b.py', 'c.py', 'd.py'])
        self.assertEqual({a.kind for a in got}, {'edit'})
        self.assertEqual(got[3].retarget, 'apply_patch "*** Move to: {path}"')

    def test_added_patch_like_text_is_content(self):
        patch = '*** Begin Patch\n*** Add File: a.txt\n+*** Delete File: b.txt\n*** End Patch'
        self.assertEqual(patch_targets(patch), (('Add', 'a.txt'),))

    def test_bad_patch_shapes_are_not_partially_allowed(self):
        for patch in ('', '*** Begin Patch\n*** End Patch', '*** Begin Patch\n*** Add File: \n*** End Patch',
                      '*** Begin Patch\n*** Delete File: a\n+bad\n*** End Patch',
                      '*** Begin Patch\n*** Add File: a\n+ok\n*** Mystery: b\n*** End Patch',
                      '*** Begin Patch\n*** Update File: a\n@@\n+x\n*** Move to: b\n*** End Patch',
                      '*** Begin Patch\n*** Update File: a\n*** Move to: b\n*** Move to: c\n*** End Patch',
                      '*** Begin Patch\n*** Add File: a\x00\n+ok\n*** End Patch', None):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                parse('PreToolUse', event('apply_patch', {'command': patch}))

    def test_raw_patch_input_is_supported(self):
        got = parse('PreToolUse', event('apply_patch', '*** Begin Patch\n*** Delete File: a\n*** End Patch'))
        self.assertEqual([a.path for a in got], ['a'])


class Shell(unittest.TestCase):
    def test_the_dialect_comes_from_the_named_interpreter(self):
        self.assertEqual(parse('PreToolUse', bash('pwd', 'bash.exe')).shell, 'bash')
        self.assertEqual(parse('PreToolUse', bash('pwd', 'C:\\Program Files\\Git\\bin\\sh.exe')).shell, 'bash')
        self.assertEqual(parse('PreToolUse', bash('Get-Location', 'pwsh')).shell, 'powershell')
        self.assertEqual(parse('PreToolUse', event('PowerShell', {'command': 'Get-Location'})).shell, 'powershell')

    def test_a_call_that_names_no_shell_is_read_in_each_shell_default_first(self):
        """Codex's payload drops the shell (T-719): no refusal, one Action per reading."""
        text = "Get-Content -Raw -LiteralPath 'a.txt'\r\ngit status"
        cmd_first = "cmd /c 'Get-Content -Raw -LiteralPath ''a.txt'''"
        for tool, key in (('Bash', 'command'), ('shell_command', 'command'), ('exec_command', 'cmd')):
            with self.subTest(tool=tool, platform='windows'), mock.patch('kitlib.platform.NAME', 'windows'):
                got = parse('PreToolUse', event(tool, {key: text}))
                self.assertIsInstance(got, tuple)
                self.assertEqual([(a.reading, a.shell, a.command) for a in got],
                                 [('PowerShell', 'powershell', text), ('bash', 'bash', text),
                                  ('cmd.exe', 'powershell', cmd_first)])
                self.assertFalse(any(isinstance(a, CodexAction) for a in got))
                self.assertEqual({(a.kind, a.tool, a.cwd) for a in got}, {('shell', tool, CWD)})
            with self.subTest(tool=tool, platform='linux'), mock.patch('kitlib.platform.NAME', 'linux'):
                got = parse('PreToolUse', event(tool, {key: text}))
                self.assertEqual([(a.reading, a.shell) for a in got], [('bash', 'bash'), ('PowerShell', 'powershell')])

    def test_cmd_reads_only_the_first_line_and_a_blank_one_not_at_all(self):
        with mock.patch('kitlib.platform.NAME', 'windows'):
            got = parse('PreToolUse', event('Bash', {'command': '\r\necho a > b'}))
            self.assertEqual([a.reading for a in got], ['PowerShell', 'bash'])
            got = parse('PreToolUse', event('Bash', {'command': 'echo a ^\necho b > c'}))
            self.assertEqual(got[2].command, "cmd /c 'echo a ^'")

    def test_a_named_shell_or_the_powershell_tool_gives_one_action(self):
        for ev in (bash('pwd', 'bash.exe'), event('PowerShell', {'command': 'Get-Location'})):
            with self.subTest(ev=ev):
                a = parse('PreToolUse', ev)
                self.assertIsInstance(a, Action)
                self.assertEqual(a.reading, '')

    def test_a_readings_hint(self):
        from hosts.codex.adapter.events import reading_hint
        with mock.patch('kitlib.platform.NAME', 'windows'):
            got = parse('PreToolUse', event('Bash', {'command': "cat <<'EOF'\nx\nEOF"}))
            self.assertEqual([reading_hint(a) for a in got],
                             ['use a PowerShell here-string piped into its cmdlet, or apply_patch',
                              'if this is PowerShell, pipe the here-string into its cmdlet or use apply_patch',
                              'put & | < > inside double quotes'])
            self.assertEqual(reading_hint(parse('PreToolUse', event('Bash', {'command': 'pwd'}))[0]), '')
            self.assertEqual(reading_hint(parse('PreToolUse', bash('pwd', 'bash.exe'))), '')
        with mock.patch('kitlib.platform.NAME', 'linux'):
            got = parse('PreToolUse', event('Bash', {'command': 'pwd'}))
            self.assertEqual([reading_hint(a) for a in got], ['', ''])
            got = parse('PreToolUse', event('Bash', {'command': "cat <<'EOF'\nx\nEOF"}))
            self.assertEqual([reading_hint(a) for a in got],
                             ['', 'use apply_patch, or on Windows a PowerShell here-string piped into its cmdlet'])

    def test_an_unreadable_interpreters_refusal_follows_the_platform(self):
        """PowerShell or Git Bash on Windows, bash on Linux."""
        for name, use in (('windows', '; use PowerShell or Git Bash'), ('linux', '; use bash')):
            with self.subTest(platform=name), mock.patch('kitlib.platform.NAME', name):
                a = parse('PreToolUse', bash('pwd', 'fish'))
                self.assertEqual((a.kind, a.shell), ('shell', None))
                self.assertTrue(a.refusal.endswith(use), a.refusal)
                self.assertIn("'fish'", a.refusal)
                self.assertEqual('PowerShell' in a.refusal, name == 'windows')

    def test_an_unknown_interpreter_carries_a_refusal(self):
        for ev, shell in ((bash('dir', 'cmd.exe'), 'powershell'), (bash('x', 3), None)):
            with self.subTest(ev=ev):
                a = parse('PreToolUse', ev)
                self.assertIsInstance(a, CodexAction)
                self.assertEqual((a.kind, a.shell), ('shell', shell))
                self.assertTrue(a.refusal)
        self.assertNotIsInstance(parse('PreToolUse', bash('pwd', 'bash.exe')), CodexAction)

    def test_the_command_and_a_workdir(self):
        a = parse('PreToolUse', event('exec_command', {'cmd': 'Get-Location', 'shell': 'pwsh.exe', 'workdir': 'sub'}))
        self.assertEqual(a, Action('shell', tool='exec_command', command='Get-Location', cwd=CWD, shell='powershell',
                                   workdir=os.path.normpath(os.path.join(CWD, 'sub'))))
        b = parse('PreToolUse', bash('Get-Location', workdir='D:/elsewhere'))
        self.assertEqual(b.workdir, 'D:/elsewhere')
        self.assertIsNone(parse('PreToolUse', bash('Get-Location')).workdir)

    def test_interactive_input_carries_a_refusal(self):
        for data in ({'cmd': 'powershell', 'tty': True}, {'cmd': 'pwd', 'interactive': True},
                     {'cmd': 'pwd', 'stdin': 'git push'}):
            with self.subTest(data=data):
                a = parse('PreToolUse', event('exec_command', dict(data, shell='pwsh.exe')))
                self.assertEqual((a.kind, a.shell, a.command), ('shell', 'powershell', data['cmd']))
                self.assertTrue(a.refusal)
                with self.subTest(shell=None):      # every reading of a call that names no shell carries it
                    got = parse('PreToolUse', event('exec_command', data))
                    self.assertTrue(got and all(isinstance(r, CodexAction) and r.refusal for r in got))
        for data in ({'cmd': ''}, {'cmd': 3}, {'cmd': [3]}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse('PreToolUse', event('exec_command', dict(data, shell='pwsh.exe')))
        sent = parse('PreToolUse', event('write_stdin', {'session_id': 1, 'chars': 'git push\n'}))
        self.assertEqual((sent.kind, bool(sent.refusal)), ('other', True))
        with self.assertRaises(ValueError):
            parse('PreToolUse', event('write_stdin', {'session_id': 1, 'extra': 1}))
        self.assertEqual(parse('PreToolUse', event('write_stdin', {'session_id': 1, 'chars': ''})).kind, 'other')


class Kinds(unittest.TestCase):
    def test_file_tools_mcp_and_others(self):
        w = parse('PreToolUse', event('Write', {'file_path': 'a.py', 'content': ''}))
        self.assertEqual((w.kind, w.path, w.retarget), ('edit', 'a.py', 'Write(file_path="{path}")'))
        self.assertEqual(parse('PreToolUse', event('mcp__machine-lock__lock_free', {})).kind, 'mcp')
        for tool in ('Read', 'update_plan', 'spawn_agent', 'unknown_writer'):
            self.assertEqual(parse('PreToolUse', event(tool, {})), Action('other', tool=tool, cwd=CWD), tool)

    def test_starts(self):
        self.assertEqual(parse('SessionStart', {'hook_event_name': 'SessionStart', 'cwd': CWD}),
                         Action('session_start', cwd=CWD))
        self.assertEqual(parse('PostCompact', {'cwd': CWD}).kind, 'session_start')
        self.assertEqual(parse('SubagentStart', {'cwd': CWD}).kind, 'subagent_start')

    def test_a_payload_carries_no_identity_whatever_it_claims(self):
        a = parse('PreToolUse', bash('Get-Location', agent_type='lander', agent_id='child', role='owner'))
        self.assertEqual((a.agent, a.agent_role, a.role), (None, None, None))

    def test_bad_events_are_refused(self):
        bad = [None, {}, event('Write', {}), event('PowerShell', {'command': 3}), event('', {}),
               dict(bash('pwd'), cwd='relative'), dict(bash('pwd'), hook_event_name='PostToolUse')]
        for ev in bad:
            with self.subTest(ev=ev), self.assertRaises(ValueError):
                parse('PreToolUse', ev)
        with self.assertRaises(ValueError):
            parse('Stop', {'cwd': CWD})

    def test_each_refusal_names_its_own_site(self):
        """Every raise site tags its plain ValueError with its own `error` token, the refusal log's
        record of which payload shape failed (kitlib.hookrun.main.error_kind)."""
        def patch(*body):
            return event('apply_patch', {'command': '\n'.join(('*** Begin Patch',) + body + ('*** End Patch',))})
        sites = [
            ('PreToolUse', None, 'payload-not-object'),
            ('PreToolUse', dict(bash('pwd'), hook_event_name='PostToolUse'), 'event-mismatch'),
            ('Stop', {'cwd': CWD}, 'event-unhooked'),
            ('PreToolUse', event('', {}), 'tool-name-missing'),
            ('PreToolUse', dict(bash('pwd'), cwd='relative'), 'cwd-not-absolute'),
            ('PreToolUse', event('Write', {}), 'file-target-missing'),
            ('PreToolUse', event('write_stdin', {'session_id': 1, 'extra': 1}), 'stdin-input-unknown'),
            ('PreToolUse', event('Bash', 'pwd'), 'shell-input-not-object'),
            ('PreToolUse', event('exec_command', {'cmd': '', 'shell': 'pwsh.exe'}), 'shell-command-missing'),
            ('PreToolUse', bash('pwd', workdir=''), 'shell-workdir-invalid'),
            ('PreToolUse', event('exec_command', {'cmd': [3], 'shell': 'pwsh.exe'}), 'shell-argv-invalid'),
            ('PreToolUse', event('apply_patch', {'command': None}), 'patch-not-text'),
            ('PreToolUse', event('apply_patch', {'command': ''}), 'patch-envelope'),
            ('PreToolUse', patch('*** Add File: '), 'patch-target-invalid'),
            ('PreToolUse', patch('*** Update File: a', '*** Move to: b', '*** Move to: c'), 'patch-rename-invalid'),
            ('PreToolUse', patch('*** Add File: a', '+ok', '*** Mystery: b'), 'patch-directive'),
        ]
        for name, payload, error in sites:
            with self.subTest(error=error):
                with self.assertRaises(ValueError) as caught:
                    parse(name, payload)
                self.assertIs(type(caught.exception), ValueError)
                self.assertEqual(getattr(caught.exception, 'error', None), error)
        self.assertEqual(len({error for _, _, error in sites}), len(sites))


if __name__ == '__main__':
    unittest.main()
