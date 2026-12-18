"""kitlib.config.types.without_values and failure_text: a "could not check" line names a refused key
and its rule, never the value the owner wrote. Moved from tests/pmstart/test_hub_site.py (the PM
checklist's hub key and kit_sync lines, whose helper this was); the coordinator start and the hub
machine-check job use it now."""
import os
import unittest

from kitlib.config import ConfigError, pmdata
from kitlib.config import types as ktypes

TEAM = "hub.access.team must be an Access team name (one DNS label)"
AUD = "hub.access.aud must be an audience tag without spaces"
STORE = "hub.store must be an absolute path"


class WithoutValuesTest(unittest.TestCase):
    def test_each_rejected_value_goes_and_each_key_and_rule_stays(self):
        for said, left in (
                # an email-like and a tag-like value, as kitlib.config echoes them
                ("%s, not 'someone@mail.invalid'; %s, not '0f1e2d3c 4b5a6978'" % (TEAM, AUD), "%s; %s" % (TEAM, AUD)),
                ("%s, not 'made-up\\\\folder'" % STORE, STORE),
                # a value written with the other quote, with both, and with an escaped backslash
                ("%s, not \"it's@mail.invalid\"; %s, not 'a\\'b\"c@mail.invalid'; hub.port must be a whole number"
                 % (TEAM, AUD), "%s; %s; hub.port must be a whole number" % (TEAM, AUD)),
                ("%s, not 'ends in a backslash@mail.invalid\\\\'; %s, not 'tag one'" % (TEAM, AUD),
                 "%s; %s" % (TEAM, AUD)),
                # a value that holds the words a problem is joined and ended with
                ("%s, not 'x; %s, not y@mail.invalid'; %s, not 'tag one'" % (TEAM, AUD, AUD), "%s; %s" % (TEAM, AUD)),
                # a value over several lines, or with a run of spaces: all of it goes
                ("%s, not 'one@mail.invalid\n  two@mail.invalid'; %s, not 'tag   one'" % (TEAM, AUD),
                 "%s; %s" % (TEAM, AUD)),
                # a value that does not end as a written string does: cut, with what follows
                ("%s, not 'someone@mail.invalid; %s" % (TEAM, AUD), TEAM),
                ("%s, not \"someone@mail.invalid" % TEAM, TEAM),
                # a value that is not a string, as kitlib.config.pmdata echoes it: a number goes
                # alone, a list is cut with what follows
                ("pm_data: remote must be a branch or remote name, not 7; %s, not 'tag one'" % AUD,
                 "pm_data: remote must be a branch or remote name; %s" % AUD),
                ("pm_data: path must be an absolute path, not ['made-up@mail.invalid']; %s" % AUD,
                 "pm_data: path must be an absolute path")):
            with self.subTest(said=said):
                got = ktypes.without_values(said)
                self.assertEqual(got, left)
                for word in ("mail.invalid", "@", "0f1e2d3c", "made-up", "tag one", "'", '"'):
                    self.assertNotIn(word, got)

    def test_a_long_value_goes_whole(self):
        value = "someone@mail.invalid" + "x" * 1000
        said = "%s, not %r" % (TEAM, value)
        self.assertEqual(ktypes.without_values("%s; %s" % (said, said)), "%s; %s" % (TEAM, TEAM))


class FailureTextTest(unittest.TestCase):
    def test_a_config_refusal_loses_its_values(self):
        e = ConfigError("%s, not 'someone@mail.invalid'" % TEAM)
        self.assertEqual(ktypes.failure_text(e), TEAM)

    def test_a_pm_data_refusal_loses_its_values(self):
        for bad, rule in (({"path": os.path.abspath(os.sep + "SECRETPATH"), "branch": "SECRET BR",
                            "remote": 7654321},
                           "pm_data: branch must be a branch or remote name; "
                           "remote must be a branch or remote name"),
                          ({"path": ["SECRETPATH"]}, "pm_data: path must be an absolute path")):
            with self.subTest(bad=bad):
                with self.assertRaises(pmdata.PmDataError) as cm:
                    pmdata.check_settings(bad, "pm_data")
                self.assertIn("SECRET", str(cm.exception))      # the value the line must not show
                got = ktypes.failure_text(cm.exception)
                self.assertEqual(got, rule)
                for word in ("SECRET", "7654321", ", not "):
                    self.assertNotIn(word, got)

    def test_any_other_error_keeps_its_own_text(self):
        self.assertEqual(ktypes.failure_text(OSError("x, not 'y'")), "x, not 'y'")


if __name__ == '__main__':
    unittest.main()
