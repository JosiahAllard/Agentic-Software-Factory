"""kitlib.hubjobs.linux_vm_sweep: the hub server's sweep of the reference VM, kit-linux-ref
(docs/linux-support-plan.md "Running tests on the reference VM"; docs/hub-push.md "Timed jobs").

  make(sources) -> jobs.Job | None   the job; None off Windows (the VM is a Hyper-V guest)
  SweepJob(run=None)                 its run(ctx): one `tools/linux_vm.py sweep`

Every EVERY_S the job runs `linux_vm.py sweep` (kitlib.tooldeps.linuxvm.sweep) as a child of its
own thread, through kitlib.proc.spawn.run with a limit of linuxvm.SWEEP_LIMIT_S. The sweep stops
the VM when a run that died left it on: the kit started it and no run holds it. Where there is no
VM marker it only stats one file. Outcomes: a "stopped" line is a success, its note the line; any
other exit 0 (nothing to do, skipped) is a Skip with the line; an exit 1 (a Hyper-V call or the
queue read failed) or a child past its limit raises, a failure health counts. The hub's close does
not wait for a sweep running then; the marker rules settle what it left at the next sweep or run.
"""
import subprocess
import sys

from kitlib import kitroot, platform
from kitlib.hubsite import jobs
from kitlib.proc import spawn

NAME = 'linux-vm-sweep'
EVERY_S = 900
LIMIT_S = 360       # kitlib.tooldeps.linuxvm.SWEEP_LIMIT_S (tests/hubjobs: the two agree)


class SweepFailed(Exception):
    """The sweep failed or ran past its limit: its last line, or why."""


def argv():
    return [sys.executable, kitroot.tool('linux_vm'), 'sweep']


def _last(text):
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    return lines[-1] if lines else ''


class SweepJob(object):
    """`run` has subprocess.run's signature (default kitlib.proc.spawn.run; tests pass their own)."""

    def __init__(self, run=None):
        self.run = run or spawn.run

    def __call__(self, ctx):
        try:
            r = self.run(argv(), capture_output=True, encoding='utf-8', errors='replace',
                         stdin=subprocess.DEVNULL, timeout=LIMIT_S)
        except subprocess.TimeoutExpired:
            raise SweepFailed('linux_vm.py sweep did not end within %d s' % LIMIT_S) from None
        line = _last(r.stdout) or _last(r.stderr) or 'no output'
        if r.returncode != 0:
            raise SweepFailed('linux_vm.py sweep exit %d: %s' % (r.returncode, line))
        if 'sweep: stopped' in line:
            return line
        return jobs.Skip(line)


def make(sources):
    if platform.NAME != 'windows':
        return None
    return jobs.Job(NAME, EVERY_S, SweepJob())
