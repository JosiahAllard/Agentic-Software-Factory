"""kitlib.hubjobs.unblock_conditions: the hub server's check of the backlog's hold end conditions
(docs/hub-push.md "Timed jobs", docs/backlog.md "block --until").

  make(sources) -> jobs.Job          the job; launcher.repos is read at each run
  UnblockJob(roots, readers, ...)    its run(ctx): one pass
  Readers(hub_store, plugin_root, record_closed, today=None)
                                     what a condition is read against (conditions.evaluate),
                                     and a hub ask's state for the legacy step (hub_status,
                                     bound_asks)

`block ID --on M --until "<condition>"` writes `until: M <condition>` on a record. Every EVERY_S
the job reads each repository's store (launcher.repos, the store coord_restart.store_root
names; no fetch: the hub's own backlog fetch keeps the local copy fresh) and, on each blocked
record, each `until` line whose member the record is still blocked on. A condition that is one of
the forms kitlib/backlog/conditions.py reads, and is met, clears that member: one store commit
under Session: hub-condition with the reason `condition met: <condition>`
(kitlib.hubsite.recordwrite.condition_met, which re-reads the record and writes nothing when the
line is gone), then one `unblocked` job push to that repository's coordinator, detail `<repo>:<ID>`. The commit drops the
`until` line, so the next pass finds nothing to do: a rerun is idempotent. An `owner` member holds
one line per ask (conditions.SEVERAL, read as AND): a met line of several drops only that line
and the hold stays, with no push (recordwrite.condition_met's "dropped"); its last line clears it.

Never acted on: free text (not one of the forms), a member the record is not blocked on, an
`owner` member with any condition but a to-do, a question or an approval (the owner's own act, or
that ask gone: no other reading clears the owner's hold), a condition holding a machine path
(kitlib.machinepaths: the store refuses it in the unblock's reason), and a condition that cannot
be told (a hub document, a store or the plugin export root that cannot be read, a path that is
not on a local drive (on Linux, not absolute or starting with `//`) after its %VAR% expansion or has a `..` part: conditions.evaluate's None). A coordinator
learns of the opened record from coord_restart's backlog wake (a stopped coordinator whose offer
gained it is restarted); a live one gets no push of its own.

An `approval:A-n decided` line is met when the approval is approved, denied or consumed
(conditions.DECIDED). A hub ask that will never be met ends its line the same way, with the
reason `<gone>: <condition>` (ask_gone): a to-do, question or approval deleted from the hub store
(ASK_DELETED: the store's id counter has reached its id, so the store gave it), or an approval
that expired undecided (ASK_EXPIRED). The record comes back into `next`, and an owner hold that
is still needed is asked again.

Where each condition is read: a to-do, question or approval, the hub store's document on disk
(read only, `<store>/todos/<T-n>.json`, `<store>/questions/<Q-n>.json`,
`<store>/approvals/<A-n>.json`: the store writes each with
os.replace, so a read sees a whole document); a record, the named repository's store (closed: gone
from it, with a commit that removed it: a file missing with no commit is not closed); a path,
the file system; a plugin folder, the plugin
export root (kitlib.pluginsource.layout settings, `export_dir`).

The legacy step, on each store after its conditions: a hold an older plugin wrote with no end
the kit checks (conditions.legacy_end: `deliberate`, `upstream:`, a free-text or missing `until`,
an `owner` hold with no owner-event line, a park with no question). An owner hold whose cited or
bound hub asks (record.hold_citations; Readers.bound_asks) are still open is bound to them
(recordwrite.bind: one `until: owner <event>` line each, read as AND), so it ends as any owner
hold does. Any other such hold lapses LAPSE_DAYS after it was set (Store.blocked_at: the day and
Session: of its block commit), never before conditions.LEGACY_FROM + LAPSE_DAYS
(recordwrite.lapse: the member cleared, or the park opened, with a `Lapsed (` body line that
`next` shows). An owner hold never lapses while an ask it cites is open, and waits while the hub
cannot be read. The note names each bind, each lapse and the day the others lapse.

Outcomes (kitlib.hubsite.jobs): nothing met is a skip; an unblock, a bind or a lapse is a success
whose note names the records. A store that cannot be read, or a write the store refused, is a failure once the
pass has done what it could (health shows it; the runner pushes `failing` at the third in a row).
A repository launcher.repos names whose store cannot be found is a note, not a failure.
"""
import json
import ntpath
import os
import re

from kitlib import platform as kplatform
from kitlib.hubsite import jobs

NAME = 'unblock-conditions'
EVERY_S = 300
EVENT = 'unblocked'
NOTE_MAX = 200
# A path condition is read only on a local drive (a drive letter, a colon, then a slash or a
# backslash; on Linux, an absolute path not starting with `//`): a UNC path (`\\host\share`) would
# have the hub reach a network host every pass.
LOCAL_DRIVE = re.compile(r'^[A-Za-z]:[\\/]')


class ConditionsFailed(Exception):
    """A store that could not be read, or a write that did not go through."""


class Readers(object):
    """conditions.evaluate's readers. `hub_store` is the hub store folder (None: to-dos,
    questions and approvals cannot be told), `plugin_root` the plugin export root (None: plugin folders cannot
    be told), `record_closed(repo, rid)` True, False or None."""

    def __init__(self, hub_store, plugin_root, record_closed, today=None):
        self.hub_store = hub_store
        self.plugin_root = plugin_root
        self.record_closed = record_closed
        self._today = today
        self._bound = None
        self._counters = None
        self._aside = {}

    def today(self):
        """The local day, `yyyy-mm-dd`: a `date:` condition and the legacy step's clock."""
        if self._today is None:
            import datetime
            self._today = datetime.date.today().isoformat()
        return self._today

    def hub_status(self, hub_id):
        """conditions.legacy_end's reading of hub ask `hub_id` (Q-, T- or A-): OPEN while it asks
        the owner (a question or to-do `open`, an approval `pending`), ENDED for any other status,
        and for a document that is not there, ABSENT (deleted) or NEVER (an id the store never
        gave), or None (a damaged copy set aside: _missing); None when it cannot be told. The
        legacy step and ask_gone both read it: only ABSENT is an ask gone."""
        from kitlib.backlog import conditions as condmod
        coll = {'Q': 'questions', 'T': 'todos', 'A': 'approvals'}.get((hub_id or ' ')[0])
        if coll is None or not self.hub_store or not os.path.isdir(os.path.join(self.hub_store, coll)):
            return None
        if not os.path.exists(os.path.join(self.hub_store, coll, hub_id + '.json')):
            return self._missing(coll, hub_id)
        status = self._status(coll, hub_id)
        if status is None:
            return None
        return condmod.OPEN if status in ('open', 'pending') else condmod.ENDED

    def _missing(self, coll, hub_id):
        """hub_status of ask `hub_id` of collection `coll` whose document is not in the hub store:
        None while the store holds a damaged copy (set aside in `_corrupt/<collection>/`:
        kitlib.hubsite.store set_aside_ids; the ask is still there) or its `_meta.json` cannot
        be read; ABSENT, deleted, when the store gave the id (its counter has reached it and it is
        not below the store's floor, ID_FLOOR: a counter starts there); NEVER otherwise (an id
        from before the store, or another store's). Read once a pass."""
        from kitlib.backlog import conditions as condmod
        from kitlib.hubsite import store as hstore
        if self._counters is None:
            try:
                with open(os.path.join(self.hub_store, hstore.META_NAME),
                          encoding='utf-8-sig') as f:
                    meta = json.load(f)
            except FileNotFoundError:
                meta = {}                   # a store that has given nothing yet
            except (OSError, ValueError):
                meta = None
            got = meta.get('counters') if isinstance(meta, dict) else None
            self._counters = (got if isinstance(got, dict) else {}) if meta is not None else False
            self._aside = hstore.set_aside_ids(self.hub_store)
        prefix, number = hub_id[:1], hub_id[2:]
        if self._counters is False or hub_id in self._aside.get(coll, ()) or not number.isdigit():
            return None
        top = self._counters.get(prefix)
        top = top if isinstance(top, int) and not isinstance(top, bool) else 0
        return (condmod.ABSENT if hstore.ID_FLOOR.get(prefix, 1) <= int(number) <= top
                else condmod.NEVER)

    def bound_asks(self, repo, rid):
        """The ids of the hub's open asks (questions, to-dos, approvals) bound to record `rid` of
        `repo` (their `record`), read once a pass and only when a legacy owner hold asks."""
        if self._bound is None:
            self._bound = self._scan_bound()
        return list(self._bound.get(((repo or '').lower(), rid), ()))

    def bound_now(self, repo, rid):
        """bound_asks read afresh, not once a pass: the lapse of an owner hold asks it inside its
        write, so an ask posted bound to the record since the pass began keeps the hold."""
        return list(self._scan_bound().get(((repo or '').lower(), rid), ()))

    def _scan_bound(self):
        """{(repo lowercased, rid): [hub id]} of every open ask bound to a record."""
        got = {}
        for coll in ('questions', 'todos', 'approvals'):
            folder = os.path.join(self.hub_store, coll) if self.hub_store else None
            try:
                names = sorted(os.listdir(folder)) if folder else []
            except OSError:
                names = []
            for name in names:
                if not name.endswith('.json'):
                    continue
                doc = self._doc(coll, name[:-len('.json')])
                record = doc.get('record') if doc else None
                if (isinstance(record, dict) and doc.get('status') in ('open', 'pending')
                        and isinstance(record.get('repo'), str)):
                    key = (record['repo'].lower(), record.get('id'))
                    got.setdefault(key, []).append(str(doc.get('id') or name[:-5]))
        return got

    scope = None            # (store root, snapshot) of the repository being read: `at`
    why = None              # why the last resource_free could not tell
    _read = None            # the scope's resource reads, made once per `at`: capacity, remote, split

    def at(self, root, snap):
        """Read `resource:` conditions against the store at `root`, read as `snap`. The resource
        reads (`.kit.json`, git) are made once per `at` pass and shared by every `resource:`
        condition read in it; the next `at` starts them afresh."""
        self.scope = (root, snap)
        self._read = {}

    def resource_free(self, name):
        """True when fewer live pulls use resource `name` than `.kit.json` backlog.resources
        declares for it (offer.resource_load's count), False when every unit is taken, None when
        that cannot be told (`why` says why): no store, a `.kit.json` that cannot be read, a name it
        does not declare, or git that cannot tell which pulls are live. The `.kit.json` and git
        reads are made once per `at`, whatever number of `resource:` conditions ask."""
        from kitlib import config as kconfig
        from kitlib.backlog import offer, opener
        self.why = None
        if self.scope is None:
            self.why = 'no store is being read'
            return None
        root, snap = self.scope
        read = self._read
        if 'config' not in read:
            try:
                read['config'] = (opener.repo_resources(root), kconfig.load(root).remote)
            except Exception:           # noqa: BLE001 - not told: the condition waits
                read['config'] = None
        if read['config'] is None:
            self.why = '.kit.json cannot be read'
            return None
        capacity, remote = read['config']
        if name not in capacity:
            self.why = '.kit.json does not declare resource %s' % name
            return None
        if 'split' not in read:
            read['split'] = offer.in_flight_split(snap, root, remote)
        holding, _dead, git_why = read['split']
        if git_why:
            self.why = 'git cannot tell which pulls are live (%s)' % git_why
            return None
        return len(offer.resource_load(holding, capacity)[name]) < capacity[name]

    def branch_landed(self, name):
        """True when branch `name`'s landing merge is on the code main's first-parent history (the
        `<code_remote>/<code_main>` of the store at `at`, as last fetched: also in the PM data
        worktree, where the code lands on the main checkout's), False when it is not, None when
        no store is being read or git cannot say. The store is opened once per `at`."""
        from kitlib.backlog import opener, plan_narrow
        if self.scope is None:
            return None
        read = self._read
        try:
            if 'ctx' not in read:
                read['ctx'] = opener.open_store(self.scope[0], fetch=False, probes=opener.NO_PROBES)
            ctx = read['ctx']
            sha = plan_narrow._code_main(ctx)[1]
            return plan_narrow.landing_merge(ctx.root, ctx.code_main, name, rev=sha) is not None
        except Exception:               # noqa: BLE001 - not told: the condition waits
            return None

    def _doc(self, coll, doc_id):
        if not self.hub_store:
            return None
        try:
            with open(os.path.join(self.hub_store, coll, doc_id + '.json'), encoding='utf-8-sig') as f:
                doc = json.load(f)
        except (OSError, ValueError):
            return None
        return doc if isinstance(doc, dict) else None

    def _status(self, coll, doc_id):
        doc = self._doc(coll, doc_id)
        status = doc.get('status') if doc is not None else None
        return status if isinstance(status, str) else None

    def todo_status(self, tid):
        return self._status('todos', tid)

    def question_status(self, qid):
        return self._status('questions', qid)

    def approval_status(self, aid):
        """The approval's stored status (conditions.DECIDED ends the hold), or None."""
        return self._status('approvals', aid)

    def approval_expired(self, aid, now=None):
        """True when approval `aid` is still stored `pending` and expired undecided
        (kitlib.ownerfiles.approvals status_at at `now`, default the current time): ask_gone."""
        doc = self._doc('approvals', aid)
        if doc is None or doc.get('status') != 'pending':
            return False
        import datetime
        from kitlib.ownerfiles import approvals
        when = now or datetime.datetime.now(datetime.timezone.utc)
        return approvals.status_at(doc, when) == approvals.EXPIRED

    def path_exists(self, path):
        r"""True or False for a path on a local drive (conditions.evaluate expands its %VAR%
        first); None, cannot tell, for any other (a UNC or device path, a `..` part), which is
        never probed."""
        if not local_path(path):
            return None
        return os.path.exists(path)

    def plugin_present(self, folder):
        if not self.plugin_root:
            return None
        return os.path.isdir(os.path.join(self.plugin_root, folder))


def local_path(path):
    r"""True when `path` names a place on a local drive: a drive letter, a colon and a slash or
    backslash first (LOCAL_DRIVE), no `..` part, and
    a drive ntpath reads as a letter (not `\\?\` or `\\host\share`). On Linux: an absolute path
    that does not start with `//` and has no `..` part."""
    if not isinstance(path, str):
        return False
    if kplatform.NAME == 'linux':
        return (path.startswith('/') and not path.startswith('//')
                and '..' not in path.split('/'))
    if not LOCAL_DRIVE.match(path):
        return False
    if len(ntpath.splitdrive(path)[0]) != 2:
        return False
    return '..' not in re.split(r'[\\/]', path)


ASK_DELETED = 'ask deleted'                       # ask_gone's reasons, condition_met's `gone`
ASK_EXPIRED = 'approval expired undecided'


def ask_gone(cond, readers):
    """Why the hub ask `cond` (a Condition) waits on will never be met, which ends its line as a
    met one does: ASK_DELETED, its document is gone from the hub store (Readers.hub_status
    ABSENT: the store gave the id and the document is not there), or ASK_EXPIRED, an
    approval still stored pending past its life. None for any other condition, an ask that may
    still be met, or one that cannot be told. Asked only of a line not met."""
    from kitlib.backlog import conditions as condmod
    if cond is None or cond.kind not in condmod.OWNER_KINDS:
        return None
    status = getattr(readers, 'hub_status', None)
    if callable(status) and status(cond.target) == condmod.ABSENT:
        return ASK_DELETED
    expired = getattr(readers, 'approval_expired', None)
    if cond.kind == 'approval' and callable(expired) and expired(cond.target):
        return ASK_EXPIRED
    return None


def open_snapshot(root):
    """(snapshot, store) of the store at `root`, read with no fetch, or (None, None) for the
    implicit store (the hub writes none: kitlib.hubsite.recordwrite). A store that cannot be read
    raises."""
    from kitlib.backlog import opener
    from kitlib.hubsite import recordwrite
    ctx = opener.open_store(root, fetch=False, session=recordwrite.CONDITION_SESSION,
                            probes=opener.NO_PROBES)
    if getattr(ctx.store.backend, 'implicit', False):
        return None, None
    return ctx.store.load(), ctx.store


def watched(snap, folders=None):
    """[(rid, member, condition)] of each blocked record's `until` lines whose member it is still
    blocked on and that this job may act on (conditions.ends: a readable condition, on `owner`
    an owner event only, and no machine path in it, for the machine config's `folders`, read
    here when None). A line left out is no end (conditions.has_end, the same test), so its hold
    is a legacy one the legacy step lapses."""
    from kitlib.backlog import conditions as condmod
    from kitlib.backlog import record as rmod
    folders = machine_folders() if folders is None else folders
    out = []
    for rec in snap.readable:
        if rec.get('state') != 'blocked':
            continue
        members = rec.all('blocked_on')
        out += [(rec.id, member, cond) for member, cond in rmod.until_lines(rec)
                if member in members and condmod.ends(member, cond, folders)]
    return out


def machine_folders():
    """The machine config's `machine_path_folders` (kitlib.machinepaths.folders; unreadable: the
    defaults), read once a pass and shared by watched and the legacy step, so the two agree on
    which lines end a hold."""
    from kitlib import machinepaths
    return machinepaths.folders()[0]


def _day(epoch):
    import datetime
    return datetime.date.fromtimestamp(epoch).isoformat()


BIND_REASON = 'the open hub asks its owner hold cites'


class UnblockJob(object):
    """One pass per run. `roots()` -> ([(repo, root)], notes): the stores to read; `readers()`
    -> a fresh Readers for the pass; `write(root, rid, member, cond[, gone])` -> {"lines",
    "unblocked", "dropped"} (recordwrite.condition_met; `gone`, ask_gone's reason);
    `snapshot(root)` -> (snapshot, store) (open_snapshot); `bind(root, rid, conds, reason)` -> {"lines", "bound"} and `lapse(root, rid,
    member, since, who, open_asks)` -> {"lines", "lapsed"} (recordwrite's), the legacy step's
    writes."""

    def __init__(self, roots, readers, write=None, snapshot=None, bind=None, lapse=None):
        self.roots = roots
        self.readers = readers
        self.write = write
        self.snapshot = snapshot or open_snapshot
        self.bind = bind
        self.lapse = lapse

    def _legacy(self, ctx, readers, repo, root, snap, store, out, folders=None):
        """The legacy step on one store (module docstring): bind, lapse, or note the day it
        lapses. `out`: {"bound", "lapsed", "waits", "failed"} lists, added to. `folders`: the
        pass's machine_folders, so a line watched leaves out is no end here either. An owner
        hold's lapse reads the hub's open asks bound to the record again inside its write
        (Readers.bound_now), so an ask posted since this pass read the hub keeps it."""
        from kitlib.backlog import conditions as condmod
        from kitlib.backlog import record as rmod
        from kitlib.backlog.errors import Failure
        from kitlib.hubsite.store import HubError
        today = readers.today() if callable(getattr(readers, 'today', None)) else None
        status = getattr(readers, 'hub_status', None) or (lambda _i: None)
        bound_of = getattr(readers, 'bound_asks', None) or (lambda _r, _i: [])
        bound_now = getattr(readers, 'bound_now', None) or (lambda _r, _i: [])
        blocked_at = getattr(store, 'blocked_at', None)
        for rec in snap.readable:
            if rec.get('state') not in ('blocked', 'parked'):
                continue

            def start(member, rec=rec):
                note = rmod.hold_note(rec, member)
                got = blocked_at(rec.id, note.members if note else member, snap) \
                    if blocked_at else None
                return (_day(got[0]), got[1]) if got else (None, None)
            owner = condmod.SEVERAL in rec.all('blocked_on')
            try:
                got = condmod.legacy_end(
                    rec, today, start, status,
                    bound=bound_of(repo, rec.id) if owner else (),
                    cites=[i for i in rmod.hold_citations(rec) if condmod.owner_form(i)],
                    folders=folders)
            except Failure:
                out['waits'].append(('history unread', '%s:%s' % (repo, rec.id)))
                continue
            name = '%s:%s' % (repo, rec.id)
            try:
                if got.binds and self.bind(root, rec.id, got.binds, BIND_REASON).get('bound'):
                    out['bound'].append('%s (%s)' % (name, ', '.join(got.binds)))
                for member, since, who in got.lapses:
                    asks = (lambda rid=rec.id: bound_now(repo, rid)) \
                        if member == condmod.SEVERAL else None
                    if self.lapse(root, rec.id, member, since, who, asks).get('lapsed'):
                        out['lapsed'].append('%s %s' % (name, member))
                        ctx.event(EVENT, name)
            except HubError as e:
                out['failed'].append('%s: %s' % (name, e.message))
                continue
            for _member, day in got.waits:
                out['waits'].append((day or 'hub unread', name))

    def __call__(self, ctx):
        from kitlib.backlog import conditions as condmod
        from kitlib.hubsite.store import HubError
        write = self.write
        if write is None or self.bind is None or self.lapse is None:
            from kitlib.hubsite import recordwrite
            write = write or recordwrite.condition_met
            self.bind = self.bind or recordwrite.bind
            self.lapse = self.lapse or recordwrite.lapse
        roots, notes = self.roots()
        readers = self.readers()
        done, dropped, failed, count, unread = [], [], [], 0, []
        legacy = {'bound': [], 'lapsed': [], 'waits': [], 'failed': failed}
        folders = None
        for repo, root in roots:
            if ctx.stop.is_set():
                break
            try:
                snap, store = self.snapshot(root)
            except Exception as e:      # noqa: BLE001 - one store's fault leaves the others
                failed.append('%s: the store could not be read (%s)' % (repo, type(e).__name__))
                continue
            if snap is None:
                continue
            seed = getattr(getattr(readers, 'record_closed', None), 'seed', None)
            if callable(seed):
                seed(repo, snap, store)     # a `record:` condition reuses this load
            at = getattr(readers, 'at', None)
            if callable(at):
                at(root, snap)
            folders = machine_folders() if folders is None else folders
            for rid, member, cond in watched(snap, folders):
                count += 1
                parsed = condmod.parse(cond)
                met = condmod.evaluate(parsed, readers)
                if met is None and parsed.kind == 'resource':
                    unread.append('%s:%s: %s not told (%s)' % (
                        repo, rid, parsed.target, getattr(readers, 'why', None) or 'unknown'))
                gone = None if met is True else ask_gone(parsed, readers)
                if met is not True and gone is None:
                    continue
                try:
                    out = write(root, rid, member, cond, gone) if gone else                         write(root, rid, member, cond)
                except HubError as e:
                    failed.append('%s:%s: %s' % (repo, rid, e.message))
                    continue
                if out.get('unblocked'):
                    done.append('%s:%s' % (repo, rid))
                    ctx.event(EVENT, '%s:%s' % (repo, rid))
                elif out.get('dropped'):
                    # one `owner` line of several met: the line goes, the hold stays (no push)
                    dropped.append('%s:%s' % (repo, rid))
            if not ctx.stop.is_set():
                self._legacy(ctx, readers, repo, root, snap, store, legacy, folders)
        waits = {}
        for day, name in legacy['waits']:
            waits.setdefault(day, []).append(name)
        note = '; '.join(
            unread      # first: the cut below must not drop why a condition is not told
            + (['unblocked %s' % ', '.join(done)] if done else [])
            + (['line met, still held: %s' % ', '.join(dropped)] if dropped else [])
            + (['bound %s' % ', '.join(legacy['bound'])] if legacy['bound'] else [])
            + (['lapsed %s' % ', '.join(legacy['lapsed'])] if legacy['lapsed'] else [])
            + ['legacy holds lapse %s: %s' % (day if day[0].isdigit() else '(%s)' % day,
                                              ', '.join(waits[day])) for day in sorted(waits)]
            + notes)[:NOTE_MAX]
        if failed:
            raise ConditionsFailed('; '.join(failed + ([note] if note else []))[:NOTE_MAX * 2])
        if not done and not dropped and not legacy['bound'] and not legacy['lapsed']:
            return jobs.Skip(('no condition met (%d watched)' % count
                              + ('; ' + note if note else ''))[:NOTE_MAX])
        return note


def repo_roots(settings):
    """([(repo, store root)], notes): launcher.repos' repositories, each once per store root (two
    repositories sharing a store read it once, under the first name)."""
    from kitlib.hubjobs import coord_restart
    out, seen, notes = [], set(), []
    for repo in sorted(settings.repos):
        try:
            root = coord_restart.store_root(settings, repo)
        except coord_restart.BacklogUnread as e:
            notes.append('%s skipped: %s' % (repo, e))
            continue
        key = os.path.normcase(os.path.abspath(root))
        if key not in seen:
            seen.add(key)
            out.append((repo, root))
    return out, notes


class RecordReader(object):
    """record_closed for one pass: each repository's store read once."""

    def __init__(self, settings, snapshot=None):
        self.settings = settings
        self.snapshot = snapshot or open_snapshot
        self._read = {}

    def seed(self, repo, snap, store):
        """Take the pass's own read of `repo`'s store (UnblockJob has it already) in place of a
        second one; a read made earlier in the pass stands."""
        self._read.setdefault(repo, (snap, store))

    def __call__(self, repo, rid):
        from kitlib.hubjobs import coord_restart
        if repo not in self._read:
            try:
                root = coord_restart.store_root(self.settings, repo)
                self._read[repo] = self.snapshot(root)
            except Exception:           # noqa: BLE001 - not told: the condition waits
                self._read[repo] = (None, None)
        snap, store = self._read[repo]
        if snap is None:
            return None
        if snap.get(rid) is not None:
            return False
        try:
            gone = store.removal(rid, snap)     # committed only: a file missing is not closed
        except Exception:               # noqa: BLE001
            return None
        return True if gone else None


def plugin_root(home):
    """The plugin export root, or None when it cannot be told."""
    from kitlib.pluginsource import layout as plugin_layout
    try:
        return plugin_layout.load(home).export_dir
    except Exception:                   # noqa: BLE001 - a bad config: plugin conditions wait
        return None


def hub_store(home):
    """The hub store folder, or None when it cannot be told."""
    from kitlib.hubclient import settings as hsettings
    try:
        return hsettings.load(home=home).store
    except Exception:                   # noqa: BLE001
        return None


def make(sources):
    from kitlib.launcher import settings as lsettings
    home = getattr(sources, 'home', None)
    run = {}

    def roots():
        # the run's first read: launcher.repos loaded once per run, so a repository added after
        # the hub started is read on the next one (none: no store, a skip)
        run['settings'] = lsettings.load(home)
        return repo_roots(run['settings'])
    job = UnblockJob(roots, lambda: Readers(hub_store(home), plugin_root(home),
                                            RecordReader(run['settings'])))
    return jobs.Job(NAME, EVERY_S, job)
