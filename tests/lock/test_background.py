"""kitlib.lock.background.run_background: however it ends (its child exits, Ctrl+C), it settles
(queue entry gone, record ended with how and code, the child's process tree ended), and holds
that cannot be read are never read as none: it starts nothing until they read. Its record sums
the child's running time across pauses (running_s)."""
import datetime
import gc
import os
import sys
import time
import unittest
import warnings
from unittest import mock

from kitlib.lock.background import running_s
from .helpers import StoreCase, clean_env
from .test_run import store_files

if os.name == "nt":
    from kitlib.lock import background as bg
    from kitlib.lock import run as rm
    from kitlib.lock import run_held
    from kitlib.lock.store import EXIT_REQUIRE, LockError
    from kitlib.proc import process

REAL_SLEEP = time.sleep
PID_THEN_WAIT = "import os,sys,time; open(sys.argv[1], 'w').write(str(os.getpid())); time.sleep(60)"
# Counts its starts in sys.argv[1], runs 1 s, then pauses (exit 75) twice and ends 0.
PAUSE_TWICE = ("import os,sys,time; p=sys.argv[1]; n=int(open(p).read()) if os.path.exists(p) "
               "else 0; open(p,'w').write(str(n+1)); time.sleep(1); sys.exit(75 if n < 2 else 0)")


class RunningS(unittest.TestCase):
    """running_s: finished stints plus the open one up to now; pure, so off Windows too."""
    NOW = datetime.datetime(2026, 10, 6, 12, 0, 40, tzinfo=datetime.timezone.utc)

    def test_finished_stints_plus_the_open_one(self):
        rec = {"state": "bg", "ran_s": 7, "running_since": "2026-10-06T12:00:00Z"}
        self.assertEqual(running_s(rec, self.NOW), 47)
        self.assertEqual(running_s(dict(rec, running_since=None), self.NOW), 7)

    def test_what_counts_ran_s_alone_and_what_has_none(self):
        self.assertIsNone(running_s({"state": "held"}, self.NOW))
        self.assertIsNone(running_s({"ran_s": None, "running_since": "2026-10-06T12:00:00Z"},
                                    self.NOW))
        self.assertEqual(running_s({"ran_s": 7, "running_since": "soon"}, self.NOW), 7)
        # A reaped run's open stint is never counted to its end: the lower bound.
        self.assertEqual(running_s({"state": "ended", "ran_s": 7,
                                    "running_since": "2026-10-06T12:00:00Z"}, self.NOW), 7)
        # The clock stepped back: never below ran_s.
        self.assertEqual(running_s({"ran_s": 7, "running_since": "2026-10-06T12:01:00Z"},
                                   self.NOW), 7)


class Background(StoreCase):
    def setUp(self):
        super().setUp()
        self.said = []
        self.store.say = self.said.append
        self.confine(self.layout()["medium_cores"])

    def ended(self):
        names = [n for n in os.listdir(self.store.path("ended")) if n.startswith("r-")]
        self.assertEqual(len(names), 1)
        e = self.store.read("ended/" + names[0])
        self.assertEqual([n for n in os.listdir(self.store.path("active"))
                          if n.startswith("r-")], [])
        self.assertEqual((self.store.read("queue.json") or {}).get("entries", []), [])
        return e

    def sleeps(self, until):
        """A time.sleep that raises KeyboardInterrupt (Ctrl+C) at the first of background's
        one-second loop sleeps where until(loops) is true. time is one module, so the patch
        reaches every sleep in the lock (the holds' read retries among them): only the loop's
        count."""
        loops = [0]

        def fake(s):
            if s == 1:
                loops[0] += 1
                if until(loops[0]):
                    raise KeyboardInterrupt
            REAL_SLEEP(s)
        return fake

    def test_a_child_that_exits_settles_the_run(self):
        code = bg.run_background([sys.executable, "-c", "import sys; sys.exit(0)"], "kit", "bg",
                                 store=self.store, env=clean_env())
        self.assertEqual(code, 0)
        e = self.ended()
        self.assertEqual((e["how"], e["code"]), ("done", 0))
        self.assertEqual([d["id"] for d in self.store.history_records()], [e["id"]])

    def test_a_run_paused_twice_keeps_only_its_running_time(self):
        counter = os.path.join(self.tmp, "starts.txt")
        store = self.make_store(bg_resume_s=3)
        store.say = self.said.append
        code = bg.run_background([sys.executable, "-c", PAUSE_TWICE, counter], "kit", "bg",
                                 store=store, env=clean_env())
        self.assertEqual(code, 0)
        with open(counter, encoding="utf-8") as f:
            self.assertEqual(f.read(), "3")
        e = self.ended()
        self.assertIsNone(e["running_since"])
        [h] = self.store.history_records()
        # Three stints of at least 1 s each; two pauses of at least 3 s each, less up to 1 s
        # truncation per stint.
        self.assertGreaterEqual(e["ran_s"], 3)
        self.assertLessEqual(e["ran_s"], h["held_s"] - 2)
        self.assertEqual(h["running_s"], e["ran_s"])

    def test_its_child_gets_gradles_daemon_off_after_the_callers_opts(self):
        seen = os.path.join(self.tmp, "gradle-opts.txt")
        write = ("import os,sys; open(sys.argv[1], 'w').write(os.environ.get('GRADLE_OPTS', "
                 "'<unset>'))")
        code = bg.run_background([sys.executable, "-c", write, seen], "kit", "bg",
                                 store=self.store, env=clean_env(GRADLE_OPTS="-Xmx2g"))
        self.assertEqual(code, 0)
        with open(seen, encoding="utf-8") as f:
            self.assertEqual(f.read(), "-Xmx2g -Dorg.gradle.daemon=false")

    def test_mem_is_recorded_and_kept_in_its_history_line_and_a_bad_one_is_usage(self):
        code = bg.run_background([sys.executable, "-c", "import sys; sys.exit(0)"], "kit", "bg",
                                 store=self.store, env=clean_env(), mem_mb=4096)
        self.assertEqual(code, 0)
        e = self.ended()
        self.assertEqual((e["need_mem_mb"], e["mem_from"]), (4096, "flag"))
        [h] = self.store.history_records()
        self.assertEqual((h["need_mem_mb"], h["mem_from"]), (4096, "flag"))
        for bad in (0, -1, 1.5, True, "4096"):
            with self.subTest(bad=bad):
                with self.assertRaises(LockError) as cm:
                    bg.run_background([sys.executable, "-V"], "kit", "bg", store=self.store,
                                      env=clean_env(), mem_mb=bad)
                self.assertEqual(cm.exception.code, rm.EXIT_USAGE)
        self.ended()                                    # a refused --mem booked nothing

    def live_background(self, rid):
        """A live background run rid: its run mutex held, its record, its control file."""
        m = self.store.run_mutex(rid)
        self.addCleanup(m.release)
        self.live_record(rid, state="bg", background=True)
        self.store.write("background/%s.d/control.json" % rid, {"seq": 3, "pause": False})

    def test_a_given_id_a_live_background_run_has_is_refused_and_that_run_is_untouched(self):
        """Red before the id was claimed first: the refused run's finally wrote pause into the
        live run's control file and its settle removed the live run's record."""
        rid = "r-20261006T120000Z-b9b9b9"
        self.live_background(rid)
        before = store_files(self.root)
        with self.assertRaises(LockError) as cm:
            bg.run_background([sys.executable, "-c", "import sys; sys.exit(0)"], "kit", "bg",
                              store=self.store, env=clean_env(), rid=rid)
        self.assertEqual(store_files(self.root), before)
        self.assertEqual(cm.exception.code, EXIT_REQUIRE)
        self.assertIn("run id %s is taken" % rid, cm.exception.message)

    def test_an_id_a_live_background_run_has_is_drawn_again(self):
        rid, fresh = "r-20261006T120000Z-b9b9b9", "r-20261006T120000Z-b9b9ba"
        self.live_background(rid)
        rec = self.store.read("active/%s.json" % rid)
        ctl = self.store.read("background/%s.d/control.json" % rid)
        with mock.patch.object(rm, "new_id", side_effect=[rid, fresh]) as ids:
            code = bg.run_background([sys.executable, "-c", "import sys; sys.exit(0)"], "kit",
                                     "bg", store=self.store, env=clean_env())
        self.assertEqual(code, 0)
        self.assertEqual(ids.call_count, 2)
        self.assertEqual(self.store.read("active/%s.json" % rid), rec)
        self.assertEqual(self.store.read("background/%s.d/control.json" % rid), ctl)
        self.assertEqual(self.store.read("ended/%s.json" % fresh)["how"], "done")
        self.assertIsNone(self.store.read("ended/%s.json" % rid))

    def test_its_command_goes_through_r1415_holding_its_gpu(self):
        # A background run always holds a gpu slot, so a docker exec it runs is left alone.
        cmd = [sys.executable, "-c", "import sys; sys.exit(0)"]
        with mock.patch.object(bg, "docker_cpu_env", wraps=run_held.docker_cpu_env) as f:
            self.assertEqual(bg.run_background(cmd, "kit", "bg", store=self.store,
                                               env=clean_env()), 0)
        f.assert_called_once_with(cmd, True)
        self.assertEqual(run_held.docker_cpu_env(["docker", "exec", "box", "sh"], True),
                         ["docker", "exec", "box", "sh"])

    def test_ctrl_c_ends_the_child_and_settles(self):
        pid_file = os.path.join(self.tmp, "child.pid")

        def started(_n):
            for _ in range(200):
                if os.path.exists(pid_file) and os.path.getsize(pid_file):
                    return True
                REAL_SLEEP(0.05)
            return True
        with mock.patch.object(bg.time, "sleep", self.sleeps(started)),                 warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            code = bg.run_background([sys.executable, "-c", PID_THEN_WAIT, pid_file], "kit", "bg",
                                     store=self.store, env=clean_env())
            gc.collect()
        self.assertEqual(code, 130)
        # The killed child is waited on: an unwaited Popen warns when it is dropped.
        self.assertEqual([str(w.message) for w in caught if issubclass(w.category, ResourceWarning)
                          and "still running" in str(w.message)], [])
        e = self.ended()
        self.assertEqual((e["how"], e["code"]), ("interrupted", 130))
        # The open stint is closed in the finally, before settle writes the ended record.
        self.assertIsNone(e.get("running_since", "absent"))
        self.assertIsInstance(e.get("ran_s"), int)
        with open(pid_file, encoding="utf-8") as f:
            pid = int(f.read())
        deadline = time.monotonic() + 10
        while process.proc_ctime(pid) is not None and time.monotonic() < deadline:
            REAL_SLEEP(0.1)
        self.assertIsNone(process.proc_ctime(pid), "the child outlived its background run")

    def test_unreadable_holds_start_nothing(self):
        # The old loop read a hold file it could not parse as no hold (red there: the child ran
        # and exited 0 before the third look).
        os.makedirs(self.store.path("holds"), exist_ok=True)
        with open(self.store.path("holds", "h-20261006T120000Z-abcd.json"), "w") as f:
            f.write("{")
        with mock.patch.object(bg.time, "sleep", self.sleeps(lambda n: n >= 3)):
            code = bg.run_background([sys.executable, "-c", "import sys; sys.exit(0)"], "kit",
                                     "bg", store=self.store, env=clean_env())
        self.assertEqual(code, 130)
        e = self.ended()
        self.assertEqual((e["how"], e["child"]), ("interrupted", "waiting"))
        self.assertTrue(any("starts nothing until they read" in s for s in self.said), self.said)


if __name__ == "__main__":
    unittest.main()
