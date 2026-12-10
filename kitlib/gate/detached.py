"""A kit tool started detached and windowless, and the files it leaves in the result folder: the
pieces a submitted landing (kitlib.landing.submit) starts its landing with, below the landing so
the gate can start a tool the same way.

  command          the detached tool's argv (kitlib.lock.detach.tool_command)
  detach           start that argv detached and windowless (kitlib.lock.detach.create)
  base_env         the detached tool's environment, before what its caller adds
  prune_aged       delete a run's files older than KEEP_S, sparing the runs still going
  redirect_output  the detached tool's stdout and stderr, appended to its output file
  start_gate       a branch gate of a worktree, started detached with its run id (gate.py
                   --run-id) and output file (gate.py --output); its start file names both
  gate_result_of   that gate's answer, found by its run id alone, within RESULT_WAIT_S

The start itself is kitlib.landing.submit's module docstring's: the carrier, WMI, the pid. A
run's id is result.RUN_ID's form, made by result.new_run_id. Files a detached gate leaves in the
worktree's result folder (docs/gate-records.md "Result record"): <stem>.<run_id>.gate.start, the
start file (START_EXT), and <stem>.<run_id>.gate.log, the gate's output (LOG_EXT), both pruned
after KEEP_S by the next start. Nothing here prints or exits.
"""
import json
import os
import sys
import time

from kitlib import gate as G
from kitlib.fs import atomic
from kitlib.gate import result
from kitlib.git import refs, repo
from kitlib.lock import detach as lockdetach
from kitlib.lock import run as lockrun
from kitlib.lock import run_held
from kitlib.proc import process
from kitlib.records import gate_ok

START_TIMEOUT_S = 60
START_EXT = '.gate.start'
LOG_EXT = '.gate.log'
START_SCHEMA = 1
# gate_result_of: how long one call waits for a final record, and the most output lines it gives.
RESULT_WAIT_S = 10.0
TAIL_MAX = 20
# How old a finished submission's payload and output are before prune deletes them: 14 days, 14
# times the longest a landing may wait for its turn ("landing".wait_s at most 86400 s,
# kitlib/config/schema.py), so the age alone never reaches a landing still queued; prune also
# keeps every run a land record has running whatever its age.
KEEP_S = 14 * 86400


def command(tool_file, args, python=None):
    """The detached tool's argv (kitlib.lock.detach.tool_command): the pythonw.exe beside `python`
    (default: this interpreter), the carrier beside `tool_file`, the python.exe beside `python`,
    then `-B tool_file` and `args`; on Linux `python -B tool_file args`. kitlib.lock.detach
    .command's shape, without the lock's --detached-id."""
    return lockdetach.tool_command(python or sys.executable, tool_file, args)


def detach(argv, cwd, env, run=None, timeout=START_TIMEOUT_S):
    """Start `command`'s argv detached and windowless (kitlib.lock.detach.create): (the carrier's
    pid, None), or (None, why), with nothing started when its pythonw.exe, carrier or python.exe
    is not a file. run: the tests' stand-in for spawn.run."""
    why = lockdetach.missing(argv)
    if why:
        return None, 'the detached start: %s' % why
    pid, why = lockdetach.create(argv, cwd, env, run=run, timeout=timeout)
    if pid is None:
        return None, 'the detached start %s' % ' '.join(why.split())
    return pid, None


def base_env(environ=None):
    """The detached tool's environment: this one, without MACHINE_LOCK_RUN, with this process's
    ancestry in MACHINE_LOCK_ORIGIN and its output in UTF-8."""
    env = dict(os.environ if environ is None else environ)
    env.pop(run_held.NEST_ENV, None)
    env[run_held.ORIGIN_ENV] = lockrun.origin_value()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUNBUFFERED'] = '1'
    return env


def prune_aged(folder, exts, keep_ids, keep_s=KEEP_S, now=None):
    """Delete the files in `folder` named `<stem>.<run_id><ext>`, `ext` one of `exts` and `run_id`
    16 hex (result.RUN_ID), modified more than `keep_s` seconds before `now` (default: the time
    now), whose run_id is not in `keep_ids` (the runs still going). A file that cannot be deleted
    (in use: a detached tool holds its output open) is left. The paths deleted; never raises."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    now = time.time() if now is None else now
    gone = []
    for name in names:
        ext = next((e for e in exts if name.endswith(e)), None)
        if ext is None:
            continue
        rid = name[:-len(ext)].rsplit('.', 1)[-1]
        if not result.RUN_ID.fullmatch(rid) or rid in keep_ids:
            continue
        path = os.path.join(folder, name)
        try:
            if now - os.path.getmtime(path) <= keep_s:
                continue
            os.remove(path)
        except OSError:
            continue
        gone.append(path)
    return gone


def redirect_output(path):
    """This process's stdout and stderr, and the standard handles the programs it starts inherit,
    appended to `path` (line-buffered UTF-8). The stream; OSError when `path` cannot be opened."""
    stream = open(path, 'a', encoding='utf-8', buffering=1, newline='\n')
    for fd in (1, 2):
        try:
            os.dup2(stream.fileno(), fd)
        except OSError:
            pass
    sys.stdout = sys.stderr = stream
    return stream


def _gate_files(folder, branch, run_id):
    stem = '%s.%s' % (result.file_stem(branch), run_id)
    return os.path.join(folder, stem + START_EXT), os.path.join(folder, stem + LOG_EXT)


def _started(carrier, wrapper_of=None):
    """(pid, ctime) of the gate the carrier `carrier` started (kitlib.lock.detach.wrapper_pid: on
    Linux the run itself), else of the carrier, as landing.submit's claim watches it; (None, None)
    when neither can be seen any more."""
    try:
        pid = (wrapper_of or lockdetach.wrapper_pid)(carrier)
    except Exception:       # noqa: BLE001 - the carrier still names the start
        pid = None
    for p in (pid, carrier):
        if p is None:
            continue
        try:
            ctime = process.proc_ctime(p)
        except Exception:   # noqa: BLE001 - not seen
            ctime = None
        if ctime is not None:
            return p, ctime
    return None, None


def _running_gate_ids(folder):
    ids = set()
    try:
        names = os.listdir(folder)
    except OSError:
        return ids
    for name in names:
        if name.endswith('.gate.json'):
            rec, _ = result.read_path(os.path.join(folder, name))
            if isinstance(rec, dict) and rec.get('verdict') in (None, result.RUNNING):
                ids.add(rec.get('run_id'))
    return ids


def start_gate(worktree, gate_tool, environ=None, detach_fn=None, wrapper_of=None, lease=None):
    """Start the branch gate of the worktree `worktree` detached: `gate_tool` (<kit>/tools/gate.py)
    with `-C <top> --run-id <id> --output <stem>.<id>.gate.log`, the id a new one
    (result.new_run_id), so the gate's result records carry it (runner.branch_gate). Then write
    the start file `<stem>.<id>.gate.start` in the worktree's result folder (checkout, branch,
    tip, run_id, started_at, the started process's pid and ctime: _started, and output), and
    prune old start files and logs (prune_aged, sparing the gates still running). No gate
    options: the default diff-selected gate. The export a pinned gate.py runs from is leased to
    the carrier and the gate (`lease`, default pin.lease_child). An Outcome: OK, `STARTED gate
    <branch> at <tip10>: run <id>`, facts run_id, output, start and pid; USAGE for a folder that
    is not a checkout on a branch; REFUSED, with no start file, when there is no result folder or
    the start fails. `detach_fn`, `wrapper_of`: the tests' stand-ins."""
    top, why = repo.toplevel(worktree)
    if not top:
        return G.Outcome(G.USAGE, ['USAGE: %s is not a checkout: %s' % (worktree, why)])
    branch, _ = refs.current_branch(top)
    tip, _ = refs.head(top)
    if not branch or not refs.is_sha(tip or ''):
        return G.Outcome(G.USAGE, ['USAGE: %s is not on a branch: a gate on a detached HEAD '
                                   'writes no result record to answer by' % top])
    try:
        folder = result.result_dir(top)
        os.makedirs(folder, exist_ok=True)
    except (OSError, result.ResultError) as e:
        return G.Outcome(G.REFUSED, ['REFUSED: the gate of %s: no result folder: %s; nothing was '
                                     'started' % (branch, e)])
    run_id = result.new_run_id()
    start, output = _gate_files(folder, branch, run_id)
    started_at = gate_ok.utc()      # before the start: the gate's own records start no earlier
    env = base_env(environ)
    argv = command(gate_tool, ['-C', top, '--run-id', run_id, '--output', output])
    carrier, why = (detach_fn or detach)(argv, top, env)
    if carrier is None:
        return G.Outcome(G.REFUSED, ['REFUSED: the gate of %s could not be started: %s' % (
            branch, why)])
    pid, ctime = _started(carrier, wrapper_of)
    if lease is None:
        from kitlib.gate import pin     # late: pin is the tools' entry pinning, not needed above
        lease = pin.lease_child
    for p in {carrier, pid} - {None}:
        try:
            lease(gate_tool, p, env)
        except OSError:     # the gate runs; a later pin may prune its export under it
            pass
    facts = dict(run_id=run_id, output=output, start=start, pid=pid)
    try:
        atomic.write_text(start, json.dumps({
            'schema': START_SCHEMA, 'run_id': run_id, 'checkout': top, 'branch': branch,
            'tip': tip, 'started_at': started_at, 'pid': pid, 'ctime': ctime,
            'output': output}, sort_keys=True, indent=1) + '\n')
    except OSError as e:
        return G.Outcome(G.REFUSED, ['REFUSED: the gate of %s started (run %s, output %s), and '
                                     'its start file %s could not be written: %s; read its result '
                                     'with gate.py wait-result %s --tip %s -C %s' % (
                                         branch, run_id, output, start, e, branch, tip, top)],
                         **facts)
    prune_aged(folder, (START_EXT, LOG_EXT), _running_gate_ids(folder) | {run_id})
    return G.Outcome(G.OK, ['STARTED gate %s at %s: run %s; its output %s' % (
        branch, tip[:10], run_id, output)], **facts)


def tail(path, most=TAIL_MAX):
    """The last `most` lines of the output file `path`, after a line naming it; one line saying
    so when it cannot be read."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            got = f.read().splitlines()
    except (OSError, TypeError, ValueError) as e:
        return ['its output %s cannot be read: %s' % (path, e)]
    if not got:
        return ['its output %s is empty' % path]
    head = 'its output %s%s:' % (path, ', the last %d lines' % most if len(got) > most else '')
    return [head] + got[-most:]


def find_start(run_id):
    """`(path, start, None)` of the start file of the detached gate `run_id` under
    result.machine_root(), else `(None, None, why)`. The id is checked (result.RUN_ID) before
    any file is read; the start file must name the run at the paths start_gate gives it."""
    if not isinstance(run_id, str) or not result.RUN_ID.fullmatch(run_id):
        return None, None, 'a run id is 16 lower-case hex digits, not %r' % (run_id,)
    try:
        top = result.machine_root()
        repos = sorted(os.listdir(top))
    except (OSError, result.ResultError) as e:
        return None, None, 'no gate run %s on this machine: %s' % (run_id, e)
    end = '.%s%s' % (run_id, START_EXT)
    for name in repos:
        folder = os.path.join(top, name)
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for n in names:
            if not n.endswith(end):
                continue
            path = os.path.join(folder, n)
            got, why = result.read_path(path)
            if got is None:
                return None, None, 'the start file %s cannot be read: %s' % (path, why)
            branch = got.get('branch')
            if (got.get('run_id') != run_id or not isinstance(branch, str) or not branch
                    or not refs.is_sha(got.get('tip') or '')
                    or not _same(_gate_files(folder, branch, run_id),
                                 (path, got.get('output')))):
                return None, None, 'the start file %s does not name run %s' % (path, run_id)
            return path, got, None
    return None, None, ('no gate run %s on this machine: an unknown id, or one whose start file '
                        'was pruned (after %d days)' % (run_id, KEEP_S // 86400))


def _same(paths, others):
    try:
        return all(os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
                   for a, b in zip(paths, others))
    except (OSError, TypeError, ValueError):
        return False


def _pid_of(start):
    pid, ctime = start.get('pid'), start.get('ctime')
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return None, None
    return pid, ctime if isinstance(ctime, int) and not isinstance(ctime, bool) else None


def gate_result_of(run_id, wait_s=RESULT_WAIT_S, poll_s=result.POLL_S, clock=time.monotonic,
                   sleep=time.sleep, alive=None):
    """The answer for the detached gate `run_id` (start_gate), waiting up to `wait_s` for it: an
    Outcome. Only a gate record whose run_id is `run_id` answers (result.wait in the start file's
    folder, accept): its final record gives result.result_lines and its code (FAILED when null).
    A record of the branch carrying another id that started no earlier than the start file is a
    later gate's: `SUPERSEDED gate <branch> <id> by <other id>`, REFUSED (4), with the output's
    tail. When the started process (the start file's pid and ctime) is gone, the record is read
    once more; with still no record of this id, `NOT RUN gate <branch> <id>: ...`, FAILED, with
    the tail; so too at once when the start saw no process. Still running at the end of the
    wait: `PENDING gate <branch> at <tip10>: call gate_result <id> again`, result.TIMEOUT (7).
    USAGE for a malformed, unknown or pruned id (find_start), with no file read for a malformed
    one. Its one write is result.wait's (a dead run's record finished `error`)."""
    if not result.valid_timeout(wait_s):
        raise ValueError('wait_s must be a finite number >= 0, not %r' % (wait_s,))
    end = clock() + wait_s
    path, start, why = find_start(run_id)
    if path is None:
        return G.Outcome(G.USAGE, ['USAGE: %s' % why])
    folder, branch, tip, output = (os.path.dirname(path), start['branch'], start['tip'],
                                   start['output'])
    since = result._stamp(start)
    pid, ctime = _pid_of(start)
    alive = alive or process.alive
    record = os.path.join(folder, result._file_name(branch, 'gate'))

    def ours(rec):
        return rec.get('run_id') == run_id

    def look():
        """(outcome or None, whether a record carries this id)"""
        rec, _ = result.wait(None, branch, tip, 'gate', timeout_s=0, folder=folder, accept=ours)
        if rec is not None:
            code = rec.get('code')
            if not isinstance(code, int) or isinstance(code, bool):
                code = G.FAILED
            return G.Outcome(code, result.result_lines(rec, 'gate', branch), run_id=run_id), True
        now, _ = result.read_path(record)
        if not isinstance(now, dict):
            return None, False
        other = now.get('run_id')
        if other == run_id:
            return None, True
        stamp = result._stamp(now)
        if other and since is not None and stamp is not None and stamp >= since:
            return G.Outcome(G.REFUSED, ['SUPERSEDED gate %s %s by %s: a later gate of the branch '
                                         'replaced its result record' % (branch, run_id, other)]
                             + tail(output), run_id=run_id, by=other), False
        return None, False

    def not_run(why):
        return G.Outcome(G.FAILED, ['NOT RUN gate %s %s: %s, and no result record carries its '
                                    'id' % (branch, run_id, why)] + tail(output), run_id=run_id)
    while True:
        out, seen = look()
        if out is not None:
            return out
        if pid is None:
            return not_run('no gate process was seen after its start')
        try:
            up = alive(pid, ctime)
        except Exception:   # noqa: BLE001 - not surely gone
            up = True
        if not up:
            out, seen = look()      # it may have finished between the read and the check
            if out is not None:
                return out
            if not seen:
                return not_run('its process (pid %d) ended' % pid)
        if clock() >= end:
            return G.Outcome(result.TIMEOUT, ['PENDING gate %s at %s: call gate_result %s again'
                                              % (branch, tip[:10], run_id)], run_id=run_id)
        sleep(max(0.0, min(poll_s, end - clock())))
