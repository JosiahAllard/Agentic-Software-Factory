"""The Windows registry and the environment broadcast, for the callers that read or write the user
and machine environment (docs/modules/base-design.md "Contract").

  REG_SZ, REG_EXPAND_SZ         winreg's value types (1, 2)
  read_value(hive, key, name, wow64=False)
                                (value, kind) of one value; hive is 'HKLM' or 'HKCU' (ValueError
                                for any other); FileNotFoundError when it is absent; wow64 reads
                                the 64-bit view
  last_write(hive, key)         when the key was last written: winreg.QueryInfoKey's raw count of 100 ns
                                ticks since 1601 (FileNotFoundError when it is absent)
  write_value(hive, key, name, kind, value, wow64=False)
                                set one value, creating the key when it is absent
  expand(value)                 the string with its %VAR% references expanded
  broadcast_environment_change()
                                tell running programs the user environment changed
                                (WM_SETTINGCHANGE); False when that timed out

winreg and ctypes are imported inside each function, so the module imports on any platform; off
Windows each function raises PlatformUnsupported (an OSError).
"""
from kitlib import platform

REG_SZ, REG_EXPAND_SZ = 1, 2

_HIVES = {'HKLM': 'HKEY_LOCAL_MACHINE', 'HKCU': 'HKEY_CURRENT_USER'}


def _winreg():
    try:
        import winreg
    except ImportError:
        raise platform.PlatformUnsupported('the registry cannot be read on this platform (%s)'
                                           % platform.NAME) from None
    return winreg


def _hive(winreg, hive):
    if hive not in _HIVES:
        raise ValueError('unknown registry hive %r (HKLM or HKCU)' % (hive,))
    return getattr(winreg, _HIVES[hive])


def read_value(hive, key, name, wow64=False):
    winreg = _winreg()
    access = winreg.KEY_READ | (winreg.KEY_WOW64_64KEY if wow64 else 0)
    with winreg.OpenKey(_hive(winreg, hive), key, 0, access) as k:
        return winreg.QueryValueEx(k, name)


def last_write(hive, key):
    winreg = _winreg()
    with winreg.OpenKey(_hive(winreg, hive), key, 0, winreg.KEY_READ) as k:
        return winreg.QueryInfoKey(k)[2]


def write_value(hive, key, name, kind, value, wow64=False):
    winreg = _winreg()
    access = winreg.KEY_WRITE | (winreg.KEY_WOW64_64KEY if wow64 else 0)
    with winreg.CreateKeyEx(_hive(winreg, hive), key, 0, access) as k:
        winreg.SetValueEx(k, name, 0, kind, value)


def expand(value):
    return _winreg().ExpandEnvironmentStrings(value)


def broadcast_environment_change():
    import ctypes
    from kitlib.platform import dll
    result = ctypes.c_ulong(0)
    user32 = dll.windll('user32')
    # HWND_BROADCAST, WM_SETTINGCHANGE, "Environment", SMTO_ABORTIFHUNG, 5 s
    return bool(user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, 'Environment', 0x0002, 5000,
                                           ctypes.byref(result)))
