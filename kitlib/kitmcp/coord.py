"""The `kit-coord` server's coordinator tools (docs/mcp-port.md "Servers and tools", F3; design
table in docs/modules/kitmcp-design.md): each calls the kitlib function its CLI calls and returns
the CLI's lines and exit code (server.result). Above the read server's ceiling: only the owner and
a role whose capabilities list mcp-kit-coord get them (server.ceiling).

  worktree_new           kitlib.worktree.new.create, as tools/new_worktree.py (no --wait, no
                         --approval, no --host: the session's own host folder)
  worktree_remove        kitlib.worktree.remove.remove, as tools/worktree_remove.py's plain verb
  design_review_publish  kitlib.landing.verdicts.publish_design: the design review pointer

Each takes `checkout`. worktree_new and worktree_remove take the main checkout only; a target or
a published worktree is one folder directly in this host's worktree folder (_slug): never another
host's folder, a scratch tree, the main checkout or a path below a worktree. The session is the
server's, never an argument.
"""
import os

from kitlib.mcpwire import ToolError

from .server import checkout, result, tool_error

READ_ONLY = False
INSTRUCTIONS = ('The kit coordinator\'s tools (docs/mcp-port.md F3): make a worktree, remove a landed one, '
                'publish an approved design review. Each takes `checkout`, an absolute path; the worktree '
                'tools take the main checkout. Coordinator only.')

_CHECKOUT = {'type': 'string', 'description': 'An absolute path to a checkout of the repository.'}
_MAIN = {'type': 'string', 'description': 'An absolute path to the repository\'s main checkout.'}


def _obj(checkout_schema, props, required=()):
    return {'type': 'object', 'properties': dict({'checkout': checkout_schema}, **props),
            'required': ['checkout'] + list(required), 'additionalProperties': False}


def _d(text):
    return {'type': 'string', 'description': text}


# name -> (description, input schema)
TOOLS = {
    'worktree_new': ('Make the worktree for a new or existing branch in this host\'s worktree folder '
                     '(new_worktree.py, never waiting for a landing in flight).',
                     _obj(_MAIN, {'branch': _d('<area>/<slug>.'),
                                  'existing': {'type': 'boolean', 'description': 'Resume a branch that exists.'},
                                  'base': _d('Start a new branch from this branch or full commit hash.')},
                          ['branch'])),
    'worktree_remove': ('Remove a landed worktree that nothing holds, then delete its branch '
                        '(worktree_remove.py <path>).',
                        _obj(_MAIN, {'target': _d('An absolute path to a worktree directly in this host\'s '
                                                  'worktree folder.')}, ['target'])),
    'design_review_publish': ('Write the design review pointer (kit-design-review) of a linked worktree '
                              'after judging the review as the guard does (verdicts.publish_design).',
                              _obj(_CHECKOUT, {'reviewer': _d('The design reviewer\'s agent id.')},
                                   ['reviewer'])),
}


def _main(args):
    """The top of args['checkout'] when it is the repository's main checkout; else bad-checkout."""
    from kitlib.git import repo
    top = checkout(args)
    if repo.classify(top).kind != repo.MAIN:
        raise ToolError('bad-checkout', '%s is not the main checkout: the worktree tools act from it' % top,
                        'checkout')
    return top


def _slug(main, path, field):
    """`path` (absolute) as holders.canon gives it, when it is one folder directly in this host's
    worktree folder of the main checkout `main`; else ToolError('refused', ..., field)."""
    from kitlib.config import ConfigError, load
    from kitlib.host import registry
    from kitlib.worktree import hostdirs
    from kitlib.worktree.holders import canon
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ToolError('bad-checkout', '%s must be an absolute path' % field, field)
    try:
        cfg = load(main)
        folder = hostdirs.folder(cfg, registry.choose(None))
        others = [f for f in hostdirs.folders(cfg) if canon(os.path.join(main, f)) != canon(os.path.join(main, folder))]
    except (ConfigError, registry.RegistryError) as e:
        raise tool_error('refused', 'kit configuration: %s' % e)
    target, parent = canon(path), canon(os.path.join(main, folder))
    if os.path.dirname(target) == parent and os.path.basename(target):
        return target
    named = next((f for f in others if os.path.dirname(target) == canon(os.path.join(main, f))), None)
    where = ('in %s, another host\'s worktree folder' % named if named
             else 'not one folder directly in %s' % folder)
    raise tool_error('refused', '%s is %s: this server acts on this host\'s own worktrees only; nothing '
                     'was changed. Instead: run the kit CLI (worktree_remove.py, verdict.py) for it' % (path, where),
                     field)


def _outcome(outcome):
    return result(outcome.code, outcome.lines)


def t_worktree_new(args, caller):
    from kitlib.host import registry
    from kitlib.worktree import new
    top = _main(args)
    why = new.check_args(args['branch'], bool(args.get('existing')), args.get('base'))
    if why:
        raise ToolError('usage', why, 'branch')
    try:
        host = registry.choose(None)
    except registry.RegistryError as e:
        raise tool_error('refused', 'kit configuration: %s' % e)
    return _outcome(new.create(top, args['branch'], existing=bool(args.get('existing')),
                               base=args.get('base'), wait=False, host=host))


def t_worktree_remove(args, caller):
    from kitlib.worktree import remove
    top = _main(args)
    return _outcome(remove.remove(top, _slug(top, args['target'], 'target')))


def t_design_review_publish(args, caller):
    from kitlib.git import repo
    from kitlib.landing import verdicts
    top = checkout(args)
    place = repo.classify(top)
    if place.kind != repo.LINKED:
        raise ToolError('bad-checkout', '%s is not a linked worktree: a design review approves a branch\'s '
                        'worktree' % top, 'checkout')
    main = repo.main_checkout_toplevel(top)
    if main is None:
        raise ToolError('bad-checkout', 'git cannot tell the main checkout of %s' % top, 'checkout')
    _slug(main, top, 'checkout')
    try:
        lines = verdicts.publish_design(top, args['reviewer'], caller.review)
    except verdicts.ve.VerdictError as e:      # records' error, as verdicts raises it
        raise tool_error('refused', '%s. Instead: send the design back to its reviewer, or have it '
                         'reviewed again' % e)
    return result(0, lines)
