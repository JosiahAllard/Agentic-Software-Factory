"""kitlib.coordinatorstart.configcheck: the machine config's session-start lines: the leftover home
file, a missing or unreadable pointer, and the integrity line (a file never committed, dirty, or
last committed by someone other than the owner, unless the hub answers that it applied an owner
approval there); no line at all when all is well. Every case runs on
a temp home; this module puts the real check back over the package's stub
(tests/coordinatorstart/__init__.py stub_config_lines). Where the start texts print it is
tests/coordinatorstart/test_machine_config.py and tests/hoststart/test_machine_config_check.py.
Moved from tests/pmstart/test_config_check.py."""
import os
import unittest
from unittest import mock

from kitlib.config import owner
from kitlib.config import user as kuser
from kitlib.coordinatorstart import configcheck
from kitlib.git.cmd import Result
from kitlib.hubclient import client as hubclient
from kitlib.ownerfiles.apply import AUTHOR as HUB
from tests import coordinatorstart as tcs
from tests import gitfixture
from tests import home as khome

OWNER = 'owner@example.com'
OTHER = 'agent@example.com'
REL = '.pm-kit/config.json'
SHA = 'c' * 40


def setUpModule():
    """The real check over the package's stub."""
    p = mock.patch.object(configcheck, 'lines', tcs.REAL_CONFIG_LINES)
    p.start()
    unittest.addModuleCleanup(p.stop)


def git(status='', author=OWNER, tracked=REL, rc=0, trailers=None, made=(HUB, HUB), groups=''):
    """A fake kitlib.git.cmd.call: `groups` for the ls-files of the group rules folder (none by
    default), `tracked` for any other ls-files, `status` for status --porcelain,
    `author` for log -1, and for the log of the last commit's maker and trailers C (SHA), its
    author and committer `made` (two (name, email) pairs, the hub's by default) and the values
    `trailers` (a list) when given."""
    calls = []

    def run(args, cwd):
        calls.append((list(args), cwd))
        if rc:
            return Result(rc, b'', 'fatal: not a git repository')
        out = {'ls-files': tracked, 'status': status}.get(args[0], author)
        if args == ['ls-files', '--', kuser.GROUPS_DIR]:
            out = groups
        if trailers is not None and args[:2] == ['log', '-1'] and '%H' in args[2]:
            out = '\0'.join([SHA] + [x for pair in made for x in pair] + ['\x01'.join(trailers)]) + '\n'
        return Result(0, out.encode('utf-8'), '')
    run.calls = calls
    return run


def commit(pm, email, message='machine config', name='someone'):
    """Commit the PM repository's config.json as `name` <`email`>, author and committer (the
    fixture's git)."""
    for args in (['add', REL], ['-c', 'user.name=' + name, '-c', 'user.email=' + email,
                                'commit', '-q', '-m', message]):
        r = gitfixture.own_git(args, pm)
        if r.returncode:
            raise AssertionError('git %s: %s' % (args, r.stderr))


class ConfigCheckCase(unittest.TestCase):
    def setUp(self):
        self.home = khome.temp_home(self)
        self.folder = khome.machine_config(self.home, {'owner_email': OWNER}, case=self)
        self.pm = os.path.dirname(self.folder)
        self.rules = owner.Rules(owner_email=OWNER)

    def leave(self, name=kuser.DIR_NAME):
        """A machine config file left in the home folder's `name` folder; its path."""
        d = os.path.join(self.home, name)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, kuser.FILE_NAME)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('{}')
        return path

    def lines(self, run=None, rules=None):
        return configcheck.lines(kuser.locate(self.home), run or git(), rules or self.rules)


class LinesTest(ConfigCheckCase):
    def test_a_clean_setup_prints_nothing(self):
        run = git()
        self.assertEqual(configcheck.lines(kuser.locate(self.home), run, self.rules), [])
        self.assertEqual([c[0] for c in run.calls],
                         [['ls-files', '--', REL], ['status', '--porcelain', '--', REL],
                          ['log', '-1', '--format=%ae', '--', REL], ['ls-files', '--', kuser.GROUPS_DIR]])
        self.assertTrue(all(os.path.normcase(c[1]) == os.path.normcase(self.pm) for c in run.calls))

    def test_a_config_file_left_in_the_home_folder_is_named_with_its_remove_command(self):
        left = self.leave()
        (line,) = self.lines()
        self.assertIn('a copy is still in the home folder (%s)' % left, line)
        self.assertIn("Remove-Item -LiteralPath '%s'" % left, line)

    def test_the_home_folder_without_a_config_file_is_no_leftover(self):
        os.makedirs(os.path.join(self.home, kuser.DIR_NAME, 'hub'))
        self.assertEqual(self.lines(), [])

    def test_a_leftover_and_a_dirty_file_are_two_lines(self):
        self.leave()
        out = self.lines(git(status=' M ' + REL))
        self.assertEqual(len(out), 2, out)
        self.assertIn('a copy is still in the home folder', out[0])
        self.assertIn('has uncommitted changes', out[1])

    def test_a_dirty_file_is_a_loud_line(self):
        (line,) = self.lines(git(status=' M ' + REL))
        self.assertEqual(line, configcheck.DIRTY % (kuser.locate(self.home).display(), self.pm, REL))

    def test_an_untracked_file_was_never_committed(self):
        run = git(tracked='')
        (line,) = self.lines(run)
        self.assertIn('was never committed', line)
        self.assertEqual([c[0] for c in run.calls], [['ls-files', '--', REL], ['ls-files', '--', kuser.GROUPS_DIR]])

    def test_a_tracked_file_with_no_commit_was_never_committed(self):
        (line,) = self.lines(git(author=''))
        self.assertIn('was never committed', line)

    def test_another_author_is_a_loud_line_that_never_names_an_address(self):
        (line,) = self.lines(git(author=OTHER))
        self.assertIn('someone other than the owner', line)
        for out in (self.lines(git(author=OTHER)), self.lines(git(author=OTHER), owner.Rules()),
                    self.lines(git(author=OTHER, status=' M ' + REL))):
            self.assertTrue(out)
            for l in out:
                self.assertNotIn(OTHER, l)
                self.assertNotIn(OWNER, l)
                self.assertNotIn('@', l)

    def test_an_unknown_owner_is_said_not_guessed(self):
        (line,) = self.lines(git(), owner.Rules())
        self.assertIn("cannot check", line)
        self.assertIn("identity is not configured", line)

    def test_no_config_file_in_the_pm_repository_prints_nothing(self):
        loc = kuser.locate(self.home)
        os.remove(loc.path)
        loc = kuser.locate(self.home)
        self.assertEqual(loc.state, kuser.OK)
        self.assertEqual(configcheck.lines(loc, git(tracked='')), [])

    def test_a_tracked_file_that_was_deleted_is_a_change(self):
        loc = kuser.locate(self.home)
        os.remove(loc.path)
        (line,) = configcheck.lines(kuser.locate(self.home), git(status=' D ' + REL), self.rules)
        self.assertIn('has uncommitted changes', line)

    def test_an_apostrophe_in_the_leftover_path_is_doubled_in_the_remove_command(self):
        left = os.path.join(self.home, "it's", kuser.FILE_NAME)
        loc = kuser.locate(self.home)._replace(leftover=left)
        (line,) = configcheck.lines(loc, git(), self.rules)
        self.assertIn("Remove-Item -LiteralPath '%s')" % left.replace("'", "''"), line)
        self.assertIn('home folder (%s)' % left, line)

    def test_the_integrity_lines_are_the_owner_commit_checks_with_the_prefix(self):
        from kitlib.ownerfiles import committed
        for name in ('DIRTY', 'NOT_OWNER', 'NEVER', 'NO_OWNER'):
            self.assertEqual(getattr(configcheck, name), configcheck.PREFIX + getattr(committed, name))
        self.assertEqual((configcheck.NOT_APPLIED, configcheck.TRAILERS),
                         (committed.NOT_APPLIED, committed.TRAILERS))

    def test_git_failing_keeps_the_leftover_line(self):
        self.leave()
        out = self.lines(git(rc=128))
        self.assertIn('a copy is still in the home folder', out[0])
        self.assertTrue(out[1].startswith('could not check machine_config: RuntimeError'), out)
        self.assertEqual(len(out), 2, out)          # the group rules' check is not said again


class GroupRulesTest(ConfigCheckCase):
    """The advisory line for each group rules file the PM repository tracks: the same owner-commit
    check as the integrity line, the hub asked (docs/hub-approvals.md "Group rules")."""
    RULES = kuser.GROUPS_DIR + 'retribution/' + kuser.RULES_NAME

    def check(self, answer, author=None, listed=None):
        hub = Hub(answer)
        listed = listed if listed is not None else self.RULES + '\n'
        run = git(author=author or HUB[1], tracked=REL, trailers=['hub:A-9'], groups=listed)
        with mock.patch('kitlib.ownerfiles.committed.problem', wraps=self.owned(run)) as checked:
            out = configcheck.lines(kuser.locate(self.home), run, self.rules, hub)
        return out, hub.calls, [c.args[1] for c in checked.call_args_list]

    def owned(self, run):
        """committed.problem where config.json is the owner's: the fake git answers one author."""
        from kitlib.ownerfiles import committed
        real = committed.problem

        def problem(pm, rel, shown, run_, rules=None, confirm=None):
            return None if rel == REL else real(pm, rel, shown, run_, rules, confirm)
        return problem

    def test_a_rules_file_the_hub_does_not_take_is_a_group_rules_line(self):
        out, calls, checked = self.check({'ok': True, 'valid': False, 'why': 'not signed'})
        (line,) = out
        self.assertTrue(line.startswith(configcheck.GROUP_PREFIX), line)
        self.assertIn('someone other than the owner', line)
        self.assertIn('the hub does not take it as its apply of hub:A-9: not signed', line)
        self.assertEqual([c[0] for c in calls], ['/approvals/A-9/applied'])
        self.assertEqual(checked, [REL, self.RULES])

    def test_one_the_hub_takes_gives_no_line(self):
        out, calls, _ = self.check({'ok': True, 'valid': True, 'why': ''})
        self.assertEqual((out, len(calls)), ([], 1))

    def test_an_owners_commit_asks_no_hub(self):
        out, calls, _ = self.check(AssertionError('not asked'), author=OWNER)
        self.assertEqual((out, calls), ([], []))

    def test_only_a_groups_rules_file_is_checked(self):
        listed = '\n'.join([kuser.GROUPS_DIR + 'notes.md', kuser.GROUPS_DIR + 'g/other.md',
                             kuser.GROUPS_DIR + 'g/deep/' + kuser.RULES_NAME]) + '\n'
        out, calls, checked = self.check(AssertionError('not asked'), listed=listed)
        self.assertEqual((out, calls, checked), ([], [], [REL]))

    def test_git_failing_for_the_groups_is_its_own_line(self):
        run = git(groups='')

        def failing(args, cwd):
            if args == ['ls-files', '--', kuser.GROUPS_DIR]:
                return Result(128, b'', 'fatal: bad')
            return run(args, cwd)
        (line,) = configcheck.lines(kuser.locate(self.home), failing, self.rules)
        self.assertTrue(line.startswith('could not check the group rules: RuntimeError'), line)


class Hub(object):
    """A stand-in hub client: GET answers `answer` (or raises it), each call recorded."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def get(self, path, role, query=None):
        self.calls.append((path, role, query))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class HubAppliedTest(ConfigCheckCase):
    """A last commit not the owner's, read by the hub: a commit made by the hub's apply.AUTHOR
    (author and committer) with one Owner-Approval value hub:<id> is asked about (GET
    /approvals/<id>/applied), anything else is NOT_OWNER without a call."""

    def check(self, trailers, answer, made=(HUB, HUB)):
        hub = Hub(answer)
        out = configcheck.lines(kuser.locate(self.home),
                                git(author=HUB[1], trailers=trailers, made=made), self.rules, hub)
        return out, hub.calls

    def test_a_commit_the_hub_says_it_applied_gives_no_line(self):
        out, calls = self.check(['hub:A-12'], {'ok': True, 'valid': True, 'why': ''})
        self.assertEqual(out, [])
        self.assertEqual(calls, [('/approvals/A-12/applied', hubclient.AGENT, {'commit': SHA})])

    def test_no_trailer_two_or_another_kind_is_not_the_owners_with_no_call(self):
        for trailers in ([], ['hub:A-1', 'hub:A-2'], ['A-1'], ['hub:'], ['owner']):
            with self.subTest(trailers=trailers):
                (line,), calls = self.check(trailers, {'ok': True, 'valid': True, 'why': ''})
                self.assertIn('someone other than the owner', line)
                self.assertEqual(calls, [])

    def test_a_hub_trailer_on_a_commit_the_hub_did_not_make_is_not_the_owners_with_no_call(self):
        other = ('someone', OTHER)
        for made in ((other, other), (HUB, other), (other, HUB)):
            with self.subTest(made=made):
                (line,), calls = self.check(['hub:A-8'], {'ok': True, 'valid': True, 'why': ''}, made)
                self.assertIn('someone other than the owner', line)
                self.assertNotIn('@', line)
                self.assertEqual(calls, [])

    def test_the_hubs_why_is_said_when_it_does_not_take_the_commit(self):
        (line,), _ = self.check(['hub:A-3'], {'ok': True, 'valid': False, 'why': 'not signed'})
        self.assertIn('someone other than the owner', line)
        self.assertTrue(line.endswith(configcheck.NOT_APPLIED % ('A-3', 'not signed')), line)

    def test_a_hub_that_cannot_be_asked_is_said_not_guessed(self):
        (line,), _ = self.check(['hub:A-4'], ConnectionRefusedError('no listener'))
        self.assertIn('cannot check', line)
        self.assertIn('ConnectionRefusedError: no listener', line)

    def test_this_machines_hub_is_asked_with_the_start_parts_timeout(self):
        from kitlib.coordinatorstart.parts import PART_TIMEOUT
        from kitlib.hubclient import settings
        hub = Hub({'valid': True})
        with mock.patch.object(settings, 'load', return_value=mock.Mock(port=4321)), \
                mock.patch.object(hubclient, 'Client', return_value=hub) as made:
            self.assertEqual(configcheck._confirm(None, 'A-7', SHA), {'valid': True})
        made.assert_called_once_with(4321, timeout=PART_TIMEOUT)
        self.assertEqual(hub.calls, [('/approvals/A-7/applied', hubclient.AGENT, {'commit': SHA})])


class RealGitTest(ConfigCheckCase):
    """The check's own defaults: the PM repository's git (the fixture's) and its owner rules."""

    def test_never_committed_then_clean_then_dirty_then_another_author(self):
        loc = kuser.locate(self.home)
        (line,) = configcheck.lines(loc)
        self.assertEqual(line, configcheck.NEVER % loc.display())
        commit(self.pm, OWNER)
        self.assertEqual(configcheck.lines(loc), [])
        with open(loc.path, 'a', encoding='utf-8') as fh:
            fh.write(' ')
        (line,) = configcheck.lines(loc)
        self.assertIn('has uncommitted changes', line)
        commit(self.pm, OTHER)
        (line,) = configcheck.lines(loc)
        self.assertIn('someone other than the owner', line)
        self.assertNotIn('@', line)

    def test_the_trailer_of_the_last_commit_is_what_the_hub_is_asked_about(self):
        loc = kuser.locate(self.home)
        commit(self.pm, HUB[1], 'group\n\nOwner-Approval: hub:A-6\n', name=HUB[0])
        sha = gitfixture.own_git(['rev-parse', 'HEAD'], self.pm).stdout.strip()
        hub = Hub({'ok': True, 'valid': True, 'why': ''})
        self.assertEqual(configcheck.lines(loc, client=hub), [])
        self.assertEqual(hub.calls, [('/approvals/A-6/applied', hubclient.AGENT, {'commit': sha})])


class PointerTest(unittest.TestCase):
    def setUp(self):
        self.home = khome.temp_home(self)

    def test_no_pointer_and_no_home_file_names_machine_setup(self):
        loc = kuser.locate(self.home)
        self.assertEqual(loc.state, kuser.NONE)
        self.assertEqual(configcheck.lines(loc, git()), [configcheck.NO_POINTER])
        self.assertIn('--pm-repo', configcheck.NO_POINTER)

    def test_an_unmoved_config_says_why_and_runs_no_git(self):
        d = os.path.join(self.home, kuser.DIR_NAME)
        os.makedirs(d)
        with open(os.path.join(d, kuser.FILE_NAME), 'w', encoding='utf-8') as fh:
            fh.write('{}')
        loc = kuser.locate(self.home)
        self.assertEqual(loc.state, kuser.UNMOVED)
        run = git()
        (line,) = configcheck.lines(loc, run)
        self.assertEqual(line, configcheck.UNREADABLE % loc.error)
        self.assertEqual(run.calls, [])

    def test_a_bad_pointer_says_why(self):
        with mock.patch.dict(os.environ, {khome.PM_REPO_FENCE_ENV: os.path.join(self.home, 'nope')}):
            kuser.forget()
            self.addCleanup(kuser.forget)
            loc = kuser.locate(self.home)
            self.assertEqual(loc.state, kuser.BAD)
            (line,) = configcheck.lines(loc, git())
        self.assertTrue(line.startswith('machine config: cannot be read: '), line)
        self.assertIn('pointer', line)


if __name__ == '__main__':
    unittest.main()
