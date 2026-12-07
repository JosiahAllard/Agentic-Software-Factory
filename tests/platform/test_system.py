"""The contract's system area (kitlib.platform.api "System"): is_admin and uptime_minutes, each
backend's own half (docs/modules/base-design.md "Contract")."""
import os
import shutil
import tempfile
import types
import unittest
from unittest import mock

from kitlib import platform
from kitlib.platform import dll
from kitlib.platform.linux import system as linux_system
from kitlib.platform.windows import paths as windows_paths
from kitlib.platform.windows import system as windows_system
from tests.platforms import windows_only


class LinuxSystem(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='uptime-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_root_is_admin(self):
        with mock.patch.object(os, 'geteuid', create=True, return_value=0):
            self.assertTrue(linux_system.is_admin())
        with mock.patch.object(os, 'geteuid', create=True, return_value=1000):
            self.assertFalse(linux_system.is_admin())

    def test_the_uptime_is_proc_uptime_in_minutes(self):
        path = os.path.join(self.root, 'uptime')
        with open(path, 'w', encoding='ascii') as f:
            f.write('600.50 1200.00\n')
        with mock.patch.object(linux_system, 'UPTIME', path):
            self.assertAlmostEqual(linux_system.uptime_minutes(), 600.5 / 60)

    def test_an_unreadable_uptime_is_inf(self):
        with mock.patch.object(linux_system, 'UPTIME', os.path.join(self.root, 'none')):
            self.assertEqual(linux_system.uptime_minutes(), float('inf'))


class WindowsSystem(unittest.TestCase):
    """The module's DLL handles are replaced whole: a LazyDLL attribute lookup loads the DLL, which
    off Windows raises PlatformUnsupported."""
    def test_the_uptime_is_the_tick_count_in_minutes(self):
        k32 = types.SimpleNamespace(GetTickCount64=lambda: 120000)
        with mock.patch.object(windows_system, 'K32', k32):
            self.assertEqual(windows_system.uptime_minutes(), 2.0)

    def test_is_admin_asks_the_shell_and_a_failure_is_not_admin(self):
        def fails():
            raise OSError('no shell')
        with mock.patch.object(windows_system, 'SHELL32', types.SimpleNamespace(IsUserAnAdmin=lambda: 1)):
            self.assertTrue(windows_system.is_admin())
        with mock.patch.object(windows_system, 'SHELL32', types.SimpleNamespace(IsUserAnAdmin=fails)):
            self.assertFalse(windows_system.is_admin())


class WindowsProfile(unittest.TestCase):
    def test_off_windows_the_profile_lookup_is_platform_unsupported(self):
        with mock.patch.object(dll, '_WINDLL', None):
            with self.assertRaises(platform.PlatformUnsupported):
                windows_paths.profile()

    @windows_only('SHGetKnownFolderPath is Windows only')
    def test_on_windows_the_profile_is_the_users_home_folder(self):
        home = os.path.realpath(os.path.expanduser('~'))
        self.assertEqual(os.path.normcase(os.path.realpath(windows_paths.profile())),
                         os.path.normcase(home))


if __name__ == '__main__':
    unittest.main()
