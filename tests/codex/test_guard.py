"""Codex hook payloads judged end to end: hosts.codex.adapter's parse and screen, then kitlib.guard with
the role policy on, as kitlib.hookrun.main runs them (the role policy every host shares is tests/guard/test_rolepolicy.py).

Codex's hooks carry no subagent identity, so a session is held by its PM_KIT_ROLE mark alone (the
role-only policy, hosts.json capabilities). The Codex branch held every marked call as a subagent;
what that changes is listed in hosts/codex/README.md, "Not verified"."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from hosts.codex.adapter import ADAPTER
from kitlib import kitroot
from kitlib.config import pmdata
from kitlib.guard import decide
from kitlib.hookrun import main as hookrun
from kitlib.host import Decision
from tests.guard import world as W
from tests.guard.test_rolepolicy import kit


class Base(unittest.TestCase):
    def setUp(self):
        self.w = W.World(kit=kit({}))
        self.addCleanup(self.w.cleanup)

    def event(self, tool, data, cwd=None):
        """A payload as Codex sends it: a shell call names no shell unless `data` does (NoShell)."""
        return {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': data, 'cwd': cwd or self.w.wt}

    def patch(self, *paths):
        body = ''.join('*** Add File: %s\n+x\n' % p for p in paths)
        return self.event('apply_patch', {'command': '*** Begin Patch\n' + body + '*** End Patch'})

    def judge(self, payload, role='worker', profile=None):
        """The Decision hookrun reaches on `payload` in a session marked `role` (None: the owner's);
        `profile` is the guard Ctx's host profile (None: the default host's)."""
        env = {'PM_KIT_ROLE': role} if role else {}
        guard = SimpleNamespace(decide=lambda a, environ=None, review=None, off=(), **_:
                                decide(a, self.w.ctx(environ=environ, kit=kitroot.root(), profile=profile), off=off))
        actions = ADAPTER.parse('PreToolUse', payload)
        return hookrun._judge(ADAPTER, guard, actions if isinstance(actions, tuple) else (actions,), env, None)

    def denied(self, payload, rule, role='worker'):
        d = self.judge(payload, role)
        self.assertEqual((d.verdict, d.rule), ('deny', rule), d.reason)
        return d

    def allowed(self, payload, role='worker'):
        d = self.judge(payload, role)
        self.assertEqual(d.verdict, 'allow', d.reason)


class MarkedSessions(Base):
    """Codex's hooks carry no subagent identity, so hookrun holds a marked session as an
    unidentified agent of its mark's role (kitlib.hookrun.main): the main-checkout rule and the
    write jail hold it as they hold a subagent elsewhere. The owner's unmarked session is unchanged."""
    ROLES = ('worker', 'senior-worker', 'analyst', 'test-runner', 'lander', 'pm', 'coordinator')

    def test_root_session_patch_to_main_is_denied(self):
        self.denied(self.patch(os.path.join(self.w.main, 'worker.py')), 'main-checkout')

    def test_pm_workflow_does_not_gain_main_edit_privilege(self):
        self.denied(self.patch(os.path.join(self.w.main, 'a.py')), 'main-checkout', role='pm')

    def test_multi_file_patch_is_denied_if_any_target_is_in_main(self):
        self.denied(self.patch('worker.py', os.path.join(self.w.main, 'a.py')), 'main-checkout')

    def test_a_rename_into_main_is_denied(self):
        dest = os.path.join(self.w.main, 'stolen.py')
        patch = '*** Begin Patch\n*** Update File: worker.py\n*** Move to: %s\n@@\n-a\n+b\n*** End Patch' % dest
        self.denied(self.event('apply_patch', {'command': patch}), 'main-checkout')

    def test_every_marked_role_is_held_off_main_and_outside_its_checkout(self):
        for role in self.ROLES:
            with self.subTest(role=role):
                for path, rule in ((os.path.join(self.w.main, 'src.py'), 'main-checkout'),
                                   (os.path.join(self.w.main, 'AGENTS.md'), 'main-checkout'),
                                   (os.path.join(self.w.plain, 'x.py'), 'write-jail')):
                    d = self.denied(self.event('Write', {'file_path': path, 'content': 'x'}), rule, role=role)
                    self.assertIn('role=subagent', d.reason)

    def test_a_marked_coordinator_is_an_unidentified_agent_of_its_role(self):
        env = {'PM_KIT_ROLE': 'coordinator'}
        write = self.event('Write', {'file_path': os.path.join(self.w.wt, 'a.py'), 'content': 'x'})
        for payload in (self.patch('a.py'), self.event('Bash', {'command': 'git status'}), write):
            parsed = ADAPTER.parse('PreToolUse', payload)
            for action in parsed if isinstance(parsed, tuple) else (parsed,):
                with self.subTest(tool=payload['tool_name'], reading=action.reading):
                    judged = hookrun.unidentified(ADAPTER, action, env)
                    self.assertEqual((judged.agent, judged.agent_role), ('unidentified', 'coordinator'))
        owners = hookrun.unidentified(ADAPTER, ADAPTER.parse('PreToolUse', write), {})
        self.assertEqual((owners.agent, owners.agent_role), (None, None), "the owner's unmarked session")

    def test_the_owners_unmarked_session_is_unchanged(self):
        for path in (os.path.join(self.w.main, 'src.py'), os.path.join(self.w.plain, 'x.py')):
            self.allowed(self.event('Write', {'file_path': path, 'content': 'x'}), role=None)


class NoEditModes(Base):
    """A marked read, test or lander session does not edit its own checkout, whatever the
    repository's role-policy switch (the source's guard_adapter held them so); its role file's
    `writes` (the consultant's notes file) stay open."""

    def setUp(self):
        self.w = W.World(kit=kit({}, on=None))
        self.addCleanup(self.w.cleanup)

    def test_test_read_and_lander_roles_do_not_edit_their_checkout(self):
        for role in ('test-runner', 'analyst', 'lander', 'consultant'):
            with self.subTest(role=role):
                self.denied(self.event('Write', {'file_path': os.path.join(self.w.wt, 'a.py'), 'content': 'x'}),
                            'host-role-edit', role=role)
                self.denied(self.patch('b.py'), 'host-role-edit', role=role)

    def test_write_roles_the_writes_list_and_temp_stay_open(self):
        self.allowed(self.event('Write', {'file_path': os.path.join(self.w.wt, 'a.py'), 'content': 'x'}), role='worker')
        # the consultant's notes file is in agent temp (no role file names a `writes` path now)
        notes = os.path.join(self.w.temp, 'repo-consultant', 'notes.md')
        self.allowed(self.event('Write', {'file_path': notes, 'content': 'x'}), role='consultant')
        self.allowed(self.event('Write', {'file_path': os.path.join(self.w.temp, 'a.py'), 'content': 'x'}),
                     role='test-runner')


class NoShell(Base):
    """Codex's PreToolUse payload drops the shell (T-719, hosts/codex/README.md "Not verified"): the
    call is read in each shell it may run in (events.readings; Windows here: PowerShell, bash, cmd.exe's
    first line) and any reading's deny refuses it, saying which reading and its Instead hint."""
    T719 = "Get-Content -Raw -LiteralPath '%s'"
    # What a coordinator runs every day, read in all three shells with no deny and no warning: the
    # bash and cmd.exe readings' parser noise (unreadable, unplaced) gives no result.
    ORDINARY = ('git status', 'git log --oneline -5 2>$null', 'Get-ChildItem -Name | Select-Object -First 5',
                "$env:X = '1'; git status", 'if ($?) { git status }',
                "Get-Content -Encoding utf8 -LiteralPath 'README.md' | Select-Object -First 3",
                'Write-Output "a`nb"', 'Write-Output "col1`tcol2"; git status', 'git log `\n  --oneline -3',
                'Write-Output "a & b | c < d > e"', "git log --oneline --grep 'fix | refactor' -5",
                "Select-String -Path README.md -Pattern 'a|b' | Select-Object -First 2",
                'git status > $null', 'git fetch *> $null', 'git status 2>&1 | Select-Object -First 3',
                "$ErrorActionPreference = 'Stop'\ngit status", 'Write-Output "x > y & z"')
    BASH_HINT = 'if this is PowerShell, pipe the here-string into its cmdlet or use apply_patch'
    CMD_HINT = 'put & | < > inside double quotes'
    HEREDOC_HINT = 'use a PowerShell here-string piped into its cmdlet, or apply_patch'

    def setUp(self):
        super().setUp()
        self.windows()

    def windows(self, dialect='powershell'):
        patcher = mock.patch('hosts.codex.adapter.events.default_dialect', lambda: dialect)
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, text, where='main'):
        text = text.replace('{T}', self.w.temp.replace('\\', '/'))
        return self.event('Bash', {'command': text}, cwd=getattr(self.w, where))

    def test_the_t719_call_runs_for_a_coordinator_on_main(self):
        path = os.path.join(self.w.main, 'hosts', 'codex', 'kit-coordinator.toml').replace('\\', '/')
        for where in ('main', 'wt'):
            with self.subTest(where=where):
                self.assertEqual(self.judge(self.call(self.T719 % path, where), role='coordinator'), Decision('allow'))

    def test_ordinary_calls_run_with_no_warning(self):
        for where in ('main', 'wt'):
            for text in self.ORDINARY:
                with self.subTest(where=where, text=text):
                    self.assertEqual(self.judge(self.call(text, where), role='coordinator'), Decision('allow'))

    def read_as(self, text, rule, reading, hint, role='coordinator'):
        d = self.denied(self.call(text), rule, role=role)
        self.assertTrue(d.reason.startswith('Read as %s, one shell this call may run in' % reading), d.reason)
        self.assertIn('; %s: ' % hint, d.reason)
        self.assertIn('role=subagent' if role else 'role=', d.reason)
        return d

    def test_r1_a_powershell_here_string_assigned_is_refused_by_its_bash_reading(self):
        self.read_as("$t = @'\nline one\ngit checkout -b x\n'@\n$t | Set-Content -Encoding utf8 {T}/x.txt",
                     'git-checkout', 'bash', self.BASH_HINT)
        self.read_as('$t = @"\nsome text\ngit push origin main\n"@\nWrite-Output $t', 'git-push-main', 'bash',
                     self.BASH_HINT)
        # the Instead form: the here-string piped straight into its cmdlet
        for text in ("@'\nline one\ngit checkout -b x\n'@ | Set-Content -Encoding utf8 {T}/x.txt",
                     '@"\nsome text\ngit push origin main\n"@ | Write-Output'):
            with self.subTest(text=text):
                self.assertEqual(self.judge(self.call(text), role='coordinator'), Decision('allow'))

    def test_r2_operators_in_single_quotes_are_refused_by_the_cmd_reading(self):
        self.read_as("Write-Output 'a & b | c < d > e'", 'main-checkout', 'cmd.exe', self.CMD_HINT)
        self.read_as("python tools/doc_index.py --find 'x > y & z'", 'main-checkout', 'cmd.exe', self.CMD_HINT)
        for text in ('Write-Output "a & b | c < d > e"', 'python tools/doc_index.py --find "x > y"'):
            with self.subTest(text=text):
                self.assertEqual(self.judge(self.call(text), role='coordinator').verdict, 'allow')

    def test_r3_a_git_bash_heredoc_is_refused_by_its_powershell_reading(self):
        self.read_as("cat <<'EOF' > {T}/m.txt\nline\ngit checkout -b y\nEOF", 'git-checkout', 'PowerShell',
                     self.HEREDOC_HINT)
        self.allowed(self.call("@'\nline\ngit checkout -b y\n'@ | Set-Content -Encoding utf8 {T}/m.txt"),
                     role='coordinator')

    def test_text_one_shell_hides_from_another_is_refused_marked_or_not(self):
        for text in ('echo # & git reset --hard',       # cmd.exe runs it
                     'echo x; git reset --hard',        # PowerShell and bash run it
                     'echo x\ngit reset --hard'):
            for role in ('coordinator', 'worker', None):
                with self.subTest(text=text, role=role):
                    self.denied(self.call(text), 'git-reset-hard', role=role)
        self.denied(self.call("git commit -F - <<'EOF'\nmsg\nEOF"), 'git-main-history', role='coordinator')
        for text in ('echo # & git reset --hard', 'echo x; git reset --hard'):
            with self.subTest(text=text, where='wt'):
                self.allowed(self.call(text, 'wt'))

    def test_on_linux_bash_is_read_first_and_powershell_second(self):
        self.windows('bash')
        self.assertEqual([a.reading for a in ADAPTER.parse('PreToolUse', self.call('pwd'))], ['bash', 'PowerShell'])
        self.allowed(self.call('git status'), role='coordinator')
        d = self.denied(self.call("$t = @'\ngit checkout -b x\n'@"), 'git-checkout', role='coordinator')
        self.assertFalse(d.reason.startswith('Read as'), 'the host default reading needs no prefix: ' + d.reason)
        # bash is the host's shell here: the hint leads with apply_patch
        self.read_as("cat <<'EOF'\ngit checkout -b y\nEOF", 'git-checkout', 'PowerShell',
                     'use apply_patch, or on Windows a PowerShell here-string piped into its cmdlet')
        for role in ('coordinator', 'worker', None):
            with self.subTest(role=role):
                self.denied(self.call('echo x; git reset --hard'), 'git-reset-hard', role=role)
        self.allowed(self.call('echo x; git reset --hard', 'wt'))

    def test_parser_noise_from_a_later_reading_gives_no_result_even_set_to_deny(self):
        self.w.user_config({'guard_rules': {'unreadable': 'deny', 'unplaced': 'deny'}})
        for text in ("$env:X = '1'; git status", 'if ($?) { git status }', 'Write-Output "a`nb"'):
            with self.subTest(text=text):
                self.assertEqual(self.judge(self.call(text, 'wt'), role='coordinator'), Decision('allow'))
        # the first reading's own noise stands: PowerShell cannot read it
        d = self.judge(self.call('Get-Item @(', 'wt'), role='coordinator')
        self.assertEqual((d.verdict, d.rule), ('deny', 'unreadable'), d.reason)
        self.assertFalse(d.reason.startswith('Read as'), d.reason)

    def test_another_rules_warning_from_a_later_reading_is_kept_and_says_its_reading(self):
        self.w.user_config({'guard_rules': {'git-push-main': 'warn'}})
        d = self.judge(self.call('echo # & git push origin main'), role='coordinator')
        self.assertEqual(d.verdict, 'allow', d.reason)
        self.assertIn('Read as cmd.exe, one shell this call may run in', d.reason)
        self.assertIn('rule=git-push-main', d.reason)


class PayloadShapes(Base):
    """A call the guard cannot fully judge (a named cmd.exe or unreadable shell, a TTY, input fed to
    a running process) is refused by Codex's policy in a marked session, with the policy's reason; the
    owner's unmarked session is judged in its dialect or allowed, never refused for its shape. A call
    that names no shell is judged in each reading (NoShell), not refused for it."""
    SHAPES = (('exec_command', {'cmd': 'git status', 'shell': 'C:/Windows/System32/cmd.exe'}),
              ('exec_command', {'cmd': 'python', 'shell': 'bash', 'tty': True}),
              ('exec_command', {'cmd': 'cat', 'shell': 'bash', 'stdin': 'y'}),
              ('write_stdin', {'session_id': 1, 'chars': 'y\n'}),
              ('shell', {'command': ['bash', '-lc', 'ls']}))

    def raw(self, tool, data):
        return {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': data, 'cwd': self.w.wt}

    def test_the_owner_is_never_refused_for_a_shape(self):
        for tool, data in self.SHAPES:
            with self.subTest(tool=tool, data=data):
                self.allowed(self.raw(tool, data), role=None)

    def test_a_marked_session_is_refused_by_policy(self):
        for tool, data in self.SHAPES[:-1]:
            with self.subTest(tool=tool, data=data):
                d = self.denied(self.raw(tool, data), 'host-shell')
                self.assertNotIn('guard failed', d.reason)
        self.allowed(self.raw('shell', {'command': ['bash', '-lc', 'ls']}))
        for tool, data in (('Bash', {'command': 'git status'}), ('exec_command', {'cmd': 'git status'})):
            with self.subTest(tool=tool, shell=None):
                self.allowed(self.raw(tool, data))

    def test_the_owner_is_still_judged_in_every_reading(self):
        self.denied(self.raw('Bash', {'command': 'Get-ChildItem $env:USERPROFILE -Recurse'}), 'root-search', role=None)

    # cmd.exe text the guard must still see a reset --hard in. PowerShell would read the first three
    # as a comment after `#` or `<#`; the guard reads the text as cmd.exe does.
    CMD_RESETS = (
        'echo # & git reset --hard', 'echo #&git reset --hard', 'echo <# & git reset --hard & echo #>',
        'git reset --hard & echo x', 'echo x & git reset --hard', 'echo x&&git reset --hard', 'echo x|git reset --hard',
        'g^it reset --hard', 'git reset ^--hard', '"git" reset --hard', 'git reset "--hard"', 'rem x & git reset --hard',
        "echo ' & git reset --hard & echo '", 'echo $x & git reset --hard', 'echo { & git reset --hard & echo }',
        'echo `" & git reset --hard', 'echo --% & git reset --hard', 'echo "x" & git reset --hard',
        'echo ^" & git reset --hard', 'echo "a & git reset --hard', 'echo @( & git reset --hard',
        '%COMSPEC% /c git reset --hard', 'echo ; & git reset --hard',
        '(git reset --hard)', 'git reset --hard 2>nul', 'cmd /c git reset --hard', 'echo `& git reset --hard',
        'echo ( & git reset --hard', 'echo $(x) & git reset --hard', 'echo x , & git reset --hard',
        "echo ' & git reset --hard", "echo \u2019 & git reset --hard", "echo '' & git reset --hard",
    )
    # Text cmd.exe runs no reset from (`;` is no separator to it), and two the shared guard does not
    # model in cmd.exe's dialect on any host (a caret joining words, a command named by %VAR%):
    # allowed, as the default host's `cmd /c` allows them.
    CMD_PASSES = ('echo x; git reset --hard', 'git^ reset --hard', 'set G=git& call %G% reset --hard')

    def test_the_owners_cmd_exe_call_is_judged_as_cmd_c(self):
        for command, rule in (('git reset --hard', 'git-reset-hard'), ('git push --force origin main', 'git-push-main'),
                              ('git commit -am x', 'git-commit-all'), ('git clean -fdx', 'git-clean'),
                              ('git checkout -- .', 'git-checkout'),
                              ("echo '' & git push --force origin main", 'git-push-main')):
            with self.subTest(command=command):
                payload = self.event('exec_command', {'cmd': command, 'shell': 'C:/Windows/System32/cmd.exe'},
                                     cwd=self.w.main)
                self.denied(payload, rule, role=None)
        for command in self.CMD_RESETS:
            with self.subTest(command=command):
                self.denied(self.event('exec_command', {'cmd': command, 'shell': 'cmd.exe'}, cwd=self.w.main),
                            'git-reset-hard', role=None)
        for command in self.CMD_PASSES:
            with self.subTest(command=command):
                self.allowed(self.event('exec_command', {'cmd': command, 'shell': 'cmd.exe'}, cwd=self.w.main),
                             role=None)
        a = ADAPTER.parse('PreToolUse', self.raw('exec_command', {'cmd': "dir 'x'", 'shell': 'cmd.exe'}))
        self.assertEqual((a.shell, a.command), ('powershell', "cmd /c 'dir ''x'''"))

    def test_a_legacy_argv_and_an_input_patch_parse(self):
        a = ADAPTER.parse('PreToolUse', self.raw('shell', {'command': ['bash', '-lc', 'ls -la']}))
        self.assertEqual((a.command, a.shell), ('ls -la', 'bash'))
        got = ADAPTER.parse('PreToolUse', self.raw('apply_patch', {'input': '*** Begin Patch\n*** Add File: a\n+x\n*** End Patch'}))
        self.assertEqual([x.path for x in got], ['a'])


class Patches(Base):
    def test_a_patch_in_the_own_worktree_is_allowed_and_writes_nothing(self):
        self.allowed(self.patch('worker.py'))
        self.assertFalse(os.path.exists(os.path.join(self.w.wt, 'worker.py')))

    def test_a_patch_is_denied_when_any_target_is(self):
        self.allowed(self.patch('a.py'), role='coordinator')
        d = self.denied(self.patch('a.py', os.path.join(self.w.plain, 'other.py')), 'write-jail', role='coordinator')
        self.assertIn('other.py', d.reason)

    def test_a_rename_destination_is_judged(self):
        dest = os.path.join(self.w.plain, 'stolen.py')
        patch = '*** Begin Patch\n*** Update File: worker.py\n*** Move to: %s\n@@\n-a\n+b\n*** End Patch' % dest
        self.denied(self.event('apply_patch', {'command': patch}), 'write-jail', role='coordinator')

    def test_read_test_and_lander_roles_do_not_patch_their_checkout(self):
        for role in ('analyst', 'test-runner', 'lander'):
            with self.subTest(role=role):
                self.denied(self.patch('worker.py'), 'host-role-edit', role=role)

    def test_host_configuration_is_read_only_to_a_reader(self):
        for path in ('AGENTS.md', '.codex/config.toml', '.codex/agents/worker.toml'):
            with self.subTest(path=path):
                self.assertEqual(self.judge(self.patch(path), role='analyst').verdict, 'deny')

    def test_a_malformed_patch_fails_closed(self):
        with self.assertRaises(ValueError):
            ADAPTER.parse('PreToolUse', self.event('apply_patch', {'command': 'bad'}))


class Shell(Base):
    def test_shared_rules_judge_every_session(self):
        for role in ('worker', None):
            with self.subTest(role=role):
                self.denied(self.event('Bash', {'command': 'find $USERPROFILE -name x', 'shell': 'bash.exe'}),
                            'root-search', role=role)
                # heavy is a warning by default (kitlib.guard.modes): the call runs, with the warning
                d = self.judge(self.event('Bash', {'command': 'godot --headless'}), role=role)
                self.assertEqual(d.verdict, 'allow', d.reason)
                self.assertIn('rule=heavy', d.reason)

    def test_a_held_lock_allows_a_heavy_run(self):
        self.w.held = True
        self.assertEqual(self.judge(self.event('Bash', {'command': 'godot --headless'})), Decision('allow'))

    def test_shell_patch_transport_is_refused_in_a_marked_session(self):
        cmd = "apply_patch <<'EOF'\n*** Begin Patch\n*** Delete File: AGENTS.md\n*** End Patch\nEOF"
        self.denied(self.event('Bash', {'command': cmd, 'shell': 'bash.exe'}), 'host-shell-patch')
        self.denied(self.event('Bash', {'command': 'apply_patch.exe x'}), 'host-shell-patch')
        self.assertNotEqual(self.judge(self.event('Bash', {'command': cmd, 'shell': 'bash.exe'}), role=None).rule,
                            'host-shell-patch', 'the owner\'s own session is held by the shared rules only')

    def test_interactive_interpreters_are_refused(self):
        for command in ('powershell.exe', 'python.exe -i', 'python.exe -', 'bash.exe -l', 'pwsh.exe -NoLogo',
                        'powershell -noe -c 1', 'bash -c bash', 'cmd /c cmd'):
            with self.subTest(command=command):
                self.denied(self.event('Bash', {'command': command}), 'role-shell')
        self.allowed(self.event('Bash', {'command': "powershell -NoProfile -c 'Get-Location'"}))

    def test_a_workdir_outside_the_checkout_is_refused(self):
        self.denied(self.event('Bash', {'command': 'Get-Location', 'workdir': self.w.data}), 'role-workdir')
        self.denied(self.event('Bash', {'command': 'Get-Location', 'workdir': 'Q:\\outside'}), 'role-workdir')
        self.allowed(self.event('Bash', {'command': 'Get-Location', 'workdir': os.path.join(self.w.wt, 'sub')}))


class Tools(Base):
    def test_unknown_tools_are_refused_only_in_a_marked_session(self):
        for tool in ('spawn_agent', 'send_message', 'unknown_writer'):
            with self.subTest(tool=tool):
                self.denied(self.event(tool, {}), 'host-tool')
                self.allowed(self.event(tool, {}), role=None)
        for tool in ('Read', 'update_plan', 'request_user_input', 'view_image'):
            self.allowed(self.event(tool, {}))

    def test_mcp_is_the_locks_read_tools_in_a_marked_session(self):
        self.allowed(self.event('mcp__machine-lock__lock_snapshot', {}))
        self.denied(self.event('mcp__other__do_things', {}), 'host-tool')
        self.denied(self.event('mcp__github__lock_snapshot', {}), 'host-tool')   # another server's same name
        self.allowed(self.event('mcp__other__do_things', {}), role=None)

    def test_mcp_is_also_the_kit_servers_read_tools_in_a_marked_session(self):
        from kitlib.kitmcp import read
        for tool in read.TOOLS:
            self.allowed(self.event('mcp__kit__' + tool, {'checkout': 'C:/r'}))
        self.denied(self.event('mcp__kit__lock_snapshot', {}), 'host-tool')     # not a kit read tool
        self.denied(self.event('mcp__kit-land__land_queue', {}), 'host-tool')   # a write server's
        self.denied(self.event('mcp__github__doc_find', {}), 'host-tool')       # another server's same name

    # The kit-records tests judge with Codex's profile, as hookrun hands it, so kit-mcp-grant reads
    # Codex's tool names and an unmarked chat is never the owner's, as on Codex.
    def widen(self):
        return self.event('mcp__kit-records__backlog_set', {'checkout': self.w.wt, 'id': 'EX-1', 'add_scope': ['a.py']})

    def test_kit_records_is_open_to_a_marked_role_whose_role_file_lists_it(self):
        # a coordinator widens a record's scope with no hub to-do
        for role in ('worker', 'senior-worker', 'docs-writer', 'coordinator', 'deep-worker'):
            with self.subTest(role=role):
                d = self.judge(self.widen(), role, profile=ADAPTER.profile)
                self.assertEqual(d.verdict, 'allow', d.reason)

    def test_the_kit_write_servers_are_refused_past_a_marked_roles_capabilities(self):
        for role, payload in (('analyst', self.widen()), ('test-runner', self.widen()), ('helper', self.widen()),
                              ('worker', self.event('mcp__kit-records__no_such_tool', {})),
                              ('coordinator', self.event('mcp__kit-coord__worktree_new', {'checkout': self.w.main}))):
            with self.subTest(role=role, tool=payload['tool_name']):
                d = self.judge(payload, role, profile=ADAPTER.profile)
                self.assertEqual((d.verdict, d.rule), ('deny', 'host-tool'), d.reason)

    def test_kit_git_acts_on_a_builders_linked_worktree_only(self):
        """kit-git on Codex (docs/mcp-port.md F8): a builder's commit on its own linked worktree is
        allowed; the main checkout is refused by the grant's checkout arm, a role without
        mcp-kit-git by the screen."""
        commit = lambda checkout: self.event('mcp__kit-git__commit', {'checkout': checkout, 'subject': 's',
                                                                      'paths': ['a.py']})
        for role in ('worker', 'senior-worker', 'deep-worker'):
            with self.subTest(role=role):
                d = self.judge(commit(self.w.wt), role, profile=ADAPTER.profile)
                self.assertEqual(d.verdict, 'allow', d.reason)
                d = self.judge(commit(self.w.main), role, profile=ADAPTER.profile)
                self.assertEqual((d.verdict, d.rule), ('deny', 'kit-mcp-grant'), d.reason)
        for role in ('analyst', 'coordinator', 'docs-writer'):
            with self.subTest(role=role):
                d = self.judge(commit(self.w.wt), role, profile=ADAPTER.profile)
                self.assertEqual((d.verdict, d.rule), ('deny', 'host-tool'), d.reason)

    def test_an_unmarked_chat_gets_the_kit_read_server_only(self):
        read = self.judge(self.event('mcp__kit__backlog_show', {'checkout': self.w.wt, 'id': 'EX-1'}), None,
                          profile=ADAPTER.profile)
        self.assertEqual(read.verdict, 'allow', read.reason)
        d = self.judge(self.widen(), None, profile=ADAPTER.profile)
        self.assertEqual((d.verdict, d.rule), ('deny', 'kit-mcp-grant'), d.reason)

    def test_a_lock_owner_tool_is_refused_to_a_marked_session(self):
        d = self.judge(self.event('mcp__machine-lock__lock_hold_create', {'spec': {}}))
        self.assertEqual(d.verdict, 'deny', d.reason)


class Hook(Base):
    """The verdict as the hook writes it (hookrun.run with the Codex adapter's render)."""

    def run_hook(self, payload, decide_with):
        import io
        import json
        out = io.StringIO()
        with mock.patch('kitlib.guard.decide', decide_with):
            code = hookrun.run(ADAPTER, 'PreToolUse', io.StringIO(json.dumps(payload)), out, environ={},
                                entry='C:/kit/run.py')
        return code, json.loads(out.getvalue())['hookSpecificOutput'] if out.getvalue() else None

    def test_an_ask_is_written_as_a_deny(self):
        code, out = self.run_hook(self.patch('worker.py'), lambda *a, **k: Decision('ask', 'review', 'PM review needed'))
        self.assertEqual((code, out['permissionDecision'], out['permissionDecisionReason']), (0, 'deny', 'PM review needed'))

    def test_a_guard_failure_is_an_explicit_deny(self):
        def boom(*a, **k):
            raise RuntimeError('broken')
        code, out = self.run_hook(self.patch('worker.py'), boom)
        self.assertEqual((code, out['permissionDecision']), (0, 'deny'))
        self.assertIn('RuntimeError: broken', out['permissionDecisionReason'])


class LaterReadings(Base):
    """A reading after the first holds only the parser-noise rules off (hookrun.NOISE): a match on
    an unreadable line (unreadable-match, which takes unreadable's mode) still refuses there, and
    the checks after the noise still run, whatever mode the owner sets unreadable to. NoShell's
    helpers, borrowed so that NoShell's tests do not run twice."""
    windows, call, read_as, CMD_HINT = NoShell.windows, NoShell.call, NoShell.read_as, NoShell.CMD_HINT
    MERGE = "Write-Output 'a\" & git merge kit/wt'"        # cmd.exe runs the merge

    def setUp(self):
        super().setUp()
        self.windows()

    def test_a_match_on_a_later_readings_unreadable_line_takes_unreadables_mode(self):
        d = self.judge(self.call(self.MERGE), role=None)
        self.assertEqual(d.verdict, 'allow', d.reason)
        self.assertIn('Read as cmd.exe, one shell this call may run in', d.reason)
        self.assertIn('rule=unreadable-match role=', d.reason)
        self.w.user_config({'guard_rules': {'unreadable': 'deny'}})
        self.read_as(self.MERGE, 'unreadable-match', 'cmd.exe', self.CMD_HINT, role=None)

    def test_ordinary_calls_on_main_pass_every_reading_with_unreadable_set_to_deny(self):
        self.w.user_config({'guard_rules': {'unreadable': 'deny'}})
        for text in NoShell.ORDINARY:
            with self.subTest(text=text):
                self.assertEqual(self.judge(self.call(text), role='coordinator'), Decision('allow'))

    def test_the_checks_after_a_later_readings_noise_still_run_set_to_deny(self):
        common = os.path.join(self.w.main, '.git')
        os.makedirs(common, exist_ok=True)
        pmdata.write(common, 'pmdata', 'private', 'a' * 40)
        text = "Write-Output 'a\" & python -i'"     # cmd.exe runs a program in a PM data repository
        for config in ({}, {'guard_rules': {'unreadable': 'deny', 'unplaced': 'deny'}}):
            with self.subTest(config=config):
                self.w.user_config(config)
                self.read_as(text, 'unreadable-kept', 'cmd.exe', self.CMD_HINT)


if __name__ == '__main__':
    unittest.main()
