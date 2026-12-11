"""kitlib.landing.queueing.queue called directly, as an entry other than verdict.py's would: a
refusal is an Outcome with verdict.py's code and line, nothing raised, no reader asked and nothing
written. host_readers, the readers verdict.py and the kit-land server pass it. The CLI's own runs are tests/landing/test_verdict_cli.py and the tests beside it."""
import os
import tempfile
import types
import unittest

from kitlib import gate as G
from kitlib.host import registry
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


class HostReaders(unittest.TestCase):
    """queueing.host_readers(load, strict): nothing loads until a name is asked; each ask loads
    afresh; a load fault is VerdictError (strict) or None; a reader's own fault is VerdictError."""

    def setUp(self):
        self.loads = []

    def loader(self, *results):
        """load(): each call takes the next of `results`, raising it when it is an exception."""
        left = list(results)

        def load():
            self.loads.append(1)
            got = left.pop(0)
            if isinstance(got, BaseException):
                raise got
            return got
        return load

    def module(self, **makers):
        return types.SimpleNamespace(ADAPTER=types.SimpleNamespace(**makers))

    def test_nothing_loads_until_a_name_is_asked(self):
        readers = queueing.host_readers(self.loader(ImportError('no')), strict=True)
        self.assertEqual(self.loads, [])
        self.assertTrue(callable(readers))

    def test_a_strict_load_fault_is_the_host_text(self):
        for exc in (ImportError('gone'), AttributeError('no ADAPTER'), registry.RegistryError('bad')):
            with self.subTest(exc=type(exc).__name__):
                readers = queueing.host_readers(self.loader(exc), strict=True)
                with self.assertRaises(verdict_entry.VerdictError) as got:
                    readers('agent_models')
                self.assertTrue(str(got.exception).startswith(
                    'cannot load the selected review host: '), got.exception)

    def test_a_load_fault_not_strict_answers_none(self):
        readers = queueing.host_readers(self.loader(ImportError('gone')), strict=False)
        self.assertIsNone(readers('agent_models'))

    def test_a_reader_whose_make_raises_is_the_reader_text(self):
        for exc in (ImportError('gone'), registry.RegistryError('bad')):
            with self.subTest(exc=type(exc).__name__):
                def make():
                    raise exc
                readers = queueing.host_readers(self.loader(self.module(agent_models=make)),
                                                strict=False)
                with self.assertRaises(verdict_entry.VerdictError) as got:
                    readers('agent_models')
                self.assertTrue(str(got.exception).startswith(
                    'cannot load the selected review reader: '), got.exception)

    def test_an_adapter_without_the_name_answers_none_and_one_with_it_its_reader(self):
        reader = object()
        readers = queueing.host_readers(self.loader(self.module(agent_verdict=lambda: reader),
                                                    self.module(agent_verdict=lambda: reader)),
                                        strict=True)
        self.assertIsNone(readers('agent_models'))
        self.assertIs(readers('agent_verdict'), reader)
        self.assertEqual(len(self.loads), 2)          # each ask loads afresh

    def test_a_fault_on_one_ask_then_a_good_load_on_the_next(self):
        reader = object()
        readers = queueing.host_readers(self.loader(ImportError('once'),
                                                    self.module(agent_models=lambda: reader)),
                                        strict=True)
        with self.assertRaises(verdict_entry.VerdictError):
            readers('agent_models')
        self.assertIs(readers('agent_models'), reader)

    def test_queue_answers_a_strict_load_fault_not_done_and_writes_nothing(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, tmp)
        readers = queueing.host_readers(self.loader(ImportError('gone')), strict=True)
        out = queueing.queue(tmp, tmp, entry(reviewer_id='agent-r1'), [], readers)
        self.assertEqual(out.code, queueing.NOT_DONE, out.lines)
        self.assertEqual(len(out.lines), 1)
        self.assertTrue(out.lines[0].startswith('NOT DONE: cannot load the selected review host: '),
                        out.lines)
        self.assertEqual(os.listdir(tmp), [])

    def test_queue_asks_no_reader_for_a_malformed_entry(self):
        readers = queueing.host_readers(self.loader(), strict=True)   # a load would pop an empty list
        tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, tmp)
        out = queueing.queue(tmp, tmp, entry(reviewer_id='agent-r1', tip='nothex'), [], readers)
        self.assertEqual(out.code, queueing.USAGE, out.lines)
        self.assertEqual(self.loads, [])


if __name__ == '__main__':
    unittest.main()
