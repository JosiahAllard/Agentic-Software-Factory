"""Process helpers for kit tests that check the pid shield (kitlib.platform.windows.shield): a
child's own probe of its shield, made without privileges (unprivileged, can_terminate), a command
run under a token without them (run_restricted), and how long an OUTER shield keeps a new process
of this one shielded; and a job whose terminate leaves a process ending late (slow_to_end).
"""
import inspect
import os
import subprocess
import sys
import time

WINDOWS = os.name == 'nt'
# A console of its own with no window, for every process started here: none opens a window,
# whether or not this test process has a console (kitlib.proc.console is the process-wide backstop).
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

_REACH = []         # [ancestor_reach()'s answer], once measured


def unprivileged(call):
    """`call()`'s result, run on a fresh thread that impersonates this process's user with every
    privilege disabled; an exception `call` raises is raised here. OSError when the thread cannot
    drop its privileges. Windows only.

    WHY: a token that holds SeDebugPrivilege enabled (as the hosted Windows runner's processes do)
    opens any process past its DACL, so a probe of the pid shield's deny entry made with it reads
    every process as unshielded. Self-contained (its imports are inside): SHIELDED copies its
    source into a child."""
    import ctypes
    import threading
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    a = ctypes.WinDLL('advapi32', use_last_error=True)
    k.GetCurrentThread.restype = w.HANDLE
    k.CloseHandle.argtypes = (w.HANDLE,)
    a.OpenThreadToken.argtypes = (w.HANDLE, w.DWORD, w.BOOL, ctypes.POINTER(w.HANDLE))
    a.AdjustTokenPrivileges.argtypes = (w.HANDLE, w.BOOL, w.LPVOID, w.DWORD, w.LPVOID, w.LPVOID)
    out = []

    def failed(name):
        return OSError('%s failed: error %d' % (name, ctypes.get_last_error()))

    def run():
        try:
            if not a.ImpersonateSelf(2):                            # SecurityImpersonation
                raise failed('ImpersonateSelf')
            try:
                token = w.HANDLE()
                # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, opened as this process, not the thread
                if not a.OpenThreadToken(k.GetCurrentThread(), 0x28, True, ctypes.byref(token)):
                    raise failed('OpenThreadToken')
                try:
                    if not a.AdjustTokenPrivileges(token, True, None, 0, None, None):
                        raise failed('AdjustTokenPrivileges')
                finally:
                    k.CloseHandle(token)
                out.append((True, call()))
            finally:
                a.RevertToSelf()
        except BaseException as error:              # handed to the caller's thread below
            out.append((False, error))
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join()
    ok, value = out[0]
    if not ok:
        raise value
    return value


def can_terminate(pid):
    """True if `pid` opens for PROCESS_TERMINATE to this user with every privilege disabled
    (unprivileged), False on ERROR_ACCESS_DENIED (5): the pid shield's deny entry
    (kitlib.platform.windows.shield) at work. Any other failure raises OSError. It only asks; it
    kills nothing. Windows only; self-contained, as unprivileged is."""
    import ctypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.CloseHandle.argtypes = (ctypes.c_void_p,)

    def probe():
        h = k.OpenProcess(0x0001, False, pid)
        if h:
            k.CloseHandle(h)
            return True
        error = ctypes.get_last_error()
        if error == 5:
            return False
        raise OSError('OpenProcess(%d) failed: error %d' % (pid, error))
    return unprivileged(probe)


# A process's own check, from inside: may it be opened for PROCESS_TERMINATE? Source text that a
# test prepends to a child's `-c` code: unprivileged and can_terminate above, and `shielded()`,
# True only on ERROR_ACCESS_DENIED (5), the pid shield (kitlib.platform.windows.shield) at work.
SHIELDED = '\n%s\n\n%s\n\n%s' % (inspect.getsource(unprivileged), inspect.getsource(can_terminate), '''
def shielded():
    import os
    return not can_terminate(os.getpid())
''')


def run_restricted(command, timeout):
    """The exit code of `command` (a command line), started with no window under a restricted
    copy of this process's token: every privilege but SeChangeNotify removed, so it holds no
    SeDebugPrivilege and cannot enable it. On a timeout (seconds) the child is ended through its
    own handle and OSError raised; any failed call raises OSError naming it. Windows only.

    WHY: the shield tests' taskkill must meet the pid shield as a caller without SeDebugPrivilege
    does; taskkill enables that privilege itself when its token holds it (the hosted Windows
    runner's does). The start goes round kitlib.proc.console's hook by design: CREATE_NO_WINDOW is
    set here, and the token is a restricted copy of this process's own, so it needs no
    SeAssignPrimaryTokenPrivilege."""
    import ctypes
    from ctypes import wintypes as w
    from kitlib.platform.windows import pipe, win32
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    a = ctypes.WinDLL('advapi32', use_last_error=True)
    a.CreateRestrictedToken.argtypes = (w.HANDLE, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID,
                                        w.DWORD, w.LPVOID, ctypes.POINTER(w.HANDLE))
    a.CreateProcessAsUserW.argtypes = (
        w.HANDLE, w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD, w.LPVOID, w.LPCWSTR,
        ctypes.POINTER(win32.STARTUPINFOW), ctypes.POINTER(win32.PROCESS_INFORMATION))
    k.GetExitCodeProcess.argtypes = (w.HANDLE, ctypes.POINTER(w.DWORD))
    K = win32.K32

    def failed(name):
        return OSError('%s failed: error %d' % (name, ctypes.get_last_error()))
    own, restricted = w.HANDLE(), w.HANDLE()
    # TOKEN_ASSIGN_PRIMARY | TOKEN_DUPLICATE | TOKEN_QUERY
    if not pipe.open_token(K.GetCurrentProcess(), 0x1 | 0x2 | 0x8, ctypes.byref(own)):
        raise failed('OpenProcessToken')
    try:
        # DISABLE_MAX_PRIVILEGE
        if not a.CreateRestrictedToken(own, 0x1, 0, None, 0, None, 0, None,
                                       ctypes.byref(restricted)):
            raise failed('CreateRestrictedToken')
        si, pi = win32.STARTUPINFOW(), win32.PROCESS_INFORMATION()
        si.cb = ctypes.sizeof(si)
        line = ctypes.create_unicode_buffer(command)
        if not a.CreateProcessAsUserW(restricted, None, line, None, None, False, CREATE_NO_WINDOW,
                                      None, None, ctypes.byref(si), ctypes.byref(pi)):
            raise failed('CreateProcessAsUserW')
        try:
            waited = K.WaitForSingleObject(pi.hProcess, int(timeout * 1000))
            if waited != 0:                                         # not WAIT_OBJECT_0
                K.TerminateProcess(pi.hProcess, 1)
                K.WaitForSingleObject(pi.hProcess, 30000)
                raise OSError('%r did not end within %ss (wait returned %#x); ended by its handle'
                              % (command, timeout, waited))
            code = w.DWORD()
            if not k.GetExitCodeProcess(pi.hProcess, ctypes.byref(code)):
                raise failed('GetExitCodeProcess')
            return code.value
        finally:
            K.CloseHandle(pi.hThread)
            K.CloseHandle(pi.hProcess)
    finally:
        if restricted:
            K.CloseHandle(restricted)
        K.CloseHandle(own)


def ancestor_reach():
    """Seconds an outer shield keeps a NEW process of this one shielded, measured once per
    process; 0.0 when nothing does (and off Windows).

    WHY: the kit shields only the processes it starts itself (kitlib.pytests' units), never a
    tree. But the older kit's gate (its pid_shield.TreeShield) shields every new process of a step
    for its grace whatever the code under test does, and these tests may run under one. A check
    that a process is UNshielded reads its DACL only after this many seconds. Measured on a
    canary child the test process starts directly: is it shielded within 1 s, and if so, for how
    long (plus 0.5 s)."""
    if _REACH:
        return _REACH[0]
    reach = 0.0
    if WINDOWS:
        canary = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        start = time.monotonic()
        try:
            while time.monotonic() - start < 1.0 and can_terminate(canary.pid):
                time.sleep(0.005)
            if not can_terminate(canary.pid):
                while not can_terminate(canary.pid) and time.monotonic() - start < 120:
                    time.sleep(0.02)
                reach = time.monotonic() - start + 0.5
        finally:
            canary.stdin.close()            # it ends at EOF; never killed by its pid
            try:
                canary.wait(timeout=30)
            except subprocess.TimeoutExpired:
                canary.kill()               # our own handle
                canary.wait()
    _REACH.append(reach)
    return reach


def dead_process():
    """A process that has ended, as its Popen: a lock holder that is surely gone.

    Keep the Popen for as long as the test uses its pid. On Windows a pid is not given to a new
    process while any handle to the old one is open, and the Popen holds one from creation until
    it is garbage-collected: returning only `.pid` drops it, and a busy machine can then reuse the
    pid, so a "gone" holder reads as alive. As a second check the pid is asked
    again (kitlib.records.landing.process_alive) and another process tried if it reads alive."""
    from kitlib.records import landing
    for _ in range(50):
        p = subprocess.Popen([sys.executable, '-c', 'pass'], creationflags=CREATE_NO_WINDOW)
        p.wait()
        if not landing.process_alive(p.pid, None):
            return p
    raise AssertionError('no ended process kept a dead pid in 50 tries')


def exited_object(pid):
    """True when `pid` opens (SYNCHRONIZE) to a process that has exited: a held, unreused pid.
    Windows only."""
    import ctypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
    k.CloseHandle.argtypes = (ctypes.c_void_p,)
    h = k.OpenProcess(0x00100000, False, pid)
    if not h:
        return False
    try:
        return k.WaitForSingleObject(h, 0) == 0                 # WAIT_OBJECT_0: it has exited
    finally:
        k.CloseHandle(h)


def slow_to_end(case, job, delay):
    """Job `job` (a real one) made to hold, too, a process that ends `delay` seconds after the job
    is terminated, as its Popen: terminating a job only starts each process's end, and one with
    much to tear down ends after the rest. As in a real job, it is no longer listed once the job is
    terminated. (It is outside the job: a real one ends with the rest.) Cleanups on `case`."""
    import threading
    slow = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                            creationflags=CREATE_NO_WINDOW)
    case.addCleanup(slow.wait)
    case.addCleanup(slow.kill)
    terminate, pids, terminated = job.terminate, job.pids, []

    def slow_terminate(code=1):
        terminated.append(code)
        timer = threading.Timer(delay, slow.kill)
        timer.start()
        case.addCleanup(timer.cancel)
        return terminate(code)
    job.terminate = slow_terminate
    job.pids = lambda: pids() + ([] if terminated or slow.poll() is not None else [slow.pid])
    return slow
