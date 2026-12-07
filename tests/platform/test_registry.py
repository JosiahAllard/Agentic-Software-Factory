"""kitlib.platform.windows.registry: one read, one write, the expansion and the environment
broadcast, on a fake winreg module and a fake user32 (docs/modules/base-design.md "Contract")."""
import sys
import types
import unittest
from unittest import mock

from kitlib import platform
from kitlib.platform import dll
from kitlib.platform.windows import registry


class Key(object):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_winreg(value=None):
    """A winreg that answers QueryValueEx with `value` (an exception is raised) and records
    every open, create and set."""
    w = types.SimpleNamespace(HKEY_LOCAL_MACHINE='HKLM!', HKEY_CURRENT_USER='HKCU!',
                              KEY_READ=1, KEY_WRITE=2, KEY_WOW64_64KEY=0x100, calls=[])

    def open_key(root, path, reserved, access):
        w.calls.append(('open', root, path, access))
        return Key()

    def create_key(root, path, reserved, access):
        w.calls.append(('create', root, path, access))
        return Key()

    def query(key, name):
        if isinstance(value, BaseException):
            raise value
        return value

    w.OpenKey, w.CreateKeyEx, w.QueryValueEx = open_key, create_key, query
    w.QueryInfoKey = lambda key: (0, 1, 132_000_000_000_000_000)
    w.SetValueEx = lambda k, name, reserved, kind, data: w.calls.append(('set', name, kind, data))
    w.ExpandEnvironmentStrings = lambda v: v.replace('%X%', 'x')
    return w


class Registry(unittest.TestCase):
    def on(self, w):
        return mock.patch.dict(sys.modules, {'winreg': w})

    def test_a_read_opens_the_hive_and_key_and_returns_value_and_kind(self):
        w = fake_winreg(('data', registry.REG_SZ))
        with self.on(w):
            self.assertEqual(registry.read_value('HKCU', 'Environment', 'TEMP'),
                             ('data', registry.REG_SZ))
            registry.read_value('HKLM', 'SOFTWARE\\k', 'v', wow64=True)
        self.assertEqual(w.calls, [('open', 'HKCU!', 'Environment', 1),
                                   ('open', 'HKLM!', 'SOFTWARE\\k', 1 | 0x100)])

    def test_a_missing_value_is_a_file_not_found_error(self):
        with self.on(fake_winreg(FileNotFoundError(2, 'gone'))):
            with self.assertRaises(FileNotFoundError):
                registry.read_value('HKCU', 'Environment', 'X')

    def test_a_write_creates_the_key_and_sets_the_value(self):
        w = fake_winreg()
        with self.on(w):
            registry.write_value('HKLM', 'SOFTWARE\\k', 'v', registry.REG_SZ, 'data', wow64=True)
        self.assertEqual(w.calls, [('create', 'HKLM!', 'SOFTWARE\\k', 2 | 0x100),
                                   ('set', 'v', registry.REG_SZ, 'data')])

    def test_last_write_is_the_raw_filetime_of_the_key(self):
        w = fake_winreg()
        with self.on(w):
            self.assertEqual(registry.last_write('HKCU', 'Environment'), 132_000_000_000_000_000)
        self.assertEqual(w.calls, [('open', 'HKCU!', 'Environment', 1)])

    def test_any_other_hive_is_a_value_error(self):
        with self.on(fake_winreg(('d', 1))):
            for call in (lambda: registry.read_value('HKU', 'k', 'v'),
                         lambda: registry.last_write('HKU', 'k'),
                         lambda: registry.write_value('HKCR', 'k', 'v', 1, 'd')):
                with self.assertRaises(ValueError):
                    call()

    def test_expand_fills_the_percent_names(self):
        with self.on(fake_winreg()):
            self.assertEqual(registry.expand('%X%\\t'), 'x\\t')

    def test_without_winreg_each_call_is_platform_unsupported(self):
        with mock.patch.dict(sys.modules, {'winreg': None}):
            for call in (lambda: registry.read_value('HKCU', 'k', 'v'),
                         lambda: registry.write_value('HKCU', 'k', 'v', 1, 'd'),
                         lambda: registry.expand('x')):
                with self.assertRaises(platform.PlatformUnsupported):
                    call()

    def test_the_broadcast_sends_setting_change_and_says_whether_it_was_answered(self):
        for answer in (1, 0):
            sent = []
            user32 = types.SimpleNamespace(
                SendMessageTimeoutW=lambda *args: sent.append(args) or answer)
            with mock.patch.object(dll, 'windll', return_value=user32) as load:
                self.assertEqual(registry.broadcast_environment_change(), bool(answer))
            load.assert_called_once_with('user32')
            self.assertEqual(sent[0][:6], (0xFFFF, 0x001A, 0, 'Environment', 0x0002, 5000))


if __name__ == '__main__':
    unittest.main()
