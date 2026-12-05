"""The file lock on Windows (kitlib.platform.api "Files"): an exclusive LockFileEx on one byte at
the offset `at` through a descriptor's handle. The offset goes in an OVERLAPPED, so the file
position never moves (the gate's stdout keeps writing where it was). A byte-range lock excludes
every other handle, in this process too, and ends with its handle or its process."""
import ctypes
import errno

from . import win32

LOCKFILE_FAIL_IMMEDIATELY = 0x1
LOCKFILE_EXCLUSIVE_LOCK = 0x2
ERROR_LOCK_VIOLATION = 33


def _handle(fd):
    import msvcrt
    return msvcrt.get_osfhandle(fd)


def _at(at):
    ov = win32.OVERLAPPED()
    ov.Offset, ov.OffsetHigh = at & 0xFFFFFFFF, at >> 32
    return ov


def lock_fd(fd, at):
    """The lock on byte `at` through fd: BlockingIOError when another handle holds it, OSError
    for any other failure."""
    if win32.K32.LockFileEx(_handle(fd), LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0,
                            1, 0, ctypes.byref(_at(at))):
        return
    err = ctypes.get_last_error()
    if err == ERROR_LOCK_VIOLATION:
        raise BlockingIOError(errno.EAGAIN, 'the lock is held by another handle')
    raise ctypes.WinError(err)


def unlock_fd(fd, at):
    if not win32.K32.UnlockFileEx(_handle(fd), 0, 1, 0, ctypes.byref(_at(at))):
        raise ctypes.WinError(ctypes.get_last_error())


def fd_path(fd):
    """The path of the file fd is open on, or None when Windows does not give one."""
    try:
        handle = _handle(fd)
    except OSError:
        return None
    buf = ctypes.create_unicode_buffer(1024)
    n = win32.K32.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
    if not n or n >= len(buf):
        return None
    p = buf.value
    if p.startswith('\\\\?\\UNC\\'):
        return '\\\\' + p[8:]
    return p[4:] if p.startswith('\\\\?\\') else p
