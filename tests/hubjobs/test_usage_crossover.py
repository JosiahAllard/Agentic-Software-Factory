"""kitlib.hubjobs.usage_crossover: the decision, the target, and the job's states around them."""
import datetime
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from hosts.claude.adapter import claude_host as H
from kitlib.hubjobs import _crossover_decide as D
from kitlib.hubjobs import coord_restart as C
from kitlib.hubjobs import usage_crossover as U
from kitlib.hubsite import jobs, push
from kitlib.hubclient.push import PM_KEY
from kitlib.launcher import settings as lsettings
from kitlib.launcher import start as lstart
from kitlib.launcher import unlisted as UL
from kitlib.launcher import window
from kitlib.launcher.settings import LaunchError
from tests import inproc
from tests.launcher import fakes

NOW = 1_800_000_000.0
DAY = 86400
ENTRY = {'repo': 'kit', 'agent': True, 'stem': 'kit-coord', 'state': 'x.md', 'account': 1,
         'name': 'kit-coord-a1'}
MOVED = dict(ENTRY, account=2, name='kit-coord-a2')
CREATED = '2027-01-01T00:00:00'
OLD = D.Live('kit-coord-a1', 11, CREATED)
NEW = D.Live('kit-coord-a2', 22, CREATED)
STALL = ('1', NOW + 2 * DAY)


def iso(ts):
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).isoformat()


def reading(week=20, five=10, week_in=2 * DAY, five_in=3600, age=60):
    return {'updated_at': iso(NOW - age),
            'five_hour': {'used_percentage': five, 'resets_at': iso(NOW + five_in)},
            'seven_day': {'used_percentage': week, 'resets_at': iso(NOW + week_in)}}


def on(*args, **kwargs):
    return C.AccountState(True, reading(*args, **kwargs))


HOT = on(99)
ACCOUNTS = {'1': HOT, '2': on(20)}


def crossing(phase, **fields):
    c = {'phase': phase, 'phase_at': NOW - 60, 'asked_at': NOW - 120, 'account': '1',
         'target': '2', 'old_name': OLD.name, 'old_pid': OLD.pid, 'old_created': OLD.created,
         'entry_name': OLD.name, 'high_c': 5, 'delivered': True}
    if phase in (D.STARTING, D.STARTED, D.STOPPING):
        c['new_name'] = NEW.name
    c.update(fields)
    return c


def decide(entry=ENTRY, cross=None, live=(OLD,), stall=None, quiet=None, accounts=ACCOUNTS,
           newest=None, starts=None, running=None, landed=None, mode='normal', now=NOW,
           note_at=None, cleared=None, asks=None, quiet_new=None, **weeks):
    return D.decide('kit', entry, cross, list(live), stall, quiet, accounts, newest, starts or {},
                    {'1': 1} if running is None else running, landed or {}, mode, now,
                    note_at=note_at, cleared=cleared, asks=asks, quiet_new=quiet_new, **weeks)


def ending(week=20, left=6 * 3600, **kwargs):
    """A signed-in account whose login ends `left` seconds on."""
    return C.AccountState(True, reading(week, **kwargs), NOW + left)


def signed_out(why='login ended', week=20):
    return C.AccountState(False, reading(week), None, why)


def record(number, kind):
    return {'id': 'C-%03d' % number, 'kind': kind, 'state_path': 'Z:/note-%d.md' % number}


class Trigger(unittest.TestCase):
    def test_a_fresh_reading_at_99_of_the_week_asks_for_a_checkpoint(self):
        d = decide()
        self.assertEqual((d.action, d.target, d.word, d.detail), (D.ASK, '2', 'crossing', 'kit:a2'))

    def test_98_of_the_week_does_nothing(self):
        self.assertEqual(decide(accounts={'1': on(98), '2': on(20)}).action, D.HOLD)

    def test_the_five_hour_window_is_ignored(self):
        self.assertEqual(decide(accounts={'1': on(20, five=100), '2': on(20)}).action, D.HOLD)

    def test_a_stale_reading_at_99_with_no_stall_read_holds(self):
        d = decide(accounts={'1': on(99, age=3660 + 60), '2': on(20)})
        self.assertEqual(d.action, D.HOLD)
        self.assertIn('stale', d.note)

    def test_a_reading_an_hour_old_still_counts_and_a_minute_more_does_not(self):
        self.assertEqual(decide(accounts={'1': on(99, age=3659), '2': on(20)}).action, D.ASK)
        self.assertEqual(decide(accounts={'1': on(99, age=3660), '2': on(20)}).action, D.HOLD)

    def test_a_week_that_reset_counts_as_zero(self):
        d = decide(accounts={'1': on(99, week_in=-U.A.RESET_GRACE_S), '2': on(20)})
        self.assertEqual((d.action, d.note), (D.HOLD, 'under the trigger'))

    def test_a_week_just_past_its_reset_waits_out_the_grace(self):
        d = decide(accounts={'1': on(99, week_in=-U.A.RESET_GRACE_S + 1), '2': on(20)})
        self.assertEqual(d.action, D.HOLD)
        self.assertIn('resets within', d.note)

    def test_a_reading_without_the_week_never_counts(self):
        data = reading(99)
        del data['seven_day']['used_percentage']
        accounts = {'1': C.AccountState(True, data), '2': on(20)}
        self.assertEqual(decide(accounts=accounts).action, D.HOLD)

    def test_a_reset_within_the_hour_is_waited_for(self):
        d = decide(accounts={'1': on(99, week_in=3599), '2': on(20)})
        self.assertEqual(d.action, D.HOLD)
        self.assertIn('resets within', d.note)
        self.assertEqual(decide(accounts={'1': on(99, week_in=3601), '2': on(20)}).action, D.ASK)

    def test_no_entry_detail_or_process_holds(self):
        self.assertEqual(decide(entry=dict(ENTRY, stem='')).action, D.HOLD)
        self.assertEqual(decide(entry=dict(ENTRY, state='')).action, D.HOLD)
        self.assertEqual(decide(live=()).action, D.HOLD)

    def test_several_processes_of_the_stem_hold(self):
        d = decide(live=(OLD, NEW))
        self.assertEqual(d.action, D.HOLD)
        self.assertIn('several', d.note)

    def test_no_room_holds_and_pushes(self):
        d = decide(accounts={'1': HOT, '2': on(98)})
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'kit'))
        self.assertEqual(d.note, 'no account has room')

    def test_no_room_names_the_accounts_whose_reading_is_unknown_or_stale(self):
        bad = reading(20)
        bad['seven_day']['used_percentage'] = None
        accounts = {'1': HOT, '2': on(98), '3': on(20, age=7200), '4': C.AccountState(True, bad),
                    '5': C.AccountState(True, None)}
        d = decide(accounts=accounts, running={'1': 1, '3': 1})
        self.assertEqual((d.action, d.word, d.detail, d.mark),
                         (D.HOLD, 'no-room', 'kit:unknown:a3.a4.a5', 'no-room:unknown:a3.a4.a5'))
        self.assertEqual(d.note, 'no account has room it can read: account 3 stale, account 4 seven_day '
                                 'unknown, account 5 no usage file')

    def test_the_11_04_case_asks_to_move_to_the_account_whose_week_reset(self):
        # Accounts 1 and 3 fresh at 99; account 2 read 41 h ago at 100%, its week reset since,
        # its five_hour null: before, no-room named it stale. Now it is the target.
        gone = dict(reading(100, week_in=-DAY, age=41 * 3600), five_hour=None)
        accounts = {'1': HOT, '2': C.AccountState(True, gone), '3': on(99)}
        for running in ({'1': 1, '3': 1}, {'1': 1, '2': 1, '3': 1}):
            d = decide(accounts=accounts, running=running)
            self.assertEqual((d.action, d.target, d.word), (D.ASK, '2', 'crossing'), running)
            # never named unknown or stale in a no-room: its detail is the key alone
            self.assertEqual(D.no_room('kit', accounts, {'1', '3'}, running, {}, NOW)[1], 'kit')

    def test_a_cap_on_the_key_or_the_machine_holds_before_the_child(self):
        three = {'kit': [NOW - 60, NOW - 120, NOW - 180]}
        self.assertEqual(decide(starts=three).word, 'cross-failed')
        six = {'a': [NOW - 60] * 3, 'b': [NOW - 60] * 3}
        d = decide(starts=six)
        self.assertEqual((d.action, d.word), (D.HOLD, 'cross-failed'))
        self.assertIn('machine', d.note)

    def test_starts_older_than_the_window_do_not_count(self):
        old = {'kit': [NOW - 2 * DAY] * 3}
        self.assertEqual(decide(starts=old).action, D.ASK)

    def test_notify_only_says_what_it_would_do(self):
        d = decide(mode='notify')
        self.assertEqual((d.action, d.target, d.word), (D.WOULD, '2', 'would-cross'))
        d = decide(mode='notify', stall=STALL, quiet=120, accounts={'1': on(50), '2': on(20)})
        self.assertEqual(d.action, D.WOULD)

    def test_a_crossing_cleared_this_week_on_the_account_is_not_asked_again(self):
        week_reset = NOW + 2 * DAY
        d = decide(cleared={'account': '1', 'reset': week_reset + 30})
        self.assertEqual((d.action, d.word), (D.HOLD, None))
        self.assertIn('cleared', d.note)
        d = decide(cleared={'account': '1', 'reset': week_reset}, mode='full', stall=STALL, quiet=600)
        self.assertEqual((d.action, d.word), (D.HOLD, None))        # full: not stopped, no push
        self.assertEqual(decide(cleared={'account': '1', 'reset': week_reset - 7 * DAY}).action, D.ASK)
        self.assertEqual(decide(cleared={'account': '3', 'reset': week_reset}).action, D.ASK)

    def test_a_cleared_key_that_stalls_on_normal_is_still_pushed_stalled(self):
        d = decide(cleared={'account': '1', 'reset': NOW + 2 * DAY}, stall=STALL, quiet=600)
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'stalled', 'kit'))

    def test_the_early_trigger_asks_a_session_before_99_when_its_burn_rate_reaches_100_inside_the_lead(self):
        warm = {'1': on(97), '2': on(20)}
        fast = decide(accounts=warm, weeks={'1': rising(90, 97, 30)})
        self.assertEqual((fast.action, fast.target, fast.word, fast.detail), (D.ASK, '2', 'crossing', 'kit:a2'))
        self.assertIn('97% of its week, 100% in', fast.note)
        self.assertIn('at its burn rate', fast.note)
        holds = {
            'under 95': decide(accounts={'1': on(94), '2': on(20)}, weeks={'1': rising(80, 94, 30)}),
            'a slow rise': decide(accounts=warm, weeks={'1': rising(96, 97, 30)}),
            'no readings kept': decide(accounts=warm, weeks={}),
            'a stale reading': decide(accounts={'1': on(97, age=2 * 3600), '2': on(20)},
                                      weeks={'1': rising(90, 97, 30)}),
            'another account rising': decide(accounts=warm, weeks={'2': rising(90, 97, 30)}),
        }
        for why, d in holds.items():
            self.assertEqual((d.action, d.word), (D.HOLD, None), why)
        d = decide(accounts=warm, weeks={'1': rising(90, 97, 30)}, mode='notify')
        self.assertEqual((d.action, d.word, d.mark), (D.WOULD, 'would-cross', 'would-cross:2:week'))

    def test_asks_have_a_cap_per_key(self):
        d = decide(asks=[NOW - 60, NOW - 120, NOW - 180])
        self.assertEqual((d.action, d.word, d.mark), (D.HOLD, 'cross-failed', 'ask-cap'))
        self.assertEqual(decide(asks=[NOW - 60, NOW - 120]).action, D.ASK)
        self.assertEqual(decide(asks=[NOW - 2 * DAY] * 3).action, D.ASK)


class Stall(unittest.TestCase):
    QUIET = {'1': on(50), '2': on(20)}

    def test_full_stops_a_stalled_session_first(self):
        d = decide(stall=STALL, quiet=60, accounts=self.QUIET, mode='full')
        self.assertEqual((d.action, d.target, d.word), (D.STOP_STALLED, '2', 'stalled'))

    def test_normal_holds_and_tells_the_pm(self):
        d = decide(stall=STALL, quiet=60, accounts=self.QUIET)
        self.assertEqual((d.action, d.word), (D.HOLD, 'stalled'))

    def test_normal_with_a_fresh_reading_at_99_still_never_asks_a_stalled_session(self):
        d = decide(stall=STALL, quiet=600, accounts=ACCOUNTS)       # account 1 at 99%, fresh
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'stalled', 'kit'))

    def test_activity_under_a_minute_old_is_no_stall(self):
        d = decide(stall=STALL, quiet=59, accounts=self.QUIET, mode='full')
        self.assertEqual(d.action, D.HOLD)
        self.assertIn('active', d.note)

    def test_an_unknown_quiet_time_is_no_stall(self):
        self.assertEqual(decide(stall=STALL, quiet=None, accounts=self.QUIET, mode='full').action,
                         D.HOLD)

    def test_a_stall_read_whose_reset_has_passed_is_no_stall(self):
        d = decide(stall=('1', NOW - 1), quiet=600, accounts=self.QUIET, mode='full')
        self.assertEqual(d.action, D.HOLD)

    def test_a_stall_with_the_reset_near_waits_for_it(self):
        d = decide(stall=('1', NOW + 600), quiet=600, accounts=self.QUIET, mode='full')
        self.assertEqual(d.action, D.HOLD)
        self.assertIn('resets within', d.note)

    def test_a_stall_with_no_room_stops_nothing(self):
        d = decide(stall=STALL, quiet=600, accounts={'1': on(50), '2': on(99)}, mode='full')
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-room'))

    def test_the_stall_reads_account_is_the_sessions_even_when_its_name_says_otherwise(self):
        live = D.Live('kit-coord-a2', 11, CREATED)
        d = decide(entry=dict(ENTRY, name='kit-coord-a2', account=2), live=(live,),
                   stall=('1', NOW + DAY), quiet=600, accounts={'1': on(50), '2': on(50), '3': on(20)},
                   mode='full')
        self.assertEqual((d.action, d.target), (D.STOP_STALLED, '3'))


class Target(unittest.TestCase):
    def pick(self, accounts, current=('1',), running=None, landed=None):
        return D.pick_target(accounts, set(current), running or {}, landed or {}, NOW)

    def test_tier_one_is_the_week_that_resets_first(self):
        accounts = {'2': on(80, week_in=3 * DAY), '3': on(10, week_in=5 * DAY), '4': on(90, week_in=DAY)}
        self.assertEqual(self.pick(accounts)[0], '4')

    def test_tier_two_is_the_lowest_week_under_98(self):
        accounts = {'2': on(97), '3': on(95), '4': on(98)}
        self.assertEqual(self.pick(accounts)[0], '3')

    def test_tier_one_wins_over_a_sooner_tier_two(self):
        accounts = {'2': on(96, week_in=DAY), '3': on(94, week_in=5 * DAY)}
        self.assertEqual(self.pick(accounts)[0], '3')

    def test_the_five_hour_window_is_never_read_in_either_tier(self):
        self.assertEqual(self.pick({'2': on(20, five=100)}), ('2', 'under %d%%, its week resets first' % D.TARGET_LIMIT))
        self.assertEqual(self.pick({'2': on(96, five=100)}), ('2', 'the lowest week under %d%%' % D.TIER2_WEEK))

    def test_98_of_the_week_is_no_target(self):
        self.assertIsNone(self.pick({'2': on(98)}))

    def test_the_current_account_and_a_signed_out_one_are_left_out(self):
        accounts = {'1': on(10), '2': C.AccountState(False, reading(10))}
        self.assertIsNone(self.pick(accounts))

    def test_an_unknown_reading_is_left_out(self):
        self.assertIsNone(self.pick({'2': C.AccountState(True, None)}))

    def test_a_stale_reading_counts_only_with_no_live_session_there(self):
        accounts = {'2': on(20, age=7200)}
        self.assertEqual(self.pick(accounts)[0], '2')
        self.assertIsNone(self.pick(accounts, running={'2': 1}))

    def test_a_fresh_reading_with_no_five_hour_is_a_tier_one_target(self):
        # 2026-11-04: account 2 fresh at week 0%, its file's five_hour null; never a target before
        for absent in (lambda d: d.update(five_hour=None), lambda d: d.pop('five_hour')):
            data = reading(0)
            absent(data)
            self.assertEqual(self.pick({'2': C.AccountState(True, data)}, running={'2': 1}),
                             ('2', 'under %d%%, its week resets first' % D.TARGET_LIMIT))

    def test_a_stale_reading_with_no_five_hour_counts_as_its_week(self):
        data = dict(reading(0, age=7200), five_hour=None)
        self.assertEqual(self.pick({'2': C.AccountState(True, data)})[0], '2')
        self.assertIsNone(self.pick({'2': C.AccountState(True, data)}, running={'2': 1}))
        note, detail, _ = D.no_room('kit', {'2': C.AccountState(True, data)}, {'1'}, {'2': 1}, {}, NOW)
        self.assertEqual((note, detail), ('no account has room it can read: account 2 stale',
                                          'kit:unknown:a2'))

    def test_a_stale_reading_whose_week_reset_passed_is_a_tier_one_target(self):
        # The hub computes the reset: 0% to a week on, even with a live session there
        for age in (7200, 41 * 3600):
            data = dict(reading(100, week_in=-DAY, age=age), five_hour=None)
            for running in ({}, {'2': 1}):
                self.assertEqual(self.pick({'2': C.AccountState(True, data)}, running=running),
                                 ('2', 'under %d%%, its week resets first' % D.TARGET_LIMIT))

    def test_the_week_rolls_on_a_week_at_a_time_for_the_tier_one_order(self):
        rolled = C.AccountState(True, dict(reading(100, week_in=-10 * DAY, age=12 * DAY), five_hour=None))  # resets in 4 days
        self.assertEqual(self.pick({'2': rolled, '3': on(10, week_in=5 * DAY)})[0], '2')
        self.assertEqual(self.pick({'2': rolled, '3': on(10, week_in=3 * DAY)})[0], '3')

    def test_a_stale_reading_at_the_limit_keeps_it_until_its_reset(self):
        data = dict(reading(100, week_in=DAY, age=41 * 3600), five_hour=None)
        self.assertIsNone(self.pick({'2': C.AccountState(True, data)}))
        data = dict(reading(100, week_in=-U.A.RESET_GRACE_S + 1, age=41 * 3600), five_hour=None)
        self.assertIsNone(self.pick({'2': C.AccountState(True, data)}))

    def test_a_week_with_no_reset_time_or_an_unreadable_one_is_unknown(self):
        no_reset = reading(100, week_in=-DAY, age=7200)
        del no_reset['seven_day']['resets_at']
        bad_reset = reading(100, week_in=-DAY, age=7200)
        bad_reset['seven_day']['resets_at'] = 'Fri 11:00'
        for data in (no_reset, bad_reset, dict(reading(0), five_hour=None, seven_day=None)):
            self.assertIsNone(self.pick({'2': C.AccountState(True, data)}))
            note = D.no_room('kit', {'2': C.AccountState(True, data)}, {'1'}, {}, {}, NOW)[0]
            self.assertEqual(note, 'no account has room it can read: account 2 seven_day unknown')

    def test_a_reset_week_still_waits_for_a_reading_after_the_jobs_last_start(self):
        data = dict(reading(100, week_in=-DAY, age=41 * 3600), five_hour=None)
        self.assertIsNone(self.pick({'2': C.AccountState(True, data)}, landed={'2': NOW - 600}))

    def test_no_second_start_until_a_reading_newer_than_the_last(self):
        accounts = {'2': on(20, age=60)}
        self.assertIsNone(self.pick(accounts, landed={'2': NOW - 30}))
        self.assertIsNone(self.pick(accounts, landed={'2': NOW - 60}))
        self.assertEqual(self.pick(accounts, landed={'2': NOW - 61})[0], '2')

    def test_sessions_jsons_own_account_is_left_out_of_a_trigger(self):
        entry = dict(ENTRY, account=2)      # the name says account 1: handoff would refuse 2
        d = decide(entry=entry, accounts={'1': HOT, '2': on(20), '3': on(20)})
        self.assertEqual(d.target, '3')


PM_NAME, PM_PID, PM_SID = 'pm-session', 40, 'pm-sid-1'


def pm_live(name=PM_NAME, pid=PM_PID):
    return D.PmLive(name, pid, CREATED, '1')


def decide_pm(pms=None, cross=None, stall=None, quiet=None, accounts=ACCOUNTS, newest=None, starts=None,
              running=None, landed=None, mode='normal', now=NOW, note_at=None, cleared=None, asks=None,
              points=None, recorded=None, names=()):
    pms = [pm_live()] if pms is None else pms
    recorded = D.Recorded(PM_SID, None, 1) if recorded is None else recorded
    return D.decide_pm(list(pms), cross, stall, quiet, accounts, newest, starts or {},
                       {'1': 1} if running is None else running, landed or {}, mode, now, note_at=note_at,
                       cleared=cleared, asks=asks, points=points, recorded=recorded, names=set(names))


def pm_crossing(phase, **fields):
    c = {'phase': phase, 'phase_at': NOW - 60, 'asked_at': NOW - 120, 'account': '1', 'target': '2',
         'old_name': PM_NAME, 'old_pid': PM_PID, 'old_created': CREATED, 'old_sid': PM_SID,
         'high_c': 5, 'delivered': True}
    if phase == D.STARTING:
        c['new_name'] = 'pm-a2'
    c.update(fields)
    return c


def rising(start, end, minutes):
    """Week readings rising from `start` to `end` over `minutes`, the last a minute old."""
    return [[NOW - 60 - minutes * 60, start], [NOW - 60 - minutes * 30, (start + end) / 2.0], [NOW - 60, end]]


class BurnEta(unittest.TestCase):
    def test_the_time_to_100_at_the_rise_of_the_readings(self):
        self.assertAlmostEqual(D.burn_eta([[NOW - 1800, 90], [NOW, 96]], NOW), 1200)
        self.assertAlmostEqual(D.burn_eta([[NOW - 1860, 90], [NOW - 60, 96]], NOW), 1140)

    def test_no_rise_or_too_short_a_span_is_none(self):
        self.assertIsNone(D.burn_eta(None, NOW))
        self.assertIsNone(D.burn_eta([[NOW, 96]], NOW))
        self.assertIsNone(D.burn_eta([[NOW - 1800, 96], [NOW, 96]], NOW))
        self.assertIsNone(D.burn_eta([[NOW - D.BURN_MIN_S + 1, 90], [NOW, 96]], NOW))

    def test_a_drop_starts_the_run_again_and_old_or_bad_points_are_left_out(self):
        self.assertIsNone(D.burn_eta([[NOW - 1800, 90], [NOW - 900, 99], [NOW, 2]], NOW))
        pts = [[NOW - D.BURN_SPAN_S - 60, 0], ['x', 5], [NOW - 1800, 90], [NOW, 96], [NOW + 60, 99]]
        self.assertAlmostEqual(D.burn_eta(pts, NOW), 1200)

    def test_past_due_is_zero(self):
        self.assertEqual(D.burn_eta([[NOW - 3600, 50], [NOW - 1800, 99]], NOW), 0.0)


class PmDecide(unittest.TestCase):
    def test_a_fresh_reading_at_99_asks_the_pm_for_a_checkpoint(self):
        d = decide_pm()
        self.assertEqual((d.action, d.target, d.word, d.detail), (D.ASK, '2', 'crossing', 'pm:a2'))

    def test_the_early_trigger_needs_95_and_a_burn_rate_that_reaches_100_inside_the_lead(self):
        fast = decide_pm(accounts={'1': on(97), '2': on(20)}, points=rising(90, 97, 30))
        self.assertEqual((fast.action, fast.word), (D.ASK, 'crossing'))
        self.assertIn('at its burn rate', fast.note)
        self.assertEqual(decide_pm(accounts={'1': on(94), '2': on(20)}, points=rising(80, 94, 30)).action,
                         D.HOLD)
        self.assertEqual(decide_pm(accounts={'1': on(97), '2': on(20)}, points=rising(96, 97, 30)).action,
                         D.HOLD)
        self.assertEqual(decide_pm(accounts={'1': on(97), '2': on(20)}).action, D.HOLD)
        stale = {'1': on(97, age=2 * 3600), '2': on(20)}
        self.assertEqual(decide_pm(accounts=stale, points=rising(90, 97, 30)).action, D.HOLD)

    def test_tier_one_only_else_no_room(self):
        d = decide_pm(accounts={'1': HOT, '2': on(96), '3': on(97)})
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'pm'))
        self.assertEqual(D.pick_target({'1': HOT, '2': on(96)}, {'1'}, {}, {}, NOW, tier2=False), None)

    def test_no_room_for_the_pm_names_an_account_it_cannot_read(self):
        d = decide_pm(accounts={'1': HOT, '2': on(96), '3': on(20, age=7200)}, running={'1': 1, '3': 1})
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'pm:unknown:a3'))
        self.assertEqual(D.pick_target({'1': HOT, '2': on(96)}, {'1'}, {}, {}, NOW)[0], '2')

    def test_notify_says_what_it_would_do(self):
        d = decide_pm(mode='notify')
        self.assertEqual((d.action, d.word, d.detail), (D.WOULD, 'would-cross', 'pm:a2'))

    def test_a_stall_is_pushed_on_normal_and_started_with_no_ask_on_full(self):
        quiet = dict(stall=('1', NOW + 2 * DAY), quiet=600, accounts={'1': on(20), '2': on(20), '3': on(10)})
        d = decide_pm(**quiet)
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'stalled', 'pm'))
        d = decide_pm(mode='full', **quiet)
        self.assertEqual((d.action, d.word, d.detail), (D.START, 'stalled', 'pm:a2'))

    def test_no_session_id_or_account_recorded_holds_as_pm_limit(self):
        for rec in (D.Recorded(None, None, 1), D.Recorded('<PM session id>', None, 1),
                    D.Recorded('pm-sid-1', None, None)):
            d = decide_pm(recorded=rec)
            self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'pm-limit', 'pm'), rec)

    def test_no_or_several_pm_processes_hold(self):
        self.assertEqual(decide_pm(pms=()).action, D.HOLD)
        d = decide_pm(pms=(pm_live(), pm_live('pm-x', 41)))
        self.assertEqual((d.action, d.word), (D.HOLD, None))

    def test_a_crossing_cleared_this_week_is_not_asked_again(self):
        d = decide_pm(cleared={'account': '1', 'reset': NOW + 2 * DAY})
        self.assertEqual(d.action, D.HOLD)

    def test_asks_and_starts_have_their_caps(self):
        d = decide_pm(asks=[NOW - 60] * D.ASK_CAP)
        self.assertEqual((d.action, d.word, d.mark), (D.HOLD, 'cross-failed', 'ask-cap'))
        d = decide_pm(starts={D.PM_DOC: [NOW - 60] * D.KEY_CAP})
        self.assertEqual((d.action, d.word, d.mark), (D.HOLD, 'cross-failed', 'cap'))


class PmLogins(unittest.TestCase):
    def test_the_pm_crosses_for_a_login_ending_within_hours(self):
        d = decide_pm(accounts={'1': ending(20, 7200), '2': on(20)})
        self.assertEqual((d.action, d.target, d.fields), (D.ASK, '2', {'login_end': NOW + 7200}))
        d = decide_pm(accounts={'1': ending(20, 7200), '2': ending(20, 3600)})
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'pm:signin:a2:login:a1'))

    def test_the_pm_signed_in_again_clears_its_login_crossing(self):
        d = decide_pm(cross=pm_crossing(D.ASKED, login_end=NOW + 7200), accounts={'1': ending(20, 30 * DAY),
                                                                                  '2': on(20)})
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))


class CheckpointTexts(unittest.TestCase):
    def test_a_login_crossing_says_its_login_end_for_the_week(self):
        for text in (U.CHECKPOINT, U.PM_CHECKPOINT, U.DEEP_CHECKPOINT, U.CONSULTANT_CHECKPOINT):
            self.assertIn(U.NEAR, text)
        said = U.checkpoint_text('kit', '2', NOW + 7200)
        self.assertIn("this session's account's login ends %s" % D.when(NOW + 7200), said)
        self.assertNotIn(U.NEAR, said)
        self.assertIn(U.NEAR, U.checkpoint_text('kit', '2'))
        self.assertNotIn(U.NEAR, U.pm_checkpoint_text('2', NOW + 7200))
        c = ucrossing(D.ASKED, login_end=NOW + 7200, state_path='Z:/s.md', ready='Z:/r')
        self.assertNotIn(U.NEAR, U.unlisted_checkpoint_text(c, '2'))


class PmPhases(unittest.TestCase):
    def test_asked_waits_then_a_newer_ready_record_moves_on_with_its_path(self):
        self.assertEqual(decide_pm(cross=pm_crossing(D.ASKED)).action, D.HOLD)
        d = decide_pm(cross=pm_crossing(D.ASKED), newest=record(6, 'handoff'))
        self.assertEqual((d.action, d.phase, d.fields), (D.ADVANCE, D.READY, {'state_path': 'Z:/note-6.md'}))

    def test_asked_not_delivered_asks_again(self):
        d = decide_pm(cross=pm_crossing(D.ASKED, delivered=False))
        self.assertEqual((d.action, d.word), (D.ASK, None))

    def test_asked_and_stalled_on_full_goes_to_ready_stalled(self):
        d = decide_pm(cross=pm_crossing(D.ASKED), stall=('1', NOW + 2 * DAY), quiet=600, mode='full')
        self.assertEqual((d.action, d.phase, d.fields), (D.ADVANCE, D.READY, {'stalled': True}))

    def test_ready_starts_once_settled_and_a_stalled_one_at_once(self):
        c = pm_crossing(D.READY, state_path='Z:/note-6.md')
        self.assertEqual(decide_pm(cross=c, note_at=NOW - 200, quiet=600).action, D.HOLD)
        d = decide_pm(cross=c, note_at=NOW - 30, quiet=600)
        self.assertEqual((d.action, d.target), (D.START, '2'))
        d = decide_pm(cross=pm_crossing(D.READY, stalled=True))
        self.assertEqual((d.action, d.target), (D.START, '2'))
        d = decide_pm(cross=pm_crossing(D.READY, stalled=True), accounts={'1': HOT, '2': on(96)})
        self.assertEqual((d.action, d.word, d.detail, d.remember), (D.CLEAR, 'no-room', 'pm', False))

    def test_ready_holds_quietly_when_only_the_last_start_there_leaves_no_room(self):
        c = pm_crossing(D.READY, state_path='Z:/note-6.md')
        ready = dict(cross=c, note_at=NOW - 30, quiet=600, running={'1': 1})
        old = D.WAIT_READY_S + 120          # read before the starts below: they block it
        d = decide_pm(accounts={'1': HOT, '2': on(20, age=old)}, landed={'2': NOW - D.WAIT_READY_S + 1}, **ready)
        self.assertEqual((d.action, d.word, d.target), (D.HOLD, None, None))
        self.assertEqual(d.note, 'waiting for a reading of account 2 since the last start there')
        d = decide_pm(accounts={'1': HOT, '2': on(20, age=old)}, landed={'2': NOW - D.WAIT_READY_S}, **ready)
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'no-room', 'pm:unknown:a2'))
        # several blocked: the newest start among them bounds it, the probe's pick names the note
        two = {'1': HOT, '2': on(20, age=old), '3': on(20, age=old, week_in=3 * DAY)}
        d = decide_pm(accounts=two, landed={'2': NOW - D.WAIT_READY_S - 60, '3': NOW - 60}, **ready)
        self.assertEqual((d.action, d.note), (D.HOLD, 'waiting for a reading of account 2 since the last start there'))

    def test_ready_still_clears_on_no_room_the_probe_cannot_fill_either(self):
        # account 2 under 95% but stale with a live session on it; the last start on 3, at 96%
        accounts = {'1': HOT, '2': on(20, age=7200), '3': on(96)}
        d = decide_pm(cross=pm_crossing(D.READY, state_path='Z:/note-6.md'), note_at=NOW - 30, quiet=600,
                      accounts=accounts, running={'1': 1, '2': 1}, landed={'3': NOW - 30})
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'no-room', 'pm:unknown:a2.a3'))

    def test_starting_is_done_once_coordinators_json_names_the_new_pm_on_the_target(self):
        c = pm_crossing(D.STARTING)
        d = decide_pm(cross=c, recorded=D.Recorded('pm-sid-2', 'pm-a2', 2), names={'pm-a2', 'pm-session'})
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'crossed', 'pm-a2'))

    def test_coordinators_json_moved_by_someone_else_clears_it(self):
        for phase in (D.ASKED, D.READY, D.STARTING):
            d = decide_pm(cross=pm_crossing(phase), recorded=D.Recorded('pm-sid-9', 'pm-other', 3))
            self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'cross-cleared', 'pm'), phase)

    def test_a_new_pm_up_and_not_named_fails_and_is_remembered(self):
        d = decide_pm(cross=pm_crossing(D.STARTING), names={'pm-a2', 'pm-session'})
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))
        self.assertEqual(d.fields, {'account': '1', 'reset': NOW + 2 * DAY})

    def test_starting_backs_off_to_ready_with_no_new_pm_in_five_minutes(self):
        self.assertEqual(decide_pm(cross=pm_crossing(D.STARTING)).action, D.HOLD)
        d = decide_pm(cross=pm_crossing(D.STARTING, phase_at=NOW - D.START_WAIT_S - 1))
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.READY))

    def test_notify_drops_an_asked_or_ready_crossing(self):
        d = decide_pm(cross=pm_crossing(D.READY), mode='notify')
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_the_pm_key_is_the_hubs_pm_key(self):
        self.assertEqual(U.PM_FROM, PM_KEY)

    def test_ready_clears_on_a_week_reset_unless_still_stalled(self):
        reset = {'1': on(20), '2': on(20)}
        for c in (pm_crossing(D.READY, state_path='Z:/note-6.md'), pm_crossing(D.READY, stalled=True)):
            d = decide_pm(cross=c, accounts=reset)
            self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'cross-cleared', 'pm'), c)
        d = decide_pm(cross=pm_crossing(D.READY, stalled=True), accounts=reset,
                      stall=('1', NOW + 2 * DAY), quiet=600, mode='full')
        self.assertEqual((d.action, d.target), (D.START, '2'))

    def test_ready_with_no_room_then_a_week_reset_clears_and_is_asked_again_once_there_is_room(self):
        full = {'1': HOT, '2': on(96)}
        d = decide_pm(cross=pm_crossing(D.READY, state_path='Z:/note-6.md'), accounts=full,
                      note_at=NOW - 30, quiet=600)
        self.assertEqual((d.action, d.word, d.detail, d.remember), (D.CLEAR, 'no-room', 'pm', False))
        self.assertEqual((decide_pm(accounts=full).action, decide_pm(accounts=full).word), (D.HOLD, 'no-room'))
        self.assertEqual(decide_pm().action, D.ASK)
        d = decide_pm(cross=pm_crossing(D.READY, state_path='Z:/note-6.md'),
                      accounts={'1': on(20), '2': on(96)}, note_at=NOW - 30, quiet=600)
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_every_way_a_pm_crossing_ends_short_names_the_pm_and_is_no_push(self):
        moved = D.Recorded('pm-sid-9', 'pm-other', 3)
        ends = {
            'asked, the week reset': decide_pm(cross=pm_crossing(D.ASKED), accounts={'1': on(20), '2': on(20)}),
            'asked, coordinators.json moved': decide_pm(cross=pm_crossing(D.ASKED), recorded=moved),
            'ready, coordinators.json moved': decide_pm(cross=pm_crossing(D.READY), recorded=moved),
            'ready, the week reset': decide_pm(cross=pm_crossing(D.READY), accounts={'1': on(20), '2': on(20)}),
            'ready, the start cap': decide_pm(cross=pm_crossing(D.READY, stalled=True),
                                              starts={D.PM_DOC: [NOW - 60] * D.KEY_CAP}),
            'ready, no room': decide_pm(cross=pm_crossing(D.READY, stalled=True),
                                        accounts={'1': HOT, '2': on(96)}),
            'ready, the PM ended': decide_pm(cross=pm_crossing(D.READY), pms=()),
            'starting, up and not named': decide_pm(cross=pm_crossing(D.STARTING), names={'pm-a2'}),
            'asked, stalled on normal': decide_pm(cross=pm_crossing(D.ASKED), stall=('1', NOW + 2 * DAY),
                                                  quiet=600),
            'notify': decide_pm(cross=pm_crossing(D.READY), mode='notify'),
            'no crossing, no room': decide_pm(accounts={'1': HOT, '2': on(96)}),
            'no crossing, the ask cap': decide_pm(asks=[NOW - 60] * D.ASK_CAP),
        }
        for why, d in ends.items():
            self.assertEqual(d.detail, 'pm', why)
            self.assertNotIn(d.word, push.JOB_EACH, why)    # hub health shows it: no push
        self.assertIn('resume your normal work', U.pm_checkpoint_text('2'))


class Asked(unittest.TestCase):
    def step(self, *args, **kwargs):
        kwargs.setdefault('cross', crossing(D.ASKED, *args))
        return decide(**kwargs)

    def test_it_waits(self):
        self.assertEqual(self.step().action, D.HOLD)

    def test_a_newer_ready_record_moves_on_with_its_note(self):
        for kind in ('handoff', 'restart'):
            d = self.step(newest=record(6, kind))
            self.assertEqual((d.action, d.phase, d.fields['state_path']),
                             (D.ADVANCE, D.READY, 'Z:/note-6.md'))

    def test_a_record_not_newer_than_the_ask_is_not_its_reply(self):
        self.assertEqual(self.step(newest=record(5, 'handoff')).action, D.HOLD)

    def test_a_checkin_record_is_no_ready_reply(self):
        self.assertEqual(self.step(newest=record(6, 'checkin')).action, D.HOLD)

    def test_ready_to_stop_clears_it(self):
        d = self.step(newest=record(6, 'stop'))
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_not_delivered_asks_again_with_no_second_push(self):
        d = self.step(cross=crossing(D.ASKED, delivered=False))
        self.assertEqual((d.action, d.word), (D.ASK, None))

    def test_half_an_hour_says_no_ready_once_and_stays_open(self):
        d = self.step(cross=crossing(D.ASKED, phase_at=NOW - D.WAIT_READY_S))
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-ready'))

    def test_a_week_that_reset_clears_it(self):
        d = self.step(accounts={'1': on(99, week_in=-U.A.RESET_GRACE_S), '2': on(20)})
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))
        d = self.step(accounts={'1': on(99, week_in=-U.A.RESET_GRACE_S + 1), '2': on(20)})
        self.assertEqual(d.action, D.HOLD)          # within the grace: not reset yet

    def test_an_early_crossing_stays_open_under_99_and_clears_under_95(self):
        self.assertEqual(self.step(accounts={'1': on(97), '2': on(20)}).action, D.HOLD)
        self.assertEqual(self.step(accounts={'1': on(95), '2': on(20)}).action, D.HOLD)
        d = self.step(accounts={'1': on(94), '2': on(20)})
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_the_session_gone_or_replaced_clears_it(self):
        self.assertEqual(self.step(live=()).action, D.CLEAR)
        same_pid_new_process = D.Live(OLD.name, OLD.pid, 'another time')
        self.assertEqual(self.step(live=(same_pid_new_process,)).action, D.CLEAR)

    def test_an_entry_moved_by_someone_else_clears_it(self):
        self.assertEqual(self.step(entry=MOVED).action, D.CLEAR)

    def test_a_stall_on_full_goes_stop_first(self):
        d = self.step(mode='full', stall=STALL, quiet=600)
        self.assertEqual((d.action, d.phase, d.fields), (D.ADVANCE, D.STALL_STOP, {'stalled': True}))

    def test_a_stall_on_normal_is_left_to_the_pm_as_stalled(self):
        d = self.step(stall=STALL, quiet=600)
        self.assertEqual((d.action, d.word, d.detail, d.remember), (D.CLEAR, 'stalled', 'kit', False))

    def test_ready_to_stop_is_remembered_for_the_week(self):
        d = self.step(newest=record(6, 'stop'))
        self.assertEqual(d.fields, {'account': '1', 'reset': NOW + 2 * DAY})

    def test_a_stall_on_full_with_no_room_stops_nothing(self):
        d = self.step(mode='full', stall=STALL, quiet=600, accounts={'1': HOT, '2': on(99)})
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-room'))

    def test_notify_drops_an_asked_crossing(self):
        self.assertEqual(self.step(mode='notify').action, D.CLEAR)


class Ready(unittest.TestCase):
    def step(self, **kwargs):
        fields = kwargs.pop('fields', {})
        kwargs.setdefault('quiet', 600)
        kwargs.setdefault('note_at', NOW - 30)          # after the ask at NOW - 120
        return decide(cross=crossing(D.READY, state_path='Z:/n.md', **fields), **kwargs)

    def test_it_starts_on_the_target_picked_now(self):
        d = self.step(accounts={'1': HOT, '2': on(99), '3': on(20)})
        self.assertEqual((d.action, d.target), (D.START, '3'))

    def test_a_state_note_not_written_since_the_ask_never_starts(self):
        for note_at in (None, NOW - 120, NOW - 3 * DAY):
            d = self.step(note_at=note_at)
            self.assertEqual((d.action, d.word), (D.HOLD, None), note_at)
            self.assertIn('not written since the ask', d.note)

    def test_a_transcript_written_under_a_minute_ago_never_starts(self):
        for quiet in (None, 0, D.QUIET_S - 1):
            d = self.step(quiet=quiet)
            self.assertEqual(d.action, D.HOLD, quiet)
            self.assertIn('transcript', d.note)
        self.assertEqual(self.step(quiet=D.QUIET_S).action, D.START)

    def test_half_an_hour_unsettled_says_no_ready(self):
        d = self.step(note_at=None, fields={'phase_at': NOW - D.WAIT_READY_S})
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-ready'))

    def test_its_own_start_moved_the_entry_with_no_successor_fails_it(self):
        d = self.step(entry=MOVED, fields={'new_name': NEW.name})
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))
        self.assertIn('which is not running; the old session stays', d.note)

    def test_a_successor_up_is_never_started_again(self):
        d = self.step(live=(OLD, D.Live('kit-coord-a2', 22, CREATED)),
                      fields={'new_name': NEW.name})
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STARTING))

    def test_the_old_session_gone_clears_it(self):
        self.assertEqual(self.step(live=()).action, D.CLEAR)

    def test_an_entry_moved_by_someone_else_clears_it(self):
        self.assertEqual(self.step(entry=MOVED).action, D.CLEAR)

    def test_the_cap_fails_it(self):
        d = self.step(starts={'kit': [NOW - 60] * 3})
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-failed'))

    def test_backoff_holds(self):
        self.assertEqual(self.step(fields={'retry_at': NOW + 1}).action, D.HOLD)
        self.assertEqual(self.step(fields={'retry_at': NOW}).action, D.START)

    def test_no_room_holds_with_nothing_stopped(self):
        d = self.step(accounts={'1': HOT, '2': on(99)})
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-room'))

    def test_no_room_only_for_the_last_start_there_holds_quietly_until_the_bound(self):
        old = D.WAIT_READY_S + 120          # read before the starts below: they block it
        two = {'1': HOT, '2': on(20, age=old)}
        d = self.step(accounts=two, landed={'2': NOW - D.WAIT_READY_S + 1})
        self.assertEqual((d.action, d.word, d.target), (D.HOLD, None, None))
        self.assertEqual(d.note, 'waiting for a reading of account 2 since the last start there')
        d = self.step(accounts=two, landed={'2': NOW - D.WAIT_READY_S})
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'kit:unknown:a2'))
        # a session's tier 2 counts: account 3 at 97%, started on last, bounds it; 2 names the note
        three = dict(two, **{'3': on(97, age=old)})
        d = self.step(accounts=three, landed={'2': NOW - D.WAIT_READY_S - 60, '3': NOW - 60})
        self.assertEqual((d.action, d.word, d.note),
                         (D.HOLD, None, 'waiting for a reading of account 2 since the last start there'))
        d = self.step(accounts={'1': HOT, '2': on(97, age=old)}, landed={'2': NOW - 60})
        self.assertEqual((d.action, d.word), (D.HOLD, None))

    def test_a_stalled_session_already_stopped_starts_with_nothing_live(self):
        self.assertEqual(self.step(live=(), fields={'stalled': True}).action, D.START)

    def test_a_stalled_session_started_again_by_someone_clears_it(self):
        self.assertEqual(self.step(fields={'stalled': True}).action, D.CLEAR)


class Starting(unittest.TestCase):
    def test_up_and_moved_is_started(self):
        d = decide(entry=MOVED, cross=crossing(D.STARTING), live=(OLD, NEW))
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STARTED))

    def test_up_and_not_moved_finishes_the_write_and_never_runs_handoff(self):
        self.assertEqual(decide(cross=crossing(D.STARTING), live=(OLD, NEW)).action, D.FINISH)

    def test_a_short_wait_holds(self):
        self.assertEqual(decide(cross=crossing(D.STARTING)).action, D.HOLD)

    def test_no_successor_in_five_minutes_backs_off_to_ready(self):
        d = decide(cross=crossing(D.STARTING, phase_at=NOW - D.START_WAIT_S))
        self.assertEqual((d.action, d.phase, d.fields['fails']), (D.ADVANCE, D.READY, 1))
        self.assertEqual(d.fields['retry_at'], NOW + D.BACKOFF_S[0])
        d = decide(cross=crossing(D.STARTING, phase_at=NOW - D.START_WAIT_S, fails=9))
        self.assertEqual(d.fields['retry_at'], NOW + D.BACKOFF_S[-1])


class Started(unittest.TestCase):
    def step(self, **kwargs):
        cross = kwargs.pop('cross', crossing(D.STARTED))
        kwargs.setdefault('live', (OLD, NEW))
        return decide(entry=MOVED, cross=cross, **kwargs)

    def test_a_newer_checkin_record_moves_to_the_stop(self):
        d = self.step(newest=record(6, 'checkin'))
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STOPPING))

    def test_an_older_or_other_record_does_not(self):
        self.assertEqual(self.step(newest=record(5, 'checkin')).action, D.HOLD)
        self.assertEqual(self.step(newest=record(6, 'handoff')).action, D.HOLD)

    def test_half_an_hour_with_no_checkin_takes_its_successor_for_one_at_a_sign_in(self):
        d = self.step(cross=crossing(D.STARTED, phase_at=NOW - D.WAIT_CHECKIN_S + 1))
        self.assertEqual((d.action, d.word), (D.HOLD, None))
        d = self.step(cross=crossing(D.STARTED, phase_at=NOW - D.WAIT_CHECKIN_S))
        self.assertEqual((d.action, d.phase, d.word), (D.ADVANCE, D.SUCC_STOP, None))
        self.assertEqual(d.fields, {'new_pid': NEW.pid, 'new_created': NEW.created, 'stop_tries': 0,
                                    'stop_retry_at': None})

    def test_the_old_session_gone_is_done(self):
        d = self.step(live=(NEW,))
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'crossed', NEW.name))

    def test_the_successor_gone_fails_it_and_stops_nothing(self):
        d = self.step(live=(OLD,))
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-failed'))

    def test_a_stall_of_the_old_session_on_full_stops_it(self):
        d = self.step(mode='full', stall=STALL, quiet=600)
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STALL_STOP))


class Stopping(unittest.TestCase):
    def step(self, live):
        return decide(entry=MOVED, cross=crossing(D.STOPPING), live=live)

    def test_it_stops_the_old_session(self):
        self.assertEqual(self.step((OLD, NEW)).action, D.STOP_OLD)

    def test_a_successor_gone_stops_nothing(self):
        d = self.step((OLD,))
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-failed'))

    def test_the_old_session_gone_is_done(self):
        self.assertEqual(self.step((NEW,)).word, 'crossed')

    def test_a_new_process_under_the_old_name_is_never_stopped(self):
        d = self.step((D.Live(OLD.name, 99, CREATED), NEW))
        self.assertEqual((d.action, d.word), (D.CLEAR, 'crossed'))

    def test_a_refused_stop_waits_out_its_backoff_then_gives_up(self):
        def step(**fields):
            return decide(entry=MOVED, cross=crossing(D.STOPPING, **fields), live=(OLD, NEW))
        self.assertEqual(step(stop_tries=1, stop_retry_at=NOW + 1).action, D.HOLD)
        self.assertEqual(step(stop_tries=1, stop_retry_at=NOW).action, D.STOP_OLD)
        d = step(stop_tries=D.STOP_TRIES, stop_retry_at=NOW - 1)
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))


class StallStop(unittest.TestCase):
    def step(self, **kwargs):
        kwargs.setdefault('mode', 'full')
        return decide(cross=crossing(D.STALL_STOP, stalled=True), **kwargs)

    def test_it_stops_a_session_still_stalled(self):
        self.assertEqual(self.step(stall=STALL, quiet=600).action, D.STOP_STALLED)

    def test_a_session_no_longer_stalled_is_not_stopped(self):
        d = self.step()
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_a_mode_turned_down_stops_nothing(self):
        d = self.step(mode='normal', stall=STALL, quiet=600)
        self.assertEqual(d.action, D.CLEAR)

    def test_the_session_gone_goes_on_to_the_start_on_its_own_note(self):
        d = self.step(live=())
        self.assertEqual((d.action, d.phase, d.fields), (D.ADVANCE, D.READY, {'stalled': True}))

    def test_a_successor_up_goes_back_to_started(self):
        d = decide(entry=MOVED, cross=crossing(D.STALL_STOP, new_name=NEW.name), live=(NEW,),
                   mode='full')
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STARTED))


class SuccStop(unittest.TestCase):
    """No check-in in WAIT_CHECKIN_S: the successor, taken for one stuck at a sign-in, is stopped."""

    def step(self, live=(OLD, NEW), entry=MOVED, newest=None, quiet_new=None, **fields):
        c = crossing(D.SUCC_STOP, new_name=NEW.name, new_pid=NEW.pid, new_created=NEW.created, **fields)
        return decide(entry=entry, cross=c, live=live, newest=newest, quiet_new=quiet_new)

    def test_a_quiet_successor_or_one_with_no_transcript_is_stopped(self):
        for quiet_new in (D.QUIET_S, None):
            d = self.step(quiet_new=quiet_new)
            self.assertEqual((d.action, d.word, d.detail, d.mark), (D.STOP_NEW, 'no-checkin', 'kit', 'no-checkin'))

    def test_a_successor_that_still_writes_is_left_running(self):
        d = self.step(quiet_new=D.QUIET_S - 1)
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-checkin'))
        self.assertIn('left running', d.note)

    def test_a_check_in_after_all_stops_the_old_session(self):
        d = self.step(newest=record(6, 'checkin'), stop_tries=2)
        self.assertEqual((d.action, d.phase, d.fields['stop_tries']), (D.ADVANCE, D.STOPPING, 0))

    def test_a_refused_stop_waits_out_its_backoff_then_gives_up(self):
        d = self.step(stop_tries=1, stop_retry_at=NOW + 1)
        self.assertEqual((d.action, d.word), (D.HOLD, 'no-checkin'))
        d = self.step(stop_tries=D.STOP_TRIES, stop_retry_at=NOW - 1)
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))
        self.assertIn("its successor's stop was refused", d.note)
        self.assertIn('the successor is left running and the old session stays', d.note)

    def test_an_unreadable_transcript_holds_where_none_found_stops(self):
        d = self.step(quiet_new=D.UNREADABLE)
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-checkin', 'kit'))
        self.assertIn('could not be read: left running', d.note)
        self.assertEqual(self.step(quiet_new=None).action, D.STOP_NEW)

    def test_its_successor_gone_moves_sessions_json_back_first_then_is_ready_again(self):
        other = D.Live(NEW.name, 99, CREATED)       # a new process under its name is never stopped
        for live in ((OLD,), (OLD, other)):
            self.assertEqual(self.step(live=live).action, D.RESTORE)
        d = self.step(live=(OLD,), entry=ENTRY)
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.READY))
        self.assertEqual(d.fields, {'retarget': True, 'stop_tries': 0, 'stop_retry_at': None})

    def test_the_old_session_gone_is_crossed_with_its_successor_up_else_failed(self):
        self.assertEqual(self.step(live=(NEW,)).word, 'crossed')
        self.assertEqual(self.step(live=()).word, 'cross-failed')

    def test_ready_again_leaves_the_marked_target_out_and_with_no_room_clears(self):
        marked = signed_out(D.SIGNIN_MARK)
        ready = dict(cross=crossing(D.READY, retarget=True), note_at=NOW - 30, quiet=600)
        d = decide(accounts={'1': HOT, '2': marked, '3': on(20)}, **ready)
        self.assertEqual((d.action, d.target), (D.START, '3'))
        d = decide(accounts={'1': HOT, '2': marked}, **ready)
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'no-room', 'kit:signin:a2'))
        self.assertIn('after its successor was stopped', d.note)
        self.assertIn('account 2 ' + D.SIGNIN_MARK, d.note)


class Logins(unittest.TestCase):
    """A login ending: the same rank up to LOGIN_RANK_LAST_S before its end, then the last pick, and
    its sessions cross to an account whose login does not end that soon."""

    def pick(self, accounts, login=False):
        return D.pick_target(accounts, {'1'}, {}, {}, NOW, login=login)

    def test_a_login_ending_in_days_keeps_its_rank(self):
        accounts = {'2': ending(20, 2 * DAY, week_in=DAY), '3': on(20, week_in=2 * DAY)}
        self.assertEqual(self.pick(accounts)[0], '2')
        accounts['2'] = ending(20, D.LOGIN_RANK_LAST_S, week_in=DAY)
        self.assertEqual(self.pick(accounts)[0], '2')

    def test_a_login_ending_within_hours_is_the_last_pick_and_one_ended_is_none(self):
        accounts = {'2': ending(20, D.LOGIN_RANK_LAST_S - 1, week_in=DAY), '3': on(90, week_in=2 * DAY)}
        self.assertEqual(self.pick(accounts)[0], '3')
        self.assertEqual(self.pick({'2': accounts['2']}),
                         ('2', 'under %d%%, its week resets first; its login ends within 12 h, the last pick'
                          % D.TARGET_LIMIT))
        self.assertIsNone(self.pick({'2': signed_out()}))
        note, detail, mark = D.no_room('kit', {'2': signed_out()}, {'1'}, {}, {}, NOW)
        self.assertEqual((note, detail, mark), ('no account has room: account 2 login ended', 'kit:signin:a2',
                                                'no-room:signin:a2'))

    def test_a_login_crossing_never_picks_an_account_whose_login_ends_as_soon(self):
        soon = ending(20, 3600)
        self.assertIsNone(self.pick({'2': soon}, login=True))
        accounts = {'1': ending(20, 2 * 3600), '2': soon}
        note, detail, _ = D.no_room('kit', accounts, {'1'}, {}, {}, NOW, '1')
        self.assertEqual(detail, 'kit:signin:a2:login:a1')
        self.assertTrue(note.startswith('account 1: its login ends %s; no account has room' % D.when(NOW + 2 * 3600)))

    def test_a_login_ending_within_hours_asks_a_checkpoint_with_its_end(self):
        accounts = {'1': ending(20, 2 * 3600), '2': on(20)}
        d = decide(accounts=accounts)
        self.assertEqual((d.action, d.target, d.word, d.fields), (D.ASK, '2', 'crossing', {'login_end': NOW + 7200}))
        self.assertIn('its login ends', d.note)
        self.assertEqual(decide(accounts=dict(accounts, **{'1': ending(20, D.LOGIN_RANK_LAST_S)})).action, D.HOLD)
        d = decide(accounts=accounts, mode='notify')
        self.assertEqual(d.mark, 'would-cross:2:login')

    def test_a_login_crossing_with_no_room_says_login_and_a_cleared_login_is_not_asked_again(self):
        d = decide(accounts={'1': ending(20, 7200), '2': ending(20, 3600)})
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'kit:signin:a2:login:a1'))
        cleared = {'account': '1', 'reset': NOW + 2 * DAY, 'login': {'account': '1', 'end': NOW + 7200}}
        d = decide(accounts={'1': ending(20, 7200), '2': on(20)}, cleared=cleared)
        self.assertEqual((d.action, d.word), (D.HOLD, None))
        self.assertEqual(decide(accounts={'1': ending(20, 7200), '2': on(20)}, cleared=dict(
            cleared, login={'account': '1', 'end': NOW - DAY})).action, D.ASK)

    def test_signed_in_again_clears_a_login_crossing_or_goes_on_for_its_week(self):
        c = crossing(D.ASKED, login_end=NOW + 7200)
        d = decide(cross=c, accounts={'1': ending(20, 30 * DAY), '2': on(20)})
        self.assertEqual((d.action, d.word, d.note), (D.CLEAR, 'cross-cleared',
                                                      'account 1 signed in again: no crossing needed'))
        d = decide(cross=c, accounts={'1': C.AccountState(True, reading(20)), '2': on(20)})
        self.assertEqual(d.action, D.CLEAR)
        d = decide(cross=c, accounts={'1': ending(96, 30 * DAY), '2': on(20)})
        self.assertEqual((d.action, d.phase, d.fields), (D.ADVANCE, D.ASKED, {'login_end': None,
                                                                               'phase_at': NOW - 60}))
        d = decide(cross=c, accounts={'1': ending(20, 7200), '2': on(20)})      # the same login: waits
        self.assertEqual((d.action, d.word), (D.HOLD, None))

    def test_a_login_crossing_ready_picks_past_an_ending_account(self):
        ready = dict(cross=crossing(D.READY, login_end=NOW + 7200), note_at=NOW - 30, quiet=600)
        d = decide(accounts={'1': ending(20, 7200), '2': ending(20, 3600), '3': on(50)}, **ready)
        self.assertEqual((d.action, d.target), (D.START, '3'))
        d = decide(accounts={'1': ending(20, 7200), '2': ending(20, 3600)}, **ready)
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', 'kit:signin:a2:login:a1'))

    def test_a_login_crossing_remembers_its_login_not_its_week(self):
        c = crossing(D.ASKED, login_end=NOW + 7200)
        d = decide(cross=c, accounts={'1': ending(20, 7200), '2': on(20)}, newest=record(6, 'stop'))
        self.assertEqual((d.action, d.remember, d.fields), (D.CLEAR, True, {'login': {'account': '1',
                                                                                       'end': NOW + 7200}}))


class Notify(unittest.TestCase):
    def test_a_crossing_past_the_start_is_left_as_it_is(self):
        for phase in (D.STARTING, D.STARTED, D.STOPPING, D.STALL_STOP):
            d = decide(cross=crossing(phase), mode='notify')
            self.assertEqual(d.action, D.HOLD, phase)

    def test_an_entry_gone_clears_any_crossing(self):
        self.assertEqual(decide(entry=None, cross=crossing(D.STARTED)).action, D.CLEAR)


class Words(unittest.TestCase):
    def test_no_word_is_a_push(self):
        # each shows in hub health `jobs.usage-crossover`; none names one repository's record,
        # so the push worker sends none (docs/hub-push.md "Push notifications")
        for word in ('crossing', 'would-cross', 'crossed', 'cross-cleared', 'cross-failed', 'stalled',
                     'no-ready', 'no-checkin', 'no-room', 'pm-limit', 'unmanaged'):
            self.assertNotIn(word, push.JOB_EACH)


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class Host(object):
    """The watcher readers: `records` the registry rows, `written` {name: transcript mtime}."""

    def __init__(self):
        self.records = []
        self.written = {}

    def rc_records(self, dirs):
        return self.records

    def newest_finder(self):
        return self.written.get


class JobBase(unittest.TestCase):
    """The job over a temporary state folder; processes, children, readings and clock faked."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = os.path.join(self.tmp, 'state')
        self.acct = {n: os.path.join(self.tmp, 'a' + n) for n in ('1', '2', '3')}
        for d in [self.state] + list(self.acct.values()):
            os.makedirs(d)
        for d in self.acct.values():
            fakes.sign_in(d)
        self.write('sessions.json', {'_note': 'x', 'kit': dict(ENTRY)})
        self.mode = 'normal'
        self.now = NOW
        self.live = [OLD]
        self.usage = {'1': reading(99), '2': reading(20), '3': reading(20, week_in=3 * DAY)}
        self.newest = {}
        self.calls = []
        self.code = 0
        self.sent = []
        self.delivers = True
        self.host = Host()
        self.saved_at_child = None
        for target, name, value in (
                (U.lookup, 'launched', lambda rows: rows),
                (U.A, 'newest_usage', lambda s, n, by: (None, self.usage.get(str(n)))),
                (U.pmwatch, 'account_folders', lambda s: {'f1': '1', 'f2': '2', 'f3': '3'}),
                (U.pipes, 'registry_dirs', lambda s: [])):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.job = self.new_job()

    def load(self):
        return lsettings.Settings({'state_dir': self.state, 'usage_crossover': self.mode,
                                   'accounts': {n: [d] for n, d in self.acct.items()}}, home=self.tmp)

    def new_job(self):
        return U.CrossoverJob(self.load, self.deliver, lambda: self.newest, self.host,
                              procs=self.procs, child=self.child, clock=lambda: self.now,
                              kit=self.tmp)

    def procs(self):
        resume = getattr(self, 'resume', {})            # name -> the session id it runs as (--resume)
        return [{'Name': 'claude.exe', 'ProcessId': l.pid, 'Created': l.created,
                 'CommandLine': 'claude.exe %s--remote-control %s -n %s' % (
                     "--resume '%s' " % resume[l.name] if l.name in resume else '', l.name, l.name)}
                for l in self.live]

    def deliver(self, name, text):
        self.sent.append((name, text))
        return self.delivers

    def child(self, argv, cwd):
        self.calls.append(argv[2:])
        file = os.path.join(self.state, U.STATE_FILE)
        self.saved_at_child = self.doc() if os.path.exists(file) else None
        if isinstance(self.code, Exception):
            raise self.code
        return self.code, ['said']

    def write(self, name, data):
        with open(os.path.join(self.state, name), 'w', encoding='utf-8') as f:
            json.dump(data, f)

    def read(self, name):
        with open(os.path.join(self.state, name), encoding='utf-8') as f:
            return json.load(f)

    def doc(self):
        return self.read(U.STATE_FILE)

    def crossing(self, key='kit'):
        return self.doc()['crossings'].get(key)

    def put(self, cross, key='kit', **parts):
        self.write(U.STATE_FILE, dict({'crossings': {key: cross}}, **parts))

    def stall(self, name, pid, account, reset=NOW + 2 * DAY, written=NOW - 600):
        folder = 'f' + account
        self.host.records.append({'name': name, 'pid': pid,
                                  'weekly_stop': lambda folders: (folder, reset)})
        self.host.written[name] = written

    def note(self, number, written, kind='handoff'):
        """A hand-off record whose state note is a real file last written at `written`."""
        path = os.path.join(self.tmp, 'note-%d.md' % number)
        with open(path, 'w') as f:
            f.write('note')
        os.utime(path, (written, written))
        return {'id': 'C-%03d' % number, 'kind': kind, 'state_path': path}

    def ready(self, **fields):
        """A crossing in ready whose session has settled: its note written after the ask, its
        transcript quiet ten minutes."""
        rec = self.note(6, NOW - 30)
        self.host.written[OLD.name] = NOW - 600
        self.put(crossing(D.READY, state_path=rec['state_path'], **fields))
        return rec

    def run_job(self, ctx=None):
        self.ctx = ctx or Ctx()
        return self.job(self.ctx)

    def log_text(self):
        with open(os.path.join(self.state, U.LOG), encoding='utf-8') as f:
            return f.read()


class Job(JobBase):
    def test_the_ask_writes_the_crossing_first_and_notes_the_newest_record(self):
        self.newest = {'kit': record(7, 'handoff')}
        seen = []
        real = self.deliver
        self.job.deliver = lambda name, text: (seen.append(self.crossing()), real(name, text))[1]
        self.assertEqual(self.run_job(), self.ctx_note())
        self.assertEqual(seen[0]['phase'], D.ASKED)
        self.assertEqual(self.sent[0][0], OLD.name)
        self.assertIn('account 2', self.sent[0][1])
        self.assertIn('hub_handoff_ready', self.sent[0][1])
        self.assertIn('session-handoff', self.sent[0][1])
        c = self.crossing()
        self.assertEqual((c['high_c'], c['delivered'], c['old_pid'], c['target']), (7, True, 11, '2'))
        self.assertEqual(self.ctx.events, [('crossing', 'kit:a2')])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.doc()['asks'], {'kit': [NOW]})

    def ctx_note(self):
        return 'kit: asked to checkpoint for account 2; kit: account 1 99% of its week: to account 2 ' \
               '(under 95%, its week resets first)'

    def test_a_fast_burning_coordinator_is_asked_before_99_from_the_kept_readings(self):
        self.usage['1'] = reading(97)
        self.write(U.STATE_FILE, {'weeks': {'1': rising(90, 97, 30)}})
        self.run_job()
        self.assertEqual(self.crossing()['phase'], D.ASKED)
        self.assertEqual([name for name, _ in self.sent], [OLD.name])
        self.assertIn('near its weekly limit', self.sent[0][1])
        self.assertEqual(self.ctx.events, [('crossing', 'kit:a2')])
        self.run_job()                  # the next run, still at 97%: the crossing stays open
        self.assertEqual(self.crossing()['phase'], D.ASKED)
        self.assertEqual(len(self.sent), 1)

    def test_a_timed_out_listing_is_a_quiet_skip_that_writes_nothing(self):
        self.newest = {'kit': record(7, 'handoff')}
        self.job.procs = lambda: (_ for _ in ()).throw(
            subprocess.TimeoutExpired('Get-CimInstance Win32_Process', 4))
        result = self.run_job()
        self.assertIsInstance(result, jobs.Skip)
        self.assertIn('timed out', result.note)
        self.assertFalse(os.path.exists(os.path.join(self.state, U.STATE_FILE)))
        self.assertEqual((self.sent, self.calls, self.ctx.events), ([], [], []))

    def test_a_due_crossing_is_acted_on_at_the_pass_after_a_skipped_one(self):
        self.run_job()                                    # asked
        self.newest = {'kit': self.note(1, NOW + 100)}
        self.host.written[OLD.name] = NOW + 120
        before = self.doc()
        good = self.job.procs
        self.job.procs = lambda: (_ for _ in ()).throw(subprocess.TimeoutExpired('Get-CimInstance', 4))
        self.now += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual((self.doc(), self.calls), (before, []))
        self.job.procs = good
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls[0][:5], ['handoff', '--session', 'kit', '--account', '2'])
        self.assertEqual(self.crossing()['phase'], D.STARTING)

    def test_another_listing_failure_still_fails_the_run(self):
        self.job.procs = lambda: (_ for _ in ()).throw(RuntimeError('powershell exit 1'))
        with self.assertRaises(RuntimeError):
            self.run_job()

    def test_a_second_run_does_not_ask_again(self):
        self.run_job()
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.ctx.events, [])

    def test_a_message_not_delivered_is_asked_again_with_one_push(self):
        self.delivers = False
        self.run_job()
        self.assertFalse(self.crossing()['delivered'])
        self.delivers = True
        self.run_job()
        self.assertTrue(self.crossing()['delivered'])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.ctx.events, [])

    def test_the_whole_move_ends_with_the_old_session_stopped_after_the_checkin(self):
        self.run_job()
        self.newest = {'kit': self.note(1, NOW + 100)}
        self.host.written[OLD.name] = NOW + 120             # quiet three minutes at the next run
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls, [['handoff', '--session', 'kit', '--account', '2', '--state',
                                       self.newest['kit']['state_path']]])
        self.assertEqual(self.saved_at_child['crossings']['kit']['phase'], D.STARTING)
        self.assertEqual(self.saved_at_child['starts'], {'kit': [NOW + 300]})
        self.assertEqual(self.saved_at_child['landed'], {'2': NOW + 300})
        self.assertEqual(self.crossing()['high_c'], 1)
        # launch.py handoff did it: the successor runs and sessions.json moved
        self.live = [OLD, NEW]
        self.write('sessions.json', {'kit': MOVED})
        self.now += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.crossing()['phase'], D.STARTED)
        self.now += 300
        self.newest = {'kit': record(2, 'checkin')}
        self.run_job()
        self.assertEqual(self.calls[-1], ['stop', '--name', OLD.name, '--successor', NEW.name,
                                          '--pid', '11'])
        self.assertEqual(self.saved_at_child['crossings']['kit']['phase'], D.STOPPING)
        self.live = [NEW]
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('crossed', NEW.name)])
        self.assertIsNone(self.crossing())
        self.assertEqual({name for name, _ in self.sent}, {OLD.name})     # no message to the PM

    def test_a_ready_record_on_a_note_older_than_the_ask_never_starts(self):
        self.run_job()
        self.newest = {'kit': self.note(1, NOW - 3600)}     # an old note posted again
        self.host.written[OLD.name] = NOW - 600
        self.now += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.crossing()['phase'], D.READY)
        self.assertIn('not written since the ask', self.log_text())

    def test_a_ready_record_waits_for_the_transcript_to_go_quiet(self):
        self.run_job()
        self.newest = {'kit': self.note(1, NOW + 250)}
        self.host.written[OLD.name] = NOW + 290              # still writing 10 s before the run
        self.now += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.calls, [])
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls[0][:5], ['handoff', '--session', 'kit', '--account', '2'])

    def test_ready_to_stop_clears_and_is_not_asked_again_on_the_next_runs(self):
        self.run_job()
        self.newest = {'kit': record(1, 'stop')}
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('cross-cleared', 'kit')])
        for _ in range(3):
            self.now += 300
            self.usage['1'] = reading(99, age=60 - (self.now - NOW))
            self.run_job()
            self.assertEqual(self.ctx.events, [])
        self.assertEqual((len(self.sent), self.calls), (1, []))
        self.assertEqual(self.doc()['cleared'], {'kit': {'account': '1', 'reset': NOW + 2 * DAY}})

    def test_an_idle_predecessor_whose_successor_died_is_not_asked_or_started_again(self):
        self.put(crossing(D.STARTED, high_c=1))
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD]
        self.run_job()
        self.assertEqual(self.ctx.events, [('cross-failed', 'kit')])
        self.now += 300
        self.usage['1'] = reading(99, age=-240)
        self.run_job()
        self.assertEqual((self.sent, self.calls, self.ctx.events), ([], [], []))

    def test_a_cleared_mark_lapses_when_its_week_resets(self):
        self.write(U.STATE_FILE, {'cleared': {'kit': {'account': '1', 'reset': NOW - 1}}})
        self.run_job()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.doc()['cleared'], {})

    def test_a_refused_stop_backs_off_then_gives_up_with_the_old_session_left(self):
        self.put(crossing(D.STOPPING))
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]
        self.code = 2
        for wait in D.BACKOFF_S:
            with self.assertRaises(U.StepFailed):
                self.run_job()
            calls = len(self.calls)
            self.now += 60
            self.assertIsInstance(self.run_job(), jobs.Skip)
            self.assertEqual(len(self.calls), calls)
            self.now += wait - 60
        self.run_job()
        self.assertEqual(len(self.calls), D.STOP_TRIES)
        self.assertEqual(self.ctx.events, [('cross-failed', 'kit')])
        self.assertIsNone(self.crossing())

    def test_the_started_state_is_read_back_after_a_hub_restart(self):
        self.put(crossing(D.STARTED, high_c=1))
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]
        self.newest = {'kit': record(2, 'checkin')}
        self.job = self.new_job()
        self.run_job()
        self.assertEqual(self.calls[-1][:3], ['stop', '--name', OLD.name])

    def test_a_handoff_that_died_before_its_write_is_finished_never_run_again(self):
        self.put(crossing(D.STARTING))
        self.write('coordinators.json', {'kit': 1, 'pm_account': 3})
        self.live = [OLD, NEW]
        listed = self.procs

        def procs():            # after the run read both files: written again by someone
            self.write('sessions.json', {'kit': dict(ENTRY), 'yak': {'name': 'yak-a1'}})
            self.write('coordinators.json', {'kit': 1, 'pm_account': 3, 'yak': 1})
            return listed()
        self.job.procs = procs
        self.run_job()
        self.assertEqual(self.read('sessions.json').get('yak'), {'name': 'yak-a1'})
        self.assertEqual(self.calls, [])
        self.assertEqual(self.read('sessions.json')['kit']['name'], NEW.name)
        self.assertEqual(self.read('sessions.json')['kit']['account'], 2)
        self.assertEqual(self.read('coordinators.json'), {'kit': 2, 'pm_account': 3, 'yak': 1})
        self.assertEqual(self.crossing()['phase'], D.STARTED)

    def test_a_finish_whose_entry_has_gone_is_left_for_the_next_run(self):
        self.put(crossing(D.STARTING))
        self.write('coordinators.json', {'kit': 1})
        self.live = [OLD, NEW]
        listed = self.procs

        def procs():            # after the run read sessions.json: the entry removed
            self.write('sessions.json', {'_note': 'x'})
            return listed()
        self.job.procs = procs
        with mock.patch.object(U.handoff, 'record_move') as move:
            self.assertIn('kit: finish left for the next run: no sessions.json entry now', self.run_job())
        move.assert_not_called()
        self.assertEqual((self.read('sessions.json'), self.read('coordinators.json')), ({'_note': 'x'}, {'kit': 1}))
        self.assertEqual(self.crossing()['phase'], D.STARTING)

    def test_a_launcher_file_error_in_a_finish_leaves_the_rest_to_run_and_fails_the_run_saved(self):
        self.stop_and_ask()
        self.put(crossing(D.STOPPING))
        self.write('sessions.json', {'kit': MOVED, 'zed': self.read('sessions.json')['zed'],
                                     'yak': dict(ENTRY, stem='yak-coord', name='yak-coord-a1')})
        yak_new = D.Live('yak-coord-a2', 44, CREATED)
        self.live += [D.Live('yak-coord-a1', 43, CREATED), yak_new]
        doc = self.doc()
        doc['crossings']['yak'] = crossing(D.STARTING, old_name='yak-coord-a1', old_pid=43,
                                           entry_name='yak-coord-a1', new_name=yak_new.name)
        self.write(U.STATE_FILE, doc)
        with mock.patch.object(U.handoff, 'record_move', side_effect=LaunchError('sessions.json: bad')):
            with self.assertRaises(Exception) as raised:
                self.run_job()
        self.assertEqual([c[0] for c in self.calls], ['stop'])          # the stop before it ran
        self.assertEqual([name for name, _ in self.sent], ['zed-coord-a2'])     # the ask after it ran
        self.assertEqual((type(raised.exception), str(raised.exception)), (U.StepFailed, 'sessions.json: bad'))
        self.assertEqual((self.crossing('zed')['phase'], self.crossing('zed')['delivered']), (D.ASKED, True))
        self.assertEqual(self.crossing('yak')['phase'], D.STARTING)

    def test_a_failed_start_counts_and_fails_the_run_with_the_state_kept(self):
        self.ready()
        self.code = 3
        with self.assertRaises(U.StepFailed):
            self.run_job()
        self.assertEqual(self.crossing()['phase'], D.STARTING)
        self.assertEqual(self.doc()['starts'], {'kit': [NOW]})

    def test_a_timeout_fails_the_run_too(self):
        self.ready()
        self.code = subprocess.TimeoutExpired('x', 1)
        with self.assertRaisesRegex(U.StepFailed, 'did not end'):
            self.run_job()

    def test_a_stop_refused_fails_the_run_and_stays_stopping(self):
        self.put(crossing(D.STOPPING))
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]
        self.code = 2
        with self.assertRaises(U.StepFailed):
            self.run_job()
        self.assertEqual(self.crossing()['phase'], D.STOPPING)

    def test_a_full_stall_stops_first_then_starts_on_the_entrys_note(self):
        self.mode = 'full'
        self.usage['1'] = reading(50)
        self.stall(OLD.name, OLD.pid, '1')
        self.run_job()
        self.assertEqual(self.calls, [['stop', '--name', OLD.name, '--pid', '11']])
        self.assertEqual(self.saved_at_child['crossings']['kit']['phase'], D.STALL_STOP)
        self.assertEqual(self.ctx.events, [('stalled', 'kit:a2')])
        self.live = []
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls[-1], ['handoff', '--session', 'kit', '--account', '2'])

    def through_the_hub(self, local, hub):
        """The job loading its mode as make does (hub_load): local.json `local`, the hub's `hub`."""
        self.mode = local
        docs = {'usage_crossover': {'setting': 'usage_crossover', 'value': hub, 'version': 1}}
        with mock.patch.object(lsettings, 'load', lambda home=None: self.load()):
            self.job.load = lambda: U.hub_load(self.tmp, lambda: docs)
            self.usage['1'] = reading(50)
            self.stall(OLD.name, OLD.pid, '1')
            return self.run_job()

    def test_the_hubs_full_mode_crosses_a_stall_local_json_leaves(self):
        self.through_the_hub('normal', 'full')
        self.assertEqual(self.calls, [['stop', '--name', OLD.name, '--pid', '11']])

    def test_the_hubs_normal_mode_leaves_a_stall_local_json_crosses(self):
        result = self.through_the_hub('full', 'normal')
        self.assertEqual(self.calls, [])
        self.assertIn('stalled, left to the PM', str(getattr(result, 'note', result)))

    def test_a_stall_with_a_successor_up_names_it_to_the_stop(self):
        self.mode = 'full'
        self.put(crossing(D.STARTED))
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]
        self.stall(OLD.name, OLD.pid, '1')
        self.run_job()
        self.assertEqual(self.calls, [['stop', '--name', OLD.name, '--successor', NEW.name,
                                       '--pid', '11']])

    def test_a_stall_read_of_a_dead_record_is_not_a_stall(self):
        self.mode = 'full'
        self.usage['1'] = reading(50)
        self.stall(OLD.name, 999, '1')          # the registry keeps a dead process's record
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.calls, [])

    def test_the_stall_read_needs_no_usage_reading_or_watcher_event(self):
        self.mode = 'full'
        self.usage['1'] = None
        self.stall(OLD.name, OLD.pid, '1')
        self.run_job()
        self.assertEqual(self.calls[0][:3], ['stop', '--name', OLD.name])

    def test_asked_to_ready_to_stall_stop_stops_in_the_same_run(self):
        self.mode = 'full'
        self.run_job()
        self.assertEqual(self.crossing()['phase'], D.ASKED)
        self.newest = {'kit': record(6, 'handoff')}
        self.stall(OLD.name, OLD.pid, '1')
        self.now += 300
        self.run_job()      # two state changes, then the stop: no run lost between them
        self.assertEqual(self.calls, [['stop', '--name', OLD.name, '--pid', '11']])
        self.assertEqual(self.saved_at_child['crossings']['kit']['phase'], D.STALL_STOP)

    def test_ready_to_starting_to_started_to_stall_stop_stops_in_the_same_run(self):
        self.mode = 'full'
        self.put(crossing(D.READY, new_name=NEW.name))
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]
        self.stall(OLD.name, OLD.pid, '1')
        self.run_job()      # three state changes, then the stop: no run lost between them
        self.assertEqual(self.calls, [['stop', '--name', OLD.name, '--successor', NEW.name,
                                       '--pid', '11']])
        self.assertEqual(self.saved_at_child['crossings']['kit']['phase'], D.STALL_STOP)

    def stop_and_ask(self):
        """kit's stop due, zed (account 2 at 99%) due an ask; the ask notes how many children
        ran before it."""
        other = D.Live('zed-coord-a2', 33, CREATED)
        self.write('sessions.json', {'kit': MOVED, 'zed': dict(ENTRY, stem='zed-coord', name=other.name,
                                                               account=2)})
        self.usage = {'1': reading(50), '2': reading(99), '3': reading(20)}
        self.put(crossing(D.STOPPING))
        self.live = [OLD, NEW, other]
        self.before_ask = []
        real = self.deliver
        self.job.deliver = lambda name, text: (self.before_ask.append(len(self.calls)), real(name, text))[1]

    def test_every_acting_step_runs_in_one_run_a_stop_before_an_ask(self):
        self.stop_and_ask()
        self.run_job()
        self.assertEqual([c[0] for c in self.calls], ['stop'])
        self.assertEqual([name for name, _ in self.sent], ['zed-coord-a2'])
        self.assertEqual(self.before_ask, [1])

    def test_a_failed_step_leaves_the_rest_to_run_and_fails_the_run_with_the_state_saved(self):
        self.stop_and_ask()
        self.code = 2
        with self.assertRaisesRegex(U.StepFailed, 'exited 2'):
            self.run_job()
        self.assertEqual([name for name, _ in self.sent], ['zed-coord-a2'])
        self.assertEqual((self.crossing('zed')['phase'], self.crossing('zed')['delivered']), (D.ASKED, True))
        self.assertEqual(self.crossing()['phase'], D.STOPPING)

    def test_a_hub_closing_mid_run_leaves_the_later_steps_for_the_next_run(self):
        self.stop_and_ask()
        ctx = Ctx()
        real = self.child

        def child(argv, cwd):           # the hub begins to close while the stop runs
            ctx.stop.set()
            return real(argv, cwd)
        self.job.child = child
        text = self.run_job(ctx)
        self.assertEqual(([c[0] for c in self.calls], self.sent), (['stop'], []))
        self.assertIn('zed: left for the next run (the hub is closing)', text)
        self.assertNotIn('zed', self.doc()['crossings'])

    def four_over(self, target_room):
        """Three coordinators and the PM on account 1 at 99%; `target_room`: the accounts at 20%."""
        self.write('sessions.json', {k: dict(ENTRY, repo=k, stem='%s-coord' % k, name='%s-coord-a1' % k)
                                     for k in ('kit', 'yak', 'zed')})
        self.write('coordinators.json', {'pm_session_id': 'pm-sid-1', 'pm_account': 1, 'pm_folder': self.tmp})
        self.usage = {n: reading(20 if n in target_room else 99) for n in ('1', '2', '3')}
        self.live = [D.Live('%s-coord-a1' % k, 30 + i, CREATED) for i, k in enumerate(('kit', 'yak', 'zed'))]
        self.live.append(D.Live('pm-session', 40, CREATED))

    def test_three_coordinators_and_the_pm_over_the_limit_are_all_asked_in_one_run(self):
        self.four_over({'2'})
        self.run_job()
        self.assertEqual(sorted(name for name, _ in self.sent), ['kit-coord-a1', 'pm', 'yak-coord-a1', 'zed-coord-a1'])
        self.assertEqual(sorted(self.ctx.events), [('crossing', 'kit:a2'), ('crossing', 'pm:a2'),
                                                   ('crossing', 'yak:a2'), ('crossing', 'zed:a2')])
        self.assertEqual(sorted(self.doc()['asks']), ['_pm', 'kit', 'yak', 'zed'])
        # all four ready in one run, one account with room: the PM starts first; the rest wait
        # for that account's next reading, with nothing pushed and their crossings as they were
        self.newest = {k: self.note(i, NOW + 30) for i, k in enumerate(('kit', 'yak', 'zed', 'pm'), 7)}
        for live in self.live:
            self.host.written[live.name] = NOW + 120
        self.now += 300
        before = self.doc()['crossings']
        self.run_job()
        self.assertEqual([c[:3] for c in self.calls], [['pm-crossover', '--account', '2']])
        self.assertEqual(self.ctx.events, [])
        crossings = self.doc()['crossings']
        self.assertEqual(crossings[D.PM_DOC]['phase'], D.STARTING)
        for key in ('kit', 'yak', 'zed'):
            moved = dict(phase=D.READY, phase_at=NOW + 300, state_path=self.newest[key]['state_path'])
            self.assertEqual(crossings[key], dict(before[key], **moved), key)     # the target stays 2
        self.assertEqual(self.doc()['starts'], {D.PM_DOC: [NOW + 300]})
        # the next run, account 2 not read again: the three hold quietly, no `no-room` pushed
        self.now += 60
        self.run_job()
        self.assertEqual((self.ctx.events, len(self.calls), len(self.sent)), ([], 1, 4))
        notes = [l for l in self.log_text().splitlines() if 'waiting for a reading of account 2' in l]
        self.assertEqual(len(notes), 3)

    def test_each_start_is_stamped_at_its_own_step_and_the_second_takes_the_account_left(self):
        self.four_over({'2', '3'})
        self.write('coordinators.json', {})
        self.live = self.live[:2]
        self.run_job()
        self.newest = {k: self.note(i, NOW + 30) for i, k in enumerate(('kit', 'yak'), 7)}
        for live in self.live:
            self.host.written[live.name] = NOW + 120
        ticks = iter(range(int(NOW) + 300, int(NOW) + 400, 10))
        self.job.clock = lambda: float(next(ticks))         # run at +300, then each start's own read
        self.run_job()
        self.assertEqual([c[:5] for c in self.calls], [['handoff', '--session', 'kit', '--account', '2'],
                                                       ['handoff', '--session', 'yak', '--account', '3']])
        doc = self.doc()
        self.assertEqual(doc['starts'], {'kit': [NOW + 310], 'yak': [NOW + 320]})
        self.assertEqual(doc['landed'], {'2': NOW + 310, '3': NOW + 320})
        self.assertEqual([doc['crossings'][k]['phase_at'] for k in ('kit', 'yak')], [NOW + 310, NOW + 320])

    def test_every_key_is_still_decided_on_a_run_that_acts(self):
        self.write('sessions.json', {'kit': dict(ENTRY), 'zed': dict(ENTRY, stem='zed', name='zed-a3')})
        self.write(U.STATE_FILE, {'crossings': {'zed': crossing(D.ASKED, old_name='zed-a3', old_pid=9)}})
        self.run_job()
        self.assertEqual(len(self.sent), 1)
        self.assertIn(('cross-cleared', 'zed'), self.ctx.events)      # zed has gone

    def test_a_hub_closing_acts_on_nothing(self):
        ctx = Ctx()
        ctx.stop.set()
        self.assertIsInstance(self.run_job(ctx), jobs.Skip)
        self.assertEqual(self.sent, [])

    def test_a_bad_state_file_fails_the_run_and_acts_on_nothing(self):
        with open(os.path.join(self.state, U.STATE_FILE), 'w') as f:
            f.write('{ not json')
        with self.assertRaises(LaunchError):
            self.run_job()
        self.assertEqual(self.sent, [])

    def test_no_handoff_read_yet_skips(self):
        self.job.handoffs = lambda: None
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.sent, [])

    def test_a_held_no_room_is_pushed_once_until_it_changes(self):
        self.usage = {'1': reading(99), '2': reading(99), '3': reading(99)}
        self.run_job()
        self.assertEqual(self.ctx.events, [('no-room', 'kit')])
        self.run_job()
        self.assertEqual(self.ctx.events, [])
        self.usage['1'] = reading(50)
        self.run_job()
        self.usage['1'] = reading(99)
        self.run_job()
        self.assertEqual(self.ctx.events, [('no-room', 'kit')])

    def test_the_log_has_a_line_per_reading_change_and_per_new_decision(self):
        self.usage = {'1': reading(50)}
        self.run_job()
        self.run_job()
        self.usage = {'1': reading(51)}
        self.run_job()
        lines = self.log_text().splitlines()
        self.assertEqual(len([l for l in lines if 'reading account 1' in l]), 2)
        self.assertEqual(len([l for l in lines if 'under the trigger' in l]), 1)


class Notifying(JobBase):
    def setUp(self):
        super().setUp()
        self.mode = 'notify'

    def test_unset_is_notify(self):
        self.assertEqual(lsettings.Settings({}, home=self.tmp).usage_crossover, 'notify')

    def test_it_dry_runs_and_pushes_once_and_changes_nothing(self):
        before = self.read('sessions.json')
        self.run_job()
        self.assertEqual(self.ctx.events, [('would-cross', 'kit:a2')])
        self.assertEqual(self.calls, [
            ['handoff', '--session', 'kit', '--account', '2', '--what-if'],
            ['stop', '--name', OLD.name, '--pid', '11', '--dry-run']])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.doc()['crossings'], {})
        self.assertEqual(self.read('sessions.json'), before)
        self.assertIn('would run handoff: exit 0: said', self.log_text())
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual((self.ctx.events, len(self.calls)), ([], 2))

    def test_every_would_cross_runs_in_one_run_and_one_already_told_is_no_step(self):
        other = D.Live('zed-a1', 33, CREATED)
        self.write('sessions.json', {'kit': dict(ENTRY), 'zed': dict(ENTRY, stem='zed', name=other.name)})
        self.live = [OLD, other]
        self.run_job()
        self.assertEqual(self.ctx.events, [('would-cross', 'kit:a2'), ('would-cross', 'zed:a2')])
        self.assertEqual(len(self.calls), 4)
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual((self.ctx.events, len(self.calls)), ([], 4))

    def test_a_failed_dry_run_is_only_logged(self):
        self.code = 2
        self.run_job()
        self.assertEqual(self.ctx.events, [('would-cross', 'kit:a2')])
        self.code = OSError('no')
        self.usage['2'] = reading(90, week_in=DAY)
        self.usage['3'] = reading(90, week_in=2 * DAY)
        self.job.deliver = None
        self.write(U.STATE_FILE, {})
        self.run_job()
        self.assertIn('exit -1: OSError', self.log_text())

    def test_the_mode_is_read_at_each_run_so_no_hub_restart_is_needed(self):
        self.run_job()
        self.assertEqual(self.sent, [])
        self.mode = 'normal'
        self.run_job()
        self.assertEqual(len(self.sent), 1)
        self.mode = 'notify'
        self.run_job()
        self.assertEqual(self.ctx.events, [('cross-cleared', 'kit')])
        self.assertIsNone(self.crossing())


class Others(JobBase):
    def test_a_launched_pm_with_no_session_id_recorded_is_not_moved_and_gets_one_push(self):
        self.write('sessions.json', {'pm': {'stem': 'pm-session', 'name': 'pm-session', 'state': 'x.md'}})
        self.write('coordinators.json', {'pm_account': 1})
        self.live = [D.Live('pm-session', 40, CREATED)]
        self.run_job()
        self.assertEqual(self.ctx.events, [('pm-limit', 'pm')])
        self.run_job()
        self.assertEqual(self.ctx.events, [])
        self.assertEqual(self.sent, [])

    def test_a_pm_by_session_id_or_name_is_skipped(self):
        self.write('sessions.json', {'kit': dict(ENTRY)})
        self.resume = {OLD.name: 'pm-sid-9'}            # the PM's id as its --resume value
        self.write('coordinators.json', {'pm_session_id': 'pm-sid-9'})
        self.run_job()
        self.assertEqual(self.sent, [])
        self.write('coordinators.json', {'pm_name': OLD.name})
        self.run_job()
        self.assertEqual(self.sent, [])

    def test_a_placeholder_pm_session_id_matches_nothing(self):
        self.write('coordinators.json', {'pm_session_id': '<kit-coord'})
        self.run_job()
        self.assertEqual(len(self.sent), 1)

    def test_a_stalled_pm_with_no_session_id_recorded_is_pushed_pm_limit(self):
        self.usage['1'] = reading(20)
        self.write('sessions.json', {})
        self.live = [D.Live('pm-session', 40, CREATED)]
        self.stall('pm-session', 40, '1')
        self.run_job()
        self.assertEqual(self.ctx.events, [('pm-limit', 'pm')])

    def test_a_pm_that_is_no_launched_session_gets_one_push_a_window(self):
        self.write('sessions.json', {})
        self.write('coordinators.json', {'pm_session_id': 'desktop-sid', 'pm_account': 1})
        self.live = []
        self.run_job()
        self.assertEqual(self.ctx.events, [('pm-limit', 'pm')])
        self.run_job()
        self.assertEqual((self.ctx.events, self.sent, self.calls), ([], [], []))

    def test_a_session_with_no_entry_is_pushed_and_left_alone(self):
        self.write('sessions.json', {})
        self.live = [D.Live('stray-a1', 50, CREATED)]
        self.run_job()
        self.assertEqual(self.ctx.events, [('unmanaged', 'stray-a1:no-window')])
        self.run_job()
        self.assertEqual((self.ctx.events, self.sent, self.calls), ([], [], []))

    def test_a_new_week_pushes_again(self):
        self.write('sessions.json', {})
        self.live = [D.Live('stray-a1', 50, CREATED)]
        self.run_job()
        self.now += 2 * DAY + 60
        self.usage['1'] = dict(reading(99), updated_at=iso(self.now - 60))
        self.usage['1']['seven_day'] = {'used_percentage': 99, 'resets_at': iso(self.now + 2 * DAY)}
        self.run_job()
        self.assertEqual(self.ctx.events, [('unmanaged', 'stray-a1:no-window')])


class PmJob(JobBase):
    """The launched PM recorded in coordinators.json, on account 1 at 99% of its week."""

    def setUp(self):
        super().setUp()
        self.write('sessions.json', {})
        self.coords = {'pm_session_id': 'pm-sid-1', 'pm_account': 1, 'pm_folder': self.tmp}
        self.write('coordinators.json', self.coords)
        self.pm = D.Live('pm-session', 40, CREATED)
        self.live = [self.pm]

    def crossed(self):
        """The first runs to the start, then launch.py pm-crossover's write."""
        self.run_job()
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.host.written['pm-session'] = NOW + 120
        self.now += 300
        self.run_job()
        self.write('coordinators.json', dict(self.coords, pm_session_id='pm-sid-2', pm_name='pm-a2',
                                             pm_account=2))
        self.new = D.Live('pm-a2', 41, CREATED)
        self.live = [self.pm, self.new]
        self.now += 300

    def test_the_pm_is_asked_then_started_fresh_on_the_target_then_recorded_as_crossed(self):
        self.run_job()
        self.assertEqual(self.ctx.events, [('crossing', 'pm:a2')])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], 'pm')
        self.assertIn('HANDOFF.md', self.sent[0][1])
        self.assertIn('from pm', self.sent[0][1])
        self.assertEqual(self.calls, [])
        c = self.crossing(D.PM_DOC)
        self.assertEqual((c['phase'], c['old_sid'], c['target'], c['old_pid']), (D.ASKED, 'pm-sid-1', '2', 40))
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.host.written['pm-session'] = NOW + 120
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls, [['pm-crossover', '--account', '2', '--name', 'pm-a2', '--state',
                                       self.newest['pm']['state_path']]])
        self.assertEqual(self.saved_at_child['crossings'][D.PM_DOC]['phase'], D.STARTING)
        self.assertEqual(self.saved_at_child['starts'], {D.PM_DOC: [NOW + 300]})
        self.write('coordinators.json', dict(self.coords, pm_session_id='pm-sid-2', pm_name='pm-a2',
                                             pm_account=2))
        self.live = [self.pm, D.Live('pm-a2', 41, CREATED)]
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('crossed', 'pm-a2')])
        self.assertIsNone(self.crossing(D.PM_DOC))
        self.assertEqual(self.doc()['pm_old'], {'name': 'pm-session', 'pid': 40, 'created': CREATED})
        self.now += 300
        self.run_job()
        self.assertEqual((self.ctx.events, len(self.sent), len(self.calls)), ([], 1, 1))

    def test_a_pm_resumed_under_a_new_name_starts_its_successor_once_its_transcript_is_quiet(self):
        proj = os.path.join(self.tmp, 'projects', 'Z--pm')
        os.makedirs(proj)
        path = os.path.join(proj, 'pm-sid-1.jsonl')
        with open(path, 'w', encoding='utf-8') as f:      # first launched as pm-a1, resumed as pm-session
            for title in ('pm-a1', None, 'pm-session'):
                rec = {'type': 'custom-title', 'customTitle': title} if title else {'type': 'user'}
                f.write(json.dumps(rec) + '\n')
        self.host.newest_finder = lambda: H.newest_finder([os.path.dirname(proj)])
        self.run_job()
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.now += 300
        os.utime(path, (self.now - 600,) * 2)
        self.run_job()
        self.assertEqual(self.calls, [['pm-crossover', '--account', '2', '--name', 'pm-a2', '--state',
                                       self.newest['pm']['state_path']]])

    def test_the_old_pm_is_never_pushed_unmanaged_and_its_mark_goes_when_it_ends(self):
        self.crossed()
        self.run_job()
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [])
        self.live = [self.new]
        self.now += 300
        self.run_job()
        self.assertNotIn('pm_old', self.doc())

    def test_no_room_on_tier_one_pushes_once_and_starts_nothing(self):
        self.usage = {'1': reading(99), '2': reading(96), '3': reading(97)}
        self.run_job()
        self.assertEqual(self.ctx.events, [('no-room', 'pm')])
        self.run_job()
        self.assertEqual((self.ctx.events, self.sent, self.calls), ([], [], []))

    def test_no_room_once_ready_clears_the_crossing_and_the_pm_is_asked_again_once_there_is_room(self):
        self.run_job()
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.host.written['pm-session'] = NOW + 120
        self.usage = {'1': reading(99), '2': reading(96), '3': reading(97)}
        self.now += 300
        self.run_job()
        self.assertEqual((self.ctx.events, self.calls), ([('no-room', 'pm')], []))
        self.assertIsNone(self.crossing(D.PM_DOC))
        self.assertNotIn(D.PM_DOC, self.doc()['cleared'])
        self.now += 300
        self.run_job()
        self.assertEqual((self.ctx.events, len(self.sent)), ([], 1))
        self.usage['2'] = dict(reading(20), updated_at=iso(self.now))
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('crossing', 'pm:a2')])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.crossing(D.PM_DOC)['phase'], D.ASKED)

    def test_no_room_once_ready_naming_an_unknown_account_is_pushed_once_across_the_next_trigger(self):
        self.run_job()
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.host.written['pm-session'] = NOW + 120
        self.usage = {'1': reading(99), '2': reading(96), '3': None}
        self.now += 300
        self.run_job()
        self.assertEqual((self.ctx.events, self.calls), ([('no-room', 'pm:unknown:a3')], []))
        self.assertIsNone(self.crossing(D.PM_DOC))
        self.now += 300
        self.run_job()
        self.assertEqual((self.ctx.events, self.calls), ([], []))

    def test_notify_runs_pm_crossover_what_if_and_changes_nothing(self):
        self.mode = 'notify'
        self.run_job()
        self.assertEqual(self.ctx.events, [('would-cross', 'pm:a2')])
        self.assertEqual(self.calls, [['pm-crossover', '--account', '2', '--name', 'pm-a2', '--what-if']])
        self.assertEqual((self.sent, self.doc()['crossings']), ([], {}))

    def test_a_stall_on_full_starts_at_once_with_no_ask_and_no_state_file(self):
        self.mode = 'full'
        self.usage['1'] = reading(20)
        self.stall('pm-session', 40, '1')
        self.run_job()
        self.assertEqual(self.ctx.events, [('stalled', 'pm:a2')])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.calls, [['pm-crossover', '--account', '2', '--name', 'pm-a2']])
        self.assertTrue(self.crossing(D.PM_DOC)['stalled'])

    def test_asked_to_ready_to_stalled_ready_starts_in_the_same_run(self):
        self.mode = 'full'
        self.run_job()
        self.assertEqual(self.crossing(D.PM_DOC)['phase'], D.ASKED)
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.stall('pm-session', 40, '1')
        self.now += 300
        self.run_job()      # two state changes, then the start: no run lost between them
        self.assertEqual([c[0] for c in self.calls], ['pm-crossover'])
        c = self.saved_at_child['crossings'][D.PM_DOC]
        self.assertEqual((c['phase'], c['stalled']), (D.STARTING, True))

    def test_ready_with_no_reading_since_the_last_start_on_the_one_free_account_holds(self):
        rec = self.note(6, NOW - 30)
        self.host.written['pm-session'] = NOW - 600
        c = pm_crossing(D.READY, state_path=rec['state_path'])
        self.write(U.STATE_FILE, {'crossings': {D.PM_DOC: c}, 'landed': {'2': NOW - 30}})
        self.newest = {'pm': rec}
        self.usage = {'1': reading(99), '2': reading(20), '3': reading(96)}
        self.run_job()
        self.assertEqual((self.calls, self.sent, self.ctx.events), ([], [], []))
        self.assertEqual(self.crossing(D.PM_DOC), c)
        self.assertEqual(self.doc().get('asks', {}), {})

    def test_a_stall_on_normal_is_pushed_and_left(self):
        self.usage['1'] = reading(20)
        self.stall('pm-session', 40, '1')
        self.run_job()
        self.assertEqual((self.ctx.events, self.sent, self.calls), ([('stalled', 'pm')], [], []))

    def test_an_unconfirmed_start_fails_the_run_and_a_new_pm_up_and_not_named_is_cross_failed(self):
        self.run_job()
        self.newest = {'pm': self.note(7, NOW + 30)}
        self.host.written['pm-session'] = NOW + 120
        self.now += 300
        self.code = 1
        with self.assertRaises(U.StepFailed):
            self.run_job()
        self.assertEqual(self.crossing(D.PM_DOC)['phase'], D.STARTING)
        self.live = [self.pm, D.Live('pm-a2', 41, CREATED)]
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('cross-failed', 'pm')])
        self.assertIsNone(self.crossing(D.PM_DOC))
        self.assertEqual(self.doc()['cleared'][D.PM_DOC]['account'], '1')

    def test_the_new_name_steps_past_a_taken_one(self):
        self.write('sessions.json', {'kit': dict(ENTRY, account=2, name='pm-a2')})
        self.mode = 'notify'
        self.run_job()
        self.assertEqual(self.calls[0][:5], ['pm-crossover', '--account', '2', '--name', 'pm-a2-2'])

    def test_the_week_readings_are_kept_for_the_burn_rate(self):
        self.usage = {'1': reading(50), '2': reading(20)}
        self.run_job()
        self.usage['1'] = dict(reading(51), updated_at=iso(NOW))
        self.run_job()
        self.run_job()
        self.assertEqual(self.doc()['weeks']['1'], [[NOW - 60, 50], [NOW, 51]])


class SuccStopJob(JobBase):
    """No check-in: the successor stopped, its target marked, sessions.json moved back, another target."""

    START = NOW - D.WAIT_CHECKIN_S - 60

    def succ_stop(self, **fields):
        self.put(crossing(D.SUCC_STOP, new_name=NEW.name, new_pid=NEW.pid, new_created=NEW.created,
                          start_at=self.START, **fields), landed={'2': self.START})
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]

    def todos(self):
        return [c for c in self.calls if c[:2] == ['todos', 'add']]

    def test_stopped_marked_moved_back_then_started_on_another_account(self):
        self.put(crossing(D.STARTED, phase_at=NOW - D.WAIT_CHECKIN_S, start_at=self.START),
                 landed={'2': self.START})
        self.write('sessions.json', {'kit': MOVED})
        self.live = [OLD, NEW]
        self.host.written[NEW.name] = NOW - 600
        self.run_job()
        self.assertEqual(self.calls, [['stop', '--name', NEW.name, '--pid', str(NEW.pid)]])
        self.assertEqual(self.ctx.events, [('no-checkin', 'kit')])
        mtime = os.path.getmtime(os.path.join(self.acct['2'], '.credentials.json'))
        self.assertEqual(self.doc()['signed_out'], {'2': {'start_at': self.START, 'mtime': mtime}})
        self.assertNotIn('2', self.doc()['landed'])
        self.assertEqual((self.crossing()['phase'], self.crossing()['stop_tries']), (D.SUCC_STOP, 1))
        # it ended: sessions.json back to the old session, ready again; account 2 gets its to-do
        self.live = [OLD]
        self.now += 300
        self.run_job()
        (todo,) = self.todos()
        self.assertEqual(todo[todo.index('--title') + 1], 'Sign in account 2')
        self.assertIn(D.SIGNIN_MARK, todo[todo.index('--detail') + 1])
        entry = self.read('sessions.json')['kit']
        self.assertEqual((entry['name'], entry['account']), (OLD.name, 1))
        c = self.crossing()
        self.assertEqual((c['phase'], c['retarget'], c['stop_tries']), (D.READY, True, 0))
        # settled on its note: started on account 3, account 2 left out while it is marked
        rec = self.note(6, NOW - 30)
        doc = self.doc()
        doc['crossings']['kit']['state_path'] = rec['state_path']
        self.write(U.STATE_FILE, doc)
        self.host.written[OLD.name] = NOW - 600
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls[-1], ['handoff', '--session', 'kit', '--account', '3', '--state',
                                          rec['state_path']])
        self.assertEqual(len(self.todos()), 1)
        # the new start on account 3 never checks in either: account 3 is marked too, its own to-do
        new3 = D.Live('kit-coord-a3', 33, CREATED)
        self.live = [OLD, new3]
        self.write('sessions.json', {'kit': dict(ENTRY, account=3, name=new3.name)})
        self.now += 300
        self.run_job()
        self.assertEqual(self.crossing()['phase'], D.STARTED)
        start3 = self.crossing()['start_at']
        self.now += D.WAIT_CHECKIN_S + 60
        self.host.written[new3.name] = self.now - 600
        self.run_job()
        self.assertEqual(self.calls[-1], ['stop', '--name', new3.name, '--pid', str(new3.pid)])
        signed = self.doc()['signed_out']
        self.assertEqual(set(signed), {'2', '3'})
        self.assertEqual((signed['3']['start_at'], self.crossing()['marked']), (start3, start3))
        self.now += 300
        self.run_job()
        todos = self.todos()
        self.assertEqual([t[t.index('--title') + 1] for t in todos], ['Sign in account 2', 'Sign in account 3'])

    def test_a_successor_that_ends_on_its_own_moves_sessions_json_back_from_a_fresh_read(self):
        self.succ_stop()
        self.live = [OLD]
        listed = self.procs

        def procs():            # after the run read sessions.json: moved back by someone
            self.write('sessions.json', {'kit': dict(ENTRY)})
            return listed()
        self.job.procs = procs
        with mock.patch.object(U.handoff, 'record_move') as move:
            self.run_job()
        move.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertEqual((self.crossing()['phase'], self.crossing()['retarget']), (D.READY, True))
        self.job.procs = listed
        self.succ_stop()
        self.live = [OLD]
        self.run_job()
        self.assertEqual(self.read('sessions.json')['kit']['name'], OLD.name)
        self.assertEqual(self.calls, [])

    def test_a_check_in_or_a_write_since_the_run_began_keeps_the_successor(self):
        for late in ('checkin', 'write'):
            self.succ_stop()
            self.host.written[NEW.name] = NOW - 600
            reads = []

            def handoffs(late=late, reads=reads):       # the run's read, then the one before the stop
                reads.append(late)
                if len(reads) == 1:
                    return {}
                if late == 'write':
                    self.host.written[NEW.name] = self.now
                    return {}
                return {'kit': record(6, 'checkin')}
            self.job.handoffs = handoffs
            self.assertIn('kit: stop-new left for the next run', self.run_job().note)
            self.assertEqual(self.calls, [], late)
            self.assertEqual(self.crossing()['phase'], D.SUCC_STOP)

    def test_the_mark_stands_over_runs_until_the_credentials_change(self):
        self.succ_stop()
        self.host.written[NEW.name] = NOW - 10
        self.run_job()
        self.assertEqual(self.ctx.events, [('no-checkin', 'kit')])
        mark = self.doc()['signed_out']
        self.now += 300
        self.host.written[NEW.name] = self.now - 10
        self.run_job()
        self.assertEqual((self.doc()['signed_out'], self.ctx.events), (mark, []))
        self.assertEqual(len(self.todos()), 1)
        doc = self.doc()
        doc['crossings'] = {}
        self.write(U.STATE_FILE, doc)
        self.live = [OLD]
        self.now += 300
        self.run_job()
        self.assertEqual(self.doc()['signed_out'], mark)
        self.assertEqual(self.crossing()['target'], '3')            # account 2 is no target while marked
        path = os.path.join(self.acct['2'], '.credentials.json')
        os.utime(path, (mark['2']['mtime'] + 100,) * 2)
        self.now += 300
        self.run_job()
        self.assertEqual((self.doc()['signed_out'], self.doc()['signin_todos']), ({}, {}))
        self.assertIn('account 2: its credentials changed: the no-checkin mark dropped', self.log_text())

    def test_a_sign_in_while_the_crossing_still_holds_drops_the_mark_for_good(self):
        path = os.path.join(self.acct['2'], '.credentials.json')
        for hold in ('writes', 'backoff'):
            self.calls[:] = []
            if hold == 'writes':
                self.succ_stop()
                self.host.written[NEW.name] = self.now - 10
            else:
                self.succ_stop(stop_tries=1, stop_retry_at=self.now + 7200)
                self.host.written[NEW.name] = self.now - 600
            self.run_job()
            self.now += 300
            self.host.written[NEW.name] = self.now - (10 if hold == 'writes' else 600)
            self.run_job()
            self.assertEqual((len(self.todos()), self.crossing()['marked']), (1, self.START), hold)
            os.utime(path, (os.path.getmtime(path) + 100,) * 2)
            for _ in range(2):
                self.now += 300
                self.host.written[NEW.name] = self.now - (10 if hold == 'writes' else 600)
                self.run_job()
                self.assertEqual((self.doc()['signed_out'], self.doc()['signin_todos']), ({}, {}), hold)
                self.assertEqual(len(self.todos()), 1, hold)
                self.assertEqual(self.crossing()['phase'], D.SUCC_STOP, hold)
            self.assertNotIn(['stop', '--name', NEW.name, '--pid', str(NEW.pid)], self.calls, hold)

    def test_an_unreadable_successor_transcript_holds_and_none_found_stops(self):
        written = self.host.written

        def finder(name):
            if name == NEW.name:
                raise OSError('locked')
            return written.get(name)
        self.succ_stop()
        self.host.newest_finder = lambda: finder
        self.run_job()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.ctx.events, [('no-checkin', 'kit')])
        self.assertEqual(self.crossing()['phase'], D.SUCC_STOP)
        self.assertIn("its successor's transcript could not be read", self.log_text())
        del self.host.newest_finder         # readable, none found under its name: stopped
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls[-1], ['stop', '--name', NEW.name, '--pid', str(NEW.pid)])


class SignIns(JobBase):
    def todos(self):
        return [c for c in self.calls if c[:2] == ['todos', 'add']]

    def test_an_ended_login_gets_one_urgent_to_do_with_its_login_command(self):
        fakes.sign_in(self.acct['2'], signed=False)
        self.run_job()
        self.run_job()
        (todo,) = self.todos()
        self.assertEqual(todo[:3], ['todos', 'add', '--urgent'])
        command = todo[todo.index('--command') + 1]
        self.assertEqual(command, U.A.login_command(self.acct['2'], self.tmp))
        self.assertIn('claude auth login', command)
        self.assertIn('login ended', todo[todo.index('--detail') + 1])
        self.assertEqual(todo[todo.index('--from') + 1], U.NAME)
        self.assertEqual(self.crossing()['target'], '3')
        self.assertEqual(self.doc()['signin_todos'], {'2': 'ended'})

    def test_a_host_with_no_login_command_gets_its_to_do_without_one(self):
        fakes.sign_in(self.acct['2'], signed=False)
        with mock.patch.object(U.A, 'login_command', return_value=None):
            self.run_job()
        (todo,) = self.todos()
        self.assertNotIn('--command', todo)
        self.assertIn("host's own sign-in", todo[todo.index('--detail') + 1])
        self.assertEqual(todo[todo.index('--from') + 1], U.NAME)
        self.assertEqual(self.doc()['signin_todos'], {'2': 'ended'})

    def test_a_login_ending_within_the_lead_gets_one_and_a_failed_post_is_tried_again(self):
        fakes.sign_in(self.acct['3'], ends_ms=(NOW + D.LOGIN_LEAD_S + 60) * 1000)
        self.run_job()
        self.assertEqual(self.todos(), [])
        fakes.sign_in(self.acct['3'], ends_ms=(NOW + 2 * DAY) * 1000)
        self.code = 1
        self.run_job()
        self.assertEqual(len(self.todos()), 1)
        self.assertEqual(self.doc()['signin_todos'], {})
        self.code = 0
        self.run_job()
        self.assertEqual(len(self.todos()), 2)
        self.assertIn('login ends ' + D.when(NOW + 2 * DAY), self.todos()[-1][self.todos()[-1].index('--detail') + 1])
        self.run_job()
        self.assertEqual(len(self.todos()), 2)

    def test_a_login_crossing_cleared_by_a_stop_reply_is_kept_over_runs_until_the_login_ends(self):
        end = NOW + 2 * 3600
        fakes.sign_in(self.acct['1'], ends_ms=end * 1000)
        self.usage['1'] = reading(20)
        self.run_job()
        (to, text), = self.sent
        self.assertIn("account's login ends %s" % D.when(end), text)
        self.assertEqual(self.crossing()['login_end'], end)
        self.newest = {'kit': record(6, 'stop')}
        for _ in range(2):
            self.now += 300
            self.run_job()
            self.assertEqual(self.doc()['cleared'], {'kit': {'login': {'account': '1', 'end': end}}})
            self.assertIsNone(self.crossing())
        self.assertEqual(len(self.sent), 1)
        self.now = end + 60
        self.run_job()
        self.assertEqual(self.doc()['cleared'], {})


class Claims(JobBase):
    def test_a_crossing_claims_its_key_until_it_goes_quiet_too_long(self):
        self.put(crossing(D.STARTED, phase_at=NOW - U.CLAIM_TTL_S + 1))
        self.assertEqual(U.claims(self.load(), NOW), {'kit'})
        self.put(crossing(D.STARTED, phase_at=NOW - U.CLAIM_TTL_S))
        self.assertEqual(U.claims(self.load(), NOW), set())
        self.assertEqual(set(U.open_crossings(self.load())), {'kit'})      # open at any age

    def test_no_file_claims_nothing(self):
        self.assertEqual(U.claims(self.load(), NOW), set())

    def test_a_bad_file_raises(self):
        with open(os.path.join(self.state, U.STATE_FILE), 'w') as f:
            f.write('nope')
        with self.assertRaises(LaunchError):
            U.claims(self.load(), NOW)
        with self.assertRaises(LaunchError):
            U.open_crossings(self.load())


class Make(JobBase):
    def sources(self):
        class S(object):
            home = self.tmp
            push = None
            handoffs = None
        return S()

    def test_it_needs_a_state_dir(self):
        with mock.patch.object(lsettings, 'load', lambda home=None: lsettings.Settings({}, home=home)):
            self.assertIsNone(U.make(self.sources()))

    def test_it_needs_the_hosts_watcher_readers(self):
        with mock.patch.object(lsettings, 'load', lambda home=None: self.load()), \
                mock.patch.object(U.session_watch, 'host_module', side_effect=ImportError('x')):
            self.assertIsNone(U.make(self.sources()))

    def test_it_runs_before_coord_restart_every_five_minutes(self):
        with mock.patch.object(lsettings, 'load', lambda home=None: self.load()), \
                mock.patch.object(U.session_watch, 'host_module', return_value=self.host):
            job = U.make(self.sources())
        self.assertEqual((job.name, job.every_s, job.first_s), (U.NAME, 300, U.FIRST_S))
        self.assertLess(U.FIRST_S, C.FIRST_S)

    def test_a_written_or_uncertain_try_counts_as_delivered_and_no_other(self):
        class Delivery(object):
            state = None

            def deliver(inner, name, text):
                inner.to = name
                return push.Sent(inner.state, name, None, False)
        s = self.sources()
        s.push = Delivery()
        with mock.patch.object(lsettings, 'load', lambda home=None: self.load()), \
                mock.patch.object(U.session_watch, 'host_module', return_value=self.host):
            job = U.make(s)
        for state, delivered in ((push.WRITTEN, True), (push.UNCERTAIN, True), (push.NOT_WRITTEN, False),
                                 (push.NO_SESSION, False)):
            s.push.state = state
            self.assertEqual(job.run.deliver(OLD.name, 'x'), delivered, state)
        self.assertEqual(s.push.to, OLD.name)
        s.push = None
        self.assertFalse(job.run.deliver(OLD.name, 'x'))

    def test_no_push_worker_delivers_nothing_and_a_hub_with_no_read_skips(self):
        s = self.sources()
        with mock.patch.object(lsettings, 'load', lambda home=None: self.load()), \
                mock.patch.object(U.session_watch, 'host_module', return_value=self.host):
            job = U.make(s)
        self.assertIsInstance(job.run(jobs.Ctx(threading.Event(), lambda *a: None)), jobs.Skip)


DEEP = 'deep-net-race'
DEEP_OLD = D.Live(DEEP, 31, CREATED)
DEEP_NEW = D.Live(DEEP + '-a2', 41, CREATED)
CONS = D.Live('consultant-alpha', 51, CREATED)
CONS_NEW = D.Live('consultant-alpha', 61, '2027-01-02T00:00:00')


def session(kind=UL.DEEP, live=DEEP_OLD, account='1'):
    key = live.name if kind == UL.CONSULTANT else DEEP
    return UL.Session(kind, key, live.name, live.pid, live.created, account, 'opus[1m]', 'xhigh', 500000, 'Z:/r',
                      False, 'kit-coord-a1', 'Z:/r/brief.md', 'Z:/t/notes.md', 'net-race', None, None)


def ucrossing(phase, kind=UL.DEEP, old=DEEP_OLD, **fields):
    c = {'kind': kind, 'phase': phase, 'phase_at': NOW - 60, 'asked_at': NOW - 120, 'account': '1',
         'target': '2', 'old_name': old.name, 'old_pid': old.pid, 'old_created': old.created, 'delivered': True}
    c.update(fields)
    return c


def udecide(cross=None, live=(DEEP_OLD,), sess=None, files=None, starts=None, mode='normal', accounts=ACCOUNTS,
            stall=None, quiet=None, key=DEEP, landed=None, quiet_new=None):
    return D.decide_unlisted(key, sess, cross, list(live), stall, quiet, accounts, starts or {}, {'1': 1},
                             landed or {}, mode, NOW, files=files, quiet_new=quiet_new)


class DecideUnlisted(unittest.TestCase):
    def test_a_session_at_99_of_its_week_is_asked(self):
        d = udecide(sess=session())
        self.assertEqual((d.action, d.target, d.word, d.detail), (D.ASK, '2', 'crossing', DEEP + ':a2'))

    def test_a_successors_own_account_is_never_its_target(self):
        accounts = {'1': on(20, week_in=DAY), '2': HOT, '3': on(20, week_in=3 * DAY)}
        d = udecide(live=(DEEP_NEW,), sess=session(live=DEEP_NEW, account='2'), accounts=accounts)
        self.assertEqual((d.action, d.target), (D.ASK, '1'))

    def test_several_processes_of_its_key_hold(self):
        self.assertEqual(udecide(live=(DEEP_OLD, DEEP_NEW), sess=session()).action, D.HOLD)

    def test_asked_moves_on_only_on_a_ready_file_written_after_the_ask(self):
        c = ucrossing(D.ASKED)
        self.assertEqual(udecide(c, files={'ready': NOW - 200}).action, D.HOLD)
        d = udecide(c, files={'ready': NOW - 30})
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.READY))

    def test_asked_clears_when_the_week_reset(self):
        d = udecide(ucrossing(D.ASKED), accounts={'1': on(50), '2': on(20)})
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_ready_waits_for_the_note_and_quiet_then_a_deep_worker_starts_and_a_consultant_stops_first(self):
        c = ucrossing(D.READY)
        self.assertEqual(udecide(c, files={'note': None}, quiet=600).action, D.HOLD)
        self.assertEqual(udecide(c, files={'note': NOW - 30}, quiet=10).action, D.HOLD)
        d = udecide(c, files={'note': NOW - 30}, quiet=600)
        self.assertEqual((d.action, d.target), (D.START, '2'))
        d = udecide(ucrossing(D.READY, UL.CONSULTANT, CONS), live=(CONS,), files={'note': NOW - 30}, quiet=600,
                    key=CONS.name)
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STOP_FIRST))

    def test_ready_with_no_room_only_for_the_last_start_there_holds_quietly_until_the_bound(self):
        ready = dict(cross=ucrossing(D.READY), files={'note': NOW - 30}, quiet=600,
                     accounts={'1': HOT, '2': on(20, age=D.WAIT_READY_S + 120)})
        d = udecide(landed={'2': NOW - D.WAIT_READY_S + 1}, **ready)
        self.assertEqual((d.action, d.word, d.note),
                         (D.HOLD, None, 'waiting for a reading of account 2 since the last start there'))
        d = udecide(landed={'2': NOW - D.WAIT_READY_S}, **ready)
        self.assertEqual((d.action, d.word, d.detail), (D.HOLD, 'no-room', DEEP + ':unknown:a2'))

    def test_stop_first_stops_the_old_consultant_then_starts_it_with_nothing_live(self):
        c = ucrossing(D.STOP_FIRST, UL.CONSULTANT, CONS)
        self.assertEqual(udecide(c, live=(CONS,), key=CONS.name).action, D.STOP_OLD)
        d = udecide(c, live=(), key=CONS.name)
        self.assertEqual((d.action, d.phase, d.fields), (D.ADVANCE, D.READY, {'stopped': True}))
        d = udecide(ucrossing(D.READY, UL.CONSULTANT, CONS, stopped=True), live=(), key=CONS.name)
        self.assertEqual((d.action, d.target), (D.START, '2'))
        d = udecide(ucrossing(D.READY, UL.CONSULTANT, CONS, stopped=True), live=(CONS_NEW,), key=CONS.name)
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_a_stopped_consultant_at_its_cap_starts_back_home_and_the_machine_cap_holds(self):
        c = ucrossing(D.READY, UL.CONSULTANT, CONS, stopped=True)
        d = udecide(c, live=(), starts={CONS.name: [NOW - 60] * D.KEY_CAP}, key=CONS.name)
        self.assertEqual((d.action, d.target, d.fields), (D.START, '1', {'back_home': 'its cap'}))
        machine = {CONS.name: [NOW - 60] * D.KEY_CAP, 'other': [NOW - 60] * (D.MACHINE_CAP - D.KEY_CAP)}
        d = udecide(c, live=(), starts=machine, key=CONS.name)
        self.assertEqual((d.action, d.word, d.detail, d.mark), (D.HOLD, 'cross-failed', CONS.name, 'cap'))

    def test_a_stopped_consultant_with_no_room_starts_back_home_after_the_landed_wait(self):
        c = ucrossing(D.READY, UL.CONSULTANT, CONS, stopped=True)
        full = {'1': HOT, '2': on(99)}
        d = udecide(c, live=(), accounts=full, key=CONS.name)
        self.assertEqual((d.action, d.target, d.fields), (D.START, '1', {'back_home': 'no room'}))
        waiting = {'1': HOT, '2': on(20, age=D.WAIT_READY_S + 120)}
        d = udecide(c, live=(), accounts=waiting, landed={'2': NOW - 60}, key=CONS.name)
        self.assertEqual((d.action, d.word), (D.HOLD, None))
        out = {'1': C.AccountState(False, reading(99), None, 'login ended'), '2': on(99)}
        d = udecide(c, live=(), accounts=out, key=CONS.name)
        self.assertEqual((d.action, d.word, d.mark), (D.HOLD, 'cross-failed', 'signin:a1'))

    def test_a_consultant_back_home_up_clears_or_fails_and_not_up_fails_after_the_wait(self):
        c = ucrossing(D.STARTING, UL.CONSULTANT, CONS, stopped=True, new_name=CONS.name, back_home='no room')
        d = udecide(c, live=(CONS_NEW,), key=CONS.name)
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))
        d = udecide(dict(c, back_home='signed in again'), live=(CONS_NEW,), key=CONS.name)
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))
        self.assertEqual(udecide(c, live=(), key=CONS.name).action, D.HOLD)
        d = udecide(dict(c, phase_at=NOW - D.START_WAIT_S), live=(), key=CONS.name)
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-failed'))

    def test_a_stop_first_refused_too_often_gives_up_and_is_remembered(self):
        c = ucrossing(D.STOP_FIRST, UL.CONSULTANT, CONS, stop_tries=D.STOP_TRIES)
        d = udecide(c, live=(CONS,), key=CONS.name)
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))
        self.assertEqual(d.fields, {'account': '1', 'reset': NOW + 2 * DAY})

    def test_a_consultant_successor_checks_in_or_is_left_running(self):
        c = ucrossing(D.STARTED, UL.CONSULTANT, CONS, new_name=CONS.name, start_at=NOW - 100, stopped=True)
        d = udecide(c, live=(CONS_NEW,), files={'checkin': NOW - 10}, key=CONS.name)
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'crossed', CONS.name))
        self.assertEqual(udecide(c, live=(CONS_NEW,), files={'checkin': NOW - 200}, key=CONS.name).action, D.HOLD)
        late = dict(c, phase_at=NOW - D.WAIT_CHECKIN_S)
        d = udecide(late, live=(CONS_NEW,), key=CONS.name)
        self.assertEqual((d.action, d.phase, d.fields['new_pid']), (D.ADVANCE, D.SUCC_STOP, CONS_NEW.pid))
        self.assertEqual(udecide(c, live=(), key=CONS.name).word, 'cross-failed')

    def test_a_consultant_signed_in_again_after_its_stop_starts_back_home(self):
        c = ucrossing(D.READY, UL.CONSULTANT, CONS, stopped=True, login_end=NOW + 7200)
        d = udecide(c, live=(), accounts={'1': ending(20, 30 * DAY), '2': on(20)}, key=CONS.name)
        self.assertEqual((d.action, d.target, d.fields), (D.START, '1', {'back_home': 'signed in again'}))
        d = udecide(c, live=(), accounts={'1': ending(20, 7200), '2': on(20)}, key=CONS.name)
        self.assertEqual((d.action, d.target), (D.START, '2'))

    def test_a_consultant_signed_in_again_before_its_stop_is_not_stopped(self):
        c = ucrossing(D.STOP_FIRST, UL.CONSULTANT, CONS, login_end=NOW + 7200)
        d = udecide(c, live=(CONS,), accounts={'1': ending(20, 30 * DAY), '2': on(20)}, key=CONS.name)
        self.assertEqual((d.action, d.word), (D.CLEAR, 'cross-cleared'))

    def test_an_unlisted_successor_with_no_checkin_is_stopped_and_its_session_ready_again(self):
        c = ucrossing(D.SUCC_STOP, new_name=DEEP_NEW.name, new_pid=DEEP_NEW.pid, new_created=DEEP_NEW.created,
                      start_at=NOW - D.WAIT_CHECKIN_S - 60)
        live = (DEEP_OLD, DEEP_NEW)
        for quiet_new in (D.QUIET_S, None):
            d = udecide(c, live=live, quiet_new=quiet_new)
            self.assertEqual((d.action, d.word), (D.STOP_NEW, 'no-checkin'))
        self.assertEqual(udecide(c, live=live, quiet_new=1).action, D.HOLD)
        d = udecide(c, live=live, files={'checkin': NOW - 10})
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STOPPING))
        d = udecide(c, live=(DEEP_OLD,))
        self.assertEqual((d.action, d.phase, d.fields['retarget']), (D.ADVANCE, D.READY, True))
        self.assertEqual(udecide(c, live=(DEEP_NEW,)).word, 'crossed')
        ready = ucrossing(D.READY, retarget=True)
        d = udecide(ready, files={'note': NOW - 30}, quiet=600, accounts={'1': HOT, '2': signed_out(D.SIGNIN_MARK)})
        self.assertEqual((d.action, d.word, d.detail), (D.CLEAR, 'no-room', DEEP + ':signin:a2'))

    def test_a_consultant_successor_gone_in_succ_stop_is_ready_again_still_stopped(self):
        c = ucrossing(D.SUCC_STOP, UL.CONSULTANT, CONS, stopped=True, new_name=CONS.name, new_pid=CONS_NEW.pid,
                      new_created=CONS_NEW.created, start_at=NOW - D.WAIT_CHECKIN_S - 60)
        self.assertEqual(udecide(c, live=(CONS_NEW,), key=CONS.name).action, D.STOP_NEW)
        self.assertEqual(udecide(c, live=(CONS_NEW,), key=CONS.name, quiet_new=D.UNREADABLE).action, D.HOLD)
        d = udecide(dict(c, stop_tries=D.STOP_TRIES), live=(CONS_NEW,), key=CONS.name)
        self.assertEqual((d.action, d.word, d.remember), (D.CLEAR, 'cross-failed', True))
        self.assertIn('the successor is left running in its place', d.note)
        self.assertNotIn('old session stays', d.note)
        d = udecide(c, live=(), key=CONS.name)
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.READY))
        d = udecide(dict(c, phase=D.READY, retarget=True), live=(), key=CONS.name,
                    accounts={'1': HOT, '2': signed_out(D.SIGNIN_MARK)})
        self.assertEqual((d.action, d.target, d.fields), (D.START, '1', {'back_home': 'no room'}))

    def test_a_deep_successor_checked_in_stops_the_old_one(self):
        c = ucrossing(D.STARTED, new_name=DEEP_NEW.name, start_at=NOW - 100)
        live = (DEEP_OLD, DEEP_NEW)
        self.assertEqual(udecide(c, live=live, files={'checkin': NOW - 200}).action, D.HOLD)
        d = udecide(c, live=live, files={'checkin': NOW - 10})
        self.assertEqual((d.action, d.phase), (D.ADVANCE, D.STOPPING))
        self.assertEqual(udecide(dict(c, phase=D.STOPPING), live=live).action, D.STOP_OLD)

    def test_notify_drops_an_asked_crossing_and_leaves_a_stopped_one(self):
        self.assertEqual(udecide(ucrossing(D.ASKED), mode='notify').action, D.CLEAR)
        c = ucrossing(D.READY, UL.CONSULTANT, CONS, stopped=True)
        self.assertEqual(udecide(c, live=(), mode='notify', key=CONS.name).action, D.HOLD)

    def test_an_unmanaged_detail_keeps_its_reason_whole_within_64_characters(self):
        self.assertEqual(U.unmanaged_detail('stray-a1', UL.NO_WINDOW), 'stray-a1:no-window')
        d = U.unmanaged_detail('x' * 80, UL.UNKNOWN_ACCOUNT)
        self.assertEqual((len(d), d.endswith(':' + UL.UNKNOWN_ACCOUNT)), (64, True))


class Unlisted(JobBase):
    """Deep-workers and consultants launch.py started, with no sessions.json entry, read from
    their windows; account 1 at 99% of its week, account 2's week resets first."""

    def setUp(self):
        super().setUp()
        self.write('sessions.json', {})
        self.temp = os.path.join(self.tmp, 'agent-temp')
        self.repo = os.path.join(self.tmp, 'alpha')
        self.brief = os.path.join(self.repo, 'brief.md')
        self.notes = os.path.join(self.temp, 'consultant-alpha', 'notes.md')
        self.windows = {}
        self.live = []

    def open(self, live, role, agent, prompt, account, effort, autocompact):
        cmd = window.session_command(live.name, prompt, agent=agent, model='opus[1m]', effort=effort,
                                     autocompact=autocompact)
        self.windows[live.pid] = window.script(live.name, role, self.repo, cmd, config_dir=self.acct[account],
                                               agent_temp=self.temp)
        self.live.append(live)

    def deep(self, live=DEEP_OLD, account='1', predecessor=None):
        fields = dict(name=live.name, requester='kit-coord-a1', brief=self.brief, pm='the PM')
        prompt = (lstart.DEEP_SUCCESSOR_PROMPT % dict(fields, predecessor=predecessor, state='x.md')
                  if predecessor else lstart.DEEP_PROMPT % fields)
        self.open(live, window.DEEP_WORKER, 'pm-kit:deep-worker', prompt, account, 'xhigh', 500000)

    def consultant(self, live=CONS, account='1'):
        prompt = lstart.CONSULTANT_PROMPT % dict(name=live.name, repo_path=self.repo, notes=self.notes, pm='the PM')
        self.open(live, window.CONSULTANT, 'pm-kit:consultant', prompt, account, 'high', 300000)

    def procs(self):
        """Each live session's claude.exe and, when it has one, its window's powershell.exe."""
        rows = []
        for l in self.live:
            rows.append({'Name': 'claude.exe', 'ProcessId': l.pid, 'ParentProcessId': l.pid + 1,
                         'Created': l.created, 'CommandLine': "claude --remote-control '%s' -n '%s' 'x'"
                                                              % (l.name, l.name)})
            if l.pid in self.windows:
                rows.append({'Name': 'powershell.exe', 'ProcessId': l.pid + 1, 'ParentProcessId': 1,
                             'CommandLine': 'powershell.exe -NoExit -EncodedCommand %s'
                                            % window.encode(self.windows[l.pid])})
        return rows

    def touch(self, path, at):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('x')
        os.utime(path, (at, at))

    def parse(self, argv):
        """The child's arguments as launch.py reads them: the job's argv is launch.py's contract."""
        return inproc.load_tool('launch').parser().parse_args(argv)

    def test_a_deep_worker_is_asked_then_its_successor_started_on_the_target_then_it_is_stopped(self):
        self.deep()
        self.run_job()
        folder = os.path.join(self.temp, U.HANDOFF_FOLDER, DEEP)
        ready, checkin, note = (os.path.join(folder, f) for f in (U.READY_FILE, U.CHECKIN_FILE, U.DEEP_STATE))
        c = self.crossing(DEEP)
        self.assertEqual((c['kind'], c['phase'], c['account'], c['target'], c['ready'], c['checkin'],
                          c['state_path']), (UL.DEEP, D.ASKED, '1', '2', ready, checkin, note))
        self.assertTrue(os.path.isdir(folder))
        (to, text), = self.sent
        self.assertEqual(to, DEEP)
        for part in (ready, note, 'account 2'):
            self.assertIn(part, text)
        self.assertEqual(self.ctx.events, [('crossing', DEEP + ':a2')])
        self.assertEqual(self.doc()['asks'], {DEEP: [NOW]})
        # it checkpoints: its state note, then its ready file, and goes quiet
        self.touch(note, NOW + 100)
        self.touch(ready, NOW + 110)
        self.host.written[DEEP] = NOW + 120
        self.now += 300
        self.run_job()
        argv = self.calls[-1]
        self.assertEqual(argv, ['deep', '--repo-path', self.repo, '--brief', self.brief, '--requester',
                                'kit-coord-a1', '--slug', 'net-race', '--account', '2', '--model', 'opus[1m]',
                                '--effort', 'xhigh', '--autocompact', '500000', '--predecessor', DEEP,
                                '--state', note, '--checkin', checkin, '--force'])
        args = self.parse(argv)
        self.assertEqual((args.cmd, args.account, args.predecessor, args.state, args.checkin, args.force),
                         ('deep', '2', DEEP, note, checkin, True))
        saved = self.saved_at_child
        self.assertEqual((saved['crossings'][DEEP]['phase'], saved['crossings'][DEEP]['new_name']),
                         (D.STARTING, DEEP_NEW.name))
        self.assertEqual((saved['starts'], saved['landed']), ({DEEP: [NOW + 300]}, {'2': NOW + 300}))
        # launch.py deep did it: the successor runs on account 2
        self.deep(DEEP_NEW, '2', predecessor=DEEP)
        self.now += 300
        self.assertIsInstance(self.run_job(), jobs.Skip)
        self.assertEqual(self.crossing(DEEP)['phase'], D.STARTED)
        self.touch(checkin, self.now + 10)
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls[-1], ['stop', '--name', DEEP, '--successor', DEEP_NEW.name, '--pid', '31'])
        self.live = [DEEP_NEW]
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('crossed', DEEP_NEW.name)])
        self.assertIsNone(self.crossing(DEEP))
        self.assertEqual((len(self.sent), len(self.calls)), (1, 2))

    def test_a_recycled_session_of_the_key_counts_as_live_so_the_crossing_holds(self):
        self.deep()
        self.live.append(D.Live(DEEP + '-a2-r1', 77, CREATED))    # <key>-a<N>-r<k>: lookup.of_stem
        self.run_job()
        self.assertEqual((self.sent, self.calls, self.crossing(DEEP)), ([], [], None))

    def test_a_consultant_is_stopped_first_then_started_again_under_its_own_name(self):
        self.consultant()
        self.run_job()
        c = self.crossing(CONS.name)
        self.assertEqual((c['kind'], c['state_path']), (UL.CONSULTANT, self.notes))
        (to, text), = self.sent
        self.assertEqual(to, CONS.name)
        for part in (self.notes, c['ready'], 'account 2'):
            self.assertIn(part, text)
        self.touch(self.notes, NOW + 100)
        self.touch(c['ready'], NOW + 110)
        self.host.written[CONS.name] = NOW + 120
        self.now += 300
        self.run_job()
        self.assertEqual(self.calls, [['stop', '--name', CONS.name, '--pid', '51']])
        self.assertEqual(self.saved_at_child['crossings'][CONS.name]['phase'], D.STOP_FIRST)
        self.live = []                  # launch.py stop did it
        self.now += 300
        self.run_job()
        argv = self.calls[-1]
        self.assertEqual(argv, ['consultant', '--repo-path', self.repo, '--repo', 'alpha', '--account', '2',
                                '--model', 'opus[1m]', '--effort', 'high', '--autocompact', '300000',
                                '--notes-path', self.notes, '--checkin', c['checkin'], '--force'])
        args = self.parse(argv)
        self.assertEqual((args.cmd, args.repo, args.notes_path, args.checkin), ('consultant', 'alpha', self.notes,
                                                                               c['checkin']))
        self.assertEqual(self.saved_at_child['crossings'][CONS.name]['new_name'], CONS.name)
        self.consultant(CONS_NEW, '2')
        self.now += 300
        self.run_job()
        self.assertEqual(self.crossing(CONS.name)['phase'], D.STARTED)
        self.touch(c['checkin'], self.now + 10)
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('crossed', CONS.name)])
        self.assertIsNone(self.crossing(CONS.name))
        self.assertEqual((len(self.sent), len(self.calls)), (1, 2))

    def test_a_stall_path_start_never_hands_on_an_earlier_crossings_state_note(self):
        self.mode = 'full'
        self.usage['1'] = reading(50)
        folder = os.path.join(self.temp, U.HANDOFF_FOLDER, DEEP)
        files = [os.path.join(folder, f) for f in (U.READY_FILE, U.CHECKIN_FILE, U.DEEP_STATE)]
        for path in files:              # left by an earlier crossing of the key, before this ask
            self.touch(path, NOW - DAY)
        note = files[2]
        self.deep()
        self.stall(DEEP, DEEP_OLD.pid, '1')
        self.run_job()
        self.assertEqual(self.calls, [['stop', '--name', DEEP, '--pid', '31']])
        self.assertEqual(self.saved_at_child['crossings'][DEEP]['phase'], D.STALL_STOP)
        for path in files:
            self.assertFalse(os.path.exists(path), path)
            self.assertEqual(os.path.getmtime(path + '.prev'), NOW - DAY, path)
        self.live = []                  # launch.py stop did it
        self.now += 300
        self.run_job()
        args = self.parse(self.calls[-1])
        self.assertEqual((args.cmd, args.predecessor, args.state), ('deep', DEEP, note))
        self.assertFalse(os.path.exists(note))      # the successor finds no note, as its prompt allows for

    def test_a_consultant_successor_that_exits_after_it_is_up_fails_and_is_never_started_again(self):
        self.consultant()
        self.run_job()
        c = self.crossing(CONS.name)
        self.touch(self.notes, NOW + 100)
        self.touch(c['ready'], NOW + 110)
        self.host.written[CONS.name] = NOW + 120
        self.now += 300
        self.run_job()                  # stop first
        self.live = []
        self.now += 300
        self.run_job()                  # the start
        self.consultant(CONS_NEW, '2')
        self.now += 300
        self.run_job()
        self.assertEqual(self.crossing(CONS.name)['phase'], D.STARTED)
        self.live = []                  # the successor exits before its check-in
        self.now += 300
        self.run_job()
        self.assertEqual(self.ctx.events, [('cross-failed', CONS.name)])
        self.assertIsNone(self.crossing(CONS.name))
        calls = len(self.calls)
        self.now += 300
        self.run_job()
        self.assertEqual((len(self.calls), self.doc()['crossings']), (calls, {}))

    def test_a_crossing_dropped_before_its_stop_tells_the_session_to_resume(self):
        self.deep()
        self.run_job()
        self.now += 300
        self.usage['1'] = reading(50, age=-240)     # a minute old at the next run, the week reset
        self.run_job()
        self.assertEqual(self.ctx.events, [('cross-cleared', DEEP)])
        self.assertEqual(self.sent[-1], (DEEP, U.RESUME))
        self.assertIsNone(self.crossing(DEEP))

    def test_notify_dry_runs_the_start_and_the_stop_and_changes_nothing(self):
        self.mode = 'notify'
        self.consultant()
        self.run_job()
        self.assertEqual(self.ctx.events, [('would-cross', CONS.name + ':a2')])
        self.assertEqual(self.calls[0][-3:], ['--force', '--plan', '--replace'])
        self.assertEqual(self.parse(self.calls[0]).plan, True)
        self.assertEqual(self.calls[1], ['stop', '--name', CONS.name, '--pid', '51', '--dry-run'])
        self.assertEqual((self.sent, self.doc()['crossings']), ([], {}))

    def test_every_session_never_crossed_is_pushed_and_noted_with_its_reason(self):
        coord = D.Live('alpha-coord-a1', 71, CREATED)
        cmd = window.session_command(coord.name, 'hi', agent='pm-kit:coordinator')
        self.windows[coord.pid] = window.script(coord.name, 'coordinator', self.repo, cmd,
                                                config_dir=self.acct['1'])
        self.live.append(coord)
        self.deep()
        self.deep(D.Live(DEEP, 81, CREATED))     # two of one key: which one would cross is unknown
        self.live.append(D.Live('stray-a1', 91, CREATED))
        result = self.run_job()
        self.assertEqual(sorted(self.ctx.events), [('unmanaged', 'alpha-coord-a1:other-role'),
                                                   ('unmanaged', DEEP + ':several'),
                                                   ('unmanaged', 'stray-a1:no-window')])
        self.assertIn('never crossed: alpha-coord-a1 (other-role), %s (several), stray-a1 (no-window)' % DEEP,
                      result.note)
        self.assertEqual((self.sent, self.calls, self.doc()['crossings']), ([], [], {}))

    def test_a_session_whose_key_is_a_sessions_json_key_is_never_crossed(self):
        self.write('sessions.json', {DEEP: dict(ENTRY, stem='nomatch', name='nomatch-a1')})
        self.deep()
        self.run_job()
        self.assertEqual(self.ctx.events, [('unmanaged', DEEP + ':key-taken')])
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
