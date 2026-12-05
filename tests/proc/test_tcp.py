"""Tests for kitlib.proc.tcp: the connection table's rows parsed, both ends of a loopback
connection paired, a real connection this test opens (port 0) found with its owner, and a real
listener found with its owner."""
import os
import socket
import struct
import sys
import unittest
from unittest import mock

from kitlib.platform.linux import tcp as linux_tcp
from kitlib.proc import daemons, tcp
from tests.platform.test_linux_tcp import proc_files
from tests.platforms import windows_only


def v4_row(state, la, lp, ra, rp, pid):
    port = lambda p: struct.unpack("<H", struct.pack(">H", p))[0]   # noqa: E731
    return struct.pack("<6I", state, struct.unpack("<I", la)[0], port(lp),
                       struct.unpack("<I", ra)[0], port(rp), pid)


def v6_row(state, la, lp, ra, rp, pid):
    port = lambda p: struct.unpack("<H", struct.pack(">H", p))[0]   # noqa: E731
    return struct.pack("<16sII16sIIII", la, 0, port(lp), ra, 0, port(rp), state, pid)


LO4 = b"\x7f\0\0\x01"
LO6 = b"\0" * 15 + b"\x01"
MAPPED = b"\0" * 10 + b"\xff\xff" + LO4


class Parse(unittest.TestCase):
    def test_v4_rows_keep_the_established_ones_with_their_ports(self):
        buf = struct.pack("<I", 3) + v4_row(5, LO4, 5000, LO4, 6000, 10) \
            + v4_row(2, LO4, 5000, b"\0" * 4, 0, 10) + v4_row(5, LO4, 6000, LO4, 5000, 30)
        self.assertEqual(tcp.parse_v4(buf), [((4, LO4, 5000), (4, LO4, 6000), 10),
                                             ((4, LO4, 6000), (4, LO4, 5000), 30)])

    def test_v6_rows_and_mapped_ipv4_ends(self):
        buf = struct.pack("<I", 2) + v6_row(5, LO6, 5000, LO6, 6000, 10) \
            + v6_row(5, MAPPED, 7000, MAPPED, 8000, 11)
        self.assertEqual(tcp.parse_v6(buf), [((6, LO6, 5000), (6, LO6, 6000), 10),
                                             ((4, LO4, 7000), (4, LO4, 8000), 11)])

    def test_the_listening_rows_when_asked_for(self):
        any4 = b"\0" * 4
        buf = struct.pack("<I", 3) + v4_row(5, LO4, 5000, LO4, 6000, 10) \
            + v4_row(2, LO4, 5000, any4, 0, 10) + v4_row(2, any4, 7000, any4, 0, 12)
        self.assertEqual(tcp.parse_v4(buf, tcp.LISTEN),
                         [((4, LO4, 5000), (4, any4, 0), 10), ((4, any4, 7000), (4, any4, 0), 12)])
        six = struct.pack("<I", 2) + v6_row(2, LO6, 5000, b"\0" * 16, 0, 10) \
            + v6_row(5, LO6, 5000, LO6, 6000, 10)
        self.assertEqual(tcp.parse_v6(six, tcp.LISTEN), [((6, LO6, 5000), (6, b"\0" * 16, 0), 10)])

    def test_loopback(self):
        self.assertTrue(tcp.is_loopback((4, b"\x7f\x05\0\x01", 1)))
        self.assertTrue(tcp.is_loopback((6, LO6, 1)))
        self.assertFalse(tcp.is_loopback((4, b"\x0a\0\0\x01", 1)))
        self.assertFalse(tcp.is_loopback((6, b"\xfe\x80" + b"\0" * 13 + b"\x01", 1)))

    def test_peers_pairs_the_two_rows_of_a_connection(self):
        a, b = (4, LO4, 5000), (4, LO4, 6000)
        self.assertEqual(tcp.peers({10}, [(a, b, 10), (b, a, 30)]), [(10, 30)])
        self.assertEqual(tcp.peers({10}, [(a, b, 10)]), [(10, None)])
        far = (4, b"\x0a\0\0\x05", 443)
        self.assertEqual(tcp.peers({10}, [(a, far, 10)]), [])

    def test_a_local_interface_address_with_no_peer_row_is_this_machine(self):
        """A remote end at one of this machine's own non-loopback addresses (the local end of a
        row in the table) with no row owning it is None, never another host."""
        lan, lan2, far = b"\x0a\0\0\x02", b"\x0a\0\0\x07", b"\x0a\0\0\x05"
        a = (4, lan, 5000)
        self.assertEqual(tcp.peers({10}, [(a, (4, lan, 6000), 10)]), [(10, None)])
        seen = ((4, lan2, 7000), (4, far, 443), 70)     # lan2 is local: some row holds it
        self.assertEqual(tcp.peers({10}, [(a, (4, lan2, 6000), 10), seen]), [(10, None)])
        v6 = b"\xfe\x80" + b"\0" * 13 + b"\x02"
        self.assertEqual(tcp.peers({10}, [((6, v6, 5000), (6, v6, 6000), 10)]), [(10, None)])
        self.assertEqual(tcp.peers({10}, [(a, (4, far, 443), 10)]), [], "another host")

    def test_a_socket_two_processes_hold_pairs_the_daemon_with_each_holder(self):
        a, b = (4, LO4, 5000), (4, LO4, 6000)
        conns = [(a, b, 10), (b, a, 30), (b, a, 40)]
        self.assertEqual(tcp.peers({10}, conns), [(10, 30), (10, 40)])
        inside = {30: "in", 40: "out"}
        why = daemons.why_left(10, set(), conns, inside.get)
        self.assertIn("pid 10 serves pid 40, which is outside the run's job", why)
        self.assertIsNone(daemons.why_left(10, set(), conns, {30: "in", 40: "in"}.get))


class RealTable(unittest.TestCase):
    def test_a_connection_this_test_opens_is_found_with_its_owner(self):
        srv = socket.socket()
        self.addCleanup(srv.close)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        cli = socket.create_connection(srv.getsockname(), timeout=10)
        self.addCleanup(cli.close)
        acc, _ = srv.accept()
        self.addCleanup(acc.close)
        conns = tcp.connections()
        port = srv.getsockname()[1]
        mine = [(lo, re) for lo, re, pid in conns if pid == os.getpid()
                and port in (lo[2], re[2])]
        self.assertEqual(len(mine), 2, mine)
        ours = [c for c in conns if port in (c[0][2], c[1][2])]
        self.assertEqual(tcp.peers({os.getpid()}, ours), [(os.getpid(), os.getpid())] * 2)

    @windows_only("Linux listeners name no owner")
    def test_a_listener_this_test_opens_is_found_with_its_owner(self):
        srv = socket.socket()
        self.addCleanup(srv.close)
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        self.assertNotIn(((4, LO4, port), os.getpid()), tcp.listeners(), "not listening yet")
        srv.listen(1)
        self.assertIn(((4, LO4, port), os.getpid()), tcp.listeners())
        self.assertEqual([pid for end, pid in tcp.listeners() if end[2] == port], [os.getpid()])


@unittest.skipUnless(sys.byteorder == "little", "the rows below are /proc/net as a little-endian kernel writes it")
class ProcNet(unittest.TestCase):
    """On Linux, listeners reads kitlib.platform.linux.tcp's /proc/net tables."""

    def test_on_linux_listeners_reads_proc_net(self):
        paths = proc_files(self, "   0: 0100007F:2685 00000000:0000 0A 00000000\n")
        with mock.patch("kitlib.platform.NAME", "linux"), \
                mock.patch("kitlib.platform.linux.tcp.PROC_NET", paths):
            self.assertEqual(tcp.listeners(), [((4, LO4, 0x2685), None)])


ROWS = ("   0: 0100007F:1388 0100007F:1770 01 00000000:00000000 00:00000000 00000000  1000        0 111 1\n"
        "   1: 0100007F:1770 0100007F:1388 01 00000000:00000000 00:00000000 00000000  1000        0 222 1\n"
        "   2: 0100007F:2685 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 333 1\n"
        "   3: 0100007F:1389 0100007F:1771 06 00000000:00000000 00:00000000 00000000  1000        0 0 1\n")
ROWS6 = ("   0: 0000000000000000FFFF00000100007F:1F90 0000000000000000FFFF00000100007F:2328 01 "
         "00000000:00000000 00:00000000 00000000  1000        0 444 1\n")


@unittest.skipUnless(sys.byteorder == "little", "the rows are /proc/net as a little-endian kernel writes it")
class LinuxConnections(unittest.TestCase):
    def conns(self, owners, v6=ROWS6):
        paths = proc_files(self, ROWS, v6)
        return linux_tcp.proc_net_connections((), paths, lambda cover: owners)

    def test_established_rows_get_one_row_per_holder_and_none_when_unowned(self):
        a, b = (4, LO4, 0x1388), (4, LO4, 0x1770)
        got = self.conns({111: [10], 222: [30, 31]})
        self.assertEqual(got[:3], [(a, b, 10), (b, a, 30), (b, a, 31)])
        self.assertEqual(got[3], ((4, LO4, 0x1F90), (4, LO4, 0x2328), None), "mapped v6 is v4, unowned")
        self.assertEqual(len(got), 4, "the listener and the TIME_WAIT row are not connections")

    def test_a_missing_ipv6_table_is_skipped(self):
        self.assertEqual(len(self.conns({111: [10]}, v6=None)), 2)

    def test_the_tables_are_read_before_the_owners(self):
        seen = []
        paths = proc_files(self, ROWS)

        def owners(cover):
            seen.append(os.path.exists(paths[0]))
            os.remove(paths[0])             # a table read after this would raise
            return {}
        linux_tcp.proc_net_connections((), paths, owners)
        self.assertEqual(seen, [True])

    def test_the_cover_reaches_the_owners_reader(self):
        seen = []
        paths = proc_files(self, ROWS)
        linux_tcp.proc_net_connections({10, 11}, paths, lambda cover: seen.append(cover) or {})
        self.assertEqual(seen, [{10, 11}])

    def test_on_linux_connections_reads_proc_net(self):
        paths = proc_files(self, ROWS)
        with mock.patch("kitlib.platform.NAME", "linux"), \
                mock.patch("kitlib.platform.linux.tcp.PROC_NET", paths), \
                mock.patch("kitlib.platform.linux.tcp.socket_owners", return_value={}) as owners:
            got = tcp.connections({7})
        owners.assert_called_once_with({7})
        self.assertEqual([c[2] for c in got], [None, None])


class SocketOwners(unittest.TestCase):
    """socket_owners over fake fd dirs."""
    LINKS = {10: {"0": "socket:[111]", "1": "/dev/null", "2": "socket:[222]"},
             11: {"3": "socket:[111]"}}

    def owners(self, errors=None, cover=(), pids=(10, 11), readlink=None):
        errs = errors or {}

        def listdir(path):
            pid = int(path.split("/")[-2])
            if pid in errs:
                raise errs[pid]
            return list(self.LINKS[pid])

        def default_readlink(path):
            parts = path.split("/")
            return self.LINKS[int(parts[-3])][parts[-1]]
        return linux_tcp.socket_owners(cover, pids=pids, listdir=listdir,
                                       readlink=readlink or default_readlink)

    def test_socket_links_are_mapped_to_their_holders(self):
        self.assertEqual(self.owners(), {111: [10, 11], 222: [10]})

    def test_a_process_that_vanished_is_skipped_even_in_the_cover(self):
        self.assertEqual(self.owners({10: FileNotFoundError()}, cover={10}), {111: [11]})

    def test_a_closed_fd_is_skipped(self):
        def readlink(path):
            if path.endswith("/0"):
                raise FileNotFoundError(path)
            return self.LINKS[int(path.split("/")[-3])][path.split("/")[-1]]
        self.assertEqual(self.owners(readlink=readlink), {222: [10], 111: [11]})

    def test_an_unreadable_fd_dir_of_a_cover_pid_raises(self):
        with self.assertRaises(PermissionError):
            self.owners({10: PermissionError()}, cover={10, 11})

    def test_a_listable_fd_dir_whose_links_are_denied_raises_for_a_cover_pid_and_is_skipped_otherwise(self):
        """A non-dumpable process: its fd dir lists, each readlink is EACCES."""
        def readlink(path):
            if "/10/" in path:
                raise PermissionError(path)
            return self.LINKS[int(path.split("/")[-3])][path.split("/")[-1]]
        with self.assertRaises(PermissionError):
            self.owners(cover={10}, readlink=readlink)
        self.assertEqual(self.owners(cover={11}, readlink=readlink), {111: [11]})

    def test_a_non_cover_pid_keeps_the_fds_read_before_its_denied_one(self):
        """Pid 10's fd 0 reads, its fd 1 is denied: fd 0 stays owned, the fds after fd 1 are not read."""
        def readlink(path):
            if path.endswith("/10/fd/1"):
                raise PermissionError(path)
            return self.LINKS[int(path.split("/")[-3])][path.split("/")[-1]]
        self.assertEqual(self.owners(cover={11}, readlink=readlink), {111: [10, 11]})

    def test_an_unreadable_fd_dir_outside_the_cover_is_skipped(self):
        self.assertEqual(self.owners({10: PermissionError()}, cover={11}), {111: [11]})
        self.assertEqual(self.owners({10: PermissionError()}), {111: [11]})


if __name__ == "__main__":
    unittest.main()
