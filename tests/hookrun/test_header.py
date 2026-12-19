"""The kit header (kitlib.hookrun.header), its Claude rendering (ADAPTER.context) and the hook entry that
runs it on SessionStart and SubagentStart (boot/hook.py claude <event>)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from hosts.claude.adapter.host import ADAPTER
from kitlib import kitroot
from kitlib.config import owner, user as kuser
from kitlib.git.cmd import Result
from kitlib.hookrun import header
from kitlib.ownerfiles import committed
from kitlib.ownerfiles.apply import AUTHOR as HUB

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENTRY = os.path.join(ROOT, 'boot', 'hook.py')


class HeaderText(unittest.TestCase):
    def test_it_names_the_folder_and_what_kit_and_the_placeholders_mean(self):
        text = header.text('C:\\kits\\pm-kit\\')
        self.assertIn('The kit folder is C:/kits/pm-kit.', text)
        self.assertIn('`<kit>` means that folder', text)
        self.assertIn('`%s "C:/kits/pm-kit/tools/machine_lock.py" status`' % kitroot.python(), text)
        for placeholder in ('`<worktree>`', '`<repo>`', '`<slug>`'):
            self.assertIn(placeholder, text)
        self.assertIn('placeholder', text)

    def test_the_live_command_names_python3_on_linux_and_the_placeholder_example_stays_python(self):
        with mock.patch('kitlib.platform.NAME', 'linux'):
            text = header.text('C:/kits/pm-kit')
        self.assertIn('`python <kit>/tools/machine_lock.py status` is '
                      '`python3 "C:/kits/pm-kit/tools/machine_lock.py" status`', text)
        self.assertIn('`python <kit>/tools/preflight.py -C <worktree>`', text)

    def test_it_says_the_tools_run_from_the_kit_with_C_never_from_a_repo_copy(self):
        text = header.text('C:/k')
        self.assertIn('`python <kit>/tools/preflight.py -C <worktree>`', text)
        self.assertIn('never from a copy in the repository', text)
        self.assertNotIn('`python tools/', text)

    def test_it_names_no_host(self):
        self.assertNotRegex(header.text('/k'), r'(?i)claude|codex|plugin_root')

    def test_it_warns_naming_the_key_while_the_machine_config_sets_no_dev_drive(self):
        # docs/guard-jail-roles.md "Write jail", "Outer bound": dev_drive unset leaves the bound off, said at every start
        # relative, or not an existing folder (the Dev Drive unmounted, a wrong letter): the bound is off too
        missing = os.path.join(ROOT, 'no-such-dev-drive-folder')
        for user in ({'dev_drive': None}, {'dev_drive': '  '}, {}, None, {'dev_drive': 'dev'}, {'dev_drive': missing}):
            with self.subTest(user=user):
                text = header.text('C:/k', user=user)
                self.assertIn('\nWarning: the machine config sets no usable dev_drive', text)
                self.assertIn('docs/kit-json.md "Machine config keys"', text)
        text = header.text('C:/k', user={'dev_drive': ROOT})
        self.assertNotIn('dev_drive', text)
        self.assertTrue(text.endswith(header.RULES[-1]), text)

    def test_it_carries_the_kit_rules_for_every_agent_once(self):
        # the rules' one home: roles and skills cite them (docs/content.md "Kit header")
        text = header.text('C:/k', user={'dev_drive': ROOT})
        self.assertIn('\n'.join(header.RULES), text)
        for rule in ('personal details', 'drive root', 'One write per shell call', 'start time matches',
                     '`REFUSED:` on substance is final', 'never retry, reword or route it round',
                     'skill backlog-ops, "Refusals"', 'never a report file'):
            self.assertEqual(text.count(rule), 1, rule)

    def test_the_warning_and_the_guard_agree_on_whether_the_bound_is_on(self):
        # the header asks the guard's own question (kitlib.guard.jail.dev_root_of), so it warns
        # exactly when the bound has no Dev Drive
        from kitlib.guard import jail
        for value in (None, '', 'dev', os.path.join(ROOT, 'no-such-dev-drive-folder'), ROOT):
            with self.subTest(value=value):
                user = {'dev_drive': value}
                self.assertEqual(header.dev_drive_note(user) is None, jail.dev_root_of(user) is not None)


OWNER = 'owner@example.com'


def rel(group):
    return kuser.GROUPS_DIR + group + '/' + kuser.RULES_NAME


class Ctx(object):
    """A stand-in kitlib.guard.context.Ctx: main_top answers `tops` (cwd -> main checkout, or a
    callable), pm_data_error None, user() `user` (or raises it)."""

    def __init__(self, tops, user=None):
        self.tops, self._user = tops, user

    def main_top(self, cwd):
        return self.tops(cwd) if callable(self.tops) else self.tops.get(cwd)

    def pm_data_error(self, path=None):
        return None

    def user(self):
        if isinstance(self._user, Exception):
            raise self._user
        return self._user


def git(dirty=(), authors=None, raises=(), trailers=None):
    """A fake kitlib.git.cmd.call over the PM repository: every file tracked and committed by the
    owner, except a rel in `dirty` (uncommitted changes), in `authors` (rel -> author email; a hub
    commit with one hub:<id> trailer when it is HUB's, `trailers` its values) or in `raises` (git
    fails for it)."""
    authors = authors or {}

    def run(args, cwd):
        path = args[-1]
        if path in raises:
            return Result(128, b'', 'fatal: bad object')
        if args[0] == 'ls-files':
            out = path
        elif args[0] == 'status':
            out = ' M ' + path if path in dirty else ''
        elif '%H' in args[2]:
            made = (HUB, HUB) if authors.get(path) == HUB[1] else (('x', authors.get(path)),) * 2
            values = trailers if trailers is not None else ['hub:A-5']
            out = '\0'.join(['c' * 40] + [x for pair in made for x in pair] + ['\x01'.join(values)])
        else:
            out = authors.get(path, OWNER)
        return Result(0, out.encode('utf-8'), '')
    return run


class GroupText(unittest.TestCase):
    """header.group_text: the shared rules of the repo's groups, served on the local owner-commit
    check alone (docs/hub-approvals.md "Group rules")."""

    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.pm, self.a, self.b, self.c = (os.path.join(self.base, n) for n in ('pm', 'a', 'b', 'c'))
        for d in (self.pm, self.a, self.b, self.c):
            os.makedirs(d)
        folder = os.path.join(self.pm, kuser.DIR_NAME)
        path = os.path.join(folder, kuser.FILE_NAME)
        self.loc = kuser.Location(kuser.OK, path, None, folder, self.pm, None, None, None, self.base, path)
        self.user = {'guard_repo_groups': {'g': [self.a, self.b], 'other': [self.c]}}
        rules = mock.patch.object(committed, '_rules', return_value=owner.Rules(owner_email=OWNER))
        rules.start()
        self.addCleanup(rules.stop)

    def write(self, group, text):
        full = os.path.join(self.pm, *rel(group).split('/'))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(text)

    def text(self, cwd=None, run=None, user=None, tops=None):
        ctx = Ctx(tops if tops is not None else {self.a: self.a}, user)
        return header.group_text('C:/k', cwd or self.a, user if user is not None else self.user,
                                 run or git(), ctx, self.loc)

    def test_a_member_gets_its_groups_rules(self):
        self.write('g', 'Shared rule one.\n')
        self.assertEqual(self.text(), 'Group rules (g):\nShared rule one.')

    def test_a_linked_worktree_gets_its_main_checkouts_rules(self):
        # the guard's own Ctx.main_top: a worktree answers its main checkout
        from kitlib.guard import context
        from tests import gitfixture
        repo = gitfixture.TempRepo(branch='main')
        self.addCleanup(repo.cleanup)
        wt = repo.worktree('y', 'x/y')
        main = context.Ctx(kit='C:/k', home=self.base).main_top
        self.assertEqual(os.path.normcase(main(wt)), os.path.normcase(repo.root))
        self.write('g', 'Shared.\n')
        user = {'guard_repo_groups': {'g': [repo.root, self.b]}}
        self.assertEqual(self.text(wt, user=user, tops=main), 'Group rules (g):\nShared.')

    def test_a_non_member_no_cwd_or_no_main_checkout_gets_nothing(self):
        self.write('g', 'Shared.\n')
        self.assertEqual(self.text(tops={self.a: self.c}, user={'guard_repo_groups': {'g': [self.a]}}), '')
        self.assertEqual(header.group_text('C:/k', None, self.user, git(), Ctx({}), self.loc), '')
        self.assertEqual(header.group_text('C:/k', '', self.user, git(), Ctx({}), self.loc), '')
        self.assertEqual(self.text(tops={}), '')
        self.assertEqual(self.text(user={}), '')

    def test_nothing_while_the_guard_cannot_tell_the_pm_data_worktree(self):
        # as jail.group_tops: no group at all while Ctx.pm_data_error gives a reason
        self.write('g', 'Shared.\n')
        ctx = Ctx({self.a: self.a})
        ctx.pm_data_error = lambda path=None: 'pm_data does not read'
        self.assertEqual(header.group_text('C:/k', self.a, self.user, git(), ctx, self.loc), '')

    def test_a_fenced_or_unreadable_config_gives_nothing(self):
        self.write('g', 'Shared.\n')
        ctx = Ctx({self.a: self.a}, self.user)
        with mock.patch.object(kuser, 'fenced', return_value=True):
            self.assertEqual(header.group_text('C:/k', self.a, run=git(), ctx=ctx, loc=self.loc), '')
        with mock.patch.object(kuser, 'fenced', return_value=False):
            self.assertEqual(header.group_text('C:/k', self.a, run=git(), ctx=ctx, loc=self.loc),
                             'Group rules (g):\nShared.')
            bad = Ctx({self.a: self.a}, RuntimeError('config does not read'))
            self.assertEqual(header.group_text('C:/k', self.a, run=git(), ctx=bad, loc=self.loc), '')
        # header.text under the test run's own fence: no block, and the header as it was
        self.assertTrue(kuser.fenced())
        self.assertEqual(header.text('C:/k', cwd=self.a), header.text('C:/k'))

    def test_each_failed_local_check_is_a_not_served_line_with_nothing_of_the_file(self):
        self.write('g', 'SECRETISH TEXT\n')
        cases = (('missing', git(), None, '%s is not in %s' % (rel('nope'), self.pm)),
                 ('dirty', git(dirty={rel('g')}), 'g', 'has uncommitted changes'),
                 ('not the owner', git(authors={rel('g'): 'agent@example.com'}), 'g',
                  'someone other than the owner'),
                 ('hub author, two trailers', git(authors={rel('g'): HUB[1]}, trailers=['hub:A-1', 'hub:A-2']),
                  'g', 'someone other than the owner'))
        for label, run, group, said in cases:
            with self.subTest(label):
                name = group or 'nope'
                user = {'guard_repo_groups': {name: [self.a]}}
                got = self.text(run=run, user=user)
                self.assertTrue(got.startswith('Group rules (%s) not served: ' % name), got)
                self.assertIn(said, got)
                self.assertTrue(got.endswith('; tell the owner'), got)
                self.assertNotIn('SECRETISH', got)
                self.assertNotIn('\n', got)

    def test_a_bad_group_name_is_not_served_and_never_read(self):
        got = self.text(user={'guard_repo_groups': {'../g\nInjected': [self.a]}})
        self.assertTrue(got.startswith("Group rules ('../g\\nInjected') not served: not a usable group name"), got)
        self.assertNotIn('\n', got)

    def test_two_groups_come_in_name_order(self):
        self.write('zeta', 'Z rules.\n')
        self.write('alpha', 'A rules.\n')
        user = {'guard_repo_groups': {'zeta': [self.a], 'alpha': [self.a, self.b], 'other': [self.c]}}
        self.assertEqual(self.text(user=user), 'Group rules (alpha):\nA rules.\nGroup rules (zeta):\nZ rules.')

    def test_a_hub_applied_commit_is_served_and_no_hub_is_asked(self):
        self.write('g', 'Applied.\n')
        run = git(authors={rel('g'): HUB[1]})
        with mock.patch.object(committed, 'problem', wraps=committed.problem) as check:
            self.assertEqual(self.text(run=run), 'Group rules (g):\nApplied.')
        self.assertEqual(check.call_count, 1)
        self.assertIsNone(check.call_args.kwargs['confirm'])

    def test_one_group_that_raises_is_its_own_line_and_the_next_is_still_served(self):
        self.write('a', 'A.\n')
        self.write('b', 'B.\n')
        user = {'guard_repo_groups': {'a': [self.a], 'b': [self.a]}}
        got = self.text(run=git(raises={rel('a')}), user=user)
        self.assertEqual(got, 'Group rules (a) not served: could not check: RuntimeError; tell the owner\n'
                              'Group rules (b):\nB.')

    def test_the_cap_holds_the_whole_block(self):
        cap = header.GROUP_RULES_MAX
        self.write('a', 'x' * (cap - 100))
        self.write('b', 'y' * 500)                     # would pass the cap after a
        user = {'guard_repo_groups': {'a': [self.a], 'b': [self.a]}}
        got = self.text(user=user)
        self.assertLessEqual(len(got), cap)
        self.assertTrue(got.startswith('Group rules (a):\n' + 'x' * (cap - 100)))
        self.assertTrue(got.split('\n')[-1].startswith('Group rules (b) not served: '), got[-200:])
        self.assertNotIn('y', got.split('\n')[-1].split('not served')[1])
        # one file alone over the cap is its not-served line
        self.write('a', 'x' * cap)
        got = self.text(user={'guard_repo_groups': {'a': [self.a]}})
        self.assertEqual(got, 'Group rules (a) not served: over the cap of %d characters for all group '
                              'rules; tell the owner' % cap)
        # many groups with long reasons: reasons cut short, later groups dropped, never past the cap
        names = ['g%03d' % i for i in range(200)]
        got = self.text(run=git(dirty={rel(n) for n in names}),
                        user={'guard_repo_groups': {n: [self.a] for n in names}})
        self.assertLessEqual(len(got), cap)
        self.assertIn('Group rules (g000) not served: ', got)
        self.assertNotIn('Group rules (g199)', got)

    def test_header_text_appends_the_block_for_cwd(self):
        with mock.patch.object(header, 'group_text', return_value='Group rules (g):\nX.') as block:
            got = header.text('C:/k', user={'dev_drive': ROOT}, cwd='C:/r')
        self.assertTrue(got.endswith('\n'.join(header.RULES) + '\nGroup rules (g):\nX.'), got)
        block.assert_called_once_with('C:/k', 'C:/r', {'dev_drive': ROOT})

    def test_the_header_with_its_group_block_stays_under_the_hosts_cap(self):
        # docs/content.md "Kit header": Claude Code's 10,000-character hook-output cap; a margin of
        # at least 4,000 for the dynamic lines (dev-drive note, agent start block, Codex's lines)
        from hosts.codex.adapter import start
        fixed = len(header.text('C:/k', user={'dev_drive': ROOT})) + header.GROUP_RULES_MAX + len(start.CHILD_NOTE)
        self.assertLessEqual(fixed + 4000, 10000, fixed)


class ClaudeContext(unittest.TestCase):
    def test_session_and_subagent_start_carry_additional_context(self):
        for event in ('SessionStart', 'SubagentStart'):
            text, code = ADAPTER.context(event, 'hello')
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(text), {'hookSpecificOutput': {'hookEventName': event,
                                                                       'additionalContext': 'hello'}})
            self.assertTrue(text.endswith('\n'))
        self.assertEqual(ADAPTER.context('SessionStart', None), ('', 0))
        with self.assertRaises(ValueError):
            ADAPTER.context('PreToolUse', 'x')

    def test_a_tool_event_carries_context_beside_the_rendered_answer(self):
        from kitlib.host import Decision
        text = ADAPTER.tool_context('PreToolUse', 'hello', '')
        self.assertEqual(json.loads(text), {'hookSpecificOutput': {'hookEventName': 'PreToolUse',
                                                                   'additionalContext': 'hello'}})
        self.assertTrue(text.endswith('\n'))
        self.assertEqual(ADAPTER.tool_context('PreToolUse', '', ''), '')
        with self.assertRaises(ValueError):
            ADAPTER.tool_context('SessionStart', 'x', '')
        for verdict in ('deny', 'ask'):         # the decision and the reason stay as render wrote them
            d = Decision(verdict, 'r', 'why Instead: x [kit guard: rule=r role=main]')
            rendered = ADAPTER.render('PreToolUse', d)[0]
            got = json.loads(ADAPTER.tool_context('PreToolUse', 'hello', rendered))['hookSpecificOutput']
            want = json.loads(rendered)['hookSpecificOutput']
            self.assertEqual(got.pop('additionalContext'), 'hello')
            self.assertEqual(got, want)
        warned = '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "warn"}}\n'
        self.assertEqual(json.loads(ADAPTER.tool_context('PreToolUse', 'hello', warned)),
                         {'hookSpecificOutput': {'hookEventName': 'PreToolUse',
                                                 'additionalContext': 'warn\nhello'}})


class Entry(unittest.TestCase):
    def run_entry(self, *args, payload=None, **env):
        # No PM_KIT_ROLE either: a SubagentStart with no agent_id reads the role from the mark, and
        # this case wants the plain hook whatever session runs the tests.
        environ = {k: v for k, v in os.environ.items()
                   if k not in ('PM_KIT_ROOT', 'PM_KIT_ROLE')}
        environ.update(env)
        stdin = {'input': json.dumps(payload)} if payload is not None else {'stdin': subprocess.DEVNULL}
        return subprocess.run([sys.executable, ENTRY, 'claude'] + list(args), capture_output=True, text=True,
                              encoding='utf-8', env=environ, timeout=60, **stdin)

    def test_a_dispatched_kit_agent_gets_the_header_then_the_agent_start_block(self):
        # The whole path, nothing mocked: boot/hook.py -> hookrun -> the Claude adapter's start_text
        # -> kitlib.agentstart, on a worktree of a repository built on disk.
        from tests import gitfixture
        repo = gitfixture.TempRepo(branch='main')
        self.addCleanup(repo.cleanup)
        repo.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        head = repo.git('rev-parse', '--short', 'HEAD')
        wt = repo.worktree('y', 'x/y')
        r = self.run_entry('SubagentStart', payload={
            'hook_event_name': 'SubagentStart', 'cwd': wt, 'session_id': 's',
            'agent_id': 'a1', 'agent_type': 'pm-kit:worker'})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)['hookSpecificOutput']
        self.assertEqual(out['hookEventName'], 'SubagentStart')
        text = out['additionalContext']
        self.assertTrue(text.startswith(header.text(ROOT) + '\nAgent start (worker): '), text)
        self.assertIn('\n- checkout  worktree ', text)
        self.assertIn('| branch x/y @ %s' % head, text)
        self.assertNotIn('could not check', text)

    def test_each_event_gets_the_header_for_this_kit(self):
        for event in ('SessionStart', 'SubagentStart'):
            r = self.run_entry(event)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = json.loads(r.stdout)['hookSpecificOutput']
            self.assertEqual(out['hookEventName'], event)
            self.assertEqual(out['additionalContext'], header.text(ROOT))

    def test_a_kit_that_will_not_boot_is_said_in_plain_text(self):
        r = self.run_entry('SessionStart', PM_KIT_ROOT='relative')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith('PM kit: the kit did not load: BootError:'), r.stdout)


if __name__ == '__main__':
    unittest.main()
