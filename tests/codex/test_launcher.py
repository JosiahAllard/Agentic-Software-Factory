"""hosts.codex.adapter.launcher: launch plans for a kit role as its own Codex session (the role, its sandbox and instructions come from
content/roles through the Codex renderer)."""
import dataclasses
import os
from pathlib import Path
from types import SimpleNamespace
import tomllib
import unittest
from unittest import mock

from hosts.codex.adapter.launcher import BRIDGE_ANSWER, execute, plan, launch_environment, require_host_worktree
from hosts.codex.adapter import content
from hosts.codex.adapter.kit import catalog
from kitlib import kitroot
from kitlib.host import registry
from tests import gitfixture
from tests.guard.world import World
from tests.realgit import real_git


class Launcher(unittest.TestCase):
    def setUp(self):
        self.world = World()
        self.addCleanup(self.world.cleanup)
        original = Path(self.world.wt)
        assigned = Path(self.world.main) / ".codex" / "worktrees" / "wt"
        assigned.parent.mkdir(parents=True)
        original.rename(assigned)
        self.world.wt = str(assigned)
        self.main_of = self.world.stub_main_checkout(self)
        self.brief = Path(self.world.wt) / "brief.txt"
        self.brief.write_text('Exact brief\n$(literal); "quoted"\n', encoding="utf-8")
        self.codex_exe = Path(self.world.wt) / "codex.exe"
        self.codex_exe.touch()

    def build(self, role="worker", cwd=None, **kwargs):
        return plan(role, cwd or self.world.wt, "task-1", self.brief, classify=self.world.classify,
                    codex_exe=self.codex_exe, **kwargs)

    def test_worker_uses_existing_worktree_and_its_tiers_model(self):
        result = self.build()
        self.assertEqual(result.cwd, self.world.wt)
        self.main_of.assert_called_once()
        self.assertEqual(result.argv[result.argv.index("--model") + 1], dict(registry.host("codex").tiers)["standard"])
        self.assertNotIn("--worktree", result.argv)
        self.assertIn("--no-daemon", result.argv)
        self.assertEqual(result.environment["PM_KIT_ROLE"], "worker")
        self.assertEqual(result.environment["PM_KIT_HOST"], "codex")

    def test_an_account_default_tier_passes_no_model(self):
        real = registry.host

        def host(name, path=None):
            h = real(name, path)
            return dataclasses.replace(h, tiers=tuple((t, content.ACCOUNT_DEFAULT) for t, _ in h.tiers),
                                       role_models=()) if name == "codex" else h
        with mock.patch.object(content.registry, "host", host):
            self.assertNotIn("--model", self.build().argv)

    def test_main_checkout_is_not_a_worker_assignment(self):
        with self.assertRaises(ValueError):
            self.build(cwd=self.world.main)

    def test_linked_claude_worktree_is_rejected_for_codex_roles(self):
        from kitlib.git import repo
        other = Path(self.world.main) / ".claude" / "worktrees" / "other"
        other.mkdir(parents=True)
        place = repo.Place(repo.LINKED, str(other), "", str(other / ".git"), str(Path(self.world.main) / ".git"))
        for role in ("worker", "analyst", "test-runner"):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, ".codex/worktrees"):
                plan(role, other, "task-1", self.brief, classify=lambda _: place, codex_exe=self.codex_exe)

    def test_a_worktree_whose_main_checkout_git_cannot_tell_is_refused(self):
        self.main_of.return_value = None
        with self.assertRaisesRegex(ValueError, "cannot verify the main checkout"):
            self.build()

    def test_reader_can_inspect_main_and_lander_requires_main(self):
        self.assertEqual(self.build("analyst", self.world.main).role, "analyst")
        self.assertEqual(self.build("lander", self.world.main).role, "lander")
        with self.assertRaises(ValueError):
            self.build("lander")

    def test_explicit_model_and_effort_are_preserved(self):
        result = self.build(model="chosen-model", effort="high")
        self.assertEqual(result.argv[result.argv.index("--model") + 1], "chosen-model")
        self.assertIn('model_reasoning_effort="high"', result.argv)

    def test_configuration_literals_parse_and_resolve_packaged_paths(self):
        result = self.build()
        parsed = {}
        for i, arg in enumerate(result.argv[:-1]):
            if arg == "--config":
                key, value = result.argv[i + 1].split("=", 1)
                parsed[key] = tomllib.loads("v=" + value)["v"]
        self.assertTrue(Path(parsed["mcp_servers.machine-lock.args"][0]).is_file())
        # The owner's decision: the read-only lock server runs under codex exec's approval policy never.
        self.assertEqual(parsed["mcp_servers.machine-lock.default_tools_approval_mode"], "approve")
        self.assertNotIn("${PLUGIN_ROOT}", str(parsed))
        self.assertTrue(parsed["features.hooks"])
        self.assertFalse(parsed["features.unified_exec"])
        self.assertFalse(parsed["features.shell_tool"])
        self.assertEqual(parsed["shell_environment_policy.set.PM_KIT_ROLE"], "worker")
        self.assertEqual(parsed["shell_environment_policy.set.PM_KIT_ROOT"], result.environment["PM_KIT_ROOT"])
        self.assertFalse(any(key.startswith("hooks.") for key in parsed))

    def test_brief_is_passed_verbatim_and_no_bypass_flags_are_added(self):
        result = self.build()
        self.assertTrue(result.prompt.endswith(self.brief.read_text()))
        self.assertIn(BRIDGE_ANSWER, result.prompt.split("Assigned brief follows verbatim:")[0])
        self.assertEqual(result.argv[-1], "-")
        self.assertNotIn("--dangerously-bypass-hook-trust", result.argv)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", result.argv)

    def test_execution_stays_disabled_before_any_child_start(self):
        result = self.build()
        runner = mock.Mock(return_value=SimpleNamespace(returncode=3))
        before = dict(os.environ)
        with self.assertRaisesRegex(ValueError, "disabled"):
            execute(result, runner)
        runner.assert_not_called()
        self.assertEqual(os.environ, before)

    def test_child_environment_has_own_marks_and_no_inherited_identity_or_lock(self):
        parent = {"PATH": "keep", "PM_KIT_ROLE": "pm", "PM_KIT_SESSION_NAME": "parent",
                  "MACHINE_LOCK_RUN": "run", "machine_lock_other": "secret",
                  "CLAUDE_AGENT_MODEL": "claude", "CLAUDE_CODE_X": "x", "ANTHROPIC_API_KEY": "key"}
        before = dict(parent)
        result = launch_environment(self.build(), parent)
        self.assertEqual(parent, before)
        self.assertEqual(set(result), {"PATH", "PM_KIT_ROOT", "PM_KIT_ROLE", "PM_KIT_HOST"})
        self.assertEqual(result["PM_KIT_ROLE"], "worker")

    def test_the_lander_is_read_only_on_codex(self):
        result = self.build("lander", self.world.main)
        self.assertEqual(result.argv[result.argv.index("--sandbox") + 1], "read-only")
        path = os.path.join(kitroot.root(), *content.AGENTS_REL.split("/"), "kit-lander.toml")
        with open(path, "rb") as f:
            self.assertEqual(tomllib.load(f)["sandbox_mode"], "read-only")

    def test_every_roles_sandbox_and_instructions_agree_with_its_agent_file(self):
        for name, role in catalog().items():
            cwd = self.world.main if role["mode"] == "lander" else self.world.wt
            with self.subTest(role=name):
                result = self.build(name, cwd)
                path = os.path.join(kitroot.root(), *content.AGENTS_REL.split("/"), "kit-%s.toml" % name)
                with open(path, "rb") as f:
                    native = tomllib.load(f)
                self.assertEqual(result.argv[result.argv.index("--sandbox") + 1], native["sandbox_mode"])
                config = [result.argv[i + 1] for i, a in enumerate(result.argv) if a == "--config"]
                given = [c.split("=", 1)[1] for c in config if c.startswith("developer_instructions=")][0]
                self.assertEqual(tomllib.loads("v=" + given)["v"], native["developer_instructions"])

    def test_long_brief_does_not_enter_windows_command_line(self):
        self.brief.write_text("x" * 40000, encoding="utf-8")
        result = self.build()
        self.assertLess(len(" ".join(result.argv)), 20000)
        self.assertTrue(result.prompt.endswith("x" * 40000))

    def test_every_marked_role_plan_requests_unified_exec_disabled(self):
        for name, role in catalog().items():
            cwd = self.world.main if role["mode"] == "lander" else self.world.wt
            with self.subTest(role=name):
                self.assertIn("features.unified_exec=false", self.build(name, cwd).argv)
                self.assertIn("features.shell_tool=false", self.build(name, cwd).argv)

    def test_invalid_identity_or_empty_brief_is_refused(self):
        with self.assertRaises(ValueError):
            plan("worker", self.world.wt, "bad/name", self.brief, classify=self.world.classify)
        self.brief.write_text("", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.build()


class RootCommand(unittest.TestCase):
    """root_command: the interactive coordinator root a launcher window runs (launch.py start
    --host codex), marked as plan() marks a codex exec run."""

    def setUp(self):
        import tempfile
        from tests.launcher.fakes import windows_text
        windows_text(self)
        folder = tempfile.mkdtemp(prefix='rootcmd-')
        self.addCleanup(__import__('shutil').rmtree, folder, True)
        self.exe = Path(folder) / 'codex.exe'
        self.exe.touch()

    def command(self, **kw):
        from hosts.codex.adapter.launcher import root_command
        return root_command('alpha-coordinator-codex', 'go now', 'C:/r/alpha', kit='C:/kit',
                            codex_exe=self.exe, **kw)

    def test_the_words_in_order(self):
        exe = str(self.exe.resolve())
        self.assertEqual(self.command(model='gpt-5.5', effort='ultra'), ' '.join([
            "& '%s'" % exe, "--cd 'C:/r/alpha'", "-c 'features.hooks=true'",
            "-c 'shell_environment_policy.set.PM_KIT_ROLE=\"coordinator\"'",
            "-c 'shell_environment_policy.set.PM_KIT_HOST=\"codex\"'",
            "--model 'gpt-5.5'", "-c 'model_reasoning_effort=\"ultra\"'",
            "'Session label: alpha-coordinator-codex. You are the kit coordinator (kit-coordinator): your "
            "role is the developer_instructions of C:/kit/hosts/codex/shell/agents/kit-coordinator.toml; "
            "read it first. go now'"]))

    def test_no_model_or_effort_passes_neither(self):
        got = self.command()
        self.assertNotIn('--model', got)
        self.assertNotIn('model_reasoning_effort', got)

    def test_a_bad_effort_or_a_shim_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'reasoning effort'):
            self.command(effort='huge')
        shim = self.exe.with_name('codex.cmd')
        shim.touch()
        from hosts.codex.adapter.launcher import root_command
        with self.assertRaisesRegex(ValueError, 'set PM_KIT_CODEX_EXE') as c:
            root_command('n', 'p', 'C:/r', kit='C:/kit', codex_exe=shim)
        self.assertNotIn('--codex-exe', str(c.exception))     # launch.py has no such flag

    def test_the_named_definition_file_is_the_kits(self):
        self.assertTrue((Path(kitroot.root()) / 'hosts' / 'codex' / 'shell' / 'agents'
                         / 'kit-coordinator.toml').is_file())


@real_git("the main checkout is read from git's worktree list")
@gitfixture.real_fixture("the fixture's worktree add runs real git")
class HostWorktreeOnRealGit(unittest.TestCase):
    def test_a_worktree_under_the_host_folder_is_checked_against_its_main_checkout(self):
        from kitlib.git import repo
        fixture = gitfixture.TempRepo()
        self.addCleanup(fixture.cleanup)
        assigned = Path(fixture.root) / ".codex" / "worktrees" / "real"
        fixture.git("worktree", "add", "-q", str(assigned), "-b", "codex/real")
        got = require_host_worktree(assigned, repo.classify(str(assigned)))
        self.assertEqual(got, assigned.resolve())
        elsewhere = Path(fixture.root) / "elsewhere"
        fixture.git("worktree", "add", "-q", str(elsewhere), "-b", "codex/elsewhere")
        with self.assertRaisesRegex(ValueError, "under the host worktree folder"):
            require_host_worktree(elsewhere, repo.classify(str(elsewhere)))
