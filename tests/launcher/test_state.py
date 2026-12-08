"""kitlib.launcher.state: the launcher's state files are written whole and fsynced."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib.launcher import state


class WriteJsonTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, 'coord-restart.json')

    def test_the_temp_file_is_fsynced_before_it_replaces_the_file(self):
        order = []
        real = os.replace
        with mock.patch('os.fsync', side_effect=lambda fd: order.append('fsync')), \
                mock.patch('os.replace', side_effect=lambda a, b: order.append('replace') or real(a, b)):
            state.write_json(self.path, {'kit': {'seen_at': 1.0}})
        self.assertEqual(order, ['fsync', 'replace'])
        with open(self.path, encoding='utf-8') as f:
            self.assertEqual(json.load(f), {'kit': {'seen_at': 1.0}})



def agent(repo, **more):
    return dict({'repo': repo, 'agent': True, 'stem': 's', 'name': 's-a1'}, **more)


class RepoCoordinators(unittest.TestCase):
    """state.repo_coordinators: one coordinator per repo, its extras marked `by`."""

    def test_one_row_per_repo_with_its_extras(self):
        got = state.repo_coordinators({
            '_note': 'x', 'plain': {'repo': 'r', 'agent': False},
            'app-coordinator': agent('app'),
            'trainer-training': agent('app', by='app-coordinator'),
            'kit': agent('kit'), 'bad': 'not an object', 'repoless': agent('')})
        self.assertEqual([(r, k, x, p) for r, k, _, x, p in got],
                         [('app', 'app-coordinator', ['trainer-training'], None),
                          ('kit', 'kit', [], None)])

    def test_of_several_the_one_named_after_the_repo_is_the_coordinator(self):
        got = state.repo_coordinators({'kit': agent('kit'), 'scripts': agent('kit')})
        self.assertEqual([(r, k, p) for r, k, _, _, p in got], [('kit', 'kit', None)])

    def test_several_with_none_named_after_the_repo_is_a_problem(self):
        (repo, key, entry, _, problem), = state.repo_coordinators([('fleet', agent('pm')), ('agents', agent('pm'))])
        self.assertEqual((repo, key, entry), ('pm', None, None))
        self.assertIn('several coordinator entries (agents, fleet)', problem)

    def test_only_extras_is_a_problem(self):
        (_, key, _, extras, problem), = state.repo_coordinators({'c': agent('r', by='gone')})
        self.assertEqual((key, extras), (None, ['c']))
        self.assertIn('every entry of this repo has "by"', problem)

    def test_a_codex_or_unknown_host_entry_is_never_a_coordinator_switch(self):
        got = state.repo_coordinators({'kit': agent('kit'), 'kit-codex': dict(agent('kit'), host='codex'),
                                       'odd': dict(agent('odd'), host='nope')})
        self.assertEqual([(r, k, p) for r, k, _, _, p in got], [('kit', 'kit', None)])

    def test_an_empty_by_is_no_extra(self):
        self.assertIsNone(state.extra_of(agent('r', by='')))
        self.assertEqual(state.extra_of(agent('r', by='main')), 'main')


class HostOf(unittest.TestCase):
    """state.host_of / host_note: an entry's `host` (absent: the default), checked against hosts.json."""

    def test_absent_is_the_default_host_and_codex_is_read(self):
        from kitlib.host import registry
        self.assertEqual(state.host_of(agent('r'), 'k'), registry.default())
        self.assertIsNone(state.host_note(agent('r')))
        self.assertEqual(state.host_of(dict(agent('r'), host='codex'), 'k'), 'codex')
        self.assertEqual(state.host_note(dict(agent('r'), host='codex')), 'host codex')

    def test_an_unknown_host_or_a_codex_entry_without_agent_is_refused(self):
        with self.assertRaisesRegex(state.LaunchError, "sessions.json entry 'k': unknown host 'nope'"):
            state.host_of(dict(agent('r'), host='nope'), 'k')
        with self.assertRaisesRegex(state.LaunchError, "entry 'k': a codex entry must be a coordinator"):
            state.host_of({'repo': 'r', 'agent': False, 'host': 'codex'}, 'k')
        self.assertEqual(state.host_note(dict(agent('r'), host='nope')), "unknown host 'nope'")


if __name__ == '__main__':
    unittest.main()
