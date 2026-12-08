"""After a restart (docs/launcher.md "After a reboot"): run by the hub's coord-restart job once
after a boot (kitlib.hubjobs.coord_restart), or by hand. It starts every plain sessions.json entry
(`agent` false) on the account pick-account chooses. An agent entry (a coordinator) is the hub's:
coord-restart starts it, so after-reboot leaves it alone. Anything already running is left alone,
so a second run never starts duplicates.

An entry's brief is passed whenever it has one; a failed start, of any kind, is logged FAILED and
the run goes on to the next entry. The run has no console, so the failures around the entries (no
signed-in account, sessions.json missing or bad) are logged FAILED too, never raised.

Skipped: a "_" key, an entry without a stem, "autostart": false, an entry of another host
(state.host_note), an agent entry, and an entry
whose stem is already running under any account or recycle. --test starts only a throwaway
"autostart-test" session.
"""
from kitlib import platform
from kitlib.launcher import accounts as A
from kitlib.launcher import lookup, state, window
from kitlib.launcher import start as S
from kitlib.launcher.settings import LaunchError

LOG = 'after-reboot.log'
REBOOT_TASK = 'Claude coordinators after reboot'   # the retired sign-in task that ran after-reboot (docs/launcher.md "Autostart"); a leftover is still the kit's
# install-autostart's refusal: the after-reboot task it registered is retired (docs/launcher.md "Autostart").
AUTOSTART_RETIRED = ("install-autostart is retired: the hub restarts agents (docs/launcher.md \"Hub restart\"), "
                     "started at sign-in by its own task (hub.py setup --autostart); nothing registered. Remove a "
                     "task installed before with: Unregister-ScheduledTask -TaskName '%s' -Confirm:$false"
                     % REBOOT_TASK)
TEST_NAME = 'autostart-test'
WAIT_SECONDS = 60
PROMPT = ('Start up now: the machine restarted and after-reboot launched you. Run your start-up routine, read your '
          'state note %s, then continue your queue.')


def why(e):
    """A failure as the log says it: a LaunchError's own text, anything else with its type."""
    return str(e) if isinstance(e, LaunchError) else '%s: %s' % (type(e).__name__, e)


def running(procs, text):
    """A launched session (lookup.launched: claude.exe, on Linux the host's process images) whose
    command line contains text (--test's check for TEST_NAME)."""
    return any(text in p['CommandLine'] for p in lookup.launched(procs))


def run(settings, host, test=False, dry_run=False, say=None, permission_mode=None):
    """The lines a run says (and logs). `say`, when given, takes each line as it happens (the
    caller's console) and the run returns none of them: the wait before anything starts is
    WAIT_SECONDS, and a caller that prints only the returned list says nothing until it is over.
    permission_mode None: today's command lines; else every session it starts gets that mode
    (window.PERMISSION_MODES)."""
    out = []

    def tell(line):
        if say is None:
            out.append(line)
        else:
            say(line)

    def log(line):
        tell(line)
        if not dry_run:
            state.log(settings, LOG, line)

    log('start (test=%s, dry_run=%s)' % (test, dry_run))
    if not dry_run:
        log('waiting %d s for the network before starting anything' % WAIT_SECONDS)
        host.sleep(WAIT_SECONDS)                     # let the network come up after a boot
    procs = host.processes()
    if test:
        if running(procs, TEST_NAME):
            log('test session already running')
            return out
        folder = host.home
        cmd = 'claude --autocompact %d --remote-control %s -n %s' % (S.DEFAULT_AUTOCOMPACT,
                                                                  window.q(TEST_NAME), window.q(TEST_NAME))
        text = window.script(TEST_NAME, window.PLAIN, folder, cmd, None, host.env('AGENT_TEMP'))
        if dry_run:
            tell('would start %s in %s' % (TEST_NAME, folder))
            return out
        try:
            host.open_window(text, **window.open_args(TEST_NAME, settings))
        except Exception as e:                       # a duplicate window name, tmux missing
            log('FAILED to start %s : %s' % (TEST_NAME, why(e)))
            return out
        if platform.NAME == 'linux':
            log('started %s in %s' % (TEST_NAME, window.opened_in(TEST_NAME, settings.terminal)))
        else:
            log('started %s: its window opens minimized and unfocused (window.open_window), so look '
                'for it on the taskbar' % TEST_NAME)
        return out
    try:
        acct, _ = A.pick(settings, host.now())
        sessions = state.read_sessions(settings)
    except Exception as e:                           # no account signed in, sessions.json missing or bad
        log('FAILED, no session started : %s' % why(e))
        sessions = None
    changed = False
    for key, entry in (state.entries(sessions) if sessions is not None else []):
        if not entry.get('stem'):
            continue
        if 'autostart' in entry and not entry['autostart']:
            log('%s autostart off, skipped' % key)
            continue
        other = state.host_note(entry)
        if other:               # another host's root: launch.py start --session starts it
            log('%s %s: not started here, skipped' % (key, other))
            continue
        if entry.get('agent'):
            log('%s a coordinator: the hub restarts it (coord-restart), skipped' % key)
            continue
        if lookup.running_stem(procs, entry['stem']):
            log('%s already running, skipped' % key)
            continue
        args = S.entry_start_args(settings, key, entry, acct, PROMPT % entry.get('state'),
                                  any_brief=True)
        if dry_run:
            tell('would start %s (%s): %s' % (args['name'], key, '; '.join(
                '%s=%s' % (k, v) for k, v in sorted(args.items()) if v not in (None, '', False))))
            continue
        try:
            S.start(settings, host, permission_mode=permission_mode, **args)
        except Exception as e:                       # one failed window never skips the rest or sessions.json
            log('FAILED to start %s : %s' % (key, why(e)))
            continue
        log('started %s (%s) on account %s' % (args['name'], key, acct))
        entry['account'], entry['name'], changed = int(acct), args['name'], True
    if changed and not dry_run:
        try:
            state.write_json(state.path(settings, state.SESSIONS), sessions)
        except Exception as e:
            log('FAILED to write sessions.json : %s' % why(e))
    return out
