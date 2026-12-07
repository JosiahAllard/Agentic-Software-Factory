"""kitlib.hubjobs.linux_vm_sweep: the job's child argv and limit, and its outcomes, with the child
stood in (no sweep runs)."""
import subprocess
import sys
import threading
import types
import unittest
from unittest import mock

from kitlib import kitroot
from kitlib.hubjobs import linux_vm_sweep as job
from kitlib.hubsite import jobs
from kitlib.tooldeps import linuxvm


class Ctx(object):
    def __init__(self):
        self.stop = threading.Event()
        self.events = []

    def event(self, word, detail=None):
        self.events.append((word, detail))


class FakeRun(object):
    def __init__(self, code=0, out='', err='', raises=None):
        self.code, self.out, self.err, self.raises = code, out, err, raises
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.raises is not None:
            raise self.raises
        return types.SimpleNamespace(returncode=self.code, stdout=self.out, stderr=self.err)


class Job(unittest.TestCase):
    def test_it_runs_the_sweep_tool_with_the_sweeps_limit(self):
        run = FakeRun(out='linux_vm sweep: nothing to do: no VM marker\n')
        job.SweepJob(run)(Ctx())
        argv, kw = run.calls[0]
        self.assertEqual(argv, [sys.executable, kitroot.tool('linux_vm'), 'sweep'])
        self.assertEqual(kw['timeout'], linuxvm.SWEEP_LIMIT_S)
        self.assertEqual(job.LIMIT_S, linuxvm.SWEEP_LIMIT_S)
        self.assertTrue(kw['capture_output'])

    def test_a_stop_is_a_success_whose_note_is_its_line(self):
        line = 'linux_vm sweep: stopped kit-linux-ref: the kit started it and no run holds it'
        got = job.SweepJob(FakeRun(out='linux_vm: the guest did not shut down within 120 s: '
                                       'turned off\n' + line + '\n'))(Ctx())
        self.assertEqual(got, line)

    def test_nothing_to_do_and_a_busy_vm_lock_are_skips(self):
        for line in ('linux_vm sweep: nothing to do: no VM marker',
                     'linux_vm sweep: skipped: a run or a sweep holds the VM lock'):
            with self.subTest(line=line):
                got = job.SweepJob(FakeRun(out=line + '\n'))(Ctx())
                self.assertIsInstance(got, jobs.Skip)
                self.assertEqual(got.note, line)

    def test_exit_1_and_a_child_past_its_limit_are_failures(self):
        with self.assertRaises(job.SweepFailed) as cm:
            job.SweepJob(FakeRun(code=1, out='WARNING: x\nlinux_vm sweep: failed: kit-linux-ref '
                                             'is left as it is\n'))(Ctx())
        self.assertIn('exit 1: linux_vm sweep: failed', str(cm.exception))
        with self.assertRaises(job.SweepFailed) as cm:
            job.SweepJob(FakeRun(raises=subprocess.TimeoutExpired(['python'], 360)))(Ctx())
        self.assertIn('did not end within 360 s', str(cm.exception))

    def test_make_gives_the_job_on_windows_and_none_elsewhere(self):
        with mock.patch.object(job.platform, 'NAME', 'linux'):
            self.assertIsNone(job.make(None))
        with mock.patch.object(job.platform, 'NAME', 'windows'):
            made = job.make(None)
        self.assertEqual((made.name, made.every_s), ('linux-vm-sweep', 900))


if __name__ == '__main__':
    unittest.main()
