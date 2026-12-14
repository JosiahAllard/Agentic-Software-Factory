"""The guard's `design-first` rule (docs/guard-rules.md): a source write in a linked worktree whose
branch has no approved design, judged from the backlog records alone (kitlib.backlog.opener: a
design pull, a record's design approval). kitlib.guard.rules_edit runs it in edit_target. The guard
writes nothing for it and reads no transcript."""
from kitlib import config as kconfig
from kitlib.git import repo

from . import jail
from .rules_base import fwd, refuse

DESIGN_FIRST_INSTEAD = ('with no record, pull one: `backlog.py pull <ID> --design`. Write the design into the '
                        'record\'s `## Design` (`backlog.py set <ID> --body-file`; skill builder, step 3) and '
                        'report it to your coordinator; it has a fresh analyst review it and publishes that '
                        'review onto the record (tool `design_review_publish` with `record`, or `verdict.py '
                        'design -C <worktree> --record <ID> --review <agent id>`). A design that changed needs '
                        'a fresh review.')
DESIGN_PULL_INSTEAD = ('a design pull claims no scope, so its branch writes no source yet. Once the design is approved, '
                       'claim the scope on this branch: `backlog.py pull %s` (it moves `design:` to `design_base:`; '
                       'docs/backlog.md "Design pulls"), then write again.')
STORE_UNREAD_INSTEAD = ('no source write passes in this worktree until the backlog store reads. A merge that left '
                        'the `.kit.json`, or the file its "backlog" section names, conflicted: `git merge --abort` '
                        'and tell your coordinator (skill branch-sync, step 6); anything else: send your '
                        'coordinator this message.')


def design_first(event, ctx, target, role, what, code=False):
    """A source write in a linked worktree whose branch has no approved design (docs/guard-rules.md
    `design-first`): refused for a detached HEAD, a backlog store that cannot be read
    (opener.branch_designs, read on every such write: no cache; said as what it is, with
    STORE_UNREAD_INSTEAD, never as a missing approval), and a branch holding a design pull
    not yet claimed (DESIGN_PULL_INSTEAD); else opener.record_approval decides, the writer never
    its own reviewer. Docs and tests pass. Known limits: docs/guard-rules.md."""
    place = ctx.place(target)
    if code or place.kind != repo.LINKED:
        return None
    real, top = jail.real(target), jail.real(place.top)
    rel = fwd(real[len(top):]).strip('/').lower() if jail.inside(real, top) else None   # outside its top: source
    if rel is not None and (rel.endswith('.md') or rel.startswith('docs/') or kconfig.policy.is_test_path(rel)):
        return None
    from . import gaterole
    if gaterole.may_allow(event, ctx):
        return None
    branch, why = ctx._head_branch(target)[0], 'its HEAD is detached'
    if branch:
        from kitlib.backlog import opener
        rows, why = opener.branch_designs(place.top, branch)
        held = [r[0] for r in rows or () if r[1]]
        if held:
            return refuse('design-first', role, '%s: the branch %s of the worktree %s holds %s as a design pull '
                          '(`design:`).' % (what, branch, fwd(place.top), ', '.join(held)),
                          DESIGN_PULL_INSTEAD % held[0])
        if rows is None:
            return refuse('design-first', role, '%s: the guard cannot tell whether the branch %s of the worktree %s '
                          'has an approved design review: the backlog store cannot be read (%s).'
                          % (what, branch, fwd(place.top), why), STORE_UNREAD_INSTEAD)
        why = opener.record_approval(rows, getattr(event, 'agent', None))[2]
        if why is None:
            return None
    return refuse('design-first', role, '%s: the branch %s of the worktree %s has no approved design review: %s.'
                  % (what, branch or '(none)', fwd(place.top), why), DESIGN_FIRST_INSTEAD)
