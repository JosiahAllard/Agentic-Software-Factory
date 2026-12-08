"""kitlib.launcher.lookup.down_entries: the sessions.json entries that should run and do not."""
import unittest

from kitlib.launcher import lookup


class DownEntries(unittest.TestCase):
    def test_lists_named_entries_not_running_and_not_switched_off(self):
        sessions = {'_note': 'x',
                    'up': {'name': 'up-a1'},
                    'down': {'name': 'down-a1'},
                    'off': {'name': 'off-a1', 'autostart': False},
                    'nameless': {'stem': 'n'},
                    'bad': 'not an object'}
        self.assertEqual(lookup.down_entries(sessions, {'up-a1'}), [('down', {'name': 'down-a1'})])

    def test_the_name_match_is_exact(self):
        self.assertEqual([k for k, _ in lookup.down_entries({'k': {'name': 'k-a1'}}, {'k-a1-r2', 'K-A1'})],
                         ['k'])

    def test_an_extra_is_its_coordinators_to_start(self):
        sessions = {'main': {'name': 'main-a1'}, 'trainer': {'name': 'trainer-a1', 'agent': True, 'by': 'main'}}
        self.assertEqual([k for k, _ in lookup.down_entries(sessions, set())], ['main'])

    def test_an_entry_of_another_or_an_unknown_host_is_skipped_on_its_own(self):
        # Never started as a Claude session; a bad host is no raise for the whole list.
        sessions = {'good': {'name': 'good-a1', 'agent': True},
                    'codex': {'name': 'kit-coordinator-codex', 'agent': True, 'host': 'codex'},
                    'odd': {'name': 'odd-a1', 'agent': True, 'host': 'nope'}}
        self.assertEqual([k for k, _ in lookup.down_entries(sessions, set())], ['good'])


if __name__ == '__main__':
    unittest.main()
