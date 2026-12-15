"""kitlib.hubjobs.staging_promote: the hub's trigger of a promotion run, with the look and the start
stood in; and its real look on a repository whose staging setting is absent."""
import importlib.util
import os
import re
import threading
import unittest
from unittest import mock

from kitlib.hubjobs import staging_promote as sp
from kitlib.hubsite import jobs
from kitlib.hubsite import push
from kitlib.staging import culprit as CU
from kitlib.staging import record as R

KIT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location('kit_promote_entry_for_hubjob_tests',
                                               os.path.join(KIT, 'tools', 'promote.py'))
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


def Attempt(phase, sha, **more):
    """An attempt as record.attempts reads one back (never written here)."""
    return R.Attempt('/nowhere/promote.json', dict({'phase': phase, 'sha': sha}, **more))


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class Job(unittest.TestCase):
    def setUp(self):
        self.looks = {}             # root -> (verdict, note, [attempts to announce])
        self.started = []
        self.start_why = None
        self.ctx = Ctx()

    def look(self, root, announce):
        verdict, note, owed = self.looks[root]
        for a in owed:
            announce(a)
        return verdict, note

    def start(self, root):
        if self.start_why:
            return None, self.start_why
        self.started.append(root)
        return 4242, None

    def run_job(self, roots):
        return sp.PromoteJob(lambda: roots, look=self.look, start=self.start)(self.ctx)

    def test_staging_off_everywhere_does_nothing(self):
        self.looks = {'/a': ('off', None, []), '/b': ('off', None, [])}
        out = self.run_job({'a': '/a', 'b': '/b'})
        self.assertIsInstance(out, jobs.Skip)
        self.assertEqual(out.note, 'staging is off in every repository')
        self.assertEqual((self.started, self.ctx.events), ([], []))

    def test_a_busy_or_idle_repository_is_a_skip(self):
        self.looks = {'/a': ('busy', 'a promotion runs (pid 9)', []),
                      '/b': ('idle', '2 untested', [])}
        out = self.run_job({'a': '/a', 'b': '/b'})
        self.assertIsInstance(out, jobs.Skip)
        self.assertEqual(out.note, 'a: a promotion runs (pid 9); b: 2 untested')
        self.assertEqual(self.started, [])

    def test_an_owed_run_is_started_detached(self):
        self.looks = {'/a': ('start', '4 untested at abc', []), '/b': ('idle', '1 untested', [])}
        out = self.run_job({'a': '/a', 'b': '/b'})
        self.assertEqual(out, 'started a (4 untested at abc, pid 4242)')
        self.assertEqual(self.started, ['/a'])

    def test_each_end_is_announced_as_its_event(self):
        self.looks = {'/a': ('idle', 'held', [Attempt('refused', 'f' * 40),
                                               Attempt('red', None),
                                               Attempt('red', 'e' * 40, machine='busy probe')])}
        self.run_job({'a': '/a'})
        self.assertEqual(self.ctx.events, [('promote-refused', 'a:' + 'f' * 10),
                                           ('promote-red', 'a:?'),
                                           ('promote-machine-red', 'a:' + 'e' * 10)])
        for end in ('red', 'refused', 'diverged', 'failed', 'error', 'machine-red'):
            self.assertIn(end, sp.EVENTS)

    def test_a_red_with_a_revert_branch_is_announced_as_promote_revert_of_the_culprit(self):
        merge = 'c' * 40
        revert = Attempt('red', 'f' * 40, culprit={'merge': merge, 'verdict': 'culprit'},
                         revert={'branch': 'revert/' + merge[:10], 'commit': 'd' * 40})
        no_branch = Attempt('red', 'e' * 40, culprit={'merge': merge}, revert={'why': 'conflict'})
        self.looks = {'/a': ('idle', 'held', [revert, no_branch])}
        self.run_job({'a': '/a'})
        self.assertEqual(self.ctx.events, [('promote-revert', 'a:' + 'c' * 10),
                                           ('promote-red', 'a:' + 'e' * 10)])
        self.assertIn('revert', sp.EVENTS)

    def test_promote_red_names_the_promote_calls_that_parse_and_the_hunt_ends(self):
        text = push.JOB_EACH['promote-red']
        calls = re.findall(r'`tools/promote\.py ([^`]*)`', text)
        self.assertEqual(sorted(c.split()[0] for c in calls), ['--fixed', '--hunt', '--status'])
        for call in calls:
            with self.subTest(call):
                try:
                    tool.parse_args(re.sub(r'<\w+>', 'x', call).split())
                except SystemExit:
                    self.fail('tools/promote.py refuses %r' % call)
        for end in (CU.FLAKE, CU.ON_MAIN, CU.CAPPED, CU.INCONCLUSIVE):     # a red that hunted
            self.assertIn(end, text)

    def test_promote_machine_red_names_status_alone_and_says_fix_the_machine(self):
        self.assertIn('promote-machine-red', push.JOB_EACH)    # owed once per detail
        text = push.JOB_EACH['promote-machine-red']
        calls = re.findall(r'`tools/promote\.py ([^`]*)`', text)
        self.assertEqual(calls, ['--status'])
        tool.parse_args(calls[0].split())
        for said in ('`machine`', 'Fix the machine or tool, not the tree', 'new staging tip'):
            self.assertIn(said, text)
        self.assertNotIn('inspect', text)

    def test_promote_red_and_revert_alone_are_owed_once_per_detail_and_revert_says_review(self):
        self.assertIn('promote-revert', push.JOB_EACH)
        self.assertIn('promote-red', push.JOB_EACH)
        for end in ('refused', 'diverged', 'failed', 'error'):
            self.assertNotIn('promote-' + end, push.JOB_EACH)
        text = push.JOB_EACH['promote-revert']
        for said in ('revert/<landing sha10>', 'Reverts-landing', 'nothing was pushed',
                     'Review it', 'never land it unreviewed', '--existing'):
            self.assertIn(said, text)

    def test_an_error_with_nothing_started_fails(self):
        self.looks = {'/a': ('error', 'git log failed', [])}
        with self.assertRaises(sp.PromoteFailed) as cm:
            self.run_job({'a': '/a'})
        self.assertIn('a: git log failed', str(cm.exception))

    def test_a_start_that_failed_fails(self):
        self.looks = {'/a': ('start', 'due', [])}
        self.start_why = 'no python'
        with self.assertRaises(sp.PromoteFailed) as cm:
            self.run_job({'a': '/a'})
        self.assertIn('the run did not start: no python', str(cm.exception))

    def test_an_error_beside_a_start_is_a_note(self):
        self.looks = {'/a': ('start', 'due', []), '/b': ('error', 'bad config', [])}
        out = self.run_job({'a': '/a', 'b': '/b'})
        self.assertEqual(out, 'started a (due, pid 4242); b: bad config')

    def test_an_announce_that_raises_is_noted_and_the_pass_goes_on(self):
        self.looks = {'/a': ('idle', 'held', [Attempt('red', 'f' * 40)]),
                      '/b': ('start', 'due', [])}

        def event(word, detail=None):
            raise OSError('hub down')
        self.ctx.event = event
        try:
            out = self.run_job({'a': '/a', 'b': '/b'})
        except OSError as e:
            self.fail('the pass stopped at a: %s' % e)
        self.assertEqual(out, 'started b (due, pid 4242); a: its look failed: OSError: hub down')
        self.assertEqual(self.started, ['/b'])

    def test_a_stop_ends_the_pass(self):
        self.ctx.stop.set()
        self.looks = {}
        self.assertIsInstance(self.run_job({'a': '/a'}), jobs.Skip)

    def test_launcher_repos_are_read_at_each_run_and_none_is_a_skip(self):
        class S(object):
            repos = {}
        with mock.patch('kitlib.launcher.settings.load', return_value=S()) as load:
            job = sp.make(object())
            self.assertIsNotNone(job, 'a machine with no repository yet still has the job')
            self.assertEqual((job.name, job.every_s), (sp.NAME, sp.EVERY_S))
            self.assertEqual(load.call_count, 0)
            out = job.run(self.ctx)
            self.assertIsInstance(out, jobs.Skip)
            self.assertEqual(out.note, sp.NO_REPOS)
            S.repos = {'new': '/new'}           # added after the hub started
            self.looks = {'/new': ('start', 'due', [])}
            job.run.look, job.run.start = self.look, self.start
            self.assertEqual(job.run(self.ctx), 'started new (due, pid 4242)')
        self.assertEqual(load.call_count, 2)

    def test_a_config_that_cannot_be_read_is_an_error_verdict(self):
        with mock.patch('kitlib.config.load', side_effect=ValueError('broken')):
            verdict, note = sp._look('/nowhere', lambda a: None)
        self.assertEqual(verdict, 'error')
        self.assertIn('broken', note)

    def test_the_start_runs_the_promote_tool_detached(self):
        made = []

        def create(argv, cwd, env):
            made.append((argv, cwd))
            return 77, None
        with mock.patch('kitlib.lock.detach.missing', return_value=None), \
                mock.patch('kitlib.lock.detach.create', side_effect=create):
            self.assertEqual(sp.start_run('/repo'), (77, None))
        argv, cwd = made[0]
        self.assertEqual(cwd, '/repo')
        self.assertTrue(any(str(a).replace('\\', '/').endswith('tools/promote.py') for a in argv),
                        argv)
        self.assertEqual(argv[-2:], ['-C', '/repo'])


if __name__ == '__main__':
    unittest.main()
