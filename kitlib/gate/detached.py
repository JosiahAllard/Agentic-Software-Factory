"""A kit tool started detached and windowless, and the files it leaves in the result folder: the
pieces a submitted landing (kitlib.landing.submit) starts its landing with, below the landing so
the gate can start a tool the same way.

  command          the detached tool's argv (kitlib.lock.detach.tool_command)
  detach           start that argv detached and windowless (kitlib.lock.detach.create)
  base_env         the detached tool's environment, before what its caller adds
  prune_aged       delete a run's files older than KEEP_S, sparing the runs still going
  redirect_output  the detached tool's stdout and stderr, appended to its output file

The start itself is kitlib.landing.submit's module docstring's: the carrier, WMI, the pid. Nothing
here prints or exits.
"""
import os
import re
import sys
import time

from kitlib.lock import detach as lockdetach
from kitlib.lock import run as lockrun
from kitlib.lock import run_held

START_TIMEOUT_S = 60
RUN_ID = re.compile(r'[0-9a-f]{16}')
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
    16 hex (RUN_ID), modified more than `keep_s` seconds before `now` (default: the time now),
    whose run_id is not in `keep_ids` (the runs still going). A file that cannot be deleted (in
    use: a detached tool holds its output open) is left. The paths deleted; never raises."""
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
        if not RUN_ID.fullmatch(rid) or rid in keep_ids:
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
