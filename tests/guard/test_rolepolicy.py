"""kitlib.guard.rolepolicy over neutral Actions, so every host gets the same answers (docs/guard-jail-roles.md
"Role policy"). The Codex-only parts are not here: apply_patch, the native-hook identity and
the role binding are its adapter's.

The World's main checkout turns the policy on (guard.role_policy) and names a mode for some roles;
a role with none is judged by the shared rules alone, exactly as before. The World's kit folder
(Ctx.kit) holds no role files unless a test writes some (RoleFiles)."""
import os
import re
import unittest

from kitlib import content as kcontent
from kitlib import kitroot
from kitlib.guard import context, decide, rolepolicy
from kitlib.host import Action
from tests.platforms import WINDOWS, windows_only

from . import claudehost as CH
from . import world as W

MODES = {'senior-worker': 'write', 'reviewer': 'read', 'test-runner': 'test', 'lander': 'lander',
         'pm': 'controller', 'coordinator': 'read'}
LOCK = 'python tools/machine_lock.py'


def kit(modes=MODES, on=True):
    out = {'repo': {'name': 'demo', 'push_block': True},
           'roles': {name: {'mode': m, 'why': 'test'} for name, m in modes.items()}}
    if on is not None:
        out['guard'] = {'role_policy': on}
    return out


def role_file(name, mode=None):
    return ('---\nname: %s\ndescription: A test role.\ntier: light\nsandbox: workspace-write\n%s'
            'capabilities: all\n---\nbody\n' % (name, 'mode: %s\n' % mode if mode else '')).encode()


def write_roles(kit_dir, modes):
    folder = os.path.join(kit_dir, 'content', 'roles')
    os.makedirs(folder, exist_ok=True)
    for name, m in modes.items():
        with open(os.path.join(folder, name + '.md'), 'wb') as f:
            f.write(role_file(name, m))


def kit_tree(root):
    """Make `root` look like a kit checkout to kitlib.content.oncommit.is_kit (content/roles/ and
    tools/render_content.py), with the kit's record, ledger and commit tools beside it."""
    os.makedirs(os.path.join(root, 'content', 'roles'), exist_ok=True)
    os.makedirs(os.path.join(root, 'tools'), exist_ok=True)
    for name in ('render_content.py', 'backlog.py', 'commit.py', 'ledger.py'):
        with open(os.path.join(root, 'tools', name), 'w', encoding='utf-8') as f:
            f.write('')


class Base(unittest.TestCase):
    modes = MODES

    def setUp(self):
        self.w = W.World(kit=kit(self.modes))
        self.addCleanup(self.w.cleanup)

    def edit(self, path, role='senior-worker', cwd=None):
        return Action('edit', tool='Write', path=path, cwd=cwd or self.w.wt, agent='a1' if role else None,
                      agent_role=role, retarget='Write(file_path="{path}")')

    def shell(self, command, role='senior-worker', shell='powershell', workdir=None, cwd=None):
        return Action('shell', tool='Shell', command=command, cwd=cwd or self.w.wt, shell=shell,
                      agent='a1' if role else None, agent_role=role, workdir=workdir)

    def decide(self, action, **kw):
        return decide(action, self.w.ctx(**kw))

    def denied(self, action, rule, **kw):
        d = self.decide(action, **kw)
        self.assertEqual((d.verdict, d.rule), ('deny', rule), d.reason)
        self.assertIn('Instead: ', d.reason)
        self.assertTrue(d.reason.endswith('[kit guard: rule=%s role=%s]' % (rule, 'subagent' if action.agent else 'main')))
        return d

    def allowed(self, action, **kw):
        d = self.decide(action, **kw)
        self.assertEqual(d.verdict, 'allow', d.reason)


class Off(Base):
    modes = {}

    def test_no_mode_is_the_shared_rules_alone(self):
        ctx = self.w.ctx()
        for a in (self.edit(os.path.join(self.w.wt, 'CLAUDE.md'), 'reviewer'),
                  self.shell('python -i', 'reviewer'), self.shell(LOCK + ' hold whole', 'reviewer'),
                  self.shell('Get-Location', workdir=self.w.plain)):
            with self.subTest(a):
                self.assertEqual(rolepolicy.screen(a, ctx), (None, ctx))
        self.allowed(self.edit(os.path.join(self.w.wt, 'CLAUDE.md'), 'reviewer'))

    def test_the_owners_own_session_reads_no_config(self):
        w = W.World(kit=kit({'main': 'read'}))
        self.addCleanup(w.cleanup)

        def load(*a, **k):
            raise AssertionError('the policy read a .kit.json for the owner')
        a = Action('edit', tool='Write', path=os.path.join(w.wt, 'a.py'), cwd=w.wt)
        self.assertEqual(rolepolicy.mode(a, w.ctx(environ={}, load=load)), (None, None))
        # a marked main session with no named mark is `main`, and `main` can be given a mode
        self.assertEqual(rolepolicy.mode(a, w.ctx(environ={context.ROLE_ENV: 'plain'})), ('main', 'read'))

    def test_an_unmarked_codex_chat_is_not_the_owner_and_is_held(self):
        """A Codex chat is never the owner (docs/guard-fallback.md "Session mark"; rules.is_owner_session):
        its unmarked main chat is `main`, held to the mode `main` is given, as a marked one is."""
        from hosts.codex.adapter import ADAPTER as CODEX
        w = W.World(kit=kit({'main': 'read'}))
        self.addCleanup(w.cleanup)
        a = Action('edit', tool='Write', path=os.path.join(w.wt, 'a.py'), cwd=w.wt)
        ctx = w.ctx(environ={}, profile=CODEX.profile)
        self.assertEqual(rolepolicy.mode(a, ctx), ('main', 'read'))
        d = decide(a, ctx)
        self.assertEqual((d.verdict, d.rule), ('deny', 'role-edit'), d.reason)

    def test_only_edits_and_shell_calls_are_read(self):
        w = W.World(kit=kit())
        self.addCleanup(w.cleanup)
        ctx = w.ctx()
        for kind in ('mcp', 'other', 'session_start'):
            self.assertEqual(rolepolicy.mode(Action(kind, cwd=w.wt, agent='a', agent_role='reviewer'), ctx),
                             (None, None))


class Edits(Base):
    def test_read_test_and_lander_roles_do_not_edit_their_checkout(self):
        for role in ('reviewer', 'test-runner', 'lander'):
            with self.subTest(role):
                d = self.denied(self.edit(os.path.join(self.w.wt, 'worker.py'), role), 'role-edit')
                self.assertIn('the %s role (mode %s)' % (role, MODES[role]), d.reason)
                self.denied(self.edit('worker.py', role), 'role-edit')        # relative to the checkout

    def test_they_edit_temp_and_scratch(self):
        """A scratch script or notes file outside the checkout: the write jail's, as for any session."""
        for role in ('reviewer', 'test-runner', 'lander'):
            with self.subTest(role):
                self.allowed(self.edit(os.path.join(self.w.temp, 'scratch', 'check.py'), role))
                self.denied(self.edit(os.path.join(self.w.plain, 'x.py'), role), 'write-jail')

    def test_a_write_role_edits_its_worktree(self):
        self.allowed(self.edit(os.path.join(self.w.wt, 'worker.py')))

    def test_a_controller_gains_no_main_checkout_edit(self):
        self.denied(self.edit(os.path.join(self.w.main, 'a.py'), 'pm'), 'main-checkout')

    def test_an_unnamed_role_is_not_held(self):
        self.allowed(self.edit(os.path.join(self.w.wt, 'CLAUDE.md'), 'worker'))

    def test_a_marked_main_session_is_held_by_its_mark(self):
        a = self.edit(os.path.join(self.w.wt, 'worker.py'), role=None)
        self.denied(a, 'role-edit', environ={context.ROLE_ENV: 'coordinator'})
        self.allowed(a, environ={})                      # the owner's own: no role, no mode

    def test_a_role_refusal_wins_over_the_unread_ledger_ask(self):
        # a blank ledger key: the shared rules ask (rules.ledger_unread); the role policy still judges
        self.w.user_config({'ledger_path': ''})
        a = self.edit(os.path.join(self.w.wt, 'worker.py'), role=None)
        self.assertTrue(self.w.ctx(environ={context.ROLE_ENV: 'coordinator'}).user().get('ledger_unread'))
        self.denied(a, 'role-edit', environ={context.ROLE_ENV: 'coordinator'})
        d = self.decide(a, environ={})                   # the owner's own: no mode, the ask stands
        self.assertEqual((d.verdict, d.rule), ('ask', 'ledger'), d.reason)


class OwnerPaths(Base):
    def test_a_shell_write_to_one_is_read_only_for_read_test_and_lander(self):
        for rel in ('CLAUDE.md', '.claude/settings.json', '.claude/agents/x.md'):
            for role in ('reviewer', 'test-runner', 'lander'):
                with self.subTest(rel=rel, role=role):
                    self.denied(self.shell("Set-Content -LiteralPath %s -Value 'changed'" % rel, role), 'write-jail')
        self.allowed(self.shell("Set-Content -LiteralPath a.txt -Value 'changed'", 'lander'))

    def test_write_and_controller_roles_stay_under_the_owner_approval_rules(self):
        """No extra root: an owner-approved edit of CLAUDE.md or .claude/ by an agent stays possible
        (pre-push checks the approval)."""
        for role in ('senior-worker', 'pm'):
            for rel in ('CLAUDE.md', os.path.join('.claude', 'agent-profile.md')):
                with self.subTest(role=role, rel=rel):
                    a = self.edit(os.path.join(self.w.wt, rel), role)
                    self.allowed(a)
                    ctx = self.w.ctx()
                    self.assertIs(rolepolicy.context(a, ctx), ctx)

    def test_the_real_config_is_not_changed(self):
        ctx = self.w.ctx()
        before = ctx.config(self.w.wt).section('guard')
        decide(self.shell('Set-Content -LiteralPath CLAUDE.md -Value x', 'lander'), ctx)
        self.assertEqual(ctx.config(self.w.wt).section('guard'), before)

    def test_the_worktrees_folder_stays_open_in_a_main_checkout(self):
        ctx = self.w.ctx()
        main = rolepolicy.owner_roots(ctx, self.w.main)
        self.assertIn(os.path.join(self.w.main, 'CLAUDE.md'), main)
        self.assertNotIn(os.path.join(self.w.main, '.claude'), main)
        self.assertIn(os.path.join(self.w.wt, '.claude'), rolepolicy.owner_roots(ctx, self.w.wt))


class ReadOnlyCheckout(Base):
    def test_a_read_or_test_role_writes_nothing_in_its_checkout(self):
        for role in ('reviewer', 'test-runner'):
            with self.subTest(role):
                self.denied(self.shell('Set-Content -LiteralPath a.txt -Value changed', role), 'write-jail')

    def test_temp_stays_open(self):
        self.allowed(self.shell('Set-Content -LiteralPath "%s" -Value x' % W.fwd(os.path.join(self.w.temp, 'a.txt')),
                                'reviewer'))

    def test_a_scratch_script_and_a_log_in_temp_pass(self):
        t = W.fwd(self.w.temp)
        for role in ('reviewer', 'test-runner'):
            for text in ('python "%s/check.py"' % t, 'python tools/gate.py --full > "%s/gate.log" 2>&1' % t,
                         'python tools/gate.py --full', 'git diff main...feature'):
                with self.subTest(role=role, text=text):
                    self.allowed(self.shell(text, role, shell='bash'))
            with self.subTest(role=role, text='log in the checkout'):
                self.denied(self.shell('python tools/gate.py --full > gate.log', role, shell='bash'), 'write-jail')

    def test_inline_code_runs_from_temp_not_from_the_checkout(self):
        """python -c and a script on stdin may write where they run; the jail cannot read the code,
        so it judges the folder: the checkout is refused, and the alternative names temp."""
        for text in ('python3 -c "print(1)"', "python3 - <<'EOF'\nprint(1)\nEOF"):
            with self.subTest(text):
                d = self.denied(self.shell(text, 'reviewer', shell='bash'), 'unplaced')
                self.assertIn('Run it with "%s" as the working directory' % W.fwd(self.w.temp), d.reason)
                self.allowed(self.shell(text, 'reviewer', shell='bash', cwd=self.w.temp))

    def test_inline_code_that_only_reads_is_still_refused_in_the_checkout(self):
        """The guard proves no code reads only: isolated (-I) code that only reads is refused in the
        read-only checkout like any other, and runs from temp."""
        code = "import json,sys; print(json.load(open(sys.argv[1]))['a'])"
        for text in ('python3 -I -c "%s" x.json' % code, 'python3 -c "%s" x.json' % code):
            with self.subTest(text):
                self.denied(self.shell(text, 'reviewer', shell='bash'), 'unplaced')
                self.allowed(self.shell(text, 'reviewer', shell='bash', cwd=self.w.temp))


class Workdir(Base):
    def test_a_workdir_outside_the_checkout_is_refused(self):
        d = self.denied(self.shell('Get-Location', workdir=self.w.data), 'role-workdir')
        self.assertIn('Instead: cd "%s"' % W.fwd(self.w.wt), d.reason)
        self.denied(self.shell('Get-Location', workdir=self.w.plain), 'role-workdir')

    def test_a_subfolder_is_allowed(self):
        sub = os.path.join(self.w.wt, 'sub')
        os.makedirs(sub)
        self.allowed(self.shell('Get-Location', workdir=sub))

    def test_another_drive_is_outside(self):
        self.assertFalse(rolepolicy.inside('Q:\\outside' if WINDOWS else '/nonexistent-q/outside', self.w.wt))


class ShellGap(Base):
    def test_interactive_interpreters_are_refused(self):
        for text, shell in (('powershell.exe', 'powershell'), ('python.exe -i', 'powershell'),
                            ('python.exe -', 'powershell'), ('python3.exe -q', 'powershell'),
                            ('bash.exe -l', 'bash'), ('pwsh.exe -NoLogo', 'powershell'),
                            ('bash -c bash', 'bash'), ('cmd /c cmd', 'powershell'),
                            ("powershell -c 'bash -c bash'", 'powershell'), ('cmd /k dir', 'powershell'),
                            ('python', 'bash')):
            with self.subTest(text):
                self.denied(self.shell(text, shell=shell), 'role-shell')

    def test_noexit_and_its_prefixes_are_refused(self):
        for p in ('-noe', '-NOEX', '-noexit', '-noex:$true', '/NoExit'):
            with self.subTest(p):
                self.denied(self.shell('powershell %s -c 1' % p), 'role-shell')

    def test_finite_runs_pass(self):
        for text in ("powershell -NoProfile -c 'Get-Location'", 'python -c 1', 'python x.py', 'python -m unittest',
                     'bash -c "echo hi"', 'cmd /c dir', 'python --version', 'git status'):
            with self.subTest(text):
                self.assertIsNone(rolepolicy.check(self.shell(text), self.w.ctx()), text)

    def test_a_script_on_standard_input_is_finite(self):
        for text in ("python3 - <<'EOF'\nprint(1)\nEOF", 'echo "print(1)" | python3', 'python3 < s.py',
                     "bash -s <<'EOF'\necho hi\nEOF", "python3 <<< 'print(1)'",
                     'echo x | python3 -u -'):
            with self.subTest(text):
                self.assertIsNone(rolepolicy.check(self.shell(text, shell='bash'), self.w.ctx()), text)
                self.allowed(self.shell(text, shell='bash'))

    def test_an_interpreter_left_on_the_terminal_is_still_refused(self):
        for text in ('python3 -', 'bash -s', 'echo x | python3 -i', 'echo x | python3 -; python3',
                     'echo x | bash -c bash', 'echo x | cmd /k dir'):
            with self.subTest(text):
                self.denied(self.shell(text, shell='bash'), 'role-shell')

    def test_only_the_interpreters_own_options_count(self):
        """A word after the script, the -c command or the -m module is the program's, not the
        interpreter's: `-i`, `-s` and `-` there are arguments."""
        for text, shell in (('python -m pytest -s tests/', 'bash'), ('python -m pip install -i URL foo', 'bash'),
                            ('python tools/foo.py -i input.txt', 'bash'), ('python tools/x.py --input -', 'bash'),
                            ('cat x | python script.py -i', 'bash'), ('python -s script.py', 'bash'),
                            ('bash script.sh -i', 'bash'), ('bash -c "echo hi" -', 'bash'),
                            ('pwsh -NoProfile -File x.ps1 -n 5', 'powershell'),
                            ('pwsh -EncodedCommand ZQBjAGgAbwA=', 'powershell'), ('pwsh -ec ZQBj', 'powershell'),
                            ('powershell -e ZQBj', 'powershell'), ('pwsh -nop x.ps1 -i', 'powershell'),
                            ('python -c "print(1)" -i', 'bash'), ('python -X utf8 -W ignore x.py -i', 'bash'),
                            ('python -Wignore -Bc "print(1)"', 'bash'), ('py -3 x.py -', 'bash'),
                            ('python -m pytest -s', 'powershell'), ('bash -- script.sh -i', 'bash'),
                            ('bash -o pipefail script.sh', 'bash'), ('bash -lc "ls"', 'bash'),
                            ('cmd /q /c dir /k', 'powershell'), ('python -V', 'bash'), ('python --help', 'bash'),
                            ('bash --version', 'bash')):
            with self.subTest(text):
                self.assertIsNone(rolepolicy.check(self.shell(text, shell=shell), self.w.ctx()), text)

    def test_interactive_options_of_the_interpreter_itself_are_still_refused(self):
        for text, shell in (('python', 'bash'), ('python -i', 'bash'), ('python -i script.py', 'bash'),
                            ('python -s', 'bash'), ('python -u', 'bash'), ('python -v', 'bash'),
                            ('python -X utf8', 'bash'), ('bash -i', 'bash'), ('bash -i script.sh', 'bash'),
                            ('bash -s foo', 'bash'), ('bash --', 'bash'), ('echo x | bash -i', 'bash'),
                            ('pwsh -NoExit -File x.ps1', 'powershell'), ('pwsh -noe -c 1', 'powershell'),
                            ('pwsh -NoProfile', 'powershell'), ('pwsh -Interactive', 'powershell'),
                            ('pwsh -c -', 'powershell'), ('cmd /k dir', 'powershell'), ('cmd /q', 'powershell'),
                            ('bash -c bash', 'bash'), ('bash -c "python -i"', 'bash')):
            with self.subTest(text):
                self.denied(self.shell(text, shell=shell), 'role-shell')

    def test_the_instead_names_a_finite_form(self):
        d = self.denied(self.shell('python -i'), 'role-shell')
        self.assertIn('Instead: python -c "<command>"', d.reason)


class LockVerbs(Base):
    def test_owner_and_forced_lock_commands_are_refused(self):
        # the shared owner-tool rule refuses the owner-only writes first; the policy refuses them too
        for args in ('hold whole', 'hold slots 1', 'stop id --forc', 'stop id --force', 'reserve', 'top r-1',
                     'game on', '--repo x unbook b1 --force', 'hold'):
            with self.subTest(args):
                d = rolepolicy.check(self.shell('%s %s' % (LOCK, args), 'pm'), self.w.ctx())
                self.assertEqual((d.verdict, d.rule), ('deny', 'role-lock'), args)
        self.assertEqual(self.decide(self.shell(LOCK + ' hold whole', 'pm')).rule, 'owner-tool')
        self.assertEqual(self.decide(self.shell(LOCK + ' division --set x', 'pm')).rule, 'owner-tool')
        self.assertEqual(self.decide(self.shell(LOCK + ' unbook b1 --force', 'pm')).rule, 'owner-tool')
        self.denied(self.shell(LOCK + ' stop id --forc', 'pm'), 'role-lock')

    def test_the_agent_rights_pass_for_write_controller_and_test(self):
        """docs/guard-owner.md "Lock CLI owner writes" "Still open"."""
        for role in ('senior-worker', 'pm', 'test-runner'):
            for args in ('hold agent --for 1h', 'hold list', 'hold end h-1', 'hold edit h-1 --for 2h',
                         'division', 'game', 'game show', '--repo x status'):
                with self.subTest(role=role, args=args):
                    self.assertIsNone(rolepolicy.check(self.shell('%s %s' % (LOCK, args), role), self.w.ctx()))

    def test_a_writer_runs_locked_jobs(self):
        for args in ('status', 'status --days 3', 'run --repo x --kind engine-test -- python -m unittest --force',
                     'background --repo x --kind build -- x', 'stop r-1', 'screen --wait 30m'):
            with self.subTest(args):
                self.assertIsNone(rolepolicy.check(self.shell('%s %s' % (LOCK, args)), self.w.ctx()))
        self.assertIsNone(rolepolicy.check(self.shell('%s run --kind build -- x' % LOCK, 'test-runner'), self.w.ctx()))

    def test_a_read_role_only_reads_the_lock_and_a_lander_also_runs(self):
        for args in ('status', 'screen', 'screen --wait 0'):
            with self.subTest(args):
                self.assertIsNone(rolepolicy.check(self.shell('%s %s' % (LOCK, args), 'reviewer'), self.w.ctx()))
        d = self.denied(self.shell(LOCK + ' run --kind build -- x', 'reviewer'), 'role-lock')
        self.assertIn('(status, screen; never --force)', d.reason)
        for args in ('status', 'status --days 3', 'run --kind build -- python tools/gate.py', 'screen --wait 30m'):
            with self.subTest(args):
                self.assertIsNone(rolepolicy.check(self.shell('%s %s' % (LOCK, args), 'lander'), self.w.ctx()))
        for args in ('background --kind build -- x', 'hold agent', 'stop r-1', 'run --forc -- x'):
            with self.subTest(args):
                d = self.denied(self.shell('%s %s' % (LOCK, args), 'lander'), 'role-lock')
                self.assertIn('(status, run, screen; never --force)', d.reason)

    def test_a_force_before_any_verb_is_named_without_a_leading_space(self):
        from kitlib.guard import shell as sh
        from kitlib.guard import commands_nested as cn
        parsed = cn.read(LOCK + ' --force status', sh.BASH, self.w.wt)
        self.assertEqual(rolepolicy.lock_verb(parsed, 'read')[0], '(no verb) --force')
        d = self.denied(self.shell(LOCK + ' --force status', 'reviewer'), 'role-lock')
        self.assertIn('machine_lock.py (no verb) --force is not', d.reason)

    def test_only_the_verbs_the_lock_cli_has_are_named(self):
        """tools/machine_lock.py's own parser: a verb it does not have (stats, book, unbook) is
        nobody's right."""
        import importlib.util
        spec = importlib.util.spec_from_file_location('machine_lock_cli', os.path.join(
            kitroot.root(), 'tools', 'machine_lock.py'))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        sub = next(a for a in cli.parser()._actions if a.dest == 'cmd')
        for m, table in rolepolicy.LOCK_VERBS.items():
            with self.subTest(m):
                self.assertLessEqual(set(table), set(sub.choices), m)
        for args in ('stats', 'book --kind build', 'unbook b1'):
            with self.subTest(args):
                self.denied(self.shell('%s %s' % (LOCK, args), 'senior-worker'), 'role-lock')

    def test_a_path_naming_the_lock_cli_given_to_another_tool_is_no_lock_call(self):
        """machine_lock.py as an argument of any program but python running it (backlog.py,
        commit.py, a reader, git, echo, a test of it) is a path or text, not a lock call: the policy
        reads only the file a command runs (rules.tool_run)."""
        kit_tools, pm = self.w.kit_dir.replace('\\', '/') + '/tools', self.w.data.replace('\\', '/')
        backlog = 'python %s/backlog.py -C %s --session kit ' % (kit_tools, pm)
        writes = (backlog + 'set EX-LOCK-SLOTS --scope kitlib/lock --scope tests/lock '
                             '--scope tools/machine_lock.py --scope docs/lock-api.md',
                   backlog + 'set EX-LOCK-RUN-ID --scope kitlib/lock '
                             '--scope tools/machine_lock.py --scope tests/lock/test_run.py',
                   backlog + 'add EX-LOCK-STATUS --title "status --json" '
                             '--scope tools/machine_lock.py --scope kitlib/lock/api.py')
        others = ('cat tools/machine_lock.py', 'git diff -- tools/machine_lock.py', 'rg hold tools/machine_lock.py',
                  'py -3 -X utf8 %s/commit.py -m "machine_lock.py: hold" tools/machine_lock.py' % kit_tools,
                  'git log --oneline -- tools/machine_lock.py', 'git -C x show HEAD:tools/machine_lock.py',
                  'grep -n hold tools/machine_lock.py | head -5',
                  'Get-Content tools/machine_lock.py | Select-String hold',
                  'gc tools/machine_lock.py', 'sls x tools/machine_lock.py', 'echo tools/machine_lock.py status',
                  'Select-String -Path tools/machine_lock.py -Pattern hold',
                  'grep -c lock <<< "python tools/machine_lock.py stop 42"',
                  "cat <<'EOF'\ntools/machine_lock.py status\nEOF", 'grep -n hold < tools/machine_lock.py',
                  'python tools/backlog.py set EX-LOCK --scope tools/machine_lock.py',
                  'python ./tools/commit.py -m x tools/machine_lock.py',
                  'python -m unittest tests.lock.test_machine_lock', 'python tests/lock/test_machine_lock.py',
                  'uv run python -m unittest tests.lock.test_machine_lock',
                  "Get-ChildItem env: | Where-Object { $_.Name -match 'MACHINE_LOCK|KIT|GATE' } | "
                  "Format-Table Name, Value")
        # the backlog writes are judged by backlog-role (tests/guard/test_backlog_role.py), never as
        # a lock call: a set of scope or text and an add take no TOP row, so they are the tool's own
        # check, as the session, for any subagent (owner ruling 2026-12-02; a pm subagent's TOP
        # row: test_backlog_role.Verbs.test_a_session_only_agent_type_takes_no_top_row)
        for shell in ('bash', 'powershell'):
            for role in ('pm', 'reviewer', 'lander', 'senior-worker'):
                for text in writes + others:
                    with self.subTest(shell=shell, role=role, text=text):
                        self.assertIsNone(rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx()))
            for text in writes:
                for role in ('pm', 'senior-worker'):
                    with self.subTest(shell=shell, text=text, role=role):
                        self.allowed(self.shell(text, role, shell=shell))

    def test_every_real_lock_call_is_still_read(self):
        """The lock CLI as the program, or as the script python runs, through the wrappers the
        guard unwraps."""
        lock = 'tools/machine_lock.py'
        rows = (('bash', 'python %s/tools/machine_lock.py hold --force' % self.w.kit_dir.replace('\\', '/')),
                ('bash', 'python "C:/Program Files/kit/tools/machine_lock.py" hold --force'),
                ('bash', 'py -3 %s hold --force' % lock), ('bash', 'py -3.12 %s hold --force' % lock),
                ('bash', 'pythonw %s hold --force' % lock), ('bash', 'pyw %s hold --force' % lock),
                ('bash', 'python3 -X utf8 -W ignore %s hold --force' % lock),
                ('bash', 'python --check-hash-based-pycs default %s hold --force' % lock),
                ('bash', 'python -BX dev %s hold --force' % lock),
                ('bash', 'python -- %s hold --force' % lock), ('bash', '%s hold --force' % lock),
                ('bash', 'echo x | python %s hold --force' % lock), ('bash', 'cd x; py -3 %s hold --force' % lock),
                ('bash', 'git status && python %s hold --force' % lock),
                ('bash', 'env A=1 timeout 60 python %s hold --force' % lock),
                ('bash', 'start "" /b python %s hold --force' % lock),
                ('bash', 'bash -c "python %s hold --force"' % lock), ('bash', 'cmd /c "py %s hold --force"' % lock),
                ('powershell', 'python %s hold --force' % lock), ('powershell', '& py -3 %s hold --force' % lock),
                ('powershell', 'Get-Date; python %s hold --force' % lock),
                ('powershell', 'Start-Process python -ArgumentList "%s hold --force"' % lock),
                ('powershell', 'Start-Process -FilePath py -ArgumentList "%s", "hold", "--force"' % lock),
                ('powershell', '& "C:/Program Files/Python312/python.exe" %s hold --force' % lock),
                ('powershell', 'cmd /c "python %s hold --force"' % lock),
                ('powershell', 'pwsh -Command "python %s hold --force"' % lock))
        for shell, text in rows:
            with self.subTest(shell=shell, text=text):
                self.denied(self.shell(text, 'pm', shell=shell), 'role-lock')
        for shell, text in (('bash', 'py -3 %s run --kind build -- x' % lock),
                            ('powershell', 'Start-Process python -ArgumentList "%s background -- x"' % lock)):
            with self.subTest(shell=shell, text=text):
                self.denied(self.shell(text, 'reviewer', shell=shell), 'role-lock')

    def test_a_read_or_a_lock_call_whose_output_stays_still_passes(self):
        """The handed-on rule leaves alone a reader or git whose output reaches the terminal, a
        lock path printed to the terminal, and the lock CLI run itself (its output is the lock's,
        not its path), through a launcher or not, captured or not."""
        lock, kit = 'tools/machine_lock.py', self.w.kit_dir.replace('\\', '/')
        rows = (('powershell', 'gc %s' % lock), ('powershell', 'sls x %s' % lock),
                ('powershell', 'Get-Variable c; gc %s' % lock), ('bash', 'git show HEAD:%s' % lock),
                ('bash', 'grep -n def %s | head -5' % lock), ('bash', 'echo %s status' % lock),
                ('bash', 'grep -c lock <<< "%s"' % lock),
                ('bash', 'winpty python %s status' % lock),
                ('powershell', 'Start-Process python -ArgumentList "%s status"' % lock),
                ('bash', 'env A=1 timeout 60 python %s status' % lock),
                ('bash', 'bash -c "python %s status"' % lock),
                ('powershell', '$s = python %s/tools/machine_lock.py status' % kit),
                ('bash', 'python %s status | head -5' % lock))
        for shell, text in rows:
            for role in ('reviewer', 'senior-worker', 'pm'):
                with self.subTest(shell=shell, role=role, text=text):
                    self.assertIsNone(rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx()))

    def test_the_lock_cli_run_as_a_module_is_read(self):
        """python -m with a module whose last part is machine_lock runs the lock CLI: its words
        are judged by their verb, as a run of the script is."""
        lock = 'tools/machine_lock.py'
        from kitlib.guard import shell as sh
        from kitlib.guard import commands_nested as cn
        for shell, text in (('bash', 'python -m tools.machine_lock stop 42'),
                            ('bash', 'cd tools; python -m machine_lock stop 42'),
                            ('bash', 'python -u -m tools.machine_lock hold create x'),
                            ('powershell', 'py -3 -m tools.machine_lock stop 42')):
            with self.subTest(shell=shell, text=text):
                parsed = cn.read(text, sh.PS if shell == 'powershell' else sh.BASH, self.w.wt)
                self.assertIsNotNone(rolepolicy.lock_verb(parsed, 'read'))
                d = rolepolicy.check(self.shell(text, 'reviewer', shell=shell), self.w.ctx())
                self.assertIsNotNone(d, text)
                self.assertEqual((d.verdict, d.rule), ('deny', 'role-lock'), d.reason)
        for text in ('python -m tools.machine_lock status', 'python -m unittest tests.lock.test_machine_lock',
                     'python %s status' % lock):
            with self.subTest(text):
                self.assertIsNone(rolepolicy.check(self.shell(text, 'reviewer', shell='bash'), self.w.ctx()))
        for text in ('python -m pytest tests/lock/test_machine_lock.py', 'python tests/lock/test_machine_lock.py',
                     'python -m unittest -v tests.lock.test_machine_lock'):
            with self.subTest(text):
                self.assertIsNone(rolepolicy.check(self.shell(text, 'senior-worker', shell='bash'), self.w.ctx()))

    def test_a_reader_whose_plain_words_name_a_variable_still_passes(self):
        """A reader's words are text it searches for or prints, and a heredoc or a `<` file it
        reads is no lock call."""
        lock = 'tools/machine_lock.py'
        rows = (('powershell', 'sls PSVariable %s' % lock), ('powershell', "sls 'variable:' %s" % lock),
                ('powershell', 'Select-String -Pattern PSDefault -Path %s' % lock),
                ('bash', "cat <<'EOF'\n%s status\nEOF" % lock), ('bash', 'grep -n hold < %s' % lock),
                ('bash', 'grep -c lock <<< "python %s stop 42"' % lock))
        for shell, text in rows:
            for role in ('reviewer', 'senior-worker', 'pm'):
                with self.subTest(shell=shell, role=role, text=text):
                    self.assertIsNone(rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx()))

    def test_an_option_value_naming_the_lock_before_the_lock_cli_reads_its_own_verb(self):
        """The same option values before the lock CLI run read-only pass, as they run status."""
        lock = 'tools/machine_lock.py'
        for shell, text in (('bash', 'python -X machine_lock %s status' % lock),
                            ('powershell', 'python -X machine_lock -X status %s status' % lock),
                            ('bash', 'pythonw -W machine_lock -m tools.machine_lock status'),
                            ('powershell', '%s python -ArgumentList "-X machine_lock %s status"'
                             % ('Start-' + 'Process', lock))):
            with self.subTest(shell=shell, text=text):
                self.assertIsNone(rolepolicy.check(self.shell(text, 'reviewer', shell=shell), self.w.ctx()))

    def test_plain_git_and_the_launchers_still_pass(self):
        """What the round's refusals leave alone: git reading the lock path with plain options, a
        colon after the name (not a stream Windows opens), a launcher's python running the lock
        CLI read-only, and PowerShell's $_ in a filter after the lock CLI itself."""
        lock = 'tools/machine_lock.py'
        rows = (('bash', 'git log -- %s' % lock), ('bash', 'git log -p -- %s' % lock),
                ('bash', 'git -C x show HEAD:%s' % lock), ('bash', 'git --no-pager diff -- %s' % lock),
                ('bash', 'git commit --dry-run -m "machine_lock.py: fix"'),
                ('powershell', 'git commit --dry-run -m "machine_lock.py: fix"'),
                ('bash', 'winpty python %s status' % lock), ('bash', 'bash -c "python %s status"' % lock),
                ('bash', 'bash -c "cd tools && python machine_lock.py status"'),
                ('bash', "bash <<'EOF'\npython %s status\nEOF" % lock),
                ('bash', 'cmd /c "python %s status"' % lock),
                ('powershell', 'pwsh -Command "python %s status"' % lock),
                # The empty title goes in by %, so the spawn-site scan (tests/proc) sees no start.
                ('bash', 'start %s /b python %s status' % ('""', lock)),
                ('bash', 'winpty python -m tools.machine_lock status'),
                ('bash', 'uv run python %s status' % lock),
                ('powershell', 'python %s status | ? { $_ -match "x" }' % lock))
        for shell, text in rows:
            for role in ('reviewer', 'pm'):
                with self.subTest(shell=shell, role=role, text=text):
                    self.assertIsNone(rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx()))
                    if role == 'pm':                # a read role may not commit (write-jail)
                        self.allowed(self.shell(text, role, shell=shell))


class FreeTextNamesTheLock(Base):
    """A free-text option value (a record's --summary or --why-not-folded, a commit message) that
    names the lock CLI, one of its owner verbs or a whole
    lock command line is text, not a lock call, from any folder (not only the kit's export): the
    policy reads only what a command runs (rules.tool_run). The defect was the pre-cut word scan,
    gone since 861d77da9; these rows hold it gone, and every real lock call is still refused."""

    def test_a_free_text_value_naming_the_lock_is_no_lock_call(self):
        tools, data = self.w.base.replace('\\', '/') + '/tools', self.w.data.replace('\\', '/')
        lock = 'python tools/machine_lock.py'
        rows = ('python %s/backlog.py -C %s --session kit add EX-LOCK-TOP --summary '
                '"%s top r-1 and %s hold whole refuse a pm" --scope kitlib/lock/api.py '
                '--found-on none --why-not-folded "machine_lock.py run --force is the owner\'s"'
                % (tools, data, lock, lock),
                'python %s/backlog.py -C %s --session kit add EX-LOCK-HOLD --summary "machine_lock.py hold whole" '
                '--why-not-folded "python -m tools.machine_lock top; run --force"' % (tools, data),
                'python %s/commit.py -m "lock: %s top r-1 is the owner\'s" tools/machine_lock.py' % (tools, lock),
                'git commit -m "lock: machine_lock.py run --force and hold whole stay the owner\'s"',
                'echo "%s stop 42 --force"' % lock)
        for shell in ('bash', 'powershell'):
            for role in ('reviewer', 'pm'):
                for text in rows:
                    with self.subTest(shell=shell, role=role, text=text):
                        self.assertIsNone(rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx()))

    def test_a_real_lock_call_beside_the_free_text_is_still_refused(self):
        tools, data = self.w.base.replace('\\', '/') + '/tools', self.w.data.replace('\\', '/')
        lock = '%s/machine_lock.py' % tools
        add = 'python %s/backlog.py -C %s --session kit add EX-X --summary "machine_lock.py top"' % (tools, data)
        rows = (('bash', 'python %s top' % lock), ('powershell', 'python %s top' % lock),
                ('bash', 'python -m tools.machine_lock top'), ('powershell', 'py -3 -m tools.machine_lock top'),
                ('powershell', ('Start-' + "Process python -ArgumentList '%s top'") % lock),
                ('bash', '%s; python %s top' % (add, lock)), ('powershell', '%s; python %s top' % (add, lock)),
                ('bash', 'git commit -m "x" && python %s hold whole' % lock))
        for shell, text in rows:
            for role in ('reviewer', 'pm'):
                with self.subTest(shell=shell, role=role, text=text):
                    d = rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx())
                    self.assertIsNotNone(d, text)
                    self.assertEqual((d.verdict, d.rule), ('deny', 'role-lock'), d.reason)


SHA = 'b85318db49bd'


class KitExport(Base):
    """rolepolicy.kit_export, which rules.kit_wrapper asks: only a folder kitlib.pluginsource would
    have written is the kit's export (<plugin.export_dir>/<sha12>): its name a 12-hex sha, its
    marker and kit.json in it, directly under the configured export root, and no root the session
    may write holding it or lying inside it. The kit's tools run from there, naming the lock CLI in
    their words, pass (refusals.md row 116)."""

    def setUp(self):
        super().setUp()
        self.export = os.path.join(self.w.base, 'plugin')
        self.root = self.export_tree(self.export, SHA)
        self.w.user_config({'plugin': {'export_dir': self.export}})

    def export_tree(self, parent, name, marker=True, manifest=True):
        root = os.path.join(parent, name)
        os.makedirs(os.path.join(root, 'tools'), exist_ok=True)
        for tool in ('backlog.py', 'commit.py', 'ledger.py'):
            with open(os.path.join(root, 'tools', tool), 'w', encoding='utf-8') as f:
                f.write('')
        if marker:
            with open(os.path.join(root, '.pm-kit-export'), 'w', encoding='utf-8') as f:
                f.write(name + '\n')
        if manifest:
            with open(os.path.join(root, 'kit.json'), 'w', encoding='utf-8') as f:
                f.write('{"version": "1.0.0"}\n')
        return root.replace('\\', '/')

    def passes(self, rows, roles=('pm', 'coordinator', 'senior-worker')):
        for shell in ('bash', 'powershell'):
            for text in rows:
                for role in roles:
                    with self.subTest(shell=shell, role=role, text=text):
                        self.assertIsNone(rolepolicy.check(self.shell(text, role, shell=shell), self.w.ctx()))

    def is_export(self, root):
        return rolepolicy.kit_export(self.w.ctx(), root, self.shell('x', 'reviewer'), self.w.wt)

    def test_a_record_naming_the_lock_cli_in_its_text_passes(self):
        """refusals.md row 116, verbatim but for the folders: the coordinator's backlog add whose
        --summary named the lock CLI (`machine_lock run`; `machine_lock.py run` too)."""
        data = self.w.data.replace('\\', '/')
        row = ('python "%s/tools/backlog.py" -C "%s" --session kit add EX-LOCK-RUN-BAT-RESOLVE --summary '
               '"%s on Windows: \'-- ./gradlew\' fails WinError 193 ... or the heavy guard remedy should name '
               'the absolute .bat ..." --scope kitlib/lock/run.py --found-on none --why-not-folded "..."')
        self.passes([row % (self.root, data, 'machine_lock run'), row % (self.root, data, 'machine_lock.py run'),
                     'python %s/tools/backlog.py -C %s --session kit add EX-X --summary '
                     '"tools/hub.py answer and machine_lock.py stop"' % (self.root, data),
                     'python %s/tools/ledger.py add --repo kit --prov owner --q "may machine_lock.py run stop 42?" '
                     '--a "yes: tools/hub.py answer" --decides "machine_lock run" --source chat' % self.root])

    def test_a_commit_of_the_lock_cli_passes(self):
        """commit.py from the export folder, from a worktree of the kit, and git commit, given the
        lock CLI's path and a message naming it."""
        kit_tree(self.w.wt)
        files = 'tools/machine_lock.py tests/lock/test_cli.py docs/lock-api.md'
        wt = self.w.wt.replace('\\', '/')
        self.passes(['python %s/tools/commit.py -C %s -m "lock: giveback" %s' % (self.root, wt, files),
                     'python tools/commit.py -m "lock: giveback" %s' % files,
                     'python tools/ledger.py add --repo kit --q "machine_lock.py stop 42"',
                     'git commit -m "lock: fix machine_lock.py"',
                     'git commit -m "lock: fix machine_lock.py" tools/machine_lock.py'])

    @windows_only('the default export root is under LOCALAPPDATA on Windows only '
                  '(kitlib/pluginsource/layout.py default_export_dir)')
    def test_the_default_export_root_is_under_localappdata(self):
        self.w.user_config({})
        self.w.environ['LOCALAPPDATA'] = os.path.join(self.w.base, 'local')
        root = self.export_tree(os.path.join(self.w.base, 'local', 'pm-kit', 'plugin'), SHA)
        self.assertTrue(self.is_export(root))
        self.passes(['python %s/tools/backlog.py set EX-LOCK --scope tools/machine_lock.py' % root])

    def test_a_folder_that_only_looks_like_an_export_is_not_one(self):
        self.assertTrue(self.is_export(self.root))
        for parent, name, kw in ((self.export, 'notasha00000', {}), (self.export, 'b85318db49bdX', {}),
                                 (self.export, '0123456789ab', {'marker': False}),
                                 (self.export, 'ba9876543210', {'manifest': False}),
                                 (os.path.join(self.w.base, 'other'), SHA, {}),
                                 (os.path.join(self.export, 'pins'), SHA, {}),
                                 (os.path.join(self.root, 'tools'), SHA, {})):
            with self.subTest(parent=parent, name=name):
                self.assertFalse(self.is_export(self.export_tree(parent, name, **kw)))

    def test_an_export_root_the_session_may_write_is_not_the_kits(self):
        """An export_dir under temp (a root the session writes) holds folders it could have made."""
        temp_export = os.path.join(self.w.temp, 'plugin')
        root = self.export_tree(temp_export, SHA)
        self.w.user_config({'plugin': {'export_dir': temp_export}})
        self.assertFalse(self.is_export(root))

    def test_no_export_root_the_guard_can_name_fails_closed(self):
        """No plugin config and no LOCALAPPDATA (kitlib.pluginsource.layout.settings raises), or a config
        the guard cannot read: the export folder is not the kit's."""
        self.w.user_config({})
        self.w.environ.pop('LOCALAPPDATA', None)
        self.assertFalse(self.is_export(self.root))
        self.w.user_config({'plugin': {'export_dir': 'relative/plugin'}})
        self.assertFalse(self.is_export(self.root))


class LockMcp(Base):
    """The lock MCP's tools are held to the same verbs as the CLI (rolepolicy.MCP_VERBS)."""

    def mcp(self, name, role='reviewer', prefix=None):
        from kitlib.guard import rules
        tool = (prefix if prefix is not None else rules.mcp_prefix(self.w.ctx())) + name
        return Action('mcp', tool=tool, cwd=self.w.wt, agent='a1' if role else None, agent_role=role)

    def test_every_lock_tool_has_a_verb(self):
        # the served reads, and the retired owner writes a server from an older release still serves
        from kitlib.lockmcp import OWNER_ONLY, server
        self.assertEqual(set(rolepolicy.MCP_VERBS), set(server.TOOLS) | set(OWNER_ONLY))

    def test_the_read_tools_are_status_for_every_mode(self):
        for name in ('lock_snapshot', 'lock_wait_change', 'lock_stats', 'lock_run', 'lock_hold'):
            for role in ('reviewer', 'lander', 'test-runner', 'senior-worker', 'pm'):
                with self.subTest(name=name, role=role):
                    a = self.mcp(name, role)
                    self.assertEqual(rolepolicy.mode(a, self.w.ctx())[1], MODES[role])
                    self.assertIsNone(rolepolicy.check(a, self.w.ctx()))
                    self.allowed(a)

    def test_a_write_tool_is_held_to_the_modes_verbs(self):
        for name, role, refused in (('lock_end_run', 'reviewer', True), ('lock_end_run', 'lander', True),
                                    ('lock_end_run', 'senior-worker', False), ('lock_hold_end', 'test-runner', False),
                                    ('lock_hold_end', 'reviewer', True), ('lock_hold_edit', 'pm', False),
                                    ('lock_hold_create', 'pm', True), ('lock_set_game_mode', 'senior-worker', True),
                                    ('lock_set_games', 'pm', True), ('lock_set_division', 'test-runner', True)):
            with self.subTest(name=name, role=role):
                d = rolepolicy.check(self.mcp(name, role), self.w.ctx())
                if refused:
                    self.assertEqual((d.verdict, d.rule), ('deny', 'role-lock'))
                    self.assertIn(name, d.reason)
                else:
                    self.assertIsNone(d)

    def test_another_server_name_and_an_unknown_lock_tool(self):
        d = rolepolicy.check(self.mcp('lock_end_run', 'reviewer', prefix='mcp__other__'), self.w.ctx())
        self.assertEqual(d.rule, 'role-lock')
        d = rolepolicy.check(self.mcp('lock_new_thing', 'pm'), self.w.ctx())
        self.assertEqual(d.rule, 'role-lock')

    def test_other_mcp_tools_and_the_owner_read_nothing(self):
        def load(*a, **k):
            raise AssertionError('the policy read a .kit.json for a call it does not judge')
        for a in (self.mcp('search', prefix='mcp__github__'),
                  Action('mcp', tool='mcp__github__search', cwd=self.w.wt)):
            with self.subTest(a):
                self.assertEqual(rolepolicy.mode(a, self.w.ctx(load=load)), (None, None))


class BlenderMcp(Base):
    """The Blender bridge's two tools that run Python or write a file (blender_exec, blender_render:
    rolepolicy.BLENDER_WRITES) are refused to every role that edits nothing (docs/blender-mcp.md
    "Allow rules"); its other tools, and every tool for a write or controller role, pass."""

    def mcp(self, name, role='reviewer', server='blender'):
        tool = self.w.ctx().host_profile().mcp_prefix('pm-kit', server) + name
        return Action('mcp', tool=tool, cwd=self.w.wt, agent='a1' if role else None, agent_role=role)

    def test_exec_and_render_are_refused_to_the_no_edit_roles(self):
        for name in ('blender_exec', 'blender_render'):
            for role in ('reviewer', 'test-runner', 'lander'):
                with self.subTest(name=name, role=role):
                    d = self.denied(self.mcp(name, role), 'role-blender')
                    self.assertIn(name, d.reason)
                    self.assertIn(role, d.reason)

    def test_a_write_or_controller_role_runs_them(self):
        for name in ('blender_exec', 'blender_render'):
            for role in ('senior-worker', 'pm'):
                with self.subTest(name=name, role=role):
                    self.assertIsNone(rolepolicy.check(self.mcp(name, role), self.w.ctx()))
                    self.allowed(self.mcp(name, role))

    def test_the_other_blender_tools_pass_every_role(self):
        for name in ('blender_open', 'blender_list', 'blender_inspect', 'blender_close'):
            for role in ('reviewer', 'test-runner', 'lander', 'senior-worker'):
                with self.subTest(name=name, role=role):
                    self.allowed(self.mcp(name, role))

    def test_another_server_name_is_held_the_same(self):
        self.denied(self.mcp('blender_exec', 'reviewer', server='renamed'), 'role-blender')
        d = rolepolicy.check(Action('mcp', tool='mcp__other__blender_render', cwd=self.w.wt, agent='a1',
                                    agent_role='test-runner'), self.w.ctx())
        self.assertEqual((d.verdict, d.rule), ('deny', 'role-blender'))

    def test_comfy_generating_tools_are_refused_to_the_no_edit_roles(self):
        for role in ('reviewer', 'test-runner', 'lander'):
            with self.subTest(role=role):
                d = self.denied(self.mcp('comfy_image', role, server='comfy'), 'role-blender')
                self.assertIn('comfy_image', d.reason)
                self.assertIn('comfy_check', d.reason)

    def test_comfy_check_passes_and_a_write_role_generates(self):
        self.allowed(self.mcp('comfy_check', 'reviewer', server='comfy'))
        self.allowed(self.mcp('comfy_template', 'senior-worker', server='comfy'))


class Switch(unittest.TestCase):
    """guard.role_policy is the one switch: off (false or unset), no mode holds any role."""

    def test_off_holds_no_role_whatever_the_roles_table_or_a_role_file_says(self):
        for on in (False, None):
            with self.subTest(on=on):
                w = W.World(kit=kit(on=on))
                self.addCleanup(w.cleanup)
                write_roles(w.kit_dir, {'reviewer': 'read', 'worker': 'read'})
                ctx = w.ctx()
                for role in ('reviewer', 'worker', 'lander'):
                    a = Action('edit', tool='Write', path=os.path.join(w.wt, 'a.py'), cwd=w.wt, agent='a1',
                               agent_role=role)
                    self.assertEqual(rolepolicy.mode(a, ctx), (None, None))
                    self.assertEqual(rolepolicy.screen(a, ctx), (None, ctx))
                    self.assertEqual(decide(a, ctx).verdict, 'allow')

    def test_a_switch_that_is_not_a_boolean_does_not_load(self):
        w = W.World(kit=kit(on='yes'))
        self.addCleanup(w.cleanup)
        self.assertIsNone(w.ctx().config(w.wt))


class KitGrant(unittest.TestCase):
    """kit-mcp-grant (rolepolicy.kit_grant), always on, with guard.role_policy off: a kit write
    server's tool only for a role whose role file lists that server's capability, or is
    `capabilities: all`; the kit read server for every caller; every server for the owner's own
    session. The role is the agent_role the Claude adapter hands the guard (one `pm-kit:` dropped)."""
    caps = {'coordinator': '[read, mcp-kit]', 'worker': '[read, edit, mcp-kit]', 'analyst': '[read, mcp-kit]',
            'recorder': '[read, mcp-kit, mcp-kit-records]', 'pm': 'all'}

    def setUp(self):
        self.w = W.World(kit=kit({}, on=False))
        self.addCleanup(self.w.cleanup)
        self.own = {'checkout': self.w.wt}      # the session's own checkout (mcpcheckout)
        folder = os.path.join(self.w.kit_dir, 'content', 'roles')
        os.makedirs(folder)
        for name, caps in self.caps.items():
            with open(os.path.join(folder, name + '.md'), 'wb') as f:
                f.write(('---\nname: %s\ndescription: A test role.\ntier: light\nsandbox: workspace-write\n'
                         'capabilities: %s\n---\nbody\n' % (name, caps)).encode())

    def mcp(self, server, name, role=None, profile=None, params=None):
        from kitlib.host import agentname
        prefix = (profile or self.w.ctx().host_profile()).mcp_prefix('pm-kit', server)
        return Action('mcp', tool=prefix + name, cwd=self.w.wt,
                      agent='a1' if role else None, agent_role=agentname.bare('pm-kit:' + role) if role else None,
                      params=params)

    def verdict(self, action, **kw):
        d = decide(action, self.w.ctx(**kw))
        return d.verdict, d.rule or None

    def test_a_role_that_does_not_list_a_write_server_is_refused(self):
        for role in ('coordinator', 'worker', 'analyst', 'no-such-role'):
            for server, cap in (('kit-records', 'mcp-kit-records'), ('kit-coord', 'mcp-kit-coord'),
                                ('kit-land', 'mcp-kit-land')):
                with self.subTest(role=role, server=server):
                    a = self.mcp(server, 'records_set', role)
                    self.assertEqual(rolepolicy.mode(a, self.w.ctx()), (None, None))   # not the role policy
                    d = decide(a, self.w.ctx())
                    self.assertEqual((d.verdict, d.rule), ('deny', 'kit-mcp-grant'), d.reason)
                    self.assertIn(cap, d.reason)
                    self.assertIn('Instead: ', d.reason)
                    self.assertTrue(d.reason.endswith('[kit guard: rule=kit-mcp-grant role=subagent]'), d.reason)

    def test_a_role_that_lists_the_server_calls_it(self):
        self.assertEqual(self.verdict(self.mcp('kit-records', 'records_set', 'recorder', params=self.own)), ('allow', None))
        self.assertEqual(self.verdict(self.mcp('kit-coord', 'coord_note', 'recorder')), ('deny', 'kit-mcp-grant'))
        for server, params in (('kit-records', self.own), ('kit-coord', self.own), ('kit-land', self.own)):
            with self.subTest(server=server):     # capabilities: all; `x` takes each row's default (mcpcheckout)
                self.assertEqual(self.verdict(self.mcp(server, 'x', 'pm', params=params)), ('allow', None))

    def test_the_read_server_and_other_servers_are_open_to_every_caller(self):
        for role in ('coordinator', 'analyst', 'no-such-role', None):
            for server in ('kit', 'github'):
                with self.subTest(role=role, server=server):
                    a = self.mcp(server, 'doc_index', role)
                    self.assertIsNone(rolepolicy.kit_grant(a, self.w.ctx(environ={context.ROLE_ENV: 'plain'})))
                    self.assertEqual(self.verdict(a), ('allow', None))

    def test_the_owners_own_session_calls_every_server(self):
        for server in ('kit-records', 'kit-coord', 'kit-land'):
            with self.subTest(server=server):
                self.assertEqual(self.verdict(self.mcp(server, 'x'), environ={}), ('allow', None))
        # a marked main session is held by its mark; an unlisted mark is `main`, which lists nothing
        a = self.mcp('kit-records', 'records_set', params=self.own)
        self.assertEqual(self.verdict(a, environ={context.ROLE_ENV: 'recorder'}), ('allow', None))
        self.assertEqual(self.verdict(a, environ={context.ROLE_ENV: 'coordinator'}), ('deny', 'kit-mcp-grant'))
        self.assertEqual(self.verdict(a, environ={context.ROLE_ENV: 'plain'}), ('deny', 'kit-mcp-grant'))

    def test_a_subagents_records_call_that_could_take_an_owner_row_is_refused(self):
        """A kit-records backlog_<verb> call whose params could take a row only the owner may take
        (kitlib.backlog.policy.top_refusal, no record read) is refused for a subagent, whatever its
        role grants: `capabilities: all` too."""
        for name, params, row in (('backlog_retire', {'checkout': self.w.wt, 'id': 'A-1', 'why': 'gone'}, 'close-held'),
                                  ('backlog_close', {'checkout': self.w.wt, 'id': 'A-1', 'reason': 'done'}, 'close-held'),
                                  ('backlog_unblock', {'checkout': self.w.wt, 'id': 'A-1'}, 'unblock-owner'),
                                  ('backlog_set', {'checkout': self.w.wt, 'id': 'A-1', 'priority': 4,
                                                   'priority_by': 'agent'}, 'set-price-owner')):
            for role in ('pm', 'recorder'):
                with self.subTest(tool=name, role=role):
                    d = decide(self.mcp('kit-records', name, role, params=params), self.w.ctx())
                    self.assertEqual((d.verdict, d.rule), ('deny', 'kit-mcp-grant'), d.reason)
                    self.assertIn('`%s`' % row, d.reason)
                    self.assertIn('a subagent never takes it', d.reason)
                    self.assertTrue(d.reason.endswith('[kit guard: rule=kit-mcp-grant role=subagent]'), d.reason)

    def test_a_records_call_with_no_owner_row_or_unreadable_params_goes_to_the_server(self):
        """No owner row: the grant alone decides. Params the server refuses as a usage error (an
        unknown word, a non-object) or none pass here; the server's own check refuses them."""
        ok = {'checkout': self.w.wt, 'id': 'A-1', 'body': 'more'}
        self.assertEqual(self.verdict(self.mcp('kit-records', 'backlog_set', 'pm', params=ok)), ('allow', None))
        self.assertEqual(self.verdict(self.mcp('kit-records', 'backlog_set', 'analyst', params=ok)),
                         ('deny', 'kit-mcp-grant'))   # the grant still holds
        self.assertEqual(self.verdict(self.mcp('kit-records', 'backlog_retire', 'pm', params={
            'checkout': self.w.wt, 'id': 'A-1', 'nope': 1})), ('allow', None))
        for params in (None, ['x']):    # no `checkout` to read: the checkout arm refuses (mcpcheckout)
            with self.subTest(params=params):
                self.assertEqual(self.verdict(self.mcp('kit-records', 'backlog_retire', 'pm', params=params)),
                                 ('deny', 'kit-mcp-grant'))
        self.assertEqual(self.verdict(self.mcp('kit-records', 'backlog_nope', 'pm', params=ok)), ('allow', None))
        self.assertEqual(self.verdict(self.mcp('kit-coord', 'backlog_retire', 'pm',
                                               params={'checkout': self.w.wt, 'id': 'A-1', 'why': 'gone'})),
                         ('allow', None))   # another server: not a records write

    def test_a_main_session_records_call_is_left_to_the_server(self):
        """Only a subagent the host tells apart is refused here; the owner's session, a marked main
        session and a call Codex cannot tell apart (hookrun.UNIDENTIFIED, agent_role the mark) reach
        the server, which refuses an owner row on this path for every caller against the record it
        reads (kitlib.backlog.write)."""
        from hosts.codex.adapter import ADAPTER as CODEX
        from kitlib.hookrun import main as hookrun
        a = self.mcp('kit-records', 'backlog_retire', params={'checkout': self.w.wt, 'id': 'A-1', 'why': 'gone'})
        self.assertEqual(self.verdict(a, environ={}), ('allow', None))
        self.assertEqual(self.verdict(a, environ={context.ROLE_ENV: 'recorder'}), ('allow', None))
        env = {context.ROLE_ENV: 'recorder'}
        for name, params in (('backlog_set', {'checkout': self.w.wt, 'id': 'A-1', 'priority': 4, 'priority_by': 'agent'}),
                             ('backlog_retire', {'checkout': self.w.wt, 'id': 'A-1', 'why': 'gone'})):
            with self.subTest(codex=name):
                a = hookrun.unidentified(CODEX, self.mcp('kit-records', name, profile=CODEX.profile, params=params), env)
                self.assertEqual((a.agent, a.agent_role), (hookrun.UNIDENTIFIED, 'recorder'))
                self.assertEqual(self.verdict(a, environ=env, profile=CODEX.profile), ('allow', None))

    def test_codex_names_and_its_unmarked_chat(self):
        """Codex's names (mcp__<server>__<tool>); its unmarked chat is never the owner, so it is
        `main` and refused the write servers (docs/mcp-port.md F2)."""
        from hosts.codex.adapter import ADAPTER as CODEX
        a = self.mcp('kit-records', 'records_set', profile=CODEX.profile, params=self.own)
        self.assertEqual(a.tool, 'mcp__kit_records__records_set')
        for environ, want in (({context.ROLE_ENV: 'recorder'}, ('allow', None)),
                              ({context.ROLE_ENV: 'coordinator'}, ('deny', 'kit-mcp-grant')),
                              ({}, ('deny', 'kit-mcp-grant'))):
            with self.subTest(environ=environ):
                self.assertEqual(self.verdict(a, environ=environ, profile=CODEX.profile), want)
        read = self.mcp('kit', 'doc_index', profile=CODEX.profile)
        self.assertEqual(self.verdict(read, environ={}, profile=CODEX.profile), ('allow', None))


class KitMcpWorld(unittest.TestCase):
    """No tests: a JailWorld (main, wt, sib, foreign, data, plain) with role files, and a subagent's
    call to a kit write server with a `checkout`, for KitGitGrant and KitCheckoutJail."""
    files = {'worker': ('write', '[read, edit, mcp-kit, mcp-kit-git]'), 'consultant': ('read', 'all'),
             'test-runner': ('test', 'all'), 'lander': ('lander', 'all'), 'pm': (None, 'all'),
             'analyst': ('read', '[read, mcp-kit]')}

    def setUp(self):
        from .test_jail import JailWorld
        self.w = JailWorld()
        self.addCleanup(self.w.cleanup)
        folder = os.path.join(self.w.kit_dir, 'content', 'roles')
        os.makedirs(folder)
        for name, (m, caps) in self.files.items():
            with open(os.path.join(folder, name + '.md'), 'wb') as f:
                f.write(('---\nname: %s\ndescription: A test role.\ntier: light\nsandbox: workspace-write\n%s'
                         'capabilities: %s\n---\nbody\n' % (name, 'mode: %s\n' % m if m else '', caps)).encode())

    def call(self, role, checkout, tool='commit', cwd=None, server='kit-git'):
        from kitlib.host import agentname
        prefix = self.w.ctx().host_profile().mcp_prefix('pm-kit', server)
        return Action('mcp', tool=prefix + tool, cwd=cwd or self.w.wt,
                      agent='a1', agent_role=agentname.bare('pm-kit:' + role), params={'checkout': checkout})

    def verdict(self, action):
        d = decide(action, self.w.ctx())
        return d.verdict, d.rule or None, d.reason


class KitGitGrant(KitMcpWorld):
    """kit-mcp-grant's kit-git arm (rolepolicy._git_grant), always on (guard.role_policy off here):
    a role whose mode is read, test or lander is refused though `capabilities: all` lists the server,
    the mode read from the roles table, then the role file, never through mode() (None for kit-git
    and with the switch off); `checkout` must be a linked worktree of the session's repository
    (mcpcheckout, jail.sibling): its own or a sibling, never the main checkout, another repository's
    worktree or the PM data worktree (a grouped repository's worktrees: RepoGroupCheckouts)."""

    def test_a_no_edit_mode_is_refused_with_the_role_policy_off(self):
        self.assertFalse(rolepolicy.enabled(self.w.ctx().config(self.w.wt)))      # the switch is off
        for role, m in (('consultant', 'read'), ('test-runner', 'test'), ('lander', 'lander')):
            for tool in ('commit', 'sync_base'):
                with self.subTest(role=role, tool=tool):
                    a = self.call(role, self.w.wt, tool)
                    self.assertEqual(rolepolicy.mode(a, self.w.ctx()), (None, None))   # never read through mode()
                    verdict, rule, reason = self.verdict(a)
                    self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)
                    self.assertIn('the %s role (mode %s) edits nothing' % (role, m), reason)

    def test_the_roles_table_mode_comes_before_the_role_file(self):
        self.w.kit({'repo': {'name': 'demo', 'push_block': True},
                    'roles': {'worker': {'mode': 'read', 'why': 'test'}, 'consultant': {'mode': 'write', 'why': 'test'}}})
        self.assertEqual(self.verdict(self.call('worker', self.w.wt))[:2], ('deny', 'kit-mcp-grant'))
        self.assertEqual(self.verdict(self.call('consultant', self.w.wt))[:2], ('allow', None))

    def test_a_write_role_that_lists_the_server_reaches_its_own_and_a_sibling_worktree(self):
        for role in ('worker', 'pm'):
            for target in (self.w.wt, self.w.sib, os.path.join(self.w.sib, 'sub')):
                with self.subTest(role=role, target=target):
                    self.assertEqual(self.verdict(self.call(role, target))[:2], ('allow', None))

    def test_a_checkout_outside_the_sessions_worktrees_is_refused(self):
        self.w.user_config({'pm_data': {'path': self.w.data}})
        for name, target in (('main checkout', self.w.main), ('another repository', self.w.foreign),
                             ('PM data worktree', self.w.data), ('relative', '.claude/worktrees/sib'),
                             ('none', None), ('outside git', self.w.plain)):
            for tool in ('commit', 'sync_base'):
                with self.subTest(name, tool=tool):
                    verdict, rule, reason = self.verdict(self.call('worker', target, tool))
                    self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)
                    self.assertIn('acts only on a linked worktree', reason)
                    self.assertIn('Instead: Name %s as `checkout`' % self.w.wt, reason)

    def test_a_role_that_does_not_list_the_server_is_still_refused_by_the_grant(self):
        verdict, rule, reason = self.verdict(self.call('analyst', self.w.wt))
        self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)   # mode read: the arm first
        self.w.kit({'repo': {'name': 'demo', 'push_block': True}, 'roles': {'analyst': {'mode': 'write', 'why': 't'}}})
        verdict, rule, reason = self.verdict(self.call('analyst', self.w.wt))
        self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)
        self.assertIn('mcp-kit-git', reason)

    def test_codex_names(self):
        from hosts.codex.adapter import ADAPTER as CODEX
        a = Action('mcp', tool=CODEX.profile.mcp_prefix('pm-kit', 'kit-git') + 'commit', cwd=self.w.wt,
                   params={'checkout': self.w.main})
        self.assertEqual(a.tool, 'mcp__kit_git__commit')
        ctx = self.w.ctx(environ={context.ROLE_ENV: 'worker'}, profile=CODEX.profile)
        self.assertEqual(decide(a, ctx).rule, 'kit-mcp-grant')
        ok = Action('mcp', tool=a.tool, cwd=self.w.wt, params={'checkout': self.w.wt})
        self.assertEqual(decide(ok, ctx).verdict, 'allow')
        consultant = self.w.ctx(environ={context.ROLE_ENV: 'consultant'}, profile=CODEX.profile)
        self.assertEqual(decide(ok, consultant).rule, 'kit-mcp-grant')


class KitCheckoutJail(KitMcpWorld):
    """kit-mcp-grant's checkout arm (kitlib.guard.mcpcheckout) on kit-records, kit-coord and kit-land's
    default: `checkout` must be a work tree of the session's repository (jail.reach): its main
    checkout, a linked worktree or its PM data worktree, never another repository's (a grouped one's:
    RepoGroupCheckouts); none or a relative one is refused. kit-land's gate_run takes a linked
    worktree only (jail.sibling), and its result tools, which take no checkout, are not checked.
    Every write server has a row."""
    CALLS = (('kit-records', 'backlog_set'), ('kit-coord', 'worktree_new'), ('kit-coord', 'design_review_publish'),
             ('kit-land', 'land_submit'), ('kit-land', 'verdict_add'), ('kit-land', 'verdict_carry'))

    def test_every_write_server_has_a_row(self):
        from kitlib.guard import mcpcheckout
        from kitlib.host.content import WRITE_SERVERS
        self.assertEqual(set(mcpcheckout.CHECKOUT_JAIL), set(WRITE_SERVERS))

    def test_gate_run_takes_a_linked_worktree_only(self):
        for target in (self.w.wt, self.w.sib):
            with self.subTest(target=target):
                self.assertEqual(self.verdict(self.call('pm', target, 'gate_run', server='kit-land'))[:2],
                                 ('allow', None))
        for name, target in (('main checkout', self.w.main), ('another repository', self.w.foreign), ('none', None)):
            with self.subTest(name):
                verdict, rule, reason = self.verdict(self.call('pm', target, 'gate_run', server='kit-land'))
                self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)
                self.assertIn('acts only on a linked worktree', reason)

    def test_the_result_tools_with_no_params_pass(self):
        from kitlib.host import agentname
        prefix = self.w.ctx().host_profile().mcp_prefix('pm-kit', 'kit-land')
        for tool in ('land_result', 'gate_result'):
            for params in (None, {'run_id': '0' * 16}):
                with self.subTest(tool=tool, params=params):
                    a = Action('mcp', tool=prefix + tool, cwd=self.w.wt, agent='a1',
                               agent_role=agentname.bare('pm-kit:pm'), params=params)
                    self.assertEqual(self.verdict(a)[:2], ('allow', None))

    def test_any_work_tree_of_the_sessions_repository_passes(self):
        self.w.user_config({'pm_data': {'path': self.w.data}})
        for target in (self.w.main, self.w.wt, self.w.sib, os.path.join(self.w.sib, 'sub'), self.w.data):
            for server, tool in self.CALLS:
                with self.subTest(target=target, tool=tool):
                    self.assertEqual(self.verdict(self.call('pm', target, tool, server=server))[:2], ('allow', None))

    def test_another_repository_or_no_absolute_checkout_is_refused(self):
        for name, target in (('another repository', self.w.foreign), ('relative', '.claude/worktrees/sib'),
                             ('none', None), ('outside git', self.w.plain)):
            for server, tool in self.CALLS:
                with self.subTest(name, tool=tool):
                    verdict, rule, reason = self.verdict(self.call('pm', target, tool, server=server))
                    self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)
                    self.assertIn('acts only on a checkout of the repository this session works in', reason)
                    self.assertIn('Instead: Name %s (this session\'s checkout) or another worktree of its '
                                  'repository as `checkout`' % self.w.wt, reason)


class RepoGroupCheckouts(KitMcpWorld):
    """The checkout arms with the machine config's guard_repo_groups (jail.reach, jail.sibling): a
    grouped repository's linked worktrees for every caller, its main checkout for a coordinator-marked
    main session only; a subagent, a deep-worker session and a Codex coordinator (hookrun.UNIDENTIFIED:
    no mark is read) never reach it, and another repository stays refused."""
    files = dict(KitMcpWorld.files, coordinator=('controller', 'all'), **{'deep-worker': ('write', 'all')})
    CALLS = KitCheckoutJail.CALLS

    def setUp(self):
        KitMcpWorld.setUp(self)
        self.w.user_config({'guard_repo_groups': {'g': [self.w.main, self.w.peer]}})

    def main_call(self, checkout, tool, server, cwd=None, profile=None):
        prefix = (profile or self.w.ctx().host_profile()).mcp_prefix('pm-kit', server)
        return Action('mcp', tool=prefix + tool, cwd=cwd or self.w.wt, params={'checkout': checkout})

    def main_verdict(self, action, mark, profile=None):
        d = decide(action, self.w.ctx(environ={context.ROLE_ENV: mark}, profile=profile))
        return d.verdict, d.rule or None, d.reason

    def refused(self, got, text):
        verdict, rule, reason = got
        self.assertEqual((verdict, rule), ('deny', 'kit-mcp-grant'), reason)
        self.assertIn(text, reason)

    def test_a_coordinator_names_a_grouped_main_checkout_or_worktree(self):
        for cwd in (self.w.main, self.w.wt):
            for target in (self.w.peer, self.w.peer_wt):
                for server, tool in self.CALLS:
                    with self.subTest(cwd=cwd, target=target, tool=tool):
                        self.assertEqual(self.main_verdict(self.main_call(target, tool, server, cwd), 'coordinator')[:2],
                                         ('allow', None))
        self.assertEqual(self.main_verdict(self.main_call(self.w.peer_wt, 'gate_run', 'kit-land'), 'coordinator')[:2],
                         ('allow', None))
        self.refused(self.main_verdict(self.main_call(self.w.peer, 'gate_run', 'kit-land'), 'coordinator'),
                     'acts only on a linked worktree')

    def test_a_subagent_names_a_grouped_worktree_only(self):
        for role in ('pm', 'worker'):
            with self.subTest(role=role):
                self.assertEqual(self.verdict(self.call(role, self.w.peer_wt))[:2], ('allow', None))
                self.refused(self.verdict(self.call(role, self.w.peer)), 'acts only on a linked worktree')
        self.assertEqual(self.verdict(self.call('pm', self.w.peer_wt, 'gate_run', server='kit-land'))[:2],
                         ('allow', None))
        for server, tool in self.CALLS:
            with self.subTest(tool=tool):
                self.assertEqual(self.verdict(self.call('pm', self.w.peer_wt, tool, server=server))[:2], ('allow', None))
                self.refused(self.verdict(self.call('pm', self.w.peer, tool, server=server)),
                             'acts only on a checkout of the repository this session works in')

    def test_a_deep_worker_session_and_a_codex_coordinator_get_no_grouped_main_checkout(self):
        from hosts.codex.adapter import ADAPTER as CODEX
        from kitlib.hookrun import main as hookrun
        for server, tool in self.CALLS:
            with self.subTest(tool=tool):
                self.refused(self.main_verdict(self.main_call(self.w.peer, tool, server), 'deep-worker'),
                             'acts only on a checkout of the repository this session works in')
                self.assertEqual(self.main_verdict(self.main_call(self.w.peer_wt, tool, server), 'deep-worker')[:2],
                                 ('allow', None))
                env = {context.ROLE_ENV: 'coordinator'}
                a = hookrun.unidentified(CODEX, self.main_call(self.w.peer, tool, server, profile=CODEX.profile), env)
                self.assertEqual(a.agent, hookrun.UNIDENTIFIED)
                self.refused(self.main_verdict(a, 'coordinator', CODEX.profile), 'grouped with it')

    def test_another_repository_and_an_ungrouped_peer_stay_refused(self):
        for server, tool in self.CALLS:
            with self.subTest(tool=tool):
                self.refused(self.main_verdict(self.main_call(self.w.foreign, tool, server), 'coordinator'),
                             'never another repository\'s')
                self.refused(self.verdict(self.call('pm', self.w.foreign, tool, server=server)), 'never another')
        self.refused(self.verdict(self.call('worker', self.w.foreign)), 'acts only on a linked worktree')
        self.w.user_config({})
        self.refused(self.main_verdict(self.main_call(self.w.peer, 'worktree_new', 'kit-coord'), 'coordinator'),
                     'never another repository\'s')
        self.refused(self.verdict(self.call('worker', self.w.peer_wt)), 'acts only on a linked worktree')


class PackCheckouts(KitMcpWorld):
    """The checkout arms with a pack (the machine config's plugin_packs, a pack the repository's .kit.json
    writes true): kit-git reaches the pack's linked worktrees (jail.sibling with packs); kit-coord's
    worktree_new reaches its main checkout for a coordinator mark with a new pack/<slug> branch only; every
    other tool, gate_run among them, stays on the session's repository and its group."""
    files, CALLS = RepoGroupCheckouts.files, RepoGroupCheckouts.CALLS
    main_call, main_verdict, refused = RepoGroupCheckouts.main_call, RepoGroupCheckouts.main_verdict, \
        RepoGroupCheckouts.refused
    MARKS = ('coordinator', 'deep-worker')

    def setUp(self):
        KitMcpWorld.setUp(self)
        self.w.kit({'repo': {'name': 'demo', 'push_block': True}, 'packs': {'creative': True}})
        self.w.user_config({'plugin_packs': {'creative': self.w.peer}})

    def new(self, mark, cwd=None, checkout=None, **params):
        prefix = self.w.ctx().host_profile().mcp_prefix('pm-kit', 'kit-coord')
        params = dict({'branch': 'pack/x'}, **params)
        params['checkout'] = checkout or self.w.peer
        return self.main_verdict(Action('mcp', tool=prefix + 'worktree_new', cwd=cwd or self.w.main,
                                        params={k: v for k, v in params.items() if v is not None}), mark)

    def test_kit_git_reaches_a_pack_worktree(self):
        for tool in ('commit', 'sync_base'):
            with self.subTest(tool=tool):
                self.assertEqual(self.verdict(self.call('worker', self.w.peer_wt, tool))[:2], ('allow', None))
                for mark in self.MARKS:
                    self.assertEqual(self.main_verdict(self.main_call(self.w.peer_wt, tool, 'kit-git'), mark)[:2],
                                     ('allow', None))
                self.refused(self.verdict(self.call('worker', self.w.peer, tool)), 'acts only on a linked worktree')

    def test_a_coordinator_makes_a_pack_worktree(self):
        for cwd in (self.w.main, self.w.wt):
            with self.subTest(cwd=cwd):
                self.assertEqual(self.new('coordinator', cwd)[:2], ('allow', None))

    def test_worktree_new_in_a_pack_is_refused_otherwise(self):
        from hosts.codex.adapter import ADAPTER as CODEX
        from kitlib.hookrun import main as hookrun
        text = 'acts only on a checkout of the repository this session works in'
        for name, params in (('a linked worktree', {'checkout': self.w.peer_wt}), ('existing', {'existing': True}),
                             ('existing yes', {'existing': 'yes'}), ('a kit branch', {'branch': 'kit/x'}),
                             ('no branch', {'branch': None}), ('a branch not text', {'branch': 5})):
            with self.subTest(name):
                self.refused(self.new('coordinator', **params), text)
        self.refused(self.new('deep-worker'), text)
        sub = self.call('pm', self.w.peer, 'worktree_new', server='kit-coord')
        sub.params['branch'] = 'pack/x'
        self.refused(self.verdict(sub), text)
        a = Action('mcp', tool=CODEX.profile.mcp_prefix('pm-kit', 'kit-coord') + 'worktree_new', cwd=self.w.main,
                   params={'checkout': self.w.peer, 'branch': 'pack/x'})
        a = hookrun.unidentified(CODEX, a, {context.ROLE_ENV: 'coordinator'})
        self.refused(self.main_verdict(a, 'coordinator', CODEX.profile), text)
        self.w.kit({'repo': {'name': 'demo', 'push_block': True}})
        self.refused(self.new('coordinator'), text)

    def test_every_other_tool_stays_off_the_pack(self):
        text = 'acts only on a checkout of the repository this session works in'
        for target in (self.w.peer, self.w.peer_wt):
            for server, tool in self.CALLS:
                with self.subTest(target=target, tool=tool):
                    self.refused(self.verdict(self.call('pm', target, tool, server=server)), text)
                    for mark in self.MARKS:
                        self.refused(self.main_verdict(self.main_call(target, tool, server), mark), text)
        for got in (self.verdict(self.call('pm', self.w.peer_wt, 'gate_run', server='kit-land')),
                    self.main_verdict(self.main_call(self.w.peer_wt, 'gate_run', 'kit-land'), 'coordinator')):
            self.refused(got, 'acts only on a linked worktree')


class RoleFiles(Base):
    """With the switch on, a role the roles table gives no mode takes its role file's."""
    modes = {'reviewer': 'write'}
    files = {'reviewer': 'read', 'worker': 'write', 'test-runner': 'test', 'lander': 'lander',
             'senior-worker': 'read', 'coordinator': 'controller', 'plain-role': None}

    def setUp(self):
        super().setUp()
        write_roles(self.w.kit_dir, self.files)

    def test_a_role_file_mode_holds_its_role(self):
        self.denied(self.edit(os.path.join(self.w.wt, 'a.py'), 'test-runner'), 'role-edit')
        self.denied(self.shell('python3 -i', 'worker'), 'role-shell')
        self.allowed(self.edit(os.path.join(self.w.wt, 'a.py'), 'worker'))

    def test_a_roles_key_under_the_old_name_holds_the_renamed_role(self):
        """.kit.json `roles.opus-worker.mode` holds the senior-worker agent (kitlib.content.ALIASES),
        over its role file's mode."""
        w = W.World(kit=kit({'opus-worker': 'write'}))
        self.addCleanup(w.cleanup)
        write_roles(w.kit_dir, {'senior-worker': 'read'})
        for kind in ('senior-worker', 'opus-worker'):
            with self.subTest(kind):
                a = Action('edit', tool='Write', path=os.path.join(w.wt, 'a.py'), cwd=w.wt, agent='a1', agent_role=kind)
                self.assertEqual(rolepolicy.mode(a, w.ctx())[1], 'write')

    def test_the_roles_table_wins_over_the_role_file(self):
        a = self.edit(os.path.join(self.w.wt, 'a.py'), 'reviewer')
        self.assertEqual(rolepolicy.mode(a, self.w.ctx()), ('reviewer', 'write'))
        self.allowed(a)

    def test_a_role_file_with_no_mode_or_no_file_is_not_held(self):
        for role in ('plain-role', 'unknown-role'):
            with self.subTest(role):
                self.allowed(self.edit(os.path.join(self.w.wt, 'CLAUDE.md'), role))

    def test_an_old_name_takes_its_new_names_mode(self):
        a = self.edit(os.path.join(self.w.wt, 'a.py'), 'opus-worker')
        self.assertEqual(rolepolicy.mode(a, self.w.ctx()), ('opus-worker', 'read'))
        self.denied(a, 'role-edit')

    def test_a_main_session_is_held_by_its_marks_role_file(self):
        a = self.edit(os.path.join(self.w.wt, 'a.py'), role=None)
        for mark, want in (('coordinator', ('coordinator', 'controller')),
                           ('pm-kit:test-runner', ('test-runner', 'test')), ('plain', ('main', None))):
            with self.subTest(mark):
                self.assertEqual(rolepolicy.mode(a, self.w.ctx(environ={context.ROLE_ENV: mark})), want)

    def test_claudes_subagent_type_is_the_role_file_name(self):
        """Claude Code sends a kit subagent's type plugin-prefixed; the adapter's bare name is the
        role file's stem, so the policy finds its mode. Another plugin's prefix names no role."""
        ctx = self.w.ctx()
        path = os.path.join(self.w.wt, 'a.py')
        for agent_type, want in (('pm-kit:test-runner', ('test-runner', 'test')),
                                 ('test-runner', ('test-runner', 'test')),
                                 ('other:test-runner', ('subagent', None))):
            with self.subTest(agent_type):
                ev = W.event('Write', {'file_path': path, 'content': 'x'}, self.w.wt, sub=True,
                             agent_type=agent_type)
                self.assertEqual(rolepolicy.mode(CH.action(ev), ctx), want)


class Writes(Base):
    """A role file's `writes`: files a read role may still edit in its checkout, that role alone."""
    modes = {}

    def setUp(self):
        super().setUp()
        write_roles(self.w.kit_dir, {'reviewer': 'read', 'test-runner': 'test'})
        with open(os.path.join(self.w.kit_dir, 'content', 'roles', 'consultant.md'), 'wb') as f:
            f.write(role_file('consultant', 'read').replace(
                b'mode: read\n', b'mode: read\nwrites: [docs/ops/notes.local.md, scratch/*.txt]\n'))

    def path(self, rel):
        return os.path.join(self.w.main, *rel.split('/'))

    def consultant(self, action):
        return self.decide(action, environ={context.ROLE_ENV: 'consultant'})

    def test_the_named_files_take_a_file_tool_edit(self):
        for rel in ('docs/ops/notes.local.md', 'scratch/a.txt'):
            with self.subTest(rel):
                a = self.edit(self.path(rel), role=None, cwd=self.w.main)
                self.assertEqual(self.consultant(a).verdict, 'allow')

    def test_anything_else_in_the_checkout_is_refused(self):
        for rel in ('docs/ops/other.md', 'scratch/a.py', 'scratch/sub/a.txt', 'CLAUDE.md'):
            with self.subTest(rel):
                a = self.edit(self.path(rel), role=None, cwd=self.w.main)
                self.assertEqual(self.consultant(a).rule, 'role-edit')

    def test_only_the_role_that_names_them(self):
        a = self.edit(self.path('docs/ops/notes.local.md'), role=None, cwd=self.w.main)
        for mark in ('reviewer', 'test-runner'):
            with self.subTest(mark):
                self.assertEqual(self.decide(a, environ={context.ROLE_ENV: mark}).rule, 'role-edit')

    def test_a_shell_write_to_one_stays_refused(self):
        a = Action('shell', tool='Shell', command='echo x >> docs/ops/notes.local.md', cwd=self.w.main, shell='bash')
        self.assertEqual(self.consultant(a).rule, 'write-jail')


class MissingContent(Base):
    """The guard runs from a kit with no role files, or broken ones: the policy is off for the
    roles it cannot read, and nothing raises."""
    modes = {}

    def test_no_content_folder_is_off_for_every_role(self):
        ctx = self.w.ctx()
        self.assertEqual(kcontent.role_modes(self.w.kit_dir), {})
        for role in ('reviewer', 'test-runner', 'lander', 'worker'):
            with self.subTest(role):
                a = self.edit(os.path.join(self.w.wt, 'CLAUDE.md'), role)
                self.assertIsNone(rolepolicy.mode(a, ctx)[1])
                self.assertEqual(rolepolicy.screen(a, ctx), (None, ctx))
                self.allowed(a)

    def test_a_broken_role_file_is_left_out_and_the_rest_are_read(self):
        write_roles(self.w.kit_dir, {'reviewer': 'read', 'lander': 'lander'})
        folder = os.path.join(self.w.kit_dir, 'content', 'roles')
        for name, data in (('reviewer', b'no front matter\n'), ('tester', role_file('tester', 'telepathy')),
                           ('misnamed', role_file('other', 'read'))):
            with open(os.path.join(folder, name + '.md'), 'wb') as f:
                f.write(data)
        self.assertEqual(kcontent.role_modes(self.w.kit_dir), {'lander': 'lander'})
        self.allowed(self.edit(os.path.join(self.w.wt, 'a.py'), 'reviewer'))
        self.denied(self.edit(os.path.join(self.w.wt, 'a.py'), 'lander'), 'role-edit')

    def test_a_roles_path_that_is_a_file_is_no_role_files(self):
        os.makedirs(os.path.join(self.w.kit_dir, 'content'))
        with open(os.path.join(self.w.kit_dir, 'content', 'roles'), 'w') as f:
            f.write('x')
        self.assertEqual(kcontent.role_modes(self.w.kit_dir), {})
        self.allowed(self.edit(os.path.join(self.w.wt, 'CLAUDE.md'), 'reviewer'))


class KitRoleFiles(unittest.TestCase):
    def test_every_kit_role_file_names_a_mode_the_policy_knows(self):
        modes = kcontent.role_modes(kitroot.root())
        roles = os.listdir(os.path.join(kitroot.root(), 'content', 'roles'))
        self.assertEqual(sorted(modes), sorted(n[:-3] for n in roles if n.endswith('.md')))
        self.assertEqual(set(modes.values()) - set(rolepolicy.MODES), set())


class Rules(Base):
    """rolepolicy.RULES, the plain words tools/agent_view.py shows, against the answers the guard
    gives each mode: a row holds a mode exactly when the guard refuses that mode by it."""
    HOLDERS = {'senior-worker': 'write', 'reviewer': 'read', 'test-runner': 'test', 'lander': 'lander',
               'pm': 'controller'}

    @staticmethod
    def row(modes):
        """The text of the write-jail row over `modes`."""
        return next(t for r, ms, t in rolepolicy.RULES if r == 'write-jail' and ms is modes)

    def test_every_role_rule_the_guard_refuses_by_is_a_row(self):
        import inspect
        said = set(re.findall(r"_deny\('(role-[a-z]+)'", inspect.getsource(rolepolicy)))
        self.assertEqual(said, {r for r, _, _ in rolepolicy.RULES if r.startswith('role-')})
        self.assertEqual(set(self.HOLDERS.values()), set(rolepolicy.MODES))

    def test_each_row_holds_the_modes_the_guard_holds(self):
        for role, m in self.HOLDERS.items():
            texts = [t for _, t in rolepolicy.rules_for(m)]
            held = {r for r, _ in rolepolicy.rules_for(m)}
            with self.subTest(role=role, mode=m):
                edit = self.edit(os.path.join(self.w.wt, 'worker.py'), role)
                if 'role-edit' in held:
                    self.denied(edit, 'role-edit')
                else:
                    self.allowed(edit)
                self.denied(self.shell('Get-Location', role, workdir=self.w.plain), 'role-workdir')
                self.denied(self.shell('python -i', role), 'role-shell')
                self.denied(self.shell(LOCK + ' status --force', role), 'role-lock')
                tool = self.w.ctx().host_profile().mcp_prefix('pm-kit', 'blender') + 'blender_exec'
                exec_ = Action('mcp', tool=tool, cwd=self.w.wt, agent='a1', agent_role=role)
                if 'role-blender' in held:
                    self.denied(exec_, 'role-blender')
                else:
                    self.allowed(exec_)
                write =self.shell('Set-Content -LiteralPath a.txt -Value changed', role)
                if self.row(rolepolicy.READ_ONLY_CHECKOUT) in texts:
                    self.denied(write, 'write-jail')
                else:
                    self.allowed(write)
                ctx = self.w.ctx()
                roots = [r['path'] for r in rolepolicy.context(edit, ctx).config(self.w.wt)
                         .section('guard').get('data_roots') or []]
                self.assertEqual(os.path.join(self.w.wt, 'CLAUDE.md') in roots,
                                 self.row(rolepolicy.OWNER_PATHS_READ_ONLY) in texts)


class ComputedCheckoutReads(Base):
    """git with a computed -C may be a main checkout, so the write jail passes only a plain read
    (rules.git_jail_unknown, rules.git_reads strict). A computed word in a read that has no option
    writing a file still reads; in log, show and diff (--output writes one) it reads only when
    literal text before it keeps it from being an option (rules.strict_dyn_read). Writes stay
    refused, for every session the jail holds (docs/guard-jail-roles.md "Write jail")."""

    # (label, role, environ): two subagents and two marked main sessions
    SESSIONS = (('senior-worker', 'senior-worker', {}), ('reviewer', 'reviewer', {}),
                ('coordinator', None, {context.ROLE_ENV: 'coordinator'}), ('deep-worker', None, {context.ROLE_ENV: 'deep-worker'}))

    def each(self, rows, check):
        for shell, text in rows:
            for label, role, environ in self.SESSIONS:
                with self.subTest(text, shell=shell, session=label):
                    check(self.shell(text, role, shell=shell), environ=dict(environ))

    def test_a_read_with_computed_words_passes(self):
        self.each([('powershell', 'git -C $p log -1 --format="$w %h %cr %s"'),     # observed refused 15:15
                   ('powershell', 'git -C $p rev-parse $ref'),
                   ('powershell', 'git -C $p show --stat "HEAD~$n"'),
                   ('bash', 'git -C "$p" log -1 --format="$w %h"'),
                   ('bash', 'git -C "$p" log --pretty="tformat:%h $w" -3'),
                   ('bash', 'git -C "$p" show --stat "HEAD~$n"'),
                   ('bash', 'git -C "$p" diff "origin/$b" -- "./$f"'),
                   ('bash', 'git -C "$p" rev-parse "$ref"'),
                   ('bash', 'git -C "$p" rev-parse $ref'),
                   ('bash', 'git -C "$p" ls-files "$f"'),
                   ('bash', 'git -C "$p" cat-file -p "$sha"'),
                   ('bash', 'git -C "$p" merge-base HEAD "$b"'),
                   ('bash', 'git -C "$p" rev-list "HEAD..$B"'),
                   ('bash', 'git -C "$p" rev-list --count --end-of-options "$B"..HEAD'),
                   ('bash', 'git -C "$p" ls-tree -r "$SHA"'),
                   # after a literal --end-of-options no word is an option, so any computed words read
                   ('bash', 'git -C "$p" show --end-of-options "$SHA":f'),
                   ('bash', 'git -C "$p" log --end-of-options "$A"..HEAD'),
                   ('bash', 'git -C "$p" diff --end-of-options "$A" "$B"'),
                   ('powershell', 'git -C $p diff --end-of-options $a $b'),
                   ('bash', 'git -C "$p" for-each-ref --format="%(refname)" "$pat"')],
                  lambda a, **kw: self.allowed(a, **kw))

    def test_a_plain_read_still_passes(self):
        self.each([('bash', 'git -C "$p" log --oneline -3'), ('bash', 'git -C "$p" branch --list'),
                   ('powershell', 'git -C $p log -1 --format="%h %cr %s"')],
                  lambda a, **kw: self.allowed(a, **kw))

    def test_a_computed_word_that_may_be_an_option_that_writes_is_refused(self):
        self.each([('bash', 'git -C "$p" log "$R"'),                       # $R may be --output=<file>
                   ('bash', 'git -C "$p" show $sha'),
                   ('bash', 'git -C "$p" diff "--outp$x"'),
                   ('bash', 'git -C "$p" log "--output=$f"'),
                   ('bash', 'git -C "$p" log --format=$w'),                # bash splits it: a second word
                   ('bash', 'git -C "$p" log HEAD~$n'),
                   ('bash', 'git -C "$p" show "$SHA":f'),                   # several or joined words, no pin
                   ('bash', 'git -C "$p" log "$A"..HEAD'),
                   ('bash', 'git -C "$p" diff "$A" "$B"'),
                   ('bash', 'git -C "$p" log "$A" --end-of-options "$B"'),  # $A is before the end of options
                   ('bash', 'git -C "$p" log --output=f --end-of-options "$B"'),
                   ('bash', 'git -C "$p" log --output=f'),
                   ('bash', 'git -C "$p" rev-list "$B"'),                   # rev-list takes --output too
                   ('bash', 'git -C "$p" log --grep --end-of-options "$B"'),  # it is --grep's value
                   ('bash', 'git -C "$p" diff -O --end-of-options "$B"'),
                   ('bash', 'git -C "$p" log \\--grep --end-of-options "$B"'),   # bash passes --grep
                   ('bash', 'git -C "$p" log --grep {,} --end-of-options "$B"'),  # bash drops the empty words
                   ('powershell', "git -C $p log --grep '' --end-of-options $b"),  # PowerShell 5.1 drops ''
                   ('bash', 'git -C "$p" log $"--grep" --end-of-options "$B"'),   # locale quoting
                   ('bash', 'git -C "$p" log {\\--grep,} --end-of-options "$B"'),  # brace member
                   ('bash', 'git -C "$p" log \\--output=f'),                  # bash passes --output=f
                   ('bash', 'git -C "$p" log --format="$(cat f)"'),
                   ('bash', 'git -C "$p" log --format="$w" --output=x.txt'),
                   ('powershell', 'git -C $p log $f'),                      # an array is many arguments
                   ('powershell', 'git -C $p log @f'),                      # a splat is a computed word too
                   ('powershell', 'git -C $p log -1 --format="$w" --outp=x.txt'),
                   # status, describe and branch are not loosened: they may write (an index refresh, a ref)
                   ('bash', 'git -C "$p" status "$f"'),
                   ('bash', 'git -C "$p" describe "$x"'),
                   ('bash', 'git -C "$p" branch --list "$pat"')],
                  lambda a, **kw: self.denied(a, 'unplaced', **kw))

    def test_a_powershell_word_that_runs_on_after_its_closing_quote_is_refused(self):
        # PowerShell ends an argument that opens with a quote at its closing quote: what follows is
        # another argument, which may be --output=<file> (rules.dyn_head)
        self.each([('powershell', 'git -C $p log \'HEAD\'"$f"'), ('powershell', 'git -C $p log "HEAD~"$f'),
                   ('powershell', 'git -C $p show "x$n"\'y\''), ('powershell', 'git -C $p diff "origin/$b""$f"')],
                  lambda a, **kw: self.denied(a, 'unplaced', **kw))
        # a word that opens with bare text runs on through its quotes as one argument
        self.each([('powershell', 'git -C $p log HEAD~"$n"'), ('powershell', 'git -C $p show "HEAD~$n"')],
                  lambda a, **kw: self.allowed(a, **kw))

    def test_a_write_stays_refused(self):
        self.each([('bash', 'git -C "$p" tag "v$n"'),
                   ('bash', 'git -C "$p" branch -c main old'), ('powershell', 'git -C $p branch -c main "$b"'),
                   ('bash', 'git -C "$p" config user.name "$n"')],
                  lambda a, **kw: self.denied(a, 'unplaced', **kw))
        # a symbolic-ref write or a branch rename moves a ref every worktree shares: git-shared-ref
        # holds every session
        self.each([('bash', 'git -C "$p" symbolic-ref HEAD refs/heads/x'),
                   ('bash', 'git -C "$p" branch -m main old'), ('powershell', 'git -C $p branch -m main "$b"')],
                  lambda a, **kw: self.denied(a, 'git-shared-ref', **kw))


setUpModule = W.deny_unplaced           # these pin what the guard cannot place (world.deny_unplaced)
tearDownModule = W.allow_unplaced


if __name__ == '__main__':
    unittest.main()
