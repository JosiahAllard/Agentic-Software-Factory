"""hosts.codex.adapter.content: every role rendered as a Codex agent file that TOML reads back, its
instructions the role body with Codex's token values, and the plugin's manifests (the Codex branch's
roles.json and committed TOMLs, replaced; docs/content.md "Codex")."""
import dataclasses
import json
import os
import unittest
from unittest import mock

try:
    import tomllib
except ImportError:                     # Python < 3.11: the parse checks skip
    tomllib = None

from hosts.codex.adapter import content as cc
from kitlib import content as kcontent
from kitlib.host import content as hc
from kitlib.host import registry

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COORDINATOR_INVENTORY = 'use your exposed and permitted native own-worker inventory to list'
ROLE = (b'---\nname: alpha\ndescription: "Builds: things. Ask {{agent:beta}} first."\ntier: deep\n'
        b'sandbox: read-only\ncapabilities: [read]\nmode: read\n---\n'
        b'Read {{profile_path}} and {{instructions_file}} in {{worktrees_dir}}; "quote" \\ back.\n'
        b'Trailer <{{coauthor_email}}>. Run as `{{launch_agent}} {{agent:beta}}` on {{model:strong}}; '
        b'ask by {{tool:message}}, edit with {{tool:edit}}, in {{owner_folder}} and {{user_folder}}.\n')
BETA = (b'---\nname: beta\ndescription: b\ntier: light\neffort: high\nsandbox: workspace-write\n'
        b'capabilities: all\n---\r\nbody\r\n')


def account_defaults(role_models=()):
    """A Codex registry entry with account-default tiers, independent of the production map."""
    host = registry.host('codex')
    fallback = dataclasses.replace(host, tiers=tuple((tier, cc.ACCOUNT_DEFAULT) for tier in hc.TIERS),
                                   role_models=role_models)
    return mock.patch.object(cc.registry, 'host', return_value=fallback)


@unittest.skipIf(tomllib is None, 'tomllib needs Python 3.11')
class Agents(unittest.TestCase):
    def render(self, *roles):
        c = hc.Content(roles=tuple(hc.parse_role(r) for r in roles), skills=())
        return cc.renderer().render(c)

    def test_an_agent_file_reads_back(self):
        with account_defaults():
            files = self.render(ROLE, BETA)
        alpha = tomllib.loads(files['hosts/codex/shell/agents/kit-alpha.toml'].decode('utf-8'))
        self.assertEqual(alpha, {
            'name': 'kit-alpha', 'description': 'Builds: things. Ask kit-beta first.',
            'model_reasoning_effort': 'xhigh', 'sandbox_mode': 'read-only',
            'developer_instructions': 'Read .codex/agent-profile.md and AGENTS.md in .codex/worktrees; "quote" \\ back.\n'
                                      'Trailer <noreply@openai.com>. Run as `python <kit>/hosts/codex/shell/scripts/'
                                      'launch.py --role kit-beta` on strong-tier; ask by send_message (not available '
                                      'to a Codex agent: ask the PM), edit with apply_patch, in .codex/ and ~/.codex.\n'})
        beta = files['hosts/codex/shell/agents/kit-beta.toml']
        self.assertIn(b'\r\n', beta, 'the role file\'s line endings')
        beta = tomllib.loads(beta.decode('utf-8'))
        self.assertEqual((beta.get('model'), beta['model_reasoning_effort'], beta['sandbox_mode'],
                          beta['developer_instructions']), (None, 'high', 'workspace-write', 'body\n'))

    def test_a_role_models_entry_beats_the_tier_in_model_and_long_context_token(self):
        """hosts.json's Codex `role_models` names a role's model: its `model` line and its
        {{long_context_model}}; a role without an entry keeps the account's model."""
        own = BETA.replace(b'---\r\nbody', b'---\r\nuse {{long_context_model}}', 1)
        self.assertNotEqual(own, BETA)
        with account_defaults((('beta', 'gpt-x'),)):
            files = self.render(ROLE, own)
        beta = tomllib.loads(files['hosts/codex/shell/agents/kit-beta.toml'].decode('utf-8'))
        self.assertEqual((beta['model'], beta['developer_instructions']), ('gpt-x', 'use gpt-x\n'))
        alpha = tomllib.loads(files['hosts/codex/shell/agents/kit-alpha.toml'].decode('utf-8'))
        self.assertNotIn('model', alpha)

    def test_a_compact_window_is_not_rendered(self):
        # No per-agent compact key is established for Codex (docs/content.md "Codex").
        plain = self.render(ROLE, BETA)
        self.assertEqual(self.render(ROLE.replace(b'tier: deep\n', b'tier: deep\ncompact: 170000\n'), BETA), plain)

    def test_coordinator_delegates_ready_work_from_both_queues(self):
        c = kcontent.load(ROOT)
        tools = cc.TOOLS.copy()
        files = cc.renderer().render(c)
        coordinator = tomllib.loads(files['hosts/codex/shell/agents/kit-coordinator.toml'].decode('utf-8'))
        instructions = coordinator['developer_instructions']
        preludes = [part for part in instructions.split('\n\n') if part.startswith('Codex coordinator: ')]
        self.assertEqual(len(preludes), 1, 'the Codex coordinator must have one native delegation prelude')
        prelude, = preludes
        self.assertIn('delegate ready independent assigned work concurrently to your own', prelude)
        self.assertIn('only when exposed and permitted', prelude)
        self.assertIn('At startup/resume, after each completion, and whenever capacity becomes free', prelude)
        self.assertIn('both your named/session-filtered offer and the applicable general next offer', prelude)
        self.assertIn('deduplicate record IDs', prelude)
        self.assertIn('actual reported runtime capacity', prelude)
        self.assertIn('If either is unavailable or refused, state the precise capability/idle reason', prelude)
        self.assertIn('grant no claim, checkout or role authority', prelude)
        self.assertEqual(instructions.count(COORDINATOR_INVENTORY), 2)
        self.assertNotIn(tools['list-agents'], instructions)
        self.assertEqual(cc.TOOLS, tools)

    def test_every_kit_role_reads_back_with_its_body(self):
        c = kcontent.load(ROOT)
        files = cc.renderer().render(c)
        luna, sol, astra = 'gpt-6-luna', 'gpt-6.2-sol', 'gpt-6.2-astra'
        expected = {
            'analyst': (astra, 'high'), 'consultant': (astra, 'high'), 'coordinator': (astra, 'medium'),
            'deep-worker': (astra, 'xhigh'), 'docs-writer': (sol, 'medium'), 'helper': (luna, 'medium'),
            'lander': (luna, 'medium'), 'pm': (astra, 'low'), 'senior-worker': (astra, 'high'),
            'strong-worker': (astra, 'medium'), 'test-runner': (luna, 'low'), 'topic': (astra, 'high'),
            'weak-worker': (luna, 'high'), 'worker': (sol, 'medium'),
        }
        self.assertEqual(set(c.role_names()), set(expected))
        callers = {'consultant', 'coordinator', 'deep-worker', 'lander', 'pm', 'topic'}
        note = ("Codex analyst model selection: for kit-analyst review, research and art critique, "
                "use the analyst role default. Do not convert the shared roster's job-tier labels "
                "into an explicit model override. Existing supported explicit model overrides retain "
                "precedence. Keep the shared job, risk and effort rules.")
        for role in c.roles:
            with self.subTest(role=role.name):
                got = tomllib.loads(files['hosts/codex/shell/agents/kit-%s.toml' % role.name].decode('utf-8'))
                self.assertEqual(got['name'], 'kit-' + role.name)
                self.assertEqual(got['sandbox_mode'], cc.sandbox_mode(role))
                self.assertEqual(got['sandbox_mode'] == 'read-only', role.mode in ('read', 'lander') or role.sandbox == 'read-only')
                self.assertEqual((got.get('model'), got['model_reasoning_effort']), expected[role.name])
                text = got['developer_instructions']
                self.assertNotIn('{{', text)
                tools = cc.TOOLS
                if role.name == 'coordinator':
                    tools = {**tools, 'list-agents': COORDINATOR_INVENTORY}
                plain = hc.substitute(role.body, cc.role_tokens(role), cc.agent_name, c.role_names(),
                                      role.name, models=cc.prose_models(), tools=tools)
                plain = plain.removeprefix(role.newline).replace('\r\n', '\n')
                if role.name == 'coordinator':
                    analyst_note, prelude, body = text.split('\n\n', 2)
                    self.assertEqual(analyst_note, note)
                    self.assertTrue(prelude.startswith('Codex coordinator: '))
                    self.assertEqual(body, plain)
                elif role.name in callers:
                    self.assertEqual(text, note + '\n\n' + plain)
                elif role.name == 'analyst':
                    self.assertIn('Your role default is gpt-6.2-astra.', text)
                    self.assertNotIn('You are pinned to', text)
                    self.assertNotIn(note, text)
                else:
                    self.assertEqual(text, plain)

    def test_without_an_analyst_override_all_roles_keep_the_ordinary_token_substitution(self):
        c = kcontent.load(ROOT)
        with account_defaults():
            for role in c.roles:
                with self.subTest(role=role.name):
                    tools = cc.TOOLS
                    if role.name == 'coordinator':
                        tools = {**tools, 'list-agents': COORDINATOR_INVENTORY}
                        role = dataclasses.replace(role, body=role.body.replace(role.newline, '\r\n'),
                                                   newline='\r\n')
                    plain = hc.substitute(role.body, cc.role_tokens(role), cc.agent_name, c.role_names(),
                                          role.name, models=cc.prose_models(), tools=tools)
                    text = cc.substitute_body(role, c.role_names())
                    if role.name == 'coordinator':
                        prelude, text = text.split(role.newline * 2, 1)
                        self.assertTrue(prelude.startswith('Codex coordinator: '))
                        self.assertNotIn('\n', prelude)
                    self.assertEqual(text, plain.removeprefix(role.newline))

    def test_analyst_override_preserves_newlines_and_requires_one_recognized_paragraph(self):
        c = kcontent.load(ROOT)
        analyst = c.role('analyst')
        for nl in ('\n', '\r\n'):
            role = dataclasses.replace(analyst, body=analyst.body.replace('\r\n', '\n').replace('\n', nl), newline=nl)
            text = cc.substitute_body(role, c.role_names())
            self.assertIn(nl + 'Your role default is gpt-6.2-astra.', text)
            self.assertNotRegex(text.replace(nl, ''), r'[\r\n]')
            for body in (role.body.replace('You are pinned to', 'Edited upstream'), role.body + nl + role.body):
                with self.subTest(newline=repr(nl), duplicated=body.count('You are pinned to')):
                    with self.assertRaises(hc.ContentError):
                        cc.substitute_body(dataclasses.replace(role, body=body), c.role_names())

    def test_analyst_selection_paragraph_boundaries(self):
        c = kcontent.load(ROOT)
        analyst = c.role('analyst')
        original, = (p for p in analyst.body.split(analyst.newline * 2) if p.startswith('You are pinned to'))
        replacement, = (p for p in cc.substitute_body(analyst, c.role_names()).split(analyst.newline * 2)
                        if p.startswith('Your role default is'))
        for nl in ('\n', '\r\n'):
            paragraph = original.replace(analyst.newline, nl)
            keep = 'Keep these instructions.'
            cases = [(keep + nl * 2, ending) for ending in ('', nl, nl * 2, nl * 3)]
            cases.extend([('', ''), (keep + nl * 3, nl), (keep + nl * 4, nl * 2),
                          (keep + nl + ' \t' + nl, nl * 3), (' \t' + nl, nl + ' \t'),
                          ('', nl + '\t' + nl + keep)])
            for prefix, ending in cases:
                role = dataclasses.replace(analyst, newline=nl, body=prefix + paragraph + ending)
                with self.subTest(prefix=prefix, ending=ending, copies=1):
                    self.assertEqual(cc.substitute_body(role, c.role_names()), prefix + replacement + ending)
                with self.subTest(prefix=prefix, ending=ending, copies=2):
                    duplicate = dataclasses.replace(role, body=paragraph + nl * 2 + role.body)
                    with self.assertRaises(hc.ContentError):
                        cc.substitute_body(duplicate, c.role_names())
            for body in (keep + nl + paragraph, paragraph + nl + keep):
                with self.subTest(body=body), self.assertRaises(hc.ContentError):
                    cc.substitute_body(dataclasses.replace(analyst, newline=nl, body=body), c.role_names())

    def test_the_test_runner_works_in_its_given_worktree_and_never_creates_one(self):
        c = kcontent.load(ROOT)
        text = cc.renderer().render(c)['hosts/codex/shell/agents/kit-test-runner.toml'].decode('utf-8')
        self.assertNotIn('new_worktree.py', text)
        self.assertIn('run every command in that existing worktree (never create one', text)

    def test_no_rendered_role_names_the_other_hosts_values(self):
        from hosts.claude.adapter import content as claude
        c = kcontent.load(ROOT)
        files = cc.renderer().render(c)
        values = [v for v in claude.tokens().values()] + ['pm-kit:', 'CLAUDE.md']
        for path, data in files.items():
            if path.endswith('.toml'):
                for value in values:
                    self.assertNotIn(value.encode(), data, (path, value))


class Retired(unittest.TestCase):
    def test_a_file_left_in_a_retired_folder_is_stale(self):
        """The skills and boot copies the Codex renderer no longer writes: a file left in either is
        drift (`stale:`), so render_content --check fails and --write removes it."""
        import tempfile

        class Agents:                       # the Codex renderer's own folders, without its manifests
            r = cc.renderer()
            owned, retired = r.owned, r.retired

            def render(self, content):
                return self.r.render(content)

        left = ('hosts/codex/shell/skills/old/SKILL.md', 'hosts/codex/shell/boot/kitboot.py',
                'hosts/codex/shell/hooks/hooks.json')     # the hooks before the pm-kit-hooks plugin
        with tempfile.TemporaryDirectory() as root:
            for rel in left:
                os.makedirs(os.path.join(root, os.path.dirname(rel)))
                with open(os.path.join(root, rel), 'wb') as f:
                    f.write(b'x\n')
            lines = kcontent.drift(root, [Agents()], content=hc.Content(roles=(), skills=()))
        self.assertEqual([l for l in lines if l.startswith('stale:')],
                         ['stale: %s' % rel for rel in sorted(left)])


class DefaultRole(unittest.TestCase):
    def test_an_unmarked_session_is_the_read_type(self):
        """A Codex session with no PM_KIT_ROLE runs as the analyst, the read type (a role file the
        kit ships), never as a retired name."""
        from hosts.codex.adapter import kit
        self.assertEqual(kit.current_role({}), 'analyst')
        self.assertEqual(kit.catalog()['analyst']['sandbox'], 'read-only')


class Banner(unittest.TestCase):
    def test_every_committed_agent_file_opens_with_the_generated_line(self):
        """Its first line names the role file and the render command (docs/content.md "Generated
        files")."""
        folder = os.path.join(ROOT, *cc.AGENTS_REL.split('/'))
        names = kcontent.load(ROOT).role_names()
        self.assertEqual(sorted(n for n in os.listdir(folder) if n.endswith('.toml')),
                         sorted('kit-%s.toml' % n for n in names))
        for n in names:
            with self.subTest(role=n):
                with open(os.path.join(folder, 'kit-%s.toml' % n), encoding='utf-8') as f:
                    first = f.readline().rstrip('\r\n')
                self.assertEqual(first, '# ' + hc.banner(hc.role_source(n)))
                self.assertIn('python tools/render_content.py --write', first)


class Tokens(unittest.TestCase):
    def test_every_token_has_a_codex_value(self):
        self.assertEqual(sorted(cc.tokens()), sorted(t for t in hc.TOKENS if t not in hc.ARG_TOKENS))
        self.assertEqual(sorted(cc.TOOLS), sorted(hc.CAPABILITIES))
        self.assertEqual(sorted(cc.prose_models()), sorted(hc.TIERS))

    def test_the_tiers_are_hosts_json(self):
        self.assertEqual(cc.renderer().tier_models(), dict(registry.host('codex').tiers))
        self.assertEqual(sorted(cc.TIER_EFFORT), sorted(hc.TIERS))
        self.assertEqual(cc.prose_models(), dict(registry.host('codex').tiers))

    def test_the_profiles_live_in_codexs_owner_only_folder(self):
        """Both profiles sit in the folder hosts.json's Codex owner_paths lock, as Claude's sit in
        .claude/, so no repository's own owner.paths can open them to an agent."""
        values = cc.tokens()
        folder = values['owner_folder']
        self.assertIn(folder, registry.host('codex').profile.owner_paths)
        self.assertEqual(values['profile_path'], folder + 'agent-profile.md')
        self.assertEqual(values['coordinator_profile_path'], folder + 'coordinator-profile.md')

    def test_the_kits_own_codex_profile_points_to_the_real_one(self):
        """This repository's profile is docs/agent-profile.md; each host's own-folder stub (Claude's
        .claude/agent-profile.md, Codex's profile_path) points to it, heading for heading."""
        def headings(rel):
            with open(os.path.join(ROOT, rel), encoding='utf-8') as f:
                return [line.strip() for line in f if line.startswith('#') and not line.startswith('# ')]
        stub = cc.tokens()['profile_path']
        self.assertEqual(headings(stub), headings('docs/agent-profile.md'))
        self.assertEqual(headings(stub), headings('.claude/agent-profile.md'))
        with open(os.path.join(ROOT, stub), encoding='utf-8') as f:
            self.assertIn('`docs/agent-profile.md`', f.read())

    def test_strings_escape(self):
        if tomllib is None:
            self.skipTest('tomllib needs Python 3.11')
        for value in ('plain', 'a "b" \\ c', 'tab\there', 'line\nbreak', 'ctl\x01', 'del\x7f', 'ünïcode'):
            with self.subTest(value=value):
                self.assertEqual(tomllib.loads('v = %s' % cc.toml_string(value))['v'], value)
                self.assertEqual(tomllib.loads('v = %s' % cc.toml_block(value, '\n'))['v'], value)


class Manifests(unittest.TestCase):
    def test_the_plugin_files(self):
        kit = kcontent.load_kit(ROOT)
        files = cc.renderer().manifests(kit, kcontent.load(ROOT))
        plugin = json.loads(files[cc.MANIFEST_REL])
        self.assertEqual((plugin['name'], plugin['version']), (kit['name'], kit['version']))
        # The manifest the export writes at .codex-plugin/plugin.json: every path from the plugin
        # root, the export (no $schema and no extensions: the live Codex refuses that form).
        # No hooks: they are the separate plugin pm-kit-hooks (hosts/codex/shell/hooks-plugin).
        self.assertEqual(sorted(plugin), ['description', 'mcpServers', 'name', 'skills', 'version'])
        self.assertEqual(plugin['skills'], './content/skills/')
        self.assertEqual(plugin['mcpServers'], './hosts/codex/shell/mcp.json')
        for key in ('skills', 'mcpServers'):
            self.assertTrue(os.path.exists(os.path.join(ROOT, *plugin[key][2:].strip('/').split('/'))), key)
        # Codex starts a plugin's MCP server in its cache copy and expands no ${PLUGIN_ROOT}.
        servers = json.loads(files[cc.MCP_REL])
        self.assertEqual(sorted(servers), ['mcpServers'])
        for name, script in (('machine-lock', 'lock_server.py'), ('hub', 'hub_server.py'),
                             ('blender', 'blender_server.py')):
            server = servers['mcpServers'][name]
            self.assertEqual(server['args'], ['hosts/codex/shell/mcp/' + script])
            self.assertEqual(server['cwd'], '.')
            self.assertTrue(os.path.isfile(os.path.join(ROOT, *server['args'][0].split('/'))))
        self.assertFalse([p for p in files if '/hooks' in p[len(cc.SHELL_REL):]], 'no hooks file is rendered')
        hooks = cc.renderer().hooks()['hooks']
        self.assertEqual(sorted(hooks), sorted(registry.host('codex').capabilities.hook_events))
        for event, groups in hooks.items():
            self.assertEqual(groups[0]['hooks'][0]['command'], 'pythonw "${PLUGIN_ROOT}/pm_kit_hook.py" codex ' + event)

    def test_the_linux_hooks_are_one_posix_shell_line_each(self):
        """hooks.linux.json: the same events, matchers, timeout and status as hooks.json, each command
        /bin/sh running python3 on the hooks plugin's stub; the guard's exits 2 when python3 fails
        (the guard-error deny), a start event's prints the did-not-load line."""
        self.assertEqual(cc.hooks_rel('linux'), 'hosts/codex/shell/hooks-plugin/hooks/hooks.linux.json')
        windows = cc.renderer().hooks(platform='windows')['hooks']
        linux = cc.renderer().hooks(platform='linux')['hooks']
        self.assertEqual(sorted(linux), sorted(windows))
        script = ' kit-hook "${PLUGIN_ROOT}/pm_kit_hook.py" codex '
        start = ("/bin/sh -c 'python3 \"$@\" || echo \"PM kit: the kit did not load: python3 failed or is not "
                 "on PATH (exit $?)\"'")
        for event, groups in windows.items():
            (w,), (l,) = groups[0]['hooks'], linux[event][0]['hooks']
            self.assertEqual(linux[event][0]['matcher'], groups[0]['matcher'])
            self.assertEqual(dict(l, command=None), dict(w, command=None))
            head = "/bin/sh -c 'python3 \"$@\" || exit 2'" if event == 'PreToolUse' else start
            self.assertEqual(l['command'], head + script + event)

    def test_the_linux_mcp_servers_run_python3(self):
        """mcp.linux.json: mcp.json's servers, each run by python3 (stock Ubuntu has no `python`);
        mcp.json, the Windows file, keeps `python`. Nothing else differs."""
        files = cc.renderer().manifests(kcontent.load_kit(ROOT), kcontent.load(ROOT))
        windows = json.loads(files[cc.MCP_REL])
        linux = json.loads(files['hosts/codex/shell/mcp.linux.json'])
        self.assertEqual(sorted(linux['mcpServers']), ['blender', 'hub', 'machine-lock'])
        for name, server in windows['mcpServers'].items():
            self.assertEqual(server['command'], 'python')
            self.assertEqual(linux['mcpServers'][name], dict(server, command='python3'))
        self.assertEqual(dict(linux, mcpServers=None), dict(windows, mcpServers=None))

    def test_a_linux_argument_quoting_cannot_hold_is_refused(self):
        self.assertEqual(cc.posix_quote('codex'), 'codex')
        self.assertEqual(cc.posix_quote('${PLUGIN_ROOT}/a b.py'), '"${PLUGIN_ROOT}/a b.py"')
        self.assertEqual(cc.posix_quote('a "$@" b'), "'a \"$@\" b'")
        for bad in ("it's", '${A}"', '${A}' + chr(92), '${A}' + chr(96)):
            with self.subTest(bad):
                with self.assertRaises(hc.ContentError):
                    cc.posix_quote(bad)

    def test_claude_and_codex_list_the_same_mcp_servers(self):
        files = cc.renderer().manifests(kcontent.load_kit(ROOT), kcontent.load(ROOT))
        codex = set(json.loads(files[cc.MCP_REL])['mcpServers'])
        with open(os.path.join(ROOT, '.claude-plugin', 'plugin.json'), encoding='utf-8') as f:
            claude = set(json.load(f)['mcpServers'])
        self.assertEqual(codex, claude)
        self.assertEqual(codex, {'machine-lock', 'hub', 'blender'})

    def test_the_hook_events_must_match_hosts_json(self):
        r = cc.renderer()
        with unittest.mock.patch.object(cc, 'HOOKS', cc.HOOKS[:-1]):
            with self.assertRaises(hc.ContentError):
                r.hooks()


class Hook(unittest.TestCase):
    def load_hook(self):
        """boot/hook.py, the plugin's hook entry (the export's own boot folder), as a module."""
        import importlib.util
        spec = importlib.util.spec_from_file_location('codex_hook', os.path.join(ROOT, 'boot', 'hook.py'))
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        return hook

    def test_the_guarded_tools_are_every_tool_the_policy_or_a_rule_judges(self):
        """Codex has no fast path (fast_path none): a Codex chat is never the owner, so every call,
        the unmarked chat's too, reaches the guard. guarded_tools still names every tool the policy
        or a rule judges, and leaves out the read and bookkeeping tools the policy allows."""
        from hosts.codex.adapter import events, policy
        spec = registry.host('codex').hook
        self.assertEqual(spec.fast_path, 'none')
        judged = set(events.FILE_TOOLS) | set(events.SHELL_TOOLS) | {events.PATCH, events.STDIN}
        self.assertEqual(set(spec.guarded_tools), judged | {events.MCP + '*'})
        self.assertEqual([t for t in policy.READ_TOOLS | policy.BOOKKEEPING_TOOLS if spec.guarded(t)], [])
        from hosts.codex.adapter.host import ADAPTER
        self.assertLess(ADAPTER.DEADLINE, cc.HOOK_TIMEOUT, 'inside the timeout hooks.json gives Codex')

    def test_the_entrys_budget_counts_the_boot(self):
        """DEADLINE is the whole call's: the time the boot took (a pinned verify hashes every file)
        comes off what hookrun gets, which names the whole budget when it runs out."""
        import io
        import sys
        import types
        hook = self.load_hook()
        clock = [100.0]
        boot = types.ModuleType('kitboot')

        def slow_boot(here=None):
            clock[0] += 3.0
            return 'kit'
        boot.boot = slow_boot
        seen = {}

        def fake_run(adapter, event, stdin, stdout, environ, entry, deadline, started, args, kit):
            seen.update(deadline=deadline, started=started, args=args)
            return 0
        with unittest.mock.patch.dict(sys.modules, {'kitboot': boot}), \
                unittest.mock.patch('time.monotonic', lambda: clock[0]), \
                unittest.mock.patch('kitlib.hookrun.main.run', fake_run):
            rc = hook.main(['codex', 'PreToolUse'], io.StringIO('{"tool_name": "Write"}'), io.StringIO(), {})
        self.assertEqual(rc, 0)
        from hosts.codex.adapter.host import ADAPTER
        self.assertEqual(seen, {'deadline': ADAPTER.DEADLINE, 'started': 100.0, 'args': ['codex', 'PreToolUse']})

    def test_every_codex_call_reaches_the_kit_in_any_session(self):
        """No fast path on Codex: a call to a tool guarded_tools leaves out (Read) boots the kit and
        goes to the guard in an unmarked chat as in a marked one; a boot that fails blocks it."""
        import io
        import sys
        import types
        from kitlib.host import sessionmark
        hook = self.load_hook()
        boot = types.ModuleType('kitboot')

        def no_boot(here=None):
            raise RuntimeError('booted')
        boot.boot = no_boot
        for value in (None, '', '   ', 'worker', 'pm'):
            env = {} if value is None else {sessionmark.ENV: value}
            with self.subTest(value=value), unittest.mock.patch.dict(sys.modules, {'kitboot': boot}):
                err = io.StringIO()
                rc = hook.run(['codex', 'PreToolUse'], io.StringIO('{"tool_name": "Read"}'), io.StringIO(),
                              err, env)
                self.assertEqual(rc, hook.BLOCK)
                self.assertIn('booted', err.getvalue())


import unittest.mock  # noqa: E402

if __name__ == '__main__':
    unittest.main()
