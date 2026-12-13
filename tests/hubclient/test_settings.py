"""kitlib.hubclient.settings and the machine config's `hub` key. Every machine config here is a
file in a temp home; the real one is never read."""
import os
import shutil
import tempfile
import unittest

from kitlib import config
from kitlib.config import user
from kitlib.hubclient import settings
from tests.home import machine_config, pm_repo


class HomeCase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix='kit-hub-home-')
        self.addCleanup(shutil.rmtree, self.home, True)
        self.data = os.path.join(self.home, 'data')
        # The fenced PM repository, with no kit-pm-data.json record: no pm_data, as a machine
        # config without the key had before pm_data was derived (a pm_data.path makes one).
        pm_repo(self, record=False)

    def write(self, body):
        """The machine config `body`, in the fenced PM repository's two files (tests.home)."""
        machine_config(self.home, body, case=self)

    def refused(self, hub, why):
        self.write({'hub': hub})
        with self.assertRaises(config.ConfigError, msg=repr(hub)) as cm:
            settings.load(home=self.home)
        self.assertIn(why, str(cm.exception))


class MachineConfigKeyTest(HomeCase):
    """kitlib.config.user knows the key and checks only that it is an object."""

    def test_a_machine_config_holding_a_hub_object_is_accepted(self):
        hub = {'port': 8790, 'access': {'team': 'example-team', 'aud': 'tag', 'emails': []}}
        self.write({'hub': hub, 'pm_data': {'path': self.data}})
        self.assertEqual(user.user_config(self.home)['hub'], hub)

    def test_a_hub_value_that_is_not_an_object_is_refused(self):
        for bad in (['x'], 'x', 8790, True):
            self.write({'hub': bad})
            with self.assertRaises(config.ConfigError, msg=repr(bad)) as cm:
                user.user_config(self.home)
            self.assertIn('hub must be an object', str(cm.exception))

    def test_the_key_is_unset_by_default(self):
        self.assertIsNone(user.user_config(self.home)['hub'])
        self.assertEqual(user.failing_keys({'hub': {}}), [])
        self.assertEqual(user.failing_keys({'hub': []}), ['hub'])


class DefaultsTest(HomeCase):
    def test_no_machine_config_gives_the_defaults(self):
        s = settings.load(home=self.home)
        self.assertEqual((s.port, s.tunnel_port), (8790, 8791))
        self.assertIsNone(s.store)
        self.assertEqual((s.commit_every_s, s.backlog_refresh_s), (60, 300))
        self.assertIs(s.push, False)
        self.assertEqual(s.access, settings.Access('', '', ()))
        self.assertEqual(s.access.allowed_emails, frozenset())
        self.assertIsNone(s.demo)                   # the demo listener is off

    def test_a_machine_config_without_the_key_gives_the_defaults(self):
        self.write({'pm_start': {}})
        self.assertEqual(settings.load(home=self.home), settings.settings(None))

    def test_an_empty_hub_object_gives_the_defaults(self):
        self.write({'hub': {'_about': 'a note'}})
        self.assertEqual(settings.load(home=self.home), settings.settings(None))

    def test_the_store_defaults_to_the_hub_folder_of_the_data_worktree_and_push_to_on(self):
        self.write({'pm_data': {'path': self.data}})
        s = settings.load(home=self.home)
        self.assertEqual(s.store, os.path.join(self.data, 'hub'))
        self.assertIs(s.push, True)

    def test_the_home_may_come_from_an_environment(self):
        self.write({'hub': {'port': 9001}})
        self.assertEqual(settings.load({'USERPROFILE': self.home}).port, 9001)
        self.assertEqual(settings.load({'HOME': self.home}).port, 9001)

    def test_loading_writes_nothing(self):
        settings.load(home=self.home)
        self.assertEqual(os.listdir(self.home), [])


class ValuesTest(HomeCase):
    def test_every_field_is_carried(self):
        store = os.path.join(self.home, 'store')
        self.write({'pm_data': {'path': self.data},
                    'hub': {'port': 9001, 'tunnel_port': 9002, 'store': store, 'commit_every_s': 5,
                            'push': False, 'backlog_refresh_s': 600,
                            'access': {'team': 'example-team', 'aud': 'abc123',
                                       'emails': ['a@example.invalid']},
                            'demo': {'port': 9003, 'aud': 'def456'}}})
        s = settings.load(home=self.home)
        self.assertEqual(s, settings.Settings(
            9001, 9002, store, 5, False, 600,
            settings.Access('example-team', 'abc123', ('a@example.invalid',)),
            settings.Demo(9003, 'def456')))

    def test_a_leftover_relay_key_of_the_retired_setting_is_ignored(self):
        for relay in ({'source': 'https://example.invalid/a'}, {'source': None}, None, True):
            self.write({'hub': {'port': 9001, 'relay': relay}})
            s = settings.load(home=self.home)
            self.assertEqual(s, settings.settings({'port': 9001}))
            self.assertFalse(hasattr(s, 'relay'))

    def test_a_null_is_unset_where_unset_has_a_meaning(self):
        self.write({'hub': {'store': None, 'push': None, 'access': None, 'demo': None}})
        self.assertEqual(settings.load(home=self.home), settings.settings(None))
        self.write({'hub': {'access': {'team': None, 'aud': None, 'emails': None}}})
        self.assertEqual(settings.load(home=self.home), settings.settings(None))
        self.refused({'port': None}, 'port must be a whole number')

    def test_the_email_allow_list_is_normalised_for_comparison(self):
        a = settings.settings({'access': {'emails': ['  Owner@Example.INVALID ', 'b@example.invalid',
                                                     'owner@example.invalid']}}).access
        self.assertEqual(a.emails, ('owner@example.invalid', 'b@example.invalid'))
        self.assertEqual(a.allowed_emails, frozenset(a.emails))
        self.assertTrue(a.allows('OWNER@example.invalid\n'))
        self.assertFalse(a.allows('c@example.invalid'))

    def test_an_access_made_by_hand_holds_the_normalised_emails_too(self):
        a = settings.Access('t', 'a', [' B@Example.invalid', 'b@example.invalid', '', 7, 'A@example.invalid'])
        self.assertEqual(a.emails, ('b@example.invalid', 'a@example.invalid'))
        self.assertEqual(a._replace(team='u').emails, a.emails)
        for e in a.emails:
            self.assertTrue(a.allows(e))

    def test_replacing_or_remaking_an_access_normalises_the_emails(self):
        a = settings.Access('t', 'a', ())._replace(emails=[' A@Example.invalid ', 'a@example.invalid'])
        self.assertEqual(a.emails, ('a@example.invalid',))
        self.assertTrue(a.allows('a@example.invalid'))
        b = settings.Access._make(['t', 'a', [' B@Example.invalid ']])
        self.assertEqual(b.emails, ('b@example.invalid',))
        self.assertEqual(b.allowed_emails, frozenset(['b@example.invalid']))
        self.assertIsInstance(a, settings.Access)

    def test_a_sharp_s_and_a_double_s_are_two_different_emails(self):
        sharp, double = 'user@straße.invalid', 'user@strasse.invalid'
        self.assertNotEqual(settings.normalise_email(sharp), settings.normalise_email(double))
        a = settings.Access('t', 'a', [sharp])
        self.assertTrue(a.allows(sharp))
        self.assertFalse(a.allows(double))
        self.assertEqual(settings.Access('t', 'a', [sharp, double]).emails, (sharp, double))
        self.assertTrue(settings.Access('t', 'a', ['USER@Example.INVALID']).allows('user@example.invalid'))
        self.assertTrue(settings.Access('t', 'a', ['user@example.invalid']).allows(' User@EXAMPLE.invalid'))

    def test_push_defaults_on_only_for_the_store_in_the_data_worktree(self):
        store = os.path.join(self.home, 'elsewhere')
        self.write({'pm_data': {'path': self.data}})
        self.assertIs(settings.load(home=self.home).push, True)
        self.write({'pm_data': {'path': self.data}, 'hub': {'store': store}})
        self.assertIs(settings.load(home=self.home).push, False)
        self.write({'pm_data': {'path': self.data}, 'hub': {'store': store, 'push': True}})
        self.assertIs(settings.load(home=self.home).push, True)
        self.write({'pm_data': {'path': self.data}, 'hub': {'push': False}})
        self.assertIs(settings.load(home=self.home).push, False)
        self.write({'hub': {'store': store}})
        self.assertIs(settings.load(home=self.home).push, False)

    def test_the_timer_bounds_are_exact(self):
        for key, lo, hi in (('commit_every_s', 1, 3600), ('backlog_refresh_s', 30, 86400)):
            for ok in (lo, hi):
                self.assertEqual(getattr(settings.settings({key: ok}), key), ok)
            for bad in (lo - 1, hi + 1):
                self.refused({key: bad}, '%s must be a whole number from %d to %d' % (key, lo, hi))

    def test_an_empty_allow_list_allows_nobody(self):
        a = settings.settings(None).access
        for email in ('', ' ', None, 'a@example.invalid'):
            self.assertFalse(a.allows(email), repr(email))


class RefusalTest(HomeCase):
    def test_a_key_that_would_name_an_address_or_an_identity_is_unknown(self):
        for key in ('bind', 'public_url', 'owner_logins', 'host'):
            self.refused({key: '0.0.0.0'}, 'unknown key(s) %s' % key)

    def test_a_bad_port_is_refused(self):
        for key in ('port', 'tunnel_port'):
            for bad in (0, -1, 65536, '8790', 8790.0, True):
                self.refused({key: bad}, '%s must be a whole number' % key)

    def test_the_two_ports_must_differ(self):
        self.refused({'port': 9000, 'tunnel_port': 9000}, 'must differ')
        self.refused({'port': 8791}, 'must differ')
        self.refused({'tunnel_port': 8790}, 'must differ')

    def test_a_demo_object_needs_a_port_of_its_own(self):
        for bad, why in (({}, 'demo needs "port"'),
                         ({'port': 9003, 'host': 'x'}, 'unknown key(s) host'),
                         ({'port': None}, 'demo.port must be a whole number'),
                         ({'port': 0}, 'demo.port must be a whole number'),
                         ({'port': '9003'}, 'demo.port must be a whole number'),
                         ([9003], 'demo must be an object')):
            self.refused({'demo': bad}, why)
        # never a port of the local or the tunnel listener, set or default
        for hub, other in (({}, 8790), ({}, 8791), ({'port': 9000}, 9000),
                           ({'tunnel_port': 9001}, 9001)):
            key = 'tunnel_port' if other in (8791, 9001) else 'port'
            self.assertEqual(settings.check(dict(hub, demo={'port': other})),
                             ['hub.demo.port and hub.%s must differ' % key])
        self.refused({'demo': {'port': 8790}}, 'must differ')
        self.assertEqual(settings.settings({'port': 9000, 'demo': {'port': 8790}}).demo,
                         settings.Demo(8790))

    def test_the_demo_audience_tag_is_optional_and_never_the_owners(self):
        same = {'access': {'team': 't', 'aud': 'abc123', 'emails': ['a@example.invalid']},
                'demo': {'port': 9003, 'aud': 'abc123'}}
        self.assertEqual(settings.check(same), [
            'hub.demo.aud and hub.access.aud must differ: the demo needs its own Access '
            'application'])
        self.refused(same, 'must differ')
        self.assertEqual(settings.settings({'demo': {'port': 9003}}).demo,
                         settings.Demo(9003, ''))
        self.assertEqual(settings.Demo(9003).aud, '')
        self.assertEqual(settings.settings({'demo': {'port': 9003, 'aud': None}}).demo.aud, '')
        for bad in ('', 'two words', 7):
            self.refused({'demo': {'port': 9003, 'aud': bad}}, 'demo.aud')
        # a demo with no owner's application at all is its own
        self.assertEqual(settings.settings({'access': {'team': 't'},
                                            'demo': {'port': 9003, 'aud': 'abc123'}}).demo,
                         settings.Demo(9003, 'abc123'))

    def test_the_demo_artifact_store_is_carried_in_bytes_with_its_defaults(self):
        folder = os.path.join(self.home, 'artifacts')
        self.assertIsNone(settings.settings({'demo': {'port': 9003}}).demo.artifacts)
        self.assertIsNone(settings.settings({'demo': {'port': 9003, 'artifacts': None}})
                          .demo.artifacts)
        got = settings.settings({'demo': {'port': 9003, 'artifacts': {'dir': folder}}})
        self.assertEqual(got.demo, settings.Demo(9003, artifacts=settings.Artifacts(
            folder, 2048 << 20, 20480 << 20, None)))
        got = settings.settings({'demo': {'port': 9003, 'artifacts': {
            'dir': folder, 'max_file_mib': 5, 'max_total_mib': 7, 'kinds': []}}})
        self.assertEqual(got.demo.artifacts, settings.Artifacts(folder, 5 << 20, 7 << 20, ()))
        got = settings.settings({'demo': {'port': 9003, 'artifacts': {
            'dir': folder, 'kinds': ['download', 'whatever']}}})
        self.assertEqual(got.demo.artifacts.kinds, ('download', 'whatever'))   # the Store judges

    def test_the_demo_day_bound_defaults_to_three_and_is_in_range(self):
        folder = os.path.join(self.home, 'artifacts')
        got = settings.settings({'demo': {'port': 9003, 'artifacts': {'dir': folder}}})
        self.assertEqual(got.demo.artifacts.max_per_day, 3)
        got = settings.settings({'demo': {'port': 9003, 'artifacts': {
            'dir': folder, 'max_versions_per_day': 1000}}})
        self.assertEqual(got.demo.artifacts.max_per_day, 1000)
        for bad in (0, 1001, '3', 1.5):
            with self.subTest(max_versions_per_day=bad):
                self.refused({'demo': {'port': 9003, 'artifacts': {
                    'dir': folder, 'max_versions_per_day': bad}}},
                    'max_versions_per_day must be a whole number')

    def test_a_demo_artifact_store_needs_a_folder_caps_in_range_and_word_kinds(self):
        folder = os.path.join(self.home, 'artifacts')
        for bad, why in (({}, 'artifacts needs "dir"'),
                         ({'dir': None}, 'artifacts.dir must be'),
                         ({'dir': 'rel'}, 'artifacts.dir must be an absolute path'),
                         ({'dir': folder, 'size': 1}, 'unknown key(s) size'),
                         ({'dir': folder, 'max_file_mib': 0}, 'max_file_mib must be a whole number'),
                         ({'dir': folder, 'max_total_mib': 1048577},
                          'max_total_mib must be a whole number'),
                         ({'dir': folder, 'kinds': 'download'}, 'kinds must be a list'),
                         ({'dir': folder, 'kinds': ['Download']}, 'kinds[0] must be'),
                         ({'dir': folder, 'kinds': ['site', 'site']},
                          'artifacts.kinds names site more than once'),
                         ([folder], 'artifacts must be an object')):
            self.refused({'demo': {'port': 9003, 'artifacts': bad}}, why)

    def view(self, **kw):
        """A demo object with a view block of `kw` over a good one."""
        view = dict({'port': 9004, 'host': 'view.example.com',
                     'sites': [{'project': 'puzzlebox', 'version': '1.0'}]}, **kw)
        return {'demo': {'port': 9003, 'view': view}}

    def test_the_demo_view_is_carried_with_its_sites(self):
        self.assertIsNone(settings.settings({'demo': {'port': 9003}}).demo.view)
        self.assertIsNone(settings.settings({'demo': {'port': 9003, 'view': None}}).demo.view)
        got = settings.settings(self.view(sites=[
            {'project': 'puzzlebox', 'version': '1.0'},
            {'project': 'puzzlebox', 'version': '1.1', 'isolated': True,
             'connect': ['https://api.example.com', 'https://x-1.example.org:8443']}]))
        self.assertEqual(got.demo.view, settings.View(9004, 'view.example.com', (
            settings.Site('puzzlebox', '1.0', False, ()),
            settings.Site('puzzlebox', '1.1', True,
                          ('https://api.example.com', 'https://x-1.example.org:8443')))))
        self.assertEqual(settings.settings(self.view(sites=[])).demo.view.sites, ())
        self.assertEqual(settings.settings(self.view(sites=None)).demo.view.sites, ())

    def test_a_view_port_of_another_listener_is_refused(self):
        for port, key in ((9003, 'demo.port'), (8790, 'port'), (8791, 'tunnel_port')):
            with self.subTest(port=port):
                self.assertEqual(settings.check(self.view(port=port)),
                                 ['hub.demo.view.port and hub.%s must differ' % key])
        self.refused(dict(self.view(port=9000), port=9000), 'must differ')

    def test_a_view_host_is_one_lower_case_dns_name_of_two_labels_or_more(self):
        for good in ('view.example.com', 'a.b', 'x-1.example.org'):
            with self.subTest(host=good):
                self.assertEqual(settings.check(self.view(host=good)), [])
        for bad in ('View.example.com', 'view', 'view.example.com.', '.example.com',
                    '-a.example.com', 'a-.example.com', 'view.example.com:443',
                    'https://view.example.com', 'view.example.com/x', '*.example.com',
                    'view example.com', 'view.example.com\r\nX: y', "view.example.com'",
                    'view.example.com;', '', None, 7, 'a' * 64 + '.example.com'):
            with self.subTest(host=bad):
                self.refused(self.view(host=bad), 'demo.view.host must be')

    def test_a_connect_origin_is_https_a_host_and_an_optional_port_and_nothing_else(self):
        site = {'project': 'puzzlebox', 'version': '1.0'}
        for bad in ('http://api.example.com', 'https://api.example.com/', 'https://api.example.com/x',
                    'https://*.example.com', 'https://api.example.com;', "https://api.example.com'",
                    'https://api.example.com https://evil.example', 'https://api.example.com\n',
                    'https://API.example.com', 'https://api.example.com:', 'https://api.example.com:123456',
                    'wss://api.example.com', 'api.example.com', '*', "'self'", '', 7):
            with self.subTest(connect=bad):
                self.refused(self.view(sites=[dict(site, connect=[bad])]),
                             'demo.view.sites[0].connect[0] must be')
        self.refused(self.view(sites=[dict(site, connect='https://api.example.com')]),
                     'connect must be a list')

    def test_a_site_entry_names_a_project_and_a_version_once(self):
        site = {'project': 'puzzlebox', 'version': '1.0'}
        for bad, why in (({'project': 'puzzlebox'}, 'needs "version"'),
                         ({'version': '1.0'}, 'needs "project"'),
                         (dict(site, project=None), 'sites[0].project must be'),
                         (dict(site, version=None), 'sites[0].version must be'),
                         (dict(site, project='two words'), 'sites[0].project must be'),
                         (dict(site, version=''), 'sites[0].version must be'),
                         (dict(site, isolated='yes'), 'isolated must be true or false'),
                         (dict(site, isolated=None), 'isolated must be true or false'),
                         (dict(site, sandbox=True), 'unknown key(s) sandbox'),
                         ('puzzlebox', 'sites[0] must be an object')):
            with self.subTest(site=bad):
                self.refused(self.view(sites=[bad]), why)
        self.refused(self.view(sites=[site, dict(site, isolated=True)]),
                     'demo.view.sites names puzzlebox 1.0 more than once')
        for bad, why in (({'port': None}, 'view.port must be a whole number'),
                         ({'host': None}, 'view.host must be'),
                         ({'extra': 1}, 'unknown key(s) extra')):
            with self.subTest(view=bad):
                self.refused(self.view(**bad), why)
        self.refused({'demo': {'port': 9003, 'view': {'port': 9004}}}, 'view needs "host"')

    def test_a_relative_or_empty_store_is_refused(self):
        self.refused({'store': 'hub'}, 'store must be an absolute path')
        self.refused({'store': ''}, 'store must be')

    def test_bad_timers_and_push_are_refused(self):
        self.refused({'commit_every_s': 0}, 'commit_every_s must be a whole number')
        self.refused({'backlog_refresh_s': 5}, 'backlog_refresh_s must be a whole number')
        self.refused({'push': 'yes'}, 'push must be true or false')

    def test_a_malformed_email_allow_list_is_refused(self):
        for bad, why in (('a@example.invalid', 'emails must be a list'),
                         (['a@example.invalid', ''], 'emails[1] must be a non-empty string'),
                         ([' '], 'emails[0] must be a non-empty string'),
                         ([7], 'emails[0] must be a string'),
                         ([['a@example.invalid']], 'emails[0] must be a string')):
            self.refused({'access': {'emails': bad}}, why)

    def test_a_team_name_that_is_not_one_dns_label_is_refused(self):
        for bad in ('a.example.invalid', 'team/x', 'team:443', 'a@b', '-team', 'team-', ' team', ''):
            self.refused({'access': {'team': bad}}, 'access.team must be')

    def test_a_bad_audience_or_access_is_refused(self):
        self.refused({'access': {'aud': 'a b'}}, 'access.aud must be')
        self.refused({'access': {'aud': ''}}, 'access.aud must be')
        self.refused({'access': {'token': 'x'}}, 'unknown key(s) token')
        self.refused({'access': []}, 'access must be an object')

    def test_every_problem_is_named_at_once(self):
        self.write({'hub': {'port': 0, 'bind': 'x'}})
        with self.assertRaises(config.ConfigError) as cm:
            settings.load(home=self.home)
        self.assertIn('unknown key(s) bind', str(cm.exception))
        self.assertIn('port must be a whole number', str(cm.exception))
        self.assertIn(os.path.dirname(user.key_file(self.home, settings.KEY)), str(cm.exception))

    def test_a_pm_data_key_in_the_machine_config_is_a_config_error(self):
        # pm_data is derived from the PM-repo pointer (kitlib.config.user.locate), never a file's
        machine_config(self.home, '{"pm_data": {"path": "relative"}}', case=self)
        with self.assertRaises(config.ConfigError) as cm:
            settings.load(home=self.home)
        self.assertIn('pm_data is derived', str(cm.exception))


if __name__ == '__main__':
    unittest.main()
