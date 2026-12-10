"""The plans that take and give up a record: `pull` (a takeover among them) and `release`, the
design approval `design-approve` writes (plan_approve; design_text and design_sha, the form it
hashes; docs/backlog.md "Design pulls"), and the stopped-pull notes `block`, `set-status` and `unblock` write and read (stop_pull,
restore_pull; docs/backlog.md "Stopping a pull"). kitlib/backlog/plan.py has the shared Context.
"""
import hashlib
import re

from kitlib import kitroot
from kitlib.git import cmd, refs

from . import narrowed as nmod
from . import offer as omod
from . import plan_narrow as narrow
from . import policy
from . import record as rmod
from . import scope as bscope
from . import suggest
from .errors import Failure, Refusal, Usage
from .plan import _text, branch_name_error, reason_error, refuse_machine_paths, require, shared_of
from .store import Change


# --- pull / release -------------------------------------------------------------------------------

def plan_pull(snap, ctx, rid, reason=None, may_collide=False, blocker=None, batch=False,
              design=False):
    """Take an open record and record the branch. One in `next`'s offer pulls plainly; one
    outside it (an unpriced one among them, unless it blocks priced work: `next` offers that at
    its price) needs `--reason` and records `preempt` and the `displaced` offer, computed
    here. In the offer means in `next`'s offer as the caller's branch prints it (its own pulls
    left out, so a record overlapping only them is offered) or as `next` prints it without a
    branch (current_offer).
    A record held on the owner is `state: blocked`, so it is refused (as tools/backlog.py's role
    check refuses `pull-held` to every role). One whose scope collides with a live pull on another branch (one on the caller's
    branch is no collision) is the `pull-collision` row (kitlib/backlog/roles.py): refused unless
    `may_collide` (the caller's role may take it), and then it needs `--reason`, recorded in
    `preempt`, and the Change names the row (_collision_change). An unmet `requires:` refuses.
    The fold-in guard (`_pull_fold_hits`): one whose scope overlaps a path another live pull's
    branch changed is that row too; `next` passes such a record over, so its refusal comes
    before the not-offered one. A `uses:` resource live pulls on other branches fill
    (resource_hits) is the same row.
    A pulled record refuses, unless its pull is dead and it is this session's: see
    `_plan_takeover`.
    A record batched for another branch (`batch:`, offer.held_for_batch) refuses for every role:
    a lead lifts the hold (`set ID --unset batch`) first. `batch` (a topic session's pull,
    opener.planner): a record batched for this branch is offered with the whole batch first
    (batch_members as current_offer's seeds), so its rank order is no refusal; no `preempt` is
    written.
    A record `next` offers by narrowing (NARROWS, an offer's `split`) is pulled with the split
    current_offer recomputes from git now, so T grown since `next` keeps less (printed), and a
    split that no longer holds refuses as not offered, naming why. The pull takes `split.keep`
    and writes a `narrowed:` line per member given up; when the live pull gives up a member too
    (it has a `## Files`), its record is narrowed in the same store write, which is the
    `pull-collision` row (refused unless `may_collide`; no `--reason` needed, as the offer
    named it). Takeover never narrows (`_plan_takeover`).
    `design` (`pull --design`; docs/backlog.md "Design pulls"): a design pull writes `design:`,
    the code main as fetched, and claims no scope or resource (omod.claims), so no collision,
    resource or fold check runs and no narrowing is taken; one `next` passed over only on a live
    pull is in order. Its branch claims the scope with a plain `pull` (claim_design). A plain
    pull of a record with `design_base:` prints the STALE note (stale_lines)."""
    refuse_machine_paths('--reason', reason)
    rec = require(snap, rid)
    held = rec.get('batch')
    if held is not None and held != ctx.current_branch():
        raise Refusal('`%s` is held for the batch on %s (`batch: %s`), and only that branch pulls '
                      'it. A coordinator lifts the hold first, in its own step: `%s`'
                      % (rid, held, held, suggest.batch(ctx, rid)))
    if reason is not None:
        reason = ' '.join(reason.split())
        if not reason:
            raise Usage('`--reason` was given blank')
    state = rec.get('state')
    if state == 'pulled' and not design and rec.has('design') and \
            rec.get('pulled_by') == ctx.current_branch():
        return claim_design(snap, ctx, rec, reason, may_collide, blocker)
    if design and state != 'open':
        raise Usage('`pull %s --design` takes an open record, and it is `state: %s`%s'
                    % (rid, state, '; its branch claims the scope with a plain `pull %s`' % rid
                       if rec.has('design') else ''))
    if state == 'pulled':
        return _plan_takeover(snap, ctx, rec, reason, may_collide, blocker)
    if state != 'open':
        raise Refusal('`%s` is `state: %s`, and `pull` takes an open record. %s first, in its own '
                      'step%s' % (rid, state, 'Unblock it' if state == 'blocked' else 'Open it',
                                  suggest.then(suggest.not_open(ctx, snap, rec))))
    if rec.has('review'):
        raise Refusal('`%s` is marked for review (review: %s); a coordinator clears it before '
                      'anyone pulls it: `%s`' % (rid, rec.get('review'), suggest.review(ctx, rid)))
    if rec.get('priority') == rmod.RETIRED_PRIORITY:
        # a leftover owner hold: pricing it would lift the hold, so name the hold, not a price
        raise Refusal('`%s` is `priority: -1`, a retired owner hold, never pulled or priced away: '
                      'the owner moves it to an owner hold, %s%s'
                      % (rid, rmod.OWNER_HOLD_FORM % {'hub': kitroot.command('hub'), 'id': rid},
                         suggest.then(suggest.show(ctx, rid))))
    if blocker is not None:
        other = snap.get(blocker)
        if other is None or 'item:%s' % rid not in other.all('blocked_on'):
            raise Usage('`--blocker %s` is not a record blocked on `item:%s`' % (blocker, rid))
    missing = ctx.unmet(snap)(rec)
    if missing:
        raise Refusal('`%s` requires %s, which is unmet: %s%s' % ((rid,) + missing[0] + (
            suggest.then(suggest.requires(ctx, snap, rid, missing[0])),)))
    branch = ctx.current_branch()
    seeds = narrow.batch_members(snap, branch) if batch and held == branch else ()
    whys = {}
    diffs = []
    offers, passed, holding, also, offer_notes = narrow.current_offer(snap, ctx, branch, seeds,
                                                                      whys, diffs)
    offered = rec in [o.rec for o in offers] or rec in also or (design and any(
        p.rec is rec and p.blocker and p.blocker[1] in [r.id for r in holding] for p in passed))
    split = None if design else next((o.split for o in offers if o.rec is rec), None)
    scopes, others = rec.all('scope'), holding
    if split is not None:
        # what the pull takes is what the narrowing leaves it, clear of each live pull it
        # narrowed against by construction
        against = [p.other for p in split.parts]
        scopes, others = split.keep, [r for r in holding if not any(r is o for o in against)]
    shared = shared_of(ctx)
    hits, shares, full, folds, notes, pairs = [], [], [], [], [], []
    if not design:
        hits = narrow.live_hits(scopes, others, skip=rid, branch=branch, shared=shared,
                                pairs=pairs)
        shares = narrow.live_shares(scopes, others, skip=rid, branch=branch, shared=shared)
        full = narrow.resource_hits(rec.all('uses'), holding, ctx.capacity(snap), skip=rid,
                                    branch=branch)
        folds, notes = narrow._pull_fold_hits(ctx, scopes, holding, branch, diffs)
    # The fold refusal first: `next` passes a folding record over, so "not in the offer" would
    # hide the reason and the override that this one names.
    override = '%s, with `pull %s --reason "<why>"`' % (policy.row_text('pull-collision'), rid)
    unnarrowed = ('. No narrowing clears it (if `next` showed one, that narrowing no longer '
                  'holds): %s' % whys[rid] if rid in whys and split is None else '')
    if folds and (not may_collide or reason is None):
        raise Refusal(narrow._fold_message(rid, folds, override) + unnarrowed
                      + _fold_action(ctx, snap, rid, folds))
    if not offered and reason is None:
        raise Refusal('`%s` is not in `next`\'s offer - %s. An out-of-order pull is a pre-emption: '
                      'a lead runs `pull %s --reason "<why>"` (recorded); a worker stops and '
                      'reports%s'
                      % (rid, omod.not_offered_why(rec, passed, ctx.session,
                                                   omod.ranked(snap)), rid,
                         '. Its %s with a live pull, so it is %s'
                         % ('scope collides' if hits else 'resource collides', override)
                         if hits or full else '') + unnarrowed
                      + suggest.then(suggest.not_offered(ctx, snap, rec, passed, offers)))
    if split is not None and split.narrows_other() and not may_collide:
        hit = [p.other for p in split.parts if p.l_changes]
        raise Refusal('`%s` is offered by narrowing the live pull%s %s (NARROWS), and '
                      'writing the narrowing of %s is %s. A worker stops and reports; a lead '
                      'runs `%s`' % (rid, '' if len(hit) == 1 else 's',
                                     ', '.join('%s on %s' % (o.id, o.get('pulled_by'))
                                               for o in hit),
                                     ', '.join(o.id for o in hit),
                                     policy.row_text('pull-collision'), suggest.pull(ctx, rid)))
    if (hits or full) and (not may_collide or reason is None):
        raise Refusal('`%s` collides with a live pull: %s. `--reason` alone never overrides it: '
                      'pulling it anyway is %s%s' % (rid, '; '.join(hits + full), override,
                                                    suggest.then(suggest.collision(
                                                        ctx, rec, pairs, full))))
    lines = offer_notes + notes + ['PULLED %s - state: open -> pulled' % rid, '  pulled_at:  %s' % ctx.date(),
                     '  pulled_by:  %s' % branch] + ['  ' + s for s in shares]
    resume = resume_line(rec.body)
    if resume:
        lines.append(resume)
    today = ctx.date()
    changes = [('state', ['pulled']), ('pulled_at', [today]), ('pulled_by', [branch]),
               ('pulled_session', pull_session(ctx))]
    subject = 'backlog: pull %s onto %s' % (rid, branch)
    if design:
        base, sha = narrow._code_main(ctx)
        if not sha:
            raise Failure('the code main `%s` does not resolve here, so the commit the design '
                          'reads cannot be recorded' % base)
        changes.append(('design', [sha]))
        lines.append('  design:     %s (claims no scope until this branch pulls it again)' % sha)
        subject += ' for its design'
    elif rec.has('design_base'):
        lines += stale_lines(ctx, rec.get('design_base'), scopes)
    if offered and not folds:
        changes += [(k, []) for k in rmod.PREEMPT_KEYS]
    else:
        recorded = reason
        if blocker is not None:
            recorded += ' (unblocks %s)' % blocker
        lines += [] if design else narrow._collisions(rec, holding, shared)
        lines += ['warning: %s' % f for f in full + folds]
        offers = [o for o in offers if o.rec is not rec]
        displaced = ['%s rank %s priority %s' % (o.rec.id, o.rank, o.rec.get('priority'))
                     for o in offers] or ['-']
        changes += [('preempt', [recorded]), ('preempt_by', [branch]), ('preempt_at', [today]),
                    ('displaced', displaced)]
        lines.append('  preempt:    %s' % recorded)
        lines += ['  displaced:  %s' % d for d in displaced]
        subject += ', pre-empting %d offered item%s' % (len(offers), '' if len(offers) == 1 else 's')
    writes = {}
    if split is not None:
        more, subject = _apply_split(split, rec, branch, changes, writes, subject)
        lines += more
    pairs = rmod.apply_changes(rec.pairs(), changes)
    writes[rid] = _text(pairs, rec.body)
    change = Change(writes, subject, lines)
    if hits or full or folds or (split is not None and split.narrows_other()):
        narrow._collision_change(change, 'pull')
    return change


def claim_design(snap, ctx, rec, reason, may_collide, blocker, approval=None):
    """A plain `pull` of the caller's branch's own design pull (`design:`), or its approval
    (plan_approve, `approval` its design_by and design_sha changes): it claims the scope and
    resources, with the collision, resource and fold checks a pull runs (the `pull-collision`
    row: refused unless `may_collide` and `--reason`, then recorded in `preempt`), moves
    `design:` to `design_base:` and prints the STALE note (stale_lines). The scope it claims is
    the record's `## Files` (offer.files_section) when that lists any path, each one the scope
    covers (scope.covers; a claim never widens the scope, a lead's `set --add-scope` does); a
    `## Files` that cannot be read refuses, and one that lists nothing leaves the scope whole."""
    rid, branch = rec.id, rec.get('pulled_by')
    if blocker is not None:
        raise Usage('`pull %s` claims the scope of this branch\'s design pull, and takes no '
                    '`--blocker`' % rid)
    scopes, shared = rec.all('scope'), shared_of(ctx)
    files, why = omod.files_section(rec.body)
    if files is None:
        raise Refusal('`%s` is this branch\'s design pull, and its `## Files` cannot be read, so '
                      'no scope is claimed from it: %s. Fix the section (`set %s --body-file`), '
                      'then claim again' % (rid, why, rid))
    outside = [p for p in files if not bscope.covers(scopes, p)]
    if outside:
        raise Refusal('`%s` is this branch\'s design pull, and its `## Files` names %s, outside '
                      'its scope; a claim never widens the scope. A lead adds each path first, '
                      'in its own step: `set %s --add-scope <path>`' % (rid, ', '.join(outside), rid))
    scopes = files or scopes
    holding, _dead, _why = ctx.in_flight_split(snap)
    hits = narrow.live_hits(scopes, holding, skip=rid, branch=branch, shared=shared)
    full = narrow.resource_hits(rec.all('uses'), holding, ctx.capacity(snap), skip=rid,
                                branch=branch)
    folds, notes = narrow._pull_fold_hits(ctx, scopes, holding, branch)
    override = '%s, with `pull %s --reason "<why>"`' % (policy.row_text('pull-collision'), rid)
    if folds and (not may_collide or reason is None):
        raise Refusal(narrow._fold_message(rid, folds, override))
    if (hits or full) and (not may_collide or reason is None):
        raise Refusal('`%s` is this branch\'s design pull, and claiming its scope collides with a '
                      'live pull: %s. Claiming it anyway is %s'
                      % (rid, '; '.join(hits + full), override))
    base = rec.get('design')
    changes = [('design', []), ('design_base', [base])] + list(approval or ())
    lines = notes + ['CLAIMED %s - design pull -> build pull on %s' % (rid, branch),
                     '  design_base: %s' % base]
    if files:
        changes.append(('scope', files))
        lines.append('  scope:      %s (its `## Files`)' % ' / '.join(files))
    lines += ['  %s: %s' % (k, v[0]) for k, v in approval or ()]
    lines += ['  ' + s for s in narrow.live_shares(scopes, holding, skip=rid, branch=branch,
                                                   shared=shared)]
    if hits or full or folds:
        changes += [('preempt', [reason]), ('preempt_by', [branch]),
                    ('preempt_at', [ctx.date()]), ('displaced', ['-'])]
        lines += ['warning: %s' % f for f in hits + full + folds]
        lines.append('  preempt:    %s' % reason)
    lines += stale_lines(ctx, base, scopes)
    subject = (APPROVE_SUBJECT if approval else 'backlog: pull %s onto %s') % (rid, branch)
    change = Change({rid: _text(rmod.apply_changes(rec.pairs(), changes), rec.body)},
                    subject + ', claiming its scope', lines)
    if hits or full or folds:
        narrow._collision_change(change, 'pull')
    return change


# --- design-approve (docs/backlog.md "Design pulls") -----------------------------------------------

DESIGN_HEADING = 'design'                 # section_span's title: casefolded
APPROVE_SUBJECT = 'backlog: approve design of %s on %s'


def plan_approve(snap, ctx, rid, reviewer):
    """`design-approve`: the approval of the record `rid`'s `## Design` by the design review
    `reviewer`, `design_sha` the section's own design_sha now. Only
    kitlib.landing.verdicts.publish_design runs it, after its judge passed (no backlog.py or
    kit-records form). Refused unless the record is pulled by the caller's branch and its
    `## Design` has text; refused too when `reviewer` already approved it and the section changed
    since (the cheap close: a changed design needs a fresh review). A design pull (`design:`) is
    claimed with it (claim_design, no collision taken: a lead claims over one with `pull --reason`
    first); a pull already claimed gets `design_by` and `design_sha` alone."""
    rec = require(snap, rid)
    branch = ctx.current_branch()
    if rec.get('state') != 'pulled' or rec.get('pulled_by') != branch:
        raise Refusal('`%s` is not pulled by %s, so a design review of this branch approves nothing '
                      'on it' % (rid, branch))
    text = design_section(rec.body)
    if text is None or not design_text(text):
        raise Refusal('`%s` has no `## Design` text: the design is written into the record\'s '
                      '`## Design` section (skill builder, step 3) before it is reviewed' % rid)
    sha = design_sha(text)
    if rec.get('design_by') == reviewer and rec.get('design_sha') not in (None, sha):
        raise Refusal('the `## Design` of `%s` changed since %s approved it: a changed design needs a '
                      'fresh review' % (rid, reviewer))
    approval = [('design_by', [reviewer]), ('design_sha', [sha])]
    if rec.has('design'):
        return claim_design(snap, ctx, rec, None, False, None, approval=approval)
    lines = ['APPROVED %s - the design of %s' % (rid, branch)] + \
        ['  %s: %s' % (k, v[0]) for k, v in approval]
    return Change({rid: _text(rmod.apply_changes(rec.pairs(), approval), rec.body)},
                  APPROVE_SUBJECT % (rid, branch), lines)


def design_section(body):
    """The lines below a record body's `## Design` heading, to the end of its section_span, as
    one text; None when it has none."""
    span = omod.section_span(body, DESIGN_HEADING)
    if span is None:
        return None
    return '\n'.join((body or '').split('\n')[span[0] + 1:span[1]])


def design_text(text):
    """`text` (a `## Design` section's) as the approval compares it: no
    leading byte-order mark, each line without its ending (CRLF, CR or LF) and trailing white
    space, no blank line at either end, the lines joined by LF."""
    lines = [line.rstrip() for line in text.lstrip('﻿').splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return '\n'.join(lines)


def design_sha(text):
    """The sha256 (hex) of design_text(`text`) as UTF-8."""
    return hashlib.sha256(design_text(text).encode('utf-8')).hexdigest()


def stale_lines(ctx, base, scopes):
    """The STALE note, never a refusal (docs/backlog.md "Design pulls"): the paths the code main
    as fetched changed since `base` (the commit a design read) that meet `scopes`, [] when none
    did; a NOTE when git cannot tell."""
    out = why = None
    try:
        _rev, sha = narrow._code_main(ctx)
    except Failure as exc:
        sha, why = None, str(exc)
    if sha:
        out, why = cmd.run(['diff', '--no-renames', '--name-only', '-z', base, sha, '--'],
                           ctx.root)
    if not sha or out is None:
        return ['NOTE: cannot tell whether main changed the design\'s scope since %s: %s'
                % (base[:10], why or 'the code main does not resolve')]
    shared = shared_of(ctx)
    paths = sorted(set(p for p in out.decode('utf-8', errors='replace').split('\0') if p))
    changed = [p for p in paths if narrow._change_hits(scopes, {'main': [('main', [p])]}, shared)]
    if not changed:
        return []
    return ['STALE: main changed %s in the design\'s scope since %s; ask a design reviewer to '
            're-check ## Design' % (', '.join(changed[:10]) + (' and %d more' % (len(changed) - 10)
                                                              if len(changed) > 10 else ''),
                                    base[:10])]


def _apply_split(split, rec, branch, changes, writes, subject):
    """The narrowing `pull` of `rec` onto `branch` writes (an offer's Split, omod.split_all):
    `rec` takes `split.keep` and a `narrowed:` line per (member it gave up, live pull it
    collided with) (added to `changes`); each live pull of `split.parts` that gives up a member
    too (it has a `## Files`) takes its `other_keep` and its own lines, in `writes`, so every
    record goes in one store write. A record narrowed again keeps one line per (member, other
    id) (narrowed.merge_lines). `(lines to print, subject)`."""
    def said(rid, whom, side):
        return 'NARROWED %s for %s: %s' % (rid, whom, omod.side_text(side))
    lines = []
    new = [(m, p.other.id, p.other.get('pulled_by')) for p in split.parts for m in p.c_members]
    changes.append(('scope', list(split.keep)))
    if new:
        changes.append(('narrowed', nmod.merge_lines(rec.all('narrowed'), new)))
        lines.append(said(rec.id, ', '.join('%s on %s' % (p.other.id, p.other.get('pulled_by'))
                                             for p in split.parts if p.c_members),
                          split.c_changes))
    lines += ['  scope:      %s' % m for m in split.keep]
    lines += ['  narrowed:   %s %s %s' % n for n in new]
    narrowed = []
    for p in split.parts:
        other = p.other
        if not p.l_changes:
            lines.append('%s %s' % (other.id, omod.side_text([], p.plan)))
            continue
        new = [(m, rec.id, branch) for m, _d, _k in p.l_changes]
        pairs = rmod.apply_changes(other.pairs(), [
            ('scope', list(p.other_keep)),
            ('narrowed', nmod.merge_lines(other.all('narrowed'), new))])
        writes[other.stem] = _text(pairs, other.body)
        lines.append(said(other.id, '%s on %s' % (rec.id, branch), p.l_changes))
        lines += ['  scope:      %s' % m for m in p.other_keep]
        lines += ['  narrowed:   %s %s %s' % n for n in new]
        narrowed.append(other.id)
    return lines, subject + (', narrowing %s' % ', '.join(narrowed) if narrowed else '')


def _plan_takeover(snap, ctx, rec, reason, may_collide, blocker):
    """A pull of a pulled record. It refuses `already in flight`, unless the record's `session:` is
    the caller's session and its pull is dead by `next`'s test (omod.in_flight_split: git
    answered and no branch, remote-tracking branch or worktree has its `pulled_by`); then the
    pull moves to this branch, `pulled_at` restamped, any pre-emption lines kept as the first pull
    wrote them, with the scope-collision warnings a pre-empting pull prints. A takeover whose scope
    collides with a live pull on another branch, or folds into one's diff (`_pull_fold_hits`),
    is the `pull-collision` row, as a pull is: refused unless `may_collide`, and the Change names
    the row (_collision_change); a design pull (`design:`) claims nothing, so it runs none of
    those checks; a record with `design_base:` prints the STALE note (stale_lines), as any later
    pull does. The design approval (`design_by`, `design_sha`) is dropped, as a release drops it: the
    new branch publishes its own. It takes no flag. A dead pull marked for review refuses, as `pull` of a marked record does,
    until `clear-review`. A failed git probe
    holds the pull (fail closed). A `pulled_by` that landed on the code main (a `Merge <branch>`
    merge on its first-parent line, committed on or after the `pulled_at` day; one brought in
    inside another branch does not count) is not dead but unclosed:
    that refuses, and a git that cannot say fails."""
    rid, old = rec.id, rec.get('pulled_by')
    holding, dead, why = ctx.in_flight_split(snap)
    if not ctx.session or rec.get('session') != ctx.session or rec not in dead:
        raise Refusal('`%s` is already in flight - pulled %s by %s%s'
                      % (rid, rec.get('pulled_at'), old, suggest.then(suggest.takeover(
                          ctx, rec, dead, why, _landed(ctx, rec) if rec in dead else ''))))
    if rec.has('review'):
        raise Refusal('`%s` is a dead pull of this session, and it is marked for review (review: '
                      '%s); a coordinator clears it before anyone takes it over: `%s`'
                      % (rid, rec.get('review'), suggest.review(ctx, rid)))
    hits, full, folds, notes, pairs = [], [], [], [], []
    if not rec.has('design'):           # a design pull claims nothing, so nothing collides
        hits = narrow.live_hits(rec.all('scope'), holding, skip=rid,
                                branch=ctx.current_branch(), shared=shared_of(ctx), pairs=pairs)
        full = narrow.resource_hits(rec.all('uses'), holding, ctx.capacity(snap), skip=rid,
                                    branch=ctx.current_branch())
        folds, notes = narrow._pull_fold_hits(ctx, rec.all('scope'), holding,
                                              ctx.current_branch())
    given = [f for f, v in (('--reason', reason), ('--blocker', blocker)) if v is not None]
    if given:
        raise Usage('`%s` is a dead pull of this session (pulled_by %s has no branch): `pull %s` '
                    'takes it over as it stands, with no %s' % (rid, old, rid, ', '.join(given)))
    base, sha = narrow._code_main(ctx)
    if not sha:
        raise Failure('the code main `%s` does not resolve here, so whether %s landed cannot be '
                      'told: set `backlog.code_main` in .kit.json to the branch code lands on'
                      % (base, old))
    merge = narrow.landing_merge(ctx.root, ctx.code_main, old, since=rec.get('pulled_at'), rev=sha)
    if merge:
        raise Refusal('`%s` was pulled by %s, which has landed on %s (%s): close the record, do '
                      'not take it over%s' % (rid, old, ctx.code_main, merge,
                                              suggest.then(suggest.landed(ctx, rid, merge))))
    override = '%s, with `pull %s`' % (policy.row_text('pull-collision'), rid)
    if (hits or full) and not may_collide:
        raise Refusal('`%s` is a dead pull of this session, and its %s with a live pull: %s. '
                      'Taking it over anyway is %s%s'
                      % (rid, 'scope collides' if hits else 'resource collides',
                         '; '.join(hits + full), override,
                         suggest.then(suggest.collision(ctx, rec, pairs, full))))
    if folds and not may_collide:
        raise Refusal(narrow._fold_message(rid, folds, override)
                      + _fold_action(ctx, snap, rid, folds))
    branch = ctx.current_branch()
    today = ctx.date()
    pairs = rmod.apply_changes(rec.pairs(), [('pulled_at', [today]), ('pulled_by', [branch]),
                                             ('pulled_session', pull_session(ctx)),
                                             ('design_by', []), ('design_sha', [])])
    lines = notes + ['PULLED %s - took over a dead pull from %s (it has no branch)' % (rid, old),
                     '  pulled_at:  %s -> %s' % (rec.get('pulled_at'), today),
                     '  pulled_by:  %s -> %s' % (old, branch)]
    if rec.has('design_by'):
        lines.append('  design_by:  %s dropped (publish a design review on this branch)' % rec.get('design_by'))
    resume = resume_line(rec.body)
    if resume:
        lines.append(resume)
    if not rec.has('design'):
        lines += narrow._collisions(rec, holding, shared_of(ctx))
    if rec.has('design_base'):
        lines += stale_lines(ctx, rec.get('design_base'), rec.all('scope'))
    lines += ['warning: %s' % f for f in full + folds]
    change = Change({rid: _text(pairs, rec.body)},
                    'backlog: pull %s onto %s, taking over a dead pull from %s' % (rid, branch, old),
                    lines)
    if hits or full or folds:
        narrow._collision_change(change, 'pull')
    return change


def _landed(ctx, rec):
    """plan_narrow.landing_merge of `rec`'s dead pull for the busy refusal's action ('' for
    none), None when git cannot say (the action is then `show`; the refusal stands)."""
    try:
        sha = narrow._code_main(ctx)[1]
        return (narrow.landing_merge(ctx.root, ctx.code_main, rec.get('pulled_by'),
                                     since=rec.get('pulled_at'), rev=sha) or '') if sha else None
    except Failure:
        return None


def _fold_action(ctx, snap, rid, folds):
    """The fold refusal's last sentence: a lead's `--as B pull` for one branch, else `show`."""
    command, by_lead = suggest.fold(ctx, snap, rid, narrow._fold_branches(folds))
    return (suggest.lead if by_lead else suggest.then)(command)


def pull_session(ctx):
    """The `pulled_session` value a pull writes: `[ctx.session]`, or `[]` (none, any old one
    dropped) when no `--session` names the caller or its key is not a session name."""
    key = ctx.session
    return [key] if key and rmod.SESSION_RE.match(key) else []


def _main_commit(ctx):
    """The code main's commit for the quiet probe's verdict check, None when git cannot read it
    (then every queued verdict holds the pull)."""
    try:
        return narrow._code_main(ctx)[1] or None
    except Failure:
        return None


def _quiet_or_refuse(ctx, rid, quiet, refusal):
    """The ` (<note>)` stop_pull prints for a quiet release, or the Refusal when there is no
    `quiet` probe or it says no. `refusal` is `(text, how)`: `how` ends the plain refusal; a
    quiet one ends with suggest.quiet_action instead."""
    text, how = refusal
    if quiet is None:
        raise Refusal('%s. %s' % (text, how))
    note, why = quiet()
    if note is None:
        raise Refusal('%s. Not a quiet release either: %s. %s'
                      % (text, why.rstrip('.'), suggest.quiet_action(ctx, rid, why, how)))
    return ' (%s)' % note


def stop_pull(ctx, rid, holder, live, kept=True, quiet=None):
    """Whether the caller may stop `rid`'s pull by `holder` (block or release it): its holder (the
    caller's branch) may; anybody may when the pull is dead (no local branch, remote-tracking
    branch or worktree by that name: offer.live_branches), or when `ctx.liveness` finds the
    holder's worktree dead. Refused otherwise with `live(why)` -> `(text, how)` (`how` the
    holder's form, suggest.holder_form), `why` None when there is no probe;
    with `quiet` (release only: `quiet() -> (note, None) or (None, why not)`), a live pull it
    allows is stopped too, and its note goes on the `was pulled_by` line.
    Returns `(stopped, lines)`: `stopped` is the body line `Stopped on branch B at <tip>, branch
    kept.` with its newline (its own line, so the `Blocked on` line after it still starts one:
    record.hold_citations), '' when there is no local branch B; `lines` say what was found.
    `kept` False (a landing's release, whose cleanup deletes the branch) reads no branch and
    gives ''."""
    mine = ctx.branch or refs.current_branch(ctx.root)[0]
    if holder == mine:
        how = ''
    else:
        bad = branch_name_error(holder, ctx.root)
        if bad:
            raise Refusal('%s, so what holds the pull of `%s` cannot be checked%s'
                          % (bad, rid, suggest.then(suggest.show(ctx, rid))))
        names, why = omod.live_branches(ctx.root, ctx.remote)
        if names is None:
            raise Failure('cannot tell whether the pull of `%s` by `%s` is dead: %s'
                          % (rid, holder, why))
        if holder not in names:
            how = ' (dead)'
        elif ctx.liveness is None:
            how = _quiet_or_refuse(ctx, rid, quiet, live(None))
        else:
            why, _tip = ctx.liveness(holder)
            how = (_quiet_or_refuse(ctx, rid, quiet, live(why)) if why is not None else
                   ' (its worktree is dead)')
    lines = ['  was pulled_by: %s%s' % (holder, how)]
    if not kept:
        return '', lines
    tip, why = refs.ref_commit('refs/heads/%s' % holder, ctx.root)
    if tip is None:
        raise Failure('cannot read branch `%s` for the body line: %s' % (holder, why))
    if not tip:
        return '', lines
    lines.append('  branch kept: %s at %s' % (holder, tip[:10]))
    return STOPPED_NOTE % (holder, tip[:10]) + '\n', lines


# The body line stop_pull writes, and the pattern resume_line reads it back with, made from it.
STOPPED_NOTE = 'Stopped on branch %s at %s, branch kept.'
STOPPED_RE = re.compile('^%s$' % r'(\S+)'.join(re.escape(p) for p in STOPPED_NOTE.split('%s')),
                        re.M)


def resume_line(body):
    """The line `pull` prints for a record whose body carries stop_pull's note (STOPPED_NOTE),
    naming the branch and tip the work stopped on (the latest note when there are several); None
    when there is none."""
    found = STOPPED_RE.findall(body or '')
    if not found:
        return None
    branch, tip = found[-1]
    return '  resume on %s? Work stopped there at %s, branch kept' % (branch, tip)


# plan_block's `Blocked on M (date): T` line, and the lines that end a stopped pull's wait.
BLOCKED_NOTE_RE = rmod.BLOCK_HEAD_RE
_STOP_ENDED = rmod.HOLD_ENDED
# The line plan_block writes straight after its `Blocked on` line when the pull it stopped had a
# `pulled_session`, so the restore gives it back. Its own line: older readers of STOPPED_NOTE
# (`^...kept.$`) and of the `Blocked on` line never see it.
STOPPED_SESSION = 'Stopped pull session: %s'
STOPPED_SESSION_RE = re.compile('^%s$' % re.escape(STOPPED_SESSION).replace('%s', r'(\S+)'))
# The line plan_block writes next (after any STOPPED_SESSION line) when the pull it stopped was a
# design pull, so the restore gives back a design pull, which claims nothing (docs/backlog.md
# "Design pulls"), not a pull of the scope.
STOPPED_DESIGN = 'Stopped design pull: %s'
STOPPED_DESIGN_RE = re.compile('^%s$' % re.escape(STOPPED_DESIGN).replace('%s', r'([0-9a-f]{40}|[0-9a-f]{64})'))


def blocked_pull(body):
    """`(branch, tip, session, design)` of the pull a `block` stopped and nothing has ended since:
    the latest STOPPED_NOTE is followed straight by plan_block's `Blocked on` line, and no
    `Unblocked (` or `Released (` line comes after it. `session` is the STOPPED_SESSION line's,
    right after the `Blocked on` line, else None; `design` the STOPPED_DESIGN line's, right after
    that, else None. None otherwise."""
    found = list(STOPPED_RE.finditer(body or ''))
    if not found:
        return None
    rest = body[found[-1].end():].split('\n')[1:]
    blocked = BLOCKED_NOTE_RE.match(rest[0]) if rest else None
    if not blocked or any(line.startswith(_STOP_ENDED) for line in rest[1:]):
        return None
    session = STOPPED_SESSION_RE.match(rest[1]) if len(rest) > 1 else None
    at = 2 if session else 1
    design = STOPPED_DESIGN_RE.match(rest[at]) if len(rest) > at else None
    return found[-1].group(1), found[-1].group(2), session.group(1) if session else None, \
        design.group(1) if design else None


def _git_answer(got, what):
    """`got`'s value, `(value, why)` from a kitlib.git.refs probe; Failure when git cannot tell."""
    value, why = got
    if value is None:
        raise Failure('cannot tell %s: %s' % (what, why))
    return value


def _restore_what(rec, branch):
    return 'whether the pull of `%s` by %s comes back' % (rec.id, branch)


def _branch_head(ctx, branch, what):
    """The commit `branch` is at: the local branch, else `<remote>/<branch>`; '' for neither.
    Failure (naming `what`) when git cannot tell."""
    for ref in ('refs/heads/%s' % branch, 'refs/remotes/%s/%s' % (ctx.remote, branch)):
        head = _git_answer(refs.ref_commit(ref, ctx.root), what)
        if head:
            return head
    return ''


def _restore_why_not(snap, ctx, rec, branch, tip):
    """Why the pull `block` stopped on `branch` at `tip` does not come back, None when it does.
    A collision or fold with another live pull is no reason (restore_pull names it). A code main
    that does not resolve is one: whether the tip landed cannot be told. Failure when git cannot
    tell any of it."""
    what = _restore_what(rec, branch)
    names = _git_answer(ctx.live_branches(snap), what)
    if branch not in names:
        return 'no branch or worktree by that name'
    full = _git_answer(refs.resolve(tip, ctx.root, known=True), what)
    if not full:
        return 'its stopped tip %s is gone' % tip
    head = _branch_head(ctx, branch, what)
    if not head or not _git_answer(refs.is_ancestor(full, head, ctx.root), what):
        return '%s no longer holds its stopped tip %s' % (branch, tip)
    base, main = narrow._code_main(ctx)
    if not main:
        return ('cannot tell whether its stopped tip %s landed: code main %s does not resolve '
                'here' % (tip, base))
    # Landed: in main, off its first-parent chain (a landing's --no-ff merge). A branch with no
    # commits of its own stopped at a main commit, on that chain, and comes back.
    if _git_answer(refs.is_ancestor(full, main, ctx.root), what) \
            and not _git_answer(refs.on_first_parent(full, main, ctx.root), what):
        return 'its stopped tip %s has landed on %s' % (tip, ctx.code_main)
    return None


def _restore_warnings(snap, ctx, rec, branch):
    """`(warnings, errors)`: what the restored pull of `rec` on `branch` overlaps: each scope
    collision with another live pull (live_hits), each fold into one's work (`_live_changes`'
    diffs), and each branch that diff could not compare or git could not answer for, as "cannot
    tell" (never as "no overlap"); `errors` the output lines with git's error for the latter.
    Named, never a reason not to restore: the stopped branch holds the work."""
    holding, _dead, _why = ctx.in_flight_split(snap)
    scopes, shared = rec.all('scope'), shared_of(ctx)
    out = narrow.live_hits(scopes, holding, skip=rec.id, branch=branch, shared=shared)
    changes, notes, unknown = narrow._live_changes(ctx, holding, branch, branch)
    out += ['scope folds into %s (%s)' % (narrow._fold_where([h]), h)
            for h in narrow._change_hits(scopes, changes, shared)]
    out += ['cannot tell whether its scope folds into another pull\'s work (%s)'
            % (n[len('NOTE: '):] if n.startswith('NOTE: ') else n)
            for n in notes if 'not compared' in n]
    out += ['cannot tell whether its scope folds into %s\'s work (git could not answer)' % name
            for name in sorted(unknown)]
    return out, ['    %s: %s' % (name, unknown[name]) for name in sorted(unknown)]


def restore_pull(snap, ctx, rec):
    """What opening the blocked `rec` does with the pull its `block` stopped (blocked_pull):
    `(changes, lines, note)`, all empty when there is none. The pull comes back (`state:
    pulled`, `pulled_by` the branch, `pulled_at` today, `pulled_session` from the stop's
    STOPPED_SESSION line when it is a session name) only while the branch is live by `next`'s
    test (offer.live_branches: a local, remote-tracking or worktree branch by that name), still
    holds the stopped tip, which has not landed on the code main (merged into it, off its
    first-parent chain: a branch with no commits of its own stops on that chain). Otherwise the
    record opens as before. A scope that now collides with another live pull or folds into one's
    work comes back too: each is a `warning:` line, and the body note names every warning (git's
    own error for a branch it could not answer for is printed, not written to the body). A design
    pull (the stop's STOPPED_DESIGN line) comes back as one, its `design:` again, and claims
    nothing, so it has no warnings. The lines name the branch's current tip to resume on. `note`
    is the body line that says which, and ends the stopped pull's wait. A git that cannot say
    fails (_restore_why_not)."""
    found = blocked_pull(rec.body)
    if found is None:
        return [], [], ''
    branch, tip, session, design = found
    why = _restore_why_not(snap, ctx, rec, branch, tip)
    if why:
        return [], ['  pull by %s not restored: %s' % (branch, why)], \
            'Unblocked (%s): pull by %s not restored: %s.' % (ctx.date(), branch, why)
    head = _branch_head(ctx, branch, _restore_what(rec, branch))[:10]
    changes = [('state', ['pulled']), ('pulled_at', [ctx.date()]), ('pulled_by', [branch])]
    lines = ['  pull restored - state: pulled, pulled_by: %s, pulled_at: %s'
             % (branch, ctx.date())]
    if session and rmod.SESSION_RE.match(session):
        changes.append(('pulled_session', [session]))
        lines.append('  pulled_session: %s' % session)
    elif session:
        lines.append('  pulled_session %s dropped: not a session name' % session)
    if design:
        changes.append(('design', [design]))
        lines.append('  design:     %s (claims no scope until this branch pulls it again)' % design)
    lines.append('  resume on %s at %s (stopped at %s)' % (branch, head, tip))
    warnings, errors = ([], []) if design else _restore_warnings(snap, ctx, rec, branch)
    lines += ['  warning: %s' % w for w in warnings] + errors
    return changes, lines, 'Unblocked (%s): pull by %s restored at %s%s.' % (
        ctx.date(), branch, head, ''.join('; %s' % w for w in warnings))


def stale_stop_note(rec, day, why):
    """The body line that ends `rec`'s stopped pull (blocked_pull) when something other than an
    unblock opens it, None when it has none: `why` says what opened it. It never restores."""
    found = blocked_pull(rec.body)
    if found is None:
        return None
    return 'Unblocked (%s): %s; pull by %s not restored.' % (day, why, found[0])


def plan_release(snap, ctx, rid, reason, kept=True):
    """Return a pull to `state: open`: the caller's own pull, or one anybody may stop (stop_pull:
    no branch or worktree by its `pulled_by`, or a worktree `ctx.liveness` finds dead). Pre-emption
    lines go with it, or the released record would keep its pre-emption sort. While the branch
    exists a body line `Stopped on branch B at <tip>, branch kept.` and then `Released (date): T`
    say where the work was left; the branch is never touched. `kept` False (at_landing's release
    of a part landed: the landing's cleanup deletes the branch) writes neither line and reads no
    branch. A live pull of another branch is released too, by any caller, when `ctx.quiet` (None:
    no probe, so the plain refusal) finds it quiet; `(holder quiet <h> h, released by <key>)`
    then follows the reason in the `Released` line and the subject (`, released by <key>` only
    when a `--session` names the caller)."""
    refuse_machine_paths('--reason', reason)
    bad = reason_error(reason, '--reason')
    if bad:
        raise Usage(bad)
    rec = require(snap, rid)
    if rec.get('state') != 'pulled':
        raise Usage('`%s` is `state: %s`, not `pulled`: there is no pull to release'
                    % (rid, rec.get('state')))
    holder = rec.get('pulled_by')
    if not holder:
        raise Failure('`%s` is pulled with no `pulled_by`; `check` names it' % rid)
    def live(why):
        return ('the pull of `%s` by `%s` is live (a branch or worktree by that name exists)%s'
                % (rid, holder, '; its tree is live: %s' % why if why else ''),
                'Its holder releases it: %s' % suggest.holder_form(ctx, rec, holder, 'release',
                                                                   rid, '--reason', suggest.WHY))
    notes = []

    def quiet():
        why, quiet_s = ctx.quiet(holder, _main_commit(ctx))
        if why is not None:
            return None, why
        notes.append('holder quiet %d h%s' % (quiet_s // 3600, ', released by %s' % ctx.session
                                              if ctx.session else ''))
        return notes[-1], None
    stopped, found = stop_pull(ctx, rid, holder, live, kept, quiet=quiet if ctx.quiet else None)
    changes = [('state', ['open'])] + [(k, []) for k in rmod.PULL_CLEARS + rmod.PREEMPT_KEYS]
    pairs = rmod.apply_changes(rec.pairs(), changes)
    text = ' '.join(reason.split()) + ''.join(' (%s)' % n for n in notes)
    body = rec.body
    if stopped:
        body = (body or '').rstrip('\n')
        body = ((body + '\n\n' if body.strip() else '') + '%sReleased (%s): %s\n'
                % (stopped, ctx.date(), text))
    return Change({rid: _text(pairs, body)},
                  'backlog: release %s from %s: %s' % (rid, holder, text),
                  ['RELEASED %s - state: pulled -> open' % rid,
                   '  was pulled_at: %s' % rec.get('pulled_at')] + found)
