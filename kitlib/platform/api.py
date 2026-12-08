"""The seam's contract (docs/modules/base-design.md "Contract"): each primitive's name, signature
and meaning, and no OS code. Every backend provides every name: kitlib.platform.windows as its
own process, cpu, filelock and system modules' functions, kitlib.platform.linux by its own code in
kitlib/platform/linux/. A process is named by (pid, ctime), ctime its
creation time in the backend's own units, so a reused pid is never taken for the process.

Process
  alive(pid, ctime)                 False only when that process is surely gone
  proc_ctime(pid)                   the creation time of pid, or None
  own_ctime()                       this process's creation time
  ancestry(pid, ctime, parents=None, limit=64, through_exited=False)
                                    ([(pid, ctime)] of its ancestors, whether the last has exited)
  descendants(pid, ctime, snap=None)
                                    [(pid, ctime)] of every live process under it
  command_line(pid, ctime=None)     its command line, or None
  private_bytes(pid)                its private memory in bytes (Windows: PrivateUsage, the commit
                                    charge; Linux: RssAnon plus VmSwap), or None; no ctime: the
                                    caller matches the process by its listing row
  kill_tree(pid, ctime, code=1, snap=None)
                                    end it and every live process under it, each verified by
                                    its ctime; {pid: result}
  process_rows(timeout, run)        every process as dicts (Name, CommandLine, ExecutablePath,
                                    ProcessId, ParentProcessId, Created); `run` is the caller's
                                    subprocess.run for a backend that starts a child (the
                                    platform layer imports no kit module), `timeout` its limit
                                    (TimeoutExpired); RuntimeError when the child fails

Hardware
  threads()                         every active logical processor's global id, ascending
  all_mask()                        the mask of threads()
  l3_domains()                      [global mask] of each L3 cache domain; [] when not known
  memory_mb()                       {total_mb, free_mb} of physical memory now, or None

Affinity
  affinity_of(pid, ctime)           the process's affinity mask, or None
  set_affinity(pid, ctime, mask)    pin the process to `mask`

Files
  lock_fd(fd, at)                   an exclusive lock through the descriptor fd, never waiting:
                                    BlockingIOError when another holds it, OSError for any other
                                    failure. On Windows it covers the one byte at offset `at` (each
                                    caller keeps its own, so kits of two versions still exclude each
                                    other); on Linux it is a flock on the whole file and `at` is
                                    unused. It never moves the file position.
                                    Lifetime: the lock lasts while the descriptor's open file does.
                                    On Linux that is the open file description, which a duplicated
                                    or inherited copy shares; on Windows the handle in this process.
                                    Closing it, or the holder's death, drops it. A lock that must
                                    end with its process is taken on a descriptor opened
                                    non-inheritable (O_NOINHERIT, O_CLOEXEC).
  unlock_fd(fd, at)                 drop it
  fd_path(fd)                       the path of the file fd is open on, or None

System
  is_admin()                        True when this process runs elevated (Windows: IsUserAnAdmin;
                                    Linux: effective uid 0); False when that cannot be told
  uptime_minutes()                  minutes since boot; inf when that cannot be read
"""

PROCESS = ('alive', 'proc_ctime', 'own_ctime', 'ancestry', 'descendants', 'command_line',
           'kill_tree', 'process_rows', 'private_bytes')
HARDWARE = ('threads', 'all_mask', 'l3_domains', 'memory_mb')
AFFINITY = ('affinity_of', 'set_affinity')
FILES = ('lock_fd', 'unlock_fd', 'fd_path')
SYSTEM = ('is_admin', 'uptime_minutes')

# Each area's names and the number of the slice that built it on Linux (system: 8, the next free
# number; Linux built it with Windows, so no stub names it).
AREAS = {'process': (PROCESS, 4), 'hardware': (HARDWARE, 6), 'affinity': (AFFINITY, 5),
         'files': (FILES, 7), 'system': (SYSTEM, 8)}
NAMES = PROCESS + HARDWARE + AFFINITY + FILES + SYSTEM
