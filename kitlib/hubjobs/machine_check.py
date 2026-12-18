"""kitlib.hubjobs.machine_check: the hub's machine-check job (docs/hub-push.md "Timed jobs"): this
machine's set-up checks, read only, every EVERY_S.

  make(sources) -> jobs.Job     the job (always one); its checks read the machine config of
                                `sources.home` (None: the user's home)
  MachineCheck(home, checks)    its run(ctx): every check once, in order
  CHECKS                        [(name, check)]: each check(home) gives its problem lines

The checks: marketplace (the pm-kit marketplace of each migrated account folder, and the machine's
managed settings file, against the plugin export), plugin_enabled (an account folder whose
settings.json does not enable the plugin), agent_temp (AGENT_TEMP, agent_temp_sweep, the sweep
task), cdrive (temp folders, tool caches and each account folder's transcripts on the C: drive),
console_tasks (a kit scheduled task that starts a console program: kitlib.hubjobs._consoletasks),
foreground_lock (the live ForegroundLockTimeout; docs/windows-token-leak.md) and kit_currency
(the kit checkout against its refs/remotes/origin/main, check only).

The run's note is the job's health `note` in GET /health `jobs` (`hub status` shows it cut to
JOB_NOTE_MAX). It starts with "ok" exactly when every check passed: `ok (N checks)`. Otherwise it is
`N problem(s): <line>; <line>`, its first word the count, cut to NOTE_MAX characters. The
coordinator start shows a note that does not start with "ok" (kitlib.coordinatorstart.parts
machine_check): that prefix is the whole contract between the two. A problem is a finding, never
a job failure, so it never counts toward `failing`; a check that raises is the problem line
`could not check <name>: <Type>: <reason>`, its reason kitlib.config.types.failure_text (a
rejected config value is never shown). No push, no event, no state file.

The hub task runs in the owner's desktop session (LogonType Interactive,
kitlib.hubsite.autostart), so the foreground lock it reads is the owner's. Its TEMP and TMP are
what the no_window carrier gave it at start (kitlib.proc.spawn.carry), a snapshot.
"""
import ctypes
import os

from kitlib import kitroot
from kitlib.config import types as ktypes
from kitlib.hubsite import jobs

NAME = 'machine-check'
EVERY_S = 900
NOTE_MAX = 1500                 # characters of the note kept (health; the coordinator start caps it)
REMOTE, MAIN = 'origin', 'main'
_READ = object()                # "read it" for a parameter whose None means "none configured"


def make(sources):
    return jobs.Job(NAME, EVERY_S, MachineCheck(home=getattr(sources, 'home', None)))


class MachineCheck(object):
    """run(ctx): every check of `checks` ([(name, check)], default CHECKS) once, each called with
    `home`; the note as the module docstring gives it."""

    def __init__(self, home=None, checks=None):
        self.home = home
        self.checks = CHECKS if checks is None else checks

    def __call__(self, ctx=None):
        return note(run_checks(self.checks, self.home), len(self.checks))


def run_checks(checks, home=None):
    """The problem lines of `checks`, in order; a check that raises is one `could not check` line."""
    lines = []
    for name, check in checks:
        try:
            lines.extend(check(home))
        except Exception as e:      # a check that cannot run is a finding, never the job's failure
            lines.append('could not check %s: %s: %s' % (name, type(e).__name__, ktypes.failure_text(e)))
    return lines


def note(lines, count):
    """`ok (count checks)` for no lines, else `N problem(s): a; b` cut to NOTE_MAX."""
    if not lines:
        return 'ok (%d checks)' % count
    text = '%d problem(s): %s' % (len(lines), '; '.join(lines))
    return text if len(text) <= NOTE_MAX else text[:NOTE_MAX - 3] + '...'


def _account_folders(home):
    from kitlib.pluginsource import state as plugin_state
    return plugin_state.account_folders(home)


# ---------------------------------------------------------------- marketplace

def _managed_path():
    from kitlib.machinesetup.extras import Host
    return Host().managed_path()


def marketplace(home=None, settings=_READ, folders=None, managed=None):
    """Lines where the pm-kit marketplace points off the plugin export
    (kitlib.pluginsource.state.marketplace_mismatches): each migrated account folder's known
    marketplaces record, and the managed settings file. No export state: no line (plugin-refresh
    reports that, and a folder not migrated or behind). `settings`: the plugin Settings (default
    kitlib.pluginsource.layout.load(home)); None checks nothing. `folders`: the account folders
    (default this machine's); `managed`: a reader of the managed settings file's path (default
    kitlib.machinesetup.extras Host.managed_path). A state that cannot be read, or a reader that
    fails, raises (the job's `could not check marketplace` line)."""
    from kitlib.pluginsource import layout as plugin_layout, state as plugin_state
    s = plugin_layout.load(home) if settings is _READ else settings
    if s is None:
        return []
    state = plugin_state.read_state(s.export_dir)
    if state is None:
        return []
    done = [f for f in (_account_folders(home) if folders is None else folders)
            if plugin_state.migrated(state, f)]
    return plugin_state.marketplace_mismatches(s.export_dir, done, managed=(managed or _managed_path)())


# ---------------------------------------------------------------- plugin_enabled

def plugin_enabled(home=None, settings=_READ, folders=None, packs=None):
    """One line naming the account folders whose settings.json does not enable the pm-kit plugin
    (enabledPlugins["pm-kit@pm-kit"] absent), with the machine setup command that installs it
    (docs/machine-setup.md "Default mode"); false is the owner's choice and is silent. A line of its
    own names, for each pack plugin, the folders whose core is enabled but whose settings.json has no
    entry for the pack (docs/content.md "Packs"; false is again the owner's choice). A
    settings.json that is not a JSON object is its own `could not check` line. `settings`: the plugin
    Settings (default kitlib.pluginsource.layout.load(home)); None checks nothing. `folders`: the
    account folders (default this machine's). `packs`: the pack plugin ids (default those the
    export's marketplace lists, kitlib.pluginsource.refresh.pack_ids, so a pack is named only once
    the export can install it)."""
    from kitlib.host import registry
    from kitlib.machinesetup import plugin
    from kitlib.pluginsource import layout as plugin_layout, refresh as plugin_refresh
    s = plugin_layout.load(home) if settings is _READ else settings
    if s is None:
        return []
    ids = plugin_refresh.pack_ids(s.export_dir) if packs is None else packs
    setup = '%s --apply (docs/machine-setup.md "Default mode")' % kitroot.command(
        'machine_setup', kit=plugin_layout.live_root())
    lines, absent, pack_absent = [], [], {pid: [] for pid in ids}
    for d in _account_folders(home) if folders is None else folders:
        path = os.path.join(d, 'settings.json')
        have = plugin.enabled(path, registry.PLUGIN_ID)
        if have is None:
            lines.append('could not check the pm-kit plugin in %s: its settings.json is not a JSON object' % d)
        elif have is plugin.ABSENT:
            absent.append(d)
        elif have is True:
            for pid in ids:
                if plugin.enabled(path, pid) is plugin.ABSENT:
                    pack_absent[pid].append(d)
    lines[:0] = ['pm-kit pack plugin %s: not enabled in %s: %s' % (pid, ', '.join(ds), setup)
                 for pid, ds in pack_absent.items() if ds]
    if absent:
        lines.insert(0, 'pm-kit plugin: not enabled in %s: %s' % (', '.join(absent), setup))
    return lines


# ---------------------------------------------------------------- agent_temp

def _task_exists(name):
    from kitlib.proc import listing
    from kitlib.schedtask.read import task_registered
    return task_registered(name, listing.TIMEOUT)


def agent_temp(home=None, env=None, sweep_key=None, task_exists=None):
    """Warnings for the agents' temp folder set-up (docs/machine-setup.md "Agent temp init"):
    AGENT_TEMP unset (kitlib.config.user.agent_temp_value: this process, then the user
    environment), the machine config without agent_temp_sweep, the sweep task not registered
    (kitlib.schedtask.read.task_registered, listing.TIMEOUT seconds). A task check that fails is its
    own `could not check the agent temp sweep task` line, after the other two; it is never "not
    registered"."""
    from kitlib.config import user as kuser
    from kitlib.machinesetup import agenttemp
    env = env or kuser.agent_temp_value
    sweep_key = sweep_key or (lambda: kuser.user_config(home).get('agent_temp_sweep'))
    task_exists = task_exists or _task_exists
    lines = []
    if not env():
        lines.append('AGENT_TEMP is not set (machine_setup.py plans it)')
    if not sweep_key():
        lines.append('agent_temp_sweep is not set in the machine config (machine_setup.py plans it)')
    try:
        there = task_exists(agenttemp.TASK)
    except Exception as e:      # access denied, a timeout, no schtasks: unknown, never "not registered"
        lines.append('could not check the agent temp sweep task %s: %s: %s' % (agenttemp.TASK, type(e).__name__, e))
        return lines
    if not there:
        lines.append("agent temp sweep task %s is not registered (machine_setup.py --apply registers it, "
                     "the owner's act)" % agenttemp.TASK)
    return lines


# ---------------------------------------------------------------- cdrive

def _cdrive_items(get, transcripts):
    """(label, path or None, hint) for each folder the C: drive warning covers; `get` reads one
    environment variable (the hint names it), `transcripts` the account folders' projects/
    folders, already resolved through links. A default that needs an unset base variable is None."""
    local, home = get('LOCALAPPDATA'), get('USERPROFILE')

    def under(base, *parts):
        return os.path.join(base, *parts) if base else None

    def env(label, var, default=None):
        return (label, get(var) or default, 'set %s' % var)
    return [
        env('TEMP', 'TEMP'),
        env('TMP', 'TMP'),
        env('pip cache', 'PIP_CACHE_DIR', under(local, 'pip', 'Cache')),
        env('npm cache', 'npm_config_cache', under(local, 'npm-cache')),
        env('nuget packages', 'NUGET_PACKAGES', under(home, '.nuget', 'packages')),
        env('nuget http cache', 'NUGET_HTTP_CACHE_PATH', under(local, 'NuGet', 'v3-cache')),
        env('dotnet CLI home', 'DOTNET_CLI_HOME'),
        env('gradle home', 'GRADLE_USER_HOME', under(home, '.gradle')),
        env('uv cache', 'UV_CACHE_DIR', under(local, 'uv', 'cache')),
    ] + [('agent transcripts', p, 'move the account folder') for p in transcripts]


def cdrive(home=None, environ=None, realpath=None, folders=None):
    """One warning line naming each of TEMP, TMP, the pip, npm, nuget, dotnet, gradle and uv tool
    caches and each account folder's transcripts (its projects/ folder) that resolves to the C:
    drive, with the variable that would move it (for the transcripts: move the account folder);
    none when nothing is on C:. Reads this process's environment (`environ`, default os.environ;
    never the machine-scope TEMP of system services) and runs no subprocess. The account folders
    (`folders`, default this machine's) are resolved through links (`realpath`, default
    os.path.realpath). A relative or unset path is skipped (its drive is unknown)."""
    realpath = realpath or os.path.realpath
    env = {k.upper(): v for k, v in (os.environ if environ is None else environ).items()}
    transcripts = [os.path.join(realpath(f), 'projects')
                   for f in (_account_folders(home) if folders is None else folders)]
    hits = []
    for label, path, hint in _cdrive_items(lambda k: env.get(k.upper()), transcripts):
        if path and os.path.splitdrive(os.path.normpath(path))[0].upper() == 'C:':
            hits.append('%s (%s; %s)' % (label, path, hint))
    return ['on the C: drive: ' + ', '.join(hits)] if hits else []


# ---------------------------------------------------------------- console_tasks

def console_tasks(home=None, read=None):
    """kitlib.hubjobs._consoletasks.check: a kit scheduled task that starts a console program."""
    from kitlib.hubjobs import _consoletasks
    return _consoletasks.check(read)


# ---------------------------------------------------------------- foreground_lock

SPI_GETFOREGROUNDLOCKTIMEOUT = 0x2000
FGLOCK_FIX = ('& ([scriptblock]::Create((Get-Content -Raw -LiteralPath '
              '"$env:LOCALAPPDATA\\foreground-lock-fix\\fix.ps1"))) -Trigger manual')


def read_foreground_lock(user32=None):
    """The live ForegroundLockTimeout (a GET, which has no foreground restriction). OSError on a
    failure."""
    if user32 is None:
        from kitlib.platform import dll
        user32 = dll.windll('user32', use_last_error=True)
    v = ctypes.c_uint32(1)
    if not user32.SystemParametersInfoW(SPI_GETFOREGROUNDLOCKTIMEOUT, 0, ctypes.byref(v), 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return v.value


def foreground_lock(home=None, read=None):
    """One warning line when the live value is not 0; none when it is 0, and none off Windows
    (the setting is Windows only)."""
    from kitlib import platform
    if platform.NAME != 'windows':
        return []
    value = (read or read_foreground_lock)()
    if value == 0:
        return []
    return ["foreground lock timeout is %d, not 0: process launches slow down with uptime "
            "(docs/windows-token-leak.md, Keep it after every logon). Ask the owner (via the hub) to run, "
            "in their own PowerShell window: %s ; logon log: %%LOCALAPPDATA%%\\foreground-lock-fix\\fix.log"
            % (value, FGLOCK_FIX)]


# ---------------------------------------------------------------- kit_currency

# git's markers of an operation in progress besides a merge, with the phrase for its line.
_OPERATIONS = (('CHERRY_PICK_HEAD', 'a cherry-pick is in progress'),
               ('REVERT_HEAD', 'a revert is in progress'),
               ('rebase-merge', 'a rebase is in progress'),
               ('rebase-apply', 'a rebase or am is in progress'))


def _git_paths(kit, names):
    """([absolute path of git's own file for each of `names` in the work tree at `kit`, None where
    git gave none], why): one `git rev-parse --git-path` for all."""
    from kitlib.git import cmd as gitcmd, repo
    args = ['rev-parse', '--path-format=absolute'] + [a for n in names for a in ('--git-path', n)]
    out, why = gitcmd.run_text(args, repo.existing_dir(kit))
    found = out.split('\n') if out else []
    if len(found) != len(names):
        return [None] * len(names), why or 'git rev-parse --git-path printed nothing'
    return [os.path.normpath(f) if f else None for f in found], None


def _pm_data(home):
    from kitlib.config import pmdata
    return pmdata.machine_settings(home)


def kit_currency(home=None, settings=_READ):
    """One line when the kit checkout is not current (docs/pm-data-branch.md "The kit checkout"):
    not on main; a merge, cherry-pick, revert, rebase or am in progress; uncommitted changes; local
    main behind refs/remotes/origin/main, or diverged from it. The kit checkout is the main
    checkout of the repository holding the pm_data path (`settings`, default
    kitlib.config.pmdata.machine_settings(home)); no pm_data: no line. No line either while the
    landing lock is held, so a landing in progress is never called dirty or diverged. Check only:
    no fetch and no merge (the lander fast-forwards local main at each landing)."""
    from kitlib.git import refs, repo
    from kitlib.records import landing
    s = _pm_data(home) if settings is _READ else settings
    if not s:
        return []
    kit = repo.main_checkout_toplevel(s['path'])
    if not kit:
        return ['kit checkout: no git checkout found for %s' % s['path']]
    try:
        if landing.LandingLock(kit).read():
            return []
    except landing.LockError as e:
        return ['could not check kit_currency: the landing lock cannot be read: %s' % e]
    branch, why = refs.current_branch(kit)
    if branch is None:
        return ["could not check kit_currency: cannot read the kit's branch: %s" % why]
    if branch != MAIN:
        return ['kit checkout %s is on %s, not %s' % (kit, branch or 'a detached HEAD', MAIN)]
    merging, why = refs.merge_in_progress(kit)
    if merging is None:
        return ['could not check kit_currency: cannot tell whether a merge is in progress: %s' % why]
    if merging:
        return ['kit checkout %s: a merge is in progress' % kit]
    paths, why = _git_paths(kit, [name for name, _ in _OPERATIONS])
    for (_name, what), path in zip(_OPERATIONS, paths):
        if path is None:
            return ['could not check kit_currency: cannot look for a cherry-pick, revert, rebase or am in '
                    'progress: %s' % (why or 'git rev-parse --git-path printed an empty path')]
        if os.path.exists(path):
            return ['kit checkout %s: %s' % (kit, what)]
    clean, why = refs.is_clean(kit)
    if clean is None:
        return ["could not check kit_currency: cannot read the kit's status: %s" % why]
    if not clean:
        return ['kit checkout %s has uncommitted changes' % kit]
    tracking, local = 'refs/remotes/%s/%s' % (REMOTE, MAIN), 'refs/heads/%s' % MAIN
    current, why = refs.is_ancestor(tracking, local, kit)
    if current is None:
        return ['could not check kit_currency: %s' % why]
    if current:
        return []
    behind, why = refs.is_ancestor(local, tracking, kit)
    if behind is None:
        return ['could not check kit_currency: %s' % why]
    if not behind:
        return ['kit main has diverged from %s/%s in %s' % (REMOTE, MAIN, kit)]
    return ['kit main is behind %s/%s in %s: the next landing fast-forwards it' % (REMOTE, MAIN, kit)]


CHECKS = (('marketplace', marketplace), ('plugin_enabled', plugin_enabled), ('agent_temp', agent_temp),
          ('cdrive', cdrive), ('console_tasks', console_tasks), ('foreground_lock', foreground_lock),
          ('kit_currency', kit_currency))
