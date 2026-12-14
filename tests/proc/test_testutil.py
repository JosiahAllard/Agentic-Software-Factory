"""Tests for tests/testutil.py: the SHIELDED probe tells a shielded child from an unshielded one,
unprivileged and run_restricted act with no privilege to pass a DACL, ancestor_reach is measured
once per process, and dead_process keeps its ended pid unused."""
import gc
import os
import subprocess
import sys
import unittest

from tests import testutil
from tests.platforms import windows_only

if os.name == 'nt':
    from kitlib.platform.windows import shield, win32


@windows_only('the shield is Windows-only')
class TheProbe(unittest.TestCase):

    def run_probe(self, shielded):
        p = subprocess.Popen([sys.executable, '-c', testutil.SHIELDED + 'print(shielded())'],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             creationflags=win32.CREATE_SUSPENDED)
        try:
            if shielded:
                shield.release(shield.shield(p))
            self.assertEqual(win32.resume(p), 0)
            out, err = p.communicate(timeout=60)
        finally:
            if p.poll() is None:
                p.kill()            # our own handle
                p.wait()
        return out.strip(), err

    def test_a_shielded_child_says_true(self):
        out, err = self.run_probe(True)
        self.assertEqual(out, 'True', err)

    def test_an_unshielded_child_says_false(self):
        if testutil.ancestor_reach():
            self.skipTest("an older kit's gate shields every new process of this one")
        out, err = self.run_probe(False)
        self.assertEqual(out, 'False', err)


def privileges(thread=False, enabled=True):
    """How many privileges a token holds (enabled ones only, or all): the calling thread's own
    (impersonation) token, or the process's. Windows only. A run_restricted child imports it."""
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    a = ctypes.WinDLL('advapi32', use_last_error=True)
    k.GetCurrentThread.restype = k.GetCurrentProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = (w.HANDLE,)
    a.OpenThreadToken.argtypes = (w.HANDLE, w.DWORD, w.BOOL, ctypes.POINTER(w.HANDLE))
    a.OpenProcessToken.argtypes = (w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
    a.GetTokenInformation.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD,
                                      ctypes.POINTER(w.DWORD))
    token = w.HANDLE()
    if thread:
        opened = a.OpenThreadToken(k.GetCurrentThread(), 0x8, True, ctypes.byref(token))
    else:
        opened = a.OpenProcessToken(k.GetCurrentProcess(), 0x8, ctypes.byref(token))
    if not opened:
        raise OSError('opening the token failed: error %d' % ctypes.get_last_error())
    try:
        size = w.DWORD()
        a.GetTokenInformation(token, 3, None, 0, ctypes.byref(size))        # TokenPrivileges
        buf = ctypes.create_string_buffer(size.value)
        if not a.GetTokenInformation(token, 3, buf, size.value, ctypes.byref(size)):
            raise OSError('GetTokenInformation failed: error %d' % ctypes.get_last_error())
    finally:
        k.CloseHandle(token)
    count = ctypes.cast(buf, ctypes.POINTER(w.DWORD))[0]
    # TOKEN_PRIVILEGES: a 4-byte count, then LUID_AND_ATTRIBUTES (8-byte LUID, 4-byte attributes)
    attributes = [ctypes.cast(ctypes.addressof(buf) + 4 + i * 12 + 8, ctypes.POINTER(w.DWORD))[0]
                  for i in range(count)]
    return sum(1 for value in attributes if value & 0x2 or not enabled)     # SE_PRIVILEGE_ENABLED


@windows_only('tokens and privileges are Windows-only')
class WithoutPrivileges(unittest.TestCase):

    def test_unprivileged_runs_with_none_enabled(self):
        self.assertGreaterEqual(privileges(), 1)                           # SeChangeNotify at least
        self.assertEqual(testutil.unprivileged(lambda: privileges(thread=True)), 0)

    def test_an_error_in_the_call_reaches_the_caller(self):
        def call():
            raise ValueError('from the thread')
        with self.assertRaisesRegex(ValueError, 'from the thread'):
            testutil.unprivileged(call)

    def test_a_restricted_child_holds_one_privilege(self):
        # DISABLE_MAX_PRIVILEGE keeps only SeChangeNotify, enabled; this process holds more.
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        code = ('import sys; sys.path.insert(0, %r); from tests.proc.test_testutil import '
                'privileges; sys.exit(privileges(enabled=False))' % root)
        held = testutil.run_restricted(subprocess.list2cmdline([sys.executable, '-c', code]), 60)
        self.assertEqual(held, 1)
        self.assertGreater(privileges(enabled=False), 1)

    def test_a_child_past_its_timeout_is_ended_through_its_handle(self):
        import ctypes
        import tempfile
        import threading
        import time
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
        k.CloseHandle.argtypes = (ctypes.c_void_p,)
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        pidfile = os.path.join(folder, 'child.pid')
        code = ('import os, time\nwith open(%r, "w") as fh:\n    fh.write(str(os.getpid()))\n'
                'time.sleep(120)' % pidfile)
        errors = []

        def run():
            try:
                testutil.run_restricted(subprocess.list2cmdline([sys.executable, '-c', code]), 10)
            except OSError as error:
                errors.append(error)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        end, pid = time.monotonic() + 10, ''
        while not pid and time.monotonic() < end:           # the whole pid, once it is written
            time.sleep(0.05)
            if os.path.exists(pidfile):
                with open(pidfile) as fh:
                    pid = fh.read()
        self.assertTrue(pid, 'the child never wrote its pid')
        pid = int(pid)
        h = k.OpenProcess(0x00100000, False, pid)           # SYNCHRONIZE: pins the pid from here
        self.assertTrue(h, 'the child is not running')
        self.addCleanup(k.CloseHandle, h)
        self.assertTrue(thread.is_alive(), 'run_restricted returned before its timeout')
        thread.join(60)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(errors), 1, errors)
        self.assertIn('did not end within 10s', str(errors[0]))
        self.assertEqual(k.WaitForSingleObject(h, 0), 0, 'the child outlived the timeout')


@windows_only('pid reuse is checked on Windows')
class TheDeadProcess(unittest.TestCase):

    def test_its_pid_stays_an_exited_process_while_the_popen_is_kept(self):
        # A helper that kept only `.pid` dropped the Popen's handle, and the
        # pid was free for a new process. While the Popen is kept the pid opens to the exited
        # process object, which no new process can share.
        p = testutil.dead_process()
        self.assertIsNotNone(p.returncode)
        gc.collect()
        self.assertTrue(testutil.exited_object(p.pid))


class TheReach(unittest.TestCase):

    def test_it_is_measured_once(self):
        first = testutil.ancestor_reach()
        self.assertGreaterEqual(first, 0.0)
        self.assertEqual(testutil._REACH, [first])
        self.assertEqual(testutil.ancestor_reach(), first)


if __name__ == '__main__':
    unittest.main()
