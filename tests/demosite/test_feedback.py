"""kitlib.demosite.feedback: the reviewers' feedback store beside the demo artifact store."""
import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from kitlib.demosite import artifacts, feedback
from kitlib.fs import writelock
from kitlib.fs.rmtree import rmtree_force

REPO = 'example.invalid/owner/game'
NOW = 1765400000.0
DAY = artifacts.DAY_S


class Clock(object):
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


class FeedbackCase(unittest.TestCase):
    def setUp(self):
        base = tempfile.mkdtemp(prefix='kit-demofb-')
        self.addCleanup(rmtree_force, base, True)
        self.store = artifacts.Store(os.path.join(base, 'store'),
                                     artifacts.Limits(1 << 20, 4 << 20, None, 50))
        self.clock = Clock()
        self.fb = feedback.Feedback(self.store, now=self.clock)
        self.publish('puzzlebox', '1.0')

    def publish(self, project, version, store=None):
        data = b'game bytes'
        (store or self.store).publish(project, version, 'download', 'setup.exe', io.BytesIO(data),
                                      len(data), hashlib.sha256(data).hexdigest(), ['First'],
                                      REPO, now=NOW)

    def post(self, text='The jump is too floaty', reviewer='reviewer-aaaaaa',
             project='puzzlebox', version='1.0', fb=None):
        return (fb or self.fb).post(project, version, reviewer, text)

    def path(self, project='puzzlebox', version='1.0'):
        return os.path.join(self.store.root, feedback.FOLDER, project, version + feedback.SUFFIX)


class CleanTest(unittest.TestCase):
    def test_line_ends_are_made_lf_and_the_text_stripped(self):
        self.assertEqual(feedback.clean('  a\r\nb\rc\td  '), 'a\nb\nc\td')

    def test_the_joiner_of_an_emoji_is_kept(self):
        family = '\U0001f468\u200d\U0001f469\u200d\U0001f467'
        self.assertEqual(feedback.clean(family), family)

    def test_refused_text(self):
        for bad in (None, 3, b'bytes', '', ' \n\t ', 'x' * (feedback.MAX_TEXT + 1), 'a\x00b',
                    'a\x1bb', 'a\x7fb', 'a\u202eb', 'a\u2066b', 'a\u200bb', 'a\u200eb',
                    'a\u2060b', 'a\ufeffb', 'a\ud800b'):
            with self.subTest(text=bad):
                with self.assertRaises(feedback.Refused) as cm:
                    feedback.clean(bad)
                self.assertEqual(cm.exception.field, 'text')
        self.assertEqual(len(feedback.clean('x' * feedback.MAX_TEXT)), feedback.MAX_TEXT)


class PostTest(FeedbackCase):
    def test_an_entry_carries_project_version_reviewer_and_time_and_reads_back(self):
        entry = self.post('<script>alert(1)</script>')
        self.assertEqual(entry, {'n': 1, 'project': 'puzzlebox', 'version': '1.0',
                                 'reviewer': 'reviewer-aaaaaa', 'at': '2025-12-10T20:53:20Z',
                                 'text': '<script>alert(1)</script>'})
        self.assertEqual(feedback.entries(self.store.root, 'puzzlebox', '1.0'), [entry])
        self.assertEqual(self.post('again')['n'], 2)

    def test_only_a_version_the_store_serves_takes_feedback(self):
        off = artifacts.Store(self.store.root, artifacts.Limits(1 << 20, 4 << 20, ('site',), 50))
        for project, version, fb in (('puzzlebox', '2.0', None), ('other', '1.0', None),
                                     ('puzzlebox', '1.0 ', None), ('PUZZLEBOX', '1.0', None),
                                     ('puzzlebox', '1.0', feedback.Feedback(off))):
            with self.subTest(project=project, version=version):
                with self.assertRaises(feedback.Refused) as cm:
                    self.post(project=project, version=version, fb=fb)
                self.assertEqual(cm.exception.field, 'version')
                self.assertNotIsInstance(cm.exception, feedback.VersionFull)
        self.assertFalse(os.path.exists(os.path.join(self.store.root, feedback.FOLDER)))
        # and the artifact store still lists only its own projects
        self.post()
        self.assertEqual([p for p, _r, _m in self.store.projects()], ['puzzlebox'])

    def test_a_full_version_is_its_own_refusal(self):
        with mock.patch.object(feedback, 'MAX_ENTRIES', 2):
            self.post(reviewer='reviewer-aaaaaa')
            self.post(reviewer='reviewer-bbbbbb')
            with self.assertRaises(feedback.VersionFull) as cm:
                self.post(reviewer='reviewer-cccccc')
        self.assertEqual(cm.exception.field, 'version')
        self.assertEqual(len(feedback.entries(self.store.root, 'puzzlebox')), 2)

    def test_a_reviewer_is_bounded_over_a_rolling_day_across_projects_and_restarts(self):
        self.publish('other', '1.0')
        with mock.patch.object(feedback, 'MAX_PER_DAY', 2):
            self.post()
            self.clock.t = NOW + 3600
            self.post(project='other')
            self.clock.t = NOW + 2 * 3600
            # a new Feedback reads the bound from disk: no count is kept in memory
            again = feedback.Feedback(self.store, now=self.clock)
            with self.assertRaises(feedback.TooMany) as cm:
                self.post(fb=again)
            self.assertEqual(cm.exception.retry_after, DAY - 2 * 3600)
            self.assertEqual(cm.exception.field, 'reviewer')
            # another reviewer has its own bound
            self.post(reviewer='reviewer-bbbbbb')
            # the first leaves the window a day after it was sent
            self.clock.t = NOW + DAY + 1
            self.post()

    def test_an_unreadable_file_is_refused_on_post_and_on_read_and_kept(self):
        self.post()
        with open(self.path(), 'w', encoding='utf-8') as f:
            f.write('{not json')
        for call in (self.post, lambda: feedback.entries(self.store.root, 'puzzlebox')):
            with self.assertRaises(feedback.Refused) as cm:
                call()
            self.assertEqual(cm.exception.field, 'store')
        with open(self.path(), encoding='utf-8') as f:
            self.assertEqual(f.read(), '{not json')


    def test_a_held_lock_or_a_failed_write_is_refused_store_and_writes_nothing(self):
        lock = os.path.join(self.store.root, feedback.FOLDER, feedback.LOCK)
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
                self.post()
        self.assertEqual(cm.exception.field, 'store')
        self.assertIn('busy', cm.exception.message)
        done.set()
        t.join(30)
        self.assertFalse(os.path.exists(self.path()))
        with mock.patch.object(feedback.atomic, 'write_text', side_effect=OSError(28, 'no space')):
            with self.assertRaises(feedback.Refused) as cm:
                self.post()
        self.assertEqual(cm.exception.field, 'store')
        self.assertIn('cannot be written', cm.exception.message)
        self.assertFalse(os.path.exists(self.path()))
        self.assertEqual(self.post()['n'], 1)       # the lock was let go after each


class EntriesTest(FeedbackCase):
    def test_entries_by_project_and_version_oldest_first(self):
        self.publish('puzzlebox', '1.1')
        self.publish('other', '1.0')
        a = self.post('one')
        self.clock.t += 60
        b = self.post('two', version='1.1')
        self.clock.t += 60
        c = self.post('three')
        self.post('elsewhere', project='other')
        root = self.store.root
        self.assertEqual(feedback.entries(root, 'puzzlebox'), [a, b, c])
        self.assertEqual(feedback.entries(root, 'puzzlebox', '1.0'), [a, c])
        self.assertEqual(feedback.entries(root, 'puzzlebox', '9.9'), [])
        for name in ('nothing', '..', feedback.LOCK, '', 'puzzlebox/1.0'):
            with self.subTest(project=name):
                self.assertEqual(feedback.entries(root, name), [])

    def test_an_entry_of_the_wrong_shape_is_left_out(self):
        good = self.post()
        with open(self.path(), 'w', encoding='utf-8') as f:
            json.dump({'entries': [good, {'n': 2}, dict(good, version='9.9'), 'text']}, f)
        self.assertEqual(feedback.entries(self.store.root, 'puzzlebox'), [good])

    def test_a_store_with_no_feedback_reads_empty(self):
        self.assertEqual(feedback.entries(self.store.root, 'puzzlebox'), [])


if __name__ == '__main__':
    unittest.main()
