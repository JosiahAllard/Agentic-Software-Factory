"""kitlib.gate.detached: the detached start a --submit uses (its command and its start through
the machine lock's detach backend), its environment, the aged-file prune and the output redirect.
The start is a fake, except in RealCarrier, which starts a sleeping python through the carrier and
finds no console window."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from kitlib.gate import detached
from kitlib.lock import detach as lockdetach
from kitlib.lock import run as lockrun
from kitlib.lock import run_held
from kitlib.proc import process
from tests import gitfixture
from tests.lock.test_detach_cli import console_windows_of
from tests.platforms import windows_only

KIT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HANG_S = 600
LAND_PY = os.path.join(KIT_ROOT, 'tools', 'land.py')
CARRIER = os.path.join(KIT_ROOT, 'tools', 'no_window.py')
PYTHONW = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe')
CONSOLE_PY = os.path.join(os.path.dirname(sys.executable), 'python.exe')
RID, RID2 = 'a' * 16, 'b' * 16


class Start(unittest.TestCase):
    """command and detach, the start's two halves."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(gitfixture.rmtree, self.tmp)

    def test_the_command_is_the_carrier_beside_the_tool(self):
        """The machine lock's detach shape (kitlib.lock.detach.command), with no --detached-id:
        the pythonw and python.exe beside the interpreter, the carrier beside the tool."""
        tool = os.path.join(self.tmp, 'export', 'tools', 'land.py')
        py = os.path.join(self.tmp, 'py', 'pythonw.exe')
        self.assertEqual(detached.command(tool, ['-C', 'r', 'b'], python=py),
                         [py, os.path.join(self.tmp, 'export', 'tools', 'no_window.py'),
                          os.path.join(self.tmp, 'py', 'python.exe'), '-B', tool, '-C', 'r', 'b'])
        self.assertEqual(detached.command(LAND_PY, [])[:5],
                         [PYTHONW, CARRIER, CONSOLE_PY, '-B', LAND_PY])

    def test_on_linux_the_command_is_the_python_and_the_tool_and_the_start_its_backend(self):
        """kitlib.platform.linux.detach: no pythonw, no carrier; the start is its trampoline."""
        from kitlib.platform.linux import detach as ld
        tool = os.path.join(self.tmp, 'export', 'tools', 'land.py')
        with mock.patch('kitlib.platform.NAME', 'linux'):
            argv = detached.command(tool, ['-C', 'r', 'b'], python='/usr/bin/python3')
            self.assertEqual(argv, [os.path.abspath('/usr/bin/python3'), '-B', tool,
                                    '-C', 'r', 'b'])
            self.assertEqual(detached.detach(argv, '/w', {}),
                             (None, 'the detached start: python is not a file: %s' % argv[0]))
            with mock.patch.object(ld, 'create', return_value=(4242, None)) as made:
                ok = detached.command(LAND_PY, ['b'], python=sys.executable)
                self.assertEqual(detached.detach(ok, '/w', {'A': '1'}), (4242, None))
            self.assertEqual(made.call_args[0][0], ok)
            self.assertEqual(made.call_args[0][2]['A'], '1')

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
