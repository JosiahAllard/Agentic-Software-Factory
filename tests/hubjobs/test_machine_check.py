"""kitlib.hubjobs.machine_check: the hub's machine-check job. Its note and wrapper, the job through
the real runner and the hub's GET /health, and each check on fakes and temp folders: nothing reads
this machine's environment, config, account folders, task scheduler or foreground lock.

Moved here from tests/pmstart (the PM checklist is gone): the plugin_enabled, agent_temp, cdrive and
foreground lock cases, the check-only kit currency cases, and the marketplace cases of
tests/pluginsource/test_marketplace_paths.py and test_pluginsource.py (the migrated folders only,
a managed reader that fails, an unreadable file or state, a record of another folder)."""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kitlib import kitroot
from kitlib.config import ConfigError, user as kuser
from kitlib.git import cmd as gitcmd
from kitlib.hubjobs import machine_check as mc
from kitlib.hubsite import jobs
from kitlib.launcher import accounts
from kitlib.platform import dll
from kitlib.pluginsource import layout as plugin_layout, state as plugin_state
from kitlib.records import landing
from kitlib.schedtask import read as taskread
from tests import gitfixture
from tests.pluginsource.test_marketplace_paths import MarketplaceCase
from tests.platforms import windows_only


def fixed(*lines):
    return lambda home: list(lines)


def raising(e):
    def check(home):
        raise e
    return check


class NoteTest(unittest.TestCase):
    def run_job(self, checks, home=None):
        return mc.MachineCheck(home=home, checks=checks)(None)

    def test_all_well_is_ok_with_the_check_count(self):
        self.assertEqual(self.run_job([('a', fixed()), ('b', fixed())]), 'ok (2 checks)')

    def test_problems_are_counted_and_joined_and_never_start_with_ok(self):
        got = self.run_job([('a', fixed('x is off')), ('b', fixed()), ('c', fixed('y', 'z'))])
        self.assertEqual(got, '3 problem(s): x is off; y; z')
        self.assertFalse(got.startswith('ok'))

    def test_a_raising_check_is_a_could_not_check_line_with_no_rejected_value(self):
        boom = ConfigError("hub.access.team must be an Access team name (one DNS label), not 'Secret Team'")
        got = self.run_job([('a', raising(boom)), ('b', fixed('after'))])
        self.assertEqual(got, '2 problem(s): could not check a: ConfigError: hub.access.team must be an '
                              'Access team name (one DNS label); after')
        self.assertNotIn('Secret', got)

    def test_each_check_gets_the_home(self):
        seen = []
        self.run_job([('a', lambda home: seen.append(home) or [])], home='H')
        self.assertEqual(seen, ['H'])

    def test_a_long_note_is_cut(self):
        got = self.run_job([('a', fixed('x' * (mc.NOTE_MAX * 2)))])
        self.assertEqual(len(got), mc.NOTE_MAX)
        self.assertTrue(got.endswith('...'))

    def test_make_gives_the_job_with_the_sources_home(self):
        job = mc.make(mock.Mock(home='H'))
        self.assertEqual((job.name, job.every_s, job.run.home), ('machine-check', 900, 'H'))
        self.assertEqual([n for n, _ in job.run.checks],
                         ['marketplace', 'plugin_enabled', 'agent_temp', 'cdrive', 'console_tasks',
                          'foreground_lock', 'kit_currency'])


class RunnerTest(unittest.TestCase):
    """Done-when: the job through the real jobs.Jobs runner, and its note in the hub's GET /health."""

    def test_a_problem_is_the_note_and_never_a_failure(self):
        with mock.patch.object(mc, 'CHECKS', [('a', fixed('x is off')), ('b', raising(OSError('gone')))]):
            runner = jobs.Jobs([mc.make(mock.Mock(home='H'))], notify=None)
        for _ in range(jobs.FAIL_PUSH):
            runner.run_now(mc.NAME)
        block = runner.status()[mc.NAME]
        self.assertEqual(block['note'], '2 problem(s): x is off; could not check b: OSError: gone')
        self.assertEqual((block['failures'], block['error'], block['runs']), (0, None, jobs.FAIL_PUSH))

    def test_the_hub_health_shows_the_note(self):
        from tests.hubsite.httpfix import get
        from tests.hubsite.test_jobs import standin
        from tests.hubsite.test_serve import HEALTH, ServeCase

        class Case(ServeCase):
            def runTest(inner):
                pass
        case = Case()
        case.setUp()
        try:
            with mock.patch.object(mc, 'CHECKS', [('a', fixed()), ('b', fixed())]):
                hub = case.build(jobs=[standin(mc.make)])
            hub.start()
            self.assertIs(hub.jobs.run_now(mc.NAME), True)
            block = get(hub.port, HEALTH, case.agent).json()['jobs'][mc.NAME]
            self.assertEqual((block['note'], block['every_s'], block['failures']), ('ok (2 checks)', 900, 0))
            self.assertTrue(hub.close())
        finally:
            case.doCleanups()


class MarketplaceTest(MarketplaceCase):
    def setUp(self):
        super().setUp()
        self.s = plugin_layout.Settings(self.export, False, 'origin')

    def state(self, folders=(), migrated=None, extra=None):
        records = {f: {'migrated': True, 'rc': 0} for f in (folders if migrated is None else migrated)}
        records.update(extra or {})
        os.makedirs(self.export, exist_ok=True)
        plugin_state.write_state(self.export, {'sha': 'a' * 40, 'folders': records})

    def check(self, folders, managed=None):
        return mc.marketplace(settings=self.s, folders=folders, managed=managed or (lambda: None))

    def test_a_migrated_folder_pointing_elsewhere_is_a_line(self):
        good, bad = self.account('a', self.export), self.account('b', self.elsewhere)
        self.state([good, bad])
        lines = self.check([good, bad])
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('in %s is %s, not the export %s' % (bad, self.elsewhere, self.export), lines[0])

    def test_the_managed_settings_file_is_checked(self):
        acct, m = self.account('a', self.export), self.managed(self.elsewhere)
        self.state([acct])
        lines = self.check([acct], managed=lambda: m)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('extraKnownMarketplaces', lines[0])

    def test_all_at_the_export_gives_no_line(self):
        acct, m = self.account('a', self.export), self.managed(self.export)
        self.state([acct])
        self.assertEqual(self.check([acct], managed=lambda: m), [])

    def test_only_migrated_folders_are_checked(self):
        done, todo = self.account('a', self.export), self.account('b', self.elsewhere)
        self.state([done, todo], migrated=[done])
        self.assertEqual(self.check([done, todo]), [])      # plugin-refresh reports the unmigrated one

    def test_a_record_of_a_folder_not_asked_about_gives_no_line(self):
        default, gone = self.account('a', self.export), self.account('b', self.elsewhere)
        self.state([default], extra={gone: {'migrated': True}})
        self.assertEqual(self.check([default]), [])
        self.assertEqual(self.check([]), [])

    def test_a_record_that_is_not_an_object_is_no_line_and_no_crash(self):
        default = self.account('a', self.export)
        junk = self.account('b', self.elsewhere)
        self.state([default], extra={junk: 'not a dict'})
        self.assertEqual(self.check([default, junk]), [])

    def test_a_corrupt_or_missing_file_never_raises(self):
        corrupt, none = self.account('a', text='{not json'), self.account('b')
        m = self.managed(text='\x00garbage')
        self.state([corrupt, none])
        lines = self.check([corrupt, none], managed=lambda: m)
        self.assertEqual(len(lines), 2, lines)
        self.assertTrue(all(l.startswith('could not check the pm-kit marketplace path in ') for l in lines), lines)
        gone = os.path.join(self.top, 'no-such', 'managed-settings.json')
        self.assertEqual(self.check([none], managed=lambda: gone), [])

    def test_a_failing_managed_reader_or_check_is_the_jobs_line(self):
        acct = self.account('a', self.export)
        self.state([acct])

        def no_registry():
            raise ValueError('no registry')
        check = lambda home: mc.marketplace(settings=self.s, folders=[acct], managed=no_registry)
        self.assertEqual(mc.run_checks([('marketplace', check)]),
                         ['could not check marketplace: ValueError: no registry'])
        with mock.patch.object(accounts, 'marketplace_mismatches', side_effect=RuntimeError('boom')):
            self.assertEqual(mc.run_checks([('marketplace', lambda home: self.check([acct]))]),
                             ['could not check marketplace: RuntimeError: boom'])

    def test_no_export_state_or_no_settings_is_no_line(self):
        acct = self.account('a', self.elsewhere)
        self.assertEqual(self.check([acct]), [])            # plugin-refresh reports "no export"
        self.assertEqual(mc.marketplace(settings=None, folders=[acct]), [])

    def test_an_unreadable_state_is_the_jobs_line(self):
        os.makedirs(self.export)
        with open(os.path.join(self.export, plugin_state.STATE), 'w', encoding='utf-8') as fh:
            fh.write('{not json')
        lines = mc.run_checks([('marketplace', lambda home: self.check([]))])
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('could not check marketplace: StateError: cannot read '), lines)

    def test_the_default_folders_are_this_machines_and_the_tests_fence_them(self):
        # replaces tests/pluginsource/test_home_fence.py CurrentLinesFenceTest
        self.state([self.account('a', self.export)])
        with self.assertRaises(kuser.HomeFenced):
            mc.marketplace(settings=self.s, managed=lambda: None)


PID = 'pm-kit@pm-kit'


class PluginEnabledTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='kit-machine-check-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def folder(self, name, doc=None, raw=None):
        d = os.path.join(self.root, name)
        os.makedirs(d)
        if doc is not None:
            raw = json.dumps(doc).encode('utf-8')
        if raw is not None:
            with open(os.path.join(d, 'settings.json'), 'wb') as f:
                f.write(raw)
        return d

    def check(self, folders, packs=()):
        return mc.plugin_enabled(settings=object(), folders=folders, packs=list(packs))

    def test_absent_warns_true_and_false_are_silent(self):
        on = self.folder('.claude', {'enabledPlugins': {PID: True}})
        off = self.folder('.claude-off', {'enabledPlugins': {PID: False}})       # the owner's choice
        none = self.folder('.claude-none')                                       # no settings.json
        other = self.folder('.claude-other', {'enabledPlugins': {'x@y': True}, 'model': 'opus'})
        got = self.check([on, off, none, other])
        self.assertEqual(len(got), 1, got)
        self.assertIn('pm-kit plugin: not enabled in %s, %s' % (none, other), got[0])
        self.assertIn('/tools/machine_setup.py" --apply', got[0])
        self.assertIn('docs/machine-setup.md "Default mode"', got[0])
        self.assertEqual(self.check([on, off]), [])

    def test_a_pack_absent_where_the_core_is_enabled_is_its_own_line(self):
        pack = 'pm-kit-creative@pm-kit'
        on = self.folder('.claude', {'enabledPlugins': {PID: True}})
        has = self.folder('.claude-has', {'enabledPlugins': {PID: True, pack: True}})
        off = self.folder('.claude-off', {'enabledPlugins': {PID: True, pack: False}})   # the owner's choice
        core_off = self.folder('.claude-core-off', {'enabledPlugins': {PID: False}})
        none = self.folder('.claude-none')
        got = self.check([on, has, off, core_off, none], packs=[pack])
        self.assertEqual(len(got), 2, got)
        self.assertIn('pm-kit plugin: not enabled in %s' % none, got[0])
        self.assertTrue(got[1].startswith('pm-kit pack plugin %s: not enabled in %s: %s "' % (pack, on, kitroot.python())), got[1])
        self.assertIn('/tools/machine_setup.py" --apply', got[1])
        self.assertEqual(self.check([on], packs=[]), [])          # the export lists no pack

    def test_the_packs_default_to_those_the_exports_marketplace_lists(self):
        on = self.folder('.claude', {'enabledPlugins': {PID: True}})
        export = os.path.join(self.root, 'export')
        os.makedirs(os.path.join(export, '.claude-plugin'))
        with open(os.path.join(export, '.claude-plugin', 'marketplace.json'), 'w', encoding='utf-8') as f:
            json.dump({'name': 'pm-kit', 'plugins': [{'name': 'pm-kit'}, {'name': 'pm-kit-creative'}]}, f)
        got = mc.plugin_enabled(settings=mock.Mock(export_dir=export), folders=[on])
        self.assertEqual(len(got), 1, got)
        self.assertIn('pm-kit pack plugin pm-kit-creative@pm-kit: not enabled in %s' % on, got[0])

    def test_a_settings_file_that_is_not_a_json_object_is_named(self):
        bad = self.folder('.claude-bad', raw=b'[1, 2')
        got = self.check([bad])
        self.assertEqual(len(got), 1, got)
        self.assertIn('could not check the pm-kit plugin in %s' % bad, got[0])

    def test_no_plugin_settings_checks_nothing(self):
        self.assertEqual(mc.plugin_enabled(settings=None, folders=[self.folder('.claude-none')]), [])


def temp_fakes(env='X:\\temp', key=None, task=True):
    asked = []

    def task_exists(name):
        asked.append(name)
        if isinstance(task, Exception):
            raise task
        return task
    key = {'dir': 'X:\\temp', 'max_age_days': 3} if key is None else key
    return dict(env=lambda: env, sweep_key=lambda: key, task_exists=task_exists), asked


class AgentTempTest(unittest.TestCase):
    def test_all_set_is_no_line_and_asks_for_the_sweep_task(self):
        f, asked = temp_fakes()
        self.assertEqual(mc.agent_temp(**f), [])
        self.assertEqual(asked, ['agent-temp-sweep'])

    def test_each_missing_piece_is_its_line(self):
        f, _ = temp_fakes(env=None)
        self.assertEqual(mc.agent_temp(**f), ['AGENT_TEMP is not set (machine_setup.py plans it)'])
        f, _ = temp_fakes(key={})
        self.assertEqual(mc.agent_temp(**f),
                         ['agent_temp_sweep is not set in the machine config (machine_setup.py plans it)'])
        f, _ = temp_fakes(task=False)
        self.assertEqual(mc.agent_temp(**f), ["agent temp sweep task agent-temp-sweep is not registered "
                                              "(machine_setup.py --apply registers it, the owner's act)"])
        f, _ = temp_fakes(env='', key={}, task=False)
        self.assertEqual(len(mc.agent_temp(**f)), 3)

    def test_a_failed_task_check_keeps_the_env_and_config_warnings(self):
        f, _ = temp_fakes(env='', key={}, task=RuntimeError('schtasks /Query exit 1: ERROR: Access is denied.'))
        lines = mc.agent_temp(**f)
        self.assertEqual(lines, ['AGENT_TEMP is not set (machine_setup.py plans it)',
                                 'agent_temp_sweep is not set in the machine config (machine_setup.py plans it)',
                                 'could not check the agent temp sweep task agent-temp-sweep: RuntimeError: '
                                 'schtasks /Query exit 1: ERROR: Access is denied.'])

    def test_the_default_readers(self):
        # AGENT_TEMP from kitlib.config.user.agent_temp_value, the key from the home's machine
        # config, the task from the shared reader with the listing timeout
        from kitlib.proc import listing
        seen = []

        def registered(name, timeout):
            seen.append((name, timeout))
            raise RuntimeError('schtasks /Query timed out after %s s' % timeout)
        home = tempfile.mkdtemp(prefix='kit-machine-check-home-')
        self.addCleanup(shutil.rmtree, home, True)
        with mock.patch('kitlib.schedtask.read.task_registered', registered), \
                mock.patch.object(kuser, 'agent_temp_value', lambda: 'X:\\t'), \
                mock.patch.object(kuser, 'user_config', lambda h=None: {'agent_temp_sweep': {'dir': h}}):
            lines = mc.agent_temp(home)
        self.assertEqual(seen, [('agent-temp-sweep', listing.TIMEOUT)])
        self.assertEqual(lines, ['could not check the agent temp sweep task agent-temp-sweep: RuntimeError: '
                                 'schtasks /Query timed out after 4 s'])


D_ENV = {'TEMP': 'D:\\t', 'TMP': 'D:\\t', 'PIP_CACHE_DIR': 'D:\\pip', 'npm_config_cache': 'D:\\npm',
         'NUGET_PACKAGES': 'D:\\nuget', 'DOTNET_CLI_HOME': 'D:\\dotnet',
         'NUGET_HTTP_CACHE_PATH': 'D:\\nh', 'GRADLE_USER_HOME': 'D:\\gr', 'UV_CACHE_DIR': 'D:\\uv',
         'LOCALAPPDATA': 'D:\\local', 'USERPROFILE': 'D:\\home'}
SAME = lambda p: p      # a realpath that follows no link: the tests never read this machine's folders


class CDriveTest(unittest.TestCase):
    """cdrive: the env is a plain dict and the account folders a list, never this machine's."""

    def lines(self, folders=('D:\\claude',), **over):
        env = dict(D_ENV)
        env.update(over)
        return mc.cdrive(environ={k: v for k, v in env.items() if v is not None}, realpath=SAME,
                         folders=list(folders))

    def test_nothing_on_c_is_no_line(self):
        self.assertEqual(self.lines(), [])

    @windows_only('drive letters are Windows only')
    def test_each_variable_alone_on_c_names_itself_and_its_variable(self):
        for var, label in (('TEMP', 'TEMP'), ('TMP', 'TMP'), ('PIP_CACHE_DIR', 'pip cache'),
                           ('npm_config_cache', 'npm cache'), ('NUGET_PACKAGES', 'nuget packages'),
                           ('DOTNET_CLI_HOME', 'dotnet CLI home'),
                           ('NUGET_HTTP_CACHE_PATH', 'nuget http cache'), ('GRADLE_USER_HOME', 'gradle home'),
                           ('UV_CACHE_DIR', 'uv cache')):
            with self.subTest(var=var):
                out = self.lines(**{var: 'C:\\x'})
                self.assertEqual(out, ['on the C: drive: %s (C:\\x; set %s)' % (label, var)])

    @windows_only('drive letters are Windows only')
    def test_each_account_folder_on_c_names_its_transcripts(self):
        out = self.lines(folders=('D:\\a', 'C:\\b', 'C:\\c'))
        self.assertEqual(out, ['on the C: drive: agent transcripts (C:\\b\\projects; move the account folder), '
                               'agent transcripts (C:\\c\\projects; move the account folder)'])

    @windows_only('drive letters are Windows only')
    def test_defaults_apply_when_the_overrides_are_unset(self):
        out = self.lines(PIP_CACHE_DIR=None, npm_config_cache=None, NUGET_PACKAGES=None,
                         NUGET_HTTP_CACHE_PATH=None, GRADLE_USER_HOME=None, UV_CACHE_DIR=None,
                         LOCALAPPDATA='C:\\L', USERPROFILE='C:\\U')
        self.assertEqual(len(out), 1)
        for part in ('pip cache (C:\\L\\pip\\Cache; set PIP_CACHE_DIR)', 'npm cache (C:\\L\\npm-cache; set npm_config_cache)',
                     'nuget packages (C:\\U\\.nuget\\packages; set NUGET_PACKAGES)',
                     'nuget http cache (C:\\L\\NuGet\\v3-cache; set NUGET_HTTP_CACHE_PATH)',
                     'gradle home (C:\\U\\.gradle; set GRADLE_USER_HOME)', 'uv cache (C:\\L\\uv\\cache; set UV_CACHE_DIR)'):
            self.assertIn(part, out[0])
        self.assertNotIn('TEMP', out[0])

    def test_an_override_on_d_beats_a_c_default(self):
        self.assertEqual(self.lines(LOCALAPPDATA='C:\\L', USERPROFILE='C:\\U'), [])

    @windows_only('drive letters are Windows only')
    def test_unset_bases_relative_paths_and_name_case(self):
        self.assertEqual(mc.cdrive(environ={'TEMP': 'D:\\t'}, folders=[]), [])
        self.assertEqual(mc.cdrive(environ={'TEMP': 'tmp'}, folders=[]), [])
        self.assertEqual(mc.cdrive(environ={'temp': 'c:/work/Temp'}, folders=[]),
                         ['on the C: drive: TEMP (c:/work/Temp; set TEMP)'])

    @windows_only('drive letters are Windows only')
    def test_an_account_folder_is_resolved_through_links(self):
        asked = []

        def realpath(p):
            asked.append(p)
            return 'Z:\\claude' if p == 'C:\\U\\.claude' else 'C:\\real'
        out = mc.cdrive(environ=dict(D_ENV), realpath=realpath, folders=['C:\\U\\.claude', 'D:\\linked'])
        self.assertEqual(out, ['on the C: drive: agent transcripts (C:\\real\\projects; move the account folder)'])
        self.assertEqual(asked, ['C:\\U\\.claude', 'D:\\linked'])

    def test_the_machine_scope_environment_is_not_read(self):
        with mock.patch('kitlib.config.user.user_env', return_value='C:\\WINDOWS\\TEMP') as user_env, \
                mock.patch.dict('os.environ', {}, clear=True):
            self.assertEqual(mc.cdrive(realpath=SAME, folders=[]), [])
        user_env.assert_not_called()


class ConsoleTasksTest(unittest.TestCase):
    """The check's wiring; the judging itself is tests/hubjobs/test_consoletasks.py."""

    def test_a_flagged_task_is_a_line_and_a_failed_read_the_jobs_line(self):
        from kitlib.hubjobs import _consoletasks as ct
        flagged = [{'path': r'\kit-daily-full',
                    'actions': [{'exe': r'C:\Py\python.exe', 'args': '"%s"' % os.path.join(ct.KIT, 'tools', 'x.py')}]}]
        with mock.patch('kitlib.platform.NAME', 'windows'):
            lines = mc.console_tasks(read=lambda: flagged)
            self.assertEqual(len(lines), 1, lines)
            self.assertIn(r'scheduled task \kit-daily-full starts python.exe, a console program', lines[0])

            def boom():
                raise RuntimeError('schtasks /Query /XML timed out after 4 s')
            with mock.patch.object(taskread, 'read_tasks', boom):
                self.assertEqual(mc.run_checks([('console_tasks', mc.console_tasks)]),
                                 ['could not check console_tasks: RuntimeError: schtasks /Query /XML '
                                  'timed out after 4 s'])


class FakeUser32:
    def __init__(self, value, ok=1):
        self.value, self.ok, self.calls = value, ok, []

    def SystemParametersInfoW(self, action, param, ptr, ini):
        self.calls.append((action, param, ini))
        if self.ok:
            ptr._obj.value = self.value
        return self.ok


class ForegroundLockTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch('kitlib.platform.NAME', 'windows')
        p.start()
        self.addCleanup(p.stop)

    def test_zero_gives_no_line(self):
        self.assertEqual(mc.foreground_lock(read=lambda: 0), [])

    def test_armed_gives_one_line(self):
        out = mc.foreground_lock(read=lambda: 2147483647)
        self.assertEqual(len(out), 1)
        for s in ('2147483647', 'docs/windows-token-leak.md', 'fix.ps1', 'fix.log'):
            self.assertIn(s, out[0])

    def test_read_with_a_fake_dll(self):
        fake = FakeUser32(7)
        self.assertEqual(mc.read_foreground_lock(fake), 7)
        self.assertEqual(fake.calls, [(0x2000, 0, 0)])    # a GET, nothing written

    @windows_only('the real kernel32')
    def test_a_failed_read_raises_oserror(self):
        with self.assertRaises(OSError):
            mc.read_foreground_lock(FakeUser32(0, ok=0))

    def test_linux_gives_no_line_and_no_error(self):
        # Linux has no ctypes.WinDLL: a check that reached the read would fail with the
        # PlatformUnsupported dll.windll raises.
        with mock.patch('kitlib.platform.NAME', 'linux'), mock.patch.object(dll, '_WINDLL', None):
            self.assertEqual(mc.foreground_lock(), [])


class KitCurrencyTest(unittest.TestCase):
    """kit_currency on scratch repositories with a bare remote; it fetches and merges nothing."""

    def setUp(self):
        self.repo = gitfixture.TempRepo(bare_remote=True)
        self.addCleanup(self.repo.cleanup)
        self.data = os.path.join(self.repo.base, 'data')      # the data worktree: the kit is its main checkout
        self.repo.git('worktree', 'add', '-q', self.data, '-b', 'pmdata')
        self.settings = {'path': self.data, 'branch': 'pmdata', 'remote': 'private'}
        self.calls = []
        real = gitcmd.run

        def run(args, cwd, **kw):
            self.calls.append(gitcmd.subcommand(args))
            return real(args, cwd, **kw)
        p = mock.patch.object(gitcmd, 'run', run)
        p.start()
        self.addCleanup(p.stop)

    def remote_ahead(self, fetched=True):
        """Commit on a side worktree and push it to the remote's main; the commit. `fetched`:
        refs/remotes/origin/main has it (else it is put back where it was)."""
        side = os.path.join(self.repo.base, 'side-%d' % len(os.listdir(self.repo.base)))
        self.repo.git('worktree', 'add', '-q', side, '-b', os.path.basename(side), 'main')
        self.repo.write('remote.txt', 'r\n', root=side)
        sha = self.repo.commit('remote work', 'remote.txt', cwd=side)
        self.repo.git('push', '-q', 'origin', '%s:main' % os.path.basename(side), cwd=side)
        self.repo.git('update-ref', 'refs/remotes/origin/main', sha if fetched else self.repo.initial)
        return sha

    def config(self):
        with open(os.path.join(self.repo.common_dir(), 'config'), encoding='utf-8') as f:
            return f.read()

    def check(self):
        before, main = self.config(), self.repo.git('rev-parse', 'refs/heads/main')
        out = mc.kit_currency(settings=self.settings)
        self.assertEqual(self.config(), before, '.git/config changed')
        self.assertEqual(self.repo.git('rev-parse', 'refs/heads/main'), main, 'main moved')
        self.assertFalse({'fetch', 'merge', 'pull'} & set(self.calls), self.calls)
        return out

    def assertLine(self, out, text):
        self.assertEqual(len(out), 1, out)
        self.assertIn(text, out[0])

    def test_no_pm_data_gives_nothing(self):
        self.assertEqual(mc.kit_currency(settings=None), [])

    def test_current_gives_nothing_and_a_remote_commit_not_fetched_is_not_seen(self):
        self.assertEqual(self.check(), [])
        self.remote_ahead(fetched=False)
        self.assertEqual(self.check(), [])

    def test_behind_is_a_line(self):
        self.remote_ahead()
        self.assertLine(self.check(), 'kit main is behind origin/main')

    def test_diverged_is_a_line(self):
        self.remote_ahead()
        self.repo.write('local.txt', 'l\n')
        self.repo.commit('local work', 'local.txt')
        self.assertLine(self.check(), 'kit main has diverged from origin/main')

    def test_dirty_off_main_and_mid_merge_are_lines(self):
        self.repo.write('README.md', 'changed\n')
        self.assertLine(self.check(), 'has uncommitted changes')
        self.repo.git('checkout', '-q', '--', 'README.md')
        self.repo.git('checkout', '-q', '-b', 'side')
        self.assertLine(self.check(), 'is on side, not main')
        self.repo.git('checkout', '-q', 'main')
        with open(os.path.join(self.repo.common_dir(), 'MERGE_HEAD'), 'w') as f:
            f.write(self.repo.initial + '\n')
        self.assertLine(self.check(), 'a merge is in progress')

    def test_cherry_pick_revert_rebase_are_lines(self):
        gd = self.repo.common_dir()
        for name, text, is_dir in (('CHERRY_PICK_HEAD', 'cherry-pick', False),
                                   ('REVERT_HEAD', 'revert', False),
                                   ('rebase-merge', 'rebase', True),
                                   ('rebase-apply', 'rebase', True)):
            path = os.path.join(gd, name)
            if is_dir:
                os.mkdir(path)
            else:
                with open(path, 'w') as f:
                    f.write(self.repo.initial + '\n')
            with self.subTest(name):
                self.assertLine(self.check(), text)
            if is_dir:
                os.rmdir(path)
            else:
                os.remove(path)

    def test_a_held_landing_lock_skips_the_check(self):
        self.remote_ahead()
        self.repo.write('README.md', 'mid-landing\n')
        landing.LandingLock(self.repo.root).take(['kit/x'])
        self.assertEqual(self.check(), [])          # a landing in progress is never called dirty

    def test_an_unreadable_landing_lock_is_a_could_not_check_line(self):
        with open(os.path.join(self.repo.common_dir(), landing.LOCK_NAME), 'w') as f:
            f.write('not json')
        self.assertLine(self.check(), 'could not check kit_currency: the landing lock cannot be read')


if __name__ == '__main__':
    unittest.main()
