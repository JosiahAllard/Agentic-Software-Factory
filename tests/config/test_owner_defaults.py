"""The owner-only default paths are built from hosts.json (each host's profile owner_paths and
worktrees folder) plus the neutral ones, and come out exactly as the kit's list was spelled before
they were: the same entries in the same order, then the group rules folder (docs/hub-approvals.md
"Group rules"), as docs/kit-json.md lists them. Codex's folder stays locked until a hosts.json entry declares it."""
import unittest

from kitlib.config import owner, schema, user
from kitlib.host import registry


class OwnerDefaults(unittest.TestCase):
    def test_the_default_is_the_list_it_was(self):
        self.assertEqual(schema.OWNER_PATHS, [
            'AGENTS.md', 'CLAUDE.md', '.claude/', '.codex/', 'docs/agent-profile.md',
            '.github/workflows/', '.kit.json', 'tools/gate.json', 'kitlib/gate/strict_defaults.py',
            'kitlib/backlog/roles.py', 'hosts/claude/managed-settings.json', '.pm-kit/config.json',
            '.pm-kit/groups/'])
        self.assertEqual(schema.OWNER_PATHS_EXCEPT, ['.claude/worktrees/', '.codex/worktrees/'])

    def test_the_managed_settings_template_is_owner_locked_by_default(self):
        self.assertIn('hosts/claude/managed-settings.json', schema.OWNER_PATHS)
        self.assertTrue(owner.Rules().is_locked('hosts/claude/managed-settings.json'))

    def test_the_machine_config_policy_file_is_owner_locked_by_default(self):
        path = user.DIR_NAME + '/' + user.FILE_NAME
        self.assertIn(path, schema.OWNER_PATHS)
        self.assertTrue(owner.Rules().is_locked(path))
        self.assertFalse(owner.Rules().is_locked(user.DIR_NAME + '/' + user.LOCAL_FILE_NAME))

    def test_the_group_rules_folder_is_owner_locked_by_default(self):
        # docs/hub-approvals.md "Group rules": an agent never writes or commits a group's rules
        self.assertIn(user.GROUPS_DIR, schema.OWNER_PATHS)
        rules = user.GROUPS_DIR + 'retribution/' + user.RULES_NAME
        self.assertTrue(owner.Rules().is_locked(rules))
        self.assertTrue(all(owner.Rules().is_locked(p) for p in user.EXACT_APPLY))

    def test_every_hosts_owner_paths_and_worktrees_folder_are_in_it(self):
        for profile in registry.profiles():
            for p in profile.owner_paths:
                self.assertIn(p, schema.OWNER_PATHS)
            self.assertIn(profile.worktrees_directory + '/', schema.OWNER_PATHS_EXCEPT)

    def test_the_section_default_is_that_list(self):
        owner = schema.SECTIONS['owner']
        self.assertEqual(owner['paths'].default, schema.OWNER_PATHS)
        self.assertEqual(owner['paths_except'].default, schema.OWNER_PATHS_EXCEPT)


if __name__ == '__main__':
    unittest.main()
