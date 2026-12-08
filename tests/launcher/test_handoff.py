"""The hand-off note a successor is told to read (docs/launcher.md "Hand-off")."""
import unittest
from unittest import mock

from kitlib.launcher import handoff, start
from kitlib.launcher import state as files
from kitlib.launcher.settings import LaunchError
from tests.launcher.fakes import FakeHost, Home, session, windows_text

AGENT = {'repo': 'alpha', 'agent': True, 'stem': 'alpha-coord', 'state': 'entry-state.md', 'account': 1,
         'name': 'alpha-coord-a1'}
PLAIN = {'repo': 'alpha', 'agent': False, 'stem': 'alpha-help', 'state': 'entry-state.md', 'brief': 'b.md',
         'account': 1, 'name': 'alpha-help-a1'}


class SuccessorPrompt(unittest.TestCase):
    def test_a_given_state_replaces_the_entrys(self):
        for entry in (AGENT, PLAIN):
            text = handoff.successor_prompt(entry, 'old-a1', 'new-a2', state='Z/state-r2.md')
            self.assertIn('state-r2.md', text)
            self.assertNotIn('entry-state.md', text)

    def test_without_state_the_entrys_is_named(self):
        for entry in (AGENT, PLAIN):
            text = handoff.successor_prompt(entry, 'old-a1', 'new-a2')
            self.assertIn('entry-state.md', text)

    def test_the_successor_is_told_to_record_its_checkin_under_its_own_key(self):
        for entry in (AGENT, PLAIN):
            text = handoff.successor_prompt(entry, 'old-a1', 'new-a2', state='Z/state-r2.md', key='alpha')
            self.assertIn('hub_handoff_ready (kind checkin, state_path Z/state-r2.md', text)
            self.assertIn('from alpha)', text)
            self.assertNotIn('Project Manager', text)


class RecordMove(unittest.TestCase):
    def setUp(self):
        self.h = Home(self, accounts=('1', '2'))
        self.sessions = {'alpha': dict(AGENT), 'help': dict(PLAIN)}

    def read(self, name):
        return files.read_json(files.path(self.h.settings, name))

    def test_a_main_coordinator_moves_in_both_files(self):
        coord = {'alpha': 1, 'pm_account': 2}
        self.assertTrue(handoff.record_move(self.h.settings, self.sessions, coord, 'alpha',
                                            self.sessions['alpha'], '2', 'alpha-coord-a2'))
        entry = self.read('sessions.json')['alpha']
        self.assertEqual((entry['account'], entry['name']), (2, 'alpha-coord-a2'))
        self.assertEqual(self.read('coordinators.json'), {'alpha': 2, 'pm_account': 2})

    def test_a_plain_session_moves_in_sessions_json_alone(self):
        self.assertFalse(handoff.record_move(self.h.settings, self.sessions, {'alpha': 1}, 'help',
                                             self.sessions['help'], '2', 'alpha-help-a2'))
        self.assertIsNone(self.read('coordinators.json'))
        self.assertEqual(self.read('sessions.json')['help']['name'], 'alpha-help-a2')

    def test_no_coordinators_file_writes_none(self):
        handoff.record_move(self.h.settings, self.sessions, None, 'alpha', self.sessions['alpha'],
                            '2', 'alpha-coord-a2')
        self.assertIsNone(self.read('coordinators.json'))


class PmName(unittest.TestCase):
    def test_an_entry_started_without_a_prompt_does_not_check_in_with_the_pm(self):
        h = Home(self, accounts=('1', '2'))
        h.write_state('sessions.json', {'alpha': dict(AGENT)})
        host = FakeHost(h.root)
        start.start_entry(h.settings, host, 'alpha', account='2')
        text, = host.opened
        self.assertIn('entry-state.md', text)
        self.assertNotIn('Project Manager', text)


class HandoffState(unittest.TestCase):
    def setUp(self):
        self.h = Home(self, accounts=('1', '2'))
        self.h.write_state('sessions.json', {'alpha': dict(AGENT)})
        self.h.write_state('coordinators.json', {'alpha': 1})
        self.host = FakeHost(self.h.root)

    def test_the_state_reaches_the_successors_first_message(self):
        handoff.handoff(self.h.settings, self.host, 'alpha', '2', whatif=True, state='Z/state-r2.md')
        self.assertEqual(self.host.opened, [])
        out = handoff.handoff(self.h.settings, self.host, 'alpha', '2', state='Z/state-r2.md')
        text, = self.host.opened
        self.assertIn('state-r2.md', text)
        self.assertNotIn('entry-state.md', text)
        self.assertEqual(out[0], '== alpha : alpha-coord-a1 (account 1) -> alpha-coord-a2 (account 2)')

    def test_a_handoff_asks_the_successor_for_the_checkin_record(self):
        handoff.handoff(self.h.settings, self.host, 'alpha', '2', state='Z/state-r2.md')
        text, = self.host.opened
        self.assertIn('kind checkin', text)
        self.assertIn('from alpha)', text)

    def test_a_codex_entry_is_never_handed_off(self):
        # --session refuses it, --all skips it and says so: no Claude successor of a Codex root.
        self.h.write_state('sessions.json', {'alpha': dict(AGENT), 'kc': dict(AGENT, stem='kc', name='kc-codex',
                                                                              host='codex')})
        with self.assertRaisesRegex(LaunchError, 'kc: a codex session is not handed off'):
            handoff.handoff(self.h.settings, self.host, 'kc', '2')
        self.assertEqual(self.host.opened, [])
        out = handoff.handoff(self.h.settings, self.host, all_=True, account='2')
        self.assertIn('SKIP kc : host codex, not handed off', out)
        self.assertEqual(len(self.host.opened), 1)
        self.assertEqual(files.read_sessions(self.h.settings)['kc']['name'], 'kc-codex')

    def test_state_with_all_is_refused(self):
        with self.assertRaisesRegex(LaunchError, '--state takes one --session'):
            handoff.handoff(self.h.settings, self.host, all_=True, account='2', state='Z/state-r2.md')
        self.assertEqual(self.host.opened, [])


class Hub(object):
    """A hub client stand-in: GET /handoffs?from=<key> answers that key's newest record."""

    def __init__(self, newest=None, error=None):
        self.newest, self.error, self.asked = newest or {}, error, []

    def get(self, path, role=None, query=None, timeout=None):
        self.asked.append((path, query))
        if self.error:
            raise self.error
        rec = self.newest.get((query or {}).get('from'))
        return {'items': [rec] if rec else []}


LINEAGE = {'repo': 'repo-a', 'agent': 'trainer', 'stem': 'sess', 'state': 's.md',
          'account': 3, 'name': 'sess-a3'}
CHECKIN = {'id': 'H-122', 'from': 'lineage', 'kind': 'checkin', 'state_path': 'Z:/s.md'}


class Succession(unittest.TestCase):
    """handoff.succession: the fact a successor's machine-lock stop carries (docs/lock-api.md
    "Who may"). It never raises; whatever it cannot read or match is an error."""

    def setUp(self):
        windows_text(self)
        self.h = Home(self)
        self.h.write_state('sessions.json', {'_note': 'x', 'lineage': dict(LINEAGE),
                                             'repo-a': dict(LINEAGE, stem='repo-a-coord',
                                                                 name='repo-a-coord-a3')})
        self.rows = [session(4242, 'sess-a3'), session(5151, 'repo-a-coord-a3')]
        ctime = mock.patch.object(handoff.process, 'proc_ctime', lambda pid: pid * 10)
        ctime.start()
        self.addCleanup(ctime.stop)

    def fact(self, booking='sess-a1', repo='Repo-A', hub=None, rows=None):
        return handoff.succession(booking, repo, self.h.settings,
                                  hub or Hub({'lineage': CHECKIN}), self.rows if rows is None else rows)

    def test_a_chain_of_the_same_stem_succeeds_the_booking_session(self):
        for booking in ('sess-a1', 'sess-a2-r3', 'sess'):
            with self.subTest(booking):
                self.assertEqual(self.fact(booking), {
                    'name': 'sess-a3', 'host': [4242, 42420], 'succeeds': booking,
                    'repo': 'repo-a', 'key': 'lineage', 'checkin': 'H-122'})

    def test_each_refusal_is_an_error(self):
        cases = (
            ('another stem', dict(booking='sesx-a1'), 'no launcher sessions'),
            ('a stem renamed away', dict(booking='gone-a1'), 'no launcher sessions'),
            ('another repo', dict(repo='Repo-B'), "not the run's Repo-B"),
            ('no booking name', dict(booking=None), 'names no booking session'),
            ('the newest record is a hand-off', dict(hub=Hub({'lineage': dict(CHECKIN, kind='handoff')})),
             'is handoff, not a check-in'),
            ('no record', dict(hub=Hub({})), 'is none, not a check-in'),
            ('the hub cannot be read', dict(hub=Hub(error=OSError('down'))),
             'cannot read the succession: OSError: down'),
            ('no live session', dict(rows=[]), 'no live sessions are named sess-a3'),
            ('two live sessions of the name', dict(rows=[session(4242, 'sess-a3'),
                                                          session(4343, 'sess-a3')]),
             '2 live sessions are named sess-a3'))
        for label, kw, want in cases:
            with self.subTest(label):
                got = self.fact(**kw)
                self.assertEqual(list(got), ['error'], got)
                self.assertIn(want, got['error'])

    def test_unreadable_sessions_are_an_error(self):
        with open(files.path(self.h.settings, files.SESSIONS), 'w', encoding='utf-8') as f:
            f.write('{not json')
        self.assertIn('cannot read the succession: LaunchError', self.fact()['error'])

    def test_a_creation_time_it_cannot_read_is_an_error(self):
        with mock.patch.object(handoff.process, 'proc_ctime', lambda pid: None):
            self.assertIn('creation time', self.fact()['error'])


if __name__ == '__main__':
    unittest.main()
