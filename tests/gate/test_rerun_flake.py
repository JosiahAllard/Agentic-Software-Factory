"""The targeted rerun's flake path (kitlib.gate.rerun; test_targeted_rerun.py has the rest)."""
import json
import os
import re
from unittest import mock

from kitlib import gate as G
from kitlib.backlog import plan_edit
from kitlib.gate import rerun, runner
from kitlib.records import gate_ok
from tests.gate import fixtures, rerun_case


class Flake(rerun_case.RerunCase):
    def test_a_flake_passes_its_rerun_and_the_tip_lands_on_it(self):
        wt, tip = self.work('once')
        self.red(wt)
        n = len(self.book_calls)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN FLAKE'), out.lines)
        add = out.lines[-1].strip()
        # the id it proposes is FLAKE- and the failing test's class name
        self.assertIn(' add FLAKE-%s ' % rerun_case.ID.split('.')[-2].upper(), add)
        self.assertIn('--scope "flaky_mod.py"', add)
        self.assertIn('--found-on %s' % rerun_case.BRANCH, add)
        # the summary is a title `backlog.py add` takes; the test id goes in the reason
        summary = re.search(r'--summary "([^"]*)"', add).group(1)
        self.assertLessEqual(len(summary), plan_edit.SUMMARY_MAX, summary)
        self.assertIn(rerun_case.ID, re.search(r'--why-not-folded "([^"]*)"', add).group(1))
        self.assertIn('report this line to your coordinator', out.lines[-2])
        # one gate slot of the branch: it counts toward the branch gate budget
        calls = self.book_calls[n:]
        self.assertEqual(len(calls), 1, calls)
        self.assertIs(calls[0]['gate'], True)
        self.assertEqual(calls[0]['branch'], rerun_case.BRANCH)
        self.assertEqual(calls[0].get('gate_mode'), 'rerun')
        reds, reruns = self.loaded(tip)
        self.assertEqual([r['verdict'] for r in reruns], ['FLAKE'])
        self.assertEqual(reruns[0]['red'], reds[0]['hash'])
        self.assertEqual(reruns[0]['classes'][0]['control'], 'absent')
        self.assertEqual([s['name'] for s in reruns[0]['steps'] if s['name'] != 'windows'],
                         ['after'])
        self.assertIsNone(rerun.verify_flake(self.repo.root, tip))
        self.assertIsNone(rerun.twice_refusal(self.repo.root, tip, self.main))
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.OK, out.lines)

    def test_a_selected_red_run_reruns_its_failed_tests_fresh_and_the_tip_lands_on_it(self):
        wt, tip = self.work('once')
        out = runner.branch_gate(wt, book_kw=self.book_kw, log_dir=os.path.join(self.tmp, 'own'))
        self.assertEqual(out.code, G.FAILED, out.lines)
        # one red run, of the default mode
        self.assertEqual([r['full'] for r in self.loaded(tip)[0]], [False])
        out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)
        self.assertTrue(out.lines[0].startswith('RERUN FLAKE'), out.lines)
        reds, reruns = self.loaded(tip)
        self.assertEqual([(r['verdict'], r['red']) for r in reruns], [('FLAKE', reds[0]['hash'])])
        self.assertEqual([c['cls'] for c in reruns[0]['classes']], ['flaky_mod.Case'])
        self.assertIsNone(gate_ok.read(self.repo.root, tip)[0])
        self.assertIsNone(rerun.verify_flake(self.repo.root, tip))
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.OK, out.lines)

    def test_a_red_run_gets_one_rerun(self):
        wt, tip = self.work('once')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.OK)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('rerun already', out.lines[0])

    def test_a_control_red_at_the_base_is_said_and_never_the_verdict(self):
        self.repo.write('flaky_mod.py', rerun_case.FLAKY)          # on main, with no MARK
        self.main = self.repo.commit('flaky on main', 'flaky_mod.py')
        self.repo.git('push', '-q', 'origin', 'main')
        wt, tip = self.work('once')
        self.red(wt)
        out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)
        self.assertTrue(any(line.startswith('also red at base') for line in out.lines),
                        out.lines)
        self.assertTrue(any('(also red at base)' in s for s in out.said), out.said)
        self.assertEqual(self.loaded(tip)[1][0]['classes'][0]['control'], 'red')

    def test_a_control_past_the_time_limit_is_timed_out_not_red(self):
        self.repo.write('flaky_mod.py', rerun_case.FLAKY)          # on main, with no MARK: it hangs there
        self.main = self.repo.commit('flaky on main', 'flaky_mod.py')
        self.repo.git('push', '-q', 'origin', 'main')
        wt, tip = self.work('once')
        self.red(wt)
        self.hang('base')
        with mock.patch.object(rerun, 'class_timeout', lambda *args: 30):
            out = self.rerun(wt)
        self.assertEqual(out.code, G.OK, out.lines + out.said)
        said = [s for s in out.said if 'control at the base' in s]
        self.assertEqual(len(said), 1, out.said)
        self.assertIn(': timed out (still running after 30 s; inconclusive)', said[0])
        self.assertNotIn('also red at base', '\n'.join(out.lines + out.said))
        cls = self.loaded(tip)[1][0]['classes'][0]
        self.assertEqual((cls['tip'], cls['control']), ('pass', rerun.TIMED_OUT_CONTROL))
        with open(cls['control_log'], encoding='utf-8') as f:
            self.assertIn(rerun.TIMED_OUT, f.read())

    def test_a_tampered_record_refuses_the_landing(self):
        wt, tip = self.work('once')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.OK)
        folder = rerun.commit_dir(self.repo.root, tip)
        name = [n for n in os.listdir(folder) if n.startswith('rerun-')][0]
        path = os.path.join(folder, name)
        with open(path, encoding='utf-8') as f:
            rec = json.load(f)
        rec['classes'][0]['ids'][rerun_case.ID] = 'ok'
        rec['verdict'] = 'FLAKE'
        rec['log_dir'] = 'elsewhere'                    # any change breaks the hash
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(rec, f)
        self.assertIn('does not match its hash', rerun.verify_flake(self.repo.root, tip))
        self.assertIn('cannot be read', rerun.twice_refusal(self.repo.root, tip, self.main))
        fixtures.gate_full(self.repo.root, tip)         # even a full gate-OK record
        out = self.lander(rerun_case.BRANCH, self.main, tip).run()
        self.assertEqual(out.code, G.REFUSED, out.lines)
        self.assertIn('%s tip %s does not land' % (rerun_case.BRANCH, tip[:10]), out.lines[0])
        self.assertEqual(self.main_now(), self.main)

    def test_a_stray_file_in_the_record_folder_refuses(self):
        wt, tip = self.work('once')
        self.red(wt)
        self.assertEqual(self.rerun(wt).code, G.OK)
        with open(os.path.join(rerun.commit_dir(self.repo.root, tip), 'red-1-0000000g.json'),
                  'w', encoding='utf-8') as f:
            f.write('{}')
        self.assertIsNotNone(rerun.verify_flake(self.repo.root, tip))
        self.assertIsNotNone(rerun.twice_refusal(self.repo.root, tip, self.main))
