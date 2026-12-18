"""Codex from the plugin export (docs/plugin-source.md "Codex"): the export places Codex's manifest
at .codex-plugin/plugin.json, stamped; write_marketplace writes Codex's marketplace beside Claude's;
hosts.codex.adapter.plugin_install installs the export by `codex plugin add` (a stand-in runs it),
pm-kit, then the hooks plugin pm-kit-hooks only when Codex does not hold its bytes, so a new kit
version asks no new hook trust; the kit-<role>.toml roles follow pm-kit into <CODEX_HOME>\\agents; and
refresh's prune keeps the export Codex's cache was installed from. Temp folders and a fake
codex.exe only: no real ~/.codex is read and no codex runs."""
import datetime
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from hosts.codex.adapter import content
from hosts.codex.adapter import plugin_copy as codex
from hosts.codex.adapter import plugin_install as pi
from kitlib import platform as kitplatform
from kitlib.pluginsource import (
    layout as plugin_layout, export as plugin_export, state as plugin_state, prune as plugin_prune,
    refresh as plugin_refresh)
from kitlib.launcher import accounts
from tests import gitfixture
from tests.launcher.fakes import windows_text
from tests.platforms import windows_only
from tests.pluginsource import FakeProc, Kit
from tests.pluginsource.test_codex import link

NOW = datetime.datetime(2026, 10, 11, 9, 0)
CODEX_MANIFEST = '{\n  "name": "pm-kit",\n  "version": "0.1.0",\n  "skills": "./content/skills/"\n}\n'
# A stand-in hooks plugin (the real one: tests/pluginsource/test_codex_hooks.py).
STUB = {'.codex-plugin/plugin.json': '{"name": "pm-kit-hooks", "version": "1.0.0", "hooks": "./hooks/hooks.json"}\n',
        'hooks/hooks.json': '{"hooks": {}}\n', 'pm_kit_hook.py': '# stub\n'}


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(text)


def read(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.k = Kit(self)
        self.s = plugin_layout.Settings(self.k.root, False, 'origin')
        self.lines = []

    def push(self, files):
        r = self.k.repo
        for rel, text in files.items():
            r.write(rel, text)
        r.commit('codex files', *files)
        r.git('push', '-q', 'origin', 'main')
        return plugin_export.remote_main(self.k.kit, 'origin')

    def text(self):
        return '\n'.join(self.lines)


class ExportTest(Base):
    def test_the_codex_manifest_is_placed_at_the_root_and_stamped_like_claudes(self):
        sha = self.push({'hosts/codex/shell/plugin.json': CODEX_MANIFEST})
        folder, version = plugin_export.export(self.k.kit, sha, self.k.root, NOW)
        placed = read(os.path.join(folder, '.codex-plugin', 'plugin.json'))
        self.assertEqual(placed, CODEX_MANIFEST.replace('"0.1.0"', '"%s"' % version))
        with open(os.path.join(folder, '.claude-plugin', 'plugin.json'), encoding='utf-8-sig') as fh:
            self.assertEqual(json.load(fh)['version'], version)
        self.assertEqual(read(os.path.join(folder, 'hosts', 'codex', 'shell', 'plugin.json')), CODEX_MANIFEST)
        self.assertFalse(os.path.exists(self.k.repo.path('.codex-plugin')))
        self.assertEqual(pi.manifest_version(folder), version)

    def test_a_tree_without_the_codex_manifest_exports_without_one(self):
        sha = plugin_export.remote_main(self.k.kit, 'origin')
        folder, _v = plugin_export.export(self.k.kit, sha, self.k.root, NOW)
        self.assertFalse(os.path.exists(os.path.join(folder, '.codex-plugin')))
        self.assertIsNone(pi.manifest_version(folder))

    def test_a_codex_manifest_without_one_version_refuses_the_export(self):
        sha = self.push({'hosts/codex/shell/plugin.json': '{"name": "pm-kit", "version": "1", "x": {"version": "2"}}\n'})
        with self.assertRaises(plugin_layout.RefreshError) as cm:
            plugin_export.export(self.k.kit, sha, self.k.root, NOW)
        self.assertIn('.codex-plugin/plugin.json holds 2 "version" keys', str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.k.root, sha[:12])))


class HostManifestsTest(unittest.TestCase):
    def test_a_hosts_shell_manifest_goes_where_that_host_looks_unless_the_tree_has_it(self):
        oids = {'hosts/codex/shell/plugin.json': 'c1', 'hosts/claude/shell/plugin.json': 'k1',
                '.claude-plugin/plugin.json': 'k0', 'hosts/codex/shell/mcp.json': 'm1',
                'hosts/codex/shell/sub/plugin.json': 's1'}
        self.assertEqual(plugin_export.host_manifests(oids), {'.codex-plugin/plugin.json': 'c1'})


class FakeStep(object):
    label = 'fakehost'

    def __init__(self, names=(), fail=None):
        self.names, self.fail = set(names), fail

    def __call__(self, export, out, apply=False):
        pass

    def in_use(self):
        if self.fail:
            raise self.fail
        return self.names


class InUseTest(Base):
    def make(self, name, at):
        folder = os.path.join(self.k.root, name)
        os.makedirs(folder)
        with open(os.path.join(folder, plugin_layout.MARKER), 'w', encoding='utf-8') as fh:
            json.dump({'sha': name + '0' * 28, 'exported_at': at}, fh)

    def exports(self):
        names = ['%012x' % i for i in range(1, 6)]
        for i, n in enumerate(names):
            self.make(n, '2026-0%d-01T00:00:00' % (i + 1))
        plugin_export.write_marketplace(self.k.root, names[-1])
        return names

    def whole(self):
        return plugin_prune.InUse(['c:\\x\\python.exe'], set(), [])

    def test_an_export_a_host_copy_names_is_kept(self):
        names = self.exports()
        removed, failed = plugin_prune.prune(self.k.root, now=NOW, out=self.lines.append,
                                  in_use=plugin_prune.with_hosts(self.whole, [FakeStep([names[0]])]))
        self.assertEqual((failed, [os.path.basename(r) for r in removed]), ([], [names[1]]))
        self.assertIn('host plugin copy names it: %s' % names[0], self.text())

    def test_without_the_host_the_same_export_goes(self):
        names = self.exports()
        removed, _f = plugin_prune.prune(self.k.root, now=NOW, in_use=plugin_prune.with_hosts(self.whole, [lambda f, o, a: None]))
        self.assertEqual(sorted(os.path.basename(r) for r in removed), names[:2])

    def test_a_host_read_that_fails_keeps_every_young_export(self):
        names = self.exports()
        reader = plugin_prune.with_hosts(self.whole, [FakeStep(fail=OSError('denied'))])
        u = reader()
        self.assertEqual(u.errors, ['the fakehost plugin copy could not be read (OSError: denied)'])
        march = datetime.datetime(2026, 3, 5)       # the second export was replaced 4 days before
        removed, _f = plugin_prune.prune(self.k.root, now=march, out=self.lines.append, in_use=reader)
        self.assertEqual([os.path.basename(r) for r in removed], [names[0]])
        self.assertIn('could not be read whole', self.text())
        self.make('%012x' % 9, '2026-01-15T00:00:00')
        removed, _f = plugin_prune.prune(self.k.root, now=march, in_use=plugin_prune.with_hosts(self.whole, [FakeStep()]))
        self.assertEqual(sorted(os.path.basename(r) for r in removed), ['%012x' % 2, '%012x' % 9])

    def test_no_base_reader_still_reads_the_host_and_counts_as_partial(self):
        u = plugin_prune.with_hosts(None, [FakeStep(['abcdef012345', 'not-a-sha'])])()
        self.assertEqual(u.named, {'abcdef012345'})
        self.assertTrue(u.errors)
        self.assertIsNone(plugin_prune.with_hosts(None, [lambda f, o, a: None]))

    def test_a_base_reader_that_raises_is_an_error_not_a_lost_host(self):
        def broken():
            raise RuntimeError('boom')
        u = plugin_prune.with_hosts(broken, [FakeStep(['abcdef012345'])])()
        self.assertEqual(u.named, {'abcdef012345'})
        self.assertEqual(u.errors, ['RuntimeError: boom'])


class Done(object):
    def __init__(self, rc=0, out=b'', err=b''):
        self.returncode, self.stdout, self.stderr = rc, out, err


class InstallCase(unittest.TestCase):
    """A Codex home whose config.toml names the marketplace pm-kit at an export root, an export
    folder at version 1.0.0-main.2 holding a hooks plugin (STUB), and a fake codex.exe (never run:
    `run` stands in)."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix='kit-codex-install-')
        self.addCleanup(gitfixture.rmtree, self.base)
        self.home = os.path.join(self.base, 'codex-home')
        self.root = os.path.join(self.base, 'plugin')
        self.export = os.path.join(self.root, 'bbbbbbbbbbbb')
        write(os.path.join(self.export, '.codex-plugin', 'plugin.json'), '{"name": "pm-kit", "version": "1.0.0-main.2"}\n')
        self.stub = os.path.join(self.export, *pi.HOOKS_DIR)
        for rel, text in STUB.items():
            write(os.path.join(self.stub, *rel.split('/')), text)
        write(os.path.join(self.export, plugin_layout.MARKER), '{"sha": "%s"}\n' % ('b' * 40))
        self.exe = os.path.join(self.base, 'bin', 'codex.exe')
        write(self.exe, 'not a program\n')
        self.env = {'PM_KIT_CODEX_EXE': self.exe, 'PATH': ''}
        self.config('\\\\?\\' + self.root)
        self.lines, self.calls = [], []
        # never this machine's processes: a Codex the owner has open would defer every add
        self.real_running = getattr(pi, 'codex_running', None)
        patcher = mock.patch.object(pi, 'codex_running', lambda: False, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def config(self, source, extra=''):
        write(os.path.join(self.home, 'config.toml'),
              "[marketplaces.pm-kit]\nsource_type = \"local\"\nsource = '%s'\n\n"
              "[plugins.\"pm-kit@pm-kit\"]\nenabled = true\n%s" % (source, extra))

    def cache(self, version, sha='a' * 40):
        folder = os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit', version)
        write(os.path.join(folder, plugin_layout.MARKER), '{"sha": "%s"}\n' % sha)
        return folder

    def hooks_cache(self, files=None, named=True):
        """Codex's copy of pm-kit-hooks 1.0.0 (`files`, else STUB); `named`: config.toml names it."""
        top = os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit-hooks')
        if os.path.isdir(top):
            gitfixture.rmtree(top)
        for rel, text in (STUB if files is None else files).items():
            write(os.path.join(top, '1.0.0', *rel.split('/')), text)
        if named:
            with open(os.path.join(self.home, 'config.toml'), 'a', encoding='utf-8') as fh:
                fh.write('\n[plugins."pm-kit-hooks@pm-kit"]\nenabled = true\n')

    def installs(self, rc=0, version='1.0.0-main.2', hooks=None):
        """A stand-in for codex plugin add: records the call; on rc 0 swaps the pm-kit cache to
        `version`, or the pm-kit-hooks cache to `hooks` (None: the export's)."""
        def run(argv, env):
            self.calls.append((argv, env.get('CODEX_HOME')))
            if rc == 0 and argv[-1] == pi.HOOKS_KEY:
                self.hooks_cache(hooks or {rel: read(os.path.join(self.stub, *rel.split('/'))) for rel in STUB},
                                 named=False)
            elif rc == 0 and version:
                top = os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit')
                for n in os.listdir(top) if os.path.isdir(top) else ():
                    gitfixture.rmtree(os.path.join(top, n))
                self.cache(version, 'b' * 40)
            return Done(rc, b'', b'error: no such marketplace' if rc else b'')
        return run

    def adds(self):
        """The plugins each codex plugin add named, in order."""
        return [argv[-1] for argv, _home in self.calls]

    def install(self, apply=True, run=None, env=None, **kw):
        pi.install(self.export, self.home, pi.read_config(self.home), self.lines.append, apply=apply,
                   environ=self.env if env is None else env, run=run or self.installs(), **kw)

    def text(self):
        return '\n'.join(self.lines)


class InstallTest(InstallCase):
    def test_apply_runs_codex_plugin_add_with_the_codex_home(self):
        self.cache('1.0.0-main.1')
        self.install()
        exe = os.path.realpath(self.exe)
        self.assertEqual(self.calls, [([exe, 'plugin', 'add', 'pm-kit@pm-kit'], self.home),
                                      ([exe, 'plugin', 'add', 'pm-kit-hooks@pm-kit'], self.home)])
        self.assertIn('codex: installed pm-kit 1.0.0-main.2 from %s (was 1.0.0-main.1)' % self.export, self.text())

    def test_a_new_kit_version_with_the_hooks_plugin_held_asks_no_trust(self):
        # Codex's trust covers every byte of a plugin's folder: the hooks plugin's never change
        self.cache('1.0.0-main.1')
        self.hooks_cache()
        self.install()
        self.assertEqual(self.adds(), ['pm-kit@pm-kit'])
        self.assertIn('installed pm-kit 1.0.0-main.2', self.text())
        self.assertIn('codex: pm-kit-hooks is installed: current', self.text())
        self.assertNotIn('trust', self.text())

    def test_a_first_install_asks_for_the_first_trust_once(self):
        self.install()
        self.assertEqual(self.adds(), ['pm-kit@pm-kit', 'pm-kit-hooks@pm-kit'])
        self.assertIn('installed pm-kit 1.0.0-main.2 from %s (was none)' % self.export, self.text())
        self.assertIn('codex: installed pm-kit-hooks from %s: Codex asks the owner once to trust its four hooks at '
                      'its next start; they run the installed pm-kit, so a new kit version asks nothing'
                      % self.export, self.text())
        self.assertNotIn('once more', self.text())

    def test_a_changed_hooks_plugin_asks_once_more(self):
        self.cache('1.0.0-main.2')
        self.hooks_cache(dict(STUB, **{'pm_kit_hook.py': '# an older stub\n'}))
        self.install()
        self.assertEqual(self.adds(), ['pm-kit-hooks@pm-kit'])
        self.assertIn('codex: pm-kit-hooks changed: Codex shows its four hooks as modified and asks the owner once '
                      'more to trust them at its next start', self.text())

    def test_a_hooks_plugin_codex_does_not_name_is_added_again(self):
        self.cache('1.0.0-main.2')
        self.hooks_cache(named=False)
        self.install()
        self.assertEqual(self.adds(), ['pm-kit-hooks@pm-kit'])
        self.assertIn('codex: installed pm-kit-hooks again from %s, its bytes unchanged' % self.export, self.text())

    def test_a_hooks_add_that_leaves_other_bytes_is_a_failure(self):
        self.cache('1.0.0-main.2')
        self.install(run=self.installs(hooks={'pm_kit_hook.py': '# other\n'}))
        self.assertIn("codex: FAILED: codex plugin add pm-kit-hooks@pm-kit exited 0 but the cache does not hold the "
                      "export's hosts/codex/shell/hooks-plugin", self.text())
        self.assertNotIn('trust', self.text())

    def test_an_export_without_the_hooks_plugin_adds_only_pm_kit(self):
        gitfixture.rmtree(self.stub)
        self.install()
        self.assertEqual(self.adds(), ['pm-kit@pm-kit'])
        self.assertIn('has no hosts/codex/shell/hooks-plugin/.codex-plugin/plugin.json: pm-kit-hooks not installed',
                      self.text())

    def test_a_cache_at_the_exports_version_is_current(self):
        self.cache('1.0.0-main.2')
        self.hooks_cache()
        self.install()
        self.assertEqual(self.calls, [])
        self.assertIn('codex: pm-kit 1.0.0-main.2 is installed from the export: current', self.text())
        self.assertIn('codex: pm-kit-hooks is installed: current', self.text())

    def test_a_dry_run_names_the_command_and_runs_nothing(self):
        self.cache('1.0.0-main.1')
        self.install(apply=False)
        self.assertEqual(self.calls, [])
        self.assertIn('codex: would run codex plugin add pm-kit@pm-kit (with CODEX_HOME=%s): the cache holds '
                      '1.0.0-main.1, the export is 1.0.0-main.2' % self.home, self.text())
        self.assertIn("codex: would run codex plugin add pm-kit-hooks@pm-kit (with CODEX_HOME=%s): Codex does not "
                      "hold the export's pm-kit-hooks" % self.home, self.text())

    def test_a_marketplace_elsewhere_is_refused(self):
        self.config(os.path.join(self.base, 'elsewhere'))
        self.install()
        self.assertEqual(self.calls, [])
        self.assertIn('refused, nothing installed', self.text())
        self.assertIn('not the plugin export root %s' % self.root, self.text())

    def test_a_marketplace_with_no_local_source_is_refused(self):
        write(os.path.join(self.home, 'config.toml'), '[marketplaces.pm-kit]\nsource_type = "git"\nsource = "x"\n')
        self.install()
        self.assertEqual(self.calls, [])
        self.assertIn('gives [marketplaces.pm-kit] no local source folder', self.text())

    def test_an_export_without_the_codex_manifest_installs_nothing(self):
        os.remove(os.path.join(self.export, '.codex-plugin', 'plugin.json'))
        self.install()
        self.assertEqual(self.calls, [])
        self.assertIn('has no .codex-plugin/plugin.json with a version yet', self.text())

    def test_no_codex_exe_is_the_hand_command(self):
        windows_text(self)
        self.install(env={'PATH': ''})
        self.assertEqual(self.calls, [])
        self.assertIn('codex: not installed (codex.exe is unavailable', self.text())
        self.assertIn('run by hand: codex plugin add pm-kit@pm-kit (with CODEX_HOME=%s)' % self.home, self.text())

    def test_a_failed_add_is_a_line_with_what_codex_said_and_no_hooks_add(self):
        self.install(run=self.installs(rc=1))
        self.assertIn('codex: FAILED: codex plugin add pm-kit@pm-kit exited 1: error: no such marketplace', self.text())
        self.assertEqual(self.adds(), ['pm-kit@pm-kit'])

    def test_an_add_that_leaves_another_version_is_a_failure(self):
        self.install(run=self.installs(version='0.0.1'))
        self.assertIn('codex: FAILED: codex plugin add exited 0 but the cache holds 0.0.1, not 1.0.0-main.2',
                      self.text())
        self.assertEqual(self.adds(), ['pm-kit@pm-kit'])

    def test_an_add_that_times_out_is_a_line(self):
        def slow(argv, env):
            raise subprocess.TimeoutExpired(argv, pi.INSTALL_TIMEOUT)
        self.install(run=slow)
        self.assertIn('codex: FAILED: codex plugin add pm-kit@pm-kit did not finish in %d s' % pi.INSTALL_TIMEOUT,
                      self.text())

    def test_an_add_that_cannot_start_is_a_line(self):
        def gone(argv, env):
            raise OSError('not a valid Win32 application')
        self.install(run=gone)
        self.assertIn('codex: FAILED: codex plugin add pm-kit@pm-kit could not start', self.text())

    def test_a_config_that_is_not_toml_is_refused(self):
        write(os.path.join(self.home, 'config.toml'), '[marketplaces\n')
        with self.assertRaises(pi.Refused):
            pi.read_config(self.home)


class DeferTest(InstallCase):
    """A running Codex holds its cache (`codex plugin add` fails with os error 5): the adds are
    deferred, not failed, and the export root's codex pending flag records it until an add goes
    through."""

    DENIED = b'Error: failed to back up plugin cache entry: Access is denied. (os error 5)'

    def test_codex_running_runs_no_add_prints_the_deferral_and_sets_the_flag(self):
        self.cache('1.0.0-main.1')
        self.install(running=lambda: True)
        self.assertEqual(self.calls, [])
        self.assertIn('codex: deferred: Codex is running; close it and run plugin_refresh.py --apply', self.lines)
        self.assertNotIn('FAILED', self.text())
        self.assertEqual(plugin_state.pending(self.root), {'codex': pi.DEFERRED})

    def test_os_error_5_from_the_add_is_deferred_not_failed_and_sets_the_flag(self):
        self.cache('1.0.0-main.1')

        def denied(argv, env):
            self.calls.append((argv, env.get('CODEX_HOME')))
            return Done(1, b'', self.DENIED)
        self.install(run=denied)                   # codex_running: False (setUp)
        self.assertEqual(self.adds(), ['pm-kit@pm-kit'])          # the hooks add skipped too
        self.assertNotIn('FAILED', self.text())
        line = ('codex: deferred: codex plugin add pm-kit@pm-kit was denied (os error 5: Codex running, or something '
                'else holding its cache): Error: failed to back up plugin cache entry: Access is denied. (os error 5); '
                'close Codex, or fix the cause, and run plugin_refresh.py --apply')
        self.assertIn(line, self.lines)
        self.assertEqual(plugin_state.pending(self.root), {'codex': line})

    def test_os_error_5_keeps_the_tail_of_what_codex_said_on_one_line_and_never_claims_codex_runs(self):
        self.cache('1.0.0-main.1')
        said = ('x' * 500 + '\nline two\r\n' + self.DENIED.decode()).encode()
        self.install(run=lambda argv, env: Done(1, said, b''))
        flag = plugin_state.pending(self.root)['codex']
        self.assertNotIn('Codex is running', flag)
        self.assertIn('line two Error: failed to back up plugin cache entry: Access is denied. (os error 5);', flag)
        self.assertNotIn('x' * 200, flag)                         # the tail only
        self.assertEqual([l for l in self.lines if l.startswith('codex: deferred:')], [flag])

    def test_a_failed_add_after_a_deferral_leaves_no_stale_flag(self):
        self.cache('1.0.0-main.1')
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        self.install(run=self.installs(rc=1))
        self.assertIn('codex: FAILED: codex plugin add pm-kit@pm-kit exited 1', self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_a_refused_install_after_a_deferral_leaves_no_stale_flag(self):
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        self.config(os.path.join(self.base, 'elsewhere'))
        self.install()
        self.assertIn('codex: refused, nothing installed', self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_the_first_add_through_then_the_hooks_add_deferred_sets_the_flag(self):
        self.cache('1.0.0-main.1')
        seen = []

        def running():
            seen.append(1)
            return len(seen) > 1                # Codex opened between the two adds
        self.install(running=running)
        self.assertEqual(self.adds(), ['pm-kit@pm-kit'])
        self.assertIn('codex: installed pm-kit 1.0.0-main.2', self.text())
        self.assertEqual(self.lines[-1], pi.DEFERRED)
        self.assertEqual(plugin_state.pending(self.root), {'codex': pi.DEFERRED})

    def test_codex_stopped_runs_the_adds_and_clears_the_flag(self):
        self.cache('1.0.0-main.1')
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        self.install(running=lambda: False)
        self.assertEqual(self.adds(), ['pm-kit@pm-kit', 'pm-kit-hooks@pm-kit'])
        self.assertNotIn(pi.DEFERRED, self.lines)
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_a_dry_run_never_checks_for_codex_nor_touches_the_flag(self):
        self.cache('1.0.0-main.1')
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        self.install(apply=False, running=lambda: self.fail('a dry run checked for Codex'))
        self.assertEqual(plugin_state.pending(self.root), {'codex': pi.DEFERRED})

    def test_a_running_codex_is_a_process_named_codex_exe_and_no_other(self):
        windows_text(self)
        running = self.real_running
        with mock.patch('kitlib.proc.process.snapshot',
                        return_value=[(1, 0, 'System'), (2, 1, 'codex-windows-sandbox-service.exe')]):
            self.assertFalse(running())
        with mock.patch('kitlib.proc.process.snapshot', return_value=[(3, 1, 'Codex.exe')]):
            self.assertTrue(running())
        with mock.patch('kitlib.proc.process.snapshot', side_effect=OSError('no snapshot')):
            self.assertFalse(running())


class CacheVersionsTest(InstallCase):
    def test_a_folder_that_is_not_a_version_is_not_a_cache_version(self):
        self.cache('1.0.0-main.2')
        os.makedirs(os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit', 'headers'))
        self.assertEqual(pi.cache_versions(self.home), ['1.0.0-main.2'])
        self.hooks_cache()
        self.install()
        self.assertEqual(self.calls, [], 'a stray headers folder forced a re-add')
        self.assertIn('codex: pm-kit 1.0.0-main.2 is installed from the export: current', self.text())


class CacheInUseTest(InstallCase):
    def test_the_cache_markers_name_their_exports(self):
        self.cache('1.0.0-main.1', 'c' * 40)
        os.makedirs(os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit', '0.9.0'))   # no marker
        self.assertEqual(pi.in_use(self.home), {'c' * 12})
        self.assertEqual(codex.Step(environ={'CODEX_HOME': self.home}).in_use(), {'c' * 12})

    def test_a_marker_with_packs_laid_over_names_its_folder_not_the_sha(self):
        folder = self.cache('1.0.0-main.1.2', 'c' * 40)
        write(os.path.join(folder, plugin_layout.MARKER),
              json.dumps({'sha': 'c' * 40, 'packs': {'creative': 'd' * 40}, 'folder': 'e' * 12}))
        self.assertEqual(pi.in_use(self.home), {'e' * 12})

    def test_no_cache_names_nothing(self):
        self.assertEqual(pi.in_use(os.path.join(self.base, 'no-home')), set())

    def test_a_marker_that_cannot_be_read_is_an_error(self):
        folder = self.cache('1.0.0-main.1')
        write(os.path.join(folder, plugin_layout.MARKER), '{not json')
        with self.assertRaises(OSError):
            pi.in_use(self.home)


class StepTest(InstallCase):
    def setUp(self):
        super().setUp()
        pi.marketplace(self.export, lambda line: None, apply=True)    # current: the step says nothing of it

    def step(self, export=None, apply=False):
        codex.Step(environ=dict(self.env, CODEX_HOME=self.home))(export or self.export, self.lines.append, apply)

    def test_the_export_marketplace_installs(self):
        self.step()
        self.assertIn('codex: would run codex plugin add pm-kit@pm-kit', self.text())
        self.assertNotIn('pm-kit-local', self.text())

    def test_the_old_copy_too_is_a_line_naming_its_removal(self):
        self.config('\\\\?\\' + self.root, "\n[marketplaces.pm-kit-local]\nsource = 'C:\\\\x'\n")
        self.step()
        self.assertIn('also names the hand-made pm-kit-local copy: Codex loads both', self.text())
        self.assertIn('codex plugin remove pm-kit@pm-kit-local', self.text())

    def test_only_the_old_copy_gets_the_switch_steps_and_nothing_else(self):
        write(os.path.join(self.home, 'config.toml'), "[marketplaces.pm-kit-local]\nsource = 'C:\\\\nowhere'\n")
        self.step()
        lines = self.lines
        self.assertIn('the pm-kit plugin is the hand-made pm-kit-local copy', lines[0])
        self.assertEqual(lines[1:6], ['codex:   1. codex plugin remove pm-kit@pm-kit-local',
                                      'codex:   2. codex plugin marketplace remove pm-kit-local',
                                      'codex:   3. codex plugin marketplace add "%s"' % self.root,
                                      'codex:   4. codex plugin add pm-kit@pm-kit',
                                      'codex:   5. codex plugin add pm-kit-hooks@pm-kit'])
        self.assertIn('trust the four pm-kit-hooks hooks it lists (once', lines[6])
        self.assertEqual(len(lines), 7, lines)              # the old copy is no longer mirrored

    def test_no_pm_kit_marketplace_names_the_install_steps(self):
        write(os.path.join(self.home, 'config.toml'), "model = 'x'\n")
        self.step()
        self.assertEqual(self.lines, ['codex: config.toml names no pm-kit marketplace; to install the plugin from '
                                      'the export, run, with CODEX_HOME=%s: codex plugin marketplace add "%s", then '
                                      'codex plugin add pm-kit@pm-kit, then codex plugin add pm-kit-hooks@pm-kit'
                                      % (self.home, self.root)])

    def test_a_marked_session_installs_nothing(self):
        codex.Step(environ=dict(self.env, CODEX_HOME=self.home, PM_KIT_ROLE='pm'))(self.export, self.lines.append, True)
        self.assertIn('codex: skipped: a marked session (pm)', self.text())
        self.assertFalse(os.path.exists(os.path.join(self.home, 'plugins')))

    def test_a_marked_session_leaves_a_deferral_as_it_is(self):
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        codex.Step(environ=dict(self.env, CODEX_HOME=self.home, PM_KIT_ROLE='pm'))(self.export, self.lines.append, True)
        self.assertEqual(plugin_state.pending(self.root), {'codex': pi.DEFERRED})

    def test_no_codex_config_after_a_deferral_clears_the_flag(self):
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        os.remove(os.path.join(self.home, 'config.toml'))
        self.step(apply=True)
        self.assertIn('nothing to refresh', self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_no_pm_kit_marketplace_after_a_deferral_clears_the_flag(self):
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        write(os.path.join(self.home, 'config.toml'), "model = 'x'\n")
        self.step(apply=True)
        self.assertIn('config.toml names no pm-kit marketplace', self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_a_dry_run_step_leaves_the_flag(self):
        plugin_state.set_pending(self.root, 'codex', pi.DEFERRED)
        os.remove(os.path.join(self.home, 'config.toml'))
        self.step()
        self.assertEqual(plugin_state.pending(self.root), {'codex': pi.DEFERRED})


class MarketplaceTest(InstallCase):
    def path(self):
        return os.path.join(self.root, *pi.MARKETPLACE)

    def test_apply_writes_codexs_marketplace_naming_the_export_folder(self):
        self.assertTrue(pi.marketplace(self.export, self.lines.append, apply=True))
        got = json.loads(read(self.path()))
        self.assertEqual(got, pi.marketplace_body('bbbbbbbbbbbb'))
        self.assertEqual([(p['name'], p['source']) for p in got['plugins']],
                         [('pm-kit', {'source': 'local', 'path': './bbbbbbbbbbbb'}),
                          ('pm-kit-hooks', {'source': 'local', 'path': './bbbbbbbbbbbb/hosts/codex/shell/hooks-plugin'})])
        self.assertEqual(self.lines, ['codex: marketplace %s names ./bbbbbbbbbbbb' % self.path()])
        self.lines[:] = []
        self.assertTrue(pi.marketplace(self.export, self.lines.append, apply=True))   # current: no line
        self.assertEqual(self.lines, [])

    def test_a_dry_run_names_the_write_and_writes_nothing(self):
        self.assertFalse(pi.marketplace(self.export, self.lines.append, apply=False))
        self.assertFalse(os.path.exists(self.path()))
        self.assertEqual(self.lines, ['codex: would write %s naming ./bbbbbbbbbbbb' % self.path()])

    @windows_only('directory junctions are Windows only')
    def test_a_junction_on_the_way_is_never_followed(self):
        elsewhere = os.path.join(self.base, 'elsewhere')
        os.makedirs(elsewhere)
        link(elsewhere, os.path.join(self.root, '.agents'))
        self.assertFalse(pi.marketplace(self.export, self.lines.append, apply=True))
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertIn('is a link: never followed', self.text())

    def test_a_marketplace_that_cannot_be_written_installs_nothing(self):
        write(os.path.join(self.root, '.agents'), 'a file where the folder goes\n')
        codex.Step(environ=dict(self.env, CODEX_HOME=self.home))(self.export, self.lines.append, True)
        self.assertEqual(len(self.lines), 1, self.lines)
        self.assertIn('codex: FAILED: cannot write the Codex marketplace', self.lines[0])
        self.assertIn('nothing installed', self.lines[0])


class RefreshTest(Base):
    """plugin_refresh's run with the Codex step: the export, then Codex's install of it."""

    def test_refresh_exports_then_codex_installs_and_prune_keeps_codexs_export(self):
        sha = self.push({'hosts/codex/shell/plugin.json': CODEX_MANIFEST})
        home = os.path.join(self.k.base, 'codex-home')
        write(os.path.join(home, 'config.toml'), "[marketplaces.pm-kit]\nsource = '%s'\n\n"
              "[plugins.\"pm-kit@pm-kit\"]\nenabled = true\n" % self.k.root)
        for n, month in (('a', 1), ('b', 2), ('c', 3), ('d', 4)):
            folder = os.path.join(self.k.root, n * 12)
            os.makedirs(folder)
            write(os.path.join(folder, plugin_layout.MARKER),
                  json.dumps({'sha': n * 40, 'exported_at': '2026-0%d-01T00:00:00' % month}))
        old = os.path.join(self.k.root, 'aaaaaaaaaaaa')
        cache = os.path.join(home, 'plugins', 'cache', 'pm-kit', 'pm-kit', '0.1.0-main.1')
        write(os.path.join(cache, plugin_layout.MARKER), '{"sha": "%s"}\n' % ('a' * 40))
        exe = os.path.join(self.k.base, 'codex.exe')
        write(exe, 'x\n')
        calls = []
        step = codex.Step(environ={'CODEX_HOME': home, 'PM_KIT_CODEX_EXE': exe, 'PATH': ''})
        f = self.k.folders('.claude')
        self.k.seed_migrated(f)
        runner = accounts.Runner(self.k.home, claude='claude.cmd', run_proc=FakeProc())
        import hosts.codex.adapter.plugin_install as mod
        real = mod._run
        mod._run = lambda argv, env: calls.append(argv) or Done(1, b'', b'stand-in')
        self.addCleanup(setattr, mod, '_run', real)
        patcher = mock.patch.object(mod, 'codex_running', lambda: False, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        code = plugin_refresh.refresh(self.k.kit, self.s, f, self.lines.append, apply=True, runner=runner, now=NOW,
                         own=(1234, 99), alive=lambda pid, ctime: False, copies=[step],
                         in_use=lambda: plugin_prune.InUse(['x'], set(), []))
        self.assertEqual(code, 0, self.lines)
        self.assertTrue(os.path.isdir(old), self.lines)            # Codex's cache came from it
        self.assertFalse(os.path.isdir(os.path.join(self.k.root, 'b' * 12)), self.lines)
        self.assertIn('host plugin copy names it: aaaaaaaaaaaa', self.text())
        self.assertEqual(calls, [[os.path.realpath(exe), 'plugin', 'add', 'pm-kit@pm-kit']])
        self.assertIn('codex: FAILED: codex plugin add pm-kit@pm-kit exited 1: stand-in', self.text())
        self.assertTrue(os.path.isfile(os.path.join(self.k.root, sha[:12], '.codex-plugin', 'plugin.json')))

    def test_a_kit_update_puts_the_current_roles_where_codex_loads_them(self):
        roles = {content.CodexContent.role_path(r): role_file(r) for r in ('a', 'b')}
        sha = self.push(dict(roles, **{'hosts/codex/shell/plugin.json': CODEX_MANIFEST}))
        home = os.path.join(self.k.base, 'codex-home')
        write(os.path.join(home, 'config.toml'), "[marketplaces.pm-kit]\nsource = '%s'\n\n"
              "[plugins.\"pm-kit@pm-kit\"]\nenabled = true\n" % self.k.root)
        write(os.path.join(home, 'agents', 'worker.toml'), 'name = "worker"\n')      # not the kit's
        exe = os.path.join(self.k.base, 'codex.exe')
        write(exe, 'x\n')
        export = os.path.join(self.k.root, sha[:12])

        def add(argv, env):       # codex plugin add: Codex copies the export's version into its cache
            if argv[-1] != pi.KEY:
                return Done(1, b'', b'stand-in')
            version = pi.manifest_version(export)
            write(os.path.join(env['CODEX_HOME'], 'plugins', 'cache', 'pm-kit', 'pm-kit', version,
                               plugin_layout.MARKER), '{"sha": "%s"}\n' % sha)
            return Done(0)
        for name, value in (('_run', add), ('codex_running', lambda: False)):
            patcher = mock.patch.object(pi, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        f = self.k.folders('.claude')
        self.k.seed_migrated(f)
        runner = accounts.Runner(self.k.home, claude='claude.cmd', run_proc=FakeProc())
        step = codex.Step(environ={'CODEX_HOME': home, 'PM_KIT_CODEX_EXE': exe, 'PATH': ''})
        code = plugin_refresh.refresh(self.k.kit, self.s, f, self.lines.append, apply=True, runner=runner, now=NOW,
                                      own=(1234, 99), alive=lambda pid, ctime: False, copies=[step],
                                      in_use=lambda: plugin_prune.InUse(['x'], set(), []))
        self.assertEqual(code, 0, self.lines)
        self.assertEqual(sorted(os.listdir(os.path.join(home, 'agents'))), ['kit-a.toml', 'kit-b.toml', 'worker.toml'],
                         self.lines)
        self.assertEqual({r: read(os.path.join(home, 'agents', 'kit-%s.toml' % r)) for r in ('a', 'b')},
                         {r: role_file(r) for r in ('a', 'b')}, self.lines)
        self.assertEqual(read(os.path.join(home, 'agents', 'worker.toml')), 'name = "worker"\n')
        self.assertIn('codex: agent roles: wrote 2, removed 0 in %s' % os.path.join(home, 'agents'), self.text())


def role_file(role, body='x'):
    """A rendered role file's text: the renderer's generated-file line first."""
    return '# %s\nname = "kit-%s"\ndeveloper_instructions = "%s"\n' % (
        content.banner(content.role_source(role)), role, body)


class AgentsTest(InstallCase):
    """The kit-<role>.toml roles follow pm-kit into <CODEX_HOME>\\agents (plugin_install.install_agents,
    run by the step when pm-kit is current or added); a file that is not the kit's is never touched."""

    def setUp(self):
        super().setUp()
        pi.marketplace(self.export, lambda line: None, apply=True)
        self.cache('1.0.0-main.2')                 # pm-kit current: no add needed
        self.hooks_cache()
        for r in ('a', 'b'):
            write(os.path.join(self.export, *content.CodexContent.role_path(r).split('/')), role_file(r))
        self.agents = os.path.join(self.home, 'agents')

    def step(self, apply=True, **env):
        codex.Step(environ=dict(self.env, CODEX_HOME=self.home, **env))(self.export, self.lines.append, apply)

    def role(self, name):
        return read(os.path.join(self.agents, name))

    def test_apply_writes_each_role_removes_a_retired_one_and_leaves_the_rest(self):
        write(os.path.join(self.agents, 'worker.toml'), 'name = "worker"\n')
        write(os.path.join(self.agents, 'kit-old.toml'), role_file('old'))
        write(os.path.join(self.agents, 'kit-mine.toml'), 'name = "kit-mine"\n')
        write(os.path.join(self.agents, 'kit-b.toml'), role_file('b', 'stale'))
        self.step()
        self.assertEqual((self.role('kit-a.toml'), self.role('kit-b.toml')), (role_file('a'), role_file('b')))
        self.assertEqual(sorted(os.listdir(self.agents)), ['kit-a.toml', 'kit-b.toml', 'kit-mine.toml', 'worker.toml'])
        self.assertEqual(self.role('worker.toml'), 'name = "worker"\n')
        self.assertEqual(self.role('kit-mine.toml'), 'name = "kit-mine"\n')
        self.assertIn("codex: %s is not the kit's" % os.path.join(self.agents, 'kit-mine.toml'), self.text())
        self.assertIn('codex: agent roles: wrote 2, removed 1 in %s' % self.agents, self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_a_role_file_that_is_not_the_kits_is_left_as_it_is(self):
        write(os.path.join(self.agents, 'kit-a.toml'), 'name = "kit-a"\n')
        self.step()
        self.assertEqual(self.role('kit-a.toml'), 'name = "kit-a"\n')
        self.assertIn("codex: %s is not the kit's" % os.path.join(self.agents, 'kit-a.toml'), self.text())

    def test_current_roles_are_a_line_and_no_write(self):
        self.step()
        self.lines[:] = []
        self.step()
        self.assertIn('codex: agent roles current (%s)' % self.agents, self.text())
        self.assertNotIn('wrote', self.text())

    def test_a_dry_run_names_the_writes_and_writes_nothing(self):
        self.step(apply=False)
        self.assertFalse(os.path.exists(self.agents))
        self.assertIn('codex: would write agent roles a, b and remove none in %s' % self.agents, self.text())

    def test_an_export_with_no_role_file_writes_and_removes_nothing(self):
        gitfixture.rmtree(os.path.join(self.export, *content.AGENTS_REL.split('/')))
        write(os.path.join(self.agents, 'kit-x.toml'), role_file('x'))
        self.step()
        self.assertEqual(os.listdir(self.agents), ['kit-x.toml'])
        self.assertEqual(self.role('kit-x.toml'), role_file('x'))
        self.assertIn('has no hosts/codex/shell/agents/kit-*.toml: agent roles left as they are', self.text())

    def test_a_deferred_pm_kit_add_writes_no_roles(self):
        gitfixture.rmtree(os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit'))
        with mock.patch.object(pi, 'codex_running', lambda: True):
            self.step()
        self.assertIn(pi.DEFERRED, self.lines)
        self.assertFalse(os.path.exists(self.agents))

    def test_pm_kit_current_while_codex_runs_writes_the_roles_whatever_the_hooks_add_did(self):
        gitfixture.rmtree(os.path.join(self.home, 'plugins', 'cache', 'pm-kit', 'pm-kit-hooks'))
        with mock.patch.object(pi, 'codex_running', lambda: True):
            self.step()
        self.assertIn(pi.DEFERRED, self.lines)                   # the pm-kit-hooks add
        self.assertEqual(self.role('kit-a.toml'), role_file('a'))

    def test_a_marked_session_writes_no_roles(self):
        self.step(PM_KIT_ROLE='pm')
        self.assertFalse(os.path.exists(self.agents))

    @windows_only('directory junctions are Windows only')
    def test_a_junction_for_the_agents_folder_is_refused_and_sets_no_flag(self):
        elsewhere = os.path.join(self.base, 'elsewhere')
        os.makedirs(elsewhere)
        link(elsewhere, self.agents)
        self.step()
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertIn('codex: FAILED: agent roles not written to %s' % self.agents, self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_a_file_where_the_agents_folder_goes_is_failed_and_sets_no_flag(self):
        write(self.agents, 'a file\n')
        self.step()
        self.assertIn('codex: FAILED: agent roles not written to %s' % self.agents, self.text())
        self.assertEqual(plugin_state.pending(self.root), {})

    def held(self, platform_name):
        """A step whose first os.replace onto a role file is refused (PermissionError), on `platform_name`."""
        real = os.replace
        calls = []

        def replace(src, dst, *a, **kw):
            if os.path.dirname(str(dst)) == self.agents:
                calls.append(dst)
                if len(calls) == 1:
                    raise PermissionError(13, 'in use', dst)
            return real(src, dst, *a, **kw)
        with mock.patch.object(pi.os, 'replace', replace), mock.patch.object(kitplatform, 'NAME', platform_name):
            self.step()
        return calls

    def test_on_windows_a_role_file_still_held_is_a_deferral_and_the_next_role_is_written(self):
        self.held('windows')
        held = os.path.join(self.agents, 'kit-a.toml')
        self.assertFalse(os.path.exists(held))
        self.assertFalse(os.path.exists(held + '.tmp'))           # the .tmp goes when replace fails
        self.assertEqual(self.role('kit-b.toml'), role_file('b'))
        flag = plugin_state.pending(self.root)['codex']
        self.assertTrue(flag.startswith('codex: deferred: agent role files held open or denied: %s' % held), flag)
        self.assertIn(flag, self.lines)

    def test_on_windows_a_retired_role_still_held_is_a_deferral_naming_it(self):
        old = os.path.join(self.agents, 'kit-old.toml')
        write(old, role_file('old'))

        real = os.remove

        def remove(path, *a, **kw):
            if str(path) == old:
                raise PermissionError(13, 'in use', path)
            return real(path, *a, **kw)
        with mock.patch.object(pi.os, 'remove', remove), mock.patch.object(kitplatform, 'NAME', 'windows'):
            self.step()
        self.assertEqual(self.role('kit-old.toml'), role_file('old'))
        self.assertEqual(self.role('kit-a.toml'), role_file('a'))
        flag = plugin_state.pending(self.root)['codex']
        self.assertTrue(flag.startswith('codex: deferred: agent role files held open or denied: %s' % old), flag)

    def test_a_retired_role_gone_before_its_remove_counts_as_removed(self):
        old = os.path.join(self.agents, 'kit-old.toml')
        write(old, role_file('old'))
        real = os.remove

        def remove(path, *a, **kw):
            if str(path) == old:
                real(path)
                raise FileNotFoundError(2, 'gone', path)
            return real(path, *a, **kw)
        with mock.patch.object(pi.os, 'remove', remove):
            self.step()
        self.assertIn('codex: agent roles: wrote 2, removed 1 in %s' % self.agents, self.text())
        self.assertNotIn('FAILED', self.text())

    def test_a_permission_error_opening_the_tmp_is_failed_and_sets_no_flag(self):
        real = os.open

        def refuse(path, *a, **kw):
            if str(path).endswith('.tmp'):
                raise PermissionError(13, 'denied', path)
            return real(path, *a, **kw)
        with mock.patch.object(os, 'open', refuse), mock.patch.object(kitplatform, 'NAME', 'windows'):
            self.step()
        for r in ('a', 'b'):
            self.assertIn('codex: FAILED: agent role %s not written' % os.path.join(self.agents, 'kit-%s.toml' % r),
                          self.text())
        self.assertEqual(os.listdir(self.agents), [])
        self.assertEqual(plugin_state.pending(self.root), {})

    @windows_only('directory junctions are Windows only')
    def test_a_link_at_a_role_file_is_refused_and_the_next_role_is_written(self):
        elsewhere = os.path.join(self.base, 'elsewhere')
        os.makedirs(elsewhere)
        os.makedirs(self.agents)
        link(elsewhere, os.path.join(self.agents, 'kit-a.toml'))
        self.step()
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertIn('codex: FAILED: agent role %s not read: a link' % os.path.join(self.agents, 'kit-a.toml'),
                      self.text())
        self.assertEqual(self.role('kit-b.toml'), role_file('b'))
        self.assertEqual(plugin_state.pending(self.root), {})

    def test_a_tmp_name_taken_by_a_file_link_is_never_written_through(self):
        theirs = os.path.join(self.base, 'theirs.toml')
        write(theirs, 'theirs\n')
        os.makedirs(self.agents)
        try:
            os.symlink(theirs, os.path.join(self.agents, 'kit-a.toml.tmp'))
        except (OSError, NotImplementedError) as e:
            self.skipTest('cannot make a file symlink here: %s' % e)
        self.step()
        self.assertEqual(read(theirs), 'theirs\n')
        self.assertEqual(self.role('kit-a.toml'), role_file('a'))

    def test_a_file_named_a_role_in_another_case_is_left_as_it_is(self):
        mine = os.path.join(self.agents, 'Kit-a.toml')
        write(mine, 'name = "mine"\n')
        if not os.path.exists(os.path.join(self.agents, 'kit-a.toml')):
            self.skipTest('this file system tells names apart by case')
        self.step()
        self.assertEqual(sorted(os.listdir(self.agents)), ['Kit-a.toml', 'kit-b.toml'])
        self.assertEqual(read(mine), 'name = "mine"\n')
        self.assertIn("codex: %s is there in another case" % os.path.join(self.agents, 'kit-a.toml'), self.text())

    def test_on_linux_a_permission_error_is_failed_and_sets_no_flag(self):
        self.held('linux')
        self.assertIn('codex: FAILED: agent role %s not written' % os.path.join(self.agents, 'kit-a.toml'),
                      self.text())
        self.assertEqual(self.role('kit-b.toml'), role_file('b'))
        self.assertEqual(plugin_state.pending(self.root), {})


if __name__ == '__main__':
    unittest.main()
