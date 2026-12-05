"""Linux's TCP sockets, read from /proc/net/tcp and tcp6 (the listeners and connections of the
proc face's tcp module, on Linux). Those tables name no owner, so each listener's pid is None;
a connection's owners are the processes holding its socket inode, read from /proc/<pid>/fd.

An end is (family, address bytes, port), as the proc face names it: an IPv4-mapped IPv6
address (::ffff:a.b.c.d) is named as the IPv4 end it is.
"""
import os
import struct

from . import process

_MAPPED = b"\0" * 10 + b"\xff\xff"
PROC_NET = ("/proc/net/tcp", "/proc/net/tcp6")   # Linux: the IPv4 table, then the IPv6 one
_PROC_LISTEN = "0A"                     # TCP_LISTEN in a /proc/net row's st column
_PROC_ESTAB = "01"                      # TCP_ESTABLISHED


def _proc_end(text, family):
    """The end a /proc/net row names as `address:port` in hex: the address in 32-bit words, each
    in the kernel's own byte order, the port a plain hex number."""
    addr, port = text.rsplit(":", 1)
    raw = b"".join(struct.pack("=I", int(addr[i:i + 8], 16)) for i in range(0, len(addr), 8))
    if family == 6 and raw[:12] == _MAPPED:
        return (4, raw[12:], int(port, 16))
    return (family, raw, int(port, 16))


def _rows(paths=None):
    """[(family, state, local, remote, inode)] of every row of Linux's /proc/net tables (paths: the
    IPv4 table, then the IPv6 one; default PROC_NET). A missing IPv6 table is a kernel with no IPv6,
    and is skipped; an IPv4 table that cannot be read raises OSError."""
    out = []
    for family, path in zip((4, 6), paths or PROC_NET):
        try:
            with open(path, encoding="ascii") as f:
                lines = f.read().splitlines()[1:]
        except OSError:
            if family == 4:
                raise
            continue
        for line in lines:
            cols = line.split()
            if len(cols) > 3:
                out.append((family, cols[3], _proc_end(cols[1], family), _proc_end(cols[2], family),
                            int(cols[9]) if len(cols) > 9 else 0))
    return out


def proc_net_listeners(paths=None):
    """[(local, None)] of every listening row of Linux's /proc/net tables (_rows). They name no
    owner."""
    return [(local, None) for _f, state, local, _r, _i in _rows(paths) if state == _PROC_LISTEN]


def socket_owners(cover=(), pids=None, listdir=os.listdir, readlink=os.readlink):
    """{inode: [pids]} of every socket held in a /proc/<pid>/fd (a "socket:[N]" link). A process
    that ends meanwhile is skipped. One whose fd dir or links cannot be read (EACCES: a
    non-dumpable process, as the user's own systemd, sshd-session and anything holding
    capabilities are; its dir may list while each link is denied) is skipped from there on,
    unless its pid is in `cover` (a set): then the OSError is raised, since the caller judges that
    process and a socket of it unowned would pass for none. A socket a cover pid shares with an
    unreadable process outside `cover` is not seen held by that process."""
    owners = {}
    for pid in (process._pids() if pids is None else pids):
        base = "%s/%d/fd" % (process.PROC, pid)
        try:
            names = listdir(base)
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            if pid in cover:
                raise
            continue
        for name in names:
            try:
                target = readlink("%s/%s" % (base, name))
            except (FileNotFoundError, ProcessLookupError):     # the fd closed, or the process ended
                continue
            except PermissionError:
                if pid in cover:
                    raise
                break
            if target.startswith("socket:[") and target.endswith("]"):
                owners.setdefault(int(target[8:-1]), []).append(pid)
    return owners


def proc_net_connections(cover=(), paths=None, owners=None):
    """[(local, remote, pid)] of every established row of Linux's /proc/net tables, one row for each
    process holding the socket (a socket passed to a child has more than one); pid None when no
    process read names it (a socket opened after the table was read, an unreadable process's).
    The tables are read first, then `owners(cover)` (socket_owners), so a socket the tables show is
    never missed for being opened later. Raises OSError when a table or the fds of a pid in
    `cover` cannot be read."""
    rows = [r for r in _rows(paths) if r[1] == _PROC_ESTAB]
    held = (owners or socket_owners)(cover)
    out = []
    for _f, _s, local, remote, inode in rows:
        for pid in held.get(inode) or [None]:
            out.append((local, remote, pid))
    return out
