"""kitlib.content.generated: which files of a kit checkout tools/render_content.py writes, and what each
is rendered from (`source`); the role file of one agent file (`one_source`, the landing's scope
check). The guard's rule over them: tests/guard/test_generated.py."""
import os
import shutil
import tempfile
import unittest

from kitlib.content import generated


def touch(path, text='x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class Source(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.mkdtemp()
        self.plain = tempfile.mkdtemp()             # a folder without the kit's layout
        for d in (self.top, self.plain):
            self.addCleanup(shutil.rmtree, d, True)
        touch(os.path.join(self.top, 'content', 'roles', 'worker.md'))
        touch(os.path.join(self.top, 'tools', 'render_content.py'))

    def test_each_rendered_path_names_its_source(self):
        manifest = 'kit.json, hosts.json and hosts/%s/adapter/content.py'
        for rel, want in (
                ('hosts/claude/shell/agents/worker.md', 'content/roles/worker.md'),
                ('hosts/codex/shell/agents/kit-worker.toml', 'content/roles/worker.md'),
                ('hosts/codex/shell/skills/land-branch/SKILL.md', 'content/skills/land-branch/SKILL.md'),
                ('hosts/claude/shell/skills/land-branch/SKILL.md', 'content/skills/land-branch/SKILL.md'),
                ('hosts/codex/shell/boot/hook.py', 'boot/hook.py'),
                ('hosts/codex/shell/hosts.json', 'hosts.json'),
                ('hosts/codex/shell/plugin.json', manifest % 'codex'),
                ('hosts/codex/shell/mcp.json', manifest % 'codex'),
                ('hosts/claude/shell/hooks/hooks.json', manifest % 'claude'),
                ('hosts/claude/shell/hooks/hooks.linux.json', manifest % 'claude'),
                ('hosts/codex/shell/hooks/hooks.linux.json', manifest % 'codex'),
                ('hosts/codex/shell/mcp.linux.json', manifest % 'codex'),
                ('.claude-plugin/plugin.json', manifest % 'claude'),
                ('hosts/claude/shell/session-settings.json',
                 'hosts/claude/adapter/content.py and content/roles/'),
                ('.claude-plugin/plugin.linux.json', manifest % 'claude'),
                ('.claude-plugin/marketplace.json', manifest % 'claude'),
                ('hosts/claude/shell/packs/creative/.claude-plugin/plugin.json',
                 'content/packs.json, ' + manifest % 'claude'),
                ('hosts/claude/shell/packs/creative/.claude-plugin/plugin.linux.json',
                 'content/packs.json, ' + manifest % 'claude'),
                ('hosts/claude/shell/agents', 'content/roles/'),                  # the folders themselves
                ('hosts/codex/shell/skills/', 'content/skills/'),
                ('hosts/codex/shell/boot', 'boot/'),
                ('hosts\\claude\\shell\\agents\\worker.md', 'content/roles/worker.md'),
                ('HOSTS/Claude/Shell/Agents/worker.md', 'content/roles/worker.md')):
            with self.subTest(rel):
                self.assertEqual(generated.source(self.top, rel), want)

    def test_sources_and_hand_written_host_files_are_not_rendered(self):
        for rel in ('content/roles/worker.md', 'content/skills/a/SKILL.md', 'kit.json', 'hosts.json',
                    'hosts/codex/shell/scripts/launch.py', 'hosts/codex/shell/mcp/lock_server.py',
                    'hosts/claude/adapter/content.py',
                    'docs/ROSTER.md', 'hosts/claude/shell/../shell/agents/worker.md'):
            with self.subTest(rel):
                self.assertIsNone(generated.source(self.top, rel))

    def test_a_checkout_without_the_kit_layout_has_none(self):
        self.assertIsNone(generated.source(self.plain, 'hosts/claude/shell/agents/worker.md'))
        self.assertIsNone(generated.source(None, 'hosts/claude/shell/agents/worker.md'))

    def test_one_source_is_the_role_file_of_an_agent_file_only(self):
        for rel in ('hosts/claude/shell/agents/worker.md', 'hosts/codex/shell/agents/kit-worker.toml',
                    'HOSTS\\Claude\\Shell\\Agents\\worker.md'):
            with self.subTest(rel):
                self.assertEqual(generated.one_source(self.top, rel), 'content/roles/worker.md')
        for rel in ('hosts/codex/shell/skills/land-branch/SKILL.md', 'hosts/codex/shell/boot/hook.py',
                    'hosts/codex/shell/hosts.json', 'hosts/codex/shell/plugin.json',
                    'hosts/claude/shell/session-settings.json', 'hosts/claude/shell/agents',
                    'hosts/claude/shell/agents/sub/worker.md', 'content/roles/worker.md'):
            with self.subTest(rel):
                self.assertIsNone(generated.one_source(self.top, rel))
        self.assertIsNone(generated.one_source(self.plain, 'hosts/claude/shell/agents/worker.md'))


if __name__ == '__main__':
    unittest.main()
