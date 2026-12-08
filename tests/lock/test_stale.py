"""Stale runs (kitlib.lock.stale): the lock asks a held run to stop once every agent host it was
booked under has exited and it has held far past its guide. Never one whose host lives or cannot
be told, one with no recorded host, a waiting, background or releasing run, one already asked to
stop, or (with stale.INCLUDE_DETACHED off) a detached one. The stop goes through the run's own
stop file, by "lock", so its wrapper ends its own tree; a snapshot only shows the reason.

Scratch store only. The records' wrapper is this test process (it stays live); an "ended host" is
a child process of this test that has exited. Nothing here stops or signals a real lock run."""
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from .helpers import OWNER, StoreCase, clean_env

from kitlib.lock import api, notice, stale
from kitlib.lock import holds as hl
from kitlib.lock import run as rm
from kitlib.lock import run_end
from kitlib.lock import run_held
from kitlib.lock import status as st
from kitlib.lock import store as store_mod
from kitlib.lock.store import iso, utc_now
from kitlib.proc import process

RID = "r-20261031T000000Z-57a1e0"
GUIDE_S = 1800                  # warn_s; expect_s 600 is less, so the guide is warn_s
DUE_S = 3 * GUIDE_S             # max(stale_scale 3 x guide, guide + stale_min_s 3600) = 5400


def ago(s):
    return iso(utc_now() - datetime.timedelta(seconds=s))


class Base(StoreCase):
    def setUp(self):
        super().setUp()
        self.said = []
        self.store.say = self.said.append
        self.dir = os.path.join(self.tmp, "notices")
        self.store.site = {"notice": {"dir": self.dir}}

    def exited(self):
        """[pid, creation time] of a child process of this test that has exited."""
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        # A host whose creation time was not read is "cannot be told", which is never stale
        # (store.hosts_gone), so a one-off failed read right after the spawn would make the
        # stale run look held by a live host: read until it answers.
        ct = process.proc_ctime(p.pid)
        for _ in range(100):
            if ct is not None:
                break
            time.sleep(0.05)
            ct = process.proc_ctime(p.pid)
        p.kill()
        p.wait()
        self.assertIsNotNone(ct, "no creation time read for the child that stands for a host")
        return [p.pid, ct]

    def stale_record(self, rid=RID, **fields):
        rec = dict(hosts=[self.exited()], warn_s=GUIDE_S, expect_s=600,
                   held_since=ago(DUE_S + 600), since=ago(DUE_S + 700), cores=[0])
        rec.update(fields)
        return self.live_record(rid, **rec)

    def stop_of(self, rid=RID):
        p = self.store.path("active", rid + ".stop")
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def notices(self):
        return sorted(os.listdir(self.dir)) if os.path.isdir(self.dir) else []

    def reap(self):
        return stale.reap(self.store, run_end.request_stop)


class NeverReaped(Base):
    def assert_kept(self, **fields):
        self.stale_record(**fields)
        self.assertIsNone(stale.reason(self.store, self.store.read("active/%s.json" % RID)))
        self.assertEqual(self.reap(), [])
        self.assertIsNone(self.stop_of())
        self.assertEqual(self.notices(), [])

    def test_a_live_host(self):
        self.assert_kept(hosts=[[os.getpid(), process.own_ctime()]])

    def test_one_host_live_and_one_gone(self):
        self.assert_kept(hosts=[self.exited(), [os.getpid(), process.own_ctime()]])

    def test_a_host_that_cannot_be_told(self):
        self.assert_kept(hosts=[[os.getpid(), None]])

    def test_no_recorded_host(self):
        self.assert_kept(hosts=[])

    def test_a_record_from_before_hosts_were_recorded(self):
        self.assert_kept(hosts=None)

    def test_before_the_margin(self):
        self.assert_kept(held_since=ago(DUE_S - 600))

    def test_the_margin_is_at_least_the_guide_plus_stale_min_s(self):
        # guide 600 s: 3 x 600 = 1800 s, but guide + 3600 s = 4200 s is the larger.
        self.assert_kept(warn_s=None, expect_s=600, held_since=ago(3000))

    def test_an_owner_run(self):
        self.assert_kept(role="owner")

    def test_a_waiting_run(self):
        self.assert_kept(state="waiting")

    def test_a_background_run(self):
        self.assert_kept(background=True)

    def test_a_releasing_run(self):
        self.assert_kept(releasing=True)

    def test_the_constant_off_leaves_a_detached_run_alone(self):
        with mock.patch.object(stale, "INCLUDE_DETACHED", False):
            self.assert_kept(detached=True)

    def test_a_run_already_asked_to_stop_keeps_that_request(self):
        self.stale_record()
        self.assertTrue(run_end.request_stop(self.store, RID, "the owner", "sess-o"))
        before = self.stop_of()
        self.assertEqual(self.reap(), [])
        self.assertEqual(self.stop_of(), before)
        self.assertEqual(self.notices(), [])

    def test_a_dead_wrapper_is_left_to_the_dead_run_reap(self):
        pid, ct = self.exited()
        self.stale_record(pid=pid, ctime=ct)
        self.assertEqual(self.reap(), [])
        self.assertIsNone(self.stop_of())


class Reaped(Base):
    def test_an_ended_host_past_the_margin_gets_one_stop_by_the_lock(self):
        self.stale_record()
        why = stale.reason(self.store, self.store.read("active/%s.json" % RID))
        self.assertIn("booking session has ended", why)
        self.assertEqual(self.reap(), [RID])
        stop = self.stop_of()
        self.assertEqual((stop["by"], stop["session"]), (stale.BY, None))
        self.assertIn("booking session has ended", stop["why"])
        self.assertEqual(self.notices(), ["%s-stale.json" % RID])
        with open(os.path.join(self.dir, "%s-stale.json" % RID), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual((doc["id"], doc["phase"], doc["run"], doc["kind"], doc["from"]),
                         ("L-%s-stale" % RID, "stale", RID, notice.KIND, notice.FROM))
        self.assertTrue(any("ends stale run %s" % RID in s for s in self.said), self.said)
        # A second look finds the stop already asked: nothing more.
        self.assertEqual(self.reap(), [])

    def test_expect_s_past_warn_s_is_the_guide(self):
        self.stale_record(expect_s=4000, held_since=ago(DUE_S + 600))
        self.assertEqual(self.reap(), [])           # due at 3 x 4000 = 12000 s
        self.stale_record(expect_s=4000, held_since=ago(12600))
        self.assertEqual(self.reap(), [RID])

    def test_no_notice_folder_still_stops(self):
        self.store.site = {}
        self.stale_record()
        self.assertEqual(self.reap(), [RID])
        self.assertEqual(self.notices(), [])

    def test_a_detached_run_is_reaped_as_shipped(self):
        # Owner decision: detached runs are included; the shipped constant says so.
        self.assertIs(stale.INCLUDE_DETACHED, True)
        self.stale_record(detached=True)
        self.assertEqual(self.reap(), [RID])

    def test_finish_names_the_lock_and_why(self):
        self.stale_record()
        self.reap()
        r = rm.Run(self.store, self.layout(), "kit", "t", "engine-test", None, [], "held",
                   rid=RID, env=clean_env())
        ended = r.finish(1, "cancelled")
        self.assertEqual(ended["stopped_by"]["by"], stale.BY)
        self.assertIn("booking session has ended", ended["stopped_by"]["why"])


class Races(Base):
    def test_two_reapers_at_once_give_one_stop_and_one_notice(self):
        self.stale_record()
        go, got = threading.Barrier(2), []
        written = []
        real = notice.stale

        def counted(store, rec, why):
            written.append(rec["id"])
            return real(store, rec, why)

        def one():
            go.wait()
            got.extend(self.reap())

        with mock.patch.object(notice, "stale", counted):
            ts = [threading.Thread(target=one) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(30)
        self.assertEqual(got, [RID])
        self.assertEqual(written, [RID])
        self.assertEqual(self.notices(), ["%s-stale.json" % RID])

    def test_a_record_gone_before_the_stop_writes_nothing(self):
        self.stale_record()
        real = run_end.request_stop

        def gone_first(store, rid, by, session=None, **kw):
            os.remove(store.path("active", rid + ".json"))
            return real(store, rid, by, session, **kw)

        self.assertEqual(stale.reap(self.store, gone_first), [])
        self.assertIsNone(self.stop_of())
        self.assertEqual(self.notices(), [])

    def test_an_owner_stop_made_after_the_look_is_kept(self):
        self.stale_record()
        real = run_end.request_stop

        def owner_first(store, rid, by, session=None, **kw):
            self.assertTrue(real(store, rid, "the owner", "sess-o"))
            return real(store, rid, by, session, **kw)

        self.assertEqual(stale.reap(self.store, owner_first), [])
        self.assertEqual(self.stop_of()["by"], "the owner")
        self.assertEqual(self.notices(), [])
        self.assertFalse(any("ends stale run" in s for s in self.said))

    def test_the_locks_stop_never_replaces_one_there(self):
        self.stale_record()
        self.assertTrue(run_end.request_stop(self.store, RID, "the owner", "sess-o"))
        self.assertFalse(run_end.request_stop(self.store, RID, stale.BY, None, why="w",
                                              exclusive=True))
        self.assertEqual(self.stop_of()["by"], "the owner")
        left = [n for n in os.listdir(self.store.path("active")) if n.endswith(".tmp")]
        self.assertEqual(left, [])

    def test_an_error_on_one_run_skips_only_that_run(self):
        other = "r-20261031T000001Z-57a1e1"
        self.stale_record()
        self.stale_record(rid=other)
        real = run_end.request_stop

        def first_fails(store, rid, by, session=None, **kw):
            if rid == RID:
                raise OSError("disk")
            return real(store, rid, by, session, **kw)

        self.assertEqual(stale.reap(self.store, first_fails), [other])
        self.assertIsNone(self.stop_of())
        self.assertEqual(self.stop_of(other)["by"], stale.BY)

    def test_a_stray_stop_is_pruned(self):
        os.makedirs(self.store.path("active"), exist_ok=True)
        with open(self.store.path("active", RID + ".stop"), "w", encoding="utf-8") as f:
            json.dump({"by": stale.BY}, f)
        self.store.live_runs(prune=True)
        self.assertIsNone(self.stop_of())

    def test_a_reaper_that_cannot_have_the_reap_mutex_skips_its_pass(self):
        self.stale_record()
        done = threading.Event()
        release = threading.Event()

        def holder():
            with self.store.lock("reap", 5):
                done.set()
                release.wait(30)

        t = threading.Thread(target=holder)
        t.start()
        try:
            self.assertTrue(done.wait(10))
            self.assertEqual(self.reap(), [])
            self.assertIsNone(self.stop_of())
        finally:
            release.set()
            t.join(30)
        self.assertEqual(self.reap(), [RID])


class Recorded(Base):
    SNAP = [(10, 1, "cmd.exe"), (20, 10, "Claude.exe"), (30, 20, "claude.exe")]
    HOSTS = frozenset({"claude.exe"})

    def booked(self, pairs, states):
        return store_mod.booking_hosts(pairs, self.SNAP, self.HOSTS,
                                       lambda p, c: states.get((p, c)))

    def test_booking_hosts_names_only_agent_hosts(self):
        live = {(20, 200): True, (30, 300): True}
        self.assertEqual(self.booked([(10, 100), (30, 300), (20, 200)], live),
                         [[20, 200], [30, 300]])
        self.assertEqual(self.booked([(10, 100)], live), [])

    def test_booking_hosts_with_a_host_gone_at_booking_is_empty(self):
        self.assertEqual(self.booked([(20, 200), (30, 300)], {(20, 200): True, (30, 300): False}),
                         [])

    def test_booking_hosts_with_a_host_that_cannot_be_told_is_empty(self):
        self.assertEqual(self.booked([(20, 200), (30, 300)], {(20, 200): True}), [])

    def test_booking_hosts_drops_an_exited_ancestor_that_still_opens(self):
        # The ancestor walk can end at an exited process that can still be opened (this test
        # holds its handle): named as a host, it would make the run stale from its booking.
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        ct = process.proc_ctime(p.pid)
        p.kill()
        p.wait()
        me = [os.getpid(), process.own_ctime()]
        snap = [(p.pid, me[0], "node.exe"), (me[0], 1, "node.exe")]
        hosts = frozenset({"node.exe"})
        self.assertEqual(store_mod.booking_hosts([me], snap, hosts), [me])
        self.assertEqual(store_mod.booking_hosts([[p.pid, ct], me], snap, hosts), [])

    def test_booking_hosts_that_cannot_read_the_listing_is_empty(self):
        def broken():
            raise OSError("no listing")
        with mock.patch.object(store_mod.process, "snapshot", broken):
            self.assertEqual(store_mod.booking_hosts([(10, 100)], hosts=frozenset({"x.exe"})), [])

    def test_a_plain_run_records_its_agent_host_ancestors(self):
        parent = sorted(process.own_ancestors())
        names = {p: n.lower() for p, _pp, n in process.snapshot()}
        pick = next((pc for pc in parent if names.get(pc[0])), None)
        if pick is None:
            self.skipTest("no named ancestor")
        with mock.patch.object(store_mod, "agent_hosts", lambda *a: frozenset({names[pick[0]]})):
            r = rm.Run(self.store, self.layout(), "kit", "t", "engine-test", None, [], "waiting",
                       env=clean_env())
        self.assertIn([pick[0], pick[1]], r.rec["hosts"])

    def test_a_detached_run_records_its_launchers_agent_host(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        ct = process.proc_ctime(p.pid)
        name = {q: n.lower() for q, _pp, n in process.snapshot()}[p.pid]
        env = clean_env(**{run_held.ORIGIN_ENV: "%d:%d" % (p.pid, ct)})
        with mock.patch.object(store_mod, "agent_hosts", lambda *a: frozenset({name})):
            r = rm.Run(self.store, self.layout(), "kit", "t", "engine-test", None, [], "waiting",
                       detached=True, env=env)
        self.assertIn([p.pid, ct], r.rec["hosts"])

    def test_a_run_records_its_booking_session_name_from_its_hosts_alone(self):
        # The successor's stop reads it (docs/lock-api.md "Who may"); a run with no surely-live
        # host records none and stays owner-only.
        seen = []

        def named(pairs):
            seen.append(pairs)
            return pairs[0], "sess-a1"
        for hosts, want in (([[20, 200]], "sess-a1"), ([], None)):
            with self.subTest(hosts=hosts), mock.patch.object(rm, "booking_hosts", lambda a: hosts), \
                    mock.patch.object(rm, "session_host", named):
                seen.clear()
                r = rm.Run(self.store, self.layout(), "kit", "t", "engine-test", None, [], "waiting",
                           env=clean_env())
                self.assertEqual(r.rec["session_name"], want)
                self.assertEqual(seen, [hosts] if hosts else [])

    def test_book_records_the_kinds_guide(self):
        self.confine(1)
        s = rm.book("engine-test", "kit", "t", cores=1, store=self.store, env=clean_env())
        try:
            self.assertEqual(s.run.rec["warn_s"], 30 * 60 * self.store.settings.warn_scale)
            self.assertIn("hosts", self.store.read("active/%s.json" % s.id))
        finally:
            s.release()


class Overdue(Base):
    """stale.overdue: the bar past which any agent may ask a scheduled run to stop
    (api.authorize), max(sessionless_stop_scale 2 x guide, guide + stale_min_s), on the same
    held time (held_s) and guide the stale reap reads."""

    def rec(self, **fields):
        rec = {"state": "held", "warn_s": GUIDE_S, "expect_s": 600, "since": ago(99999)}
        rec.update(fields)
        return rec

    def test_past_twice_the_guide_is_overdue(self):
        # guide 1800 s: 2 x 1800 = 3600 s, and guide + 3600 s = 5400 s is the larger bar.
        late, why = stale.overdue(self.rec(held_since=ago(5400 + 120)), self.store.settings)
        self.assertTrue(late)
        self.assertEqual(why, "held 92 min, past 90 min (2 x its guide 30 min, at least the "
                              "guide + 60 min)")

    def test_twice_the_guide_is_the_bar_when_it_is_the_larger(self):
        guide = 7200                # 2 x 7200 = 14400 s beats guide + 3600 s = 10800 s
        self.assertFalse(stale.overdue(self.rec(warn_s=guide, held_since=ago(12000)),
                                       self.store.settings)[0])
        self.assertTrue(stale.overdue(self.rec(warn_s=guide, held_since=ago(14400 + 120)),
                                      self.store.settings)[0])

    def test_inside_the_bar_says_how_far(self):
        late, why = stale.overdue(self.rec(held_since=ago(3000)), self.store.settings)
        self.assertFalse(late)
        self.assertIn("held 50 min, not past 90 min", why)

    def test_the_scale_is_a_setting(self):
        self.store.settings.sessionless_stop_scale = 4.0
        self.assertFalse(stale.overdue(self.rec(held_since=ago(5400 + 120)),
                                       self.store.settings)[0])

    def test_a_run_not_holding_with_no_guide_or_no_start_time_is_never_overdue(self):
        for fields, word in (({"state": "waiting"}, "not holding slots (waiting)"),
                             ({"background": True}, "not holding slots (background)"),
                             ({"releasing": True}, "not holding slots (releasing)"),
                             ({"warn_s": None, "expect_s": None}, "no guide"),
                             ({"held_since": "not a time"}, "its start time cannot be read")):
            with self.subTest(fields=fields):
                late, why = stale.overdue(self.rec(**dict({"held_since": ago(99999)}, **fields)),
                                          self.store.settings)
                self.assertFalse(late)
                self.assertIn(word, why)

    def test_held_s_counts_from_held_since_else_since(self):
        self.assertAlmostEqual(stale.held_s(self.rec(held_since=ago(600))), 600, delta=30)
        self.assertAlmostEqual(stale.held_s(self.rec(since=ago(900))), 900, delta=30)
        self.assertIsNone(stale.held_s(self.rec(held_since="not a time")))
        self.assertIsNone(stale.held_s(None))

    def test_due_after_s_takes_a_scale(self):
        rec = self.rec()
        self.assertEqual(stale.due_after_s(rec, self.store.settings), DUE_S)
        self.assertEqual(stale.due_after_s(rec, self.store.settings, 4.0), 4 * GUIDE_S)


class Overrun(Base):
    """stale.overrun, the pass's second job: one alert for a live held run past its overdue bar
    that the pass did not ask to stop; never a stop."""

    def overdue_record(self, rid=RID, **fields):
        """A run whose booking host lives (never stale), held past its overdue bar (5400 s)."""
        rec = dict(hosts=[[os.getpid(), process.own_ctime()]], warn_s=GUIDE_S, expect_s=600,
                   held_since=ago(DUE_S + 600), since=ago(DUE_S + 700), cores=[0],
                   repo="game", slug="tests", kind="engine-test")
        rec.update(fields)
        return self.live_record(rid, **rec)

    def alert_path(self, rid=RID):
        return self.store.path("alerts", rid + "-overrun.json")

    def alerts(self):
        d = self.store.path("alerts")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def test_an_overdue_run_gets_one_alert_naming_it_and_its_stop(self):
        self.overdue_record()
        self.assertEqual(self.reap(), [])
        self.assertIsNone(self.stop_of())
        self.assertEqual(self.alerts(), [RID + "-overrun.json"])
        with open(self.alert_path(), encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual((doc["id"], doc["alert"], doc["repo"], doc["slug"], doc["kind"]),
                         (RID, stale.OVERRUN, "game", "tests", "engine-test"))
        self.assertEqual(doc["stop"], "machine_lock.py stop %s" % RID)
        self.assertIn("held 100 min, past 90 min", doc["reason"])
        self.assertTrue(any("run %s" % RID in s and "is overdue" in s for s in self.said),
                        self.said)

    def test_a_second_pass_writes_nothing_once_the_alert_is_there(self):
        self.overdue_record()
        self.reap()
        with open(self.alert_path(), encoding="utf-8") as f:
            first = f.read()
        with mock.patch.object(stale, "create_json") as create:
            self.assertEqual(self.reap(), [])
        create.assert_not_called()
        self.assertEqual(self.alerts(), [RID + "-overrun.json"])
        with open(self.alert_path(), encoding="utf-8") as f:
            self.assertEqual(f.read(), first)

    def test_no_alert_inside_the_bar_with_a_stop_or_from_a_dead_wrapper(self):
        pid, ct = self.exited()
        for n, (name, fields) in enumerate((("inside", {"held_since": ago(DUE_S - 600)}),
                                            ("dead", {"pid": pid, "ctime": ct}),
                                            ("stopped", {}))):
            with self.subTest(name):
                rid = "r-20261031T00000%dZ-57a1e%d" % (n, n)
                self.overdue_record(rid=rid, **fields)
                if name == "stopped":
                    self.assertTrue(run_end.request_stop(self.store, rid, "the owner", "s-o"))
                self.reap()
                self.assertFalse(os.path.exists(self.alert_path(rid)))

    def test_the_owners_own_run_only_when_scheduled(self):
        self.overdue_record(role="owner")
        self.reap()
        self.assertEqual(self.alerts(), [])
        self.overdue_record(role="owner", scheduled=True)
        self.reap()
        self.assertEqual(self.alerts(), [RID + "-overrun.json"])

    def test_a_stale_run_asked_to_stop_gets_no_alert(self):
        self.stale_record()
        self.assertEqual(self.reap(), [RID])
        self.assertEqual(self.alerts(), [])

    def test_an_error_on_the_alert_never_skips_a_stale_stop(self):
        other = "r-20261031T000001Z-57a1e1"
        self.overdue_record()               # sorts first: its alert fails before the stale run
        self.stale_record(rid=other)
        with mock.patch.object(stale, "create_json", side_effect=OSError("disk")):
            self.assertEqual(self.reap(), [other])
        self.assertEqual(self.stop_of(other)["by"], stale.BY)
        self.assertEqual(self.alerts(), [])


class Shown(Base):
    def test_snapshot_shows_the_reason_and_writes_nothing(self):
        self.stale_record()
        self.live_record("r-20261031T000000Z-f7e5a1", hosts=[[os.getpid(), process.own_ctime()]])
        before = sorted(os.listdir(self.store.path("active")))
        snap = api.snapshot(self.store)
        rows = {r["id"]: r for r in snap["runs"]}
        self.assertIn("booking session has ended", rows[RID]["stale"])
        self.assertIsNone(rows["r-20261031T000000Z-f7e5a1"]["stale"])
        self.assertEqual(sorted(os.listdir(self.store.path("active"))), before)
        self.assertIsNone(self.stop_of())
        self.assertEqual(self.notices(), [])
        lines = [x for x in st.render(snap) if x.startswith("stale: ")]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("stale: run %s (kit/t, engine-test): its booking session has ended" % RID,
                      lines[0])


class EndToEnd(Base):
    # The booking waits behind the stale run and looks again every stale_check_s, as acquire
    # does in use.
    SETTINGS = {"stale_check_s": 0.2}

    def test_another_bookings_acquire_ends_a_stale_held_run(self):
        ok = self.confine(1)
        if len(ok) > 1:
            # One free slot, so the next booking waits behind the stale run and keeps looking;
            # one that got a free slot at once would make a single pass.
            now = utc_now()
            hl.create(self.store, self.layout(), {
                "owner": "owner", "scope": "slots", "start": now,
                "end": now + datetime.timedelta(hours=1), "slots": {"cpu": ok[1:], "gpu": []}},
                OWNER, None)
        s = rm.book("engine-test", "kit", "stuck", cores=1, store=self.store, env=clean_env())
        p = s.start([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        # role: the record takes its booker's (run_role, from this process's tree). Under the
        # owner's tree (the scheduled daily run, no agent host above it) that is "owner", which
        # stale.reason never ends; the stuck run stands for an agent's.
        s.run.save(hosts=[self.exited()], held_since=ago(DUE_S + 600), role="agent")
        out = {}

        def waiter():
            out["got"] = s.wait(p)
            s.release(*out["got"])

        t = threading.Thread(target=waiter)
        t.start()
        other = rm.book("engine-test", "kit", "next", cores=1, store=self.store, env=clean_env(),
                        wait_s=60)
        other.release()
        t.join(60)
        self.assertFalse(t.is_alive())
        self.assertEqual(out["got"], (1, "cancelled"))
        ended = self.store.read("ended/%s.json" % s.id)
        self.assertEqual((ended["how"], ended["stopped_by"]["by"]), ("cancelled", stale.BY))
        self.assertIn("booking session has ended", ended["stopped_by"]["why"])
        self.assertTrue(any("ended by the lock" in x for x in self.said), self.said)


class StopReadLate(Base):
    def test_a_stop_file_finished_after_the_first_read_still_names_the_lock(self):
        # The stop file is there but not yet readable when the wrapper first reads it (its
        # writer has not finished); the writer finishes on the reader's first retry pause, the
        # only sleep read_record makes. A read made once, with no wait, never sees the reason.
        self.confine(1)
        s = rm.book("engine-test", "kit", "stuck", cores=1, store=self.store, env=clean_env())
        p = s.start([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        path = self.store.path("active", s.id + ".stop")
        doc = {"by_pid": os.getpid(), "at": iso(), "by": stale.BY, "session": None,
               "why": "its booking session has ended"}
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"by_pid": ')                     # half written
        me, done = threading.current_thread(), []

        class LateTime:
            def __getattr__(self, name):
                return getattr(time, name)

            def sleep(self, secs):
                if threading.current_thread() is me and not done:
                    done.append(True)
                    with open(path, "w", encoding="utf-8") as f:
                        json.dump(doc, f)
                time.sleep(secs)

        with mock.patch.object(store_mod, "time", LateTime()):
            got = s.wait(p)
        s.release(*got)
        self.assertEqual(got, (1, "cancelled"))
        self.assertTrue(done, "the reader never paused to read the stop file again")
        self.assertTrue(any("was ended by the lock: its booking session has ended" in x
                            for x in self.said), self.said)
        self.assertFalse(any("cancelled by stop" in x for x in self.said), self.said)

    def test_an_agents_stop_with_a_why_names_its_asker_and_why(self):
        # An agent's stop of an overdue scheduled run (api.end_run) carries a why, which the
        # wrapper says as the lock's own: before, only the lock's stop was said with its why.
        self.confine(1)
        s = rm.book("engine-test", "kit", "late", cores=1, store=self.store, env=clean_env())
        p = s.start([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        why = "scheduled run held 250 min, past 240 min; asked by agent host pid 7, session s-B"
        run_end.request_stop(self.store, s.id, "test-agent", "s-B", why=why)
        got = s.wait(p)
        s.release(*got)
        self.assertEqual(got, (1, "cancelled"))
        self.assertIn("run %s was ended by test-agent: %s; its process tree is ended" % (s.id, why),
                      self.said)
        self.assertEqual(self.store.read("ended/%s.json" % s.id)["stopped_by"],
                         {"by": "test-agent", "session": "s-B", "why": why})


if __name__ == "__main__":
    unittest.main()
