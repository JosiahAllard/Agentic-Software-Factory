"""kitlib.hubjobs.session_watch: kitlib.pmwatch's checks as a hub timed job."""
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from kitlib import pmwatch as W
from kitlib.hubjobs import session_watch as SW
from kitlib.hubsite import jobs, push

T0 = 1_800_000_000.0


class FakeHost(object):
    PRELOAD = ()

    def __init__(self, alerts):
        self.alerts = alerts
        self.mtimes = {}
        self.broken = False

    def default_alerts_dir(self):
        return self.alerts

    def newest_finder(self):
        def newest(name):
            if self.broken:
                raise OSError('transcripts unreadable')
            return self.mtimes.get(name)
        return newest

    def rc_records(self, dirs):
        return []


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.alerts = os.path.join(self.dir, 'alerts')
        os.makedirs(self.alerts)
        self.sessions = os.path.join(self.dir, 'sessions.json')
        with open(self.sessions, 'w', encoding='utf-8') as f:
            json.dump({'a': {'name': 'coord-a', 'repo': 'kit'},
                       'c': {'name': 'coord-c', 'repo': 'kit', 'agent': 'x'}}, f)
        self.state = os.path.join(self.dir, 'state.json')
        self.cfg = {'sessions_file': self.sessions, 'state_file': self.state}
        self.host = FakeHost(self.alerts)
        self.host.mtimes['coord-a'] = self.host.mtimes['coord-c'] = T0          # active: no IDLE unless a test moves it
        self.now = T0
        self.pushed = []

    def job(self):
        return SW.SessionWatch(self.host, config=lambda: self.cfg, notice_dir=lambda: None,
                               usage=lambda: {}, rc=False, clock=lambda: self.now)

    def ctx(self):
        return jobs.Ctx(threading.Event(), lambda word, detail=None: self.pushed.append((word, detail)))

    def alert(self, run_id, reason='exit 1'):
        with open(os.path.join(self.alerts, run_id + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'id': run_id, 'reason': reason, 'repo': 'kit'}, f)


class Baseline(Base):
    def test_first_run_is_silent_and_saves_own_state(self):
        self.host.mtimes['coord-a'] = T0 - 3600     # already quiet: baseline
        self.alert('old')                           # already there: baseline
        note = self.job()(self.ctx())
        self.assertEqual(self.pushed, [])
        self.assertEqual(note, 'no events yet')
        self.assertTrue(os.path.exists(self.state + SW.STATE_SUFFIX))
        self.assertFalse(os.path.exists(self.state))  # the config's state_file itself is never written

    def test_idle_pushes_once_then_not_again(self):
        self.host.mtimes['coord-a'] = T0
        j = self.job()
        j(self.ctx())
        self.now = T0 + 30 * 60
        note = j(self.ctx())
        self.assertEqual(self.pushed, [('idle', 'kit:coord-a')])
        self.assertIn('IDLE coord-a', note)
        self.now += 300
        j(self.ctx())
        self.assertEqual(self.pushed, [('idle', 'kit:coord-a')])

    def test_restart_does_not_repeat(self):
        self.host.mtimes['coord-a'] = T0
        j = self.job()
        j(self.ctx())
        self.alert('r1')
        self.now = T0 + 30 * 60
        j(self.ctx())
        self.assertEqual(len(self.pushed), 2)
        self.now += 300
        self.job()(self.ctx())                      # a new hub process, same state file
        self.assertEqual(len(self.pushed), 2)

    def test_unreadable_state_is_a_fresh_baseline(self):
        with open(self.state + SW.STATE_SUFFIX, 'w', encoding='utf-8') as f:
            json.dump([1, 2], f)
        self.alert('old')
        self.job()(self.ctx())
        self.assertEqual(self.pushed, [])


class OwnerSwitches(Base):
    def test_the_hub_switches_decide_the_watched_names(self):
        from kitlib.hubclient import ownersettings as OS
        with open(self.sessions, 'w', encoding='utf-8') as f:
            json.dump({'a': {'name': 'coord-a', 'agent': True},
                       'b': {'name': 'coord-b', 'agent': True, 'autostart': False}}, f)
        docs = {OS.doc_id(OS.COORDINATOR, k): {'setting': OS.COORDINATOR, 'key': k, 'value': v}
                for k, v in (('a', OS.OFF), ('b', OS.ON))}
        j = SW.SessionWatch(self.host, config=lambda: self.cfg, notice_dir=lambda: None,
                            usage=lambda: {}, rc=False, clock=lambda: self.now, settings=lambda: docs)
        j(self.ctx())
        files = j.watcher.sessions
        self.assertEqual(W.watched_sessions(files.path, files.toggles()), ['coord-b'])


class Pushes(Base):
    def test_one_event_names_kind_and_subject(self):
        j = self.job()
        j(self.ctx())
        self.alert('run7')
        self.now += 60
        note = j(self.ctx())
        self.assertEqual(self.pushed, [('bgfail', 'kit:run7')])
        self.assertIn('BGFAIL run run7 repo=kit exit 1', note)

    def test_each_routed_event_is_its_own_push(self):
        j = self.job()
        j(self.ctx())
        self.alert('r1')
        self.alert('r2')
        self.now += 60
        note = j(self.ctx())
        self.assertEqual(self.pushed, [('bgfail', 'kit:r1'), ('bgfail', 'kit:r2')])
        self.assertIn('BGFAIL run r1', note)
        self.assertIn('BGFAIL run r2', note)

    def test_an_overrun_alert_is_one_overrun_push_to_its_repo_once(self):
        j = self.job()
        j(self.ctx())
        with open(os.path.join(self.alerts, 'r9-overrun.json'), 'w', encoding='utf-8') as f:
            json.dump({'id': 'r9', 'alert': 'overrun', 'repo': 'kit',
                       'reason': 'held 116 min, past 90 min'}, f)
        self.now += 60
        note = j(self.ctx())
        self.assertEqual(self.pushed, [('overrun', 'kit:r9')])
        self.assertIn('OVERRUN run r9 repo=kit held 116 min', note)
        self.now += 60
        j(self.ctx())
        self.assertEqual(self.pushed, [('overrun', 'kit:r9')])

    def test_note_keeps_only_the_last_recent_max(self):
        j = self.job()
        j(self.ctx())
        for i in range(SW.RECENT_MAX + 5):
            self.alert('r%03d' % i)
        self.now += 60
        note = j(self.ctx())
        self.assertNotIn('r000', note)
        self.assertIn('r%03d' % (SW.RECENT_MAX + 4), note)

    def test_a_coordinators_own_idle_is_not_pushed_and_no_unrouted_gives_no_events_push(self):
        j = self.job()
        j(self.ctx())
        self.now = T0 + 30 * 60
        self.host.mtimes['coord-a'] = self.now      # the coordinator goes quiet, the worker does not
        self.host.mtimes['coord-c'] = T0
        note = j(self.ctx())
        self.assertEqual(self.pushed, [])
        self.assertIn('IDLE coord-c', note)

    def test_pushes_of_routes_by_repo_and_sends_the_rest_as_one(self):
        repos = {'w': 'kit'}
        lines = ['IDLE w 25m since x', 'STOPPED nobody at x', 'BGFAIL run r1 repo=kit exit 1',
                 'BGFAIL run r2 exit 1', 'LIMIT w account 1 stalled', 'REMOTE w link lost',
                 'OVERRUN run r3 repo=kit held 116 min']
        self.assertEqual(SW.pushes_of(lines, repos),
                         [('idle', 'kit:w'), ('bgfail', 'kit:r1'), ('overrun', 'kit:r3'),
                          ('events', '2')])
        self.assertEqual(SW.pushes_of(lines[4:5], repos), [('limit', 'w')])
        self.assertEqual(SW.pushes_of(lines[1:2], repos), [])

    def test_push_of(self):
        self.assertEqual(SW.push_of(['STOPPED coord-a at 2026-10-29T06:00:00']), ('stopped', 'coord-a'))
        # A usage or reset push names the account, the window and the percentage now, in
        # push.field's characters, so the PM need not read the job's note.
        self.assertEqual(SW.push_of(['USAGE account 2 seven_day 95% (now 96%)']), ('usage', '2:seven_day:96'))
        self.assertEqual(SW.push_of(['USAGE account 1 five_hour 98% (now 98%)']), ('usage', '1:five_hour:98'))
        self.assertEqual(SW.push_of(['RESET account codex (weekly 90% -> 3%)']), ('reset', 'codex:seven_day:3'))
        self.assertEqual(SW.push_of(['RESET account 1 (weekly 95% -> 0%)']), ('reset', '1:seven_day:0'))
        self.assertEqual(push.field(SW.push_of(['USAGE account 2 seven_day 95% (now 96%)'])[1]), '2:seven_day:96')
        self.assertEqual(SW.push_of(['USAGE account 2 odd line']), ('usage', '2'))     # another shape: as before
        self.assertEqual(SW.push_of(['LOCKNOTICE n1 window']), ('locknotice', 'n1'))
        self.assertEqual(SW.push_of(['REMOTE pm link lost: x']), ('remote', 'pm'))
        self.assertEqual(SW.push_of(['ERROR idle check: boom']), ('error', 'idle'))
        self.assertEqual(SW.push_of(['ERROR idle: no transcript for x']), ('error', 'idle'))
        self.assertEqual(SW.push_of(['a', 'b', 'c']), ('events', '3'))


class NoPmWatchHold(Base):
    def test_a_fresh_pm_watch_heartbeat_left_beside_the_state_file_holds_no_push(self):
        j = self.job()
        j(self.ctx())
        with open(self.state + '.beat', 'w', encoding='utf-8') as f:     # a retired pm_watch's
            json.dump({'pid': 4242, 'beat': self.now - 10, 'stream': False, 'started': None}, f)
        self.alert('r1')
        self.now += 60
        j(self.ctx())
        self.assertEqual(self.pushed, [('bgfail', 'kit:r1')], 'the job is the one session watcher')


class Failures(Base):
    def test_failing_check_gives_error_and_the_job_lives(self):
        self.host.mtimes['coord-a'] = T0
        j = self.job()
        j(self.ctx())
        self.host.broken = True
        for _ in range(3):
            self.now += 300                         # the idle check's own cadence
            self.assertNotIsInstance(j(self.ctx()), jobs.Skip)
        self.assertEqual(self.pushed, [('error', 'idle')])
        self.alert('r1')                            # the other checks still run
        self.now += 60
        j(self.ctx())
        self.assertEqual(self.pushed[-1], ('bgfail', 'kit:r1'))

    def test_state_write_failure_is_a_job_failure_after_the_push(self):
        runner = jobs.Jobs([jobs.Job(SW.NAME, SW.EVERY_S, self.job())],
                           notify=lambda name, word, detail=None: self.pushed.append((word, detail)))
        runner.run_now(SW.NAME)
        os.remove(self.state + SW.STATE_SUFFIX)
        os.makedirs(self.state + SW.STATE_SUFFIX)    # os.replace onto a folder: OSError
        self.alert('r1')
        self.now += 60
        runner.run_now(SW.NAME)
        self.assertEqual(self.pushed, [('bgfail', 'kit:r1')])
        st = runner.status()[SW.NAME]
        self.assertEqual(st['failures'], 1)
        self.assertIn('Error', st['error'])

    def test_start_failure_is_retried_next_run(self):
        calls = []

        def usage():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError('the usage report printed no account lines')
            return {}
        j = SW.SessionWatch(self.host, config=lambda: self.cfg, notice_dir=lambda: None,
                            usage=usage, rc=False, clock=lambda: self.now)
        j(self.ctx())                       # Watcher.start leaves the usage baseline unset: no raise
        self.now += 60
        self.assertEqual(j(self.ctx()), 'no events yet')
        self.assertGreaterEqual(len(calls), 2)

    def test_no_sessions_file_is_a_skip(self):
        self.cfg = {}
        out = self.job()(self.ctx())
        self.assertIsInstance(out, jobs.Skip)
        self.assertIn('sessions_file', out.note)


class Make(unittest.TestCase):
    def test_none_when_the_host_has_no_readers(self):
        with mock.patch.object(SW, 'host_module', side_effect=ImportError('no claude_host')):
            self.assertIsNone(SW.make(None))

    def test_job_on_the_default_host(self):
        job = SW.make(None)
        self.assertEqual((job.name, job.every_s), (SW.NAME, SW.EVERY_S))


if __name__ == '__main__':
    unittest.main()
