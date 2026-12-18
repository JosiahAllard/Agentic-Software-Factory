"""kitlib.hubjobs.coord_restart: the restart decision and the job around it."""
import datetime
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

from kitlib.hubjobs import _memory_recycle as M
from kitlib.hubjobs import coord_restart as C
from kitlib.hubsite import jobs
from kitlib.launcher import settings as lsettings
from kitlib.launcher.settings import LaunchError
from tests.launcher import fakes

NOW = 1_800_000_000.0
ENTRY = {'repo': 'kit', 'agent': True, 'stem': 'kit-coord', 'state': 'x.md', 'account': 1,
         'name': 'kit-coord-a1'}
OK = {'1': C.AccountState(True, None), '2': C.AccountState(True, None)}


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat()


def usage(pct, week_in=86400, age=60, five=10):
    return {'updated_at': iso(NOW - age),
            'five_hour': {'used_percentage': five, 'resets_at': iso(NOW + 3600)},
            'seven_day': {'used_percentage': pct, 'resets_at': iso(NOW + week_in)}}


def decide(entry=ENTRY, live=(), record=None, last_stop=None, down_runs=2, accounts=OK, now=NOW,
           **wake):
    return C.decide('kit', entry, set(live), record, last_stop, down_runs, accounts, now, **wake)


class Decide(unittest.TestCase):
    def test_a_coordinator_down_twice_starts_on_its_sessions_json_account(self):
        d = decide()
        self.assertTrue(d.start)
        self.assertEqual(d.account, '1')
        self.assertEqual(d.word, 'restarted-unchecked')   # no usage file: the limit not checked

    def test_a_session_the_usage_crossover_is_moving_is_held(self):
        d = decide(claimed=True)
        self.assertFalse(d.start)
        self.assertEqual(d.reason, 'the usage crossover is moving it')
        self.assertEqual(decide(claimed=True, live=['kit-coord-a2']).reason, 'running')

    def test_the_account_last_seen_running_wins_over_sessions_json(self):
        d = decide(record={'seen_at': NOW - 900, 'account': '2'})
        self.assertEqual((d.start, d.account), (True, '2'))

    def test_a_longer_stem_sharing_the_prefix_is_not_the_stem_running(self):
        demo = dict(ENTRY, stem='demo')
        self.assertTrue(decide(demo, live=['demo-lane-a1']).start)
        for name in ('demo-a2-r3', 'demo-a1'):
            d = decide(demo, live=[name])
            self.assertEqual((d.start, d.reason), (False, 'running'))

    def test_a_live_session_of_the_stem_is_never_a_second_copy(self):
        d = decide(live=['kit-coord-a2-r3'])
        self.assertFalse(d.start)
        self.assertEqual(d.reason, 'running')

    def test_a_plain_session_is_not_restarted(self):
        self.assertFalse(decide(entry=dict(ENTRY, agent=False)).start)

    def test_autostart_false_is_not_restarted(self):
        self.assertFalse(decide(entry=dict(ENTRY, autostart=False)).start)

    def test_one_down_sighting_is_not_enough(self):
        d = decide(down_runs=1)
        self.assertFalse(d.start)
        self.assertIsNone(d.word)

    def test_a_stop_with_no_successor_after_the_last_sighting_is_deliberate(self):
        d = decide(record={'seen_at': NOW - 900, 'account': '1'}, last_stop=NOW - 600)
        self.assertFalse(d.start)
        self.assertIn('on purpose', d.reason)

    def test_a_stop_stamped_within_a_second_before_the_sighting_is_deliberate(self):
        # stop.log stamps whole seconds: a stop at seen_at + 0.4 is written as seen_at - 0.6
        d = decide(record={'seen_at': NOW + 0.6, 'account': '1'}, last_stop=NOW)
        self.assertIn('on purpose', d.reason)
        self.assertTrue(decide(record={'seen_at': NOW + 1, 'account': '1'}, last_stop=NOW).start)

    def test_a_deliberate_stop_with_no_sighting_at_all_stays_down(self):
        self.assertFalse(decide(last_stop=NOW - 86400 * 30).start)

    def test_a_stop_older_than_the_last_sighting_does_not_hold_a_crash(self):
        d = decide(record={'seen_at': NOW - 300, 'account': '1'}, last_stop=NOW - 86400)
        self.assertTrue(d.start)

    def test_an_account_over_the_limit_holds_and_says_over_limit(self):
        d = decide(accounts={'1': C.AccountState(True, usage(96))})
        self.assertFalse(d.start)
        self.assertEqual((d.word, d.account), ('over-limit', '1'))

    def test_the_limit_is_95_at_or_over_holds_and_94_starts(self):
        self.assertTrue(decide(accounts={'1': C.AccountState(True, usage(94))}).start)
        d = decide(accounts={'1': C.AccountState(True, usage(95))})
        self.assertEqual((d.start, d.word), (False, 'over-limit'))

    def test_an_account_under_the_limit_starts_as_restarted(self):
        d = decide(accounts={'1': C.AccountState(True, usage(50))})
        self.assertEqual((d.start, d.word), (True, 'restarted'))

    def test_a_week_that_has_reset_is_not_over(self):
        self.assertTrue(decide(accounts={'1': C.AccountState(True, usage(99, week_in=-600))}).start)

    def test_the_five_hour_window_never_holds(self):
        d = decide(accounts={'1': C.AccountState(True, usage(10, five=100))})
        self.assertEqual((d.start, d.account, d.word), (True, '1', 'restarted'))

    def test_a_stale_reading_whose_week_reset_passed_restarts_there(self):
        # 2026-11-04: the last account full; account 2 read 41 h ago at 100%, its week reset since
        gone = dict(usage(100, week_in=-86400, age=41 * 3600), five_hour=None)
        d = decide(accounts={'1': C.AccountState(True, usage(99)), '2': C.AccountState(True, gone)})
        self.assertEqual((d.start, d.account, d.word), (True, '2', 'restarted'))

    def test_a_fresh_account_under_the_limit_whose_week_resets_first_wins_over_the_last(self):
        d = decide(accounts={'1': C.AccountState(True, usage(50, week_in=3 * 86400)),
                             '2': C.AccountState(True, usage(50, week_in=86400))})
        self.assertEqual((d.start, d.account, d.word), (True, '2', 'restarted'))
        self.assertIn('resets first', d.reason)

    def test_with_no_fresh_account_under_the_limit_the_last_account_rule_is_unchanged(self):
        stale = usage(10, week_in=3600, age=2 * 3600)                 # resets first, but 2 h old
        d = decide(accounts={'1': C.AccountState(True, None), '2': C.AccountState(True, stale)})
        self.assertEqual((d.start, d.account, d.word), (True, '1', 'restarted-unchecked'))
        d = decide(accounts={'1': C.AccountState(True, usage(50, age=2 * 3600)),
                             '2': C.AccountState(True, stale)})
        self.assertEqual((d.start, d.account, d.word), (True, '1', 'restarted'))   # stale but under: as before
        d = decide(accounts={'1': C.AccountState(True, usage(95)), '2': C.AccountState(True, stale)})
        self.assertEqual((d.start, d.account, d.word), (False, '1', 'over-limit'))
        d = decide(accounts={'1': C.AccountState(False, None), '2': C.AccountState(True, usage(96))})
        self.assertEqual((d.start, d.account, d.word), (False, '1', 'not-signed-in'))

    def test_no_last_account_known_still_starts_on_a_fresh_account(self):
        e = dict(ENTRY)
        del e['account']
        d = decide(entry=e, accounts={'1': C.AccountState(True, None), '2': C.AccountState(True, usage(50))})
        self.assertEqual((d.start, d.account, d.word), (True, '2', 'restarted'))

    def test_an_account_not_signed_in_holds(self):
        d = decide(accounts={'1': C.AccountState(False, None)})
        self.assertEqual((d.start, d.word), (False, 'not-signed-in'))

    def test_an_account_the_launcher_does_not_know_holds(self):
        self.assertEqual(decide(accounts={}).word, 'not-signed-in')

    def test_no_account_known_holds(self):
        e = dict(ENTRY)
        del e['account']
        d = decide(entry=e)
        self.assertFalse(d.start)
        self.assertIsNone(d.word)

    def test_backoff_after_a_start(self):
        rec = {'starts': [NOW - 300]}
        self.assertIn('backoff', decide(record=rec).reason)
        self.assertTrue(decide(record={'starts': [NOW - C.BACKOFF_S[0]]}).start)

    def test_backoff_grows_with_the_starts(self):
        rec = {'starts': [NOW - 7200, NOW - 1000]}
        self.assertIn('backoff', decide(record=rec).reason)       # 1000 < BACKOFF_S[1]
        self.assertTrue(decide(record={'starts': [NOW - 7200, NOW - C.BACKOFF_S[1]]}).start)

    def test_the_cap_gives_up_and_says_so(self):
        rec = {'starts': [NOW - 20000, NOW - 15000, NOW - 9000]}
        d = decide(record=rec)
        self.assertEqual((d.start, d.word), (False, 'gave-up'))

    def test_starts_older_than_the_window_do_not_count(self):
        old = NOW - C.CAP_WINDOW_S - 1
        self.assertTrue(decide(record={'starts': [old, old, old]}).start)


class Parts(unittest.TestCase):
    def test_stop_times_keeps_only_stops_with_no_successor(self):
        text = ("2026-10-28 10:00:00 stopped 'kit-coord-a1' claude PID 1, window PID 2, conhost PID 3; "
                "successor '-'\n"
                "2026-10-28 11:00:00 stopped 'kit-coord-a2' claude PID 4, window PID -, conhost PID -; "
                "successor 'kit-coord-a2-r2'\n"
                "garbage line\n")
        stops = C.stop_times(text, epoch=lambda s: {'2026-10-28 10:00:00': 10.0}.get(s, 99.0))
        self.assertEqual(stops, {'kit-coord-a1': 10.0})

    def test_local_epoch_takes_the_later_instant_in_the_repeated_hour(self):
        stamp = '2026-11-01 01:30:00'
        st = time.strptime(stamp, '%Y-%m-%d %H:%M:%S')
        base = 1_793_500_000.0

        def mktime(t):                      # both guesses name the same wall clock: ambiguous
            return base - (3600 if t[8] == 1 else 0)

        def localtime(t):
            return time.struct_time(tuple(st[:8]) + (1 if t == base - 3600 else 0,))
        self.assertEqual(C.local_epoch(stamp, mktime, localtime), base)

    def test_local_epoch_takes_the_one_guess_that_fits(self):
        stamp = '2026-07-01 12:00:00'
        st = time.strptime(stamp, '%Y-%m-%d %H:%M:%S')

        def mktime(t):
            return 500.0 if t[8] == 1 else 9000.0

        def localtime(t):                   # only the summer guess reads back as its own wall clock
            return time.struct_time(tuple(st[:8]) + (1,)) if t == 500.0 else time.localtime(0)
        self.assertEqual(C.local_epoch(stamp, mktime, localtime), 500.0)

    def test_local_epoch_matches_mktime_on_this_machine(self):
        stamp = '2026-06-15 12:00:00'
        self.assertEqual(C.local_epoch(stamp), time.mktime(time.strptime(stamp, '%Y-%m-%d %H:%M:%S')))

    def test_of_stem_is_the_stem_or_its_account_names(self):
        self.assertTrue(C.of_stem('kit-coord-a2-r3', 'kit-coord'))
        self.assertTrue(C.of_stem('kit-coord', 'kit-coord'))
        self.assertFalse(C.of_stem('kit-coord-docs-a1', 'kit-coord'))
        self.assertFalse(C.of_stem('kit-coordx-a1', 'kit-coord'))

    def test_stem_stop_takes_the_newest_of_the_stem(self):
        self.assertEqual(C.stem_stop({'kit-coord-a1': 5, 'kit-coord-a2': 9, 'other-a1': 50}, 'kit-coord'), 9)
        self.assertIsNone(C.stem_stop({'other-a1': 50}, 'kit-coord'))

    def test_last_account(self):
        self.assertEqual(C.last_account(ENTRY, {'account': '3'}), '3')
        self.assertEqual(C.last_account(ENTRY, None), '1')
        self.assertIsNone(C.last_account({}, {}))


def proc(name):
    return {'Name': 'claude.exe', 'ProcessId': 10, 'ExecutablePath': r'C:\x\claude.exe',
            'CommandLine': 'claude.exe --remote-control %s -n %s' % (name, name)}


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class JobBase(unittest.TestCase):
    """The job over a temporary state folder, with its process list, children and clock faked."""

    def setUp(self):
        fakes.windows_text(self)
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = os.path.join(self.tmp, 'state')
        self.acct = {n: os.path.join(self.tmp, 'a' + n) for n in ('1', '2')}
        for d in [self.state] + list(self.acct.values()):
            os.makedirs(d)
        for d in self.acct.values():
            fakes.sign_in(d)
        self.sessions = {'_note': 'x', 'kit': dict(ENTRY),
                         'plain': {'repo': 'kit', 'agent': False, 'stem': 'plain', 'account': 1,
                                   'name': 'plain-a1'}}
        self.write('sessions.json', self.sessions)
        self.settings = lsettings.Settings({'state_dir': self.state,
                                            'accounts': {n: [d] for n, d in self.acct.items()}},
                                           home=self.tmp)
        self.live = []
        self.calls = []
        self.code = 0
        self.now = NOW
        self.uptime = float('inf')      # no boot: the after-reboot one-shot stays out of the way
        self.spawned = []
        self.job = self.new_job()

    def new_job(self):
        return C.RestartJob(self.settings, procs=lambda: [proc(n) for n in self.live],
                            child=self.child, clock=lambda: self.now, kit=self.tmp,
                            uptime=lambda: self.uptime, detached=self.detached)

    def detached(self, argv, cwd):
        if isinstance(self.spawn_error, Exception):
            raise self.spawn_error
        self.spawned.append((argv, cwd))
        return object()

    spawn_error = None

    def write(self, name, data):
        with open(os.path.join(self.state, name), 'w', encoding='utf-8') as f:
            json.dump(data, f)

    def child(self, argv, cwd):
        self.calls.append(argv)
        if isinstance(self.code, Exception):
            raise self.code
        return self.code, ['said']

    def records(self):
        with open(os.path.join(self.state, C.STATE_FILE), encoding='utf-8') as f:
            return json.load(f)

    def run_job(self, ctx=None):
        self.ctx = ctx or Ctx()
        return self.job(self.ctx)


class NotRunning(unittest.TestCase):
    def test_each_agent_entry_not_running_is_listed_with_its_reason(self):
        sessions = {'_note': 'x', 'plain': {'agent': False, 'name': 'plain-a1', 'stem': 'plain'},
                    'kit': dict(ENTRY), 'off': dict(ENTRY, name='off-a1', stem='off', autostart=False),
                    'nameless': {'agent': True, 'stem': 'nameless'},
                    'stemless': {'agent': True, 'name': 'stemless-a1'},
                    'live': dict(ENTRY, name='live-a1', stem='live'),
                    'recycled': dict(ENTRY, name='rec-a1', stem='rec'),
                    'liveoff': dict(ENTRY, name='liveoff-a1', stem='liveoff', autostart=False),
                    'bad': 'not an object'}
        got = C.not_running(sessions, {'live-a1', 'rec-a2', 'liveoff-a1'})
        self.assertEqual(got, [('kit', 'down'), ('nameless', 'no name'), ('off', 'autostart off'),
                               ('stemless', 'no stem')])

    def test_an_entry_of_another_or_an_unknown_host_is_named_with_its_own_reason(self):
        # Not `down`: so it stays in the `left down:` note, never read as running or restarted.
        sessions = {'kit': dict(ENTRY), 'kit-codex': dict(ENTRY, name='kit-coordinator-codex', stem='kc',
                                                          host='codex'),
                    'odd': dict(ENTRY, name='odd-a1', stem='odd', host='nope')}
        self.assertEqual(C.not_running(sessions, set()),
                         [('kit', 'down'), ('kit-codex', 'host codex'), ('odd', "unknown host 'nope'")])

    def test_nothing_not_running_is_an_empty_list(self):
        self.assertEqual(C.not_running({'kit': dict(ENTRY)}, {'kit-coord-a1'}), [])


class Job(JobBase):
    def test_every_coordinator_is_running_only_when_none_is_left_down(self):
        self.live = ['kit-coord-a1']
        self.assertEqual(self.run_job().note, 'every coordinator is running')
        self.sessions['pmkit'] = dict(ENTRY, name='pmkit-a1', stem='pmkit', autostart=False)
        self.sessions['odd'] = {'agent': True, 'stem': 'odd'}
        self.sessions['bare'] = {'agent': True, 'name': 'bare-a1'}
        self.write('sessions.json', self.sessions)
        self.now += 300
        got = self.run_job()
        self.assertIsInstance(got, jobs.Skip)
        self.assertEqual(got.note, 'left down: bare (no stem), odd (no name), pmkit (autostart off)')
        self.assertEqual(self.calls, [], 'an entry left down is never started')

    def test_the_left_down_note_follows_the_decided_ones(self):
        self.sessions['pmkit'] = dict(ENTRY, name='pmkit-a1', stem='pmkit', autostart=False)
        self.write('sessions.json', self.sessions)
        self.live = []
        note = self.run_job().note
        self.assertTrue(note.startswith('kit: '), note)
        self.assertTrue(note.endswith('; left down: pmkit (autostart off)'), note)
        self.assertNotIn('every coordinator is running', note)

    def test_make_needs_a_state_dir(self):
        class S(object):
            home = self.tmp
        with mock.patch.object(lsettings, 'load', lambda home=None: lsettings.Settings({}, home=home)):
            self.assertIsNone(C.make(S()))
        with mock.patch.object(lsettings, 'load', lambda home=None: self.settings):
            job = C.make(S())
        self.assertEqual((job.name, job.every_s, job.first_s), (C.NAME, C.EVERY_S, C.FIRST_S))
        with mock.patch.object(lsettings, 'load', lambda home=None: (home, 'fresh')):
            self.assertEqual(job.run.load(), (self.tmp, 'fresh'))      # each run loads again

    def test_each_run_reads_the_launcher_settings_afresh(self):
        newer = lsettings.Settings({'state_dir': self.state, 'repos': {'new': self.tmp},
                                    'accounts': {n: [d] for n, d in self.acct.items()}},
                                   home=self.tmp)
        loads, offered = [], []
        self.job.load = lambda: loads.append(1) or newer      # an entry added after make
        with mock.patch.object(C, 'offered_ids', lambda s, *a, **k: offered.append(s) or []):
            self.run_job()
            self.assertIs(self.job.settings, newer)
            self.job.backlog('kit', ENTRY)
            self.run_job()
        self.assertEqual(len(loads), 2)
        self.assertIs(offered[-1], newer)

    def down_twice(self):
        self.live = ['kit-coord-a2']
        self.run_job()
        self.live = []
        for _ in range(2):
            self.now += 300
            note = self.run_job()
        return note

    def timed_out(self):
        raise subprocess.TimeoutExpired('Get-CimInstance Win32_Process', 4)

    def test_a_timed_out_listing_is_a_quiet_skip_and_the_next_run_still_restarts(self):
        self.live = ['kit-coord-a2']
        self.run_job()
        self.live = []
        self.now += 300
        self.run_job()                                            # down once
        good = self.job.procs
        self.job.procs = self.timed_out
        self.now += 300
        skipped = self.run_job()
        self.assertIsInstance(skipped, jobs.Skip)
        self.assertIn('timed out', skipped.note)
        self.assertEqual((self.calls, self.job._fails), ([], 0))
        self.job.procs = good
        self.now += 300
        self.assertIn('kit: started on account 2', self.run_job())

    def test_another_listing_failure_still_fails_the_run(self):
        self.job.procs = lambda: (_ for _ in ()).throw(RuntimeError('powershell exit 1'))
        with self.assertRaises(RuntimeError):
            self.run_job()
        self.assertEqual(self.job._fails, 1)

    def test_the_default_listing_waits_longer_than_the_session_start(self):
        with mock.patch.object(C.listing, 'list_processes', return_value=[]) as lp:
            self.assertEqual(C.list_processes(), [])
        lp.assert_called_once_with(timeout=C.PROC_TIMEOUT_S)
        self.assertGreater(C.PROC_TIMEOUT_S, C.listing.TIMEOUT)

    def test_a_crossing_on_the_entry_holds_the_start_until_its_claim_lapses(self):
        crossing = {'phase': 'stall-stop', 'phase_at': NOW}
        self.write('usage-crossover.json', {'crossings': {'kit': crossing}})
        self.assertIn('kit: the usage crossover is moving it', self.down_twice().note)
        self.assertEqual(self.calls, [])
        crossing['phase_at'] = self.now - 2 * 3600
        self.write('usage-crossover.json', {'crossings': {'kit': crossing}})
        self.now += 300
        self.assertIn('kit: started on account 2', self.run_job())

    def test_a_bad_crossover_file_fails_the_run_and_starts_nothing(self):
        self.live = ['kit-coord-a2']
        self.run_job()
        self.live = []
        with open(os.path.join(self.state, 'usage-crossover.json'), 'w') as f:
            f.write('{ not json')
        for _ in range(2):
            self.now += 300
            with self.assertRaises(LaunchError):
                self.run_job()
        self.assertEqual(self.calls, [])

    def test_a_down_coordinator_starts_on_the_second_run_and_only_once(self):
        self.live = ['kit-coord-a2']
        self.assertIsInstance(self.run_job(), jobs.Skip)          # seen running on account 2
        self.live = []
        self.now += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)          # down once
        self.assertEqual(self.calls, [])
        self.now += 300
        note = self.run_job()
        self.assertIn('kit: started on account 2', note)
        self.assertEqual(self.calls[0][-5:], ['start', '--session', 'kit', '--account', '2'])
        self.assertEqual(self.ctx.events, [('restarted-unchecked', 'kit:a2')])
        self.assertEqual(self.records()['kit']['starts'], [self.now])
        self.now += 300
        self.run_job()                                            # backoff: no second start
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.ctx.events, [])

    def test_a_longer_stem_running_does_not_hide_a_down_coordinator(self):
        self.live = ['kit-coord-a2']
        self.run_job()                                            # seen running on account 2
        self.live = ['kit-coord-docs-a1']                         # another stem that starts with kit-coord
        self.now += 300
        self.run_job()                                            # down once
        self.now += 300
        note = self.run_job()
        self.assertNotIsInstance(note, jobs.Skip)
        self.assertIn('kit: started on account 2', note)
        self.assertEqual(self.calls[0][-5:], ['start', '--session', 'kit', '--account', '2'])

    def test_the_plain_session_is_never_started(self):
        for _ in range(3):
            self.now += 300
            self.run_job()
        self.assertTrue(all(c[-3] == 'kit' for c in self.calls))

    def test_a_deliberate_stop_is_left_down(self):
        self.live = ['kit-coord-a1']
        self.run_job()
        self.live = []
        stamp = datetime.datetime.fromtimestamp(self.now + 60).strftime('%Y-%m-%d %H:%M:%S')
        with open(os.path.join(self.state, 'stop.log'), 'w', encoding='utf-8') as f:
            f.write("%s stopped 'kit-coord-a1' claude PID 1, window PID 2, conhost PID 3; successor '-'\n"
                    % stamp)
        for _ in range(3):
            self.now += 300
            note = self.run_job()
        self.assertEqual(self.calls, [])
        self.assertIn('on purpose', note.note)

    def test_over_the_limit_is_pushed_once_and_not_started(self):
        with open(os.path.join(self.acct['1'], 'usage-status.json'), 'w', encoding='utf-8') as f:
            json.dump(usage(97), f)
        ctx = Ctx()
        for _ in range(4):
            self.now += 300
            self.run_job(ctx)
        self.assertEqual(self.calls, [])
        self.assertEqual(ctx.events, [('over-limit', 'kit:a1')])

    def test_the_usage_file_judged_is_the_newest_reading_not_the_newest_write(self):
        second = os.path.join(self.tmp, 'a2b')
        os.makedirs(second)
        self.settings = lsettings.Settings({'state_dir': self.state,
                                            'accounts': {'1': [self.acct['1']], '2': [self.acct['2'], second]}},
                                           home=self.tmp)
        self.job = self.new_job()
        fresh, stale = (os.path.join(d, 'usage-status.json') for d in (self.acct['2'], second))
        for path, data in ((fresh, usage(10, age=60)), (stale, usage(10, age=3 * 3600))):
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f)
        os.utime(fresh, (NOW - 3600, NOW - 3600))
        os.utime(stale, (NOW, NOW))                  # written last, its reading older
        for _ in range(2):
            self.now += 300
            self.run_job()
        self.assertEqual(self.calls[0][-5:], ['start', '--session', 'kit', '--account', '2'])

    def test_a_failed_start_is_a_failure_and_counts_toward_the_cap(self):
        self.code = 2
        self.now += 300
        self.run_job()
        self.now += 300
        with self.assertRaises(C.StartFailed):
            self.run_job()
        self.assertEqual(len(self.records()['kit']['starts']), 1)

    def test_a_start_that_hangs_is_a_failure(self):
        self.code = subprocess.TimeoutExpired('x', 1)
        self.now += 300
        self.run_job()
        self.now += 300
        with self.assertRaises(C.StartFailed):
            self.run_job()

    def test_the_cap_survives_a_hub_restart_and_gives_up(self):
        self.code = 2
        ctx = Ctx()
        for _ in range(60):                 # five hours of runs, a fresh job object each hour
            if _ % 12 == 0:
                self.job = C.RestartJob(self.settings, procs=lambda: [], child=self.child,
                                        clock=lambda: self.now, kit=self.tmp,
                                        uptime=lambda: float('inf'), detached=self.detached)
            self.now += 300
            try:
                self.job(ctx)
            except C.StartFailed:
                pass
        self.assertEqual(len(self.calls), C.START_CAP)
        self.assertIn(('gave-up', 'kit'), ctx.events)

    def test_a_bad_state_file_is_a_failure_not_an_empty_cap(self):
        with open(os.path.join(self.state, C.STATE_FILE), 'w') as f:
            f.write('{not json')
        with self.assertRaises(LaunchError):
            self.run_job()

    def add_ret(self, **extra):
        self.sessions['ret'] = dict({'repo': 'ret', 'agent': True, 'stem': 'ret-coord', 'state': 'y.md',
                                     'account': 2, 'name': 'ret-coord-a2'}, **extra)
        self.write('sessions.json', self.sessions)

    def over(self, *accounts):
        for n in accounts:
            with open(os.path.join(self.acct[n], 'usage-status.json'), 'w', encoding='utf-8') as f:
                json.dump(usage(97), f)

    def test_two_coordinators_over_the_limit_in_one_run_reach_one_push(self):
        self.add_ret()
        self.over('1', '2')
        ctx = Ctx()
        for _ in range(4):
            self.now += 300
            self.run_job(ctx)
        self.assertEqual(self.calls, [])
        self.assertEqual(ctx.events, [('over-limit', 'kit:a1.ret:a2')])

    def test_a_hold_beside_a_start_is_pushed_on_the_next_run(self):
        self.add_ret()
        self.over('1')                      # kit holds over-limit, ret starts on account 2
        ctx = Ctx()
        for _ in range(3):
            self.now += 300
            self.run_job(ctx)
        self.assertEqual(ctx.events, [('restarted-unchecked', 'ret:a2'), ('over-limit', 'kit:a1')])

    def test_keys_past_the_detail_field_go_out_on_a_later_run(self):
        long_key = 'k' * 58                 # sorts after 'kit'; with ':a2' it fills the 64-character field
        self.sessions[long_key] = dict(ENTRY, stem='long-coord', name='long-coord-a2', account=2)
        self.write('sessions.json', self.sessions)
        self.over('1', '2')
        ctx = Ctx()
        for _ in range(4):
            self.now += 300
            self.run_job(ctx)
        self.assertEqual(ctx.events, [('over-limit', 'kit:a1'), ('over-limit', long_key + ':a2')])
        self.assertTrue(all(len(d) <= C.DETAIL_MAX for _, d in ctx.events))

    def test_two_coordinators_down_start_one_per_run(self):
        self.add_ret()
        self.now += 300
        self.run_job()                      # both down once
        self.now += 300
        note = self.run_job()
        self.assertEqual([c[-3] for c in self.calls], ['kit'])
        self.assertIn('ret: down; decided on the next run', note)
        self.now += 300
        self.run_job()
        self.assertEqual([c[-3] for c in self.calls], ['kit', 'ret'])
        self.assertEqual(self.ctx.events, [('restarted-unchecked', 'ret:a2')])

    def test_no_start_while_the_hub_closes(self):
        self.now += 300
        self.run_job()
        self.now += 300
        ctx = Ctx()
        ctx.stop.set()
        result = self.run_job(ctx)
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn('hub is closing', result.note)
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, C.STATE_FILE))
                         and self.records().get('kit', {}).get('starts'))

    def test_a_start_after_a_failing_streak_is_pushed_after_recovered(self):
        # the runner pushes `recovered` straight after the run that ends the streak, and the hub
        # keeps one owed push per job: the restart must go out on the next run, not before it
        pushes = []
        runner = jobs.Jobs([jobs.Job(C.NAME, C.EVERY_S, self.job)],
                           notify=lambda name, word, detail=None: pushes.append((word, detail)))
        bad = os.path.join(self.state, C.STATE_FILE)
        with open(bad, 'w') as f:
            f.write('{not json')
        for _ in range(jobs.FAIL_PUSH):
            self.now += 300
            runner.run_now(C.NAME)
        self.assertEqual(pushes, [('failing', None)])
        os.remove(bad)
        for _ in range(2):                  # down once (a Skip keeps the streak), then the start
            self.now += 300
            runner.run_now(C.NAME)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(pushes[-1], ('recovered', None))
        self.now += 300
        runner.run_now(C.NAME)
        self.assertEqual(pushes, [('failing', None), ('recovered', None),
                                  ('restarted-unchecked', 'kit:a1')])

    def test_a_start_with_no_failing_streak_is_pushed_in_its_own_run(self):
        bad = os.path.join(self.state, C.STATE_FILE)
        with open(bad, 'w') as f:
            f.write('{not json')
        for _ in range(jobs.FAIL_PUSH - 1):
            self.now += 300
            with self.assertRaises(LaunchError):
                self.run_job()
        os.remove(bad)
        self.now += 300
        self.run_job()
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('restarted-unchecked', 'kit:a1')])

    def test_a_start_that_cannot_run_is_a_failure(self):
        self.code = OSError('no python')
        self.now += 300
        self.run_job()
        self.now += 300
        with self.assertRaises(C.StartFailed) as cm:
            self.run_job()
        self.assertIn('could not start', str(cm.exception))
        self.assertEqual(len(self.records()['kit']['starts']), 1)

    def test_a_coordinator_that_comes_back_resets_the_down_count(self):
        self.now += 300
        self.run_job()                      # down once
        self.live = ['kit-coord-a1']
        self.now += 300
        self.run_job()
        self.live = []
        self.now += 300
        self.run_job()                      # down once again, not twice
        self.assertEqual(self.calls, [])


class BootAction(unittest.TestCase):
    def test_once_per_boot_at_any_uptime(self):
        self.assertEqual(C.boot_action(None, 240, NOW), C.RUN)
        self.assertEqual(C.boot_action({}, C.BOOT_S - 1, NOW), C.RUN)
        self.assertEqual(C.boot_action({'boot_at': 'x'}, 240, NOW), C.RUN)       # a bad record is none
        self.assertIsNone(C.boot_action(None, float('inf'), NOW))              # uptime unknown: never
        self.assertIsNone(C.boot_action({'boot_at': NOW - 86400}, float('inf'), NOW))
        self.assertIsNone(C.boot_action({'boot_at': NOW - 240 + 30}, 240, NOW))     # this boot, run
        self.assertIsNone(C.boot_action({'boot_at': NOW - 7200 - 100}, 7200, NOW))  # within BOOT_SAME_S
        self.assertEqual(C.boot_action({'boot_at': NOW - 86400}, 240, NOW), C.RUN)  # an earlier boot
        self.assertEqual(C.boot_action({'boot_at': NOW - 86400}, 7200, NOW), C.RUN)  # late sign-in

    def test_clock_drift_over_a_long_uptime_is_still_this_boot(self):
        up = 14 * 86400                                         # two weeks up, 250 s of drift
        self.assertIsNone(C.boot_action({'boot_at': NOW - up - 250}, up, NOW))
        self.assertIsNone(C.boot_action({'boot_at': NOW - up + 250}, up, NOW))

    def test_a_reboot_after_a_long_boot_is_a_new_boot(self):
        up = 14 * 86400                                         # the boot before lasted 16 days
        self.assertEqual(C.boot_action({'boot_at': NOW - up - 16 * 86400}, up, NOW), C.RUN)

    def test_no_boot_kept_and_up_long_only_keeps_the_boot(self):
        self.assertEqual(C.boot_action(None, C.BOOT_S, NOW), C.MARK)
        self.assertEqual(C.boot_action({}, 3 * 3600, NOW), C.MARK)


class AfterBoot(JobBase):
    """The hub, as the only restarter, runs launch.py after-reboot once per boot (plain sessions
    and the PM); the coordinators stay this job's."""

    def setUp(self):
        JobBase.setUp(self)
        self.live = ['kit-coord-a1']                            # the coordinator runs: no start

    def test_the_first_run_after_a_boot_starts_after_reboot_once(self):
        self.uptime = 240
        note = self.run_job()
        self.assertNotIsInstance(note, jobs.Skip)
        self.assertIn('after-reboot started', note)
        (argv, cwd), = self.spawned
        self.assertEqual(argv[-2:], [os.path.join(self.tmp, 'tools', 'launch.py'), 'after-reboot'])
        self.assertEqual(cwd, self.tmp)
        self.assertEqual(self.records()[C.BOOT_KEY], {'boot_at': NOW - 240})
        self.assertEqual(self.calls, [])                        # no coordinator start on this run
        self.now += 300
        self.uptime += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(len(self.spawned), 1)

    def test_a_boot_pass_whose_listing_times_out_starts_after_reboot_once_and_skips(self):
        self.uptime = 240
        self.job._fails = 2                                     # failures in a row from before
        self.job.procs = lambda: (_ for _ in ()).throw(subprocess.TimeoutExpired('Get-CimInstance', 4))
        result = self.run_job()
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn('after-reboot started', result.note)      # the boot step ran first, and is reported
        self.assertIn('timed out', result.note)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.records()[C.BOOT_KEY], {'boot_at': NOW - 240})
        self.assertEqual(self.job._fails, 2)                    # a Skip keeps the count (and the runner's ok_at)
        self.job.procs = lambda: [proc(n) for n in self.live]
        self.now += 300
        self.uptime += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(len(self.spawned), 1)                  # the kept boot: not started again

    def test_a_hub_restart_soon_after_the_boot_does_not_run_it_again(self):
        self.uptime = 240
        self.run_job()
        self.job = self.new_job()                               # the hub restarted
        self.now += 600
        self.uptime += 600
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(len(self.spawned), 1)

    def test_no_boot_kept_and_up_long_keeps_the_boot_without_running_it(self):
        self.uptime = 3 * 3600                                  # a first install, or a lost file
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.spawned, [])
        self.assertEqual(self.records()[C.BOOT_KEY], {'boot_at': NOW - 3 * 3600})
        self.uptime = 240                                       # the same process asks only once
        self.now += 300
        self.run_job()
        self.assertEqual(self.spawned, [])

    def test_a_late_sign_in_still_runs_it(self):
        self.write(C.STATE_FILE, {C.BOOT_KEY: {'boot_at': NOW - 86400}})    # an older boot
        self.uptime = 2 * 3600                                  # the owner signed in 2 h after boot
        note = self.run_job()
        self.assertIn('after-reboot started', note)
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.records()[C.BOOT_KEY], {'boot_at': NOW - 2 * 3600})

    def test_a_hub_restart_in_the_same_boot_does_not_run_it_at_any_uptime(self):
        self.write(C.STATE_FILE, {C.BOOT_KEY: {'boot_at': NOW - 2 * 3600}})  # this boot, already run
        self.uptime = 2 * 3600
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.spawned, [])

    def test_a_bad_state_file_still_runs_it_and_writes_nothing(self):
        bad = os.path.join(self.state, C.STATE_FILE)
        with open(bad, 'w') as f:
            f.write('{not json')
        self.uptime = 240
        with self.assertRaises(LaunchError):                    # still a failure: the cap is unread
            self.run_job()
        self.assertEqual(len(self.spawned), 1)
        with open(bad) as f:
            self.assertEqual(f.read(), '{not json')
        self.now += 300
        with self.assertRaises(LaunchError):
            self.run_job()
        self.assertEqual(len(self.spawned), 1)                  # this hub process asks once

    def test_a_bad_sessions_json_still_runs_it(self):
        with open(os.path.join(self.state, 'sessions.json'), 'w') as f:
            f.write('{not json')
        self.uptime = 240
        with self.assertRaises(Exception):
            self.run_job()
        self.assertEqual(len(self.spawned), 1)
        self.assertIn(C.BOOT_KEY, self.records())

    def test_a_child_that_cannot_start_fails_the_run_and_is_tried_again(self):
        self.uptime = 240
        self.spawn_error = OSError('no python')
        with self.assertRaises(C.StartFailed):
            self.run_job()
        self.assertFalse(os.path.exists(os.path.join(self.state, C.STATE_FILE)))
        self.spawn_error = None
        self.now += 300
        self.uptime += 300
        self.run_job()
        self.assertEqual(len(self.spawned), 1)
        self.assertEqual(self.records()[C.BOOT_KEY], {'boot_at': NOW - 240})

    def test_the_boot_record_is_not_a_coordinator(self):
        self.write(C.STATE_FILE, {C.BOOT_KEY: {'boot_at': NOW - 86400}})
        self.live = ['kit-coord-a2']                            # seen on account 2
        self.run_job()
        rec = self.records()
        self.assertEqual(rec[C.BOOT_KEY], {'boot_at': NOW - 86400})
        self.assertEqual(rec['kit']['account'], '2')


WAKE = None                                                 # set by WakeFixture.setUp


class WakeFixture(unittest.TestCase):
    def setUp(self):                                        # per test, so each one is red on the base
        global WAKE
        WAKE = C.Wake('its repo has new startable records: EX-B', ['EX-B'])


STOPPED = {'seen_at': NOW - 900, 'account': '1'}            # with last_stop NOW - 600: deliberate


class WakeDecide(WakeFixture):
    def test_a_wake_lifts_the_deliberate_stop(self):
        d = decide(record=STOPPED, last_stop=NOW - 600, wake=WAKE)
        self.assertEqual((d.start, d.account, d.wake), (True, '1', WAKE))
        self.assertIn('woken (its repo has new startable records: EX-B)', d.reason)

    def test_no_wake_still_holds_the_deliberate_stop(self):
        self.assertIn('on purpose', decide(record=STOPPED, last_stop=NOW - 600).reason)

    def test_a_wake_lifts_no_other_hold(self):
        self.assertEqual(decide(record=STOPPED, last_stop=NOW - 600, wake=WAKE,
                                live=['kit-coord-a1']).reason, 'running')
        self.assertFalse(decide(entry=dict(ENTRY, autostart=False), record=STOPPED,
                                last_stop=NOW - 600, wake=WAKE).start)
        self.assertFalse(decide(record=STOPPED, last_stop=NOW - 600, wake=WAKE, down_runs=1).start)
        capped = dict(STOPPED, starts=[NOW - 20000, NOW - 15000, NOW - 9000])
        self.assertEqual(decide(record=capped, last_stop=NOW - 600, wake=WAKE).word, 'gave-up')
        self.assertIn('backoff', decide(record=dict(STOPPED, starts=[NOW - 300]), last_stop=NOW - 600,
                                        wake=WAKE).reason)
        d = decide(record=STOPPED, last_stop=NOW - 600, wake=WAKE,
                   accounts={'1': C.AccountState(True, usage(96))})
        self.assertEqual((d.start, d.word), (False, 'over-limit'))

    def test_the_account_pick_applies_to_a_wake_start(self):
        d = decide(record=STOPPED, last_stop=NOW - 600, wake=WAKE,
                   accounts={'1': C.AccountState(True, usage(50, week_in=3 * 86400)),
                             '2': C.AccountState(True, usage(50, week_in=86400))})
        self.assertEqual((d.start, d.account, d.wake), (True, '2', WAKE))

    def test_a_crash_restart_carries_no_wake(self):
        d = decide(record={'seen_at': NOW - 300, 'account': '1'}, last_stop=NOW - 86400, wake=WAKE)
        self.assertTrue(d.start)
        self.assertIsNone(d.wake)


class WakeParts(WakeFixture):
    def test_backlog_wake_is_an_id_outside_the_baseline(self):
        w = C.backlog_wake({'EX-A', 'EX-C', 'EX-B'}, ['EX-A'])
        self.assertEqual(w.ids, ['EX-B', 'EX-C'])
        self.assertEqual(w.reason, 'its repo has new startable records: EX-B, EX-C')
        self.assertIsNone(C.backlog_wake({'EX-A'}, ['EX-A', 'EX-Z']))
        self.assertIsNone(C.backlog_wake(set(), []))

    def test_a_long_list_names_five_then_the_rest_as_a_count(self):
        w = C.backlog_wake(['EX-%d' % i for i in range(8)], [])
        self.assertTrue(w.reason.endswith('EX-0, EX-1, EX-2, EX-3, EX-4 +3 more'))
        self.assertEqual(len(w.ids), 8)

    def test_wake_of_takes_the_first_reason(self):
        self.assertIs(C.wake_of(None, WAKE), WAKE)
        self.assertIsNone(C.wake_of(None, None))

    def test_the_wake_prompt_names_the_entry_state_note(self):
        self.assertEqual(C.wake_prompt(WAKE, 'C:/notes/state-kit.md'),
                         'Started by the hub: its repo has new startable records: EX-B. '
                         'Read your state note (C:/notes/state-kit.md), then run backlog next.')
        self.assertTrue(C.wake_prompt(WAKE, '').endswith('Read your state note, then run backlog next.'))

    def test_a_wake_start_passes_a_short_prompt_and_a_plain_start_none(self):
        argv = C.start_argv('K', 'kit', '2', C.wake_prompt(WAKE))
        self.assertEqual(argv[-2], '--prompt')
        self.assertEqual(argv[-1], 'Started by the hub: its repo has new startable records: EX-B. '
                                   'Read your state note, then run backlog next.')
        self.assertEqual(C.start_argv('K', 'kit', '2')[-2:], ['--account', '2'])

    def test_the_sessions_of_a_coordinator(self):
        self.assertEqual(C.wake_sessions('kit', {'repo': 'kitrepo'}), ['kit'])
        self.assertEqual(C.wake_sessions('game', {'repo': 'game'}), ['game', None])


class Rec(object):
    def __init__(self, rid):
        self.id = rid


class Offered(unittest.TestCase):
    """offered_ids over stand-ins for the store: the offer of each session, deduplicated."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, 'repo')
        os.makedirs(self.repo)
        self.settings = lsettings.Settings({'state_dir': self.tmp,
                                            'repos': {'game': self.repo, 'kitrepo': self.repo}},
                                           home=self.tmp)
        self.by_session = {}
        self.opened, self.loads, self.lives = [], [], []

    def kit_json(self, data):
        with open(os.path.join(self.repo, '.kit.json'), 'w', encoding='utf-8') as f:
            json.dump(data, f)

    def offered(self, key, entry, pm=(None, None, None), **kw):
        from kitlib.backlog import offer as omod
        from kitlib.backlog import opener, plan_narrow
        from kitlib.backlog import store_live

        class Store(object):
            def __init__(s, session):
                s.session = session

            def load(s):
                self.loads.append(s.session)
                return 'snap'

        class Ctx(object):
            def __init__(s, root, session):
                s.root, s.remote, s.store, s.session = root, 'origin', Store(session), session

        def open_store(root, fetch=True, session=None, branch=None, *, probes):
            self.assertIs(probes, opener.NO_PROBES)     # an offer read stops no pull
            self.opened.append((root, fetch, session))
            return Ctx(root, session)

        def offer_for(snap, ctx, branch=None, cap=5, seeds=(), holding=None, narrow=False):
            # as `next --session <key>` asks: the repo's cap, narrowing on
            self.assertEqual((snap, cap, holding, narrow), ('snap', 3, ['pull'], True))
            self.lives.append(getattr(ctx, 'session_live', 'unset'))
            return [mock.Mock(rec=Rec(r)) for r in self.by_session.get(ctx.session, ())], [], holding, None
        with mock.patch.object(opener, 'open_store', open_store), \
                mock.patch.object(opener, 'repo_cap', lambda top: 3), \
                mock.patch.object(plan_narrow, 'offer_for', offer_for), \
                mock.patch.object(omod, 'in_flight_split', lambda snap, root, remote: (['pull'], [], None)), \
                mock.patch.object(store_live, 'pm_data_live_store',
                                  pm if callable(pm) else lambda root: pm):
            return C.offered_ids(self.settings, key, entry, **kw)

    def test_a_session_tagged_coordinator_reads_its_own_session_only(self):
        self.kit_json({'backlog': {'store': 'ref'}})
        self.by_session = {'kit': ['EX-A'], None: ['EX-UNTAGGED']}
        self.assertEqual(self.offered('kit', {'repo': 'kitrepo'}), {'EX-A'})
        self.assertEqual(self.opened, [(self.repo, False, 'kit')])     # no fetch

    def test_a_main_coordinator_also_reads_the_untagged_records_once_each(self):
        self.kit_json({'backlog': {'store': 'ref'}})
        self.by_session = {'game': ['EX-R1', 'EX-R2'], None: ['EX-R2', 'EX-R3']}
        self.assertEqual(self.offered('game', {'repo': 'game'}), {'EX-R1', 'EX-R2', 'EX-R3'})
        self.assertEqual([s for _, _, s in self.opened], ['game', None])
        self.assertEqual(len(self.loads), 1)                          # one store read for both

    def test_the_liveness_given_judges_every_sessions_offer_as_next_does(self):
        self.kit_json({'backlog': {'store': 'ref'}})
        self.by_session = {'game': ['EX-R1'], None: ['EX-R2']}
        live = object()
        self.offered('game', {'repo': 'game'}, session_live=live)
        self.assertEqual(self.lives, [live, live])                # both offers of the main one

    def test_no_liveness_given_leaves_it_none(self):
        self.kit_json({'backlog': {'store': 'ref'}})
        self.offered('kit', {'repo': 'kitrepo'})
        self.assertEqual(self.lives, [None])

    def test_a_repo_naming_no_store_reads_its_pm_data_worktree(self):
        self.kit_json({})
        pm = os.path.join(self.tmp, 'pm')
        self.by_session = {'kit': ['EX-A']}
        self.assertEqual(self.offered('kit', {'repo': 'kitrepo'}, pm=(pm, 'kit/backlog', None)), {'EX-A'})
        self.assertEqual(self.opened[0][0], pm)

    def test_no_store_named_anywhere_reads_the_repo_itself(self):
        self.offered('kit', {'repo': 'kitrepo'}, pm=(None, None, None))     # no .kit.json at all
        self.assertEqual(self.opened[0][0], self.repo)
        self.opened = []
        self.offered('kit', {'repo': 'kitrepo'}, pm=(os.path.join(self.tmp, 'pm'), None, None))
        self.assertEqual(self.opened[0][0], self.repo)                # its PM data names none either

    def test_a_bug_in_the_pm_data_lookup_is_not_taken_for_unread(self):
        def bug(root):
            raise KeyError('a bug')
        with self.assertRaises(KeyError):
            self.offered('kit', {'repo': 'kitrepo'}, pm=bug)
        self.assertEqual(self.opened, [])

    def test_what_cannot_be_read_is_unread_and_opens_nothing(self):
        with self.assertRaises(C.BacklogUnread):
            self.offered('x', {'repo': 'nowhere'})                    # not in launcher.repos
        with self.assertRaises(C.BacklogUnread):
            self.offered('kit', {'repo': 'kitrepo'}, pm=(None, None, 'no worktree has the branch'))
        self.kit_json('not an object')
        with self.assertRaises(C.BacklogUnread):
            self.offered('kit', {'repo': 'kitrepo'})
        self.assertEqual(self.opened, [])

    def test_a_store_failure_is_unread(self):
        from kitlib.backlog import offer as omod
        from kitlib.backlog.errors import Failure
        self.kit_json({'backlog': {'store': 'ref'}})
        for exc in (Failure('bad scope'), omod.PartitionError('1 != 2')):
            def boom(*a, **k):
                raise exc
            from kitlib.backlog import opener
            with mock.patch.object(opener, 'open_store', boom), self.assertRaises(C.BacklogUnread):
                C.offered_ids(self.settings, 'kit', {'repo': 'kitrepo'})


class WakeJob(JobBase):
    """The job with its backlog read replaced: `self.offer` a set of ids, or an exception."""

    def setUp(self):
        self.offer = set()
        self.reads = []
        super().setUp()

    def new_job(self):
        return C.RestartJob(self.settings, procs=lambda: [proc(n) for n in self.live],
                            child=self.child, clock=lambda: self.now, kit=self.tmp,
                            uptime=lambda: self.uptime, detached=self.detached, backlog=self.backlog)

    def backlog(self, key, entry):
        self.reads.append(key)
        if isinstance(self.offer, Exception):
            raise self.offer
        return set(self.offer)

    def stop(self, name='kit-coord-a1', after=60):
        stamp = datetime.datetime.fromtimestamp(self.now + after).strftime('%Y-%m-%d %H:%M:%S')
        with open(os.path.join(self.state, 'stop.log'), 'a', encoding='utf-8') as f:
            f.write("%s stopped '%s' claude PID 1, window PID 2, conhost PID 3; successor '-'\n"
                    % (stamp, name))

    def held_run(self):
        """Seen running, then stopped on purpose."""
        self.live = ['kit-coord-a1']
        self.run_job()
        self.live = []
        self.stop()

    def test_the_wake_judges_session_liveness_from_the_runs_listing(self):
        got = []

        def offered(settings, key, entry, session_live=None):
            got.append(session_live)
            return set(self.offer)
        self.job = C.RestartJob(self.settings, procs=lambda: [proc(n) for n in self.live],
                                child=self.child, clock=lambda: self.now, kit=self.tmp,
                                uptime=lambda: self.uptime, detached=self.detached)
        with mock.patch.object(C, 'offered_ids', offered):
            self.held_run()
            self.live = ['plain-a1']
            for _ in range(2):
                self.now += 300
                self.run_job()
        self.assertEqual(len(got), 1)                             # the baseline read
        live = got[0]
        self.assertIsNotNone(live)
        self.assertEqual(live.live('plain'), (True, None))       # its stem runs in this listing
        self.assertEqual(live.live('kit'), (False, None))
        self.assertIsNone(live.live('nobody')[0])               # not in sessions.json: unread

    def test_the_first_held_run_keeps_a_baseline_and_a_new_record_wakes_it(self):
        self.offer = {'EX-A'}
        self.held_run()
        for _ in range(2):
            self.now += 300
            self.run_job()
        self.assertEqual(self.calls, [])                          # EX-A was offered at the stop
        self.assertEqual(self.records()['kit']['held']['ids'], ['EX-A'])
        self.offer = {'EX-A', 'EX-B'}
        self.now += 300
        note = self.run_job()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][-4:], ['--account', '1', '--prompt',
                                              'Started by the hub: its repo has new startable records: '
                                              'EX-B. Read your state note (x.md), then run backlog '
                                              'next.'])
        self.assertIn('kit: started on account 1 (woken: its repo has new startable records: EX-B)', note)
        self.assertEqual(self.ctx.events, [('restarted-unchecked', 'kit:a1')])

    def test_a_coordinator_that_stops_again_is_not_woken_for_the_same_records(self):
        self.offer = set()
        self.held_run()
        for _ in range(2):                                        # down 1 of 2: not read
            self.now += 300
            self.run_job()                                        # then the baseline: nothing offered
        self.offer = {'EX-B'}
        self.now += 300
        self.run_job()
        self.assertEqual(len(self.calls), 1)                      # woken for EX-B
        self.live = ['kit-coord-a1']
        self.now += 300
        self.run_job()                                            # it came up, found EX-B not for it
        self.assertNotIn('held', self.records()['kit'])
        self.live = []
        self.stop()
        for _ in range(4):
            self.now += 3600
            self.run_job()
        self.assertEqual(len(self.calls), 1)
        self.offer = {'EX-B', 'EX-C'}
        self.now += 3600
        self.run_job()
        self.assertEqual(len(self.calls), 2)
        self.assertIn('EX-C', self.calls[1][-1])
        self.assertNotIn('EX-B', self.calls[1][-1])

    def test_a_backlog_that_cannot_be_read_is_a_note_not_a_failure(self):
        self.held_run()
        self.offer = C.BacklogUnread('the store could not be read (Failure)')
        for _ in range(3):
            self.now += 300
            result = self.run_job()
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn('kit: backlog not read, so not woken: the store could not be read (Failure)', result.note)
        self.assertIn('on purpose', result.note)
        self.assertEqual(self.calls, [])
        self.assertNotIn('held', self.records()['kit'])           # no baseline from a failed read

    def test_a_bug_in_the_backlog_read_fails_the_run(self):
        self.held_run()
        self.offer = KeyError('a bug')                            # not BacklogUnread
        self.now += 300
        self.run_job()                                            # down 1 of 2: not read
        self.now += 300
        with self.assertRaises(KeyError):
            self.run_job()

    def test_an_autostart_off_entry_reads_nothing_and_keeps_no_baseline(self):
        self.held_run()
        self.sessions['kit'] = dict(ENTRY, autostart=False)
        self.write('sessions.json', self.sessions)
        self.offer = {'EX-A'}
        for _ in range(3):
            self.now += 300
            self.run_job()
        self.offer = {'EX-A', 'EX-B'}
        self.now += 300
        result = self.run_job()
        self.assertEqual((self.reads, self.calls), ([], []))
        self.assertNotIn('held', self.records().get('kit', {}))
        self.assertIsInstance(result, jobs.Skip)                  # down_entries leaves it out

    def test_the_cheap_holds_come_before_the_read(self):
        self.held_run()
        self.now += 300
        self.run_job()                                            # down 1 of 2
        self.assertEqual(self.reads, [])
        rec = self.records()
        rec['kit']['starts'] = [self.now - 60]                    # in its backoff
        self.write(C.STATE_FILE, rec)
        self.now += 300
        self.run_job()
        self.assertEqual(self.reads, [])
        self.assertNotIn('held', self.records()['kit'])

    def test_a_new_stop_with_no_sighting_between_resets_the_baseline(self):
        self.held_run()
        for _ in range(2):
            self.now += 300
            self.run_job()                                        # baseline: nothing offered
        first = self.records()['kit']['held']['stop_at']
        self.offer = {'EX-B'}
        self.stop()                                               # stopped again, never seen up
        self.now += 300
        self.run_job()
        held = self.records()['kit']['held']
        self.assertNotEqual(held['stop_at'], first)
        self.assertEqual(held['ids'], ['EX-B'])                   # the new stop's baseline
        self.assertEqual(self.calls, [])
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls, [])                          # EX-B was there at the new stop

    def test_the_backlog_is_read_only_for_a_deliberate_stop(self):
        self.live = ['kit-coord-a1']
        self.run_job()                                            # running
        self.live = []
        for _ in range(2):
            self.now += 300
            self.run_job()                                        # a crash: restarted, no read
        self.assertEqual(self.reads, [])
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn('--prompt', self.calls[0])               # a plain restart keeps today's argv


def item(kind, doc_id, at, sender='kit', **more):
    return dict({'kind': kind, 'id': doc_id, 'from': sender, 'at': iso(at)}, **more)


class OwnerParts(unittest.TestCase):
    def test_owner_wake_names_answers_and_decisions_newer_than_since(self):
        w = C.owner_wake('kit', [item('question', 'EX-Q2', NOW + 5), item('approval', 'EX-A3', NOW + 9),
                                 item('question', 'EX-Q1', NOW - 5)], NOW)
        self.assertEqual(w.ids, ['EX-Q2', 'EX-A3'])
        self.assertEqual(w.reason, 'an owner answer is pending for it: EX-Q2; '
                                   'an approval it asked for is decided: EX-A3')
        self.assertEqual(w.then, 'run hub pending --for kit')

    def test_nothing_newer_or_a_bad_stamp_wakes_nothing(self):
        self.assertIsNone(C.owner_wake('kit', [item('question', 'EX-Q1', NOW - 5)], NOW))
        self.assertIsNone(C.owner_wake('kit', [{'kind': 'question', 'id': 'EX-Q1', 'at': 'x'}], NOW))
        self.assertIsNone(C.owner_wake('kit', [], NOW))

    def test_since_is_the_session_start_else_the_stop_less_a_stamp(self):
        self.assertEqual(C.owner_since({'started_at': NOW - 50}, NOW), NOW - 50)
        self.assertEqual(C.owner_since({}, NOW), NOW - C.STAMP_S)
        self.assertEqual(C.owner_since({'started_at': True}, NOW), NOW - C.STAMP_S)

    def test_a_records_wake_prompt_is_unchanged(self):
        w = C.backlog_wake({'EX-B'}, [])
        self.assertEqual(C.wake_prompt(w, 'x.md'), 'Started by the hub: its repo has new startable '
                         'records: EX-B. Read your state note (x.md), then run backlog next.')

    def test_owner_items_keeps_answers_and_approvals_for_the_key(self):
        got = C.owner_items(lambda key: [item('question', 'EX-Q1', NOW), item('approval', 'EX-A1', NOW),
                                         item('todo', 'EX-T1', NOW), item('question', 'EX-Q2', NOW, 'pm')],
                            'kit')
        self.assertEqual([i['id'] for i in got], ['EX-Q1', 'EX-A1'])

    def test_owner_items_unread(self):
        from kitlib.hubsite.store import HubError

        def closed(key):
            raise HubError('store', 'closed')
        with self.assertRaises(C.OwnerUnread):
            C.owner_items(closed, 'kit')
        with self.assertRaises(C.OwnerUnread):
            C.owner_items(None, 'kit')


class OwnerJob(JobBase):
    """The job with its pending read replaced: `self.items`, or an exception; processes carry a
    Created time, `self.created` (None: none)."""

    def setUp(self):
        self.items = []
        self.pend_reads = []
        self.offer = set()
        self.reads = []
        self.created = NOW - 3600
        super().setUp()

    def new_job(self):
        return C.RestartJob(self.settings, procs=self.procs, child=self.child, clock=lambda: self.now,
                            kit=self.tmp, uptime=lambda: self.uptime, detached=self.detached,
                            backlog=self.backlog, hub=C.HubReads(self.pending, None))

    def procs(self):
        rows = [proc(n) for n in self.live]
        if self.created is not None:
            for r in rows:
                r['Created'] = iso(self.created)
        return rows

    def backlog(self, key, entry):
        self.reads.append(key)
        return set(self.offer)

    def pending(self, key, entry):
        self.pend_reads.append(key)
        if isinstance(self.items, Exception):
            raise self.items
        return list(self.items)

    stop = WakeJob.stop
    held_run = WakeJob.held_run

    def down(self, runs=2):
        for _ in range(runs):
            self.now += 300
            result = self.run_job()
        return result

    def test_an_answer_that_came_in_while_it_wound_down_wakes_it(self):
        self.held_run()                                           # last seen NOW, stopped NOW + 60
        self.items = [item('question', 'EX-Q7', NOW + 30)]          # between the sighting and the stop
        note = self.down()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][-2:], ['--prompt', 'Started by the hub: an owner answer is '
                         'pending for it: EX-Q7. Read your state note (x.md), then run hub pending '
                         '--for kit.'])
        self.assertIn('(woken: an owner answer is pending for it: EX-Q7)', note)
        self.assertEqual(self.reads, [])                          # the cheaper read decided
        self.assertEqual(self.ctx.events, [('restarted-unchecked', 'kit:a1')])

    def test_a_decided_approval_and_a_class_question_wake_it(self):
        self.held_run()
        self.items = [item('approval', 'EX-A4', NOW + 100),
                      item('question', 'EX-Q8', NOW + 100, **{'class': 'c'})]
        self.down()
        self.assertEqual(len(self.calls), 1)
        self.assertIn('an owner answer is pending for it: EX-Q8; an approval it asked for is decided: EX-A4',
                      self.calls[0][-1])

    def test_an_answer_older_than_the_session_start_does_not_wake_it(self):
        self.held_run()
        self.items = [item('question', 'EX-Q1', NOW - 7200)]        # pending before it started
        self.down(3)
        self.assertEqual(self.calls, [])
        self.assertTrue(self.reads)                               # the records flow still ran

    def test_without_a_start_time_the_stop_is_the_threshold(self):
        self.created = None
        self.held_run()
        self.assertNotIn('started_at', self.records()['kit'])
        self.items = [item('question', 'EX-Q1', NOW + 30)]          # before the stop at NOW + 60
        self.down()
        self.assertEqual(self.calls, [])
        self.items.append(item('question', 'EX-Q2', NOW + 90))
        self.down(1)
        self.assertEqual(len(self.calls), 1)
        self.assertIn('EX-Q2', self.calls[0][-1])
        self.assertNotIn('EX-Q1', self.calls[0][-1])

    def test_started_at_is_the_process_creation_time(self):
        self.live = ['kit-coord-a1']
        self.run_job()
        self.assertEqual(self.records()['kit']['started_at'], NOW - 3600)

    def test_the_pending_read_waits_for_the_cheap_holds(self):
        self.held_run()
        self.items = [item('question', 'EX-Q7', NOW + 30)]
        self.now += 300
        self.run_job()                                            # down 1 of 2
        self.assertEqual(self.pend_reads, [])
        rec = self.records()
        rec['kit']['starts'] = [self.now - 60]                    # in its backoff
        self.write(C.STATE_FILE, rec)
        self.now += 300
        self.run_job()
        self.assertEqual((self.pend_reads, self.calls), ([], []))

    def test_a_crash_and_autostart_off_read_nothing(self):
        self.live = ['kit-coord-a1']
        self.run_job()
        self.live = []
        self.items = [item('question', 'EX-Q7', NOW + 30)]
        self.down()                                               # no stop.log line: a crash
        self.assertEqual(self.pend_reads, [])
        self.assertNotIn('--prompt', self.calls[0])
        self.sessions['kit'] = dict(ENTRY, autostart=False)
        self.write('sessions.json', self.sessions)
        self.stop()
        self.down(3)
        self.assertEqual(self.pend_reads, [])

    def test_a_woken_coordinator_that_stops_again_is_not_woken_for_the_same_answer(self):
        self.held_run()
        self.items = [item('question', 'EX-Q7', NOW + 30)]
        self.down()
        self.assertEqual(len(self.calls), 1)
        self.live = ['kit-coord-a1']
        self.created = self.now + 10                              # the new session starts after EX-Q7
        self.run_job()
        self.live = []
        self.stop()                                               # it found nothing to do, stops
        for _ in range(4):
            self.now += 3600
            self.run_job()
        self.assertEqual(len(self.calls), 1)

    def test_a_woken_session_that_starts_and_stops_between_two_runs_is_not_woken_again(self):
        self.held_run()
        self.items = [item('question', 'EX-Q7', NOW + 30)]
        self.down()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.records()['kit']['started_at'], self.now)   # the start resets it
        self.stop()                                               # up and down before the next run
        for _ in range(4):
            self.now += 3600
            self.run_job()
        self.assertEqual(len(self.calls), 1)

    def test_started_at_keeps_the_earliest_of_the_stored_and_the_live_values(self):
        self.live = ['kit-coord-a1']
        self.run_job()
        self.created = NOW - 100                                  # only a later session still runs
        self.run_job()
        self.assertEqual(self.records()['kit']['started_at'], NOW - 3600)
        rows = [dict(proc('kit-coord-a1'), Created=iso(NOW - 50)),
                dict(proc('kit-coord-a1'), Created=iso(NOW - 4000))]
        self.procs = lambda: rows
        self.job = self.new_job()
        self.run_job()
        self.assertEqual(self.records()['kit']['started_at'], NOW - 4000)   # the earliest row of a name

    def test_pending_unread_is_a_note_and_the_records_wake_still_runs(self):
        self.held_run()
        self.items = C.OwnerUnread('the hub gives the job no pending read')
        self.down(1)
        self.offer = {'EX-A'}
        self.now += 300
        result = self.run_job()
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn('kit: owner answers not read, so not woken for them', result.note)
        self.assertEqual(self.records()['kit']['held']['ids'], ['EX-A'])   # the baseline was kept

    def test_make_reads_sources_pending_at_run_time(self):
        class Src(object):
            home = None
        src = Src()
        with mock.patch('kitlib.launcher.settings.load', return_value=self.settings):
            job = C.make(src)
        with self.assertRaises(C.OwnerUnread):
            job.run.pending('kit', ENTRY)                         # the hub has not set it yet
        src.pending = lambda key: [item('question', 'EX-Q1', NOW), item('todo', 'EX-T1', NOW)]
        self.assertEqual([i['id'] for i in job.run.pending('kit', ENTRY)], ['EX-Q1'])



class OwnerSwitch(JobBase):
    """The owner's coordinator switch (the hub's settings/ documents, `self.docs`) over OwnerJob's
    job (its own tests not run again here)."""

    def setUp(self):
        self.docs, self.items, self.pend_reads, self.offer, self.reads = {}, [], [], set(), []
        self.created = NOW - 3600
        super().setUp()

    procs, backlog, pending = OwnerJob.procs, OwnerJob.backlog, OwnerJob.pending
    stop, held_run, down = OwnerJob.stop, OwnerJob.held_run, OwnerJob.down

    def new_job(self):
        return C.RestartJob(self.settings, procs=self.procs, child=self.child, clock=lambda: self.now,
                            kit=self.tmp, uptime=lambda: self.uptime, detached=self.detached,
                            backlog=self.backlog, hub=C.HubReads(self.pending, lambda: self.docs))

    def switch(self, value, version=1):
        self.docs = {'coordinator-kit': {'setting': 'coordinator', 'key': 'kit', 'value': value,
                                         'version': version}}

    def test_switched_off_and_down_is_never_started(self):
        self.switch('off')
        self.down(4)
        self.assertEqual(self.calls, [])

    def test_switched_on_from_off_starts_on_the_first_run_after_a_deliberate_stop(self):
        self.held_run()
        self.sessions['kit']['autostart'] = False
        self.write('sessions.json', self.sessions)
        self.down(3)                                    # off: never counted down
        self.assertEqual(self.calls, [])
        self.switch('on')
        self.now += 300
        self.run_job()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.ctx.events, [('restarted-unchecked', 'kit:a1')])

    def test_a_switch_a_new_job_already_saw_waits_the_down_runs(self):
        self.switch('on')
        self.held_run()                                 # toggle_seen kept while it ran
        self.job = self.new_job()
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls, [])
        self.now += 300
        self.run_job()
        self.assertEqual(len(self.calls), 1)

    def test_a_switch_whose_key_differs_from_its_id_still_lets_the_run_restart(self):
        self.docs = {'coordinator-other': {'setting': 'coordinator', 'key': 'kit', 'value': 'on',
                                           'version': 4}}      # synced in by hand: id and key differ
        self.down(2)
        self.assertEqual(len(self.calls), 1)               # the run did not fail on the lookup

    def test_switched_on_after_a_deliberate_stop_reads_no_wake(self):
        self.held_run()
        self.down(2)                                    # held: the wake baseline is taken
        held = self.records()['kit']['held']
        reads, pend = list(self.reads), list(self.pend_reads)
        self.switch('on')
        self.now += 300
        self.run_job()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((self.reads, self.pend_reads), (reads, pend))
        self.assertEqual(self.records()['kit']['held'], held)

    def test_switched_on_under_a_repo_fill_hold_keeps_the_wake_rule(self):
        self.write('fill-hold.json', {'repos': {'kit': {'reason': 'pm', 'set_at': NOW - 10}}})
        self.held_run()
        self.switch('on')
        note = self.down(2).note
        self.assertEqual(self.calls, [])
        self.assertIn('kit: stopped on purpose', note)

    def test_switched_on_with_an_unreadable_fill_hold_keeps_the_wake_rule_and_says_so(self):
        with open(os.path.join(self.state, 'fill-hold.json'), 'w', encoding='utf-8') as f:
            f.write('{not json')
        self.held_run()
        self.switch('on')
        note = self.down(2).note
        self.assertEqual(self.calls, [])
        self.assertIn('kit: owner on, fill-hold.json unreadable: wake rule kept', note)


class ChildFlags(unittest.TestCase):
    """The real run_child and spawn_detached, subprocess stubbed: POSIX Popen refuses any
    creationflags but 0, so Linux must pass 0 (and a new session for the detached child)."""

    def _calls(self, name):
        with mock.patch('kitlib.platform.NAME', name), \
                mock.patch('subprocess.run') as run, mock.patch('subprocess.Popen') as popen:
            run.return_value = mock.Mock(returncode=0, stdout=b'ok\n', stderr=b'')
            self.assertEqual(C.run_child(['x'], '.'), (0, ['ok']))
            C.spawn_detached(['x'], '.')
        return run.call_args.kwargs, popen.call_args.kwargs

    def test_linux_passes_no_creationflags_and_detaches_into_a_new_session(self):
        run_kw, popen_kw = self._calls('linux')
        self.assertEqual(run_kw['creationflags'], 0)
        self.assertEqual(popen_kw['creationflags'], 0)
        self.assertIs(popen_kw['start_new_session'], True)

    def test_windows_keeps_create_no_window_and_no_new_session(self):
        run_kw, popen_kw = self._calls('windows')
        self.assertEqual(run_kw['creationflags'], 0x08000000)
        self.assertEqual(popen_kw['creationflags'], 0x08000000)
        self.assertIs(popen_kw.get('start_new_session', False), False)


STATE_NOTE = r'C:\notes\kit-state.md'


def ready_rec(kind, n, at, key='kit'):
    """A hand-off record as the hub's newest_handoffs gives it."""
    return {'id': 'C-%03d' % n, 'from': key, 'kind': kind, 'state_path': STATE_NOTE, 'at': iso(at)}


class ReadyJob(JobBase):
    """Ready records (docs/launcher.md "Hub restart"): the hub's newest hand-off records
    `self.newest` ({key: record}; `self.reread`, when set, runs on every read after the first),
    the transcript writes `self.wrote` ({name: epoch}) and the processes' pid and creation time
    `self.born` ({name: (pid, epoch)}), over WakeJob's backlog and stop (its tests not run again).
    The hub reads are a namespace of HubReads' fields, so each test is red on an assertion at the base."""

    OLD, NEW = 'kit-coord-a1', 'kit-coord-a1-r2'
    backlog, stop = WakeJob.backlog, WakeJob.stop

    def setUp(self):
        self.offer, self.reads = set(), []
        self.newest, self.wrote, self.docs, self.reread, self.reads_newest = {}, {}, {}, None, 0
        self.born = {self.OLD: (10, NOW - 3600)}
        self.finder = lambda: self.wrote.get
        self.box = Ctx()                    # every run's events
        super().setUp()
        self.live = [self.OLD]

    def new_job(self):
        return C.RestartJob(self.settings, procs=self.procs, child=self.child, clock=lambda: self.now,
                            kit=self.tmp, uptime=lambda: self.uptime, detached=self.detached,
                            backlog=self.backlog, hub=types.SimpleNamespace(
                                pending=None, settings=lambda: self.docs, handoffs=self.handoffs, finder=self.finder,
                                deliver=None))      # no memory recycle (MemoryJob's)

    def procs(self):
        return [dict(proc(n), ProcessId=self.born[n][0], Created=iso(self.born[n][1])) for n in self.live]

    def handoffs(self):
        self.reads_newest += 1
        if self.reads_newest > 1 and self.reread:
            self.reread()
        return {k: dict(v) for k, v in self.newest.items()}

    def asked(self, kind='restart', n=5, at_ago=600, wrote_after=10):
        self.newest['kit'] = ready_rec(kind, n, self.now - at_ago)
        self.wrote[self.OLD] = self.now - at_ago + wrote_after

    def ready(self):
        return self.records().get('kit', {}).get('ready')

    def mark(self):
        """The ready record, which must be there."""
        ready = self.ready()
        self.assertIsNotNone(ready, 'no ready record')
        return ready

    def argv(self, i):
        """The i-th child's launch.py arguments, which must have run."""
        self.assertGreater(len(self.calls), i, 'child %d never ran' % i)
        return self.calls[i][2:]

    def go(self, runs=1):
        for i in range(runs):
            if i:
                self.now += 300
            note = self.run_job(self.box)
        return getattr(note, 'note', note)          # a run that acted on nothing is a Skip

    def recycled(self, moved=True):
        """A restart record taken and its successor up, sessions.json moved when `moved`."""
        self.asked()
        self.go()
        if moved:
            self.sessions['kit']['name'] = self.NEW
            self.write('sessions.json', self.sessions)
        self.born[self.NEW] = (11, self.now + 20)
        self.live = [self.OLD, self.NEW]
        self.now += 300

    def test_a_restart_record_recycles_then_stops_the_old_once_its_successor_checked_in(self):
        seen = []

        def child(argv, cwd):
            seen.append(self.mark()['c'])
            return self.child(argv, cwd)
        self.job.child = child
        self.recycled()
        self.assertEqual(self.argv(0), ['handoff', '--session', 'kit', '--recycle', '--state', STATE_NOTE])
        self.assertEqual(seen, [5], 'taken before the child')
        self.assertNotIn('starts', self.records()['kit'], 'a recycle is no crash start')
        self.go()
        self.assertEqual(len(self.calls), 1, 'waiting for its check-in')
        self.newest['kit'] = ready_rec('checkin', 6, self.now)
        self.now += 300
        self.go()
        self.assertEqual(self.argv(1), ['stop', '--name', self.OLD, '--successor', self.NEW, '--pid', '10'])
        self.live = [self.NEW]
        self.now += 300
        self.go(2)
        self.assertEqual(len(self.calls), 2, 'a record is taken once')
        self.assertNotIn('kind', self.mark())
        self.assertEqual(self.box.events, [])

    def test_a_stop_record_stops_it_with_no_successor_and_a_new_record_wakes_it(self):
        self.asked('stop')
        self.go()
        self.assertEqual(self.argv(0), ['stop', '--name', self.OLD, '--pid', '10'])
        self.stop(after=0)                  # launch.py stop's line: no successor
        self.live = []
        self.now += 300
        self.go(3)
        self.assertEqual(len(self.calls), 1, 'held as a deliberate stop')
        self.assertNotIn('kind', self.mark())
        self.offer = {'EX-B'}
        self.now += 300
        self.go()
        self.assertEqual(self.argv(1)[:5], ['start', '--session', 'kit', '--account', '1'])
        self.assertIn('--prompt', self.argv(1))

    def test_an_open_crossing_holds_the_record(self):
        self.write('usage-crossover.json', {'crossings': {'kit': {'phase': 'asked', 'phase_at': NOW - 600}}})
        self.asked()
        self.assertIn("kit: ready to restart (C-005): the usage crossover has a crossing open", self.go())
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.ready())
        self.write('usage-crossover.json', {'crossings': {'kit': {'phase': 'asked', 'phase_at': NOW - 3 * 3600}}})
        self.assertIn("kit: ready to restart (C-005): the usage crossover has a crossing open", self.go())  # past the 2 h claim
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.ready())

    def test_a_record_older_than_the_session_is_taken_and_ignored(self):
        self.asked(at_ago=7200)
        self.go(2)
        self.assertEqual((self.calls, self.box.events), ([], []))
        self.assertEqual(self.mark()['c'], 5)

    def test_a_record_waits_for_a_quiet_transcript(self):
        self.asked(at_ago=40)               # written 30 s ago, 10 s after its record
        self.assertIn('not quiet yet', self.go())
        self.assertEqual(self.calls, [])
        self.now += 300
        self.go()
        self.assertEqual(len(self.calls), 1)

    def test_a_record_the_session_wrote_after_is_stale_and_a_restart_says_gave_up_once(self):
        self.asked(at_ago=1200, wrote_after=600)
        self.go(2)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.mark()['c'], 5)
        self.assertEqual(self.box.events, [('gave-up', 'kit:a1')])
        self.asked('stop', 6, at_ago=1200, wrote_after=600)
        self.go(2)
        self.assertEqual((self.calls, len(self.box.events)), ([], 1), 'a stale stop is only a note')
        self.assertEqual(self.mark()['c'], 6)

    def test_a_stop_record_of_a_key_the_owner_switched_on_leaves_it_running(self):
        self.docs = {'coordinator-kit': {'setting': 'coordinator', 'key': 'kit', 'value': 'on', 'version': 1}}
        self.asked('stop')
        self.assertIn('kit: ready to stop, owner on: left running', self.go())
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.ready())

    def test_a_newer_record_or_a_crossing_seen_just_before_the_claim_takes_nothing(self):
        crossing = {'crossings': {'kit': {'phase': 'asked', 'phase_at': NOW}}}
        for reread in (lambda: self.newest.update(kit=ready_rec('restart', 6, self.now - 30)),
                       lambda: self.write('usage-crossover.json', crossing)):
            self.reads_newest, self.reread = 0, reread
            self.asked()
            self.assertIn('kit: changed before it was taken', self.go())
            self.assertEqual(self.calls, [])
            self.assertIsNone(self.ready())

    def test_nothing_is_taken_while_the_hub_closes(self):
        self.asked()
        self.box.stop.set()
        self.assertIn('the hub is closing', self.go())
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.ready())

    def test_a_checkin_hidden_by_a_newer_record_still_stops_the_old(self):
        self.recycled()
        self.newest['kit'] = ready_rec('restart', 7, self.now - 60)
        self.go()
        self.assertEqual(self.argv(1)[:3], ['stop', '--name', self.OLD])

    def test_a_reused_pid_is_never_stopped(self):
        self.recycled()
        self.born[self.OLD] = (10, self.now - 100)
        self.newest['kit'] = ready_rec('checkin', 6, self.now - 60)
        self.go()
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn('kind', self.mark())

    def test_a_successor_up_with_sessions_json_not_moved_is_moved(self):
        self.recycled(moved=False)
        self.assertIn('kit: sessions.json moved to %s' % self.NEW, self.go())
        with open(os.path.join(self.state, 'sessions.json'), encoding='utf-8') as f:
            self.assertEqual(json.load(f)['kit']['name'], self.NEW)

    def test_no_checkin_in_the_crossovers_wait_says_gave_up_once_and_stops_nothing(self):
        self.recycled()
        self.go(5)                          # 25 min after the start: still waiting
        self.assertEqual(self.box.events, [])
        self.now += 300
        self.go(3)
        self.assertEqual(self.box.events, [('gave-up', 'kit:a1')])
        self.assertEqual(len(self.calls), 1)

    def test_a_host_with_no_transcript_reader_holds(self):
        self.finder = None
        self.job = self.new_job()
        self.asked()
        self.assertIn('no transcript reader', self.go())
        self.assertEqual(self.calls, [])

    def test_a_failed_recycle_is_a_failure_not_retried_and_says_gave_up_once(self):
        self.code = 1
        self.asked()
        with self.assertRaises(C.StartFailed):
            self.go()
        self.assertEqual(self.mark()['kind'], 'restart')
        self.code = 0
        self.now += 300
        self.go(3)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.box.events, [('gave-up', 'kit:a1')])
        self.assertNotIn('kind', self.mark())

    def test_the_seventh_recycle_in_a_day_is_not_acted_on(self):
        self.write(C.STATE_FILE, {'kit': {'ready': {'c': 4, 'recycles': [NOW - 3600 * i for i in range(1, 7)]}}})
        self.asked()
        self.go(2)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.box.events, [('gave-up', 'kit:a1')])
        self.assertEqual(self.mark()['c'], 5)

    def test_the_steps_that_end_a_taken_record_or_leave_it_untaken(self):
        taken = lambda kind, **more: dict({'c': 5, 'kind': kind, 'old': self.OLD, 'pid': 10, 'at': iso(self.now - 600),
                                           'created': iso(self.born[self.OLD][1]), 'account': '1'}, **more)
        tries, out = len(C.BACKOFF_S), lambda ready: {'kit': {'ready': ready}}
        cases = (                 # (name, the kept ready record, gave-up said, a note, whether it stays taken)
            ('a stop waits out the backoff of its refused try', taken('stop', stop_tries=1, stop_retry_at=NOW + 100),
             False, 'backoff after a refused stop', True),
            ('a stop refused STOP_TRIES times is given up', taken('stop', stop_tries=tries, stop_retry_at=NOW - 1),
             True, 'refused %d times' % tries, False),
            ('no successor in the crossovers wait leaves the old session', taken(
                'restart', new=self.NEW, start_at=NOW - 400), True, 'no successor %s in 300 s' % self.NEW, False),
            ('a stop whose old session is gone clears', taken('stop'), False, 'stopped', False))
        for name, ready, gave_up, note, stays in cases:
            with self.subTest(name):
                self.calls, self.box.events = [], []
                if name.endswith('gone clears'):
                    self.born[self.OLD] = (99, self.born[self.OLD][1])      # its pid is another process now
                self.write(C.STATE_FILE, out(ready))
                self.assertIn(note, self.go())
                self.assertEqual(self.calls, [])
                self.assertEqual(self.box.events, [('gave-up', 'kit:a1')] if gave_up else [])
                self.assertEqual('kind' in self.mark(), stays)
        with self.subTest('a restart is held while autostart is off'):
            self.born[self.OLD] = (10, self.born[self.OLD][1])
            self.write(C.STATE_FILE, {})
            self.calls, self.box.events = [], []
            self.sessions['kit']['autostart'] = False
            self.write('sessions.json', self.sessions)
            self.asked()
            self.assertIn('autostart off', self.go())
            self.assertEqual(self.calls, [])
            self.assertIsNone(self.ready())



MB = 1 << 20


def kid(pid, created, parent=10):
    """A process in a session's tree: not a session (no session image), under `parent`."""
    return {'Name': 'bash.exe', 'ProcessId': pid, 'ParentProcessId': parent, 'Created': iso(created),
            'CommandLine': 'bash -c make'}


class MemoryJob(JobBase):
    """The memory recycle (docs/launcher.md "Hub restart", Memory recycle) over ReadyJob's hub reads
    with a deliver: the messages sent `self.sent` [(name, text)], the extra rows of the session's
    tree `self.kids`, private memory `self.mem` ({pid: MB}; a pid absent is unread) and the verdict
    queue's answer `self.queue` (queued_landing's). ReadyJob's tests are not run again."""

    OLD, NEW = ReadyJob.OLD, ReadyJob.NEW
    backlog, stop = WakeJob.backlog, WakeJob.stop
    handoffs, asked, ready, argv, go = ReadyJob.handoffs, ReadyJob.asked, ReadyJob.ready, ReadyJob.argv, ReadyJob.go

    def setUp(self):
        self.offer, self.reads = set(), []
        self.newest, self.docs, self.reread, self.reads_newest = {}, {}, None, 0
        self.born = {self.OLD: (10, NOW - 3600)}
        self.wrote = {self.OLD: NOW - 2 * M.IDLE_S}
        self.finder = lambda: self.wrote.get
        self.sent, self.kids, self.mem, self.queue, self.queried = [], [], {10: 1500}, None, []
        self.box = Ctx()
        super().setUp()
        self.live = [self.OLD]
        for target, name, value in (
                (M.platform, 'private_bytes', lambda pid: None if pid not in self.mem else self.mem[pid] * MB),
                (M, 'queued_landing', self.queued)):
            p = mock.patch.object(target, name, value, create=target is M.platform)
            p.start()
            self.addCleanup(p.stop)

    def new_job(self):
        return C.RestartJob(self.settings, procs=self.procs, child=self.child, clock=lambda: self.now,
                            kit=self.tmp, uptime=lambda: self.uptime, detached=self.detached,
                            backlog=self.backlog, hub=types.SimpleNamespace(
                                pending=None, settings=lambda: self.docs, handoffs=self.handoffs,
                                finder=self.finder, deliver=self.deliver))

    def procs(self):
        return ReadyJob.procs(self) + [dict(k) for k in self.kids]

    def deliver(self, name, text):
        self.sent.append((name, text))
        return True

    def queued(self, settings, entry, name):
        self.queried.append(name)
        return self.queue

    def memory(self):
        """The memory mark kept in coord-restart.json, None when there is none."""
        try:
            return self.records().get('kit', {}).get('memory')
        except FileNotFoundError:
            return None

    def test_an_idle_coordinator_over_the_limit_is_asked_and_asked_again_only_after_a_write_and_quiet(self):
        self.assertIn('kit: memory 1500 MB over 1024 MB, idle: asked to restart', self.go())
        self.assertEqual([n for n, _t in self.sent], [self.OLD])
        text = self.sent[0][1]
        for part in ('1500 MB', '1024 MB', 'session-handoff', '--from kit', 'Otherwise post nothing'):
            self.assertIn(part, text)
        self.assertEqual(self.memory(), {'pid': 10, 'created': iso(NOW - 3600), 'asked_at': NOW, 'mb': 1500})
        self.assertEqual(self.queried, [self.OLD])
        self.assertIn('asked already, no write since', self.go(2))
        self.assertEqual(len(self.sent), 1, 'declined: no second ask without a write')
        self.wrote[self.OLD] = self.now
        self.now += 300
        self.assertIn('busy (transcript)', self.go())
        self.now += M.IDLE_S
        self.go()
        self.assertEqual(len(self.sent), 2, 'a write, then IDLE_S of quiet, asks again')
        self.assertEqual(self.memory()['asked_at'], self.now)

    def test_a_failed_delivery_keeps_the_mark_and_waits_for_the_next_write(self):
        def not_written(name, text):
            self.sent.append((name, text))
            return False
        self.deliver = not_written
        self.job = self.new_job()
        self.assertIn('idle: ask not delivered', self.go())
        self.assertEqual(self.memory()['asked_at'], NOW)
        self.assertIn('asked already, no write since', self.go(3))
        self.assertEqual(len(self.sent), 1)

    def test_the_tree_counts_its_children_but_not_an_older_process_under_its_pid(self):
        self.mem = {10: 600, 20: 300, 21: 200, 22: 5000}
        self.kids = [kid(20, NOW - 3598), kid(21, NOW - 3590, parent=20), kid(22, NOW - 7200)]
        self.assertIn('kit: memory 1100 MB over 1024 MB, idle: asked to restart', self.go())
        del self.mem[21]                        # a child gone between the listing and the read
        self.assertIn('kit: memory 900 MB under 1024 MB', self.go())

    def test_a_busy_coordinator_is_noted_and_not_asked(self):
        cases = (('its transcript was written lately', lambda: self.wrote.update({self.OLD: self.now - 60}),
                  'busy (transcript)'),
                 ('it has no transcript', lambda: self.wrote.clear(), 'busy (transcript)'),
                 ('a work process runs', lambda: self.kids.append(kid(20, self.now - 120)), 'busy (work process)'),
                 ('a verdict of its own waits to land', lambda: setattr(self, 'queue', 'queued landing'),
                  'busy (queued landing)'),
                 ('its queue cannot be read', lambda: setattr(self, 'queue', 'queue unread'), 'busy (queue unread)'))
        for name, make_busy, note in cases:
            with self.subTest(name):
                self.wrote, self.kids, self.queue = {self.OLD: self.now - 2 * M.IDLE_S}, [], None
                make_busy()
                self.assertIn('kit: memory 1500 MB over 1024 MB, %s' % note, self.go())
                self.assertEqual((self.sent, self.memory()), ([], None))

    def test_under_the_limit_or_unread_is_only_noted_and_the_limit_is_the_setting(self):
        self.mem = {10: 1000}
        self.assertIn('kit: memory 1000 MB under 1024 MB', self.go())
        self.mem = {20: 5000}
        self.assertIn('kit: memory not read', self.go())
        self.assertEqual(self.sent, [])
        self.mem = {10: 1000}
        self.settings.memory_recycle_mb = 900
        self.assertIn('kit: memory 1000 MB over 900 MB, idle: asked to restart', self.go())

    def test_what_another_path_holds_is_neither_asked_nor_noted(self):
        def two_sessions():
            self.born['kit-coord-a2'] = (12, NOW - 60)
            self.live = [self.OLD, 'kit-coord-a2']

        def autostart_off():
            self.sessions['kit']['autostart'] = False
            self.write('sessions.json', self.sessions)
        cases = (
            ('a crossing is open', lambda: self.write(
                'usage-crossover.json', {'crossings': {'kit': {'phase': 'asked', 'phase_at': self.now - 600}}})),
            ('the recycle cap is full', lambda: self.write(C.STATE_FILE, {'kit': {'ready': {
                'c': 4, 'recycles': [self.now - 3600 * i for i in range(1, C.RECYCLE_CAP + 1)]}}})),
            ('autostart is off', autostart_off),
            ('two sessions of the stem run', two_sessions),
            ('a ready record is taken', lambda: self.write(C.STATE_FILE, {'kit': {'ready': {
                'c': 5, 'kind': 'restart', 'old': self.OLD, 'pid': 10, 'at': iso(self.now - 600),
                'created': iso(NOW - 3600), 'account': '1', 'new': self.NEW, 'start_at': self.now - 100}}})),
            ('a restart record newer than the session is not judged yet', lambda: self.asked(at_ago=40)),
            ('a handoff record is newer than the session', lambda: self.newest.update(
                kit=ready_rec('handoff', 5, self.now - 600))))
        passes = (('nothing holds it', lambda: None),
                  ('a handoff record is older than the session', lambda: self.newest.update(
                      kit=ready_rec('handoff', 5, NOW - 7200))))
        for name, hold in cases + passes:
            with self.subTest(name):
                self.write('usage-crossover.json', {'crossings': {}})
                self.write(C.STATE_FILE, {})
                self.sessions['kit'] = dict(ENTRY)
                self.write('sessions.json', self.sessions)
                self.live, self.newest, self.sent = [self.OLD], {}, []
                self.wrote = {self.OLD: self.now - 2 * M.IDLE_S}
                hold()
                note = self.go()
                if (name, hold) in passes:
                    self.assertIn('kit: memory 1500 MB over 1024 MB, idle: asked to restart', note)
                    continue
                self.assertNotIn('memory', note)
                self.assertEqual(self.sent, [])

    def test_an_entry_that_is_no_coordinator_is_never_read(self):
        reads = []
        self.born['plain-a1'] = (13, NOW - 3600)        # sessions.json's plain entry, running
        for name, entry in (('no agent', dict(ENTRY, agent=False)), ('no stem', {k: v for k, v in ENTRY.items() if k != 'stem'})):
            with self.subTest(name):
                self.born[self.OLD] = (10, NOW - 3600)
                self.sessions['kit'] = entry
                self.write('sessions.json', self.sessions)
                self.live = [self.OLD, 'plain-a1']
                with mock.patch.object(M, 'tree_mb', lambda tree: reads.append(tree) or 5000):
                    note = self.go()
                self.assertNotIn('memory', note)
                self.assertEqual((reads, self.sent), ([], []))

    def test_a_restart_record_after_the_hubs_ask_waits_while_a_work_process_runs(self):
        self.write(C.STATE_FILE, {'kit': {'memory': {'pid': 10, 'created': iso(NOW - 3600), 'asked_at': NOW - 1200,
                                                     'mb': 1500}}})
        self.asked()                            # posted 600 s ago, after the ask
        self.kids = [kid(20, self.now - 120)]
        self.assertIn('kit: a work process runs in the session the hub asked: decided on the next run', self.go())
        self.assertEqual((self.calls, self.ready()), ([], None))
        self.kids = []
        self.now += 300
        self.go()
        self.assertEqual(self.argv(0), ['handoff', '--session', 'kit', '--recycle', '--state', STATE_NOTE])

    def test_a_restart_record_the_hub_did_not_ask_for_is_taken_with_a_work_process_running(self):
        self.write(C.STATE_FILE, {'kit': {'memory': {'pid': 10, 'created': iso(NOW - 3600), 'asked_at': NOW - 300,
                                                     'mb': 1500}}})
        self.asked()                            # posted 600 s ago, before the ask
        self.kids = [kid(20, self.now - 120)]
        self.go()
        self.assertEqual(self.argv(0), ['handoff', '--session', 'kit', '--recycle', '--state', STATE_NOTE])


class MemoryParts(unittest.TestCase):
    """kitlib.hubjobs._memory_recycle's reads."""

    def test_queued_landing_reads_the_queue_of_the_entrys_repo(self):
        s = types.SimpleNamespace(repos={'kit': 'top'})
        with mock.patch('kitlib.git.repo.common_dir', return_value=('common', None)), \
                mock.patch('kitlib.coordstate.render.main_as_fetched', return_value=('main', None)), \
                mock.patch('kitlib.coordstate.render.queued_for') as queued:
            for got, want in ((([{'id': 1}], None), 'queued landing'), (([], None), None),
                              ((None, 'unreadable'), 'queue unread')):
                queued.return_value = got
                self.assertEqual(M.queued_landing(s, ENTRY, 'kit-coord-a1'), want, got)
            queued.assert_called_with('common', 'kit-coord-a1', 'main')
        self.assertEqual(M.queued_landing(types.SimpleNamespace(repos={}), ENTRY, 'kit-coord-a1'), 'queue unread')

    def test_hub_asked_is_a_restart_posted_after_the_ask_of_that_process(self):
        live = types.SimpleNamespace(pid=10, created='c')
        mark = {'pid': 10, 'created': 'c', 'asked_at': NOW}
        rec = lambda kind, at: {'kind': kind, 'at': iso(at)}
        self.assertTrue(M.hub_asked(mark, live, rec('restart', NOW + 1)))
        for m, r in ((mark, rec('restart', NOW - 1)), (mark, rec('stop', NOW + 1)), (mark, None),
                     (dict(mark, created='other'), rec('restart', NOW + 1)), (None, rec('restart', NOW + 1))):
            self.assertFalse(M.hub_asked(m, live, r), (m, r))


class OwnerStart(JobBase):
    """Owner starts (POST coordinators/start): queued on the job, run as the run's one start, and
    its record written only when the child exits 0."""

    HELD = {'kind': 'pace', 'at': NOW - 600}

    def setUp(self):
        super().setUp()
        self.live = ['kit-coord-a1']
        self.write(C.STATE_FILE, {'kit': {'started_at': NOW - 9000, 'starts': [NOW - 9000],
                                          'held': self.HELD}})

    def argv(self, key, account):
        return C.start_argv(self.tmp, key, account)

    def test_a_queued_start_runs_launch_start_and_records_the_new_session(self):
        self.job.request('kit', '2')
        self.assertEqual(self.job.asked_view()['queued'], ['kit'])
        note = self.run_job()
        self.assertEqual(self.calls, [self.argv('kit', '2')])
        self.assertIn('kit: started by the owner on account 2', note)
        rec = self.records()['kit']
        self.assertEqual(rec['started_at'], NOW)
        self.assertNotIn('held', rec)
        self.assertEqual(rec['starts'], [NOW - 9000], 'an owner start is not paced')
        view = self.job.asked_view()
        self.assertEqual(view['queued'], [])
        self.assertEqual(view['last']['kit'], {'account': '2', 'at': NOW, 'code': 0, 'lines': ['said']})

    def test_a_refused_start_leaves_the_record_alone(self):
        self.code = 1                           # launch.py refuses: the account is not signed in
        self.live = []                          # down: no sighting rewrites the record either
        self.job.request('kit', '2')
        note = self.run_job()
        self.assertEqual(self.calls, [self.argv('kit', '2')])
        self.assertIn("kit: the owner's start on account 2 failed (exit 1): said", note)
        self.assertEqual(self.records()['kit'], {'started_at': NOW - 9000, 'starts': [NOW - 9000],
                                                 'held': self.HELD})
        self.assertEqual(self.job.asked_view()['last']['kit']['code'], 1)
        self.assertEqual(self.job._fails, 0, "a refused start is not the job's failure")

    def test_a_start_that_cannot_run_is_said_and_writes_nothing(self):
        self.code = OSError('no python')
        self.job.request('kit', 'auto')
        self.assertIn("kit: the owner's start on account auto failed (exit None)", self.run_job())
        self.assertEqual(self.records()['kit']['started_at'], NOW - 9000)

    def test_an_owner_start_is_the_runs_one_start(self):
        self.sessions['other'] = dict(ENTRY, name='other-a1', stem='other')
        self.write('sessions.json', self.sessions)
        self.live = ['kit-coord-a1']
        self.run_job()                          # other down once
        self.job._down['other'] = C.DOWN_RUNS
        self.job.request('kit', '1')
        self.now += 300
        note = self.run_job()
        self.assertEqual(self.calls, [self.argv('kit', '1')])
        self.assertIn('other: down; decided on the next run (one start per run)', note)

    def test_the_owners_key_down_is_started_once_and_not_counted(self):
        self.live = []
        self.job.request('kit', '2')
        self.run_job()
        self.assertEqual(self.calls, [self.argv('kit', '2')])
        self.assertNotIn('kit', self.job._down)

    def test_a_start_asked_while_a_run_goes_is_run_before_it_ends(self):
        listed = []

        def procs():
            if not listed:
                self.job.request('kit', '1')    # the owner clicks while the run lists processes
            listed.append(1)
            return [proc('kit-coord-a1')]
        self.job.procs = procs
        self.write(C.STATE_FILE, {})
        note = self.run_job()
        self.assertEqual(self.calls, [self.argv('kit', '1')])
        self.assertIn('kit: started by the owner on account 1', note)
        self.assertNotIsInstance(note, jobs.Skip)

    def test_make_publishes_the_start_hook_which_queues_and_kicks_the_job(self):
        ran = threading.Event()

        class S(object):
            home = self.tmp
            run_job = staticmethod(lambda name: ran.set())
        src = S()
        with mock.patch.object(lsettings, 'load', lambda home=None: self.settings):
            C.make(src)
        src.coord_start('kit', '2')
        self.assertTrue(ran.wait(5))
        self.assertEqual(src.coord_starts()['queued'], ['kit'])

    def test_an_extra_is_left_down_as_started_by_its_coordinator(self):
        sessions = {'trainer': dict(ENTRY, name='trainer-a1', stem='trainer', by='kit')}
        self.assertEqual(C.not_running(sessions, set()), [('trainer', 'started by kit')])


if __name__ == '__main__':
    unittest.main()
