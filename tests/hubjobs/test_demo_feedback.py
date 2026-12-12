"""kitlib.hubjobs.demo_feedback: new demo feedback raised to the bound repository's coordinator."""
import threading
import unittest

from kitlib.demosite import triage
from kitlib.hubjobs import demo_feedback
from kitlib.hubsite import jobs, servesources
from tests.demosite.test_feedback import NOW, REPO, FeedbackCase


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class FeedbackJobTest(FeedbackCase):
    def setUp(self):
        FeedbackCase.setUp(self)
        self.names = {REPO: 'game'}
        self.job = demo_feedback.FeedbackJob(self.store, self.names.get)

    def run_job(self):
        ctx = Ctx()
        return self.job(ctx), ctx.events

    def test_new_feedback_is_raised_once_per_entry_count_until_marked(self):
        self.assertIsInstance(self.run_job()[0], jobs.Skip)        # no feedback yet
        self.post('floaty')
        note, events = self.run_job()
        self.assertEqual(events, [('demo-feedback', 'game:puzzlebox:1')])
        self.assertIn('game:puzzlebox:1', note)
        self.assertEqual(self.run_job()[1], [])                     # told already
        self.post('more')
        self.assertEqual(self.run_job()[1], [('demo-feedback', 'game:puzzlebox:2')])
        triage.mark(self.store, 'puzzlebox', '1.0', [1, 2], 'fix', 'EX-G-1', 'p', '', 'game',
                    now=NOW)
        self.job.told.clear()                                       # as after a restart
        self.assertEqual(self.run_job()[1], [])                     # all marked: nothing

    def test_a_repository_not_configured_here_is_a_note_never_an_event(self):
        self.post('floaty')
        self.names.clear()
        result, events = self.run_job()
        self.assertEqual(events, [])
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn(REPO, result.note)

    def test_feedback_that_cannot_be_read_is_a_failure(self):
        self.post('floaty')
        with open(self.path(), 'w', encoding='utf-8') as f:
            f.write('{torn')
        with self.assertRaises(RuntimeError):
            self.run_job()

    def test_make_is_none_with_no_store_and_a_job_with_one(self):
        sources = servesources.Sources()
        self.assertIsNone(demo_feedback.make(sources))
        sources.demo_store = self.store
        sources.repo_name = self.names.get
        job = demo_feedback.make(sources)
        self.assertEqual((job.name, job.every_s), (demo_feedback.NAME, demo_feedback.EVERY_S))
        self.assertEqual(job.run.repo_name, self.names.get)


if __name__ == '__main__':
    unittest.main()
