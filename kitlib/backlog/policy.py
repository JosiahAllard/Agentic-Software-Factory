"""Who may run a backlog command: a command sorted into kitlib.backlog.roles ACTIONS rows, and the
refusal for a role that may not take one (docs/backlog.md "Roles"). roles.py is the owner's map;
this module reads it and never widens it.

Two places ask. tools/backlog.py asks for its own session (cli_role: the session mark; unmarked is
the owner, unless a host whose chats are never the owner runs above it or the process tree cannot
be read: then unlisted) before a write plans, with the record the write reads. The guard asks for
a subagent, whatever its session's mark or agent type: it sorts the command's words (read_argv)
without reading the record, the strictest, and refuses a run that could take a row only TOP may
take (top_only); every other row is this check's, as the session.

  sort(verb, given, rec)        the row names a command takes, after each row's `over` narrowing
  refusal(role, rows, facts)    the text naming the first row `role` may not take, or None
  role_refusal(role, rows, environ, tree, facts)
                                a write's whole refusal text (refusal's, the roles.py source, the
                                unowned reason of an unmarked session), or None: check's and the
                                kit-records ledger_add's
  lead_price_form(role, verb, rid, given, rec, facts)
                                the usage text (CLEAR_FORM, PRICE_BY_FORM) for a lead's move of
                                the owner's price that passes once it names `priority_by`, or None
  lead_until_form(role, verb, rid, given, rec, facts)
                                the usage text naming the owner-event form for a lead's
                                `block --on owner --until C` refused only because C is not one,
                                or None
  hand_owner_hold(rec)          True when `rec` is held on the owner by hand (no `until: owner`)
  own_pull(rec, branch)         the OWN_PULL fact: `rec` is pulled by `branch`
  cli_role(environ, tree)       the role of the session tools/backlog.py runs in
  unowned(tree)                 why an unmarked session is not the owner's, or None
  by_design_refusal(session, environ, tree)
                                Refusal when --session names a by-design kit writer and the
                                session is not the owner's own unmarked shell
  Request, Changes, VERB_FIELDS one write, typed: tools/backlog.py's arguments and a kit-records
                                tool's parameters alike; each write verb's required and optional words
  request(verb, rid, changes, **words), request_of(verb, params)
                                a Request from words, or from a kit-records call's arguments
  given_of(req)                 what a Request gives, for sort
  top_refusal(tool, params)     why a subagent's kit-records call could take a TOP-only row, or None
  read_argv(words)              what a backlog.py command line gives (the guard's reader), as an Argv
  check(req, ctx, snap, environ, tree)
                                a write's check (kitlib.backlog.write): raises Refusal when its role may not
                                take a row, or a topic session writes a record not batched for
                                its branch (batch_refusal); else the rows it sorted
  batch_refusal(role, verb, rid, rec, branch)
                                why a topic session may not write `rid` (or `add` at all), or None
  may(name, environ, tree)      True when the session tools/backlog.py runs in may take the row
                                `name`: a row the plan finds (pull-collision, set-widen-collision)
  top_only(rows)                the rows of `rows` only the owner may take, which a
                                plan run without the role check refuses (kitlib/backlog/plan.py)

`given` is a dict: 'fields' (the set fields given or unset, `body` for --body-file), 'priority'
(each priority value given; '-' for --unset priority), 'priority_by' and 'blocked_on' (the values
given), 'owner_ask', 'apply' (each true when given), 'until' (the --until text, True when given
but not read), 'on' (the --on members), and 'unknown' (true
when a word could not be read: every row the verb can take counts). A verb of None (not read)
counts as every row but `read`.

A pull's collision with another branch's live pull, and a pulled record's scope widened into one,
are found by the plan (they need the offer and git), not here: the plan refuses them unless the
caller says the role may take the row (`may`), and the Change names the row for the audit log.
"""
import collections
import re

from . import conditions as condmod
from . import record as rmod
from . import roles
from .errors import Refusal, Usage

READS = roles.ACTIONS['read'].verbs
# The topic session's mark (content/roles/topic.md): a builder whose writes name only the records
# batched for its branch, and which files no records: its `add` is refused (check, batch_refusal).
TOPIC = 'topic'
UNKNOWN = 'unknown'
# read_argv's readable mark for a word the shell passes as one word whose text the line does not
# show (a double-quoted variable): read only as the value of an option whose value sorts nothing
# (not DECIDING), which then reads as UNREAD; anywhere else it is unreadable
ONE = 'one'
DECIDING = ('--priority', '--unset', '--on', '--priority-by', '--priority_by', '--blocked-on',
            '--blocked_on')
UNREAD = object()


def _held(rec):
    return rec is not None and rmod.is_owner_held(rec)


def _owner_priced(rec):
    return rec is not None and rec.get('priority_by') in roles.PRICED_BY_OWNER


def _owner_blocked(rec):
    """`rec` is blocked on the owner, or not read (None), so it could be."""
    return rec is None or 'owner' in rec.all('blocked_on')


def _price_rows(values, given, rec):
    """The rows a `set` of priority to each of `values` takes on `rec` (None: not read, so the
    strictest: set-price-owner): on an owner-priced record, set-price-over-owner when `given`
    names `priority_by` too and the record is not blocked on the owner (_over_owner), else
    set-price-owner; on any other record set-price-owner when it is blocked on the owner, else
    set-price, a price of 1 included. A retired `-1` sorts as any price, so the plan's refusal
    (pointing at `block --on owner`) is what the caller reads."""
    if _owner_priced(rec):
        row = 'set-price-over-owner' if _over_owner(given, rec) else 'set-price-owner'
    else:
        row = 'set-price-owner' if _owner_blocked(rec) else 'set-price'
    return set(row for _value in values)


# The price fields beside `priority`: on an owner-priced record they are the owner's price.
PRICE_FIELDS = ('priority_by', 'priority_per')
# Fields a `set` may only clear (kitlib/backlog/plan_edit.py UNWRITTEN) whose clearing is the owner's
# alone: `resume` ranks the record in the offer. Clearing `priority_ruling` or
# `hold_ruling` changes no rank, so it is set-other.
OWNER_CLEARS = ('resume',)


def _over_owner(given, rec):
    """True when a price move on the owner-priced `rec` is a lead's (set-price-over-owner): the
    record was read and is not blocked on the owner, and the `set` names who priced it
    (`priority_by` given or unset), so the owner's label is never left on a lead's number."""
    return rec is not None and not _owner_blocked(rec) and \
        'priority_by' in (given.get('fields') or ())


def _price_field_row(key, given, rec):
    """The row a `set` of `key` (a PRICE_FIELDS one) takes: on a record not read, set-price-owner;
    on an owner-priced one, set-price-over-owner unless it is blocked on the owner
    (set-price-owner); else set-other: a lead records an owner-given price (`priority_by: owner`)
    on any other record."""
    if rec is None:
        return 'set-price-owner'
    if not _owner_priced(rec):
        return 'set-other'
    return 'set-price-owner' if _owner_blocked(rec) else 'set-price-over-owner'


def top_only(rows):
    """The rows of `rows` (sort's names) only the owner may take (roles.TOP, with no
    `when` grant), in order: a plan run without the role check refuses a write that takes one."""
    top = set(roles.TOP)
    return [n for n in rows if roles.ACTIONS[n].allowed and not roles.ACTIONS[n].when
            and set(roles.ACTIONS[n].allowed) <= top]


def _verb_rows(verb):
    return [name for name, row in roles.ACTIONS.items() if verb in row.verbs]


def _narrow(names):
    """`names` without each row another of them is `over`, in ACTIONS order."""
    over = set()
    for name in names:
        over.update(roles.ACTIONS[name].over)
    return [n for n in roles.ACTIONS if n in names and n not in over]


def lead_until(text):
    """True when `text` is an owner event a lead may set as the end of an `owner` hold (the
    owner's go-ahead): exactly one of the to-do, question and approval forms
    (`todo:T-n done`, `question:Q-n answered`, `approval:A-n decided`; conditions.OWNER_KINDS).
    Anything else (another form, a malformed one, free text, a value not read) is False."""
    if not isinstance(text, str):
        return False
    cond = condmod.parse(' '.join(text.split()))
    return cond is not None and cond.kind in condmod.OWNER_KINDS


def _until_rows(verb, given):
    """`block --on owner --until C` sets the owner's hold to end on its own (the Action Hub's
    unblock-conditions job clears it when C is met), so it is also the `unblock-owner` row, the
    owner's alone, unless C is an owner event a lead may set (lead_until: the owner's own
    answer, to-do or approval ends it). `given['until']` is the condition text, or True when it
    was given but not read; an `--on` not read counts as `owner`."""
    on = list(given.get('on') or ())
    until = given.get('until')
    if verb == 'block' and until and ('owner' in on or UNREAD in on or not on) and \
            not lead_until(until):
        return {'unblock-owner'}
    return set()


def sort(verb, given=None, rec=None):
    """The ACTIONS rows (names) the command `verb` with `given` takes on the record `rec` (None: not
    read, so the strictest the record could make it), narrowed by `over`. A verb no row names takes
    none, and refusal() refuses that for every role; a dry run (retarget or uncite without
    --apply, catch-up without --apply) is a read, but not with a word unread (`given` UNKNOWN),
    which could be the --apply."""
    given = given or {}
    if verb is None:
        return [n for n in roles.ACTIONS if n != 'read']
    if verb in READS:
        return ['read']
    if given.get(UNKNOWN):                      # an unread word may be the --apply a dry run lacks
        extra = _until_rows(verb, given)
        return [n for n in roles.ACTIONS if n in extra or n in _verb_rows(verb)]
    if (verb in ('retarget', 'uncite') and not given.get('apply')) or \
            (verb == 'catch-up' and not given.get('apply')):
        return ['read']
    rows = set()
    if verb == 'set':
        fields = list(given.get('fields') or ())
        for key in fields:
            if key in roles.TEXT_FIELDS:
                rows.add('set-text')
            elif key in PRICE_FIELDS:
                rows.add(_price_field_row(key, given, rec))
            elif key in OWNER_CLEARS:
                rows.add('set-price-owner')
            elif key != 'priority':
                rows.add('set-other')
            if key == 'blocked_on' and _owner_blocked(rec) and \
                    'owner' not in (given.get('blocked_on') or ()):
                rows.add('unblock-owner')       # the owner's blocker cleared, or it could be
        prices = list(given.get('priority') or ())
        if 'priority' in fields and not prices:
            prices = ['-']
        rows |= _price_rows(prices, given, rec)
        if not rows:
            rows.add('set-other')               # nothing to set: the tool's usage error
    elif verb == 'pull':
        # a collision with another branch's live pull is the plan's to find (pull-collision)
        rows.add('pull-held' if _held(rec) else 'pull')
    elif verb == 'block':
        on = list(given.get('on') or ())
        rows.add('block-owner' if given.get('owner_ask') or 'owner' in on else 'block')
        rows |= _until_rows(verb, given)
    elif verb == 'unblock':
        on = list(given.get('on') or ())
        owner = 'owner' in on or UNREAD in on or (not on and _owner_blocked(rec))
        rows.add('unblock-owner' if owner else 'block')
    elif verb in ('close', 'retire', 'delete'):
        if rec is None or _held(rec):
            rows.add('close-held')
        else:
            rows.add(verb)
    else:
        rows.update(_verb_rows(verb))
    return _narrow(rows)


def own_pull(rec, branch):
    """True when `rec` is pulled and its `pulled_by` is `branch`, as written."""
    return bool(rec is not None and branch and rec.get('state') == 'pulled'
                and rec.get('pulled_by') == branch)


def _who(row):
    names = list(row.allowed) + ['%s (%s)' % (r, f) for r, f in row.when]
    return ', '.join(names) if names else 'nobody'


def row_text(name):
    """The row `name` in words, for a plan's refusal: the action, its risk and who may take it."""
    row = roles.ACTIONS[name]
    return 'the backlog action `%s` (risk %s), which is for %s' % (name, row.risk, _who(row))


def refusal(role, rows, facts=()):
    """The text for the first of `rows` (sort's names) `role` (role_of's answer, None: unlisted)
    may not take with `facts`, or None when it may take each. No row at all (a verb no row names)
    is refused for every role: a role fails closed."""
    if not rows:
        return 'no backlog action names this command; it is refused for every role'
    for name in rows:
        if roles.allows(name, role, facts):
            continue
        row = roles.ACTIONS[name]
        return ('the backlog action `%s` (risk %s) is for %s; this session\'s role is %s'
                % (name, row.risk, _who(row),
                   role if role else 'unlisted (only risk %s)' % ', '.join(roles.UNLISTED_MAY)))
    return None


def role_refusal(role, rows, environ=None, tree=None, facts=()):
    """The whole refusal text of a session whose role is `role` (cli_role's answer over `environ`)
    for `rows` with `facts`, or None when it may take each: refusal's text, the source
    (kitlib/backlog/roles.py) and, for an unlisted session nothing marks, why it is not the
    owner's (unowned). check raises it; the kit-records ledger_add returns it."""
    text = refusal(role, rows, facts)
    if not text:
        return None
    from kitlib.host import sessionmark
    why = unowned(tree) if role is None and sessionmark.mark(environ) is None else None
    return '%s (kitlib/backlog/roles.py)%s; ask a session whose role may' % (
        text, '; unmarked but not the owner: %s' % why if why else '')


def cli_role(environ=None, tree=None):
    """The role of the session tools/backlog.py runs in: its mark (kitlib.host.sessionmark); when
    nothing marks it, the owner, unless it is not the owner's (unowned: unlisted)."""
    from kitlib.host import sessionmark
    mark = sessionmark.mark(environ)
    if mark is not None:
        return roles.role_of(mark, False)
    return None if unowned(tree) else roles.OWNER


_REAL_TREE = []     # this process's own answer, read once: its ancestors do not change


def unowned(tree=None):
    """Why an unmarked session is not the owner's, or None: a host above it whose chats are never
    the owner, or a tree that could not be read (kitlib.host.registry.unowned_caller). `tree`
    (a callable giving the ancestor image names) stands in for this process's own."""
    from kitlib.host import registry
    if tree is not None:
        return registry.unowned_caller(tree)
    if not _REAL_TREE:
        _REAL_TREE.append(registry.unowned_caller())
    return _REAL_TREE[0]


def by_design_refusal(session, environ=None, tree=None):
    """tools/backlog.py --session `session`: Refusal when it names a session whose store writes
    add no audit line by design (audit_check.BY_DESIGN; docs/backlog.md "Audit log") and the
    session running it is not the owner's own: a marked one, or an unmarked one that is unowned.
    The tree is read only for such a name."""
    from kitlib.host import sessionmark
    from .audit_check import BY_DESIGN
    if (session or '').strip().lower() not in BY_DESIGN:
        return
    mark = sessionmark.mark(environ)
    if mark is not None:
        who = 'a marked session may not use it'
    else:
        why = unowned(tree)
        if not why:
            return
        who = 'only the owner\'s own unmarked shell may use it, and this one is not (%s)' % why
    raise Refusal('`--session %s` is the name of a kit writer whose store writes add no audit '
                  'line by design (%s); %s: give your own session name'
                  % (session, ', '.join(BY_DESIGN), who))


def given_of_set(changes, unset=(), body=None):
    """sort's `given` for a `set` of `changes` ([(key, [values])]), `unset` (keys) and a body
    (None: not given): what kitlib/backlog/plan_edit.py plan_set is asked to write."""
    fields, values = [], {}
    for key, vals in changes:
        fields.append(key)
        values.setdefault(key, []).extend(vals)
    for key in unset:
        fields.append(key)
        if key == 'priority':
            values.setdefault('priority', []).append('-')
    if body is not None:
        fields.append('body')
    return {'fields': fields, 'priority': values.get('priority', []),
            'priority_by': values.get('priority_by', []), 'blocked_on': values.get('blocked_on', [])}


def _until_given(value):
    """sort's `given['until']` for an `--until` value: False when none was given, its text when
    it reads as a non-empty string, else True (given, but nothing lead_until could pass)."""
    if value is None:
        return False
    return value if isinstance(value, str) and value.strip() else True


# --- the typed write request ----------------------------------------------------------------------

# One write, as tools/backlog.py's arguments (its request_of_args) and a kit-records tool's
# parameters (request_of) both give it: `changes` a Changes for `set`, else None; `words` every
# VERB_FIELDS name of the verb, a default for one not given. The `body` word is the text itself.
Request = collections.namedtuple('Request', 'verb id changes words')
# `fields`: [(key, [values])] of `set --<key>`; `unset`, `add_scope`, `drop_scope`: lists.
Changes = collections.namedtuple('Changes', 'fields unset add_scope drop_scope')

# Each write verb's own words, (required, optional), named as tools/backlog.py's arguments are:
# its `required=True` set (and positionals), written once. kitlib.backlog.write.inputs refuses a
# request without a required one; kitlib.kitmcp.records builds each tool's schema from it.
VERB_FIELDS = {
    'add': (('summary', 'found_on', 'why_not_folded'),
            ('scope', 'uses', 'effort', 'ref', 'reopen', 'body')),
    'set': ((), ('body',)),
    'block': ((), ('on', 'reason', 'owner_ask', 'until')),
    'unblock': ((), ('on', 'reason')),
    'pull': ((), ('reason', 'blocker', 'design')),
    'release': (('reason',), ()),
    'close': (('reason',), ()),
    'clear-review': (('reason',), ()),
    'design-approve': (('reviewer',), ()),    # no CLI or kit-records form: verdicts.publish_design
    'retire': (('why',), ()),
    'delete': (('why',), ()),
    'set-status': (('status',), ('q',)),
    'unpark': ((), ()),
    'retarget': (('old', 'new'), ('apply',)),
    'uncite': ((), ('apply',)),
    'catch-up': (('apply',), ()),
}
# The verbs that name no record (every other write takes `id`).
NO_ID = ('retarget', 'uncite', 'catch-up')
# The default of a word not given, as tools/backlog.py's parser has it (None for any other).
WORD_DEFAULTS = {('add', 'scope'): list, ('add', 'uses'): list, ('add', 'reopen'): bool,
                 ('block', 'on'): list, ('pull', 'design'): bool, ('retarget', 'apply'): bool,
                 ('uncite', 'apply'): bool}
# A kit-records backlog_set's own keys beside the verb's words: the pricing fields (to Changes.fields,
# as `--priority` and the rest) and the scope edits.
SET_FIELDS = ('priority', 'priority_by', 'effort')
SET_PARAMS = SET_FIELDS + ('add_scope', 'drop_scope')


def verb_words(verb, given=()):
    """Every word of the write verb `verb` (VERB_FIELDS: required, then optional). Usage for a
    verb that is not a write, or for a name in `given` the verb does not take: the one check of
    both, which request and kitlib.backlog.write.inputs share."""
    if verb not in VERB_FIELDS:
        raise Usage('`%s` is not a write verb: a request is for %s' % (verb, ', '.join(VERB_FIELDS)))
    required, optional = VERB_FIELDS[verb]
    names = required + optional
    odd = sorted(set(given) - set(names))
    if odd:
        raise Usage('`%s` takes no `%s`; its words are %s'
                    % (verb, '`, `'.join(odd), ', '.join(names) or 'none'))
    return names


def request(verb, rid=None, changes=None, **words):
    """A Request for `verb`, each word of the verb not in `words` at its default
    (WORD_DEFAULTS). Usage for a word the verb does not take."""
    names = verb_words(verb, words)
    full = {}
    for name in names:
        made = WORD_DEFAULTS.get((verb, name))
        full[name] = words[name] if name in words else made() if made else None
    if verb == 'set' and changes is None:
        changes = Changes([], [], [], [])
    return Request(verb, rid, changes, full)


def request_of(verb, params):
    """The Request a kit-records tool call for `verb` with `params` (its argument dict) makes:
    `checkout` dropped (the handler opens the store with it), `id` the record; for `set`,
    SET_FIELDS to Changes.fields and `add_scope` / `drop_scope` to Changes; every other key a
    word of the verb. Usage for any other key. A value None is not given."""
    if not isinstance(params, dict):
        raise Usage('the arguments of `%s` must be an object' % verb)
    verb_words(verb)
    rid, words = None, {}
    fields, add, drop = [], [], []
    for key, value in params.items():
        if key == 'checkout' or value is None:
            continue
        if key == 'id' and verb not in NO_ID:
            rid = value
        elif verb == 'set' and key in SET_FIELDS:
            fields.append((key, [str(value)]))
        elif verb == 'set' and key in ('add_scope', 'drop_scope'):
            (add if key == 'add_scope' else drop).extend(value)
        else:
            words[key] = value
    return request(verb, rid, Changes(fields, [], add, drop) if verb == 'set' else None, **words)


def given_of(req):
    """sort's `given` from a Request."""
    words, ch = req.words, req.changes
    changes, unset = [], []
    if ch is not None:
        changes = [(key, list(vals)) for key, vals in ch.fields]
        edited = list(ch.add_scope) + list(ch.drop_scope)
        if edited:              # `--add-scope` / `--drop-scope` are a `scope` write
            changes.append(('scope', edited))
        unset = list(ch.unset)
    given = given_of_set(changes, unset, '' if words.get('body') is not None else None)
    on = words.get('on')
    apply = words.get('apply')
    given.update({
        'owner_ask': words.get('owner_ask') is not None,
        'until': _until_given(words.get('until')),
        'on': on if isinstance(on, list) else [on] if on else [],
        'apply': apply is not None if req.verb == 'catch-up' else bool(apply)})
    return given


def top_refusal(tool, params):
    """The refusal text when the kit-records tool `tool` (`backlog_<verb>`) with `params` (read as
    request_of reads them) could take a row only the owner may take (top_only of the strictest
    sort: no record read), or None, as for another tool or params the server refuses as a usage
    error: the guard's check of a subagent's kit-records call, as backlog-role sorts a subagent's
    backlog.py run."""
    if not tool.startswith('backlog_'):
        return None
    verb = tool[len('backlog_'):]
    try:
        top = top_only(sort(verb, given_of(request_of(verb, params)), None))
    except (Usage, TypeError, ValueError, AttributeError):
        return None
    if not top:
        return None
    return ('%s (kitlib/backlog/roles.py); a subagent never takes it'
            % '; '.join(row_text(name) for name in top))


CLEAR_FORM = ('`%s` is the owner\'s price, and a price cleared without `priority_by` keeps the '
              'owner\'s label. Instead: clear a price with backlog.py --priority - --priority-by -')
PRICE_BY_FORM = ('`%s` is the owner\'s price, and a price moved without `priority_by` keeps the '
                 'owner\'s label. Instead: give priority_by with the new price: agent for your own '
                 'price, owner for the owner\'s word (backlog.py --priority-by, kit-records '
                 'priority_by)')


def lead_price_form(role, verb, rid, given, rec, facts=()):
    """The usage text for a `set` of `rid` `role` may not take as given but may once it names
    `priority_by` (a lead moving the owner's price without saying who priced it), or None. It
    names only a form that passes for this caller: a cleared priority ('-' in `given['priority']`,
    a bare `--unset priority` or `--priority -`; `priority` and `priority_by` are required, so
    plan_set rejects an unset of either) gets CLEAR_FORM, any other PRICE_BY_FORM. A usage error,
    not a refusal: the caller fixes the form once (skill backlog-ops "Refusals")."""
    if verb != 'set' or 'priority_by' in (given.get('fields') or ()):
        return None
    named = dict(given, fields=list(given.get('fields') or ()) + ['priority_by'])
    if refusal(role, sort(verb, named, rec), facts) is not None:
        return None
    form = CLEAR_FORM if '-' in (given.get('priority') or ()) else PRICE_BY_FORM
    return form % rid


def hand_owner_hold(rec):
    """True when `rec` is held on the owner with no `until: owner` line: a hold set by hand,
    which only the owner, or the hub's legacy step (plan_bind), gives an end."""
    return 'owner' in rec.all('blocked_on') and \
        not any(condmod.split(v)[0] == 'owner' for v in rec.all('until'))


UNTIL_FORMS = ', '.join('`%s`' % (condmod.OWNER_FORMS[k] % ('%s-<n>' % k)) for k in 'TQA')


def lead_until_form(role, verb, rid, given, rec, facts=()):
    """The usage text for a `block --on owner --until C` `role` may not take because C is not an
    owner-event form a lead may set (lead_until) but may once it is one, or None. `C` is a str,
    or True (given but not a readable condition: blank, empty, a non-string). Only a present
    record that plan_block takes (any state, not held on the owner by hand, which plan_block
    refuses to a lead whatever the form) gets it: an id the store lacks gets the plain role refusal (the role
    check runs before the plan's NOT FOUND), and a role still refused with a form (a worker)
    keeps its refusal. A bare `T-n done`, `Q-n answered` or
    `A-n decided` names its exact form, any other text the three. It promises the form only: a
    pulled record also needs `--reason`, and a live holder still ends at stop_pull."""
    until = given.get('until')
    if verb != 'block' or rec is None or isinstance(rec, _Absent) or \
            not (until is True or isinstance(until, str)) or \
            until is not True and lead_until(until) or hand_owner_hold(rec):
        return None
    if refusal(role, sort(verb, dict(given, until='todo:T-1 done'), rec), facts) is not None:
        return None
    words = until.split() if until is not True else ()
    form = condmod.owner_form(words[0]) if len(words) == 2 else None
    form = form if form and form.endswith(' ' + words[1]) and lead_until(form) else None
    ask = '' if rec.has('owner_ask') or given.get('owner_ask') else ' --owner-ask "<ask>"'
    why = ' --reason "<why>"' if rec.get('state') == 'pulled' else ''
    return ('`block %s --on owner --until %s` is not an owner-event form a lead may set, so it is '
            'the owner\'s row (the backlog action `unblock-owner`). Instead: block %s --on owner '
            '--until %s%s%s%s' % (rid, '"%s"' % until if until is not True else '<C>', rid,
                                  '"%s"' % form if form else '"<form>"', ask, why,
                                  '' if form else ', where <form> is one of %s' % UNTIL_FORMS))


def check(req, ctx, snap, environ=None, tree=None):
    """The write's check before it plans (kitlib.backlog.write.run): Refusal when the session's
    role (cli_role) may not take a row the Request `req` sorts into. `snap` (None for catch-up)
    gives the record; OWN_PULL holds when the record is pulled by the branch the write acts as.
    Returns the rows it sorted (sort's names), for the audit log (kitlib.backlog.audit)."""
    role = cli_role(environ, tree)
    rid = req.id
    rec = snap.get(rid) if snap is not None and rid else None
    # a record the store does not hold: the plan refuses it by its own words (NOT FOUND), or
    # `add` makes it, so it sorts as unheld and unpriced
    read = _Absent() if rec is None and snap is not None else rec
    given = given_of(req)
    rows = sort(req.verb, given, read)
    facts = ()
    branch = None
    if rec is not None:
        try:
            branch = ctx.current_branch()
        except Refusal:
            branch = None
        if own_pull(rec, branch):
            facts = (roles.OWN_PULL,)
    text = role_refusal(role, rows, environ, tree, facts)
    if text:
        form = lead_price_form(role, req.verb, rid, given, read, facts) or \
            lead_until_form(role, req.verb, rid, given, rec, facts)
        if form:
            raise Usage(form)
        raise Refusal(text)
    text = batch_refusal(role, req.verb, rid, rec, branch)
    if text:
        raise Refusal(text)
    return rows


def batch_refusal(role, verb, rid, rec, branch):
    """Why a topic session (TOPIC) may not write record `rid` as `branch`, or None: its writes
    name only a record whose `batch:` is that branch (a lead sets it, `set ID --batch <branch>`).
    A read and every other role's write are None. Its `add` is refused: a session the owner
    drives files no records for its work, the owner does (or asks a coordinator to). `rec` None:
    the store holds no such record, which the plan refuses by its own words."""
    if role != TOPIC or verb in READS:
        return None
    if verb == 'add':
        return ('a topic session files no records: the owner files the records for a session '
                'the owner drives, or asks a coordinator to. Tell the owner what you found')
    if not rid or rec is None:
        return None
    batch = rec.get('batch')
    if batch is not None and batch == branch:
        return None
    return ('a topic session writes only the records batched for its branch: `%s` has %s, and '
            'this branch is %s. A coordinator sets it with `set %s --batch <branch>`, or the '
            'record is not this session\'s' % (rid, '`batch: %s`' % batch if batch else 'no `batch:`',
                                                branch or '(unreadable)', rid))


# The rows a plan finds (a collision with another branch's live pull), by verb, and the words a
# plan that took one ends its commit subject with, so the audit check (audit_check.rows_of)
# rebuilds the row from the store's history.
COLLISION_ROWS = {'pull': 'pull-collision', 'set': 'set-widen-collision'}
COLLISION_MARK = ' (over a live pull)'


def may(name, environ=None, tree=None):
    """True when the session tools/backlog.py runs in (cli_role) may take the row `name`: a row
    the plan finds rather than sort (pull-collision, set-widen-collision; no fact grants one)."""
    return roles.allows(name, cli_role(environ, tree))


class _Absent(object):
    """A record the store does not hold, read as unheld and unpriced: the plan refuses the write
    by its own words (NOT FOUND), or `add` makes it."""

    def get(self, key):
        return None

    def all(self, key):
        return []


# --- the guard's reader ---------------------------------------------------------------------------

# Each verb's options as tools/backlog.py spells them (tests/backlog/test_policy.py pins them to its
# parser): True for one that takes a value. A spelling not here (an abbreviation argparse would
# take, a misspelling) reads as unknown.
def _set_options():
    from .opener import FIELD_FLAGS
    opts = {'--unset': True, '--body-file': True, '--add-scope': True, '--drop-scope': True}
    for key in FIELD_FLAGS:
        opts['--' + key] = True
        opts['--' + key.replace('_', '-')] = True
    return opts


OPTIONS = {
    'next': None, 'show': None, 'find': None, 'list': None, 'check': None, 'stale': None, 'landable': None,
    'add': {'--summary': True, '--scope': True, '--uses': True, '--effort': True, '--ref': True, '--reopen': False,
            '--found-on': True, '--why-not-folded': True, '--body-file': True},
    'set': None,                                # _set_options(), read when asked
    'block': {'--on': True, '--reason': True, '--owner-ask': True, '--until': True},
    'unblock': {'--on': True, '--reason': True},
    'retarget': {'--apply': False},
    'uncite': {'--apply': False},
    'pull': {'--reason': True, '--blocker': True, '--design': False},
    'release': {'--reason': True},
    'close': {'--reason': True},
    'retire': {'--why': True},
    'delete': {'--why': True},
    'clear-review': {'--reason': True},
    'set-status': {'--q': True},
    'unpark': {},
    'catch-up': {'--apply': False},             # its paths are positionals here
}
GLOBAL = {'-C': True, '--session': True, '--as': True, '--no-fetch': False}
HELP = ('-h', '--help')

Argv = collections.namedtuple('Argv', 'root branch verb rid given help odd', defaults=((),))


def verb_options(verb):
    return _set_options() if verb == 'set' else OPTIONS.get(verb)


def read_argv(words):
    """What the backlog.py command line `words` (each (text, readable: True, False or ONE)) gives:
    Argv with -C's folder, --as's branch (UNREAD: a ONE word), the verb (None: not read), the
    record id (None: none or not read), sort's `given`, `help` (true: -h or --help, so nothing
    runs) and `odd`, the option names it does not know (an abbreviation argparse may expand)."""
    root = branch = verb = rid = None
    odd = []
    given = {'fields': [], 'priority': [], 'on': [], 'priority_by': [], 'blocked_on': []}
    k, n = 0, len(words)
    plain = False                               # after `--` past the verb: every word is an operand

    def value_at(j, name):
        """The value word `j` gives option `name`, or None when it gives none that reads."""
        if j >= n or not (words[j][1] is True or (words[j][1] == ONE and name not in DECIDING)):
            return None
        return words[j][0] if words[j][1] is True else UNREAD

    while k < n:
        text, ok = words[k]
        if ok is not True:
            if verb is None:
                return Argv(root, branch, None, None, {UNKNOWN: True}, False)
            given[UNKNOWN] = True
            k += 1
            continue
        if not plain and text in HELP:
            return Argv(root, branch, verb, rid, given, True)
        if not plain and text == '--':
            plain = True
            k += 1
            continue
        if verb is None:
            if not plain and text.startswith('-'):
                name, eq, value = text.partition('=')
                if name.startswith('-C') and not name.startswith('--') and len(name) > 2:
                    root, k = text[2:], k + 1
                    continue
                if name not in GLOBAL:
                    return Argv(root, branch, None, None, {UNKNOWN: True}, False, (name,))
                if GLOBAL[name] and not eq:
                    value = value_at(k + 1, name)
                    if value is None:
                        return Argv(root, branch, None, None, {UNKNOWN: True}, False)
                    k += 1
                if name == '-C':
                    root = value
                elif name == '--as':
                    branch = value
                k += 1
                continue
            verb, plain = text, False           # the parser drops a `--` right before the verb
            if verb not in OPTIONS:
                return Argv(root, branch, verb, None, {UNKNOWN: True}, False)
            k += 1
            continue
        opts = verb_options(verb)
        if opts is None or plain or not text.startswith('-') or text == '-' or re.match(r'^-\d', text):
            if rid is None:
                rid = text
            k += 1
            continue
        name, eq, value = text.partition('=')
        if name not in opts:
            given[UNKNOWN] = True
            odd.append(name)
            k += 1
            continue
        if opts[name] and not eq:
            value = value_at(k + 1, name)
            if value is None:                   # the option counts, its value not read
                given[UNKNOWN] = True
                _given_add(given, verb, name, UNREAD)
                k += 1
                continue
            k += 1
        _given_add(given, verb, name, value)
        k += 1
    return Argv(root, branch, verb, rid, given, False, tuple(odd))


def _given_add(given, verb, name, value):
    key = name[2:].replace('-', '_')
    if key == 'until':
        given[key] = _until_given(value)
    elif key in ('owner_ask', 'apply'):
        given[key] = True
    elif key == 'on':
        given['on'].append(value)
    elif verb == 'set' and key == 'unset':
        given['fields'].append(value)
        if value == 'priority':
            given['priority'].append('-')
    elif verb == 'set' and key == 'body_file':
        given['fields'].append('body')
    elif verb == 'set':
        given['fields'].append('scope' if key in ('add_scope', 'drop_scope') else key)
        if key in ('priority', 'priority_by', 'blocked_on'):
            given[key].append(value)
