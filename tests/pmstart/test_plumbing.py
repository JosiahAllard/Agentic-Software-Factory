"""kitlib.pmstart's machine-facing helpers with their system calls faked: the
repository name lookup, the pm_data settings read and kit_sync's cannot-read lines."""
import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from kitlib import pmstart

from kitlib.config import pm as pmconfig
from kitlib.config import pmdata
from kitlib.git import cmd as gitcmd, refs, repo
from tests.platform import fakeproc

KIT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def ran(rc=0, out=b"", err=b""):
    return SimpleNamespace(returncode=rc, stdout=out, stderr=err)


class ToplevelTest(unittest.TestCase):

    def test_names_the_repository_holding_the_path(self):
        with mock.patch.object(gitcmd, "subprocess_run", return_value=ran(out=b"C:/x/MyRepo\n")):
            self.assertEqual(pmconfig._toplevel(KIT), "MyRepo")

    def test_reads_the_name_as_utf8_whatever_the_locale(self):
        # git writes UTF-8; fakeproc decodes text=True alone with cp1252, which has no 0x81
        for out, name in ((b"C:/x/caf\xc3\xa9\n", "caf\xe9"), (b"C:/x/\xc3\x81rbol\n", "\xc1rbol")):
            with self.subTest(name=name), mock.patch.object(
                    gitcmd, "subprocess_run", fakeproc.bytes_run(out)):
                self.assertEqual(pmconfig._toplevel(KIT), name)

    def test_outside_a_repository_or_without_git_gives_none(self):
        with mock.patch.object(gitcmd, "subprocess_run", return_value=ran(rc=128, out=b"C:/x/MyRepo\n")):
            self.assertIsNone(pmconfig._toplevel(KIT))
        for exc in (OSError("no git"), subprocess.TimeoutExpired("git", 4)):
            with mock.patch.object(gitcmd, "subprocess_run", side_effect=exc):
                self.assertIsNone(pmconfig._toplevel(KIT))


class PmDataSettingsTest(unittest.TestCase):

    def test_reads_the_machine_settings(self):
        with mock.patch.object(pmdata, "machine_settings", return_value={"path": "p"}):
            self.assertEqual(pmstart.pm_data_settings(), {"path": "p"})


class KitSyncCannotReadTest(unittest.TestCase):
    """Each git read kit_sync makes, failing, gives one 'kit not updated' line naming what failed."""

    SETTINGS = {"path": "D:/data"}

    def setUp(self):
        for target, name, value in ((repo, "main_checkout_toplevel", "D:/kit"),
                                    (refs, "current_branch", ("main", "")),
                                    (refs, "merge_in_progress", (False, "")),
                                    (gitcmd, "run_text", ("\n".join("D:/kit/.git/none%d" % i for i in range(4)), None)),
                                    (refs, "is_clean", (True, "")),
                                    (gitcmd, "run", ("", ""))):
            p = mock.patch.object(target, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch("kitlib.records.landing.LandingLock")
        p.start().return_value.read.return_value = None
        self.addCleanup(p.stop)

    def test_each_failed_read(self):
        cases = ((repo, "main_checkout_toplevel", None, "no git checkout found for D:/data"),
                 (refs, "current_branch", (None, "bad"), "cannot read the kit's branch: bad"),
                 (refs, "merge_in_progress", (None, "bad"),
                  "cannot tell whether a merge is in progress: bad"),
                 (gitcmd, "run_text", (None, "bad"), "cannot look for a cherry-pick, revert, rebase or am in progress: bad"),
                 (refs, "is_clean", (None, "bad"), "cannot read the kit's status: bad"))
        for target, name, value, text in cases:
            with self.subTest(name), mock.patch.object(target, name, return_value=value):
                self.assertEqual(pmstart.kit_sync(self.SETTINGS), ["kit not updated: " + text])

    def test_the_operation_markers_are_one_git_call(self):
        with mock.patch.object(gitcmd, "run_text", return_value=("\n".join(
                "D:/kit/.git/none%d" % i for i in range(4)), None)) as run_text:
            pmstart.kit_sync(self.SETTINGS)
        self.assertEqual(run_text.call_count, 1)
        args = run_text.call_args[0][0]
        self.assertEqual([a for a in args if a != "--git-path" and not a.startswith("rev-parse")
                          and not a.startswith("--path")],
                         [n for n, _ in pmstart._OPERATIONS])

    def test_the_second_marker_present_is_named(self):
        out = "\n".join(["D:/kit/.git/none0", os.path.join(KIT, "kitlib"), "D:/kit/.git/none2",
                         "D:/kit/.git/none3"])
        with mock.patch.object(gitcmd, "run_text", return_value=(out, None)):
            self.assertEqual(pmstart.kit_sync(self.SETTINGS),
                             ["kit not updated: a revert is in progress in the kit checkout"])

    def test_failed_ancestry_reads(self):
        with mock.patch.object(refs, "is_ancestor", return_value=(None, "bad")):
            self.assertEqual(pmstart.kit_sync(self.SETTINGS), ["kit not updated: bad"])
        with mock.patch.object(refs, "is_ancestor", side_effect=[(False, ""), (None, "worse")]):
            self.assertEqual(pmstart.kit_sync(self.SETTINGS), ["kit not updated: worse"])


if __name__ == "__main__":
    unittest.main()
