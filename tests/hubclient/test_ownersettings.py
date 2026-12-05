"""kitlib.hubclient.ownersettings: the owner's coordinator switches, parsed and applied."""
import unittest

from kitlib.hubclient import ownersettings as OS
from kitlib.hubclient.errors import NotRunning


def switch(key, value):
    return {'setting': OS.COORDINATOR, 'key': key, 'value': value, 'version': 1}


class OwnerSettings(unittest.TestCase):
    def test_apply_sets_autostart_on_agent_entries_only(self):
        sessions = {'_note': {'agent': True}, 'kit': {'name': 'kit-a1', 'agent': True, 'autostart': False},
                    'plain': {'name': 'p'}, 'gone': {'name': 'g', 'agent': True}}
        out = OS.apply(sessions, {'_note': False, 'kit': True, 'plain': False, 'gone': False, 'none': True})
        self.assertIs(out['kit']['autostart'], True)
        self.assertIs(out['gone']['autostart'], False)
        self.assertEqual((out['_note'], out['plain']), ({'agent': True}, {'name': 'p'}))
        self.assertNotIn('none', out)
        self.assertIs(sessions['kit']['autostart'], False)          # the caller's dict is untouched

    def test_a_switch_on_an_extra_is_ignored(self):
        sessions = {'trainer': {'name': 'c-a1', 'agent': True, 'by': 'kit', 'autostart': False},
                    'blank': {'name': 'b-a1', 'agent': True, 'by': ''}}
        out = OS.apply(sessions, {'trainer': True, 'blank': True})
        self.assertIs(out['trainer']['autostart'], False)
        self.assertIs(out['blank']['autostart'], True)

    def test_toggles_from_docs_keeps_on_and_off_switches_only(self):
        docs = {OS.doc_id(OS.COORDINATOR, 'a'): switch('a', OS.ON),
                OS.doc_id(OS.COORDINATOR, 'b'): switch('b', OS.OFF),
                OS.doc_id(OS.COORDINATOR, 'c'): switch('c', 'maybe'),
                OS.doc_id(OS.CROSSOVER): {'setting': OS.CROSSOVER, 'value': 'full'}}
        self.assertEqual(OS.toggles_from_docs(docs), {'a': True, 'b': False})
        self.assertEqual(OS.doc_id(OS.COORDINATOR, 'a'), 'coordinator-a')

    def test_read_gives_on_and_off_as_bools_and_leaves_any_other_value_out(self):
        class Up(object):
            def get(self, path, timeout=None):
                return {'ok': True, 'toggles': {'a': 'on', 'b': 'off', 'c': 'x'}}
        self.assertEqual(OS.read(Up(), 1.5), ({'a': True, 'b': False}, None))

    def test_read_gives_the_class_name_when_the_hub_is_not_running(self):
        class Down(object):
            def get(self, path, timeout=None):
                raise NotRunning(8790)
        self.assertEqual(OS.read(Down(), 1.5), ({}, 'NotRunning'))


if __name__ == '__main__':
    unittest.main()
