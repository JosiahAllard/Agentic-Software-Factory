"""Open the configured backlog store from a worktree, and map a write verb to its plan (moved
from tools/backlog.py `main`, `planner` and `do_retarget_dry`, behaviour unchanged;
docs/backlog.md).

  open_repo(root)   -> (top, cfg, rules); Failure when `root` is no repository or its `.kit.json`
                       cannot be read
  open_store(root, fetch=True, session=None, branch=None, *, probes) -> plan.Context over the
                       store, its `liveness` and `quiet` the caller's `probes` bound to the
                       store's repository (NO_PROBES: none), its `cap` repo_cap's; from a linked
                       worktree naming no store, the PM data worktree's live store
                       (store_live.worktree_live_store)
  open_for(root, *, fetch, session, branch, probes) -> the same Context for any verb, after
                       policy.by_design_refusal(session), with its session_live set
  load_for_read(ctx, verb) -> (snapshot, note) for a read verb (`check`: check.load_for_check,
                       whose note may be set; any other: Store.load, note None); Refusal when
                       store_live.empty_default_refusal refuses the empty default store
  follow_up_states(root, ids, branch, tip, base) -> ({id: (state, open, closes)}, why) from the
                       live store (no fetch); `closes`: the landing of `branch` closes it
  pulled_rows(root) -> ([(id, pulled_by, pulled_session, pulled_at)], why) of the live store's
                       pulled records (no fetch), for coord_state.py's state note
  branch_designs(root, branch) -> ([(id, design_pull, design_by, current)], why): the live
                       store's records `branch` holds pulled (no fetch), for the guard's
                       design-first and verdict.py add
  record_approval(rows, writer=None) -> (id, design_by, why): what those rows say of the
                       branch's design approval, for both readers
  repo_cap(top)     -> the main checkout's `.kit.json` backlog.cap `next` and `pull` share
  repo_resources(top) -> the main checkout's `.kit.json` backlog.resources, {name: capacity}
  repo_shared_paths(top) -> the main checkout's `.kit.json` backlog.shared_paths, [(path, why)]
  planner(req, ctx, environ, tree) -> the plan `Store.write` runs for `req.verb` (one of WRITES,
                       `retarget`, `uncite` or `design-approve`, which only
                       kitlib.landing.verdicts.publish_design writes); Usage for any other verb,
                       raised before a plan exists
  retarget_dry(req, ctx) -> the Change `retarget` would write, checked as a write would be;
                       nothing is published
  uncite_dry(ctx)    -> the same for `uncite` (plan_citations.plan_uncite)

`planner` and `retarget_dry` take a policy.Request (tools/backlog.py's request_of_args, a
kit-records call's policy.request_of); kitlib.backlog.write runs the plan.
"""
import os

import kitlib.config as kconfig
from kitlib.config.types import is_note
from kitlib.git import repo as gitrepo

from . import landable
from . import offer as omod
from . import plan as pmod
from . import plan_citations, plan_claim, plan_edit, plan_end, plan_hold
from . import policy
from . import pull_branch as pullmod
from . import record as rmod
from . import retarget as retmod
from . import scope as bscope
from . import store as smod
from . import store_live, store_open, store_read
from .errors import Failure, Refusal, Usage

# `set --<field>` for every field; plan_set refuses the ones a verb writes (plan_edit.WRITTEN_BY).
FIELD_FLAGS = list(rmod.FIELDS)
WRITES = ('add', 'set', 'block', 'unblock', 'pull', 'release', 'close', 'retire', 'delete',
          'set-status', 'unpark', 'clear-review')
# open_store's `probes` for a caller whose plans never stop another branch's pull (a read, an
# add, a set, a pull, a stop as the pull's own branch): the context gets no liveness and no quiet
# probe, so such a stop would be refused as live.
NO_PROBES = (None, None)


def open_repo(root):
    return store_open.open_repo(root)


def open_store(root, fetch=True, session=None, branch=None, *, probes):
    """The plan.Context over the store `root`'s checkout opens. A linked worktree whose
    `.kit.json` names no store opens the live store in its repository's PM data worktree, acting
    as its own checked-out branch unless `branch` (`--as`) names one
    (store_live.worktree_live_store): `-C <worktree>` then reads and writes what
    `-C <pm data> --as <its branch>` does.
    `probes` (required; the backlog has no default) is `(liveness, quiet)`, called as
    `liveness(top, branch)` and `quiet(top, branch, main=<code main commit>)` on the store's
    repository `top`: the worktree package's quiet.PROBES, or NO_PROBES; a None member is no
    probe."""
    live, quiet = probes
    # `why` (the PM data worktree unread) is the write's to refuse (default_store_refusal).
    # One worktree list for the run: the store lookup, the code config and the cap and resources
    # read lazily after all ask the one repository for it.
    listing = gitrepo.Worktrees()
    top, cfg, rules, own, _why = store_open.resolve_store(root, worktrees=listing)
    given, branch = branch, branch or own
    section = cfg.section('backlog')
    backend = store_open.open_backend(top, cfg, fetch=fetch)
    store = smod.Store(backend, rules, session=session)
    code_main, code_remote = section['code_main'], cfg.remote
    code = pullmod.code_config(top, worktrees=listing)
    if code is not None:
        # The PM data worktree: its own main and remote are the data's; the code lands on the
        # main checkout's (docs/backlog.md "The fold-in guard").
        code_main, code_remote = code_main or kconfig.work_base(code), code.remote
    ctx = pmod.Context(store, top, remote=cfg.remote, main_branch=cfg.main_branch,
                       branch=branch, code_main=code_main or kconfig.work_base(cfg),
                       code_remote=code_remote,
                       liveness=None if live is None else (lambda name: live(top, name)),
                       quiet=None if quiet is None else (
                           lambda name, main: quiet(top, name, main=main)),
                       cap=lambda: repo_cap(top, worktrees=listing),
                       resources=lambda: repo_resources(top, worktrees=listing),
                       shared=lambda: repo_shared_paths(top, worktrees=listing))
    ctx.caller = (root, given)          # what a suggested command repeats (Context.command)
    return ctx


def open_for(root, *, fetch, session, branch, probes):
    """The plan.Context every verb works on: `session` checked first (only the owner's own
    shell may name a by-design writer: policy.by_design_refusal), then open_store; `next` and
    `pull` read another session's record as reserving only while it runs (read lazily)."""
    policy.by_design_refusal(session)
    ctx = open_store(root, fetch=fetch, session=session, branch=branch, probes=probes)
    ctx.session_live = omod.SessionLiveness()
    return ctx


def open_filing_store(root, session):
    """`(Context, None)` for the store a kit tool files a found record in: the repository's
    configured one, or the PM data branch's when the configured one is the implicit default;
    fetched, its commits carrying `session` as their Session: line. `(None, why)` when there is
    neither. Raises Refusal (the store's own). The daily bisect (kitlib.dailyfull.file),
    maint_lint's gate time (kitlib.maintlint.gatetime) and the pin bump (kitlib.landing.pinbump)
    file through it. A filing only adds and prices, stopping no pull, so the store opens with
    NO_PROBES."""
    from . import at_landing             # here: the PM data lookup only an implicit store needs
    ctx = open_store(root, fetch=True, session=session, probes=NO_PROBES)
    if not getattr(ctx.store.backend, 'implicit', False):
        return ctx, None
    pm_root, _cfg, _backend, why = at_landing.pm_data_store(root, None)
    if pm_root is None:
        return None, why or store_live.default_store_refusal(ctx.root)
    return open_store(pm_root, fetch=True, session=session, probes=NO_PROBES), None


def load_for_read(ctx, verb):
    """(snapshot, note) a read verb works on; Refusal when the empty default store is refused
    (store_live.empty_default_refusal). kitlib.backlog.check is imported only for `check`."""
    note = None
    if verb == 'check':
        from . import check as checkmod
        snap, note = checkmod.load_for_check(ctx.store)
    else:
        snap = ctx.store.load()
    why = store_live.empty_default_refusal(ctx.root, snap, verb)
    if why:
        raise Refusal(why)
    return snap, note


def follow_up_states(root, ids, branch, tip, base):
    """`({id: (state, open, closes)}, None)` for each of `ids` in the live store of `root`'s
    records (store_live.live_store_root: from a main checkout naming no store, its PM data
    worktree's), as last fetched: `state` the record's `state:`, None when the store holds none of
    that id (a closed or retired one), `unreadable` when it cannot be parsed; `open` True when the
    state is one of record.STATES; `closes` what the landing of `branch` at `tip` onto `base`
    (main as fetched, or None when it cannot be read) does to it (landable.follow_up_closes, git
    read in `root`): True closes it, False releases it, None does not act on it. `(None, why)` when
    the live store cannot be found or opened, or what the landing does to one cannot be told. A
    read, so it opens the store with NO_PROBES."""
    store, snap, why = _live_snapshot(root)
    if why:
        return None, why
    recs = {rid: snap.get(rid) for rid in ids}
    acts, why = landable.follow_up_closes(
        store.backend, [r for r in recs.values() if r is not None and r.readable], root, branch,
        tip, base)
    if why:
        return None, why
    out = {}
    for rid, rec in recs.items():
        state = None if rec is None else rec.get('state') if rec.readable else 'unreadable'
        out[rid] = (state, state in rmod.STATES, acts.get(rid))
    return out, None


def pulled_rows(root):
    """`([(id, pulled_by, pulled_session, pulled_at)], None)`, in id order, for every pulled record
    of the live store of `root`'s records, as last fetched (store_live.live_store_root, as
    follow_up_states finds it); `(None, why)` when it cannot be found or opened. A field the record
    lacks is None. A read, so it opens the store with NO_PROBES."""
    _store, snap, why = _live_snapshot(root)
    if why:
        return None, why
    rows = [(r.id, r.get('pulled_by'), r.get('pulled_session'), r.get('pulled_at'))
            for r in snap.readable if r.get('state') == 'pulled']
    return sorted(rows), None


def branch_designs(root, branch):
    """`([(id, design_pull, design_by, current)], None)`, in id order: every pulled record of the
    live store of `root`'s records (as pulled_rows reads it) that `branch` holds; `design_pull`
    True for a design pull (`design:`), `design_by` its design approval (None when none);
    `current` is True when the record's `## Design` still has the design_sha approved
    (`design_sha`; docs/backlog.md "Design pulls"). `(None, why)` when the store cannot be found
    or opened."""
    _store, snap, why = _live_snapshot(root)
    if why:
        return None, why
    out = []
    for r in snap.readable:
        if r.get('state') != 'pulled' or r.get('pulled_by') != branch:
            continue
        text = plan_claim.design_section(r.body)
        current = text is not None and plan_claim.design_sha(text) == r.get('design_sha')
        out.append((r.id, r.has('design'), r.get('design_by'), current))
    return sorted(out), None


def record_approval(rows, writer=None):
    """What branch_designs' `rows` say of the branch's design approval, for the guard's design-first
    and verdict.py add alike (approval is per branch): `(id, design_by, None)`, the first approved
    record, when a row carries `design_by`, every such row has its `## Design` still the text
    approved and none was approved by `writer` (the agent writing: no agent approves its own
    design); else `(id, design_by, why)`, `id` the first record at fault (None, and `design_by`
    None, when no row carries `design_by`)."""
    approved = [r for r in rows if r[2]]
    if not rows:
        return None, None, ('it holds no pulled record; a source write needs one (`backlog.py pull <ID> '
                            '--design`)')
    if not approved:
        return None, None, 'no record it holds (%s) carries an approved design' % ', '.join(r[0] for r in rows)
    stale = [r for r in approved if not r[3]]
    if stale:
        return stale[0][0], stale[0][2], (
            'the `## Design` of %s is not the design its review approved (`design_by`): it changed or is '
            'gone since' % ', '.join(r[0] for r in stale))
    own = [r for r in approved if writer and r[2] == writer]
    if own:
        return own[0][0], writer, ('the design review of %s (`design_by`) is %s, the agent writing, not its '
                                   'reviewer' % (own[0][0], writer))
    return approved[0][0], approved[0][2], None


def _live_snapshot(root):
    """`(store, snapshot, None)` of the live store of `root`'s records as last fetched
    (store_live.live_store_root), opened with NO_PROBES and no fetch; `(None, None, why)` when it
    cannot be found, opened or loaded: follow_up_states', pulled_rows' and branch_designs' one
    read."""
    try:
        path, why = store_live.live_store_root(root)
        if why:
            return None, None, why
        store = open_store(path, fetch=False, probes=NO_PROBES).store
        return store, store.load(), None
    except (Failure, Refusal, Usage, kconfig.ConfigError, OSError) as e:
        return None, None, str(e)


def repo_cap(top, *, worktrees=None):
    """The cap `next` offers up to and `pull` checks against (plan.Context.cap, read lazily, so
    only an offer reads it): `.kit.json` "backlog".cap of the repository's main checkout, its
    first worktree (as pull_branch._main_checkout finds it), whatever checkout `top` is. A worker
    worktree cut before the owner set the cap, or the PM data worktree's data branch, would
    otherwise read a value the main checkout's `next` does not. A bare first worktree: `top`'s
    own. Main checkout config that cannot be read, or worktrees git cannot list, is a Failure
    (ERROR), never a silent default; the schema refuses a value that is not a whole number >= 1
    when the file loads (kitlib/config/schema.py), and checked_cap refuses one that reaches here
    otherwise."""
    section, main = _main_backlog(top, 'the backlog cap', worktrees=worktrees)
    return checked_cap(section['cap'], main)


def repo_resources(top, *, worktrees=None):
    """`{name: capacity}` from `.kit.json` "backlog".resources of the main checkout, read as
    repo_cap reads the cap and for the same reason (plan.Context.resources). No key: {}."""
    section, _main = _main_backlog(top, 'the backlog resources', worktrees=worktrees)
    return {k: v for k, v in section['resources'].items() if not is_note(k)}


def repo_shared_paths(top, *, worktrees=None):
    """`[(path, why)]` for each `.kit.json` "backlog".shared_paths entry of the main checkout,
    read as repo_cap reads the cap (plan.Context.shared_paths): `why` None for a literal file or
    a folder ending `/`, else why the entry is no shared path (a glob, a bad path:
    scope.shared_path_error; a folder in the main checkout's tree written without its `/`, which
    scope.is_shared would read as one file). An entry with a `why` exempts nothing, and `check`
    reports it. No key: []."""
    section, main = _main_backlog(top, 'the backlog shared paths', worktrees=worktrees)
    out = []
    for p in section['shared_paths']:
        why = bscope.shared_path_error(p)
        if why is None and not p.endswith('/') and os.path.isdir(os.path.join(main, p)):
            why = '`%s` is a folder: write it `%s/`' % (p, p)
        out.append((p, why))
    return out


def _main_backlog(top, what, *, worktrees=None):
    """`(the "backlog" section of the main checkout's .kit.json, that checkout)`; Failure naming
    `what` when it cannot be read. `worktrees`: gitrepo.Worktrees, when the caller has the list."""
    wts, why = (worktrees or gitrepo.worktrees)(top)
    if not wts:
        raise Failure('cannot read %s: git cannot list the worktrees of %s, so its main '
                      'checkout\'s .kit.json is unknown (%s)' % (what, top, why))
    main = top if wts[0].bare else wts[0].path
    try:
        cfg = kconfig.load(main)
    except (kconfig.ConfigError, OSError) as exc:
        raise Failure('cannot read %s from the main checkout %s: %s' % (what, main, exc))
    return cfg.section('backlog'), main


def checked_cap(cap, where):
    """`cap` when it is a whole number >= 1, else a Refusal naming `where`."""
    if type(cap) is not int or cap < 1:
        raise Refusal('.kit.json "backlog".cap of %s is %r: it must be a whole number >= 1'
                      % (where, cap))
    return cap


def planner(req, ctx, environ=None, tree=None):
    """The plan Store.write runs for the policy.Request `req` (one of WRITES, `retarget` or
    `uncite`). A row the plan finds (a collision with a live pull) is taken when the session's
    role (policy.may, read from `environ` and `tree`) may take it."""
    v, rid, w = req.verb, req.id, req.words
    if v == 'add':
        return lambda s: plan_edit.plan_add(s, ctx, rid, w['summary'], w['scope'], w['effort'],
                                            w['ref'], w['reopen'], session=ctx.session,
                                            found_on=w['found_on'], why_not_folded=w['why_not_folded'],
                                            body=w['body'], summary_max=plan_edit.SUMMARY_MAX, uses=w['uses'])
    if v == 'set':
        ch = req.changes
        changes = [(key, list(vals)) for key, vals in ch.fields]
        # A widening into a live pull is the plan's to find; the role decides whether it may.
        may_collide = policy.may(plan_edit.WIDEN_ROW, environ, tree)
        return lambda s: plan_edit.plan_set(s, ctx, rid, changes, list(ch.unset), body=w['body'],
                                            role_checked=True, may_collide=may_collide,
                                            add_scope=list(ch.add_scope), drop_scope=list(ch.drop_scope))
    if v == 'block':
        return lambda s: plan_hold.plan_block(s, ctx, rid, w['on'], w['owner_ask'],
                                              reason=w['reason'], until=w['until'],
                                              role_checked=True)
    if v == 'retarget':
        return lambda s: retmod.plan_retarget(s, ctx, w['old'], w['new'])
    if v == 'uncite':
        return lambda s: plan_citations.plan_uncite(s, ctx)
    if v == 'unblock':
        return lambda s: plan_hold.plan_unblock(s, ctx, rid, w['on'], w['reason'],
                                                role_checked=True)
    if v == 'pull':
        may_collide = policy.may('pull-collision', environ, tree)
        batch = policy.cli_role(environ, tree) == policy.TOPIC
        return lambda s: pullmod.plan_pull(s, ctx, rid, w['reason'], may_collide,
                                           w['blocker'], batch=batch, design=w['design'])
    if v == 'release':
        return lambda s: plan_claim.plan_release(s, ctx, rid, w['reason'])
    if v == 'close':
        return lambda s: plan_end.plan_close(s, ctx, rid, w['reason'], role_checked=True)
    if v == 'set-status':
        return lambda s: plan_hold.plan_set_status(s, ctx, rid, w['status'], w['q'])
    if v == 'unpark':
        return lambda s: plan_hold.plan_unpark(s, ctx, rid)
    if v == 'retire':
        return lambda s: plan_end.plan_retire(s, ctx, rid, w['why'], role_checked=True)
    if v == 'delete':
        return lambda s: plan_end.plan_delete(s, ctx, rid, w['why'], role_checked=True)
    if v == 'clear-review':
        return lambda s: plan_edit.plan_clear_review(s, ctx, rid, w['reason'])
    if v == 'design-approve':
        return lambda s: plan_claim.plan_approve(s, ctx, rid, w['reviewer'])
    # The caller's mistake, so Usage (errors.py); raised here, before any plan could run.
    raise Usage('`%s` is not a write verb: `planner` plans %s'
                % (v, ', '.join(WRITES + ('retarget', 'uncite', 'design-approve'))))


def retarget_dry(req, ctx):
    """`retarget` without `--apply` (the policy.Request `req`): the change it would write,
    planned against a fresh read and checked as a write would be; nothing is published."""
    return _dry(ctx, lambda snap: retmod.plan_retarget(snap, ctx, req.words['old'], req.words['new']))


def uncite_dry(ctx):
    """`uncite` without `--apply`: the change it would write (its NEEDS HAND EDIT list included),
    planned and checked as `retarget_dry`'s is; nothing is published."""
    return _dry(ctx, lambda snap: plan_citations.plan_uncite(snap, ctx))


def _dry(ctx, plan):
    snap = ctx.store.load()
    store_read.require_readable(snap)
    with smod.plan_notes() as notes, smod.notes_on_refusal(notes):
        change = plan(snap)
    change = smod.with_plan_notes(change, notes)
    if change.writes:
        with smod.notes_on_refusal(notes):
            smod.check_change(snap, change)
    return change
