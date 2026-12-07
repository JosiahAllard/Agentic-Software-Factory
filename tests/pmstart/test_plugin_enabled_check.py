"""kitlib.pmstart.plugin_enabled: the session-start line for an account folder whose settings.json
does not enable the pm-kit plugin (docs/pm-start.md, docs/machine-setup.md "Default mode"). Temp
folders only: no real account folder is read."""
import datetime
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib import pmstart
from tests.pmstart import HANDOFF_FAKE, keep_off_hub_site, keep_off_launcher_repos

NOW = datetime.datetime(2026, 10, 20, 9, 0)
PID = 'pm-kit@pm-kit'
FAKES = dict(pm_data=lambda: None, handoff=HANDOFF_FAKE, reminders={"read": lambda p: "[]"},
             liveness={"read": lambda p: "{}"}, repos={},
             foreground_lock={"read": lambda: 0},
             agent_temp={"env": lambda: "X:\\temp", "sweep_key": lambda: {"dir": "X:\\temp"},
                         "task_exists": lambda name: True})


def setUpModule():
    keep_off_launcher_repos()   # the other checks read nothing of this machine
    keep_off_hub_site()


class PluginEnabledTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='pmstart-plugin-enabled-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def folder(self, name, doc=None, raw=None):
        d = os.path.join(self.root, name)
        os.makedirs(d)
        if doc is not None:
            raw = json.dumps(doc).encode('utf-8')
        if raw is not None:
            with open(os.path.join(d, 'settings.json'), 'wb') as f:
                f.write(raw)
        return d

    def check(self, folders, packs=()):
        return pmstart.plugin_enabled(settings=object(), folders=folders, packs=list(packs))

    def test_absent_warns_true_and_false_are_silent(self):
        on = self.folder('.claude', {'enabledPlugins': {PID: True}})
        off = self.folder('.claude-off', {'enabledPlugins': {PID: False}})       # the owner's choice
        none = self.folder('.claude-none')                                       # no settings.json
        other = self.folder('.claude-other', {'enabledPlugins': {'x@y': True}, 'model': 'opus'})
        got = self.check([on, off, none, other])
        self.assertEqual(len(got), 1, got)
        self.assertIn('pm-kit plugin: not enabled in %s, %s' % (none, other), got[0])
        self.assertIn('/tools/machine_setup.py" --apply', got[0])
        self.assertIn('docs/machine-setup.md "Default mode"', got[0])
        self.assertEqual(self.check([on, off]), [])

    def test_a_pack_absent_where_the_core_is_enabled_is_its_own_line(self):
        pack = 'pm-kit-creative@pm-kit'
        on = self.folder('.claude', {'enabledPlugins': {PID: True}})
        has = self.folder('.claude-has', {'enabledPlugins': {PID: True, pack: True}})
        off = self.folder('.claude-off', {'enabledPlugins': {PID: True, pack: False}})   # the owner's choice
        core_off = self.folder('.claude-core-off', {'enabledPlugins': {PID: False}})
        none = self.folder('.claude-none')
        got = self.check([on, has, off, core_off, none], packs=[pack])
        self.assertEqual(len(got), 2, got)
        self.assertIn('pm-kit plugin: not enabled in %s' % none, got[0])
        self.assertTrue(got[1].startswith('pm-kit pack plugin %s: not enabled in %s: python "' % (pack, on)), got[1])
        self.assertIn('/tools/machine_setup.py" --apply', got[1])
        self.assertEqual(self.check([on], packs=[]), [])          # the export lists no pack

    def test_the_packs_default_to_those_the_exports_marketplace_lists(self):
        on = self.folder('.claude', {'enabledPlugins': {PID: True}})
        export = os.path.join(self.root, 'export')
        os.makedirs(os.path.join(export, '.claude-plugin'))
        with open(os.path.join(export, '.claude-plugin', 'marketplace.json'), 'w', encoding='utf-8') as f:
            json.dump({'name': 'pm-kit', 'plugins': [{'name': 'pm-kit'}, {'name': 'pm-kit-creative'}]}, f)
        got = pmstart.plugin_enabled(settings=mock.Mock(export_dir=export), folders=[on])
        self.assertEqual(len(got), 1, got)
        self.assertIn('pm-kit pack plugin pm-kit-creative@pm-kit: not enabled in %s' % on, got[0])

    def test_a_settings_file_that_is_not_a_json_object_is_named(self):
        bad = self.folder('.claude-bad', raw=b'[1, 2')
        got = self.check([bad])
        self.assertEqual(len(got), 1, got)
        self.assertIn('could not check the pm-kit plugin in %s' % bad, got[0])

    def test_a_loader_that_gives_none_checks_nothing(self):
        none = self.folder('.claude-none')
        with mock.patch.object(pmstart, 'plugin_settings', lambda: None):
            self.assertEqual(pmstart.plugin_enabled(folders=[none]), [])

    def test_in_the_checklist(self):
        none = self.folder('.claude-none')
        txt = pmstart.checklist({}, NOW, procs=[], plugin_enabled={"settings": object(), "folders": [none], "packs": []},
                                **FAKES)
        self.assertIn('- pm-kit plugin: not enabled in %s' % none, txt)


if __name__ == "__main__":
    unittest.main()
