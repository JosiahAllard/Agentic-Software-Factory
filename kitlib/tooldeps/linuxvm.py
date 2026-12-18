"""kitlib.tooldeps.linuxvm: a test run on the reference VM, the Hyper-V guest kit-linux-ref, and the
sweep that stops it after a run that died (docs/linux-support-plan.md "Running tests on the
reference VM"; tools/linux_vm.py is the entry point).

  run(worktree, repo, slug, command, rev=None, say=None, ...) -> exit code
        books the machine lock (kind test, resource vm:kit-linux-ref, waiting BOOK_WAIT_S), starts
        the VM when it is off, syncs `rev` (default HEAD) into ~/kit-runs/<slug> on it by
        `git archive | ssh tar` and one git commit of it there (a work tree), runs `command` there
        and the containment probe, collects
        (removes the folder; a pmkit-* unit or a kitvm python3 process is a LEFT BEHIND line),
        stops the VM when this kit started it and no other run holds or waits for it, then lets
        the slot go. The exit code is the command's, or one of the codes below.
  sweep(say=None, ...) -> 0 or 1
        stops the VM when this kit started it (the marker is valid) and no run holds it (held or
        bg; waiters are not counted); one line: stopped, nothing to do, or skipped
  others(store, own_ids=(), waiting=True) -> [run id]
        the live queue entries, but own_ids, that hold vm:kit-linux-ref (and wait for it when
        `waiting`); kitlib.lock.queue.QueueUnreadable passes through
  HyperV(name=VM, run=None)   kitlib.platform.windows.hyperv on one VM, with kitlib.proc.spawn.run
  Guest(slot, key=None)       the ssh and git children of a run, in the slot's job

Exit codes of run: the command's own (last line `linux_vm: the command exited N`); 2 usage (a bad
slug or rev); EXIT_VM (3) when the VM could not be used and nothing ran (off Windows, a Hyper-V
refusal, a Get-VM or Start-VM that did not answer within HV_S, a VM neither Off nor Running, ssh
not ready within READY_S, the marker not written, the sync failed, the VM lock not had in time);
the lock's own refusal codes (6, 8, 10, 11, 12) as they are, but its 1 and 2, which become
EXIT_LOCK (4), as kitlib.maintlint.slot does; 1 when the machine lock stopped the run.

The marker <lock store>/vm/kit-linux-ref.json, {state: starting|started, run, at, boot}, says the
kit started the VM; boot is the VM's start time (now - its uptime). Every power change and marker
change is made under the VM lock <lock store>/vm/kit-linux-ref.lock (kitlib.fs.writelock): a run
waits VM_LOCK_WAIT_S for it, the sweep does not wait. The rules (settle): a "started" marker is
valid while the VM runs and its boot is within BOOT_SLACK_S of the VM's; a "starting" one (its
writer died or failed between the write and the completion) is the kit's when the VM runs with a
boot no earlier than `at` - BOOT_SLACK_S and no later than `at` + HV_S + BOOT_SLACK_S (completed
then), the owner's when it runs with another boot (removed), gone when the VM is off (removed),
and kept for any other state. No marker, or one that does not match, is the owner's VM: never
stopped. A queue that cannot be read always means "do not stop".

Nothing here prints or exits: `say(line)` is the caller's.
"""
import json
import os
import re
import shlex
import subprocess
import tempfile
import time

from kitlib import platform
from kitlib.fs import atomic, writelock
from kitlib.git import cmd as gitcmd
from kitlib.git import refs
from kitlib.lock import queue
from kitlib.lock import run as lockrun
from kitlib.lock.store import EXIT_FAIL, EXIT_TIMEOUT, EXIT_USAGE, LockError, Store
from kitlib.platform.windows import hyperv
from kitlib.proc import spawn

VM = 'kit-linux-ref'
RESOURCE = 'vm:' + VM
KIND = 'test'
USER = 'kitvm'
KEY_NAME = 'kit-linux-ref_ed25519'          # under ~/.ssh
BOOK_WAIT_S = 3600      # the longest wait for the machine lock's slot
HV_S = 30               # each Get-VM, Start-VM and neighbor read
STOP_S = 120            # the guest shutdown (Stop-VM -Force)
TURNOFF_S = 60          # the power cut after a shutdown that did not finish (Stop-VM -TurnOff)
STOP_LONGEST_S = HV_S + STOP_S + HV_S + TURNOFF_S + HV_S    # 270: a stop under the VM lock
VM_LOCK_WAIT_S = STOP_LONGEST_S + 60    # 330: a run's wait for the VM lock covers a sweep's hold
SWEEP_LIMIT_S = STOP_LONGEST_S + 90     # 360: the hub job's limit on one sweep
READY_S = 180           # ssh answering after a start
POLL_S = 5              # between two ssh tries
CONNECT_S = 5           # ssh's ConnectTimeout
PROBE_S = CONNECT_S + 15    # one `ssh ... true`
SYNC_S = 600            # the git archive | ssh tar and git commit
COLLECT_S = 60          # the collect's one ssh
BOOT_SLACK_S = 120
LOCK_PAUSE_S = 0.5      # between two tries of a busy VM lock
EXIT_VM = 3
EXIT_LOCK = 4
CANCELLED = 1           # the machine lock stopped the run (Slot.wait's code for it)

SLUG = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
SSH_REFUSED = ('Permission denied', 'Host key verification failed')
PROBE_LINE = 'python3 -c "from kitlib.platform.linux import contain; print(contain.probe().text)"'
HV_CAUSES = 'not in Hyper-V Administrators, Hyper-V off, or no VM of that name'
_SHORT = 240


class HyperV(object):
    """kitlib.platform.windows.hyperv's four calls on VM `name`, each run through `run` (default
    kitlib.proc.spawn.run: no console window). A test hands run() and sweep() its own object with
    the same four methods."""

    def __init__(self, name=VM, run=None):
        self.name, self.run = name, run or spawn.run

    def state(self, timeout):
        return hyperv.state(self.name, self.run, timeout)

    def start(self, timeout):
        hyperv.start(self.name, self.run, timeout)

    def stop(self, timeout, turn_off=False):
        hyperv.stop(self.name, self.run, timeout, turn_off=turn_off)

    def ipv4(self, timeout):
        return hyperv.ipv4(self.name, self.run, timeout)


def _text(data):
    return (data or b'').decode('utf-8', 'replace')


def _short(text):
    one = ' '.join(line.strip() for line in (text or '').splitlines() if line.strip())
    return one[:_SHORT]


def sync_remote(slug, sha):
    """Extract the archive, then commit it as a work tree (`add -Af`: git archive ignores
    .gitignore, so the commit must too)."""
    return ('rm -rf ~/kit-runs/{0} && mkdir -p ~/kit-runs/{0} && tar -xf - -C ~/kit-runs/{0} '
            '&& cd ~/kit-runs/{0} && git init -q && git add -Af && git -c user.name=kit '
            '-c user.email=kit@localhost.invalid commit -q -m {1}'.format(slug, sha[:12]))


def command_remote(slug, words):
    """The remote shell text of a run: each word of `words` is one word there (shlex.join); the
    containment probe runs after it, and the command's exit code is the shell's. It runs from
    `bash -s` stdin (Guest.command), so it stays one top-level list with nothing after it: the
    command then cannot read the rest of the script."""
    return ('cd ~/kit-runs/%s && { %s; rc=$?; echo "linux_vm: the containment probe:"; %s; '
            'exit $rc; }' % (slug, shlex.join(list(words)), PROBE_LINE))


def collect_remote(slug):
    # '[p]ython3': the pattern does not match the remote shell's own command line, which holds it
    return ("rm -rf ~/kit-runs/%s; systemctl --user list-units --all --no-legend 'pmkit-*'; "
            "pgrep -u %s -af '[p]ython3'" % (slug, USER))


class Guest(object):
    """The ssh and git children of a run: each is started in the slot's job (Slot.start) and
    watched by Slot.wait, so a stop of the run ends it ('cancelled'). Slot.start's OSError passes
    through. A timed wait that runs out ends the job's tree ('timeout'): nothing else runs in it
    then."""

    def __init__(self, slot, key=None):
        self.slot = slot
        self.key = key or os.path.join(os.path.expanduser('~'), '.ssh', KEY_NAME)

    def ssh(self, ip, remote):
        return ['ssh', '-o', 'HostKeyAlias=%s' % VM, '-o', 'StrictHostKeyChecking=yes',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=%d' % CONNECT_S, '-i', self.key,
                '%s@%s' % (USER, ip), remote]

    def _call(self, argv, timeout):
        """(code, how, stdout, stderr) of argv, its output in temporary files."""
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            p = self.slot.start(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
            code, how = self.slot.wait(p, timeout=timeout)
            out.seek(0)
            err.seek(0)
            return code, how, _text(out.read()), _text(err.read())

    def probe(self, ip):
        """(code, how, stderr) of `ssh ... true`."""
        code, how, _out, err = self._call(self.ssh(ip, 'true'), PROBE_S)
        return code, how, err

    def sync(self, worktree, sha, ip, slug):
        """(ok, how, why): `git archive sha` in worktree piped into tar in ~/kit-runs/<slug>."""
        args = ['archive', '--format=tar', sha]
        env = gitcmd.child_env(gitcmd.scrubbed_env(self.slot.env), args)
        with tempfile.TemporaryFile() as gerr, tempfile.TemporaryFile() as serr:
            git = self.slot.start(['git'] + args, cwd=worktree, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=gerr)
            try:
                tar = self.slot.start(self.ssh(ip, sync_remote(slug, sha)), stdin=git.stdout,
                                      stdout=subprocess.DEVNULL, stderr=serr)
            except BaseException:
                git.kill()
                git.wait()
                raise
            finally:
                git.stdout.close()          # tar holds the pipe now: git sees it end with tar
            code, how = self.slot.wait(tar, timeout=SYNC_S)
            if how != 'done':
                return False, how, ('it did not end within %d s' % SYNC_S if how == 'timeout'
                                    else how)
            gcode, ghow = self.slot.wait(git, timeout=HV_S)
            gerr.seek(0)
            serr.seek(0)
            if gcode != 0:
                return False, ghow, 'git archive %s: %s' % (
                    'did not end' if gcode is None else 'exit %d' % gcode,
                    _short(_text(gerr.read())) or 'no message')
            if code != 0:
                return False, how, 'ssh tar exit %d: %s' % (code, _short(_text(serr.read()))
                                                            or 'no message')
            return True, how, ''

    def command(self, ip, slug, words):
        """(code, how) of the command, its output this process's own, untimed. The script goes to
        `bash -s` over ssh's stdin: an ssh argument is cut at about 8k characters by Git's ssh."""
        with tempfile.TemporaryFile() as script:
            script.write(command_remote(slug, words).encode('utf-8'))
            script.seek(0)
            p = self.slot.start(self.ssh(ip, 'bash -s'), stdin=script)
            return self.slot.wait(p)

    def collect(self, ip, slug):
        """(code, how, stdout, stderr) of the collect."""
        return self._call(self.ssh(ip, collect_remote(slug)), COLLECT_S)


class _Stop(Exception):
    """The run ends early: `code` and `how` go to the release, `line` is the last line."""

    def __init__(self, code, how, line):
        Exception.__init__(self, line)
        self.code, self.how, self.line = code, how, line


def marker_path(store):
    return store.path('vm', VM + '.json')


def lock_path(store):
    return store.path('vm', VM + '.lock')


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def read_marker(path):
    """(there, marker): marker None when the file is there but cannot be read or is not a marker."""
    try:
        with open(path, encoding='utf-8') as fh:
            text = fh.read()
    except FileNotFoundError:
        return False, None
    except OSError:
        return True, None
    try:
        m = json.loads(text)
    except ValueError:
        return True, None
    if (not isinstance(m, dict) or m.get('state') not in ('starting', 'started')
            or not _num(m.get('at')) or (m['state'] == 'started' and not _num(m.get('boot')))):
        return True, None
    return True, m


def _write(path, marker):
    atomic.write_text(path, json.dumps(marker, sort_keys=True) + '\n', makedirs=True)


def _remove(path, say):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        say('WARNING: the VM marker %s could not be removed: %s' % (path, e))


def settle(store, st, now, say):
    """The marker rules (module doc) for VM state `st`, under the VM lock: True when the marker
    says the kit started the running VM. A stale marker is removed; a "starting" one the kit's is
    completed (a failed completion is a WARNING: the marker stays "starting", which the next
    holder reads the same way)."""
    path = marker_path(store)
    there, m = read_marker(path)
    if not there:
        return False
    running, off = st['state'] == 'Running', st['state'] == 'Off'
    boot = now - st['uptime_s']
    if m is not None and m['state'] == 'starting' and running:
        if m['at'] - BOOT_SLACK_S <= boot <= m['at'] + HV_S + BOOT_SLACK_S:
            try:
                _write(path, dict(m, state='started', boot=boot))
            except OSError as e:
                say('WARNING: the VM marker %s could not be completed: %s' % (path, e))
            return True
    elif m is not None and m['state'] == 'started' and running:
        if abs(boot - m['boot']) <= BOOT_SLACK_S:
            return True
    if running or off:
        _remove(path, say)
    return False


def others(store, own_ids=(), waiting=True):
    states = ('held', 'bg') + (('waiting',) if waiting else ())
    return [e['id'] for e in queue.live(store)['entries']
            if e['state'] in states and queue.entry_resource(e) == RESOURCE
            and e['id'] not in own_ids]


def own_ids(slot):
    """The queue entry that is this booking's own: its slot's id, never its parent's. A nested
    slot with no run of its own (Slot.nested) carries its parent's id and has no entry: nothing
    is left out, so the parent's hold on the resource keeps the VM on."""
    if getattr(slot, 'nested', False) or slot.id is None:
        return set()
    return {slot.id}


def _stop(store, hv, say):
    """Stop the VM, under the VM lock: a guest shutdown for STOP_S, then, not Off, a power cut.
    True when it is Off (the marker removed); else a WARNING line and the marker kept."""
    what = 'Stop-VM'
    try:
        try:
            hv.stop(STOP_S)
        except subprocess.TimeoutExpired:
            pass                            # read the state: Hyper-V may still be shutting down
        what = 'Get-VM'
        st = hv.state(HV_S)
        if st['state'] != 'Off':
            what = 'Stop-VM -TurnOff'
            hv.stop(TURNOFF_S, turn_off=True)
            say('linux_vm: the guest did not shut down within %d s: turned off' % STOP_S)
            what = 'Get-VM'
            st = hv.state(HV_S)
    except subprocess.TimeoutExpired as e:
        say('WARNING: %s did not answer within %s s: %s may still be on; the marker is kept for '
            'the sweep or the next run' % (what, e.timeout, VM))
        return False
    except OSError as e:
        say('WARNING: Hyper-V refused %s on %s: %s; the marker is kept for the sweep or the next '
            'run' % (what, VM, _short(str(e))))
        return False
    if st['state'] != 'Off':
        say('WARNING: %s is %s after the turn-off; the marker is kept for the sweep or the next '
            'run' % (VM, st['state']))
        return False
    _remove(marker_path(store), say)
    return True


def _power_down(store, hv, own, waiting, clock, say):
    """Under the VM lock: stop the VM when the marker is valid and others() is empty. 'none' (no
    marker), 'owner' (the VM is not the kit's to stop), 'left' (another run holds or waits for
    it), 'stopped' or 'failed' (a WARNING line said why)."""
    if not read_marker(marker_path(store))[0]:
        return 'none'
    try:
        st = hv.state(HV_S)
    except subprocess.TimeoutExpired:
        say('WARNING: Get-VM did not answer within %d s: %s is left as it is, the marker kept'
            % (HV_S, VM))
        return 'failed'
    except OSError as e:
        say('WARNING: Hyper-V refused Get-VM %s (%s): %s; it is left as it is, the marker kept'
            % (VM, HV_CAUSES, _short(str(e))))
        return 'failed'
    if not settle(store, st, clock(), say):
        return 'owner'
    try:
        holders = others(store, own, waiting)
    except OSError as e:                    # QueueUnreadable is one
        say('WARNING: the machine lock queue could not be read (%s): %s is left on, the marker '
            'kept' % (_short(str(e)), VM))
        return 'failed'
    if holders:
        say('linux_vm: %s is left on: run %s %s it' % (
            VM, ', '.join(sorted(holders)), 'holds or waits for' if waiting else 'holds'))
        return 'left'
    return 'stopped' if _stop(store, hv, say) else 'failed'


def _end(store, hv, own, clock, say, who):
    """A run's end (it holds the resource still): no marker, nothing (not even the VM lock);
    else the power-down, counting waiters. Every failure is a WARNING line."""
    if not os.path.exists(marker_path(store)):
        return
    try:
        with writelock.locked(lock_path(store), VM_LOCK_WAIT_S, who, pause=LOCK_PAUSE_S):
            outcome = _power_down(store, hv, own, True, clock, say)
    except writelock.WriteLockError as e:
        say('WARNING: the VM lock: %s; %s is left as it is, the marker kept' % (e, VM))
        return
    if outcome == 'stopped':
        say('linux_vm: %s stopped (the kit started it)' % VM)


def _ready(store, hv, rid, clock, say):
    """Rule 5 under the VM lock: None when the VM runs; else raises _Stop (exit EXIT_VM)."""
    try:
        with writelock.locked(lock_path(store), VM_LOCK_WAIT_S, 'linux_vm run %s: ready' % rid,
                              pause=LOCK_PAUSE_S):
            _ready_held(store, hv, rid, clock, say)
    except writelock.Busy as e:
        raise _Stop(EXIT_VM, 'done', 'FAILED: the VM lock was not had within %d s (%s); nothing '
                                     'was run' % (VM_LOCK_WAIT_S, e.holder)) from None
    except writelock.WriteLockError as e:
        raise _Stop(EXIT_VM, 'done', 'FAILED: the VM lock: %s; nothing was run' % e) from None


def _refused(what, e):
    if isinstance(e, hyperv.HyperVError):
        return _Stop(EXIT_VM, 'done', 'REFUSED: Hyper-V refused %s %s (%s): %s; nothing was run'
                     % (what, VM, HV_CAUSES, _short(str(e))))
    return _Stop(EXIT_VM, 'done', 'FAILED: %s %s could not be run: %s; nothing was run'
                 % (what, VM, e))


def _ready_held(store, hv, rid, clock, say):
    try:
        st = hv.state(HV_S)
    except subprocess.TimeoutExpired:
        raise _Stop(EXIT_VM, 'done', 'FAILED: Get-VM did not answer within %d s; nothing was run '
                                     'and the VM was not touched' % HV_S) from None
    except OSError as e:
        raise _refused('Get-VM', e) from None
    now = clock()
    if st['state'] == 'Running':
        mine = settle(store, st, now, say)
        say('linux_vm: %s is running, %s' % (VM, 'started by the kit' if mine else
                                             'not started by the kit: it is left on after the run'))
        return
    if st['state'] != 'Off':
        raise _Stop(EXIT_VM, 'done', 'REFUSED: %s is %s: resume or shut it down first; nothing '
                                     'was run and the VM was not touched' % (VM, st['state']))
    path = marker_path(store)
    try:
        _write(path, {'state': 'starting', 'run': rid, 'at': now})
    except OSError as e:
        raise _Stop(EXIT_VM, 'done', 'FAILED: the VM marker %s could not be written (%s); the VM '
                                     'was not started and nothing was run' % (path, e)) from None
    try:
        hv.start(HV_S)
    except subprocess.TimeoutExpired:
        raise _Stop(EXIT_VM, 'done', 'FAILED: Start-VM did not answer within %d s; the "starting"'
                                     ' marker is kept for the next holder of the VM lock to '
                                     'settle; nothing was run' % HV_S) from None
    except OSError as e:
        _remove(path, say)
        raise _refused('Start-VM', e) from None
    try:
        st = hv.state(HV_S)
        if st['state'] != 'Running':
            raise OSError('it is %s after Start-VM' % st['state'])
        _write(path, {'state': 'started', 'run': rid, 'at': now, 'boot': clock() - st['uptime_s']})
    except (OSError, subprocess.TimeoutExpired) as e:
        say('linux_vm: the start of %s could not be recorded (%s): it is stopped again' % (VM, e))
        _stop(store, hv, say)
        raise _Stop(EXIT_VM, 'done', 'FAILED: the start of %s could not be recorded: %s; nothing '
                                     'was run' % (VM, e)) from None
    say('linux_vm: %s was off: started it; it is stopped after the run' % VM)


def _cancelled(rid):
    return _Stop(CANCELLED, 'cancelled', 'linux_vm: the machine lock stopped run %s: the run was '
                                         'ended (exit %d)' % (rid, CANCELLED))


def _wait_ssh(c):
    """The first IP that answers `ssh ... true`, polled every POLL_S for READY_S."""
    deadline = c.clock() + READY_S
    last = 'no try yet'
    while True:
        try:
            ips = c.hv.ipv4(HV_S)
            if not ips:
                last = 'Hyper-V gives no IPv4 address for it yet'
        except subprocess.TimeoutExpired:
            ips, last = [], 'the address read did not answer within %d s' % HV_S
        except OSError as e:
            ips, last = [], 'the address read failed: %s' % _short(str(e))
        for ip in ips:
            try:
                code, how, err = c.guest.probe(ip)
            except (OSError, LockError) as e:
                raise _Stop(EXIT_VM, 'done', 'FAILED: ssh could not be started: %s; nothing was '
                                             'run' % e) from None
            if how == 'cancelled':
                raise _cancelled(c.slot.id)
            if how == 'done' and code == 0:
                return ip
            if any(s in err for s in SSH_REFUSED):
                raise _Stop(EXIT_VM, 'done', 'FAILED: ssh %s@%s refused the key or the host key '
                                             '(%s); nothing was run' % (USER, ip, _short(err)))
            last = '%s: %s' % (ip, _short(err) or ('no answer within %d s' % PROBE_S
                                                   if how == 'timeout' else 'ssh exit %s' % code))
        if c.clock() >= deadline:
            raise _Stop(EXIT_VM, 'done', 'FAILED: %s did not answer ssh within %d s (last: %s); '
                                         'nothing was run' % (VM, READY_S, last))
        if c.slot.stop_asked():
            raise _cancelled(c.slot.id)
        c.sleep(POLL_S)


def _collect(c, ip):
    try:
        code, how, out, err = c.guest.collect(ip, c.slug)
    except (OSError, LockError) as e:
        c.say('WARNING: the collect could not start ssh: %s; ~/kit-runs/%s may be left on the VM'
              % (e, c.slug))
        return
    if how != 'done' or code == 255:
        c.say('WARNING: the collect did not finish (%s); ~/kit-runs/%s may be left on the VM'
              % (_short(err) or how, c.slug))
        return
    for line in out.splitlines():
        if line.strip():
            c.say('LEFT BEHIND: %s' % line.strip())
    for line in err.splitlines():
        if line.strip():
            c.say('WARNING: the collect: %s' % line.strip())


def _held(c):
    """The run inside its slot: (exit code, how, last line); _Stop when it ends early."""
    _ready(c.store, c.hv, c.slot.id, c.clock, c.say)
    ip = _wait_ssh(c)
    try:
        ok, how, why = c.guest.sync(c.worktree, c.sha, ip, c.slug)
    except (OSError, LockError) as e:
        raise _Stop(EXIT_VM, 'done', 'FAILED: the sync could not start: %s; nothing was run'
                    % e) from None
    if how == 'cancelled':
        raise _cancelled(c.slot.id)
    if not ok:
        raise _Stop(EXIT_VM, 'done', 'FAILED: the sync of %s into ~/kit-runs/%s failed: %s; '
                                     'nothing was run' % (c.sha[:12], c.slug, why))
    c.say('linux_vm: %s synced into ~/kit-runs/%s on %s; running the command'
          % (c.sha[:12], c.slug, VM))
    try:
        code, how = c.guest.command(ip, c.slug, c.command)
    except (OSError, LockError) as e:
        raise _Stop(EXIT_VM, 'done', 'FAILED: ssh could not be started: %s; nothing was run'
                    % e) from None
    if how == 'cancelled':
        raise _cancelled(c.slot.id)
    _collect(c, ip)
    return code, how, 'linux_vm: the command exited %d' % code


def _on_windows():
    """True on Windows (kitlib.platform.NAME): the VM is a Hyper-V guest of a Windows host."""
    return platform.NAME == 'windows'


class _Run(object):
    def __init__(self, **kw):
        self.__dict__.update(kw)


def run(worktree, repo, slug, command, rev=None, say=None, store=None, hv=None, book=None,
        guest=None, clock=time.time, sleep=time.sleep):
    """One run (module doc); its exit code. store, hv, book and guest (a factory of the slot)
    default to the machine's lock store, HyperV(), kitlib.lock.run.book and Guest."""
    say = say or (lambda line: None)
    if not _on_windows():
        say('REFUSED: the reference VM is a Hyper-V guest: run this on its Windows host; nothing '
            'was run')
        return EXIT_VM
    if not SLUG.match(slug or ''):
        say('usage: --slug %r: letters, digits, ".", "_" and "-", starting with a letter or a '
            'digit' % (slug,))
        return EXIT_USAGE
    if not command:
        say('usage: no command after --')
        return EXIT_USAGE
    sha, why = refs.resolve(rev or 'HEAD', worktree)
    if not sha:
        say('usage: --rev %s in %s: %s' % (rev or 'HEAD', worktree, why))
        return EXIT_USAGE
    store = store or Store(say=say)
    hv = hv or HyperV()
    try:
        slot = (book or lockrun.book)(
            KIND, repo, slug, wait_s=BOOK_WAIT_S, store=store, resource=RESOURCE,
            cmd=['linux_vm.py', 'run', '--'] + list(command),
            note='%s on the reference VM %s' % (sha[:12], VM))
    except LockError as e:
        say('REFUSED: the machine lock gave %s no slot%s (lock exit %d: %s); nothing was run and '
            'the VM was not touched' % (RESOURCE, ' within %d min' % (BOOK_WAIT_S // 60)
                                        if e.code == EXIT_TIMEOUT else '', e.code, e.message))
        return EXIT_LOCK if e.code in (EXIT_FAIL, EXIT_USAGE) else e.code
    c = _Run(store=store, hv=hv, slot=slot, guest=(guest or Guest)(slot), worktree=worktree,
             sha=sha, slug=slug, command=list(command), clock=clock, sleep=sleep, say=say)
    with slot:
        try:
            code, how, line = _held(c)
        except _Stop as s:
            code, how, line = s.code, s.how, s.line
        finally:
            _end(store, hv, own_ids(slot), clock, say, 'linux_vm run %s: end' % slot.id)
        slot.release(code, how)
    say(line)
    return code


def sweep(say=None, store=None, hv=None, clock=time.time):
    """The sweep (module doc): 0 with one line (stopped, nothing to do, skipped), 1 when a call
    failed (a WARNING line, then the last line)."""
    say = say or (lambda line: None)
    if not _on_windows():
        say('linux_vm sweep: nothing to do: the reference VM is a Hyper-V guest of a Windows host')
        return 0
    store = store or Store()
    if not os.path.exists(marker_path(store)):
        say('linux_vm sweep: nothing to do: no VM marker')
        return 0
    try:
        with writelock.locked(lock_path(store), 0, 'linux_vm sweep', pause=LOCK_PAUSE_S):
            outcome = _power_down(store, hv or HyperV(), (), False, clock, say)
    except writelock.Busy:
        say('linux_vm sweep: skipped: a run or a sweep holds the VM lock')
        return 0
    except writelock.WriteLockError as e:
        say('linux_vm sweep: failed: the VM lock: %s' % e)
        return 1
    if outcome == 'stopped':
        say('linux_vm sweep: stopped %s: the kit started it and no run holds it' % VM)
        return 0
    if outcome == 'failed':
        say('linux_vm sweep: failed: %s is left as it is' % VM)
        return 1
    say({'none': 'linux_vm sweep: nothing to do: no VM marker',
         'owner': 'linux_vm sweep: nothing to do: %s was not started by the kit' % VM,
         'left': 'linux_vm sweep: nothing to do: a run holds %s' % VM}[outcome])
    return 0
