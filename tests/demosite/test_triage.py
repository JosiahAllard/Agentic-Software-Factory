"""kitlib.demosite.triage: the marks beside the demo feedback's entries."""
import os
import threading
import unittest
from unittest import mock

from kitlib.demosite import feedback, triage
from kitlib.fs import writelock
from tests.demosite.test_feedback import NOW, FeedbackCase


class TriageCase(FeedbackCase):
    def setUp(self):
        FeedbackCase.setUp(self)
        self.post('The jump is too floaty')
        self.post('Add a level editor')

    def mark(self, ns, outcome='fix', ref='EX-GAME-1', page='demo-puzzlebox-1.0', note='',
             by='game', version='1.0'):
        return triage.mark(self.store, 'puzzlebox', version, ns, outcome, ref, page, note, by,
                           now=NOW)


class MarkTest(TriageCase):
    def test_a_mark_is_kept_beside_its_entry_and_read_back(self):
        made = self.mark([1])
        self.assertEqual(made, [{'n': 1, 'at': '2025-12-10T20:53:20Z', 'by': 'game',
                                 'outcome': 'fix', 'ref': 'EX-GAME-1',
                                 'page': 'demo-puzzlebox-1.0', 'note': ''}])
        got = triage.annotated(self.store.root, 'puzzlebox')
        self.assertEqual([e['triage'] for e in got], [made[0], None])
        self.assertEqual([e['n'] for e in triage.untriaged(self.store.root, 'puzzlebox')], [2])
        self.assertEqual(got[1]['text'], 'Add a level editor')

    def test_the_marks_file_is_never_read_as_a_version(self):
        self.mark([1, 2], outcome='none', ref='', note='duplicate')
        self.assertTrue(os.path.isfile(os.path.join(
            self.store.root, feedback.FOLDER, 'puzzlebox', '1.0' + triage.SUFFIX)))
        self.assertEqual({e['version'] for e in feedback.entries(self.store.root, 'puzzlebox')},
                         {'1.0'})
        self.assertEqual(triage.untriaged(self.store.root, 'puzzlebox'), [])

    def test_an_entry_is_marked_once(self):
        self.mark([2], outcome='ask', ref='EX-Q-9')
        with self.assertRaises(feedback.Refused) as cm:
            self.mark([1, 2])
        self.assertEqual(cm.exception.field, 'n')
        # nothing of the refused call was written
        self.assertEqual([e['n'] for e in triage.untriaged(self.store.root, 'puzzlebox')], [1])

    def test_refused_marks(self):
        cases = [({'ns': [3]}, 'n'), ({'ns': []}, 'n'), ({'ns': [1, 1]}, 'n'),
                 ({'ns': [True]}, 'n'), ({'ns': 1}, 'n'), ({'outcome': 'later'}, 'outcome'),
                 ({'ref': ''}, 'ref'), ({'outcome': 'ask', 'ref': ' '}, 'ref'),
                 ({'outcome': 'none', 'ref': '', 'note': ''}, 'note'), ({'page': ''}, 'page'),
                 ({'by': ''}, 'by'), ({'ref': 'a\nb'}, 'ref'), ({'note': 'a\x1bb'}, 'note'),
                 ({'page': 'x' * (triage.MAX_FIELD + 1)}, 'page'), ({'version': '2.0'}, 'version'),
                 ({'version': '../1.0'}, 'version')]
        for kw, field in cases:
            with self.subTest(kw=kw):
                args = dict(kw)
                ns = args.pop('ns', [1])
                with self.assertRaises(feedback.Refused) as cm:
                    self.mark(ns, **args)
                self.assertEqual(cm.exception.field, field)
        self.assertEqual(len(triage.untriaged(self.store.root, 'puzzlebox')), 2)

    def test_a_held_lock_or_a_failed_write_is_refused_store_and_writes_nothing(self):
        lock = os.path.join(self.store.root, feedback.FOLDER, feedback.LOCK)
        path = os.path.join(self.store.root, feedback.FOLDER, 'puzzlebox', '1.0' + triage.SUFFIX)
        taken, done = threading.Event(), threading.Event()

        def holder():
            with writelock.locked(lock, 5, what='test'):
                taken.set()
                done.wait(30)
        t = threading.Thread(target=holder)
        t.start()
        self.addCleanup(t.join, 30)
        self.addCleanup(done.set)
        self.assertTrue(taken.wait(30))
        with mock.patch.object(feedback, 'LOCK_WAIT', 0.2):
            with self.assertRaises(feedback.Refused) as cm:
                self.mark([1])
        self.assertEqual(cm.exception.field, 'store')
        self.assertIn('busy', cm.exception.message)
        done.set()
        t.join(30)
        self.assertFalse(os.path.exists(path))
        with mock.patch.object(triage.atomic, 'write_text', side_effect=OSError(28, 'no space')):
            with self.assertRaises(feedback.Refused) as cm:
                self.mark([1])
        self.assertEqual(cm.exception.field, 'store')
        self.assertIn('cannot be written', cm.exception.message)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(len(self.mark([1])), 1)    # the lock was let go after each

    def test_a_damaged_marks_file_is_refused_never_read_as_untriaged(self):
        path = os.path.join(self.store.root, feedback.FOLDER, 'puzzlebox', '1.0' + triage.SUFFIX)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        with self.assertRaises(feedback.Refused) as cm:
            triage.untriaged(self.store.root, 'puzzlebox')
        self.assertEqual(cm.exception.field, 'store')



class CountsTest(TriageCase):
    def test_each_project_is_its_untriaged_and_total_or_its_problem(self):
        repo = self.store.projects()[0][1]
        self.assertEqual(triage.counts(self.store), [('puzzlebox', repo, 2, 2, None)])
        self.mark([1])
        self.assertEqual(triage.counts(self.store), [('puzzlebox', repo, 1, 2, None)])
        path = os.path.join(self.store.root, feedback.FOLDER, 'puzzlebox', '1.0' + triage.SUFFIX)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        (row,) = triage.counts(self.store)
        self.assertEqual(row[:4], ('puzzlebox', repo, None, None))
        self.assertIn('cannot be read', row[4])


if __name__ == '__main__':
    unittest.main()
