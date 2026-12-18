"""tools/plugin_refresh.py end to end: a temp home and LOCALAPPDATA, a fake claude.cmd (a `claude`
script on Linux) first on PATH that logs each call; the dry run writes nothing, --apply logs the
per-folder calls. The export root is the machine config's plugin.export_dir (the home fence
refuses the default). On Linux the profile and the managed settings are the password database's
and /etc/claude-code, so a sitecustomize in the tool's PYTHONPATH points both at temp folders."""
import json
import os
import re
import subprocess
import stat
import sys
import unittest

import kitlib.platform
from tests import gitfixture
from tests.home import machine_config
from tests.pluginsource import Kit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(ROOT, 'tools', 'plugin_refresh.py')


def tree(root):
    """{relative path: bytes} of every file under root ({} when it does not exist)."""
    out = {}
    for d, _s, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            with open(p, 'rb') as fh:
                out[os.path.relpath(p, root)] = fh.read()
    return out


class ToolTest(unittest.TestCase):
    def setUp(self):
        self.k = Kit(self)
        self.lad = os.path.join(self.k.base, 'lad')
        self.bin = os.path.join(self.k.base, 'bin')
        self.log = os.path.join(self.k.base, 'claude.log')
        os.makedirs(self.lad)
        os.makedirs(self.bin)
        self.default, self.two = self.k.folders('.claude', '.claude-two')
        self.pf = os.path.join(self.k.base, 'pf')
        if kitlib.platform.NAME == 'windows':
            with open(os.path.join(self.bin, 'claude.cmd'), 'w', encoding='ascii', newline='\r\n') as fh:
                fh.write('@echo off\n>>"%s" echo [%%CLAUDE_CONFIG_DIR%%] %%*\nexit /b 0\n' % self.log)
            self.root = os.path.join(self.lad, 'pm-kit', 'plugin')
            self.watch = self.lad           # what a dry run must leave as it was
            self.managed = os.path.join(self.pf, 'ClaudeCode', 'managed-settings.json')
        else:
            claude = os.path.join(self.bin, 'claude')
            with open(claude, 'w', newline='\n') as fh:
                fh.write('#!/bin/sh\necho "[$CLAUDE_CONFIG_DIR] $*" >> "%s"\n' % self.log)
            os.chmod(claude, os.stat(claude).st_mode | stat.S_IXUSR)
            profile = os.path.join(self.k.base, 'profile')     # not the home: the home fence refuses that
            self.root = os.path.join(profile, '.local', 'share', 'pm-kit', 'plugin')
            self.watch = os.path.join(profile, '.local', 'share')
            self.managed = os.path.join(self.k.base, 'managed-settings.json')
            self.site = os.path.join(self.k.base, 'site')
            os.makedirs(self.site)
            with open(os.path.join(self.site, 'sitecustomize.py'), 'w', newline='\n') as fh:
                fh.write('import os, sys\n'
                         'try:\n'
                         '    sys.path.insert(0, %r)\n'
                         '    from kitlib.platform.linux import paths\n'
                         '    from hosts.claude.adapter import host\n'
                         '    paths._pw_dir = lambda: %r\n'
                         '    host.LINUX_MANAGED_SETTINGS = %r\n'
                         'except BaseException:       # fail closed: never run on the real profile\n'
                         '    os._exit(97)\n' % (ROOT, profile, self.managed))
        # the tool is marked for the home fence, which refuses the default export root
        machine_config(self.k.home, {'plugin': {'export_dir': self.root}}, case=self)

    def run_tool(self, *args):
        env = gitfixture.fixture_env({'USERPROFILE': self.k.home, 'HOME': self.k.home,
                                      'LOCALAPPDATA': self.lad})
        env.pop('CLAUDE_CONFIG_DIR', None)
        env.pop('CODEX_HOME', None)                             # the Codex home: <temp home>\.codex
        env['ProgramW6432'] = env['ProgramFiles'] = self.pf     # never the machine's managed settings
        env['PATH'] = self.bin + os.pathsep + env.get('PATH', '')
        if kitlib.platform.NAME != 'windows':
            env['PYTHONPATH'] = self.site + os.pathsep + env.get('PYTHONPATH', '')
            env['PYTHONDONTWRITEBYTECODE'] = '1'    # else the tool caches the sitecustomize in the test base
        return subprocess.run([sys.executable, TOOL, '--kit', self.k.kit] + list(args), env=env,
                              capture_output=True, text=True, encoding='utf-8', errors='replace',
                              timeout=120)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding='utf-8', errors='replace') as fh:
            return [l.strip() for l in fh if l.strip()]

    def test_dry_run_writes_nothing_migrate_one_folder_then_apply(self):
        os.makedirs(self.root)
        before = tree(self.watch)
        r = self.run_tool('--migrate')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('DRY RUN', r.stdout)
        r = self.run_tool()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)      # no folder migrated yet
        self.assertIn('DRY RUN', r.stdout)
        self.assertEqual(tree(self.watch), before)
        self.assertEqual(self.calls(), [])
        r = self.run_tool('--migrate', '--apply', '--folder', self.two)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls(), [
            '[%s] plugin marketplace remove pm-kit' % self.two,
            '[%s] plugin marketplace add %s' % (self.two, self.root),
            '[%s] plugin install pm-kit@pm-kit -s user' % self.two])
        os.remove(self.log)
        r = self.run_tool('--apply')                 # the default folder is not migrated yet
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        # the hint names the kit's own tool in full (docs/install.md "Ported repo tools")
        self.assertRegex(r.stdout, re.escape('REFUSED %s: not migrated to the export yet: ' % self.default)
                         + 'python3? ' + re.escape('"%s" --migrate --apply --folder "%s"'
                                                   % (TOOL.replace('\\', '/'), self.default)))
        self.assertEqual(self.calls(), [])           # two is current already
        self.k.repo.write('later.txt', 'z\n')
        self.k.repo.commit('later', 'later.txt')
        self.k.repo.git('push', '-q', 'origin', 'main')
        r = self.run_tool('--apply', '--folder', self.two)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls(), [
            '[%s] plugin marketplace update pm-kit' % self.two,
            '[%s] plugin update pm-kit@pm-kit' % self.two])
        sha = self.k.repo.git('rev-parse', 'refs/remotes/origin/main')
        self.assertTrue(os.path.isdir(os.path.join(self.root, sha[:12])))

    def test_a_folder_that_is_not_an_account_folder_is_refused(self):
        r = self.run_tool('--apply', '--folder', self.two, '--folder', os.path.join(self.k.base, 'nope'))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('REFUSED: not an account folder on this machine: %s'
                      % os.path.join(self.k.base, 'nope'), r.stdout)
        self.assertFalse(os.path.exists(self.root))
        self.assertEqual(self.calls(), [])

    def test_a_marketplace_path_off_the_export_is_a_warning_and_nothing_is_rewritten(self):
        elsewhere = os.path.join(self.k.base, 'elsewhere')
        known = os.path.join(self.two, 'plugins', 'known_marketplaces.json')
        managed = self.managed
        for path, data in ((known, {'pm-kit': {'installLocation': elsewhere}}),
                           (managed, {'extraKnownMarketplaces': {'pm-kit': {'source': {'path': elsewhere}}}})):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(data, fh)
        before = tree(self.k.base)
        r = self.run_tool('--folder', self.two)
        self.assertIn('WARNING: pm-kit marketplace in %s is %s, not the export %s'
                      % (self.two, elsewhere, self.root), r.stdout)
        self.assertIn('WARNING: pm-kit marketplace in the managed settings is %s' % elsewhere, r.stdout)
        self.assertIn('DRY RUN', r.stdout)
        self.assertEqual(tree(self.k.base), before)

    def test_bad_usage_exits_2(self):
        self.assertEqual(self.run_tool('--nope').returncode, 2)

    def test_prune_caches_with_migrate_exits_2(self):
        r = self.run_tool('--prune-caches', '--migrate')
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('--prune-caches and --migrate', r.stderr)


if __name__ == '__main__':
    unittest.main()
