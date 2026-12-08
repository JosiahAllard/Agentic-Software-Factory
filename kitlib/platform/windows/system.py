"""The machine facts of the contract's system area on Windows (kitlib.platform.api "System"):
whether this process is elevated, and the minutes since boot."""
from kitlib.platform.dll import LazyDLL
from .win32 import K32

SHELL32 = LazyDLL('shell32')


def is_admin():
    try:
        return bool(SHELL32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def uptime_minutes():
    return K32.GetTickCount64() / 60000.0
