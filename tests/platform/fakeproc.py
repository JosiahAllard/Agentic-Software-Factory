"""A fake process table for ancestry walks (kitlib.platform.windows.process ancestors_of, ancestry,
and kitlib.lock.store.caller): the Windows calls a walk makes are patched to answer from it, so a
chain no live machine can be made to show on demand (a shell that has exited but is still held
open, a reused parent pid) is one table.

Each process is FakeProc(ctime, parent, exited, listed, opens=True): `parent` is the parent pid
its handle records; `listed` is the exe name the listing gives it, or None when the listing no
longer names it; `opens` False is a process this user cannot open (another user's or the
system's). The listing's parent of a listed process is its recorded one, and the system's
process listing (process.system_processes) gives it its ctime. A pid not in the table cannot be
opened.

Console output, for the readers of a console tool's pipe: bytes_run, a subprocess.run whose child
writes given bytes, decoded as subprocess decodes them; code_pages, the code pages
kitlib.platform.windows.console reads, fixed, so a test reads the same on every machine."""
import collections
import contextlib
import subprocess
import types
from unittest import mock

from kitlib.platform.windows import process, win32
from kitlib.proc import process as face

FakeProc = collections.namedtuple('FakeProc', 'ctime parent exited listed opens', defaults=(True,))


class _K32:
    def __init__(self, table):
        self.table = table

    def WaitForSingleObject(self, h, _ms):
        return win32.WAIT_OBJECT_0 if self.table[h].exited else process.WAIT_TIMEOUT

    def CloseHandle(self, _h):
        return 1


def listing(table):
    """[(pid, ppid, exe)] as a snapshot of the table lists it."""
    return [(pid, p.parent, p.listed) for pid, p in table.items() if p.listed]


@contextlib.contextmanager
def patched(table, me):
    """The process calls answer from table while it is entered, and this process (pid `me`) has
    creation time table[me].ctime: in the Windows backend, whose own calls look its names up
    there, and in the face (kitlib.proc.process), for the names it has."""
    def opens(pid):
        return int(pid) in table and table[int(pid)].opens

    fakes = {
        'snapshot': lambda: listing(table),
        'system_processes': lambda: [(pid, p.ctime, p.listed)
                                     for pid, p in table.items() if p.listed],
        'own_ctime': lambda: table[me].ctime,
        'open_process': lambda pid, access=None: int(pid) if opens(pid) else None,
        'handle_ctime': lambda h: table[h].ctime,
        'parent_pid': lambda h: table[h].parent,
        'proc_ctime': lambda pid: table[int(pid)].ctime if opens(pid) else None,
        'K32': _K32(table),
    }
    with contextlib.ExitStack() as stack:
        for name, fake in fakes.items():
            stack.enter_context(mock.patch.object(process, name, fake))
            if hasattr(face, name):
                stack.enter_context(mock.patch.object(face, name, fake))
        yield


LOCALE_CODEC = 'cp1252'     # bytes_run's codec for text=True alone: the locale's, fixed


def _decoded(raw, kw):
    """`raw` as subprocess gives it back for the call's keywords: bytes with no text asked for;
    with encoding= and errors= when given; else (text=True alone) by LOCALE_CODEC, strictly,
    and None on a bad byte, as subprocess's reader thread dies and leaves the stream unread."""
    if kw.get('encoding') is None and not (kw.get('text') or kw.get('universal_newlines')):
        return raw
    try:
        text = raw.decode(kw.get('encoding') or LOCALE_CODEC, kw.get('errors') or 'strict')
    except UnicodeDecodeError:
        return None
    return text.replace('\r\n', '\n')


def bytes_run(stdout=b'', stderr=b'', code=0, calls=None):
    """A stand-in for subprocess.run whose child writes `stdout` and `stderr` (bytes) and exits
    `code`, decoded as _decoded says. `calls`, a list, gets each call's (argv, keywords)."""
    def run(argv, **kw):
        if calls is not None:
            calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, code, _decoded(stdout, kw), _decoded(stderr, kw))
    return run


@contextlib.contextmanager
def code_pages(oem, console):
    """kitlib.platform.windows.console reads the OEM code page `oem` and this process's console
    output code page `console`; `console` None: this process has no console."""
    from kitlib.platform.windows import console as wincon
    k32 = types.SimpleNamespace(GetOEMCP=lambda: oem, GetConsoleOutputCP=lambda: console or 0)
    with mock.patch.object(wincon, '_k32', lambda: k32), \
            mock.patch.object(wincon, 'has_console', lambda: console is not None), \
            mock.patch('kitlib.platform.NAME', 'windows'):
        yield
