"""kitlib.tooldeps.linuxvm: a run's power rules (start when off, the marker, stop after unless the
owner started the VM or another run holds or waits for it), the sweep, the marker rules and the ssh
argv, with Hyper-V, the machine lock's slot and the guest stood in (no VM, no ssh, no PowerShell).
The store is a scratch lock store; the VM lock is the real write lock on a file in it."""
import io
import json
import os
import shlex
import subprocess
import tempfile
import unittest
from unittest import mock

from kitlib.fs import writelock
from kitlib.lock import queue
from kitlib.lock.store import LockError, Store
from kitlib.platform.windows import hyperv
from kitlib.tooldeps import linuxvm
from tests import inproc

REAL_WRITE = linuxvm._write
SHA = 'a' * 40
IP = '10.0.0.9'


def timeout(s=30):
    return subprocess.TimeoutExpired(['powershell'], s)


class Clock(object):
    def __init__(self):
        self.now = 1000000.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


class FakeHV(object):
    """Hyper-V's four calls on one VM. `fail[name]` is a list taken one per call: an exception is
    raised before the call acts, None lets it act. `late` is raised by start after the VM is
    running (a Start-VM that finished after its timeout). `shuts_down` False: the guest shutdown
    leaves it running."""

    def __init__(self, clock, log, vm='Off', booted_at=None):
        self.clock, self.log, self.vm, self.booted_at = clock, log, vm, booted_at
        self.fail, self.late, self.shuts_down = {}, None, True
        self.calls = []

    def _next(self, name):
        todo = self.fail.get(name)
        if todo:
            e = todo.pop(0)
            if e is not None:
                raise e

    def state(self, timeout):
        self.calls.append(('state', timeout))
        self._next('state')
        up = int(self.clock() - self.booted_at) if self.vm == 'Running' else 0
        return {'state': self.vm, 'uptime_s': up}

    def start(self, timeout):
        self.calls.append(('start', timeout))
        self._next('start')
        self.vm, self.booted_at = 'Running', self.clock() - 2
        if self.late is not None:
            raise self.late

    def stop(self, timeout, turn_off=False):
        self.calls.append(('stop', timeout, turn_off))
        self.log.append('stop')
        self._next('stop')
        if turn_off or self.shuts_down:
            self.vm, self.booted_at = 'Off', None

    def ipv4(self, timeout):
        self.calls.append(('ipv4', timeout))
        return [IP]

    def names(self):
        return [c[0] for c in self.calls]


class FakeSlot(object):
    """kitlib.lock.run_held.Slot's face: `nested` is a slot with no run of its own, whose id is
    its parent's; the block's exit releases 130 "interrupted" on Ctrl+C, 1 "error" on another
    exception, as Slot's does."""

    def __init__(self, log, rid='r1', parent=None, nested=False):
        self.log, self.id, self.parent, self.nested = log, rid, parent, nested
        self.stop = False
        self.released = []
        self.env = {}

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, tb):
        if kind is not None:
            self.release(*((130, 'interrupted') if issubclass(kind, KeyboardInterrupt)
                           else (1, 'error')))
        return False

    def release(self, code, how):
        if not self.released:
            self.released.append((code, how))
            self.log.append('release')

    def stop_asked(self):
        return self.stop


class FakeGuest(object):
    """Each answer is a tuple, or an exception to raise; `probes` is taken one per call, its last
    answer repeated."""

    def __init__(self):
        self.probes = [(0, 'done', '')]
        self.sync_r, self.command_r = (True, 'done', ''), (0, 'done')
        self.collect_r = (0, 'done', '', '')
        self.calls = []

    @staticmethod
    def _give(v):
        if isinstance(v, BaseException):
            raise v
        return v

    def probe(self, ip):
        self.calls.append('probe')
        return self._give(self.probes.pop(0) if len(self.probes) > 1 else self.probes[0])

    def sync(self, worktree, sha, ip, slug):
        self.calls.append('sync')
        return self._give(self.sync_r)

    def command(self, ip, slug, words):
        self.calls.append(('command', ip, slug, tuple(words)))
        return self._give(self.command_r)

    def collect(self, ip, slug):
        self.calls.append('collect')
        return self._give(self.collect_r)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(root=tmp.name)
        self.dead = set()
        self.store.run_dead = lambda e: e['id'] in self.dead
        self.clock, self.log, self.lines = Clock(), [], []
        self.hv = FakeHV(self.clock, self.log)
        self.slot = FakeSlot(self.log)
        self.guest = FakeGuest()
        self.booked = []
        for p in (mock.patch.object(linuxvm, '_on_windows', return_value=True),
                  mock.patch.object(linuxvm.refs, 'resolve', return_value=(SHA, None))):
            p.start()
            self.addCleanup(p.stop)

    def book(self, kind, repo, slug, **kw):
        self.booked.append((kind, repo, slug, kw))
        return self.slot

    def run_vm(self, command=('python3', '-m', 'unittest', 'tests.lock'), slug='vm-run', book=None):
        return linuxvm.run('C:/w', 'kit', slug, list(command), say=self.lines.append,
                           store=self.store, hv=self.hv, book=book or self.book,
                           guest=lambda slot: self.guest, clock=self.clock, sleep=self.clock.sleep)

    def sweep(self):
        return linuxvm.sweep(say=self.lines.append, store=self.store, hv=self.hv, clock=self.clock)

    def queue(self, *entries):
        """entries: (id, state) pairs, each holding or waiting for the VM's resource."""
        with open(self.store.path('queue.json'), 'w', encoding='utf-8') as fh:
            json.dump({'ticket': len(entries), 'entries': [
                {'id': rid, 'state': state, 'need': {}, 'resource': linuxvm.RESOURCE, 'pid': 1,
                 'ctime': 1.0} for rid, state in entries]}, fh)

    def marker(self):
        return linuxvm.read_marker(linuxvm.marker_path(self.store))

    def write_marker(self, **m):
        REAL_WRITE(linuxvm.marker_path(self.store), m)

    def owner_vm(self, uptime=5000):
        self.hv.vm, self.hv.booted_at = 'Running', self.clock() - uptime

    def kit_vm(self, uptime=100):
        """A running VM the kit started: its "started" marker matches its boot."""
        self.owner_vm(uptime)
        self.write_marker(state='started', run='r0', at=self.clock() - uptime - 1,
                          boot=self.clock() - uptime)

    def said(self, text):
        return any(text in line for line in self.lines)


class Power(Base):
    def test_an_off_vm_is_started_marked_and_stopped_before_the_release(self):
        states = []

        def spy(path, m):
            states.append(m['state'])
            REAL_WRITE(path, m)
        with mock.patch.object(linuxvm, '_write', side_effect=spy):
            self.assertEqual(self.run_vm(), 0)
        self.assertEqual(states, ['starting', 'started'])
        self.assertEqual(self.marker(), (False, None))
        self.assertEqual(self.hv.vm, 'Off')
        self.assertIn(('stop', linuxvm.STOP_S, False), self.hv.calls)
        self.assertEqual(self.log, ['stop', 'release'])
        self.assertEqual(self.slot.released, [(0, 'done')])
        self.assertEqual(self.lines[-1], 'linux_vm: the command exited 0')
        kind, repo, slug, kw = self.booked[0]
        self.assertEqual((kind, repo, slug), ('test', 'kit', 'vm-run'))
        self.assertEqual((kw['resource'], kw['wait_s']), ('vm:kit-linux-ref', 3600))
        self.assertIn(('command', IP, 'vm-run', ('python3', '-m', 'unittest', 'tests.lock')),
                      self.guest.calls)

    def test_a_vm_the_owner_started_is_used_and_left_on(self):
        self.owner_vm()
        self.assertEqual(self.run_vm(), 0)
        self.assertNotIn('start', self.hv.names())
        self.assertNotIn('stop', self.hv.names())
        self.assertEqual(self.hv.vm, 'Running')
        self.assertTrue(self.said('not started by the kit: it is left on after the run'))
        self.assertEqual(self.marker(), (False, None))

    def test_a_failing_command_and_an_ssh_that_never_answers_still_stop_the_vm(self):
        self.guest.command_r = (1, 'done')
        self.assertEqual(self.run_vm(), 1)
        self.assertEqual((self.hv.vm, self.log), ('Off', ['stop', 'release']))
        self.assertEqual(self.lines[-1], 'linux_vm: the command exited 1')
        self.setUp()
        self.guest.probes = [(255, 'done', 'ssh: connect to host 10.0.0.9 port 22: '
                                           'Connection timed out')]
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('did not answer ssh within 180 s', self.lines[-1])
        self.assertEqual((self.hv.vm, self.log), ('Off', ['stop', 'release']))
        self.assertEqual(self.slot.released, [(3, 'done')])

    def test_a_lock_stop_ends_the_run_and_stops_the_vm_before_the_release(self):
        self.guest.command_r = (1, 'cancelled')
        self.assertEqual(self.run_vm(), linuxvm.CANCELLED)
        self.assertEqual(self.slot.released, [(1, 'cancelled')])
        self.assertEqual(self.log, ['stop', 'release'])
        self.assertNotIn('collect', self.guest.calls)
        self.setUp()
        self.guest.probes = [(255, 'done', 'Connection refused')]
        self.slot.stop = True
        self.assertEqual(self.run_vm(), linuxvm.CANCELLED)
        self.assertEqual(self.log, ['stop', 'release'])
        self.assertIn('the machine lock stopped run r1', self.lines[-1])

    def test_a_run_that_waits_for_the_vm_keeps_it_on(self):
        self.queue(('r1', 'held'), ('r2', 'waiting'))
        self.assertEqual(self.run_vm(), 0)
        self.assertEqual(self.hv.vm, 'Running')
        self.assertTrue(self.said('linux_vm: kit-linux-ref is left on: run r2 holds or waits for it'))
        self.assertEqual(self.marker()[1]['state'], 'started')

    def test_a_run_nested_in_a_lock_run_that_holds_the_vm_leaves_it_on(self):
        self.slot = FakeSlot(self.log, rid='p1', parent={'id': 'p1'}, nested=True)
        self.queue(('p1', 'held'))
        self.assertEqual(self.run_vm(), 0)
        self.assertEqual(self.hv.vm, 'Running')
        self.assertNotIn('stop', self.hv.names())
        self.assertTrue(self.said('linux_vm: kit-linux-ref is left on: run p1 holds or waits for it'))
        self.assertEqual(self.marker()[1]['state'], 'started')

    def test_the_next_run_stops_a_vm_the_kit_started_and_a_dead_run_left_on(self):
        self.kit_vm()
        self.assertEqual(self.run_vm(), 0)
        self.assertNotIn('start', self.hv.names())
        self.assertTrue(self.said('linux_vm: kit-linux-ref is running, started by the kit'))
        self.assertTrue(self.said('linux_vm: kit-linux-ref stopped (the kit started it)'))
        self.assertEqual((self.hv.vm, self.marker()), ('Off', (False, None)))
        self.assertEqual(self.log, ['stop', 'release'])

    def test_ctrl_c_in_the_run_stops_the_vm_and_releases_130(self):
        self.guest.command_r = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.run_vm()
        self.assertEqual((self.hv.vm, self.marker()), ('Off', (False, None)))
        self.assertEqual(self.log, ['stop', 'release'])
        self.assertEqual(self.slot.released, [(130, 'interrupted')])

    def test_a_refused_key_fails_at_once(self):
        self.guest.probes = [(255, 'done', 'kitvm@10.0.0.9: Permission denied (publickey).')]
        now = self.clock()
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('refused the key or the host key', self.lines[-1])
        self.assertEqual(self.clock(), now)
        self.assertEqual(self.hv.vm, 'Off')

    def test_a_failed_sync_runs_nothing(self):
        self.guest.sync_r = (False, 'done', 'ssh tar exit 2: tar: short read')
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('FAILED: the sync of aaaaaaaaaaaa into ~/kit-runs/vm-run failed', self.lines[-1])
        self.assertFalse([c for c in self.guest.calls if c[0] == 'command'])
        self.assertEqual(self.hv.vm, 'Off')

    def test_what_the_collect_finds_is_a_left_behind_line(self):
        self.guest.collect_r = (0, 'done', 'pmkit-gate.service loaded active\n4321 python3 -m x\n',
                                '')
        self.assertEqual(self.run_vm(), 0)
        self.assertTrue(self.said('LEFT BEHIND: pmkit-gate.service loaded active'))
        self.assertTrue(self.said('LEFT BEHIND: 4321 python3 -m x'))
        self.setUp()
        self.guest.collect_r = (255, 'done', '', 'Connection reset')
        self.assertEqual(self.run_vm(), 0)
        self.assertTrue(self.said('WARNING: the collect did not finish (Connection reset)'))


class HyperVFailures(Base):
    def test_a_hyper_v_refusal_of_get_vm_or_start_vm_is_exit_3_with_no_marker(self):
        self.hv.fail['state'] = [hyperv.HyperVError('Hyper-V was unable to find a virtual machine', 1)]
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertTrue(self.lines[-1].startswith('REFUSED: Hyper-V refused Get-VM kit-linux-ref'))
        self.assertEqual(self.hv.names(), ['state'])
        self.assertEqual(self.marker(), (False, None))
        self.assertEqual(self.slot.released, [(3, 'done')])
        self.setUp()
        self.hv.fail['start'] = [hyperv.HyperVError('You do not have the required permission', 1)]
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertTrue(self.lines[-1].startswith('REFUSED: Hyper-V refused Start-VM'))
        self.assertEqual(self.marker(), (False, None))

    def test_a_get_vm_with_no_answer_touches_nothing(self):
        self.hv.fail['state'] = [timeout()]
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('FAILED: Get-VM did not answer within 30 s', self.lines[-1])
        self.assertEqual(self.hv.names(), ['state'])
        self.assertEqual(self.marker(), (False, None))

    def test_a_vm_neither_off_nor_running_is_refused(self):
        self.hv.vm = 'Saved'
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('REFUSED: kit-linux-ref is Saved', self.lines[-1])
        self.assertEqual(self.hv.names(), ['state'])

    def test_a_late_start_vm_keeps_the_starting_marker_and_the_sweep_settles_it(self):
        self.hv.late = timeout()
        self.hv.fail['state'] = [None, timeout()]       # the run's end gets no answer either
        self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('Start-VM did not answer within 30 s', self.lines[-1])
        self.assertTrue(self.said('WARNING: Get-VM did not answer within 30 s'))
        self.assertEqual(self.marker()[1]['state'], 'starting')
        self.assertEqual(self.hv.vm, 'Running')
        self.clock.sleep(600)
        self.assertEqual(self.sweep(), 0)
        self.assertEqual(self.lines[-1], 'linux_vm sweep: stopped kit-linux-ref: the kit started '
                                         'it and no run holds it')
        self.assertEqual((self.hv.vm, self.marker()), ('Off', (False, None)))

    def test_a_refused_stop_is_a_warning_and_the_commands_code_stands(self):
        self.hv.fail['stop'] = [hyperv.HyperVError('access denied', 1)]
        self.assertEqual(self.run_vm(), 0)
        self.assertTrue(self.said('WARNING: Hyper-V refused Stop-VM on kit-linux-ref: access denied'))
        self.assertEqual(self.hv.vm, 'Running')
        self.assertEqual(self.marker()[1]['state'], 'started')
        self.assertEqual(self.lines[-1], 'linux_vm: the command exited 0')

    def test_a_guest_that_does_not_shut_down_is_turned_off(self):
        for how in ('stays up', 'stop timeout'):
            with self.subTest(how=how):
                self.setUp()
                if how == 'stays up':
                    self.hv.shuts_down = False
                else:
                    self.hv.fail['stop'] = [timeout(120)]
                self.assertEqual(self.run_vm(), 0)
                self.assertIn(('stop', linuxvm.TURNOFF_S, True), self.hv.calls)
                self.assertTrue(self.said('linux_vm: the guest did not shut down within 120 s: '
                                          'turned off'))
                self.assertEqual((self.hv.vm, self.marker()), ('Off', (False, None)))

    def test_a_marker_that_cannot_be_written_starts_nothing(self):
        with mock.patch.object(linuxvm, '_write', side_effect=OSError('access denied')):
            self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('could not be written', self.lines[-1])
        self.assertNotIn('start', self.hv.names())

    def test_a_start_that_cannot_be_recorded_stops_the_vm_again(self):
        writes = []

        def second_fails(path, m):
            writes.append(m['state'])
            if len(writes) == 2:
                raise OSError('disk full')
            REAL_WRITE(path, m)
        with mock.patch.object(linuxvm, '_write', side_effect=second_fails):
            self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
        self.assertIn('FAILED: the start of kit-linux-ref could not be recorded: disk full',
                      self.lines[-1])
        self.assertEqual(self.hv.names()[:4], ['state', 'start', 'state', 'stop'])
        self.assertEqual((self.hv.vm, self.marker()), ('Off', (False, None)))
        self.assertEqual(self.guest.calls, [])

    def test_an_unreadable_queue_leaves_the_vm_on_with_a_warning(self):
        with mock.patch.object(linuxvm.queue, 'live',
                               side_effect=queue.QueueUnreadable('queue unreadable: q')):
            self.assertEqual(self.run_vm(), 0)
        self.assertTrue(self.said('WARNING: the machine lock queue could not be read'))
        self.assertEqual(self.hv.vm, 'Running')
        self.assertEqual(self.marker()[1]['state'], 'started')


class Refusals(Base):
    def test_off_windows_the_run_is_exit_3_and_the_sweep_has_nothing_to_do(self):
        with mock.patch.object(linuxvm, '_on_windows', return_value=False):
            self.assertEqual(self.run_vm(), linuxvm.EXIT_VM)
            self.assertEqual(self.sweep(), 0)
        self.assertEqual((self.booked, self.hv.calls), ([], []))

    def test_a_bad_slug_no_command_or_a_bad_rev_is_usage_before_any_booking(self):
        for slug in ('..', '-x', 'a/b', ''):
            with self.subTest(slug=slug):
                self.assertEqual(self.run_vm(slug=slug), 2)
        self.assertEqual(self.run_vm(command=()), 2)
        with mock.patch.object(linuxvm.refs, 'resolve', return_value=(None, 'unknown revision')):
            self.assertEqual(self.run_vm(), 2)
        self.assertEqual((self.booked, self.hv.calls), ([], []))

    def test_the_lock_refusals_map_1_and_2_to_4_and_pass_the_rest(self):
        for code, want in ((1, 4), (2, 4), (6, 6), (8, 8), (12, 12)):
            with self.subTest(code=code):
                def refuse(*a, **kw):
                    raise LockError(code, 'the lock said no')
                self.lines = []
                self.assertEqual(self.run_vm(book=refuse), want)
                self.assertIn('lock exit %d: the lock said no' % code, self.lines[-1])
                self.assertEqual('within 60 min' in self.lines[-1], code == 8)
        self.assertEqual(self.hv.calls, [])


class Sweep(Base):
    def test_a_holder_keeps_the_vm_on(self):
        self.kit_vm()
        self.queue(('r2', 'held'))
        self.assertEqual(self.sweep(), 0)
        self.assertEqual(self.lines[-1], 'linux_vm sweep: nothing to do: a run holds kit-linux-ref')
        self.assertEqual(self.hv.vm, 'Running')

    def test_a_dead_holder_or_a_waiter_alone_does_not(self):
        for entry, dead in ((('r2', 'held'), {'r2'}), (('r3', 'waiting'), set())):
            with self.subTest(entry=entry):
                self.setUp()
                self.kit_vm()
                self.queue(entry)
                self.dead = dead
                self.assertEqual(self.sweep(), 0)
                self.assertIn('sweep: stopped kit-linux-ref', self.lines[-1])
                self.assertEqual((self.hv.vm, self.marker()), ('Off', (False, None)))

    def test_no_marker_takes_no_lock_and_asks_hyper_v_nothing(self):
        self.owner_vm()
        with mock.patch.object(linuxvm.writelock, 'locked', side_effect=AssertionError('locked')):
            self.assertEqual(self.sweep(), 0)
        self.assertEqual(self.lines, ['linux_vm sweep: nothing to do: no VM marker'])
        self.assertEqual(self.hv.calls, [])

    def test_a_busy_vm_lock_is_a_skip(self):
        self.kit_vm()
        busy = writelock.Busy(linuxvm.lock_path(self.store), 'held by pid 7 since T', 0)
        with mock.patch.object(linuxvm.writelock, 'locked', side_effect=busy):
            self.assertEqual(self.sweep(), 0)
        self.assertEqual(self.lines, ['linux_vm sweep: skipped: a run or a sweep holds the VM lock'])
        self.assertEqual(self.hv.calls, [])

    def test_a_vm_the_owner_restarted_is_not_the_kits(self):
        self.kit_vm()
        self.clock.sleep(1000)
        self.owner_vm(uptime=10)                # rebooted since the marker's boot
        self.assertEqual(self.sweep(), 0)
        self.assertIn('was not started by the kit', self.lines[-1])
        self.assertEqual(self.hv.vm, 'Running')
        self.assertEqual(self.marker(), (False, None))

    def test_a_refused_get_vm_is_exit_1(self):
        self.kit_vm()
        self.hv.fail['state'] = [hyperv.HyperVError('denied', 1)]
        self.assertEqual(self.sweep(), 1)
        self.assertEqual(self.lines[-1], 'linux_vm sweep: failed: kit-linux-ref is left as it is')


class Marker(Base):
    def settle(self, state, uptime):
        return linuxvm.settle(self.store, {'state': state, 'uptime_s': uptime}, self.clock(),
                              self.lines.append)

    def test_a_starting_marker_from_a_crash(self):
        at = self.clock() - 50
        cases = (('Running', 45, True, 'started'),       # booted just after the marker: the kit's
                 ('Running', 5000, False, None),         # running long before: the owner's
                 ('Off', 0, False, None),
                 ('Saved', 0, False, 'starting'))        # neither: the marker is kept
        for state, uptime, mine, after in cases:
            with self.subTest(state=state, uptime=uptime):
                self.write_marker(state='starting', run='r0', at=at)
                self.assertEqual(self.settle(state, uptime), mine)
                m = self.marker()[1]
                self.assertEqual(m and m['state'], after)
                if after == 'started':
                    self.assertEqual(m['boot'], self.clock() - 45)
                if self.marker()[0]:
                    os.remove(linuxvm.marker_path(self.store))

    def test_a_started_marker_holds_only_for_its_boot_and_junk_is_removed(self):
        self.write_marker(state='started', run='r0', at=self.clock() - 101,
                          boot=self.clock() - 100)
        self.assertTrue(self.settle('Running', 100))
        self.assertFalse(self.settle('Running', 300))       # another boot: past the slack
        self.assertEqual(self.marker(), (False, None))
        with open(linuxvm.marker_path(self.store), 'w', encoding='utf-8') as fh:
            fh.write('not json')
        self.assertEqual(self.marker(), (True, None))
        self.assertFalse(self.settle('Running', 100))
        self.assertEqual(self.marker(), (False, None))

    def test_others_leaves_out_the_bookings_own_entry_never_its_parents(self):
        self.queue(('c1', 'held'), ('p1', 'held'), ('x', 'bg'), ('w', 'waiting'))
        own = linuxvm.own_ids(FakeSlot([], rid='c1', parent={'id': 'p1'}))
        self.assertEqual(own, {'c1'})
        self.assertEqual(sorted(linuxvm.others(self.store, own)), ['p1', 'w', 'x'])
        self.assertEqual(sorted(linuxvm.others(self.store, own, waiting=False)), ['p1', 'x'])
        # a slot with no run of its own carries its parent's id: nothing is left out
        nested = FakeSlot([], rid='p1', parent={'id': 'p1'}, nested=True)
        self.assertEqual(linuxvm.own_ids(nested), set())
        self.assertEqual(sorted(linuxvm.others(self.store, linuxvm.own_ids(nested))),
                         ['c1', 'p1', 'w', 'x'])


class GuestSlot(object):
    def __init__(self, waits=None):
        self.starts, self.waits = [], list(waits or [])
        self.env = {'PATH': os.environ.get('PATH', '')}

    def start(self, argv, **kw):
        p = mock.Mock()
        self.starts.append((argv, kw, p))
        return p

    def wait(self, p, timeout=None):
        self.starts[-1][1].setdefault('_timeouts', []).append(timeout)
        return self.waits.pop(0) if self.waits else (0, 'done')


class GuestArgv(unittest.TestCase):
    def test_ssh_pins_the_host_key_alias_and_never_prompts(self):
        g = linuxvm.Guest(GuestSlot(), key='K')
        self.assertEqual(g.ssh(IP, 'true'), [
            'ssh', '-o', 'HostKeyAlias=kit-linux-ref', '-o', 'StrictHostKeyChecking=yes',
            '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5', '-i', 'K', 'kitvm@10.0.0.9', 'true'])

    def test_probe_and_collect_are_timed_and_the_command_is_not(self):
        slot = GuestSlot()
        g = linuxvm.Guest(slot, key='K')
        self.assertEqual(g.probe(IP), (0, 'done', ''))
        self.assertEqual(slot.starts[0][0][-1], 'true')
        self.assertEqual(slot.starts[0][1]['_timeouts'], [linuxvm.PROBE_S])
        g.collect(IP, 's1')
        self.assertEqual(slot.starts[1][0][-1], linuxvm.collect_remote('s1'))
        self.assertEqual(slot.starts[1][1]['_timeouts'], [linuxvm.COLLECT_S])
        g.command(IP, 's1', ['python3', '-m', 'unittest', 'a b'])
        self.assertEqual(slot.starts[2][0][-1], 'bash -s')
        self.assertEqual(slot.starts[2][1]['_timeouts'], [None])

    def test_a_command_over_8k_characters_travels_whole_on_stdin(self):
        read = []

        class ReadingSlot(GuestSlot):
            def start(self, argv, **kw):
                if hasattr(kw.get('stdin'), 'read'):
                    read.append(kw['stdin'].read().decode('utf-8'))
                return GuestSlot.start(self, argv, **kw)

        slot = ReadingSlot()
        words = ['python3', '-c', 'print(%r)' % ('x' * 12000)]
        linuxvm.Guest(slot, key='K').command(IP, 's1', words)
        self.assertLess(max(len(a) for a in slot.starts[0][0]), 200)
        self.assertEqual(read, [linuxvm.command_remote('s1', words)])

    def test_the_remote_command_quotes_each_word_and_keeps_its_exit_code(self):
        text = linuxvm.command_remote('s1', ['bash', '-c', 'echo $HOME; exit 3'])
        self.assertTrue(text.startswith('cd ~/kit-runs/s1 && { '))
        self.assertIn(shlex.join(['bash', '-c', 'echo $HOME; exit 3']) + '; rc=$?;', text)
        self.assertIn(linuxvm.PROBE_LINE, text)
        self.assertTrue(text.endswith('exit $rc; }'))
        self.assertIn("pgrep -u kitvm -af '[p]ython3'", linuxvm.collect_remote('s1'))

    def test_sync_pipes_git_archive_of_the_commit_into_ssh_tar(self):
        slot = GuestSlot()
        ok = linuxvm.Guest(slot, key='K').sync('C:/w', SHA, IP, 's1')
        self.assertEqual(ok, (True, 'done', ''))
        (gargv, gkw, git), (sargv, skw, _tar) = slot.starts
        self.assertEqual(gargv, ['git', 'archive', '--format=tar', SHA])
        self.assertEqual((gkw['cwd'], gkw['stdout']), ('C:/w', subprocess.PIPE))
        self.assertEqual(sargv[-1], linuxvm.sync_remote('s1', SHA))
        text = sargv[-1]
        order = [text.index(w) for w in ('tar -xf', ' git init', ' add -Af', ' commit ')]
        self.assertEqual(order, sorted(order))
        self.assertIn('&& git init', text)
        self.assertIn('.invalid', text)
        self.assertIs(skw['stdin'], git.stdout)
        git.stdout.close.assert_called_once_with()

    def test_a_failed_git_archive_fails_the_sync(self):
        slot = GuestSlot(waits=[(0, 'done'), (128, 'done')])
        ok, _how, why = linuxvm.Guest(slot, key='K').sync('C:/w', SHA, IP, 's1')
        self.assertFalse(ok)
        self.assertEqual(why, 'git archive exit 128: no message')


class Cli(unittest.TestCase):
    def setUp(self):
        self.tool = inproc.load_tool('linux_vm')

    def test_run_passes_the_words_after_the_dashes_and_returns_the_code(self):
        got = []

        def run(root, repo, slug, command, rev=None, say=None):
            got.append((repo, slug, command, rev))
            return 7
        code = self.tool.main(['run', '-C', 'w', '--repo', 'kit', '--slug', 's1', '--', 'python3',
                               '-m', 'unittest', '--', 'x'], out=io.StringIO(), run=run)
        self.assertEqual(code, 7)
        self.assertEqual(got, [('kit', 's1', ['python3', '-m', 'unittest', '--', 'x'], None)])
        self.assertEqual(self.tool.main(['sweep'], out=io.StringIO(), sweep=lambda say: 1), 1)

    def test_a_run_with_no_command_and_a_sweep_with_one_are_usage(self):
        for argv in (['run', '--repo', 'kit', '--slug', 's1'], ['sweep', '--', 'x'], []):
            with self.subTest(argv=argv):
                with mock.patch('sys.stderr', io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        self.tool.main(argv, out=io.StringIO(), run=None, sweep=None)
                self.assertEqual(cm.exception.code, 2)

    def test_ctrl_c_is_130(self):
        def run(*a, **kw):
            raise KeyboardInterrupt
        self.assertEqual(self.tool.main(['run', '--repo', 'kit', '--slug', 's1', '--', 'true'],
                                        out=io.StringIO(), run=run), 130)


if __name__ == '__main__':
    unittest.main()
