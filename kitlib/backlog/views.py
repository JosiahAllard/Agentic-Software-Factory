"""The backlog's read views, as lines (moved from tools/backlog.py's read verbs, behaviour
unchanged; docs/backlog.md). Each takes the plan.Context and snapshot kitlib.backlog.opener's
open_for and load_for_read give, and `out(line)`, called once per line in order; a malformed
request is Usage, raised before any line except in list_lines, which raises it after the banner
(`orphans` with another filter, `on` without `blocked`). Nothing here opens, loads or writes the
store.

  banner(snap, out)                        the store's banner lines; the Banner
  row(rec, ranks)                          one record's list line
  next_lines(ctx, snap, out, *, show_all=False, cap=None, seeds=())    `next`
  show_lines(ctx, snap, out, rid)          `show`
  find_lines(ctx, snap, out, text)         `find`
  list_lines(ctx, snap, out, *, orphans=False, blocked=False, on=None, needs_priority=False,
             status=None, area=None)       `list`
  narrow_close(ctx, recs)                  `list --blocked`'s "narrow and close?" marks
  releasable_holds, narrow_lines: the offer's helpers next_lines uses
"""
import datetime

from . import at_landing
from . import find as findmod
from . import offer as omod
from . import orphans as orphanmod
from . import plan as pmod
from . import plan_narrow
from . import record as rmod
from . import suggest
from . import unblocks as umod
from .errors import Usage


def banner(snap, out):
    b = omod.Banner(snap)
    for line in b.lines():
        out(line)
    return b


def row(rec, ranks):
    return '%4s  %-28s p%-2s %-7s %-10s %s' % (
        omod.rank_label(rec, ranks), rec.id, rec.get('priority') or '?', rec.get('state') or '?',
        rec.get('area') or '?', rec.get('summary') or '')


def next_lines(ctx, snap, out, *, show_all=False, cap=None, seeds=()):
    """`next`: `show_all` is --all, `cap` --cap, `seeds` the --with ids."""
    if show_all and cap is not None:
        raise Usage('`--all` lists every startable item; it takes no `--cap`')
    if cap is not None and cap < 1:
        raise Usage('`--cap %d`: the cap is a whole number >= 1' % cap)
    # The repository's cap (`.kit.json` backlog.cap, plan.Context.cap): the one `pull` checks.
    cap = None if show_all else (cap if cap is not None else ctx.cap)
    b = omod.Banner(snap)
    hub = omod.hub_once()
    released, hub_note = releasable_holds(ctx, snap, hub)
    for line in b.lines():
        if released and line.startswith('held '):
            line += '  (%d releasable, below)' % len(set(r.id for r, _ in released))
        out(line)
    warn = b.queue_warning()
    if warn:
        out(warn)
    for line in b.review_lines():
        out(line)
    holding, dead, why = ctx.in_flight_split(snap)
    if why:
        out('in flight: cannot read the branches (%s); every pull holds its scope' % why)
    for rec in dead:
        # The record's own session takes a dead pull over with a plain `pull` (plan_pull);
        # anyone else releases it first.
        taker = ('a pull by session %s takes it over; otherwise ' % rec.get('session')
                 if rec.get('session') else '')
        out('DEAD PULL %s (pulled_by %s has no branch): %s`release %s --reason ...`'
            % (rec.id, rec.get('pulled_by'), taker, rec.id))
    # The offer `pull` checks against (plan_narrow.offer_for): the branch's own pulls take no scope.
    # A record held only by one live pull's protected set is offered narrowed (NARROWS below);
    # `next` writes nothing, and `pull` of it writes the narrowing.
    offers, passed, _holding, own = plan_narrow.offer_for(snap, ctx, cap=cap, seeds=seeds,
                                                          holding=holding, narrow=True)
    mine = [r.id for r in holding if own and r.get('pulled_by') == own]
    if mine:
        out('as branch %s: its own pulls (%s) take no scope here, so a record overlapping only '
            'them is offered to bundle onto it' % (own, ', '.join(mine)))
    held = umod.Unblocks(snap)
    ranks = omod.ranked(snap, held)
    out('')
    out('NEXT (%d offered%s%s)' % (len(offers), ', session %s' % ctx.session if ctx.session else '',
                                   ', --all: no cap' if cap is None else ''))
    parts = at_landing.part_landed(ctx, [o.rec.id for o in offers])
    for o in offers:
        why = offer_why(o.rec, held)
        out(row(o.rec, ranks) + ('  (%s)' % why if why else '')
            + ('  (landed-part: %s)' % parts[o.rec.id][:10] if o.rec.id in parts else '')
            + ('  (--with)' if o.seeded else '')
            + ('  (narrows, below)' if o.split is not None else ''))
        for path, rid in o.shares:
            out('    ' + omod.shares_line(path, rid))
    if held.cycle_line():
        out(held.cycle_line())
    for p in passed:
        out('  passed over %s (rank %s): %s -> next: `%s`'
            % (p.rec.id, p.rank, p.why, suggest.row(ctx, snap, p, offers)))
    if cap is None or len(offers) < cap:
        # A short offer under --session: the records it never offers are other sessions'.
        note = b.session_note(ctx.session, len(offers))
        if note:
            out(note)
    for line in (omod.idle_lines(ctx.session_live)
                 + omod.unread_lines(ctx.session_live, passed)):
        out(line)
    summary = omod.blocker_summary(passed)
    if summary:
        out('  blockers, most first:')
        for line in summary:
            out('    ' + line)
    # A short offer's causes (docs/backlog.md "next: a short offer's causes").
    if hub_note:
        out(hub_note)
    for line in ([line for _, line in released] + omod.lapsed_lines(snap, ctx.session, ranks)
                 + omod.root_lines(snap, held)):
        out(line)
    restores = omod.restore_lines(snap, ctx.session, ctx.history(snap))
    for line in restores:
        out(line)
    narrow = narrow_lines(ctx, passed, holding, own)
    for line in narrow:
        out(line)
    narrows = [o for o in offers if o.split is not None]
    for o in narrows:
        out(omod.narrows_line(o))
    n, kinds = omod.pass_counts(passed)
    why = ', '.join('%d %s' % (c, k) for k, c in kinds if c)
    out('counts: %d offered | %d pullable | %d passed over%s | %d releasable | %d narrow%s%s'
        % (len(offers), b.count(omod.PULLABLE), n, ' (%s)' % why if why else '',
           len(released), len(narrow), ' | %d narrows' % len(narrows) if narrows else '',
           ' | %d restore' % len(restores) if restores else ''))


def releasable_holds(ctx, snap, hub=None):
    """omod.releasable_holds for the session, against the store's history, this machine's hub
    and today."""
    return omod.releasable_holds(snap, ctx.session, ctx.history(snap), hub, ctx.date())


def offer_why(rec, held):
    """An offered record's note: an unpriced one names the price it inherits
    (`unpriced; offered at pK inherited from ID (unblocks N)`), any other what it unblocks
    (unblocks.Unblocks.why); None when it unblocks nothing."""
    got = omod.inherited(rec, held)
    if got is not None:
        return 'unpriced; offered at p%d inherited from %s (unblocks %d)' % (
            got + (held.count.get(rec.stem, 0),))
    return held.why(rec)


def narrow_lines(ctx, passed, holding, own):
    """omod.narrowings; the live branches are diffed (plan's fold-in diff, read only) only when a
    pass-over asks for it."""
    if not omod.wants_narrowing(passed):
        return []
    changes, _notes, unknown = plan_narrow._live_changes(ctx, holding, own)
    dirty = plan_narrow.live_dirty(ctx, holding, changes)
    return omod.narrowings(passed, holding, changes, unknown, dirty)


NARROW_DAYS = 7         # a hold older than this, with Part-of work landed, is a narrow-and-close candidate


def narrow_close(ctx, recs):
    """`{id: mark}` for each held record of `recs` whose hold is more than NARROW_DAYS old (the
    oldest date of its `Blocked on` notes, rmod.hold_note, against today) and that has a `Part-of:`
    commit on the code main (at_landing.part_landed, asked only of the old ones). No note or a
    date that is no calendar day: no age, no mark."""
    today = datetime.date.fromisoformat(ctx.date())
    since = {}
    for r in recs:
        days = []
        for m in r.all('blocked_on'):
            note = rmod.hold_note(r, m)
            try:
                days.append(datetime.date.fromisoformat(note.date)) if note else None
            except ValueError:
                pass
        if days and (today - min(days)).days > NARROW_DAYS:
            since[r.id] = min(days)
    parts = at_landing.part_landed(ctx, list(since))
    return {rid: '  [narrow and close?: Part-of landed %s, held since %s]' % (
        parts[rid][:10], since[rid]) for rid in since if rid in parts}


def show_lines(ctx, snap, out, rid):
    """`show`: NotFound or Ended (pmod.require_shown) for an id the store does not hold."""
    rec = pmod.require_shown(snap, ctx, rid)
    ranks = omod.ranked(snap)
    bucket, _ = omod.classify(rec)
    out('%s  rank %s  %s  (%s)' % (rec.id, omod.rank_label(rec, ranks), bucket, rec.path))
    if rmod.is_owner_held(rec):
        out('OWNER HOLD (%s): %s' % (rmod.owner_hold_label(rec), rec.get('owner_ask')))
    uses = plan_narrow.uses_shown(snap, ctx, rec)
    if uses:
        out(uses)
    out('')
    out((rec.text or '').rstrip('\n'))


def find_lines(ctx, snap, out, text):
    if not text.strip():
        raise Usage('`find` needs some text to look for')
    banner(snap, out)
    lines, omitted = findmod.search(snap, ctx.store, text)
    if not lines:
        out('no record matches "%s" (open or closed)' % text.strip())
        return
    for line in lines:
        out(line)
    out('%d hit(s) shown%s' % (len(lines), ', %d more left out (narrow the text)' % omitted
                               if omitted else ''))


def list_lines(ctx, snap, out, *, orphans=False, blocked=False, on=None, needs_priority=False,
               status=None, area=None):
    """`list` with its filters: `orphans` --orphans, `blocked` --blocked, `on` --on,
    `needs_priority` --needs-priority, `status` --status, `area` --area."""
    banner(snap, out)
    if orphans:
        if blocked or on or needs_priority or status or area:
            raise Usage('`--orphans` takes no other `list` filter (it lists the pulled records)')
        out('')
        for line in orphanmod.lines(ctx, snap):
            out(line)
        return
    ranks = omod.ranked(snap)
    recs = snap.readable
    if area:
        recs = [r for r in recs if r.get('area') == area]
    if needs_priority:
        # A record marked for review at `-` still wants its price (the pricing pass). One that
        # holds up priced work is left out: the offer prices it (docs/backlog.md "next: the rank").
        held = umod.Unblocks(snap)
        recs = sorted((r for r in recs if r.stem not in held.best and (
                       omod.classify(r)[0] == omod.UNPRIORITISED_OPEN or
                       omod.classify(r)[0] == omod.REVIEW and r.get('priority') == '-')),
                      key=lambda r: r.id)
    elif blocked:
        recs = [r for r in recs if omod.classify(r)[0] == omod.HELD]
        if on:
            recs = [r for r in recs if on in r.all('blocked_on')]
        recs = sorted(recs, key=lambda r: (', '.join(r.all('blocked_on')), r.id))
    elif on:
        raise Usage('`--on` filters `--blocked`')
    if status:
        recs = [r for r in recs if r.get('state') == status]
    else:
        recs = sorted(recs, key=lambda r: (str(ranks.get(r.id, 10 ** 6)).zfill(7), r.id))
    out('')
    marks = narrow_close(ctx, recs) if blocked else {}
    for r in recs:
        line = row(r, ranks)
        if blocked:
            line += '  [%s]' % ', '.join(r.all('blocked_on')) + marks.get(r.id, '')
        if r.get('state') == 'parked':
            days = rmod.parked_days(r, ctx.date())
            age = '?' if days is None else '%dd' % days
            line += '  [q %s, parked %s]' % (r.get('q') or '?', age)
        if r.has('review'):
            line += '  [review %s]' % r.get('review')
        out(line)
    out('%d record(s)' % len(recs))
