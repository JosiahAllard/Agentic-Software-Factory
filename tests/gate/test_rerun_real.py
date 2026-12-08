"""The targeted rerun's REAL verdict and the twice rule over a branch (kitlib.gate.rerun;
test_targeted_rerun.py has the rest)."""
import os
from unittest import mock

from kitlib import gate as G
from kitlib.gate import rerun, runner
from tests.gate import fixtures, rerun_case


class Real(rerun_case.RerunCase):
    def assert_never_lands(self, tip):
        self.assertIsNotNone(rerun.verify_flake(self.repo.root, tip))
        why = rerun.twice_refusal(self.repo.root, tip, self.main)
        self.assertIn('%s failed on this tip and failed twice on its branch' % rerun_case.ID, why)
        fixtures.gate_full(self.repo.root, tip)         # a full gate-OK record does not help
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('%s tip %s does not land' % (rerun_case.BRANCH, tip[:10]), out.lines[0])
        self.assertIn('failed twice', out.lines[0])
        self.assertEqual(self.main_now(), self.main)
        self.assertEqual(self.remote_main(), self.main)

    def test_a_test_that_fails_its_rerun_is_real_and_never_lands(self):
        wt, tip = self.work('red')
        self.red(wt)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines)
        self.assertTrue(out.lines[0].startswith('RERUN REAL'), out.lines)
        self.assertNotIn('add FLAKE', '\n'.join(out.lines))
        self.assertEqual([r['verdict'] for r in self.loaded(tip)[1]], ['REAL'])
        self.assert_never_lands(tip)

    def test_a_tip_class_past_the_time_limit_is_said_timed_out_and_is_real(self):
        wt, tip = self.work('once')
        self.red(wt)
        self.hang('tip')
        with mock.patch.object(rerun, 'class_timeout', lambda *args: 5):
            out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN REAL'), out.lines)
        said = [s for s in out.said if 'at the tip' in s]
        self.assertEqual(len(said), 1, out.said)
        self.assertTrue(said[0].startswith('TIMED OUT flaky_mod.Case at the tip (still running '
                                           'after 5 s, so it does not pass);'), said)
        cls = self.loaded(tip)[1][0]['classes'][0]
        self.assertEqual(cls['tip'], 'fail')
        with open(cls['log'], encoding='utf-8') as f:
            self.assertIn(rerun.TIMED_OUT, f.read())

    def test_two_red_runs_of_one_test_are_real_and_never_land(self):
        wt, tip = self.work('red')
        self.red(wt)
        self.red(wt, again=True)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines)
        self.assertTrue(out.lines[0].startswith('RERUN REAL: %s failed on this tip' % rerun_case.ID),
                        out.lines)
        self.assert_never_lands(tip)

    def test_a_step_the_red_run_never_reached_failing_is_real(self):
        wt, tip = self.work('once')
        self.red(wt)
        with open(self.after, 'w', encoding='utf-8') as f:
            f.write('red')
        out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN REAL'), out.lines)
        # its log names no test: said, and nothing of it is counted
        self.assertTrue(any(s.startswith('rerun whole, its failing tests cannot be named (after: ')
                            for s in out.said), out.said)
        self.assertEqual([c['cls'] for c in self.loaded(tip)[1][0]['classes']], ['flaky_mod.Case'])
        self.assertIn('said REAL', rerun.verify_flake(self.repo.root, tip))
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('its targeted rerun does not land it', out.lines[0])

    def test_an_uncovered_red_run_is_not_rerun(self):
        wt, tip = self.work('import')
        self.red(wt)
        red = self.loaded(tip)[0][0]
        self.assertNotEqual(rerun.uncovered_of(red), [])
        n = len(self.book_calls)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('uncovered', out.lines[0])
        self.assertEqual(self.book_calls[n:], [])
        self.assertIn('uncovered', rerun.verify_flake(self.repo.root, tip))

    def test_a_dirty_tree_is_not_rerun(self):
        wt, tip = self.work('once')
        self.red(wt)
        self.repo.write('loose.txt', 'x\n', root=wt)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('not clean', out.lines[0])
        self.assertEqual(self.loaded(tip)[1], [])


class Branch(rerun_case.RerunCase):
    """The twice rule counts a test's failures over every commit of the branch since its merge
    base, for a tip that has a red run of its own; a tip without one (a green gate) lands."""

    def next_commit(self, wt, state):
        self.set_state(state)
        self.repo.write('more.txt', 'more\n', root=wt)
        return self.repo.commit('more work', 'more.txt', cwd=wt)

    def assert_real_on_the_tip(self, wt, tip):
        n = len(self.book_calls)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.FAILED, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith(
            'RERUN REAL: %s failed on this tip and failed twice on its branch' % rerun_case.ID), out.lines)
        self.assertEqual(self.book_calls[n:], [])       # nothing was rerun or booked
        fixtures.gate_full(self.repo.root, tip)         # a full gate-OK record does not help
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('%s tip %s does not land' % (rerun_case.BRANCH, tip[:10]), out.lines[0])
        self.assertIn('failed twice on its branch', out.lines[0])
        self.assertEqual(self.main_now(), self.main)
        self.assertEqual(self.remote_main(), self.main)

    def test_a_test_real_on_an_earlier_commit_that_fails_once_on_the_tip_never_lands(self):
        wt, _ = self.work('red')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.FAILED)  # REAL on the first commit
        tip = self.next_commit(wt, 'once')              # on the tip it fails once, then passes
        self.red(wt)
        self.assert_real_on_the_tip(wt, tip)

    def test_a_flake_on_an_earlier_commit_that_fails_again_on_the_tip_never_lands(self):
        wt, _ = self.work('once')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.OK)      # FLAKE on the first commit
        tip = self.next_commit(wt, 'once')
        self.red(wt)
        self.assert_real_on_the_tip(wt, tip)

    def test_a_green_full_run_of_a_fix_after_a_real_failure_lands(self):
        wt, _ = self.work('red')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.FAILED)
        tip = self.next_commit(wt, 'done')
        out = runner.branch_gate(wt, full=True, book_kw=self.book_kw,
                                 log_dir=os.path.join(self.tmp, 'own'))
        self.assertEqual(out.code, G.OK, out.lines)
        self.assertEqual(self.loaded(tip), ([], []))
        self.assertIsNone(rerun.twice_refusal(self.repo.root, tip, self.main))
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.OK, out.lines)

    def test_only_a_test_that_failed_on_the_tip_counts(self):
        wt, _ = self.work('red')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.FAILED)  # ID failed twice on the first commit
        tip = self.next_commit(wt, 'done')
        other = {'id': 'other_mod.Case.test_x', 'cls': 'other_mod.Case', 'env': {}}
        rerun._write(self.repo.root, {'kind': rerun.RED, 'commit': tip, 'steps': [
            {'name': 'unit', 'status': 'FAIL', 'failures': [other]}]})
        reds, reruns = self.loaded(tip)
        self.assertEqual(rerun.branch_twice(self.repo.root, tip, self.main, reds, reruns),
                         ([], None))
        self.assertIsNone(rerun.twice_refusal(self.repo.root, tip, self.main))
        rerun._write(self.repo.root, {'kind': rerun.RED, 'commit': tip, 'steps': [
            {'name': 'unit', 'status': 'FAIL', 'failures': [dict(other, id=rerun_case.ID)]}]})
        reds, reruns = self.loaded(tip)
        self.assertEqual(rerun.branch_twice(self.repo.root, tip, self.main, reds, reruns),
                         ([rerun_case.ID], None))

    def test_an_unreadable_record_of_an_earlier_commit_refuses(self):
        wt, first = self.work('once')
        self.red(wt)
        tip = self.next_commit(wt, 'red')
        self.red(wt)
        with open(os.path.join(rerun.commit_dir(self.repo.root, first), 'red-1-0000000g.json'),
                  'w', encoding='utf-8') as f:
            f.write('{}')
        why = rerun.twice_refusal(self.repo.root, tip, self.main)
        self.assertIn('the branch commit %s cannot be read' % first[:10], why)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('the branch commit %s cannot be read' % first[:10], out.lines[0])

    def test_an_unreadable_branch_record_refuses_a_tip_with_no_failure_of_its_own(self):
        wt, first = self.work('done')
        tip = self.next_commit(wt, 'done')
        rerun._write(self.repo.root, {'kind': rerun.RED, 'commit': tip, 'steps': [
            {'name': 'unit', 'status': 'FAIL', 'failures': []}]})
        reds, reruns = self.loaded(tip)
        self.assertEqual(rerun.failure_counts(reds, reruns), {})
        self.assertEqual(rerun.branch_twice(self.repo.root, tip, self.main, reds, reruns),
                         ([], None))
        os.makedirs(rerun.commit_dir(self.repo.root, first), exist_ok=True)
        with open(os.path.join(rerun.commit_dir(self.repo.root, first), 'red-1-0000000g.json'),
                  'w', encoding='utf-8') as f:
            f.write('{}')
        ids, why = rerun.branch_twice(self.repo.root, tip, self.main, reds, reruns)
        self.assertIsNone(ids)
        self.assertIn('the branch commit %s cannot be read' % first[:10], why)
        self.assertIn('the branch commit %s cannot be read' % first[:10],
                      rerun.twice_refusal(self.repo.root, tip, self.main))
