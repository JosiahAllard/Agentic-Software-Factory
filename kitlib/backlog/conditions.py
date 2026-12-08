"""A hold's end condition that a program can check: the `until` key (docs/backlog.md "Records",
"block --until").

An `until` line is `<member> <condition>`: the `blocked_on` member it ends and, after one space,
the condition. `block ID --on M --until "<condition>"` writes it; the Action Hub's
unblock-conditions job (kitlib.hubjobs.unblock_conditions) reads it, and when the condition is met
clears that member (plan_hold.plan_condition_met). The conditions it reads:

  todo:T-n done                the hub to-do T-n is done
  question:Q-n answered        the hub question Q-n is answered (filed, logged or done count too)
  approval:A-n decided         the hub approval A-n is decided: approved, denied or consumed
                               (DECIDED); a request that expired undecided is never met,
                               and the hub's job ends its line as an ask gone, as it does a
                               to-do, question or approval deleted from the hub
  record:<repo>:<ID> closed    record ID is gone from repo's store: a commit removed it (close,
                               retire or delete)
  path:<path> exists|absent    the file or folder is there, or not; <path> is absolute, or starts
                               with a %VAR% (machine paths stay out of records), and may hold spaces
  plugin:<folder> absent       the plugin export folder <folder> is gone from the export root
  branch:<name> landed         the branch's landing merge (`Merge <name>`) is on the code main's
                               first-parent history as last fetched; `block` refuses a branch
                               that has already landed (a reused name is a new slice)
  resource:<name> free         the repo's declared resource <name> (`.kit.json` backlog.resources)
                               has a unit free: fewer live pulls use it than its capacity
  date:YYYY-MM-DD reached      today (the local day) is that day or later

Any other text is free text, which `block` refuses: every hold names an end a program checks.
A free-text line an older plugin wrote is a legacy hold (legacy_end). An `owner` member ends only
on an owner event, a to-do, a question or an approval (OWNER_KINDS): any other condition on
`owner` is refused at block time, and the job skips one.

  split(value)              (member, condition) of an until line; condition '' when it has none
  parse(text)               a Condition, or None when the text is not one of the forms
  kind_of(text)             the form a text names by its prefix (`path:` ...), readable or not
  owner_error(member, text) None, or why `member` may not end on `text`
  resource_error(text, declared)
                            None, or why a `resource:` condition names an undeclared resource
  evaluate(cond, readers)   True (met), False (not met) or None (cannot tell); only True acts
  expand(path, environ)     a path's %VAR%s filled from `environ`; None when one is not set
  cited_ids(text)           the hub ids (Q-n, T-n, A-n) a free text cites, each once
  releasable(rec, status, closed, today)
                            the blocked_on members of `rec` whose `until` end is already met
                            (`next`'s RELEASABLE lines; docs/backlog.md
                            "next: a short offer's causes")
  ends(member, cond, folders)
                            whether an `until` line ends its hold: a form, an owner event on
                            `owner`, no machine path
  has_end(rec, member, folders)
                            whether a member `rec` is held on has an end a program checks
  legacy_end(rec, today, start, status, bound, cites, legacy_from, folders)
                            what the hub does with a hold an older plugin wrote with no such end:
                            bind the open hub asks it cites, or lapse it 7 days on

Nothing here reads a file, a store or the hub: evaluate, releasable and legacy_end ask the
readers they are given.
"""
import collections
import datetime
import os
import re

KINDS = ('todo', 'question', 'approval', 'record', 'path', 'plugin', 'branch', 'resource',
         'date')
# the owner's own acts: the only end of an `owner` hold
OWNER_KINDS = ('todo', 'question', 'approval')
# The one member that holds an `until` line per ask (each owner question bound to the record, say)
# instead of one line; its lines read as AND: the hold ends when the last one is met.
SEVERAL = 'owner'
# The hub question statuses that hold the owner's answer (kitlib.hubvalidate STATUSES; the same
# set as audit_check.ANSWERED).
ANSWERED = ('answered', 'filed', 'logged', 'done')
# The stored hub approval statuses that hold the owner's decision (kitlib.ownerfiles.approvals): a
# request still stored `pending` is not decided, however long ago it expired; the hub's job ends
# the line on one that expired undecided as an ask gone (hubjobs.unblock_conditions.ask_gone).
DECIDED = ('approved', 'denied', 'consumed')

Condition = collections.namedtuple('Condition', 'kind target state')

_VAR = re.compile(r'%([A-Za-z_][A-Za-z0-9_]*)%')
_CITED = re.compile(r'\b([QTA]-[0-9]+)\b')
_FORMS = {
    'todo': re.compile(r'^todo:(T-[0-9]+) (done)$'),
    'question': re.compile(r'^question:(Q-[0-9]+) (answered)$'),
    'approval': re.compile(r'^approval:(A-[0-9]+) (decided)$'),
    'record': re.compile(r'^record:([A-Za-z0-9][A-Za-z0-9._-]*:[A-Za-z0-9][A-Za-z0-9.-]*) '
                         r'(closed)$'),
    'path': re.compile(r'^path:(\S(?:.*\S)?) (exists|absent)$'),
    'plugin': re.compile(r'^plugin:([A-Za-z0-9][A-Za-z0-9._-]*) (absent)$'),
    'branch': re.compile(r'^branch:([A-Za-z0-9][A-Za-z0-9._/-]*) (landed)$'),
    'resource': re.compile(r'^resource:([a-z0-9][a-z0-9-]*) (free)$'),
    'date': re.compile(r'^date:([0-9]{4}-[0-9]{2}-[0-9]{2}) (reached)$'),
}


def split(value):
    """(member, condition) of an `until` value: the member is its first word."""
    member, _, cond = (value or '').partition(' ')
    return member, cond


def kind_of(text):
    """The form `text` names by its prefix (`todo`, `question`, `approval`, `record`, `path`,
    `plugin`, `branch`, `resource`, `date`), or None: read before the text is parsed, so a malformed `path:...` is still a path
    condition."""
    prefix, sep, _ = (text or '').partition(':')
    return prefix if sep and prefix in KINDS else None


def parse(text):
    """The Condition `text` states, or None when it is not one of the forms (free text)."""
    kind = kind_of(text)
    if kind is None:
        return None
    m = _FORMS[kind].match(text)
    if m is None:
        return None
    target, state = m.group(1), m.group(2)
    if kind == 'path' and not (os.path.isabs(target) or _VAR.match(target)):
        return None
    if kind == 'date' and _day(target) is None:
        return None
    return Condition(kind, target, state)


def _day(text):
    """The `datetime.date` of a `yyyy-mm-dd` text, or None when it is no calendar date."""
    try:
        return datetime.date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def owner_error(member, text):
    """None, or why the hold `member` may not end on `text`: an `owner` hold ends only on an
    owner event, a to-do, a question or an approval (OWNER_KINDS)."""
    kind = kind_of(text)
    if member != 'owner' or kind is None or kind in OWNER_KINDS:
        return None
    return ('`owner` ends only on an owner event (%s), not on a `%s:` condition: the tool never '
            'clears the owner\'s hold on its own reading' % (
                ', '.join('`%s:`' % k for k in OWNER_KINDS), kind))


def resource_error(text, declared):
    """None, or why `text`, a `resource:<name> free` condition, names a resource `declared`
    ({name: capacity}, `.kit.json` backlog.resources) does not hold. Any other text is None."""
    cond = parse(text)
    if cond is None or cond.kind != 'resource' or cond.target in declared:
        return None
    return ('`resource:%s free`: .kit.json "backlog".resources does not declare `%s` (declared: %s)'
            % (cond.target, cond.target, ', '.join(sorted(declared)) or 'none'))


def expand(path, environ=None):
    """`path` with each %VAR% filled from `environ` (default os.environ), or None when one is not
    set or is empty."""
    env = os.environ if environ is None else environ
    missing = []

    def fill(m):
        v = env.get(m.group(1))
        if not v:
            missing.append(m.group(1))
            return ''
        return v
    out = _VAR.sub(fill, path)
    return None if missing else out


def evaluate(cond, readers):
    """Whether `cond` (a Condition) is met: True, False, or None when it cannot be told (a store,
    a hub document or a folder that cannot be read). `readers` gives

      todo_status(tid)            the to-do's status, or None (no such to-do, unreadable)
      question_status(qid)        the question's status, or None
      approval_status(aid)        the approval's stored status, or None (a readers object
                                  without it cannot tell an approval)
      record_closed(repo, rid)    True (a commit removed it), False (still there), None
      path_exists(path)           True or False for an absolute path, None when unreadable
      plugin_present(folder)      True or False, None when the export root is not known
      branch_landed(name)         True (its landing merge is on the code main), False, None when
                                  git or the code main cannot be read (a readers object without
                                  it cannot tell)
      resource_free(name)         True (a unit is free), False (every unit is taken), None when
                                  the capacity or the pulls cannot be read (a readers object
                                  without it cannot tell)
      today()                     the local day, `yyyy-mm-dd` (a readers object without it
                                  cannot tell a date)
    """
    if cond.kind == 'todo':
        status = readers.todo_status(cond.target)
        return None if status is None else status == 'done'
    if cond.kind == 'question':
        status = readers.question_status(cond.target)
        return None if status is None else status in ANSWERED
    if cond.kind == 'approval':
        read = getattr(readers, 'approval_status', None)
        status = read(cond.target) if callable(read) else None
        return None if status is None else status in DECIDED
    if cond.kind == 'record':
        repo, _, rid = cond.target.partition(':')
        return readers.record_closed(repo, rid)
    if cond.kind == 'path':
        path = expand(cond.target)
        if path is None or not os.path.isabs(path):
            return None
        there = readers.path_exists(path)
        return None if there is None else there == (cond.state == 'exists')
    if cond.kind == 'plugin':
        there = readers.plugin_present(cond.target)
        return None if there is None else not there
    if cond.kind == 'branch':
        read = getattr(readers, 'branch_landed', None)
        return read(cond.target) if callable(read) else None
    if cond.kind == 'resource':
        read = getattr(readers, 'resource_free', None)
        return read(cond.target) if callable(read) else None
    if cond.kind == 'date':
        read = getattr(readers, 'today', None)
        return reached(cond.target, read() if callable(read) else None)
    return None


def reached(day, today):
    """True when `today` (`yyyy-mm-dd`) is `day` or later, None when either is no calendar day."""
    then, now = _day(day), _day(today)
    return None if then is None or now is None else now >= then


# --- releasable holds (`next`) --------------------------------------------------------------------

def cited_ids(text):
    """The hub ids (`Q-n`, `T-n`, `A-n`) `text` cites, in order, each once."""
    return list(dict.fromkeys(_CITED.findall(text or '')))


def _met(hub_id, status):
    """True when the hub item `hub_id` is answered (a question), done (a to-do) or decided (an
    approval)."""
    got = status(hub_id)
    if got is None:
        return False
    if hub_id.startswith('Q-'):
        return got in ANSWERED
    if hub_id.startswith('A-'):
        return got in DECIDED
    return got == 'done'


def _shown(hub_id, status):
    return '%s %s' % (hub_id, status(hub_id))


def _names_no_ask(cond):
    """True when `cond` is one of the forms and not an owner event: its text cites no hub ask."""
    kind = kind_of(cond)
    return kind is not None and parse(cond) is not None and kind not in OWNER_KINDS


def releasable(rec, status, closed, today=None):
    """`[(member, why, reason)]` for each `blocked_on` member of `rec` whose cited end is already
    met, in the record's order:

      item:X    X is closed: `closed(X)` gives the short sha of the commit that closed it (None:
                still live, never closed, or cannot tell)
      any other the member's `until` text cites at least one hub id and every one is met: a
                question answered, filed, logged or done (ANSWERED), a to-do done, an approval
                decided (DECIDED; `next` reads no approval, so one is never met there); an `owner`
                hold's several lines (SEVERAL) are read together, so every ask must be met.
                `status(id)` gives the hub status, or None (unknown, or the hub was not read:
                never met). Or every `until` line of the member is a `date:` form `today`
                (`yyyy-mm-dd`; None: not told) has reached. A member with no `until` line, or
                one that cites no id and names no date, is not judged.

    Only `until` states a hold's end. `owner_ask` and a block's reason carry the citation the hold
    rests on, which is often the answered question that set it (a "Defer" answer), so an id there
    is the hold's ground, never its end.

    `why` is what `next` prints, `reason` the `unblock --reason` it suggests."""
    out = []
    untils = [split(v) for v in rec.all('until')]
    for member in rec.all('blocked_on'):
        if member.startswith('item:'):
            target = member[len('item:'):]
            sha = closed(target) if target else None
            if sha:
                out.append((member, '%s closed (%s)' % (member, sha), '%s closed' % target))
            continue
        conds = [cond for m, cond in untils if m == member]
        dates = [parse(c) for c in conds]
        if conds and all(d is not None and d.kind == 'date' for d in dates):
            if all(reached(d.target, today) for d in dates):
                shown = ', '.join(conds)
                out.append((member, '%s until %s' % (member, shown), shown))
            continue
        # a form that is not an owner event names no hub ask: `branch:ui/T-12-fix landed` cites none
        ids = cited_ids(' '.join(c for c in conds if not _names_no_ask(c)))
        if ids and all(_met(i, status) for i in ids):
            shown = ', '.join(_shown(i, status) for i in ids)
            out.append((member, '%s cites %s' % (member, shown), shown))
    return out


# --- a hold's end, and the holds an older plugin wrote with none ----------------------------------

def ends(member, cond, folders=None):
    """True when the `until` condition `cond` ends the hold `member` and the hub's job can act on
    it: one of the forms, an owner event on `owner`, and no machine path in it
    (kitlib.machinepaths.find with the machine config's `folders`, None: user-profile paths
    only): the unblock's reason and subject would carry one, which the store refuses, so such a
    line never lifts and is no end. The one test of a line, for has_end and the job's watch
    (kitlib.hubjobs.unblock_conditions.watched)."""
    from kitlib import machinepaths
    return (parse(cond) is not None and not owner_error(member, cond)
            and not machinepaths.find(cond, folders))


def has_end(rec, member, folders=None):
    """True when `rec` is held on `member` and that hold ends by itself: an `item:` member (it
    lifts when the item closes), or a member with an `until` line that ends it (ends, with
    `folders`). False for a member `rec` is not held on: a member a block adds gets no line it
    did not give (plan_hold.plan_block)."""
    if member not in rec.all('blocked_on'):
        return False
    if member.startswith('item:'):
        return True
    return any(m == member and ends(member, cond, folders)
               for m, cond in (split(v) for v in rec.all('until')))


# The hub's reading of a hub ask a legacy hold cites (status(id) in legacy_end): still asking the
# owner, ended by the owner's act, gone from the hub store (deleted), or an id that store never
# gave (from before it, or another store's). None is cannot tell (an unreadable hub, or a damaged
# ask the store set aside). Only OPEN keeps an owner hold from lapsing and only None waits.
OPEN, ENDED, ABSENT, NEVER = 'open', 'ended', 'absent', 'never given'
LAPSE_DAYS = 7          # a legacy hold lapses this many days after it was set, or LEGACY_FROM
# The first day a legacy hold's clock may start: a hold set before it waits LAPSE_DAYS from here,
# so no hold lapses on the day this rule lands.
LEGACY_FROM = '2026-12-11'
PARKED = 'parked'       # legacy_end's member for a park with no question
OWNER_FORMS = {'Q': 'question:%s answered', 'T': 'todo:%s done', 'A': 'approval:%s decided'}
_HUB_ID = re.compile(r'^([QTA])-[0-9]+$')
# legacy_end's answer: the owner-event conditions to bind ([cond]), the members that lapse now
# ([(member, since, who)]: the day the hold was set and the session that set it, None when not
# known) and the legacy members that wait ([(member, lapse day, or None while the hub cannot be
# read)]).
Legacy = collections.namedtuple('Legacy', 'binds lapses waits')


def owner_form(hub_id):
    """The owner-event condition hub ask `hub_id` ends on (`todo:T-n done` ...), or None."""
    m = _HUB_ID.match(hub_id or '')
    return OWNER_FORMS[m.group(1)] % hub_id if m else None


def lapse_day(since, legacy_from=LEGACY_FROM):
    """The day (`yyyy-mm-dd`) a legacy hold set on `since` (None or no day: not known) lapses:
    LAPSE_DAYS after the later of `since` and `legacy_from`."""
    days = [d for d in (_day(since), _day(legacy_from)) if d is not None]
    return (max(days) + datetime.timedelta(days=LAPSE_DAYS)).isoformat() if days else None


def legacy_end(rec, today, start, status, bound=(), cites=(), legacy_from=LEGACY_FROM,
               folders=None):
    """What ends `rec`'s holds that have no end of their own (has_end, with `folders`): a member
    of a blocked record (`deliberate`, `upstream:`, `unmapped`, one with free text, a machine
    path or no `until` line, an `owner` member with no owner-event line), or a park with no
    question (PARKED). A Legacy:

      binds   an `owner` member's hub asks still OPEN: `cites` (the Q-, T- and A- ids the record's
              hold cites, record.hold_citations) and `bound` (the hub's open asks bound to the
              record), each as its owner-event condition. The hold then ends on those, read as AND.
      lapses  a member due: `today` (`yyyy-mm-dd`) is lapse_day(since, legacy_from) or later. An
              `owner` member lapses only when no ask it cites is OPEN, and waits while one cannot
              be read (`status(id)` None).
      waits   the others, with the day each lapses.

    `start(member)` -> (since, who): the day the hold was set and the session that set it (None,
    None when not known), asked only for a member that may lapse; a park's day is its
    `parked_at`. `status(id)` -> OPEN, ENDED, ABSENT, NEVER or None (cannot tell)."""
    binds, lapses, waits = [], [], []
    state = rec.get('state')
    if state == 'parked':
        members = [] if rec.get('q') else [PARKED]
    elif state == 'blocked':
        members = [m for m in rec.all('blocked_on') if m != '-' and not has_end(rec, m, folders)]
    else:
        members = []
    for member in members:
        if member == SEVERAL:
            ids = [i for i in dict.fromkeys(list(cites) + list(bound)) if owner_form(i)]
            got = {i: status(i) for i in ids}
            binds += [owner_form(i) for i in ids if got[i] == OPEN]
            if any(v == OPEN for v in got.values()):
                continue
            if any(v is None for v in got.values()):
                waits.append((member, None))
                continue
        since, who = (rec.get('parked_at'), None) if member == PARKED else start(member)
        day = lapse_day(since, legacy_from)
        if day is not None and day <= (today or ''):
            lapses.append((member, since, who))
        else:
            waits.append((member, day))
    return Legacy(binds, lapses, waits)
