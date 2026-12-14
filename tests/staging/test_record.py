"""kitlib.staging.record: one attempt's phase record, in a scratch folder."""
import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib.staging import record as R

S1, S2 = 'a' * 40, 'b' * 40
BASE = 'c' * 40


class Case(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='staging-record-')
        self.addCleanup(shutil.rmtree, self.dir, True)


class Phases(Case):
    def test_a_new_attempt_is_written_at_its_phase(self):
        a = R.start(self.dir, S1, BASE, 'tested', log_dir='L', stamp='20261112-010203')
        self.assertEqual(a.path, os.path.join(self.dir, '20261112-010203-' + S1[:10], R.FILE))
        with open(a.path, encoding='utf-8') as f:
            rec = json.load(f)
        self.assertEqual((rec['schema'], rec['via'], rec['sha'], rec['base'], rec['phase']),
                         (R.SCHEMA, 'promotion', S1, BASE, 'tested'))
        self.assertEqual((rec['log_dir'], rec['tries'], rec['announced']), ('L', 0, False))
        self.assertEqual([p for p, _ in rec['history']], ['tested'])
        self.assertEqual(rec['pid'], os.getpid())
        self.assertTrue(a.live())

    def test_each_set_is_written_and_kept_in_the_history(self):
        a = R.start(self.dir, S1, BASE, 'tested')
        a.set('pushing', tries=1)
        a.set('pushed', why='promoted')
        a.set('done')
        b = R.attempts(self.dir)[0]
        self.assertEqual([p for p, _ in b.rec['history']], ['tested', 'pushing', 'pushed', 'done'])
        self.assertEqual((b.phase, b.rec['tries'], b.rec['why']), ('done', 1, 'promoted'))
        self.assertFalse(b.live())

    def test_a_phase_that_is_not_one_is_refused(self):
        a = R.start(self.dir, S1, BASE, 'tested')
        with self.assertRaises(R.RecordError):
            a.set('synced')
        self.assertEqual(R.attempts(self.dir)[0].phase, 'tested')

    def test_the_live_phases_and_the_ends_are_apart(self):
        self.assertEqual(set(R.LIVE) & set(R.ENDS), set())
        self.assertIn('refused', R.HOLDS)
        self.assertIn('red', R.HOLDS)
        self.assertNotIn('refused', R.LIVE)
        self.assertNotIn('behind', R.HOLDS)
        self.assertIn('failed', R.HOLDS)
        self.assertEqual(set(R.HOLDS) - set(R.ANNOUNCE), {R.STANDING})   # its own hold: no item
        self.assertIn('machine', R.ENDS)
        self.assertNotIn('machine', R.HOLDS + R.ANNOUNCE)

    def test_start_and_set_write_a_machine_key(self):
        R.start(self.dir, S1, BASE, 'red', machine='requires x, which exited 1')
        a = R.attempts(self.dir)[0]
        self.assertEqual(a.rec['machine'], 'requires x, which exited 1')
        a.set('red', machine='requires y, which exited 1')
        self.assertEqual(R.attempts(self.dir)[0].rec['machine'], 'requires y, which exited 1')

    def test_a_record_that_cannot_be_written_is_a_record_error(self):
        blocker = os.path.join(self.dir, 'file')
        with open(blocker, 'w') as f:
            f.write('x')
        with self.assertRaises(R.RecordError):
            R.start(blocker, S1, BASE, 'tested')


class Reading(Case):
    def test_oldest_first_unreadable_and_other_schemas_skipped(self):
        R.start(self.dir, S1, BASE, 'red', stamp='20261112-000001')
        R.start(self.dir, S2, BASE, 'tested', stamp='20261112-000002')
        bad = os.path.join(self.dir, '20261112-000003-x')
        os.makedirs(bad)
        with open(os.path.join(bad, R.FILE), 'w') as f:
            f.write('not json')
        other = os.path.join(self.dir, '20261112-000004-y')
        os.makedirs(other)
        with open(os.path.join(other, R.FILE), 'w') as f:
            json.dump({'schema': 99, 'phase': 'tested'}, f)
        found = R.attempts(self.dir)
        self.assertEqual([a.sha for a in found], [S1, S2])

    def test_attempts_of_one_second_keep_their_order(self):
        for sha in (S2, S1, S2, S1):            # S1 sorts first by name; the order is by start
            R.start(self.dir, sha, BASE, 'done')
        self.assertEqual([a.sha for a in R.attempts(self.dir)], [S2, S1, S2, S1])

    def test_attempts_of_one_clock_tick_keep_their_order(self):
        # Windows' clock before Python 3.13 ticks every 15.6 ms: one stamp for all four
        with mock.patch.object(R, 'stamp_now', return_value='20261112-000000-000000'):
            for sha in (S2, S1, S2, S1):
                R.start(self.dir, sha, BASE, 'done')
        self.assertEqual([a.sha for a in R.attempts(self.dir)], [S2, S1, S2, S1])

    def test_no_folder_is_no_attempts(self):
        self.assertEqual(R.attempts(os.path.join(self.dir, 'none')), [])

    def test_unfinished_is_the_latest_live_attempt(self):
        R.start(self.dir, S1, BASE, 'pushing', stamp='20261112-000001')
        R.start(self.dir, S2, BASE, 'done', stamp='20261112-000002')
        self.assertEqual(R.unfinished(R.attempts(self.dir)).sha, S1)
        R.start(self.dir, S2, BASE, 'pushed', stamp='20261112-000003')
        self.assertEqual(R.unfinished(R.attempts(self.dir)).phase, 'pushed')

    def test_held_is_a_hold_at_that_sha_only(self):
        R.start(self.dir, S1, BASE, 'behind', stamp='20261112-000001')
        R.start(self.dir, S2, BASE, 'done', stamp='20261112-000002')
        found = R.attempts(self.dir)
        self.assertIsNone(R.held(found, S1))
        self.assertIsNone(R.held(found, S2))
        for i, end in enumerate(R.HOLDS):
            R.start(self.dir, S1, BASE, end, stamp='20261112-00010%d' % i)
            self.assertEqual(R.held(R.attempts(self.dir), S1).phase, end)
        self.assertIsNone(R.held(R.attempts(self.dir), S2))

    def machine(self, sha, stamp, started='2026-11-18T10:00:00', phase='machine'):
        a = R.start(self.dir, sha, BASE, phase, stamp=stamp)
        a.rec['started'] = started
        a.write()
        return a

    def since(self, sha=S1):
        return R.machine_since(R.attempts(self.dir), sha)

    def test_machine_since_is_the_start_of_the_newest_unbroken_streak_at_that_sha(self):
        self.assertIsNone(self.since())
        self.machine(S1, '20261118-000001', '2026-11-18T10:00:00')
        self.machine(S1, '20261118-000002', '2026-11-18T10:20:00')
        self.assertEqual(self.since(), datetime.datetime(2026, 11, 18, 10, 0).timestamp())
        self.assertIsNone(self.since(S2))

    def test_another_end_or_a_new_tip_breaks_the_streak_and_the_next_starts_fresh(self):
        self.machine(S1, '20261118-000001', '2026-11-18T10:00:00')
        self.machine(S1, '20261118-000002', '2026-11-18T10:10:00', phase='behind')
        self.assertIsNone(self.since())
        self.machine(S1, '20261118-000003', '2026-11-18T12:00:00')
        self.assertEqual(self.since(), datetime.datetime(2026, 11, 18, 12, 0).timestamp())
        self.machine(S2, '20261118-000004', '2026-11-18T13:00:00')
        self.assertIsNone(self.since())          # S1's streak ended at the new tip
        self.assertEqual(self.since(S2), datetime.datetime(2026, 11, 18, 13, 0).timestamp())

    def test_a_skip_between_machine_ends_keeps_the_streak(self):
        self.machine(S1, '20261118-000001', '2026-11-18T10:00:00')
        self.machine(S1, '20261118-000002', '2026-11-18T10:10:00', phase='skipped')
        self.machine(S1, '20261118-000003', '2026-11-18T10:30:00')
        self.assertEqual(self.since(), datetime.datetime(2026, 11, 18, 10, 0).timestamp())

    def test_an_unreadable_started_falls_back_to_the_attempt_folder_s_mtime(self):
        a = self.machine(S1, '20261118-000001', started='not a time')
        os.utime(a.folder, (1000000000, 1000000000))
        self.assertEqual(self.since(), 1000000000)

    def test_unannounced_until_marked(self):
        R.start(self.dir, S1, BASE, 'refused', stamp='20261112-000001')
        R.start(self.dir, S2, BASE, 'done', stamp='20261112-000002')
        owed = R.unannounced(R.attempts(self.dir))
        self.assertEqual([a.sha for a in owed], [S1])
        owed[0].rec['announced'] = True
        owed[0].write()
        self.assertEqual(R.unannounced(R.attempts(self.dir)), [])

    def test_the_status_line(self):
        a = R.start(self.dir, S1, BASE, 'red', why='unit failed')
        line = R.line(a)
        self.assertTrue(line.startswith('promote   RED %s on main %s at ' % (S1[:10], BASE[:10])),
                        line)
        self.assertTrue(line.endswith(' - unit failed'), line)

    def test_the_status_line_ends_with_the_hunt_and_its_revert(self):
        a = R.start(self.dir, S1, BASE, 'red', why='unit failed')
        a.rec['culprit'] = {'verdict': 'culprit %s (by bisect)' % S2[:10], 'merge': S2}
        a.rec['revert'] = {'branch': 'revert/' + S2[:10], 'commit': BASE}
        self.assertTrue(R.line(a).endswith(' - unit failed; hunt: culprit %s (by bisect); revert '
                                           'branch revert/%s' % (S2[:10], S2[:10])), R.line(a))
        a.rec['revert'] = {'why': 'conflicts in a.txt'}
        self.assertTrue(R.line(a).endswith('; no revert: conflicts in a.txt'), R.line(a))

    def test_the_event_is_revert_of_the_culprit_only_with_a_branch(self):
        a = R.start(self.dir, S1, BASE, 'red')
        self.assertEqual(a.event(), ('red', S1[:10]))
        a.rec['culprit'] = {'verdict': R.HUNTING}
        self.assertTrue(R.hunting(a))
        a.rec['culprit'] = {'verdict': 'culprit', 'merge': S2}
        a.rec['revert'] = {'why': 'conflicts in a.txt'}
        self.assertEqual((a.event(), R.hunting(a)), (('red', S1[:10]), False))
        a.rec['revert'] = {'branch': 'revert/' + S2[:10]}
        self.assertEqual(a.event(), ('revert', S2[:10]))


if __name__ == '__main__':
    unittest.main()
