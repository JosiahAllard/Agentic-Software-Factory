"""kitlib.hubsite.push: the hub tells the session that asked when the owner answers a question or
marks a to-do done, and keeps telling it until it picks it up
(docs/hub-push.md "Push notifications"). A fake delivery object stands in for the host's.
"""
import datetime
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock

from kitlib.config.user import HomeFenced
from kitlib.hubsite import api, auth, push, serve, servesources, store as store_mod
from kitlib.hubclient import settings as hub_settings
from kitlib.hubsite.api import AGENT, BASE, OWNER
from kitlib.hubsite.store import HubError, Store

from tests.hubsite import httpfix

OPTIONS = [{'label': 'first', 'description': 'b'}, {'label': 'second', 'description': 'c'}]
# ledger ids, built so no file holds a ruling id (tests/scrub)
R1 = 'R-' + '0001'
PLANTED = 'PUSHPROOF title text'
NOTE = 'PUSHPROOF note text'
SESSIONS = {'kit', 'zeta', 'xtra', 'sib'}


def entries(repo='kit'):
    """sessions.json's agent entries (PushCase.sessions): `kit` the main coordinator of `repo`,
    `xtra` and `sib` its extras (`by` kit), so Api derives the coordinators itself."""
    return [('kit', {'agent': True, 'repo': repo}),
            ('xtra', {'agent': True, 'repo': repo, 'by': 'kit'}),
            ('sib', {'agent': True, 'repo': repo, 'by': 'kit'})]


class Ticks(object):
    """The store's and Api's clock: a new whole second on every call, as the real one has."""

    def __init__(self):
        self.n = 0
        self.frozen = False

    def __call__(self):
        self.n += 0 if self.frozen else 1
        return '2026-01-02T%02d:%02d:%02d+00:00' % (self.n // 3600 % 24, self.n // 60 % 60, self.n % 60)


class FakePush(object):
    """deliver() records (recipient, text) and answers the state set for the recipient."""

    def __init__(self):
        self.calls = []
        self.states = {}
        self.ambiguous = set()
        self.got = threading.Event()

    def deliver(self, recipient, text):
        self.calls.append((recipient, text))
        self.got.set()
        return push.Sent(self.states.get(recipient, push.WRITTEN), 'name-' + recipient, 'sid',
                         recipient in self.ambiguous)

    def to(self, recipient):
        return [text for r, text in self.calls if r == recipient]


class PushCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='kit-hubpush-')
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folder = os.path.join(self.root, 'state')
        os.mkdir(self.folder)
        self.ticks = Ticks()
        self.store = Store.open(os.path.join(self.root, 'store'), clock=self.ticks)
        self.addCleanup(self.store.close)
        # `kit` is a configured repository (a story naming it goes to its coordinator); its one
        # coordinator session is its name, `xtra` and `sib` its extras: self.sessions stands in
        # for the machine's sessions.json (the home fence), read by Api's default hooks
        self.sessions = entries()
        sessions = mock.patch.object(api, '_launcher_entries', lambda: list(self.sessions))
        sessions.start()
        self.addCleanup(sessions.stop)
        self.api = api.Api(self.store, clock=self.ticks, session_keys=lambda: SESSIONS,
                           schedule_repos=lambda: [('kit', '', 'kit')], pm_folder=lambda: '')
        self.push = FakePush()
        self.t = 1000000.0
        self.worker = self.make()

    def make(self):
        w = push.PushWorker(self.store, self.api, self.push, self.folder, clock=lambda: self.t)
        w.begin()
        return w

    def ok(self, method, path, role, body=None, query=None):
        status, obj = self.api.call(method, BASE + path, role, body, query)
        self.assertEqual((status, obj.get('error')), (200, None), obj)
        return obj

    def ask(self, **kw):
        # every agent's question names its asker (`from`, required): `kit` unless given
        body = {'title': PLANTED, 'repo': 'kit', 'options': OPTIONS, 'from': 'kit'}
        if 'record' not in kw:
            body['class'] = 'go'            # a question needs a record or a class
        body.update(kw)
        return self.ok('POST', '/questions', AGENT, body)['id']

    def answer(self, qid, choice=0):
        self.ok('POST', '/questions/%s/answer' % qid, OWNER, {'choice': choice, 'note': NOTE})

    def todo(self, **kw):
        body = {'title': PLANTED, 'detail': NOTE, 'repo': 'kit', 'commands': ['dir'], 'from': 'kit'}
        body.update(kw)
        return self.ok('POST', '/todos', AGENT, body)['id']

    def done(self, tid, done=True):
        self.ok('POST', '/todos/%s/done' % tid, OWNER, {'done': done})

    def ack(self, tid):
        self.ok('POST', '/todos/%s/ack' % tid, AGENT, {})

    def pick_up(self, key):
        self.ok('GET', '/pending', AGENT, query={'for': key})

    def later(self, seconds):
        self.t += seconds
        self.worker.poll()

    def attempts(self, recipient):
        return [int(line.rsplit('attempt:', 1)[1].split()[0])
                for text in self.push.to(recipient) for line in text.splitlines()
                if line.startswith('[hub push]')]

    def undelivered(self):
        path = os.path.join(self.folder, push.UNDELIVERED)
        if not os.path.exists(path):
            return []
        with open(path, encoding='utf-8') as f:
            return [json.loads(line) for line in f]


class FiresTest(PushCase):
    def test_an_answer_pushes_once_to_the_asking_session_alone(self):
        qid = self.ask(**{'from': 'kit'})
        self.worker.poll()
        self.assertEqual(self.push.calls, [], 'an open question is nothing to push')
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _ in self.push.calls], ['kit'])
        self.assertIn('[hub push] question %s answered repo:kit from:kit route:kit attempt:1' % qid,
                      self.push.to('kit')[0])
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'pushed again with nothing new')

    def test_a_done_todo_pushes_once_to_its_session_alone(self):
        tid = self.todo(**{'from': 'kit'})
        self.worker.poll()
        self.done(tid)
        self.worker.poll()
        self.assertEqual([r for r, _ in self.push.calls], ['kit'])
        text = self.push.to('kit')[0]
        self.assertIn('[hub push] todo %s done repo:kit from:kit route:kit attempt:1' % tid, text)
        self.assertIn('A done mark is not proof: verify each step on disk, then: hub todo ack %s'
                      % tid, text)

    def test_a_done_todos_note_is_in_the_push_on_one_bounded_line_and_none_adds_no_line(self):
        plain = self.todo(**{'from': 'kit'})
        self.done(plain)
        self.worker.poll()
        self.assertNotIn("note", self.push.to('kit')[0])
        tid = self.todo(**{'from': 'kit'})
        long_note = 'sha256 = deadbeef\n' + 'z' * 1000
        self.ok('POST', '/todos/%s/done' % tid, OWNER, {'done': True, 'note': long_note})
        self.worker.poll()
        text = self.push.to('kit')[-1]
        lines = [l for l in text.splitlines() if "owner's note" in l]
        self.assertEqual(len(lines), 1)
        self.assertIn('sha256 = deadbeef zzz', lines[0])
        self.assertLess(len(lines[0]), push.TODO_NOTE_PUSH_MAX + 200)
        self.assertIn('hub todos show %s' % tid, lines[0])

    def test_an_answer_or_done_mark_whose_creator_is_gone_goes_once_to_its_repos_live_coordinator(self):
        # red proof: before this change both went to the creator alone, no-live-session each try
        # (Q-2626, owner, 2026-12-08; its text Q-2659's: the stand-in takes it up)
        for live, to in (({'kit'}, 'kit'), ((), 'zeta')):
            with self.subTest(live=live):
                self.push = ResolvingPush(live)
                self.worker = self.make()
                qid = self.ask(**{'from': 'zeta'})
                tid = self.todo(**{'from': 'zeta'})
                self.answer(qid)
                self.done(tid)
                self.worker.poll()
                self.assertEqual([r for r, _t in self.push.calls], [to])
                text = self.push.to(to)[0]
                if to == 'zeta':
                    continue                # nobody live: its creator, as before
                self.assertEqual(text.count('You stand in for zeta, which is not running: this '
                                            'is yours to take up.'), 2)
                self.assertIn('it stays zeta\'s', text)
                for step in ('todo ack', 'pending --for', 'questions done', 'no ack needed'):
                    self.assertNotIn(step, text, 'a stand-in never acts on the item')
                self.later(3 * 3600)
                self.assertEqual(self.attempts('kit'), [1, 1], 'told once')
                still = [p['id'] for p in self.ok('GET', '/pending', AGENT,
                                                   query={'for': 'zeta'})['items']]
                self.assertEqual(sorted(still), sorted([qid, tid]), 'still its creator\'s')

    def test_a_stand_in_is_found_by_the_configured_name_or_label_its_repo_gives(self):
        # the item's repo is a launcher label; the coordinator is keyed otherwise (Api.named_keys)
        self.api = api.Api(self.store, clock=self.ticks, session_keys=lambda: SESSIONS,
                           schedule_repos=lambda: [('apm', '', 'Some-Repo')],
                           coordinator_entries=lambda: [('kitc', {'agent': True,
                                                                  'repo': 'Some-Repo'})],
                           pm_folder=lambda: '')
        self.push = ResolvingPush({'kitc'})
        self.worker = self.make()
        self.done(self.todo(**{'from': 'zeta', 'repo': 'apm'}))
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kitc'])

    def test_a_stand_in_is_a_coordinator_never_a_live_key_a_free_text_repo_names(self):
        self.push = ResolvingPush({'zeta'})
        self.worker = self.make()
        self.done(self.todo(**{'from': 'ghost', 'repo': 'zeta'}))
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['ghost'])

    def test_a_stand_ins_overflow_names_its_items_and_never_its_pending(self):
        self.push = ResolvingPush({'kit'})
        self.worker = self.make()
        tids = [self.todo(**{'from': 'zeta'}) for _ in range(2)]
        for tid in tids:
            self.done(tid)
        with mock.patch.object(push, 'MAX_ITEMS', 1):
            self.worker.poll()
        text = self.push.to('kit')[0]
        self.assertNotIn('pending --for', text)
        self.assertIn('+1 more you stand in for (not running), each yours to take up: hub view',
                      text)
        self.assertTrue(any(text.endswith(t) for t in tids), text)

    def test_an_item_with_no_asker_is_pushed_to_nobody(self):
        # an older hub's question with no `from`, and the owner's own to-do: they stay on the hub
        qid = self.ask()
        self.store.update('questions', qid, {'from': None})
        self.answer(qid)
        self.ok('POST', '/todos', OWNER, {'title': PLANTED})
        self.worker.poll()
        self.later(3 * 3600)
        self.assertEqual(self.push.calls, [])

    def test_a_change_that_leaves_the_fingerprint_alone_pushes_nothing_new(self):
        # red proof: PushWorker._changed firing on every event, not only on `fp != old`, sends
        # the title change and the ack below at once, before the next slot
        tid = self.todo(**{'from': 'kit'})
        self.done(tid)
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1)
        self.store.update('todos', tid, {'title': 'changed'})
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'a title change pushed')
        self.ack(tid)
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'a pm_ack pushed')

    def test_a_reanswer_pushes_again(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.pick_up('kit')
        self.answer(qid, 1)
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 1])
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 1],
                         'a session that held it before is acknowledged by the written push')

    def test_a_session_that_picked_up_a_first_answer_or_done_before_the_worker_saw_it_hears_nothing(self):
        # red proof: PushWorker._fire without its `held and first` skip sends both once
        qid = self.ask(**{'from': 'kit'})
        tid = self.todo(**{'from': 'kit'})
        self.worker.poll()
        self.answer(qid)
        self.done(tid)
        self.pick_up('kit')
        self.worker.poll()
        self.later(3 * 3600)
        self.assertEqual(self.push.calls, [])

    def test_a_reanswer_in_the_same_second_pushes_again(self):
        # red proof: fingerprint() without the answer's digest sees the same status and time
        qid = self.ask(**{'from': 'kit'})
        self.ticks.frozen = True
        self.answer(qid)
        self.worker.poll()
        self.answer(qid, 1)
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 1])

    def test_a_reopen_pushes_once_and_is_not_retried_after_written(self):
        tid = self.todo(**{'from': 'kit'})
        self.done(tid)
        self.worker.poll()
        self.done(tid, False)
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 2)
        self.assertIn('[hub push] todo %s open' % tid, self.push.to('kit')[1])
        self.assertIn('Reopened by the owner', self.push.to('kit')[1])
        self.later(3 * 3600)
        self.assertEqual(len(self.push.calls), 2, 'a written reopen was sent again')


class RetryTest(PushCase):
    def test_written_and_not_acked_is_sent_again_on_the_schedule(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.later(push.SCHEDULE_S[0] - 1)
        self.assertEqual(self.attempts('kit'), [1])
        self.later(1)
        self.assertEqual(self.attempts('kit'), [1, 2])
        self.later(push.SCHEDULE_S[1])
        self.later(push.SCHEDULE_S[2])
        self.assertEqual(self.attempts('kit'), [1, 2, 3, 4])

    def test_an_uncertain_write_waits_for_the_next_slot(self):
        self.push.states['kit'] = push.UNCERTAIN
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.worker.poll()
        self.later(push.SCHEDULE_S[0] - 1)
        self.assertEqual(self.attempts('kit'), [1], 'an uncertain write was sent again at once')
        self.later(1)
        self.assertEqual(self.attempts('kit'), [1, 2])

    def test_a_deliver_that_raises_counts_as_uncertain(self):
        def boom(recipient, text):
            raise OSError('host fault')
        self.push.deliver = boom
        qid = self.ask()
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([(l['recipient'], l['reason']) for l in self.undelivered()],
                         [('kit', push.UNCERTAIN)])


class AckTest(PushCase):
    def test_the_session_picking_it_up_stops_its_pushes(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.pick_up('kit')
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1])

    def test_a_quiet_round_reads_no_owed_item_whole_and_an_ack_or_a_log_still_ends_it(self):
        # red proof: _acks reading each owed item whole (store.get) and fingerprinting it again
        # every round, so a round's cost grows with the outbox (KIT-HUB-PUSH-OUTBOX-GROWTH)
        kits, qids = self.ask(**{'from': 'kit'}), [self.ask(**{'from': 'zeta'}) for _ in range(3)]
        for qid in [kits] + qids:
            self.answer(qid)
        tid = self.todo(**{'from': 'zeta'})
        self.done(tid)
        self.worker.poll()
        self.pick_up('kit')
        self.later(1)                   # the pick-up, which writes nothing, still ends kit's
        self.assertEqual({k: sorted(e['recipients']) for k, e in self.worker._outbox.items()},
                         dict([('question:%s' % q, ['zeta']) for q in qids] + [('todo:' + tid, ['zeta'])]))
        whole, picked = [], []
        real_get, real_pick = self.store.get, self.store.pick

        def get(coll, doc_id):
            whole.append((coll, doc_id))
            return real_get(coll, doc_id)

        def pick(coll, doc_ids, fields):
            picked.append((coll, sorted(doc_ids), tuple(fields)))
            return real_pick(coll, doc_ids, fields)
        self.store.get, self.store.pick = get, pick
        self.later(10)                  # nothing due, nothing written: a quiet round
        del self.store.get, self.store.pick
        self.assertEqual([w for w in whole if w[1]], [], 'a quiet round read an owed item whole')
        self.assertEqual(sorted(picked), [('questions', sorted(qids), ('status', 'pm_ack')),
                                          ('todos', [tid], ('status', 'pm_ack'))])
        self.ack(tid)                   # a pm_ack and a log still acknowledge the asker
        self.store.update('questions', qids[0], {'status': 'logged'})
        self.later(10)
        self.assertEqual(sorted(self.worker._outbox), sorted('question:%s' % q for q in qids[1:]))
        self.assertEqual(self.attempts('zeta'), [1, 1, 1, 1], 'nothing was sent again')

    def test_an_ack_stops_the_asker(self):
        tid = self.todo()
        self.done(tid)
        self.worker.poll()
        self.ack(tid)
        self.later(3 * 3600)
        self.assertEqual(self.attempts('kit'), [1])

    def test_a_logged_question_stops_its_asker(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.store.update('questions', qid, {'status': 'logged'})
        self.later(3 * 3600)
        self.assertEqual((self.attempts('kit'), self.attempts('pm')), ([1], []))

    def test_a_filed_question_goes_on_pushing_its_asker_until_it_is_picked_up_or_logged(self):
        # red proof: the fingerprint's raw status (answered -> filed fires nothing and drops the
        # push) or a question acknowledged once it is no longer `answered`
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.store.update('questions', qid, {'status': 'filed'})
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 2], 'its asker reads it')
        self.store.update('questions', qid, {'status': 'logged'})
        self.later(3 * 3600)
        self.assertEqual((self.attempts('kit'), self.attempts('pm')), ([1, 2], []))

    def test_a_question_filed_before_the_worker_saw_it_answered_still_pushes_its_asker(self):
        qid = self.ask(**{'from': 'kit'})
        self.worker.poll()
        self.answer(qid)
        self.store.update('questions', qid, {'status': 'filed'})
        self.worker.poll()
        self.assertEqual([r for r, _ in self.push.calls], ['kit'])
        self.assertIn('question %s filed repo:kit from:kit route:kit' % qid, self.push.calls[0][1])
        self.pick_up('kit')
        self.later(3 * 3600)
        self.assertEqual(self.attempts('kit'), [1], 'picked up: the pushes end')

    def test_a_newer_answer_supersedes_the_push_in_flight(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 2])
        self.answer(qid, 1)
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 2, 1], 'the new answer starts afresh')

    def test_a_withdrawn_item_is_dropped(self):
        tid = self.todo(**{'from': 'kit'})
        self.done(tid)
        self.worker.poll()
        self.store.delete('todos', tid)
        self.later(3 * 3600)
        self.assertEqual(len(self.push.calls), 1)
        with open(os.path.join(self.folder, push.OUTBOX), encoding='utf-8') as f:
            self.assertEqual(json.load(f), {})


class CombineTest(PushCase):
    def test_items_due_together_go_to_a_recipient_in_one_message(self):
        ids = [self.todo() for _ in range(3)]
        for tid in ids:
            self.done(tid)
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1)
        for tid in ids:
            self.assertIn('todo %s done' % tid, self.push.calls[0][1])

    def test_past_max_items_the_message_says_how_many_more(self):
        with mock.patch.object(push, 'MAX_ITEMS', 2):
            for _ in range(3):
                self.done(self.todo())
            self.worker.poll()
            self.worker.poll()
            # red proof: PushWorker._send leaving the unlisted items due sends them in the next
            # round as a second message
            self.assertEqual(len(self.push.calls), 1, 'the items past MAX_ITEMS went out at once')
            self.later(push.SCHEDULE_S[0])
        self.assertTrue(self.push.calls[0][1].endswith('+1 more: hub pending --for kit'))
        self.assertEqual(len(self.push.calls), 2, 'one message per recipient per slot')
        self.assertEqual(self.attempts('kit'), [1, 1, 2, 2])


class UndeliveredTest(PushCase):
    def test_no_live_session_writes_one_line_without_the_items_text(self):
        # red proof: PushWorker._send without its `self._note(...)` for a state that is not
        # written leaves the log empty
        self.push.states['kit'] = push.NO_SESSION
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        lines = self.undelivered()
        self.assertEqual(len(lines), 1)
        self.assertEqual(set(lines[0]), {'ts', 'kind', 'id', 'status', 'recipient', 'name',
                                         'attempt', 'reason'})
        self.assertEqual((lines[0]['kind'], lines[0]['id'], lines[0]['recipient'],
                          lines[0]['attempt'], lines[0]['reason']),
                         ('question', qid, 'kit', 1, push.NO_SESSION))
        with open(os.path.join(self.folder, push.UNDELIVERED), encoding='utf-8') as f:
            raw = f.read()
        self.assertNotIn('PUSHPROOF', raw)

    def test_an_ambiguous_name_adds_a_line_even_when_written(self):
        self.push.ambiguous.add('kit')
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([l['reason'] for l in self.undelivered()], [push.AMBIGUOUS])

    def test_after_a_day_it_gives_up_with_one_line(self):
        self.push.states['kit'] = push.NO_SESSION
        qid = self.ask()
        self.answer(qid)
        self.worker.poll()
        while self.t < 1000000.0 + push.GIVE_UP_S + push.HOURLY_S:
            self.later(push.HOURLY_S)
        reasons = [l['reason'] for l in self.undelivered()]
        self.assertEqual(reasons.count(push.GAVE_UP), 1)
        self.assertEqual(reasons[-1], push.GAVE_UP)
        sent = len(self.push.calls)
        self.later(push.HOURLY_S)
        self.assertEqual(len(self.push.calls), sent, 'sent after giving up')

    def test_the_log_rotates_past_its_size(self):
        self.push.states['kit'] = push.NO_SESSION
        path = os.path.join(self.folder, push.UNDELIVERED)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('x' * 64)
        with mock.patch.object(push, 'LOG_MAX', 32):
            self.answer(self.ask())
            self.worker.poll()
        self.assertTrue(os.path.exists(path + '.1'))
        self.assertEqual(len(self.undelivered()), 1)


class RestartTest(PushCase):
    def test_the_outbox_outlives_the_worker_and_a_due_retry_still_goes(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.worker = self.make()
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'a written push was sent again at the start')
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 2])

    def test_an_item_answered_again_while_down_fires_afresh_at_the_start(self):
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.answer(qid, 1)
        self.worker = self.make()
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 1])

    def test_a_running_worker_saves_each_round_so_an_unclean_exit_loses_nothing(self):
        # red proof: PushWorker._run saving only in its `finally` leaves no outbox here, so the
        # restarted worker owes nothing (logoff or a closed console never reaches that finally)
        self.worker.start()
        self.addCleanup(self.worker.stop, push.STOP_S)
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        path = os.path.join(self.folder, push.OUTBOX)

        def owed():
            try:
                with open(path, encoding='utf-8') as f:
                    entry = json.load(f).get('question:%s' % qid, {})
            except (OSError, ValueError):
                return None
            return {r: st['attempt'] for r, st in entry.get('recipients', {}).items()}
        deadline = time.monotonic() + 10
        while owed() != {'kit': 1} and time.monotonic() < deadline:
            threading.Event().wait(0.05)
        self.assertEqual(owed(), {'kit': 1}, 'the running worker did not save its round')
        self.worker._save = lambda: None        # the process dies: no save on the way out
        self.assertTrue(self.worker.stop(push.STOP_S))
        self.assertEqual(len(self.push.calls), 1)
        self.worker = self.make()
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'the restart sent again at once')
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 2])

    def test_an_outbox_entry_with_no_status_is_dropped_and_the_others_still_go(self):
        # red proof: without the key checks in _entry_ok the entry survives begin() and every
        # round raises KeyError in _send, so the intact entry is never retried
        q1 = self.ask(**{'from': 'kit'})
        self.answer(q1)
        q2 = self.ask(**{'from': 'kit'})
        self.answer(q2)
        self.worker.poll()
        path = os.path.join(self.folder, push.OUTBOX)
        with open(path, encoding='utf-8') as f:
            outbox = json.load(f)
        del outbox['question:%s' % q2]['status']
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(outbox, f)
        self.worker = self.make()
        self.assertNotIn('question:%s' % q2, self.worker._outbox)
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 1, 2])
        self.assertNotIn(q2, ''.join(self.push.to('kit')[1:]))

    def test_outbox_entries_with_a_bad_repo_from_status_or_first_at_are_dropped(self):
        ids = [self.ask(**{'from': 'kit'}) for _ in range(8)]
        for qid in ids:
            self.answer(qid)
        self.worker.poll()
        path = os.path.join(self.folder, push.OUTBOX)
        with open(path, encoding='utf-8') as f:
            outbox = json.load(f)
        keys = ['question:%s' % q for q in ids]
        del outbox[keys[1]]['repo']
        outbox[keys[2]]['from'] = 5
        outbox[keys[3]]['status'] = 5
        del outbox[keys[4]]['first_at']
        outbox[keys[5]]['repo'] = 5
        outbox[keys[6]]['first_at'] = 'x'
        outbox[keys[7]]['first_at'] = True
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(outbox, f)
        self.worker = self.make()
        self.assertEqual(sorted(self.worker._outbox), [keys[0]])
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1] * 8 + [2])
        self.assertNotIn(ids[1], ''.join(self.push.to('kit')[1:]))

    def test_a_superseded_approval_is_not_read_again_at_every_round(self):
        # red proof: _tick rebuilding the phase without `superseded` reads 'decided' while the
        # fingerprint holds None, so each round runs _changed (a store.get) for it
        self.store.put('approvals', 'A-001', {
            'title': 'T', 'op': 'x', 'line': 'x', 'args_sha256': 'a' * 64,
            'status': 'approved', 'kind': 'op', 'repo': 'kit', 'created_at': '1970-01-12T13:00:00+00:00',
            'decided_at': '1970-01-12T13:46:00+00:00', 'superseded': {'by': 'A-002'}})
        self.worker = self.make()
        gets = []
        real = self.store.get

        def counting(coll, doc_id):
            gets.append((coll, doc_id))
            return real(coll, doc_id)
        self.store.get = counting
        self.worker.poll()
        self.worker.poll()
        self.assertEqual([g for g in gets if g[0] == 'approvals'], [])

    def test_a_broken_outbox_is_set_aside_and_read_as_empty(self):
        path = os.path.join(self.folder, push.OUTBOX)
        for i, bad in enumerate([b'\0' * 900, b'{"question:Q-001": {"kind": "question"}, "x": 1',
                                 b'[]']):
            with open(path, 'wb') as f:
                f.write(bad)
            self.worker = self.make()
            moved = os.path.join(self.folder, '_corrupt', push.OUTBOX + ('.%d' % i if i else ''))
            self.assertEqual(self.worker.status().get('set_aside'), moved)
            with open(moved, 'rb') as f:
                self.assertEqual(f.read(), bad, 'the bad bytes are kept for the owner')
            self.assertFalse(os.path.exists(path))
            self.worker.poll()
            self.assertEqual(self.push.calls, [])
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        with open(path, encoding='utf-8') as f:
            self.assertIn('question:%s' % qid, json.load(f), 'the fresh outbox is saved')

    def test_a_good_outbox_has_no_set_aside(self):
        self.assertIn('set_aside', self.worker.status())
        self.assertIsNone(self.worker.status()['set_aside'])

    def test_an_outbox_that_cannot_be_moved_is_never_written_over(self):
        path = os.path.join(self.folder, push.OUTBOX)
        bad = b'\0' * 900
        with open(path, 'wb') as f:
            f.write(bad)
        with mock.patch('kitlib.fs.replace.place_new', side_effect=PermissionError(13, 'denied')):
            self.worker = self.make()
        said = self.worker.status().get('set_aside')
        self.assertTrue(str(said).startswith('not moved: '), said)
        self.assertTrue(str(said).endswith('; outbox not saved'), said)
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'the worker still delivers')
        self.worker._save()
        with open(path, 'rb') as f:
            self.assertEqual(f.read(), bad, 'the unmoved outbox was written over')
        self.assertEqual(self.worker.status()['set_aside'], said, 'it holds for the worker\'s life')

    def test_an_outbox_that_cannot_be_read_is_never_written_over(self):
        path = os.path.join(self.folder, push.OUTBOX)
        os.mkdir(path)                  # open() fails, not FileNotFoundError: neither read nor moved
        self.worker = self.make()
        said = self.worker.status().get('set_aside')
        self.assertTrue(str(said).startswith('not read: '), said)
        self.assertTrue(str(said).endswith('; outbox not saved'), said)
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'the worker still delivers')
        self.worker._save()
        self.assertTrue(os.path.isdir(path), 'the unread outbox was replaced')
        self.assertEqual(os.listdir(path), [])
        self.assertEqual(os.listdir(self.folder), [push.OUTBOX], 'nothing set aside or written')

    def test_the_outbox_is_fsynced_before_it_replaces_the_file(self):
        order = []
        real = os.replace
        qid = self.ask(**{'from': 'kit'})
        self.answer(qid)
        with mock.patch('os.fsync', side_effect=lambda fd: order.append('fsync')), \
                mock.patch('os.replace', side_effect=lambda a, b: order.append('replace') or real(a, b)):
            self.worker.poll()
        self.assertEqual(order[:2], ['fsync', 'replace'])
        with open(os.path.join(self.folder, push.OUTBOX), encoding='utf-8') as f:
            self.assertIn('question:%s' % qid, json.load(f))


class ResetTest(unittest.TestCase):
    def test_a_reset_rebaselines_without_pushing_again_and_fires_only_real_changes(self):
        root = tempfile.mkdtemp(prefix='kit-hubpush-')
        self.addCleanup(shutil.rmtree, root, True)
        ticks = Ticks()
        with mock.patch.object(store_mod, 'RING', 8):
            st = Store.open(os.path.join(root, 'store'), clock=ticks)
        self.addCleanup(st.close)
        a = api.Api(st, clock=ticks, session_keys=lambda: {'kit'})
        fake = FakePush()
        w = push.PushWorker(st, a, fake, root, clock=lambda: 5.0)
        w.begin()

        def call(method, path, role, body):
            status, obj = a.call(method, BASE + path, role, body)
            self.assertEqual(status, 200, obj)
            return obj
        qid = call('POST', '/questions', AGENT, {'title': 't', 'options': OPTIONS, 'from': 'kit',
                                                 'class': 'go'})['id']
        call('POST', '/questions/%s/answer' % qid, OWNER, {'choice': 0})
        w.poll()
        self.assertEqual(len(fake.calls), 1)
        tid = call('POST', '/todos', AGENT, {'title': 't', 'commands': ['dir'], 'from': 'kit'})['id']
        for i in range(20):
            st.update('todos', tid, {'title': 't%d' % i})
        self.assertTrue(st.changes_since(w._rev).reset)
        w.poll()
        self.assertEqual(len(fake.calls), 1, 'a reset pushed what was pushed already')
        call('POST', '/todos/%s/done' % tid, OWNER, {'done': True})
        for i in range(20):
            st.update('todos', tid, {'title': 'u%d' % i})
        w.poll()
        self.assertEqual([r for r, _ in fake.calls[1:]], ['kit'], 'a done hidden by a reset')
        self.assertIn('todo %s done' % tid, fake.calls[1][1])


class ApplyEventTest(unittest.TestCase):
    """The hub's apply of an approved change (docs/hub-push.md): its commit fires `applied`, a
    failed apply `unapplied`, once for each try."""
    NOW = datetime.datetime(1970, 1, 12, 14, 0, tzinfo=datetime.timezone.utc)
    DOC = {'status': 'approved', 'repo': 'kit', 'title': 'T', 'head': 'a' * 40, 'files': [],
           'created_at': '1970-01-12T13:00:00+00:00', 'decided_at': '1970-01-12T13:46:00+00:00'}

    def fires(self, doc, before):
        return push.trigger('approval', doc, push.fingerprint('approval', before, self.NOW),
                            self.NOW)

    def test_the_hubs_commit_fires_applied(self):
        done = dict(self.DOC, status='consumed', commit='c' * 40,
                    applied={'by': 'hub', 'branch': 'kit/w', 'worktree': 'W'})
        self.assertEqual(self.fires(done, self.DOC), 'applied')
        self.assertNotEqual(self.fires(done, done), 'applied')
        self.assertIn('A-1', push.guidance('approval', 'A-1', 'applied', 'kit'))

    def test_a_failed_apply_fires_unapplied_once_per_try(self):
        failed = dict(self.DOC, apply={'at': '1970-01-12T13:46:00+00:00', 'error': 'drift'})
        self.assertEqual(self.fires(failed, self.DOC), 'unapplied')
        self.assertNotEqual(self.fires(failed, failed), 'unapplied')
        again = dict(failed, apply={'at': '1970-01-12T13:50:00+00:00', 'error': 'drift'})
        self.assertEqual(self.fires(again, failed), 'unapplied')
        self.assertIn('approvals apply A-1', push.guidance('approval', 'A-1', 'unapplied', 'kit'))


class TextTest(PushCase):
    def test_the_text_never_carries_a_title_a_note_or_an_answer(self):
        qid = self.ask(**{'from': 'kit'})
        tid = self.todo(**{'from': 'kit'})
        self.answer(qid)
        self.done(tid)
        self.worker.poll()
        self.assertTrue(self.push.calls)
        for _r, text in self.push.calls:
            self.assertNotIn('PUSHPROOF', text)
            self.assertNotIn('first', text)
            self.assertNotIn('<', text)
            self.assertNotIn('>', text)
        with open(os.path.join(self.folder, push.OUTBOX), encoding='utf-8') as f:
            self.assertNotIn('PUSHPROOF', f.read())

    def test_a_story_pushes_no_free_text(self):
        self.ok('POST', '/stories', OWNER, {'repo': 'kit', 'title': PLANTED, 'story': NOTE})
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1)
        self.assertNotIn('PUSHPROOF', self.push.calls[0][1])

    def test_header_fields_are_cut_to_a_safe_set(self):
        self.assertEqual(push.field('a b<c>\n' + 'x' * 80), ('a_b_c__' + 'x' * 80)[:64])
        self.assertEqual(push.field(None), '-')


class StoryTest(PushCase):
    def story(self):
        return self.ok('POST', '/stories', OWNER, {'repo': 'kit', 'title': 't', 'story': 's'})['id']

    def test_a_submitted_story_pushes_to_its_repos_coordinator_once_until_its_status_changes(self):
        sid = self.story()
        self.worker.poll()
        self.assertEqual([r for r, _ in self.push.calls], ['kit'])
        self.assertIn('[hub push] story %s submitted repo:kit from:- route:kit attempt:1' % sid,
                      self.push.to('kit')[0])
        self.assertIn('hub stories set %s' % sid, self.push.to('kit')[0])
        self.worker.poll()
        self.assertEqual(len(self.push.calls), 1, 'pushed again with nothing new')
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 2], 'not picked up: tried again on the schedule')
        self.ok('POST', '/stories/%s' % sid, AGENT, {'status': 'review', 'if_version': 1})
        self.later(push.SCHEDULE_S[1])
        self.assertEqual(self.attempts('kit'), [1, 2], 'its status changed: acknowledged')
        self.assertEqual(self.worker.status()['undelivered'], 0)

    def test_a_story_naming_no_configured_repository_is_pushed_to_nobody(self):
        self.ok('POST', '/stories', OWNER, {'repo': 'elsewhere', 'title': 't', 'story': 's'})
        self.worker.poll()
        self.later(3 * 3600)
        self.assertEqual(self.push.calls, [])

    def test_a_story_is_pushed_to_the_key_pending_lists_it_for(self):
        # one rule (Api.named_keys) for both: the configured repository it names, and the kit's
        # records under the PM folder's name (any case) to the kit's coordinator
        self.api.pm_folder, self.api.kit_key = (lambda: 'pmrepo'), (lambda: 'kit')
        ids = {repo: self.ok('POST', '/stories', OWNER, {'repo': repo, 'title': 't',
                                                         'story': 's'})['id']
               for repo in ('kit', 'PmRepo', 'elsewhere')}
        self.worker.poll()
        pushed = {line.split()[3] for text in self.push.to('kit') for line in text.splitlines()
                  if line.startswith('[hub push] story ')}
        self.assertEqual([r for r, _ in self.push.calls], ['kit'])
        listed = {d['id'] for d in self.ok('GET', '/pending', AGENT, query={'for': 'kit'})['items']
                  if d['kind'] == 'story'}
        self.assertEqual(pushed, {ids['kit'], ids['PmRepo']})
        self.assertEqual(listed, pushed)
        owner = {d['id']: d['from'] for d in self.ok('GET', '/pending', OWNER)['items']}
        self.assertEqual(owner[ids['elsewhere']], '', 'naming none: the owner keeps it')

    def test_the_outbox_keeps_a_story_push_across_a_restart(self):
        self.push.states['kit'] = push.NO_SESSION
        self.story()
        self.worker.poll()
        self.push.states['kit'] = push.WRITTEN
        self.worker = self.make()
        self.later(push.SCHEDULE_S[0])
        self.assertEqual(self.attempts('kit'), [1, 2])


class WatcherTest(PushCase):
    """`watcher` is the hub's session-watch job (push module docstring "Watcher"): its health
    block read on the thread, healthy per pmwatch.session_job_healthy."""

    def setUp(self):
        super().setUp()
        self.block = [None]
        self.worker = push.PushWorker(self.store, self.api, self.push, self.folder,
                                      clock=lambda: self.t, jobs=self.read)
        self.worker.begin()

    def read(self):
        b = self.block[0]
        return {} if b is None else {'session-watch': b}

    def watch(self, ok_age=None, failures=0, after=0, block=True):
        """One read, `after` seconds on: a block whose last success is `ok_age` old (None: no
        success yet), or no block at all (block False)."""
        self.t += after
        self.block[0] = None if not block else {
            'failures': failures, 'runs': 1, 'ok_at': None if ok_age is None else self.t - ok_age}
        self.worker.watch()

    def test_a_job_never_seen_healthy_pushes_nothing(self):
        self.watch(block=False)
        self.watch(None, after=60)
        self.watch(push.pmwatch.SESSION_JOB_STALE_S + 1, after=60)
        self.assertEqual(self.push.calls, [])
        self.assertEqual(self.worker.watcher_status(),
                         {'state': 'down', 'age': push.pmwatch.SESSION_JOB_STALE_S + 1})

    def test_a_job_gone_stale_is_down_and_pushed_to_nobody(self):
        # red proof: a watcher-down push to any session (it shows in hub health instead)
        stale = push.pmwatch.SESSION_JOB_STALE_S + 5
        self.watch(10)
        self.assertEqual(self.worker.watcher_status(), {'state': 'up', 'age': 10})
        self.watch(stale, after=60)
        self.assertEqual(self.worker.watcher_status(), {'state': 'down', 'age': stale})
        for _ in range(3):
            self.watch(stale, after=push.SCHEDULE_S[-1])
        self.assertEqual(self.push.calls, [])
        self.assertEqual(self.undelivered(), [])

    def test_a_job_failing_in_a_row_is_down_though_its_last_success_is_fresh(self):
        self.watch(10)
        self.watch(5, failures=push.pmwatch.SESSION_JOB_FAILS, after=60)
        self.assertEqual(self.worker.watcher_status(), {'state': 'down', 'age': 5})

    def test_a_job_that_only_skips_is_down(self):
        self.watch(10)
        self.watch(None, after=60)                  # no ok_at: a skip is no success
        self.assertEqual(self.worker.watcher_status(), {'state': 'down', 'age': None})

    def test_a_job_that_goes_missing_is_none(self):
        self.watch(10)
        self.watch(block=False, after=60)
        self.assertEqual(self.worker.watcher_status(), {'state': 'none', 'age': None})
        self.assertEqual(self.push.calls, [])

    def test_the_default_job_reader_is_the_api_s_health_jobs(self):
        self.worker.jobs = None
        self.api.jobs_status = lambda: {'session-watch': {'failures': 0, 'ok_at': self.t}}
        self.worker.watch()
        self.assertEqual(self.worker.watcher_status(), {'state': 'up', 'age': 0})
        self.t += 60
        self.api.jobs_status = lambda: {}
        self.worker.watch()
        self.assertEqual(self.worker.watcher_status(), {'state': 'none', 'age': None})

    def test_a_job_reader_that_raises_is_none(self):
        self.watch(10)

        def broken():
            raise RuntimeError('boom')
        self.worker.jobs = broken
        self.t += 60
        self.worker.watch()
        self.assertEqual(self.worker.watcher_status(), {'state': 'none', 'age': None})

    def test_poll_never_reads_the_job_status(self):
        self.worker.jobs = lambda: self.fail('poll read the job status')
        self.worker.poll()

    def test_the_thread_reads_the_job_status(self):
        read = threading.Event()

        def reader():
            read.set()
            return {}
        self.worker = push.PushWorker(self.store, self.api, self.push, self.folder, jobs=reader)
        self.worker.start()
        self.addCleanup(self.worker.stop, push.STOP_S)
        self.assertTrue(read.wait(10), 'the running worker never read the job status')


class ThreadTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: self.assertEqual(httpfix.http_threads(), [],
                                                 'a listener thread outlived its test'))
        self.root = tempfile.mkdtemp(prefix='kit-hubpush-')
        self.addCleanup(shutil.rmtree, self.root, True)
        self.tokens = os.path.join(self.root, 'tokens')
        self.folder = os.path.join(self.root, 'state')
        os.mkdir(self.folder)
        self.settings = hub_settings.settings(None)._replace(
            port=0, store=os.path.join(self.root, 'store'))
        self.lines = []

    def test_the_hub_runs_the_worker_and_closes_it_around_the_store(self):
        fake = FakePush()
        hub = serve.build(self.settings, servesources.Sources(tokens=self.tokens, push=fake,
                                                       push_dir=self.folder,
                                                       static_dir=os.path.join(self.root, 'web')),
                          log=lambda level, text: self.lines.append((level, text)))
        self.addCleanup(hub.close)
        self.assertIsInstance(hub.push, push.PushWorker)
        self.assertTrue(any('push notifications on' in n for n in hub.notes))
        hub.api._session_keys = lambda: {'kit'}     # not the machine's sessions.json
        hub.start()
        status, obj = hub.api.call('POST', BASE + '/questions', AGENT,
                                   {'title': 't', 'options': OPTIONS, 'class': 'go', 'from': 'kit'})
        self.assertEqual(status, 200, obj)
        status, obj = hub.api.call('POST', BASE + '/questions/%s/answer' % obj['id'], OWNER,
                                   {'choice': 0})
        self.assertEqual(status, 200, obj)
        self.assertTrue(fake.got.wait(10), 'the running worker pushed nothing')
        order = []
        real_stop, real_close = hub.push.stop, hub.store.close

        def stop(timeout=push.STOP_S):
            order.append(('push.stop', timeout))
            return real_stop(timeout)

        def close():
            order.append(('store.close',))
            return real_close()
        hub.push.stop, hub.store.close = stop, close
        thread = hub.push._thread
        self.assertTrue(hub.close(timeout=3))
        # red proof: Hub.close joining for min(timeout, STOP_S) cuts a deliver in flight short
        self.assertEqual(order, [('push.stop', 0), ('store.close',), ('push.stop', push.STOP_S)])
        self.assertFalse(thread.is_alive())
        with open(os.path.join(self.folder, push.OUTBOX), encoding='utf-8') as f:
            self.assertIn('question:', f.read())

    def test_no_push_without_a_folder(self):
        hub = serve.build(self.settings, servesources.Sources(tokens=self.tokens, push=FakePush(),
                                                       static_dir=os.path.join(self.root, 'web')))
        self.addCleanup(hub.close)
        self.assertIsNone(hub.push)

    def test_a_worker_that_will_not_start_leaves_the_hub_serving(self):
        hub = serve.build(self.settings, servesources.Sources(tokens=self.tokens, push=FakePush(),
                                                       push_dir=self.folder,
                                                       static_dir=os.path.join(self.root, 'web')),
                          log=lambda level, text: self.lines.append((level, text)))
        self.addCleanup(hub.close)
        hub.push.begin = mock.Mock(side_effect=OSError('nope'))
        self.assertTrue(hub.start())
        self.assertIsNone(hub.push)
        self.assertIn('push notifications did not start', ' '.join(t for _l, t in self.lines))
        self.assertTrue(hub.close(timeout=3))


class RecordViews(object):
    """The record view and its write for a question bound to record EX-1 of repo kit: the
    record's state line is `before` until an answer is filed, then `after` (what plan_answer
    leaves). `fail`: the HubError the write raises; `during`: run once inside the next write,
    before it is done (the push worker polling while the answer is being filed)."""

    def __init__(self, before='open', after=None):
        self.before, self.after = before, before if after is None else after
        self.filed, self.fail, self.during = False, None, None
        self.also = {}      # repo -> record id it also holds (besides kit's EX-1)

    def record(self, repo, id):
        if not (repo.lower() == 'kit' and id == 'EX-1' or self.also.get(repo.lower()) == id):
            raise HubError('not_found', 'no such record', 'id')
        state = self.after if self.filed else self.before
        return {'repo': repo, 'id': id, 'where': 'open',
                'fields': [['id', id], ['state', state]]}

    def record_answer(self, repo, id, qid, at, title, label, note, via, other, waiting):
        during, self.during = self.during, None
        if during is not None:
            during()
        if self.fail is not None:
            raise self.fail
        self.filed = True
        return {'lines': []}


class ResolvingPush(FakePush):
    """FakePush with resolve(key): the live session of `key`, None when none (`live`)."""

    def __init__(self, live=()):
        FakePush.__init__(self)
        self.live, self.resolved = set(live), []

    def resolve(self, key):
        self.resolved.append(key)
        return ('sid-' + key) if key in self.live else None


class ApprovalRouteTest(PushCase):
    """An approval goes to its repository's coordinator by session, as the kit's `kit`, not by the
    repository's name, which no session has (docs/hub-push.md "Push notifications")."""
    NAME = 'Example-Repo'
    REPO = 'example.org/team/kit'

    def route(self, live):
        self.sessions = entries(self.NAME) + [('zeta', {'agent': True, 'repo': 'Other-Repo'})]
        self.api = api.Api(self.store, clock=self.ticks, session_keys=lambda: SESSIONS,
                           repo_name=lambda repo: self.NAME if repo == self.REPO else None)
        self.push = ResolvingPush(live)
        self.push.states[self.NAME] = push.NO_SESSION      # no session is keyed by the name
        self.worker = self.make()

    def decide(self):
        self.store.put('approvals', 'A-001', {
            'title': 'T', 'op': 'x', 'line': 'x', 'args_sha256': 'a' * 64,
            'status': 'approved', 'kind': 'op', 'repo': self.REPO,
            'created_at': '1970-01-12T13:00:00+00:00', 'decided_at': '1970-01-12T13:46:00+00:00'})
        self.worker.poll()

    def test_an_approval_is_written_to_its_live_coordinator_keyed_otherwise_than_its_repo(self):
        # red proof: before this change it went to the repository's name, NO_SESSION every try
        self.route({'kit'})
        self.decide()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.assertIn(' route:kit attempt:1', self.push.to('kit')[0])
        self.assertEqual(self.undelivered(), [], 'every try was written')
        self.assertEqual(self.worker._outbox, {}, 'sent once: nothing more is owed')
        self.later(push.schedule(1))
        self.assertEqual(self.attempts('kit'), [1])

    def test_an_approval_push_skips_an_extra(self):
        # xtra and sib are extras of the repository (`by` kit): never its coordinator
        self.route({'sib'})
        self.push.states['kit'] = push.NO_SESSION
        self.decide()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'], 'waits on the main key')

    def test_with_no_coordinator_live_it_waits_on_the_coordinators_session_key(self):
        self.route(())
        self.push.states['kit'] = push.NO_SESSION
        self.decide()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.assertEqual([(u['recipient'], u['reason']) for u in self.undelivered()],
                         [('kit', push.NO_SESSION)])
        self.push.live.add('kit')               # the coordinator starts
        del self.push.states['kit']
        self.later(push.schedule(1))
        self.assertEqual(self.attempts('kit'), [1, 2])
        self.assertEqual(self.push.to(self.NAME), [])
        self.assertEqual(self.worker._outbox, {}, 'its written try ends it')

    def test_an_approval_its_coordinator_already_holds_is_not_pushed_to_it_again(self):
        # the held compare is against the key it goes to, `kit`: one against the repository's
        # name would push it to `kit` all the same. handed_to stands in for the hand-over: Api
        # pending lists an approval as its repo_key's, so no `pending --for kit` makes this one
        self.route({'kit'})
        self.api.handed_to = lambda kind, doc_id: 'kit' if (kind, doc_id) == ('approval', 'A-001') else None
        self.decide()
        self.later(push.schedule(1))
        self.assertEqual(self.push.calls, [])
        self.assertEqual(self.worker._outbox, {})


class FiledPushCase(PushCase):
    """A question bound to a record, answered and filed through the Api: who hears it depends on
    what the filing did to the record (docs/hub-push.md "Push notifications", "Filed answers")."""

    def bind(self, before, after=None, live=None):
        self.views = RecordViews(before, after)
        self.api = api.Api(self.store, views=self.views, clock=self.ticks,
                           session_keys=lambda: SESSIONS,
                           schedule_repos=lambda: [('kit', '', 'kit')])
        if live is not None:
            self.push = ResolvingPush(live)
        self.worker = self.make()

    def ask_bound(self, asker='kit'):
        return self.ask(**{'from': asker, 'record': {'repo': 'kit', 'id': 'EX-1'}})

    def promote(self, qid):
        self.ok('POST', '/questions/%s/answer' % qid, OWNER, {'standing': True})

    def log(self, qid):
        version = self.store.get('questions', qid)['version']
        self.ok('POST', '/questions/%s/log' % qid, AGENT, {'if_version': version})


class EndedPushTest(FiledPushCase):
    """A question the hub closed because its record ended (api.END_BY): its asker hears it once,
    through the push alone, or the record's coordinator when the asker is not running."""

    def end(self, qid, how='closed'):
        version = self.store.get('questions', qid)['version']
        self.store.update('questions', qid, {
            'status': 'done', 'done_by': api.END_BY, 'done_why': 'record %s: kit:EX-1' % how,
            'done_at': self.ticks(), 'via': 'hub-refile'}, if_version=version)

    def test_an_ended_question_goes_once_to_its_asker_naming_the_record_and_how(self):
        self.bind('open', live={'zeta'})
        qid = self.ask_bound(asker='zeta')
        self.worker.poll()
        self.end(qid, 'retired')
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['zeta'])
        text = self.push.to('zeta')[0]
        self.assertIn('[hub push] question %s done' % qid, text)
        self.assertIn('kit:EX-1 ended (retired)', text)
        self.assertIn('no answer is coming', text)
        self.later(3 * 3600)
        self.assertEqual(self.attempts('zeta'), [1], 'told once, written')
        self.assertEqual(self.worker._outbox, {})

    def test_an_ended_question_of_an_asker_not_running_goes_once_to_the_records_coordinator(self):
        self.bind('open', live={'kit'})
        qid = self.ask_bound(asker='zeta')
        self.worker.poll()
        self.end(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        text = self.push.to('kit')[0]
        self.assertTrue(text.split('\n')[1].startswith(
            'You stand in for zeta, which is not running: this is yours to take up.'), text)
        self.assertIn('kit:EX-1 ended (closed)', text)
        self.assertIn('tell it the question ended', text)
        self.later(3 * 3600)
        self.assertEqual(self.attempts('kit'), [1])

    def test_with_nobody_live_it_is_the_askers_all_the_same(self):
        self.bind('open', live=())
        qid = self.ask_bound(asker='zeta')
        self.worker.poll()
        self.end(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['zeta'])


class FiledRecipientsTest(FiledPushCase):

    def test_an_answer_filed_into_a_pulled_record_goes_to_its_asker_alone(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.assertEqual(self.store.get('questions', qid)['filed_as'], 'pulled')
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.assertIn('filed into record kit:EX-1, which is being worked on', self.push.to('kit')[0])
        self.assertIn('hub pending --for kit', self.push.to('kit')[0])
        self.later(130)
        self.assertEqual(self.attempts('kit'), [1, 2], 'the asker is told until it picks it up')
        self.pick_up('kit')
        self.later(400)
        self.assertEqual(self.attempts('kit'), [1, 2])
        self.assertEqual(self.push.to('pm'), [])

    def test_a_held_answer_goes_to_its_live_asker_saying_the_record_stays_as_it_was(self):
        # red proof: before this change a held filing pushed to nobody
        self.bind('blocked', live={'zeta'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.assertEqual(self.store.get('questions', qid)['filed_as'], 'held')
        self.assertEqual([r for r, _t in self.push.calls], ['zeta'],
                         'one push, to the asker: no separate answered push besides it')
        text = self.push.to('zeta')[0]
        self.assertIn('[hub push] question %s filed' % qid, text)
        self.assertIn('does not free record kit:EX-1', text)
        self.assertIn('stays as it was', text)
        self.assertIn('hub pending --for zeta', text)
        self.later(130)
        self.assertEqual(self.attempts('zeta'), [1, 2], 'the asker is told until it picks it up')
        self.pick_up('zeta')
        self.later(400)
        self.assertEqual(self.attempts('zeta'), [1, 2])
        self.assertEqual(self.push.to('pm'), [])

    def test_a_held_answer_whose_asker_is_gone_goes_to_the_records_coordinator_once(self):
        self.bind('blocked', live={'kit'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.later(130)
        self.later(400)
        self.assertEqual(self.store.get('questions', qid)['filed_as'], 'held')
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        text = self.push.to('kit')[0]
        self.assertIn('does not free record kit:EX-1', text)
        self.assertIn('You stand in for zeta', text)
        self.assertIn('hub view %s' % qid, text)

    def test_a_held_or_freed_answer_with_nobody_live_stays_owed_to_its_asker(self):
        for after, filed_as in ((None, 'held'), ('open', 'freed')):
            for push_obj in ('no resolve', 'none live'):
                with self.subTest(filed_as=filed_as, push=push_obj):
                    self.push = FakePush()
                    self.bind('blocked', after, live=None if push_obj == 'no resolve' else ())
                    qid = self.ask_bound()
                    self.answer(qid)
                    self.worker.poll()
                    self.assertEqual(self.store.get('questions', qid)['filed_as'], filed_as)
                    self.assertEqual([r for r, _t in self.push.calls], ['kit'],
                                     'tried at its asker, which reads it at its next start anyway')
                    self.assertIn(qid, [p['id'] for p in self.ok('GET', '/pending', AGENT,
                                                                  query={'for': 'kit'})['items']])

    def test_a_freed_answer_goes_to_its_live_asker(self):
        # red proof: before this change a freed filing with a live session pushed to nobody
        for live in ({'zeta'}, {'zeta', 'kit'}):    # the asker is preferred to the coordinator
            with self.subTest(live=live):
                self.bind('blocked', 'open', live=live)
                qid = self.ask_bound(asker='zeta')
                self.answer(qid)
                self.worker.poll()
                self.assertEqual(self.store.get('questions', qid)['filed_as'], 'freed')
                self.assertEqual([r for r, _t in self.push.calls], ['zeta'])
                text = self.push.to('zeta')[0]
                self.assertIn('frees record kit:EX-1', text)
                self.assertIn('hub pending --for zeta', text)
                self.later(130)
                self.assertEqual(self.attempts('zeta'), [1, 2], 'until it picks it up')
                self.pick_up('zeta')
                self.later(400)
                self.assertEqual(self.attempts('zeta'), [1, 2])
                self.assertEqual(self.push.to('pm'), [])

    def test_a_freed_answer_whose_asker_is_gone_goes_to_the_records_coordinator_once(self):
        self.bind('blocked', 'open', live={'kit'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.later(130)
        self.later(400)
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        text = self.push.to('kit')[0]
        self.assertIn('frees record kit:EX-1', text)
        self.assertIn('You stand in for zeta', text)
        self.assertEqual(self.push.to('pm'), [])

    def test_the_records_coordinator_is_found_through_the_repo_key_map(self):
        self.bind('blocked', 'open', live={'kitcoord'})
        self.api.repo_name = lambda repo: 'kitcoord' if repo == 'kit' else None
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kitcoord'])

    def bind_pm_folder(self, live):
        self.bind('blocked', 'open', live=live)
        self.views.also = {'pmrepo': 'KIT-X', 'other': 'KIT-X'}
        self.api.kit_key = lambda: 'kitcoord'
        self.api.pm_folder = lambda: 'pmrepo'

    def test_an_answer_bound_to_the_pm_folder_goes_to_the_kit_coordinator(self):
        self.bind_pm_folder({'kitcoord'})
        qid = self.ask(**{'from': 'zeta', 'record': {'repo': 'pmrepo', 'id': 'KIT-X'}})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kitcoord'])
        self.assertNotIn('start one', self.push.to('kitcoord')[0])
        self.assertEqual(self.push.to('pm'), [])

    def test_the_kit_coordinator_is_its_session_key_not_the_repo_name(self):
        # kit_key gives the repo's NAME; the coordinator's sessions.json key is `kit`, and a
        # second session (`agents`) shares the repo but is no coordinator
        self.bind('blocked', 'open', live={'kit'})
        self.views.also = {'pmrepo': 'KIT-X'}
        self.api.kit_key = lambda: 'Kit-Repo'
        self.api._session_keys = lambda: {'kit', 'agents', 'zeta'}
        self.api.coordinators = lambda: {'kit': 'kit-repo'}
        self.api.pm_folder = lambda: 'pmrepo'
        qid = self.ask(**{'from': 'zeta', 'repo': 'elsewhere',
                       'record': {'repo': 'pmrepo', 'id': 'KIT-X'}})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])

    def test_with_two_coordinator_sessions_on_the_kit_repo_the_live_one_is_pushed(self):
        self.bind('blocked', 'open', live={'kit'})
        self.views.also = {'pmrepo': 'KIT-X'}
        self.api.kit_key = lambda: 'Kit-Repo'
        self.api.coordinators = lambda: {'dead': 'kit-repo', 'kit': 'kit-repo'}
        self.api.pm_folder = lambda: 'pmrepo'
        qid = self.ask(**{'from': 'zeta', 'repo': 'elsewhere',
                          'record': {'repo': 'pmrepo', 'id': 'KIT-X'}})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])

    def test_a_question_filed_under_the_kit_repo_name_reaches_the_coordinators_session_key(self):
        self.bind('blocked', 'open', live={'kitsess'})
        self.api.repo_name = lambda repo: 'Kit-Repo'
        self.api.coordinators = lambda: {'kitsess': 'kit-repo', 'agents': 'kit-repo'}
        qid = self.ask(**{'from': 'zeta', 'repo': 'Kit-Repo',
                          'record': {'repo': 'kit', 'id': 'EX-1'}})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kitsess'])

    def test_a_todo_bound_to_the_pm_folder_pushes_with_no_start_one_line(self):
        self.bind_pm_folder({'kitcoord'})
        tid = self.todo(**{'from': 'kitcoord', 'record': {'repo': 'pmrepo', 'id': 'KIT-X'}})
        self.done(tid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kitcoord'])
        self.assertNotIn('start one', ''.join(t for _r, t in self.push.calls))

    def test_another_repo_bound_answer_does_not_go_to_the_kit_coordinator(self):
        self.bind_pm_folder({'kitcoord'})
        qid = self.ask(**{'from': 'zeta', 'record': {'repo': 'other', 'id': 'KIT-X'}})
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['zeta'])

    def ask_pm_folder(self, repo='pmrepo'):
        return self.ask(**{'from': 'zeta', 'record': {'repo': repo, 'id': 'KIT-X'}})

    def test_the_pm_folder_match_ignores_case(self):
        self.bind_pm_folder({'kitcoord'})
        self.api.pm_folder = lambda: 'PmRepo'
        self.answer(self.ask_pm_folder())
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kitcoord'])

    def test_a_freed_pm_folder_record_with_no_live_kit_coordinator_stays_its_askers(self):
        self.bind_pm_folder(())
        self.answer(self.ask_pm_folder())
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['zeta'])

    def test_a_fenced_home_in_the_pm_folder_reader_routes_as_before(self):
        self.bind_pm_folder({'kitcoord'})

        def fenced():
            raise HomeFenced('fenced')
        self.api.pm_folder = fenced
        self.answer(self.ask_pm_folder())
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['zeta'])

    def test_the_pm_folder_is_read_once_per_api(self):
        self.bind_pm_folder({'kitcoord'})
        reads = []
        self.api.pm_folder = lambda: reads.append(1) or 'pmrepo'
        self.answer(self.ask_pm_folder())
        self.answer(self.ask_pm_folder())
        self.worker.poll()
        self.assertEqual(len(reads), 1)

    def test_machine_pm_folder_is_the_folder_holding_sessions_file(self):
        with mock.patch('kitlib.config.pm.load_config',
                        return_value={'sessions_file': os.path.join(self.root, 's.json')}),                 mock.patch('kitlib.config.pm._toplevel',
                           side_effect=lambda d: 'pmrepo' if d == self.root else None):
            self.assertEqual(api.machine_pm_folder(), 'pmrepo')

    def test_machine_pm_folder_is_empty_without_a_sessions_file(self):
        for cfg in ({}, None):
            with mock.patch('kitlib.config.pm.load_config', return_value=cfg):
                self.assertEqual(api.machine_pm_folder(), '')

    def test_nothing_fires_while_an_answer_is_being_filed(self):
        self.bind('pulled')
        qid = self.ask_bound()
        seen = []

        def poll_mid_filing():
            self.worker.poll()
            seen.append((self.store.get('questions', qid)['status'], list(self.push.calls)))
        self.views.during = poll_mid_filing
        self.answer(qid)
        self.assertEqual(seen, [('answered', [])])
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])

    def test_an_answer_whose_filing_failed_goes_to_its_asker_naming_the_failure(self):
        # red proof: before this change an asker that picked the answer up while it was being
        # filed (pending lists it) was skipped as having it, and never heard the filing failed
        for code, picked, says in (('store', False, 'The hub files it again'),
                                   ('not_found', True, '--unfiled')):
            with self.subTest(code=code):
                self.push = FakePush()
                self.bind('pulled')
                self.views.fail = HubError(code, 'disk full', 'views')
                qid = self.ask_bound()
                if picked:
                    self.views.during = lambda: self.pick_up('kit')
                self.answer(qid)
                self.worker.poll()
                self.assertEqual(self.store.get('questions', qid)['filing']['code'], code)
                self.assertEqual([r for r, _t in self.push.calls], ['kit'])
                text = self.push.to('kit')[0]
                self.assertIn('not filed into record kit:EX-1 (%s)' % code, text)
                self.assertIn(says, text)
                if picked:          # questions done requires --why (tools/_hub_args.py)
                    self.assertIn('--why "<what you did>" --from kit', text)
                self.later(push.schedule(1))
                self.assertEqual(len(self.push.calls), 1 if picked else 2,
                                 'a holder is sent it once; an asker that has not, until it does')

    def test_a_re_answer_seen_while_it_is_filed_reaches_an_asker_that_held_the_first(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.pick_up('kit')
        self.later(130)
        self.assertEqual(self.attempts('kit'), [1])
        self.views.during = self.worker.poll
        self.answer(qid, choice=1)
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 1], 'the re-answer is sent to the asker')


class ExtraStandInTest(FiledPushCase):
    """An item whose asker is an extra session (`by` kit) that is not running goes once to the
    coordinator that starts it, told to take it up (Q-2659, owner, 2026-12-11); a sibling extra is
    never a stand-in (docs/hub-push.md "Who hears")."""
    OPEN = 'You stand in for xtra, which is not running: this is yours to take up.'

    def told(self, step):
        """The one push, to kit: the stand-in's opening, its step, and no step on the item."""
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        text = self.push.to('kit')[0]
        self.assertIn(self.OPEN, text)
        self.assertIn(step, text)
        for never in ('pending --for', 'questions done', 'todo ack', 'no ack needed'):
            self.assertNotIn(never, text)
        return text

    def test_a_stand_in_is_the_askers_by_coordinator_told_to_take_each_item_up(self):
        with self.subTest('filed, auto-done on'):
            self.bind('blocked', 'open', live={'kit'})
            qid = self.ask_bound(asker='xtra')
            self.answer(qid)
            self.worker.poll()
            self.told('Start xtra (it reads the answer at its start)')
            self.assertEqual(self.store.get('questions', qid)['status'], 'filed', 'not done')
            self.pick_up('xtra')
            self.later(130)
            self.assertEqual(self.store.get('questions', qid)['status'], 'done')
        with self.subTest('bound in another repository whose coordinator is live'):
            # the starter comes before the record's coordinator (zeta), both live
            self.sessions = entries() + [('zeta', {'agent': True, 'repo': 'other'})]
            self.bind('blocked', 'open', live={'kit', 'zeta'})
            self.api.schedule_repos = lambda: [('kit', '', 'kit'), ('other', '', 'other')]
            self.views.also = {'other': 'EX-2'}
            self.answer(self.ask(**{'from': 'xtra', 'record': {'repo': 'other', 'id': 'EX-2'}}))
            self.worker.poll()
            self.told('Start xtra')
            self.sessions = entries()
        with self.subTest('answered, unbound, its repo none configured'):
            self.bind('open', live={'kit'})
            qid = self.ask(**{'from': 'xtra', 'repo': 'nowhere'})
            self.answer(qid)
            self.worker.poll()
            self.told('Start xtra, or act on the answer yourself')
        for code, step in (('store', 'Nothing to do yet'), ('not_found', 'bound to no record')):
            with self.subTest(filing=code):
                self.bind('pulled', live={'kit'})
                self.views.fail = HubError(code, 'disk full', 'views')
                self.answer(self.ask_bound(asker='xtra'))
                self.worker.poll()
                self.told(step)
        with self.subTest('ended'):
            self.bind('open', live={'kit'})
            qid = self.ask_bound(asker='xtra')
            self.worker.poll()
            version = self.store.get('questions', qid)['version']
            self.store.update('questions', qid, {
                'status': 'done', 'done_by': api.END_BY, 'done_why': 'record closed: kit:EX-1',
                'done_at': self.ticks(), 'via': 'hub-refile'}, if_version=version)
            self.worker.poll()
            self.told('tell it the question ended')
        with self.subTest('done to-do'):
            self.bind('open', live={'kit'})
            tid = self.todo(**{'from': 'xtra'})
            self.done(tid)
            self.worker.poll()
            self.told('follow-on')
            self.assertIn(tid, [p['id'] for p in self.ok('GET', '/pending', AGENT,
                                                          query={'for': 'xtra'})['items']])

    def test_a_sibling_extra_is_never_a_stand_in(self):
        for live, to in (({'sib'}, 'xtra'), ({'sib', 'kit'}, 'kit')):
            with self.subTest(live=live):
                self.bind('blocked', 'open', live=live)
                self.answer(self.ask_bound(asker='xtra'))
                self.worker.poll()
                self.assertEqual([r for r, _t in self.push.calls], [to])
                self.assertNotIn('sib', self.push.resolved)

        def unreadable():
            raise OSError('sessions.json')
        self.bind('blocked', 'open', live={'sib', 'kit'})
        self.api.coordinator_entries = unreadable
        self.assertEqual((self.api.starter('xtra'), self.api.keys_named('kit')), ('', ['kit']))
        self.answer(self.ask_bound(asker='xtra'))
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.assertEqual(self.push.resolved, ['xtra', 'kit'], 'the record repo\'s name key')


class StandingPushTest(FiledPushCase):

    def test_a_standing_answer_goes_to_its_asker_until_it_is_logged(self):
        self.bind('blocked')
        qid = self.ask_bound()
        self.ok('POST', '/questions/%s/answer' % qid, OWNER,
                {'choice': 0, 'note': NOTE, 'standing': True})
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'],
                         'its asker alone, who logs the standing rule')
        self.assertIn('a standing rule', self.push.to('kit')[0])
        self.assertIn('hub questions log %s' % qid, self.push.to('kit')[0])
        self.pick_up('kit')
        self.later(130)
        self.assertEqual(self.attempts('kit'), [1, 2], 'picking it up is not logging it')
        self.log(qid)
        self.later(400)
        self.assertEqual(self.attempts('kit'), [1, 2])

    def test_a_promote_makes_the_push_its_asker_is_owed_one_it_logs(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.promote(qid)
        self.later(130)
        self.assertEqual(self.attempts('kit'), [1, 2], 'the asker is still owed the answer')
        self.assertIn('a standing rule', self.push.to('kit')[-1])
        self.pick_up('kit')
        self.later(400)
        self.assertEqual(self.attempts('kit'), [1, 2, 3], 'the asker until it logs it')
        self.log(qid)
        self.later(3600)
        self.assertEqual(self.attempts('kit'), [1, 2, 3])
        self.assertEqual(self.push.to('pm'), [])

    def test_a_promote_of_an_answer_no_longer_owed_goes_to_its_asker_again(self):
        self.bind('blocked')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.pick_up('kit')
        self.later(130)
        self.assertEqual(self.attempts('kit'), [1], 'picked up: nothing more owed')
        self.promote(qid)
        self.worker.poll()
        self.assertEqual([r for r, _t in self.push.calls], ['kit', 'kit'])
        self.assertIn('standing rule', self.push.to('kit')[1])


class AutoDoneTest(FiledPushCase):
    """A filed answer is marked done by the hub once its asker has it, pinned to the version the
    push fired at (kitlib.hubsite.push "Done by the hub", docs/hub-questions.md "Filing the
    answer")."""

    def q(self, qid):
        return self.store.get('questions', qid)

    def assert_hub_done(self, qid):
        d = self.q(qid)
        self.assertEqual((d['status'], d.get('done_by'), d.get('done_why'), d.get('via')),
                         ('done', 'hub', 'filed into kit:EX-1', 'hub-push'), d)
        self.assertTrue(d.get('done_at'))
        self.assertIsNotNone(d.get('filed_as'), 'the filing is kept')

    def assert_not_done(self, qid, status='filed'):
        d = self.q(qid)
        self.assertEqual((d['status'], d.get('done_by')), (status, None), d)

    def pending_for(self, key):
        return [p['id'] for p in self.ok('GET', '/pending', AGENT, query={'for': key})['items']]

    def test_a_pulled_answer_is_marked_done_once_its_asker_picks_it_up(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.assert_not_done(qid)       # never in the filing's own write, nor at the push
        self.later(130)
        self.assertEqual(self.attempts('kit'), [1, 2], 'the filed push still reaches the asker')
        self.assert_not_done(qid)
        self.pick_up('kit')
        self.later(400)
        self.assert_hub_done(qid)
        self.assertEqual(self.attempts('kit'), [1, 2])
        self.assertEqual(self.pending_for('kit'), [])
        self.later(3600)
        self.assertEqual(self.attempts('kit'), [1, 2], 'the done fires no push')
        self.assertEqual(self.push.to('pm'), [])

    def test_an_answer_picked_up_before_the_push_fired_is_marked_done_at_once(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.pick_up('kit')
        self.worker.poll()
        self.assertEqual(self.push.calls, [])
        self.assert_hub_done(qid)

    def test_a_freed_record_with_nobody_live_is_sent_its_asker_until_it_reads_it(self):
        self.bind('parked', 'open', live=())
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.later(130)
        self.later(400)
        self.assertEqual(self.attempts('kit'), [1, 2, 3])
        self.assertEqual(self.push.to('pm'), [])
        self.assert_not_done(qid)
        self.assertEqual(self.pending_for('kit'), [qid], 'pending for its asker (the wake)')
        self.later(3600)
        self.assert_hub_done(qid)

    def test_an_asker_never_sent_it_counts_as_no_undelivered_try_and_no_give_up(self):
        self.bind('blocked', live={'kit'})      # the record's coordinator stands in for zeta
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.later(push.GIVE_UP_S + 10)
        self.assertEqual(self.undelivered(), [])
        self.assert_not_done(qid)
        self.assertEqual(self.pending_for('zeta'), [qid], 'its asker still reads it at its start')

    def test_a_held_answer_told_to_the_records_coordinator_waits_for_its_asker(self):
        self.bind('blocked', live={'kit'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.later(130)
        self.assertEqual([r for r, _t in self.push.calls], ['kit'])
        self.assert_not_done(qid)
        self.pick_up('kit')
        self.later(400)
        self.assert_not_done(qid)       # the coordinator's read is not the asker's
        self.pick_up('zeta')
        self.later(900)
        self.assert_hub_done(qid)

    def test_a_held_answer_to_its_live_asker_is_done_when_it_picks_it_up(self):
        self.bind('blocked', live={'zeta'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.pick_up('zeta')
        self.later(130)
        self.assert_hub_done(qid)

    def test_a_standing_a_failed_an_unbound_and_a_run_line_answer_are_never_marked_done(self):
        for case in ('standing', 'failed', 'class', 'run line'):
            with self.subTest(case=case):
                self.bind('pulled')
                if case == 'failed':
                    self.views.fail = HubError('store', 'disk full', 'views')
                if case == 'class':
                    qid = self.ask(**{'from': 'kit'})
                elif case == 'run line':
                    qid = self.ask(**{'from': 'kit', 'record': {'repo': 'kit', 'id': 'EX-1'},
                                      'options': [{'label': 'run D-001 cap=2',
                                                   'description': 'go'},
                                                  {'label': 'hold', 'description': 'no'}]})
                else:
                    qid = self.ask_bound()
                body = {'choice': 0, 'note': NOTE}
                if case == 'standing':
                    body['standing'] = True
                self.ok('POST', '/questions/%s/answer' % qid, OWNER, body)
                self.worker.poll()
                self.pick_up('kit')
                self.later(130)
                self.later(400)
                d = self.q(qid)
                self.assertNotEqual(d['status'], 'done', d)
                self.assertIsNone(d.get('done_by'))

    def test_a_re_answer_reopens_one_the_hub_marked_done_and_reaches_its_asker_again(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.pick_up('kit')
        self.later(130)
        self.assert_hub_done(qid)
        self.answer(qid, choice=1)      # "Change answer" on the page
        d = self.q(qid)
        self.assertEqual((d['status'], d['answer']['choice'], d.get('done_by'),
                          d.get('done_why'), d.get('done_at')),
                         ('filed', 1, None, None, None))
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 1],
                         'the new answer is pushed: the old pick-up does not count for it')
        self.assert_not_done(qid)
        self.pick_up('kit')
        self.later(400)
        self.assert_hub_done(qid)
        self.assertEqual(self.q(qid)['answer']['choice'], 1)

    def test_a_promote_of_one_the_hub_marked_done_files_it_again_for_its_asker(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.pick_up('kit')
        self.later(130)
        self.assert_hub_done(qid)
        self.promote(qid)
        d = self.q(qid)
        self.assertEqual((d['status'], d.get('done_by'), d.get('done_why')), ('filed', None, None))
        self.assertIsInstance(d['standing'], dict)
        self.worker.poll()
        self.assertIn('standing rule', self.push.to('kit')[-1])
        self.pick_up('kit')
        self.later(400)
        self.assert_not_done(qid)       # a standing rule is its asker's to log
        self.log(qid)
        self.assertEqual(self.q(qid)['status'], 'logged')

    def test_a_write_after_the_push_fired_wins_and_the_done_is_skipped(self):
        # mutation proof: a done written with no version pin overwrites this write's version
        logged = []
        self.bind('pulled')
        self.worker.log = logged.append
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.store.update('questions', qid, {'urgent': True})   # the answer is the same
        self.pick_up('kit')
        self.later(130)
        self.assert_not_done(qid)
        self.assertTrue(self.q(qid)['urgent'])
        self.assertEqual(logged, ['push: %s not marked done: conflict' % qid])
        self.assertEqual(self.attempts('kit'), [1], 'picked up: nothing more owed')

    def test_a_re_answer_landing_as_the_done_is_written_wins(self):
        self.bind('pulled')
        logged = []
        self.worker.log = logged.append
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.pick_up('kit')
        real = self.store.update
        raced = []

        def update(coll, doc_id, changes, **kw):
            if changes.get('done_by') == 'hub' and not raced:
                raced.append(True)
                self.answer(qid, choice=1)  # the owner's "Change answer" gets in first
            return real(coll, doc_id, changes, **kw)
        with mock.patch.object(self.store, 'update', update):
            self.later(130)
        self.assertEqual(raced, [True], 'the done write was tried')
        d = self.q(qid)
        self.assertEqual((d['status'], d['answer']['choice'], d.get('done_by')), ('filed', 1, None))
        self.assertEqual(logged, ['push: %s not marked done: conflict' % qid])
        self.worker.poll()
        self.assertEqual(self.attempts('kit'), [1, 1], 'the new answer reaches its asker')

    def test_the_done_survives_a_restart_of_the_worker(self):
        self.bind('parked', 'open', live=())
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        self.worker = self.make()
        self.pick_up('kit')
        self.later(130)
        self.assert_hub_done(qid)

    def test_the_askers_own_done_of_one_the_hub_marked_done_is_no_conflict(self):
        self.bind('pulled')
        qid = self.ask_bound()
        self.answer(qid)
        self.worker.poll()
        stale = self.q(qid)['version']      # what the asker read with the answer
        self.pick_up('kit')
        self.later(130)
        self.assert_hub_done(qid)
        before = self.q(qid)
        got = self.ok('POST', '/questions/%s/done' % qid, AGENT,
                      {'why': 'read it', 'from': 'kit', 'if_version': stale})
        self.assertEqual((got['status'], got['done_by'], got['version']),
                         ('done', 'hub', before['version']))
        self.assertEqual(self.q(qid), before, 'nothing written')
        status, obj = self.api.call('POST', BASE + '/questions/%s/done' % qid, AGENT,
                                    {'why': 'w', 'from': 'other', 'if_version': stale})
        self.assertEqual((status, obj['error']['code']), (403, 'forbidden'), obj)

    def entry(self, qid):
        return self.worker._outbox['question:' + qid]

    def test_a_silent_asker_still_owed_the_answer_is_not_counted_undelivered(self):
        # mutation proof: _summarize counting a silent recipient reports 1 undelivered here
        self.bind('blocked', live={'kit'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.later(10)
        self.assertEqual([r for r, _t in self.push.calls], ['kit'], 'the coordinator alone')
        recipients = self.entry(qid)['recipients']
        self.assertTrue(recipients['zeta'].get('silent'), recipients)   # still owed, unsent
        self.assertEqual([r for r, st in recipients.items() if not st.get('silent')
                          and st.get('last') != push.WRITTEN], [], recipients)
        self.assertEqual(self.worker.status()['undelivered'], 0)

    def test_a_standing_rule_made_of_an_owed_answer_drops_the_hub_done_and_the_silent_asker(self):
        # mutation proof: the merge keeping `done`, `version` or `has_it`, or the silent asker,
        # leaves them on the entry (push-outbox.json) of a standing rule, which its asker logs
        self.bind('blocked', live={'kit'})
        qid = self.ask_bound(asker='zeta')
        self.answer(qid)
        self.worker.poll()
        self.later(10)
        before = self.entry(qid)
        self.assertEqual((before.get('done'), type(before.get('version'))), ('zeta', int))
        self.assertTrue(before['recipients']['zeta'].get('silent'))
        self.promote(qid)
        self.worker.poll()
        after = self.entry(qid)
        self.assertTrue(after['standing'])
        self.assertEqual([k for k in ('done', 'version', 'has_it') if k in after], [], after)
        self.assertEqual(sorted(after['recipients']), ['zeta'], after['recipients'])
        self.assertFalse(after['recipients']['zeta']['once'])
        self.assertFalse(after['recipients']['zeta'].get('silent'))
        self.assertIn('standing rule', self.push.to('zeta')[-1])
        self.pick_up('zeta')
        self.later(400)
        self.assert_not_done(qid)       # a standing rule is its asker's to log


class JobPushTest(PushCase):
    """A timed job's repository events (push module docstring "Jobs"): owed once per detail and
    sent to the coordinator of the repository the detail names; any other event, and one naming
    no configured repository, is pushed to nobody."""
    REPO = 'example.org/team/kit'

    def jobs_sent(self, key='kit'):
        return [t for t in self.push.to(key) if t.startswith('[hub push] job ')]

    def test_two_unblocks_are_two_pushes_to_the_repos_coordinator(self):
        self.push.states['kit'] = push.NO_SESSION
        self.worker.job_event('unblock-conditions', 'unblocked', 'kit:FOO')
        self.worker.job_event('unblock-conditions', 'unblocked', 'kit:BAR')
        self.push.states['kit'] = push.WRITTEN
        self.worker.send_jobs()
        heads = sorted(t.splitlines()[0] for t in self.jobs_sent())
        self.assertEqual(heads, [
            '[hub push] job unblock-conditions unblocked detail:kit:BAR route:kit attempt:1',
            '[hub push] job unblock-conditions unblocked detail:kit:FOO route:kit attempt:1'])
        for text in self.jobs_sent():
            self.assertIn('is unblocked', text)
            self.assertNotIn('jobs.unblock-conditions', text)
        self.t += push.SCHEDULE_S[-1]
        self.worker.send_jobs()
        self.assertEqual(len(self.jobs_sent()), 2, 'all written: nothing owed')

    def test_new_demo_feedback_goes_to_the_bound_repos_coordinator(self):
        self.worker.job_event('demo-feedback', 'demo-feedback', 'kit:3:puzzlebox')
        self.worker.send_jobs()
        sent = self.jobs_sent()
        self.assertEqual([t.splitlines()[0] for t in sent], [
            '[hub push] job demo-feedback demo-feedback detail:kit:3:puzzlebox route:kit '
            'attempt:1'])
        for word in ('demo_feedback', 'hub_ask', 'until the owner', 'html',
                     'demo_feedback_triage'):
            self.assertIn(word, sent[0])

    def test_the_same_record_again_is_one_push(self):
        self.worker.job_event('unblock-conditions', 'unblocked', 'kit:FOO')
        self.worker.job_event('unblock-conditions', 'unblocked', 'kit:FOO')
        self.worker.send_jobs()
        self.assertEqual(len(self.jobs_sent()), 1)

    def test_session_events_go_to_the_repos_coordinator_and_never_to_pm(self):
        self.push.states['kit'] = push.NO_SESSION      # bgfail: kept and retried
        self.worker.job_event('session-watch', 'bgfail', 'kit:r1')
        self.worker.job_event('session-watch', 'usage', '2:seven_day:96')
        self.worker.job_event('session-watch', 'limit', 'w')
        self.worker.job_event('session-watch', 'reset', '2:seven_day:3')
        self.worker.send_jobs()
        self.push.states['kit'] = push.WRITTEN
        self.t += push.SCHEDULE_S[0]
        self.worker.send_jobs()
        self.assertEqual([t.splitlines()[0] for t in self.jobs_sent()], [
            '[hub push] job session-watch bgfail detail:kit:r1 route:kit attempt:1',
            '[hub push] job session-watch bgfail detail:kit:r1 route:kit attempt:2'])
        self.assertEqual({r for r, _ in self.push.calls}, {'kit'})
        for text in self.jobs_sent():
            self.assertNotIn('<', text)

    def test_an_overrun_is_one_push_to_the_repos_coordinator_naming_the_stop(self):
        self.push.states['kit'] = push.NO_SESSION      # kept and retried, as bgfail
        self.worker.job_event('session-watch', 'overrun', 'kit:r1')
        self.worker.job_event('session-watch', 'overrun', 'kit:r1')
        self.worker.send_jobs()
        self.push.states['kit'] = push.WRITTEN
        self.t += push.SCHEDULE_S[0]
        self.worker.send_jobs()
        sent = self.jobs_sent()
        self.assertEqual([t.splitlines()[0] for t in sent], [
            '[hub push] job session-watch overrun detail:kit:r1 route:kit attempt:1',
            '[hub push] job session-watch overrun detail:kit:r1 route:kit attempt:2'])
        self.assertEqual({r for r, _ in self.push.calls}, {'kit'})
        self.assertIn('`python <kit>/tools/machine_lock.py stop <run id>`', sent[-1])
        self.assertIn('nothing was stopped', sent[-1])

    def test_idle_and_stopped_go_to_a_live_coordinator_or_are_dropped_at_once(self):
        self.push = ResolvingPush({'kit'})
        self.worker = self.make()
        self.worker.job_event('session-watch', 'idle', 'kit:w')
        self.worker.job_event('session-watch', 'stopped', 'kit:w2')
        self.worker.send_jobs()
        self.assertEqual(sorted(t.splitlines()[0] for t in self.jobs_sent()), [
            '[hub push] job session-watch idle detail:kit:w route:kit attempt:1',
            '[hub push] job session-watch stopped detail:kit:w2 route:kit attempt:1'])
        self.push.live.clear()                          # none live: nothing is owed, no retry
        self.worker.job_event('session-watch', 'idle', 'kit:w3')
        self.worker.send_jobs()
        self.t += push.SCHEDULE_S[-1]
        self.worker.send_jobs()
        self.assertEqual(len(self.jobs_sent()), 2)
        self.assertEqual(self.worker._jobs, {})

    def test_idle_with_a_delivery_object_that_cannot_resolve_is_not_pushed(self):
        self.worker.job_event('session-watch', 'idle', 'kit:w')     # FakePush has no resolve
        self.worker.send_jobs()
        self.assertEqual(self.push.calls, [])
        self.assertEqual(self.worker._jobs, {})

    def test_an_event_naming_no_configured_repository_is_pushed_to_nobody(self):
        self.worker.job_event('unblock-conditions', 'unblocked', 'elsewhere:FOO')
        self.worker.job_event('staging-promote', 'promote-red', 'elsewhere:0123456789')
        self.worker.send_jobs()
        self.t += push.SCHEDULE_S[-1]
        self.worker.send_jobs()
        self.assertEqual(self.push.calls, [])

    def test_any_other_event_is_pushed_to_nobody(self):
        # red proof: the PM's old route for the hub's own events (stale code, a plugin behind,
        # a failing job, a usage crossing): each shows in hub health instead
        for name, event, detail in (('hub', 'stale-code', None),
                                    ('plugin-refresh', 'behind', '0123456789ab:unmigrated'),
                                    ('unblock-conditions', 'failing', None),
                                    ('usage-crossover', 'crossing', 'kit:a2'),
                                    ('usage-crossover', 'no-room', 'kit'),
                                    # retired: the job now drops an expired approval's line
                                    ('unblock-conditions', 'approval-expired', 'kit:FOO:A-001')):
            self.worker.job_event(name, event, detail)
        self.worker.send_jobs()
        self.assertEqual(self.push.calls, [])
        self.assertEqual(self.worker._jobs, {})


if __name__ == '__main__':
    unittest.main()
