"""kitlib.config.user (the machine config: the ledger path and the rest) and docs/kit-json.md
kept equal to the schema."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib import config
from kitlib.config import schema, user
from tests.home import PM_REPO_FENCE_ENV, machine_config, pm_repo

DOC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   'docs', 'kit-json.md')


class UserConfigTest(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix='kit-home-')
        self.addCleanup(shutil.rmtree, self.home, True)
        self.pm = pm_repo(self)
        self.ledger = os.path.join(self.home, 'ledger', 'rulings.md')

    def write(self, body):
        # the PM repository's two files: a str is config.json's text as it is
        machine_config(self.home, body, case=self)

    def test_no_machine_config_means_no_ledger(self):
        self.assertIsNone(user.ledger_path(self.home))

    def test_the_ledger_path_is_read_from_the_machine_config(self):
        self.write({'ledger_path': self.ledger, '_about': 'notes allowed'})
        self.assertEqual(config.ledger_path(self.home), self.ledger)

    def test_nothing_in_the_environment_or_a_repo_overrides_it(self):
        self.write({'ledger_path': self.ledger})
        env = {'KIT_LEDGER_PATH': os.path.join(self.home, 'other.md'),
               'LEDGER_PATH': os.path.join(self.home, 'other.md')}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(user.ledger_path(self.home), self.ledger)
        self.assertNotIn('ledger_path', schema.SECTIONS['repo'])
        self.assertFalse(any('ledger_path' in fields for fields in schema.SECTIONS.values()))

    def test_a_relative_path_an_unknown_key_or_bad_json_refuses(self):
        for body, why in (({'ledger': self.ledger}, 'unknown key(s) ledger'),
                          ('{', 'is not valid JSON'),
                          ('{"ledger_path": "/a", "ledger_path": "/b"}', 'written twice in one object: ledger_path'),
                          ('[]', 'must be an object')):
            self.write(body)
            with self.assertRaises(config.ConfigError) as cm:
                user.user_config(self.home)
            self.assertIn(why, str(cm.exception))

    def test_a_relative_ledger_path_is_read_against_the_pm_repository(self):
        self.write({'ledger_path': 'rulings.md'})
        self.assertEqual(user.ledger_path(self.home), os.path.join(self.pm, 'rulings.md'))

    def test_a_file_that_is_not_utf8_refuses(self):
        self.write({})
        with open(user.config_file(self.home), 'wb') as f:
            f.write(b'{"ledger_path": "' + bytes([0xff, 0xfe]) + b'"}')
        with self.assertRaises(config.ConfigError) as cm:
            user.user_config(self.home)
        self.assertIn('cannot read', str(cm.exception))

    def test_keys_other_modules_own_are_accepted_as_objects(self):
        """The machine config's shape on 2026-10-07: pm_start and coordinator_start beside the ledger,
        plus pm_watch, which kitlib.pmwatch reads."""
        self.write({'ledger_path': self.ledger,
                    'pm_start': {'hub_url': 'https://example.invalid/hub', 'hub_source': 'hub.html',
                                 'memory_dir': self.home,
                                 'handoff_file': 'HANDOFF.md', 'reminders_file': 'r.json',
                                 'sessions_file': 's.json', 'standing': ['a rule']},
                    'coordinator_start': {'standing': ['a rule'], 'cap': {'items': 5}},
                    'pm_watch': {'repos': ['kit']}})
        got = user.user_config(self.home)
        self.assertEqual(got['ledger_path'], self.ledger)
        self.assertEqual(got['pm_start']['sessions_file'], 's.json')
        self.assertEqual(got['coordinator_start']['cap'], {'items': 5})

    def test_an_owned_key_must_be_an_object_and_unknown_keys_still_refuse(self):
        for body, why in (({'pm_start': ['x']}, 'pm_start must be an object'),
                          ({'coordinator_start': 'x'}, 'coordinator_start must be an object'),
                          ({'pm_watch': 'x'}, 'pm_watch must be an object'),
                          ({'pm_start': {}, 'pm_wtach': {}}, 'unknown key(s) pm_wtach')):
            self.write(body)
            with self.assertRaises(config.ConfigError) as cm:
                user.user_config(self.home)
            self.assertIn(why, str(cm.exception))

    def test_guard_mark_roots_takes_marks_to_absolute_or_home_paths(self):
        roots = {'coordinator': [{'path': self.home, 'mode': 'open', 'why': 'test'},
                                 {'path': '~/notes', 'mode': 'add-only'}, {'path': '~\\memo', 'mode': 'read-only'}],
                 'deep-worker': [], '_about': 'notes allowed'}
        self.write({'guard_mark_roots': roots})
        self.assertEqual(user.user_config(self.home)['guard_mark_roots'], roots)
        self.assertEqual(user.expand_home('~/notes', self.home), os.path.join(self.home, 'notes'))
        self.assertEqual(user.expand_home(self.home, 'elsewhere'), self.home)

    def test_the_reserved_marks_are_the_session_marks_reserved_values(self):
        from kitlib.host import sessionmark
        self.assertEqual(user.RESERVED_MARKS, sessionmark.RESERVED)

    def test_guard_mark_roots_refuses_a_reserved_mark_a_relative_path_or_an_unknown_mode(self):
        ok = {'path': self.home, 'mode': 'open'}
        for body, why in (({'owner': [ok]}, "'owner' is not a session mark"),
                          ({'Subagent': [ok]}, "'Subagent' is not a session mark"),
                          ({'coordinator': [{'path': 'memory', 'mode': 'open'}]}, 'must be an absolute path or ~/<path>'),
                          ({'coordinator': [{'path': '~memory', 'mode': 'open'}]}, 'must be an absolute path or ~/<path>'),
                          ({'coordinator': [{'path': self.home, 'mode': 'write'}]}, 'must be one of'),
                          ({'coordinator': [{'path': self.home}]}, 'needs "mode"'),
                          ({'coordinator': [dict(ok, roles=['coordinator'])]}, 'unknown key(s) roles'),
                          ({'coordinator': ok}, 'must be a list'),
                          ([ok], 'guard_mark_roots must be an object')):
            with self.subTest(why):
                self.write({'guard_mark_roots': body})
                with self.assertRaises(config.ConfigError) as cm:
                    user.user_config(self.home)
                self.assertIn(why, str(cm.exception))

    def test_guard_repo_groups_takes_groups_of_absolute_paths(self):
        other = os.path.join(self.home, 'other')
        groups = {'games': [self.home, other], 'solo': [], '_about': 'notes allowed'}
        self.write({'guard_repo_groups': groups})
        self.assertEqual(user.user_config(self.home)['guard_repo_groups'], groups)
        self.assertIn('guard_repo_groups', user.POLICY_KEYS)

    def test_guard_repo_groups_refuses_a_relative_or_home_path_or_a_group_that_is_not_a_list(self):
        for body, why in (({'g': [self.home, 'other']}, 'must be an absolute path'),
                          ({'g': ['~/other']}, 'must be an absolute path'),
                          ({'g': self.home}, 'must be a list'),
                          ({'g': [1]}, 'must be'),
                          ([self.home], 'guard_repo_groups must be an object')):
            with self.subTest(why, body=body):
                self.write({'guard_repo_groups': body})
                with self.assertRaises(config.ConfigError) as cm:
                    user.user_config(self.home)
                self.assertIn(why, str(cm.exception))

    def test_with_no_pointer_the_file_named_is_in_the_user_profile(self):
        # a scratch profile and no PM-repo pointer: NONE names the known-absent home file
        with mock.patch.dict(os.environ, {'USERPROFILE': self.home, 'HOME': self.home,
                                          PM_REPO_FENCE_ENV: ''}):
            user.forget()
            self.assertEqual(user.config_file(), os.path.join(os.path.expanduser('~'), user.DIR_NAME,
                                                              'config.json'))
            self.assertEqual(user.locate().state, user.NONE)
        user.forget()

    def test_with_a_pointer_the_file_is_the_pm_repositorys(self):
        var = 'USERPROFILE' if os.name == 'nt' else 'HOME'
        self.write({'ledger_path': self.ledger})
        with mock.patch.dict(os.environ, {var: self.home}):
            self.assertEqual(user.config_file(), os.path.join(self.pm, user.DIR_NAME, 'config.json'))
            self.assertEqual(user.ledger_path(), self.ledger)


class FormerlyRetiredKeyTest(unittest.TestCase):
    """Keys the machine config once dropped silently refuse as unknown."""

    setUp = UserConfigTest.setUp

    def write(self, body):
        os.makedirs(os.path.join(self.home, user.DIR_NAME), exist_ok=True)
        with open(os.path.join(self.home, user.DIR_NAME, user.FILE_NAME), 'w', encoding='utf-8') as f:
            f.write(json.dumps(body))

    def test_a_former_retired_key_refuses_as_unknown(self):
        for key in ('ledger_refs', 'standing_delegation', 'daily_red_ruling', 'backlog_lint'):
            with self.subTest(key=key):
                self.write({'ledger_path': self.ledger, key: {}})
                with self.assertRaises(config.ConfigError) as cm:
                    user.user_config(location=user.home_location(self.home))
                self.assertIn('unknown key(s) %s (allowed:' % key, str(cm.exception))

    def test_failing_keys_names_a_former_retired_key(self):
        self.assertEqual(user.failing_keys({'ledger_refs': 'x', 'ledger_ref': 1}), ['ledger_ref', 'ledger_refs'])


class DocTest(unittest.TestCase):
    """docs/kit-json.md lists exactly the schema's lines: one per key, in schema order."""

    def field_lines(self):
        with open(DOC, encoding='utf-8') as f:
            lines = f.read().splitlines()
        out, current = {}, None
        for line in lines:
            if line.startswith('## '):
                current = line[3:].strip()
                out[current] = []
            elif current and line.startswith('- `'):
                out[current].append(line)
        return out

    def test_the_kit_json_section_is_the_schema(self):
        self.assertEqual(self.field_lines().get('`.kit.json` keys'), schema.doc_lines())

    def test_the_machine_config_section_is_its_schema(self):
        self.assertEqual(self.field_lines().get('Machine config keys'), user.doc_lines())

    def test_every_schema_section_is_documented(self):
        lines = '\n'.join(schema.doc_lines())
        for name in schema.SECTIONS:
            self.assertIn('`%s' % name, lines)



class MoveDocTest(unittest.TestCase):
    """docs/kit-json.md "Moving the machine config folder" and "The data repo pointer" say what the
    kit does now: the PM repository is read, the session start names a home leftover with its
    remove command and the integrity line, and a copy that still reads the home folder is listed."""

    def sections(self):
        with open(DOC, encoding='utf-8') as f:
            text = f.read()
        out, current = {}, None
        for line in text.splitlines():
            if line.startswith('## '):
                current = line[3:].strip()
                out[current] = []
            elif current:
                out[current].append(line)
        return {k: '\n'.join(v) for k, v in out.items()}

    def test_the_move_section_names_the_session_start_lines(self):
        from kitlib.config import copies
        from kitlib.coordinatorstart import configcheck
        move = self.sections()['Moving the machine config folder']
        self.assertIn('`kitlib.coordinatorstart.configcheck`', move)
        self.assertIn(configcheck.LEFTOVER.split(' (')[0], move)
        self.assertIn("Remove-Item -LiteralPath '<file>'", move)
        for line in (configcheck.NEVER, configcheck.DIRTY, configcheck.NOT_OWNER):
            self.assertIn(line.split('%s ', 1)[1].split(':')[0], move)
        self.assertIn('never names an address', move)
        self.assertIn(copies.HOME_READER.split('): ', 1)[1], move)
        self.assertNotIn('FALLBACK', move)

    def test_the_pointer_section_says_the_kit_reads_through_it(self):
        pointer = self.sections()['The data repo pointer']
        self.assertNotIn('Nothing reads it for config yet', pointer)
        self.assertIn('The kit reads the machine config through it', pointer)


if __name__ == '__main__':
    unittest.main()
