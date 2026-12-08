"""Account hand-off and recycle (docs/launcher.md "Hand-off").

Run after a session has posted its hub ready record: kind handoff (or restart for a context
restart on the same account, the --recycle hand-off; stop gets no successor, so no hand-off):
it starts the successor through start.start and records the
move in sessions.json (and coordinators.json for a repo's main coordinator). The old session keeps
running idle; stop the old session once its successor has checked in (recycle prints the line); the
hub does it on a move of its usage crossover (kitlib.hubjobs.usage_crossover, which waits for the
`checkin` hand-off record the successor's first message asks for).

  --session KEY --account N|auto     a successor <stem>-a<N> on another account
  --all --account N|auto             every entry, agent sessions first, then plain ones
  --session KEY --recycle            a fresh successor on the same account (or --account):
                                     <stem>-a<N>-r<k>, k counting up from 2
  --session KEY --stem NEW ...       either of the above under a new stem: the successor is
                                     NEW-a<N> (no -r<k>: the old name has another stem), and
                                     sessions.json's stem becomes NEW
  --session KEY --state FILE ...     the note the successor is told to read, in place of the entry's
                                     'state' (the path the session replied with)
Refused: an account that is not signed in, and (without --recycle) the account the session is
already on (--all skips that entry instead), an entry without a stem (--all skips it), --stem
with --all, --state with --all, a stem that is not a name, and coordinators.json still under its old name (read
before anything starts). Files are rewritten only after the start succeeds.

  succession(booking, repo, settings, client)
        the fact a successor's stop of a machine-lock run carries (kitlib.lock.api.end_run;
        docs/lock-api.md "Who may"): which live session is the current link of the launcher key
        whose stem the run's booking session `booking` belongs to, in the run's `repo`.
"""
import re

from kitlib.launcher import accounts as A
from kitlib.launcher import lookup
from kitlib.launcher import start as S
from kitlib.launcher import state as files        # sessions.json and coordinators.json
from kitlib.launcher.settings import LaunchError
from kitlib.proc import process

_GEN = re.compile(r'-r(\d+)(\s|$)')
STEM = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z')
CHECKIN = (" Once you have read your note, record your check-in on the hub: the MCP tool hub_handoff_ready (kind checkin, "
           "state_path %s as an absolute path, from %s), or tools/hub.py handoffs add --kind checkin --state "
           "<path> --from <key>. The hub waits for that record before it stops the old session.")


def successor_name(entry, target, recycle, stem=None):
    """<stem>-a<N>, with -r<k> on a recycle under the same stem. A new stem gets no -r<k>:
    its name cannot equal the old one's."""
    if stem and stem != entry['stem']:
        return '%s-a%s' % (stem, target)
    new = '%s-a%s' % (entry['stem'], target)
    if recycle:
        m = _GEN.search(entry.get('name') or '')
        new += '-r%d' % (int(m.group(1)) + 1 if m else 2)
    return new


def successor_prompt(entry, old, new, state=None, key=None):
    """The successor's first message. `state` names the hand-off note, overriding entry['state'];
    `key`, its sessions.json key, adds CHECKIN, what the hub's usage crossover waits for."""
    state = state or entry.get('state')
    checkin = CHECKIN % (state, key) if key else ''
    if entry.get('agent'):
        return ("Start up now: run your start-up routine, read %s (the hand-off note from %s), then act on the "
                "note. Before re-dispatching work on any worktree, confirm the old session's agents there have "
                "stopped (no process with that worktree as cwd, no file changes for 5 minutes); if one is still "
                "running, wait.%s" % (state, old, checkin))
    return ('You are %s. Read your brief %s and %s, then begin.%s' % (new, entry.get('brief'), state, checkin))


def record_move(settings, sessions, coordinators, key, entry, target, new, stem=None):
    """Write the move to sessions.json, and to coordinators.json for a repo's main coordinator
    (`coordinators` None: no such file). True when it is one. The second half of a hand-off, and
    what the usage crossover finishes when a hand-off started its successor and died here."""
    main = bool(entry.get('agent')) and key == entry.get('repo')
    entry['account'] = int(target)
    entry['name'] = new
    if stem:
        entry['stem'] = stem
    files.write_json(files.path(settings, files.SESSIONS), sessions)
    if main and coordinators is not None:
        coordinators[entry['repo']] = int(target)
        files.write_json(files.path(settings, files.COORDINATORS), coordinators)
    return main


CHECKIN_KIND = 'checkin'


def succession(booking, repo, settings, client, procs=None):
    """{name, host, succeeds, repo, key, checkin} or {error}; it never raises.

    The one sessions.json key K whose stem `booking` is of (lookup.of_stem: a1 -> a2 -> a3 and
    every -r<k> are; a --stem rename is not), whose newest hand-off record on the hub (`client`,
    GET /handoffs?from=K) is a check-in, whose repo is `repo` (without case: the launcher's own
    same-repo check), and whose current name is held by exactly one live launched session
    (lookup.launched; `procs` the process rows, None: listed now). `host` is that session's
    [pid, ctime]. A check-in authenticates no one: the lock binds the fact to the stopping
    process's own tree (kitlib.lock.api.authorize)."""
    try:
        if not booking or not isinstance(repo, str) or not repo:
            return {'error': 'the run names no booking session or repo'}
        keys = [(k, e) for k, e in files.entries(files.read_sessions(settings))
                if lookup.of_stem(booking, e.get('stem'))]
        if len(keys) != 1:
            return {'error': "%s launcher sessions have a stem that %s, the run's booking session, "
                             "is of (one is needed)" % (len(keys) or 'no', booking)}
        key, entry = keys[0]
        if not isinstance(entry.get('repo'), str) or entry['repo'].casefold() != repo.casefold():
            return {'error': 'launcher session %s is of repo %s, not the run\'s %s'
                             % (key, entry.get('repo'), repo)}
        name = entry.get('name')
        if not isinstance(name, str) or not name:
            return {'error': 'launcher session %s has no name' % key}
        items = client.get('/handoffs', query={'from': key}).get('items') or []
        rec = items[-1] if items and isinstance(items[-1], dict) else None
        if rec is None or rec.get('kind') != CHECKIN_KIND:
            return {'error': 'the newest hand-off record of %s is %s, not a check-in'
                             % (key, rec.get('kind') if rec else 'none')}
        rows = lookup.find_exact(lookup.launched(lookup.list_processes() if procs is None else procs),
                                 name)
        if len(rows) != 1:
            return {'error': '%s live sessions are named %s (one is needed)' % (len(rows) or 'no', name)}
        pid = int(rows[0].get('ProcessId'))
        ctime = process.proc_ctime(pid)
        if ctime is None:
            return {'error': 'the creation time of session %s (pid %d) cannot be read' % (name, pid)}
        return {'name': name, 'host': [pid, int(ctime)], 'succeeds': booking, 'repo': entry['repo'],
                'key': key, 'checkin': rec.get('id')}
    except Exception as e:      # noqa: BLE001 - any failure to read is a refusal, said
        return {'error': 'cannot read the succession: %s: %s' % (type(e).__name__, e)}


def handoff(settings, host, session=None, account=None, all_=False, recycle=False, whatif=False, stem=None,
            state=None, home_worktree=False, permission_mode=None):
    if not all_ and not session:
        raise LaunchError('Give --session <key of sessions.json>, or --all.')
    if all_ and recycle:
        raise LaunchError('--recycle takes one --session, not --all.')
    if state is not None and all_:
        raise LaunchError('--state takes one --session, not --all.')
    if stem is not None:
        if all_:
            raise LaunchError('--stem takes one --session, not --all.')
        if not STEM.match(stem):
            raise LaunchError("--stem '%s' must be 1-64 characters of letters, digits, '_' and '-', "
                              "starting with a letter or digit." % stem)
    if not account:
        if not recycle:
            raise LaunchError('Give --account N|auto.')
        account = 'current'
    out = []
    sessions = files.read_sessions(settings)
    coordinators = files.read_coordinators(settings)  # before anything starts: a refusal here starts nothing
    if account == 'current':
        entry = sessions.get(session)
        if not isinstance(entry, dict):
            raise LaunchError("sessions.json has no entry '%s'." % session)
        target = str(entry.get('account'))
    elif account == 'auto':
        target, _ = A.pick(settings, host.now())
        out.append('auto picked account %s' % target)
    else:
        target = str(account)
    settings.account_dirs(target)                      # an account launcher.accounts knows
    if not A.account_signed_in(settings, target):
        raise LaunchError('Account %s is not signed in (no %s in %s).'
                          % (target, A.CREDENTIALS, ' or '.join(settings.account_dirs(target))), out)
    if all_:
        real = files.entries(sessions)
        keys = [k for k, v in real if v.get('agent')] + [k for k, v in real if not v.get('agent')]
    else:
        keys = [session]
    if home_worktree:                                  # every successor checked before any starts
        for key in keys:
            S.check_home_entry(settings, sessions.get(key))
    done, stops = [], []
    for key in keys:
        entry = sessions.get(key)
        if not isinstance(entry, dict):
            raise LaunchError("sessions.json has no entry '%s'." % key, out)
        other = files.host_note(entry)
        if other:                   # no Claude successor of another host's root
            if all_:
                out.append('SKIP %s : %s, not handed off' % (key, other))
                continue
            raise LaunchError('%s: a %s session is not handed off (%s); stop it and start it again '
                              '(launch.py start --session %s).' % (key, entry.get(files.HOST), other, key), out)
        if not entry.get('stem'):
            if all_:
                out.append('SKIP %s : no stem, so no successor name' % key)
                continue
            raise LaunchError("sessions.json entry '%s' has no stem, so no successor name." % key, out)
        if str(entry.get('account')) == target and not recycle:
            if all_:
                out.append('SKIP %s : already on account %s' % (key, target))
                continue
            raise LaunchError('%s is already on account %s (%s); pick another account.'
                              % (key, target, entry.get('name')), out)
        old = entry.get('name')
        new = successor_name(entry, target, recycle, stem)
        args = S.entry_start_args(settings, key, entry, target, successor_prompt(entry, old, new, state, key),
                                  predecessor=old, name=new)
        out.append('== %s : %s (account %s) -> %s (account %s)' % (key, old, entry.get('account'), new, target))
        try:
            out += S.start(settings, host, whatif=whatif, home_worktree=home_worktree,
                            permission_mode=permission_mode, **args)
        except LaunchError as e:
            e.lines = out + e.lines
            raise
        if whatif:
            out.append('Would set sessions.json %s : account=%s name=%s%s'
                       % (key, target, new, ' stem=%s' % stem if stem else ''))
            if bool(entry.get('agent')) and key == entry.get('repo'):
                out.append('Would set coordinators.json %s = %s' % (key, target))
            continue
        record_move(settings, sessions, coordinators, key, entry, target, new, stem)
        done.append(key)
        if recycle:
            stops.append(S.stop_cmd(old, successor=new))
    if whatif:
        out.append('WhatIf: nothing started, no files changed.')
    else:
        out.append('Handed off: %s -> account %s. The old windows stay open idle until stopped.'
                   % (', '.join(done), target))
    if stops:
        out.append('Stop the old session once its successor has checked in (--dry-run first):')
        out += ['  ' + s for s in stops]
    return out
