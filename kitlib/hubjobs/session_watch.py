"""kitlib.hubjobs.session_watch: the hub server's session watch job, the machine's one session
watcher. It runs the session checks (kitlib.pmwatch Watcher, docs/session-watch.md) on the code
the hub loaded and raises their events as job events: a session's idle or stopped and a failed background run go
to the coordinator of their repository, the rest to nobody, and its health shows them all
(docs/hub-push.md "Timed jobs").

  make(sources) -> jobs.Job      the job, or None when the default host has no watcher readers
  SessionWatch(host, ...)        its run(ctx): one Watcher poll, and the push of its events

Checks: BGFAIL, OVERRUN, LOCKNOTICE, USAGE and RESET, IDLE and STOPPED, REMOTE, LIMIT, and the
Watcher's own ERROR (a check that failed three times running). The plugin export and the hub's own stale
code are other jobs' events (`plugin-refresh behind`, `hub stale-code`). Config is the
machine config's "pm_watch" keys: sessions_file (unset: every run is a Skip), alerts_dir,
state_file.

State: the job's own file, <pm_watch state_file>.hub.json, loaded at the first
run and replaced whole after every poll. A fresh one records Watcher.start's baseline, so the
first run is silent (REMOTE excepted); a hub restart reads it back, so nothing is
reported twice. An unreadable one is a fresh baseline.

Push: through ctx.event. An idle or stopped event of a session sessions.json gives a repo (not a
coordinator: its own would wake itself) and a bgfail or overrun event whose alert names its repo
(the line's `repo=`) are one push each, the word and `<repo>:<subject>` as the detail: to that
repo's coordinator (kitlib.hubsite.push JOB_EACH). Any other event is as before, at most one push for
all of them: its kind as the word (usage, reset, locknotice, remote, limit, error) and its
subject (account, run or notice id, the failed check) as the detail, to nobody; a usage or reset event's detail is
<account>:<window>:<percentage now> (`2:seven_day:96`; a reset is always the weekly window), in
push.field's characters. Several give `events` with their count. The event lines themselves are
free text, so they never go in a push: the run's note, health's
jobs.session-watch.note, lists the last RECENT_MAX pushed ones with their times, so a push the
worker replaced before it was written hides nothing.

Failures: a check that raises is the Watcher's (ERROR on its third in a row); what escapes (the
config, the Watcher's build or start, the state write) is the job's failure (kitlib.hubsite.jobs:
`failing` at the third). The state is written after the push, so a write that fails never
swallows the run's events.
"""
import collections
import re
import time

from kitlib import pmwatch as W
from kitlib.hubclient import ownersettings
from kitlib.hubsite import jobs

NAME = 'session-watch'
EVERY_S = 60                        # the Watcher's own timers pace each check
RECENT_MAX = 20                     # pushed event lines kept in the note
STATE_SUFFIX = '.hub.json'
_SUBJECT_SKIP = ('account', 'run')
# kitlib.pmwatch usage_events' lines: account, window, percentage now
_USAGE = re.compile(r'USAGE account (\w+) (five_hour|seven_day) \d+% \(now (\d+)%\)$')
_RESET = re.compile(r'RESET account (\w+) \(weekly \d+% -> (\d+)%\)$')


def host_module():
    """The default host's watcher readers (newest_finder, rc_records, default_alerts_dir, PRELOAD):
    <its adapter package>.<its name>_host. A host without
    one gives ImportError. kitlib never imports a host statically: kitlib.host.registry.host_module
    imports it by the name the registry gives, as kitlib/machinesetup/extras.py managed_path
    imports the adapter."""
    from kitlib.host import registry
    return registry.host_module()


def make(sources):
    try:
        host = host_module()
    except (ImportError, AttributeError, OSError, ValueError):     # registry.RegistryError
        return None
    # sources.settings is read at each check: the hub sets it once its store is open
    return jobs.Job(NAME, EVERY_S, SessionWatch(
        host, settings=lambda: (getattr(sources, 'settings', None) or dict)()))


ROUTED = ('idle', 'stopped', 'bgfail', 'overrun')     # the words pushed to a repo's coordinator
_REPO = re.compile(r'(?:BGFAIL|OVERRUN) run (\S+) repo=(\S+)')


def pushes_of(events, repos):
    """[(word, detail)] of one run's pushes: module docstring "Push". `repos` is {session name:
    repo} (kitlib.pmwatch session_repos). A routed event with no repo is not pushed."""
    out, rest = [], []
    for line in events:
        word, subject = push_of([line])
        if word not in ROUTED:
            rest.append(line)
            continue
        m = _REPO.match(line)
        repo = m.group(2) if m else repos.get(subject)
        if repo and subject:
            out.append((word, '%s:%s' % (repo, subject)))
    return out + ([push_of(rest)] if rest else [])


def push_of(events):
    """(word, detail) of one run's push: module docstring "Push"."""
    if len(events) != 1:
        return 'events', str(len(events))
    m = _USAGE.match(events[0])
    if m:
        return 'usage', '%s:%s:%s' % m.groups()
    m = _RESET.match(events[0])
    if m:
        return 'reset', '%s:seven_day:%s' % m.groups()
    parts = events[0].split()
    rest = [p for p in parts[1:3] if p not in _SUBJECT_SKIP]
    return parts[0].lower(), (rest[0].rstrip(':') if rest else None)


class SessionWatch(object):
    """run(ctx) is the job. Every part a test replaces is an argument: `host` the watcher readers
    (host_module), `config()` the "pm_watch" dict (default kitlib.pmwatch.load_config),
    `notice_dir()` the lock notice folder (default configured_notice_dir), `usage` the usage
    reader (default kitlib.pmwatch.usage when the config has a launcher key, else none), `rc` the
    REMOTE check (None: rc_check over the host's records; False: none), `clock` epoch seconds,
    `settings()` the hub store's settings/ documents (default none), whose coordinator switches
    every check applies to sessions.json's autostart (kitlib.hubclient.ownersettings)."""

    def __init__(self, host, config=None, notice_dir=None, usage=None, rc=None, clock=None,
                 settings=None):
        self.host = host
        self.settings = settings or dict
        self.config = config or W.load_config
        self.notice_dir = notice_dir or W.configured_notice_dir
        self.usage = usage
        self.rc = rc
        self.clock = clock or time.time
        self.watcher = None
        self.path = None                # the job's state file
        self.started = False
        self.recent = collections.deque(maxlen=RECENT_MAX)

    def __call__(self, ctx):
        cfg = self.config()
        sessions = cfg.get('sessions_file')
        if not sessions:
            return jobs.Skip('pm_watch.sessions_file is not set: nothing to watch')
        if self.watcher is None:
            self.path = (cfg.get('state_file') or W.default_state_file()) + STATE_SUFFIX
            self.watcher = self._build(cfg, sessions, self.path)
        now = self.clock()
        if not self.started:
            self.watcher.start(now)
            self.started = True
        events = self.watcher.poll(now)
        if events:
            stamp = time.strftime('%H:%M:%S', time.localtime(now))
            self.recent.extend('%s %s' % (stamp, e) for e in events)
            for push in pushes_of(events, W.session_repos(sessions)):
                ctx.event(*push)
        W.save_state(self.path, self.watcher.s)
        if not self.recent:
            return 'no events yet'
        return 'recent events, newest last: %s' % ' | '.join(self.recent)

    def _build(self, cfg, sessions, path):
        state = W.load_state(path)
        files = W.SessionsFile(sessions, lambda: ownersettings.toggles_from_docs(self.settings()))
        usage = self.usage
        if usage is None:
            usage = W.usage if W.launcher_configured() else (lambda: {})
        rc = self.rc
        if rc is None:
            rc = W.rc_check(files, self.host.rc_records)
        return W.Watcher(state if isinstance(state, dict) else {}, usage,
                         cfg.get('alerts_dir') or self.host.default_alerts_dir(), files,
                         self.host.newest_finder(), notice_dir=self.notice_dir(),
                         rc=rc or None, preload_modules=self.host.PRELOAD)
