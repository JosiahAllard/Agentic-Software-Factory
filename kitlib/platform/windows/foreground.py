"""The foreground probe: is the owner's screen taken by a full-screen app? Windows only, called
directly by kitlib.lock.screen (no contract name: there is no Linux counterpart).

  notification_state()  SHQueryUserNotificationState's QUNS value (1..7), or None when it fails
  foreground_exe()      the foreground window's exe base name, or None

QUNS_BUSY (2) is how Windows names a full-screen app in front, borderless included (measured
2026-12-15: a tkinter -fullscreen window reads 2); QUNS_RUNNING_D3D_FULL_SCREEN (3) an exclusive
Direct3D one. The window's pid and exe come from winwatch's window_pid and exe_of.
"""
import ctypes
import os
from ctypes import wintypes

from kitlib.platform.dll import LazyDLL
from kitlib.platform.windows import winwatch

QUNS_BUSY, QUNS_RUNNING_D3D_FULL_SCREEN = 2, 3
SHELL32 = LazyDLL('shell32', {'SHQueryUserNotificationState':
                              (ctypes.c_long, (ctypes.POINTER(ctypes.c_int),))})
USER32 = LazyDLL('user32', {'GetForegroundWindow': (wintypes.HWND, ())})


def notification_state():
    v = ctypes.c_int(0)
    return v.value if SHELL32.SHQueryUserNotificationState(ctypes.byref(v)) == 0 else None


def foreground_exe():
    hwnd = USER32.GetForegroundWindow()
    exe = winwatch.exe_of(winwatch.window_pid(hwnd)) if hwnd else None
    return os.path.basename(exe) if exe else None
