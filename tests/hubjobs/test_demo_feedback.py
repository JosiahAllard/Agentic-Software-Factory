"""kitlib.hubjobs.demo_feedback: new demo feedback raised to the bound repository's coordinator."""
import threading
import unittest

from kitlib.hubjobs import demo_feedback
from kitlib.hubsite import jobs, servesources

REPO = 'example.invalid/owner/game'


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class FeedbackJobTest(unittest.TestCase):
    """The job over a fake Sources.demo_untriaged (the real one, triage.counts, is tested in
    tests/demosite/test_triage.py)."""

    def setUp(self):
        self.names = {REPO: 'game'}
        self.rows = []
        self.job = demo_feedback.FeedbackJob(lambda: list(self.rows), self.names.get)

    def run_job(self):
        ctx = Ctx()
        return self.job(ctx), ctx.events

    def test_new_feedback_is_raised_once_per_entry_count_until_marked(self):
        self.assertIsInstance(self.run_job()[0], jobs.Skip)        # no project yet
        self.rows = [('puzzlebox', REPO, 0, 0, None)]
        self.assertIsInstance(self.run_job()[0], jobs.Skip)        # no feedback yet
        self.rows = [('puzzlebox', REPO, 1, 1, None)]
        note, events = self.run_job()
        self.assertEqual(events, [('demo-feedback', 'game:1:puzzlebox')])
        self.assertIn('game:1:puzzlebox', note)
        self.assertEqual(self.run_job()[1], [])                     # told already
        self.rows = [('puzzlebox', REPO, 2, 2, None)]
        self.assertEqual(self.run_job()[1], [('demo-feedback', 'game:2:puzzlebox')])
        self.rows = [('puzzlebox', REPO, 0, 2, None)]               # all marked
        self.job.told.clear()                                       # as after a restart
        self.assertEqual(self.run_job()[1], [])

    def test_a_repository_not_configured_here_is_a_note_never_an_event(self):
        self.rows = [('puzzlebox', 'example.invalid/other/x', 1, 1, None)]
        result, events = self.run_job()
        self.assertEqual(events, [])
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn('example.invalid/other/x', result.note)

    def test_feedback_that_cannot_be_read_is_a_failure_unless_another_was_raised(self):
        self.rows = [('broken', REPO, None, None, 'torn file')]
        with self.assertRaises(RuntimeError):
            self.run_job()
        self.rows.append(('puzzlebox', REPO, 1, 1, None))
        note, events = self.run_job()
        self.assertEqual(events, [('demo-feedback', 'game:1:puzzlebox')])
        self.assertIn('broken: torn file', note)

    def test_make_is_none_with_no_store_and_a_job_with_one(self):
        sources = servesources.Sources()
        self.assertIsNone(demo_feedback.make(sources))
        sources.demo_untriaged = lambda: []
        sources.repo_name = self.names.get
        job = demo_feedback.make(sources)
        self.assertEqual((job.name, job.every_s), (demo_feedback.NAME, demo_feedback.EVERY_S))
        self.assertEqual(job.run.repo_name, self.names.get)
        self.assertIs(job.run.untriaged, sources.demo_untriaged)


if __name__ == '__main__':
    unittest.main()
