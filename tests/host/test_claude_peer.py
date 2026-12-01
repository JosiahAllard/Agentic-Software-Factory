"""Claude Code's hub push delivery (hosts.claude.adapter.peer): the packet, who a recipient is,
the key check, and one real write to a pipe this test owns (docs/hub-push.md "Push
notifications"). No live session is ever touched: every registry, key and pipe here is the
test's own."""
import hashlib
import json
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid

from tests.platforms import posix_only, windows_only

from hosts.claude.adapter import peer
from hosts.claude.adapter.host import ClaudeAdapter
from kitlib.hubjobs import fill_watch
from kitlib.hubsite import push
from kitlib.launcher import pipes
from kitlib.launcher import settings as S
# kitlib.proc.process binds its backend at its first import, and HubPush's default ctime imports
# it: imported here, on the real platform, before on_windows or on_linux pins kitlib.platform.NAME.
from kitlib.proc import process  # noqa: F401

TOKEN = 'k' * 32


def on_windows(test):
    """Run `test` as on Windows: its records name pipes, which on Linux are no peer address."""
    p = mock.patch('kitlib.platform.NAME', 'windows')
    p.start()
    test.addCleanup(p.stop)


def pipe_name(n):
    return r'\\.\pipe\LOCAL\cc-msg-test-%d' % n


class Machine(object):
    """A temp home: the default config folder's registry, one account's, a launcher state
    folder; a fake process table (pid -> creation time)."""

    def __init__(self, test):
        self.root = tempfile.mkdtemp(prefix='kit-peer-')
        test.addCleanup(shutil.rmtree, self.root, True)
        self.reg = os.path.join(self.root, '.claude', pipes.REGISTRY)
        self.acct = os.path.join(self.root, 'acct1')
        self.state = os.path.join(self.root, 'state')
        for d in (self.reg, os.path.join(self.acct, pipes.REGISTRY), self.state):
            os.makedirs(d)
        self.settings = S.Settings({'state_dir': self.state, 'accounts': {'1': [self.acct]}}, self.root)
        self.procs, self.writes = {}, []

    def ctime(self, pid):
        return self.procs.get(pid)

    def writer(self, result=push.WRITTEN):
        def write(pipe, pid, creation, packet):
            self.writes.append((pipe, pid, creation, packet))
            return result
        return write

    def session(self, pid, name, sid=None, live=True, folder=None, key=True, start=None,
                pipe=None, key_start=None, ctime=None):
        """A registry record (and its key file) of pid; live: the fake process table has pid at
        ctime (default: start itself, as Windows' FILETIME procStart is)."""
        start = 7000 + pid if start is None else start
        rec = {'pid': pid, 'procStart': str(start), 'sessionId': sid or 'sid-%d' % pid,
               'startedAt': 1000 * pid, 'peerProtocol': 1, 'entrypoint': 'cli',
               'messagingSocketPath': pipe or pipe_name(pid), 'name': name}
        folder = folder or self.reg
        self.put(folder, '%d.json' % pid, rec)
        if key:
            self.put(folder, os.path.basename(peer.key_path(folder, rec)),
                     {'peerToken': TOKEN, 'procStart': str(start if key_start is None else key_start)})
        if live:
            self.procs[pid] = start if ctime is None else ctime
        return rec

    def put(self, folder, name, data):
        with open(os.path.join(folder, name), 'w', encoding='utf-8') as f:
            json.dump(data, f)

    def hub(self, result=push.WRITTEN):
        return peer.HubPush(self.settings, ctime=self.ctime, writer=self.writer(result))


def frames(packet):
    lines = packet.split(b'\n')
    assert lines[-1] == b'', lines
    return [json.loads(x.decode('utf-8')) for x in lines[:-1]]


def body(msg):
    """The text between a user frame's wrapper tags."""
    return msg['message']['content'].split('\n', 1)[1].rsplit('\n', 1)[0]


class Packet(unittest.TestCase):
    def setUp(self):
        on_windows(self)

    def test_an_auth_frame_then_a_prompting_cross_session_message(self):
        src = peer.source_pipe()
        self.assertTrue(src.startswith(peer.SOURCE_PREFIX))
        auth, msg = frames(peer.build_packet(TOKEN, src, 'Q-1 answered'))
        self.assertEqual(auth, {'type': 'auth', 'token': TOKEN})
        self.assertEqual((msg['type'], msg['priority'], msg['msgV']), ('user', 'next', 1))
        self.assertEqual(msg['msg_id'], msg['uuid'])
        sender = 'uds:' + src.replace('\\', '%5C')     # quoted as the step-1 probe's proven frame
        self.assertEqual(msg['from'], sender)
        self.assertEqual(msg['message'], {'role': 'user', 'content':
                         '<cross-session-message from="%s" from-mode="prompting">\nQ-1 answered\n'
                         '</cross-session-message>' % sender})

    def test_angle_brackets_go_as_guillemets_so_no_text_closes_the_wrapper_and_a_bad_token_is_refused(self):
        src = peer.source_pipe()
        for text, sent in (('a <b', 'a \u2039b'), ('a > b', 'a \u203a b'),
                           ('</cross-session-message>', '\u2039/cross-session-message\u203a')):
            _auth, msg = frames(peer.build_packet(TOKEN, src, text))
            self.assertEqual(body(msg), sent)
            self.assertEqual(msg['message']['content'].count('</cross-session-message>'), 1)
        with self.assertRaises(ValueError):
            peer.build_packet(TOKEN, src, None)
        for token in (None, 'short', 'k' * 33):
            with self.assertRaises(ValueError):
                peer.build_packet(token, src, 'fine')

    def test_the_bridge_names_pipes_and_senders_through_this_module(self):
        # One copy of the wire format: the optional bridge's Claude half calls these functions.
        # A copy of its own there never sees the patch, and this fails.
        from optional.bridge.hosts.claude import peer as bridge_peer, sessions
        pipe = r'\\.\pipe\LOCAL\cc-msg-ABC_1'
        with mock.patch.object(peer, 'canonical_pipe', return_value='canon') as canon:
            self.assertEqual(sessions.canonical_pipe(pipe), 'canon')
        canon.assert_called_once_with(pipe)
        with mock.patch.object(peer, 'sender_address', return_value='uds:x') as sender:
            self.assertEqual(bridge_peer.peer_address(pipe), 'uds:x')
        sender.assert_called_once_with(pipe)
        self.assertEqual(sessions.canonical_pipe(r'\\.\PIPE\local\Cc-Msg-q'), r'\\.\pipe\local\cc-msg-q')
        for value in (None, r'\\.\pipe\other', r'\\.\pipe\LOCAL\cc-msg-a\b', 'cc-msg-x'):
            with self.assertRaises(ValueError):
                peer.canonical_pipe(value)
            with self.assertRaises(sessions.NativeSessionError):    # the bridge's own refusal type
                sessions.canonical_pipe(value)

    def test_the_repr_names_no_token(self):
        m = Machine(self)
        self.assertEqual(repr(m.hub()), '<HubPush>')

    def test_the_adapter_offers_the_delivery(self):
        m = Machine(self)
        got = ClaudeAdapter().push(m.settings)
        self.assertIsInstance(got, peer.HubPush)
        self.assertIs(got.settings, m.settings)


class Resolve(unittest.TestCase):
    def setUp(self):
        on_windows(self)
        self.m = Machine(self)

    def test_a_launcher_key_is_its_sessions_json_name(self):
        self.m.put(self.m.state, 'sessions.json', {'kit': {'name': 'demo-coordinator-a1'}})
        self.m.session(11, 'demo-coordinator-a1', folder=os.path.join(self.m.acct, pipes.REGISTRY))
        t = self.m.hub().resolve('kit')
        self.assertEqual((t.record['pid'], t.name, t.ambiguous), (11, 'demo-coordinator-a1', False))
        self.assertEqual(self.m.hub().resolve('demo-coordinator-a1').record['pid'], 11)
        self.assertIsNone(self.m.hub().resolve('nobody'))

    def test_a_stopped_sessions_record_is_never_a_target(self):
        self.m.session(12, 'x-a1', live=False)
        self.m.session(13, 'y-a1')
        self.m.procs[13] = 1                       # the pid now runs another process
        self.assertIsNone(self.m.hub().resolve('x-a1'))
        self.assertIsNone(self.m.hub().resolve('y-a1'))

    def test_a_record_without_the_peer_protocol_or_a_peer_pipe_is_skipped(self):
        rec = self.m.session(14, 'x-a1')
        self.m.put(self.m.reg, '14.json', dict(rec, peerProtocol=2))
        self.m.session(15, 'y-a1', pipe=r'\\.\pipe\LOCAL\other-15', key=False)
        self.assertIsNone(self.m.hub().resolve('x-a1'))
        self.assertIsNone(self.m.hub().resolve('y-a1'))

    def test_the_pm_is_coordinators_json_session_id_then_its_names(self):
        self.m.session(21, 'Project Manager', sid='pm-sid-old')
        self.m.session(22, 'renamed', sid='pm-sid')
        hub = self.m.hub()
        self.assertEqual(hub.resolve(push.PM_KEY).record['pid'], 21, 'no coordinators.json: the name')
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'pm-sid'})
        self.assertEqual(hub.resolve(push.PM_KEY).record['pid'], 22)
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': '<the PM session id>'})
        self.assertEqual(hub.resolve(push.PM_KEY).record['pid'], 21, 'the placeholder is unset')
        self.assertTrue(hub.is_pm(push.PM_KEY))
        self.assertTrue(hub.is_pm('pm-session'))
        self.assertFalse(hub.is_pm('kit'))

    def test_coordinators_json_pm_name_is_a_pm_sender_but_never_a_fallback_target(self):
        self.m.session(23, 'pm-session', sid='pm-sid-old')         # stood down by pm-relaunch, still running
        self.m.session(24, 'pm-b', sid='pm-sid-fork')
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'pm-sid-fork', 'pm_name': 'pm-b'})
        hub = self.m.hub()
        self.assertTrue(hub.is_pm('pm-b'))
        self.assertEqual(hub.resolve(push.PM_KEY).record['pid'], 24, 'a healthy fork: by its session id')
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'pm-sid-gone', 'pm_name': 'pm-b'})
        self.assertEqual(hub.resolve(push.PM_KEY).record['pid'], 23, 'a stale pm_name is no target')
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'pm-sid-gone', 'pm_name': '<name>'})
        self.assertFalse(hub.is_pm('<name>'))

    def test_a_desktop_pm_named_in_another_case_gets_written(self):
        # a desktop-app PM the owner named by hand, with coordinators.json's session id stale
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'gone-sid'})
        self.m.session(31, 'Project manager', sid='desk-sid')
        hub = self.m.hub()
        self.assertEqual(hub.deliver(push.PM_KEY, 'hi'), push.Sent(push.WRITTEN, 'Project Manager', 'desk-sid', False))
        self.assertTrue(hub.is_pm('Project manager'))
        self.m.session(32, 'pm-session', sid='rc-sid')
        self.assertEqual(hub.resolve(push.PM_KEY).record['pid'], 31, 'Project Manager is tried before pm-session')
        del self.m.procs[31], self.m.procs[32]
        self.m.session(33, 'Project Manager x', sid='other-sid')
        self.assertIsNone(hub.resolve(push.PM_KEY), 'the same name, not a name holding it')

    def demo_entry(self):
        self.m.put(self.m.state, 'sessions.json', {'demo': {
            'repo': 'demo', 'agent': True, 'stem': 'demo-coord', 'account': 3,
            'name': 'demo-coord-a3'}})

    def test_a_successor_sessions_json_never_recorded_is_found_by_its_stem(self):
        # sessions.json still names -a3, the live one is -a2
        self.demo_entry()
        self.m.session(51, 'demo-coord-a2')
        t = self.m.hub().resolve('demo')
        self.assertIsNotNone(t, 'the live -a2 is the demo coordinator')
        self.assertEqual((t.record['pid'], t.name, t.ambiguous), (51, 'demo-coord-a2', False))

    def test_the_recorded_name_comes_first_and_another_stem_never_matches(self):
        self.demo_entry()
        self.m.session(52, 'demo-coord-docs-a2')     # another stem that starts the same
        self.m.session(53, 'demo-coordx-a2')
        self.m.session(54, 'other-coordinator-a3')
        self.assertIsNone(self.m.hub().resolve('demo'))
        self.m.session(55, 'demo-coord-a1-r2', start=9900)
        self.m.session(56, 'demo-coord-a3', start=100)
        self.assertEqual(self.m.hub().resolve('demo').record['pid'], 56, 'the exact name first')

    def test_two_live_sessions_of_the_stem_take_the_newest_flagged(self):
        self.demo_entry()
        self.m.session(57, 'demo-coord-a1', start=8000)
        self.m.session(58, 'demo-coord-a2', start=9000)
        t = self.m.hub().resolve('demo')
        self.assertIsNotNone(t)
        self.assertEqual((t.record['pid'], t.name, t.ambiguous), (58, 'demo-coord-a2', True))

    def test_two_live_sessions_of_one_name_take_pipes_json_else_the_newest_flagged(self):
        self.m.session(31, 'x-a1', start=9000)
        self.m.session(32, 'x-a1', start=8000)
        t = self.m.hub().resolve('x-a1')
        self.assertEqual((t.record['pid'], t.ambiguous), (31, True))
        self.m.put(self.m.state, pipes.PIPES, {'x-a1': {'pid': 32, 'proc_start': '8000'}})
        t = self.m.hub().resolve('x-a1')
        self.assertEqual((t.record['pid'], t.ambiguous), (32, False))
        self.m.put(self.m.state, pipes.PIPES, {'x-a1': {'pid': 32, 'proc_start': '1'}})   # stale hint
        self.assertEqual(self.m.hub().resolve('x-a1').ambiguous, True)


class Deliver(unittest.TestCase):
    def setUp(self):
        on_windows(self)
        self.m = Machine(self)

    def test_no_live_session_is_no_session_and_nothing_is_written(self):
        self.m.put(self.m.state, 'sessions.json', {'kit': {'name': 'demo-coordinator-a1'}})
        self.assertEqual(self.m.hub().deliver('kit', 'hello'),
                         push.Sent(push.NO_SESSION, 'demo-coordinator-a1', None, False))
        self.assertEqual(self.m.hub().deliver(push.PM_KEY, 'hello'), push.Sent(push.NO_SESSION, None, None, False))
        self.assertEqual(self.m.writes, [])

    def test_a_live_session_gets_the_packet_with_its_token_at_its_pipe(self):
        self.m.session(41, 'x-a1')
        sent = self.m.hub().deliver('x-a1', 'Q-7 answered')
        self.assertEqual(sent, push.Sent(push.WRITTEN, 'x-a1', 'sid-41', False))
        (pipe, pid, creation, packet), = self.m.writes
        self.assertEqual((pipe, pid, creation), (pipe_name(41), 41, 7041))
        auth, msg = frames(packet)
        self.assertEqual(auth['token'], TOKEN)
        self.assertIn('\nQ-7 answered\n', msg['message']['content'])
        self.assertNotIn(TOKEN, repr(sent))

    def test_a_successor_under_a_stale_sessions_json_name_gets_the_packet(self):
        self.m.put(self.m.state, 'sessions.json', {'demo': {
            'repo': 'demo', 'agent': True, 'stem': 'demo-coord', 'account': 3,
            'name': 'demo-coord-a3'}})
        self.m.session(46, 'demo-coord-a2')
        sent = self.m.hub().deliver('demo', 'EX-7 answered')
        self.assertEqual(sent, push.Sent(push.WRITTEN, 'demo-coord-a2', 'sid-46', False))
        (pipe, pid, _creation, _packet), = self.m.writes
        self.assertEqual((pipe, pid), (pipe_name(46), 46))

    def test_the_writers_state_is_passed_on(self):
        self.m.session(42, 'x-a1')
        self.assertEqual(self.m.hub(push.UNCERTAIN).deliver('x-a1', 'hi').state, push.UNCERTAIN)

    def test_a_missing_key_is_not_written(self):
        self.m.session(43, 'x-a1', key=False)
        self.assertEqual(self.m.hub().deliver('x-a1', 'hi').state, push.NOT_WRITTEN)
        self.assertEqual(self.m.writes, [])

    def test_a_key_of_another_process_is_not_written(self):
        self.m.session(44, 'x-a1', key_start=1)
        self.assertEqual(self.m.hub().deliver('x-a1', 'hi').state, push.NOT_WRITTEN)
        self.assertEqual(self.m.writes, [])

    def test_every_job_push_and_a_stand_down_nudge_reach_the_pm_named_by_its_session_id_alone(self):
        # 2026-11-14: each of these held < or > and was refused, never written; coordinators.json
        # had no pm_name
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'pm-sid'})
        self.m.session(45, 'renamed', sid='pm-sid')
        texts = dict(push.JOB_EACH, nudge=fill_watch.nudge_text('kit', 2, ['T-1'], 'queued 3>=3'))
        hub = self.m.hub()
        for word, text in sorted(texts.items()):
            self.assertEqual(hub.deliver(push.PM_KEY, text), push.Sent(push.WRITTEN, 'renamed', 'pm-sid', False),
                             word)
            _auth, msg = frames(self.m.writes[-1][3])
            sent = body(msg)
            self.assertFalse(set('<>') & set(sent), word)
            self.assertEqual(sent.replace('\u2039', '<').replace('\u203a', '>'), text, word)
        self.assertEqual(len(self.m.writes), len(texts))

    def test_a_hung_write_ends_before_the_hubs_close_stops_waiting(self):
        # write_once's worst case: the pump's limit, then the reap and both pump joins; 2 s more
        # for the helper's start and the session lookup. Hub.close joins the worker STOP_S.
        worst = peer.WRITE_TIMEOUT_S + peer.REAP_S + 2 * peer.JOIN_S + 2
        self.assertLess(worst, push.STOP_S)


@windows_only('a named pipe and the kill-on-close helper are Windows features')
class RealPipe(unittest.TestCase):
    """write_once through the hidden helper to a pipe this process serves."""

    def setUp(self):
        from kitlib.platform.windows.pipe import PrivateListener
        from kitlib.proc.process import own_ctime
        self.pipe = r'\\.\pipe\LOCAL\cc-msg-test-' + uuid.uuid4().hex
        self.listener = PrivateListener(self.pipe)
        self.addCleanup(self.listener.close)
        self.creation = int(own_ctime())
        self.received, self.errors = [], []

    def listen(self):
        from tests.bridge import pipes as wire

        def receive():
            try:
                self.listener.accept(timeout=5)
                got, closed = wire.frames_until_close(self.listener, 5)
                self.received.extend(got)
                self.assertTrue(closed)
            except Exception as error:
                self.errors.append(type(error).__name__)
        t = threading.Thread(target=receive)
        t.start()
        return t

    def test_one_write_reaches_the_pipe_as_two_frames(self):
        t = self.listen()
        packet = peer.build_packet(TOKEN, peer.source_pipe(), 'T-3 done')
        self.assertEqual(peer.write_once(self.pipe, os.getpid(), self.creation, packet), push.WRITTEN)
        t.join(10)
        self.assertEqual(self.errors, [])
        self.assertEqual([f['type'] for f in self.received], ['auth', 'user'])
        self.assertIn('\nT-3 done\n', self.received[1]['message']['content'])

    def test_a_pipe_served_by_another_creation_time_is_not_written(self):
        packet = peer.build_packet(TOKEN, peer.source_pipe(), 'T-3 done')
        self.assertEqual(peer.write_once(self.pipe, os.getpid(), self.creation + 1, packet), push.NOT_WRITTEN)

    def test_a_bad_target_is_not_written_without_a_helper(self):
        self.assertEqual(peer.write_once('not a pipe', os.getpid(), self.creation, b'x'), push.NOT_WRITTEN)
        self.assertEqual(peer.write_once(self.pipe, os.getpid(), self.creation, b''), push.NOT_WRITTEN)


BOOT = 0x5eed << 64 | 0x1d             # a 128-bit boot id, as kitlib.platform.linux.process.boot gives it
BTIME = 1793903389 - 3600               # the boot's epoch second: Thu Nov  5 17:29:49 2026 UTC
TCK = 100
DAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


def lstart(after_boot):
    """`LC_ALL=C TZ=UTC ps -o lstart=` of a process started after_boot seconds after BTIME, trimmed
    at the ends as Claude Code trims it: a day 1-9 keeps ps's double blank."""
    t = time.gmtime(BTIME + after_boot)
    return '%s %s %2d %02d:%02d:%02d %d' % (DAYS[t.tm_wday], MONTHS[t.tm_mon - 1], t.tm_mday,
                                            t.tm_hour, t.tm_min, t.tm_sec, t.tm_year)


def kit_ctime(after_boot, ticks=0):
    """The kit's Linux ctime of that process: (boot << 64) | starttime ticks."""
    return BOOT << 64 | (after_boot * TCK + ticks)


def sock_path(n):
    return '/run/user/1000/cc-socks/%d.sock' % n


def on_linux(test, uid=1000):
    """Run `test` as on Linux: platform NAME, this boot, its btime and tick rate, this user's uid."""
    for p in (mock.patch('kitlib.platform.NAME', 'linux'),
              mock.patch('kitlib.platform.linux.process.boot', lambda: BOOT),
              mock.patch('kitlib.platform.linux.process._btime', lambda: BTIME),
              mock.patch('kitlib.platform.linux.process._clk_tck', lambda: TCK),
              mock.patch('os.getuid', lambda: uid, create=True)):    # absent on Windows
        p.start()
        test.addCleanup(p.stop)


class LinuxAddress(unittest.TestCase):
    """The Linux peer address: a socket in a folder Claude Code itself listens in, hashed lexically."""

    def setUp(self):
        on_linux(self)

    def test_a_socket_in_a_cc_socks_folder_is_its_lexical_normal_form(self):
        for value, want in (('/tmp/cc-socks/123.sock', None),
                            ('/tmp/cc-socks-1000/123-deadbeef.sock', None),
                            ('/run/user/1000/cc-socks/0123456789abcdef.sock', None),
                            ('/tmp/./cc-socks//123.sock', '/tmp/cc-socks/123.sock'),
                            ('/run/user/1000/cc-socks/abc.sock/', '/run/user/1000/cc-socks/abc.sock')):
            self.assertEqual(peer.canonical_socket(value), want or value, value)
            self.assertEqual(peer.canonical_address(value), want or value, value)

    def test_anything_claude_would_not_listen_on_is_refused(self):
        for value in (None, 7, 'tmp/cc-socks/1.sock', '//tmp/cc-socks/1.sock', '/tmp/cc-socks/1.sock\0',
                      '/tmp/cc-socks/../cc-socks/1.sock', '/tmp/cc-socks-1001/1.sock',
                      '/run/user/1001/cc-socks/1.sock', '/tmp/cc-socks-01000/1.sock', '/tmp/other/1.sock',
                      '/tmp/cc-socks/x/1.sock', '/tmp/cc-socks/1.sockx', '/tmp/cc-socks/ABC.sock',
                      '/tmp/cc-socks/1-DEADBEEF.sock', '/tmp/cc-socks/1-deadbee.sock',
                      '/tmp/cc-socks/0123456789abcdef0.sock', '/tmp/cc-socks/.sock',
                      r'\\.\pipe\LOCAL\cc-msg-1'):
            with self.assertRaises(ValueError, msg=repr(value)):
                peer.canonical_socket(value)
        self.assertEqual(len('/run/user/1000/cc-socks/'), 24)
        fits = '/run/user/1000/cc-socks/' + '1' * 78 + '.sock'               # 107 bytes
        self.assertEqual(peer.canonical_socket(fits), fits, '107 bytes fit sun_path')
        with self.assertRaises(ValueError):
            peer.canonical_socket(fits.replace('/1', '/11'))                   # 108

    def test_the_key_file_hashes_the_lexical_path_never_the_resolved_one(self):
        rec = {'pid': 77, 'messagingSocketPath': '/tmp//cc-socks/./77.sock'}
        with mock.patch('posixpath.realpath', side_effect=AssertionError('resolved')), \
                mock.patch('os.path.realpath', side_effect=AssertionError('resolved')):
            got = peer.key_path('/reg', rec)
        self.assertEqual(got, os.path.join('/reg', '77.%s.key' % hashlib.sha256(b'/tmp/cc-socks/77.sock').hexdigest()))

    def test_off_linux_the_address_is_a_pipe(self):
        with mock.patch('kitlib.platform.NAME', 'windows'):
            self.assertEqual(peer.canonical_address(r'\\.\PIPE\local\Cc-Msg-q'), r'\\.\pipe\local\cc-msg-q')
            with self.assertRaises(ValueError):
                peer.canonical_address('/tmp/cc-socks/1.sock')

    def test_the_linux_source_is_a_socket_path_under_a_root_folder(self):
        src = peer.source_pipe()
        self.assertRegex(src, r'\A/pm-kit/kit-hub-[0-9a-f]{16}\.sock\Z')
        self.assertNotEqual(src, peer.source_pipe())
        _auth, msg = frames(peer.build_packet(TOKEN, src, 'hi'))
        self.assertEqual(msg['from'], 'uds:' + src)
        self.assertRegex(msg['from'][4:], r'\A/\S*\.sock\Z')       # Claude's own check of `from`


class LinuxDeliver(unittest.TestCase):
    """HubPush on Linux: an lstart procStart matched to the kit's ctime, the socket path the target."""

    def setUp(self):
        on_linux(self)
        self.m = Machine(self)

    def linux_session(self, pid, name, after_boot=3600, **kw):
        kw.setdefault('start', lstart(after_boot))
        kw.setdefault('ctime', kit_ctime(after_boot, ticks=37))
        return self.m.session(pid, name, pipe=sock_path(pid), **kw)

    def test_a_linux_session_gets_the_packet_at_its_socket_with_the_kit_ctime(self):
        self.linux_session(41, 'x-a1')
        sent = self.m.hub().deliver('x-a1', 'EX-7 answered')
        self.assertEqual(sent, push.Sent(push.WRITTEN, 'x-a1', 'sid-41', False))
        (path, pid, creation, packet), = self.m.writes
        self.assertEqual((path, pid, creation), (sock_path(41), 41, kit_ctime(3600, ticks=37)))
        self.assertGreaterEqual(creation, 2 ** 64, 'a Linux ctime carries the boot above 64 bits')
        auth, msg = frames(packet)
        self.assertEqual(auth['token'], TOKEN)
        self.assertTrue(msg['from'].startswith('uds:/pm-kit/kit-hub-'))

    def test_a_day_1_to_9_lstart_key_matches_through_read_token(self):
        raw = lstart(3600)
        self.assertIn('Nov  5 ', raw, 'ps pads a day 1-9 with a blank; Claude keeps it')
        rec = self.linux_session(42, 'x-a1')
        self.assertEqual(peer.read_token(self.m.reg, rec), TOKEN)
        trimmed = dict(rec, procStart=' '.join(raw.split()))        # a record that lost the blank
        key = os.path.basename(peer.key_path(self.m.reg, rec))
        self.assertEqual(peer.read_token(self.m.reg, trimmed), TOKEN)
        self.m.put(self.m.reg, key, {'peerToken': TOKEN, 'procStart': lstart(3601)})
        with self.assertRaises(ValueError):
            peer.read_token(self.m.reg, rec)
        self.m.put(self.m.reg, key, {'peerToken': TOKEN, 'procStart': raw, 'procStartFt': lstart(3601)})
        with self.assertRaises(ValueError):
            peer.read_token(self.m.reg, rec)

    def test_the_pm_resolves_by_its_session_id_from_an_lstart_record(self):
        self.linux_session(51, 'Project Manager', sid='pm-sid-old')
        self.linux_session(52, 'renamed', sid='pm-sid', after_boot=3700)
        self.m.put(self.m.state, 'coordinators.json', {'pm_session_id': 'pm-sid'})
        self.assertEqual(self.m.hub().resolve(push.PM_KEY).record['pid'], 52)

    def test_a_process_of_another_second_or_boot_is_not_live(self):
        self.linux_session(43, 'x-a1', ctime=kit_ctime(3601))
        self.linux_session(44, 'y-a1', ctime=(BOOT + 1) << 64 | 3600 * TCK)
        self.assertIsNone(self.m.hub().resolve('x-a1'))
        self.assertIsNone(self.m.hub().resolve('y-a1'))
        self.assertEqual(self.m.hub().deliver('x-a1', 'hi').state, push.NO_SESSION)
        self.assertEqual(self.m.writes, [])

    def test_several_live_linux_records_take_pipes_json_else_the_newest_ctime(self):
        old = self.linux_session(31, 'x-a1', after_boot=3600)
        self.linux_session(32, 'x-a1', after_boot=3700)
        self.linux_session(33, 'x-a1', after_boot=3650)
        t = self.m.hub().resolve('x-a1')
        self.assertEqual((t.record['pid'], t.ambiguous), (32, True))
        self.m.put(self.m.state, pipes.PIPES, {'x-a1': {'pid': 31, 'proc_start': pipes.proc_start(old)}})
        t = self.m.hub().resolve('x-a1')
        self.assertEqual((t.record['pid'], t.ambiguous), (31, False))

    def test_a_record_that_ended_after_resolve_is_not_written(self):
        self.linux_session(45, 'x-a1')
        hub = self.m.hub()
        resolve = hub.resolve

        def resolve_then_end(recipient):
            got = resolve(recipient)
            del self.m.procs[45]
            return got
        hub.resolve = resolve_then_end
        self.assertEqual(hub.deliver('x-a1', 'hi').state, push.NOT_WRITTEN)
        self.assertEqual(self.m.writes, [])


class FakeSock(object):
    """unixsock.connect's socket: each send takes the next scripted step, a count (at most what is
    left) or an exception to raise."""

    def __init__(self, *steps, pause=0):
        self.steps, self.pause, self.got, self.timeouts, self.closed = list(steps), pause, b'', [], False

    def settimeout(self, value):
        self.timeouts.append(value)

    def send(self, data):
        step = self.steps.pop(0) if self.steps else len(data)
        if isinstance(step, BaseException):
            raise step
        if self.pause:
            time.sleep(self.pause)
        self.got += bytes(data[:step])
        return min(step, len(data))

    def close(self):
        self.closed = True


class LinuxWriteOnce(unittest.TestCase):
    """write_once on Linux: the request checked, unixsock.connect, then a send loop whose count
    maps to the state."""

    PACKET = b'{"type":"auth"}\n{"type":"user"}\n'
    CREATION = BOOT << 64 | 360037

    def setUp(self):
        on_linux(self)

    def write(self, connected, path=sock_path(9), pid=9, creation=CREATION, packet=PACKET, timeout=2):
        with mock.patch('kitlib.platform.linux.unixsock.connect') as connect:
            if isinstance(connected, BaseException):
                connect.side_effect = connected
            else:
                connect.return_value = connected
            got = peer.write_once(path, pid, creation, packet, timeout)
        return got, connect

    def test_a_bad_request_never_connects(self):
        for bad in ({'path': '/tmp/other/9.sock'}, {'path': r'\\.\pipe\LOCAL\cc-msg-9'}, {'pid': 0},
                    {'pid': True}, {'pid': 2 ** 32}, {'creation': 0}, {'creation': '1'},
                    {'packet': b''}, {'packet': 'text'}, {'packet': b'x' * (peer.MAX_PACKET_BYTES + 1)},
                    {'timeout': 0}, {'timeout': 11}, {'timeout': float('nan')}):
            got, connect = self.write(FakeSock(), **bad)
            self.assertEqual(got, push.NOT_WRITTEN, bad)
            connect.assert_not_called()

    def test_a_creation_past_64_bits_is_a_linux_ctime_and_is_taken(self):
        sock = FakeSock()
        got, connect = self.write(sock, path='/run/user/1000/cc-socks//9.sock')
        self.assertEqual(got, push.WRITTEN)
        connect.assert_called_once_with(sock_path(9), 9, self.CREATION, 2)
        self.assertEqual(sock.got, self.PACKET)
        self.assertTrue(sock.closed)

    def test_a_refused_connect_is_not_written(self):
        from kitlib.platform import ProcError
        for error in (ProcError('socket-process-identity-mismatch'), ProcError('socket-folder-unsafe'),
                      ConnectionRefusedError(111, 'refused'), OSError('no AF_UNIX')):
            self.assertEqual(self.write(error)[0], push.NOT_WRITTEN, error)

    def test_every_byte_sent_is_written_and_the_socket_closed(self):
        sock = FakeSock(3, 5)
        self.assertEqual(self.write(sock)[0], push.WRITTEN)
        self.assertEqual(sock.got, self.PACKET)
        self.assertTrue(sock.closed)
        self.assertTrue(all(0 < t <= 2 for t in sock.timeouts), sock.timeouts)

    def test_a_first_send_that_fails_is_not_written(self):
        for step in (socket.timeout('timed out'), BrokenPipeError(32, 'pipe'), 0):
            sock = FakeSock(step)
            self.assertEqual(self.write(sock)[0], push.NOT_WRITTEN, step)
            self.assertEqual(sock.got, b'')
            self.assertTrue(sock.closed)

    def test_a_send_cut_off_after_some_bytes_is_uncertain(self):
        for steps in ((5, BrokenPipeError(32, 'pipe')), (5, socket.timeout('timed out')), (5, 0)):
            sock = FakeSock(*steps)
            self.assertEqual(self.write(sock)[0], push.UNCERTAIN, steps)
            self.assertEqual(sock.got, self.PACKET[:5])
            self.assertTrue(sock.closed)

    def test_the_deadline_bounds_the_whole_send(self):
        sock = FakeSock(4, 4, 4, pause=0.15)
        got, _ = self.write(sock, timeout=0.2)
        self.assertEqual(got, push.UNCERTAIN)
        self.assertEqual(len(sock.got), 8, 'the third send starts past the deadline')



@posix_only('a Unix socket: Windows CPython has no AF_UNIX')
class RealSocket(unittest.TestCase):
    """write_once to a Unix socket this process serves, in a 0700 temp folder taken as a cc-socks
    folder (peer.SOCK_DIRS patched), its server checked by SO_PEERCRED and ctime."""

    def setUp(self):
        from kitlib.proc.process import proc_ctime
        self.folder = tempfile.mkdtemp(prefix='kit-sock-')
        self.addCleanup(shutil.rmtree, self.folder, True)
        os.chmod(self.folder, 0o700)
        dirs = (re.compile(re.escape(self.folder) + r'(?:-(0|[1-9][0-9]*))?\Z'),)
        p = mock.patch.object(peer, 'SOCK_DIRS', dirs)
        p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(self.folder, '%d.sock' % os.getpid())
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(self.server.close)
        self.server.bind(self.path)
        self.server.listen(2)
        self.creation = proc_ctime(os.getpid())
        self.proc_ctime = proc_ctime
        self.received, self.errors = [], []

    def listen(self):
        def receive():
            try:
                self.server.settimeout(5)
                conn, _ = self.server.accept()
                with conn:
                    conn.settimeout(5)
                    data = b''
                    while True:
                        chunk = conn.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                self.received.extend(frames(data))
            except Exception as error:
                self.errors.append(type(error).__name__)
        t = threading.Thread(target=receive)
        t.start()
        return t

    def packet(self):
        return peer.build_packet(TOKEN, peer.source_pipe(), 'T-3 done')

    def unread(self):
        """What a connection the write left in the backlog carried: b'' when it sent nothing."""
        self.server.settimeout(0.5)
        try:
            conn, _ = self.server.accept()
        except OSError:
            return b''
        with conn:
            conn.settimeout(1)
            return conn.recv(65536)

    def test_one_write_reaches_the_socket_as_the_auth_and_message_frames(self):
        t = self.listen()
        self.assertEqual(peer.write_once(self.path, os.getpid(), self.creation, self.packet()), push.WRITTEN)
        t.join(10)
        self.assertEqual(self.errors, [])
        self.assertEqual([f['type'] for f in self.received], ['auth', 'user'])
        self.assertEqual(self.received[0]['token'], TOKEN)
        self.assertIn('\nT-3 done\n', self.received[1]['message']['content'])

    def test_a_listener_whose_pid_is_not_the_records_is_not_written(self):
        parent = os.getppid()
        parent_ctime = self.proc_ctime(parent)
        self.assertIsNotNone(parent_ctime)
        self.assertEqual(peer.write_once(self.path, parent, parent_ctime, self.packet()), push.NOT_WRITTEN)
        self.assertEqual(self.unread(), b'')

    def test_another_creation_time_is_not_written(self):
        self.assertEqual(peer.write_once(self.path, os.getpid(), self.creation + 1, self.packet()),
                         push.NOT_WRITTEN)
        self.assertEqual(self.unread(), b'')

    def test_a_folder_others_may_write_is_not_written(self):
        os.chmod(self.folder, 0o770)
        self.addCleanup(os.chmod, self.folder, 0o700)
        self.assertEqual(peer.write_once(self.path, os.getpid(), self.creation, self.packet()), push.NOT_WRITTEN)
        self.assertEqual(self.unread(), b'')


if __name__ == '__main__':
    unittest.main()
