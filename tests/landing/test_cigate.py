"""kitlib.landing.cigate: a kit landing's merged gate on GitHub Actions. The route's plan, and the
turn's tag push, wait and record, against a temp kit repository, a stand-in push, a fake clock and
the gh answer function of tests/gate (FakeGh), never the network. main's record checker is a
stand-in here (tests/loadnode/test_landgate covers check_record with a kit commit)."""
import types
import unittest
from unittest import mock

from kitlib import gate as G
import kitlib.config as kconfig
from kitlib.gate import ghactions as gha
from kitlib.landing import cigate
from kitlib.loadnode import landgate, landroute
from kitlib.loadnode.job import RecordRefused
from tests import gitfixture
from tests.gate.test_ghactions import FakeGh, job

URL = 'https://github.com/o/r.git'
REPO = 'o/r'
NAME = 'kit-land.yml'


class Clock(object):
    """A monotonic clock that only sleep moves; `script`: callables run one per sleep, in order."""

    def __init__(self):
        self.now, self.slept, self.script = 1000.0, [], []

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s
        if self.script:
            self.script.pop(0)()


class KitRepo(unittest.TestCase):
    """A temp kit checkout (content/roles and tools/render_content.py) on a github.com origin
    whose base holds LAND_WORKFLOW, with a merge one commit on: base, merge."""

    def setUp(self):
        self.r = gitfixture.TempRepo()
        self.addCleanup(self.r.cleanup)
        r = self.r
        r.git('remote', 'add', 'origin', URL)
        files = {'content/roles/worker.md': 'w\n', 'tools/render_content.py': '\n',
                 'tools/gate.py': '\n', 'kitlib/a.py': 'a = 1\n', 'boot/kitboot.py': '\n',
                 cigate.LAND_WORKFLOW: 'on: push\n'}
        for path, text in files.items():
            r.write(path, text)
        self.base = r.commit('the kit', *files)
        r.write('docs/x.md', 'x\n')
        self.merge = r.commit('the merge', 'docs/x.md')
        self.root = r.root
        self.cfg = kconfig.load_at(self.root, self.base)
        self.kit = {'commit': self.base, 'clean': True}
        self.fresh_gh()

    def fresh_gh(self):
        """A new GitHub stand-in, the landing workflow active on it."""
        self.gh = FakeGh()
        self.gh.workflows[NAME] = {'path': cigate.LAND_WORKFLOW, 'state': 'active'}
        self.actions = gha.Actions(api=self.gh)

    def commit(self, path, text, message='more'):
        self.r.write(path, text)
        return self.r.commit(message, path)


class Plan(KitRepo):

    def plan(self, **kw):
        kw.setdefault('actions', self.actions)
        kw.setdefault('kit', self.kit)
        return cigate.plan(self.root, self.cfg, self.base, **kw)

    def test_a_kit_with_the_workflow_active_routes_to_actions(self):
        route, why = self.plan()
        self.assertIsNone(why)
        self.assertEqual((route.where, route.node, route.quiet), (cigate.MARK, None, False))
        self.assertEqual(cigate.route_line(route),
                         'gating on GitHub Actions: the base holds %s, active on %s'
                         % (cigate.LAND_WORKFLOW, REPO))

    def test_quiet_with_no_gh_call_for_a_test_gate_not_the_kit_or_no_workflow(self):
        self.assertEqual(self.plan(merged_gate_fn=lambda *a, **k: None), (None, None))
        with mock.patch.object(cigate.oncommit, 'is_kit', return_value=False):
            self.assertEqual(self.plan(), (None, None))
        no_workflow = self.r.initial
        self.assertEqual(cigate.plan(self.root, self.cfg, no_workflow, actions=self.actions,
                                     kit=self.kit), (None, None))
        self.assertEqual(self.gh.asked, [])

    def test_a_staging_landing_gates_here(self):
        self.assertEqual(self.plan(staging=True),
                         (None, 'a staging landing gates here: GitHub Actions runs no staging '
                                'mode'))
        self.assertEqual(self.gh.asked, [])

    def test_a_remote_that_is_not_github_gates_here(self):
        self.r.git('remote', 'set-url', 'origin', 'https://gitlab.com/o/r.git')
        route, why = self.plan()
        self.assertIsNone(route)
        self.assertIn('is no github.com owner/repo', why)

    def test_a_kit_whose_trees_differ_from_the_base_gates_here(self):
        mine = self.commit('kitlib/a.py', 'a = 2\n')
        route, why = self.plan(kit={'commit': mine, 'clean': True})
        self.assertIsNone(route)
        self.assertIn('is not the base %s in kitlib' % self.base[:10], why)
        self.assertEqual(self.gh.asked, [])

    def test_a_kit_at_another_commit_with_the_bases_trees_routes(self):
        mine = self.commit('docs/y.md', 'y\n')
        route, why = self.plan(kit={'commit': mine, 'clean': True})
        self.assertEqual((route.where, why), (cigate.MARK, None))

    def test_a_kit_that_is_no_clean_commit_gates_here(self):
        for kit in ({'commit': self.base, 'clean': False}, {'commit': None, 'clean': True},
                    {'commit': self.base}):
            with self.subTest(kit=kit):
                route, why = self.plan(kit=kit)
                self.assertIsNone(route)
                self.assertIn('no clean commit to compare with the base', why)

    def test_gh_failing_or_an_inactive_workflow_gates_here(self):
        del self.gh.workflows[NAME]
        route, why = self.plan()
        self.assertIsNone(route)
        self.assertIn('GitHub gave no answer for %s' % cigate.LAND_WORKFLOW, why)
        self.gh.workflows[NAME] = {'path': cigate.LAND_WORKFLOW, 'state': 'disabled_manually'}
        route, why = self.plan()
        self.assertIsNone(route)
        self.assertIn('is disabled_manually on GitHub, not active', why)


class Run(KitRepo):
    """The turn: run() with a stand-in push and checker and a fake clock."""

    def setUp(self):
        KitRepo.setUp(self)
        self.said, self.pushes, self.push_fail = [], [], {}
        self.clock = Clock()
        self.checked, self.refuse = [], None
        self.tag = landgate.tag_name('full', self.base, self.merge)
        p = mock.patch.object(landgate, 'checker', side_effect=self.checker)
        self.checker_mock = p.start()
        self.addCleanup(p.stop)

    def checker(self, root, merge, base, cfg, repo_name, full, docs, tree=None, kit_commit=None,
                **kw):
        self.checker_args = (merge, base, full, docs, tree, kit_commit)

        def check(rec):
            self.checked.append(rec)
            if self.refuse:
                raise RecordRefused(self.refuse)
            return rec
        return check

    def push(self, root, remote, refspec, git_env=None):
        self.pushes.append(refspec)
        return self.push_fail.get(refspec.split(':')[0] or 'delete')

    def turn(self, full=True, **kw):
        kw.setdefault('actions', self.actions)
        kw.setdefault('kit', self.kit)
        kw.setdefault('start_wait_s', 300)
        kw.setdefault('ceiling_s', 3000)
        kw.setdefault('poll_s', 30)
        return cigate.run(self.root, self.root, self.cfg, self.merge, self.base, full,
                          self.said.append, push=self.push, clock=self.clock,
                          sleep=self.clock.sleep, **kw)

    def add_run(self, run_id=7, **kw):
        kw.setdefault('branch', self.tag)
        kw.setdefault('path', cigate.LAND_WORKFLOW)
        self.gh.add_run(run_id, self.merge, job_name=cigate.JOB, step=cigate.STEP, **kw)

    def set_run(self, run_id=7, **kw):
        """Replace the runs with one run in the given state (a later poll's view)."""
        def go():
            self.gh.runs = [r for r in self.gh.runs if r['id'] != run_id]
            self.add_run(run_id, **kw)
        return go

    def add_record(self, run_id=7, record=None):
        self.gh.add_record(run_id, self.merge, record=record, name=cigate.ARTIFACT)

    def fallback(self, **kw):
        with self.assertRaises(landroute.Fallback) as cm:
            self.turn(**kw)
        return cm.exception.why

    def assert_tag_pushed_and_deleted(self):
        self.assertEqual(self.pushes, ['%s:refs/tags/%s' % (self.merge, self.tag),
                                       ':refs/tags/%s' % self.tag])

    # -- a pass --

    def test_a_pass_is_the_records_outcome_with_ran_on(self):
        self.add_run(status='queued')
        self.clock.script = [self.set_run(status='in_progress'), self.set_run()]
        self.clock.script.insert(1, lambda: self.add_record())
        out = self.turn()
        self.assertEqual(out.code, G.OK, out.lines)
        self.assertEqual(self.checked, [{'commit': self.merge}])
        self.assertEqual(self.checker_args, (self.merge, self.base, True, True, self.root,
                                             self.base))
        self.assertEqual(out.facts['ran_on']['node'], cigate.MARK)
        self.assertEqual(out.facts['ran_on']['job'], '7.1')
        blob = self.r.git('rev-parse', '%s:%s' % (self.merge, cigate.LAND_WORKFLOW)).strip()
        self.assertEqual(out.facts['ran_on']['host_key'],
                         '%s:%s@%s' % (REPO, cigate.LAND_WORKFLOW, blob))
        self.assertIn('ran on GitHub Actions as run 7.1', ' '.join(out.lines))
        self.assertIn('the run https://github.com/o/r/actions/runs/7 started on GitHub Actions',
                      self.said)
        self.assert_tag_pushed_and_deleted()
        asked = [p for p in self.gh.asked if '/runs?' in p]
        self.assertTrue(asked and all('workflows/%s/runs' % NAME in p for p in asked))

    def test_a_select_landing_pushes_a_select_tag(self):
        self.tag = landgate.tag_name('select', self.base, self.merge)
        self.add_run()
        self.add_record()
        self.assertEqual(self.turn(full=False).code, G.OK)
        self.assertIs(self.checker_args[2], False)
        self.assert_tag_pushed_and_deleted()

    def test_the_tag_names_the_landings_base_not_the_merges_parent(self):
        # In a batch the merge's parent is an earlier merge; the tag names the base given.
        mid = self.commit('docs/m.md', 'm\n')
        self.r.write('docs/z.md', 'z\n')
        self.merge = self.r.commit('second merge', 'docs/z.md')
        self.tag = landgate.tag_name('full', self.base, self.merge)
        self.assertNotEqual(self.r.git('rev-parse', self.merge + '^').strip(), self.base)
        self.assertTrue(mid)
        self.add_run()
        self.add_record()
        self.assertEqual(self.turn().code, G.OK)
        self.assert_tag_pushed_and_deleted()

    # -- no run started: main gates it here --

    def test_a_run_that_never_starts_falls_back_at_the_start_wait(self):
        why = self.fallback()
        self.assertIn('no run of %s for the tag %s started within 300 s' % (
            cigate.LAND_WORKFLOW, self.tag), why)
        self.assertEqual(sum(self.clock.slept), 300)
        self.assert_tag_pushed_and_deleted()

    def test_a_run_still_queued_at_the_start_wait_falls_back(self):
        for status in ('queued', 'waiting', 'pending'):
            with self.subTest(status=status):
                self.gh.runs, self.pushes = [], []
                self.add_run(status=status)
                self.assertIn('is %s' % status, self.fallback())

    def test_a_startup_failure_falls_back(self):
        self.add_run(conclusion=cigate.STARTUP_FAILURE)
        self.assertIn('concluded startup_failure: nothing ran', self.fallback())
        self.assert_tag_pushed_and_deleted()

    def test_gh_failing_before_a_start_falls_back_at_the_start_wait(self):
        def down(path):
            if '/runs?' in path:
                raise gha.GhError('gh api %s exited 1: HTTP 502' % path)
            return self.gh(path)
        why = self.fallback(actions=gha.Actions(api=down))
        self.assertIn('started within 300 s', why)
        self.assertIn('HTTP 502', why)
        self.assert_tag_pushed_and_deleted()

    def workflow_read_only(self):
        """Only the workflow's state was read from GitHub, and nothing was pushed."""
        self.assertEqual(self.pushes, [])
        self.assertTrue(self.gh.asked)
        self.assertEqual(self.gh.asked, ['repos/o/r/actions/workflows/%s' % NAME])

    def test_a_workflow_disabled_at_the_turn_falls_back_with_no_push_or_wait(self):
        self.gh.workflows[NAME] = {'path': cigate.LAND_WORKFLOW, 'state': 'disabled_manually'}
        self.assertIn('is disabled_manually on GitHub, not active', self.fallback())
        self.workflow_read_only()
        self.assertEqual(self.clock.slept, [])

    def test_gh_down_at_the_turn_falls_back_with_no_push_or_wait(self):
        del self.gh.workflows[NAME]
        self.assertIn('GitHub gave no answer for %s' % cigate.LAND_WORKFLOW, self.fallback())
        self.workflow_read_only()
        self.assertEqual(self.clock.slept, [])

    def test_a_run_of_another_repository_before_a_start_is_never_adopted(self):
        self.add_run(run_id=5, head_repo='evil/r')
        self.clock.script = [self.set_run(run_id=5, head_repo='evil/r'),
                             lambda: setattr(self.gh, 'runs', []),
                             lambda: (self.add_record(), self.add_run())]
        out = self.turn()
        self.assertEqual(out.code, G.OK, out.lines)        # run 7 is the first run adopted
        self.assertEqual(out.facts['ran_on']['job'], '7.1')

    def test_a_failed_tag_push_falls_back_and_deletes_the_tag(self):
        self.push_fail[self.merge] = 'remote: denied'
        why = self.fallback()
        self.assertIn('the push of the tag %s failed: remote: denied' % self.tag, why)
        self.assert_tag_pushed_and_deleted()
        self.assertEqual(self.gh.asked, ['repos/o/r/actions/workflows/%s' % NAME])

    def test_a_changed_github_tree_falls_back_with_no_push(self):
        self.merge = self.commit(cigate.LAND_WORKFLOW, 'on: push\njobs: {}\n', 'forged')
        why = self.fallback()
        self.assertIn("is not the base %s's" % self.base[:10], why)
        self.assertEqual((self.pushes, self.gh.asked), ([], []))

    def test_a_base_with_no_workflow_or_a_drifted_kit_falls_back_with_no_push(self):
        mine = self.commit('kitlib/a.py', 'a = 3\n')
        self.assertIn('in kitlib', self.fallback(kit={'commit': mine, 'clean': True}))
        self.base = self.r.initial
        self.assertIn('has no %s' % cigate.LAND_WORKFLOW, self.fallback())
        self.assertEqual(self.pushes, [])

    def test_a_merge_main_would_refuse_falls_back_with_no_push(self):
        self.checker_mock.side_effect = RecordRefused("main's own merged gate would refuse")
        self.assertIn("would refuse", self.fallback())
        self.assertEqual(self.pushes, [])

    # -- a run started: any end but a checked pass is NOT LANDED --

    def assert_not_landed(self, out, text):
        self.assertEqual(out.code, G.FAILED, out.lines)
        self.assertIn('GATE FAILED on GitHub Actions: ', out.lines[0])
        self.assertIn(text, out.lines[0])
        self.assertIn('the merge is not gated again on main: the run started on GitHub Actions',
                      out.lines)
        self.assert_tag_pushed_and_deleted()

    def test_a_started_run_that_fails_or_is_cancelled_is_not_landed(self):
        for conclusion in ('failure', 'cancelled', 'timed_out'):
            with self.subTest(conclusion=conclusion):
                self.fresh_gh()
                self.pushes = []
                self.add_run(status='in_progress')
                self.clock.script = [self.set_run(conclusion=conclusion)]
                out = self.turn()
                self.assert_not_landed(out, 'concluded %s' % conclusion)
                self.assertEqual(out.facts['job'], '7.1')
                self.assertEqual(out.facts['url'], 'https://github.com/o/r/actions/runs/7')

    def test_a_run_red_at_first_sight_is_not_landed(self):
        self.add_run(conclusion='failure')
        self.assert_not_landed(self.turn(), 'concluded failure')

    def test_a_record_main_refuses_is_not_landed(self):
        self.add_run()
        self.add_record()
        self.refuse = 'names tree x'
        self.assert_not_landed(self.turn(), 'main did not take its record')

    def test_a_refused_step_or_missing_artifact_is_not_landed(self):
        self.add_run(jobs={1: [job(name=cigate.JOB, step=cigate.STEP,
                                   step_conclusion='skipped')]})
        self.assert_not_landed(self.turn(), 'did not conclude success (skipped)')
        self.fresh_gh()
        self.pushes = []
        self.add_run()
        self.assert_not_landed(self.turn(), 'no %s artifact' % cigate.ARTIFACT)

    def test_a_second_run_id_for_the_tag_is_not_landed(self):
        self.add_run(status='in_progress')
        self.clock.script = [lambda: self.add_run(run_id=8)]
        out = self.turn()
        self.assert_not_landed(out, 'the newest run for the tag is '
                                    'https://github.com/o/r/actions/runs/8, not')

    def test_before_a_start_the_newest_run_is_followed_and_the_started_one_kept(self):
        self.add_run(status='queued')
        self.clock.script = [lambda: self.add_run(run_id=8, status='queued'),
                             lambda: (self.add_record(8), self.set_run(8)())]
        out = self.turn()
        self.assertEqual(out.code, G.OK, out.lines)
        self.assertEqual(out.facts['ran_on']['job'], '8.1')

    def test_a_queued_run_then_a_newer_one_after_a_start_is_not_landed(self):
        self.add_run(status='queued')
        self.clock.script = [self.set_run(status='in_progress'),
                             lambda: self.add_run(run_id=8, status='queued')]
        self.assert_not_landed(self.turn(), 'the newest run for the tag is '
                                            'https://github.com/o/r/actions/runs/8, not '
                                            'https://github.com/o/r/actions/runs/7, the run '
                                            'that started')

    def test_a_run_of_another_repository_after_a_start_is_not_landed(self):
        self.add_run(status='in_progress')
        self.clock.script = [self.set_run(head_repo='evil/r')]
        self.assert_not_landed(self.turn(), 'from evil/r, not of o/r')

    def test_a_started_run_past_the_ceiling_is_not_landed(self):
        self.add_run(status='queued')
        self.clock.script = [self.set_run(status='in_progress')]
        out = self.turn()
        self.assert_not_landed(out, 'ran past the ceiling of 3000 s from the tag push')
        self.assertEqual(sum(self.clock.slept), 3000)

    def test_gh_failing_after_a_start_waits_to_the_ceiling(self):
        self.add_run(status='in_progress')
        calls = []

        def flaky(path):
            calls.append(path)
            if len(calls) > 2:          # the workflow's state, then the run's first read
                raise gha.GhError('HTTP 502')
            return self.gh(path)
        out = self.turn(actions=gha.Actions(api=flaky))
        self.assert_not_landed(out, 'ran past the ceiling')

    # -- the tag --

    def test_a_failed_tag_delete_is_a_warning_only(self):
        self.add_run()
        self.add_record()
        self.push_fail['delete'] = 'remote: no'
        self.assertEqual(self.turn().code, G.OK)
        self.assertIn('WARNING: the tag %s was not deleted from origin (remote: no)' % self.tag,
                      ' '.join(self.said))

    def test_the_tag_is_deleted_when_the_wait_raises(self):
        self.add_run()
        self.add_record()
        with mock.patch.object(cigate._Wait, 'wait', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.turn()
        self.assert_tag_pushed_and_deleted()


class PushRef(unittest.TestCase):

    def test_it_pushes_never_forced_with_the_network_env(self):
        calls = []

        def call(args, cwd, timeout=None, env=None):
            calls.append((args, cwd, timeout))
            return types.SimpleNamespace(rc=1 if 'bad' in args[-1] else 0, err='  no\n way ')
        with mock.patch.object(cigate.cmd, 'call', side_effect=call):
            self.assertIsNone(cigate.push_ref('R', 'origin', 'a:refs/tags/t'))
            self.assertEqual(cigate.push_ref('R', 'origin', 'bad'), 'no way')
        self.assertEqual(calls[0][0], ['push', '--quiet', 'origin', 'a:refs/tags/t'])
        self.assertNotIn('--force', ' '.join(calls[0][0]))


if __name__ == '__main__':
    unittest.main()
