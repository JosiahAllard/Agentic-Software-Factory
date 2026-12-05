"""The Win32 bindings kitlib.platform.windows and kitlib.lock share: one kernel32, ntdll and
advapi32 instance each, with every prototype set once (two modules setting different argtypes on
one function was a hazard of the four copies this replaces: machine_lock, winproc, pid_shield,
pytests).
Windows only, standard library only. Each DLL is a kitlib.platform.dll.LazyDLL: it loads, and
each function gets its prototype below, when that function is first used, so this module imports
on any platform (docs/modules/base-design.md "Contract") and a call off Windows raises
PlatformUnsupported.
"""
import ctypes
import functools
import sys
from ctypes import wintypes

from kitlib.platform.dll import LazyDLL

H, DW, BOOL = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL


class FILETIME(ctypes.Structure):
    """wintypes.FILETIME's layout and field names, plus value(): the 64-bit count."""
    _fields_ = [("dwLowDateTime", DW), ("dwHighDateTime", DW)]

    def value(self):
        return (self.dwHighDateTime << 32) | self.dwLowDateTime


PROCESS_TERMINATE = 0x0001
PROCESS_SET_INFORMATION = 0x0200            # SetProcessAffinityMask
PROCESS_SET_LIMITED_INFORMATION = 0x2000    # SetProcessDefaultCpuSets
QUERY_LIMITED = PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
MUTEX_MODIFY_STATE = 0x0001
# Priority classes (GetPriorityClass, SetPriorityClass)
IDLE_PRIORITY_CLASS, BELOW_NORMAL_PRIORITY_CLASS = 0x40, 0x4000
NORMAL_PRIORITY_CLASS = 0x20
CREATE_SUSPENDED = 0x4
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x10
DETACHED_PROCESS = 0x8
TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
WAIT_OBJECT_0, WAIT_ABANDONED_0, WAIT_TIMEOUT, INFINITE = 0, 0x80, 0x102, 0xFFFFFFFF
ERROR_ACCESS_DENIED, ERROR_INVALID_PARAMETER = 5, 87
ERROR_INSUFFICIENT_BUFFER, ERROR_ALREADY_EXISTS, ERROR_MORE_DATA = 122, 183, 234
SC_MANAGER_CONNECT, SERVICE_QUERY_STATUS = 0x0001, 0x0004
ERROR_SERVICE_DOES_NOT_EXIST = 1060

# Job objects
JOB_KILL_ON_CLOSE = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JOB_AFFINITY = JOB_OBJECT_LIMIT_AFFINITY = 0x10
JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x0800      # never set by the kit (Git-Bash breaks away: job.py)
JOB_ACCOUNTING_INFO = 1                     # JobObjectBasicAccountingInformation
JOB_PID_LIST = JobObjectBasicProcessIdList = 3
JOB_EXT_LIMITS = JobObjectExtendedLimitInformation = 9
JOB_GROUP_INFO_EX = 14                      # JobObjectGroupInformationEx: GROUP_AFFINITY[]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", DW), ("cntUsage", DW), ("th32ProcessID", DW),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", DW), ("cntThreads", DW),
                ("th32ParentProcessID", DW), ("pcPriClassBase", wintypes.LONG), ("dwFlags", DW),
                ("szExeFile", wintypes.WCHAR * 260)]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", DW), ("PageFaultCount", DW)] + [
        (n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize",
                                       "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                                       "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                                       "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


class BASIC_LIMITS(ctypes.Structure):
    """JOBOBJECT_BASIC_LIMIT_INFORMATION"""
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", DW),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", DW),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", DW), ("SchedulingClass", DW)]


class EXT_LIMITS(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION"""
    _fields_ = [("Basic", BASIC_LIMITS), ("IoInfo", ctypes.c_ulonglong * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class JOB_ACCOUNTING(ctypes.Structure):
    """JOBOBJECT_BASIC_ACCOUNTING_INFORMATION (times in 100 ns units)."""
    _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                ("ThisPeriodTotalUserTime", ctypes.c_longlong),
                ("ThisPeriodTotalKernelTime", ctypes.c_longlong), ("TotalPageFaultCount", DW),
                ("TotalProcesses", DW), ("ActiveProcesses", DW), ("TotalTerminatedProcesses", DW)]


class GROUP_AFFINITY(ctypes.Structure):
    _fields_ = [("Mask", ctypes.c_size_t), ("Group", wintypes.WORD),
                ("Reserved", wintypes.WORD * 3)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", DW), ("dwMemoryLoad", DW)] + [
        (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                          "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                          "ullAvailExtendedVirtual")]


class TRUSTEE_W(ctypes.Structure):
    _fields_ = [("pMultipleTrustee", ctypes.c_void_p), ("MultipleTrusteeOperation", ctypes.c_int),
                ("TrusteeForm", ctypes.c_int), ("TrusteeType", ctypes.c_int),
                ("ptstrName", ctypes.c_void_p)]


class EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [("grfAccessPermissions", DW), ("grfAccessMode", ctypes.c_int),
                ("grfInheritance", DW), ("Trustee", TRUSTEE_W)]


class OVERLAPPED(ctypes.Structure):
    """The byte offset of LockFileEx and UnlockFileEx (filelock); no event, never asynchronous."""
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                ("Offset", DW), ("OffsetHigh", DW), ("hEvent", H)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", DW), ("lpSecurityDescriptor", wintypes.LPVOID),
                ("bInheritHandle", BOOL)]


def pid_list(n):
    """JOBOBJECT_BASIC_PROCESS_ID_LIST with room for n ids."""
    return type("PID_LIST_%d" % n, (ctypes.Structure,), {
        "_fields_": [("assigned", DW), ("listed", DW), ("ids", ctypes.c_size_t * n)]})()


# CreateProcessW with a job list (create_process): the child is born inside the jobs (Windows 10
# 1709+), so no instant of it is outside them, not even suspended.
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
PROC_THREAD_ATTRIBUTE_JOB_LIST = 0x0002000D
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CSTR_EQUAL = 2                              # CompareStringOrdinal: 1 less, 2 equal, 3 greater


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", DW), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR)] + [(n, DW) for n in (
                    "dwX", "dwY", "dwXSize", "dwYSize", "dwXCountChars", "dwYCountChars",
                    "dwFillAttribute", "dwFlags")] + [
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", H), ("hStdOutput", H),
                ("hStdError", H)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", H), ("hThread", H), ("dwProcessId", DW), ("dwThreadId", DW)]


K32_PROTOTYPES = {_n: (_r, _a) for _n, _r, _a in (
        ("CreateMutexW", H, (wintypes.LPVOID, BOOL, wintypes.LPCWSTR)),
        ("OpenMutexW", H, (DW, BOOL, wintypes.LPCWSTR)),
        ("ReleaseMutex", BOOL, (H,)),
        ("CloseHandle", BOOL, (H,)),
        ("LocalFree", ctypes.c_void_p, (ctypes.c_void_p,)),
        ("CreateEventW", H, (wintypes.LPVOID, BOOL, BOOL, wintypes.LPCWSTR)),
        ("OpenEventW", H, (DW, BOOL, wintypes.LPCWSTR)),
        ("K32EnumProcesses", BOOL, (ctypes.POINTER(DW), DW, ctypes.POINTER(DW))),
        ("WaitForSingleObject", DW, (H, DW)),
        ("OpenProcess", H, (DW, BOOL, DW)), ("GetCurrentProcess", H, ()),
        ("GetPriorityClass", DW, (H,)), ("SetPriorityClass", BOOL, (H, DW)),
        ("GetProcessTimes", BOOL, (H,) + (ctypes.POINTER(FILETIME),) * 4),
        ("GetProcessAffinityMask", BOOL, (H, ctypes.POINTER(ctypes.c_size_t),
                                          ctypes.POINTER(ctypes.c_size_t))),
        ("CreateJobObjectW", H, (wintypes.LPVOID, wintypes.LPCWSTR)),
        ("SetInformationJobObject", BOOL, (H, ctypes.c_int, wintypes.LPVOID, DW)),
        ("QueryInformationJobObject", BOOL, (H, ctypes.c_int, wintypes.LPVOID, DW,
                                             ctypes.POINTER(DW))),
        ("AssignProcessToJobObject", BOOL, (H, H)),
        ("IsProcessInJob", BOOL, (H, H, ctypes.POINTER(BOOL))),
        ("TerminateJobObject", BOOL, (H, wintypes.UINT)),
        ("TerminateProcess", BOOL, (H, wintypes.UINT)),
        ("CreateToolhelp32Snapshot", H, (DW, DW)),
        ("Process32FirstW", BOOL, (H, ctypes.POINTER(PROCESSENTRY32W))),
        ("Process32NextW", BOOL, (H, ctypes.POINTER(PROCESSENTRY32W))),
        ("GetLogicalProcessorInformationEx", BOOL, (ctypes.c_int, wintypes.LPVOID,
                                                    ctypes.POINTER(DW))),
        ("GlobalMemoryStatusEx", BOOL, (wintypes.LPVOID,)),
        ("GetConsoleProcessList", DW, (ctypes.POINTER(DW), DW)),
        ("K32GetProcessMemoryInfo", BOOL, (H, wintypes.LPVOID, DW)),
        ("GetSystemCpuSetInformation", BOOL, (wintypes.LPVOID, wintypes.ULONG,
                                              ctypes.POINTER(wintypes.ULONG), H, wintypes.ULONG)),
        ("SetProcessAffinityMask", BOOL, (H, ctypes.c_size_t)),
        ("SetProcessDefaultCpuSets", BOOL, (H, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG)),
        ("CreateProcessW", BOOL, (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID,
                                  wintypes.LPVOID, BOOL, DW, wintypes.LPVOID, wintypes.LPCWSTR,
                                  ctypes.POINTER(STARTUPINFOEXW),
                                  ctypes.POINTER(PROCESS_INFORMATION))),
        ("InitializeProcThreadAttributeList", BOOL, (wintypes.LPVOID, DW, DW,
                                                     ctypes.POINTER(ctypes.c_size_t))),
        ("UpdateProcThreadAttribute", BOOL, (wintypes.LPVOID, DW, ctypes.c_size_t,
                                             wintypes.LPVOID, ctypes.c_size_t, wintypes.LPVOID,
                                             wintypes.LPVOID)),
        ("DeleteProcThreadAttributeList", None, (wintypes.LPVOID,)),
        ("CompareStringOrdinal", ctypes.c_int, (wintypes.LPCWSTR, ctypes.c_int, wintypes.LPCWSTR,
                                                ctypes.c_int, BOOL)),
        ("LockFileEx", BOOL, (H, DW, DW, DW, DW, ctypes.POINTER(OVERLAPPED))),
        ("UnlockFileEx", BOOL, (H, DW, DW, DW, ctypes.POINTER(OVERLAPPED))),
        ("GetFinalPathNameByHandleW", DW, (H, wintypes.LPWSTR, DW, DW)),
        ("GetTickCount64", ctypes.c_ulonglong, ()))}
K32 = LazyDLL("kernel32", K32_PROTOTYPES, use_last_error=True)

NTDLL = LazyDLL("ntdll", {
    "NtResumeProcess": (ctypes.c_long, (H,)),
    "NtQueryInformationProcess": (ctypes.c_long, (H, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG,
                                                  ctypes.POINTER(wintypes.ULONG)))})
PROCESS_COMMAND_LINE_INFORMATION = 60       # Windows 8.1+: a UNICODE_STRING and its text
PROCESS_BASIC_INFORMATION_CLASS = 0         # PROCESS_BASIC_INFORMATION (below)

# The TCP connection table with each row's owning pid (kitlib.platform.windows.tcp)
IPHLP = LazyDLL("iphlpapi", {                # GetExtendedTcpTable returns its error code
    "GetExtendedTcpTable": (DW, (wintypes.LPVOID, ctypes.POINTER(DW), BOOL, wintypes.ULONG,
                                 ctypes.c_int, wintypes.ULONG))})
AF_INET, AF_INET6 = 2, 23
TCP_TABLE_OWNER_PID_ALL = 5
MIB_TCP_STATE_ESTAB = 5


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT),
                ("Buffer", ctypes.c_void_p)]


class PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                ("UniqueProcessId", ctypes.c_size_t),
                ("InheritedFromUniqueProcessId", ctypes.c_size_t)]


ADV = LazyDLL("advapi32", {
    "ConvertStringSecurityDescriptorToSecurityDescriptorW": (BOOL, (
        wintypes.LPCWSTR, DW, ctypes.POINTER(wintypes.LPVOID), wintypes.LPVOID)),
    "OpenSCManagerW": (H, (wintypes.LPCWSTR, wintypes.LPCWSTR, DW)),
    "OpenServiceW": (H, (H, wintypes.LPCWSTR, DW)),
    "CloseServiceHandle": (BOOL, (H,)),
    "GetSecurityInfo": (DW, (
        H, ctypes.c_int, DW, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))),
    "SetSecurityInfo": (DW, (
        H, ctypes.c_int, DW, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)),
    "CreateWellKnownSid": (BOOL, (ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(DW))),
    "SetEntriesInAclW": (DW, (
        wintypes.ULONG, ctypes.POINTER(EXPLICIT_ACCESS_W), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p)))}, use_last_error=True)


def last_error():
    return ctypes.get_last_error()


def close(h):
    if h:
        K32.CloseHandle(h)


def resume(handle):
    """NtResumeProcess on a process handle (an int, or a Popen); 0 on success, else the NTSTATUS.
    Popen closes the thread handle of a CREATE_SUSPENDED child, so the process is resumed."""
    h = getattr(handle, "_handle", handle)
    return NTDLL.NtResumeProcess(int(h))


def _env_block(env):
    """_winapi.CreateProcess's environment block for the mapping `env`: names sorted ignoring
    case (CompareStringOrdinal, as _winapi sorts), of names equal but for case the last one given
    kept, a name with '=' past its first character or a NUL anywhere a ValueError."""
    pairs = []
    for name, value in env.items():
        name, value = str(name), str(value)
        if "=" in name[1:]:
            raise ValueError("illegal environment variable name")
        if "\0" in name or "\0" in value:
            raise ValueError("embedded null character")
        pairs.append((name, value))

    def order(a, b):
        return K32.CompareStringOrdinal(a[0], -1, b[0], -1, True) - CSTR_EQUAL   # NUL-ended
    pairs.sort(key=functools.cmp_to_key(order))         # stable: equal names keep their order
    kept = []
    for pair in pairs:
        if kept and order(kept[-1], pair) == 0:
            kept[-1] = pair
        else:
            kept.append(pair)
    text = "".join("%s=%s\0" % pair for pair in kept) + "\0"
    return ctypes.create_unicode_buffer(text)     # sized in UTF-16 units, one NUL more


def _handles(values):
    return (H * len(values))(*[int(v) for v in values])


def create_process(app, cmd, proc_attrs, thread_attrs, inherit, flags, env, cwd, startup, jobs):
    """_winapi.CreateProcess (its arguments, its return (process handle, thread handle, pid,
    tid), its audit event and its OSError) with the child born in the job handles `jobs`. Of
    `startup` (a subprocess.STARTUPINFO) it reads what _winapi reads: dwFlags, wShowWindow, the
    std handles and lpAttributeList's "handle_list" (an empty one is not set, as _winapi does).
    proc_attrs and thread_attrs are ignored, as _winapi ignores them."""
    sys.audit("_winapi.CreateProcess", app, cmd, cwd)
    attrs = dict(getattr(startup, "lpAttributeList", None) or {})
    lists = [(PROC_THREAD_ATTRIBUTE_JOB_LIST, _handles(jobs))]
    if attrs.get("handle_list"):
        lists.append((PROC_THREAD_ATTRIBUTE_HANDLE_LIST, _handles(attrs["handle_list"])))
    block = _env_block(env) if env is not None else None
    sx = STARTUPINFOEXW()
    sx.StartupInfo.cb = ctypes.sizeof(sx)
    sx.StartupInfo.dwFlags = startup.dwFlags
    sx.StartupInfo.wShowWindow = startup.wShowWindow
    sx.StartupInfo.hStdInput = int(startup.hStdInput or 0) or None
    sx.StartupInfo.hStdOutput = int(startup.hStdOutput or 0) or None
    sx.StartupInfo.hStdError = int(startup.hStdError or 0) or None
    size = ctypes.c_size_t()
    K32.InitializeProcThreadAttributeList(None, len(lists), 0, ctypes.byref(size))
    buf = ctypes.create_string_buffer(size.value)
    if not K32.InitializeProcThreadAttributeList(buf, len(lists), 0, ctypes.byref(size)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        for attribute, values in lists:
            if not K32.UpdateProcThreadAttribute(buf, 0, attribute, values, ctypes.sizeof(values),
                                                 None, None):
                raise ctypes.WinError(ctypes.get_last_error())
        sx.lpAttributeList = ctypes.addressof(buf)
        line = ctypes.create_unicode_buffer(cmd) if cmd is not None else None
        flags |= EXTENDED_STARTUPINFO_PRESENT
        if block is not None:
            flags |= CREATE_UNICODE_ENVIRONMENT
        info = PROCESS_INFORMATION()
        if not K32.CreateProcessW(app, line, None, None, bool(inherit), flags, block, cwd,
                                  ctypes.byref(sx), ctypes.byref(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.hProcess, info.hThread, info.dwProcessId, info.dwThreadId
    finally:
        K32.DeleteProcThreadAttributeList(buf)
