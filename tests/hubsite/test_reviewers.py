"""The demo reviewer roster (kitlib.hubsite.reviewers)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib.demosite import artifacts
from kitlib.hubsite import reviewers
from kitlib.hubsite.store import HubError

EMAIL = 'Reviewer.One@Example.com'


def write_roster(path, rows):
    """Write a roster file of `rows` ((name, email, [projects])) at `path`: a fixed pseudonym
    for a test that needs one (the roster draws its own)."""
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'reviewers': [{'name': n, 'email': e, 'projects': list(p)}
                                 for n, e, p in rows]}, f)


class RosterCase(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, reviewers.FILE_NAME)

    def roster(self):
        return reviewers.Roster(self.path)

    def raises(self, code, fn, *args):
        with self.assertRaises(HubError) as cm:
            fn(*args)
        self.assertEqual(cm.exception.code, code)
        return cm.exception


class LoadTest(RosterCase):

    def test_a_missing_file_is_an_empty_roster_with_no_note(self):
        r = self.roster()
        self.assertEqual((r.emails(), r.listing(), r.note), ((), [], ''))

    def test_a_file_that_is_no_roster_starts_empty_with_a_note(self):
        for text in ('not json', '[]', '{"reviewers": {}}',
                     '{"reviewers": [{"name": "x", "email": "a@b", "projects": []}]}',
                     '{"reviewers": [{"name": "reviewer-aaaaaa", "email": "a@b", '
                     '"projects": ["Bad Name"]}]}'):
            with open(self.path, 'w', encoding='utf-8') as f:
                f.write(text)
            r = self.roster()
            self.assertEqual(r.emails(), (), text)
            self.assertIn('started empty', r.note)
            self.assertIsNone(r.find('a@b'))

    def test_a_repeated_email_or_name_in_the_file_is_no_roster(self):
        write_roster(self.path, [('reviewer-aaaaaa', 'a@b.c', []),
                                 ('reviewer-bbbbbb', 'A@B.C ', [])])
        self.assertEqual(self.roster().emails(), ())
        write_roster(self.path, [('reviewer-aaaaaa', 'a@b.c', []),
                                 ('reviewer-aaaaaa', 'd@e.f', [])])
        self.assertEqual(self.roster().emails(), ())

    def test_an_unreadable_file_starts_empty_with_a_note_naming_no_path(self):
        os.mkdir(self.path)             # a folder where the file should be
        r = self.roster()
        self.assertEqual(r.emails(), ())
        self.assertIn('started empty', r.note)
        self.assertNotIn(self.dir, r.note)

    def test_json_nested_too_deep_is_no_roster_and_raises_nothing(self):
        # json.loads gives up on such nesting with RecursionError, not ValueError
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('[' * 200000)
        try:
            r = self.roster()
        except RecursionError:
            self.fail('a roster file nested too deep stopped the roster, and so the hub start')
        self.assertEqual((r.emails(), r.note),
                         ((), reviewers.UNREADABLE_NOTE % 'not a reviewer list'))

    def test_a_file_over_the_cap_is_not_read(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write(' ' * (reviewers.MAX_BYTES + 1))
        self.assertIn('started empty', self.roster().note)

    def test_the_owners_next_add_writes_over_a_bad_file(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('junk')
        r = self.roster()
        name = r.add(EMAIL, ['alpha'])
        self.assertEqual(r.note, '')
        self.assertEqual(self.roster().find(EMAIL), reviewers.Reviewer(name, frozenset(['alpha'])))


class FindTest(RosterCase):

    def test_find_compares_emails_as_access_does_and_gives_no_email(self):
        write_roster(self.path, [('reviewer-aaaaaa', 'reviewer.one@example.com', ['b', 'a'])])
        r = self.roster()
        got = r.find('  REVIEWER.one@EXAMPLE.com ')
        self.assertEqual(got, reviewers.Reviewer('reviewer-aaaaaa', frozenset(['a', 'b'])))
        self.assertEqual(got._fields, ('name', 'projects'))
        self.assertIsNone(r.find('reviewer.two@example.com'))
        self.assertIsNone(r.find(None))
        self.assertIsNone(r.find(''))

    def test_non_ascii_case_is_not_folded(self):
        write_roster(self.path, [('reviewer-aaaaaa', 'strasse@example.com', [])])
        self.assertIsNone(self.roster().find('straße@example.com'))


class ChangeTest(RosterCase):

    def test_add_draws_a_pseudonym_and_keeps_the_email_for_the_owner_alone(self):
        r = self.roster()
        name = r.add(EMAIL, ['alpha', 'beta'])
        self.assertRegex(name, reviewers.NAME)
        self.assertEqual(r.emails(), ('reviewer.one@example.com',))
        self.assertEqual(r.listing(), [{'name': name, 'email': 'reviewer.one@example.com',
                                        'projects': ['alpha', 'beta']}])
        # written through: a fresh roster reads it back
        self.assertEqual(self.roster().listing(), r.listing())

    def test_add_redraws_a_taken_pseudonym(self):
        r = self.roster()
        draws = iter(['reviewer-aaaaaa', 'reviewer-aaaaaa', 'reviewer-bbbbbb'])
        with mock.patch.object(reviewers, '_draw', lambda: next(draws)):
            self.assertEqual(r.add('a@b.c', []), 'reviewer-aaaaaa')
            self.assertEqual(r.add('d@e.f', []), 'reviewer-bbbbbb')

    def test_add_refuses_a_repeated_email_in_any_case(self):
        r = self.roster()
        r.add(EMAIL, [])
        e = self.raises('conflict', r.add, ' reviewer.ONE@example.com', ['x'])
        self.assertNotIn('example', str(e))
        self.assertEqual(len(r.listing()), 1)

    def test_add_refuses_a_blank_or_bad_email_and_bad_projects(self):
        r = self.roster()
        for bad in ('', '   ', 'no-at-sign', 'two@@x', 'a b@c.d', None, 7, '@x', 'x@'):
            self.assertEqual(self.raises('invalid', r.add, bad, []).field, 'email', bad)
        for bad in ('alpha', ['Alpha'], ['a/b'], [''], [1], ['x' * 65], None):
            self.assertEqual(self.raises('invalid', r.add, 'a@b.c', bad).field, 'projects', bad)
        too_many = ['p%d' % i for i in range(reviewers.MAX_PROJECTS + 1)]
        self.raises('invalid', r.add, 'a@b.c', too_many)
        self.assertEqual(r.listing(), [])
        self.assertFalse(os.path.exists(self.path))

    def test_a_project_name_is_one_the_artifact_store_files(self):
        r = self.roster()
        for i, good in enumerate((['a'], ['x' * 64], ['puzzle-box-2'])):
            self.assertTrue(artifacts.PROJECT.fullmatch(good[0]))
            self.assertRegex(r.add('r%d@b.c' % i, good), reviewers.NAME)
        for bad in (['-a'], ['a_b'], ['a.b'], ['x' * 65]):
            self.assertIsNone(artifacts.PROJECT.fullmatch(bad[0]))
            self.assertEqual(self.raises('invalid', r.add, 'z@b.c', bad).field, 'projects')

    def test_a_full_roster_refuses_another(self):
        r = self.roster()
        with mock.patch.object(reviewers, 'MAX_REVIEWERS', 2):
            r.add('a@b.c', [])
            r.add('d@e.f', [])
            self.raises('conflict', r.add, 'g@h.i', [])

    def test_set_projects_replaces_them(self):
        r = self.roster()
        name = r.add(EMAIL, ['alpha'])
        r.set_projects(name, ['beta'])
        self.assertEqual(r.find(EMAIL).projects, frozenset(['beta']))
        self.assertEqual(self.roster().find(EMAIL).projects, frozenset(['beta']))
        self.raises('not_found', r.set_projects, 'reviewer-zzzzzz', [])
        self.raises('invalid', r.set_projects, name, ['NO'])

    def test_remove_takes_the_reviewer_out(self):
        r = self.roster()
        name = r.add(EMAIL, ['alpha'])
        r.remove(name)
        self.assertIsNone(r.find(EMAIL))
        self.assertEqual(r.emails(), ())
        self.assertIsNone(self.roster().find(EMAIL))
        self.raises('not_found', r.remove, name)

    def test_a_failed_write_changes_nothing_for_add_and_set_projects(self):
        r = self.roster()
        name = r.add(EMAIL, ['alpha'])
        with mock.patch.object(reviewers.atomic, 'write_text', side_effect=PermissionError('x')):
            e = self.raises('store', r.add, 'd@e.f', [])
            self.assertIn('PermissionError', str(e))
            self.assertNotIn(self.dir, str(e))
            self.raises('store', r.set_projects, name, ['beta'])
        self.assertEqual(r.emails(), ('reviewer.one@example.com',))
        self.assertEqual(r.find(EMAIL).projects, frozenset(['alpha']))

    def test_a_failed_write_still_removes_until_the_restart_and_says_so(self):
        r = self.roster()
        name = r.add(EMAIL, ['alpha'])
        with mock.patch.object(reviewers.atomic, 'write_text', side_effect=OSError('disk')):
            e = self.raises('store', r.remove, name)
        self.assertIn('until the hub restarts', str(e))
        self.assertIsNone(r.find(EMAIL))
        # the file still holds the reviewer: the removal lasts for this run only
        self.assertIsNotNone(self.roster().find(EMAIL))

    def test_writes_go_through_the_atomic_writer_with_fsync(self):
        r = self.roster()
        with mock.patch.object(reviewers.atomic, 'write_text') as w:
            r.add(EMAIL, [])
        self.assertEqual(w.call_args.args[0], self.path)
        self.assertIs(w.call_args.kwargs.get('fsync'), True)


class RoutesTest(RosterCase):
    """The owner's demo reviewer routes (kitlib.hubsite.apidemo) through Api.call."""

    def setUp(self):
        super().setUp()
        from kitlib.hubsite import api
        from kitlib.hubsite.store import Store
        self.api_mod = api
        self.store = Store.open(os.path.join(self.dir, 'store'),
                                clock=lambda: '2026-01-02T03:04:05+00:00')
        self.addCleanup(self.store.close)
        self.roster_ = self.roster()
        self.api = api.Api(self.store, reviewers=self.roster_)

    def call(self, method, path, body=None, role='owner', api=None):
        return (api or self.api).call(method, self.api_mod.BASE + '/demo/reviewers' + path,
                                      role, body)

    def test_add_list_change_and_delete(self):
        status, obj = self.call('POST', '', {'email': EMAIL, 'projects': ['alpha']})
        self.assertEqual(status, 200)
        name = obj['name']
        self.assertRegex(name, reviewers.NAME)
        status, obj = self.call('GET', '')
        self.assertEqual(obj['reviewers'], [{'name': name, 'email': 'reviewer.one@example.com',
                                             'projects': ['alpha']}])
        self.assertEqual(self.call('POST', '/%s/projects' % name, {'projects': ['b']})[0], 200)
        self.assertEqual(self.roster_.find(EMAIL).projects, frozenset(['b']))
        self.assertEqual(self.call('POST', '/%s/delete' % name, {})[0], 200)
        self.assertIsNone(self.roster_.find(EMAIL))
        status, obj = self.call('POST', '/%s/delete' % name, {})
        self.assertEqual((status, obj['error']['code']), (404, 'not_found'))
        # the store is never written: the roster is its own file
        self.assertEqual(self.store.docs('demo'), {})

    def test_the_refusals(self):
        self.call('POST', '', {'email': EMAIL, 'projects': []})
        for body, code, field in (({'email': EMAIL, 'projects': []}, 'conflict', 'email'),
                                  ({'email': 'x', 'projects': []}, 'invalid', 'email'),
                                  ({'email': 'a@b.c'}, 'invalid', 'projects'),
                                  ({'email': 'a@b.c', 'projects': [], 'name': 'me'}, 'invalid',
                                   'name')):
            with self.subTest(body=body):
                status, obj = self.call('POST', '', body)
                self.assertEqual((obj['error']['code'], obj['error']['field']), (code, field))
        self.assertEqual(len(self.roster_.listing()), 1)

    def test_an_agent_is_refused_every_route_and_learns_no_email(self):
        name = self.roster_.add(EMAIL, ['alpha'])
        for method, path, body in (('GET', '', None),
                                   ('POST', '', {'email': 'a@b.c', 'projects': []}),
                                   ('POST', '/%s/projects' % name, {'projects': []}),
                                   ('POST', '/%s/delete' % name, {})):
            with self.subTest(method=method, path=path):
                status, obj = self.call(method, path, body, role='agent')
                self.assertEqual((status, obj['error']['code']), (403, 'forbidden'))
                self.assertNotIn('example', repr(obj))
        self.assertEqual([r['name'] for r in self.roster_.listing()], [name])
        self.assertEqual(self.roster_.find(EMAIL).projects, frozenset(['alpha']))

    def test_with_no_roster_every_route_is_unavailable(self):
        bare = self.api_mod.Api(self.store)
        for method, path, body in (('GET', '', None),
                                   ('POST', '', {'email': 'a@b.c', 'projects': []}),
                                   ('POST', '/reviewer-aaaaaa/delete', {})):
            status, obj = self.call(method, path, body, api=bare)
            self.assertEqual((status, obj['error']['code']), (503, 'unavailable'))


if __name__ == '__main__':
    unittest.main()
