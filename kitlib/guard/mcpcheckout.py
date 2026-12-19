"""kit-mcp-grant's checkout arm: a kit write server's structured `checkout` argument held to the session's own
repository, those the machine config groups with it and the pack repositories it uses (docs/mcp-port.md "Checkouts in arguments";
docs/guard-rules.md, kit-mcp-grant). rolepolicy.kit_grant asks refusal() last, once the role's grant passes; the
owner's own session never reaches it.

  CHECKOUT_JAIL   {server: {tool or None (the server's default): kind, or None for a tool that reads no checkout}}
  kinds           LINKED     a linked worktree under the main checkout (jail.sibling): kit-land gate_run
                  GIT        LINKED, or a pack repository's linked worktree (jail.sibling with packs): kit-git
                  SAME_REPO  any work tree of the repository: its main checkout, a linked worktree or its PM
                             data worktree; a grouped repository's linked worktree, and its main checkout for a
                             coordinator mark (jail.reach): kit-records, kit-coord and kit-land's default
                  NEW_WORKTREE  SAME_REPO, or for a coordinator mark a pack repository's main checkout
                             (jail.pack_top) with a new branch in PACK_AREA: kit-coord worktree_new
Every write server (WRITE_SERVERS) has a row; a tool mapped to None is not checked. A `checkout` that is
missing, not a string or not absolute is refused: the arm fails closed.
"""
import os

from kitlib.git import repo

from . import jail
from . import rules

GROUPED = ' or a repository grouped with it (the machine config\'s guard_repo_groups)'
NOT = ', never a main checkout, another repository or the PM data worktree'
PACKED = ' or of a pack repository it writes true in .kit.json `packs` (the machine config\'s plugin_packs)'
PACK_AREA = 'pack/'        # the branch area a coordinator's new pack worktree is made in
LINKED = (lambda ctx, target, action: jail.sibling(ctx, target, action.cwd),
          'a linked worktree of the repository this session works in' + GROUPED + NOT)
GIT = (lambda ctx, target, action: jail.sibling(ctx, target, action.cwd, packs=True),
       'a linked worktree of the repository this session works in' + GROUPED + PACKED + NOT)
SAME = ('a checkout of the repository this session works in: its own checkout or any worktree of that '
        'repository (its main checkout, a linked worktree or its PM data worktree); of a repository grouped '
        'with it (the machine config\'s guard_repo_groups), a linked worktree, or its main checkout for a coordinator')
OTHER = '; never another repository\'s'
SAME_REPO = (lambda ctx, target, action: jail.reach(ctx, target, action.cwd, rules.session_mark(action, ctx)),
             SAME + OTHER)


def _new_worktree(ctx, target, action):
    """SAME_REPO, or a coordinator's new `pack/<slug>` branch (not `existing`) in a pack's main checkout."""
    mark = rules.session_mark(action, ctx)
    if jail.reach(ctx, target, action.cwd, mark):
        return True
    p = getattr(action, 'params', None)
    return jail.coordinator(mark) and isinstance(p, dict) and not p.get('existing') and \
        isinstance(p.get('branch'), str) and p['branch'].startswith(PACK_AREA) and \
        jail.pack_top(ctx, target, action.cwd)


NEW_WORKTREE = (_new_worktree, SAME + '; for a coordinator, the main checkout of a pack repository it writes true in '
                '.kit.json `packs` (the machine config\'s plugin_packs) with a new %s<slug> branch' % PACK_AREA + OTHER)

CHECKOUT_JAIL = {'kit-git': {None: GIT}, 'kit-records': {None: SAME_REPO},
                 'kit-coord': {None: SAME_REPO, 'worktree_new': NEW_WORKTREE},
                 'kit-land': {None: SAME_REPO, 'gate_run': LINKED, 'land_result': None, 'gate_result': None}}


def refusal(action, ctx, server, tool):
    """kit-mcp-grant's refusal of the call to `tool` on `server` for its `checkout`, or None (module docstring)."""
    kind = CHECKOUT_JAIL[server].get(tool, CHECKOUT_JAIL[server].get(None))
    if kind is None:
        return None
    test, what = kind
    params = getattr(action, 'params', None)
    target = params.get('checkout') if isinstance(params, dict) else None
    if isinstance(target, str) and os.path.isabs(target) and test(ctx, target, action):
        return None
    own = ctx.place(action.cwd or os.getcwd())
    if kind in (LINKED, GIT):
        instead = 'Name %s as `checkout`.' % (own.top if own.kind == repo.LINKED and own.top
                                               else 'your own linked worktree')
    elif own.top:
        instead = 'Name %s (this session\'s checkout) or another worktree of its repository as `checkout`.' % own.top
    else:
        instead = 'Name a checkout of this session\'s repository as `checkout`.'
    return rules.refuse('kit-mcp-grant', rules.tag_role(action), 'The kit tool %s acts only on %s; `checkout` was %r.'
                        % (action.tool, what, target), instead)
