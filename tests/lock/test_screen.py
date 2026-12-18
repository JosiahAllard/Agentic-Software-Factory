"""kitlib.lock.screen (may a windowed run open its window now) and `machine_lock.py screen`. The
screen probes are fakes through store.game_probes ("quns", "foreground"), so nothing here reads
this machine's screen."""
import unittest
from unittest import mock

from kitlib.lock import game, screen

from .helpers import StoreCase
from .test_cli import CliBase
from tests.platforms import windows_only


class FakeClock(object):
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


class Screen(StoreCase):
    def setUp(self):
        super().setUp()
        self.quns = [5]                     # QUNS_ACCEPTS_NOTIFICATIONS: nothing full-screen
        self.store.game_probes.update(quns=lambda: self.quns[0] if len(self.quns) == 1
                                      else self.quns.pop(0),
                                      foreground=lambda: "Game.exe")
        patch = mock.patch("kitlib.platform.NAME", "windows")
        patch.start()
        self.addCleanup(patch.stop)

    def test_nothing_full_screen_is_free(self):
        self.assertEqual(screen.check(self.store), (None, []))

    def test_a_full_screen_app_is_busy_and_named(self):
        self.quns = [2]
        self.assertEqual(screen.owner_screen(self.store), "a full-screen app is in front (Game.exe)")

    def test_an_exclusive_direct3d_app_is_busy(self):
        self.quns = [3]
        self.assertIn("Direct3D", screen.owner_screen(self.store))

    @windows_only('the real kernel32')
    def test_a_listed_game_running_is_busy_only_with_game_mode_on(self):
        game.write_list(self.store, enabled=False, games=[{"exe": "Game.exe", "name": "The Game"}])
        self.procs = [(4242, 1, "Game.exe")]
        self.assertIsNone(screen.owner_screen(self.store))
        game.write_list(self.store, enabled=True)
        self.assertEqual(screen.owner_screen(self.store), "game mode: The Game runs (pid 4242)")

    def test_a_failed_probe_counts_as_free_and_is_named(self):
        self.quns = [None]
        self.assertEqual(screen.check(self.store), (None, ["notification state"]))

        def broken():
            raise OSError("no")
        self.store.game_probes["quns"] = broken
        self.assertEqual(screen.check(self.store), (None, ["notification state"]))

    def test_a_failed_foreground_read_names_an_unknown_program(self):
        self.quns = [2]

        def broken():
            raise OSError("gone")
        self.store.game_probes["foreground"] = broken
        self.assertEqual(screen.owner_screen(self.store),
                         "a full-screen app is in front (unknown program)")

    def test_linux_is_always_free_and_reads_no_probe(self):
        self.quns = [2]
        with mock.patch("kitlib.platform.NAME", "linux"):
            self.assertEqual(screen.check(self.store), (None, []))

    def test_a_wait_ends_free_once_the_screen_frees(self):
        self.quns = [2, 2, 5]
        clock, said = FakeClock(), []
        got = screen.wait_free(self.store, 60, poll_s=2, clock=clock, sleep=clock.sleep,
                               on_wait=said.append)
        self.assertEqual(got, (True, None, 4.0, []))
        self.assertEqual(said, ["a full-screen app is in front (Game.exe)"])

    def test_a_wait_that_runs_out_is_busy(self):
        self.quns = [2]
        clock = FakeClock()
        free, reason, waited, _ = screen.wait_free(self.store, 5, poll_s=2, clock=clock,
                                                   sleep=clock.sleep)
        self.assertEqual((free, waited, clock.sleeps), (False, 5.0, [2, 2, 1]))
        self.assertIn("full-screen", reason)

    def test_a_zero_wait_looks_once(self):
        self.quns = [2]
        clock = FakeClock()
        self.assertFalse(screen.wait_free(self.store, 0, clock=clock, sleep=clock.sleep)[0])
        self.assertEqual(clock.sleeps, [])


class ScreenCli(CliBase):
    def test_free_is_exit_0(self):
        with mock.patch("kitlib.lock.screen.check", return_value=(None, [])):
            code, out, _ = self.call("screen", "--wait", "0")
        self.assertEqual((code, out.strip()), (0, "[machine-lock] screen: free"))

    def test_busy_is_exit_6_with_the_reason_and_failed_probes(self):
        with mock.patch("kitlib.lock.screen.check", return_value=("x is in front", ["game list"])):
            code, out, _ = self.call("screen", "--wait", "0")
        self.assertEqual((code, out.strip()),
                         (6, "[machine-lock] screen: busy: x is in front (probe failed: game list)"))

    def test_a_wait_says_waiting_once_then_free_after_its_seconds(self):
        clock, real = FakeClock(), screen.wait_free
        looks = [("x is in front", []), ("x is in front", []), (None, [])]
        with mock.patch("kitlib.lock.screen.check", side_effect=looks), \
                mock.patch("kitlib.lock.screen.wait_free",
                           lambda store, wait_s, on_wait: real(store, wait_s, clock=clock,
                                                               sleep=clock.sleep, on_wait=on_wait)):
            code, out, _ = self.call("screen", "--wait", "1m")
        self.assertEqual((code, out.splitlines()),
                         (0, ["[machine-lock] screen: waiting: x is in front",
                              "[machine-lock] screen: free after 4s"]))

    def test_a_bad_wait_is_usage(self):
        code, _, _ = self.call("screen", "--wait", "soon")
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
