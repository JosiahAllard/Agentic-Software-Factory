"""The launcher's state files, in launcher.state_dir (docs/launcher.md "State files"):

  sessions.json    {key: {repo, agent, stem, state, brief?, account, name, autostart?, by?}}: every
                   long-running session; handoff, start --session and reboot rewrite account
                   and name. A key
                   starting with "_" is a note. agent true runs the coordinator agent, a string
                   that agent, false a plain session. by names the key of the coordinator that
                   starts this entry itself (an extra coordinator of its repo, such as a trainer
                   session): the hub never lists it as a switch nor starts it (repo_coordinators).
                   host names the CLI it runs on (absent: hosts.json's default); another host's
                   entry is a coordinator launch.py start --session starts, which no Claude reader
                   restarts, hands off or lists as a switch (host_of, host_note).
  coordinators.json {repo: account}: the account each repo's main coordinator is on. An old
                   file's pm_session_id and pm_name (the retired PM role) are read by nothing.
  pipes.json       {name: {pid, session_id, pipe, proc_start, entrypoint, recorded_at}}: the peer
                   pipe each launched session was seen on (kitlib.launcher.pipes); a hint, never
                   a token.
  push-outbox.json, push-undelivered.jsonl
                   the hub's push worker: what it still owes each recipient, and one line per
                   push that was not written (kitlib.hubsite.push).
  *.log            stop.log and after-reboot.log, one line per action.
JSON is read with or without a BOM and written UTF-8 without one, through a temp file that is
fsynced before it replaces the file (kitlib.fs.atomic): a crash leaves the old copy or the new,
never a file of NUL bytes. read_json fails loudly on a file it cannot parse (docs/launcher.md
"State files" says how the owner clears one); the fill watch's cache reads through
kitlib.fs.quarantine.read_json instead.
"""
import datetime
import json
import os

from kitlib.fs import atomic
from kitlib.launcher.settings import LaunchError

SESSIONS = 'sessions.json'
BY = 'by'
HOST = 'host'
COORDINATORS = 'coordinators.json'


def path(settings, name):
    return os.path.join(settings.state_dir(), name)


def read_json(p):
    try:
        with open(p, encoding='utf-8-sig') as f:
            data = json.load(f)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as e:
        raise LaunchError('cannot read %s: %s' % (p, e))
    if not isinstance(data, dict):
        raise LaunchError('%s must hold a JSON object' % p)
    return data


def write_json(p, data):
    atomic.write_text(p, json.dumps(data, indent=4, ensure_ascii=False) + '\n', fsync=True)


def read_sessions(settings):
    p = path(settings, SESSIONS)
    data = read_json(p)
    if data is None:
        raise LaunchError('No %s: copy docs/launcher.sessions.example.json to it.' % p)
    return data


def read_coordinators(settings):
    """coordinators.json, or None when it is absent."""
    return read_json(path(settings, COORDINATORS))


def entries(sessions):
    """(key, entry) of the real entries: not a "_" note, an object."""
    return [(k, v) for k, v in sessions.items() if not k.startswith('_') and isinstance(v, dict)]


def extra_of(entry):
    """The key of the coordinator that starts agent entry `entry` itself (its `by`), or None."""
    by = entry.get(BY) if isinstance(entry, dict) and entry.get('agent') else None
    return by if isinstance(by, str) and by else None


UNKNOWN_HOST, NO_AGENT = 'unknown host', 'no agent'      # entry_host's problems


def entry_host(entry):
    """(host, problem) of a sessions.json entry, the one reading of its `host` field: (hosts.json's
    default, None) with no `host`; (its value, UNKNOWN_HOST) for a value hosts.json does not name;
    (its host, NO_AGENT) for another host's entry that is no coordinator (`agent`); else (its host,
    None)."""
    from kitlib.host import registry
    h = entry.get(HOST) if isinstance(entry, dict) else None
    if h is None or h == registry.default():
        return registry.default(), None
    if not isinstance(h, str) or h not in registry.names():
        return h, UNKNOWN_HOST
    return h, (None if entry.get('agent') else NO_AGENT)


def host_note(entry):
    """None for an entry of the default host (entry_host); else why a Claude reader leaves it be:
    'host <name>' (another host's root, a coordinator: launch.py start --session starts it),
    "unknown host '<v>'", or 'host <name> without agent'."""
    from kitlib.host import registry
    h, problem = entry_host(entry)
    if problem == UNKNOWN_HOST:
        return 'unknown host %r' % (h,)
    if problem == NO_AGENT:
        return 'host %s without agent' % h
    return None if h == registry.default() else 'host %s' % h


def host_of(entry, key):
    """The host whose CLI runs entry `key` (entry_host). LaunchError for a host hosts.json does not
    name, and for another host's entry that is no coordinator (`agent`)."""
    h, problem = entry_host(entry)
    if problem == UNKNOWN_HOST:
        raise LaunchError("sessions.json entry '%s': unknown host %r." % (key, h))
    if problem == NO_AGENT:
        raise LaunchError("sessions.json entry '%s': a %s entry must be a coordinator (`agent` set)." % (key, h))
    return h


def repo_coordinators(sessions):
    """[(repo, key, entry, extras, problem)], sorted by repo, one per repo with an agent entry in
    `sessions` (sessions.json's dict, or its (key, entry) pairs): the one rule of which entry is a
    repo's coordinator, the hub's one switch for that repo. It is the repo's agent entry with no
    `by`; of several, the one whose key is the repo. `extras` are the sorted keys of its `by`
    entries. An entry of another or an unknown host (host_note) is none of them. With no such entry, or several and none named after the repo, key and entry are None
    and `problem` says why (else None)."""
    pairs = sessions.items() if isinstance(sessions, dict) else sessions
    mains, extras = {}, {}
    for key, e in pairs:
        if key.startswith('_') or not isinstance(e, dict) or not e.get('agent') or host_note(e):
            continue
        repo = e.get('repo')
        if not isinstance(repo, str) or not repo:
            continue
        (extras if extra_of(e) else mains).setdefault(repo, []).append((key, e))
    out = []
    for repo in sorted(set(mains) | set(extras)):
        mine = sorted(mains.get(repo, []))
        ext = sorted(k for k, _ in extras.get(repo, []))
        named = [(k, e) for k, e in mine if k == repo]
        if len(mine) == 1 or named:
            key, entry = (named or mine)[0]
            out.append((repo, key, entry, ext, None))
        elif not mine:
            out.append((repo, None, None, ext, 'no coordinator entry: every entry of this repo has "by"'))
        else:
            out.append((repo, None, None, ext, 'several coordinator entries (%s): remove the stale ones or '
                        'mark the extras with "by" in sessions.json' % ', '.join(k for k, _ in mine)))
    return out


def log(settings, name, line, now=None):
    stamp = (now or datetime.datetime.now()).strftime('%Y-%m-%d %H:%M:%S')
    with open(path(settings, name), 'a', encoding='utf-8') as f:
        f.write('%s %s\n' % (stamp, line))
