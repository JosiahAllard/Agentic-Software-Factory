"""kitlib.gate.detached: the detached start a --submit uses (its command and its start through the
machine lock's detach backend), its environment, the aged-file prune and the output redirect; a
branch gate started detached by run id (start_gate) and its answer by that id (gate_result_of). The
start is a fake, except in RealCarrier, which starts a sleeping python through the carrier and
finds no console window."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from kitlib import gate as G
from kitlib.gate import detached, result
from kitlib.lock import detach as lockdetach
from kitlib.lock import run as lockrun
from kitlib.lock import run_held
from kitlib.proc import process
from tests import gitfixture
from tests.home import result_drive
from tests.lock.test_detach_cli import console_windows_of
from tests.platforms import windows_only
from tests.testutil import dead_process

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HANG_S = 600
LAND_PY = os.path.join(KIT_ROOT, 'tools', 'land.py')
CARRIER = os.path.join(KIT_ROOT, 'tools', 'no_window.py')
PYTHONW = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
CONSOLE_PY = os.path.join(os.path.dirname(sys.executable), 'python.exe')
RID, RID2 = 'a' * 16, 'b' * 16
GATE_TOOL = os.path.join(KIT_ROOT, 'tools', 'gate.py')


class Start(unittest.TestCase):
    """command and detach, the start's two halves."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, self.tmp)

    def test_the_command_is_the_carrier_beside_the_tool(self):
        """The machine lock's detach shape (kitlib.lock.detach.command), with no --detached-id:
        the pythonw and python.exe beside the interpreter, the carrier beside the tool. command()
        builds the argv only, so the Windows shape is checked on any platform."""
        tool = os.path.join(self.tmp, 'export', 'tools', 'land.py')
        py = os.path.join(self.tmp, 'py', 'pythonw.exe')
        with mock.patch('kitlib.platform.NAME', 'windows'):
            self.assertEqual(detached.command(tool, ['-C', 'r', 'b'], python=py),
                             [py, os.path.join(self.tmp, 'export', 'tools', 'no_window.py'),
                              os.path.join(self.tmp, 'py', 'python.exe'), '-B', tool,
                              '-C', 'r', 'b'])
            self.assertEqual(detached.command(LAND_PY, [])[:5],
                             [PYTHONW, CARRIER, CONSOLE_PY, '-B', LAND_PY])

    def test_on_linux_the_command_is_the_python_and_the_tool_and_the_start_its_backend(self):
        """kitlib.platform.linux.detach: no pythonw, no carrier; the start is its trampoline."""
        from kitlib.platform.linux import detach as ld
        tool = os.path.join(self.tmp, 'export', 'tools', 'land.py')
        gone = os.path.join(self.tmp, 'py', 'python3')       # a python that is not there
        with mock.patch('kitlib.platform.NAME', 'linux'):
            argv = detached.command(tool, ['-C', 'r', 'b'], python=gone)
            self.assertEqual(argv, [os.path.abspath(gone), '-B', tool, '-C', 'r', 'b'])
            self.assertEqual(detached.detach(argv, '/w', {}),
                             (None, 'the detached start: python is not a file: %s' % argv[0]))
            with mock.patch.object(ld, 'create', return_value=(4242, None)) as made:
                ok = detached.command(LAND_PY, ['b'], python=sys.executable)
                self.assertEqual(detached.detach(ok, '/w', {'A': '1'}), (4242, None))
            self.assertEqual(made.call_args[0][0], ok)
            self.assertEqual(made.call_args[0][2]['A'], '1')

    @windows_only('the detached start is Windows only')
    def test_the_detach_reads_the_start_scripts_answer(self):
        argv = detached.command(LAND_PY, ['b'])
        seen = []

        def ran(stdout, rc=0):
            def run(args, **kw):
                data = json.loads(kw['input'])
                self.assertEqual(data['cwd'], 'C:\\cwd')
                self.assertEqual(data['cmd'], subprocess.list2cmdline(argv))
                seen.append(args[-1])
                return subprocess.CompletedProcess(args, rc, stdout, 'err text')
            return run
        self.assertEqual(detached.detach(argv, 'C:\\cwd', {}, run=ran('0 4242\n')), (4242, None))
        # the WMI start of the rule's home, which sets no ShowWindow: nothing rests on it
        self.assertEqual(seen, [lockdetach.CREATE_PS])
        self.assertNotIn('ShowWindow', seen[0])
        with mock.patch.object(lockdetach, 'RETRY_DELAY_S', 0):
            for stdout, rc in (('8 0\n', 0), ('', 1), ('0 notapid', 0)):
                pid, why = detached.detach(argv, 'C:\\cwd', {}, run=ran(stdout, rc))
                self.assertIsNone(pid)
                self.assertIn('the detached start got', why)
            self.assertIn('the detached start got WMI code 8 (unknown failure) after 3 tries',
                          detached.detach(argv, 'C:\\cwd', {}, run=ran('8 \n'))[1])

        def broken(args, **kw):
            raise OSError('no powershell')
        self.assertEqual(detached.detach(argv, 'C:\\cwd', {}, run=broken),
                         (None, 'the detached start failed: no powershell'))

    @windows_only('the detached start is Windows only')
    def test_a_missing_pythonw_or_carrier_starts_nothing(self):
        def run(args, **kw):
            raise AssertionError('started')
        gone = os.path.join(self.tmp, 'nowhere', 'pythonw.exe')
        argv = detached.command(LAND_PY, ['b'])
        for i, what in ((0, 'pythonw.exe'), (1, 'the carrier'), (2, 'python.exe')):
            bad = list(argv)
            bad[i] = gone
            self.assertEqual(detached.detach(bad, 'C:\\cwd', {}, run=run),
                             (None, 'the detached start: %s is not a file: %s' % (what, gone)))


class BaseEnv(unittest.TestCase):
    def test_the_env_drops_the_run_and_names_the_origin_in_utf8(self):
        env = detached.base_env({run_held.NEST_ENV: 'r9', 'KEEP': 'me', 'PYTHONIOENCODING': 'x'})
        self.assertNotIn(run_held.NEST_ENV, env)
        self.assertEqual(env[run_held.ORIGIN_ENV], lockrun.origin_value())
        self.assertEqual((env['KEEP'], env['PYTHONIOENCODING'], env['PYTHONUNBUFFERED']),
                         ('me', 'utf-8', '1'))

    def test_the_default_is_a_copy_of_this_environment(self):
        with mock.patch.dict(os.environ, {'DETACHED_TEST_KEEP': '1'}):
            env = detached.base_env()
            self.assertEqual(env['DETACHED_TEST_KEEP'], '1')
            env['DETACHED_TEST_OTHER'] = '2'
            self.assertNotIn('DETACHED_TEST_OTHER', os.environ)


class PruneAged(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, self.tmp)

    def made(self, name, age):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write('x')
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def test_only_an_old_run_file_of_a_given_ext_no_kept_run_names_goes(self):
        old = self.made('land.%s.json' % RID, detached.KEEP_S + 3600)
        young = self.made('land.%s.log' % RID, detached.KEEP_S - 3600)
        kept = self.made('land.%s.json' % RID2, detached.KEEP_S + 3600)
        other_ext = self.made('land.%s.txt' % RID, detached.KEEP_S + 3600)
        not_a_run = self.made('land.notarunid.json', detached.KEEP_S + 3600)
        self.assertEqual(detached.prune_aged(self.tmp, ('.json', '.log'), {RID2}), [old])
        self.assertEqual([os.path.exists(p) for p in (old, young, kept, other_ext, not_a_run)],
                         [False, True, True, True, True])

    def test_keep_s_and_now_are_the_callers(self):
        path = self.made('land.%s.log' % RID, 100)
        self.assertEqual(detached.prune_aged(self.tmp, ('.log',), (), keep_s=200), [])
        self.assertEqual(detached.prune_aged(self.tmp, ('.log',), (), keep_s=200,
                                             now=time.time() + 200), [path])

    def test_a_missing_folder_is_nothing_pruned(self):
        self.assertEqual(detached.prune_aged(os.path.join(self.tmp, 'gone'), ('.log',), ()), [])


class RedirectOutput(unittest.TestCase):
    def test_print_and_a_child_both_go_to_the_file(self):
        """In a python of its own, since it rebinds this process's standard handles."""
        tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, tmp)
        path = os.path.join(tmp, 'out.log')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('before\n')
        code = ('import subprocess, sys; from kitlib.gate import detached; '
                's = detached.redirect_output(sys.argv[1]); print("said \u00e9"); '
                'sys.stderr.write("err\\n"); '
                'subprocess.run([sys.executable, "-c", "print(\'child\')"]); s.flush()')
        r = subprocess.run([sys.executable, '-c', code, path], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL, cwd=KIT_ROOT)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, '', ''))
        with open(path, encoding='utf-8') as f:
            self.assertEqual(f.read().split(), ['before', 'said', '\u00e9', 'err', 'child'])

    def test_a_path_that_cannot_be_opened_raises_and_changes_nothing(self):
        before = sys.stdout, sys.stderr
        with self.assertRaises(OSError):
            detached.redirect_output(os.path.join(tempfile.gettempdir(), 'no', 'such', 'dir', 'x'))
        self.assertEqual((sys.stdout, sys.stderr), before)


class StartGateCase(unittest.TestCase):
    """start_gate with its start faked: the carrier 4242, the gate it started 4243 (ctime 99)."""
    CARRIER_PID, GATE_PID, CTIME = 4242, 4243, 99

    def setUp(self):
        self.repo = gitfixture.TempRepo()
        self.addCleanup(self.repo.cleanup)
        self.repo.git('checkout', '-q', '-b', 'kit/x')
        self.repo.write('a.txt', 'a\n')
        self.tip = self.repo.commit('a', 'a.txt')
        result_drive(self)
        self.folder = result.result_dir(self.repo.root)
        self.argv, self.leased = [], []
        ctimes = {self.GATE_PID: self.CTIME}
        patch = mock.patch.object(process, 'proc_ctime', side_effect=lambda p: ctimes.get(p))
        patch.start()
        self.addCleanup(patch.stop)

    def detach(self, argv, cwd, env):
        self.argv.append((argv, cwd))
        return self.CARRIER_PID, None

    def start(self, wrapper=GATE_PID, **kw):
        kw.setdefault('detach_fn', self.detach)
        return detached.start_gate(self.repo.root, GATE_TOOL, wrapper_of=lambda c: wrapper,
                                   lease=lambda tool, pid, env: self.leased.append((tool, pid)),
                                   **kw)

    def put(self, run_id, verdict='pass', started_at=None, pid=None, ctime=None, tip=None):
        rec = result.build('kit/x', tip or self.tip, None, 'gate',
                           G.OK if verdict == 'pass' else G.FAILED, log='L', summary='S',
                           run_id=run_id, started_at=started_at, pid=pid, ctime=ctime,
                           verdict=verdict if verdict == result.RUNNING else None)
        return result.write(self.repo.root, rec)


class StartGate(StartGateCase):
    def test_the_gate_starts_with_its_run_id_and_output_and_its_start_file_names_them(self):
        out = self.start()
        self.assertEqual(out.code, G.OK, out.lines)
        rid = out.facts['run_id']
        self.assertTrue(result.RUN_ID.fullmatch(rid), rid)
        stem = os.path.join(self.folder, '%s.%s' % (result.file_stem('kit/x'), rid))
        self.assertEqual((out.facts['start'], out.facts['output'], out.facts['pid']),
                         (stem + '.gate.start', stem + '.gate.log', self.GATE_PID))
        self.assertEqual(out.lines, ['STARTED gate kit/x at %s: run %s; its output %s'
                                     % (self.tip[:10], rid, stem + '.gate.log')])
        (argv, cwd), = self.argv
        top = os.path.realpath(cwd)
        self.assertEqual(argv[argv.index(GATE_TOOL):],
                         [GATE_TOOL, '-C', cwd, '--run-id', rid, '--output', stem + '.gate.log'])
        self.assertEqual(top, os.path.realpath(self.repo.root))
        self.assertEqual(sorted(self.leased), [(GATE_TOOL, self.CARRIER_PID),
                                               (GATE_TOOL, self.GATE_PID)])
        with open(stem + '.gate.start', encoding='utf-8') as f:
            got = json.load(f)
        self.assertRegex(got.pop('started_at'), r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertEqual(got, {'schema': 1, 'run_id': rid, 'checkout': cwd, 'branch': 'kit/x',
                               'tip': self.tip, 'pid': self.GATE_PID, 'ctime': self.CTIME,
                               'output': stem + '.gate.log'})
        self.assertEqual(detached.find_start(rid)[:2], (stem + '.gate.start', dict(
            got, started_at=mock.ANY)))

    def test_with_no_gate_process_seen_the_carrier_is_named_and_with_neither_none(self):
        """On Linux there is no carrier: wrapper_pid is the run itself; one that cannot be seen
        leaves the carrier, and a carrier gone too leaves no pid."""
        self.assertEqual(self.start(wrapper=None).facts['pid'], None)   # 4242 has no ctime here
        with mock.patch.object(process, 'proc_ctime', side_effect=lambda p: 7):
            self.assertEqual(self.start(wrapper=None).facts['pid'], self.CARRIER_PID)

    def test_not_a_checkout_or_not_on_a_branch_is_usage_and_starts_nothing(self):
        nowhere = tempfile.mkdtemp(prefix='kit-not-a-repo-')
        self.addCleanup(gitfixture.rmtree, nowhere)
        out = detached.start_gate(nowhere, GATE_TOOL, detach_fn=self.detach)
        self.assertEqual(out.code, G.USAGE, out.lines)
        self.repo.git('checkout', '-q', '--detach')
        out = self.start()
        self.assertEqual(out.code, G.USAGE, out.lines)
        self.assertIn('not on a branch', out.lines[0])
        self.assertEqual(self.argv, [])

    def test_a_start_that_fails_is_refused_with_no_start_file(self):
        out = self.start(detach_fn=lambda argv, cwd, env: (None, 'no carrier'))
        self.assertEqual(out.code, G.REFUSED)
        self.assertEqual(out.lines, ['REFUSED: the gate of kit/x could not be started: no '
                                     'carrier'])
        self.assertFalse([n for n in os.listdir(self.folder) if n.endswith('.gate.start')])

    def test_old_start_files_and_logs_go_but_a_running_gates_stay(self):
        old = time.time() - detached.KEEP_S - 60
        stem = result.file_stem('kit/y')
        os.makedirs(self.folder, exist_ok=True)
        names = {}
        for rid in (RID, RID2):
            for ext in ('.gate.start', '.gate.log'):
                names[rid, ext] = os.path.join(self.folder, '%s.%s%s' % (stem, rid, ext))
                with open(names[rid, ext], 'w'):
                    pass
                os.utime(names[rid, ext], (old, old))
        result.write(self.repo.root, result.build('kit/y', self.tip, None, 'gate', None,
                                                  run_id=RID2, verdict=result.RUNNING))
        self.assertEqual(self.start().code, G.OK)
        self.assertEqual(sorted(k for k, p in names.items() if os.path.exists(p)),
                         [(RID2, '.gate.log'), (RID2, '.gate.start')])

    def test_a_gate_record_that_cannot_be_read_prunes_nothing(self):
        """result.running_ids' rule, as landing.submit.prune keeps it: an unreadable record may
        be a gate still running, so no start file or log goes."""
        old = time.time() - detached.KEEP_S - 60
        os.makedirs(self.folder, exist_ok=True)
        aged = os.path.join(self.folder, '%s.%s.gate.log' % (result.file_stem('kit/y'), RID))
        with open(aged, 'w'):
            pass
        os.utime(aged, (old, old))
        with open(os.path.join(self.folder, result.file_name('kit/z', 'gate')), 'w') as f:
            f.write('{not json')
        self.assertEqual(self.start().code, G.OK)
        self.assertTrue(os.path.exists(aged))


class GateResultOf(StartGateCase):
    """gate_result_of: the record carrying the run's id answers; nothing else does."""

    def setUp(self):
        super().setUp()
        out = self.start()
        self.rid, self.output, self.startfile = (out.facts['run_id'], out.facts['output'],
                                                 out.facts['start'])
        with open(self.output, 'w', encoding='utf-8') as f:
            f.write(''.join('line %d\n' % i for i in range(30)))
        self.up = True
        self.asked = []

    def alive(self, pid, ctime):
        self.asked.append((pid, ctime))
        return self.up

    def answer(self, **kw):
        kw.setdefault('wait_s', 0)
        kw.setdefault('alive', self.alive)
        return detached.gate_result_of(self.rid, **kw)

    def test_the_final_record_of_its_id_answers(self):
        self.put(self.rid, 'fail')
        out = self.answer()
        self.assertEqual(out.code, G.FAILED)
        self.assertTrue(out.lines[0].startswith('RESULT fail gate kit/x at %s: S (L)'
                                                % self.tip[:10]), out.lines)
        self.assertEqual(json.loads(out.lines[1])['run_id'], self.rid)
        self.assertEqual(out.facts['run_id'], self.rid)
        self.put(self.rid)
        self.assertEqual(self.answer().code, G.OK)

    def test_an_older_record_at_the_same_tip_does_not_answer(self):
        """The last gate's pass at this tip is not this run's: pending, not its verdict."""
        self.put(RID2, started_at='2000-01-01T00:00:00Z')
        out = self.answer()
        self.assertEqual(out.code, result.TIMEOUT, out.lines)
        self.assertEqual(out.lines, ['PENDING gate kit/x at %s: call gate_result %s again'
                                     % (self.tip[:10], self.rid)])
        self.assertEqual(self.asked, [(self.GATE_PID, self.CTIME)])

    def test_a_later_gates_record_supersedes_it_with_the_outputs_tail(self):
        with open(self.startfile, encoding='utf-8') as f:
            since = json.load(f)['started_at']
        self.put(RID2, started_at=since)
        self.up = False                     # superseded, not NOT RUN, though the gate is gone
        out = self.answer()
        self.assertEqual(out.code, G.REFUSED)
        self.assertEqual(out.lines[0], 'SUPERSEDED gate kit/x %s by %s: a later gate of the '
                         'branch replaced its result record' % (self.rid, RID2))
        self.assertEqual(out.lines[1], 'its output %s, the last 20 lines:' % self.output)
        self.assertEqual(out.lines[2:], ['line %d' % i for i in range(10, 30)])
        self.assertEqual(out.facts['by'], RID2)

    def test_its_running_record_is_pending_while_the_gate_lives(self):
        """The record names the gate process (here this one), not the start file's pid (a pinned
        gate's carrier, say): it is waited on, never finished."""
        pid, ctime = result.own_process()
        self.put(self.rid, result.RUNNING, pid=pid, ctime=ctime)
        self.assertEqual(self.answer().code, result.TIMEOUT)
        self.up = False             # the started process (pin's parent) gone, its child runs on
        self.assertEqual(self.answer().code, result.TIMEOUT)
        self.assertEqual(result.read(self.repo.root, 'kit/x')[0]['verdict'], result.RUNNING)
        self.assertEqual(set(self.asked), {(self.GATE_PID, self.CTIME)})
        self.put(self.rid, 'fail', pid=pid, ctime=ctime)  # its final record answers by its id
        self.assertEqual(self.answer().code, G.FAILED)

    def test_its_running_record_whose_process_died_is_finished_error(self):
        dead = dead_process()
        self.put(self.rid, result.RUNNING, pid=dead.pid)
        out = self.answer()
        self.assertEqual(out.code, G.FAILED)
        self.assertTrue(out.lines[0].startswith('RESULT error gate kit/x'), out.lines)
        self.assertEqual(result.read(self.repo.root, 'kit/x')[0]['run_id'], self.rid)

    def test_a_gate_gone_with_no_record_of_its_id_did_not_run(self):
        self.put(RID2, started_at='2000-01-01T00:00:00Z')
        self.up = False
        out = self.answer(wait_s=30)
        self.assertEqual(out.code, G.FAILED)
        self.assertEqual(out.lines[0], 'NOT RUN gate kit/x %s: its process (pid %d) ended, and '
                         'no result record carries its id' % (self.rid, self.GATE_PID))
        self.assertEqual(out.lines[1], 'its output %s, the last 20 lines:' % self.output)

    def test_a_gate_that_ended_between_the_read_and_the_check_is_read_again(self):
        def gone(pid, ctime):
            self.put(self.rid)
            return False
        self.assertEqual(self.answer(alive=gone).code, G.OK)

    def test_a_start_that_saw_no_process_did_not_run(self):
        with open(self.startfile, encoding='utf-8') as f:
            got = json.load(f)
        with open(self.startfile, 'w', encoding='utf-8') as f:
            json.dump(dict(got, pid=None, ctime=None), f)
        out = self.answer(wait_s=30)
        self.assertEqual(out.code, G.FAILED)
        self.assertIn('no gate process was seen after its start', out.lines[0])
        self.assertEqual(self.asked, [])

    def test_it_waits_by_the_clock_given_then_is_pending(self):
        now, slept = [0.0], []

        def sleep(s):
            slept.append(s)
            now[0] += s
        out = self.answer(wait_s=5, poll_s=2, clock=lambda: now[0], sleep=sleep)
        self.assertEqual(out.code, result.TIMEOUT)
        self.assertEqual(slept, [2, 2, 1])

    def test_an_unknown_id_is_usage(self):
        out = detached.gate_result_of('0' * 16, wait_s=0)
        self.assertEqual(out.code, G.USAGE)
        self.assertIn('no gate run %s on this machine' % ('0' * 16), out.lines[0])

    def test_a_start_file_naming_another_run_or_path_is_usage(self):
        with open(self.startfile, encoding='utf-8') as f:
            got = json.load(f)
        for bad in (dict(got, run_id=RID2), dict(got, output=self.output + '.x'),
                    dict(got, branch='kit/other'), dict(got, tip='nope')):
            with open(self.startfile, 'w', encoding='utf-8') as f:
                json.dump(bad, f)
            out = self.answer()
            self.assertEqual(out.code, G.USAGE, bad)
            self.assertIn('does not name run %s' % self.rid, out.lines[0])

    def test_a_malformed_id_is_usage_and_reads_no_folder(self):
        for bad in ('../x', 'a' * 15, 'A' * 16, 'a' * 17, None, '..\\' + 'a' * 16):
            with mock.patch.object(detached.os, 'listdir') as listed, \
                    mock.patch.object(result, 'machine_root') as root:
                out = detached.gate_result_of(bad, wait_s=0)
            self.assertEqual(out.code, G.USAGE, bad)
            self.assertEqual(out.lines, ['USAGE: a run id is 16 lower-case hex digits, not %r'
                                         % (bad,)])
            listed.assert_not_called()
            root.assert_not_called()


@windows_only('the detached start is Windows only')
class RealCarrier(unittest.TestCase):
    """detached.detach for real, on the command's pythonw, carrier and python.exe running a 2 s
    sleep: the process WMI starts is pythonw.exe, the python.exe that runs the program is its
    child, and no process of the tree owns a console window, hidden or shown (a console python.exe
    WMI starts itself has a ConsoleWindowClass window, hidden only by ShowWindow)."""

    def test_the_detached_program_runs_under_the_carrier_with_no_console_window(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, tmp)
        said = os.path.join(tmp, 'said.txt')
        code = ('import os, sys, time; f = open(%r, "w"); f.write("%%d %%s" %% (os.getppid(), '
                'sys.executable)); f.close(); time.sleep(2)' % said)
        argv = detached.command(LAND_PY, [])[:3] + ['-c', code]
        pid, why = detached.detach(argv, tmp, dict(os.environ))
        self.assertIsNotNone(pid, why)
        ctime = process.proc_ctime(pid)
        self.assertIsNotNone(ctime, 'the carrier ended at once')
        names = dict((p, n) for p, _pp, n in process.snapshot())
        self.assertEqual(names.get(pid, '').lower(), 'pythonw.exe')
        seen, end = [], time.monotonic() + HANG_S
        while process.alive(pid, ctime) and time.monotonic() < end:
            tree = {pid} | {p for p, _c in process.descendants(pid, ctime)}
            seen += console_windows_of(tree)
            time.sleep(0.05)
        self.assertFalse(process.alive(pid, ctime), 'the carrier did not end')
        with open(said, encoding='utf-8') as f:
            parent, exe = f.read().split(' ', 1)
        self.assertEqual(int(parent), pid)                      # the carrier started it
        self.assertEqual(os.path.basename(exe).lower(), 'python.exe')
        self.assertEqual(seen, [], 'a console window belonged to the detached start')


if __name__ == '__main__':
    unittest.main()
