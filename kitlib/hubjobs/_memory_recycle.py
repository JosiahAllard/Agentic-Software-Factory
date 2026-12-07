"""kitlib.hubjobs._memory_recycle: coord-restart's memory recycle (docs/launcher.md "Hub restart",
Memory recycle). The hub asks a running coordinator to checkpoint and post a `restart` ready record
when its session's process tree holds more private memory than launcher.memory_recycle_mb and it
is idle. coord-restart's ready pass then recycles it as it recycles any (launch.py handoff --recycle,
the successor's check-in, then the old session's stop). The name starts with '_', so
kitlib.hubjobs.makers() does not take it for a job: RestartJob runs memory_pass only on a run that
did nothing else, on the job's one thread, so the pass never races the down loop or the ready pass.

  memory_pass(settings, hub, write, sessions, listed, records, now, notes) -> True when it asked
                                     the pass over every coordinator (below)
  tree_rows(listed, root)            [row] of the process tree of `root` (a listing row) in one
                                     listing, root first; a row older than its parent is not its
                                     child (a reused parent pid)
  late_rows(tree)                    the tree's rows created more than STANDING_S after its root:
                                     a work process (a running command, a gate, a background wait)
  work_rows(listed, live)            late_rows of the tree of a _crossover_decide.Live; [] when its
                                     row is not listed
  tree_mb(tree)                      the tree's private memory in whole MB (platform.private_bytes),
                                     None when the root's cannot be read; a child gone is skipped
  hub_asked(mark, live, record)      True when `record` is a `restart` record posted after the
                                     hub's ask (`mark`) of that same process
  queued_landing(settings, entry, name)
                                     None when no verdict `name` queued still waits to land, else
                                     the busy reason
  ask_text(key, mb, limit)           the message

Per coordinator (an agent entry with a stem), the pass reads in this order, and the first read
that settles it ends that coordinator's turn:
  1. What the run holds, never noted (each is another path's): autostart off; not exactly one live
     session of the stem; RECYCLE_CAP recycles in CAP_WINDOW_S already (a session that stood down
     would never be restarted); a crossing open for the key (usage_crossover.open_crossings); a
     ready record taken (`ready` with a kind); its newest hand-off record newer than the session's
     start and either a `handoff` (a checkpoint the usage crossover asked for) or a `restart` or
     `stop` that the ready pass has not judged (C-number above `ready.c`).
  2. Memory, from the run's own listing: the root unread is noted and nothing asked; at or under
     the limit is noted.
  3. Over the limit: the transcript (main and subagent writes, the host's finder): missing,
     unreadable or written in the last IDLE_S is busy; the hub's own ask of this process (the
     `memory` mark) with no write since is not asked again; a work process (late_rows) is busy; a
     verdict of its own still waiting to land is busy (an unreadable queue or main counts too).
Then the crossings are read again, the mark {pid, created, asked_at, mb} is written to
coord-restart.json, and the message is delivered. A busy session writes nothing and is read again
on the next run. The message lets the session decline: with an agent unreported, a gate or landing
waited on or a task half done it posts nothing and carries on. A later write, then IDLE_S of quiet,
allows the next ask, so a delivery that failed waits for the session's next write. Notes carry the
key, MB and fixed reasons only.
"""
from kitlib import platform
from kitlib.hubjobs import _crossover_decide as D
from kitlib.hubjobs import coord_restart as C
from kitlib.launcher import lookup, state

IDLE_S = 30 * 60                 # transcript quiet; below the hourly fill check, which writes it
STANDING_S = 300                 # a child created this long after the root is a work process
MB = 1 << 20
ASK = ("The hub's memory recycle: this session's processes hold %(mb)d MB of private memory, over the "
       'limit of %(limit)d MB. If no agent of yours is unreported, no gate or landing is waited on and no task '
       'is half done: checkpoint with skill session-handoff, post your state note with hub_handoff_ready (kind '
       'restart, from %(key)s), or `hub.py handoffs add --kind restart --state <path> --from %(key)s`, and go '
       'idle; the hub starts your successor on this account. Otherwise post nothing and carry on: the hub asks '
       'again later.')


def ask_text(key, mb, limit):
    return ASK % {'key': key, 'mb': mb, 'limit': limit}


def tree_rows(listed, root):
    kids = {}
    for r in listed:
        kids.setdefault(r.get('ParentProcessId'), []).append(r)
    out, todo, seen = [root], [root], {root.get('ProcessId')}
    while todo:
        parent = todo.pop()
        born = C.row_created(parent)
        for r in kids.get(parent.get('ProcessId'), ()):
            t = C.row_created(r)
            if r.get('ProcessId') in seen or born is None or t is None or t < born:
                continue
            seen.add(r.get('ProcessId'))
            out.append(r)
            todo.append(r)
    return out


def late_rows(tree):
    born = C.row_created(tree[0]) if tree else None
    if born is None:
        return []
    return [r for r in tree[1:] if (C.row_created(r) or born) - born > STANDING_S]


def _root(listed, live):
    return next((r for r in listed or () if (r.get('ProcessId'), r.get('Created')) == (live.pid, live.created)),
                None)


def work_rows(listed, live):
    root = _root(listed, live)
    return late_rows(tree_rows(listed, root)) if root is not None else []


def tree_mb(tree):
    total = 0
    for i, r in enumerate(tree):
        got = platform.private_bytes(r.get('ProcessId'))
        if got is None and i == 0:
            return None
        total += got or 0
    return total // MB


def _same(mark, live):
    return isinstance(mark, dict) and (mark.get('pid'), mark.get('created')) == (live.pid, live.created)


def hub_asked(mark, live, record):
    at = C.item_epoch(record or {})
    return (_same(mark, live) and (record or {}).get('kind') == 'restart' and at is not None
            and D._number(mark.get('asked_at')) and at > mark['asked_at'])


def queued_landing(settings, entry, name):
    from kitlib.coordstate import render
    from kitlib.git import repo
    top = settings.repos.get(entry.get('repo'))
    if not top:
        return 'queue unread'
    common, _why = repo.common_dir(top)
    main, _why = render.main_as_fetched(top) if common else (None, None)
    if main is None:
        return 'queue unread'
    waiting, _why = render.queued_for(common, name, main)
    if waiting is None:
        return 'queue unread'
    return 'queued landing' if waiting else None


def _held(entry, live, ready, newest, crossing, now):
    """True when step 1 (module docstring) settles it: another path's, nothing noted."""
    if entry.get('autostart') is False or len(live) != 1 or crossing or 'kind' in ready:
        return True
    if len(D.recent(ready.get('recycles'), now)) >= C.RECYCLE_CAP:
        return True
    kind = (newest or {}).get('kind')
    if kind != 'handoff' and not (kind in C.READY_KINDS and D.c_number(newest) > ready.get('c', -1)):
        return False
    at, born = C.item_epoch(newest), C.row_created({'Created': live[0].created})
    return at is None or born is None or at > born


def memory_pass(settings, hub, write, sessions, listed, records, now, notes):
    """The pass (module docstring): `hub` coord_restart.HubReads with deliver, handoffs and finder;
    `write(records)` writes coord-restart.json; `listed` the run's process rows. True when a
    session was asked."""
    from kitlib.hubjobs import usage_crossover      # it imports coord_restart
    if hub.deliver is None or hub.handoffs is None or hub.finder is None:
        return False
    newest, find = hub.handoffs(), hub.finder()
    if newest is None or find is None:
        return False
    limit = settings.memory_recycle_mb
    crossings = usage_crossover.open_crossings(settings)
    lives = [D.Live(n, p.get('ProcessId'), p.get('Created'))
             for n, p in ((lookup.rc_name(p.get('CommandLine')), p) for p in lookup.launched(listed)) if n]
    asked = False
    for key, entry in state.entries(sessions):
        if not entry.get('agent') or not entry.get('stem'):
            continue
        rec = records.get(key) or {}
        ready = rec.get('ready') if isinstance(rec.get('ready'), dict) else {}
        live = [l for l in lives if C.of_stem(l.name, entry['stem'])]
        if _held(entry, live, ready, newest.get(key), key in crossings, now):
            continue
        one = live[0]
        tree = tree_rows(listed, _root(listed, one))     # its row is listed: `lives` came from it
        mb = tree_mb(tree)
        if mb is None:
            notes.append('%s: memory not read' % key)
            continue
        if mb <= limit:
            notes.append('%s: memory %d MB under %d MB' % (key, mb, limit))
            continue
        q = C.transcript_ages(find, [one.name], now).get(one.name)
        mark = rec.get('memory')
        if q is None or q == D.UNREADABLE or q < IDLE_S:
            busy = 'transcript'
        elif _same(mark, one) and D._number(mark.get('asked_at')) and now - q <= mark['asked_at']:
            notes.append('%s: memory %d MB over %d MB, asked already, no write since' % (key, mb, limit))
            continue
        elif late_rows(tree):
            busy = 'work process'
        else:
            busy = queued_landing(settings, entry, one.name)
        if busy:
            notes.append('%s: memory %d MB over %d MB, busy (%s)' % (key, mb, limit, busy))
            continue
        if key in usage_crossover.open_crossings(settings):
            continue
        records.setdefault(key, {})['memory'] = {'pid': one.pid, 'created': one.created, 'asked_at': now, 'mb': mb}
        write(records)                  # before the message: a hub restart does not ask again at once
        sent = hub.deliver(one.name, ask_text(key, mb, limit))
        notes.append('%s: memory %d MB over %d MB, idle: %s' % (
            key, mb, limit, 'asked to restart' if sent else 'ask not delivered'))
        asked = True
    return asked
