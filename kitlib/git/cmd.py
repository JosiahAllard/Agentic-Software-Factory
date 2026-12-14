"""Safe git invocation: every kit git child goes through `call()`.

- The child's environment drops GIT_DIR, GIT_WORK_TREE, GIT_COMMON_DIR and
  GIT_CEILING_DIRECTORIES (`SCRUB_ENV`) unless the caller passes its own `env`. An inherited
  GIT_DIR would make git answer about another repository, and GIT_CEILING_DIRECTORIES set to a
  main checkout makes git say "not a git repository" there. A guard must judge the real tree,
  and the guard and the writer must judge the same one.
- The child's environment sets LC_ALL=C and LANGUAGE=C (`LOCALE_ENV`), the caller's `env` too, so
  git's messages stay English: callers match stderr text (load._git_show, repo.classify).
- The child's environment appends maintenance.auto=false and gc.auto=0 (`AUTO_MAINTENANCE_OFF`)
  as GIT_CONFIG_COUNT entries after any already set, the caller's `env` too. Git for Windows runs
  the auto maintenance a commit, merge or fetch starts in the foreground, under this call's
  timeout; a gc killed there leaves objects/maintenance.lock behind, git then skips maintenance
  silently for good and loose objects pile up. This reaches only the kit's own git children: a
  git run outside the kit (an agent's shell, the owner's) still auto-repacks a store it shares.
  The kit's daily store upkeep (kitlib.hubjobs.store_upkeep) runs gc and deletes the .idx-less
  packs such a repack leaves when its delete is refused on Windows.
- Every call has a timeout (`GIT_TIMEOUT` seconds unless the caller passes another, or None for
  none). A hung git (a lock file held elsewhere) becomes a failed call, never a hang.
- Every git child starts in its own job object (kitlib.proc.job, no breakaway), and a timeout ends
  the job: the whole tree, not just the process started here. Under PowerShell `git` is
  Git/cmd/git.exe, a launcher whose child (the real git) holds the pipes; killing only the
  launcher left that child running and the call blocked on its pipes until it ended. A read
  that takes no lock (`killable`: a kitlib.git.cache.READS subcommand outside `LOCKING_READS`)
  runs in a kill-on-close job, so it ends with this process even when this process dies mid-call
  (a `git log` sat idle for hours once its parent had gone). It also gets `READ_ENV`
  (GIT_OPTIONAL_LOCKS=0), a belt in case one of them takes an optional lock after all; the
  guarantee is the verb list. A git that may write, or a read in LOCKING_READS, keeps a job that
  is not kill-on-close (the comment in `_run` says why). Either way a git that ends normally
  leaves what it started (a background daemon) running: kill-on-close is dropped before the job
  is closed.
- A network read (`fetch`, `ls-remote`: `NETWORK_READS`) also gets `NETWORK_ENV`, the caller's
  `env` too: GIT_TERMINAL_PROMPT=0 and GCM_INTERACTIVE=never, so a remote that wants credentials
  fails instead of waiting on a prompt nobody can answer (the first covers git's own terminal
  prompt, the second Git Credential Manager's window; an ssh passphrase prompt is NOT covered:
  forcing `ssh -o BatchMode=yes` through GIT_SSH_COMMAND would override the user's core.sshCommand,
  GIT_SSH and ssh config handling, which this module cannot see), and GIT_HTTP_LOW_SPEED_LIMIT/TIME (git's http.lowSpeedLimit/Time),
  so a transfer stalled below 1000 bytes/s for 60 seconds fails instead of hanging until the
  call's timeout (or forever, under timeout=None). A push keeps the user's own credential prompts
  unless its caller passes `with_network_env()` as its `env` (the landing's push and its
  remote-branch delete, and the daily run's promotion, do: nobody is there to answer one).
- A fetch also gets `FETCH_ENV`, the caller's `env` too: GIT_REF_PARANOIA=0. After it downloads,
  git checks the new objects with `rev-list --not --all`, which reads every local ref, and since
  git 2.36 it no longer skips a broken one there. So a ref a crash left zero-filled or pointing at a
  missing object (refs/backlog/main, seen) failed every fetch with "fatal: bad object <ref>",
  whatever its refspec. With it off, git skips only such a broken ref; every readable ref counts
  as before. That is safe here because a kit git child runs no auto gc or maintenance
  (AUTO_MAINTENANCE_OFF), so nothing prunes objects behind a skipped ref. For
  kitlib.backlog.store_ref `_fetch`: a dangling refs/backlog/main is now overwritten from the
  remote. A zero-filled one used to raise its Failure after one try, with git's "bad object"
  text; now it raises the same Failure class after FETCH_TRIES tries (its lock-retry loop), with
  git's "cannot lock ref" text. `heads_fetch` gives the args of a fetch of a remote's branches alone.
- From a parent with no console (the guard hook under pythonw.exe, a scheduled task), git starts
  with CREATE_NO_WINDOW (kitlib.proc.job.no_window_flags), so a git or ssh console prompt goes to
  a hidden console and waits until the call's timeout. A caller that can prompt must run from a
  console; none does today.
- Output stays bytes. `text()` is the one decoding: UTF-8 with errors replaced, CRLF and lone CR
  read as LF. The locale's code page is never used.
- A failure is `(None, why)`, never an empty answer: "git said nothing" and "git did not run" are
  different facts.
- A child whose subcommand is not a known read (kitlib.git.cache.READS) forgets this process's
  kitlib.git.cache memo before it starts and again after it ends.
- `windows_native_dirs(prefix)` is the one list of Git for Windows' native folders (ucrt64, then
  mingw64 before 2.56), for code that looks inside a git install.
"""
import collections
import os
import re
import subprocess
import threading

from . import cache

# kitlib.proc.job and .spawn (ctypes, subprocess and the Win32 bindings) are imported where a git
# child starts, not here: the guard imports this module on every hook call and mostly starts no git.

SCRUB_ENV = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_CEILING_DIRECTORIES')
LOCALE_ENV = {'LC_ALL': 'C', 'LANGUAGE': 'C'}
READ_ENV = {'GIT_OPTIONAL_LOCKS': '0'}      # a killable read: a belt (the module docstring)
NETWORK_READS = ('fetch', 'ls-remote')
NETWORK_ENV = {'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
               'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '60'}
FETCH_ENV = {'GIT_REF_PARANOIA': '0'}   # a fetch skips a broken local ref (the module docstring)
# git's global options that take a separate value: skipped to find the subcommand.
_VALUE_OPTIONS = ('-c', '-C', '--git-dir', '--work-tree', '--namespace', '--config-env',
                  '--attr-source', '--shallow-file')
# Config entries every git child gets: no auto gc, no auto maintenance (see the module docstring).
AUTO_MAINTENANCE_OFF = (('maintenance.auto', 'false'), ('gc.auto', '0'))
GIT_TIMEOUT = 30          # seconds
KILL_GRACE = 5            # seconds a killed tree's pipes get to end before the call gives up on them
PUSH_TIMEOUT = 600        # seconds: a kit push (the landing's push and remote-branch delete, a promotion)
_DEFAULT = object()

# git's own ref status line for a push it refused (transport.c; untranslated, and call() runs git
# under LC_ALL=C): `! [rejected]` decided before sending (non-fast-forward, fetch first),
# `! [remote rejected]` the remote's answer (a hook declined). `failed to push some refs` alone is
# not one: git prints it for any failed push, a status report lost after the upload included
PUSH_REFUSED = ('! [rejected] ', '! [remote rejected] ')
# git's line for a push over HTTP(S) that never connected (exit 128, nothing else on stderr):
# `fatal: unable to access '<url>': <curl's error>`, which git dies with only when its first
# request, the ref discovery (remote-curl.c discover_refs), fails, before any pack is sent; with
# curl's error one that only a connection never made gives: `Could not resolve host: <host>` (or
# `proxy`), `Failed to connect to <host>:<port>` or `<host> port <port>` (curl 8 adds `after <n>
# ms`; the reason after `: ` is the OS's or curl's, as `Connection refused`, `Timed out`, `Could
# not connect to server`), `Connection timed out after <n> milliseconds` and `Resolving timed out
# after <n> milliseconds` (curl's connect timeout in those states, before any request is sent).
# git 2.55.0.windows.5 with libcurl 8.21.0 printed the first two forms, `<host>:<port> after <n>
# ms: Could not connect to server` for both a refused port and a timed-out connect. Every other
# curl error (a reset, a TLS failure, `Operation timed out`) came after the connection
PUSH_NEVER_CONNECTED = re.compile(
    r"fatal: unable to access '[^']*': (?:"
    r"Could not resolve (?:host|proxy): \S+"
    r"|Failed to connect to \S+(?::\d+| port \d+)(?: after \d+ ms)?: [^:]+"
    r"|(?:Connection|Resolving) timed out after \d+ milliseconds"
    r")\Z")

# rc is None when git did not run at all (not found, timed out); out is bytes, err is text.
Result = collections.namedtuple('Result', 'rc out err')


def scrubbed_env(environ=None):
    """A copy of `environ` (default: this process's) without the SCRUB_ENV variables."""
    env = os.environ if environ is None else environ
    return {k: v for k, v in env.items() if k.upper() not in SCRUB_ENV}


def subcommand(args):
    """The git subcommand in `args` (global options before it skipped), or ''."""
    args = [str(a) for a in args]
    i = 0
    while i < len(args):
        a = args[i]
        if a in _VALUE_OPTIONS:
            i += 2
        elif a.startswith('-'):
            i += 1
        else:
            return a
    return ''


# Reads (kitlib.git.cache.READS) that may still take index.lock: a work-tree `diff` refreshes the
# index (refresh_index_quietly) and `describe --dirty` updates it, GIT_OPTIONAL_LOCKS=0 or not
# (git documents it for status). Killed there, they would leave the lock, so they are not killable.
LOCKING_READS = frozenset(('diff', 'describe'))


def killable(args):
    """True when a git child of `args` runs in a kill-on-close job and gets READ_ENV: its
    subcommand is a read (kitlib.git.cache.READS: never writes a ref, the index, the config or the
    work tree) and not one of LOCKING_READS."""
    sub = subcommand(args)
    return sub in cache.READS and sub not in LOCKING_READS


def with_network_env(env=None):
    """`env` (a mapping, left unchanged; None: scrubbed_env()) with NETWORK_ENV set, a new dict:
    the `env` for a push through call() that must fail rather than wait on a credential prompt."""
    out = scrubbed_env() if env is None else dict(env)
    out.update(NETWORK_ENV)
    return out


def network_env(args, env):
    """`env` (a mapping, left unchanged) with NETWORK_ENV set when `args` is a network read; a
    new dict either way. For the few git children that do not go through call()."""
    return with_network_env(env) if subcommand(args) in NETWORK_READS else dict(env)


def heads_fetch(remote):
    """The args of a fetch of `remote`'s branches alone, into refs/remotes/<remote>/*. It never
    follows another refspec in `remote.<remote>.fetch`, the backlog store's
    (`+refs/backlog/main:refs/backlog/main`) among them, so it never writes a ref that a backlog
    write force-updates at the same moment. It is also what keeps FETCH_ENV enough in a clone
    that carries that refspec, as kit checkouts do: there a bare fetch writes refs/backlog/main
    itself, and a zero-filled one fails "cannot lock ref" even with GIT_REF_PARANOIA=0. In a
    clone without that refspec a bare fetch writes only branches, and FETCH_ENV alone is
    enough."""
    return ['fetch', '--quiet', remote, '+refs/heads/*:refs/remotes/%s/*' % remote]


def push_never_connected(rc, err):
    """Whether a push that ended with exit `rc` and stderr `err` never connected to the remote,
    so no byte of it can have reached it: git died (exit 128) and every line it printed is
    PUSH_NEVER_CONNECTED. Any other line, a later-phase one included, or any other exit: False."""
    lines = [l.strip() for l in (err or '').splitlines() if l.strip()]
    return rc == 128 and bool(lines) and all(PUSH_NEVER_CONNECTED.match(l) for l in lines)


def config_entries(env, pairs):
    """The GIT_CONFIG_COUNT / GIT_CONFIG_KEY_<n> / GIT_CONFIG_VALUE_<n> entries (git 2.31+) adding
    `pairs` after any `env` already carries; `{}` when it carries all of them. Appended, so a later
    entry wins over the caller's own value for the same key."""
    try:
        n = int(env.get('GIT_CONFIG_COUNT') or 0)
    except ValueError:
        n = 0
    have = {(env.get('GIT_CONFIG_KEY_%d' % i), env.get('GIT_CONFIG_VALUE_%d' % i)) for i in range(n)}
    out = {}
    for key, value in pairs:
        if (key, value) in have:
            continue
        out['GIT_CONFIG_KEY_%d' % n] = key
        out['GIT_CONFIG_VALUE_%d' % n] = value
        n += 1
    if out:
        out['GIT_CONFIG_COUNT'] = str(n)
    return out


def child_env(env=None, args=()):
    """The environment a git child gets: `env` (None: scrubbed_env()) with LOCALE_ENV set,
    AUTO_MAINTENANCE_OFF appended to its config entries, NETWORK_ENV too when `args` is a
    network read, FETCH_ENV when it is a fetch, and READ_ENV when it is a killable read
    (killable)."""
    out = network_env(args, scrubbed_env() if env is None else env)
    out.update(LOCALE_ENV)
    if subcommand(args) == 'fetch':
        out.update(FETCH_ENV)
    if killable(args):
        out.update(READ_ENV)
    out.update(config_entries(out, AUTO_MAINTENANCE_OFF))
    return out


WINDOWS_NATIVE = ('ucrt64', 'mingw64')   # Git for Windows' native subfolders, current layout first


def windows_native_dirs(prefix):
    """Git for Windows' native folders under its install `prefix`, current layout first: 2.56
    moved its git.exe and share/ from mingw64 to ucrt64."""
    return [os.path.join(prefix, sub) for sub in WINDOWS_NATIVE]


def fake_active():
    """True when this process runs the kit's unit tests on the fake git: KIT_FAKE_GIT=1 in its
    environment, which kit_tests and tests/__init__.py set and production never does (docs/test-tools.md
    "Fake git")."""
    return os.environ.get('KIT_FAKE_GIT') == '1'


def call(args, cwd, stdin=None, timeout=_DEFAULT, env=None):
    """`Result(rc, out_bytes, err_text)` for `git <args>` run in `cwd`. `rc` is None when git
    could not be started or did not answer within `timeout` (default GIT_TIMEOUT; None waits
    forever); `err` then says which. `env` None means scrubbed_env(); either way child_env()
    sets the C locale.

    Under fake_active() (tests only) the answer comes from kitlib.git.fake in this process; no
    git starts, and what the fake cannot do raises fake.Unsupported. A test that swapped `_run`
    keeps its stub."""
    if _run is _REAL_RUN and fake_active():
        return _fake_call(args, cwd, stdin, env)
    limit = GIT_TIMEOUT if timeout is _DEFAULT else timeout
    cache.child(subcommand(args))       # a git that may write forgets kitlib.git.cache, before and after
    try:
        rc, out, err = _run(['git'] + list(args), cwd=cwd, input=stdin, timeout=limit,
                            env=child_env(env, args))
    except subprocess.TimeoutExpired:
        return Result(None, b'', 'git %s timed out after %s seconds' % (_short(args), limit))
    except OSError as exc:
        return Result(None, b'', 'could not run git in %s: %s' % (cwd, exc))
    finally:
        cache.child(subcommand(args))
    return Result(rc, out or b'', (err or b'').decode('utf-8', 'replace').strip())


def _run(argv, cwd=None, input=None, timeout=None, env=None):
    """`(rc, stdout, stderr)` bytes of argv run in its own job. Raises OSError when it cannot start
    (kitlib.proc.job.JobError when it cannot be put in a job: nothing runs outside one), and
    subprocess.TimeoutExpired when it has not finished within `timeout` seconds (None: no limit);
    the job's whole tree has then been ended.

    The exchange runs on its own thread (input is written there too, so a git that stops reading
    cannot block the caller), and the caller waits for it with the deadline. After the tree is
    ended the pipes close and the thread finishes; if something outside the job still holds a pipe
    the thread is left to it after KILL_GRACE and the call returns anyway.

    A killable read's job is kill-on-close until the read has ended, then not (the module
    docstring)."""
    from kitlib.proc import job as _job
    # A killable read is killed with its job when this process dies, or raises, mid-call: it
    # writes nothing and takes no lock (READ_ENV is a belt for that). A git that may write (commit,
    # merge, update-ref, fetch, push, status's index refresh), or a read in LOCKING_READS (diff,
    # describe: an index refresh), keeps a job that is not kill-on-close: killed holding a lock,
    # with no exit handler run (TerminateJobObject, SIGKILL), it leaves its index.lock or ref .lock
    # behind and every later git in that repository refuses until it is removed; left to finish,
    # it releases them. A hung one is still ended by the timeout while this process lives.
    job = _job.Job(kill_on_close=killable(argv[1:]), short=True)
    try:
        p = job.start(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      stdin=subprocess.PIPE if input is not None else None)
        if timeout is None:
            out, err = p.communicate(input)
            job.end(kill=False)             # ended: what it left running (a daemon) lives on
            return p.returncode, out, err
        box = {}

        def talk():
            try:
                box['out'] = p.communicate(input)
            except BaseException as exc:          # handed to the caller below
                box['exc'] = exc
        t = threading.Thread(target=talk, name='kit-git-call', daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            job.terminate()
            t.join(KILL_GRACE)
            try:
                p.wait(KILL_GRACE)
            except subprocess.TimeoutExpired:
                pass
            raise subprocess.TimeoutExpired(argv, timeout)
        if 'exc' in box:
            raise box['exc']
        out, err = box['out']
        job.end(kill=False)
        return p.returncode, out, err
    finally:
        job.close()


_REAL_RUN = _run


def _fake_call(args, cwd, stdin, env):
    """call()'s answer from the fake git: the same Result shape, a missing cwd the same refusal."""
    from kitlib.git import fake
    if cwd is not None and not os.path.isdir(cwd):
        return Result(None, b'', 'could not run git in %s: %s' % (cwd, fake.missing_cwd_error()))
    rc, out, err = fake.run(list(args), cwd, stdin, env=child_env(env, args))
    return Result(rc, out, err.strip())


def spawner():
    """The function call() hands its git argv to now, with `_run`'s shape: `_run` itself, or under
    fake_active() (with `_run` not swapped) the fake's stand-in. For a test spy that wraps it to
    count call()'s git children and passes each on."""
    if _run is _REAL_RUN and fake_active():
        return _fake_run
    return _run


def _fake_run(argv, cwd=None, input=None, timeout=None, env=None):
    """`_run`'s `(rc, stdout, stderr)` bytes for a git argv, answered by the fake."""
    from kitlib.git import fake
    if cwd is not None and not os.path.isdir(cwd):
        raise fake.missing_cwd_error()
    rc, out, err = fake.run([os.fspath(a) for a in argv[1:]], cwd, input, env=env)
    return rc, out, err.encode('utf-8')


def subprocess_run(argv, **kw):
    """`subprocess.run(argv, **kw)`, for kit code that starts git itself instead of through call().
    Production gets subprocess.run through kitlib.proc.spawn.run: the same call from a parent with
    a console, CREATE_NO_WINDOW added from one without, unless `kw` makes its own console choice.
    Under fake_active() an argv whose program is git is answered by the fake as a CompletedProcess
    (kitlib.git.fake.completed) and nothing starts."""
    if fake_active() and _is_git(argv):
        from kitlib.git import fake
        return fake.completed(argv, **kw)
    from kitlib.proc import spawn as _spawn
    return _spawn.run(argv, **kw)


def _is_git(argv):
    if isinstance(argv, (str, bytes)) or not argv:
        return False
    prog = os.path.basename(os.fspath(argv[0])).lower()
    return prog in ('git', 'git.exe')


def run(args, cwd, stdin=None, timeout=_DEFAULT, env=None):
    """`(stdout_bytes, None)` when git exits 0, else `(None, why)`."""
    r = call(args, cwd, stdin=stdin, timeout=timeout, env=env)
    if r.rc is None:
        return None, r.err
    if r.rc != 0:
        return None, r.err or 'git %s exited %d' % (_short(args), r.rc)
    return r.out, None


def run_text(args, cwd, timeout=_DEFAULT, env=None, strip=True):
    """`(stdout_text, None)` or `(None, why)`; text as `text()` decodes it. `strip=False` keeps
    leading spaces (porcelain status lines start with one)."""
    out, why = run(args, cwd, timeout=timeout, env=env)
    if out is None:
        return None, why
    t = text(out)
    return (t.strip() if strip else t), None


def text(data):
    """Bytes from git as text: UTF-8 with errors replaced, CRLF and lone CR read as LF."""
    return data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')


def _short(args):
    return ' '.join(str(a) for a in list(args)[:3])


def genuine():
    """True when call() and _run() are this module's own and real git answers: a test that
    replaces either is faking git's answers, and so is the fake git (fake_active), whose writes
    do not pass cache.child; kitlib.git.cache keeps none of them (and hands back none it kept)."""
    return call is _CALL and _run is _RUN and not fake_active()


_CALL, _RUN = call, _run
