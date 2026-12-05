"""kitlib.coordinatorstart.repochecks: the coordinator start's checks of its own repository (memory,
allow_rules, worktree_sweep), the owner's eng_review flags, and context() printing them with the hub
machine check's line. Temp folders and scratch repositories only; every reader of this machine (the
task scheduler, the plugin settings, the hub) is faked.

Moved here from tests/pmstart (the PM checklist is gone): test_allow_rules_check, the memory and
eng_review cases of test_pmstart, and the worktree-sweep check cases of
tests/machinesetup/test_worktree_sweep_task.py (PmStartCheck). The PM repository's memory and
pm_start.memory_dir cases and the checklist-wiring cases went with the checklist; the
shared-task-name case is WorktreeSweepTest's, for the one repository the start checks."""
import json
import os
import tempfile
import types
import unittest
from unittest import mock

from kitlib import coordinatorstart, kitroot
from kitlib.coordinatorstart import parts, repochecks
from kitlib.launcher import settings as lsettings
from kitlib.machinesetup import memory as kmemory
from kitlib.pluginsource import export as plugin_export, layout as plugin_layout
from kitlib.schedtask import read as taskread
from kitlib.worktree import task as T
from tests import gitfixture
from tests.coordinatorstart.test_coordinatorstart import NOW, idle_status, reader
from tests.home import no_machine_owner
from tests.machinesetup.test_worktree_sweep_task import GONE, THERE, sweep_task

CUR, OLD = '0123456789ab', 'aaaaaaaaaaaa'
GONE_SHA = 'bbbbbbbbbbbb'


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data))


class MemoryTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.a = os.path.join(d.name, 'a')
        os.makedirs(self.a)

    def test_a_repo_with_the_key_has_no_line_and_one_without_has_the_command(self):
        seen = []

        def check(path, label=None):
            seen.append((path, label))
            return None if label == 'ok' else 'memory (%s): add autoMemoryDirectory: python x' % label
        self.assertEqual(repochecks.memory(self.a, 'ok', check=check), [])
        self.assertEqual(repochecks.memory(self.a, 'b', check=check),
                         ['memory (b): add autoMemoryDirectory: python x'])
        self.assertEqual(seen, [(self.a, 'ok'), (self.a, 'b')])

    def test_a_missing_folder_is_a_could_not_check_line(self):
        gone = os.path.join(self.a, 'gone')
        self.assertEqual(repochecks.memory(gone, 'g', check=lambda p, label=None: 1 / 0),
                         ['could not check memory (g): no repository folder %s' % gone])


class AllowRulesTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = os.path.join(d.name, 'export')
        for sha in (CUR, OLD):
            write(os.path.join(self.root, sha, plugin_layout.MARKER), {'sha': sha})
        plugin_export.write_marketplace(self.root, CUR)
        self.settings = plugin_layout.Settings(self.root, False, 'origin')
        self.repo = os.path.join(d.name, 'repo')
        os.makedirs(self.repo)
        self.slash = self.root.replace('\\', '/')

    def rule(self, sha, sep='/'):
        return 'Bash(python %s%s%s/tools/land.py -C Y:/repo * --expect-tip * --submit)' % (
            self.root if sep == '\\' else self.slash, sep, sha)

    def check(self, path=None):
        return repochecks.allow_rules(path or self.repo, 'alpha', settings=self.settings)

    def local(self, data):
        write(kmemory.local_path(self.repo), data)

    def test_current_hash_is_silent(self):
        self.local({'permissions': {'allow': [self.rule(CUR)], 'deny': [self.rule(CUR)]}})
        self.assertEqual(self.check(), [])

    def test_gone_hash_is_a_line_with_count_and_command(self):
        self.local({'permissions': {'allow': [self.rule(GONE_SHA), self.rule(GONE_SHA, '\\'), self.rule(CUR)],
                                    'ask': [self.rule(GONE_SHA).upper().replace(GONE_SHA.upper(), GONE_SHA)]}})
        self.assertEqual(self.check(), [
            'allow rules (alpha): %s names plugin export %s (gone) in 3 rule(s); the current export is %s: '
            '%s prints the land lines to paste; any other rule naming the old export needs its hash changed '
            'by hand (owner)' % (kmemory.local_rel(), GONE_SHA, CUR, kitroot.command('allow_rules', self.repo))])

    def test_not_current_hash_is_a_line(self):
        write(kmemory.settings_path(self.repo), {'permissions': {'deny': [self.rule(OLD)]}})
        got = self.check()
        self.assertEqual(len(got), 1)
        self.assertIn('%s names plugin export %s (not current) in 1 rule(s)' % (kmemory.settings_rel(), OLD), got[0])

    def test_gone_and_not_current_are_separate_lines(self):
        self.local({'permissions': {'allow': [self.rule(OLD), self.rule(GONE_SHA)]}})
        got = self.check()
        self.assertEqual(len(got), 2)
        self.assertIn('(gone)', got[0])
        self.assertIn('(not current)', got[1])

    def test_unreadable_file_is_a_could_not_check_line(self):
        self.local('{not json')
        got = self.check()
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith('could not check allow_rules (alpha): %s: ' % kmemory.local_rel()), got)

    def test_missing_file_is_silent(self):
        self.assertEqual(self.check(), [])

    def test_missing_repo_folder_is_a_could_not_check_line(self):
        gone = os.path.join(self.repo, 'gone')
        self.assertEqual(repochecks.allow_rules(gone, 'g', settings=self.settings),
                         ['could not check allow_rules (g): no repository folder %s' % gone])

    def test_non_kit_path_is_ignored(self):
        self.local({'permissions': {'allow': ['Bash(python Q:/other/%s/tools/land.py *)' % GONE_SHA,
                                              'Bash(python %s/%sx/tools/land.py)' % (self.slash, GONE_SHA),
                                              'Read(%s/%s/**)' % (self.slash, CUR)]}})
        self.assertEqual(self.check(), [])

    def test_no_plugin_settings_checks_nothing(self):
        self.local({'permissions': {'allow': [self.rule(GONE_SHA)]}})
        with mock.patch.object(plugin_layout, 'load', lambda *a, **k: None):
            self.assertEqual(repochecks.allow_rules(self.repo, 'alpha'), [])


class WorktreeSweepTest(unittest.TestCase):
    """worktree_sweep with its readers given (moved from test_worktree_sweep_task PmStartCheck)."""

    def setUp(self):
        no_machine_owner(self)
        self.repo = gitfixture.TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.root)
        self.task = T.task_name(os.path.basename(self.main))
        self.exports = tempfile.mkdtemp(prefix='wsweep-coord-exports-')
        self.addCleanup(gitfixture.rmtree, self.exports)
        write(os.path.join(self.exports, THERE, plugin_layout.MARKER), {'commit': 'y'})
        self.settings = plugin_layout.Settings(self.exports, False, 'origin')

    def lines(self, tasks, path=None, plugin=None, repos=None):
        def read():
            if isinstance(tasks, Exception):
                raise tasks
            return tasks
        return repochecks.worktree_sweep(path or self.repo.root, 'demo', read=read,
                                         plugin=plugin or (lambda: self.settings),
                                         repos=repos or (lambda: {}))

    def test_a_missing_task(self):
        self.assertEqual(self.lines([]), [
            "worktree sweep task %s (demo) is not registered: machine_setup.py --apply registers it "
            "(the owner's act)" % self.task])

    def test_a_task_on_a_removed_export(self):
        tasks = [sweep_task(os.path.basename(self.main), os.path.join(self.exports, GONE), self.main)]
        self.assertEqual(self.lines(tasks), [
            "worktree sweep task %s (demo) runs from a removed plugin export %s: machine_setup.py --apply "
            "registers it again (the owner's act)" % (self.task, GONE)])

    def test_current_tasks_give_no_line(self):
        tasks = [sweep_task(os.path.basename(self.main), os.path.join(self.exports, THERE), self.main),
                 sweep_task('unrelated', 'C:\\kit', 'C:\\x')]
        self.assertEqual(self.lines(tasks), [])

    def test_no_plugin_settings_or_a_bad_one_checks_presence_only(self):
        tasks = [sweep_task(os.path.basename(self.main), os.path.join(self.exports, GONE), self.main)]
        self.assertEqual(self.lines(tasks, plugin=lambda: None), [])

        def bad():
            raise ValueError('bad plugin config')
        self.assertEqual(self.lines(tasks, plugin=bad), [])

    def test_a_task_list_that_cannot_be_read(self):
        self.assertEqual(self.lines(RuntimeError('schtasks broke')), [
            "could not check the worktree sweep task (demo): RuntimeError: schtasks broke"])

    def test_repositories_that_take_one_name_are_flagged_together(self):
        # red first: a shared name got the "--apply registers it" hint, which registers it for none
        mains = []
        for _ in range(2):
            repo = gitfixture.TempRepo()
            self.addCleanup(repo.cleanup)
            write(os.path.join(repo.root, '.kit.json'), {'repo': {'name': 'same'}})
            mains.append(os.path.normpath(os.path.realpath(repo.root)))
        tasks = [sweep_task('same', 'C:\\kit', mains[0])]          # one of them registered it by hand
        launcher = {'one': mains[0], 'two': mains[1], 'demo': self.repo.root,
                    'gone': os.path.join(self.exports, 'no-repo')}
        shared = ("worktree sweep task same-worktree-sweep is shared: one (%s), two (%s) take that one "
                  "name, so machine_setup.py registers it for none; give each its own repo.name in "
                  ".kit.json" % tuple(mains))
        for path in mains:
            self.assertEqual(self.lines(tasks, path=path, repos=lambda: launcher), [shared])
        # the repository the start checks need not be in launcher.repos to share its name
        self.assertEqual(self.lines([], path=mains[1], repos=lambda: {'one': mains[0]}), [
            "worktree sweep task same-worktree-sweep is shared: one (%s), demo (%s) take that one name, so "
            "machine_setup.py registers it for none; give each its own repo.name in .kit.json" % tuple(mains)])
        # its own name stays its own: the hint, not "shared"
        self.assertEqual(self.lines([], repos=lambda: launcher), [
            "worktree sweep task %s (demo) is not registered: machine_setup.py --apply registers it "
            "(the owner's act)" % self.task])
        # labels naming one main checkout are one repository
        self.assertEqual(self.lines([], path=mains[0], repos=lambda: {'one': mains[0], 'again': mains[0]}), [
            "worktree sweep task same-worktree-sweep (demo) is not registered: machine_setup.py --apply "
            "registers it (the owner's act)"])

    def test_a_launcher_config_that_cannot_be_read_checks_this_repository_alone(self):
        def bad():
            raise ValueError('bad launcher config')
        self.assertEqual(self.lines([], repos=bad), [
            "worktree sweep task %s (demo) is not registered: machine_setup.py --apply registers it "
            "(the owner's act)" % self.task])

    def test_a_repository_that_cannot_be_read_reads_no_tasks(self):
        gone = os.path.join(self.exports, 'no-repo')
        out = self.lines(AssertionError('read'), path=gone)
        self.assertEqual(out, ['could not check the worktree sweep task (demo): OSError: no repository folder %s'
                               % gone])


class EngReviewTest(unittest.TestCase):
    """coordinatorstart.eng_review: the pm_start section's design-review flags."""

    def test_set_lists_every_flag_and_says_to_hub_them(self):
        out = coordinatorstart.eng_review({'eng_review': ['EX-API-*', 'gamma']})
        self.assertEqual(len(out), 1)
        self.assertIn('EX-API-*, gamma', out[0])
        self.assertIn('hub', out[0])

    def test_unset_or_empty_gives_no_line(self):
        for pm in ({}, {'eng_review': []}):
            self.assertEqual(coordinatorstart.eng_review(pm), [])

    def test_bad_value_raises(self):
        for bad in ('EX-API-*', '', [1], [''], 5, 0, False, {}, None):
            with self.assertRaises(TypeError):
                coordinatorstart.eng_review({'eng_review': bad})


class ContextTest(unittest.TestCase):
    """Done-when: context() prints the repo checks of the session's own repository, the real ones on
    a scratch repository, after eng_review, and the hub machine check's line when its note is not ok."""

    def setUp(self):
        no_machine_owner(self)
        self.repo = gitfixture.TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.top, self.name = os.path.split(os.path.realpath(self.repo.root))
        self.exports = tempfile.mkdtemp(prefix='coord-exports-')
        self.addCleanup(gitfixture.rmtree, self.exports)
        write(os.path.join(self.exports, CUR, plugin_layout.MARKER), {'sha': CUR})
        plugin_export.write_marketplace(self.exports, CUR)
        rule = 'Bash(python %s/%s/tools/land.py *)' % (self.exports.replace('\\', '/'), GONE_SHA)
        write(kmemory.local_path(self.repo.root), {'permissions': {'allow': [rule]}})

    def context(self, health, entry=None, cwd=None, **kw):
        entry = entry or {'repo': self.name, 'agent': True, 'stem': 'x-coordinator', 'name': 'x-coordinator-a1-n1'}
        files = {'S.json': json.dumps({'x': entry})}
        status = idle_status()

        def run(args, timeout=10):
            return json.dumps(status) if 'machine_lock.py' in args[1] else 'G'
        empty = os.path.join(tempfile.gettempdir(), 'coordinatorstart-test-no-notes')
        settings = plugin_layout.Settings(self.exports, False, 'origin')
        with mock.patch.object(plugin_layout, 'load', lambda *a, **k: settings), \
                mock.patch.object(taskread, 'read_tasks', lambda *a, **k: []), \
                mock.patch.object(lsettings, 'load', lambda *a, **k: types.SimpleNamespace(repos={self.name: self.repo.root})), \
                mock.patch.object(kmemory, 'problem_line', lambda path, label=None: 'memory (%s): add it' % label):
            return coordinatorstart.context(
                {'repos_root': self.top, 'eng_review': ['EX-*']}, env={'AGENT_TEMP': empty, 'TEMP': empty},
                cwd=cwd or self.repo.root, now=NOW, procs=[], run=run, read=reader(files), kit='H', pid=1,
                pm_cfg={'sessions_file': 'S.json', 'eng_review': ['EX-*']}, machine_cfg={},
                health=health, **kw)

    def test_the_repo_checks_follow_eng_review_and_the_machine_check_line_shows(self):
        note = '1 problem(s): kit main is behind origin/main in K'
        text = self.context(lambda: {'jobs': {'machine-check': {'note': note}}})
        rows = text.split('\n')
        at = [i for i, r in enumerate(rows) if r.startswith('- eng_review:')]
        self.assertEqual(len(at), 1, text)
        task = T.task_name(self.name)
        self.assertEqual(rows[at[0] + 1:at[0] + 4], [
            '- memory (%s): add it' % self.name,
            '- allow rules (%s): %s names plugin export %s (gone) in 1 rule(s); the current export is %s: '
            '%s prints the land lines to paste; any other rule naming the old export needs its hash changed '
            'by hand (owner)' % (self.name, kmemory.local_rel(), GONE_SHA, CUR,
                                 kitroot.command('allow_rules', '%s/%s' % (self.top.replace('\\', '/'), self.name))),
            "- worktree sweep task %s (%s) is not registered: machine_setup.py --apply registers it "
            "(the owner's act)" % (task, self.name)], text)
        self.assertIn('- machine check (hub, GET /health): %s' % note, rows)

    def test_an_ok_note_gives_no_machine_check_line_and_a_raising_check_is_its_line(self):
        def boom(path, label):
            raise RuntimeError('disk gone')
        text = self.context(lambda: {'jobs': {'machine-check': {'note': 'ok (7 checks)'}}},
                            repo_checks=(('memory', boom),))
        self.assertNotIn('machine check', text)
        self.assertIn('- could not check memory: RuntimeError: disk gone', text.split('\n'))

    def test_an_entry_that_names_no_repo_runs_no_repo_check(self):
        # red first: it ran them on "<repos_root>/None". find_entry takes an entry with no repo
        # when the session starts in repos_root itself (its top folder is '')
        seen = []

        def record(path, label):
            seen.append((path, label))
            return ['checked %s' % path]
        entry = {'agent': True, 'stem': 'x-coordinator', 'name': 'x-coordinator-a1-n1'}
        text = self.context(lambda: {}, entry=entry, cwd=self.top, repo_checks=(('memory', record),))
        self.assertEqual(seen, [])
        self.assertNotIn('/None', text)
        self.assertNotIn('memory', text)
        self.assertNotIn('landing lock', text)        # red first: "landing lock (None): free"

    def test_landing_lock_of_an_entry_with_no_repo_asks_git_nothing(self):
        def run(args, timeout=10):
            raise AssertionError('git asked: %r' % (args,))
        self.assertIsNone(coordinatorstart.landing_lock({'agent': True}, run=run, root=self.top))


if __name__ == '__main__':
    unittest.main()
