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

    def test_an_empty_by_is_no_extra(self):
        self.assertIsNone(state.extra_of(agent('r', by='')))
        self.assertEqual(state.extra_of(agent('r', by='main')), 'main')


if __name__ == '__main__':
    unittest.main()
