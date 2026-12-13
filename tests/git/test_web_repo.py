"""kitlib.git.defaults.web_repo: a GitHub or GitLab remote URL read as (host, path parts), the one
parse hubsite.repoweb's web addresses and gate.ghactions's owner and repository both use."""
import unittest

from kitlib.git import defaults


class WebRepoTests(unittest.TestCase):

    def test_github_remotes_in_every_form_give_the_host_and_owner_repo(self):
        for remote in ('https://github.com/o/r.git', 'https://github.com/o/r', 'git@github.com:o/r.git',
                       'ssh://git@github.com/o/r.git', 'ssh://git@github.com:22/o/r',
                       'git://github.com/o/r', 'http://github.com/o/r',
                       'https://user:tok@github.com/o/r.git?x=1#f', ' https://GitHub.com/o/r/ ',
                       'github.com:o/r'):
            with self.subTest(remote=remote):
                self.assertEqual(defaults.web_repo(remote), ('github.com', ['o', 'r']))

    def test_gitlab_nests_groups_and_stops_at_its_own_routes(self):
        self.assertEqual(defaults.web_repo('git@gitlab.com:g/sub/r.git'),
                         ('gitlab.com', ['g', 'sub', 'r']))
        self.assertEqual(defaults.web_repo('https://gitlab.example.org/g/r'),
                         ('gitlab.example.org', ['g', 'r']))
        self.assertEqual(defaults.web_repo('https://gitlab.com/g/s/r/-/tree/main'),
                         ('gitlab.com', ['g', 's', 'r']))
        self.assertIsNone(defaults.web_repo('https://gitlab.com/-/x'))

    def test_another_host_a_local_path_or_junk_is_none(self):
        for remote in ('https://bitbucket.org/o/r', 'git@example.org:o/r', 'Z:/repos/r', '/srv/git/r',
                       'file:///x/r', 'https://github.com/onlyowner', 'https://github.com/o/../r',
                       'https://github.com/o/r r', '', None, 5, 'ftp://github.com/o/r',
                       'https://evilgitlab.com/o/r', 'https://github.com/o/r/x',
                       'https://github.com/o/r/tree/main', 'https://github.com/o/r/-/x',
                       'https://github.com/./r', 'https://[::1/o/r'):
            with self.subTest(remote=remote):
                self.assertIsNone(defaults.web_repo(remote))

    def test_the_parts_are_a_new_list_each_call(self):
        a = defaults.web_repo('https://github.com/o/r')
        a[1].append('x')
        self.assertEqual(defaults.web_repo('https://github.com/o/r'), ('github.com', ['o', 'r']))


if __name__ == '__main__':
    unittest.main()
