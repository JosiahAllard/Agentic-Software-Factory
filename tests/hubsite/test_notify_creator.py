"""kitlib.hubsite.api pending: an item is for the session that created it (its `from` key) until
that session handles it. Nothing hands it to anyone else, however long it waits and whether or not its
session still runs (docs/hub-pm.md "Who handles a pending item").
"""
import threading
import time
import unittest

from kitlib.hubsite import api
from kitlib.hubsite.api import AGENT, OWNER

from tests.hubsite.test_api import FileViews
from tests.hubsite.test_direct_questions import DirectCase


class RouteCase(DirectCase):
    def setUp(self):
        super().setUp()
        self.t = [1000.0]
        self.api = api.Api(self.store, views=FileViews(), clock=self.api.clock,
                           session_keys=self.session_keys, now=lambda: self.t[0])

    def todo(self, who='kit', done=True):
        tid = self.ok('POST', '/todos', AGENT, {'title': 'x', 'commands': ['dir'],
                                                'from': who})['id']
        if done:
            self.ok('POST', '/todos/%s/done' % tid, OWNER, {})
        return tid

    def wait(self, timeout, **query):
        q = {'pending': '1', 'timeout': str(timeout)}
        q.update(query)
        return self.ok('GET', '/wait', AGENT, query=q)


class CreatorTest(RouteCase):
    def test_a_filed_question_stays_its_askers_past_4_h_and_never_goes_to_the_pm(self):
        qid = self.ask(**{'from': 'kit', 'record': {'repo': 'kit', 'id': 'EX-1'}})
        self.answer(qid)
        self.assertEqual(self.store.get('questions', qid)['status'], 'filed')
        self.assertEqual(self.ids(self.wait(0, **{'for': 'kit'})['pending']), [qid])
        self.t[0] += 4 * 3600 + 60                  # handed to kit, and not handled since
        self.keys.discard('kit')                    # stopped: its entry left sessions.json
        self.assertEqual([(p['id'], p['from'], p.get('filed')) for p in self.pending()],
                         [(qid, 'kit', True)])
        self.assertEqual(self.pending(**{'for': 'pm'}), [])
        self.assertEqual(self.wait(0, **{'for': 'pm'})['pending'], [])

    def test_a_to_do_from_a_free_text_name_stays_under_that_name_not_the_pms(self):
        tid = self.todo(who='worker')
        self.assertEqual([(p['id'], p['from']) for p in self.pending()], [(tid, 'worker')])
        self.assertEqual(self.ids(self.pending(**{'for': 'worker'})), [tid])
        self.assertEqual(self.pending(**{'for': 'pm'}), [])

    def test_an_acked_item_is_pending_for_nobody(self):
        tid = self.todo()
        self.pending(**{'for': 'kit'})
        self.ok('POST', '/todos/%s/ack' % tid, AGENT, {})
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.pending(**{'for': 'pm'}), [])
        self.assertEqual(self.pending(**{'for': 'kit'}), [])

    def test_a_creator_wait_ends_on_its_own_item_and_the_pm_wait_does_not(self):
        self.api = api.Api(self.store, clock=self.api.clock, session_keys=self.session_keys)
        out = {}

        def creator():
            out['kit'] = self.wait(20, **{'for': 'kit'})

        def pm():
            out['pm'] = self.wait(1, **{'for': 'pm'})
        kit = threading.Thread(target=creator)
        kit.start()
        self.addCleanup(kit.join, 30)
        time.sleep(0.2)
        tid = self.todo()
        kit.join(10)
        self.assertEqual(self.ids(out['kit']['pending']), [tid])
        pmt = threading.Thread(target=pm)
        pmt.start()
        self.addCleanup(pmt.join, 30)
        pmt.join(10)
        self.assertEqual((out['pm']['pending'], out['pm']['timed_out']), ([], True))


if __name__ == '__main__':
    unittest.main()
