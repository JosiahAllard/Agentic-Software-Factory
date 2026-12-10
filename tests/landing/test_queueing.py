"""kitlib.landing.queueing.queue called directly, as an entry other than verdict.py's would: a
refusal is an Outcome with verdict.py's code and line, nothing raised, no reader asked and nothing
written. The CLI's own runs are tests/landing/test_verdict_cli.py and the tests beside it."""
import os
import tempfile
import unittest

from kitlib import gate as G
from kitlib.landing import queueing
from kitlib.records import verdict_entry
from tests import gitfixture

TIP, BASE = 'a' * 40, 'b' * 40


def entry(**over):
    e = {'branch': 'kit/a', 'tip': TIP, 'verdict': 'LAND', 'risk': 'Low',
         'reviewer': 'pm-kit:analyst', 'reviewer_model': 'opus', 'reviewer_id': 'lead-session',
         'author': 'pm-kit:worker', 'range': '%s..%s' % (BASE, TIP), 'session': 'lead-session',
         'records': []}
    e.update(over)
    return e


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, self.tmp)
        self.asked = []

    def readers(self, name):
        self.asked.append(name)
        return None

    def queue(self, e):
        return queueing.queue(self.tmp, self.tmp, e, [], self.readers)

    def test_a_self_review_is_refused_with_no_reader_asked(self):
        self.assertIsNone(verdict_entry.check(entry(), stored=False))
        out = self.queue(entry())
        self.assertIsInstance(out, G.Outcome)
        self.assertEqual(out.code, queueing.USAGE)
        self.assertEqual(len(out.lines), 1)
        self.assertTrue(out.lines[0].startswith('REFUSED: a verdict needs a reviewer other than '
                                                'the coordinator queueing it'), out.lines)
        self.assertFalse(out.facts.get('usage'))
        self.assertEqual((self.asked, os.listdir(self.tmp)), ([], []))

    def test_a_malformed_entry_is_usage_with_the_usage_fact(self):
        out = self.queue(entry(tip='nothex'))
        self.assertEqual((out.code, out.lines, out.facts.get('usage')),
                         (queueing.USAGE, ["USAGE: tip is a full commit hash, not 'nothex'"], True))
        self.assertEqual((self.asked, os.listdir(self.tmp)), ([], []))


if __name__ == '__main__':
    unittest.main()
