"""The one action a `pull` refusal, a stopped-pull refusal and a `next` passed-over row end with
(docs/backlog.md "Commands"): a full backlog.py command (plan.Context.command), decided from what
the refusing check already computed. Nothing here recomputes a check or loosens one; a case it
cannot decide gives `show ID`. Called by plan_claim, plan_hold, pull_branch and views.
"""
from kitlib import kitroot

from . import conditions as condmod
from . import offer as omod
from .plan import WHY, reason_error

# The hub list each cited id is shown from (tools/_hub_args.py), by its prefix.
_HUB_LISTS = {'Q': 'questions', 'T': 'todos', 'A': 'approvals'}


def then(command):
    """The sentence a refusal ends with when it names no action of its own."""
    return '. Next: `%s`' % command


def lead(command):
    """The sentence for a pull a lead takes (the `pull-collision` row)."""
    return '. A lead runs `%s`' % command


def show(ctx, rid):
    """`show rid`; with no `--session` or `--as` when either cannot be quoted (`show` reads
    neither), so every action is a command, never None."""
    return ctx.command('show', rid) or _bare(ctx, 'show', rid)


def _bare(ctx, *words):
    """`words` after the caller's -C alone: the words are ids and flags, which need no quoting."""
    return '%s %s' % (kitroot.command('backlog', ctx.caller[0]), ' '.join(words))


def _cmd(ctx, rid, *words, **kw):
    """ctx.command(*words), or `show rid` when a word cannot be quoted (plan.shell_word)."""
    return ctx.command(*words, **kw) or show(ctx, rid)


def batch(ctx, rid):
    return _cmd(ctx, rid, 'set', rid, '--unset', 'batch')


def review(ctx, rid):
    return _cmd(ctx, rid, 'clear-review', rid, '--reason', WHY)


def pull(ctx, rid):
    return _cmd(ctx, rid, 'pull', rid)


def orphans(ctx, rid):
    return _cmd(ctx, rid, 'list', '--orphans')


def top(ctx, offers):
    """`pull` of the first record offered, else `next`."""
    return pull(ctx, offers[0].rec.id) if offers else (ctx.command('next') or _bare(ctx, 'next'))


def not_open(ctx, snap, rec):
    """A record `pull` refuses for its state. Blocked: the `unblock` of the first member whose end
    is met (conditions.releasable, with no hub read: a hub-cited end is `next`'s to judge, as
    RELEASABLE), an `owner` hold's ask, a live `item:` blocker's pull, else `show`. One
    `unblock --on M` clears only M; the refusal after it names the next member's action."""
    rid, state = rec.id, rec.get('state')
    if state == 'parked':
        return _cmd(ctx, rid, 'unpark', rid)
    if state != 'blocked':
        return show(ctx, rid)
    closed = omod.closed_reader(snap, ctx.history(snap))
    for member, _why, reason in condmod.releasable(rec, lambda _i: None, closed, ctx.date()):
        if member != 'owner':           # a short member's "X closed" is under MIN_REASON
            why = WHY if reason_error(reason, '--reason') else reason
            return _cmd(ctx, rid, 'unblock', rid, '--on', member, '--reason', why)
    members = rec.all('blocked_on')
    if 'owner' in members:
        return owner(ctx, rec)
    for m in members:
        if m.startswith('item:') and snap.get(m[len('item:'):]) is not None:
            return _cmd(ctx, rid, 'pull', m[len('item:'):])
    return show(ctx, rid)


def owner(ctx, rec):
    """An owner hold waits on the first hub id its `until` cites: the hub's `show` of it (no -C,
    as record.OWNER_HOLD_FORM names the hub). None cited: `show ID` (an owner question is a
    coordinator's hub-ops step). Never `block --on owner`."""
    for value in rec.all('until'):
        member, cond = condmod.split(value)
        for hid in condmod.cited_ids(cond) if member == 'owner' else ():
            return '%s %s show %s' % (kitroot.command('hub'), _HUB_LISTS[hid[0]], hid)
    return show(ctx, rec.id)


def requires(ctx, snap, rid, missing):
    """The first unmet `requires:` member `(member, why)`: a live `item:X` is pulled first."""
    member = missing[0]
    if member.startswith('item:') and snap.get(member[len('item:'):]) is not None:
        return _cmd(ctx, rid, 'pull', member[len('item:'):])
    return show(ctx, rid)


def fold(ctx, snap, rid, branches):
    """`(command, lead)` for a fold into `branches` (plan_narrow._fold_branches): one branch a live
    pull holds takes the record by a lead's `--as B pull`; several, a remote's label or a "cannot
    tell" read: `show`."""
    live = [r.get('pulled_by') for r in snap.readable if r.get('state') == 'pulled']
    if len(branches) == 1 and branches[0] in live:
        return _cmd(ctx, rid, 'pull', rid, as_branch=branches[0]), True
    return show(ctx, rid), False


def drop(ctx, rec, members):
    """`set ID --drop-scope M ...` for each of `members` the record holds as written, when a
    member is left (plan_edit's rule); every member hit: `list --orphans`; a member the record
    does not hold as written (a narrowed pull's keep): `show`."""
    scopes = rec.all('scope')
    gone = list(dict.fromkeys(members))
    if not gone or any(m not in scopes for m in gone):
        return show(ctx, rec.id)
    if not [m for m in scopes if m not in gone]:
        return orphans(ctx, rec.id)
    words = ['set', rec.id]
    for m in gone:
        words += ['--drop-scope', m]
    return _cmd(ctx, rec.id, *words)


def collision(ctx, rec, pairs, full):
    """A pull or takeover refused on a live pull: `pairs` is plan_narrow.live_hits' out-list (None
    for a pull that cannot be compared: `show`), `full` the resources live pulls fill. Both a
    scope hit and a full resource: `show`, as `--drop-scope` alone would not clear it."""
    if not pairs:
        return orphans(ctx, rec.id) if full else show(ctx, rec.id)
    if None in pairs or full:
        return show(ctx, rec.id)
    return drop(ctx, rec, [a for a, _b in pairs])


def row(ctx, snap, p, offers):
    """The action of the passed-over row `p` (offer.PassedOver: its `kind` and `detail`); every row
    has one, `show ID` when nothing better is known."""
    rid = p.rec.id
    if p.kind == 'batch':
        return batch(ctx, rid)
    if p.kind == 'scope':
        hit, _hitters, others = p.detail
        return show(ctx, others[0].id) if others else drop(ctx, p.rec, [a for a, _b in hit])
    if p.kind == 'capacity':
        if p.detail:                    # another session's record takes the room
            return show(ctx, p.detail[0])
        return orphans(ctx, rid) if p.blocker else top(ctx, offers)
    if p.kind == 'requires':
        return requires(ctx, snap, rid, p.detail)
    if p.kind == 'fold':
        return fold(ctx, snap, rid, p.detail)[0]
    if p.kind == 'not reached':
        return top(ctx, offers)
    return show(ctx, rid)


def not_offered(ctx, snap, rec, passed, offers):
    """A pull of a record outside the offer: its passed-over row's action, else the top offer."""
    p = next((p for p in passed if p.rec is rec), None)
    return row(ctx, snap, p, offers) if p is not None else top(ctx, offers)


def holder_form(ctx, rec, holder, *words):
    """How a live pull's holder stops it, for stop_pull's refusals: from the branch's worktree, or
    from any checkout as that branch (a coordinator that pulled with `--as` is the holder; a
    worker on that branch did not pull it), with the record's `session:` when it has one."""
    return ('from that branch, or as that branch from any checkout: `%s`'
            % _cmd(ctx, rec.id, *words, as_branch=holder, session=rec.get('session')))


def quiet_action(ctx, rid, why, how):
    """The action of a quiet release the probe refused with `why`: under the time bar only
    (worktree.quiet.TimeBar's `retry_after`), the release once it lifts; else `how`, the holder's
    own form."""
    retry = getattr(why, 'retry_after', None)
    if retry:
        return 'Retry after %s: `%s`' % (retry, _cmd(ctx, rid, 'release', rid, '--reason', WHY))
    return how


def takeover(ctx, rec, dead, why, merge):
    """A pull of a pulled record refused as in flight: `dead`/`why` are ctx.in_flight_split's,
    `merge` the landing merge of a dead pull (plan_narrow.landing_merge), '' for none, None
    unread."""
    if why or (rec in dead and merge is None):
        return show(ctx, rec.id)
    if rec not in dead:
        return orphans(ctx, rec.id)
    return landed(ctx, rec.id, merge) if merge else _cmd(ctx, rec.id, 'release', rec.id,
                                                         '--reason', WHY)


def landed(ctx, rid, merge):
    return _cmd(ctx, rid, 'close', rid, '--reason', 'landed in %s' % merge)
