"""kitlib.config.pm.machine_config: the whole file as a dict, {} for a missing file, ConfigError for a
non-object or unparsable one. kitlib.config.pm.repo_group: the guard_repo_groups walk the guard's
group reach (kitlib.guard.jail.group_tops) and the pin bump (kitlib.landing.pinbump) share, and
group_names, which names the groups on the same walk."""
import json
import os
import tempfile
import unittest

from kitlib.config import ConfigError
from kitlib.config import pm as pmconfig


class MachineConfigTest(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "config.json")

    def write(self, text, encoding="utf-8"):
        with open(self.path, "w", encoding=encoding) as f:
            f.write(text)

    def test_missing_file_gives_empty_dict(self):
        self.assertEqual(pmconfig.machine_config(self.path), {})

    def test_a_file_that_cannot_be_used_is_a_config_error_naming_it(self):
        for text in ("[1]", "{not json"):
            with self.subTest(text):
                self.write(text)
                with self.assertRaises(ConfigError) as cm:
                    pmconfig.machine_config(self.path)
                self.assertIn(self.path, str(cm.exception))

    def test_reads_the_whole_file_with_a_bom(self):
        data = {"launcher": {"accounts": {"2": ["~/.claude"]}}, "pm_start": {"hub": {}}}
        self.write(json.dumps(data), encoding="utf-8-sig")
        self.assertEqual(pmconfig.machine_config(self.path), data)


def fold(path):
    """A stand-in for the real fold: case only, so the tests need no folder on disk."""
    return path.lower()


class RepoGroupTest(unittest.TestCase):
    def group(self, table, own, keep=None):
        return pmconfig.repo_group(table, own, real=fold, keep=keep)

    def test_no_own_or_no_table_gives_none(self):
        table = {"g": ["A", "B"]}
        self.assertEqual(self.group(table, None), [])
        for bad in (None, ["A", "B"], "g"):
            with self.subTest(bad):
                self.assertEqual(self.group(bad, "a"), [])

    def test_note_keys_and_non_lists_are_no_group(self):
        table = {"_about": ["A", "B"], "comment": ["A", "C"], "g": "A", "h": {"A": "D"},
                 "real": ["A", "E"]}
        self.assertEqual(self.group(table, "a"), ["E"])

    def test_keep_filters_before_the_own_test(self):
        table = {"g": ["A", "B"], "h": ["A2", "C"]}
        keep = lambda p: p != "A"     # noqa: E731 - own's entry in g fails keep
        self.assertEqual(self.group(table, "a", keep=keep), [])
        self.assertEqual(self.group(table, "a2", keep=keep), ["C"])

    def test_non_string_entries_are_skipped(self):
        table = {"g": ["A", 3, None, ["B"], "C"]}
        self.assertEqual(self.group(table, "a"), ["C"])

    def test_first_spelling_is_kept_across_groups(self):
        table = {"g": ["A", "Bee"], "h": ["a", "BEE", "C"]}
        self.assertEqual(self.group(table, "a"), ["Bee", "C"])

    def test_own_listed_in_two_groups_is_left_out(self):
        table = {"g": ["A", "B"], "h": ["a", "C"], "i": ["D", "E"]}
        self.assertEqual(self.group(table, "a"), ["B", "C"])


class GroupNamesTest(unittest.TestCase):
    """kitlib.config.pm.group_names: the names of the groups that list own, sorted, by repo_group's
    walk (the kit header's group rules, kitlib.hookrun.header)."""

    def test_the_groups_listing_own_in_name_order(self):
        table = {"zeta": ["A", "B"], "alpha": ["a", "C"], "mid": ["D", "E"], "_about": ["A"], "s": "A"}
        self.assertEqual(pmconfig.group_names(table, "a", real=fold), ["alpha", "zeta"])

    def test_no_own_no_table_or_no_listing_gives_none(self):
        self.assertEqual(pmconfig.group_names({"g": ["A"]}, None, real=fold), [])
        self.assertEqual(pmconfig.group_names(["A"], "a", real=fold), [])
        self.assertEqual(pmconfig.group_names({"g": ["B"]}, "a", real=fold), [])

    def test_keep_filters_as_in_repo_group(self):
        keep = lambda p: p != "A"     # noqa: E731
        self.assertEqual(pmconfig.group_names({"g": ["A", "B"]}, "a", real=fold, keep=keep), [])


if __name__ == "__main__":
    unittest.main()
