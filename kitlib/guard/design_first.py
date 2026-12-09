"""The guard's `design-first` rule (docs/guard-rules.md): a source write in a linked worktree whose
branch has no approved design review, judged from the kit-design-review pointer and its pass record
(kitlib.records.design_review), a design pull or a record's design approval (kitlib.backlog.opener),
and the landing judge (kitlib.landing.verdicts.design_go). kitlib.guard.rules_edit runs it in
edit_target and re-exports design_first and DESIGN_FIRST_INSTEAD."""
import os

from kitlib import config as kconfig
from kitlib.git import repo

from . import jail
from .rules_base import fwd, refuse

DESIGN_FIRST_INSTEAD = ('report your design to your coordinator; it has a fresh analyst review the design file '
                        '(skill branch-review, A.2) and writes that analyst\'s agent id, alone, to %s. A design file '
                        'that changed or is gone (a reboot or cleanup can clear the agent temp folder) also needs a '
                        'fresh review: write the design file again and report it.')
DESIGN_PULL_INSTEAD = ('a design pull claims no scope, so its branch writes no source yet. Once the design is approved, '
                       'claim the scope on this branch: `backlog.py pull %s` (it moves `design:` to `design_base:`; '
                       'docs/backlog.md "Design pulls"), then write again.')
DESIGN_RECORD_INSTEAD = ('report your design to your coordinator; it publishes a fresh analyst\'s review (skill branch-'
                         'review, A.2) onto %s: tool `design_review_publish` with `record`, or `verdict.py design -C '
                         '<worktree> --record %s --review <agent id>`. While %s has `design_by` the pointer is not read.')


def design_first(event, ctx, target, role, what, code=False):
    """A source write in a linked worktree whose branch has no approved design review (docs/guard-rules.md
    `design-first`): the pass record (design_review.read_pass) passes when it holds the pointer's reviewer, the branch and the design file's hash now and the
    writer is not that reviewer. Otherwise a branch that holds a design pull (opener.branch_designs; none when the store
    cannot be read) is refused until it claims the scope; one holding a record with `design_by` is decided by the record
    (opener.record_approval; DESIGN_RECORD_INSTEAD; no pass record); else the host's reader (ctx.agent_review) is asked
    once and the landing judge (verdicts.design_go) decides; a pass is written to the pass record, an OSError there
    ignored (it is a cache). Known limits: docs/guard-rules.md."""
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
    from kitlib.records import design_review as dr
    branch, git_dir, writer = ctx._head_branch(target)[0], place.git_dir, getattr(event, 'agent', None)
    if branch:
        rid, done = dr.read_pointer(git_dir), dr.read_pass(git_dir)
        if rid and done and done['reviewer'] == rid and done['branch'] == branch and writer != rid and \
                dr.file_sha256(done['file'])[0] == done['sha256']:
            return None
        from kitlib.backlog import opener
        rows = opener.branch_designs(place.top, branch)[0] or []
        held = [r[0] for r in rows if r[1]]
        if held:
            return refuse('design-first', role, '%s: the branch %s of the worktree %s holds %s as a design pull '
                          '(`design:`).' % (what, branch, fwd(place.top), ', '.join(held)),
                          DESIGN_PULL_INSTEAD % held[0])
        approval = opener.record_approval(rows, writer)
        if approval:
            why = approval[2]
        else:
            from kitlib.landing import verdicts
            design, why = verdicts.design_go(rid, ctx.agent_review(rid) if rid else None, branch, writer=writer,
                                             sha=dr.file_sha256)
            if why is None:
                try:
                    dr.write_pass(git_dir, rid, branch, design[0], design[1])
                except OSError:
                    pass
        if why is None:
            return None
    else:
        why, approval = 'its HEAD is detached', None
    return refuse('design-first', role, '%s: the branch %s of the worktree %s has no approved design review: %s.'
                  % (what, branch or '(none)', fwd(place.top), why),
                  DESIGN_RECORD_INSTEAD % ((approval[0],) * 3) if approval else
                  DESIGN_FIRST_INSTEAD % fwd(os.path.abspath(os.path.join(git_dir, dr.POINTER))))
