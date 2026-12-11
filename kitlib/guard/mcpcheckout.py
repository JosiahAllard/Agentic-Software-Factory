"""kit-mcp-grant's checkout arm: a kit write server's structured `checkout` argument held to the session's own
repository (docs/mcp-port.md "Checkouts in arguments"; docs/guard-rules.md, kit-mcp-grant). rolepolicy.kit_grant
asks refusal() last, once the role's grant passes; the owner's own session never reaches it.

  CHECKOUT_JAIL   {server: {tool or None (the server's default): kind, or None for a tool that reads no checkout}}
  kinds           LINKED     a linked worktree under the main checkout (jail.sibling): kit-git, kit-land gate_run
                  SAME_REPO  any work tree of the repository: its main checkout, a linked worktree or its PM
                             data worktree (jail.same_repo): kit-records, kit-coord and kit-land's default
Every write server (WRITE_SERVERS) has a row; a tool mapped to None is not checked. A `checkout` that is
missing, not a string or not absolute is refused: the arm fails closed.
"""
import os

from kitlib.git import repo

from . import jail
from . import rules

LINKED = (jail.sibling, 'a linked worktree of the repository this session works in, never its main checkout, '
          'another repository or the PM data worktree')
SAME_REPO = (jail.same_repo, 'a checkout of the repository this session works in: its own checkout or any worktree '
             'of that repository (its main checkout, a linked worktree or its PM data worktree), never another '
             'repository\'s')

CHECKOUT_JAIL = {'kit-git': {None: LINKED}, 'kit-records': {None: SAME_REPO}, 'kit-coord': {None: SAME_REPO},
                 'kit-land': {None: SAME_REPO, 'gate_run': LINKED, 'land_result': None, 'gate_result': None}}


def refusal(action, ctx, server, tool):
    """kit-mcp-grant's refusal of the call to `tool` on `server` for its `checkout`, or None (module docstring)."""
    kind = CHECKOUT_JAIL[server].get(tool, CHECKOUT_JAIL[server].get(None))
    if kind is None:
        return None
    test, what = kind
    params = getattr(action, 'params', None)
    target = params.get('checkout') if isinstance(params, dict) else None
    if isinstance(target, str) and os.path.isabs(target) and test(ctx, target, action.cwd):
        return None
    own = ctx.place(action.cwd or os.getcwd())
    if kind is LINKED:
        instead = 'Name %s as `checkout`.' % (own.top if own.kind == repo.LINKED and own.top
                                               else 'your own linked worktree')
    elif own.top:
        instead = 'Name %s (this session\'s checkout) or another worktree of its repository as `checkout`.' % own.top
    else:
        instead = 'Name a checkout of this session\'s repository as `checkout`.'
    return rules.refuse('kit-mcp-grant', rules.tag_role(action), 'The kit tool %s acts only on %s; `checkout` was %r.'
                        % (action.tool, what, target), instead)
